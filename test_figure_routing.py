"""Offline integration checks for semantic IDs, image routing and SVG revision."""

from contextlib import ExitStack
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

from PIL import Image
from figure_bindings import bind_svg, clean_images
from figure_handoff import Handoff, crafteditor_context, write_json
from figure_hints import normalize_hints, semantic_plan
from run_crafteditor_codex import editor_stage, mark_svg_requests, use_windows_svg_renderer


PLAN = {"nodes": [{"id": "enc", "text": "Encoder"}, {"id": "out", "text": "Output"}],
        "edges": [{"id": "flow", "from": "enc", "to": "out", "source_port": "right",
                   "target_port": "left", "condition": "mode 1"}],
        "formulas": [{"id": "loss", "latex": r"L_1"}]}
SVG = """<svg xmlns="http://www.w3.org/2000/svg" width="320" height="160">
<defs><marker id="tip" markerWidth="5" markerHeight="5"><path d="M0 0L5 2L0 4Z"/></marker></defs>
<g id="enc" transform="translate(10 10)"><rect x="10" y="10" width="90" height="40"/>
<text x="20" y="35">Encoder</text></g>
<g id="out"><rect x="190" y="20" width="90" height="40"/><text x="220" y="46">Output</text></g>
<path id="flow" d="M110 40 H190" stroke="green" marker-end="url(#tip)"/>
<text id="loss" x="22" y="76">L₁</text>
</svg>"""


class BindingTests(unittest.TestCase):
    def test_filter_and_upgrade(self):
        self.assertEqual(normalize_hints(PLAN), PLAN)
        self.assertFalse(normalize_hints({"nodes": [{"id": "a", "text": "X"}, {"id": "a", "text": "Y"},
                                                    {"id": "RAS_01", "text": "invalid"}],
                                         "edges": [{"from": "a", "to": "ghost"}]}))
        old = {"connections": [{"source": "A", "target": "B"}, {"source": "B", "target": "C"}]}
        plan = semantic_plan(old)
        self.assertEqual(plan, semantic_plan(old))
        self.assertEqual(plan["edges"][0]["to"], plan["edges"][1]["from"])
        self.assertNotIn("nodes", old)

    def test_ports_marker_direction_and_formula(self):
        result, checks = bind_svg(SVG, PLAN)
        self.assertEqual(checks["edges"]["flow"], "verified_geometry")
        self.assertIn('data-condition="mode 1"', result)
        self.assertIn('data-latex="L_1"', result)
        self.assertEqual(bind_svg(result, PLAN)[1], checks)
        for wrong in (result.replace("marker-end", "marker-start"), result.replace("M110", "M20")):
            markup, report = bind_svg(wrong, PLAN)
            self.assertEqual(report["edges"]["flow"], "endpoint_mismatch")
            self.assertNotIn("data-source=", markup)
        self.assertEqual(bind_svg(SVG.replace(">Output<", ">Outputs<"), PLAN)[1]["nodes"]["out"],
                         "label_mismatch")

    def test_only_unambiguous_recovery(self):
        anonymous = SVG.replace('id="enc"', '').replace('id="flow"', 'id="existing"')
        fixed, report = bind_svg(anonymous, PLAN)
        self.assertEqual(report["edges"]["flow"], "verified_geometry")
        self.assertIn('id="existing"', fixed)
        self.assertIn('data-pb-id="flow"', fixed)
        repeated = anonymous.replace("</svg>", '<text x="15" y="99">Encoder</text></svg>')
        self.assertEqual(bind_svg(repeated, PLAN)[1]["nodes"]["enc"], "unresolved")

    def test_image_overlaps_and_external_references(self):
        svg = SVG.replace("</svg>", '<image id="photo" x="15" y="15" width="105" height="45" '
                         'href="file.png"/></svg>')
        self.assertEqual(len(bind_svg(svg, PLAN)[1]["possible_overlaps"]), 2)
        self.assertEqual(clean_images(svg)[1], ["photo"])


