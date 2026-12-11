"""Network details shown on the settings page and on the round screen."""
import re
import socket
import subprocess
import time


def local_ip():
    """The address other devices on the network reach us at (no traffic is sent)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.0.2.1", 9))
        return s.getsockname()[0]
    except OSError:
        return None
    finally:
        s.close()


_mdns = [None, 0.0]   # (name, time asked)


def mdns_name():
    """The .local name others reach us at, e.g. airradar-89ab.local.
    Asked from Avahi, because when two devices claim the same name Avahi
    renames the second one (airradar-2.local) and the hostname no longer
    matches. Falls back to <hostname>.local (PC, no Avahi). Cached 30 s."""
    now = time.monotonic()
    if _mdns[0] and now - _mdns[1] < 30:
        return _mdns[0]
    name = None
    try:
        p = subprocess.run(["dbus-send", "--system", "--print-reply", "--reply-timeout=2000",
                            "--dest=org.freedesktop.Avahi", "/", "org.freedesktop.Avahi.Server.GetHostNameFqdn"],
                           capture_output=True, text=True, timeout=3)
        m = re.search(r'string "([^"]+)"', p.stdout) if p.returncode == 0 else None
        if m and m.group(1).endswith(".local"):
            name = m.group(1).lower()
    except (OSError, subprocess.TimeoutExpired):
        pass
    if not name:
        name = f"{socket.gethostname().split('.')[0].lower() or 'airradar'}.local"
    _mdns[:] = [name, now]
    return name


def settings_url(port=80):
    """mDNS address of the settings page, e.g. http://airradar-89ab.local/."""
    return f"http://{mdns_name()}{'' if port in (80, None) else f':{port}'}/"


def mac_address():
    """MAC of the interface with the default route (Linux), else of any interface."""
    try:
        with open("/proc/net/route") as f:
            for line in f.readlines()[1:]:
                parts = line.split()
                if len(parts) > 2 and parts[1] == "00000000":
                    with open(f"/sys/class/net/{parts[0]}/address") as a:
                        return f"{a.read().strip()} ({parts[0]})"
    except OSError:
        pass
    import uuid
    n = uuid.getnode()
    return ":".join(f"{(n >> s) & 0xff:02x}" for s in range(40, -1, -8))
