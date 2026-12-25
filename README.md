# PiZeroAirRadar

A small air-traffic radar: a Raspberry Pi Zero W behind a Pimoroni HyperPixel 2.1 Round (480x480) showing aircraft around a home location, using an online ADS-B API (adsb.fi, with adsb.lol as fallback). Inspired by [ESP32 Plane Radar](https://github.com/MatixYo/ESp32-Plane-Radar).

Gliders from the [Open Glider Network](https://www.glidernet.org/) are optional. The parser, ogn-client, is AGPL-3.0, so it is not included in this repository; the radar downloads it when you switch OGN on. Respect the [OGN data usage rules](https://www.glidernet.org/ogn-data-usage).

3D print files are available in the [hardware](hardware/) folder: the console (`PiZeroAirRadarConsole.3mf`), its two side parts (`-L` and `-R`), and a PrusaSlicer project with all three (`-Project`).

<img src="docs/montage.webp" width="900" alt="The 3D-printed radar console, the radar screen, the quick settings menu and the settings page">

## Installation

Follow the instructions below to install the application on a Raspberry Pi Zero W for a HyperPixel 2.1 Round.

### 1. Prepare the SD card

Use [Raspberry Pi Imager](https://www.raspberrypi.com/software/):

- Device: Raspberry Pi Zero
- OS: Raspberry Pi OS Lite **(32-bit)**, Bookworm (listed as Legacy under "Raspberry Pi OS (other)" if a newer release is the default)
- Customisation: hostname `airradar`, username and password, Wi-Fi (country NL), enable SSH

Boot the Pi with the HyperPixel attached. The screen stays black until step 2.

### 2. Install the display, touch and radar app

Log in to the Pi over SSH and paste this one line. It gets the code with git (needed for updates later, see below) and starts the installer:

```bash
sudo apt-get update && sudo apt-get install -y git && git clone https://github.com/Jeroen6/PiZeroAirRadar.git && sudo bash PiZeroAirRadar/install.sh
```

What it does:

- installs `git`, `device-tree-compiler`, `python3-rpi.gpio`, `evtest` and removes `python3-rpi-lgpio` (conflicts with RPi.GPIO)
- fetches Pimoroni's [hyperpixel2r](https://github.com/pimoroni/hyperpixel2r) files at a pinned commit, builds the overlay into `/boot/firmware/overlays/`
- installs the panel init script and `hyperpixel2r-init.service` (runs at boot)
- backs up `config.txt`, disables vc4 KMS, SPI, I2C and audio (they clash with the display pins), and adds a marked display block
- installs `python3-pygame`, the radar app in `/opt/pizeroairradar/app`, the `airradar` command and `airradar.service` (starts at boot, restarts on failure), and turns off the console login on the round screen (`getty@tty1`; SSH is unaffected)
- creates `/etc/pizeroairradar/config.json` from `config.example.json` if it does not exist yet
- renames a Pi called `airradar` or `raspberrypi` to **`airradar-XXXX`**, XXXX being the last four characters of its Wi-Fi MAC address (the same as in the setup network AirRadar-setup-XXXX), so two radars on one network never share a `.local` name. The installer prints the new name; from then on use `<user>@airradar-xxxx.local` for ssh. A hostname you picked yourself is kept, and so is any name with `--keep-hostname`. Updates (`--app-only`, `airradar-update`) never rename, so a radar installed before this keeps `airradar.local`.

Then **power-cycle** the Pi (unplug for 10 s; a warm reboot can leave the panel black) and set your home location on the settings page, **http://airradar-xxxx.local/** (see below). The radar's own name is also under Wi-Fi in the quick settings (as a QR code) and in the Status box of the settings page.

#### Updating

The installer keeps a git checkout in `/opt/pizeroairradar/src`. To update:

```bash
sudo airradar-update             # install the newest release, if there is one
sudo airradar-update --check     # only check
sudo airradar-update --rollback  # back to the version before the last update
sudo airradar-update --alpha     # this once, the newest commit on main instead of a release
```

Or on the settings page, under **Software**: Check for updates, then Install. The same box sets the update channel (**Stable**, the default: released versions; **Alpha**: every commit on main, for a test radar) and an optional **auto update** (off by default) that checks daily, weekly (default) or monthly at 03:00.

A check only asks GitHub for its list of versions (a few kilobytes); nothing is downloaded unless there is a newer one. An update then downloads it, runs the new version for a few seconds without a screen, installs it with `install.sh --app-only` and checks that the radar keeps running for 30 s. If the test or the restart fails, the previous version is put back and the settings page shows why. Your settings in `/etc/pizeroairradar/config.json` are kept.

**Releases** are git tags like `v0.3.0` on the GitHub repository. Deleting or moving a tag on GitHub withdraws that release: a radar running it goes to the newest remaining release at its next update. To publish one from the PC, after committing:

```bash
git tag v0.3.0
git push origin main v0.3.0
```

To try code that is not on GitHub yet, copy your local clone (it includes the `.git` folder) from PowerShell with the built-in OpenSSH `scp`; `<repo folder>` is where you cloned it on the PC:

```powershell
scp -r <repo folder> <user>@airradar-xxxx.local:PiZeroAirRadar-test
ssh -t <user>@airradar-xxxx.local "cd PiZeroAirRadar-test && sudo bash install.sh --app-only"
```

Use `sudo bash install.sh` rather than `./install.sh`: `scp` from Windows does not keep the executable bit. Line endings are kept as LF by `.gitattributes`, even with `core.autocrlf=true`. `airradar-update` keeps its own checkout and only installs again when GitHub has a newer version.

## Using the radar

- **Tap an aircraft** (or its label) for details: registration, type, altitude, climb rate, speed, track, distance, bearing, squawk. Tap the panel or wait 10 s to close it.
- **Tap anywhere else** to cycle the range: 5, 10, 25, 50 km. The choice survives a reboot (`/var/lib/pizeroairradar/state.json`).
- **Bezel text** (lower left): the home airport code when you picked one on the settings page, else the home coordinates. While the quick settings menu is open (hold a finger on the screen), it shows the version and the radar's IP address instead, so you know where to find the settings page. The settings page itself lists the IP and MAC address under Status.
- **Hold a finger on the screen for 1.5 s** to open quick settings: trails on/off, ground traffic on/off, range - and +, Wi-Fi, Close. It closes by itself after 15 s, or tap outside it. Changes are saved, like on the settings page.
- **Wi-Fi** in quick settings opens a page with a QR code of the settings page's address (the `.local` name Avahi publishes, like http://airradar-89ab.local/, written out below it): scan it with a phone on the same network. **Reset Wi-Fi** starts Wi-Fi setup (see below); it asks for a second tap within 5 s, so a stray touch does not drop the network. Saved networks are kept. **Close** closes the menu.
- Red triangles point along the track; the magenta line shows where the aircraft will be in 30 s. Orange dots on the outer ring are aircraft just outside the range.
- Gray trails show the path of the last 2 minutes, fading out toward the older end. They are built from the regular downloads (no extra API requests) and redrawn once per download.
- Positions refresh every 5 s and move smoothly in between (dead reckoning, 10 fps).
- API budget: one request per poll (default every 5 s, so 720 an hour), plus one to the backup when the source fails. Changing the range never adds a request; the next scheduled poll uses the new radius. Saving settings keeps the poll spacing, and any two requests are at least 1.1 s apart (adsb.fi allows 1 per second). The count is on the settings page and in the log every minute.
- adsb.lol daily limit: 500 requests a day per IP without a key, 1,000 with a free key, 7,200 for feeders ([docs](https://www.adsb.lol/docs); over the limit it answers 429). The radar uses at most 90% of it, counted over the last 24 h and kept across restarts: as a backup it runs at full speed for a short outage of adsb.fi (about 5 minutes), then about one request every 3 minutes (1.5 with a key). A 429 pauses it for as long as adsb.lol asks. Put a key in the settings page (sent as `x-api-key`); for a feeder key also set the daily limit.
- No network or no data: the screen says so and keeps retrying. If adsb.fi fails the app switches to adsb.lol and retries adsb.fi every 2 minutes; the source in use and the aircraft count are shown along the lower-right edge.

### Wi-Fi setup

If the radar has no network 90 seconds after it starts (new place, new router, changed password), it opens its own Wi-Fi network, **AirRadar-setup-XXXX** (XXXX: the last four characters of the Pi's Wi-Fi MAC address, so each radar has its own). The round screen shows a QR code, the network name, its password (8 digits, made once per radar and kept) and the steps:

1. Scan the QR code with your phone's camera to join, or join **AirRadar-setup-XXXX** with that password by hand.
2. The setup page opens by itself (or go to http://10.42.0.1). Pick your Wi-Fi, type its password, press **Join**.
3. The radar leaves setup and joins your Wi-Fi. If that fails (wrong password), the setup network comes back within a minute with the reason on screen.

To change networks on purpose, hold a finger on the screen and tap **Wi-Fi**, then **Reset Wi-Fi** twice, in the quick settings, or use **Start Wi-Fi setup** in the Wi-Fi box of the settings page. Tap the screen to cancel and go back to the saved network. While in setup mode with nobody connected, the radar tries the saved networks again every 5 minutes, so a router that was off for a while does not leave it stuck. The Pi Zero W has one Wi-Fi radio, so the list of networks is scanned just before setup starts. Set `wifi_setup` to `false` to turn all of this off.

### Settings page

Open **http://airradar-xxxx.local/** (the radar's name, see install; older installs: http://airradar.local/) on a phone or PC on the same network, or scan the QR code under Wi-Fi in the quick settings (or use the Pi's IP address, which the log shows as `Settings page: http://...`). It shows what the radar is doing now (data source, last update, aircraft in range, frame rate) and lets you change every setting below. It is styled like a cockpit display: white labels, cyan for values you can set, green for on / OK, magenta for the home airport, amber for caution, red only for failures. Saving applies at once, no restart, and is written to `/etc/pizeroairradar/config.json`, so it survives a reboot. For the home location you can:

- paste coordinates copied from a map, like `52.3676, 4.9041`
- search an airport by name, town or code (`EHAM`, `AMS`, `Teuge`) and pick it: about 19,000 airports and airfields from [OurAirports](https://ourairports.com/data/), stored on the Pi
- press **Use my position**. Browsers only share precise location with `https` pages, and this page is plain `http`, so on a phone it asks [get.geojs.io](https://www.geojs.io/) for the approximate location of your internet connection instead (town level, can be several km off; check it with the map link). In desktop mode (`localhost`) the browser's own location is used.

The page has no password: anyone on your home network can change the settings. It refuses form posts made by other web sites. Set `web_port` to `0` to turn it off.

The same settings in `/etc/pizeroairradar/config.json` (after editing by hand: `sudo systemctl restart airradar`):

| Key | Default | Meaning |
| --- | --- | --- |
| `latitude`, `longitude` | Amsterdam | Home location, centre of the radar |
| `home_label` | empty | Name shown with the home position; set when you pick an airport |
| `update_channel` | `stable` | `stable` (newest release tag like `v0.3.0`) or `alpha` (newest commit on main) |
| `auto_update`, `auto_update_every` | `false`, `weekly` | Check and install a newer version by itself at 03:00: `daily`, `weekly` or `monthly` |
| `range_km`, `range_presets_km` | 10, [5, 10, 25, 50] | Start range and the ranges a tap cycles through |
| `source`, `fallback_source` | `adsbfi`, `adsblol` | `adsbfi`, `adsblol` or `airplaneslive` (airplanes.live now asks for a paid plan) |
| `poll_seconds` | 5 | How often to fetch (adsb.fi allows 1 request/s) |
| `adsblol_api_key` | empty | Optional adsb.lol key, raises its limit to 1,000/day |
| `adsblol_daily_limit` | 0 | adsb.lol requests per day; 0 = 500, or 1,000 with a key |
| `show_ground` | false | Show taxiing aircraft and ground vehicles |
| `vector_seconds` | 30 | Length of the speed line |
| `trails`, `trail_seconds` | true, 120 | Show trails, and how far back they go |
| `fps` | 10 | Frame rate target |
| `details_seconds` | 10 | How long the details panel stays |
| `santa` | true | On 24 December, from sunset at the home position until midnight (the Pi's local time), a sleigh called SANTA flies through the radar every 4 to 10 minutes, turned to its track and with a trail like other traffic; tap it. Drawn on the Pi, no extra requests. Test it any day with `--santa` (he then comes back after 20 to 40 s) |
| `touch_swap_xy`, `touch_invert_x`, `touch_invert_y` | false | Only if taps land in the wrong place |
| `rotation` | 0 | Turn the picture clockwise by 0, 90, 180 or 270 degrees for a display mounted rotated in its case; taps turn with it |
| `wifi_setup` | true | Open the AirRadar-setup-XXXX network when offline after boot or on request |
| `web_port` | 80 | Settings page port; 0 turns the page off |
| `language` | en | Language of the settings page and round screen: `en` (English) or `nl` (Nederlands) |

Useful commands on the Pi:

```bash
journalctl -u airradar -f                    # log; every minute: fps, frame time, aircraft, source
sudo systemctl stop airradar                 # free the screen for the commands below
sudo airradar --demo 30 --benchmark 30       # 30 synthetic aircraft, draw flat out, print frame times
sudo airradar --demo 30 --show-fps           # same at the normal 10 fps, frame rate on screen
sudo airradar --replay /opt/pizeroairradar/samples/adsbfi-schiphol.json --lat 52.31 --lon 4.76
sudo systemctl start airradar
```

Display trouble? Stop the radar and use the display test tools: `airradar-check`, `sudo airradar-testpattern`, `sudo airradar-touchtest`.

## Run it on the PC

The same app runs in a 480x480 window on Windows; the mouse acts as the touchscreen. Needs Python 3 and pygame:

```powershell
py -m pip install pygame
cd <repo folder>
py -m airradar                       # live data around the config's home
py -m airradar --demo 30             # synthetic traffic
py -m airradar --lat 52.31 --lon 4.76 --range 25
```

Click = tap, right-click or `M` = hold (quick settings), `R` = next range, `F` = frame rate on/off, `Esc` = quit. The settings page is at http://localhost:8080/ (only reachable from the PC itself). It reads `config.json` in the folder you start it from if there is one (copy `config.example.json`; it is git-ignored), and remembers the range in `%USERPROFILE%\.pizeroairradar-state.json`.

`--record traffic.jsonl` saves every live response; `--replay traffic.jsonl` plays it back, which is handy for testing without network.

## Gliders from OGN (optional)

Most gliders carry FLARM and no ADS-B transponder, so adsb.fi never sees them. With **OGN traffic** switched on (settings page, section *Gliders (OGN)*, off by default) the radar also reads the [Open Glider Network](https://www.glidernet.org/) live stream: one TCP connection to `aprs.glidernet.org:14580` with a range filter around home. OGN aircraft are yellow; gliders get a glider symbol and their climb rate in m/s on the tag. Pick which kinds of aircraft to show (default: gliders and tow planes). An aircraft that also sends ADS-B shows once, from ADS-B.

Privacy, following the [OGN data usage rules](https://www.glidernet.org/ogn-data-usage): beacons with the no-tracking or stealth bit never show, nor do aircraft marked *not tracked* in the [OGN device database](https://ddb.glidernet.org/) (downloaded once a day). Aircraft marked *not identified*, or not in the database, show without a name. Positions are forgotten 60 s after the last beacon. OGN data is ODbL; the bezel credit says `+ OGN`.

**Licence note:** the OGN lines are parsed by [ogn-client](https://github.com/glidernet/python-ogn-client) by Konstantin Gründger and contributors, licensed **AGPL-3.0**. For that reason it is **not included** in this repository or installed by `install.sh`: it is only installed when you switch OGN on. The radar downloads version 1.3.0 from PyPI the first time OGN is on, checks it against a pinned SHA-256, and keeps it in `/var/lib/pizeroairradar/pylib` (PC: `%USERPROFILE%\.pizeroairradar\pylib`). 1.3.0 is the newest pure-Python release; 2.x needs a compiled parser that has no build for the Pi Zero W. Without ogn-client the radar runs as before, only without OGN. By hand: `py -m airradar.ogn --install`.

Testing on the PC (gliders are rare in a Dutch winter):

```powershell
py -m airradar.ogn --install                          # once
py -m airradar --demo 8 --ogn-demo 12                 # synthetic gliders circling in thermals, through the real parser
py -m airradar --ogn --lat -33.4 --lon -70.7 --range 50   # live, somewhere it is soaring season now
py -m airradar --ogn --ogn-record ogn.tsv             # save the live OGN stream ...
py -m airradar --ogn-replay ogn.tsv --lat -33.4 --lon -70.7   # ... and play it back
py -m unittest discover -s tests                      # parser, type filter, privacy rules, ADS-B merge
```

In the OGN demo every fourth glider sets the no-tracking bit; none of those may ever appear.

## Layout

```
airradar/          the app (python -m airradar)
  __main__.py      main loop, command line
  feeds.py         adsb.fi / adsb.lol / airplanes.live client with fallback, replay, demo traffic
  ogn.py           OGN gliders: APRS stream, device database, privacy rules, demo gliders
  traffic.py       parsing, km grid around home, dead reckoning
  render.py        pygame drawing: cached background, dirty rectangles, tags, details panel
  display.py       output: /dev/fb0, desktop window, headless
  touch.py         taps from the ft5x06 touch controller (evdev)
  web/             settings page and Wi-Fi setup page (standard library http.server)
    server.py      request handler: routes only
    pages.py       one render function per page section
    widgets.py     form fields, toggles, button rows
    forms.py       reading and checking posted forms
    templates/     the HTML, style.css and app.js, filled with string.Template
  i18n.py          texts through t("key"); lang/en.py and lang/nl.py, web/templates/nl/
  wifi.py          Wi-Fi setup network through NetworkManager (nmcli)
  config.py        defaults, checks, loading and saving config.json
  airports.py      airport search for the settings page
  data/airports.tsv  airports from OurAirports (rebuild: tools/make-airports.py)
  data/fonts/        B612 fonts (SIL OFL) for the settings page and on-screen menus
system/            systemd units
tests/             unit tests (py -m unittest discover -s tests)
tools/             display and touch checks, airradar-update.py (the updater)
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
- [adsb.fi](https://adsb.fi/) open data API (credit required by its terms; shown on screen). Its data, including the saved response in `samples/`, is for personal, non-commercial use only
- adsb.lol API (fallback; data under ODbL)
- Open Glider Network live data (optional, ODbL; shown on screen as `+ OGN`), parsed with ogn-client (AGPL-3.0, downloaded on demand, not included here)
- OurAirports airport data (public domain)
- B612 fonts by the B612 Project / Airbus (SIL Open Font License, `airradar/data/fonts/OFL.txt`), used by the settings page and the on-screen menus

## License

- Code: [MIT](LICENSE.md)
- Hardware (everything in `hardware/`) and the picture `docs/montage.webp`: [CC BY 4.0](hardware/LICENSE.md)

Third-party parts and data keep their own licenses and terms, see Credits.
