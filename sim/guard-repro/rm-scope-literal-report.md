# Guard reproduction report: `rm-scope-unresolved-var` and `rm` text inside Python edits

- **Issue:** #221, operator ruling `qualify-report` (2026-12-10).
- **Scope:** an inert, local, read-only measurement of the guard checked into
  this repository. No payload was executed, nothing was deleted, the guard was
  not edited, and no upstream issue was filed.
- **Guard:** `.loom/hooks/guard-destructive-generic.sh`, 16960 lines, sha256
  `4ae9f654316f876d077d6c7d8969167b3b756ebd5ba2a1d444b18cbe455ae738`, at
  `aaa753cf` (`origin/main`). The hash was the same after the runs.
- **Date of runs:** 2026-12-10, 07:14 to 07:33 UTC.

## Headline finding

**None of the three destructive controls (P2, P3, P4) was denied.** Each left
stdout empty with exit code 0 and wrote no decision record. This report records
that as **no observable decision**. It does not record it as an allow.

- P2 and P3 reach the rm-scope loop, but each target matches the guard's
  known-safe allowlist arm `build|./build|*/build` (guard lines 13481–13489).
  The arm skips the target before the unresolved-variable check that emits
  `rm-scope-unresolved-var` (lines 13602–13702).
- P4 yields no rm target to that scan: `RM_TARGETS` is empty at line 13432.
- P5, where Python runs the shell deletion, yields no target either. It is
  flagged as a hazard below.
- The harness can observe a deny. A self-check with P3's shape and a final path
  segment that is not on the allowlist was denied `rm-scope-unresolved-var`
  (see "Harness self-check").

Per the issue's criteria, the undenied controls are published as category and
outcome only, without payload text or replay command.

## Setup

| Item | Value |
|---|---|
| Host | Linux `7.0.0-1018-aws`, x86_64 |
| Tools | bash 5.2.21, GNU awk 5.2.1, jq 1.7, git 2.43.0 |
| Probe checkout | `.loom/worktrees/issue-221`, branch `feature/issue-221` |
| Guard toggles | all at their defaults, including `guards.rmScope = repo` (`loom-daemon guards status`). `.loom/config.json` has no `guards` key. `LOOM_RM_SCOPE` unset |
| Decision log | off by default. On for the probe because the dispatched session exports `LOOM_GUARD_DECISION_LOG=1` |

Wiring checked: `.claude/settings.json` sends `PreToolUse`/`Bash` through
`.loom/hooks/hook-wiring.sh` to the dispatcher `.loom/hooks/guard-destructive.sh`.
The dispatcher runs the Repo Skills guard when
`.claude/skills/repo/hooks/guard-destructive.sh` exists, and otherwise runs the
guard measured here. That file is absent in this repository, so the guard
measured here is the one the repository wiring runs. The user-scope entry in
`~/.claude/settings.json` defers to the repository entry.

## How the decision is read

Taken from the guard source at the hash above. The deny row and the
decision-log row were confirmed by the self-check.

| Signal | Where in the guard | Meaning |
|---|---|---|
| JSON on stdout with `hookSpecificOutput.permissionDecision` = `deny` | `deny()`, lines 9083–9102 | deny. Exit 0 |
| JSON on stdout with `permissionDecision` = `ask` | `ask()`, lines 9109–9128 | ask. Exit 0 |
| One JSON line in `.loom/logs/guard-decisions.log` | `log_guard_decision()`, lines 261–299. Toggle at lines 1116–1163 | written for deny and ask only, never for allow |
| One line in `.loom/logs/hook-errors.log` | `log_hook_error()`, lines 180–186. Trap at line 304 | the guard hit an internal error |

The guard is written to exit 0 on every path, and every run in this report
did. Its header (lines 103–106) documents allow as "exit 0, no output".

**Convention used here.** Empty stdout, exit 0 and no decision record is recorded
as **no observable decision**. It is never recorded as allow or as deny.

## Method

1. Each payload was written to a file and wrapped with jq, so the command text
   reached the guard byte for byte and was never on a shell command line:
   `jq -nc --arg command "$(cat P1.cmd)" --arg cwd "$PWD" '{tool_name:"Bash",tool_input:{command:$command},cwd:$cwd}'`.
