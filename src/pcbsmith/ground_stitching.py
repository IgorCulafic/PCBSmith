"""Tie the ground areas of both board sides together with vias.

Tracks cut a ground area into pockets. KiCad silently leaves a pocket empty when no
ground pad lies in it, and no check reports the missing copper: it was only visible in
the pictures of the trial boards (2026-12-22). A via in each pocket keeps it filled, and
vias at regular distance give every signal a short way back on the other side.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace

import numpy as np
import shapely
from shapely.geometry import Point, Polygon
from shapely.geometry.base import BaseGeometry

from pcbsmith.assisted_layout import local_to_board
from pcbsmith.kicad.board import (
    FOOTPRINT_LIBRARY,
    BoardLayout,
    BoardNetlist,
    ViaSpec,
    placement_rotation,
    placement_y,
)
from pcbsmith.kicad.library import rotate_offset
from pcbsmith.track_widening import board_region, foreign_copper

GRID_MM = 0.25


@dataclass(frozen=True)
class StitchingResult:
    layout: BoardLayout
    added: int
    # Pockets of at least ``pocket_mm2`` that no via can reach: (layer, x, y, area).
    unreached: tuple[tuple[str, float, float, float], ...]


def keepouts(layout: BoardLayout) -> list[BaseGeometry]:
    areas: list[BaseGeometry] = []
    for component, x_mm in layout.placements:
        ref = component.reference
        pose = (x_mm, placement_y(layout, ref), placement_rotation(layout, ref))
        for area in FOOTPRINT_LIBRARY[component.footprint].keepouts:
            areas.append(Polygon(
                [local_to_board(p, pose, ref in layout.part_flip) for p in area.polygon]))
    return areas


def stitch_ground(
    layout: BoardLayout,
    netlist: BoardNetlist,
    net: str,
    *,
    via_mm: float,
    drill_mm: float,
    clearance_mm: float,
    pour_gap_mm: float,
    hole_to_copper_mm: float,
    edge_mm: float,
    layers: Sequence[str] = ("F.Cu", "B.Cu"),
    distance_mm: float = 12.0,
    pocket_mm2: float = 4.0,
) -> StitchingResult:
    """Add vias of ``net``; ``layers`` are the outer sides where it is poured."""
    region = board_region(layout)
    # One hundredth of a millimetre covers the sampling of round shapes.
    radius = via_mm / 2 + 0.01
    blocked: list[BaseGeometry] = keepouts(layout)
    pockets: list[tuple[str, Polygon]] = []
    grounded: list[Point] = [Point(v.x, v.y) for v in layout.vias if v.net_name == net]
    drills: list[BaseGeometry] = [Point(v.x, v.y).buffer(v.drill_mm / 2) for v in layout.vias]
    nets = {(ref, pin): n.name for n in netlist.nets for ref, pin in n.nodes}
    for component, x_mm in layout.placements:
        ref = component.reference
        pose = (x_mm, placement_y(layout, ref), placement_rotation(layout, ref))
        for pad in FOOTPRINT_LIBRARY[component.footprint].pads:
            at = Point(local_to_board((pad.x_mm, pad.y_mm), pose, ref in layout.part_flip))
            if pad.drill_mm > 0:
                drills.append(at.buffer(pad.drill_mm / 2))
                if pad.name and nets.get((ref, pad.name)) == net:
                    grounded.append(at)
    for layer in ("F.Cu", "B.Cu"):
        copper = foreign_copper(layout, netlist, layer, net, clearance_mm=clearance_mm,
                                hole_mm=hole_to_copper_mm)
        # A via in a pad would drink the solder, so ground pads are avoided as well.
        blocked += [copper.buffer(radius), *(
            g.buffer(radius) for g in _own_pads(layout, nets, net, layer))]
        if layer in layers:
            wide = foreign_copper(layout, netlist, layer, net, clearance_mm=pour_gap_mm,
                                  hole_mm=max(hole_to_copper_mm, pour_gap_mm))
            poured = region.buffer(-edge_mm).difference(
                shapely.unary_union([wide, *keepouts(layout)])).buffer(-0.1).buffer(0.1)
            pockets += [(layer, p) for p in shapely.get_parts(poured) if p.area >= pocket_mm2]
    # Drilled holes need a web of board material between them.
    blocked += [d.buffer(drill_mm / 2 + 0.25) for d in drills]
    allowed = region.buffer(-(edge_mm + radius)).difference(shapely.unary_union(blocked))
    x1, y1, x2, y2 = region.bounds
    gx, gy = np.meshgrid(np.arange(x1, x2, GRID_MM), np.arange(y1, y2, GRID_MM))
    spots = shapely.points(np.round(gx.ravel(), 3), np.round(gy.ravel(), 3))
    spots = spots[shapely.contains_properly(allowed, spots)]
    room = shapely.distance(spots, allowed.boundary) if len(spots) else np.zeros(0)
    added: list[Point] = []

    def far_enough(candidates: np.ndarray) -> np.ndarray:
        if not added:
            return np.ones(len(candidates), dtype=bool)
        return np.asarray(
            shapely.distance(candidates, shapely.MultiPoint(added)) > drill_mm + 0.25)

    unreached = []
    for layer, pocket in sorted(pockets, key=lambda p: (-p[1].area, p[0])):
        if any(pocket.contains(p) for p in (*grounded, *added)):
            continue
        inside = shapely.contains_properly(pocket, spots) & far_enough(spots)
        if not inside.any():
            c = pocket.representative_point()
            unreached.append((layer, round(c.x, 2), round(c.y, 2), round(pocket.area, 1)))
            continue
        # Prefer the roomiest spot; distance to the middle decides between equals.
        score = np.minimum(room, 1.0) - 0.01 * shapely.distance(spots, pocket.centroid)
        added.append(spots[int(np.argmax(np.where(inside, score, -np.inf)))])
    # Then fill the rest: always at the spot farthest from any ground via so far.
    while len(spots):
        have = [*grounded, *added]
        apart = shapely.distance(spots, shapely.MultiPoint(have)) if have else np.full(
            len(spots), np.inf)
        roomy = room >= 0.3
        if not roomy.any():
            break
        index = int(np.argmax(np.where(roomy, apart, -1.0)))
        if apart[index] < distance_mm:
            break
        added.append(spots[index])
    vias = tuple(ViaSpec(p.x, p.y, net, via_mm, drill_mm) for p in added)
    return StitchingResult(replace(layout, vias=(*layout.vias, *vias)), len(vias),
                           tuple(unreached))


def heat_pad_vias(
    layout: BoardLayout,
    netlist: BoardNetlist,
    net: str,
    *,
    via_mm: float,
    drill_mm: float,
    clearance_mm: float,
    hole_to_copper_mm: float,
    pitch_mm: float = 1.2,
    least_side_mm: float = 1.5,
) -> tuple[BoardLayout, dict[str, int]]:
    """Join the heat pads of chips to the ground copper of the other layers.

    Returns the layout and the number of vias per pad; 0 means the pad stayed without.
    A hole above 0.3 mm would drain the solder, so such boards get none.
    """
    nets = {(ref, pin): n.name for n in netlist.nets for ref, pin in n.nodes}
    foreign = [foreign_copper(layout, netlist, layer, net, clearance_mm=clearance_mm,
                              hole_mm=hole_to_copper_mm).buffer(via_mm / 2 + 0.01)
               for layer in ("F.Cu", "B.Cu")]
    web = [Point(v.x, v.y).buffer((v.drill_mm + drill_mm) / 2 + 0.25) for v in layout.vias]
    blocked = shapely.unary_union([*foreign, *web, *keepouts(layout)])
    added: list[ViaSpec] = []
    count: dict[str, int] = {}
    for component, x_mm in layout.placements:
        ref = component.reference
        back = ref in layout.part_flip
        pose = (x_mm, placement_y(layout, ref), placement_rotation(layout, ref))
        pads = [p for p in FOOTPRINT_LIBRARY[component.footprint].pads if p.name]
        if len({p.name for p in pads}) <= 6:
            continue
        largest = max(pads, key=lambda p: p.width_mm * p.height_mm)
        if (
            largest.drill_mm > 0
            or min(largest.width_mm, largest.height_mm) < least_side_mm
            or nets.get((ref, largest.name)) != net
            or any(p.drill_mm > 0 and p.name == largest.name for p in pads)
        ):
            continue
        room = (largest.width_mm - via_mm, largest.height_mm - via_mm)
        steps = [int(r / pitch_mm + 1e-6) for r in room]
        places = [
            Point(local_to_board((largest.x_mm + dx, largest.y_mm + dy), pose, back))
            for i in range(steps[0] + 1) for j in range(steps[1] + 1)
            for dx, dy in [rotate_offset((i - steps[0] / 2) * pitch_mm,
                                         (j - steps[1] / 2) * pitch_mm, largest.angle_deg)]
        ] if min(room) >= 0 and drill_mm <= 0.3 + 1e-9 else []
        free = [p for p in places if not blocked.intersects(p)]
        added += [ViaSpec(round(p.x, 4), round(p.y, 4), net, via_mm, drill_mm) for p in free]
        count[f"{ref}.{largest.name}"] = len(free)
    return replace(layout, vias=(*layout.vias, *added)), count


def _own_pads(
    layout: BoardLayout, nets: dict[tuple[str, str], str], net: str, layer: str
) -> list[BaseGeometry]:
    found: list[BaseGeometry] = []
    for component, x_mm in layout.placements:
        ref = component.reference
        back = ref in layout.part_flip
        pose = (x_mm, placement_y(layout, ref), placement_rotation(layout, ref))
        for pad in FOOTPRINT_LIBRARY[component.footprint].pads:
            if nets.get((ref, pad.name)) != net or layer != ("B.Cu" if back else "F.Cu"):
                continue
            half = max(pad.width_mm, pad.height_mm) / 2
            at = Point(local_to_board((pad.x_mm, pad.y_mm), pose, back))
            found.append(at.buffer(half))
    return found
