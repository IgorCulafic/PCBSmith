"""Every check of the design form must fire on a broken form and stay quiet on the good one."""

from __future__ import annotations

import copy
import importlib.util
import json
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
TOOL = ROOT / "tools" / "check_design.py"
EXAMPLE = ROOT / "docs" / "design-guide" / "example-design.json"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_design", TOOL)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


tool = _load()
GOOD = tool.read_form(EXAMPLE.read_text(encoding="utf-8"))
Change = Callable[[dict[str, Any]], object]


def found(change: Change, step: int = 10) -> list[tuple[str, int, str, str]]:
    form = copy.deepcopy(GOOD)
    change(form)
    return tool.check(form, step).found


def test_example_has_nothing_to_fix():
    result = tool.check(copy.deepcopy(GOOD))
    assert result.count("FIX") == 0, result.found
    assert {f[2] for f in result.found} == {"USB-C socket, 6 contacts", "Pin header 2x3, 2.54 mm"}


def _part(form: dict[str, Any], ref: str) -> dict[str, Any]:
    return next(p for p in form["step2_parts"] if p["ref"] == ref)


def _drive_from_5v(form: dict[str, Any]) -> None:
    form["step2_facts"]["AP2112K-3.3TRG1"]["pins"]["4"] = {"name": "PG", "kind": "output"}
    del form["step4_no_connect"]["U1.4"], form["step4_no_connect"]["U2.13"]
    form["step4_nets"]["GOOD"] = ["U1.4", "U2.13"]


def _open_drain(form: dict[str, Any]) -> None:
    _drive_from_5v(form)
    form["step2_facts"]["AP2112K-3.3TRG1"]["pins"]["4"]["kind"] = "open_drain"


