"""Held-out circuits and faults: do PCBSmith's electrical checks generalise?

``tools/fault_injection.py`` is the set the checks are developed against. This one was
written without looking at those checks, so whoever changes the checks must not read the
circuits and faults below; ``python -m tools.fault_injection_holdout`` therefore
prints totals only. ``--output`` and ``--reveal`` show the individual faults and spend the set.

The harness (part helpers, edits, production checks, KiCad ERC, judging) is reused as is.
Danger ranks follow it: 5 destroys the board or worse, 4 destroys a part, 3 dead or not
doing its job, 2 marginal, 1 minor.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from unittest import mock

from pcbsmith.native_project import symbol_pins
from tools import fault_injection as fi
from tools.fault_injection import (
    R0603,
    SOT23,
    Data,
    Edit,
    bulk,
    cap,
    change,
    circuit,
    header,
    led,
    load,
    part,
    remove,
    rename,
    res,
    swap,
    wire,
)

SOIC8 = "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm"
SOIC16 = "Package_SO:SOIC-16_3.9x9.9mm_P1.27mm"
SOT235 = "Package_TO_SOT_SMD:SOT-23-5"
R1206 = "Resistor_SMD:R_1206_3216Metric"


def terminal(ref: str, role: str, first: str, second: str) -> Data:
    return part(ref, "Connector_Generic:Conn_01x02", role,
                "TerminalBlock_Phoenix:TerminalBlock_Phoenix_MKDS-1,5-2-5.08_1x02_P5.08mm"
                "_Horizontal", "1715721", role, p1=first, p2=second)


def schottky(ref: str, kind: str, role: str, cathode: str, anode: str) -> Data:
    return part(ref, f"Diode:{kind}", kind, "Diode_SMD:D_SMA", kind, role, p1=cathode, p2=anode)


def volts(**nets: float) -> Edit:
    return lambda data: data["net_voltages"].update(nets)


# --- good circuits ------------------------------------------------------------------


def adj_supply() -> Data:
    """9 V adaptor to 5 V at 0.3 A with an LM317 (1.25 V x (1 + 360/120) = 5.0 V)."""
    return circuit("adj-supply", [
        terminal("J1", "9V adaptor input", "VIN_9V", "GND"),
        schottky("D1", "SS14", "reverse polarity diode", "VREG_IN", "VIN_9V"),
        bulk("C1", "22uF 25V", "regulator input bulk", "VREG_IN"),
        cap("C2", "100n 50V X7R", "regulator input bypass", "VREG_IN"),
        part("U1", "Regulator_Linear:LM317_TO-263", "LM317", "Package_TO_SOT_SMD:TO-263-2",
             "LM317KTTR", "adjustable regulator", p1="ADJ", p2="+5V", p3="VREG_IN"),
        res("R1", "120", "output set upper", "+5V", "ADJ"),
        res("R2", "360", "output set lower", "ADJ", "GND"),
        bulk("C3", "10uF 25V", "adjust pin bypass", "ADJ"),
        part("D2", "Diode:1N4007", "1N4007", "Diode_THT:D_DO-41_SOD81_P10.16mm_Horizontal",
             "1N4007", "output to input discharge diode", p1="VREG_IN", p2="+5V"),
        part("D3", "Diode:1N4148W", "1N4148W", "Diode_SMD:D_SOD-123", "1N4148W-7-F",
             "adjust capacitor discharge diode", p1="+5V", p2="ADJ"),
        bulk("C4", "10uF 16V", "regulator output capacitor", "+5V"),
        cap("C5", "100n 25V X7R", "output bypass", "+5V"),
        res("R3", "1k", "LED current limit", "+5V", "LED_A"), led("D4", "LED_A"),
        terminal("J2", "5V output", "+5V", "GND"),
    ], ("VIN_9V", "VREG_IN", "GND"), {"VIN_9V": 9.0, "VREG_IN": 8.6, "ADJ": 3.75}, {"+5V": 0.3})


def valve_bank() -> Data:
    """74HC595 driving four 12 V valves through a ULN2003A, and four status LEDs."""
    q = {15: "IN1", 1: "IN2", 2: "IN3", 3: "IN4", 4: "S1", 5: "S2", 6: "S3", 7: "S4"}
    leds = [p for n in range(1, 5) for p in (
        res(f"R{n + 1}", "680", "LED current limit", f"S{n}", f"LED{n}_A"),
        led(f"D{n}", f"LED{n}_A"))]
    return circuit("valve-bank", [
        terminal("J1", "12V input", "VIN_12V", "GND"),
        part("F1", "Device:Fuse", "1.5A", "Fuse:Fuse_1206_3216Metric", "046601.5NRHF",
             "input fuse", p1="VIN_12V", p2="+12V"),
        bulk("C1", "220uF 25V", "valve supply bulk", "+12V"),
        cap("C2", "100n 50V X7R", "valve supply bypass", "+12V"),
        header("J2", "controller", "+5V", "GND", "SER", "SRCLK", "RCLK", "OE_N"),
        cap("C4", "10uF 10V X5R", "logic supply bulk", "+5V"),
        part("U1", "74xx:74HC595", "SN74HC595", SOIC16, "SN74HC595DR", "shift register",
             p8="GND", p10="+5V", p11="SRCLK", p12="RCLK", p13="OE_N", p14="SER", p16="+5V",
             **{f"p{pin}": net for pin, net in q.items()}),
        cap("C3", "100n 25V X7R", "shift register decoupling", "+5V"),
        res("R1", "10k", "output enable pull-up", "+5V", "OE_N"),
        part("U2", "Transistor_Array:ULN2003A", "ULN2003A", SOIC16, "ULN2003ADR",
             "valve driver", p1="IN1", p2="IN2", p3="IN3", p4="IN4", p5="GND", p6="GND",
             p7="GND", p8="GND", p9="+12V", p16="V1", p15="V2", p14="V3", p13="V4"),
        header("J3", "valves", "+12V", "V1", "V2", "V3", "V4"),
        *leds,
    ], ("VIN_12V", "+12V", "+5V", "GND"), {"VIN_12V": 12.0}, {"+12V": 0.6, "+5V": 0.03})


def solenoid_timer() -> Data:
    """Push button, NE555 monostable (1.1 s) and an NPN switching a 12 V, 0.1 A solenoid."""
    return circuit("solenoid-timer", [
        terminal("J1", "12V input", "VIN_12V", "GND"),
        schottky("D1", "SS14", "reverse polarity diode", "+12V", "VIN_12V"),
        bulk("C1", "100uF 25V", "supply bulk", "+12V"),
        cap("C2", "100n 50V X7R", "timer decoupling", "+12V"),
        part("U1", "Timer:NE555P", "NE555P", "Package_DIP:DIP-8_W7.62mm", "NE555P",
             "monostable timer", p1="GND", p2="TRIG", p3="OUT", p4="+12V", p5="CONT",
             p6="TIMING", p7="TIMING", p8="+12V"),
        res("R1", "100k", "timing resistor", "+12V", "TIMING"),
        bulk("C3", "10uF 25V", "timing capacitor", "TIMING"),
        res("R2", "10k", "trigger pull-up", "+12V", "TRIG"),
        part("SW1", "Switch:SW_Push", "FIRE", "Button_Switch_SMD:SW_SPST_B3S-1000", "B3S-1000",
             "fire button", p1="TRIG", p2="GND"),
        cap("C4", "10n 50V X7R", "control pin bypass", "CONT"),
        res("R3", "2.2k", "base resistor", "OUT", "BASE"),
        res("R4", "10k", "base pull-down", "BASE", "GND"),
        part("Q1", "Transistor_BJT:MMBT2222A", "MMBT2222A", SOT23, "MMBT2222A-7-F",
             "solenoid switch", p1="BASE", p2="GND", p3="SOL_LOW"),
        schottky("D2", "SS14", "solenoid flyback diode", "+12V", "SOL_LOW"),
        terminal("J2", "solenoid", "+12V", "SOL_LOW"),
        res("R5", "2.2k", "LED current limit", "OUT", "LED_A"), led("D3", "LED_A"),
    ], ("VIN_12V", "+12V", "GND"), {"VIN_12V": 12.0}, {"+12V": 0.12})


def can_node() -> Data:
    """MCP2515 SPI CAN controller with an MCP2551 transceiver and split termination."""
    return circuit("can-node", [
        header("J1", "SPI host", "+5V", "GND", "SCK", "MOSI", "MISO", "CS_N", "INT_N"),
        cap("C2", "10uF 10V X5R", "supply bulk", "+5V"),
        part("U1", "Interface_CAN_LIN:MCP2515-xSO", "MCP2515",
             "Package_SO:SOIC-18W_7.5x11.6mm_P1.27mm", "MCP2515-I/SO", "CAN controller",
             p1="CAN_TXD", p2="CAN_RXD", p7="OSC2", p8="OSC1", p9="GND", p12="INT_N", p13="SCK",
             p14="MOSI", p15="MISO", p16="CS_N", p17="CAN_RST_N", p18="+5V"),
        cap("C1", "100n 25V X7R", "controller decoupling", "+5V"),
        res("R1", "10k", "reset pull-up", "+5V", "CAN_RST_N"),
        res("R2", "10k", "chip select pull-up", "+5V", "CS_N"),
        part("Y1", "Device:Crystal", "8MHz", "Crystal:Crystal_HC49-4H_Vertical",
             "ECS-80-18-4X", "controller clock", p1="OSC1", p2="OSC2"),
        cap("C3", "22p 50V C0G", "crystal load capacitor", "OSC1"),
        cap("C4", "22p 50V C0G", "crystal load capacitor", "OSC2"),
        part("U2", "Interface_CAN_LIN:MCP2551-I-SN", "MCP2551", SOIC8, "MCP2551-I/SN",
             "CAN transceiver", p1="CAN_TXD", p2="GND", p3="+5V", p4="CAN_RXD", p6="CANL",
             p7="CANH", p8="SLOPE"),
        cap("C5", "100n 25V X7R", "transceiver decoupling", "+5V"),
        res("R3", "10k", "slope control", "SLOPE", "GND"),
        res("R4", "60.4", "split termination", "CANH", "CAN_MID"),
        res("R5", "60.4", "split termination", "CAN_MID", "CANL"),
        cap("C6", "4.7n 50V X7R", "termination common-mode capacitor", "CAN_MID"),
        part("D1", "Power_Protection:NUP2105L", "NUP2105L", SOT23, "NUP2105LT1G",
             "bus surge protection", p1="CANH", p2="CANL", p3="GND"),
        header("J2", "CAN bus", "CANH", "CANL", "GND"),
    ], ("+5V", "GND"), {}, {"+5V": 0.1})


def lipo_charger() -> Data:
    """Micro-USB single-cell Li-ion charger (0.5 A) with a 3.3 V, 250 mA regulator."""
    return circuit("lipo-charger", [
        part("J1", "Connector:USB_B_Micro", "USB micro-B",
             "Connector_USB:USB_Micro-B_Molex-105017-0001", "105017-0001", "charging input",
             p1="VBUS", p5="GND", pSH="GND"),
        cap("C1", "4.7uF 16V X5R", "charger input capacitor", "VBUS"),
        part("U1", "Battery_Management:MCP73831-2-OT", "MCP73831-2", SOT235,
             "MCP73831T-2ACI/OT", "4.2 V Li-ion charger", p1="CHG_STAT", p2="GND", p3="VBAT",
             p4="VBUS", p5="PROG"),
        res("R1", "2k", "charge current set", "PROG", "GND"),
        res("R2", "1k", "LED current limit", "VBUS", "LED_A"), led("D1", "LED_A", "CHG_STAT"),
        cap("C2", "4.7uF 16V X5R", "charger output capacitor", "VBAT"),
        part("J2", "Connector_Generic:Conn_01x02", "LiPo cell",
             "Connector_JST:JST_PH_B2B-PH-K_1x02_P2.00mm_Vertical", "B2B-PH-K-S",
             "battery connector", p1="VBAT", p2="GND"),
        part("U2", "Regulator_Linear:MCP1700x-330xxTT", "MCP1700-3.3", SOT23,
             "MCP1700T-3302E/TT", "3.3 V regulator", p1="GND", p2="+3V3", p3="VBAT"),
        cap("C3", "1uF 16V X7R", "regulator input capacitor", "VBAT"),
        cap("C4", "1uF 16V X7R", "regulator output capacitor", "+3V3"),
        res("R3", "1M", "battery sense upper", "VBAT", "VSENSE"),
        res("R4", "1M", "battery sense lower", "VSENSE", "GND"),
        cap("C5", "100n 25V X7R", "battery sense filter", "VSENSE"),
        header("J3", "load and battery sense", "+3V3", "VSENSE", "GND"),
    ], (), {"VBUS": 5.0, "VBAT": 4.2}, {"+3V3": 0.15})


def thermostat() -> Data:
    """NTC, LMV331 comparator with hysteresis and a MOSFET running a 12 V fan above 40 C."""
    return circuit("thermostat", [
        terminal("J1", "12V input", "VIN_12V", "GND"),
        part("F1", "Device:Polyfuse", "500mA", "Fuse:Fuse_1812_4532Metric", "1812L050/30",
             "input fuse", p1="VIN_12V", p2="+12V"),
        bulk("C1", "100uF 25V", "supply bulk", "+12V"),
        cap("C2", "330n 50V X7R", "regulator input capacitor", "+12V"),
        part("U1", "Regulator_Linear:L78L05_SOT89", "L78L05", "Package_TO_SOT_SMD:SOT-89-3",
             "L78L05ABUTR", "5 V regulator", p1="+5V", p2="GND", p3="+12V"),
        cap("C3", "100n 25V X7R", "regulator output capacitor", "+5V"),
        cap("C4", "100n 25V X7R", "comparator decoupling", "+5V"),
        res("R1", "10k", "sensor divider upper", "+5V", "TSENSE"),
        part("TH1", "Device:Thermistor_NTC", "10k B3950", R0603, "NCP18XH103F03RB",
             "temperature sensor", p1="TSENSE", p2="GND"),
        cap("C5", "100n 25V X7R", "sensor filter", "TSENSE"),
        res("R2", "18.7k", "threshold divider upper", "+5V", "TREF"),
        res("R3", "10k", "threshold divider lower", "TREF", "GND"),
        part("U2", "Comparator:LMV331", "LMV331", SOT235, "LMV331IDBVR", "comparator",
             p1="TREF", p2="GND", p3="TSENSE", p4="FAN_ON", p5="+5V"),
        res("R4", "330k", "hysteresis", "FAN_ON", "TREF"),
        res("R5", "10k", "comparator output pull-up", "+5V", "FAN_ON"),
        part("Q1", "Transistor_FET:IRLML2060", "IRLML2060", SOT23, "IRLML2060TRPBF",
             "fan switch", p1="FAN_ON", p2="GND", p3="FAN_LOW"),
        schottky("D1", "SS14", "fan flyback diode", "+12V", "FAN_LOW"),
        res("R6", "2.2k", "LED current limit", "+12V", "LED_A"), led("D2", "LED_A", "FAN_LOW"),
        terminal("J2", "fan", "+12V", "FAN_LOW"),
    ], ("VIN_12V", "+12V", "GND"), {"VIN_12V": 12.0}, {"+12V": 0.22, "+5V": 0.003})


def level_shifter() -> Data:
    """BME280 on a 5 V I2C bus through two BSS138 shifters, with a 5 V EEPROM beside it."""
    return circuit("level-shifter", [
        header("J1", "5V I2C host", "+5V", "GND", "SDA_5V", "SCL_5V"),
        part("U1", "Regulator_Linear:MIC5504-3.3YM5", "MIC5504-3.3", SOT235,
             "MIC5504-3.3YM5-TR", "3.3 V regulator", p1="+5V", p2="GND", p3="+5V", p5="+3V3"),
        cap("C1", "1uF 16V X7R", "regulator input capacitor", "+5V"),
        cap("C2", "1uF 16V X7R", "regulator output capacitor", "+3V3"),
        part("U2", "Sensor:BME280", "BME280",
             "Package_LGA:Bosch_LGA-8_2.5x2.5mm_P0.65mm_ClockwisePinNumbering", "BME280",
             "environment sensor", p1="GND", p2="+3V3", p3="SDA_3V3", p4="SCL_3V3", p5="ADDR",
             p6="+3V3", p7="GND", p8="+3V3"),
        cap("C3", "100n 25V X7R", "sensor core decoupling", "+3V3"),
        cap("C4", "100n 25V X7R", "sensor interface decoupling", "+3V3"),
        part("Q1", "Transistor_FET:BSS138", "BSS138", SOT23, "BSS138", "SDA level shifter",
             p1="+3V3", p2="SDA_3V3", p3="SDA_5V"),
        part("Q2", "Transistor_FET:BSS138", "BSS138", SOT23, "BSS138", "SCL level shifter",
             p1="+3V3", p2="SCL_3V3", p3="SCL_5V"),
        res("R1", "4.7k", "SDA pull-up 3.3 V side", "+3V3", "SDA_3V3"),
        res("R2", "4.7k", "SCL pull-up 3.3 V side", "+3V3", "SCL_3V3"),
        res("R3", "4.7k", "SDA pull-up 5 V side", "+5V", "SDA_5V"),
        res("R4", "4.7k", "SCL pull-up 5 V side", "+5V", "SCL_5V"),
        res("R5", "10k", "sensor address strap", "ADDR", "GND"),
        part("U3", "Memory_EEPROM:24LC256", "24LC256", SOIC8, "24LC256-I/SN",
             "calibration EEPROM", p1="GND", p2="GND", p3="GND", p4="GND", p5="SDA_5V",
             p6="SCL_5V", p7="GND", p8="+5V"),
        cap("C5", "100n 25V X7R", "EEPROM decoupling", "+5V"),
    ], ("+5V", "GND"), {}, {"+3V3": 0.01})


def opto_highside() -> Data:
    """Isolated 24 V control input switching a 12 V, 1.5 A load with a P-channel MOSFET."""
    return circuit("opto-highside", [
        terminal("J1", "12V input", "VIN_12V", "GND"),
        part("F1", "Device:Fuse", "3A", "Fuse:Fuse_1206_3216Metric", "0466003.NR",
             "input fuse", p1="VIN_12V", p2="+12V"),
        part("D1", "Diode:SMAJ15A", "SMAJ15A", "Diode_SMD:D_SMA", "SMAJ15A",
             "supply surge clamp", p1="+12V", p2="GND"),  # pad 1 is the cathode band
        bulk("C1", "220uF 25V", "supply bulk", "+12V"),
        cap("C2", "100n 50V X7R", "supply bypass", "+12V"),
        terminal("J2", "24V control input", "CTRL_24V", "CTRL_RTN"),
        part("R1", "Device:R", "4.7k", R1206, "4.7k 1% 1206", "input current limit",
             p1="CTRL_24V", p2="OPTO_A"),
        part("D2", "Diode:1N4148W", "1N4148W", "Diode_SMD:D_SOD-123", "1N4148W-7-F",
             "input reverse protection", p1="OPTO_A", p2="CTRL_RTN"),
        part("U1", "Isolator:LTV-817S", "LTV-817S", "Package_DIP:SMDIP-4_W9.53mm",
             "LTV-817S-TA1", "input isolation", p1="OPTO_A", p2="CTRL_RTN", p3="GND",
             p4="OPTO_C"),
        res("R2", "10k", "gate pull-up", "+12V", "GATE"),
        res("R3", "10k", "gate divider", "GATE", "OPTO_C"),
        part("Q1", "Transistor_FET:AO3401A", "AO3401A", SOT23, "AO3401A", "high-side switch",
             p1="GATE", p2="+12V", p3="LOAD_12V"),
        schottky("D3", "SS34", "load flyback diode", "LOAD_12V", "GND"),
        res("R4", "2.2k", "LED current limit", "LOAD_12V", "LED_A"), led("D4", "LED_A"),
        terminal("J3", "switched load", "LOAD_12V", "GND"),
    ], ("VIN_12V", "+12V", "GND"), {"VIN_12V": 12.0, "CTRL_24V": 24.0, "LOAD_12V": 12.0},
        {"LOAD_12V": 1.5})


CIRCUITS: dict[str, Callable[[], Data]] = {
    "adj-supply": adj_supply, "valve-bank": valve_bank, "solenoid-timer": solenoid_timer,
    "can-node": can_node, "lipo-charger": lipo_charger, "thermostat": thermostat,
    "level-shifter": level_shifter, "opto-highside": opto_highside,
}

# --- faults -------------------------------------------------------------------------


@dataclass(frozen=True)
class HeldOut:
    circuit: str
    danger: int
    kind: str
    what: str
    physics: str  # what goes wrong in the built board
    edits: tuple[Edit, ...]

    @property
    def group(self) -> str:
        return f"{self.kind}-{self.danger}"


def _faults() -> tuple[HeldOut, ...]:
    found: list[HeldOut] = []
    name = ""

    def add(danger: int, kind: str, what: str, physics: str, *edits: Edit) -> None:
        found.append(HeldOut(name, danger, kind, what, physics, edits))

    name = "adj-supply"
    add(3, "wrong_value", "R1 and R2 exchanged", "output is 1.25 x (1 + 120/360) = 1.67 V",
        change("R1", value="360"), change("R2", value="120"))
    add(5, "wrong_value", "R2 = 3.6k", "the loop asks for 39 V, so about 7 V reaches 5 V loads",
        change("R2", value="3.6k"))
    add(5, "missing_part", "no R2", "ADJ is not held down; the output rises to nearly the input",
        remove("R2"))
    add(3, "shorted_nets", "ADJ tied to GND as on a fixed regulator", "output is 1.25 V",
        rename("ADJ", "GND"))
    add(3, "reversed_polarity", "D1 reversed", "blocks the correct input polarity; no power",
        swap("D1", "1", "2"))
    add(5, "reversed_polarity", "D2 reversed",
        "conducts from input to output; 5 V loads get about 8 V", swap("D2", "1", "2"))
    add(5, "reversed_polarity", "C1 reversed", "electrolytic at -8.6 V vents or bursts",
        swap("C1", "1", "2"))
    add(4, "wrong_pin", "U1 input and output exchanged",
        "regulator reverse biased, load fed unregulated or not at all", swap("U1", "2", "3"))
    add(3, "wrong_pin", "U1 ADJ and output exchanged (another maker's pinout assumed)",
        "the pass output feeds the load only through R1; the rail collapses",
        swap("U1", "1", "2"))
    add(4, "wrong_value", "C1 rated 6.3 V", "6.3 V electrolytic on 8.6 V fails",
        change("C1", value="22uF 6.3V"))
    add(4, "overload", "1.4 A load", "U1 drops 3.6 V at 1.4 A (5 W) and D1 is a 1 A part",
        load("+5V", 1.4))

    name = "valve-bank"
    add(4, "open_pin", "U2 COM open", "no clamp diodes: turn-off spikes avalanche the driver",
        wire("U2", p9=None))
    add(5, "wrong_rail", "U2 COM on +5V", "coils feed 12 V through the clamp diodes into +5V",
        wire("U2", p9="+5V"))
    add(3, "open_pin", "U2 ground open", "the driver has no return path; no valve works",
        wire("U2", p8=None))
    add(3, "wrong_pin", "U2 outputs taken from pins 10-13 in input order",
        "inputs 1-3 come out on 16-14, so three valves are dead",
        wire("U2", p16=None, p15=None, p14=None, p13="V1", p12="V2", p11="V3", p10="V4"))
    add(3, "wrong_rail", "U1 OE tied to +5V", "outputs stay high impedance for ever",
        rename("OE_N", "+5V"), remove("R1"), wire("J2", p6=None))
    add(3, "missing_part", "no OE pull-up",
        "random register contents open valves until the controller boots", remove("R1"))
    add(5, "wrong_pin", "U1 supply and ground exchanged", "reverse supply destroys the 74HC595",
        swap("U1", "16", "8"))
    add(5, "wrong_rail", "U1 supply on +12V", "7 V absolute maximum part on 12 V",
        wire("U1", p16="+12V"))
    add(2, "missing_part", "no capacitor on the logic supply",
        "switching noise corrupts the register", remove("C3", "C4"))
    add(4, "wrong_value", "R3 = 0 ohm", "only the output resistance limits the LED current",
        change("R3", value="0"))
    add(5, "reversed_polarity", "C1 reversed", "electrolytic at -12 V bursts",
        swap("C1", "1", "2"))
    add(4, "shorted_nets", "QA tied to QB", "two push-pull outputs fight when they differ",
        rename("IN2", "IN1"))
    add(4, "shorted_nets", "valve 1 output on GND", "valve 1 is energised for ever and overheats",
        rename("V1", "GND"))

    name = "solenoid-timer"
    add(5, "reversed_polarity", "D2 reversed", "Q1 turns on into a diode across 12 V",
        swap("D2", "1", "2"))
    add(4, "missing_part", "no D2", "the solenoid's turn-off spike breaks Q1 down",
        remove("D2"))
    add(4, "wrong_pin", "Q1 collector and emitter exchanged",
        "inverse gain of a few cannot carry the coil; base-emitter sees 12 V reverse",
        swap("Q1", "2", "3"))
    add(4, "missing_part", "R3 left out, OUT wired to the base",
        "the 555 drives up to 200 mA into the base", remove("R3"), rename("BASE", "OUT"))
    add(4, "wrong_value", "R3 = 22k", "Q1 stays out of saturation at 0.1 A and overheats",
        change("R3", value="22k"))
    add(3, "wrong_rail", "U1 RESET on GND", "the output is held low for ever",
        wire("U1", p4="GND"))
    add(2, "open_pin", "U1 RESET open", "noise on the floating pin can abort the pulse",
        wire("U1", p4=None))
    add(3, "missing_part", "no trigger pull-up", "a floating trigger fires the solenoid at random",
        remove("R2"))
    add(3, "shorted_nets", "CONT tied to GND", "both thresholds become 0 V; the timer never fires",
        rename("CONT", "GND"), remove("C4"))
    add(3, "reversed_polarity", "C3 reversed",
        "leakage of the reversed electrolytic makes the pulse wrong or endless",
        swap("C3", "1", "2"))
    add(4, "missing_part", "no R1", "the pulse never ends; the solenoid burns", remove("R1"))
    add(3, "wrong_value", "C3 = 10n", "a 1.1 ms pulse does not move the solenoid",
        change("C3", value="10nF 25V"))
    add(4, "wrong_value", "R1 = 0 ohm", "the discharge transistor shorts the 12 V rail",
        change("R1", value="0"))
    add(5, "wrong_rail", "supply is 24 V", "the NE555 is rated 16 V (18 V absolute maximum)",
        rename("+12V", "+24V"), rename("VIN_12V", "VIN_24V"), volts(VIN_24V=24.0),
        change("C1", value="100uF 50V"), change("C3", value="10uF 50V"))
    add(3, "wrong_part", "Q1 is a PNP MMBT3906 in the NPN position",
        "emitter on GND keeps the PNP off; the solenoid never pulls in",
        change("Q1", symbol="Transistor_BJT:MMBT3906", value="MMBT3906", mpn="MMBT3906-7-F"))
    add(4, "overload", "2 A solenoid", "far above the 0.6 A of Q1 and the 1 A of D1",
        load("+12V", 2.0))

    name = "can-node"
    add(4, "wrong_pin", "TXD and RXD exchanged at U1",
        "two outputs drive the RXD line against each other and nothing transmits",
        swap("U1", "1", "2"))
    add(3, "wrong_pin", "CANH and CANL exchanged at U2", "the node cannot talk to the bus",
        swap("U2", "6", "7"))
    add(3, "wrong_value", "R4 and R5 = 6.04 ohm", "12 ohm across the bus collapses its levels",
        change("R4", value="6.04"), change("R5", value="6.04"))
    add(2, "missing_part", "no R5", "the bus end is unterminated and reflects", remove("R5"))
    add(3, "wrong_rail", "R3 to +5V", "the transceiver is held in standby and never transmits",
        wire("R3", p2="+5V"))
    add(3, "missing_part", "no reset pull-up", "RESET floats; the controller resets at random",
        remove("R1"))
    add(3, "wrong_rail", "chip select tied to GND",
        "SPI commands are framed by CS edges, so none is accepted",
        rename("CS_N", "GND"), remove("R2"))
    add(3, "open_pin", "U1 INT open", "the host is never told about received frames",
        wire("U1", p12=None))
    add(3, "wrong_pin", "MOSI and MISO exchanged at U1", "two outputs meet; SPI is dead",
        swap("U1", "14", "15"))
    add(3, "wrong_value", "crystal capacitors 22 nF", "the oscillator does not start",
        change("C3", value="22n 50V X7R"), change("C4", value="22n 50V X7R"))
    add(4, "open_pin", "U1 VSS open", "ground current returns through the input clamp diodes",
        wire("U1", p9=None))
    add(5, "wrong_pin", "U2 supply and ground exchanged", "reverse supply destroys the MCP2551",
        swap("U2", "2", "3"))
    add(5, "reversed_polarity", "J1 supply and ground exchanged",
        "the whole node is powered backwards", swap("J1", "1", "2"))

    name = "lipo-charger"
    add(5, "wrong_value", "R1 = 200 ohm", "asks for 5 A instead of 0.5 A from a small cell",
        change("R1", value="200"))
    add(3, "missing_part", "no R1", "an open PROG pin disables charging", remove("R1"))
    add(5, "reversed_polarity", "battery connector reversed",
        "the cell drives charger and regulator backwards at many amperes", swap("J2", "1", "2"))
    add(5, "wrong_rail", "cell connected to VBUS", "5 V directly on a 4.2 V cell: fire",
        wire("J2", p1="VBUS"))
    add(3, "reversed_polarity", "D1 reversed", "the charging LED never lights",
        swap("D1", "1", "2"))
    add(4, "missing_part", "R2 left out, LED wired to VBUS",
        "LED current is limited only by the STAT output", remove("R2"), wire("D1", p2="VBUS"))
    add(3, "wrong_rail", "U2 fed from VBUS", "the load loses power when USB is unplugged",
        wire("U2", p3="VBUS"))
    add(5, "wrong_pin", "U2 ground and input exchanged (HT75xx pinout assumed)",
        "the regulator is powered backwards from the cell", swap("U2", "1", "3"))
    add(3, "missing_part", "no C4", "the regulator needs 1 uF at its output to be stable",
        remove("C4"))
    add(4, "wrong_value", "C1 rated 4 V", "a 4 V capacitor on 5 V USB fails, often shorted",
        change("C1", value="4.7uF 4V X5R"))
    add(4, "overload", "0.6 A load", "the MCP1700 is rated 250 mA", load("+3V3", 0.6))
    add(4, "missing_part", "no R4", "4.2 V reaches the 3.3 V ADC input of the load board",
        remove("R4"))
    add(5, "shorted_nets", "+3V3 tied to VBAT", "3.3 V loads get up to 4.2 V",
        rename("+3V3", "VBAT"))
    add(5, "wrong_part", "4.5 V charger version", "MCP73831-5 overcharges a 4.2 V cell",
        change("U1", symbol="Battery_Management:MCP73831-5-OT", value="MCP73831-5",
               mpn="MCP73831T-5ACI/OT"))

    name = "thermostat"
    add(3, "wrong_pin", "U2 inputs exchanged", "the fan runs when cold and stops when hot",
        wire("U2", p1="TSENSE", p3="TREF"))
    add(3, "missing_part", "no R5", "the open-collector output has no high level; no cooling",
        remove("R5"))
    add(3, "wrong_value", "TH1 = 100k", "the trip point moves above 100 C",
        change("TH1", value="100k B3950", mpn="NCP18WF104F03RC"))
    add(3, "wrong_pin", "Q1 drain and source exchanged", "the body diode runs the fan for ever",
        swap("Q1", "2", "3"))
    add(5, "wrong_pin", "U1 input and output exchanged (78xx pinout assumed)",
        "12 V on the output pin; the regulator is destroyed and +5V is unregulated",
        swap("U1", "1", "3"))
    add(5, "open_pin", "U1 ground open", "the output floats up towards 12 V", wire("U1", p2=None))
    add(5, "wrong_rail", "U2 supply on +12V", "the LMV331 is a 5.5 V part",
        wire("U2", p5="+12V"))
    add(4, "wrong_rail", "R5 to +12V", "12 V on an output rated 5.5 V", wire("R5", p1="+12V"))
    add(3, "wrong_value", "R4 = 3.3k", "hysteresis is wider than the sensor range; it latches",
        change("R4", value="3.3k"))
    add(2, "missing_part", "no C3 or C4", "regulator and comparator have no local capacitor",
        remove("C3", "C4"))
    add(4, "shorted_nets", "comparator output tied to +5V",
        "the output sinks its short-circuit current from the rail", rename("FAN_ON", "+5V"),
        remove("R5"))

    name = "level-shifter"
    add(4, "wrong_pin", "Q1 drain and source exchanged",
        "the body diode pulls the 3.3 V side towards 5 V", swap("Q1", "2", "3"))
    add(4, "wrong_rail", "Q1 gate on +5V", "the sensor's SDA is pulled close to 4 V",
        wire("Q1", p1="+5V"))
    add(3, "missing_part", "no SDA pull-up on the 5 V side",
        "SDA_5V only reaches about 2.7 V through the body diode, below 0.7 x 5 V", remove("R3"))
    add(3, "wrong_pin", "SDA and SCL exchanged at U2", "the sensor never answers",
        swap("U2", "3", "4"))
    add(4, "wrong_rail", "U2 VDD on +5V", "BME280 absolute maximum is 4.25 V",
        wire("U2", p8="+5V"))
    add(3, "wrong_rail", "U2 CSB on GND", "the sensor locks into SPI mode",
        wire("U2", p2="GND"))
    add(3, "open_pin", "U2 SDO open", "the I2C address is undefined", wire("U2", p5=None),
        remove("R5"))
    add(3, "wrong_value", "R2 = 47 ohm", "no device can sink 70 mA; SCL never goes low",
        change("R2", value="47"))
    add(4, "shorted_nets", "Q1 left out, SDA joined across the supplies",
        "the 5 V pull-up drives the 3.3 V sensor above its supply", remove("Q1"),
        rename("SDA_3V3", "SDA_5V"))
    add(4, "shorted_nets", "+3V3 tied to GND", "the regulator feeds a dead short",
        rename("+3V3", "GND"))

    name = "opto-highside"
    add(4, "wrong_pin", "Q1 drain and source exchanged",
        "the body diode keeps the load on and overheats at 1.5 A", swap("Q1", "2", "3"))
    add(4, "wrong_part", "Q1 is the N-channel AO3400A",
        "its body diode conducts from source to drain; the load can never be switched off",
        change("Q1", symbol="Transistor_FET:AO3400A", value="AO3400A", mpn="AO3400A"))
    add(3, "missing_part", "no gate pull-up", "nothing turns Q1 off again", remove("R2"))
    add(3, "reversed_polarity", "U1 LED reversed", "the optocoupler never turns on",
        swap("U1", "1", "2"))
    add(3, "wrong_pin", "U1 collector and emitter exchanged",
        "almost no reverse gain; the load does not switch on", swap("U1", "3", "4"))
    add(5, "wrong_value", "R1 = 470 ohm", "1.1 W in a 0.25 W resistor and 48 mA in the LED",
        change("R1", value="470"))
    add(3, "reversed_polarity", "D2 reversed", "clamps the optocoupler LED at 0.7 V; never on",
        swap("D2", "1", "2"))
    add(2, "shorted_nets", "field return tied to GND", "the isolation is defeated",
        rename("CTRL_RTN", "GND"))
    add(5, "reversed_polarity", "D1 reversed", "the clamp shorts the 12 V supply",
        swap("D1", "1", "2"))
    add(5, "wrong_part", "D1 is an SMAJ5.0A", "a 6.4 V clamp on 12 V conducts until it burns",
        change("D1", symbol="Diode:SMAJ5.0A", value="SMAJ5.0A", mpn="SMAJ5.0A"))
    add(5, "reversed_polarity", "D3 reversed", "Q1 turns on into a diode to ground",
        swap("D3", "1", "2"))
    add(4, "overload", "8 A load", "the AO3401A is a 4 A part and the fuse is 3 A",
        load("LOAD_12V", 8.0))
    return tuple(found)


FAULTS = _faults()

# --- experiment ---------------------------------------------------------------------


def problems() -> list[str]:
    """Reasons why the set itself, not the checks, would make the score wrong."""
    found: list[str] = []
    clean = {name: make() for name, make in CIRCUITS.items()}
    specs = {name: fi.build(data) for name, data in clean.items()}
    if len({(f.circuit, f.what) for f in FAULTS}) != len(FAULTS):
        found.append("two faults have the same description")
    for fault in FAULTS:
        where = f"{fault.circuit}: {fault.what}"
        try:
            broken = fi.build(clean[fault.circuit], fault.edits)
        except (ValueError, StopIteration) as error:
            found.append(f"{where}: does not build: {error!r}")
            continue
        if broken == specs[fault.circuit]:
            found.append(f"{where}: changes nothing")
        for p in broken.parts:
            if not set(p.pins) == set(symbol_pins(fi.symbol(p.symbol))) == fi.pads(
                    p.footprint, None):
                found.append(f"{where}: {p.reference} symbol and footprint pins disagree")
    return found


def run(use_erc: bool) -> Data:
    """The harness's own experiment on these circuits and faults."""
    classes = {f.group: fi.FaultClass(f.danger, (), "rule", "") for f in FAULTS}
    faults = tuple(fi.Fault(f.group, f.circuit, f.what, f.edits) for f in FAULTS)
    circuits = {name: make() for name, make in CIRCUITS.items()}
    check = fi.production_checks

    def keep_blocked_circuits(spec: fi.Spec) -> fi.Checked:
        """The harness skips the faults of a circuit that is blocked when clean.

        Here that is a false positive to report, not a reason to drop its faults.
        """
        seen = check(spec)
        return fi.Checked(seen.raised, {**seen.report, "blockers": []} if seen.report else {})

    with mock.patch.multiple(fi, CLASSES=classes, _faults=lambda: faults,
                             production_checks=keep_blocked_circuits,
                             load_circuits=lambda: (circuits, [])):
        result = fi.run(use_erc)
    for c in result["clean_circuits"]:
        c["blockers"] = [f for f in c["findings"] if f.split()[1] == "blocker"]
    standing = {c["circuit"]: {f.split(":")[0] for f in c["findings"]}
                for c in result["clean_circuits"]}
    physics = {(f.circuit, f.what): f.physics for f in FAULTS}
    for row in result["faults"]:
        row["physics"] = physics[row["circuit"], row["fault"]]
        # No rule is named in advance here, so the harness's cause of a miss means nothing.
        row["miss_cause"] = ""
        row["detected"] = row["result"] != "MISSED" or bool(row.get("erc_new"))
        # Same rule and subject as on the clean circuit, with other numbers: weak evidence.
        subjects = {f.split(":")[0] for f in row["findings"] if f.split()[1] != "style"}
        row["restated"] = (row["detected"] and not row.get("erc_new")
                           and subjects <= standing[row["circuit"]])
    result["summary"]["miss_causes"] = {}
    return result


