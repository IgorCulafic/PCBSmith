"""Rules 14.19-14.22: layout mistakes other people built, found in public repositories.

Each one failed on a real board of the test of 2026-12-22
(``docs/implementation/real-mistakes-test-2026-12-22.md``) and passed every rule then in
force: copper against an unplated hole, a mirrored footprint, exchanged supply labels, and
a coil fed by a hair-thin track.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Iterable, Sequence

from shapely.geometry import LineString, Polygon
from shapely.geometry import Point as Dot

from pcbsmith.circuit.models import ReviewFinding
from pcbsmith.kicad.board_geometry_rules import BoardRuleContext, _finding
from pcbsmith.kicad.library import FootprintLibraryError, load_footprint
from pcbsmith.kicad.saved_board import (
    Point,
    SavedBoard,
    SavedFootprint,
    SavedPad,
    board_to_local,
    point_in_polygon,
)
from pcbsmith.schematic_autolayout import ground_named, rail_voltage

NPTH_COPPER_MIN_MM = 0.20  # usual factory figure for copper beside an unplated hole
NPTH_COPPER_TOUCH_MM = 0.10  # under this, drill wander alone can reach the copper
MIRROR_FIT_MM = 0.45  # older library versions put the same pads a little elsewhere
LABEL_REACH_MM = 6.0
COIL_PAD_MIN_MM = 1.0  # smaller coils are RF and filter parts, not power chokes
COIL_NARROW_MM = 0.5
COIL_NARROW_POUR_MM = 0.3
COIL_RATIO = 3.0
# Holes of a break-off tab hold no peg; the board-edge clearance covers them.
_BREAK_OFF = re.compile(r"mouse.?bite|KiKit", re.IGNORECASE)


Edge = tuple[Point, Point]


def _pour_edges(outline: Sequence[Point]) -> list[Edge]:
    """The real edges of a filled pour.

    KiCad stores a pour with openings as one outline whose openings hang on slits of zero
    width. The two sides of a slit are not edges of the copper.
    """
    points = [(round(x, 4), round(y, 4)) for x, y in outline]
    edges = {(a, b) for a, b in zip(points, [*points[1:], points[0]], strict=True) if a != b}
    return [e for e in edges if (e[1], e[0]) not in edges]


def _hole_shape(hole: SavedPad) -> Polygon:
    """The drilled hole: round, or a slot along the pad's long side."""
    long, short = max(hole.width, hole.height), min(hole.width, hole.height)
    width = hole.drill * (short / long if hole.shape == "oval" and long else 1.0)
    half = (hole.drill - width) / 2
    turn = math.radians(-hole.angle + (0 if hole.width >= hole.height else 90))
    dx, dy = half * math.cos(turn), half * math.sin(turn)
    return LineString([(hole.x - dx, hole.y - dy), (hole.x + dx, hole.y + dy)]).buffer(
        width / 2, quad_segs=32) if half > 1e-6 else Dot(hole.x, hole.y).buffer(
        hole.drill / 2, quad_segs=32)


def check_unplated_hole_copper(board: SavedBoard, ctx: BoardRuleContext) -> list[ReviewFinding]:
    """14.19: tracks, vias and filled zones keep clear of unplated holes."""
    holes = [(f, p) for f in board.footprints for p in f.pads
             if p.kind == "np_thru_hole" and p.drill > 0
             and not _BREAK_OFF.search(f"{f.reference} {f.library_id}")]
    if not holes:
        return []
    pours = [(zone.net, outline, _pour_edges(outline)) for zone in board.zones
             for _layer, outline in zone.filled if len(outline) > 2]
    findings = []
    for footprint, hole in holes:
        wall = _hole_shape(hole)
        x0, y0, x1, y1 = wall.buffer(NPTH_COPPER_MIN_MM).bounds

        def beside(a: Point, b: Point, extra: float = 0.0,
                   box: tuple[float, float, float, float] = (x0, y0, x1, y1)) -> bool:
            return (min(a[0], b[0]) - extra < box[2] and max(a[0], b[0]) + extra > box[0]
                    and min(a[1], b[1]) - extra < box[3] and max(a[1], b[1]) + extra > box[1])

        near = [(LineString([(s.x1, s.y1), (s.x2, s.y2)]).distance(wall) - s.width / 2, s.net,
                 True) for s in board.segments
                if beside((s.x1, s.y1), (s.x2, s.y2), s.width / 2)]
        near += [(Dot(v.x, v.y).distance(wall) - v.size / 2, v.net, True) for v in board.vias
                 if beside((v.x, v.y), (v.x, v.y), v.size / 2)]
        for net, outline, edges in pours:
            close_by = [LineString(e).distance(wall) for e in edges if beside(*e)]
            if close_by or point_in_polygon((hole.x, hole.y), outline):
                near.append((min(close_by) if close_by and not point_in_polygon(
                    (hole.x, hole.y), outline) else 0.0, net, False))
        close = [(max(gap, 0.0), net or "", line) for gap, net, line in near
                 if gap < NPTH_COPPER_MIN_MM - 1e-3]
        if not close:
            continue
        gap = min(g for g, _, _ in close)
        touched = {(net, line) for g, net, line in close if g < NPTH_COPPER_TOUCH_MM}
        nets = sorted({net for _, net, _ in close if net})
        # Drilling the edge of a single pour is untidy; a cut track or two nets is a fault.
        bad = any(line for _, line in touched) or len({net for net, _ in touched}) > 1
        findings.append(_finding(
            "14.19", "blocker" if bad else "warning",
            f"{footprint.reference} hole at ({hole.x:.2f}, {hole.y:.2f})",
            f"The unplated {hole.drill:g} mm hole of {footprint.reference} has copper of "
            f"{', '.join(nets) or 'no net'} {gap:.2f} mm from its edge. The drill can cut the "
            "copper, and a metal peg in the hole can touch it"
            + (f" and join {' and '.join(nets)}." if len(nets) > 1 else "."),
            f"Keep copper at least {NPTH_COPPER_MIN_MM:g} mm from the hole.",
            refs=[footprint.reference], nets=nets,
        ))
    return findings


