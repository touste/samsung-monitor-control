#!/usr/bin/env python3
"""Small GUI for Samsung Odyssey (DDC/CI) monitors.

Talks DDC/CI directly over /dev/i2c-* so it also works behind DisplayPort MST
docks (which ddcutil 2.2.x cannot detect).  Tested with a Samsung Odyssey OLED
G73SH behind a Dell WD19S dock.
"""

from __future__ import annotations

import argparse
import fcntl
import glob
import json
import os
import re
import sys
import time
from datetime import datetime
from dataclasses import dataclass, field
from typing import Callable, Iterable, Optional

# In a PyInstaller/AppImage bundle, use the Qt plugins that ship with the app
# even if a launcher (for example AppImageLauncher) exports its own
# QT_PLUGIN_PATH.  This must happen before PyQt6 is imported.
if getattr(sys, "frozen", False):
    _plugin_root = os.path.join(getattr(sys, "_MEIPASS", ""), "PyQt6", "Qt6", "plugins")
    if os.path.isdir(_plugin_root):
        os.environ["QT_PLUGIN_PATH"] = _plugin_root
        os.environ["QT_QPA_PLATFORM_PLUGIN_PATH"] = os.path.join(_plugin_root, "platforms")

from PyQt6.QtCore import QObject, QRunnable, QThreadPool, QTimer, Qt, pyqtSignal
from PyQt6.QtGui import QAction, QIcon, QPalette
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

APP_NAME = "Samsung Monitor Control"
APP_VERSION = "1.1.2"
I2C_SLAVE = 0x0703

# ---------------------------------------------------------------------------
# DDC/CI over i2c-dev
# ---------------------------------------------------------------------------


class DdcError(RuntimeError):
    pass


@dataclass
class Vcp:
    code: int
    kind: str
    cur: int
    max: int
    raw: bytes = b""

    @property
    def unavailable(self) -> bool:
        # 0xFD is Samsung's "disabled in the current state" marker.
        return self.kind == "ERR" or self.cur == 0xFD or self.max == 0xFD


@dataclass
class MonitorInfo:
    bus: int
    model: str = "Samsung monitor"
    mfg: str = "SAM"
    serial: str = ""
    edid: bytes = b""


def _xor(data: Iterable[int], start: int = 0) -> int:
    value = start
    for byte in data:
        value ^= byte
    return value


class DdcDevice:
    """A single DDC/CI monitor on /dev/i2c-N, address 0x37."""

    def __init__(self, bus: int, delay: float = 0.055):
        self.bus = bus
        self.delay = delay
        self.fd: Optional[int] = None
        self.info = MonitorInfo(bus=bus)

    # -- low level ---------------------------------------------------------
    def open(self) -> None:
        self.fd = os.open(f"/dev/i2c-{self.bus}", os.O_RDWR)
        fcntl.ioctl(self.fd, I2C_SLAVE, 0x37)

    def close(self) -> None:
        if self.fd is not None:
            try:
                os.close(self.fd)
            finally:
                self.fd = None

    def __enter__(self) -> "DdcDevice":
        self.open()
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def _read(self, size: int) -> bytes:
        assert self.fd is not None
        return os.read(self.fd, size)

    def _write(self, data: bytes) -> None:
        assert self.fd is not None
        os.write(self.fd, data)

    # -- DDC/CI ------------------------------------------------------------
    def get_vcp(self, code: int, tries: int = 3) -> Vcp:
        if self.fd is None:
            self.open()
        last_error = "no reply"
        for _ in range(tries):
            request = bytes([0x51, 0x82, 0x01, code, _xor([0x6E, 0x51, 0x82, 0x01, code])])
            try:
                self._write(request)
                time.sleep(self.delay)
                reply = self._read(11)
            except OSError as exc:
                last_error = str(exc)
                time.sleep(0.12)
                continue

            if len(reply) != 11 or reply[0] != 0x6E or reply[1] != 0x88 or reply[2] != 0x02:
                # 0x6e 0x80 0xbe = "null message", monitor is busy.
                last_error = f"bad reply {reply.hex()}"
                time.sleep(0.12)
                continue
            if _xor(reply, 0x50) != 0:
                last_error = f"bad checksum {reply.hex()}"
                time.sleep(0.08)
                continue

            result = reply[3]
            if result != 0:
                return Vcp(code, "ERR", 0, 0, reply)
            maximum = (reply[6] << 8) | reply[7]
            current = (reply[8] << 8) | reply[9]
            return Vcp(code, "C", current, maximum, reply)

        raise DdcError(f"VCP 0x{code:02X} failed: {last_error}")

    def set_vcp(self, code: int, value: int, tries: int = 2) -> None:
        if self.fd is None:
            self.open()
        value = int(value)
        hi, lo = (value >> 8) & 0xFF, value & 0xFF
        packet = bytes(
            [
                0x51,
                0x84,
                0x03,
                code,
                hi,
                lo,
                _xor([0x6E, 0x51, 0x84, 0x03, code, hi, lo]),
            ]
        )
        last_error = "no reply"
        for _ in range(tries):
            try:
                self._write(packet)
                time.sleep(0.12)
                return
            except OSError as exc:
                last_error = str(exc)
                time.sleep(0.3)
        raise DdcError(f"set VCP 0x{code:02X}={value} failed: {last_error}")

    def read_many(self, codes: Iterable[int]) -> dict[int, Vcp]:
        values: dict[int, Vcp] = {}
        for code in codes:
            try:
                values[code] = self.get_vcp(code)
            except DdcError:
                values[code] = Vcp(code, "ERR", 0, 0)
        return values


# ---------------------------------------------------------------------------
# EDID / monitor discovery
# ---------------------------------------------------------------------------


def _decode_mfg(raw: bytes) -> str:
    if len(raw) < 2:
        return ""
    word = (raw[0] << 8) | raw[1]
    letters = []
    for shift in (10, 5, 0):
        letters.append(chr(((word >> shift) & 0x1F) + ord("A") - 1))
    return "".join(letters)


def _edid_string(block: bytes, offset: int) -> str:
    if offset + 18 > len(block):
        return ""
    if block[offset : offset + 4] not in (b"\x00\x00\x00\xfc", b"\x00\x00\x00\xff"):
        return ""
    text = block[offset + 5 : offset + 18].split(b"\x0a")[0]
    return text.decode("ascii", "ignore").strip()


def read_edid(bus: int) -> Optional[bytes]:
    """Read 128 bytes of EDID from address 0x50, with a stop between write/read."""
    try:
        fd = os.open(f"/dev/i2c-{bus}", os.O_RDWR)
    except OSError:
        return None
    data = b""
    try:
        fcntl.ioctl(fd, I2C_SLAVE, 0x50)
        for _ in range(2):
            try:
                os.write(fd, b"\x00")
                time.sleep(0.05)
                data = os.read(fd, 128)
            except OSError:
                data = b""
                time.sleep(0.1)
                continue
            if len(data) >= 128:
                break
    finally:
        os.close(fd)
    if len(data) < 128 or data[:8] != b"\x00\xff\xff\xff\xff\xff\xff\x00":
        return None
    return data


def edid_info(bus: int, edid: bytes) -> MonitorInfo:
    mfg = _decode_mfg(edid[8:10])
    model = ""
    serial = ""
    # The four 18-byte monitor descriptors start at 0x36, 0x48, 0x5A, 0x6C.
    for off in (0x36, 0x48, 0x5A, 0x6C):
        if off + 18 > len(edid):
            continue
        tag = edid[off : off + 4]
        if tag == b"\x00\x00\x00\xfc" and not model:
            model = _edid_string(edid, off)
        elif tag == b"\x00\x00\x00\xff" and not serial:
            serial = _edid_string(edid, off)
    return MonitorInfo(bus=bus, model=model or "Samsung monitor", mfg=mfg or "SAM", serial=serial, edid=edid)


