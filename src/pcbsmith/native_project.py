"""Declarative single-sheet native project preparation; no PCB or approval producer.

Resolve installed symbols/footprints, retain exact local dependencies, require complete
pin intent (None means deliberate NC), and compare native XML connectivity with it.
Generation/review/routing remain owned by the production boundaries.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import math
import re
import tempfile
import xml.etree.ElementTree as ET
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    model_serializer,
    model_validator,
)

from pcbsmith.circuit.models import ReviewFinding
from pcbsmith.kicad.asset_resolution import AssetPin, resolve_pinned_asset
from pcbsmith.kicad.board import (
    BoardNet,
    BoardNetlist,
    export_kicad_netlist_xml,
    parse_board_netlist,
)
from pcbsmith.kicad.export_divider_highpass_led import _label, _render_project, _symbol, _wire
from pcbsmith.kicad.floorplan import FloorplanCorridor
from pcbsmith.kicad.identity import stable_kicad_uuid
from pcbsmith.kicad.library import (
    QuotedString,
    SList,
    _atom,
    _children,
    load_footprint,
    parse_sexpr,
    serialize_sexpr,
)
from pcbsmith.netlist_rules import (
    NetlistPart,
    PartIntent,
    check_netlist_rules,
    parts_from_pin_facts,
)
from pcbsmith.project_brief import PROJECT_ID_PATTERN
from pcbsmith.rule_profiles import PcbRuleProfile
from pcbsmith.schematic_autolayout import ReadableSheet
from pcbsmith.schematic_presentation import (
    SchematicPresentation,
    compile_presentation,
    placed_pin,
)


class ProjectPart(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)
    reference: str = Field(pattern=r"^[A-Z]+[0-9]+$")
    symbol: str
    value: str
    footprint: str
    mpn: str
    role: str
    pins: dict[str, str | None]
    schematic_at: tuple[float, float]
    board_at: tuple[float, float, float]
    side: Literal["front", "back"] = "front"
    populated: bool = True
    schematic_rotation: Literal[0, 90, 180, 270] = 0
    schematic_reference_at: tuple[float, float] | None = None
    schematic_value_at: tuple[float, float] | None = None

    @model_serializer(mode="wrap")
    def retain_legacy_identity(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data: dict[str, Any] = handler(self)
        for name, empty in (
            ("side", "front"),
            ("schematic_rotation", 0),
            ("schematic_reference_at", None),
            ("schematic_value_at", None),
        ):
            if data.get(name) == empty:
                data.pop(name, None)
        return data


class NativeProjectSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)
    schema_id: str = "pcbsmith-native-project-v1"
    project_id: str = Field(pattern=r"^[a-zA-Z0-9_-]+$")
    title: str
    user_request: str
    width_mm: float = Field(gt=0)
    height_mm: float = Field(gt=0)
    outline: tuple[tuple[float, float], ...] | None = None
    profile: PcbRuleProfile
    parts: tuple[ProjectPart, ...] = Field(min_length=1)
    driven_power_nets: tuple[str, ...] = ()
    power_flag_positions: dict[str, tuple[float, float]] = Field(default_factory=dict)
    notes: tuple[str, ...] = ()
    floorplan_corridors: tuple[FloorplanCorridor, ...] = ()
    asset_pins: tuple[AssetPin, ...] = ()
    schematic_presentation: SchematicPresentation | None = None
    # Functional blocks for the readable schematic; derived from part roles when absent.
    readable_sheet: ReadableSheet | None = None
    schematic_style: Literal["readable", "labelled-stubs"] = "readable"
    # Nominal voltages of nets whose names do not state them (rulebook 7.13-7.20).
    net_voltages: dict[str, float] = Field(default_factory=dict)
    # Worst-case load current drawn from a supply net, and the highest ambient the
    # board must survive (rule 7.21: linear-regulator dissipation).
    net_currents: dict[str, float] = Field(default_factory=dict)
    ambient_max_c: float | None = None
    # Worst-case heat of parts whose loss the netlist and cards cannot tell (rules 15.x).
    part_power_w: dict[str, float] = Field(default_factory=dict)

    def require_production_id(self) -> None:
        """Legacy native snapshots remain readable. New inputs must also fit the brief."""
        if re.fullmatch(PROJECT_ID_PATTERN, self.project_id) is None:
            raise ValueError(
                f"Invalid predesign project_id {self.project_id!r}. Use lowercase letters, "
                "digits and hyphens, starting with a letter or digit."
            )

    @model_serializer(mode="wrap")
    def retain_legacy_identity(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data: dict[str, Any] = handler(self)
        for name, default in (
            ("outline", None),
            ("schematic_presentation", None),
            ("readable_sheet", None),
            ("schematic_style", "readable"),
            ("net_voltages", {}),
            ("net_currents", {}),
            ("ambient_max_c", None),
            ("part_power_w", {}),
        ):
            if data.get(name) == default:
                data.pop(name, None)
        return data

    @property
    def hand_placed_schematic(self) -> bool:
        """True when the author positioned the schematic, which is then drawn as given."""
        return (
            self.schematic_style == "labelled-stubs"
            or self.schematic_presentation is not None
            or bool(self.power_flag_positions)
            or any(
                p.schematic_rotation
                or p.schematic_reference_at is not None
                or p.schematic_value_at is not None
                for p in self.parts
            )
        )

    @model_validator(mode="after")
    def coherent(self) -> Self:
        if self.outline is not None:
            from pcbsmith.kicad.layout_input import validate_outline

            validate_outline(self.outline, self.width_mm, self.height_mm)
        if self.schema_id != "pcbsmith-native-project-v1":
            raise ValueError("Unsupported project schema")
        if self.readable_sheet is not None:
            if self.schematic_presentation is not None or self.schematic_style != "readable":
                raise ValueError("A readable sheet excludes other schematic styles")
            members = {m for b in self.readable_sheet.blocks for m in b.members}
            if members != {p.reference for p in self.parts}:
                raise ValueError("Readable sheet blocks must cover exactly the components")
        pin_keys = [(p.kind, p.library_id) for p in self.asset_pins]
        if len(pin_keys) != len(set(pin_keys)):
            raise ValueError("Duplicate asset pin")
        expected_assets = {("symbol", "power:PWR_FLAG")} | {
            (kind, getattr(p, kind)) for p in self.parts for kind in ("symbol", "footprint")
        }
        if not set(pin_keys) <= expected_assets:
            raise ValueError("Asset pin is not used by this project")
        refs = [p.reference for p in self.parts]
        if len(refs) != len(set(refs)):
            raise ValueError("Duplicate component reference")
        for p in self.parts:
            if any(abs(v / 1.27 - round(v / 1.27)) > 1e-7 for v in p.schematic_at):
                raise ValueError("Schematic anchors must use the 1.27 mm connection grid")
            if any(not math.isfinite(v) for v in (*p.schematic_at, *p.board_at)):
                raise ValueError("Coordinates must be finite")
            for net in p.pins.values():
                if net is not None and not re.fullmatch(r"[A-Za-z0-9_+.-]+", net):
                    raise ValueError("Net must be an unqualified local label")
        nets = {n for p in self.parts for n in p.pins.values() if n is not None}
        if not set(self.driven_power_nets) <= nets:
            raise ValueError("Power flag net is absent")
        if not set(self.net_voltages) <= nets:
            raise ValueError("A declared net voltage names an absent net")
        if any(not math.isfinite(v) for v in self.net_voltages.values()):
            raise ValueError("Declared net voltages must be finite")
        if not set(self.net_currents) <= nets:
            raise ValueError("A declared net current names an absent net")
        if any(not math.isfinite(v) or v < 0 for v in self.net_currents.values()):
            raise ValueError("Declared net currents must be finite and non-negative")
        if self.ambient_max_c is not None and not math.isfinite(self.ambient_max_c):
            raise ValueError("Declared ambient temperature must be finite")
        if not set(self.power_flag_positions) <= set(self.driven_power_nets):
            raise ValueError("Power flag position targets an undeclared driven net")
        for pose in self.power_flag_positions.values():
            if any(not math.isfinite(v) or abs(v / 1.27 - round(v / 1.27)) > 1e-7 for v in pose):
                raise ValueError("Power flag positions must use the finite 1.27 mm grid")
        return self


def resolve_symbol(
    symbol_id: str, symbol_root: Path, *, source_file: Path | None = None
) -> tuple[SList, Path]:
    """Flatten official inheritance, rejecting cycles and unsupported multi-unit parts."""
    if not re.fullmatch(r"[A-Za-z0-9_+-]+:[A-Za-z0-9_.+-]+", symbol_id):
        raise ValueError("Invalid symbol identifier")
    library, name = symbol_id.split(":")
    from pcbsmith.kicad.symbols import symbol_source_file

    source = source_file or symbol_source_file(symbol_id, installed_root=symbol_root)
    tree = parse_sexpr(source.read_text(encoding="utf-8"))
    lookup = {_atom(s[1]): s for s in _children(tree, "symbol")}

    def resolve(key: str, visited: set[str]) -> SList:
        if key in visited:
            raise ValueError("Symbol inheritance cycle")
        n = copy.deepcopy(lookup[key])
        extends = _children(n, "extends")
        if extends:
            parent = _atom(extends[0][1])
            base = resolve(parent, visited | {key})
            overrides = {_atom(p[1]): p for p in _children(n, "property")}
            base = [
                p
                for p in base
                if not (
                    isinstance(p, list) and p and p[0] == "property" and _atom(p[1]) in overrides
                )
            ]
            base.extend(overrides.values())
            for child in _children(base, "symbol"):
                child[1] = QuotedString(_atom(child[1]).replace(parent + "_", key + "_", 1))
            base[1] = QuotedString(key)
            n = base
        return n

    node = resolve(name, set())
    for unit in _children(node, "symbol"):
        suffix = _atom(unit[1]).rsplit("_", 2)
        if len(suffix) != 3 or suffix[1] not in {"0", "1"}:
            raise ValueError("Multi-unit symbols require a dedicated unit-aware adapter")
    return node, source


def symbol_pins(node: SList) -> dict[str, SList]:
    pins = {}
    for unit in _children(node, "symbol"):
        # Alternate De Morgan graphics must not duplicate electrical pins.
        if _atom(unit[1]).rsplit("_", 1)[-1] not in {"0", "1"}:
            continue
        for pin in _children(unit, "pin"):
            number = _atom(_children(pin, "number")[0][1])
            if number in pins:
                raise ValueError("Stacked pin numbers are not supported by this adapter")
            pins[number] = pin
    return pins


def symbol_description(node: SList) -> str:
    return next(
        (_atom(p[2]) for p in _children(node, "property") if _atom(p[1]) == "Description"), "")


def project_netlist_parts(
    spec: NativeProjectSpec, symbols: dict[str, SList], *,
    cards: dict[str, dict[str, str]] | None = None,
) -> tuple[NetlistPart, ...]:
    """The specification's parts with pin facts and reviewed card limits.

    ``symbols`` maps every part's symbol identifier to its resolved symbol node.
    A part's operating limits come from its component card when one exists for
    its exact MPN and symbol; otherwise no card-based limit is applied.
    """
    from pcbsmith.components import CARDS_DIR, ComponentCardError, find_card, recognise_part

    if not CARDS_DIR.is_dir() or not any(CARDS_DIR.glob("*.json")):
        raise ValueError("Component card library unavailable; electrical review incomplete")

    facts = {
        (symbol, number): (_atom(_children(pin, "name")[0][1]), _atom(pin[1]))
        for symbol, node in symbols.items()
        for number, pin in symbol_pins(node).items()
    }
    intents = []
    for p in spec.parts:
        if p.symbol not in symbols or set(symbol_pins(symbols[p.symbol])) != set(p.pins):
            raise ValueError(f"{p.reference}: electrical review requires exact embedded pins")
        limits: dict[str, float] = {}
        source = ""
        optional: frozenset[str] = frozenset()
        identity = {"mpn": p.mpn, "status": "no_card" if p.populated else "not_fitted"}
        try:
            card = find_card(p.mpn, p.symbol) if p.populated else None
        except ComponentCardError:
            card = None
        if card is not None:
            identity["sha256"] = hashlib.sha256(card.model_dump_json().encode()).hexdigest()
            if card.symbol != p.symbol or card.mpn != p.mpn:
                identity["status"] = "identity_mismatch"
            else:
                identity["status"] = card.support_status
                if card.support_status == "reviewed":
                    limits = dict(card.limits)
                    source = f"component card {card.mpn} ({card.support_status})"
                    optional = frozenset(card.nc_pins())
        known = recognise_part(p.mpn, p.value, p.footprint) if p.populated else None
        if known is not None:  # rules 7.38-7.43 use this card, so the report names it
            identity["recognised_as"] = known.card.mpn
            identity["recognised_sha256"] = hashlib.sha256(
                known.card.model_dump_json().encode()).hexdigest()
        if cards is not None:
            cards[p.reference] = identity
        intents.append(
            PartIntent(
                p.reference, p.symbol, p.value, p.populated, p.pins,
                role=p.role, mpn=p.mpn, limits=limits, limits_source=source,
                footprint=p.footprint, description=symbol_description(symbols[p.symbol]),
                optional_pins=optional,
            )
        )
    return parts_from_pin_facts(intents, facts)


def netlist_rule_findings(
    spec: NativeProjectSpec, symbols: dict[str, SList], *,
    coverage: dict[str, dict[str, object]] | None = None,
    cards: dict[str, dict[str, str]] | None = None,
) -> tuple[ReviewFinding, ...]:
    """Rulebook 7.8 onward over the specification's pin-level netlist."""
    findings = check_netlist_rules(
        project_netlist_parts(spec, symbols, cards=cards),
        spec.net_voltages,
        spec.net_currents,
        spec.ambient_max_c,
        coverage=coverage,
    )
    return (*_card_pin_findings(spec, coverage), *findings)


