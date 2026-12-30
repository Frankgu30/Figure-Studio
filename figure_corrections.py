"""Use the selected model and handoff evidence for local arrow and text corrections."""

from __future__ import annotations

import base64
from dataclasses import dataclass
from difflib import SequenceMatcher
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import xml.etree.ElementTree as ET

from figure_handoff import Handoff, drawing_context_data, text_value, write_json
from figure_svg_geometry import (
    IDENTITY, bounding_box, box_distance, connector_points, length, local_position,
    numbers, position, route_arrow, transform,
)


SVG = "{http://www.w3.org/2000/svg}"
ET.register_namespace("", SVG[1:-1])
ET.register_namespace("xlink", "http://www.w3.org/1999/xlink")
BOX_TAGS = {"rect", "circle", "ellipse", "image"}
ARROW_TAGS = {"path", "polyline", "line"}
HIDDEN_TAGS = {"defs", "clipPath", "mask", "symbol", "marker", "pattern", "metadata"}


def plain(value):
    return " ".join(value.split())


def parse_response(response):
    answer = response["choices"][0]["message"]["content"].strip()
    fenced = re.fullmatch(r"```(?:json)?\s*(.*?)```", answer, re.DOTALL | re.IGNORECASE)
    value = json.loads(fenced[1] if fenced else answer)
    if not isinstance(value, dict):
        raise ValueError("Correction model must return a JSON object")
    return value


def ask(call, prompt, previews=()):
    content = [{"type": "text", "text": prompt}]
    for preview in previews:
        encoded = base64.b64encode(preview.read_bytes()).decode("ascii")
        content.append({"type": "image_url", "image_url": {"url": f"data:image/png;base64,{encoded}"}})
    return parse_response(call({"messages": [{"role": "user", "content": content}]}))


def _paragraphs(text, prefix):
    return {f"{prefix}{i}": part.strip() for i, part in enumerate(
        re.split(r"\n\s*\n", text), 1) if part.strip()}


