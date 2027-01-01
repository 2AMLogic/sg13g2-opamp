"""Exercise the offline record writer with the selected, same-DUT direct envelopes.

Issue #716: a changed design netlist gets its own batch record, netlist snapshot and
not-compared statements, through the paired runners against a stand-in klt.
"""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[1] / "tools"))
from klt_envelope import exact_pvt_key, key_str  # noqa: E402
from stimulus_fixtures import disabled_bench_cards, halve_stimulus, shift_gains, simulate_netlist  # noqa: E402

CMRR = HERE / "records/20261125-011804-02d78dd.cmrr.sim.json"
PSRR = HERE / "records/20261125-011604-02d78dd.direct.sim.json"
SNAPSHOT_ID = "20260921-151815-707b34c"
SNAPSHOT_REL = f"sim/cmrr-psrr/netlist-snapshots/{SNAPSHOT_ID}/opamp_core.spice"
# the lumped netlist these envelopes simulated (issue #237 moved the design one)
NETLIST = REPO / "sim/cmrr-psrr/netlist-snapshots/20260921-151815-707b34c/opamp_core.spice"
RESIZED = NETLIST.read_text().replace("w=3.2u l=0.13u", "w=3.3u l=0.13u", 1)
RECOMMENTED = NETLIST.read_text().replace("XM1 d1", "* reviewed by hand\n\nXM1 d1", 1)
JOIN = HERE / "records/20261016-171154-ff5ee9a.compare.json"
HARNESS = HERE.parent / "records/20260921-151815-707b34c.csv"

INFO = {"severity": "info", "code": "dc_homotopy_recovery", "recovered_via": "dynamic_gmin_stepping",
        "message": "DC operating point recovered via dynamic gmin stepping"}
WARNING = {"severity": "warning", "code": "inconclusive", "message": "graded inconclusive"}
ERROR = {"severity": "error", "code": "singular_matrix", "message": "singular matrix"}
NO_SEVERITY = {"code": "nonconvergence", "message": "a record that declares no severity is not narration"}


def diagnose(env, *records):
    """Append diagnostic records to a corner and roll them up as klt reports them."""
    env["corners"][0]["diagnostics"].extend(records)
    counts = env["diagnostic_counts"]
    counts["corners_with_diagnostics"] = sum(1 for c in env["corners"] if c["diagnostics"])
    for record in records:
        counts["by_code"][record["code"]] = counts["by_code"].get(record["code"], 0) + 1
        if "severity" in record:
            counts["by_severity"][record["severity"]] = counts["by_severity"].get(record["severity"], 0) + 1


