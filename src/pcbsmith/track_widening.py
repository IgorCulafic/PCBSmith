"""Give power tracks back their width after a router needed narrow ones to get through.

A router that must keep one width per net leaves connections open where a wide track
cannot pass between two chip pins. Routing those nets narrow finds the way; this module
then widens every piece as far as its surroundings allow and reports what stayed narrow.
KiCad's own check still decides whether the result is good.
"""

from __future__ import annotations

import math
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, replace

import numpy as np
import shapely
from shapely.geometry import LineString, Point, Polygon
from shapely.geometry.base import BaseGeometry

from pcbsmith.assisted_layout import local_to_board
from pcbsmith.kicad.board import (
    FOOTPRINT_LIBRARY,
    BoardLayout,
    BoardNetlist,
    TrackSegment,
    placement_rotation,
    placement_y,
)
from pcbsmith.kicad.library import PadSpec, rotate_offset

OUTER = ("F.Cu", "B.Cu")
PIECE_MM = 0.5
STEP_MM = 0.05


@dataclass(frozen=True)
class NarrowTrack:
    """Copper of one net and layer that could not reach the width asked for."""

    net_name: str
    layer: str
    asked_mm: float
    narrowest_mm: float
    length_mm: float


@dataclass(frozen=True)
class WideningResult:
    layout: BoardLayout
    narrow: tuple[NarrowTrack, ...]


def _lies_in(pad: PadSpec, other: PadSpec) -> bool:
    x, y = rotate_offset(pad.x_mm - other.x_mm, pad.y_mm - other.y_mm, -other.angle_deg % 360)
    return abs(x) <= other.width_mm / 2 and abs(y) <= other.height_mm / 2


def placed_pads(
    layout: BoardLayout, netlist: BoardNetlist
) -> Iterator[tuple[str, PadSpec, tuple[str, ...], Polygon]]:
    """Every pad with its net, its outer layers and its rectangle on the board."""
    nets = {(ref, pin): net.name for net in netlist.nets for ref, pin in net.nodes}
    for component, x_mm in layout.placements:
        ref = component.reference
        pose = (x_mm, placement_y(layout, ref), placement_rotation(layout, ref))
        back = ref in layout.part_flip
        pads = FOOTPRINT_LIBRARY[component.footprint].pads
        for pad in pads:
            if not pad.name and pad.drill_mm == 0 and any(
                _lies_in(pad, other) for other in pads if other.name
            ):
                continue  # An opening for solder paste on a heat pad is no copper of its own.
            half_w, half_h = pad.width_mm / 2, pad.height_mm / 2
            corners = [
                rotate_offset(x, y, pad.angle_deg)
                for x, y in ((-half_w, -half_h), (half_w, -half_h), (half_w, half_h),
                             (-half_w, half_h))
            ]
            shape = Polygon(
                [local_to_board((pad.x_mm + x, pad.y_mm + y), pose, back) for x, y in corners]
            )
            net = nets.get((ref, pad.name), "") if pad.name else ""
            layers = OUTER if pad.drill_mm > 0 else ("B.Cu" if back else "F.Cu",)
            yield net, pad, layers, shape


def _fixed_copper(
    layout: BoardLayout, netlist: BoardNetlist, *, clearance_mm: float, hole_mm: float
) -> dict[str, list[tuple[str, BaseGeometry]]]:
    """Pads, vias and holes per layer, grown by the gap tracks of other nets must keep."""
    found: dict[str, list[tuple[str, BaseGeometry]]] = {layer: [] for layer in OUTER}
    for net, pad, layers, shape in placed_pads(layout, netlist):
        gap = clearance_mm if pad.name else max(clearance_mm, hole_mm)
        for layer in layers:
            found[layer].append((net, shape.buffer(gap)))
    for via in layout.vias:
        for shapes in found.values():
            shapes.append((via.net_name, Point(via.x, via.y).buffer(
                max(via.size_mm / 2 + clearance_mm, via.drill_mm / 2 + hole_mm), quad_segs=32)))
    return found


def board_region(layout: BoardLayout) -> BaseGeometry:
    """The board material: outline minus cutouts."""
    outline = Polygon(layout.outline) if layout.outline else shapely.box(
        0, 0, layout.width_mm, layout.height_mm)
    holes = [Polygon(c.points) for c in layout.cutouts]
    return outline.difference(shapely.unary_union(holes)) if holes else outline


