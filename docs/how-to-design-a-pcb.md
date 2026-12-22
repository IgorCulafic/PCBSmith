# How to design a PCB

The short guide for any designer, human or AI, including small AI models. Read this page once from top
to bottom. Then work step by step and open a detail page only when a step or your circuit needs it.

It covers small boards: microcontrollers, sensors, regulators, motors, relays, LEDs, radio modules, up
to about 60 V and a few amps. **Not covered: mains voltage, medical, automotive and other safety
equipment.** If the customer needs one of these, say so and ask for a qualified person. A certified
module helps, but does not make the board around it safe.

## Three helpers

1. **The guide** (this page and the detail pages) teaches what to do, why, and what to avoid.
2. **Official documents** give the facts about your exact parts. See [look it
   up](design-guide/look-it-up.md).
3. **The checker** counts, compares and measures what you wrote down.

You write the design into one form. The form is plain JSON; a [worked
example](design-guide/example-design.json) shows how it looks, and [the form](design-guide/form.md)
explains every field. The checker is one Python file, [check_design.py](../tools/check_design.py), and
needs no other software:

```
python tools/check_design.py --blank > design.json     an empty form
python tools/check_design.py --facts MCP73831          verified facts of a part we know, ready to paste
python tools/check_design.py design.json --step 4      check steps 1 to 4
python tools/check_design.py design.json               check everything
```

**The rule of work:** fill in a step, run the checker for that step, correct every MUST FIX, answer
every PLEASE CHECK. Only then start the next step. If a later step makes you change an earlier one, run
the check again from there. If you cannot run programs, do the counting of the [final
check](design-guide/final-check.md) by hand and say that no program checked it.

- **Do not stop while MUST FIX is above zero.** The first run on a new design finds many mistakes; that
  is normal. Correct them one after the other. Ten runs are not unusual.
- Do not write the whole form in one go and check only at the end.
- Read a page when you need it. Do not read the source of the checker, the whole [part
  facts](part-facts.md) or the whole example; `--facts` gives you the one part you need.

**If you give the work to an AI:** many models stop too early. Run the checker yourself on what comes
back, and send its output back to the model until it reports no MUST FIX.

Never write something false or vague into the form just to silence the checker. "Not checked" with a
reason is a good answer; an invented page number is not.

## Who wins when two things disagree

1. Safety, and the limits in the datasheets of your exact parts. If the customer needs more than a part
   allows, take a bigger part.
2. What the customer wrote: the supply they have, what the board must do.
3. This guide.

The numbers in this guide are for the case that nobody told you better. When the datasheet gives a
value, a range or an example circuit, take that and use our formulas only to check it. Never make the
board do *less* than the customer asked because of a number in this guide. If the customer names a 3 A
charger, design for 3 A. If a wish really cannot be met, say so first, in plain words, and offer the
nearest thing that works.

Marks: [C] checked by PCBSmith's software, [S] read in a datasheet, standard, book or checked video, [M]
measured or computed by us, [R] rule of thumb, never a proof.

## The twelve rules that prevent most dead boards

1. **Read the datasheet of the exact order number.** Pin order, limits and required parts belong to the
   exact part and package, never to the family name. [C]
2. **Account for every pin of every part.** Each pin is on a net, or on a no-connect list with a reason.
   Tools miss a pin that is absent from the symbol, or that was marked "no connect" by habit. [C]
3. **Know the lowest, normal and highest voltage of every net.** Lowest and highest must lie inside the
   *recommended operating range* of every pin on it. Spikes must stay below the *absolute maximum*,
   which is a damage limit, not a working value. [C]
4. **Every supply pin gets its capacitor**, and every regulator the capacitors its datasheet asks for.
   [C]
5. **Every input has a defined level at all times**, also while the microcontroller is in reset. [C]
6. **Every coil or motor that is switched has a path for its current when the switch opens.** [C]
7. **Transistors: check drain, source and gate (or collector, base, emitter) by pin number.** Wrong
   transistor orientation was the only circuit check that was right every time on other people's boards:
   9 of 9 were real faults. [M]
8. **Compute heat for every regulator, transistor and resistor that carries real current.** [C]
9. **One unbroken ground** (one per side if the board has an isolation barrier). Keep one layer almost
   entirely ground and do not cut it with long tracks. [S]
