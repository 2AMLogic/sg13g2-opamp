#!/usr/bin/env python3
"""Offline controls for evidence.py, the batch input-noise record writer (issue #502).

    python3 -m unittest discover -s sim/input-noise/klt -p 'test_evidence.py'

The fixture is SYNTHETIC: a fake `klt sim` run built from the committed harness
record (sim/input-noise/records/20260918-203850-90844d2.csv and the spectra under
sim/input-noise/corners/) -- one klt-format ngspice log and one `waveform_spectrum`
artifact per corner, and an envelope naming them. Because the harness cells were
derived from these same spectra, the baseline cannot test "the writer computes what
noise_post computes"; what carries weight is everything around that: the staged bytes
round-trip through the audit's parsers at full precision, the selection entry's pins
match the staged files, the record reproduces the harness cells, and each perturbation
(a missing artifact, an edited log or spectrum, a missing / duplicate / undecided
corner, a DUT or bench body that is not the one the envelope simulated, a spectrum off
the documented band) is refused naming the point and file. These are writer tests,
NOT evidence about any circuit; no live batch artifact is exercised.
"""

from __future__ import annotations

import csv
import io
import json
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
import evidence as V  # noqa: E402
import noise_post  # noqa: E402

E = V.E
REPO = HERE.parents[2]
HARNESS_ID = "20260918-203850-90844d2"
HARNESS_CSV = REPO / "sim/input-noise/records" / f"{HARNESS_ID}.csv"
HARNESS_CORNERS = REPO / "sim/input-noise/corners" / HARNESS_ID
RID = "20261223-000000-abc1234"
POINT = "mos_tt_27C_1.20V"
INFO = {"severity": "info", "code": "dc_homotopy_recovery", "message": "DC operating point recovered via dynamic gmin stepping"}
WARNING = {"severity": "warning", "code": "inconclusive", "message": "graded inconclusive"}


def harness_spectrum(pid: str) -> list[tuple[float, float, float]]:
    rows = []
    for line in (HARNESS_CORNERS / f"{pid}_noise.csv").read_text(encoding="utf-8").splitlines():
        f, i, _, o = line.split()
        rows.append((float(f), float(i), float(o)))
    return rows


def klt_log(entries) -> str:
    lines = ["", "Note: No compatibility mode selected!", "",
             "Circuit: * klt sim -- generated corner deck, do not edit", "",
             "No. of Data Rows : 81", "", "No. of Data Rows : 1"]
    for name, token in entries:
        lines += [f"klt_expr_begin {name}", f"{name} = {token}", "klt_expr_end"]
    return "\n".join([*lines, "ngspice-47 done"]) + "\n"


def spectrum_json(points) -> str:
    return json.dumps({
        "plotname": V.SPECTRUM_PLOT,
        "variables": [{"index": i, "name": n, "type": t} for i, (n, t) in enumerate(zip(
            V.SPECTRUM_VARIABLES, ("frequency", "voltage-density", "voltage-density")))],
        "points": [list(p) for p in points],
    })


def sha(path: Path) -> str:
    return "sha256:" + E.sha256_file(path)


