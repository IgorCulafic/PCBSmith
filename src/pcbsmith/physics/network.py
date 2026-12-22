"""DC voltage drop and current in one net's real copper.

Tracks are exact resistors between their contact points, plated barrels join layers and
filled pours are a grid of squares, so thermal spokes and necks appear by themselves.
Pads are treated as equipotential: their copper is short and wide.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import partial

import numpy as np
from numpy.typing import NDArray

from pcbsmith.kicad.saved_board import (
    Point,
    SavedBoard,
    SavedPad,
    SavedSegment,
    net_name,
    point_segment_distance,
)
from pcbsmith.physics.graph import Graph, Solver
from pcbsmith.physics.raster import Frame, coverage, pad_box, pad_test

COPPER_OHM_M_20C = 1.724e-8
COPPER_TEMPCO = 0.00393
TOUCH_MM = 1e-3

PadKey = tuple[str, str]  # reference, pad number


def copper_resistivity(temperature_c: float) -> float:
    return COPPER_OHM_M_20C * (1 + COPPER_TEMPCO * (temperature_c - 20.0))


@dataclass(frozen=True)
class TrackFlow:
    segment: SavedSegment
    current_a: float  # largest current anywhere along the track
    power_w: float


@dataclass(frozen=True)
class ViaFlow:
    x: float
    y: float
    drill: float
    current_a: float


@dataclass(frozen=True)
class NetFlow:
    net: str
    drop_v: dict[PadKey, float]  # below the source pad, for every connected pad
    unreached: tuple[PadKey, ...]  # loads with no copper path from the source
    tracks: tuple[TrackFlow, ...]
    vias: tuple[ViaFlow, ...]
    loss_w: float
    pour_heat: tuple[tuple[str, float, float, float], ...]  # layer, x, y, watts


class _Nodes:
    def __init__(self) -> None:
        self.parent: list[int] = []

    def new(self) -> int:
        self.parent.append(len(self.parent))
        return len(self.parent) - 1

    def find(self, a: int) -> int:
        while self.parent[a] != a:
            self.parent[a] = self.parent[self.parent[a]]
            a = self.parent[a]
        return a

    def join(self, a: int, b: int) -> None:
        self.parent[self.find(a)] = self.find(b)


def _along(s: SavedSegment, point: Point) -> float:
    """Position 0..1 on the track nearest to a point."""
    dx, dy = s.x2 - s.x1, s.y2 - s.y1
    t = ((point[0] - s.x1) * dx + (point[1] - s.y1) * dy) / (dx * dx + dy * dy)
    return min(1.0, max(0.0, t))


def _at(s: SavedSegment, t: float) -> Point:
    return s.x1 + t * (s.x2 - s.x1), s.y1 + t * (s.y2 - s.y1)


def _from_track(s: SavedSegment, point: Point) -> float:
    return point_segment_distance(point, (s.x1, s.y1), (s.x2, s.y2))


def _closest(s: SavedSegment, distance: Callable[[Point], float]) -> float:
    """Where the track comes nearest to a convex shape."""
    low, high = 0.0, 1.0
    for _ in range(40):
        a, b = low + (high - low) / 3, high - (high - low) / 3
        if distance(_at(s, a)) <= distance(_at(s, b)):
            high = b
        else:
            low = a
    return (low + high) / 2


def _pad_contacts(s: SavedSegment, pad: SavedPad) -> list[float]:
    """Where the track enters the pad's copper; both ends when it lies across the pad."""
    if point_segment_distance((pad.x, pad.y), (s.x1, s.y1), (s.x2, s.y2)) > (
        math.hypot(pad.width, pad.height) + s.width) / 2:
        return []
    inside = [t for t, end in ((0.0, (s.x1, s.y1)), (1.0, (s.x2, s.y2)))
              if pad.distance_to(end) <= TOUCH_MM]
    if inside:
        return inside
    t = _closest(s, pad.distance_to)
    return [t] if pad.distance_to(_at(s, t)) <= s.width / 2 + TOUCH_MM else []


def _boxes_touch(a: SavedSegment, b: SavedSegment) -> bool:
    reach = (a.width + b.width) / 2
    return (
        min(a.x1, a.x2) <= max(b.x1, b.x2) + reach and min(b.x1, b.x2) <= max(a.x1, a.x2) + reach
        and min(a.y1, a.y2) <= max(b.y1, b.y2) + reach
        and min(b.y1, b.y2) <= max(a.y1, a.y2) + reach
    )


def _drops(
    a: NDArray[np.int64], b: NDArray[np.int64], g: NDArray[np.float64],
    demand: NDArray[np.float64], ground: int, reached: NDArray[np.bool_],
) -> NDArray[np.float64]:
    """Voltage below the source node, which is the zero reference."""
    result = np.zeros(len(demand))
    free = reached.copy()
    free[ground] = False
    if not free.any() or not demand[free].any():
        return result
    ids = np.cumsum(free) - 1
    inner = free[a] & free[b]
    leak = np.zeros(len(demand))
    for near, far in ((a, b), (b, a)):
        touching = free[near] & (far == ground)
        np.add.at(leak, near[touching], g[touching])
    graph = Graph(ids[a[inner]], ids[b[inner]], g[inner], leak[free])
    result[free], _ = Solver(graph).solve(demand[free], tolerance=1e-8)
    return result


