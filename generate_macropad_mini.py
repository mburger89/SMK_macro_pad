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
    obstacles under a key are just the Ø5.2 centre hole, two Ø3.0 leg holes,
    the two socket pads and the socket's plastic housing -- which leaves
    8.23mm, enough for the RP2040.
    Those six obstacles are not transcribed here: socket_obstacles() reads
    them back out of gm.fp_gateron(). Transcribing them by hand is how the
    housing came to be left out once already, and 13 pads ended up under it.
  * The RM2 stands on end in the north strip with its antenna edge against
    y=0. Its datasheet RF keepout (Figure 6: 35.5 x 18.5mm, centred on the
    module, reaching 5.0mm in from the antenna end) is therefore mostly off
    the board, but NOT entirely: the on-board part is x 50.25..76.5,
    y 0..5.5mm. That slab is a real rule-area zone (see build_pcb) and no
    part of the north strip may put copper in it. (An earlier version of
    this docstring said "only 0.5mm falls inside"; that was wrong, and
    R10 and part of LED1 sat in the slab.)

WHAT IS UNVERIFIED
  Everything the base generator lists, plus: the antenna now shares the
  north edge with the USB-C cable, 51.6mm away centre to centre (U6 at
  x=68.00, J1 at x=16.60 -- not the "roughly 62mm" this used to claim; the
  understatement was in the wrong direction for an accepted RF risk). That
  is the least favourable neighbour for a 2.4GHz antenna, and it was chosen
  deliberately to save 8mm of board height. Treat as pre-production until
  measured.
  See docs/superpowers/specs/2026-08-15-macropad-mini-variant-design.md.

CAUTION -- back-side parts. Most electronics here are placed on B.Cu using
generate_macropad.py's side="B" support, which mirrors local X. The library
footprints in kbd.pretty stay front-side, so KiCad's "Update Footprints from
Library" would silently un-flip every one of them. Do not run it.

Routing is NOT done here -- this script emits placement and nets only, and
it OVERWRITES the board file. Once route_macropad_mini.py has run, re-running
this generator DISCARDS that routing (guard_existing_board() refuses until the
board is removed by hand). Re-route afterwards; the router recomputes from
source deterministically, so nothing is lost that cannot be rebuilt.

MINI-ONLY CIRCUIT. This module no longer reuses the base board's circuit
verbatim: the fab-readiness rework (docs/superpowers/plans/2026-11-28-mini-
fab-rework.md) fixed Q1's source/drain, tied VREG_VIN to +3V3, gave the
crystal four pads and added R13-R16, C23, C24. Those live in mini_parts.py,
mini_footprints.py and mini_schematic.py; generate_macropad.py is untouched
and its output stays byte-identical (gm tables are only rebound inside the
mini_nets() / lib_overrides() context managers).
"""
import contextlib
import json
import math
import os
import re
import shutil

import generate_macropad as gm
import mini_footprints as mf
import mini_parts as mp
import mini_schematic as ms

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
# The RM2's official courtyard reaches y=17.8 (its pad 14 copper reaches 17.5),
# 0.3mm past where the key field starts, so the electronics block that holds
# it is taller than the strip. Only the "elec" block: the matrix block still
# starts at NORTH_Y1, and groups are checked separately.
NORTH_ELEC_Y1 = 17.8

# Back bands, between the key rows. Derived, not guessed:
#   top    = key_y + 7.92 (south edge of the socket's plastic HOUSING) + 0.15
#   bottom = key_y - 2.60 (top of the Ø5.2 centre hole)               - 0.15
# Every socket feature of both neighbouring rows lies outside this range, at
# every X -- which is why band parts need no X planning at all.
#
# The southern extreme is the housing, not the Ø3.0 leg hole at key_y + 7.25
# these bands were originally cut from. The housing reaches 0.67mm further
# south, and nothing caught it: the socket's own B.CrtYd stops at key_y+7.5,
# 0.42mm short of the body it should enclose, so KiCad's DRC is blind to it
# too. That mistake cost 8.90mm bands with 13 pads under a socket housing.
# BAND_H below is asserted against socket_obstacles(), which is now read out
# of gm.fp_gateron() -- so if the footprint's housing ever moves, this file
# fails to import rather than quietly shipping the old numbers.
BAND_TOP_OFF, BAND_BOT_OFF = 7.92 + 0.15, gm.PITCH - 2.60 - 0.15
BANDS = {
    "B1": (KY0 + BAND_TOP_OFF, KY0 + BAND_BOT_OFF),                 # RP2040 core
    "B2": (KY0 + gm.PITCH + BAND_TOP_OFF, KY0 + gm.PITCH + BAND_BOT_OFF),
    "B3": (KY0 + 2 * gm.PITCH + BAND_TOP_OFF,                       # charger, battery
           KY0 + 2 * gm.PITCH + BAND_BOT_OFF),
}
BAND_H = BAND_BOT_OFF - BAND_TOP_OFF        # 8.23mm, was 8.90
BAND_X0, BAND_X1 = 1.0, 75.5

# Two rows per band, 2.05mm either side of centre. The band's half-height is
# 4.115, so this holds anything with a courtyard half-height <= 2.06 -- which
# still covers every part placed here (0603, SOT-23, SOT-23-5, USON-8, 3225,
# SOD-123; the SOT-23-5s are the tallest at 2.00, leaving 0.065). It used to
# be 2.20, which no longer fits now that the bands are 0.67mm shorter.
# The one part this does NOT cover is U1; see build_pcb().
ROW_INSET = 2.05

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

MATRIX_SWITCHES = {f"SW{i}" for i in range(1, 17)}
MATRIX_REFS = (MATRIX_SWITCHES |
               {f"D{i}" for i in range(1, 17)})

# ---- floorplan blocks, with groups ---------------------------------------
# The bands sit INSIDE the switch courtyards on purpose (see the module
# docstring), so the matrix block and the band blocks overlap. Grouping is
# what makes the containment check still mean something: blocks may not
# overlap within a group, and each footprint must land in exactly one block
# of its own group.
BLOCKS = [
    ("NORTH -- RM2, USB-C, debug, indicators", "elec",
     0.0, 0.0, BOARD["x2"], NORTH_ELEC_Y1),
    ("B1 -- RP2040 core (back)", "elec",
     BAND_X0, BANDS["B1"][0], BAND_X1, BANDS["B1"][1]),
    # South of U1: the one pocket outside the bands where a back-side part
    # fits. East is SW8's centre hole (x >= 65.1), south is SW8's housing
    # (y >= 46.58, less the 0.15mm margin and a little slack), west is D8's
    # courtyard (x <= 60.35, y 42.55..47.55). check_back_clearance() proves
    # whatever sits here against the real socket features.
    ("B1S -- crystal pocket (back)", "elec",
     60.45, BANDS["B1"][1], 65.0, 46.35),
    ("B2 -- power (back)", "elec",
     BAND_X0, BANDS["B2"][0], BAND_X1, BANDS["B2"][1]),
    ("B3 -- charger + battery (back)", "elec",
     BAND_X0, BANDS["B3"][0], BAND_X1, BANDS["B3"][1]),
    ("4x4 KEY MATRIX -- COL2ROW", "matrix",
     # the socket's B.CrtYd polygon reaches x-9.8 .. x+8.0, y-2.85 .. y+8.25
     0.7, NORTH_Y1, 75.7, 90.5),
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


# =========================================== reading footprints back ======
# Pads look like:  (pad "1" smd rect (at -0.775 0 90) (size 0.9 1) ...
# The second group is the pad type (smd / thru_hole / np_thru_hole), the
# third \S+ swallows the shape; the optional third `at` value is the pad
# angle, which these builders always set equal to the footprint's.
_PAD_RE = re.compile(
    r'\(pad "([^"]*)" (\S+) \S+ \(at ([-\d.]+) ([-\d.]+)(?: ([-\d.]+))?\) '
    r'\(size ([\d.]+) ([\d.]+)\)')
_LINE_RE = re.compile(
    r'\(fp_line \(start ([-\d.]+) ([-\d.]+)\) \(end ([-\d.]+) ([-\d.]+)\) '
    r'\(stroke \(width [\d.]+\) \(type solid\)\) \(layer "([^"]+)"\)')
_RECT_RE = re.compile(
    r'\(fp_rect \(start ([-\d.]+) ([-\d.]+)\) \(end ([-\d.]+) ([-\d.]+)\) '
    r'\(stroke \(width [\d.]+\) \(type solid\)\) \(fill none\) \(layer "([^"]+)"\)')
_HEAD_RE = re.compile(r'\n  \(at ([-\d.]+) ([-\d.]+)(?: ([-\d.]+))?\)\n')
_REF_RE = re.compile(r'\(property "Reference" "([^"]+)"')

def _pads_of(fp):
    """Yield (num, ptype, lx, ly, sx, sy) for every pad in a footprint."""
    for m in _PAD_RE.finditer(fp):
        yield (m.group(1), m.group(2), float(m.group(3)), float(m.group(4)),
               float(m.group(6)), float(m.group(7)))


def copper_half(fp):
    """A footprint's copper half-extents, read back out of its own pads.

    The largest |offset| + half-size in each axis. Assumes the footprint is
    unrotated, which every caller here is.
    """
    hx = hy = 0.0
    for _num, _ptype, lx, ly, sx, sy in _pads_of(fp):
        hx = max(hx, abs(lx) + sx / 2)
        hy = max(hy, abs(ly) + sy / 2)
    return (hx, hy)


def _hit(a, b):
    """Do two (x0, y0, x1, y1) rectangles overlap? Touching does not count."""
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _probe(fn, *args, **kw):
    """Build a footprint purely to read geometry back out of it.

    gm.NU() numbers UUIDs from a module-level counter, so a throwaway call
    would shift every UUID emitted after it -- on this board, and, because
    this module is importable, on the main one too. Snapshot and restore it
    so a probe costs nothing.
    """
    ctr = gm._ctr[0]
    try:
        return fn(*args, **kw)
    finally:
        gm._ctr[0] = ctr


# ============================================================ checks =======
# The bands are not assumed clear -- they are proved clear, against the real
# features of the socket rather than against its courtyard. That distinction
# is the whole design: courtyard-to-courtyard a row gap is 4.05mm and holds
# nothing; obstacle-to-obstacle it is 8.23mm and holds the RP2040.
#
# And the features are READ OUT of gm.fp_gateron(), not typed in again. The
# first version of this file transcribed them by hand and omitted the plastic
# housing, which reaches 0.67mm further south than anything else; 13 pads
# ended up underneath it and neither this check nor KiCad's DRC (the socket's
# B.CrtYd stops 0.42mm short of its own body) said a word. There is now one
# description of the socket in this repo and both the board and this check
# are built from it.
def _socket_features():
    """The socket's obstacles in FOOTPRINT-LOCAL mm: (x0, y0, x1, y1, thru).

    `thru` marks a feature that goes through the board -- the three NPTH --
    so it obstructs BOTH faces. The two solder pads (B.Cu) and the plastic
    housing (B.SilkS) are back-side only.

    The housing rectangle is the bounding box of the footprint's B.SilkS
    outline, on the line centrelines; the 0.075mm stroke half-width is
    absorbed by the 0.15mm margin the bands are cut with.
    """
    fp = _probe(gm.fp_gateron, "REF**", 0, 0, None, None, None)
    feats = [(lx - sx / 2, ly - sy / 2, lx + sx / 2, ly + sy / 2,
              ptype.endswith("thru_hole"))
             for _num, ptype, lx, ly, sx, sy in _pads_of(fp)]
    xs, ys = [], []
    for m in _LINE_RE.finditer(fp):
        if m.group(5) == "B.SilkS":
            xs += [float(m.group(1)), float(m.group(3))]
            ys += [float(m.group(2)), float(m.group(4))]
    assert xs, "fp_gateron emitted no B.SilkS outline -- housing unmodelled"
    feats.append((min(xs), min(ys), max(xs), max(ys), False))
    assert len(feats) == 6, feats     # 3 NPTH + 2 pads + 1 housing
    return feats


def _switch_body():
    """The switch's own body, from fp_gateron's F.Fab rect. FRONT side: this
    is the 14x14mm keyswitch that plugs through the plate, not the socket."""
    fp = _probe(gm.fp_gateron, "REF**", 0, 0, None, None, None)
    for m in _RECT_RE.finditer(fp):
        if m.group(5) == "F.Fab":
            return tuple(float(m.group(i)) for i in (1, 2, 3, 4))
    raise AssertionError("fp_gateron emitted no F.Fab body rect")


SOCKET_FEATURES = _socket_features()    # local, 6 per key
SWITCH_BODY = _switch_body()            # local, (-7, -7, 7, 7)

# A band runs from the southernmost feature of the row above it to the
# northernmost feature of the row below, both with the 0.15mm margin. Assert
# that against the footprint, so a socket that grows in either direction
# fails the import instead of quietly shipping stale band numbers.
assert abs(max(f[3] for f in SOCKET_FEATURES) + 0.15 - BAND_TOP_OFF) < 1e-9, (
    "BANDS were cut for a different socket than gm.fp_gateron() now draws")
assert abs(gm.PITCH + min(f[1] for f in SOCKET_FEATURES) - 0.15
           - BAND_BOT_OFF) < 1e-9, (
    "BANDS were cut for a different socket than gm.fp_gateron() now draws")


def _socket_obstacles_thru():
    """socket_obstacles() with each rectangle's through-board flag kept."""
    out = []
    for r in range(4):
        for c in range(4):
            kx, ky = key_xy(r, c)
            for x0, y0, x1, y1, thru in SOCKET_FEATURES:
                # Grouped as kx + x0, with x0 already reduced in local space,
                # rather than (kx + ox) - rad: the two are mathematically
                # identical, but the ungrouped order picks up a ~4e-16
                # rounding error at some (kx, ox) pairs -- e.g. key (0,0)'s
                # pad-1 corner -- that breaks exact-tuple comparisons in the
                # tests for no geometric reason.
                out.append((kx + x0, ky + y0, kx + x1, ky + y1, thru))
    return out


