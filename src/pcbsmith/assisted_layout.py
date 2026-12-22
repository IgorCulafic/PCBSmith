"""Place small parts beside the pins they serve, and put labels where they can be read.

The author fixes the parts whose position carries meaning (plugs, buttons, lights,
the main chips) and names, for each remaining part, the pin it belongs to. This
module finds the free spot with the shortest connections. It is deterministic and
only proposes: KiCad's own checks and a look at the pictures still decide.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field

import numpy as np
import shapely
from numpy.typing import NDArray
from shapely.geometry import MultiPoint, Polygon, box
from shapely.geometry.base import BaseGeometry

from pcbsmith.kicad.library import FootprintSpec, rotate_offset

Point = tuple[float, float]
Pose = tuple[float, float, float]
Floats = NDArray[np.float64]

# How much a millimetre of connection counts. Ground is reached through the ground area.
GROUND_WEIGHT = 0.05
SUPPLY_WEIGHT = 0.4
NEAR_WEIGHT = 6.0
# Every pin of a chip needs a way out: a short lane in front of it, long enough for a
# via with its gaps. Covering the lane of a foreign pin costs as much as half a
# millimetre of extra distance, so one pin gives way to a close capacitor, four do not.
LANE_MM = 1.2
LANE_WEIGHT = 3.0
LANE_MIN_PADS = 6


@dataclass(frozen=True)
class LayoutPart:
    """One part: geometry, nets by pad name, and either a pose or the pins it serves."""

    reference: str
    spec: FootprintSpec
    nets: Mapping[str, str | None]
    back: bool = False
    pose: Pose | None = None
    # (own pad, other reference, other pad): these pads belong close together.
    near: tuple[tuple[str, str, str], ...] = ()
    gap_mm: float = 0.2
    rotations: tuple[float, ...] = (0.0, 90.0, 180.0, 270.0)
    # Room kept free in front of this chip's pins; wide tracks need more of it.
    lane_mm: float = LANE_MM


@dataclass(frozen=True)
class PlacementResult:
    poses: dict[str, Pose]
    # Distance between the pads that belong together, for every ``near`` wish.
    near_mm: dict[str, float] = field(default_factory=dict)


def local_to_board(local: Point, pose: Pose, back: bool) -> Point:
    """KiCad convention: a back-side part turns the other way and is mirrored in x."""
    if back:
        dx, dy = rotate_offset(local[0], local[1], (360.0 - pose[2]) % 360.0)
        dx = -dx
    else:
        dx, dy = rotate_offset(local[0], local[1], pose[2])
    return (pose[0] + dx, pose[1] + dy)


def board_to_local(point: Point, pose: Pose, back: bool) -> Point:
    dx, dy = point[0] - pose[0], point[1] - pose[1]
    if back:
        return rotate_offset(-dx, dy, pose[2] % 360.0)
    return rotate_offset(dx, dy, (360.0 - pose[2]) % 360.0)


def outline_of(part: LayoutPart, pose: Pose) -> Polygon:
    """The room the part needs: its courtyard, or its body with a small margin."""
    hull = part.spec.courtyard_hull
    if hull is None:
        x1, y1, x2, y2 = part.spec.fab_rect
        hull = ((x1 - 0.25, y1 - 0.25), (x2 + 0.25, y1 - 0.25), (x2 + 0.25, y2 + 0.25),
                (x1 - 0.25, y2 + 0.25))
    return Polygon([local_to_board(p, pose, part.back) for p in hull])


def pad_points(part: LayoutPart, pose: Pose) -> list[tuple[str, Point]]:
    return [(p.name, local_to_board((p.x_mm, p.y_mm), pose, part.back))
            for p in part.spec.pads if p.name]


def _through_hole(part: LayoutPart) -> bool:
    return any(p.drill_mm > 0 for p in part.spec.pads)


def escape_lanes(part: LayoutPart, pose: Pose) -> list[tuple[str, Polygon]]:
    """The strip in front of every outer surface pad of a chip, with the pad's net."""
    pads = [p for p in part.spec.pads if p.name and p.drill_mm == 0]
    if len({p.name for p in pads}) < LANE_MIN_PADS:
        return []
    boxes = []
    for p in pads:
        corners = [rotate_offset(x, y, p.angle_deg) for x, y in _corners(
            (-p.width_mm / 2, -p.height_mm / 2, p.width_mm / 2, p.height_mm / 2))]
        boxes.append((min(p.x_mm + c[0] for c in corners), min(p.y_mm + c[1] for c in corners),
                      max(p.x_mm + c[0] for c in corners), max(p.y_mm + c[1] for c in corners)))
    left, top = min(b[0] for b in boxes), min(b[1] for b in boxes)
    right, bottom = max(b[2] for b in boxes), max(b[3] for b in boxes)
    lanes, reach = [], part.lane_mm
    for p, (x1, y1, x2, y2) in zip(pads, boxes, strict=True):
        net = part.nets.get(p.name)
        if not net or _is_ground(net):
            continue
        # A pin leaves through the side it touches; corner pins along their long axis.
        sides = {"left": x1 - left, "right": right - x2, "top": y1 - top, "bottom": bottom - y2}
        flat = x2 - x1 >= y2 - y1
        side = min(sides, key=lambda k: (round(sides[k], 2), (k in {"left", "right"}) != flat))
        if sides[side] > 0.3:
            continue
        lane = {"left": (x1 - reach, y1, x1, y2), "right": (x2, y1, x2 + reach, y2),
                "top": (x1, y1 - reach, x2, y1), "bottom": (x1, y2, x2, y2 + reach)}[side]
        lanes.append((net, Polygon([local_to_board(c, pose, part.back)
                                    for c in _corners(lane)])))
    return lanes


