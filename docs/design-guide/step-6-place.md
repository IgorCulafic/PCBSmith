[Back to the short guide](../how-to-design-a-pcb.md)

# Step 6. Place the parts

Placement decides whether the board can work. Routing only follows. Place in this order:

1. **Fixed things.** Connectors at the board edge with the opening facing out. [C] Mounting holes.
   Antenna. Displays, buttons and LEDs where the user needs them. Turn the customer's measures into the
   form's first: y counts *down* from the top edge. "20 mm above the plug edge" on a 30 mm board with
   the plugs at the bottom is y = 10, not 20. All six AI-made designs of one test had this wrong. [M]
2. **The switching regulator as one tight group** (see [buck layout](block-regulators.md)).
3. **The microcontroller**, turned so that its busiest side faces what it talks to. Then its capacitors
   directly at their pins, then the crystal. Do this for *every* chip: add up the straight distances from
   its pins to the plugs and chips they go to, at 0, 90, 180 and 270 degrees, wide tracks counted more.
   A motor driver with its outputs on the far side could not be routed well by any setting. [M]
   If two lines cross right at a plug, ask whether they may change places: a motor's two wires, the
   channels of a driver and most controller pins may. [C] Pull-ups go anywhere on their net, not in
   front of the pins of others. [M]
4. **Power outputs** near their connector, so that the heavy current runs a short way from input to load
   and back, not across the board.
5. **Sensitive parts** (ADC inputs, sensors, feedback, crystal) away from inductors, switch nodes,
   motors and hot parts.
6. **Everything else**, close to what it connects to. Leave test points and labels room.

Rules:

- **Protection sits at the connector.** The signal reaches the protection part first and then the chip.
  Its ground goes straight to the ground plane. [C]
- **A capacitor is close when its whole loop is small**: supply pin, capacitor, ground pin. Measure from
  the capacitor to the *pin*, not to the middle of the chip, and look up on which side of the package
  that pin is. Give it its own ground via right at its pad. 100 nF within about 2 to 3 mm. [S for the
  loop, R for the number]
- **Radio module:** antenna end at the board edge, or sticking out over it. No copper on *any* layer
  below or beside the antenna, no tracks, no parts, no screws. Keep metal, batteries and cables about 15
  mm away. Copy the exact keep-out drawing of the module. [S]
- **Temperature and humidity sensors** at an edge or corner, at least 15 mm from regulators, radio and
  power parts. The same for a thermocouple chip together with its terminal: these two sit close to each
  other. [R] Do not join them to the big ground pour: use thin tracks. The pour carries heat to the
  sensor; a slot helps only when no pour crosses the bridge beside it. [M: computed] Air must reach
  them.
- **Pads under a chip (exposed pad):** solder paste in windows covering 50 to 80 %, vias of at most 0.3
  mm in it. [C] By hand it needs hot air or a hot plate.
- **Heat:** first look up which net the hot tab is. On ground, supply or output: much copper, joined to
  other layers with several vias. On a switch node: only as much as needed, because it radiates. [S]
- **Mounting holes:** M3 needs a 3.2 mm hole. Keep other copper and parts out of a 7 mm circle on both
  sides (M2.5: 6 mm). Corner holes and edge connectors want the same place: check them against each
  other first. [R]
- **Large ceramic capacitors (1206 and up)** 5 mm away from break lines and screws, long side parallel
  to the break line: they crack. [R]
- **Leave every chip pin a way out.** Keep a lane of about 1.2 mm free in front of the pins: room for a
  via with its gaps. A capacitor may stand before the pin it serves, but a large part (shunt, inductor)
  0.7 mm in front of six fine pins locks in the four that go elsewhere. Then no router can finish. [M]
- **Room to work:** 0.5 mm between part outlines for machine assembly, 1 mm for hand soldering, 2 mm
  beside tall parts. Plugs, cables and screwdrivers need room too. [R]
- **Polarity and pin 1 visible** beside the part, not under it.

**Check with numbers.** For each part take centre and body size, turned if it is rotated. Every body
lies inside the board (except connectors and antennas that must reach over the edge), no two overlap,
none covers a mounting hole. Parts on opposite sides may overlap, except where pins come through. Test
pads: centre distance at least the pad diameter plus 0.5 mm, and 1 mm from the board edge.

**Write down:** position, rotation and side of every part, and why the critical ones are where they are.
