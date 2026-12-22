"""Rules 7.38-7.43: the circuit against datasheet facts about its parts.

The [real-mistakes test](docs/implementation/real-mistakes-test-2026-12-22.md) showed that most
missed mistakes need facts that a symbol does not hold: the real pinout, the package behind an
order number, the connection a pin demands. Those facts come only from reviewed component cards.
A part is recognised by its order number or value, so a project may use its own symbols.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import replace

from pcbsmith.circuit.models import ReviewFinding
from pcbsmith.components import (
    CardPin,
    ComponentCard,
    PinDemand,
    RecognisedPart,
    footprint_packages,
    recognise_part,
)
from pcbsmith.dc_network import PUSH_PULL
from pcbsmith.kicad.symbols import stacked_numbers
from pcbsmith.netlist_rules import (
    GROUND_PIN,
    SERIES_DAMPER_OHM,
    NetlistPart,
    NetlistPin,
    Severity,
    _finding,
    _Netlist,
    _ohms,
    is_fet,
)
from pcbsmith.schematic_autolayout import component_quantity

CARD_RULES = tuple(f"7.{n}" for n in range(38, 44))

# What a pin does, read from its name. Only functions whose exchange is a fault.
_ROLE_NAMES: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (role, re.compile(pattern, re.IGNORECASE)) for role, pattern in (
        ("gate", r"G\d?|GATE\d?"), ("source", r"S\d?|SOURCE\d?"), ("drain", r"D\d?|DRAIN\d?"),
        ("base", r"B\d?|BASE\d?"), ("emitter", r"E\d?|EMITTER\d?"),
        ("collector", r"C\d?|COLLECTOR\d?"), ("anode", r"A\d?|ANODE\d?"),
        ("cathode", r"K\d?|C\d?|KA?TH?ODE\d?|CATHODE\d?"),
        ("supply", r"V(CC|DD|IN|S|BAT)|VI"), ("output", r"V?OUT|VO"),
        ("data in", r"DIN?|DATA_?IN"), ("data out", r"DOU?T?|DATA_?OUT"),
    ))
_CARD_ROLE = {"gate": "gate", "source": "source", "drain": "drain", "base": "base",
              "emitter": "emitter", "collector": "collector", "anode": "anode",
              "cathode": "cathode", "gnd": "ground", "power_in": "supply",
              "power_out": "output"}
# Order numbers that spell out the inch size of a two-terminal part.
_SIZE_IN_NUMBER = re.compile(
    r"^(?:CRCW|C)(0201|0402|0603|0805|1206|1210|1812|2010|2512)[0-9A-Z]", re.IGNORECASE)
_SIZE_IN_FOOTPRINT = re.compile(r"(?:^|_)(0201|0402|0603|0805|1206|1210|1812|2010|2512)(?:_|$)")
# A P-channel transistor with this much left between source and gate is on, whatever the type.
STILL_ON_V = 3.0


def _roles_of(name: str, allowed: set[str]) -> set[str]:
    plain = re.sub(r"[~{}]", "", name)
    roles = {role for role, pattern in _ROLE_NAMES
             for piece in re.split(r"[/, ]", plain) if pattern.fullmatch(piece)}
    if GROUND_PIN.match(plain):
        roles.add("ground")
    return roles & allowed


def _card_roles(pin: CardPin, allowed: set[str]) -> set[str]:
    own = {_CARD_ROLE[pin.function]} if pin.function in _CARD_ROLE else set()
    return (own or _roles_of(pin.name, allowed)) | (_roles_of(pin.name, allowed) - {"output"})


def pinout_differences(part: NetlistPart, card: ComponentCard) -> list[tuple[NetlistPin, CardPin]]:
    """Pins drawn with a function that the real part has on another pin.

    The symbol the card was reviewed with is right by that review, even where its pin names
    mislead: KiCad's BAV99 draws both diodes correctly and calls the anode pin K.
    """
    if part.symbol == card.symbol:
        return []
    on_card = {p.number: p for p in card.pins}
    everything = {role for role, _ in _ROLE_NAMES} | {"ground"}
    known = {_CARD_ROLE[p.function] for p in card.pins if p.function in _CARD_ROLE}
    allowed = known | {r for p in card.pins for r in _roles_of(p.name, everything)}
    if "collector" in known:
        allowed.discard("cathode")
    elif "cathode" in known:
        allowed.discard("collector")
    if "drain" in known:  # D is a drain here, not data
        allowed -= {"data in", "data out"}
    names = {re.sub(r"\W", "", p.name).upper() for p in card.pins}
    wrong = []
    for pin in part.pins:
        real = on_card.get(pin.number)
        if real is None:
            continue
        drawn = _roles_of(pin.name, allowed)
        if drawn:
            if not drawn & _card_roles(real, allowed):
                wrong.append((pin, real))
            continue
        plain = re.sub(r"\W", "", pin.name).upper()
        if len(plain) > 1 and plain in names and not any(
            re.sub(r"\W", "", p.name).upper() == plain for p in card.pins
            if p.number == pin.number
        ):
            wrong.append((pin, real))
    return wrong


def with_card_facts(part: NetlistPart) -> NetlistPart:
    """Attach the reviewed card found by name, and its ratings when it is the same part."""
    found = recognise_part(part.mpn, part.value, part.footprint) if part.populated else None
    if found is None:
        return part
    changes: dict[str, object] = {"facts": found}
    if not part.limits and found.name.same_limits and found.package_fits is not False and (
        {n for p in part.pins for n in stacked_numbers(p.number)}
        <= {p.number for p in found.card.pins}
        and not pinout_differences(part, found.card)
    ):
        same = footprint_packages(part.footprint) & footprint_packages(found.card.footprint)
        changes["limits"] = tuple(sorted(
            (k, v) for k, v in found.card.limits.items() if same or not k.startswith("theta_")))
        changes["limits_source"] = f"component card {found.card.mpn}, matched by {found.text}"
        changes["optional_pins"] = part.optional_pins | frozenset(found.card.nc_pins())
    return replace(part, **changes)  # type: ignore[arg-type]


def _known(netlist: _Netlist) -> Iterable[tuple[NetlistPart, RecognisedPart]]:
    for part in netlist.parts:
        if part.facts is not None:
            yield part, part.facts


def _wired_as_card(part: NetlistPart, facts: RecognisedPart) -> bool:
    """The part's pin numbers mean what the card says, so pin facts apply."""
    return facts.package_fits is not False and not pinout_differences(part, facts.card)


