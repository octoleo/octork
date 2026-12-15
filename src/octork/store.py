"""Private per-user tasks, credentials and dispatch receipts."""

import fcntl
import json
import os
import re
import stat
import tempfile
from contextlib import contextmanager
from pathlib import Path

from .errors import OctorkError


def valid_name(name):
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", name):
        raise OctorkError("Use 1–64 letters, digits, dashes or underscores, starting with a letter or digit.")
    return name


def _directory(path):
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
        raise OctorkError(f"Expected a private directory owned by you: {path}")
    if info.st_mode & 0o077:
        path.chmod(0o700)
    return path


def _base(variable, default):
    root = Path(os.environ.get(variable, ""))
    if not root.is_absolute():
        root = Path.home() / default
    return _directory(root / "octork")


def _read(path):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        raise OctorkError(f"No saved {path.parent.name.rstrip('s')} named {path.stem}.") from None
    with os.fdopen(fd, encoding="utf-8") as stream:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_mode & 0o077 or info.st_nlink != 1):
            raise OctorkError(f"Expected a private file owned by you with mode 0600: {path}")
        return stream.read()


def _json(path):
    try:
        data = json.loads(_read(path))
    except (ValueError, RecursionError):
        raise OctorkError(f"Invalid JSON in {path}.") from None
    if not isinstance(data, dict):
        raise OctorkError(f"Expected an object in {path}.")
    return data


def _save(path, contents):
    """Never leave partially written tasks or credentials after an interruption."""
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                     prefix=".tmp-", delete=False) as out:
        temp = Path(out.name)
        try:
            out.write(contents)
            out.flush()
            os.fsync(out.fileno())
            os.replace(temp, path)
            directory = os.open(path.parent, os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            temp.unlink(missing_ok=True)


def _check_secret(secret):
    if not isinstance(secret, str) or not re.fullmatch(r"[!-~]{1,4096}", secret):
        raise OctorkError("A token must be a single nonempty value without whitespace.")
    return secret


def check_fields(task):
    required = {"provider", "owner", "repo", "workflow", "ref", "token", "inputs"}
    if set(task) != required or task.get("provider") != "github":
        raise OctorkError("Invalid task fields or unsupported provider. Reconfigure this task.")
    valid_name(task["token"])
    for field in ("owner", "repo", "workflow", "ref"):
        value = task[field]
        if not isinstance(value, str) or not value.isprintable() or not value.strip():
            raise OctorkError(f"Supply a valid {field}.")
    for key in ("owner", "repo"):
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", task[key]) or task[key] in (".", ".."):
            raise OctorkError(f"Invalid GitHub {key}.")
    if "/" in task["workflow"] or not task["workflow"].endswith((".yml", ".yaml")):
        raise OctorkError("Use a workflow filename ending in .yml or .yaml.")
    if not isinstance(task["inputs"], dict):
        raise OctorkError("Expected a mapping of workflow inputs.")
    return task


class Store:
    def __init__(self):
        config = _base("XDG_CONFIG_HOME", ".config")
        state = _base("XDG_STATE_HOME", ".local/state")
        self._tasks = _directory(config / "tasks")
        self._tokens = _directory(config / "tokens")
        self._runs = _directory(state / "runs")
        self._locks = _directory(state / "locks")
        self._guards = _directory(state / "dispatches")
        self._config = config

    @contextmanager
    def _lock(self, path, wait=True):
        fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
            except BlockingIOError:
                raise OctorkError("Another Octork command is dispatching this workflow.") from None
            yield
        finally:
            os.close(fd)

    def tasks(self):
        return sorted(p.stem for p in self._tasks.glob("*.json") if not p.name.startswith("."))

    def tokens(self):
        return sorted(p.name for p in self._tokens.iterdir() if not p.name.startswith("."))

    def users(self, token_name):
        return [name for name in self.tasks() if self.task(name)["token"] == token_name]

    def task(self, name):
        return check_fields(_json(self._tasks / f"{valid_name(name)}.json"))

    def token(self, name):
        return _check_secret(_read(self._tokens / valid_name(name)).rstrip("\r\n"))

    @staticmethod
    def _check_write(path, replace):
        if not replace and path.exists():
            raise OctorkError(f"{path.stem} already exists.")
        if replace and not path.exists():
            raise OctorkError(f"{path.stem} does not exist.")

    def save_task(self, name, task, *, replace=False):
        path = self._tasks / f"{valid_name(name)}.json"
        with self._lock(self._config / ".lock"):
            self._check_write(path, replace)
            self.token(check_fields(task)["token"])
            _save(path, json.dumps(task, indent=2, allow_nan=False) + "\n")

    def save_token(self, name, secret, *, replace=False):
        path = self._tokens / valid_name(name)
        with self._lock(self._config / ".lock"):
            self._check_write(path, replace)
            _save(path, _check_secret(secret) + "\n")

    def remove_token(self, name):
        path = self._tokens / valid_name(name)
        with self._lock(self._config / ".lock"):
            users = self.users(name)
            if users:
                raise OctorkError(f"Token {name} is used by {', '.join(users)}.")
            self._check_write(path, True)
            path.unlink()

    def remove_task(self, name):
        path = self._tasks / f"{valid_name(name)}.json"
        with self._lock(self._config / ".lock"):
            self._check_write(path, True)
            path.unlink()
            (self._runs / path.name).unlink(missing_ok=True)

    def dispatch_lock(self, key):
        return self._lock(self._locks / valid_name(key), wait=False)

    def previous_dispatch(self, key):
        path = self._guards / f"{valid_name(key)}.json"
        return _json(path) if path.exists() else {}

    def receipt(self, name):
        path = self._runs / f"{valid_name(name)}.json"
        return _json(path) if path.exists() else {}

    def record(self, name, key, receipt):
        contents = json.dumps(receipt, allow_nan=False) + "\n"
        _save(self._guards / f"{valid_name(key)}.json", contents)
        _save(self._runs / f"{valid_name(name)}.json", contents)
