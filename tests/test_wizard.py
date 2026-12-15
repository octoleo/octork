"""Exercise the interactive menus with temporary stores and no HTTP calls."""

import io
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from octork import actions, wizard
from octork.errors import OctorkError
from octork.store import Store


class WizardTests(unittest.TestCase):
    def setUp(self):
        home = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {
            "XDG_CONFIG_HOME": f"{home}/config",
            "XDG_STATE_HOME": f"{home}/state",
        }))
        self.store = Store()
        self.console = self.enterContext(redirect_stdout(io.StringIO()))
        factory = self.enterContext(patch.object(actions, "provider"))
        self.api = factory.return_value
        self.api.default_branch.return_value = "master"
        self.api.workflows.return_value = [
            {"name": "Preview", "path": ".github/workflows/test.yml", "state": "active"},
            {"name": "Old job", "path": ".github/workflows/old.yml", "state": "disabled_manually"},
        ]
        self.api.schema.return_value = {}

    def test_first_run_create_and_show_instructions(self):
        secret = "synthetic-token-value"
        answers = [
            "1", "../bad", "demo", "team", "trueChristian", "daily-scripture",
            "", "2", "1", "y",
        ]
        with (patch.object(actions, "token_prompt", return_value=secret),
              patch("builtins.input", side_effect=answers)):
            wizard.menu(self.store)
        self.assertEqual(self.store.token("team"), secret)
        self.assertEqual(self.store.task("demo"), {
            "provider": "github", "owner": "trueChristian", "repo": "daily-scripture",
            "workflow": "test.yml", "token": "team", "ref": "master", "inputs": {},
        })
        printed = self.console.getvalue()
        self.assertNotIn(secret, printed)
        self.assertIn("disabled", printed)
        self.assertIn("octork run demo", printed)
        self.assertIn("octoserat add --unit octork-dry@demo.service", printed)
        self.assertNotIn("octoserat add --unit octork@demo.service", printed)
        self.assertIn("octork octoserat demo --schedule daily --trigger 03:00 --live", printed)
        self.api.dispatch.assert_not_called()

    def test_reuse_token_choose_workflow_and_inputs(self):
        self.store.save_token("first", "one")
        self.store.save_token("second", "two")
        self.api.workflows.return_value.append({
            "name": "Deploy", "path": ".github/workflows/deploy.yaml", "state": "active",
        })
        self.api.schema.side_effect = [OctorkError("Missing workflow_dispatch")] + [{
            "stage": {"type": "choice", "options": ["prod", "dev"], "required": True},
            "count": {"type": "number", "required": True},
            "confirm": {"type": "boolean", "required": True},
            "title": {"type": "string", "default": "Ready"},
        }] * 2
        answers = ["2", "example", "app", "next", "1", "3", "other", "dev",
                   "", "wrong", "0", "false", "", "y"]
        with patch("builtins.input", side_effect=answers):
            wizard.configure(self.store, "deploy")
        task = self.store.task("deploy")
        self.assertEqual(task["inputs"], {"stage": "dev", "count": 0, "confirm": False})
        self.assertEqual(task["workflow"], "deploy.yaml")
        self.assertEqual(task["ref"], "next")
        self.assertEqual(task["token"], "second")
        self.api.dispatch.assert_not_called()

    def test_edit_saved_values_and_switch_target(self):
        self.store.save_token("team", "synthetic")
        task = {"provider": "github", "owner": "group", "repo": "tools", "ref": "main",
                "workflow": "test.yml", "inputs": {"one": "kept", "two": "gone"}, "token": "team"}
        self.store.save_task("demo", task)
        self.api.schema.return_value = {"one": {}, "two": {}}
        with patch("builtins.input", side_effect=["", "", "", "", "", "", ":clear", "y"]):
            wizard.configure(self.store, "demo", edit=True)
        self.assertEqual(self.store.task("demo")["inputs"], {"one": "kept"})
        with patch("builtins.input", side_effect=["", "", "new-repo", "", "1", "", "", "y"]):
            wizard.configure(self.store, "demo", edit=True)
        self.assertEqual(self.store.task("demo")["inputs"], {})

    def test_run_requires_explicit_confirmation(self):
        self.store.save_token("team", "synthetic")
        self.store.save_task("demo", {
            "provider": "github", "owner": "group", "repo": "tools", "ref": "main",
            "workflow": "test.yml", "inputs": {}, "token": "team",
        })
        with (patch("builtins.input", side_effect=["6", "1", "", "5", "1", "10"]),
              patch.object(actions, "run") as run):
            wizard.menu(self.store)
        run.assert_called_once_with(self.store, "demo", dry_run=True)

    def test_cancel_without_saving(self):
        self.store.save_token("team", "synthetic")
        with patch("builtins.input", side_effect=["1", "group", "tools", "", "1", ""]):
            wizard.configure(self.store, "demo")
        self.assertEqual(self.store.tasks(), [])
        self.api.dispatch.assert_not_called()

    def test_correct_repository_and_explicit_empty_input(self):
        self.store.save_token("team", "synthetic")
        self.api.default_branch.side_effect = [OctorkError("GitHub HTTP 404"), "main"]
        self.api.schema.return_value = {"title": {"default": "Report"}}
        answers = ["", "wrong", "name", "y", "group", "tools", "", "1", ":empty", "y"]
        with patch("builtins.input", side_effect=answers):
            wizard.configure(self.store, "demo")
        self.assertEqual(self.store.task("demo")["owner"], "group")
        self.assertEqual(self.store.task("demo")["inputs"], {"title": ""})
        self.api.dispatch.assert_not_called()

    def test_replace_requires_confirmation_and_never_displays_token(self):
        self.store.save_token("team", "existing-value")
        with (patch("builtins.input", side_effect=["4", "1", "", "4", "1", "y", "6"]),
              patch.object(actions, "token_prompt", return_value="replacement-value") as prompt):
            wizard.tokens_menu(self.store)
        prompt.assert_called_once()
        self.assertEqual(self.store.token("team"), "replacement-value")
        self.assertNotIn("replacement-value", self.console.getvalue())
        self.assertNotIn("existing-value", self.console.getvalue())
