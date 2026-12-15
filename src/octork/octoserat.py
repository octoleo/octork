"""Render copyable OctoSerat commands without calling the scheduler or GitHub."""

import re
from datetime import datetime, timedelta

from .errors import OctorkError
from .store import valid_name

_WEEKDAYS = frozenset("""
    1 mon monday 2 tue tues tuesday 3 wed wednesday 4 thu thur thurs thursday
    5 fri friday 6 sat saturday 7 sun sunday
""".split())


def _clock(value):
    if not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9](?::[0-5][0-9])?", value):
        raise OctorkError("Use a local 24-hour time in HH:MM or HH:MM:SS.")
    return datetime.strptime(value, "%H:%M" if len(value) == 5 else "%H:%M:%S")


def _timing(schedule, day, trigger, start, end):
    """Accept only the restricted clock and day syntax used by OctoSerat."""
    if schedule == "weekly":
        if not day or day.lower() not in _WEEKDAYS:
            raise OctorkError("Weekly schedules require --day with a weekday or 1 (Monday) to 7.")
    elif schedule == "monthly":
        if not re.fullmatch(r"[1-9]|[12][0-9]|3[01]", day or ""):
            raise OctorkError("Monthly schedules require --day from 1 to 31.")
    elif schedule != "daily" or day is not None:
        raise OctorkError("Use --day only with a weekly or monthly schedule.")

    when = f"--schedule {schedule}"
    if day:
        when += f" --day {day}"
    if trigger is not None and (start is not None or end is not None):
        raise OctorkError("Use --trigger on its own or specify a window with --start and --end.")
    if start is None:
        if end is not None:
            raise OctorkError("Supply --start when specifying --end.")
        if trigger is None:
            trigger = "03:00"
        _clock(trigger)
        return f"{when} --trigger {trigger}"

    begin = _clock(start)
    if end is None:
        end = (begin + timedelta(minutes=1)).strftime("%H:%M" if len(start) == 5 else "%H:%M:%S")
    elif _clock(end) == begin:
        raise OctorkError("The start and end must be different.")
    return f"{when} --start {start} --end {end}"


def instructions(name, *, schedule="daily", day=None, trigger=None, start=None, end=None, live=False):
    valid_name(name)
    timing = _timing(schedule, day, trigger, start, end)
    dry_unit = f"octork-dry@{name}.service"
    unit = f"octork@{name}.service" if live else dry_unit
    command = f"octoserat add --unit {unit} {timing}"
    version = "3.2" if start is None else "3.1"
    print(f"\nOctoSerat {version}+ · commands only · scheduler's local time")
    if start is None and trigger is None:
        print("Example trigger at 03:00. Choose a different time with")
        print(f"  octork octoserat {name} {timing}" + (" --live" if live else ""))
    if start is None:
        print("The scheduler releases the slot when the local command finishes.")
    else:
        print("The scheduler reserves the whole window and stops the service at its end.")
    if live:
        print("Live service. Once scheduled, it can dispatch a workflow on GitHub.")
        print("Check for other schedules first. Removing a test entry restarts an active scheduler.")
        print("Only if replacing a saved test entry, use")
        print(f"  octoserat remove --unit {dry_unit}")
    else:
        print("Test service. Each scheduled run checks GitHub without dispatching.")
    print(f"""
Preview the schedule change without saving
  {command} --dry-run

Save only when ready. This restarts an active scheduler and can start work immediately.
  systemctl --user daemon-reload
  {command}
  octoserat --check

If needed, start the scheduler as the same user after checking the schedule
  systemctl --user enable --now octoserat.service
  journalctl --user -u {unit} -n 20""")
    if not live:
        print(f"""
Print live setup instructions for this schedule
  octork octoserat {name} {timing} --live""")
    print("Octork made no schedule changes and started no services or workflows.")
