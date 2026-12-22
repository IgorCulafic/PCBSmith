"""Correct circuits that used to be stopped, each beside the fault the rule must still find.

The circuits come from the second blind test, reduced to the parts that matter
(docs/implementation/blind-test-2-2026-12-22.md).
"""

from __future__ import annotations

import sys
from dataclasses import replace
from pathlib import Path

import pytest
from tests.unit.test_netlist_rules import part
from tests.unit.test_netlist_topology_rules import chip, led, res, transistor, two
from tests.unit.test_real_mistake_rules import cap, found

from pcbsmith.circuit.models import ReviewFinding
from pcbsmith.netlist_rules import (
    NetlistPart,
    NetlistPin,
    Severity,
    _finding,
    check_netlist_rules,
)

ROOT = Path(__file__).resolve().parents[2]


def usb_c(**nets: str | None) -> NetlistPart:
    pins = {"A5": "CC1", "B5": "CC2", "A6": "D+", "B6": "D+", "A7": "D-", "B7": "D-"}
    return part("J1", "Connector:USB_C_Receptacle", "usb", {
        n: (name, "bidirectional", nets.get(n)) for n, name in pins.items()})


def test_usb_c_resistor_made_of_two_with_a_tap():
    socket = usb_c(A5="CC1", B5="CC2", A6="P", B6="P", A7="M", B7="M")
    other = res("R9", "CC2", "GND", "5.1k")
    tapped = [res("R1", "CC1", "TAP", "4.7k"), res("R2", "TAP", "GND", "330")]
    assert found(socket, other, *tapped, only="7.8") == set()
    wrong = [res("R1", "CC1", "TAP", "4.7k"), res("R2", "TAP", "GND", "33k")]
    assert found(socket, other, *wrong, only="7.8") == {("7.8", "blocker")}


def test_usb_c_sides_on_two_hub_ports():
    pulls = [res("R1", "CC1", "GND", "5.1k"), res("R2", "CC2", "GND", "5.1k")]
    hub = chip(**{"1": ("D1+", "bidirectional", "P1"), "2": ("D2+", "bidirectional", "P2"),
                  "3": ("D1-", "bidirectional", "M")})
    both = usb_c(A5="CC1", B5="CC2", A6="P1", B6="P2", A7="M", B7="M")
    assert found(both, hub, *pulls, only="7.8") == set()
    one = usb_c(A5="CC1", B5="CC2", A6="P1", B6=None, A7="M", B7="M")
    assert found(one, hub, *pulls, only="7.8") == {("7.8", "blocker")}


@pytest.mark.parametrize(("select", "kind", "alarm"), [
    ("CS_IMU", "input", False),  # driven select: the part is on SPI
    ("+3V3", "input", True),  # select tied high: the part is on I2C
    ("CS_ROM", "output", True),  # a processor's memory select says nothing
])
def test_sensor_on_spi_keeps_its_i2c_pin_names(select, kind, alarm):
    sensor = chip(**{"1": ("SCL", "input", "CLK"), "2": ("CS", kind, select)})
    master = chip("U2", **{"1": ("GP10", "bidirectional", "CLK")})
    assert bool(found(sensor, master, only="7.9")) == alarm


def test_processor_with_both_buses_still_needs_pull_ups():
    processor = chip(**{"1": ("SCL", "bidirectional", "CLK"), "2": ("SCK", "bidirectional", "A"),
                        "3": ("SS", "bidirectional", "B")})
    memory = chip("U2", **{"1": ("SCL", "input", "CLK")})
    assert found(processor, memory, only="7.9") == {("7.9", "blocker")}


def test_bus_name_on_a_spare_pin():
    spare = chip(**{"1": ("PB13", "bidirectional", "SCL2")})
    assert found(spare, only="7.9") == set()
    used = chip("U2", **{"1": ("SCL", "input", "SCL2")})
    assert found(spare, used, only="7.9") == {("7.9", "blocker")}


def test_open_drain_read_through_a_diode():
    alert = chip(**{"1": ("ALERT", "open_collector", "A")})
    diode = two("D1", "Diode:BAT54", "d", "A", "B")
    assert found(alert, diode, res("R1", "B", "+3V3"), only="7.10") == set()
    assert found(alert, diode, only="7.10") == {("7.10", "blocker")}


