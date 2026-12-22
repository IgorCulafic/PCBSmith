"""Check a PCB design form, step by step. Plain Python 3.9 or newer, no other software needed.

    python check_design.py --blank > design.json      an empty form
    python check_design.py --facts MCP73831           verified facts of a part, ready to paste
    python check_design.py design.json --step 4       check steps 1 to 4 while you work
    python check_design.py design.json                check everything

The form follows the steps of docs/how-to-design-a-pcb.md. The program counts, compares and
measures what is written in the form. It cannot know whether the circuit does what the customer
wants, so a clean result means "complete and consistent", never "approved".
Exit code: 0 nothing to fix, 1 something to fix, 2 the form cannot be read.
"""

from __future__ import annotations

import argparse
import ast
import json
import math
import operator
import re
import sys
from collections import Counter
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

FORM = "pcb-design-form-1"
CARDS = Path(__file__).resolve().parents[1] / "ai_assets" / "components"

KINDS = {
    "power_in": "takes its supply here",
    "power_out": "gives a supply (regulator output, battery plus, plug)",
    "ground": "0 V, also a ground tab or shield",
    "input": "only listens",
    "output": "drives high and low by itself",
    "open_drain": "only pulls low; needs a pull-up",
    "io": "input or output, set by the program",
    "passive": "everything else: contact, coil, resistor end, feedback, crystal",
    "nc": "the datasheet says no connection or do not use",
}
CARD_KINDS = {
    "power_in": "power_in", "gnd": "ground", "power_out": "power_out", "regulator_out": "power_out",
    "output": "output", "digital_out": "output", "interrupt_out": "output",
    "open_drain": "open_drain", "nc": "nc", "reserved": "nc",
    **dict.fromkeys(("input", "enable", "control_in", "reset", "clock_in", "sync_in",
                     "address_select", "gate", "base"), "input"),
    **dict.fromkeys(("gpio", "digital_io", "boot", "protected_io", "i2c_scl", "i2c_sda"), "io"),
}
# Body with solder pads, longest side first, for parts whose package name says it all.
SIZES = {"0402": (1.0, 0.5), "0603": (1.6, 0.8), "0805": (2.0, 1.25), "1206": (3.2, 1.6),
         "1210": (3.2, 2.5), "1812": (4.5, 3.2), "2512": (6.3, 3.2)}
CHIP_SIZE = re.compile(r"(?<!\d)(0402|0603|0805|1206|1210|1812|2512)(?!\d)")
CONNECTOR = re.compile(r"^(J|P|CN|CON|X|T|TB|K)[_\d]")
CAPACITOR = re.compile(r"^C[A-Z]?[_\d]")
FILLER = re.compile(r"^\s*(|\.+|\?+|-+|x+|tbd|todo|n/?a|none|unknown|<.*>)\s*$", re.IGNORECASE)

PULL_HINT = (" (is there a pull-up inside a chip or on a connected module? Write 'pull' at that "
             "pin with what it is and where you read it, and add no second one)")
FAR_MM = 6.0  # a capacitor farther than this from its chip does not serve it
NEAR_MM = 3.0
CLOSE_MM = 0.2
LOOP_FAR_MM = 10.0  # the diode of a switching regulator belongs beside its chip
LOOP_NEAR_MM = 5.0
BULK_LOAD_A = 0.1  # below this all loads together, small capacitors do
BULK_F = 4.5e-6  # less than this on an incoming supply stores nothing worth mentioning
CAPACITY = re.compile(r"(\d+(?:\.\d+)?)\s*([pnuµμm])\s*F?(?![a-z0-9])", re.IGNORECASE)

BLANK: dict[str, Any] = {
    "form": FORM,
    "title": "<name of the board>",
    "step1_request": {
        "wishes": [{"customer_says": "<one wish, in the customer's words>",
                    "how": "<how the design fulfils it at full size, or why it is impossible>",
                    "fulfilled_by": ["<reference>"]}],
        "supplies": [{"net": "<net name>", "min_v": None, "max_v": None, "max_a": None,
                      "basis": "<given, assumed or datasheet>"}],
        "loads": [{"name": "<what draws the current>", "net": "<supply net>", "normal_a": None,
                   "peak_a": None, "basis": "<given, assumed or datasheet>"}],
        "temperature_c": [None, None],
        "max_board_mm": [None, None],
        "assumptions": [],
        "open_questions": [],
    },
    "step2_facts": {"<order number>": {
        "source": {"document": "<datasheet number or title>", "revision": "<revision or date>",
                   "page": "<pages>", "url": "<maker's site>"},
        "body_mm": [None, None], "mount": "smd", "numbering": "<single, dual, quad or other>",
        "supply_v": [None, None],
        "pins": {"1": {"name": "<name>", "kind": "<" + " | ".join(KINDS) + ">"}}}},
    "step2_parts": [{"ref": "<R1>", "part": "<order number or type>", "value": "<value>",
                     "package": "<package>", "purpose": "<why it is there>"}],
    "step4_nets": {"<net name>": ["<REF.PIN>", "<REF.PIN>"]},
    "step4_no_connect": {"<REF.PIN>": "<reason from the datasheet>"},
    "step4_voltages": {"<net name>": [None, None]},
    "step5_calculations": [{"what": "<what is calculated>", "for": ["<reference>"],
                            "expression": "<(14.8 - 3.3) * 0.05>", "result": None, "unit": "<W>",
                            "limit": "<<= 0.6>"}],
    "step6_board": {"width_mm": None, "height_mm": None, "layers": 2},
    "step6_placement": {"<reference>": {"x_mm": None, "y_mm": None, "rotation": 0, "side": "top"}},
    "step6_capacitors": {"<C1>": ["<REF.PIN of the supply pin it serves>"]},
    "step7_tracks": {"<net name>": {"width_mm": None, "current_a": None}},
    "step7_layout": ["<ground area, keep-out areas, what is routed first and how>"],
    "step8_before_order": ["<check>"],
    "step10_first_power_up": ["<step>"],
}
SECTIONS = (  # guide step, key, type, words for people
    (1, "step1_request", dict, "the request"),
    (2, "step2_facts", dict, "facts from the datasheets"),
    (2, "step2_parts", list, "the part list"),
    (4, "step4_nets", dict, "the net table"),
    (4, "step4_no_connect", dict, "the pins left open"),
    (4, "step4_voltages", dict, "lowest and highest voltage of each supply net"),
    (5, "step5_calculations", list, "the calculations"),
    (6, "step6_board", dict, "the board size"),
    (6, "step6_placement", dict, "the positions"),
    (6, "step6_capacitors", dict, "which supply pin each capacitor serves"),
    (7, "step7_tracks", dict, "track widths and currents"),
    (7, "step7_layout", list, "ground area, keep-out areas, order of routing"),
    (8, "step8_before_order", list, "checks before the order"),
    (10, "step10_first_power_up", list, "steps of the first power-up"),
)
NOT_CHECKED = (
    "whether the circuit does what the customer wants, and whether the facts are true",
    "footprints, tracks, spacing, ground area, plug direction, noise and program",
)


class FormError(ValueError):
    """The file is not a readable form."""


