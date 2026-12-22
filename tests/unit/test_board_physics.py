"""Heat and voltage-drop prediction against hand calculation, dense algebra and measurement."""

from __future__ import annotations

import math

import numpy as np
import pytest
from tests.unit.test_board_geometry_rules import board, footprint, pad
from tests.unit.test_netlist_rules import part
from tests.unit.test_netlist_topology_rules import chip, diode, led, regulator, res, two

from pcbsmith.kicad.saved_board import read_saved_board
from pcbsmith.netlist_rules import NetlistPart, NetlistPin, _Netlist
from pcbsmith.physics.board import analyse
from pcbsmith.physics.graph import Graph, Solver
from pcbsmith.physics.loads import derive_loads
from pcbsmith.physics.network import copper_resistivity, solve_net
from pcbsmith.physics.report import render_physics_page
from pcbsmith.physics.rules import physics_findings, physics_report, via_capacity_a
from pcbsmith.physics.thermal import ThermalGrid, solve_board
from pcbsmith.rule_profiles import DEFAULT_PCB_RULE_PROFILE

OZ = 0.035


def test_solver_matches_dense_algebra_with_strong_and_weak_links():
    rng = np.random.default_rng(7)
    n = 40 * 40
    index = np.arange(n).reshape(40, 40)
    a = np.concatenate([index[:, :-1].ravel(), index[:-1].ravel()])
    b = np.concatenate([index[:, 1:].ravel(), index[1:].ravel()])
    g = 10.0 ** rng.uniform(-3, 2, len(a))  # copper beside laminate: five decades
    leak = np.full(n, 1e-4)
    source = rng.uniform(0, 1, n)
    dense = np.diag(leak)
    np.add.at(dense, (a, a), g)
    np.add.at(dense, (b, b), g)
    np.add.at(dense, (a, b), -g)
    np.add.at(dense, (b, a), -g)
    got, _ = Solver(Graph(a, b, g, leak)).solve(source, tolerance=1e-10)
    assert np.allclose(got, np.linalg.solve(dense, source), rtol=1e-6)


def plate(power_w: float, copper: float) -> tuple[ThermalGrid, np.ndarray]:
    share = np.full((2, 40, 40), copper)
    grid = ThermalGrid(1.0, share, (OZ, OZ), (1.5,), np.ones((40, 40)), np.zeros((40, 40)))
    heat = np.zeros_like(share)
    heat[0, 18:22, 18:22] = power_w / 16
    return grid, heat


def test_all_heat_leaves_the_board_and_copper_spreads_it():
    grid, heat = plate(1.0, 1.0)
    spread = solve_board(grid, heat)
    assert spread.dissipated_w == pytest.approx(spread.power_w, rel=1e-3)
    bare = solve_board(*plate(1.0, 0.0))
    assert bare.rise_k.max() > 3 * spread.rise_k.max()
    # A 40 x 40 mm plate losing heat at 8 to 16 W/m2K from both sides: 20 to 40 K per watt.
    assert 20 < float(spread.rise_k.mean()) < 40
    with pytest.raises(ValueError, match="non-negative"):
        solve_board(grid, -heat)


def test_measured_trace_temperature():
    """Brooks and Adam: 100 mil, 1.9 mil copper at 9.35 A reached 67.0 C from 20 C."""
    cell, width, thick = 0.5, 2.54, 1.9 * 0.0254
    ny, nx = 50, 384
    copper = np.zeros((2, ny, nx))
    edges = np.arange(ny + 1) * cell
    low, high = 12.5 - width / 2, 12.5 + width / 2
    row = np.clip(np.minimum(edges[1:], high) - np.maximum(edges[:-1], low), 0, cell) / cell
    copper[0, :, 40:344] = row[:, None]
    copper[0, 17:33, 14:40] = copper[0, 17:33, 344:370] = 1
    copper[0, :4] = copper[0, -4:] = 1
    grid = ThermalGrid(cell, copper, (thick, 0.0483), (1.6,), np.ones((ny, nx)),
                       np.zeros((ny, nx)))
    share = np.zeros_like(copper)
    share[0, :, 40:344] = row[:, None]
    mean = 40.0
    for _ in range(4):
        ohm = 1.72e-8 * (1 + 0.00393 * (mean - 20)) * 0.152 / (width * thick * 1e-6)
        field = solve_board(grid, share / share.sum() * 9.35**2 * ohm, ambient_c=20)
        mean = 20 + float((field.rise_k * share).sum() / share.sum())
    assert 20 + float(field.rise_k[0].max()) == pytest.approx(67.0, rel=0.08)


