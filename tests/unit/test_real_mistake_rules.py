"""Mistakes and false alarms from the real-mistakes test of 2026-12-22.

Every rule change made after the test has its broken circuit here and the correct circuit
beside it. The circuits are redrawn in a few parts; nothing is copied from the projects.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from tests.unit.test_board_geometry_rules import board, footprint, pad, rules
from tests.unit.test_netlist_rules import part
from tests.unit.test_netlist_topology_rules import chip, diode, res, transistor, two

from pcbsmith.kicad.library import load_footprint
from pcbsmith.netlist_rules import NetlistPart, NetlistPin, check_netlist_rules

ROOT = Path(__file__).resolve().parents[2]
Found = set[tuple[str, str]]


def found(*parts: NetlistPart, only: str = "") -> Found:
    return {(f.rule, f.severity) for f in check_netlist_rules(parts)
            if f.rule == only or not only}


def cap(ref: str, a: str, b: str, value: str = "100n 50V", symbol: str = "Device:C"
        ) -> NetlistPart:
    return two(ref, symbol, value, a, b)


def header(ref: str, *nets: str) -> NetlistPart:
    return part(ref, "Connector_Generic:Conn", "j", {
        str(i): (f"Pin_{i}", "passive", net) for i, net in enumerate(nets, 1)})


# --- correct circuits that used to raise an alarm ---------------------------------------


@pytest.mark.parametrize("name", ["VSSQ", "VSSOSC", "PLL_Vss", "CPGND", "PADGND", "VREG_PGND"])
def test_every_common_ground_pin_name_is_a_ground(name):
    assert found(chip(**{"1": (name, "power_in", "GND")}), only="7.24") == set()
    assert found(chip(**{"1": (name, "power_in", "+5V")}), only="7.24") == {("7.24", "blocker")}


def test_unnamed_power_pin_is_not_guessed():
    array = part("U1", "Lib:ESD", "x", {"1": ("~", "power_in", "GND"), "2": ("~", "passive", "A")})
    assert found(array, only="7.24") == set()


def test_open_supply_pin_marked_no_connect_beside_a_fed_one():
    pins = (NetlistPin("1", "VSYS", "power_in", "+5V"), NetlistPin("2", "GND", "power_in", "GND"),
            NetlistPin("3", "ADC_VREF", "power_in", None, True))
    module = NetlistPart("A1", "Module:Pico", "x", True, pins)
    assert found(module, only="7.24") == set()
    unmarked = NetlistPart("A1", "Module:Pico", "x", True,
                           (*pins[:2], NetlistPin("3", "AVDD", "power_in", None)))
    assert found(unmarked, only="7.24") == {("7.24", "warning")}


def test_unused_supply_input_on_ground_is_a_question_not_a_stop():
    clock = part("U1", "Timer_RTC:X", "x", {
        "1": ("VCC", "power_in", "GND"), "2": ("VBAT", "power_in", "+3V3"),
        "3": ("GND", "power_in", "GND")})
    assert found(clock, only="7.24") == {("7.24", "warning")}


@pytest.mark.parametrize(("far", "alarm"), [("bidirectional", False), ("output", True)])
def test_series_damper_between_two_chips(far, alarm):
    first = chip("U1", **{"1": ("OUT", "output", "A")})
    second = chip("U2", **{"1": ("D0", far, "B")})
    joined = found(first, second, res("R1", "A", "B", "33"), only="7.27")
    assert bool(joined) == alarm  # two plain outputs do fight through the resistor


def test_converter_transistor_is_not_a_dc_path():
    fet = transistor("N-Channel MOSFET", "GATE", "SENSE", "SW")
    coil = two("L1", "Device:L", "10u", "+5V", "SW")
    assert found(fet, coil, res("R1", "SENSE", "GND", "2.2"), only="7.27") == set()
    load = res("R2", "+5V", "SW", "0.1")
    assert ("7.27", "blocker") in found(fet, load, res("R1", "SENSE", "GND", "2.2"), only="7.27")


def test_diode_that_pulls_an_input_low():
    pressed = transistor("N-Channel MOSFET", "BUTTON", "GND", "LOW")
    reader = chip(**{"1": ("GPIO", "bidirectional", "SENSE")})
    assert found(pressed, reader, diode("LOW", "SENSE"), only="7.27") == set()


def buffer(direction: str, a: str, b: str) -> NetlistPart:
    return part("U5", "74xx:74HC245", "74HC245", {
        "1": ("A->B", "input", direction), "2": ("A0", "tri_state", a), "3": ("B0", "tri_state", b),
        "4": ("~{CE}", "input", "GND"), "20": ("VCC", "power_in", "+5V"),
        "10": ("GND", "power_in", "GND")})


def test_bus_buffer_direction_decides_which_side_drives():
    driver = chip("U1", **{"1": ("Q", "output", "BUS")})
    assert found(driver, buffer("+5V", "BUS", "OUT"), only="7.26") == set()
    assert found(driver, buffer("GND", "BUS", "IN"), only="7.26") == {("7.26", "blocker")}


def test_three_state_pins_with_unknown_enables_are_not_called_a_conflict():
    one = part("U1", "Memory:RAM", "x", {"1": ("D0", "tri_state", "D0")})
    other = part("U2", "Memory:ROM", "x", {"1": ("D0", "tri_state", "D0")})
    assert found(one, other, only="7.26") == set()


def i2c(net: str) -> list[NetlistPart]:
    return [chip("U1", **{"1": ("SDA", "bidirectional", net)}),
            chip("U2", **{"1": ("SDA", "bidirectional", net)})]


def test_i2c_pull_up_behind_a_damper_a_bridge_or_inside_a_translator():
    assert found(*i2c("A"), only="7.9") == {("7.9", "blocker")}
    assert found(*i2c("A"), res("R1", "A", "B", "47"), res("R2", "B", "+3V3", "4k7"),
                 only="7.9") == set()
    bridge = two("JP1", "Jumper:SolderJumper_2_Bridged", "x", "A", "B")
    assert found(*i2c("A"), bridge, res("R2", "B", "+3V3", "4k7"), only="7.9") == set()
    open_ = two("JP1", "Jumper:SolderJumper_2_Open", "x", "A", "B")
    assert ("7.9", "blocker") in found(*i2c("A"), open_, res("R2", "B", "+3V3", "4k7"),
                                       only="7.9")
    shifter = part("U3", "Logic:NTS0104", "NTS0104", {"1": ("A1", "bidirectional", "A")})
    assert found(*i2c("A"), shifter, only="7.9") == set()


def test_display_clock_called_scl_is_not_i2c():
    display = {"1": ("SCL", "input", "CLK"), "2": ("RS/DC", "input", "DC")}
    assert found(chip("U1", **display), only="7.9") == set()
    assert found(chip("U1", **{"1": display["1"]}), only="7.9") == {("7.9", "blocker")}


def test_flags_read_through_a_resistor_ladder():
    flag = chip(**{"1": ("CHRG", "open_collector", "FLAG")})
    reader = chip("U2", **{"1": ("RUN", "input", "FLAG")})
    assert found(flag, reader, only="7.10") == {("7.10", "blocker")}
    assert found(flag, res("R1", "FLAG", "SUM", "200k"), res("R2", "SUM", "GND", "1M"),
                 only="7.10") == set()


def usb_switch(d_plus: str, d_minus: str) -> NetlistPart:
    return part("U1", "Analog_Switch:X", "x", {
        "1": ("D+", "bidirectional", d_plus), "2": ("D-", "bidirectional", d_minus),
        "3": ("1D+", "bidirectional", "PHY_D-"), "4": ("1D-", "bidirectional", "PHY_D+")})


def test_usb_pair_crossed_on_both_sides_of_a_switch():
    usb = part("J1", "Connector:USB_B", "x", {
        "1": ("D+", "bidirectional", "HOST_D+"), "2": ("D-", "bidirectional", "HOST_D-")})
    assert found(usb, usb_switch("HOST_D-", "HOST_D+"), only="7.12") == set()
    once = part("U1", "Interface_USB:X", "x", {
        "1": ("UD+", "bidirectional", "HOST_D-"), "2": ("UD-", "bidirectional", "HOST_D+")})
    assert found(usb, once, only="7.12") == {("7.12", "blocker")}


def test_reservoir_of_a_negative_charge_pump():
    pump = chip(**{"1": ("VS-", "power_out", "VNEG8")})
    good = cap("C1", "GND", "VNEG8", "1u 16V", "Device:C_Polarized")
    assert found(pump, good, only="7.13") == set()
    plain = chip(**{"1": ("OUT", "power_out", "VNEG8")})
    assert found(plain, cap("C1", "GND", "RAIL8", "1u 16V", "Device:C_Polarized"),
                 only="7.13") == {("7.13", "blocker")}


def test_pins_meant_for_one_capacitor_and_marked_inputs():
    assert found(chip(**{"1": ("VCAP", "input", "CAP")}), cap("C1", "CAP", "GND")
                 ) & {("7.17", "warning"), ("7.25", "warning")} == set()
    assert ("7.17", "warning") in found(chip(**{"1": ("IN", "input", "CAP")}),
                                        cap("C1", "CAP", "GND"))
    marked = NetlistPart("U1", "Logic:X", "x", True, (
        NetlistPin("1", "RI", "input", None, True), NetlistPin("2", "EN", "input", None, True)))
    warned = [f.where for f in check_netlist_rules([marked]) if f.rule == "7.25"]
    assert warned == ["U1 EN"]  # an open enable is worth a word even when marked


def test_one_remark_for_a_whole_cable():
    reader = chip(**{str(i): (f"D{i}", "input", f"L{i}") for i in range(1, 6)})
    plug = header("J1", *(f"L{i}" for i in range(1, 6)))
    remarks = [f for f in check_netlist_rules([reader, plug])
               if f.rule == "7.25"]
    assert len(remarks) == 1 and remarks[0].severity == "style" and len(remarks[0].pin_refs) == 5


def test_own_logic_supply_and_shunts_are_not_over_voltage():
    mcu = part("U1", "MCU:X", "x", {"1": ("VDD", "power_in", "+3V3"),
                                    "2": ("SDA", "bidirectional", "SDA")})
    motor = part("U2", "Driver:X", "x", {"1": ("VM", "power_in", "+12V"),
                                         "2": ("SDA", "bidirectional", "SDA")})
    assert found(mcu, motor, res("R1", "SDA", "+3V3", "4k7"), only="7.19") == set()
    monitor = part("U1", "Sensor:X", "x", {"1": ("VDD", "power_in", "+3V3"),
                                           "2": ("SENSE", "input", "LOAD")})
    assert found(monitor, res("R1", "+5V", "LOAD", "0.02"), only="7.19") == set()


# --- mistakes that used to pass ----------------------------------------------------------


def test_protection_array_with_supply_and_ground_exchanged():
    def array(vbus: str, gnd: str) -> NetlistPart:
        return part("U5", "Power_Protection:USBLC6-2SC6", "x", {
            "1": ("I/O1", "passive", "D"), "2": ("GND", "passive", gnd),
            "5": ("VBUS", "passive", vbus)})
    assert found(array("VBUS", "GND"), only="7.24") == set()
    assert found(array("GND", "VBUS"), only="7.24") == {("7.24", "blocker")}


def test_divider_from_usb_supply_is_too_high_for_the_input():
    usb = part("J1", "Connector:USB_C_Receptacle", "x", {
        "1": ("VBUS", "passive", "VBUS"), "2": ("CC1", "bidirectional", "CC1"),
        "3": ("CC2", "bidirectional", "CC2")})
    base = [usb, res("R8", "CC1", "GND", "5k1"), res("R9", "CC2", "GND", "5k1"),
            part("U1", "MCU:X", "x", {"1": ("VDD", "power_in", "+3V3"),
                                      "2": ("IO39", "bidirectional", "STAT")})]
    assert found(*base, res("R1", "VBUS", "STAT", "10k"), res("R2", "STAT", "GND", "100k"),
                 only="7.19") == {("7.19", "warning")}
    assert found(*base, res("R1", "VBUS", "STAT", "100k"), res("R2", "STAT", "GND", "100k"),
                 only="7.19") == set()


def test_level_shifter_driven_by_a_chip_and_turned_round():
    host = chip("U1", **{"1": ("CS", "output", "HIGH")})
    pull = res("R1", "LOW", "+3V3")
    right = transistor("N-Channel MOSFET", "+3V3", "LOW", "HIGH")
    wrong = transistor("N-Channel MOSFET", "+3V3", "HIGH", "LOW")
    assert found(host, pull, right, only="7.29") == set()
    assert found(host, pull, wrong, only="7.29") == {("7.29", "blocker")}


def test_reverse_protection_with_a_gate_zener_names_the_input():
    def supply(source: str, drain: str) -> list[NetlistPart]:
        zener = two("D3", "Device:D_Zener", "10V", source, "MID", names=("K", "A"))
        return [transistor("P-Channel MOSFET", "GATE", source, drain), zener,
                header("J1", "IN", "GND"), res("R4", "GATE", "MID", "1k"),
                res("R1", "MID", "GND", "100k"), cap("C1", "LOAD", "GND")]
    assert found(*supply("LOAD", "IN"), only="7.29") == set()
    findings = [f for f in check_netlist_rules(supply("IN", "LOAD")) if f.rule == "7.29"]
    assert [f.severity for f in findings] == ["blocker"]
    assert "reverse-polarity protection" in findings[0].evidence


def test_fixed_regulator_ordered_for_a_divider():
    def regulator(mpn: str) -> NetlistPart:
        return NetlistPart("U1", "Lib:XL1509", "XL1509", True, (
            NetlistPin("1", "VIN", "power_in", "+12V"), NetlistPin("3", "FB", "input", "FB"),
            NetlistPin("5", "GND", "power_in", "GND")), mpn=mpn)
    divider = [res("R1", "OUT", "FB", "1k8"), res("R2", "FB", "GND", "1k")]
    assert found(regulator("XL1509-5.0E1"), *divider, only="7.30") == {("7.30", "blocker")}
    assert found(regulator("XL1509-ADJE1"), *divider, only="7.30") == set()
    assert found(regulator("XL1509-5.0E1"), res("R1", "OUT", "FB", "0"), only="7.30") == set()


def test_local_ground_that_never_meets_the_ground():
    plugs = [header("J8", "MIC_GND", "GND"), cap("C3", "MIC", "MIC_GND")]
    assert ("7.18", "warning") in found(*plugs, only="7.18")
    assert ("7.18", "warning") not in found(*plugs, res("R1", "MIC_GND", "GND", "0"), only="7.18")
    isolator = part("U9", "Isolator:X", "Optocoupler", {"1": ("A", "passive", "X")})
    assert ("7.18", "warning") not in found(*plugs, isolator, only="7.18")


def test_transceiver_inputs_open_to_a_bus_plug():
    shifter = part("U1", "Logic:LVC8T245", "x", {
        "2": ("DIR", "input", "GND"), "3": ("A1", "bidirectional", "NMI_3V3"),
        "21": ("B1", "bidirectional", "~{NMI}"), "1": ("VCCA", "power_in", "+3V3"),
        "11": ("GND", "power_in", "GND")})
    plug = header("J2", "~{NMI}")
    assert found(shifter, plug, only="7.25") == {("7.25", "warning")}
    assert found(shifter, plug, res("R1", "~{NMI}", "+5V"), only="7.25") == set()


# --- saved boards --------------------------------------------------------------------------


def npth(x: float = 0, y: float = 0, w: float = 1.0, h: float = 1.0, drill: float = 1.0) -> str:
    shape = "circle" if w == h else "oval"
    return (f'(pad "" np_thru_hole {shape} (at {x} {y}) (size {w} {h}) (drill {drill}) '
            '(layers "*.Cu" "*.Mask"))')


def track(y: float, net: str = "/A") -> str:
    return f'(segment (start 5 {y}) (end 15 {y}) (width 0.2) (layer "F.Cu") (net "{net}"))'


@pytest.mark.parametrize(("gap", "expected"), [
    (0.25, []), (0.15, [("14.19", "warning")]), (0.05, [("14.19", "blocker")])])
def test_copper_beside_an_unplated_hole(tmp_path, gap, expected):
    hole = footprint("MountingHole:X", "H1", 10, 10, 0, npth())
    assert rules(board(tmp_path, hole, track(10 - 0.5 - 0.1 - gap)), only="14.19") == expected


def test_a_slot_is_not_judged_as_its_rectangle(tmp_path):
    slot = footprint("Connector:X", "J1", 10, 10, 0, npth(w=2.0, h=1.0, drill=2.0))
    # Beside the corner of the slot's box, 0.15 mm off the box but 0.35 mm off the round end.
    corner = '(via (at 11.2 9.3) (size 0.3) (drill 0.2) (layers "F.Cu" "B.Cu") (net "/A"))'
    assert rules(board(tmp_path, slot, corner), only="14.19") == []


def pour(points: str, net: str = "/GND") -> str:
    return (f'(zone (net "{net}") (layer "F.Cu") (connect_pads (clearance 0.2)) '
            f'(polygon (pts {points})) (filled_polygon (layer "F.Cu") (pts {points})))')


def test_the_slit_of_a_pour_is_not_an_edge(tmp_path):
    hole = footprint("MountingHole:X", "H1", 10, 10, 0, npth())
    # A pour with an opening of 1 mm all round the hole, joined to the rim by a slit.
    points = " ".join(f"(xy {x} {y})" for x, y in (
        (2, 10), (2, 2), (18, 2), (18, 18), (2, 18), (2, 10),
        (8.5, 10), (8.5, 11.5), (11.5, 11.5), (11.5, 8.5), (8.5, 8.5), (8.5, 10)))
    assert rules(board(tmp_path, hole, pour(points)), only="14.19") == []
    solid = " ".join(f"(xy {x} {y})" for x, y in ((2, 2), (18, 2), (18, 18), (2, 18)))
    assert rules(board(tmp_path, hole, pour(solid)), only="14.19") == [("14.19", "warning")]


def sot23(sx: int, sy: int, side: str = "F.Cu") -> str:
    body = "".join(pad(p.name, "smd", "roundrect", sx * p.x_mm, sy * p.y_mm, p.width_mm,
                       p.height_mm) for p in load_footprint("Package_TO_SOT_SMD:SOT-23").spec.pads)
    return footprint("Package_TO_SOT_SMD:SOT-23", "Q1", 10, 10, 0, body, side=side)


def test_mirrored_footprint(tmp_path):
    assert rules(board(tmp_path, sot23(1, 1)), only="14.20") == []
    assert rules(board(tmp_path, sot23(-1, -1)), only="14.20") == []  # turned by 180 degrees
    assert rules(board(tmp_path, sot23(-1, 1)), only="14.20") == [("14.20", "blocker")]
    assert rules(board(tmp_path, sot23(1, -1, "B.Cu")), only="14.20") == []  # flipped to the back
    assert rules(board(tmp_path, sot23(1, 1, "B.Cu")), only="14.20") == [("14.20", "blocker")]


def labelled(left: str, right: str, *more: str) -> tuple[str, ...]:
    pins = (pad("1", "thru_hole", "circle", 0, 0, 1.7, 1.7, "+3.3V", drill=1)
            + pad("2", "thru_hole", "circle", 2.54, 0, 1.7, 1.7, "GND", drill=1))
    texts = (f'(gr_text "{t}" (at {x} 12.5 0) (layer "F.SilkS") '
             "(effects (font (size 1 1) (thickness 0.15))))"
             for t, x in ((left, 10.0), (right, 12.54)))
    return footprint("Connector_PinHeader_2.54mm:X", "J6", 10, 10, 0, pins,
                     attr="through_hole"), *texts, *more


def test_exchanged_supply_labels(tmp_path):
    assert rules(board(tmp_path, *labelled("3.3V", "GND")), only="14.21") == []
    assert rules(board(tmp_path, *labelled("GND", "3.3V")), only="14.21") == [("14.21", "blocker")]
    neighbour = footprint("Connector_PinHeader_2.54mm:X", "J7", 10, 15, 0, (
        pad("1", "thru_hole", "circle", 0, 0, 1.7, 1.7, "GND", drill=1)
        + pad("2", "thru_hole", "circle", 2.54, 0, 1.7, 1.7, "+3.3V", drill=1)),
        attr="through_hole")
    assert rules(board(tmp_path, *labelled("GND", "3.3V", neighbour)), only="14.21") == []


@pytest.mark.parametrize(("width", "expected"), [(0.25, [("14.22", "warning")]), (0.6, [])])
def test_both_ends_of_a_coil_carry_the_same_current(tmp_path, width, expected):
    coil = footprint("Inductor_SMD:L_4x4", "L1", 10, 10, 0, (
        pad("1", "smd", "rect", -2, 0, 1.5, 3, "/SW")
        + pad("2", "smd", "rect", 2, 0, 1.5, 3, "/5V")))
    ends = [f'(segment (start {x0} 10) (end {x1} 10) (width {w}) (layer "F.Cu") (net "{n}"))'
            for x0, x1, w, n in ((8, 3, width, "/SW"), (12, 17, 0.8, "/5V"))]
    assert rules(board(tmp_path, coil, *ends), only="14.22") == expected


# --- the reader for other people's projects -------------------------------------------------


@pytest.fixture
def reader(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "tools"))
    sys.modules.pop("external_review", None)
    import external_review

    monkeypatch.setattr(external_review, "_official", dict)
    return external_review


NETLIST = """<export version="E"><components>
<comp ref="R1"><value>4k7</value><fields><field name="DNP">DNP</field></fields>
<libsource lib="own" part="RES" description=""/></comp>
<comp ref="J1"><value>plug</value><libsource lib="own" part="Slot" description=""/></comp>
<comp ref="U1"><value>XL1509</value><fields><field name="OEM PN">XL1509-5.0E1</field></fields>
<libsource lib="own" part="XL1509" description=""/></comp></components><nets>
<net name="/Sheet/SDA"><node ref="R1" pin="1" pintype="passive"/>
<node ref="J1" pin="1" pinfunction="SDA_1" pintype="bidirectional"/></net>
<net name="unconnected-(U1-RI-Pad3)"><node ref="U1" pin="3" pinfunction="RI_3"
pintype="input+no_connect"/></net>
<net name="+3V3"><node ref="R1" pin="2" pintype="passive"/></net></nets></export>"""


def test_reader_turns_a_foreign_netlist_into_parts(reader, tmp_path):
    xml = tmp_path / "n.xml"
    xml.write_text(NETLIST, encoding="utf-8")
    parts = {p.reference: p for p in reader.read_netlist(xml)[0]}
    assert parts["R1"].populated is False and parts["R1"].symbol == "Device:R"
    assert parts["J1"].family == "connector" and parts["J1"].pins[0].net == "SDA"
    assert parts["U1"].mpn == "XL1509-5.0E1"
    assert parts["U1"].pins[0] == NetlistPin("3", "RI", "input", None, True)


def test_reader_says_when_it_read_nothing(reader, tmp_path, monkeypatch):
    old = tmp_path / "old.sch"
    old.write_text("EESchema Schematic File Version 4\n", encoding="utf-8")

    def export(*arguments: str) -> tuple[int, str]:
        if "netlist" in arguments:
            Path(arguments[arguments.index("-o") + 1]).write_text(
                "<export><components/><nets/></export>", encoding="utf-8")
        return 0, ""

    monkeypatch.setattr(reader, "_kicad", export)
    result = reader.review(old, None, tmp_path / "out")
    assert "circuit" not in result
    assert any("KiCad 5" in e and "not checked" in e for e in result["errors"])
