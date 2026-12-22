[Back to the short guide](../how-to-design-a-pcb.md)

# The form, field by field

Write plain JSON: no comments, no line break inside a text, no comma after the last entry. Voltages in
V, currents in A, lengths in mm. Look at the [worked example](example-design.json) beside this page.
References are letters plus a number (`R1`, `U2`); pins are `U2.14`; use the pin names of the datasheet,
such as `J1.A5`.

| Field | What to write |
| --- | --- |
| `step1_request.wishes` | one entry per wish: `customer_says`, `how` it is fulfilled or why it is impossible, `fulfilled_by` (references) |
| `step1_request.supplies` | `net`, `min_v`, `max_v`, `max_a` the source can give (your own fuse belongs into the calculations), `basis`: given, assumed or datasheet |
| `step1_request.loads` | `name`, `net` that feeds it, `normal_a` that lasts, `peak_a`, `basis` |
| `step1_request.temperature_c` | lowest and highest temperature of the air around the parts |
| `step1_request.max_board_mm` | the largest board the customer allows, not your board |
| `step2_facts` | one entry per kind of part with three or more pins; the name is exactly the `part` in the part list |
| `source` | `document` and `page` are needed; `revision` and `url` if you have them |
| `not_checked` | instead of `source`: why you could not check it |
| `pins` | **all** pins: `name` and `kind`. Extra, when true: `max_v` the pin accepts, `supply_v` of this pin alone, `pull`: a pull-up or pull-down inside the chip or on the connected module, with its value and where you read it; `no_capacitor` with the datasheet page |
| `supply_v` | lowest and highest *recommended* supply, not the absolute maximum |
| `dropout_v` | linear regulators and chargers: how much higher the input must be than the output. Switching converter: `"converter": true` instead |
| `body_mm` | size along x, then along y, at rotation 0, with legs and pads |
| `mount` | `smd` or `tht` |
| `numbering`, `pitch_mm` | where the pins are, see below |
| `step2_parts` | `ref`, `part`, `value`, `package`, `purpose`. Capacitors also `rated_v`. `body_mm` when there are no facts and the package is not a plain size like 0603. `plugs_onto` for a board that plugs onto another |
| `step4_nets` | net name and its pins. Every pin is here once or in `step4_no_connect` |
| `step4_no_connect` | pin and the reason |
| `step4_separate_grounds` | only for isolated circuits: ground net and why it never meets the main ground. A net is not grounded because its name says GND |
| `step4_voltages` | lowest and highest voltage of every supply net; other nets if you like |
| `step5_calculations` | `what`, `for` (references or nets), `expression` with numbers only (`+ - * / ** ( )`, `sqrt`, `ln`, `pi`), `result`, `unit`, `limit` like `<= 0.6` or `4.9 .. 5.1`. The limit comes from a datasheet or this guide, not from the result |
| `step6_board` | `width_mm`, `height_mm`, `layers` |
| `step6_placement` | `x_mm`, `y_mm` of the body centre, `rotation` counter-clockwise, `side`. `overhang_mm` when the part's drawing wants it over the edge. `pins_at_mm` for plugs onto another board: pins 1, 2 and 39. Pins stated there are also used to measure distances |
| `step6_capacitors` | capacitor and the supply pins it serves. The output capacitor of a switching regulator belongs to the output end of the coil, such as `L1.2` |
| `step7_tracks` | `width_mm` and lasting `current_a` of each supply net. The checker compares them with the 10 °C formula of [step 7](step-7-route.md) |
| `step7_layout` | short sentences for the person who routes: where the ground area is, which areas stay free of copper, what is routed first and how |
| `step8_before_order`, `step10_first_power_up` | your steps, in order |

**Kinds of pins**

| Kind | Meaning |
| --- | --- |
| `power_in` | the chip takes its supply here |
| `power_out` | gives a supply: regulator output, plus contact of a plug |
| `ground` | 0 V, also a ground tab or shield |
| `input` | only listens: enable, reset, gate, chip select |
| `output` | drives high **and** low by itself |
| `open_drain` | only pulls low, needs a pull-up |
| `io` | input or output, set by the program |
| `passive` | everything else: contact, diode, feedback, crystal, switch node, boost capacitor |
| `nc` | the datasheet says "no connection" or "do not use" |

**Numbering.** The checker works out where a pin is and measures to it. All drawings are seen from above
at rotation 0.

| `numbering` | Pins |
| --- | --- |
| `dual` | two rows: pin 1 at the top left, down the left side, then up the right side (SOIC, SOT-23, many modules) |
| `quad` | four sides: pin 1 at the top of the left side, then counter-clockwise (TQFP, QFN) |
| `single` | pins 1 to 3 down the left side, tab on the right (SOT-223, SOT-89) |
| `other` | anything else: the checker measures to the body only, so compare with the drawing yourself |

**What the messages mean.** MUST FIX: the form contradicts itself, breaks a limit you wrote down, or
misses something needed. PLEASE CHECK: it may be right; look, and write the reason into `assumptions` if
you keep it. A PLEASE CHECK can stay in the result. A message is wrong? Say so in your answer, do not
bend the form to silence it, and **never add or change a part only to silence a message**. First ask
which is wrong: the circuit, or what you wrote about it.

**Things outside the board** (display, probe, motor) are no parts. List what they draw in `loads`, put
their pins into the facts of the connector they plug into, and what you do not know into
`open_questions`.

**Parts we know.** When a name matches one of our checked part cards, the checker compares your pins and
highest supply with the card.
