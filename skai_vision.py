# Copyright (C) 2026 Enrico Miot (EndrX)
# Licensed under GNU GPL v3 or later — see the LICENSE file or <https://www.gnu.org/licenses/>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The vision model of SKAI: SigLIP 2 by Google (Apache-2.0), which turns pictures and words of many
languages into numbers that can be compared. The gallery (sk_images) finds photos with it.

The setup wizard and SKAI Manager install and remove it with this file; the apps only look for it in
~/.local/share/skorpion-suite/vision/<ID>/ (or the same place under /usr/share, from a package) and
download nothing. It does not run in Ollama, which has no models of this kind, but in ONNX Runtime
inside the app: PACKAGES are the system packages that need to be there.

The files come from Hugging Face at a fixed version and are checked with their SHA-256."""

import fcntl
import hashlib
import importlib.util
import json
import mmap
import os
import pathlib
import shutil
import sqlite3
import time
import urllib.error
import urllib.request

ID = "siglip2-b32-256"
NAME = "SigLIP 2"
BADGE = "RECOMMENDED"
ABOUT = ("Finds photos by what they show, in your language: \"dog\", \"dinner by the sea\". It looks at each photo once, "
         "in the background; then a search is quick.")
HARDWARE = "RAM: 1 GB free  |  GPU: not needed  |  On an old laptop: about 0.6 seconds per photo"
PACKAGES = {"apt": ["python3-onnxruntime", "python3-numpy"],
            "pacman": ["python-onnxruntime-cpu", "python-numpy"]}

_HOST = ("https://huggingface.co/immich-app/ViT-B-32-SigLIP2-256__webli/resolve/"
         "762c736d366fc253e9453021144f9fe71789b075/")
# part: (path, size, sha256)
FILES = {
    "visual": ("visual/model.onnx", 378359772,
               "e96b8a3d32ab1b683aa12c45312342b4a10d4befef5f195f5cf84eadf1938696"),
    "textual": ("textual/model.onnx", 1129435819,
                "ba6e09d2dbb3d7ac0f9e2935676db92dceebddfd06c1462b67019caa90eeea20"),
    "words": ("textual/tokenizer.json", 34362885,
              "220c63d496e0c14e63eb656c91e0215e926202e4c74b1f089e09f1920d779b04"),
}
SIZE = sum(size for _path, size, _sha in FILES.values())
SPARE = 500 * 10**6              # disk space left free by the installation
EXTRA = max(size for _path, size, _sha in FILES.values()) + SPARE     # besides SIZE, while it installs
# The models that described the photos before this one, and their engine: no app uses them any more
OLD = ("qwen3.5-2b", "qwen3.5-4b", "qwen3.5-9b", "gemma4-e2b", "gemma4-e4b", "gemma4-12b", "mirage", "engine")


def size_text():
    return f"~{SIZE / 1e9:.1f} GB"


# ── what is installed ─────────────────────────────────────────────────────

def user_dir():
    base = os.environ.get("XDG_DATA_HOME", "")
    base = pathlib.Path(base) if os.path.isabs(base) else pathlib.Path.home() / ".local" / "share"
    return base / "skorpion-suite" / "vision"


def folder():
    """The folder of the installed model, None when it is missing or not whole."""
    data = os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share"
    for base in [user_dir()] + [pathlib.Path(d) / "skorpion-suite" / "vision" for d in data.split(":") if d]:
        if (base / ID / "ready").is_file():
            return base / ID
    return None


def engine():
    """Whether PACKAGES are installed."""
    importlib.invalidate_caches()
    return all(importlib.util.find_spec(m) for m in ("numpy", "onnxruntime"))


def installed():
    return folder() is not None and engine()


def removable():
    """True when the installed copy is the user's one (a system one belongs to its package)."""
    return folder() == user_dir() / ID


def _bytes(place):
    return sum(f.stat().st_size for f in place.rglob("*") if f.is_file() and not f.is_symlink())


def partial():
    """Bytes of a download that was stopped: the next one goes on from there."""
    place = user_dir() / ID
    return 0 if (place / "ready").is_file() or not place.is_dir() else _bytes(place)


def old_size():
    """Bytes taken by the vision models that are no longer used."""
    return sum(_bytes(user_dir() / name) for name in OLD if (user_dir() / name).is_dir())


# ── install and remove ────────────────────────────────────────────────────

