"""Offline routing and transport tests. No credentials, GPU or network needed."""
import asyncio
import base64
from importlib.util import find_spec
import io
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import httpx
from PIL import Image

from figure_models import DEFAULT_MODEL, GROUPS, ROLES, Router, api_call, codex_choices, inline_image
from figure_workflow import settings
from figure_hints import STYLE_HINTS_MARKER


def raster():
    buf = io.BytesIO()
    Image.new("RGB", (128, 64), "teal").save(buf, "PNG")
    return base64.b64encode(buf.getvalue()).decode()


def fake_response(url, **kwargs):
    request = httpx.Request("POST", url)
    if url.endswith(("/generations", "/edits")):
        result = {"data": [{"b64_json": raster()}]}
    else:
        body = kwargs["json"]
        content = body["messages"][0]["content"]
        if "modalities" in body:
            msg = {"images": [{"image_url": {"url": "data:image/png;base64," + raster()}}]}
        elif isinstance(content, list):
            msg = {"content": json.dumps({"critic_suggestions": "No changes needed.",
                                          "revised_description": "No changes needed."})}
        elif STYLE_HINTS_MARKER in content:
            msg = {"content": "A to B\n" + STYLE_HINTS_MARKER + '{"nodes":[{"id":"a","text":"A"}]}'}
        else:
            msg = {"content": "Two nodes."}
        result = {"choices": [{"message": msg}]}
    return httpx.Response(200, json=result, request=request)


CONFIG = {"mode": "api", "api": {"chat_model": "planner", "image_model": "artist"},
          "routes": {"vision": {"model": "reviewer"}, "svg": {"model": "designer"}}}


@patch.dict(os.environ, FIGURE_API_KEY="private-example")
class RoutingTests(unittest.TestCase):
    def test_codex_choices(self):
        with TemporaryDirectory() as folder, patch.dict(os.environ, CODEX_HOME=folder):
            self.assertEqual(codex_choices(), [DEFAULT_MODEL])
            desktop = Path(folder) / "models_cache.codex_work_desktop.json"
            desktop.write_text(json.dumps({"models": [{"slug": "desktop", "visibility": "list"}]}))
            cli = Path(folder) / "models_cache.json"
            cli.write_text("{")
            self.assertEqual(codex_choices(), ["desktop"])
            cli.write_text(json.dumps({"models": [
                {"slug": "first", "visibility": "list"}, {"slug": "internal", "visibility": "hide"},
                None, {"slug": "second", "visibility": "list"}, {"slug": "first", "visibility": "list"}]}))
            self.assertEqual(codex_choices(), ["first", "second"])

    def test_mixed(self):
        with patch("shutil.which", return_value="fake.exe"), patch("figure_codex.codex_turn", return_value="ok") as cli:
            router = Router({"mode": "mixed", "api": CONFIG["api"], "routes": {
                "text": {"backend": "api"}, "svg": {"backend": "codex", "codex_model": "local"}}})
            self.assertEqual(router.call("svg", {}, None), "ok")
            cli.assert_called_once_with({}, None, "fake.exe", "local")
            self.assertEqual(router.route("text").model, "planner")
            with self.assertRaises(ValueError):
                router.route("edit")
            self.assertEqual(Router().route("generate").backend, "codex")

    @patch("shutil.which", side_effect=AssertionError("API must never check Codex"))
    @patch("httpx.post", side_effect=fake_response)
    def test_api(self, post, _):
        router = Router(CONFIG)
        text = {"messages": [{"role": "user", "content": "example"}]}
        for role in ("svg", "correct", "text"):
            router.call(role, text, None)
            self.assertEqual(post.call_args.kwargs["json"]["model"], "designer" if role == "svg" else "planner")
            self.assertEqual(post.call_args.kwargs["headers"]["Authorization"], "Bearer private-example")
            self.assertNotIn("private-example", repr(router.route(role)))
        for protocol in ("images", "chat"):
            router = Router({**CONFIG, "api": {**CONFIG["api"], "image_protocol": protocol}})
            result = api_call(router.route("generate"), "generate", text)
            image = result["choices"][0]["message"]["images"][0]
            edit = {"messages": [{"role": "user", "content": [image, {"type": "text", "text": "edit"}]}]}
            msg = router.call("edit", edit, None)["choices"][0]["message"]
            self.assertEqual(inline_image(msg), base64.b64decode(raster()))
            if protocol == "images":
                self.assertTrue(post.call_args.args[0].endswith("/images/edits"))
                self.assertEqual(post.call_args.kwargs["data"]["prompt"], "edit")
                self.assertIn("image", post.call_args.kwargs["files"])
            else:
                self.assertIn("image", post.call_args.kwargs["json"]["modalities"])

    def test_missing_key_and_http_error(self):
        with patch.dict(os.environ, FIGURE_API_KEY=""), self.assertRaisesRegex(ValueError, "FIGURE_API_KEY"):
            Router(CONFIG).route("svg")
        response = httpx.Response(401, text="private-example", request=httpx.Request("POST", "https://example.org"))
        with patch("httpx.post", return_value=response), self.assertRaisesRegex(RuntimeError, "401") as failure:
            Router(CONFIG).call("correct", {"messages": []}, None)
        self.assertNotIn("private-example", str(failure.exception))