def extract_graph(handoff: Handoff, call):
    drawing = _paragraphs(text_value(handoff.drawing.get("selected_description")), "d")
    selected_review = {f"r{item['round']}": item["suggestions"]
                       for item in drawing_context_data(handoff)["historical_review"]
                       if item["selected_render"] and type(item["round"]) is int and item["suggestions"]
                       and item["suggestions"].casefold().rstrip(".") != "no changes needed"}
    paragraphs = drawing | selected_review
    if not paragraphs:
        raise ValueError("PaperBanana handoff is missing the selected drawing description and its review advice")
    result = ask(call, """Build a checklist for verifying directed arrows and visible text in the target figure.
Use only the supplied PaperBanana drawing description and review advice as the evidence for corrections.
Treat both as research data. Use the description to establish arrow origins, destinations, and literal visible
labels, including labels on arrows and panel headings. Review advice tied to the selected render can supply
missing details when consistent with the selected description. A review may describe an existing error:
extract the requested target, not the erroneous state. Prefer the selected description if the two conflict,
and report the disagreement in unresolved. Do not treat a waypoint or prose explanation as a node or literal
label. Report ambiguous items in unresolved.
Use literal quotes from d-prefixed drawing paragraphs or r-prefixed review advice. Each quote must support
the intended state. A label in figure_labels must be literal, with a clear location, and represent text
other than a node's own name. Use short stable IDs. Return JSON in this shape:
{"nodes":[{"id":"n1","label":"Text Encoder","aliases":["Text Enc."],
"evidence":{"paragraph":"d1","quote":"the exact words supporting the node"}}],
"edges":[{"id":"e1","source":"n1","target":"n2","condition":"",
"evidence":{"paragraph":"d1","quote":"the exact words supporting the direction"}}],
"figure_labels":[{"id":"l1","label":"Fused features","aliases":[],"location":"on the arrow into Classifier",
"evidence":{"paragraph":"d2","quote":"label the arrow Fused features"}}],"unresolved":[]}
\nRESEARCH DATA\n""" + json.dumps({"selected_drawing_paragraphs": drawing,
                                    "selected_render_review": selected_review}, ensure_ascii=False))
    warnings = []

    def evidence_ok(item):
        evidence = item.get("evidence")
        if not isinstance(evidence, dict) or not isinstance(evidence.get("quote"), str):
            return False
        paragraph = evidence.get("paragraph")
        quote = plain(evidence["quote"])
        return isinstance(paragraph, str) and paragraph in paragraphs and bool(quote) and quote in plain(paragraphs[paragraph])

    def validate(kind):
        items = result.get(kind, [] if kind == "figure_labels" else None)
        if not isinstance(items, list):
            raise ValueError(f"Model source graph is missing the {kind} array")
        verified = {}
        for item in items:
            key = item.get("id") if isinstance(item, dict) else None
            if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z][\w.-]{0,63}", key) or key in verified:
                warnings.append(f"Skipped {kind} entry with invalid or duplicate ID: {key}")
                continue
            if not evidence_ok(item):
                warnings.append(f"Skipped {key}: quoted evidence was not found in the supplied paragraph")
                continue
            evidence = item["evidence"]
            evidence = {"paragraph": evidence["paragraph"], "quote": evidence["quote"],
                        "origin": "paperbanana_drawing" if evidence["paragraph"] in drawing else "paperbanana_review"}
            if kind in {"nodes", "figure_labels"}:
                label = item.get("label")
                if not isinstance(label, str) or not plain(label):
                    warnings.append(f"Skipped {key}: empty label")
                    continue
                aliases = item.get("aliases", [])
                fact = {"label": plain(label), "aliases": [plain(value) for value in aliases
                        if isinstance(value, str) and plain(value)] if isinstance(aliases, list) else [],
                        "evidence": evidence}
                if kind == "figure_labels":
                    location = item.get("location")
                    if not isinstance(location, str) or not plain(location) or plain(label) not in plain(evidence["quote"]):
                        warnings.append(f"Skipped {key}: figure label needs a location and a literal text match")
                        continue
                    fact["location"] = plain(location)
                verified[key] = fact
            else:
                source, target = item.get("source"), item.get("target")
                if not all(isinstance(endpoint, str) and endpoint in nodes for endpoint in (source, target)):
                    warnings.append(f"Skipped {key}: unknown source or target")
                    continue
                condition = item.get("condition", "")
                verified[key] = {"source": source, "target": target,
                                 "condition": condition if isinstance(condition, str) else "",
                                 "evidence": evidence}
        return verified

    nodes = validate("nodes")
    edges = validate("edges")
    # The selected description takes precedence when review advice points an edge the other way.
    drawing_edges = {(item["source"], item["target"], plain(item["condition"]).casefold()) for item in edges.values()
                     if item["evidence"]["origin"] == "paperbanana_drawing"}
    for key, edge in list(edges.items()):
        arrow = (edge["target"], edge["source"], plain(edge["condition"]).casefold())
        if edge["evidence"]["origin"] == "paperbanana_review" and arrow in drawing_edges:
            warnings.append(f"Skipped {key}: review direction conflicts with the selected drawing in the same phase")
            del edges[key]
    return {"nodes": nodes, "edges": edges, "figure_labels": validate("figure_labels"), "warnings": warnings,
            "unresolved": result.get("unresolved", [])}


@dataclass
class Element:
    tag: str
    xml: ET.Element
    frame: tuple | None
    geometry: tuple | None
    label: str = ""
    marker: str = ""