def check_real_pinout(netlist: _Netlist) -> list[ReviewFinding]:
    """7.38: the symbol gives each pin number the function the real part has there."""
    findings = []
    for part, facts in _known(netlist):
        ref, card = part.reference, facts.card
        if facts.package_fits is False:
            netlist.assess("7.38", ref, "footprint is another package than the card describes")
            continue
        netlist.assess("7.38", ref)
        wrong = pinout_differences(part, card)
        if not wrong:
            continue
        shown = "; ".join(f"pin {pin.number} is drawn as {pin.name} but is {real.name}"
                          for pin, real in wrong[:6])
        sure = len(wrong) > 1 and facts.package_fits
        findings.append(_finding(
            "7.38", "blocker" if sure else "warning", ref,
            f"{ref} is a {facts.text}, whose pins differ from the symbol {part.symbol}: {shown} "
            f"(component card {card.mpn}, {wrong[0][1].locator})."
            + ("" if facts.package_fits else " Its footprint is not a package known here."),
            f"Use a symbol with {facts.text}'s own pin order, or order a part with the drawn one.",
            refs=[ref], pins=[f"{ref}.{pin.number}" for pin, _ in wrong],
        ))
    return findings


def check_ordered_package(netlist: _Netlist) -> list[ReviewFinding]:
    """7.39: the ordered part comes in the package the footprint is made for."""
    findings = []

    def add(part: NetlistPart, ordered: str, real: str) -> None:
        findings.append(_finding(
            "7.39", "blocker", part.reference,
            f"{part.reference} is ordered as {ordered}, which is {real}, but its footprint is "
            f"{part.footprint}. The part does not fit its pads.",
            "Change the order number or the footprint.", refs=[part.reference]))

    for part in netlist.parts:
        footprint = part.footprint.rsplit(":", 1)[-1]
        number, pads = _SIZE_IN_NUMBER.match(part.mpn), _SIZE_IN_FOOTPRINT.search(footprint)
        if part.family in {"resistor", "capacitor"} and number and pads:
            netlist.assess("7.39", part.reference)
            if number[1] != pads[1]:
                add(part, part.mpn, f"size {number[1]}")
        facts = part.facts
        if facts is None or not facts.name.orderable or facts.package_fits is None:
            continue
        netlist.assess("7.39", part.reference)
        if not facts.package_fits:
            add(part, facts.text, f"in {' or '.join(facts.name.packages)} "
                f"({facts.name.locator})")
    return findings