class RoutingTests(unittest.TestCase):
    def test_writers_and_judges_sharing_an_upstream_model(self):
        from crafter.editor import composition
        from harness import compose, refine, judge

        def capture(messages, model, **kwargs):
            return editor_stage({"model": model})

        with patch.object(compose, "call_model", capture), patch.object(refine, "call_model", capture), \
                patch.object(judge, "call_model", capture), mark_svg_requests():
            self.assertEqual(compose.call_model([], model="shared"), "svg")
            self.assertEqual(refine.call_model([], model="shared"), "svg")
            self.assertEqual(judge.call_model([], model="shared"), "analysis")
            with crafteditor_context(self.handoff):
                self.assertEqual(compose.call_model([], model="shared"), "svg")
                self.assertEqual(refine.call_model([], model="shared"), "svg")
        self.assertEqual(editor_stage({"modalities": ["image", "text"]}), "edit")

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)
        self.image = self.tmp / "source.png"
        src = Image.new("RGB", (320, 160), "white")
        src.paste("navy", (32, 96, 96, 144))
        src.save(self.image)
        self.cleaned = self.tmp / "case/extract/icons_only/cleaned.png"
        self.cleaned.parent.mkdir(parents=True)
        Image.new("RGB", (320, 160), "white").save(self.cleaned)
        self.handoff = Handoff(self.image, "", "", {"crafteditor_hints": {
            **PLAN, "assets": [{"name": "photo", "location": "left", "type": "photo"}]}})
        self.icons = [{"id": "ic01", "kind": "photograph", "paperbanana_asset": 1,
                       "bbox_norm": [.10, .60, .30, .90]}, {"id": "ic02", "kind": "stacked_tiles"}]

    def caption(self, *args, **kwargs):
        return {"status": 200, "data": {"icons": self.icons}}

    def test_only_irregular_and_unconfirmed_assets_use_sam3(self):
        from crafter.editor import processing
        from crafter.editor.config import Config
        from crafter.editor.approach import test_text_referring_grounding as captioning

        self.icons.extend([{"id": "ic03", "kind": "illustration"}, {"id": "ic04", "kind": "photo"},
                           {"id": "ic05", "kind": "heatmap", "bbox_norm": [.10, .60, .30, .90]}])
        directory = self.tmp / "case/processing"

        def ground(case, source, cleaned, caption, config):
            data = json.loads(caption.read_text(encoding="utf8"))
            self.assertEqual(data["data"], json.loads(data["content"]))
            self.assertEqual([i["id"] for i in data["data"]["icons"]], ["ic03", "ic04"])
            return directory / "grounded.json", 0

        def classify(*args):
            items = []
            for i, icon in enumerate(self.icons[2:4]):
                file = icon["id"] + ".png"
                image = Image.new("RGBA", (30, 30), "red")
                image.paste((0, 0, 0, 0), (8, 8, 23, 23))
                image.save(directory / file)
                x = 130 + 40*i
                items.append({**icon, "sam3_orig_bbox_for_placement": [x, 90, x+30, 120],
                              "cleaned_crop_path": file})
            write_json(directory / "pairs.json", {"raster_items": items, "vector_descriptors": []})
            return directory / "pairs.json"

        with patch.object(captioning, "call_vlm", self.caption), patch.object(processing, "_ground_elements", ground), \
                patch.object(processing, "_classify_and_extract", classify), crafteditor_context(self.handoff):
            result = processing.run("case", self.image, self.cleaned, self.tmp, Config())
        pairs = json.loads(result.pairs_json.read_text(encoding="utf8"))
        self.assertEqual([i["id"] for i in pairs["raster_items"]], ["ic01", "ic03"])
        self.assertEqual(pairs["native_svg"][0]["kind"], "stacked_tiles")
        decisions = json.loads((directory / "asset_routes.json").read_text(encoding="utf8"))
        self.assertIn("holes", decisions[3]["issue"])
        self.assertIn("duplicate", decisions[4]["issue"])

    def test_composition_and_revision_restore_lost_photo(self):
        from crafter.editor import composition, processing
        from crafter.editor.config import Config, CompositionConfig
        from crafter.editor.approach import iter_svg_fix, test_text_referring_grounding as captioning
        from harness import compose, refine, judge
        from harness.checkers import paddle_text, text_recovery

        prompts = []
        def model(messages, **kwargs):
            prompts.append(messages[-1]["content"][-1]["text"])
            if kwargs["label"] == "stage6_skeleton":
                return SVG.replace("M110 40 H190", "M190 40 H110").replace(
                    "</svg>", '<g id="RAS_01"/><image href="fake.png"/></svg>')
            return SVG  # the reviser fixes the arrow but omits the photograph

        config = Config(composition=CompositionConfig(refine_max_iters=1))
        checks = {name: [] for name in "text arrow style position overlap missing structural text_size".split()}
        with ExitStack() as hooks:
            hooks.enter_context(patch.object(iter_svg_fix, "render_svg"))
            use_windows_svg_renderer()
            hooks.enter_context(patch.object(refine, "render_svg", iter_svg_fix.render_svg))
            hooks.enter_context(patch.object(captioning, "call_vlm", self.caption))
            hooks.enter_context(patch.object(processing, "_ground_elements", side_effect=AssertionError("SAM3")))
            hooks.enter_context(patch.object(paddle_text, "extract", return_value=[]))
            hooks.enter_context(patch.object(text_recovery, "recover", return_value={"corrected": []}))
            hooks.enter_context(patch("crafter.editor.approach.style_analyzer.analyze", return_value={}))
            hooks.enter_context(patch.object(judge, "quick_judge", return_value={"overall": 8.0}))
            hooks.enter_context(patch.object(refine, "quick_judge", side_effect=[{"overall": 5}, {"overall": 9}]))
            hooks.enter_context(patch.object(refine, "_run_checkers", return_value=checks))
            hooks.enter_context(patch.object(compose, "call_model", model))
            hooks.enter_context(patch.object(refine, "call_model", model))
            hooks.enter_context(crafteditor_context(self.handoff))
            result = processing.run("case", self.image, self.cleaned, self.tmp, config)
            output = composition.run("case", self.image, result.pairs_json, self.tmp, config)
        self.assertIn("stacked_tiles", prompts[0])
        self.assertIn("endpoint_mismatch", prompts[1])
        audit = json.loads((output.out_dir / "handoff_bindings.json").read_text(encoding="utf8"))
        self.assertEqual(audit["final"]["edges"]["flow"], "verified_geometry")
        self.assertEqual([r["stage"] for r in audit["stages"]], ["skeleton", "composed", "refine"])
        self.assertEqual(len(ET.parse(output.final_svg).findall(".//{*}image")), 1)
        with Image.open(output.final_png) as preview:
            self.assertEqual(preview.convert("RGB").getpixel((60, 120)), (0, 0, 128))
