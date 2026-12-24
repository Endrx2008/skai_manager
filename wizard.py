#!/usr/bin/env python3

# Copyright (C) 2026 Enrico Miot (EndrX)
# Licensed under GNU GPL v3 or later — see the LICENSE file or <https://www.gnu.org/licenses/>
# SPDX-License-Identifier: GPL-3.0-or-later

"""SKAI setup wizard: runs once, at the first login, and installs what SKAI Manager installs
(Ollama, a text model, the secondary models, the SKAI apps setup) without asking the user to
manage anything: it proposes the choices one step at a time, then installs everything with the
same jobs as SKAI Manager (skai_manager.py, next to this file). When it is done it deletes itself
and SKAI Manager takes over."""

import sys
import os
import re
import getpass
import pathlib
import shutil
import socket
import subprocess
import time
import traceback

from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QLabel, QPushButton, QProgressBar, QFrame, QLineEdit, QDialogButtonBox,
    QScrollArea, QSizePolicy, QPlainTextEdit, QCheckBox
)
from PySide6.QtCore import Qt, Signal, Slot, QObject, QThread, QEventLoop, QTimer, QEvent
from PySide6.QtGui import QColor, QPalette, QGuiApplication, QKeySequence, QShortcut


# ─────────────────────────── COLORS ────────────────────────────
# The Skorpion palettes and the theme file shared with the launcher live in skcommon.py, next to this file.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from skcommon import PALETTES as _SK_PALETTES, load_theme, save_theme, watch_theme  # noqa: E402  pylint: disable=wrong-import-position
# The models, texts and install jobs are SKAI Manager's: the wizard installs exactly what it installs.
import skai_manager as skm  # noqa: E402  pylint: disable=wrong-import-position


# The log is SKAI Manager's (skai_manager.py: every command, web request and job logs there),
# written to its own file while the wizard runs. Passwords never reach it: see ActivityLog.
LOG = skm.ActivityLog(skm.LOG_DIR / "wizard.log", "SKAI setup wizard")
skm.LOG = LOG
LOG_FILE = LOG.path


def log(text, level="INFO"):
    LOG.write(text, level)

# skcommon key -> the name this file uses
_NAMES = {"BG": "bg", "BG2": "bg2", "ACCENT": "accent", "ACCENT2": "accent2", "TEXT": "text", "TEXT_DIM": "dim",
          "GREEN": "green", "RED": "red", "BORDER": "border", "ON_ACCENT": "on_accent", "DISABLED": "disabled",
          "BLUE": "blue", "PURPLE": "purple", "PINK": "pink"}
PALETTES = {theme: {name: colours[key] for name, key in _NAMES.items()} for theme, colours in _SK_PALETTES.items()}


THEME = "dark"
BG = BG2 = ACCENT = ACCENT2 = TEXT = TEXT_DIM = GREEN = RED = BORDER = ""
ON_ACCENT = DISABLED = BLUE = PURPLE = PINK = ""
STYLESHEET = ""


# ─────────────────────────── MODELS ────────────────────────────
# Text models: SKAI Manager's Qwen 2.5 family, (ollama_tag, display_name, size, badge, description, hw)
# SKAI's default models, the same cards as SKAI Manager (bigger ones can be chosen by name)
MODELS = skm.MODELS
BADGE_IDS = skm.BADGE_IDS          # one colour per tier: LIGHT, BALANCED, RECOMMENDED, ADVANCED, MAXIMUM

# the card selected at first: RECOMMENDED (14B)
_DEFAULT_MODEL_IDX = next((i for i, m in enumerate(MODELS) if m[3] == "RECOMMENDED"), 0)

# Two more choices on the text model page: the Ollama of another PC (first card of the list) and a
# model of the Ollama library found by name (the field under the cards).
REMOTE_IDX = len(MODELS)
CUSTOM_IDX = len(MODELS) + 1
REMOTE_CARD = (
    None,
    "Ollama of another PC",
    "no download",
    "REMOTE",
    "Do not install Ollama or a model on this computer: SKAI uses the Ollama of another computer "
    "on your network, and the models downloaded there. Good for a light laptop next to a powerful PC.",
    "Needs: Ollama on the other PC, listening on the network (OLLAMA_HOST=0.0.0.0)",
)

# What the wizard adds to SKAI Manager's short text of each embedding model: which PC it is for.
_EMBED_FOR = {
    "all-minilm": "Tiny and fast. For PCs with little RAM.",
    "nomic-embed-text": "Good quality on a normal laptop.",
    "embeddinggemma": "Italian included, still light. The choice for most PCs.",
    "mxbai-embed-large": "High quality, for desktops with a GPU.",
    "bge-m3": "Long texts, the best results. For workstations.",
}


def _embed_choices():
    """SKAI Manager's embedding models as cards: (tag, name, size, badge, desc, hint).
    They are in the same order as the text models, so each one has the badge of its tier."""
    out = []
    for i, (tag, text) in enumerate(skm.EMBED_MODELS):
        parts = [p.strip() for p in text.split("·")]
        name = "  ·  ".join(parts[:2])
        size = parts[2] if len(parts) > 2 else ""
        what = parts[3] if len(parts) > 3 else ""
        desc = (what[:1].upper() + what[1:] + ". " if what else "") + _EMBED_FOR.get(tag, "")
        badge = skm.TIERS[i] if i < len(skm.TIERS) else ""
        out.append((tag, name, size, badge, desc.strip(), f"Goes with the {badge} text model"
                    if i < len(MODELS) else "For a powerful PC"))
    return out


def _vision_choices():
    """SKAI Manager's vision models as cards (they are not Ollama models: skai_vision.py)."""
    vision = skm.skai_vision
    return [(model, d["name"], vision.size_text(model), d["badge"], d["desc"], d["hw"])
            for family, *_ in vision.FAMILIES for model in vision.family_models(family)
            for d in (vision.MODELS[model],)]


def _vision_default(tier):
    """The vision model for the tier of the text model: Mirage for light PCs, else a Qwen."""
    qwen = skm.skai_vision.family_models("qwen")
    model = "mirage" if tier is None or tier < 1 else qwen[min(tier, len(qwen)) - 1]
    return next(i for i, c in enumerate(_vision_choices()) if c[0] == model)


# Secondary models: extra models some SKAI features use. One section per kind (more kinds can be
# added here as new entries). "step" is the kind of the install step (SetupWorker._do_<step>).
# "none" is the text of the card that skips the kind.
SECONDARY = [
    {
        "key": "embedding",
        "step": "secondary",
        "title": "EMBEDDING  ·  SEARCH BY MEANING",
        "desc": ("Lets SKAI search your notes by meaning, not only by their words (sk_notes: \"meeting\" "
                 "also finds \"appointment\"). It can't chat. Take the one of the same tier as your "
                 "text model; it is preselected."),
        "none": ("No embedding model",
                 "Skip it: sk_notes then searches by words only. SKAI Manager can add one later."),
        "choices": _embed_choices(),
    },
    {
        "key": "vision",
        "step": "vision",
        "title": "VISION  ·  WHAT IS IN YOUR PHOTOS",
        "desc": ("Lets the gallery (sk_images) find your photos by what is in them, not only by their file "
                 "names. It writes a short description into each photo, in the background, on this "
                 "computer only. Three families, one model is enough: Qwen and Gemma write sentences, "
                 "Mirage is tiny and the fastest, for PCs without a graphics card."),
        "none": ("No vision model",
                 "Skip it: the gallery then searches by file name only. SKAI Manager can add one later."),
        "choices": _vision_choices(),
        "default": _vision_default,
    },
]


def build_stylesheet() -> str:
    badge = ("font-size: 10px; font-weight: bold; letter-spacing: 1px; "
             "border-radius: 3px; padding: 1px 6px;")
    return f"""
QMainWindow, QWidget {{
    background-color: {BG};
    color: {TEXT};
    font-family: 'JetBrains Mono', 'Fira Code', monospace;
}}
QLabel {{
    color: {TEXT};
}}
QLabel#title {{
    color: {ACCENT};
    font-size: 28px;
    font-weight: bold;
    letter-spacing: 4px;
}}
QLabel#subtitle {{
    color: {TEXT_DIM};
    font-size: 12px;
    letter-spacing: 2px;
}}
QLabel#section {{
    color: {ACCENT2};
    font-size: 13px;
    font-weight: bold;
    letter-spacing: 1px;
}}
QLabel#status {{
    color: {GREEN};
    font-size: 11px;
}}
QLabel#step_label {{
    color: {TEXT_DIM};
    font-size: 11px;
}}
QPushButton#primary {{
    background-color: {ACCENT};
    color: {ON_ACCENT};
    border: none;
    border-radius: 4px;
    padding: 12px 28px;
    font-size: 13px;
    font-weight: bold;
    letter-spacing: 1px;
}}
QPushButton#primary:hover {{
    background-color: {ACCENT2};
}}
QPushButton#primary:disabled {{
    background-color: {DISABLED};
    color: {TEXT_DIM};
}}
QPushButton#secondary {{
    background-color: transparent;
    color: {TEXT_DIM};
    border: 1px solid {BORDER};
    border-radius: 4px;
    padding: 12px 28px;
    font-size: 13px;
    letter-spacing: 1px;
}}
QPushButton#secondary:hover {{
    border-color: {ACCENT};
    color: {TEXT};
}}
QPushButton#secondary:disabled {{
    color: {DISABLED};
}}
QPushButton#variant {{
    background-color: {BG2};
    color: {TEXT};
    border: 1px solid {BORDER};
    border-radius: 4px;
    padding: 6px 14px;
    font-size: 12px;
}}
QPushButton#variant:hover {{
    border-color: {ACCENT};
}}
QPushButton#variant:disabled {{
    color: {TEXT_DIM};
}}
QProgressBar {{
    background-color: {BG2};
    border: 1px solid {BORDER};
    border-radius: 3px;
    height: 6px;
    text-align: center;
}}
QProgressBar::chunk {{
    background-color: {ACCENT};
    border-radius: 3px;
}}
QFrame#separator {{
    color: {BORDER};
}}
QFrame#model_card {{
    background-color: {BG2};
    border: 1px solid {BORDER};
    border-radius: 6px;
    padding: 0px;
}}
QFrame#model_card_selected {{
    background-color: {BG2};
    border: 2px solid {ACCENT};
    border-radius: 6px;
    padding: 0px;
}}
QLabel#badge_default {{ color: {ACCENT}; border: 1px solid {ACCENT}; {badge} }}
QLabel#badge_light {{ color: {GREEN}; border: 1px solid {GREEN}; {badge} }}
QLabel#badge_balanced {{ color: {BLUE}; border: 1px solid {BLUE}; {badge} }}
QLabel#badge_advanced {{ color: {PURPLE}; border: 1px solid {PURPLE}; {badge} }}
QLabel#badge_max {{ color: {PINK}; border: 1px solid {PINK}; {badge} }}
QLabel#badge_remote {{ color: {ACCENT2}; border: 1px solid {ACCENT2}; {badge} }}
QLabel#badge_none {{ color: {TEXT_DIM}; border: 1px solid {BORDER}; {badge} }}
QLabel#model_name {{
    color: {TEXT};
    font-size: 14px;
    font-weight: bold;
}}
QLabel#model_size {{
    color: {TEXT_DIM};
    font-size: 11px;
}}
QLabel#model_desc {{
    color: {TEXT_DIM};
    font-size: 11px;
}}
QLabel#model_hw {{
    color: {ACCENT2};
    font-size: 10px;
    letter-spacing: 0.5px;
}}
QFrame#model_card QLabel, QFrame#model_card_selected QLabel,
QWidget#card_left {{
    background: transparent;
}}
QPushButton#theme {{
    background-color: transparent;
    color: {TEXT_DIM};
    border: 1px solid {BORDER};
    border-radius: 4px;
    padding: 6px 14px;
    font-size: 11px;
    letter-spacing: 1px;
}}
QPushButton#theme:hover {{
    border-color: {ACCENT};
    color: {TEXT};
}}
QPushButton#gear {{
    background-color: transparent;
    color: {TEXT_DIM};
    border: 1px solid {BORDER};
    border-radius: 4px;
    padding: 2px 10px;
    font-size: 18px;
}}
QPushButton#gear:hover {{
    border-color: {ACCENT};
    color: {TEXT};
}}
QPushButton#gear:checked {{
    border-color: {ACCENT};
    color: {ACCENT};
}}
QToolTip {{
    background-color: {BG2};
    color: {TEXT};
    border: 1px solid {ACCENT};
    padding: 4px 8px;
    font-size: 11px;
}}
QFrame#log_panel {{
    background-color: {BG2};
    border: 1px solid {BORDER};
    border-radius: 6px;
}}
QFrame#log_panel QLabel {{
    background: transparent;
}}
QPlainTextEdit#log_view {{
    background-color: {BG};
    color: {TEXT};
    border: 1px solid {BORDER};
    border-radius: 4px;
    font-family: 'JetBrains Mono', 'Fira Code', monospace;
    font-size: 11px;
    selection-background-color: {ACCENT};
    selection-color: {ON_ACCENT};
}}
QCheckBox {{
    color: {TEXT_DIM};
    font-size: 12px;
    background: transparent;
    spacing: 8px;
}}
QCheckBox::indicator {{
    width: 14px;
    height: 14px;
    border: 1px solid {BORDER};
    border-radius: 3px;
    background-color: {BG2};
}}
QCheckBox::indicator:checked {{
    background-color: {ACCENT};
    border-color: {ACCENT};
}}
QLabel#hint {{
    color: {TEXT_DIM};
    font-size: 12px;
}}
QLabel#error {{
    color: {RED};
    font-size: 12px;
}}
QLabel#ok {{
    color: {GREEN};
    font-size: 12px;
}}
QLineEdit {{
    background-color: {BG2};
    color: {TEXT};
    border: 1px solid {BORDER};
    border-radius: 4px;
    padding: 10px 12px;
    font-size: 13px;
}}
QLineEdit:focus {{
    border-color: {ACCENT};
}}
QScrollArea {{
    background: transparent;
    border: none;
}}
QScrollArea > QWidget > QWidget {{
    background: transparent;
}}
QScrollBar:vertical {{
    background: {BG};
    width: 10px;
    margin: 0px;
}}
QScrollBar::handle:vertical {{
    background: {BORDER};
    border-radius: 4px;
    min-height: 30px;
}}
QScrollBar::handle:vertical:hover {{
    background: {ACCENT};
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0px;
}}
"""