class Run:
    """A synthetic batch run over the 45-point grid, staged on demand."""

    def __init__(self, root: Path):
        self.root = root
        self.repo = root / "repo"
        self.run = root / "run"
        self.out = root / "out"
        self.klt = self.repo / "sim/input-noise/klt"
        (self.klt).mkdir(parents=True)
        (self.repo / "design/netlist").mkdir(parents=True)
        shutil.copyfile(REPO / "design/netlist/opamp_core.spice", self.dut)
        for name in ("noise.request.json", "tb_noise.body.spice"):
            shutil.copyfile(HERE / name, self.klt / name)
        with HARNESS_CSV.open(newline="", encoding="utf-8") as fh:
            self.rows = {row["point_id"]: row for row in csv.DictReader(fh)}
        self.corners = [self.corner(key) for key in E.expected_keys()]
        self.corner_status = {}

    @property
    def dut(self) -> Path:
        return self.repo / "design/netlist/opamp_core.spice"

    @property
    def body(self) -> Path:
        return self.klt / "tb_noise.body.spice"

    def corner(self, key) -> dict:
        pid = E.key_str(key)
        points = harness_spectrum(pid)
        row = self.rows[pid]
        entries = [("inoise_int_vrms", "%.12e" % float(row["vni_int_vrms"]))]
        entries += [(name, "%.12e" % points[idx][1]) for name, idx in noise_post.KLT_SPOTS.items()]
        directory = self.run / "artifacts" / pid.replace(".", "p")
        directory.mkdir(parents=True)
        log, spectrum = directory / "ngspice.log", directory / "waveform_spectrum.raw.json"
        log.write_text(klt_log(entries), encoding="utf-8")
        spectrum.write_text(spectrum_json(points), encoding="utf-8")
        vdd, vinp = key[2], key[2] / 2
        return {
            "corner_id": f"{key[0]}/vdd={vdd:.3f}_vinp={vinp:.3f}V/{key[1]}C",
            "process": key[0], "temperature_c": key[1], "supply_v": {"vdd": vdd, "vinp": vinp},
            "status": "pass", "diagnostics": [], "monte_carlo": None,
            "measurements": [
                {"name": "inoise_int_vrms", "value": float(entries[0][1]), "unit": "V", "status": "pass"},
                *[{"name": n, "value": points[i][1], "unit": "V/rtHz", "status": "pass"} for n, i in noise_post.KLT_SPOTS.items()],
            ],
            "artifacts": {"log": str(log), "raw": None, "waveform": None, "deck": None, "waveform_spectrum": str(spectrum)},
        }

    def at(self, pid: str) -> dict:
        return next(c for c in self.corners if f"{c['process']}_{c['temperature_c']}C_{c['supply_v']['vdd']:.2f}V" == pid)

    def envelope(self) -> dict:
        return {
            "status": "pass", "corner_count": len(self.corners), "passed": len(self.corners),
            "failed": 0, "errored": 0, "inconclusive": 0,
            "netlist": {"path": "sim/input-noise/klt/tb_noise.body.spice"},
            "corners": self.corners,
            "environment": {
                "engine": "ngspice", "engine_version": "47",
                "netlist_sha256": sha(self.body)[7:],
                "netlist_closure": [
                    {"path": "sim/input-noise/klt/tb_noise.body.spice", "sha256": sha(self.body)[7:]},
                    {"path": "design/netlist/opamp_core.spice", "sha256": sha(self.dut)[7:]},
                ],
                "remote": {"job_id": "klt-sim-0f0f0f0f0f0f", "runner_klt_version": "0.10.0"},
            },
        }

    def freeze(self) -> dict:
        """The envelope as the run left it, before a test edits the tree."""
        frozen = json.loads(json.dumps(self.envelope()))
        self.envelope = lambda: frozen
        return frozen

    def stage(self) -> int:
        envelope = self.run / "noise.sim.json"
        envelope.write_text(json.dumps(self.envelope()), encoding="utf-8")
        shutil.rmtree(self.out, ignore_errors=True)
        return V.main([
            "write-record", "--rid", RID, "--repo-root", str(self.repo), "--envelope", str(envelope),
            "--request", str(self.klt / "noise.request.json"), "--body", str(self.body),
            "--harness-id", HARNESS_ID, "--out-dir", str(self.out),
        ])