def _card_pin_findings(
    spec: NativeProjectSpec, coverage: dict[str, dict[str, object]] | None
) -> tuple[ReviewFinding, ...]:
    """Rule 7.4: every part with a reviewed card is wired as the card's pin table asks."""
    from pcbsmith.components import ComponentCardError, card_contract_findings, find_card
    from pcbsmith.schematic_autolayout import ground_named

    nets: dict[str, list[tuple[str, str]]] = {}
    for p in spec.parts:
        if p.populated:
            for number, net in p.pins.items():
                if net:
                    nets.setdefault(net, []).append((p.reference, number))
    netlist = BoardNetlist((), tuple(BoardNet(n, tuple(v)) for n, v in sorted(nets.items())))
    grounds = sorted((n for n in nets if ground_named(n)), key=lambda n: (-len(nets[n]), n))
    findings: list[ReviewFinding] = []
    judged: list[str] = []
    for p in spec.parts:
        try:
            card = find_card(p.mpn, p.symbol) if p.populated else None
        except ComponentCardError:
            continue
        if card is None or card.symbol != p.symbol or card.support_status != "reviewed":
            continue
        judged.append(p.reference)
        own = [n for n in grounds if n in p.pins.values()] or grounds
        # A card's "tie to VCC" on a control pin is the quiet default. A pin that is pulled
        # or driven instead is a design choice, and rule 7.25 judges its level.
        control = {c.number for c in card.pins if c.requirement == "must_tie"
                   and c.function not in {"gnd", "power_in"} and p.pins.get(c.number)
                   and not ground_named(p.pins[c.number] or "")}
        supply = next((p.pins[c.number] for c in card.pins if c.function == "power_in"
                       and p.pins.get(c.number) and p.pins[c.number] not in grounds), None)
        ties = {"GND": own[0]} if own else {}
        findings += card_contract_findings(
            card.model_copy(update={"pins": tuple(
                c for c in card.pins if c.number not in control)}),
            p.reference, netlist, ties | ({"VCC": supply} if supply else {}))
    if coverage is not None:
        coverage["7.4"] = {
            "subjects": sorted(judged), "missing": [],
            "status": "failed" if findings else "passed" if judged else "not_applicable",
        }
    return tuple(findings)