def show_totals(result: Data) -> None:
    for c in result["clean_circuits"]:
        print(f"clean {c['circuit']:<15}{c['parts']:>3} parts  findings {len(c['findings'])}  "
              f"blockers {len(c['blockers'])}  erc {c.get('erc', '-')} {c['raised']}")
        for finding in c["findings"]:
            print(f"    {finding}")
    print(f"\n{'danger':<8}{'faults':>7}{'detected':>10}{'blocked':>9}{'warned':>8}"
          f"{'ERC only':>10}{'blocked or ERC':>16}")
    rows = result["faults"]
    for rank in (5, 4, 3, 2, 1, None):
        group = [r for r in rows if rank in (None, r["danger"])]
        kinds = Counter(r["result"] for r in group)
        erc_only = sum(r["result"] == "MISSED" and r["detected"] for r in group)
        stopped = sum(r["result"] == "BLOCKED" or bool(r.get("erc_new")) for r in group)
        print(f"{rank or 'all':<8}{len(group):>7}{sum(r['detected'] for r in group):>10}"
              f"{kinds['BLOCKED']:>9}{kinds['WARNED']:>8}{erc_only:>10}{stopped:>16}")

    print(f"\n{sum(r['restated'] for r in rows)} of the detected faults only change the numbers "
          "in a finding the clean circuit already has")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else "")
    parser.add_argument("--output", type=Path, help="JSON result path (names every fault)")
    parser.add_argument("--reveal", action="store_true", help="print every fault and its result")
    parser.add_argument("--no-erc", action="store_true", help="skip the KiCad ERC layer")
    args = parser.parse_args()
    if invalid := problems():
        print(f"INVALID HELD-OUT SET: {len(invalid)} problem(s)"
              + "".join(f"\n    {p}" for p in invalid if args.reveal))
        return 2
    result = run(not args.no_erc)
    if len(result["faults"]) != len(FAULTS):
        print(f"ONLY {len(result['faults'])} of {len(FAULTS)} faults ran: a clean circuit "
              "raises an exception, so its faults were left out")
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    if args.reveal:
        fi.show(result)
    show_totals(result)
    return 1 if any(c["raised"] or c["blockers"] or c.get("erc")
                    for c in result["clean_circuits"]) else 0


if __name__ == "__main__":
    sys.exit(main())
