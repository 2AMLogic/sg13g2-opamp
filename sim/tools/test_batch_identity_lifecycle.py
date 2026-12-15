"""Offline lifecycle controls for the #428 batch identity path.

A `klt sim` record minted on the batch fleet is vouched for by the fleet
RUNNER: its own `runner_osdi_preload` is the OSDI identity, and the submitting
host needs neither an OSDI `.build-manifest` nor ngspice. These tests drive the
REAL chain a bench wrapper uses -- sim/preflight.sh's backend branch, the real
tools/klt_backend.sh and tools/klt_run_common.sh, the real sim/env-identity.sh
and tools/env_identity.py / klt_envelope.py -- against a fake PDK install with
NO `.build-manifest`, NO simulator on PATH, a stub `klt` that answers `sim`
with a synthetic batch envelope (tools/batch_fixtures.py), and a stub
compare.py. The local path is driven on the same tree to show it still fails
exactly as before: on the missing manifest, then on the missing ngspice.

Nothing here is evidence about a circuit. Stdlib unittest, no klt, PDK download
or simulator:

  python3 -m unittest discover -s sim/tools -p 'test_batch_identity_lifecycle.py' -v
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parent
SIM_DIR = TOOLS_DIR.parent
sys.path.insert(0, str(TOOLS_DIR))

import env_identity as ei  # noqa: E402
import test_env_drift_lifecycle as L  # noqa: E402  (the fake-install Tree)

PDK = "ihp-sg13g2"
RID = f"{L.TS}-{L.SHA}"
DECK = "sim/bench/klt/tb.body.spice"
PUBLISHED = [f"{RID}.compare.json", f"{RID}.env.json", f"{RID}.sim.json"]

# The stub client. `--version` names a release at the client floor; `sim`
# answers with a self-consistent batch envelope for the fake install and the
# fake repo (STUB_VARIANT names a defect, STUB_JOBS the shard count), after
# an optional mid-run mutation of the install (MUTATE_FILE / MUTATE_TEXT, as
# the stub solver in test_env_drift_lifecycle.py does). Every argv is logged.
STUB_KLT = r"""#!/usr/bin/env python3
import json, os, sys
if sys.argv[1] == "--version":
    print("stub-klt " + os.environ.get("STUB_KLT_VERSION", "0.10.0"))
    sys.exit(0)
assert sys.argv[1] == "sim", sys.argv
with open(os.environ["STUB_KLT_ARGV_LOG"], "a") as f:
    f.write(" ".join(sys.argv[1:]) + "\n")
if os.environ.get("MUTATE_FILE"):
    with open(os.environ["MUTATE_FILE"], "w") as f:
        f.write(os.environ["MUTATE_TEXT"])
if os.environ.get("STUB_KLT_ENVELOPE"):
    print(open(os.environ["STUB_KLT_ENVELOPE"]).read(), end="")
    sys.exit(0)
sys.path.insert(0, os.environ["STUB_TOOLS"])
import batch_fixtures as F
env = F.build_envelope(os.environ["PDK_ROOT"], os.environ["REPO_ROOT"], os.environ["STUB_DECK"],
                       jobs=int(os.environ.get("STUB_JOBS", "1")))
