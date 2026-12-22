"""Rulebook 7.8-7.12: each netlist rule passes a correct circuit and fires on the error.

Pin names and electrical types are copied from the official KiCad 10 symbols
(USB_C_Receptacle_USB2.0_16P, SHT31-DIS, Crystal, Crystal_GND24, Device:R/C).
"""

from __future__ import annotations

import pytest

from pcbsmith.components import load_card, validate_card_against_libraries
from pcbsmith.native_project import NativeProjectSpec, ProjectPart, netlist_rule_findings
from pcbsmith.netlist_rules import NetlistPart, NetlistPin, check_netlist_rules

USB_PINS = {
    "A1": ("GND", "passive"), "A4": ("VBUS", "passive"), "A5": ("CC1", "bidirectional"),
    "A6": ("D+", "bidirectional"), "A7": ("D-", "bidirectional"),
    "B1": ("GND", "passive"), "B4": ("VBUS", "passive"), "B5": ("CC2", "bidirectional"),
    "B6": ("D+", "bidirectional"), "B7": ("D-", "bidirectional"),
}


def part(ref: str, symbol: str, value: str, pins: dict[str, tuple[str, str, str | None]],
         *, populated: bool = True) -> NetlistPart:
    return NetlistPart(ref, symbol, value, populated,
                       tuple(NetlistPin(n, *spec) for n, spec in pins.items()))


def r(ref: str, a: str | None, b: str | None, value: str = "10k", **kw: bool) -> NetlistPart:
    return part(ref, "Device:R", value, {"1": ("", "passive", a), "2": ("", "passive", b)}, **kw)


def c(ref: str, a: str | None, b: str | None, value: str = "100n") -> NetlistPart:
    return part(ref, "Device:C", value, {"1": ("", "passive", a), "2": ("", "passive", b)})


def usb(nets: dict[str, str | None]) -> NetlistPart:
    defaults = {"A1": "GND", "B1": "GND", "A4": "VBUS", "B4": "VBUS", "A5": "CC1", "B5": "CC2",
                "A6": "DP", "B6": "DP", "A7": "DM", "B7": "DM"}
    defaults.update(nets)
    return part("J1", "Connector:USB_C_Receptacle_USB2.0_16P", "USB-C",
                {n: (*USB_PINS[n], defaults[n]) for n in USB_PINS})


def mcu(pins: dict[str, tuple[str, str, str | None]]) -> NetlistPart:
    base = {"1": ("VDD", "power_in", "+3V3"), "2": ("GND", "power_in", "GND")}
    return part("U1", "MCU:Generic", "MCU", {**base, **pins})


def sensor(sda: str | None = "SDA", scl: str | None = "SCL") -> NetlistPart:
    return part("U2", "Sensor_Humidity:SHT31-DIS", "SHT31", {
        "1": ("SDA", "bidirectional", sda), "4": ("SCL", "input", scl),
        "5": ("VDD", "power_in", "+3V3"), "8": ("VSS", "power_in", "GND"),
    })


BATCH_ONE = {"7.8", "7.9", "7.10", "7.11", "7.12"}


def rules(parts: list[NetlistPart]) -> list[tuple[str, str]]:
    """Findings of rules 7.8-7.12 only; batch-2 rules have their own tests below."""
    return [(f.rule, f.severity) for f in check_netlist_rules(parts) if f.rule in BATCH_ONE]


def evidence(parts: list[NetlistPart]) -> str:
    return " | ".join(f.evidence for f in check_netlist_rules(parts))


# 7.8 USB-C sink -------------------------------------------------------------

GOOD_USB = [usb({}), r("R1", "CC1", "GND", "5.1k"), r("R2", "CC2", "GND", "5k1")]


def test_usb_c_sink_with_two_rd_passes():
    assert rules(GOOD_USB) == []


def test_usb_c_tied_cc_lines_are_a_blocker():
    parts = [usb({"A5": "CC", "B5": "CC"}), r("R1", "CC", "GND", "5.1k")]
    assert rules(parts) == [("7.8", "blocker")]
    assert "ties CC1 and CC2" in evidence(parts)


def test_usb_c_missing_rd_is_a_blocker():
    assert rules([usb({}), r("R1", "CC1", "GND", "5.1k")]) == [("7.8", "blocker")]