10. **Decide how it is programmed, measured and repaired before you place parts.** [R]
11. **A passed ERC or DRC does not mean the circuit works.** Those tools check drawing and spacing, not
    whether the right things are connected. [M]
12. **Say what you do not know.** An honest open question is better than an invented number.

## The steps

### Step 1. Turn the request into facts

- **Do:** list every wish in the customer's words. List each supply with its lowest and highest voltage
  and the current it can give, and each load with its normal and highest current. Write whether each
  number is given, assumed or from a datasheet.
- **Why:** everything later is calculated from these numbers.
- **Avoid:** designing for the normal voltage only. Trusting a limit that only the program keeps.
  Forgetting that two supplies can be connected at once.
- **Form:** `step1_request`. **Details:** [step 1](design-guide/step-1-request.md)

### Step 2. Choose the parts and look up their facts

- **Do:** pick exact order numbers. For each chip, transistor, diode, module and connector copy the
  complete pin table, the supply range and the body size from the maker's document, with document and
  page. The customer brings a module without a document? Use what the customer wrote, mark it
  `not_checked`, and ask for its data.
- **Why:** same name does not mean same pins. A pin table from memory is a common source of dead boards.
- **Avoid:** facts from forums, shops or other AI models. Parts that only just reach their limit.
  MOSFETs that need 10 V at the gate when you have 3.3 V. A linear regulator that has to burn more than
  about half a watt. [R]
- **Form:** `step2_facts`, `step2_parts`. **Details:** [step 2](design-guide/step-2-parts.md), [look it
  up](design-guide/look-it-up.md)

### Step 3. Draw the circuit block by block

