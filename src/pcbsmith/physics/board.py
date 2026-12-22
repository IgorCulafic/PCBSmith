"""Voltage drop, current and temperature of one saved, filled project board."""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from pcbsmith.components import ComponentCardError, find_card
from pcbsmith.kicad.library import parse_sexpr
from pcbsmith.kicad.native_edits import atom, child, children, reference
from pcbsmith.kicad.saved_board import SavedBoard, net_name, read_saved_board
from pcbsmith.native_project import (
    NativeProjectSpec,
    embedded_symbols,
    project_netlist_parts,
    symbol_description,
    symbol_pins,
)
from pcbsmith.netlist_rules import PartIntent, _Netlist, parts_from_pin_facts
from pcbsmith.physics.loads import LoadModel, derive_loads
from pcbsmith.physics.network import NetFlow, solve_net
from pcbsmith.physics.raster import CopperRaster, Grid, pad_box, pad_test, rasterise
from pcbsmith.physics.thermal import ThermalField, ThermalGrid, solve_board
from pcbsmith.rule_profiles import PcbRuleProfile

DEFAULT_AMBIENT_C = 25.0
PLATING_MM = 0.02
MAX_CELLS = 60_000


@dataclass(frozen=True)
class CopperStack:
    copper_mm: tuple[float, ...]
    dielectric_mm: tuple[float, ...]
    plated: bool
    # Copper layers are joined at a hole: by plating, or by a wire or rivet soldered into
    # it, which has more copper than the barrel assumed for it here.
    joined: bool

    @classmethod
    def from_profile(cls, profile: PcbRuleProfile, layers: tuple[str, ...]) -> CopperStack:
        fab = profile.geometry
        outer = fab.outer_copper_thickness_um / 1000
        inner = (fab.inner_copper_thickness_um or fab.outer_copper_thickness_um) / 1000
        copper = tuple(
            outer if name in {"F.Cu", "B.Cu"} else inner for name in layers
        )
        declared = fab.layer_stack
        gaps = max(1, len(layers) - 1)
        if declared is not None and len(declared.dielectrics) == gaps:
            dielectric = tuple(d.thickness_mm for d in declared.dielectrics)
        else:
            dielectric = (max(0.1, fab.board_thickness_mm - sum(copper)) / gaps,) * gaps
        by_hand = fab.via_process == "manual_rivet_or_wire"
        plated = fab.plated_through_vias_available is not False and not (
            by_hand or fab.via_process == "none")
        return cls(copper, dielectric, plated, plated or by_hand)


@dataclass(frozen=True)
class BoardPhysics:
    board: SavedBoard
    netlist: _Netlist
    loads: LoadModel
    stack: CopperStack
    flows: dict[str, NetFlow]
    raster: CopperRaster
    heat_w: Grid
    field: ThermalField
    part_board_c: dict[str, float]  # hottest copper under the part's pads
    unknown: dict[str, str]  # what stops a complete answer

    @property
    def hottest_c(self) -> float:
        return float((self.field.temperature_c() * (self.raster.inside > 0)).max())


def netlist_for(spec: NativeProjectSpec, schematic: Path) -> _Netlist:
    symbols = embedded_symbols(spec, parse_sexpr(schematic.read_text(encoding="utf-8")))
    return _Netlist(
        project_netlist_parts(spec, symbols), spec.net_voltages, spec.net_currents,
        spec.ambient_max_c,
    )


def netlist_from_board(
    board: SavedBoard, schematic: Path, *, net_voltages: Mapping[str, float] | None = None,
    net_currents: Mapping[str, float] | None = None, ambient_max_c: float | None = None,
) -> _Netlist:
    """Parts and nets of a board that has no PCBSmith specification.

    Nets come from the board's own pads, pin names and types from the symbols embedded in
    its flat schematic. A card applies only when the MPN field, or else the value, is
    exactly the card's part number and the symbol agrees.
    """
    tree = parse_sexpr(schematic.read_text(encoding="utf-8"))
    if children(tree, "sheet"):
        raise ValueError("Hierarchical schematics are not supported without a specification")
    libraries = children(tree, "lib_symbols")
    symbols = {atom(n[1]): n for lib in libraries for n in children(lib, "symbol")}
    intents, facts = [], {}
    for instance in children(tree, "symbol"):
        name = reference(instance)
        footprint = board.footprint(name) if name and not name.startswith("#") else None
        if name is None or footprint is None:
            continue
        symbol = atom(child(instance, "lib_id")[1])
        properties = {atom(p[1]): atom(p[2]) for p in children(instance, "property")}
        nets = {p.number: net_name(p.net) for p in footprint.pads if p.number}
        pins = symbol_pins(symbols[symbol])
        for number, pin in pins.items():
            facts[symbol, number] = (atom(child(pin, "name")[1]), atom(pin[1]))
        value = properties.get("Value", "")
        limits: dict[str, float] = {}
        for candidate in (properties.get("MPN", ""), value):
            try:
                card = find_card(candidate, symbol) if candidate else None
            except (ComponentCardError, OSError):
                continue
            if card is not None and card.symbol == symbol and card.support_status == "reviewed":
                limits = dict(card.limits)
                break
        dnp = any(atom(d[1]) == "yes" for d in children(instance, "dnp"))
        intents.append(PartIntent(
            name, symbol, value, not dnp, {n: nets.get(n) for n in pins},
            mpn=properties.get("MPN", ""), limits=limits, limits_source="component card",
            footprint=properties.get("Footprint", ""),
            description=symbol_description(symbols[symbol]),
        ))
    if not intents:
        raise ValueError("No schematic symbol matches a footprint on the board")
    return _Netlist(
        parts_from_pin_facts(intents, facts), net_voltages, net_currents, ambient_max_c)


