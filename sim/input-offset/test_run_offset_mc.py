"""Offline negative control for run_offset_mc.sh's negative-control gate (#588).

The gate may report "vos=<x> V at every draw" only when the control point
holds exactly N rows, every one of them PASS, and the extrema agree: a
failed or missing control draw is an unmeasured draw, never zero spread.
The block is extracted from the runner itself (not a copy), fed a per-draw
CSV, and must exit nonzero BEFORE its success report. The committed
300-row control population must still pass against its recorded anchor.

  python3 -m unittest discover -s sim/input-offset -p 'test_*.py'
"""
import csv
import pathlib
import re
import subprocess
import tempfile
import unittest

HERE = pathlib.Path(__file__).resolve().parent
RUNNER = HERE / "run_offset_mc.sh"
COMMITTED_DRAWS = HERE / "records" / "mc-20260921-174056-0a509fb-draws.csv"
COMMITTED_SANITY = HERE / "corners" / "mc-20260921-174056-0a509fb" / "sanity_checks.txt"
ANCHOR_PID = "mos_tt_27C_1.20V"
NEGCTRL_PID = "mos_tt_negctrl_27C_1.20V"
HEADER = ("point_id,mode,corner,mos_section,temp_c,vdd_v,draw_index,draw_seed,"
          "status,fail_reason,vos_v")
SUCCESS = "at every draw"
FAILURE = "NEGATIVE CONTROL FAILED"


def _from_runner(pattern, what):
    m = re.search(pattern, RUNNER.read_text(encoding="utf-8"), re.M | re.S)
    if not m:
        raise AssertionError("%s not found in %s" % (what, RUNNER.name))
    return m.group(0)


def point_id_of():
    return _from_runner(r"^point_id_of\(\) \{.*?^\}\n", "point_id_of()")


def negctrl_block():
    return _from_runner(r"^# -+ Negative control\n.*?(?=^# -+ Per-point digest\n)",
                        "the negative-control section")


def committed_anchor():
    det = HERE / "records" / (committed_joined_record() + ".csv")
    with det.open(newline="") as f:
        for r in csv.DictReader(f):
            if r["point_id"] == ANCHOR_PID:
                return r["vos_null_v"]
    raise AssertionError("no %s row in %s" % (ANCHOR_PID, det.name))


def committed_joined_record():
    for line in COMMITTED_SANITY.read_text(encoding="utf-8").splitlines():
        if line.startswith("deterministic_record_joined,"):
            return line.split(",", 1)[1]
    raise AssertionError("no deterministic_record_joined line in sanity_checks.txt")


def draw(idx, status="PASS", vos="0.001"):
    return [NEGCTRL_PID, "negctrl", "mos_tt", "mos_tt", "27", "1.20", idx, 20260921 + idx,
            status, "" if status == "PASS" else "no_sweep_file",
            vos if status == "PASS" else "nan"]


class NegctrlGate(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.n = 0

    def run_block(self, draws_csv, n="300", anchor="0.001"):
        self.n += 1
        harness = pathlib.Path(self.tmp.name) / ("harness%d.sh" % self.n)
        harness.write_text(
            "#!/usr/bin/env bash\n"
            "set -euo pipefail\n"
            'VDD="1.20"\n'
            'N="$1"\n'
            'DRAWS_CSV="%s"\n'
            'DET_ANCHOR_PID="%s"\n'
            'DET_ANCHOR_VOS="%s"\n'
            'NEGCTRL_ANCHOR_TOL="50e-6"\n'
            "%s"
            "%s"
            "echo 'negctrl gate returned rc=0'\n"
            % (draws_csv, ANCHOR_PID, anchor, point_id_of(), negctrl_block()))
        return subprocess.run(["bash", str(harness), n], capture_output=True, text=True, timeout=30)

    def write_draws(self, rows):
        self.n += 1
        p = pathlib.Path(self.tmp.name) / ("draws%d.csv" % self.n)
        with p.open("w", newline="") as f:
            w = csv.writer(f)
            w.writerow(HEADER.split(","))
            w.writerows(rows)
        return p

    def assert_aborts(self, res, *stderr_fragments):
        self.assertNotEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertNotIn(SUCCESS, res.stdout)
        self.assertNotIn("negctrl gate returned rc=0", res.stdout)
        self.assertIn(FAILURE, res.stderr)
        for frag in stderr_fragments:
            self.assertIn(frag, res.stderr)

    def test_committed_control_rows_pass_with_recorded_anchor(self):
        self.assertTrue(COMMITTED_DRAWS.exists(), COMMITTED_DRAWS)
        anchor = committed_anchor()
        sanity = COMMITTED_SANITY.read_text(encoding="utf-8")
        delta = re.search(r"^negctrl_anchor,.*= (\S+) V, gate", sanity, re.M)
        self.assertIsNotNone(delta, "missing recorded anchor delta")
        for n in ("300", "+300"):
            with self.subTest(n=n):
                res = self.run_block(COMMITTED_DRAWS, n=n, anchor=anchor)
                self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
                self.assertIn("exactly zero (vos=", res.stdout)
                self.assertIn(SUCCESS, res.stdout)
                self.assertIn("negctrl gate returned rc=0", res.stdout)
                self.assertIn(" - %s| = %s V (gate 50e-6 V)"
                              % (anchor, delta.group(1)), res.stdout)

    def test_one_failed_draw_of_300_aborts_before_success_report(self):
        rows = [draw(i) for i in range(299)] + [draw(299, status="FAIL")]
        res = self.run_block(self.write_draws(rows))
        self.assert_aborts(res, "299 of 300 control draws PASS")

    def test_missing_draw_aborts_before_success_report(self):
        res = self.run_block(self.write_draws([draw(i) for i in range(299)]))
        self.assert_aborts(res, "299 control draws parsed, 300 required")

    def test_extra_control_row_aborts(self):
        res = self.run_block(self.write_draws([draw(i) for i in range(301)]))
        self.assert_aborts(res, "301 control draws parsed, 300 required")

    def test_unequal_passing_offsets_abort(self):
        rows = [draw(i) for i in range(299)] + [draw(299, vos="0.0011")]
        self.assert_aborts(self.run_block(self.write_draws(rows)), "nonzero spread")

    def test_anchor_breach_still_aborts(self):
        res = self.run_block(self.write_draws([draw(i, vos="0.0015") for i in range(300)]))
        self.assertNotEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertNotIn("negctrl gate returned rc=0", res.stdout)
        self.assertIn(FAILURE, res.stderr)
        self.assertIn("outside the deterministic", res.stderr)


if __name__ == "__main__":
    unittest.main()