def test_usb_c_unconnected_cc_lines_are_a_blocker():
    assert rules([usb({"A5": None, "B5": None})]) == [("7.8", "blocker")]


def test_usb_c_wrong_rd_value_is_a_warning():
    parts = [usb({}), r("R1", "CC1", "GND", "10k"), r("R2", "CC2", "GND", "5.1k")]
    assert rules(parts) == [("7.8", "warning")]


def test_usb_c_split_data_pins_are_a_blocker():
    parts = [*GOOD_USB[1:], usb({"B6": None})]
    assert rules(parts) == [("7.8", "blocker")]
    assert "either way up" in evidence(parts)


def test_usb_c_cc_owned_by_a_controller_is_not_judged():
    pd = part("U3", "Interface_USB:FUSB302B", "FUSB302", {
        "1": ("CC1", "bidirectional", "CC1"), "2": ("CC2", "bidirectional", "CC2")})
    assert rules([usb({}), pd]) == []


# 7.9 I2C pull-ups -------------------------------------------------------------

I2C_MCU = mcu({"3": ("PB7", "bidirectional", "SDA"), "4": ("PB6", "bidirectional", "SCL")})


def test_i2c_with_pullups_passes():
    parts = [I2C_MCU, sensor(), r("R1", "+3V3", "SDA", "4.7k"), r("R2", "+3V3", "SCL", "4k7")]
    assert rules(parts) == []


def test_i2c_without_pullups_is_a_blocker_per_line():
    assert rules([I2C_MCU, sensor()]) == [("7.9", "blocker"), ("7.9", "blocker")]


def test_i2c_pullup_marked_not_fitted_is_a_blocker():
    parts = [I2C_MCU, sensor(), r("R1", "+3V3", "SDA", "4.7k", populated=False),
             r("R2", "+3V3", "SCL", "4.7k")]
    assert rules(parts) == [("7.9", "blocker")]
    assert "not fitted" in evidence(parts)


def test_i2c_line_leaving_the_board_is_a_warning():
    header = part("J2", "Connector_Generic:Conn_01x02", "I2C", {
        "1": ("Pin_1", "passive", "SDA"), "2": ("Pin_2", "passive", "SCL")})
    assert rules([I2C_MCU, sensor(), header]) == [("7.9", "warning"), ("7.9", "warning")]


def test_i2c_pullup_too_strong_for_3_ma_is_a_warning():
    parts = [I2C_MCU, sensor(), r("R1", "+3V3", "SDA", "470"), r("R2", "+3V3", "SCL", "4.7k")]
    assert rules(parts) == [("7.9", "warning")]
    assert "3 mA" in evidence(parts)


def test_i2c_pullup_too_weak_for_standard_mode_is_a_warning():
    parts = [I2C_MCU, sensor(), r("R1", "+3V3", "SDA", "100k"), r("R2", "+3V3", "SCL", "4.7k")]
    assert rules(parts) == [("7.9", "warning")]
    assert "ESTIMATED" in evidence(parts)


# 7.10 open-drain outputs ------------------------------------------------------

PG = part("U4", "Regulator:Buck", "BUCK", {"1": ("PG", "open_collector", "PG"),
                                          "2": ("GND", "power_in", "GND")})


def test_open_drain_read_by_an_input_without_pullup_is_a_blocker():
    reader = part("U5", "Logic:Gate", "GATE", {"1": ("A", "input", "PG")})
    assert rules([PG, reader]) == [("7.10", "blocker")]


def test_open_drain_read_by_a_gpio_is_a_warning_about_internal_pullups():
    parts = [PG, mcu({"3": ("PA0", "bidirectional", "PG")})]
    assert rules(parts) == [("7.10", "warning")]
    assert "internal pull-up" in evidence(parts)


def test_open_drain_with_pullup_or_load_passes():
    reader = part("U5", "Logic:Gate", "GATE", {"1": ("A", "input", "PG")})
    assert rules([PG, reader, r("R1", "+3V3", "PG")]) == []
    led = part("D1", "Device:LED", "LED", {"1": ("K", "passive", "PG"),
                                           "2": ("A", "passive", "LEDA")})
    assert rules([PG, led, r("R1", "+3V3", "LEDA", "1k")]) == []


