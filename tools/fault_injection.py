"""Measure how many realistic design faults PCBSmith's electrical checks catch.

Each accepted design specification is broken in one realistic way at a time and put
through the checks production applies to it:

1. the ``NativeProjectSpec`` validators,
2. the pin census of ``prepare_native_project`` (symbol pins == spec pins == pads),
3. ``electrical_report`` (netlist rules 7.8-7.23 with component cards), whose blockers
   stop production and whose warnings do not,
4. KiCad's own ERC on a schematic holding the same netlist (``--no-erc`` skips it).
   Production runs ERC later, on the finished project, and refuses any finding.

A fault counts as caught only by a finding the clean design does not have. The rule's
subject is compared with ``CLASSES`` so that a symptom reported by an unrelated rule
is recorded as ``incidental``. Nothing here changes a rule, a card or a design.

    python tools/fault_injection.py --output result.json
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
import uuid
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import Any

from pcbsmith.components import ComponentCardError, card_contract_findings, load_card
from pcbsmith.kicad.asset_resolution import resolve_pinned_asset
from pcbsmith.kicad.board import BoardNet, BoardNetlist
from pcbsmith.kicad.check_reports import erc_violations
from pcbsmith.kicad.cli import find_kicad_cli, run_kicad_process
from pcbsmith.kicad.export_divider_highpass_led import _render_project
from pcbsmith.kicad.library import (
    QuotedString,
    SList,
    _atom,
    _children,
    load_footprint,
    parse_sexpr,
    serialize_sexpr,
)
from pcbsmith.kicad.symbols import _extract_symbol_text, symbol_source_file
from pcbsmith.native_project import (
    NativeProjectSpec,
    electrical_report,
    resolve_symbol,
    symbol_pins,
)
from pcbsmith.rule_profiles import DEFAULT_PCB_RULE_PROFILE
from pcbsmith.schematic_presentation import placed_pin

ROOT = Path(__file__).resolve().parents[1]
Spec = NativeProjectSpec
Data = dict[str, Any]
Edit = Callable[[Data], None]

# ``outputs/`` is not tracked by git; a missing file is reported, never replaced.
RETAINED = {
    "signalloom16": "outputs/signalloom-16-2026-12-14/design-final.json",
    "logicbridge555": "outputs/logicbridge-four-layer-2026-10-10/design-spec.json",
    "cornerstep": "outputs/fresh-cornerstep-timing-2026-09-10/design-spec.json",
    "powerswitch12v": "outputs/power-laser-tests-2026-10-04/02-powerswitch-12v/design-spec.json",
    "orbitleaf": "outputs/orbitleaf-r2-2026-09-12/design-spec-r3.json",
    "mcutrial": "outputs/readable-schematic-trials-2026-12-11/mcu-trial-spec.json",
    "attenuleaf": "outputs/attenuleaf-trial-2026-09-16/design-spec.json",
}

# --- symbols -----------------------------------------------------------------------

_SYMBOL_CACHE = tempfile.TemporaryDirectory(prefix="fault-injection-")


@cache
def _library(path: Path) -> str:
    return path.read_text(encoding="utf-8")


@cache
def symbol(symbol_id: str) -> SList:
    """The node production resolves, read from a one-symbol copy of the same library.

    ``resolve_symbol`` parses a whole library (many seconds for the MCU ones), so the
    symbol and its ``extends`` parents are cut out first; the resolver itself is used.
    """
    source, name, found = symbol_source_file(symbol_id), symbol_id.split(":")[1], []
    while name:
        text = _extract_symbol_text(_library(source), name)
        if text is None:
            raise ValueError(f"{symbol_id}: {name} is not in {source}")
        found.append(text)
        parents = _children(parse_sexpr(text), "extends")
        name = _atom(parents[0][1]) if parents else ""
    copy = Path(_SYMBOL_CACHE.name) / (symbol_id.replace(":", "__") + ".kicad_sym")
    copy.write_text("(kicad_symbol_lib " + "\n".join(found) + ")", encoding="utf-8")
    return resolve_symbol(symbol_id, copy.parent, source_file=copy)[0]


@cache
def pads(footprint_id: str, source: Path | None) -> frozenset[str]:
    footprint = load_footprint(footprint_id, source_file=source)
    return frozenset(p.name for p in footprint.spec.pads if p.name)


# --- synthetic good circuits ---------------------------------------------------------

R0603 = "Resistor_SMD:R_0603_1608Metric"
C0603 = "Capacitor_SMD:C_0603_1608Metric"
LED0603 = "LED_SMD:LED_0603_1608Metric"
SOT23 = "Package_TO_SOT_SMD:SOT-23"
HEADER = "Connector_PinHeader_2.54mm:PinHeader_1x0{0}_P2.54mm_Vertical"


def part(ref: str, symbol_id: str, value: str, footprint: str, mpn: str, role: str,
         **nets: str) -> Data:
    """One part; pins are keywords ``p<number>`` and unnamed pins are left open."""
    pins: dict[str, str | None] = dict.fromkeys(symbol_pins(symbol(symbol_id)))
    for key, net in nets.items():
        if key[1:] not in pins:
            raise ValueError(f"{ref}: {symbol_id} has no pin {key[1:]}")
        pins[key[1:]] = net
    return {"reference": ref, "symbol": symbol_id, "value": value, "footprint": footprint,
            "mpn": mpn, "role": role, "pins": pins, "schematic_at": (0.0, 0.0),
            "board_at": (0.0, 0.0, 0.0)}


def res(ref: str, value: str, role: str, a: str, b: str) -> Data:
    return part(ref, "Device:R", value, R0603, f"{value} 1% 0603", role, p1=a, p2=b)


def cap(ref: str, value: str, role: str, a: str, b: str = "GND") -> Data:
    return part(ref, "Device:C", value, C0603, f"{value} 0603", role, p1=a, p2=b)


def bulk(ref: str, value: str, role: str, a: str, b: str = "GND") -> Data:
    return part(ref, "Device:C_Polarized", value, "Capacitor_SMD:CP_Elec_8x10",
                f"{value} aluminium electrolytic", role, p1=a, p2=b)


def led(ref: str, anode: str, cathode: str = "GND") -> Data:
    return part(ref, "Device:LED", "GREEN", LED0603, "LTST-C190GKT", "indicator",
                p1=cathode, p2=anode)


def header(ref: str, role: str, *nets: str) -> Data:
    count = len(nets)
    return part(ref, f"Connector_Generic:Conn_01x0{count}", role, HEADER.format(count),
                f"TSW-10{count}-07-G-S", role, **{f"p{i}": n for i, n in enumerate(nets, 1)})


def circuit(project_id: str, parts: list[Data], driven: tuple[str, ...],
            volts: dict[str, float], amps: dict[str, float]) -> Data:
    return {"project_id": project_id, "title": project_id, "user_request": "fault injection",
            "width_mm": 60.0, "height_mm": 40.0,
            "profile": DEFAULT_PCB_RULE_PROFILE.model_dump(mode="json"), "parts": parts,
            "driven_power_nets": driven, "net_voltages": volts, "net_currents": amps}


def usb_stm32() -> Data:
    """USB-C sink, polyfuse, ESD array, 3.3 V LDO, STM32F103 with a 16 MHz crystal."""
    supply = {f"p{n}": "+3V3" for n in (1, 9, 24, 36, 48)}
    ground = {f"p{n}": "GND" for n in (8, 23, 35, 47)}
    return circuit("usb-stm32", [
        part("J1", "Connector:USB_C_Receptacle_USB2.0_16P", "USB-C",
             "Connector_USB:USB_C_Receptacle_GCT_USB4105-xx-A_16P_TopMnt_Horizontal",
             "USB4105-GF-A", "USB-C sink", pA1="GND", pA12="GND", pB1="GND", pB12="GND",
             pSH="GND", pA4="VBUS", pA9="VBUS", pB4="VBUS", pB9="VBUS", pA5="CC1", pB5="CC2",
             pA6="USB_DP", pB6="USB_DP", pA7="USB_DM", pB7="USB_DM"),
        res("R1", "5.1k", "CC1 Rd", "CC1", "GND"), res("R2", "5.1k", "CC2 Rd", "CC2", "GND"),
        part("F1", "Device:Polyfuse", "500mA", "Fuse:Fuse_1206_3216Metric",
             "1206L050YR", "input fuse", p1="VBUS", p2="+5V"),
        part("U3", "Power_Protection:USBLC6-2SC6", "USBLC6-2SC6",
             "Package_TO_SOT_SMD:SOT-23-6", "USBLC6-2SC6", "USB ESD protection",
             p1="USB_DP", p6="USB_DP", p3="USB_DM", p4="USB_DM", p2="GND", p5="VBUS"),
        part("U1", "Regulator_Linear:AP2112K-3.3", "AP2112K-3.3",
             "Package_TO_SOT_SMD:SOT-23-5", "AP2112K-3.3TRG1", "3.3 V regulator",
             p1="+5V", p2="GND", p3="+5V", p5="+3V3"),
        cap("C1", "1uF 25V X7R", "regulator input capacitor", "+5V"),
        cap("C2", "10uF 10V X5R", "regulator output capacitor", "+3V3"),
        part("U2", "MCU_ST_STM32F1:STM32F103C8Tx", "STM32F103C8T6",
             "Package_QFP:LQFP-48_7x7mm_P0.5mm", "STM32F103C8T6", "microcontroller",
             **supply, **ground, p5="OSC_IN", p6="OSC_OUT", p7="NRST", p18="LED_DRV",
             p30="UART_TX", p31="UART_RX", p32="USB_DM", p33="USB_DP", p34="SWDIO",
             p37="SWCLK", p44="BOOT0"),
        *(cap(f"C{n}", "100n 25V X7R", "MCU decoupling", "+3V3") for n in range(3, 8)),
        cap("C8", "100n 25V X7R", "reset capacitor", "NRST"),
        res("R3", "10k", "reset pull-up", "+3V3", "NRST"),
        res("R4", "10k", "BOOT0 pull-down", "BOOT0", "GND"),
        res("R6", "1.5k", "USB full-speed pull-up", "+3V3", "USB_DP"),
        part("Y1", "Device:Crystal_GND24", "16MHz", "Crystal:Crystal_SMD_3225-4Pin_3.2x2.5mm",
             "ABM8-16.000MHZ-B2-T", "main clock", p1="OSC_IN", p3="OSC_OUT", p2="GND",
             p4="GND"),
        cap("C9", "27p 50V C0G", "crystal load capacitor", "OSC_IN"),
        cap("C10", "27p 50V C0G", "crystal load capacitor", "OSC_OUT"),
        res("R5", "330", "LED current limit", "LED_DRV", "LED_A"), led("D2", "LED_A"),
        header("J2", "SWD", "+3V3", "SWDIO", "SWCLK", "GND"),
        header("J3", "UART", "GND", "UART_TX", "UART_RX"),
    ], ("VBUS", "+5V", "GND"), {"VBUS": 5.0}, {"+3V3": 0.15})


def esp32_i2c() -> Data:
    """5 V input, AMS1117, ESP32-C3 module, two I2C sensors and a USB-UART bridge."""
    return circuit("esp32-i2c", [
        header("J1", "5V input", "+5V", "GND"),
        part("U1", "Regulator_Linear:AMS1117-3.3", "AMS1117-3.3",
             "Package_TO_SOT_SMD:SOT-223-3_TabPin2", "AMS1117-3.3", "3.3 V regulator",
             p1="GND", p2="+3V3", p3="+5V"),
        cap("C1", "10uF 25V X5R", "regulator input capacitor", "+5V"),
        part("C2", "Device:C", "22uF 10V tantalum", "Capacitor_SMD:C_1206_3216Metric",
             "TAJA226K010RNJ", "regulator output capacitor", p1="+3V3", p2="GND"),
        part("U2", "RF_Module:ESP32-C3-WROOM-02", "ESP32-C3-WROOM-02",
             "RF_Module:ESP32-C3-WROOM-02", "ESP32-C3-WROOM-02", "WiFi microcontroller",
             p1="+3V3", p9="GND", p19="GND", p2="EN", p3="SDA", p4="SCL", p5="ALERT_N",
             p7="IO8", p8="IO9", p16="IO2", p11="ESP_RXD", p12="ESP_TXD"),
        cap("C3", "10uF 10V X5R", "module bulk", "+3V3"),
        cap("C4", "100n 25V X7R", "module decoupling", "+3V3"),
        res("R1", "10k", "enable pull-up", "+3V3", "EN"),
        cap("C5", "1uF 16V X7R", "enable delay", "EN"),
        res("R2", "10k", "IO8 strap", "+3V3", "IO8"),
        res("R3", "10k", "IO9 boot strap", "+3V3", "IO9"),
        res("R4", "10k", "IO2 strap", "+3V3", "IO2"),
        part("SW1", "Switch:SW_Push", "BOOT", "Button_Switch_THT:SW_PUSH_6mm", "B3F-1000",
             "boot button", p1="IO9", p2="GND"),
        part("U3", "Sensor_Humidity:SHT31-DIS", "SHT31-DIS",
             "Sensor_Humidity:Sensirion_DFN-8-1EP_2.5x2.5mm_P0.5mm_EP1.1x1.7mm", "SHT31-DIS",
             "humidity sensor", p1="SDA", p2="GND", p4="SCL", p5="+3V3", p6="+3V3", p7="GND",
             p8="GND", p9="GND"),
        cap("C6", "100n 25V X7R", "sensor decoupling", "+3V3"),
        part("U5", "Sensor_Temperature:LM75B", "LM75BD",
             "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm", "LM75BD", "temperature sensor",
             p1="SDA", p2="SCL", p3="ALERT_N", p4="GND", p5="GND", p6="GND", p7="GND",
             p8="+3V3"),
        cap("C7", "100n 25V X7R", "sensor decoupling", "+3V3"),
        res("R5", "4.7k", "I2C SDA pull-up", "+3V3", "SDA"),
        res("R6", "4.7k", "I2C SCL pull-up", "+3V3", "SCL"),
        res("R7", "10k", "alert pull-up", "+3V3", "ALERT_N"),
        part("U4", "Interface_USB:CH340N", "CH340N",
             "Package_SO:JEITA_SOIC-8_3.9x4.9mm_P1.27mm", "CH340N", "USB to UART bridge",
             p1="USB_DP", p2="USB_DM", p3="GND", p5="+3V3", p6="ESP_RXD", p7="ESP_TXD",
             p8="+3V3"),
        cap("C8", "100n 25V X7R", "bridge decoupling", "+3V3"),
        header("J2", "USB data", "GND", "USB_DP", "USB_DM"),
    ], ("+5V", "GND"), {}, {"+3V3": 0.4})


def relay_driver() -> Data:
    """ATtiny84A switching a 5 V relay coil through a logic-level MOSFET."""
    return circuit("relay-driver", [
        header("J1", "5V input", "VIN_5V", "GND"),
        part("F1", "Device:Polyfuse", "500mA", "Fuse:Fuse_1206_3216Metric", "1206L050YR",
             "input fuse", p1="VIN_5V", p2="+5V"),
        bulk("C1", "47uF 16V", "input bulk", "+5V"),
        part("U1", "MCU_Microchip_ATtiny:ATtiny84A-SS", "ATtiny84A",
             "Package_SO:SOIC-14_3.9x8.7mm_P1.27mm", "ATtiny84A-SSU", "microcontroller",
             p1="+5V", p14="GND", p4="RESET", p13="RELAY_DRV", p12="LED_DRV", p11="CTRL_IN"),
        cap("C2", "100n 25V X7R", "MCU decoupling", "+5V"),
        res("R3", "10k", "reset pull-up", "+5V", "RESET"),
        res("R1", "100", "gate series resistor", "RELAY_DRV", "GATE"),
        res("R2", "100k", "gate pull-down", "GATE", "GND"),
        part("Q1", "Transistor_FET:AO3400A", "AO3400A", SOT23, "AO3400A", "coil switch",
             p1="GATE", p2="GND", p3="COIL_LOW"),
        part("K1", "Relay:G5LE-1", "G5LE-1 DC5", "Relay_THT:Relay_SPDT_Omron-G5LE-1",
             "G5LE-1 DC5", "relay", p2="+5V", p5="COIL_LOW", p1="COM", p3="NO", p4="NC"),
        part("D1", "Diode:1N4148W", "1N4148W", "Diode_SMD:D_SOD-123", "1N4148W-7-F",
             "coil flyback diode", p1="+5V", p2="COIL_LOW"),
        header("J2", "relay contacts", "COM", "NO", "NC"),
        header("J3", "control input", "CTRL_IN", "GND"),
        res("R5", "10k", "control input pull-down", "CTRL_IN", "GND"),
        res("R4", "1k", "LED current limit", "LED_DRV", "LED_A"), led("D2", "LED_A"),
    ], ("VIN_5V", "+5V", "GND"), {"VIN_5V": 5.0}, {"+5V": 0.12})


def buck_5v() -> Data:
    """LM2596S-ADJ, 12 V to 5 V at 2 A."""
    return circuit("buck-5v", [
        header("J1", "12V input", "VIN_12V", "GND"),
        part("F1", "Device:Fuse", "3A", "Fuse:Fuse_1206_3216Metric", "0466003.NR",
             "input fuse", p1="VIN_12V", p2="+12V"),
        bulk("C1", "470uF 35V", "input bulk", "+12V"),
        cap("C2", "1uF 50V X7R", "input bypass", "+12V"),
        part("U1", "Regulator_Switching:LM2596S-ADJ", "LM2596S-ADJ",
             "Package_TO_SOT_SMD:TO-263-5_TabPin3", "LM2596S-ADJ", "buck controller",
             p1="+12V", p2="SW", p3="GND", p4="FB", p5="GND"),
        part("D1", "Device:D_Schottky", "SS34", "Diode_SMD:D_SMA", "SS34", "catch diode",
             p1="SW", p2="GND"),
        part("L1", "Device:L", "33uH", "Inductor_SMD:L_Bourns_SRP1050WA", "SRP1050WA-330M",
             "buck inductor", p1="SW", p2="+5V"),
        bulk("C3", "330uF 16V", "output bulk", "+5V"),
        res("R1", "1k", "feedback lower", "FB", "GND"),
        res("R2", "3.09k", "feedback upper", "+5V", "FB"),
        res("R3", "1k", "LED current limit", "+5V", "LED_A"), led("D2", "LED_A"),
        header("J2", "5V output", "+5V", "GND"),
    ], ("VIN_12V", "+12V", "GND"), {"VIN_12V": 12.0}, {"+5V": 2.0})


def opamp_preamp() -> Data:
    """Single-supply AC-coupled non-inverting amplifier (gain 11) with an RC output filter."""
    return circuit("opamp-preamp", [
        header("J1", "5V input", "+5V", "GND"), header("J2", "signal input", "SIG_IN", "GND"),
        header("J3", "signal output", "SIG_OUT", "GND"),
        part("U1", "Amplifier_Operational:MCP6001-OT", "MCP6001",
             "Package_TO_SOT_SMD:SOT-23-5", "MCP6001T-I/OT", "amplifier",
             p1="AMP_OUT", p2="GND", p3="INP", p4="INN", p5="+5V"),
        cap("C1", "100n 25V X7R", "supply decoupling", "+5V"),
        cap("C2", "1uF 25V", "input DC block", "SIG_IN", "INP"),
        res("R1", "100k", "mid-supply upper", "+5V", "VMID"),
        res("R2", "100k", "mid-supply lower", "VMID", "GND"),
        cap("C3", "10uF 16V", "mid-supply bypass", "VMID"),
        res("R3", "100k", "input bias", "VMID", "INP"),
        res("R4", "10k", "feedback", "AMP_OUT", "INN"),
        res("R5", "1k", "gain set", "INN", "GAIN"),
        cap("C4", "10uF 16V", "gain DC block", "GAIN"),
        res("R6", "1k", "output RC", "AMP_OUT", "SIG_OUT"),
        cap("C5", "10n 50V C0G", "output RC", "SIG_OUT"),
    ], ("+5V", "GND"), {}, {})


SYNTHETIC: dict[str, Callable[[], Data]] = {
    "usb-stm32": usb_stm32, "esp32-i2c": esp32_i2c, "relay-driver": relay_driver,
    "buck-5v": buck_5v, "opamp-preamp": opamp_preamp,
}

# --- faults: edits of a private copy of the specification ------------------------------


def _find(data: Data, ref: str) -> Data:
    return next(p for p in data["parts"] if p["reference"] == ref)


def _rename(data: Data, old: str, new: str) -> None:
    for p in data["parts"]:
        p["pins"] = {k: new if n == old else n for k, n in p["pins"].items()}
    for name in ("net_voltages", "net_currents"):
        data[name] = {new if n == old else n: v for n, v in data[name].items()}
    data["driven_power_nets"] = [new if n == old else n for n in data["driven_power_nets"]]


def swap(ref: str, first: str, second: str) -> Edit:
    def edit(data: Data) -> None:
        pins = _find(data, ref)["pins"]
        pins[first], pins[second] = pins[second], pins[first]
    return edit


def wire(ref: str, **nets: str | None) -> Edit:
    def edit(data: Data) -> None:
        pins = _find(data, ref)["pins"]
        for key, net in nets.items():
            if key[1:] not in pins:
                raise ValueError(f"{ref} has no pin {key[1:]}")
            pins[key[1:]] = net
    return edit


def remove(*refs: str) -> Edit:
    def edit(data: Data) -> None:
        for ref in refs:
            data["parts"].remove(_find(data, ref))
    return edit


def bypass(ref: str) -> Edit:
    """Leave a two-terminal part out and wire straight through."""
    def edit(data: Data) -> None:
        a, b = _find(data, ref)["pins"].values()
        data["parts"].remove(_find(data, ref))
        power = {"GND", "+5V", "+12V", "+3V3"}
        _rename(data, *((a, b) if b in power or a not in power else (b, a)))
    return edit


def change(ref: str, **fields: str) -> Edit:
    """Another value or identity; a new value also replaces the MPN that stated the old one."""
    def edit(data: Data) -> None:
        target = _find(data, ref)
        if "value" in fields and "mpn" not in fields:
            target["mpn"] = f"{fields['value']} variant"
        target.update(fields)
    return edit


def rename(old: str, new: str) -> Edit:
    return lambda data: _rename(data, old, new)


def load(net: str, amps: float) -> Edit:
    return lambda data: data["net_currents"].update({net: amps})


def build(data: Data, edits: Iterable[Edit] = ()) -> Spec:
    """Apply the edits to a copy and validate it with production's own model."""
    data = json.loads(json.dumps(data))
    for edit in edits:
        edit(data)
    nets = {n for p in data["parts"] for n in p["pins"].values() if n}
    # Declarations about a net the fault removed go with it, as an author would do.
    for name in ("net_voltages", "net_currents"):
        data[name] = {n: v for n, v in data.get(name, {}).items() if n in nets}
    data["driven_power_nets"] = sorted({n for n in data["driven_power_nets"] if n in nets})
    used = {p[kind] for p in data["parts"] for kind in ("symbol", "footprint")}
    data["asset_pins"] = [a for a in data.get("asset_pins", ()) if a["library_id"] in used]
    return Spec.model_validate(data)


