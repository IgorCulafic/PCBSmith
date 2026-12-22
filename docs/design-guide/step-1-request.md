[Back to the short guide](../how-to-design-a-pcb.md)

# Step 1. Turn the request into facts

**Do.** Write down, and mark each as *given* or *assumed*:

- Supply: source, lowest / normal / highest voltage, available current. Can two supplies be connected at
  once (USB and battery, USB and jack)?
- Loads: voltage, normal current, peak or start current. A brushed motor that starts or is blocked draws
  `supply voltage / winding resistance`. If the resistance is unknown, assume 5 to 10 times the running
  current and say so. [R]
- What goes in and out of the board, and how long the cables are.
- Temperature, moisture, enclosure, board size, height, mounting. The air inside a closed box is warmer
  than outside: take the highest outside temperature the customer names plus the warming by the board
  itself. Nobody named one? Use 50 °C, not 25 °C. [R]
- How it is programmed, who assembles it (iron, hot plate, factory), and how many are made.
- What is dangerous if it stays on (motor, heater, valve, charger)? It needs a safe state without
  firmware and a limit in hardware: fuse, thermal fuse or current limit.
- What must happen when power fails, the microcontroller hangs, or a cable is pulled.

Typical supply ranges when nobody tells you: [R]

| Source | Real range | Note |
| --- | --- | --- |
| USB | 4.4 to 5.5 V | unknown source: 0.5 A. Named charger: its real current, see [USB-C](block-usb-c.md) |
| One Li-ion / LiPo cell | 3.0 to 4.2 V | "3.7 V" is only the middle |
| "12 V" lead-acid battery, not in a vehicle | 10.5 to 14.8 V | vehicles are out of scope: 6 V when starting, spikes above 40 V |
| 12 V or 24 V adapter, regulated | ±5 to 10 % | old unregulated ones give far more without load. Rings to twice the voltage and above when plugged in live |
| Two AA alkaline | 1.8 to 3.3 V | |
| CR2032 | 2.0 to 3.3 V | only a few mA. 10 to 40 Ω inside when fresh, far more when cold or old |

**Goes wrong.** Designing for the normal voltage only. Forgetting that two sources can be on together.

**Firmware is not a fuse.** Size connector, fuse, tracks and supply for what the load *can* draw (30
LEDs of 60 mA are 1.8 A), not for a limit that only the program keeps. A brightness limit in the program
is an extra. [R]

**Write down:** the fact list, and a **power budget**: every load, its supply, its normal and peak
current, with the sum per supply, compared with what the source can give. Work backwards from the loads
to the plug: a switching regulator takes `Vout × Iout / (Vin × 0.85)` from its input, a linear one takes
the same current as its load.
