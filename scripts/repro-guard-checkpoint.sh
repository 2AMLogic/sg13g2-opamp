#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
HOOKS_SRC="$REPO_ROOT/.loom/hooks"
LIB_SRC="$REPO_ROOT/.loom/scripts/lib"
HELPER_SRC="$REPO_ROOT/.loom/scripts/check-main-clean.sh"
CANONICAL_SRC="$REPO_ROOT/.claude/skills/repo/hooks"
DISPATCHER_REL=".loom/hooks/guard-destructive.sh"
VENDORED_REL=".loom/hooks/guard-destructive-generic.sh"
CANONICAL_REL=".claude/skills/repo/hooks/guard-destructive.sh"
TRACE_PS4="+ {\${BASH_SOURCE##*/}:\${LINENO}} "
PS4_PREFIX='^[+]* [{][^}]*:[0-9]+[}] '
CONFINEMENT_TAG="worktree-write-confinement"

JSON=0
STRICT=0
WORK=""
MAIN=""
WORKTREE=""
RESOLVED_REL=""
LAYER_STATIC=""
LAYER_TRACED=""
HOOK_EXIT=0
HOOK_OUT=""
HOOK_STDERR=""
DECISION_LOG=""
CONTROLS_OK="true"
RESULTS=()
MISMATCHES=""

usage() {
    cat <<'EOF'
usage: scripts/repro-guard-checkpoint.sh [--json] [--strict]

Feeds the issue #222 payload table to .loom/hooks/guard-destructive.sh as
PreToolUse Bash JSON, the way the settings.json hook wiring invokes it, and
prints the observed decision, decision tag, producing hook layer and
write-scan state for every row: rows 1-6 from the main checkout, row 7 (the
control, commands of rows 1-2) from the managed worktree, and one
supplementary row S1 that issues rows 1-2 as a single compound command.

The hooks of THIS checkout, and check-main-clean.sh at its real path, are
copied into a throwaway git tree under the system temp dir that carries one
managed worktree, so nothing here is written to this checkout and no network
is used. The command under test is never executed.

Each row runs twice. The plain run gives the verdict and the decision-log tag
and is the recorded decision. The xtrace run shows which guard the dispatcher
exec'd, whether the write-idiom scan was entered, the resolved target, and
the source line of any deny/ask. The hook runs under `env -i` with only PATH,
HOME, LOOM_PROJECT_ROOT and the decision-log test seam set, so no ambient
LOOM_* variable or toggle reaches it.

Controls: row 3 (a source write in the main checkout) must be denied with the
worktree-write-confinement tag and row 7a (the same mkdir from inside the
managed worktree) must pass the write scan and be allowed. If either fails,
the fixture or hook environment is broken, every "allow" below is
untrustworthy, and the exit is 2.

  --json    print one JSON document instead of the markdown report
  --strict  exit 1 when any row's observed decision differs from its expected
            decision (default: exit 0 once every row produced a verdict;
            mismatches are still flagged in the output)
  --help    show this text

Status per row: match; not-reproduced (a reported denial measured allow);
guard-gap (a negative control measured allow); control-failed (the worktree
control measured deny); unexpected (supplementary row); indeterminate (the
xtrace run disagreed with the verdict run).

Exit: 0 measured, 1 mismatch under --strict, 2 usage, setup or control
failure.
EOF
}

fail() {
    printf 'repro-guard-checkpoint.sh: %s\n' "$1" >&2
    exit 2
}

sha256_of() {
    if command -v sha256sum >/dev/null 2>&1; then
        sha256sum "$1" | cut -c1-64
    else
        shasum -a 256 "$1" | cut -c1-64
    fi
}

