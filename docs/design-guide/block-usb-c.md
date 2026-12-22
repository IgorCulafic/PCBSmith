[Back to the short guide](../how-to-design-a-pcb.md)

# USB-C power input (5 V)
- CC1 to GND through its own 5.1 kΩ, CC2 to GND through **another** 5.1 kΩ. Never one shared resistor,
  never open: many chargers then give nothing. [C]
- All VBUS pins together, all GND pins together. Data: join both D+ pins, join both D- pins. [C] SBU
  pins stay open.
- ESD protection part (for example USBLC6-2) at the connector, for D+, D- and VBUS.
- **How much current?** The two 5.1 kΩ resistors are enough for a USB-C charger to switch on 5 V, and it
  gives what is printed on it. If the customer supplies or names a charger (for example 5 V, 3 A), use
  it: socket, fuse and tracks for the full load. The same board may one day hang on a laptop port that
  offers only 0.5 A: let the microcontroller measure CC1 and CC2 (above about 1.2 V: 3 A, 0.7 to 1.2 V:
  1.5 A, below: 0.5 A) and reduce the load, or start with the load off, and write it down. If nobody
  names a source, plan for 0.5 A. [S]
- At most 10 µF directly on VBUS by the standard; bigger capacitors go behind a regulator or soft
  switch. [S] In practice LED boards on a charger carry 100 to 470 µF there: allowed if you say so.
  Metal shell to ground.
- Never feed VBUS from the board. With a second supply use a diode in each path or a power switch that
  really blocks backwards; a single MOSFET does not. [C]
