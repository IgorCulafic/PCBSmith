# AI Rule-Change Suggestion Log

Governance: `docs/pcb-design-rules.md` is the authoritative rulebook. Once
rule confinement is enabled, AI reviewers and revision loops must NOT edit
the rulebook or the check implementations directly. Instead, a proposed rule
change, new rule, or relaxation is appended here as a dated entry; a human
reviews and either promotes it into the rulebook (with a machine check) or
rejects it with a note. Until then, entries below also serve as a changelog
of AI-originated rules that were applied directly with user permission.

Entry format:

```
## YYYY-MM-DD <short title>
- status: proposed | promoted | rejected
- proposed_by: <model / check / session>
- rule: <existing rule id, or "new">
- suggestion: <what should change and the exact proposed wording>
- evidence: <the design/revision and observation that motivated it>
- decision_note: <filled by the human>
```

---

## 2026-12-14 Alps SKRTLAE010 switch pads sit 0.099 mm from the part's own locating holes
- status: proposed (needs a human decision; nothing was relaxed)
- proposed_by: claude-fable-5-2, USB-C board recheck
- rule: 5.7 (scoped footprint exceptions) and the 0.25 mm hole clearance
- suggestion: decide how boards with `PCBSmith_Protocol:Alps_SKRTLAE010_RightAngle`
  (the upstream `SW_Push_1P1T-MP_NO_Horizontal_Alps_SKRTLAE010` geometry) pass
  hole clearance. Each switch gives four `hole_clearance` errors between its own
  pads and its own NPTH locating holes: two at 0.0993 mm and two at 0.1500 mm.
  Options: (a) a second named exception in `kicad/project_rules.py`, which would
  need a floor near 0.09 mm, much tighter than the USB-C case and below common
  fabricator limits for hole-to-copper; (b) trim the two pads in the project
  footprint to restore clearance, after checking the Alps land pattern drawing;
  (c) choose another switch. The USB-C floor was not widened to cover this.
- evidence: KiCad 10.0.6 on a regenerated protocol-analyzer R002 placement
  (scratch diagnostic, SW1 and SW2, eight errors) and on the regenerated R001
  routed board. With the USB-C rule file present these eight are the only errors
  on the R002 placement.
- decision_note:


## 2026-12-14 USB-C receptacle pads sit 0.194 mm from the part's own locating holes
- status: promoted (option (a), rulebook 5.7, `kicad/project_rules.py`)
- proposed_by: claude-fable-5-2, golden suite repair session
- rule: 5.4/5.5 (hole-to-copper 0.25 mm board constraint) and the virtual DRC's
  same-footprint exemption
- suggestion: decide how boards with
  `Connector_USB:USB_C_Receptacle_GCT_USB4105-xx-A_16P_TopMnt_Horizontal` pass
  hole clearance. The footprint's own GND pads (A1/B12 and A12/B1, 0.6 x 1.15 mm)
  are 0.1944 mm from its own 0.65 mm NPTH locating holes, below the 0.25 mm
  `min_hole_clearance` PCBSmith writes into every board. Options: (a) a scoped
  custom rule in the project `.kicad_dru` that allows the vendor land pattern's
  own pad-to-peg gap for this footprint only, after confirming the fabricator
  accepts 0.19 mm NPTH-to-copper; (b) trim those two pads in a project copy of
  the footprint to restore 0.25 mm; (c) keep the rule and treat USB4105 boards
  as failing. Whichever is chosen, the virtual DRC should then model the same
  pair: today it skips every same-footprint pair, so this error is seen only by
  KiCad.
- evidence: KiCad 10.0.6 reports four `hole_clearance` errors (required
  0.2500 mm, actual 0.1944 mm) on a regenerated thermometer and on an untouched
  copy of the accepted `outputs/thermometer-production-r005/Thermometer_R005.kicad_pcb`,
  whose retained report from KiCad 10.0.3 (2026-07-18) has zero violations.
  Board geometry and project rules are identical in both; only the KiCad
  version differs. Other USB4105 boards (Montenegro display, AeroSense, Retro-Pad,
  protocol analyzer) use the same footprint and were not rechecked here.
- decision_note: 2026-12-14, the user chose option (a): "add the scoped rule for
  the USB-C footprint". Implemented as a 0.19 mm `hole_clearance` floor between
  items of that footprint only. Still open: fabricator acceptance of the 0.19 mm
  NPTH-to-copper gap is not verified and the virtual DRC still skips
  same-footprint pairs. The four other USB4105 boards were rechecked the same day
  (diagnostic, scratch folders): copies of the retained boards each lose exactly
  the four errors; see `docs/current-state.md`.