class Report:
    def __init__(self) -> None:
        self.found: list[tuple[str, int, str, str]] = []

    def fix(self, step: int, where: str, text: str) -> None:
        self.found.append(("FIX", step, where, text))

    def ask(self, step: int, where: str, text: str) -> None:
        self.found.append(("CHECK", step, where, text))

    def count(self, level: str) -> int:
        return sum(f[0] == level for f in self.found)


# ---------------------------------------------------------------- small helpers


def number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return float(value)


def pair(value: object) -> tuple[float, float] | None:
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        return None
    a, b = number(value[0]), number(value[1])
    return None if a is None or b is None else (a, b)


def filled(value: object) -> bool:
    return isinstance(value, str) and not FILLER.match(value)


def texts(value: object) -> list[str]:
    if isinstance(value, str):
        value = [value]
    return [v for v in value if filled(v)] if isinstance(value, list) else []


def rows(value: object) -> list[dict[str, Any]]:
    return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []


def table(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def natural(text: str) -> list[object]:
    return [(0, int(t)) if t.isdigit() else (1, t) for t in re.split(r"(\d+)", text) if t]


_OPERATORS: dict[type, Callable[..., float]] = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
    ast.USub: operator.neg, ast.UAdd: operator.pos,
}
_FUNCTIONS: dict[str, Callable[..., float]] = {
    "sqrt": math.sqrt, "ln": math.log, "log10": math.log10, "exp": math.exp,
    "min": min, "max": max, "abs": abs}


def calculate(expression: str) -> float:
    """Work out plain arithmetic. Nothing else is accepted, so a form cannot run code."""

    def value(node: ast.AST) -> float:
        if isinstance(node, ast.Constant) and number(node.value) is not None:
            return float(node.value)  # type: ignore[arg-type]
        if isinstance(node, ast.Name) and node.id == "pi":
            return math.pi
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Pow):
            base, power = value(node.left), value(node.right)
            if abs(power) > 20:
                raise FormError("power too large")
            return float(base ** power)
        if isinstance(node, ast.BinOp) and type(node.op) in _OPERATORS:
            return _OPERATORS[type(node.op)](value(node.left), value(node.right))
        if isinstance(node, ast.UnaryOp) and type(node.op) in _OPERATORS:
            return _OPERATORS[type(node.op)](value(node.operand))
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id in _FUNCTIONS and not node.keywords):
            return float(_FUNCTIONS[node.func.id](*(value(a) for a in node.args)))
        raise FormError("only numbers, + - * / ** ( ), pi and " + ", ".join(_FUNCTIONS))

    if len(expression) > 500:
        raise FormError("longer than 500 characters")
    try:
        result = value(ast.parse(expression.replace("^", "**").strip(), mode="eval").body)
    except FormError:
        raise
    except (SyntaxError, ArithmeticError, ValueError, TypeError, RecursionError) as error:
        raise FormError(str(error) or type(error).__name__) from None
    if not isinstance(result, float) or not math.isfinite(result):
        raise FormError("no finite number")
    return result


def within(result: float, limit: str) -> bool | None:
    """Is the result inside '<= 5', '>= 5' or '4.9 .. 5.1'? None when that cannot be read."""
    text = limit.strip().replace("≤", "<=").replace("≥", ">=")
    one = re.fullmatch(r"(<=?|>=?)\s*([-+\d.eE]+)(?:[^\d.].*)?", text)
    two = re.fullmatch(r"([-+\d.eE]+?)\s*\.\.\s*([-+\d.eE]+)(?:[^\d.].*)?", text)
    try:
        if one:
            compare = {"<": operator.lt, "<=": operator.le, ">": operator.gt, ">=": operator.ge}
            return bool(compare[one[1]](result, float(one[2])))
        if two:
            return float(two[1]) <= result <= float(two[2])
    except ValueError:
        pass
    return None


# ---------------------------------------------------------------- verified part cards


def cards(folder: Path = CARDS) -> list[dict[str, Any]]:
    if not folder.is_dir():
        return []
    found = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(folder.glob("*.json"))]
    return [c for c in found if c.get("support_status") == "reviewed" and c.get("pins")]


def card_for(part: str, package: str = "", folder: Path = CARDS) -> dict[str, Any] | None:
    """The one card that names this part, or None when there is none or more than one."""
    hits = []
    plain = re.sub(r"[\s_]", "-", package).upper()
    for card in cards(folder):
        for name in card.get("part_names") or [{"pattern": re.escape(card["mpn"]), "packages": []}]:
            if re.fullmatch(name["pattern"], part.strip(), re.IGNORECASE):
                fits = any(re.search(re.escape(p) + r"(?![-\d])", plain) for p in name["packages"])
                hits.append((card, fits))
    chosen = [c for c, fits in hits if fits] or [c for c, _ in hits]
    return chosen[0] if len({c["mpn"] for c in chosen}) == 1 else None


def card_supply(card: dict[str, Any]) -> list[float | None]:
    limits = card.get("limits", {})

    def first(end: str) -> float | None:
        return next((limits[k] for k in (f"vcc_{end}_v", f"vdd_{end}_v", f"vin_{end}_v")
                     if k in limits), None)

    return [first("min"), first("max")]


def card_kind(pin: dict[str, Any]) -> str:
    name = pin["name"].upper()
    if re.match(r"[ADP]?GND|VSS", name):
        return "ground"
    if name in ("BST", "BOOST", "CB"):  # capacitor of a converter's upper switch
        return "passive"
    return CARD_KINDS.get(pin["function"], "passive")


def facts_from_card(card: dict[str, Any]) -> dict[str, Any]:
    dropout = card.get("limits", {}).get("dropout_v")
    return {
        "source": {"document": "PCBSmith part card " + card["mpn"], "revision": "reviewed",
                   "page": " | ".join(sorted({p["locator"] for p in card["pins"]
                                             if p.get("locator")})[:3]) or "see the card",
                   "url": table(card.get("datasheet")).get("source_url") or ""},
        "body_mm": [None, None], "mount": "smd", "numbering": "", "supply_v": card_supply(card),
        **({} if dropout is None else {"dropout_v": dropout}),
        "pins": {p["number"]: {"name": p["name"], "kind": card_kind(p),
                               **({"note": p["note"]} if p.get("note") else {})}
                 for p in card["pins"]},
    }


def compare_with_card(form: Form, name: str, facts: dict[str, Any], out: Report) -> None:
    package = next((str(p.get("package", "")) for p in form.parts.values()
                    if p.get("part") == name), "")
    card = card_for(name, package)
    if card is None:
        return
    ours = {p["number"]: re.sub(r"\W", "", p["name"]).upper() for p in card["pins"]}
    theirs = {k: re.sub(r"\W", "", str(table(v).get("name", ""))).upper()
              for k, v in table(facts.get("pins")).items()}
    wrong = [k for k in theirs if k in ours and theirs[k] != ours[k]
             and theirs[k] in ours.values() and ours[k] in theirs.values()]
    if wrong:
        out.fix(2, name, "pins are swapped against our checked card: " + ", ".join(
            f"pin {k} is {ours[k]}, not {theirs[k]}" for k in sorted(wrong, key=natural)))
    top, stated = card_supply(card)[1], table({"v": facts.get("supply_v")}).get("v")
    high = number(stated[1]) if isinstance(stated, list) and len(stated) == 2 else None
    if top is not None and high is not None and high > top * 1.001:
        out.fix(2, name, f"highest supply {high:g} V, but our checked card says {top:g} V")


