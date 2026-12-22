"""Automatic human-readable schematic layout from a circuit and its functional blocks.

Input is the existing circuit authority (parts, pins, nets) plus a short
description of the functional blocks: which parts belong together, a title and
an explanation. Everything geometric is computed here: symbol placement and
orientation, orthogonal wiring inside each block, rail markers, net labels,
junction dots, block frames sized to their content, and packing on the sheet.

Electrical truth is never drawn by hand and never inferred from the picture:
every pin gets a real wire to a real label or to other pins of the same net,
and the caller must compare the native KiCad netlist of the result with the
circuit before using it. A net that cannot be wired without touching another
net falls back to labels, which is always electrically correct.

Rails are drawn as a small graphic marker plus an ordinary local label, not a
KiCad power symbol: a power symbol would rename the net globally (``GND``
instead of ``/GND``) and break parity with boards whose nets are local.
"""

from __future__ import annotations

import heapq
import json
import math
import re
import textwrap
from collections import defaultdict
from dataclasses import dataclass, field, replace
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from pcbsmith.calculators.passive import read_quantity

G = 1.27  # KiCad connection grid in millimetres; all layout maths is in grid units
STUB = 2  # wire length drawn straight out of every pin
FAN_PITCH = 10  # cells between parts fanned out from one side of a large symbol
FLAG_STUB = 7  # a pin that carries an ERC power flag gets room for it
TITLE_BLOCK = (124.0, 48.0)  # sheet corner kept clear for KiCad's title block, mm
MAX_JOINED_PIECES = 5  # a net spread over more blocks than this stays joined by name
MAX_JOIN_COST = 330.0  # longest acceptable wire between blocks, in weighted grid steps
_DRIVERS = frozenset({"output", "tri_state"})
Cell = tuple[int, int]
Dir = tuple[int, int]
UP, DOWN, LEFT, RIGHT = (0, -1), (0, 1), (-1, 0), (1, 0)
_ROT = {0: (1, 0), 90: (0, 1), 180: (-1, 0), 270: (0, -1)}
CHAR_MM = 1.05  # width of one character of 1.27 mm schematic text, slightly generous


class FunctionalBlock(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=r"^[A-Za-z0-9_-]+$")
    title: str = Field(min_length=1, max_length=60)
    explanation: str = Field(min_length=1)
    members: tuple[str, ...] = Field(min_length=1)


class ReadableSheet(BaseModel):
    """What a person must decide; everything else is computed."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    title: str = Field(min_length=1)
    blocks: tuple[FunctionalBlock, ...] = Field(min_length=1)
    supply_nets: tuple[str, ...] = ()
    ground_nets: tuple[str, ...] = ()
    revision: str = ""
    date: str = ""
    comment: str = ""
    notes: tuple[str, ...] = ()

    @model_validator(mode="after")
    def coherent(self) -> Self:
        ids = [b.id for b in self.blocks]
        members = [m for b in self.blocks for m in b.members]
        if len(set(ids)) != len(ids) or len(set(members)) != len(members):
            raise ValueError("block ids and block members must be unique")
        if set(self.supply_nets) & set(self.ground_nets):
            raise ValueError("a net cannot be both a supply and a ground rail")
        return self


@dataclass(frozen=True)
class SymbolGeometry:
    """Pins and drawn extent in symbol coordinates (millimetres, Y up)."""

    pins: dict[str, tuple[float, float, float]]
    body: tuple[float, float, float, float]
    # Pins the symbol itself declares "not connected" and does not draw.
    undrawn: frozenset[str] = frozenset()
    kinds: dict[str, str] = field(default_factory=dict)  # pin number -> electrical type
    names: dict[str, str] = field(default_factory=dict)  # pin number -> pin name


@dataclass(frozen=True)
class CircuitPart:
    reference: str
    value: str
    pins: dict[str, str | None]
    geometry: SymbolGeometry
    flagged: frozenset[str] = frozenset()
    symbol: str = ""


@dataclass
class _Pin:
    at: Cell
    out: Dir
    net: str | None
    reach: int = STUB

    @property
    def end(self) -> Cell:
        return (self.at[0] + self.out[0] * self.reach, self.at[1] + self.out[1] * self.reach)

    @property
    def flag(self) -> Cell:
        return (self.at[0] + self.out[0] * 4, self.at[1] + self.out[1] * 4)


@dataclass
class _Placed:
    part: CircuitPart
    origin: Cell
    rotation: int
    pins: dict[str, _Pin]
    body: tuple[float, float, float, float]
    reference_at: tuple[float, float] = (0.0, 0.0)
    value_at: tuple[float, float] = (0.0, 0.0)
    boxes: list[tuple[float, float, float, float]] = field(default_factory=list)


@dataclass
class BlockLayout:
    block: FunctionalBlock
    parts: list[_Placed]
    edges: dict[str, set[tuple[Cell, Cell]]]
    labels: list[tuple[str, Cell, Literal["left", "right"]]]
    markers: list[tuple[Literal["supply", "ground"], Cell]]
    no_connects: list[Cell]
    bounds: tuple[float, float, float, float]
    unrouted: list[str]
    flag_cells: dict[str, tuple[Cell, Dir]] = field(default_factory=dict)
    solid: set[Cell] = field(default_factory=set)


@dataclass(frozen=True)
class SheetLayout:
    paper: Literal["A4", "A3"]
    items: tuple[str, ...]
    placements: dict[str, tuple[float, float, int, tuple[float, float], tuple[float, float]]]
    flag_anchors: dict[str, tuple[float, float]]
    flag_rotations: dict[str, int]
    unrouted_nets: tuple[str, ...]
    block_bounds_mm: dict[str, tuple[float, float, float, float]]
    joined_nets: tuple[str, ...] = ()  # nets wired between blocks instead of named twice


def _turn(x: float, y: float, rotation: int) -> tuple[float, float]:
    c, s = _ROT[rotation]
    return x * c - y * s, -(x * s + y * c)


def _place(part: CircuitPart, origin: Cell, rotation: int) -> _Placed:
    pins: dict[str, _Pin] = {}
    for number, (x, y, angle) in part.geometry.pins.items():
        dx, dy = _turn(x, y, rotation)
        bx, by = _turn(math.cos(math.radians(angle)), math.sin(math.radians(angle)), rotation)
        at = (origin[0] + round(dx / G), origin[1] + round(dy / G))
        pins[number] = _Pin(
            at,
            (-round(bx), -round(by)),
            part.pins.get(number),
            FLAG_STUB if number in part.flagged else STUB,
        )
    x0, y0, x1, y1 = part.geometry.body
    corners = [_turn(x, y, rotation) for x in (x0, x1) for y in (y0, y1)]
    body = (
        origin[0] + min(c[0] for c in corners) / G,
        origin[1] + min(c[1] for c in corners) / G,
        origin[0] + max(c[0] for c in corners) / G,
        origin[1] + max(c[1] for c in corners) / G,
    )
    return _Placed(part, origin, rotation, pins, body)


def _text_box(cx: float, cy: float, text: str) -> tuple[float, float, float, float]:
    half = len(text) * CHAR_MM / G / 2
    return (cx - half, cy - 0.8, cx + half, cy + 0.8)


def _annotate(placed: _Placed, rails: dict[str, str]) -> None:
    """Choose reference/value text positions and collect every reserved box."""
    part = placed.part
    x0, y0, x1, y1 = placed.body
    ref, value = part.reference, part.value
    outs = {pin.out for pin in placed.pins.values()}
    if len(placed.pins) == 2 and outs <= {UP, DOWN}:
        left = x1 + 0.9
        placed.reference_at = (left + len(ref) * CHAR_MM / G / 2, placed.origin[1] - 1.0)
        placed.value_at = (left + len(value) * CHAR_MM / G / 2, placed.origin[1] + 1.0)
    elif len(placed.pins) == 2:
        placed.reference_at = ((x0 + x1) / 2, y0 - 1.3)
        placed.value_at = ((x0 + x1) / 2, y1 + 1.3)
    elif len(placed.pins) == 1:
        (pin,) = placed.pins.values()
        side = -pin.out[0] or 1
        edge = x1 if side > 0 else x0
        placed.reference_at = ((x0 + x1) / 2, y0 - 1.3)
        placed.value_at = (edge + side * (0.9 + len(value) * CHAR_MM / G / 2), placed.origin[1])
    else:
        # Beside the top-right corner when that is clear of the part's own pins and the
        # net names written at them; otherwise above or below the body.
        half_r, half_v = len(ref) * CHAR_MM / G / 2, len(value) * CHAR_MM / G / 2
        reaches = []
        for pin in placed.pins.values():
            (ax, ay), (dx, dy) = pin.at, pin.out
            far = (ax + dx * (pin.reach + 8), ay + dy * (pin.reach + 4))
            reaches.append(
                (
                    min(ax, far[0]) - 0.5,
                    min(ay, far[1]) - 1.2,
                    max(ax, far[0]) + 0.5,
                    max(ay, far[1]) + 1.2,
                )
            )
            kind = rails.get(pin.net or "")
            if kind:
                # The rail mark turns up or down beside the pin and carries the rail name.
                for side in (1, -1):
                    mx, my = _marker_path(pin, kind, side)[-1]
                    width = len(pin.net or "") * CHAR_MM / G + 1
                    reaches.append((mx - 1.2, my - 2.2, mx + width, my + 1.8))
        options = [
            ((x1 + 0.9 + half_r, y0 + 1.0), (x1 + 0.9 + half_v, y0 + 2.8)),
            ((x0 + half_r, y0 - 3.1), (x0 + half_v, y0 - 1.3)),
            ((x0 + half_r, y1 + 1.3), (x0 + half_v, y1 + 3.1)),
            ((x1 - half_r, y0 - 3.1), (x1 - half_v, y0 - 1.3)),
            ((x1 + 0.9 + half_r, y1 + 1.3), (x1 + 0.9 + half_v, y1 + 3.1)),
        ]

        def clear(option: tuple[tuple[float, float], tuple[float, float]]) -> bool:
            for (cx, cy), text in zip(option, (ref, value), strict=True):
                bx0, by0, bx1, by1 = _text_box(cx, cy, text)
                if any(bx0 < r[2] and r[0] < bx1 and by0 < r[3] and r[1] < by1 for r in reaches):
                    return False
            return True

        placed.reference_at, placed.value_at = next(
            (option for option in options if clear(option)), options[0]
        )
    boxes = [
        placed.body,
        _text_box(placed.reference_at[0], placed.reference_at[1], ref),
        _text_box(placed.value_at[0], placed.value_at[1], value),
    ]
    for number, pin in placed.pins.items():
        ax, ay = pin.at
        ex, ey = pin.end
        boxes.append((min(ax, ex) - 0.4, min(ay, ey) - 0.4, max(ax, ex) + 0.4, max(ay, ey) + 0.4))
        if number in part.flagged:
            fx, fy = pin.flag
            dx, dy = _flag_side(pin, rails)
            boxes.append(
                (
                    min(fx - 1.2 * abs(dy), fx + 2.6 * dx) - 0.2,
                    min(fy - 1.2 * abs(dx), fy + 2.6 * dy) - 0.2,
                    max(fx + 1.2 * abs(dy), fx + 2.6 * dx) + 0.2,
                    max(fy + 1.2 * abs(dx), fy + 2.6 * dy) + 0.2,
                )
            )
        kind = rails.get(pin.net or "")
        if kind:
            path = _marker_path(pin, kind)
            mx, my = path[-1]
            xs, ys = [c[0] for c in path], [c[1] for c in path]
            boxes.append((min(xs) - 0.4, min(ys) - 0.4, max(xs) + 0.4, max(ys) + 0.4))
            width = len(pin.net or "") * CHAR_MM / G + 1
            if kind == "supply":
                boxes.append((mx - 1.2, my - 2.0, mx + width, my + 0.3))
            else:
                boxes.append((mx - 1.2, my - 1.6, mx + width, my + 1.6))
    placed.boxes = boxes


def _flag_side(pin: _Pin, rails: dict[str, str]) -> Dir:
    """Which way the power-flag graphic points away from its wire."""
    if pin.out in (LEFT, RIGHT):
        return DOWN if rails.get(pin.net or "") == "ground" else UP
    return RIGHT


def _marker_path(pin: _Pin, kind: str, side: int = 1) -> list[Cell]:
    """Cells from the stub end to the rail marker, turning to vertical if needed."""
    want = UP if kind == "supply" else DOWN
    end = pin.end
    if pin.out == want:
        return [end]
    path = [end]
    if pin.out == (-want[0], -want[1]):
        path += [(end[0] + side, end[1]), (end[0] + 2 * side, end[1])]
    last = path[-1]
    path += [(last[0], last[1] + want[1]), (last[0], last[1] + 2 * want[1])]
    return path


def _clear_of_names(
    path: list[Cell],
    net: str,
    kind: str,
    marks: list[tuple[str, Cell, str, float]],
    occupied: dict[Cell, str],
) -> list[Cell]:
    """Lengthen the wire to a rail mark until its name covers no other rail's name."""
    names = {
        c for other, at, _k, _w in marks if other != net for c in _label_cells(other, at, "left")
    }
    step = -1 if kind == "supply" else 1
    for longer in range(5):
        x, y = path[-1]
        added = [(x, y + step * i) for i in range(1, longer + 1)]
        if any(occupied.get(cell) not in (None, net) for cell in added):
            break
        end = (x, y + step * longer)
        # On this rail's next pin the mark would cover that pin's number.
        if occupied.get(end) != net and not _label_cells(net, end, "left") & names:
            return path + added
    return path