# Voltage drop ----------------------------------------------------------------------------

def landing(ref: str, x: float, net: str = "+5V", y: float = 20) -> str:
    return footprint("L:P", ref, x, y, 0, pad("1", "smd", "rect", 0, 0, 1, 1, net))


def track(x0: float, x1: float, layer: str = "F.Cu", width: float = 0.5, y: float = 20) -> str:
    return (f'(segment (start {x0} {y}) (end {x1} {y}) (width {width}) (layer "{layer}") '
            '(net "+5V"))')


VIA = '(via (at {x} 20) (size 0.8) (drill 0.4) (layers "F.Cu" "B.Cu") (net "+5V"))'


def flow(tmp_path, *items: str, amps: float = 1.0, plating: float = 0.02):
    saved = read_saved_board(board(tmp_path, *items))
    return solve_net(saved, "+5V", ("J1", "1"), {("U1", "1"): amps},
                     copper_thickness_mm={"F.Cu": OZ, "B.Cu": OZ}, layer_gap_mm=1.53,
                     plating_mm=plating, temperature_c=20.0)


def test_straight_track_and_via_match_ohms_law(tmp_path):
    rho = copper_resistivity(20.0)
    result = flow(tmp_path, landing("J1", 5), landing("U1", 35), track(5, 35), amps=2.0)
    # The current enters where the track leaves the pad: 29 to 30 mm of track count.
    full = 2.0 * rho * 30e-3 / (0.5e-3 * OZ * 1e-3)
    assert 0.94 * full < result.drop_v["U1", "1"] <= 1.001 * full
    direct = flow(tmp_path, landing("J1", 5), landing("U1", 35), track(5, 20), track(20, 35))
    hop = flow(tmp_path, landing("J1", 5), landing("U1", 35), track(5, 20),
               track(20, 30, "B.Cu"), track(30, 35), VIA.format(x=20), VIA.format(x=30))
    barrel = rho * 1.53e-3 / (math.pi * 0.4e-3 * 0.02e-3)
    extra = hop.drop_v["U1", "1"] - direct.drop_v["U1", "1"]
    assert extra == pytest.approx(2 * barrel, rel=0.2)
    assert max(v.current_a for v in hop.vias) == pytest.approx(1.0)
    assert result.loss_w == pytest.approx(2.0 * result.drop_v["U1", "1"], rel=1e-3)


@pytest.mark.parametrize(("items", "plating"), [
    ((track(5, 15), track(18, 35)), 0.02),  # a gap
    ((track(5, 20), track(20, 35, "B.Cu")), 0.02),  # layer change without a via
    ((track(5, 20), track(20, 30, "B.Cu"), track(30, 35), VIA.format(x=20), VIA.format(x=30)),
     0.0),  # a board without plated holes
])
def test_missing_copper_is_reported(tmp_path, items, plating):
    result = flow(tmp_path, landing("J1", 5), landing("U1", 35), *items, plating=plating)
    assert result.unreached == (("U1", "1"),)


def test_filled_pour_carries_current_and_an_unfilled_one_does_not(tmp_path):
    points = "(xy 2 15) (xy 38 15) (xy 38 25) (xy 2 25)"
    zone = (f'(zone (net "+5V") (layer "F.Cu") (connect_pads yes (clearance 0.3)) '
            f"(polygon (pts {points}))")
    ends = (landing("J1", 5), landing("U1", 35))
    assert flow(tmp_path, *ends, f"{zone})").unreached == (("U1", "1"),)
    result = flow(tmp_path, *ends, f'{zone} (filled_polygon (layer "F.Cu") (pts {points})))')
    assert result.unreached == ()
    sheet = copper_resistivity(20.0) / (OZ * 1e-3)
    assert 2.5 * sheet < result.drop_v["U1", "1"] < 7 * sheet  # 3 squares plus spreading


# Loads --------------------------------------------------------------------------------------

def loads(*parts: NetlistPart, amps: dict[str, float] | None = None,
          power: dict[str, float] | None = None):
    return derive_loads(_Netlist(parts, None, amps), power)


def supply(net: str = "+5V", ref: str = "J1") -> NetlistPart:
    return part(ref, "Connector_Generic:Conn_01x02", "in", {
        "1": ("Pin_1", "passive", net), "2": ("Pin_2", "passive", "GND")})


def test_resistor_led_and_regulator_heat():
    model = loads(supply(), res("R1", "+5V", "A", "320"), led("A"))
    assert model.heat["R1"].power_w == pytest.approx(0.01**2 * 320, rel=0.02)
    assert model.heat["D1"].power_w == pytest.approx(0.01 * 1.81, rel=0.05)
    model = loads(supply(), regulator("+5V", "+3V3"), chip("U2", vdd="+3V3"),
                  amps={"+3V3": 0.5})
    assert model.heat["U1"].power_w == pytest.approx(0.5 * 1.7, rel=0.02)


def test_unknown_supply_current_is_said_and_wrong_names_are_refused():
    assert "U1" in loads(supply(), chip()).unknown
    with pytest.raises(ValueError):
        loads(supply(), chip(), power={"U9": 1.0})
    with pytest.raises(ValueError):
        loads(supply(), chip(), amps={"+55V": 1.0})


# The whole board ------------------------------------------------------------------------------

def result(tmp_path, *items: str, parts: list[NetlistPart], amps: dict[str, float] | None = None,
           power: dict[str, float] | None = None, ambient: float | None = 25.0):
    netlist = _Netlist(parts, None, amps, ambient)
    saved = read_saved_board(board(tmp_path, *items))
    return analyse(saved, netlist, DEFAULT_PCB_RULE_PROFILE, declared_power_w=power, cell_mm=1.0)


def fired(outcome) -> set[tuple[str, str]]:
    return {(f.rule, f.severity) for f in physics_findings(outcome) if f.rule != "15.6"}


def two_pads(ref: str, x: float, y: float, first: str, second: str) -> str:
    return footprint("L:P", ref, x, y, 0, pad("1", "smd", "rect", 0, 0, 1, 1, first)
                     + pad("2", "smd", "rect", 0, 4, 1, 1, second))


def ground(x0: float, x1: float) -> str:
    return (f'(segment (start {x0} 24) (end {x1} 24) (width 3) (layer "F.Cu") (net "GND"))')


def load_chip(minimum: float = 4.5) -> NetlistPart:
    return NetlistPart("U1", "Logic:Chip", "chip", True, (
        NetlistPin("1", "VDD", "power_in", "+5V"), NetlistPin("2", "GND", "power_in", "GND")),
        limits=(("vcc_min_v", minimum),))


def powered(tmp_path, *copper: str, amps: float = 1.0, minimum: float = 4.5, **kw):
    return result(tmp_path, two_pads("J1", 5, 20, "+5V", "GND"),
                  two_pads("U1", 35, 20, "+5V", "GND"), ground(5, 35), *copper,
                  parts=[supply(), load_chip(minimum)], amps={"+5V": amps}, **kw)


def test_good_supply_passes_and_each_rule_fires(tmp_path):
    good = powered(tmp_path, track(5, 35, width=2.0), amps=0.3, power={"U1": 0.05})
    assert fired(good) == set()
    assert ("15.2", "warning") in fired(
        powered(tmp_path, track(5, 35, width=0.2), amps=2.5))
    assert ("15.2", "blocker") in fired(
        powered(tmp_path, track(5, 35, width=0.2), amps=2.5, minimum=4.95))
    assert ("15.4", "blocker") in fired(powered(tmp_path, track(5, 15)))
    assert ("15.1", "warning") in fired(
        powered(tmp_path, track(5, 35, width=2.0), power={"U1": 4.0}))
    vias = (track(5, 20, width=2.0), track(20, 30, "B.Cu", 2.0), track(30, 35, width=2.0),
            VIA.format(x=20), VIA.format(x=30))
    assert ("15.3", "warning") in fired(
        powered(tmp_path, *vias, amps=1.5 * via_capacity_a(0.4)))


def test_sensor_beside_a_heat_source(tmp_path):
    def sensor_at(x: float) -> set[tuple[str, str]]:
        parts = [supply(), res("R1", "+5V", "GND", "50", "2512"), NetlistPart(
            "U4", "Sensor_Temperature:LM75B", "LM75B", True,
            (NetlistPin("1", "SDA", "bidirectional", "SDA"),))]
        return fired(result(
            tmp_path, two_pads("J1", 5, 20, "+5V", "GND"), two_pads("R1", 12, 20, "+5V", "GND"),
            track(5, 12, width=2), ground(5, 12), footprint(
                "L:S", "U4", x, 20, 0, pad("1", "smd", "rect", 0, 0, 1, 1, "SDA")),
            parts=parts))

    assert ("15.5", "warning") in sensor_at(16)
    assert ("15.5", "warning") not in sensor_at(48)


def test_missing_facts_are_reported_not_passed(tmp_path):
    outcome = powered(tmp_path, track(5, 35, width=2.0), ambient=None)
    report = physics_report(outcome)
    assert report["rules"]["15.1"]["status"] == "insufficient_information"
    assert any("ambient" in m for m in report["rules"]["15.1"]["missing"])
    # The board's pads and the netlist must name the same net.
    crossed = result(tmp_path, two_pads("J1", 5, 20, "+5V", "GND"),
                     two_pads("U1", 35, 20, "GND", "+5V"), track(5, 35), ground(5, 35),
                     parts=[supply(), load_chip()], amps={"+5V": 0.1})
    assert "disagree" in crossed.unknown["+5V"]


def test_page_is_self_contained_and_escapes_names(tmp_path):
    outcome = powered(tmp_path, track(5, 35, width=2.0), power={"U1": 0.5})
    page = render_physics_page(outcome, physics_report(outcome), "<script>x</script>")
    assert "<script>x</script>" not in page
    assert "http://" not in page.replace("http://www.w3.org", "") and "https://" not in page


def test_clamp_diode_has_no_steady_heat():
    model = loads(supply(), diode("+5V", "GND", "Device:D_Zener", "Zener diode"))
    assert "D2" not in model.heat
    assert two("C1", "Device:C", "1u", "+5V", "GND").reference not in model.heat


def test_release_evidence_never_blocks_on_an_estimate_it_could_not_make(tmp_path, monkeypatch):
    import json

    from pcbsmith.physics import report as module

    saved = board(tmp_path, landing("J1", 5))
    assert module.release_physics(saved, None, tmp_path / "a") == []
    note = json.loads((tmp_path / "a" / "board-physics.json").read_bytes())
    assert (note["status"], "specification" in note["reason"]) == ("not_run", True)

    bad = powered(tmp_path, track(5, 15))  # copper stops short of the load
    monkeypatch.setattr(module, "analyse_project", lambda *a: bad)
    monkeypatch.setattr(module.NativeProjectSpec, "model_validate_json", lambda data: None)
    (tmp_path / "spec.json").write_text("{}")
    blockers = module.release_physics(saved, tmp_path / "spec.json", tmp_path / "b")
    assert blockers and all(b.startswith("15.4") for b in blockers)
    assert (tmp_path / "b" / "heat-map.html").stat().st_size > 10_000


@pytest.mark.parametrize(("process", "plated", "joined"), [
    ("plated_through_hole", True, True),
    ("manual_rivet_or_wire", False, True),  # a home-made board: a wire soldered on both faces
    ("none", False, False),
])
def test_layers_are_joined_the_way_the_process_says(process, plated, joined):
    from types import SimpleNamespace

    from pcbsmith.physics.board import CopperStack

    fab = DEFAULT_PCB_RULE_PROFILE.geometry.model_copy(update={
        "via_process": process, "plated_through_vias_available": process == "plated_through_hole"})
    stack = CopperStack.from_profile(SimpleNamespace(geometry=fab), ("F.Cu", "B.Cu"))
    assert (stack.plated, stack.joined) == (plated, joined)