# ---------------------------------------------------------------- the form


class Form:
    """The filled form with the look-ups that several checks need."""

    def __init__(self, data: dict[str, Any]) -> None:
        self.data = data
        self.request = table(data.get("step1_request"))
        self.facts = table(data.get("step2_facts"))
        self.parts = {p["ref"]: p for p in rows(data.get("step2_parts")) if filled(p.get("ref"))}
        self.nets = {n: [p for p in pins if isinstance(p, str)]
                     for n, pins in table(data.get("step4_nets")).items()
                     if isinstance(pins, list) and filled(n)}
        self.open = table(data.get("step4_no_connect"))
        self.volts = {n: v for n, value in table(data.get("step4_voltages")).items()
                      if (v := pair(value))}
        self.places = table(data.get("step6_placement"))
        self.net_of: dict[str, str] = {}
        for net, pins in self.nets.items():
            for pin in pins:
                self.net_of.setdefault(pin, net)

    def fact(self, ref: str) -> dict[str, Any]:
        return table(self.facts.get(str(table(self.parts.get(ref)).get("part"))))

    def pins(self, ref: str) -> dict[str, dict[str, Any]]:
        return {str(k): table(v) for k, v in table(self.fact(ref).get("pins")).items()}

    def kind(self, pin: str) -> str:
        ref, _, num = pin.partition(".")
        return str(self.pins(ref).get(num, {}).get("kind", "passive"))

    def is_chip(self, ref: str) -> bool:
        """It takes a supply and works with it, so it is no connector and no bare transistor."""
        return any(p.get("kind") == "power_in" for p in self.pins(ref).values())

    def size(self, ref: str) -> tuple[float, float] | None:
        part = self.parts[ref]
        given = pair(part.get("body_mm")) or pair(self.fact(ref).get("body_mm"))
        if given:
            return given
        named = CHIP_SIZE.search(str(part.get("package", "")))
        return SIZES[named[1]] if named else None

    def box(self, ref: str) -> Box | None:
        place, size = table(self.places.get(ref)), self.size(ref) if ref in self.parts else None
        x, y = number(place.get("x_mm")), number(place.get("y_mm"))
        turn = number(place.get("rotation", 0))
        if size is None or x is None or y is None or turn is None:
            return None
        return Box(x, y, size[0], size[1], turn)

    def pin_at(self, pin: str) -> tuple[float, float] | None:
        """Where a pin of a two-row or four-sided chip is on the board, pin 1 at the top left."""
        ref, _, num = pin.partition(".")
        if stated := pair(table(table(self.places.get(ref)).get("pins_at_mm")).get(num)):
            return stated
        fact, box = self.fact(ref), self.box(ref)
        total = sum(k.isdigit() for k in self.pins(ref))
        rows, pitch = fact.get("numbering"), number(fact.get("pitch_mm"))
        if box is None or not num.isdigit() or rows not in ("single", "dual", "quad"):
            return None
        spot = pin_spot(int(num), total, rows, pitch, box.w, box.h)
        return spot and box.point(*spot)

    def through_hole(self, ref: str) -> bool:
        return "tht" in (self.parts[ref].get("mount"), self.fact(ref).get("mount"))

    def grounds(self) -> set[str]:
        named = {n for n in self.nets if re.search(r"(^|[^A-Z])[ADP]?GND|^V?SS$|^0V$", n.upper())}
        return named | {n for n, pins in self.nets.items()
                        if sum(self.kind(p) == "ground" for p in pins) > 1}

    def refs_on(self, net: str) -> set[str]:
        return {p.partition(".")[0] for p in self.nets.get(net, [])}

    def farads(self, ref: str) -> float | None:
        part = self.parts[ref]
        for key in ("value", "part"):
            if hit := CAPACITY.search(str(part.get(key, ""))):
                return float(hit[1]) * {"p": 1e-12, "n": 1e-9, "m": 1e-3}.get(hit[2].lower(), 1e-6)
        return None


class Box:
    """A part's body on the board: a rectangle, turned counter-clockwise by ``turn`` degrees."""

    def __init__(self, x: float, y: float, w: float, h: float, turn: float) -> None:
        self.x, self.y, self.w, self.h = x, y, w, h
        a = math.radians(turn)
        self.axes = ((math.cos(a), -math.sin(a)), (math.sin(a), math.cos(a)))
        self.corners = [self.point(i * w / 2, j * h / 2)
                        for i, j in ((-1, -1), (1, -1), (1, 1), (-1, 1))]

    def point(self, right: float, down: float) -> tuple[float, float]:
        """A point of the unturned part, measured from its centre, on the board."""
        (ux, uy), (vx, vy) = self.axes
        return self.x + right * ux + down * vx, self.y + right * uy + down * vy

    def reach(self, p: tuple[float, float]) -> float:
        """Distance from a point to this body, 0 inside it."""
        dx, dy = p[0] - self.x, p[1] - self.y
        (ux, uy), (vx, vy) = self.axes
        return math.hypot(max(0.0, abs(dx * ux + dy * uy) - self.w / 2),
                          max(0.0, abs(dx * vx + dy * vy) - self.h / 2))

    def limits(self) -> tuple[float, float, float, float]:
        xs, ys = zip(*self.corners)  # noqa: B905 - Python 3.9 has no strict
        return min(xs), min(ys), max(xs), max(ys)

    def overlap(self, other: Box) -> float:
        """How deep the two bodies lie in each other; 0 or less when they do not."""
        depth = math.inf
        for ax, ay in (*self.axes, *other.axes):
            a = [x * ax + y * ay for x, y in self.corners]
            b = [x * ax + y * ay for x, y in other.corners]
            depth = min(depth, min(max(a), max(b)) - max(min(a), min(b)))
        return depth

    def gap(self, other: Box) -> float:
        """Shortest distance between the two outlines, 0 when they touch or overlap."""
        if self.overlap(other) > 0:
            return 0.0
        return min(_to_edge(p, q, r)
                   for one, two in ((self, other), (other, self))
                   for p in one.corners
                   for q, r in zip(two.corners, two.corners[1:] + two.corners[:1]))  # noqa: B905


def _to_edge(p: tuple[float, float], a: tuple[float, float], b: tuple[float, float]) -> float:
    dx, dy = b[0] - a[0], b[1] - a[1]
    length = dx * dx + dy * dy
    t = 0.0 if length == 0 else ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / length
    t = max(0.0, min(1.0, t))
    return math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dy)


def pin_spot(pin: int, total: int, rows: str, pitch: float | None, w: float, h: float
             ) -> tuple[float, float] | None:
    """Pin position from the part's centre: right and down. Counting starts at the top left and
    goes down the left side, then counter-clockwise. A last odd pin is the pad underneath.
    ``single`` has pins 1 to 3 on the left and a tab on the right (SOT-223, SOT-89)."""
    quad = rows == "quad"
    if rows == "single":
        return (-w / 2, (pin - 2) * (pitch or 2.3)) if pin <= 3 else (w / 2, 0.0)
    if not quad and total in (3, 5):  # SOT-23 and SOT-23-5: pins missing on the right side
        left = (total + 1) // 2
        step = pitch or 0.95
        if pin <= left:
            return -w / 2, (pin - (left + 1) / 2) * step * (2 if total == 3 else 1)
        return w / 2, 0.0 if total == 3 else (step if pin == 4 else -step)
    sides = 4 if quad else 2
    each = total // sides
    if each < 1 or pin > each * sides:
        return (0.0, 0.0) if pin <= total else None
    side, place = divmod(pin - 1, each)
    long = h if side % 2 == 0 or not quad else w
    along = (place - (each - 1) / 2) * (pitch or long / (each + 1))
    if not quad:
        return (-w / 2, along) if side == 0 else (w / 2, -along)
    return ((-w / 2, along), (along, h / 2), (w / 2, -along), (-along, -h / 2))[side]