def _overlaps(a: _Placed, others: list[_Placed], margin: float) -> bool:
    for other in others:
        for p in a.boxes:
            for q in other.boxes:
                if (
                    p[0] - margin < q[2]
                    and q[0] - margin < p[2]
                    and p[1] - margin < q[3]
                    and q[1] - margin < p[3]
                ):
                    return True
    return False


def _rotation_for(
    part: CircuitPart, rails: dict[str, str], face: Dir | None, pin: str | None
) -> int:
    """Supply pins point up, ground pins down; otherwise face ``pin`` toward ``face``."""
    best, best_score = 0, -1.0
    for rotation in (0, 90, 270, 180):
        trial = _place(part, (0, 0), rotation)
        score = 0.0
        for number, placed_pin in trial.pins.items():
            kind = rails.get(placed_pin.net or "")
            if kind == "supply" and placed_pin.out == UP:
                score += 3
            if kind == "ground" and placed_pin.out == DOWN:
                score += 3
            if face is not None and number == pin and placed_pin.out == face:
                score += 2
        outs = [p.out for p in trial.pins.values()]
        two_terminal = len(outs) == 2 and outs[0] == (-outs[1][0], -outs[1][1])
        if not two_terminal and rotation == 0:
            score += 100
        if score > best_score:
            best, best_score = rotation, score
    return best


def _settle(
    part: CircuitPart,
    rotation: int,
    wanted: Cell,
    anchor_pin: str | None,
    placed: list[_Placed],
    rails: dict[str, str],
    prefer: Dir,
) -> _Placed:
    """Put the part so ``anchor_pin``'s stub end is at ``wanted``, or the nearest free spot."""
    probe = _place(part, (0, 0), rotation)
    ref = probe.pins[anchor_pin].end if anchor_pin else (0, 0)
    base = (wanted[0] - ref[0], wanted[1] - ref[1])
    candidates = sorted(
        ((dx, dy) for dx in range(-40, 41, 2) for dy in range(-40, 41, 2)),
        key=lambda d: (
            abs(d[0]) + abs(d[1]) - 0.6 * (d[0] * prefer[0] + d[1] * prefer[1]),
            abs(d[1]),
            d,
        ),
    )
    for dx, dy in candidates:
        trial = _place(part, (base[0] + dx, base[1] + dy), rotation)
        _annotate(trial, rails)
        if not _overlaps(trial, placed, 1.6):
            return trial
    raise ValueError(f"{part.reference}: no free position found in its functional block")


