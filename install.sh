#!/usr/bin/env bash
# PiZeroAirRadar installer.
#
# 1. Brings up the Pimoroni HyperPixel 2.1 Round (display + touch) on a
#    Raspberry Pi Zero W running Raspberry Pi OS Lite 32-bit (Bookworm).
# 2. Installs the radar app (airradar.service) and its config file.
#
# The display runs on the legacy firmware DPI path (no vc4 KMS), because the
# kernel KMS driver for the Round has no touch support. Touch then shows up as
# a normal evdev device ("generic ft5x06") through the i2c-gpio bus in the
# Pimoroni overlay.
#
# Usage:  sudo bash install.sh [--yes] [--reboot] [--force] [--app-only] [--keep-hostname]
#   --yes       do not ask before changing config.txt
#   --reboot    reboot when done
#   --force     continue even if pre-flight checks fail
#   --app-only  only (re)install the radar app; leave the display setup alone
#               (and the hostname: this is what airradar-update runs)
#   --keep-hostname  do not rename a Pi called airradar or raspberrypi to
#               airradar-XXXX (last 4 characters of the Wi-Fi MAC address)
#
# Safe to run more than once. Undo with: sudo bash uninstall.sh

set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PREFIX="/opt/pizeroairradar"
VENDOR_DIR="$PREFIX/vendor/hyperpixel2r"
PIMORONI_REPO="https://github.com/pimoroni/hyperpixel2r"
# Pinned so a change upstream cannot silently break the install.
PIMORONI_COMMIT="2af6cafbdaf4a8e44509ae45517a373f488adc02"
APP_DIR="$PREFIX/app"
SRC_DIR="$PREFIX/src"   # git checkout that airradar-update keeps up to date
DEFAULT_REMOTE="https://github.com/Jeroen6/PiZeroAirRadar.git"
ETC_DIR="/etc/pizeroairradar"

MARK_BEGIN="# >>> PiZeroAirRadar display (managed by install.sh, do not edit) >>>"
MARK_END="# <<< PiZeroAirRadar display <<<"
DISABLED_TAG="#airradar-disabled# "

ASSUME_YES=0
DO_REBOOT=0
FORCE=0
APP_ONLY=0
KEEP_HOSTNAME=0
for arg in "$@"; do
    case "$arg" in
        --yes|-y) ASSUME_YES=1 ;;
        --reboot) DO_REBOOT=1 ;;
        --force) FORCE=1 ;;
        --app-only) APP_ONLY=1 ;;
        --keep-hostname) KEEP_HOSTNAME=1 ;;
        -h|--help) sed -n '2,23p' "$0"; exit 0 ;;
        *) echo "Unknown option: $arg" >&2; exit 2 ;;
    esac
done

info()  { printf '\033[36m==>\033[0m %s\n' "$*"; }
ok()    { printf '\033[32m ok\033[0m %s\n' "$*"; }
warn()  { printf '\033[33m !!\033[0m %s\n' "$*" >&2; }
die()   { printf '\033[31mERR\033[0m %s\n' "$*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || die "Run as root: sudo bash install.sh"

install_display() {
# --- Locate boot partition -------------------------------------------------
if [ -f /boot/firmware/config.txt ]; then
    BOOT_DIR=/boot/firmware
elif [ -f /boot/config.txt ]; then
    BOOT_DIR=/boot
else
    die "Cannot find config.txt in /boot/firmware or /boot"
fi
CONFIG="$BOOT_DIR/config.txt"
OVERLAY_DIR="$BOOT_DIR/overlays"

# --- Pre-flight checks -----------------------------------------------------
info "Pre-flight checks"
preflight_fail=0

arch="$(dpkg --print-architecture 2>/dev/null || echo unknown)"
if [ "$arch" != "armhf" ]; then
    warn "Architecture is '$arch'; this setup is tested on 32-bit (armhf) Raspberry Pi OS."
    preflight_fail=1
else
    ok "32-bit Raspberry Pi OS (armhf)"
fi

model="$(tr -d '\0' < /proc/device-tree/model 2>/dev/null || echo unknown)"
case "$model" in
    *"Zero W"*|*"Zero 2 W"*) ok "Board: $model" ;;
    *) warn "Board is '$model'; expected a Raspberry Pi Zero W."; preflight_fail=1 ;;
esac

if [ -d /sys/bus/platform/drivers/bcm2708_fb ]; then
    ok "Legacy framebuffer driver (bcm2708_fb) present"
