# Trial boards: built to find faults (December 22, 2026)

Nine boards, from a night light with seven parts to a chip with solder balls 0.4 mm apart, were
designed only to break our tools. Each was built, routed, checked by KiCad and by our rules, and
then **looked at**: top, bottom and each copper layer as a picture. No board is meant to be ordered.
None is released, approved or simulated.

The boards are described in small files under `outputs/trial-boards-2026-12-22/` (not in git). The
bench that builds them is [`tools/trial_board.py`](../../tools/trial_board.py); it switches the job
supervision off and is registered as research only.

## The boards

| Board | What it tests | Open connections | KiCad's findings | Left as it is |
| --- | --- | ---: | --- | --- |
| Night light | 7 parts, wired and small parts mixed | 0 | none | |
| Coin | round, 12 lights, battery on the back | 0 | none | one ground pocket of 6.6 mm² without copper |
| Cat | inward corners, two eye holes, 8 colour lights | 0 | 2 print at the edge, 1 undriven reset pin | reset pin: my circuit lacks the part |
| Ring | big hole in the middle, 15 lights at an angle | 0 | none | |
| RP2040 | 56 pins, 0.4 mm apart, four layers | 0 | 1 capacitor on one ground spoke, 3 print | 9 part names do not fit |
| STM32 | 100 pins, four headers, four layers | 0 | none | 27 mm of supply track at 0.15 instead of 0.3 mm |
| Moon | antenna, sensors, USB-C on a curved edge | 0 | 4 print at the edge, 3 supply-pin warnings | |
| Motor | L shape, motor currents, switching regulator | 0 | 2 print at the edge | motor tracks thin for 1 to 5 mm at the chip, input supply for 4 mm; the regulator's heat pad has no via (rule 14.23 reports it) |
| Ball chip | 49 balls, 0.4 mm apart, no filled vias | **12** | 2 ground pads on one spoke | not possible with ordinary holes |

Print at the edge comes from the plugs' own drawings (USB sockets, screw terminals), which reach to or over the edge.
The motor board needed five more rounds; it and the ball chip were built with the final bench. The other seven were built
just before the finishing step and the last schematic change were added, and had nothing open.

## What was wrong, who found it, what changed

| Fault | Found by | Change |
| --- | --- | --- |
| **Every part on the back stated its angle 180° wrong.** The copper was right | comparing with KiCad's library | Writer corrected; the two places that read the angle back follow it |
| Outlines with inward corners and cut-outs were refused, and as one polygon the router gave up on easy connections | router | A rectangle with blocked areas (`_shaped_keepouts`) |
| Gaps to holes, and gaps a footprint sets itself, were not passed on | KiCad DRC | `required_clearance_mm`, never wider than the chip's own pin gap |
| Wide nets could not enter fine pins | router | Narrow entry within 3 mm of the net's own pad, never below the factory minimum, listed in `neck-downs.json` |
| A finished routing was thrown away: KiCad moves pads of slanted parts by a nanometre when saving | our own read-back check | Rounding accepted inside slanted parts, never for a part's position, tracks or vias |
| The antenna area of a module named 30 layers a two-layer board does not have | same | Only existing layers are written |
| Router said "0 unrouted" while two nets were missing | counting with KiCad | KiCad counts; pin escapes stay off by default |
| Large parts stood before the pins of other nets | **picture**, after the router failed | Placement keeps a 1.2 mm lane before each pin (`escape_lanes`) |
| Power tracks stayed thin for up to 27 mm | **picture** | Tracks are widened wherever there is room (`widen_tracks`); what stays thin is listed with its length |
| Motor driver turned with its outputs away from the motor plugs | **picture** | `turn_advice` compares four angles. The angle was a mistake in my input, not of the placer |
| Motor outputs crossing on the way to their plug, and a pull-up standing in front of them | **picture**, after every routing attempt failed | My input: a motor's two wires may be swapped, and a pull-up may sit anywhere on its net. Written into the guide |
| A refused routing attempt ended the whole build | the build | The bench goes on with the other attempts. The refusal itself was right: a track was below the factory's minimum |
| The router left one plain signal open with room on both sides | **picture** of the unfinished board | `finish_connections` draws leftover connections around the finished copper. For a fenced-in pin it redraws one neighbour; what has no way is named |
| Ground pockets without copper | **picture** | `stitch_ground` puts a via in each and about every 12 mm |
| Heat pads without a single via | **picture** | `heat_pad_vias`, and board rule 14.23 |
| Ground pins of chips hanging on one spoke | KiCad DRC | Solid joint for chips with five or more pins (`join_chip_pads_solid`) |
| Tracks cut through the inner ground layer | **picture** | Tracks stay on the outside of four-layer boards |
| Chip without its name, names on printed marks, names for screw holes | **picture** | Chips are named first; arcs, circles and rectangles count as print |
| Printed rectangles were invisible to our own checks | reading the code after that | Corrected in `library.py` |
| Names on one spot in the schematic: two nets, two supplies, a chip and a supply | **picture** | Names avoid each other; pins of one supply above each other share one mark |

Of the twenty, ten showed first in the pictures. For most of them KiCad reported nothing; for the crossing outputs
and the leftover signal it said only "not connected", and the picture showed why. That is the
main lesson. Where it was possible each became a check or a step of the bench, and a test
(`tests/unit/test_trial_board_fixes.py`).

## Boards made earlier with parts on the back

Twelve kept designs were measured. All state the back-side angle 180° wrong: aerosense-2f-r001,
bldc-esc-60a-r002, bunny-led, clover, dejan-led, montenegro-env-display, retro-pad (r001, r002, r003,
3x3) and thermometer (R005, R006). Their copper, holes and solder paste are right, and so are boards
soldered by hand from them. **Placement files for machine assembly made from them are wrong for the
back side** and must be made again. The files were not changed.

## Limits

- Placement is only partly automatic: the author fixes plugs, main chips, buttons and lights.
- The bench is not the production path. Production has the shaped outlines, gaps, narrow entry and
  the corrected angle; widening, stitching, heat-pad vias, solid joints, the finishing step and the angle advice run only
  in the bench so far.
- Chips with balls 0.4 mm apart need filled vias inside the pads, which we do not support.
- The rules for lanes, stitching distance and heat-pad spacing are rules of thumb.
- Pictures were judged by the same AI that built the boards.
