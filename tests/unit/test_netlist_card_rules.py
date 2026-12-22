"""Rules 7.38-7.43 on small made-up cards: each fires on the mistake and spares the good circuit."""

from __future__ import annotations

from dataclasses import replace

import pytest
from pydantic import ValidationError
from tests.unit.test_netlist_rules import part
from tests.unit.test_netlist_topology_rules import res, two

from pcbsmith import components
from pcbsmith.components import (
    CardPin,
    ComponentCard,
    PartName,
    PinDemand,
    footprint_packages,
    recognise_part,
)
from pcbsmith.netlist_rules import NetlistPart, check_netlist_rules

SOT23 = "Package_TO_SOT_SMD:SOT-23"
SO8 = "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm"


def card(mpn: str, footprint: str, pins: dict[str, tuple[str, str]], names: list[PartName],
         **more: object) -> ComponentCard:
    return ComponentCard(
        mpn=mpn, symbol="Lib:X", footprint=footprint, support_status="reviewed",
        pins=tuple(CardPin(number=n, name=name, function=function, requirement="required",
                           locator="p1") for n, (name, function) in pins.items()),
        part_names=tuple(names), **more)


def named(pattern: str, *packages: str, **more: object) -> PartName:
    return PartName(pattern=pattern, packages=packages, locator="p2", **more)


FET_PINS = {"1": ("G", "gate"), "2": ("S", "source"), "3": ("D", "drain")}
CARDS = [
    card("NFET-7", SOT23, FET_PINS,
         [named(r"NFET(-7)?", "SOT-23"), named("NFET-OTHER", "SOT-23", same_limits=False)],
         limits={"vgs_max_v": 20, "vgs_th_max_v": 2.5, "vgs_drive_min_v": 4.5}),
    card("PFET", SOT23, FET_PINS, [named("PFET", "SOT-23")], limits={"vgs_max_v": 12}),
    card("FLASH-W", "Package_SO:SOIC-8_5.3x5.3mm_P1.27mm",
         {"1": ("/CS", "input"), "2": ("DO", "output"), "4": ("GND", "gnd"),
          "8": ("VCC", "power_in")},
         [named("FLASH-W", "SOIC-8-WIDE", orderable=True)],
         demands=(PinDemand(pin="1", kind="not_tied", to="ground", severity="blocker",
                            reason="It starts each transfer.", locator="p3"),)),
    card("AMP", SO8, {"1": ("OUTA", "output"), "2": ("INA-", "input"), "3": ("INA+", "input"),
                      "4": ("V-", "gnd"), "8": ("V+", "power_in")}, [named("AMP", "SOIC-8")],
         description="Dual amplifier.", limits={"vicm_below_supply_v": 2.0}),
    card("COMP", SO8, {"1": ("OUTA", "output"), "2": ("INA-", "input"), "3": ("INA+", "input"),
                       "4": ("GND", "gnd"), "8": ("VCC", "power_in")}, [named("COMP", "SOIC-8")],
         description="Dual comparator.", limits={"vicm_below_supply_v": 2.0}),
    card("MCU", SO8, {"1": ("BOOT", "boot"), "2": ("VCAP", "passive"), "3": ("REF", "reference"),
                      "4": ("GND", "gnd"), "8": ("VCC", "power_in")}, [named("MCU", "SOIC-8")],
         demands=(
             PinDemand(pin="1", kind="boot_level", level="low", reason="Else no start.",
                       locator="p4"),
             PinDemand(pin="2", kind="capacitor", to="ground", min_value=1e-6, max_value=1e-5,
                       reason="Core supply.", locator="p5"),
             PinDemand(pin="3", kind="resistor", to="pin:8", min_value=1e5, max_value=3e5,
                       reason="Bias.", locator="p6"))),
    ComponentCard(
        mpn="SHIFT", symbol="Lib:Y", footprint=SO8, support_status="reviewed",
        part_names=(named("SHIFT", "SOIC-8"),),
        pins=tuple(CardPin(number=n, name=name, function=f, requirement="required", locator="p1",
                           supply_min_v=low, supply_max_v=high)
                   for n, name, f, low, high in (
                       ("1", "VA", "power_in", 1.4, 3.6), ("2", "VB", "power_in", 1.65, 5.5),
                       ("3", "REF", "reference", None, None), ("4", "GND", "gnd", None, None),
                       ("8", "EN", "enable", None, None))),
        limits={"icc_max_a": 1e-3},
        demands=(
            PinDemand(pin="1", kind="not_above", to="pin:2", severity="blocker", reason="x",
                      locator="p1"),
            PinDemand(pin="8", kind="joined", to="pin:3", reason="x", locator="p1"),
            PinDemand(pin="3", kind="not_tied", to="supply", severity="blocker", reason="x",
                      locator="p1"))),
]