def electrical_report(spec: NativeProjectSpec, symbols: dict[str, SList]) -> dict[str, Any]:
    from pcbsmith.kicad.project_rules import project_rule_notes

    coverage: dict[str, dict[str, object]] = {}
    cards: dict[str, dict[str, str]] = {}
    findings = netlist_rule_findings(spec, symbols, coverage=coverage, cards=cards)
    return {
        "schema_id": "pcbsmith-electrical-review-v1",
        "specification_sha256": hashlib.sha256(spec.model_dump_json().encode()).hexdigest(),
        "cards": cards,
        "rules": coverage,
        "findings": [f.model_dump(mode="json") for f in findings],
        "blockers": [f"{f.rule} {f.where}" for f in findings if f.severity == "blocker"],
        "incomplete_rules": [k for k, v in coverage.items() if v["missing"]],
        "custom_rule_notes": list(project_rule_notes(p.footprint for p in spec.parts)),
        "scope": "Fitted parts only. Nominal rail estimates. Rail sums exclude passive and "
        "LED loads. This report does not establish physical operation.",
    }


def embedded_symbols(spec: NativeProjectSpec, schematic: SList) -> dict[str, SList]:
    """Read the pinned definitions from the actual sheet, never the host library."""
    libraries = _children(schematic, "lib_symbols")
    if len(libraries) != 1:
        raise ValueError("Electrical review requires embedded symbols")
    definitions = _children(libraries[0], "symbol")
    lookup = {_atom(node[1]): node for node in definitions}
    if len(definitions) != len(lookup):
        raise ValueError("Ambiguous embedded symbols")
    resolved = {}
    for part in spec.parts:
        local = "Project:" + part.symbol.replace(":", "__")
        if local not in lookup:
            raise ValueError(f"Missing embedded symbol for {part.reference}")
        resolved[part.symbol] = lookup[local]
    return resolved


