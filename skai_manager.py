#!/usr/bin/env python3

# Copyright (C) 2026 Enrico Miot (EndrX)
# Licensed under GNU GPL v3 or later — see the LICENSE file or <https://www.gnu.org/licenses/>
# SPDX-License-Identifier: GPL-3.0-or-later

"""SKAI Manager (Alt+F9): manages the local AI of Skorpion OS after the
SKAI setup wizard is done (while ~/.launcher/wizard.py still exists it
does nothing).

  Apps       every Skorpion app that uses the AI (found through its descriptor,
             see SKAI_APPS.md): turn SKAI on or off for all of them or for one,
             and choose the model each one uses (chat model, and the embedding
             model for the apps that search by meaning).
  Models     download Ollama models (the wizard's Qwen 2.5 family, the
             embedding models, or any model found by name in the Ollama
             library) and remove them; also the vision model that finds
             the photos (skai_vision.py: it does not run in Ollama).
  On / Off   stop or start the local Ollama service, and the vision model.
  Remote PC  use the Ollama of another computer instead of the local one
             (skai_remote.py forwards 127.0.0.1:11434 to it).
  Setup      install, remove or replace what the setup wizard installs:
             Ollama, the embedding and the vision model, the SKAI_ Memory access (group
             'skai') and the memory link of SKAI for Firefox (skaifox-memory).
             So everything stays manageable after the wizard deleted itself,
             also when there was no Internet during the wizard.

By default (Automatic) an app uses the installed chat model with the MOST
PARAMETERS, as before; in the Apps tab the user can give it another one.
The choices go to ~/.config/skorpion-suite/settings.json (skai_settings.py),
which the apps read each time they use the AI; browser extensions get them
through Firefox's managed storage."""

import os
import re
import grp
import sys
import json
import html
import difflib
import time
import shutil
import socket
import getpass
import tempfile
import pathlib
import ipaddress
import subprocess
import shlex
import logging
import threading
import traceback

import requests

from PySide6 import QtWidgets, QtGui, QtCore, QtNetwork
from PySide6.QtCore import Qt, Signal

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))  # skcommon.py, skai_settings.py
import skcommon  # noqa: E402
import skai_settings  # noqa: E402
import skai_vision  # noqa: E402
from skcommon import PALETTES, FONT  # noqa: E402


# ──────────────────────────────────────────────────────────────────────────
# ACTIVITY LOG
# ──────────────────────────────────────────────────────────────────────────
# Everything SKAI Manager and the setup wizard do (every command with its output, web requests,
# actions and their progress) goes to their LOG panel (the gear in the header) and to a file in
# LOG_DIR: manager.log keeps the history of every session, wizard.log the one of the wizard.
# PASSWORDS NEVER GO THERE: every password the user types is registered with LOG.secret() the
# moment it is read from its field, before anything uses it, and every line is cleaned of all of
# them before it is kept, shown or written. sudo gets its password on stdin, never logged.
LOG_DIR = pathlib.Path(os.environ.get("XDG_STATE_HOME") or pathlib.Path.home() / ".local" / "state") / "skai"
LOG_MASK = "••••••"


class LogBus(QtCore.QObject):
    line = Signal(str)       # emitted from any thread; a panel gets it in the UI thread


class ActivityLog:
    MAX_LINES = 5000          # kept in memory (the panel); the file keeps everything

    def __init__(self, path, title):
        self.path, self.title = pathlib.Path(path), title
        self.lines = []
        self.bus = None
        self._secrets = set()
        self._lock = threading.Lock()
        self._file = None
        self._pending = []           # lines written before the file was opened

    def secret(self, text):
        """Registers a password: from now on it never appears in the log."""
        if text:
            with self._lock:
                self._secrets.add(text)
                self._secrets.add(shlex.quote(text))

    def redact(self, text):
        with self._lock:
            secrets = sorted(self._secrets, key=len, reverse=True)
        for s in secrets:
            text = text.replace(s, LOG_MASK)
        return text

    def open_file(self):
        """Starts writing the file (appending: the old sessions stay) and the panel's signal."""
        if self.bus is None:
            self.bus = LogBus()
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            os.chmod(self.path, 0o600)
            self._file = os.fdopen(fd, "a", encoding="utf-8", buffering=1)
            self._file.write(f"\n===== {self.title} · {time.strftime('%Y-%m-%d %H:%M:%S')} =====\n")
            with self._lock:
                pending, self._pending = self._pending, []
            for line in pending:
                self._file.write(self.redact(line) + "\n")
        except OSError as e:
            self.write(f"Log file {self.path} not writable: {e}", "WARN")

    def write(self, text, level="INFO"):
        text = self.redact(str(text))
        stamp = time.strftime("%H:%M:%S")
        lines = [f"{stamp}  {level:<5} {part}" for part in (text.splitlines() or [""])]
        with self._lock:
            self.lines.extend(lines)
            del self.lines[:-self.MAX_LINES]
            if self._file is None:
                self._pending.extend(lines)
                del self._pending[:-self.MAX_LINES]
            else:
                try:
                    self._file.write("\n".join(lines) + "\n")
                except (OSError, ValueError):
                    pass
        if self.bus is not None:
            self.bus.line.emit("\n".join(lines))


LOG = ActivityLog(LOG_DIR / "manager.log", "SKAI Manager")   # the wizard puts its own in its place


def log(text, level="INFO"):
    LOG.write(text, level)


def log_cmdline(argv):
    """A command as text for the log, with the value after 'password' (nmcli) masked too."""
    parts = [str(a) for a in argv]
    for i, a in enumerate(parts[:-1]):
        if a in ("password", "wifi-sec.psk", "802-11-wireless-security.psk"):
            parts[i + 1] = LOG_MASK
    return " ".join(shlex.quote(p) if p != LOG_MASK else p for p in parts)


def log_clip(text, limit=4000):
    return text if len(text) <= limit else text[:limit] + f"\n… ({len(text) - limit} more characters)"


class _LogHandler(logging.Handler):
    """Python logging (requests/urllib3: every web request) -> LOG."""

    def emit(self, record):
        try:
            log(f"{record.name}: {record.getMessage()}", "NET" if record.name.startswith("urllib3")
                else record.levelname[:5])
        except Exception:
            pass


def install_log_hooks():
    """Web requests, uncaught errors and Qt's messages go to LOG too."""
    handler = _LogHandler()
    for name in ("urllib3", "requests"):
        lg = logging.getLogger(name)
        lg.setLevel(logging.DEBUG)
        lg.addHandler(handler)
        lg.propagate = False

    def excepthook(kind, value, tb):
        log("Uncaught error:\n" + "".join(traceback.format_exception(kind, value, tb)), "ERR")
        sys.__excepthook__(kind, value, tb)

    def thread_excepthook(args):
        log("Uncaught error in a thread:\n"
            + "".join(traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback)), "ERR")

    sys.excepthook = excepthook
    threading.excepthook = thread_excepthook
    QtCore.qInstallMessageHandler(lambda _mode, _ctx, message: log(f"Qt: {message}", "QT"))

# Wayland app_id: ~/.config/hypr/hyprland.lua matches it to float and center the window
APP_ID = "skorpion-skai-manager"
WINDOW_TITLE = "SKAI Manager"
INSTANCE_NAME = f"skorpion-skai-manager-{os.getuid()}"

WIZARD = HERE / "wizard.py"            # deletes itself when the SKAI setup is over
REMOTE_SCRIPT = HERE / "skai_remote.py"

OLLAMA_PORT = 11434
LOCAL_URL = f"http://127.0.0.1:{OLLAMA_PORT}"   # where every Skorpion app looks
OLLAMA_UNIT = "ollama.service"
REMOTE_UNIT = "skai-remote.service"
CONFIG_HOME = pathlib.Path(os.environ.get("XDG_CONFIG_HOME") or pathlib.Path.home() / ".config")
REMOTE_FILE = CONFIG_HOME / "skai" / "remote.json"
USER_UNIT_FILE = CONFIG_HOME / "systemd" / "user" / REMOTE_UNIT
MODELS_DIR = "/usr/share/ollama/.ollama/models"  # set by the wizard's systemd override
SUITE_SETTINGS_FILE = CONFIG_HOME / "skorpion-suite" / "settings.json"  # Ollama host + model for the apps
SUITE_OLLAMA_HOST = f"http://localhost:{OLLAMA_PORT}"

LIBRARY_URL = "https://ollama.com"
OLLAMA_INSTALL_URL = "https://ollama.com/install.sh"
# Written by the setup wizard (and by Setup → Ollama → install): CORS for the Firefox extension,
# only this computer, the models folder SKAI Manager reads
OLLAMA_DROPIN_DIR = "/etc/systemd/system/ollama.service.d"
OLLAMA_DROPIN = f"{OLLAMA_DROPIN_DIR}/skorpion-env.conf"
OLLAMA_DROPIN_TEXT = (
    "[Service]\n"
    'Environment="OLLAMA_ORIGINS=*"\n'
    f"Environment=OLLAMA_HOST=127.0.0.1:{OLLAMA_PORT}\n"
    "Environment=OLLAMA_MODELS=/usr/share/ollama/.ollama/models\n"
)
# What Ollama's install.sh puts on the system (removed by Setup → Ollama → uninstall)
OLLAMA_FILES = ["/usr/local/bin/ollama", "/usr/bin/ollama", "/etc/systemd/system/ollama.service",
                "/etc/systemd/system/default.target.wants/ollama.service"]
OLLAMA_DIRS = ["/usr/local/lib/ollama", "/usr/lib/ollama", OLLAMA_DROPIN_DIR]
OLLAMA_HOME = "/usr/share/ollama"   # user 'ollama' and the downloaded models

SKAI_GROUP = "skai"                 # created by sk_notes; its members' apps may write SKAI_ Memory
SKAIFOX_PACKAGE = "skaifox-memory"  # SKAI_ Memory host of SKAI for Firefox
SKAIFOX_RELEASE_API = "https://api.github.com/repos/Endrx2008/skaifox/releases/latest"
# skaifox-memory in the skaifox release: one package per package system
SKAIFOX_ASSETS = {
    "apt": re.compile(r"skaifox-memory_[\w.~+-]+_all\.deb"),                   # Debian: Cinnamon, Lite
    "pacman": re.compile(r"skaifox-memory-[\w.~+-]+-any\.pkg\.tar\.(?:zst|xz)"),  # Arch: Mantis
}
SKAIFOX_FILE_FILTER = {
    "apt": "skaifox-memory package (skaifox-memory_*_all.deb)",
    "pacman": "skaifox-memory package (skaifox-memory-*-any.pkg.tar.zst *.pkg.tar.xz)",
}

# The embedding models of the wizard's add-on page (same order and texts)
EMBED_MODELS = [
    ("all-minilm", "all-MiniLM  ·  23M  ·  ~46 MB  ·  light, English only"),
    ("nomic-embed-text", "Nomic Embed Text  ·  137M  ·  ~274 MB  ·  balanced, best in English"),
    ("embeddinggemma", "EmbeddingGemma  ·  300M  ·  ~620 MB  ·  recommended, multilingual"),
    ("mxbai-embed-large", "mxbai Embed Large  ·  335M  ·  ~670 MB  ·  advanced, English"),
    ("bge-m3", "BGE-M3  ·  567M  ·  ~1.2 GB  ·  maximum quality, multilingual"),
]
REGISTRY_URL = "https://registry.ollama.ai/v2"

# Same family and texts as the SKAI setup wizard:
# (ollama_tag, display_name, size, badge, description, hw_requirements)
MODELS = [
    ("qwen2.5:3b", "Qwen 2.5  ·  3B", "~2 GB", "LIGHT",
     "Compact 3-billion-parameter model. Great for machines with limited resources: "
     "responds quickly even without a dedicated GPU. Suited to summaries, simple Q&A "
     "and basic text assistance. Lower quality on complex reasoning.",
     "RAM: 6 GB+  |  GPU: optional  |  Modern CPU sufficient"),
    ("qwen2.5:7b", "Qwen 2.5  ·  7B", "~4.7 GB", "BALANCED",
     "The balance point of the family: good quality on coding, text analysis and "
     "multi-turn dialogue without professional hardware. A good choice for recent laptops.",
     "RAM: 10 GB+  |  GPU: 6 GB VRAM (optional, improves speed)"),
    ("qwen2.5:14b", "Qwen 2.5  ·  14B", "~9 GB", "RECOMMENDED",
     "SKAI's default model: solid reasoning, reliable code and advanced contextual "
     "understanding, while still running on mid-range desktops.",
     "RAM: 16 GB+  |  GPU: 8 GB VRAM recommended  |  CPU: 6+ cores"),
    ("qwen2.5:32b", "Qwen 2.5  ·  32B", "~20 GB", "ADVANCED",
     "Close to large cloud models: multi-step reasoning, math, complex code and long "
     "documents. Needs dedicated hardware, not suited to laptops or entry-level PCs.",
     "RAM: 32 GB+  |  GPU: 16-24 GB VRAM  |  CPU: 8+ cores"),
]
# Bigger models (qwen2.5:72b…) are not among the default cards: they can still be found by name.
# One name and colour per tier; the embedding models have one more tier than the text models.
TIERS = ["LIGHT", "BALANCED", "RECOMMENDED", "ADVANCED", "MAXIMUM QUALITY"]
BADGE_IDS = ["badge_light", "badge_balanced", "badge_default", "badge_advanced", "badge_max"]

MODELS_NOTE = (
    "Apps set to <b>Automatic</b> use the installed chat model with the most parameters. "
    "In the APPS tab you can give each app any of the installed models."
)
AUTO = "Automatic"


# ──────────────────────────────────────────────────────────────────────────
# HELPERS (no Qt: they run in worker threads)
# ──────────────────────────────────────────────────────────────────────────

class Cancelled(Exception):
    pass


def human_size(n) -> str:
    if n is None:
        return "unknown size"
    n = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB", "MB") else f"{n:.1f} {unit}"
        n /= 1024


def full_name(name: str) -> str:
    """'qwen2.5' -> 'qwen2.5:latest' (how Ollama lists it)."""
    name = name.strip()
    return name if ":" in name.rsplit("/", 1)[-1] else name + ":latest"


def short_name(name: str) -> str:
    return name[:-len(":latest")] if name.endswith(":latest") else name


def best_model(models):
    """The automatic chat model: the chat model with the most parameters
    (embedding models can't chat, so they are never the automatic choice)."""
    return skai_settings.biggest(skai_settings.chat_models(models))


def best_embed_model(models):
    """The automatic embedding model: the embedding model with the most parameters."""
    return skai_settings.biggest(skai_settings.embed_models(models))


def model_kind(model):
    return "embedding" if skai_settings.is_embedding_model(model) else "chat"


def run(argv, timeout=30, input_text=None):
    # input_text (the sudo password) is never logged
    log(f"$ {log_cmdline(argv)}" + ("   (stdin hidden)" if input_text is not None else ""), "CMD")
    start = time.time()
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout,
                           input=input_text)
        rc, out = p.returncode, (p.stdout + p.stderr).strip()
    except FileNotFoundError:
        rc, out = 127, f"{argv[0]} not found"
    except subprocess.TimeoutExpired:
        rc, out = 124, f"{' '.join(argv[:3])} timed out"
    log(f"  → exit {rc}  ({time.time() - start:.1f}s)" + (f"\n{log_clip(out)}" if out else ""),
        "OK" if rc == 0 else "ERR")
    return rc, out


def systemctl(*args, user=False):
    return run(["systemctl"] + (["--user"] if user else []) + list(args))


def unit_value(prop, unit, user=False):
    rc, out = systemctl("show", "-p", prop, "--value", unit, user=user)
    return out.strip() if rc == 0 else ""


def ollama_unit_exists() -> bool:
    return unit_value("LoadState", OLLAMA_UNIT) == "loaded"


def ollama_installed() -> bool:
    return shutil.which("ollama") is not None or ollama_unit_exists()


def ollama_active() -> bool:
    return systemctl("is-active", OLLAMA_UNIT)[1] == "active"


def ollama_enabled() -> bool:
    return systemctl("is-enabled", OLLAMA_UNIT)[1] == "enabled"


def remote_running() -> bool:
    return systemctl("is-active", REMOTE_UNIT, user=True)[1] == "active"


def user_ollama_pids():
    """`ollama serve` started by this user (the wizard's fallback when the
    systemd service could not start)."""
    rc, out = run(["pgrep", "-u", str(os.getuid()), "-x", "ollama"])
    return [int(p) for p in out.split()] if rc == 0 else []


def api_version(base, timeout=4):
    r = requests.get(f"{base}/api/version", timeout=timeout)
    r.raise_for_status()
    return r.json().get("version", "?")


def api_models(base, timeout=6):
    r = requests.get(f"{base}/api/tags", timeout=timeout)
    r.raise_for_status()
    return [{"name": m.get("name") or m.get("model", "?"), "size": m.get("size", 0),
             "details": m.get("details") or {}}
            for m in r.json().get("models", [])]


def load_remote():
    try:
        return json.loads(REMOTE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_remote(cfg):
    REMOTE_FILE.parent.mkdir(parents=True, exist_ok=True)
    REMOTE_FILE.write_text(json.dumps(cfg, indent=2), encoding="utf-8")


def save_suite_settings(data):
    """Writes the whole settings file (temporary file + rename: an app never reads it half written)."""
    SUITE_SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = SUITE_SETTINGS_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, SUITE_SETTINGS_FILE)


