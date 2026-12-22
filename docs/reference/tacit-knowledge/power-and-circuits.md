# Tacit knowledge: power and circuits

Written 2026-12-21 from the author model's own memory, at the owner's request, as raw
material for new checks. Nothing here is a promoted rule.

**How to read it**

- The candidate list was brainstormed before the repo's rules were opened. Coverage was
  marked afterwards by reading `docs/pcb-design-rules.md` section 7 and
  `src/pcbsmith/netlist_rules.py`. Status is COVERED, PARTIAL or MISSING.
- Confidence: HIGH = textbook, MEDIUM = common practice, LOW = vaguely recalled.
- Public documents are named from memory and tagged "recalled, unverified". None was
  opened for this file. A number must be pinned to a datasheet before it can be a blocker.
- KiCad pin names and electrical types quoted in the machine forms were read from the
  installed KiCad 10 symbol files, not recalled.
- "Declared" means a value from the specification: `net_voltages`, `net_currents`,
  `ambient_max_c`.

**Contents:** [what blocks these checks today](#what-blocks-these-checks-today) ·
[A power](#a-power) · [B protection and ratings](#b-protection-and-ratings) ·
[C MCU and digital](#c-mcu-and-digital) · [D analog](#d-analog) ·
[E switching and loads](#e-switching-and-loads) · [F LEDs and batteries](#f-leds-and-batteries) ·
[ranking](#ranking) · [what should not be a check](#what-should-not-be-a-check) ·
[everything brainstormed](#everything-brainstormed)

## What blocks these checks today

Most items below need the same few inputs, and `netlist_rules.py` does not have them yet.
Building these first is worth more than any single rule.

| Id | Missing input | Why it matters | Smallest useful version |
|---|---|---|---|
| E1 | Rail graph with min / nominal / max, source, and "can be off" | Each net has one nominal voltage, known only from its name, a declaration, or a fuse/bead/0 Ω link. A net called VBAT has none, so battery designs mostly report "insufficient information". Every "works on the bench, dies on a low battery" fault needs the corners | Propagate through diodes (minus V_F), FET switches and regulator outputs (card `vout_v`); let `net_voltages` take a range |
| E2 | Identity table keyed on KiCad symbol | There are 16 component cards, so card-only rules stay silent on nearly every part. Strap pins, V_ref, logic family and relay coil pins are fixed by the symbol name | One reviewed data file: symbol pattern → facts, each with a source |
| E3 | Footprint on `NetlistPart` | Resistor power and voltage, and capacitor bias loss, depend on case size | Pass the footprint name through `PartIntent` |
| E4 | Transistor polarity | FET pins are named G, S, D and BJT pins B, C, E, but N or P is only in the symbol name or description | Part of E2 |
| E5 | What an off-board connector pin is | Connector pins are `passive`, so ERC and these rules cannot tell a supply from a signal, or an input from an output | Declare per pin: source, load, signal, unused |

Gaps in the existing rules, found by reading them. Each is a small fix:

- **7.15** counts `power_out` pins only for libraries starting with `Regulator`. A missing
  capacitor on STM32F4 `VCAP_1`, CH340 `V3`, FT232RL `3V3OUT` or TP4056 `BAT` is not
  reported. These pins are all `power_out` in KiCad.
- **7.15** also skips connector-library sockets, so a `Micro_SD_Card` VDD pin is not counted.
- **7.16** needs `library == "Transistor_FET"`. The generic `Device:Q_NMOS` and
  `Device:Q_PMOS` are skipped, and so is every BJT.
- **7.16** accepts a pull to any rail or ground. A pull-down on a high-side PMOS passes,
  though it switches the load on during reset.
- **7.19** skips any net with a `power_out` pin, because `is_rail` returns true for it.
  DRV8833 motor outputs are `power_out`, so those nets count as rails.
- **7.20** treats `vin_max_v` as one kind of limit. The AMS1117 card stores the absolute
  maximum (15 V); the AP2112K card stores the recommended maximum (6.0 V, absolute 6.5 V).
  Record which kind each one is, or no margin rule can be written.
- **7.13** rates a tantalum at 1.6 times its rail as style only (see T20).

## A. Power

### T01. Ceramic-only input rings to nearly twice the supply at hot plug
- **Failure:** the regulator or load switch dies the first time a live cable is plugged in,
  or a few units in a batch do. The bench supply, switched on at its button, never shows it.
- **Physics:** cable inductance and a low-ESR ceramic form an underdamped series LC. A
  voltage step rings toward 2 × V_in.
- **Numbers:** cable L about 1 µH/m (MEDIUM). Rings when total R < 2·√(L/C); for 1 µH and
  10 µF that is 0.63 Ω (HIGH). Real peaks are often 1.5-1.9 × V_in (MEDIUM). Cure: an
  electrolytic of at least 4-5 times the ceramic value with ESR near √(L/C), or a TVS
  (MEDIUM). Linear Technology AN88 covers this (recalled, unverified).
- **Does not apply:** supplies never connected live; parts rated above 2 × V_in; boards that
  already have an electrolytic or tantalum on the net. Bias loss lowers C and raises the ring.
- **Machine form:** for each net reaching a connector's supply pin through series links,
  collect capacitors to ground. If all are Class 2 or unknown ceramic, there is no TVS or
  electrolytic, and 2 × V_max > the lowest absolute maximum on the net, warn. Needs a card
  field for absolute maximum input.
- **Status:** MISSING.

### T02. LDO that needs output ESR, given only ceramics
- **Failure:** the rail oscillates at tens to hundreds of kHz. The board mostly works, with
  bad ADC readings, radio dropouts or a warm regulator.
- **Physics:** older LDOs with an NPN or PNP pass device use the output capacitor's ESR zero
  for phase margin. An MLCC's few milliohms puts that zero far too high.
- **Numbers:** 1117-class parts want roughly 0.1-0.5 Ω up to a few ohms (MEDIUM; varies by
  maker). CMOS LDOs such as AP2112, MCP1700 and ME6211 are ceramic-stable (HIGH). National
  AN-1148 explains it (recalled, unverified).
- **Does not apply:** some 1117 variants are specified for ceramic. Go by exact MPN, never
  "contains 1117".
- **Machine form:** card facts `cout_esr_min_ohm` and `cout_ceramic_ok`. If ESR is required
  and every output capacitor is ceramic with no series resistor, warn. A 22 µF ceramic on the
  AMS1117 passes 7.20 today, though the card's own text says the datasheet specifies tantalum.
- **Status:** PARTIAL. 2.3 states the principle and 7.20 checks capacitance; neither checks ESR.

### T03. Class 2 ceramic keeps a fraction of its marked capacitance
- **Failure:** a regulator below its minimum real C_out, excess buck ripple, brown-out on a
  load step.
- **Physics:** barium titanate's permittivity falls with DC field. A small case at the same
  value and voltage means thinner layers and a stronger field.
- **Numbers:** 10 µF 6.3 V 0603 X5R at 5 V often keeps 2-4 µF; 22 µF 6.3 V 0805 at 5 V about
  30-40 % (MEDIUM). Add ±10-20 % tolerance, up to 15 % for temperature, and 2-3 % aging per
  decade hour (HIGH). Voltage rating alone does not predict the loss; case size matters more.
- **Does not apply:** C0G; 100 nF in 0402 or larger at up to 5 V; film and electrolytics.
- **Machine form:** C_eff = C × k(case, V_dc / V_rated) from a deliberately pessimistic
  table, or the maker's curve when an MPN is given. Use C_eff in 7.20's `cout_min_f` test.
  Warn only; report nominal and estimate side by side. Needs E3.
- **Status:** PARTIAL. 7.13 asks for voltage margin; 7.20 says in its own finding that bias
  loss is not counted.

### T04. Regulator output held up while its input collapses
- **Failure:** the regulator dies at power-off, or when its input shorts or is unplugged,
  often on the tenth cycle rather than the first.
- **Physics:** most LDO pass devices have a parasitic diode from output to input. Large
  output capacitance, a battery or a second supply then discharges through it unlimited.
- **Numbers:** a concern above about 10-100 µF or with any external source on the output
  (MEDIUM). LM317 guidance adds a 1N4002 from OUT to IN above 25 V output or 10 µF on ADJ
  (MEDIUM).
- **Does not apply:** parts with reverse-current protection; small C_out with an input
  capacitor of similar size.
- **Machine form:** for a `Regulator_Linear` part, warn if the output net has another source
  (battery, connector supply pin, another regulator), or C_out > 10 × C_in and
  C_out > 100 µF, with no diode with A on the output and K on the input, and no
  `reverse_blocking` card fact.
- **Status:** MISSING.

### T05. Two supplies joined on one net
- **Failure:** USB plus an external 5 V, or a programmer's VCC pin plus the board's own
  regulator. One source feeds the other: damaged USB port, hot regulator, or a battery
  charged without control.
- **Physics:** two low-impedance sources differ by some millivolts, and only milliohms limit
  the current. A synchronous buck holding a rail that is externally higher can run backwards
  and pump its own input up.
- **Numbers:** 0.2 V across 0.1 Ω is 2 A (HIGH).
- **Does not apply:** the several VBUS pins of one connector; a pass-through output connector;
  a header that only senses target voltage; regulators specified for current sharing.
- **Machine form:** roots are regulator `power_out` pins, buck inductor outputs, USB
  receptacle `VBUS` pins, battery `+`, and declared source pins (E5). Two or more roots from
  different parts on one net, joined through series links only, is a finding: blocker for two
  regulator outputs, warning when a connector is involved, style for a programming header.
  ERC misses this because connector pins are `passive`.
- **Status:** MISSING.

### T06. Reverse-polarity PMOS drawn backwards, or gate over-stressed
- **Failure:** drawn backwards, the board works normally and gives no protection. With no
  gate clamp it works at 12 V and fails on the first transient above V_GS max.
- **Physics:** in this circuit the drain faces the input and the source faces the load, so
  the body diode starts conduction and the gate at ground then turns the channel on. Swapped,
  the body diode conducts when the battery is reversed. V_GS equals the full input voltage.
- **Numbers:** V_GS max is ±8 to ±12 V for many logic-level parts (AO3401A ±12 V, MEDIUM) and
  ±20 V for standard ones (HIGH). TI SLVA139 (recalled, unverified).
- **Does not apply:** a gate driven by a transistor is a load switch, where the source faces
  the supply (T07). Decide by gate drive first.
- **Machine form:** a PMOS whose gate reaches ground through a resistor or directly, with no
  active driver on the gate net. If S is on the connector or battery side and D on the load
  side: blocker. If V_max exceeds `vgs_max_v` with no Zener between G and S: warning. The
  NMOS low-side version is the mirror image: source toward the load ground, drain toward the
  battery negative.
- **Status:** MISSING.

### T07. A single FET does not disconnect in both directions
- **Failure:** the "off" rail is fed backwards; a battery feeds VBUS; switched-off USB still
  reads 4 V; sleep current never reaches target.
- **Physics:** the body diode always conducts one way. Blocking both ways needs two FETs with
  sources joined, or a load switch with reverse blocking.
- **Numbers:** the diode starts near 0.5-0.7 V, and passes microamps below that (HIGH).
- **Does not apply:** loads with no source of their own, which is most of them.
- **Machine form:** for a PMOS switch (gate has an active driver): (a) blocker if D is on the
  higher or source-side rail and S on the load side, since the body diode then always
  conducts; (b) warning if the load side has its own root source (T05) and there is no second
  series FET or diode.
- **Status:** MISSING.

### T08. High-side switch that cannot turn off, or cannot turn on
- **Failure:** a PMOS on a 5 V or 12 V rail driven straight from a 3.3 V pin never fully turns
  off. An NMOS or NPN used high-side drops volts and overheats.
- **Physics:** a PMOS is off only when its gate is within V_th of its source. A source or
  emitter follower's output cannot rise above gate minus V_GS, or base minus 0.7 V.
- **Numbers:** 5 V source and 3.3 V gate leaves 1.7 V of drive; AO3401-class V_th is
  0.4-1.3 V, so it conducts (HIGH on the physics, MEDIUM on V_th). "Open-drain mode" helps
  only if the MCU pin tolerates the rail.
- **Does not apply:** gate drivers with bootstrap or charge pump; BTS-type high-side switches;
  a deliberate linear follower.
- **Machine form:** (a) PMOS, S on rail V_s, gate driven (through resistors) by an IC pin with
  supply V_d: blocker if V_s − V_d > V_th,min; without a card use 0.4 V and warn. (b) NMOS
  with D on a rail and S on neither ground, a sense resistor nor another low-side path:
  blocker if gate-drive V_max − V_s < the V_GS at which R_DS(on) is specified and there is no
  boot capacitor. (c) NPN with C on a rail and E on a load: warn with the computed drop.
- **Status:** PARTIAL. 7.19 warns when the gate pull-up sits directly on the MCU pin's net.
  Behind a gate resistor it sees nothing, and (b) and (c) are not modelled.

### T09. Feedback divider does not give the rail's stated voltage
- **Failure:** a "3.3 V" rail comes up at 5 V and destroys everything on it. ERC and DRC pass,
  and the net name hides the mistake.
- **Physics:** V_out = V_ref · (1 + R_top/R_bot). The usual errors are the wrong V_ref after a
  part swap, R_top and R_bot exchanged, or a fixed-output part given a divider.
- **Numbers:** V_ref: LM2596-ADJ 1.23 V, LM317 and 1117-ADJ 1.25 V, TL431 2.495 V (HIGH);
  MT3608 0.6 V, MP1584 0.8 V (MEDIUM). For LM317-type parts R1 sits between OUT and ADJ and
  V_out = 1.25·(1 + R2/R1) + I_adj·R2, the reverse of the FB convention (HIGH).
- **Does not apply:** fixed-voltage parts whose FB pin goes straight to the output; dividers
  trimmed by a DAC or a potentiometer (evaluate the range).
- **Machine form:** find the pin named `FB` or `ADJ`, take the resistors from it to the output
  net and to ground, and compute V_out with the card or table V_ref. The output net is found
  as in 7.22. Blocker if the error against the declared or named voltage exceeds 5 %, or if
  the 1 % tolerance corner exceeds any load's `vcc_max_v`. Also flag a fixed part with a
  divider, and an adjustable part with none.
- **Status:** MISSING. The LM2596S-ADJ and LMV431 cards already hold `vref_v`, but no netlist
  rule reads it.

### T10. Boost that cannot turn off, or has no load
- **Failure:** "off" leaves the load at V_in − 0.3 V and drains the battery. An output short
  cannot be interrupted. An LED driver with an open string rises until the switch or output
  capacitor fails.
- **Physics:** a basic boost has a DC path from input through inductor and diode to output. A
  constant-current boost with no load has nothing to regulate against except an overvoltage
  clamp.
- **Numbers:** V_out,off = V_in − V_F (HIGH).
- **Does not apply:** boosts with load disconnect (TPS61090 and others); loads that tolerate
  V_in and are never expected to be off.
- **Machine form:** a `Regulator_Switching` part with an inductor from its supply net to its
  SW pin and a diode from SW to an output. If EN is driven by logic, state the off-state
  output voltage and warn when a load's minimum is below it. For LED strings on that output,
  require an `ovp_v` fact and compare it with the output capacitor's rating.
- **Status:** MISSING.

### T11. Boost inductor and switch sized for output current
- **Failure:** the "2 A" boost collapses at 0.8 A out, or the inductor saturates at low
  battery.
- **Physics:** inductor current is input current, which grows as V_in falls. The headline
  figure on boost parts is switch current, not output current.
- **Numbers:** I_L,avg = V_out·I_out/(η·V_in,min); peak adds half the ripple, V_in·D/(2·L·f)
  (HIGH). For 3.0 V to 5 V at 1 A and η 0.85: 1.96 A average. TI SLVA372 (recalled,
  unverified).
- **Does not apply:** charge pumps; very light discontinuous designs, where the average
  formula understates the peak.
- **Machine form:** 7.22's method on the boost stage recognised in T10. Blockers: `isat_a` or
  the switch limit below I_peak at V_in,min. Diode: `if_avg_a` ≥ I_out and `vrrm_v` ≥ V_out.
- **Status:** PARTIAL. 7.22 covers bucks only, and 7.23 compares output load with
  `iout_max_a`, which for a boost depends on V_in.

### T12. USB inrush and more current than the port offered
- **Failure:** the port resets on plug-in, a hub drops its neighbours, or the board boots from
  a charger but not from a laptop.
- **Physics:** capacitance on VBUS draws a charge pulse limited by cable resistance. The Rd
  resistors only announce a sink; the source's Rp states how much current is available.
- **Numbers:** at most 10 µF directly on VBUS at attach, USB 2.0 section 7.2.4.1 (HIGH;
  recalled, unverified). Default 500 mA for USB 2, 900 mA for USB 3; 1.5 A or 3 A only when
  the CC voltage says so (HIGH).
- **Does not apply:** capacitance behind a soft-start switch; boards documented as
  charger-only. Many products exceed 10 µF and work, so this is a warning.
- **Machine form:** sum capacitance to ground on the VBUS net and through series links. Above
  10 µF: warning. Sum loads as in 7.23, converted to VBUS current (linear: equal; buck:
  V_out·I/(η·V_in)). Above 0.5 A with neither CC net reaching an ADC or controller pin:
  warning.
- **Status:** PARTIAL. 7.8 checks Rd and 7.23 stops at each regulator; nothing checks VBUS
  capacitance or port current.

### T13. System load hung on the charger's battery pin
- **Failure:** the charger never terminates, the cell sits at 4.2 V for weeks and swells, or a
  deeply discharged board stays in precharge and never boots.
- **Physics:** a linear charger ends when its own output current falls to about C/10. Load
  current through the same pin hides that. In precharge the charger supplies only about C/10,
  which the load consumes.
- **Numbers:** termination near 10 % of programmed current; precharge below about 2.9-3.0 V
  (HIGH for TP4056). Microchip AN1149 describes load sharing (recalled, unverified).
- **Does not apply:** power-path chargers (BQ2407x, MCP73871); loads far below the
  termination current; boards that are off while charging.
- **Machine form:** in `Battery_Management`, the pin named `BAT` or `V_{BAT}` with type
  `power_out`. If a regulator input or IC supply shares that net and no power-path FET plus
  diode exists between VBUS and the system rail, warn when declared load > 0.5 × I_term; with
  no declared load, style.
- **Status:** MISSING.

### T14. Charge current wrong for the cell or for the package
- **Failure:** a 1 A programming resistor on a 150 mAh cell is a fire risk. A SOT-23 or SOP-8
  charger at full current goes into thermal foldback and takes four times as long.
- **Physics:** charge rate is set by one resistor that nobody rechecks when the cell changes.
  A linear charger dissipates (V_in − V_bat)·I.
- **Numbers:** TP4056 I = 1200 V/R_PROG; MCP73831 I = 1000 V/R_PROG (HIGH). Keep ≤ 0.5C unless
  the cell datasheet allows more (HIGH). TP4056 at 1 A from 5 V with a 3 V cell: 2 W.
- **Does not apply:** cells rated for 1C or more; chargers set over I2C.
- **Machine form:** resistor from the `PROG` pin to ground gives I. Require a declared cell
  capacity: blocker if I > 1 × C, warning above 0.5 × C, and "insufficient information" when no
  capacity is declared. Heat: run 7.21's junction sum with V_bat = 3.0 V.
- **Status:** MISSING.

### T15. Bare lithium cell with no cut-off, or the plug wired the other way
- **Failure:** the cell is drained below 2.5 V overnight and is then unsafe to recharge. Or
  the board dies when a cell from another vendor is plugged in, since JST-PH battery polarity
  is not standardised.
- **Physics:** copper dissolves from the anode collector at deep discharge and can later form
  internal shorts. An LDO keeps drawing current well below its regulation point.
- **Numbers:** stop at 3.0 V; damage risk below about 2.5 V (HIGH).
- **Does not apply:** packs with a protection board, which many pouch cells have; that must be
  declared.
- **Machine form:** a lithium battery declared (or a `Battery_Management` charger present)
  with no protection IC, supervisor or UVLO-equipped regulator on the path, and no
  `pack_protected` declaration: warning. For a battery connector with no reverse protection
  (T06): warning, plus required + and − silk (8.2).
- **Status:** MISSING.

### T16. Series drops add up until the regulator falls out of regulation
- **Failure:** works from a bench supply, resets on USB or a half-empty battery. Seen as
  random brown-outs during radio transmission.
- **Physics:** cable, PTC, ORing diode, switch and LDO dropout are in series, and each is
  checked alone at nominal.
- **Numbers:** USB at the device can be 4.4-4.5 V under load; Schottky 0.3-0.5 V; PTC
  0.05-0.3 V; 1117 dropout 1.1-1.3 V. So 4.5 − 0.4 − 0.1 − 1.3 = 2.7 V, not 3.3 V. A Li-ion
  cell is 3.0-4.2 V, so 3.3 V through an LDO loses part of its charge (HIGH).
- **Does not apply:** buck-boost; loads that tolerate the droop (declare the minimum).
- **Machine form:** walk from the root source to the regulator input and subtract each drop at
  declared load from V_min. Compare with `vout_v + dropout_v`. Blocker if short at V_min,
  naming the largest contributor. Needs E1.
- **Status:** PARTIAL. 7.20 compares nominal input with dropout and does not cross diodes.

### T17. Ferrite bead or LC filter that amplifies noise, or makes a buck oscillate
- **Failure:** the analog rail behind a bead has more ripple than before it, or a converter
  behind an input filter motor-boats at a few kHz.
- **Physics:** below about 1 MHz a bead is an inductor, and with a low-ESR ceramic it peaks.
  Regulated converters have negative input resistance and can undamp their input filter.
  Beads also lose most of their impedance under DC bias.
- **Numbers:** f0 = 1/(2π√(LC)); bead L is about 0.5-2 µH, so with 10 µF f0 is 36-71 kHz.
  Stable if filter output impedance ≪ V_in²/P_in (Middlebrook, HIGH). Beads can lose half
  their impedance at 20-50 % of rated current (MEDIUM).
- **Does not apply:** a bead with only 100 nF and a noise source far above f0; filters with an
  RC damper or an electrolytic.
- **Machine form:** a bead or inductor joining two rails with only ceramics after it. Compute
  f0, and warn when f0 is within a factor of 3 of a switching frequency on the source side or
  when the load is a switching regulator and no damping element exists. Style otherwise. Needs
  a bead inductance, usually absent.
- **Status:** MISSING.

### T18. Back-powering an unpowered chip through its IO pins
- **Failure:** the MCU "runs" with its supply off, at 2.x V, and hangs. A switched-off sensor
  still draws milliamps and does not reset when power-cycled. In the worst case, latch-up.
- **Physics:** each IO pin has a clamp diode to its own supply. Drive it while that supply is
  0 V and the chip and its whole rail are fed through the diode.
- **Numbers:** clamp limit is V_DD + 0.3 V; injection limits are often 0-5 mA (HIGH). A 4.7 kΩ
  I2C pull-up supplies about 0.6 mA, enough to keep a low-power sensor half alive (HIGH).
- **Does not apply:** pins with I_off or partial-power-down support (LVC, AUP, some
  translators); 5 V-tolerant pins without a high-side clamp; series R that limits current
  below a card limit; rails that always rise and fall together.
- **Machine form:** split supply rails into domains by root source and by any controllable
  element between them (FET, load switch, regulator with a driven EN). For each signal net
  whose driver or pull-up is in domain A and receiver supply in domain B, where A can be up
  with B down: warning unless `ioff_ok` or series R ≥ (V_A − 0.3)/I_inj. Typical catches: a USB-UART
  bridge on VBUS facing a battery MCU, I2C pull-ups on the always-on rail for a switched
  sensor, and a divider from a live battery into an unpowered ADC pin.
- **Status:** PARTIAL. 7.19 compares levels with both rails up and cannot see that one
  is off.

### T19. Rail collapses under a current step
- **Failure:** enabling a peripheral resets the MCU; a radio burst trips brown-out; a CR2032
  design works until the cell is three weeks old.
- **Physics:** closing a switch onto a discharged capacitor shares charge in microseconds,
  far faster than any regulator responds. Coin cells have high internal resistance.
- **Numbers:** V_after = V·C_up/(C_up + C_down): 10 µF switched onto 100 µF gives 9 % of V
  (HIGH). ESP32 transmit peaks are 350-500 mA; Espressif asks for a ≥ 500 mA supply plus
  10 µF at the module (HIGH). CR2032 resistance is 10-40 Ω and rises with age, so 20 mA costs
  0.2-0.8 V (HIGH).
- **Does not apply:** load switches with controlled slew; a gate RC that slows turn-on (check
  it against the load's rise time).
- **Machine form:** (a) FET switch between rails: warn if C_down > 0.1 × C_up and there is no
  gate-to-source capacitor with a gate resistor and no slew-controlled part. (b) Part with
  `icc_peak_a` > 0.2 A and less than 10 µF on its rail: warn. (c) Coin cell with a load whose
  peak × 30 Ω drops the rail below the load's minimum and less than 47 µF fitted: warn.
- **Status:** PARTIAL. 7.15 counts capacitors but not value; 7.23 checks average rating.

### T20. Tantalum or polarised capacitor on a stiff input
- **Failure:** a tantalum shorts and burns at power-on. An electrolytic at 105 °C near a hot
  part dries out in a year.
- **Physics:** a surge through MnO2 tantalum with no series resistance ignites a defect site.
  Electrolytic life halves for each 10 °C rise.
- **Numbers:** derate MnO2 tantalum 50 % on low-impedance rails, polymer about 10-20 %
  (HIGH / MEDIUM). Life L = L0·2^((T0 − T)/10): 2000 h at 105 °C is about 32 000 h at 65 °C
  (HIGH). Ripple heating counts in T.
- **Does not apply:** tantalum on a regulator's current-limited output; polymer parts, which
  do not burn the same way.
- **Machine form:** technology tantalum on a net that reaches a connector or battery through
  series links, V_rated < 2 × V_max: warning. Life: only with `life_h`, `life_temp_c` and a
  declared ambient; report hours and compare with a declared target.
- **Status:** PARTIAL. 7.13 warns below 1.5 times and gives style up to 2; it does not
  distinguish tantalum on a stiff source. Ripple evidence is pending under 2.2.

### T21. Shunt reference starved or loaded into its unstable zone; adjustable regulator with no minimum load
- **Failure:** a TL431 reference reads low or drifts; a "decoupled" TL431 oscillates; an LM317
  output floats up to several volts high with no load.
- **Physics:** a shunt reference regulates only above a minimum cathode current. Its loop has
  a band of load capacitance where phase margin vanishes. The LM317's own operating current
  leaves through its output.
- **Numbers:** TL431 ≥ 1 mA, LMV431 about 80 µA (HIGH; the LMV431 card has 80 µA). The unstable band is
  roughly 1 nF to a few µF and depends on voltage (MEDIUM; read the datasheet chart). LM317
  wants 3.5 mA typical and 10 mA worst case, so 240 Ω sets 5.2 mA and 120 Ω sets 10.4 mA
  (HIGH).
- **Does not apply:** TL431 as an error amplifier with an optocoupler: the capacitor band does
  not apply, but minimum current does (often a 1 kΩ across the LED).
- **Machine form:** TL431-family: I = (V_supply,min − V_K)/R_series − I_load; blocker if below
  `ika_min_a`. Any capacitor from K to A between 1 nF and 10 µF: warning with "check the
  stability chart". LM317: 1.25/R1 plus declared minimum load < 5 mA: warning.
- **Status:** MISSING. The LMV431 card holds `ika_min_a`; no netlist rule uses it.

## B. Protection and ratings

### T22. TVS chosen by stand-off alone
- **Failure:** the TVS survives the surge and the chip behind it does not.
- **Physics:** a TVS clamps far above its stand-off voltage, and the clamp is what the chip sees.
- **Numbers:** SMAJ5.0A clamps at 9.2 V at rated pulse current; most 5 V CMOS has an absolute
  maximum of 6-7 V (HIGH). The USBLC6-2SC6 card says 12 V at 1 A and 17 V at 5 A.
- **Does not apply:** IC pins with their own IEC ratings or some series resistance; the
  datasheet clamp is at the full pulse, so small ESD events clamp lower. Often there is no
  part with a lower clamp, so a finding must not demand the impossible.
- **Machine form:** a TVS with `vclamp_v` on a net with IC pins whose absolute maximum is
  lower and no series R or L between them: style, printing both numbers. Also: a unidirectional
  TVS on a net that goes negative (AC, RS-485 bus): blocker. Bidirectional on a DC rail: style,
  since it gives no reverse clamp.
- **Status:** PARTIAL. 7.20 checks stand-off only; 1.4 checks order.

### T23. PTC fuse picked at 20 °C, or above its voltage rating
- **Failure:** nuisance trips in a warm box, a rail that sags, or a tripped PTC that burns
  because the supply exceeds its rating.
- **Physics:** a PTC trips on its own temperature, so hold current falls as ambient rises.
  When tripped it carries almost the full supply voltage.
- **Numbers:** hold at 60 °C is about 60-75 % of the 23 °C figure; trip is about 2 × hold and
  takes seconds; many 1206 parts of ≥ 0.5 A are rated only 6-16 V (MEDIUM). Resistance after a
  trip is higher than new (HIGH).
- **Does not apply:** PTCs used only against dead shorts with a large margin.
- **Machine form:** `Device:Polyfuse` with `ihold_a`, `vmax_v`, `imax_a`. Blocker if
  V_max > `vmax_v`. Warning if load > 0.7 × `ihold_a` (or the card's derating at
  `ambient_max_c`), or if trip current exceeds the narrowest downstream trace's rating.
- **Status:** MISSING.

### T24. Resistor over its power or voltage rating
- **Failure:** a brown spot on the board, value drift, or an open after months. High-voltage
  divider resistors fail with no visible heat.
- **Physics:** power rating holds to 70 °C, then derates to zero near 155 °C. The voltage limit
  is separate and governs above V = √(P·R).
- **Numbers:** common thick film: 0402 1/16 W 50 V, 0603 1/10 W 75 V, 0805 1/8 W 150 V, 1206
  1/4 W 200 V (HIGH; some series differ). Design to 50-60 % of rated power (MEDIUM).
- **Does not apply:** high-power or high-voltage series (use the MPN); pulsed duty, where the
  average misleads in both directions.
- **Machine form:** for each resistor with known voltage on both nets, P = ΔV²/R; a resistor in
  series with an LED uses ΔV less V_F. Compare with the case table (E3). Blocker above rating,
  warning above 60 %; blocker if ΔV exceeds the working voltage. A pull-up counts at full ΔV,
  the worst case.
- **Status:** PARTIAL. `circuit_rules.py` checks one hand-entered LED resistor; the netlist rules
  check none.

### T25. Connector contact carrying more than its rating
- **Failure:** a melted JST or header on a motor or LED strip board, usually at a loosened
  crimp.
- **Physics:** contact heating is I²R in milliohms, and it rises as plating wears.
- **Numbers:** JST PH 2 A, XH 3 A, 2.54 mm header about 3 A per pin, USB-C VBUS 3 A total,
  micro-USB about 1.8 A, barrel jack 2.1 mm 2-5 A (MEDIUM; wire gauge dependent). Derate when
  several adjacent pins are loaded.
- **Does not apply:** currents shared over several pins; divide, but assume no perfect share.
- **Machine form:** declared current of the net / pins of that connector on the net, against a
  table keyed on footprint library name. The ground side must have at least as many pins as
  the supply side: warning. Compare return pins with the sum of all supplies.
- **Status:** MISSING.

## C. MCU and digital

### T26. Boot-strap pin loaded by something ordinary
- **Failure:** the board programs but does not start, starts only without the sensor plugged
  in, or never enters download mode. Often blamed on firmware for days.
- **Physics:** strap pins are sampled at reset against a weak internal pull of about 45 kΩ. An
  LED, a sensor's pull-up, a transistor base or a module's own pull wins.
- **Numbers (HIGH from memory; pin to the datasheet):**

| Part | Pins and level needed at reset |
|---|---|
| ESP32 | IO0 high to run; IO2 low or floating for download; IO12 low (high selects 1.8 V flash and it will not boot); IO5 and IO15 default high |
| ESP32-S3 | IO0 high to run; IO45 low for 3.3 V flash; IO46 low; IO3 selects the JTAG source |
| ESP32-C3 | IO9 high to run; IO2 high; IO8 high for download |
| ESP8266 | GPIO0 high, GPIO2 high, GPIO15 low |
| STM32 | BOOT0 low to run from flash |

- **Does not apply:** a button to ground on IO0 or IO9 is right; high-impedance inputs are
  harmless; modules with internal straps fused; loads powered only after boot.
- **Machine form:** table (E2) of symbol → pin name → level required. Compute the net's DC
  bias with all drivers high-impedance: resistor pulls, LED with resistor to a rail or ground,
  base-emitter path, plus the internal 45 kΩ. Blocker if the external path forces the wrong
  level with R < 45 kΩ; warning if an `output` pin that is active at reset, or a connector pin,
  shares the net. KiCad names these pins `IO0`, `IO2`, `GPIO15`, `BOOT0`.
- **Status:** PARTIAL. The ESP32-C3 card says in prose that IO8 and IO2 need pull-ups, and 7.4
  checks only that they are on some net, not at what level. Other modules have no card.

### T27. Reset or enable pin with no RC, or with a capacitor where a debugger lives
- **Failure:** ESP32 starts only after pressing reset. An AVR with UPDI or debugWIRE, or an
  SWD target, cannot be programmed because a capacitor loads the pin.
- **Physics:** a slow supply ramp releases the chip before the rail is valid, so reset must
  lag. Single-wire debug uses the same pin at up to hundreds of kbaud.
- **Numbers:** ESP32 EN: 10 kΩ and 1 µF is Espressif's usual value; the repo's C3 card says
  10 kΩ and 100 nF (HIGH that an RC is needed, MEDIUM on value). UPDI: no capacitor (HIGH).
  debugWIRE: no capacitor and pull-up ≥ 10 kΩ (HIGH). STM32 NRST 100 nF is fine (HIGH).
- **Does not apply:** a supervisor IC driving the pin; UPDI pins fused as plain reset.
- **Machine form:** `EN` of an `RF_Module:ESP*` part: require a resistor to its rail and a
  capacitor of 0.1-10 µF to ground, unless a supervisor drives it; warning. Pin `~{RESET}/PA0`
  on ATtiny 0/1/2-series and DA/DB parts: warn on a capacitor above 1 nF to ground.
- **Status:** PARTIAL. 7.5 can require support parts, but the ESP32-C3 card lists none.

### T28. Control input undefined until firmware runs
- **Failure:** motors twitch at power-up, shift-register outputs flash at random, an RS-485
  node jams the bus while its MCU boots, or SD and flash fight on a shared SPI bus.
- **Physics:** MCU pins are high-impedance in reset and while flashing. An enable driven only
  by the MCU floats for milliseconds to minutes.
- **Numbers:** 10-100 kΩ to the safe level (HIGH). The 74HC595 has no power-on clear, so `~{OE}`
  must be pulled high until the first latch (HIGH).
- **Does not apply:** parts with documented internal pulls (DRV8833 `~{SLEEP}` pulls down, which
  is safe; the Pololu A4988 board pulls `~{ENABLE}` down, which means enabled; both MEDIUM). An internal pull to the
  unsafe level still needs an external one.
- **Machine form:** table of input names whose floating state matters: `~{CS}`, `DE`, `~{RE}`,
  `~{OE}`, `OE`, `EN`, `~{EN}`, `CE`, `~{ENABLE}`, `~{SLEEP}`, `~{SHDN}`, `~{RESET}`. The net has
  only `bidirectional`, `tri_state` or connector members and no pull: warning. Pulled to the
  active level: style. Two or more `~{CS}`-bearing parts on one SCK net: each needs a pull-up,
  warning.
- **Status:** PARTIAL. 7.16 does this for MOSFET gates only.

### T29. Internal regulator pin misused
- **Failure:** an STM32F4 with no VCAP capacitor never runs. A CH340 with V3 left open at 5 V
  enumerates sometimes. An FT232 3V3OUT asked to power a radio browns out.
- **Physics:** these pins are outputs of tiny internal LDOs. They need a specified capacitor
  and have little spare current.
- **Numbers:** VCAP 2.2 µF each on F4, less on others (HIGH; ST AN4488, recalled, unverified).
  CH340 V3: 100 nF when VCC is 5 V, tied to VCC when it is 3.3 V (HIGH). FT232RL 3V3OUT 50 mA
  (HIGH). RP2040 VREG_VOUT: 1 µF, feeds DVDD (HIGH).
- **Does not apply:** package variants that expose the pin for an external core supply.
- **Machine form:** every `power_out` pin on a part outside the `Regulator*` and driver
  libraries: no capacitor to ground is a blocker for `VCAP*`, `VREG_VOUT`, `V3`, `VDDCORE`, else
  a warning. Any other part's `power_in` on that net: compare with `aux_out_max_a`. CH340: V3
  must be tied to VCC exactly when VCC is 3.3 V. Exclude motor-driver outputs, which are also
  `power_out`.
- **Status:** PARTIAL. 7.15 has the logic but limits it to `Regulator*` libraries.

### T30. Spare op-amp, comparator or gate left floating behind a no-connect flag
- **Failure:** the unused half of an LM358 oscillates or saturates, adds milliamps, heats the
  die and upsets the used half. A floating CMOS gate draws shoot-through current.
- **Physics:** an open-loop amplifier with drifting inputs swings to the rails or oscillates. A
  CMOS input near mid-supply turns both transistors on.
- **Numbers:** none needed. Op-amp: wire as a follower with + at a voltage inside its input
  range. Comparator: inputs to defined, different levels, output open (HIGH).
- **Does not apply:** MCU GPIO that firmware can configure; pins with internal pulls; grounding
  both op-amp inputs is common but still leaves offset deciding the output.
- **Machine form:** for `Amplifier_Operational` and `Comparator`: pins repeat as unnamed output,
  `-`, `+`. A unit with an unconnected input: warning. An op-amp unit with no path from output
  to `-`: warning. For `74xx` and `4xxx`: any `input` unconnected or no-connect: blocker. The
  unit grouping comes from the KiCad symbol.
- **Status:** PARTIAL. 7.3 accepts a reviewed no-connect list, which is how this passes.

### T31. A 3.3 V output does not reach a 5 V input's logic high
- **Failure:** WS2812 strips flicker or show wrong colours, and 74HC logic works on the bench
  and fails when warm. Nothing is damaged, so it looks like firmware.
- **Physics:** CMOS inputs need 0.7 × V_DD, which is 3.5 V at 5 V. A 3.3 V output works on
  typical margin, not guaranteed margin.
- **Numbers:** 74HC, WS2812B 0.7 × V_DD (HIGH; some newer WS2812 revisions state about 2.7 V,
  MEDIUM). 74HCT, 74AHCT, TTL-input parts 2.0 V (HIGH). 555 RESET is low, about 0.4-1 V.
- **Does not apply:** HCT or AHCT parts; receivers with a separate V_IO pin; open-drain lines
  with pull-ups to 5 V.
- **Machine form:** for each net with a driver at supply V_d and a receiver `input` at V_r:
  V_IH = card `vih_min_v`, else the family table (`74HC*`, `4xxx`, `WS2812*`, `SK6812*` = 0.7 V_r;
  HCT = 2.0). Warning if V_d,min − 0.1 < V_IH. Skip unknown families. Fix named in the finding:
  74AHCT1G125, or drop the receiver's supply.
- **Status:** MISSING. 7.19 tests only the opposite direction (too high).

### T32. Level translator used on the wrong kind of bus
- **Failure:** I2C through a TXB0104 sticks low or oscillates. A BSS138 shifter drawn backwards
  ties the two rails together through its body diode.
- **Physics:** TXB parts hold levels through about 4 kΩ, so a pull-up or an open-drain driver
  overpowers them. The BSS138 circuit depends on its source and gate being on the low side.
- **Numbers:** TXB: external pulls must be weaker than 50 kΩ (HIGH). TXS and TXB: V_CCA ≤ V_CCB
  (HIGH). BSS138: gate to low rail, source to low-side signal, pull-ups both sides. NXP AN10441
  (recalled, unverified).
- **Does not apply:** TXS parts on I2C, which have internal 10 kΩ pulls (strong external ones
  add up).
- **Machine form:** (a) `TXB*` symbol with an A or B pin on a net with an open-drain pin, an
  I2C name or a pull < 50 kΩ: blocker. (b) `TXB*` or `TXS*` with V(VCCA) > V(VCCB): blocker.
  (c) NMOS with G on rail V1, S and D on two signal nets pulled to V1 and V2: blocker if the
  source side is the higher rail; warning if either pull-up is missing. (d) `OE` pulled to a
  rail higher than VCCA: warning.
- **Status:** MISSING.

### T33. GPIO drives a relay, motor, buzzer or LED group directly
- **Failure:** the pin fades or the MCU resets when the load switches. It often works for a
  demo.
- **Physics:** the pin's transistor is about 25-50 Ω, and absolute ratings are per pin and per
  package. An inductive load also kicks back into the clamp diodes.
- **Numbers:** plan 10 mA per pin on most parts; RP2040 4-12 mA by setting; ATmega328P 40 mA
  absolute per pin, 200 mA total (HIGH). A 5 V relay coil needs 70-90 mA (HIGH).
- **Does not apply:** solid-state relay or optocoupler inputs with a resistor; piezo discs,
  which are capacitive (they need a series resistor instead).
- **Machine form:** a net joining an MCU or logic pin (`output`, `bidirectional`, `tri_state`)
  to a part from `Relay`, `Motor`, or `Device:Buzzer`/`Speaker` with no transistor between:
  blocker for relay and motor, warning for buzzer. LEDs: I = (V_OH − V_F)/R per pin, against
  `io_max_a` or 20 mA; also sum per package. The 74HC595 card's 70 mA total catches eight LEDs
  at 10 mA.
- **Status:** MISSING.

### T34. TX wired to TX
- **Failure:** the serial console is silent. If both are push-pull they fight at tens of mA.
- **Physics:** names are from each chip's own viewpoint, so TXD must meet RXD. Connector labels
  and modules are inconsistent about whose viewpoint they use.
- **Numbers:** none.
- **Does not apply:** a DCE device whose pin names state the host's viewpoint (some GPS and
  modem modules); chips with a GPIO matrix, where any pin can be either.
- **Machine form:** extend 7.12's roles with TXD/TX and RXD/RX. Two parts whose pins on one net
  both resolve to TX only: blocker when both are `output`, warning when a name is multiplexed
  (`IO21/TXD`) or the other side is a labelled connector. Same for RX to RX, where nothing
  drives.
- **Status:** PARTIAL. 7.12 covers SDA/SCL, D+/D− and MOSI/MISO only. ERC catches only
  `output` to `output`.

## D. Analog

### T35. Op-amp asked to work outside its input or output range
- **Failure:** readings clip or stick near one rail. A TL072 on a single 5 V supply hardly
  works at all.
- **Physics:** the input stage needs headroom to one or both rails, and so does the output.
  "Single supply" and "rail to rail" are different claims, and output is not input.
- **Numbers:** LM358 input 0 to V+ − 1.5 V (−2 V over temperature), output high V+ − 1.5 V
  (HIGH). TL07x input from about V− + 3 to 4 V, with phase reversal below (HIGH). MCP6002 is
  rail to rail both ways within tens of mV (HIGH). An LM358 output near ground can sink only
  about 50 µA there (MEDIUM).
- **Does not apply:** inverting stages, whose inputs sit at a fixed bias; AC-coupled stages
  biased to mid-range.
- **Machine form:** card or table facts `vicm_min_offset_v`, `vicm_max_offset_v`,
  `voh_offset_v`. With a known or declared signal range on the `+` net, warn if it leaves the
  window. Without one, two safe subsets: a follower whose input is a named rail; and a part
  needing ≥ 3 V headroom on a total supply under 7 V, which is a warning by itself.
- **Status:** MISSING.

### T36. Op-amp driving a capacitor or a cable
- **Failure:** the buffer that feeds an ADC filter, a shielded cable or a reference pin
  oscillates at 100 kHz to a few MHz. A multimeter shows a small DC error.
- **Physics:** output resistance and load capacitance add a pole inside the feedback loop. A
  follower has the least margin.
- **Numbers:** many general-purpose parts are safe to only 50-200 pF at unity gain (HIGH).
  10-100 Ω outside the loop usually cures it (HIGH).
- **Does not apply:** parts specified for any capacitive load; capacitors behind a resistor;
  integrators, where the capacitor is from output to `-`.
- **Machine form:** net of an op-amp output pin with a capacitor to ground above
  `cload_max_f` (default 100 pF) directly on it: warning at gain 1 (output tied to `-`), style
  otherwise.
- **Status:** MISSING.

### T37. ADC pin fed from a high resistance, or above its range
- **Failure:** battery readings are 5-20 % low, depend on the previous channel, or stick at
  full scale. A wrong divider corner exceeds the pin rating at maximum battery.
- **Physics:** a sampling ADC charges a small capacitor in microseconds through the source
  resistance. A capacitor on the pin supplies that charge instead.
- **Numbers:** ATmega328P is specified for sources up to about 10 kΩ (HIGH). For N bits,
  C_ext ≥ 2^N × C_sample; 12 bits and 8 pF give 33 nF, so 100 nF is right (HIGH). It must also
  recover between samples, about 9·R·C for 12 bits. ESP32 full scale at maximum attenuation is
  roughly 2.5-3.1 V and non-linear at the top (MEDIUM).
- **Does not apply:** buffered inputs; delta-sigma parts with a stated impedance; long
  programmable sample times.
- **Machine form:** find a net with a resistor to a rail, a resistor to ground and an MCU pin.
  R_th = R1‖R2. Warn if R_th > 10 kΩ with no capacitor ≥ 10 nF on the net. V_pin = V_max ·
  R2/(R1 + R2): blocker above the pin's supply + 0.3 V, warning above `adc_fs_v`. This also
  matches feedback and reset dividers, so require a declared analog role or an `ADC` pin name.
- **Status:** MISSING. `circuit_rules.py` has a divider-loading test with hand-entered numbers.

## E. Switching and loads

### T38. MOSFET threshold mistaken for its turn-on voltage
- **Failure:** the FET "switches" but gets hot, and the load sees less voltage. Fails when
  warm, or with another batch.
- **Physics:** V_GS(th) is where 250 µA flows. R_DS(on) is guaranteed only at the gate voltages
  the datasheet lists.
- **Numbers:** IRF540N and IRFZ44N are specified at 10 V only; IRLZ44N at 4-5 V; 2N7002 at 5
  and 10 V, V_th up to 2.5 V; AO3400A at 2.5 V and BSS138 at 4.5 V (2.75 V for some makers)
  (HIGH except the last, MEDIUM).
- **Does not apply:** milliamp loads, where 2N7002 at 3.3 V is common and works; compute the
  current. Gate drivers.
- **Machine form:** gate drive V_g = supply of the driving pin, less any divider formed with
  the gate pull-down. Warn if V_g < the lowest V_GS with a guaranteed R_DS(on)
  (`vgs_rated_min_v`), blocker if V_g < V_th,max. Table for about 20 common parts. Generic
  `Q_NMOS_GSD` with no MPN: "insufficient information", which itself is useful. With load
  current: P = I²·R_DS(on)·1.5 for temperature.
- **Status:** PARTIAL. `circuit_rules.py` compares hand-entered drive with threshold + 1 V, a
  weaker test; nothing derives it from the netlist.

### T39. BJT base without a resistor, or with too little base current
- **Failure:** without the resistor the GPIO is clamped to 0.7 V and pin or base is
  overloaded. With too large a one, the transistor never saturates and burns.
- **Physics:** the base-emitter junction is a diode. Current gain in saturation is about 10-20,
  not the datasheet's 100-300.
- **Numbers:** R_B ≤ (V_OH − 0.7)/(I_C/10) for a relay-class load, /20 for light loads (HIGH).
  For 3.3 V and 80 mA: 325 Ω, and 8 mA from the pin; past that, use a FET.
- **Does not apply:** emitter followers, where the emitter resistor limits current; digital
  transistors with built-in resistors (`*_BRT`, DTC/PDTC); ULN2003 inputs; the ESP auto-reset
  pair; current mirrors.
- **Machine form:** pin `B` on a net with an IC `output` or `bidirectional` pin and the emitter
  on ground (NPN) or a rail (PNP), no resistor in series: blocker. With R_B and a load current
  that is declared or computed from the collector load: forced gain above 30 warns.
- **Status:** MISSING.

### T40. Inductive load with no clamp, or the clamp backwards
- **Failure:** transistors die after minutes to weeks, MCUs reset when a relay opens. A
  reversed diode is a dead short across the supply when the switch closes.
- **Physics:** V = L·di/dt. The current must have somewhere to go when the switch opens. A
  plain diode is safe but slows relay release; a Zener clamp releases faster.
- **Numbers:** the diode carries the full coil current at first (HIGH). 1N400x is fine for
  relays but its ~2 µs recovery is too slow for PWM above a few kHz; use a Schottky or fast
  diode (HIGH). ULN2003 needs `COM` tied to the coil supply, and drops about 1 V (HIGH).
- **Does not apply:** drivers with internal clamps (DRV8833, A4988); avalanche-rated FETs used
  on purpose; AC coils; loads that connect off-board through a connector (nobody can tell, so
  ask for a declaration). A FET's body diode is not a flyback diode for a low-side switch.
- **Machine form:** for each coil (`Relay` coil pins from a table since KiCad leaves them
  unnamed, `Motor`, `Device:L` outside a converter, declared inductive connector) with one end
  on a rail and the other on a collector or drain: require a diode with K on the rail and A on
  the switched net, or a Zener or TVS across the switch. Missing: blocker. Reversed: blocker.
  `1N400*` with a PWM-declared gate: warning. `ULN200*` with an inductive load and `COM` not on
  the coil rail: blocker.
- **Status:** PARTIAL. `circuit_rules.py` has a hand-set `flyback_diode_present` flag. 7.10
  explicitly accepts a coil as a load and does not look for the diode.

### T41. Motor energy pumped back into the supply
- **Failure:** the driver or everything on the rail dies when the motor brakes or a stepper is
  back-driven. A stepper driver dies at first power-up from T01's ringing.
- **Physics:** braking returns kinetic and inductive energy to VM. If the source has a diode or
  a regulator that cannot sink, the capacitor takes all of it.
- **Numbers:** V2 = √(V1² + 2E/C) (HIGH). Pololu asks for ≥ 47-100 µF electrolytic across VMOT
  on A4988 boards (HIGH). Keep it rated ≥ 1.5 × VM.
- **Does not apply:** direct battery supply, which absorbs it (unless a PMOS or diode blocks
  it); coasting drives.
- **Machine form:** `Driver_Motor` part: VM or VMOT net needs ≥ 47 µF of electrolytic or
  polymer: warning. If a series diode or reverse-blocking element is upstream and no TVS is on
  VM: style, "where does braking energy go?".
- **Status:** MISSING.

### T42. Same part name, different pinout
- **Failure:** every transistor or regulator is rotated in effect. Netlist, ERC and DRC are all
  consistent with a wrong assumption.
- **Physics:** pin order belongs to the exact MPN and package, not to the family name.
- **Numbers:** in KiCad's symbols 2N3904 and PN2222A are 1 = E, 2 = B, 3 = C, but BC547 is
  1 = C, 2 = B, 3 = E. P2N2222A (onsemi) is C-B-E (HIGH). SOT-23 and SOT-89 LDOs exist in two or
  three orders under similar numbers. SOT-223 1117 tabs are VOUT, not ground (HIGH). Generic
  symbols encode the order in their name (`Q_NPN_BEC`, `Q_NMOS_GSD`).
- **Does not apply:** exact-MPN symbols whose card was reviewed.
- **Machine form:** a generic transistor symbol (`Device:Q_*`, `Transistor_*:Q_*`) or bare
  regulator family with no exact MPN and card: warning "pinout unconfirmed". With a card:
  compare number-to-name maps. For SOT-223: the tab pad's net must equal pin 2's net and must
  not be ground for a 1117.
- **Status:** PARTIAL. 7.4 and law 2 cover parts that have a card; nothing flags one without.

## F. LEDs and batteries

### T43. LED with no resistor, a shared resistor, or no headroom
- **Failure:** burnt or unequal LEDs. A blue or white LED at 3.3 V that is bright on one board
  and invisible on the next.
- **Physics:** LED current is exponential in voltage. With little voltage across the resistor,
  spread in V_F decides the current. Parallel LEDs on one resistor split by V_F, and one hogs.
- **Numbers:** V_F at few mA: red 1.8-2.1 V, yellow 2.0-2.2 V, old green 2.1 V, modern green,
  blue and white 2.7-3.3 V (HIGH). Want ≥ 0.5 V, preferably 1 V, across the resistor (MEDIUM).
  Modern LEDs are bright at 1-2 mA. Reverse limit is about 5 V, which matters for back-to-back
  or multiplexed LEDs (HIGH).
- **Does not apply:** constant-current drivers (their pins are current sinks); addressable LEDs;
  backlight modules with internal resistors; Charlieplexing and matrices, where the resistor is
  elsewhere in the path.
- **Machine form:** from the LED's A and K nets, walk to the rail and to ground or a driver pin.
  No resistor on either side and no part flagged `current_sink`: blocker. Two LEDs with both A
  and K nets in common: warning. I = (V − ΣV_F(colour))/R at V_min and V_max with V_F spread:
  blocker above 30 mA, warning if I_max/I_min > 3. Colour comes from the value text; without it
  give the no-resistor test only.
- **Status:** PARTIAL. 7.1 checks polarity in declared strings; `circuit_rules.py` checks one
  hand-entered resistor.

### T44. Battery drained by parts that do nothing
- **Failure:** a sleep current of 10 µA in the datasheet, and a battery flat in a week.
- **Physics:** regulator ground current, dividers, pull-ups held low and power LEDs run all the
  time.
- **Numbers:** AMS1117 5 mA typical, so 1000 mAh lasts 8 days (HIGH). A 100 kΩ + 100 kΩ divider
  on 4.2 V: 21 µA. A power LED: 1-3 mA. A 10 kΩ pull-up held low at 3.3 V: 330 µA. TP4056
  drains about 2 µA or less from the cell when unplugged (MEDIUM). Target for a year on
  1000 mAh: < 100 µA.
- **Does not apply:** boards with a hard power switch, or recharged daily.
- **Machine form:** only when a battery and a target life are declared. Sum over always-on rails:
  every R path from rail to ground, LEDs with resistors to ground, `iq_a` from cards. Report
  hours = capacity / sum, ranked by contributor. With no declared life: report as information.
- **Status:** MISSING.

### T45. Primary coin cell charged by the board
- **Failure:** a CR2032 swells, leaks or bursts.
- **Physics:** lithium primary cells must not be charged. Common RTC module boards feed VBAT
  from VCC through a resistor and diode, meant for a LIR2032. A leaky Schottky in an OR circuit
  does the same slowly.
- **Numbers:** the well-known ZS-042 DS3231 module uses 200 Ω and a diode (HIGH). UL practice
  asks for two independent blocks, such as diode plus resistor, in some cases (MEDIUM). BAT54
  leakage reaches µA to tens of µA when hot (MEDIUM).
- **Does not apply:** LIR2032, ML2032 and supercapacitors, which are meant to be charged; RTC
  chips with internal reverse-charge protection connected straight to the cell.
- **Machine form:** a `Device:Battery*` or coin-holder footprint whose value matches `CR\d+` or
  `BR\d+`. Any DC path from a rail that can be higher than the cell to its `+`, through
  resistors or forward diodes: blocker. A single Schottky facing the right way: style.
- **Status:** MISSING.

## Ranking

Score = probability on small hobby and prototype boards × damage × how deterministic the check
can be, each 1-5. The scores are the author's judgment, not measurements. Only MISSING and
PARTIAL items are ranked, and "deterministic" assumes the inputs in E1-E5.

| Rank | Item | P | D | T | Score | First version to build |
|---|---|---|---|---|---|---|
| 1 | T40 inductive clamp missing or reversed | 4 | 5 | 4 | 80 | Relay and motor symbols, plus ULN200x COM |
| 2 | T26 boot-strap pin loaded | 4 | 4 | 5 | 80 | Table for five MCU families |
| 3 | T08 high-side switch cannot turn off or on | 4 | 4 | 5 | 80 | PMOS from a lower-voltage pin |
| 4 | T28 control input undefined at boot | 5 | 4 | 4 | 80 | Extend 7.16 to named inputs and chip selects |
| 5 | T05 two supplies on one net | 4 | 5 | 4 | 80 | Regulator output against connector VBUS |
| 6 | T09 feedback divider against rail voltage | 3 | 5 | 5 | 75 | Card `vref_v`; warn if absent |
| 7 | T06 reverse-polarity PMOS backwards or unclamped | 3 | 5 | 5 | 75 | Orientation needs no card |
| 8 | T43 LED without a usable resistor | 5 | 3 | 5 | 75 | No-resistor and shared-resistor tests |
| 9 | T38 gate drive below rated V_GS | 4 | 4 | 4 | 64 | Table of about 20 common FETs |
| 10 | T39 BJT base resistor missing or too large | 3 | 4 | 5 | 60 | Missing-resistor test |
| 11 | T33 GPIO drives a coil, motor or LED group | 3 | 4 | 5 | 60 | Relay and motor on an IC pin |
| 12 | T31 3.3 V driver into a 0.7 V_DD input | 4 | 3 | 5 | 60 | 74HC, 4xxx and WS2812 families |

Just below the line: T01 hot-plug ringing (48), T02 LDO ESR (48), T29 internal regulator pins
(48), T14 charge current (45), T18 back-powering (45), T24 resistor ratings (45). T29 is nearly
free, because it only widens 7.15. T18 and T16 move up once E1 exists.

Suggested order: E2 with E4, then ranks 1-4 and 7-12, which need little else. E1 follows, with
ranks 5 and 6 and then T16 and T18.

## What should not be a check

All twelve ranked items should be checks. These kept items should not be, or only in part:

- **T36 op-amp stability:** report the direct capacitor as style. A pass or fail on phase margin
  needs a model the netlist does not hold; use ngspice.
- **T17 bead and LC resonance:** compute and print f0; do not judge. Bead inductance is seldom
  known, and most flagged boards would work.
- **T22 TVS clamp against absolute maximum:** print both numbers. A strict rule would reject
  nearly every sound 5 V USB design.
- **T20 electrolytic life:** a calculator output, not a gate, because hot-spot temperature is a
  guess before a thermal result exists.
- **T41 braking energy:** check the bulk capacitor and ask the question. Inertia is unknown.
- **T44 battery drain:** a report. It is a gate only when the owner has declared a life target.
- **T35 op-amp range:** check only the two safe subsets listed there.
- **T03 capacitor bias loss:** never a blocker from a generic table, only from the maker's curve
  for the exact MPN.
- **T15 pack protection and T13 load sharing:** ask for a declaration; the netlist cannot see
  inside a battery pack or know the usage pattern.

## Everything brainstormed

Kept items came from this longer list. Several were merged, so a kept item may stand for two or
three raw ideas.

**Kept:** T01-T45 above.

**Merged into a kept item**

| Raw idea | Went to |
|---|---|
| Load-switch inrush; radio burst; coin-cell pulse | T19 |
| Boost LED driver with open string | T10 |
| Default 500 mA budget on USB | T12 |
| NMOS or NPN high-side follower | T08 |
| Series Zener on PMOS gate | T06 |
| SPI chip-select pull-ups; RS-485 DE at boot; shift-register OE; floating enable | T28 |
| UPDI or debugWIRE pin with reset capacitor | T27 |
| Slow 1N400x at PWM; ULN2003 COM; relay release time | T40 |
| BSS138 shifter orientation | T32 |
| Blue or white LED at 3.3 V; parallel LEDs; reverse voltage in a matrix | T43 |
| Programmer header powering the board | T05 |
| Charger heat | T14 |
| Divider leaking into an unpowered MCU | T18 |
| Electrolytic life | T20 |
| LM317 minimum load; TL431 capacitor band | T21 |

**Already covered by the repo, so dropped**

| Raw idea | Rule | Status |
|---|---|---|
| One shared CC resistor on USB-C | 7.8 | COVERED |
| I2C pull-ups missing, too strong, or in parallel | 7.9 | COVERED |
| Open-drain output with no pull-up | 7.10 | COVERED |
| Crystal load capacitors wrong | 7.11 | COVERED |
| Capacitor voltage margin and reversed polarity | 7.13 | COVERED |
| Class 2 ceramic in timing or filter | 7.14 | COVERED |
| Missing decoupling | 7.15 | COVERED, with the gaps listed at the top |
| MOSFET gate floating in reset | 7.16 | COVERED, with the gaps listed at the top |
| AC-coupled input with no DC bias | 7.17 | COVERED |
| Pull-up to a higher rail than the reader allows | 7.19 | COVERED |
| Linear regulator overheating | 7.21 | COVERED |
| Buck inductor saturation and catch-diode rating | 7.22 | COVERED |
| Rail load above regulator rating | 7.23 | COVERED |
| Reversed LED in a string | 7.1 | COVERED |

**Dropped as too rare, too soft or trivia**

| Raw idea | Status | Why dropped |
|---|---|---|
| Comparator without hysteresis | MISSING | Often deliberate; needs signal slew. Good reviewer question |
| Optocoupler gain at low current and with age | MISSING | Real, but needs gain bins and design intent |
| Bipolar 555 supply current spike | MISSING | Cured by the decoupling 7.15 asks for |
| Soft start into very large output capacitance | MISSING | Needs current-limit behaviour not on a card |
| Multi-rail power sequencing | MISSING | Rare on these boards; most hobby parts tolerate any order |
| ESD array VBUS pin on the wrong rail | MISSING | Uncommon; 1.4 is the better place |
| Unprotected GPIO on a connector | PARTIAL (1.4) | Would flag nearly every internal header |
| Relay contact wetting current | MISSING | Application question, not a netlist one |
| Button discharging a capacitor directly | MISSING | Low damage in practice |
| Bridge-tied audio output grounded at a jack | MISSING | One part family; good card note |
| Resistor-divider mid-supply with no buffer | MISSING | Depends on load current; reviewer question |
| MLCC microphonics in audio | MISSING | Matters in few designs |
| MOSFET safe operating area in linear mode | MISSING | Needs a curve |
| 32 kHz crystal drive level and ESR margin | MISSING | Needs MCU oscillator data; usually a layout or part choice |
| Mains X-capacitor bleeder; MOV before fuse | MISSING | Mains designs already require qualified review |
| Thermistor self-heating | MISSING | Small error at usual 10 kΩ values |
| Current-sense amplifier common-mode range | MISSING | Same method as T35; add when a card exists |
| Fuse blown by repeated inrush | MISSING | Needs I²t data; rare below 2 A |
