"""A typed, read-only model of a saved ``.kicad_pcb`` for geometric board rules.

One parser (``parse_sexpr``) reads footprints with their pads, zones and texts, free
vias, tracks, board zones, board texts and the Edge.Cuts outline into plain frozen
dataclasses with ABSOLUTE board coordinates (mm, KiCad's y-down frame).

Conventions measured on KiCad 10 files (see tests/unit/test_saved_board.py):
- pad and footprint-text angles in the file are TOTAL angles (footprint + local);
  their positions are footprint-local and rotate by the footprint angle;
- footprint-owned zones must be stored in BOARD coordinates: a KiCad-saved reference
  board (RP2040 minimal, pcbnew 10.0) keeps its footprint keepouts at absolute positions.
  A zone written with footprint-local points is placed near the board origin by KiCad
  and never enforced; ``_place_zone`` detects that and keeps both polygons;
- local x, y map to board as X = x0 + px cos(a) + py sin(a), Y = y0 - px sin(a) + py cos(a)
  for footprint angle a (degrees, counter-clockwise on screen). Back-side footprints
  store already-mirrored local coordinates, so the same transform applies;
  ``verify_track_landings`` checks that on real boards.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field, replace
from pathlib import Path

from pcbsmith.kicad.library import QuotedString, SExpr, SList, _atom, _children, parse_sexpr

Point = tuple[float, float]


def _num(node: SExpr) -> float:
    return float(_atom(node))


def _first(node: SList, name: str) -> SList | None:
    found = _children(node, name)
    return found[0] if found else None


def _atoms(node: SList) -> list[str]:
    return [_atom(item) for item in node[1:] if isinstance(item, (str, QuotedString))]


def _xy(node: SList | None) -> Point:
    if node is None:
        return (0.0, 0.0)
    return (_num(node[1]), _num(node[2]))


def _angle(node: SList | None) -> float:
    if node is None or len(node) < 4 or isinstance(node[3], list):
        return 0.0
    text = _atom(node[3])
    return float(text) if _is_number(text) else 0.0  # (at x y unlocked) has no angle


def local_to_board(origin: Point, angle_deg: float, local: Point) -> Point:
    a = math.radians(angle_deg)
    px, py = local
    return (
        origin[0] + px * math.cos(a) + py * math.sin(a),
        origin[1] - px * math.sin(a) + py * math.cos(a),
    )


def board_to_local(origin: Point, angle_deg: float, point: Point) -> Point:
    a = math.radians(angle_deg)
    dx, dy = point[0] - origin[0], point[1] - origin[1]
    return (dx * math.cos(a) - dy * math.sin(a), dx * math.sin(a) + dy * math.cos(a))


# KiCad <= 9 boards bind items by number: a top-level (net 3 "GND") table, then
# (net 3) on tracks and vias and (net 3) (net_name "GND") on zones. KiCad 10 writes
# names only. Set by read_saved_board while one board is parsed.
_NET_TABLE: dict[str, str] = {}


def _net(node: SList) -> str | None:
    named = _first(node, "net_name")
    if named is not None and len(named) > 1:
        return _atom(named[1]) or None
    net = _first(node, "net")
    if net is None or len(net) < 2:
        return None
    if len(net) >= 3:
        value = _atom(net[-1])  # (net 3 "GND")
    else:
        value = _atom(net[1])  # (net "/GND") in KiCad 10, (net 3) before
        if value.isdigit() and value in _NET_TABLE:
            value = _NET_TABLE[value]
    return value or None


def net_name(raw: str | None) -> str | None:
    """A net name without KiCad's root-sheet prefix ("/GND" -> "GND")."""
    if raw is None:
        return None
    return raw[1:] if raw.startswith("/") and raw.count("/") == 1 else raw


