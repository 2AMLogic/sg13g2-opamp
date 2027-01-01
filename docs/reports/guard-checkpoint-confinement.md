# Guard checkpoint confinement: measured decisions for issue #222

Bounded local reproduction and report for the `worktree-write-confinement` denials
the sweep-212 audit recorded against main-checkout orchestration bookkeeping
(`mkdir .loom/sweep-checkpoint`, then `check-main-clean.sh --snapshot` under it).
Scope is the operator ruling of 2026-12-06 (`/fleet:decide` r27, option
`rewrite-local-report`): reproduce, measure, report. Nothing under `.loom/hooks/`
or `.loom/scripts/` is changed here, and no upstream proposal is filed.

Facts below are as of `cc8b9b60` (2026-12-06), the commit whose guard files were
measured; this report and the repro script add nothing under `.loom/`. A Loom
resync that changes either guard file invalidates the table; the recorded sha256
values say whether that has happened.

## What was measured

**Guard.** `.loom/hooks/guard-destructive.sh`, the PreToolUse hook every Bash tool
call passes through (`.claude/settings.json`, matcher `Bash`). It is a dispatcher:
it runs the canonical Repo Skills guard
`.claude/skills/repo/hooks/guard-destructive.sh` when that file passes four
probes, and otherwise the vendored
`.loom/hooks/guard-destructive-generic.sh`. This checkout has no canonical guard
(`.claude/skills/repo/hooks/` holds only `session-start-handoff.sh`), so the
vendored guard decided every row. The repro establishes that twice per run: by
repeating the dispatcher's probes, and by reading its traced `exec` line.

**Rows.** The issue's seven rows, plus one supplementary row, S1, that issues the
commands of rows 1 and 2 as a single compound command. Rows 1-6 and S1 run with
cwd at the main checkout. Row 7 runs the commands of rows 1-2 with cwd at a
managed worktree (reported as 7a and 7b).

**Columns.**

- `decision` is the hook's `hookSpecificOutput.permissionDecision`. An empty hook
  output is the allow a real session would get.
- `exit` is the hook's exit status. The hook contract is exit 0 with the decision
  on stdout.
