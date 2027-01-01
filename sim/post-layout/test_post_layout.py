"""Offline checks for sim/post-layout (no ngspice, no PDK needed).

  python3 -m unittest sim/post-layout/test_post_layout.py   (or run directly)
"""
import hashlib
import importlib.util
import io
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(os.path.dirname(HERE))
# Committed 45-corner envelopes of the same bench, replayed by the stub klt.
KLT_RECORD = os.path.join(HERE, "..", "open-loop-ac", "klt", "records", "20261016-161057-8caa272")
AC_SIM, OP_SIM = KLT_RECORD + ".ac.sim.json", KLT_RECORD + ".op.sim.json"


def load(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, name + ".py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


km, cb = load("klt_measure"), load("check_bounds")


def corner(proc, vdd, temp, av0=45.0, gbw=6e6, phase_deg=-110.0, vout=None, iq=1e-4, status="pass"):
    vout = vdd / 2 if vout is None else vout
    return (
        {"corner_id": f"{proc}/vdd={vdd:.3f}_vinp={vdd/2:.3f}V/{temp}C", "process": proc,
         "supply_v": {"vdd": vdd, "vinp": vdd / 2}, "temperature_c": temp, "status": status,
         "measurements": [{"name": "av0_db", "value": av0}, {"name": "gbw_hz", "value": gbw},
                          {"name": "phase_at_ugf_rad", "value": math.radians(phase_deg)}]},
        {"corner_id": "x", "process": proc, "supply_v": {"vdd": vdd, "vinp": vdd / 2},
         "temperature_c": temp, "status": "pass",
         "measurements": [{"name": "ivdd_total_a", "value": iq}, {"name": "vout_dc_v", "value": vout}]},
    )


NAMES = ({"av0_db", "gbw_hz", "phase_at_ugf_rad"}, {"ivdd_total_a", "vout_dc_v"})


def spec_of(leg, corners):
    """The `request_spec` that asks for exactly these synthetic corners."""
    return ({(c["process"], c["supply_v"]["vdd"], c["supply_v"]["vinp"], c["temperature_c"])
             for c in corners},
            NAMES[leg])


def committed_specs():
    """`request_spec` of both legs as `build` writes them for the full grid."""
    with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, SG13G2_PEX_POINTS=""):
        dut = os.path.join(d, "flat.spice")
        with open(dut, "w") as f:
            f.write("* flat\n")
        return [km.request_spec(p) for p in km.build(dut, d)["requests"]]


def convert(pairs, tmp):
    ac, op = os.path.join(tmp, "ac.json"), os.path.join(tmp, "op.json")
    for leg, path in enumerate((ac, op)):
        corners = [p[leg] for p in pairs]
        status = "inconclusive" if any(c["status"] == "inconclusive" for c in corners) else "pass"
        with open(path, "w") as f:
            json.dump({"status": status, "corners": corners}, f)
    buf = io.StringIO()
    km.convert(ac, op, [spec_of(leg, [p[leg] for p in pairs]) for leg in (0, 1)], buf)
    return json.loads(buf.getvalue())


# What `klt sim` wrote on the extracted AC corner mos_tt/1.08 V/27 C whose DC
# point only source stepping reached (issue #768): the bench's
# fail_on_diagnostic lists nonconvergence, so the corner graded inconclusive
# and klt sim exited 4, with every value finite.
DIAGNOSTICS = [
    {"severity": "warning", "code": "nonconvergence", "message": "Warning: Dynamic gmin stepping failed"},
    {"severity": "warning", "code": "inconclusive",
     "message": "graded inconclusive: options.fail_on_diagnostic lists nonconvergence"},
    {"severity": "info", "code": "dc_homotopy_recovery", "recovered_via": "source_stepping",
     "message": "DC operating point recovered via source stepping after dynamic gmin stepping failed, "
                "true gmin stepping failed"},
]


def inconclusive(c):
    """Grade envelope corner `c` inconclusive, keeping its finite values: a
    carried corner must not cite them."""
    c["status"], c["diagnostics"] = "inconclusive", DIAGNOSTICS
    return c


def with_inconclusive(src, tmp, proc, vdd, temp):
    """The committed envelope `src` with one corner graded inconclusive,
    written next to `tmp`; -> its path."""
    with open(src) as f:
        env = json.load(f)
    c = next(c for c in env["corners"]
             if (c["process"], c["supply_v"]["vdd"], c["temperature_c"]) == (proc, vdd, temp))
    inconclusive(c)
    env["status"] = "inconclusive"
    path = os.path.join(tmp, os.path.basename(src))
    with open(path, "w") as f:
        json.dump(env, f)
    return path


def rows(doc, corner_id):
    return {m["name"]: m for m in next(c for c in doc["corners"]
                                       if c["corner_id"] == corner_id)["measurements"]}


