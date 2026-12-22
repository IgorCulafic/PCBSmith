"""Run PCBSmith's checks on a KiCad project somebody else drew.

    python tools/external_review.py PROJECT.kicad_sch --board BOARD.kicad_pcb --output DIR

KiCad exports the wiring; this file turns it into the parts the netlist rules read. Nothing is
declared for such a project (no rail voltages, currents or process), so rules that need a
declaration stay silent, and the board is assumed to be reflowed at a factory. Symbols from a
project's own library are matched to KiCad's library only when every pin number and name agree.
The project is never changed: older files are upgraded on a copy.

On other people's boards most circuit blockers were false (215 of 251, docs/implementation/
false-stops-2026-12-22.md). Only the rules in ``BLOCKING_RULES`` stop such a board; every other
circuit rule says "please check". ``rule_severity`` keeps what the rule itself said. PCBSmith's own
designs do not pass through this file and keep the strict severities.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import replace
from functools import cache
from pathlib import Path
from typing import Any

from pcbsmith.circuit.models import ReviewFinding
from pcbsmith.components import ComponentCardError, find_card
from pcbsmith.kicad.board_geometry_rules import BoardRuleContext, check_board_geometry
from pcbsmith.kicad.cli import find_kicad_cli, run_kicad_process
from pcbsmith.kicad.library import parse_sexpr
from pcbsmith.kicad.native_edits import atom
from pcbsmith.kicad.saved_board import read_saved_board
from pcbsmith.netlist_rules import NetlistPart, NetlistPin, check_netlist_rules
from pcbsmith.schematic_autolayout import component_quantity

Data = dict[str, Any]
# Circuit rules whose blockers were right on boards nobody had tuned them on: 7.29, 9 of 9.
BLOCKING_RULES = frozenset({"7.29"})
PLEASE_CHECK = "please check"
_PART_NUMBER = re.compile(
    r"^(mpn|(oem|mfr?)[ _.]?(p/?n|part.*)|manufacturer[ _]?part.*|part[ _]?number)$",
    re.IGNORECASE)
_NOT_FITTED = re.compile(r"^(dnp|dnf|dnm|do[ _]?not[ _]?(populate|fit|mount))$", re.IGNORECASE)
_GENERIC = {"R": "Device:R", "C": "Device:C", "L": "Device:L", "FB": "Device:FerriteBead"}
_CONNECTOR = re.compile(r"^(J|P|CN|CON|X)\d+$")
_CONNECTOR_NAME = re.compile(r"(^|[\W_])(conn|connector|header|receptacle)($|[\W_\d])",
                             re.IGNORECASE)
_LEFT_OUT = re.compile(r"^(open|dnp|dnf|dnm|dni|n/?f|not? ?(fitted|populated))$", re.IGNORECASE)


def _program() -> Path:
    install = find_kicad_cli()
    if install is None:
        raise ValueError("kicad-cli was not found")
    return install.path


def _symbols_folder() -> Path:
    return _program().parents[1] / "share" / "kicad" / "symbols"


@cache
def _official() -> dict[str, list[str]]:
    """Symbol name to the KiCad libraries that hold it."""
    found: dict[str, list[str]] = defaultdict(list)
    for path in sorted(_symbols_folder().glob("*.kicad_sym")):
        for name in re.findall(r'^\t\(symbol "([^"]+)"', path.read_text(encoding="utf-8"), re.M):
            found[name].append(path.stem)
    return dict(found)


@cache
def _official_pins(library: str, name: str) -> frozenset[tuple[str, str]]:
    tree = parse_sexpr((_symbols_folder() / f"{library}.kicad_sym").read_text(encoding="utf-8"))
    nodes = {atom(n[1]): n for n in tree if isinstance(n, list) and atom(n[0]) == "symbol"}
    node = nodes[name]
    base = next((atom(c[1]) for c in node
                 if isinstance(c, list) and atom(c[0]) == "extends"), "")
    pins: set[tuple[str, str]] = set()

    def walk(item: Any) -> None:
        if not isinstance(item, list):
            return
        if item and not isinstance(item[0], list) and atom(item[0]) == "pin":
            facts = {atom(c[0]): atom(c[1]) for c in item
                     if isinstance(c, list) and len(c) > 1 and not isinstance(c[1], list)}
            pins.add((facts["number"], facts["name"]))
            return
        for child in item:
            walk(child)

    walk(nodes[base] if base in nodes else node)
    return frozenset(pins)


def _pin_name(function: str, number: str) -> str:
    """KiCad 10 appends the pin number to the name ("VBAT_19")."""
    name = function.removesuffix(f"_{number}") if function != number else "~"
    return re.sub(r"_\{([^}]*)\}", r"\1", name) or "~"

_SIZE_CODE = {"1206", "1210", "1812", "2010", "2512"}
_MECHANICAL = re.compile(r"^(SW|BR|DB|D)\d")
_ACTIVE_PIN = re.compile(r"^(VDD|VCC|VIN|V\+|DIN|DOUT|DI|DO|EN)", re.IGNORECASE)


def _plain_value(reference: str, value: str) -> str:
    """The value inside a library's part name: R_4k7_0402 is 4k7, R1002 is 10k (EIA code)."""
    prefix = re.match(r"([RCL])\d", reference)
    if prefix is None:
        return value
    if (code := re.fullmatch(r"R([1-9]\d\d)(\d)", value)) and code[0][1:] not in _SIZE_CODE:
        return f"{int(code[1]) * 10 ** int(code[2])}"
    named = re.fullmatch(rf"{prefix[1]}_([^_]+)(_[^_]+)*", value)
    return named[1] if named and component_quantity(named[1]) is not None else value


