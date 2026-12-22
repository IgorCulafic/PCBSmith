[Back to the short guide](../how-to-design-a-pcb.md)

# Step 2. Choose the parts

**Do.** For each function pick an exact order number and read these datasheet pages: absolute maximum
ratings, recommended conditions, pin table for *your* package, typical application circuit, layout
advice.

- **Ratings need room.** Capacitors: marked voltage at least 1.5 times the highest voltage across them,
  2 times for ceramics and tantalums (tantalums can burn). [C] MOSFETs and diodes: 1.5 to 2 times.
  Resistors: use half of their power rating at most. [R]
- **Linear regulator or switching regulator?** Heat in a linear regulator is `P = (Vin_max - Vout) × I`.
  Temperature is `Tj = T_ambient + P × θJA`. In SOT-23 (about 200 °C/W) 0.3 W is already +60 °C; in
  SOT-223 with some copper (about 60 to 100 °C/W) 0.5 W is easy and 0.8 W needs good copper. [R] Above
  that use a switching regulator. From 12 V or 24 V down to 5 V or 3.3 V at more than about 50 mA, use
  one from the start.
- **Dropout.** `Vin_min` must be at least `Vout + dropout`. Include diodes, fuses and cable. A 1117 type
  needs about 1.1 to 1.3 V more than its output, so it cannot make 3.3 V from one Li-ion cell. [S] This
  rule is for linear regulators. A buck converter also needs some headroom (maximum duty cycle), a boost
  converter needs the input *below* the output.
- **MOSFET.** The datasheet must state R_DS(on) at the gate voltage you really have. Threshold voltage
  is where it *barely starts* (often 250 µA), not where it is on. From a 3.3 V pin use a part specified
  at 2.5 V. "IRF" types specified only at 10 V are wrong here. Check `V_GS max`, often only ±8 to ±12 V.
  [C]
- **Logic levels.** A 3.3 V output does not safely drive a 5 V CMOS input (74HC, WS2812B: 0.7 × 5 V =
  3.5 V). Use 74HCT or 74AHCT powered from 5 V: they accept 2.0 V as high. Compare the lowest output
  high with the needed input high. A 5 V signal must not reach a pin that is not 5 V tolerant. [C]
- **Connectors.** Rough contact limits: JST-PH 2 A, JST-XH 3 A, 2.54 mm pin 3 A, micro-USB 1.8 A. [R]
  Choose keyed connectors for power.
- **Microcontroller pins.** Make a table: function, pin, and proof that this pin can do it (ADC channel,
  PWM, I2C, input-only, 5 V tolerant?). Leave out the pins used by flash, crystal, boot and debugging.
- **Footprint.** Compare pad numbers, pitch, body size and pin 1 with the package drawing (top view),
  also for connectors and two-pin parts. SOIC-8 exists in two widths; push buttons have pins joined in
  pairs. [C]
- **Mating parts.** For each connector note the plug that fits, and draw the cable pin by pin.
- **Buildable.** For hand soldering avoid parts whose pads are hidden underneath, and use 0603 or
  larger. Check that the part can be bought.

**Goes wrong.**
- Same name, other pin order. Examples from the KiCad symbols [M]: MCP1700 in SOT-23 is GND-OUT-IN, in
  SOT-89 and TO-92 it is GND-IN-OUT. 2N3904 in TO-92 is E-B-C, BC547 is C-B-E. TL431 and TL432 are
  mirrored in SOT-23. The tab of a 1117 is the *output*, the tab of a 7805 is ground.
- A suffix that changes the chip: 74HC against 74HCT (input levels), TJA1051T against TJA1051T/3 (the
  second has a separate supply pin for its logic side). [R]
- Using the headline current of a boost converter as output current. It is the switch current.

**Write down:** a part table: reference, order number, package, why this part, highest voltage it sees
against its limit.
