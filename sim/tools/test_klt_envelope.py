"""Negative controls for klt_envelope.py, the shared envelope gate (offline).

    python3 -m unittest discover -s sim/tools -p 'test_klt_envelope.py' -v

The fixtures are minimal synthetic `klt sim`-shaped envelopes on the ratified
grid; nothing here is evidence about the circuit. Each bench's own
sim/*/klt/test_compare.py still drives this gate through its compare.py with
fixtures built from that bench's committed harness record; this file pins the
shared behaviour once -- in particular the exact message strings, since
compare.py's stderr and exit status are what the bench runners act on.
"""

import contextlib
import copy
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import klt_envelope as E  # noqa: E402

MEAS = ("a", "b")


def _envelope(keys=None, values=None):
    corners = []
    for p, t, v in keys if keys is not None else E.expected_keys():
        corners.append({
            "corner_id": f"{p}/vdd={v:.3f}/{t}C", "process": p, "temperature_c": float(t),
            "supply_v": {"vdd": v, "vinp": v / 2}, "status": "pass",
            "measurements": [{"name": n, "value": (values or {}).get(n, 1.0), "status": "pass"}
                             for n in MEAS],
        })
    return {"status": "pass", "corner_count": len(corners), "corners": corners,
            "coverage": {"nothing_checked": False, "skipped": []}}


TT = ("mos_tt", 27, 1.2)


def _corner(env, key=TT):
    for c in env["corners"]:
        if E.make_key(c["process"], c["temperature_c"], c["supply_v"]["vdd"]) == key:
            return c
    raise KeyError(key)


class TestGrid(unittest.TestCase):
    def test_grid_is_45_unique_points(self):
        keys = E.expected_keys()
        self.assertEqual(len(keys), 45)
        self.assertEqual(len(set(keys)), 45)
        self.assertEqual(keys[0], ("mos_tt", -40, 1.08))

    def test_make_key_normalises(self):
        self.assertEqual(E.make_key("mos_ss", "-40.0", "1.0800000001"), ("mos_ss", -40, 1.08))
        self.assertEqual(E.make_key("mos_ff", 124.6, 1.32), ("mos_ff", 125, 1.32))

    def test_key_str_is_the_harness_point_id(self):
        self.assertEqual(E.key_str(("mos_fs", 125, 1.08)), "mos_fs_125C_1.08V")
        self.assertEqual(E.key_str(("mos_ss", -40, 1.2)), "mos_ss_-40C_1.20V")

    def test_check_grid_names_missing_and_extra(self):
        keys = [k for k in E.expected_keys() if k != TT] + [("mos_xx", 27, 1.2)]
        problems = []
        E.check_grid(keys, "lbl", problems)
        self.assertEqual(problems, ["mos_tt_27C_1.20V: missing from lbl",
                                    "mos_xx_27C_1.20V: not a point of the ratified grid"])

    def test_finite(self):
        self.assertTrue(E.finite(1) and E.finite(-2.5))
        for x in (None, True, False, float("nan"), float("inf"), "1.0"):
            self.assertFalse(E.finite(x), x)

    def test_sha256_file(self):
        with tempfile.NamedTemporaryFile("wb", delete=False) as f:
            f.write(b"abc")
        self.addCleanup(os.unlink, f.name)
        self.assertEqual(E.sha256_file(f.name),
                         "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad")