def socket_obstacles():
    """Every socket feature of all 16 keys, as absolute board rectangles.

    Six per key: the Ø5.2 centre hole, two Ø3.0 leg holes, the two 2.55mm
    solder pads and the plastic housing.
    """
    return [o[:4] for o in _socket_obstacles_thru()]


# Parts whose COURTYARD is not their real extent, checked at their copper
# extent instead. Filled in by build_pcb() from the footprint's own pads --
# U1 only, and the reason is spelled out there.
CLEARANCE_HALF = {}


def check_back_clearance(placed):
    """CHECK 1 -- no part lands on a socket feature.

    `placed` maps ref -> (side, x, y, halfx, halfy).

    Sidedness is a property of the OBSTACLE, not of the part. The socket's
    three NPTH go through the board, so they obstruct a front-side part
    exactly as much as a back-side one and are checked on both sides. Only
    the two solder pads (B.Cu) and the plastic housing (B.SilkS) are
    back-side-only, and only those are skipped for a front part.

    The matrix itself is skipped. Each key's diode tucks under its own
    switch -- the arrangement inherited from the sister keyboard -- and its
    COURTYARD does clip socket pad 1 by 0.075mm. Its copper does not: the
    diode's pad reaches key_y + 3.135 and the socket pad starts at
    key_y + 3.425, so they clear by 0.29mm. That pair is a property of the
    key cell, already on the fabricated main board, and is not what this
    check is for -- it is here to prove the BAND electronics are clear.
    """
    obs = _socket_obstacles_thru()
    errs = []
    for ref, (side, x, y, hx, hy) in sorted(placed.items()):
        if ref in MATRIX_REFS:
            continue
        hx, hy = CLEARANCE_HALF.get(ref, (hx, hy))
        box = (x - hx, y - hy, x + hx, y + hy)
        for ox0, oy0, ox1, oy1, thru in obs:
            if side != "B" and not thru:
                continue          # back-side obstacle, front-side part
            if _hit(box, (ox0, oy0, ox1, oy1)):
                errs.append("{} ({:g},{:g}) on side {} overlaps a {} socket "
                            "obstacle at ({:g},{:g})-({:g},{:g})".format(
                                ref, x, y, side,
                                "through-board" if thru else "back-side",
                                ox0, oy0, ox1, oy1))
                break
    if errs:
        raise AssertionError("socket clearance violations:\n  "
                             + "\n  ".join(errs))
    n = sum(1 for r in placed if r not in MATRIX_REFS)
    thru = sum(1 for o in obs if o[4])
    return ("socket clearance: {} parts vs {} socket features ({} of them "
            "through-board, checked on both sides)".format(n, len(obs), thru))


def check_cell_clearance():
    """CHECK 2 -- nothing taller than the socket standoff sits under the cell.

    The cell is taped across the sockets, which stand 3.05mm proud. Anything
    shorter than that hides underneath; anything taller has to be outside
    the cell rectangle. Reads gm.FPBOX, so it sees whatever was placed.
    """
    cx0, cy0, cx1, cy1 = CELL
    errs = []
    for ref, x, y, hx, hy in gm.FPBOX:
        if ref not in TALL_REFS:
            continue
        if x - hx < cx1 and cx0 < x + hx and y - hy < cy1 and cy0 < y + hy:
            errs.append("{} at ({:g},{:g}) is taller than the {:g}mm standoff "
                        "and sits inside the cell rectangle".format(
                            ref, x, y, CELL_MAX_HEIGHT))
    if errs:
        raise AssertionError("cell clearance violations:\n  " + "\n  ".join(errs))
    return ("cell clearance: {}x{}mm cell at ({:g},{:g}), no tall part "
            "underneath".format(round(cx1 - cx0), round(cy1 - cy0), cx0, cy0))


# ---- mounting holes -------------------------------------------------------
# A mounting hole is a THROUGH-board feature. Its screw head lands on the
# FRONT, where the 14x14mm switch bodies are; its nut or standoff lands on
# the BACK, where the socket housings and the band electronics are. Both
# faces have to be clear. That is why the holes are not band parts and do NOT
# carry band=True: "safe because it is on the back in a socket-free strip" is
# an argument about back-side parts and says nothing about a fastener.
#
# The first four holes were placed as if it did apply, all four landed inside
# a switch body (by 1.15 x 1.00mm and 2.40 x 1.00mm), and every one of them
# was unusable -- no screw head, standoff or boss would fit at any of them.
#
# FASTENER_CLEAR_R is the radius of clear surface claimed on each face, and
# it is honestly short of what M2 hardware wants (Ø4.5-5):
#     fits:     M2 socket-head cap screw (Ø3.8 head), Ø4.0 round standoff
#     does NOT: M2 washer (Ø5.0), M2 hex standoff or nut (4.6 across corners)
# Assemble with plain socket-head screws into round standoffs, no washers.
# 2.0 is not a preference, it is the ceiling minus 0.065 -- see MOUNT_XY.
FASTENER_CLEAR_R = 2.0

# Where a fastener can go at all.
#
#   in X: the front-clear windows are the gaps between switch bodies,
#         key_x + 7.00 .. next key_x - 7.00, i.e. 5.05mm wide, centred on
#         key_x + 9.525. The sockets add nothing here -- at these Y there is
#         no socket at all.
#   in Y: the front window is likewise key_y + 7.00 .. next key_y - 7.00, but
#         the BACK window is the band, key_y + 7.92 .. next key_y - 2.60.
#         Intersecting them leaves key_y + 7.92 .. key_y + 12.05: 4.13mm,
#         centred on key_y + 9.985.
#
# So Ø4.13 is the hard ceiling on a fastener seat anywhere on this board, and
# FASTENER_CLEAR_R = 2.0 spends all but 0.13mm of it.
#
# There are only 3 column gaps and 3 row gaps, so the widest four-hole
# pattern available is the corners of that 3x3 grid: 38.1 x 38.1mm, centred
# on a 76.5 x 90.65mm board. FOUR USABLE HOLES EXIST, BUT NOT AT THE CORNERS.
# The outer ~19mm of board on the north/west/east and ~17mm on the south have
# no mount and cannot have one: north of row 0 the strip is full of USB-C,
# RM2 and the slide switch, and south of row 3 there is 1.5mm of board left.
# That is a real cost of the shrink, not a placement choice.
MOUNT_XY = [(KX0 + 9.525 + i * 2 * gm.PITCH, KY0 + 9.985 + j * 2 * gm.PITCH)
            for j in (0, 1) for i in (0, 1)]