def module(**extra: str | None) -> NetlistPart:
    return NetlistPart("U1", "own:Teensy", "x", True, (
        NetlistPin("1", "VIN", "power_in", None, True),
        NetlistPin("2", "GND", "power_in", "GND"),
        NetlistPin("3", "3V3", "power_out", extra.get("out"))))


def test_module_that_feeds_the_board_needs_no_supply():
    assert found(module(out="+3V3"), only="7.24") == set()
    assert found(module(out=None), only="7.24") == {("7.24", "blocker")}


def test_plug_with_another_pin_order_is_a_question():
    def on_ground(symbol: str, name: str) -> NetlistPart:
        return part("J1", symbol, "x", {"1": (name, "passive", "GND")})

    assert found(on_ground("Connector:Rack_Power", "+12V"), only="7.24") == {("7.24", "warning")}
    assert found(on_ground("Connector:USB_B", "VBUS"), only="7.24") == {("7.24", "blocker")}


def test_exposed_pad_and_analog_ground_names():
    fed = {"1": ("EXP", "power_in", "GND"), "2": ("VSS(A)", "power_in", "GND")}
    assert found(chip(**fed), only="7.24") == set()
    assert found(chip(**{"2": ("VSS(A)", "power_in", "+5V")}), only="7.24") == {
        ("7.24", "blocker")}


def flash(ref: str, select: str) -> NetlistPart:
    return chip(ref, **{"1": ("SDO", "output", "MISO"), "2": ("SS_N", "input", select)})


def test_serial_outputs_take_turns_only_with_their_own_selects():
    assert found(flash("U1", "CS0"), flash("U2", "CS1"), only="7.26") == set()
    assert found(flash("U1", "CS0"), flash("U2", "CS0"), only="7.26") == {("7.26", "blocker")}
    assert found(flash("U1", "CS0"), flash("U2", "GND"), only="7.26") == {("7.26", "blocker")}


def test_shared_flag_drawn_as_push_pull():
    flags = [chip(ref, **{"1": ("~{FAULT}", "output", "F")}) for ref in ("U1", "U2")]
    assert found(*flags, res("R1", "F", "+5V"), only="7.26") == {("7.26", "style")}
    assert found(*flags, only="7.26") == {("7.26", "blocker")}
    data = [chip(ref, **{"1": ("Q1", "output", "F")}) for ref in ("U1", "U2")]
    assert found(*data, res("R1", "F", "+5V"), only="7.26") == {("7.26", "blocker")}


def test_power_switch_feeds_a_port_called_vbus():
    port = part("J1", "Connector:USB_A", "usb", {"1": ("VBUS", "passive", "PORT")})
    switch = chip(**{"1": ("OUT1", "output", "PORT"), "2": ("IN", "input", "+5V")})
    assert found(switch, port, only="7.26") == set()
    assert found(chip(**{"1": ("Q1", "output", "PORT")}), port, only="7.26") == {
        ("7.26", "blocker")}
    logic = chip(**{"1": ("Q1", "output", "+5V")})
    assert found(logic, only="7.26") == {("7.26", "blocker")}
    regulator = part("U2", "Regulator_Linear:X", "x", {"1": ("VO", "power_out", "PORT")})
    assert ("7.26", "blocker") in found(switch, port, regulator, only="7.26")


def test_split_gate_outputs_and_a_line_between_two_supplies():
    driver = chip(**{"1": ("OUTH", "output", "H"), "2": ("OUTL", "output", "L")})
    gate = [res("R1", "H", "G", "2"), res("R2", "L", "G", "2")]
    assert found(driver, *gate, only="7.27") == set()
    second = chip("U2", **{"1": ("OUT", "output", "L")})
    first = chip("U1", **{"1": ("OUT", "output", "H")})
    assert ("7.27", "blocker") in found(first, second, *gate, only="7.27")
    adc = chip("U1", **{"1": ("D7", "output", "A")})
    logic = chip("U2", vdd="+3V3", **{"1": ("IO44", "bidirectional", "B")})
    assert found(adc, logic, res("R1", "A", "B", "20"), only="7.27") == set()


