# Test of the design guide on a small AI model (December 22, 2026)

**Question.** Does [How to design a PCB](../how-to-design-a-pcb.md) make a small AI model design better boards?

**Answer.** Not measurably. The first version made the designs worse. The improved version did no better and no
worse than no guide. The text was corrected after both rounds; the last corrections are not measured.

## How it was done

- A separate agent wrote six customer requests (T1 to T6) with parts lists and sealed answer keys, 17 or 18 points
  each. It did not see the guide. The guide's author read tasks and keys only after the guide was frozen for
  that round and the designs were judged.
- Designer: Claude Haiku 5.5, read-only helper agent, no project files, handbook or memory. The transcripts show
  that each run opened only its own files.
- Two arms: the task alone, or the guide first. Three runs per task and arm, 36 designs. None was discarded.
- Judges (Claude Opus) saw task, key and designs under random names and were not told that arms exist. Round 2 had
  two independent judges per task; they agreed on all 324 key decisions.
- The protocol was fixed first. "Missed" includes "cannot tell".

## Results

| Per design | Round 1 without | Round 1 with | Round 2 without | Round 2 with |
| --- | --- | --- | --- | --- |
| FATAL and SERIOUS points missed (of about 13 to 14) | 0.56 | 1.00 | 0.67 | 0.89 |
| Designs with no FATAL point missed | 9 of 9 | 5 of 9 | 8 of 9 | 9 of 9 |
| MINOR points missed | 0.11 | 0.44 | 0.22 | 0.11 |

Round 2 is the result. The difference is 6 against 8 missed points in nine designs each: too small to mean
anything.

## What went wrong, and what was changed

| Seen | Cause | Change |
| --- | --- | --- |
| All three light-strip boards limited to 8 to 17 % brightness, fuse and tracks too small | Guide: "plan for 0.5 A at most" from USB, although the customer supplies a 3 A charger | Customer's facts and datasheets win over the guide's numbers; size for what the load can draw; two re-runs were right |
| All three motor boards used 22 µH where the datasheet example gives 6.8 µH | Guide: ripple 20 to 40 % "of the load" | Take the datasheet's value first; percentage refers to the converter's rated current |
| Motor current limit above the stall current (2 of 3) | Guide: limit "fits the stall current" | Limit between running and stall current |
| Programmer supply wired through 10 kΩ (2 of 3) | Guide: use that pin "only to sense" | Wire it straight |
| 1 kΩ in front of a thermocouple amplifier (1 of 3) | Probably the guide: "series resistor" at every cable | At most about 100 Ω there |
| Raspberry Pi header rows swapped in 5 of 6 designs, both arms, not in the key, found by both judges | Nobody mentioned it | New block B16, positions taken from KiCad's template |
| No way to force loading mode by hand (3 of 6 in task 1) | A pull-up counted as enough | New rule in B6 |

**The lesson:** a general number in a guide beats better information in the head of a small model, even when the
guide says elsewhere that the datasheet wins. One design wrote that it rejected the datasheet's inductor "because
the rule is based on the load". Write defaults only as a fallback, next to the place where the real value is found.

## Review by two other AI models

Before round 1 GPT 6.3 Astra and Gemini 4 Neon criticised the draft. They received the guide text only. They found
real errors, among them: resistor power given as if full rating were allowed, a diode across motors that run both
ways, a missing series resistor at a Zener, and a battery circuit whose drawing direction was not given. Neither
they nor the author saw that the 0.5 A rule would do harm; one of them asked for it to be stricter. Only the test
showed it.

## Limits

- **The tasks were too easy to show a gain.** Without the guide the model already met about 95 % of the serious points.
  The parts lists gave pin tables and limits, which is half of the work. Whether the guide helps a weaker model, or
  a task without such a list, is unknown.
- **Looking things up was forbidden in the test**, for both arms. In real use a model should look up official
  documents; a section about that was added to the guide afterwards. The test says nothing about guide plus look-up.
- Three runs per cell show large effects only. Judges and designers come from the same maker.
- Designs with the guide are longer, so a judge could have guessed the arm.
- Nothing was routed, simulated or built.
- All six tasks are spent. The corrections after round 2 (B16, current limit, inductor, fuse, status outputs) were
  checked against sources, but not tested on a model.
- In round 2, 8 of 23 serious mistakes (missed points and extra faults of the first judge) could have been found
  by a small program: pins in no net, bodies overlapping or off the board, capacitors far from their pin. That
  points to checks, not more text, as the way to help small models.

Raw material (tasks, keys, designs, judgements, scores) is local in `outputs/guide-test-2026-12-22/`.