@dataclass(frozen=True)
class SavedPad:
    reference: str
    number: str
    kind: str  # smd, thru_hole, np_thru_hole, connect
    shape: str  # rect, roundrect, circle, oval, trapezoid, custom
    x: float
    y: float
    angle: float  # total angle
    width: float
    height: float
    drill: float  # largest drill dimension, 0 for SMD
    layers: tuple[str, ...]
    net: str | None
    zone_connect: int | None  # pad override: 0 none, 1 thermal, 2 solid, 3 THT-only
    remove_unused_layers: bool | None
    properties: tuple[str, ...] = ()
    paste_adjusted: bool = False  # the pad or its footprint sets its own paste reduction

    @property
    def area(self) -> float:
        if self.shape == "circle":
            return math.pi * (self.width / 2) ** 2
        return self.width * self.height

    def on_layer(self, layer: str) -> bool:
        if layer in self.layers:
            return True
        kind = layer.split(".", 1)[-1]
        if f"*.{kind}" in self.layers:
            return True
        return f"F&B.{kind}" in self.layers and layer.split(".", 1)[0] in {"F", "B"}

    def distance_to(self, point: Point) -> float:
        """Distance from a point to this pad's copper outline (0 inside).

        Rect-family pads are their full rectangle (conservative at rounded corners);
        ovals are stadiums; custom pads use their anchor rectangle.
        """
        lx, ly = board_to_local((self.x, self.y), self.angle, point)
        hx, hy = self.width / 2, self.height / 2
        if self.shape == "circle":
            return max(0.0, math.hypot(lx, ly) - hx)
        if self.shape == "oval":
            radius = min(hx, hy)
            sx, sy = max(0.0, abs(lx) - (hx - radius)), max(0.0, abs(ly) - (hy - radius))
            return max(0.0, math.hypot(sx, sy) - radius)
        dx, dy = max(0.0, abs(lx) - hx), max(0.0, abs(ly) - hy)
        return math.hypot(dx, dy)


@dataclass(frozen=True)
class SavedVia:
    x: float
    y: float
    size: float
    drill: float
    net: str | None
    layers: tuple[str, ...]
    remove_unused_layers: bool | None = None
    filled: bool = False  # KiCad 10 (filling yes)
    capped: bool = False  # KiCad 10 (capping yes)


@dataclass(frozen=True)
class SavedSegment:
    x1: float
    y1: float
    x2: float
    y2: float
    width: float
    layer: str
    net: str | None

    @property
    def length(self) -> float:
        return math.hypot(self.x2 - self.x1, self.y2 - self.y1)

    def distance_to(self, point: Point) -> float:
        """Distance from a point to this track's copper (0 inside)."""
        return max(0.0, point_segment_distance(point, (self.x1, self.y1), (self.x2, self.y2))
                   - self.width / 2)


@dataclass(frozen=True)
class SavedZone:
    net: str | None
    layers: tuple[str, ...]
    priority: int
    connect_pads: str  # thermal (default), solid ("yes"), none ("no"), thru_hole_only
    outline: tuple[Point, ...]
    filled: tuple[tuple[str, tuple[Point, ...]], ...]  # (layer, polygon)
    keepout: tuple[tuple[str, str], ...]  # (item, allowed|not_allowed); empty = copper zone
    owner: str | None = None  # footprint reference for footprint-owned zones
    name: str = ""
    # KiCad reads footprint-zone points in BOARD coordinates. When a footprint zone was
    # written with footprint-local points, ``outline`` holds the intended (transformed)
    # polygon and ``stored_outline`` what KiCad actually enforces.
    stored_outline: tuple[Point, ...] = ()

    @property
    def misplaced(self) -> bool:
        return bool(self.stored_outline) and self.stored_outline != self.outline

    @property
    def is_keepout(self) -> bool:
        return bool(self.keepout)

    def forbids(self, item: str) -> bool:
        return dict(self.keepout).get(item) == "not_allowed"


@dataclass(frozen=True)
class SavedText:
    text: str
    layer: str
    x: float
    y: float
    angle: float  # total angle
    kind: str  # gr_text, reference, value, fp_text, property
    owner: str | None
    hidden: bool


@dataclass(frozen=True)
class SavedFootprint:
    reference: str
    value: str
    library_id: str
    x: float
    y: float
    angle: float
    side: str  # "F" or "B"
    attributes: frozenset[str]
    pads: tuple[SavedPad, ...]
    zones: tuple[SavedZone, ...]
    texts: tuple[SavedText, ...]
    courtyard: tuple[Point, Point] | None  # board-frame bbox of the courtyard lines
    edge_cuts: tuple[tuple[Point, Point], ...] = ()  # footprint-owned Edge.Cuts
    drawn_paste: bool = False  # paste openings drawn as graphics, not as pads

    @property
    def library(self) -> str:
        return self.library_id.split(":", 1)[0]

    @property
    def name(self) -> str:
        return self.library_id.split(":", 1)[-1]

    @property
    def fitted(self) -> bool:
        return "dnp" not in self.attributes and "exclude_from_bom" not in self.attributes


