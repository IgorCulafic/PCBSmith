"""Draw the last few connections a router gave up on, around the copper it left behind.

On the motor trial board (2026-12-22) the router stopped with one plain signal open although
there was room on both sides. This module searches a path on the two outer layers for each
connection that is still open. Where a pin is fenced in, it lifts one neighbouring net, draws
the open connection and draws the neighbour again; if that fails, everything stays as it was
and the connection is named. KiCad's own check still decides.
"""

from __future__ import annotations

import heapq
import math
from collections.abc import Collection, Iterator, Mapping
from dataclasses import dataclass, field, replace

import numpy as np
import shapely
from numpy.typing import NDArray
from shapely.geometry import LineString, Point
from shapely.geometry.base import BaseGeometry

from pcbsmith.ground_stitching import keepouts
from pcbsmith.kicad.board import BoardLayout, BoardNetlist, TrackSegment, ViaSpec
from pcbsmith.track_widening import OUTER, board_region, foreign_copper, placed_pads

GRID_MM = 0.1
VIA_COST_MM = 4.0
FENCE_MM = 2.5  # nets this close to a fenced-in pin may be lifted
MOST_LIFTS = 12
SLACK_MM = 0.01  # covers what a straight step can cut off between two free grid points

Cell = tuple[int, int, int]  # layer, row, column
Spot = tuple[float, float]


@dataclass(frozen=True)
class FinishResult:
    layout: BoardLayout
    added_mm: dict[str, float] = field(default_factory=dict)
    still_open: tuple[str, ...] = ()
    redrawn: tuple[str, ...] = ()  # neighbours that got a new way


@dataclass(frozen=True)
class _Copper:
    layers: tuple[str, ...]
    shape: BaseGeometry


def _rounded(shape: BaseGeometry, radius: float) -> BaseGeometry:
    """The copper every pad of this size surely has; a round one has none in its corners."""
    return shape.buffer(-radius).buffer(radius)


def islands(layout: BoardLayout, netlist: BoardNetlist, net: str) -> list[list[_Copper]]:
    """The pieces of a net's copper that do not touch each other, largest first."""
    items = [_Copper(layers, _rounded(shape, min(pad.width_mm, pad.height_mm) / 2 - 0.001))
             for name, pad, layers, shape in placed_pads(layout, netlist) if name == net]
    items += [_Copper(OUTER, Point(v.x, v.y).buffer(v.size_mm / 2))
              for v in layout.vias if v.net_name == net]
    items += [_Copper((s.layer,), LineString([(s.x1, s.y1), (s.x2, s.y2)]).buffer(s.width_mm / 2))
              for s in layout.segments if s.net_name == net]
    groups: list[list[_Copper]] = []
    for item in items:
        touching = [g for g in groups if any(
            set(item.layers) & set(o.layers) and item.shape.distance(o.shape) < 1e-3 for o in g)]
        groups = [g for g in groups if g not in touching]
        groups.append([item, *(o for g in touching for o in g)])
    return sorted(groups, key=lambda g: (-len(g), g[0].shape.bounds))


class _Room:
    """Where the middle of a track, or a via, of one net may lie."""

    def __init__(self, layout: BoardLayout, netlist: BoardNetlist, net: str, *, width: float,
                 clearance: float, hole: float, edge: float, via: float, drill: float) -> None:
        region = board_region(layout)
        closed = shapely.union_all(keepouts(layout))
        foreign = [shapely.union_all([closed, foreign_copper(
            layout, netlist, layer, net, clearance_mm=clearance, hole_mm=hole)])
            for layer in OUTER]
        inside = region.buffer(-(edge + width / 2))
        self.track = [inside.difference(f.buffer(width / 2 + SLACK_MM)) for f in foreign]
        holes = [Point(v.x, v.y).buffer((v.drill_mm + drill) / 2 + 0.25) for v in layout.vias]
        own = []
        for name, pad, _, shape in placed_pads(layout, netlist):
            if pad.drill_mm > 0:
                holes.append(shape.centroid.buffer((pad.drill_mm + drill) / 2 + 0.25))
            elif name == net:
                own.append(shape.buffer(via / 2))  # solder would run into a hole in a pad
        self.via = region.buffer(-(edge + via / 2)).difference(shapely.union_all(
            [*(f.buffer(via / 2 + SLACK_MM) for f in foreign), *holes, *own]))
        x1, y1, x2, y2 = region.bounds
        self.xs = np.arange(math.floor(x1 / GRID_MM), math.ceil(x2 / GRID_MM) + 1) * GRID_MM
        self.ys = np.arange(math.floor(y1 / GRID_MM), math.ceil(y2 / GRID_MM) + 1) * GRID_MM
        self.free = [self.mask(t) for t in self.track]
        self.drillable = self.mask(self.via) & self.free[0] & self.free[1]
        self.slack = [t.buffer(1e-6) for t in self.track]
        for area in self.slack:
            shapely.prepare(area)

    def mask(self, area: BaseGeometry) -> NDArray[np.bool_]:
        shapely.prepare(area)
        gx, gy = np.meshgrid(self.xs, self.ys)
        return np.asarray(shapely.contains_xy(area, gx, gy), dtype=np.bool_)

    def cells(self, group: list[_Copper]) -> set[Cell]:
        found: set[Cell] = set()
        for k, layer in enumerate(OUTER):
            shapes = [c.shape for c in group if layer in c.layers]
            if shapes:
                hit = self.mask(shapely.union_all(shapes)) & self.free[k]
                found |= {(k, int(r), int(c)) for r, c in np.argwhere(hit)}
        return found

    def at(self, cell: Cell) -> Spot:
        return round(float(self.xs[cell[2]]), 4), round(float(self.ys[cell[1]]), 4)


def _search(room: _Room, start: set[Cell], goal: set[Cell]) -> list[Cell] | None:
    """Shortest path in millimetres; a change of layer costs ``VIA_COST_MM``."""
    if not start or not goal:
        return None
    rows, cols = np.array([g[1] for g in goal]), np.array([g[2] for g in goal])
    r1, r2, c1, c2 = rows.min(), rows.max(), cols.min(), cols.max()

    def guess(cell: Cell) -> float:
        dr = max(r1 - cell[1], cell[1] - r2, 0)
        dc = max(c1 - cell[2], cell[2] - c2, 0)
        return float(max(dr, dc) + (math.sqrt(2) - 1) * min(dr, dc)) * GRID_MM

    cost = {cell: 0.0 for cell in start}
    came: dict[Cell, Cell] = {}
    queue = [(guess(cell), cell) for cell in sorted(start)]
    heapq.heapify(queue)
    done: set[Cell] = set()
    height, width = room.free[0].shape
    while queue:
        _, cell = heapq.heappop(queue)
        if cell in done:
            continue
        done.add(cell)
        if cell in goal:
            path = [cell]
            while path[-1] in came:
                path.append(came[path[-1]])
            return path[::-1]
        for step, near in _around(cell):
            k, r, c = near
            if not (0 <= r < height and 0 <= c < width) or near in done:
                continue
            allowed = room.free[k][r, c] if k == cell[0] else room.drillable[r, c]
            if allowed and cost[cell] + step < cost.get(near, math.inf) - 1e-9:
                cost[near] = cost[cell] + step
                came[near] = cell
                heapq.heappush(queue, (cost[near] + guess(near), near))
    return None


def _around(cell: Cell) -> Iterator[tuple[float, Cell]]:
    k, r, c = cell
    for dr, dc in ((0, 1), (0, -1), (1, 0), (-1, 0), (1, 1), (1, -1), (-1, 1), (-1, -1)):
        yield GRID_MM * math.hypot(dr, dc), (k, r + dr, c + dc)
    yield VIA_COST_MM, (1 - k, r, c)


def _pulled(room: _Room, layer: int, spots: list[Spot]) -> list[Spot]:
    """The same way with the fewest corners: one slanted and one straight piece at a time."""
    result, i = [spots[0]], 0
    while i < len(spots) - 1:
        a = spots[i]
        for j in range(len(spots) - 1, i, -1):
            b = spots[j]
            dx, dy = b[0] - a[0], b[1] - a[1]
            slant = min(abs(dx), abs(dy))
            sx, sy = math.copysign(slant, dx), math.copysign(slant, dy)
            ways = [[a, (round(a[0] + sx, 4), round(a[1] + sy, 4)), b],
                    [a, (round(b[0] - sx, 4), round(b[1] - sy, 4)), b]]
            fits = next((w for w in ways if room.slack[layer].covers(LineString(w))), None)
            if fits or j == i + 1:
                result += [p for p in (fits or [a, b])[1:] if p != result[-1]]
                i = j
                break
    return result


