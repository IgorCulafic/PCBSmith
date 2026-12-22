"""The shipped component cards: they fit KiCad's libraries, and they catch what they are for."""

from __future__ import annotations

from dataclasses import replace

import pytest
from tests.unit.test_netlist_rules import part
from tests.unit.test_netlist_topology_rules import res, two

from pcbsmith.components import (
    CARDS_DIR,
    ComponentCard,
    load_card,
    recognise_part,
    validate_card_against_libraries,
)
from pcbsmith.kicad.symbols import load_symbol, stacked_numbers
from pcbsmith.netlist_card_rules import pinout_differences, with_card_facts
from pcbsmith.netlist_rules import NetlistPart, check_netlist_rules

NAMES = sorted(path.stem for path in CARDS_DIR.glob("*.json"))
SOT23 = "Package_TO_SOT_SMD:SOT-23"
SO8 = "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm"
SO8_WIDE = "Package_SO:SOIC-8_5.3x5.3mm_P1.27mm"


def drawn(card: ComponentCard, nets: dict[str, str | None], *, symbol: str = "",
          footprint: str = "", value: str = "") -> NetlistPart:
    """The part as KiCad's own symbol draws it, wired as given."""
    lib = symbol or card.symbol
    pins = {n: (pin.name, pin.electrical_type, nets.get(n)) for pin in load_symbol(lib).pins
            for n in stacked_numbers(pin.number)}
    return replace(part("U1", lib, value or card.mpn, pins), mpn="" if value else card.mpn,
                   footprint=footprint or card.footprint)


def hits(rule: str, *parts: NetlistPart) -> list[str]:
    return [f.severity for f in check_netlist_rules(parts) if f.rule == rule]


@pytest.mark.parametrize("name", NAMES)
def test_every_card_fits_the_libraries(name):
    card = load_card(name)
    assert validate_card_against_libraries(card) == ()
    assert card.support_status == "reviewed"
    for pin in card.pins:
        assert pin.locator
    assert set(card.limits) <= set(card.limit_sources)


@pytest.mark.parametrize("name", [n for n in NAMES if load_card(n).part_names])
def test_every_named_card_is_found_by_its_own_number(name):
    card = load_card(name)
    found = recognise_part(card.mpn, "", card.footprint)
    assert found is not None and found.card.mpn == card.mpn
    assert found.package_fits


@pytest.mark.parametrize("number", [
    "2N7002DW", "2N7002K", "BSS138W", "BC847BS", "BC857BS", "BAT54W", "BAV99S", "LM4040AIM3X",
    "ESP32-C3-MINI-1", "ESP32-S3-MINI-1", "W25Q128FVSIG", "WS2812B-2020", "TL431A-TO92X",
])
def test_similar_numbers_are_other_parts(number):
    assert recognise_part(number, "", "") is None


def test_symbols_with_another_pin_order_are_found():
    # A MOSFET drawn gate-drain-source, an LMV431 drawn like a TL431.
    fet = part("Q1", "Transistor_FET:Q_NMOS_GDS", "2N7002", {
        "1": ("G", "input", "G"), "2": ("D", "passive", "D"), "3": ("S", "passive", "GND")})
    assert hits("7.38", replace(fet, footprint=SOT23)) == ["blocker"]
    ref = part("U3", "PCBSmith:OLD", "LMV431", {
        "1": ("K", "passive", "OPK"), "2": ("REF", "input", "FB"), "3": ("A", "passive", "GND")})
    assert len(pinout_differences(ref, load_card("LMV431"))) == 2
    assert pinout_differences(replace(ref, pins=tuple(
        replace(p, name={"1": "REF", "2": "K"}.get(p.number, p.name)) for p in ref.pins)),
        load_card("LMV431")) == []


def test_the_flyback_uses_the_real_reference_pinout():
    from pcbsmith.kicad.export_flyback import U3_PIN_NETS

    roles = {p.name: U3_PIN_NETS[p.number] for p in load_card("LMV431").pins}
    assert roles == {"REF": "FBS", "CATHODE": "OPK", "ANODE": "GNDS"}


def test_flash_on_the_narrow_footprint():
    card = load_card("W25Q128JVSIQ")
    nets = {"1": "CS", "4": "GND", "8": "+3V3"}
    assert hits("7.39", drawn(card, nets, footprint=SO8)) == ["blocker"]
    assert hits("7.39", drawn(card, nets, footprint=SO8_WIDE)) == []


def translator(vref2: str, enable: str) -> NetlistPart:
    return drawn(load_card("PCA9306DCUR"), {
        "1": "GND", "2": "+3V3", "3": "SCL_A", "4": "SDA_A", "5": "SDA_B", "6": "SCL_B",
        "7": vref2, "8": enable})


def test_level_translator_bias():
    bias = res("R1", "BIAS", "+5V", "200k")
    assert hits("7.40", translator("BIAS", "BIAS"), bias) == []
    assert "blocker" in hits("7.40", translator("+5V", "+5V"))
    assert hits("7.40", translator("BIAS", "+3V3"), bias) == ["warning"]


def test_motor_driver_capacitors():
    chip = drawn(load_card("DRV8833PWPR"), {"11": "VCP", "12": "+5V", "13": "GND", "14": "VINT"})
    caps = [two("C1", "Device:C", "10n", "VCP", "+5V"),
            two("C2", "Device:C", "2.2u", "VINT", "GND"),
            two("C3", "Device:C", "10u", "+5V", "GND")]
    assert hits("7.40", chip, *caps) == []
    assert hits("7.40", chip, *caps[1:]) == ["warning"]


def test_regulator_enable_on_its_input():
    card = load_card("LM2596S-ADJ")
    nets = {"1": "+12V", "2": "SW", "3": "GND", "4": "FB"}
    assert hits("7.40", drawn(card, nets | {"5": "+12V"})) != []
    assert hits("7.40", drawn(card, nets | {"5": "GND"})) == []
    assert hits("7.40", drawn(card, nets | {"5": None})) == []


def test_only_the_tolerant_pins_take_5_v():
    card = load_card("STM32F103C8T6")
    supply = {p.number: "GND" if p.name.startswith("VSS") else "+3V3" for p in card.pins
              if p.name.startswith("V")}
    number = {p.name: p.number for p in card.pins}
    source = part("U2", "Lib:HC", "74HC125", {
        "1": ("Y", "output", "SIG"), "2": ("VCC", "power_in", "+5V"), "3": ("GND", "power_in",
                                                                         "GND")})
    assert hits("7.19", drawn(card, supply | {number["PB6"]: "SIG"}), source) == []
    assert hits("7.19", drawn(card, supply | {number["PA5"]: "SIG"}), source) == ["warning"]


def test_module_with_stacked_ground_pins_gets_its_limits():
    card = load_card("ESP32-WROOM-32E")
    pins = {pin.number: (pin.name, pin.electrical_type, "GND") for pin in
            load_symbol(card.symbol).pins}
    made = replace(part("U1", card.symbol, card.mpn, pins), mpn=card.mpn, footprint=card.footprint)
    assert with_card_facts(made).limits
