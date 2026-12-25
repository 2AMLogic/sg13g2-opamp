#!/usr/bin/env python3
"""Offline tests for compare_direct.py (issue #307).

    python3 -m unittest discover -s sim/cmrr-psrr/klt -p 'test_*.py'

The committed direct envelope and join record are the baseline; the tests that
carry weight are the negative controls, each of which must fail and name the
point: a perturbed psrr_db, a bound-verdict flip, a missing point, a missing
measurement, a skipped/errored corner and a non-45-point join record.

Issue #716: the join record is a control for its own circuit only. An envelope
of a changed netlist is not compared with it, and the report says so.
"""

from __future__ import annotations

import contextlib
import glob
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.normpath(os.path.join(HERE, "..", "..", "tools")))
import compare_cmrr_direct as CD  # noqa: E402
import compare_direct as D  # noqa: E402
from klt_envelope import InputError  # noqa: E402
from stimulus_fixtures import shift_gains, simulate_netlist  # noqa: E402

RECORDS = os.path.join(HERE, "records")
JOIN = os.path.join(RECORDS, "20261016-171154-ff5ee9a.compare.json")
ENVELOPE = sorted(glob.glob(os.path.join(RECORDS, "*.direct.sim.json")))[0]
# the lumped netlist this envelope simulated (issue #237 moved the design one)
NETLIST = Path(HERE).parents[2] / "sim/cmrr-psrr/netlist-snapshots/20260921-151815-707b34c/opamp_core.spice"
RESIZED = NETLIST.read_text().replace("w=3.2u l=0.13u", "w=3.3u l=0.13u", 1)
RECOMMENTED = NETLIST.read_text().replace("XM1 d1", "* reviewed by hand\n\nXM1 d1", 1)


def _env():
    with open(ENVELOPE) as f:
        return json.load(f)


def _meas(env, idx, name):
    return next(m for m in env["corners"][idx]["measurements"] if m["name"] == name)


