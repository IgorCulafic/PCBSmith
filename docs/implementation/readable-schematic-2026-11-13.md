# Automatic readable schematics — November 13, 2026

User request: schematics like the E30 antenna-driver reference — segmented by
function, titled, explained, with real wiring — produced automatically.

## What exists now

`schematic_autolayout.py` takes the circuit (parts, pins, nets) and a short
`ReadableSheet`: which parts form each functional block, a title and an
explanation, and which nets are supply and ground rails. Everything geometric
is computed:

- **Placement.** The part with the most pins is the block's hub. Each other
  part is placed off the hub pin it shares a net with. A part with one pin on a
  rail is drawn vertical, supply up and ground down, hanging from its node
  (pull-ups above, shunt capacitors below); series parts sit in line beyond
  them. Rail-to-rail parts (bypass capacitors) form a row to the side. A free
  position is searched so bodies, reference/value text and rail markers never
  overlap.
- **Wiring.** Every signal net inside a block is wired by a shortest-path
  orthogonal router that may not touch any other net. If no such path exists
  the net falls back to labels, which is always electrically correct.
- **Names.** Each connected piece of wiring carries exactly one label, so the
  canonical net names survive and nets shared between blocks join by name.
- **Rails** are a small bar or ground mark plus an ordinary local label. A
  KiCad power symbol was deliberately not used: it would rename the net
  globally and break parity with boards whose nets are local.
- **Sheet.** Each block frame is sized to its notes and circuit; blocks are
  packed in rows on A4, or A3 if needed; the title block is filled.

`readable_schematic.py` writes the KiCad file from a `NativeProjectSpec`,
exports KiCad's own netlist and compares it with the circuit pin for pin.
`tools/render_readable_schematic.py` adds native ERC, SVG, PDF and a preview.

## Proof

`deliverables/LogicBridge-Readable-Schematic-2026-11-13/` — LogicBridge's
circuit (15 parts, four blocks: power input, astable timer, status LED, ground
plane probes). KiCad netlist matches the design spec exactly; every signal net
is wired, none fell back to labels; ERC has no electrical finding. The preview
was viewed. This is a review copy: the delivered LogicBridge project, board
and job are unchanged, and this schematic is not the one bound to that board.

ERC reports 19 warnings of two library-configuration types, because a
stand-alone copy carries no table for the board's footprint libraries. They
say nothing about the circuit and are counted separately in `summary.json`.

Two render iterations were needed. The first was electrically correct but had
a looping timing wire, labels written over parts, and connectors rotated so
their text collided; the placement order, label placement and single-pin
orientation rules were changed after looking at it.

## Tests

`tests/unit/test_schematic_autolayout.py` (8, no KiCad): connectivity rebuilt
from the emitted geometry equals the circuit for each block; no point belongs
to two nets; one label per connected piece; no overlapping parts or text; rail
orientation; no-connect handling; determinism; packing; input validation.

## Verification

Standard verification, final tree: six gates pass, **4957 tests, 0 failures,
50 skips** (725 s). Two earlier full runs of the same tree failed with 2 and 3
tests respectively; every failure was a Windows `PermissionError [WinError 5]`
or missing temporary file in routing/readiness tests unrelated to this change,
and a different set failed each time. Those two runs kept their temporary
files under a newly assigned session temp folder; the passing run used the
folder of the six earlier clean runs. One pass and two failures do not prove
the folder is the cause. Treat it as an open environment flake, not as fixed.

## Second step, same day: workflow default and a larger circuit

**It is now the schematic `prepare_native_project` writes.** A specification
gets the readable sheet unless its author positioned the schematic by hand
(`power_flag_positions`, a part rotation or reference/value position, an
October `schematic_presentation`, or `schematic_style: "labelled-stubs"`).
Hand-placed specifications are drawn exactly as before, so every existing
specification that carries such positions keeps its old drawing. Two optional
specification fields were added; both are omitted from the serialized
specification when unused, so existing specification identities are unchanged:

- `readable_sheet` — authored blocks, titles and explanations.
- `schematic_style` — `"labelled-stubs"` opts out.

Preparation writes `schematic-layout.json`: the style used, whether blocks
were authored or derived, the paper size, any net drawn with labels only, and
the block frames. If the automatic layout cannot place a design that has no
authored sheet, preparation falls back to labelled stubs and records the
reason there; an authored sheet that cannot be laid out is an error. The
existing native netlist closure still decides whether preparation passes.
`schematic_at` is still required and is used only by the fallback.

