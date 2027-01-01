"""Offline controls for the record reservation in sim/tools/klt_run_common.sh.

Issue #171: klt_begin_record must claim the record destinations (sim +
compare, honoring RECORD_SUFFIX) atomically BEFORE klt is invoked, and
envelope / comparison publication must never replace an existing file. This
is the klt-wrapper counterpart of the #140 reservation tested in
test_record_paths.py (same primitive: sg13g2_exclusive_mkdir). The #209
identity lifecycle is stubbed here and tested in test_env_drift_lifecycle.py.

Every test builds a throwaway repo tree in a TemporaryDirectory and drives the
real klt_run_common.sh from bash, with a stub `klt` and a stub compare.py.
`date` and `git` are shadowed by bash functions to force an identical
timestamp and commit. No PDK, ngspice, OSDI build or klt is needed.

The record-extension and compare-argument overrides (#658) and the shared
backend-flag assembly the bench runners call (#682) also run under a Bash 3.2
binary when SIM_TEST_BASH32 names one (the stock macOS /bin/bash, where
`set -u` treats an empty array expansion as an unbound variable).
"""
import json
import multiprocessing
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parent
COMMON = TOOLS_DIR / "klt_run_common.sh"

TS = "20260101-000000"
SHA = "abc1234"
RID = f"{TS}-{SHA}"
BASH32 = os.environ.get("SIM_TEST_BASH32", "")

STUB_KLT = r"""#!/usr/bin/env bash
if [[ "$1" == "--version" ]]; then echo "stub-klt 0"; exit 0; fi
echo "$$" >> "${STUB_KLT_LOG}"
echo "{\"from\": \"${TAG}\"}"
exit "${STUB_KLT_RC:-0}"
"""

# Stub compare.py: `validate` returns STUB_VALIDATE_RC; `compare` writes a
# report to --json-out (as the real one does, truncating) and returns
# STUB_COMPARE_RC.
STUB_COMPARE = r"""import os, sys
if sys.argv[1] == "validate":
    sys.exit(int(os.environ.get("STUB_VALIDATE_RC", "0")))
out = sys.argv[sys.argv.index("--json-out") + 1]
if os.environ.get("STUB_COMPARE_RC", "0") != "9":
    with open(out, "w") as f:
        f.write('{"compare": "%s"}' % os.environ["TAG"])
sys.exit(int(os.environ.get("STUB_COMPARE_RC", "0")))
"""

# Issue #484: the argument tests need to see the `klt sim` argv with
# argument boundaries intact, so this stub appends one argument per line to
# STUB_KLT_ARGV_LOG (the reservation stub above logs only PIDs, and its
# tests count tokens in that log).
STUB_KLT_ARGV = r"""#!/usr/bin/env bash
if [[ "$1" == "--version" ]]; then echo "stub-klt 0"; exit 0; fi
printf '%s\n' "$@" >> "${STUB_KLT_ARGV_LOG}"
echo "{}"
exit "${STUB_KLT_RC:-0}"
"""

# Issue #658: compare.py that also logs its argv, one argument per line, to
# STUB_COMPARE_ARGV_LOG, so a test can tell the wrapper's default
# `--envelope records/<id>.sim.json` from a bench's own compare arguments.
STUB_COMPARE_ARGV = r"""import os, sys
if sys.argv[1] == "validate":
    sys.exit(int(os.environ.get("STUB_VALIDATE_RC", "0")))
with open(os.environ["STUB_COMPARE_ARGV_LOG"], "w") as f:
    f.write("\n".join(sys.argv[1:]) + "\n")
out = sys.argv[sys.argv.index("--json-out") + 1]
if os.environ.get("STUB_COMPARE_RC", "0") != "9":
    with open(out, "w") as f:
        f.write('{"compare": "%s"}' % os.environ["TAG"])
sys.exit(int(os.environ.get("STUB_COMPARE_RC", "0")))
"""

# Drives only klt_check_client + klt_run_request (no record lifecycle, no
# reservation): $1 = request json path, further args forward verbatim.
DRIVER_RUN = r"""
set -euo pipefail
source "${COMMON}"
KLT="${STUB_KLT}"
klt_check_client
run_dir="$(mktemp -d)"
klt_run_request "$1" "${run_dir}/x.sim.json" "${run_dir}/x.stderr" "${@:2}"
"""

# Issue #682: drives klt_run_request_with_backend, the shared front the six
# bench runners call, through the real klt_run_request. $1 is the bench's
# expanded override (possibly empty), $2 the request json path, and further
# arguments forward verbatim.
DRIVER_RUN_BACKEND = r"""
set -euo pipefail
source "${COMMON}"
KLT="${STUB_KLT}"
klt_check_client
run_dir="$(mktemp -d)"
klt_run_request_with_backend "$1" "$2" "${run_dir}/x.sim.json" "${run_dir}/x.stderr" "${@:3}"
"""

