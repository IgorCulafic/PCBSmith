"""Multilayer construction rules: every rule is proven by a deliberate violation.

The reference build-up uses the nominal figures of a common published
four-layer 1.6 mm construction (35 um outer foil, 15.2 um inner foil,
0.2104 mm prepreg either side of a 1.065 mm core). They are test inputs, not
a fabricator confirmation.
"""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from pcbsmith.kicad.board import (
    BoardComponent,
    BoardLayout,
    BoardNet,
    BoardNetlist,
    TrackSegment,
    ViaSpec,
)
from pcbsmith.kicad.design_checks import DesignChecksSpec, run_design_checks
from pcbsmith.rule_profiles import (
    DEFAULT_PCB_RULE_PROFILE,
    PcbRuleProfile,
    pcb_rule_profile_fingerprint,
)

RESISTOR = "Resistor_SMD:R_0603_1608Metric"


def _resistor(reference: str) -> BoardComponent:
    return BoardComponent(
        reference=reference, value="1k", footprint=RESISTOR, uuid_path=reference.lower()
    )


def _netlist() -> BoardNetlist:
    return BoardNetlist(
        components=(_resistor("R1"), _resistor("R2")),
        nets=(
            BoardNet(name="/A", nodes=(("R1", "1"), ("R2", "1"))),
            BoardNet(name="/GND", nodes=(("R1", "2"), ("R2", "2"))),
        ),
    )


def _layout(segments: tuple[TrackSegment, ...] = (), vias: tuple[ViaSpec, ...] = ()) -> BoardLayout:
    return BoardLayout(
        placements=((_resistor("R1"), 10.0), (_resistor("R2"), 20.0)),
        segments=segments,
        vias=vias,
        width_mm=50.0,
        height_mm=30.0,
        part_y_mm=(("R1", 15.0), ("R2", 15.0)),
    )


def _track(layer: str, width_mm: float, net: str = "/A", y: float = 5.0) -> TrackSegment:
    return TrackSegment(x1=5.0, y1=y, x2=45.0, y2=y, layer=layer, net_name=net, width_mm=width_mm)


def _stack(
    roles: tuple[str, str, str, str] = ("signal", "plane", "plane", "signal"),
    dielectrics_mm: tuple[float, float, float] = (0.2104, 1.065, 0.2104),
    kinds: tuple[str, str, str] = ("prepreg", "core", "prepreg"),
) -> dict[str, Any]:
    thickness = (35.0, 15.2, 15.2, 35.0)
    layers = ("F.Cu", "In1.Cu", "In2.Cu", "B.Cu")
    return {
        "stack_id": "test-four-layer",
        "copper": [
            {
                "layer": layer,
                "thickness_um": um,
                "role": role,
                "plane_nets": ["/GND"] if role != "signal" else [],
            }
            for layer, um, role in zip(layers, thickness, roles, strict=True)
        ],
        "dielectrics": [
            {"kind": kind, "thickness_mm": mm}
            for kind, mm in zip(kinds, dielectrics_mm, strict=True)
        ],
    }


def _four_layer_profile(**geometry: Any) -> PcbRuleProfile:
    """Validated profile: ``model_copy`` would skip the model validators."""
    values = DEFAULT_PCB_RULE_PROFILE.model_dump(mode="json")
    values["profile_id"] = "test-four-layer-profile"
    values["geometry"].update(
        {"copper_layer_count": 4, "inner_copper_thickness_um": 15.2, **geometry}
    )
    return PcbRuleProfile.model_validate(values)


def _rules(profile: PcbRuleProfile, layout: BoardLayout | None = None) -> list[tuple[str, str]]:
    report = run_design_checks(layout or _layout(), _netlist(), DesignChecksSpec(), profile)
    assert "layer_stack" in report.checks_run
    return [(item.rule, item.severity) for item in report.findings if item.rule.startswith("13.")]


# --- trace current on inner layers (rule 5.3) -------------------------------


