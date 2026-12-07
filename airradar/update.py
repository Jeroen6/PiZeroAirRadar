"""Updates from GitHub, for the settings page. The work is done by
/usr/local/bin/airradar-update (tools/airradar-update.py), which runs as its
own systemd service so it survives the restart of the radar."""
import datetime
import json
import os
import subprocess

from . import __version__

UPDATER = "/usr/local/bin/airradar-update"
STATUS = "/var/lib/pizeroairradar/update.json"
NIGHTLY_HOUR = 3        # local time; the updater does nothing when already up to date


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


def check():
    """{"current", "latest", "update": bool} or {"error": ...}. Takes a few seconds (git fetch)."""
    if not available():
        return {"error": "Updates need the radar's git checkout: install from a git clone."}
    try:
        r = subprocess.run(["/usr/bin/python3", UPDATER, "--check", "--json"],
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


class Nightly:
    """Starts the updater once a night when auto_update is on."""

    def __init__(self):
        self.done_for = None

    def tick(self, cfg):
        if not cfg.get("auto_update") or not available():
            return
        now = datetime.datetime.now()
        if now.hour == NIGHTLY_HOUR and self.done_for != now.date():
            self.done_for = now.date()
            start_install()
