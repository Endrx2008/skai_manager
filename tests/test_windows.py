# Copyright (C) 2026 Enrico Miot (EndrX)
# Licensed under GNU GPL v3 or later — see the LICENSE file or <https://www.gnu.org/licenses/>
# SPDX-License-Identifier: GPL-3.0-or-later
"""SKAI Manager and the setup wizard with a scan made up here: what they show and which jobs they start. No
window on the screen, no network, no root, no service.

    python3 -m unittest discover tests"""

import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import skai_engine as engine  # noqa: E402
import skai_manager as skm  # noqa: E402
import wizard  # noqa: E402

APP = skm.QtWidgets.QApplication.instance() or skm.QtWidgets.QApplication([])


def model(id, gb, recommended=False):
    return {"id": id, "name": id.upper(), "repo": "o/" + id, "gb": gb, "ram_min": 2, "ram_good": 4, "about": "a model",
            "license": "MIT", "fits": True, "reason": "it fits", "recommended": recommended, "tier": "ram", "speed": 5}


SCAN = {"machine": "RAM 8 GB, a CPU that computes 3.0x slower than its RAM reads, disk SSD", "ram": 8e9, "archs": ["qwen3"],
        "models": [model("small", 1), model("right", 2, True), model("big", 3)]}
VERSIONS = [dict(model("x", 1.5, True), version="Q4_K_M"), dict(model("x", 90), version="Q8_0", fits=False)]
STATE = {"installed": True, "problem": "", "engine_version": "v" + engine.VERSION, "taken": False, "shared": False, "scan": SCAN,
         "remote_cfg": {}, "remote_on": False, "api": True, "version": engine.VERSION, "error": "",
         "models": [{"name": "right:latest", "size": 2e9, "details": {"parameter_size": "4B"}}],
         "group": {"exists": True, "member": True, "session": True}, "skaifox": {"version": "", "firefox": False, "system": "apt"},
         "vision": False, "vision_partial": 0, "vision_old": 0, "apps": [], "settings": {}}


def setUpModule():
    folder = tempfile.mkdtemp()
    unittest.addModuleCleanup(shutil.rmtree, folder, ignore_errors=True)
    skm.LOG.path = Path(folder) / "test.log"        # the wizard's too: it is the same
    skm.LOG.open_file()
    unittest.addModuleCleanup(skm.LOG._file.close)


def wait(until, seconds=5):
    end = time.time() + seconds
    while not until() and time.time() < end:
        APP.processEvents()
        time.sleep(0.005)
    return until()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.patch(mock.patch.dict(os.environ, XDG_DATA_HOME=str(self.tmp / "data"), XDG_CONFIG_HOME=str(self.tmp / "config")))
        self.calls = []

    def patch(self, patcher):
        made = patcher.start()
        self.addCleanup(patcher.stop)
        return made

    def record(self, owner, name, answer=None):
        def called(*args, **_more):
            self.calls.append((name, *args[1:]))
            return answer
        called.__name__ = name
        self.patch(mock.patch.object(owner, name, called))