def _as_passive(reference: str, pins: list[NetlistPin]) -> list[NetlistPin]:
    """Switch, bridge and diode terminals drive nothing and take no supply, whatever is drawn."""
    if not _MECHANICAL.match(reference) or any(_ACTIVE_PIN.match(p.name) for p in pins):
        return pins
    return [replace(p, electrical_type="passive") for p in pins]


def _symbol(library: str, name: str, reference: str, value: str,
            pins: list[NetlistPin]) -> str:
    """The symbol identity the rules know, or the project's own when nothing matches."""
    numbered = {(p.number, p.name) for p in pins}
    if library in _official().get(name, []):
        return f"{library}:{name}"
    for candidate in dict.fromkeys((name, value)):
        for official in _official().get(candidate, []):
            if len(pins) > 2 and _official_pins(official, candidate) == numbered:
                return f"{official}:{candidate}"
    prefix = re.match(r"[A-Z]+", reference)
    kind = _GENERIC.get(prefix[0]) if prefix else None
    if kind and len(pins) == 2 and (kind == "Device:FerriteBead"
                                    or component_quantity(value) is not None):
        return "Device:C_Polarized" if kind == "Device:C" and re.search(
            r"CP|polar", name, re.IGNORECASE) else kind
    if _CONNECTOR_NAME.search(name) or _CONNECTOR.match(reference) and (
        reference[0] != "X" or all(p.electrical_type == "passive" for p in pins)
    ):
        return f"Connector:{name}"
    return f"{library}:{name}"


def read_netlist(xml_file: Path) -> tuple[tuple[NetlistPart, ...], Data]:
    """Parts with their pins and nets from ``kicad-cli sch export netlist --format kicadxml``."""
    root = ET.parse(xml_file).getroot()
    names = [n.get("name", "") for n in root.iterfind("nets/net")]
    ends = Counter(name.rsplit("/", 1)[-1] for name in names)
    pins: dict[str, list[NetlistPin]] = defaultdict(list)
    for net in root.iterfind("nets/net"):
        full = net.get("name", "")
        short = full.rsplit("/", 1)[-1]
        label = short if full.startswith("/") and short and ends[short] == 1 else full
        nodes = net.findall("node")
        for node in nodes:
            number = node.get("pin", "")
            kind = node.get("pintype", "passive")
            alone = full.startswith("unconnected-") or "+no_connect" in kind
            pins[node.get("ref", "")].append(NetlistPin(
                number, _pin_name(node.get("pinfunction", number), number),
                kind.split("+")[0], None if alone else label, "no_connect" in kind))
    parts, matched = [], {}
    for comp in root.iterfind("components/comp"):
        ref = comp.get("ref", "")
        value = _plain_value(ref, comp.findtext("value") or "")
        source = comp.find("libsource")
        library, name, description = (
            (source.get(k, "") for k in ("lib", "part", "description"))
            if source is not None else ("", "", ""))
        fields = {f.get("name", ""): (f.text or "") for f in comp.iterfind("fields/field")}
        flags = {p.get("name") for p in comp.iterfind("property")}
        fitted = not flags & {"dnp", "exclude_from_board"} and not (
            re.match(r"[RCL]\d", ref) and _LEFT_OUT.match(value.strip())) and not any(
            _NOT_FITTED.match(field) and text.strip().lower() not in {"", "0", "no", "false"}
            for field, text in fields.items())
        mpn = next((text.strip() for field, text in fields.items()
                    if _PART_NUMBER.match(field) and text.strip()), "")
        own = _as_passive(ref, sorted(pins.get(ref, []), key=lambda p: p.number))
        symbol = _symbol(library, name, ref, value, own)
        if symbol != f"{library}:{name}":
            matched[ref] = f"{library}:{name} -> {symbol}"
        limits: dict[str, float] = {}
        origin, optional = "", frozenset[str]()
        for candidate in dict.fromkeys(c for c in (mpn, value) if c):
            try:
                card = find_card(candidate, symbol)
            except (ComponentCardError, OSError):
                continue
            if card.symbol == symbol and card.support_status == "reviewed":
                limits, origin = dict(card.limits), f"component card {card.mpn}"
                optional = frozenset(card.nc_pins())
                break
        parts.append(NetlistPart(
            reference=ref, symbol=symbol, value=value, populated=fitted,
            pins=tuple(own), role=value if symbol.startswith("Connector") else "", mpn=mpn,
            limits=tuple(sorted(limits.items())), limits_source=origin,
            footprint=comp.findtext("footprint") or "", description=description,
            optional_pins=optional))
    return tuple(parts), {
        "parts": len(parts), "nets": len(names), "matched_symbols": matched,
        "with_card": sorted(p.reference for p in parts if p.limits_source),
    }


