from __future__ import annotations

import math
import re


def voltage_divider(
    *,
    input_voltage_v: float,
    r_top_ohms: float,
    r_bottom_ohms: float,
) -> dict[str, float]:
    _positive(input_voltage_v, "input_voltage_v")
    _positive(r_top_ohms, "r_top_ohms")
    _positive(r_bottom_ohms, "r_bottom_ohms")
    total = r_top_ohms + r_bottom_ohms
    return {
        "output_voltage_v": _round(input_voltage_v * (r_bottom_ohms / total)),
        "divider_current_ma": _round((input_voltage_v / total) * 1000.0),
    }


def rc_highpass_cutoff_hz(*, r_ohms: float, c_farads: float) -> float:
    _positive(r_ohms, "r_ohms")
    _positive(c_farads, "c_farads")
    return _round(1.0 / (2.0 * math.pi * r_ohms * c_farads))


def led_current_limit(
    *,
    supply_voltage_v: float,
    led_forward_voltage_v: float,
    resistor_ohms: float,
) -> dict[str, float]:
    _positive(supply_voltage_v, "supply_voltage_v")
    _positive(led_forward_voltage_v, "led_forward_voltage_v")
    _positive(resistor_ohms, "resistor_ohms")
    if led_forward_voltage_v >= supply_voltage_v:
        raise ValueError("LED forward voltage must be below supply voltage")
    current_a = (supply_voltage_v - led_forward_voltage_v) / resistor_ohms
    return {
        "led_current_ma": _round(current_a * 1000.0),
        "resistor_power_w": _round((current_a * current_a) * resistor_ohms),
    }


def _positive(value: float, name: str) -> None:
    if value <= 0:
        raise ValueError(f"{name} must be positive")


def _round(value: float) -> float:
    return round(value, 3)


def led_current_limit_bounds(
    *,
    supply_min_v: float,
    supply_max_v: float,
    forward_min_v: float,
    forward_max_v: float,
    resistance_ohms: float,
    resistance_tolerance: float,
) -> dict[str, float]:
    """Unrounded DC bounds for one resistor/LED series branch (no reverse drive).

    Forward-drop limits and resistor tolerance must cover the operating conditions.
    A zero lower forward drop supplies a conservative shorted-LED current bound.
    """
    values = (
        supply_min_v,
        supply_max_v,
        forward_min_v,
        forward_max_v,
        resistance_ohms,
        resistance_tolerance,
    )
    if any(isinstance(v, bool) or not math.isfinite(v) for v in values):
        raise ValueError("LED envelope requires finite numbers")
    if not (
        0 < supply_min_v <= supply_max_v
        and 0 <= forward_min_v <= forward_max_v
        and resistance_ohms > 0
        and 0 <= resistance_tolerance < 1
    ):
        raise ValueError("LED envelope has invalid bounds")
    low_drop = max(0.0, supply_min_v - forward_max_v)
    high_drop = max(0.0, supply_max_v - forward_min_v)
    rmin = resistance_ohms * (1 - resistance_tolerance)
    rmax = resistance_ohms * (1 + resistance_tolerance)
    return {
        "current_min_a": low_drop / rmax,
        "current_max_a": high_drop / rmin,
        "power_min_w": low_drop**2 / rmax,
        "power_max_w": high_drop**2 / rmin,
    }


_SCALE = {
    "p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "μ": 1e-6, "m": 1e-3,
    "": 1.0, "R": 1.0, "r": 1.0, "k": 1e3, "K": 1e3, "M": 1e6, "G": 1e9,
}


def scaled_nominal(number: str, prefix: str, fraction: str | None) -> float:
    """Shared SI and embedded decimal semantics for layout, rules and calculations."""
    if fraction is not None:
        if "." in number or not prefix:
            raise ValueError("Ambiguous embedded decimal")
        number = f"{number}.{fraction}"
    result = float(number) * _SCALE[prefix]
    if not math.isfinite(result):
        raise ValueError("Non-finite component value")
    return result


