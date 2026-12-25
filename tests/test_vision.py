# Copyright (C) 2026 Enrico Miot (EndrX)
# Licensed under GNU GPL v3 or later — see the LICENSE file or <https://www.gnu.org/licenses/>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The vision model: download, preparation, removal, and the packages it needs. No network, no root.

    python3 -m unittest discover tests"""

import hashlib
import http.server
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import skai_manager as skm  # noqa: E402
import skai_vision as vision  # noqa: E402

BODY = json.dumps({"model": {"vocab": {"c": 6, "a": 7, "ca": 10}, "merges": [["c", "a"]]}}).encode()


class Job:
    cancelled = False

    def __init__(self):
        self.said = []

    def report(self, pct, text):
        self.said.append((pct, text))


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        env = mock.patch.dict(os.environ, XDG_DATA_HOME=str(self.tmp / "me"), XDG_DATA_DIRS=str(self.tmp / "system"))
        env.start()
        self.addCleanup(env.stop)
        self.place = self.tmp / "me/skorpion-suite/vision" / vision.ID
        self.patch(vision, "engine", lambda: True)
        self.patch(vision.time, "sleep", lambda _s: None)
        self.files(hashlib.sha256(BODY).hexdigest())
        self.asked = asked = []
        self.cut = cut = []             # how many bytes the next answers give before they stop

        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                start = int((self.headers.get("Range") or "bytes=0-")[6:-1])
                asked.append(start)
                self.send_response(206 if start else 200)
                self.end_headers()
                self.wfile.write(BODY[start:start + cut.pop(0)] if cut else BODY[start:])

            def log_message(self, *_):
                pass
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.patch(vision, "_HOST", f"http://127.0.0.1:{server.server_port}/")

    def patch(self, owner, name, value):
        p = mock.patch.object(owner, name, value)
        p.start()
        self.addCleanup(p.stop)

    def files(self, sha):
        self.patch(vision, "FILES", {"words": ("w", len(BODY), sha)})
        self.patch(vision, "SIZE", len(BODY))


class Model(Base):
    def test_install_and_remove(self):
        told = []
        vision.install(lambda pct, _text: told.append(pct))
        self.assertEqual((vision.folder(), vision.installed(), vision.removable(), told[-1]), (self.place, True, True, 100))
        db = sqlite3.connect(self.place / "words/words.db")
        self.addCleanup(db.close)
        self.assertEqual(db.execute("SELECT id FROM pieces WHERE piece='ca'").fetchall(), [(10,)])
        vision.remove()
        self.assertFalse(vision.installed() or self.place.exists())

    def test_a_connection_that_drops(self):
        self.cut += [20, 0, 10]
        vision.install()
        self.assertEqual((self.asked, vision.installed()), ([0, 20, 20, 30], True))

    def test_no_connection(self):
        self.cut += [20] + [0] * 9
        self.assertRaises(OSError, vision.install)
        self.assertEqual((vision.installed(), vision.partial()), (False, 20))
        self.cut.clear()
        vision.install()                # goes on
        self.assertEqual((self.asked[-1], vision.installed(), vision.partial()), (20, True, 0))

    def test_the_wrong_file(self):
        self.files("0" * 64)
        self.assertRaises(OSError, vision.install)
        self.assertEqual((vision.installed(), vision.partial()), (False, 0))

    def test_no_space(self):
        self.patch(vision.shutil, "disk_usage", lambda _p: mock.Mock(free=1000))
        self.assertRaisesRegex(OSError, "Not enough space", vision.install)
        self.assertEqual(self.asked, [])

    def test_a_package_has_it(self):
        place = self.tmp / "system/skorpion-suite/vision" / vision.ID
        place.mkdir(parents=True)
        (place / "ready").touch()
        self.assertEqual((vision.folder(), vision.removable()), (place, False))

    def test_the_old_models(self):
        for name in ("mirage", "engine", "other"):
            (self.place.parent / name).mkdir(parents=True)
            (self.place.parent / name / "f").write_bytes(b"12345")
        self.assertEqual(vision.old_size(), 10)
        vision.remove_old()
        self.assertEqual([p.name for p in self.place.parent.iterdir()], ["other"])


class Jobs(Base):
    def test_the_packages_come_first(self):
        for system, tool in (("apt", "apt-get"), ("pacman", "pacman")):
            ran, there = [], []
            self.patch(vision, "engine", lambda there=there: bool(there))
            self.patch(skm, "package_system", lambda system=system: system)

            def run(_job, argv, _password, ran=ran, there=there):
                ran.append(argv)
                if "update" not in argv:
                    there.append(1)
                return 0, ""
            self.patch(skm, "run_stream", run)
            skm.job_vision_install(Job(), "pw")
            self.assertIn(tool, ran[-1])
            self.assertEqual(ran[-1][-2:], vision.PACKAGES[system])
        self.assertTrue(vision.installed())

    def test_the_packages_fail(self):
        self.patch(vision, "engine", lambda: False)
        self.patch(skm, "package_system", lambda: "apt")
        self.patch(skm, "run_stream", lambda *_a: (100, "no such package"))
        self.assertRaisesRegex(RuntimeError, "no such package", skm.job_vision_install, Job(), "pw")
        self.assertEqual(self.asked, [])        # nothing big is downloaded for nothing

    def test_cancel(self):
        class Stopped(Job):
            def report(self, pct, text):
                self.cancelled = True
        self.assertRaises(skm.Cancelled, skm.job_vision_install, Stopped())
        self.assertFalse(vision.installed())


if __name__ == "__main__":
    unittest.main()
