[Back to the short guide](../how-to-design-a-pcb.md)

# Linear regulator (LDO)
- Input and output capacitor as in the datasheet, typically 1 to 10 µF ceramic. 1117 types (AMS1117,
  LM1117) want 10 to 22 µF *with some resistance*: tantalum or electrolytic. With plain ceramic they may
  oscillate. Newer CMOS types (AP2112K, MCP1700, LP5907) are made for ceramic: prefer them. [S]
- `EN` tied to the input (if its rating allows) or driven. Leave it open only if the datasheet says so.
- Tab to the net the datasheet says, with copper for heat.

## Buck converter (step down)
- Follow the datasheet's circuit *and* its layout picture. Inductor saturation current above the peak
  current. If the chip has no internal low-side switch ("asynchronous"), the catch diode is needed:
  cathode to the switch node, anode to ground, Schottky, voltage above the highest input. [C] A
  `BST`/`BOOT` pin needs its capacitor to the switch node.
- **The critical loop** is input capacitor, switch, diode (or low-side switch), ground, back to the
  capacitor. Its current jumps. Put the ceramic input capacitor right at the VIN and GND pins, all on
  one layer. [S] The catch diode comes within 5 mm of the chip too; 8 to 19 mm were seen in AI-made
  designs. [M] For a boost converter the critical loop is on the *output* side.
- Switch node copper: short, only as wide as current and heat need. No sensitive tracks near it.
- Feedback divider at the FB pin, taking the voltage at the output capacitor. Fixed-voltage versions
  have no divider. [C]