class KltMeasure(unittest.TestCase):
    def test_document(self):
        with tempfile.TemporaryDirectory() as d:
            doc = convert([corner("mos_tt", 1.2, 27)], d)
        c = doc["corners"][0]
        self.assertEqual(c["corner_id"], "mos_tt/1.20V/27C")
        m = {x["name"]: x["value"] for x in c["measurements"]}
        self.assertEqual(m["av0_db"], 45.0)
        self.assertEqual(m["gbw_hz"], 6e6)
        self.assertAlmostEqual(m["pm_deg"], 70.0)
        self.assertEqual(m["iq_a"], 1e-4)

    def test_railed_point_is_loud(self):
        with tempfile.TemporaryDirectory() as d, self.assertRaises(SystemExit):
            convert([corner("mos_tt", 1.2, 27, vout=1.19)], d)

    def test_errored_corner_is_loud(self):
        with tempfile.TemporaryDirectory() as d, self.assertRaises(SystemExit):
            convert([corner("mos_tt", 1.2, 27, status="error")], d)

    def test_unknown_status_is_loud(self):
        for status in ("not_checked", "skipped", None):
            with self.subTest(status=status), tempfile.TemporaryDirectory() as d, \
                    self.assertRaises(SystemExit):
                convert([corner("mos_tt", 1.2, 27, status=status)], d)

    def test_inconclusive_ac_corner_is_carried_as_null_rows(self):
        # The corner's three AC rows carry no value even though the envelope
        # holds finite ones; the message names the leg and the diagnostic; the
        # graded OP value is kept and other corners are unchanged.
        bad, o = corner("mos_tt", 1.08, 27, av0=45.554, gbw=10.473e6, phase_deg=-115.97)
        with tempfile.TemporaryDirectory() as d:
            doc = convert([(inconclusive(bad), o), corner("mos_ff", 1.32, -40)], d)
        m = rows(doc, "mos_tt/1.08V/27C")
        self.assertEqual(list(m), ["av0_db", "gbw_hz", "pm_deg", "iq_a"])
        for n in ("av0_db", "gbw_hz", "pm_deg"):
            self.assertIsNone(m[n]["value"], n)
            self.assertTrue(m[n]["message"].startswith(
                "AC leg graded inconclusive: nonconvergence: Warning: Dynamic gmin stepping failed"), n)
            self.assertIn("recovered via source stepping", m[n]["message"], n)
        self.assertEqual(m["iq_a"], {"name": "iq_a", "value": 1e-4})
        self.assertEqual({n: x["value"] for n, x in rows(doc, "mos_ff/1.32V/-40C").items()},
                         {"av0_db": 45.0, "gbw_hz": 6e6, "pm_deg": 70.0, "iq_a": 1e-4})

    def test_inconclusive_op_corner_withholds_all_four_rows(self):
        # The DC regulation check cannot vouch for the corner, so not even
        # the graded AC values are emitted.
        a, o = corner("mos_tt", 1.08, 27)
        with tempfile.TemporaryDirectory() as d:
            doc = convert([(a, inconclusive(o))], d)
            both = convert([(inconclusive(corner("mos_tt", 1.08, 27)[0]), inconclusive(o))], d)
        for m in rows(doc, "mos_tt/1.08V/27C").values():
            self.assertIsNone(m["value"])
            self.assertTrue(m["message"].startswith("OP leg graded inconclusive: nonconvergence"), m)
            self.assertIn("DC regulation check cannot vouch", m["message"])
            self.assertNotIn("AC leg", m["message"])
        m = rows(both, "mos_tt/1.08V/27C")["av0_db"]
        self.assertIsNone(m["value"])
        self.assertRegex(m["message"], r"^AC leg graded inconclusive: nonconvergence.*; OP leg graded inconclusive: ")

    def test_a_carried_corner_with_no_diagnostic_still_says_why(self):
        a, o = corner("mos_tt", 1.2, 27)
        a.update(status="inconclusive", diagnostics=[])
        with tempfile.TemporaryDirectory() as d:
            m = rows(convert([(a, o)], d), "mos_tt/1.20V/27C")
        self.assertIsNone(m["gbw_hz"]["value"])
        self.assertEqual(m["gbw_hz"]["message"], "AC leg graded inconclusive: no diagnostic recorded")

    def test_a_carried_corner_hides_nothing_else(self):
        # An inconclusive AC corner does not hide a non-regulating DC point on
        # the graded OP leg, nor a duplicate measurement on the corner itself.
        a, _ = corner("mos_tt", 1.2, 27)
        railed = corner("mos_tt", 1.2, 27, vout=1.19)[1]
        with tempfile.TemporaryDirectory() as d, self.assertRaises(SystemExit):
            convert([(inconclusive(a), railed)], d)
        a["measurements"].append({"name": "av0_db", "value": 1.0})
        with tempfile.TemporaryDirectory() as d, self.assertRaises(SystemExit):
            convert([(inconclusive(a), corner("mos_tt", 1.2, 27)[1])], d)

    @mock.patch.dict(os.environ, SG13G2_PEX_POINTS="")
    def test_convert_cli_rejects_invalid_run_verdicts(self):
        with tempfile.TemporaryDirectory() as d:
            dut = Path(d) / "flat.spice"
            dut.write_text("* flat\n")
            reqs = km.build(str(dut), d)["requests"]
            replay = [sys.executable, "-I", os.path.join(HERE, "klt_measure.py"), "convert", *reqs]
            bad = Path(d) / "invalid.sim.json"
            for leg, src in (("AC", AC_SIM), ("OP", OP_SIM)):
                graded = json.loads(Path(src).read_text())
                carried = json.loads(Path(with_inconclusive(src, d, "mos_tt", 1.08, 27)).read_text())
                for report, status in ((carried, "error"), (carried, "not_checked"),
                                       (carried, None), (carried, "pass"), (graded, "inconclusive")):
                    with self.subTest(leg=leg, status=status):
                        env = {**report, "status": status}
                        if status is None:
                            del env["status"]
                        bad.write_text(json.dumps(env))
                        paths = (bad, OP_SIM) if leg == "AC" else (AC_SIM, bad)
                        result = subprocess.run([*replay, *paths], capture_output=True,
                                                text=True, timeout=5)
                        self.assertEqual(result.returncode, 1)
                        self.assertEqual(result.stdout, "")
                        self.assertIn(f"{leg} ", result.stderr)
                        self.assertIn(f"run status {status!r}", result.stderr)

    def test_accept_names_the_carried_corner_and_refuses_everything_else(self):
        with tempfile.TemporaryDirectory() as d:
            env = os.path.join(d, "env.json")
            json.dump({"status": "inconclusive",
                       "corners": [inconclusive(corner("mos_tt", 1.08, 27)[0]),
                                   corner("mos_ff", 1.32, 125)[0]]}, open(env, "w"))
            err = io.StringIO()
            with open(env) as f:
                spec = spec_of(0, json.load(f)["corners"])
            with mock.patch("sys.stderr", err):
                km.accept("ac", env, spec)
            self.assertIn("AC corner mos_tt/1.08V/27C graded inconclusive, carried as null rows: "
                          "nonconvergence: Warning: Dynamic gmin stepping failed", err.getvalue())
            self.assertNotIn("mos_ff", err.getvalue())
            for i, bad in enumerate(({"error": {"code": "batch_no_capacity", "message": "refused"}},
                                     {"corners": [corner("mos_tt", 1.08, 27, status="error")[0]]},
                                     {"corners": [inconclusive(corner("mos_tt", 1.08, 27)[0])] * 2})):
                json.dump(bad, open(env, "w"))
                with self.subTest(bad=i), mock.patch("sys.stderr", io.StringIO()), \
                        self.assertRaises(SystemExit):
                    km.accept("AC", env, spec)
            with self.assertRaises(SystemExit):
                km.accept("OP", os.path.join(d, "missing.json"), spec)

    def test_missing_value_is_loud(self):
        a, o = corner("mos_tt", 1.2, 27)
        a["measurements"][1]["value"] = None
        with tempfile.TemporaryDirectory() as d, self.assertRaises(SystemExit):
            convert([(a, o)], d)

    def test_inconclusive_peer_cannot_hide_a_missing_graded_measurement(self):
        for leg, names in (("AC", ("av0_db", "gbw_hz", "phase_at_ugf_rad")),
                           ("OP", ("vout_dc_v", "ivdd_total_a"))):
            for name in names:
                with self.subTest(leg=leg, name=name), tempfile.TemporaryDirectory() as d:
                    ac, op = corner("mos_tt", 1.08, 27)
                    graded, peer = (ac, op) if leg == "AC" else (op, ac)
                    inconclusive(peer)
                    graded["measurements"] = [m for m in graded["measurements"] if m["name"] != name]
                    with self.assertRaisesRegex(SystemExit, f"{leg} corner .*missing.*{name}"):
                        convert([(ac, op)], d)

    def test_duplicate_measurement_or_corner_is_loud(self):
        a, o = corner("mos_tt", 1.2, 27)
        a["measurements"].append({"name": "av0_db", "value": -100.0})
        with tempfile.TemporaryDirectory() as d, self.assertRaises(SystemExit):
            convert([(a, o)], d)
        pair = corner("mos_tt", 1.2, 27)
        with tempfile.TemporaryDirectory() as d, self.assertRaises(SystemExit):
            convert([pair, pair], d)

    def test_count_mismatch_is_loud(self):
        with tempfile.TemporaryDirectory() as d:
            ac, op = os.path.join(d, "a.json"), os.path.join(d, "o.json")
            p = corner("mos_tt", 1.2, 27)
            json.dump({"corners": [p[0]]}, open(ac, "w"))
            json.dump({"corners": [p[1]]}, open(op, "w"))
            with self.assertRaisesRegex(SystemExit, "measured 1, requested 45"):
                km.convert(ac, op, committed_specs(), io.StringIO())

    def test_build_flat_and_subckt(self):
        with tempfile.TemporaryDirectory() as d:
            flat = os.path.join(d, "flat.spice")
            open(flat, "w").write("* flat\nM1 a b c d x\n")
            km.build(flat, os.path.join(d, "f"))
            body = open(os.path.join(d, "f", "tb_openloop_ac.body.spice")).read()
            self.assertIn(f'.include "{flat}"', body)
            self.assertNotIn("Xdut", body)
            sub = os.path.join(d, "sub.spice")
            open(sub, "w").write(".SUBCKT opamp_core VDD VSS INN INP OUT IBIAS\n.ENDS\n")
            km.build(sub, os.path.join(d, "s"))
            body = open(os.path.join(d, "s", "tb_openloop_ac.body.spice")).read()
            self.assertIn("Xdut vdd vss inn inp out ibias opamp_core", body)
            op = json.load(open(os.path.join(d, "s", "openloop_op.request.json")))
            self.assertFalse(any("d1" in m["expr"] or "tail" in m["expr"] for m in op["measurements"]))
            ac = json.load(open(os.path.join(d, "s", "openloop_ac.request.json")))
            self.assertEqual(len(ac["corners"]["process"]) * len(ac["corners"]["temperature_c"])
                             * len(ac["corners"]["supply_v"]["vdd"]), 45)

    @mock.patch.dict(os.environ, {"SG13G2_PEX_POINTS": ""})
    def test_build_empty_points_keeps_full_grid(self):
        with tempfile.TemporaryDirectory() as d:
            dut = os.path.join(d, "flat.spice")
            with open(dut, "w") as f:
                f.write("* flat\nM1 a b c d x\n")
            km.build(dut, d)
            for name in ("openloop_ac.request.json", "openloop_op.request.json"):
                with self.subTest(request=name), open(os.path.join(d, name)) as f:
                    corners = json.load(f)["corners"]
                    count = (len(corners["process"]) * len(corners["temperature_c"])
                             * len(corners["supply_v"]["vdd"]))
                    self.assertEqual(count, 45)

    def test_subckt_missing_pin_is_loud(self):
        with tempfile.TemporaryDirectory() as d:
            sub = os.path.join(d, "sub.spice")
            open(sub, "w").write(".SUBCKT opamp_core VDD VSS INN INP OUT\n.ENDS\n")
            with self.assertRaises(SystemExit):
                km.build(sub, os.path.join(d, "s"))

    def test_build_reports_a_path_independent_deck_digest_and_unchanged_files(self):
        """klt's content_hash embeds the DUT path, so it differs per checkout;
        deck_content_sha256 must not, and the written files must not change.
        One DUT path carries regex metacharacters on purpose."""
        subckt = ".SUBCKT opamp_core VDD VSS INN INP OUT IBIAS\nM1 a b c d x\n.ENDS\n"
        reqs = ("openloop_ac.request.json", "openloop_op.request.json")
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b, \
                mock.patch.dict(os.environ):
            os.environ.pop("SG13G2_PEX_POINTS", None)
            os.environ.pop("KLT_PEX_SIM_BACKEND", None)
            dut_a = os.path.join(a, "pex[1](v2).spice")
            dut_b = os.path.join(b, "nested", "deeper", "pex.spice")
            os.makedirs(os.path.dirname(dut_b))
            for dut in (dut_a, dut_b):
                open(dut, "w").write(subckt)
            s_a = km.build(dut_a, os.path.join(a, "art"))
            s_b = km.build(dut_b, os.path.join(b, "elsewhere", "art"))
            for fname in reqs:
                self.assertEqual(open(os.path.join(a, "art", fname), "rb").read(),
                                 open(os.path.join(b, "elsewhere", "art", fname), "rb").read())
            committed = json.load(open(os.path.join(km.KLT_DIR, "openloop_ac.request.json")))
            committed.pop("_comment")
            committed["netlist"] = "tb_openloop_ac.body.spice"
            self.assertEqual(json.load(open(os.path.join(a, "art", reqs[0]))), committed)

            self.assertEqual(set(s_a), {"netlist", "netlist_sha256", "deck_content_sha256",
                                        "dut", "dut_sha256", "requests"})
            self.assertEqual(s_a["requests"], [os.path.join(a, "art", f) for f in reqs])
            self.assertEqual((s_a["netlist"], s_a["dut"]),
                             (os.path.join(a, "art", "tb_openloop_ac.body.spice"), dut_a))
            self.assertEqual(s_a["deck_content_sha256"], s_b["deck_content_sha256"])
            self.assertNotEqual(s_a["netlist_sha256"], s_b["netlist_sha256"])
            self.assertEqual(s_a["dut_sha256"], s_b["dut_sha256"])
            body_a, body_b = open(s_a["netlist"]).read(), open(s_b["netlist"]).read()
            for s, body in ((s_a, body_a), (s_b, body_b)):
                self.assertIn(f'\n.include "{s["dut"]}"\nXdut vdd vss inn inp out ibias opamp_core\n',
                              body)
                self.assertEqual(s["netlist_sha256"],
                                 hashlib.sha256(open(s["netlist"], "rb").read()).hexdigest())
                self.assertEqual(s["dut_sha256"],
                                 hashlib.sha256(open(s["dut"], "rb").read()).hexdigest())
                self.assertEqual(s["deck_content_sha256"], km.deck_content_sha256(body, s["dut"]))
                token = f'.include "<DUT:{s["dut_sha256"]}>"'
                self.assertEqual(s["deck_content_sha256"], hashlib.sha256(
                    body.replace(f'.include "{s["dut"]}"', token).encode()).hexdigest())
            self.assertEqual(body_a.replace(f'.include "{dut_a}"', ".include DUT"),
                             body_b.replace(f'.include "{dut_b}"', ".include DUT"))

    def test_deck_content_sha256_covers_a_flat_dut_and_tracks_content(self):
        flat = "* flat\nM1 a b c d x\n"
        with tempfile.TemporaryDirectory() as d:
            dut = os.path.join(d, "flat.spice")
            open(dut, "w").write(flat)
            s = km.build(dut, os.path.join(d, "art"))
            body = open(s["netlist"]).read()
            self.assertNotIn("Xdut", body)
            self.assertEqual(s["deck_content_sha256"], km.deck_content_sha256(body, dut))
            open(dut, "a").write("M2 a b c d x\n")
            s_dut = km.build(dut, os.path.join(d, "art-dut"))
            bench = tempfile.mkdtemp()
            try:
                shutil.copytree(km.KLT_DIR, bench, dirs_exist_ok=True)
                path = os.path.join(bench, "tb_openloop_ac.body.spice")
                text = open(path).read()
                open(path, "w").write(text.replace("Cload out vss 2e-12", "Cload out vss 1e-12"))
                saved = km.KLT_DIR
                km.KLT_DIR = bench
                try:
                    s_bench = km.build(dut, os.path.join(d, "art-bench"))
                finally:
                    km.KLT_DIR = saved
            finally:
                shutil.rmtree(bench)
        self.assertEqual(len({s["deck_content_sha256"], s_dut["deck_content_sha256"],
                              s_bench["deck_content_sha256"]}), 3)

    def test_deck_content_sha256_is_loud_without_exactly_one_dut_include(self):
        with tempfile.TemporaryDirectory() as d:
            dut = os.path.join(d, "dut.spice")
            open(dut, "w").write("M1 a b c d x\n")
            inc = f'.include "{dut}"'
            for text in ("* no include\n", f"{inc}\n{inc}\n", f'.include "{dut}.bak"\n', f"  {inc}\n"):
                with self.assertRaises(SystemExit, msg=text):
                    km.deck_content_sha256(text, dut)