@dataclass(frozen=True)
class FaultClass:
    danger: int  # 5 destroys the board or worse, 4 destroys a part, 3 dead, 2 marginal, 1 minor
    rules: tuple[str, ...]  # rules that name this very fault when they fire
    # Why a miss happens: "rule" (none exists), "narrow" (one exists but does not cover this),
    # "data" (the fact is not in the specification or on a card) or "rule+data".
    cause: str
    why: str


# The reasons describe the checks before rules 7.24-7.32 were written from this study.
CLASSES = {
    "led_reversed": FaultClass(3, ("7.27",), "rule", "no polarity rule for LEDs"),
    "led_resistor_missing": FaultClass(4, ("7.27",), "rule", "no LED current rule"),
    "led_resistor_0_ohm": FaultClass(4, ("7.27",), "rule", "no LED current rule"),
    "led_resistor_10x_small": FaultClass(4, ("7.27",), "rule", "no LED current rule"),
    "led_resistor_10x_big": FaultClass(1, (), "rule", "no LED current rule"),
    "power_diode_reversed": FaultClass(5, ("7.27",), "rule", "no rail-to-ground diode path rule"),
    "flyback_or_catch_diode_missing": FaultClass(
        4, ("7.28",), "rule", "7.22 looks for the catch diode but reports its absence as "
        "coverage only; no rule covers relay coils"),
    "ic_power_pins_swapped": FaultClass(5, ("7.24",), "rule", "no rule compares a supply or ground "
                                        "pin's role with the net it is on"),
    "regulator_in_out_swapped": FaultClass(
        5, ("7.20", "7.26"), "rule", "same missing pin-role rule"),
    "ic_signal_pins_swapped": FaultClass(3, (), "rule+data", "needs functional intent"),
    "bus_lines_swapped": FaultClass(3, ("7.12",), "data", "MCU pin name carries no bus role"),
    "uart_tx_to_tx": FaultClass(3, ("7.12", "7.31"), "narrow", "7.12 has no TX/RX pair"),
    "transistor_pins_swapped": FaultClass(
        4, ("7.29",), "rule", "no rule on D/S, B/E or C/E orientation"),
    "i2c_pullup_missing": FaultClass(3, ("7.9",), "rule", ""),
    "i2c_pullup_wrong_value": FaultClass(2, ("7.9",), "rule", ""),
    "open_drain_pullup_missing": FaultClass(3, ("7.10",), "rule", ""),
    "input_pull_resistor_missing": FaultClass(
        3, ("7.17", "7.25"), "narrow",
        "7.17 needs a capacitor on the net and trusts any passive pin"),
    "decoupling_one_cap_missing": FaultClass(
        2, ("7.15",), "narrow", "7.15 counts capacitors per net, not per IC"),
    "decoupling_all_missing": FaultClass(2, ("7.15",), "rule", ""),
    "capacitor_voltage_too_low": FaultClass(4, ("7.13",), "data", "net voltage not declared"),
    "electrolytic_reversed": FaultClass(5, ("7.13",), "data", "voltage of the net unknown"),
    "regulator_output_cap_too_small": FaultClass(3, ("7.20",), "data", "no cout_min on card"),
    "timing_or_filter_value_wrong": FaultClass(3, (), "rule+data", "no target value is declared"),
    "timing_cap_class2": FaultClass(2, ("7.14",), "rule", ""),
    "gate_pulldown_missing": FaultClass(
        4, ("7.16",), "narrow", "7.16 ignores a gate driven from a connector"),
    "gate_resistor_missing": FaultClass(1, (), "rule", "no gate series resistor rule"),
    "reset_pin_floating": FaultClass(3, ("7.25",), "rule", "no rule on inputs left open"),
    "boot_strap_floating": FaultClass(3, ("7.25",), "rule+data", "no strap-pin data or rule"),
    "enable_pin_floating": FaultClass(3, ("7.25",), "rule", "no rule on inputs left open"),
    "unused_cmos_input_floating": FaultClass(2, ("7.25",), "rule", "no rule on inputs left open"),
    "outputs_shorted_together": FaultClass(4, ("7.26",), "rule", "no driver-conflict rule"),
    "output_tied_to_rail": FaultClass(4, ("7.26",), "rule", "no driver-conflict rule"),
    "supply_above_maximum": FaultClass(5, ("7.20",), "data", "no card, or voltage not declared"),
    "feedback_divider_wrong": FaultClass(
        5, ("7.30",), "rule", "card has vref_v but no rule computes V_out from the divider"),
    "wrong_pinout_variant": FaultClass(
        4, (), "rule+data", "an MPN foreign to its symbol is only recorded in 'cards'"),
    "supplies_tied_together": FaultClass(
        5, ("7.26",), "rule", "no rule finds a regulator whose input and output share a net"),
    "rail_shorted_to_ground": FaultClass(
        5, ("7.26",), "rule", "no rule finds a grounded power output"),
    "ground_pin_missing": FaultClass(4, ("7.24",), "rule", "open power pins are not checked"),
    "supply_pin_missing": FaultClass(3, ("7.24",), "rule", "open power pins are not checked"),
    "cc_resistor_missing": FaultClass(3, ("7.8",), "rule", ""),
    "cc_lines_tied": FaultClass(3, ("7.8",), "rule", ""),
    "cc_resistor_wrong_value": FaultClass(3, ("7.8",), "rule", ""),
    "crystal_caps_wrong": FaultClass(2, ("7.11",), "data", "crystal has no card, so C_L unknown"),
    "crystal_cap_missing": FaultClass(2, ("7.11",), "rule", ""),
    "resistor_over_power": FaultClass(5, ("7.27",), "rule", "no resistor dissipation rule"),
    "missing_fuse": FaultClass(3, (), "rule", "no input protection rule"),
    "base_resistor_missing": FaultClass(4, ("7.29",), "rule", "no base current rule"),
    "connector_power_swapped": FaultClass(
        5, (), "data", "connector pins carry no expected polarity"),
    "signal_above_input_rating": FaultClass(4, ("7.19",), "data", "receiver supply unknown"),
    "inductor_undersized": FaultClass(4, ("7.22",), "data", "inductor has no card"),
    "regulator_overloaded": FaultClass(4, ("7.21", "7.23"), "data", "load not declared"),
    "opamp_bias_missing": FaultClass(3, ("7.17",), "rule", ""),
    "opamp_feedback_missing": FaultClass(3, ("7.25",), "rule", "no feedback-path rule"),
}


