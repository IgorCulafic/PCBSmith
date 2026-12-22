# Tacit knowledge: fabrication, assembly, test, procurement

Written 2026-12-21 by Claude Opus 5.6 from memory, then compared with the repo. Status:
**rule candidates, not promoted rules.** Theme: what ruins a small board although ERC and DRC
are clean.

## How to read this

- **Confidence** applies to the number, not the idea. HIGH = I would design to it without
  looking it up. MEDIUM = right size, check before it becomes a blocker. LOW = shop habit.
- **Process:** `factory` (JLCPCB/PCBWay class), `hand` (iron, hot plate, hand drill), `laser`
  (isolation routing, usually no mask and no plating; vias are rivets or wires).
- No sources are cited. Documents I remember are marked "recalled, unverified". Fab limits change;
  read the current capability page before pinning any of them.
- **Status** was judged against rulebook sections 1, 4-9, 12-14, the docstrings of
  `board_geometry_rules.py`, and the names and selected bodies of checks in `design_checks.py`,
  `virtual_drc.py`, `netlist_rules.py` and `fabrication.py`. For sections 2 and 3 only the rule
  titles were read; section 10 was not reviewed. MISSING means "not found there", not "proven absent from the repo".
- "Field" = new declared input the check needs. A predicate with a missing field must report
  "not judged", never pass.

### What was measured for this document (not memory)

1. **Probe board with planted defects, `kicad-cli pcb drc --severity-all`, KiCad 10 defaults.**
   No finding that names the defect for: an SMD part whose pads have no mask or paste opening, a
   1210 MLCC next to the board edge, a USB-C receptacle whose mouth faces the board interior, a
   foreign track under a metal-can crystal, a diode with its silkscreen removed, a via 0.05 mm from
   a pad. The mask/paste and diode cases gave only the generic `lib_footprint_mismatch` warning,
   which `export_divider_highpass_led.py` sets to `ignore` (`native_project.py` sets it to `error`).
2. **My memory was wrong once.** I expected KiCad to ignore a through-hole pin landing in a part on
   the other side. It reports `pth_inside_courtyard` as an error by default. Dropped from the list.
3. **KiCad ignores by default** (from the DRC report): `missing_courtyard`,
   `footprint_filters_mismatch`, `footprint_type_mismatch`, and two track-cosmetic checks.
4. **Read-only scan of 16 retained board files** (placement stages included): test-point
   footprints on 2 of 16, fiducials on 0 of 16, no part placed over another side's pins.
5. **Pin orders in KiCad's own symbols**, listed in item P1.

## Kept items (42: 21 MISSING, 21 PARTIAL)

### Fabrication

**F1. Solderable pad without a mask or paste opening.** MISSING (production project type warns indirectly)
- Failure: the pad is covered by mask; the part cannot be soldered. Or no paste: open after reflow.
- Mechanism: hand-made or edited footprint loses `*.Mask` / `*.Paste`; copper is perfect, so DRC is clean.
- Numbers: none needed. HIGH. Factory; paste half applies to any stencil.
- Not for: net ties, antennas, intended covered copper, test pads (mask yes, paste no), EP window pads
  where paste sits on separate unnumbered apertures.
- MACHINE: for each fitted footprint, each numbered `smd` pad: `side.Mask in layers`; if
  assembly is reflow, `side.Paste in layers` or an unnumbered paste-only pad overlaps it. Each `thru_hole`
  pad with a net: mask opening on the side where it is soldered. Blocker.

**F2. The fabrication zip is not proven to be the board that passed DRC.** PARTIAL (`fabrication.py`)
- Failure: ordered gerbers contain old or unfilled pours, or come from an earlier save.
- Mechanism: gerber export plots stored fills. DRC here runs with `--refill-zones`, but
  `export_fab_package` calls `export gerbers` without `--check-zones` and takes no DRC report or hash.
  `manufacturing_release.py` does use `--check-zones`.
- Numbers: none. HIGH. Factory and laser.
- MACHINE: sha256(board exported) == sha256(board in the DRC report, after refill and save);
  zip holds every copper layer, both masks, Edge.Cuts, drill; drill hit count == vias + drilled pads.

**F3. Unplated board: a pin whose copper is on the side you cannot reach.** MISSING
- Failure: header, relay, terminal block or electrolytic has a component-side track. With no plated
  barrel, solder on the bottom does not connect it, and the plastic body hides the top joint.