def i2c_bus_numbers() -> list[int]:
    buses = []
    for path in glob.glob("/dev/i2c-*"):
        match = re.search(r"i2c-(\d+)$", path)
        if match:
            buses.append(int(match.group(1)))
    return sorted(buses)


def _bus_name(bus: int) -> str:
    try:
        with open(f"/sys/class/i2c-dev/i2c-{bus}/name", "r", encoding="utf-8") as handle:
            return handle.read().strip()
    except OSError:
        return ""


def drm_samsung_candidates() -> list[tuple[int, MonitorInfo]]:
    """Map Samsung DRM connectors to their I2C buses using sysfs.

    This is instant, has no permission requirement, and handles both a direct
    cable (connector/ddc -> i2c-N) and an MST dock (no ddc link; use DPMST).
    """
    dpmst = [bus for bus in i2c_bus_numbers() if "DPMST" in _bus_name(bus)]
    found: dict[int, MonitorInfo] = {}
    for path in sorted(glob.glob("/sys/class/drm/card*-*/edid")):
        try:
            with open(path, "rb") as handle:
                edid = handle.read(128)
        except OSError:
            continue
        if len(edid) < 128 or edid[:8] != b"\x00\xff\xff\xff\xff\xff\xff\x00":
            continue
        info = edid_info(0, edid)
        if info.mfg.upper() != "SAM" and "odyssey" not in info.model.lower():
            continue
        connector = os.path.dirname(path)
        buses: set[int] = set()
        ddc = os.path.join(connector, "ddc")
        if os.path.exists(ddc):
            match = re.search(r"i2c-(\d+)$", os.path.realpath(ddc))
            if match:
                buses.add(int(match.group(1)))
        for sub in glob.glob(os.path.join(connector, "i2c-*")):
            match = re.search(r"i2c-(\d+)$", os.path.basename(sub))
            if match:
                buses.add(int(match.group(1)))
        if not buses:
            # Behind an MST hub there is no per-connector I2C link; the DPMST
            # adapter is the bus that actually carries DDC/CI.
            buses.update(dpmst)
        for bus in buses:
            found.setdefault(
                bus,
                MonitorInfo(
                    bus=bus,
                    model=info.model,
                    mfg=info.mfg,
                    serial=info.serial,
                    edid=edid,
                ),
            )
    return sorted(found.items())


def find_monitor(preferred_bus: Optional[int] = None) -> tuple[DdcDevice, MonitorInfo]:
    """Find the Samsung monitor, preferring its DRM connector's I2C bus."""
    if preferred_bus is not None:
        device = DdcDevice(preferred_bus)
        edid = read_edid(preferred_bus)
        device.info = edid_info(preferred_bus, edid) if edid else MonitorInfo(bus=preferred_bus)
        device.open()
        return device, device.info

    buses = i2c_bus_numbers()
    if not buses:
        raise DdcError("No /dev/i2c-* devices found. Is the i2c-dev module loaded?")
    accessible = [bus for bus in buses if os.access(f"/dev/i2c-{bus}", os.R_OK | os.W_OK)]
    if not accessible:
        raise DdcError(
            "No permission to open /dev/i2c-*.  Run the included setup.sh once "
            "(it needs sudo), then log out and back in or press Refresh."
        )

    candidates = drm_samsung_candidates()
    best = candidates[0][1] if candidates else None
    ordered: list[tuple[int, MonitorInfo]] = list(candidates)

    # Prefer DPMST buses (the real path behind the dock), then the connector
    # buses, then a slow scan of everything as a last resort.
    for bus in accessible:
        if "DPMST" in _bus_name(bus) and all(bus != b for b, _ in ordered):
            ordered.append((bus, best or MonitorInfo(bus=bus)))
    if not candidates:
        for bus in accessible:
            edid = read_edid(bus)
            if edid is None:
                continue
            info = edid_info(bus, edid)
            if info.mfg.upper() == "SAM" or "odyssey" in info.model.lower():
                ordered.append((bus, info))
                if best is None:
                    best = info
    for bus in accessible:
        if all(bus != b for b, _ in ordered):
            ordered.append((bus, MonitorInfo(bus=bus)))

    errors: list[str] = []
    for bus, info in ordered:
        device = DdcDevice(bus)
        try:
            device.open()
            device.get_vcp(0x10, tries=2)
            if info.model == "Samsung monitor" and best is not None:
                info = MonitorInfo(
                    bus=bus,
                    model=best.model,
                    mfg=best.mfg,
                    serial=best.serial,
                    edid=best.edid,
                )
            device.info = info
            return device, info
        except (DdcError, OSError) as exc:
            errors.append(f"i2c-{bus}: {exc}")
            device.close()

    detail = "; ".join(errors[:4])
    raise DdcError(
        "Found I2C buses but no monitor answered DDC/CI.  Make sure the monitor "
        "is on and DDC/CI is enabled in its OSD.  " + (f"Details: {detail}" if detail else "")
    )


# ---------------------------------------------------------------------------
# Demo backend
# ---------------------------------------------------------------------------


class DemoDevice:
    def __init__(self) -> None:
        self.bus = 0
        self.info = MonitorInfo(bus=0, model="Odyssey G73SH (demo)", serial="DEMO123")
        self.values = {
            0x10: Vcp(0x10, "C", 35, 50),
            0x12: Vcp(0x12, "C", 45, 50),
            0x87: Vcp(0x87, "C", 10, 20),
            0x2D: Vcp(0x2D, "C", 2, 11),
            0x14: Vcp(0x14, "C", 2, 4),
            0x0A: Vcp(0x0A, "C", 0, 2),
            0x2F: Vcp(0x2F, "C", 5, 10),
            0xF2: Vcp(0xF2, "C", 1, 1),
            0x60: Vcp(0x60, "C", 0x0F, 0x11),
            0x62: Vcp(0x62, "C", 50, 100),
            0xE4: Vcp(0xE4, "C", 0, 1),
            0x16: Vcp(0x16, "C", 50, 100),
            0x18: Vcp(0x18, "C", 50, 100),
            0x1A: Vcp(0x1A, "C", 50, 100),
        }

    def open(self) -> None:
        pass

    def close(self) -> None:
        pass

    def __enter__(self) -> "DemoDevice":
        return self

    def __exit__(self, *exc) -> None:
        pass

    def get_vcp(self, code: int, tries: int = 3) -> Vcp:
        if code not in self.values:
            return Vcp(code, "ERR", 0, 0)
        return self.values[code]

    def set_vcp(self, code: int, value: int, tries: int = 2) -> None:
        old = self.values.get(code, Vcp(code, "C", 0, 100))
        self.values[code] = Vcp(code, "C", int(value), old.max)

    def read_many(self, codes: Iterable[int]) -> dict[int, Vcp]:
        return {code: self.get_vcp(code) for code in codes}


# ---------------------------------------------------------------------------
# Preset storage
# ---------------------------------------------------------------------------


@dataclass
class Preset:
    name: str
    values: dict[int, int]
    saved_at: str = ""
    pc_av: int = 0


