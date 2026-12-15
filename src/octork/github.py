"""GitHub.com workflow discovery, validation and single-attempt dispatch."""

import http.client
import json
import math
import re
from urllib.parse import quote, urlencode

import yaml

from .errors import OctorkError, UncertainDispatch


def _typed(name, definition, value):
    """Normalize CLI values without interpreting strings as YAML or shell code."""
    kind = definition.get("type", "string")
    if kind == "boolean":
        if type(value) is bool:
            return value
        if isinstance(value, str) and value.lower() in ("true", "false"):
            return value.lower() == "true"
    elif kind == "number":
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except (ValueError, RecursionError):
                value = None
        if type(value) is int or (type(value) is float and math.isfinite(value)):
            return value
    elif kind in {"string", "choice", "environment"} and isinstance(value, str):
        if kind == "choice" and value not in definition.get("options", []):
            raise OctorkError(f"Select a listed choice for input {name!r}.")
        return value
    raise OctorkError(f"Expected {kind} for input {name!r}.")


def _wire(inputs):
    # The dispatch endpoint takes a key/value map. GitHub applies the workflow
    # types, including converting the lowercase strings true and false.
    return {k: v if isinstance(v, str) else json.dumps(v, allow_nan=False)
            for k, v in inputs.items()}


def validate_inputs(schema: dict, inputs: dict) -> dict:
    """Validate supplied inputs and let GitHub supply omitted defaults."""
    if not isinstance(inputs, dict) or not all(isinstance(k, str) for k in inputs):
        raise OctorkError("Workflow inputs must be an object with string keys.")
    if len(inputs) > 25:
        raise OctorkError("GitHub accepts at most 25 workflow inputs.")
    extra = inputs.keys() - schema.keys()
    if extra:
        raise OctorkError(f"Unknown workflow input {min(extra)!r}.")
    result = {}
    for name, definition in schema.items():
        if name in inputs:
            value = _typed(name, definition, inputs[name])
            if definition.get("required") and value == "":
                raise OctorkError(f"Supply required input {name!r}.")
            result[name] = value
        elif definition.get("required") and "default" not in definition:
            raise OctorkError(f"Missing required input {name!r}.")
    encoded = json.dumps(_wire(result), ensure_ascii=False, separators=(",", ":"))
    if len(encoded) > 65535:
        raise OctorkError("GitHub limits the inputs payload to 65,535 characters.")
    return result


def workflow_inputs(document: str | bytes) -> dict:
    """Extract dispatch inputs from scalar, sequence, and mapping event syntax."""
    try:
        # BaseLoader preserves 'on', 'off', choice labels like 'yes' and leading
        # zeros, and only creates mappings, lists and strings. Cast known fields.
        data = yaml.load(document, Loader=yaml.BaseLoader)
    except (yaml.YAMLError, RecursionError, ValueError):
        raise OctorkError("Cannot parse the workflow YAML.") from None
    events = data.get("on") if isinstance(data, dict) else None
    event = "workflow_dispatch"
    if events == event or (isinstance(events, list) and event in events):
        return {}
    if not isinstance(events, dict) or event not in events:
        raise OctorkError("Workflow does not declare workflow_dispatch.")
    dispatch = events[event]
    if dispatch in ("", "null", "~"):
        return {}
    inputs = dispatch.get("inputs", {}) if isinstance(dispatch, dict) else None
    if inputs in ("", "null", "~"):
        return {}
    if not isinstance(inputs, dict) or len(inputs) > 25:
        raise OctorkError("Expected up to 25 named workflow_dispatch inputs.")

    schema = {}
    for name, spec in inputs.items():
        if not isinstance(name, str) or not name or not name.isprintable():
            raise OctorkError("Invalid workflow input name.")
        if not isinstance(spec, dict):
            raise OctorkError(f"Invalid definition of input {name!r}.")
        kind = spec.get("type", "string")
        required = spec.get("required", "false")
        description = spec.get("description", "")
        if kind not in ("string", "environment", "boolean", "number", "choice"):
            raise OctorkError(f"Unsupported type for input {name!r}.")
        if (not isinstance(required, str) or required.lower() not in ("true", "false")
                or not isinstance(description, str)):
            raise OctorkError(f"Invalid metadata for input {name!r}.")
        field = {"type": kind, "required": required.lower() == "true",
                 "description": description}
        if kind == "choice":
            options = spec.get("options")
            if not isinstance(options, list) or not options or not all(
                    isinstance(option, str) for option in options):
                raise OctorkError(f"Expected choices for input {name!r}.")
            field["options"] = options
        if "default" in spec:
            field["default"] = _typed(name, field, spec["default"])
        schema[name] = field
    return schema


def _repo(owner, repo):
    for part in (owner, repo):
        if (not isinstance(part, str) or part in (".", "..")
                or not re.fullmatch(r"[A-Za-z0-9_.-]+", part)):
            raise OctorkError("Invalid GitHub owner or repository name.")
    return f"/repos/{owner}/{repo}"


