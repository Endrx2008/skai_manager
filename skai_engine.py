#!/usr/bin/env python3

# Copyright (C) 2026 Enrico Miot (EndrX)
# Licensed under GNU GPL v3 or later — see the LICENSE file or <https://www.gnu.org/licenses/>
# SPDX-License-Identifier: GPL-3.0-or-later

"""The AI engine of SKAI. Standard library only.

Colibrì (github.com/JustVugg/colibri) runs the chat models. It can't run embedding models (the search by
meaning), so those run in llama.cpp. This file

  installs and removes both (install, uninstall), in ~/.local/share/skai, without root;
  asks Colibrì which models suit this computer (scan) and a Hugging Face repository (search, versions);
  downloads the models (pull) and removes them (remove);
  is the service skai-engine.service of the user (python3 skai_engine.py): it answers on
  127.0.0.1:11434, where every SKAI app looks, and passes each request to the program that has the model.
  Both programs start at the first request and leave the memory when nobody uses them.

SKAI Manager and the setup wizard use it. The vision model of the gallery is apart: skai_vision.py."""

import fcntl
import http.client
import http.server
import ipaddress
import json
import os
import pathlib
import platform
import re
import select
import shutil
import signal
import socket
import subprocess
import sys
import tarfile
import threading
import time
import urllib.parse
import urllib.request

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import skai_vision  # noqa: E402  (its download: checked, and taken up again where it stopped)

PORT = 11434
UNIT = "skai-engine.service"
NAME = "Colibrì"
EMBED_NAME = "llama.cpp"
VERSION = "2.5.0"
IDLE = 300              # seconds a model stays in the memory after its last use
HUB = "https://huggingface.co"
AGENT = {"User-Agent": "skai-manager"}

_COLIBRI = f"https://github.com/JustVugg/colibri/releases/download/v{VERSION}/"
_LLAMA = "https://github.com/ggml-org/llama.cpp/releases/download/b13893/"
# processor: {program: (address, bytes, sha256)}
PROGRAMS = {
    "x86_64": {
        "colibri": (_COLIBRI + f"colibri-terminal-{VERSION}-linux-x86_64.tar.gz", 99142724,
                    "4ebae91e8cb6a8b855fcb6b6c2f45ef6fbff78a6be92d5962c96c731c27afc8d"),
        "llama": (_LLAMA + "llama-b13893-bin-ubuntu-x64.tar.gz", 24938764,
                  "8122add46729d4a5a0a0f88cdcc8342d54bb48aa4c15ff851c673cc8b73da227"),
    },
    "aarch64": {
        "colibri": (_COLIBRI + f"colibri-terminal-{VERSION}-linux-aarch64.tar.gz", 83271950,
                    "f570896bcd3fb3d7ee5971d854fece6622b923f2c853a31520f511581d477d7f"),
        "llama": (_LLAMA + "llama-b13893-bin-ubuntu-arm64.tar.gz", 20366754,
                  "f42eca56a680a3540b5f7962d25cc7113d0a2d34ae22c362c182afce2c203582"),
    },
}
DISK = 1_000_000_000    # what both take on the disk once unpacked, with the engine Colibrì adds for this computer

# The embedding models: name: (file on Hugging Face at a fixed revision, bytes, sha256, parameters, family,
# tokens it reads at once, how the words become one vector)
EMBEDDINGS = {
    "all-minilm": ("leliuga/all-MiniLM-L6-v2-GGUF/resolve/ddf2e25d5b8530422e7b14aa39f33a657ff9aec0/"
                   "all-MiniLM-L6-v2.F16.gguf", 45949216,
                   "797b70c4edf85907fe0a49eb85811256f65fa0f7bf52166b147fd16be2be4662", "23M", "bert", 512, "mean"),
    "nomic-embed-text": ("nomic-ai/nomic-embed-text-v1.5-GGUF/resolve/0188c9bf409793f810680a5a431e7b899c46104c/"
                         "nomic-embed-text-v1.5.f16.gguf", 274290560,
                         "f7af6f66802f4df86eda10fe9bbcfc75c39562bed48ef6ace719a251cf1c2fdb",
                         "137M", "nomic-bert", 2048, "mean"),
    "embeddinggemma": ("ggml-org/embeddinggemma-300M-GGUF/resolve/0f741b5a6585bd53aeb15cd1372c56f2a0f65e12/"
                       "embeddinggemma-300M-Q8_0.gguf", 333590944,
                       "b5ce9d77a3fc4b3b39ccb5643c36777911cc4eb46a66962eadfa3f5f60490d63",
                       "308M", "gemma-embedding", 2048, "mean"),
    "mxbai-embed-large": ("mixedbread-ai/mxbai-embed-large-v1/resolve/b33106f585b9ce46904ad7443a3b52b7a63e231c/"
                          "gguf/mxbai-embed-large-v1-f16.gguf", 669603712,
                          "819c2adf5ce6df2b6bd2ae4ca90d2a69f060afeb438d0c171db57daa02e39c3d",
                          "335M", "bert", 512, "cls"),
    "bge-m3": ("CompendiumLabs/bge-m3-gguf/resolve/1864f47f9824dace6802faf1ff83c5558ba8207b/bge-m3-f16.gguf",
               1157671200, "08e9d9f201d26c70c605e6ebbd30c06e686adf948c10faf27e1b333a945fb4f3",
               "567M", "bert", 2048, "cls"),
}
_EMBEDDING_NAME = re.compile(r"embed|minilm|bge-|mxbai|rerank|e5-", re.I)


