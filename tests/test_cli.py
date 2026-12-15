"""Exercise command routing, private storage and recovery without network access."""

import io
import json
import os
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

from octork import actions, cli
from octork.errors import OctorkError, UncertainDispatch
from octork.store import Store


class CommandTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {
            "XDG_CONFIG_HOME": str(self.home / "config"),
            "XDG_STATE_HOME": str(self.home / "state"),
        }))
        self.store = Store()
        self.secret = "test-credential-do-not-print"
        self.api = Mock()
        self.api.default_branch.return_value = "main"
        self.api.schema.return_value = {
            "message": {"type": "string"},
            "publish": {"type": "boolean", "default": False},
        }
        self.api.dispatch.return_value = {"id": 77, "url": "https://github.com/org/repo/actions/runs/77"}
        self.client = Mock(return_value=self.api)
        self.enterContext(patch.dict(actions.PROVIDERS, {"github": self.client}))
        self.cmd("tokens add work --stdin", stdin=self.secret + "\n")
        self.add("sample")

    def cmd(self, line, *, expected=0, stdin=""):
        output = io.StringIO()
        with (redirect_stdout(output), redirect_stderr(output),
              patch("sys.stdin", io.StringIO(stdin))):
            try:
                code = cli.main(line.split())
            except SystemExit as exc:
                code = exc.code
        result = output.getvalue()
        self.assertNotIn(self.secret, result)
        self.assertEqual(code, expected, result)
        return result

    def add(self, name, token="work"):
        return self.cmd(f"add {name} --owner org --repo repo --workflow run.yml "
                        f"--token {token} --input publish=false --input message=quiet=message")

    def test_permissions_and_alias_rotation(self):
        folder = self.home / "config/octork"
        for path in [folder, folder / "tokens", folder / "tasks"]:
            self.assertEqual(path.stat().st_mode & 0o777, 0o700)
        for path in [folder / "tokens/work", folder / "tasks/sample.json"]:
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        task = self.store.task("sample")
        self.assertNotIn(self.secret, json.dumps(task))
        self.assertEqual(task["inputs"], {"publish": False, "message": "quiet=message"})
        self.assertIn("sample", self.cmd("tokens list"))
        self.cmd("tokens remove work", expected=1)
        self.cmd("tokens replace work --stdin", stdin="replacement")
        self.assertIn("sample", self.cmd("list"))
        self.cmd("check --all")
        self.client.assert_called_with("replacement")
        self.cmd("remove sample")
        self.cmd("tokens remove work")
        self.assertEqual(self.store.tokens(), [])

    def test_no_unintended_dispatch_or_input_disclosure(self):
        for command in ["show sample", "octoserat sample", "check sample", "status sample",
                        "run sample --dry-run", "run --dry-run sample"]:
            self.assertNotIn("quiet=message", self.cmd(command))
        self.assertIn("octork-dry@sample.service", self.cmd("octoserat sample"))
        self.assertEqual(self.store.receipt("sample"), {})
        self.api.dispatch.assert_not_called()
        self.cmd("run sample --dry-run --force", expected=2)
        self.api.dispatch.assert_not_called()

    def test_equivalent_task_lock_and_status(self):
        self.cmd("tokens add other --stdin", stdin="another")
        self.add("alias", "other")
        self.assertIn("actions/runs/77", self.cmd("run sample"))
        self.cmd("run alias", expected=1)
        self.api.dispatch.assert_called_once_with("org", "repo", "run.yml", "main",
                                                  {"publish": False, "message": "quiet=message"})
        self.api.status.return_value = {"status": "completed", "conclusion": "success"}
        self.assertIn("success", self.cmd("status sample"))
        self.api.status.assert_called_once_with("org", "repo", 77)
        self.cmd("run sample --force")
        self.assertEqual(self.api.dispatch.call_count, 2)
        for path in (self.home / "state").rglob("*.json"):
            self.assertNotIn(self.secret, path.read_text())
            self.assertNotIn("quiet=message", path.read_text())

    def test_ambiguous_post_is_persistent_and_can_be_acknowledged(self):
        self.api.dispatch.side_effect = UncertainDispatch("Timed out")
        self.cmd("run sample", expected=3)
        self.cmd("run sample --dry-run")
        self.assertIn("unconfirmed", self.cmd("status sample"))
        self.api.dispatch.side_effect = None
        with patch("octork.actions.time.time", return_value=10**10):
            self.cmd("run sample", expected=3)
            self.cmd("acknowledge sample")
            self.api.dispatch.assert_called_once()
            self.cmd("run sample")
            self.cmd("acknowledge sample", expected=1)
        self.assertEqual(self.api.dispatch.call_count, 2)

    def test_interrupted_dispatch_guard_and_lock(self):
        with self.store.dispatch_lock(actions._key(self.store.task("sample"))):
            self.cmd("run sample --force", expected=1)
        self.api.dispatch.assert_not_called()
        self.api.dispatch.side_effect = KeyboardInterrupt()
        self.cmd("run sample", expected=130)
        self.cmd("run sample", expected=3)
        self.api.dispatch.assert_called_once()

    def test_definite_rejection_is_retryable(self):
        self.api.dispatch.side_effect = OctorkError("Rejected")
        self.cmd("run sample", expected=1)
        self.api.dispatch.side_effect = None
        self.cmd("run sample")
        self.assertEqual(self.api.dispatch.call_count, 2)

    def test_edit_during_validation_cancels_dispatch(self):
        def change(*args):
            changed = {**self.store.task("sample"), "ref": "next"}
            self.store.save_task("sample", changed, replace=True)
            return self.api.schema.return_value
        self.api.schema.side_effect = change
        self.cmd("run sample", expected=1)
        self.api.dispatch.assert_not_called()

    def test_validation_failure_and_invalid_names(self):
        self.api.schema.return_value = {}
        self.cmd("run sample", expected=1)
        self.cmd("show ../sample", expected=1)
        self.cmd("check --all", expected=1)
        self.cmd("check sample --all", expected=1)
        self.cmd("tokens add bad --stdin", stdin="a\nb", expected=1)
        self.cmd("add other --owner org --repo repo --workflow run.yml --token work "
                 "--input a=yes --input a=no", expected=1)
        self.api.dispatch.assert_not_called()

    def test_reject_readable_credentials_symlinks_and_invalid_tasks(self):
        root = self.home / "config/octork"
        credential = root / "tokens/work"
        credential.chmod(0o644)
        self.cmd("run sample", expected=1)
        credential.unlink()
        credential.symlink_to(root / "tasks/sample.json")
        self.cmd("run sample", expected=1)
        (root / "tasks/sample.json").write_text("{")
        self.cmd("run sample", expected=1)
        self.api.dispatch.assert_not_called()

    def test_cli_launch_wizard_and_quit(self):
        launcher = Path(__file__).resolve().parents[1] / "bin/octork"
        proc = subprocess.run([str(launcher)], input="10\n", text=True,
                              capture_output=True, timeout=10)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("Create a task", proc.stdout)


if __name__ == "__main__":
    unittest.main()