CASES: dict[str, tuple[Change, str, str, str]] = {
    "wish without answer": (
        lambda f: f["step1_request"]["wishes"][0].update(how="TODO"), "FIX", "wish 1", "needs"),
    "loads above supply": (
        lambda f: f["step1_request"]["loads"].append(
            {"name": "motor", "net": "VBUS", "normal_a": 2, "peak_a": 3, "basis": "given"}),
        "FIX", "VBUS", "the supply gives 0.5 A"),
    "supply range": (
        lambda f: f["step1_request"]["supplies"][0].update(max_v=None), "FIX", "VBUS", "'max_v'"),
    "reference twice": (
        lambda f: f["step2_parts"].append(dict(_part(f, "R1"))), "FIX", "R1", "used 2 times"),
    "part without purpose": (
        lambda f: _part(f, "C2").update(purpose=""), "FIX", "C2", "missing: purpose"),
    "facts without source": (
        lambda f: f["step2_facts"]["ATtiny84A-SSU"].pop("source"), "FIX", "ATtiny84A-SSU",
        "needs 'source'"),
    "pins against our card": (
        lambda f: f["step2_facts"]["AP2112K-3.3TRG1"]["pins"].update({
            "1": {"name": "GND", "kind": "ground"}, "2": {"name": "VIN", "kind": "power_in"}}),
        "FIX", "AP2112K-3.3TRG1", "pin 1 is VIN, not GND"),
    "supply limit against our card": (
        lambda f: f["step2_facts"]["AP2112K-3.3TRG1"].update(supply_v=[2.5, 16]), "FIX",
        "AP2112K-3.3TRG1", "our checked card says 6 V"),
    "wish names absent part": (
        lambda f: f["step1_request"]["wishes"][0].update(fulfilled_by=["K9"]), "FIX", "wish 1",
        "not in the part list"),
    "pin forgotten": (
        lambda f: f["step4_nets"]["GND"].remove("J1.B12"), "FIX", "J1", "B12 (GND)"),
    "pin twice": (
        lambda f: f["step4_nets"]["LED"].append("U2.5"), "FIX", "U2.5", "listed 2 times"),
    "pin that does not exist": (
        lambda f: f["step4_nets"]["LED"].append("U2.15"), "FIX", "U2.15", "has no pin 15"),
    "part that does not exist": (
        lambda f: f["step4_nets"]["LED"].append("Q1.1"), "FIX", "Q1.1", "no part"),
    "net with one pin": (
        lambda f: f["step4_nets"]["MISO"].remove("J2.1"), "FIX", "MISO", "only one pin"),
    "ground pin left open": (
        lambda f: (f["step4_nets"]["GND"].remove("J2.6"),
                   f["step4_no_connect"].update({"J2.6": "not needed"})),
        "FIX", "J2.6", "ground pin and is left open"),
    "open without reason": (
        lambda f: f["step4_no_connect"].update({"U1.4": ""}), "FIX", "U1.4", "without a reason"),
    "bridged part": (
        lambda f: (f["step4_nets"]["LED_A"].remove("R5.2"), f["step4_nets"]["LED"].append("R5.2")),
        "FIX", "R5", "both ends are on LED"),
    "supply on ground": (
        lambda f: (f["step4_nets"]["V33"].remove("U2.1"), f["step4_nets"]["GND"].append("U2.1")),
        "FIX", "GND", "joins a supply pin and a ground pin"),
    "input without level": (
        lambda f: (f["step4_nets"]["V33"].remove("R3.1"), f["step4_nets"]["RESET_N"].remove("R3.2"),
                   f["step2_parts"].remove(_part(f, "R3"))),
        "FIX", "RESET_N", "nothing gives this input a level"),
    "button without resistor": (
        lambda f: (f["step4_nets"]["V33"].remove("R4.1"), f["step4_nets"]["BUTTON"].remove("R4.2"),
                   f["step2_parts"].remove(_part(f, "R4"))),
        "CHECK", "BUTTON", "a switch without a resistor"),
    "open drain without pull-up": (_open_drain, "FIX", "GOOD", "needs a pull-up"),
    "5 V output on 3.3 V input": (_drive_from_5v, "FIX", "GOOD", "drives up to 5.5 V"),
    "too much voltage": (
        lambda f: f["step4_voltages"].update(V5=[4.3, 9]), "FIX", "U1.1", "allowed is 6 V"),
    "too little voltage": (
        lambda f: f["step4_voltages"].update(V33=[1.5, 3.4]), "FIX", "U2.1", "it needs 1.8 V"),
    "supply net without voltage": (
        lambda f: f["step4_voltages"].pop("V33"), "FIX", "V33", "lowest and highest voltage"),
    "input too low for the regulator": (
        lambda f: f["step4_voltages"].update(V5=[3.4, 5.5]), "FIX", "V33", "cannot stay at 3.23 V"),
    "regulator without dropout": (
        lambda f: f["step2_facts"]["AP2112K-3.3TRG1"].pop("dropout_v"), "CHECK", "U1",
        "'dropout_v'"),
    "capacitor rating missing": (
        lambda f: _part(f, "C1").pop("rated_v"), "FIX", "C1", "'rated_v'"),
    "capacitor rating too low": (
        lambda f: _part(f, "C1").update(rated_v=6.3), "FIX", "C1", "can see 5.5 V"),
    "capacitor rating tight": (
        lambda f: _part(f, "C1").update(rated_v=10), "CHECK", "C1", "twice the voltage"),
    "wrong arithmetic": (
        lambda f: f["step5_calculations"][0].update(result=0.01), "FIX", "heat of the regulator",
        "not 0.01"),
    "limit broken": (
        lambda f: f["step5_calculations"][0].update(limit="<= 0.01"), "FIX",
        "heat of the regulator", "outside the limit"),
    "calculation is code": (
        lambda f: f["step5_calculations"][0].update(expression="__import__('os').getcwd()"), "FIX",
        "heat of the regulator", "cannot work out"),
    "regulator without heat": (
        lambda f: f["step5_calculations"].__delitem__(slice(0, 2)), "FIX", "U1", "makes a supply"),
    "overlap": (
        lambda f: f["step6_placement"]["C3"].update(x_mm=27), "FIX", "U2 and C3", "overlap"),
    "over the edge": (
        lambda f: f["step6_placement"]["TP1"].update(y_mm=0.5), "FIX", "TP1", "over the edge"),
    "outside the board": (
        lambda f: f["step6_placement"]["TP1"].update(x_mm=45), "FIX", "TP1", "completely outside"),
    "board too large": (
        lambda f: f["step6_board"].update(width_mm=60), "FIX", "board", "larger than"),
    "no position": (
        lambda f: f["step6_placement"].pop("TP2"), "FIX", "TP2", "has no position"),
    "capacitor too far": (
        lambda f: f["step6_placement"]["C1"].update(x_mm=17, y_mm=3.5), "FIX", "C1",
        "away from U1.1 at x"),
    "capacitor on the wrong side": (
        lambda f: f["step6_placement"]["C3"].update(x_mm=33, y_mm=17.8), "FIX", "C3",
        "away from U2.1"),
    "supply pin without capacitor": (
        lambda f: f["step6_capacitors"].pop("C3"), "FIX", "U2.1", "has no capacitor"),
    "capacitor on another net": (
        lambda f: f["step6_capacitors"].update(C3=["U1.1"]), "CHECK", "C3", "but is wired to"),
    "track too narrow": (
        lambda f: f["step7_tracks"].update(V5={"width_mm": 0.2, "current_a": 3}), "FIX", "V5",
        "too narrow"),
    "layout notes missing": (
        lambda f: f.pop("step7_layout"), "FIX", "step7_layout", "keep-out areas"),
    "supply without track": (
        lambda f: f["step7_tracks"].pop("V33"), "FIX", "V33", "write its track width"),
    "no first power-up": (
        lambda f: f.update(step10_first_power_up=["..."]), "FIX", "step10_first_power_up",
        "not filled in"),
    "unknown field": (lambda f: f.update(step9=[]), "FIX", "step9", "not a field"),
}