else
    warn "Legacy framebuffer driver bcm2708_fb not found in this kernel; the display will likely stay black."
    preflight_fail=1
fi

if [ "$preflight_fail" -eq 1 ] && [ "$FORCE" -eq 0 ]; then
    die "Pre-flight checks failed. Re-run with --force to continue anyway."
fi

if [ "$ASSUME_YES" -eq 0 ] && [ -t 0 ]; then
    echo
    echo "This will:"
    echo "  - install packages (git, device-tree-compiler, python3-rpi.gpio, evtest, python3-pygame)"
    echo "  - remove python3-rpi-lgpio if present (it conflicts with RPi.GPIO)"
    echo "  - build and install the HyperPixel 2.1 Round overlay"
    echo "  - disable vc4 KMS, SPI and I2C in $CONFIG (a backup is made)"
    echo "  - install the radar app as airradar.service (and turn off the console login on tty1)"
    echo "  - rename a Pi called airradar or raspberrypi to airradar-XXXX (unique .local name;"
    echo "    skip with --keep-hostname)"
    echo
    read -r -p "Continue? [y/N] " answer
    case "$answer" in y|Y|yes|YES) ;; *) die "Aborted." ;; esac
fi

# --- Packages ----------------------------------------------------------------
info "Installing packages"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
if dpkg -s python3-rpi-lgpio >/dev/null 2>&1; then
    # rpi-lgpio replaces RPi.GPIO with a shim that cannot drive the bit-banged
    # SPI the panel init needs on the Zero W.
    apt-get remove -y -qq python3-rpi-lgpio
fi
apt-get install -y -qq git device-tree-compiler python3 python3-rpi.gpio evtest
ok "Packages installed"

# --- Pimoroni HyperPixel 2.1 Round files -------------------------------------
info "Fetching Pimoroni hyperpixel2r at ${PIMORONI_COMMIT:0:7}"
mkdir -p "$PREFIX/vendor"
if [ ! -d "$VENDOR_DIR/.git" ]; then
    rm -rf "$VENDOR_DIR"
    git clone -q "$PIMORONI_REPO" "$VENDOR_DIR"
fi
git -C "$VENDOR_DIR" fetch -q origin
git -C "$VENDOR_DIR" -c advice.detachedHead=false checkout -q "$PIMORONI_COMMIT"
ok "Pimoroni files in $VENDOR_DIR"

info "Building device tree overlay"
dtc -q -@ -I dts -O dtb -o "$OVERLAY_DIR/hyperpixel2r.dtbo" "$VENDOR_DIR/src/hyperpixel2r-overlay.dts"
ok "Installed $OVERLAY_DIR/hyperpixel2r.dtbo"

info "Installing panel init script and service"
# A copy left by Pimoroni's own installer would run a second init; ours replaces it.
if [ -f /usr/bin/hyperpixel2r-init ]; then
    rm -f /usr/bin/hyperpixel2r-init
    warn "Removed /usr/bin/hyperpixel2r-init from Pimoroni's installer; ours is in /usr/local/bin."
fi
# Upstream script starts with '#!/usr/bin/env python'; Bookworm has no 'python'.
sed '1s|^#!.*python.*$|#!/usr/bin/python3|' "$VENDOR_DIR/dist/hyperpixel2r-init" > /usr/local/bin/hyperpixel2r-init
chmod 755 /usr/local/bin/hyperpixel2r-init
install -m 644 "$REPO_DIR/system/hyperpixel2r-init.service" /etc/systemd/system/hyperpixel2r-init.service
systemctl daemon-reload
systemctl enable -q hyperpixel2r-init.service
ok "hyperpixel2r-init.service enabled"

# --- config.txt ----------------------------------------------------------------
info "Updating $CONFIG"
backup="$CONFIG.airradar-backup-$(date +%Y%m%d-%H%M%S)"
cp "$CONFIG" "$backup"
ok "Backup: $backup"

# Comment out lines that conflict with the DPI display (tagged so uninstall can restore them).
disable_line() {
    local pattern="$1"
    if grep -Eq "^${pattern}" "$CONFIG"; then
        sed -i -E "s|^(${pattern}.*)$|${DISABLED_TAG}\\1|" "$CONFIG"
        ok "Disabled: $(grep -E "^${DISABLED_TAG}${pattern}" "$CONFIG" | head -1 | sed "s|^${DISABLED_TAG}||")"
    fi
}
disable_line 'dtoverlay=vc4-kms-v3d'
disable_line 'dtoverlay=vc4-fkms-v3d'
disable_line 'dtparam=spi=on'
disable_line 'dtparam=i2c_arm=on'
disable_line 'dtparam=audio=on'
# Pimoroni's installer appends these loose lines; drop them, the block below owns them.
sed -i -E '/^(dtoverlay=hyperpixel2r|enable_dpi_lcd=1|dpi_group=2|dpi_mode=87|dpi_output_format=0x7f216|dpi_timings=480 0 10 16 55)/d' "$CONFIG"