@dataclass(frozen=True)
class SavedBoard:
    path: str
    copper_layers: tuple[str, ...]
    footprints: tuple[SavedFootprint, ...]
    vias: tuple[SavedVia, ...]
    segments: tuple[SavedSegment, ...]
    zones: tuple[SavedZone, ...]  # board-level zones
    texts: tuple[SavedText, ...]  # board-level texts
    outline: tuple[tuple[Point, Point], ...]  # Edge.Cuts as line segments
    filled: bool = field(default=False)

    def all_zones(self) -> Iterator[SavedZone]:
        yield from self.zones
        for footprint in self.footprints:
            yield from footprint.zones

    def all_texts(self) -> Iterator[SavedText]:
        yield from self.texts
        for footprint in self.footprints:
            yield from footprint.texts

    def pads(self) -> Iterator[SavedPad]:
        for footprint in self.footprints:
            yield from footprint.pads

    def footprint(self, reference: str) -> SavedFootprint | None:
        return next((f for f in self.footprints if f.reference == reference), None)

    @property
    def outline_bbox(self) -> tuple[Point, Point] | None:
        if not self.outline:
            return None
        xs = [p[0] for seg in self.outline for p in seg]
        ys = [p[1] for seg in self.outline for p in seg]
        return ((min(xs), min(ys)), (max(xs), max(ys)))

    def distance_to_edge(self, point: Point) -> float:
        return min((point_segment_distance(point, a, b) for a, b in self.outline),
                   default=math.inf)


def point_segment_distance(p: Point, a: Point, b: Point) -> float:
    ax, ay = a
    bx, by = b
    dx, dy = bx - ax, by - ay
    length2 = dx * dx + dy * dy
    if length2 == 0:
        return math.hypot(p[0] - ax, p[1] - ay)
    t = max(0.0, min(1.0, ((p[0] - ax) * dx + (p[1] - ay) * dy) / length2))
    return math.hypot(p[0] - (ax + t * dx), p[1] - (ay + t * dy))


def point_in_polygon(point: Point, polygon: Iterable[Point]) -> bool:
    pts = list(polygon)
    inside = False
    x, y = point
    for i in range(len(pts)):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % len(pts)]
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            inside = not inside
    return inside


def polygon_area(polygon: Iterable[Point]) -> float:
    pts = list(polygon)
    return abs(sum(pts[i][0] * pts[(i + 1) % len(pts)][1] - pts[(i + 1) % len(pts)][0]
                   * pts[i][1] for i in range(len(pts)))) / 2


def arc_points(start: Point, mid: Point, end: Point, step_deg: float = 10.0) -> list[Point]:
    """Points along the circular arc start-mid-end (a full circle when start == end)."""
    if math.dist(start, end) < 1e-9:
        cx, cy = (start[0] + mid[0]) / 2, (start[1] + mid[1]) / 2
        r = math.dist(start, (cx, cy))
        a0 = math.atan2(start[1] - cy, start[0] - cx)
        n = max(8, int(360 / step_deg))
        return [(cx + r * math.cos(a0 + 2 * math.pi * i / n),
                 cy + r * math.sin(a0 + 2 * math.pi * i / n)) for i in range(n + 1)]
    (ax, ay), (bx, by), (qx, qy) = start, mid, end
    d = 2 * (ax * (by - qy) + bx * (qy - ay) + qx * (ay - by))
    if abs(d) < 1e-12:
        return [start, mid, end]  # collinear: a straight line
    ux = ((ax * ax + ay * ay) * (by - qy) + (bx * bx + by * by) * (qy - ay)
          + (qx * qx + qy * qy) * (ay - by)) / d
    uy = ((ax * ax + ay * ay) * (qx - bx) + (bx * bx + by * by) * (ax - qx)
          + (qx * qx + qy * qy) * (bx - ax)) / d
    r = math.dist(start, (ux, uy))
    a0 = math.atan2(ay - uy, ax - ux)
    am = math.atan2(by - uy, bx - ux)
    a1 = math.atan2(qy - uy, qx - ux)

    def ccw(frm: float, to: float) -> float:
        return (to - frm) % (2 * math.pi)

    sweep = ccw(a0, a1)
    if ccw(a0, am) > sweep:  # the mid point lies on the other way round
        sweep -= 2 * math.pi
    n = max(2, int(abs(math.degrees(sweep)) / step_deg))
    return [(ux + r * math.cos(a0 + sweep * i / n), uy + r * math.sin(a0 + sweep * i / n))
            for i in range(n + 1)]