## 2026-12-13 Candidates from the 1,128-video corpus (verified against transcripts)
- status: partly promoted. On 2026-12-14 the user approved the netlist checks; the
  USB-C, I2C pull-up, open-drain, crystal and bus-role items are now rulebook 7.8-7.12
  and implemented. The rest of the netlist group became 7.13-7.20 the same day
  (capacitor voltage and polarity, Class 2 in timing roles, decoupling presence, gate
  pull resistors, DC-floating inputs, ground nets, rail-domain mismatch, card supply,
  dropout and TVS limits). Later that day four cards (AP2112K-3.3, AMS1117-3.3,
  USBLC6-2SC6, ABM8 16 MHz) added crystal load-cap sizing (7.11), regulator capacitor
  minimums (7.20) and linear-regulator current and junction temperature from a declared
  load (7.21). Then 7.22 (buck inductor saturation, catch-diode voltage and current,
  ripple ratio) and 7.23 (card supply currents against each regulator's rating), with
  1N5817 and Bourns SRP1050WA-330M cards and supply currents added to seven existing
  cards. The netlist group is complete except an SMA-package 3 A / 40 V catch-diode
  card: the SS34 sources found are SMC parts whose land pattern KiCad's D_SMC does not
  meet, and no B340A datasheet could be fetched from the manufacturer. LEDs and
  resistive loads are not yet counted in 7.23. On the night of 2026-12-14 the user
  approved the board-geometry group: it is now rulebook section 14 (14.1-14.16) on
  the saved board, run in the publication gate. Not built from that group: current
  paths through capacitor pads and switch-node area (need pin roles on the saved
  board) and exposed-pad paste windows. The "need declared data" group (stitching
  pitch, 3H pullback, return-plane margin, differential pairs, stitching capacitors,
  connector ground adjacency, impedance from stackup, RF feed stubs, vendor antenna
  templates) remains proposed.
- proposed_by: claude-opus-5-5; Gemini (agy) distilled the top 160 transcripts and merged
  13 topics; nine Sonnet reviewers checked every merged row against the Whisper
  transcript at its timestamp; the lead session re-checked a sample of quotes
- rule: new candidates for sections 1, 2, 3, 5, 7, 8, 11, 13; corroboration for the
  2026-12-11 entry; evidence for the open floating-copper decision
- suggestion: nothing here is promoted. Full row verdicts, quotes and timestamps are in
  `docs/reference/videos/corpus-2026-12-13/<topic>.md`; the method and Gemini's error
  patterns are in that folder's `README.md`. A candidate is listed only if its source
  verdict is CONFIRMED or PARTIAL-with-correction, the physics is sound, and a
  deterministic check could test it. Video-speaker habits are parameters, not limits.
  - **Netlist checks (no geometry, cheap, high confidence):**
    - USB-C sink receptacle (USB 2.0 only): CC1 and CC2 each reach GND through their own
      5.1 kΩ ±1 %; A6/B6 share the D+ net and A7/B7 the D- net. Five reviewers found it
      independently (Phil's Lab #78, #90, #101, #104, #127). Do NOT encode the videos'
      current claims (1.5 A / 3 A): the source's Rp sets the current, not the sink's Rd.
      Sink role only; skip hosts, DRP and PD-controller designs.
    - I2C pull-ups: every SDA/SCL segment has a fitted pull-up to its bus rail, same value
      on both lines, and (vdd_max − 0.4 V)/3 mA ≤ R ≤ 1.18·t_r,max/C_b with t_r,max
      1000/300/120 ns (#132 [13:19]-[17:25], arithmetic checked). C_b is an estimate unless
      declared, so the bound is advisory and presence is the error. Fast-mode Plus C_b:
      the video says 560 pF; NXP UM10204 says 550 pF as far as we recall, so pin the
      spec before encoding.
    - Open-drain/open-collector output pins (PG, FAULT, INT) have a pull-up to the
      driver's I/O rail; regulator EN pins are driven or tied, never floating, and within
      their rating (EasyEDA PSU [42:10]; #127 [98:43]; #165 [69:51]).
    - Rail-domain mismatch: a pull-up or driver rail above the supply of an IC pin on the
      same net is an error unless the pin is rated tolerant ("Do you check" [25:48]).
    - Bus-pin role consistency: no net joins SDA with SCL, D+ with D-, MOSI with MISO or
      TX with TX; each SPI slave has its own CS ("Do you check" [36:17]-[58:24]).
    - Crystal: load caps equal, fitted, C = 2(C_L − C_stray) with C_stray in a 1–5 pF band
      (the MCU's table overrides it: one vendor table implies about 1 pF); 4-pin crystal
      case pins 2 and 4 to GND (crystal symbol only, not 4-pin oscillators). C0G load caps
      is already in the 2026-12-11 entry; #114 [21:54] adds a second source.
    - Decoupling count: one 100 nF-class ceramic per power_in pin, on the true supply pin
      rather than a tied-high control pin (#63 [15:57] caught a cap on an OE pin), plus a
      bulk capacitor per rail. Count only: the videos' "< 2 mm" are personal placements and
      the books rank loop area above distance.
    - Capacitor voltage ≥ 2 × DC: now confirmed by five more videos (#41, #101, #113,
      #114, #152) and williams-cdc C2. Correction for the check's message: 2× is a
      reliability margin, not a capacitance guarantee (#113 [20:24]: 10 V X7R at 5 V lost
      half its value). Class 2 parts on DC nets need an MPN with a DC-bias fact, else the
      capacitance is an `assumption` (#152 [9:59]; law 5).
    - Timing, filter and audio-path capacitors are Class 1 (C0G/NP0); Class 2 stays for
      decoupling (#114 [19:00], #152 [6:49], williams-cdc C3). Testable on servo555 and
      led-art today. Warn, do not fail, where no C0G exists at that value.
    - Linear regulators: V_in,min ≥ V_out + dropout(I_max) after upstream diode drops;
      P = (V_in − V_out)·I and T_J = T_A + P·R_θJA ≤ T_J,max from card facts; C_in and
      C_out present, C_out ≥ datasheet minimum after DC-bias derating, ESR inside the
      datasheet window when one is given (#105, #127, #165, Tutorial #3). Fail "unknown"
      when the card lacks the fact.
    - Switcher magnetics: inductor I_sat and diode I_F above computed I_peak; ripple ratio
      warned outside 20–40 % (#113 [13:44]; the 1.5× margin is the speaker's own).
    - MCU-driven MOSFET gates on state-sensitive loads (motor, relay, solenoid) have a
      gate pull resistor so the gate is defined during boot (#76 [8:34], #81 [11:50]).
    - TVS: V_RWM ≥ the protected net's maximum voltage (#75 [5:38], [11:07]); every net on
      a connector declared external carries a clamp (presence; rulebook 1.4 checks only
      order); declare power-input exemptions, do not use Gemini's invented "≥ 20 µF".
    - Single-supply op-amp input behind a coupling capacitor has a DC bias path (Day 104;
      #101 [18:26]).
    - VSSA/VSS (and any AGND/DGND pair) on one net unless a split is declared (#65 [9:10],
      #101 [15:02]; agrees with Ott MX1).
  - **Board-geometry checks:**
    - No open via overlapping a non-thermal SMD pad, same-net included (the current pad
      clearance check passes same-net overlaps); declared filled/capped via-in-pad exempt.
      Four reviewers (#70 [13:44], #77 [8:44], #128 [99:17], #166 [81:37]; coombs-pch 3.4).
    - Exposed-pad thermal vias: finished drill ≤ 0.30 mm (0.25 mm target), at least two,
      toward the perimeter away from the paste centre (#93, #105 [24:49], #128 [105:13],
      #144 [22:08]). The 0.25 vs 0.3 split is a fab-profile parameter. Factory boards only.
    - Fiducials: on a side with machine-placed SMD, at least three net-less fiducials,
      1.0 mm dot, 2.0 mm mask opening, no paste (#128 [93:39], #165 [114:08]; coombs-pch
      §7). Assembly profile only; not hand or laser boards.
    - Pours: THT pads on a pour net use thermal relief, vias connect solid (#176 [14:42],
      [17:09]; ipc-a-610); zone fill priority puts local power pours above the board ground
      and every zone fills to a non-zero area (#176 [11:03]). Thermal-asymmetry flag on
      0402-and-smaller two-pad parts stays advisory (one short; we mostly use 0603).
    - Two-layer boards: report B.Cu GND fill fraction and the count, length and spread of
      non-GND B.Cu runs (advisory metric, no invented limit; #137 [9:00], #166 [116:33]);
      no foreign copper on the ground layer under a switcher footprint plus margin (#60
      [8:30]).
    - Switching stage additions to the 2026-12-11 entry: the input path runs into the
      capacitor pad before the IC pin, the output into C_out before the load (#105 [23:54],
      #106 [19:48], #174 [24:51]); SW-node copper area is reported, but do NOT encode a
      "≤ 0.3 mm" width rule (#128 [114:49] shows it is wrong for low-current parts).
    - Each decoupling-cap and IC GND pad gets its own nearby GND via (#60 [21:34], "Did you
      know" [28:22]); extends 13.12 from decoupling to all IC GND pads.
    - Crystal nets: daisy-chained IC pin → load-cap pad → crystal pad, no T-branches or
      test-point stubs, the two nets do not cross (#41 [93:27], #76 [18:23], #166 [93:32]).
      Routed length is reported against a human-set limit; no video gives one.
    - Antenna (from the datasheet polygon, never from the videos' 5/10 mm figures): zero
      copper on all layers inside the keepout, antenna at the board edge (#139 [23:13],
      "Don't place PCB antenna" [9:31]). This is the check thermometer r001 would have failed.
    - Mounting holes: no foreign copper inside the screw-head circle (14 Tips [25:40], #65
      [77:17]); needs screw metadata.
    - Silkscreen: text rotations per side take at most two values 90° apart; the board
      carries a name and revision string (#70 [14:11], #166 [135:39]).
    - 4-layer and up: remove non-functional inner pads before refilling planes (#131
      [10:58], #128 [152:09]).
  - **Checks that need declared data (stackup, f_max, net classes) before they can run:**
    - Ground stitching pitch ≤ c/(K·f_max·√ε_eff), K = 20 strict, 8 minimum (#76, #77
      [15:56], #128, #176 [21:38]; montrose and ott agree on λ/20). 2.4 GHz on FR-4 gives
      about 3.4 mm. Separately, chassis bonding points ≤ λ/10 at the highest frequency of
      concern (Armstrong, mounting-hole video [4:58]); do not mix the two.
    - Same-layer pour pullback ≥ 3H from controlled-impedance traces (#128 [144:13], #131
      [6:15], #171 [32:42]); reference plane extends about two trace widths past a 50 Ω
      trace (Bogatin [23:35]; Gemini's max(2W, 1H) is not in the video).
    - Differential pairs: constant width and gap, paired vias, skew against a declared limit
      (#65 [56:05], #77 [9:07]); the videos give no skew number.
    - A signal via between layers referenced to different-net planes gets a stitching
      capacitor between those planes nearby (#76 [24:17]; ott-emc OTT-R2 gives 2.54 mm).
      Rulebook 13.9 covers the same-net case only.
    - Custom or fast connectors: a GND pin adjacent to each signal pin (#63 [14:04], #76).
    - Controlled-impedance nets: solve Z0 from the board's own declared stackup and require
      uniform width with Z0 within ±10 % of target (#19 [11:54], #128 [15:43], #171
      [28:23] give three different 50 Ω widths for three stackups, so no width may be
      copied). New capability: rulebook 7.7 infers no impedance.
    - RF feed nets: a single chain through matching parts and connectors, no node of degree
      above two and no stubs, unless the part is a designed combiner or RF switch (#76
      [20:14], [13:49]). Under the feed, the reference layer carries no foreign copper or
      void (antenna-rf review, merged with the return-path items above).
    - Antenna feed and matching geometry, and the stackup it assumes, match the vendor's
      reference card; never improvised (Dunn [63:45], [86:32], [90:44]). This is law 2
      applied to RF; the check compares against a locked per-part template.
  - **Floating copper (the open user decision):** the videos give no reason to change the
    laser boards. Phil's Lab removes islands on factory fast-digital and RF boards. Bogatin
    measured that floating copper "adds more problems than any that it fixed" when signal
    traces run nearby, and stitching only helps with many vias ("The Simplest PCB Track
    Simulation vs. Measurement" [53:37]-[54:34]). "Examples of BAD Ground in PCB Layout"
    shows a floating top plane resonating near 700 MHz [19:51] and says that with no signal
    traces in the area "it doesn't matter" [22:12]. No video mentions laser or
    isolation-routed boards, and none gives a frequency or edge-rate threshold. If a check
    ever lands, the condition is "floating copper beside a fast signal", not "floating
    copper". Note: rulebook 13.10 fails plane regions that do not reach their declared
    net; it is about planes, not deliberate unconnected fill.
  - **Do not encode (Gemini errors found by the reviewers):**
    - "0.25 mm hot-air rework spacing": a KiCad grid step (#166 [60:27]).
    - "λ/10 stitching pitch": Dunn's [79:20] remark is a generic rule of thumb; λ/10 is
      Armstrong's chassis-bonding figure.
    - "≥ 10× capacitance ratio" for parallel MLCCs, "USB HS TVS ≤ 1.5 pF", "±100 ps SDRAM
      skew", "Micron TN-40-40": not in the cited transcripts.
    - "Power inputs with ≥ ~20 µF may skip ESD": one aside in #81 [4:10].
    - "~3 µA common-mode current fails FCC Class B" (not in the cited Bogatin video) and
      "laser-isolated 2-layer boards (#76)" (no such text near the cited time).
    - Two errors in the videos themselves: the Day 53 short's 30 cm half-wave at 1 GHz
      (it is 15 cm) and its "Doppler shift" explanation of return current.
    - "Include and size gate resistors" from the Day 128 short: the speaker calls his own
      choice risky.
    - Invented conflicts: #41 does not relax 3H for I2C (it applies about 3×, [126:44]);
      crystal same-side vs bottom-side agree; 1.8 kΩ vs 2.2 kΩ I2C is one inequality at
      different bus capacitance; "2.5 W" in #78 is whole-board power, not LDO loss.

## 2026-12-11 Candidates from six distilled YouTube videos
- status: proposed
- proposed_by: claude-fable-5-2; six reading subagents, one per video; cross-checked against the book knowledge base by the lead session
- rule: new candidates for sections 2, 3, 4 and 11; one conflict with current practice
- suggestion: nothing here is promoted. Each line names the video file under
  `docs/reference/videos/` and the timestamp. "Corroborates" means the book
  knowledge base already says it; "new" means no existing source or check.
  - **Ready to become checks (numbers stated, geometry measurable):**
    - Buck stage: zero vias on the local VIN, SW, BOOT and inductor-to-output
      copper, all power parts on the controller's layer (`AmfLhT5SntE` rule 1;
      Hartley `vALt6Sd9vlY` [25:18] independently). Corroborates ADI AN-136/139
      as reported; extends rulebook section 3.
    - Buck stage: the feedback divider senses VOUT at the last output
      capacitor's pad, not at the inductor, and no feedback segment runs beside
      the inductor (`AmfLhT5SntE` rule 2). Extends the existing feedback rule.
    - Buck stage: input-capacitor acceptance measures the ground leg as well as
      the VIN leg (`AmfLhT5SntE`). Our check measures VIN-side proximity only.
    - Two-layer boards: a flagged critical net (USB pair, clock, SPI, RF) may
      not run over a slot in the ground layer; slots under DC-only copper are
      exempt (`M6_an34wQJk` [18:35]; Hartley [13:46] for planes). New check;
      needs a declared critical-net list per design.
    - Class 2 ceramic capacitors: rated voltage at least twice the maximum
      applied DC voltage; the speaker uses three times on 3.3 V and says the
      part's DC-bias curve is the real authority (`kUruN6WBgSw` rule 1). Our
      rulebook has one line on derating and no check.
    - Crystal load capacitors and audio signal-path capacitors must be C0G/NP0
      (`kUruN6WBgSw` rule 2). New netlist check.
  - **Corroborates what the knowledge base already holds:**
    - One ground, partition by placement, do not split (Hartley; agrees with
      Ott MX1 in `books/CONSOLIDATED.md` P5-6).
    - Decoupling: connection inductance, not distance, is first-order, and one
      value per rail is enough (Bogatin `ARwBwHZESOY`; agrees with Docket #3).
      Adds usable figures: about 1 nH per mm of board traversed by a close
      via pair [45:45]; under 1 nH for a short wide same-side mount, 5-10 nH
      for a distant or narrow one [46:40]; capacitance floor C >= I x dt / dV
      [35:15]. These could turn rule 2.4's advisory target into an estimate.
  - **New numbers that need a second source before any check:**
    - Lateral separation of analog from digital blocks of at least 20 times the
      height of the signal layer above its ground plane (Hartley [15:22],
      [45:05]). Stated as his own trial and error. On a 1.6 mm two-layer board
      that implies about 30 mm, which is our arithmetic, not his claim; he says
      nothing about two-layer boards.
    - Thermal-relief spoke width = 0.6 x pad side / spoke count; vias never
      relieved (`Ao2HUjjhlmQ` [16:10]). One speaker's formula.
    - Traces without impedance control must stay under a tenth of a wavelength,
      about 6 mm at 2.4 GHz on FR-4 (`M6_an34wQJk` [23:11]).
    - Stitching pitch at most an eighth of a wavelength (`Ao2HUjjhlmQ` [21:19]).
  - **Conflict with current practice, for the user to decide:**
    - Phil's Lab says dead copper is always removed and half-fed pour regions
      are stitched or cut out (`Ao2HUjjhlmQ` [9:24], [20:39]). Our laser
      isolation boards deliberately keep floating copper. His reason is
      resonance on fast digital factory boards; he says nothing about isolation
      routing, and the user's laser boards work. No change proposed; a check
      would need a frequency or edge-rate condition first.
  - **Do not encode:**
    - "Not necessary to split ground above 20 kHz", attributed to Hartley on a
      forum. Refuted: he never says it. His 10-20 kHz figure describes where
      return current stops spreading across all ground conductors [19:37].
    - Bogatin's spoken sizing example transcribed as 10 uF; the formula gives
      1 nF. Caption error.
    - Any fabricator clearance figure quoted in these videos (JLCPCB 0.1 mm,
      PCBWay 0.152 mm): etching limits, not our laser process.
    - Tombstoning: mechanism only (one pad solid in a pour, the other on a thin
      trace); no ratio or package threshold was given in any of the six.
- evidence: `docs/reference/videos/*.md` (six files, 100 rule candidates in
  total, each with timestamps, applicability and confidence). All six are
  auto-caption transcripts; on-screen figures were not read. Three speakers
  sell courses or carry sponsors; none of the six shows a controlled
  measurement except Bogatin's bench demonstration, which was on a solderless
  breadboard.
- decision_note:

## 2026-07-14 Superseding policy holds
- status: proposed (**HOLD**)
- proposed_by: Codex source-policy reconciliation
- rule: 11.1, proposed 11.6-11.8, proposed 12.x, proposed 4.x
- suggestion: do not promote universal same-bus minimum spacing, fixed sensor
  moat, universal QFN retention, global 0.25 mm courtyard, or a global corner
  blocker. Require per-bus, design/fab, assembler-process, package-family, and
  craft/fabricator/HV applicability respectively.
- evidence: docs/reference/current-materials-knowledge-base-2026-07-14.md
- decision_note:

## 2026-07-05 QFN fanout rules (MPU-6050 slice)
- status: promoted (user-requested topology)
- proposed_by: claude-fable-5, MPU-6050 slice live-DRC iteration
- rule: new 4.3
- suggestion: route multi-side packages with per-side fanout (nested-elbow
  south spread, mirrored top channel for north pins, lateral escapes east
  and west, row-pad cross-channel joins); clamp fanout track width to the
  pad's short dimension so power nets never bridge fine-pitch pins.
- evidence: five DRC iterations on outputs/mpu6050-r001 — 0.8 mm power
  stubs shorting 0.5 mm pitch pins, 45-degree diagonals clipping neighbour
  pads, joins slicing through stacked connector pads, and a dangling via on
  a single-pad bottom lane; each failure is now a structural rule.
- decision_note: r001 passes DRC+parity clean; the idle-I2C-bus op check
  measures SDA/SCL at 3.2999 V and 66 nA static draw.

## 2026-07-05 Official KiCad footprints imported; overnight batch
- status: promoted (user-directed: "do all 6 tonight")
- proposed_by: claude-fable-5 overnight backend session
- rule: 8.4 resolution + 3.2/3.5/5.1/1.1 statuses
- suggestion: replace hand-drawn footprint geometry with the official KiCad
  `.kicad_mod` files (vendored under ai_assets/kicad_footprints), embedded
  verbatim into boards with injected nets/position/parity clauses; flip our
  polarized symbols to the KiCad pin convention (diode/LED pin1=cathode,
  CP pin1=positive); pour a B.Cu ground plane and a TO-263 thermal zone on
  the buck; add corner mounting holes (board_only); validate the buck
  regulator against the extracted datasheet facts.
- evidence: live DRC caught that pad angles in board files are TOTAL angles
  (rotated TO-263 shorted every pin until the embed added the footprint
  rotation to each pad); r010/r011 buck, r005 LED art, and r003 divider all
  pass DRC+parity with real silk, courtyards, 3D models, pours, and holes.
- decision_note: lib_footprint_mismatch stays suppressed because PCBSmith
  decorates footprints (+/- marks, parity fields); geometry itself is now
  the library's.

## 2026-07-02 Polarity silkscreen, +/- connector labels, edge-parallel connectors
- status: promoted (user-requested)
- proposed_by: user review of outputs/led-art-igorc-r002 (hand edit rotated P1
  vertical at the left edge and asked for +/- marks and standard polarity
  silkscreen)
- rule: new 8.1-8.4
- suggestion: polarized parts mark polarity on silk with the standard glyphs
  (cathode bar for diodes/LEDs, "+" cross for polarized caps, per the official
  KiCad footprint library); power connectors get "+"/"-" text; connectors sit
  edge-parallel (pins stacked along the edge).
- evidence: KiCad's LED_0603_1608Metric closes its silk outline with a bar at
  the cathode pad; CP_Elec_8x10 draws a 1 mm "+" cross and chamfered corner;
  the user's hand edit placed P1 at (at 22 40 -90). Reading the library exposed that the then-current generated mapping deviated
  from the KiCad convention (diode/LED pad 1 = cathode, CP pad 1 = positive).
  Historical note: the 2026-07-05 official-footprint migration resolved this;
  it is no longer a queued or current deviation.
- decision_note: implemented via FootprintSpec.silk_marks + right-angle
  rotation support (rotate_offset), verified by DRC parity on r003.

## 2026-07-02 Series LED polarity check and mandatory net labels
- status: promoted (applied directly with user permission)
- proposed_by: claude-fable-5, LED text-matrix slice (outputs/led-art-igorc-r001
  failure diagnosis)
- rule: new 7.1 and 7.2
- suggestion: (7.1) series LED strings must chain anode-to-cathode from supply
  to ground, enforced by a netlist-level check keyed on the topology's string
  declarations; (7.2) every schematic net gets an explicit label because
  kicad-cli 10.0.3 silently drops unlabelled nets from ERC connectivity and
  netlist export.
- evidence: r001 failed ERC with 52 "dangling" wires that were geometrically
  exact; probe bisection (wire variants, grounded sweeps, transplant into the
  known-good buck schematic) isolated the missing-label cause — adding a label
  made the identical wire netlist correctly. Rotation probing also showed
  rotation 90 puts the LED anode at the bottom (reversed); rotation 270 fixed
  it and the 7.1 check guards it.
- decision_note: r002 passed end-to-end; the toolchain quirk is recorded as a
  generation rule so future topologies never hit it.

## 2026-07-02 Trailing connectors close the row at the right edge
- status: promoted (applied directly with user permission, commit `05f55a4`)
- proposed_by: claude-fable-5 visual review of outputs/lm2596-buck-r004
- rule: 1.1
- suggestion: Multi-connector boards place the first connector at the left
  edge and all further connectors at the right edge so power enters one side
  and exits the other.
- evidence: r004 placed P2 adjacent to P1, forcing VOUT to traverse the full
  board and return.
- decision_note: user-approved direct edit; promoted into rule 1.1 and the
  placer.

## 2026-07-02 Sensitive nets take the deepest lanes; rule 3.3 measures clearance
- status: promoted (applied directly with user permission)
- proposed_by: revision loop — outputs/lm2596-buck-r006 revision-plan (patch,
  rule 3.3) originating from the rule-3.3 geometric check
- rule: 3.3
- suggestion: Route sensitive (high-impedance) nets on the deepest channel
  lanes, and evaluate rule 3.3 as a 2-D clearance measurement (>= 8 mm from
  the inductor body) instead of a binary x-overlap test.
- evidence: r006's FB lane sat on the shallowest lane, 3.1 mm from the L1
  body; deepest-lane assignment yields 11+ mm and resolves the finding
  (r007 revision-plan: clean).
- decision_note: first patch plan executed end-to-end by the revision loop.

## 2026-07-02 Power nets weight the placement ordering cost
- status: promoted (applied directly with user permission, commit `05f55a4`)
- proposed_by: claude-fable-5 visual review of outputs/lm2596-buck-r004
- rule: 3.1 / 3.2
- suggestion: Weight power-net span 3x in the row-ordering cost so the
  switching path places contiguously (1-D loop minimisation).
- evidence: r004 interleaved CIN/COUT far from U1/D1/L1, producing a long
  switching loop despite a DRC pass.
- decision_note: user-approved direct edit; promoted with the
  switching-cluster geometric check as the enforcement ratchet.

## Human board edit (2026-07-06, `outputs\lm2596-buck-r010`)

Source: `pcbsmith board-diff` (plan 4.2). The user moved parts by
hand; each delta below is a candidate placement rule. Review and
promote or discard.

- D1: moved (62.03, 30) -> (62.5, 23.5) [d=(+0.47, -6.50)mm]

Analysis (AI): D1 is the buck's catch diode; the generated row placed it
at the row centerline (y 10). The edit lifts it 6.5 mm toward the top
edge at the same x. If the intent was tightening the SW/GND loop or
clearing the lane channel, the candidate rule is 2-D placement for
switching-cluster parts (extend rule 3.1 beyond row adjacency). Needs
the user's confirmation of intent before promotion.

## 2026-07-07: FLBACK-001 Rev B reference comparison (plan 4.3)

Source: `pcbsmith ingest-reference` on the NWES FLBACK-001 pack
(ai_assets/references/flback-001), same UCC28881 architecture as our
flyback-r001. Full analysis in
docs/reference-comparisons/flback-001-vs-flyback-r001.md. Rule
candidates for review:

- **Clamp-part ratings are calculated, not assumed.** The reference
  uses a 2 W axial clamp resistor and a 250 V clamp cap; the calculator
  now emits `clamp_dissipation_w` and warns past 0.4 W. Candidate rule:
  composition must derive the clamp R power class and the clamp C
  voltage class from the design point (partially implemented -
  calculator warning only).
- **Mains designs need a complete EMI/safety front end.** Fusible
  resistor + MOV alone is not the professional baseline: X2 cap across
  the line, line-to-earth Y-caps, an earth connection, and (optionally)
  a GDT position. Candidate: extend rule 7.5 required-support for the
  offline-converter topology class.
- **Prefer integrated packages when they exist.** Four DO-41 diodes vs
  one MiniDIP bridge cost ~16x24 mm and caused the courtyard crisis.
  Candidate: component selection should surface integrated equivalents
  (bridge, dual diodes) when the BOM has 2+ identical discretes in a
  rectifier role.
- **Every power design carries test points** (reference: rectified bus
  + secondary ground). Candidate placement rule.
- **DNP is a BOM state, not an absence** (reference keeps
  frequency-compensation options on the board as DNP). Implemented:
  value "DNP" now annotates the grouped BOM; composition support
  pending.

## 2026-07-11 Bus routing, placement compatibility, dual-side assembly (research wave)
- status: proposed
- proposed_by: claude-fable-5, deep-research harness + user directive (bus-routing example image)
- rule: new 11.6-11.8, new section 12, amendment to 4.x
- suggestion:
  - **11.6 Bus routing**: nets declared as a BUS GROUP (e.g. SEG1-16,
    address/data lines, I2C pairs) route as a bundle: one leader path,
    followers offset at constant pitch with matched bends; pigtails
    only at the pad ends. Check: >= X% of each member's length runs
    within one pitch of a neighbouring member; bends occur at shared
    stations. Rationale: craft/area (research digest section 2) - NOT
    signal integrity at our speeds.
  - **11.7 Corner physics honesty**: rule 11 keeps H/V/45 as CRAFT;
    the rulebook must not claim electrical harm from 90-degree corners
    below multi-Gbps (Bogatin ~2 fF/mil; Johnson 0.3% reflection at
    100 ps edges). High-voltage sections keep sharp-corner avoidance
    (field concentration) - already implicit in section 10.
  - **11.8 Crosstalk spacing classes**: foreign-net-to-bundle spacing
    >= 3x width (3W) as the default class; clock/periodic nets get a
    wider class (50 mil per TI SPRAAR7). Intra-bundle pitch may be
    manufacturing-minimum only for a characterized bus; same-bus membership alone is not an exemption.
  - **12.x Placement compatibility engine**: component cards gain
    optional declarations for heat-source isolation (numeric SHT3x error stays
    unpinned), antenna placement (module-specific edge/overhang or cutout,
    separate 15 mm enclosure/object clearance, final RF test), decoupling
    connection quality, crystal zones, and switching hot-loop area.
  - **4.x Dual-side placement as strategy**: use package and assembler-process
    evidence; no universal QFN-safe list or ratio blocker.
- evidence: thermometer stem congestion (7 failed route attempts from
  independent per-net A*); user-supplied bus-routing example image;
  research digest docs/reference/routing-placement-research-2026-07.md
  (sources: TI SPRAAR7, Espressif HW design guidelines, Sensirion SHT3x
  design-in, ADI AN-139, ST AN2867, SMTA dual-side reflow, Bogatin,
  Johnson). Antenna finding applies to the CURRENT thermometer r001
  draft: U1's antenna points into the bulb over copper.
- decision_note:


## 2026-07-12 Consolidated book-rule candidates (phase 0 complete)
- status: proposed (**subject to the 2026-07-14 holds above**)
- proposed_by: claude-fable-5 + opus consolidation agent, nine-source book KB
- rule: candidates spanning 11.6-11.8, 12.x, 4.x, and phase-1 audit fixes
- suggestion: docs/reference/books/CONSOLIDATED.md records the July-12
  candidate synthesis. Its original headline used same-bus manufacturing-
  minimum spacing and called the final entries promotion-ready. Historical
  note: the 2026-07-14 holds supersede those claims; bus spacing now requires
  a per-bus electrical/coupling budget and held entries are not promotion-ready.
- evidence: 72-rule spot-verification campaign (5 corrections, 1 false
  mismatch overturned by dimensional analysis, 2 honest ambiguities);
  six-item contradiction docket resolved explicitly in the file.
- decision_note:
