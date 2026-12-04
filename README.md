# Samsung Monitor Control

[![CI](https://github.com/touste/samsung-monitor-control/actions/workflows/ci.yml/badge.svg)](https://github.com/touste/samsung-monitor-control/actions/workflows/ci.yml)
[![Release](https://github.com/touste/samsung-monitor-control/actions/workflows/release.yml/badge.svg)](https://github.com/touste/samsung-monitor-control/actions/workflows/release.yml)

A small PyQt6 GUI for Samsung Odyssey monitors over **DDC/CI**. It talks to the
monitor directly through `/dev/i2c-*` instead of using `ddcutil`, so it also
works when the monitor is behind a DisplayPort MST dock.

![Screenshot](docs/screenshot.png)

Tested on a **Samsung Odyssey OLED G73SH** (4K 165 Hz / FHD 330 Hz) connected to
a Dell **WD19S** dock. `ddcutil` 2.2.x reports "No monitor detected" on this
dock's DPMST bus; this app works because it separates the DDC/CI request, the
monitor's reply delay, and the read.

## Features

- Brightness, contrast, sharpness.
- Picture modes including **Game Standard**, **FPS**, **RTS**, **RPG** and
  **DisplayHDR**.
- Black Equalizer, Adaptive-Sync, Eye Saver, color tone.
- Input source, volume, PC/AV mode.
- White balance R/G/B and a raw VCP get/set panel.
- Saved presets: save, apply, rename, delete; stored in
  `~/.config/samsung-monitor-control/presets.json`.
- No polling: the monitor is read on connect and when you press **Refresh**.

## Install

Download the latest files from the
[releases page](https://github.com/touste/samsung-monitor-control/releases).

| System | File | Install |
|---|---|---|
| Debian / Ubuntu / Mint | `*.deb` | `sudo apt install ./samsung-monitor-control_*.deb` |
| Fedora / RHEL | `*.rpm` | `sudo dnf install ./samsung-monitor-control-*.rpm` |
| openSUSE | `*.rpm` | `sudo zypper install ./samsung-monitor-control-*.rpm` |
| Any modern distribution | `*x86_64.AppImage` | `chmod +x ...AppImage && ./...AppImage` |
| Any modern distribution | `*linux-x86_64.tar.gz` | extract, then `./install.sh --udev` |
| Python 3.10+ | `*.whl` | `pipx install ./samsung_monitor_control-*.whl` |

The binary packages install the app under `/opt/samsung-monitor-control`, add a
launcher to the application menu, and install the udev rule that grants the
active desktop user access to the monitor's I²C bus.

For the AppImage and the Python wheel, install the udev rule once:

```sh
sudo groupadd -f i2c
sudo tee /etc/udev/rules.d/99-samsung-monitor-i2c.rules >/dev/null <<'EOF'
SUBSYSTEM=="i2c-dev", TAG+="uaccess", GROUP="i2c", MODE="0660"
EOF
sudo udevadm control --reload-rules
sudo udevadm trigger --subsystem-match=i2c-dev
```

Then log out and back in if the app still reports that it cannot open
`/dev/i2c-*`.

### From source

```sh
git clone https://github.com/touste/samsung-monitor-control.git
cd samsung-monitor-control
./install.sh --udev
```

`install.sh` creates a virtual environment in `~/.local/share/samsung-monitor-control`,
installs PyQt6 if needed, and adds a desktop entry. It installs into
`~/.local` by default; set `PREFIX=/usr/local` for a system-wide user install.

For a quick run without installing:

```sh
./run.sh
```

### Compatibility

The `.deb`, `.rpm` and AppImage bundles are built on Ubuntu 22.04 and include
Python and PyQt6, so they need **glibc 2.35 or newer** (Ubuntu 22.04+, Debian 12+,
Fedora 36+, Arch, current openSUSE). The wheel is pure Python and pulls PyQt6
from PyPI, so it works wherever a suitable Python and Qt wheel are available.

The binaries are x86_64. The source install works on any distribution with
Python 3.10+ and a working Qt/Wayland or X11 session.

## What it controls

| Area | Control | VCP |
|---|---|---|
| Picture | Brightness | `0x10` |
| Picture | Contrast | `0x12` |
| Picture | Sharpness | `0x87` |
| Picture | Picture mode (PC: Entertain, Graphic, Eco, Game Standard, RPG, RTS, FPS, Sports, Original, Custom; AV: Dynamic, Standard, Eco, Movie, Game Standard, RPG, RTS, FPS, Sports, Original, Custom; DisplayHDR) | `0x2D` |
| Picture | Color tone (Cool / Standard / Warm 1 / Warm 2 / Natural) | `0x14` |
| Picture | Eye Saver | `0x0A` |
| HDR | **DisplayHDR** picture mode | `0x2D = 0x0103` (259) |
| Game | Black Equalizer | `0x2F` |
| Game | Adaptive-Sync / FreeSync | `0xF2` |
| Game | Quick modes: Game Standard, FPS, RTS, RPG | `0x2D` |
| Input | Input source (DisplayPort / HDMI) | `0x60` |
| Input | Volume | `0x62` |
| Input | PC / AV mode | `0xE4` |
| Advanced | White balance R/G/B | `0x16` / `0x18` / `0x1A` |
| Advanced | Raw VCP get/set | any |

### Presets

Open the **Presets** tab to:

* **Save current as…** — reads the monitor's current settings and stores them
  under a name.
* **Apply** — writes the stored settings back. Double-clicking a preset also
  applies it.
* **Rename… / Delete** — manage saved presets.

Presets include brightness, contrast, sharpness, picture mode, color tone,
Eye Saver, Black Equalizer, Adaptive-Sync, volume and white balance. Input
source and PC/AV mode are deliberately excluded, because applying them can
re-negotiate the video link. A preset saved while Eye Saver is on skips the
settings the monitor has disabled (the status bar reports how many).

### HDR / game mode notes

* **HDR**: OLED models such as the G73SH expose a **DisplayHDR** picture mode
  as `0x2D = 0x0103` (259). The
  HDR button selects it. `HDR Tone Mapping`, `Peak Brightness`, and `Dynamic
  Brightness` are OSD-only on this model and are not exposed over DDC/CI.
* **Game mode**: there is no single "Game Mode" VCP. The equivalent is the
  **Game Standard** picture mode, optionally with Adaptive-Sync on and Black
  Equalizer adjusted. The *Apply game setup* button does all three.
* **Response Time**, **Dual Mode**, and **Virtual Aim Point** are not exposed by
  this monitor over DDC/CI (or use complex stateful payloads); use the OSD for
  those.

## Troubleshooting

### "No permission to open /dev/i2c-*"

Install the udev rule (see the install section), then press **Refresh**. If it
still fails, log out and back in so the udev `uaccess` ACL is applied to the new
session.

### "No monitor answered DDC/CI"

* Check that the monitor is on and the video cable is connected.
* In the monitor OSD, make sure **DDC/CI** is enabled (under *System* or
  *General* on most Samsung models).
* Try another I²C bus explicitly:

  ```sh
  samsung-monitor-control --bus 16
  ```

  The app normally finds the right bus automatically. `--diagnose` prints the
  bus and current VCP values:

  ```sh
  samsung-monitor-control --diagnose
  ```

### Preview without the monitor

```sh
samsung-monitor-control --demo
# or, from a checkout:
./run.sh --demo
```

### Why not ddcutil?

`ddcutil` uses a combined I²C transaction for the DDC/CI request and reply. The
WD19S/DPMST path here returns zeros for that, while a write → 50 ms pause →
read sequence works. This app implements that sequence directly and scans
`/dev/i2c-*` for the bus that actually answers.

### Desktop entry does not appear

The source and tarball installers write to `~/.local/share/applications`. Log
out and back in, or run:

```sh
update-desktop-database ~/.local/share/applications
```

## Development

```sh
python3 -m venv --system-site-packages .venv
. .venv/bin/activate
pip install "PyQt6>=6.5" pyinstaller build
python -m unittest discover -s tests -v
QT_QPA_PLATFORM=offscreen ./run.sh --demo
```

Build the release artifacts locally:

```sh
pyinstaller --noconfirm --clean samsung-monitor-control.spec
python -m build
```

### Release CI

Pushing a tag starts `.github/workflows/release.yml`:

```sh
git tag v1.1.0
git push origin v1.1.0
```

The workflow builds and attaches:

* `samsung-monitor-control-<version>-linux-x86_64.tar.gz`
* `samsung-monitor-control-<version>-x86_64.AppImage`
* `.deb` and `.rpm` packages
* Python wheel and sdist

The `.deb`/`.rpm` packages install the udev rule and desktop entry. The CI also
runs on every push and pull request via `.github/workflows/ci.yml`.

## Files

| File | Purpose |
|---|---|
| `samsung_monitor.py` | GUI + direct DDC/CI backend |
| `install.sh` | Source/venv installer |
| `packaging/install-binary.sh` | Installer used inside the release tarball |
| `packaging/install-udev.sh` | Installs the udev rule (needs sudo) |
| `samsung-monitor-control.spec` | PyInstaller specification |
| `packaging/nfpm.yaml.in` | deb/rpm package definition |
| `~/.config/samsung-monitor-control/presets.json` | Saved presets (created on first save) |

## Safety

The app writes VCP values directly to the monitor. Sliders are debounced, but
each change is a real hardware write. There is no undo history; the monitor's
own OSD and factory reset remain available. Use the raw VCP panel at your own
risk for undocumented codes.

## License

MIT. Not affiliated with or endorsed by Samsung. Samsung and Odyssey are
trademarks of Samsung Electronics.
