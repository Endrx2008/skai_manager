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
import shutil
import subprocess
import time

from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QLabel, QPushButton, QProgressBar, QFrame, QLineEdit, QDialogButtonBox,
    QScrollArea, QSizePolicy
)
from PySide6.QtCore import Qt, Signal, Slot, QObject, QThread, QEventLoop, QTimer
from PySide6.QtGui import QColor, QPalette, QGuiApplication, QKeySequence, QShortcut


# ─────────────────────────── COLORS ────────────────────────────
# The Skorpion palettes and the theme file shared with the launcher live in skcommon.py, next to this file.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from skcommon import PALETTES as _SK_PALETTES, load_theme, save_theme, watch_theme  # noqa: E402  pylint: disable=wrong-import-position
# The models, texts and install jobs are SKAI Manager's: the wizard installs exactly what it installs.
import skai_manager as skm  # noqa: E402  pylint: disable=wrong-import-position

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
MODELS = skm.MODELS
BADGE_IDS = skm.BADGE_IDS          # one colour per tier: LIGHT, BALANCED, RECOMMENDED, ADVANCED, MAXIMUM

# tag of the currently selected model (default: 14b, RECOMMENDED)
_DEFAULT_MODEL_IDX = 2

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
        badge = MODELS[i][3] if i < len(MODELS) else ""
        out.append((tag, name, size, badge, desc.strip(), f"Goes with the {MODELS[i][3]} text model"
                    if i < len(MODELS) else ""))
    return out


