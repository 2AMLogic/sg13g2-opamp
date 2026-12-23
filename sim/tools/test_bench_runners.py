"""The bench runners' shared `klt sim` backend-flag assembly on Bash 3.2 (issues #664, #682).

    python3 -m unittest discover -s sim/tools -p 'test_bench_runners.py'

Six runners forward a bench's *_KLT_BACKEND override to `klt sim` as
`--backend <value>`, and only when it is set. Each used to build that
argument list on its own -- `BACKEND_ARGS=()`, populated only when the
variable was set, then expanded plainly as `"${BACKEND_ARGS[@]}"` in the
klt_run_request call. Bash 3.2 (the stock macOS /bin/bash) treats the
expansion of an empty array as an unbound variable under `set -u`, so on the
invocation each script documents -- the variable unset -- every one of them
aborted at its own call, after klt_begin_record had installed the
reservation's EXIT trap: exit 0, nothing published. #664 made each of the six
safe on its own; #682 gives them one function to hand the expanded override
to, klt_run_request_with_backend (sim/tools/klt_run_common.sh), which appends
`--backend <override>` to the request arguments only when the override is
nonempty. Two views:

* Source    -- in each runner, no array declared with `=()` is ever expanded
                plainly, and klt_run_request is reached through the shared
                function only. The abort itself needs a Bash 3.2 binary to
                show up, which CI does not have; this does.
* CallOrder -- the checked-out runner in a throwaway repo tree whose
                sim/tools/klt_run_common.sh is the checkout's own file, so the
                flag assembly under test is the real one, followed by a
                stand-in for every helper downstream of it; sim/preflight.sh,
                sim/env.sh and sim/record-paths.sh are stubbed (no PDK, klt,
                ngspice or git). Asserts the exact arguments of each
                klt_run_request, with the variable unset, empty and set, on
                the host's shell and, when SIM_TEST_BASH32 names one, on that
                Bash 3.2 binary.
"""
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
COMMON = REPO / "sim/tools/klt_run_common.sh"
KLT_BACKEND = REPO / "sim/tools/klt_backend.sh"
RECORD = "20260101-000000-abc1234"
BASH32 = os.environ.get("SIM_TEST_BASH32", "")

# key: (runner, the variable that overrides its request's backend)
RUNNERS = {
    "input-noise": ("sim/input-noise/klt/run.sh", "NOISE_KLT_BACKEND"),
    "slew-rate": ("sim/slew-rate/klt/run.sh", "SLEW_KLT_BACKEND"),
    "open-loop-ac": ("sim/open-loop-ac/klt/run.sh", "OPENLOOP_KLT_BACKEND"),
    "open-loop-ac record": ("sim/open-loop-ac/run_klt_record.sh", "OPENLOOP_KLT_BACKEND"),
    "input-offset": ("sim/input-offset/klt/run.sh", "OFFSET_KLT_BACKEND"),
    "cmrr-psrr": ("sim/cmrr-psrr/klt/run.sh", "PSRR_KLT_BACKEND"),
}

# The backends a runner documents for its override, besides unset and empty.
BACKENDS = ("local", "local-parallel", "batch")

# The Av0 join record sim/input-offset/klt/run.sh refuses to start without.
AV0_DEFAULT_CSV = "sim/open-loop-ac/records/20261015-103057-895d555.csv"

# Appended to the checkout's sim/tools/klt_run_common.sh, so
# klt_run_request_with_backend is the real one and every helper a runner
# reaches after it is a stand-in: each logs its call (its name, then one line
# per argument) and does the least a runner needs before its requests.
# klt_require_complete is the first helper after the last request in every
# klt/run.sh: it logs and ends the run there, since all that follows it is
# publication.
STUBS_AFTER_COMMON = r"""
log() {
  printf 'call %s\n' "$1" >> "${STUB_HELPER_LOG}"
  shift
  if [[ $# -gt 0 ]]; then printf '  %s\n' "$@" >> "${STUB_HELPER_LOG}"; fi
}
klt_check_client() { KLT_CMD=(stub-klt); KLT_VERSION="stub-klt 0.10.0"; }
klt_begin_record() {
  log begin "$@"
  RECORD_SUFFIX="${2:-}"
  RECORD_ID="20260101-000000-abc1234"
  RECORDS_DIR="${SCRIPT_DIR}/records"
  SCRATCH="${STUB_SCRATCH}"
  mkdir -p "${SCRATCH}"
  cd "${REPO_ROOT}"
}
klt_run_request() { log run "$@"; }
klt_validate_envelope() { log validate "$@"; }
klt_require_complete() { log complete; exit 0; }
"""

# Stand-ins for the files a runner sources before the shared helpers (the
# real ones need a PDK install): no checks, nothing resolved.
STUB_PREFLIGHT = r"""#!/usr/bin/env bash
sg13g2_preflight_require_netlist() { :; }
"""
STUB_ENV = "# Stand-in for sim/env.sh: nothing to resolve.\n"