def solve_net(
    board: SavedBoard,
    net: str,
    source: PadKey,
    loads_a: Mapping[PadKey, float],
    *,
    copper_thickness_mm: Mapping[str, float],
    layer_gap_mm: float = 1.6,
    plating_mm: float = 0.02,
    temperature_c: float = 20.0,
    pour_cell_mm: float = 0.4,
) -> NetFlow:
    """Spread ``loads_a`` (positive leaves the copper at that pad) from the source pad."""
    pads = [p for p in board.pads() if net_name(p.net) == net and p.kind != "np_thru_hole"]
    if not any((p.reference, p.number) == source for p in pads):
        raise ValueError(f"Source {source} is not on {net}")
    absent = set(loads_a) - {(p.reference, p.number) for p in pads}
    if absent:
        raise ValueError(f"Loads are not on {net}: {sorted(absent)}")
    if any(not math.isfinite(v) for v in loads_a.values()):
        raise ValueError("Load currents must be finite")
    rho = copper_resistivity(temperature_c)
    nodes = _Nodes()
    edges: list[tuple[int, int, float]] = []
    pad_nodes = [nodes.new() for _ in pads]
    by_key: dict[PadKey, int] = {}
    for pad, node in zip(pads, pad_nodes, strict=True):
        key = (pad.reference, pad.number)
        if key in by_key:  # one pin drawn as several pads is one terminal of the part
            nodes.join(node, by_key[key])
        by_key.setdefault(key, node)
    vias = [v for v in board.vias if net_name(v.net) == net]
    via_nodes = [{name: nodes.new() for name in board.copper_layers} for _ in vias]
    via_edges: list[tuple[int, list[int]]] = []
    gaps = max(1, len(board.copper_layers) - 1)
    for index, (via, layered) in enumerate(zip(vias, via_nodes, strict=True)):
        chain = [layered[name] for name in board.copper_layers]
        area = math.pi * max(via.drill, 0.05) * plating_mm * 1e-6
        conductance = area / (rho * layer_gap_mm * 1e-3 / gaps)
        mine = []
        for a, b in zip(chain, chain[1:], strict=False) if conductance > 0 else ():
            mine.append(len(edges))
            edges.append((a, b, conductance))
        via_edges.append((index, mine))
    tracks = [s for s in board.segments if net_name(s.net) == net and s.length > 0]
    track_edges: list[tuple[SavedSegment, list[int]]] = []
    ends: list[tuple[str, Point, int]] = []
    contacts: list[list[tuple[float, int]]] = []
    for s in tracks:
        a, b = nodes.new(), nodes.new()
        contacts.append([(0.0, a), (1.0, b)])
        ends += [(s.layer, (s.x1, s.y1), a), (s.layer, (s.x2, s.y2), b)]

    for index, (s, taps) in enumerate(zip(tracks, contacts, strict=True)):
        start, stop = (s.x1, s.y1), (s.x2, s.y2)
        own = {taps[0][1], taps[1][1]}
        joined: set[int] = set()
        for layer, point, node in ends:
            if layer == s.layer and node not in own and (
                point_segment_distance(point, start, stop) <= s.width / 2 + TOUCH_MM
            ):
                taps.append((_along(s, point), node))
                joined.add(node)
        for via, layered in zip(vias, via_nodes, strict=True):
            if point_segment_distance((via.x, via.y), start, stop) <= (
                (via.size + s.width) / 2 + TOUCH_MM
            ):
                taps.append((_along(s, (via.x, via.y)), layered[s.layer]))
        for pad, node in zip(pads, pad_nodes, strict=True):
            if pad.on_layer(s.layer):
                taps += [(t, node) for t in _pad_contacts(s, pad)]
        for other, theirs in zip(tracks[:index], contacts, strict=False):
            # Tracks that touch or cross away from their ends.
            if other.layer != s.layer or not _boxes_touch(s, other):
                continue
            if joined & {theirs[0][1], theirs[1][1]} or any(
                other.distance_to(end) <= TOUCH_MM for end in (start, stop)
            ):
                continue
            t = _closest(s, partial(_from_track, other))
            at = _at(s, t)
            if other.distance_to(at) <= s.width / 2 + TOUCH_MM:
                joint = nodes.new()
                taps.append((t, joint))
                theirs.append((_along(other, at), joint))
    for pad, node in zip(pads, pad_nodes, strict=True):
        for via, layered in zip(vias, via_nodes, strict=True):
            if pad.distance_to((via.x, via.y)) <= via.size / 2:
                for name in board.copper_layers:
                    if pad.on_layer(name):
                        nodes.join(node, layered[name])
    for s, taps in zip(tracks, contacts, strict=True):
        taps.sort()
        thickness = copper_thickness_mm[s.layer]
        mine = []
        for (t0, a), (t1, b) in zip(taps, taps[1:], strict=False):
            length = (t1 - t0) * s.length
            if length < TOUCH_MM:
                nodes.join(a, b)
                continue
            mine.append(len(edges))
            edges.append((a, b, s.width * thickness * 1e-3 / (rho * length)))
        track_edges.append((s, mine))
    pour_edges: list[tuple[int, str, float, float]] = []
    for name in board.copper_layers:
        fills = [
            poly for z in board.all_zones() if net_name(z.net) == net
            for layer, poly in z.filled if layer == name
        ]
        if fills:
            _add_pour(board, name, fills, pour_cell_mm, copper_thickness_mm[name] * 1e-3 / rho,
                      nodes, edges, pour_edges, pads, pad_nodes,
                      [((v.x, v.y), layered[name], v.size / 2) for v, layered
                       in zip(vias, via_nodes, strict=True)],
                      [(p, n) for layer, p, n in ends if layer == name])
    roots = np.array([nodes.find(i) for i in range(len(nodes.parent))])
    unique, compact = np.unique(roots, return_inverse=True)
    count = len(unique)
    ea = compact[np.array([e[0] for e in edges], dtype=np.int64)] if edges else np.zeros(0, int)
    eb = compact[np.array([e[1] for e in edges], dtype=np.int64)] if edges else np.zeros(0, int)
    eg = np.array([e[2] for e in edges])
    ground = int(compact[by_key[source]])
    reached = _reachable(count, ea, eb, ground)
    unreached = tuple(sorted(k for k in loads_a if not reached[compact[by_key[k]]]))
    demand = np.zeros(count)
    for key, amps in loads_a.items():
        if key not in unreached:
            demand[compact[by_key[key]]] += amps
    drop = _drops(ea, eb, eg, demand, ground, reached)
    flow = np.abs(eg * (drop[ea] - drop[eb]))
    heat = eg * (drop[ea] - drop[eb]) ** 2
    return NetFlow(
        net=net,
        drop_v={k: float(drop[compact[n]]) for k, n in sorted(by_key.items())
                if reached[compact[n]]},
        unreached=unreached,
        tracks=tuple(
            TrackFlow(s, float(flow[mine].max()) if mine else 0.0, float(heat[mine].sum()))
            for s, mine in track_edges
        ),
        vias=tuple(
            ViaFlow(vias[i].x, vias[i].y, vias[i].drill, float(flow[mine].max()) if mine else 0.0)
            for i, mine in via_edges
        ),
        loss_w=float(heat.sum()),
        pour_heat=tuple(
            (name, x, y, float(heat[i])) for i, name, x, y in pour_edges if heat[i] > 0
        ),
    )


