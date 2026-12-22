[Back to the short guide](../how-to-design-a-pcb.md)

# Step 8. Check

1. ERC on the schematic; DRC on the board, including "schematic and board agree" and unconnected nets.
2. Compare the pin table again with the datasheets, not with your own symbol. If the symbol is wrong,
   everything agrees with it and all tools are happy. Do the same for each footprint, and for the
   polarity of each diode, LED and electrolytic.
3. Follow each supply from the plug to the last load with a finger, and the ground back.
4. Look at the picture of the board, top, bottom and 3D: connector directions, polarity, text, overlaps.
   Then each copper layer alone: empty ground pockets, tracks cut through a ground layer, thin pieces in
   power tracks, a chip without its name. No check reports these. [M]
5. Print it 1:1 and lay the real parts on it.
6. Simulate what can be simulated and name what was not.
7. **Make sure the check really ran.** "No errors" may mean "nothing was tested": look at the number of
   things checked. This has fooled us. [M] Do not believe the autorouter's own count either: one
   reported "0 open" with two whole nets missing. Let the DRC count. [M]
8. **Parts on the back:** compare one part's angle and pin 1 in the assembly file with the board picture.
   Tools mirror differently, and a wrong angle turns a part by 180° while all checks pass. [M]

Tools are wrong in both directions. On other people's boards 215 of 251 of our own software's "stop"
messages were false, and a frozen version found only 4 of 68 known mistakes. [M] So explain each finding
with the datasheet: fix it, or write down why it is not a fault.

## Step 9. Order

- Send files made from exactly the board that passed the checks, with filled copper areas.
- Open the exported files in a separate viewer: outline, holes and slots, copper, solder mask, paste,
  text.
- State thickness, copper, layers, finish. Factory build: parts list with exact order numbers, and check
  every rotation in the factory's preview, above all SOT-23, diodes, LEDs, ICs and USB connectors.
- Order a few first. Keep spare parts.

## Step 10. First power-up

1. Look for solder bridges and turned parts. Without power, measure the resistance from each supply to
   ground and between supplies.
2. Leave out or disconnect the expensive loads and the battery. Use a supply with a **current limit** a
   little above what the board should need: 50 to 100 mA for simple logic, 200 to 300 mA for radio or
   switching boards. Set the normal voltage first, then connect. Do not creep up slowly on a switching
   regulator: it draws more current at low voltage.
3. Measure every supply before connecting the next stage: input, after protection, each regulator.
4. Check for heat (thermometer or camera; a finger only near, not on, unknown parts). Then program a
   minimal "blink", then test each function alone. Before each heavier load raise the current limit to
   what that step needs.
5. Connect the real loads last. Measure the supply during start-up and at full load.
6. Write down what you measured. Nothing is proven until then.
