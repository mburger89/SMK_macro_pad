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
    y=0, so the datasheet's 18.5mm RF keepout falls off the board and costs
    no area at all. The old board spent 18.5 x 14.5mm on it.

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
it OVERWRITES the board file. The committed board now carries routed copper
(5179 segments, 257 vias) from route_macropad_mini.py, so re-running this
generator DISCARDS that routing. Re-route afterwards; the router recomputes
from source deterministically, so nothing is lost that cannot be rebuilt.
"""
import math
import os
import re
import shutil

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

def _expected_overlap_mini(r1, r2):
    if _gm_expected_overlap(r1, r2):
        return True          # each key's diode under its own switch
    sw = {f"SW{i}" for i in range(1, 17)}
    return ((r1 in sw and r2 in BAND_REFS) or
            (r2 in sw and r1 in BAND_REFS))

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
# order class, not of this layout, and both boards share it. Two lines
# differ: the title text (mini's own dimensions/description) and the
# absence of the antenna keepout zone, which is assembled in build_pcb()
# below rather than baked into this template.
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


def build_pcb():
    fps = []
    gm.FPBOX.clear()
    PLACED.clear()
    BAND_REFS.clear()
    CLEARANCE_HALF.clear()

    # ---------------------------------------------- KEY MATRIX -------
    # The fixed point. 19.05mm pitch is mechanical, so this rectangle is
    # what every other number on the board is fitted around.
    for i, (r, c) in enumerate(gm.KEYS):
        x, y = key_xy(r, c)
        n_sw = f"N_R{r}C{c}"
        fps.append(gm.fp_gateron(f"SW{i+1}", x, y, n_sw, f"COL{c}",
                                 gm.U("sym", f"SW{i+1}")))
        # the socket's back courtyard is asymmetric: -9.7 .. +7.9 in X
        place_box(f"SW{i+1}", "B", x - 9.7, x + 7.9, y - 7.5, y + 7.5)
        # Each key's diode tucks under its own switch. rot=270, so its
        # courtyard is the 2.5 x 1.15mm land turned on its side -- pass the
        # rotation to place() or the checks scan the wrong extents.
        fps.append(gm.fp_diode(f"D{i+1}", x - 8.5, y + 1.0, 270, f"ROW{r}",
                               n_sw, gm.U("sym", f"D{i+1}")))
        place(f"D{i+1}", "B", x - 8.5, y + 1.0, 2.5, 1.15, rot=270)

    # ---------------------------------------------- NORTH STRIP ------
    # The only full-width band with no keys in it, so everything that needs
    # a board edge, a user's finger or a line of sight lives here.

    # Power switch on the WEST edge: fp_slide's lever points local -Y, and
    # rot=90 turns that into board -X, straight out through the edge.
    fps.append(gm.fp_slide("SW17", 3.45, 8.75, 90, gm.U("sym", "SW17"),
                           {1: "VSYS", 2: "EN_LDO", 3: "GND"}))
    place("SW17", "F", 3.45, 8.75, 5.3, 3.1, rot=90)

    # USB-C on the NORTH edge (the one placement the user fixed). rot=180
    # points the mouth toward -Y with the pads south of it.
    usb_net = {"A1": "GND", "B12": "GND", "A12": "GND", "B1": "GND", "S1": "GND",
               "A4": "VBUS", "B9": "VBUS", "A9": "VBUS", "B4": "VBUS",
               "A5": "CC1", "B5": "CC2", "A6": "USB_DP", "B6": "USB_DP",
               "A7": "USB_DM", "B7": "USB_DM", "A8": None, "B8": None}
    # Courtyard is 5.32 either side in X, but -4.15 .. +5.27 in Y, and rot=180
    # flips that to -5.27 .. +4.15 -- hence place_box rather than place.
    ux, uy = 16.60, 4.60
    fps.append(gm.fp_usbc("J1", ux, uy, 180, gm.U("sym", "J1"), usb_net))
    place_box("J1", "F", ux - 5.32, ux + 5.32, uy - 4.15, uy + 5.27)

    fps.append(gm.fp_sot23_5("U4", "USBLC6-2SC6", 27.00, 4.00, 0,
                             gm.U("sym", "U4"),
                             {1: "USB_DM", 2: "GND", 3: "USB_DP", 4: "USB_DP",
                              5: "VBUS", 6: "USB_DM"}, npins=6))
    place("U4", "F", 27.00, 4.00, 1.7, 2.0)

    # Front-side passives and indicators, west to east along the top.
    for ref, val, n1, n2, px, py, led in [
            ("R1", "5.1k", "CC1", "GND", 32.50, 4.00, False),
            ("R2", "5.1k", "CC2", "GND", 37.00, 4.00, False),
            ("LED2", "STATUS", "GND", "LED2_A", 41.50, 4.00, True),
            ("R12", "330", "STATUS_LED", "LED2_A", 46.00, 4.00, False),
            ("LED1", "CHG", "STAT", "LED_A", 50.50, 4.00, True),
            ("R10", "470", "RM2_DATA", "RM2_DOUT", 55.50, 4.00, False),
            ("R11", "10k", "RM2_DATA", "RM2_NIRQ", 55.50, 8.50, False)]:
        fps.append(gm.fp_0603(ref, val, px, py, 0, gm.U("sym", ref), n1, n2,
                              led=led))
        place(ref, "F", px, py, 1.5, 0.9)

    # Debug and programming, on the BACK so their through-hole leads come out
    # in the strip rather than under the switch plate.
    fps.append(gm.fp_btn6mm("SW18", "RESET", 11.20, 13.85, 0,
                            gm.U("sym", "SW18"), "RUN", "GND", side="B"))
    place("SW18", "B", 11.20, 13.85, 4.4, 3.5)
    fps.append(gm.fp_btn6mm("SW19", "BOOTSEL", 21.20, 13.85, 0,
                            gm.U("sym", "SW19"), "BOOTSEL", "GND", side="B"))
    place("SW19", "B", 21.20, 13.85, 4.4, 3.5)
    fps.append(gm.fp_swd_header("J3", 30.50, 12.20, 0, gm.U("sym", "J3"),
                                "SWCLK", "GND", "SWDIO", side="B"))
    place("J3", "B", 30.50, 12.20, 2.2, 4.6)
    fps.append(gm.fp_0603("R9", "330", 36.00, 13.85, 0, gm.U("sym", "R9"),
                          "BOOTSEL", "QSPI_SS", side="B"))
    place("R9", "B", 36.00, 13.85, 1.5, 0.9)

    # RM2 stood on end at the EAST end: rot=270 sends its antenna edge
    # (local -X) to board -Y, so the 18.5mm RF keepout falls off the north
    # edge and costs no board area. The reference text goes to the module
    # centre because the default ref_at is out in the keepout, off-board;
    # the "RF KEEPOUT" marking is dropped for the same reason.
    fps.append(gm.fp_rm2("U6", 68.00, 8.75, gm.U("sym", "U6"), rot=270,
                         ref_at=(0, 0), val_at=(0, 0), keepout_text=False))
    place("U6", "F", 68.00, 8.75, 8.55, 7.55, rot=270)

    # ---------------------------------------------- BACK BANDS -------
    # Everything below is on B.Cu, inside the switch courtyards. That is
    # deliberate and it is what makes the board this small; see the module
    # docstring. check_back_clearance() proves each part clears the real
    # pads and holes.
    P = 1.5   # 0603 courtyard half-width
    b1a, b1b = band_rows("B1")
    b2a, b2b = band_rows("B2")
    b3a, _b3b = band_rows("B3")

    def put_0603(ref, val, n1, n2, px, py, led=False):
        fps.append(gm.fp_0603(ref, val, px, py, 0, gm.U("sym", ref), n1, n2,
                              led=led, side="B"))
        place(ref, "B", px, py, 1.5, 0.9, band=True)

    # ---- B1: RP2040 core ----
    # QFN-56 sides: 1-14 west, 15-28 south, 29-42 east, 43-56 north. QSPI and
    # USB leave north (row A, toward the USB-C), crystal and SWD leave south
    # (row B), the matrix leaves west, the RM2 nets leave east.
    u1x, u1y = 65.50, sum(BANDS["B1"]) / 2
    rp_net = {n: netname for (n, _label, netname) in gm.RP2040_PINOUT}
    rp_net[57] = "GND"
    # ep=3.2 per the RP2040 datasheet land pattern. The main board's 5.0
    # oversize would pinch U1's interior escape corridors to 0.85mm here
    # (U1 sits between key holes on the mini), provably stranding the
    # crystal and +3V3 pins on the south face -- routing ledger, round 5.
    u1_fp = gm.fp_rp2040("U1", u1x, u1y, gm.U("sym", "U1"), rp_net, side="B",
                         ep=3.2)
    fps.append(u1_fp)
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

    # Row A shares its Y with the H1/H2 fastener seats (which reach y=36.985),
    # so it stops west of x=55.60 and starts east of x=24.80, clearing both.
    # Row B starts at y=37.685 and is north-clear of them, so it packs right up
    # against U1. FB1/C6 stay adjacent to U1's ADC_AVDD pins on its east side.
    xa = pack_row([("U5", 1.8), ("C22", P), ("C7", P), ("C14", P), ("C15", P),
                   ("C16", P), ("C17", P), ("C18", P), ("C19", P)],
                  b1a, 55.60, -1)
    xb = pack_row([("Y1", 1.9), ("C20", P), ("C21", P), ("C10", P), ("C11", P),
                   ("C12", P), ("C13", P), ("R8", P), ("C9", P)],
                  b1b, 60.90, -1)
    xa.update(pack_row([("FB1", P)], b1a, 70.10, +1))
    xb.update(pack_row([("C6", P)], b1b, 70.10, +1))

    fps.append(gm.fp_flash8("U5", xa["U5"], b1a, 0, gm.U("sym", "U5"),
                            {1: "QSPI_SS", 2: "QSPI_SD1", 3: "QSPI_SD2",
                             4: "GND", 5: "QSPI_SD0", 6: "QSPI_SCLK",
                             7: "QSPI_SD3", 8: "+3V3"}, side="B"))
    place("U5", "B", xa["U5"], b1a, 1.8, 1.3, band=True)
    fps.append(gm.fp_crystal_smd("Y1", "12MHz", xb["Y1"], b1b, 0,
                                 gm.U("sym", "Y1"), "XIN", "XOUT", side="B"))
    place("Y1", "B", xb["Y1"], b1b, 1.9, 1.55, band=True)

    for ref, val, n1, n2 in [
            ("C22", "100n", "+3V3", "GND"),
            ("C7",  "10u",  "+3V3", "GND"),
            ("C14", "100n", "+3V3", "GND"), ("C15", "100n", "+3V3", "GND"),
            ("C16", "100n", "+3V3", "GND"), ("C17", "100n", "+3V3", "GND"),
            ("C18", "100n", "+3V3", "GND"), ("C19", "100n", "+3V3", "GND"),
            ("FB1", "ferrite", "+3V3", "ADC_AVDD")]:
        put_0603(ref, val, n1, n2, xa[ref], b1a)
    for ref, val, n1, n2 in [
            ("C20", "18p",  "XIN", "GND"), ("C21", "18p", "XOUT", "GND"),
            ("C10", "1u",   "VREG_VIN", "GND"),
            ("C11", "1u",   "DVDD", "GND"),
            ("C12", "100n", "DVDD", "GND"), ("C13", "100n", "DVDD", "GND"),
            ("R8",  "1k",   "RUN", "+3V3"), ("C9", "100n", "RUN", "GND"),
            ("C6",  "100n", "ADC_AVDD", "GND")]:
        put_0603(ref, val, n1, n2, xb[ref], b1b)

    # ---- B2: power path, VBUS -> D17 -> VSYS <- Q1 <- BAT+, VSYS -> U3 ----
    xa = pack_row([("C4", P), ("C3", P), ("U3", 1.7), ("Q1", 1.7), ("D17", 2.5)],
                  b2a, 75.50, -1)
    xb = pack_row([("C5", P), ("R7", P), ("R6", P), ("R5", P)], b2b, 75.50, -1)

    fps.append(gm.fp_diode("D17", xa["D17"], b2a, 0, "VSYS", "VBUS",
                           gm.U("sym", "D17"), val="B5819W"))
    place("D17", "B", xa["D17"], b2a, 2.5, 1.15, band=True)
    fps.append(gm.fp_sot23("Q1", "DMG3415U", xa["Q1"], b2a, 0, gm.U("sym", "Q1"),
                           {1: "VBUS", 2: "BAT+", 3: "VSYS"}, side="B"))
    place("Q1", "B", xa["Q1"], b2a, 1.7, 1.8, band=True)
    fps.append(gm.fp_sot23_5("U3", "AP2112K-3.3", xa["U3"], b2a, 0,
                             gm.U("sym", "U3"),
                             {1: "VSYS", 2: "GND", 3: "EN_LDO", 4: None,
                              5: "+3V3"}, side="B"))
    place("U3", "B", xa["U3"], b2a, 1.7, 2.0, band=True)
    put_0603("C3", "1u", "VSYS", "GND", xa["C3"], b2a)
    put_0603("C4", "10u", "+3V3", "GND", xa["C4"], b2a)
    for ref, val, n1, n2 in [("R5", "100k", "EN_LDO", "GND"),
                             ("R6", "1M", "BAT+", "VBAT_SENSE"),
                             ("R7", "1M", "VBAT_SENSE", "GND"),
                             ("C5", "100n", "VBAT_SENSE", "GND")]:
        put_0603(ref, val, n1, n2, xb[ref], b2b)

    # ---- B3: charger and battery, below the cell so the JST is reachable ----
    fps.append(gm.fp_jst_sh("J2", 12.00, 74.95, 0, gm.U("sym", "J2"),
                            "BAT+", "GND"))
    place("J2", "B", 12.00, 74.95, 2.9, 3.28, band=True)

    # Starts east of H3's fastener seat (which reaches x=22.075) and ends at
    # x=39.60, well west of H4's.
    xa = pack_row([("C1", P), ("U2", 1.7), ("R3", P), ("C2", P), ("R4", P)],
                  b3a, 22.60, +1)
    fps.append(gm.fp_sot23_5("U2", "MCP73831", xa["U2"], b3a, 0,
                             gm.U("sym", "U2"),
                             {1: "STAT", 2: "GND", 3: "BAT+", 4: "VBUS",
                              5: "PROG"}, side="B"))
    place("U2", "B", xa["U2"], b3a, 1.7, 2.0, band=True)
    for ref, val, n1, n2 in [("C1", "4.7u", "VBUS", "GND"),
                             ("R3", "6.8k", "PROG", "GND"),
                             ("C2", "4.7u", "BAT+", "GND"),
                             ("R4", "1k", "VBUS", "LED_A")]:
        put_0603(ref, val, n1, n2, xa[ref], b3a)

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
        fps.append(gm.fp_hole(f"H{hi}", hx, hy))
        place(f"H{hi}", "F", hx, hy, *hole_half)

    # ---------------------------------------------- board file -------
    blocks_gfx = gm.build_blocks([(n, x0, y0, x1, y1)
                                  for (n, _g, x0, y0, x1, y1) in BLOCKS])
    print(check_blocks_grouped())
    print(check_back_clearance(PLACED))
    print(check_cell_clearance())
    print(check_on_board(fps))
    print(check_hole_clearance(PLACED))

    nets_decl = "\n".join(f'  (net {i} "{n}")' for i, n in enumerate(gm.NETS))
    b = BOARD
    edge = (f'  (gr_rect (start {b["x1"]} {b["y1"]}) (end {b["x2"]} {b["y2"]}) '
            f'(stroke (width 0.1) (type solid)) (fill none) (layer "Edge.Cuts") '
            f'(uuid "{gm.NU("edge")}"))')
    # B.SilkS, in band B3's empty second row -- the only clear silkscreen on
    # the board. Back silk has to be mirrored or it reads backwards, and it
    # needs `right` justification: on mirrored text `left` runs the string in
    # -X, which walked it straight off the west edge of the board.
    title = (f'  (gr_text "SMK MACRO PAD 4x4 MINI -- RP2040 + RM2  rev A" '
             f'(at 2.5 77.6) (layer "B.SilkS") (uuid "{gm.NU("gt")}")\n'
             f'    (effects (font (size 1.5 1.5) (thickness 0.25)) '
             f'(justify right mirror)))')
    # NO antenna keepout zone. U6 is rotated so its RF keepout points off the
    # north edge; only 0.5mm of board falls inside it. The base board spends
    # 18.5 x 14.5mm on a keepout zone -- this variant spends none, which is a
    # meaningful part of how it got smaller.
    # In1.Cu carries the SOLID GND plane the whole routing plan leans on
    # (every stitch via, the thermal grid, the pour-fed pads). Round 6:
    # it was missing entirely -- the stack note said "plane" but no zone
    # was ever emitted, so every GND via connected two pours and no
    # plane. Solid fill, no thermal spokes (it is a plane, not a pour).
    zones = ""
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
    return _PCB_TEMPLATE.format(
        nets_decl=nets_decl, fps="".join(fps), edge=edge, title=title,
        blocks_gfx=blocks_gfx, zones=zones)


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
    sch = gm.build_schematic()         # identical circuit, reused verbatim
    pcb = build_pcb()
    # 0.2mm holes: the mini uses 0.5mm/0.2mm and 0.55mm/0.25mm vias in the
    # pockets where a 0.6mm barrel will not fit beside a pad, rather than
    # dropping the via into the pad. Each keeps JLCPCB's 0.15mm annular
    # minimum; 0.2mm is their standard multilayer drill floor.
    pro = gm.build_pro(min_hole=0.2)
    dru = gm.build_dru(0.15)
    for name, content in [(f"{PROJ}.kicad_sch", sch), (f"{PROJ}.kicad_pcb", pcb),
                          (f"{PROJ}.kicad_pro", pro), (f"{PROJ}.kicad_dru", dru)]:
        with open(os.path.join(PRJDIR, name), "w") as f:
            f.write(content)
        print(f"wrote {name}  ({len(content)//1024} kB)")
    for name in (f"{PROJ}.kicad_sch", f"{PROJ}.kicad_pcb"):
        print(gm.check_parens(open(os.path.join(PRJDIR, name)).read(), name))
    unexpected, expected = gm.check_overlaps()
    print("overlap scan: {} expected (each key's diode under its own switch, "
          "plus band electronics inside the socket courtyards), {} unexpected"
          .format(len(expected), len(unexpected)))
    if unexpected:
        print("UNEXPECTED OVERLAPS -- investigate:")
        for r1, r2, amt in unexpected:
            print(f"  {r1} <-> {r2}: overlap ~{amt:.2f}mm (courtyard bounding boxes)")
        raise SystemExit(1)
    # Writes kbd.pretty / kbd.kicad_sym / the lib tables into PRJDIR, and on
    # the way through runs check_schematic() -- spec CHECK 6, "every pin
    # still connected". The schematic is reused verbatim, so it should read
    # exactly as it does for the main board.
    gm.export_libs()
    # After export_libs(), because that is what writes the kbd.pretty entries
    # whose (model "${KIPRJMOD}/3dmodels/...") paths this satisfies.
    link_3dmodels()


if __name__ == "__main__":
    main()