def require_electrical_report(report: dict[str, Any]) -> None:
    if report["blockers"]:
        raise ValueError("Netlist rules failed: " + "; ".join(report["blockers"]))


def replay_electrical_review(
    spec: NativeProjectSpec, schematic: Path,
) -> dict[str, Any]:
    from pcbsmith.kicad.native_edits import atom, child, children, reference
    from pcbsmith.kicad.project_rules import require_custom_rules

    require_custom_rules(schematic, (p.footprint for p in spec.parts))
    tree = parse_sexpr(schematic.read_text(encoding="utf-8"))
    instances: dict[str, SList] = {}
    for instance in children(tree, "symbol"):
        ref = reference(instance)
        if not ref or ref.startswith("#"):
            continue
        if ref in instances:
            raise ValueError(f"Ambiguous schematic instance: {ref}")
        instances[ref] = instance
    extra = sorted(set(instances) - {part.reference for part in spec.parts})
    if extra:
        raise ValueError(f"Schematic holds undeclared parts: {', '.join(extra)}")
    for part in spec.parts:
        node = instances.get(part.reference)
        if node is None:
            raise ValueError(f"Missing schematic instance: {part.reference}")
        props = {atom(p[1]): atom(p[2]) for p in children(node, "property")}
        if (
            atom(child(node, "lib_id")[1]) != "Project:" + part.symbol.replace(":", "__")
            or props.get("Value") != part.value or props.get("MPN") != part.mpn
            or props.get("Footprint") != part.footprint
            or (atom(child(node, "in_bom")[1]) == "yes") != part.populated
            or (part.populated and any(atom(d[1]) == "yes" for d in children(node, "dnp")))
        ):
            raise ValueError(f"Electrical specification differs from schematic: {part.reference}")
    report = electrical_report(spec, embedded_symbols(spec, tree))
    require_electrical_report(report)
    return report