def _polygon_points(node: SList | None) -> tuple[Point, ...]:
    if node is None:
        return ()
    pts = _first(node, "pts")
    if pts is None:
        return ()
    points: list[Point] = []
    for item in pts[1:]:
        if isinstance(item, list) and item and _atom(item[0]) == "xy":
            points.append(_xy(item))
        elif isinstance(item, list) and item and _atom(item[0]) == "arc":
            start, mid, end = (_xy(_first(item, k)) for k in ("start", "mid", "end"))
            points.extend(arc_points(start, mid, end))
    return tuple(points)


def _zone(node: SList, owner: str | None) -> SavedZone:
    layers: list[str] = []
    for key in ("layer", "layers"):
        for item in _children(node, key):
            layers.extend(_atoms(item))
    priority_node = _first(node, "priority")
    connect = _first(node, "connect_pads")
    mode = "thermal"
    if connect is not None:
        flags = [a for a in _atoms(connect) if a in {"yes", "no", "thru_hole_only"}]
        if flags:
            mode = {"yes": "solid", "no": "none", "thru_hole_only": "thru_hole_only"}[flags[0]]
    keepout_node = _first(node, "keepout")
    keepout: tuple[tuple[str, str], ...] = ()
    if keepout_node is not None:
        keepout = tuple((_atom(item[0]), _atom(item[1])) for item in keepout_node[1:]
                        if isinstance(item, list) and len(item) >= 2)
    filled_list: list[tuple[str, tuple[Point, ...]]] = []
    for poly in _children(node, "filled_polygon"):
        layer_node = _first(poly, "layer")
        layer = _atom(layer_node[1]) if layer_node is not None else (layers or [""])[0]
        filled_list.append((layer, _polygon_points(poly)))
    filled = tuple(filled_list)
    name_node = _first(node, "name")
    return SavedZone(
        net=_net(node),
        layers=tuple(layers),
        priority=int(_num(priority_node[1])) if priority_node else 0,
        connect_pads=mode,
        outline=_polygon_points(_first(node, "polygon")),
        filled=filled,
        keepout=keepout,
        owner=owner,
        name=_atom(name_node[1]) if name_node and len(name_node) > 1 else "",
    )


def _hidden(node: SList) -> bool:
    if any(isinstance(item, str) and item == "hide" for item in node):
        return True
    hide = _first(node, "hide")
    if hide is not None and (len(hide) == 1 or _atom(hide[1]) == "yes"):
        return True
    effects = _first(node, "effects")
    if effects is not None:
        if any(isinstance(item, str) and item == "hide" for item in effects):
            return True
        inner = _first(effects, "hide")
        return inner is not None and (len(inner) == 1 or _atom(inner[1]) == "yes")
    return False


