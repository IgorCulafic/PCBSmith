[Back to the short guide](../how-to-design-a-pcb.md)

# Battery (one Li-ion or LiPo cell)
- Use a cell with a built-in protection board, or draw a complete protection circuit. Stop the load at
  about 3.0 V.
- Battery plugs are sold with **both polarities**: print + and -, use one fixed cell, measure before the
  first connection. Do not put the reverse protection of [input protection](block-input-protection.md)
  between charger and cell: a diode stops charging, and the MOSFET can switch on from the charger while
  the cell is reversed. [R]
- Charger voltage and chemistry must match the cell (4.2 V or 4.35 V Li-ion, LiFePO4 differs). Charge
  current at most half the capacity (0.5C) or the cell's limit if lower. No charging below 0 °C or above
  45 °C. MCP73831: current in mA = 1000 / R_PROG in kΩ (10 kΩ gives 100 mA). [S] Check charger heat: `(5
  V - 3 V) × I`.
- A real load on the battery pin confuses the end of charging. If the device runs while charging, use a
  power-path charger, or this circuit: Schottky from USB 5 V to SYSTEM; P-MOSFET with **drain to the
  battery, source to SYSTEM**, gate to USB 5 V, 100 kΩ from gate to ground. Turned round, its body diode
  would push 5 V straight into the cell: **fire hazard**. [R]
- Never charge a CR2032, not even through a resistor.
- Sleep current: a 1117 regulator alone takes about 5 mA. Use a regulator with a few µA. Make battery
  dividers large (for example 2 × 470 kΩ) with 100 nF at the ADC pin, and measure slowly: it needs a few
  tenths of a second to settle.