- **Do:** take the [building blocks](#building-blocks) your board needs and open each page. Order: power
  input and protection, regulators, microcontroller and programming, sensors, power outputs, connectors,
  test points.
- **Avoid:** copying a block without comparing it with the example circuit in your datasheet.

### Step 4. Make the pin table

- **Do:** put **every** pin on exactly one net, or on the no-connect list with a reason. Write the
  lowest and highest voltage of each supply net. Then read each net and ask: what drives it, what level
  does it have during reset, is its voltage allowed at every pin?
- **Why:** drawing tools often do not report a forgotten enable, ground or address pin.
- **Avoid:** two outputs on one line. An open-drain output without a pull-up. An output that swings to 5
  V on a 3.3 V pin. A status output that you believe to be open-drain without reading it.
- **Form:** `step4_nets`, `step4_no_connect`, `step4_voltages`. **Details:** [steps 3 and
  4](design-guide/step-3-4-circuit-and-pins.md)

### Step 5. Calculate

- **Do:** heat of each regulator, transistor and power resistor; input of a regulator at the lowest
  supply; LED current; dividers; fuse; whatever sets a current or a voltage. Write numbers, result and
  limit: the checker does the arithmetic again.
- **Avoid:** calculating at the normal voltage. Replacing the datasheet's coil or capacitor by a
  formula. Writing the limit so that the result fits.
- **Form:** `step5_calculations`. **Details:** [step 5](design-guide/step-5-calculate.md)

### Step 6. Place the parts

- **Do:** first connectors at the edge, holes and antenna; then the switching regulator as one tight
  group; then the controller; then power outputs; then the rest. Name for each capacitor which supply
  pin it serves and put it within 2 to 3 mm of **that pin** [R], on that side of the chip. In 16 of 35
  test designs a supply capacitor sat more than 6 mm away from its pin, often close to the chip but on
  the wrong side. [M]
- **How to write positions:** origin at the top left corner, x to the right, y down, the centre of the
  body in mm, rotation counter-clockwise. At rotation 0 pin 1 is at the top left and counting goes down
  the left side, as in KiCad's footprints; turn your datasheet drawing that way. `body_mm` is the size
  at rotation 0, along x then along y, with legs and pads. For a mounting hole write the area that must
  stay free.
- **Avoid:** overlapping bodies, parts under a plug, metal near an antenna, a temperature sensor near
  something warm.
- **Form:** `step6_board`, `step6_placement`, `step6_capacitors`. **Details:** [step
  6](design-guide/step-6-place.md)

### Step 7. Route

- **Do:** keep one layer almost entirely ground. Route the switching loop first, then power, crystal,
  USB, then the rest. Write width and current for each supply net.
- **Avoid:** cutting the ground with a long track. Heavy current in a thin track. Forgetting that the
  ground carries the same current back.
- **Form:** `step7_tracks`, `step7_layout`. **Details:** [step 7](design-guide/step-7-route.md)

### Steps 8 to 10. Check, order, first power-up

- **Do:** ERC and DRC, compare pins and footprints with the datasheets again, look at the pictures, go
  through the [final check](design-guide/final-check.md). Order a few boards. At the first power-up
  measure for shorts, use a current limit, and connect expensive loads last.
- **Avoid:** believing "no errors" without looking at how much was tested. Connecting the battery or the
  motor first.
- **Form:** `step8_before_order`, `step10_first_power_up`. **Details:** [steps 8 to
  10](design-guide/step-8-10-check-order-power-up.md)

## Building blocks

Open the page of each block that your board has. Do not open the others.

| Your board has | Open |
| --- | --- |
| a USB-C socket | [USB-C](design-guide/block-usb-c.md) |
| a voltage regulator, linear or switching | [regulators](design-guide/block-regulators.md) |
| a DC jack, supply terminal or lead-acid battery | [input protection](design-guide/block-input-protection.md) |
| a Li-ion or LiPo cell | [battery](design-guide/block-battery.md) |
| a microcontroller | [microcontroller](design-guide/block-microcontroller.md) |
| I2C or SPI parts, or 3.3 V and 5 V together | [buses and levels](design-guide/block-buses-and-levels.md) |
| a valve, fan, buzzer, lamp or relay to switch | [switched loads](design-guide/block-switched-loads.md) |
| a motor that turns both ways | [motor](design-guide/block-motor.md) |
| LEDs, light strips or buttons | [LEDs and buttons](design-guide/block-leds-and-buttons.md) |
| sensors or voltages to measure | [measuring](design-guide/block-measuring.md) |
| cables that leave the box, RS-485 or CAN | [cables](design-guide/block-cables.md) |
| a plug onto a Raspberry Pi or another board | [plug-on board](design-guide/block-plug-on-board.md) |
| anything at all | [every board](design-guide/block-every-board.md) |

Heard a rule somewhere else? See [popular advice that is wrong or half
true](design-guide/popular-advice.md).

## Before you hand it in

1. The checker reports no MUST FIX, and every PLEASE CHECK has an answer.
2. You went through the [final check](design-guide/final-check.md). It asks what no program can count.
3. Read the customer's text once more, sentence by sentence. Is each wish fulfilled at full size?
4. Assumptions, open questions and everything "not checked" are listed at the top of your answer.
5. The result is marked "needs human review". No design is approved by the one who made it.

## Doing it with PCBSmith

This section is for work inside this repository; for a design alone you do not need these links. An AI
writes the design as data (parts, pins, nets, positions), the software builds the KiCad files, routes
with Freerouting and runs the checks. The form of this guide is a first draft for people and AI models;
it is not yet read by the production commands.

- Start: [current state](current-state.md), [development setup](development.md), [production
  use](production-usage.md).
- Verified pin tables and limits of parts we have read datasheets for: [part facts](part-facts.md). Use
  these before your memory.
- The rules with their sources: [design rules](pcb-design-rules.md). Mistakes we made: [lessons and
  pitfalls](lessons-and-pitfalls.md).
- More depth, recalled by AI models and *not* verified: [layout and
  EMC](reference/tacit-knowledge/layout-and-emc.md), [power and
  circuits](reference/tacit-knowledge/power-and-circuits.md), [manufacture, assembly,
  test](reference/tacit-knowledge/fabrication-assembly-test.md), [discussion between three AI
  models](reference/tacit-knowledge/panel-discussion-2026-12-21.md).
- Books and videos in summary: [books](reference/books/README.md),
  videos (record kept locally), [which source to
  trust](reference/current-materials-knowledge-base-2026-07-14.md).
- How this guide was tested: [record](implementation/design-guide-test-2026-12-22.md). Short version: a
  small AI model did *not* design measurably better with it than without it. That test was made with the
  long version, without the checker and without looking things up; this version is not tested yet.
