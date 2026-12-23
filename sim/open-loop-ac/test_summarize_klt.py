#!/usr/bin/env python3
"""Offline tests for sim/open-loop-ac/{summarize_klt.py,run_klt_record.sh} (issue #500).

  python3 -m unittest discover -s sim/open-loop-ac -p 'test_summarize_klt.py' -v
"""

from __future__ import annotations

import csv
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent

_SPEC = importlib.util.spec_from_file_location("summarize_klt", HERE / "summarize_klt.py")
assert _SPEC is not None and _SPEC.loader is not None
summarize_klt = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(summarize_klt)

AC_SIM = HERE / "klt" / "records" / "20261016-161057-8caa272.ac.sim.json"
OP_SIM = HERE / "klt" / "records" / "20261016-161057-8caa272.op.sim.json"
SUPERSEDED_CSV = HERE / "records" / "20260910-221601-22feaba.csv"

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


class SummarizeKltTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def make_corners(self, engine_version: str = "47", mutate=None, backend: str | None = None, name: str = "corners") -> Path:
        """Stage the committed fixture pair as run_klt_record.sh would.

        mutate(env, kind) edits one envelope before it is written; backend
        overrides OPENLOOP_KLT_BACKEND for stage() (the staged requests' backend).
        """
        cdir = self.tmp / name / "corners"
        cdir.mkdir(parents=True, exist_ok=True)
        dut = self.tmp / "netlist-snapshots" / "rid1" / "opamp_core.spice"
        dut.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(REPO / "design" / "netlist" / "opamp_core.spice", dut)
        env_override = {"OPENLOOP_KLT_BACKEND": backend} if backend else {}
        with mock.patch.dict(os.environ, env_override):
            summarize_klt.stage(str(dut), str(cdir))
        for kind, src in (("ac", AC_SIM), ("op", OP_SIM)):
            env = json.loads(src.read_text(encoding="utf-8"))
            env["environment"]["engine_version"] = engine_version
            env["environment"]["remote"]["worker_environment"]["simulator"]["version_banner"] = (
                f"******\n** ngspice-{engine_version} : Circuit level simulation program\n******\n"
            )
            if mutate:
                mutate(env, kind)
            (cdir / f"{kind}.envelope.json").write_text(json.dumps(env), encoding="utf-8")
        return cdir

    def run_summarize(self, cdir: Path) -> tuple[int, str, Path, Path]:
        out_csv, out_md = cdir.parent / "out.csv", cdir.parent / "out.md"
        res = subprocess.run(
            [sys.executable, "-I", str(HERE / "summarize_klt.py"), "20261125-000000-abcdef0",
             str(cdir), str(out_csv), str(out_md)],
            capture_output=True, text=True,
        )
        return res.returncode, res.stderr, out_csv, out_md

    def assert_refused_nothing_written(self, cdir: Path, needle: str) -> None:
        rc, stderr, out_csv, out_md = self.run_summarize(cdir)
        self.assertEqual(rc, 1, stderr)
        self.assertIn("summarize_klt: ", stderr)
        self.assertIn(needle, stderr)
        self.assertFalse(out_csv.exists())
        self.assertFalse(out_md.exists())
        self.assertFalse((cdir / "measurement.json").exists())

    def test_stage_preserves_schematic_internal_nodes_and_typical_passives(self):
        cdir = self.tmp / "staged"
        dut = self.tmp / "netlist-snapshots" / "rid1" / "opamp_core.spice"
        dut.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(REPO / "design" / "netlist" / "opamp_core.spice", dut)
        summarize_klt.stage(str(dut), str(cdir))

        op_req = json.loads((cdir / "openloop_op.request.json").read_text(encoding="utf-8"))
        names = [m["name"] for m in op_req["measurements"]]
        for expected in (
            "ivdd_total_a",
            "vout_dc_v",
            "vd1_dc_v",
            "vd2_dc_v",
            "vtail_dc_v",
            "vibias_dc_v",
            "op_vcm_frac",
            "op_vout_offset_frac",
            "op_vout_rail_frac",
            "op_vd1_rail_frac",
            "op_vd2_rail_frac",
            "op_vtail_rail_frac",
        ):
            self.assertIn(expected, names)
        body = (cdir / "tb_openloop_ac.body.spice").read_text(encoding="utf-8")
        self.assertIn('.include "../netlist-snapshots/rid1/opamp_core.spice"', body)

    def test_stage_refuses_extracted_subckt_dut(self):
        sub = self.tmp / "extracted.spice"
        sub.write_text(".SUBCKT opamp_core VDD VSS INN INP OUT IBIAS\n.ENDS\n", encoding="utf-8")
        with self.assertRaises(SystemExit) as cm:
            summarize_klt.stage(str(sub), str(self.tmp / "sub-out"))
        self.assertIn(".SUBCKT", str(cm.exception))

    def test_summarize_without_superseded_csv_writes_schematic_op_columns_and_version(self):
        cdir = self.make_corners(engine_version="47")
        out_csv = self.tmp / "out.csv"
        out_md = self.tmp / "out.md"
        res = subprocess.run(
            [sys.executable, "-I", str(HERE / "summarize_klt.py"), "20261125-000000-abcdef0",
             str(cdir), str(out_csv), str(out_md)],
            capture_output=True, text=True,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        with out_csv.open(newline="", encoding="utf-8") as fh:
            rows = list(csv.DictReader(fh))
        self.assertEqual(len(rows), 45)
        for col in ("av0_db", "gbw_hz", "pm_deg", "iq_a", "vout_dc_v", "vd1_dc_v", "vd2_dc_v", "vtail_dc_v", "vibias_dc_v", "op_pass"):
            self.assertIn(col, rows[0])
        self.assertTrue(all(r["op_pass"] == "1" for r in rows))
        md = out_md.read_text(encoding="utf-8")
        self.assertIn("ngspice-47", md)
        self.assertIn("CL = 2e-12 F", md)
        self.assertNotIn("Supersedes", md)
        self.assertTrue((cdir / "measurement.json").is_file())

    def test_summarize_with_superseded_csv_keeps_shift_table(self):
        cdir = self.make_corners(engine_version="47")
        out_csv = self.tmp / "out.csv"
        out_md = self.tmp / "out.md"
        res = subprocess.run(
            [sys.executable, "-I", str(HERE / "summarize_klt.py"), "20261125-000000-abcdef0",
             str(cdir), str(SUPERSEDED_CSV), str(out_csv), str(out_md)],
            capture_output=True, text=True,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        md = out_md.read_text(encoding="utf-8")
        self.assertIn("Shift against the superseded", md)

    def test_summarize_refuses_coverage_nothing_checked(self):
        cdir = self.make_corners(mutate=lambda env, kind: env["coverage"].update(nothing_checked=True) if kind == "ac" else None)
        self.assert_refused_nothing_written(cdir, "coverage.nothing_checked is True")

    def test_summarize_refuses_measurement_reported_twice(self):
        def twice(env, kind):
            if kind == "op":
                first = env["corners"][0]["measurements"][0]
                env["corners"][0]["measurements"].append(dict(first))
        cdir = self.make_corners(mutate=twice)
        self.assert_refused_nothing_written(cdir, "measurement ivdd_total_a reported twice")

    def test_summarize_admits_info_diagnostics_and_refuses_blocking_ones(self):
        """klt 0.10's `info` narration is admitted by both gate paths and leaves the record unchanged;
        a `warning`, an `error` and a severity-less record each refuse the envelope (#709)."""
        clean = self.make_corners(name="clean")
        rc, _stderr, clean_csv, _md = self.run_summarize(clean)
        self.assertEqual(rc, 0)
        narrated = self.make_corners(mutate=lambda env, kind: diagnose(env, INFO), name="info")
        rc, stderr, out_csv, _md = self.run_summarize(narrated)
        self.assertEqual(rc, 0, stderr)
        self.assertEqual(out_csv.read_bytes(), clean_csv.read_bytes())
        corner_id = json.loads(AC_SIM.read_text(encoding="utf-8"))["corners"][0]["corner_id"]
        for record in (WARNING, ERROR, NO_SEVERITY):
            with self.subTest(code=record["code"]):
                cdir = self.make_corners(mutate=lambda env, kind, record=record: diagnose(env, INFO, record),
                                        name=f"blocking-{record['code']}")
                self.assert_refused_nothing_written(cdir, f"corners carry blocking diagnostics (1 corner(s), e.g. {corner_id})")

    def test_summarize_local_backend_still_reconciles_the_engine_build_banner(self):
        banner = "******\n** ngspice-{} : Circuit level simulation program\n******\n"

        def local(major: str):
            def mutate(env, kind):
                environment = env["environment"]
                environment.pop("remote")
                environment["engine_host"] = "local"
                environment["engine_build"] = {"version_banner": banner.format(major), "probe": "ok"}
            return mutate

        cdir = self.make_corners(mutate=local("47"), backend="local", name="local-ok")
        rc, stderr, _out_csv, out_md = self.run_summarize(cdir)
        self.assertEqual(rc, 0, stderr)
        self.assertIn("Backend: local probe.", out_md.read_text(encoding="utf-8"))
        cdir = self.make_corners(mutate=local("46"), backend="local", name="local-bad")
        self.assert_refused_nothing_written(cdir, "engine_build banner reports ['46'], expected ngspice-47")

    def test_summarize_fleet_envelope_names_every_executing_job(self):
        def fleet(env, kind):
            remote = env["environment"]["remote"]
            second = dict(remote, job_id=remote["job_id"] + "-b")
            env["environment"]["remote"] = {
                "runner_compatibility": remote["runner_compatibility"],
                "job_ids": [remote["job_id"], second["job_id"]],
                "fleet": [remote, second],
            }
        cdir = self.make_corners(mutate=fleet)
        rc, stderr, _out_csv, out_md = self.run_summarize(cdir)
        self.assertEqual(rc, 0, stderr)
        job_line = next(line for line in out_md.read_text(encoding="utf-8").splitlines() if line.startswith("Batch jobs"))
        self.assertEqual(job_line.count("`"), 8, job_line)
        self.assertIn("-b` (done)", job_line)

    def run_record_runner(self, template_backend="batch", fail_kind=None, limit_fail_kind=None, **env_extra):
        """Run run_klt_record.sh once in a throwaway repo; return (process, klt sim argv lists, bench dir).

        The klt request templates are staged with "backend": template_backend. The
        stub `klt` answers each submission with the committed envelope, refuses
        --wait-for-capacity on a non-batch request (as the real client does), fails
        the <fail_kind> submission with exit 1 and exits 3 (ran, a limit failed)
        for <limit_fail_kind>.
        """
        fake_repo = Path(tempfile.mkdtemp(prefix="repo-", dir=self.tmp))
        (fake_repo / "design" / "netlist").mkdir(parents=True)
        shutil.copyfile(REPO / "design" / "netlist" / "opamp_core.spice",
                        fake_repo / "design" / "netlist" / "opamp_core.spice")
        (fake_repo / "sim" / "tools").mkdir(parents=True)
        for name in ("env.sh", "record-paths.sh"):
            shutil.copyfile(REPO / "sim" / name, fake_repo / "sim" / name)
        for name in ("op_sanity.py", "klt_envelope.py", "klt_run_common.sh", "klt_backend.sh"):
            shutil.copyfile(REPO / "sim" / "tools" / name, fake_repo / "sim" / "tools" / name)
        bench = fake_repo / "sim" / "open-loop-ac"
        (bench / "klt").mkdir(parents=True)
        for name in ("run_klt_record.sh", "summarize_klt.py"):
            shutil.copy2(HERE / name, bench / name)
        shutil.copyfile(HERE / "klt" / "tb_openloop_ac.body.spice", bench / "klt" / "tb_openloop_ac.body.spice")
        for name in ("openloop_ac.request.json", "openloop_op.request.json"):
            req = json.loads((HERE / "klt" / name).read_text(encoding="utf-8"))
            req["backend"] = template_backend
            (bench / "klt" / name).write_text(json.dumps(req), encoding="utf-8")

        # Notice: bench/records/20260910-221601-22feaba.csv is intentionally NOT copied!
        pdk_root = fake_repo.parent / f"{fake_repo.name}-pdk"
        (pdk_root / "ihp-sg13g2" / "libs.tech" / "ngspice" / "osdi").mkdir(parents=True)
        (pdk_root / "ihp-sg13g2" / "libs.tech" / "ngspice" / "osdi" / "psp103.osdi").write_bytes(b"ok")

        stub_bin = fake_repo.parent / f"{fake_repo.name}-bin"
        stub_bin.mkdir()
        args_log = fake_repo.parent / f"{fake_repo.name}-klt_args.jsonl"
        stub = stub_bin / "klt"
        stub.write_text(
            f"""#!/usr/bin/env python3
import json, sys
from pathlib import Path
with open({str(args_log)!r}, "a", encoding="utf-8") as fh:
    fh.write(json.dumps(sys.argv[1:]) + "\\n")
if sys.argv[1:2] == ["--version"]:
    print("klt 0.8.0")
    sys.exit(0)
argv = sys.argv[2:]
req_path = Path(argv[0])
kind = "ac" if "openloop_ac" in req_path.name else "op"
backend = json.loads(req_path.read_text(encoding="utf-8")).get("backend") or "local"
if "--backend" in argv:
    backend = argv[argv.index("--backend") + 1]
if "--wait-for-capacity" in argv and backend != "batch":
    sys.stderr.write("klt sim: --wait-for-capacity is batch-only; this request runs " + backend + "\\n")
    sys.exit(2)
if kind == {fail_kind!r}:
    sys.stderr.write("klt sim: stub refusal for " + kind + "\\n")
    sys.exit(1)
src = Path({str(AC_SIM)!r} if kind == "ac" else {str(OP_SIM)!r})
env = json.loads(src.read_text(encoding="utf-8"))
env["environment"]["engine_version"] = "47"
env["environment"]["remote"]["worker_environment"]["simulator"]["version_banner"] = "ngspice-47"
sys.stdout.write(json.dumps(env))
if kind == {limit_fail_kind!r}:
    sys.exit(3)
""",
            encoding="utf-8",
        )
        stub.chmod(0o755)

        scrubbed = ("KLT_SIM_BACKEND", "KLT_CAPACITY_WAIT_S", "OPENLOOP_KLT_BACKEND")
        env = {k: v for k, v in os.environ.items() if k not in scrubbed}
        env.update(PDK_ROOT=str(pdk_root), PDK="ihp-sg13g2", KLT=str(stub), **env_extra)
        res = subprocess.run(
            ["bash", str(bench / "run_klt_record.sh")],
            cwd=str(fake_repo), env=env, capture_output=True, text=True,
        )
        calls = [json.loads(line) for line in args_log.read_text(encoding="utf-8").splitlines() if line.strip()]
        return res, [c for c in calls if c and c[0] == "sim"], bench

    @staticmethod
    def submitted_kinds(sim_calls):
        return ["ac" if "openloop_ac" in c[1] else "op" for c in sim_calls]

    def assert_one_record(self, bench):
        csvs = list((bench / "records").glob("*.csv"))
        self.assertEqual(len(csvs), 1)
        self.assertTrue(csvs[0].with_suffix(".md").is_file())

    def test_run_klt_record_passes_capacity_wait_and_needs_no_floating_inn_csv(self):
        res, sim_calls, bench = self.run_record_runner()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.submitted_kinds(sim_calls), ["ac", "op"])
        for kind, c in zip(("ac", "op"), sim_calls):
            self.assertTrue(c[1].endswith(f"openloop_{kind}.request.json"), c)
            self.assertEqual(c.count("--wait-for-capacity"), 1, c)
            self.assertEqual(c[c.index("--wait-for-capacity") + 1], "600")
            self.assertEqual(c.count("--format"), 1, c)
            self.assertEqual(c[c.index("--format") + 1], "json")
            o_target = Path(c[c.index("-o") + 1])
            self.assertEqual(o_target.name, kind)
            self.assertFalse(o_target.is_relative_to(bench.parents[1]), c)
        self.assert_one_record(bench)

    def test_run_klt_record_staged_local_backend_omits_the_capacity_wait(self):
        res, sim_calls, bench = self.run_record_runner(template_backend="local")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.submitted_kinds(sim_calls), ["ac", "op"])
        for c in sim_calls:
            self.assertNotIn("--wait-for-capacity", c)
            self.assertNotIn("--backend", c)
        self.assert_one_record(bench)

    def test_run_klt_record_forwards_backend_override_and_capacity_wait(self):
        for override in ("local", "local-parallel"):
            with self.subTest(OPENLOOP_KLT_BACKEND=override):
                res, sim_calls, bench = self.run_record_runner(OPENLOOP_KLT_BACKEND=override)
                self.assertEqual(res.returncode, 0, res.stderr)
                self.assertEqual(self.submitted_kinds(sim_calls), ["ac", "op"])
                for c in sim_calls:
                    self.assertEqual(c.count("--backend"), 1, c)
                    self.assertEqual(c[c.index("--backend") + 1], override)
                    self.assertNotIn("--wait-for-capacity", c)
                self.assert_one_record(bench)
        with self.subTest(template_backend="local", OPENLOOP_KLT_BACKEND="batch"):
            res, sim_calls, bench = self.run_record_runner(
                template_backend="local", OPENLOOP_KLT_BACKEND="batch")
            self.assertEqual(res.returncode, 0, res.stderr)
            for c in sim_calls:
                self.assertEqual(c[c.index("--backend") + 1], "batch")
                self.assertEqual(c.count("--wait-for-capacity"), 1, c)
                self.assertEqual(c[c.index("--wait-for-capacity") + 1], "600")
            self.assert_one_record(bench)
        with self.subTest(KLT_CAPACITY_WAIT_S="0"):
            res, sim_calls, bench = self.run_record_runner(KLT_CAPACITY_WAIT_S="0")
            self.assertEqual(res.returncode, 0, res.stderr)
            for c in sim_calls:
                self.assertEqual(c.count("--wait-for-capacity"), 1, c)
                self.assertEqual(c[c.index("--wait-for-capacity") + 1], "0")
            self.assert_one_record(bench)

    def test_run_klt_record_accepts_a_limit_failure_as_gradable(self):
        for kind in ("ac", "op"):
            with self.subTest(limit_fail_kind=kind):
                res, sim_calls, bench = self.run_record_runner(limit_fail_kind=kind)
                self.assertEqual(res.returncode, 0, res.stderr)
                self.assertEqual(self.submitted_kinds(sim_calls), ["ac", "op"])
                self.assert_one_record(bench)

    def test_run_klt_record_aborts_on_first_ungradable_submission(self):
        for fail_kind, submitted in (("ac", ["ac"]), ("op", ["ac", "op"])):
            with self.subTest(fail_kind=fail_kind):
                res, sim_calls, bench = self.run_record_runner(fail_kind=fail_kind)
                self.assertEqual(res.returncode, 1, res.stderr)
                self.assertEqual(self.submitted_kinds(sim_calls), submitted)
                self.assertEqual(list((bench / "records").glob("*.csv")), [])
                self.assertEqual(list((bench / "records").glob("*.md")), [])
                corners, = (bench / "corners").iterdir()
                self.assertIn(f"klt sim ({fail_kind})", res.stderr)
                self.assertIn("record aborted", res.stderr)
                self.assertIn("stub refusal", res.stderr)
                self.assertIn("stub refusal", (corners / f"{fail_kind}.stderr").read_text(encoding="utf-8"))
                self.assertTrue((corners / f"{fail_kind}.envelope.json").exists())
                self.assertEqual((corners / "op.stderr").exists(), fail_kind == "op")


if __name__ == "__main__":
    unittest.main()