def test_led_whose_return_path_is_a_switch():
    drive = chip(**{"1": ("Q", "output", "ON")})
    switch = two("SW1", "Switch:SW_SPST", "x", "S", "GND")
    assert found(drive, led("ON", "K"), res("R1", "K", "S", "1k"), switch, only="7.27") == set()
    assert ("7.27", "blocker") in found(
        led("K", "+5V"), res("R1", "K", "GND", "1k"), only="7.27")


def test_resistor_heat_that_depends_on_what_the_output_is():
    resistor = part("R1", "Device:R", "49R9", {"1": ("~", "passive", "A"),
                                              "2": ("~", "passive", "+3V3")})
    resistor = replace(resistor, footprint="Resistor_SMD:R_0402_1005Metric")
    driven = found(resistor, chip(**{"1": ("TXP", "output", "A")}), only="7.27")
    assert ("7.27", "warning") in driven and ("7.27", "blocker") not in driven
    across = replace(resistor, pins=(resistor.pins[1], NetlistPin("1", "~", "passive", "GND")))
    assert found(across, only="7.27") == {("7.27", "blocker")}


def off(*parts: NetlistPart) -> bool:
    return ("7.26", "warning") in found(*parts, only="7.26")


@pytest.mark.parametrize("name", ["~{E}", "~{1OE}", "~{OE2}", "/OE", "OE#", "CE*", "nEN", "OE_N"])
def test_chip_that_can_never_switch_on(name):
    def mux(net: str) -> NetlistPart:
        return chip(**{"15": (name, "input", net), "1": ("COM", "passive", "A")})

    assert off(mux("+5V"))
    assert not off(mux("GND"))
    assert off(mux("N"), res("R1", "N", "+5V"))
    driver = chip("U2", **{"1": ("PA1", "output", "N")})
    assert not off(mux("N"), res("R1", "N", "+5V"), driver)


@pytest.mark.parametrize(("name", "net"), [("EN", "GND"), ("E", "GND"), ("E", "+5V"),
                                           ("~{RESET}", "+5V"), ("~{SHDN}", "+5V"),
                                           ("~{CS}", "+5V"), ("~{WP}", "+5V")])
def test_unmarked_or_harmless_control_pin_is_no_finding(name, net):
    assert not off(chip(**{"1": (name, "input", net)}))


def test_part_switched_off_on_purpose():
    def buffer(second: str | None, first: str | None = "B") -> NetlistPart:
        return chip(**{"1": ("~{1OE}", "input", "GND"), "19": ("~{2OE}", "input", "+5V"),
                       "2": ("1Y", "tri_state", first), "3": ("2Y", "tri_state", second)})

    assert not off(buffer(None))  # the unused half is parked
    assert off(buffer("C"))
    assert not off(chip(**{"1": ("~{OE}", "input", "+5V"), "2": ("Y", "tri_state", None)}))
    assert not off(chip(**{"3": ("~{CE}", "input", "+5V"), "6": ("VOUT", "power_out", "+5V")}))


def test_a_resistor_has_no_polarity():
    def polar(symbol: str) -> NetlistPart:
        return two("R1", symbol, "5k6", "GND", "+12V", names=("+", "-"))

    assert found(polar("own:R"), only="7.32") == set()
    assert found(polar("Device:Battery"), only="7.32") == {("7.32", "blocker")}


@pytest.mark.parametrize("name", ["LODRV1", "HO", "OUTL"])
def test_gate_driver_output_never_floats(name):
    fet = transistor("N-Channel MOSFET", "G", "GND", "LOAD")
    assert found(fet, chip(**{"1": (name, "output", "G")}), only="7.16") == set()
    assert found(fet, chip(**{"1": ("PA3", "bidirectional", "G")}), only="7.16") == {
        ("7.16", "warning")}


def test_inputs_made_for_a_coupling_capacitor():
    for name, alarm in (("XTAL_IN", False), ("RFIN", False), ("IN+", True)):
        fed = [chip(**{"1": (name, "input", "A")}), cap("C1", "A", "B")]
        assert bool(found(*fed, only="7.17")) == alarm