def report(over=None):
    rows = []
    vals = {"av0_db": 45.0, "gbw_hz": 6e6, "pm_deg": 70.0, "iq_a": 1.0e-4}
    vals.update(over or {})
    for i in range(45):
        for n, v in vals.items():
            rows.append({"spec_row": n, "corner_id": f"c{i}", "extracted_value": v, "status": "pass"})
    return {"measurement": {"mode": "command"}, "delta": rows}


class Bounds(unittest.TestCase):
    def test_pass(self):
        self.assertTrue(cb.grade(report())[0])

    def test_each_row_can_fail(self):
        for k, v in {"av0_db": 30.0, "gbw_hz": 1e6, "pm_deg": 50.0, "iq_a": 2e-4}.items():
            ok, lines = cb.grade(report({k: v}))
            self.assertFalse(ok, k)
            self.assertTrue(any("FAIL" in l and k in l for l in lines), k)

    def test_incomplete_report_fails(self):
        r = report(); r["delta"] = r["delta"][:10]
        self.assertFalse(cb.grade(r)[0])
        r = report(); r["measurement"]["mode"] = "testbench"
        self.assertFalse(cb.grade(r)[0])

    def test_unresolved_extracted_row_fails(self):
        # A corner klt sim graded inconclusive reaches the report as
        # `value: null`, which klt pex grades `error` (its default for a
        # value-less row): that is a failing row, never a pass.
        for name in ("av0_db", "gbw_hz", "pm_deg", "iq_a"):
            r = report()
            row = next(x for x in r["delta"] if x["spec_row"] == name)
            row.update(extracted_value=None, status="error")
            ok, lines = cb.grade(r)
            self.assertFalse(ok, name)
            self.assertTrue(any("FAIL" in l and name in l for l in lines), name)

    def test_an_unresolved_corner_does_not_hide_a_violation_beside_it(self):
        r = report()
        for x in (x for x in r["delta"] if x["corner_id"] == "c0"):
            x.update(extracted_value=None, status="error")
        miss, = (x for x in r["delta"] if x["spec_row"] == "pm_deg" and x["corner_id"] == "c1")
        miss["extracted_value"] = 59.8
        ok, lines = cb.grade(r)
        self.assertFalse(ok)
        head, = (l for l in lines if "pm_deg" in l and "worst" in l)
        self.assertIn("FAIL (1 of 44 graded corners, 1 unresolved)", head)
        self.assertIn("59.8 deg at c1", head)
        self.assertEqual(lines.count("           violates: c1"), 1)
        self.assertEqual(lines.count("           unresolved: c0 (no extracted value)"), 4)
        for name in ("av0_db", "gbw_hz", "iq_a"):
            self.assertTrue(any(l.startswith(f"FAIL (1 unresolved) {name}: worst extracted") for l in lines), name)

    def test_an_unresolved_corner_alone_is_a_finding_and_names_itself(self):
        r = report()
        row = next(x for x in r["delta"] if x["spec_row"] == "iq_a")
        row.update(extracted_value=None, status="error")
        ok, lines = cb.grade(r)
        self.assertFalse(ok)
        head, = (l for l in lines if "iq_a" in l and "worst" in l)
        self.assertTrue(head.startswith("FAIL (1 unresolved) iq_a: worst extracted 0.0001 A at c"), head)
        self.assertTrue(head.endswith("(bound <= 0.0001197)"), head)
        self.assertIn(f"           unresolved: {row['corner_id']} (no extracted value)", lines)
        self.assertFalse(any("violates" in l for l in lines))

    def test_a_row_whose_every_corner_is_unresolved_lists_them_all(self):
        r = report()
        for x in (x for x in r["delta"] if x["spec_row"] == "gbw_hz"):
            x.update(extracted_value=None, status="error")
        ok, lines = cb.grade(r)
        self.assertFalse(ok)
        self.assertIn("FAIL gbw_hz: missing/unresolved extracted values", lines)
        self.assertEqual(sum("unresolved: c" in l and "(no extracted value)" in l for l in lines), 45)