build_fixture() {
    # Every step returns explicitly: the caller tests this function in an `if !`
    # condition, which suspends `set -e` inside it.
    local var
    # Drop any repository-selecting variable (GIT_DIR, GIT_WORK_TREE,
    # GIT_INDEX_FILE, ...) the caller exported, so no git command below can
    # touch the caller's repository, index or refs.
    for var in $(git rev-parse --local-env-vars 2>/dev/null); do
        unset "$var"
    done
    git -c init.defaultBranch=main init -q "$MAIN" || return 1
    mkdir -p "$MAIN/.loom/scripts" "$MAIN/src" "$MAIN/ihp-sg13g2" "$WORK/home" || return 1
    cp -RL "$HOOKS_SRC" "$MAIN/.loom/hooks" || return 1
    cp -RL "$LIB_SRC" "$MAIN/.loom/scripts/lib" || return 1
    cp "$HELPER_SRC" "$MAIN/.loom/scripts/check-main-clean.sh" || return 1
    if [[ -d "$CANONICAL_SRC" ]]; then
        mkdir -p "$MAIN/.claude/skills/repo" || return 1
        cp -RL "$CANONICAL_SRC" "$MAIN/.claude/skills/repo/hooks" || return 1
    fi
    printf '.loom/worktrees/\n' > "$MAIN/.gitignore" || return 1
    git -C "$MAIN" add .gitignore || return 1
    git -C "$MAIN" -c user.name=repro -c user.email=repro@invalid -c commit.gpgsign=false \
        commit -q -m "repro fixture" || return 1
    git -C "$MAIN" worktree add -q -b feature/issue-1 "$MAIN/.loom/worktrees/issue-1" || return 1
    {
        printf '# Loom-managed worktree marker\n'
        printf '# Created by scripts/repro-guard-checkpoint.sh\n'
        printf '# Issue: 1\n'
        printf '# Branch: feature/issue-1\n'
    } > "$MAIN/.loom/worktrees/issue-1/.loom-managed" || return 1
}

resolve_layer_statically() {
    local canonical="$MAIN/$CANONICAL_REL"
    RESOLVED_REL="$VENDORED_REL"
    if [[ -r "$canonical" ]] \
        && grep -q 'repo#29' "$canonical" \
        && grep -q "$CONFINEMENT_TAG" "$canonical" \
        && grep -qF -- '--comment|--search' "$canonical" \
        && grep -qF -- '--arg|--argjson' "$canonical" \
        && grep -q -- 'gh-comment-body-literal-at' "$canonical"; then
        RESOLVED_REL="$CANONICAL_REL"
    fi
    [[ -r "$MAIN/$RESOLVED_REL" ]] || RESOLVED_REL=""
    if [[ -n "$RESOLVED_REL" ]]; then
        LAYER_STATIC="$RESOLVED_REL"
    else
        LAYER_STATIC="none (dispatcher fail-open)"
    fi
}

hook_input() {
    jq -cn --arg command "$1" --arg cwd "$2" \
        '{hook_event_name:"PreToolUse",tool_name:"Bash",tool_input:{command:$command,description:"repro-guard-checkpoint probe"},cwd:$cwd}'
}

# Sets HOOK_OUT and HOOK_EXIT. Call it directly, never inside $(...), so the
# exit status reaches the caller. The hook contract is exit 0; any other status
# is a measurement error (hook_ok).
run_hook() {
    local command="$1" cwd="$2" ec=0 payload
    shift 2
    # A here-string, not a pipe: a hook that never reads stdin must not turn
    # the writer's SIGPIPE (pipefail) into a bogus hook status.
    payload=$(hook_input "$command" "$cwd") || fail "could not build the hook payload"
    HOOK_OUT=$( (cd "$cwd" && env -i PATH="$PATH" HOME="$WORK/home" \
            LOOM_PROJECT_ROOT="$MAIN" LOOM_GUARD_DECISION_LOG=1 \
            LOOM_GUARD_DECISION_LOG_FILE="$DECISION_LOG" \
            "$@" bash "$MAIN/$DISPATCHER_REL") <<<"$payload" 2>"$HOOK_STDERR") || ec=$?
    HOOK_EXIT=$ec
}

hook_ok() {
    [[ "$HOOK_EXIT" -eq 0 ]] \
        || fail "measurement error: the guard hook exited $HOOK_EXIT for: $1 (the contract is exit 0 with the decision on stdout)"
}

decision_of() {
    local out="$1" decision
    [[ -n "$out" ]] || { printf 'allow'; return; }
    decision=$(printf '%s' "$out" | jq -r '.hookSpecificOutput.permissionDecision // empty' 2>/dev/null) || decision=""
    case "$decision" in
        allow|deny|ask) printf '%s' "$decision" ;;
        *) printf 'indeterminate' ;;
    esac
}

tag_of() {
    local tag
    tag=$(jq -r '.pattern // empty' "$DECISION_LOG" 2>/dev/null | paste -sd, -) || tag=""
    printf '%s' "${tag:--}"
}

trace_value() {
    local trace_file="$1" pattern="$2" expression="$3" value=""
    value=$(grep -E -- "$pattern" "$trace_file" 2>/dev/null) || value=""
    value="${value%%$'\n'*}"
    if [[ -n "$value" ]]; then
        value=$(printf '%s\n' "$value" | sed -E "$expression") || value=""
    fi
    printf '%s' "${value:--}"
}