# Mimics a bench run.sh: reserve, run klt, gate, publish, compare.
DRIVER = r"""
set -euo pipefail
SCRIPT_DIR="$1"; REPO_ROOT="$2"; SUFFIX="${3:-}"
SIM_DIR="${REPO_ROOT}/sim"
date() { echo "${FAKE_TS}"; }
git() { echo "${FAKE_SHA}"; }
export NGSPICE_VERSION=stub PDK=pdk PDK_ROOT="${REPO_ROOT}/nopdk"
# shellcheck source=/dev/null
source "${COMMON}"
# #488/#525: capture the reserving claim's own exit status and the reservation
# path's stat without touching klt_begin_record: a test-only wrapper that
# delegates to the real sg13g2_exclusive_mkdir and, for .reserve- paths only,
# records the literal rc plus `stat -c '%h %i'` taken immediately after the
# call. It returns the real rc, so owner/loser branching is unchanged.
eval "_real_$(declare -f sg13g2_exclusive_mkdir)"
sg13g2_exclusive_mkdir() {
  _real_sg13g2_exclusive_mkdir "$@"
  local rc=$?
  if [[ "$*" == *.reserve-* ]]; then
    RESERVE_MKDIR_RC="${rc}"
    RESERVE_MKDIR_STAT="$(stat -c '%h %i' "$@" 2>/dev/null || echo stat-failed)"
  fi
  return "${rc}"
}
# preflight.sh (not sourced here: it needs a PDK) provides the identity
# lifecycle klt_begin_record / klt_write_envelope call (issues #191, #209).
# Stub it here; the real sim/env-identity.sh is driven against a fake PDK
# install by test_env_drift_lifecycle.py, env_identity.py by its own tests.
sg13g2_env_identity_begin() { printf '{"stub": "%s"}\\n' "$1" > "$2"; }
sg13g2_env_identity_finalize() {
  [[ -e "$3" ]] || sg13g2_publish_noclobber "$2" "$3" || exit 4
}
KLT="${STUB_KLT}"
klt_check_client
klt_begin_record stub "${SUFFIX}"
ino_ctime="$(stat -c '%i %z' "${KLT_RESERVATION}" 2>/dev/null || echo stat-failed)"
# #488: mkdir_rc/mkdir_stat come from the wrapper above: two owners both
# rc=0 on one inode is a mkdir(2) atomicity failure on the runner; a nonzero
# rc on this owner branch is a shell success-test bug in klt_begin_record.
echo "BEGUN ${RECORD_ID} pid=$$ t=${EPOCHREALTIME:-0} reserve=${KLT_RESERVATION} mkdir_rc=${RESERVE_MKDIR_RC:-unrecorded} mkdir_stat=${RESERVE_MKDIR_STAT:-unrecorded} inode_ctime=${ino_ctime}"
if [[ -n "${HOLD:-}" ]]; then
  while [[ ! -e "${HOLD}" ]]; do sleep 0.005; done
fi
out="${SCRATCH}/x.sim.json"
klt_run_request req.json "${out}" "${SCRATCH}/x.stderr"
klt_validate_envelope "${out}"
klt_require_complete
klt_write_envelope "${out}"
klt_compare_and_finish
"""


class Fixture:
    def __init__(self, root):
        self.root = Path(root)
        self.bench = self.root / "sim" / "bench" / "klt"
        (self.bench / "records").mkdir(parents=True)
        (self.bench / "compare.py").write_text(STUB_COMPARE)
        self.klt = self.root / "klt"
        self.klt.write_text(STUB_KLT)
        self.klt.chmod(0o755)
        self.driver = self.root / "driver.sh"
        self.driver.write_text(DRIVER)
        self.log = self.root / "klt.log"
        self.tmp = self.root / "tmp"
        self.tmp.mkdir()

    @property
    def records(self):
        return self.bench / "records"

    def env(self, **extra):
        env = dict(os.environ)
        # A dispatch worker exports KLT_SIM_BACKEND=batch (the klt_resolve_backend
        # env tier, #428); a control that does not name it must not inherit it.
        env.pop("KLT_SIM_BACKEND", None)
        env.update(FAKE_TS=TS, FAKE_SHA=SHA, COMMON=str(COMMON),
                   STUB_KLT=str(self.klt), STUB_KLT_LOG=str(self.log),
                   TMPDIR=str(self.tmp), TAG="x")
        env.update(extra)
        return env

    def argv(self, suffix="", bash="bash"):
        return [bash, str(self.driver), str(self.bench), str(self.root),
                suffix]

    def run(self, suffix="", bash="bash", **env):
        return subprocess.run(self.argv(suffix, bash), env=self.env(**env),
                              capture_output=True, text=True, timeout=60)

    def klt_calls(self):
        return len(self.log.read_text().split()) if self.log.exists() else 0

    def snapshot(self):
        return {str(p.relative_to(self.records)): (p.read_bytes()
                if p.is_file() else None)
                for p in sorted(self.records.rglob("*"))}


