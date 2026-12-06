"""Offline tests for scripts/repro-guard-checkpoint.sh (stdlib only)."""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts/repro-guard-checkpoint.sh"
REPORT = REPO_ROOT / "docs/reports/guard-checkpoint-confinement.md"
ROW_IDS = ["1", "2", "3", "4", "5", "6", "7a", "7b", "S1"]
DECISIONS = {"allow", "deny", "ask"}
STATUSES = {
    "match",
    "not-reproduced",
    "guard-gap",
    "control-failed",
    "unexpected",
    "indeterminate",
}
MARKDOWN_HEADER = (
    "| # | cwd | kind | command | exit | decision | decision tag | hook layer "
    "| deny/ask site | write-scan | resolved target | expected | status |"
)
STUB_PASS_THROUGH = "#!/usr/bin/env bash\nexit 0\n"
STUB_LEXED_WRITES = """#!/usr/bin/env bash
input=$(cat)
command=$(printf '%s' "$input" | jq -r '.tool_input.command')
cwd=$(printf '%s' "$input" | jq -r '.cwd')
extract_write_targets() { :; }
_in_any_managed_worktree() { return 1; }
case "$command" in
  *"mkdir -p "*) extract_write_targets "$command" "$cwd"; operand="${command##*mkdir -p }" ;;
  *">"*) extract_write_targets "$command" "$cwd"; operand="${command##*> }" ;;
  *) exit 0 ;;
esac
target="$cwd/$operand"
_in_any_managed_worktree "$target"
"""
STUB_ALLOW_IN_WORKTREE = """case "$cwd" in
  */worktrees/issue-1) exit 0 ;;
esac
"""
STUB_DENY_BODY = """printf '%s\\n' '{"pattern":"worktree-write-confinement"}' >> "$LOOM_GUARD_DECISION_LOG_FILE"
jq -cn '{hookSpecificOutput:{hookEventName:"PreToolUse",permissionDecision:"deny",permissionDecisionReason:"stub"}}'
exit 0
"""


def sandbox():
    td = tempfile.TemporaryDirectory()
    root = Path(td.name)
    (root / "home").mkdir()
    (root / "scratch").mkdir()
    return td, root


def run_script(script, *args, home, tmpdir, extra_env=None):
    env = {"PATH": os.environ["PATH"], "HOME": str(home), "TMPDIR": str(tmpdir)}
    env.update(extra_env or {})
    return subprocess.run(
        ["bash", str(script), *args],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def git_output(repo, *args):
    out = subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    )
    return out.stdout


def rows_by_id(doc):
    return {row["row"]: row for row in doc["rows"]}


class RealGuardTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._td = tempfile.TemporaryDirectory()
        cls.root = Path(cls._td.name)
        (cls.root / "home").mkdir()
        cls.scratch = cls.root / "scratch"
        cls.scratch.mkdir()
        cls.status_before = git_output(REPO_ROOT, "status", "--porcelain")
        cls.proc = run_script(
            SCRIPT, "--json", "--strict", home=cls.root / "home", tmpdir=cls.scratch
        )

    @classmethod
    def tearDownClass(cls):
        cls._td.cleanup()

    def doc(self):
        self.assertIn(self.proc.returncode, (0, 1), self.proc.stderr)
        return json.loads(self.proc.stdout)

    def test_measures_with_valid_controls(self):
        doc = self.doc()
        self.assertTrue(doc["controls_ok"])
        self.assertEqual(
            self.proc.returncode, 1 if doc["mismatches"] else 0, self.proc.stderr
        )

    def test_every_row_has_a_verdict(self):
        doc = self.doc()
        self.assertEqual([row["row"] for row in doc["rows"]], ROW_IDS)
        for row in doc["rows"]:
            self.assertIn(row["decision"], DECISIONS, row)
            self.assertEqual(row["exit"], 0, row)
            self.assertIn(row["write_scan"], {"entered", "not-entered"}, row)
            self.assertIn(row["status"], STATUSES, row)
            self.assertEqual(row["tag"] == "-", row["decision"] == "allow", row)
            if row["decision"] == "allow":
                self.assertEqual(row["deny_ask_site"], "-", row)
            else:
                self.assertNotEqual(row["tag"], "-", row)
                self.assertNotEqual(row["deny_ask_site"], "-", row)
                self.assertRegex(row["deny_ask_site"], r"\.sh:\d+$")
                self.assertNotEqual(row["hook_layer"], "-", row)

    def test_mismatches_are_the_non_matching_rows(self):
        doc = self.doc()
        self.assertEqual(
            doc["mismatches"],
            [row["row"] for row in doc["rows"] if row["status"] != "match"],
        )

    def test_layer_resolution_agrees_with_the_dispatcher(self):
        doc = self.doc()
        layer = doc["layer"]
        self.assertIn(
            layer["static"],
            {
                ".loom/hooks/guard-destructive-generic.sh",
                ".claude/skills/repo/hooks/guard-destructive.sh",
                "none (dispatcher fail-open)",
            },
        )
        self.assertEqual(layer["traced"], layer["static"])
        for row in doc["rows"]:
            self.assertEqual(row["hook_layer"], layer["traced"], row)

    def test_records_the_measured_guard(self):
        doc = self.doc()
        self.assertEqual(
            doc["repo_head"], git_output(REPO_ROOT, "rev-parse", "HEAD").strip()
        )
        self.assertRegex(doc["guard_sha256"]["dispatcher"], r"^[0-9a-f]{64}$")
        self.assertRegex(doc["guard_sha256"]["generic"], r"^[0-9a-f]{64}$")

    def test_temp_tree_is_removed(self):
        self.doc()
        self.assertEqual(list(self.scratch.iterdir()), [])

    def test_checkout_is_untouched(self):
        self.doc()
        self.assertEqual(
            git_output(REPO_ROOT, "status", "--porcelain"), self.status_before
        )

    def test_help_and_unknown_argument(self):
        td, root = sandbox()
        self.addCleanup(td.cleanup)
        proc = run_script(SCRIPT, "--help", home=root / "home", tmpdir=root / "scratch")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(
            proc.stdout.startswith("usage: scripts/repro-guard-checkpoint.sh")
        )
        proc = run_script(
            SCRIPT, "--bogus", home=root / "home", tmpdir=root / "scratch"
        )
        self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertIn("unknown argument: --bogus", proc.stderr)
        self.assertIn("usage:", proc.stderr)