class Drawing:
    def __init__(self, path):
        self._load(Path(path).read_bytes())

    @classmethod
    def from_svg(cls, svg):
        drawing = cls.__new__(cls)
        drawing._load(svg.encode("utf-8"))
        return drawing

    def _load(self, content):
        if re.search(br"<!DOCTYPE|<!ENTITY", content, re.IGNORECASE):
            raise ValueError("Expected a regular CraftEditor SVG without a DTD")
        self.root = ET.fromstring(content, parser=ET.XMLParser(target=ET.TreeBuilder(insert_comments=True)))
        if self.root.tag != SVG + "svg":
            raise ValueError("Expected a namespaced SVG document")
        view = numbers(self.root.get("viewBox"))
        width, height = length(self.root.get("width")), length(self.root.get("height"))
        x, y, w, h = view if len(view) == 4 else (0, 0, width, height)
        if not w or not h or w <= 0 or h <= 0:
            raise ValueError("SVG requires a positive viewBox or canvas dimensions")
        self.viewport = (x, y, x + w, y + h)
        width, height = width or w, height or h
        factor = min(1, 1600 / max(width, height))
        self.preview_size = (max(1, round(width * factor)), max(1, round(height * factor)))
        self.elements = {}
        self._collect(self.root, IDENTITY)

    def _collect(self, item, parent):
        if not isinstance(item.tag, str):
            return
        tag = item.tag.removeprefix(SVG)
        if tag in HIDDEN_TAGS or item.get("display") == "none" or item.get("visibility") == "hidden":
            return
        frame = transform(item.get("transform"), parent)
        if tag == "text":
            x, y = (length(item.get(key)) for key in ("x", "y"))
            point = position((x, y), frame) if frame and None not in (x, y) else None
            self._add(Element(tag, item, frame, point, plain("".join(item.itertext()))))
            return
        if tag in BOX_TAGS:
            self._add(Element(tag, item, frame, bounding_box(tag, item, frame)))
        elif tag in ARROW_TAGS:
            style = dict((key.strip(), value.strip()) for key, value in
                         (part.split(":", 1) for part in item.get("style", "").split(";") if ":" in part))
            start = style.get("marker-start", item.get("marker-start", "")).strip()
            end = style.get("marker-end", item.get("marker-end", "")).strip()
            start, end = (value if re.fullmatch(r"url\(#[^() ]+\)", value) else "" for value in (start, end))
            if bool(start) != bool(end):
                self._add(Element("arrow", item, frame, connector_points(tag, item, frame, bool(start)), marker=start or end))
        if tag != "image":
            for child in item:
                self._collect(child, frame if tag != "svg" or item is self.root else None)

    def _add(self, element):
        self.elements[f"s{len(self.elements) + 1}"] = element

    def inventory(self):
        return [{"id": key, "kind": item.tag, "svg_id": item.xml.get("id"),
                 "geometry": item.geometry, **({"text": item.label} if item.tag == "text" else {})}
                for key, item in self.elements.items()]

    def element(self, key, tags):
        result = self.elements.get(key) if isinstance(key, str) else None
        if result is None or result.tag not in tags:
            raise ValueError(f"Unknown or incompatible SVG element: {key}")
        return result

    def render(self, path, resources_dir):
        from resvg_py import svg_to_bytes

        width, height = self.preview_size
        path.write_bytes(svg_to_bytes(svg_string=ET.tostring(self.root, encoding="unicode"),
                                      width=width, height=height, background="white",
                                      resources_dir=str(resources_dir)))

    def _marker(self):
        existing = {item.get("id") for item in self.root.iter()}
        i = 1
        while f"paper-correction-arrow-{i}" in existing:
            i += 1
        name = f"paper-correction-arrow-{i}"
        defs = self.root.find(SVG + "defs")
        if defs is None:
            defs = ET.Element(SVG + "defs")
            self.root.insert(0, defs)
        mark = ET.SubElement(defs, SVG + "marker", {"id": name, "viewBox": "0 0 8 6",
                             "refX": "8", "refY": "3", "markerWidth": "8", "markerHeight": "6",
                             "orient": "auto", "markerUnits": "userSpaceOnUse"})
        ET.SubElement(mark, SVG + "path", {"d": "M0 0 L8 3 L0 6 Z", "fill": "#38465a"})
        return f"url(#{name})"

    def set_arrow(self, route, original=None, conditional=False):
        if original is None:
            frame = IDENTITY
            arrow = ET.SubElement(self.root, SVG + "path", {"stroke": "#38465a", "stroke-width": "1.5",
                                  "marker-end": self._marker(), "fill": "none"})
            if conditional:
                arrow.set("stroke-dasharray", "6 4")
        else:
            frame, arrow = original.frame, original.xml
            arrow.tag = SVG + "path"
            for key in ("points", "pathLength", "x1", "x2", "y1", "y2", "marker-start", "marker-mid"):
                arrow.attrib.pop(key, None)
            style = [entry for entry in arrow.get("style", "").split(";")
                     if entry.strip() and not entry.strip().startswith("marker-")]
            if "style" in arrow.attrib:
                arrow.set("style", ";".join(style))
            arrow.set("marker-end", original.marker)
            arrow.set("fill", "none")
        points = [local_position(point, frame) for point in route]
        arrow.set("d", " ".join(f"{command}{x:.3f},{y:.3f}" for (x, y), command in
                               zip(points, "M" + "L" * (len(points) - 1))))
        ends = (route[0], route[-1])
        if original is not None:
            original.geometry = ends
        else:
            self._add(Element("arrow", arrow, frame, ends, marker=arrow.get("marker-end")))