F.mutate(env, os.environ.get("STUB_VARIANT", ""))
print(json.dumps(env))
"""

# Mimics sim/input-cmr/klt/run.sh: select the backend with the one rule,
# source the real preflight.sh (which reads that selection), then the shared
# record lifecycle. EXTRA is injected between the selection and preflight so a
# test can flip the selection to the local path.
DRIVER = r"""
set -euo pipefail
SCRIPT_DIR="$1"; REPO_ROOT="$2"
SIM_DIR="${REPO_ROOT}/sim"
TOOLS="__TOOLS__"
date() { echo "${FAKE_TS}"; }
git() { echo "${FAKE_SHA}"; }
export REPO_ROOT KLT="${STUB_KLT}"
# shellcheck source=/dev/null
source "${TOOLS}/klt_backend.sh"
klt_select_backend "${SCRIPT_DIR}/req.json" --backend batch
__EXTRA__
# shellcheck source=/dev/null
source "${SIM_DIR}/preflight.sh"
# shellcheck source=/dev/null
source "${TOOLS}/klt_run_common.sh"
klt_check_client
klt_begin_record stub
out="${SCRATCH}/x.sim.json"
klt_run_request "${SCRIPT_DIR}/req.json" "${out}" "${SCRATCH}/x.stderr" --backend batch __RUNARGS__
klt_validate_envelope "${out}"
klt_require_complete
klt_write_envelope "${out}"
klt_compare_and_finish
"""


class BatchIdentityLifecycle(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.build(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def build(self, root: str, version: str = "0.10.0") -> None:
        self.t = L.Tree(root)
        self.t.live(L.OSDI_MANIFEST).unlink()  # a provisioned worker: models present, never built here
        self.t.setup_preflight(stub_ngspice=None)  # no simulator in the tree
        shutil.copy2(TOOLS_DIR / "build-osdi.sh", self.t.sim / "tools" / "build-osdi.sh")  # the real --check
        for tool in ("klt_envelope.py", "batch_fixtures.py"):
            shutil.copy2(TOOLS_DIR / tool, self.t.sim / "tools" / tool)
        self.bench = self.t.sim / "bench" / "klt"
        (self.bench / "records").mkdir(parents=True)
        (self.bench / "tb.body.spice").write_text("* body deck\n.include ../../../../design/netlist/opamp_core.spice\n",
                                                  encoding="utf-8")
        (self.bench / "req.json").write_text(json.dumps({"backend": "batch", "netlist": "tb.body.spice"}), encoding="utf-8")
        (self.bench / "compare.py").write_text(L.STUB_COMPARE, encoding="utf-8")
        self.klt = self.t.root / "klt"
        L._write_exec(self.klt, STUB_KLT)
        # The real build-osdi.sh must get as far as its manifest check on this
        # install (it wants the Verilog-A source tree the models are built from).
        for sub in ("psp103", "r3_cmc", "mosvar"):
            self.t.live(f"{PDK}/libs.tech/verilog-a/{sub}").mkdir(parents=True)
        # A PATH without any simulator, whatever the host has: only the tools
        # the shell chain needs, plus the tree's python3.
        self.path = self.t.root / "path"
        self.path.mkdir()
        for tool in ("bash", "env", "mktemp", "cp", "ln", "unlink", "dirname", "basename", "rmdir", "rm", "cat",
                     "sed", "grep", "awk", "diff", "sort", "tr", "head", "find", "sha256sum", "uname", "cmp", "mkdir", "python3"):
            (self.path / tool).symlink_to(shutil.which(tool) or self.t.bin / tool)
        self.driver = self.t.root / "driver.sh"
        self.argvlog = self.t.root / "argv.log"

    def write_driver(self, extra: str = "", runargs: str = "") -> None:
        self.driver.write_text(DRIVER.replace("__TOOLS__", str(TOOLS_DIR)).replace("__EXTRA__", extra)
                               .replace("__RUNARGS__", runargs), encoding="utf-8")

    def run_bench(self, extra: str = "", runargs: str = "", **env) -> subprocess.CompletedProcess:
        self.write_driver(extra, runargs)
        e = self.t.env(COMMON=str(TOOLS_DIR / "klt_run_common.sh"), STUB_KLT=str(self.klt),
                       STUB_KLT_ARGV_LOG=str(self.argvlog), STUB_TOOLS=str(self.t.sim / "tools"),
                       STUB_DECK=DECK, REPO_ROOT=str(self.t.root),
                       PATH=str(self.path), **env)  # no simulator anywhere on it
        return subprocess.run(["bash", str(self.driver), str(self.bench), str(self.t.root)],
                              env=e, capture_output=True, text=True, timeout=120)

    def published(self) -> list[str]:
        return sorted(p.name for p in (self.bench / "records").iterdir())

    def sidecar(self) -> dict:
        return json.loads((self.bench / "records" / f"{RID}.env.json").read_text(encoding="utf-8"))

    def klt_calls(self) -> list[list[str]]:
        return [l.split() for l in self.argvlog.read_text().splitlines()] if self.argvlog.exists() else []

    def assert_refused(self, r, *needles):
        self.assertEqual(r.returncode, 4, r.stderr)
        self.assertIn("refusing to finalize", r.stderr)
        for n in needles:
            self.assertIn(n, r.stderr)
        self.assertEqual(self.published(), [])  # no sidecar, no envelope, no comparison
        self.assertEqual(list(self.bench.parent.rglob(".reserve-*")), [])  # and no stranded reservation
        scratch = list(self.t.tmp.iterdir())  # the raw evidence stays for inspection
        self.assertEqual(len(scratch), 1)
        self.assertTrue((scratch[0] / "x.sim.json").is_file())
        self.assertTrue((scratch[0] / f"{RID}.env.json").is_file())

    # ------------------------------------------------------------ the batch path
    def test_batch_run_publishes_a_runner_identity_record_without_a_manifest_or_ngspice(self):
        self.assertFalse(self.t.live(L.OSDI_MANIFEST).exists())
        self.assertIsNone(shutil.which("ngspice", path=str(self.path)))
        r = self.run_bench()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.published(), PUBLISHED)
        side = self.sidecar()
        self.assertEqual(side["schema"], ei.SCHEMA_RUNNER)
        self.assertEqual(side["record_id"], RID)
        self.assertEqual(side["observed"], {"release_marker": "0.3.0", "ngspice": "ngspice-47"})
        self.assertEqual(side["osdi"]["source"], "runner")
        self.assertEqual(set(side["osdi"]["digests"]), set(ei.REQUIRED_OSDI_FILES))
        for digest in side["osdi"]["digests"].values():
            self.assertRegex(digest, ei._SHA_RE)
        self.assertEqual([j["job_id"] for j in side["osdi"]["jobs"]], ["klt-sim-000000000000"])
        self.assertNotIn("manifest_sha256", side["osdi"])
        self.assertEqual(ei.verify(side, L.PIN, RID), [])
        # and the same verdict through the CLI a reader uses
        v = subprocess.run([sys.executable, str(TOOLS_DIR / "env_identity.py"), "verify", "--pin", str(SIM_DIR / "pdk.json"),
                            "--sidecar", str(self.bench / "records" / f"{RID}.env.json"), "--record-id", RID],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(v.returncode, 0, v.stderr)
        # the envelope was published unmodified and the submission carried the capacity wait
        self.assertEqual(json.loads((self.bench / "records" / f"{RID}.sim.json").read_text(encoding="utf-8"))["status"], "pass")
        call, = self.klt_calls()
        self.assertEqual(call[call.index("--wait-for-capacity") + 1], "600")
        self.assertEqual(list(self.t.tmp.iterdir()), [])  # scratch cleaned on success

    def test_fleet_run_binds_every_member(self):
        r = self.run_bench(STUB_JOBS="5")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual([j["job_id"] for j in self.sidecar()["osdi"]["jobs"]], [f"klt-sim-{i:012d}" for i in range(5)])
        self.assertEqual(self.published(), PUBLISHED)

    def test_attach_resume_publishes_with_no_capacity_wait(self):
        r = self.run_bench(runargs="--attach job-42")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.published(), PUBLISHED)
        call, = self.klt_calls()
        self.assertNotIn("--wait-for-capacity", call)
        self.assertEqual(call[call.index("--attach") + 1], "job-42")

    def test_tampering_with_the_published_sidecar_fails_verification(self):
        self.assertEqual(self.run_bench().returncode, 0)
        path = self.bench / "records" / f"{RID}.env.json"
        side = self.sidecar()
        side["osdi"]["digests"]["psp103.osdi"] = "0" * 64
        path.write_text(json.dumps(side), encoding="utf-8")
        v = subprocess.run([sys.executable, str(TOOLS_DIR / "env_identity.py"), "verify", "--pin", str(SIM_DIR / "pdk.json"),
                            "--sidecar", str(path), "--record-id", RID], capture_output=True, text=True, timeout=60)
        self.assertEqual(v.returncode, 1)
        self.assertIn("tampered", v.stderr)

    def test_every_envelope_defect_publishes_nothing(self):
        cases = {
            "digest_null": "lacks a valid sha256",
            "digest_malformed": "lacks a valid sha256",
            "digest_field_missing": "no runner_osdi_preload",
            "digest_block_null": "runner_osdi_preload is null",
            "digest_block_empty": "runner_osdi_preload is empty",
            "digest_short": "lacks mosvar.osdi",
            "digest_duplicate": "duplicate file psp103.osdi",
            "join_disagrees": "disagrees with the executing jobs",
            "job_without_id": "without a job_id",
            "backend_local": "not a resolved batch run",
            "engine_unknown": "identified ngspice engine",
            "staged_source_drift": "staged from different bytes",
            "staged_unattested": "worker models",
            "runner_models_differ": "runner_model_inputs",
            "attach_mismatch": "netlist_closure " + DECK,
            "dut_mismatch": "netlist_closure design/netlist/opamp_core.spice",
            "input_hash_mismatch": "provenance.input.content_hash",
            "closure_not_repo": "unsupported scope",
            "pdk_provenance_other": "fetched:0.2.9",
        }
        for variant, needle in cases.items():
            with self.subTest(variant=variant), tempfile.TemporaryDirectory() as d:
                self.build(d)
                r = self.run_bench(STUB_VARIANT=variant)
                self.assert_refused(r, needle)
        for variant, needle, jobs in (("member_digest_differs", "differs from job", "3"),
                                      ("member_field_missing", "no runner_osdi_preload", "3"),
                                      ("member_null", "runner_osdi_preload is null", "2"),
                                      ("fleet_empty", "no executing batch job", "2"),
                                      ("fleet_parent_only", "without a job_id", "2")):
            with self.subTest(variant=variant), tempfile.TemporaryDirectory() as d:
                self.build(d)
                r = self.run_bench(STUB_VARIANT=variant, STUB_JOBS=jobs)
                self.assert_refused(r, needle)

    def test_a_committed_envelope_of_an_old_runner_is_refused(self):
        # runner klt 0.8.0 wrote no digest block (sim/output-swing, 2026-11-01): a job of that
        # vintage, replayed through the new path, must not publish either
        old = SIM_DIR / "output-swing/klt/records/20261101-010941-b7a1a86.sim.json"
        self.assertNotIn("runner_osdi_preload", json.loads(old.read_text(encoding="utf-8"))["environment"]["remote"])
        r = self.run_bench(STUB_KLT_ENVELOPE=str(old))
        self.assert_refused(r, "no runner_osdi_preload")

    def test_install_drift_during_the_batch_run_publishes_nothing(self):
        # the staged SPICE closure is this host's: a model file edited after the
        # begin capture is drift, as it is for a local run (#209)
        with tempfile.TemporaryDirectory() as d:
            self.build(d)
            r = self.run_bench(MUTATE_FILE=str(self.t.live(L.MOS_INC)), MUTATE_TEXT="* edited after submit\n")
            self.assert_refused(r, "sub/mos.inc", "changed during the run")
        with tempfile.TemporaryDirectory() as d:
            self.build(d)
            r = self.run_bench(MUTATE_FILE=str(self.t.live(L.MARKER)), MUTATE_TEXT="0.3.1\n")
            self.assert_refused(r, "observed install release '0.3.1'")

    # ------------------------------------------------------------ the local path, unchanged
    def test_local_run_on_the_same_install_still_fails_on_the_missing_manifest(self):
        r = self.run_bench(extra='KLT_RUNNER_IDENTITY=0  # the wrapper selected a local run', runargs="--backend local")
        self.assertEqual(r.returncode, 3, r.stderr)
        self.assertIn("OSDI models missing/stale/unloadable", r.stderr)
        self.assertIn("STALE: no build manifest", r.stderr)
        self.assertEqual(self.klt_calls(), [])  # nothing was simulated
        self.assertEqual(self.published(), [])

    def test_local_run_with_a_stale_manifest_still_fails_preflight(self):
        self.t.live(L.OSDI_MANIFEST).write_text(L.osdi_manifest(), encoding="utf-8")  # not what the real script renders
        r = self.run_bench(extra="KLT_RUNNER_IDENTITY=0", runargs="--backend local")
        self.assertEqual(r.returncode, 3, r.stderr)
        self.assertIn("STALE: build manifest does not match current inputs", r.stderr)
        self.assertEqual(self.klt_calls(), [])
        self.assertEqual(self.published(), [])

    def test_local_override_of_a_batch_request_publishes_no_runner_sidecar(self):
        # preflight still ran its batch branch (the wrapper selected batch), but the
        # request itself went local: the envelope says so and the runner identity refuses it
        r = self.run_bench(runargs="--backend local", STUB_VARIANT="backend_local")
        self.assert_refused(r, "not a resolved batch run")

    def test_old_client_is_refused_before_anything_is_submitted(self):
        r = self.run_bench(STUB_KLT_VERSION="0.9.3.dev5517+g9fff520e45e2")
        self.assertEqual(r.returncode, 3, r.stderr)
        self.assertIn("klayout-tools v0.10.0", r.stderr)
        self.assertIn("nothing was submitted", r.stderr)
        self.assertEqual(self.klt_calls(), [])
        self.assertEqual(self.published(), [])

    # ------------------------------------------------------------ preflight.sh itself
    def source_preflight(self, selection: str) -> subprocess.CompletedProcess:
        script = f"""