**Blocks are derived when nobody wrote them** (`derive_sheet`). Every part
with three or more pins leads a block. A two-pin part joins the leader it
reaches through the fewest signal nets; between equally near leaders the one
with fewer pins wins, so a base resistor belongs to its transistor and not to
the counter that drives it. A part that touches only supply rails joins the
IC it sits nearest on the board. Supply connectors and what sits beside them
form the power-entry block. A circuit with no such leader gets one block per
connected group. Block titles and explanations are the `role` text already
recorded for each part, and page notes get their own frame. Nothing is
invented: a part without a role says "no role recorded".

**Larger circuit.** `deliverables/Cornerstep-Readable-Schematic-2026-11-13/`
is the 32-part, 88-pin Cornerstep sequencer (555 clock, CD4022 counter, four
transistor LED drivers, reset switch) with no authored sheet. It derived seven
blocks that match how a person would describe the design. KiCad's netlist
matches the specification, all 25 signal nets are wired, and ERC has no
electrical finding. Three renders were needed and each was viewed.

What the larger circuit found, all now fixed and tested:

- **A real short.** On the two-pin supply header the +5V and GND marks were
  drawn across each other. KiCad's netlist comparison caught it; the drawing
  code had silently let one net overwrite another. Drawing now refuses to
  touch another net, a rail mark picks a free side or falls back to a plain
  label, and only true two-terminal parts are rotated to suit the rails.
- Crosses floating beside the counter: the symbol's own undrawn
  "not connected" pins no longer get a no-connect mark.
- Two resistors on one transistor base were drawn in a line, which read as a
  series chain; parts sharing a pin now fan out side by side.
- Net names ran outside the block frame; frames now include them.
- Power flags were drawn on top of the connector; the flagged pin now gets a
  longer wire and the flag points away from the neighbouring rail.

LogicBridge's review copy was re-rendered with the final engine and its
authored sheet; same result as before (netlist match, all nets wired, no
electrical ERC finding). The first render is no longer in the deliverable.

Tests: `tests/unit/test_readable_schematic_default.py` (8). Six run without
KiCad: block derivation, a circuit with no IC, the header short regression,
electrical exactness of every derived block, flag and notes placement, and
unchanged specification identity. Two run real KiCad through the normal
preparation step: the default drawing must pass netlist closure with a
completely silent ERC, and the fallback must record its reason.

## Third step, same day: one connected circuit, split by rectangles

The user compared the result with the reference again: there, most of the
circuit is drawn as one connected schematic, the rectangles are drawn around
parts of it, and the notes are prose. The second-step output was separate
islands joined only by net names, with a parts list for notes. Changed:

- **Signal flow.** A block that drives a net (an output pin) is placed in a
  column to the left of the blocks that receive it; feedback paths are
  ignored for ordering. Columns fill top-down. Block titles sit above their
  frame, as in the reference.
- **Wires between blocks.** After the blocks are placed, every signal net that
  appears in two to five places is joined by a real wire routed on the sheet.
  The wire prefers the space between frames (running through an unrelated
  block costs extra) and may cross another net only at right angles through
  the middle of a plain straight run. It may not pass through a corner, a
  junction, a wire end, a pin, a rail mark, or any point that carries another
  net's name. KiCad does not connect wires that merely cross, and the native
  netlist comparison checks the result. The net is then named once, on the
  new wire; the short tails that only held a name are removed. A net that
  cannot be joined within the length limit keeps its names, which is normal
  drafting practice for far connections and is always exact.
- **Prose notes.** Derived notes are sentences built from the recorded part
  roles, followed by facts worked out from the circuit and a sentence saying
  where the block's signals come from and go to. Two facts are recognised so
  far: a 555-style astable (period, frequency and duty from the actual
  resistor and capacitor values) and an LED series resistor (current from the
  supply voltage in the rail name, with VF stated as an assumed 2 V). A value
  that cannot be read removes the sentence; nothing is guessed. On Cornerstep
  the computed period is 464 ms, which matches the 0.464 s the designer had
  written in the page notes by hand.