def _target(netlist: _Netlist, part: NetlistPart, to: str) -> tuple[str, set[str]]:
    """Words for a demand's far side, and its nets when it is a pin of the same part."""
    if not to.startswith("pin:"):
        return to, set()
    pin = next((p for p in part.pins if p.number == to[4:]), None)
    if pin is None or pin.net is None:
        return f"pin {to[4:]}", set()
    return f"pin {pin.number} ({pin.name})", netlist.near(pin.net)


def _judge_demand(
    netlist: _Netlist, part: NetlistPart, pin: NetlistPin, demand: PinDemand
) -> str:
    """What is wrong with the demanded connection, or nothing."""
    words, nets = _target(netlist, part, demand.to)

    def there(net: str | None) -> bool:
        if net is None:
            return False
        if demand.to == "ground":
            return netlist.is_ground(net)
        if demand.to != "supply":
            return net in nets
        # A symbol may type a reference pin as power_in; that alone makes its net no supply.
        return netlist.is_rail(net) and (netlist.voltage(net) is not None or any(
            m.pin.electrical_type == "power_out" or (
                m.pin.electrical_type == "power_in" and m.part is not part)
            for m in netlist.members[net]))

    if demand.kind == "not_tied":
        return f"is tied straight to {words} ({pin.net})" if there(pin.net) else ""
    if demand.kind == "joined":
        joined = there(pin.net) or (pin.net is not None and bool(netlist.near(pin.net) & nets))
        return "" if joined else f"must be joined to {words} but is on {pin.net or 'no net'}"
    if demand.kind == "not_above":
        own = netlist.voltage(pin.net)
        others = [v for net in nets if (v := netlist.voltage(net)) is not None]
        if own is None or not others or own <= max(others):
            return ""
        return f"is at {own:g} V, above {words} at {max(others):g} V"
    if demand.kind == "unused":
        used = pin.net is not None and any(
            m.part is not part and m.part.family != "testpoint" for m in netlist.members[pin.net])
        return f"is used by the module itself but is wired to {pin.net}" if used else ""
    if demand.kind == "boot_level":
        if pin.net is None:
            return ""
        around = netlist.near(pin.net, SERIES_DAMPER_OHM)
        high = netlist.is_rail(pin.net) and not netlist.is_ground(pin.net)
        low = netlist.is_ground(pin.net)
        up = any(netlist.pulls_to(n, "rail") for n in around)
        down = any(netlist.pulls_to(n, "ground") for n in around)
        if demand.level == "high" and (low or (down and not up and not high)):
            return f"must read HIGH at power-up but is {'on' if low else 'pulled to'} ground"
        if demand.level == "low" and (high or (up and not down and not low)):
            return f"must read LOW at power-up but is {'on' if high else 'pulled to'} a supply"
        drivers = [m for n in sorted(around) for m in netlist.members[n] if m.part is not part
                   and m.part.family == "other" and m.pin.electrical_type == "output"]
        if drivers and not high and not low:
            who = ", ".join(f"{m.part.reference} {m.pin.name}" for m in drivers)
            return (f"must read {demand.level.upper()} at power-up but is driven by {who}, so that "
                    "part decides whether this one starts")
        return ""
    unit = "uF" if demand.kind == "capacitor" else ""
    wanted = " to ".join(
        (f"{v * 1e6:.3g} uF" if unit else _ohms(v))
        for v in dict.fromkeys((demand.min_value, demand.max_value)) if v is not None)
    need = f"needs a {demand.kind}{f' of {wanted}' if wanted else ''} to {words}"
    if pin.net is None:
        return f"{need} but is open"
    if there(pin.net):
        return f"{need} but is joined to it directly"
    found = [m for net in netlist.near(pin.net) for m in netlist.two_terminal(net, demand.kind)
             if there(m.part.other_net(m.pin))]
    if not found:
        return f"{need} and has none"
    values = [component_quantity(m.part.value) for m in found]
    if any(v is None for v in values):
        netlist.assess("7.40", part.reference, f"value at {pin.name} unreadable")
        return ""
    total = (sum(v for v in values if v) if unit else
             1 / sum(1 / v for v in values if v) if all(values) else 0.0)
    refs = ", ".join(sorted(m.part.reference for m in found))
    if (demand.min_value is not None and total < demand.min_value * 0.95) or (
        demand.max_value is not None and total > demand.max_value * 1.05
    ):
        return f"{need}; {refs} gives {f'{total * 1e6:.3g} uF' if unit else _ohms(total)}"
    return ""


