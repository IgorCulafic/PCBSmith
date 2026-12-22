"""Component cards: the machine-checkable contract for using a part.

One JSON per part under ``ai_assets/components/`` (hardening plan 6.2).
A card records what the datasheet says about HOW to use the part - pin
function classes and connection requirements, reviewed no-connects,
mandatory support parts, and operating limits - with page locators, so
compositions and boards can be validated against it instead of against
session memory.

Cards are cross-checked against two independent sources: the official
KiCad symbol (pin numbers, names, electrical types) and the footprint
(pad census). A card that disagrees with either never validates.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, model_validator

from pcbsmith.circuit.models import ReviewFinding
from pcbsmith.kicad.board import FOOTPRINT_LIBRARY, BoardNetlist

_BUNDLED_CARDS = Path(__file__).resolve().parent / "assets" / "components"
CARDS_DIR = (
    _BUNDLED_CARDS if _BUNDLED_CARDS.is_dir()
    else Path(__file__).resolve().parents[2] / "ai_assets" / "components"
)

PinRequirement = Literal[
    "required",     # must be on some net
    "must_tie",     # must be on the net mapped from tie_class
    "optional",     # may be connected or left open
    "nc_allowed",   # documented as safe to leave unconnected
    "nc_reserved",  # documented as MUST NOT connect (RESV/NC)
]


class CardPin(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    number: str
    name: str
    function: str  # power_in, gnd, output, feedback, enable, gpio, ...
    requirement: PinRequirement
    tie_class: str | None = None  # for must_tie: e.g. "GND"
    note: str = ""
    locator: str = ""  # datasheet page/section
    # Recommended supply of this pin where a part has several; replaces the card's vcc limits.
    supply_min_v: float | None = None
    supply_max_v: float | None = None
    io_max_v: float | None = None  # this pin tolerates more than the rest (5 V tolerant I/O)
    # The data line of a hardware SPI port this pin can be, where the chip fixes it: "SPI1 TX".
    spi_data: str = ""


class SupportPart(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    role: str
    # Composition roles that satisfy this requirement (exact match; the
    # card is explicit rather than fuzzy). Defaults to the role itself.
    matches: tuple[str, ...] = ()
    note: str = ""
    locator: str = ""

    def satisfied_by(self, roles: set[str]) -> bool:
        wanted = self.matches or (self.role,)
        return any(role in roles for role in wanted)


class DatasheetRef(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    local_path: str = ""
    sha256: str = ""
    source_url: str = ""


class OrderCode(BaseModel):
    """Another orderable number of the same device: reel packing or another package.

    It shares the card's pins and electrical limits. ``other_package`` drops the thermal
    limits, which belong to the package the card describes.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    mpn: str
    symbol: str
    locator: str
    other_package: bool = False