def _file(workflow):
    if (not isinstance(workflow, str) or not workflow.isprintable()
            or "/" in workflow or "\\" in workflow or not workflow.endswith((".yml", ".yaml"))):
        raise OctorkError("Use the workflow file name including .yml or .yaml.")
    return quote(workflow, safe="")


def _field(data, name, expected=str):
    value = data.get(name)
    if type(value) is not expected or not value:
        raise OctorkError("Unexpected GitHub API response.")
    return value


class GitHub:
    """Authenticated, non-redirecting transport restricted to api.github.com."""

    def __init__(self, token: str):
        if not isinstance(token, str) or not re.fullmatch(r"[!-~]+", token):
            raise OctorkError("Invalid GitHub token format.")
        self._token = token

    def _request(self, path, *, body=None, raw=False):
        headers = {
            "Authorization": f"Bearer {self._token}",
            "Accept": "application/vnd.github.raw+json" if raw else "application/vnd.github+json",
            "X-GitHub-Api-Version": "2026-03-10",
            "User-Agent": "Octork",
        }
        payload = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            payload = json.dumps(body, separators=(",", ":"), ensure_ascii=False).encode()
        conn = http.client.HTTPSConnection("api.github.com", timeout=15)
        try:
            conn.request("POST" if body is not None else "GET", path, payload, headers)
            response = conn.getresponse()
            code = response.status
            if body is not None and code == 204:
                return None
            if code != 200:
                if body is not None and (code >= 500 or code == 408 or 200 <= code < 300):
                    raise UncertainDispatch(f"GitHub HTTP {code}. Check Actions before retrying.")
                hint = {
                    401: "Check the token and its expiry.",
                    403: "Check permissions, organization approval and rate limits.",
                    404: "Check the repository, workflow, ref and token access.",
                    422: "Check the workflow_dispatch event, ref and inputs.",
                    429: "Rate limited. Try again later.",
                }.get(code, "Request rejected. Redirects are disabled.")
                raise OctorkError(f"GitHub HTTP {code}. {hint}")
            content = response.read()
            if raw:
                return content
            data = json.loads(content)
            if not isinstance(data, dict):
                raise ValueError("Unexpected response format")
            return data
        except (OSError, http.client.HTTPException, ValueError, RecursionError):
            # Never include URLs with query data, the response body or credentials.
            if body is not None:
                raise UncertainDispatch(
                    "Dispatch outcome unknown. Check GitHub Actions before retrying."
                ) from None
            raise OctorkError("Failed to read a response from api.github.com.") from None
        finally:
            conn.close()

    def identity(self) -> str:
        return _field(self._request("/user"), "login")

    def default_branch(self, owner, repo) -> str:
        return _field(self._request(_repo(owner, repo)), "default_branch")

    def workflows(self, owner, repo) -> list[dict]:
        path = _repo(owner, repo) + "/actions/workflows"
        result = []
        page = 1
        while True:
            data = self._request(f"{path}?per_page=100&page={page}")
            items = data.get("workflows")
            if not isinstance(items, list) or not all(isinstance(w, dict) for w in items):
                raise OctorkError("Unexpected GitHub workflow list.")
            for item in items:
                result.append({"id": _field(item, "id", int),
                               "name": _field(item, "name"),
                               "path": _field(item, "path"),
                               "state": _field(item, "state")})
            if len(items) < 100 or len(result) == data.get("total_count"):
                return result
            page += 1

    def schema(self, owner, repo, workflow, ref) -> dict:
        root = _repo(owner, repo)
        filename = _file(workflow)
        wf = self._request(f"{root}/actions/workflows/{filename}")
        if wf.get("state") != "active":
            raise OctorkError("Workflow is disabled or inactive.")
        default = self.default_branch(owner, repo)
        path = f"{root}/contents/.github/workflows/{filename}"
        if not isinstance(ref, str) or not ref.strip():
            raise OctorkError("Choose a branch or tag.")
        # A dispatch must be enabled on the default branch. The selected ref
        # determines the actual input definitions used for the run.
        def read_schema(branch):
            content = self._request(path + "?" + urlencode({"ref": branch}), raw=True)
            return workflow_inputs(content)

        schema = read_schema(default)
        return schema if ref == default else read_schema(ref)

    def dispatch(self, owner, repo, workflow, ref, inputs) -> dict:
        root = _repo(owner, repo)
        path = f"{root}/actions/workflows/{_file(workflow)}/dispatches"
        body = {"ref": ref}
        if inputs:
            body["inputs"] = _wire(inputs)
        data = self._request(path, body=body)
        if data is None:
            return {}
        run_id = data.get("workflow_run_id")
        if type(run_id) is not int or run_id <= 0:
            raise UncertainDispatch("Missing run ID. Check GitHub Actions before retrying.")
        return {"id": run_id, "url": f"https://github.com/{owner}/{repo}/actions/runs/{run_id}"}

    def status(self, owner, repo, run_id) -> dict:
        if type(run_id) is not int or run_id <= 0:
            raise OctorkError("Invalid workflow run ID.")
        run = self._request(f"{_repo(owner, repo)}/actions/runs/{run_id}")
        return {"status": _field(run, "status"), "conclusion": run.get("conclusion")}