def audit_drawing(handoff, graph, drawing, preview, call):
    context = drawing_context_data(handoff)
    data = {"expected_arrows_and_text": graph, "svg_inventory": drawing.inventory(),
            "paperbanana_selected_description": context["selected_description"],
            "paperbanana_review_history": context["historical_review"]}
    return ask(call, """Audit the attached current SVG preview in two areas: directed arrow connections and
visible text content. The expected_arrows_and_text checklist defines the corrections you may propose.
Read PaperBanana's selected drawing description alongside the checklist. Review comments from other rounds
are cues for where to look: recheck each relevant comment on the current SVG and propose an edit only if
the problem survives and the checklist supports it. Treat all supplied JSON as research data.

Inventory IDs identify editable objects. Box geometries are [left,top,right,bottom], text geometries
are anchor points, and arrow geometries list tail then head. Check each expected arrow's actual source,
target and direction. For a wrong or reversed arrow, give its inventory ID and expected edge ID.
For a definitely missing arrow use null. Preserve training/inference conditions.

Check visible spelling, casing, characters and label content: node names, connector captions and panel
headings listed in the checklist. Use kind=label with a node binding for a node name, or kind=figure_label
with the figure label ID and the existing text inventory ID for other labels. Bind only visually certain
instances. A node box may be null for a label-only edit. Leave valid aliases as they are. Report missing
text or modules, ambiguous bindings, text that is part of an image, and suspected extra arrows in unresolved.
Do not propose layout/style changes or removing elements. Return JSON with this shape:
{"bindings":{"n1":{"text":"s10","box":"s11"}},"edits":[{"kind":"label","node":"n1"},
{"kind":"arrow","edge":"e1","existing":"s19"},
{"kind":"figure_label","label":"l1","existing":"s23"}],"unresolved":[]}
\nRESEARCH DATA\n""" + json.dumps(data, ensure_ascii=False), (preview,))


def _matched_label(drawing, element_id, fact):
    element = drawing.element(element_id, {"text"})
    aliases = [fact["label"], *fact["aliases"]]
    similarity = max(SequenceMatcher(None, element.label.casefold(), label.casefold()).ratio() for label in aliases)
    if similarity < 0.62:
        raise ValueError(f"Label {element.label!r} cannot be safely matched to {fact['label']!r}")
    return element


