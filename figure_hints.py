"""Compact, advisory PaperBanana hints for the two CraftEditor input stages."""

from __future__ import annotations

from collections import Counter
import re

HINT_SCHEMA = """Use up to 6 assets, 8 labels, 16 key nodes, 8 directed edges and 4 formulas.
{"assets":[{"name":"degraded input photograph","location":"upper panel on the left","type":"photo"}],
 "labels":[{"text":"Task ID","location":"beside the dashed line in the top panel"}],
 "nodes":[{"id":"query","text":"Degradation query","panel":"a","type":"module"},
          {"id":"conv_left","text":"MINIconv","panel":"a","location":"leftmost"}],
 "edges":[{"id":"shared_left","from":"query","to":"conv_left","condition":"shared task ID","target_port":"bottom"}],
 "formulas":[{"id":"loss","latex":"L = L_1 + L_2","panel":"c","location":"footer"}]}
Keep IDs unique across nodes, edges and formulas. Use stable, short ASCII snake_case IDs, reusing
them across revisions. Give repeated modules distinct IDs and locations. Each edge refers to node
IDs. Only specify ports (left/right/top/bottom/upper/lower) and conditions when supported.
Use asset type photo, heatmap, patch, illustration, table, matrix, stack, vector, text or formula.
Use short phrases and preserve exact visible labels. Omit unsupported fields. Escape LaTeX for JSON.
Location is relative to the named panel or nearby labeled element. Condition is optional. Prioritize
assets, labels and connections that could be confused. Include only explicitly supported intended
elements and leave unsupported arrays empty. Coordinates and confirmation of what actually rendered
are left to CraftEditor."""

HINTS_FIELD = "crafteditor_hints"
STAGE_HINTS_FIELD = "crafteditor_hints_by_description"
STYLE_HINTS_MARKER = "<!-- CRAFTEDITOR_HINTS -->"


def normalize_hints(raw):
    """Keep only the supported fields, with a bounded context per stage."""
    if not isinstance(raw, dict):
        return {}
    result = {}
    for group, required, optional, limit in (
        ("assets", ("name", "location"), ("type",), 6),
        ("labels", ("text", "location"), (), 8),
        ("connections", ("source", "target"), ("location", "condition"), 8),
        ("nodes", ("id", "text"), ("panel", "location", "type"), 16),
        ("edges", ("from", "to"), ("id", "condition", "source_port", "target_port", "location"), 8),
        ("formulas", ("id", "latex"), ("panel", "location"), 4),
    ):
        items = raw.get(group)
        if not isinstance(items, list):
            continue
        kept = []
        for item in items:
            if not isinstance(item, dict):
                continue
            entry = {}
            for key in required + optional:
                value = item.get(key)
                if not isinstance(value, str) or not 0 < len(value.strip()) <= (480 if key == "latex" else 160):
                    continue
                value = value.strip()
                if key in ("id", "from", "to") and not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,47}", value):
                    continue
                if key == "id" and re.fullmatch(r"(?:icon_)?(?:RAS|VEC)_\d+", value, re.I):
                    continue
                if key.endswith("_port") and value not in {"left", "right", "top", "bottom", "upper", "lower"}:
                    continue
                entry[key] = value
            if group == "edges" and "id" in item and "id" not in entry:
                continue
            if all(key in entry for key in required) and entry not in kept:
                kept.append(entry)
                if len(kept) == limit:
                    break
        if kept:
            result[group] = kept
    counts = Counter(item["id"] for group in ("nodes", "edges", "formulas")
                     for item in result.get(group, []) if "id" in item)
    for group in ("nodes", "formulas", "edges"):
        valid = []
        for item in result.pop(group, []):
            if "id" in item and counts[item["id"]] != 1:
                continue
            if group == "edges":
                ids = {node["id"] for node in result.get("nodes", [])}
                if item["from"] not in ids or item["to"] not in ids:
                    continue
                if "id" not in item:
                    item["id"] = next(f"edge_{i}" for i in range(1, 32) if f"edge_{i}" not in counts)
                    counts[item["id"]] += 1
            valid.append(item)
        if valid:
            result[group] = valid
    return result


def semantic_plan(hints):
    """Adapt pre-ID handoffs in memory, keeping the original label/connection hints intact."""
    plan = {key: hints[key] for key in ("nodes", "edges", "formulas") if key in hints}
    if plan.get("nodes") or not hints.get("connections"):
        return plan
    nodes, edges = {}, []
    for index, link in enumerate(hints["connections"], 1):
        for name in (link["source"], link["target"]):
            if name not in nodes:
                nodes[name] = {"id": f"legacy_node_{len(nodes) + 1}", "text": name}
        edge = {"id": f"legacy_edge_{index}", "from": nodes[link["source"]]["id"],
                "to": nodes[link["target"]]["id"]}
        edge.update({key: link[key] for key in ("condition", "location") if key in link})
        edges.append(edge)
    return normalize_hints({**plan, "nodes": list(nodes.values()), "edges": edges})
