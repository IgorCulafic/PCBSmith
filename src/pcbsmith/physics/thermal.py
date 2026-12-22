"""Steady-state temperature of a populated board in still air.

Model: every copper layer is a sheet of cells whose lateral conductance follows the real
copper coverage; laminate cells sit between the sheets; plated barrels bridge them; both
faces lose heat by natural convection and radiation that depend on the local
temperature. No fitted constant: material values and textbook correlations only.

Correlations (horizontal plate in air, laminar, Holman's simplified forms): top
``1.32 (dT/L)^0.25``, underside ``0.59 (dT/L)^0.25``, vertical ``1.42 (dT/L)^0.25``
W/m2K with L the plate's mean side in metres.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

import numpy as np
from numpy.typing import NDArray

from pcbsmith.physics.graph import Graph, Solver

COPPER_W_MK = 385.0
STEFAN_BOLTZMANN = 5.670374419e-8
KELVIN = 273.15
Orientation = Literal["horizontal", "vertical"]
Grid = NDArray[np.float64]


@dataclass(frozen=True)
class ThermalMaterials:
    """Laminate and surface values; the defaults are ordinary masked FR-4."""

    # Measured on FR-4 laminate by Brooks and Adam (C-Therm instrument).
    laminate_in_plane_w_mk: float = 0.68
    laminate_through_w_mk: float = 0.51
    # Solder mask radiates almost like a black body; bare copper hardly radiates.
    emissivity_laminate: float = 0.9
    emissivity_copper: float = 0.9


@dataclass(frozen=True)
class ThermalGrid:
    """Rasterised board. ``copper`` is coverage 0..1 as (layer, y, x), top layer first."""

    cell_mm: float
    copper: Grid
    copper_thickness_mm: tuple[float, ...]
    dielectric_thickness_mm: tuple[float, ...]
    inside: Grid  # 1 where the cell is board
    barrel_mm2: Grid  # plated-barrel copper cross-section through the whole board, (y, x)

    def __post_init__(self) -> None:
        layers = self.copper.shape[0]
        if (
            layers < 1
            or len(self.copper_thickness_mm) != layers
            or len(self.dielectric_thickness_mm) != max(1, layers - 1)
            or self.inside.shape != self.copper.shape[1:]
            or self.barrel_mm2.shape != self.copper.shape[1:]
        ):
            raise ValueError("Thermal grid layers and shapes disagree")
        if self.cell_mm <= 0 or min(self.dielectric_thickness_mm) <= 0:
            raise ValueError("Thermal grid dimensions must be positive")


@dataclass(frozen=True)
class ThermalField:
    ambient_c: float
    rise_k: Grid  # (copper layer, y, x)
    power_w: float
    dissipated_w: float
    outer_iterations: int

    def temperature_c(self) -> Grid:
        return self.ambient_c + self.rise_k


def solve_board(
    grid: ThermalGrid,
    power_w: Grid,
    *,
    ambient_c: float = 25.0,
    materials: ThermalMaterials | None = None,
    orientation: Orientation = "horizontal",
    laminate_cells: int = 3,
) -> ThermalField:
    """Temperature rise for heat ``power_w`` (copper layer, y, x) entering the copper."""
    if power_w.shape != grid.copper.shape or float(power_w.min()) < 0:
        raise ValueError("Heat sources must match the copper layers and be non-negative")
    if float((power_w * (1 - (grid.inside > 0))).sum()) > 0:
        raise ValueError("Heat source lies outside the board")
    materials = materials or ThermalMaterials()
    h = grid.cell_mm * 1e-3
    layers, ny, nx = grid.copper.shape
    gaps = grid.dielectric_thickness_mm
    # Sheets: copper, laminate x n, copper, ... A one-layer board ends in laminate.
    sheets = 1 + len(gaps) * laminate_cells + (layers - 1 if layers > 1 else 0)
    copper_sheet = [i * (laminate_cells + 1) for i in range(layers)]
    sheet_k = np.zeros((sheets, ny, nx))  # lateral conductance per square, W/K
    vertical = np.zeros((sheets - 1, ny, nx))
    for i, z in enumerate(copper_sheet):
        sheet_k[z] = COPPER_W_MK * grid.copper_thickness_mm[i] * 1e-3 * grid.copper[i]
    for i, gap in enumerate(gaps):
        # Copper sheets are thin and sit on the laminate faces: n laminate cells of
        # thickness gap / n, with half-cell links to the faces.
        dz = gap * 1e-3 / laminate_cells
        first = copper_sheet[i] + 1
        sheet_k[first : first + laminate_cells] = materials.laminate_in_plane_w_mk * dz
        through = materials.laminate_through_w_mk * h * h + COPPER_W_MK * grid.barrel_mm2 * 1e-6
        lower_face = i + 1 < layers
        for j in range(laminate_cells + (1 if lower_face else 0)):
            distance = dz / 2 if j in (0, laminate_cells) else dz
            vertical[copper_sheet[i] + j] = through / distance
    board = grid.inside > 0
    sheet_k *= board
    # A copper-free outer face still has laminate to spread heat along the surface; a
    # vanishing sheet conductance would only isolate it laterally, which is correct.
    with np.errstate(divide="ignore", invalid="ignore"):
        gx = np.nan_to_num(
            2 * sheet_k[:, :, 1:] * sheet_k[:, :, :-1] / (sheet_k[:, :, 1:] + sheet_k[:, :, :-1])
        )
        gy = np.nan_to_num(
            2 * sheet_k[:, 1:] * sheet_k[:, :-1] / (sheet_k[:, 1:] + sheet_k[:, :-1])
        )
    gz = vertical * board
    source = np.zeros((sheets, ny, nx))
    for i, z in enumerate(copper_sheet):
        source[z] = power_w[i]
    total = float(power_w.sum())
    ys, xs = np.nonzero(board)
    side = 0.5 * h * float((np.ptp(ys) + 1) + (np.ptp(xs) + 1)) if ys.size else h
    ambient_k = ambient_c + KELVIN
    emissivity = [
        materials.emissivity_laminate
        + (materials.emissivity_copper - materials.emissivity_laminate) * coverage
        for coverage in (grid.copper[0], grid.copper[-1] if layers > 1 else np.zeros((ny, nx)))
    ]
    constants = (1.42, 1.42) if orientation == "vertical" else (1.32, 0.59)
    area = h * h * board
    rise = np.where(board, total / max(1e-12, float(area.sum()) * 18.0), 0.0) * np.ones_like(source)
    inside = np.broadcast_to(board, source.shape)
    ids = np.full(source.shape, -1, dtype=np.int64)
    ids[inside] = np.arange(int(inside.sum()))
    ends = [
        (ids[:, :, :-1], ids[:, :, 1:], gx), (ids[:, :-1], ids[:, 1:], gy), (ids[:-1], ids[1:], gz)
    ]
    links = [(a[g > 0], b[g > 0], g[g > 0]) for a, b, g in ends]
    a_ids, b_ids, conductance = (np.concatenate(items) for items in zip(*links, strict=True))
    solver: Solver | None = None
    outer = 0
    for outer in range(1, 31):  # noqa: B007 - the count is reported
        leak = np.zeros_like(source)
        for face, epsilon, constant in zip((0, sheets - 1), emissivity, constants, strict=True):
            surface = np.maximum(rise[face], 0.0)
            absolute = surface + ambient_k
            film = constant * (surface / side) ** 0.25 + epsilon * STEFAN_BOLTZMANN * (
                absolute**2 + ambient_k**2
            ) * (absolute + ambient_k)
            leak[face] += film * area
        graph = Graph(a_ids, b_ids, conductance, leak[inside])
        solver = solver or Solver(graph)
        updated = np.zeros_like(source)
        updated[inside], _ = solver.solve(
            source[inside], graph=graph, start=rise[inside], tolerance=1e-6
        )
        change = float(np.abs(updated - rise).max())
        rise = updated
        if change < 0.02:
            break
    else:
        raise RuntimeError("Surface cooling did not converge")
    return ThermalField(
        ambient_c=ambient_c,
        rise_k=rise[copper_sheet],
        power_w=total,
        dissipated_w=float((leak * rise).sum()),
        outer_iterations=outer,
    )