- Numbers: geometric. HIGH. `hand`/`laser` with `via_process` = manual or none. Not for factory plating.
- MACHINE: if `via_process in {manual_rivet_or_wire, none}`: for each THT pad, L = layers where
  same-net copper touches it. If L contains the component side and the pad lies inside its own F.Fab body
  hull (or a neighbour's), report. Axial parts and standing LEDs, whose pads lie outside the body, pass.
  A same-net rivet elsewhere on the track clears it only if the bottom copper also reaches the pad.
  Blocker.

**F4. Rivet or wire via under a component body.** MISSING
- Failure: part does not sit flat, rivet head shorts to a metal body or thermal pad, or the via must be
  soldered after the part covers it.
- Numbers: head stands about 0.1-0.3 mm proud, wire stub with solder 0.5-1 mm (MEDIUM). Head is about
  0.4-0.8 mm wider than the hole (LOW; measure the owner's rivets). SOIC standoff 0.1-0.25 mm (HIGH).
- Not for: plated vias; bodies with known standoff above the head height.
- MACHINE: manual via process: via circle (head diameter, Field) intersects any F.Fab/B.Fab body hull on
  that side: warning; blocker for exposed-pad, QFN/DFN and metal-body parts. Also head-to-foreign-copper
  gap must use head diameter, not pad diameter.

**F5. Finished hole too small, or sloppy, for the real lead.** PARTIAL (minimum hole only: `fab.finished_hole`)
- Failure: part does not go in, or wicks and leans. A square pin needs its diagonal: 0.64 mm square = 0.905 mm.
- Numbers: plated finished hole = maximum lead + 0.2 to 0.4 mm (HIGH; an IPC-2222 table of +0.15/0.20/0.25
  is recalled, unverified). Hand-drilled: lead + 0.1 to 0.3 mm (MEDIUM). Snap-in tabs: datasheet value only.
  Typical leads: DO-41 up to 0.86, DO-201 up to 1.3, TO-220 diagonal about 1.0-1.1 (MEDIUM).
- MACHINE: Field `lead_max_mm` (diameter or diagonal) on the component card or package evidence:
  `0.15 <= drill - lead_max <= 0.6`, else warning; `drill <= lead_max` blocker. Missing lead size: not judged.

**F6. Annular ring that survives an unplated, hand-drilled hole.** PARTIAL (`fab.annular_ring` runs if declared; home profile declares 0.2 mm)
- Failure: pad tears off at the first rework. With no barrel, only glue between copper and FR-4 holds it.
- Numbers: factory 0.13 min, 0.20 comfortable (MEDIUM). Hand-drilled signal via 0.3; soldered lead pad 0.5,
  mechanical connector 0.7+ (MEDIUM). Hand drill wander 0.1-0.3 mm (MEDIUM).
- MACHINE: split the limit by role: `ring >= min_ring_via`, `min_ring_lead`, `min_ring_connector`. Consider
  raising the lead value of the home profile; owner decision.

**F7. Slots the chosen process cannot make.** PARTIAL (5.3 treats slots as obstacles)
- Failure: USB shell tabs or barrel-jack blades do not fit; the drill file held slots the shop skipped, or
  the home builder has only round bits.
- Numbers: factory plated slot width about 0.5 mm min, unplated about 1.0 mm (MEDIUM, read the fab page).
  Length at least 2 x width drills reliably (MEDIUM). Home: no plated slots at all (HIGH).
- MACHINE: any drill with x != y: `min(x, y) >= profile.min_plated_slot` (Field); process hand/laser: list
  each slot as a manual operation and require a drill-chain plan or another part. The saved-board reader
  keeps only the largest drill dimension, so it must first expose both.

**F8. Sharp internal corners in the outline.** MISSING
- Failure: a router bit cannot cut them; enclosure tab or module does not seat. Sharp notches also start cracks.
- Numbers: bit usually 1.0-2.0 mm, so internal radius 0.5-1.0 mm (HIGH). Narrowest cut-out = bit diameter.
- Not for: laser-cut or punched boards; external corners; V-cut edges.
- MACHINE: walk Edge.Cuts: at each concave vertex between straight segments require an arc with
  `r >= cutter/2`, or a declared overcut. Inner cut-out width `>= cutter`. Warning; blocker if a
  mating part is declared for that corner.

**F9. Copper balance between layers.** PARTIAL (13.13 documented, pending)
- Failure: bow and twist; thin boards rock on the stencil, big parts open at the corners.
- Numbers: acceptance about 0.75 % for SMT, 1.5 % otherwise (IPC figure recalled, unverified; HIGH in use).
  Two outer layers within about 25-30 percentage points of coverage (LOW).
- Not for: 1.6 mm boards under about 100 mm: usually harmless even with a one-sided plane (HIGH). So
  style only, and warning only for thickness <= 1.0 mm or long side > 150 mm.
- MACHINE: coverage(layer) = union area(tracks, pads, fills)/board area; report |F-B|.

**F10. Bare or mask-only copper under a metal body.** MISSING
- Failure: intermittent short that appears after vibration or a second reflow. Mask is not insulation:
  it has pinholes and scratches, and is absent on home boards.
- Parts: HC49 cans, USB and SD shells, potentiometer and encoder frames, shielded inductors, coin-cell
  holders (the cell itself is a live plate), TO-220 lying down, metal standoffs.
- Numbers: keep tracks and vias out of the body hull; with factory mask accept same-net or ground copper
  only (MEDIUM). Coin cell: contact pad only.
- Not for: parts with a plastic base or stated standoff >= 0.3 mm (HC49 with insulator); copper the
  footprint itself owns.
- MACHINE: footprint library/name table (`Crystal_HC49*`, `USB_*`, `*SD_*`, `BatteryHolder_*`,
  `Potentiometer_*`) or card Field `conductive_underside`: any via, or track or fill whose net is not the
  body net, intersects the F.Fab hull on the part's side: warning with mask, blocker with
  `solder_mask_process = none`.

**F11. Board thickness does not match the connector.** PARTIAL (13.3 checks only the stack-up total)
- Failure: edge-launch SMA, card edge or mid-mount USB-C does not fit; or connector pins are too short
  to emerge from the board.
- Numbers: USB-A tongue made from PCB needs about 2.0-2.4 mm, not 1.6 (MEDIUM). PCIe-type card edge 1.57
  nominal (HIGH). Snap-in tabs are made for one thickness, often 1.6 (HIGH).
- MACHINE: card Field `board_thickness_range_mm`: profile thickness inside, else blocker. Tail length
  `lead_below_seating - thickness >= 0.5 mm` for hand soldering (MEDIUM).

**F12. Isolation-routed board: leftover copper and gaps too narrow to solder.** PARTIAL (`laser_artwork.py` proves the electrical isolation)
- Failure: the gap is electrically open but a hand joint bridges it, since there is no mask; thin leftover
  ribbons lift and lie across two nets.
- Numbers: isolation cut 0.1-0.2 mm (MEDIUM). Around hand-soldered pads clear at least 0.4, better 0.8 mm
  (MEDIUM). Remove floating copper ribbons narrower than 0.3-0.4 mm (LOW).
- MACHINE: mask process `none`: distance from soldered pad edge to any other-net or floating copper after
  artwork subtraction `>= solder_gap_mm` (Field); each residual unconnected polygon with
  min width < limit must be removed.

### Assembly

**A1. Tombstoning beyond the solid-pour case.** PARTIAL (14.9: only "one solid pour pad", 0402 and smaller)
- Failure: chip stands up. The pad that melts first pulls.
- Missing: one pad on a wide track or with a via at the pad against a thin track; unequal pad areas; 0603.
- Numbers: common at 0201/0402, occasional 0603, rare 0805 (HIGH). Keep attached copper width within
  about 3:1 (LOW). Not for iron soldering.
- MACHINE: reflow, chip <= 0603: s(pad) = sum of widths of tracks, or full contact width of a solid
  pour, leaving the pad outline; ratio > 3: style. Never a blocker.

**A2. Exposed-pad paste.** PARTIAL (rulebook section 14 lists paste windows as not implemented)
- Failure: 100 % paste floats the QFN and opens its edge pins; no paste leaves ground and heat path open.
- Numbers: total paste 50-80 % of the pad in windows (HIGH). Not for EP under about 1.5 mm, where one
  aperture is fine.
- MACHINE: ratio = area(union of paste apertures clipped to EP)/area(EP): < 0.35 or > 0.9 warning; 0
  blocker on reflow; also flag an open via under a paste window. Count unnumbered paste-only pads; read
  pad paste margins.

**A3. No room for the iron.** MISSING
- Failure: a joint you cannot reach next to a relay, electrolytic or connector; melted plastic.
- Numbers: 0.2-0.3 mm between bodies is fine for machines; by hand 1.0 mm around chips, 2 mm beside tall parts
  (MEDIUM). Approach angle about 45 degrees, so gap >= roughly half to one times neighbour height unless
  another direction is free (LOW).
- MACHINE: hand process: for each SMD pad cast four sectors (90 degrees) outward from the pad edge; a
  sector is blocked by a foreign F.Fab hull within `max(1.0, 0.5*h_neighbour)`. All outward sectors
  blocked: warning. Needs height Field; unknown height uses the 1.0 mm term only. Order of assembly
  (small first) can clear it, so not a blocker.

**A4. Pads hidden under the package on an iron-only build.** MISSING
- Failure: BGA/LGA cannot be made; QFN/DFN thermal pad stays open.
- Numbers: none for BGA/LGA. QFN by iron needs about 0.3-0.5 mm toe beyond the body and one large (>= 1.5 mm)
  plated hole under the EP, soldered from behind (MEDIUM).
- MACHINE: `assembly_process = hand_soldering` and any numbered pad's copper lies wholly inside the F.Fab
  hull: blocker for area arrays; for a single EP accept if a plated hole >= 1.5 mm lies in it, else
  warning "needs hot air or hot plate". The process field has no hot-plate value; add one.

**A5. SMD parts on both sides when the process reflows one.** PARTIAL (`assembly_retention` evaluator needs supplied evidence)
- Failure: on a hot plate the lower side must be empty and flat; in an oven heavy parts fall off.
- Numbers: hot plate: zero parts below (HIGH). Oven: about 30 g per square inch of pad area for second-side
  retention (recalled, unverified, LOW).
- MACHINE: process hot_plate and fitted SMD on both sides: blocker unless one side is marked for iron.
  Fitted THT tails on the plate side before reflow: same finding.

**A6. A footprint with no courtyard disappears from overlap checks.** MISSING
- Failure: two parts occupy one place, DRC clean.
- Mechanism: KiCad ignores `missing_courtyard` by default; `virtual_drc._check_courtyards` also skips
  parts without a polygon. Imported and custom footprints are the usual case.
- Numbers: none. HIGH, all processes. Not for `board_only` logos, net ties, test pads, fiducials.
- MACHINE: each footprint with pads and not `board_only` has a closed courtyard on its side, and that
  polygon contains the F.Fab hull and all pads. Blocker.

**A7. Polarity or pin 1 not visible, or ambiguous.** PARTIAL (8.1, 12.5; `series_led_polarity` is electrical)
- Failure: reversed electrolytic, tantalum, diode, LED or IC. The mark exists only under the body, or on a layer
  this process does not print.
- Trap: the band means opposite things. Tantalum band = plus, aluminium stripe = minus, diode bar = cathode
  (HIGH). LED tape marks vary by maker (HIGH).
- MACHINE: polarised or IC footprint: at least one printed-silk item, asymmetric with respect to the
  part's 180 degree rotation, lies outside the F.Fab hull and within 1.5 mm of pad 1. If
  `silkscreen_process = none`: require a copper mark, square pad 1, or an assembly drawing entry. Tantalum
  and LED parts add a named line in the assembly notes.

**A8. Placement-file rotation and origin.** MISSING
- Failure: a factory mounts every SOT-23 or USB-C turned by 90 or 180 degrees. KiCad's zero angle is not the
  reel's zero angle.
- Numbers: SOT-23, SOIC, QFN and polarised parts are the usual victims at JLCPCB (HIGH that offsets exist;
  exact offsets are part-specific, LOW from memory).
- Not for: hand assembly.
- MACHINE: `positions.csv` ships only with a per-part rotation status `verified_on_preview` or
  `offset_table(revision)`; unverified polarised or 3+ pad parts are listed in the fab notes. Never guess
  offsets. Same origin for drill, gerber and position files.

**A9. Connector mouth does not face out of the board.** PARTIAL (1.1 checks pads near an edge; `edge_interface` needs declared geometry)
- Failure: USB plug would have to enter through the board. The probe board passed DRC with this.
- Numbers: opening flush to 0.5-1 mm proud of the edge unless the datasheet gives the edge line (MEDIUM). Many
  footprints draw a "PCB edge" line on Dwgs.User: use it (HIGH).
- Not for: vertical connectors, on-board module sockets (`connector_edge_exempt_refs`).
- MACHINE: per-footprint Field `mating_vector` (local) and `edge_line_y`. Rotate by the total angle, mirror for
  the back. Ray from body centre along the vector must leave the outline without crossing another
  body; `|edge_line - Edge.Cuts| <= 0.5`. Wrong direction: blocker. Inferring the vector for
  `*_Horizontal`: from the pad centroid to the body centroid works often, not always; report as unverified.

**A10. Space for the plug, the cable and the screwdriver.** MISSING
- Failure: two USB plugs do not fit side by side; terminal block cannot be opened; JST latch is blocked.
- Numbers: USB-C plug shell with overmold up to about 12.4 x 6.5 mm (recalled, unverified, MEDIUM), so side by
  side centres >= 13-14 mm. Micro-B overmold about 11 x 8.5 (LOW). Wire entry needs 10-20 mm straight in front
  (MEDIUM). Screwdriver: vertical column of 4-5 mm above each screw (MEDIUM).
- MACHINE: card Field `mating_envelope` (box in the footprint frame, start height). Extruded in the mating
  direction it may not intersect another part's body box (needs heights), another envelope, or the board if
  the envelope reaches below the board surface. Warning.

**A11. SMD-only connector takes cable force on solder and copper glue.** MISSING
- Failure: the connector comes off with its pads after weeks.
- Numbers: prefer at least two plated through tabs for any user cable (HIGH as practice). Otherwise large anchor
  pads tied to pour with vias (MEDIUM).
- Not for: board-to-board parts held by screws, internal cables handled once.
- MACHINE: connector with declared user cable, all pads `smd`: warning. Anchor pads (`MP`, `SH`, unnumbered)
  exist but have no net, pour or via: warning "anchor pad is an island". On home boards without plating,
  raise the severity.

**A12. The back side of a mounting hole is not protected.** PARTIAL (14.11 covers foreign copper only)
- Failure: standoff, nut or enclosure boss lands on a back-side part; screwdriver hits a part on top.
- Measured: `MountingHole_3.2mm_M3` in KiCad 10 has a courtyard on F.CrtYd only, so a part beside the hole on
  the back is legal for KiCad.
- Numbers: M3 hex standoff 5.5 mm across flats, 6.4 across corners; washer 7.0; pan head 6.0 at most (HIGH).
  Add 0.5 mm.
- MACHINE: for `MountingHole_*`: circle d = max(head, standoff corners, washer) + 1.0 on **both** sides must not
  intersect any body hull or courtyard. Blocker for bodies. Field: hardware per side, default hex standoff.

**A13. Flex cracks in MLCCs.** MISSING
- Failure: capacitor cracks when the panel is snapped, the screw tightened or the plug inserted; it shorts later,
  often on the battery or supply rail.
- Numbers: risk rises sharply from 1206 up; 0603 and below seldom (HIGH). Keep 5 mm from V-cut or
  mouse-bite, 3 mm from a screw head, 2-3 mm from a routed edge (MEDIUM). Long axis parallel to the break line
  is best, or away behind a slot (HIGH for direction).
- Not for: film, tantalum, aluminium; soft-termination parts; a routed edge without panel tabs or fixing is mild.
- MACHINE: ceramic capacitor (`Capacitor_SMD:C_*`, size >= 1206): distance from nearest pad to break line, screw
  head and connector anchor under the limits, or long axis within 30 degrees of the normal to the break
  line: warning. Field: `depanel_edges`. Without it, use the plain outline at 2 mm, style.

### Thermal and mechanical

**T1. The datasheet theta-JA belongs to a board you did not build.** PARTIAL (7.21 uses the card's theta-JA and says so; 3.5 covers power-tab copper for the buck)
- Failure: regulator shuts down though the calculation passes, because the tab sits on a 5 mm pad.
- Numbers: SOT-223: about 100-140 C/W on minimum copper, 45-65 with 6 cm2 (MEDIUM). SOT-23-5: about 200-250
  (MEDIUM). DPAK: 80-100 on minimum, 35-50 on 6 cm2 (MEDIUM). Second-layer copper counts if stitched.
- Trap: the tab is not always ground. AMS1117/LM1117 tab = VOUT, 7805 tab = GND (HIGH).
- MACHINE: for a part with dissipation > 0.25 W: A = filled copper area of the tab net connected to the tab pad
  within 15 mm path, plus the other layer if there are >= 4 vias. Compare with card Field
  `theta_ja_copper_area_mm2`; A below it: use the minimum-copper theta-JA (Field) and repeat 7.21. No area
  condition on the card: finding "theta-JA condition unknown".

**T2. Resistor above its package rating.** MISSING as a general rule (single calculators check 0603 at 0.1 W)
- Failure: burnt sense, bleeder, LED or gate-snubber resistor.
- Numbers: thick film 0402 0.063 W, 0603 0.1, 0805 0.125, 1206 0.25, 2010 0.5-0.75, 2512 1 (HIGH); full rating
  only to about 70 C ambient; design to 50 % (HIGH). Working voltage 0402 50 V, 0603 75 V, 0805 150 V, 1206 200 V
  (HIGH).
- MACHINE: resistor with both net voltages known: P = dV^2/R > 0.5 x rating warning, > 1.0 x blocker;
  dV > working voltage blocker. Unknown net voltage: not judged. For a resistor feeding an LED or a base,
  dV^2/R with the full rail is an upper bound: pass if the bound passes, otherwise say "needs current".
  MPN rating overrides the table.

**T3. Sensor or electrolytic beside a heater.** MISSING as a general rule (one project has thermal isolation of its own)
- Failure: thermometer reads 2-8 C high; electrolytic loses half its life for each 10 C (HIGH, usual rule of thumb).
- Numbers: temperature or humidity sensor >= 15-20 mm from any part over 0.1 W, not sharing its ground pour
  (MEDIUM); slot or neck helps. Electrolytic >= 5 mm from a hot tab (LOW).
- MACHINE: card roles `ambient_sensor`, `heat_source(P)`: distance between bodies, and "sensor GND pad joins the
  same filled polygon as the hot tab without a neck". Warning. Threshold needs a thermal calculation before it
  can be a blocker.

**T4. The board does not fit its box.** PARTIAL (per-part maximum body height in `design_readiness`)
- Failure: lid touches the electrolytic; pin tails touch a metal case; button is 1 mm too short for the panel.
- Numbers: trimmed tail 1.0-2.0 mm, untrimmed header 3 mm (MEDIUM). Standoff >= tail + 2 mm; >= 5 mm over metal
  (MEDIUM). Component height tolerance +0.5 mm.
- MACHINE: Fields: `clear_height_top`, `standoff_height`, `panel_plane_z`. For each part height <= clear - 0.5;
  tail + 1 <= standoff; actuator top within the panel range. No enclosure declared: not applicable.

### Test and bring-up

**B1. No place to put a probe.** MISSING as a rule (`evaluate_baseline_dfm_dft` counts TP references but is not in the gate I read)
- Failure: first power-up is blind; the probe slips between 0.5 mm pins and kills the regulator.
- Numbers: one point per supply rail, two ground points on boards over 50 mm, each >= 1.0 mm round,
  1.5-2 mm by hand; pitch >= 2.54 mm (MEDIUM). Ground must accept an alligator clip: hole, loop or edge pad (HIGH).
- Counts as access: test point, through-hole pin outside bodies, connector pin, or an 0805+ capacitor pad (weak).
- MACHINE: for every rail net (7.13 net voltages or `power_out` pin) and GND: at least one pad with unmasked copper
  >= 1.0 mm, outside all body hulls, >= 1 mm from other-net bare copper. None: warning. Reset,
  switch node, UART and bus nets: style. Test pads on the side facing the enclosure base: note.

**B2. The microcontroller cannot be programmed.** PARTIAL (single generators only; no general rule found)
- Failure: assembled board, no way in. Fatal for bare chips, painful for modules.
- Required nets (HIGH unless noted): ESP32-C3: EN, GPIO9 low at reset, and USB D-/D+ (GPIO18/19) or UART0 (TX 21,
  RX 20). ESP32: EN, GPIO0, UART0. ATmega/ATtiny ISP: MOSI, MISO, SCK, RESET, VCC, GND. New ATtiny: UPDI. STM32:
  SWDIO, SWCLK, GND, NRST, defined BOOT0. RP2040: USB plus BOOTSEL (QSPI_SS via about 1k to GND), SWD wanted.
- MACHINE: card Field `programming_sets` (alternatives, each a pin list with level). At least one set must
  have every pin on a net with a reachable connector pin, test pad or switch. None: blocker. External
  load on a shared programming line (LED, relay driver, SPI slave without select pull-up): warning.
  Module sold pre-programmed or socketed: exempt by declaration.

**B3. No way to separate supply from load.** MISSING
- Failure: a short on 3.3 V could be any of 20 parts; current cannot be measured without cutting a track.
- Numbers: 0 ohm 0805 is about 2 A, 0603 about 1 A (MEDIUM). Two-pin header or solder jumper also works.
- Not for: switching loops and feedback: the link goes after the output capacitor and the feedback tap (HIGH).
  Very small boards: optional.
- MACHINE: for each regulator output net: does a 0 ohm link, ferrite, jumper or sense resistor separate the
  regulator and its output capacitor from the loads? No: style. Feedback resistor on the load side of the link:
  warning.

**B4. Power input without current limit or reversal protection.** MISSING
- Failure: a wiring error becomes fire (Li-ion, 12 V supply) or a dead board (reversed plug).
- Numbers: PTC hold current >= 1.5 x load at temperature (MEDIUM); a P-FET or Schottky for reversal (HIGH). Li-ion
  cell short current is tens of amps (HIGH).
- Trap: ready-made battery leads with JST-PH plugs come in both polarities (HIGH).
- Not for: USB-C receptacle reversal (the plug itself is safe); a declared protected supply.
- MACHINE: from each off-board power connector follow the positive net: the first part must be a fuse, PTC, eFuse,
  or a card-declared protected charger/regulator before any other load. Battery: blocker if absent.
  Others: warning. Reversal: connector is user-wired, battery or unkeyed, and there is no series diode, P-FET
  or crowbar with a fuse: warning.

**B5. Connector pins without names.** PARTIAL (8.2 plus/minus on power, 12.5 general)
- Failure: the user wires from memory; 5 V goes to a data pin.
- Numbers: text >= 0.8-1.0 mm high, stroke 0.15 (HIGH); label within 3 mm of its pin (LOW).
- MACHINE: printed silk, off-board connector with <= 10 pins: every pin has a board text within 3 mm outside
  the body whose content matches its net or pin name (normalised: +5V/5V/VBUS, SDA). Missing on power pins:
  warning; others: style. Voltage must appear on power inputs. Standard interfaces (USB, SMA) are exempt.

### Procurement and part identity

**P1. Same name, other pin order.** PARTIAL (component cards bind MPN to symbol and footprint; parts without a card are recorded as `no_card` and pass)
- Failure: regulator or transistor with swapped pins. Everything agrees with the wrong symbol, so ERC, DRC and
  parity are all clean. In my experience the most common fatal error on small boards.
- Measured in KiCad 10 symbols (pin 1-2-3):

  | Part | Package | Pins |
  | --- | --- | --- |
  | MCP1700 | SOT-23 | GND VO VI |
  | MCP1700 | SOT-89, TO-92 | GND VI VO |
  | HT75xx | SOT-89 | GND VIN VOUT |
  | L78L05 | SOT-89, TO-92 | OUT GND IN |
  | LP2950 | TO-92 / TO-252 | VO GND VI / VI GND VO |
  | LM317 / LM337 | TO-220 | ADJ VO VI / ADJ VI VO |
  | LM78M05 / L7905 (symbol names no package) | TO-220 | VI GND VO / GND VI VO |
  | 2N3904, S8050 / BC547, BC337 | TO-92 | E B C / C B E |
  | 2N7000 / BS170 | TO-92 | S G D / D G S |

  SOT-23 small transistors in the sample share one order (B E C, G S D), but digital transistors and some
  RF or JFET parts do not (MEDIUM).
- MACHINE: any fitted part with 3 leads in SOT-23/SOT-89/SOT-223/TO-92/TO-220/TO-252, or a 5-6 lead SOT:
  requires a component card whose (MPN incl. package suffix, symbol, footprint, pin names) match. No card:
  blocker. Second rule: a substitution inside this family compares pin-name order, not pin count.
  Third: symbol library name differs from the MPN stem: warning.

**P2. Right name, wrong body size.** PARTIAL (`component_readiness` compares a part to supplied package evidence)
- Failure: leads miss the pads. SOIC-8 is sold 3.9 mm wide (150 mil) and 5.3 mm (208 mil). The measured KiCad
  3.9 mm land ends 3.45 mm from centre; a 208 mil part's feet run from about 3.3 to 3.95 mm (MEDIUM).
- Usual pairs: SPI flash 150/208 mil, SOIC-16 narrow/wide, SOP optocouplers, TSSOP/MSOP, crystal 3225/2520/5032,
  tactile switch 6x6/4.5x4.5, terminal block 5.00/5.08, JST PH 2.0/XH 2.5 against 2.54 headers, QFN with other EP.
- MACHINE: decode the order-code suffix by maker table (Winbond W25Q `SN` = 150 mil, `SS` = 208 mil: HIGH) into
  (body, pitch, pins, EP) and compare with numbers in the footprint name and F.Fab. Mismatch: blocker. No
  decoder: require package evidence for flash, optocoupler and connector parts. Pitch: maximum accumulated error
  over the pin row must stay below hole slack (2.50 against 2.54 at 10 pins = 0.36 mm).

**P3. MPN says something else than value or footprint.** MISSING
- Failure: assembler buys by MPN; drawing says 10k, reel is 1k. Or the value does not exist in that size.
- Numbers: decoders are exact for the large families: Yageo RC/CC, Samsung CL, Murata GRM, Vishay CRCW, UniRoyal
  (HIGH that they decode; tables must be typed from datasheets). Sanity limits: X5R/X7R at >= 6.3 V about 10 uF in
  0402, 22-47 uF in 0603, 100 uF in 0805-1206 (LOW, warning only).
- MACHINE: for a decodable MPN: size, value, tolerance, dielectric, voltage equal the declared fields. Any difference:
  blocker. Not decodable: listed as "identity by text only".

**P4. Bill of materials and board disagree on what is fitted.** PARTIAL (`manufacturing_lineage` tracks DNP and exclusion flags)
- Failure: a DNP part is mounted, or a wanted one silently missing: `exclude_from_bom` set on a real component.
- Numbers: none. HIGH.
- MACHINE: set A = board parts with pads and no DNP; B = BOM rows expanded; C = placement rows + hand-fit list.
  A == B == C apart from allowed kinds (fiducial, net tie, mounting hole, logo, bare test pad). A part in a net with
  `exclude_from_bom` and not in the allowed kinds: blocker. Also one MPN per BOM row, and off-board items (knob,
  heatsink, screws, cable, coin cell) listed.

**P5. Lifecycle and single source.** PARTIAL (typed fields; live data is blocked by missing credentials)
- Failure: board is ready, the part is not.
- Numbers: none that age well. Stock is true for one day only.
- MACHINE: Field `availability_snapshot` (date, supplier, status) for ICs, connectors and electromechanical parts;
  older than 30 days at order time, or NRND/obsolete: warning. Must stay a pinned input, never a live query inside
  the pipeline. Passives and generic headers are exempt.

**P6. Mated boards and cables are mirrored.** MISSING
- Failure: daughterboard connects pin 1 to pin 2; flat cable is reversed; socket on the bottom swaps rows.
- Mechanism: each board alone is perfect. Turning a board over mirrors one axis. Same-side and opposite-side contact
  FFCs reverse the order. IDC cable maps 1 to 1 but a 2-row socket soldered on the other side swaps odd and even.
- MACHINE: Field `mate`: (board A ref, board B ref, transform or cable map). Apply the placement transform of B
  onto A; for each touching contact pair, declared net names must be equal. Any difference: blocker. Undeclared
  board-to-board connector: warning. Also mounting holes must coincide within 0.2 mm.

**P7. Generic modules have more than one pinout.** MISSING
- Failure: 0.96 inch I2C OLED modules exist as GND-VCC-SCL-SDA and VCC-GND-SCL-SDA; wrong one is destroyed
  (HIGH). ESP32 development boards exist with 22.86 and 25.4 mm rows (HIGH that widths vary; values MEDIUM). Relay,
  buck and sensor modules likewise.
- MACHINE: part flagged `module` (socketed on headers): requires a pinned drawing or photo of the exact seller's
  module with pin names, row spacing, outline, overhang and USB direction. Absent: blocker for the power pins. Option
  accepted instead: solder jumpers that swap VCC and GND. The module outline must be a body hull at its
  socket height, and parts beneath must be lower than the socket (about 8.5 mm, HIGH).

**P8. Reversible power connector.** MISSING
- Failure: a plain header is plugged in 180 degrees round and puts supply on ground or on a signal.
- Numbers: none. HIGH, all processes.
- MACHINE: single-row, unkeyed footprint (`PinHeader_*`, `PinSocket_*`, plain screw terminal), n pins: compare net(i)
  with net(n+1-i). Pair {supply, GND}: warning; pair {supply, signal} without a series resistor: warning.
  Cleared by a keyed or shrouded family, reversal protection (B4), or a palindromic order (GND-V-GND; servo order
  SIG-V-GND is harmless for the supply since V is in the middle). Two-pin case: accept only with
  plus/minus text (8.2) and protection. Two-row headers use the 180 degree map. The suggested fix is computable: search
  for a pin permutation without a bad pair.

## Covered already (checked against memory; no action)

Via in pad (14.1), EP via size (14.2), fiducials (14.4; refinements: 1 mm copper in 2 mm mask, not
symmetric, 3-5 mm from the edge, MEDIUM), text direction and revision (14.5, 14.6), THT thermal relief (14.7), zone
priority and empty zones (14.8), antenna edge (14.10), copper below a screw head (14.11), mask web, hole web and body to
edge (`fab.*`, when declared), annular ring (when declared), aspect ratio (13.7), balanced stack-up (13.2), crystal
network (7.11), pad 1 polarity (8.4), silk height and overlap (`virtual_drc`), PTH in a foreign courtyard (KiCad itself).

## Ranked top 12 (MISSING or PARTIAL)

Score = likelihood on small prototype boards x damage x determinism, each 1-5, my judgement. Ties: higher damage first.

| # | Item | L | D | Det | Score | Status |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | P1 Pin order by package: no card, no 3-lead part | 4 | 5 | 5 | 100 | PARTIAL |
| 2 | P8 Reversible unkeyed power connector | 5 | 4 | 5 | 100 | MISSING |
| 3 | B2 Programming path complete and reachable | 4 | 5 | 4 | 80 | PARTIAL |
| 4 | A9 Connector mouth faces out of the board | 3 | 5 | 5 | 75 | PARTIAL |
| 5 | B1 Probe access on each rail and ground | 5 | 3 | 5 | 75 | MISSING |
| 6 | F3 Unplated board: solder joint on the hidden side | 4 | 4 | 4 | 64 | MISSING |
| 7 | T1 Board copper against the theta-JA condition | 4 | 4 | 4 | 64 | PARTIAL |
| 8 | B4 Fuse and reversal protection at power inputs | 4 | 4 | 4 | 64 | MISSING |
| 9 | P7 Generic module pinout pinned to the exact module | 4 | 5 | 3 | 60 | MISSING |
| 10 | P2 Package body-size variants (150/208 mil and others) | 3 | 5 | 4 | 60 | PARTIAL |
| 11 | A12 Mounting-hole keep-out on both sides | 3 | 4 | 5 | 60 | PARTIAL |
| 12 | T2 Resistor power and voltage against package | 3 | 4 | 5 | 60 | MISSING |

Next in line and cheap to code, since they need no new fields: F1 mask and paste openings, A6 courtyard present, F2
zip bound to the checked board.

**New data the top 12 need:** component card fields `programming_sets`, `theta_ja_copper_area_mm2` with a
minimum-copper theta-JA, `mating_vector`, `edge_line`; part flag `module` with a pinned drawing; hardware per
mounting-hole side. P8, B1, F3 and T2 work with data already in the netlist, saved board and profile (F3 needs
the fab-layer body hull, which the saved-board reader does not yet expose).

## Tips I would refuse to encode

- **"Acute angles are acid traps, forbid them."** True for old immersion etching and hobby tanks, mostly harmless with
  spray etching. The corner check may stay as craft, labelled so.
- **"No 90 degree corners."** No fabrication reason and no signal reason at these speeds.
- **"Always balance copper by thieving."** On a small 1.6 mm board it adds floating copper and no benefit.
- **"Decoupling, connector or crystal within X mm" as a universal blocker.** Distances here are habits; loops and
  datasheets decide.
- **"ENIG always."** HASL is fine to about 0.65 mm pitch and is more forgiving in storage. Only bare contacts and fine pitch
  need a declared finish.
- **"All ICs in the same direction."** Helps inspection, hurts routing. Report at most; never move a part for it.
- **"Every part 0805 or larger for hand work."** Depends on the person; a declared minimum size in the profile is the honest form.
- **"Teardrops everywhere."** Useful on thin tracks into small rings of drilled holes, otherwise decoration.
- **"More thermal vias are always better."** Returns flatten after about 9-16 under a small EP, and open ones steal solder.
- **"Power LED on each rail."** Good at the bench, wrong on battery products. Suggest, do not require.
- **Fab limits copied from a web page as constants.** They change and depend on options. They belong in a dated profile.
- **Built-in rotation offsets for a named assembler.** Not derivable from geometry; a wrong table is worse than none.
- **Wave-solder orientation and shadowing rules.** Process not used here.
- **Live stock and price as a gate.** Breaks determinism; use a dated snapshot.
- **CTE cracking rules for 2512 and large ceramics on small indoor boards.** Real under heavy cycling, but needs a mission profile.

## Appendix: first brainstorm (before reading the rules)

Fabrication: annular ring and drill wander; teardrops; mask dam; mask sliver; copper sliver; acid traps; etch compensation
and copper weight; copper balance; warp; routed and V-cut edge clearance; internal corner radius; slot width; plated against
unplated mounting holes; castellations; mouse-bite nubs at a connector edge; silk height and stroke; silk under a body; finish
on fine pitch; finish on bare contacts; via in pad; tenting; copper under metal bodies; drill aspect ratio; number of drill
sizes; hole to hole; hole to copper; open or doubled outline; missing gerber or NPTH file; stale fills; isolated islands;
starved thermals; spokes too thin for current; board thickness against connector; mirrored back text; order-number position;
component-side joints on unplated boards; laser gap and ribbons; rivet under a body.
Assembly: tombstoning; part spacing; tall-part shadow; hot-plate single side; second-reflow drop; THT tails under parts; EP
paste; missing mask or paste; MLCC flex; MLCC near connectors; SMD connector anchors; polarity outside the body; opposite band
meanings; fiducials; placement-file rotation; heat-sensitive and wash-sensitive parts; hidden pads by hand; minimum chip size;
hole against lead; stencil area ratio; connector mouth, plug envelope, wire entry, screwdriver; button and finger reach;
unsupported board under buttons; courtyard missing; rework access.
Thermal and mechanical: tab net and copper area; theta-JA condition; resistor power; sensor near heat; electrolytic near heat;
large ceramic CTE; screw head; standoff on the back; height; tail against case; parts under modules.
Test: rail points; ground clip; masked or covered test points; rail link; current jumper; programming nets; serial console with
TX/RX naming; shared ISP lines; strapping pins; status LED; fuse; reversal; revision mark; pin labels; spare GPIO pads.
Procurement: TO-92, SOT-89 and SOT-23 pin orders; symbol against footprint numbering; SOIC widths; EP variants; 3225 crystal
and oscillator; IDC odd/even; FFC contact side; mirrored daughterboards; JST pitch and battery polarity; USB-C 6/16/24 pin
variants; tactile switch internal pairs; barrel-jack switch pin; LED tape marks; OLED pin order; dev-board row spacing;
common anode/cathode displays; relay and optocoupler variants; coin-cell orientation; MPN against value; impossible value for
size; DNP flags; lifecycle; single source.