def _fit(have: Sequence[tuple[str, Point]], want: Sequence[tuple[str, Point]],
         turn: Callable[[Point], Point]) -> float:
    """Largest distance from a pad to the nearest library pad of the same number."""
    worst = 0.0
    for number, point in have:
        turned = turn(point)
        worst = max(worst, min((math.dist(turned, q) for n, q in want if n == number),
                               default=math.inf))
    return worst


def _turns(mirror: bool) -> Iterable[Callable[[Point], Point]]:
    sign = -1.0 if mirror else 1.0
    for cos, sin in ((1, 0), (0, 1), (-1, 0), (0, -1)):
        yield lambda p, c=cos, s=sin: (  # type: ignore[misc]
            sign * p[0] * c - p[1] * s, sign * p[0] * s + p[1] * c)


def _numbered(footprint: SavedFootprint) -> list[tuple[str, Point]]:
    centre = [p for p in footprint.pads if p.number and p.kind != "np_thru_hole"]
    points = [(p.number, board_to_local((footprint.x, footprint.y), footprint.angle, (p.x, p.y)))
              for p in centre]
    # The board file stores a part on the back already mirrored.
    return [(n, (x, -y if footprint.side == "B" else y)) for n, (x, y) in points]


def check_mirrored_footprints(board: SavedBoard, ctx: BoardRuleContext) -> list[ReviewFinding]:
    """14.20: a footprint is not the mirror image of the library footprint it is named after."""
    findings = []
    for footprint in board.footprints:
        have = _numbered(footprint)
        if len({n for n, _ in have}) < 3 or ":" not in footprint.library_id:
            continue
        try:
            spec = load_footprint(footprint.library_id)
        except (FootprintLibraryError, OSError, ValueError):
            continue
        want = [(p.name, (p.x_mm, p.y_mm)) for p in spec.spec.pads if p.name]
        if {n for n, _ in have} != {n for n, _ in want}:
            continue
        middle = [sum(p[i] for _, p in have) / len(have) for i in (0, 1)]
        target = [sum(p[i] for _, p in want) / len(want) for i in (0, 1)]
        have = [(n, (x - middle[0], y - middle[1])) for n, (x, y) in have]
        want = [(n, (x - target[0], y - target[1])) for n, (x, y) in want]
        straight = min(_fit(have, want, t) for t in _turns(False))
        mirrored = min(_fit(have, want, t) for t in _turns(True))
        if mirrored > MIRROR_FIT_MM or straight < 2 * mirrored + 0.3:
            continue
        findings.append(_finding(
            "14.20", "blocker", footprint.reference,
            f"{footprint.reference}'s pads are the mirror image of {footprint.library_id}. No "
            "turning makes the real part fit: its pins land on each other's pads.",
            f"Replace {footprint.reference}'s footprint with the library's, and put the part on "
            "the other side with KiCad's flip command, never by mirroring.",
            refs=[footprint.reference], nets=[p.net for p in footprint.pads],
        ))
    return findings


_LABEL_LIBRARY = re.compile(r"^(Connector|TerminalBlock)")


