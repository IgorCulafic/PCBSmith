"""Rules 7.24-7.32 and 7.4 in the native path: each passes a good circuit and fires on the error."""

from __future__ import annotations

import pytest
from tests.unit.test_netlist_rules import part

from pcbsmith.components import find_card
from pcbsmith.netlist_rules import NetlistPart, NetlistPin, check_netlist_rules
from pcbsmith.netlist_topology_rules import TOPOLOGY_RULES

VOLTS = {"+5V": 5.0, "+3V3": 3.3, "+12V": 12.0}


def found(*parts: NetlistPart, volts: dict[str, float] | None = None) -> set[tuple[str, str]]:
    return {(f.rule, f.severity) for f in check_netlist_rules(parts, VOLTS | (volts or {}))
            if f.rule in TOPOLOGY_RULES}


def two(ref: str, symbol: str, value: str, a: str | None, b: str | None, *,
        names: tuple[str, str] = ("", ""), footprint: str = "", description: str = "",
        role: str = "", limits: dict[str, float] | None = None) -> NetlistPart:
    return NetlistPart(
        ref, symbol, value, True,
        (NetlistPin("1", names[0], "passive", a), NetlistPin("2", names[1], "passive", b)),
        role=role, footprint=footprint, description=description,
        limits=tuple((limits or {}).items()))


def res(ref: str, a: str, b: str, value: str = "10k", size: str = "0603") -> NetlistPart:
    return two(ref, "Device:R", value, a, b, footprint=f"Resistor_SMD:R_{size}_1608Metric")


def led(anode: str, cathode: str = "GND") -> NetlistPart:
    return two("D1", "Device:LED", "red", cathode, anode, names=("K", "A"))


def diode(cathode: str, anode: str, symbol: str = "Diode:1N4148W", text: str = "") -> NetlistPart:
    return two("D2", symbol, "d", cathode, anode, names=("K", "A"), description=text)


def chip(ref: str = "U1", *, vdd: str | None = "+5V", gnd: str | None = "GND",
         **pins: tuple[str, str, str | None]) -> NetlistPart:
    return part(ref, "Logic:Chip", "chip", {
        "90": ("VDD", "power_in", vdd), "91": ("GND", "power_in", gnd), **pins})


def transistor(kind: str, first: str | None, second: str | None, third: str | None) -> NetlistPart:
    """BJT as B, E, C and FET as G, S, D, in SOT-23 pin order."""
    fet = kind in {"N-Channel MOSFET", "P-Channel MOSFET"}
    names = "GSD" if fet else "BEC"
    return NetlistPart("Q1", f"Transistor_{'FET' if fet else 'BJT'}:X", "X", True, tuple(
        NetlistPin(str(i), n, "input" if i == 1 else "passive", net)
        for i, (n, net) in enumerate(zip(names, (first, second, third), strict=True), 1)),
        description=kind)


OUT = ("OUT", "output", "OUT")


# 7.24 -----------------------------------------------------------------------------

def test_supply_pins():
    assert found(chip()) == set()
    assert found(chip(vdd="GND", gnd="+5V")) == {("7.24", "blocker")}
    assert found(chip(gnd=None)) == {("7.24", "blocker")}
    assert found(chip(vdd=None)) == {("7.24", "blocker")}
    twin = chip(**{"92": ("GND", "passive", None)})
    assert found(twin) == {("7.24", "warning")}
    assert found(chip(gnd="LIFTED")) == {("7.24", "warning")}


def test_negative_supply_pin_may_sit_on_ground():
    assert found(chip(**{"4": ("V-", "power_in", "GND")})) == set()


def test_kicad_subscript_names_are_read(tmp_path):
    from pcbsmith.netlist_rules import PartIntent, parts_from_pin_facts

    parts = parts_from_pin_facts(
        [PartIntent("U1", "L:S", "x", True, {"1": "GND", "2": "+5V"})],
        {("L:S", "1"): ("V_{SS}", "power_in"), ("L:S", "2"): ("V_{DD}", "power_in")})
    assert [p.name for p in parts[0].pins] == ["VSS", "VDD"]
    assert found(*parts) == set()


# 7.25 -----------------------------------------------------------------------------

