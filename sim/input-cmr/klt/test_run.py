#!/usr/bin/env python3
"""Offline controls for klt/run.sh, the input-cmr `klt sim` runner (issue #652).

    python3 -m unittest discover -s sim/input-cmr/klt -p 'test_*.py'

The real run.sh is driven in a throwaway repo tree with no PDK, OSDI build,
ngspice or klt binary: the request files, the deck, the DUT netlist, the
replica-geometry guard, comparator and shared wrappers are the checked-out
files, `klt` and sim/preflight.sh are stubs, and the synthetic envelopes are
test_compare's (built from the committed harness record, so the comparison
joins and agrees, as a real in-tolerance run would). Three views:

* Pipeline  -- with the real sim/tools/klt_run_common.sh: exit codes, the one
               `klt sim` call, what lands in records/ and the comparison's
               provenance, for the nominal point and for the batch grid.
* CallOrder -- with the shared helpers stubbed to a log: the sequence run.sh
               gives them and the arguments of each call. Nothing in that
               view needs Bash 4, so the same cases also run under a Bash 3.2
               binary when SIM_TEST_BASH32 names one (the stock macOS
               /bin/bash, where `set -u` treats an empty array expansion as an
               unbound variable).
* ReplicaGeometryGate -- the deck's replica cards against the DUT before
               anything is begun or submitted (issue #691): the committed
               geometry and the same devices in their other form reach the
               pipeline; a DUT or replica card changed on one side only, or
               a servo current left behind by a resized pair, stops both
               modes with exit 3, before the first helper and the `klt sim`
               call.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import test_compare as T  # the synthetic envelopes

REPO = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
HARNESS_ID = "20260921-174405-65f5fb4"
HARNESS_CSV = f"sim/input-cmr/records/{HARNESS_ID}.csv"
RECORD = "20260101-000000-abc1234"
REMOTE = {"job_id": "stub-job-7", "runner": "stub-runner"}
BASH32 = os.environ.get("SIM_TEST_BASH32", "")

# `--version` answers klt_check_client (0.10.0 is the batch client floor); a
# `sim` invocation is logged and replays the envelope parked in
# STUB_KLT_ENVELOPE, or exits STUB_KLT_RC: a run that produced no gradable
# envelope.
STUB_KLT = r"""#!/usr/bin/env python3
import hashlib
import json
import os
import re
import sys
from pathlib import Path

if sys.argv[1] == "--version":
    for name, content in json.loads(os.environ.get("STUB_UPDATE_INPUTS", "{}")).items():
        Path(name).write_text(content)
    print("stub-klt 0.10.0")
    sys.exit(0)
if sys.argv[1] != "sim":
    sys.exit(f"stub klt: unexpected invocation: {sys.argv[1:]}")
with open(os.environ["STUB_KLT_LOG"], "a") as log:
    print(json.dumps(sys.argv[1:]), file=log)
if "STUB_READ_INPUTS" in os.environ:
    req = Path(sys.argv[2])
    root = next(p for p in req.parents if (p / ".git").exists())
    deck = req.parent / json.loads(req.read_text())["netlist"]
    include = re.search(r"^\.include (.+)$", deck.read_text(), re.M)[1]
    dut = (deck.parent / include).resolve()
    inputs = {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
              for p in (req, deck, dut)}
    Path(os.environ["STUB_READ_INPUTS"]).write_text(json.dumps(inputs))
rc = int(os.environ.get("STUB_KLT_RC", "0"))
if rc:
    print(f"stub klt: simulated klt sim exit {rc}", file=sys.stderr)
    sys.exit(rc)
