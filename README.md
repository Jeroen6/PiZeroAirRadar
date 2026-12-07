# PiZeroAirRadar

A small air-traffic radar: a Raspberry Pi Zero W behind a Pimoroni HyperPixel 2.1 Round (480x480) showing aircraft around a home location, using an online ADS-B API (adsb.fi, airplanes.live as fallback). Inspired by [ESP32 Plane Radar](https://github.com/MatixYo/ESp32-Plane-Radar).

Status: **milestone 1, display and touch bring-up.** The radar app itself comes in milestones 2 to 4.

## 1. Prepare the SD card

Use [Raspberry Pi Imager](https://www.raspberrypi.com/software/):

- Device: Raspberry Pi Zero
- OS: Raspberry Pi OS Lite **(32-bit)**, Bookworm (listed as Legacy under "Raspberry Pi OS (other)" if a newer release is the default)
- Customisation: hostname `airradar`, username and password, Wi-Fi (country NL), enable SSH

Boot the Pi with the HyperPixel attached. The screen stays black until step 2.

## 2. Install the display and touch setup

The repository lives on your PC in `F:\PiRadar` (local git only, no GitHub). Copy it to the Pi from PowerShell with the built-in OpenSSH `scp`, then run the installer over SSH:

```powershell
scp -r F:\PiRadar <user>@airradar.local:PiRadar
ssh <user>@airradar.local
```

```bash
cd PiRadar
sudo bash install.sh
```

Use `sudo bash install.sh` rather than `./install.sh`: `scp` from Windows does not keep the executable bit. Line endings are kept as LF by `.gitattributes`, even with `core.autocrlf=true`.

What it does:

- installs `git`, `device-tree-compiler`, `python3-rpi.gpio`, `evtest` and removes `python3-rpi-lgpio` (conflicts with RPi.GPIO)
- fetches Pimoroni's [hyperpixel2r](https://github.com/pimoroni/hyperpixel2r) files at a pinned commit, builds the overlay into `/boot/firmware/overlays/`
- installs the panel init script and `hyperpixel2r-init.service` (runs at boot)
- backs up `config.txt`, disables vc4 KMS, SPI, I2C and audio (they clash with the display pins), and adds a marked display block

Then **power-cycle** the Pi (unplug for 10 s; a warm reboot can leave the panel black).

## 3. Check it works

```bash
airradar-check              # framebuffer 480x480, init service, touch device
sudo airradar-testpattern   # rings, N marker at top, red/green/blue/white squares
sudo airradar-touchtest     # prints x,y and draws dots where you touch
```

Milestone 1 is done when all three pass after a cold boot.

## Undo

```bash
sudo bash uninstall.sh
```

Restores the lines `install.sh` disabled, removes the display block, service, overlay and tools.

## Why the legacy display path

Pimoroni's kernel (KMS) driver for the Round has no touch support. With the legacy firmware DPI setup, touch appears as a normal input device (`generic ft5x06`) through the overlay's i2c-gpio bus. Method from [this write-up](https://hallard.me/?p=4514), tested on a Pi Zero W.

## Credits

- Pimoroni hyperpixel2r: overlay and panel init (fetched at install time, not included here)
- adsb.fi open data API (credit required by its terms)