def check_pin_demands(netlist: _Netlist) -> list[ReviewFinding]:
    """7.40: pins that demand a certain part, level or freedom have it."""
    findings = []
    for part, facts in _known(netlist):
        if not facts.card.demands or not _wired_as_card(part, facts):
            continue
        ref = part.reference
        netlist.assess("7.40", ref)
        pins = {p.number: p for p in part.pins}
        for demand in facts.card.demands:
            pin = pins.get(demand.pin)
            applies = not demand.order_code or any(
                re.fullmatch(demand.order_code, text, re.IGNORECASE)
                for text in (part.mpn, part.value, facts.text))
            wrong = _judge_demand(netlist, part, pin, demand) if pin and applies else ""
            if pin is None or not wrong:
                continue
            findings.append(_finding(
                "7.40", demand.severity, f"{ref} {pin.name}",
                f"{ref} pin {pin.number} ({pin.name}) {wrong}. {demand.reason} "
                f"(component card {facts.card.mpn}, {demand.locator}).",
                "Wire the pin as the datasheet asks.", refs=[ref],
                nets=[pin.net] if pin.net else [], pins=[f"{ref}.{pin.number}"],
            ))
    return findings


_SLAVE_DATA_IN = re.compile(r"^(DI|SDI|SI|MOSI|DIN|SDIN)([/(].*|_?IO0)?$", re.IGNORECASE)
_SLAVE_DATA_OUT = re.compile(r"^(DO|SDO|SO|MISO|DOUT|SDOUT)([/(].*|_?IO1)?$", re.IGNORECASE)