# ---------------------------------------------------------------- the checks, by guide step


def check_request(form: Form, out: Report) -> None:
    r = form.request
    wishes = rows(r.get("wishes"))
    if not wishes:
        out.fix(1, "wishes", "list every wish of the customer, one by one")
    for i, wish in enumerate(wishes, 1):
        if not filled(wish.get("customer_says")) or not filled(wish.get("how")):
            out.fix(1, f"wish {i}", "needs 'customer_says' and 'how'")
    for key in ("supplies", "loads"):
        if not rows(r.get(key)):
            out.fix(1, key, "is empty")
    for s in rows(r.get("supplies")):
        name = str(s.get("net"))
        low, high = number(s.get("min_v")), number(s.get("max_v"))
        if low is None or high is None or low > high:
            out.fix(1, name, "supply needs 'min_v' and 'max_v', lowest first")
        if (number(s.get("max_a")) or 0) <= 0:
            out.fix(1, name, "supply needs 'max_a', the current it can really give")
        if not filled(s.get("basis")):
            out.fix(1, name, "say whether these numbers are given, assumed or from a datasheet")
    for load in rows(r.get("loads")):
        name = str(load.get("name"))
        normal, peak = number(load.get("normal_a")), number(load.get("peak_a"))
        if normal is None or peak is None or peak < normal:
            out.fix(1, name, "load needs 'normal_a' and 'peak_a' (peak at least normal)")
        if not filled(load.get("basis")):
            out.fix(1, name, "say whether these numbers are given, assumed or from a datasheet")
    for s in rows(r.get("supplies")):
        limit = number(s.get("max_a"))
        total = sum(number(x.get("normal_a")) or 0 for x in rows(r.get("loads"))
                    if x.get("net") == s.get("net"))
        if limit and total > limit:
            out.fix(1, str(s.get("net")), f"loads take {total:g} A, the supply gives {limit:g} A")
    heat = pair(r.get("temperature_c"))
    if heat is None or heat[0] > heat[1]:
        out.fix(1, "temperature_c", "needs lowest and highest temperature")


def check_parts(form: Form, out: Report) -> None:
    listed = [str(p.get("ref")) for p in rows(form.data.get("step2_parts"))]
    for ref, times in Counter(listed).items():
        if times > 1:
            out.fix(2, ref, f"this reference is used {times} times")
        if not re.fullmatch(r"[A-Za-z]+\d+", ref):
            out.fix(2, ref, "a reference is letters plus a number, like R1")
    for ref, part in form.parts.items():
        missing = [k for k in ("part", "value", "package", "purpose") if not filled(part.get(k))]
        if missing:
            out.fix(2, ref, "missing: " + ", ".join(missing))
        if CAPACITOR.match(ref) and number(part.get("rated_v")) is None:
            out.fix(2, ref, "write 'rated_v', the voltage marked on this capacitor")
    for i, wish in enumerate(rows(form.request.get("wishes")), 1):
        for ref in texts(wish.get("fulfilled_by")):
            if ref not in form.parts:
                out.fix(2, f"wish {i}", f"is fulfilled by {ref}, which is not in the part list")
    used = {str(p.get("part")) for p in form.parts.values()}
    for name, raw in form.facts.items():
        facts = table(raw)
        if name not in used:
            out.ask(2, name, "has facts but is not in the part list; is the name spelled the same?")
        source = table(facts.get("source"))
        if not (filled(source.get("document")) and filled(str(source.get("page", "")))):
            if filled(facts.get("not_checked")):
                out.ask(2, name, "facts were NOT checked in a datasheet: " + facts["not_checked"])
            else:
                out.fix(2, name, "needs 'source' with document and page, or 'not_checked' with "
                                 "the reason")
        if not table(facts.get("pins")):
            out.fix(2, name, "needs its complete pin table")
        for num, pin in table(facts.get("pins")).items():
            if not filled(table(pin).get("name")) or table(pin).get("kind") not in KINDS:
                out.fix(2, f"{name} pin {num}", "needs a name and one kind of: " + ", ".join(KINDS))
        compare_with_card(form, name, facts, out)


def pins_named(form: Form, ref: str) -> set[str]:
    return {p.partition(".")[2] for p in (*form.net_of, *form.open)
            if p.partition(".")[0] == ref}


def check_nets(form: Form, out: Report) -> None:
    raw = table(form.data.get("step4_nets"))
    for net, value in raw.items():
        if not isinstance(value, list) or not all(isinstance(p, str) for p in value):
            out.fix(4, net, "must be a list of pins like \"U1.3\"")
    seen: Counter[str] = Counter(p for pins in form.nets.values() for p in pins)
    for pin, times in seen.items():
        ref, dot, num = pin.partition(".")
        if not dot or ref not in form.parts:
            out.fix(4, pin, f"no part {ref!r} in the part list")
        elif form.pins(ref) and num not in form.pins(ref):
            out.fix(4, pin, f"{form.parts[ref]['part']} has no pin {num}")
        if times > 1:
            nets = [n for n, pins in form.nets.items() if pin in pins]
            out.fix(4, pin, f"is listed {times} times: " + ", ".join(nets))
    for pin, reason in form.open.items():
        if pin in seen:
            out.fix(4, pin, "is on a net and also left open")
        if not filled(reason):
            out.fix(4, pin, "left open without a reason")
        if form.kind(pin) in ("power_in", "ground"):
            out.fix(4, pin, "is a supply or ground pin and is left open")
    for ref, part in form.parts.items():
        named, table_pins = pins_named(form, ref), form.pins(ref)
        if not table_pins and len(named) > 2:
            out.fix(4, ref, f"has {len(named)} pins; put the pin table of {part.get('part')} "
                            "in step2_facts")
        missing = sorted(set(table_pins) - named, key=natural)
        if missing:
            out.fix(4, ref, "pins neither on a net nor left open: " + ", ".join(
                f"{n} ({table_pins[n].get('name')})" for n in missing))
        if not named and not table_pins and not re.match(r"^(H|MH|FID|LOGO)[_\d]", ref):
            out.fix(4, ref, "is on no net")
        ends = {form.net_of.get(f"{ref}.{n}") for n in named}
        if len(named) == 2 and len(ends) == 1 and None not in ends:
            out.fix(4, ref, f"both ends are on {ends.pop()}, so it does nothing")
        if not table_pins and len(named) == 1 and re.match(r"^(R|C|L|D|F|LED|FB)[_\d]", ref):
            out.fix(4, ref, "has only one end connected")
    for net, pins in form.nets.items():
        if len(set(pins)) == 1:
            out.fix(4, net, f"has only one pin, {pins[0]}: nothing is connected to it")
        elif not pins:
            out.fix(4, net, "is empty")
    names = Counter(re.sub(r"[^A-Z0-9+]", "", n.upper()) for n in form.nets)
    for net in form.nets:
        if names[re.sub(r"[^A-Z0-9+]", "", net.upper())] > 1:
            out.ask(4, net, "another net has almost the same name; should they be one net?")
    check_levels(form, out)