def check_hole_clearance(placed):
    """CHECK 6 -- every mounting hole has a usable fastener seat.

    A hole is only a mounting hole if a FASTENER_CLEAR_R circle around it is
    clear on BOTH faces, so this tests that square against

      * the 16 switch bodies (fp_gateron's F.Fab rect -- the front),
      * all 96 socket features (through-board and back),
      * every other placed part's courtyard, whichever side it is on: the
        fastener passes through the board, so a neighbour's side is
        irrelevant to whether the fastener fits.

    The matrix switches are covered by their body rect rather than their
    courtyard, which is 2.7mm wider to the west and reaches into the gap the
    seats live in. The diodes are checked at their courtyard like anything
    else.
    """
    bodies = [(kx + SWITCH_BODY[0], ky + SWITCH_BODY[1],
               kx + SWITCH_BODY[2], ky + SWITCH_BODY[3])
              for kx, ky in (key_xy(r, c) for r in range(4) for c in range(4))]
    obs = socket_obstacles()
    r = FASTENER_CLEAR_R
    holes = sorted(ref for ref in placed if ref.startswith("H"))
    errs = []
    for ref in holes:
        _side, hx, hy, _a, _b = placed[ref]
        seat = (hx - r, hy - r, hx + r, hy + r)
        blockers = []
        for i, b in enumerate(bodies):
            if _hit(seat, b):
                blockers.append("switch body SW{}".format(i + 1))
        for o in obs:
            if _hit(seat, o):
                blockers.append("socket feature ({:g},{:g})".format(o[0], o[1]))
        for oref, (_s, ox, oy, ohx, ohy) in placed.items():
            if oref == ref or oref in MATRIX_REFS or oref.startswith("H"):
                continue
            ohx, ohy = CLEARANCE_HALF.get(oref, (ohx, ohy))
            if _hit(seat, (ox - ohx, oy - ohy, ox + ohx, oy + ohy)):
                blockers.append(oref)
        if blockers:
            errs.append("{} at ({:g},{:g}) has no Ø{:g}mm fastener seat -- "
                        "blocked by {}".format(ref, hx, hy, 2 * r,
                                               ", ".join(sorted(set(blockers)))))
    if errs:
        raise AssertionError("mounting-hole violations:\n  " + "\n  ".join(errs))
    return ("mounting holes: {} holes, each with Ø{:g}mm of clear surface on "
            "both faces (M2 socket-head screw + round standoff; no washers)"
            .format(len(holes), 2 * r))


def check_blocks_grouped():
    """CHECK 4 -- grouped floorplan containment.

    Same contract as gm.check_blocks(), with one relaxation: blocks carry a
    group, and only same-group blocks must be disjoint. The back bands
    deliberately overlap the matrix block (that IS the design), so a
    side-agnostic 2D containment check cannot be used unmodified.
    """
    errs = []
    for i in range(len(BLOCKS)):
        n1, g1, ax0, ay0, ax1, ay1 = BLOCKS[i]
        for j in range(i + 1, len(BLOCKS)):
            n2, g2, bx0, by0, bx1, by1 = BLOCKS[j]
            if g1 != g2:
                continue
            if ax0 < bx1 and bx0 < ax1 and ay0 < by1 and by0 < ay1:
                errs.append("blocks overlap within group {!r}: {!r} and {!r}"
                            .format(g1, n1, n2))
    for ref, cx, cy, hx, hy in gm.FPBOX:
        if ref.startswith("H"):
            continue  # mounting holes answer to check_hole_clearance() instead
        hx, hy = CLEARANCE_HALF.get(ref, (hx, hy))
        grp = block_group(ref)
        inside = [n for (n, g, x0, y0, x1, y1) in BLOCKS
                  if g == grp
                  and cx - hx >= x0 - 1e-6 and cx + hx <= x1 + 1e-6
                  and cy - hy >= y0 - 1e-6 and cy + hy <= y1 + 1e-6]
        if not inside:
            near = [(n, round(max(x0 - (cx - hx), (cx + hx) - x1,
                                  y0 - (cy - hy), (cy + hy) - y1), 2))
                    for (n, g, x0, y0, x1, y1) in BLOCKS if g == grp]
            worst = min(near, key=lambda t: t[1]) if near else ("<none>", 0)
            errs.append("{} at ({:g},{:g}) is not fully inside any {!r} block "
                        "(closest {!r}, overhangs by {}mm)".format(
                            ref, cx, cy, grp, worst[0], worst[1]))
        elif len(inside) > 1:
            errs.append("{} sits in multiple {!r} blocks: {}".format(
                ref, grp, inside))
    if errs:
        raise AssertionError("floorplan violations:\n  " + "\n  ".join(errs))
    return ("floorplan: {} blocks in {} groups, no same-group overlaps, every "
            "component contained".format(
                len(BLOCKS), len({g for _, g, *_ in BLOCKS})))


EDGE_CLEAR = 0.3
def check_on_board(fps):
    """CHECK 5 -- every pad's copper sits >= EDGE_CLEAR inside Edge.Cuts.

    Courtyards are allowed to graze the outline -- the RM2's does, by
    design, because that is how the RF keepout gets pushed off the board --
    but copper never is. Reads the pads back out of the generated text
    rather than trusting a parallel bookkeeping table, so it cannot drift
    from what actually lands in the file. np_thru_hole pads are matched too,
    so mounting and socket holes are checked as well.
    """
    errs = []
    for fp in fps:
        ref, head = _REF_RE.search(fp), _HEAD_RE.search(fp)
        if not ref or not head:
            continue
        ref = ref.group(1)
        fx, fy = float(head.group(1)), float(head.group(2))
        frot = float(head.group(3) or 0.0)
        # KiCad maps a footprint-local point to the board as
        #   (fx + lx*cosR + ly*sinR,  fy - lx*sinR + ly*cosR)
        # Sign confirmed against the fabricated smk_macropad board: of its
        # rotated footprints only SW17 (fp_slide) is asymmetric enough to
        # discriminate, and under this convention 2 of its pads land exactly
        # on routed track endpoints, versus 0 under the opposite sign.
        cs, sn = math.cos(math.radians(frot)), math.sin(math.radians(frot))
        swap = abs(frot % 180 - 90) < 1e-6   # 90/270 swaps a pad's extents
        for num, _ptype, lx, ly, sx, sy in _pads_of(fp):
            bx = fx + lx * cs + ly * sn
            by = fy - lx * sn + ly * cs
            if swap:
                sx, sy = sy, sx
            for lo, hi, axis in [(bx - sx / 2, bx + sx / 2, "x"),
                                 (by - sy / 2, by + sy / 2, "y")]:
                bl, bh = BOARD[axis + "1"], BOARD[axis + "2"]
                if lo < bl + EDGE_CLEAR - 1e-6 or hi > bh - EDGE_CLEAR + 1e-6:
                    errs.append("{} pad {} spans {}={:g}..{:g}, outside the "
                                "{:g}..{:g} outline less {}mm".format(
                                    ref, num, axis, lo, hi, bl, bh, EDGE_CLEAR))
    if errs:
        raise AssertionError("copper-to-edge violations:\n  "
                             + "\n  ".join(sorted(set(errs))))
    return ("copper-to-edge: every pad on {} footprints is >= {}mm inside "
            "Edge.Cuts".format(len(fps), EDGE_CLEAR))


# ---- CHECK 3 -- reuse gm.check_overlaps() with an extended expectation ----
# gm.check_overlaps() reads the module-global _expected_overlap, so swapping
# that global is enough to teach it this variant's one legitimate new
# collision: band electronics living inside the switch courtyards.
_gm_expected_overlap = gm._expected_overlap
UNDER_RM2 = {"C23", "C24"}

def _expected_overlap_mini(r1, r2):
    if _gm_expected_overlap(r1, r2):
        return True          # each key's diode under its own switch
    sw = {f"SW{i}" for i in range(1, 17)}
    return ((r1 in sw and r2 in BAND_REFS) or
            (r2 in sw and r1 in BAND_REFS) or
            # the RM2's two decoupling caps sit on the BACK, under the module
            ({r1, r2} & UNDER_RM2 and "U6" in (r1, r2)))

gm._expected_overlap = _expected_overlap_mini


# ============================================================ PCB ==========
# ref -> (side, x, y, halfx, halfy). Parallel to gm.FPBOX, but carries the
# side, which check_back_clearance() needs and FPBOX does not record.
PLACED = {}

def place(ref, side, x, y, halfx, halfy, rot=0, band=None):
    """Register a footprint's courtyard with both registries at once."""
    if rot in (90, 270):
        halfx, halfy = halfy, halfx
    gm.FPBOX.append((ref, x, y, halfx, halfy))
    PLACED[ref] = (side, x, y, halfx, halfy)
    if band:
        BAND_REFS.add(ref)


def place_box(ref, side, xlo, xhi, ylo, yhi, band=None):
    """place() for footprints whose courtyard is not centred on the origin --
    the Gateron socket (-9.7..+7.9 in X) and the USB-C receptacle."""
    place(ref, side, (xlo + xhi) / 2, (ylo + yhi) / 2,
          (xhi - xlo) / 2, (yhi - ylo) / 2, band=band)


