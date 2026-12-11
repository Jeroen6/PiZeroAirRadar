"""Wi-Fi setup through NetworkManager (nmcli), the default on Raspberry Pi OS Bookworm.

If the Pi has no network some time after boot, or when asked (quick menu on
the screen, or the settings page), it opens its own Wi-Fi network
"AirRadar-setup-XXXX" (last digits of the MAC) with a password shown on the round screen. A phone that
joins it is sent to the setup page (captive portal), where you pick your
Wi-Fi and enter its password; the Pi then leaves setup mode and joins it.

The Zero W has one radio, so it cannot run the setup network and join
another at the same time: the network list is scanned before setup starts,
and joining ends setup mode (it comes back if joining fails).
"""
import logging
import os
import random
import re
import shutil
import subprocess
import threading
import time

from .i18n import t

log = logging.getLogger(__name__)

IFACE = "wlan0"
AP_NAME = "airradar-setup"      # NetworkManager connection name


def _setup_ssid():
    """AirRadar-setup-89AB: the last 4 hex digits of this Pi's Wi-Fi MAC address,
    so two radars (or a neighbour's) never share a setup network name."""
    try:
        with open(f"/sys/class/net/{IFACE}/address") as f:
            mac = f.read().strip().replace(":", "")
        if len(mac) == 12:
            return f"AirRadar-setup-{mac[-4:].upper()}"
    except OSError:
        pass
    return "AirRadar-setup"


AP_SSID = _setup_ssid()
AP_IP = "10.42.0.1"             # NetworkManager's default for shared connections
NO_NETWORK_AFTER_S = 90.0       # after boot: start setup when still offline by then
RETRY_KNOWN_EVERY_S = 300.0     # in setup with nobody connected: try saved networks again
RETRY_KNOWN_WAIT_S = 45.0


def available():
    return shutil.which("nmcli") is not None