def check_levels(form: Form, out: Report) -> None:
    grounds = form.grounds()
    for net, pins in form.nets.items():
        kinds = [form.kind(p) for p in pins]
        if "power_in" in kinds and "ground" in kinds:
            out.fix(4, net, "joins a supply pin and a ground pin: " + ", ".join(
                p for p in pins if form.kind(p) in ("power_in", "ground"))
                + ". If the ground pin is right, the supply is shorted")
        strong = [p for p in pins if form.kind(p) == "output"]
        if len({p.partition(".")[0] for p in strong}) > 1:
            out.ask(4, net, "is driven by more than one output: " + ", ".join(strong)
                    + ". Allowed only when each one lets go of the line while it is not selected")
        refs = {p.partition(".")[0] for p in pins}
        # A name with GND in it holds nothing by itself: a ground pin or a plug must be on the net.
        real = net in grounds and ("ground" in kinds or any(CONNECTOR.match(r) for r in refs))
        held = real or net in form.volts or bool(
            set(kinds) & {"output", "power_in", "power_out", "ground"}) or any(
            re.match(r"^R[A-Z]*[_\d]", r) for r in refs) or any(
            filled(form.pins(p.partition(".")[0]).get(p.partition(".")[2], {}).get("pull"))
            for p in pins)
        if not held and "open_drain" in kinds:
            out.fix(4, net, "an open-drain output needs a pull-up resistor" + PULL_HINT)
        elif not held and "input" in kinds and "io" not in kinds:
            out.fix(4, net, "nothing gives this input a level: " + ", ".join(
                p for p in pins if form.kind(p) == "input") + PULL_HINT)
        elif not held and "io" in kinds and any(re.match(r"^(SW|S|BTN|PB)[_\d]", r) for r in refs):
            out.ask(4, net, "a switch without a resistor" + PULL_HINT
                    + ". An internal pull-up is off during reset")
        if "power_in" in kinds and net not in grounds and net not in form.volts:
            out.fix(4, net, "feeds a chip: write its lowest and highest voltage in step4_voltages")
    for net in form.volts:
        if net not in form.nets:
            out.fix(4, net, "has a voltage but is not in the net table")
    for s in rows(form.request.get("supplies")):
        if s.get("net") not in form.nets:
            out.fix(4, str(s.get("net")), "is a supply in step 1 but not in the net table")
    for ref in form.parts:
        allowed = form.fact(ref).get("supply_v")
        for num, pin in form.pins(ref).items():
            limits = pin.get("supply_v", allowed)
            volts = form.volts.get(form.net_of.get(f"{ref}.{num}", ""))
            if pin.get("kind") != "power_in" or volts is None:
                continue
            if limits is None and CONNECTOR.match(ref):
                continue
            if not isinstance(limits, list) or len(limits) != 2 or number(limits[1]) is None:
                out.fix(4, f"{ref}.{num}", "step2_facts needs 'supply_v', lowest and highest")
                continue
            low, high = number(limits[0]), number(limits[1])
            if high is not None and volts[1] > high + 1e-9:
                out.fix(4, f"{ref}.{num}", f"gets up to {volts[1]:g} V, allowed is {high:g} V")
            if low is not None and volts[0] < low - 1e-9:
                out.fix(4, f"{ref}.{num}", f"gets only {volts[0]:g} V, it needs {low:g} V")
    check_grounds(form, grounds, out)
    check_bulk(form, out)
    check_logic(form, out)
    check_regulators(form, out)
    check_capacitor_ratings(form, out)


def check_grounds(form: Form, grounds: set[str], out: Report) -> None:
    """Every ground net must meet the main one in some part, or be separate on purpose."""
    if len(grounds) < 2:
        return
    joined = {max(sorted(grounds), key=lambda n: len(form.nets[n]))}
    main = next(iter(joined))
    while more := {n for n in grounds - joined
                   if any(form.refs_on(n) & form.refs_on(m) for m in joined)}:
        joined |= more
    apart = table(form.data.get("step4_separate_grounds"))
    for net in sorted(grounds - joined, key=natural):
        if not filled(apart.get(net)):
            out.fix(4, net, f"is called a ground but no part joins it to {main}, so its "
                            f"current cannot return. Put its pins on {main}, or write the reason "
                            "in step4_separate_grounds if it must stay isolated")


def check_bulk(form: Form, out: Report) -> None:
    grounds = form.grounds()
    if sum(number(x.get("peak_a")) or 0 for x in rows(form.request.get("loads"))) < BULK_LOAD_A:
        return
    for net in {str(s.get("net")) for s in rows(form.request.get("supplies"))} & set(form.nets):
        refs = form.refs_on(net)
        if net in grounds or not any(CONNECTOR.match(r) for r in refs):
            continue
        # Behind a fuse, a diode or a switch the storage may sit on the next net.
        for ref in [r for r in refs if re.match(r"^(F|D|Q|L|FB|SW)[_\d]", r)]:
            for pin in pins_named(form, ref):
                refs = refs | form.refs_on(form.net_of.get(f"{ref}.{pin}", ""))
        sizes = [form.farads(r) for r in refs if CAPACITOR.match(r) and r in form.parts]
        if None not in sizes and max((s for s in sizes if s), default=0.0) < BULK_F:
            out.ask(4, net, "comes in through a plug and has no storage capacitor of 10 uF or "
                            "more; loads that switch will pull it down")


def check_regulators(form: Form, out: Report) -> None:
    """A linear regulator cannot give more than its lowest input minus its dropout."""
    for ref in form.parts:
        if re.match(r"^(Q|D|F|FB|L|R|SW|T)[A-Z]?[_\d]", ref):
            continue  # a switch or a diode in the supply path is no regulator
        fact = form.fact(ref)
        nets = {k: [form.net_of.get(f"{ref}.{n}", "") for n, p in form.pins(ref).items()
                    if p.get("kind") == k] for k in ("power_in", "power_out")}
        inputs = [form.volts[n] for n in nets["power_in"] if n in form.volts]
        outputs = [n for n in nets["power_out"] if n in form.volts]
        if not inputs or not outputs or fact.get("converter") is True:
            continue
        dropout = number(fact.get("dropout_v"))
        if dropout is None:
            out.ask(4, ref, "makes one supply from another: write 'dropout_v' from the datasheet "
                            "in its facts, or 'converter': true for a switching converter")
            continue
        possible = max(v[0] for v in inputs) - dropout
        for net in outputs:
            if form.volts[net][0] > possible + 1e-9:
                out.fix(4, net, f"cannot stay at {form.volts[net][0]:g} V: the lowest input of "
                                f"{ref} minus its dropout is {possible:.2f} V. Raise the input, "
                                "take another regulator, or write the real lowest voltage")