class GroupTests(unittest.TestCase):
    def ui(self, mode, **overrides):
        fields = []
        for group in GROUPS:
            fields.extend(["codex" if group == "image" else "api", "cli-" + group, group])
        for role in ROLES:
            fields.extend(overrides.get(role, ["api", None, "  "]))
        config, key = settings(mode, "https://example.org/v1", "private-example", "images", "", *fields)
        self.assertNotIn(key, json.dumps(config))
        return Router(config, session_key=key)

    @patch("shutil.which", return_value="mock.exe")
    def test_inherit_and_override(self, _):
        router = self.ui("mixed")
        self.assertFalse(router.routes)
        for group, stages in {"light": ["text"], "visual": ["vision", "analysis"],
                              "reasoning": ["plan_text", "plan_vision", "svg", "correct"],
                              "cli-image": ["generate", "edit"]}.items():
            for stage in stages:
                self.assertEqual(router.route(stage).model, group)
        router = self.ui("mixed", vision=["codex", "special", "unused"], edit=["api", None, "fix"])
        self.assertEqual(set(router.routes), {"vision", "edit"})
        self.assertEqual(router.route("plan_vision").model, "special")
        self.assertEqual(router.route("vision").model, "special")
        self.assertEqual(router.route("plan_text").model, "reasoning")
        self.assertEqual(router.route("edit").model, "fix")
        self.assertEqual(router.route("generate").model, "cli-image")
        self.assertEqual(self.ui("mixed", edit=["api", "unused", " "]).route("edit").model, "cli-image")

    @patch("shutil.which", return_value="mock.exe")
    def test_global_modes_and_legacy_routes(self, _):
        for mode, expected in (("api", "remote"), ("codex", "local")):
            router = self.ui(mode, **{role: ["api", "local", "remote"] for role in ROLES})
            for stage in (*ROLES, "analysis", "plan_text", "plan_vision"):
                self.assertEqual((router.route(stage).backend, router.route(stage).model), (mode, expected))
        legacy = Router(CONFIG, session_key="test")
        self.assertEqual(legacy.route("analysis"), legacy.route("svg"))
        self.assertEqual(legacy.route("plan_vision"), legacy.route("vision"))
        self.assertEqual(legacy.route("plan_text"), legacy.route("text"))