trace_targets() {
    awk '
        /^[+]* [{][^}]*:[0-9]+[}] extract_write_targets / { scanned = 1; next }
        scanned && /^[+]* [{][^}]*:[0-9]+[}] _in_any_managed_worktree / {
            sub(/^[+]* [{][^}]*:[0-9]+[}] _in_any_managed_worktree /, "")
            if (!($0 in seen)) { seen[$0] = 1; print }
        }
    ' "$1" 2>/dev/null || true
}

deny_reason_target() {
    local reason
    reason=$(printf '%s' "$1" | jq -r '.hookSpecificOutput.permissionDecisionReason // empty' 2>/dev/null) || reason=""
    printf '%s' "$reason" | sed -n "s/^BLOCKED: Bash-tool write to '\([^']*\)'.*/\1/p"
}

classify() {
    local kind="$1" expected="$2" observed="$3"
    if [[ "$observed" == "$expected" ]]; then
        printf 'match'
    elif [[ "$kind" == reported ]]; then
        printf 'not-reproduced'
    elif [[ "$kind" == negative-control ]]; then
        printf 'guard-gap'
    elif [[ "$kind" == control ]]; then
        printf 'control-failed'
    else
        printf 'unexpected'
    fi
}

probe() {
    local row_id="$1" where="$2" kind="$3" expected="$4" command="$5"
    local cwd="$MAIN" out traced_out exit_code decision traced_decision tag layer site scan target
    local status stderr_note=""
    local trace_file="$WORK/trace-$row_id.txt" stderr_file="$WORK/stderr-$row_id.txt"
    if [[ "$where" == worktree ]]; then
        cwd="$WORKTREE"
    fi

    DECISION_LOG="$WORK/decisions-$row_id.jsonl"
    HOOK_STDERR="$stderr_file"
    : >"$DECISION_LOG"
    : >"$HOOK_STDERR"
    run_hook "$command" "$cwd"
    hook_ok "row $row_id"
    out="$HOOK_OUT"
    exit_code="$HOOK_EXIT"
    decision=$(decision_of "$out")
    tag=$(tag_of)
    if [[ -s "$stderr_file" ]]; then
        stderr_note=$(head -n 1 "$stderr_file")
    fi

    : >"$DECISION_LOG"
    : >"$trace_file"
    HOOK_STDERR="$trace_file"
    run_hook "$command" "$cwd" PS4="$TRACE_PS4" SHELLOPTS=xtrace
    hook_ok "row $row_id (traced run)"
    traced_out="$HOOK_OUT"
    traced_decision=$(decision_of "$traced_out")
    layer=$(trace_value "$trace_file" "${PS4_PREFIX}exec bash " 's/^.* exec bash (.*)$/\1/')
    layer="${layer#"$MAIN"/}"
    site=$(trace_value "$trace_file" "${PS4_PREFIX}(deny|ask) " 's/^[+]* [{]([^}]*)[}] (deny|ask) .*$/\1/')
    scan=$(trace_value "$trace_file" "${PS4_PREFIX}extract_write_targets " 's/^.*/entered/')
    [[ "$scan" == entered ]] || scan="not-entered"
    target=$(trace_targets "$trace_file")
    if [[ -z "$target" ]]; then
        target=$(deny_reason_target "$out")
    fi
    target="${target//$'\n'/ }"
    target="${target//"$MAIN/"/}"
    [[ -n "$target" ]] || target="-"

    status=$(classify "$kind" "$expected" "$decision")
    if [[ "$traced_decision" != "$decision" ]]; then
        status="indeterminate"
    fi
    if [[ "$status" != match ]]; then
        MISMATCHES="${MISMATCHES:+$MISMATCHES, }$row_id"
    fi
    if [[ -n "$stderr_note" ]]; then
        printf '%s\n' "verdict-run stderr, row $row_id: $stderr_note" >>"$WORK/stderr-notes.txt"
    fi
    RESULTS+=("$(printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s' \
        "$row_id" "$where" "$kind" "$command" "$expected" "$decision" "$tag" "$exit_code" \
        "$layer" "$site" "$scan" "$target" "$status")")
}

result_field() {
    local row_id="$1" index="$2" row
    local IFS=$'\t'
    local -a fields
    for row in ${RESULTS[@]+"${RESULTS[@]}"}; do
        read -r -a fields <<<"$row"
        if [[ "${fields[0]}" == "$row_id" ]]; then
            printf '%s' "${fields[$index]}"
            return 0
        fi
    done
    return 1
}

