#!/usr/bin/env python3
"""The two per-repo flags that hand a repo's memory over to the brain.

`scribe-recall-off` stops scribe delivering learnings. `scribe-write-off`
stops the toolkit rules telling the session to write them to scribe.
"""

import os
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO))

from core import startup
from core.hooks import learnings_inject_hook, startup_prompt_hook

CONTEXT_MD = REPO / "core" / "commands" / "apiary-context.md"


class FlaggedRepo(unittest.TestCase):
    """A throwaway repo whose flags the hooks read through APIARY_TARGET_REPO."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name).resolve()
        self.flags = self.repo / ".claude" / "apiary" / "flags"
        self.flags.mkdir(parents=True)
        saved = {
            var: os.environ.pop(var, None) for var in ("CLAUDE_PROJECT_DIR", "APIARY_TARGET_REPO")
        }
        self.addCleanup(self._restore, saved)
        os.environ["APIARY_TARGET_REPO"] = str(self.repo)

    @staticmethod
    def _restore(saved):
        for var, val in saved.items():
            if val is None:
                os.environ.pop(var, None)
            else:
                os.environ[var] = val

    def enable(self, name):
        (self.flags / f"{name}-enabled").write_text("enabled", encoding="utf-8")


class TestRecallOff(FlaggedRepo):
    PAYLOAD = {"tool_name": "Bash", "tool_input": {"command": "git status"}, "cwd": "."}

    def test_injector_is_silent_with_scribe_recall_off(self):
        self.enable("scribe-recall-off")
        self.assertIsNone(learnings_inject_hook.run(dict(self.PAYLOAD, cwd=str(self.repo))))

    def test_injector_is_still_silent_with_the_older_flag(self):
        self.enable("learnings-inject-off")
        self.assertIsNone(learnings_inject_hook.run(dict(self.PAYLOAD, cwd=str(self.repo))))

    def test_startup_hook_reads_the_flag(self):
        self.assertFalse(startup_prompt_hook._flag("scribe-recall-off"))
        self.enable("scribe-recall-off")
        self.assertTrue(startup_prompt_hook._flag("scribe-recall-off"))
        self.assertFalse(startup_prompt_hook._flag("scribe-write-off"))

    def test_banner_line_says_who_handles_recall(self):
        self.assertEqual(
            startup.learnings_line(150, " • last review 3d ago"),
            "**Learnings:** 150 (compact index injected below) • last review 3d ago",
        )
        self.enable("scribe-recall-off")
        line = startup.learnings_line(150, " • last review 3d ago")
        self.assertIn("150 in scribe", line)
        self.assertIn("the brain handles recall", line)
        self.assertNotIn("injected below", line)


class TestStartupOff(FlaggedRepo):
    def test_summary_is_shown_by_default_inside_a_repo(self):
        self.assertIsNone(startup_prompt_hook._summary_skip_note(False))

    def test_summary_is_replaced_where_the_brain_opens_sessions(self):
        self.enable("scribe-startup-off")
        note = startup_prompt_hook._summary_skip_note(False)
        self.assertIn("the brain opens sessions", note)

    def test_outside_a_git_repo_wins_over_the_flag(self):
        self.enable("scribe-startup-off")
        self.assertIn("not inside a git repo", startup_prompt_hook._summary_skip_note(True))


class TestFlagLookupNeverFails(unittest.TestCase):
    def test_bad_flag_name_reads_as_off(self):
        # A hook must not raise over a flag lookup, whatever it is handed.
        self.assertFalse(startup_prompt_hook._flag("../outside"))
        self.assertFalse(startup_prompt_hook._flag(""))


class TestWriteOffRules(unittest.TestCase):
    def shipped(self):
        return startup_prompt_hook._context_body(CONTEXT_MD.read_text(encoding="utf-8").strip())

    def test_shipped_rules_have_the_section_this_flag_replaces(self):
        # If the heading is renamed, the swap silently stops working.
        self.assertEqual(self.shipped().count(startup_prompt_hook.NOTES_HEADING), 1)

    def test_swap_sends_lessons_to_the_brain_and_keeps_notes_with_scribe(self):
        before = self.shipped()
        after = startup_prompt_hook._swap_notes_section(before)
        section = after[after.index(startup_prompt_hook.NOTES_HEADING) :]
        section = section[: section.index("\n---\n")]
        self.assertIn("belongs to the **brain**", section)
        self.assertIn("[brain]", section)
        self.assertIn("scribe/notes.py add --type", section)
        self.assertNotIn("scribe/notes.py learn", section)
        self.assertNotIn("scribe/CLAUDE.md", section)

    def test_swap_leaves_every_other_section_alone(self):
        before = self.shipped()
        after = startup_prompt_hook._swap_notes_section(before)
        start = before.index(startup_prompt_hook.NOTES_HEADING)
        end = before.index("\n---\n", start)
        self.assertEqual(after[:start], before[:start])
        self.assertTrue(after.endswith(before[end:]))
        self.assertEqual(after.count(startup_prompt_hook.NOTES_HEADING), 1)

    def test_swap_everything_sends_open_work_and_session_notes_to_the_brain(self):
        after = startup_prompt_hook._swap_notes_section(self.shipped(), everything=True)
        section = after[after.index(startup_prompt_hook.NOTES_HEADING) :]
        section = section[: section.index("\n---\n")]
        self.assertIn("--kind intent --when", section)
        self.assertIn("--kind episode", section)
        self.assertNotIn("scribe/notes.py", section)
        self.assertEqual(after.count(startup_prompt_hook.NOTES_HEADING), 1)

    def test_shipped_rules_and_wrapup_tell_sessions_to_follow_the_brain_line(self):
        # A slash command file cannot vary by repo, so these carry the
        # instruction for every repo and it applies where a [brain] line arrived.
        wrapup = (REPO / "core" / "commands" / "wrapup.md").read_text(encoding="utf-8")
        for text in (self.shipped(), wrapup):
            self.assertIn("`[brain]` line with a `remember` command", text)
        self.assertIn("--kind intent --when", wrapup)
        self.assertIn("--kind episode", wrapup)

    def test_body_without_the_section_is_unchanged(self):
        body = "## Something else\n\ntext\n\n---\n\n## More\n"
        self.assertEqual(startup_prompt_hook._swap_notes_section(body), body)

    def test_section_at_the_end_of_the_body(self):
        body = "## Before\n\n---\n\n## Notes, learnings, and memory\n\nold text\n"
        after = startup_prompt_hook._swap_notes_section(body)
        self.assertTrue(after.startswith("## Before\n\n---\n\n## Notes, learnings, and memory\n"))
        self.assertNotIn("old text", after)
        self.assertIn("belongs to the **brain**", after)


class TestStartupHookEndToEnd(unittest.TestCase):
    """The real hook, run the way Claude Code runs it."""

    HOOK = REPO / "core" / "hooks" / "startup_prompt_hook.py"

    def _purge_session_flags(self, sid):
        for f in (REPO / ".claude" / "apiary" / "session-tmp").glob(f"{sid}_*"):
            f.unlink(missing_ok=True)

    def run_hook(self, flags):
        import json
        import subprocess
        import uuid

        from core.testing import hermetic_env

        sid = str(uuid.uuid4())  # the run-once guard is keyed by session id
        self.addCleanup(self._purge_session_flags, sid)
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            flag_dir = home / ".claude" / "apiary" / "flags"
            flag_dir.mkdir(parents=True)
            for name in flags:
                (flag_dir / f"{name}-enabled").write_text("enabled", encoding="utf-8")
            env = hermetic_env(
                HOME=str(home),
                USERPROFILE=str(home),
                APIARY_GUI_SESSION="",
                CLAUDE_PROJECT_DIR=str(home),
                APIARY_TARGET_REPO=str(home),
            )
            result = subprocess.run(
                [sys.executable, str(self.HOOK)],
                input=json.dumps({"session_id": sid, "message": "hi", "cwd": str(home)}),
                capture_output=True,
                text=True,
                encoding="utf-8",
                env=env,
                timeout=15,
            )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        return result.stdout

    def test_rules_block_is_scribes_by_default(self):
        out = self.run_hook([])
        self.assertIn("apiary toolkit rules", out)
        self.assertIn("scribe/notes.py learn", out)
        self.assertNotIn("belongs to the **brain**", out)

    def test_both_flags_send_everything_to_the_brain(self):
        out = self.run_hook(["scribe-write-off", "scribe-startup-off"])
        self.assertIn("keeps everything scribe used to", out)
        self.assertIn("--kind intent --when", out)

    def test_rules_block_points_at_the_brain_with_scribe_write_off(self):
        out = self.run_hook(["scribe-write-off"])
        self.assertIn("apiary toolkit rules", out)
        self.assertIn("belongs to the **brain**", out)
        self.assertNotIn("Error workaround or non-obvious pattern", out)


if __name__ == "__main__":
    unittest.main()
