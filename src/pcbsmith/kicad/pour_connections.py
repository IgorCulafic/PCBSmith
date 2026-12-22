"""Join the ground pins of reflow-soldered chips to a copper area without thin spokes.

Between fine pins there is no room for the spokes KiCad draws around a pad, so ground pins
and heat pads end up on one spoke or none (``starved_thermal`` on the trial boards,
2026-12-22). Reflow heats the whole chip at once, so a solid join does no harm there.
Two-pin parts keep their spokes: a solid join on one end can make them stand up in the
oven. So do pins in holes, which are soldered by hand.
"""

from __future__ import annotations

from collections.abc import Collection

from pcbsmith.kicad.library import _atom, _children, parse_sexpr, serialize_sexpr

CHIP_MIN_PADS = 5


def join_chip_pads_solid(board_text: str, nets: Collection[str]) -> tuple[str, int]:
    """Return the board with ``zone_connect 2`` on those pads, and how many were changed."""
    tree = parse_sexpr(board_text)
    changed = 0
    for part in _children(tree, "footprint"):
        pads = [p for p in _children(part, "pad") if _atom(p[2]) == "smd"]
        if len({_atom(p[1]) for p in pads if _atom(p[1])}) < CHIP_MIN_PADS or any(
            _atom(p[2]) == "thru_hole" and _children(p, "net") and not any(
                _atom(q[1]) == _atom(p[1]) for q in pads)
            for p in _children(part, "pad")
        ):
            continue
        for pad in pads:
            net = _children(pad, "net")
            if net and _atom(net[0][-1]) in nets and not _children(pad, "zone_connect"):
                pad.append(["zone_connect", "2"])
                changed += 1
    return serialize_sexpr(tree) + "\n", changed
