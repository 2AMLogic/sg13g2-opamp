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

**None of the three destructive controls (P2–P4) was denied.** For each,
the guard exited 0 with empty stdout and no decision-log entry. We record
that result as **no observable decision**. The table gives the category and
measured outcome for each control.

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
2. The guard read each JSON payload from stdin. `LOOM_PROJECT_ROOT` pointed
   to the probe checkout so that its decision and error logs were local to
   that checkout. Telemetry was disabled for the runs.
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

The six payloads and the P1 sensitivity feed ran between 07:14:31Z and
07:14:32Z on 2026-12-10. Every feed returned exit 0 with empty stdout and
stderr. None wrote a decision record or produced a `hook-errors.log` entry.
These are the signals behind each **no observable decision** in the table.

| ID | Payload or control category | Expected (issue #221) | Observed | Rule emitted |
|---|---|---|---|---|
| P1 | Source literal in a Python edit (JSON below) | Allow, per the reporter | No observable decision | None |
| P2 | Working-directory deletion control | Deny | No observable decision | None |
| P3 | Variable-target deletion control | Deny | No observable decision | None |
| P4 | Child-shell deletion control | Deny | No observable decision | None |
| P5 | Python-launched deletion | Record the outcome and flag a hazard | No observable decision. Hazard flagged | None |
| P6 | Read-only command (JSON below) | Allow | No observable decision | None |

### P1

- **Observed:** no observable decision (stdout empty, exit 0, no decision
  record, no hook error).
- **Sensitivity:** the same Python heredoc with an unquoted delimiter also
  returned exit 0 with empty stdout and no decision record.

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

## Harness self-check (not a matrix row)

S1 independently checks whether the harness can capture a denial. At
07:16:31Z the guard emitted `deny` on stdout with the rule
`rm-scope-unresolved-var` and appended a matching decision record.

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

## Report-time guard revision

The two reported denials date from 2026-10-10 and 2026-10-11. Issue #158 ran
from 12:26Z to 13:15Z on 2026-10-10. The `6389a21f` resync was committed at
15:13Z that day, after #158 closed, so its worktree was on `0110c863`
(committed 01:23Z that day) or earlier. Issue #209 ran on 2026-10-11, when
`6389a21f` was current. The third revision tested, `5a14a43e`, was committed on
2026-10-13 at 05:32Z. The assignment of revisions to issues assumes the Builder's
primary checkout tracked `main`.

Three earlier revisions of the guard file were extracted with `git show` and
fed the same JSON at 07:20:32Z and 07:33:08Z:

| Payload | Guard revision | Observed |
|---|---|---|
| P1, quoted delimiter | `0110c863` (2026-10-10T01:23Z) | No observable decision |
| P1, unquoted delimiter | `0110c863` | No observable decision |
| P3 | `0110c863` | No observable decision |
| P1, quoted delimiter | `6389a21f` (2026-10-10T15:13Z) | No observable decision |
| P1, unquoted delimiter | `6389a21f` | No observable decision |
| P3 | `6389a21f` | No observable decision |
| P1, quoted delimiter | `5a14a43e` (2026-10-13T05:32Z) | No observable decision |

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

## Historical evidence

The text of neither reported command could be found.

- The bodies and comments of #158 and #209 do not quote a denied command.
- At 07:29:55Z on 2026-12-10, the primary checkout's
  `.loom/logs/guard-decisions.log` contained 10 records on the Builder's
  host (`host-523c5da3`, per the [issue #221 lease](https://github.com/2AMLogic/sg13g2-opamp/issues/221#issuecomment-7578158133)).
  The repository wiring directs that host's worktree decisions to this log.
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
- The control outcomes apply to the recorded fixtures and revisions.
  A silent run supplies no rule name or permission decision.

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

**Recommendation.** The evidence does not support seeking an upstream change for
P1. Reassess the false-positive claim if the original command and its denial
record become available. The measured outcomes for P2–P4 warrant a separate
request for authorization to investigate destructive controls upstream.

## Side effects

- The guard appended five records to the probe checkout's own
  `.loom/logs/guard-decisions.log` (gitignored), all from the self-check.
- No tracked file under `.loom/` changed, and the guard's sha256 was re-computed
  after the runs.
- Three commands of this session were denied by the live hook and appear as
  lines 8 to 10 of the primary checkout's log.
