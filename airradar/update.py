"""Updates from GitHub, for the settings page. The work is done by
/usr/local/bin/airradar-update (tools/airradar-update.py), which runs as its
own systemd service so it survives the restart of the radar."""
import datetime
import json
import os
import subprocess
import time

from . import __version__

UPDATER = "/usr/local/bin/airradar-update"
STATUS = "/var/lib/pizeroairradar/update.json"
AUTO_HOUR = 3           # local time; the updater does nothing when already up to date


def version():
    """git describe of the installed code (written by install.sh), else the package version."""
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "VERSION"), encoding="utf-8") as f:
            v = f.read().strip()
            if v:
                return v
    except OSError:
        pass
    return __version__


def available():
    return os.path.exists(UPDATER) and os.path.isdir("/opt/pizeroairradar/src/.git")


def check(channel=None):
    """{"current", "latest", "update": bool} or {"error": ...}. Takes a few seconds (git ls-remote).
    channel: "stable" or "alpha"; None uses the saved setting."""
    if not available():
        return {"error": "Updates need the radar's git checkout: install from a git clone."}
    try:
        r = subprocess.run(["/usr/bin/python3", UPDATER, "--check", "--json"]
                           + ([f"--{channel}"] if channel in ("stable", "alpha") else []),
                           capture_output=True, text=True, timeout=120)
        return json.loads(r.stdout.strip().splitlines()[-1])
    except (OSError, ValueError, IndexError, subprocess.TimeoutExpired) as e:
        return {"error": f"check failed: {e}"}


def start_install():
    """Start the update in its own service; the radar restarts when it installs."""
    if not available():
        return "Updates are only available on the radar."
    r = subprocess.run(["systemctl", "start", "--no-block", "airradar-update.service"],
                       capture_output=True, text=True)
    return None if r.returncode == 0 else (r.stderr.strip() or "could not start the update")


def last_status():
    try:
        with open(STATUS, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


AUTO_DAYS = {"daily": 1, "weekly": 7, "monthly": 30}


class AutoUpdate:
    """Starts the updater at AUTO_HOUR when auto_update is on and the last run
    (by hand or automatic) is at least a day, week or month old."""

    def __init__(self):
        self.done_for = None

    def tick(self, cfg):
        if not cfg.get("auto_update") or not available():
            return
        now = datetime.datetime.now()
        if now.hour != AUTO_HOUR or self.done_for == now.date():
            return
        self.done_for = now.date()
        last = last_status().get("time", 0)
        days = AUTO_DAYS.get(cfg.get("auto_update_every"), 7)
        if time.time() - last >= days * 86400 - 6 * 3600:   # a few hours' slack: same night each time
            start_install()