# 7.11 crystals ----------------------------------------------------------------


def crystal(n1: str | None = "XIN", n2: str | None = "XOUT",
            case: tuple[str | None, str | None] | None = None) -> NetlistPart:
    if case is None:
        return part("Y1", "Device:Crystal", "16MHz",
                    {"1": ("1", "passive", n1), "2": ("2", "passive", n2)})
    return part("Y1", "Device:Crystal_GND24", "16MHz", {
        "1": ("1", "passive", n1), "2": ("G", "passive", case[0]),
        "3": ("3", "passive", n2), "4": ("G", "passive", case[1])})


LOADS = [c("C1", "XIN", "GND", "18p"), c("C2", "XOUT", "GND", "18pF")]


def test_crystal_with_matched_loads_passes():
    assert rules([crystal(), *LOADS]) == []
    assert rules([crystal(case=("GND", "GND")), *LOADS]) == []


def test_crystal_without_load_caps_is_a_warning():
    assert rules([crystal()]) == [("7.11", "warning")]


def test_crystal_with_one_load_cap_is_a_warning():
    assert rules([crystal(), LOADS[0]]) == [("7.11", "warning")]


def test_crystal_with_unequal_loads_is_a_warning():
    parts = [crystal(), LOADS[0], c("C2", "XOUT", "GND", "33p")]
    assert rules(parts) == [("7.11", "warning")]
    assert "differ" in evidence(parts)


def test_crystal_case_pins():
    assert rules([crystal(case=(None, "GND")), *LOADS]) == [("7.11", "style")]
    assert rules([crystal(case=("+3V3", "GND")), *LOADS]) == [("7.11", "warning")]


def test_test_point_on_a_crystal_net_is_a_warning():
    tp = part("TP1", "Connector:TestPoint", "TP", {"1": ("1", "passive", "XIN")})
    assert rules([crystal(), *LOADS, tp]) == [("7.11", "warning")]


# 7.12 bus pin roles -----------------------------------------------------------


def test_sda_wired_to_scl_is_a_blocker():
    exact = part("U1", "Sensor:Other", "S", {"1": ("SCL", "input", "SDA"),
                                            "2": ("SDA", "bidirectional", "SCL")})
    parts = [exact, sensor(), r("R1", "+3V3", "SDA"), r("R2", "+3V3", "SCL")]
    assert ("7.12", "blocker") in rules(parts)


def test_swapped_usb_data_lines_are_caught():
    swapped = mcu({"3": ("PA11/USB_DM", "bidirectional", "DP"),
                   "4": ("PA12/USB_DP", "bidirectional", "DM")})
    assert rules([*GOOD_USB, swapped]) == [("7.12", "blocker"), ("7.12", "blocker")]


def test_multiplexed_names_that_agree_pass():
    good = mcu({"3": ("PA11/USB_DM", "bidirectional", "DM"),
                "4": ("PA12/USB_DP", "bidirectional", "DP")})
    assert rules([*GOOD_USB, good]) == []


# Pipeline integration -----------------------------------------------------------


def test_native_spec_adapter_reads_symbol_pin_facts(tmp_path):
    library = tmp_path / "Lib.kicad_sym"
    library.write_text(
        '(kicad_symbol_lib (symbol "Pull" (symbol "Pull_1_1"'
        ' (pin open_collector line (at 0 0 0) (length 1) (name "PG") (number "1"))'
        ' (pin input line (at 0 2 0) (length 1) (name "A") (number "2")))))',
        encoding="utf-8",
    )
    from pcbsmith.native_project import resolve_symbol

    node, _ = resolve_symbol("Lib:Pull", tmp_path)
    spec = NativeProjectSpec.model_construct(parts=(
        ProjectPart.model_construct(reference="U1", symbol="Lib:Pull", value="X",
                                    mpn="none", role="test", footprint="",
                                    populated=True,
                                    pins={"1": "PG", "2": "PG"}),
    ), net_voltages={})
    findings = netlist_rule_findings(spec, {"Lib:Pull": node})
    assert [(f.rule, f.severity) for f in findings] == [("7.10", "blocker")]


@pytest.mark.parametrize("value", ["5.1k", "5k1", "5100", "5.1kΩ"])
def test_rd_value_spellings_are_read_exactly(value):
    assert rules([usb({}), r("R1", "CC1", "GND", value), r("R2", "CC2", "GND", value)]) == []


