[Back to the short guide](../how-to-design-a-pcb.md)

# Step 5. Calculate

Do these with numbers, for the worst case. State the formula and the result.

| What | Formula | Accept when |
| --- | --- | --- |
| Regulator heat | `P = (Vin_max - Vout) × I`; `Tj = Ta + P × θJA` | Tj at least 25 °C below the limit |
| Resistor heat | `P = V² / R` or `I² × R` | at most **half** of the full rating. Usual full ratings: 0402 0.06 W, 0603 0.1 W, 0805 0.125 W, 1206 0.25 W. Voltage limit: 0402 50 V, 0603 75 V |
| LED resistor | `R = (V - Vf) / I` | 1 to 5 mA for an indicator. Vf about 1.9 V red, 3.0 V blue/white/modern green. Repeat with the highest supply |
| MOSFET heat | `P = I² × R_DS(on)`, with R 1.5 times higher when hot. With PWM add `0.5 × V × I × (t_rise + t_fall) × f` | same Tj limit. Above a few kHz use a gate driver or a small gate charge |
| Base resistor (bipolar transistor only) | `R = (Voh - 0.7 V) / (I_load / 10)` | base current below 10 mA; for loads above 100 mA use a MOSFET, whose gate resistor is simply about 100 Ω |
| Divider to ADC | `Vadc = V_max × R_bottom / (R_top + R_bottom)`; R_bottom goes from the ADC pin to ground | below the ADC full scale at the *highest* voltage, with 1 % resistors at their worst |
| Feedback divider | `Vout = Vref × (1 + R_top / R_bottom)` | within 2 % of the target before tolerances. Vref and formula from the exact part (LM317 and 1117-ADJ: 1.25 V sits between output and ADJ, R from output to ADJ 120 to 240 Ω) |
| I2C pull-up | `R_min = (V - 0.4 V) / 3 mA`; `R_max = 1.18 × t_rise / C_bus`. t_rise 1000 ns at 100 kHz, 300 ns at 400 kHz; C_bus 20 to 100 pF on a small board | on one small board 4.7 kΩ at 100 kHz and 2.2 kΩ at 400 kHz are normal. Long cables need the calculation |
| Burst on a rail | `C = I × t / ΔV` | supply dip below 0.1 to 0.2 V |
| Track voltage drop | `R = 0.5 mΩ × length / width` (same units, 35 µm copper); `V = I × (R_supply + R_ground)` | the load still gets its minimum voltage; usually below 3 %, there and back |
| Buck duty, ripple | **take L from the datasheet's table or example.** Check at the *highest* input: `D = Vout / Vin`; `ΔI = (Vin - Vout) × D / (L × f)` | ripple 20 to 50 % of the *converter's rated* current, not of your smaller load. Inductor saturation at least `1.3 × (I + ΔI/2)`, better above the chip's current limit. Its heating current above I. `D / f` longer than the chip's minimum on-time |
| Boost currents | `I_in = Vout × Iout / (0.85 × Vin_min)`; `D = 1 - Vin_min / Vout`; `ΔI = Vin_min × D / (L × f)`; `I_peak = I_in + ΔI / 2` | I_peak below the switch limit and the inductor's saturation current, with 30 % room |
| RC filter | `f = 1 / (2π × R × C)` | well above the signal, well below the noise |
| Battery life | `hours = usable capacity / average current taken from the battery` | count LEDs, dividers, regulator idle current; convert the load current through a switching regulator |

**Ceramic capacitors lose capacitance under voltage.** A small 10 µF 6.3 V X5R part keeps only about 2
to 4 µF at 5 V. [R] Use a higher voltage rating, a larger case, or two parts. Use C0G/NP0 for timing,
filters and crystals. [C]

**A capacitor has more than a capacitance.** Two things were missing in nearly every AI-made design. [M]
- *Electrolytic and tantalum at a switching regulator:* name a type with a stated **ripple current**
  rating and **ESR**. The input capacitor carries about half the load current (at half duty). At the
  output, `ripple voltage = ΔI × ESR`; the regulator's datasheet may also want a *lowest* ESR.
- *Timing longer than about a second:* state tolerance and **leakage**. The current that still charges
  the capacitor at the end must be at least ten times the leakage [R]; otherwise film, a smaller
  capacitor with a counter chip, or a controller.

**Write down:** every calculation, with units.
