#!/usr/bin/env bash
# PiZeroAirRadar installer.
#
# Milestone 1: bring up the Pimoroni HyperPixel 2.1 Round (display + touch)
# on a Raspberry Pi Zero W running Raspberry Pi OS Lite 32-bit (Bookworm).
#
# The display runs on the legacy firmware DPI path (no vc4 KMS), because the
# kernel KMS driver for the Round has no touch support. Touch then shows up as
# a normal evdev device ("generic ft5x06") through the i2c-gpio bus in the
# Pimoroni overlay.
#
# Usage:  sudo bash install.sh [--yes] [--reboot] [--force]
#   --yes     do not ask before changing config.txt
#   --reboot  reboot when done
#   --force   continue even if pre-flight checks fail
#
# Safe to run more than once. Undo with: sudo bash uninstall.sh

set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PREFIX="/opt/pizeroairradar"
VENDOR_DIR="$PREFIX/vendor/hyperpixel2r"
PIMORONI_REPO="https://github.com/pimoroni/hyperpixel2r"
# Pinned so a change upstream cannot silently break the install.
PIMORONI_COMMIT="2af6cafbdaf4a8e44509ae45517a373f488adc02"

MARK_BEGIN="# >>> PiZeroAirRadar display (managed by install.sh, do not edit) >>>"
MARK_END="# <<< PiZeroAirRadar display <<<"
DISABLED_TAG="#airradar-disabled# "

ASSUME_YES=0
DO_REBOOT=0
FORCE=0
for arg in "$@"; do
    case "$arg" in
        --yes|-y) ASSUME_YES=1 ;;
        --reboot) DO_REBOOT=1 ;;
        --force) FORCE=1 ;;
        -h|--help) sed -n '2,18p' "$0"; exit 0 ;;
        *) echo "Unknown option: $arg" >&2; exit 2 ;;
    esac
done

info()  { printf '\033[36m==>\033[0m %s\n' "$*"; }
ok()    { printf '\033[32m ok\033[0m %s\n' "$*"; }
warn()  { printf '\033[33m !!\033[0m %s\n' "$*" >&2; }
die()   { printf '\033[31mERR\033[0m %s\n' "$*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || die "Run as root: sudo bash install.sh"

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
    echo "  - install packages (git, device-tree-compiler, python3-rpi.gpio, evtest)"
    echo "  - remove python3-rpi-lgpio if present (it conflicts with RPi.GPIO)"
    echo "  - build and install the HyperPixel 2.1 Round overlay"
    echo "  - disable vc4 KMS, SPI and I2C in $CONFIG (a backup is made)"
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

echo
info "Done. Next steps:"
echo "  1. Power-cycle the Pi (unplug for 10 s). A warm reboot can leave the panel black."
echo "  2. Log in again over SSH and run:  airradar-check"
echo "  3. Then:  sudo airradar-testpattern   and   sudo airradar-touchtest"

if [ "$DO_REBOOT" -eq 1 ]; then
    info "Rebooting"
    systemctl reboot
fi