# Batch 2: 7.13-7.20 -------------------------------------------------------------


def cap(ref: str, a: str | None, b: str | None, value: str, mpn: str = "", role: str = "",
        symbol: str = "Device:C") -> NetlistPart:
    return NetlistPart(ref, symbol, value, True,
                       (NetlistPin("1", "", "passive", a), NetlistPin("2", "", "passive", b)),
                       role=role, mpn=mpn)


def ic(ref: str, pins: dict[str, tuple[str, str, str | None]], *, symbol: str = "MCU:Generic",
       limits: dict[str, float] | None = None) -> NetlistPart:
    return NetlistPart(ref, symbol, ref, True,
                       tuple(NetlistPin(n, *spec) for n, spec in pins.items()),
                       limits=tuple(sorted((limits or {}).items())), limits_source="test card")


def rules_v(parts: list[NetlistPart], volts: dict[str, float] | None = None
            ) -> list[tuple[str, str]]:
    return [(f.rule, f.severity) for f in check_netlist_rules(parts, volts)]


@pytest.mark.parametrize(("value", "mpn", "net", "expected"), [
    ("100n 50V", "CC1206KRX7R9BB104", "+5V", []),
    ("100n 6.3V", "", "+5V", [("7.13", "warning")]),            # 1.26x, under 1.5x
    ("10u 10V", "X5R", "+5V", []),                              # exactly 2x
    ("10u 16V", "electrolytic", "+12V", [("7.13", "warning")]),  # 1.33x
    ("10u 6.3V", "X5R", "+12V", [("7.13", "blocker")]),          # below the rail
    ("10u 25V", "electrolytic", "+12V", []),                     # 2.08x
])
def test_capacitor_rating_against_rail(value, mpn, net, expected):
    assert rules_v([cap("C1", net, "GND", value, mpn)]) == expected


def test_class2_ceramic_between_15_and_2x_is_a_warning():
    assert rules_v([cap("C1", "+5V", "GND", "10u 8V", "X5R")]) == [("7.13", "warning")]
    assert rules_v([cap("C1", "+5V", "GND", "10u 8V", "electrolytic")]) == [("7.13", "style")]


def test_reversed_polarised_capacitor_is_a_blocker():
    reversed_cp = cap("C1", "GND", "+5V", "47u 16V", symbol="Device:C_Polarized")
    assert rules_v([reversed_cp]) == [("7.13", "blocker")]


def test_declared_and_propagated_voltages():
    fuse = NetlistPart("F1", "Device:Polyfuse", "500mA", True,
                       (NetlistPin("1", "", "passive", "VBUS"),
                        NetlistPin("2", "", "passive", "VBUSF")))
    parts = [fuse, cap("C1", "VBUSF", "GND", "10u 6.3V", "X5R")]
    assert rules_v(parts) == []                      # VBUS voltage unknown: no judgement
    assert rules_v(parts, {"VBUS": 5.0}) == [("7.13", "warning")]  # 5 V through F1


def test_class2_timing_or_crystal_capacitor_is_a_warning():
    assert rules_v([cap("C1", "T", "GND", "10n 50V", "X7R", role="timing capacitor")]) == [
        ("7.14", "warning")]
    assert rules_v([cap("C1", "T", "GND", "10n 50V", "C0G", role="timing capacitor")]) == []
    loads = [cap("C1", "XIN", "GND", "18p 50V", "X7R"), cap("C2", "XOUT", "GND", "18p", "C0G")]
    assert rules_v([crystal(), *loads]) == [("7.14", "warning")]


def test_ic_supply_without_capacitor_is_a_warning():
    u1 = ic("U1", {"1": ("VDD", "power_in", "+3V3"), "2": ("GND", "power_in", "GND")})
    assert rules_v([u1]) == [("7.15", "warning")]
    assert rules_v([u1, cap("C1", "+3V3", "GND", "100n 16V")]) == []
    two = ic("U1", {"1": ("VDD", "power_in", "+3V3"), "3": ("VDDA", "power_in", "+3V3"),
                    "2": ("GND", "power_in", "GND")})
    assert rules_v([two, cap("C1", "+3V3", "GND", "100n 16V")]) == [("7.15", "style")]


