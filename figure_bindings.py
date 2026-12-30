"""Bind handoff IDs to visible SVG elements and verify ordinary directed paths."""

from __future__ import annotations

from collections import Counter
from copy import deepcopy
import re
import xml.etree.ElementTree as ET

from figure_corrections import BOX_TAGS, Drawing, SVG
from figure_svg_geometry import box_distance


def _label(value):
    # Adjacent tspan rows in SVG are often separated only by a y coordinate.
    return "".join(value.split())


def _at_port(point, box, side):
    if box_distance(point, box) > 12:
        return False
    x, y = point
    left, top, right, bottom = box
    distances = {"left": abs(x-left), "right": abs(x-right),
                 "top": abs(y-top), "bottom": abs(y-bottom)}
    if (side == "upper" and y >= (top + bottom) / 2) or (side == "lower" and y <= (top + bottom) / 2):
        return False
    nearest = min(distances.values())
    return nearest <= 12 and distances.get(side, nearest) <= nearest + 2


def bind_svg(svg, plan):
    """Use explicit IDs first. Infer missing IDs only for unique text and geometric matches."""
    drawing = Drawing.from_svg(svg)
    root = drawing.root
    elements = list(drawing.elements.values())
    boxes = [item for item in elements if item.tag in BOX_TAGS and item.geometry]
    ids = Counter(el.get("id") for el in root.iter() if el.get("id"))
    markers = {f"url(#{el.get('id')})" for el in root.iter(SVG + "marker") if ids[el.get("id")] == 1}
    arrows = [item for item in elements if item.tag == "arrow" and item.geometry and item.marker in markers]
    parents = {child: parent for parent in root.iter() for child in parent}
    report = {"nodes": {}, "edges": {}, "formulas": {}, "possible_overlaps": []}
    for image in (item for item in boxes if item.tag == "image"):
        x1, y1, x2, y2 = image.geometry
        for item in elements:
            if item.tag not in ("text", "arrow") or not item.geometry:
                continue
            points = [item.geometry] if item.tag == "text" else item.geometry
            if any(x1+3 < x < x2-3 and y1+3 < y < y2-3 for x, y in points):
                report["possible_overlaps"].append({"image": image.xml.get("id"),
                    "element": item.xml.get("id") or item.label[:64] or item.tag})
    anchors = {}
    node_labels = Counter(_label(node["text"]) for node in plan.get("nodes", []))
    reserved = {item["id"] for group in ("nodes", "edges", "formulas") for item in plan.get(group, [])}

    def mark(element, key):
        if element.get("id") is None and key not in ids:
            element.set("id", key)
            ids[key] = 1
        element.set("data-pb-id", key)

    def named(key):
        matches = [el for el in root.iter() if key in (el.get("id"), el.get("data-pb-id"))]
        if len(matches) == 1 and not ({matches[0].get("id"), matches[0].get("data-pb-id")} & (reserved - {key})):
            return matches[0]

    for node in plan.get("nodes", []):
        key = node["id"]
        label = _label(node["text"])
        target = named(key)
        if target is None and key not in ids and node_labels[label] == 1:
            matches = [el.xml for el in elements if el.tag == "text" and _label(el.label) == label]
            if len(matches) == 1 and not matches[0].get("data-pb-id") and matches[0].get("id") not in reserved:
                target = matches[0]
                parent = parents.get(target)
                if (parent is not None and parent.tag == SVG + "g" and parent.get("id") not in reserved
                        and not parent.get("data-pb-id") and len(list(parent.iter(SVG + "text"))) == 1
                        and any(child.tag in {SVG + tag for tag in BOX_TAGS} for child in parent)):
                    target = parent
        if target is None or target.tag not in {SVG + tag for tag in (*BOX_TAGS, "g", "text")}:
            report["nodes"][key] = "unresolved"
            continue
        mark(target, key)
        contained = set(target.iter())
        shapes = [el.geometry for el in boxes if el.xml in contained]
        if not shapes and target.tag == SVG + "text":
            point = next((el.geometry for el in elements if el.xml is target), None)
            if point:
                shapes = [el.geometry for el in boxes if box_distance(point, el.geometry) == 0]
                shapes.sort(key=lambda b: (b[2]-b[0]) * (b[3]-b[1]))
                shapes = shapes[:1]
        if shapes:
            anchors[key] = (min(b[0] for b in shapes), min(b[1] for b in shapes),
                            max(b[2] for b in shapes), max(b[3] for b in shapes))
        texts = [_label(el.label) for el in elements if el.tag == "text" and el.xml in contained]
        matches_label = label in texts or label in ("".join(texts), " ".join(texts))
        report["nodes"][key] = "bound" if matches_label else "label_mismatch"

    for formula in plan.get("formulas", []):
        target = named(formula["id"])
        contained = set(target.iter()) if target is not None else set()
        if target is not None and target.tag in (SVG + "g", SVG + "text") and any(
                el.tag == "text" and el.label and el.xml in contained for el in elements):
            mark(target, formula["id"])
            target.set("data-latex", formula["latex"])
            report["formulas"][formula["id"]] = "bound"
        else:
            report["formulas"][formula["id"]] = "unresolved"

    claimed = set()
    pair_counts = Counter((e["from"], e["to"]) for e in plan.get("edges", []))
    for edge in plan.get("edges", []):
        key = edge["id"]
        source, target = anchors.get(edge["from"]), anchors.get(edge["to"])
        declared = named(key)
        report["edges"][key] = "unresolved"
        if declared is not None:
            declared.set("data-pb-status", "unresolved")
            for name in ("source", "target", "source-port", "target-port", "condition"):
                declared.attrib.pop("data-" + name, None)
        elif key in ids or pair_counts[edge["from"], edge["to"]] > 1:
            continue
        if not source or not target or source == target or any(
                report["nodes"][node] != "bound" for node in (edge["from"], edge["to"])):
            continue
        if declared is not None and not any(a.xml is declared for a in arrows):
            continue
        candidates = [a for a in arrows if a.xml not in claimed
                      and (a.xml is declared or (a.xml.get("id") not in reserved and not a.xml.get("data-pb-id")))
                      and _at_port(a.geometry[0], source, edge.get("source_port"))
                      and _at_port(a.geometry[1], target, edge.get("target_port"))]
        if declared is not None:
            candidates = [a for a in candidates if a.xml is declared]
            if not candidates:
                declared.set("data-pb-status", "endpoint_mismatch")
                report["edges"][key] = "endpoint_mismatch"
                continue
        if len(candidates) != 1:
            continue
        arrow = candidates[0].xml
        claimed.add(arrow)
        mark(arrow, key)
        arrow.set("data-pb-status", "verified_geometry")
        arrow.set("data-source", edge["from"])
        arrow.set("data-target", edge["to"])
        for name in ("condition", "source_port", "target_port"):
            if name in edge:
                arrow.set("data-" + name.replace("_", "-"), edge[name])
        report["edges"][key] = "verified_geometry"
    # Upstream replaces placeholder groups by matching an explicit closing tag.
    for group in root.iter(SVG + "g"):
        if not len(group) and re.fullmatch(r"(RAS|VEC)_\d+", group.get("id", "")):
            group.text = " "
    return ET.tostring(root, encoding="unicode"), report


def clean_images(svg, *, skeleton=False, expected=None):
    """Only the injector supplies raster resources. Reject temporary filenames and remote URLs."""
    if re.search(r"<!DOCTYPE|<!ENTITY", svg, re.I):
        raise ValueError("Unexpected DTD in generated SVG")
    root = ET.fromstring(svg)
    removed, seen = [], set()
    for parent in root.iter():
        for index, child in reversed(list(enumerate(parent))):
            if child.tag != SVG + "image":
                continue
            key = child.get("id")
            links = [v for k, v in child.attrib.items() if k.rsplit("}", 1)[-1] == "href"]
            if expected is not None:
                # An ID denotes a single crop, even if two independent placements have equal pixels.
                parent.remove(child)
                if key in expected and key not in seen and parent is root:
                    parent.insert(index, deepcopy(expected[key]))
                    seen.add(key)
                else:
                    removed.append(key or "unknown")
            elif skeleton or len(links) != 1 or not links[0].startswith("data:image/png;base64,"):
                removed.append(key or "unknown")
                parent.remove(child)
    if expected is not None:
        for key, image in expected.items():
            if key not in seen:
                root.append(deepcopy(image))
    return ET.tostring(root, encoding="unicode"), removed