def test_open_inputs():
    enable = ("EN", "input", "EN")
    assert found(chip(**{"1": enable}), res("R1", "+5V", "EN")) == set()
    assert found(chip(**{"1": ("EN", "input", None)})) == {("7.25", "warning")}
    assert found(chip(**{"1": enable})) == {("7.25", "warning")}
    header = part("J1", "Connector_Generic:Conn_01x01", "j", {"1": ("Pin_1", "passive", "EN")})
    assert found(chip(**{"1": enable}), header) == {("7.25", "warning")}
    # A data line from another board is only worth a remark.
    assert found(chip(**{"1": ("SER", "input", "EN")}), header) == {("7.25", "style")}


def test_card_can_say_an_input_may_stay_open():
    open_input = chip(**{"1": ("EN", "input", None)})
    allowed = NetlistPart(open_input.reference, open_input.symbol, "x", True, open_input.pins,
                          optional_pins=frozenset({"1"}))
    assert found(allowed) == set()


def test_amplifier_without_its_feedback_resistor():
    amp = chip(**{"1": ("-", "input", "INN"), "2": OUT})
    gain = [res("R1", "INN", "GAIN"), two("C1", "Device:C", "10u 16V", "GAIN", "GND")]
    assert found(amp, *gain, res("R2", "OUT", "INN")) == set()
    assert found(amp, *gain) == {("7.25", "warning")}


# 7.26 -----------------------------------------------------------------------------

def test_outputs_do_not_fight():
    a = chip(**{"1": OUT})
    assert found(a, chip("U2", **{"1": ("B", "output", "OTHER")})) == set()
    assert found(a, chip("U2", **{"1": ("B", "output", "OUT")})) == {("7.26", "blocker")}
    assert found(chip(**{"1": ("OUT", "output", "+5V")})) >= {("7.26", "blocker")}
    assert found(chip(**{"1": ("OUT", "output", "GND")})) >= {("7.26", "blocker")}


def test_tri_state_outputs_may_share_a_bus_only_when_enabled_in_turn():
    def buffer(ref: str, enable: str) -> NetlistPart:
        return chip(ref, **{"1": ("Y", "tri_state", "BUS"), "2": ("~{OE}", "input", enable)})

    mcu = chip("U9", **{"1": ("A", "output", "CS1"), "2": ("B", "output", "CS2")})
    assert found(buffer("U1", "CS1"), buffer("U2", "CS2"), mcu) == set()
    assert found(buffer("U1", "CS1"), buffer("U2", "CS1"), mcu) == {("7.26", "blocker")}
    assert found(buffer("U1", "GND"), buffer("U2", "CS2"), mcu) == set()


def regulator(vin: str, vout: str, name: str = "AMS1117-3.3", ref: str = "U1") -> NetlistPart:
    return part(ref, f"Regulator_Linear:{name}", name, {
        "1": ("GND", "power_in", "GND"), "2": ("VO", "power_out", vout),
        "3": ("VI", "power_in", vin)})


def test_regulator_wiring():
    assert found(regulator("+5V", "+3V3")) == set()
    assert found(regulator("+3V3", "+5V")) == {("7.26", "blocker")}
    assert found(regulator("+12V", "+5V")) == {("7.26", "blocker")}  # a 3.3 V part
    assert found(regulator("+5V", "+5V")) == {("7.26", "blocker")}
    assert found(regulator("+5V", "+3V3"), regulator("+5V", "+3V3", ref="U2")) == {
        ("7.26", "blocker")}


@pytest.mark.parametrize("name", ["LM317_TO-263", "LM317_SOT-223", "TLV1117-33", "XC6206PxxxMR"])
def test_package_numbers_are_not_voltages(name):
    assert found(regulator("+5V", "+3V3", name)) == set()


def test_link_between_two_supplies_and_open_collector_on_a_supply():
    assert found(res("R1", "+5V", "+3V3", "0")) == {("7.26", "blocker")}
    drain = chip(**{"1": ("OC", "open_collector", "+5V")})
    assert found(drain) == {("7.26", "blocker")}