def test_inner_layer_track_limits_a_net_whose_outer_track_is_narrower() -> None:
    # 0.3 mm of 35 um outer foil carries ~1.0 A; the wider 0.5 mm track on
    # 15.2 um inner foil only ~0.79 A (A = 11.78 sq mil, 0.048*10^0.44*A^0.725).
    layout = _layout(segments=(_track("F.Cu", 0.3), _track("In1.Cu", 0.5, y=8.0)))
    spec = DesignChecksSpec(net_currents=(("/A", 0.9),))
    profile = _four_layer_profile(layer_stack=_stack(roles=("signal", "mixed", "plane", "signal")))

    hits = [
        item
        for item in run_design_checks(layout, _netlist(), spec, profile).findings
        if item.rule == "5.3"
    ]
    assert len(hits) == 1
    assert hits[0].severity == "blocker"
    assert "inner layer In1.Cu" in hits[0].evidence
    assert "0.79A" in hits[0].evidence
    assert "inner foil thickness" in hits[0].evidence

    outer_only = _layout(segments=(_track("F.Cu", 0.3),))
    assert not [
        item
        for item in run_design_checks(outer_only, _netlist(), spec, profile).findings
        if item.rule == "5.3"
    ]


def test_inner_layer_current_is_blocked_when_inner_copper_is_undeclared() -> None:
    layout = _layout(segments=(_track("In1.Cu", 2.0),))
    spec = DesignChecksSpec(net_currents=(("/A", 0.1),))
    hits = [
        item for item in run_design_checks(layout, _netlist(), spec).findings if item.rule == "5.3"
    ]
    assert [item.severity for item in hits] == ["blocker"]
    assert "no inner copper thickness" in hits[0].evidence


# --- plated-hole aspect ratio ------------------------------------------------


def test_plated_hole_aspect_ratio_blocks_a_deep_narrow_via() -> None:
    via = ViaSpec(x=25.0, y=5.0, net_name="/A", size_mm=0.6, drill_mm=0.3)
    layout = _layout(vias=(via,))
    stack = _stack()

    tight = _four_layer_profile(layer_stack=stack, maximum_plated_hole_aspect_ratio=5.0)
    report = run_design_checks(layout, _netlist(), DesignChecksSpec(), tight)
    hits = [item for item in report.findings if item.rule == "fab.plated_hole_aspect_ratio"]
    assert "plated_hole_aspect_ratio" in report.checks_run
    assert len(hits) == 1 and hits[0].severity == "blocker"
    assert "5.33:1" in hits[0].evidence  # 1.6 mm / 0.3 mm

    capable = _four_layer_profile(layer_stack=stack, maximum_plated_hole_aspect_ratio=8.0)
    report = run_design_checks(layout, _netlist(), DesignChecksSpec(), capable)
    assert not [item for item in report.findings if item.rule == "fab.plated_hole_aspect_ratio"]

    undeclared = run_design_checks(layout, _netlist(), DesignChecksSpec())
    assert "plated_hole_aspect_ratio" not in undeclared.checks_run


# --- layer stack (rulebook section 13) --------------------------------------


def test_balanced_signal_plane_plane_signal_stack_is_clean() -> None:
    assert _rules(_four_layer_profile(layer_stack=_stack())) == []


def test_undeclared_stack_on_a_four_layer_profile_is_reported_not_assumed() -> None:
    assert _rules(_four_layer_profile()) == [("13.1", "warning")]


def test_two_layer_profile_without_a_stack_runs_no_stack_check() -> None:
    report = run_design_checks(_layout(), _netlist(), DesignChecksSpec())
    assert "layer_stack" not in report.checks_run


def test_unbalanced_dielectrics_are_blocked() -> None:
    thin_bottom = _stack(dielectrics_mm=(0.2104, 1.065, 0.11))
    assert _rules(_four_layer_profile(layer_stack=thin_bottom)) == [("13.2", "blocker")]

    different_kind = _stack(kinds=("prepreg", "core", "core"))
    assert _rules(_four_layer_profile(layer_stack=different_kind)) == [("13.2", "blocker")]


def test_stack_must_close_on_the_declared_board_thickness() -> None:
    thin_core = _stack(dielectrics_mm=(0.2104, 0.5, 0.2104))  # totals ~1.02 mm
    assert _rules(_four_layer_profile(layer_stack=thin_core)) == [("13.3", "blocker")]
    assert _rules(_four_layer_profile(layer_stack=thin_core, board_thickness_mm=1.0)) == []


def test_routing_layer_without_an_adjacent_plane_is_blocked() -> None:
    stacked_planes = _stack(roles=("signal", "signal", "plane", "plane"))
    rules = _rules(_four_layer_profile(layer_stack=stacked_planes))
    # F.Cu faces only another routing layer; In1 reaches its plane only across the core.
    assert ("13.4", "blocker") in rules
    assert ("13.5", "warning") in rules
    assert len(rules) == 2