def nmcli(*args, timeout=30):
    """Run nmcli (argument list, no shell); return (ok, output)."""
    try:
        p = subprocess.run(["nmcli", *args], capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, str(e)
    out = (p.stdout + p.stderr).strip()
    return p.returncode == 0, out


def split_terse(line):
    """Split one line of `nmcli -t` output on unescaped colons."""
    parts = re.split(r"(?<!\\):", line)
    return [p.replace("\\:", ":").replace("\\\\", "\\") for p in parts]


def online():
    ok, out = nmcli("-t", "-g", "STATE", "general", timeout=10)
    return ok and out.startswith("connected") and "local only" not in out


def current_wifi():
    """(ssid, signal %) of the joined Wi-Fi, or (None, None)."""
    ok, out = nmcli("-t", "-f", "IN-USE,SSID,SIGNAL", "dev", "wifi", "list", "--rescan", "no", timeout=15)
    if ok:
        for line in out.splitlines():
            f = split_terse(line)
            if len(f) >= 3 and f[0] == "*":
                return f[1], f[2]
    return None, None


def scan():
    """Visible networks, strongest first: [{"ssid", "signal", "secure"}]."""
    nmcli("dev", "wifi", "rescan", "ifname", IFACE, timeout=20)
    time.sleep(3)
    ok, out = nmcli("-t", "-f", "SSID,SIGNAL,SECURITY", "dev", "wifi", "list", "ifname", IFACE,
                    "--rescan", "no", timeout=20)
    best = {}
    if ok:
        for line in out.splitlines():
            f = split_terse(line)
            if len(f) < 3 or not f[0] or f[0] == AP_SSID:
                continue
            try:
                signal = int(f[1])
            except ValueError:
                signal = 0
            if f[0] not in best or signal > best[f[0]]["signal"]:
                best[f[0]] = {"ssid": f[0], "signal": signal, "secure": bool(f[2].strip("- "))}
    return sorted(best.values(), key=lambda n: -n["signal"])


def connection_names():
    ok, out = nmcli("-t", "-f", "NAME", "con", "show", timeout=10)
    return set(split_terse(l)[0] for l in out.splitlines()) if ok else set()


def qr_matrix(data):
    """QR matrix (list of rows of bools) for any text, or None when
    python3-qrcode is not installed."""
    try:
        import qrcode
    except ImportError:
        return None
    q = qrcode.QRCode(border=2, error_correction=qrcode.constants.ERROR_CORRECT_L)
    q.add_data(data)
    q.make(fit=True)
    return q.get_matrix()


def wifi_qr(ssid, password):
    """QR matrix a phone camera reads as "join this Wi-Fi", or None."""
    def esc(s):
        return re.sub(r'([\\;,:"])', r"\\\1", s)
    return qr_matrix(f"WIFI:T:WPA;S:{esc(ssid)};P:{esc(password)};;")


PASSWORD_FILE = "/var/lib/pizeroairradar/wifi-setup-password"


def setup_password(path=PASSWORD_FILE):
    """The setup network's password: made once per radar and kept, so a phone
    that joined before still has the right one (a new one at every start made
    iPhones say "incorrect password" with the old saved one)."""
    try:
        with open(path, encoding="utf-8") as f:
            pw = f.read().strip()
        if len(pw) == 8 and pw.isdigit():
            return pw
    except OSError:
        pass
    pw = f"{random.SystemRandom().randrange(10**8):08d}"
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(pw + "\n")
        os.chmod(path, 0o600)
    except OSError as e:
        log.warning("Cannot save the setup password: %s", e)
    return pw


def valid_password(pw):
    return pw == "" or 8 <= len(pw) <= 63


class WifiManager(threading.Thread):
    """State for the screen and the setup page:
    mode: "normal" | "setup" (own network up) | "joining"
    """

    def __init__(self):
        super().__init__(daemon=True, name="wifi")
        self.lock = threading.Lock()
        self.cmd = None
        self.wake = threading.Event()
        self.mode = "normal"
        self.password = ""
        self.message = ""
        self.networks = []
        self.version = 0           # bumps whenever the screen text should change
        self.started = time.monotonic()

    # --- called from the main loop and the web server ------------------------
    def request(self, cmd, *args):
        with self.lock:
            self.cmd = (cmd, args)
        self.wake.set()

    def start_setup(self):
        self.request("setup")

    def join(self, ssid, password, hidden=False):
        self.request("join", ssid, password, hidden)

    def cancel(self):
        self.request("cancel")

    def screen(self):
        """Lines for the round screen, or None when the radar should show.
        A line ("<matrix>", size, "qr") is a QR code, size = pixels per module."""
        if self.mode == "setup":
            qr = wifi_qr(AP_SSID, self.password)
            if qr:
                lines = [(t("ws_title"), 22, "title"),
                         (qr, 6, "qr"),
                         (t("ws_scan"), 13, "dim"),
                         (("SSID", AP_SSID), 17, "pair"),
                         (("PSK", self.password), 17, "pair"),
                         (t("ws_then_open", ip=AP_IP), 13, "text")]
            else:
                lines = [(t("ws_title"), 26, "title"),
                         (t("ws_on_phone"), 15, "dim"),
                         (("SSID", AP_SSID), 21, "pair"),
                         (("PSK", self.password), 21, "pair"),
                         (t("ws_page_opens"), 15, "dim"),
                         (f"HTTP://{AP_IP}", 19, "text")]
            if self.message:
                lines.append((self.message, 13, "warn"))
            lines.append((t("ws_cancel"), 12, "dim"))
            return lines
        if self.mode == "joining":
            return [(t("ws_title"), 26, "title"), (self.message, 16, "text"),
                    (t("ws_half_minute"), 13, "dim")]
        return None

    def status(self):
        return {"mode": self.mode, "message": self.message, "networks": list(self.networks)}

    # --- thread ----------------------------------------------------------------
    def _set(self, mode=None, message=None):
        if mode is not None:
            self.mode = mode
        if message is not None:
            self.message = message
        self.version += 1

    def _take(self, timeout):
        self.wake.wait(timeout)
        self.wake.clear()
        with self.lock:
            cmd, self.cmd = self.cmd, None
        return cmd

    def run(self):
        # After boot: give saved networks time to connect.
        while self.mode == "normal":
            if online():
                break
            if time.monotonic() - self.started > NO_NETWORK_AFTER_S:
                log.warning("No network %d s after start: starting Wi-Fi setup", NO_NETWORK_AFTER_S)
                self._start_ap(t("wm_no_network"))
                break
            cmd = self._take(5)
            if cmd:
                self._do(cmd)
        last_retry = time.monotonic()
        while True:
            cmd = self._take(10)
            if cmd:
                self._do(cmd)
                last_retry = time.monotonic()
            elif self.mode == "setup" and time.monotonic() - last_retry > RETRY_KNOWN_EVERY_S:
                last_retry = time.monotonic()
                if not self._clients():
                    self._retry_known()

    def _do(self, cmd):
        name, args = cmd
        if name == "setup" and self.mode == "normal":
            self._start_ap("")
        elif name == "cancel" and self.mode == "setup":
            self._stop_ap()
            self._set("joining", t("wm_rejoining"))
            nmcli("dev", "connect", IFACE, timeout=45)   # best saved network
            if online() or self._wait_online(RETRY_KNOWN_WAIT_S):
                self._set("normal", "")
            else:
                self._start_ap(t("wm_rejoin_failed"))
        elif name == "join" and self.mode == "setup":
            self._join(*args)

    def _start_ap(self, message):
        self._set("joining", t("wm_starting"))
        self.networks = scan()
        if not self.password:
            self.password = setup_password()
        nmcli("con", "delete", AP_NAME, timeout=15)
        ok, out = nmcli(
            "con", "add", "type", "wifi", "ifname", IFACE, "con-name", AP_NAME, "autoconnect", "no",
            "ssid", AP_SSID, "802-11-wireless.mode", "ap", "802-11-wireless.band", "bg",
            "ipv4.method", "shared", "ipv6.method", "disabled",
            "wifi-sec.key-mgmt", "wpa-psk", "wifi-sec.psk", self.password,
            # Nothing else pinned (protocol, ciphers, PMF). On the Zero W, iPhones
            # fail any WPA2 (RSN) AP after handshake message 3/4 and report
            # "incorrect password", also with only proto rsn set. NetworkManager's
            # defaults give a WPA1/TKIP beacon here, which iPhones and Windows
            # join. Weaker, but it is a short-lived setup network.
            # No WPS: with it Windows asks for an 8-digit router PIN instead of the
            # password. Needs NetworkManager 1.32+ (Bookworm has 1.42).
            "wifi-sec.wps-method", "disabled")
        if ok:
            ok, out = nmcli("con", "up", AP_NAME, timeout=45)
        if ok:
            log.info("Wi-Fi setup network %s is up", AP_SSID)
            self._set("setup", message)
        else:
            log.error("Cannot start the setup network: %s", out)
            self._set("normal", "")

    def _stop_ap(self):
        nmcli("con", "down", AP_NAME, timeout=20)
        nmcli("con", "delete", AP_NAME, timeout=15)

    def _clients(self):
        try:
            p = subprocess.run(["iw", "dev", IFACE, "station", "dump"], capture_output=True, text=True, timeout=5)
            return "Station" in p.stdout
        except (OSError, subprocess.TimeoutExpired):
            return False

    def _wait_online(self, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if online():
                return True
            time.sleep(3)
        return False

    def _retry_known(self):
        log.info("Setup mode: trying saved Wi-Fi networks again")
        self._stop_ap()
        self._set("joining", t("wm_trying_saved"))
        if self._wait_online(RETRY_KNOWN_WAIT_S):
            log.info("Rejoined a saved network; setup ended")
            self._set("normal", "")
        else:
            self._start_ap(t("wm_no_saved"))

    def _join(self, ssid, password, hidden):
        log.info("Joining Wi-Fi %r", ssid)
        time.sleep(3)   # let the setup page's answer reach the phone first
        existed = ssid in connection_names()
        self._stop_ap()
        self._set("joining", t("wm_joining", ssid=ssid[:28]))
        nmcli("dev", "wifi", "rescan", "ifname", IFACE, timeout=20)
        time.sleep(4)
        args = ["--wait", "45", "dev", "wifi", "connect", ssid, "ifname", IFACE]
        if password:
            args += ["password", password]
        if hidden:
            args += ["hidden", "yes"]
        ok, out = nmcli(*args, timeout=60)
        if ok and self._wait_online(20):
            log.info("Joined %r", ssid)
            self._set("normal", "")
            return
        log.warning("Joining %r failed: %s", ssid, out)
        if not existed and ssid in connection_names():
            nmcli("con", "delete", "id", ssid, timeout=15)   # don't keep a profile with a wrong password
        wrong = "secrets" in out.lower() or "password" in out.lower()
        reason = t("wm_wrong_password") if wrong else t("wm_not_found")
        self._start_ap(t("wm_join_failed", ssid=ssid[:20], reason=reason))