class Manager(Base):
    def setUp(self):
        super().setUp()
        self.state = dict(STATE)
        self.patch(mock.patch.object(skm, "read_state", lambda: dict(self.state)))
        self.window = skm.SkaiManager()
        self.addCleanup(self.window.deleteLater)
        wait(lambda: self.window.state)
        self.answers = []
        self.window.choose = lambda title, _text, _buttons, *_a, **_k: (self.calls.append(title), 0)[1]
        self.window.info = self.window.warn = lambda title, _text: self.calls.append(title)
        self.window.ask_password = lambda _reason: "secret"

    def test_cards_of_the_scan(self):
        self.assertEqual(self.window.scan_cards, ["small", "right", "big"])
        self.assertTrue(self.window.cards["right"].property("installed"))
        self.assertIn("RAM 8 GB, disk SSD", self.window.scan_text.text())
        self.window._got_state(dict(self.state, scan=dict(SCAN, models=SCAN["models"][:2])))
        self.assertNotIn("big", self.window.cards)

    def test_download(self):
        self.record(skm, "job_pull", "big:latest")
        self.patch(mock.patch.object(skm, "free_space", lambda: 10e9))
        self.window.request_download("right", 2e9)
        self.assertEqual(self.calls, ["Download"])              # it is already there
        self.window.cards["big"].clicked.emit()
        wait(lambda: ("job_pull", "big") in self.calls)
        self.assertIn(("job_pull", "big"), self.calls)

    def test_versions(self):
        self.window._show_versions("o/x", VERSIONS)
        buttons = [self.window.version_row.itemAt(i).widget() for i in range(2)]
        self.assertEqual([b.text() for b in buttons], ["Q4_K_M  ·  1.50 GB  ★", "Q8_0  ·  90.00 GB"])
        self.window._update_enabled()
        self.assertEqual([b.isEnabled() for b in buttons], [True, False])

    def test_another_program_on_the_port(self):
        self.state.update(installed=False, api=False, taken=True, models=[])
        self.window._got_state(dict(self.state))
        self.record(skm, "job_find_port", ("old.service", False))
        self.record(skm, "job_free_port")
        self.record(skm, "job_install_engine", True)
        self.window.install_engine()
        wait(lambda: any(c[0] == "job_install_engine" for c in self.calls))
        self.assertEqual([c for c in self.calls if isinstance(c, tuple)], [
            ("job_find_port", "secret"), ("job_free_port", "secret", "old.service", False), ("job_install_engine", False)])
        self.assertIn("Another program is in the way", self.calls)      # asked before turning it off


