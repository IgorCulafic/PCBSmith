# Panel discussion: what goes wrong on small boards

Held 2026-12-21 at the owner's request. Three reviewers answered independently, were then shown
where they disagreed, and finally tried to break the checks proposed from their answers:
**Astra** (OpenAI `gpt-6.3-astra`), **Gemini** (Neon, High) and a **Claude** agent that was told
not to look at this repository. The moderator was the Claude session that maintains it. Only
general questions were sent; no project files, names or designs.

Everything here is recalled by language models, not sourced. Agreement between them is weaker
evidence than it looks: they learned from much the same material. Pin a number to a datasheet
before it may stop a board. "RoT" marks a rule of thumb.

## What all three named without prompting

1. **Back-powering.** A powered chip or pull-up feeds an unpowered chip through its input diodes.
   Its supply hangs at 1.5-2.7 V, so it never resets cleanly. A series resistor protects the diode
   but not against this: 10 kohm still passes 0.3 mA.
2. **Hot-plug ringing.** Cable inductance and ceramic input capacitors ring above the supply.
3. **Two sources on one supply**, above all USB plus a jack or the board's own regulator.
4. **Wrong level during reset.** An LED or pull on a boot pin, or a gate pull-down fighting a
   chip's internal pull-up, decides what happens before firmware runs.
5. **The switching loop of a buck**, not the distance to its capacitor.

## Where they disagreed, and how it ended

| Question | Outcome |
| --- | --- |
| Can hot-plug ringing exceed twice the supply? | Yes. The moderator said no and was wrong. A ceramic loses capacitance as voltage rises, so the peak goes higher. A simulation with 12 V and 1 uH gave 28 V with 0.1 ohm and 42 V with none; the second figure depends strongly on the assumed capacitor curve. Twice the supply is not an upper bound |
| Does a bulk capacitor damp it? | Only through its resistance. A 1 uF electrolytic or a low-resistance polymer type does nothing. RoT: 3-4 times the ceramic value |
| Does a TVS fix it? | Not by being there. An SMBJ24A clamps near 39 V, too late for a 36 V part |
| More than 10 uF on USB VBUS a fault? | A compliance limit on plug-in charge, not a board killer. Advice above 22 uF |
| Maximum loop of 3 mm, 10 mm or 25 mm2 for a buck? | All withdrawn. A TO-263 part cannot meet them. Compare with the smallest loop that package allows |
| Feedback track below 5 mm? | Withdrawn. Distance from the switch node and the divider's resistance matter; length only adds area. Put the divider at the feedback pin |
| Assume at least 110 C/W for SOT-223? | Two against, one for. Rejected: wrong in both directions. Use the board's own copper (rules 15.x) |
| 10 kohm limit for a divider into an ADC? | Not universal. A capacitor of 10-100 nF at the pin makes 100 kohm fine for slow readings |
| Screw-head keepout | 1.8 x hole is a *diameter*, not a radius (M3 button head 5.7 mm, washer 7.0 mm) |

## Advice repeated online that they reject

All three, unprompted, rejected the first six.

- **"90 degree corners reflect or trap acid."** Irrelevant below several GHz and with modern etching.
- **"Split analog and digital ground."** Traces cross the gap and their return current detours. One
  solid plane, separated by placement.
- **"100 nF + 10 nF + 1 nF on every pin."** In one package size they have the same inductance and can
  resonate against each other.
- **"Fill every empty area with ground."** Slivers and islands are not a return path. Keep one layer
  nearly unbroken.
- **"Length-match and impedance-control everything."** For full-speed USB, SPI and I2C on a small
  board millimetres do not matter; an unbroken return path does. High-speed USB is different.
- **"A ferrite bead on every analog supply."** With a ceramic it is a resonant circuit.
- "The trace calculator gives the minimum width." It gives a temperature rise for a long trace. On
  low-voltage boards the voltage drop often decides first.
- "10 MHz is slow." The edge time decides, not the clock.
- "Never put ground under an inductor or crystal." Fine with shielded inductors; useful under most
  crystals.
- "Signal / ground / power / signal is the default four-layer stack." Two ground layers with power
  routed on the outside usually suit small boards better.

## Which existing checks they distrusted

| Check | Criticism | Our state |
| --- | --- | --- |
| LDO heat (3 of 3) | Datasheet thermal resistance comes from a test board | 7.21 says so in its finding; 15.1 now uses the real copper. Burst loads need average, not peak, current: not handled |
| Decoupling distance (2 of 3) | Only the supply side is measured, not the ground return | Partly true: `production_decoupling` measures traced loops, plane returns stay unverified |
| Ceramic capacitor derating (1 of 3, another agreed) | A voltage ratio ignores package size; a small 10 uF part can lose three quarters | True. Needs makers' curves on cards |
| I2C pull-ups (2 of 3) | Resistors in parallel, and those on plugged-in modules | Parallel value is judged; modules cannot be seen |
| Pin types (1 of 3) | MCU pins are "bidirectional" and connectors "passive", so rules stay silent | True, and the largest limit of all netlist rules |

## What became a check

Each trigger was changed by the reviewers' counter-examples, and those correct circuits are now
permanent tests that must stay silent (`tests/unit/test_netlist_practice_rules.py`): two BME280 on
SPI, a 74HC4051 channel, a USB board with a "5 V out" header, a CMOS input lifted by a pull-up.

| Rule | Check | Changed by the discussion |
| --- | --- | --- |
| 7.33 | 3.3 V output into a 5 V CMOS input | LVC removed (its threshold is not a fixed fraction); pull-ups understood |
| 7.34 | Two equal I2C devices at one address | A separate reset line no longer excuses it; SPI use recognised |
| 7.35 | Large capacitor on an op-amp output | Advice, except for a follower |
| 7.36 | Hot-plug risk | Advice only; bulk capacitor must be large enough |
| 7.37 | Regulator or jack feeding USB VBUS | Follows fuses and beads; headers of unknown direction ignored |
| 14.18 | Soldered pad without paste, or an exposed pad flooded with it | Total coverage, not one opening; footprints with their own paste setting or drawn openings are left alone |

## Worth building next, and what each needs

1. **Supply-state model** (which supplies can be on while others are off). Needed for back-powering
   and reset levels, which all three ranked highest. Needs: a declared list of supply sources.
2. **I2C address on component cards**, to catch different parts that collide (MPU-6050 and DS3231 at
   0x68; BMP280 and BME280 at 0x76). Needs: an address field with a datasheet source.
3. **Reset-state pulls and boot pins on microcontroller cards.**
4. **MOSFET gate voltage against the voltage its on-resistance is specified at.** Needs: MOSFET cards.
5. **Load current through ground copper that a sensor uses as reference.** The 15.x solver can
   already compute it; it needs the pairs of pads to compare.
6. **Assembler rotation.** Cannot be derived from the design. Needs a verified angle per order code;
   until then "unknown", not "passed".
7. Lead diagonal against hole size; plug clearance at the board edge; programmer needs a target
   voltage pin and reset; a switched supply that empties its parent's capacitors.
