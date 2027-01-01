#!/usr/bin/env python3
"""Offline negative-control tests for compare.py (issue #85).

    python3 -m unittest discover -s sim/open-loop-ac/klt -p 'test_*.py'

What these fixtures are, stated plainly: the synthetic envelopes below are
BUILT FROM the committed harness record, so a test that only checks "the
baseline agrees" would be circular. The baseline case is here only as the
control that every negative case perturbs; the tests that carry weight are
the negative controls (reordered, missing, duplicate, extra, null, NaN,
perturbed, mis-biased Vcm, incomplete coverage, errored corner), each of
which must fail and name the point/metric it failed on. None of this is
evidence about the circuit -- the envelope in records/ is.

The baseline is a control for its own design netlist only (issue #761;
TestBaselineIdentity). The circuit each side simulated is identified by the
SHA-256 of design/netlist/opamp_core.spice, so every synthetic envelope
that reaches the comparison's command line carries a netlist closure naming
it (_with_closure), and every baseline record stands beside its snapshot.
test_run.py reuses these envelopes for the runner.
"""

from __future__ import annotations

import contextlib
import copy
import csv
import hashlib
import io
import json
import math
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
# compare.py imports the shared envelope core from sim/tools (issue #142).
sys.path.insert(0, os.path.normpath(os.path.join(HERE, "..", "..", "tools")))
import compare as C  # noqa: E402
import envelope_control_mixin as M  # noqa: E402
import envelope_fixtures as F  # noqa: E402

BENCH = os.path.dirname(HERE)
HARNESS_ID = "20260910-221601-22feaba"
HARNESS_CSV = os.path.join(BENCH, "records", f"{HARNESS_ID}.csv")
HARNESS_AC_DIR = os.path.join(BENCH, "corners", HARNESS_ID)

# The baseline run.sh pins and its own (lumped) netlist snapshot; and the
# identity of any circuit that is not the baseline's.
PINNED_ID = "20261015-103057-895d555"
PINNED_CSV = os.path.join(BENCH, "records", f"{PINNED_ID}.csv")
PINNED_SNAPSHOT = os.path.join(BENCH, "netlist-snapshots", PINNED_ID, "opamp_core.spice")
DUT = "design/netlist/opamp_core.spice"
BODY = os.path.join(HERE, "tb_openloop_ac.body.spice")
OTHER_DUT_SHA256 = hashlib.sha256(b"* another opamp core: not the baseline's circuit\n").hexdigest()