class PresetStore:
    """Presets in ~/.config/samsung-monitor-control/presets.json."""

    def __init__(self, path: Optional[str] = None):
        if path is None:
            base = os.environ.get("XDG_CONFIG_HOME", os.path.expanduser("~/.config"))
            path = os.path.join(base, "samsung-monitor-control", "presets.json")
        self.path = path
        self.presets: dict[str, Preset] = {}
        self.load_error = ""
        self.load()

    def load(self) -> None:
        try:
            with open(self.path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except FileNotFoundError:
            return
        except (OSError, ValueError) as exc:
            self.load_error = str(exc)
            return
        if not isinstance(data, dict):
            self.load_error = "presets.json is not a JSON object"
            return
        entries = data.get("presets", data)
        if not isinstance(entries, dict):
            self.load_error = "presets.json has no usable 'presets' object"
            return
        for name, entry in entries.items():
            if not isinstance(name, str):
                continue
            if isinstance(entry, dict) and "values" in entry:
                raw_values = entry.get("values", {})
                saved_at = str(entry.get("saved_at", ""))
                pc_av = int(entry.get("pc_av", 0)) if isinstance(entry.get("pc_av", 0), int) else 0
            else:
                # Accept the old/simple form: {"Name": {"0x10": 50}}
                raw_values = entry
                saved_at = ""
                pc_av = 0
            if not isinstance(raw_values, dict):
                continue
            values: dict[int, int] = {}
            for key, value in raw_values.items():
                try:
                    code = int(key, 0) if isinstance(key, str) else int(key)
                except (TypeError, ValueError):
                    continue
                if 0 <= code <= 0xFF and isinstance(value, int):
                    values[code] = value
            if values:
                self.presets[name] = Preset(name, values, saved_at, pc_av)

    def save(self) -> None:
        directory = os.path.dirname(self.path)
        if directory:
            os.makedirs(directory, mode=0o700, exist_ok=True)
        payload = {
            "version": 1,
            "presets": {
                preset.name: {
                    "saved_at": preset.saved_at,
                    "pc_av": preset.pc_av,
                    "values": {f"0x{code:02X}": value for code, value in sorted(preset.values.items())},
                }
                for preset in sorted(self.presets.values(), key=lambda item: item.name.lower())
            },
        }
        temporary = self.path + ".tmp"
        with open(temporary, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2)
            handle.write("\n")
        os.replace(temporary, self.path)
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass

    def put(self, preset: Preset) -> None:
        self.presets[preset.name] = preset

    def delete(self, name: str) -> bool:
        return self.presets.pop(name, None) is not None

    def rename(self, old: str, new: str) -> bool:
        preset = self.presets.pop(old, None)
        if preset is None:
            return False
        preset.name = new
        self.presets[new] = preset
        return True


# ---------------------------------------------------------------------------
# Feature tables
# ---------------------------------------------------------------------------

# Samsung uses the PC/AV picture-mode table from the monitor's protocol for
# values 0-9/10, but the OLED models (for example the Odyssey G73SH) report
# DisplayHDR with the 16-bit value 0x0103 instead of the old pseudo-index 11.
DISPLAYHDR_MODE = 0x0103

PICTURE_MODES_PC = {
    0: "Entertain",
    1: "Graphic",
    2: "Eco",
    3: "Game Standard",
    4: "RPG",
    5: "RTS",
    6: "FPS",
    7: "Sports",
    8: "Original",
    9: "Custom",
    DISPLAYHDR_MODE: "DisplayHDR",
}
PICTURE_MODES_AV = {
    0: "Dynamic",
    1: "Standard",
    2: "Eco",
    3: "Movie",
    4: "Game Standard",
    5: "RPG",
    6: "RTS",
    7: "FPS",
    8: "Sports",
    9: "Original",
    10: "Custom",
    DISPLAYHDR_MODE: "DisplayHDR",
}
COLOR_TONES = {0: "Cool", 1: "Standard", 2: "Warm 1", 3: "Warm 2", 4: "Natural"}
EYE_SAVER = {0: "Off", 1: "Low", 2: "High"}
INPUTS = {0x0F: "DisplayPort", 0x11: "HDMI", 0x12: "HDMI 2"}
PC_AV = {0: "PC", 1: "AV"}

READ_CODES = [
    0x10,
    0x12,
    0x87,
    0x2D,
    0x14,
    0x0A,
    0x2F,
    0xF2,
    0x60,
    0x62,
    0xE4,
    0x16,
    0x18,
    0x1A,
]

# Settings stored in presets.  Input source and PC/AV mode are deliberately
# excluded: applying them can re-negotiate the video link.
PRESET_CODES = [0x10, 0x12, 0x87, 0x2D, 0x14, 0x0A, 0x2F, 0xF2, 0x62, 0x16, 0x18, 0x1A]
PRESET_LABELS = {
    0x10: "Brightness",
    0x12: "Contrast",
    0x87: "Sharpness",
    0x2D: "Picture mode",
    0x14: "Color tone",
    0x0A: "Eye Saver",
    0x2F: "Black Equalizer",
    0xF2: "Adaptive-Sync",
    0x62: "Volume",
    0x16: "White balance R",
    0x18: "White balance G",
    0x1A: "White balance B",
}


# ---------------------------------------------------------------------------
# Qt workers
# ---------------------------------------------------------------------------


class _Signals(QObject):
    done = pyqtSignal(object)
    failed = pyqtSignal(str)


class _Task(QRunnable):
    def __init__(self, fn: Callable[[], object]):
        super().__init__()
        self.setAutoDelete(False)
        self.fn = fn
        self.signals = _Signals()

    def run(self) -> None:
        try:
            result = self.fn()
        except Exception as exc:  # noqa: BLE001 - surfaced in the UI
            self.signals.failed.emit(str(exc))
        else:
            self.signals.done.emit(result)


# ---------------------------------------------------------------------------
# Widgets
# ---------------------------------------------------------------------------


class SliderRow(QWidget):
    changed = pyqtSignal(int)

    def __init__(self, label: str, maximum: int = 100, parent: Optional[QWidget] = None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.name = QLabel(label)
        self.name.setMinimumWidth(110)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(0, maximum)
        self.slider.setSingleStep(1)
        self.value = QLabel("—")
        self.value.setMinimumWidth(72)
        self.value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(self.name)
        layout.addWidget(self.slider, 1)
        layout.addWidget(self.value)
        self.slider.valueChanged.connect(self._on_change)

    def _on_change(self, value: int) -> None:
        self.value.setText(f"{value} / {self.slider.maximum()}")
        self.changed.emit(value)

    def set_range(self, minimum: int, maximum: int) -> None:
        self.slider.setRange(minimum, maximum)

    def set_value(self, value: int, maximum: Optional[int] = None) -> None:
        if maximum is not None:
            self.slider.setRange(0, maximum)
        self.slider.setValue(max(0, min(value, self.slider.maximum())))
        self.value.setText(f"{self.slider.value()} / {self.slider.maximum()}")

    def disable(self, text: str = "n/a") -> None:
        self.slider.setEnabled(False)
        self.name.setEnabled(False)
        self.value.setText(text)


class ComboRow(QWidget):
    changed = pyqtSignal(int)

    def __init__(self, label: str, choices: dict[int, str], parent: Optional[QWidget] = None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.name = QLabel(label)
        self.name.setMinimumWidth(110)
        self.combo = QComboBox()
        self._choices = choices
        for value, text in choices.items():
            self.combo.addItem(text, value)
        layout.addWidget(self.name)
        layout.addWidget(self.combo, 1)
        self.combo.currentIndexChanged.connect(self._on_change)

    def _on_change(self, _index: int) -> None:
        data = self.combo.currentData()
        if data is not None:
            self.changed.emit(int(data))

    def set_value(self, value: int) -> None:
        index = self.combo.findData(value)
        if index < 0:
            self.combo.addItem(f"Unknown ({value})", value)
            index = self.combo.count() - 1
        self.combo.setCurrentIndex(index)

    def disable(self, text: str = "Disabled") -> None:
        self.combo.setEnabled(False)
        self.name.setEnabled(False)
        self.combo.setCurrentIndex(-1)
        self.combo.setPlaceholderText(text)


class ToggleRow(QWidget):
    changed = pyqtSignal(bool)

    def __init__(self, label: str, parent: Optional[QWidget] = None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.name = QLabel(label)
        self.name.setMinimumWidth(110)
        self.check = QCheckBox()
        layout.addWidget(self.name)
        layout.addStretch(1)
        layout.addWidget(self.check)
        self.check.toggled.connect(self.changed)

    def set_value(self, value: bool) -> None:
        self.check.setChecked(value)

    def disable(self) -> None:
        self.check.setEnabled(False)
        self.name.setEnabled(False)


# ---------------------------------------------------------------------------
# Main window
# ---------------------------------------------------------------------------


class MainWindow(QMainWindow):
    def __init__(self, args: argparse.Namespace):
        super().__init__()
        self.args = args
        self.device: Optional[object] = None
        self.values: dict[int, Vcp] = {}
        self.tasks: set[_Task] = set()
        self.debounce: dict[int, QTimer] = {}
        self.pending: dict[int, tuple[int, bool]] = {}
        self.loading = False
        self.picture_modes = PICTURE_MODES_PC
        self.preset_store = PresetStore()
        self.presets_busy = False

        self.setWindowTitle(APP_NAME)
        self.resize(620, 760)
        self.setMinimumSize(560, 620)

        QThreadPool.globalInstance().setMaxThreadCount(1)
        self._build_ui()
        self._start()

    def _muted(self) -> str:
        text = self.palette().color(QPalette.ColorRole.WindowText)
        muted = text.lighter(150) if text.lightness() < 128 else text.darker(150)
        return f"color: {muted.name()};"

    # -- UI ----------------------------------------------------------------
    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        outer = QVBoxLayout(central)
        outer.setContentsMargins(16, 14, 16, 10)
        outer.setSpacing(10)

        header = QHBoxLayout()
        self.status_dot = QLabel("●")
        self.status_dot.setStyleSheet("color: #e0a800; font-size: 16px;")
        title = QLabel("<b>Samsung Monitor Control</b>")
        self.model_label = QLabel("Connecting…")
        self.model_label.setStyleSheet(self._muted())
        self.refresh_button = QPushButton("Refresh")
        self.refresh_button.clicked.connect(self._refresh)
        self.diag_button = QPushButton("Diagnostics")
        self.diag_button.clicked.connect(self._show_diagnostics)
        header.addWidget(self.status_dot)
        header.addWidget(title)
        header.addWidget(self.model_label, 1)
        header.addWidget(self.refresh_button)
        header.addWidget(self.diag_button)
        outer.addLayout(header)

        self.banner = QLabel()
        self.banner.setWordWrap(True)
        self.banner.setStyleSheet(
            "QLabel { background: #5c1f1f; color: #ffd9d9; border-radius: 6px; padding: 10px; }"
        )
        self.banner.hide()
        outer.addWidget(self.banner)

        self.tabs = QTabWidget()
        self.tabs.setEnabled(False)
        self.tabs.addTab(self._build_picture_tab(), "Picture")
        self.tabs.addTab(self._build_game_tab(), "Game")
        self.tabs.addTab(self._build_presets_tab(), "Presets")
        self.tabs.addTab(self._build_input_tab(), "Input")
        self.tabs.addTab(self._build_advanced_tab(), "Advanced")
        outer.addWidget(self.tabs, 1)

        self.status = QLabel("Looking for the monitor…")
        self.status.setStyleSheet(self._muted())
        outer.addWidget(self.status)

        self._apply_styles()

    def _apply_styles(self) -> None:
        self.setStyleSheet(
            """
            QGroupBox {
                border: 1px solid palette(mid);
                border-radius: 8px;
                margin-top: 14px;
                padding-top: 10px;
                font-weight: 600;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                left: 10px;
                padding: 0 4px;
            }
            QSlider::groove:horizontal {
                height: 6px;
                border-radius: 3px;
                background: palette(midlight);
            }
            QSlider::handle:horizontal {
                width: 16px;
                margin: -5px 0;
                border-radius: 8px;
                background: palette(highlight);
            }
            QPushButton {
                padding: 6px 14px;
                border: 1px solid rgba(128, 128, 128, 0.5);
                border-radius: 6px;
                background: palette(button);
            }
            QPushButton:hover {
                background: palette(midlight);
            }
            QPushButton:pressed {
                background: palette(mid);
            }
            QPushButton:disabled {
                color: palette(mid);
            }
            """
        )

    def _build_picture_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)

        basics = QGroupBox("Basic picture")
        basics_layout = QVBoxLayout(basics)
        self.brightness = SliderRow("Brightness", 50)
        self.contrast = SliderRow("Contrast", 50)
        self.sharpness = SliderRow("Sharpness", 20)
        for row in (self.brightness, self.contrast, self.sharpness):
            basics_layout.addWidget(row)
        layout.addWidget(basics)

        mode = QGroupBox("Picture mode")
        mode_layout = QVBoxLayout(mode)
        self.picture_mode = ComboRow("Mode", self.picture_modes)
        self.color_tone = ComboRow("Color tone", COLOR_TONES)
        self.eye_saver = ComboRow("Eye Saver", EYE_SAVER)
        for row in (self.picture_mode, self.color_tone, self.eye_saver):
            mode_layout.addWidget(row)
        layout.addWidget(mode)

        self.eye_saver_note = QLabel(
            "Eye Saver is on. Brightness, picture mode, color tone and "
            "Black Equalizer are disabled by the monitor until it is turned off."
        )
        self.eye_saver_note.setWordWrap(True)
        self.eye_saver_note.setStyleSheet(self._muted())
        self.eye_saver_note.hide()
        layout.addWidget(self.eye_saver_note)

        hdr = QGroupBox("HDR")
        hdr_layout = QVBoxLayout(hdr)
        hdr_note = QLabel(
            "The monitor exposes a <b>DisplayHDR</b> picture mode "
            "(VCP 0x2D = 0x0103 on OLED models such as the G73SH). "
            "Use it when you want the monitor's HDR preset. HDR Tone Mapping and "
            "Peak Brightness are OSD-only; they are not exposed over DDC/CI."
        )
        hdr_note.setWordWrap(True)
        hdr_note.setStyleSheet(self._muted())
        hdr_buttons = QHBoxLayout()
        self.hdr_button = QPushButton("Enable DisplayHDR")
        self.hdr_button.clicked.connect(lambda: self._set_picture_mode(DISPLAYHDR_MODE))
        self.sdr_button = QPushButton("Back to Custom")
        self.sdr_button.clicked.connect(
            lambda: self._set_picture_mode_label("Custom")
        )
        hdr_buttons.addWidget(self.hdr_button)
        hdr_buttons.addWidget(self.sdr_button)
        hdr_buttons.addStretch(1)
        hdr_layout.addWidget(hdr_note)
        hdr_layout.addLayout(hdr_buttons)
        layout.addWidget(hdr)
        layout.addStretch(1)

        self.brightness.changed.connect(lambda v: self._write(0x10, v))
        self.contrast.changed.connect(lambda v: self._write(0x12, v))
        self.sharpness.changed.connect(lambda v: self._write(0x87, v))
        self.picture_mode.changed.connect(lambda v: self._write(0x2D, v))
        self.color_tone.changed.connect(lambda v: self._write(0x14, v))
        self.eye_saver.changed.connect(lambda v: self._write(0x0A, v))
        return page

    def _build_game_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)

        quick = QGroupBox("Quick picture modes")
        quick_layout = QGridLayout(quick)
        for index, label in enumerate(
            ["Game Standard", "FPS", "RTS", "RPG", "DisplayHDR"]
        ):
            button = QPushButton(label)
            button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            button.setMinimumHeight(32)
            button.clicked.connect(
                lambda _=False, name=label: self._set_picture_mode_label(name)
            )
            quick_layout.addWidget(button, index // 3, index % 3)
        layout.addWidget(quick)

        game = QGroupBox("Game")
        game_layout = QVBoxLayout(game)
        self.black_equalizer = SliderRow("Black Equalizer", 10)
        self.adaptive_sync = ToggleRow("Adaptive-Sync")
        game_layout.addWidget(self.black_equalizer)
        game_layout.addWidget(self.adaptive_sync)
        apply_button = QPushButton("Apply game setup")
        apply_button.setToolTip("Game Standard + Adaptive-Sync on + Black Equalizer 5")
        apply_button.clicked.connect(self._apply_game_setup)
        game_layout.addWidget(apply_button)
        layout.addWidget(game)

        note = QLabel(
            "Adaptive-Sync can make the monitor leave the I²C bus for about a second; "
            "that is normal. Response Time, Dual Mode and Virtual Aim Point are "
            "OSD-only on this model."
        )
        note.setWordWrap(True)
        note.setStyleSheet(self._muted())
        layout.addWidget(note)
        layout.addStretch(1)

        self.black_equalizer.changed.connect(lambda v: self._write(0x2F, v))
        self.adaptive_sync.changed.connect(lambda v: self._write(0xF2, 1 if v else 0))
        return page

    def _build_presets_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)

        group = QGroupBox("Saved presets")
        row = QHBoxLayout(group)
        self.preset_list = QListWidget()
        self.preset_list.setAlternatingRowColors(True)
        self.preset_list.setMinimumWidth(250)
        self.preset_list.currentItemChanged.connect(self._preset_selection_changed)
        self.preset_list.itemDoubleClicked.connect(lambda _item: self._apply_selected_preset())
        row.addWidget(self.preset_list, 1)

        buttons = QVBoxLayout()
        self.preset_apply_button = QPushButton("Apply")
        self.preset_apply_button.clicked.connect(self._apply_selected_preset)
        self.preset_save_button = QPushButton("Save current as…")
        self.preset_save_button.clicked.connect(self._save_current_preset)
        self.preset_rename_button = QPushButton("Rename…")
        self.preset_rename_button.clicked.connect(self._rename_preset)
        self.preset_delete_button = QPushButton("Delete")
        self.preset_delete_button.clicked.connect(self._delete_preset)
        for button in (
            self.preset_apply_button,
            self.preset_save_button,
            self.preset_rename_button,
            self.preset_delete_button,
        ):
            button.setMinimumWidth(170)
            buttons.addWidget(button)
        buttons.addStretch(1)
        row.addLayout(buttons)
        layout.addWidget(group, 1)

        self.preset_details = QLabel("No preset selected.")
        self.preset_details.setWordWrap(True)
        self.preset_details.setStyleSheet(self._muted())
        self.preset_details.setMinimumHeight(90)
        layout.addWidget(self.preset_details)

        note = QLabel(
            "Presets store picture, game, color and audio settings. Input source and "
            "PC/AV mode are not changed. Double-click a preset to apply it."
        )
        note.setWordWrap(True)
        note.setStyleSheet(self._muted())
        layout.addWidget(note)
        layout.addStretch(1)

        self._refresh_preset_list()
        if self.preset_store.load_error:
            self.preset_details.setText(f"Could not load presets: {self.preset_store.load_error}")
        return page

    def _build_input_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)

        inputs = QGroupBox("Input / audio")
        inputs_layout = QVBoxLayout(inputs)
        self.input_source = ComboRow("Input", INPUTS)
        self.volume = SliderRow("Volume", 100)
        self.pc_av = ComboRow("PC / AV mode", PC_AV)
        inputs_layout.addWidget(self.input_source)
        inputs_layout.addWidget(self.volume)
        inputs_layout.addWidget(self.pc_av)
        layout.addWidget(inputs)

        note = QLabel(
            "Switching input or PC/AV mode can re-negotiate the video link. "
            "Give the monitor a moment after changing it."
        )
        note.setWordWrap(True)
        note.setStyleSheet(self._muted())
        layout.addWidget(note)
        layout.addStretch(1)

        self.input_source.changed.connect(lambda v: self._write(0x60, v, slow=True))
        self.volume.changed.connect(lambda v: self._write(0x62, v))
        self.pc_av.changed.connect(lambda v: self._write(0xE4, v, slow=True))
        return page

    def _build_advanced_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)

        wb = QGroupBox("White balance")
        wb_layout = QVBoxLayout(wb)
        self.wb_r = SliderRow("Red", 100)
        self.wb_g = SliderRow("Green", 100)
        self.wb_b = SliderRow("Blue", 100)
        for row in (self.wb_r, self.wb_g, self.wb_b):
            wb_layout.addWidget(row)
        layout.addWidget(wb)

        raw = QGroupBox("Raw VCP")
        raw_layout = QVBoxLayout(raw)
        raw_row = QHBoxLayout()
        raw_row.addWidget(QLabel("Code (hex)"))
        self.raw_code = QLineEdit("E6")
        self.raw_code.setMaximumWidth(64)
        raw_row.addWidget(self.raw_code)
        raw_row.addSpacing(8)
        raw_row.addWidget(QLabel("Value"))
        self.raw_value = QLineEdit("0")
        self.raw_value.setMaximumWidth(64)
        raw_row.addWidget(self.raw_value)
        get_button = QPushButton("Get")
        get_button.clicked.connect(self._raw_get)
        set_button = QPushButton("Set")
        set_button.clicked.connect(self._raw_set)
        raw_row.addWidget(get_button)
        raw_row.addWidget(set_button)
        raw_row.addStretch(1)
        raw_layout.addLayout(raw_row)
        self.raw_result = QLabel("Read or write any VCP code; useful for undocumented settings.")
        self.raw_result.setWordWrap(True)
        self.raw_result.setStyleSheet(self._muted())
        raw_layout.addWidget(self.raw_result)
        layout.addWidget(raw)

        info = QGroupBox("About")
        info_layout = QVBoxLayout(info)
        about = QLabel(
            "Direct DDC/CI over /dev/i2c. Works behind DisplayPort MST docks where "
            "ddcutil 2.2.x fails. No polling: the monitor is read on connect and "
            "when you press Refresh."
        )
        about.setWordWrap(True)
        about.setStyleSheet(self._muted())
        info_layout.addWidget(about)
        layout.addWidget(info)
        layout.addStretch(1)

        self.wb_r.changed.connect(lambda v: self._write(0x16, v))
        self.wb_g.changed.connect(lambda v: self._write(0x18, v))
        self.wb_b.changed.connect(lambda v: self._write(0x1A, v))
        return page

    # -- async plumbing ----------------------------------------------------
    def _run_async(
        self,
        fn: Callable[[], object],
        on_done: Optional[Callable[[object], None]] = None,
        on_error: Optional[Callable[[str], None]] = None,
    ) -> None:
        task = _Task(fn)
        if on_done is not None:
            task.signals.done.connect(on_done)
        if on_error is not None:
            task.signals.failed.connect(on_error)
        task.signals.done.connect(lambda *_: self.tasks.discard(task))
        task.signals.failed.connect(lambda *_: self.tasks.discard(task))
        self.tasks.add(task)
        QThreadPool.globalInstance().start(task)

    # -- connection --------------------------------------------------------
    def _start(self) -> None:
        self.status.setText("Looking for the monitor…")
        self.status_dot.setStyleSheet("color: #e0a800; font-size: 16px;")
        self.refresh_button.setEnabled(False)
        self._run_async(self._connect, self._connected, self._connect_failed)

    def _connect(self) -> tuple[object, dict[int, Vcp]]:
        if self.args.demo:
            device: object = DemoDevice()
            info = device.info
        else:
            device, info = find_monitor(self.args.bus)
        values = device.read_many(READ_CODES)
        return device, values

    def _connected(self, result: object) -> None:
        device, values = result  # type: ignore[misc]
        self.device = device
        self.values = values
        info = device.info  # type: ignore[attr-defined]
        label = info.model or "Samsung monitor"
        if info.mfg:
            label = f"{info.mfg} · {label}"
        bus = f"i2c-{info.bus}" if info.bus else "demo"
        self.model_label.setText(f"{label}  ({bus})")
        self.status_dot.setStyleSheet("color: #2ec27e; font-size: 16px;")
        self.banner.hide()
        self.tabs.setEnabled(True)
        self.refresh_button.setEnabled(True)
        self._apply_values(values)
        self.status.setText("Connected. Settings loaded.")
        self._set_enabled(True)

    def _connect_failed(self, message: str) -> None:
        self.device = None
        self.status_dot.setStyleSheet("color: #e01b24; font-size: 16px;")
        self.model_label.setText("Not connected")
        self.refresh_button.setEnabled(True)
        self._show_error(message)
        self.status.setText("Not connected.")

    def _show_error(self, message: str) -> None:
        text = message
        if "permission" in message.lower() or "access" in message.lower():
            text += (
                "<br><br>Install the DDC/CI udev rule (see the README), then press "
                "Refresh. From a source checkout: "
                "<code>sudo ./packaging/install-udev.sh</code>."
            )
        elif "no monitor" in message.lower() or "ddc" in message.lower():
            text += (
                "<br><br>Check that the monitor is on, DDC/CI is enabled in its OSD, "
                "and the video cable is connected. Press Refresh after fixing it."
            )
        self.banner.setText(text)
        self.banner.show()

    # -- read / apply ------------------------------------------------------
    def _refresh(self) -> None:
        if self.device is None:
            self._start()
            return
        if not self.refresh_button.isEnabled():
            return
        self.refresh_button.setEnabled(False)
        self.status.setText("Reading settings…")
        self._run_async(
            lambda: self.device.read_many(READ_CODES),  # type: ignore[union-attr]
            self._refreshed,
            self._write_failed,
        )

    def _refreshed(self, values: dict[int, Vcp]) -> None:
        self.values = values
        self._apply_values(values)
        self.refresh_button.setEnabled(True)
        self.banner.hide()
        self.status.setText("Settings refreshed.")

    def _apply_values(self, values: dict[int, Vcp]) -> None:
        self.loading = True
        try:
            pc_av = values.get(0xE4)
            self.picture_modes = PICTURE_MODES_AV if pc_av and pc_av.cur == 1 else PICTURE_MODES_PC
            self._populate_combo(self.picture_mode, self.picture_modes)

            self._apply_slider(self.brightness, values.get(0x10), 50)
            self._apply_slider(self.contrast, values.get(0x12), 50)
            self._apply_slider(self.sharpness, values.get(0x87), 20)
            self._apply_slider(self.black_equalizer, values.get(0x2F), 10)
            self._apply_slider(self.volume, values.get(0x62), 100)
            self._apply_slider(self.wb_r, values.get(0x16), 100)
            self._apply_slider(self.wb_g, values.get(0x18), 100)
            self._apply_slider(self.wb_b, values.get(0x1A), 100)

            self._apply_combo(self.picture_mode, values.get(0x2D))
            self._apply_combo(self.color_tone, values.get(0x14))
            self._apply_combo(self.eye_saver, values.get(0x0A))
            self._apply_combo(self.input_source, values.get(0x60))
            self._apply_combo(self.pc_av, values.get(0xE4))

            eye = values.get(0x0A)
            self._set_eye_saver_note(eye is not None and eye.cur in (1, 2))

            sync = values.get(0xF2)
            if sync is None or sync.unavailable or (sync.cur & 0x0F) == 0xD:
                self.adaptive_sync.disable()
            else:
                self.adaptive_sync.set_value((sync.cur & 0x0F) == 1)
        finally:
            self.loading = False

    def _set_eye_saver_note(self, enabled: bool) -> None:
        self.eye_saver_note.setVisible(enabled)

    def _apply_slider(self, row: SliderRow, value: Optional[Vcp], fallback_max: int) -> None:
        if value is None or value.kind == "ERR":
            row.disable("not supported")
            return
        if value.cur == 0xFD or value.max == 0xFD:
            row.disable("disabled")
            return
        maximum = value.max if 0 < value.max <= 1000 else fallback_max
        row.slider.setEnabled(True)
        row.name.setEnabled(True)
        row.set_value(value.cur, maximum)

    def _apply_combo(self, row: ComboRow, value: Optional[Vcp]) -> None:
        if value is None or value.kind == "ERR":
            row.disable("Not supported")
            return
        if value.cur == 0xFD or value.max == 0xFD:
            row.disable("Disabled")
            return
        row.combo.setEnabled(True)
        row.name.setEnabled(True)
        row.set_value(value.cur)

    def _populate_combo(self, row: ComboRow, choices: dict[int, str]) -> None:
        current = row.combo.currentData()
        row.combo.blockSignals(True)
        row.combo.clear()
        for value, text in choices.items():
            row.combo.addItem(text, value)
        if current is not None and row.combo.findData(current) >= 0:
            row.combo.setCurrentIndex(row.combo.findData(current))
        row.combo.blockSignals(False)

    # -- writes ------------------------------------------------------------
    def _write(self, code: int, value: int, slow: bool = False) -> None:
        if self.loading or self.device is None:
            return
        self.pending[code] = (value, slow)
        timer = self.debounce.get(code)
        if timer is None:
            timer = QTimer(self)
            timer.setSingleShot(True)
            timer.setInterval(180)
            timer.timeout.connect(lambda c=code: self._flush_write(c))
            self.debounce[code] = timer
        self.status.setText(f"Setting VCP 0x{code:02X} = {value}…")
        timer.start()

    def _flush_write(self, code: int) -> None:
        item = self.pending.pop(code, None)
        if item is None or self.device is None:
            return
        value, slow = item
        device = self.device

        def do_write() -> tuple[int, int]:
            device.set_vcp(code, value)  # type: ignore[union-attr]
            if slow:
                time.sleep(0.8)
            return code, value

        self._run_async(do_write, self._write_done, self._write_failed)

    def _write_done(self, result: object) -> None:
        code, value = result  # type: ignore[misc]
        if code in self.pending:
            return  # a newer value is queued
        old = self.values.get(code)
        maximum = old.max if old else 100
        self.values[code] = Vcp(code, "C", value, maximum)
        if code == 0x0A:
            self._set_eye_saver_note(value in (1, 2))
            QTimer.singleShot(600, self._refresh_if_idle)
        elif code == 0x2D:
            # Changing the picture mode resets brightness, contrast, sharpness,
            # colour tone and white balance to that mode's stored values.
            # Read them back so the sliders reflect the monitor instead of the
            # previous mode.
            QTimer.singleShot(600, self._refresh_if_idle)
        self.status.setText(f"VCP 0x{code:02X} set to {value}.")

    def _write_failed(self, message: str) -> None:
        self.status.setText("Write failed.")
        self.banner.setText(f"Could not write the setting: {message}")
        self.banner.show()

    def _picture_mode_value(self, label: str) -> Optional[int]:
        for value, text in self.picture_modes.items():
            if text == label:
                return value
        return None

    def _set_picture_mode_label(self, label: str) -> None:
        value = self._picture_mode_value(label)
        if value is not None:
            self._set_picture_mode(value)

    def _set_picture_mode(self, value: int) -> None:
        self.picture_mode.combo.blockSignals(True)
        self.picture_mode.set_value(value)
        self.picture_mode.combo.blockSignals(False)
        self._write(0x2D, value)

    def _apply_game_setup(self) -> None:
        self._set_picture_mode_label("Game Standard")
        self.adaptive_sync.check.blockSignals(True)
        self.adaptive_sync.set_value(True)
        self.adaptive_sync.check.blockSignals(False)
        self.black_equalizer.slider.blockSignals(True)
        self.black_equalizer.set_value(5)
        self.black_equalizer.slider.blockSignals(False)
        self._write(0xF2, 1, slow=True)
        self._write(0x2F, 5)

    def _set_enabled(self, enabled: bool) -> None:
        self.tabs.setEnabled(enabled)
        self._update_preset_buttons()

    # -- presets -----------------------------------------------------------
    def _selected_preset_name(self) -> Optional[str]:
        item = self.preset_list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item is not None else None

    def _refresh_preset_list(self, select: Optional[str] = None) -> None:
        if select is None:
            select = self._selected_preset_name()
        self.preset_list.blockSignals(True)
        self.preset_list.clear()
        for name in sorted(self.preset_store.presets, key=str.lower):
            preset = self.preset_store.presets[name]
            item = QListWidgetItem(name)
            item.setData(Qt.ItemDataRole.UserRole, name)
            tooltip = f"{len(preset.values)} settings"
            if preset.saved_at:
                tooltip += f" · saved {preset.saved_at}"
            item.setToolTip(tooltip)
            self.preset_list.addItem(item)
        self.preset_list.blockSignals(False)
        if select:
            for row in range(self.preset_list.count()):
                item = self.preset_list.item(row)
                if item.data(Qt.ItemDataRole.UserRole) == select:
                    self.preset_list.setCurrentItem(item)
                    break
        if self.preset_list.currentItem() is None and self.preset_list.count():
            self.preset_list.setCurrentRow(0)
        self._preset_selection_changed(self.preset_list.currentItem(), None)
        self._update_preset_buttons()

    def _preset_selection_changed(self, current: Optional[QListWidgetItem], _previous) -> None:
        name = current.data(Qt.ItemDataRole.UserRole) if current is not None else None
        preset = self.preset_store.presets.get(name) if name else None
        if preset is None:
            self.preset_details.setText(
                "No presets yet. Set the monitor how you like it, then click "
                "<b>Save current as…</b>."
            )
        else:
            self.preset_details.setText(self._format_preset(preset))
        self._update_preset_buttons()

    def _update_preset_buttons(self) -> None:
        if not hasattr(self, "preset_apply_button"):
            return
        ready = self.tabs.isEnabled() and not self.presets_busy
        has_selection = self.preset_list.currentItem() is not None
        self.preset_save_button.setEnabled(ready)
        self.preset_apply_button.setEnabled(ready and has_selection)
        self.preset_rename_button.setEnabled(ready and has_selection)
        self.preset_delete_button.setEnabled(ready and has_selection)

    def _set_presets_busy(self, busy: bool) -> None:
        self.presets_busy = busy
        self._update_preset_buttons()

    def _format_preset(self, preset: Preset) -> str:
        parts = []
        for code in PRESET_CODES:
            if code not in preset.values:
                continue
            value = preset.values[code]
            if code == 0x2D:
                modes = PICTURE_MODES_AV if preset.pc_av else PICTURE_MODES_PC
                text = modes.get(value, f"Value {value}")
            elif code == 0x14:
                text = COLOR_TONES.get(value, f"Value {value}")
            elif code == 0x0A:
                text = EYE_SAVER.get(value, f"Value {value}")
            elif code == 0xF2:
                text = "On" if (value & 0x0F) == 1 else "Off"
            else:
                text = str(value)
            parts.append(f"<b>{PRESET_LABELS.get(code, f'0x{code:02X}')}:</b> {text}")
        parts.append(f"<i>{'AV' if preset.pc_av else 'PC'} mode</i>")
        if preset.saved_at:
            parts.append(f"Saved {preset.saved_at}")
        return "<br>".join(parts) if parts else "Empty preset."

    def _unique_preset_name(self, base: str) -> str:
        base = base.strip() or "Preset"
        if base not in self.preset_store.presets:
            return base
        number = 2
        while f"{base} {number}" in self.preset_store.presets:
            number += 1
        return f"{base} {number}"

    def _save_current_preset(self) -> None:
        if self.device is None or self.presets_busy:
            return
        default = self._unique_preset_name(self.picture_mode.combo.currentText() or "Preset")
        name, accepted = QInputDialog.getText(self, "Save preset", "Preset name:", text=default)
        if not accepted:
            return
        name = name.strip()
        if not name:
            return
        if name in self.preset_store.presets:
            answer = QMessageBox.question(
                self,
                "Overwrite preset?",
                f"A preset named “{name}” already exists. Overwrite it?",
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        self._set_presets_busy(True)
        self.status.setText("Reading current settings…")
        device = self.device
        self._run_async(
            lambda: device.read_many(PRESET_CODES + [0xE4]),  # type: ignore[union-attr]
            lambda readings: self._save_preset_read(name, readings),
            self._preset_failed,
        )

    def _save_preset_read(self, name: str, readings: dict[int, Vcp]) -> None:
        values: dict[int, int] = {}
        pc_av_value = readings.get(0xE4)
        pc_av = 1 if pc_av_value is not None and pc_av_value.cur == 1 else 0
        for code, value in readings.items():
            if code == 0xE4:
                continue
            if value.kind == "ERR" or value.unavailable:
                continue
            if code == 0xF2:
                state = value.cur & 0x0F
                if state == 0xD:
                    continue
                values[code] = state
            else:
                values[code] = value.cur
        if not values:
            self._set_presets_busy(False)
            self.banner.setText("Could not read any settings to save in the preset.")
            self.banner.show()
            self.status.setText("Preset not saved.")
            return

        preset = Preset(name, values, datetime.now().strftime("%Y-%m-%d %H:%M"), pc_av)
        self.preset_store.put(preset)
        try:
            self.preset_store.save()
        except OSError as exc:
            self._set_presets_busy(False)
            self.banner.setText(f"Could not write {self.preset_store.path}: {exc}")
            self.banner.show()
            self.status.setText("Preset not saved.")
            return

        self._set_presets_busy(False)
        self.banner.hide()
        self._refresh_preset_list(name)
        skipped = sum(1 for code in PRESET_CODES if code not in values)
        details = f"{len(values)} settings"
        if skipped:
            details += f", {skipped} skipped (disabled)"
        self.status.setText(f"Preset “{name}” saved ({details}).")

    def _apply_selected_preset(self) -> None:
        name = self._selected_preset_name()
        if not name or self.device is None or self.presets_busy:
            return
        preset = self.preset_store.presets.get(name)
        if preset is None:
            return

        self._cancel_pending_writes()
        self._set_presets_busy(True)
        self.status.setText(f"Applying preset “{name}”…")
        device = self.device
        values = dict(preset.values)

        def apply() -> tuple[list[tuple[int, int]], list[tuple[int, int, str]]]:
            # Eye Saver disables many controls, so turn it off first and on last.
            eye_saver = values.get(0x0A)
            order: list[int] = []
            if eye_saver == 0:
                order.append(0x0A)
            order += [0x2D, 0x14, 0x10, 0x12, 0x87, 0x2F, 0x16, 0x18, 0x1A, 0x62]
            if eye_saver in (1, 2):
                order.append(0x0A)
            order.append(0xF2)

            applied: list[tuple[int, int]] = []
            failed: list[tuple[int, int, str]] = []
            seen: set[int] = set()
            for code in order:
                if code in seen or code not in values:
                    continue
                seen.add(code)
                value = values[code]
                try:
                    device.set_vcp(code, value)  # type: ignore[union-attr]
                    applied.append((code, value))
                    if code == 0xF2:
                        time.sleep(0.9)
                    elif code == 0x2D:
                        time.sleep(0.25)
                    else:
                        time.sleep(0.1)
                except Exception as exc:  # noqa: BLE001
                    failed.append((code, value, str(exc)))
            return applied, failed

        self._run_async(
            apply,
            lambda result: self._preset_applied(name, result),
            self._preset_failed,
        )

    def _preset_applied(
        self,
        name: str,
        result: tuple[list[tuple[int, int]], list[tuple[int, int, str]]],
    ) -> None:
        applied, failed = result
        for code, value in applied:
            old = self.values.get(code)
            maximum = old.max if old else 100
            self.values[code] = Vcp(code, "C", value, maximum)
        self._set_presets_busy(False)
        self._apply_values(self.values)

        if failed:
            codes = ", ".join(f"0x{code:02X}" for code, _, _ in failed)
            self.banner.setText(f"Preset “{name}” applied with errors for {codes}.")
            self.banner.show()
            self.status.setText("Preset applied with errors.")
        else:
            self.banner.hide()
            self.status.setText(f"Preset “{name}” applied ({len(applied)} settings).")
            # Read back once the monitor has settled (Adaptive-Sync can drop the bus).
            QTimer.singleShot(1200, self._refresh_if_idle)

    def _rename_preset(self) -> None:
        name = self._selected_preset_name()
        if not name or self.presets_busy:
            return
        new_name, accepted = QInputDialog.getText(self, "Rename preset", "New name:", text=name)
        if not accepted:
            return
        new_name = new_name.strip()
        if not new_name or new_name == name:
            return
        if new_name in self.preset_store.presets:
            answer = QMessageBox.question(
                self,
                "Overwrite preset?",
                f"A preset named “{new_name}” already exists. Overwrite it?",
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
            self.preset_store.delete(new_name)
        self.preset_store.rename(name, new_name)
        if not self._save_preset_store():
            return
        self._refresh_preset_list(new_name)
        self.status.setText(f"Preset renamed to “{new_name}”.")

    def _delete_preset(self) -> None:
        name = self._selected_preset_name()
        if not name or self.presets_busy:
            return
        answer = QMessageBox.question(
            self,
            "Delete preset?",
            f"Delete the preset “{name}”?",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.preset_store.delete(name)
        if not self._save_preset_store():
            return
        self._refresh_preset_list()
        self.status.setText(f"Preset “{name}” deleted.")

    def _save_preset_store(self) -> bool:
        try:
            self.preset_store.save()
            return True
        except OSError as exc:
            self.banner.setText(f"Could not write {self.preset_store.path}: {exc}")
            self.banner.show()
            self.status.setText("Preset not saved.")
            return False

    def _preset_failed(self, message: str) -> None:
        self._set_presets_busy(False)
        self.banner.setText(message)
        self.banner.show()
        self.status.setText("Preset operation failed.")

    def _cancel_pending_writes(self) -> None:
        for timer in self.debounce.values():
            timer.stop()
        self.pending.clear()

    def _writes_pending(self) -> bool:
        return bool(self.pending) or any(
            timer.isActive() for timer in self.debounce.values()
        )

    def _refresh_if_idle(self) -> None:
        if self.presets_busy or self.device is None:
            return
        if self._writes_pending():
            # A mode change can be followed by more setting writes.  Wait for
            # them to reach the monitor before reading the new values back.
            QTimer.singleShot(250, self._refresh_if_idle)
            return
        if self.refresh_button.isEnabled():
            self._refresh()

    # -- raw ---------------------------------------------------------------
    def _raw_code(self) -> Optional[int]:
        try:
            code = int(self.raw_code.text().strip(), 16)
        except ValueError:
            self.raw_result.setText("Invalid code. Use two hex digits, e.g. E6.")
            return None
        if not 0 <= code <= 0xFF:
            self.raw_result.setText("Code must be between 00 and FF.")
            return None
        return code

    def _raw_value(self) -> Optional[int]:
        text = self.raw_value.text().strip()
        try:
            return int(text, 16) if text.lower().startswith("0x") else int(text, 10)
        except ValueError:
            self.raw_result.setText("Invalid value.")
            return None

    def _raw_get(self) -> None:
        code = self._raw_code()
        if code is None or self.device is None:
            return
        self.raw_result.setText(f"Reading VCP 0x{code:02X}…")
        device = self.device
        self._run_async(
            lambda: device.get_vcp(code),  # type: ignore[union-attr]
            lambda value: self.raw_result.setText(self._format_vcp(value)),
            lambda message: self.raw_result.setText(message),
        )

    def _raw_set(self) -> None:
        code = self._raw_code()
        value = self._raw_value()
        if code is None or value is None or self.device is None:
            return
        self.raw_result.setText(f"Setting VCP 0x{code:02X} = {value}…")
        device = self.device
        self._run_async(
            lambda: (device.set_vcp(code, value), code, value)[1:],  # type: ignore[union-attr]
            lambda result: self.raw_result.setText(f"Wrote VCP 0x{result[0]:02X} = {result[1]}."),
            lambda message: self.raw_result.setText(message),
        )

    @staticmethod
    def _format_vcp(value: Vcp) -> str:
        if value.kind == "ERR":
            return f"VCP 0x{value.code:02X}: not supported / no reply."
        return (
            f"VCP 0x{value.code:02X}: current = {value.cur} (0x{value.cur:04X}), "
            f"max = {value.max} (0x{value.max:04X})"
        )

    # -- diagnostics -------------------------------------------------------
    def _show_diagnostics(self) -> None:
        dialog = QDialog(self)
        dialog.setWindowTitle("Diagnostics")
        dialog.resize(720, 480)
        layout = QVBoxLayout(dialog)
        text = QPlainTextEdit()
        text.setReadOnly(True)
        text.setStyleSheet("font-family: monospace;")
        layout.addWidget(text, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        copy = QPushButton("Copy")
        buttons.addButton(copy, QDialogButtonBox.ButtonRole.ActionRole)
        layout.addWidget(buttons)

        def fill() -> None:
            lines = [
                f"{APP_NAME} {APP_VERSION}",
                f"Python: {sys.version.split()[0]}",
                f"Device: {getattr(self.device, 'bus', 'none')}",
            ]
            if self.device is not None:
                info = self.device.info  # type: ignore[attr-defined]
                lines += [
                    f"Model: {info.mfg} {info.model}",
                    f"Serial: {info.serial or '-'}",
                    f"I2C bus: /dev/i2c-{info.bus}" if info.bus else "I2C bus: demo",
                    "",
                    "Current values:",
                ]
                for code in sorted(self.values):
                    lines.append("  " + self._format_vcp(self.values[code]))
                lines += ["", "Available I2C buses:"]
                for bus in i2c_bus_numbers():
                    name = _bus_name(bus)
                    access = "rw" if os.access(f"/dev/i2c-{bus}", os.R_OK | os.W_OK) else "no access"
                    lines.append(f"  i2c-{bus:<3} {access:<9} {name}")
            else:
                lines.append("No monitor connected.")
            text.setPlainText("\n".join(lines))

        fill()
        copy.clicked.connect(lambda: QApplication.clipboard().setText(text.toPlainText()))
        buttons.rejected.connect(dialog.reject)
        dialog.exec()

    # -- close -------------------------------------------------------------
    def closeEvent(self, event) -> None:  # noqa: N802
        QThreadPool.globalInstance().waitForDone(5000)
        if self.device is not None:
            try:
                self.device.close()  # type: ignore[attr-defined]
            except Exception:
                pass
        super().closeEvent(event)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def diagnose(bus: Optional[int]) -> int:
    try:
        device, info = find_monitor(bus)
    except DdcError as exc:
        print(f"ERROR: {exc}")
        print("\nI2C buses:")
        for number in i2c_bus_numbers():
            access = "rw" if os.access(f"/dev/i2c-{number}", os.R_OK | os.W_OK) else "no access"
            print(f"  i2c-{number:<3} {access:<9} {_bus_name(number)}")
        return 1
    print(f"Monitor: {info.mfg} {info.model} ({info.serial or 'no serial'}) on /dev/i2c-{info.bus}")
    print()
    for code in READ_CODES:
        try:
            value = device.get_vcp(code)
            print(
                f"  VCP 0x{code:02X}: current={value.cur:5d} (0x{value.cur:04X}) "
                f"max={value.max:5d} (0x{value.max:04X})"
            )
        except DdcError as exc:
            print(f"  VCP 0x{code:02X}: ERROR: {exc}")
    device.close()
    return 0


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=APP_NAME)
    parser.add_argument("--bus", type=int, help="force an I2C bus number (e.g. 16)")
    parser.add_argument("--demo", action="store_true", help="use simulated values")
    parser.add_argument("--diagnose", action="store_true", help="print monitor values and exit")
    args = parser.parse_args(argv)

    if args.diagnose:
        return diagnose(args.bus)

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setDesktopFileName("samsung-monitor-control")
    icon = QIcon.fromTheme("samsung-monitor-control")
    if icon.isNull():
        icon = QIcon.fromTheme("video-display")
    if not icon.isNull():
        app.setWindowIcon(icon)
    app.aboutToQuit.connect(lambda: QThreadPool.globalInstance().waitForDone(5000))

    window = MainWindow(args)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