def test_control_pin_tied_to_its_dead_state():
    assert found(chip(**{"1": ("~{OE}", "input", "GND")})) == set()
    assert found(chip(**{"1": ("~{OE}", "input", "+5V")})) == {("7.26", "warning")}
    assert found(chip(**{"1": ("~{RESET}", "input", "GND")})) == {("7.26", "warning")}


# 7.27 -----------------------------------------------------------------------------

def test_led_current():
    assert found(res("R1", "+5V", "A", "1k"), led("A")) == set()
    assert found(res("R1", "+5V", "A", "47"), led("A")) >= {("7.27", "warning")}
    assert found(led("+5V")) == {("7.27", "blocker")}
    assert found(res("R1", "+5V", "K", "1k"), two(
        "D1", "Device:LED", "red", "K", "GND", names=("K", "A"))) == {("7.27", "blocker")}


def test_led_on_an_output_pin():
    driver = chip(**{"1": OUT})
    assert found(driver, res("R1", "OUT", "A", "1k"), led("A")) == set()
    assert ("7.27", "blocker") in found(driver, led("OUT"))


def test_multiplexed_leds_are_not_called_reversed():
    mcu = chip(**{"1": ("A", "output", "ROW"), "2": ("B", "output", "COL")})
    assert found(mcu, res("R1", "ROW", "A", "1k"), led("A", "COL")) == set()


def test_diode_shorting_a_supply_and_clamp_direction():
    assert found(diode("+5V", "GND")) == set()
    assert found(diode("GND", "+5V")) == {("7.27", "blocker")}
    zener = ("Device:D_Zener", "Zener diode")
    assert found(diode("+5V", "GND", *zener)) == set()
    assert found(diode("GND", "+5V", *zener)) == {("7.27", "blocker")}


def test_surge_clamp_stand_off():
    def clamp(volts: str) -> NetlistPart:
        return two("D1", "Diode:SMAJ", "x", "+12V", "GND", names=("A1", "A2"),
                   description=f"400W unidirectional Transient Voltage Suppressor, {volts}Vr")

    assert found(clamp("15.0")) == set()
    assert found(clamp("5.0")) == {("7.27", "blocker")}


def test_resistor_heat():
    assert found(res("R1", "+12V", "GND", "10k")) == set()
    assert found(res("R1", "+12V", "GND", "1k")) == {("7.27", "warning")}  # 0.144 W in 0603
    assert found(res("R1", "+12V", "GND", "1k", "1206")) == set()
    assert found(res("R1", "+12V", "GND", "100")) == {("7.27", "blocker")}


# 7.28 -----------------------------------------------------------------------------

RELAY = two("K1", "Relay:G5LE-1", "relay", "+5V", "LOW")
LOW_SIDE = transistor("N-Channel MOSFET", "GATE", "GND", "LOW")


def test_coil_needs_a_clamp():
    assert ("7.28", "blocker") not in found(RELAY, LOW_SIDE, diode("+5V", "LOW"))
    assert ("7.28", "blocker") in found(RELAY, LOW_SIDE)
    assert ("7.27", "blocker") in found(RELAY, LOW_SIDE, diode("LOW", "+5V"))


def buck_stage(*more: NetlistPart, limits: dict[str, float]) -> set[tuple[str, str]]:
    ic = part("U1", "Regulator_Switching:X-ADJ", "x", {
        "1": ("VIN", "power_in", "+12V"), "2": ("OUT", "output", "SW"),
        "3": ("GND", "power_in", "GND")})
    ic = NetlistPart("U1", ic.symbol, "x", True, ic.pins, limits=tuple(limits.items()))
    return found(ic, two("L1", "Device:L", "33uH", "SW", "+5V"), *more)


def test_buck_catch_diode():
    single_switch = {"vsat_v": 1.5}
    assert buck_stage(diode("SW", "GND"), limits=single_switch) == set()
    assert ("7.28", "blocker") in buck_stage(limits=single_switch)
    assert ("7.28", "blocker") in buck_stage(diode("GND", "SW"), limits=single_switch)
    assert buck_stage(limits={}) == set()  # perhaps synchronous: reported as unknown


# 7.29 -----------------------------------------------------------------------------