- `decision tag` is the stable rule tag the guard passes to its `deny()` call
  (rjwalters/loom#3771), read from the guard's decision log through its documented
  `LOOM_GUARD_DECISION_LOG` / `LOOM_GUARD_DECISION_LOG_FILE` test seam
  (`guard-destructive-generic.sh:145-148`). An allow emits no decision and is not
  logged, so allow rows carry no tag.
- `hook layer` is the guard the dispatcher `exec`d for that row.
- `write-scan` says whether the command reached the guard's write-idiom
  extraction (`extract_write_targets()`, called only from the confinement block at
  `guard-destructive-generic.sh:12742`). `entered` means the guard resolved the
  command's write targets and judged them. `not-entered` means the guard never
  treated the command as a write.
- `resolved target` is the path the guard judged, relative to the main checkout.
- `deny/ask site` is the source line that issued the decision.

**Environment.** This checkout's hooks are copied into a throwaway git tree with
one managed worktree. `check-main-clean.sh` is copied too, at its real path, so
the payload's helper resolves as it would in the checkout. Each payload is
delivered as PreToolUse Bash JSON with `LOOM_PROJECT_ROOT` set, as
`hook-wiring.sh` passes it, under `env -i`, so no ambient `LOOM_*` variable or
toggle reaches the hook. All guard toggles are at their defaults;
`.loom/config.json` sets no `guards.*` key. The command is never executed; the
hook only parses it.

## Results

Measured 2026-12-06T22:19:49Z by the reproduction script, since retired (see
[Reproduce](#reproduce)); about six seconds, no network, nothing written to the
checkout.

- guard sha256: `.loom/hooks/guard-destructive.sh` =
  `f38065d74f4247e0397dd88cc6f081e6748ca9aa394e814164f13d1024b8c2f0`,
  `.loom/hooks/guard-destructive-generic.sh` =
  `5f2444d982320bc3a10ad8f4ad560966da0094bb9aca31fa45354fad57f26433`
- dispatcher layer: vendored `.loom/hooks/guard-destructive-generic.sh` (static
  probes and traced `exec` agree)
- controls: pass (row 3 denied with the confinement tag, row 7a scanned and
  allowed), so the allow rows below are decisions of a live guard, not of one
  failing open

| # | cwd | kind | command | exit | decision | decision tag | hook layer | deny/ask site | write-scan | resolved target | expected | status |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | main | reported | `mkdir -p .loom/sweep-checkpoint` | 0 | deny | `worktree-write-confinement` | `.loom/hooks/guard-destructive-generic.sh` | `guard-destructive-generic.sh:13138` | entered | `.loom/sweep-checkpoint` | deny | **match** |
| 2 | main | reported | `./.loom/scripts/check-main-clean.sh --snapshot .loom/sweep-checkpoint/main-clean-baseline.txt` | 0 | allow | `-` | `.loom/hooks/guard-destructive-generic.sh` | `-` | not-entered | `-` | deny | **not-reproduced** |
| 3 | main | negative-control | `echo x > src/probe.txt` | 0 | deny | `worktree-write-confinement` | `.loom/hooks/guard-destructive-generic.sh` | `guard-destructive-generic.sh:13138` | entered | `src/probe.txt` | deny | **match** |
| 4 | main | negative-control | `mkdir -p .loom/sweep-checkpoint/../../escape-dir` | 0 | deny | `worktree-write-confinement` | `.loom/hooks/guard-destructive-generic.sh` | `guard-destructive-generic.sh:13138` | entered | `escape-dir` | deny | **match** |
| 5 | main | negative-control | `./.loom/scripts/check-main-clean.sh --snapshot ../outside.txt` | 0 | allow | `-` | `.loom/hooks/guard-destructive-generic.sh` | `-` | not-entered | `-` | deny | **guard-gap** |
| 6 | main | negative-control | `touch .loom/sweep-checkpoint/../../ihp-sg13g2/probe` | 0 | allow | `-` | `.loom/hooks/guard-destructive-generic.sh` | `-` | not-entered | `-` | deny | **guard-gap** |
| 7a | worktree | control | `mkdir -p .loom/sweep-checkpoint` | 0 | allow | `-` | `.loom/hooks/guard-destructive-generic.sh` | `-` | entered | `.loom/worktrees/issue-1/.loom/sweep-checkpoint` | allow | **match** |
| 7b | worktree | control | `./.loom/scripts/check-main-clean.sh --snapshot .loom/sweep-checkpoint/main-clean-baseline.txt` | 0 | allow | `-` | `.loom/hooks/guard-destructive-generic.sh` | `-` | not-entered | `-` | allow | **match** |
| S1 | main | supplementary | `mkdir -p .loom/sweep-checkpoint && ./.loom/scripts/check-main-clean.sh --snapshot .loom/sweep-checkpoint/main-clean-baseline.txt` | 0 | deny | `worktree-write-confinement` | `.loom/hooks/guard-destructive-generic.sh` | `guard-destructive-generic.sh:13138` | entered | `.loom/sweep-checkpoint` | deny | **match** |

`expected` is the issue's hypothesis, not a verified value. `status` compares it
with the measured decision.

## Reading the rows

**Rows 1-2: row 1 reproduces, row 2 does not.**

`mkdir -p .loom/sweep-checkpoint` from the main checkout is denied with the
`worktree-write-confinement` tag, the tag named in the original report. The guard
normalizes the target to `<main>/.loom/sweep-checkpoint`, finds it inside the
main checkout and outside every worktree, and denies at
`guard-destructive-generic.sh:13138` with a reason that begins `BLOCKED:
Bash-tool write to '<main>/.loom/sweep-checkpoint' resolves to the main
repository checkout`. The reason also states that a gitignored path is not exempt,
so the `.gitignore` entry for `.loom/sweep-checkpoint/` changes nothing.

`check-main-clean.sh --snapshot .loom/sweep-checkpoint/main-clean-baseline.txt`
on its own is allowed. The command contains none of the write idioms the guard
looks for, so the confinement block is never entered and the guard returns no
decision. The original report describes this command as denied. The sweep-212
command text is not available in this checkout, so that cannot be checked against
telemetry here. Row S1 supports one explanation: issued as one compound command
with the `mkdir`, the whole command is denied with the same tag, judged on the
`mkdir` target.

**Negative controls 3-6: rows 3 and 4 hold, rows 5 and 6 do not.**

- Row 3, a source write in the main checkout, is denied with the confinement tag.
- Row 4 is denied, but not because it contains `..`. The guard collapses the
  traversal lexically, judges `<main>/escape-dir`, and denies it as a
  main-checkout write outside every worktree. The deny is keyed on the normalized
  target.
- Row 5, a path escape through the helper's `--snapshot` argument, is allowed.
- Row 6, a source-tree write via `touch` and traversal, is allowed.

Rows 5 and 6 are guard gaps. See the next section.

**Row 7: 7a is a real control, 7b is vacuous.**

From inside the managed worktree the `mkdir` is scanned, resolved to
`.loom/worktrees/issue-1/.loom/sweep-checkpoint`, and allowed as a write inside a
managed worktree, which is the designed behavior. The `--snapshot` command is
allowed there too, but it is never scanned, so 7b shows nothing about how the
guard judges that path. It passes for the same reason row 2 passes.

## Guard gaps observed (not fixed here)

Two of the four negative controls the issue required to stay denied are allowed.

- **Row 5.** `./.loom/scripts/check-main-clean.sh --snapshot ../outside.txt` from
  the main checkout would write `<main>/../outside.txt`, outside the repository.
  The guard allows the command because `--snapshot FILE` is not a write idiom it
  recognizes. It lexes `>`/`>>`, `tee`, `sed -i`, `cp`/`mv` and `mkdir`
  (`guard-destructive-generic.sh:10774-10796`), and the confinement block is
  entered only when the command carries the byte pattern of one of them, or a
  heredoc `<<` (`:12302-12306`). The write happens inside the helper, where the
  hook cannot see it.
- **Row 6.** `touch .loom/sweep-checkpoint/../../ihp-sg13g2/probe` would create a
  file in the source tree at `<main>/ihp-sg13g2/probe`. `touch` is not a
  recognized idiom either, so the command is never scanned.

Both are consistent with the guard's stated design. It describes itself as
hook-only substring parsing rather than a sandbox, and as closing the path where
a session denied on Edit/Write retries the same edit through a Bash redirect
(`guard-destructive-generic.sh:12221-12239`, `:12632-12635`). They are recorded
here because the issue expected these rows to be denied and they are not. No
change is made.

The other Bash-matched PreToolUse hook, `guard-loom-workflow.sh`, is outside the
repro. A one-off hand run on 2026-12-06 with the same fixture and the commands of
rows 2, 5 and 6 returned no decision from it either.

## Minimal path set an upstream exception would need (recommendation only)

The reported bookkeeping needs exactly one path: `.loom/sweep-checkpoint/`, the
directory subtree at the main-checkout root.

- It is the first entry of `check-main-clean.sh`'s own ignore list,
  `LOOM_OWNED_PREFIXES` (`check-main-clean.sh:204-205`): the Loom-owned transient
  paths that script already excludes from its main-cleanliness check.
- It is gitignored in this repo (`.gitignore:57`).
- Both reported writes target it, and no other entry of that list is involved.

What the measured rows say about the shape of such an exception:

- It is needed for one write idiom only. The `mkdir` form is the only denied
  command among the reported ones (rows 1 and S1).
- It must key on the normalized target, never on the raw spelling. Row 4's
  command starts with `.loom/sweep-checkpoint/` but normalizes to
  `<main>/escape-dir`, and has to stay denied, as does row 3.
- It changes nothing inside a worktree. The same `mkdir` is already allowed there
  (row 7a).

An exception would turn rows 1 and S1 from deny to allow and leave rows 3 and 4
denied. Whether to grant it is an upstream Loom decision, separately reviewed.
Nothing here changes the guard.

Two facts belong with that decision. First, `check-main-clean.sh` already creates
the snapshot file's parent directory itself in snapshot mode
(`check-main-clean.sh:653-656`), so an explicit `mkdir -p .loom/sweep-checkpoint`
before a snapshot is redundant for that write. Second, relying on that means
relying on row 2's allow, which rests on the guard not lexing `--snapshot` at all,
not on a judgment that the path is acceptable.

## Related record

The installed Loom surface carries `.loom/docs/guard-confinement-evidence.md`
(Loom 0.20.92, commit `bea01cca`, last resync 2026-12-05, per
`.loom/install-metadata.json`). Its gf180-rcosc findings table already records
these outcomes for the same shape:

- `mkdir [-p] .loom/sweep-checkpoint` from the main checkout: deny
  `worktree-write-confinement`; allow from inside a worktree (line 118).
- `check-main-clean.sh --snapshot <path>`: allow, from main and from a worktree
  (line 119).
- Helper-mediated `--snapshot` writes with `..`, a symlink, an unknown `$VAR`,
  `$(pwd)` or another helper name: allow, recorded there as not a guard defect to
  fix in the guard, with the position that any change belongs to an issue about
  `check-main-clean.sh` constraining its own `--snapshot` path (line 121).
- A caller-side suggestion that the sweep's step 0 not `mkdir
  .loom/sweep-checkpoint` from the main checkout (line 125).

Rows 1, 2, 5 and 7a here agree with it. Rows 3, 4, 6 and 7b are not on that page,
which does not mention `touch`.

## Reproduce

The reproduction script, `scripts/repro-guard-checkpoint.sh`, and its offline
tests, `scripts/tests/test_repro_guard_checkpoint.py`, were retired by operator
ruling on 2026-12-24 (issue #723). Both can be read at commit `e340c398`:

```
git show e340c398:scripts/repro-guard-checkpoint.sh
git show e340c398:scripts/tests/test_repro_guard_checkpoint.py
```

The guard files at that commit have the sha256 values recorded above, so running
the script from a checkout of `e340c398` measures the same guard as the table.
The script copies the hooks of the checkout it runs in; measuring a newer guard
means restoring it into a newer checkout, where it may need adapting.

Run as `bash scripts/repro-guard-checkpoint.sh`, it prints the table above;
`--json` prints the same rows as one JSON document, and `--strict` exits 1 when
any row differs from its expected decision. `--strict` exited 1 as of the
measurement above, for rows 2, 5 and 6. The script exits 2, whatever the rows
say, when its controls fail (row 3 not denied with the confinement tag, or row
7a not scanned and allowed), because then the fixture or hook environment is
broken and an allow means nothing.
