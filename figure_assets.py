"""Route confirmed rectangular assets, diagram primitives and irregular SAM3 crops."""

from __future__ import annotations

import json
from pathlib import Path
import re

from PIL import Image
import numpy as np


def _read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _write(path, data):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    temp.replace(path)


def _kind(icon, hint):
    kind = str(icon.get("kind", "")).lower().replace("_", " ")
    name = f"{kind} {icon.get('simple_desc', '')}".lower()
    if re.search(r"\b(irregular|cutout|silhouette|illustration|logo|portrait icon|circular|round photo)\b", name):
        return "sam3"
    if hint.get("type") == "illustration":
        return "sam3"
    if re.search(r"\b(photo\w*|thumbnail\w*|heat ?map\w*|data(?:set)? sample|patch strip|patch grid)\b", name):
        return "crop"
    if re.search(r"\b(tables?|matrix|matrices|grid|stack\w*|tile\w*|vector|arrow\w*|connector\w*|"
                 r"labels?|text|equation|formula|math|circled plus|outlined cells|network layer\w*)\b", kind):
        return "svg"
    if hint.get("type") in ("photo", "heatmap", "patch"):
        return "crop"
    if hint.get("type") in ("table", "matrix", "stack", "vector", "text", "formula"):
        return "svg"
    return "sam3"


def _box(box, size):
    if not isinstance(box, (list, tuple)) or len(box) != 4:
        return None
    if not all(type(value) in (int, float) and 0 <= value <= limit
               for value, limit in zip(box, size * 2)):
        return None
    left, top, right, bottom = map(round, box)
    if right - left >= 4 and bottom - top >= 4:
        return [left, top, right, bottom]


def _area(box):
    return (box[2] - box[0]) * (box[3] - box[1])


def _overlap(a, b):
    w = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    h = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    return w * h / max(_area(a), _area(b))