# ============================================================ board file ===
# Copied verbatim from generate_macropad.py's build_pcb() wrapper -- the
# layers list, the stackup and pcbplotparams are a property of the fab
# order class, not of this layout, and both boards share it. The title text
# is the mini's own; the zones (RM2 keepout, GND pours) are assembled in
# build_pcb() below rather than baked into this template.
_PCB_TEMPLATE = '''(kicad_pcb (version 20240108) (generator "pcbnew") (generator_version "8.0")
  (general (thickness 1.6) (legacy_teardrops no))
  (paper "A3")
  (title_block
    (title "SMK Macro Pad MINI -- 4x4, RP2040 + RM2 wireless, back-mounted electronics")
    (rev "A")
  )
  (layers
    (0 "F.Cu" signal)
    (1 "In1.Cu" signal)
    (2 "In2.Cu" signal)
    (31 "B.Cu" signal)
    (32 "B.Adhes" user "B.Adhesive")
    (33 "F.Adhes" user "F.Adhesive")
    (34 "B.Paste" user)
    (35 "F.Paste" user)
    (36 "B.SilkS" user "B.Silkscreen")
    (37 "F.SilkS" user "F.Silkscreen")
    (38 "B.Mask" user)
    (39 "F.Mask" user)
    (40 "Dwgs.User" user "User.Drawings")
    (41 "Cmts.User" user "User.Comments")
    (42 "Eco1.User" user "User.Eco1")
    (43 "Eco2.User" user "User.Eco2")
    (44 "Edge.Cuts" user)
    (45 "Margin" user)
    (46 "B.CrtYd" user "B.Courtyard")
    (47 "F.CrtYd" user "F.Courtyard")
    (48 "B.Fab" user)
    (49 "F.Fab" user)
  )
  (setup
    (stackup
      (layer "F.Cu" (type "copper") (thickness 0.035))
      (layer "dielectric 1" (type "prepreg") (thickness 0.2104) (material "FR4")
        (epsilon_r 4.4) (loss_tangent 0.02))
      (layer "In1.Cu" (type "copper") (thickness 0.035))
      (layer "dielectric 2" (type "core") (thickness 1.065) (material "FR4")
        (epsilon_r 4.4) (loss_tangent 0.02))
      (layer "In2.Cu" (type "copper") (thickness 0.035))
      (layer "dielectric 3" (type "prepreg") (thickness 0.2104) (material "FR4")
        (epsilon_r 4.4) (loss_tangent 0.02))
      (layer "B.Cu" (type "copper") (thickness 0.035))
      (layer "F.SilkS" (type "Top Silk Screen"))
      (layer "F.Paste" (type "Top Solder Paste"))
      (layer "F.Mask" (type "Top Solder Mask") (thickness 0.01))
      (layer "B.Mask" (type "Bottom Solder Mask") (thickness 0.01))
      (layer "B.Paste" (type "Bottom Solder Paste"))
      (layer "B.SilkS" (type "Bottom Silk Screen"))
      (copper_finish "None")
      (dielectric_constraints no)
    )
    (pad_to_mask_clearance 0)
    (allow_soldermask_bridges_in_footprints no)
    (pcbplotparams
      (layerselection 0x00010fc_ffffffff)
      (plot_on_all_layers_selection 0x0000000_00000000)
      (disableapertmacros no)
      (usegerberextensions no)
      (usegerberattributes yes)
      (usegerberadvancedattributes yes)
      (creategerberjobfile yes)
      (dashed_line_dash_ratio 12.000000)
      (dashed_line_gap_ratio 3.000000)
      (svgprecision 4)
      (plotframeref no)
      (viasonmask no)
      (mode 1)
      (useauxorigin no)
      (hpglpennumber 1)
      (hpglpenspeed 20)
      (hpglpendiameter 15.000000)
      (pdf_front_fp_property_popups yes)
      (pdf_back_fp_property_popups yes)
      (dxfpolygonmode yes)
      (dxfimperialunits yes)
      (dxfusepcbnewfont yes)
      (psnegative no)
      (psa4output no)
      (plotreference yes)
      (plotvalue yes)
      (plotfptext yes)
      (plotinvisibletext no)
      (sketchpadsonfab no)
      (subtractmaskfromsilk no)
      (outputformat 1)
      (mirror no)
      (drillshape 1)
      (scaleselection 1)
      (outputdirectory "")
    )
  )
{nets_decl}
{fps}
{edge}
{title}
{blocks_gfx}
{zones})
'''


# ====================================================== mini nets ==========
@contextlib.contextmanager
def mini_nets():
    """Rebind gm's net tables to the mini circuit's for the duration.

    gm.pad()/gm.net() look NETI up at call time, so the mini footprints get
    the mini net list (VREG_VIN gone; XOUT_XTAL, USB_*_MCU and the 19
    unconnected-* nets added) without generate_macropad.py knowing. Restored
    in `finally`: the base generator's output must stay byte-identical.
    """
    saved = (gm.NETS, gm.NETI, gm.ROWN, gm.COLN, gm.KEYNET)
    neti, rown, coln, keynet = ms.net_tables()
    try:
        gm.NETS = list(ms.NETS_MINI)
        gm.NETI, gm.ROWN, gm.COLN, gm.KEYNET = neti, rown, coln, keynet
        yield
    finally:
        gm.NETS, gm.NETI, gm.ROWN, gm.COLN, gm.KEYNET = saved


# ===================================================== RM2 keepout =========
# The RM2 datasheet's RF keepout (Figure 6; official Raspberry Pi footprint
# RP-008966-DP-1), in the footprint-local frame fp_rm2_mini uses (antenna at
# -X): 35.5 x 18.5mm, centred on the module laterally and reaching 5.0mm in
# from the antenna end. See rework/rm2_geometry.md.
U6_AT, U6_ROT = (68.00, 8.75), 270
RM2_KEEPOUT_LOCAL = (-21.75, -17.75, -3.25, 17.75)    # x0, y0, x1, y1


def _l2b(fx, fy, rot, lx, ly):
    """Footprint-local -> board, KiCad's convention (see check_on_board)."""
    cs, sn = math.cos(math.radians(rot)), math.sin(math.radians(rot))
    return (fx + lx * cs + ly * sn, fy - lx * sn + ly * cs)