# Package names a card may use, and the KiCad footprint names (without library) that are it.
# The part after the pattern may only describe the land pattern, never another package.
PACKAGES: dict[str, str] = {
    "SOT-23": r"(SOT-?23(-3)?|TO-236AB)(_[a-z]\w*)?$",
    "SOT-23-5": r"(SOT-23-5|TSOT-23-5)",
    "SOT-23-6": r"(SOT-23-6|TSOT-23-6)",
    "SOT-323": r"SOT-323",
    "SOT-363": r"SOT-363",
    "SOT-89": r"SOT-89-3",
    "SOT-223": r"SOT-223-3",
    "SOT-563": r"SOT-563",
    "SOT-583-8": r"SOT-583-8",
    "TO-92": r"TO-92(?!-2)",
    "TO-220": r"TO-220-3",
    "TO-252": r"TO-252-2|TO-252-3",
    "TO-263-5": r"TO-263-5",
    "TO-263": r"TO-263-2|TO-263-3",
    "SMA": r"D_SMA(_|$)",
    "SMB": r"D_SMB(_|$)",
    "SMC": r"D_SMC(_|$)",
    "SOIC-8": r"(SOIC-8|SO-8)_3\.9x",
    "SOIC-8-N7": r"SOIC-8-N7_3\.9x",
    "SOIC-8-WIDE": r"(SOIC-8|SO-8)_5\.\d+x",
    "SOIC-8-EP": r"(SOIC-8|HSOP-8|SO-8)-1EP_|HSOP-8",
    "SOIC-14": r"(SOIC-14|SO-14)_3\.9x",
    "SOIC-16": r"(SOIC-16|SO-16)_3\.9x",
    "SOIC-16W": r"(SOIC-16W|SO-16W)_7\.5x",
    "TSSOP-8": r"TSSOP-8_",
    "TSSOP-14": r"TSSOP-14_",
    "TSSOP-16": r"TSSOP-16_",
    "TSSOP-20": r"TSSOP-20_",
    "HTSSOP-16": r"(HTSSOP-16|TSSOP-16)-1EP_",
    "HTSSOP-28": r"(HTSSOP-28|TSSOP-28)-1EP_",
    "VSSOP-8": r"(VSSOP-8|MSOP-8)_3",
    "VSSOP-8-SMALL": r"VSSOP-8_2",
    "DIP-8": r"DIP-8_",
    "DIP-14": r"DIP-14_",
    "DIP-16": r"DIP-16_",
    "LQFP-48": r"LQFP-48_7x7mm",
    "TQFP-32": r"TQFP-32_7x7mm",
    "QFN-16": r"\w*QFN-16",
    "QFN-56": r"\w*QFN-56",
    "QFN-24-4x4": r"InvenSense_QFN-24_4x4mm",
    "LGA-8-2.5x2.5": r"Bosch_LGA-8_2\.5x2\.5mm",
    "DFN-8-2.5x2.5": r"Sensirion_DFN-8-1EP_2\.5x2\.5mm",
    "DO-41": r"D_DO-41_",
    "WS2812B-5050": r"LED_WS2812B_PLCC4_5\.0x5\.0mm|LED_WS2812B-PLCC4",
    "ESP32-WROOM-32E": r"ESP32-WROOM-32(D|E|UE)?$",
    "ESP32-S3-WROOM-1": r"ESP32-S3-WROOM-1U?$",
    "ESP32-C3-WROOM-02": r"ESP32-C3-WROOM-02U?$",
}


class PartName(BaseModel):
    """Part numbers sold with this card's pinout, as a pattern for the whole text.

    ``orderable`` means the number itself fixes the package; a generic name (``LM358``) is
    sold in every package listed. ``same_limits`` is only for numbers the pinned datasheet
    covers: another maker's part shares the pinout, not the ratings.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    pattern: str
    packages: tuple[str, ...]
    orderable: bool = False
    same_limits: bool = True
    locator: str

    @model_validator(mode="after")
    def _known(self) -> PartName:
        re.compile(self.pattern)
        if not self.packages or set(self.packages) - set(PACKAGES):
            raise ValueError(f"unknown package in {self.packages}")
        return self

    def names(self, text: str) -> bool:
        return re.fullmatch(self.pattern, text.strip(), re.IGNORECASE) is not None


class PinDemand(BaseModel):
    """A connection the datasheet demands at one pin, checkable in the netlist (rule 7.40).

    - ``capacitor``: a capacitor from the pin to ``to``, of ``min_value``..``max_value`` farad.
    - ``resistor``: a resistor from the pin to ``to``, of ``min_value``..``max_value`` ohm.
    - ``not_tied``: the pin must not sit directly on ``to`` (``ground`` or ``supply``).
    - ``joined``: the pin must be on the same net as ``to``.
    - ``not_above``: the pin's voltage must not exceed that of ``pin:<number>``.
    - ``boot_level``: at reset the pin must read ``level``; nothing may pull it the other way,
      and no other chip's output may decide it.
    - ``unused``: the module itself uses the pin; nothing may be connected.
    ``to`` is ``ground``, ``supply`` or ``pin:<number>``. ``order_code`` limits the demand to
    part numbers that match it.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    pin: str
    kind: Literal[
        "capacitor", "resistor", "not_tied", "joined", "not_above", "boot_level", "unused"]
    to: str = ""
    min_value: float | None = None
    max_value: float | None = None
    level: Literal["", "high", "low"] = ""
    order_code: str = ""
    severity: Literal["blocker", "warning", "style"] = "warning"
    reason: str
    locator: str

    @model_validator(mode="after")
    def _complete(self) -> PinDemand:
        if self.kind == "boot_level":
            if not self.level or self.to:
                raise ValueError("boot_level needs a level and no 'to'")
        elif self.kind == "unused":
            if self.to:
                raise ValueError("unused has no 'to'")
        elif not re.fullmatch(r"ground|supply|pin:\w+", self.to):
            raise ValueError(f"{self.kind} needs 'to'")
        if self.kind == "not_tied" and self.to not in ("ground", "supply"):
            raise ValueError("not_tied is about ground or supply")
        if self.kind == "not_above" and not self.to.startswith("pin:"):
            raise ValueError("not_above compares two pins")
        return self


