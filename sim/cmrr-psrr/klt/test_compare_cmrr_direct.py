#!/usr/bin/env python3
"""Offline tests for compare_cmrr_direct.py (issue #505).

    python3 -m unittest discover -s sim/cmrr-psrr/klt -p 'test_*.py'

The committed CMRR envelope, the PSRR direct envelope run under the same fleet
image, and the superseded harness record are the baseline. The tests that carry
weight are the negative controls, each of which must fail and name the cause:
a swapped common-mode/supply stimulus, a stale or misjoined Av0 point (wrong
corner, wrong DUT hash), a failed plateau guard (shown, not hidden), and an old
fixed-harness record presented as batch evidence.

Issue #716: the harness record is a control for its own circuit only. An
envelope of a changed netlist is compared with this run's PSRR deck and the
stimulus check, never with the harness Acm0, and the report says so.
"""

from __future__ import annotations

import contextlib
import copy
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
import compare_cmrr_direct as C  # noqa: E402
from klt_envelope import InputError  # noqa: E402
from stimulus_fixtures import shift_gains, simulate_netlist  # noqa: E402

RECORDS = os.path.join(HERE, "records")
# The lumped-netlist envelopes and netlist these tests were written against:
# since issue #237 the newest envelopes and the design netlist are the drawn
# fingering, a different circuit from the harness record below.
CMRR = os.path.join(RECORDS, "20261125-011804-02d78dd.cmrr.sim.json")
PSRR = os.path.join(RECORDS, "20261125-011604-02d78dd.direct.sim.json")
HARNESS = os.path.join(HERE, "..", "records", "20260921-151815-707b34c.csv")
NETLIST = Path(HERE).parents[2] / "sim/cmrr-psrr/netlist-snapshots/20260921-151815-707b34c/opamp_core.spice"
RESIZED = NETLIST.read_text().replace("w=3.2u l=0.13u", "w=3.3u l=0.13u", 1)
RECOMMENTED = NETLIST.read_text().replace("XM1 d1", "* reviewed by hand\n\nXM1 d1", 1)


def _load(path):
    with open(path) as f:
        return json.load(f)


def _read(path):
    with open(path) as f:
        return f.read()


def _meas(env, idx, name):
    return next(m for m in env["corners"][idx]["measurements"] if m["name"] == name)