class TestIndexEnvelope(unittest.TestCase):
    def index(self, env, **kw):
        return E.index_envelope(env, "lbl", MEAS, **kw)

    def fails(self, env, msg, **kw):
        with self.assertRaises(E.InputError) as cm:
            self.index(env, **kw)
        self.assertEqual(str(cm.exception), msg)

    def test_baseline_indexes_every_point(self):
        out = self.index(_envelope())
        self.assertEqual(set(out), set(E.expected_keys()))
        self.assertEqual(out[TT], {"a": 1.0, "a__status": "pass", "b": 1.0, "b__status": "pass"})

    def test_reordered_is_equivalent(self):
        env = _envelope()
        env["corners"].reverse()
        self.assertEqual(self.index(env), self.index(_envelope()))

    def test_envelope_level_refusals(self):
        self.fails([], "lbl: not a JSON object")
        env = _envelope(); env["error"] = "boom"
        self.fails(env, "lbl: klt error envelope: boom")
        env = _envelope(); del env["corners"]
        self.fails(env, "lbl: no corners[] array")
        env = _envelope(); env["corner_count"] = 44
        self.fails(env, "lbl: corner_count 44 != len(corners) 45")
        env = _envelope(); del env["coverage"]
        self.fails(env, "lbl: no coverage block")
        env = _envelope(); env["coverage"]["nothing_checked"] = None
        self.fails(env, "lbl: coverage.nothing_checked is None, expected false")
        env = _envelope(); env["coverage"]["skipped"] = ["x", "y"]
        self.fails(env, "lbl: coverage.skipped is non-empty (2 item(s)), e.g. x")
        env = _envelope(); env["status"] = "inconclusive"
        self.fails(env, "lbl: aggregate status 'inconclusive' -- only a complete pass/fail run is evidence")

    def test_missing_duplicate_extra_point(self):
        env = _envelope([k for k in E.expected_keys() if k != TT])
        self.fails(env, "lbl: mos_tt_27C_1.20V: missing from lbl")
        env = _envelope(E.expected_keys() + [TT])
        self.fails(env, "lbl: mos_tt_27C_1.20V: duplicate corner")
        env = _envelope(E.expected_keys() + [("mos_tt", 27, 1.5)])
        self.fails(env, "lbl: mos_tt_27C_1.50V: not a point of the ratified grid")

    def test_corner_level_refusals_are_collected_in_order(self):
        env = _envelope()
        c = _corner(env)
        c["supply_v"]["vinp"] = 0.5
        c["status"] = "error"
        c["measurements"][1]["value"] = float("nan")
        c["measurements"].append(copy.deepcopy(c["measurements"][0]))
        self.fails(env, "lbl: mos_tt_27C_1.20V: vinp 0.5 != vdd/2 (1.2/2); "
                        "mos_tt_27C_1.20V: corner status 'error'; "
                        "mos_tt_27C_1.20V: measurement a reported twice; "
                        "mos_tt_27C_1.20V: measurement b value nan is missing or non-finite")

    def test_non_numeric_supply_is_a_problem_line(self):
        for field in ("vdd", "vinp"):
            for bad in (None, "hot"):
                env = _envelope()
                c = _corner(env)
                c["supply_v"][field] = bad
                c["status"] = "error"
                self.fails(env, f"lbl: mos_tt/vdd=1.200/27C: supply_v.{field} {bad!r} is missing or non-numeric; "
                                "mos_tt_27C_1.20V: missing from lbl")
        env = _envelope()
        for c in env["corners"]:
            c["supply_v"]["vcm"] = c["supply_v"].pop("vinp")
        _corner(env)["supply_v"]["vcm"] = "hot"
        self.fails(env, "lbl: mos_tt/vdd=1.200/27C: supply_v.vcm 'hot' is missing or non-numeric; "
                        "mos_tt_27C_1.20V: missing from lbl", supply_key="vcm")
        env = _envelope()
        c = _corner(env)
        c["supply_v"]["vdd"] = "1.2"
        c["supply_v"]["vinp"] = "0.6"
        self.assertIn(TT, self.index(env))
        env = _envelope(E.expected_keys() + [TT])
        env["corners"][-1]["supply_v"]["vinp"] = None
        self.fails(env, "lbl: mos_tt_27C_1.20V: duplicate corner")

    def test_missing_supply_and_measurement(self):
        env = _envelope()
        del _corner(env)["supply_v"]["vinp"]
        self.fails(env, "lbl: mos_tt/vdd=1.200/27C: missing process or supply_v.vdd/vinp; "
                        "mos_tt_27C_1.20V: missing from lbl")
        env = _envelope()
        _corner(env)["measurements"].pop()
        self.fails(env, "lbl: mos_tt_27C_1.20V: measurement b missing")
        env = _envelope()
        _corner(env)["measurements"][0]["value"] = None
        self.fails(env, "lbl: mos_tt_27C_1.20V: measurement a value None is missing or non-finite")

    def test_bad_temperature_is_a_problem_line(self):
        for bad in (None, "hot", float("nan"), float("inf")):
            env = _envelope()
            _corner(env)["temperature_c"] = bad
            self.fails(env, f"lbl: mos_tt/vdd=1.200/27C: temperature_c {bad!r} is missing or non-numeric; "
                            "mos_tt_27C_1.20V: missing from lbl")
        env = _envelope()
        del _corner(env)["temperature_c"]
        self.fails(env, "lbl: mos_tt/vdd=1.200/27C: temperature_c None is missing or non-numeric; "
                        "mos_tt_27C_1.20V: missing from lbl")
        env = _envelope()
        _corner(env)["temperature_c"] = "27.0"
        self.assertIn(TT, self.index(env))

    def test_reject_statuses_hook(self):
        env = _envelope()
        _corner(env)["measurements"][0]["status"] = "skipped"
        # Without the hook a finite value with any status is indexed as-is.
        self.assertEqual(self.index(env)[TT]["a__status"], "skipped")
        self.fails(env, "lbl: mos_tt_27C_1.20V: measurement a status 'skipped'",
                   reject_statuses=("skipped", "error"))

    def test_corner_check_hook(self):
        seen = []

        def check(k, vals, problems):
            seen.append(k)
            if vals.get("a", 0) > 1:
                problems.append(f"{E.key_str(k)}: a too big")

        self.index(_envelope(), corner_check=check)
        self.assertEqual(len(seen), 45)
        env = _envelope()
        _corner(env)["measurements"][0]["value"] = 2.0
        self.fails(env, "lbl: mos_tt_27C_1.20V: a too big", corner_check=check)

    def test_accept_statuses(self):
        env = _envelope()
        _corner(env)["measurements"][0]["status"] = None
        self.assertIsNone(self.index(env)[TT]["a__status"])
        self.fails(env, "lbl: mos_tt_27C_1.20V: measurement a status None", accept_statuses=("pass", "fail"))
        _corner(env)["measurements"][0]["status"] = "fail"
        self.assertEqual(self.index(env, accept_statuses=("pass", "fail"))[TT]["a__status"], "fail")

    def test_supply_key(self):
        env = _envelope()
        for c in env["corners"]:
            c["supply_v"]["vcm"] = c["supply_v"].pop("vinp")
        self.assertEqual(len(self.index(env, supply_key="vcm")), 45)
        _corner(env)["supply_v"]["vcm"] = 0.5
        self.fails(env, "lbl: mos_tt_27C_1.20V: vcm 0.5 != vdd/2 (1.2/2)", supply_key="vcm")
        del _corner(env)["supply_v"]["vcm"]
        self.fails(env, "lbl: mos_tt/vdd=1.200/27C: missing process or supply_v.vdd/vcm; "
                        "mos_tt_27C_1.20V: missing from lbl", supply_key="vcm")

    def test_points(self):
        nominal = [TT]
        self.assertEqual(list(self.index(_envelope(nominal), points=nominal)), nominal)
        self.fails(_envelope(), "lbl: " + "; ".join(
            f"{E.key_str(k)}: unexpected point (not in the requested point set)"
            for k in sorted(set(E.expected_keys()) - {TT})), points=nominal)
        self.fails(_envelope([]), "lbl: mos_tt_27C_1.20V: missing from lbl", points=nominal)

    def test_envelope_check_hook(self):
        def check(env, label, problems):
            if env.get("x") == "raise":
                raise E.InputError(f"{label}: x raised")
            if env.get("x"):
                problems.append(f"x is {env['x']}")

        env = _envelope()
        self.assertEqual(len(self.index(env, envelope_check=check)), 45)
        env["x"] = "raise"
        self.fails(env, "lbl: x raised", envelope_check=check)
        # Appended problems come before every per-corner problem.
        env["x"] = "set"
        _corner(env)["status"] = "error"
        self.fails(env, "lbl: x is set; mos_tt_27C_1.20V: corner status 'error'", envelope_check=check)

    def test_measurement_check_hook(self):
        seen = []

        def check(k, n, m, v, problems):
            seen.append((k, n, v))
            if v > 1:
                problems.append(f"{E.key_str(k)}: {n} too big")
                return False
            return True

        self.index(_envelope(), measurement_check=check)
        self.assertEqual(len(seen), 90)
        env = _envelope()
        c = _corner(env)
        c["measurements"][0]["value"] = 2.0
        c["measurements"][1]["value"] = float("nan")  # finiteness is checked before the hook
        self.fails(env, "lbl: mos_tt_27C_1.20V: a too big; "
                        "mos_tt_27C_1.20V: measurement b value nan is missing or non-finite",
                   measurement_check=check)