# Secondary models: extra models some SKAI features use. One section per kind; for now only the
# embedding models (more kinds, e.g. image recognition, can be added here as new entries).
# "none" is the text of the card that skips the kind.
SECONDARY = [
    {
        "key": "embedding",
        "title": "EMBEDDING  ·  SEARCH BY MEANING",
        "desc": ("Lets SKAI search your notes by meaning, not only by their words (sk_notes: \"meeting\" "
                 "also finds \"appointment\"). It can't chat. Take the one of the same tier as your "
                 "text model; it is preselected."),
        "none": ("No embedding model",
                 "Skip it: sk_notes then searches by words only. SKAI Manager can add one later."),
        "choices": _embed_choices(),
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
        return self.pwd_input.text()

    def show_error(self):
        self.lbl_error.show()
        self.pwd_input.clear()
        self.pwd_input.setFocus()


# ─────────────────────── NO-AI OVERLAY ───────────────────────────
class NoAiOverlay(_OverlayBase):
    """Explains what 'Use the OS without AI' means before the wizard closes for good."""

    def __init__(self, parent):
        super().__init__(parent, panel_width=560)
        title = QLabel("Skorpion OS without AI")
        title.setStyleSheet(f"font-size: 15px; font-weight: bold; color: {ACCENT};")
        self.panel_layout.addWidget(title)
        text = QLabel(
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
        ok = QPushButton("  OK, close the wizard  ")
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

    def report(self, pct, text):
        self.worker.progress.emit(self.step, pct, text or "")


class SetupWorker(QObject):
    """Installs the plan chosen in the wizard, one step after the other, with SKAI Manager's jobs.

    plan: [(kind, arg)] with kind 'ollama', 'remote' (arg (host, port)), 'model' (arg tag),
    'secondary' (arg tag) or 'apps'. 'ollama', 'remote' and 'model' stop the setup when they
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
            try:
                text = getattr(self, f"_do_{kind}")(job, arg)
                self.step_done.emit(i, True, text)
            except Exception as e:
                msg = str(e) or e.__class__.__name__
                self.step_done.emit(i, False, msg.splitlines()[0][:120])
                if kind in self.FATAL:
                    self.finished.emit(False, msg)
                    return
                self.notes.append(f"{arg or kind}: {msg.splitlines()[0]} (SKAI Manager can retry it).")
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
def _label(text, obj=None, wrap=True):
    lbl = QLabel(text)
    if obj:
        lbl.setObjectName(obj)
    lbl.setWordWrap(wrap)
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
        self._screen = None
        self._remote_text = ""         # what the user wrote on the remote PC page
        self._remote_ok = None         # (host, port, test result) of the last good TEST
        self._remote = None            # (host, port) the install links to, None = local Ollama
        self._secondary = {}           # secondary key -> index in its choices, None = none
        self._relogin = False          # the user joined the group 'skai': log out and back in
        self._chat_model = ""          # the model the SKAI apps will use
        self._notes = []               # what did not work, from the install
        self._calls = set()            # running _Call threads (kept alive until they finish)
        self._build_ui()
        self._show_welcome()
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

        # every screen ends with a stretch (or a scroll area that takes the room)
        self.content = QVBoxLayout()
        root.addLayout(self.content, 1)

        self.lbl_status = QLabel("")
        self.lbl_status.setObjectName("status")
        self.lbl_status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        root.addWidget(self.lbl_status)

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

    # ── Screen 1 — welcome ─────────────────────────────────
    def _show_welcome(self):
        self._screen = self._show_welcome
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
        row.addWidget(_button("Next time  (no internet right now)", "secondary", QApplication.quit))
        row.addWidget(_button("Use the OS without AI", "secondary", self._no_ai))
        self.content.addLayout(row)
        self.content.addStretch()

    # ── Screen 2 — text model ─────────────────────────────
    def _show_model_select(self):
        self._screen = self._show_model_select
        self._clear_content()

        self.content.addWidget(_label("STEP 1 OF 2  ·  TEXT MODEL", "section"))
        self.content.addSpacing(6)
        self.content.addWidget(_label(
            "The model SKAI talks with in every app. Bigger models answer better but need more RAM "
            "and disk: RECOMMENDED fits most desktops, on a laptop take BALANCED or LIGHT. A light PC "
            "can also use the Ollama of a more powerful one (first card).", "hint"))
        self.content.addSpacing(12)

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
        area = self._scroll(cards)
        self.content.addWidget(area, 1)
        self.content.addSpacing(14)
        # the chosen card stays in view when the page gets its size or the area changes height
        # (14B is below the fold on small screens)
        area.verticalScrollBar().rangeChanged.connect(lambda _lo, _hi, a=area: self._chosen_in_view(a))

        # a model of the Ollama library by name (always shown). The suggestion list under the field
        # is the only list: Enter (or a click on a suggestion) checks the name and goes on.
        self.content.addWidget(_label("OR INSTALL A MODEL BY NAME", "section"))
        self.content.addSpacing(4)
        self.content.addWidget(_label(
            "Any model of the Ollama library (ollama.com/library), e.g. llama3.2, mistral, gemma3, "
            "phi4, or an exact name such as qwen2.5:7b (write ':' to see the versions). A list of "
            "matching models opens while you type: pick one with the arrows or the mouse, then Enter "
            "chooses it and goes to the next step.", "hint"))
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
        self.content.addSpacing(14)

        self._btn_confirm_model = _button("  Continue  →", "primary", self._model_chosen)
        self._buttons(self._btn_confirm_model, _button("← Back", "secondary", self._show_welcome))

        self._show_custom()

    def _chosen_in_view(self, area):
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
                                "Check the connection, or use “Next time” on the first page.")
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

        def work(_job, t):
            try:
                return skm.manifest_size(t)
            except skm.requests.RequestException:
                return "offline", None

        def done(res, t=tag):
            exists, size = res
            if exists == "offline":
                self._custom_failed("No Internet connection: ollama.com can't be reached, so the model "
                                    "can't be checked. Check the connection, or use “Next time” on the "
                                    "first page.")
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
                         failed=lambda msg: self._custom_failed(f"Could not check {tag}: {msg}"))

    def _go_on_with_custom(self):
        if self._screen == self._show_model_select and self._selected_model_idx == CUSTOM_IDX:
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
        self._clear_content()

        self.content.addWidget(_label("STEP 1 OF 2  ·  THE OLLAMA OF ANOTHER PC", "section"))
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
        self._buttons(self._btn_connect, _button("← Back", "secondary", self._show_model_select))
        self.content.addStretch()

        if self._remote_ok:
            self._show_remote_ok(self._remote_ok[2])
        self._btn_connect.setEnabled(self._remote_ok is not None)
        self._remote_edit.setFocus()

    def _remote_chosen(self):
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
        self._clear_content()

        self.content.addWidget(_label("STEP 2 OF 2  ·  SECONDARY MODELS", "section"))
        self.content.addSpacing(6)
        self.content.addWidget(_label(
            "Extra models that some SKAI features use besides the text model. They are optional: "
            "choose one per kind, or skip it. SKAI Manager can add or remove them later.", "hint"))
        self.content.addSpacing(12)

        tier = self._text_model()[4]
        cards = QVBoxLayout()
        cards.setContentsMargins(0, 0, 8, 0)
        cards.setSpacing(8)
        self._secondary_frames = {}
        for kind in SECONDARY:
            key = kind["key"]
            if key not in self._secondary:   # preselect the one of the text model's tier
                self._secondary[key] = tier if tier is not None and tier < len(kind["choices"]) \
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
                frames[i] = self._card(name, size, badge, BADGE_IDS[i] if i < len(BADGE_IDS) else "badge_none",
                                       desc, hint, self._secondary[key] == i,
                                       lambda k=key, n=i: self._select_secondary(k, n))
                cards.addWidget(frames[i])
            self._secondary_frames[key] = frames
            cards.addSpacing(12)
        cards.addStretch()
        self.content.addWidget(self._scroll(cards), 1)
        self.content.addSpacing(14)

        self._buttons(_button("  Continue  →", "primary", self._show_confirm),
                      _button("← Back", "secondary", self._show_model_select))

    def _select_secondary(self, key, idx):
        self._secondary[key] = idx
        self._select_frames(self._secondary_frames[key], idx)

    def _secondary_tags(self):
        """[(tag, name, size text)] of the chosen secondary models."""
        out = []
        for kind in SECONDARY:
            idx = self._secondary.get(kind["key"])
            if idx is not None:
                tag, name, size, *_ = kind["choices"][idx]
                out.append((tag, name, size))
        return out

    # ── Screen 4 — summary ─────────────────────────────────
    def _show_confirm(self):
        self._screen = self._show_confirm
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
            for _t, sname, ssize in self._secondary_tags():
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
        lines += ["", "An Internet connection is required. The process may take several minutes."]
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
        remote = self._remote
        # ── ask for password before building the screen ─────
        password = None
        show_err = False
        while True:
            overlay = PasswordOverlay(
                self.centralWidget(),
                "Root permissions are required to set up SKAI." if remote
                else "Root permissions are required to install Ollama.")
            if show_err:
                overlay.show_error()
            if not self._run_overlay(overlay):
                self._screen()
                return
            pwd = overlay.password()
            if not pwd:
                show_err = True
                continue
            if skm.sudo_password_ok(pwd):
                password = pwd
                break
            show_err = True

        self._clear_content()
        self._screen = None              # the install screen cannot be redrawn

        if remote:
            plan = [("remote", tuple(remote))]
            titles = [f"Remote PC  {remote[0]}:{remote[1]}"]
        else:
            tag = self._text_model()[0]
            plan = [("ollama", None), ("model", tag)]
            titles = ["Ollama", f"Text model  {tag}"]
            for stag, _n, _s in self._secondary_tags():
                plan.append(("secondary", stag))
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

    # ── Use the OS without AI — ONLY case in which .skai is removed here ──
    def _no_ai(self):
        if self._run_overlay(NoAiOverlay(self.centralWidget())):
            self._skip_and_exit()

    def _skip_and_exit(self):
        self._screen = None
        self._clear_content()
        lbl = QLabel("Skorpion OS without AI. Closing...")
        lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl.setStyleSheet(f"font-size:16px; color:{TEXT_DIM};")
        self.content.addWidget(lbl)
        self.content.addStretch()
        QTimer.singleShot(1500, self._cleanup_skai_and_close)

    def _cleanup_skai_and_close(self):
        """Removes .skai — only when the user chose 'Use the OS without AI'."""
        skai_dir = os.path.expanduser("~/.skai")
        if os.path.isdir(skai_dir):
            shutil.rmtree(skai_dir, ignore_errors=True)
        self._delete_self()
        QApplication.quit()

    # ── Close without touching .skai ────────────────────────────────
    def _close_only(self):
        """Closes the wizard without removing .skai, but deleting the script."""
        self._delete_self()
        QApplication.quit()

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

    win = SkaiSetupWindow()  # noqa: F841  (kept alive until the app quits)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
