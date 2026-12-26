"""Weekly background run via launchd (macOS): scan, rebuild the report, notify if needed."""
import os
import plistlib
import subprocess
from pathlib import Path

from . import config

import re

BASE_LABEL = "com.mailclean.weekly"


def _label() -> str:
    """One schedule per data folder, so several accounts can each have their own."""
    home = config.home().resolve()
    if home == (config.PROJECT_ROOT / "data").resolve():
        return BASE_LABEL
    return BASE_LABEL + "." + (re.sub(r"[^a-z0-9]+", "-", home.name.lower()).strip("-") or "other")


def _plist(label: str) -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{label}.plist"


def _home_flag() -> str:
    return "" if _label() == BASE_LABEL else f" --home {config.home()}"

DAYS = ["sun", "mon", "tue", "wed", "thu", "fri", "sat"]


def install(day: str, hour: int):
    LABEL = _label()
    PLIST = _plist(LABEL)
    home = config.home().resolve()  # launchd needs absolute paths
    logs = home / "logs"
    logs.mkdir(exist_ok=True)
    spec = {
        "Label": LABEL,
        "ProgramArguments": [str(config.PROJECT_ROOT / "mailclean"), "run"],
        "WorkingDirectory": str(config.PROJECT_ROOT),
        "EnvironmentVariables": {"MAILCLEAN_HOME": str(home)},
        "StartCalendarInterval": {"Weekday": DAYS.index(day), "Hour": hour, "Minute": 0},
        "StandardOutPath": str(logs / "run.log"),
        "StandardErrorPath": str(logs / "run.log"),
    }
    remove(quiet=True)
    PLIST.parent.mkdir(parents=True, exist_ok=True)
    PLIST.write_bytes(plistlib.dumps(spec))
    subprocess.run(["launchctl", "bootstrap", f"gui/{os.getuid()}", str(PLIST)], check=True)
    print(f"Scheduled: every {day.title()} at {hour:02d}:00 (runs at next wake if the Mac is asleep).")
    print(f"Log: {logs / 'run.log'}\nRemove with: ./mailclean{_home_flag()} schedule remove")


def remove(quiet=False):
    LABEL = _label()
    PLIST = _plist(LABEL)
    subprocess.run(["launchctl", "bootout", f"gui/{os.getuid()}/{LABEL}"], capture_output=True)
    existed = PLIST.exists()
    PLIST.unlink(missing_ok=True)
    if not quiet:
        print("Schedule removed." if existed else "No schedule was installed.")


def status():
    PLIST = _plist(_label())
    if not PLIST.exists():
        print(f"Not scheduled. Install with: ./mailclean{_home_flag()} schedule install")
        return
    when = plistlib.loads(PLIST.read_bytes())["StartCalendarInterval"]
    print(f"Scheduled every {DAYS[when['Weekday']].title()} at {when['Hour']:02d}:00  ({PLIST})")
