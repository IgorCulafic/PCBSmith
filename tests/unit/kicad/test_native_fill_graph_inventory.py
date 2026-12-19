"""Saved-conductor inventory for the native plane graph.

Regression for the first real four-layer route (LogicBridge, 2026-11-13): the
external router returned 0.1 um coordinates, the board serializer saves 1 um,
and the plane graph compared the two with exact equality, rejecting a complete
route. These cases need no KiCad.
"""

from __future__ import annotations

import re
from decimal import Decimal

import pytest

from pcbsmith.kicad.board import BoardLayout, TrackSegment, ViaSpec, _segment
from pcbsmith.kicad.native_fill_graph import ORIGIN, saved_conductor_inventory
from pcbsmith.kicad.routed_copper_graph import _node_key


def _layout(*segments: TrackSegment, vias: tuple[ViaSpec, ...] = ()) -> BoardLayout:
    return BoardLayout(placements=(), segments=segments, vias=vias, width_mm=70.0, height_mm=100.0)


def _serialized_points(segment: TrackSegment) -> set[tuple[Decimal, Decimal]]:
    text = _segment(segment, {}, 0)
    numbers = re.search(r"start (\S+) (\S+)\) \(end (\S+) (\S+)\)", text)
    assert numbers is not None
    x1, y1, x2, y2 = (Decimal(value) - ORIGIN for value in numbers.groups())
    return {(x1, y1), (x2, y2)}


# Coordinates of the retained LogicBridge candidate's first +5V tracks.
FINE = TrackSegment(
    x1=15.0, y1=34.0, x2=21.5375, y2=40.5375, layer="F.Cu", net_name="/+5V", width_mm=0.8
)
NEXT = TrackSegment(
    x1=21.5375, y1=40.5375, x2=21.5375, y2=55.3316, layer="F.Cu", net_name="/+5V", width_mm=0.8
)


def test_inventory_keys_are_exactly_what_the_serializer_saves() -> None:
    tracks, vias = saved_conductor_inventory(_layout(FINE, NEXT))
    assert vias == {}
    assert len(tracks) == 2
    for segment in (FINE, NEXT):
        saved = _serialized_points(segment)
        key = ("/+5V", "F.Cu", tuple(sorted(saved)), Decimal("0.8"))
        assert key in tracks
        assert set(tracks[key]) == saved
    # The routed value is finer than the saved one, so raw equality cannot hold.
    assert Decimal(str(FINE.x2)) not in {x for key in tracks for point in key[2] for x in point}


def test_saved_tracks_bind_to_the_exact_routed_graph_nodes() -> None:
    tracks, _vias = saved_conductor_inventory(_layout(FINE))
    (nodes,) = tracks.values()
    assert set(nodes.values()) == {
        _node_key("/+5V", "F.Cu", FINE.x1, FINE.y1),
        _node_key("/+5V", "F.Cu", FINE.x2, FINE.y2),
    }
    # Shared endpoints of consecutive tracks resolve to one graph node.
    both, _vias = saved_conductor_inventory(_layout(FINE, NEXT))
    shared = [
        node
        for nodes in both.values()
        for node in nodes.values()
        if node == _node_key("/+5V", "F.Cu", 21.5375, 40.5375)
    ]
    assert len(shared) == 2


def test_a_genuinely_different_track_is_not_in_the_inventory() -> None:
    tracks, _vias = saved_conductor_inventory(_layout(FINE))
    moved = (
        "/+5V",
        "F.Cu",
        ((Decimal("15"), Decimal("34")), (Decimal("21.539"), Decimal("40.538"))),
    )
    assert (*moved, Decimal("0.8")) not in tracks
    other_layer = [key for key in tracks if key[1] == "In1.Cu"]
    assert other_layer == []


def test_tracks_that_collapse_at_saved_resolution_are_rejected() -> None:
    twin = TrackSegment(
        x1=15.0, y1=34.0, x2=21.5376, y2=40.5376, layer="F.Cu", net_name="/+5V", width_mm=0.8
    )
    with pytest.raises(ValueError, match="collapse to one saved track"):
        saved_conductor_inventory(_layout(FINE, twin))


def test_vias_use_the_same_saved_resolution() -> None:
    via = ViaSpec(x=30.12345, y=44.5, net_name="/GND", size_mm=0.9, drill_mm=0.4)
    _tracks, vias = saved_conductor_inventory(_layout(vias=(via,)))
    ((net, point, size, drill),) = vias
    assert (net, size, drill) == ("/GND", Decimal("0.9"), Decimal("0.4"))
    assert point == (Decimal("30.123"), Decimal("44.5"))
    assert vias[(net, point, size, drill)] == (30.12345, 44.5)
    twin = ViaSpec(x=30.1234, y=44.5, net_name="/GND", size_mm=0.9, drill_mm=0.4)
    with pytest.raises(ValueError, match="collapse to one saved via"):
        saved_conductor_inventory(_layout(vias=(via, twin)))
