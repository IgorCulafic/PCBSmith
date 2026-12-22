[Back to the short guide](../how-to-design-a-pcb.md)

# Step 3. Draw the circuit block by block

Build the circuit from the [building blocks](../how-to-design-a-pcb.md#building-blocks) below. Work in
this order: power input and protection, regulators, microcontroller core, programming, sensors and
buses, power outputs, connectors, indicators and test points.

**Write down:** for each block, what each part is for.

## Step 4. Make the pin table (never skip this)

**Do.** For every part with three or more pins, list **all** pins from the datasheet of your package:

| Part | Pin | Name | Net | Why correct |
| --- | --- | --- | --- | --- |
| U2 | 3 | EN | VIN | must be high to run; open means off |

Then turn it round. For every net, list all its pins and ask:

1. What drives it? Never two ordinary (push-pull) outputs at once: that is a short. Shared lines are
   allowed only when the parts take turns (SPI MISO with chip selects, RS-485, CAN) or are open-drain.
   [C]
2. If only open-drain pins drive it, where is the pull-up? [C]
3. What is its voltage range? Is it allowed at every pin on it? [C]
4. What level does it have while the microcontroller is in reset or unpowered? [R]
5. If one supply is off, does current flow through this net into the unpowered chip? [R]

**Names that fool people.**
- An overline, `n`, `/`, `#` or `_N` means *active when low*. Output enable `~{OE}` on a supply means
  its outputs are **off for ever**. We found nine such chips on one published board. [M]
- Some pins called plain `EN` are also active low. We found three such chips. Only the datasheet tells.
  [M]
- `EN`, `SHDN`, `RESET`, `SLEEP`, `CE`, `CS`, `OE`, `BOOT` must have a defined level: tied, pulled by a
  resistor, or held by an internal pull that the datasheet promises. [C]
- `TX` of one chip goes to `RX` of the other. `SDA` to `SDA`, `SCL` to `SCL`. SPI: the microcontroller's
  MOSI goes to the other chip's data *input* (SDI, DI), its MISO to the other chip's data *output* (SDO,
  DO), SCK to SCK. [C]
- "Exposed pad", "EP", "tab" and "thermal pad" are pins too. Usually ground, not always.
- `NC` can mean "leave open" or "internally connected, do not use". Read the note.

**Write down:** the pin table and the net table. Every pin appears once in the pin table, and once in
either the net table or the no-connect list.