def check_capacitor_ratings(form: Form, out: Report) -> None:
    for ref, part in form.parts.items():
        if not CAPACITOR.match(ref):
            continue
        rated = number(part.get("rated_v"))
        if rated is None:
            continue  # reported in step 2
        top = max((form.volts[n][1] for pin, n in form.net_of.items()
                   if pin.partition(".")[0] == ref and n in form.volts), default=0.0)
        kind = " ".join(str(part.get(k, "")) for k in ("part", "value", "package"))
        if rated < top * 1.5:
            out.fix(4, ref, f"is rated {rated:g} V and can see {top:g} V; take at least "
                            f"{top * 1.5:.3g} V, better {top * 2:.3g} V")
        elif rated < top * 2 and not re.search(r"electrolytic|elko|radial", kind, re.IGNORECASE):
            out.ask(4, ref, f"is rated {rated:g} V at {top:g} V: a ceramic capacitor loses much of "
                            "its value there; aim at twice the voltage")


def supply_of(form: Form, ref: str) -> float | None:
    """Highest supply of a chip, when all its supply pins share one voltage."""
    tops = {form.volts[n][1] for num, pin in form.pins(ref).items() if pin.get("kind") == "power_in"
            and (n := form.net_of.get(f"{ref}.{num}", "")) in form.volts}
    return tops.pop() if len(tops) == 1 else None


def check_logic(form: Form, out: Report) -> None:
    """An output that swings to a higher supply than the pin that listens to it."""
    for net, pins in form.nets.items():
        for driver in (p for p in pins if form.kind(p) == "output"):
            high = supply_of(form, driver.partition(".")[0])
            for pin in pins:
                ref, _, num = pin.partition(".")
                own = supply_of(form, ref)
                if high is None or own is None or form.kind(pin) not in ("input", "io"):
                    continue
                allowed = number(form.pins(ref)[num].get("max_v")) or own + 0.3
                if high > allowed + 1e-9:
                    out.fix(4, net, f"{driver} drives up to {high:g} V into {pin}, which allows "
                                    f"{allowed:g} V (write 'max_v' at the pin if it allows more)")


def check_calculations(form: Form, out: Report) -> None:
    done: set[str] = set()
    for i, c in enumerate(rows(form.data.get("step5_calculations")), 1):
        where = str(c.get("what") or f"calculation {i}")
        done |= set(texts(c.get("for")))
        for ref in texts(c.get("for")):
            if ref not in form.parts and ref not in form.nets:
                out.fix(5, where, f"is for {ref}, which is no part and no net")
        stated = number(c.get("result"))
        if not filled(c.get("expression")) or stated is None:
            out.fix(5, where, "needs 'expression' with numbers and 'result'")
            continue
        try:
            real = calculate(c["expression"])
        except FormError as error:
            out.fix(5, where, f"cannot work out {c['expression']!r}: {error}")
            continue
        if abs(real - stated) > max(abs(real) * 0.02, 1e-12):
            out.fix(5, where, f"{c['expression']} is {real:.4g}, not {stated:g}")
        limit = c.get("limit")
        ok = within(real, limit) if isinstance(limit, str) else None
        if ok is None:
            out.fix(5, where, "needs 'limit' like \"<= 0.6\", \">= 2\" or \"4.9 .. 5.1\"")
        elif not ok:
            out.fix(5, where, f"{real:.4g} {c.get('unit', '')} is outside the limit {limit}")
    for ref in form.parts:
        gives = any(p.get("kind") == "power_out" for p in form.pins(ref).values())
        if form.is_chip(ref) and gives and ref not in done:
            out.fix(5, ref, "makes a supply: calculate its heat, or its current for a converter")


def check_placement(form: Form, out: Report) -> None:
    board = table(form.data.get("step6_board"))
    width, height = number(board.get("width_mm")), number(board.get("height_mm"))
    if not width or not height:
        out.fix(6, "board", "needs width_mm and height_mm")
        return
    limit = pair(form.request.get("max_board_mm"))
    if limit and (max(width, height) > max(limit) or min(width, height) > min(limit)):
        out.fix(6, "board", f"{width:g} x {height:g} mm is larger than the customer allows")
    boxes: dict[str, Box] = {}
    for ref in form.parts:
        place = table(form.places.get(ref))
        box = form.box(ref)
        if not place or number(place.get("x_mm")) is None or number(place.get("y_mm")) is None:
            out.fix(6, ref, "has no position")
        elif form.size(ref) is None:
            out.fix(6, ref, "needs 'body_mm' [along x, along y at rotation 0], with its legs")
        elif place.get("side") not in ("top", "bottom"):
            out.fix(6, ref, "side must be top or bottom")
        elif box is None:
            out.fix(6, ref, "rotation must be a number")
        else:
            boxes[ref] = box
            x1, y1, x2, y2 = box.limits()
            over = max(-x1, -y1, x2 - width, y2 - height)
            planned = number(place.get("overhang_mm")) or 0
            if over >= min(x2 - x1, y2 - y1):
                out.fix(6, ref, "lies completely outside the board")
            elif over > planned + 0.05:
                out.fix(6, ref, f"reaches {over:.1f} mm over the edge; move it, or write "
                                "'overhang_mm' if the drawing of this part wants that")
    for ref in form.places:
        if ref not in form.parts:
            out.fix(6, ref, "has a position but is not in the part list")
    for (a, one), (b, two) in _pairs(boxes):
        depth = one.overlap(two)
        if form.places[a]["side"] == form.places[b]["side"]:
            if depth > 0.05:
                out.fix(6, f"{a} and {b}", f"overlap by {depth:.1f} mm")
            elif one.gap(two) < CLOSE_MM:
                out.ask(6, f"{a} and {b}", f"are only {one.gap(two):.2f} mm apart")
        elif depth > 0.05 and (form.through_hole(a) or form.through_hole(b)):
            out.ask(6, f"{a} and {b}", "are on opposite sides of one place; do pins come through?")
    check_capacitors(form, boxes, out)
    check_pin_places(form, boxes, out)
    check_switching_loop(form, boxes, out)
    check_plug_on(form, out)


def check_pin_places(form: Form, boxes: dict[str, Box], out: Report) -> None:
    """The outline and the stated pin positions must fit the part's own pin spacing."""
    for ref, box in boxes.items():
        fact, pitch = form.fact(ref), number(form.fact(ref).get("pitch_mm"))
        if not pitch:
            continue
        sides = {"dual": 2, "quad": 4}.get(str(fact.get("numbering")))
        each = sum(k.isdigit() for k in form.pins(ref)) // sides if sides else 0
        row, room = (each - 1) * pitch, box.h if sides == 2 else min(box.w, box.h)
        if each > 2 and row > room + 0.3:
            turned = sides == 2 and row <= box.w + 0.3
            out.fix(6, ref, f"has rows of pins {row:.1f} mm long on the left and right at rotation "
                            f"0, but body_mm is only {room:g} mm high" + (
                                f"; write body_mm as [{box.h:g}, {box.w:g}]" if turned else ""))
        at = {n: p for n, v in table(form.places[ref].get("pins_at_mm")).items() if (p := pair(v))}
        near = min(((math.dist(p, q), a, b) for a, p in at.items() for b, q in at.items() if a < b),
                   default=None)
        if near and near[0] < pitch - 0.05:
            out.fix(6, ref, f"pins_at_mm puts pins {near[1]} and {near[2]} {near[0]:.2f} mm apart, "
                            f"but the pitch is {pitch:g} mm")
        room = 0.8 if form.through_hole(ref) else 0.3
        for num, spot in at.items():
            for other, body in boxes.items():
                same = form.places[other]["side"] == form.places[ref]["side"]
                if other != ref and (same or form.through_hole(ref)) and body.reach(spot) < room:
                    out.fix(6, f"{ref}.{num}", f"lies {body.reach(spot):.1f} mm from the body of "
                                               f"{other}; its solder pad needs {room:g} mm")


