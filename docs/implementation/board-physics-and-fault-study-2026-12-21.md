# Fault study, new circuit rules and heat/voltage-drop prediction (2026-12-21)

The owner asked for a critical review of the December 14-19 stabilization work, for the
design knowledge the author model holds but had never written down, and for heat prediction.
This page says what was done, what was measured, and what still gets through.

## 1. Review of the December work

Committed unchanged first (`4a457bd`; 5190 tests, 0 failures), then reviewed. Confirmed
defects, all fixed with tests in `tests/unit/test_review_fixes_2026_12.py`:

| Defect | Effect before the fix |
| --- | --- |
| Electrical replay judged the specification, not the saved sheet | A deleted wire or an added part in the schematic went unseen. The netlist is now exported again and compared pin by pin |
| 14.10 looked only for pour corners inside an antenna keepout | A pour covering or crossing the keepout passed |
| Peg and screw holes were checked on one side | A hole through a part on the other side passed |
| `10UF`, `4,7k`, `R47`, `100nF50V`, `6V3` were unreadable | The rules that need the value were silently skipped |
| Missing facts for 7.9, 7.11, 7.16, 7.19 were not listed | Coverage read as passed when nothing had been judged |
| 7.23 mistook some fixed linear regulators for bucks | Wrong regulator budget |
| Any declared voltage was drawn as a supply rail | Divider taps looked like supplies |

One suspected defect (pre-route feasibility ignores a custom outline) is a valid coarse bound;
one was not reproduced.

**LogicBridge evidence mix-up.** The released `logicbridge-four-layer-2026-10-10` keeps the
specification of an earlier two-layer project, `duallaser3`, in its predesign and readiness
evidence. The parts and wiring are the same; the ground-probe positions, process profile and
layer count are not. Any check that read its process from that file used the wrong process. The
current gate refuses this ("Electrical review targets another project"). The delivery was not
changed.

## 2. How many mistakes do the checks catch?

`tools/fault_injection.py` takes correct circuits, makes one realistic mistake at a time and
runs the production checks. A fault counts as caught only by a finding the correct circuit
does not have. `tools/fault_injection_holdout.py` is a second set written by a separate agent
that had not seen the checks.

| Set | Before | After |
| --- | --- | --- |
| Known set: 166 faults, 12 circuits | 47 caught (22 stopped the release) | 121 caught (84 stop the release) |
| Blind set: 100 faults, 8 circuits | 27 caught | **48 caught** on the honest blind run |
| Correct circuits wrongly stopped | not measured | 0 of 20, and 0 of 30 retained specifications |

The blind figure is the one to trust. False alarms on its correct circuits were fixed before
that run, without looking at the faults. After its misses were studied the set reached 61, but
it is spent as a blind test: the next measurement needs a new set.

The new rules are 7.24-7.32, and 7.4 now runs for every managed project; see
[the rulebook](../pcb-design-rules.md). **What still gets through**, mostly because the
specification does not hold the fact:

- supply and ground swapped at a connector (no declared pin meaning);
- limits of any part without a component card;
- wrong filter, timing or gain values (no declared target);
- two functional signals exchanged, or a part whose pinout differs from its symbol;
- one missing decoupling capacitor of several (advice only), a missing fuse.

Three warnings remain on one correct circuit: MCP2515 inputs with internal pull-ups, which
nothing but a card can tell.

## 3. Heat, voltage drop and via current

`src/pcbsmith/physics/` reads the saved board, works out currents and heat from the netlist and
cards, and solves the copper. Rules 15.1-15.6; `pcbsmith board-physics` writes a JSON report and
a self-contained heat map. Managed releases keep both files as evidence. Only a finished
estimate can block, and only for 15.2 (below a card's minimum supply) and 15.4 (no copper path).

| Comparison | Result |
| --- | --- |
| Resistance of a straight track and a via, by hand | within 6 % and 20 % (test tolerances) |
| Solver against dense algebra, conductances over five decades | 1e-6 relative |
| Trace temperatures published by Brooks and Adam | 3 to 10 % high; e.g. 69.5 C against 67.0 C measured |
| SOT-223 on copper areas, National AN-1028 | **45 to 158 % too hot** |

So traces are good, and a small package on little copper is predicted much too hot: the model
has no path from the package body to the air. It errs on the safe side. Use it to compare
layouts and find hot spots, not to approve a power part. Not modelled: enclosures, forced air,
neighbouring boards, transient heating, switching losses unless declared (`part_power_w`).

Finished boards tried: 13 with a specification. Twelve gave a result with no false blocker; one has no embedded symbol
and is recorded as not run. That sweep found a real bug first: hand-soldered wire vias
(`manual_rivet_or_wire`) were treated as open holes.

| Board | Finding |
| --- | --- |
| LM2596 buck r011 at 2 A | Catch diode 118 C, regulator 95 C, output drop 105 mV (15.1) |
| Thermometer R005 | Board under the SHT31 about 2.7 K above the air: it reads high (15.5) |
| 12 V power switch at 5 A | 35.9 C |
| SignalLoom-16 | 43.3 C |

Example pages: `outputs/board-physics-2026-12-21/*/heat-map.html` (local, not in Git).

## 4. Written-down knowledge

[Fabrication, assembly and test](../reference/tacit-knowledge/fabrication-assembly-test.md),
[layout and EMC](../reference/tacit-knowledge/layout-and-emc.md) and
[power and circuits](../reference/tacit-knowledge/power-and-circuits.md) hold the candidates with
confidence, whether a rule covers them, and what a check would need. The numbers are recalled,
not sourced: pin one to a document before it becomes a blocker.

### Discussion with other reviewers

The [panel discussion](../reference/tacit-knowledge/panel-discussion-2026-12-21.md) with two
outside models and a sceptical Claude agent gave rules 7.33-7.37 and 14.18. What was measured:

- No finding on 30 retained designs, 20 correct study circuits, or, for solder paste, 1,726
  board files. Rule 7.34 had no case to examine there; only its own tests exercise it.
- The scores of both fault sets did not change: neither set contains these faults. Their value
  on real mistakes is therefore argued, not measured.
- Solder paste on about 3,600 KiCad library footprints: five parts reported. A first version
  reported twelve, because KiCad draws some openings as graphics; those are now left alone.

## 5. Recommended next, by value

1. Let a specification declare what each connector pin is (supply, ground, signal). It closes
   the most dangerous remaining gap.
2. Component cards for the parts used most; every card switches on limits in many rules.
3. Run the existing layout evaluators automatically (hot loop, switch-node copper, oscillator
   zone, protection order, sensor isolation, return adjacency). Today none runs in a release.
4. Refill zones and check the DRC report's board hash in `export_fab_package`.
5. Add the package-body heat path, then validate again against AN-1028.
6. Write a new blind fault set. The present one has been opened, and 7.33-7.37 were added since.
7. Declare which supplies can be on while others are off. All reviewers ranked back-powering
   first, and no rule can see it without that.
