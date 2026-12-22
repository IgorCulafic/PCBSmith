"""Board-geometry rules 14.1-14.16 and 14.18-14.22 over a saved KiCad board (rulebook section 14).

Promoted by the user on 2026-12-14 from the verified video corpus
(docs/reference/videos/corpus-2026-12-13/). Every rule reads the typed saved-board
model (``saved_board.py``) and the board's declared process (``PcbRuleProfile``):
assembly, solder-mask and silkscreen rules only apply when the profile says that
process is used. Figures that are one speaker's habit are parameters and say so.
"""

from __future__ import annotations

import json
import math
import re
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from statistics import median
from typing import Any, Literal

from shapely import STRtree, affinity
from shapely.geometry import Point as Dot
from shapely.geometry import Polygon, box
from shapely.ops import unary_union

from pcbsmith.circuit.models import ReviewFinding
from pcbsmith.kicad.saved_board import (
    Point,
    SavedBoard,
    SavedFootprint,
    SavedPad,
    SavedVia,
    SavedZone,
    board_to_local,
    net_name,
    point_in_polygon,
    point_inside_outline,
    point_segment_distance,
)

Severity = Literal["blocker", "warning", "style"]

EXPOSED_PAD_AREA_RATIO = 3.0  # an SMD pad this many times its siblings' median is an EP
EXPOSED_PAD_MIN_AREA_MM2 = 1.0
EP_VIA_DRILL_MAX_MM = 0.30  # #128 [105:13], #93 [16:38]: open vias under paste
EP_VIA_DRILL_TARGET_MM = 0.25  # #144 [22:08], #105 [24:49]
HEAT_PAD_MIN_MM = 1.5  # smaller pads have no room for a via that keeps the solder
HEAT_PAD_MIN_LEGS = 6
HEAT_PAD_VIA_REACH_MM = 0.5
GND_VIA_MAX_MM = 1.5  # "very close to that pad" (#166 [81:10]); no video gives a figure
FIDUCIALS_PER_SIDE = 3  # #128 [93:39], #165 [112:15]
ANTENNA_EDGE_MAX_MM = 1.0
SWITCHER_MARGIN_MM = 1.0
# ISO 7045 pan-head screw head diameter d_k (max), by thread. An assumption: the
# board does not say which screw is used; findings state it.
SCREW_HEAD_DIAMETER_MM = {"M2": 4.0, "M2.5": 5.0, "M3": 6.0, "M4": 8.0, "M5": 10.0}
SCREW_HEAD_CLEARANCE_MM = 0.2
_REFLOW = {"reflow", "mixed_hand_and_reflow"}
# "Rev A", "Revision 2", "r001", "v1.2", "2026-12-14"; not designators such as R1 or V5.
_REVISION = re.compile(
    r"\brev(ision)?([\s.:]+[A-Z0-9]{1,3}|\d{1,3})\b|\b[rR]\d{3,}\b|\b[vV]\d+\.\d+\b|\b\d{4}-\d{2}-\d{2}\b",
    re.IGNORECASE,
)
_SMALL_CHIP = re.compile(r"(0201|0402|0603Metric|1005Metric)")
_GROUND = re.compile(r"^/?([ADPS]?GND\w*|VSS\w*|0V)$", re.IGNORECASE)


@dataclass(frozen=True)
class BoardRuleContext:
    """The declared process plus parts the netlist identifies (from the design spec)."""

    assembly_process: str = "not_declared"
    solder_mask_process: str = "not_declared"
    silkscreen_process: str = "not_declared"
    via_process: str = "not_declared"
    switching_refs: frozenset[str] = field(default_factory=frozenset)
    crystal_refs: frozenset[str] = field(default_factory=frozenset)

    @property
    def reflow(self) -> bool:
        return self.assembly_process in _REFLOW

    @property
    def plated_vias(self) -> bool:
        return self.via_process not in {"manual_rivet_or_wire", "none"}

    @property
    def printed_silk(self) -> bool:
        return self.silkscreen_process == "printed"


def _finding(rule: str, severity: Severity, where: str, evidence: str, action: str, *,
             refs: Iterable[str] = (), nets: Iterable[str | None] = ()) -> ReviewFinding:
    clean_nets = sorted({n for n in (net_name(n) for n in nets) if n})
    return ReviewFinding(
        rule=rule, severity=severity, scope="net" if clean_nets else "component",
        where=where, evidence=evidence, suggested_action=action, source="check",
        category="board-geometry", component_refs=tuple(sorted(set(refs))),
        net_refs=tuple(clean_nets),
    )


def is_ground(net: str | None) -> bool:
    return net is not None and bool(_GROUND.match(net))


def exposed_pads(footprint: SavedFootprint) -> list[SavedPad]:
    """SMD pads that are exposed/thermal pads (EP): heatsink-flagged, sharing their number
    with plated holes (via-in-pad patterns), or much larger than their siblings."""
    smd = [p for p in footprint.pads if p.kind == "smd"]
    if len(footprint.pads) < 3 or not smd:
        return []
    numbers = [p.number for p in footprint.pads if p.number]
    shared = {n for n in numbers if numbers.count(n) > 1}  # a tab repeats a pin number
    found = []
    for pad in smd:
        others = [p.area for p in smd if p is not pad and p.number != pad.number]
        ratio = pad.area / median(others) if others and median(others) > 0 else 0.0
        large = (ratio >= EXPOSED_PAD_AREA_RATIO and pad.area >= EXPOSED_PAD_MIN_AREA_MM2) or (
            ratio >= 2.0 and pad.area >= 4.0 and pad.area == max(p.area for p in smd))
        if large or "pad_prop_heatsink" in pad.properties or pad.number in shared:
            found.append(pad)
    return found