def inspect_native_input_closure(
    spec: NativeProjectSpec, schematic: Path, xml: Path
) -> tuple[BoardNetlist, dict[str, Any]]:
    """Compare exact native XML to declared identities and every connected pin.

    Pure inspection: callers must actually export XML from this schematic before
    retaining this report as preparation evidence. This is not package qualification.
    """
    schematic_bytes = schematic.read_bytes()
    xml_bytes = xml.read_bytes()
    netlist = parse_board_netlist(xml_bytes.decode("utf-8"))
    findings: list[str] = []
    declared = {part.reference: part for part in spec.parts}
    # The board-oriented parser intentionally filters non-board/unknown references.
    # At this authority boundary, silently discarded unexpected references are errors.
    xml_root = ET.fromstring(xml_bytes)
    for element in (*xml_root.iter("comp"), *xml_root.iter("node")):
        ref = element.get("ref", "")
        if not ref.startswith("#") and ref not in declared:
            findings.append(f"undeclared native reference: {ref}")
    # Deliberate NC terminals are omitted from board connectivity, but remain
    # source-bound obligations. Do not let that filtering hide an extra pin,
    # a duplicate terminal, or a connected pin that was declared NC.
    raw_terminals: set[tuple[str, str]] = set()
    for node in xml_root.iter("node"):
        ref, pin = node.get("ref", ""), node.get("pin", "")
        if ref.startswith("#"):
            continue
        if (ref, pin) in raw_terminals:
            findings.append(f"duplicate native terminal: {ref}.{pin}")
        raw_terminals.add((ref, pin))
        if "no_connect" in (node.get("pintype") or "").split("+"):
            part = declared.get(ref)
            if part is None or pin not in part.pins:
                findings.append(f"undeclared native terminal: {ref}.{pin}")
            elif part.pins[pin] is not None:
                findings.append(f"invalid native no-connect: {ref}.{pin}")
    components = {part.reference: part for part in netlist.components}
    if len(components) != len(netlist.components):
        findings.append("duplicate native component reference")
    if set(components) != set(declared):
        findings.append("native component reference coverage differs from specification")
    for ref in sorted(set(components) & set(declared)):
        native, part = components[ref], declared[ref]
        fields = dict(native.fields)
        if len(fields) != len(native.fields):
            findings.append(f"{ref}: duplicate native component field")
        for name, actual, expected in (
            ("value", native.value, part.value),
            ("footprint", native.footprint, part.footprint),
            ("MPN", fields.get("MPN"), part.mpn),
        ):
            if actual != expected:
                findings.append(f"{ref}: native {name} differs from specification")
    expected_nets: dict[str, list[tuple[str, str]]] = {}
    for part in spec.parts:
        for pin, net_name in part.pins.items():
            if net_name is not None:
                expected_nets.setdefault("/" + net_name, []).append((part.reference, pin))
    expected_nets = {name: sorted(nodes) for name, nodes in expected_nets.items()}
    actual_nets: dict[str, list[tuple[str, str]]] = {}
    seen_terminals: set[tuple[str, str]] = set()
    seen_names: set[str] = set()
    for net in netlist.nets:
        if net.name in seen_names:
            findings.append(f"duplicate native net name: {net.name}")
        seen_names.add(net.name)
        for ref, pin in net.nodes:
            if (ref, pin) in seen_terminals:
                findings.append(f"duplicate native terminal: {ref}.{pin}")
            seen_terminals.add((ref, pin))
            declared_part = declared.get(ref)
            if declared_part is None or pin not in declared_part.pins:
                findings.append(f"undeclared native terminal: {ref}.{pin}")
            elif net.name.startswith("unconnected-") and (
                declared_part.pins[pin] is not None or len(net.nodes) != 1
            ):
                findings.append(f"invalid native no-connect: {ref}.{pin}")
        if not net.name.startswith("unconnected-"):
            actual_nets[net.name] = sorted(net.nodes)
    if expected_nets != actual_nets:
        findings.append("native pin connectivity differs from specification")
    report = {
        "schema_id": "pcbsmith-native-input-closure-v1",
        "status": "failed" if findings else "passed",
        "expected": expected_nets,
        "observed": actual_nets,
        "findings": findings,
        "method": "Native KiCad XML compared against declared component identities and pin intent",
        "production_accepted": False,
        "schematic_sha256": hashlib.sha256(schematic_bytes).hexdigest(),
        "netlist_sha256": hashlib.sha256(xml_bytes).hexdigest(),
        "specification_sha256": hashlib.sha256(spec.model_dump_json().encode("utf-8")).hexdigest(),
        "limitations": (
            "MPN text equality is not datasheet pin-map or physical package qualification."
        ),
    }
    return netlist, report