def _reachable(count: int, a: NDArray[np.int64], b: NDArray[np.int64], start: int
               ) -> NDArray[np.bool_]:
    label = np.zeros(count, dtype=bool)
    label[start] = True
    while True:
        spread = label[a] | label[b]
        before = int(label.sum())
        label[a[spread]] = True
        label[b[spread]] = True
        if int(label.sum()) == before:
            return label


def _add_pour(
    board: SavedBoard, layer: str, fills: list[tuple[Point, ...]], cell: float, sheet: float,
    nodes: _Nodes, edges: list[tuple[int, int, float]],
    pour_edges: list[tuple[int, str, float, float]],
    pads: list[SavedPad], pad_nodes: list[int],
    vias: list[tuple[Point, int, float]], ends: list[tuple[Point, int]],
) -> None:
    frame = Frame.around(board, cell)
    share = coverage(frame, (), fills)
    ids = np.full(share.shape, -1, dtype=np.int64)
    filled = share > 0.2
    first = len(nodes.parent)
    total = int(filled.sum())
    nodes.parent.extend(range(first, first + total))
    ids[filled] = np.arange(first, first + total)
    for axis in (0, 1):
        a = ids[:-1] if axis == 0 else ids[:, :-1]
        b = ids[1:] if axis == 0 else ids[:, 1:]
        ca = share[:-1] if axis == 0 else share[:, :-1]
        cb = share[1:] if axis == 0 else share[:, 1:]
        both = (a >= 0) & (b >= 0)
        rows, columns = np.nonzero(both)
        conductance = sheet * 2 * ca[both] * cb[both] / (ca[both] + cb[both])
        for i, j, g, r, c in zip(a[both].tolist(), b[both].tolist(), conductance.tolist(),
                                 rows.tolist(), columns.tolist(), strict=True):
            pour_edges.append((len(edges), layer, frame.x0 + (c + 0.5) * cell,
                               frame.y0 + (r + 0.5) * cell))
            edges.append((i, j, g))
    for pad, node in zip(pads, pad_nodes, strict=True):
        if not pad.on_layer(layer):
            continue
        rows_, columns_ = frame.window(pad_box(pad))
        hit = pad_test(pad)(*frame.centres(rows_, columns_)) & (ids[rows_, columns_] >= 0)
        for i in ids[rows_, columns_][hit].tolist():
            nodes.join(i, node)
    for (x, y), node, _radius in vias:
        i = int(ids[frame.cell_of((x, y))])
        if i >= 0:
            nodes.join(i, node)
    for point, node in ends:
        i = int(ids[frame.cell_of(point)])
        if i >= 0:
            nodes.join(i, node)