@dataclass(frozen=True)
class TurnAdvice:
    reference: str
    rotation: float
    now_mm: float
    then_mm: float


def turn_advice(
    parts: Sequence[LayoutPart],
    poses: Mapping[str, Pose],
    widths: Mapping[str, float],
    *,
    least_gain: float = 0.2,
) -> tuple[TurnAdvice, ...]:
    """Chips that look away from what they talk to: another angle shortens their tracks.

    Only connections to parts that do not follow the chip count (plugs and other chips),
    wide tracks more than narrow ones. Found on the motor trial board (2026-12-22): both
    motor outputs left on the side away from the motor plugs, and no router could help.
    """
    big = [p for p in parts if len({q.name for q in p.spec.pads if q.name}) >= LANE_MIN_PADS
           or (p.pose is not None and _through_hole(p))]
    advice = []
    for chip in big:
        if _through_hole(chip) or len({q.name for q in chip.spec.pads if q.name}) < LANE_MIN_PADS:
            continue
        targets: dict[str, list[Point]] = {}
        for other in big:
            if other is not chip:
                for name, at in pad_points(other, poses[other.reference]):
                    net = other.nets.get(name)
                    if net and not _is_ground(net):
                        targets.setdefault(net, []).append(at)
        x, y, now = poses[chip.reference]

        def length(turn: float, chip: LayoutPart = chip, x: float = x, y: float = y,
                   targets: dict[str, list[Point]] = targets) -> float:
            best: dict[str, float] = {}
            for name, at in pad_points(chip, (x, y, turn)):
                net = chip.nets.get(name) or ""
                for goal in targets.get(net, ()):
                    best[net] = min(best.get(net, math.inf), math.dist(at, goal))
            return sum(d * widths.get(net, 0.2) / 0.2 for net, d in best.items())

        here = length(now)
        turn = min(((now + t) % 360 for t in (0.0, 90.0, 180.0, 270.0)), key=length)
        there = length(turn)
        if here - there > least_gain * here:
            advice.append(TurnAdvice(chip.reference, turn, round(here, 1), round(there, 1)))
    return tuple(advice)


def _is_ground(net: str) -> bool:
    return net.upper().split("/")[-1] in {"GND", "AGND", "DGND", "PGND", "VSS", "0V"}