def write_suite_settings(models):
    """~/.config/skorpion-suite/settings.json, keys ollama_host and ollama_model. The host stays this
    computer's Ollama port also with a remote PC (skai_remote.py forwards it); ollama_model is the
    automatic chat model (most parameters), kept for app versions older than the per-app choice,
    "" when there is none. Other keys are kept; the file is only written when something changes.
    Returns the model name written."""
    best = best_model(models)
    model = best["name"] if best else ""
    data = skai_settings.read_settings()
    if data.get("ollama_host") == SUITE_OLLAMA_HOST and data.get("ollama_model") == model:
        return model
    data.update({"ollama_host": SUITE_OLLAMA_HOST, "ollama_model": model})
    save_suite_settings(data)
    return model


def set_app_choice(app_id, key, value):
    """One choice of the APPS tab: key 'enabled' (bool), 'chat_model' or 'embed_model' (str,
    "" = automatic, 'off' = no embedding model). app_id None = the switch of all apps."""
    data = skai_settings.read_settings()
    if app_id is None:
        data["skai_enabled"] = bool(value)
    else:
        apps = data.get("skai_apps")
        apps = apps if isinstance(apps, dict) else {}
        entry = apps.get(app_id)
        entry = entry if isinstance(entry, dict) else {}
        entry[key] = value
        apps[app_id] = entry
        data["skai_apps"] = apps
    save_suite_settings(data)


def forget_model(name):
    """After a model was removed: the apps that had chosen it go back to Automatic.
    Returns the ids of those apps."""
    data = skai_settings.read_settings()
    apps = data.get("skai_apps")
    if not isinstance(apps, dict):
        return []
    changed = []
    for app_id, entry in apps.items():
        if not isinstance(entry, dict):
            continue
        for key in ("chat_model", "embed_model"):
            if entry.get(key) and full_name(entry[key]) == full_name(name):
                entry[key] = ""
                changed.append(app_id)
    if changed:
        save_suite_settings(data)
    return changed


def _expand(path):
    return pathlib.Path(os.path.expanduser(str(path)))


def load_apps():
    """The apps that use SKAI: the descriptors in ~/.local/share/skorpion-suite/apps.d (written by
    the apps) and in /usr/share/skorpion-suite/apps.d (installed by their packages); the user's
    file wins over a system file with the same id. An app with a 'detect' list is kept only
    if one of those paths exists. Sorted by name."""
    found = {}
    for folder in [skai_settings.USER_APPS_DIR] + skai_settings.system_apps_dirs():
        try:
            files = sorted(folder.glob("*.json"))
        except OSError:
            continue
        for f in files:
            try:
                d = json.loads(f.read_text(encoding="utf-8"))
            except Exception:
                continue
            app_id = str(d.get("id") or "") if isinstance(d, dict) else ""
            if not re.fullmatch(r"[a-z0-9][a-z0-9_.-]*", app_id) or app_id in found:
                continue
            detect = d.get("detect")
            if isinstance(detect, list) and detect and not any(_expand(p).exists() for p in detect):
                continue
            kinds = [k for k in (d.get("models") or ["chat"]) if k in skai_settings.KINDS] or ["chat"]
            found[app_id] = {"id": app_id, "name": str(d.get("name") or app_id),
                             "description": str(d.get("description") or ""), "models": kinds,
                             "managed_storage": d.get("managed_storage")
                             if isinstance(d.get("managed_storage"), dict) else None}
    return sorted(found.values(), key=lambda a: a["name"].lower())


def write_managed_storage(apps, settings):
    """For the browser extensions (they can't read settings.json): <dir>/<extension_id>.json in
    the folders their descriptor names (Firefox: ~/.mozilla/managed-storage). Only written when
    something changed; a folder that can't be written is skipped."""
    for app in apps:
        ms = app.get("managed_storage")
        ext = str((ms or {}).get("extension_id") or "")
        if not ext or not re.fullmatch(r"[\w.@{}-]+", ext):
            continue
        cfg = skai_settings.app_config(app["id"], settings)
        text = json.dumps({
            "name": ext,
            "description": "SKAI settings written by SKAI Manager",
            "type": "storage",
            "data": {"skai_enabled": cfg["enabled"], "chat_model": cfg["chat_model"],
                     "embed_model": cfg["embed_model"], "ollama_host": cfg["host"]},
        }, indent=2) + "\n"
        for folder in ms.get("dirs") or []:
            try:
                path = _expand(folder) / f"{ext}.json"
                # only inside the home folder: a descriptor must not make us write elsewhere
                if not str(folder).startswith("~/") or ".." in pathlib.Path(str(folder)).parts:
                    continue
                if path.exists() and path.read_text(encoding="utf-8") == text:
                    continue
                path.parent.mkdir(parents=True, exist_ok=True)
                tmp = path.with_name(path.name + ".tmp")
                tmp.write_text(text, encoding="utf-8")
                os.replace(tmp, path)
            except OSError as e:
                print(f"skai_manager: managed storage for {ext} not written in {folder}: {e}",
                      file=sys.stderr)


def ollama_cli_version():
    """Version of the installed ollama program ('' when missing), also while the service is off."""
    if not shutil.which("ollama"):
        return ""
    _rc, out = run(["ollama", "--version"], timeout=10)
    m = re.search(r"(\d+\.\d+[\w.+-]*)\s*$", out.splitlines()[-1] if out else "")
    return m.group(1) if m else ""


def group_state():
    """SKAI_ Memory access: {'exists': group 'skai' is there (sk_notes installed),
    'member': the user is in it, 'session': this login already counts it}."""
    user = getpass.getuser()
    try:
        g = grp.getgrnam(SKAI_GROUP)
    except KeyError:
        return {"exists": False, "member": False, "session": False}
    return {"exists": True, "member": user in g.gr_mem, "session": g.gr_gid in os.getgroups()}


def package_system():
    """The package system skaifox-memory is installed with: 'apt' (Debian editions), 'pacman'
    (Mantis, Arch) or '' (neither: SKAI Manager can't install it here)."""
    if shutil.which("apt-get") and shutil.which("dpkg-query"):
        return "apt"
    if shutil.which("pacman"):
        return "pacman"
    return ""


def package_version(system, package):
    """Installed version of a package ('' when it is not installed)."""
    if system == "apt":
        rc, out = run(["dpkg-query", "-W", "-f=${Status}|${Version}", package], timeout=10)
        if rc == 0 and "|" in out:
            status, v = out.rsplit("|", 1)
            if status.strip().endswith("installed") and "not-installed" not in status:
                return v.strip()
    elif system == "pacman":
        rc, out = run(["pacman", "-Q", package], timeout=10)   # "skaifox-memory 1.9.0-1"
        parts = out.split()
        if rc == 0 and len(parts) == 2 and parts[0] == package:
            return parts[1]
    return ""


def skaifox_state():
    """SKAI_ Memory host of SKAI for Firefox: {'version': installed version or '',
    'firefox': Firefox is installed, 'system': package_system()}."""
    system = package_system()
    return {"version": package_version(system, SKAIFOX_PACKAGE),
            "firefox": bool(shutil.which("firefox") or shutil.which("firefox-esr")),
            "system": system}


def read_state():
    """Everything the window shows, read in one go (worker thread)."""
    st = {
        "installed": ollama_installed(),
        "unit": ollama_unit_exists(),
        "remote_cfg": load_remote(),
        "remote_on": remote_running(),
        "api": False, "version": None, "models": [], "error": "",
        "cli_version": ollama_cli_version(),
        "group": group_state(),
        "skaifox": skaifox_state(),
        "vision": skai_vision.installed(),
        "vision_partial": skai_vision.partial(),
        "vision_old": skai_vision.old_size(),
    }
    try:
        st["apps"], st["settings"] = read_apps_state()
    except Exception as e:
        print(f"skai_manager: apps not read: {e}", file=sys.stderr)
        st["apps"], st["settings"] = [], {}
    st["active"] = st["unit"] and ollama_active()
    st["enabled"] = st["unit"] and ollama_enabled()
    st["user_serve"] = bool(user_ollama_pids())
    try:
        st["version"] = api_version(LOCAL_URL)
        st["api"] = True
        st["models"] = api_models(LOCAL_URL)
    except Exception as e:
        st["error"] = str(e)
        return st
    try:  # a new download, a removal or a remote PC changes the automatic model
        write_suite_settings(st["models"])
    except Exception as e:
        print(f"skai_manager: {SUITE_SETTINGS_FILE} not written: {e}", file=sys.stderr)
    return st


def read_apps_state():
    """The apps and their choices (cheap: also read when Ollama is off). Also refreshes the
    managed storage of the browser extensions."""
    apps = load_apps()
    settings = skai_settings.read_settings()
    write_managed_storage(apps, settings)
    return apps, settings


def parse_endpoint(text):
    """'192.168.1.20', 'pc.lan:11434', 'http://[fe80::1]:8080/' -> (host, port)."""
    t = text.strip()
    if not t:
        raise ValueError("Write the IP address or the name of the other computer.")
    if t.lower().startswith("https://"):
        raise ValueError("HTTPS addresses are not supported: use the plain Ollama "
                         "address of the other computer (http, usually port 11434).")
    t = re.sub(r"^http://", "", t, flags=re.I).split("/", 1)[0]
    port = OLLAMA_PORT
    m = re.fullmatch(r"\[([0-9a-fA-F:.]+)\](?::(\d+))?", t)
    if m:
        host, port = m.group(1), int(m.group(2) or port)
    elif t.count(":") == 1:
        host, p = t.split(":")
        if not p.isdigit():
            raise ValueError(f"'{p}' is not a port number.")
        port = int(p)
    else:
        host = t   # a name, an IPv4 address or a bare IPv6 address
    if not (0 < port < 65536):
        raise ValueError("The port must be between 1 and 65535.")
    if not re.fullmatch(r"[A-Za-z0-9.\-:]+", host or ""):
        raise ValueError(f"'{host}' is not a valid address.")
    try:
        ip = ipaddress.ip_address(host)
        local = ip.is_loopback or ip.is_unspecified
    except ValueError:
        local = host.lower() in ("localhost", socket.gethostname().lower())
    if local:
        raise ValueError("That is this computer. Write the address of the OTHER computer.")
    return host, port


def endpoint_url(host, port):
    return f"http://[{host}]:{port}" if ":" in host else f"http://{host}:{port}"


def library_index():
    """Every model of the Ollama library (ollama.com/library, one page), for the suggestions
    under the model name fields: [{"name", "desc", "sizes", "caps"}]."""
    r = requests.get(f"{LIBRARY_URL}/library", timeout=20, headers={"User-Agent": "skai-manager"})
    r.raise_for_status()
    return _parse_library(r.text)


def rank_models(index, text, n=8):
    """The n entries of library_index() (names, and name:version) most similar to text, best
    first: [(completion, entry)]. Exact, then beginning, then beginning of a part (after - . : /),
    then contained, then letters in order, then close spelling."""
    q = text.strip().lower()
    if not q:
        return []
    scored = []
    for entry in index:
        name = entry["name"]
        for cand in [name] + [f"{name}:{s}" for s in entry["sizes"]]:
            c = cand.lower()
            if c == q:
                tier = 0
            elif c.startswith(q):
                tier = 1
            elif any(part.startswith(q) for part in re.split(r"[-.:/_]", c)):
                tier = 2
            elif q in c:
                tier = 3
            elif _in_order(q, c):
                tier = 4
            elif difflib.SequenceMatcher(None, q, c[:len(q) + 2]).ratio() >= 0.6:
                tier = 5
            else:
                continue
            if ":" in cand and ":" not in q:
                tier += 0.5          # a name before its versions, until the user writes ':'
            scored.append((tier, len(cand), cand, entry))
    scored.sort(key=lambda t: t[:3])
    return [(cand, entry) for _t, _l, cand, entry in scored[:n]]


def library_entry(name):
    """The entry of the Ollama library (from the suggestion list, once downloaded) called exactly
    `name`, or None (not downloaded yet, a name with ':' or not in the library)."""
    index = ModelCompleter.index
    n = name.strip().lower()
    if not index or not n or ":" in n:
        return None
    return next((e for e in index if e["name"].lower() == n), None)


def library_versions(name):
    """The versions (e.g. 1b, 3b, 8b) of the library model `name`; [] when unknown."""
    entry = library_entry(name)
    return list(entry["sizes"]) if entry else []


def _in_order(q, c):
    """The letters of q appear in c in the same order ('lma' in 'llama3.1')."""
    it = iter(c)
    return all(ch in it for ch in q)


def _parse_library(page):
    results, seen = [], set()
    for m in re.finditer(r'<a href="/library/([\w.\-]+)"(.*?)</a>', page, re.S):
        name, block = m.group(1), m.group(2)
        if name in seen:
            continue
        seen.add(name)
        desc = re.search(r"<p[^>]*line-clamp[^>]*>(.*?)</p>", block, re.S)
        desc = html.unescape(re.sub(r"<[^>]+>", "", desc.group(1))).strip() if desc else ""
        sizes = [html.unescape(s).strip() for s in
                 re.findall(r"bg-\[#ddf4ff\][^>]*>([^<]+)</span>", block)]
        sizes = [s for s in sizes if "cloud" not in s.lower()]
        caps = [html.unescape(s).strip() for s in
                re.findall(r"bg-indigo-50[^>]*>([^<]+)</span>", block)]
        results.append({"name": name, "desc": desc, "sizes": sizes, "caps": caps})
    return results


def manifest_size(name):
    """(exists, size in bytes) of a model in the Ollama registry.
    exists is None when the registry can't tell (e.g. hf.co/... models)."""
    model, _, tag = full_name(name).rpartition(":")
    parts = model.split("/")
    if len(parts) > 2 or (len(parts) == 2 and "." in parts[0]):
        return None, None      # another registry (hf.co/...): Ollama checks it itself
    path = model if len(parts) == 2 else f"library/{model}"
    r = requests.get(f"{REGISTRY_URL}/{path}/manifests/{tag}", timeout=15, headers={
        "Accept": "application/vnd.docker.distribution.manifest.v2+json"})
    if r.status_code == 404:
        return False, None
    r.raise_for_status()
    data = r.json()
    layers = data.get("layers", [])
    return True, sum(int(layer.get("size", 0)) for layer in layers) or None


def _lookup(name):
    """manifest_size(), with a plain message when ollama.com can't be reached."""
    try:
        return manifest_size(name)
    except requests.RequestException:
        raise RuntimeError("No Internet connection: ollama.com can't be reached, so the model "
                           "can't be checked or downloaded.")


def free_space(path=MODELS_DIR):
    for p in (path, os.path.dirname(path), "/usr/share", "/"):
        try:
            return shutil.disk_usage(p).free
        except OSError:
            continue
    return None


def run_sudo(password, *argv, timeout=90):
    if password is None:
        return run(["sudo", "-n", *argv], timeout=timeout)
    return run(["sudo", "-S", "-p", "", *argv], timeout=timeout, input_text=password + "\n")


def sudo_needs_password() -> bool:
    return run(["sudo", "-n", "true"], timeout=10)[0] != 0


def sudo_password_ok(password) -> bool:
    return run(["sudo", "-S", "-p", "", "true"], timeout=15,
               input_text=password + "\n")[0] == 0


def wait_for(check, seconds, step=0.5):
    end = time.time() + seconds
    while time.time() < end:
        try:
            if check():
                return True
        except Exception:
            pass
        time.sleep(step)
    return False


def port_free(port=OLLAMA_PORT) -> bool:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("127.0.0.1", port))
        return True
    except OSError:
        return False
    finally:
        s.close()


def api_up() -> bool:
    try:
        api_version(LOCAL_URL, timeout=2)
        return True
    except Exception:
        return False


# ── jobs: functions run by Job (first argument = the Job) ─────────────────

def job_pull(job, name):
    job.report(None, f"Starting the download of {name}…")
    with requests.post(f"{LOCAL_URL}/api/pull", json={"model": name, "name": name,
                                                       "stream": True},
                       stream=True, timeout=(5, 900)) as r:
        job.response = r
        if r.status_code != 200:
            try:
                msg = r.json().get("error", r.text)
            except Exception:
                msg = r.text
            raise RuntimeError(msg or f"HTTP {r.status_code}")
        for line in r.iter_lines():
            if job.cancelled:
                raise Cancelled()
            if not line:
                continue
            data = json.loads(line)
            if data.get("error"):
                raise RuntimeError(data["error"])
            status = data.get("status", "")
            total, done = data.get("total"), data.get("completed")
            if status == "success":
                job.report(100, f"{name} downloaded.")
                return name
            if total and done is not None and total > 1_000_000:
                job.report(int(done * 100 / total),
                           f"Downloading {name}: {human_size(done)} of {human_size(total)}")
            elif status:
                job.report(None, status[:1].upper() + status[1:] + "…")
    if job.cancelled:
        raise Cancelled()
    raise RuntimeError("The download stopped before it was complete.")


def job_vision_install(job, password=None):
    """The vision model (skai_vision.py): the packages it runs with, then the model. Like the other models
    it is downloaded only here and in the wizard, never by the apps."""
    if not skai_vision.engine():
        system = package_system()
        if not system:
            raise RuntimeError("This system has neither apt nor pacman: install ONNX Runtime and NumPy for "
                               "Python, then try again.")
        packages = skai_vision.PACKAGES[system]
        job.report(None, f"Installing {', '.join(packages)}…")
        if system == "apt":
            apt = ["sudo", "env", "DEBIAN_FRONTEND=noninteractive", "apt-get"]
            run_stream(job, [*apt, "update"], password)       # a new system has no list of packages yet
            argv = [*apt, "install", "-y", *packages]
        else:
            argv = ["sudo", "pacman", "-S", "--needed", "--noconfirm", *packages]
        rc, out = run_stream(job, argv, password)
        if rc != 0 or not skai_vision.engine():
            tool = "apt-get install" if system == "apt" else "pacman -S"
            raise RuntimeError(f"{tool} {' '.join(packages)} failed (exit {rc}):\n{out}")
    if job.cancelled:
        raise Cancelled()
    if skai_vision.folder():
        return
    try:
        skai_vision.install(job.report, lambda: job.cancelled)
    except InterruptedError:
        raise Cancelled()


