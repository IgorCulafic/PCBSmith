[Back to the short guide](../how-to-design-a-pcb.md)

# Final self-check

Answer each with PASS, FAIL, NOT APPLICABLE or UNKNOWN, and the evidence (pin, number, position). Fix
every FAIL. List every UNKNOWN as an open question.

**Let the program count.** `python tools/check_design.py design.json` finds pins that are missing or
used twice, nets with one pin, overlapping bodies, bodies outside the board, capacitors far from their
pin, wrong arithmetic and thin tracks. It covers parts of points 1 to 5, 11, 12, 15, 17 and 19. It
cannot judge the rest.

**The request**
0. Read the customer's text again, sentence by sentence. Each wish: where in the design is it fulfilled,
   *at full size*? Did a number from this guide, or a limit in the program, make the board do less? Then
   fix that.

**Circuit**
1. Every pin of every part is on exactly one net or on the no-connect list.
2. Every net has at least two pins. One pin alone is a forgotten connection (or a test point you can
   name).
3. Every electrical part in the parts list is in the nets, and the other way round.
4. Lowest and highest voltage of every supply: allowed at every pin connected to it.
5. Linear regulator: input at least output + dropout at the *lowest* supply. Every regulator: heat fine
   at the *highest*.
6. Sum of the currents the loads *can* draw fits each regulator, fuse, connector, track and the source.
7. Every enable, reset, sleep, boot, chip select, address and mode pin has a level that is right at
   reset.
8. Every MOSFET: which pin is the source, where does it go, what is the gate voltage when on and when
   off?
9. Every coil or one-way motor: diode there, cathode on the plus side? Two-way motor: *no* diode across
   it?
10. Every LED: resistor or current driver, right way round (current flows from anode to cathode),
    computed?
11. Every open-drain or open-collector output and every I2C line: pull-up, to the right voltage?
12. Signals between chips with different supplies: high level enough, not too high, and safe when one is
    off?
13. Two supplies at once: can one feed the other backwards?
14. USB-C: two separate 5.1 kΩ? D+ joined with D+, D- with D-?
15. All capacitors from the datasheets are there, with enough voltage rating?
16. A blank chip can be programmed: all signals reach a connector or pads, nothing else holds them?
    Every microcontroller pin can do the job it was given? Loading mode can be forced by hand?

**Board**
17. All bodies inside the outline, none overlapping (computed), connectors facing outward at an edge. If
    the board plugs onto another board: rows not swapped, seen from above?
18. Antenna at the edge, free of copper on all layers, and of metal parts.
19. Capacitors at their pins; switching loop tight; protection at the connector.
20. Heavy current: short, wide, both ways, away from sensors.
21. Hot parts have copper. Temperature sensors are away from them.
22. Ground layer unbroken; no fast signal crosses a gap.
23. Test points, polarity marks, pin names, revision, mounting.

**Honesty**
24. Assumptions and open questions listed. Things not checked or simulated are named.
25. Output is marked "needs human review". No design is approved by the one who made it.