class BatchRecordWriter(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        bench = self.root / "sim/cmrr-psrr"
        self.inputs = bench / "klt/records"
        self.inputs.mkdir(parents=True)
        self.out = bench / "records"
        self.out.mkdir()
        self.snapshots = bench / "netlist-snapshots"
        self.runner = bench / "run_klt_record.sh"
        shutil.copy(HERE.parent / self.runner.name, self.runner)
        (bench.parent / "record-paths.sh").symlink_to(HERE.parents[1] / "record-paths.sh")
        (bench.parent / "tools").symlink_to(HERE.parents[1] / "tools")
        self.snapshots.mkdir()
        (self.snapshots / SNAPSHOT_ID).symlink_to(HERE.parent / "netlist-snapshots" / SNAPSHOT_ID)
        design = self.root / "design/netlist"
        design.mkdir(parents=True)
        shutil.copy(NETLIST, design / NETLIST.name)
        signoff = self.root / "signoff/characterization"
        signoff.mkdir(parents=True)
        (signoff / "common.py").symlink_to(REPO / "signoff/characterization/common.py")
        for name in ("summarize_batch.py", "compare_cmrr_direct.py", "compare_direct.py",
                     "run_direct.sh", "run_cmrr_direct.sh",
                     "tb_cmrr_direct.body.spice", "tb_psrr_direct.body.spice",
                     "cmrr_direct.request.json", "psrr_direct.request.json"):
            shutil.copy(HERE / name, bench / "klt" / name)
        (bench.parent / "env.sh").symlink_to(HERE.parents[1] / "env.sh")
        self.restore_inputs()

    def restore_inputs(self):
        for path in (CMRR, PSRR):
            shutil.copy(path, self.inputs / path.name)

    def publish(self, **env):
        return subprocess.run(["bash", self.runner], text=True, capture_output=True, timeout=20,
                              env={**os.environ, "SKIP_RUN": "1", "RECORD_ID": "test", **env})

    def test_live_run_compares_and_publishes_its_own_envelopes(self):
        # Stage a competing pair with consistent arithmetic but different gains.
        # The replay client publishes it while the second submission is running.
        for path, operand, rejection in ((CMRR, "acm0_db", "cmrr_db"), (PSRR, "avs0_db", "psrr_db")):
            doc = json.loads(path.read_text())
            meas = {m["name"]: m for m in doc["corners"][0]["measurements"]}
            meas[operand]["value"] += 0.5
            meas[rejection]["value"] -= 0.5
            (self.root / ("99999999-competitor" + "".join(path.suffixes))).write_text(json.dumps(doc))

        replay = self.root / "replay-klt"
        replay.write_text("""#!/bin/sh
set -eu
case "$1" in
    --version) echo offline-replay ;;
    sim)
        case "${2##*/}" in
            psrr_direct.request.json) cat "$REPLAY_PSRR" ;;
            cmrr_direct.request.json)
                cp "$PWD"/99999999-competitor.*.sim.json "${2%/*}/records/"
                cat "$REPLAY_CMRR" ;;
            *) exit 2 ;;
        esac ;;
    *) exit 2 ;;
esac
""")
        replay.chmod(0o755)
        result = self.publish(
            SKIP_RUN="0", KLT=replay.name, PATH=f"{self.root}:{os.environ['PATH']}",
            REPLAY_CMRR=str(CMRR), REPLAY_PSRR=str(PSRR), PDK_ROOT=str(self.root),
            PSRR_JOIN_RECORD=str(HERE / "records/20261016-171154-ff5ee9a.compare.json"),
            CMRR_HARNESS_CSV=str(HERE.parent / "records/20260921-151815-707b34c.csv"),
            # A standalone CMRR override must not redirect the paired run.
            CMRR_PSRR_DIRECT_ENVELOPE=str(self.inputs / PSRR.name),
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        summary = (self.out / "test.md").read_text()
        reports = {}
        for deck in ("direct", "cmrr"):
            report, = self.inputs.glob(f"*.{deck}.compare.json")
            reports[deck] = json.loads(report.read_text())["inputs"]
            with self.subTest(published=deck):
                self.assertIn(f"`{Path(reports[deck]['envelope']['path']).name}`", summary)
        with self.subTest(comparison="CMRR joins this run's PSRR"):
            expected = self.root / reports["direct"]["envelope"]["path"]
            self.assertEqual(self.root / reports["cmrr"]["psrr_envelope"]["path"], expected)
        with self.subTest(published="measurements"):
            expected = HERE.parent / "records/20261125-103814-7fb5ff0.csv"
            self.assertEqual((self.out / "test.csv").read_bytes(), expected.read_bytes())

    def test_incomplete_grids_publish_neither_file_and_can_retry(self):
        for count in (0, 1):
            with self.subTest(count=count):
                for path in (CMRR, PSRR):
                    doc = json.loads(path.read_text())
                    doc.update(corners=doc["corners"][:count], passed=count, corner_count=count)
                    (self.inputs / path.name).write_text(json.dumps(doc))
                result = self.publish()
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("need all 45 corners decided", result.stderr)
                self.assertEqual(list(self.out.iterdir()), [])
        self.restore_inputs()
        result = self.publish()
        self.assertEqual(result.returncode, 0, result.stderr)
        csv = self.out / "test.csv"
        self.assertEqual(csv.read_bytes(), (HERE.parent / "records/20261125-103814-7fb5ff0.csv").read_bytes())
        md = self.out / "test.md"
        self.assertEqual(md.read_bytes(), (HERE.parent / "records/20261125-103814-7fb5ff0.md").read_bytes())
        before = csv.read_bytes(), md.read_bytes()
        self.assertNotEqual(self.publish().returncode, 0)
        self.assertEqual((csv.read_bytes(), md.read_bytes()), before)

    def test_off_grid_coordinates_are_refused_before_display_rounding(self):
        for path in (CMRR, PSRR):
            for field in ("temp", "vdd"):
                with self.subTest(path=path.name, field=field):
                    self.restore_inputs()
                    doc = json.loads(path.read_text())
                    corner = doc["corners"][0]
                    if field == "temp":
                        corner["temperature_c"] += 0.1
                    else:
                        corner["supply_v"]["vdd"] += 0.0001
                        corner["supply_v"]["vinp"] = corner["supply_v"]["vdd"] / 2
                    (self.inputs / path.name).write_text(json.dumps(doc))
                    result = self.publish()
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("outside the expected grid", result.stderr)
                    self.assertEqual(list(self.out.iterdir()), [])

    def assert_refused(self, doc, path, reason):
        self.restore_inputs()
        payload = json.dumps(doc).encode()
        (self.inputs / path.name).write_bytes(payload)
        record_id = hashlib.sha256(payload).hexdigest()
        result = self.publish(RECORD_ID=record_id)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(reason, result.stderr)
        self.assertFalse((self.out / f"{record_id}.csv").exists())
        self.assertFalse((self.out / f"{record_id}.md").exists())

    def test_overridden_ac_window_or_solver_publishes_neither_file(self):
        for path in (CMRR, PSRR):
            for field, mutate in (
                ("analysis_args", lambda e: e["corners"][-1].update(analysis_args="dec 200 10m 1g")),
                ("ngspice_options", lambda e: e["environment"].update(ngspice_options={"reltol": 0.01})),
                ("ngspice_init", lambda e: e["environment"].update(
                    ngspice_init={"source": "request", "lines": ["set reltol=0.01"]})),
            ):
                with self.subTest(path=path.name, field=field):
                    doc = json.loads(path.read_text())
                    mutate(doc)
                    self.assert_refused(doc, path, field)

    def test_unmet_request_engine_pin_publishes_neither_file(self):
        for deck in ("cmrr", "psrr"):
            with self.subTest(deck=deck):
                path = self.inputs.parent / f"{deck}_direct.request.json"
                original = path.read_text()
                doc = json.loads(original)
                doc["engine_version"] = "46"
                path.write_text(json.dumps(doc))
                result = self.publish(RECORD_ID=deck)
                path.write_text(original)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("engine_version", result.stderr)
                self.assertFalse((self.out / f"{deck}.csv").exists())
                self.assertFalse((self.out / f"{deck}.md").exists())

    def test_inconsistent_gains_publish_neither_file(self):
        for path, rejection in ((CMRR, "cmrr_db"), (PSRR, "psrr_db")):
            for shifted_av0 in (True, False):
                with self.subTest(path=path.name, shifted_av0=shifted_av0):
                    doc = json.loads(path.read_text())
                    corner = doc["corners"][-1]
                    meas = {m["name"]: m for m in corner["measurements"]}
                    meas[rejection]["value"] += 0.5
                    if shifted_av0:
                        meas["av0_db"]["value"] += 0.5
                    self.assert_refused(doc, path, "Av0" if shifted_av0 else rejection)

    def test_published_load_requires_the_simulated_bench(self):
        for path in (CMRR, PSRR):
            for field in ("all hashes", "netlist.path", "netlist_closure", "netlist_sha256", "input.content_hash"):
                with self.subTest(path=path.name, field=field):
                    doc = json.loads(path.read_text())
                    rel = doc["netlist"]["path"]
                    body = (self.root / rel).read_bytes().replace(b"vss 2e-12", b"vss 5e-12")
                    digest = hashlib.sha256(body).hexdigest()
                    env = doc["environment"]
                    if field in ("all hashes", "netlist_closure"):
                        next(e for e in env["netlist_closure"] if e["path"] == rel)["sha256"] = digest
                    if field in ("all hashes", "netlist_sha256"):
                        env["netlist_sha256"] = digest
                    if field in ("all hashes", "input.content_hash"):
                        doc["provenance"]["input"]["content_hash"] = "sha256:" + digest
                    if field == "netlist.path":
                        doc["netlist"]["path"] = "other/" + Path(rel).name
                    self.assert_refused(doc, path, "netlist_closure" if field == "all hashes" else field)

    def assert_body_refused(self, path, body_text, reason):
        doc = json.loads(path.read_text())
        rel = doc["netlist"]["path"]
        body = self.root / rel
        body.write_text(body_text)
        digest = hashlib.sha256(body.read_bytes()).hexdigest()
        env = doc["environment"]
        next(e for e in env["netlist_closure"] if e["path"] == rel)["sha256"] = digest
        env["netlist_sha256"] = digest
        doc["provenance"]["input"]["content_hash"] = "sha256:" + digest
        try:
            self.assert_refused(doc, path, reason)
        finally:
            shutil.copyfile(HERE / body.name, body)

    def test_swapped_stimulus_publishes_neither_file(self):
        for path, deck, other in ((PSRR, "PSRR", "cmrr"), (CMRR, "CMRR", "psrr")):
            with self.subTest(deck=deck):
                body = (HERE / f"tb_{other}_direct.body.spice").read_text()
                self.assert_body_refused(path, body, f"stimulus check: {deck} body")

    def test_bench_tolerance_override_publishes_neither_file(self):
        for deck, path in (("cmrr", CMRR), ("psrr", PSRR)):
            body = (HERE / f"tb_{deck}_direct.body.spice").read_text()
            for setting in ("reltol=0.01", "abstol=1e-9", "vntol=1e-3"):
                with self.subTest(deck=deck, setting=setting):
                    altered = body.replace(".options tnom=27", f".options tnom=27 {setting}")
                    self.assert_body_refused(path, altered, f"{deck.upper()} body: {setting.split('=')[0]}")

    def test_missing_inverting_input_capacitor_publishes_neither_file(self):
        for path, deck, copy_b in ((CMRR, "CMRR", "Ccmb innb inpb 1"), (PSRR, "PSRR", "Cinnb_acgnd innb vss 1")):
            body = (HERE / f"tb_{deck.lower()}_direct.body.spice").read_text()
            for card in ("Cinna_acgnd inna vss 1", copy_b):
                with self.subTest(deck=deck, card=card):
                    self.assertIn(card, body)
                    self.assert_body_refused(path, body.replace(card, "* " + card),
                                             f"{deck} body: {card.split()[1]}")

    def test_conditional_bench_cards_publish_neither_file(self):
        for deck, path in (("cmrr", CMRR), ("psrr", PSRR)):
            body = (HERE / f"tb_{deck}_direct.body.spice").read_text()
            for card, disabled, diagnostic in disabled_bench_cards(deck, f"{deck.upper()} bench body: expected a 2 pF load"):
                with self.subTest(deck=deck, card=card):
                    self.assert_body_refused(path, body.replace(card, disabled), diagnostic)

    def test_halved_stimulus_publishes_neither_file(self):
        for source, paths in (("Vsrip", (PSRR,)), ("Vinp", (CMRR, PSRR))):
            with self.subTest(source=source):
                self.restore_inputs()
                for deck in ("cmrr", "psrr"):
                    body = HERE / f"tb_{deck}_direct.body.spice"
                    shutil.copyfile(body, self.inputs.parent / body.name)
                for path in paths:
                    halve_stimulus(self.root, self.inputs / path.name, source)
                result = self.publish(RECORD_ID=source)
                self.assertNotEqual(result.returncode, 0)
                for path in paths:
                    deck = "CMRR" if path == CMRR else "PSRR"
                    self.assertIn(f"{deck} body: {source} must have unit AC magnitude", result.stderr)
                self.assertFalse((self.out / f"{source}.csv").exists())
                self.assertFalse((self.out / f"{source}.md").exists())

    def test_matching_body_hashes_require_two_2pf_output_loads(self):
        for path in (CMRR, PSRR):
            original = json.loads(path.read_text())["netlist"]["path"]
            body = self.root / original
            committed = body.read_text()
            for name, altered in (
                    ("both 5 pF", committed.replace("vss 2e-12", "vss 5e-12")),
                    ("copy B 5 pF", committed.replace("Cloadb outb vss 2e-12", "Cloadb outb vss 5e-12")),
                    ("duplicated A", committed.replace("Cloadb outb", "Cloada outa")),
                    ("wrong output", committed.replace("Cloadb outb", "Cloadb outa"))):
                with self.subTest(path=path.name, case=name):
                    self.assert_body_refused(path, altered, "2 pF")

    def test_model_input_mismatch_publishes_neither_file(self):
        for path in (CMRR, PSRR):
            for field, name in (("staged_model_inputs", "sg13g2_moslv_mod.lib"),
                                ("osdi_preload_runner_resolved", "psp103.osdi")):
                with self.subTest(path=path.name, name=name):
                    self.restore_inputs()
                    doc = json.loads(path.read_text())
                    entries = doc["environment"][field]
                    item = next(e for e in entries if Path(e.get("entry") or e["name"]).name == name)
                    item["sha256"] = "0" * 64
                    (self.inputs / path.name).write_text(json.dumps(doc))
                    result = self.publish()
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(name, result.stderr)
                    self.assertEqual(list(self.out.iterdir()), [])

    def test_contradictory_simulator_banner_publishes_neither_file(self):
        for path in (CMRR, PSRR):
            for source in ("engine_build", "worker"):
                with self.subTest(path=path.name, source=source):
                    self.restore_inputs()
                    doc = json.loads(path.read_text())
                    env = doc["environment"]
                    if source == "engine_build":
                        env["engine_build"]["version_banner"] = "** ngspice-470 : build"
                    else:
                        job = env["remote"]["fleet"][-1]
                        job["worker_environment"]["simulator"]["version_banner"] = "** ngspice-45 : worker"
                    (self.inputs / path.name).write_text(json.dumps(doc))
                    result = self.publish(RECORD_ID=f"{path.stem}-{source}")
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(source, result.stderr)
                    self.assertIn("ngspice-47", result.stderr)
                    self.assertEqual(list(self.out.iterdir()), [])

    def test_matching_dut_hashes_must_also_match_the_named_snapshot(self):
        for path in (CMRR, PSRR):
            doc = json.loads(path.read_text())
            dut = next(e for e in doc["environment"]["netlist_closure"] if e["path"] == "design/netlist/opamp_core.spice")
            dut["sha256"] = "a" * 64
            (self.inputs / path.name).write_text(json.dumps(doc))
        result = self.publish()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("neither the current design/netlist/opamp_core.spice", result.stderr)
        self.assertIn("netlist-snapshots/20260921-151815-707b34c/opamp_core.spice", result.stderr)
        self.assertEqual(list(self.out.iterdir()), [])

    def test_duplicate_closure_path_cannot_hide_a_different_dut(self):
        doc = json.loads(CMRR.read_text())
        closure = doc["environment"]["netlist_closure"]
        dut = next(e for e in closure if e["path"] == "design/netlist/opamp_core.spice")
        closure.insert(0, dict(dut, sha256="a" * 64))
        (self.inputs / CMRR.name).write_text(json.dumps(doc))
        result = self.publish()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("duplicate file design/netlist/opamp_core.spice", result.stderr)
        self.assertEqual(list(self.out.iterdir()), [])

    def test_nonnominal_envelope_publishes_neither_file(self):
        for path in (CMRR, PSRR):
            for field, mutate in (
                ("environment.monte_carlo", lambda d: d["environment"].update(
                    monte_carlo={"n": 1, "seed": 23, "vary": "mismatch"})),
                ("monte_carlo statistics", lambda d: d["measurements"][0].update(monte_carlo={"n": 45})),
                ("monte_carlo", lambda d: d["corners"][0].update(monte_carlo={"sample_index": 0, "seed": 23})),
                ("corner_id", lambda d: d["corners"][0].update(corner_id=d["corners"][0]["corner_id"] + "/mc0")),
                ("options", lambda d: d["corners"][0].update(options={"reltol": 0.001})),
            ):
                with self.subTest(path=path.name, field=field):
                    doc = json.loads(path.read_text())
                    mutate(doc)
                    self.assert_refused(doc, path, field)

    def test_info_diagnostics_publish_the_unchanged_record_and_blocking_ones_nothing(self):
        """klt 0.10's `info` narration is admitted by both gate paths; a `warning`, an `error` and a
        severity-less record each refuse the envelope (#709)."""
        committed = (HERE.parent / "records/20261125-103814-7fb5ff0.csv").read_bytes()
        for deck, path in (("cmrr", CMRR), ("psrr", PSRR)):
            with self.subTest(narrated=deck):
                self.restore_inputs()
                doc = json.loads(path.read_text())
                diagnose(doc, INFO)
                (self.inputs / path.name).write_text(json.dumps(doc))
                result = self.publish(RECORD_ID=f"narrated-{deck}")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual((self.out / f"narrated-{deck}.csv").read_bytes(), committed)
        corner_id = json.loads(CMRR.read_text())["corners"][0]["corner_id"]
        for path in (CMRR, PSRR):
            for record in (WARNING, ERROR, NO_SEVERITY):
                with self.subTest(path=path.name, code=record["code"]):
                    doc = json.loads(path.read_text())
                    diagnose(doc, INFO, record)
                    self.assert_refused(doc, path, f"corners carry blocking diagnostics (1 corner(s), e.g. {corner_id})")

    def test_extra_supply_axis_publishes_neither_file(self):
        for path in (CMRR, PSRR):
            with self.subTest(path=path.name):
                self.restore_inputs()
                doc = json.loads(path.read_text())
                doc["corners"][0]["supply_v"]["vss"] = 0.12
                (self.inputs / path.name).write_text(json.dumps(doc))
                result = self.publish(RECORD_ID=path.stem)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("vss", result.stderr)
                self.assertEqual(list(self.out.iterdir()), [])

    def test_second_publication_failure_rolls_back_only_our_csv(self):
        # Create a competing destination after the reservation and preflight.
        real_ln = shutil.which("ln")
        ln = self.root / "ln"
        ln.write_text('#!/bin/sh\ncase "$2" in *.md) echo prior > "$2";; esac\n'
                      f'exec "{real_ln}" "$@"\n')
        ln.chmod(0o755)
        result = self.publish(PATH=f"{self.root}:{os.environ['PATH']}")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(list(self.out.iterdir()), [self.out / "test.md"])
        self.assertEqual((self.out / "test.md").read_text(), "prior\n")

    def change_netlist(self, text, d_av0=0.4, d_operand=-0.3):
        """Stage another design netlist and both committed envelopes as simulations of it."""
        netlist = self.root / "design/netlist/opamp_core.spice"
        netlist.write_text(text)
        digest = hashlib.sha256(netlist.read_bytes()).hexdigest()
        for path in (CMRR, PSRR):
            doc = simulate_netlist(json.loads(path.read_text()), digest)
            if d_av0 or d_operand:
                shift_gains(doc, d_av0, d_operand)
            (self.root / ("changed" + "".join(path.suffixes))).write_text(json.dumps(doc))
        return netlist.read_bytes()

    def stage_body(self, envelope, body_text):
        """Point a staged envelope at other bench bytes, consistently."""
        doc = json.loads(envelope.read_text())
        rel = doc["netlist"]["path"]
        body = self.root / rel
        body.write_text(body_text)
        digest = hashlib.sha256(body.read_bytes()).hexdigest()
        env = doc["environment"]
        next(e for e in env["netlist_closure"] if e["path"] == rel)["sha256"] = digest
        env["netlist_sha256"] = digest
        doc["provenance"]["input"]["content_hash"] = "sha256:" + digest
        envelope.write_text(json.dumps(doc))

    def replay(self, **env):
        """Run the paired live path against a klt stand-in that returns the staged envelopes."""
        replay = self.root / "replay-klt"
        replay.write_text("""#!/bin/sh
set -eu
case "$1" in
    --version) echo offline-replay ;;
    sim)
        case "${2##*/}" in
            psrr_direct.request.json) cat "${REPLAY_PSRR}" ;;
            cmrr_direct.request.json) cat "${REPLAY_CMRR}" ;;
            *) exit 2 ;;
        esac ;;
    *) exit 2 ;;
esac
""")
        replay.chmod(0o755)
        settings = {"SKIP_RUN": "0", "KLT": replay.name, "PATH": f"{self.root}:{os.environ['PATH']}",
                    "REPLAY_CMRR": str(self.root / "changed.cmrr.sim.json"),
                    "REPLAY_PSRR": str(self.root / "changed.direct.sim.json"), "PDK_ROOT": str(self.root),
                    "PSRR_JOIN_RECORD": str(JOIN), "CMRR_HARNESS_CSV": str(HARNESS)}
        return self.publish(**{**settings, **env})

    def compare_reports(self):
        reports = {}
        for deck in ("direct", "cmrr"):
            report, = self.inputs.glob(f"*.{deck}.compare.json")
            reports[deck] = json.loads(report.read_text())
        return reports

    def snapshot_names(self):
        return sorted(p.name for p in self.snapshots.iterdir())

    def test_changed_circuit_publishes_its_own_snapshot_and_says_what_was_not_compared(self):
        resized = self.change_netlist(RESIZED)
        result = self.replay(RECORD_ID="changed")
        self.assertEqual(result.returncode, 0, result.stderr)
        snapshot = self.snapshots / "changed/opamp_core.spice"
        self.assertEqual(snapshot.read_bytes(), resized)
        self.assertEqual(self.snapshot_names(), ["20260921-151815-707b34c", "changed"])
        md = (self.out / "changed.md").read_text()
        self.assertIn("(snapshot `sim/cmrr-psrr/netlist-snapshots/changed/opamp_core.spice`, same sha256).", md)
        self.assertIn(f"`design/netlist/opamp_core.spice` is not the circuit of `{SNAPSHOT_REL}`", md)
        self.assertIn("**Regression control: not compared.**", md)
        self.assertIn("**PSRR at 1 kHz: not measured.**", md)
        self.assertIn("do not cover this DUT's bias network", md)
        self.assertNotIn("cover the shared bias network", md)
        self.assertNotIn("stays selected as", md)
        self.assertIn("into CL = 2 pF [DR-1]", md)
        csv = (self.out / "changed.csv").read_text()
        committed = (HERE.parent / "records/20261125-103814-7fb5ff0.csv").read_text()
        self.assertEqual(len(csv.splitlines()), 46)
        self.assertEqual(csv.splitlines()[0], committed.splitlines()[0])
        cmrr = json.loads((self.root / "changed.cmrr.sim.json").read_text())
        measured = {key_str(exact_pvt_key(c)): {m["name"]: m["value"] for m in c["measurements"]} for c in cmrr["corners"]}
        header = csv.splitlines()[0].split(",")
        published = {dict(zip(header, line.split(",")))["point_id"]: dict(zip(header, line.split(",")))
                     for line in committed.splitlines()[1:]}
        for line in csv.splitlines()[1:]:
            row = dict(zip(header, line.split(",")))
            m = measured[row["point_id"]]
            self.assertAlmostEqual(float(row["cmrr_db"]), m["av0_db"] - m["acm0_db"], places=6)
            self.assertNotEqual(row["av0_db"], published[row["point_id"]]["av0_db"])
        reports = self.compare_reports()
        self.assertEqual((reports["direct"]["status"], reports["direct"]["points_compared"]), ("not_compared", 0))
        skipped, = reports["direct"]["not_compared"]
        self.assertEqual(skipped["baseline_circuit"], SNAPSHOT_REL)
        self.assertEqual(reports["cmrr"]["status"], "not_compared")
        self.assertEqual(reports["cmrr"]["out_of_tolerance"], [])
        self.assertTrue(reports["cmrr"]["not_compared"][0]["baseline_circuit"].endswith(SNAPSHOT_REL))
        self.assertNotIn("harness_shift_db", reports["cmrr"]["row"])
        self.assertIn("compare: no point compared, status not_compared", result.stdout)
        self.assertIn("NOT COMPARED: psrr_db, av0_db and avs0_db against the two-envelope join", result.stdout)
        self.assertIn(".direct.compare.json (see the comparison status above)", result.stdout)
        self.assertIn("joins the PSRR direct envelope at all 45 points", result.stdout)
        for report in reports.values():
            self.assertNotIn("agree", json.dumps(report["status"]))

    def test_committed_envelopes_of_a_changed_circuit_summarize_with_skip_run(self):
        resized = self.change_netlist(RESIZED)
        for path in (CMRR, PSRR):
            shutil.copy(self.root / ("changed" + "".join(path.suffixes)), self.inputs / path.name)
        result = self.publish(RECORD_ID="resummarized")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.snapshots / "resummarized/opamp_core.spice").read_bytes(), resized)
        self.assertIn("**Regression control: not compared.**", (self.out / "resummarized.md").read_text())

    def test_changed_circuit_needs_a_record_id_to_name_its_snapshot(self):
        self.change_netlist(RESIZED)
        result = subprocess.run(
            [sys.executable, str(self.inputs.parent / "summarize_batch.py"),
             str(self.root / "changed.cmrr.sim.json"), str(self.root / "changed.direct.sim.json"),
             str(self.out / "bare.csv"), str(self.out / "bare.md")],
            text=True, capture_output=True, timeout=20, cwd=self.root)
        self.assertEqual(result.returncode, 1)
        self.assertIn("record id", result.stderr)
        self.assertEqual(list(self.out.iterdir()), [])

    def test_comment_only_edit_is_the_same_circuit_with_its_own_snapshot(self):
        commented = self.change_netlist(RECOMMENTED, d_av0=0, d_operand=0)
        result = self.replay(RECORD_ID="commented")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.snapshots / "commented/opamp_core.spice").read_bytes(), commented)
        md = (self.out / "commented.md").read_text()
        self.assertIn(f"same circuit as `{SNAPSHOT_REL}`, comment and blank lines aside", md)
        self.assertNotIn("not compared", md)
        reports = self.compare_reports()
        self.assertEqual({deck: rep["status"] for deck, rep in reports.items()}, {"direct": "agree", "cmrr": "agree"})
        self.assertNotIn("not_compared", reports["direct"])
        self.assertNotIn("not_compared", reports["cmrr"])
        self.assertIn("compare: 45 points, status agree", result.stdout)
        self.assertIn(".direct.compare.json (see the comparison status above)", result.stdout)
        self.assertIn("(direct CMRR joins the PSRR direct envelope at all 45 points)", result.stdout)

    def test_comment_only_edit_keeps_the_decisions_of_the_pinned_record(self):
        self.change_netlist(RECOMMENTED, d_av0=0, d_operand=0)
        for path in (CMRR, PSRR):
            shutil.copy(self.root / ("changed" + "".join(path.suffixes)), self.inputs / path.name)
        result = self.publish(RECORD_ID="commented")
        self.assertEqual(result.returncode, 0, result.stderr)
        md = (self.out / "commented.md").read_text()
        sentence = (f"(snapshot `sim/cmrr-psrr/netlist-snapshots/commented/opamp_core.spice`, same sha256; "
                    f"same circuit as `{SNAPSHOT_REL}`, comment and blank lines aside).")
        committed = (HERE.parent / "records/20261125-103814-7fb5ff0.md").read_text()
        self.assertEqual(md.replace(sentence, f"(snapshot `{SNAPSHOT_REL}`, same sha256)."), committed)

    def test_changed_circuit_with_a_swapped_stimulus_publishes_neither_file(self):
        self.change_netlist(RESIZED)
        self.stage_body(self.root / "changed.cmrr.sim.json", (HERE / "tb_psrr_direct.body.spice").read_text())
        result = self.replay(RECORD_ID="swapped")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("stimulus check: CMRR body", result.stderr)
        self.assertEqual(list(self.out.iterdir()), [])
        self.assertEqual(self.snapshot_names(), ["20260921-151815-707b34c"])

    def test_missing_baseline_snapshot_stops_the_record(self):
        self.change_netlist(RESIZED)
        join = json.loads(JOIN.read_text())
        join["inputs"]["harness_csv"]["path"] = "sim/cmrr-psrr/records/20261125-103814-7fb5ff0.csv"
        orphan = self.root / "orphan-join.compare.json"
        orphan.write_text(json.dumps(join))
        result = self.replay(RECORD_ID="orphan", PSRR_JOIN_RECORD=str(orphan))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("netlist snapshot", result.stderr)
        self.assertEqual(result.stderr.count("20261125-103814-7fb5ff0/opamp_core.spice is missing"), 1)
        self.assertEqual(list(self.out.iterdir()), [])
        self.assertEqual(self.snapshot_names(), ["20260921-151815-707b34c"])

    def test_missing_harness_snapshot_stops_the_record(self):
        self.change_netlist(RESIZED)
        result = self.replay(RECORD_ID="orphan", CMRR_HARNESS_CSV=str(HERE.parent / "records/20261125-103814-7fb5ff0.csv"))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("netlist snapshot", result.stderr)
        self.assertEqual(list(self.out.iterdir()), [])
        self.assertEqual(self.snapshot_names(), ["20260921-151815-707b34c"])

    def test_existing_snapshot_directory_refuses_the_record_id(self):
        self.change_netlist(RESIZED)
        (self.snapshots / "taken").mkdir()
        result = self.replay(RECORD_ID="taken")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("already exists", result.stderr)
        self.assertEqual(list(self.out.iterdir()), [])
        self.assertEqual(self.snapshot_names(), ["20260921-151815-707b34c", "taken"])
        self.assertEqual(list(self.out.parent.glob(".reserve-*")), [])

    def test_failed_second_publication_rolls_back_the_snapshot_too(self):
        self.change_netlist(RESIZED)
        real_ln = shutil.which("ln")
        ln = self.root / "ln"
        ln.write_text('#!/bin/sh\ncase "$2" in *.md) echo prior > "$2";; esac\n'
                      f'exec "{real_ln}" "$@"\n')
        ln.chmod(0o755)
        result = self.replay(RECORD_ID="test", PATH=f"{self.root}:{os.environ['PATH']}")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(list(self.out.iterdir()), [self.out / "test.md"])
        self.assertEqual(self.snapshot_names(), ["20260921-151815-707b34c"])
        self.assertEqual(list(self.out.parent.glob(".reserve-*")), [])
