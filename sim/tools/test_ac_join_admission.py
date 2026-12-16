"""Offline controls for the cross-record AC join admission check (#224) and
the shared end-of-run publication sequence its consumers finalize through
(#684): identity recheck, AC-join provenance publication, scratch cleanup,
then raw CSV promotion.

Fixtures only (a fake PDK install from test_env_drift_lifecycle, tiny source
records); no PDK, ngspice or klt is needed:

  python3 -m unittest discover -s sim/tools -p 'test_ac_join_admission.py' -v
"""

from __future__ import annotations

import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parent
SIM_DIR = TOOLS_DIR.parent
sys.path.insert(0, str(TOOLS_DIR))

import ac_join_admission as aj  # noqa: E402
import env_identity as ei  # noqa: E402
from test_env_drift_lifecycle import (  # noqa: E402
    MOS_INC,
    NGSPICE,
    PDK,
    PIN,
    STUB_NGSPICE,
    Tree,
    _write_exec,
    make_install,
)

CORNERS, TEMPS, VDDS = ["mos_tt", "mos_ss"], ["27"], ["1.08", "1.20"]
COLS = ["av0_db", "vout_dc_v"]
HEADER = "point_id,corner,temp_c,vdd_v,vcm_v,op_pass,vout_dc_v,av0_db"
SID = "20260101-000000-aaaaaaa"
DUT = "* dut v1\n"


def row(c, t, v, vcm=None, op="1", av0="43.0"):
    vcm = vcm if vcm is not None else float(v) / 2
    return f"{c}_{t}C_{v}V,{c},{t},{v},{vcm},{op},0.5,{av0}"


class Fixture:
    def __init__(self, root: Path):
        self.root = root
        self.pdk_a = root / "pdk_a"
        make_install(self.pdk_a)
        self.consumer_env = ei.capture(self.pdk_a, PDK, PIN, "consumer-1", NGSPICE)
        self.consumer_snap = root / "consumer_opamp_core.spice"
        self.consumer_snap.write_text(DUT)
        self.exp = root / "open-loop-ac"
        self.rows = [row(c, t, v) for c in CORNERS for t in TEMPS for v in VDDS]
        self.cl = "2e-12"
        self.sidecar = copy.deepcopy(ei.capture(self.pdk_a, PDK, PIN, SID, NGSPICE))
        self.dut = DUT
        self.drop_snapshot = None

    def write(self):
        rec = self.exp / "records"
        snap = self.exp / "netlist-snapshots" / SID
        rec.mkdir(parents=True, exist_ok=True)
        snap.mkdir(parents=True, exist_ok=True)
        (rec / f"{SID}.csv").write_text(HEADER + "\n" + "\n".join(self.rows) + "\n")
        (snap / "opamp_core.spice").write_text(self.dut)
        for c in CORNERS:
            for t in TEMPS:
                for v in VDDS:
                    (snap / f"{c}_{t}C_{v}V.spice").write_text(f"* x\nCload out vss {self.cl}\n.end\n")
        if self.sidecar is not None:
            (rec / f"{SID}.env.json").write_text(ei.canonical_json(self.sidecar))
        return rec / f"{SID}.csv"

    def admit(self, cl=2e-12):
        return aj.admit(self.write(), self.consumer_env, self.consumer_snap, "consumer-1", PIN, cl, 0.5,
                        CORNERS, TEMPS, VDDS, COLS)


class AdmissionTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.fx = Fixture(Path(self._tmp.name))

    def assertRejected(self, needle, **kw):
        errs, prov = self.fx.admit(**kw)
        self.assertIsNone(prov)
        self.assertTrue(any(needle in e for e in errs), f"{needle!r} not in {errs}")
        return errs

    def test_matching_source_admitted_with_bound_hashes(self):
        errs, prov = self.fx.admit()
        self.assertEqual(errs, [])
        self.assertEqual(prov["schema"], aj.SCHEMA)
        src = prov["source"]
        self.assertEqual(src["record_id"], SID)
        csv_path = self.fx.exp / "records" / f"{SID}.csv"
        self.assertEqual(src["csv_sha256"], aj.sha256_file(csv_path))
        self.assertEqual(src["env_sidecar_sha256"], aj.sha256_file(csv_path.with_suffix(".env.json")))
        self.assertEqual(src["dut_snapshot_sha256"], prov["consumer"]["dut_snapshot_sha256"])
        self.assertEqual(src["identity_sha256"], prov["consumer"]["identity_sha256"])
        self.assertEqual(prov["basis"]["points"], 4)

    def test_host_path_only_difference_is_compatible(self):
        # Same bytes under another PDK root: identity is install-relative.
        pdk_b = self.fx.root / "elsewhere"
        make_install(pdk_b)
        self.fx.sidecar = ei.capture(pdk_b, PDK, PIN, SID, NGSPICE)
        self.assertEqual(self.fx.admit()[0], [])

    def test_changed_dut_rejected_even_when_pvt_keys_match(self):
        self.fx.dut = "* dut v0 (older)\n"
        self.assertRejected("incompatible DUT")

    def test_changed_model_bytes_rejected(self):
        pdk_b = self.fx.root / "pdk_b"
        make_install(pdk_b)
        (pdk_b / MOS_INC).write_text("* mos tt MODIFIED\n")
        self.fx.sidecar = ei.capture(pdk_b, PDK, PIN, SID, NGSPICE)
        errs = self.assertRejected("incompatible model environment")
        self.assertTrue(any("sub/mos.inc" in e for e in errs))

    def test_changed_osdi_manifest_rejected(self):
        self.fx.sidecar["osdi"]["manifest_sha256"] = "0" * 64
        self.fx.sidecar["identity_sha256"] = ei.identity_of(self.fx.sidecar["models"]["files"], self.fx.sidecar["osdi"])
        self.assertRejected("OSDI build manifest differs")

    def test_different_simulator_rejected(self):
        self.fx.sidecar["observed"]["ngspice"] = "ngspice-44"
        self.assertRejected("simulator")

    def test_tampered_sidecar_rejected(self):
        self.fx.sidecar["identity_sha256"] = "f" * 64
        self.assertRejected("identity_sha256 does not match")

    def test_legacy_source_without_identity_refused_with_rerun_hint(self):
        self.fx.sidecar = None
        self.assertRejected("LEGACY")
        self.assertFalse((self.fx.exp / "records" / f"{SID}.env.json").exists())  # nothing retrofitted

    def test_missing_source_dut_snapshot(self):
        self.fx.write()
        (self.fx.exp / "netlist-snapshots" / SID / "opamp_core.spice").unlink()
        errs, prov = aj.admit(self.fx.exp / "records" / f"{SID}.csv", self.fx.consumer_env, self.fx.consumer_snap,
                              "c", PIN, 2e-12, 0.5, CORNERS, TEMPS, VDDS, COLS)
        self.assertIsNone(prov)
        self.assertTrue(any("snapshot" in e and "missing" in e for e in errs))

    def test_duplicate_grid_row(self):
        self.fx.rows.append(self.fx.rows[0])
        self.assertRejected("2 source rows")

    def test_missing_grid_row(self):
        del self.fx.rows[1]
        self.assertRejected("no source row")

    def test_extra_grid_row(self):
        self.fx.rows.append(row("mos_ff", "27", "1.20"))
        self.assertRejected("outside the requested grid")

    def test_non_finite_gain(self):
        for bad in ("nan", "inf", "", "x"):
            with self.subTest(bad=bad):
                self.fx.rows[0] = row("mos_tt", "27", "1.08", av0=bad)
                self.assertRejected("av0_db is not finite")

    def test_failed_source_op(self):
        self.fx.rows[0] = row("mos_tt", "27", "1.08", op="0")
        self.assertRejected("operating point failed")

    def test_incompatible_load(self):
        self.fx.cl = "5e-12"
        self.assertRejected("load differs")

    def test_incompatible_common_mode(self):
        self.fx.rows[0] = row("mos_tt", "27", "1.08", vcm=0.4)
        self.assertRejected("common-mode config differs")

    def test_missing_required_column(self):
        self.fx.write()
        p = self.fx.exp / "records" / f"{SID}.csv"
        p.write_text(p.read_text().replace(",vout_dc_v", ",other"))
        errs, prov = aj.admit(p, self.fx.consumer_env, self.fx.consumer_snap, "c", PIN, 2e-12, 0.5,
                              CORNERS, TEMPS, VDDS, COLS)
        self.assertIsNone(prov)
        self.assertTrue(any("required column" in e for e in errs))


class CliAndShellTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.fx = Fixture(Path(self._tmp.name))
        self.env_file = self.fx.root / "consumer.env.json"
        self.env_file.write_text(ei.canonical_json(self.fx.consumer_env))

    def args(self, csv: Path, out: Path):
        return [str(SIM_DIR / "tools" / "ac_join_admission.py"), "admit", "--source-csv", str(csv),
                "--consumer-env", str(self.env_file), "--consumer-snapshot", str(self.fx.consumer_snap),
                "--consumer-record-id", "c1", "--pin", str(SIM_DIR / "pdk.json"), "--cl-f", "2e-12",
                "--corners", *CORNERS, "--temps", *TEMPS, "--vdds", *VDDS, "--require-col", *COLS,
                "--snapshot-out", str(out.with_suffix(".csv")), "--out", str(out)]

    def test_cli_accepts_then_refuses_overwrite_and_explicit_path_is_validated_alike(self):
        csv = self.fx.write()
        out = self.fx.root / "prov.json"
        r = subprocess.run([sys.executable, *self.args(csv, out)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(out.read_text())["source"]["record_id"], SID)
        r = subprocess.run([sys.executable, *self.args(csv, out)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)
        # a rejected (legacy) source reports the rerun diagnostic and writes nothing
        (csv.parent / f"{SID}.env.json").unlink()
        out2 = self.fx.root / "prov2.json"
        r = subprocess.run([sys.executable, *self.args(csv, out2)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)
        self.assertIn("LEGACY", r.stderr)
        self.assertIn("run_pvt_sweep.sh", r.stderr)
        self.assertFalse(out2.exists())

    def test_shell_admit_exits_3_before_solving_and_cleans_up(self):
        csv = self.fx.write()
        (csv.parent / f"{SID}.env.json").unlink()
        snapdir = self.fx.root / "snapshots_out"
        corners_out = self.fx.root / "corners_out"
        snapdir.mkdir(); corners_out.mkdir()
        (snapdir / "opamp_core.spice").write_text(DUT)
        script = (f'set -euo pipefail; SIM_DIR="{SIM_DIR}"; CORNERS_OUT="{corners_out}"; '
                  f'source "{SIM_DIR}/ac-join.sh"; '
                  f'sg13g2_ac_join_admit "{csv}" "{self.env_file}" "{snapdir}/opamp_core.spice" c1 '
                  f'"{self.fx.root}/p.json" 2e-12 "{" ".join(CORNERS)}" "{" ".join(TEMPS)}" "{" ".join(VDDS)}" av0_db vout_dc_v; '
                  'echo SOLVER_REACHED')
        r = subprocess.run(["bash", "-c", script], capture_output=True, text=True)
        self.assertEqual(r.returncode, 3, r.stderr)
        self.assertNotIn("SOLVER_REACHED", r.stdout)
        self.assertIn("nothing was simulated", r.stderr)
        self.assertFalse(snapdir.exists())
        self.assertFalse(corners_out.exists())

    def test_shell_admit_passes_for_matching_source(self):
        csv = self.fx.write()
        script = (f'set -euo pipefail; SIM_DIR="{SIM_DIR}"; source "{SIM_DIR}/ac-join.sh"; '
                  f'sg13g2_ac_join_admit "{csv}" "{self.env_file}" "{self.fx.consumer_snap}" c1 '
                  f'"{self.fx.root}/p.json" 2e-12 "{" ".join(CORNERS)}" "{" ".join(TEMPS)}" "{" ".join(VDDS)}" av0_db vout_dc_v; '
                  'echo OK')
        r = subprocess.run(["bash", "-c", script], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.fx.root / "p.json").is_file())


class FrozenSourceTests(unittest.TestCase):
    """Issue #226: consumers read only the admitted snapshot."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.fx = Fixture(Path(self._tmp.name))
        self.env_file = self.fx.root / "consumer.env.json"
        self.env_file.write_text(ei.canonical_json(self.fx.consumer_env))
        self.csv = self.fx.write()
        self.prov = self.fx.root / "c1.ac-join.json"
        self.snap = self.fx.root / "c1.ac-source.csv"

    def sh(self, body, csv=None):
        csv = csv or self.csv
        script = (f'set -euo pipefail; SIM_DIR="{SIM_DIR}"; '
                  f'source "{SIM_DIR}/ac-join.sh"; '
                  f'sg13g2_ac_join_admit "{csv}" "{self.env_file}" "{self.fx.consumer_snap}" c1 "{self.prov}" '
                  f'2e-12 "{" ".join(CORNERS)}" "{" ".join(TEMPS)}" "{" ".join(VDDS)}" av0_db vout_dc_v; ' + body)
        return subprocess.run(["bash", "-c", script], capture_output=True, text=True)

    LOOKUP = 'sg13g2_ac_lookup av0_db mos_tt_27C_1.08V'

    def test_snapshot_is_admitted_bytes_and_provenance_binds_it(self):
        original = self.csv.read_bytes()
        r = self.sh(f'echo "$({self.LOOKUP})"')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines()[-1], "43.0")
        self.assertEqual(self.snap.read_bytes(), original)
        src = json.loads(self.prov.read_text())["source"]
        self.assertEqual(src["selection_path"], str(self.csv))
        self.assertEqual(src["csv_sha256"], aj.sha256_bytes(original))
        self.assertEqual(src["snapshot_sha256"], aj.sha256_bytes(self.snap.read_bytes()))
        self.assertEqual(self.snap.stat().st_mode & 0o777, 0o400)

    def test_edit_and_replace_after_admission_do_not_change_lookups(self):
        csv = self.csv
        body = (f'a="$({self.LOOKUP})"; '
                f'sed -i "s/,43.0$/,99.0/" "{csv}"; b="$({self.LOOKUP})"; '
                f'rm "{csv}"; printf "garbage" > "{csv}.new"; mv "{csv}.new" "{csv}"; c="$({self.LOOKUP})"; '
                f'rm "{csv}"; d="$({self.LOOKUP})"; echo "$a $b $c $d"')
        r = self.sh(body)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines()[-1], "43.0 43.0 43.0 43.0")
        self.assertEqual(json.loads(self.prov.read_text())["source"]["snapshot_sha256"],
                         aj.sha256_bytes(self.snap.read_bytes()))

    def test_replacement_during_admission_binds_one_byte_stream(self):
        # The original is swapped right after admission reads it (hash of the
        # first stream) -- simulated by having read_bytes return the valid
        # bytes while the path now holds different content.
        valid = self.csv.read_bytes()
        real = Path.read_bytes
        target = self.csv

        def swapping(self_path):
            data = real(self_path)
            if self_path == target:
                target.write_bytes(b"point_id\nreplaced\n")
            return data

        Path.read_bytes = swapping
        try:
            errs, prov = aj.admit(self.csv, self.fx.consumer_env, self.fx.consumer_snap, "c1", PIN, 2e-12, 0.5,
                                  CORNERS, TEMPS, VDDS, COLS, self.snap)
        finally:
            Path.read_bytes = real
        self.assertEqual(errs, [])
        self.assertEqual(prov["source"]["csv_sha256"], aj.sha256_bytes(valid))
        self.assertEqual(self.snap.read_bytes(), valid)
        self.assertNotEqual(self.csv.read_bytes(), valid)

    def test_missing_snapshot_fails_consumer_without_fallback(self):
        r = self.sh(f'chmod u+w "{self.snap}"; rm "{self.snap}"; v="$({self.LOOKUP})"; echo "READ:$v"')
        self.assertNotEqual(r.returncode, 0)
        self.assertNotIn("READ:", r.stdout)
        self.assertIn("missing", r.stderr)
        self.assertTrue(self.csv.is_file())  # original intact and unused

    def test_corrupted_snapshot_fails_consumer_without_fallback(self):
        r = self.sh(f'chmod u+w "{self.snap}"; sed -i "s/,43.0$/,77.0/" "{self.snap}"; v="$({self.LOOKUP})"; echo "READ:$v"')
        self.assertNotEqual(r.returncode, 0)
        self.assertNotIn("READ:", r.stdout)
        self.assertIn("corrupted", r.stderr)

    def test_lookup_without_admission_refuses(self):
        r = subprocess.run(["bash", "-c", f'SIM_DIR="{SIM_DIR}"; source "{SIM_DIR}/ac-join.sh"; sg13g2_ac_lookup av0_db x'],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 4)
        self.assertIn("refusing", r.stderr)

    def test_snapshot_creation_failure_stops_before_solver(self):
        self.snap.write_text("occupied")  # exclusive create must fail
        r = self.sh('echo SOLVER_REACHED')
        self.assertNotEqual(r.returncode, 0)
        self.assertNotIn("SOLVER_REACHED", r.stdout)
        self.assertEqual(self.snap.read_text(), "occupied")
        self.assertFalse(self.prov.exists())

    def test_rejected_source_leaves_no_snapshot(self):
        (self.csv.parent / f"{SID}.env.json").unlink()
        r = self.sh('echo SOLVER_REACHED')
        self.assertEqual(r.returncode, 3)
        self.assertFalse(self.snap.exists())
        self.assertFalse(self.prov.exists())

    def test_default_and_explicit_selection_share_one_path(self):
        # Both selections reach sg13g2_ac_join_admit with a path; the result
        # (snapshot bytes, provenance modulo path spelling) is identical.
        a = self.sh(f'echo "$({self.LOOKUP})"')
        pa = json.loads(self.prov.read_text())
        snap_a = self.snap.read_bytes()
        self.prov.unlink(); self.snap.chmod(0o600); self.snap.unlink()
        alias = self.fx.root / "alias.csv"
        alias.symlink_to(self.csv)
        b = self.sh(f'echo "$({self.LOOKUP})"', csv=self.csv.parent / ".." / "records" / self.csv.name)
        pb = json.loads(self.prov.read_text())
        self.assertEqual((a.stdout.splitlines()[-1], a.returncode), (b.stdout.splitlines()[-1], b.returncode))
        self.assertEqual(snap_a, self.snap.read_bytes())
        for k in ("selection_path",):
            pa["source"].pop(k); pb["source"].pop(k)
        self.assertEqual(pa, pb)

    def test_consumers_use_snapshot_not_original_path(self):
        for rel in ("input-offset/run_offset_sweep.sh", "output-swing/run_swing_sweep.sh",
                    "cmrr-psrr/run_cmrr_psrr_sweep.sh"):
            text = (SIM_DIR / rel).read_text()
            code = [ln for ln in text.splitlines() if not ln.lstrip().startswith("#")]
            for ln in code:
                if "AC_RECORD_CSV" in ln:
                    self.assertTrue(any(w in ln for w in ("sg13g2_latest_record_csv", "-s \"", "basename", "sg13g2_ac_join_admit", "AC_RECORD_CSV:-", "echo")), f"{rel}: {ln}")
            self.assertNotIn('sg13g2_csv_lookup "${AC_RECORD_CSV}"', text, rel)


# The two halves of a consumer runner's life around its solvers, split so a
# test can inspect the run's private scratch and change the install or the
# records/ directory in between exactly as a live run can. BEGIN is what the
# runners do before the first solver (identity begin capture, admission,
# the raw CSV); RUN is the shared sequence they finalize through (#684).
FINALIZE_BEGIN = r"""
set -euo pipefail
SIM_DIR="$1"
source "$1/record-paths.sh"; source "$1/env-identity.sh"; source "$1/ac-join.sh"; shift
SRC="$1"; SNAP="$2"; REC="$3"; SCR="$4"; CSV="$5"; RID="$6"; CL="$7"; shift 7
mkdir -p "${REC}" "${SCR}"
ENV_BEGIN="${SCR}/${RID}.env.json"
PROV="${SCR}/${RID}.ac-join.json"
sg13g2_env_identity_begin "${RID}" "${ENV_BEGIN}"
sg13g2_ac_join_admit "${SRC}" "${ENV_BEGIN}" "${SNAP}" "${RID}" "${PROV}" "${CL}" "$@"
printf 'point_id\nraw\n' > "${CSV}.raw"
"""

FINALIZE_RUN = r"""
set -euo pipefail
SIM_DIR="$1"
source "$1/record-paths.sh"; source "$1/env-identity.sh"; source "$1/ac-join.sh"; shift
RID="$1"; ENV_BEGIN="$2"; ENV_DEST="$3"; PROV="$4"; PROV_DEST="$5"; SCR="$6"; CSV="$7"
sg13g2_ac_join_finalize "${RID}" "${ENV_BEGIN}" "${ENV_DEST}" "${PROV}" "${PROV_DEST}" "${SCR}" "${CSV}"
echo FINALIZE_RETURNED
"""

RAW_CSV = b"point_id\nraw\n"


class FinalizeTests(unittest.TestCase):
    """sg13g2_ac_join_finalize drives the REAL identity finalizer, AC-join
    publisher and no-clobber primitive, against the fake install, in the
    order the three consumer runners used to spell out inline: recheck and
    publish the begin identity, publish the admitted source's provenance,
    drop the private scratch, and only then promote records/<id>.csv.raw."""

    RID = "20260101-000100-bbbbbbb"
    SCRATCH_FILES = (f"{RID}.ac-join.json", f"{RID}.ac-source.csv", f"{RID}.env.json")

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.t = Tree(self._tmp.name)
        _write_exec(self.t.bin / "ngspice", STUB_NGSPICE)  # the finalizer re-observes `ngspice -v` (#212)
        self.fx = Fixture(self.t.root)
        self.src = self.fx.write()
        self.rec = self.t.root / "consumer" / "records"
        self.scr = self.t.root / "scratch"
        self.csv = self.rec / f"{self.RID}.csv"
        r = self.sh(FINALIZE_BEGIN, self.src, self.fx.consumer_snap, self.rec, self.scr, self.csv, self.RID, "2e-12",
                    " ".join(CORNERS), " ".join(TEMPS), " ".join(VDDS), *COLS)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.begin = self.scratch(f"{self.RID}.env.json").read_bytes()
        self.prov = self.scratch(f"{self.RID}.ac-join.json").read_bytes()

    def sh(self, script: str, *args) -> subprocess.CompletedProcess:
        return subprocess.run(["bash", "-c", script, "finalize-test", str(SIM_DIR), *map(str, args)],
                              env=self.t.env(), capture_output=True, text=True, timeout=120, check=False)

    def scratch(self, name: str) -> Path:
        return self.scr / name

    def finalize(self) -> subprocess.CompletedProcess:
        return self.sh(FINALIZE_RUN, self.RID, self.scratch(f"{self.RID}.env.json"), self.rec / f"{self.RID}.env.json",
                       self.scratch(f"{self.RID}.ac-join.json"), self.rec / f"{self.RID}.ac-join.json",
                       self.scr, self.csv)

    def record_names(self) -> list[str]:
        return sorted(p.name for p in self.rec.iterdir())

    def assert_refused_with_raw_csv_and_scratch_kept(self, r: subprocess.CompletedProcess, needle: str) -> None:
        self.assertEqual(r.returncode, 4, r.stderr)
        self.assertNotIn("FINALIZE_RETURNED", r.stdout)
        self.assertIn(needle, r.stderr)
        self.assertFalse(self.csv.exists())
        self.assertEqual(Path(f"{self.csv}.raw").read_bytes(), RAW_CSV)
        # Everything the run can still be inspected through stays in scratch.
        self.assertEqual(tuple(sorted(p.name for p in self.scr.iterdir())), self.SCRATCH_FILES)
        self.assertEqual(self.scratch(f"{self.RID}.env.json").read_bytes(), self.begin)
        self.assertEqual(self.scratch(f"{self.RID}.ac-join.json").read_bytes(), self.prov)
        self.assertEqual(self.scratch(f"{self.RID}.ac-source.csv").read_bytes(), self.src.read_bytes())

    def test_success_publishes_both_sidecars_then_promotes_the_raw_csv(self):
        r = self.finalize()
        self.assertEqual(r.returncode, 0, r.stderr)
        # The identity recheck is the first thing to run and report.
        self.assertEqual(len(r.stdout.splitlines()), 2, r.stdout)
        self.assertTrue(r.stdout.splitlines()[0].startswith("env_identity: identity unchanged since the run began"), r.stdout)
        self.assertEqual(r.stdout.splitlines()[-1], "FINALIZE_RETURNED")
        self.assertEqual(self.record_names(), [f"{self.RID}.ac-join.json", f"{self.RID}.csv", f"{self.RID}.env.json"])
        # The sidecar is the ORIGINAL begin capture, the provenance the admitted bytes.
        self.assertEqual((self.rec / f"{self.RID}.env.json").read_bytes(), self.begin)
        self.assertEqual((self.rec / f"{self.RID}.ac-join.json").read_bytes(), self.prov)
        # The raw CSV became the record's CSV, byte for byte, and nothing
        # published left a temp beside it.
        self.assertEqual(self.csv.read_bytes(), RAW_CSV)
        self.assertFalse(Path(f"{self.csv}.raw").exists())
        self.assertFalse(self.scr.exists())  # scratch removed once empty

    def test_environment_drift_before_publication_refuses_everything(self):
        self.t.live(MOS_INC).write_text("* mos tt, edited while the solvers ran\n", encoding="utf-8")
        r = self.finalize()
        self.assert_refused_with_raw_csv_and_scratch_kept(r, "DRIFTED")
        self.assertIn("sub/mos.inc", r.stderr)
        self.assertIn("begin capture:", r.stderr)
        self.assertEqual(self.record_names(), [f"{self.RID}.csv.raw"])  # neither sidecar published

    def test_conflicting_ac_join_sidecar_is_never_replaced(self):
        dest = self.rec / f"{self.RID}.ac-join.json"
        dest.write_bytes(b'{"earlier": "sidecar"}\n')
        r = self.finalize()
        self.assert_refused_with_raw_csv_and_scratch_kept(r, "exists with different content")
        # Append-only: the earlier sidecar is untouched, and the identity
        # sidecar -- published first, before the collision -- is the begin capture.
        self.assertEqual(dest.read_bytes(), b'{"earlier": "sidecar"}\n')
        self.assertEqual(self.record_names(),
                         [f"{self.RID}.ac-join.json", f"{self.RID}.csv.raw", f"{self.RID}.env.json"])
        self.assertEqual((self.rec / f"{self.RID}.env.json").read_bytes(), self.begin)

    def test_byte_identical_ac_join_sidecar_is_reused(self):
        dest = self.rec / f"{self.RID}.ac-join.json"
        dest.write_bytes(self.prov)
        r = self.finalize()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(dest.read_bytes(), self.prov)
        self.assertEqual(self.record_names(), [f"{self.RID}.ac-join.json", f"{self.RID}.csv", f"{self.RID}.env.json"])
        self.assertEqual(self.csv.read_bytes(), RAW_CSV)
        self.assertFalse(self.scr.exists())


CONSUMER_RUNNERS = ("cmrr-psrr/run_cmrr_psrr_sweep.sh", "input-offset/run_offset_sweep.sh",
                    "output-swing/run_swing_sweep.sh")


class FinalizeCallSiteTests(unittest.TestCase):
    """The publication order is enforced in ONE place: each consumer runner
    finalizes through sg13g2_ac_join_finalize and spells none of the steps
    out inline, so the order cannot drift between runners again."""

    def test_consumers_finalize_through_the_shared_sequence_only(self):
        for rel in CONSUMER_RUNNERS:
            with self.subTest(rel):
                code = [ln for ln in (SIM_DIR / rel).read_text().splitlines() if not ln.lstrip().startswith("#")]
                calls = [ln for ln in code if "sg13g2_ac_join_finalize " in ln]
                self.assertEqual(len(calls), 1, rel)
                for inline in ("sg13g2_env_identity_finalize ", "sg13g2_ac_join_publish ", ".ac-source.csv",
                               'mv "${CSV_OUT}.raw"'):
                    self.assertFalse(any(inline in ln for ln in code), f"{rel}: {inline!r} inlined")


if __name__ == "__main__":
    unittest.main()