def require_schematic_connectivity(spec: NativeProjectSpec, schematic: Path) -> None:
    """Export the saved sheet's netlist now and compare every pin with the specification.

    ``replay_electrical_review`` judges the specification's nets, so by itself it cannot
    see a wire that was deleted or moved in the sheet. KiCad reads a copy: the retained
    project gains no file.
    """
    with tempfile.TemporaryDirectory(prefix="pcbsmith-connectivity-") as folder:
        copy_ = Path(folder) / schematic.name
        copy_.write_bytes(schematic.read_bytes())
        _, report = inspect_native_input_closure(spec, copy_, export_kicad_netlist_xml(copy_))
    if report["status"] != "passed":
        raise ValueError("Schematic wiring differs from the specification: "
                         + "; ".join(report["findings"]))


def require_native_input_closure(spec: NativeProjectSpec, project: Path) -> BoardNetlist:
    """Reject stale or legacy unbound preparation before deriving layout inputs."""
    recorded = json.loads((project / "netlist-vs-intent.json").read_text(encoding="utf-8"))
    netlist, current = inspect_native_input_closure(
        spec,
        project / (spec.project_id + ".kicad_sch"),
        project / ".pcbsmith/kicad" / (spec.project_id + ".net.xml"),
    )
    if recorded.get("schema_id") != current["schema_id"]:
        raise ValueError("Legacy native report lacks input closure; refresh supported preparation")
    for name in ("schematic_sha256", "netlist_sha256", "specification_sha256"):
        if recorded.get(name) != current[name]:
            raise ValueError(f"Missing or stale native input closure: {name}")
    if recorded.get("status") != "passed" or current["status"] != "passed":
        raise ValueError("Native input closure failed: " + "; ".join(current["findings"]))
    if (project / "Project.kicad_sym").is_file() or (project / "electrical-review.json").exists():
        replay = replay_electrical_review(spec, project / (spec.project_id + ".kicad_sch"))
        for name, expected in (("electrical-review.json", replay),
                               ("netlist-rules.json", replay["findings"])):
            path = project / name
            if path.is_file() and json.loads(path.read_bytes()) != expected:
                raise ValueError(f"Stale electrical evidence: {name}")
    return netlist