def test_isolator_keeps_two_grounds():
    def grounds(a: str, b: str) -> NetlistPart:
        return part("U1", "own:X", "X", {"1": (a, "power_in", "GND"), "2": (b, "power_in", "GNDB")})

    assert ("7.18", "warning") not in found(grounds("GND1", "GND2"), only="7.18")
    assert ("7.18", "warning") in found(grounds("AGND", "DGND"), only="7.18")


# --- causes found on the 40 fresh boards (docs/implementation/false-stops-2026-12-22.md) ---


def test_i2c_pull_up_through_a_net_tie_or_from_a_diode_fed_supply():
    bus = chip(**{"1": ("SCL", "bidirectional", "A")}), chip("U2", **{"1": ("SCL", "input", "A")})
    tie = two("NT1", "own:Net-Tie_2", "x", "A", "B")
    assert found(*bus, tie, res("R1", "B", "+3V3", "4k7"), only="7.9") == set()
    pull = res("R1", "A", "V", "4k7")
    assert found(*bus, pull, two("D1", "own:BAT54", "x", "V", "+3V3", names=("C", "A")),
                 only="7.9") == set()
    assert found(*bus, pull, two("D1", "own:BAT54", "x", "V", "+3V3", names=("A", "C")),
                 only="7.9") == {("7.9", "blocker")}


def test_bus_pin_names_used_for_something_else():
    hub = chip(**{"1": ("SDA/SMBDATA/NON_REM1", "bidirectional", "A")})
    assert found(hub, res("R1", "A", "GND", "36k"), only="7.9") == set()
    assert found(hub, chip("U2", **{"1": ("SDA", "bidirectional", "A")}),
                 res("R1", "A", "GND", "36k"), only="7.9") == {("7.9", "blocker")}
    shift = chip(**{"10": ("SCL", "input", "A"), "14": ("SER", "input", "B")})
    assert found(shift, chip("U2", **{"1": ("PA1", "bidirectional", "A")}), only="7.9") == set()


def test_regulator_with_two_output_pads_and_the_voltage_in_its_value():
    def regulator(**pins: tuple[str, str, str | None]) -> NetlistPart:
        return part("U1", "own:TLV1117", "TLV1117LV33", {"3": ("VIN", "input", "+5V"), **pins})

    out = ("VOUT", "output", "+3V3")
    assert found(regulator(**{"2": out, "4": out}), only="7.26") == set()
    second = chip("U2", **{"1": ("Q1", "output", "+3V3")})
    assert found(regulator(**{"2": out, "4": out}), second, only="7.26") == {("7.26", "blocker")}

    def fixed(value: str) -> set[tuple[str, str]]:
        return found(part("U1", "Regulator_Linear:LM1117MP-3.3", value, {
            "2": ("VO", "power_out", "+2V85"), "3": ("VI", "power_in", "+5V")}), only="7.26")

    assert fixed("AMS1117-2.85") == set()
    assert fixed("LM1117MP-3.3") == {("7.26", "blocker")}


def test_hct_part_drawn_with_an_hc_symbol():
    def level(value: str) -> set[tuple[str, str]]:
        return found(chip("U1", vdd="+3V3", **{"1": ("Q", "output", "A")}), part(
            "U2", "74xx:CD74HC4067M", value,
            {"1": ("S0", "input", "A"), "24": ("VCC", "power_in", "+5V")}), only="7.33")

    assert level("74HCT4067PW") == set()
    assert level("74HC4067PW") == {("7.33", "warning")}


# --- facts added to existing cards ------------------------------------------------------


def of(rule: str, *parts: NetlistPart) -> list[str]:
    return [f.evidence for f in check_netlist_rules(parts) if f.rule == rule]


def test_boot_pin_driven_by_another_chip():
    def board(kind: str) -> list[str]:
        return of("7.40", NetlistPart(
            "U1", "RF_Module:ESP32-C3-WROOM-02", "ESP32-C3-WROOM-02", True,
            (NetlistPin("8", "GPIO9", "bidirectional", "BUSY"),),
            footprint="RF_Module:ESP32-C3-WROOM-02",
        ), chip("U3", **{"9": ("~{BUSY}", kind, "BUSY")}))

    assert "driven by U3" in board("output")[0]
    assert board("input") == []