def place_parts(
    parts: Sequence[LayoutPart],
    board: BaseGeometry,
    *,
    supply_nets: Iterable[str] = (),
    edge_mm: float = 0.5,
    reach_mm: float = 14.0,
    step_mm: float = 0.25,
    rounds: int = 3,
    keep_free: Sequence[tuple[Polygon, bool | None]] = (),
) -> PlacementResult:
    """Place every part without a pose; raise ``ValueError`` when one has no free spot.

    ``board`` may be concave and may have holes. ``keep_free`` areas apply to the
    front (``False``), the back (``True``) or both sides (``None``).
    """
    known = {p.reference: p for p in parts}
    if len(known) != len(parts):
        raise ValueError("duplicate reference")
    for part in parts:
        for own, other, pad in part.near:
            if other not in known:
                raise ValueError(f"{part.reference}: unknown neighbour {other}")
            if own not in {p.name for p in part.spec.pads} or pad not in {
                p.name for p in known[other].spec.pads
            }:
                raise ValueError(f"{part.reference}: no such pad in near {own} / {other}.{pad}")
    supplies = set(supply_nets)
    usable = board.buffer(-edge_mm, join_style="mitre")
    shapely.prepare(usable)
    poses: dict[str, Pose] = {p.reference: p.pose for p in parts if p.pose is not None}

    fixed = [p for p in parts if p.pose is not None]
    clashes = []
    for index, one in enumerate(fixed):
        assert one.pose is not None
        for two in fixed[index + 1:]:
            assert two.pose is not None
            if one.back != two.back and not (_through_hole(one) or _through_hole(two)):
                continue
            shared = outline_of(one, one.pose).intersection(outline_of(two, two.pose)).area
            if shared > 0.05:
                clashes.append(f"{one.reference} and {two.reference} overlap")
        clashes += [f"{one.reference} pad {name} is outside the board or too near its edge"
                    for name, at in pad_points(one, one.pose)
                    if not board.buffer(-0.2).covers(shapely.Point(at))][:1]
    if clashes:
        raise ValueError("fixed parts: " + "; ".join(clashes))

    def weight(net: str) -> float:
        return GROUND_WEIGHT if _is_ground(net) else SUPPLY_WEIGHT if net in supplies else 1.0

    def obstacles(part: LayoutPart) -> list[BaseGeometry]:
        found: list[BaseGeometry] = [a for a, side in keep_free if side in (None, part.back)]
        for name, pose in poses.items():
            other = known[name]
            if name == part.reference:
                continue
            if other.back == part.back or _through_hole(other) or _through_hole(part):
                found.append(outline_of(other, pose).buffer(
                    max(part.gap_mm, other.gap_mm), join_style="mitre"))
        return found

    def best(part: LayoutPart) -> Pose | None:
        placed_pads: dict[str, list[Point]] = {}
        for name, pose in poses.items():
            if name == part.reference:
                continue
            for pad, at in pad_points(known[name], pose):
                net = known[name].nets.get(pad)
                if net:
                    placed_pads.setdefault(net, []).append(at)
        wishes: list[tuple[str, list[Point]]] = []
        for own, other, pad in part.near:
            if other in poses:
                wishes.append((own, [at for n, at in pad_points(known[other], poses[other])
                                     if n == pad]))
        anchors = [a for _, group in wishes for a in group] or [
            a for net in part.nets.values() if net and not _is_ground(net)
            for a in placed_pads.get(net, [])]
        if anchors:
            center = (sum(a[0] for a in anchors) / len(anchors),
                      sum(a[1] for a in anchors) / len(anchors))
        else:
            center = (board.centroid.x, board.centroid.y)
        blocked = shapely.unary_union(obstacles(part))
        shapely.prepare(blocked)
        own_nets = {n for n in part.nets.values() if n}
        lanes = [lane for name, pose in poses.items()
                 if name != part.reference and known[name].back == part.back
                 for net, lane in escape_lanes(known[name], pose) if net not in own_nets]
        lane_tree = shapely.STRtree(lanes)
        for reach in (reach_mm / 2, reach_mm, reach_mm * 3):
            offsets = np.arange(-reach, reach + step_mm / 2, step_mm)
            gx, gy = np.meshgrid(offsets, offsets)
            # A round grid base keeps coordinates short and rows aligned.
            base = (round(center[0] / step_mm) * step_mm, round(center[1] / step_mm) * step_mm)
            xs, ys = gx.ravel() + base[0], gy.ravel() + base[1]
            chosen: tuple[float, Pose] | None = None
            for turn, rotation in enumerate(part.rotations):
                at0: Pose = (0.0, 0.0, rotation)
                x1, y1, x2, y2 = outline_of(part, at0).bounds
                rooms = shapely.box(xs + x1, ys + y1, xs + x2, ys + y2)
                free = shapely.contains_properly(usable, rooms) & ~shapely.intersects(
                    blocked, rooms)
                if not free.any():
                    continue
                fx, fy = xs[free], ys[free]
                cost: Floats = np.zeros(len(fx)) + 1e-3 * turn
                for pad, (px, py) in pad_points(part, at0):
                    net = part.nets.get(pad)
                    targets = placed_pads.get(net, []) if net else []
                    if net and targets:
                        cost += weight(net) * _nearest(fx + px, fy + py, targets)
                    for own, group in wishes:
                        if own == pad and group:
                            cost += NEAR_WEIGHT * _nearest(fx + px, fy + py, group)
                covering, _ = lane_tree.query(rooms[free], predicate="intersects")
                cost += LANE_WEIGHT * np.bincount(covering, minlength=len(fx))
                index = int(np.argmin(cost))
                value = float(cost[index])
                if chosen is None or value < chosen[0] - 1e-9:
                    chosen = (value, (round(float(fx[index]), 3), round(float(fy[index]), 3),
                                      rotation))
            if chosen is not None:
                return chosen[1]
        return None

    movable = [p for p in parts if p.pose is None]
    # Parts with the strictest wish go first; the order given decides otherwise.
    movable.sort(key=lambda p: 0 if p.near else 1)
    for part in movable:
        pose = best(part)
        if pose is None:
            raise ValueError(f"no free place for {part.reference}: enlarge the board, "
                             "use the back or choose a smaller package")
        poses[part.reference] = pose
    for _ in range(rounds):
        moved = False
        for part in movable:
            old = poses.pop(part.reference)
            new = best(part) or old
            poses[part.reference] = new
            moved |= new != old
        if not moved:
            break
    distances = {}
    for part in parts:
        for own, other, pad in part.near:
            mine = [a for n, a in pad_points(part, poses[part.reference]) if n == own]
            theirs = [a for n, a in pad_points(known[other], poses[other]) if n == pad]
            distances[f"{part.reference}.{own} to {other}.{pad}"] = round(
                min(math.dist(a, b) for a in mine for b in theirs), 2)
    return PlacementResult({p.reference: poses[p.reference] for p in parts}, distances)