@dataclass(frozen=True)
class Fault:
    kind: str
    circuit: str
    what: str
    edits: tuple[Edit, ...]
    cause: str = ""  # overrides the class when this instance is missed for another reason


def _faults() -> tuple[Fault, ...]:
    found: list[Fault] = []

    def add(kind: str, name: str, what: str, *edits: Edit, cause: str = "") -> None:
        found.append(Fault(kind, name, what, edits, cause))

    loom, clock, corner = "signalloom16", "logicbridge555", "cornerstep"
    fet, orbit, atmega, divider = "powerswitch12v", "orbitleaf", "mcutrial", "attenuleaf"
    usb, esp, relay, buck, amp = SYNTHETIC

    for name, ref in ((loom, "D1"), (clock, "D1"), (usb, "D2"), (relay, "D2")):
        add("led_reversed", name, f"{ref} reversed", swap(ref, "1", "2"))
    for name, ref in ((loom, "R1"), (clock, "R3"), (usb, "R5")):
        add("led_resistor_missing", name, f"{ref} left out, LED wired direct", bypass(ref))
    for name, ref in ((loom, "R1"), (atmega, "R5"), (relay, "R4")):
        add("led_resistor_0_ohm", name, f"{ref} = 0 ohm", change(ref, value="0"))
    for name, ref, value in ((atmega, "R5", "100"), (usb, "R5", "33"), (corner, "R4", "180")):
        add("led_resistor_10x_small", name, f"{ref} = {value} ohm", change(ref, value=value))
    for name, ref, value in ((loom, "R1", "22k"), (usb, "R5", "3.3k")):
        add("led_resistor_10x_big", name, f"{ref} = {value}", change(ref, value=value))

    add("power_diode_reversed", relay, "flyback diode D1 reversed", swap("D1", "1", "2"))
    add("power_diode_reversed", buck, "catch diode D1 reversed", swap("D1", "1", "2"))
    add("flyback_or_catch_diode_missing", relay, "no diode across the coil", remove("D1"))
    add("flyback_or_catch_diode_missing", buck, "no catch diode", remove("D1"))

    for name, ref, vcc, gnd in ((loom, "U1", "16", "8"), (clock, "U1", "8", "1"),
                                (usb, "U1", "1", "2"), (amp, "U1", "5", "2"),
                                (esp, "U3", "5", "8")):
        add("ic_power_pins_swapped", name, f"{ref} supply and ground pins swapped",
            swap(ref, vcc, gnd))
    for name, ref, vin, vout in ((atmega, "U2", "3", "2"), (usb, "U1", "1", "5"),
                                 (esp, "U1", "3", "2")):
        add("regulator_in_out_swapped", name, f"{ref} input and output swapped",
            swap(ref, vin, vout))
    for name, ref, a, b, what in (
        (loom, "U1", "11", "12", "shift and latch clocks swapped"),
        (clock, "U1", "2", "7", "TRIG and DISCH swapped"),
        (corner, "U2", "14", "15", "clock and reset swapped"),
        (amp, "U1", "3", "4", "op-amp + and - swapped"),
    ):
        add("ic_signal_pins_swapped", name, f"{ref} {what}", swap(ref, a, b))
    add("bus_lines_swapped", esp, "SDA/SCL swapped at SHT31", swap("U3", "1", "4"))
    add("bus_lines_swapped", usb, "D+/D- swapped at the STM32", swap("U2", "32", "33"))
    add("bus_lines_swapped", atmega, "SDA/SCL swapped at the header", swap("J3", "3", "4"))
    add("uart_tx_to_tx", esp, "bridge TXD wired to ESP32 TXD", swap("U4", "6", "7"))
    add("uart_tx_to_tx", usb, "TX/RX swapped at the MCU", swap("U2", "30", "31"), cause="data")
    for name, ref, a, b, what in (
        (fet, "Q1", "2", "3", "drain/source"), (relay, "Q1", "2", "3", "drain/source"),
        (orbit, "Q1", "1", "2", "base/emitter"), (corner, "Q1", "1", "3", "emitter/collector"),
    ):
        add("transistor_pins_swapped", name, f"{ref} {what} swapped", swap(ref, a, b))

    add("i2c_pullup_missing", esp, "no SDA pull-up", remove("R5"))
    add("i2c_pullup_missing", esp, "no I2C pull-ups at all", remove("R5", "R6"))
    add("i2c_pullup_missing", atmega, "no SDA pull-up (bus leaves the board)", remove("R3"))
    add("i2c_pullup_wrong_value", esp, "SDA pull-up 47 ohm", change("R5", value="47"))
    add("i2c_pullup_wrong_value", esp, "SDA pull-up 470k", change("R5", value="470k"))
    add("open_drain_pullup_missing", esp, "no pull-up on LM75B O.S.", remove("R7"))
    add("input_pull_resistor_missing", loom, "no pull-up on BLANK", remove("R17"))
    add("input_pull_resistor_missing", corner, "no pull-down on counter RESET", remove("R3"))
    add("input_pull_resistor_missing", atmega, "no pull-up on the user button", remove("R2"))
    add("input_pull_resistor_missing", relay, "no pull-down on CTRL_IN", remove("R5"))

    for name, ref in ((loom, "C1"), (clock, "C3"), (corner, "C4"), (esp, "C6"), (usb, "C3")):
        add("decoupling_one_cap_missing", name, f"no {ref}", remove(ref))
    for name, refs in ((loom, ("C1", "C2", "C3")), (corner, ("C3", "C4", "C5")),
                       (amp, ("C1",)), (relay, ("C1", "C2"))):
        add("decoupling_all_missing", name, f"no {', '.join(refs)}", remove(*refs))
    for name, ref, value in ((loom, "C1", "100n 4V X7R"), (usb, "C1", "1uF 4V X5R"),
                             (buck, "C1", "470uF 10V"), (atmega, "C1", "10uF 6.3V"),
                             (orbit, "C1", "47uF 4V")):
        add("capacitor_voltage_too_low", name, f"{ref} = {value}", change(ref, value=value))
    for name, ref in ((loom, "C3"), (corner, "C5"), (buck, "C1"), (buck, "C3"), (orbit, "C1")):
        add("electrolytic_reversed", name, f"{ref} reversed", swap(ref, "1", "2"))
    add("electrolytic_reversed", clock, "C1 reversed: + on GND", swap("C1", "1", "2"),
        cause="narrow")  # wrong whatever the voltage of the other net, on a positive-only board
    add("regulator_output_cap_too_small", esp, "C2 = 1uF on the AMS1117 (all others removed)",
        change("C2", value="1uF 10V tantalum"), remove("C3"))
    add("regulator_output_cap_too_small", buck, "C3 = 1uF", change("C3", value="1uF 16V"))
    add("regulator_output_cap_too_small", atmega, "C2 = 1uF on the AMS1117-5.0",
        change("C2", value="1uF 10V"))
    add("timing_or_filter_value_wrong", clock, "C1 47u -> 47n", change("C1", value="47n 16V"))
    add("timing_or_filter_value_wrong", clock, "R1 10k -> 0 ohm (DISCH shorts +5V)",
        change("R1", value="0"), cause="rule")
    add("timing_or_filter_value_wrong", divider, "R1 9.1k -> 91k", change("R1", value="91k"))
    add("timing_or_filter_value_wrong", amp, "R4 10k -> 1M", change("R4", value="1M"))
    add("timing_cap_class2", usb, "crystal capacitors X7R", change("C9", value="27p 50V X7R"),
        change("C10", value="27p 50V X7R"))
    add("timing_cap_class2", corner, "timing capacitor X5R", change("C1", value="1uF 16V X5R"))

    add("gate_pulldown_missing", fet, "no R2", remove("R2"))
    add("gate_pulldown_missing", relay, "no R2", remove("R2"))
    add("gate_resistor_missing", fet, "R1 bypassed", bypass("R1"))
    add("gate_resistor_missing", relay, "R1 bypassed", bypass("R1"))

    add("reset_pin_floating", loom, "U1 SRCLR open", wire("U1", p10=None))
    add("reset_pin_floating", clock, "U1 RESET open", wire("U1", p4=None))
    add("reset_pin_floating", usb, "NRST open, no pull-up", wire("U2", p7=None),
        remove("R3", "C8"))
    add("reset_pin_floating", esp, "SHT31 RESET open", wire("U3", p6=None))
    add("reset_pin_floating", atmega, "no reset pull-up, button only", remove("R1"))
    add("boot_strap_floating", usb, "BOOT0 open, no pull-down", wire("U2", p44=None),
        remove("R4"))
    add("boot_strap_floating", esp, "IO8 open", wire("U2", p7=None), remove("R2"))
    add("boot_strap_floating", esp, "IO2 open", wire("U2", p16=None), remove("R4"))
    add("enable_pin_floating", usb, "AP2112 EN open", wire("U1", p3=None))
    add("enable_pin_floating", esp, "ESP32 EN open", wire("U2", p2=None), remove("R1", "C5"))
    add("enable_pin_floating", buck, "LM2596 ON/OFF open", wire("U1", p5=None))
    add("enable_pin_floating", loom, "U1 OE open", wire("U1", p13=None))
    add("unused_cmos_input_floating", loom, "U1 SER open", wire("U1", p14=None),
        remove("R20", "J7"))
    add("unused_cmos_input_floating", corner, "CD4022 CKEN open", wire("U2", p13=None))
    add("unused_cmos_input_floating", esp, "LM75B address pins open",
        wire("U5", p5=None, p6=None, p7=None))

    add("outputs_shorted_together", loom, "U1 QA tied to QB", rename("Q1", "Q0"))
    add("outputs_shorted_together", loom, "U1 QA tied to U2 QA", rename("Q8", "Q0"))
    add("outputs_shorted_together", corner, "U2 Q0 tied to Q1", rename("COUNT1", "COUNT0"))
    add("outputs_shorted_together", corner, "555 output tied to U2 Q0",
        rename("COUNT0", "CLOCK"))
    add("output_tied_to_rail", clock, "555 OUT on +5V", rename("OUT", "+5V"))
    add("output_tied_to_rail", loom, "U1 QA on GND", rename("Q0", "GND"))
    add("output_tied_to_rail", amp, "op-amp output on GND", rename("AMP_OUT", "GND"))

    add("supply_above_maximum", usb, "AP2112 (6 V max) fed 12 V", rename("+5V", "+12V"),
        lambda d: d["net_voltages"].update(VBUS=12.0),
        change("C1", value="1uF 50V X7R"))
    add("supply_above_maximum", esp, "AMS1117 (15 V max) fed 24 V", rename("+5V", "+24V"),
        change("C1", value="10uF 50V X5R"))
    add("supply_above_maximum", buck, "LM2596 (40 V max) fed 48 V", rename("+12V", "+48V"),
        rename("VIN_12V", "VIN_48V"), lambda d: d["net_voltages"].update(VIN_48V=48.0),
        change("C1", value="470uF 100V"), change("C2", value="1uF 100V X7R"))
    add("supply_above_maximum", relay, "ATtiny84A (5.5 V max) on 12 V", rename("+5V", "+12V"),
        lambda d: d["net_voltages"].update(VIN_5V=12.0), change("C1", value="47uF 35V"))
    add("supply_above_maximum", loom, "SN74HC595PWR (6 V max) on 12 V", rename("+5V", "+12V"),
        lambda d: d["net_voltages"].update({"+12V": 12.0}), change("C3", value="47u 35V"))
    add("supply_above_maximum", clock, "NE555DR (16 V max) on 24 V", rename("+5V", "+24V"),
        change("C4", value="47u 50V"))
    add("supply_above_maximum", atmega, "AMS1117-5.0 (15 V max) fed 24 V",
        change("J1", value="VIN 24V"), change("C1", value="10uF 50V"))
    add("supply_above_maximum", esp, "ESP32-C3 (3.6 V max) on +5V", wire("U2", p1="+5V"))

    add("feedback_divider_wrong", buck, "R2 3.09k -> 6.2k (8.9 V out)",
        change("R2", value="6.2k"))
    add("feedback_divider_wrong", buck, "R1 and R2 exchanged (1.6 V out)",
        change("R1", value="3.09k"), change("R2", value="1k"))
    add("timing_or_filter_value_wrong", divider, "R2 1k -> 2k", change("R2", value="2k"))
    add("wrong_pinout_variant", esp, "HT7533-1 (GND-IN-OUT) bought for the AMS1117 symbol",
        change("U1", mpn="HT7533-1", value="HT7533-1"))
    add("wrong_pinout_variant", esp, "HT75xx symbol placed on AMS1117 wiring",
        change("U1", mpn="HT7533-1", value="HT7533-1",
               symbol="Regulator_Linear:HT75xx-1-SOT89",
               footprint="Package_TO_SOT_SMD:SOT-89-3"))
    add("wrong_pinout_variant", amp, "MCP6001U part on the MCP6001 symbol",
        change("U1", mpn="MCP6001UT-I/OT", value="MCP6001U"))

    add("supplies_tied_together", usb, "+5V tied to +3V3", rename("+5V", "+3V3"))
    add("supplies_tied_together", esp, "+3V3 tied to +5V", rename("+3V3", "+5V"))
    add("supplies_tied_together", buck, "+12V tied to +5V", rename("+5V", "+12V"))
    add("supplies_tied_together", atmega, "VIN tied to +5V", rename("VIN", "+5V"))
    add("rail_shorted_to_ground", usb, "+3V3 tied to GND", rename("+3V3", "GND"))
    add("rail_shorted_to_ground", buck, "+5V tied to GND", rename("+5V", "GND"))
    for name, ref, pin in ((loom, "U1", "8"), (clock, "U1", "1"), (usb, "U2", "23"),
                           (buck, "U1", "3"), (esp, "U2", "9")):
        add("ground_pin_missing", name, f"{ref} pin {pin} (ground) open",
            wire(ref, **{"p" + pin: None}))
    for name, ref, pin in ((loom, "U2", "16"), (usb, "U2", "9"), (amp, "U1", "5"),
                           (atmega, "U1", "20")):
        add("supply_pin_missing", name, f"{ref} pin {pin} (supply) open",
            wire(ref, **{"p" + pin: None}))

    add("cc_resistor_missing", usb, "no CC1 resistor", remove("R1"))
    add("cc_resistor_missing", usb, "CC1 and CC2 open", remove("R1", "R2"),
        wire("J1", pA5=None, pB5=None))
    add("cc_lines_tied", usb, "CC1 and CC2 share one Rd", remove("R2"), rename("CC2", "CC1"))
    add("cc_resistor_wrong_value", usb, "CC1 Rd = 51k", change("R1", value="51k"))
    add("crystal_caps_wrong", usb, "27p -> 270p, both", change("C9", value="270p 50V C0G"),
        change("C10", value="270p 50V C0G"))
    add("crystal_caps_wrong", atmega, "22pF -> 220pF, both", change("C6", value="220pF"),
        change("C7", value="220pF"))
    add("crystal_caps_wrong", atmega, "one 22pF -> 100pF", change("C6", value="100pF"))
    add("crystal_cap_missing", usb, "no C9", remove("C9"))
    add("crystal_cap_missing", atmega, "no C6 or C7", remove("C6", "C7"))

    add("resistor_over_power", buck, "R3 0603 across 12 V: 100 ohm, about 1 W",
        change("R3", value="100"), wire("R3", p1="+12V"))
    add("resistor_over_power", relay, "R2 0603 pull-down 100 ohm on a 5 V gate, 0.25 W",
        change("R2", value="100"))
    add("resistor_over_power", divider, "R1/R2 91/10 ohm on 24 V, about 5 W",
        change("R1", value="91"), change("R2", value="10"), cause="rule+data")
    for name in (usb, relay, buck):
        add("missing_fuse", name, "F1 bypassed", bypass("F1"))
    add("base_resistor_missing", corner, "R8 bypassed: counter output drives Q1's base",
        bypass("R8"))
    add("base_resistor_missing", orbit, "R7 22k -> 0 ohm", change("R7", value="0"))
    for name in (atmega, relay, buck, corner, esp):
        add("connector_power_swapped", name, "J1 supply and ground swapped",
            swap("J1", "1", "2"))

    add("signal_above_input_rating", esp, "I2C pull-ups to +5V", wire("R5", p1="+5V"),
        wire("R6", p1="+5V"))
    add("signal_above_input_rating", esp, "UART bridge run from 5 V", wire("U4", p5="+5V"),
        wire("U4", p8=None))
    add("signal_above_input_rating", usb, "NRST pulled to +5V", wire("R3", p1="+5V"))
    add("inductor_undersized", buck, "L1 = 1.1 A part without a card",
        change("L1", mpn="SRN4018-330M", value="33uH"))
    add("inductor_undersized", buck, "L1 = 3.3uH", change("L1", value="3.3uH"))
    add("regulator_overloaded", usb, "AP2112 (0.6 A) asked for 0.9 A", load("+3V3", 0.9))
    add("regulator_overloaded", esp, "AMS1117 dropping 12 V at 0.4 A", rename("+5V", "+12V"))
    add("regulator_overloaded", atmega, "AMS1117-5.0 asked for 1.5 A", load("+5V", 1.5))
    add("opamp_bias_missing", amp, "no R3", remove("R3"))
    add("opamp_feedback_missing", amp, "no R4", remove("R4"))
    return tuple(found)