# Issue #629: measure_openloop_ac.sh is driven end to end with a stub klt that
# records each `klt sim` argv as one JSON line and prints the committed
# 45-corner envelopes. STUB_KLT_REFUSE=ac|op makes that submission print an
# error envelope and exit 87 (a refused batch submit); STUB_KLT_RC is the exit
# status of every other submission, STUB_KLT_RC_AC / STUB_KLT_RC_OP of that leg's.
STUB_KLT = """#!/usr/bin/env python3
import json, os, sys
with open(os.environ["STUB_KLT_LOG"], "a", encoding="utf-8") as fh:
    fh.write(json.dumps(sys.argv[1:]) + "\\n")
kind = "ac" if "openloop_ac" in os.path.basename(sys.argv[2]) else "op"
if kind == os.environ.get("STUB_KLT_REFUSE"):
    sys.stdout.write(json.dumps({"error": {"code": "batch_no_capacity",
                                           "message": "batch_no_capacity: BATCH_MAX_VCPU exhausted"}}))
    sys.stderr.write("klt: submit refused: batch_no_capacity\\n")
    sys.exit(87)
with open(os.environ["STUB_KLT_" + kind.upper()], encoding="utf-8") as fh:
    sys.stdout.write(fh.read())
sys.exit(int(os.environ.get("STUB_KLT_RC_" + kind.upper(), os.environ.get("STUB_KLT_RC", "0"))))
"""

MEASURE_KEYS = ("KLT", "KLT_SIM_BACKEND", "KLT_CAPACITY_WAIT_S", "KLT_PEX_SIM_BACKEND",
                "KLT_PEX_ARTIFACTS_DIR", "KLT_PEX_SIDE", "SG13G2_PEX_POINTS")


def measure(env=None, refuse=None, rc="0"):
    """Run measure_openloop_ac.sh on a flat DUT with the stub klt; -> (process, [klt sim argv...])."""
    with tempfile.TemporaryDirectory() as d:
        stub = os.path.join(d, "klt")
        with open(stub, "w") as f:
            f.write(STUB_KLT)
        os.chmod(stub, 0o755)
        dut = os.path.join(d, "dut.spice")
        with open(dut, "w") as f:
            f.write("* flat\nM1 a b c d x\n")
        log = os.path.join(d, "argv.jsonl")
        clean = {k: v for k, v in os.environ.items() if k not in MEASURE_KEYS}
        clean.update(KLT=stub, STUB_KLT_LOG=log, STUB_KLT_RC=rc, STUB_KLT_AC=AC_SIM,
                     STUB_KLT_OP=OP_SIM, KLT_PEX_ARTIFACTS_DIR=os.path.join(d, "art"))
        if refuse:
            clean["STUB_KLT_REFUSE"] = refuse
        clean.update(env or {})
        r = subprocess.run(["bash", os.path.join(HERE, "measure_openloop_ac.sh"), dut],
                           cwd=REPO_ROOT, env=clean, capture_output=True, text=True, check=False,
                           timeout=120)
        calls = []
        if os.path.exists(log):
            with open(log) as f:
                calls = [json.loads(line) for line in f.read().splitlines() if line.strip()]
    return r, calls


