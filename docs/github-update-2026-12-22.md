# Public repository update, 2026-12-22

Brings the public `main` from November 13 to December 22. Software, tests, rules and guides only.

## What is new

- **Circuit rules on the netlist** (section 7 of the [rulebook](pcb-design-rules.md)): enable pins, resets, dividers, gate drive,
  swapped pins, supply ranges, buck converters, current budgets and more.
- **Rules on the saved board** (sections 14 and 15): geometry, solder paste, heat, voltage drop and via current. See the
  [physics record](implementation/board-physics-and-fault-study-2026-12-21.md).
- **59 component cards** read from datasheets, and the [part facts](part-facts.md) made from them.
- **A design guide for people and AI models**: [short guide](how-to-design-a-pcb.md), detail pages, a form and
  `tools/check_design.py`, one file without other software.
  [Record and limits](implementation/design-form-and-checker-2026-12-22.md).
- **Readable schematics** as the normal output of preparation, footprint keep-outs in our own checks, multilayer rules.
- `tools/parallel_tests.py` runs the ordinary tests in independent parallel parts.

## Honest limits

- On other people's boards most circuit rules raise false alarms. There only rule 7.29 blocks; the others say "please check".
  Our own designs keep the strict levels. [Numbers](implementation/false-stops-2026-12-22.md).
- A small AI model did not design measurably better with the long version of the guide.
  [Test](implementation/design-guide-test-2026-12-22.md). The short version with form and checker is still being tested.
- Results stay capped at "needs human review". Nothing here is a new physical qualification.

## Not included

Kept locally, and marked "record kept locally" where a page mentions them: the two tests on other people's published boards
(they name projects and their faults), summaries of other people's videos, an unfinished placement study, manuscripts,
experiments and delivered boards. New datasheet PDFs are not included; the cards give the maker's address and SHA-256. A few
comments in the code still name such records.