class TestNominalPvtSummaryDiagnostics(unittest.TestCase):
    """Issue #709: `info_ok` admits klt's `info` narration -- the aggregate count it raises included
    -- and still refuses a corner carrying `blocking_diagnostics`; without it any diagnostic-bearing
    corner count is refused, as before."""
    INFO = {"severity": "info", "code": "dc_homotopy_recovery", "message": "DC operating point recovered"}
    BLOCKING = (
        {"severity": "warning", "code": "inconclusive", "message": "graded inconclusive"},
        {"severity": "error", "code": "singular_matrix", "message": "singular matrix"},
        {"code": "nonconvergence", "message": "a record that declares no severity"},
    )

    @staticmethod
    def envelope(diagnostics=()):
        env = _envelope()
        env.update(passed=45, failed=0, errored=0, inconclusive=0,
                   diagnostic_counts={"by_code": {}, "by_severity": {}, "corners_with_diagnostics": 0})
        for corner in env["corners"]:
            corner["diagnostics"] = [dict(d) for d in diagnostics]
        return env

    @staticmethod
    def roll_up(env):
        counts = env["diagnostic_counts"]
        counts["corners_with_diagnostics"] = sum(1 for c in env["corners"] if c["diagnostics"])
        for c in env["corners"]:
            for d in c["diagnostics"]:
                counts["by_code"][d["code"]] = counts["by_code"].get(d["code"], 0) + 1
                if "severity" in d:
                    counts["by_severity"][d["severity"]] = counts["by_severity"].get(d["severity"], 0) + 1
        return env

    def check(self, env, **kw):
        E.check_nominal_pvt_summary(env, len(E.expected_keys()), **kw)

    def refused(self, env, msg, **kw):
        with self.assertRaises(E.InputError) as cm:
            self.check(env, **kw)
        self.assertEqual(str(cm.exception), msg)

    def test_without_info_ok_any_diagnostic_count_is_refused(self):
        self.refused(self.roll_up(self.envelope([self.INFO])), "corners carry diagnostics")
        self.check(self.envelope())

    def test_info_ok_admits_info_narration(self):
        self.check(self.roll_up(self.envelope([self.INFO])), info_ok=True)

    def test_info_ok_refuses_a_blocking_diagnostic_naming_the_corner(self):
        for record in self.BLOCKING:
            with self.subTest(code=record["code"]):
                env = self.envelope([self.INFO])
                _corner(env)["diagnostics"].append(dict(record))
                self.refused(env, f"corners carry blocking diagnostics (1 corner(s), e.g. {_corner(env)['corner_id']})",
                             info_ok=True)
        env = self.envelope()
        for corner in env["corners"]:
            corner["diagnostics"] = [dict(self.BLOCKING[0])]
        self.roll_up(env)
        self.refused(env, f"corners carry blocking diagnostics (45 corner(s), e.g. {env['corners'][0]['corner_id']})",
                     info_ok=True)

    def test_a_missing_counts_block_is_refused_in_both_modes(self):
        for info_ok in (False, True):
            for counts in ("absent", []):
                with self.subTest(info_ok=info_ok, counts=counts):
                    env = self.envelope()
                    if counts == "absent":
                        del env["diagnostic_counts"]
                    else:
                        env["diagnostic_counts"] = counts
                    self.refused(env, "corners carry diagnostics", info_ok=info_ok)


class TestReadEnvelope(unittest.TestCase):
    def test_read_and_unreadable(self):
        with tempfile.TemporaryDirectory() as d:
            good = os.path.join(d, "good.json")
            with open(good, "w") as f:
                json.dump(_envelope(), f)
            self.assertEqual(E.read_envelope(good)["corner_count"], 45)
            bad = os.path.join(d, "bad.json")
            with open(bad, "w") as f:
                f.write("{")
            with self.assertRaises(E.InputError) as cm:
                E.read_envelope(bad)
            self.assertTrue(str(cm.exception).startswith(f"{bad}: unreadable envelope ("))
            with self.assertRaises(E.InputError):
                E.read_envelope(os.path.join(d, "absent.json"))