def test_regulator_output_without_capacitor_is_a_warning():
    ldo = ic("U1", {"1": ("VIN", "power_in", "+5V"), "2": ("GND", "power_in", "GND"),
                    "3": ("VOUT", "power_out", "+3V3")}, symbol="Regulator_Linear:LDO")
    assert rules_v([ldo, cap("C1", "+5V", "GND", "1u 16V")]) == [("7.15", "warning")]


def fet(gate: str) -> NetlistPart:
    return NetlistPart("Q1", "Transistor_FET:Q_NMOS_GDS", "FET", True, (
        NetlistPin("1", "G", "input", gate), NetlistPin("2", "D", "passive", "LOAD"),
        NetlistPin("3", "S", "passive", "GND")))


def test_mcu_driven_gate_needs_a_pull_resistor():
    u1 = mcu({"3": ("PA0", "bidirectional", "DRV")})
    series = [u1, r("R1", "DRV", "GATE", "100"), fet("GATE")]
    assert ("7.16", "warning") in rules_v(series)
    assert ("7.16", "warning") not in rules_v([*series, r("R2", "DRV", "GND", "100k")])
    assert ("7.16", "warning") not in rules_v([u1, fet("DRV"), r("R2", "DRV", "GND", "47k")])


def test_input_reached_only_through_a_capacitor_is_a_warning():
    amp = ic("U1", {"1": ("+", "input", "INP"), "2": ("V+", "power_in", "+5V"),
                    "3": ("V-", "power_in", "GND")}, symbol="Amplifier_Operational:OPA")
    parts = [amp, cap("C1", "SIG", "INP", "1u 16V"), cap("C2", "+5V", "GND", "100n 16V")]
    assert rules_v(parts) == [("7.17", "warning")]
    biased = [*parts, r("R1", "INP", "VMID", "100k"), r("R2", "VMID", "GND", "100k")]
    assert rules_v(biased) == []
    # A resistor to a net that nothing holds gives no level either.
    assert rules_v([*parts, r("R1", "INP", "VMID", "100k")]) == [("7.25", "warning")]


def test_split_ic_grounds_and_multiple_ground_nets():
    u1 = ic("U1", {"1": ("VSS", "power_in", "GND"), "2": ("VSSA", "power_in", "AGND"),
                   "3": ("VDD", "power_in", "+3V3")})
    found = rules_v([u1, cap("C1", "+3V3", "GND", "100n 16V")])
    assert ("7.18", "warning") in found and ("7.18", "style") in found


def test_pullup_above_the_receivers_supply_is_a_warning():
    u1 = ic("U1", {"1": ("VDD", "power_in", "+3V3"), "2": ("GND", "power_in", "GND"),
                   "3": ("IO", "bidirectional", "SIG")})
    caps = [cap("C1", "+3V3", "GND", "100n 16V"), cap("C2", "+5V", "GND", "100n 16V")]
    assert rules_v([u1, *caps, r("R1", "+5V", "SIG", "10k")]) == [("7.19", "warning")]
    assert rules_v([u1, *caps, r("R1", "+3V3", "SIG", "10k")]) == []
    tolerant = ic("U1", {"1": ("VDD", "power_in", "+3V3"), "2": ("GND", "power_in", "GND"),
                         "3": ("IO", "bidirectional", "SIG")}, limits={"io_max_v": 5.5})
    assert rules_v([tolerant, *caps, r("R1", "+5V", "SIG", "10k")]) == []


def test_card_limits_supply_dropout_and_standoff():
    timer = ic("U1", {"1": ("GND", "power_in", "GND"), "8": ("VCC", "power_in", "+3V3")},
               limits={"vcc_min_v": 4.5, "vcc_max_v": 16.0})
    assert rules_v([timer, cap("C1", "+3V3", "GND", "100n 16V")]) == [("7.20", "blocker")]
    ldo = ic("U2", {"1": ("VIN", "power_in", "+3V6"), "2": ("GND", "power_in", "GND"),
                    "3": ("VOUT", "power_out", "+3V3")}, symbol="Regulator_Linear:LDO",
             limits={"vout_v": 3.3, "dropout_v": 0.4})
    caps = [cap("C1", "+3V6", "GND", "1u 16V"), cap("C2", "+3V3", "GND", "1u 16V")]
    assert rules_v([ldo, *caps]) == [("7.20", "blocker")]
    tvs = NetlistPart("D1", "Diode:TVS", "TVS", True, (
        NetlistPin("1", "K", "passive", "+12V"), NetlistPin("2", "A", "passive", "GND")),
        limits=(("vrwm_v", 5.0),), limits_source="test card")
    assert rules_v([tvs]) == [("7.20", "blocker")]


# Cards written 2026-12-14 drive 7.11 sizing, 7.20 and 7.21 -----------------------

NEW_CARDS = ("AP2112K-3.3TRG1", "AMS1117-3.3", "USBLC6-2SC6", "ABM8-16.000MHZ-B2-T",
             "1N5817", "SRP1050WA-330M")


def carded(ref: str, mpn: str, nets: dict[str, str | None]) -> NetlistPart:
    """A part whose pins and limits come from its real component card."""
    card = load_card(mpn)
    types = {"power_in": "power_in", "power_out": "power_out", "gnd": "power_in",
             "enable": "input", "nc": "no_connect"}
    pins = tuple(NetlistPin(p.number, p.name, types.get(p.function, "passive"),
                            nets.get(p.number)) for p in card.pins)
    return NetlistPart(ref, card.symbol, mpn, True, pins, mpn=mpn,
                       limits=tuple(sorted(card.limits.items())),
                       limits_source=f"component card {mpn}")


def heat(parts: list[NetlistPart], volts: dict[str, float] | None = None,
         amps: dict[str, float] | None = None, ambient: float | None = None
         ) -> list[tuple[str, str]]:
    return [(f.rule, f.severity) for f in check_netlist_rules(parts, volts, amps, ambient)
            if f.rule in {"7.11", "7.20", "7.21"}]


@pytest.mark.parametrize("mpn", NEW_CARDS)
def test_new_cards_agree_with_kicad_symbol_and_footprint(mpn):
    if not load_card(mpn).symbol:
        pytest.skip("no symbol")
    try:
        problems = validate_card_against_libraries(load_card(mpn))
    except FileNotFoundError:
        pytest.skip("KiCad libraries not installed")
    assert problems == ()


def ams(vin: str = "+5V", cout: str = "22u 10V tantalum") -> list[NetlistPart]:
    return [carded("U1", "AMS1117-3.3", {"1": "GND", "2": "+3V3", "3": vin}),
            cap("C1", vin, "GND", "10u 25V"), cap("C2", "+3V3", "GND", cout)]


def test_ams1117_dropout_needs_4v6_at_its_input():
    assert heat(ams()) == []
    assert heat(ams("+4V")) == [("7.20", "blocker")]


def test_ams1117_output_capacitor_minimum():
    assert heat(ams(cout="10u 10V")) == [("7.20", "warning")]


def test_ams1117_heat_from_declared_load():
    assert heat(ams(), amps={"+3V3": 0.2}) == []                       # 0.34 W -> 71 C
    assert heat(ams(), amps={"+3V3": 0.5}) == [("7.21", "warning")]    # 0.85 W -> 117 C
    assert heat(ams("+12V"), amps={"+3V3": 0.3}) == [("7.21", "blocker")]  # 2.6 W
    assert heat(ams(), amps={"+3V3": 1.2}) == [("7.21", "blocker"), ("7.21", "blocker")]


def test_ap2112_limits():
    def ap(vin: str) -> list[NetlistPart]:
        return [carded("U1", "AP2112K-3.3TRG1",
                       {"1": vin, "2": "GND", "3": vin, "5": "+3V3"}),
                cap("C1", vin, "GND", "1u 25V X7R"), cap("C2", "+3V3", "GND", "1u 10V X7R")]
    assert heat(ap("+5V"), amps={"+3V3": 0.2}) == []                   # 0.34 W -> 103 C
    assert heat(ap("+12V")) == [("7.20", "blocker")]                   # above 6.0 V
    assert heat(ap("+5V"), amps={"+3V3": 0.7}) == [("7.21", "blocker"), ("7.21", "blocker")]
    assert heat(ap("+5V"), amps={"+3V3": 0.2}, ambient=85) == [("7.21", "warning")]  # 148 C


