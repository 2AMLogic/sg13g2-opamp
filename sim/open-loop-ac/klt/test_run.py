#!/usr/bin/env python3
"""Offline controls for klt/run.sh, the open-loop AC `klt sim` runner (issue #761).

    python3 -m unittest discover -s sim/open-loop-ac/klt -p 'test_*.py'

The real run.sh is driven in a throwaway repo tree with no PDK, ngspice or
klt binary: the requests, the bench body, the comparator and the shared
wrappers are the checked-out files; `klt`, sim/env.sh and sim/preflight.sh
are stubs; the two synthetic envelopes are test_compare's, each carrying the
netlist closure klt records; and the baseline record with its snapshot are
the committed ones run.sh pins.

What is pinned is the exit status and the closing message per netlist
identity. The baseline is a control for its own design netlist only, so
envelopes of another netlist are not compared (exit 0, with a note that says
so -- never "within tolerance"), envelopes of its own netlist are compared
as before (0 when they agree, 5 when they do not), and an identity that
cannot be read is refused (5, no comparison published).
"""

from __future__ import annotations

import json
import os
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
BENCH = "sim/open-loop-ac"
KLT = f"{BENCH}/klt"
PINNED_ID = "20261015-103057-895d555"
PINNED_SNAPSHOT = f"{BENCH}/netlist-snapshots/{PINNED_ID}/opamp_core.spice"
RECORD = "20260101-000000-abc1234"
ENVELOPES = (f"{RECORD}.ac.sim.json", f"{RECORD}.compare.json", f"{RECORD}.op.sim.json")

# `--version` answers klt_check_client; a `sim` invocation is logged and
# replays the envelope parked for the request it names (STUB_KLT_ENVELOPES:
# {request file name: envelope path}), or exits STUB_KLT_RC, as a run that
# produced no gradable envelope would.
STUB_KLT = r"""#!/usr/bin/env python3
import json
import os
import sys
from pathlib import Path

if sys.argv[1] == "--version":
    print("stub-klt 0.10.0")
    sys.exit(0)
if sys.argv[1] != "sim":
    sys.exit(f"stub klt: unexpected invocation: {sys.argv[1:]}")
with open(os.environ["STUB_KLT_LOG"], "a") as log:
    print(json.dumps(sys.argv[1:]), file=log)
rc = int(os.environ.get("STUB_KLT_RC", "0"))
if rc:
    print(f"stub klt: simulated klt sim exit {rc}", file=sys.stderr)
    sys.exit(rc)
parked = json.loads(Path(os.environ["STUB_KLT_ENVELOPES"]).read_text())
sys.stdout.buffer.write(Path(parked[Path(sys.argv[2]).name]).read_bytes())
"""

# Stand-ins for sim/env.sh (sourced on the default batch path) and
# sim/preflight.sh (a local backend): no checks, only the PDK variables the
# comparison's provenance reads.
STUB_ENV = """#!/usr/bin/env bash
PDK="${PDK:-ihp-sg13g2}"
PDK_ROOT="${PDK_ROOT:-/nonexistent-pdk-root}"
"""
STUB_PREFLIGHT = """#!/usr/bin/env bash
sg13g2_preflight_require_netlist() { :; }
PDK="${PDK:-ihp-sg13g2}"
PDK_ROOT="${PDK_ROOT:-/nonexistent-pdk-root}"
NGSPICE_VERSION="${NGSPICE_VERSION:-stub-ngspice}"
"""