def _holes_in(board: SavedBoard, footprint: SavedFootprint, pad: SavedPad
              ) -> list[tuple[str, float, Point]]:
    """(label, drill, centre) of every via or plated footprint hole inside a pad."""
    holes = [(f"via at ({v.x:.2f}, {v.y:.2f})", v.drill, (v.x, v.y)) for v in board.vias
             if pad.distance_to((v.x, v.y)) == 0 and not (v.filled and v.capped)]
    holes += [(f"{footprint.reference} hole {p.number}", p.drill, (p.x, p.y))
              for p in footprint.pads if p.kind == "thru_hole" and p is not pad
              and pad.distance_to((p.x, p.y)) == 0]
    return holes


def check_via_in_pad(board: SavedBoard, ctx: BoardRuleContext) -> list[ReviewFinding]:
    """14.1: no open via overlaps a non-thermal SMD pad, whatever its net."""
    findings = []
    for footprint in board.footprints:
        eps = {id(p) for p in exposed_pads(footprint)}
        for pad in footprint.pads:
            if pad.kind != "smd" or id(pad) in eps or not _has_paste(pad):
                continue  # pads without paste (test points, net ties) are not soldered
            for via in board.vias:
                if via.filled and via.capped:
                    continue  # via-in-pad-plated-over (KiCad filling + capping)
                if not any(pad.on_layer(layer) for layer in _via_layers(via, board)):
                    continue
                gap = pad.distance_to((via.x, via.y))
                if via.size / 2 - gap <= 1e-6:
                    continue
                hole = gap < via.drill / 2
                severity: Severity
                if hole:
                    severity = "blocker" if ctx.reflow else "warning"
                    what = f"its {via.drill:g} mm hole lies inside"
                    why = ("An open via in a pad wicks solder away during reflow and fabs "
                           "charge extra to fill it")
                else:
                    severity = "warning" if ctx.reflow else "style"
                    what = f"its ring overlaps the edge of ({via.size / 2 - gap:.2f} mm)"
                    why = ("Solder can run onto the ring and down the hole; the video advice "
                           "is close to the pad, not in it")
                findings.append(_finding(
                    "14.1", severity, f"{footprint.reference}.{pad.number}",
                    f"Via at ({via.x:.2f}, {via.y:.2f}) (net {net_name(via.net)}): {what} SMD "
                    f"pad {footprint.reference}.{pad.number}. {why} (#70 [13:44], #128 "
                    "[99:17], #166 [81:37]).",
                    "Move the via just outside the pad on a short wide stub, or set the via "
                    "to filled and capped (KiCad via properties) and order that process.",
                    refs=[footprint.reference], nets=[via.net, pad.net],
                ))
    return findings


def _has_paste(pad: SavedPad) -> bool:
    return any(layer.endswith(".Paste") for layer in pad.layers)


# Packages whose every copper pad is soldered to a lead. Sockets, battery holders, modules,
# jumpers and test points have pads that stay bare on purpose and are not judged.
_SOLDERED_LIBRARY = re.compile(
    r"^(Package_(?!.*THT)|Resistor_SMD|Capacitor_SMD|Capacitor_Tantalum_SMD|Diode_SMD|LED_SMD|"
    r"Inductor_SMD|Crystal)")
_LEADLESS = re.compile(r"^Package_(DFN_QFN|LGA|SON)")
PASTE_MIN_SHARE = 0.3
PASTE_MAX_SHARE = 0.9


def _pad_shape(pad: SavedPad) -> Polygon:
    """The pad's outline; rounded corners are ignored (a few percent of the area)."""
    if pad.shape == "circle":
        return Dot(pad.x, pad.y).buffer(pad.width / 2)
    return affinity.rotate(box(pad.x - pad.width / 2, pad.y - pad.height / 2, pad.x + pad.width / 2,
                      pad.y + pad.height / 2), -pad.angle, origin=(pad.x, pad.y))


def check_solder_paste(board: SavedBoard, ctx: BoardRuleContext) -> list[ReviewFinding]:
    """14.18: each soldered pad gets paste, and an exposed pad is not flooded with it."""
    if not ctx.reflow:
        return []
    findings = []
    for footprint in board.footprints:
        if not footprint.fitted or not _SOLDERED_LIBRARY.match(footprint.library):
            continue
        if footprint.drawn_paste or any(
            p.shape == "custom" and _has_paste(p) for p in footprint.pads
        ):
            continue  # openings of a shape this model does not hold
        openings = [_pad_shape(p) for p in footprint.pads if p.kind == "smd" and _has_paste(p)]
        near = STRtree(openings)
        leadless = bool(_LEADLESS.match(footprint.library))
        big = {id(p) for p in exposed_pads(footprint)}
        for pad in footprint.pads:
            copper = any(layer.endswith(".Cu") for layer in pad.layers)
            if pad.kind != "smd" or not copper or pad.paste_adjusted or pad.shape == "custom":
                continue
            shape = _pad_shape(pad)
            covering = unary_union([openings[i] for i in near.query(shape)])
            share = covering.intersection(shape).area / shape.area
            where = f"{footprint.reference}.{pad.number}"
            exposed = id(pad) in big
            if share < (PASTE_MIN_SHARE if not exposed else 0.01):
                findings.append(_finding(
                    "14.18", "warning", where,
                    f"SMD pad {where} has solder paste on {100 * share:.0f} % of its area, so "
                    "the stencil leaves it without solder and reflow makes no joint.",
                    f"Add the paste layer to the pad, or paste openings over it, in "
                    f"{footprint.name}.",
                    refs=[footprint.reference], nets=[pad.net],
                ))
            elif exposed and leadless and share > PASTE_MAX_SHARE and min(
                pad.width, pad.height) >= 2.5:
                findings.append(_finding(
                    "14.18", "warning", where,
                    f"The exposed pad {where} is covered with solder paste over "
                    f"{100 * share:.0f} % of its area. The part floats on it and the pins at "
                    "its edge may not touch their solder.",
                    "Divide the paste into windows covering about 50-80 %, or follow the "
                    "stencil drawing in the part's datasheet.",
                    refs=[footprint.reference], nets=[pad.net],
                ))
    return findings