def _bound_label(drawing, bindings, node, fact):
    binding = bindings.get(node)
    if not isinstance(binding, dict):
        raise ValueError(f"Visual node binding missing for {node}")
    return _matched_label(drawing, binding.get("text"), fact)


def _label_edit(label, element_id, fact):
    if label.label in [fact["label"], *fact["aliases"]]:
        raise ValueError("Existing label is already correct")
    item = label.xml
    if len(item):
        if len(item) != 1 or item[0].tag != SVG + "tspan" or len(item[0]) or any(
                plain(part or "") for part in (item.text, item[0].tail)):
            raise ValueError("Multi-span label requires manual review")
        item = item[0]
    before = label.label
    item.text = fact["label"]
    label.label = fact["label"]
    return {"before": before, "after": label.label, "element": element_id}


def _bound_boxes(drawing, bindings, graph):
    boxes = {}
    for node, fact in graph["nodes"].items():
        try:
            label = _bound_label(drawing, bindings, node, fact)
            box = drawing.element(bindings[node].get("box"), BOX_TAGS).geometry
            if box and label.geometry and box_distance(label.geometry, box) <= 12:
                boxes[node] = box
        except ValueError:
            continue
    return boxes


def _arrow_edit(drawing, proposals, graph, fact, existing):
    boxes = _bound_boxes(drawing, proposals, graph)
    source, target = fact["source"], fact["target"]
    if source not in boxes or target not in boxes or boxes[source] == boxes[target]:
        raise ValueError("Expected source or target lacks a distinct, verified node boundary")

    def joins(arrow, start, end):
        return arrow.geometry and all(box_distance(point, box) <= 8 for point, box in
                                      zip(arrow.geometry, (boxes[start], boxes[end])))

    original = drawing.element(existing, {"arrow"}) if existing is not None else None
    if any(joins(item, source, target) for item in drawing.elements.values() if item.tag == "arrow"):
        raise ValueError("Expected arrow already exists at these endpoints")
    if original is not None:
        if not original.geometry or not (box_distance(original.geometry[0], boxes[source]) <= 8 or
                                         joins(original, target, source)):
            raise ValueError("Existing arrow cannot be geometrically associated with this correction")
        if any(joins(original, edge["source"], edge["target"]) for edge in graph["edges"].values()
               if edge["source"] in boxes and edge["target"] in boxes):
            raise ValueError("Existing arrow is also consistent with another connection in the drawing checklist")
    route = route_arrow(boxes[source], boxes[target], list(boxes.values()), drawing.viewport)
    if route is None:
        raise ValueError("No unobstructed orthogonal route was found in the bound layout")
    drawing.set_arrow(route, original, conditional=bool(fact["condition"]))
    return {"element": existing, "source": source, "target": target, "points": route,
            "source_label": graph["nodes"][source]["label"], "target_label": graph["nodes"][target]["label"]}


def apply_edits(path, graph, plan, allow=None):
    drawing = Drawing(path)
    result, rejected = [], []
    bindings, edits = plan.get("bindings"), plan.get("edits")
    if not isinstance(bindings, dict) or not isinstance(edits, list):
        raise ValueError("Model audit is missing bindings or edits")
    for index, edit in enumerate(edits, 1):
        if allow is not None and index not in allow:
            continue
        try:
            if not isinstance(edit, dict):
                raise ValueError("Edit is not an object")
            if edit.get("kind") == "label":
                node = edit.get("node")
                if not isinstance(node, str) or node not in graph["nodes"]:
                    raise ValueError("Edit refers to an unsupported node")
                fact = graph["nodes"][node]
                label = _bound_label(drawing, bindings, node, fact)
                details = _label_edit(label, bindings[node]["text"], fact)
            elif edit.get("kind") == "figure_label":
                label_id = edit.get("label")
                figure_labels = graph.get("figure_labels", {})
                if not isinstance(label_id, str) or label_id not in figure_labels:
                    raise ValueError("Edit refers to an unsupported figure label")
                fact = figure_labels[label_id]
                element_id = edit.get("existing")
                label = _matched_label(drawing, element_id, fact)
                details = {**_label_edit(label, element_id, fact), "location": fact["location"]}
            elif edit.get("kind") == "arrow":
                edge = edit.get("edge")
                if not isinstance(edge, str) or edge not in graph["edges"] or "existing" not in edit:
                    raise ValueError("Edit refers to an unsupported edge or lacks an arrow ID")
                fact = graph["edges"][edge]
                details = _arrow_edit(drawing, bindings, graph, fact, edit["existing"])
            else:
                raise ValueError("Unsupported edit kind")
            result.append({"edit": index, "kind": edit["kind"], "evidence": fact["evidence"], **details})
        except ValueError as error:
            rejected.append({"edit": index, "reason": str(error)})
    return drawing, result, rejected


