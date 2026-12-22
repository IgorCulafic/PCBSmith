"""Real copper of a saved board as coverage maps on a regular grid."""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from pcbsmith.kicad.saved_board import Point, SavedBoard, SavedPad, SavedSegment

Grid = NDArray[np.float64]
Mask = NDArray[np.bool_]
Test = Callable[[Grid, Grid], Mask]


@dataclass(frozen=True)
class Frame:
    """Grid placement: cell (row, column) covers ``x0 + column * cell`` and onward."""

    x0: float
    y0: float
    cell: float
    nx: int
    ny: int

    @classmethod
    def around(cls, board: SavedBoard, cell: float) -> Frame:
        box = board.outline_bbox
        if box is None:
            raise ValueError("Board has no Edge.Cuts outline")
        (x0, y0), (x1, y1) = box
        return cls(
            x0, y0, cell,
            max(1, math.ceil((x1 - x0) / cell - 1e-9)), max(1, math.ceil((y1 - y0) / cell - 1e-9)),
        )

    def window(self, box: tuple[float, float, float, float]) -> tuple[slice, slice]:
        x0, y0, x1, y1 = box
        c0 = min(self.nx, max(0, math.floor((x0 - self.x0) / self.cell)))
        c1 = min(self.nx, max(0, math.ceil((x1 - self.x0) / self.cell)))
        r0 = min(self.ny, max(0, math.floor((y0 - self.y0) / self.cell)))
        r1 = min(self.ny, max(0, math.ceil((y1 - self.y0) / self.cell)))
        return slice(r0, r1), slice(c0, c1)

    def centres(self, rows: slice, columns: slice) -> tuple[Grid, Grid]:
        x = self.x0 + (np.arange(columns.start, columns.stop) + 0.5) * self.cell
        y = self.y0 + (np.arange(rows.start, rows.stop) + 0.5) * self.cell
        return x[None, :], y[:, None]

    def cell_of(self, point: Point) -> tuple[int, int]:
        column = math.floor((point[0] - self.x0) / self.cell)
        row = math.floor((point[1] - self.y0) / self.cell)
        return min(self.ny - 1, max(0, row)), min(self.nx - 1, max(0, column))

    def refined(self, factor: int) -> Frame:
        return Frame(self.x0, self.y0, self.cell / factor, self.nx * factor, self.ny * factor)


def polygon_mask(
    frame: Frame, edges: Sequence[tuple[Point, Point]], box: tuple[slice, slice]
) -> Mask:
    """Even-odd fill of unordered edges: toggle at each crossing, then accumulate."""
    rows, columns = box
    height, width = rows.stop - rows.start, columns.stop - columns.start
    toggles = np.zeros((height, width + 1), dtype=np.int32)
    first_y = frame.y0 + (rows.start + 0.5) * frame.cell
    first_x = frame.x0 + (columns.start + 0.5) * frame.cell
    for (x1, y1), (x2, y2) in edges:
        if y1 == y2:
            continue
        if y1 > y2:
            x1, y1, x2, y2 = x2, y2, x1, y1
        low = max(0, math.ceil((y1 - first_y) / frame.cell))
        high = min(height, math.ceil((y2 - first_y) / frame.cell))
        if low >= high:
            continue
        index = np.arange(low, high)
        crossing = x1 + (first_y + index * frame.cell - y1) * (x2 - x1) / (y2 - y1)
        column = np.ceil((crossing - first_x) / frame.cell).astype(np.int64)
        toggles[index, np.clip(column, 0, width)] += 1
    filled: Mask = (np.cumsum(toggles, axis=1)[:, :width] % 2).astype(bool)
    return filled


def _ring(points: Sequence[Point]) -> list[tuple[Point, Point]]:
    return [(points[i - 1], points[i]) for i in range(len(points))]


def pad_box(pad: SavedPad) -> tuple[float, float, float, float]:
    reach = math.hypot(pad.width, pad.height) / 2
    return pad.x - reach, pad.y - reach, pad.x + reach, pad.y + reach


def pad_test(pad: SavedPad, grow: float = 0.0) -> Test:
    cos, sin = math.cos(math.radians(pad.angle)), math.sin(math.radians(pad.angle))
    hx, hy = pad.width / 2, pad.height / 2

    def inside(x: Grid, y: Grid) -> Mask:
        dx, dy = x - pad.x, y - pad.y
        u, v = np.abs(dx * cos - dy * sin), np.abs(dx * sin + dy * cos)
        if pad.shape == "circle":
            return np.asarray(np.hypot(u, v) <= hx + grow)
        if pad.shape == "oval":
            radius = min(hx, hy)
            return np.asarray(
                np.hypot(np.maximum(u - hx + radius, 0), np.maximum(v - hy + radius, 0))
                <= radius + grow
            )
        return np.asarray((u <= hx + grow) & (v <= hy + grow))

    return inside


