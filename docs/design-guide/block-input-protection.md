[Back to the short guide](../how-to-design-a-pcb.md)

# Input protection for a DC jack or terminal
- Order from the connector: fuse (or resettable fuse), TVS diode, reverse protection, capacitors, then
  the rest. A one-directional TVS in that place conducts when the plug is reversed and trips the fuse;
  if you do not want that, use a bidirectional one.
- **Fuse:** hold current about 1.5 times the highest *lasting* load (short motor starts do not count),
  derated for a warm box. Voltage rating above the supply. The tracks and wires behind it must survive
  until it opens.
- **Reverse protection, simple:** Schottky diode in series, costs 0.3 to 0.6 V and heat.
- **Reverse protection with a P-MOSFET:** **drain to the input, source to the load**, gate to ground
  through 10 to 100 kΩ. If the highest supply is above 80 % of the MOSFET's V_GS limit, add a Zener from
  source (cathode) to gate (anode): 10 V for a ±20 V gate, 6.8 to 8.2 V for a ±12 V gate. The gate
  resistor limits its current; check its heat. Drawn the other way round it looks fine and protects
  nothing. [C]
- **TVS:** standoff voltage at or above the highest normal supply, clamp voltage below what the *first
  chip behind it* survives. So the first regulator needs voltage room: about twice the supply. It clamps
  far higher than its name: SMAJ5.0A up to 9.2 V at full pulse. [S]
- **Plugging in a live 12 V or 24 V cable** rings with ceramic input capacitors, to twice the voltage
  and sometimes more. Add an electrolytic of 4 to 5 times the ceramic value, or choose parts rated for
  it. [M: simulated]