def test_usblc6_standoff_against_vbus():
    assert heat([carded("U2", "USBLC6-2SC6", {"2": "GND", "5": "+5V"})]) == []
    assert heat([carded("U2", "USBLC6-2SC6", {"2": "GND", "5": "+12V"})]) == [
        ("7.20", "blocker")]


def test_abm8_load_capacitors_sized_from_its_18pf_load():
    def xtal(c: str) -> list[NetlistPart]:
        return [carded("Y1", "ABM8-16.000MHZ-B2-T", {"1": "XIN", "2": "GND", "3": "XOUT",
                                                     "4": "GND"}),
                cap("C1", "XIN", "GND", c), cap("C2", "XOUT", "GND", c)]
    assert heat(xtal("27p C0G")) == []
    assert heat(xtal("22p C0G")) == [("7.11", "warning")]   # gives C_L ~ 12-16 pF
    assert heat(xtal("39p C0G")) == [("7.11", "warning")]


# 7.22 buck magnetics, 7.23 rail budget, card I/O margins ---------------------------


def lm2596(vin: str = "+12V") -> NetlistPart:
    card = load_card("LM2596S-ADJ")
    return NetlistPart("U1", card.symbol, "LM2596S-ADJ", True, (
        NetlistPin("1", "VIN", "power_in", vin), NetlistPin("2", "OUT", "output", "SW"),
        NetlistPin("3", "GND", "power_in", "GND"), NetlistPin("4", "FB", "input", "FB"),
        NetlistPin("5", "~{ON}/OFF", "input", "GND")),
        mpn="LM2596S-ADJ", limits=tuple(sorted(card.limits.items())),
        limits_source="component card LM2596S-ADJ")


def coil(isat: float = 3.5, irms: float = 3.0) -> NetlistPart:
    return NetlistPart("L1", "Device:L", "33u", True, (
        NetlistPin("1", "1", "passive", "SW"), NetlistPin("2", "2", "passive", "+5V")),
        limits=(("inductance_h", 33e-6), ("inductance_tolerance", 0.2), ("irms_a", irms),
                ("isat_a", isat)), limits_source="test card")


def catch(vrrm: float = 40.0, i_f: float = 3.0) -> NetlistPart:
    return NetlistPart("D1", "Diode:SS34", "SS34", True, (
        NetlistPin("1", "K", "passive", "SW"), NetlistPin("2", "A", "passive", "GND")),
        limits=(("if_avg_a", i_f), ("vf_v", 0.5), ("vrrm_v", vrrm)), limits_source="test card")


def buck(**kw: NetlistPart) -> list[NetlistPart]:
    parts = {"u": lm2596(), "l": coil(), "d": catch()} | kw
    return [*parts.values(), cap("C1", "+12V", "GND", "100u 35V electrolytic"),
            cap("C2", "+5V", "GND", "220u 16V electrolytic")]


def mag(parts: list[NetlistPart], amps: dict[str, float] | None = None
        ) -> list[tuple[str, str]]:
    return [(f.rule, f.severity) for f in check_netlist_rules(parts, None, amps)
            if f.rule == "7.22"]


def test_buck_with_rated_parts_passes():
    # D = 0.5, ripple 0.69 A p-p with L -20 %, I_peak 2.35 A at a declared 2 A load
    assert mag(buck(), {"+5V": 2.0}) == []


def test_buck_inductor_that_saturates_is_a_blocker():
    assert mag(buck(l=coil(isat=2.0)), {"+5V": 2.0}) == [("7.22", "blocker")]


def test_buck_without_declared_load_uses_the_controller_rating():
    # 3 A rated output: I_peak 3.35 A, below the 3.5 A I_sat; ripple 23 % of 3 A
    assert mag(buck()) == []
    assert mag(buck(l=coil(isat=3.2))) == [("7.22", "blocker")]


def test_buck_ripple_far_outside_the_usual_range_is_a_warning():
    assert mag(buck(), {"+5V": 0.5}) == [("7.22", "warning")]


def test_buck_catch_diode_ratings():
    assert mag(buck(d=catch(vrrm=10)), {"+5V": 2.0}) == [("7.22", "blocker")]
    assert mag(buck(d=catch(i_f=1.5)), {"+5V": 2.0}) == [("7.22", "warning")]
    assert mag(buck(d=catch(i_f=0.8)), {"+5V": 2.0}) == [("7.22", "blocker")]