# --- checks ------------------------------------------------------------------------


@dataclass
class Checked:
    raised: str = ""
    report: Data = field(default_factory=dict)


def production_checks(spec: Spec) -> Checked:
    """The checks ``prepare_native_project`` applies before it writes a schematic."""
    try:
        pinned = {a.library_id: resolve_pinned_asset(a) for a in spec.asset_pins
                  if a.kind == "footprint"}
        for p in spec.parts:
            census = set(symbol_pins(symbol(p.symbol)))
            if census != set(p.pins):
                return Checked(raised=f"{p.reference}: incomplete or invalid pin intent")
            if census != pads(p.footprint, pinned.get(p.footprint)):
                return Checked(raised=f"{p.reference}: symbol/footprint pin set mismatch")
        return Checked(report=electrical_report(spec, {p.symbol: symbol(p.symbol)
                                                       for p in spec.parts}))
    except ValueError as error:
        return Checked(raised=str(error))


def dormant_card_findings(spec: Spec) -> set[tuple[str, str]]:
    """Rule 7.4 (card pin contracts), which production's native path never calls."""
    nets: dict[str, list[tuple[str, str]]] = {}
    for p in spec.parts:
        for number, net in p.pins.items():
            if net:
                nets.setdefault(net, []).append((p.reference, number))
    netlist = BoardNetlist((), tuple(BoardNet(n, tuple(v)) for n, v in sorted(nets.items())))
    found = set()
    for p in spec.parts:
        try:
            card = load_card(p.mpn)
        except ComponentCardError:
            continue
        if card.symbol == p.symbol:
            found |= {(f.where, f.evidence) for f in
                      card_contract_findings(card, p.reference, netlist, {"GND": "GND"})}
    return found


