"""Write and natively check an automatically laid-out, human-readable schematic.

The circuit comes from an existing ``NativeProjectSpec``; the functional blocks
and their explanations come from a ``ReadableSheet``. The drawing is produced
by ``schematic_autolayout`` and is accepted only when KiCad's own netlist of the
written file matches the circuit pin for pin. This writes a fresh review
schematic in its own directory: it does not edit, replace or re-approve any
existing project, board or job.
"""

from __future__ import annotations

import copy
import hashlib
import json
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pcbsmith.kicad.identity import stable_kicad_uuid
from pcbsmith.kicad.library import QuotedString, SList, _atom, _children, serialize_sexpr
from pcbsmith.native_project import (
    NativeProjectSpec,
    inspect_native_input_closure,
    resolve_symbol,
    symbol_pins,
)
from pcbsmith.schematic_autolayout import (
    CircuitPart,
    ReadableSheet,
    SheetLayout,
    SymbolGeometry,
    derive_sheet,
    layout_sheet,
    rail_named,
    wrapped_explanation,
)


@dataclass(frozen=True)
class ReadableSchematicResult:
    schematic: Path
    paper: str
    netlist_matches: bool
    netlist_findings: tuple[str, ...]
    unrouted_nets: tuple[str, ...]
    layout: SheetLayout
    sheet: ReadableSheet


def _numbers(node: Any) -> Iterable[tuple[float, float]]:
    """Every coordinate pair drawn by a symbol's graphics."""
    if not isinstance(node, list) or not node:
        return
    head = node[0]
    if head in {"start", "end", "mid", "center", "xy"} and len(node) >= 3:
        try:
            yield float(_atom(node[1])), float(_atom(node[2]))
        except (TypeError, ValueError):
            return
        return
    if head in {"property", "pin"}:
        return
    for child in node[1:]:
        yield from _numbers(child)


def symbol_geometry(node: Any) -> SymbolGeometry:
    pins = {}
    undrawn = set()
    kinds, names = {}, {}
    for number, pin in symbol_pins(node).items():
        at = _children(pin, "at")[0]
        pins[number] = (float(_atom(at[1])), float(_atom(at[2])), float(_atom(at[3])))
        kinds[number] = str(_atom(pin[1]))
        names[number] = str(_atom(_children(pin, "name")[0][1]))
        hidden = "hide" in pin or any(_atom(h[1]) == "yes" for h in _children(pin, "hide"))
        if _atom(pin[1]) == "no_connect" and hidden:
            undrawn.add(number)
    points = list(_numbers(node)) + [(x, y) for x, y, _ in pins.values()]
    for unit in _children(node, "symbol"):
        for circle in _children(unit, "circle"):
            (cx, cy), radius = (
                next(iter(_numbers(_children(circle, "center")[0]))),
                float(_atom(_children(circle, "radius")[0][1])),
            )
            points += [(cx - radius, cy - radius), (cx + radius, cy + radius)]
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return SymbolGeometry(
        pins, (min(xs), min(ys), max(xs), max(ys)), frozenset(undrawn), kinds, names
    )


def _hide_value(symbol: str) -> str:
    """ERC power flags are needed electrically but their caption is noise on a readable sheet."""
    from pcbsmith.kicad.library import parse_sexpr

    tree = parse_sexpr(symbol)
    for prop in _children(tree, "property"):
        if _atom(prop[1]) == "Value":
            _children(prop, "effects")[0].append(["hide", "yes"])
    return serialize_sexpr(tree)


def sheet_for(spec: NativeProjectSpec, parts: dict[str, CircuitPart]) -> ReadableSheet:
    """The sheet the designer wrote, or blocks derived from the circuit and its part roles."""
    # A passive board declares no driven supply, yet its ground is still a rail: drawn
    # as a mark at each pin, never as a wire that ties every channel into one tangle.
    # A declared voltage may also describe a signal (a divider tap): only a net that a
    # supply pin or an outside connection uses is drawn as a rail.
    supplied = {
        part.pins.get(number)
        for part in parts.values()
        for number, kind in part.geometry.kinds.items()
        if kind in {"power_in", "power_out"} or part.symbol.startswith("Connector")
    }
    named = sorted(
        {
            net
            for part in spec.parts
            for net in part.pins.values()
            if net is not None and net not in spec.driven_power_nets
            and (rail_named(net) or (net in spec.net_voltages and net in supplied))
        }
    )
    sheet = spec.readable_sheet or derive_sheet(
        spec.title,
        parts,
        roles={p.reference: p.role for p in spec.parts},
        board_positions={p.reference: (p.board_at[0], p.board_at[1]) for p in spec.parts},
        power_nets=(*spec.driven_power_nets, *named),
        net_voltages=spec.net_voltages,
        omitted=frozenset(p.reference for p in spec.parts if not p.populated),
    )
    return sheet if sheet.notes else sheet.model_copy(update={"notes": spec.notes})


