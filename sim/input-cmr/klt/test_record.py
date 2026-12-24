"""Offline controls for record.py, the input-cmr batch record writer (issue #237).

Run: python3 -m unittest discover -s sim/input-cmr/klt -p 'test_record.py' -v
Needs no simulator, PDK or klt. The writer is driven on the committed first
grid envelope (PR #680) in a throwaway tree, with the envelope's netlist
closure rebound to the committed deck and DUT as a re-run would record them;
it never writes to the repo.
"""
import csv
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent.parent
import record  # noqa: E402

RID = "20261215-040944-10113ba8"
ENVELOPE = f"sim/input-cmr/klt/records/{RID}.sim.json"
REQUEST = "sim/input-cmr/klt/icmr.request.json"
BODY = "sim/input-cmr/klt/tb_cmr.body.spice"
REFERENCE = f"sim/input-cmr/klt/records/{RID}.compare.json"
DUT = "design/netlist/opamp_core.spice"


class Writer(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        for rel in (REQUEST, BODY, REFERENCE, DUT):
            dst = self.root / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(REPO / rel, dst)
        self.body = self.root / BODY
        envelope = json.loads((REPO / ENVELOPE).read_text(encoding="utf-8"))
        body_sha = record._digest(self.body).removeprefix("sha256:")
        dut_sha = record._digest(self.root / DUT).removeprefix("sha256:")
        for entry in envelope["environment"]["netlist_closure"]:
            entry["sha256"] = body_sha if entry["path"] == BODY else dut_sha
        envelope["environment"]["netlist_sha256"] = body_sha
        self.envelope = self.root / ENVELOPE
        self.envelope.parent.mkdir(parents=True, exist_ok=True)
        self.envelope.write_text(json.dumps(envelope), encoding="utf-8")

    def write(self, out="record"):
        class Args:
            pass

        a = Args()
        a.rid, a.repo_root, a.out_dir, a.harness_id = RID, self.root, self.root / out, "20260921-174405-65f5fb4"
        a.envelope, a.request, a.body = self.envelope, self.root / REQUEST, self.body
        return record.write_record(a)

    def test_every_cell_is_the_envelope_s_measurement_at_the_writer_s_serialization(self):
        out = self.write()
        header, *rows = list(csv.reader((out / f"{RID}.csv").open(encoding="utf-8")))
        self.assertEqual(tuple(header), record.KLT_COLUMNS)
        indexed = record.compare.index_envelope(json.loads(self.envelope.read_text(encoding="utf-8")), "envelope")
        self.assertEqual(len(rows), len(indexed))
        for row in rows:
            point = dict(zip(header, row))
            values = next(v for key, v in indexed.items() if record.key_str(key) == point["point_id"])
            for name in record.MEASUREMENTS:
                self.assertEqual(point[name], record._serialize(values[name]), (point["point_id"], name))
            for flag in record.FLAGS:
                self.assertEqual(point[flag], "1", (point["point_id"], flag))
            self.assertIn(point["contains_vcm"], ("0", "1"))
            self.assertEqual(float(point["vcm_v"]), float(point["vdd_v"]) / 2)

    def test_entry_selects_the_record_and_pins_its_evidence(self):
        out = self.write()
        doc = json.loads((out / f"{RID}.record.json").read_text(encoding="utf-8"))
        entry = doc["record"]
        self.assertEqual(entry["valid_when"], [[flag, "==", "1"] for flag in record.FLAGS])
        self.assertEqual(entry["definition_checks"], ["icmr_klt_audit"])
        self.assertEqual(entry["grid"], "pvt45")
        self.assertEqual(entry["netlist_snapshot"], f"sim/input-cmr/netlist-snapshots/{RID}/opamp_core.spice")
        for kind, source in (("envelope", self.envelope), ("request", self.root / REQUEST), ("bench_body", self.body)):
            pin = entry["icmr_klt"]["files"][kind]
            self.assertEqual(pin["sha256"], record._digest(source), kind)
        self.assertEqual(entry["icmr_klt"]["regression_reference"], {"path": REFERENCE, "sha256": record._digest(self.root / REFERENCE)})
        staged = out / "opamp_core.spice"
        self.assertEqual(staged.read_bytes(), (self.root / DUT).read_bytes())
        self.assertEqual(entry["csv_sha256"], record._digest(out / f"{RID}.csv"))
        self.assertEqual(entry["md_sha256"], record._digest(out / f"{RID}.md"))

    def test_markdown_states_the_load_the_job_and_the_definition(self):
        self.write()
        md = (self.root / "record" / f"{RID}.md").read_text(encoding="utf-8")
        env = json.loads(self.envelope.read_text(encoding="utf-8"))
        self.assertIn(f"batch job `{env['environment']['remote']['job_id']}`", md)
        self.assertIn("`CL = 2e-12 F` [DR-1]", md)
        self.assertIn("DR-0006", md)
        self.assertIn("Measured (not yet ratified)", md)
        self.assertIn(REFERENCE, md)

    def test_a_dut_that_changed_during_the_run_stages_nothing(self):
        (self.root / DUT).write_text((self.root / DUT).read_text(encoding="utf-8") + "\nRdummy vdd vss 1e9\n", encoding="utf-8")
        with self.assertRaisesRegex(record.KltRecordError, "the netlist changed during the run; nothing is staged"):
            self.write()
        self.assertFalse((self.root / "record").exists())

    def test_a_missing_regression_reference_stages_nothing(self):
        (self.root / REFERENCE).unlink()
        with self.assertRaisesRegex(record.KltRecordError, "regression reference"):
            self.write()

    def test_a_body_that_is_not_the_one_simulated_is_refused(self):
        self.body.write_text(self.body.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        with self.assertRaisesRegex(record.KltRecordError, "is not the netlist the run simulated"):
            self.write()


class Point(unittest.TestCase):
    """The derived cells, on synthetic measurements."""

    def values(self, **override):
        v = {name: 1.0 for name in record.MEASUREMENTS}
        v.update(icmr_lo_v=0.5, icmr_hi_v=0.9, icmr_span_v=0.4, op_vtail_v=0.3, op_vd1_v=0.6, op_vd2_v=0.6,
                 op_vibias_v=0.4, op_ivdd_a=1e-5, lo_crossings=1.0, hi_crossings=1.0)
        v.update(override)
        return v

    LIMITS = {"lo_crossings": {"min": 0.99, "max": 1.01}, "hi_crossings": {"min": 0.99, "max": 1.01}}

    def test_flags_follow_the_request_s_limits_and_never_refuse(self):
        point = record.klt_point(self.values(lo_crossings=2.0, hi_crossings=1.0), 1.2, 0.6, self.LIMITS)
        self.assertEqual((point["lo_located"], point["hi_converged"]), (0, 1))
        self.assertEqual(point["contains_vcm"], 1)

    def test_a_request_without_the_limits_yields_no_flag(self):
        with self.assertRaisesRegex(record.KltRecordError, "declares no limits for hi_crossings"):
            record.klt_point(self.values(), 1.2, 0.6, {"lo_crossings": {"min": 0.99, "max": 1.01}})

    def test_a_span_that_is_not_the_difference_of_the_bounds_is_refused(self):
        with self.assertRaisesRegex(record.KltRecordError, "icmr_span_v: the envelope reports 0.41"):
            record.klt_point(self.values(icmr_span_v=0.41), 1.2, 0.6, self.LIMITS)

    def test_a_sweep_that_does_not_centre_vcm_is_refused(self):
        with self.assertRaisesRegex(record.KltRecordError, "not VDD/2"):
            record.klt_point(self.values(), 1.2, 0.61, self.LIMITS)

    def test_op_pass_is_the_harness_rule_with_the_output_left_out(self):
        ok = self.values()
        self.assertEqual(record.op_pass(ok, 1.2), 1)
        self.assertEqual(record.op_pass(dict(ok, op_vout_v=1.2), 1.2), 1)
        for bad in (dict(ok, op_vtail_v=0.0), dict(ok, op_vtail_v=0.54), dict(ok, op_vd1_v=0.0),
                    dict(ok, op_vd2_v=1.2), dict(ok, op_vibias_v=0.2), dict(ok, op_vibias_v=0.8),
                    dict(ok, op_ivdd_a=0.0)):
            self.assertEqual(record.op_pass(bad, 1.2), 0, bad)

    def test_contains_vcm_is_the_closed_interval(self):
        self.assertEqual(record.klt_point(self.values(icmr_lo_v=0.6, icmr_span_v=0.3), 1.2, 0.6, self.LIMITS)["contains_vcm"], 1)
        self.assertEqual(record.klt_point(self.values(icmr_hi_v=0.6, icmr_span_v=0.1), 1.2, 0.6, self.LIMITS)["contains_vcm"], 1)
        self.assertEqual(record.klt_point(self.values(icmr_lo_v=0.61, icmr_span_v=0.29), 1.2, 0.6, self.LIMITS)["contains_vcm"], 0)
        self.assertEqual(record.klt_point(self.values(icmr_hi_v=0.59, icmr_span_v=0.09), 1.2, 0.6, self.LIMITS)["contains_vcm"], 0)


class Contract(unittest.TestCase):
    def test_pinned_limits_match_the_request_generator(self):
        import compare

        self.assertEqual(
            {"vibias_spread_v": {"max": 0.001}, "probe_bias_err_v": {"max": 0.001}, "m5_gmax_sv": {"min": 0},
             "vdsat5_v": {"min": 0}, "vdsat5_frac": {"min": 0, "max": 0.5}, "lo_j": {"min": 0},
             "lo_crossings": {"min": 0.99, "max": 1.01}, "hi_j": {"max": 5279},
             "hi_crossings": {"min": 0.99, "max": 1.01}, "icmr_span_v": {"min": 0.05}},
            compare.INTEGRITY_LIMITS,
        )

    def test_regression_reference_is_the_committed_same_dut_comparison(self):
        doc = json.loads((REPO / record.REGRESSION_REFERENCE).read_text(encoding="utf-8"))
        self.assertEqual((doc["status"], doc["points_compared"]), ("agree", 45))
        self.assertEqual(os.path.dirname(record.REGRESSION_REFERENCE), os.path.dirname(ENVELOPE))


if __name__ == "__main__":
    unittest.main()
