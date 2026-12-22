"""Project custom DRC rules (``<project>.kicad_dru``) that ship with a project.

Every generated board carries the fab profile's minimums in its ``.kicad_pro``.
A few official library footprints cannot meet one of those minimums inside
their own land pattern. Each such case is a named, reviewed exception here: a
KiCad custom rule that applies only between items of that one footprint and
never to foreign copper. Nothing else may relax a board rule.

The file sits beside the project file with the same stem. KiCad loads it for
the board of that stem, and the production path already carries it forward as
a project source.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

USB4105_FOOTPRINT = "Connector_USB:USB_C_Receptacle_GCT_USB4105-xx-A_16P_TopMnt_Horizontal"


@dataclass(frozen=True)
class FootprintRuleException:
    """One reviewed relaxation, valid only inside one library footprint."""

    footprint: str
    rule_name: str
    constraint: str
    minimum_mm: float
    measured_mm: float
    board_minimum_mm: float
    reason: str

    def render(self) -> str:
        member = f"memberOfFootprint('{self.footprint}')"
        return (
            f'(rule "{self.rule_name}"\n'
            f'  (condition "A.{member} && B.{member}")\n'
            f"  (constraint {self.constraint} (min {self.minimum_mm:g}mm)))\n"
        )

    def note(self) -> str:
        return (
            f"Custom DRC rule '{self.rule_name}': {self.constraint} inside "
            f"{self.footprint} is allowed down to {self.minimum_mm:g} mm "
            f"(measured {self.measured_mm:g} mm, board rule {self.board_minimum_mm:g} mm). "
            f"{self.reason} Confirm the fabricator accepts this gap before ordering."
        )


# User decision 2026-12-14 (docs/ai-rule-suggestions.md): KiCad 10.0.6 checks a
# footprint's SMD pads against its own NPTH holes. The GCT land pattern puts
# the outer GND pads 0.1944 mm from the locating-peg holes, so every USB4105
# board failed the 0.25 mm hole clearance. The floor stays just under the
# measured gap: a library change that shrinks it fails again.
FOOTPRINT_RULE_EXCEPTIONS: tuple[FootprintRuleException, ...] = (
    FootprintRuleException(
        footprint=USB4105_FOOTPRINT,
        rule_name="USB4105 pad to own locating hole",
        constraint="hole_clearance",
        minimum_mm=0.19,
        measured_mm=0.1944,
        board_minimum_mm=0.25,
        reason=(
            "The receptacle's own GND pads (A1/B12, A12/B1) sit that close to "
            "its own NPTH locating holes in the vendor land pattern; foreign "
            "copper still owes the holes the full board clearance."
        ),
    ),
)


def exceptions_for(footprints: Iterable[str | None]) -> tuple[FootprintRuleException, ...]:
    used = {footprint for footprint in footprints if footprint}
    return tuple(item for item in FOOTPRINT_RULE_EXCEPTIONS if item.footprint in used)


def render_custom_rules(footprints: Iterable[str | None]) -> str | None:
    """The ``.kicad_dru`` text for these footprints, or None when none needs one."""
    exceptions = exceptions_for(footprints)
    if not exceptions:
        return None
    return "(version 1)\n" + "".join(item.render() for item in exceptions)


def write_custom_rules(project_file: Path, footprints: Iterable[str | None]) -> Path | None:
    """Write ``<project>.kicad_dru`` beside the project file when a rule applies."""
    text = render_custom_rules(footprints)
    if text is None:
        return None
    rules_file = project_file.with_suffix(".kicad_dru")
    rules_file.write_text(text, encoding="utf-8")
    return rules_file


def project_rule_notes(footprints: Iterable[str | None]) -> tuple[str, ...]:
    """Review findings that disclose every exception a board relies on."""
    return tuple(item.note() for item in exceptions_for(footprints))


def require_custom_rules(project_file: Path, footprints: Iterable[str | None]) -> None:
    """A managed exception must be present with exactly its reviewed scope."""
    expected = render_custom_rules(footprints)
    if expected is None:
        return
    path = project_file.with_suffix(".kicad_dru")
    if not path.is_file() or path.read_text(encoding="utf-8") != expected:
        raise ValueError(f"Missing or changed footprint clearance rules: {path.name}")
