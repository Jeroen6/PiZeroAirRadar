#!/usr/bin/env bash
# Undo install.sh: remove the display block from config.txt, restore lines it
# disabled, and remove the service, overlay and tools. Packages are left installed.
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo "Run as root: sudo bash uninstall.sh" >&2; exit 1; }

if [ -f /boot/firmware/config.txt ]; then BOOT_DIR=/boot/firmware; else BOOT_DIR=/boot; fi
CONFIG="$BOOT_DIR/config.txt"
MARK_BEGIN="# >>> PiZeroAirRadar display (managed by install.sh, do not edit) >>>"
MARK_END="# <<< PiZeroAirRadar display <<<"

cp "$CONFIG" "$CONFIG.airradar-uninstall-$(date +%Y%m%d-%H%M%S)"
sed -i "/^${MARK_BEGIN//\//\\/}\$/,/^${MARK_END//\//\\/}\$/d" "$CONFIG"
sed -i 's|^#airradar-disabled# ||' "$CONFIG"

systemctl disable -q hyperpixel2r-init.service 2>/dev/null || true
rm -f /etc/systemd/system/hyperpixel2r-init.service /usr/local/bin/hyperpixel2r-init
rm -f "$BOOT_DIR/overlays/hyperpixel2r.dtbo"
rm -f /usr/local/bin/airradar-check /usr/local/bin/airradar-testpattern /usr/local/bin/airradar-touchtest
rm -rf /opt/pizeroairradar/vendor/hyperpixel2r
systemctl daemon-reload
echo "Uninstalled. Reboot to return to the normal HDMI/KMS setup."
