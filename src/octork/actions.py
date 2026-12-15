"""Operations shared by the CLI, wizard and systemd user services."""

import getpass
import hashlib
import json
import time
import warnings
from datetime import datetime, timezone

from .errors import OctorkError, UncertainDispatch
from .github import GitHub, validate_inputs
from .store import check_fields, valid_name

DUPLICATE_SECONDS = 120
PROVIDERS = {"github": GitHub}


def provider(store, token_name, kind="github"):
    """All providers implement discovery, schema, dispatch and status."""
    if kind not in PROVIDERS:
        raise OctorkError("Unsupported provider.")
    return PROVIDERS[kind](store.token(token_name))


def token_prompt():
    # getpass normally falls back to echoed input if no usable TTY exists.
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            return getpass.getpass("GitHub token (hidden): ")
        except getpass.GetPassWarning:
            raise OctorkError("Use a terminal or supply the token via --stdin.") from None


def list_tokens(store):
    names = store.tokens()
    if not names:
        print("No tokens. Use octork tokens add NAME.")
    for name in names:
        print(f"{name}  {', '.join(store.users(name)) or '(unused)'}")


def check_token(store, name):
    print(f"{name} authenticates as {provider(store, name).identity()!r}.")


def _target(task):
    return f"{task['owner']}/{task['repo']}  {task['workflow']}  ref={task['ref']}"


def show(store, name):
    task = store.task(name)
    print(f"{name}  {_target(task)}  token={task['token']}")
    print("Inputs:", ", ".join(sorted(task["inputs"])) or "(workflow defaults)")


def list_tasks(store):
    names = store.tasks()
    if not names:
        print("No tasks. Use octork add.")
    for name in names:
        print(f"{name}  {_target(store.task(name))}")


def instructions(name):
    valid_name(name)
    print(f"""
Manual commands
  octork run {name} --dry-run
  octork run {name}
  octork status {name}

Optional OctoSerat setup (as the same user)
  systemctl --user daemon-reload
  octoserat configure

Choose Fixed time, set your own start and end in the scheduler's local
time, and use this read-only test service first:
  octork-dry@{name}.service

  octoserat --check
  systemctl --user enable --now octoserat.service
  journalctl --user -u octork-dry@{name}.service -n 20

For live operation, replace the dry service in the OctoSerat wizard with:
  octork@{name}.service
Only enable the scheduler. Changes to an active schedule can start work
immediately inside an open window. No schedule was changed by Octork.""")


def _validate(client, task):
    check_fields(task)
    schema = client.schema(task["owner"], task["repo"], task["workflow"], task["ref"])
    return {**task, "inputs": validate_inputs(schema, task["inputs"])}


def validate_task(store, task):
    return _validate(provider(store, task["token"], task["provider"]), task)


def check(store, name):
    task = validate_task(store, store.task(name))
    print(f"{name}  {_target(task)}  workflow_dispatch and inputs verified.")


def _key(task):
    # Task and credential aliases must not bypass a dispatch guard.
    target = {k: v for k, v in task.items() if k != "token"}
    for field in ("owner", "repo"):
        target[field] = target[field].casefold()
    return hashlib.sha256(json.dumps(target, sort_keys=True).encode()).hexdigest()


def acknowledge(store, name):
    """Clear an unknown result after manual inspection, without sending again."""
    task = store.task(name)
    key = _key(task)
    with store.dispatch_lock(key):
        previous = store.previous_dispatch(key)
        if previous.get("result") != "unconfirmed":
            raise OctorkError("No unconfirmed dispatch for this target.")
        store.record(name, key, {**previous, "result": "acknowledged"})
        print(f"Acknowledged the previous dispatch for {name}. No dispatch sent.")


def run(store, name, *, dry_run=False, force=False):
    saved = store.task(name)
    client = provider(store, saved["token"], saved["provider"])
    task = _validate(client, saved)
    if dry_run:
        print(f"Dry run of {name}  {_target(task)}")
        print("Validated inputs:", ", ".join(sorted(task["inputs"])) or "(workflow defaults)")
        print("No dispatch sent. Write permission and job success remain untested.")
        return

    key = _key(task)
    with store.dispatch_lock(key):
        if saved != store.task(name):
            raise OctorkError("Task changed during validation. Recheck before running.")
        last = store.previous_dispatch(key)
        now = time.time()
        if last and not force:
            if last["result"] == "unconfirmed":
                raise UncertainDispatch(
                    "Unconfirmed dispatch. Inspect GitHub Actions, then use octork acknowledge NAME to resume."
                )
            if last["result"] in ("accepted", "acknowledged") and now - last["time"] < DUPLICATE_SECONDS:
                raise OctorkError("Already dispatched within 120 seconds. Check status before using --force.")

        # Record intent before sending. A lost connection, kill or restart must
        # never automatically retry a POST that might already have succeeded.
        receipt = {k: task[k] for k in ("owner", "repo", "workflow", "ref")}
        receipt.update(time=now, result="unconfirmed")
        store.record(name, key, receipt)
        try:
            response = client.dispatch(task["owner"], task["repo"], task["workflow"],
                                       task["ref"], task["inputs"])
        except UncertainDispatch:
            raise
        except OctorkError:
            store.record(name, key, {**receipt, "result": "rejected"})
            raise
        receipt.update(result="accepted", **response)
        store.record(name, key, receipt)
        print(f"Dispatch accepted for {name}.")
        if "url" in response:
            print(response["url"])
        else:
            print("The provider returned no run ID. Check the repository Actions page.")


def status(store, name):
    task = store.task(name)
    last = store.receipt(name)
    if not last:
        print(f"No live dispatch recorded for {name}.")
        return
    stamp = datetime.fromtimestamp(last["time"], timezone.utc).isoformat(timespec="seconds")
    print(f"{name}  {_target(last)}  {stamp}  {last['result']}")
    if "id" in last:
        print(last["url"])
        if (last["owner"], last["repo"]) != (task["owner"], task["repo"]):
            print("The task now targets a different repository. See the previous run above.")
            return
        client = provider(store, task["token"], task["provider"])
        detail = client.status(last["owner"], last["repo"], last["id"])
        print("GitHub:", detail["status"], detail.get("conclusion") or "")