@pytest.mark.parametrize("name", CASES)
def test_each_check_fires(name):
    change, level, where, text = CASES[name]
    hits = [f for f in found(change) if f[0] == level and f[2] == where and text in f[3]]
    assert hits, found(change)


@pytest.mark.parametrize("change,net", [
    (_open_drain, "GOOD"), (CASES["input without level"][0], "RESET_N"),
    (CASES["button without resistor"][0], "BUTTON")])
def test_a_pull_up_elsewhere_counts(change, net):
    """In a trial the form drove a model to add resistors that the plugged-on board already had."""

    def with_pull(form: dict[str, Any]) -> None:
        change(form)
        pins = form["step2_facts"]["ATtiny84A-SSU"]["pins"]
        number = next(p for p in form["step4_nets"][net] if p.startswith("U2.")).partition(".")[2]
        pins[number]["pull"] = "internal, datasheet page 58"

    assert [f for f in found(change) if f[2] == net]
    assert not [f for f in found(with_pull) if f[2] == net]


def test_boost_capacitors_and_protection_transistors_are_no_faults():
    """Both were reported wrongly in the pilot of the third blind test."""

    def boost(form: dict[str, Any]) -> None:
        form["step2_facts"]["AP2112K-3.3TRG1"]["pins"]["1"]["kind"] = "passive"
        form["step4_nets"]["GND"].remove("C1.2")
        form["step4_nets"]["V33"].append("C1.2")

    assert not [f for f in found(boost) if "is wired to" in f[3]]

    def transistor(form: dict[str, Any]) -> None:
        text = json.dumps(form).replace('"U1', '"Q1').replace("U1\"", "Q1\"")
        form.clear()
        form.update(json.loads(text))
        form["step2_facts"]["AP2112K-3.3TRG1"].pop("dropout_v")

    assert not [f for f in found(transistor) if "dropout_v" in f[3]]


def test_stated_pin_positions_are_used():
    def change(form: dict[str, Any]) -> None:
        form["step6_placement"]["U2"]["pins_at_mm"] = {"1": [38, 20]}

    assert [f for f in found(change) if f[2] == "C3" and "U2.1 at x 38.0, y 20.0" in f[3]]