class EngineError(RuntimeError):
    pass


def _xdg(var, default):
    value = os.environ.get(var, "")
    return pathlib.Path(value) if os.path.isabs(value) else pathlib.Path.home() / default


def data_dir():
    return _xdg("XDG_DATA_HOME", ".local/share") / "skai"


def program_dir(name):
    return data_dir() / name


def models_dir():
    return data_dir() / "models"


def state_dir():
    """Colibrì's own files: the engine for this computer, its settings, its logs."""
    return data_dir() / "state"


def config_file():
    return _xdg("XDG_CONFIG_HOME", ".config") / "skai" / "engine.json"


def unit_file():
    return _xdg("XDG_CONFIG_HOME", ".config") / "systemd" / "user" / UNIT


def _read(path):
    try:
        data = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(path, data):
    path = pathlib.Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def shared():
    """Whether the other computers of the network may use this one's AI."""
    return _read(config_file()).get("share") is True


def set_shared(on):
    _write(config_file(), dict(_read(config_file()), share=bool(on)))


# ── the programs ──────────────────────────────────────────────────────────

def problem():
    """Why this computer can't run the engine, "" when it can."""
    machine = platform.machine()
    if machine not in PROGRAMS:
        return f"{NAME} does not run on this processor ({machine})."
    if machine == "x86_64":
        try:
            flags = re.search(r"^flags\s*:(.*)$", pathlib.Path("/proc/cpuinfo").read_text(), re.M)
            missing = {"avx2", "fma", "bmi2"} - set(flags.group(1).split()) if flags else set()
        except OSError:
            missing = set()
        if missing:
            return (f"The processor of this computer is too old for {NAME}: it has no {', '.join(sorted(missing)).upper()} "
                    "(Intel has them since 2013, AMD since 2015). SKAI can use the AI of another PC.")
    return ""


def program_version(name="colibri"):
    """The installed version ("" when it is not there)."""
    return str(_read(program_dir(name) / "skai.json").get("version") or "")


def installed():
    return bool(program_version("colibri") and program_version("llama"))


def download_size():
    return sum(size for _u, size, _s in PROGRAMS.get(platform.machine(), {}).values())


def install_program(name, report=lambda pct, text: None, cancelled=lambda: False, again=False):
    """Downloads one of the two programs, checks it and puts it in its folder. The old one is replaced only
    when the new one is whole."""
    url, size, sha256 = PROGRAMS[platform.machine()][name]
    title = NAME if name == "colibri" else EMBED_NAME
    base = data_dir()
    base.mkdir(parents=True, exist_ok=True)
    version = pathlib.PurePath(url).parent.name
    if program_version(name) == version and not again:
        return
    if shutil.disk_usage(base).free < DISK:
        raise OSError(f"Not enough space on the disk: {title} needs about {DISK / 1e9:.0f} GB.")
    part, new = base / f"{name}.part", base / f"{name}.new"
    skai_vision._download(url, part, size, sha256, lambda n: report(
        int(n * 100 / size), f"Downloading {title}: {n / 1e6:.0f} MB of {size / 1e6:.0f} MB"), cancelled)
    report(None, f"Unpacking {title}…")
    shutil.rmtree(new, ignore_errors=True)
    new.mkdir()
    with tarfile.open(part) as tar:
        tar.extractall(new, filter="data")
    inside = list(new.iterdir())
    top = inside[0] if len(inside) == 1 else new         # the archive has one folder
    _write(top / "skai.json", {"version": version})
    shutil.rmtree(program_dir(name), ignore_errors=True)
    top.rename(program_dir(name))
    shutil.rmtree(new, ignore_errors=True)
    part.unlink()


def install(report=lambda pct, text: None, cancelled=lambda: False, again=False):
    """Both programs (again: also when they are already there). InterruptedError when cancelled, OSError when it fails."""
    why = problem()
    if why:
        raise OSError(why)
    for name in ("colibri", "llama"):
        install_program(name, report, cancelled, again)


def uninstall(with_models):
    for folder in (program_dir("colibri"), program_dir("llama"), state_dir()) + ((models_dir(),) if with_models else ()):
        if folder.exists():
            shutil.rmtree(folder)
    for left in data_dir().glob("*.part"):
        left.unlink()


def unit_text():
    return ("[Unit]\n"
            f"Description=SKAI engine: {NAME} and the embedding models on port {PORT}\n"
            "Conflicts=skai-remote.service\n\n"
            "[Service]\n"
            f"ExecStart={sys.executable} {HERE / 'skai_engine.py'}\n"
            "Restart=on-failure\n"
            "RestartSec=3\n\n"
            "[Install]\n"
            "WantedBy=default.target\n")