def _digest(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


HARNESS_DUT_SHA256 = _digest(os.path.join(BENCH, "netlist-snapshots", HARNESS_ID, "opamp_core.spice"))
PINNED_DUT_SHA256 = _digest(PINNED_SNAPSHOT)


def _with_closure(env, dut_sha256=HARNESS_DUT_SHA256):
    """Give a synthetic envelope the netlist closure klt records: the bench
    body, and the DUT it simulated at `dut_sha256`."""
    env["environment"] = {"netlist_closure": [
        {"path": "sim/open-loop-ac/klt/tb_openloop_ac.body.spice", "scope": "repo", "sha256": _digest(BODY)},
        {"path": DUT, "scope": "repo", "sha256": dut_sha256}]}
    return env


def _margin(value, bounds):
    """The least distance from `value` to a limit; None without limits."""
    return min(abs(value - b) for b in bounds) if bounds else None


def _with_rollup(env, limits):
    """Stamp the top-level `measurements` rollup klt writes (name, limits,
    status, worst case), read off the corners' own graded values."""
    rollup = []
    for n in (m["name"] for m in env["corners"][0]["measurements"]):
        bounds = [b for b in ((limits[n] or {}).get("min"), (limits[n] or {}).get("max")) if b is not None]
        graded = [(c, m) for c in env["corners"] for m in c["measurements"] if m["name"] == n]
        corner, m = min(graded, key=lambda cm: _margin(cm[1]["value"], bounds) or 0.0)
        rollup.append({"name": n, "limits": limits[n],
                       "status": "pass" if all(m["status"] == "pass" for _, m in graded) else "fail",
                       "worst_case": {"corner_id": corner["corner_id"], "value": m["value"],
                                      "margin": _margin(m["value"], bounds)}})
    env["measurements"] = rollup
    return env


def _identified(kind, rows, bias, dut_sha256):
    """A synthetic envelope as klt would record it: the rollup, and the netlist closure."""
    return _with_rollup(_with_closure(_envelope(kind, rows, bias), dut_sha256),
                        F.request_limits(os.path.join(HERE, f"openloop_{kind}.request.json")))


def floating_inn_envs(dut_sha256=HARNESS_DUT_SHA256):
    """AC and OP envelopes carrying the floating-inn record's numbers, on the DUT at `dut_sha256`."""
    rows = F.harness_rows(HARNESS_CSV)
    bias = {k: C.gbw_method_bias(os.path.join(HARNESS_AC_DIR, f"{C.key_str(k)}_ac.csv"))
            for k in C.expected_keys()}
    return _identified("ac", rows, bias, dut_sha256), _identified("op", rows, bias, dut_sha256)


def pinned_envs(dut_sha256=PINNED_DUT_SHA256):
    """AC and OP envelopes carrying the pinned baseline's own four rows on the
    DUT at `dut_sha256`; the DC columns are the floating-inn record's, which
    measured the same operating point (the klt-measured baseline has none)."""
    pinned = {r["point_id"]: r for r in F.harness_rows(PINNED_CSV)}
    rows = [{**r, **{m: pinned[r["point_id"]][m] for m in ("av0_db", "gbw_hz", "pm_deg")},
             "ivdd_total_a": pinned[r["point_id"]]["iq_a"]} for r in F.harness_rows(HARNESS_CSV)]
    none = {k: 0.0 for k in C.expected_keys()}
    return _identified("ac", rows, none, dut_sha256), _identified("op", rows, none, dut_sha256)


class TestRowLimits(unittest.TestCase):
    def test_row_limits_are_the_requests_limits(self):
        requested = {kind: F.request_limits(path) for kind, path in (("ac", REQUEST_AC), ("op", REQUEST_OP))}
        for row, (kind, name) in C.ROW_TOOL_MEASUREMENT.items():
            with self.subTest(row):
                self.assertEqual(requested[kind][name], C.ROW_LIMITS[row])


def _body(rep):
    """A compare report without the paths and provenance of one invocation."""
    return {k: v for k, v in rep.items() if k not in ("inputs", "provenance")}


def _read(path):
    with open(path) as f:
        return f.read()


def _write(path, text):
    with open(path, "w") as f:
        f.write(text)


def _harness_rows():
    return F.harness_rows(HARNESS_CSV)


REQUEST_AC = os.path.join(HERE, "openloop_ac.request.json")
REQUEST_OP = os.path.join(HERE, "openloop_op.request.json")
PHASE_MIN_RAD = -2.0 * math.pi / 3.0  # PM >= 60 deg under this bench's PM = 180 deg + phase


def _status(value, kind, bound):
    """Grade like klt sim's `limits`: kind "min"/"max", or "range" with bound (min, max)."""
    if bound is None:
        return "pass"
    if kind == "range":
        lo, hi = bound
        return "pass" if lo <= value <= hi else "fail"
    return "pass" if C._passes(value, kind, bound) else "fail"


def _wrap_rad(phi):
    """ngspice vp(): phase wrapped to (-pi, pi]."""
    w = math.fmod(phi + math.pi, 2.0 * math.pi)
    if w <= 0.0:
        w += 2.0 * math.pi
    return w - math.pi


def _vals_ac(r, bias):
    """This bench's AC measurement dict for one harness row."""
    k = C.make_key(r["corner"], r["temp_c"], r["vdd_v"])
    return {
        "av0_db": float(r["av0_db"]),
        "gbw_hz": float(r["gbw_hz"]) * (1 + bias[k]),
        "phase_at_ugf_rad": math.radians(float(r["pm_deg"]) - 180.0),
    }


def _vals_op(r):
    """This bench's OP measurement dict for one harness row."""
    vdd = float(r["vdd_v"])
    vout, vd1, vd2, vtail = (float(r[c]) for c in ("vout_dc_v", "vd1_dc_v", "vd2_dc_v", "vtail_dc_v"))
    return {
        "ivdd_total_a": float(r["ivdd_total_a"]),
        "vout_dc_v": vout,
        "vd1_dc_v": vd1,
        "vd2_dc_v": vd2,
        "vtail_dc_v": vtail,
        "vibias_dc_v": float(r["vibias_dc_v"]),
        "op_vcm_frac": 0.5,
        "op_vout_offset_frac": abs(vout - vdd / 2) / vdd,
        "op_vout_rail_frac": vout / vdd,
        "op_vd1_rail_frac": vd1 / vdd,
        "op_vd2_rail_frac": vd2 / vdd,
        "op_vtail_rail_frac": vtail / vdd,
    }


def _envelope(kind, rows, bias):
    """A synthetic klt-sim-shaped envelope carrying the harness's own numbers."""
    if kind == "ac":
        return F.build_envelope(rows, lambda r: _vals_ac(r, bias), C.make_key,
                                F.request_limits(REQUEST_AC))
    return F.build_envelope(rows, _vals_op, C.make_key, F.request_limits(REQUEST_OP))


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = _harness_rows()
        cls.harness = C.load_harness_csv(HARNESS_CSV)
        cls.bias = {k: C.gbw_method_bias(os.path.join(HARNESS_AC_DIR, f"{C.key_str(k)}_ac.csv"))
                    for k in C.expected_keys()}

    def envs(self):
        return _envelope("ac", self.rows, self.bias), _envelope("op", self.rows, self.bias)

    def run_compare(self, ac_env, op_env, harness=None):
        ac = C.index_envelope(ac_env, kind="ac")
        op = C.index_envelope(op_env, kind="op")
        return C.compare(ac, op, harness or self.harness, self.bias, ac_env, op_env)


class TestHarnessInputs(M.HarnessCsvControlMixin, Base):
    harness_csv = HARNESS_CSV
    nonfinite_col = "av0_db"

    def load_csv(self, path):
        return C.load_harness_csv(path)

    def test_committed_record_is_the_full_grid(self):
        self.assertEqual(sorted(self.harness), sorted(C.expected_keys()))
        self.assertEqual(len(self.harness), 45)

    def test_gbw_method_bias_is_one_signed_and_bounded(self):
        for k, b in self.bias.items():
            self.assertGreaterEqual(b, 0.0, C.key_str(k))
            self.assertLessEqual(b, C.GBW_METHOD_BIAS_MAX + 1e-12, C.key_str(k))

    def test_harness_raw_sweeps_reproduce_the_record(self):
        # The raw AC sweeps compare.py derives the GBW method bias from are
        # the ones the CSV was computed from: re-deriving the harness's own
        # log-interpolated GBW from them must give the CSV value.
        for k in C.expected_keys():
            path = os.path.join(HARNESS_AC_DIR, f"{C.key_str(k)}_ac.csv")
            fr, db = [], []
            for line in _read(path).splitlines():
                p = line.split()
                if len(p) >= 4:
                    fr.append(float(p[0]))
                    db.append(float(p[1]))
            i = next(i for i in range(1, len(db)) if db[i - 1] >= 0 > db[i])
            frac = db[i - 1] / (db[i - 1] - db[i])
            g = 10 ** (math.log10(fr[i - 1]) + frac * (math.log10(fr[i]) - math.log10(fr[i - 1])))
            self.assertAlmostEqual(g / self.harness[k]["gbw_hz"], 1.0, delta=1e-5, msg=C.key_str(k))


class TestBaselineControl(Base):
    def test_identical_numbers_agree(self):
        rep = self.run_compare(*self.envs())
        self.assertEqual(rep["status"], "agree", rep["out_of_tolerance"])
        self.assertEqual(rep["points_compared"], 45)
        self.assertEqual(rep["unexplained_bound_verdict_disagreements"], 0)

    def test_historical_gain_failure_stays_a_failure(self):
        # The harness's own worst Av0 (37.7812 dB at mos_fs_125C_1.08V) is
        # below the ratified 37.8 dB; nothing in the comparison may round it
        # into a pass.
        rep = self.run_compare(*self.envs())
        hw = rep["rows"]["open_loop_dc_gain"]["harness_worst"]
        self.assertEqual(hw["point"], "mos_fs_125C_1.08V")
        self.assertEqual(hw["verdict"], "fail")
        pt = next(p for p in rep["points"] if p["point_id"] == "mos_fs_125C_1.08V")
        self.assertFalse(pt["rows"]["open_loop_dc_gain"]["harness_pass"])
        self.assertEqual(pt["rows"]["open_loop_dc_gain"]["tool_status"], "fail")

    def test_reordered_corners_join_identically(self):
        ac, op = self.envs()
        base = self.run_compare(ac, op)
        ac2, op2 = copy.deepcopy(ac), copy.deepcopy(op)
        ac2["corners"].reverse()
        op2["corners"] = op2["corners"][17:] + op2["corners"][:17]
        rep = self.run_compare(ac2, op2)
        self.assertEqual(rep["points"], base["points"])


class TestEnvelopeNegativeControls(M.EnvelopeControlMixin, Base):
    """The shared gate's thirteen generic envelope refusals
    (envelope_control_mixin), each run through this bench's own comparator
    gate. The controls deliberately alternate between the two envelope
    kinds, as before: the OP_CONTROLS below tamper the OP envelope, the
    rest the AC one."""

    WORST = ("mos_tt", 27, 1.2)
    null_meas = "gbw_hz"
    nonfinite_meas = "ivdd_total_a"
    absent_meas = "op_vd2_rail_frac"
    OP_CONTROLS = frozenset({
        "test_duplicate_corner", "test_nonfinite_measurement", "test_absent_measurement",
        "test_nothing_checked", "test_skipped_coverage",
    })

    def control(self, name):
        ac, op = self.envs()
        if name in self.OP_CONTROLS:
            return op, lambda e: C.index_envelope(e, kind="op")
        return ac, lambda e: C.index_envelope(e, kind="ac")
class TestComparisonNegativeControls(Base):
    def _perturb(self, env, idx, name, fn):
        for m in env["corners"][idx]["measurements"]:
            if m["name"] == name:
                m["value"] = fn(m["value"])
        c = env["corners"][idx]
        return C.key_str(C.make_key(c["process"], c["temperature_c"], c["supply_v"]["vdd"]))

    def test_perturbed_gain_outside_tolerance_is_named(self):
        ac, op = self.envs()
        pid = self._perturb(ac, 9, "av0_db", lambda v: v + 0.05)
        rep = self.run_compare(ac, op)
        self.assertEqual(rep["status"], "disagree")
        self.assertEqual(len(rep["out_of_tolerance"]), 1)
        self.assertIn(f"{pid} av0_db", rep["out_of_tolerance"][0])

    def test_perturbation_inside_tolerance_is_accepted(self):
        ac, op = self.envs()
        self._perturb(ac, 9, "av0_db", lambda v: v + 0.015)
        self.assertEqual(self.run_compare(ac, op)["status"], "agree")

    def test_perturbed_iq_outside_tolerance_is_named(self):
        ac, op = self.envs()
        pid = self._perturb(op, 33, "ivdd_total_a", lambda v: v * 1.002)
        rep = self.run_compare(ac, op)
        self.assertIn(f"{pid} ivdd_total_a", "\n".join(rep["out_of_tolerance"]))

    def test_perturbed_phase_outside_tolerance_is_named(self):
        ac, op = self.envs()
        pid = self._perturb(ac, 40, "phase_at_ugf_rad", lambda v: v + math.radians(0.2))
        rep = self.run_compare(ac, op)
        self.assertIn(f"{pid} pm_deg", "\n".join(rep["out_of_tolerance"]))

    def test_gbw_without_method_correction_would_be_flagged(self):
        # Negative control for the method term itself: a tool value equal to
        # the harness's log-interpolated GBW is NOT what ngspice's .meas
        # produces; at the corners where the method bias exceeds the 2e-3
        # solver tolerance it must be flagged -- and where it does not, the
        # report still carries the uncorrected difference.
        ac, op = self.envs()
        for c in ac["corners"]:
            k = C.make_key(c["process"], c["temperature_c"], c["supply_v"]["vdd"])
            for m in c["measurements"]:
                if m["name"] == "gbw_hz":
                    m["value"] = self.harness[k]["gbw_hz"] * (1 - 3e-3)
        rep = self.run_compare(ac, op)
        flagged = [s for s in rep["out_of_tolerance"] if " gbw_hz:" in s]
        self.assertEqual(len(flagged), 45)
        pt = rep["points"][0]["metrics"]["gbw_hz"]
        self.assertIn("rel_delta_uncorrected", pt)

    def test_op_sanity_disagreement_is_named(self):
        ac, op = self.envs()
        for m in op["corners"][5]["measurements"]:
            if m["name"] == "op_vd1_rail_frac":
                m["status"] = "fail"
        c = op["corners"][5]
        pid = C.key_str(C.make_key(c["process"], c["temperature_c"], c["supply_v"]["vdd"]))
        rep = self.run_compare(ac, op)
        self.assertIn(f"{pid} op sanity", "\n".join(rep["out_of_tolerance"]))

    def test_bound_flip_within_tolerance_is_reported_as_explained(self):
        # A tool Av0 of 37.8005 dB at the harness's 37.7812 dB point is inside
        # the 0.02 dB comparison tolerance (delta 0.0193 dB) but on the other
        # side of the 37.8 dB bound: the disagreement must be REPORTED (never
        # hidden), flagged as explained by tolerance, and the tool's verdict
        # stands -- and the comparison as a whole still agrees.
        ac, op = self.envs()
        for c in ac["corners"]:
            if (c["process"], c["temperature_c"], c["supply_v"]["vdd"]) == ("mos_fs", 125, 1.08):
                for m in c["measurements"]:
                    if m["name"] == "av0_db":
                        m["value"], m["status"] = 37.8005, "pass"
        rep = self.run_compare(ac, op)
        pt = next(p for p in rep["points"] if p["point_id"] == "mos_fs_125C_1.08V")
        self.assertTrue(pt["metrics"]["av0_db"]["within"], pt["metrics"]["av0_db"])
        d = rep["bound_verdict_disagreements"]
        self.assertEqual(len(d), 1)
        self.assertEqual(d[0]["point"], "mos_fs_125C_1.08V")
        self.assertTrue(d[0]["explained_by_tolerance"])
        self.assertEqual(rep["unexplained_bound_verdict_disagreements"], 0)
        self.assertEqual(rep["out_of_tolerance"], [])
        self.assertEqual(rep["status"], "agree")

    def test_bound_flip_beyond_tolerance_value_disagrees(self):
        # The same flip with a value outside the 0.02 dB tolerance (37.81 dB,
        # delta 0.0288 dB) is an out-of-tolerance point: the run disagrees.
        ac, op = self.envs()
        for c in ac["corners"]:
            if (c["process"], c["temperature_c"], c["supply_v"]["vdd"]) == ("mos_fs", 125, 1.08):
                for m in c["measurements"]:
                    if m["name"] == "av0_db":
                        m["value"], m["status"] = 37.81, "pass"
        rep = self.run_compare(ac, op)
        pt = next(p for p in rep["points"] if p["point_id"] == "mos_fs_125C_1.08V")
        self.assertFalse(pt["metrics"]["av0_db"]["within"])
        self.assertIn("mos_fs_125C_1.08V av0_db", "\n".join(rep["out_of_tolerance"]))
        self.assertEqual(rep["status"], "disagree")

    def test_bound_flip_outside_tolerance_is_unexplained(self):
        ac, op = self.envs()
        c = ac["corners"][0]
        for m in c["measurements"]:
            if m["name"] == "av0_db":
                m["status"] = "fail"  # status inconsistent with a value far above the bound
        rep = self.run_compare(ac, op)
        self.assertEqual(rep["unexplained_bound_verdict_disagreements"], 1)
        self.assertEqual(rep["status"], "disagree")


class TestPhaseWrap(Base):
    """vp(out) is wrapped to (-pi, pi]; the harness's PM uses continuous phase.

    The PM row is graded as phase_at_ugf_rad in [-2*pi/3, 0]. The max-0 bound
    is what makes a wrapped unstable corner fail in the tool's OWN verdict;
    the residual straddle case near PM ~ 0 is caught only by the comparison.
    """

    def _set_phase(self, ac, key, value):
        for c in ac["corners"]:
            if C.make_key(c["process"], c["temperature_c"], c["supply_v"]["vdd"]) == key:
                for m in c["measurements"]:
                    if m["name"] == "phase_at_ugf_rad":
                        m["value"] = value
                        m["status"] = _status(value, "range", (PHASE_MIN_RAD, 0.0))
                c["status"] = "fail" if any(m["status"] == "fail" for m in c["measurements"]) else "pass"
                return C.key_str(key)
        raise AssertionError(key)

    def test_request_limits_are_the_ratified_bounds(self):
        with open(REQUEST_AC) as f:
            ac_req = json.load(f)
        with open(REQUEST_OP) as f:
            op_req = json.load(f)
        lim = {m["name"]: m.get("limits") for m in ac_req["measurements"] + op_req["measurements"]}
        self.assertEqual(lim["av0_db"], {"min": 37.8})
        self.assertEqual(lim["gbw_hz"], {"min": 4.74e6})
        self.assertEqual(lim["ivdd_total_a"], {"max": 119.7e-6})
        # Two-sided: min alone would pass a wrapped unstable corner.
        self.assertEqual(set(lim["phase_at_ugf_rad"]), {"min", "max"})
        self.assertAlmostEqual(lim["phase_at_ugf_rad"]["min"], PHASE_MIN_RAD, places=15)
        self.assertEqual(lim["phase_at_ugf_rad"]["max"], 0.0)

    def test_wrapped_unstable_corner_fails_the_tool_verdict(self):
        # PM = -10 deg: continuous phase -190 deg, vp() reads +170 deg.
        phi = _wrap_rad(math.radians(-10.0 - 180.0))
        self.assertAlmostEqual(math.degrees(phi), 170.0, places=9)
        self.assertEqual(_status(phi, "min", PHASE_MIN_RAD), "pass")  # the min-only hole
        self.assertEqual(_status(phi, "range", (PHASE_MIN_RAD, 0.0)), "fail")
        # The verdict equals PM >= 60 deg across PM in (-180, 180] deg.
        for pm in [x * 0.5 for x in range(-359, 361)]:
            got = _status(_wrap_rad(math.radians(pm - 180.0)), "range", (PHASE_MIN_RAD, 0.0)) == "pass"
            self.assertEqual(got, pm >= 60.0, pm)

    def test_wrapped_unstable_corner_is_flagged_by_the_comparison(self):
        ac, op = self.envs()
        k = C.expected_keys()[7]
        pid = self._set_phase(ac, k, _wrap_rad(math.radians(-10.0 - 180.0)))
        rep = self.run_compare(ac, op)
        self.assertIn(f"{pid} pm_deg", "\n".join(rep["out_of_tolerance"]))
        self.assertEqual(rep["status"], "disagree")

    def test_straddle_interpolation_near_zero_pm_is_caught_by_the_comparison(self):
        # Harness: PM 0.5 deg (continuous phase -179.5 deg, a fail). Tool: the
        # bracketing points straddled the wrap and .meas interpolated to
        # -100 deg, which passes [-120, 0]. The tool verdict alone is wrong;
        # the comparison must name the point and refuse to agree.
        ac, op = self.envs()
        k = C.expected_keys()[3]
        harness = copy.deepcopy(self.harness)
        harness[k]["pm_deg"] = 0.5
        pid = self._set_phase(ac, k, math.radians(-100.0))
        rep = self.run_compare(ac, op, harness)
        self.assertIn(f"{pid} pm_deg", "\n".join(rep["out_of_tolerance"]))
        d = [x for x in rep["bound_verdict_disagreements"] if x["point"] == pid]
        self.assertEqual(len(d), 1)
        self.assertEqual(d[0]["row"], "phase_margin")
        self.assertFalse(d[0]["explained_by_tolerance"])
        self.assertEqual(rep["status"], "disagree")


class TestCli(Base):
    def test_validate_and_compare_exit_codes(self):
        ac, op = self.envs()
        with tempfile.TemporaryDirectory() as d:
            pa, po, pj = (os.path.join(d, n) for n in ("ac.json", "op.json", "cmp.json"))
            _write(pa, json.dumps(_with_closure(ac)))
            _write(po, json.dumps(_with_closure(op)))
            self.assertEqual(C.main(["validate", "--kind", "ac", pa]), 0)
            self.assertEqual(C.main(["validate", "--kind", "op", pa]), 2)  # wrong kind: OP names absent
            args = ["compare", "--ac", pa, "--op", po, "--harness-csv", HARNESS_CSV,
                    "--harness-ac-dir", HARNESS_AC_DIR, "--json-out", pj, "--provenance", "klt=test"]
            self.assertEqual(C.main(args), 0)
            rep = json.loads(_read(pj))
            self.assertEqual(rep["provenance"], {"klt": "test"})
            self.assertEqual(len(rep["inputs"]["ac_envelope"]["sha256"]), 64)
            ac["corners"][3]["measurements"][0]["value"] += 1.0
            _write(pa, json.dumps(ac))
            self.assertEqual(C.main(args), 1)
            ac["corners"].pop()
            ac["corner_count"] -= 1
            _write(pa, json.dumps(ac))
            self.assertEqual(C.main(args), 2)

    def test_klt_measured_baseline_needs_no_dc_columns_or_raw_sweeps(self):
        # A klt-measured record (summarize_klt.py) carries the four ratified
        # rows only, and has no raw sweeps to derive a GBW method bias from.
        ac, op = self.envs()
        with tempfile.TemporaryDirectory() as d:
            pa, po, pj = (os.path.join(d, n) for n in ("ac.json", "op.json", "cmp.json"))
            # The record under records/, its netlist snapshot beside it.
            pb = os.path.join(d, "records", "base.csv")
            snapshot = os.path.join(d, "netlist-snapshots", "base", "opamp_core.spice")
            os.makedirs(os.path.dirname(pb))
            os.makedirs(os.path.dirname(snapshot))
            shutil.copyfile(os.path.join(BENCH, "netlist-snapshots", HARNESS_ID, "opamp_core.spice"), snapshot)
            _write(pa, json.dumps(_with_closure(ac)))
            _write(po, json.dumps(_with_closure(op)))
            with open(pb, "w", newline="") as f:
                w = csv.writer(f)
                w.writerow(["point_id", "corner", "temp_c", "vdd_v", "av0_db", "gbw_hz", "pm_deg", "iq_a"])
                for r in self.rows:
                    w.writerow([r["point_id"], r["corner"], r["temp_c"], r["vdd_v"], r["av0_db"],
                                r["gbw_hz"], r["pm_deg"], r["ivdd_total_a"]])
            base = C.load_harness_csv(pb)
            self.assertNotIn("op_pass", base[C.expected_keys()[0]])
            # iq_a is the record's spelling of ivdd_total_a.
            args = ["compare", "--ac", pa, "--op", po, "--harness-csv", pb, "--json-out", pj]
            rc = C.main(args)
            rep = json.loads(_read(pj))
            # run_cli skips an optional input that was not given, so the key is
            # absent rather than carrying a null path (issue #357).
            self.assertNotIn("harness_ac_dir", rep["inputs"])
            self.assertNotIn("method_bias", rep["points"][0]["metrics"]["gbw_hz"])
            self.assertNotIn("vout_dc_v", rep["points"][0]["metrics"])
            self.assertEqual(rc, 0 if rep["status"] == "agree" else 1)


class TestBaselineIdentity(Base):
    """The baseline is a control for its own design netlist only (issue #761).

    An identity that cannot be read is never taken for another circuit: each
    of those controls must refuse (exit 2) and write no report, since a
    report here would be published as evidence.
    """

    @staticmethod
    def cli(args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            rc = C.main(args)
        return rc, out.getvalue()

    def stage(self, ac_env, op_env):
        """The two envelopes written to a private dir: their paths, and a report path."""
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        pa, po, pj = (os.path.join(d, n) for n in ("ac.json", "op.json", "cmp.json"))
        _write(pa, json.dumps(ac_env))
        _write(po, json.dumps(op_env))
        return pa, po, pj

    def compare(self, ac_env, op_env, harness_csv):
        """compare's (exit status, report or None, output) on two envelopes."""
        pa, po, pj = self.stage(ac_env, op_env)
        rc, out = self.cli(["compare", "--ac", pa, "--op", po, "--harness-csv", harness_csv, "--json-out", pj])
        return rc, (json.loads(_read(pj)) if os.path.exists(pj) else None), out

    def staged_baseline(self, snapshot=True):
        """The pinned baseline copied under a private records/, with or without its snapshot."""
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        csv_path = os.path.join(d, "records", f"{PINNED_ID}.csv")
        os.makedirs(os.path.dirname(csv_path))
        shutil.copyfile(PINNED_CSV, csv_path)
        if snapshot:
            os.makedirs(os.path.join(d, "netlist-snapshots", PINNED_ID))
            shutil.copyfile(PINNED_SNAPSHOT, os.path.join(d, "netlist-snapshots", PINNED_ID, "opamp_core.spice"))
        return csv_path

    def test_another_netlist_is_not_compared_and_exits_0(self):
        # The floating-inn numbers sit 0.2 to 1.8 dB from the pinned record's:
        # joined, every point would be out of tolerance. On another netlist
        # none is, and the runner may exit 0.
        rc, rep, out = self.compare(*floating_inn_envs(OTHER_DUT_SHA256), PINNED_CSV)
        self.assertEqual(rc, 0, out)
        self.assertEqual(rep["status"], "not_compared")
        self.assertEqual(rep["points_compared"], 0)
        self.assertEqual((rep["points"], rep["out_of_tolerance"], rep["bound_verdict_disagreements"]), ([], [], []))
        self.assertEqual(rep["unexplained_bound_verdict_disagreements"], 0)
        self.assertIn("compare: no point compared, status not_compared", out)
        self.assertIn("NOT COMPARED:", out)
        self.assertNotIn("OUT OF TOLERANCE", out)
        self.assertNotIn("harness worst", out)

    def test_not_compared_report_names_both_netlists_and_the_tool_verdicts(self):
        _, rep, out = self.compare(*floating_inn_envs(OTHER_DUT_SHA256), PINNED_CSV)
        nc, = rep["not_compared"]
        self.assertEqual(nc["baseline"], {"record": PINNED_CSV, "netlist": PINNED_SNAPSHOT, "sha256": PINNED_DUT_SHA256})
        self.assertEqual(nc["simulated"], {"netlist": DUT, "sha256": OTHER_DUT_SHA256})
        self.assertIn("another design netlist", nc["reason"])
        self.assertIn(PINNED_DUT_SHA256, out)
        self.assertIn(OTHER_DUT_SHA256, out)
        for row, (_hcol, _metric, kind, bound) in C.BOUNDS.items():
            self.assertEqual(rep["rows"][row]["bound"], {kind: bound})
            self.assertNotIn("harness_worst", rep["rows"][row])
            self.assertEqual(rep["rows"][row]["tool"]["measurement"], C.ROW_TOOL_MEASUREMENT[row][1])
        self.assertEqual(rep["schema"], "sg13g2-opamp/open-loop-ac/klt-compare/1")

    def test_same_netlist_with_a_real_disagreement_still_fails(self):
        # The same envelopes on the baseline's own netlist: the join runs and
        # refuses, exactly as before the identity check existed.
        ac, op = floating_inn_envs(PINNED_DUT_SHA256)
        rc, rep, out = self.compare(ac, op, PINNED_CSV)
        self.assertEqual(rc, 1, out)
        self.assertEqual(rep["status"], "disagree")
        self.assertEqual(rep["points_compared"], 45)
        self.assertNotIn("not_compared", rep)
        self.assertEqual(sum(" av0_db:" in s for s in rep["out_of_tolerance"]), 45, rep["out_of_tolerance"][:3])
        self.assertIn("compare: 45 points, status disagree", out)
        self.assertNotIn("NOT COMPARED", out)

    def test_same_netlist_agrees_and_exits_0(self):
        rc, rep, out = self.compare(*pinned_envs(), PINNED_CSV)
        self.assertEqual(rc, 0, out)
        self.assertEqual(rep["status"], "agree")
        self.assertEqual((rep["points_compared"], rep["out_of_tolerance"]), (45, []))

    def test_missing_baseline_snapshot_is_an_input_error(self):
        csv_path = self.staged_baseline(snapshot=False)
        rc, rep, out = self.compare(*floating_inn_envs(OTHER_DUT_SHA256), csv_path)
        self.assertEqual(rc, 2, out)
        self.assertIsNone(rep)
        self.assertIn(f"netlist snapshot {os.path.join(os.path.dirname(os.path.dirname(csv_path)), 'netlist-snapshots', PINNED_ID, 'opamp_core.spice')} is missing", out)

    def test_envelope_without_a_dut_hash_is_an_input_error(self):
        def drop_closure(env, _op):
            env.pop("environment")

        def drop_dut(env, _op):
            env["environment"]["netlist_closure"].pop()

        def bad_hash(env, _op):
            env["environment"]["netlist_closure"][1]["sha256"] = "not-a-sha256"

        def two_duts(ac, _op):
            ac["environment"]["netlist_closure"][1]["sha256"] = PINNED_DUT_SHA256

        for name, mutate in (("no closure", drop_closure), ("closure without the DUT", drop_dut),
                             ("malformed DUT hash", bad_hash), ("AC and OP of two DUTs", two_duts)):
            with self.subTest(name):
                ac, op = floating_inn_envs(OTHER_DUT_SHA256)
                mutate(ac, op)
                rc, rep, out = self.compare(ac, op, PINNED_CSV)
                self.assertEqual(rc, 2, out)
                self.assertIsNone(rep)
                self.assertNotIn("NOT COMPARED", out)

    def test_note_follows_the_report_status(self):
        # The runner's exit-0 note is read off the completed comparison; a
        # report that is not an exit-0 one, or cannot be read, gives none.
        path = os.path.join(tempfile.mkdtemp(), "compare.json")
        self.addCleanup(shutil.rmtree, os.path.dirname(path))
        for status, rc_want, text in (("agree", 0, "within tolerance"), ("not_compared", 0, "NOT compared"),
                                      ("disagree", 2, "no closing note")):
            with self.subTest(status):
                _write(path, json.dumps({"status": status, "provenance": {"baseline_record": PINNED_ID}}))
                rc, out = self.cli(["note", path])
                self.assertEqual(rc, rc_want, out)
                self.assertIn(text, out)
        os.unlink(path)
        self.assertEqual(self.cli(["note", path])[0], 2)

    def replay(self, record_id):
        klt = os.path.join(HERE, "records")
        pj = os.path.join(tempfile.mkdtemp(), "compare.json")
        self.addCleanup(shutil.rmtree, os.path.dirname(pj))
        rc, out = self.cli(["compare", "--ac", f"{klt}/{record_id}.ac.sim.json",
                            "--op", f"{klt}/{record_id}.op.sim.json",
                            "--harness-csv", PINNED_CSV, "--json-out", pj])
        return rc, json.loads(_read(pj)), out

    def test_committed_same_netlist_record_replays_as_committed(self):
        # 20261016-161057-8caa272 simulated the pinned baseline's own netlist:
        # the join runs as before and reproduces the committed record exactly.
        record = "20261016-161057-8caa272"
        rc, rep, out = self.replay(record)
        committed = json.loads(_read(os.path.join(HERE, "records", f"{record}.compare.json")))
        self.assertEqual(committed["status"], "agree")
        self.assertEqual(rc, 0, out)
        self.assertEqual(_body(rep), _body(committed))

    def test_committed_other_netlist_record_is_now_not_compared(self):
        # 20261224-223422-47ee3d29 simulated the drawn netlist. Its committed
        # compare record says `disagree` and stays as committed (append-only);
        # the same envelopes are now not compared with the lumped-netlist baseline.
        record = "20261224-223422-47ee3d29"
        rc, rep, out = self.replay(record)
        committed = json.loads(_read(os.path.join(HERE, "records", f"{record}.compare.json")))
        self.assertEqual(committed["status"], "disagree")
        self.assertEqual(rc, 0, out)
        self.assertEqual(rep["status"], "not_compared")
        self.assertEqual((rep["points_compared"], rep["out_of_tolerance"]), (0, []))
        nc, = rep["not_compared"]
        self.assertEqual(nc["baseline"]["sha256"], PINNED_DUT_SHA256)
        self.assertNotEqual(nc["simulated"]["sha256"], PINNED_DUT_SHA256)
        for row in C.BOUNDS:
            self.assertEqual(rep["rows"][row]["tool"], committed["rows"][row]["tool"])


if __name__ == "__main__":
    unittest.main()