class RunnerFixture:
    """A throwaway repo tree driving the real sim/open-loop-ac/klt/run.sh
    over the real shared record pipeline (sim/tools/klt_run_common.sh)."""

    COPIES = (
        f"{KLT}/run.sh",
        f"{KLT}/compare.py",
        f"{KLT}/openloop_ac.request.json",
        f"{KLT}/openloop_op.request.json",
        f"{KLT}/tb_openloop_ac.body.spice",
        f"{BENCH}/records/{PINNED_ID}.csv",
        PINNED_SNAPSHOT,
        "sim/tools/klt_run_common.sh",
        "sim/tools/klt_backend.sh",
        "sim/tools/klt_envelope.py",
        "sim/record-paths.sh",
    )

    def __init__(self, root):
        self.root = Path(root)
        for rel in self.COPIES:
            dst = self.root / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(os.path.join(REPO, rel), dst)
        (self.root / "sim" / "env.sh").write_text(STUB_ENV)
        (self.root / "sim" / "preflight.sh").write_text(STUB_PREFLIGHT)
        self.klt_dir = self.root / KLT
        self.records = self.klt_dir / "records"
        self.run_sh = self.klt_dir / "run.sh"
        self.snapshot = self.root / PINNED_SNAPSHOT
        self.envelopes = self.root / "stub.envelopes.json"
        self.log = self.root / "klt-sim-calls.log"
        self.tmp = self.root / "tmp"
        self.tmp.mkdir()
        self.klt = self.root / "klt"
        self.klt.write_text(STUB_KLT)
        self.klt.chmod(0o755)

    def park(self, ac_env, op_env):
        """The envelopes `klt sim` replays: one per request."""
        paths = {}
        for kind, env in (("ac", ac_env), ("op", op_env)):
            path = self.root / f"stub.{kind}.sim.json"
            with open(path, "w") as f:
                json.dump(env, f)
            paths[f"openloop_{kind}.request.json"] = str(path)
        self.envelopes.write_text(json.dumps(paths))

    def invoke(self, *args, env=None):
        e = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"),
             "KLT": str(self.klt),
             "STUB_KLT_LOG": str(self.log),
             "STUB_KLT_ENVELOPES": str(self.envelopes),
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
        return subprocess.run(["bash", "-c", wrapper, "bash", *args], check=False, cwd=str(self.root), env=e,
                              capture_output=True, text=True, timeout=120)

    def sim_calls(self):
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def published(self):
        return sorted(p.name for p in self.records.iterdir()) if self.records.exists() else []

    def report(self):
        with open(self.records / f"{RECORD}.compare.json") as f:
            return json.load(f)


def _without_closure(env):
    env.pop("environment")
    return env


def _remote(worker_dut_sha256):
    """Batch job metadata as a runner that attests its netlists records it."""
    return {"job_id": "klt-sim-test", "netlist_closure_verified_by": "worker",
            "runner_netlist_closure": [{"sha256": "b" * 64}, {"sha256": worker_dut_sha256}]}


