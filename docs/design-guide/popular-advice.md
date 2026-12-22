[Back to the short guide](../how-to-design-a-pcb.md)

# Popular advice that is wrong or half true

| You will read | Better |
| --- | --- |
| "Never use 90° corners" | Harmless below several GHz. 45° is just neat |
| "Split analog and digital ground" | One solid ground. Separate by *placement* |
| "Put 100 nF + 10 nF + 1 nF at every pin" | In the same case size the small ones add almost nothing and can resonate. One 100 nF per pin plus a larger one |
| "Fill every gap with ground" | Loose slivers help nobody. Join top and bottom ground with vias all over the board, delete islands |
| "Match impedance and length of everything" | Only for really fast signals. Unbroken ground helps all |
| "A ferrite bead on every analog supply" | With a ceramic capacitor it can ring. Use one only with a reason |
| "The width calculator gives the needed width" | It gives heat only. Often voltage drop decides |
| "It is only a slow clock" | The steepness of the edges counts, not the clock rate |
| "No ground under the inductor or crystal" | Fine with shielded inductors, useful under crystals. Sensing coils and antennas are the exception |
| "Signal / ground / power / signal is always best" | Two ground layers with power on the outside is often better on small boards |
| "The TVS near the chip" | At the connector |
| "Tie unused pins to ground" | Unused logic *inputs* to their inactive level, which may be the supply. Outputs never. Op-amps and microcontroller pins as the datasheet says |