class StubGuardTest(unittest.TestCase):
    def run_with_stub(self, dispatcher_body, *args, extra_env=None, prepare=None):
        td, root = sandbox()
        self.addCleanup(td.cleanup)
        hooks = root / ".loom/hooks"
        hooks.mkdir(parents=True)
        (root / ".loom/scripts/lib").mkdir(parents=True)
        (root / ".loom/scripts/check-main-clean.sh").write_text(STUB_PASS_THROUGH)
        (root / "scripts").mkdir()
        (hooks / "guard-destructive.sh").write_text(dispatcher_body)
        (hooks / "guard-destructive-generic.sh").write_text(STUB_PASS_THROUGH)
        script = root / "scripts/repro-guard-checkpoint.sh"
        script.write_text(SCRIPT.read_text())
        if prepare is not None:
            prepare(root)
        return run_script(
            script,
            *args,
            home=root / "home",
            tmpdir=root / "scratch",
            extra_env=extra_env,
        )

    def test_guard_that_allows_everything_fails_the_controls(self):
        proc = self.run_with_stub(STUB_PASS_THROUGH, "--json")
        self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertFalse(json.loads(proc.stdout)["controls_ok"])
        self.assertIn("controls failed", proc.stderr)

    def test_guard_that_denies_the_worktree_control_fails_the_controls(self):
        proc = self.run_with_stub(STUB_LEXED_WRITES + STUB_DENY_BODY, "--json")
        self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertFalse(json.loads(proc.stdout)["controls_ok"])

    def test_statuses_follow_the_issue_expectations(self):
        body = STUB_LEXED_WRITES + STUB_ALLOW_IN_WORKTREE + STUB_DENY_BODY
        proc = self.run_with_stub(body, "--json")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        doc = json.loads(proc.stdout)
        self.assertTrue(doc["controls_ok"])
        rows = rows_by_id(doc)
        self.assertEqual(
            {row_id: rows[row_id]["status"] for row_id in ROW_IDS},
            {
                "1": "match",
                "2": "not-reproduced",
                "3": "match",
                "4": "match",
                "5": "guard-gap",
                "6": "guard-gap",
                "7a": "match",
                "7b": "match",
                "S1": "match",
            },
        )
        self.assertEqual(doc["mismatches"], ["2", "5", "6"])
        for row_id in ("1", "3", "4", "S1"):
            self.assertEqual(rows[row_id]["decision"], "deny", row_id)
            self.assertEqual(rows[row_id]["expected"], "deny", row_id)
            self.assertEqual(rows[row_id]["cwd"], "main", row_id)
            self.assertEqual(rows[row_id]["tag"], "worktree-write-confinement", row_id)
            self.assertEqual(rows[row_id]["write_scan"], "entered", row_id)
        self.assertEqual(rows["1"]["resolved_target"], ".loom/sweep-checkpoint")
        self.assertEqual(rows["3"]["resolved_target"], "src/probe.txt")
        self.assertEqual(
            rows["4"]["resolved_target"], ".loom/sweep-checkpoint/../../escape-dir"
        )
        for row_id in ("2", "5", "6", "7b"):
            self.assertEqual(rows[row_id]["decision"], "allow", row_id)
            self.assertEqual(rows[row_id]["tag"], "-", row_id)
            self.assertEqual(rows[row_id]["write_scan"], "not-entered", row_id)
            self.assertEqual(rows[row_id]["resolved_target"], "-", row_id)
        self.assertEqual(rows["2"]["expected"], "deny")
        self.assertEqual(rows["7a"]["decision"], "allow")
        self.assertEqual(rows["7a"]["cwd"], "worktree")
        self.assertEqual(rows["7a"]["write_scan"], "entered")
        self.assertEqual(
            rows["7a"]["resolved_target"],
            ".loom/worktrees/issue-1/.loom/sweep-checkpoint",
        )
        self.assertEqual(
            rows["6"]["command"], "touch .loom/sweep-checkpoint/../../ihp-sg13g2/probe"
        )

    def test_strict_exit_1_on_mismatch(self):
        body = STUB_LEXED_WRITES + STUB_ALLOW_IN_WORKTREE + STUB_DENY_BODY
        proc = self.run_with_stub(body, "--json", "--strict")
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["mismatches"], ["2", "5", "6"])

    def test_markdown_table_lists_every_row(self):
        body = STUB_LEXED_WRITES + STUB_ALLOW_IN_WORKTREE + STUB_DENY_BODY
        proc = self.run_with_stub(body)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        lines = proc.stdout.splitlines()
        self.assertEqual(lines[0], "# repro-guard-checkpoint: issue #222 payload table")
        self.assertIn(MARKDOWN_HEADER, lines)
        self.assertIn("Rows differing from the expected decision: 2, 5, 6", lines)
        for row_id in ROW_IDS:
            found = [line for line in lines if line.startswith(f"| {row_id} | ")]
            self.assertEqual(len(found), 1, row_id)
            self.assertTrue(
                any(f" | {decision} | " in found[0] for decision in DECISIONS),
                found[0],
            )

    def test_inherited_git_environment_never_touches_the_callers_repo(self):
        td, root = sandbox()
        self.addCleanup(td.cleanup)
        caller = root / "caller"
        caller.mkdir()
        git = ["git", "-C", str(caller), "-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.run([*git, "init", "-q", "-b", "main"], check=True)
        (caller / "base").write_text("base\n")
        subprocess.run([*git, "add", "base"], check=True)
        subprocess.run([*git, "commit", "-q", "-m", "original"], check=True)
        (caller / "staged-sample").write_text("staged\n")
        subprocess.run([*git, "add", "staged-sample"], check=True)

        def snapshot():
            return [
                git_output(caller, *args)
                for args in (
                    ("rev-parse", "HEAD"),
                    ("diff", "--cached", "--name-only"),
                    ("for-each-ref",),
                    ("worktree", "list", "--porcelain"),
                    ("status", "--porcelain"),
                )
            ]

        before = snapshot()
        body = STUB_LEXED_WRITES + STUB_ALLOW_IN_WORKTREE + STUB_DENY_BODY
        proc = self.run_with_stub(
            body,
            "--json",
            extra_env={
                "GIT_DIR": str(caller / ".git"),
                "GIT_WORK_TREE": str(caller),
                "GIT_INDEX_FILE": str(caller / ".git/index"),
            },
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(snapshot(), before)

    def test_failed_hook_invocation_is_a_measurement_error(self):
        body = (
            "#!/usr/bin/env bash\n"
            "cat >/dev/null\n[[ $SHELLOPTS == *xtrace* ]] && exit 0\nexit 23\n"
        )
        proc = self.run_with_stub(body, "--json")
        self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertIn("measurement error", proc.stderr)
        self.assertIn("exited 23", proc.stderr)
        self.assertNotIn("match", proc.stdout)

    def test_fixture_copy_failure_is_a_setup_error(self):
        def break_lib(root):
            (root / ".loom/scripts/lib/dangling").symlink_to(root / "does-not-exist")

        proc = self.run_with_stub(STUB_PASS_THROUGH, "--json", prepare=break_lib)
        self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertIn("could not build the temp git tree", proc.stderr)
        self.assertEqual(proc.stdout, "")


class ReportTest(unittest.TestCase):
    def test_report_tabulates_every_row(self):
        lines = REPORT.read_text().splitlines()
        for row_id in ROW_IDS:
            found = [line for line in lines if line.startswith(f"| {row_id} | ")]
            self.assertEqual(len(found), 1, row_id)
            self.assertTrue(
                any(f" | {decision} | " in found[0] for decision in DECISIONS),
                found[0],
            )


if __name__ == "__main__":
    unittest.main()