def test_tracks_on_a_reserved_plane_layer_are_blocked() -> None:
    profile = _four_layer_profile(layer_stack=_stack())
    cut = _layout(segments=(_track("In1.Cu", 0.3, net="/A"),))
    assert _rules(profile, cut) == [("13.6", "blocker")]

    own_net = _layout(segments=(_track("In1.Cu", 0.3, net="/GND"),))
    assert _rules(profile, own_net) == []

    mixed = _four_layer_profile(layer_stack=_stack(roles=("signal", "mixed", "plane", "signal")))
    assert ("13.6", "blocker") not in _rules(mixed, cut)


# --- structural contradictions are rejected at declaration -------------------


@pytest.mark.parametrize(
    "mutation",
    [
        lambda s: s["copper"].reverse(),
        lambda s: s["dielectrics"].pop(),
        lambda s: s["copper"][1].update(plane_nets=[]),
        lambda s: s["copper"][0].update(plane_nets=["/GND"]),
        lambda s: s["copper"][0].update(thickness_um=70.0),
        lambda s: s["copper"][2].update(thickness_um=35.0),
    ],
)
def test_contradictory_stack_declarations_are_rejected(mutation: Any) -> None:
    stack = _stack()
    mutation(stack)
    with pytest.raises(ValidationError):
        _four_layer_profile(layer_stack=stack)


def test_stack_copper_count_must_match_the_profile_layer_count() -> None:
    with pytest.raises(ValidationError):
        _four_layer_profile(layer_stack=_stack(), copper_layer_count=2)


def test_new_optional_declarations_do_not_change_existing_profile_identity() -> None:
    geometry = DEFAULT_PCB_RULE_PROFILE.model_dump(mode="json")["geometry"]
    assert "layer_stack" not in geometry
    assert "maximum_plated_hole_aspect_ratio" not in geometry
    # Identity recorded before these declarations existed; retained evidence binds to it.
    assert pcb_rule_profile_fingerprint(DEFAULT_PCB_RULE_PROFILE) == (
        "989fd2e0cf631d387d733e9c139c4c8566619fb1b29839676bd2dd6861499216"
    )
    declared = _four_layer_profile(layer_stack=_stack())
    assert pcb_rule_profile_fingerprint(declared) != pcb_rule_profile_fingerprint(
        _four_layer_profile()
    )


# --- production routing entry ------------------------------------------------


def _plane_plan(net: str = "/GND") -> Any:
    from pcbsmith.production_planes import PostRoutePlanePlan

    return PostRoutePlanePlan.model_validate(
        {
            "schema_id": "pcbsmith-post-route-inner-planes-v1",
            "net_name": net,
            "edge_inset_mm": 1.0,
            "reference_policy": {
                "schema_id": "pcbsmith-native-adjacent-reference-policy-v1",
                "layer_references": {"F.Cu": ["In1.Cu", net], "B.Cu": ["In2.Cu", net]},
                "source_pad_ids": {net: ["pad:00000000-0000-4000-8000-000000000001"]},
                "maximum_stitch_distance_mm": "3.0",
                "rationale": "test policy",
            },
            "rationale": "test plan",
        }
    )


def test_routing_entry_refuses_a_declared_stack_with_a_blocker() -> None:
    from pcbsmith.production_planes import require_buildable_layer_stack

    good = _four_layer_profile(layer_stack=_stack())
    require_buildable_layer_stack(good, _layout(), _plane_plan())
    # Frozen inputs that predate stack declarations stay routable (13.1 is reported).
    require_buildable_layer_stack(_four_layer_profile(), _layout(), _plane_plan())

    unbalanced = _four_layer_profile(layer_stack=_stack(dielectrics_mm=(0.2104, 1.065, 0.11)))
    with pytest.raises(ValueError, match="13.2"):
        require_buildable_layer_stack(unbalanced, _layout(), _plane_plan())


def test_routing_entry_refuses_planes_the_stack_does_not_declare() -> None:
    from pcbsmith.production_planes import require_buildable_layer_stack

    profile = _four_layer_profile(layer_stack=_stack())
    with pytest.raises(ValueError, match="contradicts the declared layer stack"):
        require_buildable_layer_stack(profile, _layout(), _plane_plan("/A"))