# Replace our managed block.
sed -i "/^${MARK_BEGIN//\//\\/}\$/,/^${MARK_END//\//\\/}\$/d" "$CONFIG"
cat >> "$CONFIG" <<EOF
$MARK_BEGIN
[all]
dtoverlay=hyperpixel2r
enable_dpi_lcd=1
display_default_lcd=1
dpi_group=2
dpi_mode=87
dpi_output_format=0x7f216
dpi_timings=480 0 10 16 55 480 0 15 60 15 0 0 0 60 0 19200000 6
$MARK_END
EOF
ok "Display block written"

# --- Tools ---------------------------------------------------------------------
info "Installing test tools"
install -m 755 "$REPO_DIR/tools/airradar-check" /usr/local/bin/airradar-check
install -m 755 "$REPO_DIR/tools/airradar-testpattern.py" /usr/local/bin/airradar-testpattern
install -m 755 "$REPO_DIR/tools/airradar-touchtest.py" /usr/local/bin/airradar-touchtest
ok "airradar-check, airradar-testpattern, airradar-touchtest"
}

# --- Git checkout for airradar-update --------------------------------------------
setup_checkout() {
    command -v git >/dev/null 2>&1 || apt-get install -y -qq git
    rgit() { git -c safe.directory="$REPO_DIR" -C "$REPO_DIR" "$@"; }
    if rgit rev-parse --git-dir >/dev/null 2>&1; then
        rgit describe --tags --always --dirty > "$APP_DIR/airradar/VERSION" 2>/dev/null || true
    fi
    if [ "$REPO_DIR" = "$SRC_DIR" ] || [ -d "$SRC_DIR/.git" ]; then
        ok "Updates: sudo airradar-update (checkout in $SRC_DIR)"
        return
    fi
    if ! rgit rev-parse --git-dir >/dev/null 2>&1; then
        warn "$REPO_DIR is not a git clone (no .git folder): airradar-update is not available."
        return
    fi
    url="$(rgit remote get-url origin 2>/dev/null || echo "$DEFAULT_REMOTE")"
    case "$url" in http*|git@*|ssh:*|file:*|/*) ;; *) url="$DEFAULT_REMOTE" ;; esac
    # Cloned from the local copy: works offline and for a private repository.
    git -c safe.directory='*' clone -q --no-hardlinks "$REPO_DIR" "$SRC_DIR"
    git -C "$SRC_DIR" checkout -q --detach "$(rgit rev-parse HEAD)"
    git -C "$SRC_DIR" remote set-url origin "$url"
    ok "Updates: sudo airradar-update (from $url)"
}

# --- Radar app -------------------------------------------------------------------
install_app() {
    info "Installing the radar app"
    if ! dpkg -s python3-pygame >/dev/null 2>&1; then
        export DEBIAN_FRONTEND=noninteractive
        [ "$APP_ONLY" -eq 1 ] && apt-get update -qq
        apt-get install -y -qq python3-pygame
    fi
    ok "python3-pygame $(dpkg-query -W -f='${Version}' python3-pygame)"

    mkdir -p "$APP_DIR"
    rm -rf "$APP_DIR/airradar"
    cp -r "$REPO_DIR/airradar" "$APP_DIR/airradar"
    find "$APP_DIR" -name __pycache__ -type d -prune -exec rm -rf {} +
    mkdir -p "$PREFIX/samples"
    cp "$REPO_DIR"/samples/*.json "$PREFIX/samples/" 2>/dev/null || true
    cat > /usr/local/bin/airradar <<'EOF2'
#!/bin/sh
# Run the radar app by hand. Stop the service first: sudo systemctl stop airradar
PYTHONPATH=/opt/pizeroairradar/app PYTHONDONTWRITEBYTECODE=1 exec /usr/bin/python3 -m airradar "$@"
EOF2
    chmod 755 /usr/local/bin/airradar
    install -m 755 "$REPO_DIR/tools/airradar-update.py" /usr/local/bin/airradar-update
    install -m 644 "$REPO_DIR/system/airradar-update.service" /etc/systemd/system/airradar-update.service
    ok "App in $APP_DIR, command: airradar"
    setup_checkout

    mkdir -p "$ETC_DIR"
    if [ ! -f "$ETC_DIR/config.json" ]; then
        install -m 644 "$REPO_DIR/config.example.json" "$ETC_DIR/config.json"
        warn "New config $ETC_DIR/config.json: set your latitude/longitude there (default is Amsterdam)."
    else
        ok "Kept existing $ETC_DIR/config.json"
    fi

    # Wi-Fi setup network: NetworkManager's hotspot answers every DNS name with
    # the Pi's own address, so phones open the setup page by themselves.
    if command -v nmcli >/dev/null 2>&1; then
        for pkg in dnsmasq-base iw python3-qrcode; do
            dpkg -s "$pkg" >/dev/null 2>&1 || apt-get install -y -qq "$pkg"
        done
        mkdir -p /etc/NetworkManager/dnsmasq-shared.d
        echo "address=/#/10.42.0.1" > /etc/NetworkManager/dnsmasq-shared.d/airradar-captive.conf
        ok "Wi-Fi setup network ready (starts when there is no Wi-Fi, or from the quick menu)"
    else
        warn "NetworkManager (nmcli) not found: the Wi-Fi setup network is not available."
    fi

    install -m 644 "$REPO_DIR/system/airradar.service" /etc/systemd/system/airradar.service
    systemctl daemon-reload
    systemctl enable -q airradar.service
    # The login prompt on the round screen is not needed (SSH still works) and
    # would fight the radar for the framebuffer.
    systemctl disable -q --now getty@tty1.service 2>/dev/null || true
    if [ -e /dev/fb0 ] && grep -qx '480,480' /sys/class/graphics/fb0/virtual_size 2>/dev/null; then
        systemctl restart airradar.service
        ok "airradar.service enabled and (re)started"
    else
        ok "airradar.service enabled; it starts after the power cycle"
    fi
}

if [ "$APP_ONLY" -eq 1 ]; then
    install_app
    echo
    info "Done. Logs: journalctl -u airradar -f"
    exit 0
fi

# --- Unique network name -----------------------------------------------------------
# Two radars both called "airradar" fight over airradar.local: Avahi renames
# the second one to airradar-2.local. airradar-89ab matches the Wi-Fi setup
# network AirRadar-setup-89AB. Only the default names are changed, so a
# hostname you picked yourself stays.
set_unique_hostname() {
    local current new mac
    current="$(hostname)"
    if [ "$KEEP_HOSTNAME" -eq 1 ]; then
        ok "Hostname $current kept (--keep-hostname)"
        return
    fi
    case "$current" in
        airradar|raspberrypi) ;;
        *) ok "Hostname $current kept"; return ;;
    esac
    mac="$(tr -d ':\n' < /sys/class/net/wlan0/address 2>/dev/null || true)"
    if [ "${#mac}" -ne 12 ]; then
        warn "No Wi-Fi MAC address found: hostname $current kept"
        return
    fi
    new="airradar-${mac: -4}"
    new="${new,,}"
    info "Renaming this Pi from $current to $new"
    hostnamectl set-hostname "$new"
    if grep -Eq '^127\.0\.1\.1[[:space:]]' /etc/hosts; then
        sed -i -E "s/^(127\.0\.1\.1[[:space:]]+).*/\1$new/" /etc/hosts
    else
        printf '127.0.1.1\t%s\n' "$new" >> /etc/hosts
    fi
    systemctl try-restart avahi-daemon.service 2>/dev/null || true
    ok "Hostname $new: settings page http://$new.local/, ssh <user>@$new.local"
    RENAMED="$new"
    OLD_NAME="$current"
}

RENAMED=""
install_display
set_unique_hostname
install_app

echo
info "Done. Next steps:"
if [ -n "$RENAMED" ]; then
    echo "  0. This Pi is now $RENAMED.local (was $OLD_NAME.local): use that for ssh and the settings page."
fi
echo "  1. Set your home location:  sudo nano $ETC_DIR/config.json"
echo "  2. Power-cycle the Pi (unplug for 10 s). A warm reboot can leave the panel black."
echo "     The radar starts by itself. Logs: journalctl -u airradar -f"
echo "  3. Display trouble? Stop the radar (sudo systemctl stop airradar) and run airradar-check,"
echo "     sudo airradar-testpattern and sudo airradar-touchtest."

if [ "$DO_REBOOT" -eq 1 ]; then
    info "Rebooting"
    systemctl reboot
fi