class CompareCmrrDirect(unittest.TestCase):
    def setUp(self):
        self.cmrr, self.psrr = _load(CMRR), _load(PSRR)
        self.harness = C.load_harness(HARNESS)
        self.cbody, self.pbody = _read(C.DEFAULT_CMRR_BODY), _read(C.DEFAULT_PSRR_BODY)

    def _compare(self, cmrr=None, psrr=None, cbody=None, pbody=None, harness_csv=HARNESS):
        cmrr, psrr = cmrr or self.cmrr, psrr or self.psrr
        return C.compare(C.index_envelope(cmrr), C.index_envelope(psrr, "psrr", C.PSRR_MEASUREMENTS), self.harness,
                         cmrr, psrr, cbody or self.cbody, pbody or self.pbody, harness_csv)

    def _changed(self, text, d_av0=0.4, d_operand=-0.3):
        """A staged design netlist and both envelopes as simulations of it, with moved gains."""
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        netlist = Path(temp.name) / "opamp_core.spice"
        netlist.write_text(text)
        cmrr, psrr = copy.deepcopy(self.cmrr), copy.deepcopy(self.psrr)
        digest = hashlib.sha256(netlist.read_bytes()).hexdigest()
        for doc in (cmrr, psrr):
            simulate_netlist(doc, digest)
            if d_av0 or d_operand:
                shift_gains(doc, d_av0, d_operand)
        return netlist, cmrr, psrr

    def test_baseline_agrees(self):
        rep = self._compare()
        self.assertEqual(rep["status"], "agree")
        self.assertEqual(rep["points_compared"], 45)
        self.assertEqual(rep["row"]["worst"]["point"], "mos_fs_125C_1.08V")
        self.assertEqual(rep["row"]["worst"]["verdict"], "pass")
        self.assertEqual(rep["plateau_guard_failures"], [])

    def test_harness_av0_shift_is_reported_not_hidden(self):
        shift = self._compare()["row"]["harness_shift_db"]
        # The committed open-loop record's own shift vs the floating-inn record.
        self.assertAlmostEqual(shift["av0_min"], 0.2199, places=3)
        self.assertAlmostEqual(shift["av0_max"], 1.785, places=3)

    def test_envelope_bodies_are_the_committed_bodies(self):
        C.check_body_hash(self.cmrr, C.DEFAULT_CMRR_BODY, "cmrr")
        C.check_body_hash(self.psrr, C.DEFAULT_PSRR_BODY, "psrr")
        with self.assertRaisesRegex(InputError, "stale or different body"):
            C.check_body_hash(self._with_closure(self.cmrr, C.DEFAULT_CMRR_BODY, "0" * 64), C.DEFAULT_CMRR_BODY, "cmrr")

    @staticmethod
    def _with_closure(env, body, sha):
        env = copy.deepcopy(env)
        for c in env["environment"]["netlist_closure"]:
            if c["path"].endswith(os.path.basename(body)):
                c["sha256"] = sha
        return env

    # --- negative control: swapped common-mode / supply stimulus
    def test_swapped_stimulus_body_refused(self):
        swapped = self.cbody.replace("Vcmb inpb midb dc 0 ac 1", "Vsrip vddb vdd dc 0 ac 1")
        with self.assertRaisesRegex(InputError, "swapped stimulus|AC sources"):
            self._compare(cbody=swapped)
        with self.assertRaisesRegex(InputError, "Vcmb"):
            self._compare(pbody=self.pbody + "Vcmb inpb midb dc 0 ac 1\n")

    def test_ac_magnitude_is_read_from_the_source_card(self):
        card = "Vsrip vddb vdd dc 0 ac 1"
        for magnitude in ("0.5", "1m", "1.001", "1e-1", "1e", "0.5 ac 1"):
            with self.subTest(magnitude=magnitude):
                changed = self.pbody.replace(card, f"Vsrip vddb vdd dc 0 ac {magnitude} $ ac 1")
                with self.assertRaisesRegex(InputError, "PSRR body: Vsrip must have unit AC magnitude"):
                    C.check_stimulus(self.cbody, changed)
        C.check_stimulus(self.cbody, self.pbody.replace(card, "Vsrip vddb vdd dc 0\n+ AC 0.1E1 $ ac 0.5"))
        commented = "Vsrip vddb vdd dc 0\r\n* AC specifications follow\r\n+ AC 1"
        C.check_stimulus(self.cbody, self.pbody.replace(card, commented))
        conditional_dc = card + "\n.if(1)\nVsrip vddb vdd dc 0\n.endif"
        with self.assertRaisesRegex(InputError, "PSRR body: Vsrip must have unit AC magnitude"):
            C.check_stimulus(self.cbody, self.pbody.replace(card, conditional_dc))

    def test_unit_sources_must_drive_the_expected_nodes(self):
        for label, cmrr, psrr in (
            ("CMRR body: Vinp", self.cbody.replace("Vinp inpa", "Vinp inpb"), self.pbody),
            ("PSRR body: Vinp", self.cbody, self.pbody.replace("Vinp inpa", "Vinp inpb")),
            ("PSRR body: Vsrip", self.cbody, self.pbody.replace("Vsrip vddb", "Vsrip outb")),
        ):
            with self.subTest(source=label), self.assertRaisesRegex(InputError, label + " must drive"):
                C.check_stimulus(cmrr, psrr)

    def test_solver_options_in_the_netlist_and_control_commands(self):
        for card in (
            ".OPT tnom=27,RELTOL = 0.01",
            '.option "reltol"=0.01',
            ".option tnom=27 $ nominal temperature\n* continued below\n+ reltol=0.01",
            ".options tnom=27 \\\\\n reltol=0.01",
            ".subckt child a\n.opt reltol=0.01\nr1 a 0 1k\n.ends\nx1 vdd child",
            ".if (1)\n.options reltol=0.01\n.endif",
            ".control\nset r=0.01\noption reltol=$r\n.endc",
            "*# set reltol=0.01",
        ):
            with self.subTest(card=card), self.assertRaisesRegex(InputError, "CMRR body: reltol"):
                C.check_stimulus(self.cbody + card + "\n", self.pbody)
        comments = "* .options reltol=0.01\n.option tnom=27 $ reltol=0.01\n*# echo reltol=0.01\n"
        C.check_stimulus(self.cbody + comments + '*# set label="default reltol=0.001"\n', self.pbody)

    def test_input_coupling_requires_one_top_level_unit_capacitor(self):
        card = "Cinna_acgnd inna vss 1"
        for replacement in (
            card + "m $ 1 F",
            card + "\nCextra inna inpa 1",
            ".subckt unused inna vss\n" + card + "\n.ends",
            ".if (0)\n" + card + "\n.endif",
            card + "\n.if (1)\nCextra inna inpa 1\n.endif",
        ):
            with self.subTest(replacement=replacement), self.assertRaisesRegex(InputError, "CMRR body: inna"):
                C.check_stimulus(self.cbody.replace(card, replacement), self.pbody)
        reversed_pins = "Cinna_acgnd VSS INNA\n+ 1.0E0 $ 1 F"
        C.check_stimulus(self.cbody.replace(card, reversed_pins), self.pbody)

    def test_sources_and_loads_must_be_in_the_top_level_circuit(self):
        source = "Vsrip vddb vdd dc 0 ac 1"
        load = "Cloadb outb vss 2e-12"
        for block in (".subckt unused a b\n{}\n.ends", ".control\n{}\n.endc", ".end\n{}"):
            with self.subTest(block=block):
                # Move both cards out of the circuit, keeping their text intact.
                body = self.pbody.replace(source, "").replace(load, "")
                body += block.format(source + "\n" + load) + "\n"
                with self.assertRaisesRegex(InputError, "PSRR body AC sources"):
                    C.check_stimulus(self.cbody, body)
                self.assertIsNone(C.output_load_f(body))

                # The same out-of-scope copies cannot shadow valid circuit cards.
                body = self.pbody + block.format(source + "\n" + load) + "\n"
                C.check_stimulus(self.cbody, body)
                self.assertEqual(C.output_load_f(body), C.output_load_f(self.pbody))

    def test_nested_branches_keep_the_outer_condition_until_endif(self):
        card = "Cinna_acgnd inna vss 1"
        inner = ".IF(0)\nRinner inpa 0 1k\n.ENDIF"
        for branch in (".elseif (0)", ".else"):
            with self.subTest(branch=branch):
                prefix = f".if (0)\n{inner}\n{branch}\n"
                with self.assertRaisesRegex(InputError, "CMRR body: inna"):
                    C.check_stimulus(self.cbody.replace(card, prefix + card + "\n.endif"), self.pbody)
                C.check_stimulus(self.cbody.replace(card, prefix + "Router inpa 0 1k\n.endif\n" + card), self.pbody)

    def test_swapped_stimulus_values_are_out_of_tolerance(self):
        env = copy.deepcopy(self.cmrr)
        for i, c in enumerate(env["corners"]):  # copy B excited by the supply: Acm0 reads Avs0
            avs = next(m["value"] for m in self.psrr["corners"][i]["measurements"] if m["name"] == "avs0_db")
            _meas(env, i, "acm0_db")["value"] = avs
            _meas(env, i, "cmrr_db")["value"] = _meas(env, i, "av0_db")["value"] - avs
        rep = self._compare(cmrr=env)
        self.assertEqual(rep["status"], "disagree")
        self.assertTrue(any("acm0_db" in m and "wrong common-mode stimulus" in m for m in rep["out_of_tolerance"]))

    # --- negative control: stale or misjoined Av0
    def test_misjoined_av0_point_names_the_point(self):
        env = copy.deepcopy(self.cmrr)
        env["corners"][4], env["corners"][5] = copy.deepcopy(env["corners"][5]), copy.deepcopy(env["corners"][4])
        env["corners"][4]["corner_id"], env["corners"][5]["corner_id"] = self.cmrr["corners"][4]["corner_id"], self.cmrr["corners"][5]["corner_id"]
        for i in (4, 5):
            for k in ("process", "supply_v", "temperature_c"):
                env["corners"][i][k] = self.cmrr["corners"][i][k]
        rep = self._compare(cmrr=env)
        self.assertEqual(rep["status"], "disagree")
        self.assertTrue(any("av0_db" in m and "stale or misjoined Av0" in m for m in rep["out_of_tolerance"]))

    def test_stale_av0_value_refused(self):
        env = copy.deepcopy(self.cmrr)
        _meas(env, 9, "av0_db")["value"] += 0.3
        _meas(env, 9, "cmrr_db")["value"] += 0.3
        rep = self._compare(cmrr=env)
        self.assertEqual(rep["status"], "disagree")
        self.assertEqual(len(rep["out_of_tolerance"]), 1)

    def test_inconsistent_cmrr_is_out_of_tolerance(self):
        env = copy.deepcopy(self.cmrr)
        _meas(env, 2, "cmrr_db")["value"] += 0.01
        self.assertIn("av0_db - acm0_db", self._compare(cmrr=env)["out_of_tolerance"][0])

    def test_wrong_dut_hash_refused(self):
        env = copy.deepcopy(self.cmrr)
        for c in env["environment"]["netlist_closure"]:
            if c["path"] == C.DUT:
                c["sha256"] = "0" * 64
        with self.assertRaisesRegex(InputError, "different DUT"):
            self._compare(cmrr=env)

    def test_different_engine_refused(self):
        env = copy.deepcopy(self.cmrr)
        env["environment"]["engine_version"] = "46"
        with self.assertRaisesRegex(InputError, "engine_version differs"):
            self._compare(cmrr=env)

    def test_single_job_worker_banner_is_optional_but_must_agree_when_present(self):
        env = self.cmrr["environment"]
        job = env["remote"]["fleet"][0]
        env["remote"] = job
        simulator = job["worker_environment"]["simulator"]
        del simulator["version_banner"]
        self.assertEqual(self._compare()["conditions"]["engine_version"], "47")
        simulator["version_banner"] = "** ngspice-45 and ngspice-47"
        with self.assertRaisesRegex(InputError, "worker simulator.*expected ngspice-47"):
            self._compare()

    # --- negative control: failed plateau guard is a result
    def test_plateau_miss_is_listed(self):
        env = copy.deepcopy(self.cmrr)
        m = _meas(env, 6, "cmrr_plateau_delta_db")
        m["value"], m["status"] = 0.2, "fail"
        env["corners"][6]["status"] = "fail"
        env["status"], env["passed"], env["failed"] = "fail", 44, 1
        rep = self._compare(cmrr=env)
        self.assertEqual(len(rep["plateau_guard_failures"]), 1)
        self.assertIn("0.2", rep["plateau_guard_failures"][0])
        self.assertEqual(rep["status"], "agree")  # a result, not a validation failure

    # --- negative control: an old fixed-harness record as batch evidence
    def test_harness_record_is_not_batch_evidence(self):
        with self.assertRaisesRegex(InputError, "not a klt sim envelope"):
            C.index_envelope({"rows": []})

    def test_local_run_is_not_batch_evidence(self):
        env = copy.deepcopy(self.cmrr)
        env["environment"].pop("remote")
        with self.assertRaisesRegex(InputError, "not batch evidence"):
            C.index_envelope(env)

    # --- envelope gate
    def test_missing_and_duplicate_points_refused(self):
        env = copy.deepcopy(self.cmrr)
        env["corners"].pop()
        env["corner_count"] = 44
        with self.assertRaises(InputError):
            C.index_envelope(env)
        env = copy.deepcopy(self.cmrr)
        env["corners"][1] = copy.deepcopy(env["corners"][0])
        with self.assertRaisesRegex(InputError, "duplicate"):
            C.index_envelope(env)

    def test_errored_measurement_refused(self):
        env = copy.deepcopy(self.cmrr)
        _meas(env, 0, "acm0_db")["status"] = "error"
        with self.assertRaises(InputError):
            C.index_envelope(env)

    def test_request_matches_bodies_and_guard(self):
        with open(os.path.join(HERE, "cmrr_direct.request.json")) as f:
            req = json.load(f)
        names = {m["name"]: m for m in req["measurements"]}
        self.assertEqual(names["cmrr_plateau_delta_db"]["limits"], {"max": C.PLATEAU_MAX_DB})
        self.assertNotIn("limits", names["cmrr_db"])  # superseded row: no bound is graded in the deck
        self.assertEqual(req["netlist"], "tb_cmrr_direct.body.spice")
        with open(os.path.join(HERE, "psrr_direct.request.json")) as f:
            psrr_req = json.load(f)
        for k in ("corners", "models", "analysis", "options"):  # same run conditions as the PSRR deck
            self.assertEqual(req[k], psrr_req[k], k)

    def test_changed_circuit_skips_the_harness_control_and_says_so(self):
        netlist, cmrr, psrr = self._changed(RESIZED)
        with mock.patch.object(C, "CURRENT_DUT", netlist):
            rep = self._compare(cmrr=cmrr, psrr=psrr)
            self.assertEqual(self._compare()["status"], "agree")
        self.assertEqual((rep["status"], rep["out_of_tolerance"]), ("not_compared", []))
        self.assertEqual(rep["points_compared"], 45)
        skipped, = rep["not_compared"]
        self.assertIn("acm0_db", skipped["check"])
        self.assertIn("harness record", skipped["check"])
        self.assertEqual(skipped["baseline"], HARNESS)
        self.assertEqual(skipped["baseline_circuit"], C.SNAPSHOT.as_posix())
        self.assertEqual(skipped["simulated_circuit"], str(netlist))
        self.assertEqual(skipped["tolerance_db"], C.ACM0_HARNESS_ABS_DB)
        self.assertIn("another circuit", skipped["reason"])
        self.assertIn("check_stimulus", skipped["lost_coverage"])
        self.assertNotIn("harness_shift_db", rep["row"])
        self.assertNotIn("acm0_vs_harness_abs_db", rep["tolerances"])
        self.assertEqual(sorted(rep["tolerances"]), ["av0_vs_psrr_deck_abs_db", "consistency_abs_db"])
        for name in ("acm0_vs_harness_delta_db", "av0_vs_harness_shift_db", "cmrr_vs_harness_shift_db"):
            self.assertNotIn(name, rep["points"][0])
        self.assertTrue(all(abs(q["av0_vs_psrr_deck_delta_db"]) < C.AV0_JOIN_ABS_DB for q in rep["points"]))
        self.assertEqual(rep["row"]["worst"]["verdict"], "pass")
        text = C._summary(rep)
        self.assertIn("status not_compared", text)
        self.assertIn("NOT COMPARED: ", text)
        self.assertIn("Av0 vs this run's PSRR direct envelope", text)
        self.assertNotIn("harness record: Av0", text)

    def test_same_circuit_report_carries_no_not_compared_stanza(self):
        rep = self._compare()
        self.assertNotIn("not_compared", rep)
        self.assertEqual(sorted(rep["tolerances"]), ["acm0_vs_harness_abs_db", "av0_vs_psrr_deck_abs_db",
                                                     "consistency_abs_db"])
        self.assertIn("harness_shift_db", rep["row"])
        self.assertNotIn("NOT COMPARED", C._summary(rep))

    def test_changed_circuit_keeps_the_av0_join_and_the_consistency_checks(self):
        netlist, cmrr, psrr = self._changed(RESIZED)
        shift_gains(cmrr, 0.3, 0)
        with mock.patch.object(C, "CURRENT_DUT", netlist):
            rep = self._compare(cmrr=cmrr, psrr=psrr)
        self.assertEqual(rep["status"], "disagree")
        self.assertEqual(len(rep["out_of_tolerance"]), 45)
        self.assertTrue(all("stale or misjoined Av0" in m for m in rep["out_of_tolerance"]))
        self.assertEqual(len(rep["not_compared"]), 1)
        self.assertIn("OUT OF TOLERANCE: ", C._summary(rep))

    def test_changed_circuit_keeps_the_stimulus_check(self):
        netlist, cmrr, psrr = self._changed(RESIZED)
        swapped = self.cbody.replace("Vcmb inpb midb dc 0 ac 1", "Vsrip vddb vdd dc 0 ac 1")
        with mock.patch.object(C, "CURRENT_DUT", netlist):
            with self.assertRaisesRegex(InputError, "swapped stimulus|AC sources"):
                self._compare(cmrr=cmrr, psrr=psrr, cbody=swapped)
            with self.assertRaisesRegex(InputError, "Vcmb"):
                self._compare(cmrr=cmrr, psrr=psrr, pbody=self.pbody + "Vcmb inpb midb dc 0 ac 1\n")

    def test_comment_only_edit_is_the_same_circuit(self):
        self.assertEqual(C.normalized_netlist_hash(NETLIST),
                         C.normalized_netlist_hash(C.REPO / C.SNAPSHOT))
        netlist, cmrr, psrr = self._changed(RECOMMENTED, d_av0=0, d_operand=0)
        self.assertNotEqual(hashlib.sha256(netlist.read_bytes()).hexdigest(),
                            hashlib.sha256(NETLIST.read_bytes()).hexdigest())
        with mock.patch.object(C, "CURRENT_DUT", netlist):
            rep = self._compare(cmrr=cmrr, psrr=psrr)
        baseline = self._compare()
        self.assertEqual(rep["status"], "agree")
        self.assertNotIn("not_compared", rep)
        self.assertEqual({k: v for k, v in rep.items() if k != "conditions"},
                         {k: v for k, v in baseline.items() if k != "conditions"})

    def test_unknown_dut_is_refused(self):
        cmrr, psrr = simulate_netlist(copy.deepcopy(self.cmrr), "a" * 64), simulate_netlist(copy.deepcopy(self.psrr), "a" * 64)
        with self.assertRaisesRegex(InputError, "neither the current " + C.DUT):
            self._compare(cmrr=cmrr, psrr=psrr)
        with self.assertRaisesRegex(InputError, C.SNAPSHOT.as_posix()):
            self._compare(cmrr=cmrr, psrr=psrr)

    def test_missing_harness_snapshot_is_refused(self):
        orphan = os.path.join(HERE, "..", "records", "20261125-103814-7fb5ff0.csv")
        with self.assertRaisesRegex(InputError, "20261125-103814-7fb5ff0/opamp_core.spice is missing"):
            self._compare(harness_csv=orphan)

    def test_cli_exits_zero_on_a_not_compared_report(self):
        netlist, cmrr, psrr = self._changed(RESIZED)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        paths = []
        for name, doc in (("cmrr.sim.json", cmrr), ("direct.sim.json", psrr)):
            path = os.path.join(temp.name, name)
            with open(path, "w") as f:
                json.dump(doc, f)
            paths.append(path)
        report = os.path.join(temp.name, "report.json")
        out = io.StringIO()
        with mock.patch.object(C, "CURRENT_DUT", netlist), contextlib.redirect_stdout(out):
            rc = C.main(["compare", "--envelope", paths[0], "--psrr-envelope", paths[1],
                         "--harness-csv", HARNESS, "--json-out", report])
        self.assertEqual(rc, 0, out.getvalue())
        with open(report) as f:
            saved = json.load(f)
        self.assertEqual(saved["status"], "not_compared")
        self.assertEqual(saved["inputs"]["harness_csv"]["path"], HARNESS)
        self.assertIn("NOT COMPARED: ", out.getvalue())


if __name__ == "__main__":
    unittest.main()