def _pi(form: dict[str, Any], y1: float, y2: float) -> None:
    """Add a 40-pin header; the row with pin 1 is y1 below the edge, the other y2."""
    form["step2_facts"]["Pi header"] = {
        "not_checked": "test", "body_mm": [51, 5], "mount": "tht",
        "pins": {str(n): {"name": f"P{n}", "kind": "passive"} for n in range(1, 41)}}
    form["step2_parts"].append({"ref": "J9", "part": "Pi header", "value": "Raspberry Pi",
                                "package": "2x20", "purpose": "plugs onto the Raspberry Pi"})
    form["step4_no_connect"].update({f"J9.{n}": "test" for n in range(1, 41)})
    form["step6_placement"]["J9"] = {
        "x_mm": 32.5, "y_mm": 3.5, "rotation": 0, "side": "bottom",
        "pins_at_mm": {"1": [8.37, y1], "2": [8.37, y2], "39": [56.63, y1]}}


@pytest.mark.parametrize("turned", [False, True])
def test_swapped_header_rows(turned):
    """KiCad's own Raspberry Pi template has pin 2 nearer to the board edge than pin 1."""

    def rows(y1: float, y2: float) -> list[str]:
        def change(form: dict[str, Any]) -> None:
            _pi(form, y1, y2)
            if turned:
                at = form["step6_placement"]["J9"]["pins_at_mm"]
                for k, (x, y) in at.items():
                    at[k] = [-y, x]

        return [f[3] for f in found(change) if f[2] == "J9" and "swapped" in f[3]]

    assert not rows(4.77, 2.23)
    assert rows(2.23, 4.77)


def test_pi_holes():
    def holes(x: float) -> list[str]:
        def change(form: dict[str, Any]) -> None:
            _pi(form, 4.77, 2.23)
            form["step6_placement"]["H1"].update(x_mm=x, y_mm=3.5)
            form["step6_placement"]["H2"].update(x_mm=3.5, y_mm=3.5)

        return [f[3] for f in found(change) if "29 mm" in f[3]]

    assert not holes(61.5)
    assert holes(60)


def test_pin_positions_follow_the_usual_numbering():
    spot = tool.pin_spot
    assert spot(1, 14, "dual", 1.27, 6, 8.7) == pytest.approx((-3, -3.81))
    assert spot(14, 14, "dual", 1.27, 6, 8.7) == pytest.approx((3, -3.81))
    assert spot(8, 14, "dual", 1.27, 6, 8.7) == pytest.approx((3, 3.81))
    assert spot(4, 5, "dual", 0.95, 2.8, 2.9) == pytest.approx((1.4, 0.95))
    assert spot(5, 5, "dual", 0.95, 2.8, 2.9) == pytest.approx((1.4, -0.95))
    assert spot(3, 3, "dual", None, 2.4, 2.9) == pytest.approx((1.2, 0))
    assert spot(2, 3, "dual", None, 2.4, 2.9) == pytest.approx((-1.2, 0.95))
    assert spot(9, 32, "quad", 0.8, 9, 9) == pytest.approx((-2.8, 4.5))
    assert spot(17, 32, "quad", 0.8, 9, 9) == pytest.approx((4.5, 2.8))
    assert spot(25, 32, "quad", 0.8, 9, 9) == pytest.approx((2.8, -4.5))
    assert spot(3, 3, "single", 2.3, 7, 6.5) == pytest.approx((-3.5, 2.3))  # SOT-223
    assert spot(33, 33, "quad", 0.8, 9, 9) == (0, 0)


def test_turned_bodies():
    box = tool.Box
    assert box(0, 0, 10, 2, 0).overlap(box(0, 4, 10, 2, 0)) == pytest.approx(-2)
    assert box(0, 0, 10, 2, 90).overlap(box(0, 4, 2, 2, 0)) > 0
    assert box(0, 0, 2, 2, 0).gap(box(5, 0, 2, 2, 0)) == pytest.approx(3)
    # counter-clockwise with y pointing down: the right end of a part goes up
    assert box(0, 0, 10, 2, 90).point(5, 0) == pytest.approx((0, -5))


def test_track_width_agrees_with_the_guide():
    for width, amps in ((0.25, 0.9), (0.5, 1.4), (1, 2.4), (2, 3.9), (3, 5.3), (5, 7.7)):
        assert tool.track_current(width, 10) == pytest.approx(amps, abs=0.06)


def test_steps_are_checked_one_after_the_other():
    form = {k: v for k, v in copy.deepcopy(GOOD).items() if not k.startswith(("step5", "step6"))}
    assert tool.check(form, 4).count("FIX") == 0
    assert tool.check(form, 6).count("FIX") > 0


