"""Rules 7.33-7.37, and the correct circuits three reviewers said would fool them."""

from __future__ import annotations

from dataclasses import replace

import pytest
from tests.unit.test_netlist_rules import part
from tests.unit.test_netlist_topology_rules import chip, res, two

from pcbsmith.netlist_practice_rules import PRACTICE_RULES, check_practice_rules
from pcbsmith.netlist_rules import NetlistPart, _Netlist


def found(*parts: NetlistPart, volts: dict[str, float] | None = None) -> list[tuple[str, str]]:
    return [(f.rule, f.severity) for f in check_practice_rules(_Netlist(parts, volts))]


def cap(ref: str, value: str, net: str, symbol: str = "Device:C") -> NetlistPart:
    return two(ref, symbol, value, net, "GND")


# 7.33 ------------------------------------------------------------------------------------

def gate(name: str = "74HC595", supply: str = "+5V", kind: str = "input") -> NetlistPart:
    return part("U2", f"74xx:{name}", name, {
        "1": ("SER", kind, "DATA"), "2": ("VCC", "power_in", supply),
        "3": ("GND", "power_in", "GND")})


def source(kind: str = "output", supply: str = "+3V3") -> NetlistPart:
    return chip("U1", vdd=supply, **{"5": ("IO5", kind, "DATA")})


@pytest.mark.parametrize("name", ["74HC595", "SN74HC595PW", "74AHC125", "CD4017BE", "4022"])
def test_3v3_output_into_a_5v_cmos_input(name):
    assert found(source(), gate(name)) == [("7.33", "warning")]


@pytest.mark.parametrize("parts", [
    (source(), gate("74HCT595")), (source(), gate("74AHCT125")), (source(), gate("74LVC1T45")),
    (source(supply="+5V"), gate()), (source(), gate(supply="+3V3")),
    (source("open_collector"), gate(), res("R1", "DATA", "+5V", "4.7k")),
    (source("bidirectional"), gate(), res("R1", "DATA", "+5V", "4.7k")),  # firmware open drain
    (source(), gate("74HC4051", kind="passive")),  # a switch channel, not a logic input
])
def test_levels_that_are_fine(parts):
    assert found(*parts) == []


def test_a_card_may_state_the_real_threshold():
    led = replace(gate("WS2812B"), limits=(("input_high_min_v", 2.7),))
    assert found(source(), gate("WS2812B")) == [("7.33", "warning")]
    assert found(source(), led) == []


# 7.34 ------------------------------------------------------------------------------------

def sensor(ref: str, strap: str | None = "GND", name: str = "TMP102", **more) -> NetlistPart:
    pins = {"1": ("SDA", "bidirectional", "SDA"), "2": ("SCL", "input", "SCL"), **more}
    if strap is not None:
        pins["3"] = ("ADD0", "input", strap)
    return part(ref, f"Sensor:{name}", name, pins)


def test_two_sensors_at_one_address():
    assert found(sensor("U1"), sensor("U2")) == [("7.34", "warning")]
    assert found(sensor("U1", None), sensor("U2", None)) == [("7.34", "warning")]


def test_separate_reset_lines_do_not_change_an_address():
    a = sensor("U1", None, "AHT20", **{"4": ("~{RESET}", "input", "RST1")})
    b = sensor("U2", None, "AHT20", **{"4": ("~{RESET}", "input", "RST2")})
    assert found(a, b) == [("7.34", "warning")]
    a = sensor("U1", None, "VL53L0X", **{"4": ("XSHUT", "input", "X1")})
    b = sensor("U2", None, "VL53L0X", **{"4": ("XSHUT", "input", "X2")})
    assert found(a, b) == []  # this family does take a new address after power-up


def test_addresses_that_differ_or_do_not_exist():
    assert found(sensor("U1"), sensor("U2", "+3V3")) == []
    assert found(sensor("U1"), sensor("U2", "SDA")) == []
    assert found(sensor("U1"), replace(sensor("U2"), mpn="TMP102-A1")) == []
    assert found(replace(sensor("U1", None), symbol="MCU_ST:X"),
                 replace(sensor("U2", None), symbol="MCU_ST:X")) == []


def test_two_bme280_on_spi_share_wires_but_not_a_chip_select():
    def spi(ref: str, select: str) -> NetlistPart:
        return part(ref, "Sensor:BME280", "BME280", {
            "1": ("SDI/SDA", "bidirectional", "MOSI"), "2": ("SCK/SCL", "input", "SCK"),
            "3": ("SDO/ADDR", "bidirectional", "MISO"), "4": ("CSB", "input", select)})
    assert found(spi("U1", "CS1"), spi("U2", "CS2")) == []


# 7.35 ------------------------------------------------------------------------------------

def amplifier(minus: str = "FB") -> NetlistPart:
    return part("U1", "Amplifier_Operational:MCP6001", "MCP6001", {
        "1": ("~", "output", "OUT"), "2": ("+", "input", "IN"), "3": ("-", "input", minus)})


def test_capacitor_on_an_op_amp_output():
    assert found(amplifier("OUT"), cap("C1", "10n", "OUT")) == [("7.35", "warning")]
    assert found(amplifier(), cap("C1", "100n", "OUT")) == [("7.35", "style")]
    link = two("FB1", "Device:FerriteBead", "600R", "OUT", "OUT2")
    assert found(amplifier(), link, cap("C1", "100n", "OUT2")) == [("7.35", "style")]


def test_amplifier_loads_that_are_fine():
    behind = (res("R1", "OUT", "OUT2", "47"), cap("C1", "100n", "OUT2"))
    assert found(amplifier("OUT"), *behind) == []
    assert found(amplifier("OUT"), cap("C1", "100p", "OUT")) == []
    wants_it = replace(amplifier("OUT"), limits=(("cload_max_f", 1.0),))
    assert found(wants_it, cap("C1", "100n", "OUT")) == []


# 7.36 ------------------------------------------------------------------------------------

def plugged(*extra: NetlistPart, limit: float = 15.0, volts: float = 12.0) -> list:
    inlet = part("J1", "Connector:Screw_Terminal_01x02", "in", {
        "1": ("Pin_1", "passive", "VIN"), "2": ("Pin_2", "passive", "GND")})
    regulator = replace(part("U1", "Regulator_Linear:X", "X", {
        "1": ("VI", "power_in", "VIN"), "2": ("GND", "power_in", "GND")}),
        limits=(("vin_max_v", limit),))
    return found(inlet, regulator, *extra, volts={"VIN": volts})


def test_hot_plug_is_advice_and_knows_its_exceptions():
    small = cap("C1", "10u", "VIN")
    assert plugged(small) == [("7.36", "style")]
    assert plugged(small, cap("C2", "1u", "VIN", "Device:C_Polarized")) == [("7.36", "style")]
    assert plugged(small, cap("C2", "100u", "VIN", "Device:C_Polarized")) == []
    assert plugged(small, limit=40.0) == []
    assert plugged(small, volts=5.0) == []
    assert plugged(small, two("D1", "Device:D_TVS", "SMAJ12A", "VIN", "GND")) == []


# 7.37 ------------------------------------------------------------------------------------

def usb(name: str = "USB_C_Receptacle_USB2.0_16P", cc: str | None = "CC1") -> NetlistPart:
    pins = {"A4": ("VBUS", "passive", "+5V"), "A1": ("GND", "passive", "GND")}
    if cc is not None:
        pins["A5"] = ("CC1", "bidirectional", cc)
    return part("J1", f"Connector:{name}", "USB", pins)


RD = res("R1", "CC1", "GND", "5.1k")


def regulator_onto(net: str) -> NetlistPart:
    return part("U1", "Regulator_Linear:L7805", "L7805", {
        "1": ("VI", "power_in", "+12V"), "2": ("GND", "power_in", "GND"),
        "3": ("VO", "power_out", net)})


def jack(role: str = "in", symbol: str = "Connector:Barrel_Jack") -> NetlistPart:
    return replace(part("J2", symbol, "5V", {
        "1": ("Pin_1", "passive", "+5V"), "2": ("Pin_2", "passive", "GND")}), role=role)


def test_second_source_on_vbus_stops_the_board():
    assert found(usb(), RD, regulator_onto("+5V")) == [("7.37", "blocker")]
    fuse = two("F1", "Device:Polyfuse", "500mA", "+5V", "V5")
    assert found(usb(), RD, fuse, regulator_onto("V5")) == [("7.37", "blocker")]
    assert found(usb("USB_B_Micro", None), regulator_onto("+5V")) == [("7.37", "blocker")]
    assert found(usb(), RD, jack()) == [("7.37", "blocker")]
    header = "Connector_Generic:Conn_01x02"
    assert found(usb(), RD, jack("5 V power input", header)) == [("7.37", "blocker")]


def test_boards_that_share_vbus_correctly():
    assert found(usb(), RD, jack("5 V output for sensors", "Connector_Generic:Conn_01x02")) == []
    assert found(usb("USB_A", None), regulator_onto("+5V")) == []  # a host port
    assert found(usb(cc="CC"), regulator_onto("+5V")) == []  # not shown to be a sink
    schottky = two("D1", "Device:D_Schottky", "SS14", "V5", "+5V")
    assert found(usb(), RD, schottky, regulator_onto("V5")) == []


def test_large_vbus_capacitance_is_only_advice():
    assert found(usb(), RD, cap("C1", "22u", "+5V")) == []
    assert found(usb(), RD, cap("C1", "47u", "+5V")) == [("7.37", "style")]


def test_every_rule_here_can_fire():
    assert PRACTICE_RULES == ("7.33", "7.34", "7.35", "7.36", "7.37")