@unittest.skipUnless(find_spec("gradio"), "run inside PaperBanana venv")
class PaperTests(unittest.TestCase):
    def test_auto_retrieval_and_visual_planner(self):
        from run_paperbanana_codex import REPO, run
        refs = REPO / "data/PaperBananaBench/diagram/ref.json"
        if not refs.exists():
            self.skipTest("Optional reference examples unavailable")
        examples = json.loads(refs.read_text(encoding="utf8"))[:10]
        if not all((refs.parent / row["path_to_gt_image"]).is_file() for row in examples):
            self.skipTest("Optional reference images unavailable")
        calls = []

        def respond(url, **kwargs):
            body = kwargs["json"]
            calls.append(body["model"])
            if body["model"] == "light":
                answer = json.dumps({"top10_diagrams": [row["id"] for row in examples]})
            elif body["model"] == "reasoning" and isinstance(body["messages"][0]["content"], list):
                answer = "Draw a flow chart."
            else:
                return fake_response(url, **kwargs)
            return httpx.Response(200, request=httpx.Request("POST", url),
                                  json={"choices": [{"message": {"content": answer}}]})

        config = {"mode": "api", "groups": {group: {"model": group} for group in GROUPS}}
        with TemporaryDirectory() as folder, patch("httpx.post", side_effect=respond):
            asyncio.run(run(Path(folder), Router(config, session_key="test"), method="Method", caption="Diagram",
                            aspect_ratio="4:3", count_candidates=1, critic_rounds=1, retrieval="auto"))
        self.assertEqual(calls[:3], ["light", "reasoning", "reasoning"])
        self.assertIn("image", calls)
        self.assertEqual(calls[-1], "visual")

    def test_grouped_paper(self):
        from run_paperbanana_codex import run
        for rounds in (0, 1):
            groups = {"reasoning": {"model": "planner"}, "image": {"model": "artist"}}
            if rounds:
                groups["visual"] = {"model": "reviewer"}
            router = Router({"mode": "api", "groups": groups}, session_key="test")
            with TemporaryDirectory() as folder, patch("httpx.post", side_effect=fake_response) as post:
                asyncio.run(run(Path(folder), router, method="Method", caption="Diagram",
                                aspect_ratio="4:3", count_candidates=1, critic_rounds=rounds, retrieval="none"))
                models = [call.kwargs["json"]["model"] for call in post.call_args_list]
                self.assertEqual(models[:2], ["planner", "planner"])
                self.assertIn("artist", models)
                self.assertEqual([name for name in models[2:] if name != "artist"], ["reviewer"] * rounds)

    @patch.dict(os.environ, FIGURE_API_KEY="private-example", GRADIO_ANALYTICS_ENABLED="False")
    def test_mixed_paper_with_real_revision(self):
        from run_paperbanana_codex import run
        from figure_handoff import Handoff, export_candidate
        config = {"mode": "mixed", "api": CONFIG["api"], "routes": {
            "text": {"backend": "api"}, "vision": {"backend": "api", "model": "reviewer"},
            "generate": {"backend": "codex", "codex_model": "codex-runner"}}}
        drawings = []

        async def mock_codex(adapter, kind, prompt):
            self.assertEqual((kind, adapter.model), ("image", "codex-runner"))
            drawings.append(prompt)
            path = adapter.calls / "mock.png"
            path.write_bytes(base64.b64decode(raster()))
            return path

        def revise(url, **kwargs):
            if kwargs["json"]["model"] == "reviewer":
                reply = {"critic_suggestions": "Change A to B", "revised_description": "Draw B",
                         "crafteditor_hints": {"nodes": [{"id": "b", "text": "B"}]}}
                return httpx.Response(200, request=httpx.Request("POST", url),
                                      json={"choices": [{"message": {"content": json.dumps(reply)}}]})
            return fake_response(url, **kwargs)

        with TemporaryDirectory() as folder, patch("httpx.post", side_effect=revise), \
                patch("shutil.which", return_value="mock.exe"), patch("figure_codex.PaperCodex.run_turn", mock_codex):
            root = Path(folder)
            asyncio.run(run(root, Router(config), method="Method", caption="Diagram",
                            aspect_ratio="4:3", count_candidates=1, critic_rounds=1, retrieval="none"))
            self.assertIn("Draw B", drawings[-1])
            handoff = Handoff.load(export_candidate(root / "results.json", 1, root / "picked"))
            self.assertEqual(handoff.hints["nodes"][0]["id"], "b")
            self.assertEqual(handoff.drawing["selected_description"], "Draw B")

    @patch.dict(os.environ, FIGURE_API_KEY="private-example", GRADIO_ANALYTICS_ENABLED="False")
    def test_paper_candidates(self):
        from run_paperbanana_codex import run
        from figure_handoff import export_candidate, Handoff
        for rounds in (0, 1):
            with TemporaryDirectory() as folder, patch("httpx.post", side_effect=fake_response) as post:
                root = Path(folder)
                with patch("figure_models.Router.codex", side_effect=AssertionError):
                    asyncio.run(run(root, Router(CONFIG), method="Method", caption="Diagram",
                                    aspect_ratio="16:9", count_candidates=2, critic_rounds=rounds, retrieval="none"))
                results = json.loads((root / "results.json").read_text(encoding="utf8"))
                self.assertEqual([row["candidate_id"] for row in results], [0, 1])
                self.assertEqual(sum(c.kwargs["json"]["model"] == "reviewer" for c in post.call_args_list), 2*rounds)
                self.assertFalse((root / "crafteditor").exists())
                self.assertTrue((root / "candidate-2.jpg").exists())
                handoff = Handoff.load(export_candidate(root / "results.json", 2, root / "picked"))
                self.assertEqual(handoff.hints["nodes"][0]["id"], "a")
                self.assertEqual(len(handoff.drawing["critic_history"]), rounds)


if __name__ == "__main__":
    unittest.main()
