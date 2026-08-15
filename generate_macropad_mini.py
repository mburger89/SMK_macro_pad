#!/usr/bin/env python3
"""SMK Macro Pad 4x4 -- "mini" variant: the board shrunk to the key field.

Same circuit, same nets, same schematic and the same footprint library as
generate_macropad.py. The only thing that differs is placement -- so this
module imports that one and rewrites build_pcb(), rather than forking two
thousand lines. (The sister repo keeps two near-identical generators and
has already paid for it: commit b439f3d had to fix one bug in both files.)

WHAT SHRANK, AND HOW
  120 x 100mm -> 76.5 x 90.65mm: 36% narrower, 42% less area.
  * The 4x4 matrix is mechanical and immovable, so it sets the floor: the
    socket courtyards reach 9.7mm left and 7.9mm right of each key centre,
    which is what fixes the width at 76.5mm.
  * The old board's whole east electronics column is gone. Everything in it
    moved to the BACK, into the three clear bands between the key rows.
    Courtyard-to-courtyard those bands are only 4.05mm, but the real
    obstacles under a key are just the Ø5.2 centre hole, two Ø3.0 leg holes
    and the two socket pads -- which leaves 8.90mm, enough for the RP2040.
  * The RM2 stands on end in the north strip with its antenna edge against
    y=0, so the datasheet's 18.5mm RF keepout falls off the board and costs
    no area at all. The old board spent 18.5 x 14.5mm on it.

WHAT IS UNVERIFIED
  Everything the base generator lists, plus: the antenna now shares the
  north edge with the USB-C cable, about 62mm away. That is the least
  favourable neighbour for a 2.4GHz antenna, and it was chosen deliberately
  to save 8mm of board height. Treat as pre-production until measured.
  See docs/superpowers/specs/2026-08-15-macropad-mini-variant-design.md.

CAUTION -- back-side parts. Most electronics here are placed on B.Cu using
generate_macropad.py's side="B" support, which mirrors local X. The library
footprints in kbd.pretty stay front-side, so KiCad's "Update Footprints from
Library" would silently un-flip every one of them. Do not run it.

Routing is NOT done here; the board ships ratsnest-only.
"""
import math
import os
import re

import generate_macropad as gm

# ---- repoint the base module at this variant's project directory ----------
# Every reused function (main's writers, guard_existing_board, export_libs,
# check_schematic) reads gm.PROJ / gm.PRJDIR at call time, so setting them
# here is enough to keep the existing smk_macropad/ board untouched.
PROJ = "smk_macropad_mini"
PRJDIR = os.path.join(gm.OUT, PROJ)
gm.PROJ = PROJ
gm.PRJDIR = PRJDIR
os.makedirs(PRJDIR, exist_ok=True)

# ============================================================ geometry =====
BOARD = dict(x1=0.0, y1=0.0, x2=76.5, y2=90.65)

# Key field. KX0/KY0 put the leftmost socket courtyard 0.85mm inside the west
# edge and row 0's courtyard exactly on the north strip boundary.
KX0, KY0 = 10.55, 25.00

def key_xy(r, c):
    return (KX0 + c * gm.PITCH, KY0 + r * gm.PITCH)

# North strip: the only full-width band with no keys in it. USB-C, RM2, the
# power switch, the debug/programming parts and the status LED live here.
NORTH_Y1 = 17.5

# Back bands, between the key rows. Derived, not guessed:
#   top    = key_y + 7.25 (bottom of the Ø3.0 leg hole at +5.75) + 0.15
#   bottom = key_y - 2.60 (top of the Ø5.2 centre hole)          - 0.15
# Every socket pad and hole of both neighbouring rows lies outside this
# range, at every X -- which is why band parts need no X planning at all.
BANDS = {
    "B1": (32.40, 41.30),   # RP2040 core
    "B2": (51.45, 60.35),   # power path
    "B3": (70.50, 79.40),   # charger, battery, mounting
}
BAND_X0, BAND_X1 = 1.0, 75.5

# Two rows per band, 2.20mm either side of centre. Holds anything with a
# courtyard half-height <= 2.20 (0603, SOT-23, SOT-23-5, USON-8, 3225, SOD-123).
ROW_INSET = 2.20

def band_rows(name):
    y0, y1 = BANDS[name]
    mid = (y0 + y1) / 2
    return (mid - ROW_INSET, mid + ROW_INSET)

# Battery cell, taped to the back across the socket standoffs. Nothing taller
# than the 3.05mm standoff may sit inside this rectangle.
CELL = (13.25, 30.00, 63.25, 64.00)
CELL_MAX_HEIGHT = 3.05

# Refs whose footprints are taller than the standoff. Checked against CELL.
TALL_REFS = {"U6", "J1", "SW17", "SW18", "SW19", "J3", "J2"}

MATRIX_REFS = ({f"SW{i}" for i in range(1, 17)} |
               {f"D{i}" for i in range(1, 17)})

# ---- floorplan blocks, with groups ---------------------------------------
# The bands sit INSIDE the switch courtyards on purpose (see the module
# docstring), so the matrix block and the band blocks overlap. Grouping is
# what makes the containment check still mean something: blocks may not
# overlap within a group, and each footprint must land in exactly one block
# of its own group.
BLOCKS = [
    ("NORTH -- RM2, USB-C, debug, indicators", "elec",
     0.0, 0.0, BOARD["x2"], NORTH_Y1),
    ("B1 -- RP2040 core (back)", "elec",
     BAND_X0, BANDS["B1"][0], BAND_X1, BANDS["B1"][1]),
    ("B2 -- power (back)", "elec",
     BAND_X0, BANDS["B2"][0], BAND_X1, BANDS["B2"][1]),
    ("B3 -- charger + battery (back)", "elec",
     BAND_X0, BANDS["B3"][0], BAND_X1, BANDS["B3"][1]),
    ("4x4 KEY MATRIX -- COL2ROW", "matrix",
     0.8, NORTH_Y1, 75.7, 89.7),
]

def block_group(ref):
    return "matrix" if ref in MATRIX_REFS else "elec"

# Refs placed inside a back band. Filled in by build_pcb(); read by the
# expected-overlap rule, which has only refs to work with.
BAND_REFS = set()


# ============================================================ packing ======
def pack_row(items, y, x_start, direction, gap=0.4):
    """Lay parts along a band row and return {ref: centre_x}.

    `items` is [(ref, courtyard_half_width), ...] in the order they should
    appear. `direction` is +1 to run east from x_start (the left edge of the
    first part) or -1 to run west from it (the right edge of the first part).

    Pure: computes X only, places nothing. `y` is accepted so callers read
    naturally and so a future variant can vary spacing by row.
    """
    out = {}
    cursor = x_start
    for i, (ref, halfx) in enumerate(items):
        if i:
            cursor += direction * gap
        out[ref] = cursor + direction * halfx
        cursor += direction * 2 * halfx
    return out