def segment_box(segment: SavedSegment) -> tuple[float, float, float, float]:
    half = segment.width / 2
    return (
        min(segment.x1, segment.x2) - half, min(segment.y1, segment.y2) - half,
        max(segment.x1, segment.x2) + half, max(segment.y1, segment.y2) + half,
    )


def segment_test(segment: SavedSegment) -> Test:
    dx, dy = segment.x2 - segment.x1, segment.y2 - segment.y1
    length2 = dx * dx + dy * dy

    def inside(x: Grid, y: Grid) -> Mask:
        px, py = x - segment.x1, y - segment.y1
        t = np.clip((px * dx + py * dy) / length2, 0, 1) if length2 else np.zeros_like(px + py)
        return np.asarray(np.hypot(px - t * dx, py - t * dy) <= segment.width / 2)

    return inside


@dataclass(frozen=True)
class CopperRaster:
    frame: Frame
    layers: tuple[str, ...]
    copper: Grid  # coverage (layer, y, x)
    inside: Grid  # board coverage 0 or 1 (y, x)
    barrel_mm2: Grid  # plated copper cross-section (y, x)

    def coverage_fraction(self) -> dict[str, float]:
        """Copper share of the board area on each layer."""
        area = float(self.inside.sum())
        return {
            name: float((self.copper[i] * self.inside).sum()) / area
            for i, name in enumerate(self.layers)
        }


def coverage(frame: Frame, items: Sequence[tuple[tuple[float, float, float, float], Test]],
             polygons: Sequence[Sequence[Point]] = (), *, samples: int = 3) -> Grid:
    """Area fraction of every cell covered by the union of the shapes."""
    fine = frame.refined(samples)
    mask = np.zeros((fine.ny, fine.nx), dtype=bool)
    for box, test in items:
        rows, columns = fine.window(box)
        if rows.start < rows.stop and columns.start < columns.stop:
            mask[rows, columns] |= test(*fine.centres(rows, columns))
    for polygon in polygons:
        if len(polygon) < 3:
            continue
        xs, ys = [p[0] for p in polygon], [p[1] for p in polygon]
        window = fine.window((min(xs), min(ys), max(xs), max(ys)))
        mask[window] |= polygon_mask(fine, _ring(polygon), window)
    return np.asarray(
        mask.reshape(frame.ny, samples, frame.nx, samples).mean(axis=(1, 3)), dtype=np.float64
    )


def rasterise(
    board: SavedBoard, cell: float, *, plating_mm: float = 0.02, plated_vias: bool = True
) -> CopperRaster:
    """All copper, whatever its net: heat does not care about nets."""
    frame = Frame.around(board, cell)
    whole = (slice(0, frame.ny), slice(0, frame.nx))
    inside = polygon_mask(frame, board.outline, whole).astype(np.float64)
    if not inside.any():
        raise ValueError("Board outline is not closed")
    pads = list(board.pads())
    layers = []
    for name in board.copper_layers:
        shapes: list[tuple[tuple[float, float, float, float], Test]] = [
            (segment_box(s), segment_test(s)) for s in board.segments if s.layer == name
        ]
        shapes += [
            (pad_box(p), pad_test(p)) for p in pads
            if p.on_layer(name) and p.kind != "np_thru_hole"
        ]
        for via in board.vias:
            ring = SavedSegment(via.x, via.y, via.x, via.y, via.size, name, via.net)
            shapes.append((segment_box(ring), segment_test(ring)))
        fills = [poly for z in board.all_zones() for layer, poly in z.filled if layer == name]
        layers.append(coverage(frame, shapes, fills) * inside)
    barrel = np.zeros((frame.ny, frame.nx))
    if plated_vias:
        holes = [(v.x, v.y, v.drill) for v in board.vias]
        holes += [(p.x, p.y, p.drill) for p in pads if p.kind == "thru_hole" and p.drill > 0]
        for x, y, drill in holes:
            barrel[frame.cell_of((x, y))] += math.pi * drill * plating_mm
    return CopperRaster(frame, board.copper_layers, np.stack(layers), inside, barrel * inside)