class Reservation(unittest.TestCase):
    def test_first_run_publishes_and_releases(self):
        with tempfile.TemporaryDirectory() as d:
            fx = Fixture(d)
            r = fx.run(TAG="first")
            self.assertEqual(r.returncode, 0, r.stderr)
            snap = fx.snapshot()
            self.assertEqual(sorted(snap),
                             [f"{RID}.compare.json", f"{RID}.env.json", f"{RID}.sim.json"])
            self.assertEqual(snap[f"{RID}.sim.json"], b'{"from": "first"}\n')
            self.assertEqual(list(fx.tmp.iterdir()), [])

    @staticmethod
    def _mkdir_racer(target, barrier, conn):
        """Child body: wait at the barrier, os.mkdir once, report the outcome
        ("won" / "exists" / "error: ...") over the pipe. Module-level-free so
        it runs under the fork start method."""
        try:
            barrier.wait(timeout=30)
            try:
                os.mkdir(target)
                out = "won"
            except FileExistsError:
                out = "exists"
        except BaseException as e:
            out = f"error: {e!r}"
        try:
            conn.send(out)
        finally:
            conn.close()

    @staticmethod
    def _os_mkdir_race_control(procs=6, trials=50):
        """#515: no-shell control for the double-owner flake. Race `procs`
        independent processes (as the six shell children are) on os.mkdir
        (the mkdir(2) syscall, no shell, no mkdir binary) against a fresh
        path in the same TMPDIR, `trials` times, and report the worst
        per-trial success count. >1 means the filesystem or kernel breaks
        mkdir atomicity. Exactly 1 with two shell children printing BEGUN
        means the claim primitive was not the failing layer: since #526
        the reservation goes through Python's os.mkdir
        (sg13g2_exclusive_mkdir) and the external mkdir binary takes no
        part in the claim. Investigate the reservation helper, its
        caller and the test harness next. The count is reported only
        when every worker recorded success or EEXIST; any other outcome
        (startup failure, barrier abort, unexpected errno) is reported as
        inconclusive. Runs only inside a private TemporaryDirectory, never
        against records/."""
        started = []
        try:
            ctx = multiprocessing.get_context("fork")
            worst = 0
            problems = []
            with tempfile.TemporaryDirectory() as d:
                for n in range(trials):
                    target = os.path.join(d, f".reserve-{n}")
                    barrier = ctx.Barrier(procs)
                    started = []
                    pipes = []
                    try:
                        for _ in range(procs):
                            rx, tx = ctx.Pipe(duplex=False)
                            w = ctx.Process(target=Reservation._mkdir_racer,
                                            args=(target, barrier, tx))
                            w.start()
                            tx.close()
                            started.append(w)
                            pipes.append(rx)
                    except BaseException as e:
                        # Partial startup: release the workers already at the
                        # barrier, then reap every one that started.
                        barrier.abort()
                        problems.append(f"trial {n}: startup failed: {e!r}")
                    outs = []
                    for w, rx in zip(started, pipes):
                        try:
                            outs.append(rx.recv() if rx.poll(40)
                                        else "error: no result")
                        except Exception as e:
                            outs.append(f"error: {e!r}")
                        finally:
                            rx.close()
                    for w in started:
                        w.join(10)
                        if w.is_alive():
                            w.kill()
                            w.join()
                    bad = [o for o in outs if o not in ("won", "exists")]
                    if bad or len(outs) != procs:
                        problems.append(f"trial {n}: {len(outs)}/{procs} "
                                        f"workers reported, errors={bad}")
                        continue
                    worst = max(worst, outs.count("won"))
            if problems:
                return (f"os.mkdir race control INCONCLUSIVE ({procs} "
                        f"processes x {trials} trials): "
                        + " | ".join(problems[:5]))
            return (f"os.mkdir race control ({procs} processes x {trials} "
                    f"trials in TMPDIR): max successes per trial={worst}")
        except Exception as e:
            for w in started:
                if w.is_alive():
                    w.kill()
            return f"os.mkdir race control failed: {e!r}"

    def test_overlapping_starts_give_exactly_one_owner(self):
        with tempfile.TemporaryDirectory() as d:
            fx = Fixture(d)
            hold = fx.root / "hold"
            procs = [subprocess.Popen(fx.argv(), env=fx.env(HOLD=str(hold)),
                                      stdout=subprocess.PIPE,
                                      stderr=subprocess.PIPE, text=True)
                     for _ in range(6)]
            # Owner blocks on HOLD; every loser must exit before it is freed.
            t0 = time.monotonic()
            deadline = t0 + 30
            while time.monotonic() < deadline:
                if sum(p.poll() is not None for p in procs) >= 5:
                    break
                time.sleep(0.02)
            exited = sum(p.poll() is not None for p in procs)
            if exited != 5:
                # Self-diagnosing failure (#338): say which child is stuck.
                states = [f"child {i}: " + ("running" if p.poll() is None
                                            else f"exited rc={p.returncode}")
                          for i, p in enumerate(procs)]
                # #401: collect before freeing anything. SIGKILL runs no EXIT
                # trap, so no reservation is released here, and the hold file
                # is never written: the captured output is exactly what was on
                # the wire at the deadline, so a second BEGUN in it cannot
                # have been manufactured by this diagnostic.
                for p in procs:
                    if p.poll() is None:
                        p.kill()
                outs = [p.communicate(timeout=30) for p in procs]
                diag = [f"child {i} stdout={out!r} stderr={err!r}"
                        for i, (out, err) in enumerate(outs)]
                owners = sum("BEGUN" in out for out, _ in outs)
                # #459: settle the identical-t= question in the failure
                # message itself. One child reads EPOCHREALTIME twice around
                # a sleep, in the same process: distinct reads mean the
                # runner's bash keeps EPOCHREALTIME live (identical t=
                # across children is then real near-simultaneity); equal
                # reads mean t= is frozen there and orders nothing.
                # #488: also record the filesystem type of TMPDIR, the fs
                # the reservation directory lives on.
                try:
                    probe = subprocess.run(
                        ["bash", "-c",
                         'a="${EPOCHREALTIME:-0}"; sleep 0.2; '
                         'b="${EPOCHREALTIME:-0}"; '
                         'printf "BASH_VERSION=%s t1=%s t2=%s fstype=%s" '
                         '"${BASH_VERSION:-unknown}" "$a" "$b" '
                         '"$(stat -f -c %T "${TMPDIR:-/tmp}" 2>/dev/null '
                         '|| echo stat-failed)"; '
                         # #515: runner context only, not the claim primitive
                         # (since #526 the driver reserves via Python's
                         # os.mkdir and never calls this binary): the external
                         # mkdir on PATH (`type -P` skips functions/aliases)
                         # and its version (BSD/busybox have no --version:
                         # fall back to unknown).
                         'mk="$(type -P mkdir || echo unknown)"; '
                         'printf " mkdir=%s mkdir_version=%s" "$mk" '
                         '"$([[ $mk != unknown ]] && "$mk" --version '
                         '2>/dev/null | head -n 1 | grep . || echo unknown)"'],
                        capture_output=True, text=True, timeout=30)
                    runner = (f"runner probe ({probe.stdout.strip()}); "
                              f"rc={probe.returncode} "
                              f"stderr={probe.stderr.strip()!r}")
                except Exception as e:
                    runner = f"runner probe failed: {e!r}"
                self.fail(f"{exited} != 5 children exited after "
                          f"{time.monotonic() - t0:.1f}s of a 30s deadline; "
                          f"BEGUN owners={owners}; {runner}; "
                          f"{self._os_mkdir_race_control()}; "
                          + "; ".join(states) + "\n" + "\n".join(diag))
            self.assertEqual(fx.klt_calls(), 0)  # nobody ran klt yet
            hold.write_text("go")
            results = [(p.communicate(timeout=30), p.returncode)
                       for p in procs]
            owners = [r for r in results if r[1] == 0]
            self.assertEqual(len(owners), 1, results)
            losers = [r for r in results if r[1] == 3]
            self.assertEqual(len(losers), 5, results)
            for (out, err), _ in losers:
                self.assertNotIn("BEGUN", out)
                self.assertIn("reserved by another run", err)
            # #488: the diagnostic fields must be live on every run, not
            # only in the (rare) failure message: the owner's BEGUN carries
            # the reserving mkdir's rc (0 on the success path) and its
            # link-count/inode stat.
            for (out, _), _ in owners:
                self.assertIn("mkdir_rc=0", out)
                self.assertRegex(out, r"mkdir_stat=[0-9]+ [0-9]+")
            self.assertEqual(fx.klt_calls(), 1)

    def test_existing_envelope_refused_bytes_unchanged(self):
        with tempfile.TemporaryDirectory() as d:
            fx = Fixture(d)
            (fx.records / f"{RID}.sim.json").write_text("old sim\n")
            (fx.records / f"{RID}.compare.json").write_text("old cmp\n")
            before = fx.snapshot()
            r = fx.run(TAG="second")
            self.assertEqual(r.returncode, 3, r.stderr)
            self.assertIn("append-only", r.stderr)
            self.assertEqual(fx.snapshot(), before)  # incl. no reservation
            self.assertEqual(fx.klt_calls(), 0)

    def test_comparison_only_destination_refused(self):
        with tempfile.TemporaryDirectory() as d:
            fx = Fixture(d)
            (fx.records / f"{RID}.compare.json").write_text("old cmp\n")
            before = fx.snapshot()
            r = fx.run(TAG="second")
            self.assertEqual(r.returncode, 3, r.stderr)
            self.assertEqual(fx.snapshot(), before)
            self.assertEqual(fx.klt_calls(), 0)

    def test_suffix_namespaces_are_distinct(self):
        with tempfile.TemporaryDirectory() as d:
            fx = Fixture(d)
            a = fx.run(".nominal", TAG="nom")
            self.assertEqual(a.returncode, 0, a.stderr)
            self.assertTrue((fx.records / f"{RID}.nominal.sim.json").exists())
            self.assertTrue(
                (fx.records / f"{RID}.nominal.compare.json").exists())
            # Same suffix again: refused, bytes unchanged.
            before = fx.snapshot()
            b = fx.run(".nominal", TAG="again")
            self.assertEqual(b.returncode, 3, b.stderr)
            self.assertEqual(fx.snapshot(), before)
            # Unsuffixed record of the same id is a different destination.
            c = fx.run("", TAG="plain")
            self.assertEqual(c.returncode, 0, c.stderr)
            self.assertEqual(
                (fx.records / f"{RID}.nominal.sim.json").read_bytes(),
                before[f"{RID}.nominal.sim.json"])

    def test_reservation_held_blocks_same_suffix_only(self):
        with tempfile.TemporaryDirectory() as d:
            fx = Fixture(d)
            (fx.records / f".reserve-{RID}.nominal").mkdir()
            r = fx.run(".nominal")
            self.assertEqual(r.returncode, 3)
            self.assertIn("rmdir", r.stderr)
            self.assertTrue((fx.records / f".reserve-{RID}.nominal").is_dir())
            self.assertEqual(fx.klt_calls(), 0)
            self.assertEqual(fx.run("").returncode, 0)

    def test_failed_submission_then_fresh_invocation(self):
        with tempfile.TemporaryDirectory() as d:
            fx = Fixture(d)
            r = fx.run(TAG="bad", STUB_KLT_RC="1")
            self.assertEqual(r.returncode, 4, r.stderr)
            self.assertEqual(fx.snapshot(), {})  # nothing, no reservation
            self.assertEqual(len(list(fx.tmp.iterdir())), 1)  # raw kept
            r = fx.run(TAG="good")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(
                (fx.records / f"{RID}.sim.json").read_bytes(),
                b'{"from": "good"}\n')

    def test_failed_validation_then_fresh_invocation(self):
        with tempfile.TemporaryDirectory() as d:
            fx = Fixture(d)
            r = fx.run(TAG="bad", STUB_VALIDATE_RC="1")
            self.assertEqual(r.returncode, 4, r.stderr)
            self.assertEqual(fx.snapshot(), {})
            self.assertEqual(fx.run(TAG="good").returncode, 0)

    def test_compare_disagreement_exit_5_keeps_both_files(self):
        with tempfile.TemporaryDirectory() as d:
            fx = Fixture(d)
            r = fx.run(TAG="t", STUB_COMPARE_RC="1")
            self.assertEqual(r.returncode, 5, r.stderr)
            self.assertEqual(sorted(fx.snapshot()),
                             [f"{RID}.compare.json", f"{RID}.env.json", f"{RID}.sim.json"])
            # Nothing stale: reservation released, id now refused as taken.
            self.assertEqual(fx.run(TAG="again").returncode, 3)

    def test_compare_without_report_exit_5_no_compare_file(self):
        with tempfile.TemporaryDirectory() as d:
            fx = Fixture(d)
            r = fx.run(TAG="t", STUB_COMPARE_RC="9")
            self.assertEqual(r.returncode, 5, r.stderr)
            self.assertEqual(sorted(fx.snapshot()), [f"{RID}.env.json", f"{RID}.sim.json"])