# Stand-in for sim/record-paths.sh, which the checkout's klt_run_common.sh
# sources: the record paths run_klt_record.sh reads (the real one also takes
# an flock, util-linux only).
STUB_RECORD_PATHS = r"""#!/usr/bin/env bash
sg13g2_preflight_record_paths() {
  RECORD_ID="20260101-000000-abc1234"
  SNAPSHOTS_OUT="${SCRIPT_DIR}/netlist-snapshots/${RECORD_ID}"
  CORNERS_OUT="${SCRIPT_DIR}/corners/${RECORD_ID}"
  CSV_OUT="${SCRIPT_DIR}/records/${RECORD_ID}.csv"
  MD_OUT="${SCRIPT_DIR}/records/${RECORD_ID}.md"
  mkdir -p "${SNAPSHOTS_OUT}" "${CORNERS_OUT}" "${SCRIPT_DIR}/records"
}
"""

# Stand-in for sim/open-loop-ac/summarize_klt.py, the staging and record step
# run_klt_record.sh runs around its two requests.
STUB_SUMMARIZE = r"""import sys
if sys.argv[1] == "stage":
    sys.exit(0)
for out in sys.argv[-2:]:
    with open(out, "w") as f:
        f.write("stub\n")
"""

# Never invoked (klt_run_request is the stand-in above): run_klt_record.sh
# only checks that the client it names exists.
STUB_KLT = r"""#!/usr/bin/env bash
echo "stub-klt 0.10.0"
"""

_DECLARED_EMPTY = re.compile(r"^\s*(?:local\s+|declare\s+-\w+\s+|readonly\s+)?([A-Za-z_]\w*)=\(\)")
# "${a[@]}" / "${a[*]}" and nothing else: not the length, and none of the
# pattern-substitution or `${a[@]+...}` forms, which Bash 3.2 expands cleanly.
_PLAIN_EXPANSION = re.compile(r"\$\{([A-Za-z_]\w*)\[(?:@|\*)\]\}(?![/:+#%^-])")


def _expanded_while_declared_empty(text):
    """[(line number, line)]: each plain expansion of an array the text
    declares with `=()`, which under `set -u` is an unbound variable on Bash
    3.2 whenever nothing was appended."""
    empties = {m.group(1) for m in map(_DECLARED_EMPTY.match, text.splitlines()) if m}
    hits = []
    for n, line in enumerate(text.splitlines(), 1):
        if any(m.group(1) in empties for m in _PLAIN_EXPANSION.finditer(line)):
            hits.append((n, line.strip()))
    return hits


def _shells():
    """[(bash binary, label)]: the host's shell, plus the Bash 3.2 binary
    SIM_TEST_BASH32 names when it is set."""
    shells = [("bash", "host bash")]
    if BASH32:
        shells.append((BASH32, "bash 3.2"))
    return shells


class _OneDirPerRun:
    """Stands for a file inside `<root>/<prefix>.XXXXXX`: the mktemp(1)
    directory run_klt_record.sh makes once per run -- a new suffix every run,
    the same directory in each of its requests (remembered on first match)."""

    def __init__(self, root, prefix):
        self.head = f"{root}/{prefix}"
        self.dir = None

    def matches(self, path):
        d = path.rpartition("/")[0]
        if self.dir is None:
            if not d.startswith(self.head):
                return False
            self.dir = d
        return d == self.dir


class RunnerFixture:
    """A throwaway repo tree for one runner: the checked-out script where
    the real tree has it, the checkout's shared helpers, and stubs for
    everything else."""

    def __init__(self, root, key):
        self.root = Path(root)
        self.script_rel, self.backend_var = RUNNERS[key]
        self.script = self.root / self.script_rel
        self.script.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(REPO / self.script_rel, self.script)
        self.write("sim/tools/klt_run_common.sh", COMMON.read_text() + STUBS_AFTER_COMMON)
        shutil.copyfile(KLT_BACKEND, self.root / "sim/tools/klt_backend.sh")
        self.write("sim/record-paths.sh", STUB_RECORD_PATHS)
        self.write("sim/preflight.sh", STUB_PREFLIGHT)
        self.write("sim/env.sh", STUB_ENV)
        if key == "input-offset":
            self.write(AV0_DEFAULT_CSV, "point_id,av0_db\n")
        if key == "open-loop-ac record":
            self.write("sim/open-loop-ac/summarize_klt.py", STUB_SUMMARIZE)
            self.write("design/netlist/opamp_core.spice", ".end\n")
        self.klt = self.root / "klt"
        self.klt.write_text(STUB_KLT)
        self.klt.chmod(0o755)
        self.log = self.root / "helpers.log"
        self.scratch = self.root / "stub-scratch"
        self.tmp = self.root / "tmp"
        self.tmp.mkdir()
        self.klt_dir = self.script.parent
        self.corners = self.root / "sim" / "open-loop-ac" / "corners" / RECORD

    def write(self, rel, text):
        dst = self.root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(text)

    def invoke(self, bash="bash", backend=None):
        """Run the runner once; `backend` sets its *_KLT_BACKEND variable
        (None leaves it unset, "" sets it empty)."""
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"),
               "KLT": str(self.klt),
               "STUB_HELPER_LOG": str(self.log),
               "STUB_SCRATCH": str(self.scratch),
               "TMPDIR": str(self.tmp)}
        if backend is not None:
            env[self.backend_var] = backend
        return subprocess.run([bash, str(self.script)], check=False, cwd=str(self.root), env=env,
                              capture_output=True, text=True, timeout=60)

    def requests(self):
        """The arguments of each klt_run_request call, in order."""
        calls = []
        for line in self.log.read_text().splitlines():
            if line.startswith("call "):
                calls.append((line[5:], []))
            else:
                calls[-1][1].append(line[2:])
        return [args for name, args in calls if name == "run"]