def _via_layers(via: SavedVia, board: SavedBoard) -> tuple[str, ...]:
    if len(via.layers) == 2 and board.copper_layers:
        start, end = via.layers
        if start in board.copper_layers and end in board.copper_layers:
            i, j = board.copper_layers.index(start), board.copper_layers.index(end)
            low, high = min(i, j), max(i, j)
            return board.copper_layers[low:high + 1]
    return via.layers


def check_exposed_pad_vias(board: SavedBoard, ctx: BoardRuleContext) -> list[ReviewFinding]:
    """14.2: open vias inside a reflowed exposed pad are small enough not to drain paste."""
    if not ctx.reflow:
        return []
    findings = []
    for footprint in board.footprints:
        for pad in exposed_pads(footprint):
            holes = _holes_in(board, footprint, pad)
            large = [h for h in holes if h[1] > EP_VIA_DRILL_MAX_MM + 1e-9]
            loose = [h for h in holes if EP_VIA_DRILL_TARGET_MM + 1e-9 < h[1]
                     <= EP_VIA_DRILL_MAX_MM + 1e-9]
            where = f"{footprint.reference}.{pad.number}"
            if large:
                findings.append(_finding(
                    "14.2", "warning", where,
                    f"Exposed pad {where} holds {len(large)} hole(s) with finished drill above "
                    f"{EP_VIA_DRILL_MAX_MM} mm ({', '.join(f'{h[0]} {h[1]:g} mm' for h in large)}"
                    "). Open barrels this size drain solder paste from under the part "
                    "(#128 [105:13], #93 [16:38]).",
                    f"Use {EP_VIA_DRILL_TARGET_MM}-{EP_VIA_DRILL_MAX_MM} mm drills, place them "
                    "toward the pad perimeter, or have them filled and capped.",
                    refs=[footprint.reference], nets=[pad.net],
                ))
            elif loose:
                findings.append(_finding(
                    "14.2", "style", where,
                    f"Exposed pad {where} uses {loose[0][1]:g} mm thermal vias; "
                    f"{EP_VIA_DRILL_TARGET_MM} mm is the smaller target several videos use.",
                    f"Prefer {EP_VIA_DRILL_TARGET_MM} mm if the fab allows it.",
                    refs=[footprint.reference], nets=[pad.net],
                ))
    return findings


def check_heat_pad_is_joined(board: SavedBoard, ctx: BoardRuleContext) -> list[ReviewFinding]:
    """14.23: the heat pad in the middle of a chip reaches the ground copper of other layers."""
    if not ctx.plated_vias:
        return []
    findings = []
    for footprint in board.footprints:
        for pad in exposed_pads(footprint):
            legs = [p for p in footprint.pads if p.number and p.number != pad.number]
            if min(pad.width, pad.height) < HEAT_PAD_MIN_MM or not is_ground(pad.net) or len(
                {p.number for p in legs}) < HEAT_PAD_MIN_LEGS:
                continue
            # Tabs at one end and the mounting pads of switches are another matter: only a pad
            # in the middle of the legs has no way out on its own side.
            around = [board_to_local((pad.x, pad.y), pad.angle, (p.x, p.y)) for p in legs]
            middle = all(abs(min(v[i] for v in around) + max(v[i] for v in around)) / 2 < 0.6
                         for i in (0, 1))
            side = "B.Cu" if pad.on_layer("B.Cu") else "F.Cu"
            others = [z for z in board.all_zones() if not z.is_keepout and z.net == pad.net
                      and any(layer.endswith(".Cu") and layer != side for layer in z.layers)]
            if not middle or not others:
                continue
            holes = [(v.x, v.y) for v in board.vias if v.net == pad.net]
            holes += [(p.x, p.y) for p in footprint.pads
                      if p.kind == "thru_hole" and p.net == pad.net]
            if any(pad.distance_to(h) <= HEAT_PAD_VIA_REACH_MM for h in holes):
                continue
            where = f"{footprint.reference}.{pad.number}"
            findings.append(_finding(
                "14.23", "warning", where,
                f"The heat pad {where} ({pad.width:g} x {pad.height:g} mm) has no via, although "
                "ground copper lies on another layer. Its heat stays in the copper of one side, "
                "and the pins around it leave little room there.",
                f"Put vias of at most {EP_VIA_DRILL_MAX_MM} mm drill into the pad, about 1.2 mm "
                "apart, or follow the land pattern in the datasheet.",
                refs=[footprint.reference], nets=[pad.net],
            ))
    return findings


def _zone_covers(zone: SavedZone, layer: str, point: Point, board: SavedBoard) -> bool:
    if zone.is_keepout or layer not in zone.layers:
        return False
    if board.filled and zone.filled:
        return any(fl == layer and point_in_polygon(point, poly) for fl, poly in zone.filled)
    return bool(zone.outline) and point_in_polygon(point, zone.outline)