class Writer(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.run = Run(Path(self._tmp.name))
        self.stderr, self.stdout = io.StringIO(), io.StringIO()

    def stage(self) -> int:
        out, err = sys.stdout, sys.stderr
        sys.stdout, sys.stderr = self.stdout, self.stderr
        try:
            return self.run.stage()
        finally:
            sys.stdout, sys.stderr = out, err

    def refused(self, *needles: str) -> str:
        shutil.rmtree(self.run.out, ignore_errors=True)
        self.assertEqual(self.stage(), 1)
        message = self.stderr.getvalue()
        self.assertTrue(message.startswith("evidence.py: "), message)
        for needle in needles:
            self.assertIn(needle, message)
        return message

    def record_rows(self) -> dict:
        with (self.run.out / f"{RID}.csv").open(newline="", encoding="utf-8") as fh:
            return {row["point_id"]: row for row in csv.DictReader(fh)}

    # --- a clean run ----------------------------------------------------------

    def test_clean_run_stages_the_evidence_the_record_and_its_entry(self):
        shutil.rmtree(self.run.out, ignore_errors=True)
        self.assertEqual(self.stage(), 0, self.stderr.getvalue())
        evidence = self.run.out / "evidence"
        self.assertEqual(len(list(evidence.glob("*.log"))), 45)
        self.assertEqual(len(list(evidence.glob("*_noise.csv"))), 45)
        self.assertEqual((self.run.out / "opamp_core.spice").read_bytes(), self.run.dut.read_bytes())
        doc = json.loads((self.run.out / f"{RID}.record.json").read_text(encoding="utf-8"))
        self.assertEqual(doc["schema"], V.RECORD_SCHEMA)
        self.assertEqual(doc["provenance"]["simulator"], "ngspice-47")
        self.assertEqual(doc["provenance"]["job_id"], "klt-sim-0f0f0f0f0f0f")
        entry = doc["record"]
        self.assertEqual(entry["netlist_snapshot"], f"sim/input-noise/netlist-snapshots/{RID}/opamp_core.spice")
        self.assertEqual((entry["valid_when"], entry["definition_checks"]), ([], ["noise_raw_audit"]))
        noise = entry["noise_raw"]
        self.assertEqual(noise["band"], {"lo_hz": "100", "hi_hz": "1e+06", "points": 81, "points_per_decade": 20})
        self.assertEqual(sorted(noise["batch"]["files"]), ["bench_body", "envelope", "request"])
        self.assertEqual(noise["batch"]["files"]["envelope"]["path"], f"sim/input-noise/klt/records/{RID}.sim.json")
        for name, path in (("csv", self.run.out / f"{RID}.csv"), ("md", self.run.out / f"{RID}.md")):
            self.assertEqual(entry[f"{name}_sha256"], sha(path))
        for pid, pins in noise["files"].items():
            self.assertEqual(sorted(pins), ["log", "spectrum"])
            for kind, suffix in (("log", ".log"), ("spectrum", "_noise.csv")):
                staged = evidence / f"{pid}{suffix}"
                self.assertEqual(pins[kind]["path"], f"sim/input-noise/klt/records/{RID}/{pid}{suffix}")
                self.assertEqual(pins[kind]["sha256"], sha(staged))
        self.assertEqual((evidence / f"{POINT}.log").read_bytes(),
                         Path(self.run.at(POINT)["artifacts"]["log"]).read_bytes())

    def test_record_reproduces_the_harness_cells_and_keeps_the_log_token(self):
        self.assertEqual(self.stage(), 0, self.stderr.getvalue())
        rows = self.record_rows()
        self.assertEqual(list(rows), [E.key_str(k) for k in E.expected_keys()])
        for pid, row in rows.items():
            harness = self.run.rows[pid]
            self.assertEqual(row["vni_int_vrms"], "%.12e" % float(harness["vni_int_vrms"]), pid)
            for field in noise_post.SPECTRUM_FIELDS:
                self.assertEqual(row[field], harness[field], pid)
            self.assertEqual((row["corner"], row["temp_c"], row["vdd_v"]),
                             (harness["corner"], harness["temp_c"], harness["vdd_v"]), pid)
        md = (self.run.out / f"{RID}.md").read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"ngspice-\d+", md), "the summary must leave the simulator version to the envelope")
        self.assertIn("`CL = 2e-12 F`", md)
        self.assertIn("declares no `valid_when`", md)

    def test_staged_spectrum_round_trips_the_artifact_at_full_precision(self):
        self.assertEqual(self.stage(), 0, self.stderr.getvalue())
        for key in E.expected_keys():
            pid = E.key_str(key)
            freqs, dens = noise_post.parse_spectrum((self.run.out / "evidence" / f"{pid}_noise.csv").read_text(encoding="utf-8"))
            source = harness_spectrum(pid)
            self.assertEqual(freqs, [f for f, _, _ in source])
            self.assertEqual(dens, [i for _, i, _ in source])
            token, value = noise_post.parse_klt_log_total((self.run.out / "evidence" / f"{pid}.log").read_text(encoding="utf-8"))
            self.assertEqual(token, self.record_rows()[pid]["vni_int_vrms"])

    def test_info_diagnostics_are_narration_and_do_not_refuse_the_run(self):
        self.run.at(POINT)["diagnostics"] = [INFO]
        self.assertEqual(self.stage(), 0, self.stderr.getvalue())

    # --- refused, naming the point and file -----------------------------------

    def test_blocking_diagnostics_refuse_the_corner(self):
        for diagnostic in (WARNING, {"code": "no_severity_field"}):
            with self.subTest(diagnostic=diagnostic):
                self.run.at(POINT)["diagnostics"] = [diagnostic]
                self.refused(f"point {POINT} is not a decided corner", diagnostic["code"])
        self.assertEqual(V.E.blocking_diagnostics({"diagnostics": [INFO, WARNING]}), [WARNING])
        self.assertEqual(V.E.blocking_diagnostics({"diagnostics": [INFO]}), [])
        self.assertEqual(V.E.blocking_diagnostics({}), [])

    def test_undecided_corner_is_refused(self):
        self.run.at(POINT)["status"] = "inconclusive"
        self.refused(f"point {POINT} is not a decided corner", "status 'inconclusive'")

    def test_missing_and_duplicate_corners_are_refused(self):
        self.run.corners.remove(self.run.at(POINT))
        self.refused(f"{POINT}: missing from envelope")
        self.run.corners.append(self.run.corners[0])
        self.refused("duplicate corner mos_tt_-40C_1.08V")

    def test_errored_run_is_refused(self):
        frozen = self.run.freeze()
        frozen["errored"] = 1
        self.refused("errored = 1")

    def test_corner_without_a_spectrum_artifact_is_refused(self):
        self.run.at(POINT)["artifacts"]["waveform_spectrum"] = None
        self.refused(f"point {POINT}: the run brought home no noise spectrum artifact (None)", "omits waveform_spectrum silently")
        del self.run.at(POINT)["artifacts"]["waveform_spectrum"]
        self.refused(f"point {POINT}: the run brought home no noise spectrum artifact")

    def test_corner_with_a_dangling_log_path_is_refused(self):
        self.run.at(POINT)["artifacts"]["log"] = "/nonexistent/ngspice.log"
        self.refused(f"point {POINT}: the run brought home no ngspice log artifact ('/nonexistent/ngspice.log')")

    def test_edited_log_total_is_not_the_envelope_corner(self):
        path = Path(self.run.at(POINT)["artifacts"]["log"])
        pid_row = self.run.rows[POINT]
        path.write_text(path.read_text(encoding="utf-8").replace(
            "inoise_int_vrms = %.12e" % float(pid_row["vni_int_vrms"]), "inoise_int_vrms = 9.999999999999e-05"))
        self.refused(f"point {POINT}: the retained log/spectrum is not the one", "inoise_int_vrms: the log token 9.999999999999e-05")

    def test_edited_spot_density_is_not_the_envelope_corner(self):
        path = Path(self.run.at(POINT)["artifacts"]["waveform_spectrum"])
        points = harness_spectrum(POINT)
        points[20] = (points[20][0], points[20][1] * 1.01, points[20][2])
        path.write_text(spectrum_json(points))
        self.refused(f"point {POINT}", "inoise_1khz_v_rthz: the spectrum's point 20 is")

    def test_interior_point_moved_off_the_band_is_refused_by_the_grid_check(self):
        path = Path(self.run.at(POINT)["artifacts"]["waveform_spectrum"])
        points = [(f * 1.5, i, o) for f, i, o in harness_spectrum(POINT)]
        path.write_text(spectrum_json(points))
        self.refused(f"point {POINT}", "grid point 0 is")

    def test_spectrum_artifact_with_a_frequency_removed_is_refused(self):
        path = Path(self.run.at(POINT)["artifacts"]["waveform_spectrum"])
        path.write_text(spectrum_json(harness_spectrum(POINT)[:-1]))
        self.refused(f"{path}", "expected 81 swept points, got 80")

    def test_spectrum_artifact_that_is_not_the_spectrum_plot_is_refused(self):
        path = Path(self.run.at(POINT)["artifacts"]["waveform_spectrum"])
        path.write_text(json.dumps({"plotname": "Integrated Noise", "variables": [], "points": [[1e-4, 1e-4]]}))
        self.refused(f"{path}: not the noise spectrum plot")

    def test_non_finite_spectrum_sample_is_refused(self):
        path = Path(self.run.at(POINT)["artifacts"]["waveform_spectrum"])
        points = harness_spectrum(POINT)
        points[10] = (points[10][0], None, points[10][2])
        path.write_text(spectrum_json(points))
        self.refused(f"{path}: point 10 is not three finite numbers")

    def test_dut_changed_after_the_run_stages_nothing(self):
        self.run.freeze()
        self.run.dut.write_text(self.run.dut.read_text(encoding="utf-8") + "\nRchanged out 0 1\n", encoding="utf-8")
        self.refused(
            "the committed DUT design/netlist/opamp_core.spice hashes to",
            "but the run simulated sha256:", "the netlist changed during the run",
        )
        self.assertFalse((self.run.out / "opamp_core.spice").exists())
        self.assertFalse((self.run.out / f"{RID}.record.json").exists())

    def test_bench_body_changed_after_the_run_is_refused(self):
        self.run.freeze()
        self.run.body.write_text("* edited\n", encoding="utf-8")
        self.refused("the bench body", "is not the netlist the run simulated")

    def test_unidentified_engine_is_refused(self):
        self.run.freeze()["environment"]["engine_version"] = "dev"
        self.refused("engine 'ngspice' 'dev' is not an identified ngspice")

    def test_bad_record_id_and_used_out_dir_are_refused(self):
        args = ["write-record", "--rid", "not-a-record-id", "--repo-root", str(self.run.repo),
                "--envelope", str(self.run.run / "noise.sim.json"), "--request", str(self.run.klt / "noise.request.json"),
                "--body", str(self.run.body), "--harness-id", HARNESS_ID, "--out-dir", str(self.run.out)]
        self.run.run.mkdir(parents=True, exist_ok=True)
        (self.run.run / "noise.sim.json").write_text(json.dumps(self.run.envelope()), encoding="utf-8")
        self.assertEqual(self.call(args), 1)
        self.assertIn("bad record id", self.stderr.getvalue())
        args[args.index("--rid") + 1] = RID
        self.assertEqual(self.call(args), 0, self.stderr.getvalue())
        self.assertEqual(self.call(args), 1)
        self.assertIn("already exists", self.stderr.getvalue())

    def call(self, argv) -> int:
        out, err = sys.stdout, sys.stderr
        sys.stdout, sys.stderr = self.stdout, self.stderr
        try:
            return V.main(argv)
        finally:
            sys.stdout, sys.stderr = out, err


if __name__ == "__main__":
    unittest.main()
