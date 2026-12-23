"""Exercise the offline record writer with the selected, same-DUT direct envelopes."""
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
sys.path.insert(0, str(HERE))
from stimulus_fixtures import disabled_bench_cards, halve_stimulus  # noqa: E402

CMRR = HERE / "records/20261125-011804-02d78dd.cmrr.sim.json"
PSRR = HERE / "records/20261125-011604-02d78dd.direct.sim.json"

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
        self.runner = bench / "run_klt_record.sh"
        shutil.copy(HERE.parent / self.runner.name, self.runner)
        (bench.parent / "record-paths.sh").symlink_to(HERE.parents[1] / "record-paths.sh")
        (bench.parent / "tools").symlink_to(HERE.parents[1] / "tools")
        (bench / "netlist-snapshots").symlink_to(HERE.parent / "netlist-snapshots")
        for name in ("summarize_batch.py", "compare_cmrr_direct.py",
                     "tb_cmrr_direct.body.spice", "tb_psrr_direct.body.spice",
                     "cmrr_direct.request.json", "psrr_direct.request.json"):
            shutil.copy(HERE / name, bench / "klt" / name)
        self.restore_inputs()

    def restore_inputs(self):
        for path in (CMRR, PSRR):
            shutil.copy(path, self.inputs / path.name)

    def publish(self, **env):
        return subprocess.run(["bash", self.runner], text=True, capture_output=True, timeout=20,
                              env={**os.environ, "SKIP_RUN": "1", "RECORD_ID": "test", **env})

    def test_live_run_compares_and_publishes_its_own_envelopes(self):
        klt = self.inputs.parent
        for name in ("run_direct.sh", "run_cmrr_direct.sh", "compare_direct.py"):
            shutil.copy(HERE / name, klt / name)
        (self.root / "sim/env.sh").symlink_to(HERE.parents[1] / "env.sh")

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