class Pipeline(unittest.TestCase):
    """run.sh over the real shared helpers: one record pipeline per netlist identity."""

    def fixture(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        return RunnerFixture(tmp.name)

    def assert_two_requests_and_envelopes_written(self, fx, r):
        self.assertEqual([c[1] for c in fx.sim_calls()],
                         [str(fx.klt_dir / "openloop_ac.request.json"), str(fx.klt_dir / "openloop_op.request.json")])
        self.assertIn(f"run.sh: wrote records/{RECORD}.ac.sim.json", r.stdout)
        self.assertIn(f"run.sh: wrote records/{RECORD}.op.sim.json", r.stdout)

    def test_baseline_of_another_netlist_is_not_compared_and_exits_0(self):
        # The envelopes carry numbers that differ from the pinned record at
        # every corner, on a netlist that is not the record's: nothing is
        # joined, and the run is a success, not a disagreement to explain.
        fx = self.fixture()
        fx.park(*T.floating_inn_envs(T.OTHER_DUT_SHA256))
        r = fx.invoke()
        self.assert_two_requests_and_envelopes_written(fx, r)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(fx.published(), list(ENVELOPES))
        self.assertIn(f"run.sh: wrote records/{RECORD}.compare.json (NOT compared with baseline {PINNED_ID}, "
                      "a record of another design netlist", r.stdout)
        self.assertNotIn("within tolerance", r.stdout)
        self.assertIn(f"NOT COMPARED: ", r.stdout)
        self.assertIn(f"(baseline {PINNED_SNAPSHOT} sha256 {T.PINNED_DUT_SHA256}", r.stdout)
        rep = fx.report()
        self.assertEqual((rep["status"], rep["points_compared"]), ("not_compared", 0))
        self.assertEqual((rep["points"], rep["out_of_tolerance"], rep["bound_verdict_disagreements"]), ([], [], []))
        self.assertEqual(rep["provenance"]["baseline_record"], PINNED_ID)
        nc, = rep["not_compared"]
        self.assertEqual((nc["baseline"]["netlist"], nc["baseline"]["sha256"]), (PINNED_SNAPSHOT, T.PINNED_DUT_SHA256))
        self.assertEqual((nc["simulated"]["netlist"], nc["simulated"]["sha256"]), (T.DUT, T.OTHER_DUT_SHA256))
        # The rows are the run's own, as klt sim graded them -- the floating-inn
        # numbers' Av0 miss (37.7812 dB against 37.8 dB) included, unrounded by any comparison.
        tool = rep["rows"]["open_loop_dc_gain"]["tool"]
        self.assertEqual((tool["status"], tool["worst_case"]["corner_id"]),
                         ("fail", "mos_fs/vdd=1.080_vinp=0.540V/125C"))

    def test_same_netlist_disagreement_is_published_and_exits_5(self):
        # The same numbers on the baseline's own netlist: the join runs, and
        # a real disagreement is still reported and still fails the run.
        fx = self.fixture()
        fx.park(*T.floating_inn_envs(T.PINNED_DUT_SHA256))
        r = fx.invoke()
        self.assert_two_requests_and_envelopes_written(fx, r)
        self.assertEqual(r.returncode, 5, r.stderr)
        self.assertEqual(fx.published(), list(ENVELOPES))
        self.assertIn("OUT OF TOLERANCE points listed above", r.stderr)
        self.assertNotIn("NOT compared", r.stdout)
        self.assertNotIn("NOT COMPARED:", r.stdout)
        rep = fx.report()
        self.assertEqual((rep["status"], rep["points_compared"]), ("disagree", 45))
        self.assertTrue(any(" av0_db:" in s for s in rep["out_of_tolerance"]))

    def test_same_netlist_agreement_exits_0_within_tolerance(self):
        fx = self.fixture()
        fx.park(*T.pinned_envs())
        r = fx.invoke()
        self.assert_two_requests_and_envelopes_written(fx, r)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(fx.published(), list(ENVELOPES))
        self.assertIn(f"run.sh: wrote records/{RECORD}.compare.json (all points within tolerance)", r.stdout)
        self.assertNotIn("NOT COMPARED:", r.stdout)
        rep = fx.report()
        self.assertEqual((rep["status"], rep["points_compared"], rep["out_of_tolerance"]), ("agree", 45, []))

    def test_unestablished_identity_exits_5_and_publishes_no_comparison(self):
        # An identity that cannot be read is not "another circuit": the
        # envelopes are published, no comparison is, and the run fails.
        def missing_snapshot(fx):
            fx.park(*T.floating_inn_envs(T.OTHER_DUT_SHA256))
            fx.snapshot.unlink()

        def no_closure(fx):
            fx.park(*map(_without_closure, T.floating_inn_envs()))

        def two_duts(fx):
            fx.park(T.floating_inn_envs(T.OTHER_DUT_SHA256)[0], T.floating_inn_envs(T.PINNED_DUT_SHA256)[1])

        cases = {
            "missing baseline snapshot": missing_snapshot,
            "envelope without a netlist closure": no_closure,
            "AC and OP envelopes of two DUTs": two_duts,
        }
        for name, arrange in cases.items():
            with self.subTest(name):
                fx = self.fixture()
                arrange(fx)
                r = fx.invoke()
                self.assert_two_requests_and_envelopes_written(fx, r)
                self.assertEqual(r.returncode, 5, r.stderr)
                self.assertIn("run.sh: compare.py could not join the records (exit 2); the envelope is written, "
                              "the comparison is not.", r.stderr)
                self.assertNotIn("NOT compared", r.stdout)
                self.assertNotIn("NOT COMPARED:", r.stdout)
                self.assertNotIn("within tolerance", r.stdout)
                self.assertEqual(fx.published(), [ENVELOPES[0], ENVELOPES[2]])

    def test_unusable_inputs_exit_2_and_never_claim_a_comparison(self):
        # Judge findings on #762: each is an input error of the comparison, on
        # the different-netlist path as much as on the join.
        def worker_disagrees(fx):
            envs = T.floating_inn_envs(T.OTHER_DUT_SHA256)
            for env in envs:
                env["environment"]["remote"] = _remote(T.PINNED_DUT_SHA256)
            fx.park(*envs)

        def no_rollup(fx):
            envs = T.floating_inn_envs(T.OTHER_DUT_SHA256)
            for env in envs:
                del env["measurements"]
            fx.park(*envs)

        def string_environment(fx):
            envs = T.floating_inn_envs(T.OTHER_DUT_SHA256)
            for env in envs:
                env["environment"] = "batch"
            fx.park(*envs)

        def missing_csv(fx):
            fx.park(*T.floating_inn_envs(T.OTHER_DUT_SHA256))
            (fx.root / BENCH / "records" / f"{PINNED_ID}.csv").unlink()

        def swapped_closure_paths(fx):
            # The worker still names the pinned DUT; only the client's labels move.
            envs = T.floating_inn_envs(T.PINNED_DUT_SHA256)
            for env in envs:
                bench, dut = env["environment"]["netlist_closure"]
                bench["path"], dut["path"] = dut["path"], bench["path"]
                env["environment"]["remote"] = _remote(T.PINNED_DUT_SHA256)
            fx.park(*envs)

        def edit_gain_rollup(**fields):
            def arrange(fx):
                ac, op = T.floating_inn_envs(T.OTHER_DUT_SHA256)
                next(m for m in ac["measurements"] if m["name"] == "av0_db").update(fields)
                fx.park(ac, op)
            return arrange

        cases = {
            "worker simulated another DUT": (worker_disagrees, "runner_netlist_closure"),
            "client closure labels swapped": (swapped_closure_paths, "runner_netlist_closure"),
            "row graded without a limit": (edit_gain_rollup(limits=None, status="pass"), "graded against limits"),
            "row graded against a looser limit": (edit_gain_rollup(limits={"min": 30.0}), "graded against limits"),
            "worst case is a string": (edit_gain_rollup(worst_case="unknown"), "unusable worst_case"),
            "no measurement rollup": (no_rollup, "no pass/fail grade"),
            "environment is a string": (string_environment, "no environment block"),
            "baseline CSV is missing": (missing_csv, "unreadable harness CSV"),
        }
        for name, (arrange, message) in cases.items():
            with self.subTest(name):
                fx = self.fixture()
                arrange(fx)
                r = fx.invoke()
                self.assertEqual(r.returncode, 5, r.stderr)
                self.assertIn(message, r.stderr)
                self.assertIn("could not join the records (exit 2)", r.stderr)
                self.assertNotIn("Traceback", r.stderr)
                self.assertEqual(fx.published(), [ENVELOPES[0], ENVELOPES[2]])

    def test_agreeing_worker_digests_are_accepted(self):
        fx = self.fixture()
        envs = T.floating_inn_envs(T.OTHER_DUT_SHA256)
        for env in envs:
            env["environment"]["remote"] = _remote(T.OTHER_DUT_SHA256)
        fx.park(*envs)
        r = fx.invoke()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(fx.report()["status"], "not_compared")

    def test_local_backend_selects_the_same_behaviour(self):
        # OPENLOOP_KLT_BACKEND=local takes the preflight branch; the identity
        # question and its answers are the backend's neither way.
        fx = self.fixture()
        fx.park(*T.floating_inn_envs(T.OTHER_DUT_SHA256))
        r = fx.invoke(env={"OPENLOOP_KLT_BACKEND": "local"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual([c[c.index("--backend") + 1] for c in fx.sim_calls()], ["local", "local"])
        self.assertIn("(NOT compared with baseline", r.stdout)


if __name__ == "__main__":
    unittest.main()