def job_vision_remove(_job):
    skai_vision.remove()


def job_vision_remove_old(_job):
    skai_vision.remove_old()


def set_vision_engine(on):
    """The switch of the vision model. The apps look at it by themselves: no service, no root."""
    data = skai_settings.read_settings()
    data["vision_enabled"] = bool(on)
    save_suite_settings(data)


def job_delete(job, names):
    for name in names:
        job.report(None, f"Removing {name}…")
        r = requests.delete(f"{LOCAL_URL}/api/delete", json={"model": name, "name": name},
                            timeout=60)
        if r.status_code not in (200, 404):
            try:
                msg = r.json().get("error", r.text)
            except Exception:
                msg = r.text
            raise RuntimeError(f"{name}: {msg}")
    return names


def job_service(job, turn_on, password):
    if turn_on:
        job.report(None, "Starting Ollama…")
        if ollama_unit_exists():
            rc, out = run_sudo(password, "systemctl", "enable", "--now", OLLAMA_UNIT)
            if rc != 0:
                raise RuntimeError(f"systemctl enable --now ollama failed:\n{out}")
        elif shutil.which("ollama"):
            subprocess.Popen(["ollama", "serve"], start_new_session=True,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            raise RuntimeError("Ollama is not installed.")
        if not wait_for(api_up, 30):
            raise RuntimeError("Ollama was started but does not answer yet. "
                               "Wait a little and press Refresh.")
        return True
    job.report(None, "Turning Ollama off…")
    if ollama_unit_exists() and (ollama_active() or ollama_enabled()):
        rc, out = run_sudo(password, "systemctl", "disable", "--now", OLLAMA_UNIT)
        if rc != 0:
            raise RuntimeError(f"systemctl disable --now ollama failed:\n{out}")
    for pid in user_ollama_pids():
        try:
            os.kill(pid, 15)
        except OSError:
            pass
    if not wait_for(lambda: not api_up(), 15):
        raise RuntimeError("Ollama is still answering: it was started in some other way.")
    return False


def write_remote_unit():
    USER_UNIT_FILE.parent.mkdir(parents=True, exist_ok=True)
    USER_UNIT_FILE.write_text(
        "[Unit]\n"
        "Description=SKAI remote link (127.0.0.1:11434 -> the Ollama of another computer)\n"
        "After=network-online.target\n\n"
        "[Service]\n"
        f"ExecStart={sys.executable} {REMOTE_SCRIPT}\n"
        "Restart=on-failure\n"
        "RestartSec=3\n\n"
        "[Install]\n"
        "WantedBy=default.target\n", encoding="utf-8")


def job_test_remote(job, host, port):
    base = endpoint_url(host, port)
    job.report(None, f"Contacting {host}:{port}…")
    try:
        version = api_version(base, timeout=6)
    except requests.exceptions.ConnectionError:
        raise RuntimeError(f"Nothing answers on {host}:{port}. Check the address, that "
                           "Ollama runs there listening on the network "
                           "(OLLAMA_HOST=0.0.0.0) and that its firewall lets the port through.")
    except requests.exceptions.Timeout:
        raise RuntimeError(f"{host}:{port} does not answer (timeout).")
    except Exception:
        raise RuntimeError(f"{host}:{port} answers, but it is not an Ollama server.")
    return {"version": version, "models": api_models(base, timeout=10)}


def job_connect(job, host, port, password):
    was_enabled = ollama_unit_exists() and (ollama_enabled() or ollama_active())
    cfg = load_remote()
    if not cfg.get("connected"):
        cfg["local_was_enabled"] = was_enabled
    save_remote(cfg)
    try:
        if was_enabled:
            job.report(None, "Turning the local Ollama off…")
            rc, out = run_sudo(password, "systemctl", "disable", "--now", OLLAMA_UNIT)
            if rc != 0:
                raise RuntimeError(f"Could not turn the local Ollama off:\n{out}")
        for pid in user_ollama_pids():
            try:
                os.kill(pid, 15)
            except OSError:
                pass
        systemctl("stop", REMOTE_UNIT, user=True)
        if not wait_for(port_free, 15):
            raise RuntimeError(f"Port {OLLAMA_PORT} is still busy on this computer.")
        job.report(None, f"Linking this computer to {host}:{port}…")
        cfg.update({"host": host, "port": port, "connected": True})
        save_remote(cfg)
        write_remote_unit()
        systemctl("daemon-reload", user=True)
        rc, out = systemctl("enable", "--now", REMOTE_UNIT, user=True)
        if rc != 0 or not wait_for(api_up, 15):
            raise RuntimeError("The link to the other computer did not start"
                               + (f":\n{out}" if out else "."))
    except Exception:
        try:
            job_disconnect(job, password)   # put the local Ollama back
        except Exception:
            pass
        raise
    return True


def job_disconnect(job, password):
    job.report(None, "Removing the link to the other computer…")
    systemctl("disable", "--now", REMOTE_UNIT, user=True)
    cfg = load_remote()
    restore = cfg.get("local_was_enabled", True)
    cfg["connected"] = False
    save_remote(cfg)
    if restore and ollama_unit_exists():
        job.report(None, "Turning the local Ollama back on…")
        wait_for(port_free, 10)
        rc, out = run_sudo(password, "systemctl", "enable", "--now", OLLAMA_UNIT)
        if rc != 0:
            raise RuntimeError(f"The link is removed, but the local Ollama did not start:\n{out}")
        wait_for(api_up, 30)
    return True


# ── jobs of the Setup tab: what the setup wizard installs ─────────────────

def run_stream(job, argv, password=None, timeout=1800):
    """Runs argv (with sudo when password is not None or sudo needs none), passing every output
    line to job.report. Returns (exit code, last lines of output)."""
    if argv[0] == "sudo":
        argv = ["sudo", "-n", *argv[1:]] if password is None else ["sudo", "-S", "-p", "", *argv[1:]]
    log(f"$ {log_cmdline(argv)}" + ("   (stdin hidden)" if password is not None else "")
        + "   (output in the progress lines)", "CMD")
    proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            stdin=subprocess.PIPE, text=True, bufsize=1)
    if password is not None:
        proc.stdin.write(password + "\n")
    proc.stdin.close()
    tail, end = [], time.time() + timeout
    for raw in proc.stdout:
        # install.sh draws its progress bar with \r: keep the last piece
        line = raw.rstrip("\n").split("\r")[-1].strip()
        if not line:
            continue
        tail = (tail + [line])[-12:]
        pct = re.search(r"(\d{1,3}(?:\.\d)?)%", line)
        job.report(min(100, int(float(pct.group(1)))) if pct else None, line[:160])
        if time.time() > end:
            proc.kill()
            log("  → timed out\n" + "\n".join(tail), "ERR")
            return 124, "\n".join(tail + ["(timed out)"])
    proc.wait()
    log(f"  → exit {proc.returncode}" + ("\n" + "\n".join(tail) if proc.returncode else ""),
        "OK" if proc.returncode == 0 else "ERR")
    return proc.returncode, "\n".join(tail)


