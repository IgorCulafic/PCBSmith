[Back to the short guide](../how-to-design-a-pcb.md)

# Cables and field buses
- Every wire that leaves the box meets protection first: ESD or TVS part, series resistor, sometimes a
  filter.
- RS-485 and CAN: 120 Ω at the **two ends** of the cable only (make it a jumper), TVS made for the bus,
  a ground wire. RS-485: driver enable pulled to "receive". CAN: standby or silent pin to normal. Logic
  side of the transceiver at the controller's voltage. [S]
- An idle RS-485 pair needs a defined level: a fail-safe transceiver, or a pull-up on A and a pull-down
  on B.
- One-Wire sensors: 4.7 kΩ pull-up.
- A second board on the cable may bring its own supply: join the grounds and signals, put a jumper in
  the supply.
- Use keyed plugs. If a plain header must carry power, choose an order that survives turning it round,
  such as GND-V-GND. V-GND-signal is wrong: turned, it puts the supply on the signal. Print name and
  voltage beside each pin. [R]
