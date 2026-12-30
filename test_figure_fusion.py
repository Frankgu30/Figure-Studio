"""Focused tests for handoff, upstream prompt hooks and source-bounded SVG patches."""

from __future__ import annotations

import base64
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PIL import Image

from figure_corrections import Drawing, apply_edits, correct_svg, extract_graph
from figure_handoff import Handoff, build_hints_from_description, crafteditor_context, export_candidate
from figure_hints import HINTS_FIELD, STAGE_HINTS_FIELD
from figure_svg_geometry import path_endpoints
from run_crafteditor_codex import conversion_id


SOURCE = "Text Encoder sends its output to Fusion. Fusion sends its result to Classifier."
EVIDENCE = {"paragraph": "p1", "quote": SOURCE}
NODE_NOTE = "Label the three modules Text Encoder, Fusion, and Classifier."
SVG_FIXTURE = '''<svg xmlns="http://www.w3.org/2000/svg" width="470" height="150" viewBox="0 0 470 150">
<defs><marker id="arrow" viewBox="0 0 8 6" refX="8" refY="3" markerWidth="8" markerHeight="6" orient="auto">
<path d="M0 0 L8 3 L0 6 Z" fill="#555"/></marker></defs>
<g transform="translate(10,0)"><rect x="10" y="30" width="95" height="55" fill="lightblue"/>
<text x="25" y="60">Text Enocder</text></g>
<rect x="170" y="30" width="100" height="55" fill="lightgreen"/><text x="188" y="60">Fusion</text>
<rect x="345" y="30" width="105" height="55" fill="gold"/><text x="361" y="60">Classifier</text>
{arrow}
</svg>'''
ARROW = '<path id="edge-a" d="M115 75 V105 H345 V75" stroke="#555" fill="none" marker-end="url(#arrow)"/>'
GRAPH = {"nodes": {node: {"label": label, "aliases": [], "evidence": EVIDENCE}
                   for node, label in (("n1", "Text Encoder"), ("n2", "Fusion"), ("n3", "Classifier"))},
         "edges": {"e1": {"source": "n1", "target": "n2", "condition": "", "evidence": EVIDENCE},
                   "e2": {"source": "n2", "target": "n3", "condition": "", "evidence": EVIDENCE}}}
BINDINGS = {"n1": {"box": "s1", "text": "s2"}, "n2": {"box": "s3", "text": "s4"},
            "n3": {"box": "s5", "text": "s6"}}
DRAWING_HINTS = {"assets": [{"name": "degraded photograph", "location": "top panel on the left"}],
                 "labels": [{"text": "Task ID", "location": "next to the dashed arrow"}],
                 "connections": [{"source": "Query", "target": "MINIconv", "location": "top panel"}]}


class FusionTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.svg = self.root / "input.svg"
        self.svg.write_text(SVG_FIXTURE.format(arrow=ARROW), encoding="utf-8")

    def test_export_uses_selected_result_and_matches_its_description(self):
        image = io.BytesIO()
        Image.new("RGB", (15, 10), "pink").save(image, "PNG")
        payload = base64.b64encode(image.getvalue()).decode("ascii")
        selected = "target_diagram_critic_desc0_base64_jpg"
        path = self.root / "results.json"
        path.write_text(json.dumps([{"candidate_id": 0, "visual_intent": "Overview",
            "eval_image_field": selected, selected: payload, "target_diagram_critic_desc0": "Chosen text",
            "target_diagram_critic_desc1": "Later draft", "target_diagram_critic_suggestions0": "Fix line"}]),
            encoding="utf-8")
        path = export_candidate(path, 1, self.root / "handoff")
        handoff = Handoff.load(path)
        self.assertEqual(handoff.method, "")
        self.assertEqual(handoff.drawing["selected_description"], "Chosen text")
        self.assertTrue(handoff.drawing["critic_history"][0]["selected_render"])
        handoff.image.write_bytes(b"different image")
        with self.assertRaisesRegex(ValueError, "does not match"):
            Handoff.load(path)

    def test_drawing_context_reaches_actual_skeleton_and_refine_hooks(self):
        from crafter.editor import composition
        from harness import compose, refine

        def capture(messages, **kwargs):
            return messages

        item = Handoff(self.root / "sample.png", SOURCE, "Overview",
                       {"selected_description": "Keep the blue encoder"})
        message = [{"role": "user", "content": [{"type": "text", "text": "CraftEditor request"}]}]
        with patch.object(compose, "call_model", capture), patch.object(refine, "call_model", capture):
            with crafteditor_context(item):
                for module, label in ((compose, "stage6_skeleton"), (refine, "stage6_refine_iter1")):
                    response = module.call_model(message, label=label)
                    self.assertIn("Keep the blue encoder", response[0]["content"][-1]["text"])
                    self.assertNotIn(SOURCE, response[0]["content"][-1]["text"])
                self.assertIs(compose.call_model(message, label="judge"), message)
            self.assertIs(compose.call_model, capture)
            self.assertIs(refine.call_model, capture)
        self.assertEqual(len(message[0]["content"]), 1)
        self.assertTrue(callable(composition.run))

    def test_advisory_hints_are_bound_to_selected_description_only(self):
        image = io.BytesIO()
        Image.new("RGB", (16, 16), "white").save(image, "PNG")
        png = base64.b64encode(image.getvalue()).decode("ascii")
        selected = "target_diagram_stylist_desc0"
        later = "target_diagram_critic_desc0"
        record = {"eval_image_field": selected + "_base64_jpg", selected + "_base64_jpg": png,
                  selected: "Selected", later: "Unselected revision",
                  STAGE_HINTS_FIELD: {selected: DRAWING_HINTS, later: {"labels": [{"text": "Stale", "location": "left"}]}}}
        source = self.root / "results.json"
        source.write_text(json.dumps(record), encoding="utf-8")
        manifest = export_candidate(source, 1, self.root / "selected",
                                    build_missing_hints=lambda _: self.fail("Already has selected hints"))
        self.assertEqual(Handoff.load(manifest).hints, DRAWING_HINTS)
        semantic = {"nodes": [{"id": "query", "text": "Query"}]}
        refreshed = export_candidate(source, 1, self.root / "refreshed",
                                     build_missing_hints=lambda _: semantic, refresh_hints=True)
        self.assertEqual(Handoff.load(refreshed).hints, semantic)
        self.assertEqual(Handoff.load(refreshed).image.read_bytes(), Handoff.load(manifest).image.read_bytes())
        with self.assertRaisesRegex(ValueError, "no valid nodes"):
            export_candidate(source, 1, self.root / "refreshed",
                             build_missing_hints=lambda _: {}, refresh_hints=True)
        self.assertEqual(Handoff.load(refreshed).hints, semantic)
        del record[STAGE_HINTS_FIELD][selected]
        source.write_text(json.dumps(record), encoding="utf-8")
        self.assertEqual(Handoff.load(export_candidate(source, 1, self.root / "legacy")).hints, {})
        built = export_candidate(source, 1, self.root / "with-hints", build_missing_hints=lambda _: DRAWING_HINTS)
        self.assertEqual(Handoff.load(built).hints, DRAWING_HINTS)

    def test_short_hints_use_only_selected_drawing_material_and_drop_malformed_items(self):
        drawing = {"selected_description": "Selected geometry", "planner_description": "Unselected plan",
                   "critic_history": [{"selected_render": True, "suggestions": "Selected review"},
                                      {"selected_render": False, "suggestions": "Unselected review"}]}

        def model(payload):
            prompt = payload["messages"][0]["content"][0]["text"]
            self.assertIn("Selected geometry", prompt)
            self.assertIn("Selected review", prompt)
            self.assertNotIn("Unselected", prompt)
            hints = {**DRAWING_HINTS, "assets": [*DRAWING_HINTS["assets"], {"name": "Missing location"}]}
            return {"choices": [{"message": {"content": json.dumps(hints)}}]}

        self.assertEqual(build_hints_from_description(drawing, model), DRAWING_HINTS)

    def test_stage_hints_reach_real_captioning_grounding_and_skeleton_entry_points(self):
        from crafter.editor import processing
        from crafter.editor.approach import test_text_referring_grounding as captioning
        from crafter.editor.caption_sam3_referring.build_referring_pairs import process_image
        from crafter.editor.config import Config
        from harness import compose, refine

        image = self.root / "original.png"
        cleaned = self.root / "case/extract/icons_only/cleaned.png"
        cleaned.parent.mkdir(parents=True)
        Image.new("RGB", (320, 192), "gray").save(image)
        Image.new("RGB", (160, 96), "gray").save(cleaned)
        handoff = Handoff(image, "Method stays archived", "Caption", {"selected_description": "Long prose", HINTS_FIELD: DRAWING_HINTS})
        request = [{"role": "user", "content": [{"type": "text", "text": "Skeleton prompt"}]}]
        icon = {"id": "ic01", "kind": "photograph", "simple_desc": "the degraded photograph",
                "detailed_desc": "photograph at the left of the top panel", "paperbanana_asset": 1,
                "bbox_norm": [.10, .25, .30, .50]}

        def caption(path, prompt, **kwargs):
            self.assertIn("degraded photograph", prompt)
            self.assertIn("top panel on the left", prompt)
            self.assertNotIn("Task ID", prompt)
            # The wrapper normalizes a fenced response for the grounding subprocess.
            data = {"icons": [icon]}
            return {"status": 200, "data": data, "content": "```json\n" + json.dumps(data) + "\n```"}

        def capture(messages, **kwargs):
            return messages[-1]["content"][-1]["text"]

        class SAM3Fixture:
            def segment_text(self, path, prompts, **kwargs):
                self.asserted_prompt = prompts[0]
                return [{"x1": 220, "y1": 48, "x2": 284, "y2": 96, "score": .99},
                        {"x1": 32, "y1": 48, "x2": 96, "y2": 96, "score": .72}]

        with patch.object(captioning, "call_vlm", caption), patch.object(compose, "call_model", capture), patch.object(refine, "call_model", capture):
            with crafteditor_context(handoff):
                staged = processing._caption_elements("fixture", cleaned, Config())
                prompt = compose.call_model(request, label="stage6_skeleton")
                self.assertIn('"text":"Task ID"', prompt)
                self.assertIn('"target":"MINIconv"', prompt)
                self.assertNotIn("Long prose", prompt)
                self.assertNotIn("degraded photograph", prompt)
                self.assertIn("Long prose", refine.call_model(request, label="stage6_refine_iter1"))
            self.assertIs(captioning.call_vlm, caption)
            with crafteditor_context(handoff, use_stage_hints=False):
                self.assertIs(captioning.call_vlm, caption)
                self.assertIn("Long prose", compose.call_model(request, label="stage6_skeleton"))

        sidecar = staged.with_name("stage2_simple_bbox.json")
        sam3 = SAM3Fixture()
        guided = process_image("guided", image, cleaned, staged, sidecar, self.root / "guided", sam3)
        legacy = process_image("legacy", image, cleaned, staged, None, self.root / "legacy", sam3)
        self.assertEqual(sam3.asserted_prompt, "the degraded photograph")
        self.assertEqual(guided["pairs"][0]["sam3_bbox"], [32, 48, 96, 96])
        self.assertEqual(legacy["pairs"][0]["sam3_bbox"], [220, 48, 284, 96])
        self.assertNotEqual(conversion_id(handoff, "model", False, True),
                            conversion_id(handoff, "model", False, True, use_stage_hints=False))

    def test_reroutes_wrong_and_reverse_arrows_and_adds_a_missing_arrow(self):
        for wrong_path in (ARROW, ARROW.replace("M115 75 V105 H345 V75", "M170 58 H115")):
            with self.subTest(path=wrong_path):
                self.svg.write_text(SVG_FIXTURE.format(arrow=wrong_path), encoding="utf-8")
                drawing, applied, rejected = apply_edits(self.svg, GRAPH, {"bindings": BINDINGS, "edits": [
                    {"kind": "label", "node": "n1"}, {"kind": "arrow", "edge": "e1", "existing": "s7"},
                    {"kind": "arrow", "edge": "e2", "existing": None}]})
                self.assertFalse(rejected)
                self.assertEqual(len(applied), 3)
                self.assertEqual(drawing.elements["s2"].label, "Text Encoder")
                self.assertEqual(drawing.elements["s7"].geometry, ((115, 57.5), (170, 57.5)))
                original_id = drawing.elements["s7"].xml.get("id")
                new_path = drawing.elements["s7"].xml.get("d")
                self.assertEqual(original_id, "edge-a")
                self.assertEqual(path_endpoints(new_path), ((115, 57.5), (170, 57.5)))
                self.assertEqual(drawing.elements["s8"].geometry, ((270, 57.5), (345, 57.5)))

    def test_preserves_an_arrow_that_is_already_supported(self):
        self.svg.write_text(SVG_FIXTURE.format(arrow=ARROW.replace("M115 75 V105 H345 V75", "M270 58 H345")),
                            encoding="utf-8")
        _, applied, rejected = apply_edits(self.svg, GRAPH, {"bindings": BINDINGS, "edits": [
            {"kind": "arrow", "edge": "e1", "existing": "s7"},
            {"kind": "arrow", "edge": "e2", "existing": None}]})
        self.assertFalse(applied)
        self.assertEqual(len(rejected), 2)

    def test_handoff_supports_arrow_and_figure_text_corrections(self):
        arrow_rule = "Draw an arrow from Text Encoder to Fusion."
        text_rule = 'Label the arrow "Fused features".'
        history_note = "Check the Text Encoder connection and the label near the arrow."
        caption = "A caption that should not enter the audit."
        item = Handoff(self.root / "sample.png", SOURCE, caption, {
            "selected_description": f"{NODE_NOTE}\n\n{text_rule}",
            "critic_history": [{"round": 1, "suggestions": history_note, "selected_render": False},
                               {"round": 2, "suggestions": arrow_rule, "selected_render": True}],
        })
        self.svg.write_text(SVG_FIXTURE.format(
            arrow=ARROW + '<text x="122" y="48">Fuesd features</text>'), encoding="utf-8")
        graph_nodes = [{"id": key, **value, "evidence": {"paragraph": "d1", "quote": NODE_NOTE}}
                       for key, value in GRAPH["nodes"].items()]
        answers = iter([{"nodes": graph_nodes, "edges": [{
            "id": "e1", "source": "n1", "target": "n2", "evidence": {"paragraph": "r2", "quote": arrow_rule}}],
            "figure_labels": [{"id": "l1", "label": "Fused features", "location": "on the arrow into Fusion",
                               "evidence": {"paragraph": "d2", "quote": text_rule}}]},
            {"bindings": BINDINGS, "edits": [{"kind": "arrow", "edge": "e1", "existing": "s7"},
                                           {"kind": "figure_label", "label": "l1", "existing": "s8"}]},
            {"approved": [1, 2]}])
        prompts = []

        def mock_codex(payload):
            prompts.append(payload["messages"][0]["content"][0]["text"])
            return {"choices": [{"message": {"content": json.dumps(next(answers))}}]}

        output = self.root / "corrected-with-handoff"
        drawing = Drawing(correct_svg(self.svg, output, item, mock_codex))
        self.assertEqual(drawing.elements["s7"].geometry, ((115, 57.5), (170, 57.5)))
        self.assertEqual(drawing.elements["s8"].label, "Fused features")
        self.assertIn(arrow_rule, prompts[0])
        self.assertNotIn(history_note, prompts[0])
        self.assertIn(history_note, prompts[1])
        self.assertIn("on the arrow into Fusion", prompts[2])
        for prompt in prompts:
            self.assertNotIn(SOURCE, prompt)
            self.assertNotIn(caption, prompt)
        report = json.loads((output / "corrections.json").read_text(encoding="utf-8"))
        self.assertEqual([fix["evidence"]["origin"] for fix in report["applied"]],
                         ["paperbanana_review", "paperbanana_drawing"])

    def test_only_selected_paperbanana_material_can_support_a_correction(self):
        drawing_rule = "Connect Fusion to Text Encoder."
        review = "Connect Text Encoder to Fusion."
        stale_review = "Connect Text Encoder to Classifier."
        item = Handoff(self.root / "sample.png", SOURCE, "Overview", {
            "selected_description": f"{NODE_NOTE}\n\n{drawing_rule}",
            "critic_history": [{"round": 1, "suggestions": stale_review, "selected_render": False},
                               {"round": 2, "suggestions": review, "selected_render": True}],
        })
        nodes = [{"id": key, **value, "evidence": {"paragraph": "d1", "quote": NODE_NOTE}}
                 for key, value in GRAPH["nodes"].items()]
        graph = {"nodes": nodes, "edges": [
            {"id": "expected", "source": "n2", "target": "n1", "evidence": {"paragraph": "d2", "quote": drawing_rule}},
            {"id": "conflict", "source": "n1", "target": "n2", "evidence": {"paragraph": "r2", "quote": review}},
            {"id": "stale", "source": "n1", "target": "n3", "evidence": {"paragraph": "r1", "quote": stale_review}},
            {"id": "paper", **GRAPH["edges"]["e2"]},
        ]}
        prompts = []

        def mock_codex(payload):
            prompts.append(payload["messages"][0]["content"][0]["text"])
            return {"choices": [{"message": {"content": json.dumps(graph)}}]}

        merged = extract_graph(item, mock_codex)
        self.assertIn(drawing_rule, prompts[0])
        self.assertIn(review, prompts[0])
        self.assertNotIn(stale_review, prompts[0])
        self.assertNotIn(SOURCE, prompts[0])
        self.assertEqual(list(merged["edges"]), ["expected"])
        self.assertTrue(any("conflicts with the selected drawing" in warning for warning in merged["warnings"]))

    def test_missing_paperbanana_drawing_advice_cannot_fall_back_to_paper(self):
        item = Handoff(self.root / "sample.png", SOURCE, "Overview", {})
        with self.assertRaisesRegex(ValueError, "missing the selected drawing description"):
            extract_graph(item, lambda _: self.fail("Codex was called without drawing evidence"))

    def test_renders_and_keeps_only_visually_approved_edits(self):
        drawing_notes = f"{NODE_NOTE}\n\n{SOURCE}"
        nodal = {key: {"id": key, **value, "evidence": {"paragraph": "d1", "quote": NODE_NOTE}}
                 for key, value in GRAPH["nodes"].items()}
        edges = [{"id": key, **value, "evidence": {"paragraph": "d2", "quote": SOURCE}}
                 for key, value in GRAPH["edges"].items()]
        edges.append({"id": "unfounded", "source": "n3", "target": "n1", "condition": "",
                      "evidence": {"paragraph": "p1", "quote": "unsupported relation"}})
        answers = iter([{"nodes": list(nodal.values()), "edges": edges}, {"bindings": BINDINGS, "edits": [
            {"kind": "label", "node": "n1"}, {"kind": "arrow", "edge": "e1", "existing": "s7"}]},
            {"approved": [1]}, {"approved": [1]}])
        attachments = []

        def mock_codex(payload):
            attachments.append(len(payload["messages"][0]["content"]) - 1)
            return {"choices": [{"message": {"content": json.dumps(next(answers))}}]}

        output = self.root / "corrected"
        item = Handoff(self.root / "sample.png", "", "", {"selected_description": drawing_notes})
        result = correct_svg(self.svg, output, item, mock_codex)
        self.assertEqual(attachments, [0, 1, 2, 2])
        drawing = Drawing(result)
        self.assertEqual(drawing.elements["s2"].label, "Text Encoder")
        self.assertEqual(drawing.elements["s7"].geometry, ((115, 75), (345, 75)))
        self.assertIn("Text Enocder", self.svg.read_text(encoding="utf-8"))
        self.assertTrue((output / "final.png").is_file())
        report = json.loads((output / "corrections.json").read_text(encoding="utf-8"))
        self.assertEqual([item["edit"] for item in report["applied"]], [1])
        self.assertEqual([item["edit"] for item in report["rejected"]], [2])
        self.assertNotIn("unfounded", json.loads((output / "source_graph.json").read_text(encoding="utf-8"))["edges"])


if __name__ == "__main__":
    unittest.main()