class SetupDone(unittest.TestCase):
    """When SKAI Manager opens instead of the wizard."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        self.models = {}
        for target, name, value in ((skm, "SETUP_DONE", self.home / "config" / "suite" / "wizard-done"),
                                    (skm, "HOME_WIZARD", self.home / ".launcher" / "wizard.py"),
                                    (skm, "load_remote", dict), (skm, "engine_installed", lambda: True),
                                    (engine, "models", lambda: self.models)):
            patch = mock.patch.object(target, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def test_new_user(self):
        self.assertFalse(skm.setup_done())
        self.models["small"] = {"kind": "embedding"}
        self.assertFalse(skm.setup_done())
        self.models["right"] = {"kind": "chat"}
        self.assertTrue(skm.setup_done())

    def test_mark(self):
        wizard.mark_done()
        self.assertTrue(skm.SETUP_DONE.exists() and skm.setup_done())

    def test_older_skorpion_os(self):
        skm.HOME_WIZARD.parent.mkdir()
        skm.HOME_WIZARD.touch()
        self.assertFalse(skm.setup_done())
        skm.HOME_WIZARD.unlink()                    # it deleted itself when it was over
        self.assertTrue(skm.setup_done())

    def test_remote(self):
        with mock.patch.object(skm, "load_remote", lambda: {"connected": True}):
            self.assertTrue(skm.setup_done())


class MemoryOfFirefox(unittest.TestCase):
    """Where skaifox-memory comes from."""

    def install(self, system, found="skaifox-memory | 1.9.0 | repository", path=None):
        commands = []

        def stream(_job, argv, _password):
            commands.append(" ".join(a for a in argv if a not in ("sudo", "env", "DEBIAN_FRONTEND=noninteractive")))
            return 0, ""
        with mock.patch.object(skm, "package_system", lambda: system), mock.patch.object(skm, "run_stream", stream), \
                mock.patch.object(skm, "run", lambda argv, timeout=0: (0, found)), \
                mock.patch.object(skm.requests, "get", side_effect=OSError("GitHub asked")):
            skm.job_skaifox_install(mock.Mock(cancelled=False), "secret", path)
        return commands

    def test_debian(self):
        self.assertEqual(self.install("apt"), ["apt-get update", "apt-get install -y --reinstall skaifox-memory"])

    def test_debian_without_the_repository(self):
        with self.assertRaisesRegex(RuntimeError, "repository of Skorpion OS"):
            self.install("apt", found="")

    def test_arch(self):
        with self.assertRaisesRegex(RuntimeError, "GitHub asked"):
            self.install("pacman")

    def test_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "skaifox-memory_1.9.0_all.deb"
            path.touch()
            commands = self.install("apt", path=str(path))
        self.assertEqual(len(commands), 1)
        self.assertRegex(commands[0], r"^apt-get install -y --reinstall /tmp/skaifox-memory-\S+\.deb$")


class Wizard(Base):
    def setUp(self):
        super().setUp()
        self.patch(mock.patch.object(wizard.SkaiSetupWindow, "showFullScreen", lambda _self: None))
        self.patch(mock.patch.object(wizard, "internet_ok", lambda: True))
        self.patch(mock.patch.object(skm, "port_taken", lambda: False))
        self.patch(mock.patch.object(engine, "problem", lambda: ""))
        self.record(skm, "job_install_programs")
        self.record(skm, "job_scan", SCAN)
        self.window = wizard.SkaiSetupWindow()
        self.addCleanup(self.window.deleteLater)
        wait(lambda: self.window._screen == self.window._show_welcome)

    def prepare(self):
        self.window._show_prepare()
        self.assertTrue(wait(lambda: self.window._screen == self.window._show_model_select))

    def plan(self):
        """What the install would do."""
        made = []
        self.window._ask_sudo = lambda _why: ""
        self.patch(mock.patch.object(wizard.SetupWorker, "run", lambda worker: made.extend(worker.plan)))
        self.window._install_now()
        wait(lambda: made)
        self.window._thread.quit()
        self.window._thread.wait()
        return made

    def test_the_recommended_model(self):
        self.prepare()
        self.assertEqual(self.window._selected, "right")
        self.window._model_chosen()
        self.window._show_confirm()
        self.assertEqual(self.plan(), [("engine", None), ("model", "right"), ("secondary", "embeddinggemma"),
                                       ("vision", skm.skai_vision.ID), ("apps", None)])

    def test_a_model_of_hugging_face(self):
        self.prepare()
        self.patch(mock.patch.object(engine, "versions", lambda _repo: VERSIONS))
        self.window._search_edit.setText("o/X-GGUF")
        self.window._enter_pressed()
        wait(lambda: self.window._versions_for)
        self.window._version_clicked("o/X-GGUF", VERSIONS[0])
        self.assertEqual(self.window._text_model()[:3], ("o/X-GGUF:Q4_K_M", "X Q4_K_M", 1.5e9))
        self.window._model_chosen()
        self.assertEqual(self.plan()[1], ("model", "o/X-GGUF:Q4_K_M"))

    def test_an_old_processor_can_use_another_pc(self):
        self.patch(mock.patch.object(engine, "problem", lambda: "too old"))
        self.window._show_prepare()
        self.assertEqual(self.window._prepare_bar.lbl.text(), "too old")
        self.assertEqual(self.calls, [])
        self.window._prepare_remote()
        self.assertEqual(self.window._screen, self.window._show_remote)
        self.window._back_to_models()
        self.assertEqual(self.window._screen, self.window._show_welcome)

    def test_worker(self):
        for name, answer in (("job_service", True), ("job_pull", "right:latest"), ("job_vision_install", None),
                             ("group_state", {"exists": False, "member": False}), ("skaifox_state", {"firefox": False, "system": "", "version": ""}),
                             ("api_models", STATE["models"])):
            self.patch(mock.patch.object(skm, name, lambda *_a, _answer=answer, **_k: _answer))
        worker, ended = wizard.SetupWorker("", [("engine", None), ("model", "right"), ("apps", None)]), []
        worker.finished.connect(lambda ok, why: ended.append((ok, why)))
        worker.run()
        self.assertEqual((ended, worker.chat_model), ([(True, "")], "right"))

    def test_nothing_is_left_behind(self):
        for name in ("colibri", "llama"):
            engine._write(engine.program_dir(name) / "skai.json", {"version": "v1"})
        wizard.remove_unused_engine()
        self.assertFalse(engine.installed())


if __name__ == "__main__":
    unittest.main()