def expected_requests(fx, key, backend=None):
    """The arguments runner `key` must hand klt_run_request, one list per
    request: the request, output and stderr paths it names, then
    `--backend <backend>` when its variable is set."""
    override = ["--backend", backend] if backend else []
    klt, scratch = fx.klt_dir, fx.scratch
    if key in ("input-noise", "slew-rate", "cmrr-psrr"):
        stem = {"input-noise": "noise", "slew-rate": "slew", "cmrr-psrr": "psrr"}[key]
        # input-noise keeps the per-corner artifacts the run's evidence step
        # stages (issue #502), in the run's private scratch.
        outdir = ["--outdir", f"{scratch}/artifacts"] if key == "input-noise" else []
        return [[f"{klt}/{stem}.request.json", f"{scratch}/{stem}.sim.json",
                 f"{scratch}/{stem}.stderr", *outdir, *override]]
    if key == "open-loop-ac":
        return [[f"{klt}/openloop_{k}.request.json", f"{scratch}/{k}.sim.json",
                 f"{scratch}/{k}.stderr", *override] for k in ("ac", "op")]
    if key == "input-offset":
        return [[f"{klt}/offset{s}.request.json", f"{scratch}/{k}.sim.json",
                 f"{scratch}/{k}.stderr", *override] for k, s in (("null", ""), ("cl", "_cl"))]
    # run_klt_record.sh passes each request's -o directory, and both of its
    # requests write into the one mktemp(1) directory the run made.
    corners = fx.corners
    simout = _OneDirPerRun(fx.tmp, "openloop-klt-sim.")
    return [[f"{corners}/openloop_{k}.request.json", f"{corners}/{k}.envelope.json",
             f"{corners}/{k}.stderr", "-o", simout,
             *override] for k in ("ac", "op")]


def assert_requests(test, want, got):
    test.assertEqual(len(got), len(want), got)
    for w, g in zip(want, got):
        test.assertEqual(len(g), len(w), g)
        for we, ge in zip(w, g):
            if isinstance(we, _OneDirPerRun):
                test.assertTrue(we.matches(ge), f"{ge!r} is not inside {we.head}*")
            else:
                test.assertEqual(ge, we)


class Source(unittest.TestCase):
    def test_no_runner_expands_an_array_declared_empty(self):
        for key, (script, _) in RUNNERS.items():
            with self.subTest(runner=key):
                hits = _expanded_while_declared_empty((REPO / script).read_text())
                self.assertEqual(hits, [], f"{script}: plain expansion of an array declared empty")

    def test_every_runner_reaches_klt_run_request_through_the_shared_function(self):
        """`--backend` is assembled in one place: each runner hands its
        override to klt_run_request_with_backend and never calls
        klt_run_request itself."""
        for key, (script, _) in RUNNERS.items():
            with self.subTest(runner=key):
                text = (REPO / script).read_text()
                shared = re.findall(r"\bklt_run_request_with_backend\b", text)
                self.assertEqual(len(shared), 1, script)
                self.assertEqual(re.findall(r"\bklt_run_request\b", text), [], script)


class BackendOverride(unittest.TestCase):
    def check(self, key, bash, backend=None):
        with tempfile.TemporaryDirectory() as d:
            fx = RunnerFixture(d, key)
            r = fx.invoke(bash=bash, backend=backend)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertNotIn("unbound variable", r.stderr)
            assert_requests(self, expected_requests(fx, key, backend), fx.requests())

    def every_runner(self, bash, label, backend):
        for key in RUNNERS:
            with self.subTest(shell=label, runner=key, backend=backend):
                self.check(key, bash, backend=backend)

    def test_unset_backend_variable_reaches_every_request(self):
        for bash, label in _shells():
            self.every_runner(bash, label, backend=None)

    def test_empty_backend_variable_reaches_every_request(self):
        for bash, label in _shells():
            self.every_runner(bash, label, backend="")

    def test_backend_variable_is_passed_to_every_request(self):
        for bash, label in _shells():
            for backend in BACKENDS:
                self.every_runner(bash, label, backend)

    @unittest.skipUnless(BASH32, "set SIM_TEST_BASH32 to a Bash 3.2 binary (e.g. the stock macOS /bin/bash)")
    def test_documented_invocation_on_bash_32(self):
        r = subprocess.run([BASH32, "--version"], check=False, capture_output=True, text=True, timeout=30)
        self.assertIn("GNU bash, version 3.2.", r.stdout, r.stdout)
        for key in RUNNERS:
            with self.subTest(runner=key):
                self.check(key, BASH32)


if __name__ == "__main__":
    unittest.main()
