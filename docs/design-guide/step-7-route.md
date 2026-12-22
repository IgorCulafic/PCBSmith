[Back to the short guide](../how-to-design-a-pcb.md)

# Step 7. Route

Decide first which layer is ground and how each current returns. Then route: switching loop, power,
crystal, USB and other sensitive nets, the rest. Fill the ground areas last.

- **Two layers:** parts and most tracks on top, the bottom layer almost entirely ground. If a track must
  dive to the bottom, keep it short and cross at right angles. Never let a fast signal cross a gap in
  the ground below it. [S]
- **Four layers:** signal / ground / ground / signal, with supplies as wide tracks or areas on the
  outside: then every signal layer lies next to ground. [S] If layer 3 is a supply plane, keep fast
  signals on layer 1. Do not run tracks on the ground layers. [C]
- **When a fast signal changes layer, put a ground via nearby**, so its return current can follow. [S]
- **Track width by current** (35 µm copper, outer layer, 10 °C rise, IPC-2221A fit [C]; the drop often
  decides first):

  | Width | Current at +10 °C | Resistance per 100 mm |
  | --- | --- | --- |
  | 0.25 mm | 0.9 A | 197 mΩ |
  | 0.5 mm | 1.4 A | 98 mΩ |
  | 1.0 mm | 2.4 A | 49 mΩ |
  | 2.0 mm | 3.9 A | 25 mΩ |
  | 3.0 mm | 5.3 A | 16 mΩ |
  | 5.0 mm | 7.7 A | 10 mΩ |

  Signals 0.2 to 0.25 mm. Power 0.5 mm or more. The *narrowest* place counts, also inside a pour. The
  ground return carries the same current as the supply. Inner layers often have half the copper (17.5
  µm): twice the resistance, plan with half the current.
- **A wide track does not fit between fine pins.** Leave the pin at pad width and widen as soon as the
  neighbours allow, within about 3 mm. Then look at the *length* of what stayed thin: 1 mm is normal,
  20 mm is a fault. [M]
- **Join the ground of both sides everywhere.** Tracks fence off pockets of the ground area. A pocket
  without a ground pad stays empty, and no check reports it. Put one ground via in each pocket and one
  about every 12 mm over the whole board. [M]
- **Vias for current:** at most 1 A per 0.3 mm via and never fewer than two: 4 A needs at least four.
  [R]
- **Feedback track** starts at the output capacitor, runs away from inductor and switch node. The
  divider sits at the feedback pin, so the sensitive node is short. [S]
- **Current sensing:** two separate thin tracks from the inner edges of the shunt's pads. [S]
- **USB on most small microcontrollers is "full speed" (12 Mb/s)**; check yours. Keep D+ and D-
  together, short, over unbroken ground. On short tracks exact impedance and length matching do not
  matter. At 480 Mb/s they do. [S]
- **SPI or LED data longer than about 10 cm:** 22 to 47 Ω in series *at the driving end*. [R]
- **Crystal:** as near as possible, short tracks, no other signals nearby or below. Ground below it is
  fine. [S]
- **Solder joints on ground pours:** thermal spokes for parts soldered by hand; enough spoke width or a
  solid joint where amps flow. [C] Fine-pitch chips from the oven: solid joint, spokes find no room
  between the pins. [M]
- **No open vias in small solder pads.** They suck the solder away. [C]

**Default sizes that nearly every factory can make** (check your factory): track and gap 0.2 mm, via 0.3
mm hole in 0.6 mm pad, copper to edge 0.3 mm or more (0.5 mm for cut panels), silkscreen text 1 mm high
with 0.15 mm lines, holes 0.2 to 0.4 mm larger than the lead (a square 0.64 mm pin measures 0.9 mm
across the corners). [R]

**Above 15 V, more distance** between bare pads and pins of different nets: 0.25 mm up to 30 V, 0.4 mm
up to 50 V, 0.5 mm up to 100 V (IPC-2221B, sea level). Boards without solder mask above 30 V: 0.65 mm.
[S]

**Write down:** width of every power net, what is on each layer, where the ground is cut and why that
does no harm.
