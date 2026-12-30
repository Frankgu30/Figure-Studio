"""Isolated two-step tests. Set FIGURE_TEST_LOOPBACK=1 to include the local API double."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.util import find_spec
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch

from PIL import Image

import figure_workflow as jobs
import figure_providers as providers
from figure_handoff import Handoff
from test_figure_models import CONFIG, fake_response, raster


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        patcher = patch.object(jobs, "STUDIO", self.root)
        patcher.start()
        self.addCleanup(patcher.stop)

    @unittest.skipUnless(find_spec("gradio"), "run inside PaperBanana venv")
    def test_manual_and_generated_caption_inputs(self):
        from figure_studio import build, generate, make_caption, read_paper
        ui = build()
        functions = {f.fn: f for f in ui.fns.values() if f.fn}
        upload = functions[read_paper]
        caption_editor = functions[make_caption].outputs[0]
        self.assertNotIn(caption_editor, upload.outputs)
        self.assertTrue(caption_editor.interactive)
        self.assertEqual(functions[generate].inputs[:2], [upload.outputs[0], caption_editor])
        self.assertEqual(functions[make_caption].inputs[1].label, "图注语言")
        for removed in ("提取章节", "PDF 页码", "绘图范围与图注要求", "按范围重新提取"):
            self.assertNotIn(removed, str(ui.config["components"]))
        book, default, values = providers.initial()
        from gradio.data_classes import FileData
        source = "\\section{方法}\n第一段 $x_i$\n末段"
        path = self.root / "method.tex"
        path.write_text(source, encoding="utf-8", newline="\n")
        uploaded = upload.inputs[0].preprocess(FileData(path=str(path)))
        method, status = read_paper(uploaded)
        self.assertEqual(method, source)
        self.assertIn("LaTeX", status)
        method += "\n手动修改"
        with patch("figure_studio.draft_caption", return_value="自动图注") as draft:
            caption = make_caption(method, "中文", book, default, *values)
            self.assertEqual(draft.call_args.args[:2], (method, "中文"))
        for text in ("手写绘图目标", caption + "，突出融合模块"):
            with patch.object(jobs, "execute", return_value=["mock"]) as execute:
                job = generate(method, text, "16:9", 1, 0, "none", "7-9cm", book, default, *values)
                next(job)
                next(job)
                job.close()
                folder, args, _ = execute.call_args.args
                self.assertEqual((folder / "method.txt").read_text(encoding="utf8"), method)
                self.assertEqual(args[args.index("--caption") + 1], text)

    def test_wait_for_selection(self):
        job, args = jobs.prepare_generation("方法", "图注", "16:9", 3, 0, "none", "7-9cm", CONFIG)
        self.assertEqual(args[0], jobs.PAPER)
        self.assertEqual(args[args.index("--critic-rounds")+1], 0)
        self.assertEqual(args[args.index("--candidates")+1], 3)
        self.assertNotIn(jobs.EDITOR, args)
        saved = job / "results.json"
        saved.write_text(json.dumps([{"candidate_id": i, "caption": str(i),
            "target_diagram_desc0_base64_jpg": raster()} for i in (0, 1, 2)]), encoding="utf8")
        items = jobs.candidates(saved, job / "handoff")
        with self.assertRaises(ValueError):
            jobs.prepare_conversion(items, None, None, False, False, True, True, 3, CONFIG)
        self.assertEqual(len(list(self.root.iterdir())), 1)
        _, args = jobs.prepare_conversion(items, "候选图 2", None, False, True, True, False, 3, CONFIG)
        self.assertEqual(args[0], jobs.EDITOR)
        self.assertEqual(Handoff.load(args[args.index("--handoff")+1]).caption, "1")
        self.assertIn("--correct", args)
        self.assertIn("--no-drawing-context", args)
        self.assertIn("--sam-only", args)
        self.assertEqual(args[args.index("--refine-iters")+1], 3)

    def test_standalone(self):
        job, args = jobs.prepare_conversion({}, None, Image.new("RGB", (5, 5)), True, False, True, True, 4, CONFIG)
        self.assertNotIn("--handoff", args)
        self.assertNotIn("--correct", args)
        self.assertTrue((job / "input.png").exists())
        self.assertNotIn(jobs.PAPER, args)

    @unittest.skipUnless(os.getenv("FIGURE_TEST_LOOPBACK") == "1", "opt-in local HTTP test")
    def test_discovery(self):
        calls = []

        class ListAPI(BaseHTTPRequestHandler):
            def do_GET(self):
                calls.append(self.path)
                if self.headers.get("Authorization") != "Bearer local-dummy":
                    self.send_error(401)
                    return
                if self.path == "/redirect/models":
                    self.send_response(302)
                    self.send_header("Location", "/v1/models")
                else:
                    self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"data":[{"id":"demo-one"},{"id":"demo-two"}]}')

        with ThreadingHTTPServer(("127.0.0.1", 0), ListAPI) as server:
            Thread(target=server.serve_forever, daemon=True).start()
            host = f"http://127.0.0.1:{server.server_port}"
            try:
                book, uid = providers.update_provider({}, "new", "Demo", "api", "", host + "/v1/",
                                                       "local-dummy", True, "images", "", False)
                self.assertEqual(book[uid].models, ("demo-one", "demo-two"))
                with self.assertRaisesRegex(ValueError, "401"):
                    providers.discover(book, uid, host + "/v1", "wrong")
                with self.assertRaisesRegex(ValueError, "302"):
                    providers.discover({}, "new", host + "/redirect", "local-dummy")
                self.assertEqual(calls, ["/v1/models", "/v1/models", "/redirect/models"])
            finally:
                server.shutdown()

    @unittest.skipUnless(os.getenv("FIGURE_TEST_LOOPBACK") == "1", "opt-in local HTTP test")
    def test_local_api(self):
        calls = []
        secret = {"FIGURE_PROVIDER_KEY_text": "test-only-local-secret",
                  "FIGURE_PROVIDER_KEY_art": "second-local-secret"}

        class MockAPI(BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                kind = "text" if self.path.endswith("/chat/completions") else "art"
                if self.headers.get("Authorization") != "Bearer " + secret["FIGURE_PROVIDER_KEY_" + kind]:
                    self.send_error(401)
                    return
                payload = json.loads(body) if self.path != "/v1/images/edits" else {}
                calls.append((self.path, payload.get("model")))
                response = fake_response("http://localhost" + self.path, json=payload)
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(response.content)))
                self.end_headers()
                self.wfile.write(response.content)

        with ThreadingHTTPServer(("127.0.0.1", 0), MockAPI) as server:
            Thread(target=server.serve_forever, daemon=True).start()
            config = {"mode": "api", "api": {"base_url": f"http://127.0.0.1:{server.server_port}/v1",
                                             "key_env": "FIGURE_PROVIDER_KEY_text"},
                      "groups": {"reasoning": {"model": "planner"}, "visual": {"model": "designer"},
                                 "image": {"model": "artist", "key_env": "FIGURE_PROVIDER_KEY_art"}},
                      "routes": {"vision": {"model": "reviewer"}}}
            try:
                with patch.dict(os.environ, NO_PROXY="127.0.0.1,localhost", FIGURE_CODEX_PATH="not-installed"):
                    job, args = jobs.prepare_generation("方法", "图注", "16:9", 2, 1, "none", "7-9cm", config)
                    list(jobs.execute(job, args, secret))
                    items = jobs.candidates(job / "paperbanana" / "results.json", job / "handoff")
                    self.assertEqual(len(items), 2)
                    self.assertFalse(any("designer" in call for call in calls))
                    self.assertIn(("/v1/chat/completions", "reviewer"), calls)
                    self.assertIn(("/v1/chat/completions", "planner"), calls)
                    job2, args2 = jobs.prepare_conversion(items, "候选图 2", None, False, False, False, True, 2, config)
                    try:
                        list(jobs.execute(job2, args2 + ["--probe-codex"], secret))
                    except RuntimeError:
                        print((job2 / "run.log").read_text(encoding="utf8"))
                        raise
                    self.assertTrue((job2 / "conversion" / "codex-edited.png").exists())
                    self.assertIn(("/v1/chat/completions", "designer"), calls)
                    self.assertIn(("/v1/images/edits", None), calls)
                    self.assertIn(("/v1/images/generations", "artist"), calls)
                    for file in self.root.rglob("*"):
                        if file.is_file():
                            for token in secret.values():
                                self.assertNotIn(token.encode(), file.read_bytes())
            finally:
                server.shutdown()


if __name__ == "__main__":
    unittest.main()
