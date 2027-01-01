# Copyright (C) 2026 Enrico Miot (EndrX)
# Licensed under GNU GPL v3 or later — see the LICENSE file or <https://www.gnu.org/licenses/>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The engine: what it shows of a scan, the search, the downloads and the service. No network, no root, and
small stand-ins instead of Colibrì and llama.cpp.

    python3 -m unittest discover tests"""

import hashlib
import http.server
import io
import json
import os
import shutil
import sys
import tarfile
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import skai_colibri  # noqa: E402
import skai_engine as engine  # noqa: E402


def server(test, handler):
    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    test.addCleanup(s.server_close)
    test.addCleanup(s.shutdown)
    return s.server_port


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        env = mock.patch.dict(os.environ, XDG_DATA_HOME=str(self.tmp / "data"), XDG_CONFIG_HOME=str(self.tmp / "config"))
        env.start()
        self.addCleanup(env.stop)

    def patch(self, owner, name, value):
        p = mock.patch.object(owner, name, value)
        p.start()
        self.addCleanup(p.stop)

    def model(self, name, **about):
        engine._write(engine.models_dir() / name / "skai.json", dict({"kind": "chat", "params": "4B", "family": "qwen3",
                                                                      "context": 8192, "size": 5}, **about))


def found(id, gb, tier="ram", recommended=False, fits=True):
    return {"id": id, "gb": gb, "tier": tier, "recommended": recommended, "fits": fits}


class Choice(unittest.TestCase):
    def test_cards(self):
        scan = {"models": [found("c", 3, recommended=True), found("a", 1), found("b", 2), found("d", 4), found("e", 5),
                           found("f", 6), found("disk", 3.5, "ssd"), found("big", 3.6, fits=False)]}
        self.assertEqual([(b, m["id"]) for b, m in engine.cards(scan)],
                         [("LIGHT", "b"), ("RECOMMENDED", "c"), ("ADVANCED", "d"), ("ADVANCED", "e")])
        scan["models"] = [found("a", 1), found("b", 2, recommended=True)]
        self.assertEqual([b for b, _m in engine.cards(scan)], ["LIGHT", "RECOMMENDED"])
        self.assertEqual(engine.cards({}), [])

    def test_no_model_read_from_the_disk_for_minutes(self):
        def row(tier, speed, rank, fits=True):
            return {"recommended": False, "fits": fits, "est": {"tier": tier, "tok_s": speed}, "rank": rank}

        def recommend(rows):
            skai_colibri.recommend(rows, lambda r: r["rank"], lambda r: r["rank"] * r["est"]["tok_s"] ** 2)
        slow, small, best = row("ssd", 0.1, 9), row("ram", 3, 1), row("ram", 2, 2)
        slow["recommended"] = True
        recommend([slow, small, best, row("ram", 9, 9, fits=False)])
        self.assertEqual([r["recommended"] for r in (slow, small, best)], [False, False, True])
        quick = dict(row("ssd", 8, 9), recommended=True)        # fast enough: Colibrì's choice stays
        recommend([quick, best])
        self.assertTrue(quick["recommended"])
        tiny, heavy = row("ram", 0.7, 5), row("ram", 0.1, 12)   # all slow: the one worth the most for its speed
        recommend([tiny, heavy])
        self.assertEqual([tiny["recommended"], heavy["recommended"]], [True, False])

    def test_experts(self):
        key = b"qwen3moe.expert_count\x04\0\0\0"
        self.assertTrue(skai_colibri.experts(b"GGUF" + key + b"\x08\0\0\0"))
        self.assertFalse(skai_colibri.experts(b"GGUF" + key + b"\0\0\0\0") or skai_colibri.experts(b"GGUF"))

    def test_search(self):
        def m(id, arch="qwen3", total=4e9, **more):
            return dict({"id": id, "gguf": {"architecture": arch, "total": total}, "downloads": 1, "gated": False}, **more)
        answer = [m("x/huge", total=4e11), m("x/good"), m("x/llama", "llama"), m("x/gated", gated="manual"),
                  m("Qwen/Qwen3-Embedding-4B-GGUF"), m("x/rank", pipeline_tag="text-ranking"), {"id": "x/unknown"}]
        with mock.patch.object(engine, "_hub", lambda _path: answer):
            out = engine.search("x", ["qwen3"], ram=8e9)
        self.assertEqual([(r["repo"], r["params"], r["big"]) for r in out],
                         [("x/good", "4B", False), ("x/huge", "400B", True)])

    def test_params(self):
        self.assertEqual([engine.params_text(n) for n in (596049920, 4205751296, 2.8e12, None)], ["596M", "4.2B", "2.8T", ""])

    def test_json_only(self):
        for text in ('Here:\n```json\n{"a": "}\\"{", "b": [1]}\n```\nDone', '{"a": "}\\"{", "b": [1]}'):
            only = engine.JsonOnly()
            self.assertEqual(json.loads("".join(only.feed(c) for c in text)), {"a": '}"{', "b": [1]})
            self.assertTrue(only.done)


class Install(Base):
    def setUp(self):
        super().setUp()
        raw = io.BytesIO()
        with tarfile.open(fileobj=raw, mode="w:gz") as tar:
            entry = tarfile.TarInfo("top/hello")
            entry.size = 2
            tar.addfile(entry, io.BytesIO(b"hi"))
        body = self.body = raw.getvalue()

        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_):
                pass
        self.port = server(self, H)
        self.patch(engine.platform, "machine", lambda: "x86_64")
        self.patch(engine, "problem", lambda: "")
        self.programs(hashlib.sha256(body).hexdigest())

    def programs(self, sha, version="v1"):
        url = f"http://127.0.0.1:{self.port}/{version}/file.tar.gz"
        self.patch(engine, "PROGRAMS", {"x86_64": {n: (url, len(self.body), sha) for n in ("colibri", "llama")}})

    def test_install_and_uninstall(self):
        engine.install()
        self.assertEqual((engine.installed(), engine.program_version()), (True, "v1"))
        self.assertEqual((engine.program_dir("llama") / "hello").read_text(), "hi")
        self.programs(hashlib.sha256(self.body).hexdigest(), "v2")
        engine.install()
        self.assertEqual(engine.program_version(), "v2")
        self.model("m")
        engine.uninstall(False)
        self.assertEqual((engine.installed(), list(engine.models())), (False, ["m"]))
        engine.uninstall(True)
        self.assertEqual(engine.models(), {})

    def test_the_wrong_file_keeps_the_old_program(self):
        engine.install()
        self.programs("0" * 64, "v2")
        self.assertRaisesRegex(OSError, "checksum", engine.install)
        self.assertEqual(engine.program_version(), "v1")

    def test_an_old_processor(self):
        mock.patch.stopall()
        with mock.patch.object(engine.platform, "machine", lambda: "x86_64"), \
                mock.patch.object(Path, "read_text", lambda _p: "flags\t\t: sse4_2 avx\n"):
            self.assertIn("AVX2", engine.problem())

    def test_embedding(self):
        self.patch(engine, "HUB", f"http://127.0.0.1:{self.port}")
        entry = ("r/f.gguf", len(self.body), hashlib.sha256(self.body).hexdigest(), "23M", "bert", 512, "mean")
        self.patch(engine, "EMBEDDINGS", {"all-minilm": entry})
        self.assertEqual(engine.pull("all-minilm:latest"), "all-minilm")
        self.assertEqual(engine.models()["all-minilm"]["capabilities"], ["embedding"])
        self.assertRaises(InterruptedError, self.pull_stopped)

    def pull_stopped(self):
        engine.remove("all-minilm")
        engine.pull("all-minilm", cancelled=lambda: True)

    def test_a_name_that_is_not_one(self):
        self.assertRaises(engine.EngineError, engine.pull, "../../etc")
        self.assertRaises(engine.EngineError, engine.pull, "--help")


class FakeColibri(http.server.BaseHTTPRequestHandler):
    """Colibrì's gateway: says back what it was asked; can't be held to JSON; "long" never ends."""
    asked, left = [], []

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.asked.append((self.path, body, self.headers.get("Origin")))
        if body.get("format"):
            said = b'{"error": "`response_format` grammars are not supported by the qwen36 engine yet."}'
            self.send_response(400)
            self.send_header("Content-Length", str(len(said)))
            self.end_headers()
            self.wfile.write(said)
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson")
        self.end_headers()
        text = body["messages"][-1]["content"]
        try:
            for piece in (["x"] * 400 if text == "long" else list(text)):
                self.wfile.write(json.dumps({"message": {"role": "assistant", "content": piece}, "done": False}).encode() + b"\n")
                if text == "long":
                    time.sleep(0.01)
            self.wfile.write(json.dumps({"message": {"role": "assistant", "content": ""}, "done": True}).encode() + b"\n")
        except OSError:
            self.left.append(text)

    def log_message(self, *_):
        pass


class Serving(Base):
    def setUp(self):
        super().setUp()
        self.model("qwen3-4b", capabilities=["completion", "tools"])
        self.model("bge-m3", kind="embedding", family="bert", capabilities=["embedding"])
        FakeColibri.asked.clear()
        FakeColibri.left.clear()
        port = server(self, FakeColibri)
        self.patch(engine.Chat, "ready", lambda _self: port)
        self.patch(engine.Embedder, "vectors", lambda _self, _n, _m, texts: ([[float(len(t))] for t in texts], 3))
        self.start(False)

    def start(self, share):
        self.service = engine.Service(("127.0.0.1", 0), share)
        threading.Thread(target=self.service.serve_forever, daemon=True).start()
        self.addCleanup(self.service.close)
        self.addCleanup(self.service.shutdown)

    def ask(self, path, body=None, method=None, **headers):
        r = urllib.request.Request(f"http://127.0.0.1:{self.service.server_port}{path}",
                                   None if body is None else json.dumps(body).encode(), headers, method=method)
        try:
            with urllib.request.urlopen(r, timeout=10) as answer:
                return answer.status, answer.read().decode(), answer.headers
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode(), e.headers

    def chat(self, text, **more):
        return self.ask("/api/chat", dict({"model": "qwen3-4b:latest", "messages": [{"role": "user", "content": text}]}, **more))

    def test_what_the_apps_read(self):
        tags = {m["name"]: m["details"] for m in json.loads(self.ask("/api/tags")[1])["models"]}
        self.assertEqual(list(tags), ["bge-m3:latest", "qwen3-4b:latest"])
        self.assertEqual(tags["qwen3-4b:latest"]["parameter_size"], "4B")
        self.assertEqual(json.loads(self.ask("/api/show", {"model": "bge-m3"})[1])["capabilities"], ["embedding"])
        shown = json.loads(self.ask("/api/show", {"model": "qwen3-4b"})[1])
        self.assertEqual(shown["model_info"]["qwen3.context_length"], 8192)
        self.assertEqual(json.loads(self.ask("/api/ps")[1]), {"models": []})
        self.assertEqual(self.ask("/api/show", {"model": "other"})[0], 404)
        self.assertEqual(self.ask("/nothing")[0], 404)

    def test_chat(self):
        status, text, _h = self.chat("hey")
        lines = [json.loads(line) for line in text.splitlines()]
        self.assertEqual((status, "".join(m["message"]["content"] for m in lines), lines[-1]["done"]), (200, "hey", True))
        self.assertEqual(FakeColibri.asked[0][1]["model"], "qwen3-4b")
        self.assertEqual(self.ask("/api/chat", {"model": "bge-m3"})[0], 400)

    def test_json(self):
        schema = {"type": "object"}
        status, text, _h = self.chat('Sure: ```{"a": 1}``` ok', format=schema, stream=False)
        self.assertEqual((status, json.loads(json.loads(text)["message"]["content"])), (200, {"a": 1}))
        sent = FakeColibri.asked[-1][1]
        self.assertIn(json.dumps(schema), sent["messages"][0]["content"])
        self.assertNotIn("format", sent)
        lines = [json.loads(line) for line in self.chat('{"a": [2]} bye', format="json")[1].splitlines()]
        self.assertEqual(("".join(m["message"]["content"] for m in lines), lines[-1]["done"]), ('{"a": [2]}', True))
        self.assertEqual(json.loads(self.chat("no idea", format="json", stream=False)[1])["message"]["content"], "no idea")

    def test_the_app_goes_away(self):
        r = urllib.request.urlopen(f"http://127.0.0.1:{self.service.server_port}/api/chat", json.dumps(
            {"model": "qwen3-4b", "messages": [{"role": "user", "content": "long"}]}).encode(), timeout=10)
        r.readline()
        r.close()
        end = time.time() + 5
        while not FakeColibri.left and time.time() < end:
            time.sleep(0.05)
        self.assertEqual(FakeColibri.left, ["long"])

    def test_embeddings(self):
        self.assertEqual(json.loads(self.ask("/api/embed", {"model": "bge-m3", "input": ["a", "bb"]})[1])["embeddings"],
                         [[1.0], [2.0]])
        self.assertEqual(json.loads(self.ask("/api/embed", {"model": "bge-m3", "input": "a"})[1])["embeddings"], [[1.0]])
        self.assertEqual(json.loads(self.ask("/api/embeddings", {"model": "bge-m3", "prompt": "abc"})[1])["embedding"], [3.0])
        self.assertEqual(self.ask("/api/embed", {"model": "qwen3-4b", "input": "a"})[0], 400)

    def test_who_may_ask(self):
        status, _t, headers = self.ask("/api/tags", Origin="moz-extension://1234")
        self.assertEqual((status, headers["Access-Control-Allow-Origin"]), (200, "moz-extension://1234"))
        for headers in ({"Origin": "https://example.com"}, {"Host": "example.com"}, {"Host": "192.168.1.5"}):
            self.assertEqual(self.ask("/api/tags", **headers)[0], 403, headers)
        self.assertEqual(self.ask("/api/tags", method="OPTIONS", Origin="https://example.com")[0], 403)
        self.assertEqual(self.ask("/api/tags", method="OPTIONS", Origin="moz-extension://1")[0], 204)
        self.start(True)
        self.assertEqual(self.ask("/api/tags", Host="192.168.1.5:11434")[0], 200)
        self.assertEqual(self.ask("/api/tags", Host="example.com")[0], 403)

    def test_pull_and_delete(self):
        def pull(name, report, _cancelled):
            if name != "qwen3-8b":
                raise engine.EngineError(f"Model “{name}” not found.")
            report(50, "half")
            self.model(name)
        self.patch(engine, "pull", pull)
        lines = [json.loads(line) for line in self.ask("/api/pull", {"model": "qwen3-8b"})[1].splitlines()]
        self.assertEqual((lines[0]["completed"], lines[-1]), (50, {"status": "success"}))
        self.assertIn("error", self.ask("/api/pull", {"model": "x"})[1])
        self.assertEqual(self.ask("/api/delete", {"model": "qwen3-8b"}, "DELETE")[0], 200)
        self.assertNotIn("qwen3-8b", engine.models())

    def test_bad_requests(self):
        self.assertEqual(self.ask("/api/chat", [1])[0], 400)
        self.assertEqual(self.ask("/api/embed", {"model": "bge-m3", "input": [1]})[0], 400)


if __name__ == "__main__":
    unittest.main()