def test_bipolar_transistor():
    drive = chip(**{"1": OUT})
    load = res("R9", "+5V", "C", "1k")
    good = [drive, load, res("R1", "OUT", "B", "4.7k")]
    assert found(*good, transistor("NPN", "B", "GND", "C")) == set()
    assert ("7.29", "blocker") in found(*good, transistor("NPN", "B", "C", "GND"))
    assert ("7.29", "blocker") in found(drive, load, transistor("NPN", "OUT", "GND", "C"))
    assert found(drive, load, transistor("Digital NPN Transistor", "OUT", "GND", "C")) == set()
    assert ("7.29", "warning") in found(*good, transistor("NPN", "GND", "B", "C"))
    assert ("7.29", "blocker") in found(*good, transistor("NPN", "B", None, "C"))


def test_mosfet_orientation():
    gate = [chip(**{"1": OUT}), res("R1", "OUT", "GATE", "100"), res("R2", "GATE", "GND")]
    load = res("R9", "+12V", "D", "10k")
    assert found(*gate, load, transistor("N-Channel MOSFET", "GATE", "GND", "D")) == set()
    assert ("7.29", "blocker") in found(
        *gate, load, transistor("N-Channel MOSFET", "GATE", "D", "GND"))
    pull = [chip(**{"1": ("OC", "open_collector", "GATE")}), res("R2", "GATE", "+5V")]
    sink = res("R9", "OUTP", "GND", "10k")
    assert found(*pull, sink, transistor("P-Channel MOSFET", "GATE", "+5V", "OUTP")) == set()
    assert ("7.29", "blocker") in found(
        *pull, sink, transistor("P-Channel MOSFET", "GATE", "OUTP", "+5V"))
    assert ("7.29", "blocker") in found(
        *pull, sink, transistor("N-Channel MOSFET", "GATE", "+5V", "OUTP"))


def test_reverse_polarity_mosfet():
    jack = part("J1", "Connector_Generic:Conn_01x02", "in", {
        "1": ("Pin_1", "passive", "VIN"), "2": ("Pin_2", "passive", "GND")})
    hold = res("R1", "GATE", "GND", "100k")
    load = chip(vdd="VSYS")
    assert found(jack, hold, load, transistor("P-Channel MOSFET", "GATE", "VSYS", "VIN")) == set()
    assert ("7.29", "blocker") in found(
        jack, hold, load, transistor("P-Channel MOSFET", "GATE", "VIN", "VSYS"))


def test_level_shifter_faces_the_low_side():
    pulls = [res("R1", "SDA_L", "+3V3"), res("R2", "SDA_H", "+5V")]

    def shift(gate: str, source: str, drain: str) -> set[tuple[str, str]]:
        return found(*pulls, transistor("N-Channel MOSFET", gate, source, drain))

    assert shift("+3V3", "SDA_L", "SDA_H") == set()
    assert shift("+3V3", "SDA_H", "SDA_L") == {("7.29", "blocker")}
    assert shift("+5V", "SDA_L", "SDA_H") == {("7.29", "blocker")}


# 7.30-7.32 ------------------------------------------------------------------------

@pytest.mark.parametrize(("upper", "vref", "expected"), [
    ("3.09k", 1.23, set()),
    ("6.2k", 1.23, {("7.30", "blocker")}),
    ("2.8k", 1.23, {("7.30", "warning")}),
    ("3.09k", None, set()),
    ("100k", None, {("7.30", "warning")}),
])
def test_feedback_divider(upper, vref, expected):
    pins = (NetlistPin("1", "VIN", "power_in", "+12V"), NetlistPin("2", "GND", "power_in", "GND"),
            NetlistPin("3", "VOUT", "power_out", "+5V"), NetlistPin("4", "FB", "input", "FB"))
    ic = NetlistPart("U1", "Regulator_Linear:X", "x", True, pins,
                     limits=(("vref_v", vref),) if vref else ())
    assert found(ic, res("R1", "+5V", "FB", upper), res("R2", "FB", "GND", "1k")) == expected


