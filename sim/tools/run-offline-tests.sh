#!/usr/bin/env bash
# Run every offline test_*.py under the given roots, one `unittest discover`
# per directory holding a test (bench dirs have hyphens and are not packages,
# so a single top-level discover cannot import them). New tests are picked up
# with no workflow edit. Stdlib + bash only; no klt, ngspice or PDK.
#
# Usage: sim/tools/run-offline-tests.sh <root> [<root> ...]   (from repo root)
#
# Parallelism: runs discovered test classes/directories across up to 4 workers
# (capped by nproc, overrideable via OFFLINE_TEST_JOBS), buffering each unit's
# output and printing per-directory logs deterministically in sorted order.
#
# Fail-closed: enumeration runs to a temp file first under pipefail (a find
# failure aborts before any test runs; a process substitution would swallow
# it), an empty selection fails, and every discovered test must be accounted
# for across the executed workers.
set -euo pipefail

[ "$#" -gt 0 ] || { echo "usage: $0 <root> [<root> ...]" >&2; exit 2; }

list="$(mktemp)"
trap 'rm -f "${list}" "${list}.root"' EXIT
for root in "$@"; do
  [ -d "${root}" ] || { echo "no such test root: ${root}" >&2; exit 2; }
  find "${root}" -type f -name 'test_*.py' -print | sed 's|/[^/]*$||' | sort -u > "${list}.root"
  [ -s "${list}.root" ] || { echo "no ${root}/ test dirs found" >&2; rm -f "${list}.root"; exit 1; }
  cat "${list}.root" >> "${list}"
  rm -f "${list}.root"
done

python3 - "${list}" << 'PYEOF'
import concurrent.futures
import json
import os
import subprocess
import sys
from pathlib import Path

dirs = [line.strip() for line in Path(sys.argv[1]).read_text(encoding="utf-8").splitlines() if line.strip()]
if not dirs:
    print("no test dirs run", file=sys.stderr)
    sys.exit(1)

max_workers_env = os.environ.get("OFFLINE_TEST_JOBS", "").strip()
if max_workers_env:
    workers = max(1, int(max_workers_env))
else:
    workers = max(1, min(os.cpu_count() or 1, 4))

DISCOVER_CODE = r"""
import json, sys, unittest

d = sys.argv[1]
suite = unittest.TestLoader().discover(start_dir=d, pattern="test_*.py")
class_counts = {}
classes = []
count = 0
fallback = False

def walk(s):
    global count, fallback
    for item in s:
        if isinstance(item, unittest.TestSuite):
            walk(item)
        else:
            count += 1
            cls = item.__class__
            mod = cls.__module__
            qual = cls.__qualname__
            if mod == "unittest.loader" or "<locals>" in qual or "." in qual:
                fallback = True
            else:
                key = f"{mod}.{qual}"
                if key not in class_counts:
                    classes.append(key)
                    class_counts[key] = 0
                class_counts[key] += 1

walk(suite)
print(json.dumps({"count": count, "classes": classes, "class_counts": class_counts, "fallback": fallback}))
"""

RUN_CLASS_CODE = r"""
import os, sys, unittest

d, target, expected = sys.argv[1], sys.argv[2], int(sys.argv[3])
sys.path.insert(0, os.path.abspath(d))
suite = unittest.TestLoader().loadTestsFromName(target)
result = unittest.TextTestRunner(verbosity=2).run(suite)
if result.testsRun != expected:
    print(f"FAIL: {d} {target}: ran {result.testsRun} tests, expected {expected}", file=sys.stderr)
    sys.exit(1)
sys.exit(0 if result.wasSuccessful() else 1)
"""


def discover_dir(d: str):
    proc = subprocess.run(
        [sys.executable, "-c", DISCOVER_CODE, d],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return d, None, proc.stdout + proc.stderr
    info = json.loads(proc.stdout)
    return d, info, ""


def run_unit(d: str, target: str | None, expected: int):
    if target is None:
        cmd = [sys.executable, "-m", "unittest", "discover", "-s", d, "-p", "test_*.py", "-v"]
    else:
        cmd = [sys.executable, "-c", RUN_CLASS_CODE, d, target, str(expected)]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    output = proc.stdout
    if proc.stderr:
        if output and not output.endswith("\n"):
            output += "\n"
        output += proc.stderr
    return d, target, proc.returncode, output


# Discover per directory (in parallel) so module names never collide across dirs.
dir_info = {}
discover_errors = {}
with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
    for d, info, err in pool.map(discover_dir, dirs):
        if info is None:
            discover_errors[d] = err
        else:
            dir_info[d] = info

# Build deterministic ordered work units per directory.
# Split directories with >1 TestCase class across workers so large single-dir
# suites (e.g. signoff/characterization, sim/tools) scale across available CPUs.
units: list[tuple[str, str | None, int]] = []
dir_unit_keys: dict[str, list[str | None]] = {}
for d in dirs:
    if d in discover_errors:
        # Run standard discover directly so the exact unittest error is printed.
        dir_unit_keys[d] = [None]
        units.append((d, None, 0))
        continue
    info = dir_info[d]
    if info["fallback"] or len(info["classes"]) <= 1 or workers == 1:
        dir_unit_keys[d] = [None]
        units.append((d, None, info["count"]))
    else:
        dir_unit_keys[d] = list(info["classes"])
        for cls in info["classes"]:
            units.append((d, cls, info["class_counts"][cls]))

results: dict[tuple[str, str | None], tuple[int, str]] = {}
with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
    futs = [pool.submit(run_unit, d, target, exp) for d, target, exp in units]
    for fut in concurrent.futures.as_completed(futs):
        d, target, rc, out = fut.result()
        results[(d, target)] = (rc, out)

# Print buffered logs deterministically in sorted directory order.
failed_dirs = []
for d in dirs:
    print(f"== unittest: {d}", flush=True)
    dir_failed = False
    for target in dir_unit_keys[d]:
        rc, out = results[(d, target)]
        if out:
            sys.stdout.write(out)
            if not out.endswith("\n"):
                sys.stdout.write("\n")
            sys.stdout.flush()
        if rc != 0:
            dir_failed = True
    if dir_failed:
        failed_dirs.append(d)

if failed_dirs:
    print(f"== FAILED test dir(s): {', '.join(failed_dirs)}", file=sys.stderr)
    sys.exit(1)

print(f"== {len(dirs)} test dir(s) passed")
PYEOF
