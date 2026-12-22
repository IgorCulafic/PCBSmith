# PCB Design Rules Knowledge Base

Date: 2026-07-02

Policy reconciliation (2026-07-14): applicability/source-status findings in
docs/reference/current-materials-knowledge-base-2026-07-14.md supersede older
broad wording. Implemented checks can remain on **policy hold** when their
scope is broader than their evidence.

Governance: this file is the authoritative rulebook. AI reviewers currently
edit it directly with user permission; once rule confinement is enabled they
must instead propose changes in `docs/ai-rule-suggestions.md` for human
promotion. Rules with machine checks are enforced by
`src/pcbsmith/kicad/design_checks.py`; every promoted rule should gain one.

Status: v1 — general rules PCBSmith encodes as circuit composition, placement,
routing, and review predicates. Every rule cites its source. Rules marked
`pending` gate features (notably: switching-converter board generation stays
`not_run` until every rule in section 3 has a machine check).

Sources:

- `TI-DS`: Texas Instruments LM2596 datasheet, SNVS124G (Nov 1999, rev Mar
  2023), cached at `ai_assets/datasheets/ti-lm2596.pdf`.
- `REF-BC2596`: PCBWay community reference design `BC-LM2596-ADJ.kicad_sch`
  (Ampnics, KiCad 9.0.1) — the ubiquitous LM2596 module.
- `SESSION`: review findings from generated boards in this repo (see
  `outputs/` revisions and git history).