def check_spi_ports(netlist: _Netlist) -> list[ReviewFinding]:
    """7.43: a controller's fixed SPI data pins meet the right data pins of the other chip."""
    findings = []
    for part, facts in _known(netlist):
        ports = {p.number: p.spi_data for p in facts.card.pins if p.spi_data}
        if not ports or not _wired_as_card(part, facts):
            continue
        crossed: dict[tuple[str, str], dict[str, NetlistPin]] = {}
        for pin in part.pins:
            if pin.number not in ports or pin.net is None:
                continue
            port, line = ports[pin.number].split()
            for near in netlist.near(pin.net, SERIES_DAMPER_OHM):
                for m in netlist.members[near]:
                    if m.part.family != "other" or m.part is part or not any(
                        re.match(r"^\W*N?(CS|SS|CE)", p.name, re.IGNORECASE) for p in m.part.pins
                    ):
                        continue
                    netlist.assess("7.43", part.reference)
                    if line == "RX" and _SLAVE_DATA_IN.match(m.pin.name) or (
                        line == "TX" and _SLAVE_DATA_OUT.match(m.pin.name)
                    ):
                        crossed.setdefault((m.part.reference, port), {})[line] = pin
        for (other, port), lines in sorted(crossed.items()):
            if len(lines) < 2:
                continue  # one line alone may be a different use of the pin
            rx, tx = lines["RX"], lines["TX"]
            findings.append(_finding(
                "7.43", "warning", f"{part.reference} {port} to {other}",
                f"{part.reference}'s {port} data lines are crossed at {other}: {rx.name} can only "
                f"receive on {port} but goes to {other}'s data input, and {tx.name} can only send "
                f"but goes to its data output (component card {facts.card.mpn}).",
                f"Exchange {rx.net} and {tx.net}, or confirm that software drives these pins "
                "without the SPI hardware.",
                refs=[part.reference, other], nets=[str(rx.net), str(tx.net)],
                pins=[f"{part.reference}.{rx.number}", f"{part.reference}.{tx.number}"]))
    return findings


def _resting_voltage(netlist: _Netlist, net: str) -> float | None:
    """A net's DC level when only resistors to known voltages set it."""
    known = netlist.voltage(net)
    if known is not None:
        return known
    flow = conductance = 0.0
    for m in netlist.members[net]:
        if m.part.family == "resistor":
            far, ohm = netlist.voltage(m.part.other_net(m.pin)), component_quantity(m.part.value)
            if far is not None and ohm:
                flow, conductance = flow + far / ohm, conductance + 1 / ohm
        elif m.pin.electrical_type in PUSH_PULL:
            return None
    pulls = len(netlist.pulls_to(net, "rail")), len(netlist.pulls_to(net, "ground"))
    return flow / conductance if conductance and all(pulls) else None


def check_input_range(netlist: _Netlist) -> list[ReviewFinding]:
    """7.41: an amplifier or comparator sees input voltages it can handle."""
    findings = []
    for part, facts in _known(netlist):
        below = part.limit("vicm_below_supply_v")
        if below is None or not _wired_as_card(part, facts):
            continue
        ref, supply = part.reference, netlist.supply_voltage(part)
        netlist.assess("7.41", ref, "supply voltage unknown" if supply is None else "")
        if supply is None:
            continue
        ceiling = supply - below
        functions = {p.number: p for p in facts.card.pins}
        channels: dict[str, list[tuple[NetlistPin, float | None]]] = {}
        for pin in part.pins:
            real = functions.get(pin.number)
            if real is None or real.function != "input" or pin.net is None:
                continue
            channel = "".join(re.findall(r"\d|(?<=[A-Z])[A-D](?=[+-])|(?<=IN)[A-D]", real.name))
            channels.setdefault(channel, []).append((pin, _resting_voltage(netlist, pin.net)))
        comparator = "comparator" in facts.card.description.lower()
        for inputs in channels.values():
            high = [(p, v) for p, v in inputs if v is not None and v > ceiling + 0.05]
            # A comparator still decides correctly while one of its inputs is in range.
            if not high or (comparator and len(high) < len(inputs)):
                continue
            shown = " and ".join(f"{p.name} on {p.net} at {v:.3g} V" for p, v in high)
            findings.append(_finding(
                "7.41", "warning", f"{ref} {high[0][0].name}",
                f"{ref} runs from {supply:g} V and handles inputs up to {ceiling:.3g} V "
                f"({part.limits_source}), but {shown}. Above that its output is not defined.",
                "Lower the input voltage, raise the supply, or use a rail-to-rail input part.",
                refs=[ref], nets=[p.net or "" for p, _ in high],
                pins=[f"{ref}.{p.number}" for p, _ in high]))
    return findings