def rm2_keepout():
    """The keepout slab on the board: (x0, y0, x1, y1), clipped to the
    outline. With U6 at (68, 8.75) rot 270 this is x 50.25..76.5, y 0..5.5."""
    x0, y0, x1, y1 = RM2_KEEPOUT_LOCAL
    pts = [_l2b(*U6_AT, U6_ROT, lx, ly)
           for lx, ly in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return tuple(round(v, 4) for v in (
        max(min(xs), BOARD["x1"]), max(min(ys), BOARD["y1"]),
        min(max(xs), BOARD["x2"]), min(max(ys), BOARD["y2"])))


def keepout_zone():
    x0, y0, x1, y1 = rm2_keepout()
    layers = " ".join(f'"{l}"' for l in ("F.Cu", "In1.Cu", "In2.Cu", "B.Cu"))
    # KiCad 10's own rule-area serialisation (net 0, empty name, `(pads
    # allowed )` with the trailing space it writes). Pads are allowed because
    # U6's own pads must exist; check_keepout_pads() makes sure nothing else
    # has one in the slab.
    return (f'  (zone (net 0) (net_name "") (layers {layers}) '
            f'(uuid "{gm.NU("rm2keepout")}") (name "RM2 antenna keepout") '
            f'(hatch edge 0.5)\n'
            f'    (connect_pads (clearance 0))\n'
            f'    (min_thickness 0.25) (filled_areas_thickness no)\n'
            f'    (keepout (tracks not_allowed) (vias not_allowed) '
            f'(pads allowed ) (copperpour not_allowed) (footprints allowed))\n'
            f'    (fill (thermal_gap 0.5) (thermal_bridge_width 0.5))\n'
            f'    (polygon (pts (xy {x0:g} {y0:g}) (xy {x1:g} {y0:g}) '
            f'(xy {x1:g} {y1:g}) (xy {x0:g} {y1:g})))\n  )\n')


# ================================================= pads read back ==========
_PADLINE_RE = re.compile(r'^    \(pad "([^"]*)" (\S+) \S+ \(at ([-\d.]+) ([-\d.]+)'
                         r'(?: ([-\d.]+))?\) \(size ([\d.]+) ([\d.]+)\)(.*)$',
                         re.M)
_FPLAYER_RE = re.compile(r'\(footprint "[^"]*" \(layer "([^"]+)"\)')
_NET_RE = re.compile(r'\(net \d+ "([^"]*)"\)')


def pad_geometry(fps):
    """Every copper pad of every footprint, read back out of the generated
    text: [{ref, num, box, net, side}] with `box` in board coordinates.

    Same transform as check_on_board(); np_thru_hole pads are skipped (they
    carry no net and are not copper).
    """
    out = []
    for fp in fps:
        ref, head = _REF_RE.search(fp), _HEAD_RE.search(fp)
        if not ref or not head:
            continue
        fx, fy = float(head.group(1)), float(head.group(2))
        frot = float(head.group(3) or 0.0)
        side = "B" if _FPLAYER_RE.search(fp).group(1) == "B.Cu" else "F"
        swap = abs(frot % 180 - 90) < 1e-6
        for m in _PADLINE_RE.finditer(fp):
            if m.group(2) == "np_thru_hole":
                continue
            lx, ly = float(m.group(3)), float(m.group(4))
            sx, sy = float(m.group(6)), float(m.group(7))
            if swap:
                sx, sy = sy, sx
            bx, by = _l2b(fx, fy, frot, lx, ly)
            net = _NET_RE.search(m.group(8))
            out.append(dict(ref=ref.group(1), num=m.group(1), side=side,
                            net=net.group(1) if net else None,
                            box=(bx - sx / 2, by - sy / 2,
                                 bx + sx / 2, by + sy / 2)))
    return out


def _box_gap(a, b):
    """Edge-to-edge distance between two rectangles (0 if they overlap)."""
    dx = max(a[0] - b[2], b[0] - a[2], 0.0)
    dy = max(a[1] - b[3], b[1] - a[3], 0.0)
    return math.hypot(dx, dy)


def check_keepout_pads(fps):
    """CHECK 7 -- no pad but U6's sits inside the RM2 antenna keepout.

    The keepout zone allows pads (U6's own must exist), so KiCad's DRC
    would say nothing about a stray resistor landing in the slab. This does.
    """
    kx0, ky0, kx1, ky1 = rm2_keepout()
    errs = [f"{p['ref']} pad {p['num']} at ({(p['box'][0]+p['box'][2])/2:.2f},"
            f"{(p['box'][1]+p['box'][3])/2:.2f}) is inside the RM2 keepout"
            for p in pad_geometry(fps)
            if p["ref"] != "U6" and _hit(p["box"], (kx0, ky0, kx1, ky1))]
    if errs:
        raise AssertionError("keepout violations:\n  " + "\n  ".join(errs))
    return ("keepout: x {:g}..{:g}, y {:g}..{:g}; no pad but U6's inside it"
            .format(kx0, kx1, ky0, ky1))


# ============================================================ decap ========
DECAP_NETS = {"+3V3", "DVDD", "ADC_AVDD"}


def decap_table(fps):
    """Edge-to-edge distance from each U1 supply pin (and U6 pins 14/16) to
    the nearest same-net CAPACITOR pad.

    2-D, so a cap stacked under a pad on the other side reads 0.00 (flagged
    in `note`); real copper paths are longer. Returns rows
    (pin label, net, cap ref, cap pad, mm, note) and prints nothing.
    """
    pads = pad_geometry(fps)
    caps = [p for p in pads if p["ref"].startswith("C") and p["net"]]
    rows = []
    for ref, pins in (("U1", None), ("U6", {"14", "16"})):
        sup = [p for p in pads if p["ref"] == ref and p["net"] in DECAP_NETS
               and (pins is None or p["num"] in pins)]
        for sp in sorted(sup, key=lambda p: (p["ref"], int(p["num"]))):
            best = None
            for cp in caps:
                if cp["net"] != sp["net"]:
                    continue
                d = _box_gap(sp["box"], cp["box"])
                if best is None or d < best[0]:
                    best = (d, cp)
            d, cp = best
            note = ""
            if d == 0.0 and cp["side"] != PLACED_SIDE.get(sp["ref"], cp["side"]):
                note = "stacked on the other side (via-adjacent)"
            rows.append(("{}.{}".format(ref, sp["num"]), sp["net"],
                         cp["ref"], cp["num"], d, note))
    return rows


PLACED_SIDE = {"U1": "B", "U6": "F"}

# The pin(s) each decoupling cap was placed FOR. Where a nearer same-net cap
# exists decap_table() shows that one instead; this shows the intent.
DEDICATED = [("C11", "U1", (45,)), ("C10", "U1", (44,)), ("C12", "U1", (50,)),
             ("C18", "U1", (48, 49)), ("C17", "U1", (42,)),
             ("C16", "U1", (33,)), ("C14", "U1", (1,)), ("C15", "U1", (10,)),
             ("C13", "U1", (23,)), ("C19", "U1", (22,)), ("C6", "U1", (43,)),
             ("C23", "U6", (14,)), ("C24", "U6", (16,))]


def dedicated_table(fps):
    """[(cap, 'U1.45', mm)]: each cap's own pin, in placement-priority order."""
    pads = pad_geometry(fps)
    rows = []
    for cap, ic, pins in DEDICATED:
        cp = next(p for p in pads if p["ref"] == cap and p["net"] != "GND")
        best = min((_box_gap(cp["box"], p["box"]), p["num"]) for p in pads
                   if p["ref"] == ic and p["num"] in {str(n) for n in pins})
        rows.append((cap, "{}.{}".format(ic, best[1]), best[0]))
    return rows


def format_decap_table(rows):
    lines = ["decap table (edge-to-edge, supply pin -> nearest same-net cap pad):",
             "  {:<8} {:<9} {:<5} {:>7}  {}".format("pin", "net", "cap", "mm", "")]
    for pin, net, cref, cnum, d, note in rows:
        lines.append("  {:<8} {:<9} {:<5} {:>7.2f}  {}".format(
            pin, net, "{}.{}".format(cref, cnum), d, note))
    return "\n".join(lines)


# ============================================================ footprints ===
# The one extra field the schematic carries on the sockets (same text as
# mini_schematic's sock_note); DRC's schematic parity wants it on the footprint.
SW_BOM_COMMENTS = ("Hot-swap socket (hand-soldered, DNP). A Gateron KS-33 "
                   "switch + keycap plug in and are ordered separately -- "
                   "keyboard vendors, not on DigiKey.")


def _empty_fields(fp, ref):
    """mini_schematic writes EVERY field on the symbol, including the empty
    LCSC of the hand-soldered parts and the sockets' "BOM Comments";
    mf.with_fields() skips empty values and knows nothing of BOM Comments, so
    the footprint would lack them and DRC's schematic parity reports 'Missing
    symbol field' on U6 and SW1-16. Add them (empty, or the note) here."""
    m = mf._DESC_RE.search(fp)
    props = {k: "" for k, v in mp.fields(ref).items() if not v}
    if ref in MATRIX_SWITCHES:
        props["BOM Comments"] = SW_BOM_COMMENTS
    add = "".join(
        f'  (property "{k}" "{v}" (at 0 0 0) (layer "{m.group(2)}") (hide yes) '
        f'(uuid "{gm.U("fpfield", ref, k)}")\n'
        f'    (effects (font (size 1.27 1.27))))\n'
        for k, v in props.items())
    return fp[:m.end()] + add + fp[m.end():]


def _fin(ref, fp):
    """Every footprint goes through here: MPN/Manufacturer/LCSC fields and
    Value from mini_parts, and DNP (no paste) for the hand-soldered parts."""
    fp = _empty_fields(mf.with_fields(fp, ref), ref)
    if ref in mp.DNP_REFS:
        fp = mf.dnp(fp)
    return fp


_SOLID_J1 = re.compile(r'^(    \(pad "(?:A12|B1|S1)" [^\n]*?)( \(uuid "[^"]+"\)\))$', re.M)


def fp_usbc_mini(*a, **k):
    """gm.fp_usbc with solid (not thermal-relief) GND connection on the pads
    that starved in the thermal grid: A12, B1 and the four S1 shell legs."""
    s = gm.fp_usbc(*a, **k)
    s, n = _SOLID_J1.subn(r'\1 (zone_connect 2)\2', s)
    assert n == 6, n
    return s


def _nc(ref, pad):
    return ms.NC_PAD_NETS[(ref, pad)]


# ============================================================ PCB build ====
def build_pcb():
    with mini_nets():
        return _build_pcb()


def _build_pcb():
    fps = []
    gm.FPBOX.clear()
    PLACED.clear()
    BAND_REFS.clear()
    CLEARANCE_HALF.clear()

    def add(ref, fp):
        fps.append(_fin(ref, fp))

    # ---------------------------------------------- KEY MATRIX -------
    # The fixed point. 19.05mm pitch is mechanical, so this rectangle is
    # what every other number on the board is fitted around.
    for i, (r, c) in enumerate(gm.KEYS):
        x, y = key_xy(r, c)
        n_sw = f"N_R{r}C{c}"
        add(f"SW{i+1}", mf.fp_gateron_mini(f"SW{i+1}", x, y, n_sw, f"COL{c}",
                                           gm.U("sym", f"SW{i+1}")))
        # The socket's back courtyard is the 8-point polygon in
        # mf.GATERON_POLY; its bounding box is what the overlap scan can use.
        # (The old 17.6x15 rectangle reached 4.65mm north of the polygon and
        # collided with the RM2's courtyard on paper.)
        gx = [p[0] for p in mf.GATERON_POLY]
        gy = [p[1] for p in mf.GATERON_POLY]
        place_box(f"SW{i+1}", "B", x + min(gx), x + max(gx),
                  y + min(gy), y + max(gy))
        # Each key's diode tucks under its own switch. rot=270, so its
        # courtyard is the 2.5 x 1.15mm land turned on its side -- pass the
        # rotation to place() or the checks scan the wrong extents.
        add(f"D{i+1}", gm.fp_diode(f"D{i+1}", x - 8.5, y + 1.0, 270, f"ROW{r}",
                                   n_sw, gm.U("sym", f"D{i+1}")))
        place(f"D{i+1}", "B", x - 8.5, y + 1.0, 2.5, 1.15, rot=270)

    # ---------------------------------------------- NORTH STRIP ------
    # The only full-width band with no keys in it, so everything that needs
    # a board edge, a user's finger or a line of sight lives here.

    # Power switch on the WEST edge: fp_slide's lever points local -Y, and
    # rot=90 turns that into board -X, straight out through the edge.
    add("SW17", gm.fp_slide("SW17", 3.45, 8.75, 90, gm.U("sym", "SW17"),
                            {1: "VSYS", 2: "EN_LDO", 3: "GND"}))
    place("SW17", "F", 3.45, 8.75, 5.3, 3.1, rot=90)

    # USB-C on the NORTH edge (the one placement the user fixed). rot=180
    # points the mouth toward -Y with the pads south of it.
    usb_net = {"A1": "GND", "B12": "GND", "A12": "GND", "B1": "GND", "S1": "GND",
               "A4": "VBUS", "B9": "VBUS", "A9": "VBUS", "B4": "VBUS",
               "A5": "CC1", "B5": "CC2", "A6": "USB_DP", "B6": "USB_DP",
               "A7": "USB_DM", "B7": "USB_DM",
               "A8": _nc("J1", "A8"), "B8": _nc("J1", "B8")}
    # Courtyard is 5.32 either side in X, but -4.15 .. +5.27 in Y, and rot=180
    # flips that to -5.27 .. +4.15 -- hence place_box rather than place.
    ux, uy = 16.60, 4.60
    add("J1", fp_usbc_mini("J1", ux, uy, 180, gm.U("sym", "J1"), usb_net))
    place_box("J1", "F", ux - 5.32, ux + 5.32, uy - 4.15, uy + 5.27)

    add("U4", gm.fp_sot23_5("U4", "USBLC6-2SC6", 27.00, 4.00, 0,
                            gm.U("sym", "U4"),
                            {1: "USB_DM", 2: "GND", 3: "USB_DP", 4: "USB_DP",
                             5: "VBUS", 6: "USB_DM"}, npins=6))
    place("U4", "F", 27.00, 4.00, 1.7, 2.0)

    # Front-side passives and indicators, west to east along the top. The
    # front row stops west of the RM2 keepout (x >= 50.25, y <= 5.5): it used
    # to run to x=55.5, so R10 and half of LED1 sat inside the slab. Pitch
    # tightened from 4.5 to 3.4mm (0603 courtyard 3.0mm) to make the room; the
    # last courtyard edge is 49.1, 1.15mm clear of the slab.
    # R14/R15 are the 27 ohm USB series resistors, on the front because there
    # is no back-side room near U1 (see the B1 notes); they sit beside U4.
    for ref, n1, n2, px, py, led in [
            ("R1", "CC1", "GND", 30.60, 4.00, False),
            ("R2", "CC2", "GND", 34.00, 4.00, False),
            ("LED2", "GND", "LED2_A", 37.40, 4.00, True),
            ("R12", "STATUS_LED", "LED2_A", 40.80, 4.00, False),
            ("LED1", "STAT", "LED_A", 44.20, 4.00, True),
            ("R10", "RM2_DATA", "RM2_DOUT", 47.60, 4.00, False),
            ("R11", "RM2_DATA", "RM2_NIRQ", 55.50, 8.50, False),
            ("R14", "USB_DP", "USB_DP_MCU", 36.00, 8.50, False),
            ("R15", "USB_DM", "USB_DM_MCU", 39.40, 8.50, False)]:
        add(ref, mf.fp_0603_mini(ref, mp.PARTS[ref].value, px, py, 0,
                            gm.U("sym", ref), n1, n2, led=led))
        place(ref, "F", px, py, 1.5, 0.9)

    # Debug and programming, on the BACK so their through-hole leads come out
    # in the strip rather than under the switch plate.
    add("SW18", mf.fp_btn6mm_mini("SW18", "RESET", 11.20, 13.85, 0,
                                  gm.U("sym", "SW18"), "RUN", "GND", side="B"))
    place("SW18", "B", 11.20, 13.85, 4.4, 3.5)
    add("SW19", mf.fp_btn6mm_mini("SW19", "BOOTSEL", 21.20, 13.85, 0,
                                  gm.U("sym", "SW19"), "BOOTSEL", "GND",
                                  side="B"))
    place("SW19", "B", 21.20, 13.85, 4.4, 3.5)
    add("J3", gm.fp_swd_header("J3", 30.50, 12.20, 0, gm.U("sym", "J3"),
                               "SWCLK", "GND", "SWDIO", side="B"))
    place("J3", "B", 30.50, 12.20, 2.2, 4.6)
    add("R9", mf.fp_0603_mini("R9", "330", 36.00, 13.85, 0, gm.U("sym", "R9"),
                         "BOOTSEL", "QSPI_SS", side="B"))
    place("R9", "B", 36.00, 13.85, 1.5, 0.9)

    # RM2 stood on end at the EAST end: rot=270 sends its antenna edge
    # (local -X) to board -Y, against the north edge. The reference text goes
    # to the module centre because the default ref_at is out in the keepout,
    # off-board; the "RF KEEPOUT" marking is dropped for the same reason.
    # Pad geometry is the official Raspberry Pi footprint (fp_rm2_mini); its
    # courtyard is asymmetric, local (-8.55,-8.05)..(9.05,8.05), which at
    # rot 270 is board x 59.95..76.05, y 0.2..17.8.
    ux6, uy6 = U6_AT
    add("U6", mf.fp_rm2_mini("U6", ux6, uy6, gm.U("sym", "U6"), rot=U6_ROT,
                             ref_at=(0, 0), val_at=(0, 0), keepout_text=False))
    cx0, cy0 = _l2b(ux6, uy6, U6_ROT, -8.55, -8.05)
    cx1, cy1 = _l2b(ux6, uy6, U6_ROT, 9.05, 8.05)
    place_box("U6", "F", min(cx0, cx1), max(cx0, cx1),
              min(cy0, cy1), max(cy0, cy1))

    # RM2 decoupling (+3V3 pins 14 and 16). The module stands over the strip,
    # and the front is the only side with room beside it, but x <= 59.95 is
    # 13mm from pad 14. So both caps go on the BACK, directly under the
    # module (it is hand-soldered, DNP, and sits on the FRONT; nothing about
    # a back-side 0603 touches it). rot 270 turns each cap's pad 1 (+3V3)
    # south, toward its pad:
    #   C23 100n: pad 14 is at (72.5,16.5), x 72..73, y 15.5..17.5 -> 1.08mm
    #             of clear board for the via between them;
    #   C24 10u : pad 16 is at (74.75,13.7), x 73.75..75.75 -> the cap's +3V3
    #             pad lies directly beneath it, via-adjacent at (73.2,13.7).
    # Both stay >= 6.2mm south of the keepout slab.
    for ref, cx, cy in (("C23", 72.00, 13.20), ("C24", 74.55, 12.90)):
        add(ref, mf.fp_0603_mini(ref, mp.PARTS[ref].value, cx, cy, 270,
                            gm.U("sym", ref), "+3V3", "GND", side="B"))
        place(ref, "B", cx, cy, 1.5, 0.9, rot=270)

    # ---------------------------------------------- BACK BANDS -------
    # Everything below is on B.Cu, inside the switch courtyards. That is
    # deliberate and it is what makes the board this small; see the module
    # docstring. check_back_clearance() proves each part clears the real
    # pads and holes.
    P = 1.5   # 0603 courtyard half-width
    b1a, b1b = band_rows("B1")
    b2a, b2b = band_rows("B2")
    b3a, _b3b = band_rows("B3")

    def put_0603(ref, n1, n2, px, py, rot=0, led=False):
        add(ref, mf.fp_0603_mini(ref, mp.PARTS[ref].value, px, py, rot,
                            gm.U("sym", ref), n1, n2, led=led, side="B"))
        place(ref, "B", px, py, 1.5, 0.9, rot=rot, band=True)

    # ---- B1: RP2040 core ----
    # U1 is MIRRORED (side B flips X), so on the board its pins read:
    #   1-14  EAST face (pin 1 NE, pin 14 SE)    15-28 SOUTH (15 at the east)
    #   29-42 WEST face (pin 29 SW, pin 42 NW)   43-56 NORTH (43 at the west)
    # (the front-side map, 1-14 west / 29-42 east, is the mirror image of
    # this and is NOT what ends up on the board).
    u1x, u1y = 65.50, sum(BANDS["B1"]) / 2
    rp_net = {n: (netname if netname is not None else _nc("U1", str(n)))
              for (n, _label, netname) in ms.RP2040_PINOUT_MINI}
    rp_net[57] = "GND"
    # ep=3.2 per the RP2040 datasheet land pattern. The main board's 5.0
    # oversize would pinch U1's interior escape corridors to 0.85mm here
    # (U1 sits between key holes on the mini), provably stranding the
    # crystal and +3V3 pins on the south face -- routing ledger, round 5.
    u1_fp = gm.fp_rp2040("U1", u1x, u1y, gm.U("sym", "U1"), rp_net, side="B",
                         ep=3.2)
    add("U1", u1_fp)
    # U1 is the one part whose COURTYARD does not fit a band: 8.4mm against
    # the band's 8.23. Its real extents do. The QFN body is 7x7 and its
    # outermost pad copper reaches +-3.95 (read back from the footprint here,
    # not typed), so U1 clears each socket housing by 0.165mm. What overhangs
    # is 0.25mm of empty courtyard margin -- and even that stops 0.065mm short
    # of the housing itself, so the part is inside the real obstacles either
    # way; only the 0.15mm safety margin the bands are cut with is spent.
    # Shifting U1 cannot help: it is symmetric and so is the band.
    # So the two geometric checks use its copper extent and the overlap scan
    # keeps the full courtyard. This is one numbered exception, not a relaxed
    # rule -- check_back_clearance() still compares a real rectangle against
    # the sockets' real features and still fails loudly if copper lands on one.
    CLEARANCE_HALF["U1"] = copper_half(u1_fp)
    place("U1", "B", u1x, u1y, 4.2, 4.2, band=True)

    # Decoupling placement, back side only (decision G2: nothing on the front
    # between the key rows). The band above U1 is 0.17mm tall, so the six
    # north-face pins (43-56) have NO room beside them and their caps sit
    # 5-9mm away at best; what B.Cu can do is below.
    #
    # Free space around U1, all of it derived (see decap_table() for the
    # resulting distances):
    #   EAST   x 70.1..75.5. C14/C15 take the old FB1/C6 rectangles beside
    #          IOVDD pins 1 and 10; C10 fits between them, and a second
    #          column (x=74.1, turned 90 deg) holds two more.
    #   WEST   x <= 61.1 (U1 courtyard less 0.2) but H2's fastener seat
    #          (x 56.175..60.175, y <= 36.985) and the signal corridor for
    #          pins 35-41 (y <= 37.5) are off limits, leaving two rows,
    #          W1 y=38.45 and W2 y=40.30, plus row A (y=35.135) west of the
    #          seat.
    #   SOUTH  the pocket x 60.45..65.0, y 41.30..46.35 holds the crystal.
    # Slots were assigned in priority order, nearest first, by a grid search
    # over exactly these constraints: C16 (pin 33, 0.73mm) took the best west
    # slot, the crystal group took the W2 slot beside Y1, then C11, C10, C12,
    # C18, C17. C13/C19 (pins 23/22) and C6 (pin 43) get what is left; C6
    # takes the first row-A slot (8mm from pin 43) and FB1 sits behind it.
    W1, W2, RA = 38.45, 40.30, b1a
    # (ref, supply net, other net, x, y, rot). rot 0 puts pad 1 EAST, rot 180
    # WEST, rot 90 NORTH; the supply net is always pad 1, so the rotation
    # decides which way the supply pad faces.
    east = [
        ("C14", "+3V3", "GND", 71.60, 35.135, 180),    # IOVDD pin 1
        ("C15", "+3V3", "GND", 71.60, 39.235, 180),    # IOVDD pin 10
        ("C10", "+3V3", "GND", 71.60, 37.185, 180),    # VREG_VIN pin 44
        ("C12", "DVDD", "GND", 74.10, 34.800, 90),     # DVDD pin 50
        ("C18", "+3V3", "GND", 74.10, 38.000, 90),     # USB_VDD 48 / IOVDD 49
    ]
    west = [
        ("C16", "+3V3", "GND", 59.80, W1, 0),          # IOVDD pin 33
        ("C11", "DVDD", "GND", 56.40, W1, 0),          # VREG_VOUT pin 45
        ("C13", "DVDD", "GND", 53.40, W1, 0),          # DVDD pin 23
        ("FB1", "+3V3", "ADC_AVDD", 50.30, W1, 180),   # ADC_AVDD filter
        ("C17", "+3V3", "GND", 47.20, W1, 0),          # IOVDD pin 42
        ("C20", "XIN", "GND", 59.60, W2, 0),           # crystal load, Y1.1
        ("R16", "XOUT", "XOUT_XTAL", 56.50, W2, 0),    # XOUT series 1k
        ("C21", "XOUT_XTAL", "GND", 53.40, W2, 0),     # crystal load, Y1.3
        ("C19", "+3V3", "GND", 50.30, W2, 0),          # IOVDD pin 22
        ("R8", "RUN", "+3V3", 47.20, W2, 0),
        ("C9", "RUN", "GND", 44.10, W2, 0),
        ("C6", "ADC_AVDD", "GND", 54.60, RA, 0),       # ADC_AVDD pin 43
    ]
    for ref, n1, n2, px, py, rot in east + west:
        put_0603(ref, n1, n2, px, py, rot)

    # Row A west of the seat, packed westward from C6: flash and its bypass.
    xa = pack_row([("C6", P), ("U5", 1.8), ("C22", P), ("C7", P)],
                  RA, 56.10, -1, gap=0.1)
    assert abs(xa["C6"] - 54.60) < 1e-9, xa
    add("U5", gm.fp_flash8("U5", xa["U5"], RA, 0, gm.U("sym", "U5"),
                           {1: "QSPI_SS", 2: "QSPI_SD1", 3: "QSPI_SD2",
                            4: "GND", 5: "QSPI_SD0", 6: "QSPI_SCLK",
                            7: "QSPI_SD3", 8: "+3V3"}, side="B"))
    place("U5", "B", xa["U5"], RA, 1.8, 1.3, band=True)
    put_0603("C22", "+3V3", "GND", xa["C22"], RA)
    put_0603("C7", "+3V3", "GND", xa["C7"], RA)

    # Crystal, in the south pocket. rot 90 puts XIN (pad 1) at the north-east
    # corner, nearest pin 20, and leaves a 0.6mm strip east of the part for
    # the DVDD/SWCLK/SWDIO/RUN escapes. y=43.5 keeps its courtyard (41.4)
    # clear of U1's (41.385). 3.5 x 4.2mm courtyard against the pocket's
    # 4.55 x 5.05.
    YX, YY, YROT = 62.65, 43.50, 90
    add("Y1", mf.fp_crystal_3225_4p("Y1", mp.PARTS["Y1"].value, YX, YY, YROT,
                                    gm.U("sym", "Y1"), "XIN", "XOUT_XTAL",
                                    side="B"))
    place("Y1", "B", YX, YY, 2.1, 1.75, rot=YROT, band=True)

    # ---- B2: power path, VBUS -> D17 -> VSYS <- Q1 <- BAT+, VSYS -> U3 ----
    xa = pack_row([("C4", P), ("C3", P), ("U3", 1.7), ("Q1", 1.7), ("D17", 2.5)],
                  b2a, 75.50, -1)
    # R13 (Q1 gate pulldown) goes straight under Q1, R5 under U3.
    xb = pack_row([("C5", P), ("R7", P), ("R5", P), ("R13", P), ("R6", P)],
                  b2b, 75.50, -1)

    add("D17", gm.fp_diode("D17", xa["D17"], b2a, 0, "VSYS", "VBUS",
                           gm.U("sym", "D17"), val="B5819W"))
    place("D17", "B", xa["D17"], b2a, 2.5, 1.15, band=True)
    # AO3401A: G = VBUS, S = VSYS, D = BAT+. (The body diode then blocks
    # BAT+ -> VSYS and the charger, not Q1, charges the cell.)
    add("Q1", gm.fp_sot23("Q1", "AO3401A", xa["Q1"], b2a, 0, gm.U("sym", "Q1"),
                          {1: "VBUS", 2: "VSYS", 3: "BAT+"}, side="B"))
    place("Q1", "B", xa["Q1"], b2a, 1.7, 1.8, band=True)
    add("U3", gm.fp_sot23_5("U3", "AP2112K-3.3", xa["U3"], b2a, 0,
                            gm.U("sym", "U3"),
                            {1: "VSYS", 2: "GND", 3: "EN_LDO",
                             4: _nc("U3", "4"), 5: "+3V3"}, side="B"))
    place("U3", "B", xa["U3"], b2a, 1.7, 2.0, band=True)
    put_0603("C3", "VSYS", "GND", xa["C3"], b2a)
    put_0603("C4", "+3V3", "GND", xa["C4"], b2a)
    for ref, n1, n2 in [("R5", "EN_LDO", "GND"),
                        ("R6", "BAT+", "VBAT_SENSE"),
                        ("R7", "VBAT_SENSE", "GND"),
                        ("C5", "VBAT_SENSE", "GND"),
                        ("R13", "VBUS", "GND")]:
        put_0603(ref, n1, n2, xb[ref], b2b)

    # ---- B3: charger and battery, below the cell so the JST is reachable ----
    add("J2", mf.fp_jst_sh_mini("J2", 12.00, 74.95, 0, gm.U("sym", "J2"),
                                "BAT+", "GND"))
    place("J2", "B", 12.00, 74.95, 2.9, 3.28, band=True)

    # Starts east of H3's fastener seat (which reaches x=22.075) and ends at
    # x=39.60, well west of H4's.
    xa = pack_row([("C1", P), ("U2", 1.7), ("R3", P), ("C2", P), ("R4", P)],
                  b3a, 22.60, +1)
    add("U2", gm.fp_sot23_5("U2", "MCP73831", xa["U2"], b3a, 0,
                            gm.U("sym", "U2"),
                            {1: "STAT", 2: "GND", 3: "BAT+", 4: "VBUS",
                             5: "PROG"}, side="B"))
    place("U2", "B", xa["U2"], b3a, 1.7, 2.0, band=True)
    for ref, n1, n2 in [("C1", "VBUS", "GND"), ("R3", "PROG", "GND"),
                        ("C2", "BAT+", "GND"), ("R4", "VBUS", "LED_A")]:
        put_0603(ref, n1, n2, xa[ref], b3a)

    # ---------------------------------------------- mounting holes ---
    # See MOUNT_XY: a 38.1 x 38.1mm pattern on the only four through-board
    # windows big enough for a fastener. NOT band parts -- no band=True -- so
    # a hole under a switch body is an unexpected overlap and fails the build.
    #
    # Registered at the drill's own extent (Ø2.4, read from the footprint) and
    # not at fp_hole's Ø4.8 courtyard. That courtyard is a fastener allowance
    # drawn as a circle, and no circle of that size fits anywhere in this key
    # field: adjacent socket courtyards leave a 1.45mm gap in X. The real
    # fastener seat is proved by check_hole_clearance() against bodies and
    # features instead, which is the same argument the bands rest on, applied
    # to the front face.
    hole_half = copper_half(_probe(gm.fp_hole, "REF**", 0, 0))
    for hi, (hx, hy) in enumerate(MOUNT_XY, start=1):
        add(f"H{hi}", mf.fp_hole_mini(f"H{hi}", hx, hy))
        place(f"H{hi}", "F", hx, hy, *hole_half)

    # ---------------------------------------------- board file -------
    blocks_gfx = gm.build_blocks([(n, x0, y0, x1, y1)
                                  for (n, _g, x0, y0, x1, y1) in BLOCKS])
    print(check_blocks_grouped())
    print(check_back_clearance(PLACED))
    print(check_cell_clearance())
    print(check_on_board(fps))
    print(check_hole_clearance(PLACED))
    print(check_keepout_pads(fps))

    nets_decl = "\n".join(f'  (net {i} "{n}")' for i, n in enumerate(gm.NETS))
    b = BOARD
    edge = (f'  (gr_rect (start {b["x1"]} {b["y1"]}) (end {b["x2"]} {b["y2"]}) '
            f'(stroke (width 0.1) (type solid)) (fill none) (layer "Edge.Cuts") '
            f'(uuid "{gm.NU("edge")}"))')
    # B.SilkS, in band B3's empty second row -- the only clear silkscreen on
    # the board. Back silk has to be mirrored or it reads backwards, and it
    # needs `right` justification: on mirrored text `left` runs the string in
    # -X, which walked it straight off the west edge of the board.
    # Starts east of J2 (its MP pads and silk reach x 14.3) at size 1.2 so the
    # string ends inside the east edge: at x 2.5 / size 1.5 it ran over J2.
    title = (f'  (gr_text "SMK MACRO PAD 4x4 MINI -- RP2040 + RM2  rev A" '
             f'(at 16.0 77.6) (layer "B.SilkS") (uuid "{gm.NU("gt")}")\n'
             f'    (effects (font (size 1.2 1.2) (thickness 0.2)) '
             f'(justify right mirror)))')
    # The RM2 antenna keepout: a rule area on all four copper layers over the
    # on-board slab of the datasheet keepout (see rm2_keepout()).
    # In1.Cu carries the SOLID GND plane the whole routing plan leans on
    # (every stitch via, the thermal grid, the pour-fed pads). Round 6:
    # it was missing entirely -- the stack note said "plane" but no zone
    # was ever emitted, so every GND via connected two pours and no
    # plane. Solid fill, no thermal spokes (it is a plane, not a pour).
    zones = keepout_zone()
    for layer in ("F.Cu", "B.Cu", "In1.Cu"):
        # The In1 plane connects pads SOLID (thermal spokes starve in the
        # crowded connector region -- J1's shield was left floating); the
        # outer pours keep thermal relief for solderability.
        conn = "(connect_pads yes (clearance 0.5))" if layer == "In1.Cu" \
            else "(connect_pads (clearance 0.5))"
        zones += f'''  (zone (net {gm.NETI["GND"]}) (net_name "GND") (layer "{layer}") (uuid "{gm.NU("zone", layer)}") (hatch edge 0.5)
    {conn}
    (min_thickness 0.25) (filled_areas_thickness no)
    (fill yes (thermal_gap 0.5) (thermal_bridge_width 0.5))
    (polygon (pts (xy {b["x1"]} {b["y1"]}) (xy {b["x2"]} {b["y1"]}) (xy {b["x2"]} {b["y2"]}) (xy {b["x1"]} {b["y2"]})))
  )
'''
    build_pcb.last_fps = fps          # for decap_table() in main()
    return _PCB_TEMPLATE.format(
        nets_decl=nets_decl, fps="".join(fps), edge=edge, title=title,
        blocks_gfx=blocks_gfx, zones=zones)


# ================================================== project settings =======
def build_pro_mini():
    """gm.build_pro plus the two mini deltas: 0.15mm is the board's real track
    floor (JLC's 0.09 would let the router back into the 0.10 necks), and the
    lib_footprint_mismatch check is off because every back-side instance is a
    mirrored copy of a front-side library footprint by design."""
    d = json.loads(gm.build_pro(min_hole=0.2))
    ds = d["board"]["design_settings"]
    ds["rules"]["min_track_width"] = 0.15
    out = {}
    for k, v in ds.items():            # rule_severities sits before `rules`
        if k == "rules":
            out["rule_severities"] = {"lib_footprint_mismatch": "ignore"}
        out[k] = v
    d["board"]["design_settings"] = out
    return json.dumps(d, indent=2)


_DRU_COURTYARD = '''
# Courtyard-only overlaps with a KS-33 socket, each verified against REAL
# geometry (socket NPTH/pads/housing vs the other part's pad boxes, min gap
# >= 0.29mm; see generate_macropad_mini.check_back_clearance). The socket
# courtyard is socket outline + 0.25mm; the matrix diode tucks under its own
# switch's pad 1 by design, and U1/U2/U3 sit in the row bands with 0.3mm of
# copper clearance. Scoped to exactly these pairs so any new overlap still fires.
(rule "KS-33 socket courtyard vs matrix diode (own key, verified 0.29mm copper gap)"
\t(constraint courtyard_clearance (min -2mm))
\t(condition "(A.Reference == 'D*' && B.Reference == 'SW*') || (A.Reference == 'SW*' && B.Reference == 'D*')")
)

(rule "KS-33 socket courtyard vs U1/U2/U3 (verified 0.315mm copper gap)"
\t(constraint courtyard_clearance (min -0.5mm))
\t(condition "(A.Reference == 'SW*' && (B.Reference == 'U1' || B.Reference == 'U2' || B.Reference == 'U3')) || (B.Reference == 'SW*' && (A.Reference == 'U1' || A.Reference == 'U2' || A.Reference == 'U3'))")
)
'''

_DRU_RM2 = '''
# The RM2's official courtyard (pad overhang + margin) reaches y=17.8; the
# key-row-0 switch courtyard starts at y=17.5. Pad 14, the module's southern
# copper, ends at y=17.5 and SW4's switch body (F.Fab) starts at y=18.0, so the
# real gap is 0.5mm. Only the U6/SW4 pair, so any other overlap still fires.
(rule "RM2 courtyard vs SW4 (verified 0.5mm copper-to-body gap)"
\t(constraint courtyard_clearance (min -0.5mm))
\t(condition "(A.Reference == 'U6' && B.Reference == 'SW4') || (A.Reference == 'SW4' && B.Reference == 'U6')")
)
'''

_DRU_SPOKES = '''
# One resolved thermal spoke is enough for a GND pad: every SMD GND pad also
# gets a router stitch via straight to the In1 plane, so the spoke is only the
# pour connection. Avoids forcing solid (zone_connect 2) copper onto 0603 pads,
# which tombstones them in reflow.
(rule "GND pads: one resolved spoke"
\t(constraint min_resolved_spokes 1)
\t(condition "A.Type == 'Pad' && A.NetName == 'GND'")
)
'''


def build_dru_mini(extra_courtyard_rules=""):
    return (gm.build_dru(0.15) + _DRU_COURTYARD + _DRU_RM2
            + extra_courtyard_rules + _DRU_SPOKES)


# ============================================================ main =========
MODELS = "3dmodels"

def link_3dmodels():
    """Make ${KIPRJMOD}/3dmodels resolve inside the mini project.

    Five of the exported footprints reference ${KIPRJMOD}/3dmodels/... and the
    directory only exists under smk_macropad/, so the mini board opened with
    five missing models -- including gateron_socket.wrl and Gateron_KS-33.step.
    That matters more here than it would elsewhere: the 3D viewer is the only
    independent MECHANICAL check this board has, and its whole argument is
    mechanical. The socket is the part the bands are threaded around.

    Symlinked, not copied. The directory is 708kB and 705kB of that is one
    binary STEP file; a second copy in git would be a duplicate that can
    silently drift from the original. Falls back to a real copy on platforms
    where symlinks are unavailable.
    """
    src = os.path.join(gm.OUT, "smk_macropad", MODELS)
    dst = os.path.join(PRJDIR, MODELS)
    if not os.path.isdir(src):
        print(f"3dmodels: {src} is missing -- nothing to link")
        return
    if os.path.islink(dst) or os.path.exists(dst):
        print(f"3dmodels: already present at {MODELS}/")
        return
    rel = os.path.relpath(src, PRJDIR)
    try:
        os.symlink(rel, dst)
        print(f"3dmodels: symlinked {MODELS} -> {rel}")
    except OSError as e:
        shutil.copytree(src, dst)
        print(f"3dmodels: symlink unavailable ({e}), copied {src}")


def main():
    gm.FPBOX.clear()
    gm.guard_existing_board()          # reads gm.PRJDIR -- repointed at import
    print(gm.check_fab_limits())
    sch = ms.build_schematic_mini()
    pcb = build_pcb()
    # 0.2mm holes: the mini uses 0.5mm/0.2mm and 0.55mm/0.25mm vias in the
    # pockets where a 0.6mm barrel will not fit beside a pad, rather than
    # dropping the via into the pad. Each keeps JLCPCB's 0.15mm annular
    # minimum; 0.2mm is their standard multilayer drill floor.
    pro = build_pro_mini()
    dru = build_dru_mini()
    for name, content in [(f"{PROJ}.kicad_sch", sch), (f"{PROJ}.kicad_pcb", pcb),
                          (f"{PROJ}.kicad_pro", pro), (f"{PROJ}.kicad_dru", dru)]:
        with open(os.path.join(PRJDIR, name), "w") as f:
            f.write(content)
        print(f"wrote {name}  ({len(content)//1024} kB)")
    for name in (f"{PROJ}.kicad_sch", f"{PROJ}.kicad_pcb"):
        print(gm.check_parens(open(os.path.join(PRJDIR, name)).read(), name))
    unexpected, expected = gm.check_overlaps()
    print("overlap scan: {} expected (each key's diode under its own switch, "
          "band electronics inside the socket courtyards, RM2 decoupling "
          "under the module), {} unexpected"
          .format(len(expected), len(unexpected)))
    if unexpected:
        print("UNEXPECTED OVERLAPS -- investigate:")
        for r1, r2, amt in unexpected:
            print(f"  {r1} <-> {r2}: overlap ~{amt:.2f}mm (courtyard bounding boxes)")
        raise SystemExit(1)
    print(format_decap_table(decap_table(build_pcb.last_fps)))
    print("dedicated caps (placement order): " + ", ".join(
        "{}->{} {:.2f}".format(*r) for r in dedicated_table(build_pcb.last_fps)))
    # Writes kbd.pretty / kbd.kicad_sym / the lib tables into PRJDIR, and on
    # the way through runs check_schematic() -- spec CHECK 6, "every pin
    # still connected". Under lib_overrides() so the library footprints and
    # symbols are the mini's (4-pad crystal, official RM2 pads, KS-33
    # polygon courtyard, ...); PWR_FLAG is a KiCad global symbol, so it stays
    # out of kbd.kicad_sym.
    # The symbol text is built BEFORE the swap: build_lib_symbols_mini() itself
    # calls gm.build_lib_symbols(), which lib_overrides() is about to replace,
    # so building it lazily inside the swap recurses forever.
    syms = ms.build_lib_symbols_mini(include_power_flag=False)
    with mf.lib_overrides(symbols_fn=lambda: syms):
        gm.export_libs()
    # After export_libs(), because that is what writes the kbd.pretty entries
    # whose (model "${KIPRJMOD}/3dmodels/...") paths this satisfies.
    link_3dmodels()


if __name__ == "__main__":
    main()