def _kicad(*arguments: str) -> tuple[int, str]:
    result = run_kicad_process([_program(), *arguments])
    return result.returncode, (result.stderr or result.stdout or "").strip()


def _violations(report: Path) -> list[Data]:
    data = json.loads(report.read_text(encoding="utf-8"))
    groups = [data, *data.get("sheets", [])]
    found = [v for g in groups for key in ("violations", "unconnected_items", "schematic_parity")
             for v in g.get(key, [])]
    return [{"type": v.get("type"), "severity": v.get("severity"),
             "text": v.get("description"),
             "items": [i.get("description") for i in v.get("items", [])]} for v in found]


def label_findings(findings: Iterable[ReviewFinding]) -> list[Data]:
    """Circuit findings as reported for a foreign board, the most serious first."""
    labelled = []
    for finding in findings:
        data = finding.model_dump(mode="json")
        data["rule_severity"] = finding.severity
        if finding.rule not in BLOCKING_RULES and finding.severity != "style":
            data["severity"] = PLEASE_CHECK
        labelled.append(data)
    said = ["blocker", "warning", "style"]
    return sorted(labelled, key=lambda d: (d["severity"] != "blocker",
                                           said.index(d["rule_severity"])))


def review(schematic: Path | None, board: Path | None, output: Path) -> Data:
    output.mkdir(parents=True, exist_ok=True)
    result: Data = {"schematic": str(schematic), "board": str(board), "errors": []}

    def attempt(name: str, action: Any) -> None:
        try:
            result[name] = action()
        except Exception as error:  # one unreadable part must not hide the others
            result["errors"].append(f"{name}: {type(error).__name__}: {str(error)[:300]}")

    def circuit() -> list[Data]:
        xml = output / "netlist.xml"
        code, text = _kicad("sch", "export", "netlist", "--format", "kicadxml", "-o", str(xml),
                            str(schematic))
        if not xml.exists():
            raise ValueError(f"netlist export failed ({code}): {text}")
        parts, facts = read_netlist(xml)
        result["netlist"] = facts
        if not parts:  # KiCad exports an empty netlist, without an error, from a KiCad 5 .sch
            old = Path(str(schematic)).read_bytes()[:32].startswith(b"EESchema Schematic File")
            raise ValueError("no parts were read, so the circuit was not checked" + (
                ". This is a KiCad 5 schematic: open it in KiCad and save it once" if old else ""))
        coverage: dict[str, dict[str, object]] = {}
        findings = check_netlist_rules(parts, coverage=coverage)
        result["coverage"] = {k: len(v["subjects"]) for k, v in coverage.items()}  # type: ignore[arg-type]
        return label_findings(findings)

    def erc() -> list[Data]:
        report = output / "erc.json"
        _kicad("sch", "erc", "--format", "json", "-o", str(report), str(schematic))
        return _violations(report)

    def layout() -> list[Data]:
        copy = output / "board" / Path(str(board)).name
        copy.parent.mkdir(exist_ok=True)
        shutil.copyfile(Path(str(board)), copy)
        _kicad("pcb", "upgrade", str(copy))
        context = BoardRuleContext(assembly_process="reflow", silkscreen_process="printed",
                                   via_process="plated_through_hole")
        return [f.model_dump(mode="json")
                for f in check_board_geometry(read_saved_board(copy), context)]

    def drc() -> list[Data]:
        report = output / "drc.json"
        _kicad("pcb", "drc", "--format", "json", "--schematic-parity", "-o", str(report),
               str(board))
        if not report.exists():
            raise ValueError("KiCad could not check this board; an old file must be saved once "
                             "in the current KiCad")
        return _violations(report)

    if schematic is not None:
        attempt("circuit", circuit)
        attempt("erc", erc)
    if board is not None:
        attempt("layout", layout)
        attempt("drc", drc)
    (output / "review.json").write_text(json.dumps(result, indent=1), encoding="utf-8")
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("schematic", type=Path)
    parser.add_argument("--board", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = review(args.schematic, args.board, args.output)
    for name in ("circuit", "layout"):
        for f in result.get(name, []):
            if f["severity"] != "style":
                print(f"{f['rule']} {f['severity']} {f['where']}: {f['evidence']}")
    print({k: len(result[k]) for k in ("circuit", "erc", "layout", "drc") if k in result},
          result["errors"] or "")
    return 1 if result["errors"] else 0


if __name__ == "__main__":
    sys.exit(main())