def refresh_derived_notes(
    schematic: SList, before: NativeProjectSpec, after: NativeProjectSpec,
    symbols: dict[str, SList],
) -> None:
    """Update only known generated text objects. Never reflow a saved circuit."""
    if before.readable_sheet is not None or before.hand_placed_schematic:
        return
    items = {
        _atom(uid[1]): item
        for kind in ("text", "polyline")
        for item in _children(schematic, kind)
        for uid in _children(item, "uuid")
    }
    if not _children(schematic, "polyline"):
        return  # recorded labelled-stub fallback

    def derived(spec: NativeProjectSpec) -> ReadableSheet:
        return sheet_for(spec, {
            p.reference: CircuitPart(p.reference, p.value, dict(p.pins),
                                     symbol_geometry(symbols[p.symbol]), symbol=p.symbol)
            for p in spec.parts
        })

    old, new = derived(before), derived(after)
    for previous, updated in zip(old.blocks, new.blocks, strict=True):
        if (previous.id, previous.members, previous.title) != (
            updated.id, updated.members, updated.title
        ):
            raise ValueError("Substitution would require a different schematic layout")
        if previous.explanation == updated.explanation:
            continue
        frame, note = (
            items.get(stable_kicad_uuid(before.project_id, "readable", f"{key}:{previous.id}"))
            for key in ("frame", "notes")
        )
        if frame is None or note is None:
            raise ValueError("Missing source-bound schematic explanation or frame")
        points = _children(_children(frame, "pts")[0], "xy")
        width = float(_atom(points[1][1])) - float(_atom(points[0][1]))
        old_lines = wrapped_explanation(previous.explanation, width)
        new_lines = wrapped_explanation(updated.explanation, width)
        if _atom(note[1]) != "\n".join(old_lines):
            raise ValueError("Schematic explanation was edited; review it before substitution")
        if len(new_lines) > len(old_lines):
            raise ValueError("Revised explanation no longer fits the existing schematic frame")
        note[1] = QuotedString("\n".join(new_lines))


def readable_page(
    spec: NativeProjectSpec,
    symbols: dict[str, Any],
    symbol_ids: dict[str, str],
) -> tuple[SheetLayout, list[str], str]:
    """Lay out ``spec`` and return the layout, every schematic item, and the title block.

    ``symbols`` maps each symbol id used by the spec to its resolved node;
    ``symbol_ids`` maps it (and ``power:PWR_FLAG``) to the embedded library id.
    """
    from pcbsmith.kicad.export_divider_highpass_led import _symbol

    parts = {
        part.reference: CircuitPart(
            part.reference,
            part.value,
            dict(part.pins),
            symbol_geometry(symbols[part.symbol]),
            symbol=part.symbol,
        )
        for part in spec.parts
    }
    sheet = sheet_for(spec, parts)
    layout = layout_sheet(
        sheet,
        parts,
        project_id=spec.project_id,
        symbol_ids={p.reference: symbol_ids[p.symbol] for p in spec.parts},
        footprints={p.reference: p.footprint for p in spec.parts},
        properties={p.reference: (("MPN", p.mpn), ("Design_role", p.role)) for p in spec.parts},
        in_bom={p.reference: p.populated for p in spec.parts},
        flag_nets=spec.driven_power_nets,
    )
    items = list(layout.items)
    for index, net in enumerate(spec.driven_power_nets, 1):
        x, y = layout.flag_anchors[net]
        items.append(
            _hide_value(
                _symbol(
                    symbol_ids["power:PWR_FLAG"],
                    f"#FLG0{index}",
                    "PWR_FLAG",
                    x,
                    y,
                    spec.project_id,
                    rotation=layout.flag_rotations[net],
                    pin_count=1,
                    on_board=False,
                    in_bom=False,
                )
            )
        )
    title_block = (
        f"(title_block (title {json.dumps(sheet.title, ensure_ascii=False)}) "
        f"(date {json.dumps(sheet.date)}) (rev {json.dumps(sheet.revision)}) "
        f"(comment 1 {json.dumps(sheet.comment, ensure_ascii=False)}))"
    )
    return layout, items, title_block