# ── Colibrì ───────────────────────────────────────────────────────────────

def _colibri_env():
    return dict(os.environ, COLIBRI_TERMINAL="1", PYTHONNOUSERSITE="1", COLI_SETUP_HOME=str(state_dir()))


def _colibri(*args):
    home = program_dir("colibri")
    return [str(home / "python/bin/python3"), "-E", "-s", *map(str, args)]


def _ask(*args, timeout=180):
    """skai_colibri.py's answer."""
    if not program_version("colibri"):
        raise EngineError(f"{NAME} is not installed.")
    models_dir().mkdir(parents=True, exist_ok=True)
    try:
        ran = subprocess.run(_colibri(HERE / "skai_colibri.py", program_dir("colibri") / "app", models_dir(), *args),
                             env=_colibri_env(), capture_output=True, text=True, timeout=timeout)
        answer = json.loads(ran.stdout.strip().splitlines()[-1])
    except subprocess.TimeoutExpired:
        raise EngineError(f"{NAME} did not answer in time.") from None
    except (OSError, ValueError, IndexError):
        raise EngineError(f"{NAME} did not answer as expected.") from None
    if answer.get("error"):
        raise EngineError(answer["error"])
    return answer


def scan():
    """Looks at this computer: {"machine", "ram", "archs", "models": [{"id", "name", "gb", "recommended", …}]}."""
    answer = _ask("scan")
    _write(data_dir() / "scan.json", answer)
    return answer


def last_scan():
    return _read(data_dir() / "scan.json")


def cards(found):
    """The models to show of a scan: the recommended one, one lighter and two more demanding, by size.
    [(badge, model)]. All of them run here from the memory."""
    here = [m for m in found.get("models") or [] if m["fits"] and (m["tier"] not in ("", "ssd") or m["recommended"])]
    here.sort(key=lambda m: (m["gb"], m["id"]))
    at = next((i for i, m in enumerate(here) if m["recommended"]), None)
    if at is None:
        return []
    first = max(0, min(at - 1, len(here) - 4))
    return [("LIGHT" if i < at else "RECOMMENDED" if i == at else "ADVANCED", m)
            for i, m in enumerate(here) if first <= i < first + 4]


def speed_text(model):
    """Colibrì's estimate in words. On slow processors it is far too low, so there it gives no number."""
    return f"about {model['speed']:.0f} tokens/s (estimate)" if model["speed"] >= 1 else "slow on this computer"


# ── Hugging Face ──────────────────────────────────────────────────────────

def _hub(path, timeout=15):
    with urllib.request.urlopen(urllib.request.Request(f"{HUB}/api/{path}", headers=AGENT), timeout=timeout) as r:
        return json.load(r)


def search(text, archs, ram=0, limit=8):
    """The repositories of Hugging Face that Colibrì can run: [{"repo", "params", "downloads", "big"}]. First the
    ones that stay in the memory of this computer (ram: its bytes), then the big ones, each the most downloaded
    first. The conditions: GGUF files, an architecture Colibrì knows, a model that talks (not an embedding one),
    and no request of access."""
    query = urllib.parse.urlencode([("search", text.strip()), ("filter", "gguf"), ("sort", "downloads"), ("limit", 100),
                                    ("expand[]", "gguf"), ("expand[]", "downloads"), ("expand[]", "gated"),
                                    ("expand[]", "pipeline_tag")])
    out = []
    for m in _hub("models?" + query):
        gguf = m.get("gguf") or {}
        if (gguf.get("architecture") in archs and not m.get("gated") and not _EMBEDDING_NAME.search(m["id"])
                and m.get("pipeline_tag") not in ("feature-extraction", "sentence-similarity", "text-ranking")):
            out.append({"repo": m["id"], "params": params_text(gguf.get("total")), "downloads": m.get("downloads") or 0,
                        "big": bool(ram) and (gguf.get("total") or 0) * 0.6 > ram})     # about 0.6 bytes each (Q4)
    return sorted(out, key=lambda m: m["big"])[:limit]


def versions(repo):
    """The files of a repository that run here: [{"version", "gb", "fits", "reason", "recommended", …}]."""
    return _ask("versions", repo)["versions"]


def params_text(count):
    """4205751296 -> "4.2B"."""
    for unit, scale in (("T", 1e12), ("B", 1e9), ("M", 1e6)):
        if (count or 0) >= scale:
            return f"{count / scale:.1f}".removesuffix(".0") + unit
    return ""


def _parameters(repo, name):
    """How many parameters a model has: the apps set to Automatic take the one with the most."""
    try:
        text = params_text((_hub(f"models/{repo}?expand[]=gguf").get("gguf") or {}).get("total"))
    except (OSError, ValueError):
        text = ""
    found = re.search(r"(\d+(?:\.\d+)?)B\b", name, re.I)
    return text or (found.group(1) + "B" if found else "")