class PublishNoClobber(unittest.TestCase):
    def publish(self, src, dest):
        return subprocess.run(
            ["bash", "-c", 'source "$1"; sg13g2_publish_noclobber "$2" "$3"',
             "x", str(COMMON), str(src), str(dest)],
            capture_output=True, text=True, timeout=30)

    def test_existing_destination_untouched_even_if_appearing_late(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            src, dest = d / "src", d / "dest"
            src.write_text("new")
            dest.write_text("old")
            r = self.publish(src, dest)
            self.assertEqual(r.returncode, 1)
            self.assertEqual(dest.read_text(), "old")
            self.assertEqual(sorted(p.name for p in d.iterdir()),
                             ["dest", "src"])  # no temp litter

    def test_publishes_new_destination(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "src").write_text("new")
            self.assertEqual(self.publish(d / "src", d / "dest").returncode, 0)
            self.assertEqual((d / "dest").read_text(), "new")
            self.assertEqual(sorted(p.name for p in d.iterdir()),
                             ["dest", "src"])


# Two envelopes per record id, bench-specific compare args, no identity
# (issue #274: sim/open-loop-ac/klt/run.sh).
DRIVER_PAIR = DRIVER.split('klt_begin_record stub')[0].replace(
    'sg13g2_env_identity_begin()', 'sg13g2_env_identity_begin_unused()') + r"""
KLT_RECORD_EXTS=(.ac.sim.json .op.sim.json .compare.json)
KLT_IDENTITY=0
klt_begin_record stub
for kind in ac op; do
  klt_run_request req.json "${SCRATCH}/${kind}.sim.json" "${SCRATCH}/${kind}.err"
  klt_validate_envelope "${SCRATCH}/${kind}.sim.json" --kind "${kind}"
done
klt_require_complete
for kind in ac op; do
  klt_write_envelope "${SCRATCH}/${kind}.sim.json" ".${kind}.sim.json"
done
KLT_COMPARE_ENVELOPE_ARGS=(--ac a.json --op o.json)
klt_compare_and_finish
"""


class PairOfEnvelopes(unittest.TestCase):
    def fixture(self, d):
        fx = Fixture(d)
        fx.driver.write_text(DRIVER_PAIR)
        return fx

    def test_publishes_pair_and_compare_without_identity_sidecar(self):
        with tempfile.TemporaryDirectory() as d:
            fx = self.fixture(d)
            r = fx.run(TAG="pair")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(sorted(fx.snapshot()),
                             [f"{RID}.ac.sim.json", f"{RID}.compare.json",
                              f"{RID}.op.sim.json"])
            self.assertIn(f"wrote records/{RID}.ac.sim.json", r.stdout)
            self.assertIn(f"wrote records/{RID}.op.sim.json", r.stdout)
            self.assertEqual(list(fx.tmp.iterdir()), [])

    def test_any_existing_member_refuses_before_klt(self):
        for ext in (".ac.sim.json", ".op.sim.json", ".compare.json"):
            with self.subTest(ext=ext), tempfile.TemporaryDirectory() as d:
                fx = self.fixture(d)
                (fx.records / f"{RID}{ext}").write_text("old")
                before = fx.snapshot()
                r = fx.run(TAG="again")
                self.assertEqual(r.returncode, 3, r.stderr)
                self.assertEqual(fx.klt_calls(), 0)
                self.assertEqual(fx.snapshot(), before)

    def test_compare_receives_bench_envelope_args_not_default(self):
        with tempfile.TemporaryDirectory() as d:
            fx = self.fixture(d)
            (fx.bench / "compare.py").write_text(
                "import sys\n"
                "if sys.argv[1] == 'validate': sys.exit(0)\n"
                "a = sys.argv\n"
                "assert '--ac' in a and '--op' in a and '--envelope' not in a, a\n"
                "open(a[a.index('--json-out') + 1], 'w').write('{}')\n")
            r = fx.run(TAG="args")
            self.assertEqual(r.returncode, 0, r.stderr)

    def test_failed_validation_publishes_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            fx = self.fixture(d)
            r = fx.run(TAG="bad", STUB_VALIDATE_RC="1")
            self.assertEqual(r.returncode, 4, r.stderr)
            self.assertEqual(fx.snapshot(), {})


# Issue #658: KLT_RECORD_EXTS and KLT_COMPARE_ENVELOPE_ARGS are independent
# optional overrides, each with a documented default. Bash 3.2 (the stock
# macOS /bin/bash) treats the expansion of an empty array as an unbound
# variable under `set -u`: with both empty the real helper died in
# klt_begin_record, and with the extensions populated it died in
# klt_compare_and_finish -- after the simulation envelope had been published
# and before the comparison was written. Every case runs on the host's shell
# and, when SIM_TEST_BASH32 names one, on that Bash 3.2 binary.
DEFAULT_ENVELOPE = f"sim/bench/klt/records/{RID}.sim.json"
DEFAULT_PUBLISHED = [f"{RID}.compare.json", f"{RID}.env.json", f"{RID}.sim.json"]


def _shells():
    """[(bash binary, label)]: the host's shell, plus the Bash 3.2 binary
    SIM_TEST_BASH32 names when it is set."""
    shells = [("bash", "host bash")]
    if BASH32:
        shells.append((BASH32, "bash 3.2"))
    return shells


def _values(argv, flag):
    """The argument following each occurrence of `flag` in `argv`."""
    return [argv[i + 1] for i in range(len(argv) - 1) if argv[i] == flag]


class OptionalOverrides(unittest.TestCase):
    def run_driver(self, driver, bash, **env):
        """(result, published files, compare argv) from one run of `driver`
        over a fresh tree whose compare.py logs its argv."""
        with tempfile.TemporaryDirectory() as d:
            fx = Fixture(d)
            fx.driver.write_text(driver)
            fx.bench.joinpath("compare.py").write_text(STUB_COMPARE_ARGV)
            log = fx.root / "compare.argv"
            r = fx.run(bash=bash, STUB_COMPARE_ARGV_LOG=str(log), **env)
            self.assertNotIn("unbound variable", r.stderr)
            return r, fx.snapshot(), (log.read_text().splitlines() if log.exists() else [])

    def test_default_path_publishes_envelope_and_comparison(self):
        for bash, label in _shells():
            with self.subTest(shell=label):
                r, published, argv = self.run_driver(DRIVER, bash)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(list(published), DEFAULT_PUBLISHED)
                self.assertEqual(_values(argv, "--envelope"), [DEFAULT_ENVELOPE])

    def test_record_extensions_alone_keep_the_default_comparison_argument(self):
        driver = DRIVER.replace(
            "klt_begin_record stub",
            "KLT_RECORD_EXTS=(.ac.sim.json .op.sim.json .compare.json)\nklt_begin_record stub")
        for bash, label in _shells():
            with self.subTest(shell=label):
                r, published, argv = self.run_driver(driver, bash)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(list(published), DEFAULT_PUBLISHED)
                self.assertEqual(_values(argv, "--envelope"), [DEFAULT_ENVELOPE])

    def test_compare_arguments_alone_replace_the_default(self):
        driver = DRIVER.replace(
            "klt_compare_and_finish\n",
            "KLT_COMPARE_ENVELOPE_ARGS=(--ac a.json --op o.json)\nklt_compare_and_finish\n")
        for bash, label in _shells():
            with self.subTest(shell=label):
                r, published, argv = self.run_driver(driver, bash)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(list(published), DEFAULT_PUBLISHED)
                self.assertEqual(_values(argv, "--envelope"), [])
                self.assertEqual(_values(argv, "--ac"), ["a.json"])
                self.assertEqual(_values(argv, "--op"), ["o.json"])

    def test_populated_overrides_publish_the_pair(self):
        for bash, label in _shells():
            with self.subTest(shell=label):
                r, published, argv = self.run_driver(DRIVER_PAIR, bash)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(list(published),
                                 [f"{RID}.ac.sim.json", f"{RID}.compare.json",
                                  f"{RID}.op.sim.json"])
                self.assertEqual(_values(argv, "--envelope"), [])
                self.assertEqual(_values(argv, "--ac"), ["a.json"])
                self.assertEqual(_values(argv, "--op"), ["o.json"])

    def test_default_record_extensions_refuse_before_klt(self):
        for bash, label in _shells():
            for ext in (".sim.json", ".compare.json", ".shards"):
                with self.subTest(shell=label, ext=ext), tempfile.TemporaryDirectory() as d:
                    fx = Fixture(d)
                    (fx.records / f"{RID}{ext}").write_text("old\n")
                    r = fx.run(bash=bash)
                    self.assertEqual(r.returncode, 3, r.stderr)
                    self.assertNotIn("unbound variable", r.stderr)
                    self.assertEqual(fx.klt_calls(), 0)
                    self.assertEqual(sorted(fx.snapshot()), [f"{RID}{ext}"])  # no reservation left

    @unittest.skipUnless(BASH32, "set SIM_TEST_BASH32 to a Bash 3.2 binary (e.g. the stock macOS /bin/bash)")
    def test_default_path_on_bash_32(self):
        r = subprocess.run([BASH32, "--version"], check=False, capture_output=True, text=True, timeout=30)
        self.assertIn("GNU bash, version 3.2.", r.stdout, r.stdout)
        r, published, argv = self.run_driver(DRIVER, BASH32, TAG="b32")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(list(published), DEFAULT_PUBLISHED)
        self.assertEqual(published[f"{RID}.sim.json"], b'{"from": "b32"}\n')
        self.assertEqual(published[f"{RID}.compare.json"], b'{"compare": "b32"}')
        self.assertEqual(_values(argv, "--envelope"), [DEFAULT_ENVELOPE])


# Issue #484: a NEW batch submission must carry `--wait-for-capacity
# ${KLT_CAPACITY_WAIT_S:-600}` so a vCPU-budgeted fleet refusal is retried
# with backoff by the client; everything else (local overrides, --attach
# resumes, caller-supplied waits) must not gain or duplicate it.
class CapacityWait(unittest.TestCase):
    def run_stub(self, req_obj, extra_args=(), **env):
        with tempfile.TemporaryDirectory() as d:
            fx = Fixture(d)
            fx.klt.write_text(STUB_KLT_ARGV)
            fx.driver.write_text(DRIVER_RUN)
            argvlog = fx.root / "argv.log"
            req = fx.root / "req.json"
            req.write_text(json.dumps(req_obj))
            r = subprocess.run(
                ["bash", str(fx.driver), str(req), *extra_args],
                env=fx.env(STUB_KLT_ARGV_LOG=str(argvlog), **env),
                capture_output=True, text=True, timeout=60)
            argv = (argvlog.read_text().splitlines()
                    if argvlog.exists() else [])
            return r, argv

    def assert_wait(self, argv, seconds):
        self.assertEqual(argv.count("--wait-for-capacity"), 1, argv)
        self.assertEqual(argv[argv.index("--wait-for-capacity") + 1],
                         seconds, argv)

    def test_batch_request_defaults_to_exactly_one_600s_wait(self):
        r, argv = self.run_stub({"backend": "batch"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assert_wait(argv, "600")
        self.assertEqual(argv[0], "sim")
        self.assertEqual(argv[-2:], ["--format", "json"])

    def test_runner_log_shows_the_capacity_arguments_sent(self):
        r, _ = self.run_stub({"backend": "batch"})
        self.assertIn("--wait-for-capacity 600", r.stdout)
        r, _ = self.run_stub({"backend": "batch"}, ["--attach", "j"])
        self.assertNotIn("--wait-for-capacity", r.stdout)

    def test_explicit_batch_backend_beats_local_request(self):
        r, argv = self.run_stub({"backend": "local"}, ["--backend", "batch"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assert_wait(argv, "600")

    def test_env_override_forwarded_including_literal_zero(self):
        for val in ("0", "45"):
            with self.subTest(KLT_CAPACITY_WAIT_S=val):
                r, argv = self.run_stub({"backend": "batch"},
                                        KLT_CAPACITY_WAIT_S=val)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assert_wait(argv, val)

    def test_local_overrides_of_batch_request_omit_the_wait(self):
        for backend in ("local", "local-parallel"):
            with self.subTest(backend=backend):
                r, argv = self.run_stub({"backend": "batch"},
                                        ["--backend", backend])
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertNotIn("--wait-for-capacity", argv)

    def test_local_request_without_override_omits_the_wait(self):
        r, argv = self.run_stub({"backend": "local"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("--wait-for-capacity", argv)

    def test_attach_resume_forwards_job_id_without_wait(self):
        r, argv = self.run_stub({"backend": "batch"},
                                ["--backend", "batch", "--attach", "job-42"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("--wait-for-capacity", argv)
        self.assertEqual(argv[argv.index("--attach") + 1], "job-42")

    def test_caller_supplied_wait_forwarded_not_duplicated(self):
        r, argv = self.run_stub({"backend": "batch"},
                                ["--wait-for-capacity", "30"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assert_wait(argv, "30")

    def test_env_sourced_batch_request_gets_the_wait(self):
        # klt resolves $KLT_SIM_BACKEND when neither a flag nor the request
        # names a backend; the wrapper predicts the same answer (#428).
        r, argv = self.run_stub({}, KLT_SIM_BACKEND="batch")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assert_wait(argv, "600")
        r, argv = self.run_stub({"backend": "local"}, KLT_SIM_BACKEND="batch")
        self.assertEqual(r.returncode, 0, r.stderr)  # the request wins over the environment
        self.assertNotIn("--wait-for-capacity", argv)


# Issue #682: klt_run_request_with_backend joins the bench's override on as
# `--backend <override>`, only when nonempty and after the caller's own
# arguments, then hands everything to klt_run_request -- so the backend
# precedence and the capacity wait are the ones CapacityWait above pins,
# seen through the shared front.
class SharedBackendFlag(unittest.TestCase):
    def check(self, override, req_obj, caller_args, tail, bash="bash"):
        """The `klt sim` argv must be the request path, the caller's
        arguments, then `tail`."""
        with tempfile.TemporaryDirectory() as d:
            fx = Fixture(d)
            fx.klt.write_text(STUB_KLT_ARGV)
            fx.driver.write_text(DRIVER_RUN_BACKEND)
            argvlog = fx.root / "argv.log"
            req = fx.root / "req.json"
            req.write_text(json.dumps(req_obj))
            r = subprocess.run(
                [bash, str(fx.driver), override, str(req), *caller_args],
                env=fx.env(STUB_KLT_ARGV_LOG=str(argvlog)),
                capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertNotIn("unbound variable", r.stderr)
            self.assertEqual(argvlog.read_text().splitlines(),
                             ["sim", str(req), *caller_args, *tail])

    def test_empty_override_appends_nothing(self):
        # The request's own backend stands: a batch request keeps the wait.
        for bash, label in _shells():
            with self.subTest(shell=label):
                self.check("", {"backend": "batch"}, ["-o", "out"],
                           ["--wait-for-capacity", "600", "--format", "json"], bash)

    def test_override_follows_the_callers_arguments_and_beats_the_request(self):
        for bash, label in _shells():
            for backend in ("local", "local-parallel"):
                with self.subTest(shell=label, backend=backend):
                    self.check(backend, {"backend": "batch"}, ["-o", "out"],
                               ["--backend", backend, "--format", "json"], bash)

    def test_batch_override_brings_the_capacity_wait(self):
        for bash, label in _shells():
            with self.subTest(shell=label):
                self.check("batch", {"backend": "local"}, [],
                           ["--backend", "batch", "--wait-for-capacity", "600",
                            "--format", "json"], bash)


# Issue #428: ONE rule (klt_resolve_backend, tools/klt_backend.sh) selects the
# effective backend -- for the wrapper, before it sources sim/preflight.sh
# (KLT_RUNNER_IDENTITY: host build manifest or fleet runner as the record's
# OSDI identity), and for klt_run_request (the capacity wait). klt's own
# precedence: --backend flag > request "backend" > $KLT_SIM_BACKEND > local.
DRIVER_SELECT = r"""
set -euo pipefail
source "${COMMON}"
klt_select_backend "$@"
echo "backend=${KLT_BACKEND} source=${KLT_BACKEND_SOURCE} attach=${KLT_ATTACH} runner=${KLT_RUNNER_IDENTITY}"
"""

# klt_run_request resolves its own request; the selection the wrapper made
# before preflight must survive it.
DRIVER_SELECT_THEN_RUN = r"""
set -euo pipefail
source "${COMMON}"
klt_select_backend req.json --backend batch
KLT="${STUB_KLT}"
klt_check_client
klt_run_request req.json "${STUB_KLT_ARGV_LOG}.out" "${STUB_KLT_ARGV_LOG}.err" --backend local
echo "after backend=${KLT_BACKEND} source=${KLT_BACKEND_SOURCE} attach=${KLT_ATTACH} runner=${KLT_RUNNER_IDENTITY}"
"""

# Mimics a bench run.sh with the identity lifecycle preflight.sh provides,
# stubbed to a log so a test can see WHICH identity source was chosen and
# which arguments each half received. REFUSE=1 makes the runner finalize exit 4.
DRIVER_IDENTITY = r"""
set -euo pipefail
SCRIPT_DIR="$1"; REPO_ROOT="$2"; SUFFIX="${3:-}"
SIM_DIR="${REPO_ROOT}/sim"
date() { echo "${FAKE_TS}"; }
git() { echo "${FAKE_SHA}"; }
export NGSPICE_VERSION=stub PDK=pdk PDK_ROOT="${REPO_ROOT}/nopdk"
# shellcheck source=/dev/null
source "${COMMON}"
sg13g2_env_identity_begin() { echo "begin host $#" >> "${IDENTITY_LOG}"; printf '{"stub": "%s"}\n' "$1" > "$2"; }
sg13g2_env_identity_begin_batch() { echo "begin runner $#" >> "${IDENTITY_LOG}"; printf '{"stub": "%s"}\n' "$1" > "$2"; }
sg13g2_env_identity_finalize() {
  echo "finalize host $#" >> "${IDENTITY_LOG}"
  [[ -e "$3" ]] || sg13g2_publish_noclobber "$2" "$3" || exit 4
}
sg13g2_env_identity_finalize_batch() {
  echo "finalize runner $# ${4##*/}" >> "${IDENTITY_LOG}"
  [[ -z "${REFUSE:-}" ]] || exit 4
  [[ -e "$3" ]] || sg13g2_publish_noclobber "$2" "$3" || exit 4
}
KLT="${STUB_KLT}"
klt_check_client
klt_begin_record stub "${SUFFIX}"
out="${SCRATCH}/x.sim.json"
klt_run_request req.json "${out}" "${SCRATCH}/x.stderr"
klt_validate_envelope "${out}"
klt_require_complete
klt_write_envelope "${out}"
klt_compare_and_finish
"""

FIELDS = ("backend", "source", "attach", "runner")


def _selection(stdout: str) -> dict:
    """The `backend=... source=... attach=... runner=...` line a driver prints."""
    (line,) = [l for l in stdout.splitlines() if l.startswith(("after ", "backend="))]
    got = dict(kv.split("=", 1) for kv in line.split()[-4:])
    assert tuple(got) == FIELDS, line
    return got


class BackendSelection(unittest.TestCase):
    def select(self, req_text, extra_args=(), **env):
        with tempfile.TemporaryDirectory() as d:
            fx = Fixture(d)
            fx.driver.write_text(DRIVER_SELECT)
            req = fx.root / "req.json"
            req.write_text(req_text)
            r = subprocess.run(["bash", str(fx.driver), str(req), *extra_args],
                               env=fx.env(**env), capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 0, r.stderr)
            return _selection(r.stdout)

    def assert_selected(self, got, backend, source, attach="0", runner="0"):
        self.assertEqual(got, {"backend": backend, "source": source, "attach": attach, "runner": runner})

    def test_local_request_keeps_the_host_identity(self):
        self.assert_selected(self.select('{"backend": "local"}'), "local", "request")
        self.assert_selected(self.select('{"backend": "local-parallel"}'), "local-parallel", "request")

    def test_batch_request_takes_the_runner_identity(self):
        self.assert_selected(self.select('{"backend": "batch"}'), "batch", "request", runner="1")

    def test_nothing_named_is_local(self):
        for text in ('{}', '{"backend": null}', '{"backend": ""}', 'not json'):
            with self.subTest(request=text):
                self.assert_selected(self.select(text), "local", "default")

    def test_host_default_backend_is_consulted_after_the_request(self):
        self.assert_selected(self.select('{}', KLT_SIM_BACKEND="batch"), "batch", "env", runner="1")
        self.assert_selected(self.select('{}', KLT_SIM_BACKEND="local-parallel"), "local-parallel", "env")
        self.assert_selected(self.select('{"backend": "local"}', KLT_SIM_BACKEND="batch"), "local", "request")
        self.assert_selected(self.select('{"backend": "batch"}', KLT_SIM_BACKEND="local"), "batch", "request", runner="1")

    def test_explicit_flag_overrides_the_request_both_ways(self):
        self.assert_selected(self.select('{"backend": "batch"}', ["--backend", "local"]), "local", "flag")
        self.assert_selected(self.select('{"backend": "local"}', ["--backend", "batch"]), "batch", "flag", runner="1")
        self.assert_selected(self.select('{"backend": "local"}', ["--backend=batch"]), "batch", "flag", runner="1")
        self.assert_selected(self.select('{"backend": "batch"}', ["--backend", "local"],
                                         KLT_SIM_BACKEND="batch"), "local", "flag")

    def test_attach_takes_the_runner_identity(self):
        self.assert_selected(self.select('{"backend": "batch"}', ["--attach", "job-42"]), "batch", "request",
                             attach="1", runner="1")
        self.assert_selected(self.select('{"backend": "batch"}', ["--attach=job-42"]), "batch", "request",
                             attach="1", runner="1")
        # klt itself refuses --attach on a non-batch backend; the wrapper still knows
        # such a record could only ever carry runner evidence.
        self.assert_selected(self.select('{"backend": "local"}', ["--attach", "job-42"]), "local", "request",
                             attach="1", runner="1")

    def test_only_batch_leaves_the_host(self):
        self.assert_selected(self.select('{"backend": "batch"}', ["--backend", "remote"]), "remote", "flag")

    def test_run_request_does_not_move_the_selection_the_wrapper_made(self):
        with tempfile.TemporaryDirectory() as d:
            fx = Fixture(d)
            fx.klt.write_text(STUB_KLT_ARGV.replace('echo "stub-klt 0"', 'echo "stub-klt 0.10.0"'))
            fx.driver.write_text(DRIVER_SELECT_THEN_RUN)
            (fx.root / "req.json").write_text('{"backend": "batch"}')
            argvlog = fx.root / "argv.log"
            r = subprocess.run(["bash", str(fx.driver)], env=fx.env(STUB_KLT_ARGV_LOG=str(argvlog)),
                               capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assert_selected(_selection(r.stdout), "batch", "flag", runner="1")  # the wrapper's selection, not this request's
            self.assertNotIn("--wait-for-capacity", argvlog.read_text().split())  # the request itself ran local


class ClientFloor(unittest.TestCase):
    """klt_check_client refuses, before anything is submitted, a batch-path run
    whose client predates the runner-OSDI digest lift (klayout-tools v0.10.0)."""

    def check(self, version, runner):
        with tempfile.TemporaryDirectory() as d:
            fx = Fixture(d)
            fx.klt.write_text(STUB_KLT.replace('echo "stub-klt 0"', f'echo "{version}"'))
            return subprocess.run(
                ["bash", "-c", 'source "$1"; KLT_RUNNER_IDENTITY="$2"; KLT="${STUB_KLT}"; klt_check_client; echo "client ok: ${KLT_VERSION}"',
                 "x", str(COMMON), runner],
                env=fx.env(STUB_KLT=str(fx.klt)), capture_output=True, text=True, timeout=60)

    def test_the_floor_is_the_first_release_with_the_digest_lift(self):
        text = (TOOLS_DIR / "klt_backend.sh").read_text(encoding="utf-8")
        self.assertIn('KLT_BATCH_MIN_VERSION="0.10.0"', text)  # v0.10.0, klayout-tools PR #5722
        self.assertIn("9152898a", text)

    def test_old_client_is_refused_on_the_batch_path_before_any_submission(self):
        r = self.check("klt 0.9.3.dev5517+g9fff520e45e2", "1")
        self.assertEqual(r.returncode, 3, r.stderr)
        for needle in ("klayout-tools v0.10.0", "nothing was submitted", "0.9.3.dev5517", 'KLT="uvx --from klayout-tools==0.10.0 klt"'):
            self.assertIn(needle, r.stderr)

    def test_client_at_or_above_the_floor_passes(self):
        for v in ("klt 0.10.0", "klt 0.10.1.dev12+g0b388b67c573", "klt 1.0.0", "klt 0.11.2", "0.10.0"):
            with self.subTest(v=v):
                r = self.check(v, "1")
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertIn("client ok", r.stdout)

    def test_unparseable_version_does_not_meet_the_floor(self):
        for v in ("stub-klt 0", "klt 0.10", "garbage", "klt dev"):
            with self.subTest(v=v):
                self.assertEqual(self.check(v, "1").returncode, 3)

    def test_a_local_run_is_not_gated_by_the_client_floor(self):
        r = self.check("stub-klt 0", "0")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("client ok", r.stdout)


class IdentitySource(unittest.TestCase):
    """Which identity lifecycle the shared record wrapper picks (#428)."""

    def run_identity(self, driver=DRIVER_IDENTITY, **env):
        with tempfile.TemporaryDirectory() as d:
            fx = Fixture(d)
            fx.klt.write_text(STUB_KLT.replace('echo "stub-klt 0"', 'echo "stub-klt 0.10.0"'))
            fx.driver.write_text(driver)
            log = fx.root / "identity.log"
            r = fx.run(TAG="id", IDENTITY_LOG=str(log), **env)
            return r, (log.read_text().splitlines() if log.exists() else []), sorted(fx.snapshot())

    PUBLISHED = [f"{RID}.compare.json", f"{RID}.env.json", f"{RID}.sim.json"]

    def test_local_run_uses_the_host_build_manifest_lifecycle(self):
        r, calls, published = self.run_identity(KLT_RUNNER_IDENTITY="0")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(calls, ["begin host 2", "finalize host 3"])
        self.assertEqual(published, self.PUBLISHED)

    def test_batch_run_uses_the_runner_lifecycle_and_hands_it_the_envelope(self):
        r, calls, published = self.run_identity(KLT_RUNNER_IDENTITY="1")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(calls, ["begin runner 2", "finalize runner 4 x.sim.json"])
        self.assertEqual(published, self.PUBLISHED)

    def test_a_refusing_runner_finalize_publishes_nothing(self):
        r, calls, published = self.run_identity(KLT_RUNNER_IDENTITY="1", REFUSE="1")
        self.assertEqual(r.returncode, 4, r.stderr)
        self.assertEqual(calls, ["begin runner 2", "finalize runner 4 x.sim.json"])
        self.assertEqual(published, [])  # no sidecar, no envelope, no comparison

    def test_unselected_wrapper_defaults_to_the_host_lifecycle(self):
        r, calls, _ = self.run_identity()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(calls[0], "begin host 2")

    def test_identity_disabled_skips_both_lifecycles(self):
        driver = DRIVER_IDENTITY.replace('klt_check_client\n', 'klt_check_client\nKLT_IDENTITY=0\n')
        r, calls, published = self.run_identity(driver, KLT_RUNNER_IDENTITY="1")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(calls, [])
        self.assertEqual(published, [f"{RID}.compare.json", f"{RID}.sim.json"])

if __name__ == "__main__":
    unittest.main()
