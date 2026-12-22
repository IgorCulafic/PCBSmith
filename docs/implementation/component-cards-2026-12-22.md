# Component cards for common parts, and rules that use them (2026-12-22)

The real-mistakes test (record kept locally) left 25 missed mistakes that need a fact
from a datasheet. This batch adds the facts for common parts and five rules that read them.

## What was added

- **42 new cards, 59 in total.** Transistors and diodes (2N7002, BSS138, AO3400A, AO3401A,
  MMBT3906, MMBT2222A, BC847, BC857, BAT54/A/C/S, BAV99), regulators and references (LM4040,
  TL431, TL432, MCP1700, LM1117 adjustable and 3.3 V, LM317, LP5907, AP63203, TPS2116), analog,
  logic and drivers (LM358, LM393, MCP6002, PCA9306, TXS0108E, SN74AHCT125, ULN2003A, DRV8833),
  controllers (RP2040, ESP32-WROOM-32E, ESP32-S3-WROOM-1, STM32F103C8T6, ATmega328P) and others
  (MCP73831, W25Q128, WS2812B, SN65HVD230, THVD1410, BME280).
- **Recognition by name and package** (`recognise_part`), whatever symbol a project draws. Similar
  numbers with another pinout or body are refused; tests hold 13 such numbers.
- **Rules 7.38-7.42** in `netlist_card_rules.py`: real pinout, ordered package, demanded
  connections, input voltage range, gate voltage. Rule 7.19 knows single 5 V tolerant pins, 7.20
  single supply pins, 7.30 the 1117/LM317 divider.
- **`tools/check_component_cards.py`** compares every pin name, limit and demand with the text of the
  cited PDF page. [How to write a card](../component-card-guide.md).

## Faults found in our own work

- **Flyback design: the LMV431 had cathode and reference swapped.** The card and the generator
  said 1 = K, 2 = REF. The datasheet (SNVS041G, p3 and the numbered outline on p33) says
  1 = REF, 2 = CATHODE, 3 = ANODE. A board built from it would not regulate. The old card called
  this "cross-checked", which is true for the TL431 and false for this part.
- **Flyback design: the UCC28881 was on a 5.3 mm wide footprint.** The body is 3.9 mm (SLUSC36B p30).
  It now uses KiCad's `SOIC-8-N7`, which also omits the pad of the missing lead 7.
- Both are corrected in the generator. **Flyback files made before this date still have both
  faults and must not be built.** That includes `outputs/flyback-r001` and `outputs/flyback-r002`, which
  were not altered.
- The ATtiny84A card cited the datasheet of the older ATtiny84. It now cites DS40002269A.
- LM2596 ON/OFF may stay open; the card demanded ground. LMV431 and UCC28881 current limits were
  25 °C values and are now the ones over temperature.
- KiCad symbols derived from a derived symbol (THVD1400D) loaded with no pins and no error.

## Measured

- Cards against datasheets: 58 of 59 agree in the tool. For the last (MCP73831) the PDF text splits
  "67 k" into "6 7 k"; the page was read by eye. Three PDFs are encrypted and need the
  `cryptography` package, which is not installed in the project environment.
- On the 37 real designs of the test, 61 of 626 semiconductor parts were recognised before the
  regulator and controller cards arrived. **The new rules catch none of the 25 missed mistakes.**
  Those involve parts without a card (DRV8434S, LMV331, ENC624J600, nPM1300, ZXMP10A17), parts
  drawn without a part number, or facts that are not about one chip. Cards were chosen as common
  parts, not to fit that set. No new false stop appeared, and four doubtful warnings went away.
- Our own retained designs: 75 of 82 readable, no finding.
- Fault sets: the second set went from 60 to 65 of 100 caught, the first from 121 to 119 of 166. Known
  good circuits still get no blocker. The two lost catches were wrong: the datasheets allow the
  STM32 NRST pin (internal pull-up, DS5319 p66) and the LM2596 ON/OFF pin (SNVS124G p4) to stay
  open. Three other faults on the STM32 board now block instead of warn.

So the value shown so far is the two faults in our own design. How often the rules help on other
people's boards needs a new blind test.

## Limits

- A card helps only for its exact part. Same name from another maker: pinout only, no limits.
- One-letter pin names (G, S, D, A, K) are found on almost any page, so the tool proves nothing for
  them. Their evidence is the drawing, looked at for the MOSFETs, diodes and references.
- Not expressible yet: series resistors that a pin needs, conditional connections, and boot levels
  of the STM32 (they are in its reference manual, which is not pinned).
- The new PDFs (about 77 MB) stay on this computer and are not in git; each card holds the
  official address and SHA-256. MPU-6050 has no recorded address.

## Verification

5,541 tests, no failure, 51 skipped; static gates passed; all ten golden boards regenerated clean
through KiCad 10.0.6, the flyback with its corrected pins and footprint. The live R2 case was
skipped: it is pinned to KiCad 10.0.3.