def finish_connections(
    layout: BoardLayout,
    netlist: BoardNetlist,
    *,
    lift: bool = True,
    only: Collection[str] | None = None,
    width_mm: float,
    clearance_mm: float,
    hole_to_copper_mm: float,
    edge_mm: float,
    via_mm: float,
    drill_mm: float,
    poured: Collection[str] = (),
    widths: Mapping[str, float] | None = None,
) -> FinishResult:
    """Connect what is still open. Nets in ``poured`` are joined by their area and left alone."""
    added: dict[str, float] = {}
    failed: list[str] = []
    redrawn: list[str] = []
    todo = [n.name for n in netlist.nets if n.name not in poured and len(n.nodes) > 1
            and (only is None or n.name in only)
            and len(islands(layout, netlist, n.name)) > 1]

    def swapped(net: str, ends: BaseGeometry) -> tuple[FinishResult, str] | None:
        """Lift one neighbour, draw ``net``, draw the neighbour again."""
        length: dict[str, float] = {}
        for s in layout.segments:
            line = LineString([(s.x1, s.y1), (s.x2, s.y2)])
            if s.net_name != net and s.net_name not in poured and line.distance(ends) < FENCE_MM:
                length.setdefault(s.net_name, 0.0)
        for s in layout.segments:
            if s.net_name in length:
                length[s.net_name] += math.hypot(s.x2 - s.x1, s.y2 - s.y1)
        for other in sorted(length, key=lambda n: (length[n], n))[:MOST_LIFTS]:
            trial = replace(layout,
                            segments=tuple(s for s in layout.segments if s.net_name != other),
                            vias=tuple(v for v in layout.vias if v.net_name != other))
            gained: dict[str, float] = {}
            for name in (net, other):
                step = finish_connections(
                    trial, netlist, lift=False, only=(name,), width_mm=width_mm,
                    clearance_mm=clearance_mm, hole_to_copper_mm=hole_to_copper_mm,
                    edge_mm=edge_mm, via_mm=via_mm, drill_mm=drill_mm, widths=widths)
                if step.still_open:
                    break
                trial = step.layout
                gained |= step.added_mm
            else:
                return FinishResult(trial, gained), other
        return None

    for net in todo:
        width = (widths or {}).get(net, width_mm)
        while len(groups := islands(layout, netlist, net)) > 1:
            room = _Room(layout, netlist, net, width=width, clearance=clearance_mm,
                         hole=hole_to_copper_mm, edge=edge_mm, via=via_mm, drill=drill_mm)
            goal = {cell for g in groups[:-1] for cell in room.cells(g)}
            path = _search(room, room.cells(groups[-1]), goal)
            if path is None:
                # Either end may be the one that is fenced in.
                ends = shapely.union_all([c.shape for g in groups for c in g])
                exchange = swapped(net, ends) if lift else None
                if exchange is None:
                    failed.append(net)
                    break
                layout = exchange[0].layout
                added[net] = round(added.get(net, 0.0) + exchange[0].added_mm.get(net, 0.0), 2)
                redrawn.append(exchange[1])
                continue
            tracks: list[TrackSegment] = []
            vias: list[ViaSpec] = []
            run = [path[0]]
            for cell in [*path[1:], None]:
                if cell is not None and cell[0] == run[-1][0]:
                    run.append(cell)
                    continue
                spots = _pulled(room, run[0][0], [room.at(c) for c in run])
                tracks += [TrackSegment(*a, *b, OUTER[run[0][0]], net, width)
                           for a, b in zip(spots, spots[1:], strict=False)]
                if cell is not None:
                    vias.append(ViaSpec(*room.at(cell), net, via_mm, drill_mm))
                    run = [cell]
            layout = replace(layout, segments=(*layout.segments, *tracks),
                             vias=(*layout.vias, *vias))
            added[net] = round(added.get(net, 0.0) + sum(
                math.hypot(t.x2 - t.x1, t.y2 - t.y1) for t in tracks), 2)
    return FinishResult(layout, added, tuple(failed), tuple(redrawn))