set -euo pipefail
source "{TOOLS_DIR / 'klt_backend.sh'}"
{selection}
SIM_DIR="{self.t.sim}"
source "${{SIM_DIR}}/preflight.sh"
echo "preflight ok NGSPICE_VERSION=${{NGSPICE_VERSION}} identity_lifecycle=$(type -t sg13g2_env_identity_begin_batch)"
"""
        return subprocess.run(["bash", "-c", script], env=self.t.env(PATH=str(self.path)),
                              capture_output=True, text=True, timeout=60)

    def test_preflight_batch_branch_needs_only_the_pdk(self):
        r = self.source_preflight("KLT_RUNNER_IDENTITY=1")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("NGSPICE_VERSION=n/a (simulated on the batch fleet)", r.stdout)
        self.assertIn("identity_lifecycle=function", r.stdout)
        self.assertFalse(self.t.live(L.OSDI_MANIFEST).exists())

    def test_preflight_local_branch_still_demands_the_manifest_and_ngspice(self):
        for selection in ("KLT_RUNNER_IDENTITY=0", ":  # unselected, as every pre-#428 harness"):
            with self.subTest(selection=selection):
                r = self.source_preflight(selection)
                self.assertEqual(r.returncode, 3, r.stderr)
                self.assertIn("STALE: no build manifest", r.stderr)
        self.t.live(L.OSDI_MANIFEST).write_text(L.osdi_manifest(), encoding="utf-8")
        r = self.source_preflight(":")
        self.assertEqual(r.returncode, 3, r.stderr)  # ... and a stale one is refused the same way
        self.assertIn("STALE: build manifest does not match current inputs", r.stderr)

    def test_preflight_without_a_pdk_fails_on_both_paths(self):
        r = self.source_preflight("KLT_RUNNER_IDENTITY=1; PDK_ROOT=/nonexistent")
        self.assertEqual(r.returncode, 3, r.stderr)
        self.assertIn("no resolvable", r.stderr)


if __name__ == "__main__":
    unittest.main()
