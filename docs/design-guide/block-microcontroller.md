[Back to the short guide](../how-to-design-a-pcb.md)

# Microcontroller core
- **Dangerous outputs** get a pull to "off" in hardware; use brown-out reset and watchdog.
- 100 nF at **every** supply pin, plus 1 to 10 µF per chip. Also the analog supply (AVCC, VDDA), even
  when no ADC is used. Internal regulator pins (VCAP, VREG_VOUT, V3) need their own capacitor and power
  only what the datasheet shows. [C]
- Reset: pull-up plus capacitor as the datasheet says. No capacitor on single-wire debug pins (UPDI,
  debugWIRE).
- **Boot pins** are read at reset. Nothing on them may force the wrong level: no LED, no strong pull, no
  chip output. [C]
- **Programming:** imagine a **blank** chip. Write down tool, wires, voltage and which pins or buttons
  start programming. Bring *all* these signals to a connector or test pads, with ground and supply.
  Nothing else on the board may hold these lines. Count every resistor on a pulled-up line: 10 kΩ up and
  10 kΩ into a transistor base leave only about half the voltage.
- **Way back after bad software:** a button, jumper or two marked pads that force the loading mode by
  hand (ESP32-C3: GPIO9 to ground, ESP32 and S3: GPIO0, RP2040: BOOTSEL). A pull-up alone is not a way
  back.
- **Supply pin of a programming plug:** wire it *straight* to the supply of the chip. Most programmers
  measure it and drive their signals from it; a resistor or diode in between breaks that. Say who powers
  the board while programming: only one of the two.
- **Clock:** USB and CAN need a crystal unless the datasheet says the internal clock is enough. Load
  capacitors: `C = 2 × (CL - 3 pF)` each, CL from the crystal's datasheet. [C] A new ATmega328P runs at
  1 MHz from its own clock until its fuses are set: write that step down.
- UPDI pin (new ATtiny and AVR): straight to the plug, or at most about 1 kΩ in series; no strong
  pull-up. [R]
- Status outputs of other chips are not always open-drain: STAT of the MCP73831 drives up to its 5 V
  supply when charging ends. Use a divider before a 3.3 V pin. [S]
- Check current per pin (plan 10 mA) and in total.

| Chip | To run | To program |
| --- | --- | --- |
| ESP32-WROOM-32E | EN 10 kΩ up + 1 µF; GPIO12 low at reset; GPIO0 high | EN and GPIO0 buttons or auto-reset, TXD0, RXD0 |
| ESP32-C3 | EN 10 kΩ up + 1 µF; GPIO8 10 kΩ up; GPIO2 up; GPIO9 not pulled low | GPIO9 low at reset; USB on GPIO18 (D-) and GPIO19 (D+), or UART |
| ESP32-S3 | EN as above; GPIO0 high; GPIO45/46 low or open | GPIO0 low at reset; USB on GPIO19 (D-) and GPIO20 (D+) |
| STM32F1 | BOOT0 low through 10 kΩ; NRST 100 nF to ground; VDDA, VSSA and VBAT connected (VBAT to 3.3 V without a battery) | SWDIO, SWCLK, NRST, GND, 3.3 V |
| ATmega328P | RESET 10 kΩ up; AVCC to VCC; AREF 100 nF to ground, nothing else | MISO, MOSI, SCK, RESET, supply, GND |
| RP2040 | flash chip, 12 MHz crystal, 1.1 V core output wired to both DVDD, USB_VDD and ADC_AVDD at 3.3 V | USB with 27 Ω in series, BOOTSEL button through 1 kΩ on flash CS |

  ESP32 radios draw bursts up to 0.5 A: a supply of at least 0.5 A, 10 µF plus 100 nF at the module. [S]
  The first ESP32 only: GPIO6 to 11 belong to the flash, GPIO34 to 39 are inputs only without pull-ups,
  ADC2 does not work with Wi-Fi. S3 with Octal PSRAM: GPIO35 to 37 are used. [S]