_READABLE = re.compile(
    r"\s*(\d+(?:[.,]\d+)?|(?=[Rr]\d))\s*"
    # Upper-case P, N and U only without an infix: 1N4148 is a diode, not 1.4 n.
    r"(?:(MEG|Meg|meg|[PNU](?!\d)|[pnu\u00b5\u03bcmkKMGRr])(\d+)?)?"
    r"\s?(?:[Ff]|H|\u03a9|\u2126|[Oo]hms?|OHMS?|R)?"
    r"(?=$|[\s;/(\u00b1]|,(?!\d)|(?<=[Ff])\d+(?:[.,]\d+)?V)"
)
_ALIASES = {"P": "p", "N": "n", "U": "u", "MEG": "M", "Meg": "M", "meg": "M"}


def read_quantity(value: str) -> float | None:
    """The nominal of a value as people write it, or None when it is not certain.

    Reads 4k7, 4.7k, 4,7k, R47, 10UF, 10MEG, 100nF50V and 10k\u00b11%. A comma followed by
    three digits may be a thousands separator, so it is not read.
    """
    match = _READABLE.match(value)
    if match is None or re.search(r",\d{3}", match[1]):
        return None
    prefix = _ALIASES.get(match[2] or "", match[2] or "")
    try:
        return scaled_nominal(match[1].replace(",", ".") or "0", prefix, match[3])
    except ValueError:
        return None


def parse_resistance_value(value: str) -> tuple[float, float | None]:
    """Read 2k2 or 2.2k, preserving tolerance and distinguishing milli from mega."""
    match = re.fullmatch(
        r"(\d+(?:\.\d+)?)(?:([kKmMrR])(\d+)?)?(?:Ω|[Oo]hms?|R)?"
        r"(?:[ \t]+(\d+(?:\.\d+)?)%)?",
        value,
    )
    if match is None:
        raise ValueError(f"Unparseable resistance {value!r}")
    nominal = scaled_nominal(match[1], match[2] or "", match[3])
    tolerance = float(match[4]) / 100 if match[4] is not None else None
    if tolerance is not None and not 0 <= tolerance < 1:
        raise ValueError("Invalid schematic resistance tolerance")
    return nominal, tolerance


def parse_resistance_ohms(value: str) -> float:
    """Preserve the established simulation API, sharing the schematic parser."""
    return parse_resistance_value(value)[0]


def parse_capacitance_value(value: str) -> tuple[float, float | None]:
    """Return nominal farads and optional printed voltage. Reject unknown suffixes.

    Voltage, tolerance and dielectric may follow in any order, each at most once.
    """
    head, *rest = re.split(r"[ \t]+|/", value)
    match = re.fullmatch(r"(\d+(?:\.\d+)?)(?:([pnu\u00b5\u03bcm])(\d+)?)?[Ff]?", head)
    if match is None:
        raise ValueError(f"Unparseable capacitance {value!r}")
    nominal = scaled_nominal(match[1], match[2] or "", match[3])
    voltage: float | None = None
    seen: set[str] = set()
    for word in rest:
        volts = re.fullmatch(r"(\d+(?:\.\d+)?)V|(\d+)V(\d+)", word)
        kind = (
            "voltage" if volts else
            "tolerance" if re.fullmatch(r"\u00b1?\d+(?:\.\d+)?%", word) else
            "dielectric" if re.fullmatch(r"X[5678][RSTU]|Y5V|Z5U|C0G|NP0", word) else ""
        )
        if not kind or kind in seen:
            raise ValueError(f"Unparseable capacitance {value!r}")
        seen.add(kind)
        if volts:
            voltage = float(volts[1] or f"{volts[2]}.{volts[3]}")
    if voltage is not None and (not math.isfinite(voltage) or voltage <= 0):
        raise ValueError("Invalid schematic capacitor voltage")
    return nominal, voltage


def parse_capacitance_farads(value: str) -> float:
    return parse_capacitance_value(value)[0]