@pytest.fixture(autouse=True)
def library(tmp_path, monkeypatch):
    for c in CARDS:
        (tmp_path / f"{c.mpn}.json").write_text(c.model_dump_json(), encoding="utf-8")
    monkeypatch.setattr(components, "CARDS_DIR", tmp_path)


def hits(rule: str, *parts: NetlistPart) -> list[str]:
    return [f.severity for f in check_netlist_rules(parts) if f.rule == rule]


def fet(value: str, g: str, s: str, d: str, *, order: str = "GSD", footprint: str = SOT23,
        kind: str = "N") -> NetlistPart:
    nets = {"G": g, "S": s, "D": d}
    made = part("Q1", f"Transistor_FET:Q_{kind}MOS", value, {
        str(i): (name, "input" if name == "G" else "passive", nets[name])
        for i, name in enumerate(order, 1)})
    return replace(made, footprint=footprint, description=f"{kind}-Channel MOSFET")


def at(made: NetlistPart, footprint: str) -> NetlistPart:
    return replace(made, footprint=footprint)


# --- recognising a part ---------------------------------------------------------------


@pytest.mark.parametrize(("name", "package"), [
    ("SOT-23", "SOT-23"), ("SOT-23_Handsoldering", "SOT-23"), ("SOT-23-5", "SOT-23-5"),
    ("SOT-223-3_TabPin2", "SOT-223"), ("SOT23", "SOT-23"), ("D_SMA", "SMA"),
    ("SOIC-8_5.3x5.3mm_P1.27mm", "SOIC-8-WIDE"), ("SOIC-8_3.9x4.9mm_P1.27mm", "SOIC-8")])
def test_footprint_names_one_package(name, package):
    assert footprint_packages(f"Any:{name}") == {package}


@pytest.mark.parametrize("name", ["SOT-23W", "TO-92-2", "MyFootprint"])
def test_other_bodies_are_not_guessed(name):
    assert footprint_packages(f"Any:{name}") == frozenset()


def test_part_number_goes_before_the_value_and_unknown_suffixes_stay_unknown():
    assert recognise_part("NFET-7", "PFET", SOT23).card.mpn == "NFET-7"
    assert recognise_part("", "NFETDW", SOT23) is None
    assert recognise_part("", "NFET", "Own:Thing").package_fits is None


def test_a_card_cannot_demand_something_of_a_pin_it_does_not_have():
    with pytest.raises(ValidationError, match="unknown pin"):
        card("X", SOT23, FET_PINS, [], demands=(PinDemand(
            pin="9", kind="not_tied", to="ground", reason="x", locator="p1"),))


# --- 7.38 -----------------------------------------------------------------------------


def test_transistor_symbol_with_another_pin_order():
    assert hits("7.38", fet("NFET", "g", "GND", "d")) == []
    assert hits("7.38", fet("NFET", "g", "GND", "d", order="GDS")) == ["blocker"]
    unknown = fet("NFET", "g", "GND", "d", order="GDS", footprint="Own:Body")
    assert hits("7.38", unknown) == ["warning"]
    assert hits("7.38", fet("OTHERFET", "g", "GND", "d", order="GDS")) == []


def test_the_symbol_the_card_was_reviewed_with_is_accepted():
    drawn = replace(fet("NFET", "g", "GND", "d", order="GDS"), symbol="Lib:X")
    assert hits("7.38", drawn) == []


