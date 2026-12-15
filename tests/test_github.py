"""Exercise GitHub wire formats and malformed responses without network access."""

import http.client
import json
import unittest
from unittest.mock import Mock, patch

from octork.errors import OctorkError, UncertainDispatch
from octork.github import GitHub, validate_inputs, workflow_inputs


WORKFLOW = """
on:
  push:
  workflow_dispatch:
    inputs:
      on:
        type: choice
        options: [yes, no, on, off, '001']
        required: true
        default: no
      publish:
        type: boolean
        default: false
      count:
        type: number
        required: true
      destination:
        type: environment
      notes:
        description: Text
"""


class InputsTest(unittest.TestCase):
    def test_event_forms(self):
        for document in ("on: workflow_dispatch", "on: [push, workflow_dispatch]",
                         "'on': {workflow_dispatch: null}", "on:\n  workflow_dispatch:",
                         "on: {workflow_dispatch: {}}"):
            with self.subTest(document=document):
                self.assertEqual(workflow_inputs(document), {})

    def test_typed_inputs_preserve_yaml_strings(self):
        schema = workflow_inputs(WORKFLOW)
        self.assertEqual(schema["on"]["options"], ["yes", "no", "on", "off", "001"])
        self.assertEqual(schema["on"]["default"], "no")
        self.assertIs(schema["publish"]["default"], False)
        supplied = {"count": "-2.5", "publish": "true", "destination": "test",
                    "notes": "true", "on": "off"}
        self.assertEqual(validate_inputs(schema, supplied),
                         {**supplied, "count": -2.5, "publish": True})
        self.assertEqual(validate_inputs(schema, {"count": 0}), {"count": 0})

    def test_invalid_yaml_or_missing_trigger(self):
        for document in ("on: [push]", "on: {push: {}}", "on: [",
                         "on: workflow_dispatch_extra", "on: {workflow_dispatch: []}",
                         WORKFLOW.replace("type: boolean", "type: secret"),
                         WORKFLOW.replace("options:", "invalid:"),
                         WORKFLOW.replace("required: true", "required: maybe")):
            with self.subTest(document=document), self.assertRaises(OctorkError):
                workflow_inputs(document)

    def test_bad_values_and_size_limits(self):
        schema = workflow_inputs(WORKFLOW)
        for invalid in ({"count": True}, {"count": "nan"}, {"count": "1e9999"},
                        {"count": None}, {"publish": 1}, {"publish": "yes"},
                        {"destination": []}, {"on": "other"}, {"notes": "x" * 65536},
                        {"notes": False}, {"unknown": "v"}):
            with self.subTest(field=next(iter(invalid))), self.assertRaises(OctorkError):
                validate_inputs(schema, {"count": "10", **invalid})
        with self.assertRaisesRegex(OctorkError, "Missing required"):
            validate_inputs(schema, {})
        with self.assertRaisesRegex(OctorkError, "25"):
            validate_inputs({}, {str(i): "v" for i in range(26)})


def response(data=None, code=200):
    obj = Mock(status=code)
    obj.read.return_value = data if isinstance(data, bytes) else json.dumps(data).encode()
    return obj


