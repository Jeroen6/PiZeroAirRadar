# PiZeroAirRadar

A small air-traffic radar: a Raspberry Pi Zero W behind a Pimoroni HyperPixel 2.1 Round (480x480) showing aircraft around a home location, using an online ADS-B API (adsb.fi, with adsb.lol as fallback). Inspired by [ESP32 Plane Radar](https://github.com/MatixYo/ESp32-Plane-Radar).

Status: **milestone 2, radar app.** Display and touch (milestone 1) work. The web settings page comes later; for now settings live in a JSON file.

## 1. Prepare the SD card

Use [Raspberry Pi Imager](https://www.raspberrypi.com/software/):

- Device: Raspberry Pi Zero
- OS: Raspberry Pi OS Lite **(32-bit)**, Bookworm (listed as Legacy under "Raspberry Pi OS (other)" if a newer release is the default)
- Customisation: hostname `airradar`, username and password, Wi-Fi (country NL), enable SSH

Boot the Pi with the HyperPixel attached. The screen stays black until step 2.

## 2. Install the display, touch and radar app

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
- installs `python3-pygame`, the radar app in `/opt/pizeroairradar/app`, the `airradar` command and `airradar.service` (starts at boot, restarts on failure), and turns off the console login on the round screen (`getty@tty1`; SSH is unaffected)
- creates `/etc/pizeroairradar/config.json` from `config.example.json` if it does not exist yet

Set your home location, then **power-cycle** the Pi (unplug for 10 s; a warm reboot can leave the panel black):

```bash
sudo nano /etc/pizeroairradar/config.json     # latitude, longitude
```

### Updating the app later

After changing code on the PC, copy the repo again and reinstall only the app (no config.txt changes, no reboot):

```powershell
scp -r F:\PiRadar <user>@airradar.local:PiRadar
ssh <user>@airradar.local "cd PiRadar && sudo bash install.sh --app-only"
```

## 3. Using the radar

- **Tap an aircraft** (or its label) for details: registration, type, altitude, climb rate, speed, track, distance, bearing, squawk. Tap the panel or wait 10 s to close it.
- **Tap anywhere else** to cycle the range: 5, 10, 25, 50 km. The choice survives a reboot (`/var/lib/pizeroairradar/state.json`).
- Red triangles point along the track; the magenta line shows where the aircraft will be in 30 s. Orange dots on the outer ring are aircraft just outside the range.
- Positions refresh every 5 s and move smoothly in between (dead reckoning, 10 fps).
- No network or no data: the screen says so and keeps retrying. If adsb.fi fails the app switches to adsb.lol and retries adsb.fi every 2 minutes; the source in use is shown at the bottom.

Settings in `/etc/pizeroairradar/config.json` (restart with `sudo systemctl restart airradar` after editing):

| Key | Default | Meaning |
| --- | --- | --- |
| `latitude`, `longitude` | Amsterdam | Home location, centre of the radar |
| `range_km`, `range_presets_km` | 10, [5, 10, 25, 50] | Start range and the ranges a tap cycles through |
| `source`, `fallback_source` | `adsbfi`, `adsblol` | `adsbfi`, `adsblol` or `airplaneslive` (airplanes.live now asks for a paid plan) |
| `poll_seconds` | 5 | How often to fetch (both APIs allow 1 request/s) |
| `show_ground` | false | Show taxiing aircraft and ground vehicles |
| `vector_seconds` | 30 | Length of the speed line |
| `fps` | 10 | Frame rate target |
| `details_seconds` | 10 | How long the details panel stays |
| `touch_swap_xy`, `touch_invert_x`, `touch_invert_y` | false | Only if taps land in the wrong place |

Useful commands on the Pi:

```bash
journalctl -u airradar -f                    # log; every minute: fps, frame time, aircraft, source
sudo systemctl stop airradar                 # free the screen for the commands below
sudo airradar --demo 30 --benchmark 30       # 30 synthetic aircraft, draw flat out, print frame times
sudo airradar --demo 30 --show-fps           # same at the normal 10 fps, frame rate on screen
sudo airradar --replay /opt/pizeroairradar/samples/adsbfi-schiphol.json --lat 52.31 --lon 4.76
sudo systemctl start airradar
```

Display trouble? Stop the radar and use the milestone 1 tools: `airradar-check`, `sudo airradar-testpattern`, `sudo airradar-touchtest`.

## 4. Run it on the PC

The same app runs in a 480x480 window on Windows; the mouse acts as the touchscreen. Needs Python 3 and pygame:

```powershell
py -m pip install pygame
cd F:\PiRadar
py -m airradar                       # live data around the config's home
py -m airradar --demo 30             # synthetic traffic
py -m airradar --lat 52.31 --lon 4.76 --range 25
```

Click = tap, `R` = next range, `F` = frame rate on/off, `Esc` = quit. It reads `config.json` in the folder you start it from if there is one (copy `config.example.json`; it is git-ignored), and remembers the range in `%USERPROFILE%\.pizeroairradar-state.json`.

`--record traffic.jsonl` saves every live response; `--replay traffic.jsonl` plays it back, which is handy for testing without network.

## Layout

```
airradar/          the app (python -m airradar)
  __main__.py      main loop, command line
  feeds.py         adsb.fi / adsb.lol / airplanes.live client with fallback, replay, demo traffic
  traffic.py       parsing, km grid around home, dead reckoning
  render.py        pygame drawing: cached background, dirty rectangles, tags, details panel
  display.py       output: /dev/fb0, desktop window, headless
  touch.py         taps from the ft5x06 touch controller (evdev)
system/            systemd units
tools/             milestone 1 display and touch checks
samples/           a saved adsb.fi response around Schiphol for --replay
```

## Undo

```bash
sudo bash uninstall.sh
```

Restores the lines `install.sh` disabled, removes the display block, service, overlay and tools.

## Why the legacy display path

Pimoroni's kernel (KMS) driver for the Round has no touch support. With the legacy firmware DPI setup, touch appears as a normal input device (`generic ft5x06`) through the overlay's i2c-gpio bus. Method from [this write-up](https://hallard.me/?p=4514), tested on a Pi Zero W.

## Credits

- Pimoroni hyperpixel2r: overlay and panel init (fetched at install time, not included here)
- adsb.fi open data API (credit required by its terms; shown on screen)
- adsb.lol API (fallback; data under ODbL)