def render_readable_schematic(
    spec: NativeProjectSpec,
    sheet: ReadableSheet | None,
    output: Path,
    symbol_root: Path,
) -> ReadableSchematicResult:
    """Lay out, write and netlist-check one readable sheet in a fresh directory.

    ``sheet`` overrides the spec's own; ``None`` uses the spec's sheet or derives one.
    """
    from pcbsmith.kicad.board import export_kicad_netlist_xml
    from pcbsmith.kicad.identity import stable_kicad_uuid

    if output.exists():
        raise ValueError("readable schematic output must be a fresh directory")
    if sheet is not None:
        spec = spec.model_copy(update={"readable_sheet": sheet})
    resolved: dict[str, tuple[Any, Path]] = {}
    for part in spec.parts:
        if part.symbol not in resolved:
            resolved[part.symbol] = resolve_symbol(part.symbol, symbol_root)
        if set(symbol_pins(resolved[part.symbol][0])) != set(part.pins):
            raise ValueError(f"{part.reference}: pin intent does not match its symbol")
    resolved["power:PWR_FLAG"] = resolve_symbol("power:PWR_FLAG", symbol_root)
    embedded, local_symbols, symbol_ids = [], [], {}
    for sid, (node, _source) in resolved.items():
        local = sid.replace(":", "__")
        n = copy.deepcopy(node)
        original = _atom(n[1])
        for child in _children(n, "symbol"):
            child[1] = QuotedString(_atom(child[1]).replace(original + "_", local + "_", 1))
        n[1] = QuotedString(local)
        local_symbols.append(serialize_sexpr(n))
        n[1] = QuotedString("Project:" + local)
        embedded.append(serialize_sexpr(n))
        symbol_ids[sid] = "Project:" + local

    symbols = {sid: node for sid, (node, _source) in resolved.items()}
    layout, items, title_block = readable_page(spec, symbols, symbol_ids)
    used = sheet_for(
        spec,
        {
            p.reference: CircuitPart(
                p.reference,
                p.value,
                dict(p.pins),
                symbol_geometry(symbols[p.symbol]),
                symbol=p.symbol,
            )
            for p in spec.parts
        },
    )
    output.mkdir(parents=True)
    (output / "Project.kicad_sym").write_text(
        '(kicad_symbol_lib (version 20250114) (generator "pcbsmith")\n'
        + "\n".join(local_symbols)
        + ")\n",
        encoding="utf-8",
    )
    (output / "sym-lib-table").write_text(
        '(sym_lib_table (lib (name "Project") (type "KiCad") '
        '(uri "${KIPRJMOD}/Project.kicad_sym") (options "") '
        '(descr "Retained symbol definitions")))\n',
        encoding="utf-8",
    )
    schematic = output / (spec.project_id + ".kicad_sch")
    schematic.write_text(
        '(kicad_sch (version 20250114) (generator "pcbsmith") (uuid "'
        + stable_kicad_uuid(spec.project_id, "readable-root")
        + f'") (paper "{layout.paper}")\n{title_block}\n(lib_symbols\n'
        + "\n".join(embedded)
        + ")\n"
        + "\n".join(items)
        + '\n(sheet_instances (path "/" (page "1"))))\n',
        encoding="utf-8",
    )
    xml = export_kicad_netlist_xml(schematic)
    _netlist, report = inspect_native_input_closure(spec, schematic, xml)
    (output / "netlist-vs-circuit.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8"
    )
    (output / "layout.json").write_text(
        json.dumps(
            {
                "paper": layout.paper,
                "schematic_sha256": hashlib.sha256(schematic.read_bytes()).hexdigest(),
                "unrouted_nets": layout.unrouted_nets,
                "placements": layout.placements,
                "block_bounds_mm": layout.block_bounds_mm,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return ReadableSchematicResult(
        schematic,
        layout.paper,
        report["status"] == "passed",
        tuple(report["findings"]),
        layout.unrouted_nets,
        layout,
        used,
    )


__all__ = [
    "ReadableSchematicResult",
    "readable_page",
    "render_readable_schematic",
    "sheet_for",
    "symbol_geometry",
]