def prepare_native_project(spec: NativeProjectSpec, output: Path, symbol_root: Path) -> Path:
    """Fresh draft only. Native XML mismatch leaves a failed attempt for inspection."""
    from pcbsmith.board_job import require_library_worker

    require_library_worker()
    spec.require_production_id()
    if output.exists():
        raise ValueError("Project preparation requires a fresh output directory")
    pinned_sources = {
        (p.kind, p.library_id): resolve_pinned_asset(p, symbol_root=symbol_root)
        for p in spec.asset_pins
    }
    resolved, footprints = {}, {}
    for part in spec.parts:
        if part.symbol not in resolved:
            resolved[part.symbol] = resolve_symbol(
                part.symbol, symbol_root, source_file=pinned_sources.get(("symbol", part.symbol))
            )
        actual = symbol_pins(resolved[part.symbol][0])
        if set(actual) != set(part.pins):
            raise ValueError(
                f"{part.reference}: incomplete or invalid pin intent: "
                f"{set(actual) ^ set(part.pins)}"
            )
        fp = load_footprint(
            part.footprint, source_file=pinned_sources.get(("footprint", part.footprint))
        )
        fp_pins = {p.name for p in fp.spec.pads if p.name}
        if set(actual) != fp_pins:
            raise ValueError(f"{part.reference}: symbol/footprint pin set mismatch")
        footprints[part.footprint] = fp
    flag, flag_source = resolve_symbol(
        "power:PWR_FLAG", symbol_root, source_file=pinned_sources.get(("symbol", "power:PWR_FLAG"))
    )
    pin_geometry = {}
    for part in spec.parts:
        for number, pin in symbol_pins(resolved[part.symbol][0]).items():
            at = _children(pin, "at")[0]
            pin_geometry[part.reference, number] = placed_pin(
                part.schematic_at,
                (float(_atom(at[1])), float(_atom(at[2]))),
                float(_atom(at[3])),
                part.schematic_rotation,
                part.pins[number],
            )
    presentation = (
        compile_presentation(
            spec.schematic_presentation,
            pin_geometry,
            {p.reference: p.schematic_at for p in spec.parts},
            identity=spec.project_id,
            page_notes_bottom=20 + len(spec.notes) * 5,
        )
        if spec.schematic_presentation is not None
        else None
    )
    if presentation is not None and spec.power_flag_positions:
        raise ValueError("Functional presentation places power flags on its verified wire anchors")
    output.mkdir(parents=True)
    (output / "design-spec.json").write_text(
        spec.model_dump_json(indent=2) + "\n", encoding="utf-8"
    )
    review = electrical_report(spec, {s: node for s, (node, _) in resolved.items()})
    (output / "electrical-review.json").write_text(
        json.dumps(review, indent=2) + "\n", encoding="utf-8",
    )
    (output / "netlist-rules.json").write_text(
        json.dumps(review["findings"], indent=2) + "\n",
        encoding="utf-8",
    )
    require_electrical_report(review)
    records, embedded, local_symbols = [], [], []
    symbol_ids = {}
    for sid, (node, source) in {**resolved, "power:PWR_FLAG": (flag, flag_source)}.items():
        local = sid.replace(":", "__")
        n = copy.deepcopy(node)
        original_name = _atom(n[1])
        for child in _children(n, "symbol"):
            child[1] = QuotedString(_atom(child[1]).replace(original_name + "_", local + "_", 1))
        n[1] = QuotedString(local)
        local_symbols.append(serialize_sexpr(n))
        n[1] = QuotedString("Project:" + local)
        embedded.append(serialize_sexpr(n))
        symbol_ids[sid] = "Project:" + local
        records.append(
            {
                "kind": "symbol",
                "resolution": "pinned_hit" if ("symbol", sid) in pinned_sources else "local_hit",
                "fetch_count": 0,
                "id": sid,
                "source": str(source),
                "sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
            }
        )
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
    libs = set()
    for fid, fp in footprints.items():
        lib, name = fid.split(":")
        libs.add(lib)
        dest = output / (lib + ".pretty") / (name + ".kicad_mod")
        dest.parent.mkdir(exist_ok=True)
        dest.write_bytes(fp.source_file.read_bytes())
        records.append(
            {
                "kind": "footprint",
                "resolution": "pinned_hit" if ("footprint", fid) in pinned_sources else "local_hit",
                "fetch_count": 0,
                "id": fid,
                "source": str(fp.source_file),
                "sha256": hashlib.sha256(dest.read_bytes()).hexdigest(),
            }
        )
    (output / "fp-lib-table").write_text(
        "(fp_lib_table\n"
        + "\n".join(
            f'(lib (name "{lib}") (type "KiCad") '
            f'(uri "${{KIPRJMOD}}/{lib}.pretty") (options "") '
            '(descr "Retained official footprint"))'
            for lib in sorted(libs)
        )
        + ")\n",
        encoding="utf-8",
    )
    (output / "library-sources.json").write_text(
        json.dumps(records, indent=2) + "\n", encoding="utf-8"
    )
    project = json.loads(
        _render_project(
            profile=spec.profile, min_through_hole_mm=spec.profile.geometry.minimum_finished_hole_mm
        )
    )
    project["board"]["design_settings"]["rule_severities"]["lib_footprint_mismatch"] = "error"
    (output / (spec.project_id + ".kicad_pro")).write_text(
        json.dumps(project, indent=2) + "\n", encoding="utf-8"
    )
    from pcbsmith.kicad.project_rules import write_custom_rules

    write_custom_rules(output / (spec.project_id + ".kicad_pro"), footprints)
    items = []
    power_anchors: dict[str, tuple[float, float]] = {}
    # Default: a wired, block-structured sheet laid out automatically. The labelled
    # stubs below remain for hand-placed specs and as the recorded fallback when the
    # automatic layout cannot place a design; either way the native netlist decides.
    paper, title_block = "A3", ""
    layout_record: dict[str, Any] = {
        "schema_id": "pcbsmith-schematic-layout-v1",
        "style": "labelled-stubs",
        "reason": "specification positions the schematic by hand",
    }
    readable_items: list[str] | None = None
    if spec.readable_sheet is not None or not spec.hand_placed_schematic:
        from pcbsmith.readable_schematic import readable_page

        try:
            layout, readable_items, title_block = readable_page(
                spec, {sid: node for sid, (node, _source) in resolved.items()}, symbol_ids
            )
        except ValueError as error:
            if spec.readable_sheet is not None:
                raise
            layout_record["reason"] = f"automatic layout failed: {error}"
        else:
            paper = layout.paper
            layout_record = {
                "schema_id": "pcbsmith-schematic-layout-v1",
                "style": "readable",
                "blocks": "authored" if spec.readable_sheet is not None else "derived",
                "paper": paper,
                "nets_drawn_with_labels_only": list(layout.unrouted_nets),
                "nets_wired_between_blocks": list(layout.joined_nets),
                "block_bounds_mm": layout.block_bounds_mm,
            }
    (output / "schematic-layout.json").write_text(
        json.dumps(layout_record, indent=2) + "\n", encoding="utf-8"
    )
    for part in spec.parts if readable_items is None else ():
        x, y = part.schematic_at
        pins = symbol_pins(resolved[part.symbol][0])
        ref_at, value_at = (x, y - 10.16), (x, y - 7.62)
        if part.reference.startswith(("R", "C")):
            ref_at, value_at = (x + 5.08, y - 1.27), (x + 8.89, y + 2.54)
        elif part.reference.startswith("Q"):
            ref_at, value_at = (x + 10.16, y - 2.54), (x + 10.16, y + 1.27)
        elif part.reference.startswith("U"):
            top = max(float(_atom(_children(pin, "at")[0][2])) for pin in pins.values())
            right = max(float(_atom(_children(pin, "at")[0][1])) for pin in pins.values())
            ref_at, value_at = (
                (x + right + 7.62, y - top - 2.54),
                (x + right + 7.62, y - top + 1.27),
            )
        rendered = _symbol(
            symbol_ids[part.symbol],
            part.reference,
            part.value,
            x,
            y,
            spec.project_id,
            pin_numbers=tuple(part.pins) or ("1",),
            footprint=part.footprint,
            rotation=part.schematic_rotation,
            in_bom=part.populated,
            reference_at=part.schematic_reference_at or ref_at,
            value_at=part.schematic_value_at or value_at,
            extra_properties=(("MPN", part.mpn), ("Design_role", part.role)),
        )
        if not part.pins:
            tree = parse_sexpr(rendered)
            tree = [n for n in tree if not (isinstance(n, list) and n and n[0] == "pin")]
            rendered = serialize_sexpr(tree)
        items.append(rendered)
        for number in symbol_pins(resolved[part.symbol][0]):
            geometry = pin_geometry[part.reference, number]
            px, py = geometry.at
            net = part.pins[number]
            if net is None:
                items.append(
                    f"(no_connect (at {px:g} {py:g}) "
                    f'(uuid "{stable_kicad_uuid(spec.project_id, part.reference, number, "nc")}"))'
                )
                continue
            if presentation is not None:
                continue
            ex, ey = geometry.stub_end
            items.append(_wire((px, py), (ex, ey)))
            label = parse_sexpr(_label(net, ex, ey))
            effects = _children(label, "effects")[0]
            effects.append(["justify", "right" if ex < px else "left"])
            items.append(serialize_sexpr(label))
            power_anchors.setdefault(net, (ex, ey))
    if presentation is not None:
        items.extend(presentation.items)
        power_anchors = presentation.power_anchors
    if readable_items is not None:
        items = readable_items
    for index, net in enumerate(spec.driven_power_nets if readable_items is None else (), 1):
        anchor = spec.power_flag_positions.get(net, power_anchors[net])
        if net in spec.power_flag_positions:
            end = (anchor[0], round(anchor[1] + 5.08, 5))
            items.extend((_wire(anchor, end), _label(net, *end)))
        items.append(
            _symbol(
                symbol_ids["power:PWR_FLAG"],
                f"#FLG0{index}",
                "PWR_FLAG",
                anchor[0],
                anchor[1],
                spec.project_id,
                pin_count=1,
                on_board=False,
                in_bom=False,
            )
        )
    for i, note in enumerate((spec.title, *spec.notes) if readable_items is None else ()):
        items.append(
            f"(text {json.dumps(note)} (at 15 {15 + i * 5} 0) "
            "(effects (font (size 1.5 1.5)) (justify left)) "
            f'(uuid "{stable_kicad_uuid(spec.project_id, "note", str(i))}"))'
        )
    schematic = output / (spec.project_id + ".kicad_sch")
    schematic.write_text(
        '(kicad_sch (version 20250114) (generator "pcbsmith") (uuid "'
        + stable_kicad_uuid(spec.project_id, "root")
        + f'") (paper "{paper}")\n{title_block}\n(lib_symbols\n'
        + "\n".join(embedded)
        + ")\n"
        + "\n".join(items)
        + '\n(sheet_instances (path "/" (page "1"))))\n',
        encoding="utf-8",
    )
    from pcbsmith.kicad.native_format import upgrade_generated_native_file

    upgrade_generated_native_file(schematic, output / "schematic-format.json")
    xml = export_kicad_netlist_xml(schematic)
    _, report = inspect_native_input_closure(spec, schematic, xml)
    (output / "netlist-vs-intent.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8"
    )
    if report["status"] != "passed":
        raise ValueError("Native input closure failed: " + "; ".join(report["findings"]))
    return schematic


def preparation_args(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("spec", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--symbol-root", type=Path, required=True)
    return parser.parse_args(argv)


def preflight_preparation(argv: Sequence[str]) -> None:
    """Read-only contract check before a bounded native worker is claimed."""
    args = preparation_args(argv)
    NativeProjectSpec.model_validate_json(args.spec.read_bytes()).require_production_id()


def main() -> None:
    import sys

    from pcbsmith.board_job import require_worker

    args = preparation_args(sys.argv[1:])
    require_worker("pcbsmith.native_project", sys.argv[1:])

    spec = NativeProjectSpec.model_validate_json(args.spec.read_bytes())
    print(prepare_native_project(spec, args.output, args.symbol_root))


if __name__ == "__main__":
    main()