def set_theme(theme: str):
    """Switches every colour constant (and the stylesheet) to the theme."""
    global THEME, STYLESHEET
    THEME = theme if theme in PALETTES else "dark"
    globals().update(PALETTES[THEME])
    STYLESHEET = build_stylesheet()


def apply_palette(app):
    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window,          QColor(BG))
    palette.setColor(QPalette.ColorRole.WindowText,      QColor(TEXT))
    palette.setColor(QPalette.ColorRole.Base,            QColor(BG2))
    palette.setColor(QPalette.ColorRole.AlternateBase,   QColor(BG))
    palette.setColor(QPalette.ColorRole.Text,            QColor(TEXT))
    palette.setColor(QPalette.ColorRole.Button,          QColor(BG2))
    palette.setColor(QPalette.ColorRole.ButtonText,      QColor(TEXT))
    palette.setColor(QPalette.ColorRole.Highlight,       QColor(ACCENT))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor(ON_ACCENT))
    app.setPalette(palette)


set_theme(load_theme())


def _approx_bytes(text):
    """'~9 GB' -> bytes (for the disk space check); None when the text has no size."""
    m = re.search(r"([\d.]+)\s*([KMGT]?)B", text or "")
    if not m:
        return None
    return float(m.group(1)) * 1024 ** "_KMGT".index(m.group(2) or "_")


OLLAMA_BYTES = 2 * 1024 ** 3      # what Ollama's install script puts on disk, about


# ─────────────────────────── NETWORK ────────────────────────────
PING_HOST = "1.1.1.1"             # Cloudflare

# nmcli in English whatever the system language: its states and errors are parsed below
NMCLI = ["env", "LC_ALL=C", "nmcli"]
_NEEDS_ROOT = re.compile(r"insufficient privileges|not authori[sz]ed|permission denied|"
                         r"not allowed", re.I)
_BAD_SECRET = re.compile(r"secrets were required|no secrets|802-1x supplicant|psk|"
                         r"property is invalid|password", re.I)


def internet_ok() -> bool:
    """Ping to 1.1.1.1. When ping is missing or ICMP is filtered, a TCP connection to the same
    address (port 443) gets a second chance: then the Internet is there all the same."""
    if shutil.which("ping"):
        rc, _out = skm.run(["ping", "-c", "2", "-W", "3", "-q", PING_HOST], timeout=12)
        if rc == 0:
            log(f"Internet: {PING_HOST} answers the ping ✓", "OK")
            return True
    else:
        log("ping is not installed: trying a TCP connection instead", "WARN")
    try:
        with socket.create_connection((PING_HOST, 443), timeout=4):
            log(f"Internet: no ping answer, but {PING_HOST}:443 accepts connections ✓", "OK")
            return True
    except OSError as e:
        log(f"Internet: {PING_HOST} unreachable ({e})", "ERR")
        return False


def wait_online(seconds=15) -> bool:
    """After a new connection DHCP and DNS take a moment: checks a few times."""
    end = time.time() + seconds
    while True:
        if internet_ok():
            return True
        if time.time() >= end:
            return False
        time.sleep(2)


def _nm_fields(line):
    """Splits a line of `nmcli -t -e yes` (':' between the fields, '\\:' inside a field)."""
    out, cur, esc = [], [], False
    for ch in line:
        if esc:
            cur.append(ch)
            esc = False
        elif ch == "\\":
            esc = True
        elif ch == ":":
            out.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    out.append("".join(cur))
    return out


def _nm(*args, sudo=None, timeout=30):
    argv = NMCLI + list(args)
    if sudo is None:
        return skm.run(argv, timeout=timeout)
    return skm.run_sudo(sudo, *argv, timeout=timeout)


def _nm_profiles():
    """{profile name: type} of the connections saved in NetworkManager."""
    rc, out = _nm("-t", "-e", "yes", "-f", "NAME,TYPE", "connection", "show")
    profiles = {}
    if rc == 0:
        for line in out.splitlines():
            name, typ = (_nm_fields(line) + ["", ""])[:2]
            if name:
                profiles[name] = typ
    return profiles


def nm_scan(_job=None, rescan=False):
    """What the network page shows: NetworkManager running, the cables, the Wi-Fi networks."""
    st = {"nm": False, "wifi_dev": False, "wifi_on": False, "wifi_connected": False, "eth": [], "wifi": []}
    if not shutil.which("nmcli"):
        log("nmcli not found: NetworkManager is not installed", "ERR")
        return st
    rc, out = _nm("-t", "-f", "RUNNING", "general", timeout=10)
    if rc != 0 or "running" not in out:
        log("NetworkManager is not running", "ERR")
        return st
    st["nm"] = True
    rc, out = _nm("-t", "-e", "yes", "-f", "DEVICE,TYPE,STATE,CONNECTION", "device")
    for line in out.splitlines() if rc == 0 else []:
        dev, typ, state, con = (_nm_fields(line) + [""] * 4)[:4]
        if typ == "ethernet":
            st["eth"].append({"dev": dev, "state": state, "con": con})
        elif typ == "wifi":
            st["wifi_dev"] = True
            st["wifi_connected"] = st["wifi_connected"] or state.startswith("connected")
    if not st["wifi_dev"]:
        return st
    st["wifi_on"] = _nm("radio", "wifi")[1].strip() == "enabled"
    if not st["wifi_on"]:
        return st
    # the SSIDs that have a saved profile: they connect without a password
    saved = set()
    for name, typ in _nm_profiles().items():
        if typ in ("802-11-wireless", "wifi"):
            rc, ssid = _nm("-g", "802-11-wireless.ssid", "connection", "show", "id", name)
            saved.add(ssid.strip() if rc == 0 and ssid.strip() else name)
    if rescan:
        _nm("device", "wifi", "rescan", timeout=20)      # may be refused: the list is still there
        time.sleep(3)
    rc, out = _nm("-t", "-e", "yes", "-f", "IN-USE,SSID,SIGNAL,SECURITY", "device", "wifi", "list",
                  "--rescan", "auto", timeout=30)
    nets = {}
    for line in out.splitlines() if rc == 0 else []:
        in_use, ssid, signal, security = (_nm_fields(line) + [""] * 4)[:4]
        if not ssid:
            continue                                     # hidden: "Hidden network…" card
        sig = int(signal) if signal.isdigit() else 0
        sec = security.strip() if security.strip() not in ("", "--") else ""
        old = nets.get(ssid)
        if old is None or sig > old["signal"] or in_use.strip() == "*":
            nets[ssid] = {"ssid": ssid, "signal": max(sig, old["signal"] if old else 0),
                          "security": sec, "open": not sec, "saved": ssid in saved,
                          "in_use": in_use.strip() == "*" or (old or {}).get("in_use", False)}
    st["wifi"] = sorted(nets.values(), key=lambda n: (not n["in_use"], not n["saved"], -n["signal"]))
    log(f"Networks: {len(st['eth'])} cable(s), {len(st['wifi'])} Wi-Fi network(s)")
    return st


PORTAL_PROBE = "http://connectivitycheck.gstatic.com/generate_204"   # answers 204 when nothing is in between


def network_kind(st):
    """Why there is no Internet: 'none' (not connected to any network), 'portal' (the network wants
    a login in the browser: hotel, bar, university…) or 'lan' (a local network with no way out to
    the Internet). Called only after the ping to 1.1.1.1 failed."""
    connected = st["wifi_connected"] or any(e["state"].startswith("connected") for e in st["eth"])
    if not st["nm"] or not connected:
        log("Network kind: not connected to any network")
        return "none"
    rc, out = _nm("networking", "connectivity", "check", timeout=20)
    if rc == 0 and out.strip() == "portal":
        log("Network kind: login page in the browser (NetworkManager: portal)", "WARN")
        return "portal"
    try:
        r = skm.requests.get(PORTAL_PROBE, timeout=5, allow_redirects=False)
        if r.status_code != 204:
            log(f"Network kind: login page in the browser ({PORTAL_PROBE} → HTTP {r.status_code})", "WARN")
            return "portal"
    except skm.requests.RequestException as e:
        log(f"Network kind: local network without Internet ({e.__class__.__name__})", "WARN")
        return "lan"
    log("Network kind: the web answers, but 1.1.1.1 does not: treated as a local network", "WARN")
    return "lan"


def nm_scan_kind(job=None, rescan=False):
    st = nm_scan(job, rescan)
    st["kind"] = network_kind(st)
    return st


def _nm_result(rc, out, sudo, online_check=True):
    res = {"ok": rc == 0, "root": False, "bad_secret": False, "online": False, "msg": out.strip()}
    if rc != 0:
        res["root"] = sudo is None and bool(_NEEDS_ROOT.search(out))
        res["bad_secret"] = bool(_BAD_SECRET.search(out))
    elif online_check:
        res["online"] = wait_online()
    return res


def nm_wifi_connect(_job, ssid, password, hidden, sudo):
    """Connects to a Wi-Fi network with NetworkManager. `nmcli device wifi connect` saves it as a
    system connection (autoconnect on, the password stored by NetworkManager), so it comes back by
    itself at the next logins and after a reboot. A profile this attempt created and that did not
    work is removed again, so no broken copy is left behind."""
    log(f"Connecting to the Wi-Fi network “{ssid}”" + (" (hidden)" if hidden else "")
        + (" as root" if sudo is not None else ""))
    before = set(_nm_profiles())
    args = ["--wait", "45", "device", "wifi", "connect", ssid]
    if password:
        args += ["password", password]
    if hidden:
        args += ["hidden", "yes"]
    rc, out = _nm(*args, sudo=sudo, timeout=60)
    if rc != 0:
        for name in set(_nm_profiles()) - before:
            log(f"Removing the profile “{name}” left by the failed attempt")
            _nm("connection", "delete", "id", name, sudo=sudo)
    else:
        for name in set(_nm_profiles()) - before:
            _nm("-f", "connection.id,connection.autoconnect", "connection", "show", "id", name)
    return _nm_result(rc, out, sudo)


def nm_device_connect(_job, dev, sudo):
    log(f"Connecting the cable network {dev}")
    rc, out = _nm("--wait", "45", "device", "connect", dev, sudo=sudo, timeout=60)
    return _nm_result(rc, out, sudo)


def nm_wifi_on(_job, sudo):
    log("Turning Wi-Fi on")
    rc, out = _nm("radio", "wifi", "on", sudo=sudo)
    if rc == 0:
        time.sleep(4)          # the adapter needs a moment before it sees the networks
    return _nm_result(rc, out, sudo, online_check=False)


def _signal_bars(sig):
    return "▂▄▆█" if sig >= 75 else "▂▄▆ " if sig >= 50 else "▂▄  " if sig >= 25 else "▂   "