def check_ground_pad_vias(board: SavedBoard, ctx: BoardRuleContext) -> list[ReviewFinding]:
    """14.3: an SMD ground pad on a board with a ground plane has a nearby ground via."""
    if not ctx.plated_vias:
        return []  # hand-fitted rivets and wires are placed for routing, not per pad
    planes = [z for z in board.all_zones() if not z.is_keepout and is_ground(z.net)]
    if not planes:
        return []
    ground_holes: list[Point] = [(v.x, v.y) for v in board.vias if is_ground(v.net)]
    ground_holes += [(p.x, p.y) for p in board.pads() if p.kind == "thru_hole"
                     and is_ground(p.net)]
    findings = []
    for footprint in board.footprints:
        if footprint.reference[:1] not in {"C", "U"}:
            continue
        for pad in footprint.pads:
            if pad.kind != "smd" or not is_ground(pad.net):
                continue
            layer = next((layer for layer in ("F.Cu", "B.Cu") if pad.on_layer(layer)), None)
            if layer is None:
                continue
            if any(_zone_covers(z, layer, (pad.x, pad.y), board) for z in planes
                   if z.net == pad.net):
                continue  # the pad sits in its own layer's ground pour
            if not any(z.net == pad.net and any(lay != layer for lay in z.layers)
                       for z in planes):
                continue
            nearest = min((max(0.0, pad.distance_to(h)) for h in ground_holes),
                          default=math.inf)
            if nearest > GND_VIA_MAX_MM:
                findings.append(_finding(
                    "14.3", "style", f"{footprint.reference}.{pad.number}",
                    f"Ground pad {footprint.reference}.{pad.number} is "
                    + (f"{nearest:.1f} mm" if math.isfinite(nearest) else "far")
                    + " from the nearest ground via while the board has a ground plane on "
                    "another layer. Each ground pad of an IC or decoupling capacitor wants "
                    "its own via right beside it (#166 [81:10], #60 [21:34]; rulebook 13.12).",
                    f"Add a ground via within {GND_VIA_MAX_MM} mm of the pad (one speaker's "
                    "'very close'; adjust to the design).",
                    refs=[footprint.reference], nets=[pad.net],
                ))
    return findings


def check_fiducials(board: SavedBoard, ctx: BoardRuleContext) -> list[ReviewFinding]:
    """14.4: a reflow-assembled side with SMD parts carries three fiducials."""
    if not ctx.reflow:
        return []
    findings = []
    for side in ("F", "B"):
        smd = [f for f in board.footprints if f.side == side and f.fitted
               and "smd" in f.attributes and f.library != "Fiducial"]
        if not smd:
            continue
        marks = [f for f in board.footprints if f.side == side and (
            f.library == "Fiducial" or f.reference.upper().startswith("FID"))]
        if len(marks) < FIDUCIALS_PER_SIDE:
            # Pure reflow suggests machine placement; mixed boards are often hand-placed.
            # The profile does not yet declare the placement method.
            severity: Severity = "warning" if ctx.assembly_process == "reflow" else "style"
            findings.append(_finding(
                "14.4", severity, f"{side}-side",
                f"The {'front' if side == 'F' else 'back'} side carries {len(smd)} SMD part(s) "
                f"for reflow but {len(marks)} fiducial(s). Pick-and-place machines align on "
                f"{FIDUCIALS_PER_SIDE} fiducials per assembled side, in separate corners "
                "(#128 [93:39], #165 [112:15]; coombs-pch section 7).",
                f"Add {FIDUCIALS_PER_SIDE - len(marks)} more fiducial(s), e.g. "
                "Fiducial:Fiducial_1mm_Mask2mm, near different corners of that side; "
                "ignore if the board is placed by hand.",
                refs=[f.reference for f in marks],
            ))
    return findings


def check_silk_text(board: SavedBoard, ctx: BoardRuleContext) -> list[ReviewFinding]:
    """14.5 silk text reads in at most two directions; 14.6 the board names itself."""
    if not ctx.printed_silk:
        return []
    findings = []
    for layer in ("F.SilkS", "B.SilkS"):
        texts = [t for t in board.all_texts() if t.layer == layer and not t.hidden and t.text]
        directions: dict[int, int] = defaultdict(int)
        for text in texts:
            directions[round(text.angle) % 180] += 1
        if len(directions) > 2 or (
            len(directions) == 2 and abs(sorted(directions)[1] - sorted(directions)[0]) != 90
        ):
            listing = ", ".join(f"{a} deg x{n}" for a, n in sorted(directions.items()))
            findings.append(_finding(
                "14.5", "style", layer,
                f"{layer} text reads in {len(directions)} directions ({listing}). Silkscreen "
                "is easiest to read when all text uses one direction or two at 90 degrees "
                "(\"Do you also make these mistakes\" [6:56], #70 [14:11]).",
                "Rotate reference and label text to 0 and 90 degrees only.",
            ))
    board_texts = [t.text for t in board.texts if t.layer.endswith(("SilkS", ".Cu"))]
    if not any(_REVISION.search(t) for t in board_texts):
        findings.append(_finding(
            "14.6", "style", "global",
            "No board-level silkscreen text carries a revision (\"Rev A\", \"r001\", "
            "\"v1.2\" or a date). A board that names itself and its revision can be matched "
            "to its files later (#166 [135:39], #101 [31:29]).",
            "Add a silkscreen text with the board name and revision.",
        ))
    return findings


