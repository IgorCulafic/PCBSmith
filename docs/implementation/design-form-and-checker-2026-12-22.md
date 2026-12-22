# Design form, checker and short guide (December 22, 2026)

> **Tested blind the same day:** no measurable gain for a weaker model. [Result, and the checks added after it](blind-test-3-2026-12-22.md).

The [blind test of the long guide](design-guide-test-2026-12-22.md) showed no gain from text alone.
Three things were built in answer, all usable by an AI model that does not have PCBSmith.

| Part | What it is |
| --- | --- |
| [Short guide](../how-to-design-a-pcb.md) | About 2,000 words instead of 9,100. The full text moved, word for word apart from links and small corrections, to 23 pages in `docs/design-guide/`, opened only when a step or a circuit needs them |
| [Form](../design-guide/form.md) | One JSON file with fixed fields for each step, and a [worked example](../design-guide/example-design.json) |
| [Checker](../../tools/check_design.py) | One Python file without other software. Checks up to a chosen step, so the next step starts from a clean one |

To hand it over, copy `docs/how-to-design-a-pcb.md`, `docs/design-guide/`, `docs/part-facts.md`,
`tools/check_design.py` and `ai_assets/components/` with the same folder names.

## What the checker finds

Missing answers and sources; pins missing, used twice, unknown or open without a reason; pins swapped
against our reviewed part cards; nets with one pin; a supply joined to ground; inputs without a level;
missing pull-ups; an output that swings higher than the listening pin allows; supplies outside a chip's
range; a linear regulator with too little input; capacitor ratings; wrong arithmetic and broken limits;
overlaps, parts off the board; capacitors far from the *pin* they serve; swapped rows and wrong holes on
a Raspberry Pi add-on; thin tracks. A test breaks the example once for each of 47 such faults and
demands the matching message.

It cannot judge whether the circuit does what the customer wants or whether the facts are true. Its
output says so, and never approves.

## Tried on what exists

- **Old designs.** The 36 designs of the blind test were converted into the form; one had unreadable
  JSON. In 16 of 35 a supply capacitor was more than 6 mm from its pin (35 pins), often close to the
  chip but on the wrong side. This assumes pin 1 at the top left, which the old task did not state, so
  some of these may be a matter of convention.
- **Pin positions** were compared with KiCad's own footprints: SOIC-14, SOT-23, SOT-23-5, SOT-23-6,
  TQFP-32, QFN-56, RFM9x and ESP32-C3-WROOM-02 agree within 0.01 mm along the rows. SOT-223 and SOT-89
  needed a layout of their own; it agrees along the row too. Across, the checker takes the outer end of
  the leg, about 1 mm outside the middle of the pad.
- **Two trials with a small model** (Claude Haiku 5.5) on tasks 4 and 6, which were already spent. Both
  ended without open findings, after 11 and 10 checker runs. In one the checker made the model move five
  capacitors that were 8 to 16 mm away. In the other the Raspberry Pi rows were right; five of six
  earlier designs had swapped them.

The trials improved the tools, not only the designs:

| Seen in a trial | Change |
| --- | --- |
| The model added four needless pull-ups because the form could not say that the plugged-on board has them | `pull` can be stated at a pin; the guide forbids changing a part only to silence a message |
| A regulator with too little input passed | `dropout_v` and a check |
| Capacitor voltage was not checked | `rated_v` and a check |
| "Too far from U1.6", without saying where the checker believes U1.6 is | The message gives the position, the form page explains the numbering |
| "How much was checked?" | The output starts with counts |
| A limit with a remark behind it was refused | Accepted |

Checked separately: the first command of the guide, run in Windows PowerShell, wrote a file the checker
could not read (UTF-16). It reads both now.

## Limits

- **This is not a measurement of better designs.** Two trials, spent tasks, no judge. The trial models
  could also see general project notes. A new blind test with fresh tasks is needed.
- A clean form can still describe a bad circuit. The model wrote some limits itself.
- The checker believes the pin kinds and supply ranges that the form states, except where we have a
  card.
- Production commands do not read the form yet.
- Not run on KiCad files; it checks the form only.

Found on the way: three of our part cards (ESP32-C3-WROOM-02, NE555, SN74HC595) described a GND pin as a
supply. Corrected.