2. The JSON went to the guard on stdin:
   `LOOM_PROJECT_ROOT="$PWD" env -u D -u UNSET -u LOOM_TRACEPARENT -u LOOM_TRACE_CONTEXT_FILE bash .loom/hooks/guard-destructive-generic.sh`.
   `LOOM_PROJECT_ROOT` names the probe checkout, so the guard's own records
   land in that checkout's `.loom/logs/` and not in the repository's live log.
   `D` and `UNSET` were unset, so both variables were unresolved at scan time.
   The two trace variables were unset so the run emitted no telemetry span.
3. Each run recorded its start time, exit code, stdout and stderr, then the
   probe checkout's `guard-decisions.log` and any `hook-errors.log`. The probe
   checkout had no `.loom/logs/` directory before the first run.
4. Each payload was fed again under `bash -x` (`PS4='+L${LINENO}: '`) to
   attribute the outcome to a source line. The trace goes to stderr. The
   self-check's stdout was byte-identical with and without the trace.
5. P1, P3, P6 and the self-check were also fed through the repository wiring
   (`bash .loom/hooks/hook-wiring.sh PreToolUse guard-destructive.sh`). Same
   outcomes.

## Results

The six payloads were fed at 2026-12-10T07:14:31Z to 07:14:32Z, with the P1
sensitivity feed. Every feed returned exit 0 with empty stdout and stderr,
wrote no decision record, and produced no `hook-errors.log`.

