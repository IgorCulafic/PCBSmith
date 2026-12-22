[Back to the short guide](../how-to-design-a-pcb.md)

# LEDs and buttons
- **Every LED, or every series string, has its own resistor** (not needed with a constant-current
  driver). Blue, white and modern green need about 3 V: on a 3.3 V supply they are weak and uneven.
- Many LEDs: count current per pin, per chip and per supply. WS2812B: up to 60 mA each, 100 nF each, 330
  Ω in series at the first data input, 5 V data level ([buses and levels](block-buses-and-levels.md)),
  large capacitor at the strip.
- Button: to ground, with a pull-up (10 kΩ, or an internal one). For buttons on cables: pull-up and ESD
  part at the connector, then 1 kΩ in series to the pin, 100 nF from the pin to ground. Check that an
  internal pull-up exists on that pin.