def check_zone_connections(board: SavedBoard, ctx: BoardRuleContext) -> list[ReviewFinding]:
    """14.7 THT pads join pours by thermal relief; 14.8 zones have distinct priorities on
    overlap and fill to something; 14.9 small chips are not thermally lopsided."""
    findings = []
    copper = [z for z in board.all_zones() if not z.is_keepout and z.net]
    for footprint in board.footprints:
        if footprint.library.startswith("MountingHole"):
            continue
        eps = {id(p) for p in exposed_pads(footprint)}
        for pad in footprint.pads:
            if pad.kind != "thru_hole" or id(pad) in eps or not pad.net:
                continue
            if "pad_prop_heatsink" in pad.properties:
                continue
            for zone in copper:
                if zone.net != pad.net:
                    continue
                layer = next((lay for lay in zone.layers if pad.on_layer(lay)
                              and _zone_covers(zone, lay, (pad.x, pad.y), board)), None)
                if layer is None:
                    continue
                mode = {0: "none", 1: "thermal", 2: "solid", 3: "thru_hole_only"}.get(
                    pad.zone_connect if pad.zone_connect is not None else -1,
                    zone.connect_pads)
                if mode == "solid":
                    findings.append(_finding(
                        "14.7", "warning", f"{footprint.reference}.{pad.number}",
                        f"Through-hole pad {footprint.reference}.{pad.number} joins the "
                        f"{net_name(zone.net)} pour on {layer} with a solid connection. The "
                        "pour sinks the iron's heat and the joint is hard to solder "
                        "(#176 [14:42], EasyEDA PSU [163:04]; ipc-a-610).",
                        "Use thermal-relief spokes for soldered THT pads (keep solid for "
                        "vias and heatsink pads).",
                        refs=[footprint.reference], nets=[pad.net],
                    ))
                break
        if footprint.fitted and len(footprint.pads) == 2 and all(
            p.kind == "smd" for p in footprint.pads
        ) and _SMALL_CHIP.search(footprint.name):
            joined = []
            for pad in footprint.pads:
                solid = False
                for zone in copper:
                    if zone.net == pad.net and any(
                        pad.on_layer(lay) and _zone_covers(zone, lay, (pad.x, pad.y), board)
                        for lay in zone.layers
                    ):
                        override = pad.zone_connect
                        solid = (override == 2) or (override is None
                                                    and zone.connect_pads == "solid")
                joined.append(solid)
            if ctx.reflow and joined.count(True) == 1:
                findings.append(_finding(
                    "14.9", "style", footprint.reference,
                    f"{footprint.reference} ({footprint.name}) has one pad solid-connected to "
                    "a pour and the other not: the pour side heats slower in reflow and the "
                    "part can tombstone (4044754513454817282 short; #128 [143:46]; coombs-pch "
                    "2.5).",
                    "Use a thermal-relief connection on the pour side.",
                    refs=[footprint.reference],
                ))
    by_layer: dict[str, list[SavedZone]] = defaultdict(list)
    for zone in copper:
        for layer in zone.layers:
            by_layer[layer].append(zone)
    for layer, zones in by_layer.items():
        for i, a in enumerate(zones):
            for b in zones[i + 1:]:
                if a.net == b.net or a.priority != b.priority:
                    continue
                if any(point_in_polygon(p, b.outline) for p in a.outline) or any(
                    point_in_polygon(p, a.outline) for p in b.outline
                ):
                    findings.append(_finding(
                        "14.8", "warning", layer,
                        f"Zones {net_name(a.net)} and {net_name(b.net)} overlap on {layer} with "
                        f"the same priority ({a.priority}); which one fills the overlap depends "
                        "on fill order (#176 [11:03]).",
                        "Give the smaller local pour the higher priority.",
                        nets=[a.net, b.net],
                    ))
    if board.filled:
        for zone in copper:
            if not zone.filled and zone.owner is None:
                findings.append(_finding(
                    "14.8", "warning", f"{net_name(zone.net)} zone",
                    f"The {net_name(zone.net)} zone on {', '.join(zone.layers)} filled to "
                    "nothing: it is either isolated or fully covered by other copper.",
                    "Fix or delete the zone; an empty zone hides a connection you expected.",
                    nets=[zone.net],
                ))
    return findings


def _polygon_edge_gap(polygon: tuple[Point, ...], board: SavedBoard) -> float:
    """0 when any vertex lies outside the board outline, else the nearest edge distance."""
    if not board.outline or not polygon:
        return math.inf
    if any(not point_inside_outline(p, board.outline) for p in polygon):
        return 0.0
    return min(board.distance_to_edge(p) for p in polygon)


def _strictly_inside(point: Point, polygon: tuple[Point, ...], margin: float = 1e-3) -> bool:
    """Inside the polygon and at least ``margin`` from its boundary (abutting is not inside)."""
    if not point_in_polygon(point, polygon):
        return False
    edges = zip(polygon, (*polygon[1:], polygon[0]), strict=False)
    return all(point_segment_distance(point, a, b) > margin for a, b in edges)


def _keepout_layer(zone: SavedZone, layer: str) -> bool:
    return layer in zone.layers or "*.Cu" in zone.layers or (
        "F&B.Cu" in zone.layers and layer in {"F.Cu", "B.Cu"})