def _nearest(xs: Floats, ys: Floats, targets: Sequence[Point]) -> Floats:
    points = np.asarray(targets, dtype=np.float64)
    result: Floats = np.sqrt(
        (xs[:, None] - points[None, :, 0]) ** 2 + (ys[:, None] - points[None, :, 1]) ** 2
    ).min(axis=1)
    return result


def _corners(rect: tuple[float, float, float, float]) -> tuple[Point, ...]:
    x1, y1, x2, y2 = rect
    return ((x1, y1), (x2, y1), (x2, y2), (x1, y2))


@dataclass(frozen=True)
class LabelResult:
    # Reference -> (local x, local y, total text angle), as BoardLayout.part_reference_at.
    positions: dict[str, Pose]
    # No free spot beside the part: hide the label rather than print it on something.
    hidden: tuple[str, ...]


def place_labels(
    parts: Sequence[LayoutPart],
    poses: Mapping[str, Pose],
    board: BaseGeometry,
    *,
    extra_obstacles: Sequence[tuple[Polygon, bool]] = (),
) -> LabelResult:
    """Put each reference beside its own part, off pads, bodies, edges and other labels."""
    pads: dict[bool, list[Polygon]] = {False: [], True: []}
    bodies: dict[bool, dict[str, BaseGeometry]] = {False: {}, True: {}}
    for part in parts:
        pose = poses[part.reference]
        for pad in part.spec.pads:
            half_w, half_h = pad.width_mm / 2 + 0.12, pad.height_mm / 2 + 0.12
            corners = [rotate_offset(x, y, pad.angle_deg) for x, y in (
                (-half_w, -half_h), (half_w, -half_h), (half_w, half_h), (-half_w, half_h))]
            shape = Polygon([local_to_board((pad.x_mm + x, pad.y_mm + y), pose, part.back)
                             for x, y in corners])
            for side in ((False, True) if pad.drill_mm > 0 else (part.back,)):
                pads[side].append(shape)
        hull = part.spec.fab_hull or _corners(part.spec.fab_rect)
        # The printed outline runs just outside the body and can reach past it,
        # as the polarity bar of an LED does.
        drawn = [p for shape in part.spec.silk_shapes for p in shape]
        bodies[part.back][part.reference] = MultiPoint(
            [local_to_board(p, pose, part.back) for p in hull]).convex_hull.buffer(0.35).union(
            MultiPoint([local_to_board(p, pose, part.back) for p in drawn or hull]
                       ).convex_hull.buffer(0.25))
    inside = board.buffer(-0.3)
    taken: dict[bool, list[BaseGeometry]] = {False: [], True: []}
    for shape, back in extra_obstacles:
        taken[back].append(shape)
    positions: dict[str, Pose] = {}
    hidden: list[str] = []
    # A chip or plug without a name is worse than a nameless resistor, so parts with many
    # pads choose first. Among the rest the small ones do: they have the fewest choices.
    def pad_count(part: LayoutPart) -> int:
        return len({p.name for p in part.spec.pads if p.name})

    order = sorted(parts, key=lambda p: (pad_count(p) < LANE_MIN_PADS,
                                         bodies[p.back][p.reference].area, p.reference))
    for part in order:
        if part.spec.board_only:
            continue
        if not any(part.nets.values()):
            # A mounting hole needs no name on the board.
            hidden.append(part.reference)
            continue
        side = part.back
        own = bodies[side][part.reference]
        x1, y1, x2, y2 = own.bounds
        cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
        # KiCad draws the label in the size the footprint file asks for.
        text_mm = part.spec.reference_label[2] if part.spec.reference_label else 1.0
        height = text_mm * 1.45
        width = max(1, len(part.reference)) * text_mm * 1.06
        blocked = shapely.unary_union(
            [*pads[side], *taken[side], *bodies[side].values()])
        shapely.prepare(blocked)
        others = [b for r, b in bodies[side].items() if r != part.reference]
        crowd = shapely.unary_union(others) if others else None
        big = pad_count(part) >= LANE_MIN_PADS
        chosen: tuple[float, Point, float, Polygon] | None = None
        for angle, (w, h) in ((0.0, (width, height)), (90.0, (height, width))):
            for gap in (0.05, 0.3, 0.6, 1.0, 1.5, *((2.0, 2.5, 3.0) if big else ())):
                top, bottom = y1 - gap - h / 2, y2 + gap + h / 2
                left, right = x1 - gap - w / 2, x2 + gap + w / 2
                slide_x = np.arange(x1 - w / 2, x2 + w / 2 + 0.01, 0.2)
                slide_y = np.arange(y1 - h / 2, y2 + h / 2 + 0.01, 0.2)
                spots = [(cx, top), (cx, bottom), (left, cy), (right, cy)]
                spots += [(float(x), y) for y in (top, bottom) for x in slide_x]
                spots += [(x, float(y)) for x in (left, right) for y in slide_y]
                for x, y in spots:
                    room = box(x - w / 2, y - h / 2, x + w / 2, y + h / 2)
                    if blocked.intersects(room) or not inside.contains(room):
                        continue
                    own_gap = own.distance(room)
                    other_gap = crowd.distance(room) if crowd is not None else 9.0
                    # A label nearer to a neighbour than to its own part misleads. "U1"
                    # among the capacitors of a chip does not: nobody takes them for it.
                    if other_gap < own_gap and not big:
                        continue
                    score = (own_gap + 0.15 * math.hypot(x - cx, y - cy)
                             + (0.4 if angle else 0.0) + 0.3 / (0.2 + other_gap))
                    if chosen is None or score < chosen[0] - 1e-9:
                        chosen = (score, (x, y), angle, room)
        if chosen is None:
            hidden.append(part.reference)
            continue
        _, at, angle, room = chosen
        taken[side].append(room.buffer(0.1))
        local = board_to_local(at, poses[part.reference], side)
        positions[part.reference] = (round(local[0], 3), round(local[1], 3), angle)
    return LabelResult(positions, tuple(sorted(hidden)))