Result: Cornerstep has all nine inter-block nets (CLOCK and COUNT0 to COUNT7)
drawn as wires across four columns; LogicBridge has OUT wired from the timer
to the LED block. Both still match the specification in KiCad's netlist, with
no electrical ERC finding and no net left to labels. Both deliverable folders
were regenerated with this engine and viewed. Rendering Cornerstep takes
about 15 seconds, most of it the inter-block routing.

Tests now: `test_readable_schematic_default.py` has 11. Added: a wire crosses
another net only straight through a plain run; it never passes through a
corner, junction, wire end or pinned point; the computed 555 and LED figures
are checked against hand arithmetic and disappear when a value is unreadable.
The live preparation test now requires the fixture's CLOCK net to be wired
between blocks and still demands a silent ERC.

Standard verification on the final tree of this step: six gates pass, **4968
tests, 0 failures, 50 skips** (1100 s). An earlier run the same afternoon
reported two failures; it overlapped with edits to the layout engine and both
failures were that mid-edit mismatch, so it is not a result for any tree. No
Windows temporary-file failure occurred in either run; the flake described
above remains unexplained.

## Limits — read before relying on it

- Proven on two circuits, 15 and 32 parts, both through-hole logic. Nothing
  with a microcontroller, a bus, or a block with dozens of satellites has been
  tried. Multi-unit symbols such as gate packages are still rejected by the
  symbol resolver.
- Different-net wires never cross. Neither circuit needed a label fallback,
  but denser blocks will.
- Derived blocks follow connectivity, not intent. Every transistor leads its
  own block, so an H-bridge would come out as four blocks; an authored
  `readable_sheet` is the remedy. Derived prose is only as good as the
  recorded part roles; it reads plainly but not like an engineer's summary.
- Wires between blocks follow frame edges closely in places and a bundle of
  eight leaves the counter block as eight separate wires, not a drawn bus.
  Rails are still a mark plus a name at every pin; ground marks carry the
  text "GND", which the reference does not need because it uses power symbols.
- Only two circuit facts are recognised. Truth tables, filter corner
  frequencies, timer delays and the like appear only when a person writes
  them in an authored sheet.
- No existing board was re-prepared. The new default has been exercised
  through preparation only on the test fixture; the first real board to use
  it is still ahead. Every older specification that carries hand positions
  keeps the labelled-stub drawing.