def _pad_cells(raster: CopperRaster, board: SavedBoard, reference: str) -> Grid:
    """Share of each copper cell covered by the part's pads, per layer."""
    cover = np.zeros_like(raster.copper)
    footprint = board.footprint(reference)
    for pad in footprint.pads if footprint else ():
        if pad.kind == "np_thru_hole":
            continue
        for i, layer in enumerate(raster.layers):
            if not pad.on_layer(layer):
                continue
            rows, columns = raster.frame.window(pad_box(pad))
            hit = pad_test(pad)(*raster.frame.centres(rows, columns)).astype(np.float64)
            if not hit.any():  # a pad smaller than a cell still lands in one
                cover[(i, *raster.frame.cell_of((pad.x, pad.y)))] += pad.area / (
                    raster.frame.cell**2)
            else:
                cover[i, rows, columns] = np.maximum(cover[i, rows, columns], hit)
    return cover * (raster.inside > 0)


def analyse(
    board: SavedBoard, netlist: _Netlist, profile: PcbRuleProfile, *,
    ambient_c: float | None = None, declared_power_w: Mapping[str, float] | None = None,
    cell_mm: float | None = None,
) -> BoardPhysics:
    ambient = netlist.ambient_max_c if ambient_c is None else ambient_c
    if ambient is None:
        ambient = DEFAULT_AMBIENT_C
    loads = derive_loads(netlist, declared_power_w)
    unknown = dict(loads.unknown)
    stack = CopperStack.from_profile(profile, board.copper_layers)
    copper = dict(zip(board.copper_layers, stack.copper_mm, strict=True))
    if any(not z.is_keepout and not z.filled for z in board.all_zones()):
        unknown["copper pours"] = "at least one pour is not filled in the saved board"
    flows = {}
    on_board = {(p.reference, p.number): net_name(p.net) for p in board.pads()}
    for net, demand in loads.net_loads.items():
        wrong = sorted(
            f"{r}.{p}" for r, p in (*demand, loads.sources[net]) if on_board.get((r, p)) != net
        )
        if wrong:
            unknown[net] = f"board pads disagree with the netlist: {', '.join(wrong)}"
            continue
        flows[net] = solve_net(
            board, net, loads.sources[net], demand, copper_thickness_mm=copper,
            layer_gap_mm=sum(stack.dielectric_mm), plating_mm=PLATING_MM if stack.joined else 0.0,
            temperature_c=ambient,
        )
    box = board.outline_bbox
    if box is None:
        raise ValueError("Board has no Edge.Cuts outline")
    area = (box[1][0] - box[0][0]) * (box[1][1] - box[0][1])
    cell = cell_mm or max(0.25, math.sqrt(area / MAX_CELLS))
    raster = rasterise(board, cell, plating_mm=PLATING_MM, plated_vias=stack.joined)
    heat = np.zeros_like(raster.copper)
    covers: dict[str, Grid] = {}
    for part in netlist.parts:
        cover = _pad_cells(raster, board, part.reference)
        if cover.any():
            covers[part.reference] = cover
        source = loads.heat.get(part.reference)
        if source is not None:
            if cover.any():
                heat += cover * (source.power_w / float(cover.sum()))
            else:
                unknown[part.reference] = "part has no pads on the board"
    for flow in flows.values():
        for track in flow.tracks:
            if track.power_w <= 0:
                continue
            s, layer = track.segment, raster.layers.index(track.segment.layer)
            steps = max(1, math.ceil(s.length / cell))
            for k in range(steps):
                t = (k + 0.5) / steps
                at = raster.frame.cell_of((s.x1 + t * (s.x2 - s.x1), s.y1 + t * (s.y2 - s.y1)))
                heat[(layer, *at)] += track.power_w / steps
        for name, x, y, watts in flow.pour_heat:
            heat[(raster.layers.index(name), *raster.frame.cell_of((x, y)))] += watts
    lost = float((heat * (raster.inside <= 0)).sum())
    if lost > 0:  # copper drawn on the board edge; keep the balance on the board
        heat *= raster.inside > 0
        heat *= (float(heat.sum()) + lost) / float(heat.sum())
    grid = ThermalGrid(
        cell, raster.copper, stack.copper_mm, stack.dielectric_mm, raster.inside,
        raster.barrel_mm2,
    )
    field = solve_board(grid, heat, ambient_c=ambient)
    celsius = field.temperature_c()
    return BoardPhysics(
        board=board, netlist=netlist, loads=loads, stack=stack, flows=flows, raster=raster,
        heat_w=heat, field=field,
        part_board_c={r: float(celsius[cover > 0].max()) for r, cover in covers.items()},
        unknown=unknown,
    )


def analyse_project(
    board_file: Path, spec: NativeProjectSpec, *, ambient_c: float | None = None,
    declared_power_w: Mapping[str, float] | None = None, cell_mm: float | None = None,
) -> BoardPhysics:
    return analyse(
        read_saved_board(board_file), netlist_for(spec, board_file.with_suffix(".kicad_sch")),
        spec.profile, ambient_c=ambient_c, cell_mm=cell_mm,
        declared_power_w=spec.part_power_w if declared_power_w is None else declared_power_w,
    )
