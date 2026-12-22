[Back to the short guide](../how-to-design-a-pcb.md)

# Measuring voltages and sensors
- Divider so that the *highest* input stays below full scale. 100 nF from the ADC pin to ground **at the
  pin**. Check the case "board off, input still there": current then flows into the pin and can
  half-power the chip. At least 100 kΩ in series, or switch the input off. [R]
- Thermistor or potentiometer: feed it from the same reference as the ADC, so supply errors cancel.
- **Op-amp:** negative feedback goes to the **minus** input. Check input *and* output range on your real
  supply: LM358 works down to 0 V but only up to about 1.5 V below its supply. [S] Rail-to-rail types
  (MCP6002) near both ends at light load. No capacitor directly on the output: 10 to 100 Ω first. [C] A
  bias path for each input. An unused op-amp half: output to minus input, plus input to an existing
  voltage inside its range (for example the middle of a divider). [C]
- **Comparator** (LM393): open-collector output needs a pull-up; add a little positive feedback against
  chatter. Unused half: one input to ground, the other to a small voltage, output open. Never as a
  follower.
- Small signals: ground reference at the sensor, not at the motor. Filter near the ADC pin.
- Series resistors in front of thermocouple and bridge amplifiers: at most about 100 Ω. The input
  current through them is measured as signal: 2 × 1 kΩ can already mean some degrees of error. [M]