def _label_kind(text: str) -> str:
    word = text.replace("\\n", " ").strip().replace(" ", "")
    if ground_named(word):
        return "ground"
    return "supply" if rail_voltage(word.lstrip("+")) else ""


def _net_kind(net: str | None) -> str:
    name = (net or "").rsplit("/", 1)[-1]
    if ground_named(name):
        return "ground"
    return "supply" if rail_voltage(name) else ""


def check_supply_labels(board: SavedBoard, ctx: BoardRuleContext) -> list[ReviewFinding]:
    """14.21: printed GND and supply labels are not over each other's pins."""
    texts = [(t, kind) for t in (*board.texts, *(t for f in board.footprints for t in f.texts))
             if t.layer.endswith("SilkS") and not t.hidden and (kind := _label_kind(t.text))]
    exchanged: list[tuple[SavedFootprint, set[int], list[tuple[str, SavedPad]]]] = []
    right: set[int] = set()  # labels that name the nearest pin of some connector correctly
    for footprint in board.footprints:
        pads = [p for p in footprint.pads if p.kind == "thru_hole"]
        if not pads or not _LABEL_LIBRARY.match(footprint.library_id):
            continue
        wrong = []
        for number, (text, kind) in enumerate(texts):
            pad = min(pads, key=lambda p, t=text: math.dist(  # type: ignore[misc]
                (t.x, t.y), (p.x, p.y)))
            if math.dist((text.x, text.y), (pad.x, pad.y)) > LABEL_REACH_MM:
                continue
            if _net_kind(pad.net) == kind:
                right.add(number)
            elif _net_kind(pad.net):
                wrong.append((number, kind, pad))
        if {kind for _, kind, _ in wrong} == {"ground", "supply"}:
            exchanged.append((footprint, {n for n, _, _ in wrong},
                              [(kind, pad) for _, kind, pad in wrong]))
    findings = []
    for footprint, numbers, wrong_pads in exchanged:
        if numbers & right:
            continue  # the label belongs to another connector, where it is correct
        ref = footprint.reference
        findings.append(_finding(
            "14.21", "blocker", ref,
            f"The printed supply labels at {ref} are exchanged: "
            + ", ".join(f"the {kind} label is at pin {pad.number} ({pad.net})"
                        for kind, pad in wrong_pads)
            + ". Whoever wires by the labels reverses the supply.",
            f"Exchange the labels at {ref}.", refs=[ref], nets=[pad.net for _, pad in wrong_pads],
        ))
    return findings


def _copper_width(board: SavedBoard, pad: SavedPad) -> float:
    """The widest track that meets a pad, or infinity when a pour covers it."""
    if any(z.net == pad.net and point_in_polygon((pad.x, pad.y), outline)
           for z in board.zones for layer, outline in z.filled if pad.on_layer(layer)):
        return math.inf
    return max((s.width for s in board.segments if s.net == pad.net and pad.on_layer(s.layer)
                and any(pad.distance_to(p) == 0 for p in ((s.x1, s.y1), (s.x2, s.y2)))),
               default=0.0)


def check_coil_tracks(board: SavedBoard, ctx: BoardRuleContext) -> list[ReviewFinding]:
    """14.22: both ends of a power coil carry the same current, so neither end is a thin track."""
    findings = []
    for footprint in board.footprints:
        pads = [p for p in footprint.pads if p.number]
        if not re.match(r"^L\d", footprint.reference) or len(pads) != 2 or None in {
            pads[0].net, pads[1].net} or pads[0].net == pads[1].net:
            continue
        if min(min(p.width, p.height) for p in pads) < COIL_PAD_MIN_MM:
            continue
        (thin, pad), (wide, _other) = sorted(
            ((_copper_width(board, p), p) for p in pads), key=lambda item: item[0])
        if thin <= 0 or wide < COIL_RATIO * thin or thin > (
            COIL_NARROW_POUR_MM if math.isinf(wide) else COIL_NARROW_MM
        ):
            continue
        findings.append(_finding(
            "14.22", "style" if math.isinf(wide) else "warning", footprint.reference,
            f"{footprint.reference} is fed by {thin:g} mm track on {pad.net} and "
            + ("a pour" if math.isinf(wide) else f"{wide:g} mm track") + " at its other end. "
            "The same current flows through both ends; a net with an automatic name often "
            "misses the wide-track class.",
            f"Give {pad.net} the width of the other side.",
            refs=[footprint.reference], nets=[pad.net],
        ))
    return findings


MISTAKE_RULES = (check_unplated_hole_copper, check_mirrored_footprints, check_supply_labels,
                 check_coil_tracks)
