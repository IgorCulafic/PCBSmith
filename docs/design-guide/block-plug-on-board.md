[Back to the short guide](../how-to-design-a-pcb.md)

# Boards that plug onto another board
- Take pin 1, the direction of counting, holes and outline from the mechanical drawing of the *other*
  board. Draw both boards seen **from above**, one on the other, and compare the net at each position.
  Two swapped rows put 5 V on 3.3 V pins. In our test this was wrong in five of six designs. [M]
- **Raspberry Pi, 40 pins**, seen from above, header along the top edge: the *even* pins (2, 4 = 5 V, 6
  = GND) are the row at the board edge, the *odd* pins (1 = 3.3 V) the inner row, pin 1 at the left. On
  a 65 × 56 mm add-on board with the origin at the top left: pin 1 at x 8.4, y 4.8 mm; pin 2 at x 8.4, y
  2.2 mm; pin 39 at x 56.6. Holes 2.7 mm at 3.5 mm from the left and top edge, 58 mm and 49 mm apart.
  The socket sits on the bottom side. [S]
- Look at the height of the parts below: a board longer than 65 mm hits the USB and network sockets of
  the Pi. Use a taller socket or a cut-out. [R]
