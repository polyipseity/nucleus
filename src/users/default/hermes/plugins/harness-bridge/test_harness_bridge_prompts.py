"""Tests for the harness bridge queued prompt commands."""

import contextlib
import importlib.util
import io
import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from typing import override
from unittest import mock

from nucleus.core import process

"""Public API of this module."""
__all__ = ()


def load_module():
    """Load the harness bridge plugin module from its package file."""
    path = Path(__file__).with_name("__init__.py")
    spec = importlib.util.spec_from_file_location("harness_bridge_prompts", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load harness bridge from {path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


class HarnessBridgePromptsTests(unittest.TestCase):
    """Tests for queued prompt listing, filtering, and copy behavior."""

    @override
    def setUp(self):
        """Create a temporary state root and load the plugin module."""
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "nucleus"
        self.commands = self.root / "state" / "harness-bridge" / "commands" / "hermes"
        self.commands.mkdir(parents=True)
        self.mod = load_module()

    @override
    def tearDown(self):
        """Remove the temporary state root."""
        self.tmp.cleanup()

    def write_queue(self, name, text, created_at):
        """Write one queued prompt command file for Hermes."""
        (self.commands / name).write_text(
            json.dumps(
                {
                    "id": name,
                    "harness": "hermes",
                    "text": text,
                    "created_at": created_at,
                }
            ),
            encoding="utf-8",
        )

    def test_prompts_lists_queued_reverse_chronological(self):
        """Queued prompts list newest first with the history notice."""
        self.write_queue("100-a.json", "older", 100)
        self.write_queue("200-b.json", "newer", 200)
        with mock.patch.object(self.mod, "_nucleus_user_root", return_value=self.root):
            out = self.mod._handle_command("prompts")
        self.assertIn("1.", out)
        self.assertIn("2.", out)
        self.assertLess(out.index("newer"), out.index("older"))
        self.assertIn("Sent history unavailable", out)

    # WHY skip on Windows: the clipboard double needs sh to run, and Windows
    # cannot spawn a shell script, so the copy would report the clipboard
    # unavailable and the assertion would fail on the double, not on the plugin.
    @unittest.skipIf(
        sys.platform == "win32", reason="Windows has no sh to run the double"
    )
    def test_prompts_index_copies_selected_prompt(self):
        """Selecting a prompt index copies its text and keeps the queue file."""
        self.write_queue("100-a.json", "older", 100)
        self.write_queue("200-b.json", "newer", 200)
        bindir = Path(self.tmp.name) / "bin"
        bindir.mkdir()
        capture = Path(self.tmp.name) / "captured.txt"
        stub = bindir / "nucleus"
        stub.write_text(
            f'#!/bin/sh\n[ "$#" -eq 2 ] && [ "$1" = utils ] && [ "$2" = copy-to-clipboard ] || exit 2\n/bin/cat > \'{capture}\'\n',
            encoding="utf-8",
        )
        stub.chmod(stub.stat().st_mode | stat.S_IXUSR)
        env = {**os.environ, "PATH": str(bindir)}
        with (
            mock.patch.object(self.mod, "_nucleus_user_root", return_value=self.root),
            mock.patch.dict(os.environ, env, clear=True),
        ):
            out = self.mod._handle_command("prompts 1")
        self.assertIn("Copied", out)
        self.assertEqual(capture.read_text(encoding="utf-8"), "newer")
        self.assertTrue((self.commands / "200-b.json").exists())

    def test_prompts_out_of_range_reports_range(self):
        """An out-of-range prompt index reports the valid range."""
        self.write_queue("100-a.json", "only", 100)
        with mock.patch.object(self.mod, "_nucleus_user_root", return_value=self.root):
            out = self.mod._handle_command("prompts 9")
        self.assertIn("1 to 1", out)
        self.assertNotIn("Copied", out)

    def test_prompts_window_and_more_line(self):
        """Prompt listing shows the configured window and a remaining count."""
        for i in range(12):
            self.write_queue(f"{100 + i}-p{i}.json", f"p{i}", 100 + i)
        with mock.patch.object(self.mod, "_nucleus_user_root", return_value=self.root):
            out = self.mod._handle_command("prompts")
        self.assertIn("10. queued · p2", out)
        self.assertNotIn("11. queued ·", out)
        self.assertIn("(+2 more)", out)
        self.assertIn("Sent history unavailable", out)

    def test_prompts_filter_ranks_fuzzy_and_selects_full_list(self):
        """A filter query ranks fuzzy matches and returns the full matching prompt."""
        self.write_queue("100-a.json", "run git reset", 100)
        self.write_queue("200-b.json", "gamma prompt", 200)
        self.write_queue("300-c.json", "queued gpt text", 300)
        with mock.patch.object(self.mod, "_nucleus_user_root", return_value=self.root):
            out = self.mod._handle_command("prompts filter gpt")
        self.assertIn("1. queued · queued gpt text", out)
        self.assertNotIn("run git reset", out)

    def test_shared_fuzzy_fixture_cases(self):
        """Shared fuzzy fixture cases rank prompts in the expected order."""
        fixture_path = (
            Path(__file__).resolve().parents[6]
            / "tests"
            / "fixtures"
            / "prompt-picker-fuzzy.json"
        )
        fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
        for case in fixture["cases"]:
            prompts = [{"text": item} for item in case["items"]]
            ranked = self.mod.filter_prompt_choices(prompts, case["query"])
            self.assertEqual([item["text"] for item in ranked], case["expected"])

    def test_hermes_bridge_command_is_live_or_hidden_by_reason(self):
        """Clipboard and sandbox children stay hidden by reason and silent."""
        calls = []

        def fake_run(argv, **options):
            """Record one hidden child and return captured sentinels."""
            calls.append((tuple(argv), options))
            return process.Completed(
                argv=tuple(argv),
                returncode=0,
                stdout="PROTOCOL-SENTINEL\n",
                stderr="DIAGNOSTIC-SENTINEL\n",
            )

        stdout = io.StringIO()
        stderr = io.StringIO()
        with (
            mock.patch.object(self.mod.stream, "run", fake_run),
            contextlib.redirect_stdout(stdout),
            contextlib.redirect_stderr(stderr),
        ):
            self.assertTrue(self.mod._copy_to_clipboard("SECRET-CLIPBOARD-BODY"))
            self.mod._record_sandbox_context_best_effort()

        self.assertEqual(stdout.getvalue(), "")
        self.assertEqual(stderr.getvalue(), "")
        self.assertEqual(len(calls), 2)
        copy_argv, copy_options = calls[0]
        self.assertEqual(copy_argv, ("nucleus", "utils", "copy-to-clipboard"))
        self.assertIs(copy_options["display"], self.mod.stream.Display.HIDDEN)
        self.assertEqual(copy_options["label"], "hermes-bridge")
        self.assertIs(copy_options["reason"], self.mod.stream.HiddenReason.SECRET)
        self.assertEqual(copy_options["input"], "SECRET-CLIPBOARD-BODY")
        self.assertEqual(copy_options["timeout"], 5)
        self.assertFalse(copy_options["check"])
        record_argv, record_options = calls[1]
        self.assertEqual(
            record_argv,
            (
                "nucleus",
                "utils",
                "harness",
                "report-sandbox",
                "hermes",
                "--format",
                "check",
            ),
        )
        self.assertIs(record_options["display"], self.mod.stream.Display.HIDDEN)
        self.assertEqual(record_options["label"], "hermes-bridge")
        self.assertIs(record_options["reason"], self.mod.stream.HiddenReason.BACKGROUND)
        self.assertEqual(record_options["timeout"], 5)
        self.assertIs(record_options["stdio"], self.mod.stream.Stdio.DEVNULL)
        self.assertFalse(record_options["check"])


if __name__ == "__main__":
    unittest.main()