class CompareDirect(unittest.TestCase):
    def setUp(self):
        self.join = D.load_join(JOIN)

    def _compare(self, env):
        return D.compare(D.index_envelope(env), self.join)

    def test_baseline_agrees(self):
        rep = self._compare(_env())
        self.assertEqual(rep["status"], "agree")
        self.assertEqual(rep["points_compared"], 45)
        self.assertEqual(rep["row"]["direct_worst"]["point"], "mos_fs_125C_1.08V")

    def test_perturbed_psrr_is_out_of_tolerance(self):
        env = _env()
        _meas(env, 7, "psrr_db")["value"] += 0.5
        rep = self._compare(env)
        self.assertEqual(rep["status"], "disagree")
        self.assertEqual(len(rep["out_of_tolerance"]), 1)
        self.assertIn("psrr_db", rep["out_of_tolerance"][0])

    def test_bound_verdict_flip_is_reported(self):
        env = _env()
        _meas(env, 3, "psrr_db")["value"] = 1.0
        rep = self._compare(env)
        self.assertEqual(rep["status"], "disagree")
        self.assertEqual(len(rep["bound_verdict_disagreements"]), 1)

    def test_missing_point_refused(self):
        env = _env()
        env["corners"].pop()
        env["corner_count"] = 44
        with self.assertRaises(InputError):
            D.index_envelope(env)

    def test_missing_measurement_refused(self):
        env = _env()
        env["corners"][0]["measurements"] = [m for m in env["corners"][0]["measurements"] if m["name"] != "psrr_db"]
        with self.assertRaisesRegex(InputError, "psrr_db"):
            D.index_envelope(env)

    def test_errored_measurement_refused(self):
        env = _env()
        _meas(env, 0, "psrr_db")["status"] = "error"
        with self.assertRaises(InputError):
            D.index_envelope(env)

    def test_short_join_record_refused(self):
        with open(JOIN) as f:
            rec = json.load(f)
        rec["points"] = rec["points"][:-1]
        path = os.path.join(os.environ.get("TMPDIR", "/tmp"), "short-join-%d.json" % os.getpid())
        with open(path, "w") as f:
            json.dump(rec, f)
        try:
            with self.assertRaises(InputError):
                D.load_join(path)
        finally:
            os.unlink(path)

    def test_envelope_carries_the_ratified_bound(self):
        env = _env()
        with open(os.path.join(HERE, "psrr_direct.request.json")) as f:
            req = json.load(f)
        psrr = next(m for m in req["measurements"] if m["name"] == "psrr_db")
        self.assertEqual(psrr["limits"], {"min": D.PSRR_BOUND_DB})
        self.assertEqual(env["status"], "pass")

    def _changed(self, text, d_av0=0.4, d_operand=-0.3):
        """A staged design netlist and the direct envelope as a simulation of it, with moved gains."""
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        netlist = Path(temp.name) / "opamp_core.spice"
        netlist.write_text(text)
        doc = simulate_netlist(_env(), hashlib.sha256(netlist.read_bytes()).hexdigest())
        if d_av0 or d_operand:
            shift_gains(doc, d_av0, d_operand)
        path = Path(temp.name) / "direct.sim.json"
        path.write_text(json.dumps(doc))
        return netlist, doc, path

    def _main(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            return D.main(argv), out.getvalue(), err.getvalue()

    def _compare_cli(self, netlist, path):
        report = os.path.join(tempfile.mkdtemp(), "report.json")
        with mock.patch.object(CD, "CURRENT_DUT", netlist):
            rc, out, err = self._main(["compare", "--envelope", str(path), "--join-record", JOIN,
                                       "--json-out", report])
        self.assertEqual((rc, err), (0, ""))
        with open(report) as f:
            return json.load(f), out

    def test_changed_circuit_is_not_compared_and_exits_zero(self):
        netlist, doc, path = self._changed(RESIZED)
        saved, out = self._compare_cli(netlist, path)
        self.assertEqual(saved["status"], "not_compared")
        self.assertEqual(saved["points_compared"], 0)
        for key in ("points", "tolerances", "out_of_tolerance"):
            self.assertNotIn(key, saved)
        skipped, = saved["not_compared"]
        self.assertEqual(skipped["baseline"], JOIN)
        self.assertEqual(skipped["baseline_circuit"], CD.SNAPSHOT.as_posix())
        self.assertEqual(skipped["simulated_circuit"], str(netlist))
        self.assertIn("psrr_db", skipped["check"])
        self.assertIn("another circuit", skipped["reason"])
        tool = D.index_envelope(doc)
        low = min(tool, key=lambda k: float(tool[k]["psrr_db"]))
        self.assertEqual(saved["row"]["direct_worst"],
                         {"point": D.key_str(low), "value": float(tool[low]["psrr_db"]),
                          "verdict": "pass" if tool[low]["psrr_db"] >= D.PSRR_BOUND_DB else "fail"})
        self.assertEqual(saved["row"]["bound"], {"min": D.PSRR_BOUND_DB, "unit": "dB"})
        self.assertEqual(saved["row"]["verdict_source"],
                         "klt sim limits.min on the derived psrr_db measurement")
        self.assertIn("NOT COMPARED: ", out)
        self.assertIn(CD.SNAPSHOT.as_posix(), out)
        self.assertIn(D.key_str(low), out)
        self.assertNotIn("join worst", out)
        self.assertNotIn("agree", out)

    def test_baseline_cli_agrees(self):
        saved, _ = self._compare_cli(NETLIST, ENVELOPE)
        self.assertEqual(saved["status"], "agree")
        self.assertEqual(saved["inputs"]["join_record"]["path"], JOIN)
        self.assertEqual({k: v for k, v in saved.items() if k not in ("inputs", "provenance")}, self._compare(_env()))

    def test_comment_only_edit_keeps_the_comparison(self):
        netlist, _, path = self._changed(RECOMMENTED, d_av0=0, d_operand=0)
        saved, out = self._compare_cli(netlist, path)
        self.assertEqual(saved["status"], "agree")
        self.assertNotIn("not_compared", saved)
        self.assertNotIn("NOT COMPARED", out)
        self.assertEqual({k: v for k, v in saved.items() if k not in ("inputs", "provenance")},
                         self._compare(_env()))

    def test_applies_says_whether_the_join_record_is_a_control(self):
        rc, out, err = self._main(["applies", "--envelope", ENVELOPE, "--join-record", JOIN])
        self.assertEqual((rc, err), (0, ""))
        self.assertIn("compared: ", out)
        netlist, _, path = self._changed(RESIZED)
        with mock.patch.object(CD, "CURRENT_DUT", netlist):
            rc, out, err = self._main(["applies", "--envelope", str(path), "--join-record", JOIN])
        self.assertEqual((rc, err), (1, ""))
        self.assertIn("not compared: ", out)
        self.assertIn(CD.SNAPSHOT.as_posix(), out)
        unknown = simulate_netlist(_env(), "a" * 64)
        orphan = Path(path).with_name("unknown.sim.json")
        orphan.write_text(json.dumps(unknown))
        rc, out, err = self._main(["applies", "--envelope", str(orphan), "--join-record", JOIN])
        self.assertEqual((rc, out), (2, ""))
        self.assertIn("neither the current", err)

    def test_join_record_without_a_harness_csv_is_refused(self):
        with open(JOIN) as f:
            rec = json.load(f)
        del rec["inputs"]["harness_csv"]
        path = os.path.join(tempfile.mkdtemp(), "join.compare.json")
        with open(path, "w") as f:
            json.dump(rec, f)
        rc, out, err = self._main(["compare", "--envelope", ENVELOPE, "--join-record", path])
        self.assertEqual((rc, out), (2, ""))
        self.assertIn("does not name its harness CSV", err)

    def test_missing_baseline_snapshot_is_refused(self):
        with open(JOIN) as f:
            rec = json.load(f)
        rec["inputs"]["harness_csv"]["path"] = "sim/cmrr-psrr/records/20261125-103814-7fb5ff0.csv"
        path = os.path.join(tempfile.mkdtemp(), "join.compare.json")
        with open(path, "w") as f:
            json.dump(rec, f)
        rc, out, err = self._main(["compare", "--envelope", ENVELOPE, "--join-record", path])
        self.assertEqual((rc, out), (2, ""))
        self.assertIn("netlist snapshot", err)
        self.assertIn("20261125-103814-7fb5ff0/opamp_core.spice is missing", err)


if __name__ == "__main__":
    unittest.main()