def _footprint(node: SList) -> SavedFootprint:
    library_id = _atom(node[1])
    at = _first(node, "at")
    origin, angle = _xy(at), _angle(at)
    layer = _first(node, "layer")
    side = "B" if layer is not None and _atom(layer[1]).startswith("B.") else "F"
    attributes: set[str] = set()
    attr = _first(node, "attr")
    if attr is not None:
        attributes.update(_atoms(attr))
    for flag in ("dnp", "exclude_from_bom", "exclude_from_pos_files", "board_only"):
        found = _first(node, flag)
        if found is not None and (len(found) == 1 or _atom(found[1]) == "yes"):
            attributes.add(flag)
    reference, value = "", ""
    texts: list[SavedText] = []
    for prop in _children(node, "property"):
        key = _atom(prop[1])
        text = _atom(prop[2]) if len(prop) > 2 else ""
        if key == "Reference":
            reference = text
        elif key == "Value":
            value = text
        layer_node = _first(prop, "layer")
        if layer_node is None:
            continue
        pat = _first(prop, "at")
        x, y = local_to_board(origin, angle, _xy(pat))
        texts.append(SavedText(text, _atom(layer_node[1]), x, y, _angle(pat),
                               key.lower() if key in {"Reference", "Value"} else "property",
                               None, _hidden(prop)))
    for fp_text in _children(node, "fp_text"):
        kind = _atom(fp_text[1])
        text = _atom(fp_text[2])
        if kind == "reference" and not reference:
            reference = text
        if kind == "value" and not value:
            value = text
        pat = _first(fp_text, "at")
        layer_node = _first(fp_text, "layer")
        x, y = local_to_board(origin, angle, _xy(pat))
        texts.append(SavedText(text, _atom(layer_node[1]) if layer_node else "", x, y,
                               _angle(pat), "fp_text" if kind == "user" else kind, None,
                               _hidden(fp_text)))
    pads: list[SavedPad] = []
    for pad in _children(node, "pad"):
        pat = _first(pad, "at")
        x, y = local_to_board(origin, angle, _xy(pat))
        size = _first(pad, "size")
        drill_node = _first(pad, "drill")
        drill = 0.0
        if drill_node is not None:
            values = [float(a) for a in _atoms(drill_node) if _is_number(a)]
            drill = max(values) if values else 0.0
        layers_node = _first(pad, "layers")
        zone_connect = _first(pad, "zone_connect")
        remove = _first(pad, "remove_unused_layers")
        paste = [n for owner in (node, pad) for key in (
            "solder_paste_margin", "solder_paste_margin_ratio", "solder_paste_ratio")
            if (n := _first(owner, key)) is not None]
        props = tuple(_atom(p[1]) for p in _children(pad, "property") if len(p) > 1)
        pads.append(SavedPad(
            reference="",  # filled below once the reference is known
            number=_atom(pad[1]),
            kind=_atom(pad[2]),
            shape=_atom(pad[3]),
            x=x, y=y, angle=_angle(pat),
            width=_num(size[1]) if size else 0.0,
            height=_num(size[2]) if size and len(size) > 2 else 0.0,
            drill=drill,
            layers=tuple(_atoms(layers_node)) if layers_node else (),
            net=_net(pad),
            zone_connect=int(_num(zone_connect[1])) if zone_connect else None,
            remove_unused_layers=(None if remove is None
                                  else len(remove) == 1 or _atom(remove[1]) == "yes"),
            properties=props,
            paste_adjusted=bool(paste),
        ))
    texts = [SavedText(t.text, t.layer, t.x, t.y, t.angle, t.kind, reference, t.hidden)
             for t in texts]
    pads = [replace(p, reference=reference) for p in pads]
    court: list[Point] = []
    edges: list[tuple[Point, Point]] = []
    for kind in ("fp_line", "fp_rect", "fp_poly", "fp_circle", "fp_arc"):
        for item in _children(node, kind):
            shape_layer_node = _first(item, "layer")
            shape_layer = _atom(shape_layer_node[1]) if shape_layer_node is not None else ""
            if shape_layer.endswith("CrtYd"):
                court.extend(p for seg in _shape_segments(item, kind, origin, angle)
                             for p in seg)
            elif shape_layer == "Edge.Cuts":
                edges.extend(_shape_segments(item, kind, origin, angle))
    courtyard = None
    if court:
        xs, ys = [p[0] for p in court], [p[1] for p in court]
        courtyard = ((min(xs), min(ys)), (max(xs), max(ys)))
    reference_box = courtyard or _pads_box(pads)
    zones = tuple(_place_zone(_zone(z, reference), origin, angle, reference_box)
                  for z in _children(node, "zone"))
    return SavedFootprint(reference, value, library_id, origin[0], origin[1], angle, side,
                          frozenset(attributes), tuple(pads), zones, tuple(texts), courtyard,
                          tuple(edges), _draws_paste(node))


def _draws_paste(node: SList) -> bool:
    """Whether a footprint has rectangles, circles or polygons on a paste layer."""
    return any(
        _atom(layer).endswith(".Paste")
        for kind in ("fp_poly", "fp_rect", "fp_circle", "fp_line", "fp_arc")
        for item in _children(node, kind)
        for layer in (_first(item, "layer") or _first(item, "layers") or [])[1:]
    )