- `VIDEO-2026-12-13`: rule candidates from the user's 1,128-video corpus
  (Phil's Lab, Robert Feranec and guests, Leonardo Marquez, Boris Woodward),
  each checked against its Whisper transcript; reviews and timestamps in
  `docs/reference/videos/corpus-2026-12-13/`.

These rules are deliberately general: they came from one regulator's
documentation, but each is stated as the transferable principle so it applies
to future, more complex designs.

## 1. Connectors and off-board interfaces

- **1.1 Connectors belong at board edges or corners — ANY edge.** Off-board
  wiring must not reach into the interior of the board; which edge is a
  layout choice, what matters is solder and wiring access. (`SESSION` — human
  review caught interior placement and later clarified that all four edges
  qualify; `REF-BC2596` uses four single-pin pads at the corners.)
  - Machine check: connector footprints are classified (`is_connector`); the
    first leads the row at the left edge and any further connectors close the
    row at the right edge, so power enters one side and exits the other.
    Status: **implemented** (`kicad/board.py`); edge-parallel orientation
    **implemented** in both layouts — the official 1x02 vertical header
    stacks its pins along the edge, and the row channel gives each stacked
    pad its own escape column (`_connector_escapes`) so drops never pass
    through a neighbouring pad.
  - Exemption: connector-footprint parts that carry ON-BOARD modules
    (display headers, module sockets) are not off-board wiring; they are
    exempt **by declaration** via `connector_edge_exempt_refs` on the
    checks spec, so the exemption stays visible and reviewable.
    (`SESSION` — thermometer J2/J3 OLED sockets sit mid-stem by design.)
    Status: **implemented** (`kicad/design_checks.py`).
- **1.2 Single-pin solder pads at corners are a valid connector style for
  modules.** (`REF-BC2596` J1–J4.) Status: **pending** (footprint library has
  no 1-pin pad entry yet).
- **1.3 Indicator LEDs sit near the board edge where they are visible.**
  (`REF-BC2596`; general product convention.) Status: circuit-level
  **implemented** for the buck (power LED branch); placement rule **pending**.
- **1.4 A protected off-board signal must encounter its declared ESD stage
  before the protected load.** Status: semantic evaluator **implemented**. The
  checker replays connector-zone identity, exact routed-copper legs, and the
  ingress/egress physical pads of each protection or filter transition. Every
  involved net must have a complete terminal inventory; undeclared parallel or
  bypass components fail the ordering policy. Hard PASS/FAIL additionally
  requires revision-identified, hash-pinned, locator-verified,
  applicability-confirmed evidence bound to the exact chain. This rule proves
  ordering only; part rating, clamp voltage, return path, EMC, and immunity
  validation remain separate requirements.

## 2. Capacitors and decoupling

- **2.1 Every bulk electrolytic gets a small parallel ceramic (typ. 100 nF)
  for high-frequency decoupling, placed closest to the IC pin it serves.**
  (`REF-BC2596` C2/C4 beside C1/C3.) Status: circuit-level **implemented**
  (buck compose adds `CIN2`/`COUT2`); proximity placement rule **pending**.
- **2.2 Input capacitors are selected by RMS ripple-current rating, not just
  capacitance** — for a buck, roughly half the DC load current. Tantalums
  additionally need surge-current-tested series. (`TI-DS` §9.2.2.2.)
  Status: **pending** (evidence fact `ripple_current_a_rms` + selection check).
- **2.3 Output capacitor ESR, not capacitance alone, governs output ripple
  and loop stability.** Capacitance formulas give a floor; the datasheet ESR
  window is binding. (`TI-DS` design procedure; calculator emits this
  warning.) Status: warning **implemented** (`calculators/electronics.py`);
  ESR evidence check **pending**.
- **2.4 Routed decoupling-loop acceptance must distinguish an advisory target
  from a source-authorized hard limit.** Status: semantic evaluator
  **implemented**. It reuses the exact routed-copper graph and path authorities
  for via count, minimum width, projected loop area, and dedicated-versus-
  daisy-chain topology. A hard result additionally requires revision-identified,
  hash-pinned, locator-verified, applicability-confirmed evidence bound to the
  exact evaluation context; otherwise the result is `UNVERIFIED`. No universal
  numeric default is asserted. Production integration and materially different
  board proof remain **pending**.

## 3. Switching-converter layout (safety-relevant — gates board generation)

Quoting `TI-DS` §9.4.1: "layout is very important … wires indicated by heavy
lines must be wide printed-circuit traces and must be kept as short as
possible. For best results, external components must be placed as close to
the switcher IC as possible using ground plane construction or single point
grounding."

- **3.1 Minimise the high di/dt loop area.** For a buck this loop is
  input cap → VIN pin → switch → catch diode → ground → input cap. Traces in
  it are wide and short. Status: semantic measurement and membership
  **implemented**; production-board integration remains **pending**. The exact
  evaluator replays every routed leg, proves same-component ingress/egress pad
  transitions and typed switching roles, requires complete terminal inventories,
  detects undeclared bypass/parallel nodes, and computes exact projected 2-D
  loop area. Hard limits require revisioned, pinned, verified, applicable
  evidence bound to the topology, graph, paths, membership, threshold, and
  consumer. The older 3x row-ordering weight remains only a placement heuristic,
  and ground-plane/electromagnetic performance is not inferred from area alone.
- **3.2 All power externals (diode, inductor, in/out capacitors) cluster
  tightly around the IC; ground via a plane or a single point.** (`TI-DS`
  §9.4.1.) Status: **implemented** — adjacency via weighted ordering plus a
  full-board B.Cu ground plane (`ground_pour`), zone-filled and DRC-checked
  by KiCad (`--refill-zones`).
- **3.3 Feedback components sit next to the IC, and the feedback trace routes
  away from the inductor.** The FB node is high impedance; coupling from the
  switch node or inductor flux corrupts regulation. (`TI-DS` §9.4.1, §9.1.7.)
  Status: **partially implemented** — topologies name their sensitive nets;
  the router assigns them the deepest lanes and the geometric check enforces
  >= 8 mm clearance from inductor bodies. Component proximity to the IC and
  full keepout routing remain **pending**.
- **3.4 Open-core inductors need a flux keepout** over feedback, IC ground
  path, and output-capacitor wiring; prefer shielded inductors. (`TI-DS`
  §9.4.1.) Status: **pending** (evidence fact: inductor core type).
- **3.5 Thermal copper for power tabs.** A TO-263 tab wants its dissipation
  pour: ~2.5 in² of 1 oz copper single-sided (or 3 in² + 16 in² double-sided)
  per `TI-DS` thermal notes. Status: **partially implemented** — a GND F.Cu
  pour surrounds the tab (`thermal_pour_references`); the pour AREA is not
  yet checked against the datasheet figure.
- **3.6 Net roles drive trace width.** Switching/power nets get wide traces;
  width follows current, not aesthetics. (`TI-DS` §9.4.1; archived board
  builder.) Status: **implemented** — topology names its power nets and the
  router uses 0.8 mm tracks / 0.8-0.4 vias for them, 0.3 mm for signals.

## 4. Placement logic

- **4.1 Physical order follows the signal chain**, minimising total copper
  span — not reference-designator order. (`SESSION` — visual review caught
  alphabetical placement.) Status: **implemented** (exact net-span
  minimisation for ≤8 parts in `kicad/board.py`).
- **4.2 Feedback/adjustment parts group with their IC** (special case of 3.3
  that applies to any regulator, ADC reference, or bias network). Status:
  **pending**.
- **4.3 Multi-side packages (QFN and friends) fan out per side.** South pins
  spread through nested elbows onto a wider via grid (outermost pin jogs
  shallowest); north pins rise into a mirrored top routing channel; east and
  west pins escape outward into per-pad drop columns; nets spanning both
  channels join through a row-level pad column. Vias never sit closer to a
  neighbouring drop than the clearance rule allows. (`SESSION` — MPU-6050
  slice, five live-DRC iterations.) Status: **implemented**
  (`_side_escapes`/`_route_channel` in `kicad/board.py`).

## 5. Mechanical

- **5.1 Mounting holes at board corners** for enclosure or standoff mounting.
  (`SESSION` — user reference photos; ubiquitous on real modules.) Status:
  **implemented** — four official `MountingHole_3.2mm_M3` footprints at the
  corners of both layouts, embedded with a `board_only` attr so schematic
  parity ignores them; the parts row and board bands reserve hole clearance.
- **5.2 The board outline sits inside the drawing-sheet frame** and wraps the
  design with a small uniform margin. (`SESSION`.) Status: **implemented**.
- **5.3 Holes are physical obstacles even without copper.** Unnamed NPTH
  pads (USB-C shell alignment holes) and slotted shield holes repel copper
  by KiCad's 0.25 mm hole-to-copper rule, 0.05 mm wider than the copper
  clearance; vias owe edges and other holes their OWN radius. (`SESSION` —
  kicad-cli caught six tracks and a via crossing the thermometer's USB-C
  shell holes that the model skipped as "unnamed pads", plus two vias at
  0.6-0.7 mm from the shaped stem edge.) Status: **implemented** — NPTH/
  unnamed drilled pads become net-less `~hole:` obstacles in
  `virtual_drc._collect_items` (radius carries the +0.05 excess) which the
  router inherits as foreign obstacles; via edge margin in
  `astar_router`; fixture tests prove both fire.
- **5.4 A custom pad's copper is its primitives, not its anchor.** KiCad
  custom pads record an anchor `(size w h)` plus primitive polygons; the
  true copper extents come from the primitive bbox. (`SESSION` — the
  SHT31 EP anchors at 1.0x1.0 but spans 1.0x1.7; kicad-cli caught a via
  parked on the unmodelled lobe, shorting /SCL1 to GND.) Status:
  **implemented** (`library._custom_pad_extents`, regression-pinned).
- **5.5 Board-setup DRC constraints ship with the board.** When an official
  footprint legitimately drills below KiCad's 0.3 mm default minimum
  (ESP32-C3-WROOM-02 EP thermal vias: 0.2 mm; typical fab minimum is
  0.15-0.2 mm mechanical), the exported `.kicad_pro` declares
  `min_through_hole_diameter` so kicad-cli judges against the design's
  real constraint set. Status: **implemented** (`_render_project`).
- **5.7 A board rule is relaxed only by a named rule scoped to one footprint.**
  When an official footprint cannot meet a board minimum inside its own land
  pattern, the project ships a `<project>.kicad_dru` with one KiCad custom rule
  whose condition requires BOTH items to be members of that footprint; foreign
  copper keeps the full board rule. The floor sits just under the measured gap,
  so a library change that shrinks it fails again. One exception exists: the GCT
  USB4105 USB-C receptacle's own GND pads (A1/B12, A12/B1) are 0.1944 mm from
  its own NPTH locating holes, against the 0.25 mm hole clearance; the rule
  allows `hole_clearance` down to 0.19 mm inside that footprint. Source: KiCad
  10.0.6 reports this pair (10.0.3 did not), found on the thermometer and on the
  accepted R005 board; user decision 2026-12-14. Proven with kicad-cli on a copy
  of R005: the four errors clear at 0.19 mm, return at 0.2 mm, and a foreign
  track 0.22 mm from the same hole still fails at 0.25 mm. Every board that
  relies on an exception says so in its board findings and asks for the
  fabricator's acceptance of the gap, which PCBSmith has not verified. Status:
  **implemented** (`kicad/project_rules.py`, written by the five exporters of
  USB4105 boards; `tests/unit/kicad/test_project_rules.py` measures the gap from
  the library file). The thermometer regenerates clean with it. Copies of the
  retained Montenegro, Retro-Pad (R002, R003, 3x3) and AeroSense boards each
  lose exactly these four errors under KiCad 10.0.6; the 2026-12-14 entry in
  `docs/current-state.md` lists what else those boards show.

## 6. Verification ritual (applies to every design)

1. Deterministic calculators run before any file is generated; calculator
   errors block generation. (Roadmap non-negotiable.)
2. KiCad ERC on the schematic; KiCad DRC **with schematic parity** on any
   board.
3. Simulate what can honestly be simulated; name what cannot. A switching
   regulator without a vendor model gets an open-loop averaged power-stage
   check and an explicit "closed loop NOT simulated" finding — never silence.
4. Render previews (3D + 2D review plot + schematic SVG) so both human and
   model eyes review every revision. Some defects only appear visually.
   (`SESSION` — alphabetical ordering, interior connectors.)
5. Each design revision goes to a fresh `outputs/<name>-rNNN` directory;
   failed revisions are kept for comparison.
6. A DRC/ERC pass is EDA validation, not proof of electrical correctness.
   Boards ship from this tool marked `needs_human_review` until a human
   signs off. (Project reset lesson, 2026-05-18.)

## 7. Electrical composition rules

- **7.1 Series LED strings chain anode-to-cathode from supply to ground.**
  A reversed LED blocks the whole string while ERC, DRC, and parity all pass;
  only the pin-level netlist reveals it. (`SESSION` — LED text-matrix slice;
  symbol rotation determines which pin faces the supply.) Status:
  **implemented** (`series_led_polarity` check in `design_checks.py`, keyed on
  the topology's declared strings).
- **7.2 Every schematic net carries an explicit label.** `kicad-cli` (10.0.3)
  silently drops UNLABELLED nets from both ERC connectivity and the exported
  netlist — wires between rotated symbol pins reported "dangling" and their
  nets vanished until a label was attached. Named nets also make board review
  plots readable. (`SESSION` — discovered by probe bisection on the LED
  text-matrix schematic.) Status: **implemented** in both generators (all
  divider/buck nets were already labelled; LED-art series nets are labelled
  `S<string>_<link>`).

## 8. Silkscreen and assembly marks

Source `KICAD-LIB`: the official KiCad footprint library installed at
`C:\Program Files\KiCad\10.0\share\kicad\footprints` — the reference
implementation of polarity silkscreen (KiCad Library Conventions, klc
rules F4/F5: polarized parts must show polarity; pin 1 must be identifiable).

- **7.3 Every pin of a multi-pin part is on a net or on a REVIEWED
  no-connect list.** A pin the schematic silently forgets is invisible to
  both ERC (no wire, no complaint on a passive-pin symbol) and DRC (no
  net, no ratsnest, no unconnected item) - the failure mode is a dead or
  misbehaving IC on a "clean" board. The check compares the FOOTPRINT's
  named pads against the netlist for every 3+ pin part; whitelists must
  cite the datasheet (RESV / unused pins). (`SESSION` 2026-07-06 buck
  review scare.) Status: **implemented** (`ic_pin_connectivity`, always
  on; clover and MPU authorities carry their reviewed NC lists).

- **7.4 IC connectivity follows the part's component card.** The card
  (`ai_assets/components/<mpn>.json`) is the machine-checkable datasheet
  contract: required pins must be on a net, must_tie pins on the mapped
  net class (LM2596 ~ON/OFF -> GND, MPU CLKIN/FSYNC -> GND), reserved
  pins on none. Cards are censused against the official symbol and
  footprint at creation; drafts from `onboard-component` stay untrusted
  until reviewed. (`SESSION` 2026-07-06, plan Track 6.) Status:
  **implemented** (`component_card_contract` check; cards feed 7.3's
  no-connect whitelist; buck/MPU/clover/detector authorities declare
  their cards).

- **7.5 The datasheet's mandatory support parts must exist in the
  composition.** A regulator without its catch diode passes every
  connectivity check and still burns; the card's `required_support`
  entries (with explicit composition-role aliases) are validated against
  the circuit's roles. (`SESSION` 2026-07-06, Track 6.) Status:
  **implemented** (`support_findings`, run wherever cards are declared).

- **7.6 External oscillator zones require explicit, source-bound keepout and
  support requirements.** Status: semantic evaluator **implemented** for exact
  supplied geometry. Hard intrusion, forbidden-net-class, reference-ground,
  stitch-via, I/O-separation, and qualified capacitance checks require
  revision-identified, pinned, verified, applicable evidence bound to the exact
  board snapshots, zone, component/net scope, exemptions, thresholds, claim,
  and intended consumer. Intrusion zones may be explicitly advisory. Automatic
  whole-board physical-object extraction is still **pending**, so the evaluator
  does not claim complete-board clearance from a supplied subset.

- **7.7 Return-path acceptance requires known stack-up/reference authority.**
  Status: semantic evaluator **implemented** for exact two-layer contexts.
  Exact reference-fill containment, sourced hard thresholds, and layer-
  transition stitch acceptance require a board-snapshot-bound stack-up with
  verified copper order, adjacent signal/reference pairs, named reference nets,
  and revisioned pinned applicable evidence. Unknown stack-up is explicit and
  can produce advisory guidance only. This rule does not infer dielectric or
  material properties, impedance, plane quality, multilayer coupling, or SI
  signoff; those remain separate analysis authorities.

Rules 7.8-7.12 were promoted by the user on 2026-12-14 from the verified video
corpus (`VIDEO-2026-12-13`: `docs/reference/videos/corpus-2026-12-13/`, each
quote checked against its Whisper transcript). They read only the pin-level
netlist (symbol pin names and KiCad electrical types, values, populated flag),
so they run on every native project before any file is written: a blocker stops
preparation, and every finding is saved to `netlist-rules.json`. Status for all
five: **implemented** (`netlist_rules.py`, called from `prepare_native_project`;
`tests/unit/test_netlist_rules.py` proves each fires). On introduction they
found nothing in the 70 distinct retained specifications or in the accepted
thermometer netlist, which has the USB-C and I2C circuits they target.

- **7.8 A USB-C sink identifies itself on both CC lines.** Each of CC1 and CC2
  has its own 5.1 kΩ Rd to GND (blocker if missing, tied together or
  unconnected; warning outside ±10 % or with extra resistors), and the
  receptacle's two D+ pins share a net, as do its two D- pins (blocker), or
  one plug orientation loses data. Lines owned by a CC/PD controller or an Rp
  pull-up are not judged. Never infer the available current from Rd: the
  source's Rp sets it. (`VIDEO-2026-12-13`: Phil's Lab #90 [10:45]-[11:39],
  #104 [3:56], #127 [91:14]-[91:43].)
- **7.9 Every I2C line has a fitted pull-up to a rail, inside the bus limits.**
  Lines are found by net name (SDA/SCL, I2C1_SDA) or by a device pin named
  exactly SDA/SCL. No fitted pull-up is a blocker (a warning when the net
  leaves through a connector, where an off-board pull-up must be declared).
  The pull-up must not ask a device to sink more than 3 mA at V_OL 0.4 V, and
  must not exceed 1.18 · 1000 ns / C_b (Standard mode) for an ESTIMATED C_b
  of 10 pF per device pin plus 10 pF wiring; both are warnings. (NXP UM10204;
  `VIDEO-2026-12-13`: Phil's Lab #132 [13:19]-[17:25], "Always Using 10K I2C
  Pull-ups" [0:35].)
- **7.10 An open-drain output net has something that pulls it high.** A net
  whose only drivers are `open_collector` pins needs a pull-up to a rail, a
  load (LED, coil) or another driver. Blocker when nothing could pull it up;
  warning when a bidirectional pin could hold an internal pull-up the netlist
  cannot show, or the net leaves the board. (`VIDEO-2026-12-13`: "How to Draw
  Schematic, Part 2" [21:02]-[21:33]; EasyEDA USB-C PSU [42:10].)
- **7.11 A passive crystal has matched load capacitors to GND, grounded case
  pins and no probe stubs.** Warnings for no load caps (correct only with
  internal load capacitance, which must then be declared), a cap on one side
  only, totals differing by more than 5 %, a test point on a crystal net, or a
  case pin on a non-ground net; an unconnected case pin is style. Sizing
  C = 2 (C_L − C_stray) needs the crystal's C_L on a component card and is not
  yet checked. (`VIDEO-2026-12-13`: Phil's Lab #41 [93:27], #65 [29:22]-[29:51],
  #76 [17:03]-[18:52], #165 [52:26].)
- **7.12 Bus roles meet their own kind.** No net joins SDA with SCL, D+ with
  D-, or MOSI with MISO. Roles are read from pin names, including the
  function part of multiplexed MCU names (`PA11/USB_DM` is D-). Blocker when
  each side has a pin with a single bus role; warning when the conflict rests
  only on pins that list several bus roles.

Rules 7.13-7.20 (promoted with the same approval, implemented 2026-12-14 in the
same module and test file) also need voltages and part ratings. **Net voltages**
are nominal: 0 V for ground names; then the specification's declared
`net_voltages`; then the net name (`+5V`, `3V3`, `3.3V`); then carried across
fuses, polyfuses, ferrite beads, jumpers and 0 Ω links. Nothing else is
inferred; a check with an unknown voltage makes no judgement. **Capacitor
ratings and dielectrics** are read from the stated value and MPN text
(`100n 50V`, the X7R inside `CC1206KRX7R9BB104`); findings say they are
declared, not datasheet-verified. **Operating limits** come only from a
component card whose MPN and symbol both match the part. On introduction these
rules also found nothing in the 70 retained specifications, nor in the
thermometer with VBUS 5 V and VCC 3.3 V declared.

- **7.13 A capacitor's rating clears the DC across it, and a polarised one
  faces the right way.** Blocker at or below the DC, or for a polarised
  capacitor whose pin 1 (+) sits on the lower voltage; warning under 1.5x
  (williams-cdc C2), and under 2x for a Class 2 ceramic, which loses most of
  its capacitance under bias (#113 [20:24], #114 [17:39]-[18:04], #152
  [8:56]); style under 2x otherwise.
- **7.14 Frequency- and time-setting capacitors are not Class 2 ceramics.**
  Capacitors in crystal-load position, or whose role says timing, filter,
  low/high-pass, oscillator, audio or coupling, warn when X5R/X7R/Y5V-class
  (#114 [19:00]-[21:54], #152 [6:49], williams-cdc C3).
- **7.15 Every IC supply net, and every regulator output, has a capacitor to
  ground** (warning); fewer capacitors than supply pins on the net is style
  (#81 [8:11], #86 [9:48], 14 Tips [5:40]). The count is checked, never a
  distance: the books rank loop area above distance.
- **7.16 A MOSFET gate driven by an IC pin has a pull resistor** to source,
  ground or a rail on either side of the gate resistor, so the load is defined
  while the IC is in reset (warning; #76 [8:34], #81 [11:50]).
- **7.17 An IC input reached only through capacitors has a DC path** (warning;
  "Day 104" short, #101 [18:26]).
- **7.18 One ground.** An IC whose ground pins (VSS, VSSA, AGND...) sit on
  different nets is a warning; more than one ground net in a design is style,
  until a split is declared (#65 [9:10], #101 [15:02]; Ott MX1).
- **7.19 No signal is pulled or driven above the supply of an input it
  reaches** by more than 0.3 V, or by more than the receiver card's
  `io_over_supply_v` (NE555 and 74HC595: 0 V), unless the card records an
  absolute tolerant-input limit (`io_max_v`); the clamp diode would back-feed its rail
  (warning; "Do you check your schematic" [25:48], #86 [10:12]).
- **7.20 Card limits hold.** A supply pin outside the card's `vcc/vdd/vin`
  minimum or maximum, a regulator input below `vout_v + dropout_v`, or a TVS
  whose net exceeds its `vrwm_v` is a blocker (#75 [5:38], [11:07]; #105).
  A regulator whose input or output capacitance (nominal values, Class 2
  DC-bias loss not counted) is below the card's `cin_min_f` / `cout_min_f`
  is a warning.
- **7.21 A linear regulator's declared load stays inside its card's current
  and junction limits.** With a worst-case load declared for its output net
  (`net_currents` in the specification), output current above `iout_max_a`
  is a blocker; T_J = T_A + (V_in − V_out) · I · θ_JA above `tj_max_c` is a
  blocker, and within 20 °C of it a warning, because θ_JA is the datasheet's
  test-board figure. T_A is the declared `ambient_max_c`, else an ASSUMED
  40 °C that the finding states. (#105 [10:49]-[17:02]; the 7 W short
  `4031030884196089780`.) Status: **implemented** with 7.13-7.20.

- **7.22 A buck stage's inductor and catch diode carry the computed peak.**
  The stage is found by connection, not pin name: a `Regulator_Switching`
  part's pin that shares a net with an inductor (the switch node), the
  inductor's far net (the output), and a diode with K on the switch node and
  A on ground. With V_in, V_out, the card's `fsw_hz` and `vsat_v`, the diode's
  `vf_v` and the inductor's value less its tolerance:
  D = (V_out + V_F)/(V_in − V_sat + V_F), ripple = (V_in − V_sat − V_out)·D/(L·f),
  I_peak = I_out + ripple/2, where I_out is the declared load, else the
  controller's rated output (stated in the finding). Blockers: inductor
  `isat_a` below I_peak; diode `vrrm_v` below V_in; diode `if_avg_a` below
  I_out(1 − D). Warnings: `irms_a` below I_out; diode current below the full
  load (start-up and short circuit); ripple outside 20-40 % of the load.
  An inductor without a card is noted (style). (#113 [13:44]; the 4033...
  short [0:28]-[0:38].)
- **7.23 The card supply currents on a regulated rail fit its regulator.**
  For each regulator with `iout_max_a`, the loads on its output (power_out
  net, or a buck's inductor output) are summed from their cards: `icc_peak_a`
  (a burst the regulator must deliver, such as a radio), else `icc_max_a`,
  else `icc_typ_a` labelled typical. Parts without a current fact are listed
  and make the sum a lower bound. Above the rating is a blocker; within 1.5x
  of it is style (#105 [11:38]: one speaker's margin). A declared load below
  the card sum is a warning. LEDs and resistive loads are not yet counted.

Rules 7.24-7.32 (2026-12-21) come from a fault study: good circuits were broken in one
realistic way at a time and the silent cases became rules
([record](implementation/board-physics-and-fault-study-2026-12-21.md)). All are ENFORCED in
`netlist_topology_rules.py`, in the same native path and coverage report as 7.8-7.23.
Rule 7.4 (card pin table) now also runs there for every part with a reviewed card.

- **7.24 Supply and ground pins are on supply and ground.** A supply pin on ground, a
  ground pin on a supply, or an open one is a blocker; one open pin of several, or a
  ground pin on an unrecognised net, is a warning.
- **7.25 Every IC input has a level.** An open input, one that nothing drives, or one
  whose resistors lead only to capacitors is a warning. A control pin (reset, enable,
  output enable) fed only by a connector or switch is a warning; a data pin is style. A
  card that lists the pin as optional silences it.
- **7.26 No two sources share a net.** Joined outputs, joined regulators, an output or
  regulator tied to a supply or ground, a link between two different supplies, a linear
  regulator that would have to raise its input, or a fixed regulator on a rail of another
  voltage: blockers. Tri-state outputs count when always enabled or on one enable net.
  An active-low reset on ground or output enable on a supply is a warning.
- **7.27 DC currents fit the parts.** A resistor/diode/switch network is solved for each
  logic state. LED above 30 mA (or its card) warns, with no limit blocks, backwards blocks;
  a diode or clamp shorting a supply, or a surge clamp below its rail, blocks; a resistor
  above its package's usual rating warns, above twice blocks; a logic pin above 40 mA or
  driving a coil warns. Assumed: LED 1.8 V, diode 0.6 V, usual ratings by package size.
- **7.28 Switched coils have a clamp.** Relay, motor, or a connector whose role names a
  coil, switched by a transistor without a diode; a transistor array with its COM pin open;
  a buck whose single switch (card `vsat_v`) has no catch diode, or has it reversed.
- **7.29 Transistors are the right way round.** Exchanged drain/source or
  collector/emitter, open pins, a bipolar base driven without a resistor, a
  reverse-polarity MOSFET facing the wrong way, a level shifter with its source or gate on
  the high side.
- **7.30 The feedback divider gives the declared rail.** Over 5 % off warns, over 10 %
  blocks. Needs `vref_v` on the card; without it only an impossible reference is reported.
- **7.31 A UART transmitter faces a receiver.** Two driving TX pins and no RX warn.
- **7.32 Parts with + and - pins are not backwards** (battery, buzzer).

Rules 7.33-7.37 (2026-12-21) come from a [discussion with three other
reviewers](reference/tacit-knowledge/panel-discussion-2026-12-21.md), who also named the
correct circuits that must stay silent; those are tests. ENFORCED in
`netlist_practice_rules.py`, same path and coverage report. The figures are recalled, not
sourced, so only 7.37 blocks.

- **7.33 An output reaches the input's HIGH level.** A push-pull output on a lower supply into
  a 74HC, 74AHC, 74AC, CD4000 or WS2812 input below 0.7 x its supply warns. A card may state
  `input_high_min_v`. HCT, AHCT and LVC are not judged.
- **7.34 Equal I2C devices on one bus have different address straps** (warning). Different chip
  selects (SPI use) and ST time-of-flight sensors with separate shutdown pins are accepted.
  Different parts with the same address are not detected: cards hold no address yet.
- **7.35 No large capacitor directly on an op-amp output.** 1 nF on a follower warns, 10 nF
  elsewhere is style; card `cload_max_f` replaces both.
- **7.36 Hot-plug ringing** (style). A connector net of 9 V or more with mostly ceramic
  capacitance, no damping and no clamp, feeding a part rated below twice the supply.
- **7.37 Nothing feeds USB VBUS backwards.** A regulator output, barrel jack or connector
  declared as supply input on a sink port's VBUS blocks. More than 22 uF on VBUS is style.

**What the real-mistakes test (record kept locally) changed (2026-12-22).** Frozen, these rules caught 4 of
68 documented mistakes on other people's boards, and 95 of their 106 circuit blockers there were
false. The corrections, each with its correct circuit as a test:

- 7.8, 7.9, 7.10 see through bridged jumpers, 0 Ω links and series resistors. 7.9 knows the
  pull-ups inside TXS/NTS010x translators and leaves SPI displays (a D/C pin) alone. 7.10 knows
  the STM32 NRST pull-up and resistor ladders.
- 7.12 reads UD+/UD-/UDP/UDM, and accepts a USB switch whose pair is crossed on every side.
- 7.13 accepts a reservoir capacitor on a negative charge-pump pin; 7.17 skips pins that are
  meant for a capacitor.
- 7.18 also warns when a ground-named net (MIC_GND) never meets the ground, unless the design
  has an isolator or transformer.
- 7.19 also computes the voltage of a resistor divider, with USB VBUS as 5 V when no CC/PD
  controller could negotiate more. It ignores SDA/SCL, parts above 6 V and current shunts.
- 7.24 knows more ground pin names and judges protection arrays. An open supply pin beside a fed
  one warns, or is silent when marked no-connect; a spare supply input on ground warns.
- 7.25 warns about transceiver inputs that get a level only from a plug, follows the direction
  pin, and gives one remark per part and cable. No-connect marks silence data inputs, not
  control pins.
- 7.26 follows bus-buffer direction. Three-state pins with unknown enables are no conflict.
- 7.27 does not treat a converter's switch as a DC path, nor a series resistor of up to 1 kΩ
  between two chips as a load, unless two plain outputs fight through it.
- 7.29 does not count diodes as gate drivers, and works out which side of a level shifter is high
  from the parts on it.
- 7.30 blocks a fixed-voltage order number (`XL1509-5.0`) with a feedback divider.

**What the second blind test (record kept locally) changed (2026-12-22).** 77 of
its 97 circuit blockers were false. Each correction is tested with the correct circuit and the
fault beside it in `tests/unit/test_false_stop_rules.py`; the measured effect is in the
[record](implementation/false-stops-2026-12-22.md).

- 7.8 accepts Rd made of two resistors with a tap, and D+/D- of the two plug sides on two ports.
- 7.9 leaves a part alone whose chip select is driven (it is on SPI), unless it has separate SPI
  pins, and a bus name on one spare pin.
- 7.10 finds a pull-up behind a diode. 7.24 knows `VSS(A)`, and exposed pads named as supplies.
- 7.15-7.17 know bootstrap pins, gate drivers and 74xx outputs, and inputs that bias themselves.
- 7.18 accepts two grounds on an isolator.
- 7.24 only warns when a plug's supply pin (USB excepted) is on another net, because the pin name
  may belong to another plug. A module that feeds the board needs no supply of its own.
- 7.25 accepts a slot contact that the symbol declares as an output.
- 7.26 accepts serial data outputs with a separate select each, and a power switch feeding a rail
  nobody else feeds. Fault and power-good pins with a pull-up, drawn push-pull, are a style remark.
- 7.27 follows an LED's return path through a switch, jumper or plug, treats the split outputs of one
  driver as one signal, and gives a line between two supplies the lower level.
- 7.32 does not judge resistors.
- The reader of foreign designs leaves out parts marked `exclude_from_board` or valued open/DNP, and
  recognises connectors by symbol name.

On 40 fresh boards those corrections removed 2 of 43 false blockers. A second round corrected how the
reader understands values and passive parts, net ties and diode-fed pull-ups (7.9, 7.10), a regulator's
two output pads and the voltage in its value (7.26), HCT parts drawn with an HC symbol (7.33), and made
resistor heat that depends on one chip output a warning (7.27). Its effect on unseen boards is unmeasured.

**Chips that can never switch on (7.26, extended).** An enable marked active low that is tied to a supply,
directly or only through its own pull-up, warns; so does an active-low reset or shutdown held at ground.
All usual markings count (`~{OE}`, `/OE`, `OE#`, `nOE`, `OE_N`), channel numbers too. Silent for an unused
chip or half, and for an ideal diode whose `~{CE}` is on its own output. An unmarked `EN` on ground is not
reported: on 133 boards that occurred on four chips (XL1509 twice, BQ25060, STWD100), all of which are
switched on by a low level.

**Other people's boards:** in `tools/external_review.py` only 7.29 blocks; every other circuit rule says
"please check", because 215 of 251 blockers on such boards were false. Our own designs keep the
severities given in this section.

Rules 7.38-7.43 (2026-12-22) compare the circuit with [component
cards](implementation/component-cards-2026-12-22.md). A part is recognised by order number or value
and package, whatever symbol is drawn. ENFORCED in `netlist_card_rules.py`; a part without a card
is not judged.

- **7.38 The symbol's pins are the real part's pins.** Two or more functions on the wrong pin of a
  known package block, otherwise a warning. TL431 and TL432/LMV431 are mirrored in SOT-23.
- **7.39 The ordered package fits the footprint** (blocker): a full order number, or the size code in
  a resistor or capacitor number.
- **7.40 Connections the datasheet demands are there**: capacitors and resistors with their value,
  boot pins at the level for a normal start and not decided by another chip's output, pins the module
  uses itself (per order code, such as GPIO35-37 with Octal PSRAM), pins that must toggle, pins that must be joined, the
  order of two supplies. The card sets the severity.
- **7.41 Amplifier and comparator inputs stay below the highest usable input voltage.**
- **7.42 The gate voltage suits the MOSFET**: above the threshold and the lowest drive with a stated
  on-resistance, below the maximum, and able to switch a high-side P-channel off.
- **7.43 Fixed SPI data pins meet the right pins of the other chip** (warning): both data lines of a
  hardware SPI port crossed at a part with a chip select. Only a warning, because software can drive
  the pins without the SPI hardware. So far only the RP2040 card lists its ports.

7.19 and 7.20 use the limits of a single pin where the card has them. 7.30 uses the formula of
LM317 and 1117 types, whose reference sits between output and adjust pin.

Not covered, because the specification does not hold the fact: supply and ground swapped at
an unlabelled connector, wrong filter/timing values, exchanged functional signals, missing
fuse, anything about a part without a card.

Cards written for these rules on 2026-12-14, each validated against its
official KiCad symbol and footprint, datasheet sha256-pinned in
`ai_assets/datasheets/`, every limit with a page locator:
`AP2112K-3.3TRG1` (Diodes DS39724), `AMS1117-3.3` (AMS), `USBLC6-2SC6`
(ST DS4260) and `ABM8-16.000MHZ-B2-T` (Abracon; crystal pinout read from the
drawing, generic 3225 footprint shown to cover the datasheet land). The crystal
card's `load_capacitance_f` also drives 7.11: its load capacitors must fall in
C = 2 (C_L − C_stray) for C_stray 1-5 pF. (`VIDEO-2026-12-13`: "Do you check your schematic"
  [10:50]-[11:26], [36:17]-[38:02].)

- **8.1 Polarized two-terminal parts mark polarity on silkscreen.** Diodes
  and LEDs get a CATHODE BAR (a silk line beside the cathode terminal —
  `KICAD-LIB` `LED_0603_1608Metric` closes its silk outline with a bar at the
  cathode pad); polarized capacitors get a "+" cross beside the positive pad
  (`KICAD-LIB` `CP_Elec_8x10` draws a 1 mm cross plus a chamfered body
  corner). Status: **implemented** — `FootprintSpec.silk_marks` renders the
  bar/cross into both the board file and the review plot.
- **8.2 Off-board power connectors are labelled "+" and "-" on silkscreen**
  so the user knows the wiring polarity without the schematic. (`SESSION` —
  user request on the LED matrix; `REF-BC2596` labels its corner pads.)
  PCBSmith topologies always put the positive rail on connector pin 1.
  Status: **implemented** (pin-header spec carries the marks; text
  counter-rotates so it stays upright on rotated connectors).
- **8.3 Power connectors sit edge-parallel: pins stack along the board
  edge.** (`SESSION` — user's hand edit of the LED matrix moved P1 to
  vertical on the left edge, `(at 22 40 -90)`.) Status: **implemented** in
  the art-grid layout (rotation 270, "+" pin up); the row-channel layout
  still places headers edge-perpendicular pending escape routing.
- **8.4 Pin-numbering conventions follow the selected KiCad parts.** Official
  diode/LED pin and pad 1 are the cathode; polarized-capacitor pin and pad 1
  are positive. PCBSmith now follows those mappings. The earlier deviation
  was corrected by the 2026-07-05 official-footprint migration. Status:
  **implemented**; replacements still require explicit pin-to-pad review.

## 9. Sensing structures made of copper

- **5.6 Board outlines must be simple closed polygons.** A
  self-intersecting Edge.Cuts polygon poisons every downstream check (a
  single mirrored arc constant once produced 90+ violations on the pear
  board). (`SESSION`.) Status: **implemented** (`outline_is_simple` runs
  on every shaped layout; blocker).

- **7.6 Power-net trace widths must carry their load current.** The implemented
  equation is legacy_ipc_2221a_external_fit, not IPC-2221B or IPC-2152.
  Status: **implemented with a legacy model**; disclose copper,
  layer/environment and temperature-rise assumptions. Unknown or near-limit
  cases remain needs-review.

- **9.1 No copper pour or plane under a sensing coil.** A plane under a
  planar inductor forms a shorted turn: eddy currents cancel flux, drop the
  inductance, and destroy the Q. Only thin, radial-ish signal traces may
  cross beneath a coil, and as few as possible (the metal detector carries
  exactly one: the spiral's centre return). (`SESSION` metal-detector
  slice + standard planar-magnetics practice.) Status: **implemented and
  machine-enforced** (`copper_keepout` check; the detector authority
  declares the coil disc with the coil net allow-listed).
- **9.2 Copper-only components are represented by net ties.** A structure
  that exists only as traces (spiral inductor, capacitive pad, antenna)
  still joins two nets in the schematic. The board uses an official KiCad
  `NetTie-2` footprint at the joining point so DRC accepts the junction and
  parity sees the symbol; the trace structure itself carries ONE net. The
  net-tie footprint is BOM-excluded, so the schematic symbol must set
  `in_bom no` to keep parity clean. (`KICAD-LIB` NetTie library +
  `SESSION`.) Status: **implemented** (metal detector coil terminal L1);
  the BOM-flag parity is machine-enforced by kicad-cli schematic parity
  (it failed live before the symbol flag matched), and the pad-group
  embedding is pinned by a convention probe test.
- **9.3 Exposed-copper regions are soldermask-opening graphics.** A filled
  polygon on `F.Mask` opens the mask over the region (the mask layer is
  negative). Exposed traces get surface-finished by the fab; specify ENIG
  when durability matters, and keep silkscreen out of the opening.
  (`SESSION`.) Status: **implemented** (detector coil disc).
- **9.4 Planar spiral inductance is calculated, not guessed.** Use the
  Mohan et al. (1999) current-sheet approximation
  (`solve_pcb_spiral_inductor`), and carry the DC resistance and Q with
  the value; a coil Q below ~10 warrants a warning. Status:
  **implemented** (calculator with references).

## 10. Galvanic isolation (mains-fed designs)

- **10.1 A declared barrier line is placement discipline, not safety
  approval.** The legacy `isolation_barrier` tuple identifies a divider,
  left/right net groups, and exempt straddle parts. Its machine check now
  reports side crossings as geometry-review warnings only. The tuple's old
  gap field is retained for compatibility but is not evaluated: Euclidean
  copper distance is air distance, never creepage. A fully `qualified`
  `PcbRuleProfile.insulation` is the only source allowed to emit or route
  against `insulation_clearance`, and even that check covers reviewed air
  clearance only. Creepage remains unimplemented until explicit surface-path
  geometry exists. The flyback's 6.4 mm value is retained separately as an
  ordinary project copper-spacing target under 10.4; it is not evidence of
  IEC or end-product safety compliance. Status: **geometry review implemented;
  safety qualification gated by profile**.
- **10.2 The barrier is visible on the board.** The isolation boundary
  is drawn as a dashed silkscreen line with HV warnings on the primary
  side, interrupted where the straddle parts and labels sit —
  assembly and service people must be able to see the boundary the
  layout enforces. (`SESSION` flyback slice, following published
  offline-converter practice.) Status: **implemented** (flyback silk
  graphics).
- **10.3 Barrier-crossing parts are chosen for the barrier.** Only
  components with an internal isolation rating cross: the transformer
  (triple-insulated or margin-wound secondary), an optocoupler with
  the required CTR and isolation voltage, and a safety-rated (Y1/Y2)
  EMI capacitor. Nominal package pitch is not proof of component clearance
  or creepage; those ratings remain qualification inputs. A safety finding demanding
  certified parts and qualified review rides every mains bundle and
  caps it at needs_human_review. (`SESSION` flyback slice; TI SLUSC05
  application section.) Status: **implemented** (composition emits
  SAFETY_FINDING + TRANSFORMER_SPEC_FINDING; support parts carry
  datasheet evidence).
- **10.4 Ordinary project net groups may keep a declared copper distance.**
  `net_group_clearance` takes (label, nets_a, nets_b, gap, exempt refs) and
  enforces Euclidean pairwise copper spacing for routing/manufacturing goals.
  It is deliberately classified as ordinary project geometry, even when a
  conservative value was chosen for a mains prototype. It never emits
  `insulation_clearance` and cannot establish creepage. Status: **implemented
  and machine-enforced** (flyback project targets: primary-secondary 6.4 mm,
  earth-primary 3.0 mm with CY2/CY3 exempt, earth-secondary 6.4 mm).

## 11. Trace craft (routing shape discipline)

Origin: user directive 2026-07-10 after reviewing the servo555 tester
against an earlier hand-drawn 555 PWM dimmer board ("fix the traces
logic and routing... research online the best practices... make it
another check"). Researched sources: Altium "PCB Routing Angle Myths"
(45 vs 90 signal-integrity claims are largely myth; the real reasons
are fabrication and craft), Weller PCB trace-corner design guide
(sub-90-degree interior corners are acid-trap culprits and belong in
DRC), EBest/RayMing angle-rule surveys, Autodesk EAGLE routing tips,
Proto-Electronics/Rowsum routing guides (pad entries, stubs), PCBway
routing rules (loops, self-intersections), and the grid-router
literature (Theta*/SOCS string-pulling: post-smoothing is the
documented cleanup for fixed-grid search artifacts; Altium Situs docs:
"fixed-grid routers... must run special post-processing routines to
convert right-angle corners to diagonals").

- **11.1 Corner enforcement requires declared applicability.** Right angles
  are not a general SI/EMI defect. H/V/45 may remain house craft; a selected
  fabricator or declared HV policy may impose a scoped rule. Status:
  `trace_corner_angle` is implemented and now defaults to `off`. A topology or
  selected profile must explicitly request `advisory` or `blocker`; global
  blocker behavior was removed by the 2026-07-20 stewardship audit.
- **11.2 No redundant same-net copper.** No track may lie entirely
  inside the union of its net's other copper: covered tracks are
  routing debris that reads as spaghetti and hides the real topology
  from reviewers. The A* router prunes them at emit time (area
  containment => removing the track leaves the copper point-set,
  connectivity, and clearance exactly unchanged); the
  `redundant_copper` design check (blocker) keeps every pipeline
  honest. Status: **implemented and machine-enforced**.
- **11.3 Grid routes are post-smoothed before they become copper.**
  Fixed-grid A* output wanders around inflated obstacles and cannot
  fix a detour after passing it; every same-layer run is re-tightened
  by greedy string-pulling constrained to H/V/45 connectors whose
  every cell is verified against the SAME obstacle sets the search
  used (legal by construction). This is the standard post-processing
  step for fixed-grid routers. Combined with the tree-completeness
  fix (a connected pad's own copper joins the routing tree, so later
  legs branch instead of laying parallel copper - the defect that put
  redundant copper in 44% of the servo board's segments), it produces
  the long-run/45-corner look of hand routing. Status: **implemented**
  (`GridRouter._smooth`; scorecard counts vias and track length, and
  the servo board went from 118 segments / 4 vias to ~110 / 1).
- **11.4 The routing emit pipeline is: route -> smooth -> merge
  collinear -> prune covered -> checks.** Order matters: smoothing
  operates on grid nodes (legality is cell-based), merging unifies
  collinear runs without moving copper, pruning only ever deletes
  fully-contained copper, and rules 11.1/11.2 then hold on the output
  by construction while remaining independent checks for every other
  pipeline (hand routes, channel router). Status: **implemented**
  (astar_router.route()).
- **11.5 Sculpted copper is exempt by declaration, never silently.**
  Copper whose shape IS the design - sensing coils (section 9),
  traces-as-art (clover brief) - is not routing and does not answer to
  11.1/11.2. The exemption is a visible spec field
  (`trace_craft_exempt_nets`) on the topology's DesignChecksSpec, so a
  reviewer sees exactly which nets bypass the craft rules and why
  (clover: all seven art nets; detector: the /COL tank spiral). Found
  live: the first golden run with rule 11 armed correctly flagged the
  spiral feed's 42-degree corner and a clover bezier sliver - real
  geometry, deliberate shapes. Status: **implemented** (spec field +
  exemption fixture test).

## 12. Schematic and review-preparation conventions

Origin: user-supplied review-preparation excerpt, 2026-07-24. These are
practitioner conventions divided by consequence and applicability; they are
not a single universal blocker checklist. The full classification and
implementation plan are in
`docs/pinscope-method-audit-and-review-convention-integration-2026-07-24.md`.

- **12.1 Release artifacts identify themselves.** Schematic and PCB review
  packages carry project/board name, revision, and date/year. Public artifacts
  apply the declared authorship/privacy policy. Status: **scheduled as a
  Phase 17 release obligation**.
- **12.2 Human-readable schematics have collision-free presentation.** Text,
  wires, and symbols do not overlap or run through one another. Values,
  connector identity/purpose, active-part identity, clock frequency, LED
  color, switch function, and heatsink relationship are shown when applicable.
  Status: **partly represented by reader-schematic placement; typed visual
  execution remains scheduled**.
- **12.3 Conventional orientation is presentation authority.** Positive rails
  above, ground below, pull-ups above, pull-downs below, functional symbols,
  and left-to-right signal flow improve comprehension. They are review/style
  findings unless a concrete functional or safety consequence exists. Status:
  **scheduled as presentation obligations**.
- **12.4 Reference numbering is context-dependent.** Compact new single-sheet
  designs prefer conventional prefixes and contiguous numbering. Existing
  product revisions and multi-sheet schemes may preserve gaps or page bands
  for ECO/service continuity. Status: **advisory; never an unconditional
  renumbering command**.
- **12.5 Board markings support assembly and service.** Applicable parts carry
  visible pin-1, polarity, orientation, connector voltage/polarity, function,
  and accessible reference markings. Missing assembly-critical polarity may
  block release; optional descriptive text remains review/style. Status:
  **partly implemented in design checks; complete applicability/execution
  closure remains Phase 17**.
- **12.6 Mechanical retention is declared, not assumed.** Mounting holes are
  reviewed early when the product needs them, but dongles, modules, edge
  clamps, enclosures, and other retention strategies may make holes
  inapplicable. Status: **applicability-dependent**.
- **12.7 Current and sensitive-region rules require real context.** Wider
  copper, ground fills, and restrictions under clocks, crystals, antenna/RF,
  high-current, and sensitive circuits require declared net/region semantics,
  stack-up, current/return, and exact geometry. Status: **split across existing
  Phase 14/15 authorities and Phase 18 current-path closure**.
- **12.8 Isolation is a claim with domain evidence.** An optoisolator does not
  establish galvanic isolation when both sides share the same ground or power
  domain. Relay coil/contact isolation and application safety remain distinct
  questions. Status: **conditional electrical rule; exact isolation authority
  remains governed by section 10**.

## 13. Multilayer build-up and reference planes

Origin: four-layer work started 2026-10-10; section added 2026-11-13. Sources:
`HSDD` Johnson & Graham section 5.8 (PDF p219-222, distilled as HSDD-S1);
`COOMBS` Printed Circuits Handbook 33.3.1.2 (distilled 5.1) and chapter 22
(distilled 6.1); `IPC-2221B` section 6.2 and Tables 10-1/10-2; `TI-SCAA082A`
High-Speed Layout Guidelines; the reconciled
`docs/reference/current-materials-knowledge-base-2026-07-14.md`. Rules 13.1-13.6
are enforced by `_check_layer_stack` in `design_checks.py` from the profile's
declared `layer_stack`; each has a deliberate-violation test in
`tests/unit/kicad/test_multilayer_design_checks.py`.

- **13.1 A multilayer board declares its build-up.** A profile with more than
  two copper layers must state every copper layer (thickness, role, plane net)
  and every dielectric (core/prepreg, thickness). The declaration is the
  design's request, not a fabricator confirmation. Status: **check** -
  an undeclared stack is a warning naming exactly what was left unchecked.
- **13.2 Balanced construction.** Dielectric type and thickness mirror about
  the centre plane; copper weights mirror by construction (one outer and one
  inner thickness in the profile). WHY: an unbalanced laminate bows and twists
  in lamination and again in reflow (HSDD-S1). Status: **check, blocker**
  (5 percent tolerance for rounding in published stack tables).
- **13.3 The build-up closes on the finished thickness.** Copper plus
  dielectric totals within 10 percent of `board_thickness_mm` (solder mask
  excluded). WHY: aspect ratio, connector/edge fit and any later impedance
  work all inherit this number. Status: **check, blocker**.
- **13.4 Every routing layer faces a plane.** Each signal or mixed layer needs
  a physically adjacent plane layer; four layers are signal / plane / plane /
  signal. WHY: return current flows in the nearest plane directly under the
  trace; without one the loop is undefined (HSDD-S1, TI-SCAA082A 1.2).
  Status: **check, blocker**.
- **13.5 Couple across the thin dielectric.** A routing layer must not see its
  only reference across the thickest dielectric (the core) when a thinner one
  exists. WHY: loop inductance and crosstalk grow with trace-to-plane height.
  Status: **check, warning**.
- **13.6 A reserved plane layer carries no foreign tracks.** A track on a
  plane layer cuts a slot and breaks the return path of every signal crossing
  it. Declare the layer `mixed` to route on it deliberately. Status:
  **check, blocker**. The complementary post-fill proof - no trace over a
  void in the actual filled copper - is `native_reference_continuity`.
- **13.7 Plated-hole aspect ratio is a declared process limit.** Board
  thickness over finished plated-hole diameter must not exceed the profile's
  `maximum_plated_hole_aspect_ratio`. WHY: plating throwing power is about
  100 percent at 3:1 and one third at 15:1 (COOMBS 33.3.1.2). The familiar
  8:1/10:1 figures are process warnings, not universal limits, so no default
  is assumed. Status: **check, blocker when declared**
  (`fab.plated_hole_aspect_ratio`).
- **13.8 Inner tracks are rated on their own foil.** Rule 5.3 evaluates each
  layer with that layer's copper thickness; the limiting segment is the one
  with the lowest capacity, not the narrowest. An inner current path with no
  declared inner copper thickness is a blocker. The legacy "internal = half
  the external current" derating is deliberately **not** applied: COOMBS
  chapter 22 and Brooks/Adam record it as unmeasured. Status: **check**; the
  model remains the labeled legacy IPC-2221A external fit.
- **13.9 Layer changes carry their return.** A signal via between layers with
  different reference planes needs a same-net stitching via nearby that
  actually connects both reference regions. Never stitch different nets
  together. Status: **check** (`native_reference_continuity`, native filled
  copper; wrong-net, disconnected and distant stitches fail).
- **13.10 Planes are real copper, not a net name.** Every filled region must
  reach its declared source pad through actual same-net contacts; floating
  islands fail; thermal spokes must survive. Status: **check**
  (`final_fill_connectivity`, `final_fill_thermal`, whole-board fill gate).
- **13.11 Close perforation rows slot the plane.** Antipads of plated holes
  closer than hole + 2 x clearance + minimum copper width merge into one slot
  (pin headers, via fences). Status: **partly checked** - caught after fill
  when a trace crosses the resulting void; a placement-time prediction is
  still pending.
- **13.12 Decoupling on a plane board.** Each supply pin's capacitor connects
  to the planes through its own vias placed at the pads, not through a shared
  via or a long neck; the mounted loop, not the capacitor's distance alone,
  sets the inductance. Status: **partly checked** (`production_decoupling`
  measures traced loops; plane-only returns stay unverified by design).
- **13.13 Copper balance per layer pair.** Mirrored layers should carry
  similar copper area; a nearly empty layer opposite a solid plane warps and
  etches unevenly. Status: **ENFORCED as advice** by 15.6 (style, more than 40
  points of difference).
- **13.14 Interplane capacitance needs thin spacing.** Power/ground planes
  separated by the core contribute negligible high-frequency decoupling; do
  not count them as a bypass element. Status: **documented advisory**.

## 14. Board geometry on the saved board

Promoted by the user on 2026-12-14 from the verified video corpus
(`VIDEO-2026-12-13`). These rules read the SAVED `.kicad_pcb` through one typed
reader (`kicad/saved_board.py`: footprints, pads at absolute positions, vias,
tracks, zones, texts, outline) and run in the publication gate
(`_guarded_readiness_drc`): every finding goes to `board-geometry-rules.json` and
a blocker joins the native-rule worklist, which stops publication. The process
comes from the design spec's profile (`assembly_process`, `silkscreen_process`,
`via_process`); rules for a process the board does not use stay silent. Status for
all: **implemented** (`kicad/board_geometry_rules.py`,
`tests/unit/test_board_geometry_rules.py`). Reader conventions were measured, not
assumed: on two boards with 50+ back-side parts all 1,984 track ends land on
same-net copper, and a KiCad-saved reference board shows footprint zones are
stored in board coordinates.

- **14.1 No open via in an SMD pad.** A via whose hole lies inside a non-thermal
  SMD pad is a blocker on reflow boards (warning otherwise); a via whose ring only
  overlaps the pad edge is a warning on reflow boards (style otherwise). Exposed
  pads (large, heatsink-flagged, or sharing a pin number such as a SOT-223 tab),
  pads without solder paste (test points, net ties) and vias set to filling and
  capping are exempt. (#70 [13:44], #128 [99:17], #166 [81:37]; coombs-pch 3.4.)
- **14.2 Exposed-pad vias are small.** On reflow boards, holes inside an exposed
  pad above 0.30 mm finished drill warn; 0.25-0.30 mm is style (0.25 target).
  (#128 [105:13], #93 [16:38], #144 [22:08].) Paste-window overlap is not yet
  measured.
- **14.3 A ground pad has a ground via nearby** when a ground plane exists on
  another layer and the pad is not already in its own layer's ground pour:
  style beyond 1.5 mm (one speaker's "very close", a parameter). Off for
  rivet/wire via processes. (#166 [81:10], #60 [21:34].)
- **14.4 Fiducials.** A side with fitted SMD parts carries three fiducials:
  warning for `reflow`, style for `mixed_hand_and_reflow` (often hand-placed).
  The profile has no placement-method field yet. (#128 [93:39], #165 [112:15].)
- **14.5 Silk text reads in at most two directions** 90 degrees apart (angles
  modulo 180, since KiCad keeps text upright); style, printed silk only.
- **14.6 The board names its revision** in board-level silk or copper text
  (Rev A, Rev.B, REV1, r001, v1.2 or a date; designators such as R1 and words
  such as REVIEW do not count); style, printed silk only.
- **14.7 Soldered THT pads join pours with thermal relief**, judged from the pad
  override, else the zone's connect mode; warning when solid. Mounting holes and
  heatsink pads are exempt. (#176 [14:42], EasyEDA PSU [163:04]; ipc-a-610.)
  Power contacts that are solid on purpose still warn: soldering them is harder.
- **14.8 Overlapping zones of different nets have different priorities**, and on
  a filled board every board zone fills to something (warnings). (#176 [11:03].)
- **14.9 A 0402-or-smaller two-pad part does not have exactly one solid pour
  pad** (tombstoning; style, reflow only).
- **14.10 Antenna keepouts** (keepout areas in RF_ or antenna footprints) reach
  the board outline (warning beyond 1 mm; notches count) and contain none of the
  items the keepout forbids: tracks sampled along their length, vias, filled pours,
  strictly inside (abutting is allowed) (blocker). Geometry comes from the module
  footprint, never from the videos.
- **14.11 No other net under a screw head**: copper within the ISO 7045 pan-head
  radius (ASSUMED; M2 4, M2.5 5, M3 6, M4 8, M5 10 mm diameter) plus 0.2 mm of
  a MountingHole_* footprint warns. (14 Tips [25:40], #65 [77:17].)
- **14.12 Two-layer boards keep the layer under a switching regulator ground**:
  a non-ground track crossing its courtyard + 1 mm on the other layer warns
  (#60 [8:30]). Regulators are known from the spec's `Regulator_Switching` parts.
- **14.13 Crystal nets do not branch** away from pads (warning; #41 [93:27],
  #76 [18:23]).
- **14.14 Two-layer bottom ground cuts are reported** (count, total and longest
  length, nets; style metric, no limit; #137 [9:00]).
- **14.15 4+ layer boards remove unused inner pads** (style; #131 [10:58]).
- **14.16 Footprint rule areas are stored in board coordinates.** A footprint
  zone whose stored polygon misses its footprint's courtyard (or pad box) while
  the polygon moved by the footprint pose overlaps it was written with
  footprint-local points: KiCad places it elsewhere and never enforces it.
  Blocker for keepouts, warning for other zones. Found 2026-12-14: PCBSmith's
  footprint embedding wrote footprint zones local, so 22 retained boards carried
  unenforced keepouts and their KiCad DRC passed: every thermometer revision and
  the Montenegro display (ESP32 antenna keepouts) and the MPU-6050 and Lucky
  Clover boards (the InvenSense QFN-24 no-copper area under the sensor). On the
  accepted R005 thermometer an EN track on B.Cu clips the real antenna keepout
  corner by about 2.4 mm. The embedding is fixed (`_place_footprint_zone` in
  `kicad/library.py`): kicad-cli DRC on a probe board with a track through the
  ESP32 antenna keepout reports nothing with the old local zone and
  `items_not_allowed` with the fixed one (the old form also tripped
  `lib_footprint_mismatch`). Boards generated before the fix keep the defect
  until regenerated.
- **14.17 No copper inside a footprint's keepout.** A rule area drawn in the
  footprint (ESP32 antenna area, the InvenSense QFN-24 no-copper area) rejects
  tracks and foreign SMD pads on its layers, and vias and through-hole pads on
  any layer. Source: live KiCad DRC, `items_not_allowed`, 2026-12-14: once
  14.16 placed the keepout on the part, the Lucky Clover board failed with
  five back-side ground strap pieces and one ground via under the MPU-6050.
  ENFORCED: virtual DRC `footprint_keepout` (`_check_footprint_keepouts` in
  `kicad/virtual_drc.py`), which fails the board stage before KiCad runs; the
  keepouts come from the library file (`FootprintSpec.keepouts`) and are placed
  with the pad transform, tested against the board file at 16 poses. The grid
  router blocks the same cells for every net (`GridRouter._block_polygon`), so
  `route_board` goes around. Deliberate limits: the owning footprint's pads are
  never reported; copper that enters by less than 0.02 mm is left to KiCad;
  pours are left to KiCad's filler; the `footprints` rule (another part's
  courtyard in the area) and polygons with arcs are not modelled. Rule 14.10
  still covers antenna edge and copper on the saved board.
- **14.18 Soldered pads get solder paste** (reflow only, warning). A copper pad with paste on
  less than 30 % of its area, or an exposed pad of a leadless package (2.5 mm or more) covered
  over 90 %, is reported. Coverage is the total of all openings. Only packages whose every pad
  meets a lead are judged; footprints that set their own paste reduction, or draw paste as
  graphics or custom shapes, are left alone. Source: panel discussion 2026-12-21; both limits
  are rules of thumb. Measured on about 3,600 KiCad library footprints and 1,726 retained boards.


Rules 14.19-14.22 come from the real-mistakes test (record kept locally). ENFORCED in
`board_mistake_rules.py`. They report nothing on our 1,131 readable retained boards, except 14.19
on one that was already rejected.

- **14.19 Copper keeps clear of unplated holes.** Below 0.2 mm warns. Below 0.1 mm blocks when a
  track or via, or copper of two nets, is that close; the edge of one pour warns. Slots are
  judged by their real shape, break-off tabs are skipped. Distances agree with KiCad's own
  hole-clearance measurement on three of the test boards. On a fourth, KiCad says nothing about a
  pour across four holes, because that footprint declares the holes on the mask layer only.
- **14.20 A footprint is not the mirror image of the library footprint it is named after**
  (blocker). Turned footprints and parts on the back are recognised.
- **14.21 Printed GND and supply labels at a connector are not exchanged** (blocker). Both labels
  must be wrong at the same connector, and neither may correctly name a neighbour's pin.
- **14.22 Both ends of a power coil have similar track width.** At most 0.3 mm at one end and at
  least three times that at the other warns; a pour at the other end is style.
- **14.23 The heat pad in the middle of a chip is joined to the ground of the other layers**
  (warning). Asked when the pad is on ground, at least 1.5 mm wide, sits between six or more pins,
  and ground copper lies on another layer, but no via is in the pad or within 0.5 mm. Tabs at one
  end, switch mounts and the ESP32 module's side pad are left alone. Found by looking at our own
  [trial boards](implementation/trial-boards-2026-12-22.md): KiCad reported nothing. On 112 board
  files of 40 public projects it reports 13 pads on 7 files; whether each of those chips needs the
  vias depends on its power. ENFORCED: `check_heat_pad_is_joined` in `board_geometry_rules.py`.

Not implemented from the corpus list: switching input/output current paths
through capacitor pads and switch-node copper area (need pin-role knowledge on
the saved board).

## 15. Heat, voltage drop and via current on the saved board

Source: conduction, convection and Ohm's law, solved on the board's real copper
(`pcbsmith.physics`, 2026-12-21). Method, comparison with published measurements and limits:
[record](implementation/board-physics-and-fault-study-2026-12-21.md). Run with
`pcbsmith board-physics BOARD --spec SPEC --output DIR`; every managed release also keeps
`board-physics.json` and `heat-map.html` as evidence. These are estimates for comparing
layouts, not a thermal qualification. A fact that is not declared is listed as missing and
the rule then reads "insufficient information", never "passed".

- **15.1 Temperature.** Copper above 105 C, or a part's copper within 20 K of its card's
  junction limit: warning.
- **15.2 Supply at the load.** The drop from source to pin plus the return drop leaves a
  part below its card's minimum supply: blocker. Above 3 % of the rail: warning.
- **15.3 Via current.** A barrel carries more than the IPC-2221A fit allows: warning.
- **15.4 Copper reaches every load.** No path from the source on the saved copper: blocker.
- **15.5 Heat-sensitive parts.** Board under a temperature or humidity sensor more than
  1 K above the air, or an electrolytic on copper above 85 C: warning.
- **15.6 Copper balance.** Mirrored layers differ by more than 40 points: style (13.13).

Considered and rejected on 2026-12-21: turning on KiCad's `min_connection` (narrow copper
neck) at 0.2 mm. On 24 saved boards it reported nothing on the 14 recent generated ones, but
21 to 131 findings each on the hand-made and reference boards, Raspberry Pi's own RP2040
minimal design among them. Rules 15.2 and 15.4 judge the same necks by the current they carry.