@pytest.mark.parametrize("text,word", [
    ('{"a": 1,}', "line 1"), ('{"a": "x\ny"}', "line breaks"), ('{"a": 1, "a": 2}', "twice"),
    ("[]", "one JSON object")])
def test_unreadable_form(text, word):
    with pytest.raises(tool.FormError, match=word):
        tool.read_form(text)


def test_form_inside_a_text_answer():
    text = "Here is my design.\n```json\n" + json.dumps(GOOD) + "\n```\nDone."
    assert tool.read_form(text) == GOOD


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16"])
def test_forms_written_by_windows_tools_are_read(encoding, tmp_path, capsys):
    """Windows PowerShell writes UTF-16 for ``--blank > design.json``, the guide's first command."""
    form = tmp_path / "design.json"
    form.write_text(EXAMPLE.read_text(encoding="utf-8"), encoding=encoding)
    assert tool.main([str(form)]) == 0
    assert "19 parts" in capsys.readouterr().out


@pytest.mark.parametrize("junk", [None, 5, "x", [], [1], {"a": 1}, [None], [["a"]], {"R1": None}])
def test_junk_is_reported_and_never_crashes(junk):
    for key in GOOD:
        form = copy.deepcopy(GOOD)
        form[key] = junk
        tool.render(tool.check(form), 10)


def test_calculator_takes_arithmetic_only():
    assert tool.calculate("2 * (3 + 4) ** 2 / 7") == pytest.approx(14)
    assert tool.calculate("1 / (2 * pi * 10e3 * 100e-9)") == pytest.approx(159.15, abs=0.01)
    for text in ("9 ** 9 ** 9", "open('x')", "1 / 0", "a", "[1]", "True", "sqrt(-1)", "1 +"):
        with pytest.raises(tool.FormError):
            tool.calculate(text)
    assert tool.within(5, "4.9 .. 5.1") and tool.within(5, "<= 5 V") and not tool.within(5, "> 5")
    assert tool.within(5, "<= 6 (half of 12 W, 0603)") and tool.within(5, "4 .. 6 V (page 3)")
    assert not tool.within(5, "<= 4 (rated 9)")
    assert tool.within(5, "about 5") is None