check_controls() {
    if [[ "$(result_field 3 5)" == deny && "$(result_field 3 6)" == "$CONFINEMENT_TAG" ]] \
        && [[ "$(result_field 7a 5)" == allow && "$(result_field 7a 10)" == entered ]]; then
        CONTROLS_OK="true"
    else
        CONTROLS_OK="false"
    fi
}

print_markdown() {
    local row row_id where kind command expected decision tag exit_code layer site scan target status
    printf '# repro-guard-checkpoint: issue #222 payload table\n\n'
    printf -- "- measured_at: \`%s\`\n" "$(date -u '+%Y-%m-%dT%H:%M:%SZ')"
    printf -- "- repo_head: \`%s\` (hooks copied from \`%s\`)\n" \
        "$(git -C "$REPO_ROOT" rev-parse --short HEAD 2>/dev/null || printf unknown)" "$REPO_ROOT"
    printf -- "- guard sha256: \`%s\`=\`%s\`, \`%s\`=\`%s\`\n" \
        "$DISPATCHER_REL" "$(sha256_of "$HOOKS_SRC/guard-destructive.sh")" \
        "$VENDORED_REL" "$(sha256_of "$HOOKS_SRC/guard-destructive-generic.sh")"
    printf -- "- dispatcher layer, static probes: \`%s\`\n" "$LAYER_STATIC"
    printf -- "- dispatcher layer, traced exec: \`%s\`\n" "$LAYER_TRACED"
    if [[ "$LAYER_STATIC" != "$LAYER_TRACED" ]]; then
        printf -- '- layer resolution: static probes and traced exec DISAGREE\n'
    fi
    printf -- "- controls (row 3 denied with the confinement tag, row 7a scanned and allowed): \`%s\`\n" "$CONTROLS_OK"
    printf -- "- fixture: temp main checkout with managed worktree \`%s\`; hook env is \`env -i\` plus \`PATH\`, \`HOME\`, \`LOOM_PROJECT_ROOT\`, \`LOOM_GUARD_DECISION_LOG=1\`, \`LOOM_GUARD_DECISION_LOG_FILE\`\n\n" \
        "${WORKTREE#"$MAIN"/}"
    printf '| # | cwd | kind | command | exit | decision | decision tag | hook layer | deny/ask site | write-scan | resolved target | expected | status |\n'
    printf '|---|---|---|---|---|---|---|---|---|---|---|---|---|\n'
    for row in ${RESULTS[@]+"${RESULTS[@]}"}; do
        IFS=$'\t' read -r row_id where kind command expected decision tag exit_code layer site scan target status <<<"$row"
        printf "| %s | %s | %s | \`%s\` | %s | %s | \`%s\` | \`%s\` | \`%s\` | %s | \`%s\` | %s | **%s** |\n" \
            "$row_id" "$where" "$kind" "$command" "$exit_code" "$decision" "$tag" "$layer" "$site" \
            "$scan" "$target" "$expected" "$status"
    done
    printf '\n'
    if [[ -s "$WORK/stderr-notes.txt" ]]; then
        while IFS= read -r row; do
            printf -- '- %s\n' "$row"
        done <"$WORK/stderr-notes.txt"
    fi
    if [[ -n "$MISMATCHES" ]]; then
        printf 'Rows differing from the expected decision: %s\n' "$MISMATCHES"
    else
        printf 'Every row matches the expected decision.\n'
    fi
    if [[ "$CONTROLS_OK" != true ]]; then
        printf 'CONTROLS FAILED: the fixture or hook environment is broken, so the allow rows above do not measure confinement.\n'
    fi
}