- Three schematic owners still exist (this engine, October's
  `schematic_presentation`, July's `reader_schematic`).
- Label and marker text positions are estimated from character counts, not
  measured glyphs.

## December 11: first run across every existing board specification

The engine had only ever drawn two circuits. It was run, with derived blocks,
over 19 distinct native specifications already in `outputs/` (4 to 49 parts;
coupons, passive filters, LED boards, timers, the transistor multivibrators).
Every drawing matched its specification in KiCad's netlist. Looking at the
renders found four defects, now fixed and tested:

- **A wrong number in the notes.** `2k2`, `4k7`, `2R2` and `4u7` were read as
  2 k, 4 k, 2 Ω and 4 µ. OrbitLeaf's notes said its 2.2 kΩ resistors were 2 kΩ
  and gave 1.5 mA instead of 1.36 mA. Values are now read exactly or not at
  all (`1N4148` is no longer read as 1).
- **A wrong statement in the notes.** Any resistor from the supply to either
  LED pin was called the resistor that sets the LED current. On OrbitLeaf the
  47 kΩ collector pull-up was reported as limiting six LEDs to 63.8 µA. Only a
  resistor in series (the node between them carries nothing else) is now
  reported, and no figure is given when the rail is not above the assumed 2 V.
- **Ground drawn as wires on passive boards.** Rails were taken only from
  `driven_power_nets`, which is empty on boards with no supply. QuadLeaf's four
  RC channels came out as one block tangled together by its ground wire, with
  a 0.0127 mm dangling wire that failed ERC. Nets named like a ground or a
  fixed supply (`GND`, `AGND`, `+5V`, `3V3`) are now rails; QuadLeaf is four
  clean channel blocks and the stray wire is gone. The same change cleaned
  PowerTrace, AttenuLeaf, DuoFilter, LaserStep2 and DualLaser2.
- **Identical titles.** Repeated stages all carried the same title ("Npn
  switch" twice, "Force left" four times). A repeated title now names its
  leading part.

After the fixes 18 of 19 pass with no electrical ERC finding. DualLaser1 still
exits non-zero: its three registration pads are deliberate single-pin nets and
KiCad reports each label as isolated. That is a correct drawing judged by a
rule that does not fit it; the render tool needs a declared-single-pin
allowance rather than a blanket pass. Not changed.

Seen in the renders and not fixed:

- Derived prose repeats role slugs: "J1 (1mm force-left) is the force-left",
  "C1 is the film-lowpass-capacitor-10percent". Titles built from slugs read
  badly ("Filter resistor 1percent (R1)").
- Derived sheets leave Date and Rev empty in the title block.
- Paper choice is erratic: QuadLeaf fills a quarter of an A3 sheet.
- Net names sit on top of wires in places (CLOCK on Cornerstep, OUT on
  LogicBridge), and power-flag marks overlap the GND text at supply pads.
- Blocks keep a tall empty band between the notes and the circuit.
- Still nothing with a microcontroller, a bus or a multi-unit symbol.

Tests: `test_readable_schematic_default.py` gained 15 cases (value reading,
series-only LED statement, distinct titles, rail names).

### First microcontroller-class trial (synthetic, same day)

`outputs/readable-schematic-trials-2026-12-11/` holds a made-up 26-part
ATmega328P breakout (regulator, crystal, reset, ISP/I2C/UART headers, three
LEDs) written only to stress the layout; it is not a design and has no board.
Result: KiCad's netlist matches, ERC has no electrical finding, eight nets are
wired between blocks, 13 s. The drawing is correct and not yet good:

- The 28-pin symbol has all its signals on one side, so the crystal, button
  and three LED chains are stacked beside each other with wires looping
  around them. One-hub-then-satellites placement does not scale to an IC
  whose satellites outnumber the space beside its pins.
- Text collides at closely spaced rail pins: "+5V" over "+5V" on VCC/AVCC,
  "+5V" over "GND" on the I2C header, the ISP header's reference and value
  under its net names.
- Supply parts land in the wrong block: the regulator's capacitors sit in
  "Power Input", the regulator sits alone, and the MCU's decoupling capacitors
  joined the programming header (nearest on the trial's arbitrary board
  positions; nearest-on-board is a weak rule when two candidates share a rail).
- Wires between blocks run through other blocks' frames.
- `schematic-layout.json` listed BTN both as "labels only" and as "wired
  between blocks"; the two lists are not mutually exclusive as their names say.

The same folder keeps the before-and-after evidence for three of the 19
existing specifications and the full batch log.

### Second pass, same day: prose, grouping and large symbols

Changed after the trial above, each with a test:

- **Prose.** Role slugs are written as words ("film lowpass capacitor 10 %").
  Parts sharing a role and value share one phrase ("R1 and R2 (2k2) each serve
  as led current limit"). A value that already states the role is not
  repeated ("J1 is 1mm force-left").
- **Titles.** A passive network with no leading part is titled by its nets
  ("IN1 and OUT1", "POWER_1MM") instead of by one passive part's role.
  Ground-only pads are titled "Ground Connections", not "Power Input".
- **Supply parts.** A rail-to-rail capacitor joins the part whose supply pin
  it hangs on, including a three-pin regulator, and never a signal connector.
  On the trial the regulator now has its two capacitors and the MCU its three.
- **Large symbols.** When three or more loaded pins sit at pin pitch on one
  side of the block's main part, the parts they lead to are fanned out along
  that side with room for the wires to step across. On the trial each LED
  chain, the crystal network and the button now read separately.
- **Text.** Neighbouring pins on one rail (VCC and AVCC) are joined and named
  once. A multi-pin part's reference and value move above or below the body
  when the corner beside it is where its own pins' net names go.

All 19 existing specifications and the trial were re-rendered: netlists
match, no net fell back to labels, 18 of 19 plus the trial have no electrical
ERC finding (DualLaser1 unchanged). Cornerstep, PowerTrace and the trial were
viewed.

Still open after this pass:

- On the trial, wires to other blocks cross the fanned-out parts of the MCU
  block, and inter-block wires still run through other frames.
- Date and Rev stay empty on derived sheets: the specification has no such
  fields, and inventing a date would make the output non-repeatable.
- Paper size, the empty band under the notes, and net names sitting on wires
  are unchanged.
- The two delivered review folders (Cornerstep, LogicBridge) were rendered by
  the November engine and were not regenerated.
- Still no bus, no multi-unit symbol, and no real microcontroller board.