class ComponentCard(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_id: Literal["pcbsmith-component-card-v1"] = "pcbsmith-component-card-v1"
    mpn: str
    manufacturer: str = ""
    description: str = ""
    symbol: str  # official KiCad lib id
    footprint: str  # official KiCad lib id
    datasheet: DatasheetRef = DatasheetRef()
    support_status: Literal["draft", "needs_datasheet_review", "reviewed"] = "draft"
    pins: tuple[CardPin, ...] = ()
    required_support: tuple[SupportPart, ...] = ()
    limits: dict[str, float] = {}
    # Datasheet locator for each limit (law 5: every fact carries evidence).
    limit_sources: dict[str, str] = {}
    order_codes: tuple[OrderCode, ...] = ()
    part_names: tuple[PartName, ...] = ()
    demands: tuple[PinDemand, ...] = ()

    @model_validator(mode="after")
    def _demands_name_pins(self) -> ComponentCard:
        numbers = {pin.number for pin in self.pins}
        for demand in self.demands:
            far = demand.to.removeprefix("pin:") if demand.to.startswith("pin:") else demand.pin
            if {demand.pin, far} - numbers:
                raise ValueError(f"{self.mpn}: demand on unknown pin {demand.pin} / {demand.to}")
        return self

    def nc_pins(self) -> tuple[str, ...]:
        return tuple(
            pin.number
            for pin in self.pins
            if pin.requirement in ("nc_allowed", "nc_reserved", "optional")
        )


class ComponentCardError(RuntimeError):
    pass


def card_path(mpn: str) -> Path:
    safe = mpn.replace("/", "_").replace("\\", "_").replace(":", "_")
    return CARDS_DIR / f"{safe}.json"


def load_card(mpn: str) -> ComponentCard:
    path = card_path(mpn)
    if not path.exists():
        raise ComponentCardError(f"No component card for {mpn} at {path}.")
    return ComponentCard.model_validate_json(path.read_text(encoding="utf-8"))


def find_card(mpn: str, symbol: str) -> ComponentCard:
    """The card for an exact part number, or for one the card lists as the same device."""
    try:
        return load_card(mpn)
    except ComponentCardError:
        pass
    for path in sorted(CARDS_DIR.glob("*.json")):
        card = ComponentCard.model_validate_json(path.read_text(encoding="utf-8"))
        for code in card.order_codes:
            if code.mpn == mpn and code.symbol == symbol:
                limits = {k: v for k, v in card.limits.items()
                          if not (code.other_package and k.startswith("theta_"))}
                return card.model_copy(update={"mpn": mpn, "symbol": symbol, "limits": limits})
    raise ComponentCardError(f"No component card for {mpn} ({symbol}).")


@dataclass(frozen=True)
class RecognisedPart:
    """The reviewed card for a part, found by its name whatever symbol was drawn."""

    card: ComponentCard
    name: PartName
    text: str  # the part number or value that matched
    package_fits: bool | None  # None when the footprint is not a known package


def footprint_packages(footprint: str) -> frozenset[str]:
    name = footprint.rsplit(":", 1)[-1]
    return frozenset(key for key, pattern in PACKAGES.items()
                     if re.match(pattern, name, re.IGNORECASE))


@lru_cache(maxsize=4)
def _named_cards(folder: Path) -> tuple[ComponentCard, ...]:
    cards = (ComponentCard.model_validate_json(p.read_text(encoding="utf-8"))
             for p in sorted(folder.glob("*.json")))
    return tuple(c for c in cards if c.part_names and c.support_status == "reviewed")


def recognise_part(mpn: str, value: str, footprint: str) -> RecognisedPart | None:
    """The card whose part names match the order number, else the value; None when unsure."""
    packages = footprint_packages(footprint)
    for text in dict.fromkeys(t for t in (mpn, value) if t):
        hits = [(card, name) for card in _named_cards(CARDS_DIR) for name in card.part_names
                if name.names(text)]
        fitting = [h for h in hits if packages & set(h[1].packages)]
        # One card per package of a device: the footprint chooses. Without a fit, only an
        # unambiguous name says which part is meant.
        chosen = fitting or hits
        if len({card.mpn for card, _ in chosen}) == 1:
            card, name = chosen[0]
            return RecognisedPart(card, name, text, bool(fitting) if packages else None)
        if hits:
            return None
    return None


def validate_card_against_libraries(card: ComponentCard) -> tuple[str, ...]:
    """Census the card against the official symbol and footprint. Returns
    human-readable problems (empty = consistent)."""
    from pcbsmith.kicad.symbols import load_symbol, stacked_numbers

    problems: list[str] = []
    if card.symbol.startswith("PCBSmith:"):
        # Custom evidence-backed symbols (offline flyback parts) live in
        # the generated sidecar library, not the official install.
        from pcbsmith.kicad.export_flyback import _custom_pin_positions

        try:
            positions = _custom_pin_positions(card.symbol)
        except KeyError:
            return (f"Symbol {card.symbol} is not a known custom symbol.",)
        symbol_numbers = set(positions)
    else:
        try:
            symbol = load_symbol(card.symbol)
        except Exception as exc:  # noqa: BLE001 - report, don't crash
            return (f"Symbol {card.symbol} failed to load: {exc}",)
        symbol_numbers = {n for pin in symbol.pins for n in stacked_numbers(pin.number)}
    card_numbers = {pin.number for pin in card.pins}
    if symbol_numbers != card_numbers:
        problems.append(
            f"Pin census mismatch vs symbol {card.symbol}: card-only "
            f"{sorted(card_numbers - symbol_numbers)}, symbol-only "
            f"{sorted(symbol_numbers - card_numbers)}."
        )
    if card.footprint in FOOTPRINT_LIBRARY:
        pads = FOOTPRINT_LIBRARY[card.footprint].pads
    else:
        # New parts: census against the official library directly.
        from pcbsmith.kicad.library import load_footprint

        try:
            pads = load_footprint(card.footprint).spec.pads
        except Exception as exc:  # noqa: BLE001 - report, don't crash
            return (
                *problems,
                f"Footprint {card.footprint} failed to load: {exc}",
            )
    pad_numbers = {pad.name for pad in pads if pad.name}
    missing = card_numbers - pad_numbers
    if missing:
        problems.append(
            f"Card pins {sorted(missing)} have no pad on {card.footprint}."
        )
    if card.part_names:
        packages = footprint_packages(card.footprint)
        if not any(packages & set(name.packages) for name in card.part_names):
            problems.append(f"No part name of {card.mpn} covers its footprint {card.footprint}.")
        if not any(name.names(card.mpn) for name in card.part_names):
            problems.append(f"No part name of {card.mpn} matches the card's own number.")
    return tuple(problems)


def support_findings(
    card: ComponentCard,
    reference: str,
    composition_roles: set[str],
) -> tuple[ReviewFinding, ...]:
    """Rule 7.5: the datasheet's mandatory support parts must exist in
    the composition (a regulator without its catch diode passes every
    connectivity check and still burns)."""
    findings: list[ReviewFinding] = []
    for support in card.required_support:
        if support.satisfied_by(composition_roles):
            continue
        findings.append(
            ReviewFinding(
                rule="7.5",
                severity="blocker",
                scope="component",
                where=reference,
                evidence=(
                    f"{reference} ({card.mpn}) requires a "
                    f"'{support.role}' support part ({support.locator}) "
                    "but no composition role satisfies it."
                ),
                suggested_action=(
                    f"Add the part per the datasheet: {support.note}"
                ),
                source="check",
            )
        )
    return tuple(findings)


def card_contract_findings(
    card: ComponentCard,
    reference: str,
    netlist: BoardNetlist,
    tie_nets: dict[str, str],
) -> tuple[ReviewFinding, ...]:
    """Rule 7.4: the part's netlist connectivity must honour its card."""
    net_of = {
        (component_ref, pin): net.name
        for net in netlist.nets
        for component_ref, pin in net.nodes
    }
    findings: list[ReviewFinding] = []

    def finding(pin: CardPin, evidence: str, action: str) -> ReviewFinding:
        return ReviewFinding(
            rule="7.4",
            severity="blocker",
            scope="component",
            where=reference,
            evidence=(
                f"{reference} pin {pin.number} ({pin.name}, card "
                f"{card.mpn}): {evidence}"
            ),
            suggested_action=action,
            source="check",
        )

    for pin in card.pins:
        net = net_of.get((reference, pin.number))
        if pin.requirement == "required" and net is None:
            findings.append(
                finding(
                    pin,
                    "required by the card but on no net.",
                    f"Wire the pin per the datasheet ({pin.locator}).",
                )
            )
        elif pin.requirement == "must_tie":
            target = tie_nets.get(pin.tie_class or "")
            if target is None:
                findings.append(
                    finding(
                        pin,
                        f"must tie to {pin.tie_class} but the authority "
                        "provided no net mapping for that class.",
                        "Pass the tie-class net map to the design checks.",
                    )
                )
            elif net != target:
                findings.append(
                    finding(
                        pin,
                        f"must tie to {pin.tie_class} ({target}) but is on "
                        f"{net or 'no net'}.",
                        f"Tie the pin to {target} ({pin.note or pin.locator}).",
                    )
                )
        elif pin.requirement == "nc_reserved" and net is not None:
            findings.append(
                finding(
                    pin,
                    f"is reserved (must not connect) but is on {net}.",
                    "Disconnect the pin; the datasheet forbids connection.",
                )
            )
    return tuple(findings)


_ETYPE_DEFAULTS: dict[str, tuple[str, PinRequirement]] = {
    "power_in": ("power_in", "required"),
    "power_out": ("power_out", "required"),
    "input": ("input", "required"),
    "output": ("output", "optional"),
    "bidirectional": ("gpio", "optional"),
    "passive": ("passive", "required"),
    "no_connect": ("nc", "nc_reserved"),
    "open_collector": ("output", "optional"),
    "open_emitter": ("output", "optional"),
    "tri_state": ("output", "optional"),
    "free": ("other", "optional"),
    "unspecified": ("other", "optional"),
}


def draft_card_from_symbol(
    mpn: str,
    symbol_id: str,
    footprint_id: str,
    *,
    manufacturer: str = "",
    datasheet: DatasheetRef | None = None,
) -> ComponentCard:
    """A DRAFT card seeded from the official symbol's pin table. The
    electrical types give first-guess function classes and requirements;
    a human (or a validated extraction) must review before the card is
    trusted - drafts never claim more than the symbol knows."""
    from pcbsmith.kicad.symbols import load_symbol

    symbol = load_symbol(symbol_id)
    pins = []
    for symbol_pin in sorted(symbol.pins, key=lambda p: (len(p.number), p.number)):
        function, requirement = _ETYPE_DEFAULTS.get(
            symbol_pin.electrical_type, ("other", "optional")
        )
        if symbol_pin.name.upper() in ("GND", "VSS", "GNDA", "AGND"):
            function = "gnd"
        pins.append(
            CardPin(
                number=symbol_pin.number,
                name=symbol_pin.name,
                function=function,
                requirement=requirement,
                note=f"DRAFT: defaulted from symbol pin type "
                     f"'{symbol_pin.electrical_type}'; review the datasheet.",
            )
        )
    return ComponentCard(
        mpn=mpn,
        manufacturer=manufacturer,
        description=f"DRAFT card seeded from {symbol_id}",
        symbol=symbol_id,
        footprint=footprint_id,
        datasheet=datasheet or DatasheetRef(),
        support_status="draft",
        pins=tuple(pins),
    )


def save_card(card: ComponentCard) -> Path:
    path = card_path(card.mpn)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        card.model_dump_json(indent=2) + "\n", encoding="utf-8"
    )
    return path