def foreign_copper(
    layout: BoardLayout,
    netlist: BoardNetlist,
    layer: str,
    net: str,
    *,
    clearance_mm: float,
    hole_mm: float,
) -> BaseGeometry:
    """Everything on one layer that copper of ``net`` must stay out of, gaps included."""
    fixed = _fixed_copper(layout, netlist, clearance_mm=clearance_mm, hole_mm=hole_mm)
    return shapely.union_all([
        *(g for n, g in fixed.get(layer, []) if n != net),
        *(LineString([(s.x1, s.y1), (s.x2, s.y2)]).buffer(s.width_mm / 2 + clearance_mm)
          for s in layout.segments if s.layer == layer and s.net_name != net)])


def widen_tracks(
    layout: BoardLayout,
    netlist: BoardNetlist,
    wanted: Mapping[str, float],
    *,
    clearance_mm: float,
    hole_to_copper_mm: float,
    edge_mm: float,
) -> WideningResult:
    """Widen the tracks of ``wanted`` nets towards their asked width; never narrow one."""
    rim = board_region(layout).boundary
    fixed = _fixed_copper(layout, netlist, clearance_mm=clearance_mm, hole_mm=hole_to_copper_mm)

    def asks(segment: TrackSegment) -> bool:
        return segment.width_mm + 1e-6 < wanted.get(segment.net_name, 0.0)

    result: list[TrackSegment] = [s for s in layout.segments if not asks(s)]
    narrow: list[NarrowTrack] = []
    for layer in sorted({s.layer for s in layout.segments if asks(s)}):
        pieces: list[TrackSegment] = []
        for s in layout.segments:
            if s.layer != layer or not asks(s):
                continue
            count = max(1, math.ceil(math.hypot(s.x2 - s.x1, s.y2 - s.y1) / PIECE_MM))
            xs, ys = np.linspace(s.x1, s.x2, count + 1), np.linspace(s.y1, s.y2, count + 1)
            pieces += [replace(s, x1=float(xs[i]), y1=float(ys[i]), x2=float(xs[i + 1]),
                               y2=float(ys[i + 1])) for i in range(count)]
        lines = np.array([LineString([(p.x1, p.y1), (p.x2, p.y2)]) for p in pieces])
        nets = np.array([p.net_name for p in pieces])
        width = np.array([p.width_mm for p in pieces])
        limit = np.minimum([wanted[n] for n in nets], 2 * (shapely.distance(lines, rim) - edge_mm))
        others = [*fixed.get(layer, []), *(
            (s.net_name, LineString([(s.x1, s.y1), (s.x2, s.y2)]).buffer(
                s.width_mm / 2 + clearance_mm, quad_segs=32))
            for s in result if s.layer == layer)]
        for net in set(nets):
            foreign = shapely.union_all([g for n, g in others if n != net])
            mine = nets == net
            if not foreign.is_empty:
                limit[mine] = np.minimum(limit[mine], 2 * shapely.distance(lines[mine], foreign))
        limit = np.floor(limit / STEP_MM + 1e-6) * STEP_MM
        # Between two nets that both want to grow, the gap is shared step by step.
        apart = shapely.distance(lines[:, None], lines[None, :]) - clearance_mm
        apart[nets[:, None] == nets[None, :]] = np.inf
        growing = True
        while growing:
            growing = False
            for index in range(len(pieces)):
                wider = min(math.floor(width[index] / STEP_MM + 1 + 1e-6) * STEP_MM, limit[index])
                if wider > width[index] + 1e-9 and np.all(
                    (wider + width) / 2 <= apart[index] + 1e-9
                ):
                    width[index] = wider
                    growing = True
        for piece, value in zip(pieces, width, strict=True):
            value = round(float(value), 4)
            last = result[-1] if result else None
            if (
                last is not None and (last.x2, last.y2) == (piece.x1, piece.y1)
                and last.width_mm == value and last.net_name == piece.net_name
                and last.layer == layer and _straight(last, piece)
            ):
                result[-1] = replace(last, x2=piece.x2, y2=piece.y2)
            else:
                result.append(replace(piece, width_mm=value))
        for net in sorted(set(nets)):
            left = [(float(w), math.hypot(p.x2 - p.x1, p.y2 - p.y1))
                    for p, w in zip(pieces, width, strict=True)
                    if p.net_name == net and w + 1e-6 < wanted[net]]
            if left:
                narrow.append(NarrowTrack(str(net), layer, wanted[net], round(min(left)[0], 3),
                                          round(sum(length for _, length in left), 2)))
    return WideningResult(replace(layout, segments=tuple(result)), tuple(narrow))


def _straight(one: TrackSegment, two: TrackSegment) -> bool:
    ax, ay, bx, by = one.x2 - one.x1, one.y2 - one.y1, two.x2 - two.x1, two.y2 - two.y1
    return abs(ax * by - ay * bx) < 1e-6 and ax * bx + ay * by > 0