def sudo_write(password, path, text, mode="644"):
    fd, tmp = tempfile.mkstemp(prefix="skai-manager-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(tmp, 0o644)
        return run_sudo(password, "install", "-D", "-m", mode, tmp, path)
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass


def job_install_ollama(job, password):
    """Same steps as the setup wizard: Ollama's install.sh (also updates/replaces an installed
    Ollama), the Skorpion systemd drop-in, the service on. The models already downloaded stay."""
    job.report(None, "Downloading Ollama's install script…")
    try:
        r = requests.get(OLLAMA_INSTALL_URL, timeout=30)
        r.raise_for_status()
    except Exception as e:
        raise RuntimeError(f"Could not download {OLLAMA_INSTALL_URL}: check the Internet "
                           f"connection and try again.\n\n{e}")
    fd, script = tempfile.mkstemp(prefix="ollama-install-", suffix=".sh")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(r.text)
        os.chmod(script, 0o755)
        job.report(None, "Installing Ollama (this downloads about 1-2 GB)…")
        rc, out = run_stream(job, ["sudo", "sh", script], password)
        if rc != 0:
            raise RuntimeError(f"Ollama's install script failed (exit {rc}):\n{out}")
    finally:
        try:
            os.remove(script)
        except OSError:
            pass
    job.report(None, "Configuring the Ollama service…")
    run_sudo(password, "rm", "-f", f"{OLLAMA_DROPIN_DIR}/override.conf")  # the installer's, all comments
    rc, out = sudo_write(password, OLLAMA_DROPIN, OLLAMA_DROPIN_TEXT)
    if rc != 0:
        raise RuntimeError(f"Could not write {OLLAMA_DROPIN}:\n{out}")
    run_sudo(password, "mkdir", "-p", MODELS_DIR)
    run_sudo(password, "chown", "-R", "ollama:ollama", f"{OLLAMA_HOME}/.ollama")
    run_sudo(password, "systemctl", "daemon-reload")
    rc, out = run_sudo(password, "systemctl", "enable", "--now", OLLAMA_UNIT)
    if rc != 0:
        raise RuntimeError(f"Ollama is installed, but its service did not start:\n{out}")
    job.report(None, "Waiting for Ollama…")
    if not wait_for(api_up, 60):
        raise RuntimeError("Ollama is installed but does not answer yet. Wait a little and "
                           "press Refresh.")
    return True


def job_uninstall_ollama(job, password, delete_models):
    """Removes Ollama as installed by its install.sh. With delete_models also the downloaded
    models and the user 'ollama' (/usr/share/ollama)."""
    job.report(None, "Stopping Ollama…")
    if ollama_unit_exists():
        run_sudo(password, "systemctl", "disable", "--now", OLLAMA_UNIT)
    for pid in user_ollama_pids():
        try:
            os.kill(pid, 15)
        except OSError:
            pass
    job.report(None, "Removing the Ollama files…")
    rc, out = run_sudo(password, "rm", "-rf", "--", *OLLAMA_FILES, *OLLAMA_DIRS)
    if rc != 0:
        raise RuntimeError(f"Could not remove the Ollama files:\n{out}")
    if delete_models:
        job.report(None, "Removing the downloaded models…")
        run_sudo(password, "rm", "-rf", "--", OLLAMA_HOME)
        run_sudo(password, "userdel", "ollama")
        run_sudo(password, "groupdel", "ollama")
    run_sudo(password, "systemctl", "daemon-reload")
    try:
        write_suite_settings([])  # no model: the apps show "AI unavailable"
    except Exception:
        pass
    if shutil.which("ollama"):
        raise RuntimeError(f"An ollama program is still at {shutil.which('ollama')}: it was not "
                           "installed by Ollama's install script, remove it with its package manager.")
    return True


def job_group(job, password, join):
    user = getpass.getuser()
    job.report(None, ("Adding " if join else "Removing ") + user
               + (" to" if join else " from") + f" the group '{SKAI_GROUP}'…")
    argv = ["usermod", "-aG", SKAI_GROUP, user] if join else ["gpasswd", "-d", user, SKAI_GROUP]
    rc, out = run_sudo(password, *argv)
    if rc != 0:
        raise RuntimeError(f"{' '.join(argv[:2])} failed:\n{out}")
    return join


def _package_suffix(name):
    """'.deb', '.pkg.tar.zst' or '.pkg.tar.xz': kept on temporary copies of a package."""
    for suffix in (".pkg.tar.zst", ".pkg.tar.xz", ".deb"):
        if name.endswith(suffix):
            return suffix
    return ""


def job_skaifox_install(job, password, pkg_path=None):
    """Installs (or replaces) skaifox-memory with this system's package manager: from the latest
    skaifox release, or from a package file chosen by the user (no Internet needed)."""
    system = package_system()
    if not system:
        raise RuntimeError("This system has neither apt nor pacman, so SKAI Manager can't install "
                           "skaifox-memory. From the skaifox repository: sudo sh native/install.sh")
    pattern = SKAIFOX_ASSETS[system]
    kind = "a .deb package" if system == "apt" else "an Arch package (.pkg.tar.zst)"
    tmp = None
    try:
        if not pkg_path:
            job.report(None, "Reading the latest skaifox release…")
            try:
                r = requests.get(SKAIFOX_RELEASE_API, timeout=20,
                                 headers={"Accept": "application/vnd.github+json"})
                r.raise_for_status()
                asset = next(a for a in r.json().get("assets", [])
                             if pattern.fullmatch(a.get("name", "")))
            except StopIteration:
                raise RuntimeError(f"The latest skaifox release has no skaifox-memory as {kind}.")
            except Exception as e:
                raise RuntimeError("Could not read the skaifox release: check the Internet "
                                   f"connection, or install from a file.\n\n{e}")
            job.report(None, "Downloading skaifox-memory…")
            fd, tmp = tempfile.mkstemp(prefix="skaifox-memory-", suffix=_package_suffix(asset["name"]))
            with os.fdopen(fd, "wb") as f, \
                    requests.get(asset["browser_download_url"], timeout=60, stream=True) as d:
                d.raise_for_status()
                for chunk in d.iter_content(65536):
                    f.write(chunk)
            pkg_path = tmp
        elif not pattern.fullmatch(os.path.basename(pkg_path)):
            example = ("skaifox-memory_<version>_all.deb" if system == "apt"
                       else "skaifox-memory-<version>-any.pkg.tar.zst")
            raise RuntimeError(f"{os.path.basename(pkg_path)} is not a skaifox-memory package "
                               f"for this system ({example}).")
        # apt reads the file as the user _apt: a copy in /tmp everybody can read
        fd, staged = tempfile.mkstemp(prefix="skaifox-memory-", dir="/tmp",
                                      suffix=_package_suffix(os.path.basename(pkg_path)))
        os.close(fd)
        shutil.copyfile(pkg_path, staged)
        os.chmod(staged, 0o644)
        if system == "apt":
            argv = ["sudo", "env", "DEBIAN_FRONTEND=noninteractive",
                    "apt-get", "install", "-y", "--reinstall", staged]
        else:
            argv = ["sudo", "pacman", "-U", "--noconfirm", staged]
        try:
            job.report(None, "Installing skaifox-memory…")
            rc, out = run_stream(job, argv, password)
        finally:
            os.remove(staged)
        if rc != 0:
            tool = "apt-get install" if system == "apt" else "pacman -U"
            raise RuntimeError(f"{tool} failed (exit {rc}):\n{out}")
        return True
    finally:
        if tmp:
            try:
                os.remove(tmp)
            except OSError:
                pass


def job_skaifox_remove(job, password):
    job.report(None, "Removing skaifox-memory…")
    if package_system() == "pacman":
        rc, out = run_stream(job, ["sudo", "pacman", "-R", "--noconfirm", SKAIFOX_PACKAGE], password)
        if rc != 0:
            raise RuntimeError(f"pacman -R failed (exit {rc}):\n{out}")
        return True
    rc, out = run_stream(job, ["sudo", "env", "DEBIAN_FRONTEND=noninteractive",
                               "apt-get", "remove", "-y", SKAIFOX_PACKAGE], password)
    if rc != 0:
        raise RuntimeError(f"apt-get remove failed (exit {rc}):\n{out}")
    return True


# ──────────────────────────────────────────────────────────────────────────
# QT PLUMBING
# ──────────────────────────────────────────────────────────────────────────

class Job(QtCore.QThread):
    progress = Signal(object, str)   # percent (None = unknown), text
    done = Signal(object)
    failed = Signal(str)

    def __init__(self, fn, *args, parent=None):
        super().__init__(parent)
        self.fn, self.args = fn, args
        self.cancelled = False
        self.response = None
        self._last_shape, self._last_pct = None, None

    def report(self, pct, text):
        self.progress.emit(pct, text)
        # to the log too, without the hundreds of lines of a download: a line when the text says
        # something new (not only new numbers), or when the percentage moved by 10
        shape = re.sub(r"[\d.,]+", "#", text or "")
        if shape != self._last_shape or (pct is not None and (self._last_pct is None
                                                               or abs(pct - self._last_pct) >= 10)):
            self._last_shape, self._last_pct = shape, pct
            log((f"{int(pct)}%  " if pct is not None else "") + (text or ""))

    def cancel(self):
        self.cancelled = True
        try:
            if self.response is not None:
                self.response.close()
        except Exception:
            pass

    def run(self):
        try:
            result = self.fn(self, *self.args)
        except Cancelled:
            log("Cancelled by the user", "WARN")
            self.failed.emit("")
            return
        except Exception as e:
            if self.cancelled:
                log("Cancelled by the user", "WARN")
                self.failed.emit("")
            else:
                log(f"{getattr(self.fn, '__name__', 'job')} failed:\n{traceback.format_exc()}", "ERR")
                self.failed.emit(str(e) or e.__class__.__name__)
            return
        self.done.emit(result)


class ModelCompleter(QtCore.QObject):
    """Search-engine style suggestions for a model name field (SKAI Manager and the setup wizard):
    while the user types, a short list of the Ollama library models most similar to the text opens
    under the field; the arrows or the mouse choose one, Enter or a click takes it (signal picked).
    The library list is downloaded once, in the background, and shared by every field."""
    picked = Signal(str)
    index = None                 # library_index(), once downloaded
    _job = None                  # the download (kept referenced while its thread runs)
    _tried = 0.0                 # when the last download started (no retry storm when offline)

    def __init__(self, edit, rows=8):
        super().__init__(edit)
        self.edit, self.rows = edit, rows
        self.model = QtGui.QStandardItemModel(self)
        self.completer = QtWidgets.QCompleter(self)
        self.completer.setModel(self.model)
        self.completer.setWidget(edit)
        self.completer.setCompletionMode(QtWidgets.QCompleter.CompletionMode.UnfilteredPopupCompletion)
        self.completer.setCompletionRole(Qt.ItemDataRole.UserRole)   # the model name, not the row text
        self.completer.setMaxVisibleItems(rows)
        self.completer.activated[str].connect(self._activated)
        self.completer.highlighted[str].connect(edit.setText)        # arrows: the name goes in the field
        edit.textEdited.connect(self._suggest)
        self._enter = False      # the choice came with Enter: the field's own Enter then searches
        self.completer.popup().installEventFilter(self)   # runs before QCompleter's own filter
        self._load()

    def eventFilter(self, obj, event):
        if event.type() == QtCore.QEvent.Type.KeyPress and \
                event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._enter = True
        return False

    def _load(self):
        job = ModelCompleter._job
        if ModelCompleter.index is None and (job is None or not job.isRunning()) \
                and time.time() - ModelCompleter._tried > 60:
            ModelCompleter._tried = time.time()
            job = ModelCompleter._job = Job(lambda _job: library_index())
            job.start()
        if job is not None and job.isRunning():
            job.done.connect(self._loaded)

    @QtCore.Slot(object)
    def _loaded(self, index):
        ModelCompleter.index = index
        if self.edit.hasFocus() and self.edit.text().strip():
            self._suggest(self.edit.text())

    def _suggest(self, text):
        if ModelCompleter.index is None:
            self._load()             # no list yet (offline?): the SEARCH button still works
            return
        found = rank_models(ModelCompleter.index, text, self.rows)
        self.model.clear()
        for cand, entry in found:
            extra = ([" ".join(entry["sizes"])] if ":" not in cand and entry["sizes"] else []) \
                + ([", ".join(entry["caps"])] if entry["caps"] else [])
            item = QtGui.QStandardItem("   ·   ".join([cand] + extra))
            item.setData(cand, Qt.ItemDataRole.UserRole)
            self.model.appendRow(item)
        popup = self.completer.popup()
        if not found:
            popup.hide()
            return
        c = PALETTES[skcommon.load_theme()]
        popup.setStyleSheet(
            f"QListView {{ background-color: {c['bg2']}; color: {c['text']}; font-family: {FONT}; "
            f"font-size: 12px; border: 1px solid {c['accent']}; padding: 2px; }}"
            f"QListView::item {{ padding: 5px 8px; }}"
            f"QListView::item:selected {{ background-color: {c['accent']}; color: {c['on_accent']}; }}")
        self.completer.complete()

    def _activated(self, text):
        self.edit.setText(text)
        if self._enter:          # QCompleter passes Enter on to the field: returnPressed follows
            self._enter = False
            return
        self.picked.emit(text)


def stylesheet(theme):
    c = PALETTES[theme]
    return f"""
QWidget {{ background-color: {c['bg']}; color: {c['text']}; font-family: {FONT}; font-size: 12px; }}
QLabel {{ background: transparent; }}
QLabel#title {{ color: {c['accent']}; font-size: 24px; font-weight: bold; letter-spacing: 4px; }}
QLabel#subtitle {{ color: {c['dim']}; font-size: 11px; letter-spacing: 2px; }}
QLabel#section {{ color: {c['accent2']}; font-size: 12px; font-weight: bold; letter-spacing: 1px; }}
QLabel#muted {{ color: {c['muted']}; }}
QLabel#error {{ color: {c['red']}; }}
QLabel#ok {{ color: {c['green']}; }}
QLabel#statKey {{ color: {c['dim']}; font-size: 10px; letter-spacing: 1px; }}
QLabel#statValue {{ font-size: 13px; font-weight: bold; }}
QLabel#statValue[tone="ok"] {{ color: {c['green']}; }}
QLabel#statValue[tone="off"] {{ color: {c['red']}; }}
QLabel#statValue[tone="remote"] {{ color: {c['blue']}; }}
QLabel#bigState {{ font-size: 20px; font-weight: bold; letter-spacing: 2px; }}
QLabel#bigState[tone="ok"] {{ color: {c['green']}; }}
QLabel#bigState[tone="off"] {{ color: {c['red']}; }}
QLabel#bigState[tone="remote"] {{ color: {c['blue']}; }}
QLabel#modelName {{ font-size: 13px; font-weight: bold; }}
QLabel#small {{ color: {c['muted']}; font-size: 11px; }}
QLabel#hw {{ color: {c['accent2']}; font-size: 10px; }}
QFrame#stat, QFrame#row, QFrame#card {{
    background-color: {c['bg2']}; border: 1px solid {c['border']}; border-radius: 6px; }}
QFrame#card:hover {{ border-color: {c['accent']}; }}
QFrame#card[installed="true"] {{ border: 1px solid {c['green']}; }}
QFrame#card:disabled {{ border-color: {c['border']}; }}
QFrame#note {{ background-color: {c['bg2']}; border: 1px solid {c['border']};
    border-left: 3px solid {c['accent']}; border-radius: 4px; }}
QFrame#warn {{ background-color: {c['bg2']}; border: 1px solid {c['red']};
    border-left: 3px solid {c['red']}; border-radius: 4px; }}
QFrame#stat *, QFrame#row *, QFrame#card *, QFrame#note *, QFrame#warn * {{
    background: transparent; border: none; }}
QFrame#row QPushButton#danger {{ border: 1px solid {c['border']}; padding: 4px 14px; }}
QFrame#row QPushButton#danger:hover {{ border-color: {c['red']}; }}
QLabel#inUse, QLabel#badge_default {{ color: {c['accent']}; border: 1px solid {c['accent']};
    border-radius: 3px; padding: 1px 6px; font-size: 10px; font-weight: bold; letter-spacing: 1px; }}
QLabel#badge_light {{ color: {c['green']}; border: 1px solid {c['green']}; border-radius: 3px;
    padding: 1px 6px; font-size: 10px; font-weight: bold; letter-spacing: 1px; }}
QLabel#badge_balanced {{ color: {c['blue']}; border: 1px solid {c['blue']}; border-radius: 3px;
    padding: 1px 6px; font-size: 10px; font-weight: bold; letter-spacing: 1px; }}
QLabel#badge_advanced {{ color: #cc88ff; border: 1px solid #cc88ff; border-radius: 3px;
    padding: 1px 6px; font-size: 10px; font-weight: bold; letter-spacing: 1px; }}
QLabel#badge_max {{ color: {c['red']}; border: 1px solid {c['red']}; border-radius: 3px;
    padding: 1px 6px; font-size: 10px; font-weight: bold; letter-spacing: 1px; }}
QFrame#card QLabel#badge_light, QFrame#card QLabel#badge_balanced, QFrame#card QLabel#badge_default,
QFrame#card QLabel#badge_advanced, QFrame#card QLabel#badge_max {{ border-width: 1px; border-style: solid; }}
QPushButton#primary {{ background-color: {c['accent']}; color: {c['on_accent']}; border: none;
    border-radius: 4px; padding: 9px 22px; font-weight: bold; letter-spacing: 1px; }}
QPushButton#primary:hover {{ background-color: {c['accent2']}; }}
QPushButton#primary:disabled {{ background-color: {c['disabled']}; color: {c['dim']}; }}
QPushButton, QPushButton#secondary {{ background-color: transparent; color: {c['muted']};
    border: 1px solid {c['border']}; border-radius: 4px; padding: 8px 18px; letter-spacing: 1px; }}
QPushButton:hover, QPushButton#secondary:hover {{ border-color: {c['accent']}; color: {c['text']}; }}
QPushButton:disabled {{ color: {c['disabled']}; border-color: {c['border']}; }}
QPushButton#danger {{ color: {c['red']}; }}
QPushButton#danger:hover {{ border-color: {c['red']}; color: {c['red']}; }}
QPushButton#variant {{ padding: 5px 12px; color: {c['blue']}; }}
QPushButton#theme {{ padding: 6px 14px; font-size: 11px; }}
QPushButton#gear {{ background-color: transparent; color: {c['dim']}; border: 1px solid {c['border']};
    border-radius: 4px; padding: 2px 10px; font-size: 18px; }}
QPushButton#gear:hover {{ border-color: {c['accent']}; color: {c['text']}; }}
QPushButton#gear:checked {{ border-color: {c['accent']}; color: {c['accent']}; }}
QToolTip {{ background-color: {c['bg2']}; color: {c['text']}; border: 1px solid {c['accent']};
    padding: 4px 8px; font-size: 11px; }}
QFrame#log_panel {{ background-color: {c['bg2']}; border: 1px solid {c['border']}; border-radius: 6px; }}
QFrame#log_panel QLabel {{ background: transparent; }}
QPlainTextEdit#log_view {{ background-color: {c['bg']}; color: {c['text']}; border: 1px solid {c['border']};
    border-radius: 4px; font-family: {FONT}; font-size: 11px;
    selection-background-color: {c['accent']}; selection-color: {c['on_accent']}; }}
QPushButton#secondary:disabled, QPushButton#danger:disabled, QPushButton#variant:disabled,
QPushButton#theme:disabled, QFrame#row QPushButton#danger:disabled {{
    color: {c['dim']}; border-color: {c['border']}; }}
QFrame#card[off="true"] QLabel#modelName, QFrame#card[off="true"] QLabel#small {{ color: {c['dim']}; }}
QLineEdit {{ background-color: {c['bg2']}; color: {c['text']}; border: 1px solid {c['border']};
    border-radius: 4px; padding: 8px 12px; font-size: 13px; selection-background-color: {c['accent']}; }}
QLineEdit:focus {{ border-color: {c['accent']}; }}
QComboBox {{ background-color: {c['bg']}; color: {c['text']}; border: 1px solid {c['border']};
    border-radius: 4px; padding: 6px 10px; }}
QComboBox:hover, QComboBox:focus {{ border-color: {c['accent']}; }}
QComboBox:disabled {{ color: {c['dim']}; }}
QComboBox QAbstractItemView {{ background-color: {c['bg2']}; color: {c['text']};
    border: 1px solid {c['border']}; selection-background-color: {c['select']}; selection-color: {c['text']}; }}
QFrame#row QComboBox {{ background-color: {c['bg']}; border: 1px solid {c['border']}; }}
QListWidget {{ background-color: {c['bg2']}; border: 1px solid {c['border']}; border-radius: 4px;
    padding: 4px; outline: none; }}
QListWidget::item {{ padding: 6px 8px; border-radius: 3px; }}
QListWidget::item:hover {{ background-color: {c['hover']}; }}
QListWidget::item:selected {{ background-color: {c['select']}; color: {c['text']}; }}
QTabWidget::pane {{ border: none; }}
QTabBar {{ qproperty-drawBase: 0; }}
QTabBar::tab {{ background: transparent; color: {c['dim']}; padding: 9px 22px; border: none;
    border-bottom: 2px solid transparent; font-weight: bold; letter-spacing: 1px; }}
QTabBar::tab:selected {{ color: {c['accent']}; border-bottom: 2px solid {c['accent']}; }}
QTabBar::tab:hover {{ color: {c['text']}; }}
QProgressBar {{ background-color: {c['bg2']}; border: 1px solid {c['border']}; border-radius: 3px; }}
QProgressBar::chunk {{ background-color: {c['accent']}; border-radius: 3px; }}
QScrollArea, QScrollArea > QWidget > QWidget {{ border: none; background: transparent; }}
QScrollBar:vertical {{ background: {c['bg']}; width: 10px; margin: 0; }}
QScrollBar::handle:vertical {{ background: {c['border']}; border-radius: 4px; min-height: 30px; }}
QScrollBar::handle:vertical:hover {{ background: {c['accent']}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; }}
QToolTip {{ background-color: {c['bg2']}; color: {c['text']}; border: 1px solid {c['accent']}; padding: 6px; }}
QMessageBox, QDialog {{ background-color: {c['bg']}; }}
"""


def label(text, obj=None, wrap=False, rich=False):
    w = QtWidgets.QLabel(text)
    if obj:
        w.setObjectName(obj)
    if wrap:
        w.setWordWrap(True)
    if rich:
        w.setTextFormat(Qt.TextFormat.RichText)
    else:
        w.setTextFormat(Qt.TextFormat.PlainText)
    return w


def button(text, obj=None, slot=None):
    b = QtWidgets.QPushButton(text)
    if obj:
        b.setObjectName(obj)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    if slot:
        b.clicked.connect(slot)
    return b


def note(html_text, obj="note"):
    f = QtWidgets.QFrame()
    f.setObjectName(obj)
    lay = QtWidgets.QVBoxLayout(f)
    lay.setContentsMargins(14, 10, 14, 10)
    lbl = label(html_text, wrap=True, rich=True)
    lbl.setOpenExternalLinks(False)
    lay.addWidget(lbl)
    f.text_label = lbl
    return f


def repolish(w):
    w.style().unpolish(w)
    w.style().polish(w)


def clear_layout(layout):
    while layout.count():
        item = layout.takeAt(0)
        if item.widget():
            item.widget().deleteLater()
        elif item.layout():
            clear_layout(item.layout())


class ClickFrame(QtWidgets.QFrame):
    clicked = Signal()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.isEnabled() \
                and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()
        super().mouseReleaseEvent(event)


class PasswordDialog(QtWidgets.QDialog):
    """Asks for the user's password (sudo), like the setup wizard did."""

    def __init__(self, parent, reason):
        super().__init__(parent)
        self.setWindowTitle("Authentication required")
        self.setModal(True)
        self.setMinimumWidth(420)
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(24, 20, 24, 18)
        lay.setSpacing(12)
        lay.addWidget(label("🔒  Authentication required", "section"))
        lay.addWidget(label(reason + "\nEnter your user password.", "muted", wrap=True))
        self.edit = QtWidgets.QLineEdit()
        self.edit.setEchoMode(QtWidgets.QLineEdit.EchoMode.Password)
        self.edit.setPlaceholderText("Password…")
        lay.addWidget(self.edit)
        self.err = label("Wrong password, try again.", "error")
        self.err.hide()
        lay.addWidget(self.err)
        row = QtWidgets.QHBoxLayout()
        row.addStretch()
        row.addWidget(button("Cancel", "secondary", self.reject))
        ok = button("Confirm", "primary", self._check)
        ok.setDefault(True)
        row.addWidget(ok)
        lay.addLayout(row)
        self.edit.returnPressed.connect(self._check)
        self.password = None

    def _check(self):
        pwd = self.edit.text()
        LOG.secret(pwd)        # before anything uses it: it never reaches the log
        if pwd:
            QtWidgets.QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            ok = sudo_password_ok(pwd)
            QtWidgets.QApplication.restoreOverrideCursor()
            if ok:
                self.password = pwd
                self.accept()
                return
        self.err.show()
        self.edit.clear()
        self.edit.setFocus()


# ──────────────────────────────────────────────────────────────────────────
# MAIN WINDOW
# ──────────────────────────────────────────────────────────────────────────

class SkaiManager(QtWidgets.QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(WINDOW_TITLE)
        self.theme = skcommon.load_theme()
        self.state = None
        self.busy_job = None          # the one action running (download, remove …)
        self.side_jobs = set()        # searches, checks, refreshes
        self.remote_test = None       # (host, port, result) of the last good test
        self.resize(960, 760)
        self.setMinimumSize(780, 560)
        self._build()
        self._apply_theme()
        # the theme switched in another SKAI app (launcher, guide …) changes here at once
        self._theme_watch = skcommon.watch_theme(self, self.follow_theme)
        self.refresh()

    # ── layout ─────────────────────────────────────────────────────────────
    def _build(self):
        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(28, 22, 28, 18)
        root.setSpacing(12)

        header = QtWidgets.QHBoxLayout()
        header.addWidget(label("SKAI MANAGER", "title"))
        header.addStretch()
        self.btn_refresh = button("↻  REFRESH", "theme", self.refresh)
        self.btn_refresh.setToolTip("Read the state again (F5)")
        header.addWidget(self.btn_refresh)
        self.btn_log = button("⚙", "gear", self.toggle_log)     # same place as in the setup wizard
        self.btn_log.setCheckable(True)
        self.btn_log.setToolTip("Log  (Ctrl+L)")
        header.addWidget(self.btn_log)
        self.btn_theme = button("", "theme", self.toggle_theme)
        self.btn_theme.setToolTip("Switch between the dark and the light theme (Ctrl+T)")
        header.addWidget(self.btn_theme)
        root.addLayout(header)
        sub = label("SKORPION_OS  ·  LOCAL AI MODELS AND SERVICE", "subtitle")
        root.addWidget(sub)

        stats = QtWidgets.QHBoxLayout()
        stats.setSpacing(10)
        self.stat_where = self._stat(stats, "AI RUNS ON")
        self.stat_ollama = self._stat(stats, "OLLAMA")
        self.stat_model = self._stat(stats, "AUTOMATIC MODEL")
        root.addLayout(stats)

        self.tabs = QtWidgets.QTabWidget()
        self.tabs.setDocumentMode(True)
        self.apps_index = self.tabs.addTab(self._apps_tab(), "APPS")
        self.models_index = self.tabs.addTab(self._models_tab(), "MODELS")
        self.tabs.addTab(self._service_tab(), "ON / OFF")
        self.remote_index = self.tabs.addTab(self._remote_tab(), "REMOTE PC")
        self.setup_index = self.tabs.addTab(self._setup_tab(), "SETUP")
        self._setup_shown = False     # opened by itself once when Ollama is missing
        self.tabs.currentChanged.connect(lambda i: log(f"Tab: {self.tabs.tabText(i)}"))
        # the tabs, and on their right the LOG panel when it is open
        body = QtWidgets.QHBoxLayout()
        body.setSpacing(16)
        body.addWidget(self.tabs, 2)
        self.log_panel = self._log_panel()
        self.log_panel.hide()
        body.addWidget(self.log_panel, 1)
        root.addLayout(body, 1)

        # progress of the running action
        self.progress_box = QtWidgets.QWidget()
        pl = QtWidgets.QVBoxLayout(self.progress_box)
        pl.setContentsMargins(0, 0, 0, 0)
        pl.setSpacing(4)
        prow = QtWidgets.QHBoxLayout()
        self.progress_label = label("", "muted")
        prow.addWidget(self.progress_label, 1)
        self.btn_cancel = button("Cancel", "secondary", self.cancel_job)
        prow.addWidget(self.btn_cancel)
        pl.addLayout(prow)
        self.progress_bar = QtWidgets.QProgressBar()
        self.progress_bar.setFixedHeight(8)
        self.progress_bar.setTextVisible(False)
        pl.addWidget(self.progress_bar)
        self.progress_box.hide()
        root.addWidget(self.progress_box)

        QtGui.QShortcut(QtGui.QKeySequence("Ctrl+T"), self, self.toggle_theme)
        QtGui.QShortcut(QtGui.QKeySequence("Ctrl+L"), self, self.toggle_log)
        QtGui.QShortcut(QtGui.QKeySequence("F5"), self, self.refresh)
        QtGui.QShortcut(QtGui.QKeySequence("Ctrl+Q"), self, self.close)

    def _stat(self, row, title):
        f = QtWidgets.QFrame()
        f.setObjectName("stat")
        lay = QtWidgets.QVBoxLayout(f)
        lay.setContentsMargins(14, 8, 14, 8)
        lay.setSpacing(2)
        lay.addWidget(label(title, "statKey"))
        value = label("…", "statValue")
        lay.addWidget(value)
        row.addWidget(f, 1)
        return value

    @staticmethod
    def _scroll(inner):
        area = QtWidgets.QScrollArea()
        area.setWidgetResizable(True)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        area.setWidget(inner)
        return area

    def _apps_tab(self):
        page = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(page)
        lay.setContentsMargins(4, 14, 12, 8)
        lay.setSpacing(10)

        top = QtWidgets.QFrame()
        top.setObjectName("row")
        tl = QtWidgets.QHBoxLayout(top)
        tl.setContentsMargins(16, 12, 14, 12)
        texts = QtWidgets.QVBoxLayout()
        texts.setSpacing(2)
        texts.addWidget(label("SKAI IN ALL APPS", "modelName"))
        self.all_text = label("", "small", wrap=True)
        texts.addWidget(self.all_text)
        tl.addLayout(texts, 1)
        self.btn_all = button("", "primary", self.toggle_all_apps)
        self.btn_all.setToolTip("Turn the SKAI features of every app on or off")
        tl.addWidget(self.btn_all, 0, Qt.AlignmentFlag.AlignVCenter)
        lay.addWidget(top)

        lay.addSpacing(4)
        lay.addWidget(label("APPS THAT USE SKAI", "section"))
        self.apps_box = QtWidgets.QVBoxLayout()
        self.apps_box.setSpacing(6)
        lay.addLayout(self.apps_box)
        lay.addWidget(note(
            "ⓘ  <b>Automatic</b> = the installed model with the most parameters, as before. "
            "A change counts the next time the app uses SKAI (browser extensions: after the browser "
            "restarts). An app appears here once it is "
            "installed (some only after their first start). Get more models in the MODELS tab."))
        lay.addStretch()
        return self._scroll(page)

    def _models_tab(self):
        page = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(page)
        lay.setContentsMargins(4, 14, 12, 8)
        lay.setSpacing(10)

        self.installed_title = label("INSTALLED MODELS", "section")
        lay.addWidget(self.installed_title)
        self.installed_box = QtWidgets.QVBoxLayout()
        self.installed_box.setSpacing(6)
        lay.addLayout(self.installed_box)
        lay.addWidget(note("ⓘ  " + MODELS_NOTE))

        lay.addSpacing(6)
        lay.addWidget(label("SKAI'S DEFAULT MODELS", "section"))
        grid = QtWidgets.QGridLayout()
        grid.setSpacing(8)
        self.cards = {}
        for i, (tag, name, size, badge, desc, hw) in enumerate(MODELS):
            card = ClickFrame()
            card.setObjectName("card")
            card.setCursor(Qt.CursorShape.PointingHandCursor)
            card.setToolTip(f"{desc}\n\n{hw}\n\nClick to download {tag}.")
            cl = QtWidgets.QVBoxLayout(card)
            cl.setContentsMargins(12, 10, 12, 10)
            cl.setSpacing(4)
            cl.addWidget(label(name, "modelName"))
            b = label(badge, BADGE_IDS[i])
            b.setAlignment(Qt.AlignmentFlag.AlignCenter)
            brow = QtWidgets.QHBoxLayout()
            brow.addWidget(b)
            brow.addStretch()
            cl.addLayout(brow)
            state = label(size, "small")
            cl.addWidget(state)
            card.state_label = state
            card.size_text = size
            card.clicked.connect(lambda t=tag: self.request_download(t))
            grid.addWidget(card, 0, i)
            self.cards[tag] = card
        lay.addLayout(grid)
        self.qwen_hint = label("Hover a card for details. Click it to download that model.", "small")
        lay.addWidget(self.qwen_hint)

        lay.addSpacing(6)
        lay.addWidget(label("EMBEDDING MODELS  ·  SEARCH BY MEANING", "section"))
        lay.addWidget(label(
            "They turn text into numbers, so an app can find notes by their meaning and not only by "
            "their words (sk_notes: \"meeting\" also finds \"appointment\"). They can't chat. "
            "The setup wizard offers them after the chat model.", "small", wrap=True))
        egrid = QtWidgets.QGridLayout()
        egrid.setSpacing(8)
        for i, (tag, text) in enumerate(EMBED_MODELS):
            parts = [p.strip() for p in text.split("·")]
            card = ClickFrame()
            card.setObjectName("card")
            card.setCursor(Qt.CursorShape.PointingHandCursor)
            card.setToolTip(f"{text}\n\nClick to download {tag}.")
            cl = QtWidgets.QVBoxLayout(card)
            cl.setContentsMargins(12, 10, 12, 10)
            cl.setSpacing(4)
            cl.addWidget(label(parts[0], "modelName", wrap=True))
            cl.addWidget(label("  ·  ".join(parts[1:2] + parts[3:]), "small", wrap=True))
            size = parts[2] if len(parts) > 2 else ""
            state = label(size, "small")
            cl.addWidget(state)
            card.state_label = state
            card.size_text = size
            card.clicked.connect(lambda t=tag: self.request_download(t))
            egrid.addWidget(card, 0, i)
            self.cards[tag] = card
        lay.addLayout(egrid)

        lay.addSpacing(6)
        lay.addWidget(label("VISION MODEL  ·  WHAT IS IN YOUR PHOTOS", "section"))
        lay.addWidget(label(
            "The gallery (sk_images) finds your photos and proposes albums by what they show. One model does it, "
            "on this computer only and without Ollama. Click it to download it, or to remove it.",
            "small", wrap=True))
        vrow = QtWidgets.QGridLayout()
        vrow.setSpacing(8)
        self.vision_card = card = ClickFrame()
        card.setObjectName("card")
        card.setCursor(Qt.CursorShape.PointingHandCursor)
        card.setToolTip(f"{skai_vision.ABOUT}\n\n{skai_vision.HARDWARE}\n\nClick to download or remove it.")
        cl = QtWidgets.QVBoxLayout(card)
        cl.setContentsMargins(12, 10, 12, 10)
        cl.setSpacing(4)
        cl.addWidget(label(skai_vision.NAME, "modelName", wrap=True))
        cl.addWidget(label(skai_vision.BADGE, BADGE_IDS[TIERS.index(skai_vision.BADGE)]),
                     alignment=Qt.AlignmentFlag.AlignLeft)
        card.state_label = label(skai_vision.size_text(), "small")
        cl.addWidget(card.state_label)
        card.clicked.connect(self.click_vision)
        vrow.addWidget(card, 0, 0)
        for col in range(3):
            vrow.setColumnStretch(col, 1)
        lay.addLayout(vrow)
        self.btn_vision_old = button("", "secondary", self.remove_old_vision)
        self.btn_vision_old.setToolTip("Qwen 3.5, Gemma 4 or Mirage: they described the photos before, no app uses them now.")
        self.btn_vision_old.hide()
        lay.addWidget(self.btn_vision_old, alignment=Qt.AlignmentFlag.AlignLeft)

        lay.addSpacing(6)
        lay.addWidget(label("FIND A MODEL BY NAME", "section"))
        lay.addWidget(label("Any model of the Ollama library (ollama.com/library), e.g. "
                            "llama3.2, mistral, gemma3, phi4, or an exact name such as "
                            "qwen2.5:7b. Pick a suggestion with the arrows or the mouse, then Enter: "
                            "a model with more versions shows them under the field (1b, 3b, 8b…), "
                            "click the one to download.", "small", wrap=True))
        self.search_edit = QtWidgets.QLineEdit()
        self.search_edit.setPlaceholderText("Model name…  (Enter to download it)")
        self.search_edit.returnPressed.connect(self.download_by_name)
        self.search_edit.textEdited.connect(lambda _t: QtCore.QTimer.singleShot(0, self._check_list))
        self.search_edit.textEdited.connect(lambda _t: self.version_box.hide())
        self.suggest = ModelCompleter(self.search_edit)   # the suggestions are the only list
        self.suggest.picked.connect(lambda _name: self.download_by_name())
        lay.addWidget(self.search_edit)
        self.search_status = label("", "small", wrap=True)
        lay.addWidget(self.search_status)
        # the versions of the chosen model, one button each (as in Skorpion OS 4.0)
        self.version_box = QtWidgets.QWidget()
        vl = QtWidgets.QVBoxLayout(self.version_box)
        vl.setContentsMargins(0, 0, 0, 0)
        vl.setSpacing(6)
        self.version_title = label("", "muted", wrap=True)
        vl.addWidget(self.version_title)
        self.version_row = QtWidgets.QHBoxLayout()
        self.version_row.setSpacing(6)
        vl.addLayout(self.version_row)
        self.version_box.hide()
        lay.addWidget(self.version_box)
        lay.addStretch()
        return self._scroll(page)

    def _service_tab(self):
        page = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(page)
        lay.setContentsMargins(4, 18, 12, 8)
        lay.setSpacing(14)
        lay.addWidget(label("LOCAL OLLAMA SERVICE", "section"))
        self.service_state = label("…", "bigState")
        lay.addWidget(self.service_state)
        self.service_text = label("", "muted", wrap=True)
        lay.addWidget(self.service_text)
        row = QtWidgets.QHBoxLayout()
        self.btn_service = button("", "primary", self.toggle_service)
        row.addWidget(self.btn_service)
        row.addStretch()
        lay.addLayout(row)
        lay.addWidget(note(
            "<b>Turn off</b> stops Ollama and frees the memory it uses: the models stay on "
            "disk and nothing has to be downloaded again. It stays off after a restart, until "
            "you turn it on here. While it is off the SKAI features of the Skorpion apps "
            "(launcher assistant, Firefox extension, AI sidebars) don't work.<br><br>"
            "<b>Remove</b> (in the Models tab) deletes a model from disk: to use it again "
            "it has to be downloaded again."))

        lay.addSpacing(10)
        lay.addWidget(label("VISION MODEL", "section"))
        self.vision_state = label("…", "bigState")
        lay.addWidget(self.vision_state)
        self.vision_text = label("", "muted", wrap=True)
        lay.addWidget(self.vision_text)
        row = QtWidgets.QHBoxLayout()
        self.btn_vision_engine = button("", "primary", self.toggle_vision_engine)
        row.addWidget(self.btn_vision_engine)
        row.addStretch()
        lay.addLayout(row)
        lay.addWidget(note(
            "It is apart from Ollama and is not a service: the gallery loads it only while there are new "
            "pictures to look at or you search, then frees the memory. <b>Turn off</b>: new pictures are not "
            "looked at. The model and what is already done stay."))
        lay.addStretch()
        return self._scroll(page)

    def _remote_tab(self):
        page = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(page)
        lay.setContentsMargins(4, 18, 12, 8)
        lay.setSpacing(12)
        lay.addWidget(label("USE THE AI OF ANOTHER COMPUTER", "section"))
        lay.addWidget(note(
            "<b>⚠  FOR EXPERIENCED USERS — this requires technical knowledge.</b><br><br>"
            "The other computer must run Ollama listening on the network "
            "(<code>OLLAMA_HOST=0.0.0.0</code> in its service), with its firewall letting the "
            "port through (11434 by default) and the model you want already downloaded there. "
            "For the Firefox extension it also needs <code>OLLAMA_ORIGINS=*</code>.<br><br>"
            "While connected, the local Ollama is turned off and <b>every</b> Skorpion app sends "
            "its requests, and so your texts, to that computer. The connection is "
            "<b>not encrypted</b>: use it only on a network you trust (your home LAN or a VPN). "
            "The other computer must stay on, or the SKAI features stop working.", "warn"))
        lay.addWidget(label("Address of the other computer (IP or name, optional :port)", "muted"))
        row = QtWidgets.QHBoxLayout()
        self.remote_edit = QtWidgets.QLineEdit()
        self.remote_edit.setPlaceholderText("e.g. 192.168.1.20  or  workstation.lan:11434")
        self.remote_edit.textEdited.connect(self._remote_edited)
        self.remote_edit.returnPressed.connect(self.test_remote)
        row.addWidget(self.remote_edit, 1)
        self.btn_test = button("TEST", "secondary", self.test_remote)
        row.addWidget(self.btn_test)
        lay.addLayout(row)
        self.remote_result = label("", "muted", wrap=True)
        lay.addWidget(self.remote_result)
        brow = QtWidgets.QHBoxLayout()
        self.btn_connect = button("CONNECT", "primary", self.connect_remote)
        brow.addWidget(self.btn_connect)
        self.btn_disconnect = button("DISCONNECT  ·  USE THIS COMPUTER AGAIN", "secondary",
                                     self.disconnect_remote)
        brow.addWidget(self.btn_disconnect)
        brow.addStretch()
        lay.addLayout(brow)
        self.remote_state = label("", "muted", wrap=True)
        lay.addWidget(self.remote_state)
        lay.addStretch()
        return self._scroll(page)

    def _setup_row(self, lay, title, text):
        """A component of the Setup tab: name, state, explanation, a row for its buttons."""
        f = QtWidgets.QFrame()
        f.setObjectName("row")
        fl = QtWidgets.QVBoxLayout(f)
        fl.setContentsMargins(16, 12, 14, 12)
        fl.setSpacing(6)
        top = QtWidgets.QHBoxLayout()
        top.addWidget(label(title, "modelName"))
        top.addStretch()
        state = label("…", "statValue")
        top.addWidget(state)
        fl.addLayout(top)
        fl.addWidget(label(text, "small", wrap=True))
        buttons = QtWidgets.QHBoxLayout()
        buttons.setSpacing(8)
        fl.addLayout(buttons)
        f.state_label = state
        f.buttons = buttons
        lay.addWidget(f)
        return f

    @staticmethod
    def _setup_button(row, text, obj, slot, tip):
        b = button(text, obj, slot)
        b.setObjectName(obj)
        b.setToolTip(tip)
        b.setProperty("setup", True)
        row.buttons.addWidget(b)
        return b

    def _setup_tab(self):
        page = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(page)
        lay.setContentsMargins(4, 14, 12, 8)
        lay.setSpacing(10)
        lay.addWidget(label("WHAT THE SKAI SETUP WIZARD INSTALLS", "section"))
        lay.addWidget(note(
            "The setup wizard runs once, at the first login, and then deletes itself. Everything it "
            "installs can be installed, replaced or removed here at any time: also when you skipped "
            "the wizard or had no Internet connection then. Installing and replacing need Internet; "
            "removing does not."))

        self.row_ollama = self._setup_row(
            lay, "Ollama  ·  the local AI engine",
            "Runs the AI models on this computer for every Skorpion app. Install also sets the "
            "Skorpion service options (only this computer can reach it, Firefox extension allowed). "
            "Replace downloads the latest version over the installed one: the models stay.")
        self.btn_ollama_install = self._setup_button(
            self.row_ollama, "INSTALL", "primary", self.install_ollama,
            "Download Ollama from ollama.com and install it (needs Internet and your password)")
        self.btn_ollama_uninstall = self._setup_button(
            self.row_ollama, "UNINSTALL", "danger", self.uninstall_ollama,
            "Remove Ollama from this computer (you choose whether the models go too)")
        self.row_ollama.buttons.addStretch()

        self.row_model = self._setup_row(
            lay, "Chat model",
            "The models the SKAI features talk with. Download or remove them in the MODELS tab; "
            "choose which one each app uses in the APPS tab.")
        self._setup_button(self.row_model, "OPEN THE MODELS TAB", "secondary",
                           lambda: self.tabs.setCurrentIndex(self.models_index), "Go to the MODELS tab")
        self.row_model.buttons.addStretch()

        self.row_embed = self._setup_row(
            lay, "Embedding model  ·  add-on",
            "Lets SKAI search your notes by meaning, not only by their words (sk_notes: "
            "\"meeting\" also finds \"appointment\"). The wizard offers it after the chat model. "
            "Download or remove it in the MODELS tab; turn it off for an app in the APPS tab.")
        self._setup_button(self.row_embed, "OPEN THE MODELS TAB", "secondary",
                           lambda: self.tabs.setCurrentIndex(self.models_index), "Go to the MODELS tab")
        self.row_embed.buttons.addStretch()

        self.row_vision = self._setup_row(
            lay, "Vision model  ·  add-on",
            "The gallery (sk_images) finds your photos by what they show. The wizard offers it after the chat "
            "model. It works without Ollama. Download or remove it in the MODELS tab.")
        self._setup_button(self.row_vision, "OPEN THE MODELS TAB", "secondary",
                           lambda: self.tabs.setCurrentIndex(self.models_index), "Go to the MODELS tab")
        self.row_vision.buttons.addStretch()

        self.row_group = self._setup_row(
            lay, "SKAI_ Memory access",
            "SKAI_ Memory is the memory the SKAI apps share (installed with sk_notes). Only the "
            f"members of the group '{SKAI_GROUP}' may write it; a change counts from the next login.")
        self.btn_group = self._setup_button(
            self.row_group, "", "primary", self.toggle_group,
            f"Add yourself to, or remove yourself from, the group '{SKAI_GROUP}'")
        self.row_group.buttons.addStretch()

        self.row_fox = self._setup_row(
            lay, "Memory link of SKAI for Firefox  ·  skaifox-memory",
            "A small helper program that lets the SKAI extension of Firefox read and write SKAI_ "
            "Memory. Install and Replace take the newest one from the skaifox release on GitHub; "
            "From a file installs a skaifox-memory package you already have, .deb on Debian or "
            ".pkg.tar.zst on Arch (no Internet). "
            "Restart Firefox afterwards.")
        self.btn_fox_install = self._setup_button(
            self.row_fox, "INSTALL", "primary", lambda: self.install_skaifox(False),
            "Download skaifox-memory from the latest skaifox release and install it")
        self.btn_fox_file = self._setup_button(
            self.row_fox, "FROM A FILE…", "secondary", lambda: self.install_skaifox(True),
            "Install a skaifox-memory package file from this computer")
        self.btn_fox_remove = self._setup_button(
            self.row_fox, "REMOVE", "danger", self.remove_skaifox,
            "Uninstall skaifox-memory")
        self.row_fox.buttons.addStretch()

        self.row_remote = self._setup_row(
            lay, "Ollama of another PC",
            "Instead of Ollama on this computer, SKAI can use the one of another computer of your "
            "network (the wizard's \"Ollama of another PC\" card).")
        self._setup_button(self.row_remote, "OPEN THE REMOTE PC TAB", "secondary",
                           lambda: self.tabs.setCurrentIndex(self.remote_index), "Go to the REMOTE PC tab")
        self.row_remote.buttons.addStretch()
        lay.addStretch()
        return self._scroll(page)

    # ── log panel ──────────────────────────────────────────────────────────
    LOG_PANEL_WIDTH = 440

    def _log_panel(self):
        panel = QtWidgets.QFrame()
        panel.setObjectName("log_panel")
        panel.setMinimumWidth(300)
        lay = QtWidgets.QVBoxLayout(panel)
        lay.setContentsMargins(14, 12, 14, 14)
        lay.setSpacing(8)
        top = QtWidgets.QHBoxLayout()
        top.addWidget(label("⚙  LOG", "section"))
        top.addStretch()
        top.addWidget(button("Copy", "secondary", self._copy_log))
        top.addWidget(button("✕", "secondary", self.toggle_log))
        lay.addLayout(top)
        path = str(LOG.path).replace(str(pathlib.Path.home()), "~", 1)
        lay.addWidget(label(f"Live; the history of every session is in {path}. "
                            "Passwords are never written.", "muted", wrap=True))
        self.log_view = QtWidgets.QPlainTextEdit()
        self.log_view.setObjectName("log_view")
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(ActivityLog.MAX_LINES)
        self.log_view.setPlainText("\n".join(LOG.lines))
        lay.addWidget(self.log_view, 1)
        if LOG.bus is not None:
            LOG.bus.line.connect(self._append_log)
        return panel

    @QtCore.Slot(str)
    def _append_log(self, text):
        bar = self.log_view.verticalScrollBar()
        at_end = bar.value() >= bar.maximum() - 4     # the user scrolled up: leave the view there
        self.log_view.appendPlainText(text)
        if at_end:
            bar.setValue(bar.maximum())

    def toggle_log(self):
        show = not self.log_panel.isVisible()
        self.btn_log.setChecked(show)
        if not (self.isMaximized() or self.isFullScreen()):
            # the window grows by the panel instead of squeezing the tabs (and shrinks back)
            self.resize(self.width() + (self.LOG_PANEL_WIDTH if show else -self.LOG_PANEL_WIDTH),
                        self.height())
        self.log_panel.setVisible(show)
        if show:
            QtCore.QTimer.singleShot(0, lambda: self.log_view.verticalScrollBar().setValue(
                self.log_view.verticalScrollBar().maximum()))

    def _copy_log(self):
        QtWidgets.QApplication.clipboard().setText("\n".join(LOG.lines))
        log("Log copied to the clipboard")

    # ── theme ──────────────────────────────────────────────────────────────
    def _apply_theme(self):
        QtWidgets.QApplication.instance().setStyleSheet(stylesheet(self.theme))
        self.btn_theme.setText("☀  LIGHT" if self.theme == "dark" else "☾  DARK")

    def toggle_theme(self):
        self.theme = "light" if self.theme == "dark" else "dark"
        log(f"Theme: {self.theme}")
        skcommon.save_theme(self.theme)
        self._apply_theme()

    def follow_theme(self, theme):
        if theme != self.theme:
            self.theme = theme
            self._apply_theme()

    # ── jobs ───────────────────────────────────────────────────────────────
    def start_side(self, fn, *args, done=None, failed=None):
        job = Job(fn, *args, parent=self)
        self.side_jobs.add(job)
        if done:
            job.done.connect(done)
        if failed:
            job.failed.connect(failed)
        job.finished.connect(lambda j=job: self.side_jobs.discard(j))
        job.start()
        return job

    def start_action(self, fn, *args, done=None, cancellable=False, title=""):
        if self.busy_job:
            return None
        log(f"Action: {getattr(fn, '__name__', '?').replace('<lambda>', title or 'job')}"
            + (f"  ({title})" if title else ""), "STEP")
        job = Job(fn, *args, parent=self)
        self.busy_job = job
        job.progress.connect(self._on_progress)
        if done:
            job.done.connect(done)
        job.failed.connect(lambda msg, t=title: self._action_failed(t, msg))
        job.finished.connect(self._action_finished)
        self.progress_bar.setRange(0, 0)
        self.progress_label.setText("Working…")
        self.btn_cancel.setVisible(cancellable)
        self.btn_cancel.setEnabled(True)
        self.progress_box.show()
        self._update_enabled()
        job.start()
        return job

    def _on_progress(self, pct, text):
        if pct is None:
            self.progress_bar.setRange(0, 0)
        else:
            self.progress_bar.setRange(0, 100)
            self.progress_bar.setValue(max(0, min(100, pct)))
        self.progress_label.setText(text)

    def _action_failed(self, title, msg):
        if msg:
            log(f"{title or 'Error'}: {msg}", "ERR")
            self.warn(title or "Error", msg)

    def _action_finished(self):
        log("Action finished")
        self.busy_job = None
        self.progress_box.hide()
        self.refresh()

    def cancel_job(self):
        if self.busy_job:
            self.btn_cancel.setEnabled(False)
            self.progress_label.setText("Stopping…")
            self.busy_job.cancel()

    # ── dialogs ────────────────────────────────────────────────────────────
    def warn(self, title, text):
        log(f"Message “{title}”: {text}", "WARN")
        QtWidgets.QMessageBox.warning(self, title, text)

    def info(self, title, text):
        log(f"Message “{title}”: {text}")
        QtWidgets.QMessageBox.information(self, title, text)

    def choose(self, title, text, buttons, icon=QtWidgets.QMessageBox.Icon.Question):
        """buttons: [(text, role)]; returns the index of the clicked one or None.
        The default is always the last button (the safe one)."""
        box = QtWidgets.QMessageBox(self)
        box.setWindowTitle(title)
        box.setIcon(icon)
        box.setTextFormat(Qt.TextFormat.RichText)
        box.setText(text)
        made = [box.addButton(t, role) for t, role in buttons]
        box.setDefaultButton(made[-1])
        box.setEscapeButton(made[-1])
        box.exec()
        clicked = box.clickedButton()
        answer = made.index(clicked) if clicked in made else None
        log(f"Question “{title}”: " + (buttons[answer][0] if answer is not None else "closed"))
        return answer

    def ask_password(self, reason):
        """None = no password needed, False = cancelled, else the password."""
        if not sudo_needs_password():
            return None
        dlg = PasswordDialog(self, reason)
        skcommon.prepare_window(dlg)
        if dlg.exec() != QtWidgets.QDialog.DialogCode.Accepted:
            log("Password request cancelled")
            return False
        log("Password accepted by sudo", "OK")
        return dlg.password

    # ── state ──────────────────────────────────────────────────────────────
    def refresh(self):
        self.btn_refresh.setEnabled(False)
        self.start_side(lambda job: read_state(), done=self._got_state,
                        failed=lambda m: self.btn_refresh.setEnabled(True))

    def _got_state(self, st):
        self.state = st
        if self.version_box.isVisible():            # a version just downloaded gets its ✓
            self._show_versions(*self._versions_for, quiet=True)
        self.btn_refresh.setEnabled(True)
        remote = st["remote_on"]
        cfg = st["remote_cfg"]
        where = f"{cfg.get('host')}:{cfg.get('port')}" if cfg.get("host") else ""

        def tone(lbl, t):
            lbl.setProperty("tone", t)
            repolish(lbl)

        if remote:
            self.stat_where.setText(f"REMOTE  {where}")
            tone(self.stat_where, "remote")
        else:
            self.stat_where.setText("THIS COMPUTER")
            tone(self.stat_where, "")
        if remote:
            self.stat_ollama.setText("REACHABLE" if st["api"] else "NOT REACHABLE")
            tone(self.stat_ollama, "remote" if st["api"] else "off")
        elif st["api"]:
            self.stat_ollama.setText(f"RUNNING  v{st['version']}")
            tone(self.stat_ollama, "ok")
        elif not st["installed"]:
            self.stat_ollama.setText("NOT INSTALLED")
            tone(self.stat_ollama, "off")
        else:
            self.stat_ollama.setText("OFF")
            tone(self.stat_ollama, "off")
        best = best_model(st["models"])
        self.stat_model.setText(short_name(best["name"]) if best else "—")

        self._fill_apps(st)
        self._fill_installed(st, best)
        self._fill_cards(st)
        self._fill_service(st)
        self._fill_remote(st)
        self._fill_setup(st)
        self._update_enabled()
        if not self._setup_shown:
            self._setup_shown = True
            if not st["installed"] and not st["remote_on"]:
                self.tabs.setCurrentIndex(self.setup_index)  # nothing to manage before Ollama

    def _can_manage_models(self):
        st = self.state
        return bool(st and st["api"] and not st["remote_on"])

    def _update_enabled(self):
        st = self.state or {}
        idle = self.busy_job is None
        models_ok = self._can_manage_models() and idle
        for card in self.cards.values():
            card.setEnabled(models_ok)
            if card.property("off") != (not models_ok):
                card.setProperty("off", not models_ok)
                for w in [card] + card.findChildren(QtWidgets.QLabel):
                    repolish(w)
        for b in self.findChildren(QtWidgets.QPushButton, "variant"):
            b.setEnabled(models_ok)
        for b in self.findChildren(QtWidgets.QPushButton, "danger"):
            b.setEnabled(models_ok)
        self.btn_all.setEnabled(idle)   # the APPS tab works also with Ollama off
        self.btn_service.setEnabled(idle and st.get("installed", False)
                                    and not st.get("remote_on", False))
        self.btn_test.setEnabled(idle)
        linked = bool(st.get("remote_on") or st.get("remote_cfg", {}).get("connected", False))
        self.btn_connect.setText("CONNECT TO THIS ONE INSTEAD" if linked else "CONNECT")
        self.btn_connect.setEnabled(idle and self.remote_test is not None)
        self.btn_disconnect.setVisible(linked)
        self.btn_disconnect.setEnabled(idle)
        self._enable_setup(st, idle)

    def _fill_installed(self, st, best):
        clear_layout(self.installed_box)
        if st["remote_on"]:
            cfg = st["remote_cfg"]
            self.installed_title.setText(f"MODELS ON THE OTHER COMPUTER  ({cfg.get('host')})")
        else:
            self.installed_title.setText("INSTALLED MODELS")
        if not st["api"]:
            if st["remote_on"]:
                msg = ("The other computer does not answer. Check that it is on, or "
                       "disconnect in the Remote PC tab.")
            elif not st["installed"]:
                msg = ("Ollama is not installed on this computer (the SKAI setup was skipped), "
                       "so models can't be downloaded here. Install it in the SETUP tab, or use "
                       "the AI of another computer: see the Remote PC tab.")
            else:
                msg = "Ollama is off. Turn it on in the ON / OFF tab to see and manage the models."
            self.installed_box.addWidget(label(msg, "muted", wrap=True))
            return
        if not st["models"]:
            self.installed_box.addWidget(label(
                "No model installed: the SKAI features don't work until you download one "
                "(see below).", "muted", wrap=True))
            return
        users = self._model_users(st)
        for m in sorted(st["models"], key=lambda m: (model_kind(m) != "chat", -m["size"])):
            row = QtWidgets.QFrame()
            row.setObjectName("row")
            row.setMinimumHeight(46)
            rl = QtWidgets.QHBoxLayout(row)
            rl.setContentsMargins(14, 8, 10, 8)
            rl.addWidget(label(short_name(m["name"]), "modelName"))
            kind = label("EMBEDDING" if model_kind(m) == "embedding" else "CHAT", "small")
            rl.addWidget(kind, 0, Qt.AlignmentFlag.AlignVCenter)
            if best and m["name"] == best["name"]:
                badge = label("AUTOMATIC", "inUse")
                badge.setToolTip("Apps set to Automatic use this chat model (the one with the most parameters)")
                badge.setSizePolicy(QtWidgets.QSizePolicy.Policy.Fixed,
                                    QtWidgets.QSizePolicy.Policy.Fixed)
                rl.addWidget(badge, 0, Qt.AlignmentFlag.AlignVCenter)
            rl.addStretch()
            used = users.get(m["name"], [])
            used_lbl = label("used by " + ", ".join(used) if used else "not used now", "small")
            rl.addWidget(used_lbl)
            rl.addSpacing(10)
            rl.addWidget(label(human_size(m["size"]), "small"))
            if not st["remote_on"]:
                rm = button("Remove", "danger", lambda _=False, n=m["name"]: self.request_remove(n))
                rm.setToolTip("Delete this model from disk (it has to be downloaded again to use it)")
                rl.addWidget(rm)
            self.installed_box.addWidget(row)
        if st["remote_on"]:
            self.installed_box.addWidget(label(
                "The models are managed on the other computer: downloads and removals are "
                "disabled while you are connected.", "small", wrap=True))

    # ── apps tab ───────────────────────────────────────────────────────────
    def _model_users(self, st):
        """{model name: [app names]} for the apps that are on, with what they would use now."""
        users = {}
        settings = st.get("settings") or {}
        for app in st.get("apps") or []:
            cfg = skai_settings.app_config(app["id"], settings)
            if not cfg["enabled"]:
                continue
            names = []
            if "chat" in app["models"]:
                names.append(skai_settings.pick_chat_model(app["id"], st["models"], settings))
            if "embedding" in app["models"]:
                names.append(skai_settings.pick_embed_model(app["id"], st["models"], settings))
            for n in names:
                if n:
                    users.setdefault(n, []).append(app["name"])
        return users

    def _model_combo(self, app, kind, chosen, st):
        """Combo box of one choice of one app: Automatic, the installed models of that kind,
        Off (embedding only), and a chosen model that is not installed any more."""
        combo = QtWidgets.QComboBox()
        combo.setMinimumWidth(260)
        if kind == "chat":
            models, best = skai_settings.chat_models(st["models"]), best_model(st["models"])
        else:
            models, best = skai_settings.embed_models(st["models"]), best_embed_model(st["models"])
        auto = f"{AUTO}  ·  {short_name(best['name'])}" if best else \
            f"{AUTO}  ·  {'none installed' if st['api'] else 'Ollama off'}"
        combo.addItem(auto, "")
        for m in sorted(models, key=lambda m: -skai_settings.parameter_count(m)):
            size = (m.get("details") or {}).get("parameter_size") or human_size(m["size"])
            combo.addItem(f"{short_name(m['name'])}  ·  {size}", m["name"])
        if kind == "embedding":
            combo.addItem("Off  ·  search by words only", skai_settings.EMBED_OFF)
        if chosen and combo.findData(chosen) < 0 and combo.findData(full_name(chosen)) < 0:
            combo.addItem(f"{short_name(full_name(chosen))}  ·  not installed (uses Automatic)", chosen)
        idx = combo.findData(chosen)
        if idx < 0 and chosen:
            idx = combo.findData(full_name(chosen))
        combo.setCurrentIndex(max(idx, 0))
        combo.setToolTip("Which model this app uses. Automatic = the installed one with the most parameters.")
        key = "chat_model" if kind == "chat" else "embed_model"
        combo.activated.connect(lambda _i, c=combo, a=app["id"], k=key: self._choose(a, k, c.currentData()))
        return combo

    def _fill_apps(self, st):
        clear_layout(self.apps_box)
        settings = st.get("settings") or {}
        on = settings.get("skai_enabled", True) is not False
        self.all_text.setText(
            "On: the apps below can use SKAI; each one can still be turned off on its own." if on else
            "Off: no app uses SKAI now. The choices below are kept for when you turn it on again.")
        self.btn_all.setText("TURN OFF ALL" if on else "TURN ON ALL")
        self.btn_all.setObjectName("danger" if on else "primary")
        repolish(self.btn_all)
        apps = st.get("apps") or []
        if not apps:
            self.apps_box.addWidget(label(
                "No app that uses SKAI was found yet. The Skorpion apps appear here once they are "
                "installed; some only after you start them once.", "muted", wrap=True))
            return
        for app in apps:
            cfg = skai_settings.app_config(app["id"], settings)
            # the app's own switch, without the one of all apps
            app_on = skai_settings.app_config(app["id"], dict(settings, skai_enabled=True))["enabled"]
            row = QtWidgets.QFrame()
            row.setObjectName("row")
            fl = QtWidgets.QVBoxLayout(row)
            fl.setContentsMargins(16, 10, 14, 12)
            fl.setSpacing(6)
            top = QtWidgets.QHBoxLayout()
            top.addWidget(label(app["name"], "modelName"))
            if not on:
                state, tone = "OFF  ·  ALL APPS OFF", "off"
            else:
                state, tone = ("ON", "ok") if app_on else ("OFF", "off")
            st_lbl = label(state, "statValue")
            st_lbl.setProperty("tone", tone)
            top.addWidget(st_lbl)
            top.addStretch()
            tb = button("TURN OFF" if app_on else "TURN ON", "secondary",
                        lambda _=False, a=app["id"], v=not app_on: self._choose(a, "enabled", v))
            tb.setToolTip(f"Turn the SKAI features of {app['name']} on or off")
            top.addWidget(tb)
            fl.addLayout(top)
            if app["description"]:
                fl.addWidget(label(app["description"], "small", wrap=True))
            form = QtWidgets.QGridLayout()
            form.setHorizontalSpacing(12)
            form.setVerticalSpacing(6)
            r = 0
            for kind, title, key in (("chat", "Chat model", "chat_model"),
                                     ("embedding", "Embedding model", "embed_model")):
                if kind not in app["models"]:
                    continue
                form.addWidget(label(title, "small"), r, 0)
                form.addWidget(self._model_combo(app, kind, cfg[key], st), r, 1)
                r += 1
            if "vision" in app["models"]:
                form.addWidget(label("Vision model", "small"), r, 0)
                form.addWidget(label(skai_vision.NAME if st.get("vision") else "not installed: MODELS tab", "small"),
                               r, 1)
            form.setColumnStretch(2, 1)
            fl.addLayout(form)
            self.apps_box.addWidget(row)

    def _choose(self, app_id, key, value):
        """A choice of the APPS tab: saved at once, then the tab is drawn again (later: the
        widget that sent the signal must not be deleted while it is still in its handler)."""
        try:
            set_app_choice(app_id, key, value)
            apps, settings = read_apps_state()
        except Exception as e:
            self.warn("Not saved", f"The choice could not be saved in {SUITE_SETTINGS_FILE}:\n{e}")
            return
        if self.state is not None:
            self.state["apps"], self.state["settings"] = apps, settings
            QtCore.QTimer.singleShot(0, lambda: self.state and (
                self._fill_apps(self.state), self._fill_installed(self.state, best_model(self.state["models"])),
                self._update_enabled()))

    def toggle_all_apps(self):
        settings = (self.state or {}).get("settings") or skai_settings.read_settings()
        self._choose(None, "enabled", settings.get("skai_enabled", True) is False)

    def _fill_cards(self, st):
        names = {m["name"] for m in st["models"]} if not st["remote_on"] else set()
        for tag, card in self.cards.items():
            installed = full_name(tag) in names
            card.setProperty("installed", installed)
            card.state_label.setText(f"✓ installed  ·  {card.size_text}" if installed
                                     else card.size_text)
            repolish(card)
        have, partial = st.get("vision"), st.get("vision_partial")
        self.vision_card.setProperty("installed", bool(have))
        self.vision_card.state_label.setText(
            f"✓ installed  ·  {skai_vision.size_text()}" if have else
            f"{skai_vision.size_text()}  ·  {human_size(partial)} already here" if partial else skai_vision.size_text())
        repolish(self.vision_card)
        self.btn_vision_old.setVisible(bool(st.get("vision_old")))
        self.btn_vision_old.setText(f"REMOVE THE OLD VISION MODELS  ·  {human_size(st.get('vision_old') or 0)}")
        if st["remote_on"]:
            self.qwen_hint.setText("Disabled while this computer uses the AI of another computer.")
        elif not st["api"]:
            self.qwen_hint.setText("Turn Ollama on (ON / OFF tab) to download models.")
        else:
            self.qwen_hint.setText("Hover a card for details. Click it to download that model.")

    def _fill_service(self, st):
        tone = ""
        if st["remote_on"]:
            self.service_state.setText("OFF  ·  USING ANOTHER COMPUTER")
            tone = "remote"
            self.service_text.setText(
                "The local Ollama is off because this computer uses the AI of another one. "
                "Disconnect in the Remote PC tab to use this computer again.")
            self.btn_service.setText("TURN ON")
        elif not st["installed"]:
            self.service_state.setText("NOT INSTALLED")
            tone = "off"
            self.service_text.setText(
                "Ollama is not installed on this computer: the SKAI setup was skipped. "
                "Install it in the SETUP tab, or use the AI of another computer (Remote PC tab).")
            self.btn_service.setText("TURN ON")
        elif st["api"]:
            self.service_state.setText("ON")
            tone = "ok"
            self.service_text.setText("Ollama is running and the Skorpion apps can use the AI.")
            self.btn_service.setText("TURN OFF")
        else:
            self.service_state.setText("OFF")
            tone = "off"
            self.service_text.setText("Ollama is off: the SKAI features of the Skorpion apps "
                                      "don't work until you turn it on.")
            self.btn_service.setText("TURN ON")
        self.service_state.setProperty("tone", tone)
        repolish(self.service_state)
        self._fill_vision_engine(st)

    def _fill_vision_engine(self, st):
        have = st.get("vision")
        on = skai_settings.app_config("", st.get("settings") or {})["vision"]
        self.btn_vision_engine.setText("TURN OFF" if on else "TURN ON")
        self.btn_vision_engine.setVisible(bool(have) or not on)
        if not have:
            state, text = "NO MODEL", "Download the vision model in the MODELS tab."
        elif on:
            state, text = "ON", f"{skai_vision.NAME} is installed: sk_images looks at new pictures with it."
        else:
            state, text = "OFF", "New pictures are not looked at until you turn it on."
        self.vision_state.setText(state)
        self.vision_text.setText(text)
        self.vision_state.setProperty("tone", "ok" if state == "ON" else "off")
        repolish(self.vision_state)

    def _fill_remote(self, st):
        cfg = st["remote_cfg"]
        if cfg.get("host") and not self.remote_edit.text():
            h, p = cfg["host"], cfg.get("port", OLLAMA_PORT)
            self.remote_edit.setText(h if p == OLLAMA_PORT else
                                     (f"[{h}]:{p}" if ":" in h else f"{h}:{p}"))
        if st["remote_on"]:
            best = best_model(st["models"])
            self.remote_state.setText(
                f"● Connected to {cfg.get('host')}:{cfg.get('port')}. "
                + (f"Its Automatic model is {short_name(best['name'])}."
                   if best else "It has no model: download one there.")
                + ("" if st["api"] else "  It does not answer right now."))
            self.remote_state.setObjectName("ok" if st["api"] else "error")
        elif cfg.get("connected"):
            self.remote_state.setText("The link to the other computer is set but not running. "
                                      "Disconnect, then connect again.")
            self.remote_state.setObjectName("error")
        else:
            self.remote_state.setText("Not connected: the AI runs on this computer.")
            self.remote_state.setObjectName("muted")
        repolish(self.remote_state)

    # ── models: download ───────────────────────────────────────────────────
    def request_download(self, name):
        if self.busy_job:
            return
        st = self.state
        if not st or st["remote_on"]:
            self.info("Download", "Models can't be downloaded while this computer uses the "
                      "AI of another computer.")
            return
        if not st["api"]:
            self.info("Download", "Ollama is off. Turn it on in the ON / OFF tab first.")
            return
        name = name.strip()
        if full_name(name) in {m["name"] for m in st["models"]}:
            self.info("Download", f"{short_name(full_name(name))} is already installed.")
            return
        if "cloud" in full_name(name).rsplit(":", 1)[-1].lower():
            self.info("Download", f"{name} is a cloud model: it does not run on this "
                      "computer, so SKAI can't use it.")
            return
        self.start_action(lambda job, n: _lookup(n), name, title="Download",
                          done=lambda res, n=name: self._confirm_download(n, res))
        self.progress_label.setText(f"Looking up {name} on ollama.com…")

    def _confirm_download(self, name, res):
        exists, size = res
        if exists is False:
            QtCore.QTimer.singleShot(0, lambda: self.warn(
                "Model not found", f"Ollama has no downloadable model called “{name}”.\n\n"
                "Check the name in the list of suggestions. Some models of the library run only in "
                "Ollama's cloud and can't be downloaded."))
            return
        QtCore.QTimer.singleShot(0, lambda: self._decide_download(name, size))

    def _decide_download(self, name, size):
        if self.busy_job:   # the size check has not fully finished yet
            QtCore.QTimer.singleShot(50, lambda: self._decide_download(name, size))
            return
        models = self.state["models"] if self.state else []
        nice = short_name(full_name(name))
        size_txt = human_size(size) if size else "unknown size"
        free = free_space()
        if size and free is not None and size * 1.05 > free:
            extra = ""
            if models:
                extra = "<br><br>Removing the installed models first would free " \
                        f"{human_size(sum(m['size'] for m in models))}."
            self.choose("Not enough disk space",
                        f"<b>{html.escape(nice)}</b> needs {size_txt}, but only "
                        f"{human_size(free)} are free.{extra}",
                        [("OK", QtWidgets.QMessageBox.ButtonRole.RejectRole)],
                        QtWidgets.QMessageBox.Icon.Warning)
            return
        if self.choose("Download", f"Download <b>{html.escape(nice)}</b> ({size_txt})?",
                       [("Download", QtWidgets.QMessageBox.ButtonRole.AcceptRole),
                        ("Cancel", QtWidgets.QMessageBox.ButtonRole.RejectRole)]) != 0:
            return
        self.start_action(job_pull, full_name(name), cancellable=True, title="Download failed",
                          done=self._downloaded)

    def _downloaded(self, name):
        QtCore.QTimer.singleShot(0, lambda: self._after_download(name))

    def _after_download(self, name):
        if self.busy_job:
            QtCore.QTimer.singleShot(50, lambda: self._after_download(name))
            return
        self.start_side(lambda job: read_state(), done=lambda st, n=name: self._announce(st, n))

    def _announce(self, st, name):
        self._got_state(st)
        entry = next((m for m in st["models"] if m["name"] == name), {"name": name})
        if model_kind(entry) == "embedding":
            text = (f"{short_name(name)} is installed. Apps that search by meaning and are set to "
                    "Automatic use the biggest embedding model; to give it to one app, choose it "
                    "in the APPS tab.")
        else:
            best = best_model(st["models"])
            auto = (" It is now the Automatic model, used by the apps set to Automatic."
                    if best and best["name"] == name else "")
            text = f"{short_name(name)} is installed.{auto} To give it to one app, choose it in the APPS tab."
        self.info("Downloaded", text)

    # ── models: remove ─────────────────────────────────────────────────────
    def request_remove(self, name):
        if self.busy_job or not self._can_manage_models():
            return
        models = self.state["models"]
        size = next((m["size"] for m in models if m["name"] == name), 0)
        users = self._model_users(self.state).get(name, [])
        rest = [m for m in models if m["name"] != name]
        if users:
            if any(model_kind(m) == model_kind({"name": name}) for m in rest):
                effect = (f"Used now by {html.escape(', '.join(users))}: they switch to Automatic "
                          "(the installed model with the most parameters).")
            else:
                effect = (f"Used now by {html.escape(', '.join(users))}: with no other model of this "
                          "kind, their SKAI features stop working until you download one.")
        else:
            effect = "No app uses it now."
        if self.choose("Remove model",
                       f"Remove <b>{html.escape(short_name(name))}</b> ({human_size(size)})?"
                       f"<br><br>It is deleted from disk: to use it again it has to be "
                       f"downloaded again.<br><br>{effect}",
                       [("Remove", QtWidgets.QMessageBox.ButtonRole.DestructiveRole),
                        ("Cancel", QtWidgets.QMessageBox.ButtonRole.RejectRole)],
                       QtWidgets.QMessageBox.Icon.Warning) == 0:
            self.start_action(job_delete, [name], title="Remove failed",
                              done=lambda _r, n=name: forget_model(n))

    # ── models: by name ────────────────────────────────────────────────────
    def download_by_name(self):
        name = self.search_edit.text().strip()
        if not name:
            return
        versions = library_versions(name)
        if len(versions) > 1:          # more than one version: the user clicks the one to download
            self._show_versions(name, versions)
            return
        self.version_box.hide()
        self.request_download(name)

    def _show_versions(self, name, versions, quiet=False):
        self._versions_for = (name, versions)
        if not quiet:
            log(f"Versions of {name}: {', '.join(versions)}")
        clear_layout(self.version_row)
        entry = library_entry(name) or {}
        if "embedding" in [c.lower() for c in entry.get("caps", [])]:
            title = (f"{name} is an embedding model: it can't chat; the apps that search by meaning "
                     "can use it. Click a version to download it.")
        else:
            title = (f"Versions of {name}: the number is the size in billions of parameters (bigger = "
                     "better answers, but more RAM and disk). Click one to download it.")
        self.version_title.setText(title)
        installed = {m["name"] for m in (self.state or {}).get("models", [])}
        for size in versions:
            tag = f"{name}:{size}"
            have = full_name(tag) in installed
            b = button(size + ("  ✓" if have else ""), "variant",
                       lambda _=False, t=tag: self.request_download(t))
            b.setToolTip(f"{tag} is already installed" if have else f"Download {tag}")
            b.setEnabled(self._can_manage_models() and self.busy_job is None)
            self.version_row.addWidget(b)
        self.version_row.addStretch()
        self.version_box.show()

    def _check_list(self):
        """Says so when the suggestion list can't be shown (no Internet)."""
        job = ModelCompleter._job
        if self.search_edit.text().strip() and ModelCompleter.index is None:
            if job is not None and job.isRunning():
                QtCore.QTimer.singleShot(500, self._check_list)   # still downloading the list
                return
            self.search_status.setText("No Internet connection: the list of models can't be shown.")
        else:
            self.search_status.setText("")

    # ── setup tab ──────────────────────────────────────────────────────────
    @staticmethod
    def _tone(lbl, text, tone):
        lbl.setText(text)
        lbl.setProperty("tone", tone)
        repolish(lbl)

    def _fill_setup(self, st):
        if not st:
            return
        if st["remote_on"]:
            self._tone(self.row_ollama.state_label, "OFF  ·  USING ANOTHER PC", "remote")
        elif st["installed"]:
            v = st["version"] or st["cli_version"]
            self._tone(self.row_ollama.state_label,
                       "INSTALLED" + (f"  v{v}" if v else "") + ("" if st["api"] else "  ·  OFF"),
                       "ok" if st["api"] else "off")
        else:
            self._tone(self.row_ollama.state_label, "NOT INSTALLED", "off")
        self.btn_ollama_install.setText("REPLACE  ·  LATEST VERSION" if st["installed"] else "INSTALL")
        self.btn_ollama_uninstall.setVisible(st["installed"])

        best = best_model(st["models"])
        if st["remote_on"]:
            self._tone(self.row_model.state_label,
                       short_name(best["name"]) + "  ·  ON THE OTHER PC" if best else "ON THE OTHER PC",
                       "remote")
        elif best:
            self._tone(self.row_model.state_label, short_name(best["name"]), "ok")
        else:
            self._tone(self.row_model.state_label,
                       "NONE" if st["api"] else "—", "off" if st["api"] else "")

        embeds = [short_name(m["name"]) for m in skai_settings.embed_models(st["models"])]
        self._tone(self.row_embed.state_label,
                   ", ".join(embeds) if embeds else ("NONE" if st["api"] else "—"),
                   "ok" if embeds else ("off" if st["api"] else ""))

        self._tone(self.row_vision.state_label, skai_vision.NAME if st.get("vision") else "NONE",
                   "ok" if st.get("vision") else "off")

        g = st["group"]
        if not g["exists"]:
            self._tone(self.row_group.state_label, "SK_NOTES NOT INSTALLED", "off")
        elif g["member"] and g["session"]:
            self._tone(self.row_group.state_label, "ALLOWED", "ok")
        elif g["member"]:
            self._tone(self.row_group.state_label, "ALLOWED FROM THE NEXT LOGIN", "ok")
        elif g["session"]:
            self._tone(self.row_group.state_label, "REMOVED  ·  UNTIL THE NEXT LOGIN STILL ALLOWED", "off")
        else:
            self._tone(self.row_group.state_label, "NOT ALLOWED", "off")
        self.btn_group.setText("REMOVE MY ACCESS" if g["member"] else "ALLOW ME")
        self.btn_group.setObjectName("danger" if g["member"] else "primary")
        repolish(self.btn_group)
        self.btn_group.setVisible(g["exists"])

        fox = st["skaifox"]
        if not fox["system"]:
            self._tone(self.row_fox.state_label, "NOT AVAILABLE HERE (NO APT OR PACMAN)", "off")
        elif fox["version"]:
            self._tone(self.row_fox.state_label, f"INSTALLED  v{fox['version']}", "ok")
        elif not fox["firefox"]:
            self._tone(self.row_fox.state_label, "FIREFOX NOT INSTALLED", "off")
        else:
            self._tone(self.row_fox.state_label, "NOT INSTALLED", "off")
        self.btn_fox_install.setText("REPLACE  ·  LATEST" if fox["version"] else "INSTALL")
        self.btn_fox_remove.setVisible(bool(fox["version"]))
        for b in (self.btn_fox_install, self.btn_fox_file):
            b.setVisible(bool(fox["system"]))

        cfg = st["remote_cfg"]
        if st["remote_on"]:
            self._tone(self.row_remote.state_label, f"IN USE  ·  {cfg.get('host')}", "remote")
        else:
            self._tone(self.row_remote.state_label, "NOT IN USE", "")

    def _enable_setup(self, st, idle):
        remote = st.get("remote_on", False)
        self.btn_ollama_install.setEnabled(idle and not remote)
        self.btn_ollama_uninstall.setEnabled(idle and not remote)
        self.btn_group.setEnabled(idle)
        for b in (self.btn_fox_install, self.btn_fox_file, self.btn_fox_remove, self.btn_vision_engine,
                  self.btn_vision_old, self.vision_card):      # these don't need Ollama
            b.setEnabled(idle)
        if remote:
            tip = "Disabled while this computer uses the AI of another one (REMOTE PC tab)."
            self.btn_ollama_install.setToolTip(tip)
            self.btn_ollama_uninstall.setToolTip(tip)

    def click_vision(self):
        if self.busy_job:
            return
        if not skai_vision.installed():
            self.install_vision()
        elif skai_vision.removable():
            self.remove_vision()
        else:
            self.info("Vision model", f"{skai_vision.NAME} was installed by a system package: "
                                      "remove it with your package manager.")

    def install_vision(self):
        packages = "" if skai_vision.engine() else (
            "<br><br>It also installs the system packages it runs with (ONNX Runtime and NumPy).")
        if self.choose("Download", f"Download <b>{skai_vision.NAME}</b> ({skai_vision.size_text()})?<br><br>"
                                   f"{html.escape(skai_vision.ABOUT)}<br><br>{html.escape(skai_vision.HARDWARE)}{packages}",
                       [("Download", QtWidgets.QMessageBox.ButtonRole.AcceptRole),
                        ("Cancel", QtWidgets.QMessageBox.ButtonRole.RejectRole)]) != 0:
            return
        password = self._setup_password("install ONNX Runtime and NumPy") if packages else None
        if password is False:
            return
        self.start_action(job_vision_install, password, cancellable=True, title="Could not install the vision model",
                          done=lambda _r: self.info(
                              "Vision model", f"{skai_vision.NAME} is installed. sk_images now looks at your photos once, "
                              "in the background: 10,000 photos take about two hours on an old laptop."))

    def remove_vision(self):
        if self.choose("Remove the vision model",
                       f"Delete <b>{skai_vision.NAME}</b> from disk?<br><br>The gallery then finds photos only by name, "
                       "tags and your descriptions. Photos and albums stay.",
                       [("Remove", QtWidgets.QMessageBox.ButtonRole.DestructiveRole),
                        ("Cancel", QtWidgets.QMessageBox.ButtonRole.RejectRole)]) != 0:
            return
        self.start_action(job_vision_remove, title="Could not remove the vision model")

    def remove_old_vision(self):
        if self.busy_job:
            return
        if self.choose("Remove the old vision models",
                       "Delete the models that described the photos before (Qwen 3.5, Gemma 4, Mirage) and their engine?"
                       "<br><br>No app uses them any more. The chat models of Ollama are not touched.",
                       [("Remove", QtWidgets.QMessageBox.ButtonRole.DestructiveRole),
                        ("Cancel", QtWidgets.QMessageBox.ButtonRole.RejectRole)]) != 0:
            return
        self.start_action(job_vision_remove_old, title="Could not remove the old vision models")

    def toggle_vision_engine(self):
        if self.busy_job or not self.state:
            return
        settings = skai_settings.read_settings()
        try:
            set_vision_engine(not skai_settings.app_config("", settings)["vision"])
            self.state["settings"] = skai_settings.read_settings()
        except OSError as e:
            self.warn("Not saved", f"The choice could not be saved in {SUITE_SETTINGS_FILE}:\n{e}")
            return
        self._fill_vision_engine(self.state)

    def _setup_password(self, what):
        return self.ask_password(f"Root permissions are needed to {what}.")

    def install_ollama(self):
        st = self.state
        if self.busy_job or not st or st["remote_on"]:
            return
        replace = st["installed"]
        if self.choose(
                "Replace Ollama" if replace else "Install Ollama",
                ("Download the latest Ollama from ollama.com and install it over the one you have?"
                 "<br><br>The downloaded models stay." if replace else
                 "Download Ollama from ollama.com and install it?<br><br>It needs an Internet "
                 "connection and about 1-2 GB. Then download a model in the MODELS tab."),
                [("Replace" if replace else "Install", QtWidgets.QMessageBox.ButtonRole.AcceptRole),
                 ("Cancel", QtWidgets.QMessageBox.ButtonRole.RejectRole)]) != 0:
            return
        password = self._setup_password("install Ollama")
        if password is False:
            return
        self.start_action(job_install_ollama, password, done=lambda _r: self._after_ollama(replace),
                          title="Could not install Ollama")

    def _after_ollama(self, replace):
        if not replace:
            self.info("Ollama installed",
                      "Ollama is installed and running. Now download a model in the MODELS tab: "
                      "the SKAI features work once a model is there.")
            self.tabs.setCurrentIndex(self.models_index)

    def uninstall_ollama(self):
        st = self.state
        if self.busy_job or not st or st["remote_on"] or not st["installed"]:
            return
        n = len(st["models"])
        choice = self.choose(
            "Uninstall Ollama",
            "Remove Ollama from this computer?<br><br>Without it the SKAI features of the Skorpion "
            "apps stop working (unless you use another PC, REMOTE PC tab). You can install it again "
            "here.<br><br><b>Keep the models</b>: they stay on disk and work again after a new "
            "install.<br><b>Remove the models too</b>: frees their disk space"
            + (f" ({n} model{'s' if n != 1 else ''})" if st["api"] else "") + ".",
            [("Uninstall, remove the models too", QtWidgets.QMessageBox.ButtonRole.DestructiveRole),
             ("Uninstall, keep the models", QtWidgets.QMessageBox.ButtonRole.AcceptRole),
             ("Cancel", QtWidgets.QMessageBox.ButtonRole.RejectRole)],
            icon=QtWidgets.QMessageBox.Icon.Warning)
        if choice not in (0, 1):
            return
        password = self._setup_password("uninstall Ollama")
        if password is False:
            return
        self.start_action(job_uninstall_ollama, password, choice == 0,
                          title="Could not uninstall Ollama")

    def toggle_group(self):
        st = self.state
        if self.busy_job or not st or not st["group"]["exists"]:
            return
        join = not st["group"]["member"]
        if not join and self.choose(
                "Remove SKAI_ Memory access",
                "Remove yourself from the group 'skai'?<br><br>From the next login the SKAI apps "
                "can no longer write SKAI_ Memory (they can still read it).",
                [("Remove", QtWidgets.QMessageBox.ButtonRole.DestructiveRole),
                 ("Cancel", QtWidgets.QMessageBox.ButtonRole.RejectRole)]) != 0:
            return
        password = self._setup_password("change the groups of your account")
        if password is False:
            return
        self.start_action(job_group, password, join, done=self._after_group,
                          title="Could not change the SKAI_ Memory access")

    def _after_group(self, joined):
        self.info("SKAI_ Memory access",
                  ("You are in the group 'skai'. " if joined else "You left the group 'skai'. ")
                  + "Log out and log back in: the change counts from the next login.")

    def install_skaifox(self, from_file):
        st = self.state
        if self.busy_job or not st or not st["skaifox"]["system"]:
            return
        path = None
        if from_file:
            path, _f = QtWidgets.QFileDialog.getOpenFileName(
                self, "Choose the skaifox-memory package", str(pathlib.Path.home()),
                SKAIFOX_FILE_FILTER[st["skaifox"]["system"]])
            if not path:
                return
        password = self._setup_password("install skaifox-memory")
        if password is False:
            return
        self.start_action(job_skaifox_install, password, path,
                          done=lambda _r: self.info("skaifox-memory installed",
                                                    "Restart Firefox: then SKAI for Firefox can use "
                                                    "SKAI_ Memory."),
                          title="Could not install skaifox-memory")

    def remove_skaifox(self):
        st = self.state
        if self.busy_job or not st or not st["skaifox"]["version"]:
            return
        if self.choose("Remove skaifox-memory",
                       "Uninstall skaifox-memory?<br><br>SKAI for Firefox keeps working, but without "
                       "SKAI_ Memory. You can install it again here.",
                       [("Remove", QtWidgets.QMessageBox.ButtonRole.DestructiveRole),
                        ("Cancel", QtWidgets.QMessageBox.ButtonRole.RejectRole)]) != 0:
            return
        password = self._setup_password("uninstall skaifox-memory")
        if password is False:
            return
        self.start_action(job_skaifox_remove, password, title="Could not remove skaifox-memory")

    # ── service on / off ───────────────────────────────────────────────────
    def toggle_service(self):
        st = self.state
        if self.busy_job or not st or st["remote_on"] or not st["installed"]:
            return
        turn_on = not st["api"]
        if not turn_on:
            if self.choose("Turn Ollama off",
                           "Turn the local Ollama off?<br><br>The models stay on disk. "
                           "The SKAI features of the Skorpion apps stop working until you turn "
                           "it on again here (it stays off after a restart too).",
                           [("Turn off", QtWidgets.QMessageBox.ButtonRole.AcceptRole),
                            ("Cancel", QtWidgets.QMessageBox.ButtonRole.RejectRole)]) != 0:
                return
        password = None
        if st["unit"] and (turn_on or st["active"] or st["enabled"]):
            password = self.ask_password(
                "Root permissions are needed to " + ("start" if turn_on else "stop")
                + " the Ollama service.")
            if password is False:
                return
        self.start_action(job_service, turn_on, password,
                          title="Could not turn Ollama " + ("on" if turn_on else "off"))

    # ── remote computer ────────────────────────────────────────────────────
    def _remote_edited(self):
        self.remote_test = None
        self.remote_result.setText("")
        self._update_enabled()

    def test_remote(self):
        if self.busy_job:
            return
        try:
            host, port = parse_endpoint(self.remote_edit.text())
        except ValueError as e:
            self.remote_test = None
            self.remote_result.setObjectName("error")
            self.remote_result.setText(str(e))
            repolish(self.remote_result)
            self._update_enabled()
            return
        self.remote_test = None
        self.remote_result.setObjectName("muted")
        self.remote_result.setText(f"Contacting {host}:{port}…")
        repolish(self.remote_result)
        self.btn_test.setEnabled(False)
        self.start_side(job_test_remote, host, port,
                        done=lambda res, h=host, p=port: self._tested(h, p, res),
                        failed=self._test_failed)

    def _test_failed(self, msg):
        self.remote_test = None
        self.remote_result.setObjectName("error")
        self.remote_result.setText("✗  " + msg)
        repolish(self.remote_result)
        self._update_enabled()

    def _tested(self, host, port, res):
        best = best_model(res["models"])
        if best:
            text = (f"✓  Ollama {res['version']} answers on {host}:{port}, with "
                    f"{len(res['models'])} model(s). Apps set to Automatic would use "
                    f"{short_name(best['name'])} ({human_size(best['size'])}).")
            self.remote_result.setObjectName("ok")
        else:
            text = (f"✓  Ollama {res['version']} answers on {host}:{port}, but it has NO "
                    "model: download one on that computer first, or the SKAI features "
                    "won't work.")
            self.remote_result.setObjectName("error")
        self.remote_result.setText(text)
        repolish(self.remote_result)
        self.remote_test = (host, port, res)
        self._update_enabled()

    def connect_remote(self):
        if self.busy_job or not self.remote_test:
            return
        host, port, _res = self.remote_test
        st = self.state or {}
        local = ""
        if st.get("installed"):
            local = ("<br><br>The local Ollama will be <b>turned off</b> (your local models "
                     "stay on disk) and turned on again when you disconnect.")
        if self.choose("Connect to another computer",
                       f"Use the AI of <b>{html.escape(host)}:{port}</b> for every Skorpion "
                       f"app?{local}<br><br>Your requests travel unencrypted on the network: "
                       "do this only on a network you trust.",
                       [("Connect", QtWidgets.QMessageBox.ButtonRole.AcceptRole),
                        ("Cancel", QtWidgets.QMessageBox.ButtonRole.RejectRole)],
                       QtWidgets.QMessageBox.Icon.Warning) != 0:
            return
        password = None
        if st.get("unit") and (st.get("active") or st.get("enabled")):
            password = self.ask_password("Root permissions are needed to turn off the local "
                                         "Ollama service.")
            if password is False:
                return
        self.start_action(job_connect, host, port, password, title="Connection failed")

    def disconnect_remote(self):
        if self.busy_job:
            return
        st = self.state or {}
        restore = st.get("remote_cfg", {}).get("local_was_enabled", True) and st.get("unit")
        if self.choose("Disconnect",
                       "Stop using the other computer?"
                       + ("<br><br>The local Ollama will be turned on again." if restore else
                          "<br><br>This computer has no local Ollama running, so the SKAI "
                          "features will stop working."),
                       [("Disconnect", QtWidgets.QMessageBox.ButtonRole.AcceptRole),
                        ("Cancel", QtWidgets.QMessageBox.ButtonRole.RejectRole)]) != 0:
            return
        password = None
        if restore:
            password = self.ask_password("Root permissions are needed to start the local "
                                         "Ollama service again.")
            if password is False:
                return
        self.remote_test = None
        self.start_action(job_disconnect, password, title="Disconnect")

    # ── window ─────────────────────────────────────────────────────────────
    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.close()
            return
        super().keyPressEvent(event)

    def closeEvent(self, event):
        if self.busy_job:
            if self.busy_job.fn in (job_pull, job_vision_install):
                if self.choose("Download running", "A download is running. Stop it and close?",
                               [("Stop and close", QtWidgets.QMessageBox.ButtonRole.AcceptRole),
                                ("Keep going", QtWidgets.QMessageBox.ButtonRole.RejectRole)]) != 0:
                    event.ignore()
                    return
                self.busy_job.cancel()
                self.busy_job.wait(5000)
            else:
                self.info("Please wait", "An operation is running: wait for it to finish.")
                event.ignore()
                return
        event.accept()


# ──────────────────────────────────────────────────────────────────────────
# WIZARD NOT DONE YET
# ──────────────────────────────────────────────────────────────────────────

class NotYet(QtWidgets.QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(WINDOW_TITLE)
        QtWidgets.QApplication.instance().setStyleSheet(stylesheet(skcommon.load_theme()))
        self._theme_watch = skcommon.watch_theme(
            self, lambda t: QtWidgets.QApplication.instance().setStyleSheet(stylesheet(t)))
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(32, 26, 32, 22)
        lay.setSpacing(14)
        lay.addWidget(label("SKAI MANAGER", "title"))
        lay.addWidget(label(
            "The SKAI setup is not finished yet.\n\n"
            "SKAI Manager becomes available once the SKAI setup wizard has run "
            "(it opens by itself at login). Complete it, or choose “Don't install SKAI”, "
            "then press Alt+F9 again.", "muted", wrap=True))
        row = QtWidgets.QHBoxLayout()
        row.addStretch()
        row.addWidget(button("Close", "primary", self.close))
        lay.addLayout(row)
        self.setFixedWidth(560)
        self.setMinimumHeight(300)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.close()
            return
        super().keyPressEvent(event)


# ──────────────────────────────────────────────────────────────────────────
# SINGLE INSTANCE: a second Alt+F9 closes the open window (like the launcher)
# ──────────────────────────────────────────────────────────────────────────

def toggle_running_instance() -> bool:
    sock = QtNetwork.QLocalSocket()
    sock.connectToServer(INSTANCE_NAME)
    if not sock.waitForConnected(1500):
        return False
    sock.write(b"toggle")
    sock.flush()
    connected = QtNetwork.QLocalSocket.LocalSocketState.ConnectedState
    if sock.state() == connected and sock.bytesToWrite():
        sock.waitForBytesWritten(1000)
    if sock.state() == connected:
        sock.disconnectFromServer()
    return True


def listen_for_toggle(window):
    QtNetwork.QLocalServer.removeServer(INSTANCE_NAME)  # stale socket of a crashed run
    server = QtNetwork.QLocalServer(window)
    server.newConnection.connect(window.close)
    server.listen(INSTANCE_NAME)
    return server


def main():
    app = QtWidgets.QApplication(sys.argv)
    app.setApplicationName(APP_ID)
    app.setApplicationDisplayName(WINDOW_TITLE)
    QtGui.QGuiApplication.setDesktopFileName(APP_ID)
    if toggle_running_instance():
        sys.exit(0)
    LOG.open_file()
    install_log_hooks()
    log(f"SKAI Manager started (user {getpass.getuser()}, Python {sys.version.split()[0]})")
    if WIZARD.exists():
        log("The setup wizard has not finished yet: only the “not yet” window")
    window = NotYet() if WIZARD.exists() else SkaiManager()
    server = listen_for_toggle(window)  # noqa: F841 (kept alive)
    skcommon.prepare_window(window)
    skcommon.center_window(window)
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