def test_transmitters_face_receivers():
    a = chip(vdd="+3V3", **{"1": ("TXD", "output", "LINE")})
    assert found(a, chip("U2", vdd="+3V3", **{"1": ("RXD0/GPIO1", "bidirectional", "LINE")})
                 ) == set()
    assert found(a, chip("U2", vdd="+3V3", **{"1": ("TXD0/GPIO0", "bidirectional", "LINE")})
                 ) == {("7.31", "warning")}
    # A CAN transceiver's TXD is an input: it belongs on the controller's TXD.
    assert found(a, chip("U2", vdd="+3V3", **{"1": ("TXD", "input", "LINE")})) == set()


def test_battery_polarity():
    def cell(plus: str, minus: str) -> NetlistPart:
        return two("BT1", "Device:Battery_Cell", "cell", plus, minus, names=("+", "-"))

    assert found(cell("+3V3", "GND")) == set()
    assert found(cell("GND", "+3V3")) == {("7.32", "blocker")}


# Fixes found by the review and the blind fault set ------------------------------------

def only(rule: str, *parts: NetlistPart) -> set[str]:
    return {f.severity for f in check_netlist_rules(parts, VOLTS) if f.rule == rule}


def test_net_named_for_one_line_of_a_pair_does_not_reach_the_other():
    sda = ("SDA", "bidirectional", "I2C_SDA_3V3")
    assert only("7.12", chip(**{"1": sda})) == set()
    assert only("7.12", chip(**{"1": ("SCL", "input", "I2C_SDA_3V3")})) == {"warning"}
    assert only("7.12", chip(**{"1": ("SO", "output", "MOSI")})) == {"warning"}


def test_polarised_capacitor_with_its_plus_on_ground():
    def bulk(plus: str, minus: str) -> NetlistPart:
        return two("C1", "Device:C_Polarized", "47uF 25V", plus, minus)

    assert only("7.13", bulk("UNKNOWN", "GND")) == set()
    assert only("7.13", bulk("GND", "UNKNOWN")) == {"blocker"}
    assert only("7.13", bulk("GND", "VEE")) == set()


@pytest.mark.parametrize(("role", "warned"), [
    ("MCU decoupling", False), ("supply filter", False), ("battery sense filter", False),
    ("audio coupling", True), ("low-pass filter", True), ("timing", True),
])
def test_which_capacitors_need_a_stable_dielectric(role, warned):
    one = two("C1", "Device:C", "100n 25V X7R", "A", "GND", role=role)
    assert only("7.14", one) == ({"warning"} if warned else set())


@pytest.mark.parametrize(("gate_parts", "severity"), [
    ([], {"blocker"}),
    ([res("R1", "GATE", "GND")], set()),
    ([part("J1", "Connector_Generic:Conn_01x01", "j", {"1": ("Pin_1", "passive", "GATE")})],
     {"warning"}),
    ([chip(**{"1": ("IO", "bidirectional", "GATE")})], {"warning"}),
    ([chip(**{"1": ("IO", "bidirectional", "GATE")}), res("R1", "GATE", "+5V")], {"warning"}),
])
def test_gate_is_held_off(gate_parts, severity):
    gate = "GATE" if gate_parts else None
    fet = transistor("N-Channel MOSFET", gate, "GND", "D")
    assert only("7.16", fet, *gate_parts) == severity


def test_unreadable_values_are_reported_as_missing_not_passed():
    coverage: dict[str, dict[str, object]] = {}
    check_netlist_rules([
        chip(**{"1": ("SDA", "bidirectional", "SDA"), "2": ("SCL", "input", "SCL")}),
        res("R1", "SDA", "+5V", "see BOM"), res("R2", "SCL", "+5V", "4.7k"),
    ], VOLTS, coverage=coverage)
    assert "SDA: pull-up value unreadable" in coverage["7.9"]["missing"]


# Component cards -----------------------------------------------------------------------

def test_reel_codes_use_the_same_card_and_other_packages_lose_thermal_limits():
    card = find_card("SN74HC595PWR", "74xx:74HC595")
    assert (card.mpn, dict(card.limits)["vcc_max_v"]) == ("SN74HC595PWR", 6.0)
    assert "theta_ja_c_per_w" not in find_card("NE555DR", "Timer:NE555D").limits
    with pytest.raises(Exception, match="No component card"):
        find_card("NE555DR", "Timer:NE555P")
