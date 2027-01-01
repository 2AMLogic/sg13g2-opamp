#!/usr/bin/env python3
"""Negative controls and reproduction tests for generate.py (stdlib unittest).

  python3 -m unittest discover -s signoff/characterization -v

Controls that change evidence files copy the selected inputs into a throwaway
repo tree. Selection-only controls can read committed evidence with a private
selection file. Each control perturbs one thing, re-pins where the perturbation
is a *deliberate* re-selection (so the check under test is reached instead of
the hash pin), and asserts the verdict that perturbation must produce. Needs no
ngspice and no PDK.
"""

from __future__ import annotations

import contextlib
import io
import json
import math
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import types
import unittest
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import common  # noqa: E402
import defchecks  # noqa: E402
import generate  # noqa: E402
import records  # noqa: E402
from rows import parse_bound_clause  # noqa: E402

sys.path.insert(0, str(HERE.parent.parent / "sim" / "cmrr-mismatch"))
import mc_samples  # noqa: E402

sys.path.insert(0, str(HERE.parent.parent / "sim" / "slew-rate"))
import slew_post  # noqa: E402

sys.path.insert(0, str(HERE.parent.parent / "sim" / "output-swing"))
import swing_post  # noqa: E402

sys.path.insert(0, str(HERE.parent.parent / "sim" / "input-offset" / "klt"))
import offset_post  # noqa: E402

sys.path.insert(0, str(HERE.parent.parent / "sim" / "input-noise"))
import noise_post  # noqa: E402

REPO = HERE.parent.parent
SELECTION = REPO / generate.SELECTION_REL

# Every ratified bound spec/target-spec.md section 2 binds today ([DR-2] and
# the CMRR row's [DR-4]); output swing carries three bounds in one row.
# The three ratified rows whose raw worst case on the ARCHIVED (lumped-netlist)
# selection misses the literal DR-0002 bound and only rounds onto it at the
# bound's written decimals (spec question 2AMLogic/sg13g2-opamp#101). Compared
# literally, they FAIL. DC gain left this list when that selection moved to the
# corrected inn-AC-grounded open-loop record (worst 38.2293 dB against 37.8 dB).
LITERAL_FAIL_IDS = ["input_noise", "offset_systematic", "swing_span"]

# (record, binding point, column, raw cell exactly AT the ratified bound once
# scaled to the bound's unit) for each of the rows above.
AT_BOUND_CELLS = [
    ("input-noise", "mos_fs_125C_1.08V", "vni_int_vrms", "0.0001089"),  # <= 108.9 µVrms
    ("input-offset", "mos_fs_125C_1.08V", "vos_null_v", "0.0219"),      # <= 21.9 mV (absmax)
    ("output-swing", "mos_ss_125C_1.08V", "swing_span_v", "0.571"),     # >= 0.571 V
]

# On the COMMITTED selection (the drawn netlist, issue #237) two ratified rows
# miss their bound outright, and the three above pass; no row misses only
# beyond its bound's written decimals.
COMMITTED_FAIL_IDS = ["swing_headroom_vdd", "swing_headroom_vss"]

RATIFIED_IDS = {
    "dc_gain", "gbw", "phase_margin", "slew_rate", "input_noise",
    "offset_systematic", "cmrr_mismatch", "psrr", "swing_headroom_vdd",
    "swing_headroom_vss", "swing_span", "quiescent_current",
}


def rows_by_id(content: dict) -> dict:
    return {row["id"]: row for row in content["rows"]}


# The committed input-offset batch record (issue #504): the null + closed-loop
# `klt sim` envelopes and the CSV/MD derived from them, selected in place of
# the harness CSV by OffsetKltAudit's fixtures.
OFFSET_BATCH_RID = "20261124-235819-4314768"
OFFSET_BATCH_FILES = {
    "csv": f"sim/input-offset/records/{OFFSET_BATCH_RID}.csv",
    "md": f"sim/input-offset/records/{OFFSET_BATCH_RID}.md",
    "netlist_snapshot": f"sim/input-offset/netlist-snapshots/{OFFSET_BATCH_RID}/opamp_core.spice",
    "null": f"sim/input-offset/klt/records/{OFFSET_BATCH_RID}.sim.json",
    "cl": f"sim/input-offset/klt/records/{OFFSET_BATCH_RID}.cl.sim.json",
    # the request and body this lumped-netlist record ran with, archived (the
    # live files carry the symmetric window and body of the drawn netlist)
    "null_request": "signoff/characterization/selections/lumped-harness/sim/input-offset/klt/offset.request.json",
    "cl_request": "sim/input-offset/klt/offset_cl.request.json",
    "null_body": "signoff/characterization/selections/lumped-harness/sim/input-offset/klt/tb_offset.body.spice",
    "cl_body": "sim/input-offset/klt/tb_offset_cl.body.spice",
}

# Issue #237: the committed batch input-offset record of the drawn netlist,
# selected by the committed selection.
COMMITTED_OFFSET_RID = "20261224-225009-47ee3d29"
COMMITTED_OFFSET_FILES = dict(
    OFFSET_BATCH_FILES,
    csv=f"sim/input-offset/records/{COMMITTED_OFFSET_RID}.csv",
    md=f"sim/input-offset/records/{COMMITTED_OFFSET_RID}.md",
    netlist_snapshot=f"sim/input-offset/netlist-snapshots/{COMMITTED_OFFSET_RID}/opamp_core.spice",
    null=f"sim/input-offset/klt/records/{COMMITTED_OFFSET_RID}.sim.json",
    cl=f"sim/input-offset/klt/records/{COMMITTED_OFFSET_RID}.cl.sim.json",
    null_request="sim/input-offset/klt/offset.request.json",
    null_body="sim/input-offset/klt/tb_offset.body.spice",
)

# Issue #502: the committed batch input-noise run on the Spot fleet (ngspice-47,
# runner klt 0.10.0) -- the record klt/records/<id>.record.json wrote beside
# the per-corner logs and spectra it pins -- selected in place of the harness
# CSV by NoiseBatchAudit's fixtures.
NOISE_BATCH_RID = "20261223-213419-134b173c"
NOISE_BATCH_KLT = f"sim/input-noise/klt/records/{NOISE_BATCH_RID}"
NOISE_BATCH_FILES = {
    "record": f"{NOISE_BATCH_KLT}.record.json",
    "csv": f"sim/input-noise/records/{NOISE_BATCH_RID}.csv",
    "md": f"sim/input-noise/records/{NOISE_BATCH_RID}.md",
    "netlist_snapshot": f"sim/input-noise/netlist-snapshots/{NOISE_BATCH_RID}/opamp_core.spice",
    "envelope": f"{NOISE_BATCH_KLT}.sim.json",
    "request": "sim/input-noise/klt/noise.request.json",
    "bench_body": "sim/input-noise/klt/tb_noise.body.spice",
}
NOISE_HARNESS_CSV = "sim/input-noise/records/20260918-203850-90844d2.csv"
# Issue #497: the selected same-DUT record a batch input-noise record joins its
# operating-point gate from (`noise_raw.batch.op_join`).
NOISE_OP_SOURCE = "slew-rate"
# The batch record's cells that differ from the harness record's in the sixth
# significant digit (fleet ngspice-47 vs the macOS harness run), every one
# within the harness CSV's own printing resolution: the five crosscheck ratios
# because the harness derived them from a six-digit logged total, the two spot
# densities because they straddle a rounding boundary. Every other cell of the
# 45 x 11 is identical at six significant digits.
NOISE_BATCH_SIXTH_DIGIT_FLIPS = {
    ("mos_tt_-40C_1.08V", "vni_int_crosscheck_ratio"),
    ("mos_ss_125C_1.20V", "vni_int_crosscheck_ratio"),
    ("mos_ff_125C_1.08V", "vni_int_crosscheck_ratio"),
    ("mos_ff_125C_1.20V", "vni_int_crosscheck_ratio"),
    ("mos_sf_125C_1.32V", "vni_10khz_v_rthz"),
    ("mos_fs_27C_1.08V", "vni_100khz_v_rthz"),
    ("mos_fs_125C_1.20V", "vni_int_crosscheck_ratio"),
}

# One row per raw-population audit a control can detach, carrying the four
# facts the detach needs: (flag suffix, record whose rewritten CSV fires the
# detach and whose population hangs off it, population key, definition check
# to drop). Each control detaches the audit of the record it edits for the
# control's OWN purpose; the matching RawAuditCase suite tests that audit.
#
# The CMRR sample population has no row: its Av0 join reads the explicitly
# selected `open-loop-ac-floating-inn` record (issue #208), not the corrected
# open-loop record, so editing the corrected gain leaves the mismatch sample
# audit attached (issue #485).
POPULATION_AUDITS = (
    ("klt",   "open-loop-ac",  "klt_raw",    "open_loop_klt_audit"),
    ("noise", "input-noise",   "noise_raw",  "noise_raw_audit"),
    ("swing", "output-swing",  "swing_raw",  "swing_raw_audit"),
    ("cmrr_psrr", "cmrr-psrr",  "cmrr_psrr_klt", "cmrr_psrr_klt_audit"),
)

# Issue #237: the selection as committed through c09e5104, when the design
# netlist was still the lumped one. The audit tests below are regression tests
# of the reader and run against it (Fixture's default); the committed state is
# read in place (InPlaceEvidence, CommittedEvidence).
LEGACY_SELECTION = "signoff/characterization/selections/lumped-harness/selection.json"
LEGACY_INVENTORY = "signoff/characterization/selections/lumped-harness/testbenches.txt"
# A committed copy of that netlist's exact bytes (sha256 4cddebec...), so an
# envelope's recorded DUT hash still matches the fixture's design netlist.
LUMPED_NETLIST = "sim/input-noise/netlist-snapshots/20260918-203850-90844d2/opamp_core.spice"
HISTORICAL_RECORDS = ("cmrr-mismatch", "input-offset-mc", "open-loop-ac-floating-inn")
HISTORICAL_ROWS = ("cmrr_mismatch", "offset_mc_3sigma", "offset_mc_total")
DR_0015 = "spec/decision-records/0015-mc-rows-superseded-evidence-across-netlist-change.md"
RELEASE = "re-graded only from drawn-netlist klt yield evidence (#105), through a deliberate selection edit"


class Fixture:
    """A minimal repo tree holding exactly the inputs the selection reads."""

    def __init__(self, legacy: bool = True) -> None:
        """`legacy` (the default): the archived lumped-netlist selection, with
        its own inventory and design netlist (issue #237). `legacy=False`: the
        committed selection, inventory and design netlist."""
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.legacy = legacy
        self.selection = json.loads(((REPO / LEGACY_SELECTION) if legacy else SELECTION).read_text(encoding="utf-8"))
        sources = {rel: REPO / rel for rel in (self.selection[k] for k in ("spec", "inventory", "pdk_pin", "design_netlist"))}
        if legacy:
            sources[self.selection["inventory"]] = REPO / LEGACY_INVENTORY
            sources[self.selection["design_netlist"]] = REPO / LUMPED_NETLIST
        files = set(sources)
        for rec in self.selection["records"].values():
            files.update(rec[f] for f in ("csv", "md", "netlist_snapshot"))
            if "draws_csv" in rec:
                files.add(rec["draws_csv"])
            if "mc_samples" in rec:
                files.update(e["path"] for e in rec["mc_samples"]["files"].values())
            for two_level in ("noise_raw", "slew_raw", "swing_raw", "swing_two_pass"):
                if two_level in rec:
                    for entry in rec[two_level]["files"].values():
                        files.update(pin["path"] for pin in entry.values())
            if "slew_klt" in rec:
                files.update(pin["path"] for pin in rec["slew_klt"]["files"].values())
            if (rec.get("noise_raw") or {}).get("batch"):
                files.update(pin["path"] for pin in rec["noise_raw"]["batch"]["files"].values())
            if "klt_raw" in rec:
                files.update(pin["path"] for pin in rec["klt_raw"]["files"].values())
            if "cmrr_psrr_klt" in rec:
                files.update(pin["path"] for pin in rec["cmrr_psrr_klt"]["files"].values())
            if "offset_klt_raw" in rec:
                files.update(pin["path"] for pin in rec["offset_klt_raw"]["files"].values())
            if "icmr_klt" in rec:
                files.update(pin["path"] for pin in rec["icmr_klt"]["files"].values())
                files.add(rec["icmr_klt"]["regression_reference"]["path"])
        files.update({generate.SELECTION_REL, generate.GENERATOR_REL})
        for rel in files:
            dst = self.root / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(sources.get(rel, REPO / rel), dst)
        self.save_selection()

    def close(self) -> None:
        self._tmp.cleanup()

    @property
    def selection_path(self) -> Path:
        return self.root / generate.SELECTION_REL

    def save_selection(self) -> None:
        self.selection_path.write_text(json.dumps(self.selection, indent=2, ensure_ascii=False), encoding="utf-8")

    def csv_path(self, key: str) -> Path:
        return self.root / self.selection["records"][key]["csv"]

    def draws_path(self, key: str) -> Path:
        return self.root / self.selection["records"][key]["draws_csv"]

    def detach_population(self, suffix: str) -> None:
        """Drop one POPULATION_AUDITS row's raw population and its definition
        check from the selection.

        The shared body of the three named detach methods below; each of those
        records WHY its own control detaches, which is the part that differs.
        """
        _, record, population, check = next(r for r in POPULATION_AUDITS if r[0] == suffix)
        rec = self.selection["records"][record]
        rec.pop(population, None)
        rec["definition_checks"] = [c for c in rec.get("definition_checks", []) if c != check]
        self.save_selection()

    keep_klt_audit = False

    def detach_klt_population(self) -> None:
        """Controls that perturb the open-loop summary for THEIR OWN purpose
        (a bound comparison) drop the raw klt-envelope audit (issue #101);
        KltRawAudit tests that audit itself. The corrected record's prose names
        no ngspice (the envelopes do), so the detached fixture's copy states
        the pinned one, as a real legacy record's does."""
        self.detach_population("klt")
        rec = self.selection["records"]["open-loop-ac"]
        md = self.root / rec["md"]
        md.write_text(md.read_text(encoding="utf-8") + "\nRan on ngspice-46.\n", encoding="utf-8")
        rec["md_sha256"] = generate.sha256_file(md)
        self.save_selection()

    keep_cmrr_psrr_audit = False

    def detach_cmrr_psrr_population(self) -> None:
        """Controls that perturb the cmrr-psrr summary for THEIR OWN purpose
        (a bound comparison) drop the batch-envelope audit (issue #514);
        CmrrPsrrKltAudit tests that audit itself."""
        self.detach_population("cmrr_psrr")

    keep_noise_audit = False

    def detach_noise_population(self) -> None:
        """Controls that perturb the input-noise summary for THEIR OWN purpose
        (a bound comparison) drop the raw-noise audit (issue #213);
        NoiseRawAudit tests that audit itself."""
        self.detach_population("noise")

    keep_swing_audit = False

    def detach_swing_population(self) -> None:
        """Controls that perturb the output-swing summary for THEIR OWN purpose
        (a bound comparison) drop the raw-curve audit (issue #230);
        SwingRawAudit tests that audit itself."""
        self.detach_population("swing")

    def rewrite_csv(self, key: str, transform, repin: bool = True) -> None:
        for suffix, record, *_ in POPULATION_AUDITS:
            if key == record and not getattr(self, f"keep_{suffix}_audit"):
                getattr(self, f"detach_{suffix}_population")()
        path = self.csv_path(key)
        lines = path.read_text(encoding="utf-8").splitlines()
        path.write_text("\n".join(transform(lines)) + "\n", encoding="utf-8")
        if repin:
            self.selection["records"][key]["csv_sha256"] = generate.sha256_file(path)
            self.save_selection()

    def rewrite_draws(self, key: str, transform, repin: bool = True) -> None:
        """Rewrite the record's pinned draws population (deliberate re-selection)."""
        path = self.draws_path(key)
        lines = path.read_text(encoding="utf-8").splitlines()
        path.write_text("\n".join(transform(lines)) + "\n", encoding="utf-8")
        if repin:
            self.selection["records"][key]["draws_csv_sha256"] = generate.sha256_file(path)
            self.save_selection()

    def set_draw_cell(self, key: str, point_id: str, draw_index: int, column: str, value: str, repin: bool = True) -> None:
        def transform(lines):
            header = lines[0].split(",")
            idx = header.index(column)
            draw_col = header.index("draw_index")
            out = [lines[0]]
            for line in lines[1:]:
                cells = line.split(",")
                if cells[0] == point_id and cells[draw_col] == str(draw_index):
                    cells[idx] = value
                out.append(",".join(cells))
            return out

        self.rewrite_draws(key, transform, repin)

    def set_cell(self, key: str, point_id: str, column: str, value: str, repin: bool = True) -> None:
        def transform(lines):
            header = lines[0].split(",")
            idx = header.index(column)
            out = [lines[0]]
            for line in lines[1:]:
                cells = line.split(",")
                if cells[0] == point_id:
                    cells[idx] = value
                out.append(",".join(cells))
            return out

        self.rewrite_csv(key, transform, repin)

    def build(self) -> dict:
        return generate.build_content(self.root, self.selection_path)

    def select_offset_batch_record(self) -> None:
        """Swap the selected `input-offset` record from the harness CSV to the
        committed batch record (issue #504): copy its artifacts in, pin every
        hash from the real repo, and repoint the item 9 inventory line at the
        new CSV (a real flip edits the same two files; nothing else moves --
        the rows keep naming the `input-offset` key)."""
        files = COMMITTED_OFFSET_FILES if not self.legacy else OFFSET_BATCH_FILES
        for rel in files.values():
            dst = self.root / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(REPO / rel, dst)
        if self.legacy:
            # the live body and request moved on with #237 (symmetric window);
            # point the archived envelope at the archived copies it ran with
            env = self.root / files["null"]
            doc = json.loads(env.read_text(encoding="utf-8"))
            live = "sim/input-offset/klt/tb_offset.body.spice"
            doc["netlist"]["path"] = files["null_body"]
            for entry in doc["environment"]["netlist_closure"]:
                if entry["path"] == live:
                    entry["path"] = files["null_body"]
            env.write_text(json.dumps(doc), encoding="utf-8")
        harness_csv = self.selection["records"]["input-offset"]["csv"]
        self.selection["records"]["input-offset"] = {
            "csv": files["csv"],
            "csv_sha256": generate.sha256_file(REPO / files["csv"]),
            "md": files["md"],
            "md_sha256": generate.sha256_file(REPO / files["md"]),
            "netlist_snapshot": files["netlist_snapshot"],
            "grid": "pvt45",
            "valid_when": [["op_pass", "==", "1"], ["xcheck_pass", "==", "1"]],
            "definition_checks": ["offset_magnitude", "offset_klt_audit"],
            "offset_klt_raw": {
                "av0_join": "open-loop-ac",
                "files": {k: {"path": p, "sha256": generate.sha256_file(self.root / p)}
                          for k, p in files.items()
                          if k in {"null", "cl", "null_request", "cl_request", "null_body", "cl_body"}},
            },
        }
        self.save_selection()
        inv = self.root / "signoff" / "evidence" / "testbenches.txt"
        inv.write_text(inv.read_text(encoding="utf-8").replace(harness_csv, files["csv"]), encoding="utf-8")

    def select_noise_batch_record(self) -> None:
        """Swap the selected `input-noise` record from the harness CSV to the
        committed batch record (issue #502): copy in what its selection entry
        (`klt/records/<id>.record.json`) names -- the CSV/MD and DUT snapshot,
        the envelope, request and bench body, and every per-corner log and
        spectrum it pins, each already carrying its real sha256 -- and repoint
        the item 9 inventory line at the new CSV (a real flip edits the same
        two files; nothing else moves)."""
        entry = json.loads((REPO / NOISE_BATCH_FILES["record"]).read_text(encoding="utf-8"))["record"]
        noise = entry["noise_raw"]
        rels = [entry[k] for k in ("csv", "md", "netlist_snapshot")]
        rels += [pin["path"] for pin in noise["batch"]["files"].values()]
        rels += [pin["path"] for pins in noise["files"].values() for pin in pins.values()]
        for rel in rels:
            dst = self.root / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(REPO / rel, dst)
        # Issue #497: the committed entry predates the operating-point join; a
        # batch noise record is never graded without one. The harness slew
        # record is the committed same-DUT source (closed-loop follower at DC,
        # vout/vd1/vd2/vtail per point, audited by slew_raw_audit).
        entry["noise_raw"]["batch"]["op_join"] = NOISE_OP_SOURCE
        self.selection["records"]["input-noise"] = entry
        self.save_selection()
        inv = self.root / "signoff" / "evidence" / "testbenches.txt"
        inv.write_text(
            inv.read_text(encoding="utf-8").replace(NOISE_HARNESS_CSV, entry["csv"]), encoding="utf-8")

    def heal_precision_rows(self) -> None:
        """Set the four literal-FAIL binding points exactly AT their bound.

        Gives an all-PASS baseline (and is itself the exactly-at-bound
        control), so a control below can show that ONE perturbation is what
        moves a row or the report off PASS.
        """
        for key, pid, column, value in AT_BOUND_CELLS:
            self.set_measurement(key, pid, column, value)

    def set_measurement(self, key: str, point_id: str, column: str, value: str) -> None:
        """set_cell, keeping a record's own derived columns consistent so the
        perturbation reaches the bound comparison, not a definition check."""
        self.set_cell(key, point_id, column, value)
        if (key, column) == ("input-offset", "vos_null_v"):
            self.set_cell(key, point_id, "vos_abs_v", value.lstrip("-"))

    @contextlib.contextmanager
    def restore_csv(self, key: str):
        """Snapshot the record's selection entry and its CSV/Markdown bytes,
        and restore them on exit so a CSV-mutation subTest needs no fresh
        Fixture. The entry snapshot covers `rewrite_csv`'s auto-detach of the
        record's raw population and the repinned hashes; the Markdown bytes
        cover `detach_klt_population`'s prose append."""
        rec = self.selection["records"][key]
        snapshot = json.loads(json.dumps(rec))
        saved = [(self.root / rec[rel], (self.root / rec[rel]).read_bytes()) for rel in ("csv", "md")]
        try:
            yield
        finally:
            for path, original in saved:
                path.write_bytes(original)
            self.selection["records"][key] = snapshot
            self.save_selection()


class InPlaceEvidence:
    """The committed evidence read in place behind a private selection file.

    What a control needs when it changes only the selection (issue #581):
    `build_content` resolves every record against its repo argument, so no
    evidence is copied. Deliberately offers no `rewrite_*`/`set_*`/`detach_*`
    editing -- a control that edits a source file needs a `Fixture`."""

    def __init__(self, legacy: bool = True) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = REPO
        self.selection = json.loads(((REPO / LEGACY_SELECTION) if legacy else SELECTION).read_text(encoding="utf-8"))
        if legacy:
            self.selection["inventory"] = LEGACY_INVENTORY
            self.selection["design_netlist"] = LUMPED_NETLIST
        self.selection_path = Path(self._tmp.name) / "selection.json"
        self.save_selection()

    def close(self) -> None:
        self._tmp.cleanup()

    def save_selection(self) -> None:
        self.selection_path.write_text(json.dumps(self.selection, indent=2, ensure_ascii=False), encoding="utf-8")

    def csv_path(self, key: str) -> Path:
        return self.root / self.selection["records"][key]["csv"]

    def build(self) -> dict:
        return generate.build_content(self.root, self.selection_path)


def in_place(test):
    """Read committed evidence with a private selection."""
    test.in_place = True
    return test


def no_fixture(test):
    """Run without allocating an evidence fixture."""
    test.no_fixture = True
    return test


class EvidenceCase(unittest.TestCase):
    SUPPORTS_IN_PLACE = True
    # The audit suites are regression tests of the reader on the archived
    # lumped-netlist selection (issue #237); a suite about the committed
    # selection sets False.
    LEGACY = True

    def setUp(self) -> None:
        test = getattr(self, self._testMethodName)
        if getattr(test, "no_fixture", False):
            self.fx = None
        elif self.SUPPORTS_IN_PLACE and getattr(test, "in_place", False):
            self.fx = InPlaceEvidence(legacy=self.LEGACY)
        else:
            self.fx = Fixture(legacy=self.LEGACY)

    def tearDown(self) -> None:
        if self.fx is not None:
            self.fx.close()


class CommittedEvidence(unittest.TestCase):
    """The committed selection against the committed evidence."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.content = generate.build_content(REPO, SELECTION)

    def test_every_ratified_row_present_with_source_binding_units_verdict(self):
        rows = rows_by_id(self.content)
        self.assertEqual({rid for rid, r in rows.items() if r["class"] == "ratified"}, RATIFIED_IDS)
        for rid in RATIFIED_IDS:
            row = rows[rid]
            self.assertTrue(row["unit"], rid)
            self.assertTrue(row["load"], rid)
            self.assertTrue(row["decision_record"], rid)
            self.assertTrue(row["source"]["csv_sha256"].startswith("sha256:"), rid)
            self.assertTrue(row["measured_worst"]["point"], rid)
            self.assertEqual(row["coverage"]["valid"], row["coverage"]["expected"], rid)
            expected = "FAIL" if rid in COMMITTED_FAIL_IDS else "UNVERIFIED" if rid in HISTORICAL_ROWS else "PASS"
            self.assertEqual(row["verdict"], expected, rid)

    def test_overall_fail_and_spec_and_inventory_fully_covered(self):
        # Literal comparison: the committed evidence misses two ratified swing
        # bounds as written, so the report must not PASS.
        self.assertEqual(self.content["overall"]["verdict"], "FAIL")
        # 12 ratified rows: two swing headrooms FAIL, cmrr_mismatch is UNVERIFIED
        self.assertEqual(self.content["overall"]["ratified_pass"], len(RATIFIED_IDS) - len(COMMITTED_FAIL_IDS) - 1)
        self.assertEqual(self.content["errors"], [])
        self.assertEqual(self.content["overall"]["unverified_rows"], list(HISTORICAL_ROWS))
        self.assertTrue(all(r["covered"] for r in self.content["spec_coverage"]))
        self.assertTrue(all(r["covered"] for r in self.content["inventory_coverage"]))

    def test_unratified_and_pending_rows_are_separate(self):
        rows = rows_by_id(self.content)
        for rid in ("icmr_span", "icmr_lower", "icmr_upper"):
            self.assertEqual(rows[rid]["class"], "measured")
            self.assertEqual(rows[rid]["verdict"], "MEASURED")
            self.assertNotIn("bound", rows[rid])
        for rid in ("offset_mc_3sigma", "offset_mc_total"):
            self.assertEqual(rows[rid]["class"], "measured")
            self.assertEqual(rows[rid]["verdict"], "UNVERIFIED", rid)
            self.assertNotIn("bound", rows[rid])
        self.assertEqual(rows["area"]["verdict"], "PENDING")
        self.assertFalse(rows["cmrr_systematic"]["binding"])

    def test_offset_systematic_and_statistical_are_distinct_and_mc_is_fixed_supply(self):
        rows = rows_by_id(self.content)
        self.assertEqual(rows["offset_systematic"]["source"]["record"], "input-offset")
        self.assertEqual(rows["offset_mc_3sigma"]["source"]["record"], "input-offset-mc")
        self.assertEqual(rows["offset_mc_3sigma"]["coverage"]["grid"], "offset_mc15")
        self.assertTrue(rows["offset_mc_3sigma"]["measured_worst"]["point"].endswith("_1.20V"))
        self.assertTrue(any("FIXED 1.20 V" in c for c in self.content["caveats"]))

    def test_mc_summary_statistics_follow_from_the_pinned_draws(self):
        # Issue #199: the selected campaign's published statistics must be
        # derivable from its hash-pinned draws population, at the bench's
        # printf %.9g serialization, or the record is an error.
        draws = self.content["sources"]["input-offset-mc"]["draws"]
        self.assertEqual(draws["status"], "verified")
        self.assertEqual(draws["points"], 16)  # 15 mismatch points + negctrl
        self.assertEqual(draws["draws"], 4800)
        self.assertEqual(draws["passing_draws"], 4800)
        self.assertEqual(self.content["errors"], [])
        self.assertNotIn("input-offset-mc", self.content["environment"]["pdk_provenance"]["error"])

    def test_binding_points_match_spec_prose(self):
        rows = rows_by_id(self.content)
        self.assertEqual(rows["dc_gain"]["measured_worst"]["point"], "mos_fs_125C_1.08V")
        # cmrr_mismatch keeps the figures of the lumped campaign as labelled context.
        self.assertEqual(rows["cmrr_mismatch"]["measured_worst"]["point"], "mos_ss_-40C_1.08V")
        self.assertEqual(rows["cmrr_mismatch"]["verdict"], "UNVERIFIED")
        self.assertNotIn("meets_bound", rows["cmrr_mismatch"])
        # On the drawn netlist both bind at the slow corner (issue #237).
        self.assertEqual(rows["psrr"]["measured_worst"]["point"], "mos_ss_-40C_1.08V")
        self.assertEqual(rows["quiescent_current"]["measured_worst"]["point"], "mos_ff_125C_1.32V")

    def test_failures_are_graded_fail_and_disclosed(self):
        rows = rows_by_id(self.content)
        self.assertEqual(self.content["overall"]["fail_only_beyond_written_decimals"], [])
        expected = {
            "swing_headroom_vdd": ("200.342314", "mos_ff_-40C_1.08V", 30),
            "swing_headroom_vss": ("125.805897", "mos_fs_-40C_1.08V", 15),
        }
        self.assertEqual(sorted(expected), COMMITTED_FAIL_IDS)
        for rid, (value, point, violating) in expected.items():
            row = rows[rid]
            self.assertEqual(row["verdict"], "FAIL", rid)
            self.assertFalse(row["meets_bound"], rid)
            self.assertEqual(len(row["violating_points"]), violating, rid)
            self.assertIn(point, row["violating_points"], rid)
            self.assertEqual((row["measured_worst"]["value"], row["measured_worst"]["point"]), (value, point), rid)
            self.assertTrue(row["measured_worst"]["raw_margin"].startswith("-"), rid)
        # the three literal misses of the lumped records pass on the drawn netlist
        for rid in LITERAL_FAIL_IDS:
            self.assertEqual(rows[rid]["verdict"], "PASS", rid)

    def test_comparison_rule_is_literal(self):
        rule = self.content["comparison_rule"]
        self.assertIn("compared literally", rule)
        self.assertIn("never gates a verdict", rule)
        self.assertTrue(any("#101" in c for c in self.content["caveats"]))

    def test_committed_raw_populations_audit_offline(self):
        errors = list(self.content["errors"])
        for row in self.content["rows"]:
            errors.extend(row["errors"])
        self.assertEqual(errors, [])

        # every deterministic record is selected from batch `klt sim` evidence of
        # the drawn netlist and audited offline (issue #497, DR 0008)
        for bench, raw_key, check in (
            ("open-loop-ac", "klt_raw", "open_loop_klt_audit"),
            ("slew-rate", "slew_klt", "slew_klt_audit"),
            ("input-noise", "noise_raw", "noise_raw_audit"),
            ("input-offset", "offset_klt_raw", "offset_klt_audit"),
            ("cmrr-psrr", "cmrr_psrr_klt", "cmrr_psrr_klt_audit"),
            ("output-swing", "swing_two_pass", "swing_raw_audit"),
            ("input-cmr", "icmr_klt", "icmr_klt_audit"),
        ):
            with self.subTest(bench=bench):
                source = self.content["sources"][bench]
                raw = source[raw_key]
                self.assertEqual((raw["status"], raw["points"]), ("verified", 45))
                self.assertTrue(raw["pins_sha256"].startswith("sha256:"))
                self.assertIn(check, source["definition_checks"])
                self.assertEqual(source["valid_points"], 45)
                self.assertNotIn("historical", source)
                for name in ("dc_continuity",):
                    self.assertNotIn(name, raw)

    def test_report_exposes_raw_audit_rules_and_status(self):
        md = generate.render_markdown(generate.make_report(self.content, "20260101-000000-abcd", REPO))
        for rule_key, rule_fragment in (
            ("klt_audit_rule", "Open-loop `klt sim` raw-evidence audit"),
            ("noise_audit_rule", "Input-noise raw-evidence audit"),
            ("slew_audit_rule", "Slew-rate raw-evidence audit"),
            ("swing_audit_rule", "Output-swing raw-evidence audit"),
            ("slew_klt_audit_rule", "Slew-rate batch-envelope audit"),
            ("noise_klt_audit_rule", "Batch noise evidence"),
            ("offset_klt_audit_rule", "Input-offset `klt sim` raw-evidence audit"),
            ("cmrr_psrr_klt_audit_rule", "CMRR/PSRR batch-envelope audit"),
            ("icmr_klt_audit_rule", "Input-common-mode-range batch-envelope audit"),
            ("historical_rule", "historical"),
        ):
            with self.subTest(rule=rule_key):
                self.assertIn(rule_fragment, self.content[rule_key])
                # the harness-waveform slew rule is carried, not rendered: no
                # selected record pins `slew_raw`
                if rule_key != "slew_audit_rule":
                    self.assertEqual(md.count(self.content[rule_key]), 1)
        for fragment in ("UNVERIFIED", "DR-0015", "swing_two_pass", "slew_klt", "offset_klt_raw"):
            self.assertIn(fragment, md)

    def test_reproduction_is_deterministic_apart_from_metadata(self):
        again = generate.build_content(REPO, SELECTION)
        self.assertEqual(generate.canonical_json(self.content), generate.canonical_json(again))
        a = generate.make_report(self.content, "20000101-000000-aaaaaaa", REPO)
        b = generate.make_report(again, "20990101-000000-bbbbbbb", REPO)
        self.assertEqual(a["content_sha256"], b["content_sha256"])
        strip = lambda md: md.split("## Reproduce", 1)[1]  # noqa: E731
        self.assertEqual(strip(generate.render_markdown(a)), strip(generate.render_markdown(b)))

    def test_minted_json_and_markdown_have_matching_record_ids(self):
        reports = REPO / generate.REPORTS_REL
        json_ids = {p.stem for p in reports.glob("*.json") if p.is_file()}
        markdown_ids = {p.stem for p in reports.glob("*.md") if p.is_file()}
        self.assertSetEqual(json_ids, markdown_ids)

    def test_committed_report_reproduces(self):
        if generate.latest_report(REPO / generate.REPORTS_REL) is None:
            self.skipTest("no report minted yet")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            rc = generate.check(REPO, SELECTION, None)
        self.assertEqual(rc, 0, out.getvalue())

    def test_swing_report_reproduction_uses_its_bundle_selection_and_store(self):
        selection = Path("signoff/characterization/selections/swing-two-pass/selection.json")
        store = selection.parent / "reports"
        record = generate.latest_report(REPO / store)
        report = json.loads(record.read_text())
        markdown = generate.render_markdown(report)
        self.assertEqual(markdown, record.with_suffix(".md").read_text())
        commands = markdown.split("```bash\n", 1)[1].split("```", 1)[0]
        bundle = Path(report["content"]["sources"]["output-swing"]["csv"]).parent
        self.assertIn(f"klt artifact get manifests/artifacts/{bundle.name}.manifest.json", commands)
        self.assertIn("tar -xkzf", commands)
        calls = [shlex.split(line, comments=True) for line in commands.splitlines() if line.startswith("python3 ")]
        render = ["python3", generate.GENERATOR_REL, "--selection", str(selection), "--reports-dir", str(store)]
        self.assertIn(render, calls)
        self.assertIn([*render, "--check", str(record.relative_to(REPO))], calls)


IDENTITY_FIELDS = frozenset({"identity_sha256", "osdi_manifest_sha256", "osdi_source", "osdi_runner_sha256"})


class PdkProvenance(EvidenceCase):
    """Issue #191: selected records pin a run-time PDK/model identity sidecar."""

    KEY = "input-noise"

    def setUp(self) -> None:
        super().setUp()
        if self.fx is None:
            return
        self.rec = self.fx.selection["records"][self.KEY]
        self.side_rel = str(Path(self.rec["csv"]).with_suffix(".env.json"))
        if isinstance(self.fx, InPlaceEvidence):
            return
        self.pdk = tempfile.TemporaryDirectory()
        self.addCleanup(self.pdk.cleanup)
        sys.path.insert(0, str(REPO / "sim" / "tools"))
        import env_identity
        import test_env_identity

        self.ei = env_identity
        test_env_identity.make_install(Path(self.pdk.name))
        self.pin = json.loads((self.fx.root / self.fx.selection["pdk_pin"]).read_text(encoding="utf-8"))
        self.record_id = Path(self.rec["csv"]).stem

    def select(self, sidecar: dict | str) -> None:
        path = self.fx.root / self.side_rel
        path.write_text(sidecar if isinstance(sidecar, str) else json.dumps(sidecar), encoding="utf-8")
        self.rec["env_sidecar"] = self.side_rel
        self.rec["env_sidecar_sha256"] = generate.sha256_file(path)
        self.fx.save_selection()

    def good(self) -> dict:
        return self.ei.capture(Path(self.pdk.name), "ihp-sg13g2", self.pin, self.record_id, "ngspice-46")

    def prov(self, content: dict, key: str | None = None) -> dict:
        return content["sources"][key or self.KEY]["pdk_provenance"]

    @in_place
    def test_committed_records_without_sidecar_are_visibly_legacy(self):
        content = self.fx.build()
        env = content["environment"]["pdk_provenance"]
        self.assertEqual(len(env["legacy_unverified"]), len(content["sources"]))
        self.assertFalse(env["pdk_reproducibility_verified"])
        md = generate.render_markdown(generate.make_report(content, None, self.fx.root))
        self.assertIn("legacy-unverified", md)
        self.assertIn("NOT claimed", md)
        self.assertEqual(content["overall"]["verdict"], "FAIL")  # electrical verdict unchanged

    def test_valid_sidecar_is_verified_and_shown(self):
        self.select(self.good())
        content = self.fx.build()
        self.assertEqual(self.prov(content)["status"], "verified")
        self.assertIn(self.KEY, content["environment"]["pdk_provenance"]["verified"])
        self.assertEqual(content["overall"]["verdict"], "FAIL")
        self.assertEqual(content["errors"], [])
        self.assertIn("verified 1", generate.render_markdown(generate.make_report(content, None, self.fx.root)))

    def assert_provenance_error(self, text: str) -> None:
        content = self.fx.build()
        self.assertEqual(self.prov(content)["status"], "error")
        row = rows_by_id(content)["input_noise"]
        self.assertEqual(row["verdict"], "ERROR")
        self.assertTrue(any("PDK provenance error" in e and text in e for e in row["errors"]), row["errors"])
        self.assertFalse(content["environment"]["pdk_provenance"]["pdk_reproducibility_verified"])

    def test_missing_sidecar_is_error(self):
        self.select(self.good())
        (self.fx.root / self.side_rel).unlink()
        self.assert_provenance_error("missing environment sidecar")

    def test_unpinned_change_is_error(self):
        self.select(self.good())
        path = self.fx.root / self.side_rel
        path.write_text(path.read_text(encoding="utf-8") + " ", encoding="utf-8")
        self.assert_provenance_error("does not match its selection pin")

    def test_malformed_sidecar_is_error(self):
        self.select("{not json")
        self.assert_provenance_error("not valid JSON")
        self.select({"schema": self.ei.SCHEMA})
        self.assert_provenance_error("malformed")

    def test_tampered_sidecar_repinned_is_error(self):
        side = self.good()
        side["models"]["files"][0]["sha256"] = "1" * 64
        self.select(side)
        self.assert_provenance_error("tampered")

    def test_sidecar_of_another_record_is_error(self):
        side = self.good()
        side["record_id"] = "20260101-000000-0000000"
        self.select(side)
        self.assert_provenance_error("bound to record")

    def test_configuration_release_change_cannot_relabel_records_as_verified(self):
        self.select(self.good())
        pin_path = self.fx.root / self.fx.selection["pdk_pin"]
        self.pin["release_tag"] = "v0.4.0"
        pin_path.write_text(json.dumps(self.pin), encoding="utf-8")
        self.assert_provenance_error("incompatible")

    def test_incompatible_observed_install_is_error(self):
        side = self.good()
        side["observed"]["release_marker"] = "0.2.9"
        side["identity_sha256"] = self.ei.identity_of(side["models"]["files"], side["osdi"])
        self.select(side)
        self.assert_provenance_error("observed install release")

    def test_manifest_sidecar_reports_exactly_the_build_manifest_identity(self):
        """Issue #720 control: a schema-1 sidecar's `verified` block is
        unchanged -- the build-manifest digest under its own key, and no
        runner-identity field; the Sources table cell is unchanged too."""
        side = self.good()
        self.select(side)
        content = self.fx.build()
        self.assertEqual(self.prov(content), {
            "status": "verified",
            "sidecar": self.side_rel,
            "sidecar_sha256": generate.sha256_file(self.fx.root / self.side_rel),
            "identity_sha256": side["identity_sha256"],
            "observed_release_marker": "0.3.0",
            "configured_release": f"{self.pin['source']} {self.pin['release_tag']}",
            "model_files": len(side["models"]["files"]),
            "osdi_manifest_sha256": side["osdi"]["manifest_sha256"],
        })
        md = generate.render_markdown(generate.make_report(content, None, self.fx.root))
        row = next(line for line in md.splitlines() if line.startswith(f"| {self.KEY} |"))
        self.assertIn(f"| ngspice-46 | verified (`{side['identity_sha256'][:12]}`) |", row)

    def test_runner_block_beside_the_manifest_identity_is_error(self):
        """Issue #720: a schema-1 sidecar carrying the runner form of `osdi` is
        a wrong-schema sidecar. The reader reports it naming the field; it
        never crashes on the digest map it must not read."""
        digests = {name: "0" * 64 for name in self.ei.REQUIRED_OSDI_FILES}
        needle = "osdi.source and osdi.digests must be absent"
        for label, mutate, expected in (
            ("a runner source beside the manifest", lambda o: o.update(source="runner"), [needle]),
            ("a malformed runner digest map", lambda o: o.update(source="runner", digests="not a map"), [needle]),
            ("a well-formed runner digest map", lambda o: o.update(source="runner", digests=digests), [needle]),
            ("a digest map without the source", lambda o: o.update(digests=digests), [needle]),
            (
                "no manifest digest, a runner block instead",
                lambda o: (o.pop("manifest_sha256"), o.update(source="runner", digests="not a map")),
                ["no OSDI build-manifest identity (osdi.manifest_sha256)", needle],
            ),
        ):
            with self.subTest(defect=label):
                side = self.good()
                mutate(side["osdi"])
                self.select(side)
                for fragment in expected:
                    self.assert_named_provenance_error(fragment)

    def assert_named_provenance_error(self, *needles: str) -> str:
        """Build, and require ONE record error to name the record, the sidecar
        and every fragment of `needles`; a failed sidecar records no identity."""
        content = self.fx.build()
        prov = self.prov(content)
        self.assertEqual(prov["status"], "error")
        self.assertFalse(IDENTITY_FIELDS & set(prov), prov)
        self.assertEqual(rows_by_id(content)["input_noise"]["verdict"], "ERROR")
        errors = content["errors"] + [e for row in content["rows"] for e in row["errors"]]
        head = f"record {self.KEY}: PDK provenance error: {self.side_rel}: "
        hit = [e for e in errors if e.startswith(head) and all(n in e for n in needles)]
        self.assertTrue(hit, (needles, errors))
        return hit[0]

    @in_place
    def test_sidecar_pin_must_come_in_pairs(self):
        self.rec["env_sidecar"] = self.side_rel
        self.fx.save_selection()
        with self.assertRaises(generate.SelectionError):
            self.fx.build()

    def test_mint_refuses_provenance_error(self):
        self.select("{not json")
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(generate.mint(self.fx.root, self.fx.selection_path), 1)


class NegativeControls(EvidenceCase):
    def test_fixture_reproduces_committed_verdict(self):
        content = self.fx.build()
        self.assertEqual(content["overall"]["verdict"], "FAIL")
        self.assertEqual(sorted(r["id"] for r in content["rows"] if r["verdict"] == "FAIL"), LITERAL_FAIL_IDS)

    def test_exactly_at_bound_passes(self):
        # Each of the four binding points set exactly to its bound (both >=
        # and <= ops, and the absmax offset row): equality meets the bound.
        self.fx.heal_precision_rows()
        content = self.fx.build()
        rows = rows_by_id(content)
        for rid in LITERAL_FAIL_IDS:
            self.assertEqual(rows[rid]["verdict"], "PASS", rid)
            self.assertEqual(Decimal(rows[rid]["measured_worst"]["raw_margin"]), 0, rid)
        self.assertEqual(content["overall"]["verdict"], "PASS")
        self.assertEqual(content["overall"]["fail_only_beyond_written_decimals"], [])

    def test_edge_of_bound_values_fail_even_if_they_round_onto_the_bound(self):
        # Values a hair past the bound -- including ones that round onto it at
        # the bound's written decimals -- must FAIL, from an all-PASS baseline.
        cases = [
            ("phase_margin", "open-loop-ac", "mos_tt_27C_1.20V", "pm_deg", "59.9"),     # >= 60
            ("phase_margin", "open-loop-ac", "mos_tt_27C_1.20V", "pm_deg", "59.5"),     # rounds to 60
            ("phase_margin", "open-loop-ac", "mos_tt_27C_1.20V", "pm_deg", "59.9999"),
            ("dc_gain", "open-loop-ac", "mos_tt_27C_1.20V", "av0_db", "37.79"),         # >= 37.8
            ("dc_gain", "open-loop-ac", "mos_tt_27C_1.20V", "av0_db", "37.75"),         # rounds to 37.8
            ("gbw", "open-loop-ac", "mos_tt_27C_1.20V", "gbw_hz", "4739999"),           # >= 4.74 MHz
            ("input_noise", "input-noise", "mos_tt_27C_1.20V", "vni_int_vrms", "0.00010890001"),  # <= 108.9 µVrms
            ("offset_systematic", "input-offset", "mos_tt_27C_1.20V", "vos_null_v", "-0.02190001"),  # |x| <= 21.9 mV
            ("swing_span", "output-swing", "mos_tt_27C_1.20V", "swing_span_v", "0.5709999"),  # >= 0.571 V
        ]
        self.fx.heal_precision_rows()
        rows = rows_by_id(self.fx.build())
        for rid in {rid for rid, *_ in cases}:
            self.assertEqual(rows[rid]["verdict"], "PASS", rid)
        for rid, key, pid, column, value in cases:
            with self.subTest(row=rid, value=value), self.fx.restore_csv(key):
                self.fx.set_measurement(key, pid, column, value)
                content = self.fx.build()
                row = rows_by_id(content)[rid]
                self.assertEqual(row["verdict"], "FAIL")
                self.assertTrue(row["coverage"]["complete"])
                self.assertEqual(row["violating_points"], [pid])
                self.assertEqual(content["overall"]["verdict"], "FAIL")
                if key == "open-loop-ac":
                    # Editing the corrected open-loop record (here: the
                    # dc_gain bound) leaves the mismatch sample audit
                    # attached and verified: the CMRR Av0 join reads
                    # `open-loop-ac-floating-inn`, not this record.
                    samples = content["sources"]["cmrr-mismatch"]["samples"]
                    self.assertEqual(samples["status"], "verified")
                    self.assertEqual((samples["files"], samples["draws"]), (45, 45 * 300))

    def test_removed_corner_is_incomplete_not_pass(self):
        # Drop every mos_ss point from the open-loop record: the remaining
        # points all still meet their bounds, so only completeness can catch it.
        self.fx.heal_precision_rows()
        self.fx.rewrite_csv("open-loop-ac", lambda ls: [l for l in ls if not l.startswith("mos_ss_")])
        content = self.fx.build()
        row = rows_by_id(content)["dc_gain"]
        self.assertEqual(row["verdict"], "INCOMPLETE")
        self.assertTrue(row["meets_bound"])
        self.assertEqual(len(row["coverage"]["missing"]), 9)
        self.assertFalse(row["coverage"]["complete"])
        self.assertEqual(content["overall"]["verdict"], "INCOMPLETE")

    def test_injected_failing_point_is_fail_while_complete(self):
        self.fx.heal_precision_rows()
        self.assertEqual(self.fx.build()["overall"]["verdict"], "PASS")
        self.fx.set_cell("open-loop-ac", "mos_tt_27C_1.20V", "pm_deg", "55.0")
        content = self.fx.build()
        row = rows_by_id(content)["phase_margin"]
        self.assertEqual(row["verdict"], "FAIL")
        self.assertTrue(row["coverage"]["complete"])
        self.assertEqual(row["violating_points"], ["mos_tt_27C_1.20V"])
        self.assertEqual(row["measured_worst"]["point"], "mos_tt_27C_1.20V")
        self.assertEqual(content["overall"]["verdict"], "FAIL")

    def test_failed_simulation_point_cannot_pass(self):
        # A point the bench itself flagged as failed: its (good-looking)
        # value must not count, and the row must say so.
        self.fx.set_cell("slew-rate", "mos_ss_-40C_1.08V", "drive_pass", "0")
        row = rows_by_id(self.fx.build())["slew_rate"]
        self.assertEqual(row["verdict"], "INCOMPLETE")
        self.assertIn("mos_ss_-40C_1.08V", row["coverage"]["invalid"])
        self.assertNotEqual(row["measured_worst"]["point"], "mos_ss_-40C_1.08V")

    def test_failing_point_in_incomplete_grid_still_fails(self):
        self.fx.rewrite_csv("cmrr-psrr", lambda ls: [l for l in ls if not l.startswith("mos_ff_125C")])
        self.fx.set_cell("cmrr-psrr", "mos_tt_27C_1.20V", "psrr_db", "1.0")
        row = rows_by_id(self.fx.build())["psrr"]
        self.assertEqual(row["verdict"], "FAIL")
        self.assertFalse(row["coverage"]["complete"])

    def test_superseded_row_failure_does_not_fail_report(self):
        self.fx.heal_precision_rows()
        self.fx.set_cell("cmrr-psrr", "mos_tt_27C_1.20V", "cmrr_db", "10.0")
        content = self.fx.build()
        self.assertEqual(rows_by_id(content)["cmrr_systematic"]["verdict"], "FAIL")
        self.assertEqual(content["overall"]["verdict"], "PASS")

    def test_duplicate_point_id_is_error(self):
        def dup(lines):
            return lines + [next(l for l in lines if l.startswith("mos_tt_27C_1.20V,"))]

        self.fx.rewrite_csv("input-noise", dup)
        content = self.fx.build()
        row = rows_by_id(content)["input_noise"]
        self.assertEqual(row["verdict"], "ERROR")
        self.assertTrue(any("duplicate point_id" in e for e in row["errors"]))
        self.assertEqual(content["overall"]["verdict"], "ERROR")

    def test_non_finite_measurement_is_error(self):
        for bad in ("nan", "inf", "-Infinity", "", "garbage"):
            with self.subTest(value=bad), self.fx.restore_csv("output-swing"):
                self.fx.set_cell("output-swing", "mos_tt_27C_1.20V", "swing_span_v", bad)
                row = rows_by_id(self.fx.build())["swing_span"]
                self.assertEqual(row["verdict"], "ERROR")
                self.assertTrue(any("mos_tt_27C_1.20V" in e for e in row["errors"]))

    def test_missing_record_is_error(self):
        self.fx.csv_path("input-cmr").unlink()
        content = self.fx.build()
        self.assertEqual(rows_by_id(content)["icmr_span"]["verdict"], "ERROR")
        self.assertEqual(content["overall"]["verdict"], "ERROR")

    def test_unpinned_change_to_selected_record_is_error(self):
        self.fx.set_cell("open-loop-ac", "mos_tt_27C_1.20V", "av0_db", "50.0", repin=False)
        row = rows_by_id(self.fx.build())["dc_gain"]
        self.assertEqual(row["verdict"], "ERROR")
        self.assertTrue(any("selection pin" in e for e in row["errors"]))

    def test_point_outside_grid_is_error(self):
        def extra(lines):
            src = next(l for l in lines if l.startswith("mos_tt_27C_1.20V,"))
            return lines + [src.replace("mos_tt_27C_1.20V", "mos_tt_85C_1.20V", 1)]

        self.fx.rewrite_csv("slew-rate", extra)
        self.assertEqual(rows_by_id(self.fx.build())["slew_rate"]["verdict"], "ERROR")

    def test_point_id_disagreeing_with_its_columns_is_error(self):
        self.fx.set_cell("input-offset", "mos_tt_27C_1.20V", "temp_c", "125")
        self.assertEqual(rows_by_id(self.fx.build())["offset_systematic"]["verdict"], "ERROR")

    def test_mixed_ngspice_environment_is_error(self):
        rec = self.fx.selection["records"]["input-noise"]
        md = self.fx.root / rec["md"]
        md.write_text(md.read_text(encoding="utf-8").replace("ngspice-46", "ngspice-44"), encoding="utf-8")
        rec["md_sha256"] = generate.sha256_file(md)
        self.fx.save_selection()
        row = rows_by_id(self.fx.build())["input_noise"]
        self.assertEqual(row["verdict"], "ERROR")
        self.assertTrue(any("mixed simulation environments" in e for e in row["errors"]))

    def test_different_circuit_is_error(self):
        snap = self.fx.root / self.fx.selection["records"]["cmrr-psrr"]["netlist_snapshot"]
        snap.write_text(snap.read_text(encoding="utf-8").replace("w=", "w=2*", 1), encoding="utf-8")
        row = rows_by_id(self.fx.build())["psrr"]
        self.assertEqual(row["verdict"], "ERROR")

    def test_mc_supply_axis_point_missing_is_incomplete(self):
        # Removed from summary AND draws together (a consistent re-selection):
        # what remains is missing grid coverage, i.e. INCOMPLETE, not an
        # error. (A summary-only removal is a summary/draws contradiction --
        # the error control lives in OffsetMcStatistics.)
        pid = "mos_fs_mismatch_125C_1.20V"
        self.fx.rewrite_csv("input-offset-mc", lambda ls: [l for l in ls if not l.startswith(pid)])
        self.fx.rewrite_draws("input-offset-mc", lambda ls: [l for l in ls if not l.startswith(pid)])
        rows = rows_by_id(self.fx.build())
        self.assertEqual(rows["offset_mc_3sigma"]["verdict"], "INCOMPLETE")
        self.assertIn(pid, rows["offset_mc_total"]["coverage"]["missing"])

    def test_mc_negative_control_missing_is_incomplete(self):
        self.fx.rewrite_csv("input-offset-mc", lambda ls: [l for l in ls if "negctrl" not in l])
        self.fx.rewrite_draws("input-offset-mc", lambda ls: [l for l in ls if "negctrl" not in l])
        self.assertEqual(rows_by_id(self.fx.build())["offset_mc_3sigma"]["verdict"], "INCOMPLETE")

    def test_mc_short_draw_count_is_incomplete(self):
        # One draw honestly re-classified as FAIL, and the summary repinned to
        # say so: the point fails its own validity flags (n_pass < n_draws),
        # which is INCOMPLETE coverage -- never a silent reduction.
        self.fx.set_draw_cell("input-offset-mc", "mos_ss_mismatch_27C_1.20V", 7, "status", "FAIL")
        self.fx.set_draw_cell("input-offset-mc", "mos_ss_mismatch_27C_1.20V", 7, "fail_reason", "reclassified")
        self.fx.set_cell("input-offset-mc", "mos_ss_mismatch_27C_1.20V", "n_pass", "299")
        row = rows_by_id(self.fx.build())["offset_mc_3sigma"]
        self.assertEqual(row["verdict"], "INCOMPLETE")
        self.assertIn("mos_ss_mismatch_27C_1.20V", row["coverage"]["invalid"])

    def test_cmrr_db_domain_aggregate_is_rejected(self):
        # Replace one point's ratified statistic with a dB-domain figure (the
        # mean of the per-draw dB values): the linear-domain definition check
        # must refuse it rather than aggregate it.
        lines = self.fx.csv_path("cmrr-mismatch").read_text(encoding="utf-8").splitlines()
        header = lines[0].split(",")
        cells = next(l for l in lines if l.startswith("mos_tt_27C_1.20V,")).split(",")
        db_mean = cells[header.index("cmrr_db_mean")]
        self.fx.set_cell("cmrr-mismatch", "mos_tt_27C_1.20V", "cmrr_3sigma_db", db_mean)
        row = rows_by_id(self.fx.build())["cmrr_mismatch"]
        self.assertEqual(row["verdict"], "ERROR")
        self.assertTrue(any("cmrr_linear_3sigma" in e for e in row["errors"]))

    @in_place
    def test_bound_must_match_ratified_spec(self):
        row = next(r for r in self.fx.selection["rows"] if r["id"] == "gbw")
        row["bound"]["value"] = "4.5"
        self.fx.save_selection()
        self.assertEqual(rows_by_id(self.fx.build())["gbw"]["verdict"], "ERROR")

    def _verdict_after(self, rid, **changes):
        row = next(r for r in self.fx.selection["rows"] if r["id"] == rid)
        for key, val in changes.items():
            (row["bound"] if key in ("op", "value") else row)[key] = val
        self.fx.save_selection()
        return rows_by_id(self.fx.build())[rid]

    @in_place
    def test_bound_substring_of_ratified_number_is_error(self):
        row = self._verdict_after("gbw", value="4.7")  # substring of 4.74
        self.assertEqual(row["verdict"], "ERROR")
        self.assertTrue(any("whole numeric token" in e for e in row["errors"]))

    @in_place
    def test_flipped_operator_is_error(self):
        row = self._verdict_after("gbw", op="<=")
        self.assertEqual(row["verdict"], "ERROR")
        self.assertTrue(any("operator" in e for e in row["errors"]))

    @in_place
    def test_conflicting_unit_is_error(self):
        row = self._verdict_after("gbw", unit="kHz")
        self.assertEqual(row["verdict"], "ERROR")
        self.assertTrue(any("unit" in e for e in row["errors"]))

    @no_fixture
    def test_ambiguous_or_unsupported_clause_is_error(self):
        self.assertIsNotNone(parse_bound_clause("no bound here")[1])
        self.assertIsNotNone(parse_bound_clause("\u2265 1 V and \u2264 2 V")[1])
        self.assertIsNotNone(parse_bound_clause("\u2265 5 furlongs")[1])

    @in_place
    def test_valid_clauses_parse_to_selection_bounds(self):
        for r in self.fx.selection["rows"]:
            if r.get("bound"):
                text = r["spec_check"]["text"]
                parsed, problem = parse_bound_clause(text)
                self.assertIsNone(problem, r["id"])
                self.assertEqual(parsed[:2], (r["bound"]["op"], r["bound"]["value"]), r["id"])

    def test_spec_text_drift_is_error(self):
        spec = self.fx.root / self.fx.selection["spec"]
        spec.write_text(spec.read_text(encoding="utf-8").replace("≥ 4.74 MHz", "≥ 4.50 MHz"), encoding="utf-8")
        self.assertEqual(rows_by_id(self.fx.build())["gbw"]["verdict"], "ERROR")

    def test_inventory_must_name_the_selected_record(self):
        inv = self.fx.root / self.fx.selection["inventory"]
        inv.write_text(
            inv.read_text(encoding="utf-8").replace(
                "sim/slew-rate/records/20260918-210216-90844d2.csv", "sim/slew-rate/records/20990101-000000-0000000.csv"
            ),
            encoding="utf-8",
        )
        self.assertEqual(rows_by_id(self.fx.build())["slew_rate"]["verdict"], "ERROR")

    @in_place
    def test_dropping_a_ratified_row_from_selection_is_error(self):
        self.fx.selection["rows"] = [r for r in self.fx.selection["rows"] if r["id"] != "quiescent_current"]
        self.fx.save_selection()
        content = self.fx.build()
        self.assertEqual(content["overall"]["verdict"], "ERROR")
        self.assertTrue(any("Quiescent power" in e for e in content["errors"]))

    def test_mint_of_failing_report_wraps_a_fail_envelope(self):
        # The committed evidence (four literal FAILs) must never mint a pass.
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(generate.mint(self.fx.root, self.fx.selection_path), 0)
            self.assertEqual(generate.check(self.fx.root, self.fx.selection_path, None), 0)
        envelope = json.loads((self.fx.root / generate.ENVELOPE_REL).read_text(encoding="utf-8"))
        self.assertEqual(envelope["status"], "fail")
        self.assertIn("overall FAIL", envelope["summary"])

    def test_mint_is_append_only_and_check_detects_drift(self):
        self.fx.heal_precision_rows()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(generate.mint(self.fx.root, self.fx.selection_path), 0)
            self.assertEqual(generate.check(self.fx.root, self.fx.selection_path, None), 0)
        report = generate.latest_report(self.fx.root / generate.REPORTS_REL)
        envelope = json.loads((self.fx.root / generate.ENVELOPE_REL).read_text(encoding="utf-8"))
        self.assertEqual(envelope["t1_item"], 8)
        self.assertEqual(envelope["status"], "pass")
        self.assertEqual(envelope["provenance"]["input"]["content_hash"], generate.sha256_file(report))
        # evidence drift after minting -> the committed report no longer reproduces
        self.fx.set_cell("open-loop-ac", "mos_tt_27C_1.20V", "pm_deg", "55.0")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(generate.check(self.fx.root, self.fx.selection_path, report), 1)

    def test_mint_into_another_report_store_leaves_the_item8_envelope_alone(self):
        # An alternate selection (issue #503) retains its report in its own store.
        self.fx.heal_precision_rows()
        other = self.fx.root / "signoff/characterization/selections/alternate/reports"
        other.parent.mkdir(parents=True)
        selection = other.parent / "selection.json"
        shutil.copyfile(self.fx.selection_path, selection)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(generate.mint(self.fx.root, selection, other), 0)
        alternate = generate.latest_report(other)
        md = alternate.with_suffix(".md").read_text()
        check_line, = (line for line in md.splitlines() if line.startswith("python3 ") and "--check" in line)
        self.assertEqual(shlex.split(check_line), [
            "python3", generate.GENERATOR_REL, "--selection", str(selection.relative_to(self.fx.root)),
            "--reports-dir", str(other.relative_to(self.fx.root)), "--check", str(alternate.relative_to(self.fx.root)),
        ])
        self.assertIn(str(alternate.relative_to(self.fx.root)), out.getvalue())
        self.assertNotIn(generate.ENVELOPE_REL, out.getvalue())
        self.assertFalse((self.fx.root / generate.ENVELOPE_REL).exists())
        self.assertIsNone(generate.latest_report(self.fx.root / generate.REPORTS_REL))
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(generate.mint(self.fx.root, self.fx.selection_path), 0)
            self.assertEqual(generate.check(self.fx.root, selection, None, other), 0)
            self.assertEqual(generate.check(self.fx.root, self.fx.selection_path, None), 0)
        envelope = json.loads((self.fx.root / generate.ENVELOPE_REL).read_text(encoding="utf-8"))
        newest = generate.latest_report(self.fx.root / generate.REPORTS_REL)
        # the envelope wraps the item 8 store's own newest record, never the alternate
        self.assertEqual(envelope["provenance"]["input"]["path"]["path"], f"{generate.REPORTS_REL}/{newest.name}")
        self.assertEqual(envelope["provenance"]["input"]["content_hash"], generate.sha256_file(newest))
        self.assertNotEqual(envelope["provenance"]["input"]["path"]["path"], str(alternate.relative_to(self.fx.root)))
        self.fx.set_cell("open-loop-ac", "mos_tt_27C_1.20V", "pm_deg", "55.0")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(generate.check(self.fx.root, selection, None, other), 1)

    def test_mint_never_overwrites_a_record(self):
        class FrozenClock(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime(2030, 1, 2, 3, 4, 5, tzinfo=timezone.utc)

        clock = types.SimpleNamespace(datetime=FrozenClock, timezone=timezone)
        with mock.patch.object(generate, "_dt", clock), contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(generate.mint(self.fx.root, self.fx.selection_path), 0)
            report = generate.latest_report(self.fx.root / generate.REPORTS_REL)
            self.assertTrue(report.name.startswith("20300102-030405-"))
            before = report.read_bytes()
            # same UTC second, same HEAD -> same record id -> refuse
            self.assertEqual(generate.mint(self.fx.root, self.fx.selection_path), 1)
        self.assertEqual(report.read_bytes(), before)
        self.assertEqual(len(list((self.fx.root / generate.REPORTS_REL).glob("*.json"))), 1)

    def test_mint_refuses_error_state(self):
        self.fx.csv_path("input-cmr").unlink()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(generate.mint(self.fx.root, self.fx.selection_path), 1)
        self.assertIsNone(generate.latest_report(self.fx.root / generate.REPORTS_REL))


class MintPublication(unittest.TestCase):
    """Issue #205: concurrent and part-way failing mints can never replace,
    truncate or half-publish evidence. Every control forces one record id
    (frozen clock, fixed HEAD) and synchronizes its writers explicitly --
    never by probabilistic timing."""

    HEAD = "205dead"

    def setUp(self) -> None:
        self.fx = Fixture()

    def tearDown(self) -> None:
        self.fx.close()

    def forced_id(self, clock: datetime) -> str:
        return f"{clock.strftime('%Y%m%d-%H%M%S')}-{self.HEAD}"

    def pinned(self, clock: datetime, fn):
        """Run fn with the clock and HEAD pinned, so every mint inside
        computes exactly the record id `forced_id(clock)` returns."""
        class FrozenClock(datetime):
            @classmethod
            def now(cls, tz=None):
                return clock

        with mock.patch.object(generate, "_dt", types.SimpleNamespace(datetime=FrozenClock, timezone=timezone)), \
                mock.patch.object(generate, "git_head", lambda repo: self.HEAD), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return fn()

    def mint_pinned(self, clock: datetime) -> int:
        return self.pinned(clock, lambda: generate.mint(self.fx.root, self.fx.selection_path))

    def test_same_id_concurrent_mints_serialize_and_one_refuses(self):
        clock = datetime(2030, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
        record_id = self.forced_id(clock)
        reports = self.fx.root / generate.REPORTS_REL
        barrier = threading.Barrier(2)
        results = []

        def run():
            barrier.wait()  # both writers are live before either publishes
            results.append(generate.mint(self.fx.root, self.fx.selection_path))

        def orchestrate():
            threads = [threading.Thread(target=run) for _ in range(2)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()

        self.pinned(clock, orchestrate)
        self.assertEqual(sorted(results), [0, 1])
        # exactly one complete record, at the forced id
        self.assertEqual(sorted(p.name for p in reports.glob("*.json")), [f"{record_id}.json"])
        self.assertEqual(sorted(p.name for p in reports.glob("*.md")), [f"{record_id}.md"])
        committed = json.loads((reports / f"{record_id}.json").read_text(encoding="utf-8"))
        self.assertEqual(committed["record_metadata"]["record_id"], record_id)
        self.assertEqual((reports / f"{record_id}.md").read_text(encoding="utf-8"), generate.render_markdown(committed))
        # the envelope wraps exactly the record that survived, at its hash
        envelope = json.loads((self.fx.root / generate.ENVELOPE_REL).read_text(encoding="utf-8"))
        self.assertEqual(envelope["provenance"]["input"]["path"]["path"], f"{generate.REPORTS_REL}/{record_id}.json")
        self.assertEqual(envelope["provenance"]["input"]["content_hash"], generate.sha256_file(reports / f"{record_id}.json"))
        # the lock is released, no staging file survived, the record reproduces
        self.assertFalse((reports / generate.MINT_LOCK_NAME).exists())
        self.assertEqual(list(reports.glob(".*.part")), [])
        self.assertEqual(generate.check(self.fx.root, self.fx.selection_path, None), 0)

    def test_alternate_mint_while_item8_envelope_is_staged(self):
        envelope = self.fx.root / generate.ENVELOPE_REL
        other = self.fx.root / "alternate reports"
        stage = generate._stage_text

        def interleave(dest, text):
            tmp = stage(dest, text)
            if dest == envelope:
                self.assertEqual(generate.mint(self.fx.root, self.fx.selection_path, other), 0)
                self.assertTrue(tmp.is_file())
            return tmp

        with mock.patch.object(generate, "_stage_text", side_effect=interleave):
            self.assertEqual(self.mint_pinned(datetime(2030, 1, 2, tzinfo=timezone.utc)), 0)
        self.assertEqual(generate.check(self.fx.root, self.fx.selection_path, None, other), 0)
        self.assertEqual(generate.check(self.fx.root, self.fx.selection_path, None), 0)

    def test_existing_json_only_or_md_only_twin_is_preserved_and_refused(self):
        clock = datetime(2030, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
        record_id = self.forced_id(clock)
        reports = self.fx.root / generate.REPORTS_REL
        reports.mkdir(parents=True, exist_ok=True)
        json_path = reports / f"{record_id}.json"
        md_path = reports / f"{record_id}.md"
        # a JSON-only destination at the forced id is kept verbatim, refused
        json_path.write_bytes(b"earlier evidence, keep byte-for-byte\n")
        self.assertEqual(self.mint_pinned(clock), 1)
        self.assertEqual(json_path.read_bytes(), b"earlier evidence, keep byte-for-byte\n")
        self.assertFalse(md_path.exists())
        self.assertFalse((self.fx.root / generate.ENVELOPE_REL).exists())
        # the same for a Markdown-only destination
        json_path.unlink()
        md_path.write_bytes(b"earlier rendering, keep byte-for-byte\n")
        self.assertEqual(self.mint_pinned(clock), 1)
        self.assertEqual(md_path.read_bytes(), b"earlier rendering, keep byte-for-byte\n")
        self.assertFalse(json_path.exists())
        self.assertFalse((self.fx.root / generate.ENVELOPE_REL).exists())

    def test_failure_before_complete_publication_keeps_store_and_envelope_intact(self):
        first = datetime(2030, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
        self.assertEqual(self.mint_pinned(first), 0)
        reports = self.fx.root / generate.REPORTS_REL
        first_json = reports / f"{self.forced_id(first)}.json"
        first_md = reports / f"{self.forced_id(first)}.md"
        envelope_path = self.fx.root / generate.ENVELOPE_REL
        json_before, md_before, envelope_before = first_json.read_bytes(), first_md.read_bytes(), envelope_path.read_bytes()

        second = datetime(2030, 1, 2, 3, 4, 6, tzinfo=timezone.utc)
        record_id = self.forced_id(second)
        real_link = generate._link_no_clobber

        def failing_link(tmp, dest):
            if dest.suffix == ".md":
                tmp.unlink(missing_ok=True)  # the real helper always removes its staging file
                raise OSError("injected publication failure")
            return real_link(tmp, dest)

        with mock.patch.object(generate, "_link_no_clobber", failing_link):
            self.assertEqual(self.mint_pinned(second), 1)
        # the half-published record is rolled back; earlier files and the
        # envelope are untouched, byte-for-byte
        self.assertFalse((reports / f"{record_id}.json").exists())
        self.assertFalse((reports / f"{record_id}.md").exists())
        self.assertEqual(first_json.read_bytes(), json_before)
        self.assertEqual(first_md.read_bytes(), md_before)
        self.assertEqual(envelope_path.read_bytes(), envelope_before)
        self.assertEqual(list(reports.glob(".*.part")), [])
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(generate.check(self.fx.root, self.fx.selection_path, None), 0)

    def test_envelope_is_swapped_atomically_never_truncated(self):
        clock = datetime(2030, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
        envelope_path = self.fx.root / generate.ENVELOPE_REL
        envelope_path.parent.mkdir(parents=True, exist_ok=True)
        envelope_path.write_bytes(b'{"stale": "envelope a reader may be reading"}\n')
        seen = []
        real_replace = generate._replace_text_atomically

        def spy(dest, text):
            seen.append(dest.name)
            real_replace(dest, text)

        with mock.patch.object(generate, "_replace_text_atomically", spy):
            self.assertEqual(self.mint_pinned(clock), 0)
        # the envelope was published by an atomic replace, never a truncating write
        self.assertEqual(seen, [envelope_path.name])
        self.assertEqual(list(envelope_path.parent.glob(f".{envelope_path.name}.*.part")), [])
        envelope = json.loads(envelope_path.read_text(encoding="utf-8"))
        self.assertEqual(envelope["t1_item"], 8)

    def test_mint_refuses_while_the_store_lock_is_held_and_recovers_after(self):
        clock = datetime(2030, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
        record_id = self.forced_id(clock)
        reports = self.fx.root / generate.REPORTS_REL
        reports.mkdir(parents=True, exist_ok=True)
        lock = reports / generate.MINT_LOCK_NAME
        lock.write_bytes(b"99999\n")
        self.assertEqual(self.mint_pinned(clock), 1)
        self.assertIsNone(generate.latest_report(reports))
        self.assertFalse((self.fx.root / generate.ENVELOPE_REL).exists())
        # a lock left behind by a killed mint is recoverable: sweep its stale
        # staging file, remove the lock, and the next mint publishes cleanly
        stale = reports / f".{record_id}.json.XXXXXX.part"
        stale.write_bytes(b'{"half": ')
        lock.unlink()
        self.assertEqual(self.mint_pinned(clock), 0)
        self.assertFalse(stale.exists())
        self.assertFalse(lock.exists())
        self.assertEqual(generate.check(self.fx.root, self.fx.selection_path, None), 0)


class RawAuditCase(EvidenceCase):
    """Shared harness for the six raw-audit suites (offset MC statistics,
    CMRR MC statistics, noise, KLT, slew, swing): the `Fixture` lifecycle
    (`setUp`/`tearDown`/`fresh`, keeping this suite's population audit
    attached via `KEEP_AUDIT`), the error assertion (`errors` collects
    report-level and row-level diagnostics; `assert_error` builds the
    report, requires the overall ERROR verdict, checks each requested text
    fragment and returns the diagnostics for further assertions), and the
    pinned-raw helpers (`raw`/`entry` selection lookups, `cell` CSV lookup,
    `_edit_pinned_lines`/`edit_raw` read-transform-write-repin,
    `definition_error`), and the environment-sidecar helpers of issue #726
    (`make_sidecar`/`attach_sidecar` build and pin a schema-1 sidecar for a
    record; `assert_sidecar_envelope_mismatch` is the negative assertion that
    a sidecar observing another simulator than the pinned envelope is one
    record error)."""

    KEEP_AUDIT: str | None = None
    RAW_KEY: str = ""
    DEFINITION_CHECK: str = ""

    def setUp(self) -> None:
        super().setUp()
        if isinstance(self.fx, Fixture) and self.KEEP_AUDIT:
            setattr(self.fx, self.KEEP_AUDIT, True)

    def fresh(self) -> None:
        self.fx.close()
        self.fx = Fixture(legacy=self.LEGACY)
        if self.KEEP_AUDIT:
            setattr(self.fx, self.KEEP_AUDIT, True)

    def errors(self, content: dict) -> list:
        out = list(content["errors"])
        for row in content["rows"]:
            out.extend(row["errors"])
        return out

    def assert_error(self, *fragments: str) -> list:
        content = self.fx.build()
        errors = self.errors(content)
        self.assertEqual(content["overall"]["verdict"], "ERROR", errors)
        for fragment in fragments:
            self.assertTrue(any(fragment in e for e in errors), (fragment, errors))
        return errors

    def definition_error(self) -> list:
        return self.assert_error(f"point {self.POINT} fails definition check {self.DEFINITION_CHECK}")

    def raw(self) -> dict:
        return self.fx.selection["records"][self.RECORD][self.RAW_KEY]

    def entry(self, kind, pid=None) -> dict:
        return self.raw()["files"][pid or self.POINT][kind]

    def cell(self, column, pid=None) -> str:
        return next(r for r in common.read_csv_rows(self.fx.csv_path(self.RECORD))[1]
                    if r["point_id"] == (pid or self.POINT))[column]

    def rawfile(self, kind):
        return self.fx.root / self.raw()["files"][kind]["path"]

    @contextlib.contextmanager
    def restore_artifacts(self, *kinds):
        """Snapshot the named flat pinned artifacts and their selection pins,
        and restore them on exit so subTests do not need a fresh Fixture."""
        files = self.raw()["files"]
        saved = []
        for kind in kinds:
            pin = files[kind]
            path = self.fx.root / pin["path"]
            saved.append((pin, path, path.read_bytes(), pin["sha256"]))
        try:
            yield tuple(path for _, path, _, _ in saved)
        finally:
            for pin, path, original, sha in saved:
                path.write_bytes(original)
                pin["sha256"] = sha
            self.fx.save_selection()

    @contextlib.contextmanager
    def restore_raw(self, kind, pid=None):
        """The two-level counterpart of `restore_artifacts`: snapshot one
        per-point raw artifact's bytes and selection pin, and restore them on
        exit so subTests do not need a fresh Fixture."""
        pin = self.entry(kind, pid)
        path = self.fx.root / pin["path"]
        saved = path.read_bytes(), pin["sha256"]
        try:
            yield path
        finally:
            path.write_bytes(saved[0])
            pin["sha256"] = saved[1]
            self.fx.save_selection()

    def edit_text(self, kind, transform, repin=True) -> None:
        path = self.rawfile(kind)
        path.write_text(transform(path.read_text(encoding="utf-8")), encoding="utf-8")
        if repin:
            self.raw()["files"][kind]["sha256"] = generate.sha256_file(path)
            self.fx.save_selection()

    def edit_json(self, kind, mutate, repin=True) -> None:
        def transform(text):
            doc = json.loads(text)
            mutate(doc)
            return json.dumps(doc)

        self.edit_text(kind, transform, repin)

    def corner(self, doc: dict, pid: str | None = None) -> dict:
        pid = pid or self.POINT
        for c in doc["corners"]:
            if f"{c['process']}_{int(c['temperature_c'])}C_{float(c['supply_v']['vdd']):.2f}V" == pid:
                return c
        raise KeyError(pid)

    def meas(self, doc, name, pid=None):
        return next(m for m in self.corner(doc, pid)["measurements"] if m["name"] == name)

    def set_value(self, doc, name, value, status=None, pid=None) -> None:
        measurement = self.meas(doc, name, pid)
        measurement["value"] = value
        if status is not None:
            measurement["status"] = status

    def add_klt_dut_copy(self, kind):
        def add_copy(doc):
            closure = doc["environment"]["netlist_closure"]
            dut = next(entry for entry in closure if entry["path"] == "design/netlist/opamp_core.spice")
            closure.append(dict(dut, path="copy/opamp_core.spice"))

        self.edit_json(kind, add_copy)

    def _edit_pinned_lines(self, entry, transform, repin=True) -> None:
        path = self.fx.root / entry["path"]
        lines = path.read_text(encoding="utf-8").splitlines()
        path.write_text("\n".join(transform(lines)) + "\n", encoding="utf-8")
        if repin:
            entry["sha256"] = generate.sha256_file(path)
            self.fx.save_selection()

    def edit_raw(self, kind, transform, pid=None, repin=True) -> None:
        self._edit_pinned_lines(self.entry(kind, pid), transform, repin)

    def make_sidecar(self, record_id: str, ngspice: str) -> dict:
        sys.path.insert(0, str(REPO / "sim" / "tools"))
        import env_identity
        import test_env_identity

        with tempfile.TemporaryDirectory() as pdk_tmp:
            test_env_identity.make_install(Path(pdk_tmp))
            pin = json.loads((self.fx.root / self.fx.selection["pdk_pin"]).read_text(encoding="utf-8"))
            return env_identity.capture(Path(pdk_tmp), "ihp-sg13g2", pin, record_id, ngspice)

    def attach_sidecar(self, key: str, sidecar: dict) -> None:
        rec = self.fx.selection["records"][key]
        side_rel = str(Path(rec["csv"]).with_suffix(".env.json"))
        path = self.fx.root / side_rel
        path.write_text(json.dumps(sidecar), encoding="utf-8")
        rec["env_sidecar"] = side_rel
        rec["env_sidecar_sha256"] = generate.sha256_file(path)
        self.fx.save_selection()

    def assert_sidecar_envelope_mismatch(self, record: str, ran: str, sidecar_ngspice: str, envelope_ngspice: str) -> None:
        """Issue #726, the negative half for one batch path: the summary names
        no ngspice, and the pinned sidecar's disagreement with the envelope is
        exactly ONE record error naming the record, the sidecar, what it
        observed and what `ran` (the envelope's origin phrase) ran. Every row
        reading the record carries that error once (no path reports the
        mismatch twice) and grades ERROR; the record's PDK provenance is
        `error`, never `verified`. A sidecar refused for any other reason
        words its error differently, so it cannot satisfy this assertion."""
        content = self.fx.build()
        errors = self.errors(content)
        md = (self.fx.root / self.fx.selection["records"][record]["md"]).read_text(encoding="utf-8")
        self.assertEqual(common.NGSPICE_RE.findall(md), [], "premise: a versionless summary")
        rel = self.fx.selection["records"][record]["env_sidecar"]
        expected = f"record {record}: sidecar {rel} observed {sidecar_ngspice!r}, but {ran} ran {envelope_ngspice}"
        self.assertEqual({e for e in errors if f"record {record}: sidecar {rel} observed" in e}, {expected}, errors)
        readers = [row for row in content["rows"] if row.get("source", {}).get("record") == record]
        self.assertTrue(readers, errors)
        for row in readers:
            self.assertEqual((row["verdict"], row["errors"].count(expected)), ("ERROR", 1), row["id"])
        prov = content["sources"][record]["pdk_provenance"]
        self.assertEqual((prov["status"], prov["sidecar"]), ("error", rel))
        self.assertEqual(content["environment"]["pdk_provenance"]["error"], [record])

    def assert_schema1_sidecar_is_held_to_the_envelope(self, record: str, ran: str, envelope_ngspice: str) -> None:
        """Issue #726, one batch path end to end with a schema-1 sidecar bound
        to the record: observing the envelope's simulator is `verified` with no
        error (the positive control: the sidecar itself is validly pinned);
        observing ngspice-46 -- admitted by the floor, but not what the
        envelope ran -- is the mismatch `assert_sidecar_envelope_mismatch`
        requires."""
        rid = Path(self.fx.selection["records"][record]["csv"]).stem
        self.attach_sidecar(record, self.make_sidecar(rid, envelope_ngspice))
        content = self.fx.build()
        self.assertEqual((self.errors(content), content["sources"][record]["pdk_provenance"]["status"]), ([], "verified"))
        self.attach_sidecar(record, self.make_sidecar(rid, "ngspice-46"))
        self.assert_sidecar_envelope_mismatch(record, ran, "ngspice-46", envelope_ngspice)


class PointRawPinControlMixin:
    """The seven generic per-point raw-pin negative controls shared by the
    three two-level `*_raw` families (`noise_raw`, `slew_raw`, `swing_raw`),
    whose production pin shape, grid/ownership rules, and hash/existence checks
    all live in `selection._validate_raw_pins`, `records._check_raw_pins`,
    `records._read_pinned_raw`, and `selection.load_selection` (issue #256).

    Mixed into `RawAuditCase` subclasses that set `RAW_NOUN` (`"noise"`,
    `"slew"`, `"swing"`) and `MISSING_PHRASE` (`"log/spectrum"`,
    `"waveform/netlist"`, `"curves/netlists"`). Per-kind controls restore the
    mutated bytes or pin in `finally` so every artifact kind in the family is
    exercised without extra `Fixture` copies.
    """

    RAW_NOUN: str = ""
    MISSING_PHRASE: str = ""

    def _pin_kinds(self) -> tuple:
        kinds = tuple(self.raw()["files"][self.POINT])
        self.assertTrue(kinds)
        return kinds

    def test_changed_raw_pin_without_repin_fails(self):
        for kind in self._pin_kinds():
            with self.subTest(kind=kind), self.restore_raw(kind) as path:
                rel = self.entry(kind)["path"]
                path.write_bytes(path.read_bytes() + b"\n")
                self.assert_error(f"point {self.POINT}: {rel} does not match its selection pin")

    def test_missing_raw_file_fails(self):
        for kind in self._pin_kinds():
            with self.subTest(kind=kind), self.restore_raw(kind) as path:
                rel = self.entry(kind)["path"]
                path.unlink()
                self.assert_error(f"point {self.POINT}: missing raw {self.RAW_NOUN} {kind} {rel}")

    @in_place
    def test_missing_point_association_fails(self):
        del self.raw()["files"][self.POINT]
        self.fx.save_selection()
        self.assert_error(f"point {self.POINT}: no pinned raw {self.RAW_NOUN} {self.MISSING_PHRASE}")

    @in_place
    def test_pin_outside_the_grid_fails(self):
        self.raw()["files"]["mos_tt_99C_1.20V"] = self.raw()["files"][self.POINT]
        self.fx.save_selection()
        self.assert_error(f"raw {self.RAW_NOUN} artifacts pinned for 'mos_tt_99C_1.20V', which is outside the expected grid")

    @in_place
    def test_duplicate_assignment_fails(self):
        other = "mos_tt_27C_1.32V"
        self.raw()["files"][other] = json.loads(json.dumps(self.raw()["files"][self.POINT]))
        self.fx.save_selection()
        errors = self.assert_error("is pinned twice", "belongs to another point")
        self.assertTrue(any(other in e for e in errors), errors)

    @in_place
    def test_unpinned_artifact_entry_is_rejected(self):
        for kind in self._pin_kinds():
            with self.subTest(kind=kind):
                pin = self.entry(kind)
                sha = pin.pop("sha256")
                try:
                    self.fx.save_selection()
                    with self.assertRaisesRegex(generate.SelectionError, rf"\.{kind} needs string `path` and `sha256`"):
                        self.fx.build()
                finally:
                    pin["sha256"] = sha
                    self.fx.save_selection()

    @in_place
    def test_audit_without_pins_is_rejected(self):
        del self.fx.selection["records"][self.RECORD][self.RAW_KEY]
        self.fx.save_selection()
        with self.assertRaisesRegex(generate.SelectionError, self.RAW_KEY):
            self.fx.build()


class KltFlatPinControlMixin:
    """Loader-agnostic controls for flat artifact pins, corner populations,
    and DUT snapshot binding across batch KLT audit suites."""

    @contextlib.contextmanager
    def _artifact_subtest(self, kind):
        """Give each mutation the original artifact bytes and selection pin."""
        with self.subTest(kind=kind), self.restore_artifacts(kind) as (path,):
            yield path

    @in_place
    def test_pinned_artifacts_without_their_audit_are_refused(self):
        self.fx.selection["records"][self.RECORD]["definition_checks"] = list(self.NON_AUDIT_CHECKS)
        self.fx.save_selection()
        with self.assertRaisesRegex(generate.SelectionError, f"{self.DEFINITION_CHECK!r} must run"):
            self.fx.build()

    @in_place
    def test_audit_without_pinned_artifacts_is_refused(self):
        del self.fx.selection["records"][self.RECORD][self.RAW_KEY]
        self.fx.save_selection()
        with self.assertRaisesRegex(generate.SelectionError, f"hash-pinned `{self.RAW_KEY}`"):
            self.fx.build()

    def _assert_selection_key_required(self, mapping, key, message):
        original = mapping.pop(key)
        try:
            self.fx.save_selection()
            with self.assertRaisesRegex(generate.SelectionError, re.escape(message)):
                self.fx.build()
        finally:
            mapping[key] = original
            self.fx.save_selection()

    @in_place
    def test_every_artifact_must_be_pinned(self):
        files = self.raw()["files"]
        for kind in self.REQUIRED_ARTIFACT_KINDS:
            with self.subTest(missing=kind):
                self._assert_selection_key_required(files, kind, f"`{self.RAW_KEY}`.files must have")
        for kind in self.ALL_ARTIFACT_KINDS:
            with self.subTest(unpinned=kind):
                self._assert_selection_key_required(files[kind], "sha256", f".files.{kind} needs string `path` and `sha256`")

    def test_stale_pin_is_rejected_for_every_artifact(self):
        for kind in self.ALL_ARTIFACT_KINDS:
            with self._artifact_subtest(kind) as path:
                with path.open("ab") as artifact:
                    artifact.write(b"\n")
                self.assert_error(f"{self.raw()['files'][kind]['path']} does not match its selection pin")

    def test_missing_artifact_is_rejected(self):
        for kind in self.ALL_ARTIFACT_KINDS:
            with self._artifact_subtest(kind) as path:
                path.unlink()
                self.assert_error(f"missing {self.MISSING_ARTIFACT_LABEL} {kind}")

    def _assert_envelope_error(self, mutate, *messages):
        for kind in self.ENVELOPE_KINDS:
            with self._artifact_subtest(kind):
                self.edit_json(kind, mutate)
                self.assert_error(*messages)

    def test_missing_corner_is_rejected(self):
        self._assert_envelope_error(lambda d: d["corners"].remove(self.corner(d)), f"no corner for point {self.POINT}")

    def test_duplicate_corner_is_rejected(self):
        self._assert_envelope_error(lambda d: d["corners"].append(self.corner(d)), f"duplicate corner {self.POINT}")

    def test_errored_corner_is_rejected(self):
        self._assert_envelope_error(
            lambda d: self.corner(d).update(status="error"), f"point {self.POINT} is not a decided corner"
        )

    INFO_DIAGNOSTIC = {
        "severity": "info", "code": "dc_homotopy_recovery", "recovered_via": "dynamic_gmin_stepping",
        "message": "DC operating point recovered via dynamic gmin stepping",
    }

    def _diagnose(self, kind: str, *records: dict) -> None:
        """Put diagnostic records on this suite's corner of `kind`'s envelope, rolled up as klt reports them."""
        def mutate(doc):
            self.corner(doc)["diagnostics"].extend(records)
            counts = doc["diagnostic_counts"]
            counts["corners_with_diagnostics"] = sum(1 for c in doc["corners"] if c["diagnostics"])
            for record in records:
                counts["by_code"][record["code"]] = counts["by_code"].get(record["code"], 0) + 1
                if "severity" in record:
                    counts["by_severity"][record["severity"]] = counts["by_severity"].get(record["severity"], 0) + 1

        self.edit_json(kind, mutate)

    def test_info_diagnostics_are_narration_and_blocking_diagnostics_are_not(self):
        """Issue #709: an `info` record admits its corner on every path, the nonzero aggregate count included;
        a `warning`, an `error` and a record with no severity each refuse it."""
        for kind in self.ENVELOPE_KINDS:
            with self._artifact_subtest(kind):
                self._diagnose(kind, self.INFO_DIAGNOSTIC)
                content = self.fx.build()
                self.assertEqual(self.errors(content), [])
                self.assertEqual(content["sources"][self.RECORD][self.RAW_KEY]["status"], "verified")
        for record in (
            {"severity": "warning", "code": "inconclusive", "message": "graded inconclusive"},
            {"severity": "error", "code": "singular_matrix", "message": "singular matrix"},
            {"code": "nonconvergence", "message": "a record that declares no severity is not narration"},
        ):
            for kind in self.ENVELOPE_KINDS:
                with self._artifact_subtest(kind):
                    self._diagnose(kind, record)
                    self.assert_error(f"point {self.POINT} is not a decided corner", "1 diagnostic(s)")

    def test_simulated_dut_must_be_the_selected_snapshot(self):
        def stale_dut(doc):
            closure = doc["environment"]["netlist_closure"]
            dut = next(entry for entry in closure if Path(entry["path"]).name == "opamp_core.spice")
            dut["sha256"] = "0" * 64

        self._assert_envelope_error(stale_dut, "is not the selected netlist snapshot")
        # A comment changes the snapshot bytes while preserving the normalized design hash.
        snap = self.fx.root / self.fx.selection["records"][self.RECORD]["netlist_snapshot"]
        with snap.open("a", encoding="utf-8") as snapshot:
            snapshot.write("* touched\n")
        self.assert_error("is not the selected netlist snapshot")


class KltEnvelopeAuditControlMixin(KltFlatPinControlMixin):
    """Shared controls for the flat artifact pins and envelopes of a batch audit."""

    def test_malformed_closure_entry_is_rejected(self):
        for kind in self.ENVELOPE_KINDS:
            with self._artifact_subtest(kind):
                self.edit_json(kind, lambda d: d["environment"]["netlist_closure"].append(None))
                content = self.fx.build()
                self.assertEqual(content["sources"][self.RECORD][self.RAW_KEY]["status"], "error")
                errors = self.errors(content)
                self.assertTrue(any("malformed netlist_closure entry" in e for e in errors), errors)

    def _assert_optional_object(self, path, invalid_string):
        *parents, field = path.split(".")

        def parent(doc):
            for key in parents:
                doc = doc.setdefault(key, {})
            return doc

        for kind in self.ENVELOPE_KINDS:
            with self._artifact_subtest(kind):
                for value in (invalid_string, [], None):
                    with self.subTest(path=path, value=value):
                        self.edit_json(kind, lambda d: parent(d).update({field: value}))
                        content = self.fx.build()
                        status = content["sources"][self.RECORD][self.RAW_KEY]["status"]
                        if value is None:
                            self.assertEqual(status, "verified")
                        else:
                            self.assertEqual(status, "error")
                            errors = self.errors(content)
                            self.assertTrue(any(f"{path} must be an object" in e for e in errors), errors)
                with self.subTest(missing=path):
                    self.edit_json(kind, lambda d: parent(d).pop(field))
                    self.assertEqual(self.fx.build()["sources"][self.RECORD][self.RAW_KEY]["status"], "verified")

    def test_engine_build_is_an_optional_object(self):
        self._assert_optional_object("environment.engine_build", "legacy-build")

    def test_worker_simulator_metadata_is_optional(self):
        self._assert_optional_object("environment.remote.worker_environment.simulator", "ngspice-460")
        self._assert_optional_object("environment.remote.worker_environment", "legacy-worker")

    def test_version_prefix_and_engine_build_banner_mismatch_are_rejected(self):
        version = self.EXPECTED_NGSPICE_VERSION

        def worker_prefix(doc):
            worker = doc["environment"]["remote"].setdefault("worker_environment", {})
            worker.setdefault("simulator", {})["version_banner"] = f"ngspice-{version}0"

        def wrong_engine_build(doc):
            doc["environment"]["engine_build"] = {"version_banner": f"ngspice-{version - 1}"}

        for mutate, label in ((worker_prefix, "worker"), (wrong_engine_build, "engine_build")):
            with self.subTest(banner=label):
                self._assert_envelope_error(
                    mutate, f"{label} banner does not name ngspice-{version}", "contradictory simulator version"
                )

    def test_load_must_be_a_stated_cl(self):
        for kind in self.BENCH_BODY_KINDS:
            with self._artifact_subtest(kind):
                self.edit_text(kind, lambda t: t.replace("Cload out vss 2e-12", "Cload out vss 5e-12"))
                self.assert_error("Cload 5e-12 is not a CL the record's own prose states")


class OffsetMcStatistics(RawAuditCase):
    """Issue #199: the draws audit rejects fabricated statistics and broken
    draw populations, naming the point and offending field. The committed
    campaign is the positive control (CommittedEvidence); every control here
    perturbs exactly one thing against the otherwise-consistent fixture."""

    RECORD = "input-offset-mc"
    POINT = "mos_ss_mismatch_27C_1.20V"  # any ordinary mismatch point
    NEGCTRL = "mos_tt_negctrl_27C_1.20V"

    @in_place
    def test_baseline_has_no_audit_errors(self):
        content = self.fx.build()
        self.assertEqual(self.errors(content), [])
        self.assertEqual(content["sources"][self.RECORD]["draws"]["status"], "verified")

    def test_altered_summary_statistic_is_rejected_field_by_field(self):
        # A fresh, correctly repinned summary whose finite sigma, three-sigma,
        # mean, extrema or total no longer follows from the pinned draws is an
        # error naming the point and the offending field -- never a publishable
        # MEASURED row.
        for column, fabricated in (
            ("mean_vos_v", "0.015373984"),
            ("sigma_vos_v", "0.008956746"),
            ("three_sigma_v", "0.02687024"),
            ("min_vos_v", "-0.007416798"),
            ("max_vos_v", "0.040074417"),
            ("vos_total_wc_det_plus_3sigma_v", "0.042223313"),
        ):
            with self.subTest(field=column), self.fx.restore_csv(self.RECORD):
                self.fx.set_cell(self.RECORD, self.POINT, column, fabricated)
                self.assert_error(f"point {self.POINT} fails definition check offset_mc_statistics: {column}")

    def test_negative_spread_magnitude_is_rejected(self):
        for column in ("sigma_vos_v", "three_sigma_v", "vos_total_wc_det_plus_3sigma_v"):
            with self.subTest(field=column), self.fx.restore_csv(self.RECORD):
                self.fx.set_cell(self.RECORD, self.POINT, column, "-0.026870239")
                self.assert_error(f"{column} -0.026870239 is negative")

    def test_drifted_draws_file_is_error_even_unrepinned(self):
        self.fx.set_draw_cell(self.RECORD, self.POINT, 5, "vos_v", "0.0099999999", repin=False)
        self.assert_error("does not match its selection pin")

    def test_missing_draws_file_is_error(self):
        self.fx.draws_path(self.RECORD).unlink()
        self.assert_error("missing draws population")

    def test_duplicate_draw_is_error(self):
        def duplicate_one(lines):
            target = next(l for l in lines if l.startswith(f"{self.POINT},") and l.split(",")[6] == "5")
            return lines + [target]

        self.fx.rewrite_draws(self.RECORD, duplicate_one)
        self.assert_error("duplicate draw_index 5")

    def test_missing_draw_is_error_not_a_quiet_population_reduction(self):
        def drop_one(lines):
            return [l for l in lines if not (l.startswith(f"{self.POINT},") and l.split(",")[6] == "5")]

        self.fx.rewrite_draws(self.RECORD, drop_one)
        self.assert_error("1 of 300 expected draws missing")

    def test_non_finite_pass_draw_is_error(self):
        self.fx.set_draw_cell(self.RECORD, self.POINT, 5, "vos_v", "nan")
        self.assert_error("is not finite")

    def test_draw_seed_conflicting_with_the_campaign_is_error(self):
        self.fx.set_draw_cell(self.RECORD, self.POINT, 5, "draw_seed", "99999999")
        self.assert_error("draw_seed 99999999")

    def test_negctrl_is_audited_on_its_own_population_only(self):
        # A perturbed negctrl draw breaks exactly the negctrl point's own
        # statistics: mismatch points are never pooled with it (and vice
        # versa -- the field-by-field control above perturbs a mismatch
        # point and leaves this one alone).
        self.fx.set_draw_cell(self.RECORD, self.NEGCTRL, 5, "vos_v", "0.0160000000")
        errors = self.assert_error(f"point {self.NEGCTRL} fails definition check offset_mc_statistics")
        self.assertFalse(any(self.POINT in e for e in errors), errors)

    @in_place
    def test_draws_file_may_not_be_named_without_its_hash_pin(self):
        del self.fx.selection["records"][self.RECORD]["draws_csv_sha256"]
        self.fx.save_selection()
        with self.assertRaises(generate.SelectionError):
            self.fx.build()

    @in_place
    def test_draws_hash_may_not_be_named_without_its_file(self):
        del self.fx.selection["records"][self.RECORD]["draws_csv"]
        self.fx.save_selection()
        with self.assertRaisesRegex(generate.SelectionError, "draws_csv.*draws_csv_sha256"):
            self.fx.build()

    @in_place
    def test_draws_path_must_be_a_string(self):
        self.fx.selection["records"][self.RECORD]["draws_csv"] = 123
        self.fx.save_selection()
        with self.assertRaisesRegex(generate.SelectionError, "`draws_csv` must be a path string"):
            self.fx.build()

    @in_place
    def test_statistics_check_requires_a_draws_population(self):
        del self.fx.selection["records"][self.RECORD]["draws_csv"]
        del self.fx.selection["records"][self.RECORD]["draws_csv_sha256"]
        self.fx.save_selection()
        with self.assertRaises(generate.SelectionError):
            self.fx.build()


class CmrrMcStatistics(RawAuditCase):
    """Issue #208: the CMRR summary is audited against hash-pinned raw sample
    files, not merely against its own mean/sigma/CMRR identity."""

    RECORD = "cmrr-mismatch"
    POINT = "mos_tt_27C_1.20V"

    def entry(self, pid=None) -> dict:
        return self.fx.selection["records"][self.RECORD]["mc_samples"]["files"][pid or self.POINT]

    def edit_samples(self, transform, pid=None, repin=True) -> None:
        self._edit_pinned_lines(self.entry(pid), transform, repin)

    @in_place
    def test_committed_campaign_reproduces_from_pinned_samples(self):
        content = self.fx.build()
        self.assertEqual(self.errors(content), [])
        samples = content["sources"][self.RECORD]["samples"]
        self.assertEqual(samples["status"], "verified")
        self.assertEqual(samples["files"], 45)
        self.assertEqual(samples["draws"], 45 * 300)

    def test_coherent_summary_mutation_passes_the_old_identity_but_fails_the_audit(self):
        # mean, sigma and CMRR changed together keep Av0 - 20log10(mean+3s)
        # true, so the summary-only definition check is satisfied.
        rows = {r["point_id"]: r for r in common.read_csv_rows(self.fx.csv_path(self.RECORD))[1]}
        row = dict(rows[self.POINT])
        mean, sigma, av0 = float(row["acm_lin_mean"]), float(row["acm_lin_sigma"]), float(row["av0_db"])
        new_mean = mean * 1.05
        new_cmrr = av0 - 20 * __import__("math").log10(new_mean + 3 * sigma)
        self.fx.set_cell(self.RECORD, self.POINT, "acm_lin_mean", f"{new_mean:.6g}")
        self.fx.set_cell(self.RECORD, self.POINT, "cmrr_3sigma_db", f"{new_cmrr:.6g}")
        row.update(acm_lin_mean=f"{new_mean:.6g}", cmrr_3sigma_db=f"{new_cmrr:.6g}")
        self.assertIsNone(defchecks._check_cmrr_linear(row, None))
        self.assert_error(f"point {self.POINT} fails definition check cmrr_mc_statistics", "acm_lin_mean")

    def test_each_serialized_statistic_is_checked_at_six_digits(self):
        rows = {r["point_id"]: r for r in common.read_csv_rows(self.fx.csv_path(self.RECORD))[1]}
        for field in ("acm_lin_sigma", "acm_plus_3sigma_db", "cmrr_db_mean", "cmrr_db_p01",
                      "cmrr_db_min", "cmrr_1khz_3sigma_db", "plateau_max_db"):
            with self.subTest(field=field), self.fx.restore_csv(self.RECORD):
                old = Decimal(rows[self.POINT][field])
                bumped = old + Decimal("0.0001") if old != 0 else Decimal("0.001")
                self.fx.set_cell(self.RECORD, self.POINT, field, str(bumped))
                errors = self.assert_error()
                self.assertTrue(any(field in e and self.POINT in e for e in errors), errors)

    def test_equal_value_in_another_notation_is_accepted(self):
        old = common.read_csv_rows(self.fx.csv_path(self.RECORD))[1]
        cell = next(r for r in old if r["point_id"] == self.POINT)["acm_lin_sigma"]
        alt = str((Decimal(cell) * 1000).normalize()) + "e-3"
        self.fx.set_cell(self.RECORD, self.POINT, "acm_lin_sigma", alt)
        self.assertEqual(self.errors(self.fx.build()), [])

    def test_wrong_sample_count_is_rejected(self):
        # drop draw 299 entirely (both records): a coherent 299-draw file, but
        # the summary still says 300 draws.
        self.edit_samples(lambda ls: [l for l in ls if not l.split()[:2] in (["OP", "299"], ["AC", "299"])])
        self.assert_error(self.POINT, "mc_n '300' != 299")

    def test_missing_ac_of_a_pair_is_rejected(self):
        self.edit_samples(lambda ls: [l for l in ls if l.split()[:2] != ["AC", "17"]])
        self.assert_error(self.POINT, "draw 17: missing AC record")

    def test_duplicated_op_is_rejected(self):
        def dup(ls):
            first = next(l for l in ls if l.startswith("OP 5 "))
            return ls + [first]
        self.edit_samples(dup)
        self.assert_error(self.POINT, "duplicate OP record for draw 5")

    def test_non_finite_sample_token_is_rejected(self):
        def poison(ls):
            out = []
            for l in ls:
                p = l.split()
                if p[:2] == ["AC", "3"]:
                    p[2] = "nan"
                    l = " ".join(p)
                out.append(l)
            return out
        self.edit_samples(poison)
        self.assert_error(self.POINT, "non-finite")

    def test_stale_population_pin_is_rejected(self):
        self.edit_samples(lambda ls: ls + [""], repin=False)  # bytes change, pin does not
        self.assert_error(self.POINT, "does not match its selection pin")

    def test_edited_sample_value_with_summary_untouched_fails_even_repinned(self):
        def tweak(ls):
            out = []
            for l in ls:
                p = l.split()
                if p[:2] == ["AC", "10"]:
                    p[2] = "30.0"
                    l = " ".join(p)
                out.append(l)
            return out
        self.edit_samples(tweak)
        self.assert_error(self.POINT)

    def test_missing_sample_file_is_rejected(self):
        (self.fx.root / self.entry()["path"]).unlink()
        self.assert_error(self.POINT, "missing sample file")

    @in_place
    def test_unpinned_grid_point_is_rejected(self):
        del self.fx.selection["records"][self.RECORD]["mc_samples"]["files"][self.POINT]
        self.fx.save_selection()
        self.assert_error(self.POINT, "no pinned sample file")

    def test_incorrect_av0_in_summary_is_rejected(self):
        self.fx.set_cell(self.RECORD, self.POINT, "av0_db", "41.5")
        self.assert_error(self.POINT, "av0_db")

    def test_join_record_changed_is_rejected(self):
        # Alter the joined deterministic Av0 AND re-pin it: the summary's own
        # Av0 no longer matches the explicitly selected join.
        self.fx.set_cell("open-loop-ac-floating-inn", self.POINT, "av0_db", "41.5")
        self.assert_error(self.POINT, "av0_db")

    @in_place
    def test_join_keeps_the_provenance_the_summary_was_measured_against(self):
        # The CMRR summary states the Av0 of the superseded inn-floating
        # record; selecting the corrected open-loop record as the primary
        # open-loop source must not silently re-stamp it (issue #101).
        join = self.fx.selection["records"][self.RECORD]["mc_samples"]["av0_join"]
        self.assertEqual(join, "open-loop-ac-floating-inn")
        self.assertNotEqual(
            self.fx.selection["records"][join]["csv"], self.fx.selection["records"]["open-loop-ac"]["csv"]
        )
        self.assertEqual(self.fx.build()["errors"], [])
        # Repointing the join at the corrected record is caught: its Av0 is
        # not the one the pinned samples' summary carries.
        self.fx.selection["records"][self.RECORD]["mc_samples"]["av0_join"] = "open-loop-ac"
        self.fx.save_selection()
        self.assert_error(self.POINT, "av0_db")

    def test_unparseable_join_csv_keeps_the_per_point_diagnostics(self):
        join = self.fx.selection["records"][self.RECORD]["mc_samples"]["av0_join"]
        rec = self.fx.selection["records"][join]
        path = self.fx.root / rec["csv"]
        path.write_bytes(b"\xff")
        rec["csv_sha256"] = generate.sha256_file(path)
        self.fx.save_selection()
        errors = self.assert_error(f"Av0 join {join}: record {join}: cannot parse {rec['csv']}")
        self.assertTrue(any("no finite Av0 in the joined record" in e for e in errors), errors)

    @in_place
    def test_join_record_must_be_a_selected_record(self):
        self.fx.selection["records"][self.RECORD]["mc_samples"]["av0_join"] = "nope"
        self.fx.save_selection()
        with self.assertRaises(generate.SelectionError):
            self.fx.build()

    @in_place
    def test_av0_source_cannot_depend_on_itself(self):
        self.fx.selection["records"][self.RECORD]["mc_samples"]["av0_join"] = self.RECORD
        self.fx.save_selection()
        with self.assertRaisesRegex(generate.SelectionError, "cyclic mc_samples.av0_join: cmrr-mismatch -> cmrr-mismatch"):
            self.fx.build()

    @in_place
    def test_sample_file_may_not_be_named_without_its_pin(self):
        del self.entry()["sha256"]
        self.fx.save_selection()
        with self.assertRaises(generate.SelectionError):
            self.fx.build()

    @in_place
    def test_statistics_check_requires_pinned_samples(self):
        del self.fx.selection["records"][self.RECORD]["mc_samples"]
        self.fx.save_selection()
        with self.assertRaises(generate.SelectionError):
            self.fx.build()


class CmrrPointStats(unittest.TestCase):
    """The shared pure helper: acceptance rules and the linear-domain bound."""

    VDD, VCM = 1.2, 0.6

    @staticmethod
    def op(vout=0.6, vd1=0.5, vd2=0.5, vtail=0.3):
        return [vout, vd1, vd2, vtail, 0.5, 1e-4]

    def build(self, draws):
        ops = {k: d[0] for k, d in enumerate(draws)}
        acs = {k: d[1] for k, d in enumerate(draws)}
        return mc_samples.point_stats(len(draws), ops, acs, 40.0, self.VDD, self.VCM, 0.02, 0.15, 0.05)

    def test_accepts_excludes_and_counts_by_the_bench_rules(self):
        good = (self.op(), [-10.0, -10.0, -10.0])
        draws = [good, good, (self.op(), [-12.0, -12.0, -12.0]),
                 (self.op(vout=0.9), [-10.0, -10.0, -10.0]),     # |vout-vcm| > 0.15*vdd
                 (self.op(vtail=0.01), [-10.0, -10.0, -10.0]),   # inside rail margin
                 (self.op(), [-10.0, -10.2, -10.0])]             # plateau 0.2 dB > 0.05
        st = self.build(draws)
        self.assertEqual((st["mc_n"], st["mc_n_ok"], st["mc_n_excluded"]), (6, 3, 3))
        self.assertEqual((st["op_fail"], st["plateau_fail"]), (2, 1))
        self.assertAlmostEqual(st["plateau_max_db"], 0.2)

    def test_bound_is_linear_domain_sample_sigma(self):
        import math
        a = [-10.0, -12.0, -14.0]
        draws = [(self.op(), [x, x, x]) for x in a]
        lin = [10 ** (x / 20) for x in a]
        mu = sum(lin) / 3
        sd = math.sqrt(sum((v - mu) ** 2 for v in lin) / 2)
        st = self.build(draws)
        self.assertAlmostEqual(st["acm_lin_mean"], mu)
        self.assertAlmostEqual(st["acm_lin_sigma"], sd)
        self.assertAlmostEqual(st["cmrr_3sigma_db"], 40.0 - 20 * math.log10(mu + 3 * sd))
        self.assertAlmostEqual(st["cmrr_db_min"], 40.0 - (-10.0))

    def test_fewer_than_two_accepted_draws_is_an_error(self):
        with self.assertRaises(mc_samples.SampleError):
            self.build([(self.op(), [-10.0] * 3), (self.op(vout=0.9), [-10.0] * 3)])


class HistoricalEvidence(RawAuditCase):
    """Issue #628 (DR-0015): a record declared `historical` is superseded
    evidence of another netlist. The declaration exempts it from the
    same-netlist comparison and from nothing else; a row reads it only through
    a matching declaration and is then UNVERIFIED. The committed fixture is the
    positive control: nothing in it is historical, so it reads exactly as
    before the netlist change."""

    OFFSET_POINT = "mos_ss_mismatch_27C_1.20V"
    CMRR_POINT = "mos_tt_27C_1.20V"
    ENVELOPE_DUT = {
        "cmrr-psrr": ("cmrr_psrr_klt", ("cmrr_envelope", "psrr_envelope")),
        "open-loop-ac": ("klt_raw", ("ac", "op")),
    }
    GRADED = ("class", "verdict", "binding", "bound", "measured_worst", "measured_best", "load", "coverage", "context")

    def lumped_hash(self) -> str:
        """Normalized hash of the netlist every committed snapshot simulated."""
        return generate.normalized_netlist_hash(self.fx.root / self.fx.selection["design_netlist"])

    def row(self, rid: str) -> dict:
        return next(r for r in self.fx.selection["rows"] if r["id"] == rid)

    def declare(self, netlist: str, records=HISTORICAL_RECORDS, rows=HISTORICAL_ROWS, superseded_by: str = DR_0015) -> None:
        for key in records:
            self.fx.selection["records"][key]["historical"] = {
                "netlist_normalized_sha256": netlist, "superseded_by": superseded_by,
            }
        for rid in rows:
            self.row(rid)["historical"] = {
                "netlist_normalized_sha256": netlist, "superseded_by": superseded_by,
                "release_condition": RELEASE,
            }
        self.fx.save_selection()

    def _envelopes_ran_the_selected_snapshot(self, record: str) -> None:
        """A batch envelope records the hash of the DUT it ran; move that
        recorded hash with the selected snapshot (the measurements stay)."""
        rec = self.fx.selection["records"][record]
        population, kinds = self.ENVELOPE_DUT[record]
        want = generate.sha256_file(self.fx.root / rec["netlist_snapshot"]).removeprefix("sha256:")
        for kind in kinds:
            pin = rec[population]["files"][kind]
            path = self.fx.root / pin["path"]
            doc = json.loads(path.read_text(encoding="utf-8"))
            dut = [e for e in doc["environment"]["netlist_closure"] if Path(e["path"]).name == "opamp_core.spice"]
            self.assertEqual(len(dut), 1, (record, kind))
            dut[0]["sha256"] = want
            path.write_text(json.dumps(doc), encoding="utf-8")
            pin["sha256"] = generate.sha256_file(path)
        self.fx.save_selection()

    def move_design_netlist(self, detach_open_loop: bool = True) -> None:
        """The netlist change of #237, in the fixture: the committed design
        netlist gains an element and every record not kept as historical is
        re-pointed at it, as a re-run on the drawn netlist would be. The
        corrected open-loop record joins the floating-inn record for its
        DC-continuity evidence (#101); that record becomes historical, so the
        join is refused and the record's batch population is detached exactly
        as the bound-comparison controls detach it (issue #497 owns that
        record)."""
        design = self.fx.root / self.fx.selection["design_netlist"]
        moved = design.read_text(encoding="utf-8") + "\nRdummy vdd vss 1e9\n"
        design.write_text(moved, encoding="utf-8")
        for key, rec in self.fx.selection["records"].items():
            if key not in HISTORICAL_RECORDS:
                (self.fx.root / rec["netlist_snapshot"]).write_text(moved, encoding="utf-8")
        for record in self.ENVELOPE_DUT:
            self._envelopes_ran_the_selected_snapshot(record)
        if detach_open_loop:
            self.fx.detach_klt_population()

    @contextlib.contextmanager
    def preserve(self, *rels):
        """Snapshot the selection and the bytes of `rels` (repo-relative), and
        restore them on exit so subTests need no fresh Fixture."""
        saved_selection = json.loads(json.dumps(self.fx.selection))
        saved = [(self.fx.root / rel, (self.fx.root / rel).read_bytes()) for rel in rels]
        try:
            yield
        finally:
            for path, original in saved:
                path.write_bytes(original)
            self.fx.selection = saved_selection
            self.fx.save_selection()

    def moved_and_declared(self) -> str:
        lumped = self.lumped_hash()
        self.move_design_netlist()
        self.declare(lumped)
        return lumped

    def test_rows_read_as_on_main_until_the_netlist_moves(self):
        before = rows_by_id(self.fx.build())
        cmrr = before["cmrr_mismatch"]
        self.assertEqual(
            (cmrr["verdict"], cmrr["measured_worst"]["value"], cmrr["measured_worst"]["point"]),
            ("PASS", "26.6826", "mos_ss_-40C_1.08V"),
        )
        self.assertTrue(cmrr["meets_bound"])
        for rid in ("offset_mc_3sigma", "offset_mc_total"):
            self.assertEqual(before[rid]["verdict"], "MEASURED", rid)
        for rid in HISTORICAL_ROWS:
            self.assertNotIn("historical", before[rid], rid)
        lumped = self.lumped_hash()
        self.move_design_netlist()
        self.declare(lumped)
        after = rows_by_id(self.fx.build())
        for rid in HISTORICAL_ROWS:
            self.assertEqual(after[rid]["verdict"], "UNVERIFIED", rid)
            self.assertEqual(
                (after[rid]["measured_worst"]["value"], after[rid]["measured_worst"]["point"]),
                (before[rid]["measured_worst"]["value"], before[rid]["measured_worst"]["point"]),
                rid,
            )
            self.assertEqual(after[rid]["measured_best"], before[rid]["measured_best"], rid)

    def test_moved_netlist_without_declarations_is_still_an_error(self):
        """The one rule on main, unchanged: an undeclared record of another
        netlist is an error on every row that reads it."""
        self.move_design_netlist()
        content = self.fx.build()
        rows = rows_by_id(content)
        errors = self.errors(content)
        self.assertEqual(len(errors), 4, errors)  # Three rows and the source of the CMRR Av0 join.
        self.assertTrue(any("Av0 join open-loop-ac-floating-inn" in e for e in errors), errors)
        for rid in HISTORICAL_ROWS:
            self.assertEqual(rows[rid]["verdict"], "ERROR", rid)
            self.assertNotIn("historical", rows[rid], rid)
            self.assertTrue(any("characterizes a different circuit" in e for e in rows[rid]["errors"]), rid)
        self.assertEqual(content["overall"]["verdict"], "ERROR")

    def test_a_row_without_the_declaration_cannot_read_a_declared_record(self):
        self.moved_and_declared()
        del self.row("cmrr_mismatch")["historical"]
        self.fx.save_selection()
        content = self.fx.build()
        row = rows_by_id(content)["cmrr_mismatch"]
        self.assertEqual(row["verdict"], "ERROR")
        self.assertNotIn("historical", row)
        self.assertTrue(
            any("matching `historical` declaration" in e and "record cmrr-mismatch" in e for e in row["errors"]),
            row["errors"],
        )
        self.assertEqual(content["overall"]["verdict"], "ERROR")
        for rid in ("offset_mc_3sigma", "offset_mc_total"):
            self.assertEqual(rows_by_id(content)[rid]["verdict"], "UNVERIFIED", rid)

    def test_av0_source_pin_failure_blocks_the_consumer_and_mint(self):
        self.moved_and_declared()
        key = "open-loop-ac-floating-inn"
        rec = self.fx.selection["records"][key]
        rec["md_sha256"] = "sha256:" + "0" * 64
        self.fx.save_selection()
        content = self.fx.build()
        row = rows_by_id(content)["cmrr_mismatch"]
        self.assertEqual(content["overall"]["verdict"], "ERROR")
        self.assertEqual(row["verdict"], "ERROR")
        self.assertTrue(any(key in e and rec["md"] in e and "pin" in e for e in row["errors"]), row["errors"])
        self.assertIsNone(row["measured_worst"])
        self.assertEqual(row["coverage"]["valid"], 0)
        self.assertEqual(content["sources"]["cmrr-mismatch"]["samples"]["status"], "error")
        self.assertEqual(content["sources"][key]["historical"], rec["historical"])
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(generate.mint(self.fx.root, self.fx.selection_path), 1)
        self.assertIn("refusing to mint", err.getvalue())
        self.assertIsNone(generate.latest_report(self.fx.root / generate.REPORTS_REL))

    def test_invalid_av0_point_is_excluded_from_cmrr_extrema(self):
        self.moved_and_declared()
        pid = "mos_ss_-40C_1.08V"
        self.fx.set_cell("open-loop-ac-floating-inn", pid, "op_pass", "0")
        self.fx.set_cell("open-loop-ac-floating-inn", pid, "av0_db", "nan")
        content = self.fx.build()
        row = rows_by_id(content)["cmrr_mismatch"]
        self.assertEqual(row["verdict"], "UNVERIFIED")
        self.assertEqual(row["coverage"]["valid"], 44)
        self.assertIn("op_pass", row["coverage"]["invalid"][pid])
        self.assertFalse(row["coverage"]["complete"])
        self.assertNotEqual(row["measured_worst"]["point"], pid)
        self.assertGreater(float(row["measured_worst"]["value"]), 26.6826)
        self.assertEqual(content["sources"]["cmrr-mismatch"]["valid_points"], 44)

    def test_rejected_declarations_withhold_figures_and_bound_comparisons(self):
        self.moved_and_declared()
        for change in ("missing", "netlist_normalized_sha256", "superseded_by"):
            with self.subTest(change=change), self.preserve():
                for rid in HISTORICAL_ROWS:
                    row = self.row(rid)
                    if change == "missing":
                        del row["historical"]
                    elif change == "netlist_normalized_sha256":
                        row["historical"][change] = "sha256:" + "1" * 64
                    else:
                        row["historical"][change] = "spec/decision-records/0008-drawn-fingering-device-representation.md"
                self.fx.save_selection()
                content = self.fx.build()
                self.assertEqual(content["overall"]["verdict"], "ERROR")
                rows = rows_by_id(content)
                for rid in HISTORICAL_ROWS:
                    row = rows[rid]
                    self.assertEqual(row["verdict"], "ERROR")
                    self.assertIsNone(row.get("measured_worst"))
                    self.assertIsNone(row.get("measured_best"))
                    for field in ("context", "meets_bound", "violating_points", "fails_only_beyond_written_decimals"):
                        self.assertNotIn(field, row)
                    caveat = next(c for c in content["caveats"] if c.startswith("Historical (superseded)")
                                  and rid in c)
                    self.assertIn("ERROR", caveat)
                    self.assertNotIn("UNVERIFIED", caveat)
                self.assertTrue(rows["cmrr_mismatch"]["binding"])
                self.assertEqual(rows["cmrr_mismatch"]["bound"]["value"], "26.68")
                md = generate.render_markdown(generate.make_report(content, None, self.fx.root))
                for value in ("26.6826", "27.3996487", "46.6868332"):
                    self.assertNotIn(value, md)

    def test_offset_caveat_distinguishes_rows_with_different_verdicts(self):
        self.moved_and_declared()
        del self.row("offset_mc_total")["historical"]
        self.fx.save_selection()
        content = self.fx.build()
        caveat = next(c for c in content["caveats"] if "record `input-offset-mc`" in c)
        self.assertIn("(offset_mc_3sigma) are UNVERIFIED", caveat)
        self.assertIn("ERROR (offset_mc_total)", caveat)

    def test_declared_rows_are_graded_unverified_and_nothing_else_moves(self):
        lumped = self.lumped_hash()
        before = rows_by_id(self.fx.build())
        self.move_design_netlist()
        self.declare(lumped)
        content = self.fx.build()
        rows = rows_by_id(content)
        self.assertEqual(self.errors(content), [])
        for rid in HISTORICAL_ROWS:
            row = rows[rid]
            self.assertEqual(row["verdict"], "UNVERIFIED", rid)
            for absent in ("meets_bound", "violating_points"):
                self.assertNotIn(absent, row, (rid, absent))
            self.assertNotIn("raw_margin", row["measured_worst"], rid)
            self.assertEqual(
                row["historical"],
                {"netlist_normalized_sha256": lumped, "superseded_by": DR_0015, "release_condition": RELEASE},
                rid,
            )
        cmrr = rows["cmrr_mismatch"]
        self.assertEqual((cmrr["class"], cmrr["binding"]), ("ratified", True))
        self.assertEqual(cmrr["bound"], before["cmrr_mismatch"]["bound"])
        self.assertEqual(cmrr["bound"]["value"], "26.68")
        for rid in ("offset_mc_3sigma", "offset_mc_total"):
            self.assertEqual((rows[rid]["class"], rows[rid]["binding"]), ("measured", False), rid)
            self.assertNotIn("bound", rows[rid], rid)
        for rid, row in rows.items():
            if rid not in HISTORICAL_ROWS:
                for key in self.GRADED:
                    self.assertEqual(row.get(key), before[rid].get(key), (rid, key))
        self.assertEqual(sorted(content["overall"]["unverified_rows"]), sorted(HISTORICAL_ROWS))
        self.assertEqual(content["overall"]["verdict"], "FAIL")
        self.assertEqual(content["overall"]["ratified_pass"], len(RATIFIED_IDS) - len(LITERAL_FAIL_IDS) - 1)

    def test_an_unverified_binding_row_ranks_with_incomplete_and_never_passes(self):
        self.fx.heal_precision_rows()
        self.assertEqual(self.fx.build()["overall"]["verdict"], "PASS")
        self.moved_and_declared()
        content = self.fx.build()
        self.assertEqual(content["overall"]["verdict"], "INCOMPLETE")
        self.assertEqual(content["overall"]["verdict_counts"]["UNVERIFIED"], 3)
        self.assertEqual(content["overall"]["ratified_pass"], len(RATIFIED_IDS) - 1)
        self.assertIn("ranks with INCOMPLETE", content["overall"]["rule"])

    def test_a_declared_hash_that_is_not_the_snapshot_s_is_an_error(self):
        """A false declaration is refused naming the declared and the actual
        hash. No row reads the floating-inn record, so its false declaration
        surfaces through the join that reads it."""
        lumped = self.moved_and_declared()
        wrong = "sha256:" + ("0" if lumped[7] != "0" else "1") + lumped[8:]
        for key in HISTORICAL_RECORDS:
            with self.subTest(record=key), self.preserve():
                self.fx.selection["records"][key]["historical"]["netlist_normalized_sha256"] = wrong
                self.fx.save_selection()
                content = self.fx.build()
                errors = self.errors(content)
                self.assertEqual(content["overall"]["verdict"], "ERROR", errors)
                if key == "open-loop-ac-floating-inn":
                    self.assertTrue(any("mc_samples.av0_join names record 'open-loop-ac-floating-inn'" in e and wrong in e for e in errors), errors)
                    self.assertEqual(rows_by_id(content)["cmrr_mismatch"]["verdict"], "ERROR")
                else:
                    self.assertTrue(
                        any(f"record {key}: declared historical evidence of netlist {wrong}" in e and lumped in e for e in errors),
                        errors,
                    )
                    for row in content["rows"]:
                        if row.get("record") == key:
                            self.assertEqual(row["verdict"], "ERROR", row["id"])

    def test_a_record_of_the_committed_design_cannot_be_declared_historical(self):
        """Nothing has moved: every selected snapshot IS the committed design
        netlist, so a historical declaration contradicts the evidence."""
        self.declare(self.lumped_hash())
        content = self.fx.build()
        rows = rows_by_id(content)
        for rid in HISTORICAL_ROWS:
            self.assertEqual(rows[rid]["verdict"], "ERROR", rid)
            self.assertTrue(any("is the committed design netlist" in e for e in rows[rid]["errors"]), (rid, rows[rid]["errors"]))
        self.assertEqual(content["overall"]["verdict"], "ERROR")

    def test_a_join_across_netlists_is_an_error_in_either_direction(self):
        """Historical records join only historical records of the same
        declared hash: a join that crosses netlists or netlist standing is an
        error naming the join, whichever direction it crosses. The second case
        matters because no row reads the floating-inn record: its own
        same-netlist check would reach no verdict."""
        lumped = self.moved_and_declared()
        design = self.fx.selection["design_netlist"]

        def records(key):
            return self.fx.selection["records"][key]

        with self.subTest(join="historical record joining a record of the committed design"), self.preserve():
            records("cmrr-mismatch")["mc_samples"]["av0_join"] = "open-loop-ac"
            self.fx.save_selection()
            self.assert_error(
                "record cmrr-mismatch: mc_samples.av0_join names record 'open-loop-ac', which is not declared historical",
                f"while this record is historical evidence of netlist {lumped}",
            )

        with self.subTest(join="historical record joining an undeclared record"), self.preserve():
            del records("open-loop-ac-floating-inn")["historical"]
            self.fx.save_selection()
            self.assert_error(
                "mc_samples.av0_join names record 'open-loop-ac-floating-inn', which is not declared historical"
            )

        with self.subTest(join="two historical records of two netlists"), self.preserve(
            records("open-loop-ac-floating-inn")["netlist_snapshot"],
        ):
            snap = self.fx.root / records("open-loop-ac-floating-inn")["netlist_snapshot"]
            snap.write_text(snap.read_text(encoding="utf-8") + "\nRdummy vdd vss 2e9\n", encoding="utf-8")
            other = generate.normalized_netlist_hash(snap)
            self.assertNotIn(other, (lumped, generate.normalized_netlist_hash(self.fx.root / design)))
            records("open-loop-ac-floating-inn")["historical"]["netlist_normalized_sha256"] = other
            self.fx.save_selection()
            self.assert_error(
                "Av0 join record open-loop-ac-floating-inn simulated netlist", "never joined silently",
                "mc_samples.av0_join names record 'open-loop-ac-floating-inn'",
            )

        with self.subTest(join="record of the committed design joining a historical record"), self.preserve(
            records("cmrr-mismatch")["netlist_snapshot"],
        ):
            (self.fx.root / records("cmrr-mismatch")["netlist_snapshot"]).write_bytes((self.fx.root / design).read_bytes())
            del records("cmrr-mismatch")["historical"]
            del self.row("cmrr_mismatch")["historical"]
            self.fx.save_selection()
            self.assert_error(
                "Av0 join record open-loop-ac-floating-inn simulated netlist", "never joined silently",
                "mc_samples.av0_join names record 'open-loop-ac-floating-inn', which is historical evidence",
            )

    def test_a_current_record_cannot_join_a_historical_one_through_its_existing_join(self):
        """`open-loop-ac` joins the floating-inn record for its DC-continuity
        evidence (#101). With that record historical and the open-loop record
        on the committed design, the committed join itself is refused by name."""
        lumped = self.lumped_hash()
        self.move_design_netlist(detach_open_loop=False)
        self.declare(lumped, records=("cmrr-mismatch", "open-loop-ac-floating-inn"), rows=("cmrr_mismatch",))
        errors = self.assert_error("record open-loop-ac: klt_raw.dc_continuity names record 'open-loop-ac-floating-inn'")
        continuity = [e for e in errors if "dc_continuity" in e]
        self.assertTrue(
            any("which is historical evidence of netlist " + lumped in e for e in continuity), continuity
        )
        self.assertTrue(any("is not the same circuit as" in e for e in continuity), continuity)
        self.assertTrue(all("record input-offset-mc: " in e for e in errors if "dc_continuity" not in e), errors)

    def test_pins_and_audits_still_bind_on_a_declared_record(self):
        self.moved_and_declared()
        self.assertEqual(self.errors(self.fx.build()), [])
        offset = self.fx.selection["records"]["input-offset-mc"]
        samples = self.fx.selection["records"]["cmrr-mismatch"]["mc_samples"]["files"][self.CMRR_POINT]["path"]

        def stale_sample_file():
            path = self.fx.root / samples
            path.write_text(path.read_text(encoding="utf-8") + "\n", encoding="utf-8")

        def tampered_pin():
            self.fx.selection["records"]["input-offset-mc"]["csv_sha256"] = "sha256:" + "0" * 64
            self.fx.save_selection()

        cases = (
            (
                "fabricated sigma",
                lambda: self.fx.set_cell("input-offset-mc", self.OFFSET_POINT, "sigma_vos_v", "0.008956746"),
                "offset_mc_3sigma",
                (f"point {self.OFFSET_POINT} fails definition check offset_mc_statistics: sigma_vos_v",),
            ),
            (
                "fabricated mean plus three sigma total",
                lambda: self.fx.set_cell("input-offset-mc", self.OFFSET_POINT, "vos_total_wc_det_plus_3sigma_v", "0.042223313"),
                "offset_mc_total",
                (f"point {self.OFFSET_POINT} fails definition check offset_mc_statistics: vos_total_wc_det_plus_3sigma_v",),
            ),
            (
                "fabricated CMRR statistic",
                lambda: self.fx.set_cell("cmrr-mismatch", self.CMRR_POINT, "cmrr_3sigma_db", "20.0"),
                "cmrr_mismatch",
                (f"point {self.CMRR_POINT} fails definition check",),
            ),
            (
                "edited draws file, not re-pinned",
                lambda: self.fx.set_draw_cell("input-offset-mc", self.OFFSET_POINT, 5, "vos_v", "0.0099999999", repin=False),
                "offset_mc_3sigma",
                ("does not match its selection pin",),
            ),
            (
                "edited sample file, not re-pinned",
                stale_sample_file,
                "cmrr_mismatch",
                (f"point {self.CMRR_POINT}", "does not match its selection pin"),
            ),
            (
                "tampered summary pin",
                tampered_pin,
                "offset_mc_3sigma",
                (f"{offset['csv']} does not match its selection pin",),
            ),
        )
        for name, perturb, rid, fragments in cases:
            with self.subTest(perturbation=name), self.preserve(
                offset["csv"], offset["md"], offset["draws_csv"],
                self.fx.selection["records"]["cmrr-mismatch"]["csv"],
                self.fx.selection["records"]["cmrr-mismatch"]["md"], samples,
            ):
                perturb()
                content = self.fx.build()
                self.assertEqual(content["overall"]["verdict"], "ERROR", name)
                row = rows_by_id(content)[rid]
                self.assertEqual(row["verdict"], "ERROR", name)
                for fragment in fragments:
                    self.assertTrue(any(fragment in e for e in row["errors"]), (name, fragment, row["errors"]))

    def test_dropping_the_rows_and_records_instead_of_declaring_them_is_an_error(self):
        self.move_design_netlist()
        for row_ids, record, inventory_label in (
            (("cmrr_mismatch",), "cmrr-mismatch", "CMRR (mismatch-inclusive)"),
            (("offset_mc_3sigma", "offset_mc_total"), "input-offset-mc", "Input offset (3 sigma, MC)"),
        ):
            with self.subTest(record=record), self.preserve():
                self.fx.selection["rows"] = [r for r in self.fx.selection["rows"] if r["id"] not in row_ids]
                del self.fx.selection["records"][record]
                self.fx.save_selection()
                content = self.fx.build()
                self.assertEqual(content["overall"]["verdict"], "ERROR")
                self.assertIn(
                    f"testbenches.txt row {inventory_label!r} has no row in the selection", content["errors"]
                )

    def test_mint_no_longer_refuses_once_the_move_is_declared(self):
        lumped = self.lumped_hash()
        self.move_design_netlist()
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(generate.mint(self.fx.root, self.fx.selection_path), 1)
        self.assertIn("refusing to mint a report whose inputs are in error", err.getvalue())
        self.assertIsNone(generate.latest_report(self.fx.root / generate.REPORTS_REL))
        self.declare(lumped)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(generate.mint(self.fx.root, self.fx.selection_path), 0)
            self.assertEqual(generate.check(self.fx.root, self.fx.selection_path, None), 0)
        report_path = generate.latest_report(self.fx.root / generate.REPORTS_REL)
        report = json.loads(report_path.read_text(encoding="utf-8"))
        self.assertEqual(report["content"]["overall"]["verdict"], "FAIL")
        for rid in HISTORICAL_ROWS:
            self.assertEqual(rows_by_id(report["content"])[rid]["verdict"], "UNVERIFIED", rid)
        envelope = json.loads((self.fx.root / generate.ENVELOPE_REL).read_text(encoding="utf-8"))
        self.assertEqual(envelope["status"], "fail")
        self.assertIn("## Historical evidence of a superseded netlist", report_path.with_suffix(".md").read_text(encoding="utf-8"))

    def test_historical_figures_appear_only_as_labelled_context(self):
        lumped = self.moved_and_declared()
        content = self.fx.build()
        md = generate.render_markdown(generate.make_report(content, None, self.fx.root))
        heading = "## Historical evidence of a superseded netlist"
        section = md.split(heading, 1)[1].split("\n## ", 1)[0]
        mentions = [line for line in md.splitlines() if "26.6826" in line]
        self.assertEqual(len(mentions), 1, mentions)
        self.assertIn(mentions[0], section)
        for fragment in (lumped, DR_0015, RELEASE, "**UNVERIFIED**", "≥ 26.68 dB", "ratified, binding"):
            self.assertIn(fragment, mentions[0], fragment)
        for rid in HISTORICAL_ROWS:
            self.assertNotIn(f"- **{self.row(rid)['spec_row']}**", md.replace(section, ""))
        binding_table = md.split("## Ratified rows (binding)", 1)[1].split("\n## ", 1)[0]
        self.assertNotIn("mismatch-inclusive", binding_table)
        superseded_table = md.split("## Superseded ratified bound", 1)[1].split("\n## ", 1)[0]
        self.assertNotIn("mismatch-inclusive", superseded_table)
        self.assertIn("systematic nominal-device floor", superseded_table)

    def test_report_caveats_name_the_netlist_the_figures_describe(self):
        lumped = self.moved_and_declared()
        content = self.fx.build()
        env = content["environment"]
        self.assertNotEqual(env["design_netlist_normalized_sha256"], lumped)
        self.assertEqual(len(content["caveats"]), len(self.fx.selection["caveats"]) + len(HISTORICAL_RECORDS))
        for key in HISTORICAL_RECORDS:
            caveat = next(c for c in content["caveats"] if c.startswith(f"Historical (superseded) evidence, record `{key}`"))
            for fragment in (
                lumped, "NOT the committed design netlist",
                f"{self.fx.selection['design_netlist']} ({env['design_netlist_normalized_sha256']})",
                DR_0015, "(DR-0015)",
            ):
                self.assertIn(fragment, caveat, (key, fragment))
        cmrr_caveat = next(c for c in content["caveats"] if "record `cmrr-mismatch`" in c)
        self.assertIn("Rows reading it (cmrr_mismatch) are UNVERIFIED on the committed design", cmrr_caveat)
        self.assertIn("Release condition: " + RELEASE, cmrr_caveat)
        floating_caveat = next(c for c in content["caveats"] if "record `open-loop-ac-floating-inn`" in c)
        self.assertIn("No row reads it directly. It is joined by cmrr-mismatch:mc_samples.av0_join.", floating_caveat)
        md = generate.render_markdown(generate.make_report(content, None, self.fx.root))
        self.assertIn("Historical-evidence rule: " + generate.HISTORICAL_RULE, md)
        self.assertIn("Historical-evidence rule: " + content["historical_rule"], md)
        self.assertIn(
            f"**3 row(s) UNVERIFIED**: `cmrr_mismatch`, `offset_mc_3sigma`, `offset_mc_total` read records declared historical",
            md,
        )
        for key in HISTORICAL_RECORDS:
            self.assertIn(f"| {key} (**historical**: netlist `{lumped[7:19]}`, superseded by `{DR_0015}`)", md)
        for caveat in content["caveats"][len(self.fx.selection["caveats"]):]:
            self.assertIn(f"- {caveat}", md)

    @in_place
    def test_a_selection_without_historical_records_emits_no_historical_text(self):
        content = self.fx.build()
        self.assertNotIn("historical_rule", content)
        self.assertNotIn("unverified_rows", content["overall"])
        self.assertNotIn("UNVERIFIED", content["overall"]["rule"])
        self.assertFalse(any("historical" in row for row in content["rows"]))
        self.assertFalse(any("historical" in src for src in content["sources"].values()))
        self.assertEqual(content["caveats"], self.fx.selection["caveats"])
        md = generate.render_markdown(generate.make_report(content, None, self.fx.root))
        for absent in ("Historical-evidence rule", "## Historical evidence", "row(s) UNVERIFIED", "**historical**"):
            self.assertNotIn(absent, md)

    @in_place
    def test_declaration_shape_is_validated(self):
        design_hash = generate.normalized_netlist_hash(REPO / self.fx.selection["design_netlist"])
        record = self.fx.selection["records"]["cmrr-mismatch"]
        for bad, fragment in (
            ("lumped netlist", "must be an object with exactly"),
            ({}, "must be an object with exactly"),
            ({"netlist_normalized_sha256": design_hash}, "must be an object with exactly"),
            ({"netlist_normalized_sha256": design_hash, "superseded_by": DR_0015, "note": "x"}, "must be an object with exactly"),
            ({"netlist_normalized_sha256": design_hash.removeprefix("sha256:"), "superseded_by": DR_0015}, "64 hex digits"),
            ({"netlist_normalized_sha256": design_hash[:-1], "superseded_by": DR_0015}, "64 hex digits"),
            ({"netlist_normalized_sha256": design_hash, "superseded_by": "spec/target-spec.md"}, "spec/decision-records/"),
            ({"netlist_normalized_sha256": design_hash, "superseded_by": ""}, "non-empty string"),
        ):
            with self.subTest(declaration=bad):
                record["historical"] = bad
                self.fx.save_selection()
                with self.assertRaisesRegex(generate.SelectionError, re.escape(fragment)):
                    self.fx.build()
        del record["historical"]
        row = self.row("cmrr_mismatch")
        for bad, fragment in (
            ({"netlist_normalized_sha256": design_hash, "superseded_by": DR_0015}, "release_condition"),
            ({"netlist_normalized_sha256": design_hash, "superseded_by": DR_0015, "release_condition": " "}, "non-empty string"),
        ):
            with self.subTest(row_declaration=bad):
                row["historical"] = bad
                self.fx.save_selection()
                with self.assertRaisesRegex(generate.SelectionError, re.escape(fragment)):
                    self.fx.build()
        del row["historical"]
        self.row("area")["historical"] = {
            "netlist_normalized_sha256": design_hash, "superseded_by": DR_0015, "release_condition": RELEASE,
        }
        self.fx.save_selection()
        with self.assertRaisesRegex(generate.SelectionError, "pending row"):
            self.fx.build()

    @in_place
    def test_row_declaration_must_be_the_record_s(self):
        design_hash = generate.normalized_netlist_hash(REPO / self.fx.selection["design_netlist"])
        record = self.fx.selection["records"]["cmrr-mismatch"]
        row = self.row("cmrr_mismatch")

        row["historical"] = {
            "netlist_normalized_sha256": design_hash, "superseded_by": DR_0015, "release_condition": RELEASE,
        }
        self.fx.save_selection()
        content = self.fx.build()
        self.assertEqual(rows_by_id(content)["cmrr_mismatch"]["verdict"], "ERROR")
        self.assertTrue(any("record cmrr-mismatch is not declared historical" in e for e in self.errors(content)))

        record["historical"] = {"netlist_normalized_sha256": design_hash, "superseded_by": DR_0015}
        row["historical"]["netlist_normalized_sha256"] = "sha256:" + "1" * 64
        self.fx.save_selection()
        errors = self.errors(self.fx.build())
        self.assertTrue(any("`historical.netlist_normalized_sha256`" in e and "does not match record cmrr-mismatch" in e for e in errors), errors)
        self.assertFalse(any("`historical.superseded_by`" in e for e in errors), errors)

        row["historical"]["netlist_normalized_sha256"] = design_hash
        row["historical"]["superseded_by"] = "spec/decision-records/0008-drawn-fingering-device-representation.md"
        self.fx.save_selection()
        errors = self.errors(self.fx.build())
        self.assertTrue(any("`historical.superseded_by`" in e and "does not match record cmrr-mismatch" in e for e in errors), errors)
        self.assertFalse(any("`historical.netlist_normalized_sha256`" in e for e in errors), errors)

    @no_fixture
    def test_readme_states_what_unverified_means_and_which_netlist_it_describes(self):
        readme = (HERE / "README.md").read_text(encoding="utf-8")
        table_row = next(line for line in readme.splitlines() if line.startswith("| `UNVERIFIED` |"))
        for fragment in ("historical", "superseded netlist", "INCOMPLETE", "labelled context"):
            self.assertIn(fragment, table_row, fragment)
        for fragment in (DR_0015, "#105", "#237", "input-offset-mc", "open-loop-ac-floating-inn", "cmrr-mismatch"):
            self.assertIn(fragment, readme, fragment)


class LoadCondition(unittest.TestCase):
    """The reported CL is validated, not copied (issue #194).

    Nine controls change at most the selection and build from a private
    selection file over the committed evidence in place, copying nothing
    (issue #581); the two that edit the source Markdown build a `Fixture`."""

    def setUp(self) -> None:
        self.adopt(InPlaceEvidence())

    def tearDown(self) -> None:
        self.fx.close()

    def adopt(self, tree: Fixture | InPlaceEvidence) -> None:
        self.fx = tree
        self.selection = tree.selection

    def private_tree(self) -> None:
        """A control that edits its source Markdown cannot edit the committed
        tree in place: give it a private copy of the evidence."""
        self.fx.close()
        self.adopt(Fixture())

    def row(self, rid: str) -> dict:
        return next(r for r in self.selection["rows"] if r["id"] == rid)

    def build_row(self, rid: str) -> dict:
        self.fx.save_selection()
        return rows_by_id(self.fx.build())[rid]

    def test_committed_ac_rows_are_verified_against_source(self):
        row = self.build_row("gbw")
        self.assertEqual(row["load_check"]["status"], "verified")
        self.assertIn("2e-12 F", row["load"])
        self.assertEqual(row["verdict"], "PASS")

    def test_wrong_label_is_error_not_a_verified_claim(self):
        self.row("gbw")["load_condition"]["cl"] = "200 pF"
        row = self.build_row("gbw")
        self.assertEqual(row["verdict"], "ERROR")
        self.assertEqual(row["load_check"]["status"], "contradicted")
        self.assertTrue(any("ratified" in e for e in row["errors"]))
        self.assertTrue(any("selected record" in e for e in row["errors"]))
        self.assertNotIn("verified:", row["load"])

    def test_contradiction_is_diagnosed_independent_of_electrical_pass_fail(self):
        # the load error is named whatever the electrical verdict is.
        self.row("dc_gain")["load_condition"]["cl"] = "5 pF"
        row = self.build_row("dc_gain")
        self.assertEqual(row["verdict"], "ERROR")
        self.assertTrue(any("contradicts" in e for e in row["errors"]))

    def test_equivalent_units_compare_equal(self):
        for text in ("2e-12 F", "2000 fF", "0.002 nF", "2.0 pF"):
            self.row("gbw")["load_condition"]["cl"] = text
            row = self.build_row("gbw")
            self.assertEqual(row["load_check"]["status"], "verified", text)
            self.assertEqual(row["verdict"], "PASS", text)

    def test_bad_unit_is_error(self):
        self.row("gbw")["load_condition"]["cl"] = "2 henries"
        self.assertEqual(self.build_row("gbw")["verdict"], "ERROR")

    def test_missing_source_metadata_is_disclosed_unverified(self):
        self.private_tree()
        self.fx.detach_klt_population()  # this control is about the prose load statement alone
        md = self.fx.root / self.fx.selection["records"]["open-loop-ac"]["md"]
        md.write_text(md.read_text(encoding="utf-8").replace("CL = 2e-12 F", "load stated elsewhere"), encoding="utf-8")
        self.fx.selection["records"]["open-loop-ac"]["md_sha256"] = generate.sha256_file(md)
        self.fx.save_selection()
        row = self.build_row("gbw")
        self.assertEqual(row["load_check"]["status"], "unverified")
        self.assertIn("UNVERIFIED", row["load"])
        self.assertEqual(row["verdict"], "PASS")

    def test_source_contradicting_ratified_load_is_error(self):
        self.private_tree()
        self.fx.detach_klt_population()
        md = self.fx.root / self.fx.selection["records"]["open-loop-ac"]["md"]
        md.write_text(md.read_text(encoding="utf-8").replace("CL = 2e-12 F", "CL = 2e-10 F"), encoding="utf-8")
        self.fx.selection["records"]["open-loop-ac"]["md_sha256"] = generate.sha256_file(md)
        self.fx.save_selection()
        row = self.build_row("gbw")
        self.assertEqual(row["verdict"], "ERROR")
        self.assertTrue(any("selected record" in e for e in row["errors"]))

    def test_dc_rows_claim_no_load(self):
        row = self.build_row("offset_systematic")
        self.assertEqual(row["load_check"]["status"], "not_applicable")
        self.assertIn("DC analysis", row["load"])
        self.assertNotIn("verified", row["load"])

    def test_dc_applicability_is_not_a_way_around_a_contradicting_source(self):
        row_sel = self.row("quiescent_current")
        row_sel["load_condition"]["applicability"] = "applies"
        row_sel["load_condition"]["cl"] = "9 pF"
        self.assertEqual(self.build_row("quiescent_current")["verdict"], "ERROR")

    def test_unknown_applicability_and_free_text_load_rejected(self):
        self.row("gbw")["load_condition"]["applicability"] = "whatever"
        self.assertEqual(self.build_row("gbw")["verdict"], "ERROR")
        self.row("gbw")["load_condition"]["applicability"] = "applies"
        self.row("gbw")["load"] = "CL = 200 pF"
        self.fx.save_selection()
        with self.assertRaises(generate.SelectionError):
            self.fx.build()

    def test_conditions_prose_is_labelled_descriptive(self):
        self.assertIn("descriptive", self.build_row("gbw")["conditions_provenance"])


class NoiseRawAudit(PointRawPinControlMixin, RawAuditCase):
    """Issue #213: the input-noise summary is audited against hash-pinned raw
    logs and in-band spectra; the logged integrated figure and the
    spectrum-derived quantities are checked independently."""

    RECORD = "input-noise"
    POINT = "mos_tt_27C_1.20V"
    KEEP_AUDIT = "keep_noise_audit"
    RAW_KEY = "noise_raw"
    RAW_NOUN = "noise"
    MISSING_PHRASE = "log/spectrum"
    DEFINITION_CHECK = "noise_raw_audit"

    def only_problem(self, tag: str, other: str) -> list:
        """The point fails the audit on `tag` and NOT on `other`."""
        errors = self.definition_error()
        self.assertTrue(any(f"[{tag}]" in e for e in errors), errors)
        self.assertFalse(any(f"[{other}]" in e for e in errors), errors)
        return errors

    # --- committed evidence -------------------------------------------------

    @in_place
    def test_shared_module_reproduces_every_committed_cell(self):
        import noise_post
        for row in common.read_csv_rows(self.fx.csv_path(self.RECORD))[1]:
            pid = row["point_id"]
            log = (self.fx.root / self.entry("log", pid)["path"]).read_text(encoding="utf-8")
            spec = (self.fx.root / self.entry("spectrum", pid)["path"]).read_text(encoding="utf-8")
            token, value = noise_post.parse_log_total(log)
            freqs, dens = noise_post.parse_spectrum(spec)
            self.assertEqual(token, row["vni_int_vrms"], pid)
            got = [noise_post.serialize(x) for x in noise_post.derive(freqs, dens, value)]
            self.assertEqual(got, [row[f] for f in noise_post.SPECTRUM_FIELDS], pid)

    # --- integrated-log vs spectrum-derived, independently -------------------

    def test_integrated_disagreement_with_refreshed_hash_fails_only_the_log_check(self):
        self.fx.set_cell(self.RECORD, self.POINT, "vni_int_vrms", "7.5E-05")  # repinned csv
        self.only_problem("integrated-log", "spectrum")

    def test_spectrum_derived_disagreement_with_refreshed_hash_fails_only_the_spectrum_check(self):
        for field in ("vni_1khz_v_rthz", "flicker_coeff_v2", "thermal_floor_v_rthz",
                      "flicker_corner_hz", "flicker_frac_of_msq", "vni_int_crosscheck_ratio"):
            with self.subTest(field=field), self.fx.restore_csv(self.RECORD):
                self.fx.set_cell(self.RECORD, self.POINT, field, "1.5")
                errors = self.only_problem("spectrum", "integrated-log")
                self.assertTrue(any(field in e and self.POINT in e for e in errors), errors)

    def test_changed_log_value_fails_the_log_check_not_the_spectrum_derivation(self):
        # the raw log is re-pinned (deliberate re-selection) but disagrees with
        # the summary; the spot/fit cells still follow from the spectrum.
        tok = self.cell("vni_int_vrms")
        self.edit_raw("log", lambda ls: [l.replace(tok, "9.99999E-05") if l.startswith("NOISE_INOISE_TOTAL") else l for l in ls])
        errors = self.assert_error(f"point {self.POINT} fails definition check noise_raw_audit")
        self.assertTrue(any("[integrated-log]" in e for e in errors), errors)
        # the cross-check ratio is derived from the LOGGED total, so it moves
        # with the log -- the only spectrum-tagged complaint
        spectrum_fields = {e.split("[spectrum] ")[1].split(" ")[0] for e in errors if "[spectrum]" in e}
        self.assertEqual(spectrum_fields, {"vni_int_crosscheck_ratio"})

    def test_changed_spectrum_sample_fails_only_spectrum_derived_cells(self):
        def bump(ls):
            parts = ls[30].split()
            parts[1] = "%.8e" % (float(parts[1]) * 1.01)
            return ls[:30] + ["  " + "  ".join(parts) + " "] + ls[31:]
        self.edit_raw("spectrum", bump)
        self.only_problem("spectrum", "integrated-log")

    # --- serialization boundaries ------------------------------------------

    def test_integrated_cell_is_exact_at_the_verbatim_token(self):
        tok = Decimal(self.cell("vni_int_vrms"))
        self.fx.set_cell(self.RECORD, self.POINT, "vni_int_vrms", format(tok, "f") + "0000")  # same value, longer
        self.assertEqual(self.errors(self.fx.build()), [])
        self.fx.set_cell(self.RECORD, self.POINT, "vni_int_vrms", format(tok + Decimal("1E-10"), "f"))  # 6th sig digit +1
        self.assert_error("[integrated-log]")

    def test_spectrum_cells_accept_the_serialization_and_reject_one_ulp_of_it(self):
        old = Decimal(self.cell("vni_1khz_v_rthz"))
        step = Decimal(1).scaleb(old.adjusted() - 5)  # one unit in the 6th significant digit
        self.fx.set_cell(self.RECORD, self.POINT, "vni_1khz_v_rthz", format(old, "f") + "000")
        self.assertEqual(self.errors(self.fx.build()), [])
        self.fx.set_cell(self.RECORD, self.POINT, "vni_1khz_v_rthz", format(old + step, "f"))
        self.assert_error("[spectrum] vni_1khz_v_rthz", self.POINT)
        self.fx.set_cell(self.RECORD, self.POINT, "vni_1khz_v_rthz", format(old - step, "f"))
        self.assert_error("[spectrum] vni_1khz_v_rthz")

    def test_summary_cannot_be_blank_or_non_numeric(self):
        for column, tag in (("vni_int_vrms", "integrated-log"), ("flicker_frac_of_msq", "spectrum")):
            with self.subTest(column=column):
                self.fx.set_cell(self.RECORD, self.POINT, column, "abc")
                self.assert_error(f"[{tag}]")

    @no_fixture
    def test_undefined_quantity_must_serialize_as_nan(self):
        import noise_post
        cell = lambda c, v, **kw: defchecks._cell_problem("x", c, noise_post.serialize(v), "pinned spectrum", 6, **kw)
        self.assertIsNone(cell("nan", float("nan")))
        self.assertIsNotNone(cell("1.0", float("nan")))
        self.assertIsNotNone(cell("nan", 1.0))
        self.assertIsNotNone(cell("nan", float("nan"), nan_ok=False))
        self.assertEqual(noise_post.serialize(float("nan")), "nan")
        self.assertEqual(noise_post.serialize(0.1 + 0.2), "0.3")

    # --- raw artifact problems (all point-specific) -------------------------

    @in_place
    def test_duplicate_json_key_is_a_selection_error(self):
        text = self.fx.selection_path.read_text(encoding="utf-8")
        needle = f'"{self.POINT}": {{"log"'
        broken = text.replace(needle, f'"{self.POINT}": {{}}, ' + needle, 1) if needle in text else None
        if broken is None:  # indent=2 layout: duplicate the key by hand
            idx = text.index(f'"{self.POINT}": {{\n')
            broken = text[:idx] + f'"{self.POINT}": {{}},\n' + text[idx:]
        self.fx.selection_path.write_text(broken, encoding="utf-8")
        with self.assertRaises(generate.SelectionError):
            self.fx.build()

    def test_duplicate_log_total_line_fails(self):
        self.edit_raw("log", lambda ls: ls + ["NOISE_INOISE_TOTAL 1.0E-04"])
        self.assert_error(f"point {self.POINT}: invalid noise log", "2 NOISE_INOISE_TOTAL lines")

    def test_missing_log_total_line_fails(self):
        self.edit_raw("log", lambda ls: [l for l in ls if not l.startswith("NOISE_INOISE_TOTAL")])
        self.assert_error(f"point {self.POINT}: invalid noise log", "no NOISE_INOISE_TOTAL line")

    def test_non_finite_log_total_fails(self):
        for bad in ("nan", "inf", "1e999", "-1.0E-05", "0"):
            with self.subTest(bad=bad), self.restore_raw("log"):
                self.edit_raw("log", lambda ls, bad=bad: [("NOISE_INOISE_TOTAL " + bad) if l.startswith("NOISE_INOISE_TOTAL") else l for l in ls])
                self.assert_error(f"point {self.POINT}: invalid noise log")

    def test_non_finite_spectrum_sample_fails(self):
        for bad in ("nan", "inf", "1e999", "-1e-6", "0"):
            with self.subTest(bad=bad), self.restore_raw("spectrum"):
                def poison(ls, bad=bad):
                    parts = ls[10].split()
                    parts[1] = bad
                    return ls[:10] + [" ".join(parts)] + ls[11:]
                self.edit_raw("spectrum", poison)
                self.assert_error(f"point {self.POINT}: invalid noise spectrum")

    def test_truncated_spectrum_fails(self):
        self.edit_raw("spectrum", lambda ls: ls[:-1])
        self.assert_error(f"point {self.POINT}: invalid noise spectrum", "expected 81 swept points, got 80")

    def test_malformed_row_fails(self):
        self.edit_raw("spectrum", lambda ls: ls[:5] + [" ".join(ls[5].split()[:3])] + ls[6:])
        self.assert_error(f"point {self.POINT}: invalid noise spectrum", "expected 4")

    def test_unordered_frequency_grid_fails(self):
        self.edit_raw("spectrum", lambda ls: ls[:7] + [ls[8], ls[7]] + ls[9:])
        self.assert_error(f"point {self.POINT}: invalid noise spectrum", "not strictly increasing")

    def test_wrong_band_grid_fails(self):
        def stretch(ls):
            out = []
            for l in ls:
                p = l.split()
                p[0] = p[2] = "%.8e" % (float(p[0]) * 1.5)
                out.append(" ".join(p))
            return out
        self.edit_raw("spectrum", stretch)
        self.assert_error(f"point {self.POINT}: invalid noise spectrum", "grid point 0 is")

    @in_place
    def test_band_must_match_the_documented_band(self):
        self.fx.selection["records"][self.RECORD]["noise_raw"]["band"]["points"] = 41
        self.fx.save_selection()
        with self.assertRaises(generate.SelectionError):
            self.fx.build()

    @no_fixture
    def test_runner_uses_the_shared_module(self):
        runner = (REPO / "sim" / "input-noise" / "run_noise_sweep.sh").read_text(encoding="utf-8")
        self.assertIn("noise_post.py", runner)
        self.assertNotIn("PYEOF", runner.split("noise_post.py")[1].split("done")[0])


class NoiseBatchAudit(RawAuditCase):
    """Issue #502: the input-noise summary audited against batch-derived
    `noise_raw` evidence -- the per-corner ngspice logs and spectra a `klt sim`
    run brings home, each bound to the envelope, request and bench body the
    population names, then audited by the unchanged `noise_raw_audit`. The
    committed selection still pins the local harness evidence (NoiseRawAudit is
    its regression control); these tests select the committed batch record in a
    fixture copy."""

    SUPPORTS_IN_PLACE = False  # Batch setup replaces the selected input-noise record.
    RECORD = "input-noise"
    POINT = "mos_tt_27C_1.20V"
    KEEP_AUDIT = "keep_noise_audit"
    RAW_KEY = "noise_raw"
    DEFINITION_CHECK = "noise_raw_audit"
    CELLS = ("vni_int_vrms", *noise_post.SPECTRUM_FIELDS)

    def setUp(self) -> None:
        super().setUp()
        if self.fx is not None:
            self.fx.select_noise_batch_record()

    # --- helpers over the flat `noise_raw.batch` artifacts ----------------------

    def batch(self) -> dict:
        return self.raw()["batch"]

    def batch_path(self, kind: str) -> Path:
        return self.fx.root / self.batch()["files"][kind]["path"]

    def edit_batch(self, kind: str, transform, repin: bool = True) -> None:
        path = self.batch_path(kind)
        path.write_text(transform(path.read_text(encoding="utf-8")), encoding="utf-8")
        if repin:
            self.batch()["files"][kind]["sha256"] = generate.sha256_file(path)
            self.fx.save_selection()

    def edit_batch_json(self, kind: str, mutate, repin: bool = True) -> None:
        def transform(text):
            doc = json.loads(text)
            mutate(doc)
            return json.dumps(doc)

        self.edit_batch(kind, transform, repin)

    @contextlib.contextmanager
    def restore_batch(self, *kinds: str):
        """Snapshot the named flat batch artifacts and their selection pins, and
        restore them on exit so a subTest needs no fresh Fixture."""
        files = self.batch()["files"]
        snapshot = [(files[k], self.fx.root / files[k]["path"]) for k in kinds]
        saved = [(pin, path, path.read_bytes(), pin["sha256"]) for pin, path in snapshot]
        try:
            yield
        finally:
            for pin, path, original, sha in saved:
                path.write_bytes(original)
                pin["sha256"] = sha
            self.fx.save_selection()

    def batch_rows(self) -> dict:
        return {row["point_id"]: row for row in common.read_csv_rows(self.fx.csv_path(self.RECORD))[1]}

    def harness_rows(self) -> dict:
        return {row["point_id"]: row for row in common.read_csv_rows(REPO / NOISE_HARNESS_CSV)[1]}

    # --- same-DUT control: the batch record against the harness record ----------

    def test_batch_evidence_verifies_all_45_points_and_reproduces_the_harness_cells(self):
        content = self.fx.build()
        self.assertEqual(self.errors(content), [])
        src = content["sources"][self.RECORD]
        noise = src["noise_raw"]
        self.assertEqual((noise["status"], noise["points"]), ("verified", 45))
        self.assertEqual((noise["batch"]["status"], noise["batch"]["job"]), ("verified", "klt-sim-4cebf120d3e5"))
        self.assertEqual(noise["batch"]["envelope"], NOISE_BATCH_FILES["envelope"])
        self.assertEqual((src["valid_points"], src["ngspice"]), (45, "ngspice-47"))
        self.assertIn("Batch noise evidence (issue #502)", content["noise_klt_audit_rule"])
        # The graded figure reproduces the harness record exactly at its six
        # significant digits at every point; every derived cell is within the
        # bench's own cross-host tolerance, and identical at six digits except
        # for the documented last-digit boundary cases.
        rel = self.noise_compare().TOLERANCES["inoise_int_vrms"]["rel"]
        batch, flips = self.batch_rows(), set()
        for pid, harness in self.harness_rows().items():
            for field in self.CELLS:
                got, want = float(batch[pid][field]), float(harness[field])
                self.assertLessEqual(abs(got - want), rel * abs(want), (pid, field))
                if noise_post.serialize(got) != noise_post.serialize(want):
                    flips.add((pid, field))
        self.assertEqual(flips, NOISE_BATCH_SIXTH_DIGIT_FLIPS)
        self.assertFalse(any(field == "vni_int_vrms" for _, field in flips))
        row = rows_by_id(content)["input_noise"]
        self.assertEqual((row["verdict"], row["measured_worst"]["point"]), ("FAIL", "mos_fs_125C_1.08V"))
        worst = batch["mos_fs_125C_1.08V"]["vni_int_vrms"]
        self.assertEqual(Decimal(row["measured_worst"]["value"]), Decimal(worst) * Decimal(10) ** 6)
        harness_worst = max(self.harness_rows().values(), key=lambda r: float(r["vni_int_vrms"]))
        self.assertEqual((noise_post.serialize(float(harness_worst["vni_int_vrms"])), harness_worst["point_id"]),
                         (noise_post.serialize(float(worst)), "mos_fs_125C_1.08V"))
        self.assertTrue(row["load"].startswith("CL = 2 pF"), row["load"])
        self.assertIn("verified", row["load"])

    def noise_compare(self):
        import paths

        return paths._bench_module("noise_compare", "sim/input-noise/klt/compare.py")

    def test_info_diagnostics_are_admitted_narration_and_warnings_are_not(self):
        envelope = json.loads(self.batch_path("envelope").read_text(encoding="utf-8"))
        self.assertTrue(all(d["severity"] == "info" for c in envelope["corners"] for d in c["diagnostics"]))
        self.assertGreater(sum(1 for c in envelope["corners"] if c["diagnostics"]), 0)
        self.assertEqual(self.errors(self.fx.build()), [])
        with self.restore_batch("envelope"):
            self.edit_batch_json("envelope", lambda d: self.corner(d)["diagnostics"].append(
                {"severity": "warning", "code": "inconclusive", "message": "graded inconclusive"}))
            self.assert_error(f"point {self.POINT} is not a decided corner", "1 diagnostic(s)")

    def test_sidecar_observing_another_simulator_than_the_envelope_is_an_error(self):
        """Issue #726, the noise_raw.batch path: a pinned sidecar that observed
        ngspice-46 while the pinned noise envelope ran ngspice-47 is an error,
        never `verified`."""
        self.assert_schema1_sidecar_is_held_to_the_envelope(self.RECORD, "the pinned noise envelope", "ngspice-47")

    # --- negative controls -------------------------------------------------------

    def test_altered_total_is_rejected_naming_the_point_and_log(self):
        self.fx.set_cell(self.RECORD, self.POINT, "vni_int_vrms", "7.5E-05")  # repinned csv
        errors = self.definition_error()
        message = next(e for e in errors if "[integrated-log]" in e)
        self.assertIn(self.entry("log")["path"], message)
        self.assertFalse(any("[spectrum]" in e for e in errors), errors)

    def test_interior_spectral_point_change_is_detected_by_the_derived_cells(self):
        def bump(lines):
            parts = lines[30].split()
            parts[1] = "%.16e" % (float(parts[1]) * 1.01)
            return lines[:30] + [" ".join(parts)] + lines[31:]

        self.edit_raw("spectrum", bump)  # repinned: a deliberate re-selection
        errors = self.definition_error()
        spectrum = [e for e in errors if "[spectrum]" in e]
        self.assertTrue(spectrum, errors)
        self.assertTrue(all(self.entry("spectrum")["path"] in e for e in spectrum), spectrum)
        fields = {e.split("[spectrum] ")[1].split(" ")[0] for e in spectrum}
        self.assertTrue(fields, errors)
        self.assertLessEqual(fields, {"vni_int_crosscheck_ratio", "flicker_coeff_v2", "thermal_floor_v_rthz",
                                      "flicker_corner_hz", "flicker_frac_of_msq"}, fields)
        self.assertFalse(any("[integrated-log]" in e for e in errors), errors)

    def test_removed_frequency_is_detected_by_the_grid_check(self):
        self.edit_raw("spectrum", lambda lines: lines[:-1])
        self.assert_error(f"point {self.POINT}: invalid noise spectrum", "expected 81 swept points, got 80",
                          self.entry("spectrum")["path"])

    def test_stale_dut_pin_is_rejected_naming_the_envelope(self):
        with self.restore_batch("envelope"):
            self.edit_batch_json("envelope", lambda d: d["environment"]["netlist_closure"][-1].update(sha256="0" * 64))
            self.assert_error("is not the selected netlist snapshot", NOISE_BATCH_FILES["envelope"])

        def add_stale_copy(doc):
            closure = doc["environment"]["netlist_closure"]
            closure.append(dict(closure[-1], path="copy/opamp_core.spice", sha256="0" * 64))

        with self.restore_batch("envelope"):
            self.edit_batch_json("envelope", add_stale_copy)
            self.assert_error("is not the selected netlist snapshot", "copy/opamp_core.spice")

    def test_retained_log_edited_and_repinned_is_not_the_envelope_corner(self):
        token = self.cell("vni_int_vrms")
        self.edit_raw("log", lambda lines: [l.replace(token, "9.999999999999e-05") if l.startswith("inoise_int_vrms =") else l
                                           for l in lines])
        self.assert_error(f"point {self.POINT}: the pinned log", "are not the ones",
                          "inoise_int_vrms: the log token 9.999999999999e-05", self.entry("log")["path"])

    def test_retained_spectrum_spot_edited_and_repinned_is_not_the_envelope_corner(self):
        def bump(lines):
            parts = lines[20].split()
            parts[1] = "%.16e" % (float(parts[1]) * 1.01)
            return lines[:20] + [" ".join(parts)] + lines[21:]

        self.edit_raw("spectrum", bump)
        self.assert_error(f"point {self.POINT}: the pinned log", "inoise_1khz_v_rthz: the spectrum's point 20 is",
                          self.entry("spectrum")["path"])

    def test_retained_pair_filed_under_another_point_is_refused(self):
        files = self.raw()["files"]
        other = "mos_fs_125C_1.08V"
        files[self.POINT]["log"], files[other]["log"] = files[other]["log"], files[self.POINT]["log"]
        self.fx.save_selection()
        self.assert_error("belongs to another point")

    def test_tampered_file_without_repin_fails_its_pin(self):
        log = self.fx.root / self.entry("log")["path"]
        log.write_text(log.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        self.assert_error(f"point {self.POINT}: {self.entry('log')['path']} does not match its selection pin")
        envelope = self.batch_path("envelope")
        envelope.write_text(envelope.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        self.assert_error(f"{NOISE_BATCH_FILES['envelope']} does not match its selection pin")

    def test_request_must_keep_the_band_the_measurements_and_the_bound(self):
        def measurement(doc, name):
            return next(m for m in doc["measurements"] if m["name"] == name)

        cases = (
            (lambda d: d["analysis"].update(args="v(out) Vinp dec 20 100 10meg"),
             "noise request: analysis is not `noise v(out) Vinp dec 20 100 1meg`"),
            (lambda d: measurement(d, "inoise_1khz_v_rthz").update(expr="noise1.inoise_spectrum[19]"),
             "noise request: measurement inoise_1khz_v_rthz is 'noise1.inoise_spectrum[19]'"),
            (lambda d: measurement(d, "inoise_int_vrms").update(limits={"max": 0.000109}),
             "noise request: measurement inoise_int_vrms limits are"),
            (lambda d: measurement(d, "band_points").update(limits={"min": 80, "max": 82}),
             "noise request: measurement band_points limits are"),
            (lambda d: d["measurements"].append({"name": "extra", "expr": "1"}),
             "noise request: unexpected or duplicate measurement"),
            (lambda d: d["corners"]["temperature_c"].pop(),
             "noise request: temperature_c axis does not cover"),
            (lambda d: d["corners"]["supply_v"].update(vinp=[0.5, 0.6, 0.7]),
             "noise request: supply_v axis must pair"),
        )
        for mutate, fragment in cases:
            with self.subTest(fragment=fragment), self.restore_batch("request"):
                self.edit_batch_json("request", mutate)
                self.assert_error("noise klt evidence: noise request:", fragment)

    def test_missing_duplicate_and_undecided_corners_are_refused(self):
        with self.restore_batch("envelope"):
            self.edit_batch_json("envelope", lambda d: d["corners"].remove(self.corner(d)))
            self.assert_error(f"no corner for point {self.POINT}")
        with self.restore_batch("envelope"):
            self.edit_batch_json("envelope", lambda d: d["corners"].append(self.corner(d)))
            self.assert_error(f"duplicate corner {self.POINT}")
        with self.restore_batch("envelope"):
            self.edit_batch_json("envelope", lambda d: self.corner(d).update(status="inconclusive"))
            self.assert_error(f"point {self.POINT} is not a decided corner", "status 'inconclusive'")

    def test_band_integrity_measurement_away_from_its_value_is_refused(self):
        self.edit_batch_json("envelope", lambda d: self.meas(d, "band_f_first_hz").update(value=50.0))
        self.assert_error(f"point {self.POINT}: band_f_first_hz = 50.0")

    def test_contradictory_simulator_version_is_refused(self):
        def mutate(doc):
            remote = doc["environment"]["remote"]
            remote.setdefault("worker_environment", {}).setdefault("simulator", {})["version_banner"] = "ngspice-45 : x"

        with self.restore_batch("envelope"):
            self.edit_batch_json("envelope", mutate)
            self.assert_error("contradictory simulator version")

    def test_envelope_below_the_floor_is_rejected_by_the_shared_policy(self):
        def as_45(doc):
            environment = doc["environment"]
            environment["engine_version"] = "45"
            for block in (environment.get("engine_build") or {},
                          ((environment.get("remote") or {}).get("worker_environment") or {}).get("simulator") or {}):
                if block.get("version_banner"):
                    block["version_banner"] = re.sub(r"ngspice-\d+", "ngspice-45", block["version_banner"])

        with self.restore_batch("envelope"):
            self.edit_batch_json("envelope", as_45)
            self.assert_error("ran on ngspice-45", "floor ngspice-46")

    def test_summary_prose_conflicting_with_the_envelope_is_refused(self):
        md = self.fx.root / self.fx.selection["records"][self.RECORD]["md"]
        md.write_text(md.read_text(encoding="utf-8") + "\nSimulator: ngspice-46\n", encoding="utf-8")
        self.fx.selection["records"][self.RECORD]["md_sha256"] = generate.sha256_file(md)
        self.fx.save_selection()
        self.assert_error("names ngspice-46", "ran ngspice-47")

    def test_batch_pin_needs_exactly_its_artifacts_and_its_operating_point_source(self):
        original = json.loads(json.dumps(self.raw()["batch"]))
        for mutate, fragment in (
            (lambda b: b["files"].pop("request"), "`noise_raw.batch`.files must have exactly"),
            (lambda b: b.update(extra="x"), "`noise_raw.batch` must be an object with exactly `files` and `op_join`"),
            (lambda b: b["files"]["envelope"].pop("sha256"), "needs string `path` and `sha256`"),
            (lambda b: b.pop("op_join"), "`noise_raw.batch` must be an object with exactly `files` and `op_join`"),
            (lambda b: b.update(op_join=self.RECORD), "`noise_raw.batch`.op_join must name another selected record"),
            (lambda b: b.update(op_join="unselected-record"), "`noise_raw.batch`.op_join must name another selected record"),
        ):
            with self.subTest(fragment=fragment):
                batch = json.loads(json.dumps(original))
                mutate(batch)
                self.raw()["batch"] = batch
                self.fx.save_selection()
                with self.assertRaisesRegex(generate.SelectionError, re.escape(fragment)):
                    self.fx.build()
        self.raw()["batch"] = original
        self.fx.save_selection()
        self.assertEqual(self.errors(self.fx.build()), [])

    # --- the operating-point source (issue #497) -------------------------------

    def op_source_rows(self) -> dict:
        path = self.fx.root / self.fx.selection["records"][NOISE_OP_SOURCE]["csv"]
        return {r["point_id"]: r for r in common.read_csv_rows(path)[1]}

    def edit_op_source(self, point_id: str, column: str, value: str, repin: bool = True) -> None:
        self.fx.set_cell(NOISE_OP_SOURCE, point_id, column, value, repin=repin)

    def test_operating_point_gate_is_reproduced_from_the_source_and_stated_with_its_guards(self):
        content = self.fx.build()
        self.assertEqual(self.errors(content), [])
        op = content["sources"][self.RECORD]["noise_raw"]["batch"]["op_join"]
        self.assertEqual((op["record"], op["status"]), (NOISE_OP_SOURCE, "verified"))
        self.assertEqual(op["csv"], self.fx.selection["records"][NOISE_OP_SOURCE]["csv"])
        self.assertIn("reproduced", op["guards"]["op_pass"])
        self.assertIn("sim/tools/op_sanity.py", op["guards"]["op_pass"])
        self.assertIn("not reproduced", op["guards"]["clgain"])
        self.assertIn("closed-loop-gain guard", op["guards"]["clgain"])
        md = generate.render_markdown(generate.make_report(content, None, self.fx.root))
        self.assertIn(f"operating point from `{NOISE_OP_SOURCE}` (verified)", md)
        self.assertIn(f"operating-point source `{NOISE_OP_SOURCE}`", md)
        self.assertIn("Closed-loop-gain guard not reproduced", md)
        self.assertIn("Operating-point source", content["noise_klt_audit_rule"])

    def test_every_source_point_passes_the_harness_gate(self):
        """The committed control: the slew record's node voltages pass the
        harness's op_sanity rule at all 45 points, exactly as the harness
        noise record's own op_pass column says they do."""
        rows = self.op_source_rows()
        harness = self.harness_rows()
        for pid, row in rows.items():
            gate = defchecks._noise_op_problem(row, {"source": NOISE_OP_SOURCE, "csv": "x", **{
                c: float(row[c]) for c in common.NOISE_OP_CELLS}})
            self.assertIsNone(gate, (pid, gate))
            self.assertEqual(harness[pid]["op_pass"], "1", pid)

    def test_operating_point_source_of_another_dut_is_refused(self):
        rec = self.fx.selection["records"][NOISE_OP_SOURCE]
        snap = self.fx.root / rec["netlist_snapshot"]
        moved = snap.read_text(encoding="utf-8") + "\nRdummy vdd vss 1e9\n"
        snap.write_text(moved, encoding="utf-8")
        rec["historical"] = {"netlist_normalized_sha256": generate.normalized_netlist_hash(snap),
                             "superseded_by": DR_0015}
        self.fx.save_selection()
        errors = self.assert_error(
            f"operating-point source {NOISE_OP_SOURCE!r} simulated a different DUT", "never joined silently",
        )
        self.assertTrue(any(f"noise_raw.batch.op_join names record {NOISE_OP_SOURCE!r}" in e for e in errors), errors)

    def test_operating_point_source_row_missing_for_a_point_is_an_error_naming_it(self):
        path = self.fx.root / self.fx.selection["records"][NOISE_OP_SOURCE]["csv"]
        lines = path.read_text(encoding="utf-8").splitlines()
        path.write_text("\n".join(l for l in lines if not l.startswith(self.POINT + ",")) + "\n", encoding="utf-8")
        self.fx.selection["records"][NOISE_OP_SOURCE]["csv_sha256"] = generate.sha256_file(path)
        self.fx.save_selection()
        self.assert_error(f"record {self.RECORD}: point {self.POINT}: operating-point source {NOISE_OP_SOURCE!r}",
                          "has no row for this point")

    def test_operating_point_source_failing_the_gate_is_an_error_naming_the_point(self):
        for column, value, fragment in (
            ("vout_dc_v", "1.1", "|Vout - VDD/2| is 0.4167 VDD, beyond 0.15"),
            ("vtail_dc_v", "0.01", "vtail_dc_v within 0.02 VDD of a rail"),
        ):
            with self.subTest(column=column, value=value), self.fx.restore_csv(NOISE_OP_SOURCE):
                self.edit_op_source(self.POINT, column, value)
                errors = self.definition_error()
                self.assertTrue(any("[operating-point]" in e and f"operating-point source {NOISE_OP_SOURCE}" in e
                                    and fragment in e for e in errors), errors)
                self.assertFalse(any("[integrated-log]" in e or "[spectrum]" in e for e in errors), errors)

    def test_operating_point_source_non_finite_cell_is_an_error_naming_the_point_and_column(self):
        for value in ("", "nan"):
            with self.subTest(value=value), self.fx.restore_csv(NOISE_OP_SOURCE):
                self.edit_op_source(self.POINT, "vd2_dc_v", value)
                self.assert_error(f"record {self.RECORD}: point {self.POINT}: operating-point source {NOISE_OP_SOURCE!r}",
                                  f"vd2_dc_v: {'empty cell' if not value else 'non-finite value'}")

    def test_operating_point_source_without_a_snapshot_is_refused(self):
        rec = self.fx.selection["records"][NOISE_OP_SOURCE]
        snap = self.fx.root / rec["netlist_snapshot"]
        snap.unlink()
        self.assert_error(f"operating-point source {NOISE_OP_SOURCE!r}: netlist snapshot", "is missing")

    def test_operating_point_source_edit_without_repin_is_refused(self):
        path = self.fx.root / self.fx.selection["records"][NOISE_OP_SOURCE]["csv"]
        path.write_text(path.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        self.assert_error(f"operating-point source {NOISE_OP_SOURCE!r}:", "does not match its selection pin")

    def test_unselected_report_keeps_the_harness_evidence_and_no_batch_rule(self):
        content = InPlaceEvidence().build()
        noise = content["sources"]["input-noise"]["noise_raw"]
        self.assertEqual((noise["status"], noise["points"], "batch" in noise), ("verified", 45, False))
        self.assertNotIn("noise_klt_audit_rule", content)
        self.assertEqual(content["errors"], [])

    @no_fixture
    def test_shared_definitions_match_the_request_and_the_bench_comparator(self):
        request = json.loads((REPO / NOISE_BATCH_FILES["request"]).read_text(encoding="utf-8"), parse_float=Decimal)
        defs = {m["name"]: m for m in request["measurements"]}
        self.assertEqual(set(defs), set(common.NOISE_KLT_EXPR))
        self.assertEqual({n: defs[n]["expr"] for n in common.NOISE_KLT_EXPR}, common.NOISE_KLT_EXPR)
        for name, limits in common.NOISE_KLT_LIMITS.items():
            self.assertEqual(defs[name]["limits"], limits, name)
        compare = self.noise_compare()
        self.assertEqual(common.NOISE_KLT_BAND, compare.BAND_EXPECTED)
        self.assertEqual(common.NOISE_KLT_BAND_REL, compare.BAND_REL_TOL)


class KltRawAudit(KltEnvelopeAuditControlMixin, RawAuditCase):
    """Issue #101: the corrected open-loop record carries no `op_pass` /
    `gm_status` columns, so its four graded rows are audited against the
    hash-pinned `klt sim` envelopes (definition check open_loop_klt_audit).
    Missing legacy columns are never permission to weaken validation."""

    RECORD = "open-loop-ac"
    POINT = "mos_tt_27C_1.20V"
    KEEP_AUDIT = "keep_klt_audit"
    RAW_KEY = "klt_raw"
    DEFINITION_CHECK = "open_loop_klt_audit"
    ALL_ARTIFACT_KINDS = common.KLT_RAW_KINDS
    REQUIRED_ARTIFACT_KINDS = common.KLT_RAW_REQUIRED_KINDS
    ENVELOPE_KINDS = ("ac", "op")
    BENCH_BODY_KINDS = ("bench_body",)
    MISSING_ARTIFACT_LABEL = "raw klt artifact"
    EXPECTED_NGSPICE_VERSION = 46
    NON_AUDIT_CHECKS = ()

    # --- committed evidence -------------------------------------------------

    @in_place
    def test_committed_evidence_verifies_all_45_points(self):
        content = self.fx.build()
        self.assertEqual(self.errors(content), [])
        src = content["sources"][self.RECORD]
        self.assertEqual((src["klt_raw"]["status"], src["klt_raw"]["points"]), ("verified", 45))
        self.assertEqual(src["klt_raw"]["jobs"], {"ac": "klt-sim-2e841aaa76e0", "op": "klt-sim-15dd509f5239"})
        self.assertEqual((src["valid_points"], src["ngspice"]), (45, "ngspice-46"))
        self.assertEqual(src["pdk_provenance"]["status"], "legacy-unverified")

    @in_place
    def test_corrected_rows_are_graded_from_the_new_record(self):
        rows = rows_by_id(self.fx.build())
        self.assertEqual(rows["dc_gain"]["source"]["record"], self.RECORD)
        for rid, point, value in (
            ("dc_gain", "mos_fs_125C_1.08V", "38.2293"),
            ("gbw", "mos_ss_-40C_1.08V", "8.06239"),
            ("phase_margin", "mos_ff_125C_1.32V", "61.9872"),
            ("quiescent_current", "mos_ss_-40C_1.32V", "119.655"),
        ):
            row = rows[rid]
            self.assertEqual((row["verdict"], row["measured_worst"]["point"], row["measured_worst"]["value"]),
                             ("PASS", point, value), rid)

    @in_place
    def test_report_exposes_audit_rule_and_status(self):
        content = self.fx.build()
        self.assertIn("Open-loop `klt sim` raw-evidence audit", content["klt_audit_rule"])
        self.assertTrue(any("internal-node" in c for c in content["caveats"]))
        md = generate.render_markdown(generate.make_report(content, "20260101-000000-abcd", self.fx.root))
        self.assertIn("pinned klt-sim corners", md)

    def test_summary_cells_follow_the_envelopes(self):
        for column, value in (("av0_db", "41.0"), ("gbw_hz", "1.0e7"), ("pm_deg", "70.0"), ("iq_a", "0.0001")):
            with self.subTest(column=column), self.fx.restore_csv(self.RECORD):
                self.fx.set_cell(self.RECORD, self.POINT, column, value)
                self.assert_error(f"point {self.POINT} fails definition check open_loop_klt_audit", column)

    # --- selection shape ----------------------------------------------------

    @in_place
    def test_continuity_record_must_be_another_selected_record(self):
        for name in ("nope", self.RECORD):
            with self.subTest(name=name):
                self.raw()["dc_continuity"] = name
                self.fx.save_selection()
                with self.assertRaises(generate.SelectionError):
                    self.fx.build()

    # --- tampering ----------------------------------------------------------

    def test_coherent_envelope_edit_still_fails_against_the_summary(self):
        self.edit_json("ac", lambda d: self.set_value(d, "av0_db", 41.0))
        errors = self.assert_error(f"point {self.POINT} fails definition check open_loop_klt_audit")
        self.assertTrue(any("av0_db" in e for e in errors), errors)

    def test_measurement_document_must_agree_with_the_envelopes(self):
        def tweak(doc):
            for c in doc["corners"]:
                if c["corner_id"] == "mos_tt/1.20V/27C":
                    for m in c["measurements"]:
                        if m["name"] == "pm_deg":
                            m["value"] += 0.5
        self.edit_json("measurement", tweak)
        self.assert_error("the measurement document gives")

    def test_failed_envelope_is_not_evidence(self):
        self.edit_json("op", lambda d: d.update(status="fail", failed=1, passed=44))
        self.assert_error("op envelope", "klt raw evidence")

    def test_corner_diagnostics_are_rejected(self):
        self.edit_json("ac", lambda d: self.corner(d).update(diagnostics=[{"code": "nonconvergence"}]))
        self.assert_error("is not a decided corner")

    def test_non_finite_raw_value_is_rejected(self):
        self.edit_json("ac", lambda d: self.set_value(d, "gbw_hz", None))
        self.assert_error("missing or non-finite raw value")

    def test_engine_disagreement_is_rejected(self):
        self.edit_json("op", lambda d: d["environment"].update(engine_version="45"))
        self.assert_error("disagree on the engine")

    def test_ngspice_must_satisfy_the_pdk_policy(self):
        def set_ver(ver):
            def mut(d):
                d["environment"]["engine_version"] = str(ver)
                d["environment"]["remote"]["worker_environment"]["simulator"]["version_banner"] = f"ngspice-{ver}"
            return mut

        with self.restore_artifacts("ac", "op"):
            self.edit_json("ac", set_ver(45))
            self.edit_json("op", set_ver(45))
            self.assert_error("ngspice-45", "floor ngspice-46")

        for ok in (46, 47):
            with self.subTest(ok=ok), self.restore_artifacts("ac", "op"):
                self.edit_json("ac", set_ver(ok))
                self.edit_json("op", set_ver(ok))
                content = self.fx.build()
                self.assertEqual(self.errors(content), [])
                self.assertEqual(content["sources"][self.RECORD]["ngspice"], f"ngspice-{ok}")
                md = generate.render_markdown(generate.make_report(content, None, self.fx.root))
                self.assertIn(f"| {self.RECORD} |", md)
                self.assertIn(f"| ngspice-{ok} |", md)

        # Fallback when ngspice_min_major is absent: exact match against ngspice_actually_used.
        pdk_path = self.fx.root / self.fx.selection["pdk_pin"]
        pdk = json.loads(pdk_path.read_text(encoding="utf-8"))
        del pdk["osdi_toolchain"]["ngspice_min_major"]
        pdk_path.write_text(json.dumps(pdk), encoding="utf-8")
        # The committed cmrr-psrr batch record ran ngspice-47 (issue #514), which the
        # exact-pin fallback rightly refuses; this control is about the open-loop record.
        self.assertEqual([e for e in self.errors(self.fx.build()) if not e.startswith("record cmrr-psrr:")], [])
        self.edit_json("ac", set_ver(47))
        self.edit_json("op", set_ver(47))
        self.assert_error("ngspice-47", "expected 'ngspice-46'")

    def test_wrong_model_deck_is_rejected(self):
        self.edit_json("ac", lambda d: d["environment"].update(models_lib_sha256="0" * 64))
        self.assert_error("model deck")

    # --- the bench itself ---------------------------------------------------

    def test_inn_must_be_ac_grounded(self):
        self.edit_text("bench_body", lambda t: t.replace("Cinn_acgnd inn vss 1", "* removed"))
        errors = self.assert_error("element Cinn_acgnd")
        self.assertTrue(any("simulated bench body is not the pinned" in e for e in errors), errors)

    def test_second_load_is_rejected(self):
        self.edit_text("bench_body", lambda t: t + "Cload out vss 2e-12\n")
        self.assert_error("2 Cload elements")

    def test_reference_current_is_checked(self):
        self.edit_text("bench_body", lambda t: t.replace("Iibias vdd ibias dc 10u", "Iibias vdd ibias dc 20u"))
        self.assert_error("element Iibias")

    def test_ac_request_must_read_av0_at_one_hertz(self):
        self.edit_json("ac_request", lambda d: d["analysis"].update(args="dec 20 10 1g"))
        self.assert_error("Av0 is read at 1 Hz")

    def test_op_measurement_definition_is_checked(self):
        def tweak(d):
            for m in d["measurements"]:
                if m["name"] == "ivdd_total_a":
                    m["expr"] = "-i(vdd) - 1e-5"
        self.edit_json("op_request", tweak)
        self.assert_error("op request: measurement ivdd_total_a")

    # --- operating-point validity (replaces op_pass) ------------------------

    def test_railed_output_is_rejected(self):
        def rail(d):
            self.set_value(d, "vout_dc_v", 0.01)
            self.set_value(d, "op_vout_rail_frac", 0.01 / 1.2)
            self.set_value(d, "op_vout_offset_frac", abs(0.01 - 0.6) / 1.2)
        self.edit_json("op", rail)
        errors = self.assert_error(f"point {self.POINT} fails definition check open_loop_klt_audit")
        self.assertTrue(any("operating point" in e for e in errors), errors)

    def test_misreported_fraction_is_rejected(self):
        self.edit_json("op", lambda d: self.set_value(d, "op_vcm_frac", 0.55))
        self.assert_error("op_vcm_frac")

    # --- the stated stand-in for the internal-node check --------------------

    def test_continuity_record_op_failure_is_carried(self):
        self.fx.set_cell("open-loop-ac-floating-inn", self.POINT, "op_pass", "0")
        self.assert_error("dc_continuity record open-loop-ac-floating-inn", "op_pass")

    def test_missing_continuity_csv_keeps_its_wording(self):
        rec = self.fx.selection["records"]["open-loop-ac-floating-inn"]
        (self.fx.root / rec["csv"]).unlink()
        errors = self.assert_error("dc_continuity record open-loop-ac-floating-inn: CSV is missing")
        self.assertFalse(any("CSV " + rec["csv"] in e for e in errors), errors)

    def test_continuity_requires_dc_agreement(self):
        self.fx.set_cell("open-loop-ac-floating-inn", self.POINT, "vout_dc_v", "0.5")
        self.assert_error("differs from the dc_continuity record")


class CmrrPsrrKltAudit(KltFlatPinControlMixin, RawAuditCase):
    """Issue #514: the cmrr-psrr record audited against the hash-pinned batch
    CMRR and PSRR direct-deck `klt sim` envelopes (definition check
    cmrr_psrr_klt_audit), with the harness record as the Acm0 regression
    control."""

    KEEP_AUDIT = "keep_cmrr_psrr_audit"
    RECORD = "cmrr-psrr"
    POINT = "mos_tt_27C_1.20V"
    RAW_KEY = "cmrr_psrr_klt"
    DEFINITION_CHECK = "cmrr_psrr_klt_audit"
    ALL_ARTIFACT_KINDS = REQUIRED_ARTIFACT_KINDS = common.CMRR_PSRR_KLT_KINDS
    ENVELOPE_KINDS = ("cmrr_envelope", "psrr_envelope")
    MISSING_ARTIFACT_LABEL = "batch cmrr-psrr artifact"
    NON_AUDIT_CHECKS = ()

    @in_place
    def test_committed_selection_binds_the_batch_envelopes(self):
        content = self.fx.build()
        self.assertEqual(self.errors(content), [])
        src = content["sources"][self.RECORD]
        self.assertEqual((src["cmrr_psrr_klt"]["status"], src["cmrr_psrr_klt"]["points"]), ("verified", 45))
        self.assertEqual(src["cmrr_psrr_klt"]["control"], "cmrr-psrr-harness")
        self.assertEqual(len(src["cmrr_psrr_klt"]["jobs"]["cmrr"]), 5)
        md = generate.render_markdown(generate.make_report(content, None, self.fx.root))
        for deck in ("cmrr", "psrr"):
            init = src[self.RAW_KEY]["ngspice_init"][deck]
            self.assertEqual(init["requested_lines"], ["set measureprec=12", "set numdgt=12"])
            self.assertEqual(init["jobs_with_matching_digest"], [])
            self.assertEqual(init["simulator_application"], "unverified")
            envelope = json.loads((REPO / self.raw()["files"][f"{deck}_envelope"]["path"]).read_bytes())
            self.assertEqual(init["diagnostics"], envelope["diagnostics"])
            self.assertIn(f"{deck.upper()} requested `set measureprec=12`, `set numdgt=12`. "
                          "0 of 5 batch jobs reported a matching initialization digest", md)
        self.assertIn("batch_ngspice_init_unverified", md)
        self.assertEqual((src["valid_points"], src["ngspice"]), (45, "ngspice-47"))
        self.assertIn("CMRR/PSRR batch-envelope audit", content["cmrr_psrr_klt_audit_rule"])
        rows = rows_by_id(content)
        self.assertEqual(rows["psrr"]["verdict"], "PASS")
        self.assertNotIn("context", rows["psrr"])
        self.assertEqual(rows["cmrr_systematic"]["verdict"], "PASS")
        self.assertTrue(rows["psrr"]["load"].startswith("CL = 2 pF"), rows["psrr"]["load"])

    @in_place
    def test_cmrr_db_is_the_av0_minus_acm0_difference_in_db(self):
        doc = json.loads((REPO / self.raw()["files"]["cmrr_envelope"]["path"]).read_text(encoding="utf-8"))
        want = self.meas(doc, "av0_db")["value"] - self.meas(doc, "acm0_db")["value"]
        self.assertAlmostEqual(float(self.cell("cmrr_db")), want, places=6)
        self.assertAlmostEqual(float(self.cell("av0_db")) - float(self.cell("acm0_db")), want, places=6)

    def test_writer_and_grader_preserve_violations_that_round_onto_the_floor(self):
        pid = "mos_fs_125C_1.08V"
        cmrr = 30.74999999
        psrr = 1.869999999
        pins = self.raw()["files"]
        envelopes = [self.fx.root / pins[f"{deck}_envelope"]["path"] for deck in ("cmrr", "psrr")]
        acm = self.meas(json.loads(envelopes[0].read_bytes()), "acm0_db", pid)["value"]
        av0 = acm + cmrr  # keep the independently checked Acm0 control

        def change_cmrr(doc):
            self.meas(doc, "av0_db", pid)["value"] = av0
            self.meas(doc, "cmrr_db", pid)["value"] = cmrr

        def change_psrr(doc):
            self.meas(doc, "av0_db", pid)["value"] = av0
            self.meas(doc, "avs0_db", pid)["value"] = av0 - psrr
            self.meas(doc, "psrr_db", pid).update(value=psrr, status="fail", margin=psrr - 1.87)
            self.corner(doc, pid)["status"] = "fail"
            doc.update(status="fail", passed=44, failed=1)

        self.edit_json("cmrr_envelope", change_cmrr)
        self.edit_json("psrr_envelope", change_psrr)
        record = self.fx.selection["records"][self.RECORD]
        csv_path, md_path = (self.fx.root / record[kind] for kind in ("csv", "md"))
        csv_path.unlink()
        md_path.unlink()
        subprocess.run([sys.executable, REPO / "sim/cmrr-psrr/klt/summarize_batch.py",
                        *envelopes, csv_path, md_path], check=True, timeout=20)
        record.update(csv_sha256=generate.sha256_file(csv_path), md_sha256=generate.sha256_file(md_path))
        self.fx.save_selection()

        content = self.fx.build()
        self.assertEqual(self.errors(content), [])
        for deck, row_id, floor, raw in (("psrr", "psrr", "1.87", psrr), ("cmrr", "cmrr_systematic", "30.75", cmrr)):
            with self.subTest(row=row_id):
                row = rows_by_id(content)[row_id]
                self.assertEqual(row["source"]["envelope"], pins[f"{deck}_envelope"])
                self.assertEqual(row["verdict"], "FAIL")
                self.assertEqual(row["violating_points"], [pid])
                worst = row["measured_worst"]
                self.assertEqual(worst["point"], pid)
                self.assertEqual(Decimal(worst["value"]), Decimal(str(raw)))
                self.assertEqual(Decimal(worst["raw_margin"]), Decimal(str(raw)) - Decimal(floor))
                self.assertEqual(Decimal(worst["rounded_to_bound_decimals"]), Decimal(floor))

    def test_report_preserves_envelope_digits_beyond_binary_float_precision(self):
        pin = self.raw()["files"]["psrr_envelope"]
        path = self.fx.root / pin["path"]
        text = path.read_text()
        pid = "mos_fs_125C_1.08V"
        original = str(self.meas(json.loads(text), "psrr_db", pid)["value"])
        precise = original + "0000000001"
        self.assertEqual(float(original), float(precise))
        # Write the JSON number itself so Python's float encoder cannot round the fixture.
        path.write_text(text.replace('"value": ' + original, '"value": ' + precise))
        pin["sha256"] = generate.sha256_file(path)
        self.fx.save_selection()
        row = rows_by_id(self.fx.build())["psrr"]
        self.assertEqual(row["errors"], [])
        worst = row["measured_worst"]
        self.assertEqual(worst["value"], precise)
        self.assertEqual(Decimal(worst["raw_margin"]), Decimal(precise) - Decimal("1.87"))

    @in_place
    def test_harness_record_stays_selected_as_the_control(self):
        self.assertIn("cmrr-psrr-harness", self.fx.selection["records"])
        self.assertEqual(self.raw()["control"], "cmrr-psrr-harness")

    def test_edited_summary_cell_is_an_error(self):
        edited = Decimal(self.cell("psrr_db")) + Decimal("0.0000001")
        self.fx.set_cell(self.RECORD, self.POINT, "psrr_db", str(edited))
        self.definition_error()

    def test_csv_common_mode_voltage_must_match_the_envelope(self):
        self.fx.set_cell(self.RECORD, self.POINT, "vcm_v", "0.12")
        self.assert_error(self.POINT, "vcm_v", "supply_v.vinp")

    def test_cmrr_summary_not_av0_minus_acm0_is_an_error(self):
        self.fx.set_cell(self.RECORD, self.POINT, "cmrr_db", str(float(self.cell("cmrr_db")) + 1))
        self.definition_error()

    def test_stale_dut_hash_in_one_deck_only_is_not_the_same_run_conditions(self):
        # the PSRR envelope keeps the right DUT; only the CMRR one is stale
        def stale(doc):
            for c in doc["environment"]["netlist_closure"]:
                if c["path"].endswith("opamp_core.spice"):
                    c["sha256"] = "1" * 64

        self.edit_json("cmrr_envelope", stale)
        errors = self.assert_error("not the selected netlist snapshot")
        self.assertTrue(any("not the same run conditions" in e for e in errors), errors)

    def test_envelope_not_matching_its_request_is_an_error(self):
        # the request's measurement definition no longer says what the envelope reports
        def swap(doc):
            for m in doc["measurements"]:
                if m["name"] == "acm0_db":
                    m["spice"] = ".meas ac acm0_db find vdb(outa) at=0.01"

        self.edit_json("cmrr_request", swap)
        self.assert_error("cmrr request: measurement acm0_db is")

    def test_relaxed_request_limit_is_an_error(self):
        def relax(doc):
            for m in doc["measurements"]:
                if m["name"] == "psrr_db":
                    m["limits"] = {"min": 0.0}

        self.edit_json("psrr_request", relax)
        self.assert_error("limits are", "a validity bound is never relaxed")

    def test_model_input_hashes_must_match_across_decks(self):
        # Keep each job consistent with its own envelope. Only the cross-deck join can fail.
        for deck in ("cmrr", "psrr"):
            for name in ("sg13g2_moslv_mod.lib", "psp103.osdi"):
                with self.subTest(deck=deck, name=name), self.restore_artifacts(f"{deck}_envelope"):
                    def change_hash(doc):
                        env = doc["environment"]
                        manifests = [env["staged_model_inputs"], env["osdi_preload_runner_resolved"]]
                        for job in env["remote"]["fleet"]:
                            manifests.extend((job["runner_model_inputs"], job["worker_environment"]["model_inputs"],
                                              job["runner_osdi_preload"]))
                        for manifest in manifests:
                            for item in manifest:
                                if Path(item.get("entry") or item["name"]).name == name:
                                    item["sha256"] = "0" * 64
                                    if "source_sha256" in item:
                                        item["source_sha256"] = "1" * 64

                    self.edit_json(f"{deck}_envelope", change_hash)
                    self.assert_error("CMRR and PSRR", name)

    def test_unverified_request_cannot_add_a_compatibility_mode(self):
        for deck in ("cmrr", "psrr"):
            with self.subTest(deck=deck), self.restore_artifacts(f"{deck}_request"):
                self.edit_json(f"{deck}_request", lambda req: req["options"]["ngspice_init"].append("set ngbehavior=hsa"))
                self.assert_error(f"{deck} request: options.ngspice_init")

    def test_reported_init_must_match_the_request(self):
        for deck in ("cmrr", "psrr"):
            for location in ("envelope", "worker"):
                for field, value in (("lines", ["set ngbehavior=hsa"]), ("sha256", "sha256:" + "0" * 64)):
                    with self.subTest(deck=deck, location=location, field=field), self.restore_artifacts(f"{deck}_envelope"):
                        def change(doc):
                            metadata = doc["environment"]
                            if location == "worker":
                                metadata = metadata["remote"]["fleet"][-1]["worker_environment"]
                            metadata["ngspice_init"] = {"source": "request", field: value}

                        self.edit_json(f"{deck}_envelope", change)
                        self.assert_error(f"{deck} envelope", "ngspice_init", field)

    def test_worker_diagnostic_needs_the_digest_it_claims(self):
        self.edit_json("cmrr_envelope", lambda doc: doc["diagnostics"][0]["jobs"][0].update(request_identity="digest_reported"))
        self.assert_error("cmrr envelope", "without a matching worker digest")

    def test_worker_init_digest_identifies_contents_only(self):
        def record_identity(doc):
            for index in (0, 1):
                worker = doc["environment"]["remote"]["fleet"][index]["worker_environment"]
                lines = ["set measureprec=12", "set numdgt=12"]
                if index == 1:
                    lines.insert(0, f"set num_threads={worker['threads_per_worker']}")
                digest = generate.sha256_bytes(("\n".join(lines) + "\n").encode())
                worker["ngspice_init"] = {"source": "request", "lines": lines, "sha256": digest}
                doc["diagnostics"][0]["jobs"][index]["request_identity"] = "digest_reported"

        self.edit_json("psrr_envelope", record_identity)
        content = self.fx.build()
        self.assertEqual(self.errors(content), [])
        init = content["sources"][self.RECORD][self.RAW_KEY]["ngspice_init"]["psrr"]
        self.assertCountEqual(init["jobs_with_matching_digest"], [j["job_id"] for j in init["diagnostics"][0]["jobs"][:2]])
        md = generate.render_markdown(generate.make_report(content, None, self.fx.root))
        self.assertIn("2 of 5 batch jobs reported a matching initialization digest. Simulator application is unverified.", md)

    def test_request_must_match_the_recorded_execution(self):
        for deck in ("cmrr", "psrr"):
            body = f"tb_{deck}_direct.body.spice"
            for field, mutate in (
                ("models.lib", lambda r: r["models"].update(lib="libs.tech/ngspice/models/cornerMOShv.lib")),
                ("models.lib", lambda r: r["models"].update(lib="other/cornerMOSlv.lib")),
                ("models.pdk", lambda r: r["models"].update(pdk="other-pdk")),
                ("engine", lambda r: r.update(engine="xyce")),
                ("backend", lambda r: r.update(backend="local")),
                ("netlist_source", lambda r: r.update(netlist_source="extracted")),
                ("options.stage_model_inputs", lambda r: r["options"].update(stage_model_inputs=False)),
                ("options.osdi_preload", lambda r: r["options"]["osdi_preload"].pop()),
                ("netlist", lambda r: r.update(netlist=f"other/{body}")),
            ):
                with self.subTest(deck=deck, field=field), self.restore_artifacts(f"{deck}_request"):
                    other_dir = None
                    try:
                        if field == "netlist":
                            bench = self.fx.root / self.raw()["files"][f"{deck}_body"]["path"]
                            other = bench.parent / "other" / bench.name
                            other_dir = other.parent
                            other_dir.mkdir()
                            shutil.copyfile(bench, other)
                        self.edit_json(f"{deck}_request", mutate)
                        self.assert_error(f"{deck} request", field)
                    finally:
                        if other_dir is not None:
                            shutil.rmtree(other_dir)

    def test_direct_request_requires_the_fixed_ac_sweep_and_solver(self):
        for deck in ("cmrr", "psrr"):
            for field, mutate in (
                ("analysis_steps", lambda r: r.update(analysis_steps=[r["analysis"]])),
                ("decks", lambda r: r.update(decks=[{"netlist": r["netlist"]}])),
                ("commands", lambda r: r.update(commands=[])),
                ("analysis_overrides", lambda r: r.update(analysis_overrides=[
                    {"match": {"process": "mos_fs"}, "args": "dec 200 10m 1g"}])),
                ("ngspice_options", lambda r: r["options"].update(ngspice_options={"reltol": 0.01})),
                ("nodeset", lambda r: r["options"].update(nodeset=[{"match": {}, "values": {"outa": 0.5}}])),
                ("retry_on_convergence_error", lambda r: r["options"].update(retry_on_convergence_error=True)),
                ("engine_version", lambda r: r.update(engine_version="46")),
                ("engine_version", lambda r: r.update(engine_version="47.1")),
            ):
                with self.subTest(deck=deck, field=field), self.restore_artifacts(f"{deck}_request"):
                    self.edit_json(f"{deck}_request", mutate)
                    self.assert_error(f"{deck} request", field)

    def test_matching_engine_pin_and_empty_overrides_preserve_the_grade(self):
        def pin(request):
            request.update(engine_version="47", analysis_overrides=[])
            request["options"].update(ngspice_options={}, retry_on_convergence_error=False)

        for deck in ("cmrr", "psrr"):
            self.edit_json(f"{deck}_request", pin)
        content = self.fx.build()
        self.assertEqual(self.errors(content), [])
        self.assertEqual(content["sources"][self.RECORD]["valid_points"], 45)

    def test_envelope_must_match_the_fixed_ac_sweep_and_solver(self):
        for deck in ("cmrr", "psrr"):
            for field, mutate in (
                ("analysis_args", lambda e: self.corner(e, "mos_fs_125C_1.08V").update(
                    analysis_args="dec 200 10m 1g")),
                ("nodeset", lambda e: e["corners"][0].update(nodeset={"outa": 0.5})),
                ("ngspice_options", lambda e: e["environment"].update(ngspice_options={"reltol": 0.01})),
                ("retry_on_convergence_error", lambda e: e["environment"].update(
                    retry_on_convergence_error={"reltol": 0.01})),
            ):
                kind = f"{deck}_envelope"
                with self.subTest(deck=deck, field=field), self.restore_artifacts(kind):
                    self.edit_json(kind, mutate)
                    self.assert_error(field, self.raw()["files"][kind]["path"])

    def test_request_axes_must_cover_the_envelope_grid(self):
        for deck in ("cmrr", "psrr"):
            for axis, mutate in (
                ("temperature_c", lambda c: c.update(temperature_c=[27])),
                ("process", lambda c: c["process"].pop()),
                ("supply_v", lambda c: c["supply_v"]["vinp"].reverse()),
            ):
                with self.subTest(deck=deck, axis=axis), self.restore_artifacts(f"{deck}_request"):
                    self.edit_json(f"{deck}_request", lambda d: mutate(d["corners"]))
                    self.assert_error(f"{deck} request", axis)

    def test_request_must_select_only_nominal_pvt45(self):
        for deck in ("cmrr", "psrr"):
            for field, mutate in (
                ("exclude", lambda r: r.update(exclude=[{"process": "mos_fs"}])),
                ("options", lambda r: r["corners"].update(options={"reltol": [0.001, 0.0001]})),
                ("monte_carlo", lambda r: r.update(monte_carlo={"n": 1, "seed": 23, "vary": "mismatch"})),
                ("_explicit_points", lambda r: r.update(_explicit_points=[])),
            ):
                with self.subTest(deck=deck, field=field), self.restore_artifacts(f"{deck}_request"):
                    self.edit_json(f"{deck}_request", mutate)
                    self.assert_error(f"{deck} request", field)

    def test_sampled_envelope_cannot_bind_to_a_nominal_request(self):
        def sampled(doc):
            doc["environment"]["monte_carlo"] = {"n": 1, "seed": 23, "vary": "mismatch"}
            for index, corner in enumerate(doc["corners"]):
                corner["corner_id"] += "/mc0"
                corner["monte_carlo"] = {"sample_index": 0, "seed": index + 1}

        for deck in ("cmrr", "psrr"):
            kind = f"{deck}_envelope"
            with self.subTest(deck=deck), self.restore_artifacts(kind):
                self.edit_json(kind, sampled)
                self.assert_error(self.raw()["files"][kind]["path"], "environment.monte_carlo", "corner_id")

    def test_request_and_reported_measurement_metadata_must_agree(self):
        for deck in ("cmrr", "psrr"):
            for side, field, value in (("request", "unit", "V"), ("envelope", "unit", "V"),
                                       ("envelope", "limits", {"max": 0.5})):
                name = f"{deck}_plateau_delta_db"

                def alter(doc):
                    m = next(m for m in doc["measurements"] if m["name"] == name)
                    m[field] = value

                kind = f"{deck}_{side}"
                with self.subTest(deck=deck, side=side, field=field), self.restore_artifacts(kind):
                    self.edit_json(kind, alter)
                    self.assert_error(name, field)

    def test_corner_measurement_unit_must_agree_with_request(self):
        self.edit_json("cmrr_envelope", lambda d: self.meas(d, "acm0_db").update(unit="V"))
        self.assert_error(self.POINT, "acm0_db", "unit")

    def test_envelope_cannot_add_a_supply_to_the_requested_grid(self):
        for deck in ("cmrr", "psrr"):
            with self.subTest(deck=deck), self.restore_artifacts(f"{deck}_envelope"):
                self.edit_json(f"{deck}_envelope",
                               lambda d: self.corner(d, self.POINT)["supply_v"].update(vss=0.12))
                self.assert_error("supply_v", "vss")

    def test_fractional_corner_coordinates_cannot_alias_a_selected_point(self):
        for deck in ("cmrr", "psrr"):
            for field in ("temperature_c", "vdd"):
                def alter(doc):
                    c = self.corner(doc, self.POINT)
                    if field == "temperature_c":
                        c[field] = 27.9
                    else:
                        c["supply_v"].update(vdd=1.204, vinp=0.602)

                with self.subTest(deck=deck, field=field), self.restore_artifacts(f"{deck}_envelope"):
                    self.edit_json(f"{deck}_envelope", alter)
                    self.assert_error("outside the expected grid")

    def test_request_naming_another_bench_body_is_an_error(self):
        self.edit_json("cmrr_request", lambda d: d.__setitem__("netlist", "tb_psrr_direct.body.spice"))
        self.assert_error("is not the pinned bench body")

    def test_bench_body_not_the_simulated_one_is_an_error(self):
        self.edit_text("psrr_body", lambda t: t + "* edited after the run\n")
        self.assert_error("is not the pinned")

    def edit_simulated_body(self, deck, mutate):
        self.edit_text(f"{deck}_body", mutate)
        pin = self.raw()["files"][f"{deck}_body"]

        def repin_body(doc):
            env = doc["environment"]
            entry = next(e for e in env["netlist_closure"] if e["path"] == pin["path"])
            entry["sha256"] = env["netlist_sha256"] = pin["sha256"].removeprefix("sha256:")
            doc["provenance"]["input"]["content_hash"] = pin["sha256"]

        self.edit_json(f"{deck}_envelope", repin_body)

    def test_swapped_stimulus_in_a_pinned_bench_is_an_error(self):
        for deck, other in (("psrr", "cmrr"), ("cmrr", "psrr")):
            with self.subTest(deck=deck), self.restore_artifacts(f"{deck}_body", f"{deck}_envelope"):
                pins = self.raw()["files"]
                other_body = self.fx.root / pins[f"{other}_body"]["path"]
                self.edit_simulated_body(deck, lambda _: other_body.read_text())
                self.assert_error(f"stimulus check: {deck.upper()} body")

    def test_miswired_inverting_input_capacitor_is_an_error(self):
        for deck, copy_b in (("cmrr", "Ccmb innb inpb 1"), ("psrr", "Cinnb_acgnd innb vss 1")):
            for card in ("Cinna_acgnd inna vss 1", copy_b):
                with self.subTest(deck=deck, card=card), self.restore_artifacts(f"{deck}_body", f"{deck}_envelope"):
                    name, node, _, _ = card.split()
                    self.edit_simulated_body(deck, lambda text: text.replace(card, f"{name} {node} vdd 1"))
                    self.assert_error(f"{deck.upper()} body: {node}")

    def test_bench_tolerance_override_is_an_error(self):
        for deck in ("cmrr", "psrr"):
            for setting in ("reltol=0.01", "abstol=1e-9", "vntol=1e-3"):
                with self.subTest(deck=deck, setting=setting), self.restore_artifacts(f"{deck}_body", f"{deck}_envelope"):
                    self.edit_simulated_body(deck, lambda text: text.replace(
                        ".options tnom=27", f".options tnom=27 {setting}"))
                    self.assert_error(f"{deck.upper()} body: {setting.split('=')[0]}")

    def test_conditional_cards_in_a_pinned_bench_are_an_error(self):
        bench = REPO / "sim/cmrr-psrr/klt"
        with mock.patch.object(sys, "path", [*sys.path, str(bench)]):
            from stimulus_fixtures import disabled_bench_cards

        for deck in ("cmrr", "psrr"):
            for card, disabled, diagnostic in disabled_bench_cards(deck, f"{deck} bench body: Cloada/Cloadb"):
                with self.subTest(deck=deck, card=card), self.restore_artifacts(f"{deck}_body", f"{deck}_envelope"):
                    self.edit_simulated_body(deck, lambda text: text.replace(card, disabled))
                    self.assert_error(diagnostic)

    def test_halved_stimulus_with_consistent_gains_is_an_error(self):
        bench = REPO / "sim/cmrr-psrr/klt"
        with mock.patch.object(sys, "path", [*sys.path, str(bench)]):
            from stimulus_fixtures import halve_stimulus

        for source, decks in (("Vsrip", ("psrr",)), ("Vinp", ("cmrr", "psrr"))):
            kinds = tuple(f"{deck}_{part}" for deck in decks for part in ("body", "envelope"))
            rec = self.fx.selection["records"][self.RECORD]
            csv_path = self.fx.csv_path(self.RECORD)
            csv_orig, csv_sha = csv_path.read_bytes(), rec["csv_sha256"]
            with self.subTest(source=source), self.restore_artifacts(*kinds):
                try:
                    pins = self.raw()["files"]
                    cells = {}
                    for deck in decks:
                        envelope = self.fx.root / pins[f"{deck}_envelope"]["path"]
                        halve_stimulus(self.fx.root, envelope, source)
                        for kind in (f"{deck}_body", f"{deck}_envelope"):
                            pins[kind]["sha256"] = generate.sha256_file(self.fx.root / pins[kind]["path"])
                        for corner in json.loads(envelope.read_bytes())["corners"]:
                            pid = f"{corner['process']}_{corner['temperature_c']}C_{corner['supply_v']['vdd']:.2f}V"
                            cells.setdefault(pid, {}).update({m["name"]: m["value"] for m in corner["measurements"]})

                    # Select the replayed values so the CSV agrees with the envelopes.
                    def replay_csv(lines):
                        columns = lines[0].split(",")
                        yield lines[0]
                        for line in lines[1:]:
                            row = line.split(",")
                            for name, value in cells[row[0]].items():
                                row[columns.index(name)] = format(value, ".9g")
                            yield ",".join(row)

                    self.fx.rewrite_csv(self.RECORD, replay_csv)
                    self.assert_error(*(f"{deck.upper()} body: {source} must have unit AC magnitude" for deck in decks))
                finally:
                    csv_path.write_bytes(csv_orig)
                    rec["csv_sha256"] = csv_sha

    def test_bench_load_not_stated_by_the_record_is_an_error(self):
        for load in ("5e-12", "2p"):
            with self.subTest(load=load), self.restore_artifacts("cmrr_body"):
                self.edit_text("cmrr_body", lambda t: t.replace("Cloada outa vss 2e-12", f"Cloada outa vss {load}"))
                self.assert_error("not one CL the record's own prose states")

    def test_coverage_must_be_checked_on_each_deck(self):
        for deck in ("cmrr", "psrr"):
            for message, mutate in (
                    ("no coverage block", lambda d: d.pop("coverage")),
                    ("coverage.nothing_checked", lambda d: d["coverage"].update(nothing_checked=True)),
                    ("coverage.skipped", lambda d: d["coverage"].update(skipped=["plateau limit"]))):
                kind = f"{deck}_envelope"
                with self.subTest(deck=deck, message=message), self.restore_artifacts(kind):
                    self.edit_json(kind, mutate)
                    self.assert_error(self.raw()["files"][kind]["path"], message)

    def test_missing_measurement_is_an_error(self):
        def drop(doc):
            c = self.corner(doc, self.POINT)
            c["measurements"] = [m for m in c["measurements"] if m["name"] != "avs0_db"]

        self.edit_json("psrr_envelope", drop)
        self.assert_error("missing or non-finite measurement")

    def test_missing_plateau_guard_cell_is_an_error(self):
        def drop(doc):
            c = self.corner(doc, self.POINT)
            c["measurements"] = [m for m in c["measurements"] if m["name"] != "cmrr_plateau_delta_db"]

        self.edit_json("cmrr_envelope", drop)
        self.assert_error("missing or non-finite measurement")

    def test_plateau_guard_miss_is_an_error(self):
        self.edit_json("cmrr_envelope", lambda d: self.meas(d, "cmrr_plateau_delta_db").__setitem__("value", 0.2))
        errors = self.definition_error()
        self.assertTrue(any("not a flat DC shelf" in e for e in errors), errors)

    def test_av0_disagreeing_between_decks_is_an_error(self):
        self.edit_json("psrr_envelope", lambda d: self.meas(d, "av0_db").__setitem__("value", self.meas(d, "av0_db")["value"] + 0.5))
        errors = self.definition_error()
        self.assertTrue(any("differ by more than" in e for e in errors), errors)

    def test_acm0_off_the_harness_control_is_an_error(self):
        self.edit_json("cmrr_envelope", lambda d: self.meas(d, "acm0_db").__setitem__("value", self.meas(d, "acm0_db")["value"] + 0.5))
        errors = self.assert_error("disagrees with the harness regression control")
        self.assertTrue(any("regression control" in e for e in errors), errors)

    def test_unparseable_control_csv_keeps_the_per_point_diagnostics(self):
        rec = self.fx.selection["records"]["cmrr-psrr-harness"]
        path = self.fx.root / rec["csv"]
        path.write_bytes(b"\xff")
        rec["csv_sha256"] = generate.sha256_file(path)
        self.fx.save_selection()
        errors = self.assert_error(f"cannot parse control record {rec['csv']}")
        self.assertTrue(any("no finite acm0_db for point" in e for e in errors), errors)

    def test_control_record_edit_without_repin_is_refused(self):
        path = self.fx.root / self.fx.selection["records"]["cmrr-psrr-harness"]["csv"]
        path.write_text(path.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        self.assert_error("control record", "does not match its selection pin")

    def test_inconsistent_simulator_version_is_an_error(self):
        def ver(doc):
            doc["environment"]["engine_version"] = "46"

        self.edit_json("cmrr_envelope", ver)
        self.assert_error("not the same run conditions")

    def test_sidecar_observing_another_simulator_than_the_envelopes_is_an_error(self):
        """Issue #726, the cmrr_psrr_klt path: the summary names no version, so
        the envelopes carry the simulator; a pinned sidecar that observed
        ngspice-46 while they ran ngspice-47 is an error, never `verified`."""
        rec = self.fx.selection["records"][self.RECORD]
        md = self.fx.root / rec["md"]
        md.write_text(re.sub(r"ngspice-\d+", "batch-fleet", md.read_text(encoding="utf-8")), encoding="utf-8")
        rec["md_sha256"] = generate.sha256_file(md)
        self.fx.save_selection()
        self.assert_schema1_sidecar_is_held_to_the_envelope(self.RECORD, "the pinned cmrr-psrr envelopes", "ngspice-47")

    def test_build_and_worker_banners_must_match_the_exact_ngspice_major(self):
        for deck in ("cmrr", "psrr"):
            for source in ("engine_build", "worker"):
                with self.subTest(deck=deck, source=source), self.restore_artifacts(f"{deck}_envelope"):
                    def change_banner(doc):
                        env = doc["environment"]
                        if source == "engine_build":
                            env["engine_build"]["version_banner"] = "** ngspice-470 : build"
                        else:
                            job = env["remote"]["fleet"][1]
                            job["worker_environment"]["simulator"]["version_banner"] = "** ngspice-45 : worker"

                    self.edit_json(f"{deck}_envelope", change_banner)
                    self.assert_error(source, "ngspice-47")

    def test_envelope_not_from_a_batch_job_is_an_error(self):
        self.edit_json("cmrr_envelope", lambda d: d["environment"].pop("remote"))
        self.assert_error("no environment.remote batch job")

    @in_place
    def test_control_must_name_another_selected_record(self):
        self.raw()["control"] = self.RECORD
        self.fx.save_selection()
        with self.assertRaises(generate.SelectionError):
            self.fx.build()

    @in_place
    def test_unselected_report_carries_no_cmrr_psrr_rule(self):
        self.fx.selection["records"][self.RECORD].pop("cmrr_psrr_klt")
        self.fx.selection["records"][self.RECORD]["definition_checks"] = []
        self.fx.save_selection()
        self.assertNotIn("cmrr_psrr_klt_audit_rule", self.fx.build())


class OffsetKltAudit(KltEnvelopeAuditControlMixin, RawAuditCase):
    """Issue #504: the input-offset batch record -- the null + closed-loop
    `klt sim` envelopes joined with the selected open-loop record's Av0 --
    is selectable in place of the harness CSV, and every published cell
    follows from the pinned artifacts (definition check offset_klt_audit,
    the shared offset_post derivation)."""

    SUPPORTS_IN_PLACE = False  # Selecting the batch record rewrites the inventory.
    RECORD = "input-offset"
    POINT = "mos_tt_27C_1.20V"
    RAW_KEY = "offset_klt_raw"
    DEFINITION_CHECK = "offset_klt_audit"
    REQUIRED_ARTIFACT_KINDS = ALL_ARTIFACT_KINDS = common.OFFSET_KLT_RAW_KINDS
    ENVELOPE_KINDS = ("null", "cl")
    BENCH_BODY_KINDS = ("null_body", "cl_body")
    MISSING_ARTIFACT_LABEL = "raw offset-klt artifact"
    EXPECTED_NGSPICE_VERSION = 47
    NON_AUDIT_CHECKS = ("offset_magnitude",)
    LEGACY = False  # the committed batch record of the drawn netlist (#237)

    def setUp(self) -> None:
        super().setUp()
        if self.fx is not None:
            self.fx.select_offset_batch_record()

    def edit_join_row(self, mutate) -> None:
        """Rewrite (and repin) one row of the joined open-loop record CSV."""
        rec = self.fx.selection["records"][self.raw()["av0_join"]]
        path = self.fx.root / rec["csv"]
        lines = path.read_text(encoding="utf-8").splitlines()
        path.write_text("\n".join(mutate(lines)) + "\n", encoding="utf-8")
        rec["csv_sha256"] = generate.sha256_file(path)
        self.fx.save_selection()

    # --- committed evidence -------------------------------------------------

    def test_committed_batch_record_verifies_all_45_points(self):
        content = self.fx.build()
        self.assertEqual(self.errors(content), [])
        src = content["sources"][self.RECORD]
        self.assertEqual((src["offset_klt_raw"]["status"], src["offset_klt_raw"]["points"]), ("verified", 45))
        self.assertEqual(src["offset_klt_raw"]["av0_join"], "open-loop-ac")
        self.assertEqual(src["valid_points"], 45)
        self.assertEqual(src["ngspice"], "ngspice-47")
        rows = rows_by_id(content)
        self.assertEqual(rows["offset_systematic"]["source"]["csv"], COMMITTED_OFFSET_FILES["csv"])
        self.assertEqual(rows["offset_systematic"]["coverage"]["complete"], True)
        # On the drawn netlist the offset sits within about 3 mV of zero at
        # every corner (DR 0008): the row passes at its -40 C / 1.08 V corner.
        self.assertEqual((rows["offset_systematic"]["verdict"], rows["offset_systematic"]["measured_worst"]["point"]),
                         ("PASS", "mos_ss_-40C_1.08V"))
        self.assertEqual(rows["offset_systematic"]["measured_worst"]["value"], "2.81117681")

    def test_report_exposes_the_audit_rule_only_when_selected(self):
        content = self.fx.build()
        self.assertIn("Input-offset `klt sim` raw-evidence audit", content["offset_klt_audit_rule"])
        md = generate.render_markdown(generate.make_report(content, "20260101-000000-abcd", self.fx.root))
        self.assertIn("Input-offset `klt sim` raw-evidence audit", md)
        # Compatibility control (issue #504 AC): the archived harness-CSV
        # selection keeps reproducing without the rule or the population.
        archived = InPlaceEvidence().build()
        self.assertNotIn("offset_klt_audit_rule", archived)
        self.assertNotIn("offset_klt_raw", json.dumps(archived["sources"]["input-offset"]))

    def test_summary_cells_follow_the_envelopes(self):
        for column in ("vos_null_v", "vos_abs_v", "vout_cl_v", "vos_closed_loop_v"):
            with self.subTest(column=column), self.fx.restore_csv(self.RECORD):
                self.fx.set_cell(self.RECORD, self.POINT, column, "0.005")
                self.assert_error(f"point {self.POINT} fails definition check {self.DEFINITION_CHECK}", column)

    # --- selection shape ----------------------------------------------------

    def test_av0_join_must_be_another_selected_record(self):
        for name in ("nope", self.RECORD):
            with self.subTest(name=name):
                self.raw()["av0_join"] = name
                self.fx.save_selection()
                with self.assertRaises(generate.SelectionError):
                    self.fx.build()

    # --- tampering ----------------------------------------------------------

    def test_coherent_envelope_edit_still_fails_against_the_summary(self):
        self.edit_json("null", lambda d: self.set_value(d, "vos_null_v", 0.005))
        errors = self.assert_error(f"point {self.POINT} fails definition check {self.DEFINITION_CHECK}")
        self.assertTrue(any("vos_null_v" in e for e in errors), errors)

    def test_non_finite_raw_value_is_rejected(self):
        self.edit_json("null", lambda d: self.set_value(d, "vos_null_v", None))
        self.assert_error("missing or non-finite raw value")

    def test_engines_must_agree(self):
        self.edit_json("cl", lambda d: d["environment"].update(engine_version="46"))
        self.assert_error("disagree on the engine")

    def test_below_the_toolchain_floor_is_rejected(self):
        def lower_version(doc):
            env = doc["environment"]
            env["engine_version"] = "45"
            simulator = env["remote"]["worker_environment"]["simulator"]
            simulator["version_banner"] = simulator["version_banner"].replace("ngspice-47", "ngspice-45")
            build = env.get("engine_build") or {}
            if build.get("version_banner"):
                build["version_banner"] = build["version_banner"].replace("ngspice-47", "ngspice-45")

        for kind in self.ENVELOPE_KINDS:
            self.edit_json(kind, lower_version)
        self.assert_error("rejected by sim/pdk.json")

    def test_sidecar_observing_another_simulator_than_the_envelopes_is_an_error(self):
        """Issue #726, the offset_klt_raw path: a pinned sidecar that observed
        ngspice-46 while the null and closed-loop envelopes ran ngspice-47 is
        an error, never `verified`."""
        self.assert_schema1_sidecar_is_held_to_the_envelope(self.RECORD, "the pinned envelopes", "ngspice-47")

    def test_missing_passed_count_is_rejected_without_crashing(self):
        self.edit_json("null", lambda d: d.pop("passed"))
        self.assert_error("offset klt raw evidence", "passed=None")

    def test_bench_dut_is_verified_against_a_renamed_snapshot(self):
        record = self.fx.selection["records"][self.RECORD]
        snapshot = self.fx.root / record["netlist_snapshot"]
        renamed = snapshot.rename(snapshot.with_name("offset-snapshot.spice"))
        record["netlist_snapshot"] = renamed.relative_to(self.fx.root).as_posix()
        self.fx.save_selection()

        content = self.fx.build()
        self.assertEqual(self.errors(content), [])
        audit = content["sources"][self.RECORD][self.RAW_KEY]
        self.assertEqual((audit["status"], audit["points"]), ("verified", 45))

    def test_multiple_bench_dut_entries_are_rejected_even_with_the_same_hash(self):
        self.add_klt_dut_copy("null")
        self.assert_error("is not the selected netlist snapshot")

    def test_request_measurement_definitions_are_checked(self):
        self.edit_json("null_request", lambda d: d["measurements"][0].update(limits={"min": -0.05, "max": 0.05}))
        self.assert_error("measurement vos_null_v limits")

    def test_closed_loop_body_must_carry_the_loop_break(self):
        self.edit_text("cl_body", lambda t: t.replace("Lbreak inn out 1e18", "* removed"))
        errors = self.assert_error("element Lbreak")
        self.assertTrue(any("simulated bench body is not the pinned" in e for e in errors), errors)

    # --- the derivation's own negative controls ------------------------------

    def test_multiple_crossings_fail_op_validity(self):
        self.edit_json("null", lambda d: self.set_value(d, "vos_crossings_n", 3.0))
        errors = self.assert_error(f"point {self.POINT} fails definition check {self.DEFINITION_CHECK}")
        self.assertTrue(any("crossings (expected exactly 1)" in e for e in errors), errors)

    def test_zero_crossings_fail_op_validity(self):
        self.edit_json("null", lambda d: self.set_value(d, "vos_crossings_n", 0.0))
        errors = self.assert_error(f"point {self.POINT} fails definition check {self.DEFINITION_CHECK}")
        self.assertTrue(any("crossings (expected exactly 1)" in e for e in errors), errors)

    def test_railed_node_fails_op_validity(self):
        self.edit_json("null", lambda d: self.set_value(d, "vtail_dc_v", 1.19))
        errors = self.assert_error(f"point {self.POINT} fails definition check {self.DEFINITION_CHECK}")
        self.assertTrue(any("op_pass" in e for e in errors), errors)

    def test_method_disagreement_fails_the_cross_check(self):
        self.edit_json("cl", lambda d: self.set_value(d, "vout_cl_v", 0.58))
        errors = self.assert_error(f"point {self.POINT} fails definition check {self.DEFINITION_CHECK}")
        self.assertTrue(any("xcheck_pass" in e and "tolerance" in e for e in errors), errors)

    def test_flag_flips_that_match_the_derivation_are_coverage_not_errors(self):
        """op_pass=0 in the cell AND in the derivation is an invalid point
        (counted as missing coverage), never a silently passing one."""
        self.edit_json("null", lambda d: self.set_value(d, "vos_crossings_n", 3.0))
        self.fx.set_cell(self.RECORD, self.POINT, "op_pass", "0")
        content = self.fx.build()
        self.assertEqual(self.errors(content), [])
        rows = rows_by_id(content)
        row = rows["offset_systematic"]
        # The still-failing binding corner keeps the row's FAIL verdict; what
        # this control pins is that the invalid point is EXCLUDED (counted as
        # missing coverage), never graded and never an error.
        self.assertEqual(row["coverage"]["valid"], 44)
        self.assertIn(self.POINT, row["coverage"]["invalid"])
        self.assertNotIn(self.POINT, row["violating_points"])
        self.assertNotIn(self.POINT, [p["point_id"] for p in []])

    # --- the Av0 join --------------------------------------------------------

    def test_av0_bound_to_a_foreign_corner_is_rejected(self):
        def swap_temp(lines):
            header = lines[0].split(",")
            i_temp, i_pid = header.index("temp_c"), header.index("point_id")
            out = [lines[0]]
            for line in lines[1:]:
                cells = line.split(",")
                if cells[i_pid] == self.POINT:
                    cells[i_temp] = "125"
                out.append(",".join(cells))
            return out
        self.edit_join_row(swap_temp)
        self.assert_error(f"point {self.POINT}: its corner/temp_c/vdd_v columns spell")

    def test_av0_without_a_finite_value_is_rejected(self):
        def blank(lines):
            header = lines[0].split(",")
            i_av0, i_pid = header.index("av0_db"), header.index("point_id")
            out = [lines[0]]
            for line in lines[1:]:
                cells = line.split(",")
                if cells[i_pid] == self.POINT:
                    cells[i_av0] = "nan"
                out.append(",".join(cells))
            return out
        self.edit_join_row(blank)
        self.assert_error(f"point {self.POINT}: no finite Av0")

    def test_av0_row_missing_for_a_corner_is_rejected(self):
        def drop(lines):
            header = lines[0].split(",")
            i_pid = header.index("point_id")
            return [lines[0]] + [l for l in lines[1:] if l.split(",")[i_pid] != self.POINT]
        self.edit_join_row(drop)
        self.assert_error(f"point {self.POINT}: no row in the joined record")

    def test_av0_from_a_different_dut_is_rejected(self):
        join = self.raw()["av0_join"]
        snap = self.fx.root / self.fx.selection["records"][join]["netlist_snapshot"]
        snap.write_text(snap.read_text(encoding="utf-8") + "\nRdifferent_dut vdd vss 1\n", encoding="utf-8")
        errors = self.assert_error(f"av0_join record {join}: simulated a different DUT")
        self.assertTrue(any("never joined silently" in e for e in errors), errors)

    def join_record(self) -> dict:
        return self.fx.selection["records"][self.raw()["av0_join"]]

    def test_stale_join_pin_is_reported_before_the_join_snapshot_is_read(self):
        join = self.raw()["av0_join"]
        rec = self.join_record()
        csv_path = self.fx.root / rec["csv"]
        csv_path.write_text(csv_path.read_text(encoding="utf-8") + "\n", encoding="utf-8")  # no repin
        (self.fx.root / rec["netlist_snapshot"]).write_bytes(b"\xff")
        self.assert_error(f"av0_join record {join}: {rec['csv']} does not match its selection pin")

    def test_unparseable_join_csv_keeps_the_per_point_diagnostics(self):
        join = self.raw()["av0_join"]
        rec = self.join_record()
        path = self.fx.root / rec["csv"]
        path.write_bytes(b"\xff")
        rec["csv_sha256"] = generate.sha256_file(path)
        self.fx.save_selection()
        errors = self.assert_error(f"av0_join record {join}: cannot parse {rec['csv']}")
        self.assertEqual(sum("no row in the joined record" in e for e in errors), 45, errors)

    def test_missing_join_csv_keeps_its_wording(self):
        join = self.raw()["av0_join"]
        (self.fx.root / self.join_record()["csv"]).unlink()
        errors = self.assert_error(f"av0_join record {join}: CSV is missing")
        self.assertFalse(any("no row in the joined record" in e for e in errors), errors)

    # --- a new valid value is selectable --------------------------------------

    def test_a_new_valid_value_that_differs_from_the_harness_csv_selects(self):
        """The batch record's binding corner re-measured UNDER the ratified
        bound (the harness CSV says 21.9273527 mV, a FAIL): envelope + derived
        cells edited coherently -- exactly what a new DUT's own evidence would
        be -- the audit passes, all 45 points stay valid, and the row now
        PASSES on a value the old fixed harness CSV never held."""
        pid = "mos_fs_125C_1.08V"
        new_vos = 0.0151
        self.edit_json("null", lambda d: self.set_value(d, "vos_null_v", new_vos, pid=pid))
        # A coherent new measurement moves the closed-loop reading with the
        # null (the two methods measure one offset): choose vout_cl so the
        # referred-back vos_cl IS the new null, exactly as a re-measured
        # corner of a changed DUT would agree with itself.
        join_csv = self.fx.root / self.fx.selection["records"][self.raw()["av0_join"]]["csv"]
        av0 = float(next(r["av0_db"] for r in common.read_csv_rows(join_csv)[1] if r["point_id"] == pid))
        av = 10.0 ** (av0 / 20.0)
        self.edit_json("cl", lambda d: self.set_value(d, "vout_cl_v", 1.08 / 2 - new_vos * av / (1.0 + av), pid=pid))
        # regenerate the CSV's derived cells for the edited corner the way the
        # bench writer does (the same shared derivation).
        doc = json.loads(self.rawfile("null").read_text(encoding="utf-8"))
        corner = self.corner(doc, pid)
        n = {m["name"]: m["value"] for m in corner["measurements"]}
        cl_doc = json.loads(self.rawfile("cl").read_text(encoding="utf-8"))
        vout_cl = self.meas(cl_doc, "vout_cl_v", pid)["value"]
        d = offset_post.derive_point(n, vout_cl, 1.08, av0)
        def rewrite(lines):
            header = lines[0].split(",")
            idx = {c: i for i, c in enumerate(header)}
            out = [lines[0]]
            for line in lines[1:]:
                cells = line.split(",")
                if cells[0] == pid:
                    cells[idx["vos_null_v"]] = offset_post.serialize(d["vos_null_v"])
                    cells[idx["vos_abs_v"]] = offset_post.serialize(d["vos_abs_v"])
                    cells[idx["vout_cl_v"]] = offset_post.serialize(vout_cl)
                    cells[idx["vout_cl_err_v"]] = offset_post.serialize(d["vout_cl_err_v"])
                    cells[idx["vos_closed_loop_v"]] = offset_post.serialize(d["vos_closed_loop_v"])
                    cells[idx["vos_method_delta_v"]] = offset_post.serialize(d["vos_method_delta_v"])
                out.append(",".join(cells))
            return out
        path = self.fx.csv_path(self.RECORD)
        path.write_text("\n".join(rewrite(path.read_text(encoding="utf-8").splitlines())) + "\n", encoding="utf-8")
        self.fx.selection["records"][self.RECORD]["csv_sha256"] = generate.sha256_file(path)
        self.fx.save_selection()
        content = self.fx.build()
        self.assertEqual(self.errors(content), [])
        rows = rows_by_id(content)
        row = rows["offset_systematic"]
        self.assertEqual(row["verdict"], "PASS")
        self.assertEqual(row["violating_points"], [])
        # The row's extremum is now the re-measured point at the re-measured
        # value (the committed record's worst was mos_ss_-40C_1.08V at
        # 2.81117681 mV): the selection grades the batch record's own numbers.
        self.assertEqual(row["measured_worst"]["point"], pid)
        self.assertAlmostEqual(float(row["measured_worst"]["value"]), new_vos * 1e3)


class SlewRawAudit(PointRawPinControlMixin, RawAuditCase):
    """Issue #227: the slew-rate summary is audited against hash-pinned
    transient waveforms and rendered netlists with the SAME measurement the
    bench runs (sim/slew-rate/slew_post.py)."""

    RECORD = "slew-rate"
    POINT = "mos_tt_27C_1.20V"
    RAW_KEY = "slew_raw"
    RAW_NOUN = "slew"
    MISSING_PHRASE = "waveform/netlist"
    DEFINITION_CHECK = "slew_raw_audit"

    # --- committed evidence -------------------------------------------------

    @in_place
    def test_every_committed_cell_is_the_shared_serialization(self):
        for pid in sorted(self.raw()["files"]):
            path = REPO / self.raw()["files"][pid]["tran"]["path"]
            t, v = slew_post.parse_waveform(path.read_text(encoding="utf-8"), str(path))
            row = next(r for r in common.read_csv_rows(self.fx.csv_path(self.RECORD))[1] if r["point_id"] == pid)
            vcm = float(row["vcm_v"])
            m = slew_post.measure(t, v, vcm, 0.15, 0.075, 300e-9, 550e-9, 800e-9)
            self.assertEqual(slew_post.format_fields(m), [row[f] for f in slew_post.FIELDS], pid)
            self.assertEqual(slew_post.serialize(slew_post.worst_edge(m["sr_rise_v_per_us"], m["sr_fall_v_per_us"])),
                             row["sr_worst_v_per_us"], pid)

    # --- coherent summary tampering ----------------------------------------

    def test_coherent_summary_edit_with_refreshed_hash_fails(self):
        # rise/fall/worst moved together: the old definition check still passes,
        # the unchanged pinned waveform does not.
        self.fx.set_cell(self.RECORD, self.POINT, "sr_rise_v_per_us", "9.5")
        self.fx.set_cell(self.RECORD, self.POINT, "sr_fall_v_per_us", "9.25")
        self.fx.set_cell(self.RECORD, self.POINT, "sr_worst_v_per_us", "9.25")
        self.assertIsNone(defchecks._check_slew_worse_edge(
            {"sr_rise_v_per_us": "9.5", "sr_fall_v_per_us": "9.25", "sr_worst_v_per_us": "9.25"}, None))
        errors = self.definition_error()
        self.assertTrue(any("sr_rise_v_per_us 9.5 is not" in e and "recomputed from the pinned waveform" in e for e in errors), errors)
        self.assertTrue(any("sr_fall_v_per_us 9.25 is not" in e for e in errors), errors)
        self.assertTrue(any(self.entry("tran")["path"] in e for e in errors), errors)

    def test_worst_edge_alone_fails(self):
        rise = self.cell("sr_rise_v_per_us")
        self.fx.set_cell(self.RECORD, self.POINT, "sr_worst_v_per_us", rise)  # not the slower edge
        errors = self.definition_error()
        self.assertTrue(any("is not the worse" in e or "sr_worst_v_per_us" in e for e in errors), errors)

    def test_one_digit_beyond_serialization_fails(self):
        for field in ("sr_rise_inner_v_per_us", "vout_min_v", "vout_max_v", "window_lo_v", "window_hi_v"):
            with self.subTest(field=field), self.fx.restore_csv(self.RECORD):
                cell = self.cell(field)
                bumped = format(float(cell) * 1.00001 + (1e-7 if float(cell) == 0 else 0), ".6g")
                self.fx.set_cell(self.RECORD, self.POINT, field, bumped)
                self.assert_error(f"point {self.POINT} fails definition check slew_raw_audit", field)

    def test_vdd_and_common_mode_cells_follow_the_netlist(self):
        self.fx.set_cell(self.RECORD, self.POINT, "vcm_v", "0.61")
        self.assertTrue(any("vcm_v" in e and self.entry("netlist")["path"] in e for e in self.definition_error()))

    # --- waveform evidence ---------------------------------------------------

    def test_changed_waveform_repinned_disagrees_with_summary(self):
        # a slower rising edge: delay the output ramp by stretching v around the window
        def slow(lines):
            out = []
            for line in lines:
                t, v = line.split()[:2]
                out.append(f" {t} {v} " if float(t) < 300e-9 or float(t) > 550e-9 else f" {t} {float(v) * 0.9 + 0.05:.8e} ")
            return out
        self.edit_raw("tran", slow)
        self.definition_error()

    def test_non_finite_and_malformed_samples_fail(self):
        for bad in (" 1.0e-07 nan ", " 1.0e-07 inf ", " nan 0.5 ", " 1.0e-07 -Infinity ", " 1.0e-07 abc ", " 1.0e-07 "):
            with self.subTest(bad=bad), self.restore_raw("tran"):
                self.edit_raw("tran", lambda ls: ls[:5] + [bad] + ls[5:])
                errors = self.assert_error(f"point {self.POINT}: invalid slew waveform")
                self.assertTrue(any(f"{self.entry('tran')['path']}:6" in e for e in errors), errors)

    def test_time_order_violations_fail(self):
        def swap(lines):
            return lines[:5] + [lines[6], lines[5]] + lines[7:]
        self.edit_raw("tran", swap)
        self.assert_error(f"point {self.POINT}: invalid slew waveform", "does not increase")

    def test_duplicate_time_stamp_fails(self):
        self.edit_raw("tran", lambda ls: ls[:5] + [ls[5]] + ls[5:])
        self.assert_error(f"point {self.POINT}: invalid slew waveform", "does not increase")

    def test_empty_waveform_fails(self):
        self.edit_raw("tran", lambda ls: [])
        self.assert_error(f"point {self.POINT}: invalid slew waveform", "need at least 2")

    def test_missing_crossings_cannot_pass_even_with_nan_cells(self):
        # a flat waveform never crosses the windows; the summary is edited to
        # agree (nan) and keeps its flags: still no passing measurement.
        self.edit_raw("tran", lambda ls: [f"{l.split()[0]} 0.6" for l in ls])
        for field in ("sr_rise_v_per_us", "sr_fall_v_per_us", "sr_rise_inner_v_per_us",
                      "sr_fall_inner_v_per_us", "sr_worst_v_per_us"):
            self.fx.set_cell(self.RECORD, self.POINT, field, "nan")
        errors = self.definition_error()
        self.assertTrue(any("no window crossing inside its edge interval" in e for e in errors), errors)

    # --- flags -----------------------------------------------------------------

    def _audit_with_all_points_valid(self):
        self.fx.selection["records"][self.RECORD]["valid_when"] = []
        self.fx.save_selection()

    def test_linearity_flag_change_is_detected(self):
        self._audit_with_all_points_valid()
        self.fx.set_cell(self.RECORD, self.POINT, "linearity_pass", "0")
        errors = self.definition_error()
        self.assertTrue(any("linearity_pass 0 is not 1" in e for e in errors), errors)

    def test_traverse_flag_change_is_detected(self):
        self._audit_with_all_points_valid()
        self.fx.set_cell(self.RECORD, self.POINT, "traverse_pass", "0")
        errors = self.definition_error()
        self.assertTrue(any("traverse_pass 0 is not 1" in e for e in errors), errors)

    def test_flag_that_the_waveform_fails_cannot_be_asserted_passing(self):
        # park the output mid-window before the rising edge: traverse truly fails
        self.edit_raw("tran", lambda ls: [
            f"{l.split()[0]} 0.6" if 290e-9 <= float(l.split()[0]) < 299.5e-9 else l for l in ls])
        errors = self.definition_error()
        self.assertTrue(any("traverse_pass 1 is not 0" in e for e in errors), errors)

    # --- measurement configuration -------------------------------------------

    @in_place
    def test_selection_config_mismatch_is_refused(self):
        for field, value in (("t2_ns", "301"), ("t3_ns", "560"), ("tstop_ns", "900"),
                             ("win_outer_v", "0.2"), ("win_inner_v", "0.05")):
            with self.subTest(field=field):
                original = self.raw()["config"][field]
                try:
                    self.raw()["config"][field] = value
                    self.fx.save_selection()
                    with self.assertRaises(generate.SelectionError):
                        self.fx.build()
                finally:
                    self.raw()["config"][field] = original
                    self.fx.save_selection()

    @in_place
    def test_missing_config_is_refused(self):
        del self.raw()["config"]
        self.fx.save_selection()
        with self.assertRaises(generate.SelectionError):
            self.fx.build()

    def test_netlist_schedule_disagreeing_with_config_is_refused(self):
        self.edit_raw("netlist", lambda ls: [l.replace("300n 0.3 300.1n", "310n 0.3 310.1n") for l in ls])
        self.assert_error(f"point {self.POINT}: measurement configuration mismatch", "t2_ns 310")

    def test_netlist_stop_time_disagreeing_with_config_is_refused(self):
        self.edit_raw("netlist", lambda ls: [("tran 1n 900n 0 0.05n" if l.startswith("tran ") else l) for l in ls])
        self.assert_error(f"point {self.POINT}: measurement configuration mismatch", ".tran stop 900")

    def test_netlist_common_mode_not_mid_rail_is_refused(self):
        self.edit_raw("netlist", lambda ls: [l.replace("dc 0.6 pwl(0 0.6 50n 0.6", "dc 0.7 pwl(0 0.7 50n 0.7") for l in ls])
        self.assert_error(f"point {self.POINT}: measurement configuration mismatch", "is not VDD/2")

    def test_netlist_writing_another_waveform_is_refused(self):
        self.edit_raw("netlist", lambda ls: [l.replace(f"{self.POINT}_tran.csv", "mos_tt_27C_1.32V_tran.csv") for l in ls])
        self.assert_error(f"point {self.POINT}: measurement configuration mismatch", "wrdata target")

    def test_malformed_netlist_fails(self):
        self.edit_raw("netlist", lambda ls: [l for l in ls if not l.startswith("Vinp")])
        self.assert_error(f"point {self.POINT}: invalid rendered netlist")

    # --- the shared module -----------------------------------------------------

    @no_fixture
    def test_measure_is_nan_without_crossings_and_worst_edge_ignores_one_nan(self):
        t = [i * 1e-9 for i in range(800)]
        m = slew_post.measure(t, [0.6] * 800, 0.6, 0.15, 0.075, 300e-9, 550e-9, 800e-9)
        self.assertTrue(math.isnan(m["sr_rise_v_per_us"]) and math.isnan(m["sr_fall_v_per_us"]))
        self.assertEqual((m["linearity_pass"], m["traverse_pass"]), (0, 0))
        self.assertTrue(math.isnan(slew_post.worst_edge(float("nan"), float("nan"))))
        self.assertEqual(slew_post.worst_edge(float("nan"), 3.0), 3.0)
        self.assertEqual(slew_post.serialize(float("nan")), "nan")
        self.assertEqual(slew_post.serialize(0.1 + 0.2), "0.3")

    @no_fixture
    def test_runner_uses_the_shared_module_and_its_constants(self):
        runner = (REPO / "sim" / "slew-rate" / "run_slew_sweep.sh").read_text(encoding="utf-8")
        self.assertIn("slew_post.py", runner)
        self.assertNotIn("def cross(", runner)
        for var, key in (("WIN_OUTER", "win_outer_v"), ("WIN_INNER", "win_inner_v"), ("T2_NS", "t2_ns"),
                         ("T3_NS", "t3_ns"), ("TSTOP_NS", "tstop_ns")):
            self.assertIn(f'{var}="{slew_post.CONFIG[key]}"' if var.startswith("WIN") else f"{var}={slew_post.CONFIG[key]}\n", runner)

    @in_place
    def test_cli_matches_the_committed_summary(self):
        row = next(r for r in common.read_csv_rows(self.fx.csv_path(self.RECORD))[1] if r["point_id"] == self.POINT)
        out = subprocess.run(
            [sys.executable, "-I", str(REPO / "sim" / "slew-rate" / "slew_post.py"),
             str(REPO / self.entry("tran")["path"]), row["vcm_v"], "0.15", "0.075", "300", "550", "800"],
            capture_output=True, text=True, check=True).stdout.split()
        self.assertEqual(out, [row[f] for f in slew_post.FIELDS])

    def test_cli_reports_a_bad_waveform_with_no_stdout(self):
        bad = self.fx.root / "bad_tran.csv"
        bad.write_text(" 0 nan \n 1e-9 0.5 \n", encoding="utf-8")
        res = subprocess.run([sys.executable, "-I", str(REPO / "sim" / "slew-rate" / "slew_post.py"),
                              str(bad), "0.6", "0.15", "0.075", "300", "550", "800"], capture_output=True, text=True)
        self.assertEqual((res.returncode, res.stdout), (1, ""))
        self.assertIn("non-finite", res.stderr)


class SlewKltAudit(KltEnvelopeAuditControlMixin, RawAuditCase):
    """Issue #501: the slew-rate summary audited against the hash-pinned batch
    `klt sim` envelope (crossings, not waveforms), definition check
    slew_klt_audit. The committed selection still pins the local waveforms;
    these tests select the committed same-DUT envelope in a fixture copy."""

    SUPPORTS_IN_PLACE = False  # Batch setup rewrites the selected slew CSV.
    RECORD = "slew-rate"
    POINT = "mos_tt_27C_1.20V"
    RAW_KEY = "slew_klt"
    DEFINITION_CHECK = "slew_klt_audit"
    REQUIRED_ARTIFACT_KINDS = ALL_ARTIFACT_KINDS = common.SLEW_KLT_KINDS
    ENVELOPE_KINDS = ("envelope",)
    BENCH_BODY_KINDS = ("bench_body",)
    MISSING_ARTIFACT_LABEL = "batch slew artifact"
    EXPECTED_NGSPICE_VERSION = 46
    NON_AUDIT_CHECKS = ("slew_worse_edge",)
    FILES = {
        "envelope": "sim/slew-rate/klt/records/20261015-063443-80878d7.sim.json",
        "request": "sim/slew-rate/klt/slew.request.json",
        "bench_body": "sim/slew-rate/klt/tb_slew.body.spice",
    }

    def setUp(self) -> None:
        super().setUp()
        if self.fx is None:
            return
        self.select_pure_batch()
        self.drop_waveform_only_columns()

    def install_batch_artifacts(self) -> None:
        pins = {}
        for kind, rel in self.FILES.items():
            dst = self.fx.root / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(REPO / rel, dst)
            pins[kind] = {"path": rel, "sha256": generate.sha256_file(dst)}
        self.fx.selection["records"][self.RECORD]["slew_klt"] = {"files": pins}

    def select_pure_batch(self) -> None:
        self.install_batch_artifacts()
        rec = self.fx.selection["records"][self.RECORD]
        rec.pop("slew_raw")
        rec["definition_checks"] = ["slew_worse_edge", "slew_klt_audit"]
        self.fx.save_selection()

    WAVEFORM_ONLY = ("vout_min_v", "vout_max_v", "window_lo_v", "window_hi_v")

    def drop_waveform_only_columns(self) -> None:
        """A pure-batch record cannot declare the columns only slew_raw audits
        (issue #513); the control fixture drops them from the signed-off CSV."""
        path = self.fx.csv_path(self.RECORD)
        rows = [line.split(",") for line in path.read_text(encoding="utf-8").splitlines()]
        keep = [i for i, c in enumerate(rows[0]) if c not in self.WAVEFORM_ONLY]
        path.write_text("\n".join(",".join(r[i] for i in keep) for r in rows) + "\n", encoding="utf-8")
        self.fx.selection["records"][self.RECORD]["csv_sha256"] = generate.sha256_file(path)
        self.fx.save_selection()

    def edit_env(self, mutate, kind="envelope", repin=True) -> None:
        self.edit_json(kind, mutate, repin)

    # --- issue #513: item 1, columns no batch check covers ----------------------

    def test_pure_batch_record_declaring_waveform_only_columns_is_refused(self):
        self.fresh()
        self.select_pure_batch()
        errors = self.assert_error("pins slew_klt without slew_raw")
        msg = next(e for e in errors if "pins slew_klt without slew_raw" in e)
        for col in self.WAVEFORM_ONLY:
            self.assertIn(col, msg)

    def test_pure_batch_record_without_those_columns_passes(self):
        self.assertEqual(self.errors(self.fx.build()), [])

    # --- issue #513: item 2, every consumed measurement is pinned ----------------

    def edit_request_spice(self, name, old, new) -> None:
        def mutate(doc):
            m = next(m for m in doc["measurements"] if m["name"] == name)
            self.assertIn(old, m["spice"])
            m["spice"] = m["spice"].replace(old, new)
        self.edit_env(mutate, kind="request")

    def test_moved_traverse_sample_time_is_refused(self):
        for name, old, new in (("pre_rise_orel_v", "at=299n", "at=399n"), ("pre_fall_orel_v", "at=549n", "at=649n")):
            with self.subTest(name=name), self.restore_artifacts("request"):
                self.edit_request_spice(name, old, new)
                self.assert_error(f"slew request: measurement {name} is")

    def test_redefined_drive_and_dc_measurements_are_refused(self):
        for name, old, new in (
            ("vinn_max_v", "max v(inn)", "min v(inn)"),
            ("vout_dc_v", "at=0", "at=1n"),
            ("op_vout_rail_frac", "v(fout)", "v(fd1)"),
            ("vibias_dc_v", "v(ibias)", "v(tail)"),
        ):
            with self.subTest(name=name), self.restore_artifacts("request"):
                self.edit_request_spice(name, old, new)
                self.assert_error(f"slew request: measurement {name} is")

    @no_fixture
    def test_every_limited_measurement_has_a_pinned_definition(self):
        self.assertLessEqual(set(common.SLEW_KLT_LIMITS), set(common.SLEW_KLT_SPICE))

    def test_record_pinning_both_waveform_and_envelope_passes(self):
        """Positive control for the `sk is not None and sr is None` guard
        (issue #532): slew_raw kept beside slew_klt, both audits declared and
        the waveform-only columns left in the CSV."""
        self.fresh()
        rec = self.fx.selection["records"][self.RECORD]
        self.assertIn("slew_raw", rec)
        self.install_batch_artifacts()
        rec["definition_checks"] = ["slew_worse_edge", "slew_raw_audit", "slew_klt_audit"]
        self.fx.save_selection()
        header = self.fx.csv_path(self.RECORD).read_text(encoding="utf-8").splitlines()[0].split(",")
        for col in self.WAVEFORM_ONLY:
            self.assertIn(col, header)
        self.assertEqual(self.errors(self.fx.build()), [])

    # --- the record the bench writer mints (issue #497) ----------------------

    def select_writer_record(self) -> dict:
        """Replace the hand-built pure-batch fixture with the record
        sim/slew-rate/slew_post.py write-record stages from the same envelope."""
        self.fresh()
        entry = stage_slew_batch_record(self.fx.root, self.fx.root / "staging")
        self.fx.selection["records"][self.RECORD] = entry
        self.fx.save_selection()
        repoint_inventory(self.fx.root, SLEW_HARNESS_CSV, entry["csv"])
        return entry

    def test_writer_record_is_accepted_by_the_audit_and_grades_the_row(self):
        entry = self.select_writer_record()
        content = self.fx.build()
        self.assertEqual(self.errors(content), [])
        src = content["sources"][self.RECORD]
        self.assertEqual((src["csv"], src["valid_points"], src["ngspice"]), (entry["csv"], 45, "ngspice-46"))
        self.assertEqual((src["slew_klt"]["status"], src["slew_klt"]["points"]), ("verified", 45))
        self.assertNotIn("slew_raw", src)
        row = rows_by_id(content)["slew_rate"]
        self.assertEqual((row["verdict"], row["source"]["csv"], row["coverage"]["complete"]), ("PASS", entry["csv"], True))
        self.assertEqual(row["measured_worst"]["point"], "mos_ss_-40C_1.08V")
        self.assertTrue(row["load"].startswith("CL = 2 pF"), row["load"])
        self.assertIn("verified", row["load"])

    def test_writer_record_cells_are_audited_against_the_envelope(self):
        self.select_writer_record()
        with self.fx.restore_csv(self.RECORD):
            self.fx.set_cell(self.RECORD, self.POINT, "sr_worst_v_per_us", "9.5")
            self.assert_error(f"point {self.POINT} fails definition check slew_worse_edge")
        for col in ("sr_rise_v_per_us", "sr_fall_v_per_us", "sr_worst_v_per_us"):
            self.fx.set_cell(self.RECORD, self.POINT, col, "9.5")
        self.assert_error(f"point {self.POINT} fails definition check slew_klt_audit", "recomputed from the pinned envelope crossings")
        self.fx.set_cell(self.RECORD, self.POINT, "op_pass", "0")
        content = self.fx.build()
        self.assertEqual(self.errors(content), [])
        self.assertIn(self.POINT, rows_by_id(content)["slew_rate"]["coverage"]["invalid"])

    def test_writer_record_refuses_a_stale_dut_and_a_missing_corner(self):
        self.select_writer_record()
        self.edit_env(lambda d: d["environment"]["netlist_closure"][-1].update(sha256="0" * 64))
        self.assert_error("is not the selected netlist snapshot")
        with self.restore_artifacts("envelope"):
            self.edit_env(lambda d: d["corners"].remove(self.corner(d)))
            self.assert_error(f"no corner for point {self.POINT}")

    # --- same-DUT control ----------------------------------------------------

    def test_same_dut_envelope_reproduces_the_harness_record(self):
        content = self.fx.build()
        self.assertEqual(self.errors(content), [])
        src = content["sources"][self.RECORD]
        self.assertEqual((src["slew_klt"]["status"], src["slew_klt"]["points"]), ("verified", 45))
        self.assertEqual(src["slew_klt"]["job"], "klt-sim-9649fa050398")
        self.assertEqual((src["valid_points"], src["ngspice"]), (45, "ngspice-46"))
        self.assertIn("Slew-rate batch-envelope audit", content["slew_klt_audit_rule"])
        row = rows_by_id(content)["slew_rate"]
        self.assertEqual(row["verdict"], "PASS")
        self.assertTrue(row["load"].startswith("CL = 2 pF"), row["load"])

    # --- shared simulator admission policy (issue #519) ----------------------

    def versionless_summary(self, envelope_version: str) -> None:
        """The summary names no ngspice version, so the slew envelope is the
        only source; both inputs are re-pinned so hash errors cannot mask the
        policy outcome."""
        md_rel = self.fx.selection["records"][self.RECORD]["md"]
        md = self.fx.root / md_rel
        md.write_text(re.sub(r"ngspice-\d+", "batch-fleet", md.read_text(encoding="utf-8")), encoding="utf-8")
        self.fx.selection["records"][self.RECORD]["md_sha256"] = generate.sha256_file(md)
        self.fx.save_selection()

        def set_ver(doc):
            doc["environment"]["engine_version"] = envelope_version
            banner = doc["environment"].get("engine_build", {}).get("version_banner")
            if banner:
                doc["environment"]["engine_build"]["version_banner"] = re.sub(r"ngspice-\d+", f"ngspice-{envelope_version}", banner)

        self.edit_env(set_ver)

    def edit_pdk(self, mutate) -> None:
        path = self.fx.root / self.fx.selection["pdk_pin"]
        doc = json.loads(path.read_text(encoding="utf-8"))
        mutate(doc)
        path.write_text(json.dumps(doc), encoding="utf-8")

    def test_envelope_above_the_floor_is_admitted(self):
        self.versionless_summary("47")
        content = self.fx.build()
        self.assertEqual(self.errors(content), [])
        self.assertEqual(content["sources"][self.RECORD]["ngspice"], "ngspice-47")

    def test_envelope_below_the_floor_is_rejected(self):
        self.versionless_summary("45")
        errors = self.assert_error("ran on ngspice-45", "floor ngspice-46")
        self.assertFalse(any("pins ngspice-46" in e for e in errors), errors)

    def test_envelope_must_match_the_exact_pin_when_the_floor_is_absent(self):
        self.versionless_summary("47")
        self.edit_pdk(lambda d: d["osdi_toolchain"].pop("ngspice_min_major"))
        self.assert_error("ran on ngspice-47", "expected 'ngspice-46'")

    def test_summary_and_envelope_conflict_fails_even_when_both_clear_the_floor(self):
        self.versionless_summary("47")
        md_rel = self.fx.selection["records"][self.RECORD]["md"]
        md = self.fx.root / md_rel
        md.write_text(md.read_text(encoding="utf-8") + "\nSimulator: ngspice-48\n", encoding="utf-8")
        self.fx.selection["records"][self.RECORD]["md_sha256"] = generate.sha256_file(md)
        self.fx.save_selection()
        self.assert_error("ran ngspice-47 but the selected record's prose names ngspice-48")

    def test_unselected_report_carries_no_batch_rule(self):
        self.assertNotIn("slew_klt_audit_rule", InPlaceEvidence().build())

    @no_fixture
    def test_tolerances_equal_the_compare_script(self):
        sys.path.insert(0, str(REPO / "sim" / "slew-rate" / "klt"))
        import compare  # noqa: E402
        self.assertEqual(compare.TOLERANCES["sr_rise_v_per_us"]["rel"], defchecks.SLEW_KLT_RATE_REL)
        self.assertEqual(compare.TOLERANCES["vout_dc_v"]["abs"], defchecks.SLEW_KLT_DC_ABS)
        self.assertEqual(compare.TOLERANCES["vout_dc_v"]["rel"], defchecks.SLEW_KLT_DC_REL)

    # --- tamper / missing / stale / incomplete ------------------------------

    def test_missing_crossing_names_corner_and_field(self):
        def mutate(doc):
            self.corner(doc)["measurements"] = [m for m in self.corner(doc)["measurements"] if m["name"] != "t_fall_inner_s"]
        self.edit_env(mutate)
        self.assert_error(f"point {self.POINT}: missing or non-finite measurement(s) ['t_fall_inner_s']")

    def test_nan_crossing_names_corner_and_field(self):
        self.edit_env(lambda d: self.meas(d, "t_rise_outer_s").update(value=None))
        self.assert_error(f"point {self.POINT}: missing or non-finite measurement(s) ['t_rise_outer_s']")

    def test_reported_rate_must_follow_its_crossings(self):
        self.edit_env(lambda d: self.meas(d, "sr_rise_v_per_us").update(value=20.0))
        self.assert_error(f"point {self.POINT} fails definition check slew_klt_audit", "sr_rise_v_per_us: envelope reports 20.0")

    def test_tampered_worst_edge(self):
        with self.fx.restore_csv(self.RECORD):
            self.fx.set_cell(self.RECORD, self.POINT, "sr_worst_v_per_us", "9.5")
            self.assert_error(f"point {self.POINT} fails definition check slew_worse_edge")
        # rise/fall/worst moved together: only the envelope can refuse it
        for col in ("sr_rise_v_per_us", "sr_fall_v_per_us", "sr_worst_v_per_us"):
            self.fx.set_cell(self.RECORD, self.POINT, col, "9.5")
        self.assert_error(f"point {self.POINT} fails definition check slew_klt_audit", "recomputed from the pinned envelope crossings")

    def test_validity_flag_is_derived_not_trusted(self):
        # a drive excursion outside the request's limit, reported coherently
        def mutate(doc):
            self.meas(doc, "vinn_max_v")["value"] += 0.05
            self.meas(doc, "drive_pp_v")["value"] += 0.05
            self.meas(doc, "drive_centre_err_v")["value"] += 0.025
        self.edit_env(mutate)
        self.assert_error("drive_pass '1' but the pinned envelope's reported quantities")

    def test_all_matching_dut_paths_must_have_the_snapshot_hash(self):
        self.add_klt_dut_copy("envelope")
        content = self.fx.build()
        self.assertEqual(self.errors(content), [])
        audit = content["sources"][self.RECORD][self.RAW_KEY]
        self.assertEqual((audit["status"], audit["points"]), ("verified", 45))

        self.edit_env(lambda doc: doc["environment"]["netlist_closure"][-1].update(sha256="0" * 64))
        self.assert_error("is not the selected netlist snapshot")

    def test_stale_bench_body(self):
        self.edit_env(lambda d: d["environment"].update(netlist_sha256="1" * 64))
        self.assert_error("simulated bench body")

    def test_contradictory_simulator_version(self):
        def mutate(doc):
            remote = doc["environment"]["remote"]
            remote.setdefault("worker_environment", {}).setdefault("simulator", {})["version_banner"] = "ngspice-45 : x"
        self.edit_env(mutate)
        self.assert_error("contradictory simulator version")

    def test_envelope_version_must_match_the_record_prose(self):
        self.edit_env(lambda d: d["environment"].update(engine_version="45"))
        self.assert_error("ran ngspice-45 but the selected record's prose names ngspice-46")

    def test_relaxed_request_limit_is_refused(self):
        def mutate(doc):
            next(m for m in doc["measurements"] if m["name"] == "lin_rise_ratio")["limits"] = {"min": 0.5, "max": 1.5}
        self.edit_env(mutate, kind="request")
        self.assert_error("lin_rise_ratio limits are")

    # --- limit miss is a result, not an error ---------------------------------

    def test_genuine_limit_miss_stays_a_failing_row(self):
        def mutate(doc):
            for name in ("t_rise_outer_s", "t_rise_inner_s"):
                self.meas(doc, name)["value"] *= 1.2
            for name in ("sr_rise_v_per_us", "sr_rise_inner_v_per_us"):
                self.meas(doc, name)["value"] /= 1.2
            self.meas(doc, "sr_rise_v_per_us")["status"] = "fail"
            self.corner(doc)["status"] = "fail"
            doc.update(status="fail", passed=44, failed=1)
        self.edit_env(mutate)
        rate = float(self.cell("sr_rise_v_per_us")) / 1.2
        for col, value in (("sr_rise_v_per_us", rate), ("sr_worst_v_per_us", rate),
                           ("sr_rise_inner_v_per_us", float(self.cell("sr_rise_inner_v_per_us")) / 1.2)):
            self.fx.set_cell(self.RECORD, self.POINT, col, f"{value:.6g}")
        content = self.fx.build()
        self.assertEqual(self.errors(content), [])
        row = rows_by_id(content)["slew_rate"]
        self.assertEqual((row["verdict"], row["measured_worst"]["point"]), ("FAIL", self.POINT))


class PinnedPopulationNeedsItsAudit(unittest.TestCase):
    """population => check (issue #533): a record that pins a raw population
    must run the definition check that audits it, for every population in
    `selection.POPULATION_PINS`, not only the klt ones. The harness populations
    are read from the archived lumped-netlist selection (issue #237). Issue
    #763 reads the reverse direction -- a named check needs one of its
    registered populations -- from the same registry."""

    # (record, population, audit) for each population the committed selection pins.
    CASES = (
        ("slew-rate", "slew_raw", "slew_raw_audit"),
        ("input-noise", "noise_raw", "noise_raw_audit"),
        ("output-swing", "swing_raw", "swing_raw_audit"),
        ("cmrr-mismatch", "mc_samples", "cmrr_mc_statistics"),
        ("input-offset-mc", "draws_csv", "offset_mc_statistics"),
    )

    def test_every_population_has_a_missing_audit_refusal_test(self):
        import selection
        other_refusal_tests = {
            "klt_raw": KltRawAudit.test_pinned_artifacts_without_their_audit_are_refused,
            "offset_klt_raw": OffsetKltAudit.test_pinned_artifacts_without_their_audit_are_refused,
            "slew_klt": SlewKltAudit.test_pinned_artifacts_without_their_audit_are_refused,
            "cmrr_psrr_klt": CmrrPsrrKltAudit.test_pinned_artifacts_without_their_audit_are_refused,
            "icmr_klt": IcmrKltAudit.test_pinned_artifacts_without_their_audit_are_refused,
            "swing_two_pass": self.test_two_pass_swing_requires_the_swing_audit,
        }
        case_keys = {population for _, population, _ in self.CASES}
        self.assertEqual(case_keys & other_refusal_tests.keys(), set())
        self.assertEqual(case_keys | other_refusal_tests.keys(), set(selection.POPULATION_PINS))
        for population, refusal_test in other_refusal_tests.items():
            with self.subTest(population=population):
                self.assertTrue(callable(refusal_test))

    def test_every_registered_audit_is_a_definition_check(self):
        import selection
        for pin in selection.POPULATION_PINS.values():
            self.assertIn(pin.audit, selection.DEFINITION_CHECKS)

    def test_registered_pin_is_validated_and_needs_its_audit(self):
        """Issue #699: one registration carries both halves. An extra pin
        registered with a validator and an audit is shape-checked by
        `load_selection`, and a record that names it must run that audit --
        there is no way to register the validator without the audit."""
        import selection
        extra = "extra_noise_pin"
        pin = selection.PopulationPin(selection._validate_noise_raw_selection, "noise_raw_audit")
        selected = json.loads((REPO / LEGACY_SELECTION).read_text(encoding="utf-8"))
        slew = selected["records"]["slew-rate"]
        with mock.patch.dict(selection.POPULATION_PINS, {extra: pin}):
            slew[extra] = "not-an-object"
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "selection.json"
                path.write_text(json.dumps(selected), encoding="utf-8")
                with self.assertRaisesRegex(generate.SelectionError, "must be an object"):
                    generate.load_selection(path)
                # the committed input-noise pin is well-formed, and slew-rate
                # runs no noise audit: the registration alone must refuse it
                slew[extra] = selected["records"]["input-noise"]["noise_raw"]
                path.write_text(json.dumps(selected), encoding="utf-8")
                with self.assertRaisesRegex(
                    generate.SelectionError,
                    f"`{extra}` is named, so the definition check 'noise_raw_audit' must run",
                ):
                    generate.load_selection(path)

    def test_every_population_loader_tag_has_a_registered_pin(self):
        """Issue #763: `load_selection` takes a named audit's required pins
        from `POPULATION_PINS`, so every definition check carrying a
        population loader tag (the `need` tag `load_record` dispatches on)
        must be the audit of a registered pin -- a tagged check with no
        registered pin could be named on a record holding nothing for it to
        verify."""
        import selection
        audits = {pin.audit for pin in selection.POPULATION_PINS.values()}
        tagged = [name for name, (_check, need) in selection.DEFINITION_CHECKS.items() if need]
        self.assertTrue(tagged)
        for name in tagged:
            self.assertIn(name, audits)

    def test_named_audit_without_a_registered_pin_is_refused(self):
        """Issue #763: the reverse direction follows from the registrations
        alone, with no audit-specific branch to keep in step (the ICMR
        addition for issue #237 needed both). A synthetic audit carrying a
        population loader tag, with two pins registered to it and named by a
        record holding neither, is refused with one diagnostic naming the
        record, the audit and both acceptable fields. Either pin satisfies it
        on its own, a check with no pin requirement needs none, and an
        unregistered name is still the unknown-check diagnostic."""
        import selection
        audit, first, second, plain = "extra_raw_audit", "extra_raw", "extra_two_pass", "extra_summary_check"
        record = "open-loop-ac-floating-inn"  # pins no raw population
        selected = json.loads(SELECTION.read_text(encoding="utf-8"))
        rec = selected["records"][record]
        rec["definition_checks"] = [audit]
        pin = selection.PopulationPin(selection._validate_slew_klt_selection, audit)
        checks = {audit: (lambda row, pop: None, "extra"), plain: (lambda row, pop: None, False)}
        with mock.patch.dict(selection.DEFINITION_CHECKS, checks), \
                mock.patch.dict(selection.POPULATION_PINS, {first: pin, second: pin}), \
                tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "selection.json"

            def load():
                path.write_text(json.dumps(selected), encoding="utf-8")
                return generate.load_selection(path)

            with self.assertRaisesRegex(
                generate.SelectionError,
                rf"record {record}: definition check '{audit}' verifies raw evidence; "
                rf"name hash-pinned `{first}` or `{second}` beside the summary",
            ):
                load()
            rec[second] = selected["records"]["slew-rate"]["slew_klt"]
            self.assertEqual(load(), selected)
            del rec[second]
            rec["definition_checks"] = [plain]
            load()
            rec["definition_checks"] = ["never_registered"]
            with self.assertRaisesRegex(generate.SelectionError, "unknown definition check 'never_registered'"):
                load()

    def test_every_committed_pin_is_required_by_its_audit(self):
        """Both committed selections, every registered pin removed in turn
        with its audit kept: refused through the registrations, naming the
        audit and the field -- harness pins and batch ones alike, each swing
        format on the selection that uses it. Together the two selections
        exercise every registered pin."""
        import selection
        covered = set()
        for label, selection_path in (("current", SELECTION), ("lumped-harness", REPO / LEGACY_SELECTION)):
            selected = json.loads(selection_path.read_text(encoding="utf-8"))
            cases = [
                (key, population)
                for key, rec in selected["records"].items()
                for population in selection.POPULATION_PINS
                if population in rec
            ]
            covered.update(population for _, population in cases)
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "selection.json"
                for key, population in cases:
                    with self.subTest(selection=label, record=key, population=population):
                        rec = selected["records"][key]
                        audit = selection.POPULATION_PINS[population].audit
                        pin = rec.pop(population)
                        # `draws_csv` is the one pin hashed by a sibling key: a
                        # path removed without its hash is refused earlier.
                        hash_key = population + "_sha256"
                        companion = rec.pop(hash_key, None)
                        path.write_text(json.dumps(selected), encoding="utf-8")
                        try:
                            with self.assertRaisesRegex(
                                generate.SelectionError,
                                rf"record {key}: definition check {audit!r} verifies raw evidence.*`{population}`",
                            ):
                                generate.load_selection(path)
                        finally:
                            rec[population] = pin
                            if companion is not None:
                                rec[hash_key] = companion
        self.assertEqual(covered, set(selection.POPULATION_PINS))

    def test_both_swing_formats_are_refused_together(self):
        """The two swing pins are alternatives, not a pair: each satisfies
        `swing_raw_audit` on its own, and the shape check still refuses a
        record naming both."""
        selected = json.loads(SELECTION.read_text(encoding="utf-8"))
        swing = selected["records"]["output-swing"]
        legacy = json.loads((REPO / LEGACY_SELECTION).read_text(encoding="utf-8"))
        swing["swing_raw"] = legacy["records"]["output-swing"]["swing_raw"]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "selection.json"
            path.write_text(json.dumps(selected), encoding="utf-8")
            with self.assertRaisesRegex(generate.SelectionError, "`swing_raw` and `swing_two_pass` are alternative"):
                generate.load_selection(path)

    def test_population_without_its_audit_is_refused(self):
        for record, population, audit in self.CASES:
            with self.subTest(population=population):
                selected = json.loads((REPO / LEGACY_SELECTION).read_text(encoding="utf-8"))
                rec = selected["records"][record]
                self.assertIn(population, rec)
                rec["definition_checks"] = [c for c in rec["definition_checks"] if c != audit]
                with tempfile.TemporaryDirectory() as tmp:
                    path = Path(tmp) / "selection.json"
                    path.write_text(json.dumps(selected), encoding="utf-8")
                    with self.assertRaisesRegex(generate.SelectionError, "never pinned and then ignored"):
                        generate.build_content(Path(tmp), path)

    def test_two_pass_swing_requires_the_swing_audit(self):
        selected = json.loads((REPO / LEGACY_SELECTION).read_text(encoding="utf-8"))
        swing = selected["records"]["output-swing"]
        del swing["swing_raw"]
        pin = {"path": "evidence.json", "sha256": "sha256:test"}
        swing["swing_two_pass"] = {"files": {"point": {"coarse": pin, "fine": pin}}}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "selection.json"
            path.write_text(json.dumps(selected), encoding="utf-8")
            generate.load_selection(path)

            swing["definition_checks"].remove("swing_raw_audit")
            path.write_text(json.dumps(selected), encoding="utf-8")
            with self.assertRaisesRegex(generate.SelectionError, "swing_two_pass.*swing_raw_audit"):
                generate.load_selection(path)

    def test_one_audit_does_not_cover_a_second_population(self):
        selected = json.loads((REPO / LEGACY_SELECTION).read_text(encoding="utf-8"))
        slew = selected["records"]["slew-rate"]
        slew["noise_raw"] = selected["records"]["input-noise"]["noise_raw"]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "selection.json"
            path.write_text(json.dumps(selected), encoding="utf-8")
            with self.assertRaisesRegex(generate.SelectionError, "noise_raw_audit"):
                generate.build_content(Path(tmp), path)


class SwingRawAudit(PointRawPinControlMixin, RawAuditCase):
    """Issue #230: the output-swing summary is audited against hash-pinned
    coarse/fine DC transfer curves and rendered netlists with the SAME
    measurement the bench runs (sim/output-swing/swing_post.py)."""

    RECORD = "output-swing"
    POINT = "mos_tt_27C_1.20V"
    KEEP_AUDIT = "keep_swing_audit"
    RAW_KEY = "swing_raw"
    RAW_NOUN = "swing"
    MISSING_PHRASE = "curves/netlists"
    DEFINITION_CHECK = "swing_raw_audit"

    def recompute(self, pid=None):
        """The shared measurement, in-process, from the pinned artifacts."""
        pid = pid or self.POINT
        entry = self.raw()["files"][pid]
        cvid, (cvout,) = swing_post.parse_wrdata(
            (self.fx.root / entry["coarse_csv"]["path"]).read_text(encoding="utf-8"),
            swing_post.COARSE_VECTORS)
        fvid, (fvout, fivdd) = swing_post.parse_wrdata(
            (self.fx.root / entry["fine_csv"]["path"]).read_text(encoding="utf-8"),
            swing_post.FINE_VECTORS)
        rc = swing_post.rendered_config(
            (self.fx.root / entry["fine_netlist"]["path"]).read_text(encoding="utf-8"))
        coarse = swing_post.coarse_measure(cvid, cvout, rc["vcm_v"])
        fine = swing_post.fine_measure(
            fvid, fvout, fivdd, rc["vdd_v"], rc["vcm_v"],
            float(swing_post.serialize(coarse["clip_high"])),
            float(swing_post.serialize(coarse["clip_low"])),
            coarse["plateau_ok"], float(swing_post.serialize(coarse["vos"])),
            float("nan"), float("nan"), float("nan"),
            float(swing_post.CONFIG["criterion_frac"]))
        return coarse, fine, rc

    def recomputed_cells(self, coarse, fine) -> dict:
        return {
            "op_pass": str(fine["op_pass"]),
            "vout_max_track_v": swing_post.serialize(fine["vout_max_track"]),
            "vout_min_track_v": swing_post.serialize(fine["vout_min_track"]),
            "headroom_hi_v": swing_post.serialize(fine["headroom_hi"]),
            "headroom_lo_v": swing_post.serialize(fine["headroom_lo"]),
            "swing_span_v": swing_post.serialize(fine["span"]),
            "vout_clip_high_v": swing_post.serialize(coarse["clip_high"]),
            "vout_clip_low_v": swing_post.serialize(coarse["clip_low"]),
            "vos_crossing_v": swing_post.serialize(fine["vos_crossing"]),
            "peak_inc_gain_v_v": swing_post.serialize(fine["g_pk"]),
            "ivdd_center_a": swing_post.serialize(fine["ivdd_center"]),
        }

    # --- committed evidence -------------------------------------------------

    @in_place
    def test_every_committed_cell_is_the_shared_serialization(self):
        for pid in sorted(self.raw()["files"]):
            coarse, fine, _ = self.recompute(pid)
            row = next(r for r in common.read_csv_rows(self.fx.csv_path(self.RECORD))[1]
                       if r["point_id"] == pid)
            for field, expect in self.recomputed_cells(coarse, fine).items():
                self.assertEqual(row[field], expect, (pid, field))

    @in_place
    def test_netlist_vdd_and_vcm_cells_follow_the_netlists(self):
        coarse, fine, rc = self.recompute()
        row = next(r for r in common.read_csv_rows(self.fx.csv_path(self.RECORD))[1]
                   if r["point_id"] == self.POINT)
        # cells carry the runner's literal supply/common-mode strings ("1.20",
        # "0.6"); the audit compares them numerically to the netlist values
        self.assertEqual(Decimal(row["vdd_v"]), Decimal(swing_post.serialize(rc["vdd_v"])))
        self.assertEqual(Decimal(row["vcm_v"]), Decimal(swing_post.serialize(rc["vcm_v"])))

    # --- coherent summary tampering ----------------------------------------

    def test_coordinated_bounds_headroom_and_span_edit_fails(self):
        # max_track, headroom_hi and span moved together (all algebraic
        # identities preserved): the raw curve still disagrees on all three.
        vdd = float(self.cell("vdd_v"))
        old_max = float(self.cell("vout_max_track_v"))
        old_min = float(self.cell("vout_min_track_v"))
        new_max = old_max * 1.01
        self.fx.set_cell(self.RECORD, self.POINT, "vout_max_track_v", swing_post.serialize(new_max))
        self.fx.set_cell(self.RECORD, self.POINT, "headroom_hi_v", swing_post.serialize(vdd - new_max))
        self.fx.set_cell(self.RECORD, self.POINT, "swing_span_v", swing_post.serialize(new_max - old_min))
        errors = self.definition_error()
        for field in ("vout_max_track_v", "headroom_hi_v", "swing_span_v"):
            self.assertTrue(any(field in e and "recomputed from the pinned raw curves" in e for e in errors), (field, errors))
        self.assertTrue(any(self.entry("fine_csv")["path"] in e for e in errors), errors)

    def test_one_digit_beyond_serialization_fails(self):
        for field in ("vout_clip_high_v", "vout_clip_low_v", "vos_crossing_v",
                      "peak_inc_gain_v_v", "ivdd_center_a"):
            with self.subTest(field=field), self.fx.restore_csv(self.RECORD):
                cell = self.cell(field)
                bumped = format(float(cell) * 1.00001 + (1e-12 if float(cell) == 0 else 0), ".9g")
                self.fx.set_cell(self.RECORD, self.POINT, field, bumped)
                self.assert_error(f"point {self.POINT} fails definition check swing_raw_audit", field)

    def test_vcm_cell_disagreeing_with_netlist_fails(self):
        self.fx.set_cell(self.RECORD, self.POINT, "vcm_v", "0.61")
        errors = self.definition_error()
        self.assertTrue(any("vcm_v" in e and self.entry("fine_netlist")["path"] in e for e in errors), errors)

    def test_summary_claiming_pass_on_a_degenerate_curve_fails(self):
        # peak incremental gain squashed below the 10 V/V floor by rescaling
        # the output deviation: the recomputed measurement cannot pass, so the
        # summary's op_pass=1 cannot stand
        vcm = float(self.cell("vcm_v"))
        self.edit_raw("fine_csv", lambda ls: [
            " ".join([p[0], repr(vcm + (float(p[1]) - vcm) * 0.02)] + p[2:])
            for p in (l.split() for l in ls)])
        errors = self.definition_error()
        self.assertTrue(any("fine analysis failed: peak_gain_implausible" in e for e in errors), errors)

    # --- curve evidence -------------------------------------------------------

    def test_changed_curve_repinned_disagrees_with_summary(self):
        # compress the curve's output deviation around Vcm by 2%: the crossing
        # (and so the fine window centring) is preserved, the tracking bounds
        # are not -- a pure definition-check disagreement
        vcm = float(self.cell("vcm_v"))
        self.edit_raw("fine_csv", lambda ls: [
            " ".join([ls_part for ls_part in [p[0], repr(vcm + (float(p[1]) - vcm) * 0.98)] + p[2:]])
            for p in (l.split() for l in ls)])
        self.definition_error()

    def test_non_finite_and_malformed_samples_fail(self):
        for bad in (" 1.0e-02 nan 1.0e-02 -1.8e-05 ", " 1.0e-02 inf 1.0e-02 -1.8e-05 ",
                    " nan 0.5 nan -1.8e-05 ", " 1.0e-02 0.5 1.0e-02 -Infinity ",
                    " 1.0e-02 abc 1.0e-02 -1.8e-05 ", " 1.0e-02 0.5 "):
            with self.subTest(bad=bad), self.restore_raw("fine_csv"):
                self.edit_raw("fine_csv", lambda ls, bad=bad: ls[:5] + [bad] + ls[5:])
                errors = self.assert_error(f"point {self.POINT}: invalid swing curve")
                self.assertTrue(any(f"{self.entry('fine_csv')['path']}:6" in e for e in errors), errors)

    def test_scale_order_violations_fail(self):
        def swap(lines):
            return lines[:5] + [lines[6], lines[5]] + lines[7:]
        self.edit_raw("fine_csv", swap)
        self.assert_error(f"point {self.POINT}: invalid swing curve", "does not increase")

    def test_duplicate_scale_stamp_fails(self):
        self.edit_raw("fine_csv", lambda ls: ls[:5] + [ls[5]] + ls[5:])
        self.assert_error(f"point {self.POINT}: invalid swing curve", "does not increase")

    def test_truncated_curve_fails_on_the_declared_sample_count(self):
        self.edit_raw("fine_csv", lambda ls: ls[:-1])
        errors = self.assert_error("measurement configuration mismatch",
                                   "fine curve has 5000 samples; the rendered sweep declares 5001")
        self.assertTrue(any(self.entry("fine_netlist")["path"] in e for e in errors), errors)

    def test_mismatched_wrdata_scales_fail(self):
        def bad_scale(lines):
            out = []
            for i, line in enumerate(lines):
                if i == 5:
                    parts = line.split()
                    parts[2] = "9.9"
                    line = " ".join(parts)
                out.append(line)
            return out
        self.edit_raw("fine_csv", bad_scale)
        self.assert_error(f"point {self.POINT}: invalid swing curve", "mismatched wrdata scales")

    def test_no_coarse_crossing_fails(self):
        self.edit_raw("coarse_csv", lambda ls: [f"{l.split()[0]} 0.2" for l in ls])
        self.assert_error(f"point {self.POINT}: coarse curve {self.entry('coarse_csv')['path']} "
                          "has 0 Vout=Vcm crossings (expected exactly 1)")

    def test_multiple_coarse_crossings_fail(self):
        import math as _math

        def wiggle(lines):
            out = [lines[0]]
            for line in lines[1:]:
                vid = float(line.split()[0])
                out.append(f"{vid!r} {0.6 + 0.001 * _math.sin(2 * _math.pi * vid / 0.002)!r}")
            return out
        self.edit_raw("coarse_csv", wiggle)
        self.assert_error(f"point {self.POINT}: coarse curve {self.entry('coarse_csv')['path']}",
                          "Vout=Vcm crossings (expected exactly 1)")

    def test_fine_window_truncating_the_region_fails(self):
        # a synthetic fine curve whose 0.5x-peak region still qualifies at both
        # window edges: the audit must refuse it as a window artifact
        coarse, _, rc = self.recompute()
        vos9 = float(swing_post.serialize(coarse["vos"]))
        half = float(swing_post.CONFIG["fine_halfspan_v"])
        step = float(swing_post.CONFIG["fine_step_v"])
        vcm = rc["vcm_v"]

        def synth(lines):
            out = []
            n = swing_post.sweep_count(vos9 - half, vos9 + half, step)
            for k in range(n):
                vid = vos9 - half + k * step
                vout = vcm + 0.35 * math.tanh((vid - vos9) / 0.03)
                out.append(f"{vid!r} {vout!r} {vid!r} -1.0e-04")
            return out
        self.edit_raw("fine_csv", synth)
        errors = self.definition_error()
        self.assertTrue(any("fine analysis failed: linear_region_touches_window_edge" in e for e in errors), errors)

    # --- measurement configuration -------------------------------------------

    @in_place
    def test_selection_config_mismatch_is_refused(self):
        for field, value in (("coarse_step_v", "490e-6"), ("fine_halfspan_v", "20e-3"),
                             ("fine_step_v", "5e-6"), ("criterion_frac", "0.6"),
                             ("coarse_start_v", "-0.2")):
            with self.subTest(field=field):
                original = self.raw()["config"][field]
                try:
                    self.raw()["config"][field] = value
                    self.fx.save_selection()
                    with self.assertRaises(generate.SelectionError):
                        self.fx.build()
                finally:
                    self.raw()["config"][field] = original
                    self.fx.save_selection()

    @in_place
    def test_missing_config_is_refused(self):
        del self.raw()["config"]
        self.fx.save_selection()
        with self.assertRaises(generate.SelectionError):
            self.fx.build()

    def test_netlist_window_disagreeing_with_config_is_refused(self):
        self.edit_raw("coarse_netlist", lambda ls: [l.replace("500e-6", "490e-6") for l in ls])
        self.assert_error(f"point {self.POINT}: measurement configuration mismatch",
                          "step 0.00049 (netlist) != -0.1..0.1 step 0.0005 (pinned configuration)")

    def test_netlist_common_mode_not_mid_rail_is_refused(self):
        self.edit_raw("fine_netlist", lambda ls: [l.replace("Vcm cm 0 dc 0.6", "Vcm cm 0 dc 0.7") for l in ls])
        self.assert_error(f"point {self.POINT}: invalid rendered netlist", "is not VDD/2")

    def test_netlist_for_another_corner_section_is_refused(self):
        self.edit_raw("coarse_netlist", lambda ls: [l.replace('cornerMOSlv.lib" mos_tt', 'cornerMOSlv.lib" mos_ff') for l in ls])
        self.assert_error(f"point {self.POINT}: measurement configuration mismatch",
                          "cornerMOSlv.lib section mos_ff (netlist) != mos_tt (point id)")

    def test_netlist_writing_another_curve_is_refused(self):
        self.edit_raw("fine_netlist", lambda ls: [l.replace(f"{self.POINT}_fine.csv", "mos_tt_27C_1.32V_fine.csv") for l in ls])
        self.assert_error(f"point {self.POINT}: measurement configuration mismatch", "wrdata target")

    def test_netlist_window_off_the_coarse_crossing_is_refused(self):
        # shift the fine window +100 uV, dc line and Sweep comment together:
        # self-consistent, correctly sized, but no longer centred on the
        # coarse crossing recomputed from the pinned coarse curve
        import re as _re

        def shift(lines):
            out = []
            for line in lines:
                if line.startswith("dc Vid "):
                    _, _, s, e, st = line.split()
                    out.append(f"dc Vid {float(s) + 1e-4!r} {float(e) + 1e-4!r} {st}")
                elif line.startswith("* Sweep: Vid from "):
                    m = _re.match(r"\* Sweep: Vid from (\S+) V to (\S+) V, step (\S+) V$", line)
                    out.append(f"* Sweep: Vid from {float(m.group(1)) + 1e-4!r} V to "
                               f"{float(m.group(2)) + 1e-4!r} V, step {m.group(3)} V")
                else:
                    out.append(line)
            return out
        self.edit_raw("fine_netlist", shift)
        self.assert_error(f"point {self.POINT}: measurement configuration mismatch",
                          "is not the coarse crossing")

    def test_malformed_netlist_fails(self):
        self.edit_raw("coarse_netlist", lambda ls: [l for l in ls if not l.startswith("Vdd")])
        self.assert_error(f"point {self.POINT}: invalid rendered netlist")

    # --- the shared module and runner ------------------------------------------

    @no_fixture
    def test_runner_uses_the_shared_module_and_its_constants(self):
        runner = (REPO / "sim" / "output-swing" / "run_swing_sweep.sh").read_text(encoding="utf-8")
        self.assertIn("swing_post.py", runner)
        self.assertNotIn("def seg_gain(", runner)
        self.assertNotIn("def fail(", runner)
        for var, key in (("COARSE_START", "coarse_start_v"), ("COARSE_STOP", "coarse_stop_v"),
                         ("COARSE_STEP", "coarse_step_v"), ("FINE_HALFSPAN", "fine_halfspan_v"),
                         ("FINE_STEP", "fine_step_v"), ("CRITERION_FRAC", "criterion_frac")):
            self.assertIn(f'{var}="{swing_post.CONFIG[key]}"', runner)

    @in_place
    def test_cli_matches_the_committed_summary(self):
        row = next(r for r in common.read_csv_rows(self.fx.csv_path(self.RECORD))[1]
                   if r["point_id"] == self.POINT)
        coarse_csv = REPO / self.entry("coarse_csv")["path"]
        fine_csv = REPO / self.entry("fine_csv")["path"]
        out = subprocess.run(
            [sys.executable, "-I", str(REPO / "sim" / "output-swing" / "swing_post.py"),
             "coarse", str(coarse_csv), row["vcm_v"]], capture_output=True, text=True, check=True).stdout.split()
        vos, n_cross, clip_high, clip_low, plateau = out
        self.assertEqual(n_cross, "1")
        self.assertEqual([clip_high, clip_low], [row["vout_clip_high_v"], row["vout_clip_low_v"]])
        fields = subprocess.run(
            [sys.executable, "-I", str(REPO / "sim" / "output-swing" / "swing_post.py"),
             "fine", str(fine_csv), row["vdd_v"], row["vcm_v"], clip_high, clip_low, plateau, vos,
             row["av0_ac_record_db"], row["ivdd_ac_record_a"], row["vos_offset_record_v"], "0.5"],
            capture_output=True, text=True, check=True).stdout.split()
        expected_cols = ("op_pass", "vout_max_track_v", "vout_min_track_v", "headroom_hi_v",
                         "headroom_lo_v", "swing_span_v", "vout_clip_high_v", "vout_clip_low_v",
                         "vos_crossing_v", "vos_offset_record_v", "vos_delta_v", "peak_inc_gain_v_v",
                         "av0_ac_record_db", "av0_ratio", "ivdd_center_a", "ivdd_ac_record_a", "ivdd_ratio")
        self.assertEqual(fields, [row[c] for c in expected_cols])

    def test_cli_reports_a_bad_curve_with_no_stdout(self):
        bad = self.fx.root / "bad_coarse.csv"
        bad.write_text(" 0 nan \n 1e-3 0.5 \n", encoding="utf-8")
        res = subprocess.run([sys.executable, "-I", str(REPO / "sim" / "output-swing" / "swing_post.py"),
                              "coarse", str(bad), "0.6"], capture_output=True, text=True)
        self.assertEqual((res.returncode, res.stdout), (1, ""))
        self.assertIn("non-finite", res.stderr)


class SwingTwoPassRendering(unittest.TestCase):
    """Issue #541: a source that pins `swing_two_pass` -- exactly the three
    keys records.load_record writes for it -- gets the swing audit-rule
    paragraph and a provenance cell, as a `swing_raw` source does."""

    RECORD = "output-swing"
    OTHER = "input-noise"  # its own `noise_raw` cell yields to the added swing one
    TITLE = "Output-swing raw-evidence audit"
    PIN = "sha256:" + "ab" * 32

    @classmethod
    def setUpClass(cls):
        cls.committed = generate.build_content(REPO, SELECTION)

    def two_pass(self, status="verified", points=45):
        return {"status": status, "points": points, "pins_sha256": self.PIN}

    def sources(self):
        return json.loads(json.dumps(self.committed["sources"]))

    def render(self, sources):
        content = json.loads(json.dumps(self.committed))
        content["sources"] = sources
        return generate.render_markdown(generate.make_report(content, "20260101-000000-abcd", REPO))

    @staticmethod
    def row(md, record):
        return next(line for line in md.splitlines() if line.startswith(f"| {record} |"))

    def test_two_pass_only_source_renders_the_rule_and_a_provenance_cell(self):
        for status in ("verified", "error"):
            with self.subTest(status=status):
                sources = self.sources()
                src = sources[self.RECORD]
                src.pop("swing_raw", None)
                src["swing_two_pass"] = self.two_pass(status)
                md = self.render(sources)
                self.assertEqual(md.count(self.TITLE), 1)
                self.assertTrue(
                    self.row(md, self.RECORD).rstrip().endswith(
                        f"| 45 pinned coarse/fine pass-evidence pairs (`{self.PIN.split(':', 1)[-1][:12]}`, {status}) |"
                    ),
                    self.row(md, self.RECORD),
                )

    def test_a_second_swing_source_does_not_repeat_the_rule(self):
        sources = self.sources()
        sources[self.OTHER]["swing_two_pass"] = self.two_pass(points=1)
        md = self.render(sources)
        self.assertEqual(md.count(self.TITLE), 1)
        self.assertTrue(
            self.row(md, self.OTHER).rstrip().endswith(
                f"| 1 pinned coarse/fine pass-evidence pairs (`{self.PIN.split(':', 1)[-1][:12]}`, verified) |"
            ),
            self.row(md, self.OTHER),
        )

    def test_a_source_with_no_swing_evidence_omits_the_rule(self):
        sources = self.sources()
        src = sources[self.RECORD]
        src.pop("swing_raw", None)
        src.pop("swing_two_pass", None)
        md = self.render(sources)
        self.assertNotIn(self.TITLE, md)
        self.assertTrue(self.row(md, self.RECORD).rstrip().endswith("| — |"), self.row(md, self.RECORD))

    def test_rule_states_both_evidence_shapes(self):
        rule = self.committed["swing_audit_rule"]
        archived, two_pass = rule.split("`swing_two_pass`", 1)
        self.assertIn("one sha256-pinned coarse and one fine transfer-curve wrdata file", archived)
        self.assertIn("repeated or reversed sweep scales", archived)
        self.assertIn("mismatched wrdata scale columns", archived)
        self.assertIn("pass-evidence JSON", two_pass)
        self.assertIn("serialized coarse crossing +/- the configured half-span", two_pass)
        self.assertIn("agree on DUT, bench, simulator and PVT key", two_pass)
        self.assertIn("within half a step of the declared endpoints", two_pass)


SCHEMATIC_OPEN_LOOP = {
    "ac_sim": "sim/open-loop-ac/klt/records/20261016-161057-8caa272.ac.sim.json",
    "op_sim": "sim/open-loop-ac/klt/records/20261016-161057-8caa272.op.sim.json",
    "ac_req": "sim/open-loop-ac/klt/openloop_ac.request.json",
    "op_req": "sim/open-loop-ac/klt/openloop_op.request.json",
    "body": "sim/open-loop-ac/klt/tb_openloop_ac.body.spice",
}


def install_schematic_open_loop(fx, rid: str = "20261125-000000-abcdef0", engine_version: str = "47",
                                include_measurement: bool = False, dc_continuity: str | None = None,
                                dut_transform=None) -> dict:
    """Stage a schematic-OP open-loop record (the batch `klt sim` envelopes of
    sim/open-loop-ac/klt/, summarized by the bench's summarize_klt.py) in
    `fx.root`, with no dependency on open-loop-ac-floating-inn unless
    dc_continuity is set. `dut_transform` moves the fixture's design netlist:
    the record is then a run on that changed DUT."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("summarize_klt", REPO / "sim" / "open-loop-ac" / "summarize_klt.py")
    summarize_klt = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(summarize_klt)

    snap_rel = f"sim/open-loop-ac/netlist-snapshots/{rid}/opamp_core.spice"
    cdir_rel = f"sim/open-loop-ac/corners/{rid}"
    csv_rel = f"sim/open-loop-ac/records/{rid}.csv"
    md_rel = f"sim/open-loop-ac/records/{rid}.md"

    snap = fx.root / snap_rel
    snap.parent.mkdir(parents=True, exist_ok=True)
    dut_text = (fx.root / fx.selection["design_netlist"]).read_text(encoding="utf-8")
    if dut_transform is not None:
        dut_text = dut_transform(dut_text)
        (fx.root / fx.selection["design_netlist"]).write_text(dut_text, encoding="utf-8")
    snap.write_text(dut_text, encoding="utf-8")

    cdir = fx.root / cdir_rel
    cdir.mkdir(parents=True, exist_ok=True)
    for src_rel, dst_name in ((SCHEMATIC_OPEN_LOOP["ac_req"], "openloop_ac.request.json"),
                              (SCHEMATIC_OPEN_LOOP["op_req"], "openloop_op.request.json")):
        req = json.loads((REPO / src_rel).read_text(encoding="utf-8"))
        req.pop("_comment", None)
        req["netlist"] = "tb_openloop_ac.body.spice"
        (cdir / dst_name).write_text(json.dumps(req, indent=2) + "\n", encoding="utf-8")

    body_rel = f"{cdir_rel}/tb_openloop_ac.body.spice"
    body_text = (REPO / SCHEMATIC_OPEN_LOOP["body"]).read_text(encoding="utf-8").replace(
        ".include ../../../design/netlist/opamp_core.spice",
        f'.include "../../netlist-snapshots/{rid}/opamp_core.spice"',
    )
    body_path = fx.root / body_rel
    body_path.write_text(body_text, encoding="utf-8")
    body_sha = generate.sha256_file(body_path).split(":", 1)[1]
    snap_sha = generate.sha256_file(snap).split(":", 1)[1]

    for kind, src_rel in (("ac", SCHEMATIC_OPEN_LOOP["ac_sim"]), ("op", SCHEMATIC_OPEN_LOOP["op_sim"])):
        env = json.loads((REPO / src_rel).read_text(encoding="utf-8"))
        env["netlist"] = {"path": body_rel, "scope": "repo"}
        env["environment"]["engine_version"] = str(engine_version)
        env["environment"]["remote"]["worker_environment"]["simulator"]["version_banner"] = (
            f"******\n** ngspice-{engine_version} : Circuit level simulation program\n******\n"
        )
        env["environment"]["netlist_sha256"] = body_sha
        env["environment"]["netlist_closure"] = [
            {"path": body_rel, "scope": "repo", "sha256": body_sha},
            {"path": snap_rel, "scope": "repo", "sha256": snap_sha},
        ]
        (cdir / f"{kind}.envelope.json").write_text(json.dumps(env, indent=2) + "\n", encoding="utf-8")

    out_csv = fx.root / csv_rel
    out_md = fx.root / md_rel
    summarize_klt.main(rid, str(cdir), None, str(out_csv), str(out_md))

    inv_path = fx.root / fx.selection["inventory"]
    inv_path.write_text(
        inv_path.read_text(encoding="utf-8").replace(
            "sim/open-loop-ac/records/20261015-103057-895d555.csv", csv_rel
        ),
        encoding="utf-8",
    )

    files = {
        "ac": {"path": f"{cdir_rel}/ac.envelope.json", "sha256": generate.sha256_file(cdir / "ac.envelope.json")},
        "op": {"path": f"{cdir_rel}/op.envelope.json", "sha256": generate.sha256_file(cdir / "op.envelope.json")},
        "ac_request": {"path": f"{cdir_rel}/openloop_ac.request.json", "sha256": generate.sha256_file(cdir / "openloop_ac.request.json")},
        "op_request": {"path": f"{cdir_rel}/openloop_op.request.json", "sha256": generate.sha256_file(cdir / "openloop_op.request.json")},
        "bench_body": {"path": body_rel, "sha256": generate.sha256_file(body_path)},
    }
    if include_measurement:
        mpath = cdir / "measurement.json"
        files["measurement"] = {"path": f"{cdir_rel}/measurement.json", "sha256": generate.sha256_file(mpath)}
    klt_raw: dict = {"files": files}
    if dc_continuity is not None:
        klt_raw["dc_continuity"] = dc_continuity

    rec = fx.selection["records"]["open-loop-ac"]
    rec.update({
        "csv": csv_rel,
        "csv_sha256": generate.sha256_file(out_csv),
        "md": md_rel,
        "md_sha256": generate.sha256_file(out_md),
        "netlist_snapshot": snap_rel,
        "klt_raw": klt_raw,
    })
    fx.save_selection()
    return {"rid": rid, "cdir": cdir, "csv": out_csv, "md": out_md, "snap": snap}


class SchematicOpenLoopAndVersionPolicy(RawAuditCase):
    """Issue #500: schematic open-loop OP evidence derives directly from pinned
    AC/OP requests, bench, envelopes and matching DUT across all 45 corners
    (without floating-inn CSV), and simulator version policy reuses
    sim/tools/env_identity.py across both admission paths with run-internal
    agreement checks."""

    RECORD = "open-loop-ac"
    POINT = "mos_tt_27C_1.20V"
    KEEP_AUDIT = "keep_klt_audit"
    RAW_KEY = "klt_raw"

    SCHEMATIC_AC_SIM = SCHEMATIC_OPEN_LOOP["ac_sim"]
    SCHEMATIC_OP_SIM = SCHEMATIC_OPEN_LOOP["op_sim"]
    SCHEMATIC_AC_REQ = SCHEMATIC_OPEN_LOOP["ac_req"]
    SCHEMATIC_OP_REQ = SCHEMATIC_OPEN_LOOP["op_req"]
    SCHEMATIC_BODY = SCHEMATIC_OPEN_LOOP["body"]

    def install_schematic_run(self, rid: str = "20261125-000000-abcdef0", engine_version: str = "47",
                              include_measurement: bool = False, dc_continuity: str | None = None,
                              dut_transform=None) -> dict:
        return install_schematic_open_loop(self.fx, rid, engine_version, include_measurement, dc_continuity, dut_transform)

    def test_schematic_op_verifies_46_and_47_without_floating_inn_csv(self):
        for ver in ("46", "47"):
            with self.subTest(ver=ver):
                self.fresh()
                self.install_schematic_run(engine_version=ver)
                # Delete the floating-inn CSV bytes unless cmrr-mismatch reads them:
                # verify open-loop-ac itself has zero dependency on floating-inn by
                # loading open-loop-ac directly when floating-inn is absent from records.
                from records import load_record
                pdk = json.loads((self.fx.root / self.fx.selection["pdk_pin"]).read_text(encoding="utf-8"))
                env = {
                    "ngspice": pdk["osdi_toolchain"]["ngspice_actually_used"],
                    "pdk": f"{pdk['source']} {pdk['release_tag']}",
                    "pin": pdk,
                    "netlist_normalized_sha256": generate.normalized_netlist_hash(
                        self.fx.root / self.fx.selection["design_netlist"]
                    ),
                }
                only_openloop = {self.RECORD: self.fx.selection["records"][self.RECORD]}
                state = load_record(
                    self.fx.root, self.RECORD, only_openloop[self.RECORD],
                    self.fx.selection["grids"]["pvt45"], env, only_openloop
                )
                self.assertEqual(state["errors"], [])
                self.assertEqual(state["valid_ids"].__len__(), 45)
                self.assertEqual(state["source"]["ngspice"], f"ngspice-{ver}")

                # Full report also builds cleanly while cmrr-mismatch keeps its av0_join provenance.
                content = self.fx.build()
                self.assertEqual(self.errors(content), [])
                self.assertEqual(content["sources"][self.RECORD]["ngspice"], f"ngspice-{ver}")
                self.assertEqual(content["sources"]["cmrr-mismatch"]["samples"]["av0_join"], "open-loop-ac-floating-inn")
                rows = rows_by_id(content)
                for rid in ("dc_gain", "gbw", "phase_margin", "quiescent_current"):
                    self.assertEqual(rows[rid]["verdict"], "PASS", rid)

    def test_markdown_admission_path_accepts_46_and_47_and_rejects_below_floor_and_floor_absent_mismatch(self):
        rec = self.fx.selection["records"]["input-noise"]
        md = self.fx.root / rec["md"]
        orig = md.read_text(encoding="utf-8")

        for ver in ("ngspice-46", "ngspice-47"):
            md.write_text(orig.replace("ngspice-46", ver), encoding="utf-8")
            rec["md_sha256"] = generate.sha256_file(md)
            self.fx.save_selection()
            content = self.fx.build()
            self.assertEqual(self.errors(content), [])
            self.assertEqual(content["sources"]["input-noise"]["ngspice"], ver)

        md.write_text(orig.replace("ngspice-46", "ngspice-45"), encoding="utf-8")
        rec["md_sha256"] = generate.sha256_file(md)
        self.fx.save_selection()
        self.assert_error("input-noise", "ngspice-45", "floor ngspice-46")

        # Floor absent -> exact match against ngspice_actually_used (ngspice-46).
        pdk_path = self.fx.root / self.fx.selection["pdk_pin"]
        pdk = json.loads(pdk_path.read_text(encoding="utf-8"))
        del pdk["osdi_toolchain"]["ngspice_min_major"]
        pdk_path.write_text(json.dumps(pdk), encoding="utf-8")
        md.write_text(orig.replace("ngspice-46", "ngspice-47"), encoding="utf-8")
        rec["md_sha256"] = generate.sha256_file(md)
        self.fx.save_selection()
        self.assert_error("input-noise", "ngspice-47", "expected 'ngspice-46'")

    def test_conflicting_versions_within_one_run_are_rejected(self):
        # (a) summary md (46) vs sidecar (47) on a harness record
        rec = self.fx.selection["records"]["input-noise"]
        rid = Path(rec["csv"]).stem
        self.attach_sidecar("input-noise", self.make_sidecar(rid, "ngspice-47"))
        self.assert_error("input-noise", "ngspice-46", "ngspice-47")

        # (b) summary md (46) vs klt envelopes (47)
        self.fresh()
        info = self.install_schematic_run(engine_version="47")
        info["md"].write_text(
            info["md"].read_text(encoding="utf-8").replace("ngspice-47", "ngspice-46"), encoding="utf-8"
        )
        self.fx.selection["records"][self.RECORD]["md_sha256"] = generate.sha256_file(info["md"])
        self.fx.save_selection()
        self.assert_error("ngspice-46", "ngspice-47")

        # (c) sidecar (46) vs klt envelopes (47) when md omits version
        self.fresh()
        info = self.install_schematic_run(engine_version="47")
        info["md"].write_text(
            info["md"].read_text(encoding="utf-8").replace("ngspice-47", "batch-fleet"), encoding="utf-8"
        )
        self.fx.selection["records"][self.RECORD]["md_sha256"] = generate.sha256_file(info["md"])
        self.attach_sidecar(self.RECORD, self.make_sidecar(info["rid"], "ngspice-46"))
        self.assert_sidecar_envelope_mismatch(self.RECORD, "the pinned envelopes", "ngspice-46", "ngspice-47")

        # (d) envelope engine_version (47) vs worker banner (ngspice-46)
        self.fresh()
        self.install_schematic_run(engine_version="47")
        self.edit_json(
            "op",
            lambda d: d["environment"]["remote"]["worker_environment"]["simulator"].update(
                version_banner="******\n** ngspice-46 : Circuit level simulation program\n******\n"
            ),
        )
        self.assert_error("worker banner does not name ngspice-47")

        # (e) sidecar + md + envelopes all agreeing on 47 passes
        self.fresh()
        info = self.install_schematic_run(engine_version="47")
        self.attach_sidecar(self.RECORD, self.make_sidecar(info["rid"], "ngspice-47"))
        content = self.fx.build()
        self.assertEqual(self.errors(content), [])
        self.assertEqual(content["sources"][self.RECORD]["ngspice"], "ngspice-47")
        self.assertEqual(content["sources"][self.RECORD]["pdk_provenance"]["status"], "verified")

    def test_slew_klt_and_klt_raw_envelopes_must_agree_on_version(self):
        """Issue #511 merge control: a record pinning BOTH slew_klt (envelope 46)
        and klt_raw (envelopes 47) whose summary md names no version must be
        rejected -- the klt_raw block may not silently overwrite the version the
        slew block established in src["ngspice"]."""
        info = self.install_schematic_run(engine_version="47")
        info["md"].write_text(
            info["md"].read_text(encoding="utf-8").replace("ngspice-47", "batch-fleet"), encoding="utf-8"
        )
        rec = self.fx.selection["records"][self.RECORD]
        rec["md_sha256"] = generate.sha256_file(info["md"])
        pins = {}
        for kind, rel in SlewKltAudit.FILES.items():
            dst = self.fx.root / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(REPO / rel, dst)
            pins[kind] = {"path": rel, "sha256": generate.sha256_file(dst)}
        rec["slew_klt"] = {"files": pins}
        rec["definition_checks"] = [*rec.get("definition_checks", []), "slew_klt_audit"]
        self.fx.save_selection()
        errors = self.assert_error("but the pinned envelopes ran ngspice-47")
        self.assertTrue(any("names ngspice-46" in e for e in errors), errors)

    def test_agreeing_sub_floor_summary_and_envelopes_are_rejected_exactly_once(self):
        """Issue #523: the summary names ngspice-45 and the klt_raw envelopes
        agree (45, below the floor). The summary site admits-as-it-sets; the
        envelope carrier must not admit again on agreement, or the same policy
        error reaches the signoff report twice."""
        self.install_schematic_run(engine_version="45")
        self.assert_error("ran on ngspice-45", "floor ngspice-46")
        content = self.fx.build()
        hit_rows = 0
        for row in content["rows"]:
            rejected = [e for e in row["errors"] if "rejected by sim/pdk.json" in e]
            self.assertLessEqual(len(rejected), 1, (row.get("id"), rejected))
            hit_rows += bool(rejected)
        self.assertGreater(hit_rows, 0)
        self.assertEqual([e for e in content["errors"] if "rejected by sim/pdk.json" in e], [])

    @in_place
    def test_port_only_op_without_dc_continuity_is_rejected(self):
        del self.raw()["dc_continuity"]
        self.fx.save_selection()
        self.assert_error("vd1_dc_v")

    def test_bad_internal_node_op_is_rejected(self):
        for node, frac_name, bad_v in (
            ("vd1_dc_v", "op_vd1_rail_frac", 0.01),
            ("vd2_dc_v", "op_vd2_rail_frac", 1.19),
            ("vtail_dc_v", "op_vtail_rail_frac", 0.005),
        ):
            with self.subTest(node=node):
                self.fresh()
                self.install_schematic_run(engine_version="47")
                self.fx.set_cell(self.RECORD, self.POINT, node, f"{bad_v:.6g}")

                def rail_internal(d, n=node, fn=frac_name, v=bad_v):
                    self.set_value(d, n, v)
                    self.set_value(d, fn, v / 1.2, status="fail")
                    self.corner(d)["status"] = "fail"
                    d.update(status="fail", passed=44, failed=1)

                self.edit_json("op", rail_internal)
                errors = self.assert_error(f"point {self.POINT} fails definition check open_loop_klt_audit")
                self.assertTrue(any("operating point" in e for e in errors), errors)

    def test_tampered_internal_node_cell_or_fraction_is_rejected(self):
        self.install_schematic_run(engine_version="47")
        self.fx.set_cell(self.RECORD, self.POINT, "vibias_dc_v", "0.5")
        self.assert_error(f"point {self.POINT} fails definition check open_loop_klt_audit", "vibias_dc_v")

        self.fresh()
        self.install_schematic_run(engine_version="47")
        self.edit_json("op", lambda d: self.set_value(d, "op_vd1_rail_frac", 0.5))
        self.assert_error("op_vd1_rail_frac")

    def test_osdi_mismatch_between_envelopes_is_rejected(self):
        self.install_schematic_run(engine_version="47")
        self.edit_json("op", lambda d: d["environment"]["osdi_preload"][0].update(sha256="0" * 64))
        self.assert_error("OSDI")

        # Runner-resolved OSDI preload (klt >= 0.9 batch schema) and engine_build banner:
        self.fresh()
        self.install_schematic_run(engine_version="47")

        def to_runner_osdi(d):
            orig = d["environment"].pop("osdi_preload")
            d["environment"]["osdi_preload_runner_resolved"] = [
                {"entry": f"$PDK_ROOT/ihp-sg13g2/libs.tech/ngspice/osdi/{x['name']}", "index": i, "reason": "env_var", "sha256": x["sha256"]}
                for i, x in enumerate(orig)
            ]
            d["environment"]["engine_build"] = {"version_banner": "** ngspice-47 : Circuit level simulation program"}

        self.edit_json("ac", to_runner_osdi)
        self.edit_json("op", to_runner_osdi)
        self.assertEqual(self.errors(self.fx.build()), [])

        self.edit_json("op", lambda d: d["environment"]["engine_build"].update(version_banner="** ngspice-46 : mismatch"))
        self.assert_error("engine_build banner does not name ngspice-47")

    def test_changed_design_requires_new_run_and_rejects_stale_dut_or_stale_continuity(self):
        # 1. Changed design netlist with stale open-loop snapshot/envelopes -> rejected.
        self.install_schematic_run(engine_version="47")
        design = self.fx.root / self.fx.selection["design_netlist"]
        design.write_text(design.read_text(encoding="utf-8") + "\nRdummy vdd vss 1e9\n", encoding="utf-8")
        self.assert_error("open-loop-ac", "not the committed design netlist")

        # 2. Updated snapshot for changed design, but stale OP envelope closure -> rejected.
        self.fresh()
        info = self.install_schematic_run(engine_version="47")
        for p in (self.fx.root / self.fx.selection["design_netlist"], info["snap"]):
            p.write_text(p.read_text(encoding="utf-8") + "\nRdummy vdd vss 1e9\n", encoding="utf-8")
        self.assert_error("is not the selected netlist snapshot")

        # 3. Changed design with fresh schematic run for open-loop-ac, but dc_continuity
        #    pointing at an older circuit's record -> rejected.
        self.fresh()
        self.install_schematic_run(
            engine_version="47",
            dc_continuity="open-loop-ac-floating-inn",
            dut_transform=lambda t: t + "\nRdummy vdd vss 1e9\n",
        )
        self.assert_error("dc_continuity record open-loop-ac-floating-inn", "same circuit")

        # 4. Changed design with its own fresh schematic-OP run (no older dc_continuity):
        #    open-loop-ac derives its OP verdict and graded rows from the new run alone.
        self.fresh()
        self.install_schematic_run(
            engine_version="47",
            dut_transform=lambda t: t + "\nRdummy vdd vss 1e9\n",
        )
        from records import load_record
        pdk = json.loads((self.fx.root / self.fx.selection["pdk_pin"]).read_text(encoding="utf-8"))
        env = {
            "ngspice": pdk["osdi_toolchain"]["ngspice_actually_used"],
            "pdk": f"{pdk['source']} {pdk['release_tag']}",
            "pin": pdk,
            "netlist_normalized_sha256": generate.normalized_netlist_hash(
                self.fx.root / self.fx.selection["design_netlist"]
            ),
        }
        only_openloop = {self.RECORD: self.fx.selection["records"][self.RECORD]}
        state = load_record(
            self.fx.root, self.RECORD, only_openloop[self.RECORD],
            self.fx.selection["grids"]["pvt45"], env, only_openloop
        )
        self.assertEqual(state["errors"], [])
        self.assertEqual(len(state["valid_ids"]), 45)

    def test_two_configuration_continuity_comparison_is_preserved_at_10uv_and_10na(self):
        # Note: 20261016-161057-8caa272 ran on batch Linux x86_64 while
        # 20260910-221601-22feaba ran on macOS aarch64 (~0.5 mV cross-host solver
        # delta), so align the reference CSV's vout_dc_v / ivdd_total_a to the
        # schematic OP envelope first, then perturb by 5 uV / 11 uV and 5 nA / 11 nA.
        info = self.install_schematic_run(engine_version="47", dc_continuity="open-loop-ac-floating-inn")
        op_doc = json.loads((info["cdir"] / "op.envelope.json").read_text(encoding="utf-8"))
        op_by_pid = {
            f"{c['process']}_{int(c['temperature_c'])}C_{float(c['supply_v']['vdd']):.2f}V": {
                m["name"]: m["value"] for m in c["measurements"]
            }
            for c in op_doc["corners"]
        }
        header, rows = common.read_csv_rows(self.fx.csv_path("open-loop-ac-floating-inn"))
        for r in rows:
            vals = op_by_pid[r["point_id"]]
            r["vout_dc_v"] = f"{vals['vout_dc_v']:.9g}"
            r["ivdd_total_a"] = f"{vals['ivdd_total_a']:.9g}"
        cpath = self.fx.csv_path("open-loop-ac-floating-inn")
        cpath.write_text(
            ",".join(header) + "\n" + "\n".join(",".join(r[c] for c in header) for r in rows) + "\n",
            encoding="utf-8",
        )
        self.fx.selection["records"]["open-loop-ac-floating-inn"]["csv_sha256"] = generate.sha256_file(cpath)
        self.fx.save_selection()
        self.assertEqual(self.errors(self.fx.build()), [])

        base_vout = op_by_pid[self.POINT]["vout_dc_v"]
        base_ivdd = op_by_pid[self.POINT]["ivdd_total_a"]
        self.fx.set_cell("open-loop-ac-floating-inn", self.POINT, "vout_dc_v", f"{base_vout + 5e-6:.9g}")
        self.fx.set_cell("open-loop-ac-floating-inn", self.POINT, "ivdd_total_a", f"{base_ivdd + 5e-9:.9g}")
        self.assertEqual(self.errors(self.fx.build()), [])

        self.fx.set_cell("open-loop-ac-floating-inn", self.POINT, "vout_dc_v", f"{base_vout + 1.1e-5:.9g}")
        self.assert_error("Vout", "differs from the dc_continuity record")

        self.fx.set_cell("open-loop-ac-floating-inn", self.POINT, "vout_dc_v", f"{base_vout:.9g}")
        self.fx.set_cell("open-loop-ac-floating-inn", self.POINT, "ivdd_total_a", f"{base_ivdd + 1.1e-8:.9g}")
        self.assert_error("total VDD current", "differs from the dc_continuity record")

    def test_genuine_spec_limit_miss_in_envelope_grades_row_fail_not_error(self):
        self.install_schematic_run(engine_version="47")
        self.fx.set_cell(self.RECORD, self.POINT, "av0_db", "35")

        def miss_av0(d):
            self.set_value(d, "av0_db", 35.0, status="fail")
            self.corner(d)["status"] = "fail"
            d.update(status="fail", passed=44, failed=1)

        self.edit_json("ac", miss_av0)
        content = self.fx.build()
        self.assertEqual(self.errors(content), [])
        row = rows_by_id(content)["dc_gain"]
        self.assertEqual(row["verdict"], "FAIL")
        self.assertEqual(row["violating_points"], [self.POINT])


class ChangedDutBatchSelection(RawAuditCase):
    """Issue #497 acceptance: with a DUT hash different from the committed
    one, the six deterministic records are all selected from batch-form
    evidence and the audit passes with no errors. The netlist move is the
    fixture's: the measurements stay, and every snapshot and every envelope's
    recorded DUT hash follows the new netlist as a re-run would make them.
    The statistical rows keep the declared historical path (DR-0015), and the
    CMRR/PSRR harness control stays on the superseded netlist, because a
    dispatch worker cannot run a new one."""

    SUPPORTS_IN_PLACE = False
    RECORD = "cmrr-psrr"
    KEEP_AUDIT = "keep_cmrr_psrr_audit"
    RAW_KEY = "cmrr_psrr_klt"
    DEFINITION_CHECK = "cmrr_psrr_klt_audit"
    POINT = "mos_tt_27C_1.20V"
    CONTROL = "cmrr-psrr-harness"
    DETERMINISTIC = ("open-loop-ac", "slew-rate", "input-noise", "output-swing", "input-offset", "cmrr-psrr")
    # record -> (population, nested block or None) whose status must be verified
    POPULATIONS = {
        "open-loop-ac": ("klt_raw", None), "slew-rate": ("slew_klt", None), "input-noise": ("noise_raw", "batch"),
        "output-swing": ("swing_two_pass", None), "input-offset": ("offset_klt_raw", None),
        "cmrr-psrr": ("cmrr_psrr_klt", None),
    }
    # record -> the envelope kinds whose recorded DUT hash must follow its snapshot
    ENVELOPES = {
        "slew-rate": ("slew_klt", None, ("envelope",)),
        "input-noise": ("noise_raw", "batch", ("envelope",)),
        "input-offset": ("offset_klt_raw", None, ("null", "cl")),
        "cmrr-psrr": ("cmrr_psrr_klt", None, ("cmrr_envelope", "psrr_envelope")),
    }
    GRADED = ("dc_gain", "gbw", "phase_margin", "slew_rate", "input_noise", "offset_systematic",
              "cmrr_systematic", "psrr", "swing_headroom_vdd", "swing_headroom_vss", "swing_span",
              "quiescent_current")
    MOVED_SNAPSHOT = "sim/cmrr-psrr/netlist-snapshots/moved-dut/opamp_core.spice"

    def setUp(self) -> None:
        super().setUp()
        self.fx.select_offset_batch_record()
        self.fx.select_noise_batch_record()
        self.slew_entry = stage_slew_batch_record(self.fx.root, self.fx.root / "staging")
        self.fx.selection["records"]["slew-rate"] = self.slew_entry
        self.fx.save_selection()
        repoint_inventory(self.fx.root, SLEW_HARNESS_CSV, self.slew_entry["csv"])
        self.lumped = generate.normalized_netlist_hash(self.fx.root / self.fx.selection["design_netlist"])

    def row(self, rid: str) -> dict:
        return next(r for r in self.fx.selection["rows"] if r["id"] == rid)

    def pins(self, key: str) -> dict:
        population, nested, _ = self.ENVELOPES[key]
        obj = self.fx.selection["records"][key][population]
        return obj[nested]["files"] if nested else obj["files"]

    def envelopes_ran(self, key: str) -> None:
        """Move each envelope's recorded DUT hash to its record's selected
        snapshot (the measurements stay)."""
        want = generate.sha256_file(self.fx.root / self.fx.selection["records"][key]["netlist_snapshot"]).removeprefix("sha256:")
        for kind in self.ENVELOPES[key][2]:
            pin = self.pins(key)[kind]
            path = self.fx.root / pin["path"]
            doc = json.loads(path.read_text(encoding="utf-8"))
            dut = [e for e in doc["environment"]["netlist_closure"] if Path(e["path"]).name == "opamp_core.spice"]
            self.assertEqual(len(dut), 1, (key, kind))
            dut[0]["sha256"] = want
            path.write_text(json.dumps(doc), encoding="utf-8")
            pin["sha256"] = generate.sha256_file(path)
        self.fx.save_selection()

    def move_design_netlist(self) -> None:
        fx, recs = self.fx, self.fx.selection["records"]
        # the open-loop record: the batch envelopes of sim/open-loop-ac/klt/,
        # summarized on the changed DUT (which moves the design netlist)
        install_schematic_open_loop(fx, dut_transform=lambda text: text + "\nRdummy vdd vss 1e9\n")
        moved = (fx.root / fx.selection["design_netlist"]).read_text(encoding="utf-8")
        self.assertNotEqual(generate.normalized_netlist_hash(fx.root / fx.selection["design_netlist"]), self.lumped)
        # the CMRR/PSRR batch record gets a snapshot of its own: the committed
        # entry shares the harness control's path, which must stay superseded
        recs["cmrr-psrr"]["netlist_snapshot"] = self.MOVED_SNAPSHOT
        for key, rec in recs.items():
            if key in (*HISTORICAL_RECORDS, self.CONTROL, "open-loop-ac"):
                continue
            snap = fx.root / rec["netlist_snapshot"]
            snap.parent.mkdir(parents=True, exist_ok=True)
            snap.write_text(moved, encoding="utf-8")
        for key in self.ENVELOPES:
            self.envelopes_ran(key)
        for key in HISTORICAL_RECORDS:
            recs[key]["historical"] = {"netlist_normalized_sha256": self.lumped, "superseded_by": DR_0015}
        for rid in HISTORICAL_ROWS:
            self.row(rid)["historical"] = {"netlist_normalized_sha256": self.lumped, "superseded_by": DR_0015,
                                           "release_condition": RELEASE}
        recs[self.CONTROL]["historical"] = {"netlist_normalized_sha256": self.lumped, "superseded_by": DR_0015}
        # output swing from batch two-pass evidence, synthesized on the changed DUT
        snap_rel = f"sim/output-swing/netlist-snapshots/{SWING_SYNTH_RID}/opamp_core.spice"
        (fx.root / snap_rel).parent.mkdir(parents=True, exist_ok=True)
        (fx.root / snap_rel).write_text(moved, encoding="utf-8")
        recs["output-swing"] = stage_swing_two_pass_record(
            fx.root, SWING_SYNTH_RID, records.expected_points(fx.selection["grids"]["pvt45"]),
            generate.sha256_file(fx.root / snap_rel).removeprefix("sha256:"), "ngspice-47", snap_rel)
        repoint_inventory(fx.root, SWING_HARNESS_CSV, recs["output-swing"]["csv"])
        fx.save_selection()

    def population(self, content: dict, key: str) -> dict:
        population, nested = self.POPULATIONS[key]
        src = content["sources"][key][population]
        return src[nested] if nested else src

    # --- the acceptance -------------------------------------------------------------

    def test_all_six_deterministic_records_from_batch_evidence_audit_with_no_errors(self):
        self.move_design_netlist()
        content = self.fx.build()
        self.assertEqual(self.errors(content), [])
        self.assertNotEqual(content["overall"]["verdict"], "ERROR")
        self.assertNotEqual(content["environment"]["design_netlist_normalized_sha256"], self.lumped)
        for key in self.DETERMINISTIC:
            self.assertEqual(self.population(content, key)["status"], "verified", key)
            self.assertEqual(content["sources"][key]["valid_points"], 45, key)
        rows = rows_by_id(content)
        for rid in self.GRADED:
            self.assertNotEqual(rows[rid]["verdict"], "ERROR", rid)
            self.assertTrue(rows[rid]["coverage"]["complete"], rid)
        for rid in HISTORICAL_ROWS:
            self.assertEqual(rows[rid]["verdict"], "UNVERIFIED", rid)
        self.assertEqual(rows["slew_rate"]["source"]["csv"], self.slew_entry["csv"])
        self.assertEqual(rows["offset_systematic"]["source"]["csv"], OFFSET_BATCH_FILES["csv"])
        self.assertEqual(rows["input_noise"]["source"]["csv"], NOISE_BATCH_FILES["csv"])
        # the genuine literal bound misses stay visible as FAIL rows, never errors
        self.assertEqual((rows["offset_systematic"]["verdict"], rows["input_noise"]["verdict"]), ("FAIL", "FAIL"))
        # each audit rule is rendered once, not repeated (PR #714 review)
        md = generate.render_markdown(generate.make_report(content, None, self.fx.root))
        for name in ("slew_klt_audit_rule", "noise_klt_audit_rule"):
            self.assertEqual(md.count(content[name]), 1, name)

    def test_committed_selection_is_the_batch_form_state_and_reproduces(self):
        """Since #237 the committed selection is itself the changed-DUT state
        this suite builds in a fixture: the newest committed report reproduces
        byte for byte from batch-form records, with every join named."""
        with contextlib.redirect_stdout(io.StringIO()) as out:
            rc = generate.check(REPO, SELECTION, None)
        self.assertEqual(rc, 0, out.getvalue())
        committed = generate.build_content(REPO, SELECTION)
        self.assertEqual(committed["sources"]["cmrr-psrr"]["cmrr_psrr_klt"]["control_same_dut"], False)
        self.assertEqual(committed["sources"]["input-noise"]["noise_raw"]["batch"]["op_join"]["record"], "open-loop-ac")
        self.assertIn("slew_klt", committed["sources"]["slew-rate"])
        self.assertEqual(committed["errors"], [])

    # --- CMRR/PSRR: the control of another circuit (issue #497, item 3) -----------

    def test_control_of_another_circuit_is_admitted_and_the_lost_coverage_is_stated(self):
        self.move_design_netlist()
        content = self.fx.build()
        self.assertEqual(self.errors(content), [])
        audit = content["sources"][self.RECORD][self.RAW_KEY]
        self.assertEqual((audit["control"], audit["control_same_dut"]), (self.CONTROL, False))
        self.assertIn("its Acm0 is not this DUT's and is not compared", audit["control_note"])
        self.assertIn("the same-DUT Acm0 regression check", audit["control_note"])
        self.assertIn("Still checked", audit["control_note"])
        self.assertEqual(content["sources"][self.CONTROL]["historical"]["netlist_normalized_sha256"], self.lumped)
        md = generate.render_markdown(generate.make_report(content, None, self.fx.root))
        self.assertIn(f"- Control `{self.CONTROL}`: the harness control simulated another netlist", md)
        self.assertIn("Historical (superseded) evidence, record `cmrr-psrr-harness`", md)
        self.assertIn("It is joined by cmrr-psrr:cmrr_psrr_klt.control.", md)
        self.assertEqual((rows_by_id(content)["psrr"]["verdict"], rows_by_id(content)["cmrr_systematic"]["verdict"]),
                         ("PASS", "PASS"))

    def test_the_control_s_stimulus_and_plateau_guards_are_still_checked_without_the_acm0_comparison(self):
        self.move_design_netlist()
        bench = REPO / "sim/cmrr-psrr/klt"
        with mock.patch.object(sys, "path", [*sys.path, str(bench)]):
            from stimulus_fixtures import halve_stimulus

        pins = self.pins(self.RECORD)
        envelope = self.fx.root / pins["cmrr_envelope"]["path"]
        halve_stimulus(self.fx.root, envelope, "Vinp")
        for kind in ("cmrr_body", "cmrr_envelope"):
            pins[kind]["sha256"] = generate.sha256_file(self.fx.root / pins[kind]["path"])
        # the summary follows the replayed envelope: nothing is left but the stimulus check to refuse it
        cells = {}
        for corner in json.loads(envelope.read_bytes())["corners"]:
            pid = f"{corner['process']}_{corner['temperature_c']}C_{corner['supply_v']['vdd']:.2f}V"
            cells[pid] = {m["name"]: m["value"] for m in corner["measurements"]}

        def replay(lines):
            columns = lines[0].split(",")
            yield lines[0]
            for line in lines[1:]:
                row = line.split(",")
                for name, value in cells[row[0]].items():
                    row[columns.index(name)] = format(value, ".9g")
                yield ",".join(row)

        self.fx.rewrite_csv(self.RECORD, replay)
        errors = self.assert_error("CMRR body: Vinp must have unit AC magnitude")
        self.assertFalse(any("regression control" in e for e in errors), errors)

    def test_a_control_declared_historical_on_the_same_circuit_is_still_refused_at_the_join(self):
        self.move_design_netlist()
        control = self.fx.selection["records"][self.CONTROL]
        (self.fx.root / control["netlist_snapshot"]).write_bytes(
            (self.fx.root / self.fx.selection["design_netlist"]).read_bytes())
        self.fx.save_selection()
        self.assert_error(f"cmrr_psrr_klt.control names record {self.CONTROL!r}, which is historical evidence")

    def test_control_csv_pin_still_binds_when_its_acm0_is_not_compared(self):
        self.move_design_netlist()
        path = self.fx.root / self.fx.selection["records"][self.CONTROL]["csv"]
        path.write_text(path.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        self.assert_error("control record", "does not match its selection pin")

    def test_control_snapshot_missing_is_an_error(self):
        self.move_design_netlist()
        (self.fx.root / self.fx.selection["records"][self.CONTROL]["netlist_snapshot"]).unlink()
        self.assert_error(f"control record {self.CONTROL!r}: netlist_snapshot", "is missing")

    # --- negative controls on the moved fixture ---------------------------------------

    def test_a_batch_record_left_on_the_old_netlist_is_refused(self):
        self.move_design_netlist()
        rec = self.fx.selection["records"]["input-offset"]
        (self.fx.root / rec["netlist_snapshot"]).write_bytes(
            (REPO / "design/netlist/opamp_core.spice").read_bytes())
        self.assert_error(f"simulated netlist {rec['netlist_snapshot']} is not the committed design netlist",
                          "this record characterizes a different circuit")

    def test_stale_dut_hash_in_a_moved_envelope_is_refused_naming_the_record(self):
        self.move_design_netlist()
        for key, fragment in (("slew-rate", "slew klt evidence"), ("input-offset", "offset klt raw evidence"),
                              ("input-noise", "noise klt evidence"), ("cmrr-psrr", "cmrr-psrr klt evidence")):
            kind = self.ENVELOPES[key][2][0]
            pin = self.pins(key)[kind]
            path, original = self.fx.root / pin["path"], (self.fx.root / pin["path"]).read_bytes()
            doc = json.loads(original)
            next(e for e in doc["environment"]["netlist_closure"] if Path(e["path"]).name == "opamp_core.spice")["sha256"] = "0" * 64
            path.write_text(json.dumps(doc), encoding="utf-8")
            pin["sha256"] = generate.sha256_file(path)
            self.fx.save_selection()
            with self.subTest(record=key):
                self.assert_error(f"record {key}: {fragment}", "is not the selected netlist snapshot")
            path.write_bytes(original)
            pin["sha256"] = generate.sha256_file(path)
            self.fx.save_selection()

    def test_missing_corner_in_a_moved_envelope_is_refused_naming_the_point(self):
        self.move_design_netlist()
        pin = self.pins("input-offset")["cl"]
        path = self.fx.root / pin["path"]
        doc = json.loads(path.read_text(encoding="utf-8"))
        doc["corners"] = [c for c in doc["corners"] if f"{c['process']}_{c['temperature_c']}C_{c['supply_v']['vdd']:.2f}V" != self.POINT]
        path.write_text(json.dumps(doc), encoding="utf-8")
        pin["sha256"] = generate.sha256_file(path)
        self.fx.save_selection()
        self.assert_error(f"no corner for point {self.POINT}")

    def test_tampered_summary_cell_of_a_moved_record_is_refused_by_its_audit(self):
        self.move_design_netlist()
        for key, column, check in (("slew-rate", "sr_worst_v_per_us", "slew_worse_edge"),
                                   ("input-offset", "vos_null_v", "offset_magnitude"),
                                   ("cmrr-psrr", "psrr_db", "cmrr_psrr_klt_audit")):
            with self.subTest(record=key), self.fx.restore_csv(key):
                self.fx.set_cell(key, self.POINT, column, "9.5" if column != "vos_null_v" else "0.0095")
                self.assert_error(f"point {self.POINT} fails definition check {check}")

    def test_swing_pass_evidence_of_another_dut_is_refused_naming_the_point(self):
        self.move_design_netlist()
        files = self.fx.selection["records"]["output-swing"]["swing_two_pass"]["files"]
        for kind in ("coarse", "fine"):  # a matching pair of another DUT: only the selected-snapshot binding refuses it
            pin = files[self.POINT][kind]
            path = self.fx.root / pin["path"]
            doc = json.loads(path.read_text(encoding="utf-8"))
            doc["dut_sha256"] = "0" * 64
            path.write_text(json.dumps(doc), encoding="utf-8")
            pin["sha256"] = generate.sha256_file(path)
        self.fx.save_selection()
        self.assert_error(f"point {self.POINT}: simulated DUT differs from the selected snapshot")

    def test_operating_point_source_left_on_the_old_netlist_is_refused(self):
        self.move_design_netlist()
        rec = self.fx.selection["records"]["slew-rate"]
        (self.fx.root / rec["netlist_snapshot"]).write_bytes((REPO / "design/netlist/opamp_core.spice").read_bytes())
        self.assert_error(f"operating-point source {NOISE_OP_SOURCE!r} simulated a different DUT", "never joined silently")


# ---------------------------------------------------------------------------
# issue #497: the batch slew-rate record writer, and a changed DUT whose six
# deterministic records are all selected from batch-form evidence.

# The committed same-DUT slew envelope (issue #501): the input the bench's
# record writer (sim/slew-rate/slew_post.py write-record) mints a summary
# record from in the fixtures below.
SLEW_BATCH_RID = "20261015-063443-80878d7"
SLEW_HARNESS_CSV = "sim/slew-rate/records/20260918-210216-90844d2.csv"
SLEW_REQUEST = "sim/slew-rate/klt/slew.request.json"
SLEW_BODY = "sim/slew-rate/klt/tb_slew.body.spice"
SWING_HARNESS_CSV = "sim/output-swing/records/20260921-151759-707b34c.csv"
# A synthetic two-pass output-swing record (issue #503 shape): the id names
# it as a fixture, never a run.
SWING_SYNTH_RID = "20260101-000000-synth01"


def stage_slew_batch_record(root: Path, staging: Path, rid: str = SLEW_BATCH_RID) -> dict:
    """Run the bench's record writer on the committed same-DUT envelope and
    install what it stages -- the CSV, the Markdown twin, the DUT snapshot and
    the selection entry, plus the pinned envelope, request and bench body --
    under `root` at the repo paths the entry names. Returns the entry."""

    class Args:
        pass

    a = Args()
    # the writer checks the envelope's DUT against repo_root's design netlist,
    # so it runs against `root` (the archived tree's netlist), not REPO
    for rel in (f"sim/slew-rate/klt/records/{rid}.sim.json", SLEW_REQUEST, SLEW_BODY):
        dst = root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(REPO / rel, dst)
    a.rid, a.repo_root, a.out_dir, a.harness_id = rid, root, staging / rid, "20260918-210216-90844d2"
    a.envelope = root / f"sim/slew-rate/klt/records/{rid}.sim.json"
    a.request, a.body = root / SLEW_REQUEST, root / SLEW_BODY
    out = slew_post.write_record(a)
    entry = json.loads((out / f"{rid}.record.json").read_text(encoding="utf-8"))["record"]
    for rel, staged in ((entry["csv"], f"{rid}.csv"), (entry["md"], f"{rid}.md"),
                        (entry["netlist_snapshot"], "opamp_core.spice")):
        dst = root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(out / staged, dst)
    for pin in entry["slew_klt"]["files"].values():
        dst = root / pin["path"]
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(REPO / pin["path"], dst)
    return entry


def repoint_inventory(root: Path, old_csv: str, new_csv: str) -> None:
    """The item 9 inventory must name the record the item 8 rows select."""
    inv = root / "signoff" / "evidence" / "testbenches.txt"
    inv.write_text(inv.read_text(encoding="utf-8").replace(old_csv, new_csv), encoding="utf-8")


def stage_swing_two_pass_record(root: Path, rid: str, expected: list, dut_sha: str, simulator: str,
                                snapshot_rel: str) -> dict:
    """A batch two-pass output-swing record (issue #503) with SYNTHETIC
    transfer curves -- fixture mechanics, not evidence about any circuit: per
    grid point one coarse and one fine pass-evidence JSON (the tanh shape of
    sim/output-swing/klt/test_two_pass.py, centred on the point's own VDD/2
    and scaled to its supply), the audited summary cells two_pass.audit_pair
    derives from them, and a Markdown twin naming the simulator and the load."""
    sys.path.insert(0, str(REPO / "sim" / "output-swing" / "klt"))
    import test_two_pass as TP  # noqa: E402  (a module: its TestCase classes are not re-collected)
    import paths as char_paths  # noqa: E402

    T = char_paths.swing_two_pass
    cs, ce, cstep = (float(swing_post.CONFIG[k]) for k in ("coarse_start_v", "coarse_stop_v", "coarse_step_v"))
    fstep = float(swing_post.CONFIG["fine_step_v"])

    def grid(start, stop, step):
        return [start + i * step for i in range(swing_post.sweep_count(start, stop, step))]

    files, lines = {}, ["point_id,corner,temp_c,vdd_v,vcm_v,op_pass," + ",".join(swing_post.AUDIT_FIELDS[3:])]
    for pid, v in expected:
        vdd, vcm = float(v["vdd"]), float(v["vdd"]) / 2

        def curve(x, vcm=vcm, vdd=vdd):
            return vcm + 0.375 * vdd * math.tanh((x - 0.003) / 0.015)

        cvid, cvout = grid(cs, ce, cstep), None
        cvout = [curve(x) for x in cvid]
        start, stop, _ = T.fine_window(cvid, cvout, vcm)
        fvid = grid(start, stop, fstep)
        ident = dict(dut_sha256=dut_sha, bench_sha256=T.BENCH_2PF_SHA256, simulator=simulator,
                     process=v["corner"], temp_c=float(v["temp"]), vdd_v=vdd, vcm_v=vcm, pid=pid, **TP.FIXTURE_WORKER)
        coarse = dict(ident, start=cs, stop=ce, step=cstep, vid=cvid, vout=cvout)
        fine = dict(ident, start=start, stop=stop, step=fstep, vid=fvid, vout=[curve(x) for x in fvid],
                    ivdd=[-12e-6] * len(fvid))
        fields = T.audit_pair(pid, coarse, fine)["fields"]
        files[pid] = {}
        for kind, doc in (("coarse", coarse), ("fine", fine)):
            rel = f"sim/.evidence-scratch/swing-{rid}/{pid}_{kind}.json"
            path = root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(doc), encoding="utf-8")
            files[pid][kind] = {"path": rel, "sha256": generate.sha256_file(path)}
        lines.append(",".join([pid, v["corner"], v["temp"], v["vdd"], *(fields[k] for k in swing_post.AUDIT_FIELDS[1:])]))
    csv_rel, md_rel = f"sim/output-swing/records/{rid}.csv", f"sim/output-swing/records/{rid}.md"
    for rel in (csv_rel, md_rel, snapshot_rel):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
    (root / csv_rel).write_text("\n".join(lines) + "\n", encoding="utf-8")
    (root / md_rel).write_text(
        f"# output-swing batch two-pass record {rid} (SYNTHETIC fixture)\n\n"
        f"Fixture of signoff/characterization/test_generate.py: synthetic pass evidence for the\n"
        f"batch two-pass shape (issue #503), into `CL = 2e-12 F` [DR-1], on {simulator}.\n",
        encoding="utf-8")
    return {
        "csv": csv_rel, "csv_sha256": generate.sha256_file(root / csv_rel),
        "md": md_rel, "md_sha256": generate.sha256_file(root / md_rel),
        "netlist_snapshot": snapshot_rel,
        "grid": "pvt45", "valid_when": [["op_pass", "==", "1"]], "definition_checks": ["swing_raw_audit"],
        "swing_two_pass": {"files": files},
    }


# ---------------------------------------------------------------------------
# issue #237: the input-cmr batch record -- the bench's record writer
# (sim/input-cmr/klt/record.py) and the signoff audit of the pinned envelope.

# The committed first grid record (PR #680): the batch `klt sim` envelope of
# sim/input-cmr/klt/ over the 45 points, measured on the lumped DUT with the
# deck as of dc08f5e7. The fixtures below rebind its netlist closure to the
# committed deck and DUT (the measurements stay), as a re-run on the committed
# netlist would record them.
ICMR_BATCH_RID = "20261224-225039-47ee3d29"  # the committed record of the drawn netlist (#237)
ICMR_HARNESS_CSV = "sim/input-cmr/records/20260921-174405-65f5fb4.csv"
ICMR_BATCH_FILES = {
    "envelope": f"sim/input-cmr/klt/records/{ICMR_BATCH_RID}.sim.json",
    "request": "sim/input-cmr/klt/icmr.request.json",
    "bench_body": "sim/input-cmr/klt/tb_cmr.body.spice",
    "regression_reference": "sim/input-cmr/klt/records/20261215-040944-10113ba8.compare.json",
}


def stage_icmr_batch_record(root: Path, staging: Path) -> dict:
    """Run the bench's record writer on the committed grid envelope and install
    what it stages -- the CSV, the Markdown twin, the DUT snapshot and the
    selection entry, plus the pinned envelope, request, bench body and
    regression reference -- under `root` at the repo paths the entry names.
    Returns the entry."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("icmr_record", REPO / "sim" / "input-cmr" / "klt" / "record.py")
    record = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(record)

    class Args:
        pass

    a = Args()
    a.rid, a.repo_root, a.out_dir, a.harness_id = ICMR_BATCH_RID, root, staging / ICMR_BATCH_RID, "20260921-174405-65f5fb4"
    a.request, a.body = root / ICMR_BATCH_FILES["request"], root / ICMR_BATCH_FILES["bench_body"]
    for rel in ICMR_BATCH_FILES.values():
        dst = root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(REPO / rel, dst)
    a.envelope = root / ICMR_BATCH_FILES["envelope"]
    envelope = json.loads(a.envelope.read_text(encoding="utf-8"))
    body_sha = generate.sha256_file(a.body).removeprefix("sha256:")
    dut_sha = generate.sha256_file(root / "design/netlist/opamp_core.spice").removeprefix("sha256:")
    for entry in envelope["environment"]["netlist_closure"]:
        entry["sha256"] = body_sha if entry["path"] == ICMR_BATCH_FILES["bench_body"] else dut_sha
    envelope["environment"]["netlist_sha256"] = body_sha
    a.envelope.write_text(json.dumps(envelope), encoding="utf-8")
    out = record.write_record(a)
    entry = json.loads((out / f"{ICMR_BATCH_RID}.record.json").read_text(encoding="utf-8"))["record"]
    for rel, staged in ((entry["csv"], f"{ICMR_BATCH_RID}.csv"), (entry["md"], f"{ICMR_BATCH_RID}.md"),
                        (entry["netlist_snapshot"], "opamp_core.spice")):
        dst = root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(out / staged, dst)
    return entry


class IcmrKltAudit(KltEnvelopeAuditControlMixin, RawAuditCase):
    """Issue #237: the input-cmr batch record audited against the hash-pinned
    batch `klt sim` envelope (definition check icmr_klt_audit). The committed
    selection pins the local harness CSV; these tests select the record the
    bench's own writer stages from the committed grid envelope in a fixture
    copy."""

    SUPPORTS_IN_PLACE = False  # The batch setup replaces the selected input-cmr record.
    RECORD = "input-cmr"
    POINT = "mos_tt_27C_1.20V"
    RAW_KEY = "icmr_klt"
    DEFINITION_CHECK = "icmr_klt_audit"
    REQUIRED_ARTIFACT_KINDS = ALL_ARTIFACT_KINDS = common.ICMR_KLT_KINDS
    ENVELOPE_KINDS = ("envelope",)
    BENCH_BODY_KINDS = ("bench_body",)
    MISSING_ARTIFACT_LABEL = "batch input-cmr artifact"
    EXPECTED_NGSPICE_VERSION = 47
    NON_AUDIT_CHECKS = ()
    LEGACY = False  # the committed batch record of the drawn netlist (#237)

    def setUp(self) -> None:
        super().setUp()
        if self.fx is None:
            return
        self.stage()

    def fresh(self) -> None:
        super().fresh()
        self.stage()

    def stage(self) -> dict:
        entry = stage_icmr_batch_record(self.fx.root, self.fx.root / "staging")
        self.fx.selection["records"][self.RECORD] = entry
        self.fx.save_selection()
        repoint_inventory(self.fx.root, ICMR_HARNESS_CSV, entry["csv"])
        return entry

    def rebind_body(self, doc: dict) -> None:
        """Let the envelope claim the bench body as it now stands on disk."""
        body_sha = generate.sha256_file(self.rawfile("bench_body")).removeprefix("sha256:")
        for entry in doc["environment"]["netlist_closure"]:
            if entry["path"] == self.raw()["files"]["bench_body"]["path"]:
                entry["sha256"] = body_sha
        doc["environment"]["netlist_sha256"] = body_sha

    # --- the acceptance ---------------------------------------------------------

    def test_writer_record_is_accepted_and_the_rows_stay_measured(self):
        content = self.fx.build()
        self.assertEqual(self.errors(content), [])
        audit = content["sources"][self.RECORD][self.RAW_KEY]
        self.assertEqual((audit["status"], audit["job"], audit["points"]), ("verified", "klt-sim-87b61b2e51fa", 45))
        self.assertEqual(audit["regression_reference"], ICMR_BATCH_FILES["regression_reference"])
        self.assertEqual(content["sources"][self.RECORD]["valid_points"], 45)
        rows = rows_by_id(content)
        for rid in ("icmr_span", "icmr_lower", "icmr_upper"):
            self.assertEqual(rows[rid]["verdict"], "MEASURED", rid)
            self.assertEqual(rows[rid]["source"]["csv"], self.fx.selection["records"][self.RECORD]["csv"])
            self.assertTrue(rows[rid]["coverage"]["complete"], rid)
        self.assertEqual(rows["icmr_lower"]["measured_worst"]["point"], "mos_ss_-40C_1.08V")
        self.assertEqual(rows["icmr_upper"]["measured_worst"]["point"], "mos_fs_125C_1.08V")
        # DR-0006's low-rail finding rides along as row context, counted from the record.
        span = rows["icmr_span"]["context"][0]
        self.assertEqual(span["label"], "points where the measured range excludes the nominal Vcm = VDD/2")
        outside = [pid for pid, _ in records.expected_points(self.fx.selection["grids"]["pvt45"]) if self.cell("contains_vcm", pid) == "0"]
        self.assertEqual((span["count"], span["of"]), (len(outside), 45))
        md = generate.render_markdown(generate.make_report(content, None, self.fx.root))
        self.assertEqual(md.count(content["icmr_klt_audit_rule"]), 1)

    @no_fixture
    def test_pinned_limits_are_the_request_generator_s(self):
        """The audit's literal integrity limits are the ones make_requests.py pins."""
        import importlib.util

        spec = importlib.util.spec_from_file_location("icmr_compare_limits", REPO / "sim" / "input-cmr" / "klt" / "compare.py")
        compare = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(compare)
        self.assertEqual(common.ICMR_KLT_LIMITS, compare.INTEGRITY_LIMITS)

    @no_fixture
    def test_every_published_measurement_is_pinned_by_the_request(self):
        import importlib.util

        spec = importlib.util.spec_from_file_location("icmr_record_columns", REPO / "sim" / "input-cmr" / "klt" / "record.py")
        record = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(record)
        declared = {m["name"] for m in json.loads((REPO / ICMR_BATCH_FILES["request"]).read_text(encoding="utf-8"))["measurements"]}
        self.assertLessEqual(set(record.MEASUREMENTS), declared)
        self.assertEqual(set(record.KLT_COLUMNS), {"point_id", "corner", "temp_c", "vdd_v", "vcm_v", "contains_vcm", *record.FLAGS, *record.MEASUREMENTS})

    def test_sidecar_observing_another_simulator_than_the_envelope_is_an_error(self):
        """Issue #726, the icmr_klt path: the summary names no version, so
        the envelope carries the simulator; a pinned sidecar that observed
        ngspice-46 while it ran ngspice-47 is an error, never `verified`."""
        self.assert_schema1_sidecar_is_held_to_the_envelope(self.RECORD, "the pinned input-cmr envelope", "ngspice-47")

    # --- negative controls on the summary cells ---------------------------------

    def test_edited_bound_cell_is_refused(self):
        with self.fx.restore_csv(self.RECORD):
            self.fx.set_cell(self.RECORD, self.POINT, "icmr_lo_v", "0.5")
            self.definition_error()
            self.assertTrue(any("icmr_lo_v '0.5' is not the pinned envelope's" in e for e in self.errors(self.fx.build())))

    def test_edited_context_cell_is_refused(self):
        """`contains_vcm` is DR-0006's low-rail finding as row context: it must
        follow from the pinned bounds and Vcm = VDD/2."""
        with self.fx.restore_csv(self.RECORD):
            self.assertEqual(self.cell("contains_vcm"), "1")
            self.fx.set_cell(self.RECORD, self.POINT, "contains_vcm", "0")
            self.definition_error()

    def test_a_cleared_validity_flag_withdraws_the_point(self):
        """A validity flag is a gate, not an audited cell: cleared, its point is
        invalid at every ICMR row (never an extremum, never a pass) -- the
        same rule every batch record's flags follow."""
        for column in ("op_pass", "lo_located", "hi_converged"):
            with self.subTest(column=column), self.fx.restore_csv(self.RECORD):
                self.assertEqual(self.cell(column), "1")
                self.fx.set_cell(self.RECORD, self.POINT, column, "0")
                content = self.fx.build()
                self.assertEqual(self.errors(content), [])
                for rid in ("icmr_span", "icmr_lower", "icmr_upper"):
                    row = rows_by_id(content)[rid]
                    self.assertEqual(row["verdict"], "INCOMPLETE", (column, rid))
                    self.assertIn(self.POINT, row["coverage"]["invalid"], (column, rid))
                    self.assertFalse(row["coverage"]["complete"], (column, rid))

    def test_edited_supply_cell_is_refused(self):
        with self.fx.restore_csv(self.RECORD):
            self.fx.set_cell(self.RECORD, self.POINT, "vcm_v", "0.61")
            self.definition_error()

    # --- negative controls on the request and the deck --------------------------

    def test_a_relaxed_integrity_limit_is_refused(self):
        def relax(doc):
            next(m for m in doc["measurements"] if m["name"] == "hi_crossings")["limits"]["max"] = 1.5

        with self.restore_artifacts("request"):
            self.edit_json("request", relax)
            self.assert_error("input-cmr request: measurement hi_crossings limits are {'min': 0.99, 'max': 1.5}", "never relaxed")

    def test_an_undeclared_measurement_is_refused(self):
        with self.restore_artifacts("request"):
            self.edit_json("request", lambda d: d["measurements"].pop(next(i for i, m in enumerate(d["measurements"]) if m["name"] == "icmr_hi_v")))
            self.assert_error("input-cmr request: measurement icmr_hi_v is not declared")

    def test_a_dropped_unpublished_integrity_measurement_is_refused(self):
        """These bound the evidence without being CSV columns."""
        for name in ("m5_gmax_sv", "lo_j", "hi_j"):
            with self.subTest(name=name), self.restore_artifacts("request"):
                self.edit_json("request", lambda d: d.update(measurements=[m for m in d["measurements"] if m["name"] != name]))
                self.assert_error(f"input-cmr request: measurement {name} is not declared")

    def test_a_failed_integrity_measurement_is_refused(self):
        """A consistently `fail`ed envelope is still not evidence: the bench has
        no ratified limit, so every failed bound is an artifact."""
        def fail(doc):
            corner = self.corner(doc)
            measurement = next(m for m in corner["measurements"] if m["name"] == "vdsat5_frac")
            measurement.update(value=0.8, status="fail")
            corner["status"] = "fail"
            statuses = [c["status"] for c in doc["corners"]]
            doc.update(status="fail", passed=statuses.count("pass"), failed=statuses.count("fail"))

        with self.restore_artifacts("envelope"):
            self.edit_json("envelope", fail)
            self.assert_error("integrity measurement vdsat5_frac = 0.8 failed")

    def test_a_redefined_sweep_is_refused(self):
        with self.restore_artifacts("request"):
            self.edit_json("request", lambda d: d["analysis"].update(args="Vcsw 0 1.32 1m"))
            self.assert_error("input-cmr request: analysis is not `dc Vcsw 0 1.32 250u`")

    def test_a_replica_left_at_another_geometry_is_refused(self):
        """Both bounds are read off replica cards: one that is not the DUT's own
        drawn device measures another device's edge. This is the bench's own
        gate (run.sh, replica_geometry.py), re-applied to the pinned deck."""
        def widen(text):
            line = next(l for l in text.splitlines() if l.startswith("XM5r "))
            return text.replace(line, re.sub(r"w=\S+", "w=9.9u", line))

        def split_pairs(text):
            line = next(l for l in text.splitlines() if l.startswith("XMpairr "))
            return text.replace(line, re.sub(r"m=\S+", "m=3", line))

        for mutate, device in ((widen, "XM5 w"), (split_pairs, "XM1 m")):
            with self.subTest(device=device), self.restore_artifacts("bench_body", "envelope"):
                self.edit_text("bench_body", mutate)
                self.edit_json("envelope", self.rebind_body)
                self.assert_error(f"bench body: replica {device}: DUT ")

    def test_a_supply_that_does_not_sweep_vcm_with_vdd_is_refused(self):
        def off_centre(doc):
            self.corner(doc)["supply_v"]["vcm"] = 0.61

        with self.restore_artifacts("envelope"):
            self.edit_json("envelope", off_centre)
            self.assert_error("supplies", "do not put Vcm at VDD/2")

    # --- the regression reference ------------------------------------------------

    def test_regression_reference_must_still_show_the_same_dut_agreement(self):
        ref = self.raw()["regression_reference"]
        path = self.fx.root / ref["path"]
        doc = json.loads(path.read_text(encoding="utf-8"))
        for status, count in (("disagree", 45), ("agree", 44)):
            with self.subTest(status=status, count=count):
                doc.update(status=status, points_compared=count)
                path.write_text(json.dumps(doc), encoding="utf-8")
                ref["sha256"] = generate.sha256_file(path)
                self.fx.save_selection()
                self.assert_error("is not the bench's 45-point same-DUT agreement with its harness")

    def test_regression_reference_pin_still_binds(self):
        ref = self.raw()["regression_reference"]
        path = self.fx.root / ref["path"]
        path.write_bytes(path.read_bytes() + b"\n")
        self.assert_error(f"{ref['path']} does not match its selection pin")

    def test_regression_reference_must_be_named_and_pinned(self):
        ref = self.raw()
        original = ref.pop("regression_reference")
        try:
            self.fx.save_selection()
            with self.assertRaisesRegex(generate.SelectionError, re.escape("`icmr_klt` must be an object with exactly `files` and `regression_reference`")):
                self.fx.build()
            ref["regression_reference"] = {"path": original["path"]}
            self.fx.save_selection()
            with self.assertRaisesRegex(generate.SelectionError, re.escape("regression_reference needs string `path` and `sha256`")):
                self.fx.build()
        finally:
            ref["regression_reference"] = original


class SlewBatchRecordWriter(unittest.TestCase):
    """sim/slew-rate/slew_post.py write-record: the summary record the bench's
    klt/run.sh mints from a slew envelope, derived by the same functions the
    signoff audit applies, and refusing what that audit would refuse."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self._n = 0

    def write(self, mutate=None, rid=SLEW_BATCH_RID):
        # The writer checks the envelope's DUT against repo_root's design
        # netlist; this envelope simulated the lumped one (issue #237), so the
        # tree it runs against carries that netlist, the request and the body.
        repo = Path(self._tmp.name) / "repo"
        for rel in (f"sim/slew-rate/klt/records/{SLEW_BATCH_RID}.sim.json", SLEW_REQUEST, SLEW_BODY):
            dst = repo / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(REPO / rel, dst)
        netlist = repo / "design/netlist/opamp_core.spice"
        netlist.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(REPO / LUMPED_NETLIST, netlist)
        envelope = repo / f"sim/slew-rate/klt/records/{SLEW_BATCH_RID}.sim.json"
        request = repo / SLEW_REQUEST
        if mutate is not None:
            doc = json.loads(envelope.read_text(encoding="utf-8"))
            mutate(doc)
            envelope.write_text(json.dumps(doc), encoding="utf-8")

        class Args:
            pass

        a = Args()
        a.rid, a.repo_root, a.harness_id = rid, repo, "20260918-210216-90844d2"
        a.envelope, a.request, a.body = envelope, request, repo / SLEW_BODY
        self._n += 1  # the writer refuses an existing staging dir: one per call
        a.out_dir = Path(self._tmp.name) / f"out{self._n}"
        return slew_post.write_record(a)

    @staticmethod
    def corner(doc, pid):
        return next(c for c in doc["corners"] if f"{c['process']}_{c['temperature_c']}C_{c['supply_v']['vdd']:.2f}V" == pid)

    def test_record_is_staged_from_the_committed_envelope(self):
        out = self.write()
        entry = json.loads((out / f"{SLEW_BATCH_RID}.record.json").read_text(encoding="utf-8"))["record"]
        header, rows = common.read_csv_rows(out / f"{SLEW_BATCH_RID}.csv")
        self.assertEqual(tuple(header), slew_post.KLT_COLUMNS)
        self.assertEqual([r["point_id"] for r in rows], sorted(r["point_id"] for r in rows))
        self.assertEqual(len(rows), 45)
        for row in rows:
            self.assertEqual(row["sr_worst_v_per_us"], min(row["sr_rise_v_per_us"], row["sr_fall_v_per_us"], key=Decimal))
            for flag in slew_post.KLT_FLAGS:
                self.assertEqual(row[flag], "1", (row["point_id"], flag))
        # the selection entry is complete, and the committed harness stays a control only
        self.assertEqual(entry["grid"], "pvt45")
        self.assertEqual(entry["valid_when"], [[f, "==", "1"] for f in slew_post.KLT_FLAGS])
        self.assertEqual(entry["definition_checks"], ["slew_worse_edge", "slew_klt_audit"])
        self.assertEqual(entry["netlist_snapshot"], f"sim/slew-rate/netlist-snapshots/{SLEW_BATCH_RID}/opamp_core.spice")
        self.assertEqual(set(entry["slew_klt"]["files"]), set(common.SLEW_KLT_KINDS))
        for col in records.SLEW_WAVEFORM_ONLY_COLUMNS:
            self.assertNotIn(col, header)
        md = (out / f"{SLEW_BATCH_RID}.md").read_text(encoding="utf-8")
        self.assertIn("CL = 2e-12 F", md)
        self.assertNotRegex(md, r"ngspice-\d")  # versionless: the envelope carries the simulator identity
        self.assertEqual((out / "opamp_core.spice").read_bytes(), (REPO / LUMPED_NETLIST).read_bytes())

    def test_record_reproduces_the_harness_flags_and_rates_at_the_audit_tolerances(self):
        """The same-DUT control: the writer's flags equal the harness record's
        at all 45 points, and its rates agree within compare.py's tolerance."""
        out = self.write()
        _, rows = common.read_csv_rows(out / f"{SLEW_BATCH_RID}.csv")
        harness = {r["point_id"]: r for r in common.read_csv_rows(REPO / SLEW_HARNESS_CSV)[1]}
        for row in rows:
            h = harness[row["point_id"]]
            for flag in slew_post.KLT_FLAGS:
                self.assertEqual(row[flag], h[flag], (row["point_id"], flag))
            for col in ("sr_rise_v_per_us", "sr_fall_v_per_us", "sr_worst_v_per_us",
                        "sr_rise_inner_v_per_us", "sr_fall_inner_v_per_us"):
                self.assertLessEqual(abs(float(row[col]) - float(h[col])), defchecks.SLEW_KLT_RATE_REL * float(h[col]))
            for col in slew_post.KLT_DC_CELLS:
                self.assertLessEqual(abs(float(row[col]) - float(h[col])),
                                     defchecks.SLEW_KLT_DC_ABS + defchecks.SLEW_KLT_DC_REL * abs(float(h[col])))

    def test_flags_and_rates_are_the_audit_s_own_definitions(self):
        env = json.loads((REPO / f"sim/slew-rate/klt/records/{SLEW_BATCH_RID}.sim.json").read_text(encoding="utf-8"))
        request = json.loads((REPO / SLEW_REQUEST).read_text(encoding="utf-8"))
        limits = {m["name"]: m["limits"] for m in request["measurements"] if m.get("limits") is not None}
        for corner in env["corners"]:
            v = {m["name"]: m["value"] for m in corner["measurements"]}
            vdd = corner["supply_v"]["vdd"]
            self.assertEqual(slew_post.klt_flags(v, vdd, limits), defchecks._slew_klt_flags(v, vdd), corner["corner_id"])
            self.assertEqual(slew_post.klt_flags(v, vdd, common.SLEW_KLT_LIMITS), defchecks._slew_klt_flags(v, vdd))
            rates = slew_post.klt_rates(v)
            for name in slew_post.KLT_RATE_SPANS:
                self.assertLessEqual(abs(rates[name] - v[name]), slew_post.KLT_DERIVE_REL * abs(v[name]))

    def test_undecided_or_diagnostic_corner_is_refused(self):
        for mutate, fragment in (
            (lambda d: self.corner(d, "mos_tt_27C_1.20V").update(status="error"), "need all 45 corners decided"),
            (lambda d: self.corner(d, "mos_tt_27C_1.20V")["diagnostics"].append({"severity": "warning", "code": "gmin"}), "corners carry blocking diagnostics (1 corner(s)"),
            (lambda d: self.corner(d, "mos_tt_27C_1.20V")["measurements"].__setitem__(0, {"name": "t_rise_outer_s", "value": None, "status": "pass"}), "t_rise_outer_s value None"),
            (lambda d: d["corners"].remove(self.corner(d, "mos_tt_27C_1.20V")), "44 passed, 0 failed"),
            (lambda d: self.corner(d, "mos_tt_27C_1.20V")["measurements"].__setitem__(
                1, {"name": "t_fall_outer_s", "value": -1e-8, "status": "pass"}), "t_fall_outer_s -1e-08 is not a positive crossing interval"),
        ):
            with self.subTest(fragment=fragment):
                with self.assertRaisesRegex(slew_post.KltRecordError, re.escape(fragment)):
                    self.write(mutate)

    def test_info_diagnostic_is_admitted_narration(self):
        def narrate(doc):
            self.corner(doc, "mos_tt_27C_1.20V")["diagnostics"].append({"severity": "info", "code": "dc_homotopy_recovery"})
            doc["diagnostic_counts"]["corners_with_diagnostics"] = 1

        self.assertEqual(len(common.read_csv_rows(self.write(narrate) / f"{SLEW_BATCH_RID}.csv")[1]), 45)

    def test_dut_that_changed_during_the_run_stages_nothing(self):
        def stale(doc):
            next(e for e in doc["environment"]["netlist_closure"] if e["path"].endswith("opamp_core.spice"))["sha256"] = "0" * 64

        with self.assertRaisesRegex(slew_post.KltRecordError, "changed during the run"):
            self.write(stale)
        self.assertEqual(list(Path(self._tmp.name).glob("out*/opamp_core.spice")), [])

    def test_bench_body_that_is_not_the_simulated_one_is_refused(self):
        def other_body(doc):
            doc["environment"]["netlist_sha256"] = "1" * 64

        with self.assertRaisesRegex(slew_post.KltRecordError, "is not the netlist the run simulated"):
            self.write(other_body)

    def test_request_without_the_flag_limits_or_with_a_rate_off_its_crossings_is_refused(self):
        env = json.loads((REPO / f"sim/slew-rate/klt/records/{SLEW_BATCH_RID}.sim.json").read_text(encoding="utf-8"))
        request = json.loads((REPO / SLEW_REQUEST).read_text(encoding="utf-8"))
        self.assertEqual(len(slew_post.record_points(env, request)), 45)

        def drop_limits(req):
            next(m for m in req["measurements"] if m["name"] == "drive_pp_v").pop("limits")

        drop_limits(request)
        with self.assertRaisesRegex(slew_post.KltRecordError, "the request declares no limits for \\['drive_pp_v'\\]"):
            slew_post.record_points(env, request)
        flip_rate = json.loads(json.dumps(env))
        next(m for m in self.corner(flip_rate, "mos_tt_27C_1.20V")["measurements"] if m["name"] == "sr_fall_v_per_us")["value"] *= 1.01
        with self.assertRaisesRegex(slew_post.KltRecordError, "point mos_tt_27C_1.20V: sr_fall_v_per_us: the envelope reports"):
            slew_post.record_points(flip_rate, json.loads((REPO / SLEW_REQUEST).read_text(encoding="utf-8")))

    def test_cli_reports_a_refusal_with_no_staging(self):
        envelope = Path(self._tmp.name) / "broken.json"
        envelope.write_text("{}", encoding="utf-8")
        res = subprocess.run(
            [sys.executable, "-I", str(REPO / "sim/slew-rate/slew_post.py"), "write-record", "--rid", SLEW_BATCH_RID,
             "--repo-root", str(REPO), "--envelope", str(envelope), "--request", str(REPO / SLEW_REQUEST),
             "--body", str(REPO / SLEW_BODY), "--harness-id", "x", "--out-dir", str(Path(self._tmp.name) / "out")],
            capture_output=True, text=True)
        self.assertEqual((res.returncode, res.stdout), (2, ""))
        self.assertIn("slew_post.py:", res.stderr)

    def test_run_sh_publishes_the_record_before_the_harness_comparison(self):
        run = (REPO / "sim/slew-rate/klt/run.sh").read_text(encoding="utf-8")
        writer = run.index('\npython3 "${BENCH_DIR}/slew_post.py" write-record')
        publish = run.index('\nklt_write_envelope "${out}"')
        self.assertLess(writer, publish)
        self.assertLess(publish, run.index("klt_compare_and_finish \\"))
        self.assertIn("|| exit 4", run[writer:publish])
        for published in ("${RECORD_ID}.csv", "${RECORD_ID}.md", "${RECORD_ID}.record.json", "opamp_core.spice"):
            self.assertIn("sg13g2_publish_noclobber", run[publish:run.index("klt_compare_and_finish \\")])
            self.assertIn(published, run[publish:run.index("klt_compare_and_finish \\")])

    def test_legacy_waveform_cli_is_unchanged(self):
        row = next(r for r in common.read_csv_rows(REPO / SLEW_HARNESS_CSV)[1] if r["point_id"] == "mos_tt_27C_1.20V")
        tran = REPO / "sim/slew-rate/corners/20260918-210216-90844d2/mos_tt_27C_1.20V_tran.csv"
        out = subprocess.run(
            [sys.executable, "-I", str(REPO / "sim/slew-rate/slew_post.py"), str(tran), row["vcm_v"], "0.15", "0.075", "300", "550", "800"],
            capture_output=True, text=True, check=True).stdout.split()
        self.assertEqual(out, [row[f] for f in slew_post.FIELDS])


SLEW_RUNNER_RID = "20261224-015657-817c55fb"
SLEW_RUNNER_RECORD = f"sim/slew-rate/klt/records/{SLEW_RUNNER_RID}.record.json"
SLEW_RUNNER_SIDECAR = f"sim/slew-rate/klt/records/{SLEW_RUNNER_RID}.env.json"
SLEW_LOCAL_SIDECAR = "sim/slew-rate/klt/records/20261015-063443-80878d7.env.json"


def runner_sidecar() -> dict:
    """The first batch slew record committed with a schema-2 sidecar (issue
    #497): the sidecar sim/slew-rate/klt/run.sh published beside its envelope."""
    return json.loads((REPO / SLEW_RUNNER_SIDECAR).read_text(encoding="utf-8"))


class RunnerSidecarProvenance(RawAuditCase):
    """Issue #720: the reader grades whichever sidecar schema the selection
    pins. Schema 2 (`sg13g2-opamp/env-identity/2`, a `klt sim` batch run, issue
    #428) carries the fleet runner's OSDI identity where schema 1 carries the
    build-manifest digest; the reader used to reach for the manifest digest
    unconditionally and crashed with KeyError after the sidecar had verified
    clean. Here that record's committed selection entry is pasted under
    `records` with its sidecar pinned: graded `verified` with the runner
    identity, and every malformed or wrong-schema sidecar graded `error` --
    never a traceback. SLEW_LOCAL_SIDECAR, the harness run's schema-1 sidecar,
    stands in for the other `osdi` form. The entry names evidence the
    committed selection does not, so there is no in-place variant."""

    SUPPORTS_IN_PLACE = False
    RECORD = "slew-rate"
    ROW = "slew_rate"

    def setUp(self) -> None:
        super().setUp()
        self.select_batch_slew_record()

    def select_batch_slew_record(self) -> dict:
        """Paste the record's committed selection entry under `records` (what
        sim/slew-rate/klt/run.sh stages it for) with the files it names and
        the sidecar published beside it."""
        entry = json.loads((REPO / SLEW_RUNNER_RECORD).read_text(encoding="utf-8"))["record"]
        rels = [entry[k] for k in ("csv", "md", "netlist_snapshot")]
        rels += [pin["path"] for pin in entry["slew_klt"]["files"].values()]
        rels.append(SLEW_RUNNER_SIDECAR)
        for rel in rels:
            dst = self.fx.root / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(REPO / rel, dst)
        self.fx.selection["records"][self.RECORD] = entry
        self.pin_sidecar()
        repoint_inventory(self.fx.root, SLEW_HARNESS_CSV, entry["csv"])
        return entry

    def pin_sidecar(self, sidecar=None) -> None:
        """Write `sidecar` (by default the committed one, byte for byte) beside
        the record and pin it: a deliberate re-selection, so the pin matches
        and the reader is reached with what the sidecar says."""
        path = self.fx.root / SLEW_RUNNER_SIDECAR
        if sidecar is not None:
            path.write_text(sidecar if isinstance(sidecar, str) else json.dumps(sidecar), encoding="utf-8")
        rec = self.fx.selection["records"][self.RECORD]
        rec["env_sidecar"], rec["env_sidecar_sha256"] = SLEW_RUNNER_SIDECAR, generate.sha256_file(path)
        self.fx.save_selection()

    def prov(self, content: dict) -> dict:
        return content["sources"][self.RECORD]["pdk_provenance"]

    def assert_record_error(self, *needles: str) -> str:
        """Build, and require ONE error to name the record, the sidecar and
        every fragment of `needles`; a failed sidecar records no identity and
        fails the row that reads it."""
        content = self.fx.build()
        prov = self.prov(content)
        self.assertEqual(prov["status"], "error")
        self.assertFalse(IDENTITY_FIELDS & set(prov), prov)
        self.assertEqual(rows_by_id(content)[self.ROW]["verdict"], "ERROR")
        self.assertEqual(content["environment"]["pdk_provenance"]["verified"], [])
        errors = content["errors"] + [e for row in content["rows"] for e in row["errors"]]
        hit = [e for e in errors if all(n in e for n in (f"record {self.RECORD}: PDK provenance error", SLEW_RUNNER_SIDECAR, *needles))]
        self.assertTrue(hit, (needles, errors))
        return hit[0]

    def test_committed_runner_sidecar_is_verified_with_the_runner_identity(self):
        """The issue's reproduction: PR #719's record with the sidecar it
        published, pinned. Graded, not crashed; the runner's OSDI digest map
        is recorded in place of the build-manifest digest."""
        side = runner_sidecar()
        content = self.fx.build()
        self.assertEqual(self.errors(content), [])
        self.assertEqual(self.prov(content), {
            "status": "verified",
            "sidecar": SLEW_RUNNER_SIDECAR,
            "sidecar_sha256": generate.sha256_file(REPO / SLEW_RUNNER_SIDECAR),
            "identity_sha256": side["identity_sha256"],
            "observed_release_marker": side["observed"]["release_marker"],
            "configured_release": f"{side['configured']['source']} {side['configured']['release_tag']}",
            "model_files": len(side["models"]["files"]),
            "osdi_source": "runner",
            "osdi_runner_sha256": side["osdi"]["digests"],
        })
        self.assertEqual(content["sources"][self.RECORD]["ngspice"], side["observed"]["ngspice"])
        self.assertEqual(content["environment"]["pdk_provenance"]["verified"], [self.RECORD])
        self.assertFalse(content["environment"]["pdk_provenance"]["pdk_reproducibility_verified"])

    def test_report_states_which_osdi_identity_the_record_carries(self):
        side = runner_sidecar()
        content = self.fx.build()
        md = generate.render_markdown(generate.make_report(content, None, self.fx.root))
        self.assertIn("verified 1 (slew-rate)", md)
        row = next(line for line in md.splitlines() if line.startswith(f"| {self.RECORD} |"))
        self.assertIn(f"| {side['observed']['ngspice']} | verified (`{side['identity_sha256'][:12]}`; runner OSDI identity) |", row)

    def test_malformed_and_wrong_schema_runner_sidecars_are_record_errors(self):
        manifest = json.loads((REPO / SLEW_LOCAL_SIDECAR).read_text(encoding="utf-8"))["osdi"]
        for label, sidecar, expected in (
            (
                "a build-manifest digest beside the runner identity",
                lambda s: s["osdi"].update(manifest_sha256=manifest["manifest_sha256"]),
                ["osdi.manifest_sha256 must be absent"],
            ),
            (
                "the schema-1 osdi form under the schema-2 label",
                lambda s: s.update(osdi=dict(manifest)),
                ["no runner OSDI identity (osdi.source 'runner'"],
            ),
            ("a runner digest map that is not a map", lambda s: s["osdi"].update(digests="not a map"), ["no runner OSDI identity"]),
            ("a model missing from the runner identity", lambda s: s["osdi"]["digests"].pop("mosvar.osdi"), ["lacks mosvar.osdi"]),
            (
                "a digest that is not a sha256",
                lambda s: s["osdi"]["digests"].update({"psp103.osdi": "not-a-digest"}),
                ["osdi.digests entry 'psp103.osdi' is not a {name, sha256} pair"],
            ),
            (
                "a digest edited without re-deriving the identity",
                lambda s: s["osdi"]["digests"].update({"psp103.osdi": "0" * 64}),
                ["runner OSDI digests (tampered or corrupt)"],
            ),
            ("no executing job", lambda s: s["osdi"].update(jobs=[]), ["osdi.jobs must be a non-empty list"]),
            ("an osdi block that is not an object", lambda s: s.update(osdi=[]), ["malformed: configured/observed/models/osdi"]),
            ("an unknown schema", lambda s: s.update(schema="sg13g2-opamp/env-identity/3"), ["sidecar schema is 'sg13g2-opamp/env-identity/3'"]),
            ("another record's binding", lambda s: s.update(record_id="20260101-000000-abcdef0"), ["bound to record '20260101-000000-abcdef0'"]),
            ("a simulator below the floor", lambda s: s["observed"].update(ngspice="ngspice-45"), ["floor ngspice-46"]),
            ("not JSON", "{not json", ["is not valid JSON"]),
        ):
            with self.subTest(defect=label):
                side = runner_sidecar()
                if callable(sidecar):
                    sidecar(side)
                    self.pin_sidecar(side)
                else:
                    self.pin_sidecar(sidecar)
                for fragment in expected:
                    self.assert_record_error(fragment)

    def test_a_verifier_that_raises_is_a_record_error_not_a_report_crash(self):
        """`_read_record` never raises on bad evidence: a verifier that fails
        on a sidecar is reported against that record, naming the failure."""
        with mock.patch.object(records.env_identity, "verify", side_effect=TypeError("string indices must be integers")):
            self.assert_record_error("sim/tools/env_identity.py", "TypeError: string indices must be integers")

    def test_sidecar_observing_another_simulator_than_the_envelope_is_an_error(self):
        """Issue #726, the slew_klt path and the issue's reproduction: this
        record's own sidecar re-pinned with `observed.ngspice` ngspice-46. The
        pin matches and ngspice-46 clears the floor, but the envelope ran
        ngspice-47 under a summary that names no version -- the record used to
        grade `verified` with no error."""
        side = runner_sidecar()
        self.assertEqual(side["observed"]["ngspice"], "ngspice-47")
        side["observed"]["ngspice"] = "ngspice-46"
        self.pin_sidecar(side)
        self.assert_sidecar_envelope_mismatch(self.RECORD, "the pinned slew envelope", "ngspice-46", "ngspice-47")


if __name__ == "__main__":
    unittest.main()