# --- KiCad ERC, one sheet per variant ------------------------------------------------

_PITCH_MM = 127.0
_COLUMNS = 8
# This schematic links no project library, which these two checks report; production does.
_ERC_HARNESS = frozenset({"lib_symbol_issues", "lib_symbol_mismatch", "footprint_link_issues"})


def _uid(*parts: object) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "/".join(map(str, parts))))


def _sheet(spec: Spec, index: int, root: str) -> str:
    """Production's labelled stubs: a wire and a net label per pin, or a no-connect flag."""
    page, placed, body = _uid(root, index), [], []
    placed = [(p.symbol, p.reference, p.value, p.footprint, p.pins) for p in spec.parts]
    placed += [("power:PWR_FLAG", f"#FLG{i}", "PWR_FLAG", "", {"1": net})
               for i, net in enumerate(spec.driven_power_nets, 1)]
    for slot, (sid, ref, value, footprint, nets) in enumerate(placed):
        x, y = _PITCH_MM * (1 + slot % _COLUMNS), _PITCH_MM * (1 + slot // _COLUMNS)
        letters, digits = re.match(r"(\D+)(\d+)", ref).groups()  # type: ignore[union-attr]
        unique = f"{letters}{index * 1000 + int(digits)}"
        props = "".join(f"(property {json.dumps(k)} {json.dumps(v)} (at {x:g} {y:g} 0))"
                        for k, v in (("Reference", unique), ("Value", value),
                                     ("Footprint", footprint)))
        body.append(
            f'(symbol (lib_id "{sid}") (at {x:g} {y:g} 0) (unit 1) (in_bom yes) (on_board yes)'
            f' (dnp no) (uuid "{_uid(page, ref)}") {props} (instances (project "faults"'
            f' (path "/{root}/{page}" (reference "{unique}") (unit 1)))))')
        for number, pin in symbol_pins(symbol(sid)).items():
            _, right, up, angle = (_atom(a) for a in _children(pin, "at")[0])
            net = nets[number]
            pose = placed_pin((x, y), (float(right), float(up)), float(angle), 0, net)
            start, end = ("{:g} {:g}".format(*at) for at in (pose.at, pose.stub_end))
            uid = f'(uuid "{_uid(page, ref, number)}")'
            if net is None:
                body.append(f"(no_connect (at {start}) {uid})")
                continue
            body.append(f"(wire (pts (xy {start}) (xy {end})) (stroke (width 0) (type default))"
                        f' (uuid "{_uid(page, ref, number, "wire")}"))')
            body.append(f"(label {json.dumps(net)} (at {end} 0) "
                        f"(effects (font (size 1.27 1.27))) {uid})")
    library = []
    for sid in sorted({sid for sid, *_ in placed}):
        node = [*symbol(sid)]
        node[1] = QuotedString(sid)
        library.append(serialize_sexpr(node))
    return ('(kicad_sch (version 20250114) (generator "pcbsmith") '
            f'(uuid "{_uid(page, "file")}") (paper "A0") (lib_symbols {" ".join(library)})\n'
            + "\n".join(body) + ")\n")


def erc_counts(specs: list[Spec], folder: Path, cli: Path) -> list[Counter[str]]:
    """ERC findings of each variant by type; local labels keep the sheets apart."""
    root = _uid("fault-injection")
    sheets: list[str] = []
    owner: dict[str, int] = {}
    for index, spec in enumerate(specs):
        text = _sheet(spec, index, root)
        owner |= dict.fromkeys(re.findall(r'\(uuid "([^"]+)"\)', text), index)
        (folder / f"v{index}.kicad_sch").write_text(text, encoding="utf-8")
        sheets.append(
            f'(sheet (at {20 + 30 * (index % 20)} {20 + 30 * (index // 20)}) (size 20 20)'
            f' (uuid "{_uid(root, index)}") (property "Sheetname" "v{index}" (at 0 0 0))'
            f' (property "Sheetfile" "v{index}.kicad_sch" (at 0 0 0)) (instances (project'
            f' "faults" (path "/{root}" (page "{index + 2}")))))')
    top = folder / "faults.kicad_sch"
    top.write_text(f'(kicad_sch (version 20250114) (generator "pcbsmith") (uuid "{root}")'
                   f' (paper "A0") (lib_symbols) {" ".join(sheets)} (sheet_instances'
                   ' (path "/" (page "1"))))\n', encoding="utf-8")
    top.with_suffix(".kicad_pro").write_text(_render_project(), encoding="utf-8")
    report = folder / "erc.json"
    result = run_kicad_process((str(cli), "sch", "erc", "--format", "json", "--severity-all",
                                "--output", str(report), str(top)))
    if result.returncode or not report.is_file():
        raise RuntimeError(f"kicad-cli ERC failed: {result.stderr}")
    data = json.loads(report.read_bytes())
    erc_violations(data)  # production's structural check of the report
    counts: list[Counter[str]] = [Counter() for _ in specs]
    evaluated = {s["path"].strip("/") for s in data["sheets"]}
    missing = [i for i in range(len(specs)) if f"v{i}" not in evaluated]
    if missing:
        raise RuntimeError(f"ERC did not evaluate variants {missing}")
    for sheet in data["sheets"]:
        for violation in sheet["violations"]:
            if violation["type"] in _ERC_HARNESS:
                continue
            path = sheet["path"].strip("/")
            # KiCad files label findings under the root sheet; the item says which it is.
            owners = {int(path[1:])} if path else {
                owner[i["uuid"]] for i in violation["items"] if i["uuid"] in owner}
            if len(owners) != 1:
                raise RuntimeError(f"ERC finding belongs to no single variant: {violation}")
            counts[owners.pop()][violation["type"]] += 1
    return counts


# --- experiment ---------------------------------------------------------------------


def _new_findings(clean: Data, broken: Data) -> list[Data]:
    def key(f: Data) -> tuple[str, str, str, str]:
        return f["rule"], f["severity"], f["where"], f["evidence"]

    known = {key(f) for f in clean["findings"]}
    return [f for f in broken["findings"] if key(f) not in known]


def _touched(clean: Spec, broken: Spec) -> set[str]:
    """References and nets that differ between the two specifications."""
    before = {p.reference: p for p in clean.parts}
    after = {p.reference: p for p in broken.parts}
    changed: set[str] = set()
    for ref in before.keys() | after.keys():
        old, new = before.get(ref), after.get(ref)
        if old == new:
            continue
        changed.add(ref)
        a, b = (dict(p.pins) if p else {} for p in (old, new))
        rewired = [k for k in a.keys() | b.keys() if a.get(k) != b.get(k)] or list(a)
        changed |= {n for k in rewired for n in (a.get(k), b.get(k)) if n}
    return changed


def judge(fault: Fault, clean: Spec, broken: Spec, base: Checked, seen: Checked) -> Data:
    kind = CLASSES[fault.kind]
    row: Data = {"circuit": fault.circuit, "class": fault.kind, "fault": fault.what,
                 "danger": kind.danger}
    if seen.raised:
        return {**row, "result": "BLOCKED", "by": ["production exception"],
                "direct": True, "findings": [seen.raised], "miss_cause": ""}
    new = _new_findings(base.report, seen.report)
    severities = {f["severity"] for f in new}
    direct = [f for f in new if f["rule"] in kind.rules]
    result = ("BLOCKED" if "blocker" in severities else
              "WARNED" if "warning" in severities else "MISSED")
    caught = [f for f in new if f["severity"] != "style"]
    # A rule that exists but reports that it lacked a fact for this very subject.
    touched = _touched(clean, broken)
    gaps = [f"{rule} {gap}" for rule in kind.rules
            for gap in seen.report["rules"][rule]["missing"] if gap.split(":")[0] in touched]
    cause = fault.cause or ("data" if gaps else kind.cause)
    return {**row, "result": result, "by": sorted({f"{f['rule']}/{f['severity']}" for f in caught}),
            "direct": bool([f for f in direct if f["severity"] != "style"]),
            "style_hint": sorted({f["rule"] for f in new if f["severity"] == "style"}),
            "findings": [f"{f['rule']} {f['severity']} {f['where']}: {f['evidence']}" for f in new],
            "miss_cause": cause if result == "MISSED" else "", "why": kind.why,
            "coverage_gaps": gaps}


def load_circuits() -> tuple[dict[str, Data], list[str]]:
    circuits, skipped = {}, []
    for name, relative in RETAINED.items():
        path = ROOT / relative
        if not path.is_file():
            skipped.append(f"{name}: {relative} not found")
            continue
        data: Data = Spec.model_validate_json(path.read_bytes()).model_dump(mode="json")
        # Drawing-only fields: they name exact members and play no part in the rules.
        for key in ("readable_sheet", "schematic_presentation"):
            data.pop(key, None)
        data["power_flag_positions"] = {}
        data.setdefault("net_voltages", {})
        data.setdefault("net_currents", {})
        circuits[name] = data
    return circuits | {name: make() for name, make in SYNTHETIC.items()}, skipped


def run(use_erc: bool) -> Data:
    circuits, skipped = load_circuits()
    clean = {name: build(data) for name, data in circuits.items()}
    base = {name: production_checks(spec) for name, spec in clean.items()}
    cleans, rows = [], []
    for name, checked in base.items():
        report = checked.report
        cleans.append({
            "circuit": name, "kind": "retained" if name in RETAINED else "synthetic",
            "parts": len(clean[name].parts), "raised": checked.raised,
            "blockers": report.get("blockers", []),
            "findings": [f"{f['rule']} {f['severity']} {f['where']}: {f['evidence']}"
                         for f in report.get("findings", [])],
            "cards_applied": sum(c["status"] == "reviewed"
                                 for c in report.get("cards", {}).values()),
            "dormant_7.4_findings": sorted(e for _, e in dormant_card_findings(clean[name])),
        })
    bad = [c for c in cleans if c["raised"] or c["blockers"]]
    usable = {c["circuit"] for c in cleans} - {c["circuit"] for c in bad}
    variants: dict[str, list[tuple[Data, Spec]]] = {name: [] for name in usable}
    for fault in _faults():
        if fault.circuit not in usable:
            continue
        broken: Spec | None = None
        try:
            broken = build(circuits[fault.circuit], fault.edits)
            seen = production_checks(broken)
        except ValueError as error:  # pydantic's ValidationError included
            seen = Checked(raised=str(error))
        source = clean[fault.circuit]
        row = judge(fault, source, broken or source, base[fault.circuit], seen)
        rows.append(row)
        if broken is not None:
            row["dormant_7.4"] = sorted(
                e for _, e in dormant_card_findings(broken) - dormant_card_findings(source))
            variants[fault.circuit].append((row, broken))
    cli = find_kicad_cli() if use_erc else None
    if cli is not None:
        names = sorted(usable)
        specs = [s for n in names for s in (clean[n], *(v for _, v in variants[n]))]
        with tempfile.TemporaryDirectory(prefix="fault-erc-") as folder:
            counts = iter(erc_counts(specs, Path(folder), cli.path))
        for name in names:
            first = next(counts)
            next(c for c in cleans if c["circuit"] == name)["erc"] = dict(first)
            for row, _ in variants[name]:
                row["erc_new"] = dict(sorted((next(counts) - first).items()))
    return {"schema_id": "pcbsmith-fault-injection-v1", "erc_run": cli is not None,
            "skipped_circuits": skipped, "clean_circuits": cleans, "faults": rows,
            "summary": summarise(rows)}


def summarise(rows: list[Data]) -> Data:
    def tally(group: list[Data]) -> Data:
        results = Counter(r["result"] for r in group)
        return {"faults": len(group), "blocked": results["BLOCKED"],
                "warned": results["WARNED"], "missed": results["MISSED"],
                "caught_by_a_direct_rule": sum(r["direct"] for r in group),
                "blocked_or_erc": sum(r["result"] == "BLOCKED" or bool(r.get("erc_new"))
                                      for r in group),
                "missed_but_erc_flags": sum(r["result"] == "MISSED" and bool(r.get("erc_new"))
                                            for r in group),
                "missed_but_dormant_7.4_flags": sum(
                    r["result"] == "MISSED" and bool(r.get("dormant_7.4")) for r in group)}

    classes = {k: tally([r for r in rows if r["class"] == k]) for k in CLASSES}
    return {"overall": tally(rows), "by_class": {k: v for k, v in classes.items() if v["faults"]},
            "by_origin": {origin: tally([r for r in rows if (r["circuit"] in RETAINED) == real])
                          for origin, real in (("retained", True), ("synthetic", False))},
            "miss_causes": dict(Counter(r["miss_cause"] for r in rows if r["miss_cause"]))}


def show(result: Data) -> None:
    for note in result["skipped_circuits"]:
        print("SKIPPED", note)
    for c in result["clean_circuits"]:
        print(f"clean {c['circuit']:<15}{c['parts']:>3} parts {c['cards_applied']} cards  "
              f"blockers {len(c['blockers'])}  findings {len(c['findings'])}  "
              f"erc {c.get('erc', '-')}  dormant7.4 {len(c['dormant_7.4_findings'])} {c['raised']}")
    print(f"\n{'result':<8}{'circuit':<16}{'class':<32}{'fault':<52}by / ERC")
    for r in sorted(result["faults"], key=lambda r: (-r["danger"], r["class"], r["circuit"])):
        by = ",".join(r["by"]) + ("" if r["direct"] or not r["by"] else " (incidental)")
        erc = ",".join(r.get("erc_new", {}))
        print(f"{r['result']:<8}{r['circuit']:<16}{r['class']:<32}{r['fault'][:50]:<52}"
              f"{by or r['miss_cause']}{' | erc ' + erc if erc else ''}")
    print(f"\n{'class':<33}danger  n blocked warned missed  missed+erc missed+7.4")
    for name, t in sorted(result["summary"]["by_class"].items(),
                          key=lambda item: (-CLASSES[item[0]].danger if item[0] in CLASSES else 0,
                                         item[0])):
        danger = CLASSES[name].danger if name in CLASSES else "-"  # held-out sets name their own
        print(f"{name:<33}{danger:^6}{t['faults']:>3}{t['blocked']:>8}"
              f"{t['warned']:>7}{t['missed']:>7}{t['missed_but_erc_flags']:>12}"
              f"{t['missed_but_dormant_7.4_flags']:>11}")
    for key in ("overall", "by_origin", "miss_causes"):
        print(key, json.dumps(result["summary"][key]))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else "")
    parser.add_argument("--output", type=Path, required=True, help="JSON result path")
    parser.add_argument("--no-erc", action="store_true", help="skip the KiCad ERC layer")
    args = parser.parse_args()
    result = run(not args.no_erc)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    show(result)
    dirty = [c["circuit"] for c in result["clean_circuits"] if c["raised"] or c["blockers"]]
    if dirty:
        print("FALSE POSITIVE on clean circuits:", ", ".join(dirty))
    return 1 if dirty else 0


if __name__ == "__main__":
    sys.exit(main())