# ── the models on the disk ────────────────────────────────────────────────
# One folder each, with skai.json when it is whole

def models():
    """{name: what skai.json says} of the installed models."""
    return {f.parent.name: dict(_read(f), path=str(f.parent)) for f in sorted(models_dir().glob("*/skai.json"))}


def resolve(name, among):
    """The installed name for what a request says ("bge-m3" and "bge-m3:latest" are the same)."""
    name = str(name or "").removesuffix(":latest")
    return name if name in among else None


def _context(trained):
    """How much text a model keeps in mind: what the memory of this computer allows."""
    ram = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2 ** 30
    return min(trained or 8192, 8192 if ram < 12 else 16384 if ram < 24 else 32768)


def pull(name, report=lambda pct, text: None, cancelled=lambda: False):
    """Downloads and installs a model; what it had already downloaded is not downloaded again. name: one of
    EMBEDDINGS, an id of Colibrì's catalog (scan), or owner/repository:version (versions). Returns its name."""
    name = name.strip().removesuffix(":latest")
    models_dir().mkdir(parents=True, exist_ok=True)
    with open(data_dir() / ".lock", "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise EngineError("Another model is being downloaded: wait for it to finish.") from None
        if name in EMBEDDINGS:
            return _pull_embedding(name, report, cancelled)
        if "/" in name:
            repo, _, version = name.partition(":")
            report(None, f"Checking {repo}…")
            name = _ask("add", repo, version)["id"]
        elif not re.fullmatch(r"[a-z0-9][\w.-]*", name):
            raise EngineError(f"Model “{name}” not found.")
        return _pull_chat(name, report, cancelled)


def _pull_embedding(name, report, cancelled):
    path, size, sha256, params, family, context, pooling = EMBEDDINGS[name]
    place = models_dir() / name
    place.mkdir(exist_ok=True)
    if not (place / "model.gguf").is_file():
        part = place / "model.part"
        here = part.stat().st_size if part.exists() else 0
        if shutil.disk_usage(place).free < size - here + 200_000_000:
            raise EngineError(f"Not enough space on the disk: {name} needs {size / 1e6:.0f} MB.")
        skai_vision._download(f"{HUB}/{path}", part, size, sha256, lambda n: report(
            int(n * 100 / size), f"Downloading {name}: {n / 1e6:.0f} MB of {size / 1e6:.0f} MB"), cancelled)
        part.rename(place / "model.gguf")
    _write(place / "skai.json", {"kind": "embedding", "params": params, "family": family, "context": context,
                                 "pooling": pooling, "size": size, "quant": "Q8_0" if "Q8" in path else "F16",
                                 "capabilities": ["embedding"], "modified": time.time()})
    report(100, f"{name} is ready.")
    return name


def _pull_chat(name, report, cancelled):
    """Colibrì's own setup: the engine for this computer, the files with their checksums, its settings."""
    if not program_version("colibri"):
        raise EngineError(f"{NAME} is not installed.")
    state, log = state_dir() / "install-state.json", state_dir() / "setup.log"
    state_dir().mkdir(parents=True, exist_ok=True)
    state.unlink(missing_ok=True)
    report(None, f"Preparing {name}…")
    with open(log, "wb") as out:
        run = subprocess.Popen(
            _colibri(program_dir("colibri") / "app" / "coli", "setup", "--yes", "--model", name, "--dir", models_dir(),
                     "--no-start", "--no-browser"),
            env=_colibri_env(), stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, start_new_session=True)
    try:
        while run.poll() is None:
            if cancelled():
                raise InterruptedError("cancelled")
            now = _read(state)
            total, done = now.get("total") or 0, now.get("done") or 0
            if now.get("phase") == "download" and total:
                report(min(99, int(done * 100 / total)),
                       f"Downloading {name}: {done / 1e9:.2f} GB of {total / 1e9:.2f} GB")
            time.sleep(0.3)
    finally:
        if run.poll() is None:
            os.killpg(run.pid, signal.SIGTERM)
            try:
                run.wait(10)
            except subprocess.TimeoutExpired:
                os.killpg(run.pid, signal.SIGKILL)
                run.wait()
    if run.returncode:
        said = log.read_text(encoding="utf-8", errors="replace").replace("\r", "\n").strip().splitlines()
        raise EngineError(next((line.strip() for line in reversed(said) if line.strip()), f"{NAME} stopped."))
    made, place = _read(state_dir() / "setup.json"), models_dir() / name
    if made.get("status") != "ready" or not place.is_dir():
        raise EngineError(f"{NAME} did not finish preparing {name}.")
    report(99, f"Preparing {name}…")
    about, config = made.get("model") or {}, _read(place / "config.json")
    try:
        template = (place / "tokenizer_config.json").read_text(encoding="utf-8")
    except OSError:
        template = ""
    trained = config.get("max_position_embeddings") or (config.get("text_config") or {}).get("max_position_embeddings")
    args, keep = list(made.get("args") or []), []
    for flag in ("--gpu", "--auto-tier"):               # of its arguments, those about the graphics card
        if flag in args:
            keep += args[args.index(flag):args.index(flag) + (2 if flag == "--gpu" else 1)]
    quant = re.search(r"(?:UD-)?I?Q\d\w*|BF16|F16", str(about.get("name") or ""))
    _write(place / "skai.json", {
        "kind": "chat", "params": _parameters(about.get("repo") or "", str(about.get("name") or name)),
        "family": str(config.get("model_type") or made.get("family") or ""), "repo": about.get("repo") or "",
        "quant": quant.group(0) if quant else "", "context": _context(trained),
        "size": sum(f.stat().st_size for f in place.rglob("*") if f.is_file() and not f.is_symlink()),
        "capabilities": ["completion", "tools"] + (["thinking"] if "think" in template else []),
        "env": made.get("env") or {}, "args": keep, "modified": time.time()})
    report(100, f"{name} is ready.")
    return name


def remove(name):
    shutil.rmtree(models_dir() / name)


# ── the service ───────────────────────────────────────────────────────────

def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def call(port, method, path, body=None, timeout=10):
    """(status, JSON) of a request to one of the two programs."""
    link = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        link.request(method, path, None if body is None else json.dumps(body), {"Content-Type": "application/json"})
        r = link.getresponse()
        try:
            return r.status, json.loads(r.read() or b"{}")
        except ValueError:
            return r.status, {}
    finally:
        link.close()


class Program:
    """A program behind the service: started when it is needed, stopped with it."""

    def __init__(self):
        self.lock = threading.RLock()
        self.process = self.port = None

    def alive(self):
        return self.process is not None and self.process.poll() is None

    def start(self, argv, env, ready):
        self.stop()
        self.process = subprocess.Popen(argv, env=env, stdin=subprocess.DEVNULL)
        end = time.time() + 120
        while time.time() < end:
            if self.process.poll() is not None:
                break
            try:
                if call(self.port, "GET", ready, timeout=2)[0] == 200:
                    return
            except OSError:
                pass
            time.sleep(0.1)
        self.stop()
        raise EngineError("The AI engine did not start: see journalctl --user -u " + UNIT)

    def stop(self):
        with self.lock:
            if self.alive():
                self.process.terminate()
                try:
                    self.process.wait(20)
                except subprocess.TimeoutExpired:
                    self.process.kill()
                    self.process.wait()
            self.process = None


class Chat(Program):
    """Colibrì: one model in the memory at a time; it changes model and frees the memory by itself."""
    told = None

    def ready(self):
        """Its port, with the models it has to know."""
        config = {"models": {name: {
            "path": m["path"], "params": m.get("params"), "ctx": m.get("context"), "env": m.get("env") or {},
            "args": m.get("args") or [], "think": False}    # thinking only for the apps that ask for it
            for name, m in models().items() if m.get("kind") == "chat"}}
        with self.lock:
            file = state_dir() / "gateway.json"
            if config != self.told or not file.exists():
                _write(file, config)
            if not self.alive():
                self.port = free_port()
                none = state_dir() / "none"         # only the models above, not every folder
                none.mkdir(exist_ok=True)
                self.start(_colibri(program_dir("colibri") / "app" / "coli", "gateway", "--port", self.port,
                                    "--engine-port", free_port(), "--config", file, "--models-dir", none,
                                    "--kv-slots", 1, "--no-preload", "--keep-alive", IDLE), _colibri_env(), "/api/version")
            elif config != self.told:
                call(self.port, "GET", "/api/tags")         # it reads the file again
            self.told = config
            return self.port

    def unload(self, name):
        if self.alive():
            call(self.port, "POST", "/api/generate", {"model": name, "keep_alive": 0}, timeout=60)


class Embedder(Program):
    """llama.cpp with one embedding model."""
    name, used = None, 0.0

    def _ready(self, name, model):
        if self.name != name or not self.alive():
            self.port, self.name = free_port(), name
            home, size = program_dir("llama"), str(model["context"])
            self.start([str(home / "llama-server"), "--model", str(pathlib.Path(model["path"]) / "model.gguf"),
                        "--embeddings", "--pooling", model["pooling"], "--host", "127.0.0.1", "--port", str(self.port),
                        "--ctx-size", size, "--batch-size", size, "--ubatch-size", size, "--parallel", "1",
                        "--threads", str(max(1, min(8, (os.cpu_count() or 2) // 2))), "--no-webui"],
                       dict(os.environ, LD_LIBRARY_PATH=str(home)), "/health")

    def vectors(self, name, model, texts):
        """([vector], tokens read). A text longer than the model reads is cut, as the apps expect."""
        with self.lock:
            self._ready(name, model)
            try:
                status, answer = self._embed(texts)
                if status != 200:
                    status, answer = self._embed([self._cut(t, model["context"] - 8) for t in texts])
            finally:
                self.used = time.time()
        if status != 200:
            said = answer.get("error")
            raise EngineError(str(said.get("message") if isinstance(said, dict) else said or "embedding failed"))
        rows = sorted(answer["data"], key=lambda d: d["index"])
        return [d["embedding"] for d in rows], (answer.get("usage") or {}).get("prompt_tokens", 0)

    def _embed(self, texts):
        return call(self.port, "POST", "/v1/embeddings", {"input": texts}, timeout=600)

    def _cut(self, text, size):
        tokens = call(self.port, "POST", "/tokenize", {"content": text}, timeout=60)[1].get("tokens") or []
        if len(tokens) <= size:
            return text
        return call(self.port, "POST", "/detokenize", {"tokens": tokens[:size]}, timeout=60)[1].get("content") or ""

    def rest(self):
        with self.lock:
            if self.alive() and time.time() - self.used > IDLE:
                self.stop()


def _stamp(seconds):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(seconds))


def _details(m):
    return {"format": "gguf", "family": m.get("family", ""), "families": [m.get("family", "")],
            "parameter_size": m.get("params", ""), "quantization_level": m.get("quant", "")}


def _tag(name, m):
    return {"name": name + ":latest", "model": name + ":latest", "modified_at": _stamp(m.get("modified", 0)),
            "size": m.get("size", 0), "digest": "", "details": _details(m)}


def _loopback(host):
    try:
        return host == "localhost" or ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def host_allowed(header, share):
    """Against pages that give their own name to this address: only this computer's names."""
    host = (urllib.parse.urlsplit("//" + (header or "")).hostname or "").lower()
    if not host or _loopback(host):
        return True
    try:
        ipaddress.ip_address(host)
        return share
    except ValueError:
        return share and host.split(".")[0] == socket.gethostname().lower().split(".")[0]


def origin_allowed(origin):
    """Programs send no origin. Browser add-ons and the pages of this computer may ask; web sites may not."""
    if not origin:
        return True
    u = urllib.parse.urlsplit(origin)
    return u.scheme.endswith("-extension") or (u.scheme in ("http", "https", "capacitor") and _loopback(u.hostname or ""))


def ask_json(body):
    """A request that asks for JSON ("format") as words, for the engines that can't be held to it."""
    form = body["format"]
    words = "Answer only with valid JSON: no comments, no ``` and nothing before or after it."
    if isinstance(form, dict):
        words += " The JSON must follow this JSON schema:\n" + json.dumps(form, ensure_ascii=False)
    body = {k: v for k, v in body.items() if k != "format"}
    body["stream"] = True
    if "messages" in body:
        messages = list(body["messages"] or [])
        if messages and messages[0].get("role") == "system":
            messages[0] = dict(messages[0], content=f"{messages[0].get('content') or ''}\n\n{words}")
        else:
            messages.insert(0, {"role": "system", "content": words})
        body["messages"] = messages
    else:
        body["system"] = f"{body.get('system') or ''}\n\n{words}".strip()
    return body


class JsonOnly:
    """Takes the first JSON object or list out of a text that comes in pieces."""

    def __init__(self):
        self.seen, self.started, self.done = "", False, False
        self.depth, self.quoted, self.escaped = 0, False, False

    def feed(self, text):
        if self.done:
            return ""
        if not self.started:
            self.seen += text
            start = re.search(r"[{\[]", self.seen)
            if not start:
                return ""
            self.started, text = True, self.seen[start.start():]
        for i, c in enumerate(text):
            if self.quoted:
                if self.escaped:
                    self.escaped = False
                elif c == "\\":
                    self.escaped = True
                elif c == '"':
                    self.quoted = False
            elif c == '"':
                self.quoted = True
            elif c in "{[":
                self.depth += 1
            elif c in "}]":
                self.depth -= 1
                if self.depth == 0:
                    self.done = True
                    return text[:i + 1]
        return text


class Service(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, share=False):
        self.share, self.chat, self.embedder = share, Chat(), Embedder()
        super().__init__(address, Handler)

    def service_actions(self):
        if self.embedder.alive() and self.embedder.lock.acquire(blocking=False):
            try:
                self.embedder.rest()
            finally:
                self.embedder.lock.release()

    def close(self):
        self.server_close()
        self.chat.stop()
        self.embedder.stop()


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version, sys_version = "skai-engine", ""

    def log_message(self, *_args):
        pass                                # what the apps ask stays private

    # ── answers ──
    def _headers(self, status, kind, length=None):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        if length is None:
            self.send_header("Transfer-Encoding", "chunked")
        else:
            self.send_header("Content-Length", str(length))
        origin = self.headers.get("Origin")
        if origin and origin_allowed(origin):
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
        self.end_headers()

    def _json(self, data, status=200):
        body = json.dumps(data).encode()
        self._headers(status, "application/json; charset=utf-8", len(body))
        if self.command != "HEAD":
            self.wfile.write(body)

    def _error(self, status, text):
        self._json({"error": text}, status)

    def _chunk(self, data):
        self.wfile.write(b"%x\r\n%s\r\n" % (len(data), data))
        self.wfile.flush()

    # ── requests ──
    def _serve(self):
        try:
            size = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(size) if size else b""
            if not host_allowed(self.headers.get("Host"), self.server.share) or \
                    not origin_allowed(self.headers.get("Origin")):
                self._error(403, "This page may not use the AI of this computer.")
                return
            path = urllib.parse.urlsplit(self.path).path.rstrip("/") or "/"
            what = self.ROUTES.get((("GET" if self.command == "HEAD" else self.command), path))
            if what is None:
                self._error(404, f"{self.command} {path}: not found")
                return
            body = json.loads(raw or b"{}")
            if not isinstance(body, dict):
                raise ValueError
            what(self, body)
        except ValueError:
            self._error(400, "The request is not valid JSON.")
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True
        except (EngineError, OSError) as e:
            self._error(500, str(e))

    do_GET = do_HEAD = do_POST = do_DELETE = _serve

    def do_OPTIONS(self):
        origin = self.headers.get("Origin")
        ok = origin_allowed(origin)
        self.send_response(204 if ok else 403)
        if ok and origin:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Access-Control-Allow-Methods", "GET, POST, DELETE, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", self.headers.get("Access-Control-Request-Headers") or "*")
            self.send_header("Access-Control-Max-Age", "600")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _model(self, body):
        """(name, model) of a request; (None, None) when it is not installed (answered)."""
        have, asked = models(), body.get("model") or body.get("name")
        name = resolve(asked, have)
        if name is None:
            self._error(404, f"model '{asked}' not found")
            return None, None
        return name, have[name]

    def root(self, _body):
        self._headers(200, "text/plain; charset=utf-8", 22)
        if self.command != "HEAD":
            self.wfile.write(b"SKAI engine is running")

    def version(self, _body):
        self._json({"version": VERSION, "engine": "skai"})

    def tags(self, _body):
        self._json({"models": [_tag(n, m) for n, m in models().items()]})

    def v1_models(self, _body):
        self._json({"object": "list", "data": [{"id": n, "object": "model", "created": int(m.get("modified", 0)),
                                                "owned_by": "skai"} for n, m in models().items()]})

    def ps(self, _body):
        have, out, chat, embedder = models(), [], self.server.chat, self.server.embedder
        if chat.alive():
            for m in call(chat.port, "GET", "/api/ps")[1].get("models") or []:
                name = resolve(m.get("name"), have)
                if name:
                    out.append(dict(_tag(name, have[name]), expires_at=m.get("expires_at"), size_vram=m.get("size_vram", 0),
                                    context_length=m.get("context_length") or have[name].get("context", 0)))
        if embedder.alive() and embedder.name in have:
            m = have[embedder.name]
            out.append(dict(_tag(embedder.name, m), expires_at=_stamp(embedder.used + IDLE), size_vram=0,
                            context_length=m["context"]))
        self._json({"models": out})

    def show(self, body):
        name, m = self._model(body)
        if name:
            family = m.get("family") or "model"
            self._json({"details": _details(m), "capabilities": m.get("capabilities") or [], "parameters": "",
                        "template": "", "modified_at": _stamp(m.get("modified", 0)),
                        "model_info": {"general.architecture": family, f"{family}.context_length": m.get("context", 0)}})

    def chat(self, body):
        name, m = self._model(body)
        if not name:
            return
        if m.get("kind") != "chat":
            self._error(400, f"{name} does not support chat")
            return
        self._pass(self.server.chat.ready(), dict(body, model=name))

    def _pass(self, port, body):
        """The request to Colibrì, and its answer as it comes. When the app goes away, so does the request."""
        link = http.client.HTTPConnection("127.0.0.1", port)
        over = threading.Event()
        try:
            r = self._send(link, over, body)
            if r.status == 400 and body.get("format") and self.path.startswith("/api/"):
                said = r.read()
                if b"grammar" in said:          # most engines of Colibrì can't be held to JSON: see JsonOnly
                    over.set()
                    link.close()
                    over = threading.Event()
                    self._only_json(self._send(link, over, ask_json(body)), body)
                else:
                    self._headers(400, "application/json", len(said))
                    self.wfile.write(said)
                return
            length = r.getheader("Content-Length")
            self._headers(r.status, r.getheader("Content-Type") or "application/json", length)
            try:
                while data := r.read1(65536):
                    if length is None:
                        self._chunk(data)
                    else:
                        self.wfile.write(data)
                if length is None:
                    self.wfile.write(b"0\r\n\r\n")
            except (OSError, http.client.HTTPException):    # half an answer: the app must see that it broke
                self.close_connection = True
        except http.client.HTTPException:
            self.close_connection = True
        finally:
            over.set()
            link.close()

    def _send(self, link, over, body):
        link.request("POST", self.path, json.dumps(body), {"Content-Type": "application/json"})
        sock = link.sock                        # link forgets it when the answer comes

        def watch():
            while not over.is_set():
                try:
                    if not select.select([self.connection], [], [], 0.5)[0]:
                        continue
                    if not self.connection.recv(1, socket.MSG_PEEK):
                        sock.shutdown(socket.SHUT_RDWR)
                except (OSError, ValueError):
                    pass
                return                          # gone, or its next request is already here
        threading.Thread(target=watch, daemon=True).start()
        return link.getresponse()

    def _only_json(self, r, asked):
        """Passes on of the answer only its JSON; the rest (``` and comments) is left out."""
        if r.status != 200:
            said = r.read()
            self._headers(r.status, "application/json", len(said))
            self.wfile.write(said)
            return
        stream, only, whole, last = asked.get("stream", True) is not False, JsonOnly(), "", {}
        if stream:
            self._headers(200, "application/x-ndjson")

        def put(data, text):
            if "message" in data:
                return dict(data, message=dict(data["message"], content=text))
            return dict(data, response=text)
        try:
            for line in r:
                if not line.strip():
                    continue
                last = json.loads(line)
                said = (last.get("message") or {}).get("content") if "message" in last else last.get("response")
                text = only.feed(said or "")
                end = bool(last.get("done") or only.done)
                if end and not only.started:
                    text = only.seen            # no JSON at all: the app says so better than an empty answer
                whole += text
                if end:
                    last = dict(last, done=True, done_reason=last.get("done_reason") or "stop")
                if stream and (text or end or (last.get("message") or {}).get("tool_calls")):
                    self._chunk(json.dumps(put(last, text)).encode() + b"\n")
                if end:
                    break
            if not stream:
                self._json(put(last, whole))
            else:
                self.wfile.write(b"0\r\n\r\n")
        except (OSError, ValueError, http.client.HTTPException):
            self.close_connection = True

    def _vectors(self, body, texts):
        name, m = self._model(body)
        if not name:
            return None, None, 0
        if m.get("kind") != "embedding":
            self._error(400, f"{name} does not support embeddings")
            return None, None, 0
        texts = [texts] if isinstance(texts, str) else texts
        if not isinstance(texts, list) or not all(isinstance(t, str) for t in texts):
            self._error(400, "input must be a text or a list of texts")
            return None, None, 0
        return (name, *(self.server.embedder.vectors(name, m, texts) if texts else ([], 0)))

    def embed(self, body):
        start = time.time_ns()
        name, vectors, tokens = self._vectors(body, body.get("input") or [])
        if name:
            self._json({"model": body.get("model"), "embeddings": vectors, "total_duration": time.time_ns() - start,
                        "load_duration": 0, "prompt_eval_count": tokens})

    def embeddings(self, body):
        name, vectors, _ = self._vectors(body, body.get("prompt") or "")
        if name:
            self._json({"embedding": vectors[0]})

    def v1_embeddings(self, body):
        name, vectors, tokens = self._vectors(body, body.get("input") or [])
        if name:
            self._json({"object": "list", "model": name, "usage": {"prompt_tokens": tokens, "total_tokens": tokens},
                        "data": [{"object": "embedding", "index": i, "embedding": v} for i, v in enumerate(vectors)]})

    def pull(self, body):
        """For the apps that download a model by themselves."""
        name = str(body.get("model") or body.get("name") or "")
        gone, last = [], [0.0]
        self._headers(200, "application/x-ndjson")

        def line(**data):
            try:
                self._chunk(json.dumps(data).encode() + b"\n")
            except OSError:
                gone.append(1)

        def report(pct, text):
            if time.time() - last[0] > 0.5:
                last[0] = time.time()
                line(status=text, **({} if pct is None else {"total": 100, "completed": pct}))
        try:
            pull(name, report, lambda: bool(gone))
            line(status="success")
        except InterruptedError:
            pass
        except (EngineError, OSError) as e:
            line(error=str(e))
        if gone:
            self.close_connection = True
        else:
            self.wfile.write(b"0\r\n\r\n")

    def delete(self, body):
        name, m = self._model(body)
        if not name:
            return
        if m.get("kind") == "chat":
            self.server.chat.unload(name)
        elif self.server.embedder.name == name:
            self.server.embedder.stop()
        remove(name)
        self._json({})

    ROUTES = {("GET", "/"): root, ("GET", "/api/version"): version, ("GET", "/api/tags"): tags, ("GET", "/api/ps"): ps,
              ("POST", "/api/show"): show, ("POST", "/api/chat"): chat, ("POST", "/api/generate"): chat,
              ("POST", "/api/embed"): embed, ("POST", "/api/embeddings"): embeddings, ("POST", "/api/pull"): pull,
              ("DELETE", "/api/delete"): delete, ("GET", "/v1/models"): v1_models, ("POST", "/v1/chat/completions"): chat,
              ("POST", "/v1/completions"): chat, ("POST", "/v1/embeddings"): v1_embeddings}


def main():
    share = shared()
    try:
        service = Service(("0.0.0.0" if share else "127.0.0.1", PORT), share)
    except OSError as e:
        sys.exit(f"Port {PORT} can't be used: {e.strerror}. Is another program answering there?")
    signal.signal(signal.SIGTERM, lambda *_: threading.Thread(target=service.shutdown).start())
    print(f"SKAI engine on port {PORT}" + (", also for the other computers of the network" if share else ""), flush=True)
    try:
        service.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        service.close()


if __name__ == "__main__":
    main()