class ApiTest(unittest.TestCase):
    def setUp(self):
        self.client = GitHub("test-token")
        patcher = patch("octork.github.http.client.HTTPSConnection")
        self.factory = patcher.start()
        self.addCleanup(patcher.stop)
        self.conn = self.factory.return_value

    def test_discovery_and_pagination(self):
        def item(index):
            return {"id": index, "name": "CI", "state": "active",
                    "path": f".github/workflows/ci{index}.yml"}

        self.conn.getresponse.side_effect = [
            response({"login": "leo"}),
            response({"workflows": [item(i) for i in range(1, 101)], "total_count": 101}),
            response({"workflows": [item(101)], "total_count": 101}),
        ]
        self.assertEqual(self.client.identity(), "leo")
        items = self.client.workflows("octoleo", "octork")
        self.assertEqual(len(items), 101)
        self.assertEqual(items[-1], item(101))
        self.assertIn("page=2", self.conn.request.call_args.args[1])

    def test_check_reads_both_refs_without_dispatch(self):
        self.conn.getresponse.side_effect = [
            response({"state": "active"}), response({"default_branch": "main"}),
            response(b"on: workflow_dispatch"), response(WORKFLOW.encode()),
        ]
        schema = self.client.schema("octoleo", "octork", "run now.yml", "branch/v2")
        self.assertIn("count", schema)
        calls = self.conn.request.call_args_list
        self.assertEqual(len(calls), 4)
        self.assertTrue(all(c.args[0] == "GET" for c in calls))
        self.assertIn("run%20now.yml?ref=main", calls[-2].args[1])
        self.assertIn("?ref=branch%2Fv2", calls[-1].args[1])
        self.assertEqual(calls[-1].args[3]["Accept"], "application/vnd.github.raw+json")

    def test_inactive_and_nondispatchable(self):
        self.conn.getresponse.side_effect = [
            response({"state": "disabled_manually"}),
            response({"state": "active"}), response({"default_branch": "main"}),
            response(b"on: push"),
        ]
        with self.assertRaisesRegex(OctorkError, "disabled"):
            self.client.schema("octoleo", "octork", "test.yml", "main")
        with self.assertRaisesRegex(OctorkError, "workflow_dispatch"):
            self.client.schema("octoleo", "octork", "test.yml", "branch")

    def test_dispatch_and_status(self):
        self.conn.getresponse.side_effect = [
            response({"workflow_run_id": 123, "html_url": "https://github.com/o/r/actions/runs/123"}),
            response({"status": "completed", "conclusion": "success"}),
        ]
        task = self.client.dispatch("o", "r", "build.yml", "feature/a", {"x": False, "n": 3})
        self.assertEqual(task, {"id": 123, "url": "https://github.com/o/r/actions/runs/123"})
        self.factory.assert_called_once_with("api.github.com", timeout=15)
        method, path, body, headers = self.conn.request.call_args.args
        self.assertEqual(method, "POST")
        self.assertEqual(path, "/repos/o/r/actions/workflows/build.yml/dispatches")
        self.assertEqual(headers["Authorization"], "Bearer test-token")
        self.assertEqual(headers["X-GitHub-Api-Version"], "2026-03-10")
        self.assertEqual(json.loads(body), {"ref": "feature/a", "inputs": {"x": "false", "n": "3"}})
        self.assertEqual(self.client.status("o", "r", task["id"]),
                         {"status": "completed", "conclusion": "success"})
        self.assertEqual(self.conn.request.call_args.args[1], "/repos/o/r/actions/runs/123")

    def test_dispatch_legacy_empty_response(self):
        self.conn.getresponse.return_value = response(b"", 204)
        self.assertEqual(self.client.dispatch("o", "r", "test.yaml", "main", {}), {})
        self.assertEqual(json.loads(self.conn.request.call_args.args[2]), {"ref": "main"})

    def test_rejections_never_redirect_retry_or_leak_secrets(self):
        for code in (301, 401, 403, 404, 422, 429):
            self.conn.reset_mock()
            self.conn.getresponse.return_value = response(b"test-token", code)
            with self.subTest(code=code), self.assertRaises(OctorkError) as ctx:
                self.client.dispatch("o", "r", "test.yml", "main", {})
            self.assertNotIsInstance(ctx.exception, UncertainDispatch)
            self.assertNotIn("test-token", str(ctx.exception))
            self.conn.request.assert_called_once()

    def test_uncertain_dispatches_never_retry(self):
        for result in (response(code=502), response(code=408), response(b"broken json"), response({}),
                       response({"workflow_run_id": "invalid"}), TimeoutError("test-token"),
                       http.client.RemoteDisconnected("test-token")):
            self.conn.reset_mock()
            self.conn.getresponse.side_effect = [result]
            with self.subTest(result=result), self.assertRaises(UncertainDispatch) as ctx:
                self.client.dispatch("o", "r", "test.yml", "main", {})
            self.assertNotIn("test-token", str(ctx.exception))
            self.conn.request.assert_called_once()

    def test_bad_paths_or_headers_rejected_before_network(self):
        with self.assertRaises(OctorkError):
            GitHub("test-token\r\n")
        with self.assertRaises(OctorkError):
            self.client.schema("o", "r", "../file.yml", "main")
        with self.assertRaises(OctorkError):
            self.client.workflows("o", "../other")
        self.factory.assert_not_called()


if __name__ == "__main__":
    unittest.main()