def _pour_enters(pour: tuple[Point, ...], area: tuple[Point, ...], step: float = 0.2) -> bool:
    """True when a filled polygon covers any part of an area, whole or crossing it.

    Testing the pour's corners alone misses a pour that covers the area completely. The
    outline of the pour and a grid of points inside the area are sampled; a pour that ends
    exactly on the area's edge does not count.
    """
    xs, ys = [p[0] for p in area], [p[1] for p in area]
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    for (ax, ay), (bx, by) in zip(pour, (*pour[1:], pour[0]), strict=False):
        if max(ax, bx) < x0 or min(ax, bx) > x1 or max(ay, by) < y0 or min(ay, by) > y1:
            continue
        pieces = max(1, math.ceil(math.hypot(bx - ax, by - ay) / step))
        if any(
            _strictly_inside((ax + (bx - ax) * k / pieces, ay + (by - ay) * k / pieces), area)
            for k in range(pieces + 1)
        ):
            return True
    count = 12
    grid = (
        (x0 + (x1 - x0) * (i + 0.5) / count, y0 + (y1 - y0) * (j + 0.5) / count)
        for i in range(count) for j in range(count)
    )
    return any(_strictly_inside(p, area, 0.02) and point_in_polygon(p, pour) for p in grid)


def check_antenna_keepouts(board: SavedBoard, ctx: BoardRuleContext) -> list[ReviewFinding]:
    """14.10: a module's antenna keepout sits at the board edge and holds no copper."""
    from pcbsmith.kicad.virtual_drc import _seg_poly_distance

    del ctx
    findings = []
    for footprint in board.footprints:
        keepouts = [z for z in footprint.zones if z.is_keepout and len(z.outline) >= 3]
        antenna = footprint.library.startswith("RF_") or re.search(
            r"ant(enna)?", footprint.name, re.IGNORECASE)
        if not keepouts or not antenna:
            continue
        for zone in keepouts:
            gap = _polygon_edge_gap(zone.outline, board)
            if gap > ANTENNA_EDGE_MAX_MM:
                findings.append(_finding(
                    "14.10", "warning", footprint.reference,
                    f"{footprint.reference}'s antenna keepout is {gap:.1f} mm inside the board "
                    "edge. An antenna surrounded by board and copper detunes and loses most of "
                    "its range (\"Don't place PCB antenna into middle of your board\" [6:26], "
                    "[20:01]).",
                    "Place the module so its antenna overhangs or meets the board edge, as its "
                    "datasheet shows.",
                    refs=[footprint.reference],
                ))
            intruders: list[str] = []
            polygon = list(zone.outline)
            if zone.forbids("tracks"):
                for seg in board.segments:
                    if _keepout_layer(zone, seg.layer) and _seg_poly_distance(
                        (seg.x1, seg.y1), (seg.x2, seg.y2), polygon
                    ) < seg.width / 2 - 1e-7:
                        intruders.append(f"track {net_name(seg.net)} on {seg.layer}")
            if zone.forbids("vias"):
                for via in board.vias:
                    centre = (via.x, via.y)
                    if any(_keepout_layer(zone, layer) for layer in _via_layers(via, board)) and (
                        _seg_poly_distance(centre, centre, polygon) < via.size / 2 - 1e-7
                    ):
                        intruders.append(f"via {net_name(via.net)}")
            if zone.forbids("copperpour"):
                for other in board.zones:
                    if other.is_keepout or not other.filled:
                        continue
                    for layer, poly in other.filled:
                        if _keepout_layer(zone, layer) and _pour_enters(poly, zone.outline):
                            intruders.append(f"{net_name(other.net)} pour on {layer}")
                            break
            if intruders:
                findings.append(_finding(
                    "14.10", "blocker", footprint.reference,
                    f"{footprint.reference}'s antenna keepout contains copper it forbids: "
                    f"{', '.join(sorted(set(intruders))[:8])}. Copper under or beside the "
                    "radiator moves its resonance and absorbs its power (#139 [23:13]; the "
                    "thermometer r001 finding)."
                    + (" KiCad does not see this keepout where it belongs (rule 14.16), so "
                       "its DRC cannot catch it." if zone.misplaced else ""),
                    "Clear the forbidden copper from the keepout on every layer.",
                    refs=[footprint.reference],
                ))
    return findings


def check_screw_heads(board: SavedBoard, ctx: BoardRuleContext) -> list[ReviewFinding]:
    """14.11: no foreign copper under a mounting screw's head."""
    del ctx
    findings = []
    for footprint in board.footprints:
        if not footprint.library.startswith("MountingHole"):
            continue
        thread = re.search(r"_(M\d(?:\.\d)?)", footprint.name)
        if thread is None or thread.group(1) not in SCREW_HEAD_DIAMETER_MM:
            continue
        radius = SCREW_HEAD_DIAMETER_MM[thread.group(1)] / 2 + SCREW_HEAD_CLEARANCE_MM
        centre = (footprint.x, footprint.y)
        own = {p.net for p in footprint.pads if p.net}
        hits = []
        for seg in board.segments:
            if seg.net in own:
                continue
            gap = point_segment_distance(centre, (seg.x1, seg.y1), (seg.x2, seg.y2))
            if gap - seg.width / 2 < radius:
                hits.append(f"track {net_name(seg.net)}")
        for via in board.vias:
            if via.net not in own and math.hypot(via.x - centre[0], via.y - centre[1]) \
                    - via.size / 2 < radius:
                hits.append(f"via {net_name(via.net)}")
        for other in board.footprints:
            if other is footprint:
                continue
            for pad in other.pads:
                if pad.net not in own and pad.distance_to(centre) < radius:
                    hits.append(f"{other.reference}.{pad.number}")
        if hits:
            findings.append(_finding(
                "14.11", "warning", footprint.reference,
                f"Copper of other nets lies under the {thread.group(1)} screw head at "
                f"{footprint.reference} ({', '.join(sorted(set(hits))[:6])}): within "
                f"{radius:.1f} mm, an ASSUMED ISO 7045 pan head plus {SCREW_HEAD_CLEARANCE_MM} "
                "mm. A screw or washer can short it or crack the mask (14 Tips [25:40], #65 "
                "[77:17]).",
                "Keep other nets outside the screw-head circle, or use a pad the size of the "
                "head.",
                refs=[footprint.reference],
            ))
    return findings