# ─────────────────── PROGRESS BAR WITH LABEL ────────────────────
class StepBar(QWidget):
    """Progress bar with a descriptive label and percentage, like the one of SKAI Manager:
    a percentage when the job knows it, a moving bar when it does not."""

    def __init__(self, label: str, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        row = QHBoxLayout()
        self.lbl = QLabel(label)
        self.lbl.setObjectName("step_label")
        self.pct_lbl = QLabel("")
        self.pct_lbl.setObjectName("step_label")
        self.pct_lbl.setAlignment(Qt.AlignmentFlag.AlignRight)
        row.addWidget(self.lbl, 1)
        row.addWidget(self.pct_lbl)
        layout.addLayout(row)

        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setValue(0)
        self.bar.setFixedHeight(8)
        self.bar.setTextVisible(False)
        layout.addWidget(self.bar)

    def report(self, pct, text):
        if pct is None:
            self.bar.setRange(0, 0)          # moving bar: the job does not know how far it is
            self.pct_lbl.setText("")
        else:
            v = max(0, min(100, int(pct)))
            self.bar.setRange(0, 100)
            self.bar.setValue(v)
            self.pct_lbl.setText(f"{v}%")
        if text:
            self.lbl.setText(text)

    def mark_done(self, text=None):
        self.bar.setStyleSheet(f"QProgressBar::chunk {{ background-color: {GREEN}; border-radius: 3px; }}")
        self.report(100, text)

    def mark_error(self, text=None):
        self.bar.setRange(0, 100)
        self.bar.setValue(100)
        self.pct_lbl.setText("")
        self.bar.setStyleSheet(f"QProgressBar::chunk {{ background-color: {RED}; border-radius: 3px; }}")
        if text:
            self.lbl.setText(text)


# ─────────────────────── OVERLAY BASE ────────────────────────────
class _OverlayBase(QWidget):
    """Full-window dimmed overlay with a centered styled panel.

    Used instead of QDialog: a QDialog is a separate top-level window,
    and on many window managers opening one makes the fullscreen main
    window lose focus and drop out of fullscreen. This overlay is a
    plain child widget of the main window, so no new top-level window
    is ever created and fullscreen is never affected."""

    accepted = Signal()
    rejected = Signal()

    def __init__(self, parent, panel_width: int):
        super().__init__(parent)
        self.setGeometry(parent.rect())

        pal = self.palette()
        pal.setColor(QPalette.ColorRole.Window, QColor(0, 0, 0, 170))
        self.setPalette(pal)
        self.setAutoFillBackground(True)

        outer = QVBoxLayout(self)
        outer.addStretch()
        center_row = QHBoxLayout()
        center_row.addStretch()

        self.panel = QFrame()
        self.panel.setObjectName("overlay_panel")
        self.panel.setFixedWidth(panel_width)
        self.panel.setStyleSheet(STYLESHEET + f"""
            QFrame#overlay_panel {{
                background-color: {BG};
                border: 1px solid {ACCENT};
                border-radius: 6px;
            }}
            QLineEdit {{
                background-color: {BG2};
                color: {TEXT};
                border: 1px solid {BORDER};
                border-radius: 4px;
                padding: 8px 12px;
                font-size: 13px;
                font-family: 'JetBrains Mono', monospace;
            }}
            QLineEdit:focus {{
                border-color: {ACCENT};
            }}
            QDialogButtonBox QPushButton {{
                min-width: 90px;
            }}
        """)
        self.panel_layout = QVBoxLayout(self.panel)
        self.panel_layout.setContentsMargins(32, 28, 32, 24)
        self.panel_layout.setSpacing(16)

        center_row.addWidget(self.panel)
        center_row.addStretch()
        outer.addLayout(center_row)
        outer.addStretch()


# ─────────────────────── PASSWORD OVERLAY ────────────────────────
class PasswordOverlay(_OverlayBase):
    """Overlay panel that asks the user for the sudo password."""

    def __init__(self, parent, reason="Root permissions are required to install Ollama."):
        super().__init__(parent, panel_width=420)

        # icon + title
        row = QHBoxLayout()
        icon = QLabel("🔒")
        icon.setStyleSheet("font-size: 28px;")
        title = QLabel("Authentication required")
        title.setStyleSheet(f"font-size: 15px; font-weight: bold; color: {ACCENT};")
        row.addWidget(icon)
        row.addSpacing(10)
        row.addWidget(title)
        row.addStretch()
        self.panel_layout.addLayout(row)

        # description
        desc = QLabel(f"{reason}\nEnter your user password.")
        desc.setStyleSheet(f"font-size: 12px; color: {TEXT_DIM};")
        desc.setWordWrap(True)
        self.panel_layout.addWidget(desc)

        # password field
        self.pwd_input = QLineEdit()
        self.pwd_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.pwd_input.setPlaceholderText("Password...")
        self.pwd_input.returnPressed.connect(self.accepted.emit)
        self.panel_layout.addWidget(self.pwd_input)

        # error label (hidden by default)
        self.lbl_error = QLabel("Wrong password, try again.")
        self.lbl_error.setStyleSheet(f"color: {RED}; font-size: 11px;")
        self.lbl_error.hide()
        self.panel_layout.addWidget(self.lbl_error)

        # buttons
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Confirm")
        buttons.button(QDialogButtonBox.StandardButton.Ok).setObjectName("primary")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Cancel")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setObjectName("secondary")
        buttons.accepted.connect(self.accepted.emit)
        buttons.rejected.connect(self.rejected.emit)
        self.panel_layout.addWidget(buttons)

        self.pwd_input.setFocus()

    def password(self) -> str:
        pwd = self.pwd_input.text()
        LOG.secret(pwd)        # before anything uses it: it never reaches the log
        return pwd

    def show_error(self):
        self.lbl_error.show()
        self.pwd_input.clear()
        self.pwd_input.setFocus()


# ─────────────────────── WI-FI OVERLAY ───────────────────────────
class WifiOverlay(_OverlayBase):
    """Asks the password of a Wi-Fi network; for a hidden network also its name (SSID)."""

    def __init__(self, parent, ssid=None, security="", error=""):
        super().__init__(parent, panel_width=460)
        self.hidden = ssid is None
        title = QLabel("Hidden Wi-Fi network" if self.hidden else f"Wi-Fi  ·  {ssid}")
        title.setStyleSheet(f"font-size: 15px; font-weight: bold; color: {ACCENT};")
        title.setWordWrap(True)
        self.panel_layout.addWidget(title)
        desc = QLabel(
            "Write the exact name of the network and its password (leave it empty for an open "
            "network)." if self.hidden else
            f"This network is protected{f' ({security})' if security else ''}: write its password.")
        desc.setStyleSheet(f"font-size: 12px; color: {TEXT_DIM};")
        desc.setWordWrap(True)
        self.panel_layout.addWidget(desc)

        self.ssid_input = QLineEdit(ssid or "")
        self.ssid_input.setPlaceholderText("Network name (SSID)…")
        self.ssid_input.setVisible(self.hidden)
        self.panel_layout.addWidget(self.ssid_input)

        self.pwd_input = QLineEdit()
        self.pwd_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.pwd_input.setPlaceholderText("Wi-Fi password…")
        self.pwd_input.returnPressed.connect(self._try_accept)
        self.panel_layout.addWidget(self.pwd_input)
        show = QCheckBox("Show the password")
        show.toggled.connect(lambda on: self.pwd_input.setEchoMode(
            QLineEdit.EchoMode.Normal if on else QLineEdit.EchoMode.Password))
        self.panel_layout.addWidget(show)

        self.lbl_error = QLabel(error)
        self.lbl_error.setStyleSheet(f"color: {RED}; font-size: 11px;")
        self.lbl_error.setWordWrap(True)
        self.lbl_error.setVisible(bool(error))
        self.panel_layout.addWidget(self.lbl_error)

        note = QLabel("The network is saved in the system: it connects by itself next time.")
        note.setStyleSheet(f"font-size: 11px; color: {TEXT_DIM};")
        note.setWordWrap(True)
        self.panel_layout.addWidget(note)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Connect")
        buttons.button(QDialogButtonBox.StandardButton.Ok).setObjectName("primary")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Cancel")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setObjectName("secondary")
        buttons.accepted.connect(self._try_accept)
        buttons.rejected.connect(self.rejected.emit)
        self.panel_layout.addWidget(buttons)
        QShortcut(QKeySequence(Qt.Key.Key_Escape), self, activated=self.rejected.emit)
        (self.ssid_input if self.hidden else self.pwd_input).setFocus()

    def _try_accept(self):
        pwd = self.pwd_input.text()
        if self.hidden and not self.ssid_input.text().strip():
            self._error("Write the name of the network.")
        elif not pwd and not self.hidden:
            self._error("Write the password.")
        elif pwd and not 8 <= len(pwd) <= 64:
            self._error("A Wi-Fi password (WPA) has 8 to 63 characters.")
        else:
            self.accepted.emit()

    def _error(self, text):
        self.lbl_error.setText(text)
        self.lbl_error.show()

    def values(self):
        """(ssid, password or None)."""
        pwd = self.pwd_input.text()
        LOG.secret(pwd)        # before anything uses it: it never reaches the log
        return self.ssid_input.text().strip(), pwd or None


# ─────────────────────── NO-AI OVERLAY ───────────────────────────
class NoAiOverlay(_OverlayBase):
    """Explains what 'Use the OS without AI' means before the wizard closes for good."""

    def __init__(self, parent, title=None, text=None, ok_text="  OK, close the wizard  "):
        super().__init__(parent, panel_width=560)
        heading = QLabel(title or "Skorpion OS without AI")
        heading.setStyleSheet(f"font-size: 15px; font-weight: bold; color: {ACCENT};")
        self.panel_layout.addWidget(heading)
        text = QLabel(text or
            "Skorpion OS works without AI too: the SKAI features of the apps simply stay off.\n\n"
            "You can install everything later with SKAI Manager, the same things this wizard "
            "installs (Ollama, the models, the SKAI apps setup). SKAI Manager is an application: "
            "open it from the launcher, from the guide, or with Alt+F9.\n\n"
            "With OK this wizard closes and will not start again; Cancel (or Esc) goes back.")
        text.setWordWrap(True)
        text.setStyleSheet(f"font-size: 12px; color: {TEXT};")
        self.panel_layout.addWidget(text)
        row = QHBoxLayout()
        row.setSpacing(12)
        row.addStretch()
        cancel = QPushButton("Cancel")
        cancel.setObjectName("secondary")
        cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel.setToolTip("Close this message and go back to the wizard (Esc)")
        cancel.clicked.connect(self.rejected.emit)
        row.addWidget(cancel)
        ok = QPushButton(ok_text)
        ok.setObjectName("primary")
        ok.setCursor(Qt.CursorShape.PointingHandCursor)
        ok.clicked.connect(self.accepted.emit)
        row.addWidget(ok)
        self.panel_layout.addLayout(row)
        # Esc = Cancel: only this message closes, the wizard stays
        QShortcut(QKeySequence(Qt.Key.Key_Escape), self, activated=self.rejected.emit)


# ─────────────────────────── WORKERS ────────────────────────────
class _Call(QThread):
    """Runs fn(self, *args) off the UI thread. fn may be one of SKAI Manager's jobs, which take
    the job as their first argument (report() and cancelled are what they use of it)."""
    done = Signal(object)
    failed = Signal(str)

    cancelled = False
    response = None

    def __init__(self, fn, *args):
        super().__init__()
        self.fn, self.args = fn, args

    def report(self, pct, text):
        pass

    def run(self):
        try:
            self.done.emit(self.fn(self, *self.args))
        except Exception as e:
            log(f"{getattr(self.fn, '__name__', 'job')} failed:\n{traceback.format_exc()}", "ERR")
            self.failed.emit(str(e) or e.__class__.__name__)


class _Relay(QObject):
    """Lives in the UI thread and calls done/failed there. A signal from a worker thread connected
    straight to a lambda would run the lambda in the worker thread, where widgets must not be touched."""

    def __init__(self, parent, done, failed):
        super().__init__(parent)
        self._done, self._failed = done, failed

    @Slot(object)
    def on_done(self, result):
        if self._done:
            self._done(result)

    @Slot(str)
    def on_failed(self, msg):
        if self._failed:
            self._failed(msg)


class _StepJob:
    """What SKAI Manager's jobs get as 'job' while the wizard runs one step: their progress goes
    to the bar of that step."""
    cancelled = False
    response = None

    def __init__(self, worker, step):
        self.worker, self.step = worker, step
        self._last_shape, self._last_pct = None, None

    def report(self, pct, text):
        self.worker.progress.emit(self.step, pct, text or "")
        # to the log too, without the hundreds of lines of a download: a line when the text says
        # something new (not only new numbers), or when the percentage moved by 10
        shape = re.sub(r"[\d.,]+", "#", text or "")
        if shape != self._last_shape or (pct is not None and (self._last_pct is None
                                                               or abs(pct - self._last_pct) >= 10)):
            self._last_shape, self._last_pct = shape, pct
            log(f"[step {self.step + 1}] " + (f"{int(pct)}%  " if pct is not None else "") + (text or ""))


class SetupWorker(QObject):
    """Installs the plan chosen in the wizard, one step after the other, with SKAI Manager's jobs.

    plan: [(kind, arg)] with kind 'ollama', 'remote' (arg (host, port)), 'model' (arg tag),
    'secondary' (arg tag), 'vision' (arg model) or 'apps'. 'ollama', 'remote' and 'model' stop the setup when they
    fail; the others only leave a note on the last page."""
    progress = Signal(int, object, str)     # step, percent (None = unknown), text
    step_done = Signal(int, bool, str)      # step, ok, text for its bar
    finished = Signal(bool, str)            # ok, error message

    FATAL = ("ollama", "remote", "model")

    def __init__(self, password, plan):
        super().__init__()
        self.password = password
        self.plan = plan
        self.relogin = False          # True when the user was added to the group 'skai'
        self.chat_model = ""          # the model the apps will use (written in the suite settings)
        self.notes = []               # what did not work, for the last page

    def run(self):
        for i, (kind, arg) in enumerate(self.plan):
            job = _StepJob(self, i)
            log(f"[step {i + 1}/{len(self.plan)}] start: {kind}" + (f" {arg}" if arg else ""), "STEP")
            try:
                text = getattr(self, f"_do_{kind}")(job, arg)
                log(f"[step {i + 1}] done: {text}", "OK")
                self.step_done.emit(i, True, text)
            except Exception as e:
                msg = str(e) or e.__class__.__name__
                log(f"[step {i + 1}] failed: {msg}\n{traceback.format_exc()}", "ERR")
                self.step_done.emit(i, False, msg.splitlines()[0][:120])
                if kind in self.FATAL:
                    self.finished.emit(False, msg)
                    return
                self.notes.append(f"{arg or kind}: {msg.splitlines()[0]} (SKAI Manager can retry it).")
        log("Setup finished" + (" with notes:\n" + "\n".join(self.notes) if self.notes else ""), "OK")
        self.finished.emit(True, "")

    # ── the steps ──
    def _do_ollama(self, job, _arg):
        if skm.ollama_installed() and os.path.exists(skm.OLLAMA_DROPIN):
            job.report(None, "Ollama is already installed: starting it…")   # e.g. a second run
            if not skm.api_up():
                skm.job_service(job, True, self.password)
            return "Ollama ready ✓"
        skm.job_install_ollama(job, self.password)
        return "Ollama installed ✓"

    def _do_remote(self, job, endpoint):
        host, port = endpoint
        skm.job_connect(job, host, port, self.password)
        return f"Linked to {host}:{port} ✓"

    def _pull(self, job, tag):
        name = skm.full_name(tag)
        if name in {m["name"] for m in skm.api_models(skm.LOCAL_URL, timeout=10)}:
            return f"{skm.short_name(name)} is already installed ✓"
        skm.job_pull(job, name)
        return f"{skm.short_name(name)} ready ✓"

    def _do_model(self, job, tag):
        return self._pull(job, tag)

    def _do_secondary(self, job, tag):
        return self._pull(job, tag)

    def _do_vision(self, job, model):
        name = skm.skai_vision.MODELS[model]["name"]
        if skm.skai_vision.model_files(model):
            return f"{name} is already installed ✓"
        skm.job_vision_install(job, model)
        return f"{name} ready ✓"

    def _do_apps(self, job, _arg):
        """Group 'skai' (write SKAI_ Memory), the SKAI_ Memory host of SKAI for Firefox, and the
        suite settings with the model the apps use, as in SKAI Manager → SETUP."""
        job.report(5, "SKAI_ Memory access…")
        g = skm.group_state()
        if not g["exists"]:
            self.notes.append("SKAI_ Memory access skipped: sk_notes is not installed "
                              "(group 'skai' not found).")
        elif not g["member"]:
            try:
                skm.job_group(job, self.password, True)
                self.relogin = True
            except Exception as e:
                self.notes.append(f"SKAI_ Memory access: {str(e).splitlines()[0]} (SKAI Manager → SETUP).")

        job.report(35, "Memory link of SKAI for Firefox…")
        fox = skm.skaifox_state()
        if fox["firefox"] and fox["system"] and not fox["version"]:
            try:
                skm.job_skaifox_install(job, self.password)
            except Exception as e:
                self.notes.append(f"Memory link of SKAI for Firefox: {str(e).splitlines()[0]} "
                                  "(SKAI Manager → SETUP).")

        job.report(85, "Settings of the SKAI apps…")
        try:
            self.chat_model = skm.write_suite_settings(skm.api_models(skm.LOCAL_URL, timeout=15))
        except Exception as e:
            self.notes.append(f"Settings of the SKAI apps not written: {e}")
        return "SKAI apps ready ✓"


# ──────────────────────────── UI ────────────────────────────────
class _WrapLabel(QLabel):
    """A label that wraps its text and is exactly as tall as the lines it needs at its real width.
    A plain wrapping QLabel outside a scroll area asks for the height of a guessed width, which leaves
    big empty gaps (or cuts lines) on narrow or wide windows."""

    def __init__(self, text=""):
        super().__init__(text)
        self.setWordWrap(True)

    def _fit(self):
        if self.width() <= 0:
            return
        if self.textFormat() == Qt.TextFormat.RichText or "<" in self.text():
            h = QLabel.heightForWidth(self, self.width())
        else:   # plain text: the real lines (QLabel's own guess is too tall for short texts)
            m = self.contentsMargins()
            w = self.width() - m.left() - m.right()
            h = (self.fontMetrics().boundingRect(0, 0, max(w, 1), 100000, Qt.TextFlag.TextWordWrap,
                                                 self.text()).height() + m.top() + m.bottom()
                 if self.text() else 0)
        if h >= 0 and h != self.minimumHeight():
            self.setFixedHeight(h)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self._fit()        # a new objectName/theme changes the font size, not the width

    def hasHeightForWidth(self):
        return False            # the layouts use the fixed height set by _fit(), not a guess of theirs

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()

    def setText(self, text):
        super().setText(text)
        self._fit()


def _label(text, obj=None, wrap=True):
    lbl = _WrapLabel(text) if wrap else QLabel(text)
    if obj:
        lbl.setObjectName(obj)
    return lbl


def _button(text, obj, slot):
    b = QPushButton(text)
    b.setObjectName(obj)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    b.clicked.connect(slot)
    return b


class SkaiSetupWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("SKAI — Skorpion_OS Setup")
        self.setMinimumSize(820, 600)
        self.setStyleSheet(STYLESHEET)
        self.showFullScreen()
        self._selected_model_idx = _DEFAULT_MODEL_IDX  # index in MODELS, REMOTE_IDX or CUSTOM_IDX
        self._custom = None            # {"tag", "size"} of the model chosen by name
        self._search_text = ""         # what the user wrote in the by-name field
        self._versions_for = None      # (name, versions) shown under the by-name field
        self._custom_req = None        # the model name being checked on ollama.com (the last choice)
        self._screen = None
        self._remote_text = ""         # what the user wrote on the remote PC page
        self._remote_ok = None         # (host, port, test result) of the last good TEST
        self._remote = None            # (host, port) the install links to, None = local Ollama
        self._secondary = {}           # secondary key -> index in its choices, None = none
        self._relogin = False          # the user joined the group 'skai': log out and back in
        self._chat_model = ""          # the model the SKAI apps will use
        self._notes = []               # what did not work, from the install
        self._calls = set()            # running _Call threads (kept alive until they finish)
        self._log_open = False         # the LOG panel (gear in the header) is shown
        self._log_view = None
        self._sudo_password = None     # asked (and checked) once, used again by the install
        self._net = None               # what nm_scan() found, None = scanning
        self._net_busy = False         # connecting / scanning: the network cards wait
        self._net_msg = ("", "hint")   # (text, label style) under the title of the network page
        self._after_net = self._show_welcome   # where the wizard goes once Internet works
        self._net_back = None          # the page "← Back" of the network page goes to, None = none
        self._lan_only = False         # no Internet: only the Ollama of a PC on the local network
        self._closing = False          # the wizard is closing for good (it already removed itself)
        self._asking_close = False     # the “Don't install SKAI” question is open
        self._finished = False         # the last page (setup completed or failed) is shown
        self._build_ui()
        LOG.bus.line.connect(self._append_log)
        log(f"Wizard started (user {getpass.getuser()}, Python {sys.version.split()[0]})")
        self._check_internet(self._show_welcome)
        # the theme switched in another SKAI app (launcher, guide …) changes here at once
        self._theme_watch = watch_theme(self, self._follow_theme)

    # ── build ──────────────────────────────────────────────────
    def _build_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(60, 40, 60, 40)
        root.setSpacing(0)

        # Header
        header = QHBoxLayout()
        title = QLabel("SKAI")
        title.setObjectName("title")
        header.addWidget(title)
        header.addStretch()
        self.btn_log = QPushButton("⚙")
        self.btn_log.setObjectName("gear")
        self.btn_log.setCheckable(True)
        self.btn_log.setChecked(self._log_open)
        self.btn_log.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_log.setToolTip("Log  (Ctrl+L)")
        self.btn_log.clicked.connect(self._toggle_log)
        header.addWidget(self.btn_log)
        header.addSpacing(8)
        self.btn_theme = QPushButton("☀  LIGHT" if THEME == "dark" else "☾  DARK")
        self.btn_theme.setObjectName("theme")
        self.btn_theme.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_theme.setToolTip("Switch between the dark and the light theme (Ctrl+T)")
        self.btn_theme.clicked.connect(self._toggle_theme)
        header.addWidget(self.btn_theme)
        root.addLayout(header)

        # Subtitle row
        sub_row = QHBoxLayout()
        sub = QLabel("SKORPION_OS  ·  AI SETUP WIZARD")
        sub.setObjectName("subtitle")
        sub.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        sub_row.addStretch()
        sub_row.addWidget(sub)
        root.addLayout(sub_row)
        root.addSpacing(20)

        sep = QFrame()
        sep.setObjectName("separator")
        sep.setFrameShape(QFrame.Shape.HLine)
        sep.setFixedHeight(1)
        sep.setStyleSheet(f"background:{BORDER};")
        root.addWidget(sep)
        root.addSpacing(28)

        # every screen ends with a stretch (or a scroll area that takes the room); the LOG panel,
        # when open, is on its right
        body = QHBoxLayout()
        body.setSpacing(24)
        self.content = QVBoxLayout()
        body.addLayout(self.content, 2)
        self._log_panel = self._make_log_panel()
        self._log_panel.setMinimumWidth(300)
        self._log_panel.setVisible(self._log_open)
        body.addWidget(self._log_panel, 1)
        root.addLayout(body, 1)

        self.lbl_status = QLabel("")
        self.lbl_status.setObjectName("status")
        self.lbl_status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        root.addWidget(self.lbl_status)

    # ── LOG panel ──────────────────────────────────────────────
    def _make_log_panel(self):
        panel = QFrame()
        panel.setObjectName("log_panel")
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(14, 12, 14, 14)
        lay.setSpacing(8)
        top = QHBoxLayout()
        top.addWidget(_label("⚙  LOG", "section", wrap=False))
        top.addStretch()
        top.addWidget(_button("Copy", "variant", self._copy_log))
        top.addWidget(_button("✕", "variant", self._toggle_log))
        lay.addLayout(top)
        path = str(LOG_FILE).replace(str(pathlib.Path.home()), "~", 1)
        lay.addWidget(_label(f"Live, also saved in {path}. Passwords are never written.", "hint"))
        self._log_view = QPlainTextEdit()
        self._log_view.setObjectName("log_view")
        self._log_view.setReadOnly(True)
        self._log_view.setMaximumBlockCount(skm.ActivityLog.MAX_LINES)
        self._log_view.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self._log_view.setPlainText("\n".join(LOG.lines))
        lay.addWidget(self._log_view, 1)
        QTimer.singleShot(0, self._log_to_end)
        return panel

    def _log_to_end(self):
        if self._log_view is not None:
            bar = self._log_view.verticalScrollBar()
            bar.setValue(bar.maximum())

    @Slot(str)
    def _append_log(self, text):
        if self._log_view is None:
            return
        bar = self._log_view.verticalScrollBar()
        at_end = bar.value() >= bar.maximum() - 4     # the user scrolled up: leave the view there
        self._log_view.appendPlainText(text)
        if at_end:
            bar.setValue(bar.maximum())

    def _toggle_log(self):
        self._log_open = not self._log_open
        self._log_panel.setVisible(self._log_open)
        self.btn_log.setChecked(self._log_open)
        if self._log_open:
            QTimer.singleShot(0, self._log_to_end)

    def _copy_log(self):
        QGuiApplication.clipboard().setText("\n".join(LOG.lines))
        log("Log copied to the clipboard")

    # ── Helper: shows an overlay panel and blocks until it's closed,
    # mimicking QDialog.exec() but without opening a top-level window ──
    def _run_overlay(self, overlay) -> bool:
        loop = QEventLoop()
        result = {"ok": False}

        def _on_accept():
            result["ok"] = True
            loop.quit()

        def _on_reject():
            result["ok"] = False
            loop.quit()

        overlay.accepted.connect(_on_accept)
        overlay.rejected.connect(_on_reject)
        overlay.show()
        overlay.raise_()
        loop.exec()

        overlay.hide()
        overlay.deleteLater()
        return result["ok"]

    def _clear_content(self):
        self.content.setSpacing(-1)            # the default gap of the pages; _page() sets 0
        while self.content.count():
            item = self.content.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
            elif item.layout():
                self._clear_layout(item.layout())

    def _clear_layout(self, layout):
        while layout.count():
            item = layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
            elif item.layout():
                self._clear_layout(item.layout())

    def _buttons(self, *buttons):
        """A row of buttons at the bottom of a screen, aligned left."""
        row = QHBoxLayout()
        row.setSpacing(16)
        for b in buttons:
            row.addWidget(b)
        row.addStretch()
        self.content.addLayout(row)

    def _start_call(self, fn, *args, done=None, failed=None):
        call = _Call(fn, *args)
        relay = _Relay(self, done, failed)
        self._calls.add((call, relay))
        call.done.connect(relay.on_done)
        call.failed.connect(relay.on_failed)
        call.finished.connect(lambda c=call, r=relay: self._call_over(c, r))
        call.start()
        return call

    def _call_over(self, call, relay):
        self._calls.discard((call, relay))
        relay.deleteLater()

    def _page(self):
        """The scrolling body of a page: everything but the buttons at the bottom. On a small screen
        (or with the LOG panel open) the page scrolls instead of squeezing or cutting its text."""
        self.content.setSpacing(0)   # only the explicit spacings: the default 24 px between every
        body = QVBoxLayout()         # item ate the room of the cards on a small screen
        body.setContentsMargins(0, 0, 10, 0)
        body.setSpacing(0)
        area = self._scroll(body)
        self.content.addWidget(area, 1)
        return body, area

    @staticmethod
    def _scroll(inner_layout):
        """A scroll area around a layout of cards: the cards keep their natural height and
        the page scrolls when the screen is too short for all of them."""
        inner = QWidget()
        inner.setLayout(inner_layout)
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.Shape.NoFrame)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        area.setWidget(inner)
        return area

    def _card(self, name, size, badge, badge_obj, desc, hw, selected, on_click):
        """One choice of a model page. No fixed height: the card is as tall as its text, so the
        description and the requirements line below it never overlap."""
        card = QFrame()
        card.setObjectName("model_card_selected" if selected else "model_card")
        card.setCursor(Qt.CursorShape.PointingHandCursor)
        card.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)

        card_layout = QHBoxLayout(card)
        card_layout.setContentsMargins(16, 12, 16, 12)
        card_layout.setSpacing(16)

        # left column: name + badge + size
        left_w = QWidget()
        left_w.setObjectName("card_left")
        left_w.setFixedWidth(240)
        left = QVBoxLayout(left_w)
        left.setSpacing(6)
        left.setContentsMargins(0, 0, 0, 0)
        left.addWidget(_label(name, "model_name"))
        if badge:
            badge_row = QHBoxLayout()
            badge_row.setContentsMargins(0, 0, 0, 0)
            badge_lbl = QLabel(badge)
            badge_lbl.setObjectName(badge_obj)
            badge_lbl.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
            badge_row.addWidget(badge_lbl)
            badge_row.addStretch()
            left.addLayout(badge_row)
        if size:
            left.addWidget(_label(size, "model_size"))
        left.addStretch()

        sep_v = QFrame()
        sep_v.setFrameShape(QFrame.Shape.VLine)
        sep_v.setStyleSheet(f"color: {BORDER};")
        sep_v.setFixedWidth(1)

        # right column: description, then the requirements line
        mid = QVBoxLayout()
        mid.setSpacing(8)
        mid.setContentsMargins(0, 0, 0, 0)
        mid.addWidget(_label(desc, "model_desc"))
        if hw:
            mid.addWidget(_label(f"⚙  {hw}", "model_hw"))
        mid.addStretch()

        card_layout.addWidget(left_w, 0)
        card_layout.addWidget(sep_v)
        card_layout.addLayout(mid, 1)

        card.mousePressEvent = lambda _evt: on_click()
        return card

    @staticmethod
    def _select_frames(frames, chosen):
        """Highlights the card `chosen` (a key of the dict frames), None = none."""
        for key, frame in frames.items():
            frame.setObjectName("model_card_selected" if key == chosen else "model_card")
            frame.style().unpolish(frame)
            frame.style().polish(frame)

    @staticmethod
    def _repolish(w):
        w.style().unpolish(w)
        w.style().polish(w)

    # ── sudo password (asked once, kept in memory only) ──────────
    def _ask_sudo(self, reason):
        """The user's password, checked with sudo; None when the user cancels. Asked once: the
        network page and the install use the same one."""
        if self._sudo_password is not None:
            if skm.sudo_password_ok(self._sudo_password):
                return self._sudo_password
            self._sudo_password = None
        show_err = False
        while True:
            overlay = PasswordOverlay(self.centralWidget(), reason)
            if show_err:
                overlay.show_error()
            if not self._run_overlay(overlay):
                log("Password request cancelled")
                return None
            pwd = overlay.password()          # registered as a secret: never in the log
            if pwd and skm.sudo_password_ok(pwd):
                log("Password accepted by sudo", "OK")
                self._sudo_password = pwd
                return pwd
            log("Wrong password", "WARN")
            show_err = True

    # ── Screen 0 — Internet check ─────────────────────────────
    def _check_internet(self, then, back=None):
        """Ping to 1.1.1.1; with Internet the wizard goes on with then(), without it shows the page
        to connect to a network (back = the page its "← Back" button goes to)."""
        self._after_net, self._net_back = then, back
        log(f"Checking the Internet connection (ping {PING_HOST})…")
        self._show_checking()
        self._start_call(lambda _job: internet_ok(), done=self._internet_checked,
                         failed=lambda _msg: self._internet_checked(False))

    def _show_checking(self):
        self._screen = self._show_checking
        self._clear_content()
        self.content.addWidget(_label("CHECKING THE INTERNET CONNECTION", "section"))
        self.content.addSpacing(6)
        self.content.addWidget(_label(f"Ping to {PING_HOST} (Cloudflare)…", "hint"))
        self.content.addSpacing(20)
        bar = StepBar("Waiting for an answer…")
        bar.report(None, None)
        self.content.addWidget(bar)
        self.content.addStretch()

    def _internet_checked(self, ok):
        if self._screen != self._show_checking:
            return
        if ok:
            self._lan_only = False
            self._after_net()
            return
        self._net = None
        self._net_msg = ("", "hint")
        self._show_network()
        self._net_refresh(rescan=True)

    # ── Screen 0b — no Internet: connect to a network ───────────
    def _show_network(self):
        self._screen = self._show_network
        self._clear_content()
        body, _area = self._page()
        body.addWidget(_label("NO INTERNET CONNECTION", "section"))
        body.addSpacing(6)
        body.addWidget(_label(
            f"SKAI downloads Ollama and the models from the Internet, but {PING_HOST} (Cloudflare) "
            "does not answer. Connect to a network here: it is saved in the system, so it connects "
            "by itself at the next logins and after a reboot. Without a connection, “Don't install "
            "SKAI” removes the wizard: SKAI Manager installs everything later.", "hint"))
        body.addSpacing(10)
        text, kind = self._net_msg
        self._net_lbl = _label(text, kind)
        self._net_lbl.setVisible(bool(text))
        body.addWidget(self._net_lbl)
        body.addSpacing(8)
        if self._net is not None and self._net.get("kind") in ("portal", "lan"):
            body.addWidget(self._no_internet_banner(self._net["kind"]))
            body.addSpacing(12)

        cards = QVBoxLayout()
        cards.setContentsMargins(0, 0, 8, 0)
        cards.setSpacing(8)
        st = self._net
        if st is None:
            cards.addWidget(_label("Looking for networks…", "hint"))
        elif not st["nm"]:
            cards.addWidget(_label(
                "NetworkManager is not running on this computer, so the wizard can't connect to a "
                "network. Connect in another way, then press “Check again”.", "error"))
        else:
            if st["eth"]:
                cards.addWidget(_label("CABLE", "section"))
                for eth in st["eth"]:
                    cards.addWidget(self._eth_card(eth))
                cards.addSpacing(10)
            cards.addWidget(_label("WI-FI", "section"))
            if not st["wifi_dev"]:
                cards.addWidget(_label("No Wi-Fi adapter found on this computer.", "hint"))
            elif not st["wifi_on"]:
                cards.addWidget(self._card("Wi-Fi is off", "", "OFF", "badge_none",
                                           "Click to turn Wi-Fi on and look for networks.", "",
                                           False, self._wifi_turn_on))
            else:
                if not st["wifi"]:
                    cards.addWidget(_label("No network found: press “Refresh”.", "hint"))
                for net in st["wifi"]:
                    cards.addWidget(self._wifi_card(net))
                cards.addWidget(self._card("Hidden network…", "", "OTHER", "badge_none",
                                           "A network that does not show its name: write it.", "",
                                           False, lambda: self._wifi_clicked(None)))
        cards.addStretch()
        body.addLayout(cards)
        self.content.addSpacing(14)

        row = QHBoxLayout()
        row.setSpacing(16)
        self._btn_net_check = _button("  Check again  ", "primary",
                                      lambda: self._check_internet(self._after_net, self._net_back))
        row.addWidget(self._btn_net_check)
        self._btn_net_refresh = _button("Refresh", "secondary",
                                        lambda: self._net_refresh(rescan=True, classify=False))
        row.addWidget(self._btn_net_refresh)
        if self._net_back is not None:
            row.addWidget(_button("← Back", "secondary", self._net_back))
        row.addStretch()
        row.addWidget(_button("Don't install SKAI", "secondary", self._dont_install))
        self.content.addLayout(row)
        for b in (self._btn_net_check, self._btn_net_refresh):
            b.setEnabled(not self._net_busy)

    def _no_internet_banner(self, kind):
        """Connected to a network that does not reach the Internet: says which kind it is, and offers
        the Ollama of a PC on this network, or not installing SKAI now (SKAI Manager does it later)."""
        box = QFrame()
        box.setObjectName("model_card_selected")
        lay = QVBoxLayout(box)
        lay.setContentsMargins(18, 14, 18, 14)
        lay.setSpacing(8)
        if kind == "portal":
            title = "THIS NETWORK WANTS A LOGIN IN THE BROWSER"
            text = ("You are connected, but the network (hotel, bar, university, station…) shows a "
                    "login or terms page before it lets you on the Internet. The wizard can't fill it in.")
        else:
            title = "LOCAL NETWORK WITHOUT INTERNET"
            text = ("You are connected to a network that only reaches the computers inside it: "
                    "Ollama and the models can't be downloaded from here.")
        lay.addWidget(_label(title, "section"))
        lay.addWidget(_label(
            text + "\n\nYou can still use the Ollama of another PC on this same network (nothing is "
            "downloaded here). Or press “Don't install SKAI” below: the wizard removes itself and, once "
            "you are connected to the Internet normally, SKAI Manager (launcher, guide or Alt+F9) "
            "installs everything this wizard installs.", "hint"))
        row = QHBoxLayout()
        row.setSpacing(16)
        row.addWidget(_button("  Continue on the local network  →", "primary", self._continue_lan))
        row.addStretch()
        lay.addSpacing(4)
        lay.addLayout(row)
        return box

    def _continue_lan(self):
        if self._net_busy:
            return
        log("Continue on the local network: the Ollama of another PC")
        self._lan_only = True
        self._selected_model_idx = REMOTE_IDX
        self._show_remote()

    def _back_to_network(self):
        self._show_network()
        self._net_refresh()

    def _dont_install(self):
        if self._net_busy or self._asking_close:
            return
        self._asking_close = True
        overlay = NoAiOverlay(
            self.centralWidget(), title="Don't install SKAI",
            text="Skorpion OS works without AI too: the SKAI features of the apps stay off.\n\n"
                 "With OK this wizard removes itself and does not come back. If you change your mind, "
                 "SKAI Manager does it: connect to the Internet as usual (for a network with a login "
                 "page: open the browser and log in) and open SKAI Manager, from the launcher, the "
                 "guide or with Alt+F9. It installs everything this wizard installs (Ollama, the "
                 "models, the Ollama of another PC, the SKAI apps setup).\n\n"
                 "Cancel (or Esc) goes back.",
            ok_text="  OK, remove the wizard  ")
        ok = self._run_overlay(overlay)
        self._asking_close = False
        if ok:
            log("Don't install SKAI: the wizard removes itself, SKAI Manager takes over")
            self._screen = None
            self._clear_content()
            lbl = QLabel("SKAI is not installed now: SKAI Manager can do it later. Closing...")
            lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lbl.setStyleSheet(f"font-size:16px; color:{TEXT_DIM};")
            self.content.addWidget(lbl)
            self.content.addStretch()
            QTimer.singleShot(1500, self._close_only)

    def _wifi_card(self, net):
        if net["in_use"]:
            badge, obj, desc = "CONNECTED", "badge_light", "Connected, but the Internet does not answer."
        elif net["saved"]:
            badge, obj, desc = "SAVED", "badge_balanced", "Saved in the system: connects without a password."
        elif net["open"]:
            badge, obj, desc = "OPEN", "badge_none", "Open network, no password."
        else:
            badge, obj, desc = "LOCKED", "badge_remote", "Needs the password."
        if net["security"]:
            desc += f"  ·  {net['security']}"
        return self._card(net["ssid"], f"{_signal_bars(net['signal'])}  {net['signal']}%", badge, obj,
                          desc, "", False, lambda n=net: self._wifi_clicked(n))

    def _eth_card(self, eth):
        state = eth["state"]
        if state.startswith("connected"):
            badge, obj = "CONNECTED", "badge_light"
            desc = f"Connected ({eth['con']}), but the Internet does not answer."
        elif state == "unavailable":
            badge, obj, desc = "UNPLUGGED", "badge_none", "No cable plugged in."
        else:
            badge, obj, desc = "READY", "badge_balanced", "Cable plugged in: click to connect."
        return self._card(f"Cable  {eth['dev']}", state, badge, obj, desc, "", False,
                          lambda e=eth: self._eth_clicked(e))

    def _set_net_msg(self, text, kind="hint"):
        self._net_msg = (text, kind)
        if self._screen == self._show_network:
            self._net_lbl.setObjectName(kind)
            self._repolish(self._net_lbl)
            self._net_lbl.setText(text)
            self._net_lbl.setVisible(bool(text))

    def _set_net_busy(self, busy):
        self._net_busy = busy
        if self._screen == self._show_network:
            self._btn_net_check.setEnabled(not busy)
            self._btn_net_refresh.setEnabled(not busy)

    def _net_refresh(self, rescan=False, classify=True):
        """Reads the networks again. classify=False (the Refresh button) only reads the list: the
        notice about the kind of network (login in the browser, local only) goes away until the next
        “Check again” or connection."""
        if self._net_busy:
            return
        self._set_net_busy(True)
        if rescan:
            self._set_net_msg("Looking for networks…")

        def done(st):
            self._net = st
            self._set_net_busy(False)
            if self._net_msg[0] == "Looking for networks…":
                self._net_msg = ("", "hint")
            if self._screen == self._show_network:
                self._show_network()

        self._start_call(nm_scan_kind if classify else nm_scan, rescan, done=done,
                         failed=lambda msg: (self._set_net_busy(False),
                                             self._set_net_msg(f"Could not read the networks: {msg}", "error")))

    def _wifi_clicked(self, net, error=""):
        if self._net_busy:
            return
        if net is not None and net["in_use"]:
            # already on it: no new connection, only what kind of network it is (the notice with
            # “Continue on the local network” comes back)
            log(f"{net['ssid']}: already connected, checking the kind of network again")
            self._set_net_msg(f"Already connected to {net['ssid']}, but the Internet does not answer.", "error")
            self._net_refresh(classify=True)
            return
        if net is not None and (net["open"] or (net["saved"] and not error)):
            self._nm_action(nm_wifi_connect, net["ssid"], None, False, label=net["ssid"], net=net)
            return
        overlay = WifiOverlay(self.centralWidget(), None if net is None else net["ssid"],
                              "" if net is None else net["security"], error)
        if not self._run_overlay(overlay):
            log("Wi-Fi password request cancelled")
            return
        ssid, pwd = overlay.values()                 # the password is registered as a secret
        self._nm_action(nm_wifi_connect, ssid, pwd, net is None, label=ssid,
                        net=net or {"ssid": ssid, "open": not pwd, "saved": False, "in_use": False,
                                    "security": "", "signal": 0, "hidden": True})

    def _eth_clicked(self, eth):
        if self._net_busy:
            return
        if eth["state"] == "unavailable":
            self._set_net_msg(f"No cable in {eth['dev']}: plug it in, then press “Refresh”.", "error")
            return
        if eth["state"].startswith("connected"):
            log(f"{eth['dev']}: already connected, checking the kind of network again")
            self._set_net_msg(f"{eth['dev']} is connected, but the Internet does not answer.", "error")
            self._net_refresh(classify=True)
            return
        self._nm_action(nm_device_connect, eth["dev"], label=f"the cable network {eth['dev']}")

    def _wifi_turn_on(self):
        if not self._net_busy:
            self._nm_action(nm_wifi_on, label="Wi-Fi", connect=False)

    def _nm_action(self, fn, *args, label, net=None, connect=True):
        """Runs a NetworkManager action off the UI thread (as the user; as root if NetworkManager
        refuses it to the user), then checks the Internet again."""
        self._set_net_busy(True)
        self._set_net_msg(f"Connecting to {label}…" if connect else f"Turning {label} on…")

        def done(res, sudo):
            self._set_net_busy(False)
            if not res["ok"] and res["root"]:
                log("NetworkManager wants root permissions: asking the password")
                pwd = self._ask_sudo("Root permissions are required to save the network in the system.")
                if pwd is None:
                    self._set_net_msg("Not connected: the password is needed to save the network.", "error")
                    return
                self._set_net_busy(True)
                self._start_call(fn, *args, pwd, done=lambda r: done(r, pwd), failed=failed)
                return
            if not res["ok"]:
                if net is not None and not net["open"] and res["bad_secret"]:
                    log(f"{label}: wrong password, or the network refused it", "ERR")
                    self._set_net_msg("")
                    self._wifi_clicked(dict(net, saved=False) if not net.get("hidden") else None,
                                       error="Wrong password, or the network refused it. Try again.")
                    return
                first = (res["msg"].splitlines() or ["unknown error"])[-1]
                log(f"{label}: not connected: {first}", "ERR")
                self._set_net_msg(f"Could not connect to {label}: {first}", "error")
                self._net_refresh()
                return
            if not connect:
                log(f"{label} turned on", "OK")
                self._set_net_msg("")
                self._net_refresh(rescan=True)
                return
            if res["online"]:
                log(f"Connected to {label}, Internet OK. Saved in NetworkManager.", "OK")
                self._set_net_msg(f"✓ Connected to {label}. The network is saved in the system.", "ok")
                QTimer.singleShot(1200, self._net_done)
            else:
                log(f"Connected to {label} (saved in NetworkManager), but the Internet does not answer: "
                    "local network only, or a login in the browser", "WARN")
                self._set_net_msg(f"Connected to {label}, but the Internet does not answer: the network "
                                  "may need a login in the browser, or have no Internet.", "error")
                self._net_refresh()

        def failed(msg):
            log(f"{label}: not connected: {msg}", "ERR")
            self._set_net_busy(False)
            self._set_net_msg(f"Could not connect to {label}: {msg}", "error")

        self._start_call(fn, *args, self._sudo_password, done=lambda r: done(r, self._sudo_password),
                         failed=failed)

    def _net_done(self):
        if self._screen == self._show_network:
            self._after_net()

    # ── Screen 1 — welcome ─────────────────────────────────
    def _show_welcome(self):
        self._screen = self._show_welcome
        log("Page: welcome")
        self._clear_content()

        msg = QLabel(
            "Welcome to Skorpion_OS.\n\n"
            "SKAI puts a local AI into your system: it runs on this computer,\n"
            "with no cloud and no external connections.\n\n"
            "The next pages install what SKAI needs, one choice at a time:\n"
            "  1.  Ollama, the engine that runs the AI models\n"
            "  2.  a text model, the AI the apps talk with\n"
            "  3.  secondary models (optional), e.g. search by meaning\n"
            "  4.  the SKAI apps setup (shared memory, Firefox link, settings)\n\n"
            "An Internet connection is needed. Do you want to proceed?"
        )
        msg.setWordWrap(True)
        msg.setStyleSheet(f"font-size:14px; color:{TEXT};")
        msg.setAlignment(Qt.AlignmentFlag.AlignLeft)
        self.content.addWidget(msg)
        self.content.addSpacing(40)

        row = QHBoxLayout()
        row.setSpacing(16)
        row.addWidget(_button("  Choose and install  →", "primary", self._show_model_select))
        row.addStretch()
        row.addWidget(_button("Use the OS without AI", "secondary", self._no_ai))
        self.content.addLayout(row)
        self.content.addStretch()

    # ── Screen 2 — text model ─────────────────────────────
    def _show_model_select(self):
        self._screen = self._show_model_select
        log("Page: text model")
        self._clear_content()

        body, area = self._page()
        self._model_area = area
        body.addWidget(_label("STEP 1 OF 2  ·  TEXT MODEL", "section"))
        body.addSpacing(6)
        body.addWidget(_label(
            "The model SKAI talks with in every app. Bigger models answer better but need more RAM "
            "and disk: RECOMMENDED fits most desktops, on a laptop take BALANCED or LIGHT. A light PC "
            "can also use the Ollama of a more powerful one (first card).", "hint"))
        body.addSpacing(12)

        # the cards: the remote PC first, then the Qwen 2.5 family
        cards = QVBoxLayout()
        cards.setContentsMargins(0, 0, 8, 0)
        cards.setSpacing(8)
        self._model_card_frames = {}
        order = [REMOTE_IDX] + list(range(len(MODELS)))
        for idx in order:
            if idx == REMOTE_IDX:
                _tag, name, size, badge, desc, hw = REMOTE_CARD
                badge_obj = "badge_remote"
            else:
                _tag, name, size, badge, desc, hw = MODELS[idx]
                badge_obj = BADGE_IDS[idx]
            card = self._card(name, size, badge, badge_obj, desc, hw,
                              idx == self._selected_model_idx, lambda i=idx: self._select_model(i))
            cards.addWidget(card)
            self._model_card_frames[idx] = card
        cards.addStretch()
        body.addLayout(cards)
        body.addSpacing(20)
        # the chosen card comes into view while the page gets its size (14B is below the fold on
        # small screens); later changes (the versions appearing) do not move the page back to it
        self._page_shown = time.time()
        area.verticalScrollBar().rangeChanged.connect(lambda _lo, _hi, a=area: self._chosen_in_view(a))

        body.addStretch()
        # a model of the Ollama library by name: under the cards, out of the scrolling part, so it is
        # always in view and nobody thinks the cards are the only choice. The suggestion list under
        # the field is the only list: Enter (or a click on a suggestion) checks the name and goes on.
        self.content.addSpacing(12)
        self.content.addWidget(_label("OR INSTALL A MODEL BY NAME", "section"))
        self.content.addSpacing(4)
        self.content.addWidget(_label(
            "Not only the cards above: any model of the Ollama library (ollama.com/library), e.g. "
            "llama3.2, mistral, gemma3. Suggestions open while you type; a model with more versions "
            "shows them under the field (1b, 3b, 8b…).", "hint"))
        self.content.addSpacing(6)
        self._search_edit = QLineEdit(self._search_text)
        self._search_edit.setPlaceholderText("Model name…  (Enter to choose it)")
        self._search_edit.textEdited.connect(self._search_edited)
        self._search_edit.returnPressed.connect(self._enter_pressed)
        self._suggest = skm.ModelCompleter(self._search_edit)
        self._suggest.picked.connect(self._suggestion_picked)
        self.content.addWidget(self._search_edit)
        self.content.addSpacing(4)
        self._custom_lbl = _label("", "ok")
        self.content.addWidget(self._custom_lbl)
        # the versions of the chosen model, one button each (as in Skorpion OS 4.0)
        self._version_box = QWidget()
        vl = QVBoxLayout(self._version_box)
        vl.setContentsMargins(0, 0, 0, 0)
        vl.setSpacing(6)
        self._version_title = _label("", "hint")
        vl.addWidget(self._version_title)
        self._version_row = QHBoxLayout()
        self._version_row.setSpacing(6)
        vl.addLayout(self._version_row)
        self._version_box.hide()
        self.content.addWidget(self._version_box)
        self.content.addSpacing(14)

        self._btn_confirm_model = _button("  Continue  →", "primary", self._model_chosen)
        self._buttons(self._btn_confirm_model, _button("← Back", "secondary", self._show_welcome))

        self._show_custom()
        if self._versions_for:                  # a theme switch redraws the page: keep them
            self._show_versions(*self._versions_for)

    def _chosen_in_view(self, area):
        if time.time() - self._page_shown > 1.0:
            return
        frame = self._model_card_frames.get(self._selected_model_idx)
        if frame is not None:
            area.ensureWidgetVisible(frame, 0, 8)

    def _select_model(self, idx: int):
        """Updates the highlighted card and the chosen model index."""
        self._selected_model_idx = idx
        self._select_frames(self._model_card_frames, idx)
        self._show_custom()

    def _show_custom(self):
        if self._selected_model_idx == CUSTOM_IDX and self._custom:
            size = skm.human_size(self._custom["size"]) if self._custom["size"] else "unknown size"
            self._custom_lbl.setText(f"✓ Chosen: {self._custom['tag']}  ({size})")
        else:
            self._custom_lbl.setText("")
        self._btn_confirm_model.setEnabled(self._selected_model_idx != CUSTOM_IDX or bool(self._custom))

    def _model_chosen(self):
        log("Text model chosen: " + ("the Ollama of another PC" if self._selected_model_idx == REMOTE_IDX
                                     else self._text_model()[0]))
        if self._selected_model_idx == REMOTE_IDX:
            self._show_remote()
        else:
            self._remote = None
            self._show_secondary()

    # ── by name: suggestions, Enter, choice ──
    def _search_edited(self, text):
        """Keeps what the user writes (for a theme switch) and says so when the list of models
        can't be shown (no Internet)."""
        self._search_text = text
        self._versions_for = None
        self._version_box.hide()
        QTimer.singleShot(0, self._check_list)   # after the suggestion list has had its turn

    def _check_list(self):
        if self._screen != self._show_model_select:
            return
        text = self._search_edit.text().strip()
        job = skm.ModelCompleter._job
        if text and skm.ModelCompleter.index is None:
            if job is not None and job.isRunning():
                QTimer.singleShot(500, self._check_list)   # still downloading the list
                return
            self._custom_failed("No Internet connection: the list of models can't be shown. "
                                "Check the connection and try again.")
        elif self._custom_lbl.objectName() == "error":
            self._show_custom()                  # the list works again: no stale message

    def _suggestion_picked(self, name):
        """A click on a suggestion: the same as Enter."""
        self._search_text = name
        self._enter_pressed()

    def _enter_pressed(self):
        tag = self._search_edit.text().strip()
        if tag:
            self._search_text = tag
            versions = skm.library_versions(tag)
            if len(versions) > 1:      # more than one version: the user clicks the one to install
                log(f"Versions of {tag}: {', '.join(versions)}")
                self._show_versions(tag, versions)
                return
            self._choose_custom(tag)

    def _show_versions(self, name, versions):
        self._versions_for = (name, versions)
        self._clear_layout(self._version_row)
        self._version_title.setText(
            f"Versions of {name}: the number is the size in billions of parameters (bigger = better "
            "answers, but more RAM and disk). Click the one to install.")
        for size in versions:
            tag = f"{name}:{size}"
            b = _button(size, "variant", lambda _=False, t=tag: self._version_clicked(t))
            b.setToolTip(f"Install {tag}")
            self._version_row.addWidget(b)
        self._version_row.addStretch()
        self._version_box.show()

    def _version_clicked(self, tag):
        log(f"Version chosen: {tag}")
        self._search_text = tag
        self._search_edit.setText(tag)
        self._choose_custom(tag)

    def _choose_custom(self, tag):
        """Checks on ollama.com that `tag` can be downloaded; if so it becomes the chosen text model
        and the wizard goes to the next step, otherwise it says why."""
        if not re.fullmatch(r"[\w.\-/]+(:[\w.\-]+)?", tag):
            self._custom_failed(f"Model not found: “{tag}” is not a model name.")
            return
        if "cloud" in skm.full_name(tag).rsplit(":", 1)[-1].lower():
            self._custom_failed(f"{tag} is a cloud model: it does not run on this computer, so SKAI can't use it.")
            return
        if skm.model_kind({"name": tag}) == "embedding":
            self._custom_failed(f"{tag} is an embedding model: it can't chat, so it can't be the text model.")
            return
        self._custom_lbl.setObjectName("hint")
        self._repolish(self._custom_lbl)
        self._custom_lbl.setText(f"Looking up {tag} on ollama.com…")
        self._custom_req = tag       # only the last choice counts (two quick clicks on the versions)

        def work(_job, t):
            try:
                return skm.manifest_size(t)
            except skm.requests.RequestException:
                return "offline", None

        def done(res, t=tag):
            if t != self._custom_req:
                log(f"Check of {t} ignored: {self._custom_req} was chosen after it")
                return
            exists, size = res
            if exists == "offline":
                self._custom_failed("No Internet connection: ollama.com can't be reached, so the model "
                                    "can't be checked. Check the connection and try again.")
                return
            if exists is False:
                self._custom_failed(f"Model not found: Ollama has no downloadable model called “{t}”.")
                return
            self._custom = {"tag": skm.short_name(skm.full_name(t)), "size": size}
            if self._screen == self._show_model_select:
                self._custom_lbl.setObjectName("ok")
                self._repolish(self._custom_lbl)
                self._select_model(CUSTOM_IDX)
                QTimer.singleShot(600, self._go_on_with_custom)   # a moment to read "✓ Chosen"

        self._start_call(work, tag, done=done,
                         failed=lambda msg, t=tag: t == self._custom_req
                         and self._custom_failed(f"Could not check {t}: {msg}"))

    def _go_on_with_custom(self):
        last = skm.short_name(skm.full_name(self._custom_req or ""))
        if self._screen == self._show_model_select and self._selected_model_idx == CUSTOM_IDX \
                and self._custom and self._custom["tag"] == last:   # not if another one was clicked since
            self._model_chosen()

    def _custom_failed(self, msg):
        if self._screen != self._show_model_select:
            return
        self._custom_lbl.setObjectName("error")
        self._repolish(self._custom_lbl)
        self._custom_lbl.setText(msg)

    def _text_model(self):
        """(tag, name, size text, size in bytes, tier index or None) of the chosen text model."""
        if self._selected_model_idx == CUSTOM_IDX and self._custom:
            size = self._custom["size"]
            return (self._custom["tag"], self._custom["tag"],
                    skm.human_size(size) if size else "unknown size", size, None)
        tag, name, size, *_ = MODELS[self._selected_model_idx]
        return tag, name, size, _approx_bytes(size), self._selected_model_idx

    # ── Screen 2b — remote PC ─────────────────────────────────
    def _show_remote(self):
        self._screen = self._show_remote
        log("Page: Ollama of another PC")
        self._clear_content()

        self.content.addWidget(_label("LOCAL NETWORK  ·  THE OLLAMA OF ANOTHER PC" if self._lan_only
                                      else "STEP 1 OF 2  ·  THE OLLAMA OF ANOTHER PC", "section"))
        self.content.addSpacing(12)
        self.content.addWidget(_label(
            "Write the address of the computer that runs Ollama (IP or name, port 11434 if you "
            "do not write one) and press TEST. Nothing is downloaded on this computer: every SKAI "
            "app keeps talking to localhost:11434 and the other PC does the work.\n\n"
            "On the other PC Ollama must listen on the network (OLLAMA_HOST=0.0.0.0) and have "
            "the models already downloaded.", "hint"))
        self.content.addSpacing(20)

        row = QHBoxLayout()
        self._remote_edit = QLineEdit(self._remote_text)
        self._remote_edit.setPlaceholderText("e.g. 192.168.1.20  or  workstation.lan:11434")
        self._remote_edit.textEdited.connect(self._remote_edited)
        self._remote_edit.returnPressed.connect(self._test_remote)
        row.addWidget(self._remote_edit, 1)
        self._btn_test = _button("TEST", "secondary", self._test_remote)
        row.addWidget(self._btn_test)
        self.content.addLayout(row)
        self.content.addSpacing(10)

        self._remote_result = _label("", "hint")
        self.content.addWidget(self._remote_result)
        self.content.addSpacing(30)

        self._btn_connect = _button("  Continue  →", "primary", self._remote_chosen)
        self._buttons(self._btn_connect, _button(
            "← Back", "secondary", self._back_to_network if self._lan_only else self._show_model_select))
        self.content.addStretch()

        if self._remote_ok:
            self._show_remote_ok(self._remote_ok[2])
        self._btn_connect.setEnabled(self._remote_ok is not None)
        self._remote_edit.setFocus()

    def _remote_chosen(self):
        log(f"Remote Ollama chosen: {self._remote_ok[0]}:{self._remote_ok[1]}")
        self._remote = self._remote_ok[:2]
        self._show_confirm()

    def _remote_edited(self, text):
        self._remote_text = text
        self._remote_ok = None           # a new address must be tested again
        self._btn_connect.setEnabled(False)
        self._remote_result.setText("")

    def _test_remote(self):
        try:
            host, port = skm.parse_endpoint(self._remote_edit.text())
        except ValueError as e:
            self._remote_result.setObjectName("error")
            self._remote_result.setText(str(e))
            self._repolish(self._remote_result)
            return
        self._btn_test.setEnabled(False)
        self._remote_result.setObjectName("hint")
        self._remote_result.setText(f"Contacting {host}:{port}…")
        self._repolish(self._remote_result)
        self._start_call(skm.job_test_remote, host, port,
                         done=lambda res: self._remote_tested(host, port, res),
                         failed=self._remote_failed)

    def _remote_tested(self, host, port, res):
        if self._screen != self._show_remote:
            return
        self._btn_test.setEnabled(True)
        if not res["models"]:
            self._remote_failed(f"{host}:{port} runs Ollama {res['version']}, but has no model. "
                                "Download one there first (ollama pull …).")
            return
        self._remote_ok = (host, port, res)
        self._show_remote_ok(res)
        self._btn_connect.setEnabled(True)

    def _show_remote_ok(self, res):
        best = skm.best_model(res["models"])
        self._remote_result.setObjectName("ok")
        self._remote_result.setText(
            f"✓ Ollama {res['version']}, {len(res['models'])} model(s). "
            f"Automatic model: {best['name'] if best else 'none (only embedding models)'} "
            "(the most parameters); SKAI Manager can give each app another one.")
        self._repolish(self._remote_result)

    def _remote_failed(self, msg):
        if self._screen != self._show_remote:
            return
        self._btn_test.setEnabled(True)
        self._remote_ok = None
        self._btn_connect.setEnabled(False)
        self._remote_result.setObjectName("error")
        self._remote_result.setText(msg)
        self._repolish(self._remote_result)

    # ── Screen 3 — secondary models ─────────────────────────────
    def _show_secondary(self):
        self._screen = self._show_secondary
        log("Page: secondary models")
        self._clear_content()

        body, _area = self._page()
        body.addWidget(_label("STEP 2 OF 2  ·  SECONDARY MODELS", "section"))
        body.addSpacing(6)
        body.addWidget(_label(
            "Extra models that some SKAI features use besides the text model. They are optional: "
            "choose one per kind, or skip it. SKAI Manager can add or remove them later.", "hint"))
        body.addSpacing(12)

        tier = self._text_model()[4]          # the embedding of the same tier is preselected
        cards = QVBoxLayout()
        cards.setContentsMargins(0, 0, 8, 0)
        cards.setSpacing(8)
        self._secondary_frames = {}
        for kind in SECONDARY:
            key = kind["key"]
            if key not in self._secondary:   # preselect the one of the text model's tier
                self._secondary[key] = kind["default"](tier) if "default" in kind else \
                    tier if tier is not None and tier < len(kind["choices"]) \
                    else min(_DEFAULT_MODEL_IDX, len(kind["choices"]) - 1)
            cards.addWidget(_label(kind["title"], "section"))
            cards.addWidget(_label(kind["desc"], "hint"))
            cards.addSpacing(4)
            frames = {}
            none_name, none_desc = kind["none"]
            frames[None] = self._card(none_name, "", "SKIP", "badge_none", none_desc, "",
                                      self._secondary[key] is None,
                                      lambda k=key: self._select_secondary(k, None))
            cards.addWidget(frames[None])
            for i, (_tag, name, size, badge, desc, hint) in enumerate(kind["choices"]):
                frames[i] = self._card(name, size, badge,
                                       skm.BADGE_IDS[skm.TIERS.index(badge)] if badge in skm.TIERS else "badge_none",
                                       desc, hint, self._secondary[key] == i,
                                       lambda k=key, n=i: self._select_secondary(k, n))
                cards.addWidget(frames[i])
            self._secondary_frames[key] = frames
            cards.addSpacing(12)
        cards.addStretch()
        body.addLayout(cards)
        self.content.addSpacing(14)

        self._buttons(_button("  Continue  →", "primary", self._show_confirm),
                      _button("← Back", "secondary", self._show_model_select))

    def _select_secondary(self, key, idx):
        self._secondary[key] = idx
        self._select_frames(self._secondary_frames[key], idx)

    def _secondary_tags(self):
        """[(tag, name, size text, install step)] of the chosen secondary models."""
        out = []
        for kind in SECONDARY:
            idx = self._secondary.get(kind["key"])
            if idx is not None:
                tag, name, size, *_ = kind["choices"][idx]
                out.append((tag, name, size, kind["step"]))
        return out

    # ── Screen 4 — summary ─────────────────────────────────
    def _show_confirm(self):
        self._screen = self._show_confirm
        log("Page: summary" + ("" if self._remote else
                               f" (secondary: {', '.join(t for t, *_ in self._secondary_tags()) or 'none'})"))
        self._clear_content()
        self.content.addWidget(_label("READY TO INSTALL", "section"))
        self.content.addSpacing(12)

        if self._remote:
            host, port = self._remote
            lines = ["This computer will use the Ollama of another PC:",
                     f"  •  link to {host}:{port}  (nothing is downloaded here)",
                     "  •  SKAI apps setup: SKAI_ Memory access, Firefox memory link, settings"]
            back = self._show_remote
            enough = True
        else:
            _tag, name, size, size_b, tier = self._text_model()
            lines = ["You are about to install:",
                     "  •  Ollama  (the engine, about 1-2 GB)",
                     f"  •  text model  {name}  ({size})"]
            need = OLLAMA_BYTES + (size_b or 0)
            for _t, sname, ssize, _step in self._secondary_tags():
                lines.append(f"  •  secondary model  {sname}  ({ssize})")
                need += _approx_bytes(ssize) or 0
            lines.append("  •  SKAI apps setup: SKAI_ Memory access, Firefox memory link, settings")
            if tier is not None:
                lines += ["", "Recommended hardware for the text model:", f"  {MODELS[tier][5]}"]
            free = skm.free_space()
            enough = free is None or need * 1.05 <= free
            if free is not None:
                lines += ["", f"Disk space needed: about {skm.human_size(need)}  ·  free: {skm.human_size(free)}"]
            back = self._show_secondary
        lines += ["", "Only the local network is needed: the other PC must stay reachable." if self._remote
                  else "An Internet connection is required. The process may take several minutes."]
        lbl = QLabel("\n".join(lines))
        lbl.setWordWrap(True)
        lbl.setStyleSheet(f"font-size:14px; color:{TEXT};")
        self.content.addWidget(lbl)
        if not enough:
            self.content.addSpacing(12)
            self.content.addWidget(_label("Not enough free disk space: go back and choose a smaller "
                                          "model.", "error"))
        self.content.addSpacing(40)

        btn_start = _button("  Start installation  ", "primary", self._start_install)
        btn_start.setEnabled(enough)
        self._buttons(btn_start, _button("← Back", "secondary", back))
        self.content.addStretch()

    # ── Screen 5 — installation ─────────────────────────────────
    def _start_install(self):
        if self._remote:
            self._install_now()          # the other PC is on the local network: no Internet needed
        else:
            # the connection may have dropped while the user was choosing
            self._check_internet(self._install_now, back=self._show_confirm)

    def _install_now(self):
        remote = self._remote
        # ── ask for password before building the screen ─────
        password = self._ask_sudo("Root permissions are required to set up SKAI." if remote
                                  else "Root permissions are required to install Ollama.")
        if password is None:
            self._show_confirm()
            return

        self._clear_content()
        self._screen = None              # the install screen cannot be redrawn

        if remote:
            plan = [("remote", tuple(remote))]
            titles = [f"Remote PC  {remote[0]}:{remote[1]}"]
        else:
            tag = self._text_model()[0]
            plan = [("ollama", None), ("model", tag)]
            titles = ["Ollama", f"Text model  {tag}"]
            for stag, _n, _s, step in self._secondary_tags():
                plan.append((step, stag))
                titles.append(f"Secondary model  {stag}")
        plan.append(("apps", None))
        titles.append("SKAI apps")

        self._bars = []
        for title in titles:
            self.content.addWidget(_label(title, "section"))
            self.content.addSpacing(4)
            bar = StepBar("Waiting…")
            self.content.addWidget(bar)
            self.content.addSpacing(20)
            self._bars.append(bar)
        self.content.addStretch()

        # ── Thread ──
        self.btn_theme.setEnabled(False)
        self._thread = QThread()
        self._worker = SetupWorker(password, plan)
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        self._worker.progress.connect(self._step_progress)
        self._worker.step_done.connect(self._step_done)
        self._worker.finished.connect(self._on_finish)
        log("Installation plan: " + ", ".join(f"{k}{f' {a}' if a else ''}" for k, a in plan), "STEP")
        self._thread.start()

    @Slot(int, object, str)
    def _step_progress(self, i, pct, text):
        self._bars[i].report(pct, text)

    @Slot(int, bool, str)
    def _step_done(self, i, ok, text):
        if ok:
            self._bars[i].mark_done(text)
        else:
            self._bars[i].mark_error(text)

    @Slot(bool, str)
    def _on_finish(self, success: bool, msg: str):
        self._thread.quit()
        self._thread.wait()
        self.btn_theme.setEnabled(True)
        self._follow_theme(load_theme(), redraw=False)  # switched elsewhere during the install
        self._relogin = self._worker.relogin
        self._chat_model = self._worker.chat_model
        self._notes = self._worker.notes
        # a moment to see the last bar turn green, then the last page
        QTimer.singleShot(800, lambda: self._show_finish(
            success, "Setup completed successfully!" if success else f"Setup failed.\n\n{msg}"))

    def _show_finish(self, success: bool, msg: str):
        self._finished = True
        log(("Page: setup completed" if success else f"Page: setup failed: {msg}"), "OK" if success else "ERR")
        self._screen = lambda: self._show_finish(success, msg)
        self._clear_content()
        self.content.addStretch()

        icon = "✓" if success else "✗"
        color = GREEN if success else RED
        lbl_icon = QLabel(icon)
        lbl_icon.setStyleSheet(f"font-size:64px; color:{color};")
        lbl_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.content.addWidget(lbl_icon)

        lbl_msg = _label(msg)
        lbl_msg.setStyleSheet(f"font-size:16px; color:{TEXT}; margin-top:16px;")
        lbl_msg.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl_msg.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.content.addWidget(lbl_msg)

        notes = []
        if success and self._remote:
            notes.append(f"SKAI uses the Ollama of {self._remote[0]}:{self._remote[1]} "
                         "(SKAI Manager → REMOTE PC).")
        if success and self._chat_model:
            notes.append(f"The SKAI apps use {self._chat_model}.")
        notes += self._notes
        if success and self._relogin:
            notes.append("Log out and log back in: then the SKAI apps can write their shared memory.")
        notes.append("SKAI Manager (in the launcher, in the guide, or Alt+F9) installs, changes "
                     "and removes all of this later.")
        for text in notes:
            note = _label(text)
            note.setStyleSheet(f"font-size:12px; color:{TEXT_DIM}; margin-top:8px;")
            note.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.content.addWidget(note)

        self.content.addSpacing(40)
        btn_row = QHBoxLayout()
        btn_row.addStretch()
        btn_row.addWidget(_button("  Close  ", "primary", self._close_only))
        btn_row.addStretch()
        self.content.addLayout(btn_row)
        self.content.addStretch()

        self.lbl_status.setText("Setup completed." if success else "Setup failed.")

    # ── Use the OS without AI ──
    def _no_ai(self):
        if self._run_overlay(NoAiOverlay(self.centralWidget())):
            log("Use the OS without AI: the wizard closes for good")
            self._skip_and_exit()

    def _skip_and_exit(self):
        self._screen = None
        self._clear_content()
        lbl = QLabel("Skorpion OS without AI. Closing...")
        lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl.setStyleSheet(f"font-size:16px; color:{TEXT_DIM};")
        self.content.addWidget(lbl)
        self.content.addStretch()
        QTimer.singleShot(1500, self._close_only)

    # ── Close: deletes the wizard script, nothing else ──────────────────
    def _close_only(self):
        """Closes the wizard and deletes the script."""
        log("Wizard closed")
        self._closing = True
        self._delete_self()
        QApplication.quit()

    def closeEvent(self, event):
        """Closing the window (Alt+F4, the window manager) never leaves the wizard for the next login:
        during the install it is refused, after it the wizard closes as with its Close button,
        otherwise it asks the same as “Don't install SKAI”."""
        if self._closing:
            event.accept()
            return
        event.ignore()
        if self._busy():
            log("Close refused: the installation is running", "WARN")
        elif self._finished:
            self._close_only()
        else:
            log("Window closed by the window manager: asking “Don't install SKAI”")
            QTimer.singleShot(0, self._dont_install)

    # ── Auto-delete of the script (+ svr_setup.py) ────────────────
    def _delete_self(self):
        """Deletes wizard.py, together with svr_setup.py if an older
        release left it next to the wizard."""
        _remove_svr_setup()
        try:
            os.remove(os.path.abspath(__file__))
        except Exception:
            pass

    def _busy(self) -> bool:
        return hasattr(self, '_thread') and self._thread.isRunning()

    def _toggle_theme(self):
        if self._busy():
            return
        save_theme("light" if THEME == "dark" else "dark")
        self._follow_theme(load_theme())

    def _follow_theme(self, theme, redraw=True):
        """Shows the wizard in `theme` (also when another SKAI app switched it). A screen with a
        running install cannot be redrawn: then the new theme comes with the next screen."""
        if theme == THEME or self._busy():
            return
        set_theme(theme)
        apply_palette(QApplication.instance())
        self.setStyleSheet(STYLESHEET)
        screen = self._screen
        self._build_ui()  # new widgets pick up the new colours
        if redraw and screen:
            screen()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_L and event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self._toggle_log()         # also during the install: that is when the log matters most
            return
        if self._busy():
            return
        if event.key() == Qt.Key.Key_T and event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self._toggle_theme()
            return
        super().keyPressEvent(event)