def check_switching_loop(form: Form, boxes: dict[str, Box], out: Report) -> None:
    """Chip, diode and coil of a switching regulator share the net that jumps: keep it small."""
    for pins in form.nets.values():
        refs = {p.partition(".")[0] for p in pins} & boxes.keys()
        coils = {r for r in refs if re.match(r"^L[_\d]", r)}
        chips = {r for r in refs if form.is_chip(r) and not CONNECTOR.match(r)
                 and not any(form.kind(p) in ("power_in", "power_out") for p in pins
                             if p.partition(".")[0] == r)}
        diodes = {r for r in refs if re.match(r"^D[_\d]", r)}
        if not coils:
            continue
        for chip in chips:
            # The output side of the coil also meets the chip, at its feedback pin.
            if all(form.kind(p) == "input" for p in pins if p.partition(".")[0] == chip):
                continue
            for ref in sorted(diodes, key=natural):
                gap = boxes[ref].gap(boxes[chip])
                text = (f"the diode at the coil is {gap:.0f} mm away from {chip}; this path "
                        "switches the full current and belongs directly beside the chip")
                if gap > LOOP_FAR_MM:
                    out.fix(6, ref, text)
                elif gap > LOOP_NEAR_MM:
                    out.ask(6, ref, text)


def _pairs(boxes: dict[str, Box]) -> Iterator[tuple[tuple[str, Box], tuple[str, Box]]]:
    items = list(boxes.items())
    for i, one in enumerate(items):
        for two in items[i + 1:]:
            yield one, two


def check_capacitors(form: Form, boxes: dict[str, Box], out: Report) -> None:
    grounds = form.grounds()
    served: set[str] = set()
    sideless: set[str] = set()
    for cap, raw in table(form.data.get("step6_capacitors")).items():
        if cap not in form.parts:
            out.fix(6, cap, "serves a pin but is not in the part list")
            continue
        ends = {form.net_of.get(f"{cap}.{n}") for n in pins_named(form, cap)}
        for pin in texts(raw):
            ref = pin.partition(".")[0]
            net = form.net_of.get(pin)
            boost = form.kind(pin) == "passive"  # a boost capacitor sits between two pins
            if net is None or net not in ends or not (boost or ends & grounds):
                wired = " and ".join(sorted(str(e) for e in ends if e)) or "nothing"
                out.ask(6, cap, f"is listed for {pin} ({net}) but is wired to {wired}. "
                                "Correct the list 'step6_capacitors'; change the wiring only if it "
                                "is wrong. The output capacitor of a switching regulator belongs "
                                "to the coil")
                continue
            if cap not in boxes or ref not in boxes:
                continue
            served.add(pin)
            at = form.pin_at(pin)
            gap = boxes[cap].reach(at) if at else boxes[cap].gap(boxes[ref])
            what = f"{pin} at x {at[0]:.1f}, y {at[1]:.1f}" if at else f"the body of {ref}"
            if gap > FAR_MM:
                out.fix(6, cap, f"is {gap:.1f} mm away from {what}, too far to serve it")
            elif gap > NEAR_MM:
                out.ask(6, cap, f"is {gap:.1f} mm away from {what}; the aim is 2 to 3 mm")
            if at is None and max(boxes[ref].w, boxes[ref].h) > 5:
                sideless.add(ref)
    for ref in form.parts:
        for num, entry in form.pins(ref).items():
            if CONNECTOR.match(ref):
                break
            name = f"{ref}.{num}"
            if (entry.get("kind") == "power_in" and form.net_of.get(name) not in grounds | {None}
                    and name not in served and not entry.get("no_capacitor")):
                out.fix(6, name, f"supply pin {entry.get('name')} has no capacitor close to it in "
                                 "step6_capacitors (or write 'no_capacitor' with the datasheet's "
                                 "reason at the pin)")
    for ref in sorted(sideless, key=natural):
        out.ask(6, ref, "write 'numbering' (single, dual, quad) and 'pitch_mm' in its facts, then "
                        "the distance is measured to the pin and not to the body")


def check_plug_on(form: Form, out: Report) -> None:
    """Seen from above, 1 to 2 must turn left from 1 to 39 on a Raspberry Pi header."""
    for ref, part in form.parts.items():
        onto = part.get("plugs_onto")
        text = " ".join(str(part.get(k, "")) for k in ("part", "value", "purpose"))
        pi_header = re.search(r"raspberry", f"{text} {onto}", re.IGNORECASE)
        if not onto and not (pi_header and len(pins_named(form, ref)) >= 26):
            continue
        at = {k: v for k, value in table(table(form.places.get(ref)).get("pins_at_mm")).items()
              if (v := pair(value))}
        if not {"1", "2"} <= set(at) or len(at) < 3:
            out.fix(6, ref, "plugs onto another board: write 'pins_at_mm' for pin 1, pin 2 and the "
                            "last odd pin, seen from above, from the drawing of the OTHER board")
            continue
        if pi_header:
            last = max((k for k in at if k.isdigit() and int(k) % 2 and k != "1"), key=int,
                       default=None)
            if last is None:
                out.fix(6, ref, "'pins_at_mm' needs one more odd pin, for example 39")
                continue
            (x1, y1), (x2, y2), (x3, y3) = at["1"], at["2"], at[last]
            if (x3 - x1) * (y2 - y1) - (y3 - y1) * (x2 - x1) >= 0:
                out.fix(6, ref, "the two pin rows are swapped: seen from above with pin 1 at the "
                                "left, the even pins are the upper row (5 V would meet 3.3 V)")
            check_pi_fit(form, ref, at, out)
        else:
            out.ask(6, ref, f"compare each net with the drawing of {onto}, both seen from above")


def check_pi_fit(form: Form, ref: str, at: dict[str, tuple[float, float]], out: Report) -> None:
    """Mounting holes sit 29 mm to both sides of the middle of the 40-pin header."""
    board = table(form.data.get("step6_board"))
    if max(number(board.get("width_mm")) or 0, number(board.get("height_mm")) or 0) > 66:
        out.ask(6, "board", "covers the tall USB and network sockets of the Raspberry Pi: cut-out, "
                            "taller socket, or a board of 65 mm?")
    if "39" not in at:
        return
    middle = ((at["2"][0] + at["39"][0]) / 2, (at["2"][1] + at["39"][1]) / 2)
    length = math.dist(at["1"], at["39"])
    ux, uy = (at["39"][0] - at["1"][0]) / length, (at["39"][1] - at["1"][1]) / length
    holes = [b for r in form.parts if re.match(r"^M?H[_\d]", r) and r != ref and (b := form.box(r))]
    near = 0
    for b in holes:
        dx, dy = b.x - middle[0], b.y - middle[1]
        near += abs(abs(dx * ux + dy * uy) - 29) < 0.4 and abs(dy * ux - dx * uy) < 0.4
    if holes and near < 2:
        out.ask(6, ref, "the two holes beside the header must be 29 mm from its middle, in line "
                        "with it; yours do not fit the Raspberry Pi")