def _bbox_inflate(box: tuple[Point, Point], margin: float) -> tuple[Point, Point]:
    (x0, y0), (x1, y1) = box
    return ((x0 - margin, y0 - margin), (x1 + margin, y1 + margin))


def _in_box(point: Point, box: tuple[Point, Point]) -> bool:
    (x0, y0), (x1, y1) = box
    return x0 <= point[0] <= x1 and y0 <= point[1] <= y1


def _segment_hits_box(a: Point, b: Point, box: tuple[Point, Point]) -> bool:
    """Liang-Barsky clip: does segment a-b touch the axis-aligned box?"""
    (x0, y0), (x1, y1) = box
    t0, t1 = 0.0, 1.0
    dx, dy = b[0] - a[0], b[1] - a[1]
    for p, q in ((-dx, a[0] - x0), (dx, x1 - a[0]), (-dy, a[1] - y0), (dy, y1 - a[1])):
        if p == 0:
            if q < 0:
                return False
            continue
        r = q / p
        if p < 0:
            t0 = max(t0, r)
        else:
            t1 = min(t1, r)
        if t0 > t1:
            return False
    return True


def check_switcher_reference(board: SavedBoard, ctx: BoardRuleContext) -> list[ReviewFinding]:
    """14.12: on a two-layer board the layer under a switching regulator stays ground."""
    if len(board.copper_layers) != 2 or not ctx.switching_refs:
        return []
    findings = []
    for footprint in board.footprints:
        if footprint.reference not in ctx.switching_refs or footprint.courtyard is None:
            continue
        box = _bbox_inflate(footprint.courtyard, SWITCHER_MARGIN_MM)
        other = "B.Cu" if footprint.side == "F" else "F.Cu"
        foreign = sorted({net_name(s.net) or "?" for s in board.segments
                          if s.layer == other and not is_ground(s.net)
                          and _segment_hits_box((s.x1, s.y1), (s.x2, s.y2), box)})
        if foreign:
            findings.append(_finding(
                "14.12", "warning", footprint.reference,
                f"Tracks of {', '.join(foreign)} run on {other} under switching regulator "
                f"{footprint.reference}. The layer under a switcher should be unbroken ground "
                "so the switching loop's return current stays tight (#60 [8:30]).",
                f"Move those tracks out from under {footprint.reference} (courtyard + "
                f"{SWITCHER_MARGIN_MM} mm).",
                refs=[footprint.reference], nets=foreign,
            ))
    return findings


def check_crystal_stubs(board: SavedBoard, ctx: BoardRuleContext) -> list[ReviewFinding]:
    """14.13: crystal nets run as a chain (IC pin, load cap, crystal) without T-branches."""
    findings = []
    crystals = [f for f in board.footprints if f.reference in ctx.crystal_refs
                or f.library == "Crystal"]
    for footprint in crystals:
        for net in sorted({p.net for p in footprint.pads if p.net and not is_ground(p.net)}):
            pads = [p for p in board.pads() if p.net == net]
            ends: dict[tuple[float, float, str], int] = defaultdict(int)
            for seg in board.segments:
                if seg.net != net:
                    continue
                for end in ((seg.x1, seg.y1), (seg.x2, seg.y2)):
                    ends[(round(end[0], 3), round(end[1], 3), seg.layer)] += 1
            junctions = [k for k, n in ends.items() if n >= 3 and not any(
                p.distance_to((k[0], k[1])) == 0 for p in pads)]
            if junctions:
                findings.append(_finding(
                    "14.13", "warning", f"{footprint.reference} {net_name(net)}",
                    f"Crystal net {net_name(net)} branches at {len(junctions)} point(s) away "
                    f"from any pad (first at ({junctions[0][0]:.2f}, {junctions[0][1]:.2f})). "
                    "A stub adds capacitance to a node loaded with a few picofarads and can "
                    "pull or stop the oscillator (#41 [93:27], #76 [18:23]).",
                    "Route IC pin, then load-cap pad, then crystal pad as one chain.",
                    refs=[footprint.reference], nets=[net],
                ))
    return findings


def check_two_layer_ground(board: SavedBoard, ctx: BoardRuleContext) -> list[ReviewFinding]:
    """14.14: report non-ground copper cutting a two-layer board's bottom ground pour."""
    del ctx
    if len(board.copper_layers) != 2:
        return []
    bottom = [z for z in board.zones if "B.Cu" in z.layers and is_ground(z.net)
              and not z.is_keepout]
    if not bottom:
        return []
    cuts = [s for s in board.segments if s.layer == "B.Cu" and not is_ground(s.net)]
    if not cuts:
        return []
    length = sum(s.length for s in cuts)
    longest = max(s.length for s in cuts)
    nets = sorted({net_name(s.net) or "?" for s in cuts})
    return [_finding(
        "14.14", "style", "B.Cu",
        f"The bottom ground pour is cut by {len(cuts)} non-ground track segment(s) on "
        f"{len(nets)} net(s), {length:.1f} mm in total, longest {longest:.1f} mm "
        f"({', '.join(nets[:8])}). On a two-layer board the bottom is the return plane; keep "
        "jumps short and grouped (#137 [9:00], [17:34]). Advisory metric, no limit.",
        "Shorten or regroup bottom-layer jumps; never cut under a fast or critical net.",
        nets=nets,
    )]