def requests(calls):
    return [os.path.basename(c[1]) for c in calls]


def expected_document():
    with mock.patch("sys.stderr", new_callable=io.StringIO):
        buf = io.StringIO()
        km.convert(AC_SIM, OP_SIM, committed_specs(), buf)
    return buf.getvalue()


class MeasureScript(unittest.TestCase):
    """The two `klt sim` submissions go through klt_run_request (issue #629):
    a new batch submission carries the shared capacity wait (issue #484) and
    the helper's 0/3 exit gate; the stdout document and the hard failure on a
    refused submit are unchanged. Exit 4 requires an otherwise valid envelope
    with at least one inconclusive corner (issue #768)."""

    def assert_document(self, r, calls, wait):
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(requests(calls), ["openloop_ac.request.json", "openloop_op.request.json"])
        for c in calls:
            self.assertEqual(c[0], "sim", c)
            self.assertEqual(c.count("--wait-for-capacity"), 0 if wait is None else 1, c)
            if wait is not None:
                self.assertEqual(c[c.index("--wait-for-capacity") + 1], wait, c)
            self.assertEqual(c[-2:], ["--format", "json"], c)
        self.assertEqual(r.stdout, expected_document())

    def test_batch_submissions_wait_600s_each_and_the_document_is_unchanged(self):
        r, calls = measure()
        self.assert_document(r, calls, "600")
        doc = json.loads(r.stdout)
        self.assertEqual(len(doc["corners"]), 45)
        self.assertEqual(doc["corners"][0]["corner_id"], "mos_ff/1.08V/-40C")
        row = next(c for c in doc["corners"] if c["corner_id"] == "mos_tt/1.20V/27C")
        self.assertEqual([m["name"] for m in row["measurements"]], ["av0_db", "gbw_hz", "pm_deg", "iq_a"])
        got = {m["name"]: m["value"] for m in row["measurements"]}
        with open(AC_SIM) as f:
            raw = next(c for c in json.load(f)["corners"]
                       if (c["process"], c["supply_v"]["vdd"], c["temperature_c"]) == ("mos_tt", 1.2, 27))
        v = {m["name"]: m["value"] for m in raw["measurements"]}
        self.assertEqual((got["av0_db"], got["gbw_hz"]), (v["av0_db"], v["gbw_hz"]))
        self.assertAlmostEqual(got["pm_deg"], 180.0 + math.degrees(v["phase_at_ugf_rad"]))

    def test_local_backends_send_no_batch_only_flag(self):
        for backend in ("local", "local-parallel"):
            with self.subTest(KLT_PEX_SIM_BACKEND=backend):
                r, calls = measure({"KLT_PEX_SIM_BACKEND": backend})
                self.assert_document(r, calls, None)

    def test_capacity_wait_override_is_forwarded_including_zero(self):
        r, calls = measure({"KLT_CAPACITY_WAIT_S": "0"})
        self.assert_document(r, calls, "0")

    def test_limit_failure_exit_3_is_still_gradable(self):
        r, calls = measure(rc="3")
        self.assert_document(r, calls, "600")

    def test_refused_ac_submit_exits_1_with_no_stdout_and_no_op_submission(self):
        r, calls = measure(refuse="ac")
        self.assertEqual(r.returncode, 1)
        self.assertEqual(r.stdout, "")
        self.assertEqual(requests(calls), ["openloop_ac.request.json"])
        self.assertIn("  error: batch_no_capacity: BATCH_MAX_VCPU exhausted", r.stderr)

    def test_refused_op_submit_exits_1_with_no_stdout(self):
        r, calls = measure(refuse="op")
        self.assertEqual(r.returncode, 1)
        self.assertEqual(r.stdout, "")
        self.assertEqual(requests(calls), ["openloop_ac.request.json", "openloop_op.request.json"])
        self.assertIn("  error: batch_no_capacity: BATCH_MAX_VCPU exhausted", r.stderr)

    # Issue #768: a leg `klt sim` exited 4 over because one corner graded
    # inconclusive is measured, not missing. The wrapper carries it, still
    # submits the other leg, and the document covers every corner.
    CARRIED = "mos_tt/1.08V/27C"

    def test_failed_ac_redirection_cannot_reuse_a_stale_envelope(self):
        with tempfile.TemporaryDirectory() as art:
            shutil.copyfile(AC_SIM, os.path.join(art, "ac.envelope.json"))
            # Refuse to overwrite the old AC file, even when tests run as root.
            r, calls = measure({"KLT_PEX_ARTIFACTS_DIR": art, "SHELLOPTS": "noclobber"})
        self.assertEqual(r.returncode, 1)
        self.assertEqual(r.stdout, "")
        self.assertEqual(requests(calls), [])
        self.assertIn("klt sim exited 1", r.stderr)

    def test_exit_4_requires_an_inconclusive_corner(self):
        r, calls = measure({"STUB_KLT_RC_AC": "4"})
        self.assertEqual(r.returncode, 1)
        self.assertEqual(r.stdout, "")
        self.assertEqual(requests(calls), ["openloop_ac.request.json"])
        self.assertIn("no inconclusive corner", r.stderr)

    def test_inconclusive_envelope_cannot_recover_a_failed_submission(self):
        with tempfile.TemporaryDirectory() as d:
            ac = with_inconclusive(AC_SIM, d, "mos_tt", 1.08, 27)
            r, calls = measure({"STUB_KLT_AC": ac, "STUB_KLT_RC_AC": "87"})
        self.assertEqual(r.returncode, 1)
        self.assertEqual(r.stdout, "")
        self.assertEqual(requests(calls), ["openloop_ac.request.json"])
        self.assertIn("klt sim exited 87", r.stderr)

    def test_exit_4_over_an_inconclusive_ac_corner_is_carried_and_op_is_submitted(self):
        with tempfile.TemporaryDirectory() as d:
            ac = with_inconclusive(AC_SIM, d, "mos_tt", 1.08, 27)
            r, calls = measure({"STUB_KLT_AC": ac, "STUB_KLT_RC_AC": "4"})
            with mock.patch("sys.stderr", new_callable=io.StringIO):
                buf = io.StringIO()
                km.convert(ac, OP_SIM, committed_specs(), buf)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(requests(calls), ["openloop_ac.request.json", "openloop_op.request.json"])
        self.assertIn("klt sim exited 4", r.stderr)
        self.assertIn("(ac) envelope carried", r.stderr)
        self.assertNotIn("(op) envelope carried", r.stderr)   # a clean leg is judged on its own
        self.assertIn("AC corner mos_tt/1.08V/27C graded inconclusive, carried as null rows: nonconvergence", r.stderr)
        self.assertEqual(r.stdout, buf.getvalue())
        doc = json.loads(r.stdout)
        self.assertEqual(len(doc["corners"]), 45)
        m = rows(doc, self.CARRIED)
        self.assertEqual([m[n]["value"] for n in ("av0_db", "gbw_hz", "pm_deg")], [None, None, None])
        self.assertIsInstance(m["iq_a"]["value"], float)
        self.assertEqual(sum(x["value"] is None for c in doc["corners"] for x in c["measurements"]), 3)

    def test_exit_4_over_an_inconclusive_op_corner_withholds_all_four_rows(self):
        with tempfile.TemporaryDirectory() as d:
            op = with_inconclusive(OP_SIM, d, "mos_tt", 1.08, 27)
            r, calls = measure({"STUB_KLT_OP": op, "STUB_KLT_RC_OP": "4"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(requests(calls), ["openloop_ac.request.json", "openloop_op.request.json"])
        doc = json.loads(r.stdout)
        self.assertEqual(len(doc["corners"]), 45)
        m = rows(doc, self.CARRIED)
        self.assertEqual([x["value"] for x in m.values()], [None] * 4)
        self.assertTrue(all(x["message"].startswith("OP leg graded inconclusive: nonconvergence")
                            for x in m.values()))
        self.assertEqual(sum(x["value"] is None for c in doc["corners"] for x in c["measurements"]), 4)

    def test_exit_4_requires_an_inconclusive_run_status(self):
        # A run graded error/not_checked also exits 4; one inconclusive corner
        # among graded ones does not make it carriable.
        for leg, src, submitted in (("AC", AC_SIM, ["openloop_ac.request.json"]),
                                    ("OP", OP_SIM, ["openloop_ac.request.json",
                                                    "openloop_op.request.json"])):
            for status in ("error", "not_checked", None):
                with self.subTest(leg=leg, status=status), tempfile.TemporaryDirectory() as d:
                    path = with_inconclusive(src, d, "mos_tt", 1.08, 27)
                    with open(path) as f:
                        env = json.load(f)
                    env["status"] = status
                    with open(path, "w") as f:
                        json.dump(env, f)
                    r, calls = measure({"STUB_KLT_" + leg: path, "STUB_KLT_RC_" + leg: "4"})
                    self.assertEqual(r.returncode, 1)
                    self.assertEqual(r.stdout, "")
                    self.assertEqual(requests(calls), submitted)
                    self.assertIn(f"run status {status!r}", r.stderr)

    def test_exit_4_over_an_error_corner_stays_loud(self):
        with tempfile.TemporaryDirectory() as d:
            with open(AC_SIM) as f:
                env = json.load(f)
            next(c for c in env["corners"] if c["process"] == "mos_tt")["status"] = "error"
            ac = os.path.join(d, "ac.json")
            with open(ac, "w") as f:
                json.dump(env, f)
            r, calls = measure({"STUB_KLT_AC": ac, "STUB_KLT_RC_AC": "4"})
        self.assertEqual(r.returncode, 1)
        self.assertEqual(r.stdout, "")
        self.assertEqual(requests(calls), ["openloop_ac.request.json"])
        self.assertIn("status=error", r.stderr)
        self.assertIn("produced no gradable envelope", r.stderr)

    def test_an_incomplete_exit_4_envelope_is_loud_on_any_grid(self):
        # Coverage is judged against the generated request, restricted or not:
        # an AC envelope holding only the carried corner is not the leg.
        with tempfile.TemporaryDirectory() as d:
            with open(with_inconclusive(AC_SIM, d, "mos_tt", 1.08, 27)) as f:
                env = json.load(f)
            env["corners"] = [c for c in env["corners"] if c["status"] == "inconclusive"]
            ac = os.path.join(d, "one.json")
            with open(ac, "w") as f:
                json.dump(env, f)
            for points, count in (("", 45), ("mos_tt:27:1.08 mos_tt:125:1.08", 2)):
                with self.subTest(SG13G2_PEX_POINTS=points):
                    r, calls = measure({"STUB_KLT_AC": ac, "STUB_KLT_RC_AC": "4",
                                        "SG13G2_PEX_POINTS": points})
                    self.assertEqual(r.returncode, 1)
                    self.assertEqual(r.stdout, "")
                    self.assertEqual(requests(calls), ["openloop_ac.request.json"])
                    self.assertIn(f"measured 1, requested {count}", r.stderr)

    def test_exit_4_ac_requires_the_requested_input_bias(self):
        with tempfile.TemporaryDirectory() as d:
            ac = with_inconclusive(AC_SIM, d, "mos_tt", 1.08, 27)
            with open(ac) as f:
                env = json.load(f)
            c = next(c for c in env["corners"]
                     if c["corner_id"] == "mos_tt/vdd=1.200_vinp=0.600V/27C")
            c["supply_v"]["vinp"] = 0.54  # valid at 1.08 V only
            c["corner_id"] = "mos_tt/vdd=1.200_vinp=0.540V/27C"
            with open(ac, "w") as f:
                json.dump(env, f)
            r, calls = measure({"STUB_KLT_AC": ac, "STUB_KLT_RC_AC": "4"})
        self.assertEqual(r.returncode, 1)
        self.assertEqual(r.stdout, "")
        self.assertEqual(requests(calls), ["openloop_ac.request.json"])
        self.assertIn("mos_tt/vdd=1.200_vinp=0.540V/27C", r.stderr)
        self.assertIn("outside the requested grid", r.stderr)

    def test_exit_4_ac_rejects_boolean_phase(self):
        with tempfile.TemporaryDirectory() as d:
            ac = with_inconclusive(AC_SIM, d, "mos_tt", 1.08, 27)
            with open(ac) as f:
                env = json.load(f)
            c = next(c for c in env["corners"]
                     if c["corner_id"] == "mos_ff/vdd=1.320_vinp=0.660V/125C")
            phase = next(m for m in c["measurements"] if m["name"] == "phase_at_ugf_rad")
            phase["value"] = False
            with open(ac, "w") as f:
                json.dump(env, f)
            r, calls = measure({"STUB_KLT_AC": ac, "STUB_KLT_RC_AC": "4"})
        self.assertEqual(r.returncode, 1)
        self.assertEqual(r.stdout, "")
        self.assertEqual(requests(calls), ["openloop_ac.request.json"])
        self.assertIn("phase_at_ugf_rad has no finite value", r.stderr)

    def test_an_omitted_requested_op_measurement_is_loud(self):
        with tempfile.TemporaryDirectory() as d:
            with open(with_inconclusive(OP_SIM, d, "mos_tt", 1.08, 27)) as f:
                env = json.load(f)
            c = next(c for c in env["corners"]
                     if (c["process"], c["supply_v"]["vdd"], c["temperature_c"]) == ("mos_ff", 1.32, 125))
            c["measurements"] = [m for m in c["measurements"] if m["name"] != "op_vcm_frac"]
            op = os.path.join(d, "omitted.json")
            with open(op, "w") as f:
                json.dump(env, f)
            r, calls = measure({"STUB_KLT_OP": op, "STUB_KLT_RC_OP": "4"})
        self.assertEqual(r.returncode, 1)
        self.assertEqual(r.stdout, "")
        self.assertEqual(requests(calls), ["openloop_ac.request.json", "openloop_op.request.json"])
        self.assertIn("missing op_vcm_frac", r.stderr)

    def test_a_carried_ac_leg_does_not_hide_a_refused_op_submit(self):
        with tempfile.TemporaryDirectory() as d:
            ac = with_inconclusive(AC_SIM, d, "mos_tt", 1.08, 27)
            r, calls = measure({"STUB_KLT_AC": ac, "STUB_KLT_RC_AC": "4"}, refuse="op")
        self.assertEqual(r.returncode, 1)
        self.assertEqual(r.stdout, "")
        self.assertEqual(requests(calls), ["openloop_ac.request.json", "openloop_op.request.json"])
        self.assertIn("  error: batch_no_capacity: BATCH_MAX_VCPU exhausted", r.stderr)


# Writes the netlist and the report like `klt pex`, keeps envelopes only for the
# sides named in STUB_SIDES, and exits STUB_RC.
STUB_PEX = """#!/usr/bin/env python3
import os, sys
arg = lambda flag: sys.argv[sys.argv.index(flag) + 1]
open(arg("-o"), "w").write("new netlist\\n")
for side in os.environ["STUB_SIDES"].split():
    d = os.path.join(arg("--outdir"), "measure", side)
    os.makedirs(d)
    for kind in ("ac", "op"):
        open(os.path.join(d, kind + ".envelope.json"), "w").write(side + " " + kind)
print('{"status": "error", "delta": []}')
sys.exit(int(os.environ["STUB_RC"]))
"""


class RunPex(unittest.TestCase):
    """run_pex.sh in a scratch tree with a stub klt: keeping evidence never
    changes the exit code of a run that wrote a report."""

    def run_pex(self, sides, rc):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        for rel in ("layout/opamp_core/run_pex.sh", "sim/env.sh"):
            os.makedirs(os.path.dirname(os.path.join(d, rel)), exist_ok=True)
            shutil.copy(os.path.join(REPO_ROOT, rel), os.path.join(d, rel))
        stub = os.path.join(d, "bin", "klt")
        os.makedirs(os.path.dirname(stub))
        with open(stub, "w") as f:
            f.write(STUB_PEX)
        os.chmod(stub, 0o755)
        env = dict(os.environ, PATH=os.path.dirname(stub) + os.pathsep + os.environ["PATH"],
                   PDK_ROOT=d, STUB_SIDES=sides, STUB_RC=str(rc))
        r = subprocess.run(["bash", os.path.join(d, "layout/opamp_core/run_pex.sh")], env=env,
                           capture_output=True, text=True, check=False, timeout=120)
        records = os.path.join(d, "sim/post-layout/records")
        kept = sorted(os.path.relpath(os.path.join(root, n), records).split(os.sep, 1)[1]
                      for root, _, names in os.walk(records) for n in names)
        return d, r, kept

    def assert_report_landed(self, d, r, rc):
        self.assertEqual(r.returncode, rc, r.stderr)
        self.assertIn("status/delta_rows=error 0", r.stdout)
        for name in ("pex_report.json", "opamp_core_pex.spice"):
            self.assertTrue(os.path.exists(os.path.join(d, "layout/opamp_core", name)), name)

    def test_both_legs_are_kept(self):
        d, r, kept = self.run_pex("schematic extracted", 0)
        self.assert_report_landed(d, r, 0)
        self.assertEqual(kept, [f"{s}/{k}.sim.json" for s in ("extracted", "schematic")
                                for k in ("ac", "op")])

    def test_skipped_extracted_leg_keeps_the_exit_code(self):
        d, r, kept = self.run_pex("schematic", 4)
        self.assert_report_landed(d, r, 4)
        self.assertEqual(kept, ["schematic/ac.sim.json", "schematic/op.sim.json"])
        self.assertIn("no extracted/ac envelope", r.stderr)

    def test_no_envelope_leaves_no_record(self):
        d, r, kept = self.run_pex("", 4)
        self.assert_report_landed(d, r, 4)
        self.assertFalse(os.path.exists(os.path.join(d, "sim/post-layout/records")))


class DrawnRunRecord(unittest.TestCase):
    def test_extracted_ac_table_matches_runner_reports(self):
        record = Path(HERE) / "records" / "20261227-162805-b24fc56e"
        schematic = json.loads((record / "schematic/ac.runner-report.json").read_text())
        extracted = json.loads((record / "extracted/ac.runner-report.json").read_text())
        rows = {}
        for line in (record / "README.md").read_text().splitlines():
            if line.startswith("| `"):
                name, *cells = (cell.strip() for cell in line.strip("|").split("|"))
                rows[name.strip("`")] = cells

        # A finite passing reading at a diagnostic-rejected corner cannot
        # count towards the bound, even if every numeric reading passes.
        graded = [c for c in extracted["corners"] if c["status"] in ("pass", "fail")]
        for name in ("av0_db", "gbw_hz"):
            with self.subTest(measurement=name):
                summary = next(m for m in extracted["measurements"] if m["name"] == name)
                within = sum(m["value"] >= summary["limits"]["min"]
                             for c in graded for m in c["measurements"] if m["name"] == name)
                verdict = rows[name][-1]
                self.assertIn(summary["status"], verdict)
                self.assertIn(f"{within}/{len(graded)}", verdict)

        def values_by_corner(report, name):
            return {c["corner_id"]: m["value"] for c in report["corners"]
                    for m in c["measurements"] if m["name"] == name}

        before = values_by_corner(schematic, "av0_db")
        after = values_by_corner(extracted, "av0_db")
        self.assertEqual(before.keys(), after.keys())
        gain_delta = [after[k] - before[k] for k in before]
        self.assertIn(f"{min(gain_delta):+.5f} to {max(gain_delta):+.5f} dB", rows["av0_db"])

        phase = values_by_corner(extracted, "phase_at_ugf_rad")
        failed, = (c for c in graded if c["status"] == "fail")
        pm = 180 + math.degrees(phase[failed["corner_id"]])
        self.assertIn(f"{pm:.2f} deg", rows["pm_deg"][1])
        self.assertIn("FAIL", rows["pm_deg"][-1])
        self.assertIn(failed["corner_id"], rows["pm_deg"][-1])


PEX_TABLE = {"av0_db": (1, 2, "dB", "abs5"), "gbw_hz": (1e-6, 2, "MHz", "pct"),
             "pm_deg": (1, 2, "deg", "abs2"), "iq_a": (1e6, 2, "uA", "na")}


class CommandModeRecord(unittest.TestCase):
    """records/20261227-225831-e235e5e9, the first complete `klt pex` report
    on the drawn netlist (issue #86): the report is rebuilt from the four
    committed `klt sim` envelopes, every envelope names its batch job, and
    the README's table states what the report and check_bounds.py say.

    PEX_TABLE is how that table prints each row: (value scale, decimals,
    unit, how the extracted-vs-schematic range reads: `abs5`/`abs2` as an
    absolute difference in the unit at 5 or 2 decimals, `pct` per corner
    against its schematic value, `na` in nA)."""

    RECORD = Path(HERE) / "records" / "20261227-225831-e235e5e9"
    REPORT = Path(REPO_ROOT) / "layout" / "opamp_core" / "pex_report.json"
    UNRESOLVED = "mos_tt/1.08V/27C"
    ENVELOPE_UNRESOLVED = "mos_tt/vdd=1.080_vinp=0.540V/27C"
    MISS = "mos_ff/1.32V/125C"
    ENVELOPE_MISS = "mos_ff/vdd=1.320_vinp=0.660V/125C"

    @classmethod
    def leg(cls, side, kind):
        return json.loads((cls.RECORD / side / f"{kind}.sim.json").read_text())

    @classmethod
    def document(cls, side):
        buf = io.StringIO()
        with mock.patch("sys.stderr", new_callable=io.StringIO):
            km.convert(cls.RECORD / side / "ac.sim.json", cls.RECORD / side / "op.sim.json",
                       committed_specs(), buf)
        return {c["corner_id"]: {m["name"]: m["value"] for m in c["measurements"]}
                for c in json.loads(buf.getvalue())["corners"]}

    @staticmethod
    def readme_rows():
        rows = {}
        for line in (CommandModeRecord.RECORD / "README.md").read_text().splitlines():
            if line.startswith("| `"):
                name, *cells = (cell.strip().replace("**", "").replace("`", "") for cell in line.strip("|").split("|"))
                rows[name.strip("`")] = cells
        return rows

    def test_every_leg_ran_as_a_batch_job_the_readme_names(self):
        readme = (self.RECORD / "README.md").read_text()
        for side in ("schematic", "extracted"):
            for kind in ("ac", "op"):
                env = self.leg(side, kind)
                remote = env["environment"]["remote"]
                with self.subTest(leg=f"{side}/{kind}"):
                    self.assertEqual(env["environment"]["backend"]["resolved"], "batch")
                    self.assertTrue(remote["job_id"].startswith("klt-sim-"))
                    self.assertEqual((remote["state"], str(remote["exit_code"])),
                                     ("done", "0") if side == "schematic" else ("failed", "4"))
                    self.assertIn(remote["job_id"], readme)
                    self.assertEqual(len(env["corners"]), 45)
                    self.assertEqual(env["provenance"]["klt_version"], remote["client_klt_version"])
        ac, op = (self.leg("extracted", k) for k in ("ac", "op"))
        self.assertEqual([c["corner_id"] for c in ac["corners"] if c["status"] == "fail"], [self.ENVELOPE_MISS])
        for env in (ac, op):
            self.assertEqual([c["corner_id"] for c in env["corners"] if c["status"] == "inconclusive"],
                             [self.ENVELOPE_UNRESOLVED])
            self.assertEqual(env["status"], "inconclusive")

    def test_the_report_is_the_four_envelopes(self):
        report = json.loads(self.REPORT.read_text())
        self.assertEqual(report["measurement"]["mode"], "command")
        self.assertEqual((len(report["delta"]), report["corner_count"]), (180, 45))
        docs = {side: self.document(side) for side in ("schematic", "extracted")}
        for r in report["delta"]:
            with self.subTest(row=f"{r['spec_row']}@{r['corner_id']}"):
                self.assertEqual(r["schematic_value"], docs["schematic"][r["corner_id"]][r["spec_row"]])
                self.assertEqual(r["extracted_value"], docs["extracted"][r["corner_id"]][r["spec_row"]])
                self.assertEqual(r["status"], "pass" if r["extracted_value"] is not None else "error")
        errors = [r for r in report["delta"] if r["status"] == "error"]
        self.assertEqual(sorted(r["spec_row"] for r in errors), ["av0_db", "gbw_hz", "iq_a", "pm_deg"])
        self.assertEqual({r["corner_id"] for r in errors}, {self.UNRESOLVED})
        self.assertTrue(all("graded inconclusive" in r["error"]["message"] for r in errors))
        self.assertEqual((report["passed"], report["failed"], report["errored"]), (176, 0, 4))

    def test_the_legs_ran_the_committed_netlists(self):
        report = json.loads(self.REPORT.read_text())
        root = Path(REPO_ROOT)
        self.assertEqual(report["provenance"]["input"]["content_hash"],
                         "sha256:" + hashlib.sha256((root / report["layout"]["path"]).read_bytes()).hexdigest())
        for side, path, field in (("schematic", "design/netlist/opamp_core.spice", "reference_netlist_sha256"),
                                  ("extracted", "layout/opamp_core/opamp_core_pex.spice", None)):
            digest = hashlib.sha256((root / path).read_bytes()).hexdigest()
            for kind in ("ac", "op"):
                closure = self.leg(side, kind)["environment"]["remote"]["runner_netlist_closure"]
                self.assertEqual(closure[1]["sha256"], digest, f"{side}/{kind}")
            if field:
                self.assertEqual(report[field], "sha256:" + digest)
            else:
                self.assertEqual(report["extraction"]["netlist_sha256"], digest)

    def test_the_table_states_the_verdict(self):
        report = json.loads(self.REPORT.read_text())
        ok, lines = cb.grade(report)
        self.assertFalse(ok)
        self.assertEqual([l.strip() for l in lines if l.strip().startswith("violates:")],
                         [f"violates: {self.MISS}"])
        self.assertEqual(sum(l.strip().startswith("unresolved:") for l in lines), 4)
        rows = self.readme_rows()
        self.assertEqual(sorted(rows), sorted(cb.BOUNDS))
        by = {}
        for r in report["delta"]:
            by.setdefault(r["spec_row"], {})[r["corner_id"]] = r
        for name, (scale, prec, unit, how) in PEX_TABLE.items():
            with self.subTest(row=name):
                graded = {c: r for c, r in by[name].items() if r["extracted_value"] is not None}
                head, = (l for l in lines if f" {name}: " in l)
                verdict = head.split(name + ":", 1)[0].strip()
                self.assertEqual(len(graded), 44)
                self.assertEqual(by[name][self.UNRESOLVED]["extracted_value"], None)
                self.assertTrue(rows[name][-1].startswith(verdict), (verdict, rows[name][-1]))
                worst = (min if name != "iq_a" else max)(graded, key=lambda c: graded[c]["extracted_value"])
                self.assertIn(f"{graded[worst]['extracted_value'] * scale:.{prec}f} {unit}", rows[name][1])
                diff = [graded[c]["extracted_value"] - graded[c]["schematic_value"] for c in graded]
                if how == "pct":
                    pct = [100 * (diff[i] / r["schematic_value"]) for i, r in enumerate(graded.values())]
                    rng = f"{min(pct):+.2f} to {max(pct):+.2f} %"
                elif how == "na":
                    rng = f"{min(diff) * 1e9:+.1f} to {max(diff) * 1e9:+.1f} nA"
                else:
                    digits = 5 if how == "abs5" else 2
                    rng = f"{min(diff):+.{digits}f} to {max(diff):+.{digits}f} {unit}"
                self.assertIn(rng, rows[name][2], rng)
                if name == "pm_deg":
                    self.assertEqual(rows[name][-1], f"FAIL (1 of 44 graded corners, 1 unresolved) at {self.MISS}")
                else:
                    self.assertEqual(rows[name][-1], f"{verdict}; 44/44 graded corners within bound")


if __name__ == "__main__":
    unittest.main()
