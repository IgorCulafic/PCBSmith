# Tacit knowledge: layout, return paths, EMC and signal integrity

Date: 2026-12-21. Author: Claude Opus 5.6, working from memory as a layout/EMC engineer.

**What this is.** Knowledge the model already had, written down so it can become checks. The brainstorm was done before opening the rulebook; coverage was marked afterwards against `docs/pcb-design-rules.md` and the code. The focus is defects that pass KiCad DRC with zero errors.

**What this is not.** It is not evidence. Under law 5, every number here is an `assumption` until someone pins a source. Nothing here is promoted. Documents are named only where I really know them, and all are "recalled, unverified".

- **Confidence.** HIGH = textbook physics or a formula I re-computed today. MEDIUM = common practice, right order of magnitude. LOW = vague habit; use it for ranking or reporting, never as a limit.
- **Status.** COVERED / PARTIAL (says what is missing) / MISSING.
- **Severity.** Suggested only. "Report" means a number in the JSON and no verdict.

## 0. Read this first

### 0.1 Facts found in the repo that change the priorities

1. **KiCad can already flag thin copper necks, and it is switched off in every project.** The DRC test `connection_width` is normally at severity `warning`, but its limit `min_connection` ships as 0.0 (seen in 33 of KiCad 10's own demo/template projects). In a sample of 393 `.kicad_pro` files under `outputs/`, none sets it, and no code in `src/pcbsmith` mentions either name. Item 1.
2. **Several good evaluators do not run by themselves.** I found no production code that calls `switching_hot_loop`, `switch_node_copper`, `switch_node_area_policy`, `oscillator_zone`, `connector_protection_order`, `sensor_isolation`, `sensor_copper_removal` or `return_adjacency`. The Phase 14 engineering gate does know hot loops, oscillator zones, protection order and return adjacency: it reads **supplied** results, and can report them missing, but it does not compute them. `workflow_authority.py` only registers their names. So somebody must declare paths, limits and evidence by hand first. The missing piece is a front end that **derives the declaration from the netlist** and reports the measured value even when no limit is known. (Checked by import and name search in `src/pcbsmith`, not by running the pipeline.)
3. **Post-fill proofs are four-layer only.** `native_reference_continuity`, and fill reachability through `production_planes`, need four ordered copper layers. Most boards here have two.
4. **Pin roles are available without guessing.** Rulebook section 14 lists hot-path rules as blocked because the saved board lacks pin roles. The four boards I looked at contain no `pinfunction` or `pintype` on pads, but the netlist rules already have both. Join on (reference, pad number).
5. **Rule 7.6 (check 5.3) covers tracks only.** Its own message says zones, vias, pads and parallel paths are outside it. Items 1 to 3 fill that hole.

### 0.2 Trial run on retained boards

A throwaway read-only probe (`SavedBoard` plus shapely 2.1.2) confirmed that Piece, Throat (by erosion) and Shadow can be computed; the other predicates are untried. These are single boards, not statistics.

| Board | Measurement | Why it matters |
| --- | --- | --- |
| `outputs/lm2596-buck-r011/LM2596 Buck.kicad_pcb` | Catch-diode ground pad to CIN2 ground pad 22.5 mm; CIN2 to regulator VIN pin about 10 mm | Items 16, 18. All parts sit in one row, so the hot loop is long whatever the router does |
| same | FB 92.9 mm of track, 39.9 mm of it on B.Cu; SW 65.3 mm, 26.7 mm of it on B.Cu | Items 17, 18. The switch node cuts the ground plane |
| same | 38 % of non-ground track length has no ground copper opposite it | Item 9 |
| `outputs/montenegro-env-display-r001/design/montenegro-env-display-r001.kicad_pcb` | An 830 mm² GND piece on B.Cu holds J2.2 and U4.4 with no via and no other link | Item 12. The board is on release hold, and its hold note already lists pour islands |
| `outputs/thermometer-production-r005/Thermometer_R005.kicad_pcb` | No filled ground at all; USB D+ and D- are about 73 mm each | Items 9, 25. Tolerable at full speed; it would not be at high speed |

I did not establish whether later buck layouts fix r011.

### 0.3 Shared primitives

Most checks below reduce to these. Build them once.

- **Piece(net).** Per layer, union the filled polygons, tracks and pads of a net; each connected part is a piece. Vias and plated pads that touch pieces on two layers are links. This gives a graph.
- **Throat(A, B).** The largest width `w` for which A and B stay in one part of `piece.buffer(-w/2)`. Bisect on `w`. Handles pours, tracks and mixtures alike.
- **Squares(A, B).** Resistance of a net between two pads: solve the sheet on a 0.2 mm grid at 0.49 mΩ per square (35 µm copper, 20 °C, HIGH), with vias as resistors between layers.
- **Shadow(track).** The part of a track with no reference-net fill on the opposite (or adjacent) layer, as length and as longest single gap.
- **Role(ref, pad).** Symbol pin name and electrical type from the netlist, plus the component card.
- **FastNet.** A net that is declared fast, or matched by role (clock, SPI, SDIO, USB, RMII, switch node, gate). Judge by edge time, not by clock rate.
- **HighCurrentNet.** A net with a declared current in `net_currents`. Without a declaration, report the measured capacity and give no verdict.

### 0.4 Numbers used repeatedly

| Quantity | Value | Confidence |
| --- | --- | --- |
| Sheet resistance, 35 µm copper | 0.49 mΩ per square | HIGH |
| Via, 0.3 mm hole, 25 µm wall, 1.6 mm board | 1.1 mΩ; same copper section as a 0.73 mm track | HIGH |
| Same via, current for 10 °C rise (legacy IPC-2221A external fit on the barrel section) | about 1.9 A; about 1.6 A with a 20 µm wall | MEDIUM |
| Same via, partial inductance | about 1.3 nH | HIGH |
| 0.25 mm track over a plane 1.5 mm away | Z0 about 135 Ω, 0.77 nH/mm, 0.042 pF/mm, 5.7 ps/mm | HIGH (closed form, ±10 %) |
| The same track 0.2 mm above a plane | Z0 about 63 Ω, 0.38 nH/mm | HIGH (closed form) |
| Track width for 50 Ω on a 1.6 mm two-layer board, no coplanar ground | about 2.8 mm | HIGH |
| Return current under a track at height h | 80 % within ±3h, so ±4.6 mm on a 1.6 mm board | HIGH |
| Length where a net stops being "short" | conservative: rise time / 6 one way, about 29 mm per ns; relaxed: round trip = rise time, about 87 mm per ns | HIGH physics, MEDIUM choice |
| ESD, 8 kV contact (IEC 61000-4-2, recalled, unverified) | about 30 A first peak in about 0.8 ns, so about 37 V per nH | HIGH |
| Heat along 35 µm copper | 73 K/W per square | HIGH |
| Heat along bare 1.6 mm FR-4 | about 800 to 2,000 K/W per square | MEDIUM |

## 1. Current paths and bottlenecks

### 1. A pour necks down where the current flows
- **Failure:** a "20 mm wide" power or ground pour narrows to 0.3 mm between two through-hole pins, or beside a via row. It runs hot, drops voltage, or opens under a fault. KiCad sees one connected net.
- **Physics:** the narrowest section sets the heating; pour area elsewhere does not help it.
- **Numbers:** a 0.3 mm neck carries about 1.0 A for 10 °C rise by the same fit as rule 7.6. MEDIUM, and pessimistic for a neck shorter than a few mm, because wide copper on both sides cools it.
- **Myth:** "it is a pour, so it carries anything". Also "wider pour = lower impedance" when the neck is upstream.
- **Not where:** necks on branches that carry no current.
- **Machine form:** (a) write a non-zero `min_connection` in every `.kicad_pro`, at the profile's minimum track width, and prove with a fixture that it fires. (b) For each HighCurrentNet, `Throat(source pad, load pad)` summed over parallel disjoint paths; warn if the capacity at that width is below the declared current. Without a current, report the throat.
- **Status:** MISSING.

### 2. Thermal-relief spokes carry the load current
- **Failure:** a 5 A connector or tab joins its pour through two thin spokes. The joint heats and browns, then its solder fatigues.
- **Physics:** spokes are short tracks in parallel, and routing nearby often removes some.
- **Numbers:** the exporter's 0.5 mm gap and 0.5 mm bridge make one square per spoke, about 0.5 mΩ and about 1.5 A each. MEDIUM; short spokes do better.
- **Myth:** "always use thermal relief" and "never use it on power". The usable rule is enough total spoke width for the current, solid when that is impossible and the assembly process can heat it.
- **Not where:** signal and low-current ground pads.
- **Machine form:** per pad on a HighCurrentNet inside a same-net fill, intersect the fill with a ring at mid-gap around the pad and sum the crossing widths. Warn if the capacity of that sum is below the pad's current. State the count found against the count configured.
- **Status:** PARTIAL. 14.7 pushes every through-hole pad **towards** relief and warns on solid power contacts; KiCad's `starved_thermal` and 13.10 count spokes. Nobody compares spoke width with current, and 14.7 gives the opposite advice on a 5 A pad.

### 3. Too few vias where a power net changes layer
- **Failure:** 3 A crosses the board through one 0.3 mm via. DRC is satisfied by one.
- **Physics:** a via is a short conductor with a fixed copper section, whatever the pad size.
- **Numbers:** see 0.4. Practice is roughly 1 A per 0.3 mm via for margin (MEDIUM, conservative). Vias in a row do not share evenly; the one nearest the source takes most.
- **Myth:** "0.5 A per via, always". Also "a bigger annular ring carries more".
- **Not where:** a plated through-hole pin that itself bridges both layers.
- **Machine form:** in the Piece graph of a HighCurrentNet, compute the minimum via cut between source and load pads, each link weighted by barrel capacity. Warn if the cut is below the declared current. Always report cuts of exactly one via on power nets.
- **Status:** MISSING. The current check excludes vias by its own statement.

### 4. Same-net copper swallows a sense or star connection
- **Failure:** a Kelvin sense track, a separate feedback tap or a "star" ground branch shares its net with a pour. The pour floods over it or a track clips it halfway, so the careful connection no longer exists. DRC cannot object to same-net contact.
- **Physics:** a sense line must carry no load current; touching the power copper early puts load IR drop into the reading.
- **Numbers:** 1 mΩ of shared copper at 5 A is 5 mV, which is 5 % of a 100 mV shunt signal. HIGH.
- **Myth:** "sense tracks must be wide". They carry microamps; they need to be separate.
- **Not where:** ordinary nets with no declared measurement point.
- **Machine form:** declare `sense_taps = (net, sense pad, tap pad)`. Remove the tap pad's copper from the net's union: the sense pad must then be disconnected from every other pad and fill of the net. If it is still connected, name the first contact point. Preferred alternative: a net tie, so the branch has its own net and DRC guards it.
- **Status:** MISSING. Rule 9.2 uses net ties for coils only.

### 5. Current-shunt pads are tapped in the wrong place
- **Failure:** the gain of a current reading is off by several percent and drifts with solder and temperature.
- **Physics:** a tap outside the shunt's inner pad edges adds pad, solder and copper resistance, and copper drifts 0.39 %/°C.
- **Numbers:** one square of copper is 0.5 mΩ, so one square inside the sense loop of a 5 mΩ shunt is a 10 % error. HIGH.
- **Myth:** "route it as a differential pair" is not enough if both tracks start at the wrong place.
- **Not where:** shunts of 100 mΩ and more with modest accuracy needs.
- **Machine form:** a shunt is a two- or four-terminal resistor of 100 mΩ or less whose nets reach amplifier or sense pins (Role). For each sense track, its first contact with pad copper must lie in the inner half of that pad, facing the other pad, and no load-current track or fill may meet the pad there. The low-side ground sense must start at the shunt pad and not at a plane via. Item 4 then guards the rest. Also report the two sense lengths and the area between them.
- **Status:** MISSING.

### 6. A heavy return current crosses a sensitive ground
- **Failure:** motor, LED or converter current flows through the ground under the ADC or codec. Readings move with load; audio hums.
- **Physics:** below about 10 to 100 kHz the return spreads by resistance, not under its track, so it takes the direct copper route across the board. Ground stops being one voltage.
- **Numbers:** 2 A through two squares is 2 mV, over two counts of a 12-bit, 3.3 V converter (0.8 mV each). HIGH.
- **Myth:** "split the ground". Placement fixes this: keep the current's entry, load and exit on one side.
- **Not where:** digital-only boards, or loads of tens of mA.
- **Machine form:** solve the ground sheet with the declared load currents injected at load ground pads and removed at the supply connector. Report the voltage difference between each analog IC's ground pad and the ground pads of the parts driving it. Warn above one LSB, or a declared limit.
- **Status:** MISSING.

### 7. A burst load hangs on a long thin rail
- **Failure:** a Wi-Fi module browns out or resets when it transmits, yet works from a bench supply at its pins.
- **Physics:** track resistance and inductance drop voltage during a step of hundreds of mA, until the local bulk capacitor takes over.
- **Numbers:** 100 mm of 0.3 mm track is 164 mΩ, so 82 mV at 0.5 A. ESP32-class bursts are 0.35 to 0.5 A (MEDIUM). Local bulk C ≥ I·Δt/ΔV: 0.5 A for 5 µs at 100 mV needs 25 µF. HIGH formula.
- **Myth:** "add 100 nF". It is hundreds of times too small for a burst.
- **Not where:** steady loads below about 50 mA.
- **Machine form:** for each part whose card has `icc_peak_a`, `Squares(regulator output, supply pin)` × peak, plus the ground side; warn above a declared share of the rail tolerance (2 % proposed, LOW). Separately, sum bulk capacitance whose own path to the pin has less resistance than the regulator's path.
- **Status:** PARTIAL. 7.6 checks heating and 7.23 the regulator's budget. Voltage drop and bulk location are unchecked.

### 8. LED strips and matrices: distributed drop and shared pulses
- **Failure:** the far end of a strip is dim or pink; a matrix ghosts or varies with content; the scan pulses appear in the ADC.
- **Physics:** current accumulates towards the feed. Matrix rows carry the sum of all column currents in pulses.
- **Numbers:** uniform load along a rail fed at one end drops I_total·R/2. WS2812-class pixels take up to about 60 mA each (MEDIUM). Eight 20 mA columns make a 160 mA row pulse.
- **Myth:** "put a 1000 µF capacitor at the input and it is solved". That does nothing for resistance along the rail.
- **Not where:** a few LEDs at a few mA.
- **Machine form:** detect chains (DIN/DOUT roles) and matrices (LED pads forming a row × column product). Inject per-LED current and solve both rails; report the supply spread between first and last. For matrices, check row copper against the sum of columns. Check that each addressable LED has its supply capacitor by item 22.
- **Status:** PARTIAL. 7.6 can check a declared net current, but nothing derives the accumulated current or the drop.

## 2. Return paths on two-layer boards

### 9. A fast track crosses a gap in its reference copper
- **Failure:** radiated emissions, crosstalk between everything that crosses the same gap, unexplained resets. This is the commonest real EMC defect on small two-layer boards.
- **Physics:** at high frequency the return flows under the track. A gap forces it round the end, which adds loop area and shares that loop with every other crossing track.
- **Numbers:** added inductance about 0.2·D·ln(D/W) nH, with D the detour depth and W the track width in mm (from Johnson and Graham, recalled, unverified; MEDIUM). A 20 mm slot under a 0.25 mm track adds about 18 nH, like 23 mm more track.
- **Myth:** "never route on the bottom". Short, grouped jumps are fine. "Any gap is a defect" is also false: slots under DC or slow nets do nothing. With a plane 1.5 mm away the return is ±4.6 mm wide, so a slot beside the track matters as well.
- **Not where:** slow nets (edges above roughly 50 ns), DC, and boards without a ground pour. For those, report one line, not one finding per net.
- **Machine form:** for each FastNet track on a two-layer board, `Shadow(track)` against same-ground fill on the other layer. Same-layer ground within about 0.5 mm along the gap counts as support, but only where that copper is continuous past the gap. Warn when one gap exceeds 3 mm (parameter, LOW), and report the detour: shortest path in ground copper between the two gap ends, less the straight distance.
- **Status:** PARTIAL. 14.14 totals all bottom-layer cuts with no verdict and no net class. 7.7 has an evaluator that needs a declared context. The automatic proof is four-layer only.

### 10. Pin rows and via rows merge their clearances into a slot
- **Failure:** same as item 9, but nobody drew the slot. A 2.54 mm header, or a tidy row of vias, cuts the pour.
- **Physics:** each foreign hole clears `pad diameter + 2 × clearance`. When that reaches the pitch, no copper is left between holes.
- **Numbers:** a 1.7 mm header pad at 2.54 mm pitch leaves 0.84 mm, so 0.2 mm clearance passes copper and 0.5 mm clearance does not (minus 0.16 mm). HIGH arithmetic. The pour also needs its own minimum width.
- **Myth:** "vias in a row look professional". Stagger them, or open the pitch every few vias.
- **Not where:** rows at the board edge with nothing beyond them, or same-net rows.
- **Machine form:** for each layer with a ground zone, build circles of `pad radius + zone clearance + zone minimum width / 2` around foreign holes and pads. Clusters of overlapping circles with extent above 10 mm are predicted slots. Runs at placement time. After fill, confirm with item 9.
- **Status:** PARTIAL. 13.11 is written for planes and caught only when a trace crosses the void; the prediction is marked pending.

### 11. A fast net changes layer and its return cannot
- **Failure:** common-mode noise and crosstalk at every layer change, when both layers carry ground copper that is joined far away.
- **Physics:** the return must also change layer. Without a nearby ground via it detours, or crosses through interplane capacitance, which is negligible at 1.5 mm.
- **Numbers:** loop inductance of a signal and return via pair is about 0.4·h·ln(s/r) nH in mm: 1.5 nH at 1.5 mm spacing, 2.7 nH at 10 mm for h = 1.6 mm. HIGH. So the exact distance matters little below about 10 mm; the **existence** of a tie matters.
- **Myth:** "a ground via within 1 mm of every signal via". The logarithm does not support it on boards with ordinary edges.
- **Not where:** when the return never changes conductor, for example a track that dives and comes back over one pour.
- **Machine form:** for each FastNet via, find the reference piece on each side by Shadow within ±h. If they are different pieces or layers, the shortest path between them through ground links must be under 10 mm (parameter, MEDIUM).
- **Status:** PARTIAL. 13.9 does this for four layers only.

### 12. A ground piece hangs on one tie
- **Failure:** a pour piece joins the rest through one via, one thin neck or one connector pin. It is an open stub at RF and its parts have a private, shared inductance. One bad via disconnects the lot.
- **Physics:** a patch fed at one point resonates when its longest dimension is about a quarter wavelength. Parts on it share one via's inductance.
- **Numbers:** quarter wave in FR-4 is about 35 mm at 1 GHz, less effective permittivity effects. MEDIUM. A strip open at one end needs a via at the far end more than another in the middle.
- **Myth:** "stitch every 5 mm everywhere", and "more vias are always better": a dense row makes item 10.
- **Not where:** small local pads-and-via pieces under about 25 mm² serving one pin; those are normal fan-out, and the buck trial has seven of them.
- **Machine form:** in the Piece graph of ground, find bridge links whose removal separates more than 25 mm² or more than two IC ground pads. Report zero-link pieces as warnings, single-link pieces as style, and the distance from each piece's farthest point to its nearest link.
- **Status:** MISSING for two layers. 14.3 looks at pads, and KiCad reports only pieces that are truly unconnected.

### 13. Floating copper beside a fast or high-voltage net
- **Failure:** a netless island couples two tracks that are far apart, resonates, or takes an ESD charge and discharges to a neighbour.
- **Physics:** an isolated conductor is a series capacitor between everything around it.
- **Numbers:** none that apply generally. LOW.
- **Myth:** "remove all floating copper". On slow boards it is harmless, and on laser-isolated boards it is a process choice the owner made. The condition is "beside a fast net", which agrees with the open decision in `docs/ai-rule-suggestions.md`.
- **Not where:** single-layer laser boards, slow nets, copper balancing patterns far from signals.
- **Machine form:** copper polygons with no net or no pad contact, with area above 5 mm², within 1 mm of a FastNet or a net above 60 V on the same layer, or directly opposite it. Style.
- **Status:** MISSING. A user decision is pending; the narrow condition above avoids it.

### 14. A fast track runs along the edge of its ground
- **Failure:** emissions from the board edge, and easy coupling from outside, including ESD to the enclosure.
- **Physics:** the return under an edge track is cut off on one side, so the fields are not contained.
- **Numbers:** keep a FastNet at least about h inside the ground edge, better 3h; on a two-layer board that is 1.5 to 4.6 mm. MEDIUM.
- **Myth:** the "20H rule" (pull the power plane in by 20 dielectric heights). See section 11.
- **Not where:** slow nets, controlled coplanar feeds, connectors.
- **Machine form:** for each FastNet segment, distance to the outer boundary of the reference fill, not to Edge.Cuts. Report length closer than h.
- **Status:** MISSING. KiCad checks copper-to-edge for manufacture only.

### 15. A track bridges two separate ground areas
- **Failure:** a split meant to help makes the converter noisier, because signals cross it.
- **Physics:** as item 9, with a deliberately built slot.
- **Numbers:** none needed; it is topological. HIGH.
- **Myth:** "AGND and DGND always need separate planes". One plane with zoned placement is better on nearly all small boards. The opposite myth, "never split", breaks isolation barriers and some very high-current designs.
- **Not where:** isolation barriers, where only rated parts cross.
- **Machine form:** if two ground nets, or two large pieces of one net, exist: every non-ground track must have both end pads over the same area, or cross within 5 mm of the declared tie point.
- **Status:** PARTIAL. 7.18 warns about the netlist split. Geometry of crossings is unchecked, and a split made by routing on one net is invisible to it.

## 3. Switching power stages

### 16. The converter's hot loop is large
- **Failure:** ringing and overshoot on the switch, radiated noise, sometimes a dead regulator. The board still regulates on the bench.
- **Physics:** the loop input capacitor, switch, diode or low-side FET, and ground carries a current that starts and stops within ns. V = L·di/dt appears across it.
- **Numbers:** loop inductance is about 0.8 to 1 nH per mm of path. 10 nH with 3 A in 5 ns gives 6 V. HIGH. For a buck the **input** loop is hot; for a boost the **output** loop is; for a flyback both the primary and the secondary loops are.
- **Myth:** "keep the inductor loop small first". Inductor current is continuous. Also "put the capacitor near the IC", when the capacitor's **ground** leg is what is long.
- **Not where:** linear regulators. Slow bipolar regulators forgive more, but still ring.
- **Machine form:** derive roles from the netlist. `_buck_stages` in `netlist_rules.py` already finds controller, switch net, inductor and output; add the diode or low-side FET, and the smallest ceramic between VIN and ground. Then measure: (a) the convex hull of the four pads joined by the shortest copper paths, as area; (b) total path length including the ground leg through pieces and vias; (c) whether the loop leaves its layer. Always report the values. Warn when the path is more than twice the lower bound given by the package sizes laid side by side (parameter, LOW).
- **Status:** PARTIAL. Rule 3.1 has an exact evaluator, but it needs a hand-made declaration and nothing calls it automatically. `switching_cluster` only checks that parts are near.

### 17. Switch-node copper is oversized, or runs under or beside something sensitive
- **Failure:** noise in feedback, crystal, ADC or touch nets; failed conducted emissions.
- **Physics:** the node swings the full input in ns and couples through capacitance.
- **Numbers:** 100 mm² over copper 1.5 mm away is 2.7 pF. At 12 V in 5 ns that injects 6 mA. HIGH.
- **Myth:** "make the switch node as small as possible". It also cools the diode and inductor pad and carries full current: size it for current and heat, then stop. A fixed maximum width is wrong too.
- **Not where:** ground directly under the node is fine, and is the better option.
- **Machine form:** the switch net from item 16. Report total area, length and layers. Warn on any switch-net via or opposite-layer track, on tracks of high-impedance nets (feedback, crystal, ADC, reset, touch) that overlap it on the other layer, and on such tracks within 3 mm beside it with no ground copper between.
- **Status:** PARTIAL. 14.12 covers foreign tracks under the regulator courtyard, not under the node, the diode or the inductor. Area evaluators exist but need a hand-made declaration.

### 18. Feedback senses the wrong point or takes the noisy route
- **Failure:** output offset with load, jitter, subharmonic hunting.
- **Physics:** the divider regulates the voltage **where it is connected**. The divider's middle node is high impedance; the output side is not. So the divider sits at the IC and the long track is the output-voltage side.
- **Numbers:** aim for less than about 10 mm of FB-node track. MEDIUM.
- **Myth:** "keep the feedback resistors near the output capacitor". That makes the high-impedance node the long one.
- **Not where:** fixed-output parts, whose sense pin is the low-impedance side. Follow a datasheet that shows a feed-forward network elsewhere.
- **Machine form:** from the FB role: (a) total copper length of the net between divider and FB pin; (b) both divider resistors within 10 mm of the pin; (c) the top resistor's output-side copper joins the output net at the output capacitor pad or after it, by item 4's cut test, not at the inductor pad; (d) the lower resistor's ground joins the IC's ground pin, not the diode's; (e) item 17's proximity test.
- **Status:** PARTIAL. 3.3 keeps the net 8 mm from inductors; component proximity is marked pending. Sense point and length are unchecked. The trial board has 92.9 mm.

### 19. The gate loop is long, or returns through the power source path
- **Failure:** slow or ringing switching, false turn-on, FET heating; at worst, shoot-through.
- **Physics:** drive current of amperes flows gate, channel, source and back to the driver. Source inductance shared with the load current subtracts from the drive.
- **Numbers:** 1 nH shared at 1 A/ns removes 1 V of gate drive. HIGH.
- **Myth:** "the gate resistor cures layout". It damps the ringing at the cost of loss.
- **Not where:** load switches driven slowly from an MCU pin; there, only the pull-down matters.
- **Machine form:** for each gate pin tied to a driver output: path length driver to gate, and FET source pad to driver ground, plus the area between them. Find any copper shared between the driver's return and the drain-source current path with item 4's cut test. Report; warn above 20 mm (LOW).
- **Status:** PARTIAL. 7.16 checks that a pull resistor exists.

### 20. The filter is bypassed by its own layout
- **Failure:** an input LC filter or common-mode choke measures perfectly on the bench and does nothing on the board.
- **Physics:** noise jumps from the dirty side to the clean side by capacitance or mutual inductance. A ground pour under a choke couples its two ends.
- **Numbers:** 1 pF is 1.6 kΩ at 100 MHz, already comparable to a ferrite bead's few hundred ohms. HIGH.
- **Myth:** "more filter stages", when the first is being bypassed.
- **Not where:** filters that serve only low frequencies.
- **Machine form:** for each series filter element (L, ferrite bead, choke) between nets A and B: no copper of A within 2 mm of copper of B except at the element, on either layer, and no fill of A or B under the part's body. For common-mode chokes, no copper at all between the winding ends, on any layer, unless the datasheet shows it.
- **Status:** MISSING.

### 21. A clamp or snubber sits far from what it clamps
- **Failure:** the relay, solenoid or motor diode is present, but at the MCU end of the wiring. The switch still sees a spike.
- **Physics:** the clamp only protects against inductance inside its own loop. Track between switch and clamp is unclamped.
- **Numbers:** 20 nH at 1 A in 10 ns is 2 V, which is harmless; at 10 A it is 20 V. HIGH. So scale the finding with current.
- **Myth:** "put the diode at the coil, always". It is the loop switch, coil terminal, diode and supply that must be small; for a coil on a cable that means at the connector beside the switch.
- **Not where:** small relays with slow drivers; a distant diode is untidy but works.
- **Machine form:** for each inductive load (coil role, or motor/relay connector) with a clamp diode: path length from the switch's drain to the diode, and from the diode to the **capacitor** on its supply side. Report; warn above 30 mm when the load exceeds 1 A.
- **Status:** MISSING.

## 4. Decoupling and references

### 22. The decoupling capacitor is close but its loop is not
- **Failure:** supply noise at the die, false edges, emissions. The placement looks correct in a render.
- **Physics:** what matters is the loop: supply pin, capacitor, ground pin. On a two-layer board the ground leg often wanders to a distant via.
- **Numbers:** roughly 1 nH per mm of loop. A 0402/0603 capacitor's own body is about 0.5 to 1 nH, so a 10 mm loop dominates by ten. MEDIUM.
- **Myth:** "within 2 mm", "100 nF + 10 nF + 1 nF in parallel", "power must pass through the capacitor before the pin". The first ignores the ground leg, the second can create anti-resonance, and the third matters only when the shared track is long.
- **Not where:** slow parts such as an op-amp or a sensor at 100 kHz still need the capacitor, but its position hardly matters.
- **Machine form:** assign capacitors to supply pins by shortest **copper** loop, not by centre distance, each capacitor used once for its best pin. For each `power_in` pin: loop length = supply leg + ground leg, through pieces and vias at 1.3 nH each. Report the estimated nH; rank pins worst first; warn on pins with no capacitor within 15 mm of loop (LOW), or whose capacitor's only ground link is shared with another capacitor.
- **Status:** PARTIAL. 7.15 counts, 14.3 finds a ground via at the pad, 2.4 and `production_decoupling` measure **declared** loops. No automatic assignment runs on ordinary boards.

### 23. Internal-regulator, reference and charge-pump capacitors are treated as ordinary
- **Failure:** pins such as VCAP, VCORE, VREF, BYP, REGOUT, CPOUT or BOOT have their capacitor, but 15 mm away. The internal regulator oscillates or the reference picks up noise.
- **Physics:** those capacitors are inside a control loop or a charge transfer. Track adds resistance and inductance that the loop did not expect.
- **Numbers:** treat under 5 mm per leg as the target. MEDIUM.
- **Myth:** "all 100 nF capacitors are equal". These are the first to place.
- **Not where:** VREF pins driven by a buffered external reference.
- **Machine form:** a pin whose net holds only itself and one or two capacitors to ground (a private capacitor net) is by definition such a pin, whatever its name. Check that its loop from item 22 is under 10 mm, that the net has no via, and that no other track passes between pin and capacitor. The topology test needs no name list.
- **Status:** MISSING. This is cheap and very deterministic.

## 5. Crystals, USB and fast nets

### 24. The crystal's neighbourhood
- **Failure:** the oscillator starts late, fails when cold, or carries jitter from a neighbour; or its harmonics leave by a nearby cable.
- **Physics:** the crystal node is a few pF at high impedance. Track adds capacitance (0.04 pF/mm over a far plane) and picks up neighbours by capacitance.
- **Numbers:** tracks under about 10 mm are easy to achieve. MEDIUM. Load capacitors' grounds should meet the IC's oscillator ground without passing others' currents.
- **Myth:** "remove the ground under the crystal". On a two-layer board, 1.5 mm away it adds little capacitance; keep it, and keep other **signals** out. On thin multilayer dielectrics the capacitance is about twice as high and may be counted in the load. "A guard ring is required" is also myth; ground copper around it is enough.
- **Not where:** oscillator modules, whose output is a low-impedance fast net. Treat that as item 27.
- **Machine form:** for each crystal: (a) foreign tracks on either layer that cross the hull of crystal, load capacitors and IC pins, plus 0.5 mm; (b) length per leg and the difference; (c) distance to the board edge and to any connector pad (report); (d) load capacitor grounds joined to the IC ground without crossing a HighCurrentNet return.
- **Status:** PARTIAL. 14.13 catches T-branches, 7.11 the values. 7.6 (oscillator zones) needs supplied evidence and objects. Foreign tracks under a crystal pass silently.

### 25. High-speed USB routed as if two-layer impedance were free
- **Failure:** 480 Mb/s links retrain, drop to full speed, or fail with some cables only.
- **Physics:** a pair of 0.25 mm tracks 1.5 mm above ground is far above 90 Ω differential. Only strong edge coupling plus coplanar ground brings it down.
- **Numbers:** high-speed edges are 0.5 ns or slower at the transmitter, so 15 mm (conservative) to 45 mm (relaxed) is already a line. Full-speed edges are 4 to 20 ns, so 100 mm is still short. HIGH (USB 2.0 values, recalled, unverified).
- **Myth:** "USB needs 90 Ω and length matching". True for high speed; irrelevant for full speed (ESP32-C3/S3 native USB, CH340, most small MCUs). A 0.1 mm skew rule on full speed is theatre: the bit is 83 ns long.
- **Not where:** full speed and low speed. This exemption must be in the check, or it will flag every board here.
- **Machine form:** needs a declared or card-derived `usb_speed`. For `high`: pair routed on one layer, Shadow gap zero, total length reported, and Z_diff computed from the actual geometry by a field solver, not from a remembered width. If no solver exists: warning "impedance not evaluated" above 15 mm.
- **Status:** MISSING. Rulebook 7.7 deliberately infers no impedance.

### 26. The pair is broken by stubs and one-sided parts
- **Failure:** eye closure, or a USB-C cable that works one way up only.
- **Physics:** a stub is a parallel capacitor and, at length, a resonator. Asymmetry turns differential signal into common mode, which the cable radiates.
- **Numbers:** intra-pair skew under about 25 ps (4 mm) is common practice for high speed. MEDIUM. Stubs under about 3 mm are harmless there.
- **Myth:** "couple the pair tightly everywhere". On two-layer boards, a common reference underneath matters more. Serpentines to fix 2 mm of skew do more harm than the skew.
- **Not where:** full-speed USB again, except the USB-C orientation tie.
- **Machine form:** for each pair (roles D+/D-, or names ending _P/_N): build the copper tree per net, and report branch lengths off the main path, vias per leg (must match), series and shunt parts per leg (must match), and length difference. On a USB-C receptacle, the A6/B6 and A7/B7 joins are the allowed stubs: report their length.
- **Status:** MISSING. 7.8 and 7.12 check the netlist only.

### 27. Long fast nets with no termination, or with branches
- **Failure:** double-clocked SPI or shift-register chains, flash errors on some units, emissions at clock harmonics.
- **Physics:** a modern pin switches in 1 to 3 ns even when the clock is 100 kHz. Reflections on a long line re-cross the threshold.
- **Numbers:** at 1 ns, 29 mm conservative and 87 mm relaxed. HIGH physics, MEDIUM edge time. A series resistor of 22 to 47 Ω belongs within about 10 mm of the **driver**.
- **Myth:** "only fast clocks matter": edge rate decides. Also "a series resistor anywhere helps": at the receiver it only slows the input. On a two-layer board Z0 is about 100 to 135 Ω, so the 33 Ω habit damps but does not match.
- **Not where:** I2C and other open-drain nets; data lines sampled late; short nets.
- **Machine form:** for each clock-like net (SCK, SCLK, SRCLK, RCLK, MCLK, BCLK, LATCH roles, WS2812 data): routed length driver to farthest receiver, and number and length of branches. If the length exceeds the limit for the card's edge time (default 2 ns: 58 mm), require a series resistor whose pad is within 10 mm of the driver pin; otherwise warn. Report the branches.
- **Status:** MISSING. Relevant here: the thermometer's shift clock is about 70 mm and the SignalLoom shift line 88 mm.

## 6. ESD, connectors and cables

### 28. The ESD part hangs on a stub, or has a long ground
- **Failure:** the TVS is fitted, passes DRC and review, and the IC still dies.
- **Physics:** at 37 V per nH, a few mm of track in series with the clamp adds more voltage than the clamp itself allows.
- **Numbers:** 5 mm of stub plus one via is about 5 nH, about 190 V above the clamp level. HIGH.
- **Myth:** "place the TVS near the chip". It goes at the connector, so that the current turns to ground there and the inductance **after** it works for you.
- **Not where:** slow surge clamps on DC inputs; their energy matters more than ns inductance.
- **Machine form:** for each clamp part (roles, or the card's `vrwm_v`) on a connector net: (a) the shortest copper path connector to protected pin must pass **through the clamp's pad** (test: remove the pad copper, and connector and IC must be disconnected); if not, stub length = distance from the main path to the pad; (b) clamp ground pad to nearest ground via or connector shell pad, warn above 2 mm (MEDIUM); (c) path connector to clamp shorter than path clamp to IC.
- **Status:** PARTIAL. 1.4 has an order evaluator that needs declared chains and evidence; nothing measures stubs or the ground leg.

### 29. Dirty track runs beside clean track
- **Failure:** the ESD or cable noise jumps past the protection into a neighbour that never reaches the connector.
- **Physics:** 30 A in 0.8 ns couples strongly by mutual inductance.
- **Numbers:** with the plane 1.5 mm away, coupling falls roughly as 1/(1+(s/h)²): it takes about 4.5 mm of spacing to reach 10 %. MEDIUM.
- **Myth:** the "3W rule". It assumes the reference is about one track width away. On a two-layer board, 3W is 0.75 mm and removes almost nothing.
- **Not where:** when a stitched ground strip lies between.
- **Machine form:** dirty nets = connector-side copper up to the clamp or filter pad. Report every other net's parallel run within 3 mm on the same layer, or crossing below, with length above 5 mm and no ground copper between. Same test for relay contacts and motor outputs.
- **Status:** MISSING.

### 30. Touchable metal arcs to the nearest copper
- **Failure:** a finger on a button, knob, USB shell, screw or display bezel resets or kills the board.
- **Physics:** air breaks down at about 3 kV/mm in uniform fields and less at sharp points, so an 8 to 15 kV discharge reaches several mm, and follows surfaces. Solder mask is not insulation.
- **Numbers:** allow about 1 mm per kV as a cautious figure. MEDIUM.
- **Myth:** "the plastic case solves it". Seams and shafts do not.
- **Not where:** internal boards that nobody touches while powered.
- **Machine form:** for parts with touchable metal (switches with metal frames, connector shells, encoders, mounting holes): the nearest copper of any net other than ground within a declared distance. Report the net; warn when it is an IC pin net with no series resistor or clamp. Check that the shell or frame pads have a direct ground link of their own.
- **Status:** PARTIAL. 14.11 covers copper under a screw head for shorts, not arcs.

### 31. Reset, boot and enable tracks act as antennas
- **Failure:** random resets when a relay clicks or someone touches the case.
- **Physics:** a 10 to 45 kΩ pull-up is a high-impedance node, and a short spike is enough.
- **Numbers:** report over 30 mm (LOW). 1 to 100 nF at the pin is the usual cure, subject to the datasheet and the debugger.
- **Myth:** "10 kΩ makes it solid".
- **Not where:** pins with a documented internal filter and short tracks.
- **Machine form:** nets on reset, enable and boot-strap roles: total length, distance to dirty nets and board edge, and whether a capacitor to ground sits within 10 mm of the **IC pin** (not of the button). Warn if long and without a capacitor.
- **Status:** MISSING.

### 32. Cables leave from opposite sides, or lack ground pins
- **Failure:** radiated emissions fail whatever the layout inside.
- **Physics:** ground voltage between two cables drives them as a dipole. Microamperes are enough.
- **Numbers:** 5 µA common mode on a 1 m cable at 50 MHz gives about 105 µV/m at 3 m; the FCC class B limit there is about 100 µV/m. HIGH formula (Ott, recalled, unverified).
- **Myth:** "ferrite on the cable is part of the design". It is the repair.
- **Not where:** battery devices with no cable, or boards inside a grounded box.
- **Machine form:** list off-board connectors with cables. Report: the largest distance between any two; whether a FastNet or converter lies between them; and per connector, signal pins per ground pin (warn above 4 to 1 when FastNets are present, LOW) and FastNet pins with no ground pin next to them.
- **Status:** PARTIAL. 1.1 checks edge position and accepts **any** edge, and it once steered power "in one side and out the other". That is fine for a passive module and against EMC practice for a converter with two cables. Connector ground adjacency is a proposed candidate.

## 7. Antennas and RF modules

### 33. The module is at the edge, but the surroundings are wrong
- **Failure:** range is a third of what it should be. DRC and the keepout are clean.
- **Physics:** a printed or chip antenna uses the board's ground as its other half and is detuned by metal nearby, including parts, batteries, displays, screws and cables.
- **Numbers:** 2.4 GHz has a 125 mm wavelength; vendors commonly ask for about 15 mm of free space (Espressif's guide, recalled, unverified; MEDIUM). Boards much shorter than about 30 mm lose efficiency (MEDIUM).
- **Myth:** "keep only the copper out". A USB connector or an electrolytic next to the antenna is as bad. "More ground under the antenna" is exactly wrong.
- **Not where:** modules with an external antenna connector.
- **Machine form:** from the antenna's keepout polygon: (a) distance to the nearest **component body** and connector shell on both sides and to mounting holes, up to 15 mm, with names; (b) length of the ground area behind the module; (c) antenna direction points off the board; a corner or end is better than mid-edge; (d) no slot or missing fill in the ground right behind the feed; (e) converter inductors and FastNets within 20 mm.
- **Status:** PARTIAL. 14.10 and 14.17 check edge reach and copper inside the keepout. Bodies, screws and ground extent belong to separate antenna evaluators that need a hand-made declaration.

## 8. Analog, sensors and touch

### 34. The ADC input's filter is at the wrong end
- **Failure:** noisy or gain-shifted readings that firmware averaging hides until the load changes.
- **Physics:** the capacitor must supply the sampling charge and short the noise **at the pin**. At the sensor end, the whole track is an antenna after the filter.
- **Numbers:** to settle by charge sharing alone within half an LSB, C ≥ 2^(N+1) × sampling capacitance: 12 bits and 4 pF give 33 nF. HIGH.
- **Myth:** "separate analog ground". Also "any series resistor is fine": with a small capacitor, source impedance limits settling.
- **Not where:** fast ADCs with driver amplifiers, where the datasheet network rules.
- **Machine form:** nets reaching ADC-role pins used as inputs: capacitor to ground within 5 mm of the IC pin; capacitor ground to the ADC ground without a HighCurrentNet in between; high-impedance length = from the last source resistor to the pin; parallel FastNets or switch nets within 3 mm. The divider or thermistor's supply should be the ADC's reference rail (netlist).
- **Status:** MISSING. 7.14 looks at the dielectric only.

### 35. Leakage across the surface of high-impedance nodes
- **Failure:** pH, photodiode, electret, capacitive or MΩ-divider circuits drift with humidity and flux residue.
- **Physics:** the board surface is a GΩ resistor to the nearest supply track. A guard at the **same voltage** makes the leakage harmless.
- **Numbers:** 1 GΩ from 3.3 V is 3.3 nA, which is 33 mV across 10 MΩ. HIGH.
- **Myth:** "surround it with a grounded guard ring". If the node is not at 0 V, a grounded ring **adds** leakage. A guard under solder mask is weak; leakage runs on top of the mask.
- **Not where:** source resistance under about 1 MΩ.
- **Machine form:** nets whose DC path is only through resistors of 1 MΩ and above, plus input pins (netlist): for each, the nearest foreign copper on the same layer, its voltage, and length alongside. If guard copper exists, its net must be the buffer output or the bias of the same node, and it must surround the node on both layers.
- **Status:** MISSING.

### 36. The temperature or humidity sensor measures the board
- **Failure:** readings 2 to 10 °C high, and humidity correspondingly low. Every electrical test passes.
- **Physics:** heat arrives through copper. FR-4 is a poor conductor; a pour is a good one.
- **Numbers:** a 10 × 10 mm piece of pour is 73 K/W. The same FR-4 is 800 to 2,000 K/W. A 0.2 mm × 10 mm track is about 3,700 K/W. HIGH. So **a ground pour ruins isolation; four thin tracks hardly matter.** A slot is second.
- **Myth:** "cut a slot around the sensor". With a pour still crossing the bridge the slot does little. Also "put it far away": 30 mm of ground plane is only a few squares.
- **Not where:** sensors that must measure the board or a specific part; those want the opposite.
- **Machine form:** for each ambient sensor (role or card): thermal conductance to each heat source (regulators, MCU with radio, LEDs, power resistors; dissipation from 7.21 or cards) by the Squares solver with thermal sheet values for copper on both layers and FR-4. Report the predicted rise per source. The first, crude version is enough: is the sensor's ground pad inside the main pour, and is there any fill within 3 mm of the sensor body?
- **Status:** PARTIAL. Isolation evaluators (R6.1b) exist, but they judge a declared region and nothing calls them automatically. No automatic detection. A thermal-estimate module can take this directly.

### 37. Motion and magnetic sensors in a bad spot
- **Failure:** accelerometer offsets move when screws are tightened; compass heading swings with load current.
- **Physics:** MEMS parts are strain gauges; board bending reaches them. Magnetometers see B = µ0·I/(2πr).
- **Numbers:** 100 mA in a single track 10 mm away is 2 µT; the horizontal earth field is about 20 µT, so up to 6° of heading. With the return directly under the track (1.5 mm away), it falls to about 0.3 µT. HIGH.
- **Myth:** "distance only". Return geometry is worth as much. Copper itself is not magnetic; screws, inductors, speakers and batteries are.
- **Not where:** gesture or tilt uses that tolerate offsets.
- **Machine form:** inertial parts: distance to mounting holes, board edges, buttons and large connectors; warn under 5 mm (LOW). Magnetometers: for each HighCurrentNet, sum the segment fields at the sensor including the return path; list inductors, steel screws and speakers within 20 mm.
- **Status:** PARTIAL. 14.17 keeps copper out from under one InvenSense part. Stress and magnetic position are unchecked.

### 38. Touch pads lose sensitivity to their own board
- **Failure:** weak or false touches, or a pad that fires when an LED dims.
- **Physics:** a finger adds a fraction of a pF. Ground below adds a fixed load. Neighbouring signals couple as if they were fingers.
- **Numbers:** a 10 mm disc over solid ground at 1.5 mm is about 2 pF plus fringing; a finger adds about 0.1 to 1 pF. MEDIUM.
- **Myth:** "no ground anywhere near touch". Without any ground it is noisy. A hatch of roughly 10 to 25 % is the usual compromise (MEDIUM).
- **Not where:** touch ICs with driven shields: use the shield instead.
- **Machine form:** for pads on touch-role nets: fill fraction directly under the pad; solid fill within 0.5 mm on the same layer; other nets' tracks under the pad (warn); touch track length and parallel runs with FastNets, LED drives or PWM within 1 mm; series resistor within 10 mm of the IC.
- **Status:** MISSING. 9.1 covers coils only.

## 9. Mechanical and assembly effects set by layout

### 39. Ceramic capacitors crack near edges, scores and screws
- **Failure:** a hairline crack turns into a short on a supply rail, weeks later. It is a fire risk on battery rails.
- **Physics:** bending strains the stiff ceramic between its solder joints. Strain is greatest near a break line or screw, along the direction **across** the line.
- **Numbers:** keep about 5 mm from V-scores, tabs and screws; place the long axis **parallel** to the break line. MEDIUM. Risk grows with size; 1206 and larger are worst, 0402 rarely crack.
- **Myth:** "only bad assembly cracks capacitors". Position and direction decide.
- **Not where:** routed outlines with no tabs near the part; 0402 and smaller.
- **Machine form:** for ceramic capacitors of 0805 and up (also 0603 on battery or VBUS nets): distance from the body to declared break edges, tabs and mounting holes. If under 5 mm: warn when the pad-to-pad axis is within 45° of perpendicular to the edge, style when parallel. Raise severity when the capacitor sits directly across an unfused supply. Which edges are broken must come from the panel declaration; the outline alone does not say.
- **Status:** MISSING. The Instagram triage lists it as a candidate with vendor sources to pin.

### 40. A same-net via beside a pad steals its solder
- **Failure:** starved or open joints on small pads, with no short and no DRC message, because pad and via share a net.
- **Physics:** if no solder-mask web survives between pad and via, solder flows to the via and into the hole.
- **Numbers:** needs a web of about 0.1 mm of mask, so about 0.2 mm between pad copper and an open via ring with usual expansion. MEDIUM; the fabricator decides.
- **Myth:** "same net, so spacing does not matter". Electrically it does not; for assembly it does.
- **Not where:** tented vias with mask actually covering ring and hole; hand assembly.
- **Machine form:** for each SMD pad and same-net via not overlapping: distance between the two **mask openings** on that side, below the profile's web minimum. If the via is tented on that side, there is no finding.
- **Status:** PARTIAL. 14.1 stops at overlap. `solder_mask_web` checks aperture pairs when a minimum is declared; I did not confirm that it reaches same-net vias.

### 41. Metal part bodies rest on live copper
- **Failure:** a crystal can, USB shell, shield, metal switch frame or electrolytic can touches a track or an untented via. The short appears after vibration or a second reflow.
- **Physics:** solder mask is thin (about 10 to 25 µm), has pinholes, and is not rated as insulation.
- **Numbers:** none; it is a geometric yes or no. HIGH.
- **Myth:** "mask insulates it".
- **Not where:** plastic bodies, parts with standoffs, copper on the body's own net.
- **Machine form:** a table of metal-bodied footprint families: crystal cans, connector shells, shields, module cans, metal-frame buttons, heatsinks, some inductors. On the part's own side, intersect the fab-layer body with foreign-net copper. Warn for vias and exposed copper; style for masked tracks.
- **Status:** MISSING. 14.11 does this for screw heads only.

### 42. A creepage slot that does not count
- **Failure:** the designer mills a slot and claims extra creepage, but it is too narrow, or the short way round its end still fails.
- **Physics:** creepage follows the surface. A narrow slot fills with dirt and is treated as bridged.
- **Numbers:** minimum counted width 1.0 mm at pollution degree 2, less for small clearances (IEC 60664-1, recalled, unverified; MEDIUM). A 1.0 mm cutter gives about that; a 0.8 mm one does not count.
- **Myth:** "any slot doubles the creepage". Also "a slot replaces reinforced insulation". A slot under the optocoupler does not change the part's own creepage.
- **Not where:** low voltages; and never as a pass verdict (rule 10.1 holds).
- **Machine form:** surface graph: the board outline as a polygon with slots as holes; slots narrower than the counted width are filled in first. The shortest surface path between the exposed copper of the two groups, per side, including the way round slot ends. Report the number. Copper or silkscreen marks inside the claimed path are listed.
- **Status:** PARTIAL. 10.1 and 10.4 give air distance and state that creepage is not implemented. This is the missing algorithm.

### 43. Heat-spreading copper that is not connected where it counts
- **Failure:** a regulator overheats despite "a big pour": the tab belongs to another net, the thermal vias land on a small island, or tracks cut the pour round the part.
- **Physics:** heat spreads only through connected copper, and most of the drop is in the first few mm.
- **Numbers:** a 0.3 mm via is about 160 K/W, so 9 vias give 18 K/W. HIGH. Copper beyond about 20 to 30 mm from the part adds little on 35 µm. MEDIUM.
- **Myth:** "the tab is ground". On an AMS1117-class SOT-223 the tab is VOUT. "More vias always help": useless if the other side is a small island.
- **Not where:** parts under about 0.3 W.
- **Machine form:** for parts with computed dissipation: the tab's net from the symbol; area of the piece holding the tab within a 20 mm radius **of connected** copper, on both layers through its vias; report throat values around the pad. Compare with the card's theta-JA test-board area; if the board has less, 7.21's result is optimistic, and say so.
- **Status:** PARTIAL. 3.5 is unchecked for area, 7.21 uses theta-JA as given, and 14.2 checks via size only.

### 44. Nothing to probe, or a probe point that spoils the net
- **Failure:** bring-up needs scratched mask and fly wires; or a test point on a fast or crystal net causes the fault it was meant to find.
- **Physics:** a test pad on a branch is a stub and a few tenths of a pF. A scope's ground lead needs ground beside the signal.
- **Numbers:** 1 mm pad, 2.54 mm pitch where possible. MEDIUM.
- **Myth:** "test points on every net".
- **Not where:** boards with through-hole parts, whose leads are test points.
- **Machine form:** each supply rail, reset, and programming net has at least one reachable point: a test pad, through-hole pad, connector pin, or passive pad of 0603 and up, not under another body. At least one ground point per board quarter (LOW). On FastNets a test pad must lie **on** the track, with branch length zero.
- **Status:** MISSING. 7.11 forbids test points on crystal nets only.

## 10. Ranked top 12 (MISSING or PARTIAL)

Each factor is my judgement, 1 to 5, for small two-layer boards. Score = likelihood × damage × determinism.

| # | Item | L | D | T | Score | First step |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | **16** Hot loop, measured automatically | 4 | 5 | 4 | 80 | Extend `_buck_stages` with the diode and input ceramic; report area and path on every converter |
| 2 | **1** Pour necks | 4 | 4 | 5 | 80 | Set `min_connection` in the project writer; prove it with a fixture |
| 3 | **3** Via count at layer changes | 4 | 4 | 5 | 80 | Minimum via cut on nets with a declared current |
| 4 | **9** Fast net over a gap, two-layer | 5 | 4 | 4 | 80 | Shadow test limited to role-derived FastNets |
| 5 | **18** Feedback sense point and length | 4 | 4 | 5 | 80 | FB net length and divider distance first, then the sense-point cut test |
| 6 | **28** ESD part on a stub, long ground | 4 | 4 | 4 | 64 | Pad-removal test: does the path go through the clamp? |
| 7 | **4** Same-net copper swallows a sense line | 3 | 4 | 5 | 60 | Declared `sense_taps`, cut test; prefer net ties |
| 8 | **22** Decoupling loop, automatic assignment | 5 | 3 | 4 | 60 | Assign by copper loop, report worst pins |
| 9 | **23** Private capacitor pins (VCAP, VREF, BOOT) | 4 | 3 | 5 | 60 | Topology test needs no names or declarations |
| 10 | **36** Sensor heated through the pour | 4 | 4 | 3 | 48 | Fill within 3 mm of the sensor, ground pad in the main pour |
| 11 | **7** Burst load on a thin rail | 4 | 4 | 3 | 48 | Resistance from regulator to pin × `icc_peak_a` |
| 12 | **39** Capacitor flex cracks | 3 | 5 | 3 | 45 | Distance and axis against declared break edges and screws |

Equal scores are ordered by how cheaply they reuse existing code. Next in line: **12** (weakly tied ground pieces), **2** (spoke width against current), **41** (metal bodies on copper), **24** (tracks under crystals), **34** (ADC filter position).

**Build order.** Items 1, 2, 3, 4, 7, 12 and 18 share the Piece graph and Throat. One module gives most of the table. shapely is only in the optional `artwork` extra today, so using it here means moving it to the core dependencies.

**False-positive guard (law 3).** Every threshold marked LOW starts as a report, runs over the golden boards, and becomes a warning only after its hits have been looked at.

## 11. Popular tips I would refuse to encode

| Tip | Why not |
| --- | --- |
| No 90° corners, for signal integrity | The effect is far below anything these boards can see. Rule 11.1 already treats it as craft |
| Acid traps at acute angles as a blocker | A legacy of old etching; modern fabs rarely care. Keep it a fabricator option |
| 3W spacing rule | Assumes the reference is about one track width away. On a two-layer board it gives false comfort (item 29) |
| 20H plane pullback | Weak and disputed evidence, meant for closely spaced plane pairs; meaningless on two layers |
| Always split AGND and DGND | Creates item 15. One ground with zoned placement is the default |
| Never split ground | Also wrong as an absolute: isolation, some high-current cases |
| 0.1 µF within 2 mm of every pin | Measures the wrong thing; the loop counts (item 22) |
| 100 nF + 10 nF + 1 nF per pin | Same package means nearly the same inductance; mixed values can add anti-resonance |
| Length-match everything; USB always 90 Ω | Only when edge time and length need it. Full-speed USB, I2C and slow SPI do not |
| Stitching vias every X mm, or λ/20 for all boards | Needs a top frequency. For 1 ns edges λ/20 is about 20 mm, so the 3 mm figure is for 2.4 GHz structures |
| Ground via within 1 mm of every signal via | The inductance grows only with the logarithm of distance (item 11) |
| Fixed amps per via, or 1 mm per amp | Off by factors, depending on copper and allowed rise; compute it |
| Remove ground under every crystal, inductor or IC | True for coils and antennas, and for some datasheets; usually harmful elsewhere |
| Ground guard ring round every sensitive track | Wrong net makes it worse (item 35); an unstitched guard track can couple more |
| Fill every empty area with ground | Without ties it makes items 12 and 13 |
| Remove all floating copper | Depends on speed and process; conflicts with a deliberate laser-board choice |
| Make the switch node as small as possible | Conflicts with current and heat (item 17) |
| Tracks must enter pads at the centre; teardrops everywhere | Cosmetic, apart from small annular rings or flex circuits |
| Ferrite bead on every supply pin | With a low-loss ceramic it can ring; needs a damping calculation. A circuit choice, not a layout rule |
| Any numeric antenna clearance taken from a video | Use the module's own footprint and datasheet, as rule 14.10 already does |

## 12. Brainstorm candidates not kept

**Already COVERED:** open via in an SMD pad (14.1); oversized exposed-pad vias (14.2); missing ground via at a pad (14.3); solid through-hole joints (14.7); empty or equal-priority zones (14.8); tombstoning by solid pour (14.9); copper in antenna keepouts (14.10, 14.17); copper under screw heads (14.11); crystal T-branches (14.13); misplaced footprint keepouts (14.16); plane under a sensing coil (9.1); redundant same-net copper (11.2); stale zone fills (the DRC runs with refill and save, and Gerber export uses `--check-zones`); unmatched layer stacks (13.2 to 13.5); fixed supply and capacitor rating rules (7.13 to 7.23).

**Merged into items above:** bootstrap loop (16, 23); snubber loop (21); common-mode choke voids (20); USB series-resistor position (26); shield and shell bonding (28, 30); thermistor reference rail (34); row-driver current (8); bulk capacitor position (7).

**Dropped as too rare here, too vague, or not decidable from the board:**
- Op-amp summing-node capacitance, transimpedance input cutouts, and speaker return paths. Sound physics, few such boards. Revisit with the first photodiode or audio project.
- Ethernet magnetics voids, RF feed impedance, matching-network position. Vendor templates needed first.
- Copper balance and warp on two-layer boards. 13.13 covers the four-layer case; small 1.6 mm boards seldom warp.
- Plugged and tented via chemistry, conductive filament growth, tin whiskers. Not visible to a layout check.
- Tall parts shadowing hand-solder joints, coin-cell removal clearance, microphone and light-sensor ports. Mechanical or assembly topics for another document.
- Optical crosstalk between an indicator LED and a light sensor. Real, but one line in a placement checklist.
- Thermocouple cold-junction placement, battery-pack sensing. No such project yet.

## 13. Before any of this is promoted

1. Pin a source for each MEDIUM number, or keep it a parameter that says "house value".
2. Every check needs a fixture that violates it on purpose (law 1) and a clean run over the golden suite (law 3).
3. Three existing rules need a decision, not only additions: **14.7** (it argues against solid power pads; item 2), **1.1** (any edge, and power across the board; item 32), and **5.3/7.6** (numbered inconsistently in code and rulebook, and silent about zones and vias).