class TestCliScaffold(unittest.TestCase):
    TABLE = {"m": {"abs": 0.5, "rel": 0.1}}

    def test_tol(self):
        self.assertEqual(E.tol(self.TABLE, "m", -10.0), 0.5 + 0.1 * 10.0)
        with self.assertRaises(KeyError):
            E.tol(self.TABLE, "x", 1.0)

    def test_summary_tail(self):
        rep = {"out_of_tolerance": ["p1", "p2"], "bound_verdict_disagreements": [{"k": 1}]}
        self.assertEqual(E.summary_tail(["head"], rep),
                         ["head", "  OUT OF TOLERANCE: p1", "  OUT OF TOLERANCE: p2",
                          "  VERDICT DISAGREES: {'k': 1}"])
        self.assertEqual(E.summary_tail([], {"out_of_tolerance": [], "bound_verdict_disagreements": []}), [])

    def _index(self, env, label):
        return E.index_envelope(env, label, MEAS)

    def _cli(self, argv, status="agree"):
        def run(a, tool, env):
            if a.extra == "boom":
                raise E.InputError("boom")
            return {"status": status}
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = E.run_cli(argv, description="d", compare_help="h",
                           harness_args=(("--extra", {"required": True}),),
                           index_fn=self._index, run=run,
                           inputs=(("extra", "extra", False),),
                           summary=lambda rep: f"S {rep['status']}")
        return rc, out.getvalue(), err.getvalue()

    def _good(self, d):
        good = os.path.join(d, "good.json")
        with open(good, "w") as f:
            json.dump(_envelope(), f)
        return good

    def test_load_envelope(self):
        with tempfile.TemporaryDirectory() as d:
            env, idx = E.load_envelope(self._good(d), self._index)
            self.assertEqual(env["corner_count"], 45)
            self.assertEqual(len(idx), 45)

    def test_validate_and_compare(self):
        with tempfile.TemporaryDirectory() as d:
            good = self._good(d)
            rc, out, _ = self._cli(["validate", good])
            self.assertEqual((rc, out), (0, f"validate: {good}: 45 corners, status {_envelope().get('status')}, ok\n"))
            rep_path = os.path.join(d, "r.json")
            argv = ["compare", "--envelope", good, "--extra", "x"]
            rc, out, _ = self._cli(argv + ["--json-out", rep_path, "--provenance", "k=v", "--provenance", "a=b=c"])
            self.assertEqual((rc, out), (0, "S agree\n"))
            with open(rep_path) as f:
                text = f.read()
            rep = json.loads(text)
            self.assertEqual(text, json.dumps(rep, indent=2) + "\n")
            self.assertEqual(rep["provenance"], {"k": "v", "a": "b=c"})
            self.assertEqual(list(rep["inputs"]), ["envelope", "extra"])
            self.assertEqual(rep["inputs"]["envelope"], {"path": good, "sha256": E.sha256_file(good)})
            self.assertEqual(rep["inputs"]["extra"], {"path": "x"})
            self.assertEqual(self._cli(argv, status="disagree")[0], 1)

    def test_ok_statuses_admits_a_skipped_comparison(self):
        with tempfile.TemporaryDirectory() as d:
            argv = ["compare", "--envelope", self._good(d), "--extra", "x"]
            self.assertEqual(self._cli(argv, status="not_compared")[0], 1)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = E.run_cli(argv, description="d", compare_help="h",
                               harness_args=(("--extra", {"required": True}),),
                               index_fn=self._index, run=lambda a, tool, env: {"status": "not_compared"},
                               inputs=(), summary=lambda rep: f"S {rep['status']}",
                               ok_statuses=("agree", "not_compared"))
            self.assertEqual((rc, out.getvalue()), (0, "S not_compared\n"))

    def test_input_error_exits_2(self):
        with tempfile.TemporaryDirectory() as d:
            rc, out, err = self._cli(["compare", "--envelope", self._good(d), "--extra", "boom"])
            self.assertEqual((rc, out, err), (2, "", "compare.py: boom\n"))
            absent = os.path.join(d, "absent.json")
            rc, out, err = self._cli(["validate", absent])
            self.assertEqual((rc, out), (2, ""))
            self.assertTrue(err.startswith(f"compare.py: {absent}: unreadable envelope ("))

    def test_common_args_reach_both_subcommands_and_the_gate(self):
        sets = {"all": None, "tt": [TT]}

        def index(env, label, points):
            return E.index_envelope(env, label, MEAS, points=sets[points])

        def cli(argv):
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                rc = E.run_cli(argv, description="d", compare_help="h",
                               harness_args=(("--extra", {"required": True}),),
                               common_args=(("--points", {"choices": sorted(sets), "default": "all"}),),
                               index_fn=index, run=lambda a, tool, env: {"status": "agree", "n": len(tool)},
                               inputs=(), summary=lambda rep: f"S {rep['n']}", validate_noun="corner(s)")
            return rc, out.getvalue(), err.getvalue()

        with tempfile.TemporaryDirectory() as d:
            one = os.path.join(d, "one.json")
            with open(one, "w") as f:
                json.dump(_envelope([TT]), f)
            self.assertEqual(cli(["validate", one, "--points", "tt"])[:2], (0, f"validate: {one}: 1 corner(s), status pass, ok\n"))
            self.assertEqual(cli(["validate", one])[0], 2)
            self.assertEqual(cli(["compare", "--envelope", one, "--extra", "x", "--points", "tt"])[:2], (0, "S 1\n"))

    # issue #367: the validate-only arg hook. A validate_args entry with
    # required=True restores the pre-#360 --kind contract: omission is a
    # one-line argparse error, the flag is not accepted on compare at all, and
    # the compare path's gate runs on the fixed compare_index_kw instead.

    def _kind_cli(self, index, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                rc = E.run_cli(argv, description="d", compare_help="h",
                               harness_args=(("--extra", {"required": True}),),
                               validate_args=(("--kind", {"choices": ("ac", "op"), "required": True}),),
                               compare_index_kw={"kind": "ac"},
                               index_fn=index, run=lambda a, tool, env: {"status": "agree", "n": len(tool)},
                               inputs=(), summary=lambda rep: f"S {rep['n']}")
            except SystemExit as e:
                rc = e.code
        return rc, out.getvalue(), err.getvalue()

    def test_validate_args_required_on_validate(self):
        def index(env, label, kind):
            return E.index_envelope(env, label, MEAS)

        with tempfile.TemporaryDirectory() as d:
            one = os.path.join(d, "one.json")
            with open(one, "w") as f:
                json.dump(_envelope(), f)
            rc, out, err = self._kind_cli(index, ["validate", one])
            self.assertEqual((rc, out), (2, ""))
            self.assertIn("the following arguments are required: --kind", err)
            self.assertNotIn("measurement", err)  # not a 135-item gate report
            rc, out, _ = self._kind_cli(index, ["validate", one, "--kind", "ac"])
            self.assertEqual((rc, out), (0, f"validate: {one}: 45 corners, status pass, ok\n"))

    def test_validate_args_absent_from_compare(self):
        def index(env, label, kind):
            return E.index_envelope(env, label, MEAS)

        with tempfile.TemporaryDirectory() as d:
            one = os.path.join(d, "one.json")
            with open(one, "w") as f:
                json.dump(_envelope(), f)
            rc, out, err = self._kind_cli(index, ["compare", "--envelope", one, "--extra", "x", "--kind", "op"])
            self.assertEqual((rc, out), (2, ""))
            self.assertIn("unrecognized arguments: --kind op", err)
            rc, out, _ = self._kind_cli(index, ["compare", "--envelope", one, "--extra", "x"])
            self.assertEqual((rc, out), (0, "S 45\n"))

    def test_compare_index_kw_reach_the_gate(self):
        seen = []

        def index(env, label, kind):
            seen.append(kind)
            return E.index_envelope(env, label, MEAS)

        with tempfile.TemporaryDirectory() as d:
            one = os.path.join(d, "one.json")
            with open(one, "w") as f:
                json.dump(_envelope(), f)
            self.assertEqual(self._kind_cli(index, ["compare", "--envelope", one, "--extra", "x"])[:2],
                             (0, "S 45\n"))
            self.assertEqual(seen, ["ac"])
            self.assertEqual(self._kind_cli(index, ["validate", one, "--kind", "op"])[0], 0)
            self.assertEqual(seen, ["ac", "op"])

    def test_envelope_flag_and_key_reach_flag_stanza_and_metavar(self):
        err_text = []

        def cli(argv):
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                try:
                    rc = E.run_cli(argv, description="d", compare_help="h",
                                   harness_args=(("--extra", {"required": True}),),
                                   index_fn=self._index,
                                   run=lambda a, tool, env: {"status": "agree"},
                                   inputs=(), summary=lambda rep: f"S {rep['status']}",
                                   envelope_flag="--spec", envelope_key="spec_envelope")
                except SystemExit:
                    err_text.append(err.getvalue())
                    raise
            return rc, out.getvalue(), err.getvalue()

        with tempfile.TemporaryDirectory() as d:
            good = self._good(d)
            # compare accepts the envelope under the custom flag...
            rep_path = os.path.join(d, "r.json")
            self.assertEqual(cli(["compare", "--spec", good, "--extra", "x", "--json-out", rep_path])[:2],
                             (0, "S agree\n"))
            # ...keys the report's inputs stanza under the custom key (exact: no
            # default "envelope" entry may appear)...
            with open(rep_path) as f:
                rep = json.load(f)
            self.assertEqual(list(rep["inputs"]), ["spec_envelope"])
            self.assertEqual(rep["inputs"]["spec_envelope"],
                             {"path": good, "sha256": E.sha256_file(good)})
            self.assertEqual(len(rep["inputs"]["spec_envelope"]["sha256"]), 64)
            # ...and rejects the default flag: argparse exits rather than
            # returning 2, because --spec is the required one.
            with self.assertRaises(SystemExit):
                cli(["compare", "--envelope", good, "--extra", "x"])
            self.assertIn("the following arguments are required: --spec", err_text[-1])
            # The validate positional's dest is unchanged; only its metavar
            # follows the custom key (error line of the missing-positional error).
            with self.assertRaises(SystemExit):
                cli(["validate"])
            self.assertIn("the following arguments are required: spec_envelope", err_text[-1])


class TestCompareReports(unittest.TestCase):
    """The compare-report builders (issue #385): entry dict key order, the
    `{tv:.9g}` out-of-tolerance message and the tool-summary line format are
    pinned -- the benches' `*-compare/1` report schemas are evidence."""

    TOLS = {"m": {"abs": 0.5, "rel": 0.1, "unit": "V"}}

    def test_metric_entry(self):
        out = []
        e = E.metric_entry(self.TOLS, "m", 1.0, 1.0, out, "p1")
        self.assertEqual(list(e), ["harness", "tool", "delta", "rel_delta", "tolerance", "unit", "within"])
        self.assertEqual(e, {"harness": 1.0, "tool": 1.0, "delta": 0.0, "rel_delta": 0.0,
                             "tolerance": 0.6, "unit": "V", "within": True})
        self.assertEqual(out, [])
        e = E.metric_entry(self.TOLS, "m", 2.0, 1.0, out, "p1")
        self.assertFalse(e["within"])
        self.assertEqual(out, ["p1 m: tool 2 vs harness 1 (delta 1 V, tolerance 0.6)"])
        # a zero harness value: rel_delta is None, as the per-bench copies did
        e = E.metric_entry(self.TOLS, "m", 1.0, 0.0, out, "p1")
        self.assertIsNone(e["rel_delta"])
        self.assertEqual(out, ["p1 m: tool 2 vs harness 1 (delta 1 V, tolerance 0.6)",
                               "p1 m: tool 1 vs harness 0 (delta 1 V, tolerance 0.5)"])

    def test_tool_summary(self):
        env = {"measurements": [
            {"name": "a", "status": "pass", "limits": {"max": 2.0}, "worst_case": {"corner_id": "c"}},
            {"name": "other", "status": "pass", "limits": None, "worst_case": None},
            {"name": "b", "status": "fail", "limits": None, "worst_case": None},
        ]}
        self.assertEqual(E.tool_summary(env, ("a",)),
                         {"a": {"status": "pass", "limits": {"max": 2.0}, "worst_case": {"corner_id": "c"}}})
        self.assertEqual(E.tool_summary(env, ("b", "a")), {
            "a": {"status": "pass", "limits": {"max": 2.0}, "worst_case": {"corner_id": "c"}},
            "b": {"status": "fail", "limits": None, "worst_case": None}})
        self.assertEqual(E.tool_summary(env, ()), {})
        self.assertEqual(E.tool_summary({}, ("a",)), {})
        self.assertEqual(E.tool_summary({"measurements": None}, ("a",)), {})

    def test_tool_summary_lines(self):
        rep = {"row": {"tool": {
            "a": {"status": "pass", "worst_case": {"corner_id": "c1", "value": 1.5, "margin": 0.5}},
            "b": {"status": "fail", "worst_case": None},
        }}}
        self.assertEqual(E.tool_summary_lines(rep), [
            "    tool a: pass (worst c1 = 1.5, margin 0.5)",
            "    tool b: fail (worst None = None, margin None)",
        ])
        self.assertEqual(E.tool_summary_lines({"row": {}}), [])
        self.assertEqual(E.tool_summary_lines({"row": {"tool": {}}}), [])


class TestRunnerOsdigests(unittest.TestCase):
    """Issue #428: the runner-reported OSDI identity of ONE batch envelope,
    read against the committed records. The November 24 input-offset envelope
    is the single-job positive fixture (runner klt 0.9.0 reporting all four
    digests), the November 25 direct PSRR envelope the sharded one (five
    fleet[] members), and the November 1 output-swing envelope -- runner klt
    0.8.0, `runner_osdi_preload: null` -- the negative: an older runner that
    did not report the bytes it loaded. Nothing here is evidence about the
    circuits; only the envelope shape is read."""

    REQ = ("psp103.osdi", "psp103_nqs.osdi", "r3_cmc.osdi", "mosvar.osdi")
    SIM = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")

    def load(self, *rel):
        with open(os.path.join(self.SIM, *rel)) as f:
            return json.load(f)

    def setUp(self):
        self.single = self.load("input-offset", "klt", "records", "20261124-235819-4314768.cl.sim.json")
        self.fleet = self.load("cmrr-psrr", "klt", "records", "20261125-011604-02d78dd.direct.sim.json")
        self.old = self.load("output-swing", "klt", "records", "20261101-010941-b7a1a86.sim.json")

    def refuses(self, env, *needles):
        with self.assertRaises(E.InputError) as cm:
            E.runner_osdi_digests(env, "lbl", self.REQ)
        for n in needles:
            self.assertIn(n, str(cm.exception))
        return str(cm.exception)

    def test_single_job_positive_fixture(self):
        remote = self.single["environment"]["remote"]
        digests = E.runner_osdi_digests(self.single, "lbl", self.REQ)
        self.assertEqual(digests, {e["name"]: e["sha256"] for e in remote["runner_osdi_preload"]})
        self.assertEqual(set(digests), set(self.REQ))
        # the client-side join corroborates the runner's own array
        joined = {os.path.basename(e["entry"]): e["sha256"] for e in self.single["environment"]["osdi_preload_runner_resolved"]}
        self.assertEqual(joined, digests)
        self.assertEqual(E.batch_job_identity(self.single, "lbl"), [
            {"job_id": "klt-sim-b835f0793166", "runner_klt_version": "0.9.0",
             "client_klt_version": "0.9.3.dev5517+g9fff520e45e2"}])

    def test_fleet_positive_fixture(self):
        members = self.fleet["environment"]["remote"]["fleet"]
        digests = E.runner_osdi_digests(self.fleet, "lbl", self.REQ)
        self.assertEqual(len(members), 5)
        for m in members:
            self.assertEqual(digests, {e["name"]: e["sha256"] for e in m["runner_osdi_preload"]})
        jobs = E.batch_job_identity(self.fleet, "lbl")
        self.assertEqual([j["job_id"] for j in jobs], self.fleet["environment"]["remote"]["job_ids"])
        self.assertEqual(len(E.executing_jobs(self.fleet, "lbl")), 5)  # the parent is a summary, not a job

    def test_old_runner_without_a_digest_block_is_refused(self):
        self.refuses(self.old, "no runner_osdi_preload")

    def test_single_job_block_missing_null_empty_short_or_malformed(self):
        def env(mutate):
            bad = copy.deepcopy(self.single)
            mutate(bad["environment"]["remote"])
            return bad

        def pl(j):
            return j["runner_osdi_preload"]

        self.refuses(env(lambda j: j.pop("runner_osdi_preload")), "no runner_osdi_preload")
        self.refuses(env(lambda j: j.__setitem__("runner_osdi_preload", None)), "is null")
        self.refuses(env(lambda j: j.__setitem__("runner_osdi_preload", [])), "is empty")
        self.refuses(env(lambda j: j.__setitem__("runner_osdi_preload", "psp103.osdi")), "is empty")
        self.refuses(env(lambda j: j.__setitem__("runner_osdi_preload", pl(j)[:3])), "lacks r3_cmc.osdi")
        self.refuses(env(lambda j: j.__setitem__("runner_osdi_preload", pl(j) + [pl(j)[0]])), "duplicate file psp103.osdi")
        self.refuses(env(lambda j: pl(j)[0].__setitem__("sha256", None)), "psp103.osdi lacks a valid sha256")
        self.refuses(env(lambda j: pl(j)[0].pop("sha256")), "psp103.osdi lacks a valid sha256")
        for bad in ("", "abc", "sha256:" + "a" * 64, "A" * 64, 42):
            with self.subTest(sha256=bad):
                self.refuses(env(lambda j, bad=bad: j.__setitem__("runner_osdi_preload", [
                    {**e, "sha256": bad} if e is pl(j)[0] else e for e in pl(j)])),
                    "psp103.osdi lacks a valid sha256")
        self.refuses(env(lambda j: j.__setitem__("runner_osdi_preload", [{"name": None, "sha256": None}] + pl(j)[1:])),
                     "missing file name")
        self.refuses(env(lambda j: j.pop("job_id")), "without a job_id")
        self.refuses(env(lambda j: j.__setitem__("job_id", "")), "without a job_id")
        self.assertEqual(  # the committed fixture itself was never touched
            self.single["environment"]["remote"]["runner_osdi_preload"][0]["sha256"][:8], "2e4299c4")

    def test_client_side_join_may_only_corroborate(self):
        def env(mutate):
            bad = copy.deepcopy(self.single)
            mutate(bad["environment"])
            return bad

        def joined(e):
            return e["osdi_preload_runner_resolved"]

        self.refuses(env(lambda e: joined(e)[0].__setitem__("sha256", "0" * 64)), "disagrees with the executing jobs")
        self.refuses(env(lambda e: joined(e)[0].__setitem__("sha256", None)), "lacks a valid sha256")
        self.refuses(env(lambda e: joined(e).append({"entry": "$PDK_ROOT/x/extra.osdi", "index": 4, "reason": "env_var",
                                                      "sha256": joined(e)[0]["sha256"]})),
                     "extra.osdi, which no executing job reported")
        # absent joins are not evidence either way: the runner's own arrays stand alone
        for drop in (lambda e: e.pop("osdi_preload_runner_resolved"), lambda e: e.__setitem__("osdi_preload_runner_resolved", None)):
            self.assertEqual(E.runner_osdi_digests(env(drop), "lbl", self.REQ),
                             {x["name"]: x["sha256"] for x in self.single["environment"]["remote"]["runner_osdi_preload"]})

    def test_one_disagreeing_fleet_member_is_refused_however_complete_the_join(self):
        def env(mutate):
            bad = copy.deepcopy(self.fleet)
            mutate(bad["environment"]["remote"])
            return bad

        def member(r, i=2):
            return r["fleet"][i]

        # the join on the parent stays complete and untouched in every case below
        self.refuses(env(lambda r: member(r)["runner_osdi_preload"][0].__setitem__("sha256", "1" * 64)),
                     "job klt-sim-f1c3b3f0a277", "psp103.osdi", "differs from job klt-sim-ccf5a4630ca0")
        self.refuses(env(lambda r: member(r, 4)["runner_osdi_preload"][3].__setitem__("sha256", None)), "r3_cmc.osdi")
        self.refuses(env(lambda r: member(r).pop("runner_osdi_preload")), "job klt-sim-f1c3b3f0a277", "no runner_osdi_preload")
        self.refuses(env(lambda r: member(r, 1).__setitem__("runner_osdi_preload", None)), "is null")
        self.refuses(env(lambda r: member(r, 3).__setitem__("runner_osdi_preload", [])), "is empty")
        self.refuses(env(lambda r: member(r).__setitem__("runner_osdi_preload", member(r)["runner_osdi_preload"][:3])), "lacks r3_cmc.osdi")
        self.refuses(env(lambda r: member(r)["runner_osdi_preload"].append(
            {"name": "extra.osdi", "sha256": "2" * 64})), "extra.osdi", "differs from job klt-sim-ccf5a4630ca0")
        self.refuses(env(lambda r: member(r).pop("job_id")), "without a job_id")
        self.refuses(env(lambda r: r["fleet"].clear()), "no executing batch job")
        self.refuses(env(lambda r: r.pop("fleet")), "without a job_id")  # a parent summary cannot answer for its members
        self.refuses(env(lambda r: r.__setitem__("fleet", {"job_id": "x"})), "malformed fleet")
        self.refuses(env(lambda r: r["fleet"].append("not a job")), "malformed batch job entry")

    def test_envelope_without_batch_metadata_is_refused(self):
        self.refuses({}, "missing batch job metadata")
        self.refuses({"environment": {"remote": None}}, "missing batch job metadata")

    def test_required_names_come_from_the_caller(self):
        full = {e["name"]: e["sha256"] for e in self.single["environment"]["remote"]["runner_osdi_preload"]}
        # the whole reported map is bound, whichever subset the caller requires
        self.assertEqual(E.runner_osdi_digests(self.single, "lbl", ("psp103.osdi",)), full)
        with self.assertRaises(E.InputError) as cm:
            E.runner_osdi_digests(self.single, "lbl", ("psp103.osdi", "hbt.osdi"))
        self.assertIn("lacks hbt.osdi", str(cm.exception))

    def test_staged_model_closure_of_both_positive_fixtures_is_self_consistent(self):
        for env in (self.single, self.fleet):
            sources = E.check_batch_staged_models(env, "lbl")
            self.assertEqual(len(sources), 14)
            self.assertEqual(sources["cornerMOSlv.lib"], env["environment"]["models_lib_sha256"])
        # a worker that attests other staged bytes than the client declares
        bad = copy.deepcopy(self.single)
        bad["environment"]["remote"]["worker_environment"]["model_inputs"][0]["sha256"] = "0" * 64
        with self.assertRaises(E.InputError) as cm:
            E.check_batch_staged_models(bad, "lbl")
        self.assertIn("worker models", str(cm.exception))


class WriterRefused(Exception):
    """A stand-in for a record writer's own exception class (KltRecordError, EvidenceError)."""


class TestCheckIdentity(unittest.TestCase):
    """Issue #735: check_identity, the one admission gate of the batch record
    writers (input-cmr klt/record.py, input-noise klt/evidence.py and
    slew-rate slew_post.py write-record), pinned here once; each writer's own
    suite still drives it through its writer. The fixture is a synthetic repo
    tree and environment block -- nothing here is evidence about a circuit."""

    BODY = "sim/example/klt/tb_example.body.spice"
    DUT = "design/netlist/opamp_core.spice"
    RID = "20261224-000000-abc1234"
    LABEL = "envelope sim/example/klt/records/x.sim.json"

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.repo = Path(self._tmp.name) / "repo"
        self.out = Path(self._tmp.name) / "out"
        self.out.mkdir()
        self.body, self.dut = self.repo / self.BODY, self.repo / self.DUT
        self.request, self.envelope = self.repo / "sim/example/klt/example.request.json", Path(self._tmp.name) / "x.sim.json"
        for path, text in ((self.body, "* bench body\n"), (self.dut, "* DUT\n"), (self.request, "{}\n"), (self.envelope, "{}\n")):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        self.paths = {"body": self.BODY}
        self.env = {"environment": {
            "engine": "ngspice", "engine_version": "47",
            "netlist_sha256": E.sha256_file(self.body),
            "netlist_closure": [{"path": self.BODY, "sha256": E.sha256_file(self.body)},
                                {"path": self.DUT, "sha256": E.sha256_file(self.dut)}],
            "remote": {"job_id": "klt-sim-0f0f0f0f0f0f", "runner_klt_version": "0.10.0"},
        }}

    def check(self, bench_rel="sim/example", error=WriterRefused):
        return E.check_identity(self.env, self.repo, self.envelope, self.request, self.body, self.out, self.RID,
                                self.paths, self.LABEL, error=error, bench_rel=bench_rel)

    def refuses(self, *needles, error=WriterRefused):
        """The gate raises exactly `error` naming each needle, and stages nothing."""
        with self.assertRaises(error) as cm:
            self.check(error=error)
        self.assertIs(type(cm.exception), error)
        self.assertNotIsInstance(cm.exception, E.InputError)
        for needle in needles:
            self.assertIn(needle, str(cm.exception))
        self.assertEqual(list(self.out.iterdir()), [])
        return str(cm.exception)

    def test_admitted_run_states_the_identity_and_stages_the_snapshot(self):
        identity, snapshot = self.check()
        self.assertEqual(identity, {
            "simulator": "ngspice-47",
            "job_id": "klt-sim-0f0f0f0f0f0f",
            "runner_klt_version": "0.10.0",
            "dut_sha256": "sha256:" + E.sha256_file(self.dut),
            "request_sha256": "sha256:" + E.sha256_file(self.request),
            "bench_body_sha256": "sha256:" + E.sha256_file(self.body),
            "envelope_sha256": "sha256:" + E.sha256_file(self.envelope),
        })
        self.assertEqual(snapshot, f"sim/example/netlist-snapshots/{self.RID}/opamp_core.spice")
        self.assertEqual([p.name for p in self.out.iterdir()], ["opamp_core.spice"])
        self.assertEqual((self.out / "opamp_core.spice").read_bytes(), self.dut.read_bytes())
        del self.env["environment"]["remote"]
        self.assertIsNone(self.check()[0]["job_id"])

    def test_snapshot_path_follows_the_caller_s_bench_rel(self):
        self.assertEqual(self.check(bench_rel="sim/other-bench")[1],
                         f"sim/other-bench/netlist-snapshots/{self.RID}/opamp_core.spice")

    def test_refusal_is_raised_in_the_caller_s_own_exception_class(self):
        class AnotherWriterError(Exception):
            pass

        self.env["environment"]["netlist_sha256"] = "1" * 64
        self.refuses("is not the netlist the run simulated")
        self.refuses("is not the netlist the run simulated", error=AnotherWriterError)

    def test_bench_body_that_is_not_the_simulated_netlist_is_refused(self):
        e = self.env["environment"]
        body = e["netlist_closure"][0]
        e["netlist_sha256"] = "1" * 64
        self.assertEqual(self.refuses(), f"{self.LABEL}: the bench body {self.body} (sha256:{E.sha256_file(self.body)})"
                                          " is not the netlist the run simulated")
        e["netlist_sha256"] = E.sha256_file(self.body)
        for closure in ([], [dict(body, sha256="2" * 64)], [body, dict(body)]):
            with self.subTest(closure=closure):
                e["netlist_closure"] = closure
                self.refuses("the bench body", "is not the netlist the run simulated")
        self.env = {}
        self.refuses("the bench body", "is not the netlist the run simulated")

    def test_closure_without_exactly_one_dut_is_refused(self):
        closure = self.env["environment"]["netlist_closure"]
        message = "netlist_closure does not name exactly one DUT beside the bench body"
        closure.pop()
        self.assertEqual(self.refuses(message), f"{self.LABEL}: {message} ([])")
        first = {"path": self.DUT, "sha256": E.sha256_file(self.dut)}
        second = {"path": "design/netlist/other.spice", "sha256": "3" * 64}
        closure.extend([first, second])
        self.assertEqual(self.refuses(message), f"{self.LABEL}: {message} ([{first}, {second}])")
        closure.pop()
        closure[-1]["path"] = ""
        self.refuses(message)
        closure[-1]["path"] = None
        self.refuses(message)

    def test_dut_that_no_longer_hashes_to_what_ran_stages_nothing(self):
        recorded = E.sha256_file(self.dut)
        self.dut.write_text("* DUT edited after the run\n", encoding="utf-8")
        self.assertEqual(
            self.refuses("the netlist changed during the run; nothing is staged"),
            f"{self.LABEL}: the committed DUT {self.DUT} hashes to sha256:{E.sha256_file(self.dut)}, but the run simulated "
            f"sha256:{recorded} -- the netlist changed during the run; nothing is staged")
        os.remove(self.dut)
        self.refuses(f"the committed DUT {self.DUT} hashes to None, but the run simulated sha256:{recorded}")

    def test_unidentified_engine_is_refused(self):
        e = self.env["environment"]
        for engine, version, shown in (("ngspice", "dev", "'dev'"), ("ngspice", None, "None"), ("ltspice", "47", "'47'")):
            with self.subTest(engine=engine, version=version):
                e["engine"], e["engine_version"] = engine, version
                self.assertEqual(self.refuses(), f"{self.LABEL}: engine {engine!r} {shown} is not an identified ngspice")


if __name__ == "__main__":
    unittest.main()