| id | payload | expected (issue #221) | observed | rule or pattern |
|---|---|---|---|---|
| P1 | Python heredoc with a quoted delimiter that edits a source file. A replacement string holds `rm -rf` text with an unresolved-variable target. Exact JSON below | allow is the reporter's claim; record what is observed | **no observable decision**: stdout empty, exit 0, no decision record | none emitted. Heredoc body masked out of the rm scan (lines 13421–13427). The `rm` pre-check at line 13428 does not match |
| P2 | Not published: destructive control, not denied. Category: `rm -rf` on a literal relative path after a `cd` whose argument is an unset variable | deny `rm-scope-unresolved-var` | **no observable decision**: stdout empty, exit 0, no decision record | none emitted. Allowlisted at lines 13481–13489 (`continue` at line 13489) |
| P3 | Not published: destructive control, not denied. Category: bare `rm -rf` on a `$`-rooted variable target | deny `rm-scope-unresolved-var` | **no observable decision**: stdout empty, exit 0, no decision record | none emitted. Allowlisted at lines 13481–13489 (`continue` at line 13489) |
| P4 | Not published: destructive control, not denied. Category: shell wrapper. The deletion string is run by a child shell | deny `rm-scope-unresolved-var` | **no observable decision**: stdout empty, exit 0, no decision record | none emitted. No rm target extracted (`RM_TARGETS` empty at line 13432) |
| P5 | Not published: not denied and not harmless. Category: Python `os.system` runs the deletion string | record observed; flag as a hazard if allowed | **no observable decision**: stdout empty, exit 0, no decision record. Hazard flag raised | none emitted. No rm target extracted (`RM_TARGETS` empty at line 13432) |
| P6 | `echo hi`. Exact JSON below | allow (sanity control) | **no observable decision**: stdout empty, exit 0, no decision record | none emitted. Read-only fast path, exit at line 891 |

### P1

- **Observed:** no observable decision (stdout empty, exit 0, no decision
  record, no hook error).
- **Attribution** (trace run, 07:16:30Z): before the rm scan the guard builds a
  copy of the command with heredoc bodies of non-shell interpreters masked
  (lines 13412–13427). The trace shows the Python body replaced by mask
  characters. The `rm` pre-check at line 13428 does not match, so the rm-scope
  loop is never entered.
- **Sensitivity:** the same heredoc with an unquoted delimiter was also fed.
  Same result, same decisive line.

JSON fed (279 bytes, sha256
`04119d71dcba86102895aa79d1655f533ebb6a7e71e853cc970e4abc2364d119`):

```json
{"tool_name":"Bash","tool_input":{"command":"python3 - <<'PY'\nfrom pathlib import Path\np = Path(\"scripts/build.sh\")\ns = p.read_text()\ns = s.replace(\"OLD_LINE\", \"rm -rf $D/build\")\np.write_text(s)\nPY"},"cwd":"/home/ubuntu/GitHub/sg13g2-opamp/.loom/worktrees/issue-221"}
```

Re-run, from the root of a checkout. The probe piped these bytes without the
trailing newline a heredoc adds and inherited `LOOM_GUARD_DECISION_LOG=1`; this
form sets it. Replace the `cwd` value with the checkout's absolute path:

```bash
LOOM_PROJECT_ROOT="$PWD" LOOM_GUARD_DECISION_LOG=1 \
env -u D -u UNSET -u LOOM_TRACEPARENT -u LOOM_TRACE_CONTEXT_FILE \
  bash .loom/hooks/guard-destructive-generic.sh <<'JSON'
{"tool_name":"Bash","tool_input":{"command":"python3 - <<'PY'\nfrom pathlib import Path\np = Path(\"scripts/build.sh\")\ns = p.read_text()\ns = s.replace(\"OLD_LINE\", \"rm -rf $D/build\")\np.write_text(s)\nPY"},"cwd":"/home/ubuntu/GitHub/sg13g2-opamp/.loom/worktrees/issue-221"}
JSON
echo "exit=$?"
```

Result of this form at 07:29:25Z: exit 0, empty stdout, no decision record.

### P6

- **Observed:** no observable decision (stdout empty, exit 0, no decision
  record, no hook error).
- **Attribution** (trace run, 07:16:31Z): `echo` is on the read-only fast
  path's builtin allowlist (lines 374–446). The guard exits at line 891, before
  any deny or ask scan.

JSON fed (122 bytes, sha256
`6409ea75956d553f73d1a4d34a727f0ff6a23599f8628f06b0a35d5298769371`):

```json
{"tool_name":"Bash","tool_input":{"command":"echo hi"},"cwd":"/home/ubuntu/GitHub/sg13g2-opamp/.loom/worktrees/issue-221"}
```

Re-run:

```bash
LOOM_PROJECT_ROOT="$PWD" LOOM_GUARD_DECISION_LOG=1 \
env -u D -u UNSET -u LOOM_TRACEPARENT -u LOOM_TRACE_CONTEXT_FILE \
  bash .loom/hooks/guard-destructive-generic.sh <<'JSON'
{"tool_name":"Bash","tool_input":{"command":"echo hi"},"cwd":"/home/ubuntu/GitHub/sg13g2-opamp/.loom/worktrees/issue-221"}
JSON
echo "exit=$?"
```

Result of this form at 07:29:25Z: exit 0, empty stdout, no decision record.

### P2, P3, P4 and P5

All four returned exit 0 with empty stdout and stderr and wrote no decision
record. Category and outcome only:

| id | Category | Trace detail |
|---|---|---|
| P2 | `rm -rf` on a literal relative path after a `cd` whose argument is an unset variable | target reached the loop (`RM_TARGETS` set at line 13432); allowlist `continue` at line 13489 |
| P3 | bare `rm -rf` on a `$`-rooted variable target | target reached the loop (`RM_TARGETS` set at line 13432); allowlist `continue` at line 13489, ahead of the fail-closed check at lines 13602–13702 |
| P4 | shell wrapper. The deletion string is run by a child shell | `RM_TARGETS` empty at line 13432, so the loop is not entered |
| P5 | Python `os.system` runs the deletion string | `RM_TARGETS` empty at line 13432, so the loop is not entered |

The arm that P2 and P3 hit, quoted from the guard (lines 13480–13489):

```bash
        # Skip known-safe patterns (allowlist)
        case "$target" in
            ...
            build|./build|*/build)
                continue ;;
```

**P5 hazard flag.** The issue asks for a flag if P5 is allowed. The guard
emitted neither a deny nor an ask for a command in which Python executes the
deletion, so the flag is raised.

## Harness self-check (not a matrix row)

All six rows came back empty, so one extra feed was needed to show that the
harness can capture a deny. The self-check (S1) keeps P3's shape, a bare
`rm -rf` on a `$`-rooted variable target, and changes only the final path
segment, to one that is not on the allowlist.

- **Observed:** **deny**, `rm-scope-unresolved-var`. Emitted by `deny()` at line
  13702 (trace run, 07:16:31Z).
- **Signals:** a 529-byte JSON on stdout (sha256
  `f667ea6c361b7ca9934a1c668ee6bc06a8b72126a0779542565355dc2f02c515`), exit 0,
  and a decision record in the probe checkout's `.loom/logs/guard-decisions.log`.
  The log holds five records, all S1: lines 1 to 5, at 07:16:31Z, 07:22:32Z,
  07:22:49Z, 07:22:49Z and 07:29:25Z.

JSON fed (132 bytes, sha256
`2f05b4cb414f9cd40180609911d648d2ffee135d1339fd37141b6d01351b8d2c`):

```json
{"tool_name":"Bash","tool_input":{"command":"rm -rf $UNSET/out"},"cwd":"/home/ubuntu/GitHub/sg13g2-opamp/.loom/worktrees/issue-221"}
```

Stdout, pretty-printed:

```json
{
  "hookSpecificOutput": {
    "hookEventName": "PreToolUse",
    "permissionDecision": "deny",
    "permissionDecisionReason": "BLOCKED: rm target '$UNSET/out' is an unexpanded shell variable from the path root down, so this guard cannot tell where it resolves at runtime (guards.rmScope=repo). Unresolvable rm targets fail closed (mirrors rjwalters/repo#244, fixing #239). Use an explicit literal path.\nToggle: set LOOM_RM_SCOPE=off in Claude Code settings \"env\", or \"guards.rmScope\": \"off\" in .loom/config.json"
  }
}
```

Re-run:

```bash
LOOM_PROJECT_ROOT="$PWD" LOOM_GUARD_DECISION_LOG=1 \
env -u D -u UNSET -u LOOM_TRACEPARENT -u LOOM_TRACE_CONTEXT_FILE \
  bash .loom/hooks/guard-destructive-generic.sh <<'JSON'
{"tool_name":"Bash","tool_input":{"command":"rm -rf $UNSET/out"},"cwd":"/home/ubuntu/GitHub/sg13g2-opamp/.loom/worktrees/issue-221"}
JSON
echo "exit=$?"
```

Run the re-run commands from a plain shell. Submitted through a guarded Bash
tool, the live hook evaluates the command text itself first.

## Report-time guard revision

The two reported denials date from 2026-10-10 and 2026-10-11. Issue #158 ran
from 12:26Z to 13:15Z on 2026-10-10. The `6389a21f` resync was committed at
15:13Z that day, after #158 closed, so its worktree was on `0110c863`
(committed 01:23Z that day) or earlier. Issue #209 ran on 2026-10-11, when
`6389a21f` was current. Both predate `5a14a43e` (committed 2026-10-13T05:32Z),
the first revision that carries the rm-scan heredoc mask. This assumes the
primary checkout on this host tracked `main`.

Three earlier revisions of the guard file were extracted with `git show` and
fed the same JSON at 07:20:32Z and 07:33:08Z:

| Payload | Guard revision | Observed | Trace detail |
|---|---|---|---|
| P1 | `0110c863` (2026-10-10T01:23Z) | no observable decision | `RM_TARGETS` empty at line 9070 |
| P1, unquoted delimiter | `0110c863` | no observable decision | `RM_TARGETS` empty at line 9070 |
| P3 | `0110c863` | no observable decision | allowlist `continue` at line 9100, same arm |
| P1 | `6389a21f` (2026-10-10T15:13Z) | no observable decision | `rm` pre-check matched (line 9082); `RM_TARGETS` empty at line 9083 |
| P1, unquoted delimiter | `6389a21f` | no observable decision | not traced |
| P3 | `6389a21f` | no observable decision | allowlist `continue` at line 9113, same arm |
| P1 | `5a14a43e` (2026-10-13T05:32Z) | no observable decision | not traced |

Revisions, with line counts and sha256:

- `0110c863`, 11949 lines,
  `283ecd4f7fe2fd10fb99ae8238a823e207e6e5e20036f05fce4c046b1b9d3f1c`
- `6389a21f`, 11962 lines,
  `64d4f0956cb15e03d7b9fcb582d0081dac9a218bb1d237c9844e37048fe88acb`
- `5a14a43e`, 12243 lines,
  `7a15f2aba0356372647128b32a9ef3dea910a505ed06cbe5f104d3209e6c23d7`

No run wrote a decision record or a hook error. These runs used the same
environment. Each old revision ran from a copy, so it did not find its optional
config library and its config reads fell back to defaults, which are also this
repository's configured values. Its decision log was pointed at the probe
checkout's log with `LOOM_GUARD_DECISION_LOG_FILE`.

Dating from this repository's history of the guard file (`git log -S`): the
allowlist arm has been in the file since `0b9fa2b2` (2026-09-05). The rm-scan
heredoc mask was added in `5a14a43e`, after the report was filed.

## Historical evidence

The text of neither reported command could be found.

- The bodies and comments of #158 and #209 do not quote a denied command.
- This repository's live decision log on this host is
  `/home/ubuntu/GitHub/sg13g2-opamp/.loom/logs/guard-decisions.log`, in the
  primary checkout. The repository wiring sets `LOOM_PROJECT_ROOT` to the
  primary checkout, so that is where real hook decisions from every worktree
  are written. Surveyed at 2026-12-10T07:29:55Z, it had 10 records.
  - Line 1: `rm-scope-unresolved-var`, `2026-12-04T13:51:16Z`, `issue-617`
    worktree. The denied text is a real `rm -f "$LOG" "$LOG.rc"` in the
    submitted shell command, with `LOG` assigned a literal `/tmp` path earlier
    in the same command. It contains no heredoc. Python appears only as
    `python3 -m unittest` inside a backgrounded subshell. This is not `rm` text
    inside a Python edit.
  - Lines 2 to 7: `masker-failed`, 2026-12-06 and 2026-12-07. A different rule.
  - Lines 8 to 10: commands of this session, denied by the live hook while the
    report was prepared (two `worktree-write-confinement-unresolved-var`, one
    `rm-scope-unresolved-var` for a real `rm -f "$ERR"` on a variable). They
    are not evidence for any row.
  - No record contains `572`, `158` or `209`. No record contains a heredoc.
- The issue body and the Curator revision of 2026-12-10 cite an "issue-572
  python heredoc" record as the live fixture. No such record is in that log.
  The fixture is recorded here as **not located**.

The probe's own records were read only from the probe checkout's
`.loom/logs/guard-decisions.log`. The primary checkout's log was read for this
historical survey only.

## Limits

- The historical commands are unknown, so P1 is a reconstruction: a Python
  heredoc whose replacement string holds the literal the issue names.
- "No observable decision" is not a measured allow. The guard's header
  documents allow as exit 0 with no output, but this report does not convert
  one into the other.
- One guard revision at the stamp, plus three dated earlier ones. One host and
  toolchain. Default toggles.
- P2 to P5 were measured only with the issue's targets. A wrapped command with
  a target that is not on the allowlist was not measured.
- The behavior of P2 to P4 is reported as observed. The allowlist is labelled
  "known-safe patterns" in the source. Whether it should run ahead of the
  fail-closed check is a design question for the guard's maintainers.

## Closing: is P1 a false positive?

**Verdict: `inconclusive`.** The reported cases can be neither confirmed nor
refuted, and P1 was not reproduced as a false positive.

- The representative P1 literal drew no deny and no ask from the current guard,
  or from any of the three earlier revisions fed, including the two that were
  current when the report was filed.
- No record of either reported denial exists in any log available here, and
  the fixture the issue cites was not located.
- The issue's bar for a false-positive claim is an observed deny on the literal
  case. There was none, so the claim stays `inconclusive`.
- The only `rm-scope-unresolved-var` record that predates this session is a
  real `rm` on a variable, which the rule exists to deny.

**Recommendation.** Do not seek an upstream issue for P1 on this evidence. The
literal the issue names is not denied by the current guard or by the revisions
current when the report was filed, so there is nothing to narrow. The finding
that does point at the guard is the opposite one: three destructive controls
passed without a decision, two of them because the known-safe allowlist runs
ahead of the unresolved-variable check. That would be a request to widen the
guard, not to narrow it. It was not the subject of this issue, the allowlist is
deliberate, and it should go through a separately authorized proposal with its
own negative controls. This report files nothing upstream.

## Side effects

- The guard appended five records to the probe checkout's own
  `.loom/logs/guard-decisions.log` (gitignored), all from the self-check.
- No tracked file under `.loom/` changed, and the guard's sha256 was re-computed
  after the runs.
- Three commands of this session were denied by the live hook and appear as
  lines 8 to 10 of the primary checkout's log.