sys.stdout.buffer.write(Path(os.environ["STUB_KLT_ENVELOPE"]).read_bytes())
"""

# Stand-in for sim/preflight.sh (the real one needs a PDK install and the OSDI
# build): no checks, the DUT netlist path the real function exports, the
# #209/#428 identity lifecycle reduced to a log line naming the branch run.sh's
# backend selection chose BEFORE sourcing this file.
# PDK / PDK_ROOT / NGSPICE_VERSION cover the provenance klt_compare_and_finish
# reads.
STUB_PREFLIGHT = r"""#!/usr/bin/env bash
sg13g2_preflight_require_netlist() { DUT_NETLIST_SRC="${REPO_ROOT}/design/netlist/opamp_core.spice"; }
sg13g2_env_identity_begin() { echo "begin host" >> "${STUB_IDENTITY_LOG}"; }
sg13g2_env_identity_begin_batch() { echo "begin runner" >> "${STUB_IDENTITY_LOG}"; }
sg13g2_env_identity_finalize() { echo "finalize host" >> "${STUB_IDENTITY_LOG}"; }
sg13g2_env_identity_finalize_batch() { echo "finalize runner" >> "${STUB_IDENTITY_LOG}"; }
echo "preflight KLT_RUNNER_IDENTITY=${KLT_RUNNER_IDENTITY:-unset}" >> "${STUB_IDENTITY_LOG}"
PDK="${PDK:-ihp-sg13g2}"
PDK_ROOT="${PDK_ROOT:-/nonexistent-pdk-root}"
NGSPICE_VERSION="${NGSPICE_VERSION:-stub-ngspice}"
"""

# Stand-in for sim/tools/klt_run_common.sh: every helper logs its call (its
# name, then one line per argument) and does the least run.sh needs from it.
STUB_COMMON = r"""#!/usr/bin/env bash
log() {
  printf 'call %s\n' "$1" >> "${STUB_HELPER_LOG}"
  shift
  if [[ $# -gt 0 ]]; then printf '  %s\n' "$@" >> "${STUB_HELPER_LOG}"; fi
}
klt_check_client() { KLT_CMD=(stub-klt); KLT_VERSION="stub-klt 0.10.0"; }
klt_begin_record() {
  log begin "$@"
  RECORD_SUFFIX="${2:-}"
  REPO_GIT_SHA=abc1234
  RECORD_ID="20260101-000000-abc1234"
  RECORDS_DIR="${SCRIPT_DIR}/records"
  SCRATCH="${STUB_SCRATCH}"
  mkdir -p "${SCRATCH}"
  cd "${REPO_ROOT}"
}
klt_run_request() {
  log run "$@"
  printf '{"environment": {"remote": {"job_id": "stub-job-7"}}}\n' > "$2"
}
klt_validate_envelope() { log validate "$@"; }
klt_require_complete() { log complete; }
klt_write_envelope() { log write "$@"; }
klt_compare_and_finish() {
  log compare "$@"
  local kv
  for kv in "${KLT_PROVENANCE_EXTRA[@]}"; do log provenance "${kv}"; done
}
"""


def _sha256(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def _grid_envelope():
    env = T._envelope(T._rows())
    env["environment"] = {"remote": dict(REMOTE)}
    return env


def _nominal_envelope():
    return T._envelope(T._nominal_rows())


def _perturbed(env, point_id, name, delta):
    T._set(env, point_id, name, lambda m: m.__setitem__("value", m["value"] + delta))
    return env


class RunnerFixture:
    """A throwaway repo tree driving the real sim/input-cmr/klt/run.sh.

    With stub_helpers=False the shared record pipeline is the checked-out
    sim/tools/klt_run_common.sh; with True it is STUB_COMMON, so the test sees
    the calls run.sh makes and nothing else.
    """

    COPIES = (
        "sim/input-cmr/klt/run.sh",
        "sim/input-cmr/klt/compare.py",
        "sim/input-cmr/klt/make_requests.py",
        "sim/input-cmr/klt/icmr.request.json",
        "sim/input-cmr/klt/icmr.nominal.request.json",
        "sim/input-cmr/klt/tb_cmr.body.spice",
        "sim/input-cmr/replica_geometry.py",
        "design/netlist/opamp_core.spice",
        HARNESS_CSV,
        "sim/tools/klt_backend.sh",
        "sim/tools/klt_envelope.py",
        "sim/record-paths.sh",
        "sim/tools/klt_run_common.sh",
    )

    def __init__(self, root, stub_helpers=False):
        self.root = Path(root)
        for rel in self.COPIES:
            dst = self.root / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(os.path.join(REPO, rel), dst)
        (self.root / "sim" / "preflight.sh").write_text(STUB_PREFLIGHT)
        if stub_helpers:
            (self.root / "sim" / "tools" / "klt_run_common.sh").write_text(STUB_COMMON)
        self.klt_dir = self.root / "sim" / "input-cmr" / "klt"
        self.records = self.klt_dir / "records"
        self.run_sh = self.klt_dir / "run.sh"
        self.envelope = self.root / "stub.sim.json"
        self.log = self.root / "klt-sim-calls.log"
        self.identity_log = self.root / "identity.log"
        self.helper_log = self.root / "helpers.log"
        self.scratch = self.root / "stub-scratch"
        self.tmp = self.root / "tmp"
        self.tmp.mkdir()
        self.klt = self.root / "klt"
        self.klt.write_text(STUB_KLT)
        self.klt.chmod(0o755)

    def park(self, env):
        with open(self.envelope, "w") as f:
            json.dump(env, f)

    def invoke(self, *args, env=None, bash="bash"):
        e = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"),
             "KLT": str(self.klt),
             "STUB_KLT_LOG": str(self.log),
             "STUB_KLT_ENVELOPE": str(self.envelope),
             "STUB_IDENTITY_LOG": str(self.identity_log),
             "STUB_HELPER_LOG": str(self.helper_log),
             "STUB_SCRATCH": str(self.scratch),
             "TMPDIR": str(self.tmp),
             # A deterministic record id: `date` and `git` are shadowed by
             # exported bash functions (the sim/tools/test_klt_run_common.py
             # pattern); `$0` re-execs the very shell the test chose.
             "FAKE_TS": "20260101-000000", "FAKE_SHA": "abc1234",
             "RUNNER": str(self.run_sh)}
        e.update(env or {})
        wrapper = ('date() { echo "$FAKE_TS"; }\n'
                   'git() { if [[ "$1" == rev-parse ]]; then echo "$FAKE_SHA"; else command git "$@"; fi; }\n'
                   'export -f date git\n'
                   'exec "$0" "$RUNNER" "$@"\n')
        result = subprocess.run([bash, "-c", wrapper, bash, *args], check=False, cwd=str(self.root), env=e,
                                capture_output=True, text=True, timeout=60)
        if list(self.tmp.glob("icmr-inputs.*")):
            raise AssertionError("input snapshot survived runner exit")
        return result

    def checkout_path(self, submitted):
        """Map a request under a private snapshot back to its checkout-relative identity."""
        snapshot, *relative = Path(submitted).relative_to(self.tmp).parts
        if not snapshot.startswith("icmr-inputs."):
            raise AssertionError(f"unexpected snapshot for {submitted}")
        return str(self.root.joinpath(*relative))

    def sim_calls(self):
        if not self.log.exists():
            return []
        calls = [json.loads(line) for line in self.log.read_text().splitlines()]
        for call in calls:
            call[1] = self.checkout_path(call[1])
        return calls

    def helper_calls(self):
        """[(helper name, [args...])] in call order, from the stubbed helpers."""
        calls = []
        for line in self.helper_log.read_text().splitlines():
            if line.startswith("call "):
                calls.append((line[5:], []))
            else:
                calls[-1][1].append(line[2:])
        for name, args in calls:
            if name == "run":
                args[0] = self.checkout_path(args[0])
        return calls

    def published(self):
        return sorted(p.name for p in self.records.iterdir()) if self.records.exists() else []

    def report(self, suffix=""):
        with open(self.records / f"{RECORD}{suffix}.compare.json") as f:
            return json.load(f)

    def identity_lines(self):
        return self.identity_log.read_text().splitlines()


class Pipeline(unittest.TestCase):
    """run.sh over the real shared helpers: both modes, one record pipeline."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.fx = RunnerFixture(tmp.name)

    def assert_local_nominal(self, call):
        self.assertEqual(call, ["sim", str(self.fx.klt_dir / "icmr.nominal.request.json"),
                                "--backend", "local", "--outdir", str(self.fx.klt_dir / ".klt/sim"),
                                "--format", "json"])
        self.assertEqual(self.fx.published(), [f"{RECORD}.nominal.compare.json",
                                                f"{RECORD}.nominal.sim.json"])
        rep = self.fx.report(".nominal")
        self.assertEqual((rep["points_compared"], rep["status"], rep["point_set"]),
                         (1, "agree", ["mos_tt_27C_1.20V"]))
        prov = rep["provenance"]
        self.assertEqual(prov["command"], f"{self.fx.klt} sim icmr.nominal.request.json --backend local --format json")
        self.assertEqual(prov["request_sha256"], _sha256(self.fx.klt_dir / "icmr.nominal.request.json"))
        self.assertEqual(prov["identity_source"], "host")
        self.assertNotIn("remote", prov)
        self.assertEqual(rep["inputs"]["harness_csv"]["path"], HARNESS_CSV)
        self.assertEqual(self.fx.identity_lines(),
                         ["preflight KLT_RUNNER_IDENTITY=0", "begin host", "finalize host"])

    def assert_batch_grid(self, call, attach=None):
        self.assertEqual(call, ["sim", str(self.fx.klt_dir / "icmr.request.json"), "--backend", "batch",
                                *(["--attach", attach] if attach else []),
                                "--outdir", str(self.fx.klt_dir / ".klt/sim"),
                                *([] if attach else ["--wait-for-capacity", "600"]),
                                "--format", "json"])
        self.assertEqual(self.fx.published(), [f"{RECORD}.compare.json", f"{RECORD}.sim.json"])
        rep = self.fx.report()
        self.assertEqual((rep["points_compared"], rep["status"]), (45, "agree"))
        self.assertEqual(len(rep["point_set"]), 45)
        prov = rep["provenance"]
        self.assertEqual(prov["command"], f"{self.fx.klt} sim icmr.request.json --backend batch"
                                          + (f" --attach {attach}" if attach else "") + " --format json")
        self.assertEqual(prov["request_sha256"], _sha256(self.fx.klt_dir / "icmr.request.json"))
        self.assertEqual(prov["identity_source"], "runner")
        self.assertEqual(json.loads(prov["remote"]), REMOTE)
        self.assertEqual(rep["inputs"]["harness_csv"]["path"], HARNESS_CSV)
        self.assertEqual(self.fx.identity_lines(),
                         ["preflight KLT_RUNNER_IDENTITY=1", "begin runner", "finalize runner"])

    def test_default_nominal_is_one_local_point(self):
        self.fx.park(_nominal_envelope())
        r = self.fx.invoke()
        self.assertEqual(r.returncode, 0, r.stderr)
        call, = self.fx.sim_calls()
        self.assert_local_nominal(call)
        self.assertIn(f"run.sh: {self.fx.klt} sim icmr.nominal.request.json --backend local --outdir "
                      f"{self.fx.klt_dir}/.klt/sim --format json", r.stdout)
        self.assertIn("run.sh: wrote records/20260101-000000-abc1234.nominal.compare.json (within tolerance)", r.stdout)

    def test_new_grid_is_one_batch_submission_with_remote_provenance(self):
        self.fx.park(_grid_envelope())
        r = self.fx.invoke("grid")
        self.assertEqual(r.returncode, 0, r.stderr)
        call, = self.fx.sim_calls()
        self.assert_batch_grid(call)
        self.assertIn(f"run.sh: {self.fx.klt} sim icmr.request.json --backend batch --outdir "
                      f"{self.fx.klt_dir}/.klt/sim --wait-for-capacity 600 --format json", r.stdout)
        self.assertIn("run.sh: wrote records/20260101-000000-abc1234.sim.json", r.stdout)
        self.assertIn("run.sh: wrote records/20260101-000000-abc1234.compare.json (within tolerance)", r.stdout)

    def test_grid_attach_resumes_the_job_without_a_new_submission(self):
        self.fx.park(_grid_envelope())
        r = self.fx.invoke("grid", env={"ICMR_KLT_ATTACH": "job-42"})
        self.assertEqual(r.returncode, 0, r.stderr)
        call, = self.fx.sim_calls()
        self.assert_batch_grid(call, attach="job-42")

    def test_nominal_ignores_the_attach_variable(self):
        self.fx.park(_nominal_envelope())
        r = self.fx.invoke("nominal", env={"ICMR_KLT_ATTACH": "job-42"})
        self.assertEqual(r.returncode, 0, r.stderr)
        call, = self.fx.sim_calls()
        self.assert_local_nominal(call)

    def test_unknown_mode_is_a_usage_error_before_any_klt_call(self):
        r = self.fx.invoke("sweep")
        self.assertEqual(r.returncode, 3)
        self.assertIn("usage: run.sh [nominal|grid]", r.stderr)
        self.assertEqual(self.fx.sim_calls(), [])
        self.assertEqual(self.fx.published(), [])

    def test_replica_geometry_refusal_begins_no_record(self):
        # The gate sits before klt_begin_record (ReplicaGeometryGate pins
        # its call order), so over the real helpers nothing is reserved
        # either: no klt call, no records/ entry.
        _rewrite(self.fx.root / "design/netlist/opamp_core.spice", (XM2, XM2.replace("m=2", "m=1")))
        r = self.fx.invoke("grid")
        self.assertEqual(r.returncode, 3, r.stderr)
        self.assertIn("XM2 m: DUT m=1, replica XMpairr m=2", r.stderr)
        self.assertEqual(self.fx.sim_calls(), [])
        self.assertEqual(self.fx.published(), [])

    def test_different_dut_include_refuses_before_klt_sim(self):
        dut = self.fx.root / "design/netlist/opamp_core.spice"
        other = dut.with_name("other.spice")
        shutil.copyfile(dut, other)
        _rewrite(other, (XM2, XM2.replace("m=2", "m=1")))
        _rewrite(self.fx.klt_dir / "tb_cmr.body.spice",
                 (".include ../../../design/netlist/opamp_core.spice",
                  ".include ../../../design/netlist/other.spice"))
        for mode in ("nominal", "grid"):
            with self.subTest(mode=mode):
                r = self.fx.invoke(mode)
                self.assertEqual(r.returncode, 3, r.stderr)
                self.assertIn("DUT .include resolves to", r.stderr)
                self.assertIn(str(other.relative_to(self.fx.root)), r.stderr)
                self.assertIn(str(dut.relative_to(self.fx.root)), r.stderr)
                self.assertEqual(self.fx.sim_calls(), [])
                self.assertEqual(self.fx.published(), [])

    def test_submitted_request_deck_and_dut_are_the_validated_bytes(self):
        deck = self.fx.klt_dir / "tb_cmr.body.spice"
        dut = self.fx.root / "design/netlist/opamp_core.spice"
        subprocess.run(["git", "init", "--quiet", "--template=", str(self.fx.root)], check=True)
        observed = self.fx.root / "submitted.json"
        for mode, suffix in (("nominal", ".nominal"), ("grid", "")):
            with self.subTest(mode=mode):
                req = self.fx.klt_dir / f"icmr{suffix}.request.json"
                for path in (req, deck, dut):
                    shutil.copyfile(Path(REPO) / path.relative_to(self.fx.root), path)
                expected = {str(p.relative_to(self.fx.root)): _sha256(p) for p in (req, deck, dut)}
                edits = {str(req): req.read_text() + "\n", str(deck): deck.read_text() + "* edited\n",
                         str(dut): dut.read_text().replace(XM2, XM2.replace("m=2", "m=1"))}

                self.fx.park(_nominal_envelope() if suffix else _grid_envelope())
                r = self.fx.invoke(mode, env={"STUB_UPDATE_INPUTS": json.dumps(edits),
                                              "STUB_READ_INPUTS": str(observed)})
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual({name: Path(name).read_text() for name in edits}, edits)
                self.assertEqual(json.loads(observed.read_text()), expected)
                self.assertEqual(self.fx.report(suffix)["provenance"]["request_sha256"],
                                 expected[str(req.relative_to(self.fx.root))])

    def test_failed_klt_sim_publishes_nothing(self):
        self.fx.park(_grid_envelope())
        r = self.fx.invoke("grid", env={"STUB_KLT_RC": "4"})
        self.assertEqual(r.returncode, 4)
        self.assertIn("klt sim exited 4", r.stderr)
        self.assertNotIn("wrote records/", r.stdout)
        self.assertEqual(self.fx.published(), [])
        self.assertEqual(self.fx.identity_lines(), ["preflight KLT_RUNNER_IDENTITY=1", "begin runner"])

    def test_envelope_failing_validation_publishes_nothing(self):
        env = _grid_envelope()
        del env["corners"][7]
        env["corner_count"] = 44
        self.fx.park(env)
        r = self.fx.invoke("grid")
        self.assertEqual(r.returncode, 4)
        self.assertIn("envelope failed validation", r.stderr)
        self.assertNotIn("wrote records/", r.stdout)
        self.assertEqual(self.fx.published(), [])

    def test_comparison_failure_is_published_and_exits_5(self):
        for mode, suffix, env, point in (("nominal", ".nominal", _nominal_envelope(), "mos_tt_27C_1.20V"),
                                         ("grid", "", _grid_envelope(), "mos_ss_125C_1.08V")):
            with self.subTest(mode=mode):
                shutil.rmtree(self.fx.records, ignore_errors=True)
                h = {r["point_id"]: r for r in T._rows()}[point]
                delta = 1.01 * T.C.tolerance("icmr_hi_v", float(h["icmr_hi_v"]))
                self.fx.park(_perturbed(env, point, "icmr_hi_v", delta))
                r = self.fx.invoke(mode)
                self.assertEqual(r.returncode, 5, r.stderr)
                self.assertEqual(self.fx.published(), [f"{RECORD}{suffix}.compare.json",
                                                       f"{RECORD}{suffix}.sim.json"])
                rep = self.fx.report(suffix)
                self.assertEqual(rep["status"], "disagree")
                self.assertTrue(any(s.startswith(f"{point} icmr_hi_v") for s in rep["out_of_tolerance"]), rep["out_of_tolerance"])


# The replica cards and their DUT devices, as committed: DR-0008's drawn
# form (test_replica_geometry.py spells the whole set out), and the lumped
# form they replaced: the same totals in one unit. A fixture.
XM1 = "XM1 d1 inn tail vss sg13_lv_nmos w=1.6u l=0.13u ng=1 m=2"
XM2 = "XM2 d2 inp tail vss sg13_lv_nmos w=1.6u l=0.13u ng=1 m=2"
XM5 = "XM5 tail ibias vss vss sg13_lv_nmos w=1.1u l=0.52u ng=1 m=2"
XMBIAS = "XMbias ibias ibias vss vss sg13_lv_nmos w=1.1u l=0.52u ng=1 m=2"
R_PAIR = "XMpairr pdn gpv psn 0 sg13_lv_nmos w=1.6u l=0.13u ng=1 m=2"
R_TAIL = "XM5r p5 rbx 0 0 sg13_lv_nmos w=1.1u l=0.52u ng=1 m=2"
R_BIAS = "XMbiasr rbx rbx 0 0 sg13_lv_nmos w=1.1u l=0.52u ng=1 m=2"
SERVO = "Bsv 0 vthp i = 1e8 * (2.4615384615e-6 - i(Vsn))"
LUMPED_PAIR, LUMPED_TAIL = "w=3.2u l=0.13u ng=1 m=1", "w=2.2u l=0.52u ng=1 m=1"
LUMPED = {XM1: XM1.replace("w=1.6u l=0.13u ng=1 m=2", LUMPED_PAIR),
          XM2: XM2.replace("w=1.6u l=0.13u ng=1 m=2", LUMPED_PAIR),
          XM5: XM5.replace("w=1.1u l=0.52u ng=1 m=2", LUMPED_TAIL),
          XMBIAS: XMBIAS.replace("w=1.1u l=0.52u ng=1 m=2", LUMPED_TAIL),
          R_PAIR: R_PAIR.replace("w=1.6u l=0.13u ng=1 m=2", LUMPED_PAIR),
          R_TAIL: R_TAIL.replace("w=1.1u l=0.52u ng=1 m=2", LUMPED_TAIL),
          R_BIAS: R_BIAS.replace("w=1.1u l=0.52u ng=1 m=2", LUMPED_TAIL)}


def _rewrite(path, *swaps):
    """Replace whole cards in a staged file; each (old, new) must match once."""
    text = Path(path).read_text()
    for old, new in swaps:
        if text.count(old) != 1:
            raise AssertionError(f"{text.count(old)} occurrences of {old!r} in {path}")
        text = text.replace(old, new)
    Path(path).write_text(text)


def _expected_calls(fx, mode, attach=None):
    """The helper calls run.sh must make for one mode, as (name, args) pairs."""
    suffix, points = (".nominal", "nominal") if mode == "nominal" else ("", "grid")
    stem = f"icmr{suffix}"
    req = str(fx.klt_dir / f"{stem}.request.json")
    out = str(fx.scratch / f"{stem}.sim.json")
    run = ["--backend", "local"] if mode == "nominal" else ["--backend", "batch"] + (["--attach", attach] if attach else [])
    command = f"stub-klt sim {stem}.request.json {' '.join(run)} --format json"
    prov = [f"command={command}", f"request_sha256={_sha256(req)}",
            f"identity_source={'host' if mode == 'nominal' else 'runner'}"]
    if mode == "grid":
        prov.append('remote={"job_id": "stub-job-7"}')
    return [
        ("begin", ["icmr", suffix]),
        ("run", [req, out, str(fx.scratch / f"{stem}.stderr"), *run,
                 "--outdir", str(fx.klt_dir / ".klt/sim")]),
        ("validate", [out, "--points", points]),
        ("complete", []),
        ("write", [out]),
        ("compare", ["--points", points, "--harness-csv", HARNESS_CSV]),
        *[("provenance", [p]) for p in prov],
    ]


def _shells():
    """[(bash binary, label)]: the host's shell, plus the Bash 3.2 binary
    SIM_TEST_BASH32 names when it is set."""
    shells = [("bash", "host bash")]
    if BASH32:
        shells.append((BASH32, "bash 3.2"))
    return shells


class CallOrder(unittest.TestCase):
    """run.sh over stubbed shared helpers: the calls themselves, on every shell
    the host offers. These pin the behavior the single pipeline preserved
    (mode table, call order, arguments, provenance) and, on Bash 3.2, that a
    grid run with no ICMR_KLT_ATTACH gets past run.sh's own argument building."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.fx = RunnerFixture(tmp.name, stub_helpers=True)

    def cases(self):
        return (([], "nominal", None),
                (["grid"], "grid", None),
                (["grid"], "grid", "job-42"),
                (["nominal"], "nominal", "job-42"))

    def test_modes_call_one_pipeline_in_the_same_order(self):
        for bash, label in _shells():
            for args, mode, attach in self.cases():
                with self.subTest(shell=label, args=args, attach=attach):
                    Path(self.fx.helper_log).unlink(missing_ok=True)
                    env = {"ICMR_KLT_ATTACH": attach} if attach else None
                    r = self.fx.invoke(*args, env=env, bash=bash)
                    self.assertEqual(r.returncode, 0, r.stderr)
                    self.assertNotIn("unbound variable", r.stderr)
                    self.assertEqual(self.fx.helper_calls(), _expected_calls(self.fx, mode, attach))

    @unittest.skipUnless(BASH32, "set SIM_TEST_BASH32 to a Bash 3.2 binary (e.g. the stock macOS /bin/bash)")
    def test_unset_attach_variable_on_bash_32(self):
        r = subprocess.run([BASH32, "--version"], check=False, capture_output=True, text=True, timeout=30)
        self.assertIn("GNU bash, version 3.2.", r.stdout, r.stdout)
        r = self.fx.invoke("grid", bash=BASH32)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("unbound variable", r.stderr)
        self.assertEqual(self.fx.helper_calls(), _expected_calls(self.fx, "grid"))


class ReplicaGeometryGate(unittest.TestCase):
    """run.sh holds the deck's replica cards to the DUT before it begins a
    record or calls klt (issue #691), on the CallOrder fixture: a refusal
    reaches no helper at all, so no record id is reserved and nothing is
    submitted."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.fx = RunnerFixture(tmp.name, stub_helpers=True)
        self.fx.park(_grid_envelope())
        self.dut = self.fx.root / "design/netlist/opamp_core.spice"
        self.deck = self.fx.klt_dir / "tb_cmr.body.spice"

    def submit(self, mode="nominal"):
        """Invoke the mode over a fresh helper log."""
        Path(self.fx.helper_log).unlink(missing_ok=True)
        return self.fx.invoke(mode)

    def assertSubmitted(self, r, mode):
        """The gate passed: the run reached the helpers, through its one
        `klt_run_request`, in the order CallOrder pins."""
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.fx.helper_calls(), _expected_calls(self.fx, mode))

    def assertStopped(self, r, *needles):
        """The gate refused: exit 3, each difference named and located at
        its card in the staged deck, and no helper reached -- so no record
        begun, no request run."""
        self.assertEqual(r.returncode, 3, r.stderr)
        for needle in needles:
            self.assertIn(f"replica_geometry.py: {needle}", r.stderr)
        located = [ln for ln in r.stderr.splitlines() if ln.startswith("replica_geometry.py: ")]
        self.assertEqual(len(located), len(needles), r.stderr)
        for line in located:
            self.assertRegex(line, rf"\({re.escape(str(self.deck.relative_to(self.fx.root)))}:\d+\)$")
        self.assertIn("run.sh: update the replica cards in tb_cmr.body.spice", r.stderr)
        self.assertIn("Nothing was submitted.", r.stderr)
        self.assertFalse(self.fx.helper_log.exists(), r.stderr)
        self.assertEqual(self.fx.published(), [], r.stderr)

    def test_committed_geometry_reaches_the_pipeline_in_both_modes(self):
        for mode in ("nominal", "grid"):
            with self.subTest(mode=mode):
                self.assertSubmitted(self.submit(mode), mode)

    def test_dut_multiplicity_alone_stops_both_modes(self):
        # One multiplicity changed on the DUT alone: XM2 m=2 -> m=1, the
        # deck left as shipped. The nominal point runs on the local backend
        # and is stopped too: it simulates the same stale replica.
        _rewrite(self.dut, (XM2, XM2.replace("m=2", "m=1")))
        for mode in ("nominal", "grid"):
            with self.subTest(mode=mode):
                self.assertStopped(self.submit(mode), "XM2 m: DUT m=1, replica XMpairr m=2")

    def test_params_marker_preserves_the_called_model_in_both_modes(self):
        _rewrite(self.dut, (XM1, XM1.replace(" w=", " PARAMS: w=")),
                 (XM2, XM2.replace(" w=", " params: w=")))
        _rewrite(self.deck, (R_PAIR, R_PAIR.replace(" w=", " Params: w=")))
        for mode in ("nominal", "grid"):
            self.assertSubmitted(self.submit(mode), mode)
        _rewrite(self.dut, ("sg13_lv_nmos params:", "sg13_lv_pmos params:"))
        for mode in ("nominal", "grid"):
            self.assertStopped(self.submit(mode), "XM2 model: DUT sg13_lv_pmos, replica XMpairr sg13_lv_nmos")

    def test_spaced_multiplicity_stops_both_modes(self):
        _rewrite(self.dut, (XM2, XM2.replace("m=2", "m = 1")))
        for mode in ("nominal", "grid"):
            with self.subTest(mode=mode):
                self.assertStopped(self.submit(mode), "XM2 m: DUT m=1, replica XMpairr m=2")

    def test_commented_multiplicity_stops_both_modes(self):
        _rewrite(self.dut, (XM2, XM2.replace("m=2", "m=1 ; was m=2")))
        for mode in ("nominal", "grid"):
            with self.subTest(mode=mode):
                self.assertStopped(self.submit(mode), "XM2 m: DUT m=1, replica XMpairr m=2")

    def test_an_include_of_a_different_dut_stops_both_modes(self):
        other = self.dut.with_name("other.spice")
        shutil.copyfile(self.dut, other)
        _rewrite(other, (XM2, XM2.replace("m=2", "m=1")))
        _rewrite(self.deck, (".include ../../../design/netlist/opamp_core.spice",
                             ".include ../../../design/netlist/other.spice"))
        for mode in ("nominal", "grid"):
            with self.subTest(mode=mode):
                r = self.submit(mode)
                self.assertEqual(r.returncode, 3, r.stderr)
                self.assertIn("other.spice", r.stderr)
                self.assertIn("opamp_core.spice", r.stderr)
                self.assertIn("Nothing was submitted.", r.stderr)
                self.assertFalse(self.fx.helper_log.exists(), r.stderr)
                self.assertEqual(self.fx.published(), [], r.stderr)

    def test_request_cannot_reference_a_live_deck_outside_the_snapshot(self):
        req = self.fx.klt_dir / "icmr.request.json"
        data = json.loads(req.read_text())
        data["netlist"] = str(self.deck)
        req.write_text(json.dumps(data))
        r = self.submit("grid")
        self.assertEqual(r.returncode, 3, r.stderr)
        self.assertIn("input must resolve inside the private snapshot", r.stderr)
        self.assertFalse(self.fx.helper_log.exists())
        self.assertEqual(self.fx.published(), [])

    def test_tail_replica_finger_count_alone_stops_the_grid(self):
        _rewrite(self.deck, (R_TAIL, R_TAIL.replace("ng=1", "ng=2")))
        self.assertStopped(self.submit("grid"), "XM5 ng: DUT ng=1, replica XM5r ng=2")

    def test_bias_replica_model_alone_stops_the_nominal_point(self):
        _rewrite(self.deck, (R_BIAS, R_BIAS.replace("sg13_lv_nmos", "sg13_lv_pmos")))
        self.assertStopped(self.submit(), "XMbias model: DUT sg13_lv_nmos, replica XMbiasr sg13_lv_pmos")

    def test_one_side_left_on_the_lumped_cards_stops_the_grid(self):
        # A DUT put back on the lumped cards while the deck stays drawn:
        # every card the change touches is named, each with the value to
        # copy. The mirror image of the redraw this bench has already
        # followed once.
        _rewrite(self.dut, *((c, LUMPED[c]) for c in (XM1, XM2, XM5, XMBIAS)))
        self.assertStopped(self.submit("grid"),
                           "XM1 w: DUT w=3.2u, replica XMpairr w=1.6u",
                           "XM1 m: DUT m=1, replica XMpairr m=2",
                           "XM2 w: DUT w=3.2u, replica XMpairr w=1.6u",
                           "XM2 m: DUT m=1, replica XMpairr m=2",
                           "XM5 w: DUT w=2.2u, replica XM5r w=1.1u",
                           "XM5 m: DUT m=1, replica XM5r m=2",
                           "XMbias w: DUT w=2.2u, replica XMbiasr w=1.1u",
                           "XMbias m: DUT m=1, replica XMbiasr m=2")

    def test_a_resized_pair_with_the_shipped_servo_current_is_not_submitted(self):
        # The cards follow the DUT, the Bsv literal does not: the replica
        # would be driven at the old pair's threshold.
        _rewrite(self.dut, *((c, c.replace("w=1.6u", "w=4u")) for c in (XM1, XM2)))
        _rewrite(self.deck, (R_PAIR, R_PAIR.replace("w=1.6u", "w=4u")))
        self.assertStopped(self.submit("grid"), "Bsv: servo current 2.4615384615e-6 A, but 100 nA * m*W/L at XM1 "
                           "(w=4u l=0.13u m=2)")

    def test_a_card_the_guard_cannot_find_stops_the_grid_too(self):
        # Not a match, and not a geometry difference either: stopped with
        # the reason, without the "update the cards" instruction.
        _rewrite(self.deck, (R_TAIL, "* " + R_TAIL))
        r = self.submit("grid")
        self.assertEqual(r.returncode, 3, r.stderr)
        self.assertIn(f"replica_geometry.py: XM5r: no card in {self.deck.relative_to(self.fx.root)}", r.stderr)
        self.assertIn("could not be compared", r.stderr)
        self.assertIn("Nothing was submitted.", r.stderr)
        self.assertNotIn("update the replica cards", r.stderr)
        self.assertFalse(self.fx.helper_log.exists(), r.stderr)

    def test_matching_lumped_geometry_is_submitted_with_the_shipped_servo(self):
        # One 3.2 um unit is the 2 x 1.6 um it replaces: the servo literal
        # stays put.
        _rewrite(self.dut, *((c, LUMPED[c]) for c in (XM1, XM2, XM5, XMBIAS)))
        _rewrite(self.deck, *((c, LUMPED[c]) for c in (R_PAIR, R_TAIL, R_BIAS)))
        for mode in ("nominal", "grid"):
            with self.subTest(mode=mode):
                self.assertSubmitted(self.submit(mode), mode)

    def test_a_resized_pair_with_an_updated_servo_current_is_submitted(self):
        _rewrite(self.dut, *((c, c.replace("w=1.6u", "w=4u")) for c in (XM1, XM2)))
        _rewrite(self.deck, (R_PAIR, R_PAIR.replace("w=1.6u", "w=4u")),
                 (SERVO, SERVO.replace("2.4615384615e-6", repr(100e-9 * (2 * 4 / 0.13)))))
        self.assertSubmitted(self.submit("grid"), "grid")


if __name__ == "__main__":
    unittest.main()