def _pads_box(pads: list[SavedPad]) -> tuple[Point, Point] | None:
    if not pads:
        return None
    return ((min(p.x - p.width / 2 for p in pads), min(p.y - p.height / 2 for p in pads)),
            (max(p.x + p.width / 2 for p in pads), max(p.y + p.height / 2 for p in pads)))


def _box_overlap(points: Iterable[Point], box: tuple[Point, Point]) -> float:
    pts = list(points)
    (bx0, by0), (bx1, by1) = box
    x0, x1 = min(p[0] for p in pts), max(p[0] for p in pts)
    y0, y1 = min(p[1] for p in pts), max(p[1] for p in pts)
    return max(0.0, min(x1, bx1) - max(x0, bx0)) * max(0.0, min(y1, by1) - max(y0, by0))


def _place_zone(zone: SavedZone, origin: Point, angle: float,
                reference_box: tuple[Point, Point] | None) -> SavedZone:
    """Detect a footprint zone written with footprint-local points.

    KiCad reads the points as board coordinates. A zone is judged misplaced only when
    its stored polygon misses the footprint's courtyard (or pad box) entirely while the
    polygon transformed by the footprint pose overlaps it; ``outline`` then becomes the
    intended polygon and ``stored_outline`` keeps where KiCad really puts it.
    """
    if not zone.outline or reference_box is None:
        return zone
    placed = tuple(local_to_board(origin, angle, p) for p in zone.outline)
    if _box_overlap(zone.outline, reference_box) > 0 or _box_overlap(placed, reference_box) == 0:
        return zone
    filled = tuple((layer, tuple(local_to_board(origin, angle, p) for p in poly))
                   for layer, poly in zone.filled)
    return replace(zone, outline=placed, filled=filled, stored_outline=zone.outline)


def _shape_segments(item: SList, kind: str, origin: Point, angle: float
                    ) -> list[tuple[Point, Point]]:
    """Board-frame line segments of a drawn shape (gr_* or fp_*)."""
    def place(point: Point) -> Point:
        return local_to_board(origin, angle, point)

    def loop(points: list[Point], closed: bool) -> list[tuple[Point, Point]]:
        placed = [place(q) for q in points]
        pairs = list(zip(placed, placed[1:], strict=False))
        if closed and len(placed) > 2:
            pairs.append((placed[-1], placed[0]))
        return pairs

    base = kind.split("_", 1)[1]
    if base == "line":
        return loop([_xy(_first(item, "start")), _xy(_first(item, "end"))], False)
    if base == "rect":
        (x1, y1), (x2, y2) = _xy(_first(item, "start")), _xy(_first(item, "end"))
        return loop([(x1, y1), (x2, y1), (x2, y2), (x1, y2)], True)
    if base == "arc":
        start, mid, end = (_xy(_first(item, k)) for k in ("start", "mid", "end"))
        return loop(arc_points(start, mid, end), False)
    if base == "circle":
        cx, cy = _xy(_first(item, "center"))
        ex, ey = _xy(_first(item, "end"))
        r = math.hypot(ex - cx, ey - cy)
        return loop([(cx + r * math.cos(i * math.pi / 18), cy + r * math.sin(i * math.pi / 18))
                     for i in range(36)], True)
    if base == "poly":
        return loop(list(_polygon_points(item)), True)
    return []


def _yes(node: SList, key: str) -> bool:
    found = _first(node, key)
    return found is not None and len(found) > 1 and _atom(found[1]) == "yes"


def _is_number(text: str) -> bool:
    try:
        float(text)
    except ValueError:
        return False
    return True


def _outline(tree: SList) -> list[tuple[Point, Point]]:
    segments: list[tuple[Point, Point]] = []
    for kind in ("gr_line", "gr_rect", "gr_arc", "gr_circle", "gr_poly"):
        for item in _children(tree, kind):
            layer = _first(item, "layer")
            if layer is not None and _atom(layer[1]) == "Edge.Cuts":
                segments.extend(_shape_segments(item, kind, (0.0, 0.0), 0.0))
    return segments


def point_inside_outline(point: Point, outline: Iterable[tuple[Point, Point]]) -> bool:
    """Even-odd test against unordered outline segments (works for any closed outline)."""
    x, y = point
    inside = False
    for (x1, y1), (x2, y2) in outline:
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            inside = not inside
    return inside