# ──────────────────────────── MAIN ──────────────────────────────
def is_live_session() -> bool:
    return getpass.getuser() == "user"


def already_setup() -> bool:
    """SKAI is already set up: this computer uses another PC's Ollama, or the local Ollama has a
    text model (any chat model, also one installed by name)."""
    if skm.load_remote().get("connected"):
        return True
    if shutil.which("ollama") is None:
        return False
    try:
        result = subprocess.run(
            ["ollama", "list"],
            capture_output=True, text=True, timeout=10
        )
        names = [line.split()[0] for line in result.stdout.splitlines()[1:] if line.strip()]
        return any(skm.model_kind({"name": n}) == "chat" for n in names)
    except Exception:
        return False


def _remove_svr_setup():
    """Deletes svr_setup.py from wizard.py's folder, if present."""
    try:
        server_path = os.path.join(
            os.path.dirname(os.path.abspath(__file__)), "svr_setup.py"
        )
        if os.path.isfile(server_path):
            os.remove(server_path)
    except Exception:
        pass


def _silent_self_delete():
    """Deletes wizard.py, together with svr_setup.py if present."""
    _remove_svr_setup()
    try:
        os.remove(os.path.abspath(__file__))
    except Exception:
        pass


def main():
    if is_live_session():
        time.sleep(4)
        sys.exit(0)

    if already_setup():
        _silent_self_delete()
        sys.exit(0)

    if os.environ.get("SKAI_DETACHED") != "1":
        env = os.environ.copy()
        env["SKAI_DETACHED"] = "1"
        subprocess.Popen(
            [sys.executable, os.path.abspath(__file__)],
            start_new_session=True,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        sys.exit(0)

    app = QApplication(sys.argv)
    app.setApplicationName("SKAI Setup")
    QGuiApplication.setDesktopFileName("skorpion-wizard")  # Wayland app_id
    apply_palette(app)
    LOG.open_file()
    skm.install_log_hooks()

    win = SkaiSetupWindow()  # noqa: F841  (kept alive until the app quits)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
