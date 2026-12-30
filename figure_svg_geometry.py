"""Geometry for editing visible SVG labels and ordinary diagram connectors."""

from __future__ import annotations

from itertools import pairwise, product
from math import isfinite, hypot
import re


NUMBER = r"[-+]?(?:\d*\.\d+|\d+\.?\d*)(?:[eE][-+]?\d+)?"
PATH_TOKEN = re.compile(rf"[MmLlHhVvCcSsQqTtAaZz]|{NUMBER}")
ARITY = {"M": 2, "L": 2, "H": 1, "V": 1, "C": 6, "S": 4, "Q": 4, "T": 2, "A": 7}
IDENTITY = (1.0, 1.0, 0.0, 0.0)


def numbers(value):
    return [float(number) for number in re.findall(NUMBER, value or "")]


def length(value, default=0.0):
    if value is None:
        return default
    match = re.fullmatch(rf"\s*({NUMBER})(?:px)?\s*", value)
    return float(match[1]) if match and isfinite(float(match[1])) else None


def transform(value, parent=IDENTITY):
    """Compose axis-aligned transforms for box anchors and arrow coordinates."""
    if parent is None or not (value or "").strip():
        return parent
    items = list(re.finditer(r"([a-zA-Z]+)\(([^()]*)\)", value))
    if re.sub(r"[a-zA-Z]+\([^()]*\)|[\s,]", "", value) or not items:
        return None
    xscale, yscale, xoff, yoff = parent
    for match in items:
        name, values = match[1], numbers(match[2])
        if name == "translate" and len(values) in (1, 2):
            xoff += xscale * values[0]
            if len(values) == 2:
                yoff += yscale * values[1]
        elif name == "scale" and len(values) in (1, 2):
            xscale *= values[0]
            yscale *= values[-1]
        elif name == "matrix" and len(values) == 6 and values[1] == values[2] == 0:
            xoff += xscale * values[4]
            yoff += yscale * values[5]
            xscale *= values[0]
            yscale *= values[3]
        else:
            return None
    return (xscale, yscale, xoff, yoff) if xscale and yscale and all(
        map(isfinite, (xscale, yscale, xoff, yoff))) else None


def position(point, frame):
    x, y = point
    sx, sy, tx, ty = frame
    return x * sx + tx, y * sy + ty


def local_position(point, frame):
    x, y = point
    sx, sy, tx, ty = frame
    return (x - tx) / sx, (y - ty) / sy


def bounding_box(tag, item, frame):
    if frame is None:
        return None
    if tag in {"rect", "image"}:
        x, y, w, h = (length(item.get(key)) for key in ("x", "y", "width", "height"))
    else:
        cx, cy = (length(item.get(key)) for key in ("cx", "cy"))
        rx, ry = ((length(item.get("r")),) * 2 if tag == "circle" else
                  tuple(length(item.get(key)) for key in ("rx", "ry")))
        if None in (cx, cy, rx, ry):
            return None
        x, y, w, h = cx - rx, cy - ry, rx * 2, ry * 2
    if None in (x, y, w, h) or w <= 0 or h <= 0:
        return None
    a, b = position((x, y), frame), position((x + w, y + h), frame)
    return (min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1]))


def path_endpoints(path):
    """Read the first and last points of an open, single-subpath SVG path."""
    tokens = PATH_TOKEN.findall(path)
    if not tokens or tokens[0].upper() != "M" or re.sub(r"[\s,]", "", PATH_TOKEN.sub("", path)):
        return None
    first = None
    x, y, index = 0.0, 0.0, 0
    command = "M"
    while index < len(tokens):
        if tokens[index].isalpha():
            command = tokens[index]
            index += 1
        mode = command.upper()
        if mode not in ARITY or (mode == "M" and first is not None):
            return None
        end = index + ARITY[mode]
        values = tokens[index:end]
        if end > len(tokens) or any(item.isalpha() for item in values):
            return None
        coords = [float(item) for item in values]
        if not all(map(isfinite, coords)):
            return None
        relative = command.islower()
        if mode == "H":
            x = coords[0] + (x if relative else 0)
        elif mode == "V":
            y = coords[0] + (y if relative else 0)
        else:
            x, y = coords[-2] + (x if relative else 0), coords[-1] + (y if relative else 0)
        if mode == "M":
            first = (x, y)
            command = "l" if relative else "L"
        index = end
    return (first, (x, y)) if first is not None and first != (x, y) else None


def connector_points(tag, item, frame, backwards=False):
    if frame is None:
        return None
    if tag == "path":
        ends = path_endpoints(item.get("d", ""))
    else:
        points = ([length(item.get(key)) for key in ("x1", "y1", "x2", "y2")] if tag == "line"
                  else numbers(item.get("points")))
        ends = ((points[0], points[1]), (points[-2], points[-1])) if len(points) >= 4 and None not in points else None
    if not ends:
        return None
    return tuple(position(point, frame) for point in (ends[::-1] if backwards else ends))


def box_distance(point, box):
    x, y = point
    x1, y1, x2, y2 = box
    return hypot(max(x1 - x, 0, x - x2), max(y1 - y, 0, y - y2))


def _ports(box):
    left, top, right, bottom = box
    x, y = (left + right) / 2, (top + bottom) / 2
    gap = min(12, max(4, min(right - left, bottom - top) / 4))
    return [((left, y), (left-gap, y)), ((right, y), (right+gap, y)),
            ((x, top), (x, top-gap)), ((x, bottom), (x, bottom+gap))]


def _hits_segment(a, b, box):
    x1, y1, x2, y2 = box
    if a[0] == b[0]:
        return x1 < a[0] < x2 and max(a[1], b[1]) > y1 and min(a[1], b[1]) < y2
    return y1 < a[1] < y2 and max(a[0], b[0]) > x1 and min(a[0], b[0]) < x2


def route_arrow(source, target, obstacles, viewport):
    """Choose the shortest unobstructed orthogonal route from box boundaries."""
    left, top, right, bottom = viewport
    x_outer = (min(source[0], target[0]) - 16, max(source[2], target[2]) + 16)
    y_outer = (min(source[1], target[1]) - 16, max(source[3], target[3]) + 16)
    candidates = []
    for (start, a), (end, b) in product(_ports(source), _ports(target)):
        middle = [[(a[0], b[1])], [(b[0], a[1])]]
        middle += [[(x, a[1]), (x, b[1])] for x in (*x_outer, (a[0] + b[0]) / 2)]
        middle += [[(a[0], y), (b[0], y)] for y in (*y_outer, (a[1] + b[1]) / 2)]
        for turns in middle:
            points = [start, a, *turns, b, end]
            points = [p for i, p in enumerate(points) if i == 0 or p != points[i - 1]]
            if len(points) < 2 or not all(left <= x <= right and top <= y <= bottom for x, y in points):
                continue
            segments = list(pairwise(points))
            if any(_hits_segment(p, q, box) for p, q in segments for box in obstacles):
                continue
            distance = sum(abs(p[0] - q[0]) + abs(p[1] - q[1]) for p, q in segments)
            candidates.append((distance + 4 * len(segments), points))
    return min(candidates, key=lambda entry: entry[0])[1] if candidates else None