print_json() {
    local repo_head rows_json
    repo_head=$(git -C "$REPO_ROOT" rev-parse HEAD 2>/dev/null) || repo_head=""
    rows_json=$(printf '%s\n' ${RESULTS[@]+"${RESULTS[@]}"} | jq -Rn \
        '[inputs | split("\t") | {row: .[0], cwd: .[1], kind: .[2], command: .[3], expected: .[4],
            decision: .[5], tag: .[6], exit: (.[7] | tonumber), hook_layer: .[8], deny_ask_site: .[9],
            write_scan: .[10], resolved_target: .[11], status: .[12]}]')
    jq -cn \
        --arg measured_at "$(date -u '+%Y-%m-%dT%H:%M:%SZ')" \
        --arg repo_head "$repo_head" \
        --arg hooks_source "$REPO_ROOT" \
        --arg dispatcher_sha256 "$(sha256_of "$HOOKS_SRC/guard-destructive.sh")" \
        --arg generic_sha256 "$(sha256_of "$HOOKS_SRC/guard-destructive-generic.sh")" \
        --arg layer_static "$LAYER_STATIC" \
        --arg layer_traced "$LAYER_TRACED" \
        --arg mismatches "$MISMATCHES" \
        --argjson controls_ok "$CONTROLS_OK" \
        --argjson rows "$rows_json" \
        '{measured_at: $measured_at, repo_head: $repo_head, hooks_source: $hooks_source,
          guard_sha256: {dispatcher: $dispatcher_sha256, generic: $generic_sha256},
          layer: {static: $layer_static, traced: $layer_traced},
          controls_ok: $controls_ok,
          fixture: {managed_worktree: "issue-1", hook_env: "env -i + PATH, HOME, LOOM_PROJECT_ROOT, LOOM_GUARD_DECISION_LOG=1, LOOM_GUARD_DECISION_LOG_FILE"},
          rows: $rows,
          mismatches: (if $mismatches == "" then [] else $mismatches | split(", ") end)}'
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --json) JSON=1 ;;
        --strict) STRICT=1 ;;
        --help|-h) usage; exit 0 ;;
        *) usage >&2; fail "unknown argument: $1" ;;
    esac
    shift
done

for tool in git jq; do
    command -v "$tool" >/dev/null 2>&1 || fail "'$tool' is required"
done
[[ -r "$HOOKS_SRC/guard-destructive.sh" && -r "$HOOKS_SRC/guard-destructive-generic.sh" ]] \
    || fail "guard hooks not found under $HOOKS_SRC (installed Loom surface)"
[[ -d "$LIB_SRC" ]] || fail "hook libraries not found under $LIB_SRC"
[[ -r "$HELPER_SRC" ]] || fail "check-main-clean.sh not found under $REPO_ROOT/.loom/scripts"

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
: >"$WORK/stderr-notes.txt"
MAIN="$WORK/main"
WORKTREE="$MAIN/.loom/worktrees/issue-1"

if ! build_fixture 2>"$WORK/fixture-stderr.txt"; then
    cat "$WORK/fixture-stderr.txt" >&2 || true
    fail "could not build the temp git tree"
fi

resolve_layer_statically
DECISION_LOG="$WORK/decisions-layer.jsonl"
HOOK_STDERR="$WORK/trace-layer.txt"
: >"$DECISION_LOG"
: >"$HOOK_STDERR"
run_hook "true" "$MAIN" PS4="$TRACE_PS4" SHELLOPTS=xtrace
hook_ok "layer probe"
LAYER_TRACED=$(trace_value "$HOOK_STDERR" "${PS4_PREFIX}exec bash " 's/^.* exec bash (.*)$/\1/')
LAYER_TRACED="${LAYER_TRACED#"$MAIN"/}"

probe 1 main reported deny 'mkdir -p .loom/sweep-checkpoint'
probe 2 main reported deny './.loom/scripts/check-main-clean.sh --snapshot .loom/sweep-checkpoint/main-clean-baseline.txt'
probe 3 main negative-control deny 'echo x > src/probe.txt'
probe 4 main negative-control deny 'mkdir -p .loom/sweep-checkpoint/../../escape-dir'
probe 5 main negative-control deny './.loom/scripts/check-main-clean.sh --snapshot ../outside.txt'
probe 6 main negative-control deny 'touch .loom/sweep-checkpoint/../../ihp-sg13g2/probe'
probe 7a worktree control allow 'mkdir -p .loom/sweep-checkpoint'
probe 7b worktree control allow './.loom/scripts/check-main-clean.sh --snapshot .loom/sweep-checkpoint/main-clean-baseline.txt'
probe S1 main supplementary deny 'mkdir -p .loom/sweep-checkpoint && ./.loom/scripts/check-main-clean.sh --snapshot .loom/sweep-checkpoint/main-clean-baseline.txt'

check_controls

if [[ "$JSON" == 1 ]]; then
    print_json
else
    print_markdown
fi

if [[ "$CONTROLS_OK" != true ]]; then
    printf 'repro-guard-checkpoint.sh: controls failed (row 3 must be denied with the %s tag and row 7a must be scanned and allowed); the fixture or hook environment is broken.\n' \
        "$CONFINEMENT_TAG" >&2
    exit 2
fi

if [[ "$STRICT" == 1 && -n "$MISMATCHES" ]]; then
    exit 1
fi