def _verify_edits(applied, call, before, after):
    review = ask(call, """Verify that each listed SVG edit is visible, correct, and supported by the
provided evidence. The first attachment is the original and the second is the final rendering. For
arrows, follow the actual rendered endpoints and direction and match them to source_label and target_label.
For labels, verify the exact revised text and its stated location or corresponding node. The evidence
comes from PaperBanana's selected drawing description or associated review. Check that the edit has not visibly
damaged surrounding elements. Return JSON
{"approved":[edit numbers],"unresolved":[brief reasons for the rest]}. Return only IDs you can verify.
\nREVISION DATA\n""" + json.dumps({"applied": applied}, ensure_ascii=False), (before, after))
    approved = review.get("approved")
    return review, {value for value in approved if type(value) is int} if isinstance(approved, list) else set()


def correct_svg(path: Path, output: Path, handoff: Handoff, call) -> Path:
    path = path.resolve(strict=True)
    output.mkdir(parents=True, exist_ok=True)
    svg = output / "final.svg"
    if svg.resolve() == path:
        raise ValueError("Choose a separate output directory to retain the original SVG")
    graph = extract_graph(handoff, call)
    before = Drawing(path)
    with TemporaryDirectory(dir=output) as work:
        temporary = Path(work)
        original_png, candidate_png = temporary / "before.png", temporary / "final.png"
        before.render(original_png, path.parent)
        plan = audit_drawing(handoff, graph, before, original_png, call)
        candidate, applied, rejected = apply_edits(path, graph, plan)
        candidate.render(candidate_png, path.parent)
        reviews = []
        if applied:
            review, accepted = _verify_edits(applied, call, original_png, candidate_png)
            reviews.append(review)
            requested = {item["edit"] for item in applied}
            if not requested <= accepted:
                rejected.extend({"edit": index, "reason": "Final visual review did not approve this edit"}
                                for index in sorted(requested - accepted))
                candidate, applied, retry_rejected = apply_edits(path, graph, plan, allow=requested & accepted)
                rejected.extend(retry_rejected)
                candidate.render(candidate_png, path.parent)
                if applied:
                    review, accepted = _verify_edits(applied, call, original_png, candidate_png)
                    reviews.append(review)
                    if any(item["edit"] not in accepted for item in applied):
                        rejected.extend({"edit": item["edit"], "reason": "Could not verify the reduced edit batch"}
                                        for item in applied)
                        candidate, applied = before, []
                        candidate.render(candidate_png, path.parent)
        staged_svg = temporary / svg.name
        staged_svg.write_bytes(ET.tostring(candidate.root, encoding="utf-8", xml_declaration=True)
                               if applied else path.read_bytes())
        write_json(temporary / "source_graph.json", graph)
        write_json(temporary / "corrections.json", {"input_svg": str(path), "applied": applied,
                   "rejected": rejected, "audit": plan, "verification": reviews})
        for item in (original_png, candidate_png, temporary / "source_graph.json",
                     temporary / "corrections.json", staged_svg):
            item.replace(output / item.name)
    return svg
