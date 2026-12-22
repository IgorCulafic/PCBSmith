# Fewer false stops, December 22, 2026

The second blind test (record kept locally) left 77 false circuit blockers among 97. This change
corrects their causes and adds facts to three part cards. The rules are listed in the
[rulebook](../pcb-design-rules.md).

## On the boards the corrections were made with

These numbers show that the causes are gone. They are not a score, because the rules were written while
looking at these boards.

| 56 boards of the second blind test | before | after |
|---|---|---|
| false circuit blockers | 77 | 0 (13 of them now a warning or a remark) |
| real circuit blockers | 20 | 20 |
| documented mistakes caught or partly caught | 13 | 13 |
| circuit warnings | 562 | 425 |

Three documented mistakes that were missed before are now flagged: a boot pin decided by another chip
(E03-2), a pin used by the module's Octal PSRAM (E08-1) and crossed SPI data lines (F11-1). They were
added because of those misses and are not blind catches.

## On 40 fresh boards: hardly any effect

The corrections were frozen at `822127f` and run beside the old rules (`5671ecf`) on 40 public KiCad
boards drawn at random by an agent that did not know the rules. Plan, board list, findings and verdicts
were sealed in that order in `outputs/fresh-boards-2026-12-22`. Two judges read every blocker of either
version, and 40 random warnings, without knowing which version raised what.

| Circuit blockers | old rules | corrected rules |
|---|---|---|
| total | 48 | 46 |
| real | 1 | 1 |
| debatable | 4 | 4 |
| **false** | **43** | **41** |

Of the 40 sampled warnings 1 is real, 3 are debatable and 36 are false. 10 of the 40 boards get at least
one false blocker, and two boards (G03, G18) give 29 of the 41. As a control, both versions repeat their
known results on the earlier 56 boards (97 and 21 blockers).

So correcting the causes seen on one set of boards does not carry over to other boards. The real finding is
an LED across 5 V without a resistor when reset is pressed (G27); it was checked by hand.

These boards have no documented mistakes, so they say nothing about missed faults. One judge noticed a
fault that was not reported, confirmed in the netlist: on G12 the active-low enable of all nine 74HCT4067
multiplexers is on +5V, which switches them off for good. A check for this existed in rule 7.26 but did
not know the pin name `E`. It was then extended ([rulebook](../pcb-design-rules.md)); on all 133 boards it
now reports these nine chips and no other. That is not a blind result, since the change was made for G12.

## How often each rule was right when it blocked

Blockers of the frozen rules on the three sets of boards, each unseen at the time (133 boards):

| Rule | real | debatable | false |
|---|---|---|---|
| 7.29 transistor pins | 9 | 0 | 0 |
| 7.8 USB-C | 3 | 0 | 12 |
| 7.12 USB data pair | 2 | 0 | 4 |
| 7.10 open drain | 2 | 0 | 9 |
| 7.9 I2C pull-up | 4 | 8 | 24 |
| 7.24 supply pins | 5 | 1 | 56 |
| 7.26 outputs joined | 1 | 0 | 39 |
| 7.27 direct current | 1 | 0 | 64 |
| 7.13, 7.20, 7.32 | 0 | 0 | 7 |
| all | 27 | 9 | 215 |

Only 7.29 has earned the right to stop a foreign board. On our own designs the same rules raise no blocker
and no warning (160 design files), because there the part data comes from our own specification.

## Decision: only 7.29 stops a foreign board

Igor approved this on 2026-12-22. `tools/external_review.py` keeps 7.29 as a blocker and reports every other
circuit blocker or warning as "please check", former blockers first. `rule_severity` in `review.json`
keeps what the rule itself said. Style remarks, KiCad's own findings and the board-geometry rules are
unchanged. PCBSmith's own designs keep the strict severities.

With the current rules the boards of all three sets get 10 blockers, all real, on five boards (nine
judged, the tenth is documented by its maker as A08-3). 43 former blockers and 944 former warnings now say
"please check". The rules are not more accurate than before: 18 of the 27 real blockers above are now among
those. The record of 7.29 is also thin, because its nine judged blockers come from only four boards.

A rule earns blocking by being right on boards nobody tuned it on; add it to `BLOCKING_RULES` with that
evidence.

## Second round, after the verdicts were sealed

Most new causes lay in how the reader understands other people's parts. Corrected, each with a test:

- values such as `R_4k7_0402` and the EIA code `R1002` (10 kOhm, read as 0.1 Ohm before);
- switches, diodes and bridges whose symbols call a terminal a supply or an output;
- net ties, and pull-ups to a supply that is fed through a diode;
- a regulator's output pin and tab, and a fixed voltage or logic family in the value that differs from
  the reused symbol (`AMS1117-2.85`, `74HCT4067`);
- bus pin names used as straps, and a 74x595 clear input called SCL;
- resistor heat that depends on what one chip output does is a warning, not a blocker.

On the same 40 boards this leaves 12 blockers: 1 real, 4 debatable, 7 false. All 20 real blockers and 13
catches of the blind test remain, and the invented fault sets are at 120 of 166 (119 before) and 65 of 100.
**The 7 is not a score**: these boards are now spent too. The last honest figure is 41 false of 46.