def install(report=lambda pct, text: None, cancelled=lambda: False):
    """Downloads the model into the user's folder, checks it and prepares it. A stopped download goes on
    from where it was. InterruptedError when cancelled() becomes true, OSError when it fails."""
    place = user_dir() / ID
    place.mkdir(parents=True, exist_ok=True)
    with open(user_dir() / ".lock", "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise OSError("The vision model is already being installed by another window.") from None
        before = 0
        for part, (path, size, sha256) in FILES.items():
            target, source = place / part, place / (part + ".part")
            if not (target / "ready").is_file():
                here = source.stat().st_size if source.exists() else 0
                need, free = 2 * size - here + SPARE, shutil.disk_usage(place).free     # it is there twice for a moment
                if free < need:
                    raise OSError(f"Not enough space on the disk: {NAME} needs {need / 1e9:.1f} GB, "
                                  f"{free / 1e9:.1f} GB are free.")

                def tell(n, before=before):
                    done = before + n
                    report(int(done * 100 / SIZE), f"Downloading {NAME}: {done / 1e6:.0f} MB of {SIZE / 1e6:.0f} MB")
                _download(_HOST + path, source, size, sha256, tell, cancelled)
                if cancelled():
                    raise InterruptedError("cancelled")
                report(int((before + size) * 100 / SIZE), f"Preparing {NAME}…")
                target.mkdir(exist_ok=True)
                (_keep_words if part == "words" else _split)(source, target)
                (target / "ready").touch()
                source.unlink()
            before += size
        (place / "ready").touch()
    report(100, f"{NAME} is ready.")


def remove():
    """Deletes the user's copy of the model, also one not whole."""
    shutil.rmtree(user_dir() / ID)


def remove_old():
    for name in OLD:
        if (user_dir() / name).is_dir():
            shutil.rmtree(user_dir() / name)


def _download(url, path, size, sha256, tell, cancelled):
    """One file to disk, checked. A connection that drops is taken up again where it stopped."""
    failures = 0
    while (there := path.stat().st_size if path.exists() else 0) < size:
        before = there
        try:
            ask = urllib.request.Request(url, headers={"Range": f"bytes={there}-"} if there else {})
            with urllib.request.urlopen(ask, timeout=30) as answer, \
                    open(path, "ab" if answer.status == 206 else "wb") as f:
                there = f.tell()
                while there <= size and (chunk := answer.read1(1 << 20)):
                    if cancelled():
                        raise InterruptedError("cancelled")
                    f.write(chunk)
                    there += len(chunk)
                    tell(there)
            why = None
        except InterruptedError:
            raise
        except urllib.error.HTTPError as e:
            raise OSError(f"The server of the model answered {e.code}: try again later.") from e
        except OSError as e:
            why = e
        if there < size:
            failures = 0 if there > before else failures + 1
            if failures >= 4:
                raise OSError("The download stopped: check the Internet connection. "
                              "It will go on from where it was.") from why
            if cancelled():
                raise InterruptedError("cancelled")
            time.sleep(2)
    with open(path, "rb") as f:
        good = there == size and hashlib.file_digest(f, "sha256").hexdigest() == sha256
    if not good:
        path.unlink()
        raise OSError("The downloaded file is not the expected one (wrong checksum): nothing was installed. "
                      "Try again later.")


# ── the files as the apps read them ───────────────────────────────────────

def _number(b, i):
    n = shift = 0
    while True:
        n |= (b[i] & 127) << shift
        shift += 7
        i += 1
        if b[i - 1] < 128:
            return n, i


def _fields(b, i, end):
    """(number, start, start of the value, end) of the fields of a protobuf message."""
    while i < end:
        start = i
        key, i = _number(b, i)
        kind, value = key & 7, i
        if kind == 0:
            i = _number(b, i)[1]
        elif kind == 2:
            n, value = _number(b, i)
            i = value + n
        else:
            i += 8 if kind == 1 else 4
        yield key >> 3, start, value, i


def _field(number, data):
    out, n = bytearray([number << 3 | 2]), len(data)
    while n > 127:
        out.append(n & 127 | 128)
        n >>= 7
    return bytes(out) + bytes([n]) + data


def _split(source, folder):
    """model.onnx -> graph.onnx and weights.bin. The system then reads from the disk only the weights a
    search uses: the words of all languages are 800 MB, and would otherwise all be in the memory."""
    with open(source, "rb") as f, open(folder / "weights.bin", "wb") as weights, \
            mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as b:
        def tensor(start, end):
            out = b""
            for number, a, value, z in _fields(b, start, end):
                if number != 9:                 # raw_data
                    out += b[a:z]
                    continue
                weights.write(bytes(-weights.tell() % 4096))
                where = {"location": "weights.bin", "offset": weights.tell(), "length": z - value}
                for n in range(value, z, 1 << 22):
                    weights.write(b[n:min(z, n + (1 << 22))])
                for key, text in where.items():         # external_data, then data_location = EXTERNAL
                    out += _field(13, _field(1, key.encode()) + _field(2, str(text).encode()))
                out += bytes([14 << 3, 1])
            return out

        model = []
        for number, a, value, z in _fields(b, 0, len(b)):
            if number == 7:                     # graph; its field 5: the weights
                model.append(_field(7, b"".join(_field(5, tensor(v, e)) if n == 5 and e - v > 4096 else b[s:e]
                                                for n, s, v, e in _fields(b, value, z))))
            else:
                model.append(b[a:z])
    (folder / "graph.onnx").write_bytes(b"".join(model))


def _keep_words(source, folder):
    """The pieces of words the model knows, in a file where they are found without reading them all."""
    model = json.loads(source.read_text(encoding="utf-8"))["model"]
    path = folder / "words.db"
    path.unlink(missing_ok=True)
    db = sqlite3.connect(path)
    with db:
        db.execute("CREATE TABLE pieces(piece TEXT PRIMARY KEY, id INTEGER) WITHOUT ROWID")
        db.execute("CREATE TABLE pairs(a TEXT, b TEXT, rank INTEGER, PRIMARY KEY(a, b)) WITHOUT ROWID")
        db.executemany("INSERT INTO pieces VALUES(?,?)", model["vocab"].items())
        db.executemany("INSERT INTO pairs VALUES(?,?,?)", (
            (*(m.split(" ") if isinstance(m, str) else m), n) for n, m in enumerate(model["merges"])))
    db.close()
