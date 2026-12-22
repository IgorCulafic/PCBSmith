[Back to the short guide](../how-to-design-a-pcb.md)

# Switching a load with an N-MOSFET (low side)
For loads that run in one direction and have no other connection to ground.

- Load between supply and **drain**. **Source to ground.** Gate from the pin through 100 Ω. **10 to 100
  kΩ from gate to ground**, so the load stays off during reset. If the pin has a pull-up at reset, use
  10 kΩ or another pin. [C]
- Coil, motor, solenoid, long wires: diode **cathode to supply, anode to drain**, at the load connector.
  1N400x is fine for a relay; for fast PWM use Schottky or a fast diode. It must carry the load current.
  Never put this diode across a motor that runs both ways: it would short the driver. [C]
- Under PWM the diode carries the load current whenever the MOSFET is off: heat `Vf × I × (1 - D)`. Put
  it, and a supply capacitor, close to the MOSFET.
- The heavy path supply, load connector, drain, source, ground must be short and wide.

## Switching the plus side with a P-MOSFET
- **Source to the supply, drain to the load.** Resistor (10 to 100 kΩ) from gate to source: off by
  default. [C]
- If the supply is higher than the microcontroller's voltage, the pin cannot turn it off. Use a small
  N-MOSFET or NPN to pull the gate low. [C]
- When the supply is above 80 % of the V_GS limit, put a **series resistor** between the gate and that
  small transistor. With equal resistors gate-source and in series, the gate sees half the supply. A
  Zener without that resistor shorts the supply.
- One MOSFET blocks only one direction, because of its body diode.

## Relay
- Never straight from a pin: a small 5 V relay takes about 40 to 90 mA. Transistor as in [switched
  loads](block-switched-loads.md) (or NPN with base resistor) and the diode across the coil.
- Coil voltage is a real supply on the board. Contacts have their own current path and spacing. Contact
  ratings for DC are far lower than for AC above 30 V. A coil switched by the contacts needs its own
  diode. Mains on the contacts: stop, see the note at the top.