def test_module_pin_taken_by_its_own_memory():
    def board(mpn: str) -> list[str]:
        return of("7.40", NetlistPart(
            "U1", "RF_Module:ESP32-S3-WROOM-1", "ESP32-S3-WROOM-1", True,
            (NetlistPin("30", "IO37", "bidirectional", "LED"),), mpn=mpn,
            footprint="RF_Module:ESP32-S3-WROOM-1"), res("R1", "LED", "GND"))

    assert "Octal PSRAM" in board("ESP32-S3-WROOM-1-N16R8")[0]
    assert board("ESP32-S3-WROOM-1-N16R2") == [] == board("")


def test_fixed_spi_port_crossed():
    def board(gpio8: str, gpio11: str) -> list[str]:
        return of("7.43", NetlistPart("U1", "MCU_RaspberryPi:RP2040", "RP2040", True, (
            NetlistPin("11", "GPIO8", "bidirectional", gpio8),
            NetlistPin("14", "GPIO11", "bidirectional", gpio11),
        )), chip("U2", **{"1": ("~{CS}", "input", "CS"), "2": ("DO(IO1)", "bidirectional", "OUT"),
                          "5": ("DI(IO0)", "bidirectional", "IN")}))

    assert board("OUT", "IN") == []
    assert "crossed at U2" in board("IN", "OUT")[0]


NETLIST = """<export version="E"><components>
<comp ref="U1"><value>LCD</value><property name="exclude_from_board"/>
<libsource lib="own" part="LCD" description=""/></comp>
<comp ref="R1"><value>Open</value><libsource lib="own" part="R" description=""/></comp>
<comp ref="U2"><value>slot</value><libsource lib="own" part="Cart_Connector" description=""/></comp>
</components><nets><net name="A"><node ref="U1" pin="1" pintype="passive"/>
<node ref="R1" pin="1" pintype="passive"/><node ref="R1" pin="2" pintype="passive"/>
<node ref="U2" pin="1" pintype="output"/></net></nets></export>"""


def test_only_a_proven_rule_blocks_a_foreign_board(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "tools"))
    sys.modules.pop("external_review", None)
    import external_review

    def finding(rule: str, severity: Severity) -> ReviewFinding:
        return _finding(rule, severity, "U1", "e", "a", refs=["U1"])

    raised = [finding("7.24", "style"), finding("7.24", "warning"), finding("7.24", "blocker"),
              finding("7.29", "warning"), finding("7.29", "blocker")]
    shown = external_review.label_findings(raised)
    assert [(d["rule"], d["severity"], d["rule_severity"]) for d in shown] == [
        ("7.29", "blocker", "blocker"), ("7.24", "please check", "blocker"),
        ("7.24", "please check", "warning"), ("7.29", "warning", "warning"),
        ("7.24", "style", "style")]
    assert raised[2].severity == "blocker"  # our own designs still see the strict severity


def test_reader_leaves_out_what_is_not_on_the_board(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(ROOT / "tools"))
    sys.modules.pop("external_review", None)
    import external_review

    monkeypatch.setattr(external_review, "_official", dict)
    xml = tmp_path / "n.xml"
    xml.write_text(NETLIST, encoding="utf-8")
    parts = {p.reference: p for p in external_review.read_netlist(xml)[0]}
    assert [parts[r].populated for r in ("U1", "R1", "U2")] == [False, False, True]
    assert parts["U2"].family == "connector"

    read = external_review._plain_value
    assert [read("R1", v) for v in ("R1002", "R_4k7_0402", "R_0R_0402", "R100", "R1206")] == [
        "10000", "4k7", "0R", "R100", "R1206"]
    assert read("C3", "C_100n_0402") == "100n"
    assert read("U1", "R_4k7_0402") == "R_4k7_0402"

    def kind(ref: str, name: str) -> str:
        return external_review._as_passive(ref, [NetlistPin("1", name, "power_in", "GND")])[
            0].electrical_type

    assert [kind("SW1", "7"), kind("D4", "1"), kind("D9", "VDD"), kind("U1", "7")] == [
        "passive", "passive", "power_in", "power_in"]
