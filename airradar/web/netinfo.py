"""Network details shown on the settings page and on the round screen."""
import socket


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


def settings_url(port=80):
    """mDNS address of the settings page, e.g. http://airradar.local/ (avahi on Pi OS)."""
    host = socket.gethostname().split(".")[0].lower() or "airradar"
    return f"http://{host}.local{'' if port in (80, None) else f':{port}'}/"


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