def test_ratings_come_only_with_the_same_part():
    drive = [fet("NFET", "+3V3", "GND", "d"), fet("NFET-OTHER", "+3V3", "GND", "d")]
    assert [hits("7.42", p) for p in drive] == [["style"], []]
    assert hits("7.42", fet("NFET", "+3V3", "GND", "d", order="GDS")) == []


# --- 7.39 -----------------------------------------------------------------------------


def flash(cs: str, footprint: str) -> NetlistPart:
    return at(part("U1", "Lib:Flash", "FLASH-W", {
        "1": ("~{CS}", "input", cs), "2": ("DO", "output", "Q"), "4": ("GND", "power_in", "GND"),
        "8": ("VCC", "power_in", "+3V3")}), footprint)


def test_ordered_body_and_footprint():
    assert hits("7.39", flash("CS", "Package_SO:SOIC-8_5.3x5.3mm_P1.27mm")) == []
    assert hits("7.39", flash("CS", SO8)) == ["blocker"]


def test_size_in_a_resistor_number():
    r = replace(res("R1", "A", "B"), mpn="CRCW060310K0FKEA")
    assert hits("7.39", at(r, "Resistor_SMD:R_0603_1608Metric")) == []
    assert hits("7.39", at(r, "Resistor_SMD:R_0402_1005Metric")) == ["blocker"]


# --- 7.40 -----------------------------------------------------------------------------


def test_chip_select_tied_to_ground():
    wide = "Package_SO:SOIC-8_5.3x5.3mm_P1.27mm"
    assert hits("7.40", flash("GND", wide)) == ["blocker"]
    assert hits("7.40", flash("CS", wide), res("R1", "CS", "+3V3")) == []


def mcu(boot: str | None = None, cap: str | None = "CAP", ref: str | None = "REF"
        ) -> NetlistPart:
    return at(part("U1", "Lib:Mcu", "MCU", {
        "1": ("BOOT", "input", boot), "2": ("VCAP", "passive", cap), "3": ("REF", "passive", ref),
        "4": ("GND", "power_in", "GND"), "8": ("VCC", "power_in", "+3V3")}), SO8)


def cap(value: str, a: str = "CAP", b: str = "GND") -> NetlistPart:
    return two("C1", "Device:C", value, a, b)


def test_demanded_parts_are_there_with_the_right_value():
    bias = res("R9", "REF", "+3V3", "200k")
    good = [mcu(), cap("2.2u"), bias]
    assert hits("7.40", *good) == []
    assert hits("7.40", mcu(), cap("100n"), bias) == ["warning"]
    assert hits("7.40", mcu(cap=None), bias) == ["warning"]
    assert hits("7.40", mcu(), cap("2.2u")) == ["warning"]  # no bias resistor
    assert hits("7.40", mcu(ref="+3V3"), cap("2.2u")) == ["warning"]  # tied straight across
    assert hits("7.40", mcu(), cap("2.2u"), res("R9", "REF", "+3V3", "10k")) == ["warning"]


@pytest.mark.parametrize(("pull", "expected"), [
    ([], []), ([res("R1", "BOOT", "GND")], []), ([res("R1", "BOOT", "+3V3")], ["warning"]),
    ([res("R1", "BOOT", "X", "330"), res("R2", "X", "+3V3")], ["warning"]),
    ([res("R1", "BOOT", "GND"), res("R2", "BOOT", "+3V3")], [])])
def test_boot_pin_level(pull, expected):
    rest = [cap("2.2u"), res("R9", "REF", "+3V3", "200k")]
    assert hits("7.40", mcu(boot="BOOT"), *rest, *pull) == expected


def shifter(a: str, b: str, ref: str, en: str) -> NetlistPart:
    return at(part("U1", "Lib:Shift", "SHIFT", {
        "1": ("VA", "power_in", a), "2": ("VB", "power_in", b), "3": ("REF", "power_in", ref),
        "4": ("GND", "power_in", "GND"), "8": ("EN", "input", en)}), SO8)


def test_supplies_in_order_and_joined_pins():
    bias = res("R1", "BIAS", "+5V", "200k")
    assert hits("7.40", shifter("+3V3", "+5V", "BIAS", "BIAS"), bias) == []
    assert hits("7.40", shifter("+5V", "+3V3", "BIAS", "BIAS"), bias) == ["blocker"]
    assert hits("7.40", shifter("+3V3", "+5V", "BIAS", "EN"), bias) == ["warning"]
    assert hits("7.40", shifter("+3V3", "+5V", "+5V", "+5V")) == ["blocker"]