def read_saved_board(path: Path) -> SavedBoard:
    """Parse a saved KiCad board into absolute-coordinate geometry."""
    tree = parse_sexpr(path.read_text(encoding="utf-8"))
    _NET_TABLE.clear()
    for net in _children(tree, "net"):
        if len(net) >= 3:
            _NET_TABLE[_atom(net[1])] = _atom(net[2])
    try:
        return _read_tree(path, tree)
    finally:
        _NET_TABLE.clear()


def _read_tree(path: Path, tree: SList) -> SavedBoard:
    copper: list[str] = []
    layers = _first(tree, "layers")
    if layers is not None:
        for item in layers[1:]:
            if isinstance(item, list) and len(item) >= 3:
                name = _atom(item[1])
                if name.endswith(".Cu"):
                    copper.append(name)
    vias = []
    for via in _children(tree, "via"):
        layers_node = _first(via, "layers")
        remove = _first(via, "remove_unused_layers")
        size, drill = _first(via, "size"), _first(via, "drill")
        x, y = _xy(_first(via, "at"))
        vias.append(SavedVia(
            x, y, _num(size[1]) if size else 0.0, _num(drill[1]) if drill else 0.0,
            _net(via), tuple(_atoms(layers_node)) if layers_node else ("F.Cu", "B.Cu"),
            None if remove is None else len(remove) == 1 or _atom(remove[1]) == "yes",
            filled=_yes(via, "filling"), capped=_yes(via, "capping"),
        ))
    segments = []
    for seg in _children(tree, "segment"):
        (x1, y1), (x2, y2) = _xy(_first(seg, "start")), _xy(_first(seg, "end"))
        width, layer = _first(seg, "width"), _first(seg, "layer")
        segments.append(SavedSegment(x1, y1, x2, y2, _num(width[1]) if width else 0.0,
                                     _atom(layer[1]) if layer else "", _net(seg)))
    for arc in _children(tree, "arc"):
        start, mid, end = (_xy(_first(arc, k)) for k in ("start", "mid", "end"))
        width, layer = _first(arc, "width"), _first(arc, "layer")
        samples = arc_points(start, mid, end, step_deg=1.0)
        samples[0], samples[-1] = start, end
        for a, b in zip(samples, samples[1:], strict=False):
            segments.append(SavedSegment(a[0], a[1], b[0], b[1],
                                         _num(width[1]) if width else 0.0,
                                         _atom(layer[1]) if layer else "", _net(arc)))
    texts = []
    for item in _children(tree, "gr_text"):
        layer = _first(item, "layer")
        at = _first(item, "at")
        x, y = _xy(at)
        texts.append(SavedText(_atom(item[1]), _atom(layer[1]) if layer else "", x, y,
                               _angle(at), "gr_text", None, _hidden(item)))
    zones = tuple(_zone(z, None) for z in _children(tree, "zone"))
    footprints = tuple(_footprint(f) for f in _children(tree, "footprint"))
    filled = any(z.filled for z in zones) or any(z.filled for f in footprints for z in f.zones)
    outline = [*_outline(tree), *(seg for f in footprints for seg in f.edge_cuts)]
    return SavedBoard(str(path), tuple(copper), footprints, tuple(vias), tuple(segments),
                      zones, tuple(texts), tuple(outline), filled)


def verify_track_landings(board: SavedBoard, tolerance: float = 0.01) -> tuple[int, int]:
    """(landed, total) track endpoints that touch same-net copper (pad, via or track).

    A self-check of the coordinate transform: on a routed board nearly every endpoint
    lands on a pad, a via or another track of its own net.
    """
    landed = total = 0
    for seg in board.segments:
        for end in ((seg.x1, seg.y1), (seg.x2, seg.y2)):
            total += 1
            if any(p.net == seg.net and p.on_layer(seg.layer)
                   and p.distance_to(end) <= tolerance for p in board.pads()):
                landed += 1
            elif any(v.net == seg.net and math.hypot(v.x - end[0], v.y - end[1])
                     <= v.size / 2 + tolerance for v in board.vias):
                landed += 1
            elif any(o is not seg and o.net == seg.net and o.layer == seg.layer
                     and o.distance_to(end) <= tolerance for o in board.segments):
                landed += 1
    return landed, total