def _drive_levels(netlist: _Netlist, gate: str) -> tuple[list[float], list[float]]:
    """HIGH levels at a gate: those a pull-up sets, and those of push-pull outputs."""
    around = netlist.near(gate, SERIES_DAMPER_OHM)
    pulls = [v for n in around for m in netlist.pulls_to(n, "rail")
             if (v := netlist.voltage(m.part.other_net(m.pin))) is not None]
    outputs = [v for n in around for m in netlist.members[n]
               if m.part.family == "other" and not is_fet(m.part)
               and m.pin.electrical_type in PUSH_PULL
               and (v := netlist.supply_voltage(m.part)) is not None]
    return pulls, outputs


def _has_gate_clamp(netlist: _Netlist, gate: str, source: str) -> bool:
    return any(re.search(r"zener|tvs", f"{m.part.name} {m.part.description}", re.IGNORECASE)
               and source in {p.net for p in m.part.pins}
               for n in netlist.near(gate, SERIES_DAMPER_OHM) for m in netlist.members[n])


def check_gate_drive(netlist: _Netlist) -> list[ReviewFinding]:
    """7.42: the gate voltage turns the MOSFET fully on and off, inside its rating."""
    findings = []
    for part in netlist.parts:
        pins = {p.name: p.net for p in part.pins}
        gate, source, ref = pins.get("G"), pins.get("S"), part.reference
        if not is_fet(part) or not part.polarity or gate is None or source is None:
            continue
        vs, direct = netlist.voltage(source), netlist.voltage(gate)
        if vs is None or gate == source:
            continue
        netlist.assess("7.42", ref)
        pulls, outputs = _drive_levels(netlist, gate)
        limit, card = part.limit, part.limits_source

        def add(severity: Severity, text: str, action: str, ref: str = ref,
                nets: tuple[str, str] = (gate, source)) -> None:
            findings.append(_finding("7.42", severity, ref, text, action, refs=[ref], nets=nets))

        if part.polarity == "N":
            highs = [direct] if direct is not None else pulls or outputs
            if not highs or max(highs) <= vs:
                continue
            drive = max(highs) - vs
            threshold, rated = limit("vgs_th_max_v"), limit("vgs_drive_min_v")
            if threshold is not None and drive < threshold:
                add("warning", f"{ref}'s gate gets {drive:.3g} V, but this type may need up to "
                    f"{threshold:g} V to start conducting ({card}).",
                    "Use a logic-level MOSFET or a higher gate voltage.")
            elif rated is not None and drive < rated * 0.95:
                add("style", f"{ref}'s gate gets {drive:.3g} V; its on-resistance is stated only "
                    f"from {rated:g} V ({card}). Fine for small signals, uncertain for loads.",
                    "For a load, choose a MOSFET rated at this gate voltage.")
        else:
            drive = vs  # the gate is taken to ground to switch it on
            if outputs and not pulls and vs - max(outputs) >= STILL_ON_V:
                add("blocker", f"{ref} is a P-channel MOSFET with its source on {vs:g} V, but its "
                    f"gate is driven by an output that only reaches {max(outputs):g} V. "
                    f"{vs - max(outputs):.3g} V remain between source and gate, so it never "
                    "turns off.", "Drive the gate through an N-channel or NPN stage with a "
                    f"pull-up to {source}.")
        most = limit("vgs_max_v")
        held = direct == 0 or any(netlist.pulls_to(n, "ground")
                                  for n in netlist.near(gate, SERIES_DAMPER_OHM))
        if most is not None and drive > most and (part.polarity == "N" or held) and (
            not _has_gate_clamp(netlist, gate, source)
        ):
            add("blocker", f"{ref} gets {drive:.3g} V between gate and source; it is rated for "
                f"{most:g} V ({card}).", "Add a gate-source Zener with a series resistor, or a "
                "divider.")
    return findings


def check_card_rules(netlist: _Netlist) -> list[ReviewFinding]:
    return [
        *check_real_pinout(netlist),
        *check_ordered_package(netlist),
        *check_pin_demands(netlist),
        *check_input_range(netlist),
        *check_gate_drive(netlist),
        *check_spi_ports(netlist),
    ]
