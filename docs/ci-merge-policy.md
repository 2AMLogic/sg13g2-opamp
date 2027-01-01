# Merge policy: what stands between a green PR and a red `main`

Decided 2026-12-24 in #740, after the red `main` of #734. This file is the
record of that decision: what closes the gap, what it costs, what it does not
cover, and what to do when `main` goes red anyway.

## The gap

A PR's CI run tests "base + this PR", where base is `main` as it was when the
run started. The `required-checks` ruleset requires the three `signoff.yml`
jobs with `strict_required_status_checks_policy: false`, so a PR may merge on
a run against an older base. Nothing re-tests a PR against the `main` that
exists after another PR lands.

Git does not help: it reports a conflict only when two PRs edit the same
lines. An incompatibility between a definition in one PR and a use of it in
another is semantic, and both PRs merge cleanly.

Incident (#734): PR #729 added a sixth call of
`signoff/characterization/records.py::_carry_ngspice_version` in the old
shape; PR #731 changed that helper's parameter list and its other five call
sites. Each PR's CI was green on its own head. #729 merged at 06:15 UTC, #731
at 06:27, and the resulting tree `6d10896b` raised `TypeError` on every build
selecting the batch input-CMR record.

## What each checkpoint sees

| Checkpoint | Tree it tests | Cost per run |
|---|---|---|
| PR CI (`signoff.yml` on `pull_request`) | base at run start + PR head | about 12 minutes wall; the signoff offline test step alone is 8 to 10 |
| `merge.treeChecks` gate (this decision) | the real merge tree: current `main` + PR head | about 2 seconds, on the merging host |
| Push-to-`main` CI | the tree that landed | 12 minutes, after the fact |

The repository is public, so GitHub-hosted runner minutes are not billed. The
price of a CI run is latency and serialization, not money.

## What the incident cost

Measured from the `signoff.yml` runs of 2026-12-24:

- `main` was red from 06:27 (`6d10896b`) to 07:20 (`1ac56207`, the fix): 53
  minutes, two failed push runs (`6d10896b`, `d9ec089b`).
- Two unrelated PRs went red with it, because their CI merges the same base:
  `feature/issue-730` (06:44) and `docs/guide-update-20261224-070427` (07:05).
- Detection took 9.5 minutes: the push run on `6d10896b` started at 06:27 and
  its "Signoff offline tests" step failed at 06:36. The fast offline checks
  before it passed, because none of them selects the broken path.
- The fix was a triage issue, a fix PR and a review (#734, #738).

## Decision

**Adopted: a pre-merge tree check.** `.loom/config.json` declares

```json
"merge": { "treeChecks": ["python3 scripts/check_call_signatures.py"] }
```

so `merge-pr.sh` (the one sanctioned merge path) runs the signature check
directly on the merge tree of current `main` + PR head before every merge,
and refuses the merge when it fails. This is the only merge tree check.
Before installing the pinned `klt`, the `signoff` job runs
[`scripts/check-offline.sh`](../scripts/check-offline.sh). Local
`pnpm check:ci` runs the same script. Both check signatures before test
discovery.

The check parses every module under `sim/`, `signoff/`, `scripts/`, `layout/`
and `design/` and compares each call it can resolve with certainty against the
parameter list it resolves to. It reports a call whose target accepts neither
the positional count nor the keyword names given. What it cannot resolve it
skips, never guesses: a name bound in an enclosing scope, a definition with an
unknown decorator, a name also bound by an assignment, a `*args`/`**kwargs`
argument with nowhere to go, a module it cannot locate. Its contract and its
limits are in the module docstring; its tests are
`scripts/tests/test_check_call_signatures.py`.

Why this remedy and not the others:

| Remedy | Effect | Cost here | Verdict |
|---|---|---|---|
| Tree check (adopted) | Blocks the incident's class, in either merge order, before it lands | about 2 s per merge; no CI run; no protected setting | adopted |
| Strict up-to-date base (ruleset `strict_required_status_checks_policy: true`) | Re-tests every PR against the current `main` before merge; catches every class | Every merge makes every other open PR stale: each needs an update and a fresh 12-minute run, and merges serialize behind those runs. 15 PRs merged on 2026-12-24 between 00:11 and 07:52 UTC, four of them within 26 minutes | not now: operator-only setting, and the throughput price is paid on every merge against a class a 2-second check covers |
| GitHub merge queue | As strong as the strict base, batched | Same full suite per group (8 to 10 minutes of signoff offline tests), plus the enablement prerequisites in `.loom/docs/merge-queue-ci.md`; operator-only | not now: the escalation path if the strict base is ever needed |
| Re-run the signoff suite on the merge tree at merge time | Catches every class the suite covers | The suite takes 8 to 10 minutes on CI and did not finish within 560 s on a loaded worker (the #740 curation); `merge.treeChecks` is for checks that take seconds (default timeout 120 s) | rejected: every merge would stall the queue |
| Accept the exposure, rely on the push run | Nothing changes | Zero prevention; each occurrence costs a red `main`, red CI on unrelated open PRs, and a triage/fix/review cycle (53 minutes and four red runs in #734) | the fallback, not the policy |

## Demonstration: the #734 replay

The gate was replayed through `loom-daemon merge-pr tree-checks --dry-run`
against a local copy of the history, with the checker added to each base:

| Merge replayed | Merge tree | Result |
|---|---|---|
| #731 onto the `main` that holds #729 (the incident, 06:27) | `6d10896b` + checker | **blocked**, exit 1, 1.8 s |
| #729 onto a `main` that holds #731 (the other order) | same content | **blocked**, exit 1 |
| #731 onto the fixed `main` (`1ac56207`) | clean | clean, exit 0, 2.1 s |
| The incident merge under the config before this change | not built | clean without running: no checks declared |

The refusal names the call and the definition:

```
FAIL signoff/characterization/records.py:695: _carry_ngspice_version(key, src, f'ngspice-{icmr_klt_pop['version']}', 'the pin…: takes at most 6 positional argument(s) but 7 were given (defined at signoff/characterization/records.py:268)
```

Run directly on extracted trees, the check fails on `6d10896b` and passes on
`1ac56207` (1.4 s each). Over the 150 first-parent commits of `main` up to
`1ac56207` (back to 2026-11-24) it flags exactly the two that carried the
breakage (`6d10896b`, `d9ec089b`) and nothing else. On `1ac56207` it resolves
3367 calls in 135 modules. Pointed at code it was not written against, Python
3.12's standard library (588 modules) and this host's `dist-packages` (4231
modules), it reports nothing.

## Operating the gate

- **It runs where `merge-pr.sh` runs**, with the merge tree as the working
  directory and a scrubbed environment (`PATH`, `HOME`, `CI=1`,
  `LOOM_MERGE_TREE_CHECK=1`). It needs `python3` on `PATH` and nothing else.
- **It is live from the first merge after this change lands**: the command
  list is read from the merging checkout's `.loom/config.json`, and the check
  that runs is the merge tree's copy of the script.
- **A failing check refuses the merge** before the merge API is called, prints
  the output above and posts a "Merge Blocked: Tree Check Failed" comment on
  the PR. The remedy is in the PR, not in the gate: bring the branch up to
  date (`loom-daemon branch-update apply`), fix the call the refusal names,
  push. `--allow-red-tree` is the operator's bypass and records an audit
  comment.
- **A gate that cannot run also refuses** (exit 2): a merge tree that cannot
  be built, a `python3` that is missing, or a `loom-daemon` that predates the
  `tree-checks` verb (the worker image's 0.20.176 has it). The refusal names
  the cause; the fix is on the host, never a bypass.
- **A false block is a bug in the check.** Narrow the check and add the shape
  to its tests; do not make a habit of `--allow-red-tree`.

## What it does not catch

A change that keeps a callable's arity: a renamed key inside a dict, a
changed return shape, a changed exception. A mismatch on an attribute call
(`obj.method(...)`), which includes every method of every class. A module
whose directory the check cannot derive from the importing file (its own
directory, or one the file puts on `sys.path` by a `__file__`-relative
expression). A definition with a decorator the check does not know. A
conflict between non-Python files. For all of these the push-to-`main` run is
still the only detector.

## When `main` goes red anyway

1. Read the failing step of the push run on `main`.
2. Compare the last merges: `git log --first-parent -3 main`. When two of them
   touch the same helper, one its definition and the other a use, it is this
   class again.
3. Fix forward as #738 did: repair the use, and add a test that binds the two
   together so the path is selected.
4. Run `python3 scripts/check_call_signatures.py` on the broken tree. If it
   flags nothing, the conflict is outside its reach: file an issue with the
   shape, so this check can be widened or this policy revisited.
5. If such a conflict lands more than once, the next step is the strict base
   or the merge queue. Both are ruleset changes, which an agent does not make:
   open an issue for the operator naming the setting
   (`strict_required_status_checks_policy: true` on the `required-checks`
   ruleset, or the merge queue per `.loom/docs/merge-queue-ci.md`) and the
   throughput cost stated above.