def test_buck_inductor_without_a_card_is_noted():
    bare = NetlistPart("L1", "Device:L", "33u", True, (
        NetlistPin("1", "1", "passive", "SW"), NetlistPin("2", "2", "passive", "+5V")))
    assert mag(buck(l=bare), {"+5V": 2.0}) == [("7.22", "style")]


def budget(parts: list[NetlistPart], amps: dict[str, float] | None = None
           ) -> list[tuple[str, str]]:
    return [(f.rule, f.severity) for f in check_netlist_rules(parts, None, amps)
            if f.rule == "7.23"]


def esp_module() -> NetlistPart:
    card = load_card("ESP32-C3-WROOM-02")
    return NetlistPart("U3", card.symbol, "ESP32", True, (
        NetlistPin("1", "3V3", "power_in", "+3V3"), NetlistPin("9", "GND", "power_in", "GND")),
        mpn="ESP32-C3-WROOM-02", limits=tuple(sorted(card.limits.items())),
        limits_source="component card ESP32-C3-WROOM-02")


def test_rail_budget_counts_the_radio_peak():
    ap = carded("U1", "AP2112K-3.3TRG1", {"1": "+5V", "2": "GND", "3": "+5V", "5": "+3V3"})
    ams_ldo = carded("U1", "AMS1117-3.3", {"1": "GND", "2": "+3V3", "3": "+5V"})
    caps = [cap("C1", "+3V3", "GND", "22u 10V"), cap("C2", "+5V", "GND", "10u 16V")]
    other = ic("U4", {"1": ("VDD", "power_in", "+3V3"), "2": ("GND", "power_in", "GND")},
               limits={"icc_max_a": 0.1})
    second = ic("U5", {"1": ("VDD", "power_in", "+3V3"), "2": ("GND", "power_in", "GND")},
                limits={"icc_max_a": 0.3})
    assert budget([ap, esp_module(), *caps]) == []               # 345 mA peak, 1.74x margin
    assert budget([ap, esp_module(), other, *caps]) == [("7.23", "style")]   # 445 mA
    assert budget([ap, esp_module(), second, *caps]) == [("7.23", "blocker")]  # 645 mA
    assert budget([ams_ldo, esp_module(), other, *caps]) == []   # 1 A regulator
    assert budget([ap, esp_module(), *caps], {"+3V3": 0.1}) == [("7.23", "warning")]


def test_card_io_margin_replaces_the_default():
    timer = ic("U1", {"1": ("GND", "power_in", "GND"), "8": ("VCC", "power_in", "+5V"),
                      "4": ("~{RST}", "input", "RST")}, limits={"io_over_supply_v": 0.0})
    caps = [cap("C1", "+5V", "GND", "100n 16V"), cap("C2", "+5V2", "GND", "100n 16V")]
    pull = r("R1", "+5V2", "RST", "10k")          # 5.2 V: within the 0.3 V default...
    assert ("7.19", "warning") in rules_v([timer, *caps, pull])  # ...but NE555 allows 0 V


def test_buck_with_real_cards():
    inductor = carded("L1", "SRP1050WA-330M", {"1": "SW", "2": "+5V"})
    diode = carded("D1", "1N5817", {"1": "SW", "2": "GND"})
    # SRP1050WA-330M (I_sat 7.6 A) carries any of these. With V_F 0.45 V and
    # V_sat 1.5 V, D = 0.498 and the ripple is 0.69 A p-p (L -20 %).
    # 2 A: the 1 A 1N5817 averages 1.005 A, a blocker.
    assert mag(buck(l=inductor, d=diode), {"+5V": 2.0}) == [("7.22", "blocker")]
    # 1.8 A: average 0.90 A is inside its rating, but not the full load at start-up.
    assert mag(buck(l=inductor, d=diode), {"+5V": 1.8}) == [("7.22", "warning")]
    # 24 V input: the 20 V diode would break down (blocker) at any load.
    assert ("7.22", "blocker") in mag(buck(u=lm2596("+24V"), l=inductor, d=diode),
                                      {"+5V": 1.8})
