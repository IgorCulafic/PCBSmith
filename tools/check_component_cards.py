"""Check component cards against their own evidence.

For every fact with a page in its locator (``p12``), the text of that datasheet page must
contain the pin name or the number. Also runs the symbol and footprint census. A fact on a
drawing without text is reported as "not in the page text" and needs a person to look.

    python tools/check_component_cards.py [MPN ...]
"""

from __future__ import annotations

import argparse
import hashlib
import re
import sys
from functools import lru_cache
from pathlib import Path

from pypdf import PdfReader

from pcbsmith.components import (
    CARDS_DIR,
    ComponentCard,
    footprint_packages,
    validate_card_against_libraries,
)

ROOT = Path(__file__).resolve().parents[1]
_PAGE = re.compile(r"\bpp?\.? ?(\d+)(?:-(\d+))?")


@lru_cache(maxsize=64)
def _reader(path: Path) -> PdfReader:
    return PdfReader(path)


@lru_cache(maxsize=4096)
def _page(path: Path, number: int) -> str:
    pages = _reader(path).pages
    return pages[number - 1].extract_text() if 1 <= number <= len(pages) else ""


def cited_text(path: Path, locator: str) -> str | None:
    """Text of the cited pages, or None when the locator names no page."""
    numbers: list[int] = []
    for first, last in _PAGE.findall(locator):
        numbers += range(int(first), int(last or first) + 1)
    return "\n".join(_page(path, n) for n in numbers[:12]) if numbers else None


def number_forms(value: float) -> set[str]:
    """How a datasheet may print a value: 0.2 V is also 200 mV, 1e-6 F is 1 uF."""
    forms = set()
    for scale in (1, 1e3, 1e6, 1e9, 1e12, 1e-3, 1e-6):
        scaled = round(value * scale, 9)
        if 0.05 <= abs(scaled) < 10000 or scaled == 0:
            text = f"{abs(scaled):.6f}".rstrip("0").rstrip(".")
            forms |= {text, text.removeprefix("0") if text.startswith("0.") else text}
    return forms


def shows_number(text: str, value: float) -> bool:
    plain = text.replace(",", "")
    return any(re.search(rf"(?<!\d)(?<!\d\.){re.escape(form)}(?:\.0+)?(?![\d]|\.\d)", plain)
               for form in number_forms(value))


def _squash(text: str) -> str:
    return re.sub(r"[^A-Z0-9+]", "", text.upper().replace("−", "-"))


def check(card: ComponentCard) -> list[str]:
    problems = list(validate_card_against_libraries(card))
    path = ROOT / card.datasheet.local_path
    if not card.datasheet.local_path or not path.is_file():
        return [*problems, f"datasheet not on this computer: {card.datasheet.local_path!r}"]
    if hashlib.sha256(path.read_bytes()).hexdigest() != card.datasheet.sha256:
        problems.append("datasheet hash differs from the card")

    if _reader(path).is_encrypted:
        try:
            _page(path, 1)
        except Exception as error:  # pypdf names the package it is missing
            return [*problems, f"datasheet is encrypted and was not compared: {error}"]

    def cited(label: str, locator: str) -> str | None:
        text = cited_text(path, locator)
        if text is None:
            problems.append(f"{label}: locator names no page: {locator!r}")
        return text

    for pin in card.pins:
        text = cited(f"pin {pin.number}", pin.locator)
        names = [n for n in re.split(r"[/, ]", pin.name) if _squash(n)]
        if text is not None and names and not any(_squash(n) in _squash(text) for n in names):
            problems.append(f"pin {pin.number}: {pin.name!r} is not in the page text")
    for key, value in card.limits.items():
        text = cited(f"limit {key}", card.limit_sources.get(key, ""))
        if text is not None and not shows_number(text, value):
            problems.append(f"limit {key}: {value:g} is not in the page text")
    for demand in card.demands:
        text = cited(f"demand {demand.kind} on {demand.pin}", demand.locator)
        for value in (demand.min_value, demand.max_value):
            if text is not None and value is not None and not shows_number(text, value):
                problems.append(f"demand {demand.kind} on {demand.pin}: {value:g} "
                                "is not in the page text")
    for name in card.part_names:
        cited(f"part name {name.pattern}", name.locator)
    if card.part_names and not footprint_packages(card.footprint):
        problems.append(f"footprint {card.footprint} is no known package")
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("mpn", nargs="*")
    wanted = parser.parse_args().mpn
    bad = 0
    for path in sorted(CARDS_DIR.glob("*.json")):
        if wanted and path.stem not in wanted:
            continue
        try:
            card = ComponentCard.model_validate_json(path.read_text(encoding="utf-8"))
            problems = check(card)
        except Exception as error:  # an unreadable card is a failed card
            problems = [f"{type(error).__name__}: {str(error)[:400]}"]
        bad += bool(problems)
        print(f"{'PROBLEM' if problems else 'ok':8} {path.stem}")
        for problem in problems:
            print(f"         - {problem}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