def _layout_block(
    block: FunctionalBlock,
    parts: dict[str, CircuitPart],
    rails: dict[str, str],
    external_nets: set[str],
) -> BlockLayout:
    members = [parts[ref] for ref in block.members]

    def signal(net: str | None) -> bool:
        return net is not None and net not in rails

    hub = max(members, key=lambda p: len(p.pins))
    if len(hub.pins) < 3:
        hub = next((p for p in members if any(signal(n) for n in p.pins.values())), members[0])
    first = _place(hub, (0, 0), _rotation_for(hub, rails, None, None))
    _annotate(first, rails)
    placed = [first]
    waiting = sorted(
        (p for p in members if p is not hub),
        key=lambda p: not any(net in rails for net in p.pins.values()),
    )
    slots: dict[tuple[str, str, bool], int] = defaultdict(int)
    # A side of the hub with several loaded pins at pin pitch has no room for a part at
    # each pin. Fan them out: evenly spaced along the side and far enough out for the
    # wires to step across to them.
    fan: dict[str, tuple[int, int]] = {}
    loaded = {
        number
        for number, pin in first.pins.items()
        if signal(pin.net) and any(pin.net in p.pins.values() for p in members if p is not hub)
    }
    for edge_side in (LEFT, RIGHT, UP, DOWN):
        along = 1 if edge_side in (LEFT, RIGHT) else 0
        row = sorted((first.pins[n].at[along], n) for n in loaded if first.pins[n].out == edge_side)
        if len(row) < 3 or row[-1][0] - row[0][0] >= FAN_PITCH * (len(row) - 1):
            continue
        centre = (row[0][0] + row[-1][0]) / 2
        for index, (coordinate, number) in enumerate(row):
            target = centre + (index - (len(row) - 1) / 2) * FAN_PITCH
            fan[number] = (round(target - coordinate), 2 * len(row))
    while waiting:
        choice = None
        for candidate in waiting:
            for host in placed:
                for host_number, host_pin in host.pins.items():
                    if not signal(host_pin.net):
                        continue
                    for number, net in candidate.pins.items():
                        if net == host_pin.net:
                            choice = (candidate, host, host_number, number)
                            break
                    if choice:
                        break
                if choice:
                    break
            if choice:
                break
        if choice is None:
            # No shared signal: a rail-to-rail or free-standing part goes in a row on the left.
            candidate = waiting[0]
            left = min(box[0] for p in placed for box in p.boxes)
            top = min(p.origin[1] for p in placed)
            rotation = _rotation_for(candidate, rails, None, None)
            settled = _settle(
                candidate, rotation, (round(left) - 12, top), None, placed, rails, LEFT
            )
        else:
            candidate, host, host_number, number = choice
            host_pin = host.pins[host_number]
            face = (-host_pin.out[0], -host_pin.out[1])
            rotation = _rotation_for(candidate, rails, face, number)
            trial = _place(candidate, (0, 0), rotation)
            inline = trial.pins[number].out == face
            index = slots[host.part.reference, host_number, inline]
            slots[host.part.reference, host_number, inline] += 1
            # Parts in line with the pin sit beyond those hanging across it.
            reach = 6 + (10 * slots[host.part.reference, host_number, False] if inline else 0)
            spread = 7 * ((index + 1) // 2) * (1 if index % 2 else -1)
            shift = 0
            if host is first and host_number in fan:
                shift, extra = fan[host_number]
                reach += extra
            wanted = (
                host_pin.end[0]
                + host_pin.out[0] * reach
                + abs(host_pin.out[1]) * shift
                + host_pin.out[1] * spread,
                host_pin.end[1]
                + host_pin.out[1] * reach
                + abs(host_pin.out[0]) * shift
                + host_pin.out[0] * spread,
            )
            settled = _settle(candidate, rotation, wanted, number, placed, rails, host_pin.out)
        placed.append(settled)
        waiting.remove(settled.part)

    # Reserve everything already drawn, then wire each signal net.
    occupied: dict[Cell, str] = {}
    for item in placed:
        for box in item.boxes[:3]:
            for x in range(math.floor(box[0]), math.ceil(box[2]) + 1):
                for y in range(math.floor(box[1]), math.ceil(box[3]) + 1):
                    occupied[x, y] = "#"
    edges: dict[str, set[tuple[Cell, Cell]]] = defaultdict(set)
    markers: list[tuple[Literal["supply", "ground"], Cell]] = []
    no_connects: list[Cell] = []
    labels: list[tuple[str, Cell, Literal["left", "right"]]] = []
    terminals: dict[str, list[_Pin]] = defaultdict(list)

    def run(net: str, cells: list[Cell]) -> None:
        for cell in cells:
            if occupied.get(cell) not in (None, net):
                raise ValueError(f"{block.id}: {net} would touch {occupied[cell]} at {cell}")
            occupied[cell] = net
        for a, b in zip(cells, cells[1:], strict=False):
            edges[net].add((min(a, b), max(a, b)))

    marker_cells: list[tuple[str, Cell, str, float]] = []
    carried: set[tuple[str, Cell]] = set()  # wire that already leads to a rail mark
    for item in placed:
        for number, pin in item.pins.items():
            if pin.net is None:
                occupied[pin.at] = "#"
                if number not in item.part.geometry.undrawn:
                    no_connects.append(pin.at)
                continue
            # A pin's connection point is free of its own symbol's reserved box.
            for i in range(pin.reach + 1):
                cell = (pin.at[0] + pin.out[0] * i, pin.at[1] + pin.out[1] * i)
                if occupied.get(cell) == "#":
                    del occupied[cell]
            run(
                pin.net,
                [
                    (pin.at[0] + pin.out[0] * i, pin.at[1] + pin.out[1] * i)
                    for i in range(pin.reach + 1)
                ],
            )
    for item in placed:
        for pin in item.pins.values():
            if pin.net is None:
                continue
            kind = rails.get(pin.net)
            if not kind:
                terminals[pin.net].append(pin)
                continue
            for side in (1, -1):
                path = _marker_path(pin, kind, side)
                if all(occupied.get(cell) in (None, pin.net) for cell in path):
                    # Pins of one rail above each other: the wire of the first already
                    # carries the mark, a second one would be written over it.
                    met = next((i for i, c in enumerate(path) if (pin.net, c) in carried), None)
                    if met is not None:
                        run(pin.net, path[: met + 1])
                        carried.update((pin.net, c) for c in path[: met + 1])
                        break
                    path = _clear_of_names(path, pin.net, kind, marker_cells, occupied)
                    run(pin.net, path)
                    carried.update((pin.net, c) for c in path)
                    mx, my = path[-1]
                    width = len(pin.net) * CHAR_MM / G + 1
                    # Two pins of one rail side by side (VCC and AVCC) are joined and
                    # named once instead of writing one name over the other.
                    near = next(
                        (
                            cell
                            for net, cell, _kind, _width in marker_cells
                            if net == pin.net
                            and cell[1] == my
                            and 0 < abs(cell[0] - mx) <= width + 1
                        ),
                        None,
                    )
                    span = (
                        [(x, my) for x in range(min(near[0], mx), max(near[0], mx) + 1)]
                        if near
                        else []
                    )
                    if near and all(occupied.get(cell) in (None, pin.net) for cell in span):
                        run(pin.net, span)
                        break
                    markers.append((kind, path[-1]))  # type: ignore[arg-type]
                    labels.append((pin.net, path[-1], "left"))
                    marker_cells.append((pin.net, path[-1], kind, width))
                    break
            else:
                # No room for the rail mark: the name alone is still electrically exact.
                labels.append((pin.net, pin.end, "right" if pin.out == LEFT else "left"))
    # Rail marker graphics and their label text are solid: no wire may pass through them.
    for net, (mx, my), kind, width in marker_cells:
        rows = range(my - 2, my) if kind == "supply" else range(my - 1, my + 3)
        for y in rows:
            for x in range(mx - 1, mx + math.ceil(width) + 1):
                occupied.setdefault((x, y), "#")
        occupied[mx, my] = net

    flag_cells: dict[str, tuple[Cell, Dir]] = {}
    for item in placed:
        for number in sorted(item.part.flagged):
            pin = item.pins[number]
            if pin.net is None:
                continue
            facing = _flag_side(pin, rails)
            flag_cells[pin.net] = (pin.flag, facing)
            for along in (-1, 0, 1):
                for away in (1, 2, 3):
                    cell = (
                        pin.flag[0] + facing[0] * away + abs(facing[1]) * along,
                        pin.flag[1] + facing[1] * away + abs(facing[0]) * along,
                    )
                    occupied.setdefault(cell, "#")
    xs = [c[0] for c in occupied]
    ys = [c[1] for c in occupied]
    limits = (min(xs) - 8, min(ys) - 8, max(xs) + 8, max(ys) + 8)
    unrouted: list[str] = []
    for net in sorted(terminals, key=lambda n: (len(terminals[n]), n)):
        pins = terminals[net]
        tree = {pins[0].end}
        for pin in pins[1:]:
            routed = _route(pin.end, tree, net, occupied, limits)
            if routed is None:
                unrouted.append(net)
                continue
            run(net, routed)
            tree.update(routed)
        # One label per connected piece keeps the canonical net name on the sheet.
        for component in _components(edges[net]):
            ends = [p for p in pins if p.end in component]
            free = [p for p in ends if _degree(edges[net], p.end) == 1]
            if free:
                pin = free[0]
                end = pin.end
                if pin.out in (UP, DOWN):
                    # Turn a vertical loose end sideways so its name is not written
                    # along the symbol it leaves.
                    tail = [
                        (end[0], end[1] + pin.out[1]),
                        (end[0] + 1, end[1] + pin.out[1]),
                        (end[0] + 2, end[1] + pin.out[1]),
                    ]
                    if all(occupied.get(c) is None for c in tail):
                        run(net, [end, *tail])
                        end = tail[-1]
                labels.append((net, end, "right" if pin.out == LEFT else "left"))
            else:
                names = {c for n, at, side in labels for c in _label_cells(n, at, side)}
                point = _quiet_point(edges[net], component, occupied, net, names)
                labels.append((net, point, "left"))

    boxes = [box for item in placed for box in item.boxes]
    for net, (lx, ly), justify in labels:
        width = len(net) * CHAR_MM / G + 0.5
        boxes.append(
            (lx - width, ly - 1.6, lx, ly) if justify == "right" else (lx, ly - 1.6, lx + width, ly)
        )
    cells = [c for net_edges in edges.values() for edge in net_edges for c in edge]
    bounds = (
        min([b[0] for b in boxes] + [c[0] for c in cells]),
        min([b[1] for b in boxes] + [c[1] for c in cells]),
        max([b[2] for b in boxes] + [c[0] for c in cells]),
        max([b[3] for b in boxes] + [c[1] for c in cells]),
    )
    del external_nets  # every net is labelled once per piece, local or not
    return BlockLayout(
        block,
        placed,
        edges,
        labels,
        markers,
        no_connects,
        bounds,
        unrouted,
        flag_cells,
        {cell for cell, holder in occupied.items() if holder == "#"},
    )


def _route(
    start: Cell,
    targets: set[Cell],
    net: str,
    occupied: dict[Cell, str],
    limits: tuple[int, int, int, int],
) -> list[Cell] | None:
    """Shortest orthogonal path that touches no other net, preferring few bends."""
    if start in targets:
        return [start]
    frontier: list[tuple[float, int, Cell, Dir]] = [(0.0, 0, start, (0, 0))]
    best: dict[tuple[Cell, Dir], float] = {(start, (0, 0)): 0.0}
    came: dict[tuple[Cell, Dir], tuple[Cell, Dir]] = {}
    counter = 0
    while frontier:
        cost, _, cell, heading = heapq.heappop(frontier)
        if cell in targets:
            path = [cell]
            key = (cell, heading)
            while key in came:
                key = came[key]
                path.append(key[0])
            return path[::-1]
        if cost > best.get((cell, heading), math.inf):
            continue
        for step in (UP, DOWN, LEFT, RIGHT):
            nxt = (cell[0] + step[0], cell[1] + step[1])
            if not (limits[0] <= nxt[0] <= limits[2] and limits[1] <= nxt[1] <= limits[3]):
                continue
            owner = occupied.get(nxt)
            if owner is not None and owner != net:
                continue
            # Keep a clear cell between this wire and anything belonging to another net.
            crowd = sum(
                1
                for side in (UP, DOWN, LEFT, RIGHT)
                if occupied.get((nxt[0] + side[0], nxt[1] + side[1])) not in (None, net)
            )
            new = cost + 1 + (2.5 if heading not in ((0, 0), step) else 0) + 1.5 * crowd
            key = (nxt, step)
            if new < best.get(key, math.inf):
                best[key] = new
                came[key] = (cell, heading)
                counter += 1
                heapq.heappush(frontier, (new, counter, nxt, step))
    return None


def _degree(net_edges: set[tuple[Cell, Cell]], cell: Cell) -> int:
    return sum(1 for edge in net_edges if cell in edge)


def _components(net_edges: set[tuple[Cell, Cell]]) -> list[set[Cell]]:
    neighbours: dict[Cell, set[Cell]] = defaultdict(set)
    for a, b in net_edges:
        neighbours[a].add(b)
        neighbours[b].add(a)
    seen: set[Cell] = set()
    result = []
    for start in sorted(neighbours):
        if start in seen:
            continue
        group, pending = set(), [start]
        while pending:
            cell = pending.pop()
            if cell in group:
                continue
            group.add(cell)
            pending.extend(neighbours[cell] - group)
        seen |= group
        result.append(group)
    return result


def _quiet_point(
    net_edges: set[tuple[Cell, Cell]],
    component: set[Cell],
    occupied: dict[Cell, str],
    net: str,
    names: set[Cell],
) -> Cell:
    """The point on this net's wiring with the most free room for its name.

    Label text is written to the right of and above its anchor. ``names`` are the
    cells other net names already cover; two names on one spot cannot be read.
    """
    best, best_room = min(component), -1000.0
    for cell in sorted(component):
        if _degree(net_edges, cell) != 2:
            continue
        room = 0
        while room < 8 and all(
            occupied.get((cell[0] + i, cell[1] - j)) is None
            for i in range(1, room + 2)
            for j in (0, 1, 2)
        ):
            room += 1
        if _label_cells(net, cell, "left") & names:
            room -= 100
        if room > best_room:
            best, best_room = cell, room
    return best


def _segments(
    net_edges: set[tuple[Cell, Cell]], breaks: frozenset[Cell] = frozenset()
) -> tuple[list[tuple[Cell, Cell]], list[Cell]]:
    """Merge unit edges into straight wires; report cells that need a junction dot.

    ``breaks`` forces a wire end at those cells, for a pin that lands mid-wire.
    """
    neighbours: dict[Cell, set[Cell]] = defaultdict(set)
    for a, b in net_edges:
        neighbours[a].add(b)
        neighbours[b].add(a)

    def is_node(cell: Cell) -> bool:
        around = neighbours[cell]
        if len(around) != 2 or cell in breaks:
            return True
        p, q = tuple(around)
        return not (p[0] == q[0] == cell[0] or p[1] == q[1] == cell[1])

    wires, done = [], set()
    for start in sorted(neighbours):
        if not is_node(start):
            continue
        for nxt in sorted(neighbours[start]):
            if (start, nxt) in done:
                continue
            previous, current = start, nxt
            done.add((start, nxt))
            while not is_node(current):
                (onward,) = neighbours[current] - {previous}
                previous, current = current, onward
            done.add((current, previous))
            wires.append((start, current))
    return wires, [cell for cell in sorted(neighbours) if len(neighbours[cell]) >= 3]


def wrapped_explanation(explanation: str, width: float) -> list[str]:
    return [
        line
        for paragraph in explanation.splitlines()
        for line in (textwrap.wrap(paragraph, int((width - 6) / CHAR_MM)) or [""])
    ]


def layout_sheet(
    sheet: ReadableSheet,
    parts: dict[str, CircuitPart],
    *,
    project_id: str,
    symbol_ids: dict[str, str],
    footprints: dict[str, str],
    properties: dict[str, tuple[tuple[str, str], ...]],
    in_bom: dict[str, bool],
    flag_nets: tuple[str, ...] = (),
) -> SheetLayout:
    """Lay out the whole sheet and return ready-to-write KiCad schematic items."""
    from pcbsmith.kicad.export_divider_highpass_led import _label, _symbol, _wire
    from pcbsmith.kicad.identity import stable_kicad_uuid
    from pcbsmith.kicad.library import _children, parse_sexpr, serialize_sexpr

    if {m for b in sheet.blocks for m in b.members} != set(parts):
        raise ValueError("functional blocks must cover exactly the circuit's components")
    rails = {net: "supply" for net in sheet.supply_nets} | {
        net: "ground" for net in sheet.ground_nets
    }
    # One pin per driven net carries the ERC power flag: a connector pin if there is one.
    flagged: dict[str, set[str]] = defaultdict(set)
    for flag_net in flag_nets:
        holders = [
            (not _CONNECTOR.match(ref), len(part.pins), index, ref, number)
            for index, (ref, part) in enumerate(parts.items())
            for number, pin_net in part.pins.items()
            if pin_net == flag_net
        ]
        if holders:
            *_rank, ref, number = min(holders)
            flagged[ref].add(number)
    parts = {
        ref: replace(part, flagged=frozenset(flagged[ref])) if ref in flagged else part
        for ref, part in parts.items()
    }
    owners: dict[str, set[str]] = defaultdict(set)
    for block in sheet.blocks:
        for ref in block.members:
            for net in parts[ref].pins.values():
                if net is not None:
                    owners[net].add(block.id)
    layouts = [
        _layout_block(
            block, parts, rails, {net for net, blocks in owners.items() if len(blocks) > 1}
        )
        for block in sheet.blocks
    ]

    # Signal flow: a block that drives a net comes before the blocks that receive it.
    order = [block.id for block in sheet.blocks]
    block_of = {ref: block.id for block in sheet.blocks for ref in block.members}
    touching: dict[str, set[str]] = defaultdict(set)
    driving: dict[str, set[str]] = defaultdict(set)
    for ref, part in parts.items():
        for number, pin_net in part.pins.items():
            if pin_net is None or pin_net in rails:
                continue
            touching[pin_net].add(block_of[ref])
            if part.geometry.kinds.get(number) in _DRIVERS:
                driving[pin_net].add(block_of[ref])
    feeds: dict[str, set[str]] = {block_id: set() for block_id in order}
    for pin_net, sources in driving.items():
        for source in sources:
            feeds[source] |= touching[pin_net] - {source}
    visiting: dict[str, int] = {}

    def visit(block_id: str) -> None:
        visiting[block_id] = 1
        for target in sorted(feeds[block_id], key=order.index):
            if visiting.get(target) == 1:
                feeds[block_id].discard(target)  # feedback loop: ignore the return path
            elif target not in visiting:
                visit(target)
        visiting[block_id] = 2

    for block_id in order:
        if block_id not in visiting:
            visit(block_id)
    rank = dict.fromkeys(order, 0)
    for _ in order:
        for source in order:
            for target in feeds[source]:
                rank[target] = max(rank[target], rank[source] + 1)

    # Size every block frame to its text and circuit; the title sits above the frame.
    pad, gap, title_h = 3.0, 9.0, 5.5
    frames: list[tuple[float, float, float, list[str]]] = []
    for layout in layouts:
        x0, y0, x1, y1 = layout.bounds
        circuit_w, circuit_h = (x1 - x0) * G, (y1 - y0) * G
        prose = len(layout.block.explanation)
        width = max(
            circuit_w + 2 * pad * G,
            len(layout.block.title) * 1.9 + 8,
            min(84.0, 56.0 + prose / 12),
        )
        lines = wrapped_explanation(layout.block.explanation, width)
        header = 2.5 + len(lines) * 2.1 + 3.0
        frames.append((width, header + circuit_h + 2 * pad * G, header, lines))
    frame_rank = [rank[block.id] for block in sheet.blocks]
    if sheet.notes:
        note_lines = [line for note in sheet.notes for line in (textwrap.wrap(note, 84) or [""])]
        frames.append((96.0, 2.5 + len(note_lines) * 2.1 + 3.0, 0.0, note_lines))
        frame_rank.append(max(frame_rank))
    sequence = sorted(range(len(frames)), key=lambda i: (frame_rank[i], i))

    def pack(page_w: float, page_h: float, by_rank: bool) -> list[tuple[float, float]] | None:
        """Columns from left to right in signal order; each column is filled top-down."""
        # KiCad draws the page frame at 12 mm; titles printed on it were hard to read.
        edge = 15.0
        x, y, column_w = edge, edge, 0.0
        origins: dict[int, tuple[float, float]] = {}
        previous = None
        for index in sequence:
            width, height = frames[index][0], frames[index][1] + title_h

            def floor(left: float, width: float = width) -> float:
                beside_title_block = left + width > page_w - TITLE_BLOCK[0]
                return page_h - (TITLE_BLOCK[1] if beside_title_block else 12.0)

            fresh = by_rank and previous is not None and frame_rank[index] != previous
            if y > edge and (fresh or y + height > floor(x)):
                x, y, column_w = x + column_w + gap, edge, 0.0
            if x + width > page_w - 12 or y + height > floor(x):
                return None
            origins[index] = (x, y)
            y, column_w, previous = y + height + gap, max(column_w, width), frame_rank[index]
        return [origins[index] for index in range(len(frames))]

    paper: Literal["A4", "A3"] = "A4"
    page = (297.0, 210.0)
    origins = pack(*page, True) or pack(*page, False)
    if origins is None:
        paper, page = "A3", (420.0, 297.0)
        origins = pack(*page, True) or pack(*page, False)
    if origins is None:
        raise ValueError("functional blocks do not fit one A3 sheet; split the design")

    items: list[str] = []
    placements: dict[str, tuple[float, float, int, tuple[float, float], tuple[float, float]]] = {}
    flag_anchors: dict[str, tuple[float, float]] = {}
    flag_rotations: dict[str, int] = {}
    block_bounds: dict[str, tuple[float, float, float, float]] = {}
    unrouted: list[str] = []

    def text(value: str, x: float, y: float, size: float, key: str, bold: bool = False) -> str:
        weight = " (bold yes)" if bold else ""
        return (
            f"(text {json.dumps(value, ensure_ascii=False)} (at {x:.4f} {y:.4f} 0) "
            f"(effects (font (size {size} {size}){weight}) (justify left top)) "
            f'(uuid "{stable_kicad_uuid(project_id, "readable", key)}"))'
        )

    def line(points: list[tuple[float, float]], key: str, width: float = 0.2) -> str:
        pts = " ".join(f"(xy {x:.4f} {y:.4f})" for x, y in points)
        return (
            f"(polyline (pts {pts}) (stroke (width {width}) (type default)) "
            f'(fill (type none)) (uuid "{stable_kicad_uuid(project_id, "readable", key)}"))'
        )

    def mm(cell: tuple[float, float]) -> tuple[float, float]:
        return (round(cell[0] * G, 4), round(cell[1] * G, 4))

    # Everything is gathered in sheet coordinates first, so wires can run between blocks.
    wiring: dict[str, set[tuple[Cell, Cell]]] = defaultdict(set)
    solid: set[Cell] = set()
    fixed: set[Cell] = set()  # pins, rail marks and flags: wire ends that must stay
    cuts: dict[str, set[Cell]] = defaultdict(set)
    labels: list[tuple[str, Cell, Literal["left", "right"]]] = []

    def reserve(left: float, top: float, right: float, bottom: float) -> None:
        for cx in range(math.floor(left / G), math.ceil(right / G) + 1):
            for cy in range(math.floor(top / G), math.ceil(bottom / G) + 1):
                solid.add((cx, cy))

    reserve(page[0] - TITLE_BLOCK[0], page[1] - TITLE_BLOCK[1], page[0], page[1])
    for index, ((fx, fy), (width, height, header, lines)) in enumerate(
        zip(origins, frames, strict=True)
    ):
        top = fy + title_h
        is_notes = index >= len(layouts)
        key = "design-notes" if is_notes else layouts[index].block.id
        title = "Design Notes" if is_notes else layouts[index].block.title
        block_bounds[key] = (fx, top, fx + width, top + height)
        items.append(
            line(
                [
                    (fx, top),
                    (fx + width, top),
                    (fx + width, top + height),
                    (fx, top + height),
                    (fx, top),
                ],
                f"frame:{key}",
                0.25,
            )
        )
        items.append(text(title, fx + 0.5, fy + 0.4, 2.2, f"title:{key}", bold=True))
        items.append(text("\n".join(lines), fx + 2.5, top + 2.5, 1.27, f"notes:{key}"))
        reserve(fx, fy, fx + width, top + (height if is_notes else header))
        if is_notes:
            continue
        layout = layouts[index]
        block = layout.block
        unrouted += layout.unrouted
        # Snap the circuit origin to the connection grid.
        circuit_w = (layout.bounds[2] - layout.bounds[0]) * G
        ox = round((fx + (width - circuit_w) / 2) / G) - math.floor(layout.bounds[0])
        oy = round((top + header + pad * G) / G) - math.floor(layout.bounds[1])

        def at(cell: tuple[float, float], ox: int = ox, oy: int = oy) -> tuple[float, float]:
            return mm((cell[0] + ox, cell[1] + oy))

        def moved(cell: Cell, ox: int = ox, oy: int = oy) -> Cell:
            return (cell[0] + ox, cell[1] + oy)

        solid.update(moved(cell) for cell in layout.solid)
        for placed in layout.parts:
            ref = placed.part.reference
            x, y = at(placed.origin)
            placements[ref] = (x, y, placed.rotation, at(placed.reference_at), at(placed.value_at))
            rendered = _symbol(
                symbol_ids[ref],
                ref,
                placed.part.value,
                x,
                y,
                project_id,
                rotation=placed.rotation,
                pin_numbers=tuple(placed.part.pins) or ("1",),
                footprint=footprints[ref],
                in_bom=in_bom[ref],
                reference_at=at(placed.reference_at),
                value_at=at(placed.value_at),
                extra_properties=properties[ref],
            )
            if not placed.part.pins:
                tree = parse_sexpr(rendered)
                rendered = serialize_sexpr(
                    [n for n in tree if not (isinstance(n, list) and n and n[0] == "pin")]
                )
            items.append(rendered)
            fixed.update(moved(pin.at) for pin in placed.pins.values())
        for flag_net, (cell, side) in layout.flag_cells.items():
            flag_anchors[flag_net] = at(cell)
            flag_rotations[flag_net] = {UP: 0, DOWN: 180, RIGHT: 270, LEFT: 90}[side]
            cuts[flag_net].add(moved(cell))
            fixed.add(moved(cell))
        for net, net_edges in layout.edges.items():
            wiring[net].update((moved(a), moved(b)) for a, b in net_edges)
        labels += [(net, moved(cell), justify) for net, cell, justify in layout.labels]
        for marker_index, (kind, cell) in enumerate(layout.markers):
            x, y = at(cell)
            fixed.add(moved(cell))
            key = f"marker:{block.id}:{marker_index}"
            if kind == "supply":
                items.append(line([(x - 1.27, y), (x + 1.27, y)], key, 0.35))
            else:
                for bar, (half, drop) in enumerate(((1.4, 0.0), (0.9, 0.55), (0.4, 1.1))):
                    items.append(
                        line([(x - half, y + drop), (x + half, y + drop)], f"{key}:{bar}", 0.3)
                    )
        for cell in layout.no_connects:
            x, y = at(cell)
            uid = stable_kicad_uuid(project_id, "readable", "nc", block.id, str(cell))
            items.append(f'(no_connect (at {x:g} {y:g}) (uuid "{uid}"))')

    limits = (
        math.ceil(11 / G),
        math.ceil(11 / G),
        math.floor((page[0] - 11) / G),
        math.floor((page[1] - 11) / G),
    )
    zones = {
        key: (
            math.floor(box[0] / G),
            math.floor(box[1] / G),
            math.ceil(box[2] / G),
            math.ceil(box[3] / G),
        )
        for key, box in block_bounds.items()
    }
    labels, joined = _join_blocks(wiring, labels, solid, fixed, set(rails), limits, zones, touching)

    for net in sorted(wiring):
        wires, junctions = _segments(wiring[net], frozenset(cuts[net]))
        for a, b in wires:
            items.append(_wire(mm(a), mm(b)))
        for cell in junctions:
            x, y = mm(cell)
            uid = stable_kicad_uuid(project_id, "readable", "junction", net, str(cell))
            items.append(f'(junction (at {x:g} {y:g}) (diameter 0) (color 0 0 0 0) (uuid "{uid}"))')
    for index, (net, cell, justify) in enumerate(labels):
        label = parse_sexpr(_label(net, *mm(cell), occurrence=index))
        _children(label, "effects")[0].append(["justify", justify, "bottom"])
        items.append(serialize_sexpr(label))
    return SheetLayout(
        paper,
        tuple(items),
        placements,
        flag_anchors,
        flag_rotations,
        tuple(sorted(set(unrouted))),
        block_bounds,
        tuple(joined),
    )


def _label_cells(net: str, cell: Cell, justify: str) -> set[Cell]:
    """Grid cells covered by a net name written above its anchor."""
    width = math.ceil(len(net) * CHAR_MM / G) + 1
    columns = (
        range(cell[0] - width, cell[0] + 1)
        if justify == "right"
        else range(cell[0], cell[0] + width + 1)
    )
    return {(x, cell[1] - rise) for x in columns for rise in (1, 2)}


def _join_blocks(
    wiring: dict[str, set[tuple[Cell, Cell]]],
    labels: list[tuple[str, Cell, Literal["left", "right"]]],
    solid: set[Cell],
    fixed: set[Cell],
    rails: set[str],
    limits: tuple[int, int, int, int],
    zones: dict[str, tuple[int, int, int, int]],
    touching: dict[str, set[str]],
) -> tuple[list[tuple[str, Cell, Literal["left", "right"]]], list[str]]:
    """Replace same-name labels in different blocks by a drawn wire where one fits.

    A new wire may cross another net only at right angles through the middle of
    a straight run, which KiCad does not treat as a connection. A net whose
    pieces cannot be reached within a reasonable length keeps its labels: far
    connections by name are normal drafting practice and always exact.
    """
    owner: dict[Cell, str] = {}
    beside: dict[Cell, set[Cell]] = defaultdict(set)
    for net, net_edges in wiring.items():
        for a, b in net_edges:
            owner[a] = owner[b] = net
            beside[a].add(b)
            beside[b].add(a)
    words: dict[Cell, int] = defaultdict(int)
    for net, cell, justify in labels:
        for covered in _label_cells(net, cell, justify):
            words[covered] += 1
    crossed: set[Cell] = set()
    kept = list(labels)
    joined: list[str] = []

    def span(net: str) -> int:
        cells = [cell for name, cell, _ in labels if name == net]
        return max(abs(a[0] - b[0]) + abs(a[1] - b[1]) for a in cells for b in cells)

    candidates = sorted(
        {net for net, _, _ in labels if net not in rails},
        key=lambda net: (span(net), net),
    )
    for net in candidates:
        pieces = _components(wiring[net])
        if not 2 <= len(pieces) <= MAX_JOINED_PIECES:
            continue
        own = [entry for entry in kept if entry[0] == net]
        for _, cell, justify in own:
            for covered in _label_cells(net, cell, justify):
                words[covered] -= 1
        ports = {cell for _, cell, _ in own}
        tree = set(pieces[0])
        waiting = pieces[1:]
        paths: list[list[Cell]] = []
        # No wire may pass through a point that carries another net's name, pin or mark.
        pinned = fixed | {cell for name, cell, _ in kept if name != net}
        elsewhere = [box for key, box in zones.items() if key not in touching.get(net, ())]
        while waiting:
            targets = {cell for piece in waiting for cell in piece}
            path = _bridge(
                tree,
                targets,
                ports,
                net,
                owner,
                beside,
                solid,
                words,
                crossed,
                pinned,
                limits,
                elsewhere,
            )
            if path is None:
                break
            for a, b in zip(path, path[1:], strict=False):
                wiring[net].add((min(a, b), max(a, b)))
                for cell, other in ((a, b), (b, a)):
                    if owner.get(cell, net) == net:
                        owner[cell] = net
                        beside[cell].add(other)
                    else:
                        crossed.add(cell)
            paths.append(path)
            reached = next(piece for piece in waiting if path[-1] in piece)
            waiting.remove(reached)
            tree |= reached | set(path)
        merged = [entry for entry in own if entry[1] in tree]
        apart = [entry for entry in own if entry[1] not in tree]
        if not paths:
            apart, merged = own, []
        name_at: tuple[str, Cell, Literal["left", "right"]] | None = None
        if paths:
            joined.append(net)
            # The name goes on the new wire, where it reads as a signal between blocks.
            for path in sorted(paths, key=len, reverse=True):
                middle = len(path) // 2
                for index in sorted(range(1, len(path) - 1), key=lambda i: abs(i - middle)):
                    cell = path[index]
                    if not (path[index - 1][1] == cell[1] == path[index + 1][1]):
                        continue
                    room = _label_cells(net, cell, "left") | {
                        (cell[0] + step, cell[1]) for step in range(1, len(net) + 2)
                    }
                    clear = all(
                        spot not in solid
                        and not words[spot]
                        and (owner.get(spot) in (None, net))
                        and spot not in crossed
                        for spot in room
                    )
                    if clear:
                        name_at = (net, cell, "left")
                        break
                if name_at:
                    break
            name_at = name_at or merged[0]
        kept = [entry for entry in kept if entry[0] != net] + apart + ([name_at] if name_at else [])
        for _, cell, justify in [*apart, *([name_at] if name_at else [])]:
            for covered in _label_cells(net, cell, justify):
                words[covered] += 1
        if paths:
            # Remove the short tails that only existed to carry a name.
            anchors = fixed | {cell for name, cell, _ in kept if name == net}
            while True:
                loose = [
                    edge
                    for edge in wiring[net]
                    if any(_degree(wiring[net], cell) == 1 and cell not in anchors for cell in edge)
                ]
                if not loose:
                    break
                wiring[net] -= set(loose)
    order = {id(entry): index for index, entry in enumerate(labels)}
    kept.sort(key=lambda entry: (order.get(id(entry), len(order)), entry))
    return kept, joined


def _bridge(
    tree: set[Cell],
    targets: set[Cell],
    ports: set[Cell],
    net: str,
    owner: dict[Cell, str],
    beside: dict[Cell, set[Cell]],
    solid: set[Cell],
    words: dict[Cell, int],
    crossed: set[Cell],
    fixed: set[Cell],
    limits: tuple[int, int, int, int],
    elsewhere: list[tuple[int, int, int, int]],
) -> list[Cell] | None:
    """Cheapest orthogonal wire from one piece of a net to another piece of it."""
    frontier: list[tuple[float, int, Cell, Dir]] = []
    best: dict[tuple[Cell, Dir], float] = {}
    came: dict[tuple[Cell, Dir], tuple[Cell, Dir]] = {}
    counter = 0
    for cell in sorted(tree):
        # Leave from where the name was; branching off the middle of a wire costs more.
        cost = 0.0 if cell in ports else 8.0
        best[cell, (0, 0)] = cost
        counter += 1
        heapq.heappush(frontier, (cost, counter, cell, (0, 0)))
    while frontier:
        cost, _, cell, heading = heapq.heappop(frontier)
        if cost > best.get((cell, heading), math.inf):
            continue
        if cost > MAX_JOIN_COST:
            return None
        if cell in targets:
            path = [cell]
            key = (cell, heading)
            while key in came:
                key = came[key]
                path.append(key[0])
            return path[::-1]
        foreign = owner.get(cell, net) != net
        for step in (UP, DOWN, LEFT, RIGHT):
            if foreign and step != heading:
                continue  # a crossing goes straight through
            nxt = (cell[0] + step[0], cell[1] + step[1])
            if not (limits[0] <= nxt[0] <= limits[2] and limits[1] <= nxt[1] <= limits[3]):
                continue
            if nxt in solid or words[nxt] or nxt in crossed or nxt in tree:
                continue
            extra = 0.0
            holder = owner.get(nxt)
            if holder is not None and holder != net:
                around = beside[nxt]
                across = (
                    {(nxt[0], nxt[1] - 1), (nxt[0], nxt[1] + 1)}
                    if step[0]
                    else {(nxt[0] - 1, nxt[1]), (nxt[0] + 1, nxt[1])}
                )
                if around != across or nxt in fixed:
                    continue
                extra = 5.0
            elif nxt in targets and nxt not in ports:
                extra = 6.0
            crowd = sum(
                1
                for side in (UP, DOWN, LEFT, RIGHT)
                if (nxt[0] + side[0], nxt[1] + side[1]) in solid
                or owner.get((nxt[0] + side[0], nxt[1] + side[1]), net) != net
            )
            turn = 3.0 if heading not in ((0, 0), step) else 0.0
            # A wire belongs in the space between blocks, not inside an unrelated one.
            if any(b[0] <= nxt[0] <= b[2] and b[1] <= nxt[1] <= b[3] for b in elsewhere):
                turn += 4.0
            new = cost + 1 + turn + extra + (0.0 if extra == 5.0 else 0.8 * crowd)
            key = (nxt, step)
            if new < best.get(key, math.inf):
                best[key] = new
                came[key] = (cell, heading)
                counter += 1
                heapq.heappush(frontier, (new, counter, nxt, step))
    return None


_GROUND = re.compile(r"^([ADPS]?GND\w*|VSS\w*|0V)$", re.IGNORECASE)
_CONNECTOR = re.compile(r"^(J|P|TP|H|BT|X)[0-9]+$")


def _heading(role: str) -> str:
    words = _plain(role.replace("-", " ").replace("_", " ")).split()
    title = ""
    for word in words:
        if len(title) + len(word) + 1 > 34 or (title and word in {"with", "and", "for"}):
            break
        title = (title + " " + word).strip()
    return (title[:1].upper() + title[1:]) or "Circuit"


_VOLTS = re.compile(r"^\+?(\d+)(?:V(\d+)|\.(\d+)V|V)$")


def rail_named(net: str) -> bool:
    """True for a net whose name alone says it is a ground or a fixed supply (GND, +5V, 3V3)."""
    return bool(_GROUND.match(net) or _VOLTS.match(net))


def ground_named(net: str) -> bool:
    """True for a net whose name says it is a ground (GND, AGND, VSS, 0V)."""
    return bool(_GROUND.match(net))


def rail_voltage(net: str) -> float | None:
    """The voltage a supply net's name states (+5V, 3V3, 3.3V, +12V), else None."""
    volts = _VOLTS.match(net)
    if volts is None:
        return None
    return float(volts.group(1) + "." + (volts.group(2) or volts.group(3) or "0"))


def component_quantity(value: str) -> float | None:
    """A component value read exactly ("4k7" is 4700, "100n" is 1e-7), or None."""
    return _quantity(value)


def _quantity(value: str) -> float | None:
    return read_quantity(value)


def _family(part: CircuitPart) -> str:
    """resistor, capacitor, led or other, from the symbol (or the reference when unknown)."""
    name = part.symbol.rsplit(":", 1)[-1]
    if "LED" in name.upper():
        return "led"
    stem = name or re.sub(r"[0-9]+$", "", part.reference)
    if stem == "R" or stem.startswith("R_"):
        return "resistor"
    if stem == "C" or stem.startswith("C_"):
        return "capacitor"
    return "other"


def _engineering(value: float, unit: str) -> str:
    for scale, prefix in ((1e6, "M"), (1e3, "k"), (1.0, ""), (1e-3, "m"), (1e-6, "u"), (1e-9, "n")):
        if abs(value) >= scale:
            return f"{value / scale:.3g} {prefix}{unit}"
    return f"{value:.3g} {unit}"


def _listed(names: list[str], limit: int = 3) -> str:
    """ "A, B and C"; a numbered series such as COUNT0..COUNT7 becomes "COUNT0 to COUNT7"."""
    split = [re.fullmatch(r"(.*?)(\d+)", name) for name in names]
    if len(names) > 2 and all(split) and len({m.group(1) for m in split if m}) == 1:
        numbers = sorted(int(m.group(2)) for m in split if m)
        if numbers == list(range(numbers[0], numbers[0] + len(numbers))):
            stem = split[0].group(1) if split[0] else ""
            return f"{stem}{numbers[0]} to {stem}{numbers[-1]}"
    names = sorted(
        names, key=lambda n: [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", n)]
    )
    if len(names) > limit:
        names = [*names[:limit], f"{len(names) - limit} more"]
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def _computed_facts(
    members: list[str],
    parts: dict[str, CircuitPart],
    supply: set[str],
    ground: set[str],
    net_voltages: dict[str, float] | None = None,
) -> list[str]:
    """Sentences worked out from the circuit itself; each states that it is nominal."""

    def between(family: str, first: set[str], second: set[str]) -> str | None:
        for ref in members:
            nets = [net for net in parts[ref].pins.values() if net is not None]
            if _family(parts[ref]) == family and len(nets) == 2:
                if (nets[0] in first and nets[1] in second) or (
                    nets[1] in first and nets[0] in second
                ):
                    return ref
        return None

    facts = []
    for ref in members:
        part = parts[ref]
        named = {
            name.upper(): part.pins.get(number) for number, name in part.geometry.names.items()
        }
        threshold = next((net for name, net in named.items() if name.startswith("THR")), None)
        trigger = next((net for name, net in named.items() if name in {"TR", "TRIG"}), None)
        discharge = next((net for name, net in named.items() if name.startswith("DIS")), None)
        if threshold and threshold == trigger and discharge and discharge != threshold:
            charge = between("resistor", supply, {discharge})
            bleed = between("resistor", {discharge}, {threshold})
            store = between("capacitor", {threshold}, ground)
            if charge and bleed and store:
                ra, rb, c = (_quantity(parts[r].value) for r in (charge, bleed, store))
                if ra and rb and c:
                    period = math.log(2) * (ra + 2 * rb) * c
                    facts.append(
                        f"{ref} free-runs as an astable oscillator: {store} charges through "
                        f"{charge} and {bleed}, then discharges through {bleed} alone. "
                        f"Period = 0.693 x ({charge} + 2 x {bleed}) x {store} = "
                        f"{_engineering(period, 's')} ({_engineering(1 / period, 'Hz')}), with the "
                        f"output high for {100 * (ra + rb) / (ra + 2 * rb):.0f} % of each period. "
                        "Nominal values; tolerances are not included."
                    )
        if _family(part) == "led":
            for net in part.pins.values():
                if net is None or net in supply | ground:
                    continue
                # Only a resistor in series with the LED limits it: the node between
                # them carries nothing else. A pull-up sharing a busy node does not.
                if sum(net in p.pins.values() for p in parts.values()) != 2:
                    continue
                limiter = between("resistor", supply, {net})
                rail = (
                    next((n for n in parts[limiter].pins.values() if n in supply), None)
                    if limiter
                    else None
                )
                ohms = _quantity(parts[limiter].value) if limiter else None
                level = (net_voltages or {}).get(rail or "", rail_voltage(rail or "") or 0.0)
                if limiter and ohms and level > 2.0:
                    facts.append(
                        f"{limiter} sets the current in {ref}: about ({level:g} V - VF) / "
                        f"{_engineering(ohms, 'Ω')} = {_engineering((level - 2.0) / ohms, 'A')}, "
                        "taking VF as roughly 2 V (an assumption, not a measured value)."
                    )
    return facts


def _plain(role: str) -> str:
    """A role recorded as a slug ("film-lowpass-capacitor-10percent") as ordinary words."""
    if " " not in role:
        role = role.replace("-", " ").replace("_", " ")
    return re.sub(r"(\d)\s*percent\b", r"\1 %", role)


def _sentences(members: list[str], parts: dict[str, CircuitPart], roles: dict[str, str]) -> str:
    """The recorded part roles as running prose; parts with one role and value share a phrase."""
    groups: dict[tuple[str, str], list[str]] = {}
    for ref in members:
        groups.setdefault((roles.get(ref) or "", parts[ref].value), []).append(ref)

    def phrase(key: tuple[str, str], refs: list[str]) -> str:
        role, value = _plain(key[0]), key[1]
        names = refs[0] if len(refs) == 1 else ", ".join(refs[:-1]) + " and " + refs[-1]
        single = len(refs) == 1
        if not role:
            return f"{names} ({value}) " + ("has" if single else "have") + " no recorded role"
        # A value that already says what the part is ("1mm force-left") stands for the role.
        if role.lower() in value.lower().replace("-", " ").replace("_", " "):
            return f"{names} " + ("is" if single else "are each") + f" {value}"
        if single:
            return f"{names} ({value}) is the {role}"
        return f"{names} ({value}) each serve as {role}"

    phrases = [phrase(key, refs) for key, refs in groups.items()]
    text = phrases[0] + "."
    for start in range(1, len(phrases), 3):
        chunk = phrases[start : start + 3]
        text += " " + (chunk[0] if len(chunk) == 1 else ", ".join(chunk[:-1]) + " and " + chunk[-1])
        text += "."
    return text


def derive_sheet(
    title: str,
    parts: dict[str, CircuitPart],
    *,
    roles: dict[str, str],
    board_positions: dict[str, tuple[float, float]],
    power_nets: tuple[str, ...],
    net_voltages: dict[str, float] | None = None,
    omitted: frozenset[str] = frozenset(),
    revision: str = "",
    date: str = "",
    comment: str = "",
) -> ReadableSheet:
    """Group a circuit into functional blocks when nobody has written them down.

    Every part with three or more pins (an IC, a transistor) leads a block. A
    two-pin part joins the leader it reaches through the fewest signal nets;
    between equally near leaders the smaller one wins, so a base resistor
    belongs to its transistor and not to the counter that drives it. A part
    that touches only supply rails (a bypass capacitor) joins the leader it sits
    nearest on the board, which is the one it actually serves. Supply
    connectors form the power-entry block. Titles and explanations are the
    design roles already recorded for each part; nothing is invented.
    """
    rails = set(power_nets)
    order = list(parts)
    leaders = [ref for ref in order if len(parts[ref].pins) >= 3]
    on_net: dict[str, list[str]] = defaultdict(list)
    for ref in order:
        for net in parts[ref].pins.values():
            if net is not None and net not in rails and ref not in on_net[net]:
                on_net[net].append(ref)
    neighbours: dict[str, list[str]] = {ref: [] for ref in order}
    for refs in on_net.values():
        for ref in refs:
            neighbours[ref] += [other for other in refs if other != ref]
    owner = {ref: ref for ref in leaders}
    hubless: set[str] = set()
    # Hubless circuits (coupons, plain dividers): each connected signal group is a block.
    for ref in order:
        if ref in owner or not neighbours[ref]:
            continue
        group, pending = [], [ref]
        while pending:
            current = pending.pop()
            if current in group:
                continue
            group.append(current)
            pending += neighbours[current]
        if not any(member in owner for member in group):
            head = max(sorted(group, key=order.index), key=lambda r: len(neighbours[r]))
            owner[head] = head
            leaders.append(head)
            hubless.add(head)
    while True:
        claims: dict[str, str] = {}
        for ref in order:
            if ref in owner:
                continue
            near = [owner[other] for other in neighbours[ref] if other in owner]
            if near:
                claims[ref] = min(near, key=lambda h: (len(parts[h].pins), order.index(h)))
        if not claims:
            break
        owner.update(claims)

    def distance(a: str, b: str) -> float:
        (ax, ay), (bx, by) = board_positions.get(a, (0.0, 0.0)), board_positions.get(b, (0.0, 0.0))
        return math.hypot(ax - bx, ay - by)

    rail_only = [ref for ref in order if ref not in owner]
    ground_rails = {net for net in rails if _GROUND.match(net)}
    entry = [ref for ref in rail_only if _CONNECTOR.match(ref)]
    power_id = "power"
    for ref in rail_only:
        if ref in entry:
            owner[ref] = power_id
            continue
        nets = {net for net in parts[ref].pins.values() if net is not None}
        anchors = [
            leader
            for leader in leaders
            # The IC or regulator whose supply pin the part hangs on; never a signal
            # connector, and never a stage that merely shares the ground.
            if not _CONNECTOR.match(leader)
            and leader not in hubless
            and (nets - ground_rails) & set(parts[leader].pins.values())
        ] + entry
        if not anchors:
            owner[ref] = power_id
            continue
        nearest = min(anchors, key=lambda a: (round(distance(ref, a), 6), order.index(a)))
        owner[ref] = power_id if nearest in entry else nearest

    groups: list[tuple[str, str, list[str]]] = []
    power_members = [ref for ref in order if owner[ref] == power_id]
    if power_members:
        powered = any(
            net in rails and not _GROUND.match(net)
            for ref in power_members
            for net in parts[ref].pins.values()
            if net is not None
        )
        # Ground-only pads (registration holes, probe points) are not a power input.
        groups.append((power_id, "Power Input" if powered else "Ground Connections", power_members))
    for leader in leaders:
        members = [leader] + [ref for ref in order if owner[ref] == leader and ref != leader]
        heading = _heading(roles.get(leader, "") or leader)
        if leader in hubless:
            # No part leads a passive network; its nets say what it is.
            own_nets = list(
                dict.fromkeys(
                    net
                    for ref in members
                    for net in parts[ref].pins.values()
                    if net is not None and net not in rails
                )
            )
            heading = (_listed(own_nets, 2) if own_nets else heading)[:40]
        groups.append(("block-" + leader.lower(), heading, members))

    # Identical stages (four LED drivers, four test channels) share a role; name the
    # part that leads each so no two frames carry the same title.
    headings = [heading for _id, heading, _members in groups]
    groups = [
        (block_id, f"{heading} ({members[0]})" if headings.count(heading) > 1 else heading, members)
        for block_id, heading, members in groups
    ]

    supply = {net for net in power_nets if not _GROUND.match(net)}
    ground = set(power_nets) - supply
    users: dict[str, list[int]] = defaultdict(list)
    sources: dict[str, set[int]] = defaultdict(set)
    for index, (_id, _title, members) in enumerate(groups):
        for ref in members:
            for number, net in parts[ref].pins.items():
                if net is None or net in rails:
                    continue
                if index not in users[net]:
                    users[net].append(index)
                if parts[ref].geometry.kinds.get(number) in _DRIVERS:
                    sources[net].add(index)

    def connections(index: int) -> str:
        taken: dict[int, list[str]] = defaultdict(list)
        given: dict[tuple[int, ...], list[str]] = defaultdict(list)
        shared: dict[tuple[int, ...], list[str]] = defaultdict(list)
        for net, indices in users.items():
            others = tuple(i for i in indices if i != index)
            if index not in indices or not others:
                continue
            if index in sources[net]:
                given[others].append(net)
            elif sources[net]:
                taken[min(sources[net])].append(net)
            else:
                shared[others].append(net)

        def blocks_named(indices: tuple[int, ...]) -> str:
            if len(indices) > 2:
                return f"{len(indices)} other blocks"
            return _listed([f'"{groups[i][1]}"' for i in indices])

        out = [
            f"It takes {_listed(nets)} from {blocks_named((source,))}."
            for source, nets in taken.items()
        ]
        if given:
            nets = [net for group in given.values() for net in group]
            targets = tuple(sorted({i for key in given for i in key}))
            out.append(f"It drives {_listed(nets)} to {blocks_named(targets)}.")
        if shared:
            nets = [net for group in shared.values() for net in group]
            targets = tuple(sorted({i for key in shared for i in key}))
            out.append(f"It shares {_listed(nets)} with {blocks_named(targets)}.")
        return " ".join(out)

    fitted = {ref: part for ref, part in parts.items() if ref not in omitted}
    blocks = []
    for index, (block_id, heading, members) in enumerate(groups):
        paragraphs = [
            _sentences(members, parts, roles),
            *_computed_facts(
                [r for r in members if r in fitted], fitted, supply, ground, net_voltages
            ),
            connections(index),
        ]
        blocks.append(
            FunctionalBlock(
                id=block_id,
                title=heading,
                explanation="\n".join(paragraph for paragraph in paragraphs if paragraph),
                members=tuple(members),
            )
        )
    return ReadableSheet(
        title=title,
        blocks=tuple(blocks),
        supply_nets=tuple(net for net in power_nets if not _GROUND.match(net)),
        ground_nets=tuple(net for net in power_nets if _GROUND.match(net)),
        revision=revision,
        date=date,
        comment=comment,
    )


__all__ = [
    "CircuitPart",
    "FunctionalBlock",
    "ReadableSheet",
    "SheetLayout",
    "SymbolGeometry",
    "derive_sheet",
    "layout_sheet",
    "rail_named",
]
