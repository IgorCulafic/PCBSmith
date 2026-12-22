[Back to the short guide](../how-to-design-a-pcb.md)

# Motor driver
- Continuous rating above the running current, peak rating above the start current.
- **Adjustable current limit:** set it between the running and the *stall* current, about 1.5 to 2 times
  running, so that a blocked motor is really limited. A limit above the stall current protects nothing.
  Also stop the motor after a time when it does not arrive. [R] Motors that run both ways need an
  H-bridge with its own internal diodes, no diode across the motor.
- Electrolytic of at least 100 µF at the motor supply pins plus 100 nF. [R]
- Enable or sleep pin pulled to "off", so nothing moves during reset. Sense and charge-pump parts as in
  the datasheet. Motor current stays out of the sensor ground. Braking pumps the supply up: the driver
  and *all* chips on that supply must survive it. More capacitance or a TVS helps.
