[Back to the short guide](../how-to-design-a-pcb.md)

# I2C bus
- One pull-up on SDA and one on SCL. All parts on the same supply: pull up to that supply. Mixed 3.3 V
  and 5 V parts: pull up to 3.3 V only if the 5 V part accepts 3.3 V as high (many need 3.5 V) and both
  supplies are on together; otherwise use a translator ([buses and levels](block-buses-and-levels.md)).
  Modules often carry their own: count them in parallel. [C]
- Every device has a different address. Write the 7-bit addresses down. Set address pins as the
  datasheet shows. [C]
- SPI: a separate chip select for each part, each with 10 kΩ up, so that nobody talks during reset.
- Some sensors choose I2C or SPI with a pin (CS or PS): tie it as the datasheet says.

## Different logic voltages
- 3.3 V to 5 V: 74AHCT125 or 74HCT powered from 5 V. 5 V to 3.3 V: divider (for slow signals), or a
  buffer powered from 3.3 V with 5 V tolerant inputs.
- I2C: two BSS138 (gate to 3.3 V, **source to the 3.3 V side**, drain to the 5 V side), pull-ups on both
  sides; or PCA9306. Not TXB types: pull-ups on their pins must be above 50 kΩ. [C]
- Unused inputs of logic chips to ground or supply, whichever is the *inactive* level; unused outputs
  open.