def check_unused_inner_pads(board: SavedBoard, ctx: BoardRuleContext) -> list[ReviewFinding]:
    """14.15: on 4+ layer boards, unconnected inner-layer pads are removed."""
    del ctx
    if len(board.copper_layers) < 4:
        return []
    keeping = sum(1 for v in board.vias if not v.remove_unused_layers)
    keeping += sum(1 for p in board.pads() if p.kind == "thru_hole"
                   and not p.remove_unused_layers)
    if not keeping:
        return []
    return [_finding(
        "14.15", "style", "global",
        f"{keeping} via(s) or plated pad(s) keep annular rings on inner layers they do not "
        "connect to. Removing them leaves the inner planes less perforated (#131 [10:58], "
        "#128 [152:09]).",
        "Enable 'remove unused layers' on vias and plated pads, then refill zones.",
    )]


def check_footprint_zone_placement(board: SavedBoard, ctx: BoardRuleContext
                                   ) -> list[ReviewFinding]:
    """14.16: a footprint's rule area is stored where KiCad will enforce it."""
    del ctx
    findings = []
    for footprint in board.footprints:
        for zone in footprint.zones:
            if not zone.misplaced:
                continue
            xs = [p[0] for p in zone.stored_outline]
            ys = [p[1] for p in zone.stored_outline]
            kind = "keepout" if zone.is_keepout else "zone"
            findings.append(_finding(
                "14.16", "blocker" if zone.is_keepout else "warning", footprint.reference,
                f"{footprint.reference}'s {kind} is stored with footprint-local points "
                f"(x {min(xs):g}..{max(xs):g}, y {min(ys):g}..{max(ys):g}). KiCad reads "
                "footprint zones in board coordinates (a KiCad-saved reference board keeps "
                "them absolute), so it places this one away from the part and never "
                "enforces it: DRC passes while copper may sit in the real "
                f"{kind}.",
                "Regenerate the board with zone points transformed by the footprint pose "
                "(kicad/library.py render_embedded_footprint).",
                refs=[footprint.reference],
            ))
    return findings


RULES = (
    check_via_in_pad, check_exposed_pad_vias, check_heat_pad_is_joined, check_ground_pad_vias,
    check_fiducials,
    check_silk_text, check_zone_connections, check_antenna_keepouts, check_screw_heads,
    check_switcher_reference, check_crystal_stubs, check_two_layer_ground,
    check_unused_inner_pads, check_footprint_zone_placement, check_solder_paste,
)


def check_board_geometry(board: SavedBoard, ctx: BoardRuleContext) -> tuple[ReviewFinding, ...]:
    from pcbsmith.kicad.board_mistake_rules import MISTAKE_RULES

    findings = [f for rule in (*RULES, *MISTAKE_RULES) for f in rule(board, ctx)]
    return tuple(sorted(findings, key=lambda f: (f.rule, f.where, f.evidence)))


def context_from_spec(spec_file: Path) -> BoardRuleContext | None:
    """The declared process and part identities from one design-spec.json, or None."""
    try:
        spec = json.loads(spec_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(spec, dict) or not isinstance(spec.get("profile"), dict):
        return None
    geometry = spec["profile"].get("geometry", {})
    parts = [p for p in spec.get("parts", []) if isinstance(p, dict)]
    return BoardRuleContext(
        assembly_process=geometry.get("assembly_process", "not_declared"),
        solder_mask_process=geometry.get("solder_mask_process", "not_declared"),
        silkscreen_process=geometry.get("silkscreen_process", "not_declared"),
        via_process=geometry.get("via_process", "not_declared"),
        switching_refs=frozenset(str(p.get("reference")) for p in parts
                                 if str(p.get("symbol", "")).startswith("Regulator_Switching")),
        crystal_refs=frozenset(str(p.get("reference")) for p in parts
                               if str(p.get("symbol", "")).startswith("Device:Crystal")),
    )


def context_for_board(board_file: Path) -> BoardRuleContext:
    """Context from a design-spec.json beside the board or up to two folders above.

    Without one the context is undeclared: process-gated rules stay off and the rest
    still run.
    """
    for folder in list(board_file.parents)[:3]:
        spec_file = folder / "design-spec.json"
        if spec_file.exists():
            return context_from_spec(spec_file) or BoardRuleContext()
    return BoardRuleContext()


def board_geometry_report(
    board_file: Path, spec_file: Path | None = None, *, discover: bool = True,
) -> dict[str, Any]:
    """Run every board-geometry rule on a saved board; JSON-ready report.

    ``spec_file`` is the design specification to take the process from (the gate
    passes the hash-verified predesign copy); otherwise one beside the board is used.
    """
    from pcbsmith.kicad.saved_board import read_saved_board

    context = context_from_spec(spec_file) if spec_file is not None else None
    if spec_file is not None and context is None:
        raise ValueError("Invalid explicit geometry specification")
    source = f"explicit {spec_file.name}" if spec_file else ""
    if context is None:
        context = context_for_board(board_file) if discover else BoardRuleContext()
        source = ("design-spec.json beside the board" if context != BoardRuleContext()
                  else "none: process not declared, process-gated rules off")
    findings = check_board_geometry(read_saved_board(board_file), context)
    return {
        "schema": "pcbsmith-board-geometry-rules-v1",
        "board": board_file.name,
        "context_source": source,
        "context": {
            "assembly_process": context.assembly_process,
            "solder_mask_process": context.solder_mask_process,
            "silkscreen_process": context.silkscreen_process,
            "via_process": context.via_process,
        },
        "blockers": [f"{f.rule} {f.where}" for f in findings if f.severity == "blocker"],
        "findings": [f.model_dump(mode="json") for f in findings],
    }