def _align_rectangle(gray, box):
    """Snap to four long contrast edges in a narrow band on the original canvas."""
    left, top, right, bottom = box
    if _area(box) > .9 * gray.size:
        return None

    def side(pixels, expected, start, end):
        if expected in (0, pixels.shape[1]):
            return expected
        offset = max(1, (end - start) // 12)
        band = pixels[start + offset:end - offset]
        candidates = range(max(1, expected - 6), min(pixels.shape[1], expected + 7))

        def score(x):
            strength = np.abs(band[:, x] - band[:, x - 1])
            return float((strength > 23).mean()) - .035 * abs(x - expected)
        best = max(candidates, key=score)
        return best if score(best) >= .43 else None

    aligned = [side(gray, left, top, bottom), side(gray.T, top, left, right),
               side(gray, right, top, bottom), side(gray.T, bottom, left, right)]
    if None in aligned or not _box(aligned, (gray.shape[1], gray.shape[0])):
        return None
    if not .65 <= _area(aligned) / _area(box) <= 1.5:
        return None
    return aligned


def _original_crop(image, directory, icon, box):
    relative = Path("crops") / f"original_{icon['id']}.png"
    path = directory / relative
    path.parent.mkdir(exist_ok=True)
    crop = image.crop(box)
    if crop.getchannel("A").getextrema()[0] != 255:
        return None
    crop.convert("RGB").save(path, "PNG")
    return {**icon, "sam3_orig_bbox_for_placement": box, "cleaned_crop_path": str(relative),
            "status": "ok", "source": "original"}


def route_assets(processing, img_id, original_png, cleaned_png, out_root, config, assets):
    """Keep the original caption/grounding cache separate from the routed inventory."""
    caption = processing._caption_elements(img_id, cleaned_png, config)
    directory = caption.parent.parent
    response = _read(caption)
    data = response.get("data") or {}
    icons = data.get("icons", []) if isinstance(data, dict) else []
    if (not isinstance(icons, list) or not all(isinstance(i, dict) and isinstance(i.get("id"), str)
                                              for i in icons) or len({i["id"] for i in icons}) != len(icons)):
        raise ValueError("Invalid icon inventory from CraftEditor captioning")
    sidecar = caption.with_name("stage2_simple_bbox.json")
    positions = _read(sidecar)["data"]["icons"] if sidecar.exists() else []
    boxes = {item["id"]: item["bbox"] for item in positions}
    extra = caption.with_name("rectangle_candidates.json")
    rectangles = _read(extra) if extra.exists() else {}
    with Image.open(original_png) as source:
        image = source.convert("RGBA")
    gray = np.asarray(image.convert("L"), dtype=np.int16)
    native, pending, crops, decisions = [], [], [], []
    for icon in icons:
        key = icon.get("id", "")
        index = icon.get("paperbanana_asset")
        hint = assets[index - 1] if key in boxes and type(index) is int and 1 <= index <= len(assets) else {}
        route = _kind(icon, hint)
        box = _box(boxes.get(key, rectangles.get(key)), image.size)
        decision = {"id": key, "kind": icon.get("kind"), "route": route, "hint_bbox": box}
        decisions.append(decision)
        if route == "svg":
            native.append({"kind": str(icon.get("kind", ""))[:60],
                           "description": str(icon.get("simple_desc", ""))[:120], "bbox": box})
            continue
        if route == "crop" and box and re.fullmatch(r"ic\d+", key):
            aligned = _align_rectangle(gray, box)
            if aligned:
                if any(_overlap(aligned, other["sam3_orig_bbox_for_placement"]) > .85 for other in crops):
                    decision["issue"] = "duplicate placement"
                    continue
                item = _original_crop(image, directory, icon, aligned)
                if item:
                    crops.append(item)
                    decision["bbox"] = aligned
                    continue
        decision["route"] = "sam3"
        pending.append(icon)

    supplemental = 0
    inventory = {"raster_items": [], "vector_descriptors": []}
    if pending or not icons:
        filtered = caption.with_name("sam3_describe.json")
        residual = {**data, "icons": pending}
        _write(filtered, {**response, "data": residual, "content": json.dumps(residual)})
        grounded, supplemental = processing._ground_elements(img_id, original_png, cleaned_png, filtered, config)
        path = processing._classify_and_extract(img_id, original_png, cleaned_png, filtered, grounded, config)
        inventory = _read(path)

    for item in inventory["raster_items"]:
        key = item["id"]
        box = _box(item.get("sam3_orig_bbox_for_placement"), image.size)
        decision = next((row for row in decisions if row["id"] == key), None)
        if decision is None:
            decision = {"id": key, "route": "sam3"}
            decisions.append(decision)
        if not box:
            decision["issue"] = "missing or invalid placement"
            continue
        if any(_overlap(box, previous["sam3_orig_bbox_for_placement"]) > .9 for previous in crops):
            decision["issue"] = "duplicate placement"
            continue
        photo = _kind(item, {}) == "crop"
        hint_box = decision.get("hint_bbox")
        if photo and hint_box and _area(box) < .55 * _area(hint_box):
            decision["issue"] = "partial photo relative to confirmed bounds"
            continue
        if photo and re.fullmatch(r"ic\d+", key):
            aligned = _align_rectangle(gray, box)
            if aligned:
                original = _original_crop(image, directory, item, aligned)
                if original:
                    decision.update(route="crop", bbox=aligned)
                    crops.append(original)
                    continue
        path = (directory / (item.get("cleaned_crop_path") or "")).resolve()
        if not path.is_relative_to(directory.resolve()) or not path.is_file():
            decision["issue"] = "missing crop"
            continue
        try:
            with Image.open(path) as segmented:
                alpha = np.asarray(segmented.convert("RGBA").getchannel("A"))
                aspect = segmented.width / segmented.height
        except OSError:
            decision["issue"] = "unreadable crop"
            continue
        ratio = aspect / ((box[2] - box[0]) / (box[3] - box[1]))
        decision.update(bbox=box, transparent_fraction=round(float((alpha < 128).mean()), 4))
        if not (alpha >= 128).any() or not .5 <= ratio <= 2:
            decision["issue"] = "empty or distorted crop"
            continue
        if photo and decision["transparent_fraction"] > .05:
            decision["issue"] = "holes in rectangular photo"
            continue
        crops.append(item)
    vectors = []
    for item in inventory["vector_descriptors"]:
        box = _box(item.get("placement_bbox"), image.size)
        if box and not any(_overlap(box, crop["sam3_orig_bbox_for_placement"]) > .85 for crop in crops):
            vectors.append(item)
    for decision in decisions:
        if decision["route"] == "sam3" and "bbox" not in decision and "issue" not in decision:
            if any(v["id"] == decision["id"] for v in vectors):
                decision["route"] = "vector_fragment"
            else:
                decision["issue"] = "no usable extraction"
    inventory.update(raster_items=crops, n_raster_ok=len(crops), native_svg=native, vector_descriptors=vectors,
                     n_total_captions=len(icons) + supplemental)
    path = directory / "routed_pairs.json"
    _write(path, inventory)
    _write(directory / "asset_routes.json", decisions)
    return processing.ProcessingResult(img_id=img_id, pairs_json=path, crops_dir=directory / "crops",
                                       n_total_captions=len(icons) + supplemental, n_raster_ok=len(crops),
                                       n_vector_descriptors=len(vectors), n_af_supplemental=supplemental)