def test_command_line_runs_without_our_software(tmp_path):
    """Another AI gets only the script: it must work alone, isolated, in an empty folder."""
    script = tmp_path / "check_design.py"
    script.write_text(TOOL.read_text(encoding="utf-8"), encoding="utf-8")

    def run(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([sys.executable, "-I", "-S", str(script), *args], cwd=tmp_path,
                              capture_output=True, text=True, encoding="utf-8", timeout=60)

    good = run(str(EXAMPLE))
    assert good.returncode == 0, good.stdout + good.stderr
    assert "not an approval" in good.stdout and "19 parts" in good.stdout
    blank = run("--blank")
    (tmp_path / "form.json").write_text(blank.stdout, encoding="utf-8")
    assert run("form.json").returncode == 1
    (tmp_path / "form.json").write_text("{", encoding="utf-8")
    assert run("form.json").returncode == 2
    assert run("--facts", "MCP73831").returncode == 2  # no cards here, and it says so


def test_facts_come_from_our_cards():
    card = tool.card_for("MCP73831")
    facts = tool.facts_from_card(card)
    assert facts["pins"]["1"]["kind"] == "output" and facts["pins"]["4"]["kind"] == "power_in"
    assert facts["supply_v"] == [3.75, 6.0]
    for card in tool.cards():
        for pin in tool.facts_from_card(card)["pins"].values():
            assert pin["kind"] in tool.KINDS
            assert (pin["kind"] == "ground") or "GND" != pin["name"]


def test_ground_that_never_reaches_ground_is_named():
    """Blind test 3: printers without a return path on 'OUT1_GND' passed as ready."""
    def split(form: dict[str, Any]) -> None:
        form["step4_nets"]["GND"].remove("J2.6")
        form["step4_nets"]["GND"].remove("TP1.1")
        form["step4_nets"]["ISP_GND"] = ["J2.6", "TP1.1"]

    assert any(f[0] == "FIX" and f[2] == "ISP_GND" and "no part joins it" in f[3]
               for f in found(split))

    def on_purpose(form: dict[str, Any]) -> None:
        split(form)
        form["step4_separate_grounds"] = {"ISP_GND": "the programmer brings its own supply"}

    assert not any("no part joins it" in f[3] for f in found(on_purpose))

    def joined(form: dict[str, Any]) -> None:
        split(form)
        form["step4_nets"]["ISP_GND"].append("R5.1")
        form["step4_nets"]["GND"].append("R5.2")

    assert not any("no part joins it" in f[3] for f in found(joined))


def test_a_net_name_is_no_level():
    """Blind test 3: three enable pins alone on 'U2_OE_GND' were floating."""
    def rename(form: dict[str, Any]) -> None:
        form["step4_nets"]["GND"].remove("U2.14")
        form["step4_nets"]["EN_GND"] = ["U2.14"]
        form["step2_facts"]["ATtiny84A-SSU"]["pins"]["14"]["kind"] = "input"
        form["step4_nets"]["EN_GND"].append(form["step4_nets"]["BUTTON"].pop(0))
        form["step2_facts"]["ATtiny84A-SSU"]["pins"]["5"]["kind"] = "input"

    assert any(f[2] == "EN_GND" and "nothing gives this input a level" in f[3]
               for f in found(rename))


def test_outline_and_pins_must_fit_the_pitch():
    def lying(form: dict[str, Any]) -> None:
        form["step2_facts"]["ATtiny84A-SSU"]["body_mm"] = [8.7, 6.0]

    assert any(f[2] == "U2" and "write body_mm as [6, 8.7]" in f[3] for f in found(lying))

    def crowded(form: dict[str, Any]) -> None:
        form["step2_facts"]["Pin header 2x3, 2.54 mm"]["pitch_mm"] = 2.54
        form["step6_placement"]["J2"]["pins_at_mm"] = {"1": [34.7, 10], "2": [34.7, 11.5]}

    assert any(f[2] == "J2" and "1.50 mm apart" in f[3] for f in found(crowded))

    def covered(form: dict[str, Any]) -> None:
        form["step2_facts"]["Pin header 2x3, 2.54 mm"]["pitch_mm"] = 2.54
        form["step6_placement"]["J2"]["pins_at_mm"] = {"1": [29, 12.5], "2": [36, 12.5]}

    assert [f[2] for f in found(covered) if "solder pad needs" in f[3]] == ["J2.1"]


def test_diode_of_a_switching_regulator_belongs_beside_it():
    def converter(form: dict[str, Any], x: float) -> None:
        form["step2_parts"] += [
            {"ref": "L1", "part": "Coil", "value": "33 uH", "package": "", "body_mm": [6, 6],
             "purpose": "coil"},
            {"ref": "D2", "part": "Schottky", "value": "3 A", "package": "", "body_mm": [2, 2],
             "purpose": "catch diode"}]
        form["step2_facts"]["AP2112K-3.3TRG1"]["pins"]["4"] = {"name": "SW", "kind": "passive"}
        form["step4_no_connect"].pop("U1.4", None)
        form["step4_nets"]["SW"] = ["U1.4", "L1.1", "D2.1"]
        form["step6_placement"]["D2"] = {"x_mm": x, "y_mm": 12.5, "rotation": 0, "side": "bottom"}
        form["step6_placement"]["L1"] = {"x_mm": 17, "y_mm": 12.5, "rotation": 0,
                                         "side": "bottom"}

    def level(x: float) -> list[str]:
        return [f[0] for f in found(lambda form: converter(form, x)) if "the diode at" in f[3]]

    assert level(35) == ["FIX"] and level(26) == ["CHECK"] and level(20) == []


def test_heavy_load_behind_a_plug_wants_storage():
    def heavy(form: dict[str, Any]) -> None:
        form["step1_request"]["loads"][0]["peak_a"] = 0.4

    assert any("storage capacitor" in f[3] for f in found(heavy))

    def stored(form: dict[str, Any]) -> None:
        heavy(form)
        _part(form, "C1")["value"] = "22 uF"

    assert not any("storage capacitor" in f[3] for f in found(stored))
