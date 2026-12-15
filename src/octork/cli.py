"""Command parser. Only an explicit run or a confirmed wizard action can dispatch."""

import argparse
import os
import sys

from . import __version__, actions, octoserat, wizard
from .errors import OctorkError, UncertainDispatch
from .store import Store, valid_name


def parser():
    cli = argparse.ArgumentParser(prog="octork", allow_abbrev=False,
        description="Dispatch named GitHub workflows. Run without arguments for the wizard.")
    cli.add_argument("--version", action="version", version=f"octork {__version__}")
    commands = cli.add_subparsers(dest="command", metavar="COMMAND")
    commands.add_parser("list", help="list configured tasks")
    add = commands.add_parser("add", help="configure a task with the wizard or explicit options")
    add.add_argument("name", nargs="?")
    add.add_argument("--owner", help="GitHub user or organization")
    add.add_argument("--repo", help="repository name")
    add.add_argument("--workflow", help="workflow filename, including .yml or .yaml")
    add.add_argument("--ref", help="branch or tag (defaults to the repository default branch)")
    add.add_argument("--token", help="name of a stored token")
    add.add_argument("--input", action="append", metavar="KEY=VALUE", default=[],
                     help="workflow input, repeat for multiple inputs. Never pass credentials.")
    for command, help_text in [
        ("edit", "edit a task in the wizard"),
        ("show", "inspect the task target and input names"),
        ("remove", "delete one local task"),
        ("acknowledge", "clear an uncertain result after manual verification, without sending"),
        ("status", "show the latest dispatch and query GitHub for its result"),
    ]:
        child = commands.add_parser(command, help=help_text)
        child.add_argument("name")
    setup = commands.add_parser(
        "octoserat", help="print OctoSerat setup commands", allow_abbrev=False,
        description="Print commands only. Times use the scheduler's local clock. "
                    "Without a time the example uses --trigger 03:00.",
    )
    setup.add_argument("name", help="saved task name")
    setup.add_argument("--schedule", choices=("daily", "weekly", "monthly"), default="daily",
                       help="recurrence for the printed commands (default daily)")
    setup.add_argument("--day", help="weekday for weekly schedules or 1–31 for monthly schedules")
    setup.add_argument("--trigger", metavar="TIME", help="start once at HH:MM or HH:MM:SS and let Octork finish")
    setup.add_argument("--start", metavar="TIME", help="window start in HH:MM or HH:MM:SS")
    setup.add_argument("--end", metavar="TIME", help="window end (default one minute after start)")
    setup.add_argument("--live", action="store_true",
                       help="print setup for the live service (default is the test service)")
    check = commands.add_parser("check", help="validate saved tasks without dispatching")
    check.add_argument("name", nargs="?")
    check.add_argument("--all", action="store_true", help="check every task")
    run = commands.add_parser("run", help="trigger a workflow or perform a read-only dry run",
                              allow_abbrev=False)
    run.add_argument("name")
    options = run.add_mutually_exclusive_group()
    options.add_argument("--dry-run", action="store_true", help="validate with GET requests only")
    options.add_argument("--force", action="store_true",
                         help="resubmit after checking for a previous or unconfirmed dispatch")
    tokens = commands.add_parser("tokens", help="manage reusable credentials")
    sub = tokens.add_subparsers(dest="action")
    sub.add_parser("list", help="show names and referencing tasks")
    for command in ("add", "replace", "test", "remove"):
        child = sub.add_parser(command)
        child.add_argument("name")
        if command in ("add", "replace"):
            child.add_argument("--stdin", action="store_true",
                               help="read a single secret from a pipe or file")
    return cli


def _tokens(store, args):
    if args.action is None:
        wizard.tokens_menu(store)
    elif args.action == "list":
        actions.list_tokens(store)
    elif args.action == "test":
        actions.check_token(store, args.name)
    elif args.action == "remove":
        store.remove_token(args.name)
        print(f"Removed token {args.name}.")
    else:
        if args.stdin:
            if sys.stdin.isatty():
                raise OctorkError("Omit --stdin to enter a hidden token at a terminal.")
            secret = sys.stdin.read(4098).rstrip("\r\n")
        else:
            secret = actions.token_prompt()
        store.save_token(args.name, secret, replace=args.action == "replace")
        print(f"Saved token {args.name}.")


def _add(store, args):
    if not any((args.owner, args.repo, args.workflow, args.ref, args.token, args.input)):
        wizard.configure(store, args.name)
        return
    if not all((args.name, args.owner, args.repo, args.workflow, args.token)):
        raise OctorkError("Supply NAME, --owner, --repo, --workflow and --token, or use octork add.")
    name = valid_name(args.name)
    inputs = {}
    for pair in args.input:
        key, sep, value = pair.partition("=")
        if not key or not sep or key in inputs:
            raise OctorkError("Use --input KEY=VALUE once per input name.")
        inputs[key] = value
    ref = args.ref or actions.provider(store, args.token).default_branch(args.owner, args.repo)
    task = actions.validate_task(store, {
        "provider": "github", "owner": args.owner, "repo": args.repo, "ref": ref,
        "workflow": args.workflow, "token": args.token, "inputs": inputs,
    })
    store.save_task(name, task)
    actions.instructions(name)


def _execute(store, args):
    if args.command is None:
        wizard.menu(store)
    elif args.command == "tokens":
        _tokens(store, args)
    elif args.command == "add":
        _add(store, args)
    elif args.command == "edit":
        wizard.configure(store, args.name, edit=True)
    elif args.command == "remove":
        store.remove_task(args.name)
        print(f"Removed task {args.name}. Check for any remaining external schedules.")
    elif args.command == "list":
        actions.list_tasks(store)
    elif args.command == "octoserat":
        store.task(args.name)
        octoserat.instructions(args.name, schedule=args.schedule, day=args.day,
                               trigger=args.trigger, start=args.start, end=args.end, live=args.live)
    elif args.command == "check":
        if args.all == bool(args.name):
            raise OctorkError("Specify a task name or --all.")
        names = store.tasks() if args.all else [args.name]
        if not names:
            raise OctorkError("No tasks to check.")
        failed = 0
        for name in names:
            try:
                actions.check(store, name)
            except OctorkError as exc:
                print(f"{name}: {exc}", file=sys.stderr)
                failed += 1
        if failed:
            raise OctorkError(f"{failed} task(s) failed validation.")
    elif args.command == "run":
        actions.run(store, args.name, dry_run=args.dry_run, force=args.force)
    elif args.command == "show":
        actions.show(store, args.name)
    elif args.command == "acknowledge":
        actions.acknowledge(store, args.name)
    elif args.command == "status":
        actions.status(store, args.name)


def main(argv=None):
    args = parser().parse_args(argv)
    previous_umask = os.umask(0o077)
    try:
        _execute(Store(), args)
    except UncertainDispatch as exc:
        print(f"octork: {exc}", file=sys.stderr)
        return 3
    except (OctorkError, OSError, UnicodeError) as exc:
        print(f"octork: {exc}", file=sys.stderr)
        return 1
    except (KeyboardInterrupt, EOFError):
        print("\nCancelled.", file=sys.stderr)
        return 130
    finally:
        os.umask(previous_umask)
    return 0