def track_current(width_mm: float, rise_c: float) -> float:
    """IPC-2221A fit for an outer layer of 35 um copper."""
    area = width_mm / 0.0254 * 1.378
    return float(0.048 * rise_c ** 0.44 * area ** 0.725)


def check_tracks(form: Form, out: Report) -> None:
    tracks = table(form.data.get("step7_tracks"))
    for net in tracks:
        track = table(tracks[net])
        if net not in form.nets:
            out.fix(7, net, "has a track width but is not in the net table")
            continue
        width, current = number(track.get("width_mm")), number(track.get("current_a"))
        if not width or width <= 0 or current is None:
            out.fix(7, net, "needs width_mm and current_a")
            continue
        load = sum(number(x.get("normal_a")) or 0 for x in rows(form.request.get("loads"))
                   if x.get("net") == net)
        if load > current + 1e-9:
            out.fix(7, net, f"current_a is {current:g} A, but the loads in step 1 take {load:g} A")
        amps = max(current, load)
        if amps > track_current(width, 20):
            out.fix(7, net, f"{width:g} mm is too narrow for {amps:g} A (about "
                            f"{track_current(width, 10):.1f} A at 10 degrees warmer)")
        elif amps > track_current(width, 10):
            out.ask(7, net, f"{width:g} mm gets more than 10 degrees warmer at {amps:g} A")
    for net, pins in form.nets.items():
        if net not in tracks and any(form.kind(p) in ("power_in", "power_out") for p in pins):
            out.fix(7, net, "carries a supply: write its track width and current")


CHECKS: tuple[tuple[int, Callable[[Form, Report], None]], ...] = (
    (1, check_request), (2, check_parts), (4, check_nets), (5, check_calculations),
    (6, check_placement), (7, check_tracks))


def check(data: dict[str, Any], last_step: int = 10) -> Report:
    out = Report()
    if data.get("form") != FORM:
        out.fix(1, "form", f"must be {FORM!r}")
    missing: set[int] = set()
    for step, key, kind, words in SECTIONS:
        if step > last_step:
            continue
        value = data.get(key)
        if not isinstance(value, kind):
            out.fix(step, key, f"is missing: {words}")
            missing.add(step)
        elif not value and key not in ("step4_no_connect", "step2_facts", "step6_capacitors"):
            out.fix(step, key, f"is empty: {words}")
        elif step >= 8 and not texts(value):
            out.fix(step, key, f"is not filled in: {words}")
    known = {key for _, key, _, _ in SECTIONS} | {"form", "title", "notes"}
    for key in data:
        if key not in known:
            out.fix(1, key, "is not a field of this form")
    form = Form(data)
    for step, run in CHECKS:
        if step <= last_step and not any(m <= step for m in missing):
            run(form, out)
    return out


# ---------------------------------------------------------------- input and output


def read_form(text: str) -> dict[str, Any]:
    """The form from a JSON file, or the last JSON block of a text answer."""
    blocks = re.findall(r"```(?:json)?[ \t]*\n(.*?)```", text, re.DOTALL)
    source = blocks[-1] if blocks and not text.lstrip().startswith("{") else text

    def once(items: list[tuple[str, Any]]) -> dict[str, Any]:
        double = [k for k, n in Counter(k for k, _ in items).items() if n > 1]
        if double:
            raise FormError(f"the name {double[0]!r} appears twice in one list; the first would "
                            "be lost")
        return dict(items)

    try:
        data = json.loads(source, object_pairs_hook=once)
    except json.JSONDecodeError as error:
        line = (source.splitlines() or [""])[min(error.lineno, len(source.splitlines()) or 1) - 1]
        raise FormError(f"line {error.lineno}, column {error.colno}: {error.msg}\n    "
                        f"{line.strip()[:100]}\nWrite plain JSON: no comments, no line breaks "
                        "inside a text, no comma after the last entry.") from None
    if not isinstance(data, dict):
        raise FormError("the form must be one JSON object { ... }")
    return data


def render(out: Report, last_step: int, data: dict[str, Any] | None = None) -> str:
    form = Form(data or {})
    pins = sum(len(p) for p in form.nets.values()) + len(form.open)
    lines = [f"Read: {len(form.parts)} parts, {pins} pins, {len(form.nets)} nets, "
             f"{len(rows(form.data.get('step5_calculations')))} calculations, "
             f"{len(form.places)} positions, "
             f"{len(table(form.data.get('step6_capacitors')))} capacitors at supply pins", ""]
    for level, title in (("FIX", "MUST FIX"), ("CHECK", "PLEASE CHECK")):
        found = sorted((f for f in out.found if f[0] == level), key=lambda f: f[1])
        lines.append(f"{title}: {len(found)}")
        lines += [f"  step {step}  {where}: {text}" for _, step, where, text in found]
        lines.append("")
    if out.count("FIX"):
        first = min(f[1] for f in out.found if f[0] == "FIX")
        lines.append(f"NOT READY. Go back to step {first}, correct it and run this again. Do not "
                     "hand the design in like this.")
    else:
        lines.append(f"The form is complete and consistent up to step {last_step}. This is not an "
                     "approval: a person must review the design.")
    lines.append("This program did not check:")
    lines += [f"  - {text}" for text in NOT_CHECKED]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Check a PCB design form.")
    parser.add_argument("form", nargs="?", help="the filled form (.json, or a text with it)")
    parser.add_argument("--step", type=int, default=10, help="check only steps 1 to STEP")
    parser.add_argument("--json", action="store_true", help="give the result as JSON")
    parser.add_argument("--blank", action="store_true", help="print an empty form")
    parser.add_argument("--facts", metavar="PART", help="print our checked facts of a part")
    parser.add_argument("--package", default="", help="package, when --facts finds several")
    args = parser.parse_args(argv)
    if args.blank:
        print(json.dumps(BLANK, indent=2, ensure_ascii=False))
        return 0
    if args.facts:
        card = card_for(args.facts, args.package)
        if card is None:
            print(f"No single checked card for {args.facts!r}. Use the maker's datasheet.")
            return 2
        print(json.dumps({args.facts: facts_from_card(card)}, indent=2, ensure_ascii=False))
        return 0
    if not args.form:
        parser.error("give a form, or use --blank")
    try:
        raw = Path(args.form).read_bytes()
        # Windows PowerShell writes UTF-16 when output is sent to a file with ">".
        wide = raw.startswith((b"\xff\xfe", b"\xfe\xff"))
        data = read_form(raw.decode("utf-16" if wide else "utf-8-sig"))
    except (FormError, OSError, UnicodeDecodeError) as error:
        print(f"CANNOT READ THE FORM: {error}")
        return 2
    out = check(data, args.step)
    if args.json:
        print(json.dumps([dict(zip(("level", "step", "where", "text"), f))  # noqa: B905
                          for f in out.found], indent=1, ensure_ascii=False))
    else:
        print(render(out, args.step, data))
    return 1 if out.count("FIX") else 0


if __name__ == "__main__":
    raise SystemExit(main())