def test_each_supply_pin_has_its_own_range():
    bias = res("R1", "BIAS", "+5V", "200k")
    assert hits("7.20", shifter("+3V3", "+5V", "BIAS", "BIAS"), bias) == []
    assert hits("7.20", shifter("+5V", "+5V", "BIAS", "BIAS"), bias) == ["blocker"]


# --- 7.41 -----------------------------------------------------------------------------


def amp(kind: str, minus: str, plus: str) -> NetlistPart:
    return at(part("U1", "Lib:Amp", kind, {
        "1": ("OUTA", "output", "OUT"), "2": ("INA-", "input", minus),
        "3": ("INA+", "input", plus), "4": ("V-", "power_in", "GND"),
        "8": ("V+", "power_in", "+5V")}), SO8)


def test_input_above_the_range():
    high = [res("R1", "+5V", "H", "10k"), res("R2", "H", "GND", "40k")]  # 4 V
    low = [res("R3", "+5V", "L", "10k"), res("R4", "L", "GND", "10k")]  # 2.5 V
    assert hits("7.41", amp("AMP", "L", "L"), *low) == []
    assert hits("7.41", amp("AMP", "L", "H"), *low, *high) == ["warning"]
    assert hits("7.41", amp("COMP", "L", "H"), *low, *high) == []  # one input in range is enough
    assert hits("7.41", amp("COMP", "H", "H"), *high) == ["warning"]
    assert hits("7.41", amp("AMP", "SENSOR", "L"), *low) == []  # unknown level: no judgement


# --- 7.42 -----------------------------------------------------------------------------


def logic(net: str, supply: str = "+3V3") -> NetlistPart:
    return part("U2", "MCU:X", "x", {"1": ("PA0", "output", net),
                                     "2": ("VDD", "power_in", supply)})


def test_gate_voltage():
    assert hits("7.42", fet("NFET", "g", "GND", "d"), logic("g", "+5V")) == []
    assert hits("7.42", fet("NFET", "g", "GND", "d"), logic("g", "+3V3")) == ["style"]
    assert hits("7.42", fet("NFET", "g", "GND", "d"), logic("g", "+1V8")) == ["warning"]
    assert hits("7.42", fet("NFET", "+24V", "GND", "d")) == ["blocker"]


def test_p_channel_high_side_switch():
    switch = fet("ANYPFET", "g", "+12V", "load", kind="P")
    assert hits("7.42", switch, logic("g")) == ["blocker"]  # 3.3 V cannot switch it off
    assert hits("7.42", switch, res("R1", "g", "+12V")) == []
    assert hits("7.42", fet("ANYPFET", "g", "+3V3", "load", kind="P"), logic("g")) == []


def test_p_channel_gate_rating():
    held = [fet("PFET", "g", "+24V", "in", kind="P"), res("R1", "g", "GND")]
    zener = two("D1", "Device:D_Zener", "10V", "+24V", "g", names=("K", "A"))
    assert hits("7.42", *held) == ["blocker"]
    assert hits("7.42", *held, zener) == []


# --- 7.30, references measured from the output ----------------------------------------------


def test_adjustable_regulator_referred_to_its_output():
    def circuit(top: str, bottom: str) -> list[NetlistPart]:
        regulator = replace(part("U1", "Regulator_Linear:X-ADJ", "X-ADJ", {
            "1": ("ADJ", "input", "ADJ"), "2": ("VO", "power_out", "+5V"),
            "3": ("VI", "power_in", "+12V")}),
            limits=(("iadj_max_a", 1e-4), ("vref_out_adj_v", 1.25)), limits_source="card X")
        return [regulator, res("R1", "+5V", "ADJ", top), res("R2", "ADJ", "GND", bottom)]
    assert hits("7.30", *circuit("240", "720")) == []
    assert hits("7.30", *circuit("720", "240")) == ["blocker"]
    assert hits("7.30", *circuit("10k", "30k")) == ["warning"]  # adjust-pin current moves it
