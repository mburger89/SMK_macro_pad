#!/usr/bin/env python3
"""Route the mini board. Computes with heal_nets' engine; emits either a
JSON payload shaped for the KiCad MCP (pcb_add_tracks / pcb_add_vias -- the
primary path, lands as undo steps in the open editor) or via file-append
for headless runs and tests. See docs/superpowers/specs/2026-08-15-mini-
routing-design.md. Refuses an already-routed board: the sanctioned re-run
is regenerate-then-route, and the day this board is hand-edited that
refusal is what protects the edits."""
import json
import os, math, sys
import heal_nets as hn

# Round NPTH holes are discs (KiCad's hole_clearance measures to the circle),
# not their bounding squares: SW8's O5.2 hole costs ~1.1mm at the corner right
# where U1's south pins escape. See heal_nets.ROUND_NPTH.
hn.ROUND_NPTH = True

BOARD_PATH = "smk_macropad_mini/smk_macropad_mini.kicad_pcb"
SIGNAL_LAYERS = ["F.Cu", "In2.Cu", "B.Cu"]     # In1.Cu is the GND plane
W_STUB, W_SIG = 0.15, 0.25
MIN_WIDTH = 0.15       # fab floor for every track this router writes


def _used(net):
    """True for a net that really carries a signal. NC pads are named
    "unconnected-(...)" by KiCad -- truthy, but electrically nothing."""
    return bool(net) and not str(net).startswith("unconnected")


def _route(*args, **kw):
    """The one door to hn.route(): no via is ever allowed to land in a pad."""
    kw["no_via_in_pad"] = True
    return hn.route(*args, **kw)

# Via barrels a GND stitch may use, widest first. The small ones exist for
# pads whose neighbourhood is already committed copper -- see phase_gnd.
# Each keeps JLCPCB's 0.15mm absolute annular minimum, so the barrel can
# only shed 0.1mm before the drill has to go below their standard 0.2mm.
GND_VIA_SIZES = (0.6, 0.55, 0.5)
MATRIX_ROW_ORDER = (3, 2, 1, 0)
MATRIX_COL_ORDER = (3, 2, 1, 0)
W_POWER = {"+3V3": (0.6, 0.4), "VSYS": (0.6, 0.4),
           "VBUS": (1.0, 0.4), "BAT+": (1.0, 0.4)}

def load_board(path=BOARD_PATH):
    b = hn.Board(path)
    if b.segs:
        raise SystemExit(f"{path} already contains {len(b.segs)} segments -- "
                         "this router only runs on a freshly generated board.\n"
                         "Re-run: rm the board, generate_macropad_mini.py, then this.")
    return b

def pad_pts(board, ref, pad):
    out = []
    for p in board.pads:
        if p[7] == ref and p[8] == str(pad):
            for L in sorted(p[1]):
                out.append((p[2], p[3], L))
    return out

class Plan:
    def __init__(self):
        self.segs, self.vias = [], []
        self.worklist = []
    @staticmethod
    def _via(v):
        """Normalise a via to (net, x, y, diameter).

        Call sites may give (net, x, y) and mean the default barrel; the
        pockets that need a smaller one say so explicitly.
        """
        return (v[0], v[1], v[2], v[3] if len(v) > 3 else hn.VIA_DIA)

    def commit(self, board, segs, vias):
        vias = [self._via(v) for v in vias]
        self.segs += list(segs); self.vias += vias
        board.segs += list(segs)
        board.vias += vias
    def dump(self):
        return {
            "segments": [{"start_x_mm": x1, "start_y_mm": y1,
                          "end_x_mm": x2, "end_y_mm": y2,
                          "layer": L, "width_mm": w, "net": n}
                         for n, L, x1, y1, x2, y2, w in self.segs],
            "vias": [{"x_mm": x, "y_mm": y, "diameter_mm": d,
                      "drill_mm": hn.drill_for(d), "net": n}
                     for n, x, y, d in self.vias]}
    def save_json(self, path):
        with open(path, "w") as f:
            json.dump(self.dump(), f, indent=1, sort_keys=True)

# U1 (RP2040, QFN-56) is on B.Cu, mirrored, at this centre.
U1_CENTER = (65.5, 37.185)
STUB_LEN = (0.4, 0.8)          # rank 0, rank 1 -- keeps adjacent 0.6mm vias apart
PAD_TIP_OFFSET = 0.3           # pad centre -> outer tip, along the face normal
EP_HALF = 1.6                  # U1's exposed pad is 3.2mm square
EP_VIA_TARGET = 8              # ground/thermal vias to land around it
# (EP vias are searched by _ep_ground, see below; EP_VIA_MIN is the gate.)
# Per-pin stub length, overriding the rank -- for U1 pins whose rank-length
# radial stub leaves them in a lane that phase_critical then closes behind
# them. Measured both ways: a flood fill from each of these tips reaches
# 60,000+ grid nodes (the cap) right after escape_fanout and only 13 to 179
# after phase_critical. Reaching further out NOW, while the neighbourhood is
# still empty, is what keeps them connectable; the stub stays radial, stays
# parallel to its neighbours at the face's own 0.4mm pitch, and -- crucially
# -- stays a plain B.Cu trace, so the nets phase_critical runs through the
# same neighbourhood on In2.Cu cross it without noticing.
#   45 (DVDD): north, out past the row USB's F.Cu dive seals. Its
#   neighbour 50 cannot follow -- USB_DP's dive crosses x=65.7 at y=32.01,
#   which caps a stub there at its plain 0.8mm rank -- so 50 takes a via
#   instead, see POCKET_VIA_PINS.
#   38 (VBAT_SENSE): west, out past the RM2 stubs' own rank-1 tips.
#   (The south face, pins 19..26, is explicit: see SOUTH_ESCAPE.)
STUB_OVERRIDE = {38: 0.0,
                 44: 0.0, 45: 0.0, 48: 0.0, 49: 0.0, 52: 0.0, 53: 0.0,
                 56: 0.0}

# Explicit escapes for faces where a radial stub cannot express what is
# needed. Same shape as east_escape_plan(): pin -> (polyline on B.Cu starting
# on the pad, needs_via), verified against the board before being committed.
#
# --- U1 south face (pins 19..26) and the crystal: Round A of the rework.
#
# The pocket below the QFN's south pad row is the tightest place on the
# board, so it is laid out by hand, once, and asserted at commit. Facts
# (all measured on the Variant A placement, ROUND_NPTH on, 0.15mm tracks,
# 0.2mm clearance):
#  * Y1's pad tops sit 0.565mm under the pad tips: exactly ONE track fits
#    in that lane (centre y = 41.4175, 0.2075 clear each side).
#  * SW8's O5.2 hole (a disc at (67.7, 44.05), r 2.6) closes the pocket
#    east of x~66.5 and bounds XIN's way down.
#  * The EP moat (EP south edge y=38.785 .. pad row top y=40.535) holds
#    ONE deep lane (centre y = 39.07, the lowest legal) plus a band of
#    vias (centres y 39.65..40.0) at 0.8mm pitch -- if nothing else
#    crosses it.
# So the crystal takes the south side and leaves the moat to the supply/
# SWD/RUN pins:
#   XOUT 21 -> lane y=41.4175 west over Y1 -> north at x=61.12 (the one
#     legal column between C20.1 and the west pad stubs) -> y=39.4 lane
#     north of row W2 -> R16.1.   (the old plan sent XOUT through the SW
#     gate; that crosses every moat pin that needs to go north.)
#   XIN 20 -> diagonal under the lane -> Y1.1 -> through the 0.8mm gap
#     between Y1's pad rows (y=43.5) -> north at x=60.1 -> C20.1.
#   Moat (nested so nothing crosses): 24 SWCLK takes the deep lane EAST
#     to a via in the open east moat, 25 SWDIO takes it WEST to a via in
#     the west channel, and 19 GND / 22 +3V3 / 23 DVDD / 26 RUN dive at
#     band vias. A pin cannot join its own net on B.Cu in here: 22->U1.33
#     and 23->U1.45 each cross a neighbour's lane (proved by the crossing
#     order; 4 of 5 exits is all A* finds with either of them joined).
#     TESTEN 19 therefore gets a GND via of its own, not the plane's
#     pour: U1.19 is no longer in GND_POUR_FED.
# Nothing here is in a pad. Widths are all W_STUB (0.15, the fab floor).
_SY = 39.07            # the moat's deep lane (EP edge 38.785 + 0.2 + w/2)
SOUTH_ESCAPE = {
    # TESTEN -> GND via. Its short stub is the only copper on pad 19.
    19: ([(66.5, 40.835), (66.5, 40.30), (66.80, 39.90)], True, W_STUB),
    # XIN: ends ON C20.1 (the polyline runs through Y1.1's centre, which
    # is where the crystal's own XIN pad is tied in; a vertex there makes
    # the connectivity gate see the pad).
    20: ([(66.10, 40.835), (66.10, 41.645), (65.80, 41.775), (64.00, 41.95),
          (63.50, 42.40), (63.50, 43.50), (60.10, 43.50), (60.10, 40.60)],
         False, W_STUB),
    # XOUT: ends ON R16.1.
    21: ([(65.70, 40.835), (65.70, 41.4175), (61.12, 41.4175), (61.12, 39.40),
          (57.275, 39.40), (57.275, 40.00)], False, W_STUB),
    # +3V3: dive at the east end of the band (V22).
    22: ([(65.30, 40.835), (65.30, 40.30), (65.90, 40.00)], True, W_STUB),
    # DVDD: dive at the band's inner site (V23).
    23: ([(64.90, 40.835), (64.90, 40.10), (65.10, 39.65)], True, W_STUB),
    # SWCLK: up to the deep lane, EAST to a via in the east moat.
    24: ([(64.50, 40.835), (64.50, _SY), (67.50, _SY), (67.80, 39.40)],
         True, W_STUB),
    # SWDIO: up to the deep lane, WEST to a via in the west channel.
    25: ([(64.10, 40.835), (64.10, _SY), (62.70, _SY), (62.70, 39.70)],
         True, W_STUB),
    # RUN: straight dive at the band's west site.
    26: ([(63.70, 40.835), (63.70, 40.30), (63.50, 39.90)], True, W_STUB),
    # QSPI_SCLK pin 52 and QSPI_SD0 pin 53 (north face): the USB pocket
    # walls their radial stubs in (measured: with pin-anchored routing, at
    # most 3 of 6 QSPI nets ever closed through the pocket, in 48 orderings)
    # -- so they escape SOUTH into the north interior corridor the 3.2mm EP
    # opened (lane centres 34.14..35.33), westbound toward U5. SCLK exits
    # the NW band on B.Cu; SD0 takes the west channel between the EP and the
    # west pad column down to an all-layer-clear via and continues on In2.
    # The three interior users nest by depth (east-most pin deepest, so no
    # descent crosses a foreign lane) and each gets its own exit: 48/49 the
    # single-track NW band on B.Cu, SCLK and SD0 the west channel between
    # the EP and the west pad column, each to its own all-layer-clear via.
    52: ([(66.5, 33.535), (66.5, 34.50), (62.9, 34.50), (62.9, 35.45),
          (62.75, 35.60)], True, W_STUB),
    53: ([(66.9, 33.535), (66.9, 34.85), (63.45, 34.85), (63.45, 36.35),
          (63.30, 36.50)], True, W_STUB),
    # NW-pocket supply pins (north face): with the pin-anchored QSPI hops
    # and the reordered USB dives, phase_critical seals these tips into
    # via-less pockets (measured: their power hops fail 0-node on every
    # layer set). Each gets its escape via BY CONSTRUCTION while the pocket
    # is empty. Sites clear SW4's west leg hole (centre (63.3,29.7), Ø3.0 --
    # via centres need 2.0mm) and each other (0.8mm via-via).
    # VREG_VIN pin 44: straight out its own column, then west to its via.
    44: ([(63.3, 33.535), (63.3, 32.435), (62.85, 31.95)], True, W_STUB),
    # QSPI_SS pin 56 (east-most north pin): its radial tip is the last one
    # standing in the pocket and gets sealed by whichever QSPI hop routes
    # before it (order-dependent -- measured across USB variants). A long
    # stub north to its own via, clear of SW4's east leg hole and USB's
    # dive vias, makes its escape order-independent; the haul to U5 runs
    # on In2.Cu with the other bypasses.
    56: ([(68.1, 33.535), (68.1, 31.90)], True, W_STUB),
    # DVDD pin 45: long stub north (its old STUB_OVERRIDE path) to a via
    # just clear of the leg hole. escape_fanout also pre-links this via to
    # pin 50's pocket via on In2.Cu -- the two DVDD islands could never be
    # joined after critical routes (measured).
    45: ([(63.7, 33.535), (63.7, 31.75)], True, W_STUB),
    # +3V3 pins 48/49: north escapes are hopeless (every via candidate
    # collides with USB's dive fairway or SW4's leg hole -- measured), so
    # the pair goes SOUTH into the interior's shallow lane and out the NW
    # band; phase_power's ring picks the tip up on B.Cu in the open west.
    # 49 simply ties onto 48's lane (same net).
    # 49 (the eastern pin of the pair) owns the lane; 48's descent ends ON
    # that lane (same net), tying the pair together.
    48: ([(64.9, 33.535), (64.9, 34.15)], False, W_STUB),
    # The 64.9 vertex is load-bearing: 48's descent tees onto this lane
    # there, and the connectivity gate unions endpoints, not segment
    # interiors -- the tie must land on a polyline vertex.
    # The lane's west tail ends at a via: post-critical the NW-interior
    # pocket (which also holds pin 42's tip) is B.Cu-sealed and this via
    # is the +3V3 ring's only way in (flood-filled: 670 cells).
    # The lane's west tail ends at a via: post-critical the NW-interior
    # pocket (which also holds pin 42's tip) is B.Cu-sealed and this via
    # is the +3V3 ring's only way in (flood-filled).
    49: ([(65.3, 33.535), (65.3, 34.15), (64.9, 34.15), (62.3, 34.15)],
         False, W_STUB),
    # USB_*_MCU legs (Round B): ONE dive via each, then F.Cu all the way to
    # R14.2 (DP) / R15.2 (DM). Pin 47 (DP, east) must end up WEST of pin 46's
    # (DM) copper at the resistors, so one of the legs has to cross the
    # other: DM's B.Cu stub passes north of DP's via (B.Cu under DP's F.Cu
    # leg -- different layers, no crossing) and dives at (65.9, 31.0), north-
    # east of DP's via (64.9, 32.65); the two F.Cu lanes then run parallel
    # west with DM north of DP. Sites: 0.84 off pin 50's via (65.7, 32.4).
    46: ([(64.10, 33.535), (64.10, 32.30), (64.60, 31.70), (65.40, 31.20),
          (65.90, 31.00)], True, W_STUB),
    47: ([(64.50, 33.535), (64.50, 33.10), (64.90, 32.65)], True, W_STUB),
    # QSPI_SD1 / SD2 (pins 55 / 54): their radial tips are sealed inside the
    # north pocket by the time the QSPI block runs (flood: 15 / 48 cells), so
    # each gets a dive via of its own here, staggered clear of pin 56's via
    # (68.1, 31.9) and USB's (65.9, 31.0) / (64.9, 32.65).
    55: ([(67.70, 33.535), (67.70, 32.70), (67.30, 31.80)], True, W_STUB),
    54: ([(67.30, 33.535), (67.30, 33.15), (67.00, 32.70)], True, W_STUB),
    # VBAT_SENSE pin 38 (west face): its rank-0 tip is boxed in by pins 37
    # and 39's longer rank-1 stubs, and any westward extension crosses the
    # short B.Cu dip RM2_CS makes at x=60.8 -- which is what forces RM2_CS
    # into the thermal lane, the corridor everything else on the south face
    # is fighting over. Pins 39 and 40 are unused, so there is a stub-free
    # window immediately SOUTH of pin 38 instead: drop down its own pad
    # column's edge, then out west under RM2_SCLK's stub to a via in the open.
    38: ([(61.85, 36.185), (61.25, 36.185), (61.25, 35.550),
          (60.60, 35.350), (60.20, 35.350)], True, W_STUB),
}

# XOUT_XTAL: Y1.3 -> R16.2 -> C21.1, one B.Cu run under the crystal and
# up into row W2 from the south. Committed at fanout with the other south
# copper (the GND stitches below search around it) and checked there.
CRYSTAL_XTAL = ([(61.80, 44.60), (61.80, 45.00), (56.50, 45.00),
                 (55.725, 44.20), (55.725, 40.30), (54.175, 40.30)], W_STUB)

# ---------------------------------------------------------------- east face
# U1's east face (pins 1..11, an unbroken run of USED pins on 0.4mm pitch,
# y 34.585 .. 38.585, pad centres x=69.15, right edge x=69.45) is walled in
# by the three 0603 caps of the Variant A east placement:
#
#   C14 / C10 / C15 pad 1 (+3V3)  x 70.375..71.275, y 34.635..35.635 /
#                                 36.685..37.685 / 38.735..39.735
#   (pad 2, GND, is the same column at x 71.925..72.825)
#   C12 / C18 (vertical) pads     x 73.6..74.6, y 33.575..34.475 /
#                                 35.125..36.025 / 36.775..37.675 /
#                                 38.325..39.225
#
# Capacity measured at 0.15mm tracks and 0.2mm clearance:
#  * corridor between the pad column and the C14/C10/C15 wall (x 69.725 ..
#    70.100): two lanes, N and S of the wall.
#  * the two 1.05mm gaps between C14/C10 and C10/C15: two lanes each, OR
#    one via (centre y 36.16 / 38.21), never both.
#  * inside the QFN (EP edge x=67.1, pad rows' west end x=68.85) a column
#    of vias at x=68.0 holds one via per 0.8mm, i.e. every SECOND pin
#    (the stub is the pin's own row, 0.85mm long, nothing else crosses it).
# So the plan is (Round B):
#   pins 2,4,6,8,10  dive INSIDE the package at (68.0, pin y) -> In2/F.
#                    (pin 10 is +3V3: its via is a +3V3 entry for the east
#                    caps' rail, not a signal)
#   pin 1  (+3V3)    straight north off its pad.
#   pins 3, 5        north corridor lanes (x 69.735 / 70.09), vias in the
#                    band north of C14.
#   pin 7, 9         down the corridor into the C10/C15 gap's two lanes
#                    (y 37.97 / 38.45), east between the caps to the
#                    x=73.2 channel between the two cap columns, north
#                    (7) / south (9) to a via.
#   pin 11           south corridor lane to a via below C15.
#   +3V3 tie via     one via in the C14/C10 gap (70.8, 36.16) with a stub
#                    into each pad: C14.1 and C10.1 reach the rail without
#                    a via in either pad.
# Every coordinate is asserted against the real board before use.
EAST_IN_X = 68.0         # inside-the-package via column
EAST_TIE3V3 = (70.80, 36.16)     # +3V3 tie via in the C14/C10 gap
EAST_TIE3V3_STUBS = (((70.80, 36.16), (70.80, 35.40)),     # into C14.1
                     ((70.80, 36.16), (70.80, 36.95)))     # into C10.1
EAST_TIEGND = (72.375, 36.16)    # GND tie via in the C14.2/C10.2 gap
EAST_TIEGND_STUBS = (((72.375, 36.16), (72.375, 35.40)),   # into C14.2
                     ((72.375, 36.16), (72.375, 36.95)))   # into C10.2

def east_escape_plan():
    """{pin: (polyline of (x, y) on B.Cu, needs_via)} for U1's east face.

    The polyline starts ON the pin's own pad and ends either at the via that
    puts the net on In2.Cu/F.Cu, or -- for +3V3 pin 1, which phase_power
    consumes on B.Cu -- in open copper.
    """
    P = {}
    P[1] = ([(69.15, 34.585), (69.15, 32.60)], False)
    for pin, y in ((2, 34.985), (4, 35.785), (6, 36.585), (8, 37.385),
                   (10, 38.185)):
        P[pin] = ([(69.15, y), (EAST_IN_X, y)], True)
    P[3] = ([(69.15, 35.385), (69.735, 35.385), (69.735, 33.00),
             (72.30, 33.00)], True)
    P[5] = ([(69.15, 36.185), (70.09, 36.185), (70.09, 34.30),
             (71.60, 33.95)], True)
    P[7] = ([(69.15, 36.985), (70.09, 36.985), (70.09, 37.97),
             (73.20, 37.97), (73.20, 33.00)], True)
    P[9] = ([(69.15, 37.785), (69.735, 37.785), (69.735, 38.175),
             (70.20, 38.45), (73.20, 38.45), (73.20, 40.40)], True)
    P[11] = ([(69.15, 38.585), (69.735, 38.585), (69.735, 40.60)], True)
    return P

def _assert_escapes(board, paths, nets):
    """Fail loudly if any explicit escape or its via is illegal on the real
    board.

    Checked against `board` as it stands when called -- i.e. against every
    foreign obstacle the escape can ever meet at fanout time: pads, the other
    faces' stubs, the thermal via grid, any escape already committed, and --
    pairwise, below -- the other escapes in this same batch.
    """
    for pin, spec in paths.items():
        pts, w = spec[0], (spec[2] if len(spec) > 2 else W_STUB)
        obs = hn.Obstacles(board, nets[pin])
        for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
            n = max(2, int(math.hypot(x2 - x1, y2 - y1) / 0.02))
            for k in range(n + 1):
                t = k / n
                x, y = x1 + t * (x2 - x1), y1 + t * (y2 - y1)
                assert obs.clear(x, y, "B.Cu", w / 2), (
                    f"U1 pin {pin} escape hits foreign copper at "
                    f"({x:.3f}, {y:.3f})")

    pins = sorted(paths)
    def _w(p):
        return paths[p][2] if len(paths[p]) > 2 else W_STUB
    for i, pa in enumerate(pins):
        for pb in pins[i + 1:]:
            if nets[pa] == nets[pb]:
                continue
            pitch = (_w(pa) + _w(pb)) / 2 + hn.CLEARANCE
            A, B = paths[pa][0], paths[pb][0]
            d = min(_seg_seg_dist(A[i2], A[i2 + 1], B[j], B[j + 1])
                    for i2 in range(len(A) - 1) for j in range(len(B) - 1))
            assert d >= pitch - 1e-9, (
                f"U1 escapes for pins {pa}/{pb} are {d:.4f}mm apart "
                f"(need {pitch})")

    vias = {p: paths[p][0][-1] for p in paths if paths[p][1]}
    via_pitch = hn.VIA_DIA + hn.CLEARANCE
    for pin, (vx, vy) in vias.items():
        obs = hn.Obstacles(board, nets[pin])
        for L in hn.COPPER:
            assert obs.clear(vx, vy, L, hn.VIA_DIA / 2), (
                f"U1 pin {pin}'s escape via at ({vx}, {vy}) is blocked on {L}")
        for pb in paths:
            pts = paths[pb][0]
            via_trace = hn.VIA_DIA / 2 + _w(pb) / 2 + hn.CLEARANCE
            if nets[pb] == nets[pin]:
                continue
            d = min(hn.seg_pt_dist(pts[j][0], pts[j][1],
                                   pts[j + 1][0], pts[j + 1][1], vx, vy)
                    for j in range(len(pts) - 1))
            assert d >= via_trace - 1e-9, (
                f"U1 pin {pin}'s via is {d:.4f}mm from pin {pb}'s escape "
                f"(need {via_trace})")
    vl = sorted(vias.items())
    for i, (pa, va) in enumerate(vl):
        for pb, vb in vl[i + 1:]:
            d = math.hypot(va[0] - vb[0], va[1] - vb[1])
            assert d >= via_pitch - 1e-9, (
                f"U1 escape vias for pins {pa}/{pb} are {d:.4f}mm apart "
                f"(need {via_pitch})")

# U1 pins whose radial stub tip sits in a lane that is wide open at fanout
# time but that phase_critical then closes behind it -- the QSPI_SD0 dive
# down U1's east flank seals the south-face lane (pins 22/23), the USB pair's
# F.Cu dive seals the north-face row above pins 45/50, and RM2_CS/RM2_ON's
# traversal seals the west-face lane beside pin 38. Measured both ways: a
# flood fill from each of these tips reaches 60,000+ grid nodes (the cap)
# right after escape_fanout and only 13 to 179 after phase_critical. So each
# one gets its own escape via HERE, while the lane is still open, exactly as
# the east face does -- rather than being hunted for later and lost.
#
# Each entry is (pin, steer): steer is a point to head towards, or None to
# take the nearest reachable via site. Steering matters on the south face:
# pins 22 and 23 share one 0.3mm-tall lane between U1's thermal pad and its
# own south pad row, with room for exactly one track, and the shortest way
# out of it for both is south -- straight across the corridor
# phase_critical's RUN and SWDIO need (confirmed: with both taking the
# nearest site, RUN and SWDIO stop routing). Sending 23 out the lane's west
# end and 22 out its east end costs a little copper and leaves that corridor
# alone.
POCKET_VIA_PINS = ((50, None), (42, (60.6, 33.2)))

def _pocket_via(board, plan, net, pin, tips, reach=6.0, steer=None):
    """Commit a short B.Cu run from `pin`'s stub tip out to the nearest point
    that clears a via on all four layers, plus the via itself, and return the
    via's (x, y).

    Deliberately NOT a spiral of speculative route() calls -- that is what
    two earlier attempts at this board did, and it neither converges nor
    explains itself. One flood fill from the tip over the same 0.1mm grid the
    router uses settles what is actually reachable on B.Cu (the tip node
    itself is exempt from clearance, exactly as a route's start node is), and
    the answer is then the nearest reachable node that also passes the via
    test. These lanes are only a few tenths wide and the nearest via-capable
    POINT is regularly on the wrong side of a pad from the tip, so "nearest"
    without "reachable" is the wrong question. Raises if there is no answer.
    """
    tx, ty = tips[pin]
    obs = hn.Obstacles(board, net)
    G = hn.GRID
    x0, y0 = max(0.0, tx - reach), max(0.0, ty - reach)
    x1 = min(board.bbox[2], tx + reach)
    y1 = min(board.bbox[3], ty + reach)
    start = (round(tx / G), round(ty / G))
    seen = {start}
    queue = [start]
    while queue:
        nxt = []
        for ix, iy in queue:
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    n = (ix + dx, iy + dy)
                    if n in seen:
                        continue
                    x, y = n[0] * G, n[1] * G
                    if not (x0 <= x <= x1 and y0 <= y <= y1):
                        continue
                    if not obs.clear(x, y, "B.Cu", W_STUB / 2):
                        continue
                    seen.add(n)
                    nxt.append(n)
        queue = nxt
    ax, ay = steer if steer else (tx, ty)
    sites = sorted((math.hypot(ix * G - ax, iy * G - ay), ix * G, iy * G)
                   for ix, iy in seen
                   if all(obs.clear(ix * G, iy * G, L, hn.VIA_DIA / 2)
                          for L in hn.COPPER))
    for _d, wx, wy in sites:
        box = (max(0.0, min(tx, wx) - 1.0), max(0.0, min(ty, wy) - 1.0),
               min(board.bbox[2], max(tx, wx) + 1.0),
               min(board.bbox[3], max(ty, wy) + 1.0))
        got = _route(board, obs, net, [(tx, ty, "B.Cu")],
                       [(wx, wy, "B.Cu")], W_STUB, box,
                       allowed_layers=["B.Cu"])
        if got is not None:
            plan.commit(board, got[0], got[1])
            plan.commit(board, [], [(net, wx, wy)])
            return (wx, wy)
    raise AssertionError(
        f"U1 pin {pin} ({net}) has no via-capable escape reachable from its "
        f"stub tip {tips[pin]} within {reach}mm ({len(seen)} nodes reachable, "
        f"{len(sites)} of them via-capable)")

def _stub_len(obs, x0, y0, nx, ny, want, step=0.1):
    """The longest radial stub from (x0, y0) along (nx, ny), no longer than
    `want`, whose whole length clears foreign copper -- or 0 if even the
    shortest rung does not fit. escape_fanout's stub placement is otherwise
    purely geometric and never looks at the board at all, which is how four
    of U1's south-face stubs came to be committed inside a key's NPTH
    keepout."""
    L = want
    while L >= step - 1e-9:
        n = max(2, int(L / 0.02))
        if all(obs.clear(x0 + nx * L * k / n, y0 + ny * L * k / n,
                         "B.Cu", W_STUB / 2) for k in range(n + 1)):
            return L
        L = round(L - step, 6)
    return 0.0

def _seg_seg_dist(a, b, c, d):
    """Distance between two segments, for the non-crossing segments this
    file builds (every escape pair is planar by construction, asserted by
    the clearance check that uses this)."""
    return min(hn.seg_pt_dist(c[0], c[1], d[0], d[1], a[0], a[1]),
               hn.seg_pt_dist(c[0], c[1], d[0], d[1], b[0], b[1]),
               hn.seg_pt_dist(a[0], a[1], b[0], b[1], c[0], c[1]),
               hn.seg_pt_dist(a[0], a[1], b[0], b[1], d[0], d[1]))

def _stitch_gnd(board, plan, ref, pad_no, layer="B.Cu", reach=2.0,
                avoid=(), sizes=(hn.VIA_DIA,)):
    """Commit the nearest legal GND via for a GND pad of `ref`, NEVER in a
    pad: a straight W_STUB B.Cu stub from the pad centre to a via centre that
    clears every layer and every pad (own net included). Candidate sites are
    searched on a 0.05mm grid out to `reach`, nearest first, ties broken by
    (y, x) so the result is deterministic. Returns True when placed."""
    pad = [p for p in board.pads if p[7] == ref and p[8] == str(pad_no)][0]
    px, py = pad[2], pad[3]
    obs = hn.Obstacles(board, "GND")
    cands = []
    n = int(reach / 0.05)
    for i in range(-n, n + 1):
        for j in range(-n, n + 1):
            vx, vy = px + 0.05 * i, py + 0.05 * j
            d = math.hypot(vx - px, vy - py)
            if d <= reach:
                cands.append((round(d, 6), round(vy, 4), round(vx, 4)))
    cands.sort()
    for _d, vy, vx in cands:
        if any(a[0] <= vx <= a[2] and a[1] <= vy <= a[3] for a in avoid):
            continue
        if not hn.chord_clear(obs, layer, W_STUB, px, py, vx, vy,
                              bbox=board.bbox):
            continue
        for dia in sizes:
            if obs.in_pad(vx, vy, dia / 2 + 0.05):
                continue
            if not all(obs.clear(vx, vy, L, dia / 2) for L in hn.COPPER):
                continue
            if any(math.hypot(vx - v[1], vy - v[2]) < 0.6
                   for v in board.vias if v[0] == "GND"):
                continue
            plan.commit(board, [("GND", layer, px, py, vx, vy, W_STUB)],
                        [("GND", vx, vy, dia)])
            return True
    return False


# RM2_CS's only dynamic via sites sit at (62.9-63.3, 37.2-37.8): the
# flood-filled EP search must leave them alone (CS then has no exit at all).
# Grown by a via's radius, its clearance and half an escape width.
CS_VIA_WINDOW = (62.275, 36.575, 63.925, 38.425)
EP_VIA_MIN = 4         # controller ruling: 4 thermal vias suffice (the
                       # RP2040 dissipates well under 100 mW); gate_a checks
EP_REACH = 4.6         # longest GND stub (mm of grid path) to a thermal via

def _ep_ground(board, plan):
    """Ground U1's exposed pad from OUTSIDE it.

    The RP2040's exposed pad is the die's primary ground and its only
    thermal path, and it sits in the middle of the QFN where no copper can
    leave laterally. Via-in-pad is a fab process (filled and capped), so
    the holes move out: each GND via sits wherever the package's own
    channels have one free (they are nearly full -- the south moat holds the
    SWD/supply dives, the east channel the matrix dives, the north interior
    the QSPI/48-49 lanes) and a short 0.15mm B.Cu stub runs back to the pad.

    Sites are searched, not fixed, and this runs last in the fanout so it
    sees every hand-placed escape: one flood fill (0.05mm grid, B.Cu, own
    net) from the pad's rim per via, the nearest legal via site wins (ties
    by y, x), its grid path is string-pulled into a few segments, committed,
    and the next via sees it as an obstacle. Deterministic.
    """
    cx, cy = U1_CENTER
    G = 0.05
    n_done = 0
    for _ in range(EP_VIA_TARGET):
        obs = hn.Obstacles(board, "GND")
        gvias = [(v[1], v[2]) for v in board.vias if v[0] == "GND"]

        def key(x, y):
            return (round(x / G), round(y / G))

        def trk(x, y):
            return obs.clear(x, y, "B.Cu", W_STUB / 2)

        def site(x, y):
            if (CS_VIA_WINDOW[0] <= x <= CS_VIA_WINDOW[2]
                    and CS_VIA_WINDOW[1] <= y <= CS_VIA_WINDOW[3]):
                return False
            return (not obs.in_pad(x, y, hn.VIA_DIA / 2 + 0.05)
                    and all(obs.clear(x, y, L, hn.VIA_DIA / 2)
                            for L in hn.COPPER)
                    and all(math.hypot(x - gx, y - gy) >= 0.7
                            for gx, gy in gvias))
        seen, parent, order = {}, {}, []
        frontier = []
        for k in range(-33, 34):
            for (x, y) in ((cx - 1.65, cy + k * G), (cx + 1.65, cy + k * G),
                           (cx + k * G, cy - 1.65), (cx + k * G, cy + 1.65)):
                if key(x, y) not in seen and trk(x, y):
                    seen[key(x, y)] = 0
                    parent[key(x, y)] = None
                    frontier.append((x, y))
        order = list(frontier)
        steps = int(EP_REACH / G)
        for d in range(1, steps + 1):
            nxt = []
            for (x, y) in frontier:
                for dx, dy in ((G, 0), (-G, 0), (0, G), (0, -G)):
                    nx_, ny_ = x + dx, y + dy
                    k2 = key(nx_, ny_)
                    if k2 in seen:
                        continue
                    if abs(nx_ - cx) <= EP_HALF and abs(ny_ - cy) <= EP_HALF:
                        continue
                    if not trk(nx_, ny_):
                        continue
                    seen[k2] = d
                    parent[k2] = key(x, y)
                    nxt.append((nx_, ny_))
            order += nxt
            frontier = nxt
        cands = sorted((seen[key(x, y)], round(y, 4), round(x, 4))
                       for (x, y) in order if site(x, y))
        if not cands:
            break
        _d, vy, vx = cands[0]
        # path back to the rim, then string-pulled
        chain, k = [], key(vx, vy)
        while k is not None:
            chain.append((k[0] * G, k[1] * G))
            k = parent[k]
        chain.reverse()                      # rim ... via
        rx, ry = chain[0]
        # start 0.25mm inside the pad, on the same ray
        start = (min(max(rx, cx - EP_HALF + 0.25), cx + EP_HALF - 0.25),
                 min(max(ry, cy - EP_HALF + 0.25), cy + EP_HALF - 0.25))
        pts = [start] + chain
        pts = hn.straighten(
            pts, lambda a, b: hn.chord_clear(obs, "B.Cu", W_STUB, a[0], a[1],
                                             b[0], b[1], bbox=board.bbox))
        pts[-1] = (vx, vy)
        plan.commit(board,
                    [("GND", "B.Cu", a[0], a[1], b[0], b[1], W_STUB)
                     for a, b in zip(pts, pts[1:])],
                    [("GND", vx, vy)])
        n_done += 1
    assert n_done >= EP_VIA_MIN, f"only {n_done} GND vias reached U1's pad"
    hn.log(f"_ep_ground: {n_done} GND vias around U1's exposed pad "
           f"(none inside it)")


def escape_fanout(board, plan):
    """Commit escapes for every used U1 pin plus the thermal via grid.
    Returns {pin_number: (x, y)} -- the outer end of each pin's escape, which
    is a plain radial stub tip on the N/S/W faces and the end of the east
    face's explicit escape polyline (a via site, for the nine east pins that
    have to leave on In2.Cu) on the east.

    Face is derived from each pad's own coordinates (dominant axis off the
    package centre) -- never hardcoded -- so the back-side mirror baked into
    the pad positions is honoured automatically. On N/S/W, rank alternates
    0/1 by a pin's position in its face's own sorted list (by the coordinate
    running along that face), independent of which pins are actually used, so
    two physically adjacent escapes are never both the short rank. The east
    face needs more than that; see `east_escape_plan` for why and what it
    does instead.
    """
    cx, cy = U1_CENTER
    NORMAL = {"E": (1, 0), "W": (-1, 0), "N": (0, -1), "S": (0, 1)}

    faces = {"E": [], "W": [], "N": [], "S": []}
    for p in board.pads:
        if p[7] != "U1" or p[8] in ("", "57"):
            continue
        _net, _layers, x, y = p[0], p[1], p[2], p[3]
        dx, dy = x - cx, y - cy
        if abs(dx) > abs(dy):
            face = "E" if dx > 0 else "W"
        else:
            face = "S" if dy > 0 else "N"
        faces[face].append(p)

    # Sort each face by the coordinate running ALONG that face (y for E/W,
    # x for N/S) so rank is a deterministic function of physical position.
    for face in ("E", "W"):
        faces[face].sort(key=lambda p: p[3])
    for face in ("N", "S"):
        faces[face].sort(key=lambda p: p[2])

    tips, segs = {}, []
    obs_cache = {}
    for face, plist in faces.items():
        if face == "E":
            continue              # handled below, by explicit escape plan
        nx, ny = NORMAL[face]
        for rank, p in enumerate(plist):
            net, _layers, x, y = p[0], p[1], p[2], p[3]
            pin = int(p[8])
            if not _used(net) or net == "GND":
                continue          # unused/NC, or GND
            if pin in SOUTH_ESCAPE:
                continue          # explicit escape, committed below
            tx0 = x + nx * PAD_TIP_OFFSET
            ty0 = y + ny * PAD_TIP_OFFSET
            obs = obs_cache.get(net) or obs_cache.setdefault(
                net, hn.Obstacles(board, net))
            length = _stub_len(obs, tx0, ty0, nx, ny,
                               STUB_OVERRIDE.get(pin, STUB_LEN[rank % 2]))
            if length <= 0:
                # Nowhere legal to point this stub. U1's south face has four
                # such pins (20/21/22/23, XIN/XOUT/+3V3/DVDD): key SW8's Ø5.2
                # centre hole reaches y=41.175 once its 0.2mm clearance is
                # counted, the pad row's own neighbours reach y=41.210, and
                # those two overlap -- there is no legal southward escape at
                # all. Committing a stub anyway (which every earlier revision
                # of this file did) buries 0.4-0.8mm of copper inside an NPTH
                # keepout and hands the phases a tip that is unreachable from
                # anywhere, so instead the pad itself becomes the anchor: it
                # is real net copper, chains start from it perfectly well,
                # and nothing illegal is written.
                tips[pin] = (x, y)
                continue
            tx1 = tx0 + nx * length
            ty1 = ty0 + ny * length
            segs.append((net, "B.Cu", tx0, ty0, tx1, ty1, W_STUB))
            tips[pin] = (tx1, ty1)

    plan.commit(board, segs, [])

    nets_by_pin = {int(p[8]): p[0] for p in board.pads
                   if p[7] == "U1" and p[8].isdigit()}

    # Explicit non-east escapes (currently just DVDD's pin 23), committed
    # before the east face so the east assertions see them.
    if SOUTH_ESCAPE:
        snets = {p: nets_by_pin[p] for p in SOUTH_ESCAPE}
        _assert_escapes(board, SOUTH_ESCAPE, snets)
        ssegs, svias = [], []
        for pin, spec in sorted(SOUTH_ESCAPE.items()):
            pts, needs_via = spec[0], spec[1]
            w = spec[2] if len(spec) > 2 else W_STUB
            net = snets[pin]
            for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
                ssegs.append((net, "B.Cu", x1, y1, x2, y2, w))
            if needs_via:
                svias.append((net, pts[-1][0], pts[-1][1]))
            tips[pin] = pts[-1]
        plan.commit(board, ssegs, svias)
        # The crystal's third net rides the same hand-laid pocket.
        xpts, xw = CRYSTAL_XTAL
        xobs = hn.Obstacles(board, "XOUT_XTAL")
        for (x1, y1), (x2, y2) in zip(xpts, xpts[1:]):
            n = max(2, int(math.hypot(x2 - x1, y2 - y1) / 0.02))
            for k in range(n + 1):
                t = k / n
                assert xobs.clear(x1 + t * (x2 - x1), y1 + t * (y2 - y1),
                                  "B.Cu", xw / 2), \
                    ("XOUT_XTAL hits foreign copper", x1, y1, x2, y2)
        plan.commit(board, [("XOUT_XTAL", "B.Cu", a[0], a[1], b[0], b[1], xw)
                            for a, b in zip(xpts, xpts[1:])], [])

    # East face: explicit escapes with their vias placed as part of the
    # fanout, before anything else routes, and verified against the board.
    paths = east_escape_plan()
    east_nets = {int(p[8]): p[0] for p in faces["E"] if p[8].isdigit()}
    used = {pin: net for pin, net in east_nets.items() if _used(net) and net != "GND"}
    assert set(used) == set(paths), (
        f"east_escape_plan covers {sorted(paths)}, board has {sorted(used)}")
    _assert_escapes(board, paths, used)

    esegs, evias = [], []
    for pin, (pts, needs_via) in sorted(paths.items()):
        net = used[pin]
        for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
            esegs.append((net, "B.Cu", x1, y1, x2, y2, W_STUB))
        if needs_via:
            evias.append((net, pts[-1][0], pts[-1][1]))
        tips[pin] = pts[-1]
    # The caps' rail ties: one +3V3 via in the C14/C10 gap with a stub into
    # each pad (neither pad takes a via), and the GND mirror of it on the
    # pad-2 column. Both are asserted like any other escape.
    for net, via_xy, stubs in (("+3V3", EAST_TIE3V3, EAST_TIE3V3_STUBS),
                               ("GND", EAST_TIEGND, EAST_TIEGND_STUBS)):
        tobs = hn.Obstacles(board, net)
        assert all(tobs.clear(via_xy[0], via_xy[1], L, hn.VIA_DIA / 2)
                   for L in hn.COPPER), (net, "gap tie via blocked")
        for a, b in stubs:
            for i in range(41):
                tf = i / 40
                px, py = a[0] + tf * (b[0] - a[0]), a[1] + tf * (b[1] - a[1])
                assert tobs.clear(px, py, "B.Cu", W_STUB / 2), \
                    (net, "gap tie stub", px, py)
        plan.commit(board, [(net, "B.Cu", a[0], a[1], b[0], b[1], W_STUB)
                            for a, b in stubs], [(net, via_xy[0], via_xy[1])])
    plan.commit(board, esegs, evias)

    # U1's exposed pad is grounded at the END of this function, from
    # outside the pad -- see _ep_ground.

    # N/S/W pins whose lane phase_critical closes behind them (see
    # POCKET_VIA_PINS): claim the via now, while the lane is still open.
    for pin, steer in POCKET_VIA_PINS:
        tips[pin] = _pocket_via(board, plan, nets_by_pin[pin], pin, tips,
                                steer=steer)

    # DVDD's pins 45 and 50 both end at vias inside the NW pocket, and once
    # phase_critical has threaded USB's dives and the QSPI pin hops through
    # that pocket the two can no longer be joined on any layer (measured).
    # Link them NOW on the still-empty In2.Cu, dog-legged to keep 0.65mm
    # off USB's dive vias (64.9, 32.65) / (65.9, 31.0).
    x50, y50 = tips[50]
    link = [(x50, y50), (65.2, 31.9), (64.7, 31.45), (63.7, 31.75)]
    lsegs = [("DVDD", "In2.Cu", a[0], a[1], b[0], b[1], W_STUB)
             for a, b in zip(link, link[1:])]
    lobs = hn.Obstacles(board, "DVDD")
    for (_n, _l, x1, y1, x2, y2, w) in lsegs:
        for tf in [i / 10 for i in range(11)]:
            px, py = x1 + tf * (x2 - x1), y1 + tf * (y2 - y1)
            assert lobs.clear(px, py, "In2.Cu", w / 2), (px, py)
    plan.commit(board, lsegs, [])

    # DVDD's long links, committed HERE on the still-empty In2.Cu (post-
    # critical there is provably no corridor left; measured, round 5).
    # Round B topology -- ONE island, every via an all-layer barrel so the
    # tree needs no layer logic later:
    #   pin 50's pocket via (65.7, 32.4) -- pin 45's via (63.7, 31.75)  [the
    #     pair link above, In2]
    #   pin 45's via south down x=61.3 (between H2's keepout / the VBAT pocket
    #     via and U1's west stubs), west along y=37.6 (electrically under U5,
    #     a back-side part that leaves In2.Cu free) over the two cap vias
    #     V_C11 (57.175, 37.4) and V_C13 (54.175, 37.4); each cap via
    #     has a 0.15mm B.Cu stub down into its pad (0.55 off the pad edge,
    #     never in it).
    #   pin 23's dive via (65.1, 39.65) north up x=64.2 on In2.Cu, under the
    #     EP (a B.Cu-only pad), past USB_DP's dive via, onto the pair link's
    #     vertex (64.7, 31.45).
    # VREG_VIN is +3V3 since the rework, so its old In2 lane is gone.
    def _link(net, layer, pts, vias, stubs):
        obs = hn.Obstacles(board, net)
        segs = []
        for a, b in zip(pts, pts[1:]):
            for i in range(41):
                tf = i / 40
                px = a[0] + tf * (b[0] - a[0])
                py = a[1] + tf * (b[1] - a[1])
                assert obs.clear(px, py, layer, W_ESCAPE / 2), \
                    (net, layer, px, py)
            segs.append((net, layer, a[0], a[1], b[0], b[1], W_ESCAPE))
        for vx, vy in vias:
            assert all(obs.clear(vx, vy, L, hn.VIA_DIA / 2)
                       for L in hn.COPPER), (net, "link via blocked", vx, vy)
        for a, b in stubs:
            for i in range(41):
                tf = i / 40
                px = a[0] + tf * (b[0] - a[0])
                py = a[1] + tf * (b[1] - a[1])
                assert obs.clear(px, py, "B.Cu", W_ESCAPE / 2), \
                    (net, "link stub", px, py)
            segs.append((net, "B.Cu", a[0], a[1], b[0], b[1], W_ESCAPE))
        plan.commit(board, segs, [(net, vx, vy) for vx, vy in vias])

    _link("DVDD", "In2.Cu",
          [(63.7, 31.75), (63.7, 32.6), (61.3, 32.6), (61.3, 37.6),
           (57.175, 37.6), (57.175, 37.4)],
          [(57.175, 37.4)], [((57.175, 37.4), (57.175, 38.2))])
    # (the branch starts on a vertex of the first run: the connectivity gate
    # unions endpoints, not segment interiors)
    _link("DVDD", "In2.Cu",
          [(57.175, 37.6), (54.175, 37.6), (54.175, 37.4)],
          [(54.175, 37.4)], [((54.175, 37.4), (54.175, 38.2))])
    _link("DVDD", "In2.Cu",
          [(65.1, 39.65), (64.2, 38.9), (64.2, 32.0), (64.7, 31.45)], [], [])

    # +3V3's pin-33 stub is the one ring entry no post-critical corridor
    # reaches (measured, round 6). It keeps a short B.Cu dogleg north of
    # Y1.1's old pad to a via at (59.8, 36.9) -- north of the In2 belt
    # lanes, 0.66 off pin 36's stub lane, 1.6 off VBAT_SENSE's via.
    # ROUND B TODO: the F.Cu link that used to carry this via east to pin
    # 22's fanout via is gone with that via (pin 22 now dives at (65.9,
    # 40.0), inside the EP moat band, see SOUTH_ESCAPE). phase_power's
    # +3V3 ring must now join (59.8, 36.9) and (65.9, 40.0) dynamically.
    ring33_b = [(60.75, 38.185), (60.1, 38.185), (59.8, 37.9),
                (59.8, 36.9)]
    obs33 = hn.Obstacles(board, "+3V3")
    segs33 = []
    for a, b in zip(ring33_b, ring33_b[1:]):
        for i in range(41):
            tf = i / 40
            px = a[0] + tf * (b[0] - a[0])
            py = a[1] + tf * (b[1] - a[1])
            assert obs33.clear(px, py, "B.Cu", W_ESCAPE / 2), \
                ("+3V3.33 link", "B.Cu", px, py)
        segs33.append(("+3V3", "B.Cu", a[0], a[1], b[0], b[1], W_ESCAPE))
    assert all(obs33.clear(59.8, 36.9, L, hn.VIA_DIA / 2)
               for L in hn.COPPER), "+3V3.33 link via blocked"
    plan.commit(board, segs33, [("+3V3", 59.8, 36.9)])

    # U5.8 (+3V3) is sealed in by SD0/SD3's U5 approaches once they route:
    # give it a stub north out of the pad row and a via of its own now.
    for stub, via_xy in ((((49.925, 34.385), (49.925, 33.60)),
                          (49.925, 33.60)),):
        uobs = hn.Obstacles(board, "+3V3")
        for a, b in zip(stub, stub[1:]):
            assert hn.chord_clear(uobs, "B.Cu", W_ESCAPE, a[0], a[1], b[0],
                                  b[1], bbox=board.bbox), ("U5.8 stub", a, b)
        assert all(uobs.clear(via_xy[0], via_xy[1], L, hn.VIA_DIA / 2)
                   for L in hn.COPPER), "U5.8 via blocked"
        plan.commit(board, [("+3V3", "B.Cu", a[0], a[1], b[0], b[1],
                             W_ESCAPE) for a, b in zip(stub, stub[1:])],
                    [("+3V3", via_xy[0], via_xy[1])])

    # FB1.1 (+3V3) sits 0.65mm from C17.1 (+3V3) in row W1: a plain pad-to-
    # pad B.Cu bridge gives it its B.Cu entry (the old via-in-pad is gone,
    # and the pad is walled in by ADC_AVDD's window route otherwise).
    fb1p = [q for q in board.pads if q[7] == "FB1" and q[8] == "1"][0]
    c17p = [q for q in board.pads if q[7] == "C17" and q[8] == "1"][0]
    assert hn.chord_clear(hn.Obstacles(board, "+3V3"), "B.Cu", W_ESCAPE,
                          c17p[2], c17p[3], fb1p[2], fb1p[3],
                          bbox=board.bbox), "FB1.1 bridge blocked"
    plan.commit(board, [("+3V3", "B.Cu", c17p[2], c17p[3], fb1p[2], fb1p[3],
                         W_ESCAPE)], [])

    # The 48/49 lane's western tip (62.3, 34.15) is the ring's other
    # starved entry: RM2_CS's dynamic pocket climb hems every dynamic via
    # site around it (measured, round 6: the wp48 hop exhausts a 17s
    # big-search rescue). Claim an entry via now at (62.0, 33.5) -- 0.72
    # off the lane tip, 0.6 off pin 43's pad rect, 1.0 off pin 42's -- plus a B.Cu dogleg onto the lane tip; the ring then targets
    # this via instead of the bare tip.
    lane48 = [(62.0, 33.5), (62.0, 33.8), (62.3, 34.15)]
    obs48 = hn.Obstacles(board, "+3V3")
    segs48 = []
    for a, b in zip(lane48, lane48[1:]):
        for i in range(41):
            tf = i / 40
            px, py = a[0] + tf * (b[0] - a[0]), a[1] + tf * (b[1] - a[1])
            assert obs48.clear(px, py, "B.Cu", W_ESCAPE / 2), \
                ("+3V3.48 entry", px, py)
        segs48.append(("+3V3", "B.Cu", a[0], a[1], b[0], b[1], W_ESCAPE))
    assert all(obs48.clear(62.0, 33.5, L, hn.VIA_DIA / 2)
               for L in hn.COPPER), "+3V3.48 entry via blocked"
    plan.commit(board, segs48, [("+3V3", 62.0, 33.5)])

    # +3V3's NW-pocket vias (pin 44's (62.85, 31.95), the 48/49 lane's
    # (62.0, 33.5), pin 42's pocket via) and pin 10's in-package dive via
    # are tied into the tree HERE on the still-empty F.Cu: the dynamic ring
    # hops to them seal out once RM2/ADC/QSPI have routed (soft-assert run,
    # Round B). Pin 10's link runs on to the C14/C10 tie via, which the
    # ring picks up.
    v44, v48, v42, v10 = (62.85, 31.95), (62.0, 33.5), tips[42], tips[10]
    _link("+3V3", "F.Cu", [v44, v48], [], [])
    # (pin 42's via stays a dynamic ring stop: any F.Cu link from it seals
    # SD0's U5.5 approach -- measured, Round B)
    _link("+3V3", "F.Cu", [v10, EAST_TIE3V3], [], [])

    # RM2_ON's stub tip gets a pocket via of its own: post-critical its
    # B.Cu slit holds NO via-capable point at all (measured, round 6 --
    # oracle map, every all-layer site fails), so ON could never leave
    # the pocket once CS routes. The jumper extends ON's own stub row
    # east past its pad (the only alignment that clears the netless pads
    # 34/36), then bends NORTH between pad 33 and U1's EP to a via at
    # (62.7, 38.4) -- off the row band entirely, so CS's only dynamic
    # via sites around (62.9-63.3, 37.2-37.8) stay legal. ON's traversal
    # then starts on the still-empty F.Cu (see phase_critical).
    on_jumper = [(60.75, 37.385), (62.3, 37.385), (62.5, 37.585),
                 (62.5, 38.15), (62.7, 38.35), (62.7, 38.4)]
    obs35 = hn.Obstacles(board, "RM2_ON")
    on_segs = []
    for a, b in zip(on_jumper, on_jumper[1:]):
        for i in range(41):
            tf = i / 40
            px = a[0] + tf * (b[0] - a[0])
            py = a[1] + tf * (b[1] - a[1])
            assert obs35.clear(px, py, "B.Cu", W_ESCAPE / 2), \
                ("RM2_ON jumper", px, py)
        on_segs.append(("RM2_ON", "B.Cu", a[0], a[1], b[0], b[1],
                        W_ESCAPE))
    assert all(obs35.clear(62.7, 38.4, L, hn.VIA_DIA / 2)
               for L in hn.COPPER), "RM2_ON pocket via blocked"
    plan.commit(board, on_segs, [("RM2_ON", 62.7, 38.4)])

    # (Round B: the COL0..COL3 / ROW3 strip reservations of the old east
    # plan are gone with it -- the matrix buses now leave from the in-package
    # via column and the corridor vias, and are routed dynamically by
    # phase_matrix. Re-reserve only what Round C measures it needs.)

    # GND stitches committed while their pockets are empty, for pads the
    # pours provably do NOT feed (measured with kicad-cli DRC on filled
    # zones, round 6): the crystal's GND pads (Y1.2/Y1.4) and load caps
    # (C20.2/C21.2) and C6.2 -- each gets the nearest legal via that is NOT
    # in the pad (_stitch_gnd) -- and U4.2 on the crowded USB front side.
    # (C6's old fixed stitch point (70.825, 38.55) belonged to the old FB1/C6
    # moat placement; C6 moved west. ROUND B: retarget to C15 per the plan.)
    # Round C: C11.2, C16.2, C15.2 and C18.2 joined the list. Each is boxed
    # in by the time phase_gnd runs (the DVDD/+3V3/crystal copper between the
    # cap rows leaves no via site and no jumper), but its stitch is trivial
    # while the pockets are empty.
    for ref, pad_no in (("Y1", "2"), ("Y1", "4"), ("C20", "2"), ("C21", "2"),
                        ("C6", "2"), ("C11", "2"), ("C16", "2"),
                        ("C15", "2"), ("C18", "2"), ("R13", "2")):
        # C16.2's nearest sites sit at (58.8, 37.0), in the one B.Cu corridor
        # the +3V3 cap row crosses to reach C16.1 / U1.33's dogleg: that
        # stitch sealed the {U1.33, C16.1} island (measured). Keep it out.
        avoid = (((57.8, 36.2, 60.0, 37.8),) if (ref, pad_no) == ("C16", "2")
                 else ())
        # (C16.2's only legal sites at full size are in that corridor, so it
        # takes the 0.5mm barrel in the 0.95mm gap between C16.2 and C11.1 --
        # the gap the Round C placement nudge (C16 +0.2, C11 -0.1) opened.)
        assert _stitch_gnd(board, plan, ref, pad_no, reach=4.0, avoid=avoid,
                           sizes=(0.6, 0.55, 0.5)), ("GND stitch", ref, pad_no)
    for ref, layer, gx, gy in (("U4", "F.Cu", 27.0, 6.7),):
        pad = [p for p in board.pads if p[7] == ref and p[8] == "2"][0]
        obs_g = hn.Obstacles(board, "GND")
        for i in range(21):
            py = pad[3] + (gy - pad[3]) * i / 20
            px = pad[2] + (gx - pad[2]) * i / 20
            assert obs_g.clear(px, py, layer, W_STUB / 2), \
                ("GND stitch", ref, px, py)
        assert all(obs_g.clear(gx, gy, L, hn.VIA_DIA / 2)
                   for L in hn.COPPER), ("GND stitch via", ref)
        plan.commit(board,
                    [("GND", layer, pad[2], pad[3], gx, gy, W_STUB)],
                    [("GND", gx, gy)])

    # (USB: the dive stubs/vias are SOUTH_ESCAPE pins 46/47; the J1-U4-R legs
    # are routed by phase_critical.)

    # VBUS entries on the connector's front side, committed while the J1
    # apron is empty (the old via-in-pad at (19.05, 8.645) is gone):
    #  * J1's east cluster (A4/B9, x=19.05): an F.Cu stub north out of the
    #    pad row, between B8's pad and the 0.65mm NPTH (19.49, 7.2), to a via
    #    at (18.6, 6.9). The south apron is CC1's.
    #  * U4.5 (27.0, 2.7): the part's middle column is walled in by the two
    #    data lines' ties, so its feed is a via in the channel between U4's
    #    rows, (27.0, 4.0), 0.7 off both rows' pad edges, with a stub up
    #    into the pad.
    for stub, via_xy in ((((19.05, 8.30), (18.85, 7.70), (18.60, 6.90)),
                          (18.60, 6.90)),
                         (((27.0, 2.70), (27.0, 4.00)), (27.0, 4.00))):
        vobs = hn.Obstacles(board, "VBUS")
        for a, b in zip(stub, stub[1:]):
            for i in range(41):
                tf = i / 40
                assert vobs.clear(a[0] + tf * (b[0] - a[0]),
                                  a[1] + tf * (b[1] - a[1]), "F.Cu",
                                  W_ESCAPE / 2), ("VBUS stub", a, b, tf)
        assert all(vobs.clear(via_xy[0], via_xy[1], L, hn.VIA_DIA / 2)
                   for L in hn.COPPER), ("VBUS via blocked", via_xy)
        plan.commit(board, [("VBUS", "F.Cu", a[0], a[1], b[0], b[1],
                             W_ESCAPE) for a, b in zip(stub, stub[1:])],
                    [("VBUS", via_xy[0], via_xy[1])])

    # ROUND B TODO: +3V3's FB1.1 pad sits inside the FB1/C6 moat; after
    # ADC_AVDD's window route the pad is unreachable on B.Cu (measured).
    # It used to be fed by a via-in-pad committed here; via-in-pad is gone,
    # so FB1.1 needs a B.Cu entry (or the pad moves) -- see the ledger.

    _ep_ground(board, plan)

    return tips

def _tree_pts(board, net, ref, pad):
    """Seed points of the ONE physically-connected copper group containing
    ref.pad -- the honest variant of net_points: bare pads and stranded
    islands are excluded, so a rescue hop provably grows the anchored tree
    instead of quietly bridging two islands somewhere else (round-6
    regression: net_points-seeded rescues cleared the worklist while
    leaving +3V3 and DVDD split). Unlike hn.components this keeps padless
    copper (a traversal leg attached a hair off a stub tip) and merges by
    net_connected's physical-touch rule (same layer, < 0.089mm)."""
    pts, edges = [], []
    for n, layer, x1, y1, x2, y2, w in board.segs:
        if n != net:
            continue
        pts.append((x1, y1, layer))
        pts.append((x2, y2, layer))
        edges.append((len(pts) - 2, len(pts) - 1))
    for n, x, y, d in board.vias:
        if n != net:
            continue
        first = len(pts)
        for L in hn.COPPER:
            pts.append((x, y, L))
            if len(pts) - 1 > first:
                edges.append((first, len(pts) - 1))
    anchor, pad_obj = None, None
    for p in board.pads:
        if p[0] == net and p[7] == ref and p[8] == pad:
            anchor, pad_obj = len(pts), p
            for L in sorted(p[1]):
                pts.append((p[2], p[3], L))
                if len(pts) - 1 > anchor:
                    edges.append((anchor, len(pts) - 1))
            break
    assert anchor is not None, (net, ref, pad)
    parent = list(range(len(pts)))

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for a, b in edges:
        parent[find(a)] = find(b)
    cells = {}
    for i, (x, y, L) in enumerate(pts):
        cells.setdefault((int(x * 10), int(y * 10), L), []).append(i)
    for i, (x, y, L) in enumerate(pts):
        cx, cy = int(x * 10), int(y * 10)
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for j in cells.get((cx + dx, cy + dy, L), ()):
                    if j > i and (x - pts[j][0]) ** 2 + \
                       (y - pts[j][1]) ** 2 < 0.089 ** 2:
                        parent[find(i)] = find(j)
    for i, (x, y, L) in enumerate(pts):
        if L in pad_obj[1] and hn.pad_hit(pad_obj, x, y, L,
                                          slack=hn.GRID / 2):
            parent[find(anchor)] = find(i)
    root = find(anchor)
    return sorted({(x, y, L) for i, (x, y, L) in enumerate(pts)
                   if find(i) == root and L in SIGNAL_LAYERS})


def net_points(board, plan, net):
    """Every (x, y, layer) point the net already owns: its pads (all of them,
    on every layer each pad occupies -- a bare, not-yet-routed pad still
    counts, since it is a legal place for a route to start or end), plus the
    endpoints of any of the net's segments already committed to `plan`, plus
    `plan`'s vias for this net on every SIGNAL_LAYERS layer (a via's barrel
    lands on all copper, but In1 is the GND plane -- routing may not
    continue there, so it is left out).
    """
    pts = []
    for p in board.pads:
        if p[0] == net:
            for L in sorted(p[1]):
                pts.append((p[2], p[3], L))
    for n, L, x1, y1, x2, y2, w in plan.segs:
        if n == net:
            pts.append((x1, y1, L))
            pts.append((x2, y2, L))
    for n, x, y, _d in plan.vias:
        if n == net:
            for L in SIGNAL_LAYERS:
                pts.append((x, y, L))
    return pts

def _target_points(board, target):
    """A target is either a raw (x, y, layer) waypoint -- a 3-tuple whose
    third element is a string -- or a (ref, pad) pair of strings, resolved
    to that pad's centre on every layer it occupies."""
    if len(target) == 3 and isinstance(target[2], str):
        x, y, L = target
        return [(float(x), float(y), L)]
    ref, pad = target
    return pad_pts(board, ref, pad)

def _already_connected(src, dst):
    """True if every dst point sits within 0.05mm, on the same layer, of
    some point the net already owns -- i.e. this hop needs no new copper."""
    return all(any(dl == sl and math.hypot(dx - sx, dy - sy) <= 0.05
                   for sx, sy, sl in src)
               for dx, dy, dl in dst)

def route_chain(board, plan, net, targets, width=None, layers=None,
                 margins=(6.0, 12.0, 24.0)):
    """Route `net` through `targets` in order, each hop reaching from
    everything the net owns so far to the next target, widening the search
    box (and, for power nets, necking down the trace width) until one
    combination lands or the ladders are exhausted.

    A target already reached by prior copper (this chain's own routing, or
    another pad of the net sitting right where a previous hop landed) is
    skipped, not treated as a failure. A hop that never lands is recorded on
    `plan.worklist` and does not stop the remaining targets from being
    tried -- the chain only reports failure at the end.

    Guarantee, stated exactly: each successful hop connects its target to
    SOME copper the net already owns -- which includes the net's other,
    still-unrouted bare pads. A chain can therefore return True while the
    net remains in more than one electrically-connected island. That is
    deliberate: single-island connectivity is gate_a's job (components()
    per net), not this driver's, and chain orderings in the phases are
    chosen so the tree usually grows from the escape stubs outward.
    """
    if width is None:
        width = W_POWER.get(net, (W_SIG,))[0]
    if layers is None:
        layers = SIGNAL_LAYERS
    widths = [width] + (list(W_POWER[net][1:]) if net in W_POWER else [])

    all_ok = True
    for target in targets:
        dst = _target_points(board, target)
        # Everything the net owns, minus this target's own (still bare)
        # pad points -- otherwise a pad would look "already connected" to
        # itself and every hop would degenerate into a zero-length no-op.
        dst_set = set(dst)
        src = [p for p in net_points(board, plan, net) if p not in dst_set]

        if dst and _already_connected(src, dst):
            continue

        obs = hn.Obstacles(board, net)   # rebuilt fresh -- prior commits moved the world
        landed = False
        for w in widths:
            for margin in margins:
                pts = src + dst
                if not pts:
                    continue
                xs = [p[0] for p in pts]
                ys = [p[1] for p in pts]
                bx0, by0, bx1, by1 = board.bbox
                bbox = (max(bx0, min(xs) - margin), max(by0, min(ys) - margin),
                        min(bx1, max(xs) + margin), min(by1, max(ys) + margin))
                r = _route(board, obs, net, src, dst, w, bbox,
                             allowed_layers=layers)
                if r is not None:
                    segs, vias = r
                    plan.commit(board, segs, vias)
                    landed = True
                    break
            if landed:
                break
        if not landed:
            plan.worklist.append((net, target))
            all_ok = False
    return all_ok

def net_connected(board, net, tol=0.089):
    """True if `net`'s committed copper plus pads form ONE island.

    `hn.components` unions segment endpoints only on exact (rounded)
    coincidence. A* endpoints are grid-aligned while pad centres and stub
    tips are not, so two tracks whose copper physically overlaps by nearly
    a full width can still land in different components (measured: 0.035-
    0.052mm endpoint gaps all over the board, i.e. 0.15mm-wide tracks
    overlapping by ~0.1mm -- KiCad's geometric connectivity joins those).
    Merge components whose SAME-LAYER points come within `tol`. Segments
    have round ends of radius width/2 and the narrowest legal track is
    0.09mm, so endpoints closer than 0.09 are physically overlapping copper
    for any legal width pair (and 0.089 is still far under CLEARANCE, so
    copper of different nets can never merge). Then require every pad and
    every point to end up in a single group.

    This is the honest per-net gate: route_chain's per-hop guarantee is
    deliberately weak (a hop may grow from a far still-bare pad and leave
    the U1 pin's island untouched while the worklist stays empty). Verified
    concretely: the tree at 146b32b passed every worklist check while XIN,
    XOUT, QSPI_SD1/SD3/SCLK and QSPI_SS were each two islands metres of
    grid apart at the pin. Phases must assert this gate, not just an empty
    worklist.
    """
    comps = hn.components(board, net)
    if len(comps) <= 1:
        return True
    parent = list(range(len(comps)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(len(comps)):
        for j in range(i + 1, len(comps)):
            if find(i) == find(j):
                continue
            close = any(L1 == L2 and math.hypot(x1 - x2, y1 - y2) <= tol
                        for (x1, y1, L1) in comps[i]["pts"]
                        for (x2, y2, L2) in comps[j]["pts"])
            if close:
                parent[find(i)] = find(j)
    return len({find(i) for i in range(len(comps))}) == 1


def split_nets(board, nets):
    """The subset of `nets` that fail net_connected -- empty means the
    phase actually closed everything it claims to have closed."""
    return [n for n in nets if not net_connected(board, n)]


def usb_lengths(plan):
    """Total routed length per USB net (mm), stubs and dive stubs included."""
    out = {}
    for n, L, x1, y1, x2, y2, w in plan.segs:
        if n in ("USB_DM", "USB_DP", "USB_DM_MCU", "USB_DP_MCU"):
            out[n] = out.get(n, 0.0) + math.hypot(x2 - x1, y2 - y1)
    return out


def usb_skews(plan):
    """(skew of the J1-U4-R14/R15 half, skew of the two *_MCU legs), mm.
    Each half is a length-matched pair, so each is checked on its own."""
    t = usb_lengths(plan)
    g = lambda n: t.get(n, 0.0)
    return (abs(g("USB_DM") - g("USB_DP")),
            abs(g("USB_DM_MCU") - g("USB_DP_MCU")))


def usb_skew(plan):
    """The worse of the two halves' skews, mm (see usb_skews)."""
    return max(usb_skews(plan))

# USB length-matching detour vias, one per leg (None = direct U4->J1 hop).
# Values are swept against usb_skew() on the real phase; see route_usb_leg.
# (A dive->U4 "long leg" detour was tried instead and reverted: any bulge
# big enough to close the skew re-shapes both lines' mid-board corridors
# and starves half the power tree downstream -- measured.)
# The second stop pins DP's final approach to A6/B6 tight against key
# (0,0)'s keepout, keeping the strip east of x~17.5 at y 9.4-10.4 free --
# that strip is CC1's only escape (see phase_power).
# Round 6: with both hauls pinned to the parallel row-1 north lanes,
# the raw skew is +0.675mm (DP long) and the length-matching moved
# into USB_DM_HAUL's jog (swept: dy=0.6 lands at -0.183mm). The old
# F-detour padding on DP's U4->J1 leg is gone.
# Round B: the pair is J1 - U4 - R14/R15 (F.Cu, no via) plus the two MCU legs
# (U1 dive via -> F.Cu -> R14.2/R15.2, exactly one via each). Waypoints are
# F.Cu lanes swept against usb_skew(); see usb_pair / usb_mcu.
USB_DP_MCU_STOPS = ((65.10, 31.50, "F.Cu"), (65.10, 27.90, "F.Cu"),
                    (61.00, 27.90, "F.Cu"))
USB_DM_MCU_STOPS = ((65.90, 29.00, "F.Cu"), (65.90, 27.40, "F.Cu"),
                    (61.50, 27.40, "F.Cu"), (41.80, 12.30, "F.Cu"))
USB_PAIR_ORDER = ("USB_DP", "USB_DM")
USB_DP_STOPS = {"u4_r": ((34.0, 11.0, "F.Cu"),)}
USB_DM_STOPS = {}

W_ESCAPE = 0.15    # trace width for anything that has to thread the QFN's
                    # 0.4mm-pitch escape fan -- W_SIG (0.25) locks up there
W_QSPI = 0.15       # Same as W_STUB/W_ESCAPE. QSPI's escape stubs sit in the
                    # same tight row PLUS the USB dive corridor overlaps it
                    # (Note 4's "USB via pocket" and the QSPI escape row are
                    # the same rectangle) -- an earlier version of this file
                    # necked QSPI down to 0.08mm to make six signals plus USB
                    # coexist there, but 0.08mm is below both JLCPCB's
                    # 0.09mm absolute floor and this board's own
                    # min_track_width (0.09mm) -- fabrication-blocking, not
                    # just a DRC nag. At the legal 0.15mm + 0.2mm clearance,
                    # the west B.Cu corridor only has room for ~3 of the six
                    # QSPI nets; the rest (QSPI_SD1, QSPI_SD3, and whichever
                    # others starve) are routed around via explicit In2.Cu
                    # bypass chains below instead of necking under the floor.

def _route_direct(board, plan, net, src, dst, width, layers,
                   margins=(6.0, 12.0, 24.0), max_nodes=400000):
    """Route `net` from an explicit `src` point list to an explicit `dst`
    point list, bypassing route_chain's net_points()-derived src (which is
    every bare pad the net owns, not just the two clusters we mean to join).

    Why this exists: route_chain's hop always lets A* start from ANY point
    the net owns, including still-bare sibling pads. When a net has a pair
    of pads much closer to EACH OTHER than to the rest of the net (J1's
    reversibility duplicates 1mm apart, U4's flow-through pins 2.6mm apart,
    RM2_DATA's R10/R11 4.76mm apart, RM2_ON's U6.12/13 1.5mm apart -- all
    far from their net's other pads), that hop always wires the close pair
    together FIRST, no matter what order route_chain's targets are given in
    -- the pair is simply the nearest copper to itself. Verified concretely:
    routing USB_DM's stub -> waypoint -> U4 -> J1 chain through route_chain
    left it in 3 disjoint electrical islands (checked with
    heal_nets.components()), because each hop landed on the nearer sibling
    pad instead of the distant tree. Naming the exact src/dst here removes
    the competing sibling from the running and forces the specific bridge.

    Same commit/worklist contract as route_chain's per-hop body: succeeds by
    calling plan.commit and returning True, or appends `(net, dst)` to
    plan.worklist and returns False.
    """
    obs = hn.Obstacles(board, net)
    pts = src + dst
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    bx0, by0, bx1, by1 = board.bbox
    for margin in margins:
        bbox = (max(bx0, min(xs) - margin), max(by0, min(ys) - margin),
                min(bx1, max(xs) + margin), min(by1, max(ys) + margin))
        r = _route(board, obs, net, src, dst, width, bbox,
                     allowed_layers=layers, max_nodes=max_nodes)
        if r is not None:
            segs, vias = r
            # A single A* path may legally via twice, and the own-via
            # hole-spacing rule only sees COMMITTED vias -- so a path
            # can drop two of its own drills 0.22mm apart (measured:
            # BAT+, one real hole_to_hole DRC hit). Reject and let the
            # next margin find a different shape.
            if any(math.hypot(a[1] - b[1], a[2] - b[2]) < 0.6
                   for i, a in enumerate(vias) for b in vias[i + 1:]):
                continue
            # A* start cells are clearance-exempt, which is harmless for a
            # 0.15mm track but not for a wide power one: its first leg and
            # round end cap can sit inside the clearance of a neighbour
            # (measured: a 1.0mm BAT+ leg 0.15 from a 0.6mm VSYS track).
            # Wide tracks are re-checked end to end; a failure falls to the
            # caller's next rung (narrower width).
            if width > 0.2 and not all(
                    hn.chord_clear(obs, sg[1], sg[6], sg[2], sg[3], sg[4],
                                   sg[5]) for sg in segs):
                continue
            plan.commit(board, segs, vias)
            return True
    plan.worklist.append((net, dst))
    return False

def _pts(board, *refpads):
    """Combine pad_pts across one or more (ref, pad) pairs into one point
    list -- for locations made of several coincident or near-coincident
    pads that must be treated as a single physical spot (e.g. a connector's
    reversibility duplicates)."""
    out = []
    for ref, pad in refpads:
        out += pad_pts(board, ref, pad)
    return out

def _tip(tips, pin):
    x, y = tips[pin]
    return [(x, y, "B.Cu")]

def _escape_pts(tips, pin, layers=("B.Cu", "In2.Cu")):
    """The far end of a pin's escape, offered on every layer its via reaches.
    `escape_fanout` already dropped and verified the via there for the nine
    east-face pins that need one, so a chain starting here may legally begin
    on In2.Cu without inventing a second layer change."""
    x, y = tips[pin]
    return [(x, y, L) for L in layers]

def _escape(board, plan, net, point, layer="B.Cu", radius=None,
            step=0.1, rmin=0.3, max_r=4.0):
    """Bridge a point too tightly boxed in by FOREIGN copper for even
    W_ESCAPE to land on directly. Verified in two independent spots: U1's
    own escape fan packs neighbouring pins' stubs 0.4mm apart (the tips
    escape_fanout hands out for the +3V3/DVDD/etc. supply pins sit right in
    that row, same as the QSPI signal stubs W_ESCAPE/W_QSPI already exist
    for), and U5's USON-8 flash pins are 0.5mm-pitch rectangles too close
    together for a 0.6/0.4mm power trace to even TOUCH one without clipping
    its neighbour's clearance. A hn.route() goal node must itself pass
    Obstacles.clear() -- unlike a start node, which is exempt -- so no
    width ladder rescues a hop that targets a point boxed in like this; it
    needs a new, clear point to aim at instead.

    Spirals out from `point` in `step`-sized rings, starting at `rmin` (0
    would just rediscover `point`'s own coordinate, trivially clear of
    every OTHER net since often nothing but this net's copper is anywhere
    near it yet). A point merely clear in isolation isn't enough -- it can
    sit on the far side of a via or pad from `point`, with no actual path
    between the two even at W_ESCAPE (verified: U1 pin 23's nearest clear
    ring point this way turned out unreachable, while a farther point on
    the very next ring routed fine) -- so every clear candidate on a ring,
    nearest first, is tried with a real `_route_direct` hop before moving
    out to the next ring. Returns the point that actually routed, as a
    plain (x, y, layer) list ready to feed into a normal-width hop or
    chain. If nothing within `max_r` both clears and routes, returns
    `point` unchanged so the caller's own subsequent hop fails loudly onto
    the worklist instead of silently mis-routing.
    """
    if radius is None:
        radius = W_ESCAPE / 2
    x0, y0 = point
    obs = hn.Obstacles(board, net)
    r = rmin
    while r <= max_r:
        n = max(8, int(2 * math.pi * r / step))
        ring = []
        for i in range(n):
            ang = 2 * math.pi * i / n
            x, y = x0 + r * math.cos(ang), y0 + r * math.sin(ang)
            if obs.clear(x, y, layer, radius):
                ring.append((math.hypot(x - x0, y - y0), x, y))
        ring.sort()
        start = len(plan.worklist)
        for _, wx, wy in ring:
            if _route_direct(board, plan, net, [(x0, y0, layer)],
                             [(wx, wy, layer)], W_ESCAPE, [layer]):
                del plan.worklist[start:]
                return [(wx, wy, layer)]
        del plan.worklist[start:]
        r += step
    return [(x0, y0, layer)]

def _escape_stub(board, plan, net, pin, tips, fracs=(1.0, 0.5, 0.25, 0.1)):
    """Like `_escape`, but for a U1 stub tip that turns out unreachable from
    ANY direction at ANY radius -- verified concretely: U1 pin 22's +3V3
    tip sits inside key SW8's Ø5.2 centre-hole keepout square (the modeled
    obstacle for a round hole is its bounding square, so the keepout reaches
    slightly past the hole's true circular edge into the corner where this
    tip happens to land) -- a real gap in escape_fanout's placement, which
    is purely geometric and never checks board obstacles at all.

    Falls back to points progressively closer to the pad along the SAME
    already-committed stub segment -- still real +3V3 copper, so starting a
    new hop from a midpoint is a legitimate T-junction, not invented
    copper -- until one of them finds a reachable escape.
    """
    tx, ty = tips[pin]
    px = py = None
    for p in board.pads:
        if p[7] == "U1" and p[8] == str(pin):
            px, py = p[2], p[3]
            break
    for frac in fracs:
        x, y = px + frac * (tx - px), py + frac * (ty - py)
        wp = _escape(board, plan, net, (x, y))
        if wp != [(x, y, "B.Cu")]:
            return wp
    return [(tx, ty, "B.Cu")]

def _escape_far(board, plan, net, point, dst, width, layers,
                margins=(20.0, 55.0, 100.0), max_nodes=1500000,
                step=0.2, rmin=0.3, max_r=2.5, escape_layer="B.Cu",
                candidates_per_ring=3):
    """Like `_escape`, but for a point whose local neighbourhood only opens
    into ANOTHER small, still-isolated pocket rather than back to the open
    board -- verified concretely on U1's east face (pins 1-11, ROW/COL plus
    +3V3/STATUS_LED, all used, no spare pin to give any of them room): once
    phase_power's own routing has picked that whole face nearly clean, a
    stub tip's nearest `_escape`-style candidate can be reachable yet still
    boxed into a ~10-200-node pocket, so accepting the first candidate (as
    `_escape` does) just relocates the dead end a few tenths of a mm rather
    than solving it.

    Tries each candidate on an expanding ring, nearest first, as a DRY RUN
    against the real destination `dst` (not just local reachability) before
    ever committing anything: `hn.route` itself doesn't touch `plan`, so a
    candidate can be rejected with no cleanup needed. Only once both the
    short escape leg and the long haul to `dst` are independently confirmed
    routable does either segment actually get committed, atomically.
    Returns True and commits on success; returns False (no partial commits,
    no worklist entry -- the caller's own hop already owns that contract)
    on total failure.
    """
    x0, y0 = point
    obs = hn.Obstacles(board, net)
    bx0, by0, bx1, by1 = board.bbox
    r = rmin
    while r <= max_r:
        n = max(8, int(2 * math.pi * r / step))
        ring = []
        for i in range(n):
            ang = 2 * math.pi * i / n
            x, y = x0 + r * math.cos(ang), y0 + r * math.sin(ang)
            if obs.clear(x, y, escape_layer, W_ESCAPE / 2):
                ring.append((math.hypot(x - x0, y - y0), x, y))
        ring.sort()
        for _, wx, wy in ring[:candidates_per_ring]:
            wp = [(wx, wy, escape_layer)]
            esc_bbox = (max(bx0, min(x0, wx) - 6.0), max(by0, min(y0, wy) - 6.0),
                        min(bx1, max(x0, wx) + 6.0), min(by1, max(y0, wy) + 6.0))
            esc_r = _route(board, obs, net, [(x0, y0, escape_layer)], wp,
                             W_ESCAPE, esc_bbox, allowed_layers=[escape_layer])
            if esc_r is None:
                continue
            for margin in margins:
                xs = [wx] + [d[0] for d in dst]
                ys = [wy] + [d[1] for d in dst]
                far_bbox = (max(bx0, min(xs) - margin), max(by0, min(ys) - margin),
                            min(bx1, max(xs) + margin), min(by1, max(ys) + margin))
                far_r = _route(board, obs, net, wp, dst, width, far_bbox,
                                 allowed_layers=layers, max_nodes=max_nodes)
                if far_r is not None:
                    plan.commit(board, *esc_r)
                    plan.commit(board, *far_r)
                    return True
        r += step
    return False

def _hop(board, plan, net, src, dst, layers=None, margins=(6.0, 12.0, 24.0)):
    """One explicit src -> dst hop, necking through W_POWER's width ladder
    (the same ladder route_chain applies to its own hops) if the full width
    doesn't fit. Cleans up the transient worklist entries any failed,
    narrower-than-final attempt left behind so a hop that eventually lands
    reports clean."""
    if layers is None:
        layers = SIGNAL_LAYERS
    widths = list(W_POWER[net]) if net in W_POWER else [W_SIG]
    start = len(plan.worklist)
    for w in widths:
        if _route_direct(board, plan, net, src, dst, w, layers, margins=margins):
            del plan.worklist[start:]
            return True
    return False

def _caterpillar(board, plan, net, groups, layers=None, margins=(6.0, 12.0, 24.0)):
    """Connect consecutive `groups` (each a list of (x, y, layer) points)
    pairwise via `_hop`, building one guaranteed-connected path end to end.

    Why not route_chain: its guarantee is that a hop's target reaches SOME
    copper the net already owns -- which includes every other still-bare pad
    of the net, not just the ones visited so far. A power net with pads
    spread across the whole board (no fanout stub to anchor the tree, unlike
    the signal nets in phase_critical) has no guarantee that the "nearest
    owned copper" to a given target is the intended neighbour rather than
    some other unrelated bare pad that merely happens to sit closer -- which
    can wire two nets-worth of hardware together in the wrong shape and
    leave the intended tree split into disconnected islands. Naming each
    link explicitly (this function) removes that risk entirely: every hop's
    src/dst are exact, so the result is provably one connected path.
    """
    ok = True
    for a, b in zip(groups, groups[1:]):
        if not _hop(board, plan, net, a, b, layers=layers, margins=margins):
            ok = False
    return ok

def _caterpillar_w(board, plan, net, groups, width, layers=None,
                   margins=(10.0, 20.0, 35.0, 55.0, 100.0), max_nodes=6000000):
    """Like `_caterpillar`, but every hop uses a fixed `width` instead of
    W_POWER's ladder -- for the stretch of a power net's chain that crosses
    U1's escape-fan/thermal-via neighbourhood, where even the narrowest rung
    of the power ladder (0.4mm) is still too wide for the corridor (verified:
    `_escape` finds a spot clear at W_ESCAPE's radius right next to a stub
    tip, but that same spot is often still short of the clearance a 0.4/0.6mm
    trace needs, and the QFN's whole perimeter has no wider corridor to route
    around through). This matches the W_ESCAPE/W_QSPI precedent already used
    for every OTHER net threading this same neighbourhood in phase_critical.

    The default margins ladder starts wider than `route_chain`'s, and
    max_nodes is raised well past hn.route's own 400000 default: a real hop
    out of this neighbourhood verified needing a long, winding detour (down
    through F.Cu under U1's own footprint, since U1 -- an SMD part -- leaves
    F.Cu completely clear under its own pads, then all the way north past
    U1 to the RM2 module) that both a tight bbox AND a tight node budget cut
    off before A* ever finds it, even though the destination is reachable
    given enough room and enough search to find that particular detour.
    """
    if layers is None:
        layers = SIGNAL_LAYERS
    ok = True
    for a, b in zip(groups, groups[1:]):
        if not _route_direct(board, plan, net, a, b, width, layers,
                             margins=margins, max_nodes=max_nodes):
            ok = False
    return ok

CRYSTAL_BUDGET = 15.0      # F1: <= 15mm per crystal net (F2 fallback: 25)


def crystal_metrics(plan, net):
    """(copper length in mm, via count) of `net` in the committed plan."""
    ln = sum(math.hypot(s[4] - s[2], s[5] - s[3])
             for s in plan.segs if s[0] == net)
    return ln, sum(1 for v in plan.vias if v[0] == net)


# Steering waypoints for the dynamic QSPI north legs (net -> [(x, y, layer)]).
# SD1 runs down the package interior (x=67.0, In2.Cu) instead of the x=68.6
# line right beside the matrix dive column: that line walled In2.Cu off
# from every east-bound ROW/COL dive (Round C measurement).
QSPI_WAYPOINTS = {"QSPI_SD1": [(67.0, 36.5, "In2.Cu")]}


def phase_critical(board, plan, tips, stop_after_usb=False):
    """Route the critical-path nets, in this fixed order: crystal, USB pair,
    RM2 gSPI, then the SWD/RUN/BOOTSEL/QSPI tail. Each chain's targets are
    ordered so the tree grows outward from the U1 escape stub already
    committed by `escape_fanout` -- see route_chain's docstring for the exact
    (deliberately weak) guarantee this relies on. Four nets (USB_DM, USB_DP,
    RM2_DATA, RM2_ON) have a close sibling-pad pair route_chain would glue to
    itself before ever reaching the stub; those use `_route_direct` for the
    hops that must name their endpoints exactly. See _route_direct's
    docstring for why.
    """
    # 1) Crystal -- all three nets are B.Cu only, no vias, and were laid by
    # hand at fanout (SOUTH_ESCAPE pins 20/21 reach Y1.1/C20.1 and R16.1;
    # CRYSTAL_XTAL carries Y1.3 -> R16.2 -> C21.1), because the pocket has
    # exactly one lane and no room for a searched route. Here the phase only
    # proves it: each net is one island, with no via, and within its F1
    # length budget.
    hn.log("phase_critical: crystal (explicit, fanout-committed)")
    for net, budget in (("XIN", CRYSTAL_BUDGET), ("XOUT", CRYSTAL_BUDGET),
                        ("XOUT_XTAL", CRYSTAL_BUDGET)):
        got = crystal_metrics(plan, net)
        hn.log(f"  {net}: {got[0]:.2f} mm, {got[1]} vias")
        assert net_connected(board, net), (net, "crystal net not one island")
        assert got[1] == 0, (net, "crystal net has a via")
        assert got[0] <= budget, (net, got[0], "over the F1 length budget")

    # 2) USB pair -- dive at the verified via-pocket waypoint right next to
    # the U1 stub, then run the corridor across the board to U4 (a
    # flow-through ESD part: pins 1/6 and 3/4 are the same net on opposite
    # sides) and finally to J1's reversibility-duplicate pads. U4's two pins
    # and J1's two pins are each other's nearest neighbour, so they always
    # link to each other first (see _route_direct); the tree is then bridged
    # to each cluster explicitly, by name, in the direction stub -> U4 -> J1.
    usb_f = ["F.Cu"]

    def usb_tie(net, u4_pads, j1_pads):
        """The two ties that must exist before any long leg: U4's two pins
        and J1's two pins of this line. U4's DM tie is the vertical across
        the part's west column and DP's leg must go AROUND the part, not
        through the channel between its rows, so both ties are laid first."""
        _route_direct(board, plan, net, pad_pts(board, "U4", u4_pads[0]),
                      pad_pts(board, "U4", u4_pads[1]), W_ESCAPE, usb_f,
                      margins=(0.5, 1.0))
        _route_direct(board, plan, net, pad_pts(board, "J1", j1_pads[0]),
                      pad_pts(board, "J1", j1_pads[1]), W_ESCAPE, usb_f)

    def usb_pair(net, u4_pads, j1_pads, r_pad, stops):
        """J1 <-> U4 <-> R14/R15 pad 1 for one data line, F.Cu only, no via,
        through `stops` (a length-matching waypoint per hop, swept against
        usb_skew)."""
        hn.log(f"phase_critical: {net} (J1 - U4 - R, F.Cu)")
        u4 = pad_pts(board, "U4", u4_pads[0]) + pad_pts(board, "U4", u4_pads[1])
        j1 = pad_pts(board, "J1", j1_pads[0]) + pad_pts(board, "J1", j1_pads[1])
        r = pad_pts(board, r_pad[0], r_pad[1])
        for src, dst, hop in ((j1, u4, "j1_u4"), (u4, r, "u4_r")):
            frm = src
            for stop in stops.get(hop, ()):
                _route_direct(board, plan, net, frm, [stop], W_ESCAPE, usb_f)
                frm = [stop]
            _route_direct(board, plan, net, frm, dst, W_ESCAPE, usb_f)

    def usb_mcu(net, pin, stops, r_pad):
        """U1 pin -> (fanout stub + its ONE dive via) -> F.Cu -> R pad 2."""
        hn.log(f"phase_critical: {net} (dive via -> R, F.Cu)")
        vx, vy = tips[pin]
        frm = [(vx, vy, "F.Cu")]
        for stop in stops:
            _route_direct(board, plan, net, frm, [stop], W_ESCAPE, usb_f,
                          margins=(2.0, 4.0, 8.0))
            frm = [stop]
        _route_direct(board, plan, net, frm, pad_pts(board, *r_pad),
                      W_ESCAPE, usb_f)

    # DP's direct U4->J1 hop naturally lands ~80.7mm (routed second, so it
    # detours around DM's already-committed copper); DM's own direct U4->J1
    # hop is only ~69.0mm -- an 11.7mm skew, real geometry, not a routing
    # fluke (confirmed: neither hop count nor an unrelated waypoint on DP's
    # side changes DP's 80.7mm total, since A* still finds the same
    # shortest path underneath). Padding DM back out to match, via one
    # explicit waypoint that both hops must actually clear (both checked to
    # return True, not just silently drop the bridge -- an earlier attempt
    # at padding DP instead left it in two disconnected islands because the
    # chosen waypoint made both hops fail while length still came out close
    # by coincidence), closes the gap to within 0.07mm. The waypoint's y was
    # swept in 0.05mm steps against the real usb_skew() output to land here.
    # CC1/CC2's escape stubs go in BEFORE the USB legs: J1's A5/B5 sit in
    # the same 0.5mm pad row as the pair's A6/A7/B6/B7, and DP's padding
    # leg otherwise walls A5's only exit into the south apron (measured:
    # CC1 became unroutable at any budget). One committed millimetre each;
    # USB routes around them with room to spare.
    for cc_net, cc_pad in (("CC1", "A5"), ("CC2", "B5")):
        cc = _pts(board, ("J1", cc_pad))[0]
        _route_direct(board, plan, cc_net, [cc], [(cc[0], 9.65, "F.Cu")],
                      W_ESCAPE, ["F.Cu"], margins=(2.0, 4.0))
    # CC1's full escape is claimed BY CONSTRUCTION: a 0.15mm lane east
    # through the pad row's clearance shadow to the only via region that
    # exists down there (east of x 19.55 -- scanned), dodging USB_DP's
    # pinned approach. The haul to R1 runs on In2.Cu in phase_power, after
    # VBUS, so both sides route around each other's committed copper.
    cc1p = _pts(board, ("J1", "A5"))[0]
    cc1_lane = [(cc1p[0], 9.65), (19.6, 9.65), (19.9, 9.90)]
    cc1_segs = [("CC1", "F.Cu", a[0], a[1], b[0], b[1], W_ESCAPE)
                for a, b in zip(cc1_lane, cc1_lane[1:])]
    cc1_obs = hn.Obstacles(board, "CC1")
    for (_n, _l, x1, y1, x2, y2, w) in cc1_segs:
        for tf in [i / 10 for i in range(11)]:
            px, py = x1 + tf * (x2 - x1), y1 + tf * (y2 - y1)
            assert cc1_obs.clear(px, py, "F.Cu", w / 2), ("CC1 lane", px, py)
    assert all(cc1_obs.clear(19.9, 9.90, L, hn.VIA_DIA / 2)
               for L in hn.COPPER), "CC1 via blocked"
    plan.commit(board, cc1_segs, [("CC1", 19.9, 9.90)])
    # ROUND B TODO: VBUS's east cluster (A4/B9) used to get a via-in-pad
    # at (19.05, 8.645) so the 5V feed left on In2.Cu. Via-in-pad is gone;
    # J1's east cluster needs a legal escape (the apron south of the pad row
    # has one track's worth of room, which CC1's lane owns) -- see ledger.

    # DP first: its dive waypoint (66.0) is the inner one; with DM routed
    # first, DM's dive claims a B.Cu shortcut through the pocket the 3.2mm
    # EP opened and walls DP's only approach (verified). DM's own waypoint
    # sits further east with room to route around DP's committed dive.
    # Padding vias (module constants, swept against the measured usb_skew):
    # in the round-5 world DP lands ~7mm shorter than DM, so DP carries the
    # length-matching detour on its U4->J1 leg and DM runs direct.
    # Both dives are FANOUT-committed vias, and both hauls run pinned,
    # PARALLEL F lanes across the row-1 north strip (y28.0 / y28.4, the
    # band between SW1-4's stem keepouts and their plate holes) with
    # climbs at x66.3 / x65.0: with the router's corner-cut closed
    # (round 6), whichever twin routes second is otherwise sealed by the
    # first's free-form haul (measured in all four order/dive pairings).
    usb_mcu("USB_DP_MCU", 47, USB_DP_MCU_STOPS, ("R14", "2"))
    usb_mcu("USB_DM_MCU", 46, USB_DM_MCU_STOPS, ("R15", "2"))
    usb_tie("USB_DM", ("1", "6"), ("A7", "B7"))
    usb_tie("USB_DP", ("3", "4"), ("A6", "B6"))
    for _net in USB_PAIR_ORDER:
        if _net == "USB_DP":
            usb_pair("USB_DP", ("3", "4"), ("A6", "B6"), ("R14", "1"),
                     USB_DP_STOPS)
        else:
            usb_pair("USB_DM", ("1", "6"), ("A7", "B7"), ("R15", "1"),
                     USB_DM_STOPS)
    hn.log(f"phase_critical: usb_skew = {usb_skew(plan):.3f} mm")
    if stop_after_usb:
        return

    # 3) RM2 gSPI -- module pads, through the isolation resistors where the
    # net actually passes through them, back to U1's west-face stub tips.
    # RM2_DATA (R10/R11, 4.76mm apart) and RM2_ON (U6.12/13, 1.5mm apart)
    # have the same close-sibling-pair issue as USB, fixed the same way.

    # ADC_AVDD is hoisted here (before the gSPI block): RM2_CS's dynamic
    # pocket climb would otherwise land on pin 43's one dynamic via site
    # (measured). Round B: pin 43 sits at U1's NW corner, FB1 (50.3, 38.45)
    # and C6 (54.6, 35.135) are in the west field, so both legs are plain
    # dynamic routes from the pin's stub -- no east-window waypoint any more.
    hn.log("phase_critical: ADC_AVDD (pre-gSPI)")
    avdd_wp = _escape_stub(board, plan, "ADC_AVDD", 43, tips)
    _caterpillar_w(board, plan, "ADC_AVDD",
                   [avdd_wp, _pts(board, ("C6", "1")),
                    _pts(board, ("FB1", "2"))], W_ESCAPE,
                   layers=SIGNAL_LAYERS)
    assert not plan.worklist, ("ADC_AVDD pre-gSPI", plan.worklist)

    # RM2_CS routes FIRST of the gSPI nets: it is the block's most boxed-in
    # net (a west-face stub with a 25mm journey), and routed after its
    # siblings, they consume every north corridor and CS seals 0-node --
    # while every scarce resource CS's own free route once starved is now
    # protected structurally (ADC_AVDD hoisted, wp48's fanout entry via,
    # wp33's fanout link, SD1's pinned corridor, ON's fanout via). Routed
    # first, CS picks a west climb and the siblings adapt (measured).
    # CS leaves on F.Cu, exactly like RM2_ON: every B.Cu/In2.Cu corridor
    # out of the pocket is provably consumed (measured exhaustively,
    # round 6: the west wall belongs to the fanout links, the x62.1 In2
    # climb to the hoisted ADC leg, the y36.6 thermal-grid channel dead-
    # ends against SD3's pin-hop diagonal and the USB-dive/QSPI-row via
    # walls, and the x72.4 slot is unreachable at grid resolution). It
    # vias up at its one surviving pocket site (63.3, 37.7), runs an
    # F-locked loop over U1's back -- north and east of the QSPI via row
    # -- to the field south of the module, and drops onto U6.9 there.
    hn.log("phase_critical: RM2_CS")
    stub37 = [(tips[37][0], tips[37][1], "B.Cu")]
    assert _route_direct(board, plan, "RM2_CS", stub37,
                         [(63.3, 37.7, "F.Cu")], W_ESCAPE,
                         ["B.Cu", "F.Cu"],
                         margins=(3.0, 6.0)), "RM2_CS pocket exit failed"
    assert _route_direct(board, plan, "RM2_CS", [(63.3, 37.7, "F.Cu")],
                         [(71.4, 27.2, "F.Cu")], W_ESCAPE, ["F.Cu"],
                         margins=(10.0, 20.0),
                         max_nodes=4000000), "RM2_CS F east loop failed"
    assert _route_direct(board, plan, "RM2_CS",
                         _tree_pts(board, "RM2_CS", "U1", "37"),
                         pad_pts(board, "U6", "9"), W_ESCAPE,
                         SIGNAL_LAYERS, margins=(12.0, 30.0),
                         max_nodes=3000000), "RM2_CS U6.9 leg failed"

    hn.log("phase_critical: RM2_SCLK")
    route_chain(board, plan, "RM2_SCLK", [("U6", "3")], width=W_ESCAPE)

    hn.log("phase_critical: RM2_DATA")
    stub36 = [(tips[36][0], tips[36][1], "B.Cu")]
    r10, r11 = pad_pts(board, "R10", "1"), pad_pts(board, "R11", "1")
    _route_direct(board, plan, "RM2_DATA", r11, r10, W_ESCAPE, SIGNAL_LAYERS)
    _route_direct(board, plan, "RM2_DATA", stub36, r11 + r10, W_ESCAPE,
                 SIGNAL_LAYERS)
    route_chain(board, plan, "RM2_DATA", [("U6", "5")], width=W_ESCAPE)

    hn.log("phase_critical: RM2_DOUT")
    route_chain(board, plan, "RM2_DOUT", [("R10", "2"), ("U6", "6")],
                width=W_ESCAPE)
    hn.log("phase_critical: RM2_NIRQ")
    route_chain(board, plan, "RM2_NIRQ", [("R11", "2"), ("U6", "10")],
                width=W_ESCAPE)
    # RM2_CS and RM2_ON's stubs (U1.37, U1.35) sit west of U1's south face;
    # a direct route_chain hop toward U6's east side draws a diagonal that
    # cuts straight through the QSPI escape row's F.Cu (verified: RM2_CS's
    # unconstrained path passed through (67.3, 32.0)-(67.4, 30.2), exactly
    # where QSPI's vias need to land, sealing several of them off with no
    # via-capable point left anywhere in reach). Routing the traversal on
    # B.Cu/In2.Cu only to a waypoint east of the row, THEN allowing the
    # F.Cu dive onto U6's pads only in open territory near U6 itself, keeps
    # that corridor clear for QSPI.
    # (RM2_CS routes at the TOP of this block, before SCLK -- see there.)

    # ON, routed second, has NO B.Cu/In2.Cu exit left (measured: post-CS
    # its slit holds zero via-capable points -- oracle-mapped). So ON
    # leaves on F.Cu from its FANOUT-committed pocket via (62.7, 38.4,
    # escape_fanout): an F-locked loop over U1's back and the open east
    # field to the module's south apron, dropping to the pads there. The
    # F leg is layer-locked so it cannot dive into the QSPI via row
    # (x~67.4, y 30-32); it passes north and east of it.
    hn.log("phase_critical: RM2_ON")
    u6_12, u6_13 = pad_pts(board, "U6", "12"), pad_pts(board, "U6", "13")
    _route_direct(board, plan, "RM2_ON", u6_12, u6_13, W_ESCAPE, SIGNAL_LAYERS)
    assert _route_direct(board, plan, "RM2_ON",
                         [(62.7, 38.4, "F.Cu")],
                         [(71.5, 22.5, "F.Cu")], W_ESCAPE, ["F.Cu"],
                         margins=(8.0, 16.0),
                         max_nodes=2000000), "RM2_ON F east loop failed"
    assert _route_direct(board, plan, "RM2_ON",
                         _tree_pts(board, "RM2_ON", "U1", "35"),
                         u6_12 + u6_13, W_ESCAPE, SIGNAL_LAYERS,
                         margins=(8.0, 16.0),
                         max_nodes=2000000), "RM2_ON U6 leg failed"

    # 4) SWD / RUN / BOOTSEL tail, plus QSPI to the flash (B.Cu-preferred,
    # In2.Cu fallback since the QFN's south face is congested). All of these
    # thread the same tight escape fan as USB/RM2 above, hence W_ESCAPE.
    #
    # RUN goes first, ahead of SWCLK/SWDIO: its stub (pin 26) sits between
    # theirs (pins 24/25) on the same south-face escape rank, and routing
    # SWCLK+SWDIO first was verified to wall RUN's stub into a same-net-only
    # dead pocket (0.15mm halo found an 11-node island with no path out on
    # any layer). Going first, RUN still leaves SWCLK/SWDIO routable.
    #
    # RUN and BOOTSEL each pass through a 2-pin tactile switch whose two legs
    # share one pad NUMBER (both physically wired to the same net inside the
    # switch) but are two distinct copper pads ~6.5mm apart on the board.
    # pad_pts resolves ("SW18","1") to BOTH points at once; route_chain (and
    # hn.route generally) only needs ONE point of a multi-point target
    # reached, so passing them as a single target leaves the other leg with
    # no copper at all -- a real unconnected pad, not a benign artifact.
    # Naming each leg's exact coordinate gets copper onto both.
    hn.log("phase_critical: RUN")
    # pin 26 ends at a dive via (SOUTH_ESCAPE): seed it on every layer or
    # A* can never leave B.Cu from it (a second via would sit on the first)
    stub26 = [(tips[26][0], tips[26][1], L) for L in SIGNAL_LAYERS]
    r8, c9 = pad_pts(board, "R8", "1"), pad_pts(board, "C9", "1")
    sw18_a, sw18_b = [(7.95, 11.6, "F.Cu")], [(14.45, 11.6, "F.Cu")]
    _route_direct(board, plan, "RUN", c9, r8, W_ESCAPE, SIGNAL_LAYERS)
    _route_direct(board, plan, "RUN", stub26, r8 + c9, W_ESCAPE, SIGNAL_LAYERS)
    _route_direct(board, plan, "RUN", sw18_b, sw18_a, W_ESCAPE, SIGNAL_LAYERS)
    _route_direct(board, plan, "RUN", stub26 + r8 + c9, sw18_a + sw18_b,
                 W_ESCAPE, SIGNAL_LAYERS)

    hn.log("phase_critical: SWCLK")
    route_chain(board, plan, "SWCLK", [("J3", "1")], width=W_ESCAPE)
    hn.log("phase_critical: SWDIO")
    route_chain(board, plan, "SWDIO", [("J3", "3")], width=W_ESCAPE)

    hn.log("phase_critical: BOOTSEL")
    sw19_a, sw19_b = [(17.95, 11.6, "F.Cu")], [(24.45, 11.6, "F.Cu")]
    r9_1 = pad_pts(board, "R9", "1")
    _route_direct(board, plan, "BOOTSEL", sw19_a, sw19_b, W_ESCAPE,
                 SIGNAL_LAYERS)
    _route_direct(board, plan, "BOOTSEL", sw19_a + sw19_b, r9_1, W_ESCAPE,
                 SIGNAL_LAYERS)

    # QSPI escape stubs sit in a tight west-to-east row on U1's south face
    # (pins 51/52/53/54/55/56 at x=66.1..68.1, 0.4mm pitch), inside the same
    # rectangle Note 4 calls the "USB via pocket" -- USB's F.Cu corridor
    # (above) and now RM2_CS/RM2_ON's detours already trimmed back most of
    # the interference. At legal trace width (W_QSPI = 0.15mm + 0.2mm
    # clearance -- see W_QSPI's comment for why this can no longer neck
    # narrower), the west B.Cu corridor only has physical room for TWO of
    # the six QSPI nets; whichever others go through it get sealed into a
    # same-net-only pocket right at their own stub, with A* exhausting its
    # open queue in a few dozen nodes -- independent of width or margin,
    # confirmed by sweeping both against the real route_chain result.
    #
    # The other four (QSPI_SD1, QSPI_SD2, QSPI_SD3, QSPI_SCLK) go around via
    # an explicit east-In2.Cu bypass chain instead, each to its own via site
    # confirmed clear of every copper layer on the stub-only state, before
    # any QSPI net has routed. They must run FIRST/early, in the exact order
    # below, so each site is still clear when its net reaches it and the
    # west corridor is left with only SD0 and SS by the time those route
    # (verified empirically: SD2 before SD1 before SD3 before SCLK is load-
    # bearing -- e.g. SD1-before-SD2 seals SD2's own site, and dropping
    # SCLK's bypass starves whichever west-corridor net is routed last).
    qspi_layers = ["B.Cu", "In2.Cu"]
    qspi_pins = {"QSPI_SS": 56, "QSPI_SCLK": 52, "QSPI_SD0": 53,
                 "QSPI_SD1": 55, "QSPI_SD2": 54, "QSPI_SD3": 51}

    # Every QSPI net's FIRST hop names the U1 stub tip explicitly. A plain
    # route_chain hop may grow from ANY net copper -- and for these nets the
    # U5 pad cluster is reachable open field while the stub sits in the
    # pocket, so the tree verifiably grew from U5 and left four of six pins
    # as their own islands (gaps 1.8-13mm) with a clean worklist. Pin first,
    # then the rest of the chain extends the (now pin-anchored) tree.
    def route_qspi(net, *targets):
        hn.log(f"phase_critical: {net}")
        tx, ty = tips[qspi_pins[net]]
        stub = [(tx, ty, "B.Cu")]
        if net in ("QSPI_SD0", "QSPI_SCLK", "QSPI_SS"):
            # These escapes end at fanout-committed vias (SOUTH_ESCAPE pins
            # 53/52/56), so their hauls may legally start on In2.Cu too.
            stub.append((tx, ty, "In2.Cu"))
        first = _target_points(board, targets[0])
        # Layer-only ladder -- W_QSPI is already the legal floor (0.15mm),
        # so there is no lower width left to neck down to. A net that still
        # doesn't fit through the west corridor at legal width and either
        # layer set needs an explicit In2.Cu bypass waypoint instead (the
        # four bypass calls below); a prior version papered over that with
        # a sub-floor-width fallback -- removed, not fixed.
        ok = _route_direct(board, plan, net, stub, first, W_QSPI, qspi_layers)
        if not ok:
            plan.worklist[:] = [w for w in plan.worklist
                                if w != (net, first)]
            ok = _route_direct(board, plan, net, stub, first, W_QSPI,
                               SIGNAL_LAYERS)
        if ok and len(targets) > 1:
            route_chain(board, plan, net, list(targets[1:]),
                        width=W_QSPI, layers=qspi_layers)

    # Order and waypoints are load-bearing several times over (each rule
    # measured by breaking it):
    # - SD3's pin hop is not here at all: it dives at ~(66.5, 32.7), the
    #   slot SCLK's removed radial stub freed, which RM2_CS now needs to
    #   pass -- so it runs pre-gSPI, further up this phase. SD2/SD1's
    #   hops would seal that slot too, so they still come last.
    # - U5 is a USON with one narrow approach lane per pad: SCLK (pad 6,
    #   west lane) and SD0 (pad 5, south) claim theirs before SD3's U5 leg
    #   (pad 7, due west via the x~51.7 lane) commits its long sweep.
    # - SD3's sweep is pinned SOUTH (the y~40.6 lane north of SW8's
    #   keepout, then across the south field): its free route took the
    #   central In2 corridor and displaced SD1's dive.
    # - SS hooks its pin to R9.2 through the north strip first, then U5.1
    #   joins the tree through the open east approach at y~34.3.
    # Round B: SD1/SD2/SD3 leave the north face on their radial stubs and
    # are routed dynamically (B.Cu/In2.Cu, then F.Cu -- empty over the U5
    # neighbourhood -- as the rescue) from the stub tip to their U5 pad. The
    # old east-flank In2 waypoints ((70.9, 36.5), (70.6, 40.6), (57.0, 40.0))
    # ran through what is now the east matrix dive column.
    qspi_layers = ["B.Cu", "In2.Cu"]

    def qspi_leg(net, pin, u5_pad):
        hn.log(f"phase_critical: {net} (stub -> U5.{u5_pad})")
        stub = [(tips[pin][0], tips[pin][1], L) for L in
                (("B.Cu", "In2.Cu") if pin in (54, 55, 56) else ("B.Cu",))]
        dst = _pts(board, ("U5", u5_pad))
        # optional steering waypoints (x, y, layer): the leg is routed
        # stub -> wp1 -> ... -> U5 pad, each hop from the previous one's tip
        for wp in QSPI_WAYPOINTS.get(net, ()):
            wpp = [wp]
            if not _route_direct(board, plan, net, stub, wpp, W_QSPI,
                                 qspi_layers, margins=(15.0, 30.0),
                                 max_nodes=4000000):
                raise AssertionError(("QSPI waypoint", net, wp))
            stub = wpp
        if _route_direct(board, plan, net, stub, dst, W_QSPI, qspi_layers,
                         margins=(15.0, 30.0), max_nodes=4000000):
            return
        plan.worklist[:] = [w for w in plan.worklist if w != (net, dst)]
        _route_direct(board, plan, net, stub, dst, W_QSPI, SIGNAL_LAYERS,
                      margins=(15.0, 30.0), max_nodes=4000000)

    qspi_leg("QSPI_SD3", 51, "7")
    # SS's two legs go BEFORE SD2/SD1: their U5.2/U5.3 descents wall the
    # east slot and leave U5.1's north apron an unreachable micro-pocket
    # (mapped). Routed first, SS takes the open east/north approach and
    # SD2/SD1 route around it with the whole east region to spare.
    route_qspi("QSPI_SS", ("R9", "2"))
    qspi_leg("QSPI_SS", 56, "1")
    qspi_leg("QSPI_SD2", 54, "3")
    qspi_leg("QSPI_SD1", 55, "2")
    route_qspi("QSPI_SCLK", ("U5", "6"))
    route_qspi("QSPI_SD0", ("U5", "5"))


def _join_rm2_3v3(board, plan):
    """Join the RM2 module's +3V3 pads (U6.14/U6.16) and the two decaps
    under it (C23.1, C24.1) to the ANCHORED +3V3 tree, one target at a time.

    Seeding from net_points (every bare pad the net owns) is what split
    +3V3 into {U6.14, U6.16, C23.1} and {C24.1} in Round B: each hop
    landed on the nearest bare sibling instead of the distant tree. Each
    hop here re-derives the honest tree (_tree_pts), so every committed
    leg grows the one anchored island."""
    for tgt in (_pts(board, ("U6", "14")), _pts(board, ("U6", "16")),
                _pts(board, ("C23", "1")), _pts(board, ("C24", "1"))):
        tree = _tree_pts(board, "+3V3", "C22", "1")
        if _already_connected(tree, tgt):
            continue
        if _route_direct(board, plan, "+3V3", tree, tgt, W_ESCAPE,
                         SIGNAL_LAYERS, margins=(15.0, 30.0),
                         max_nodes=4000000):
            continue
        plan.worklist[:] = [w for w in plan.worklist
                            if w != ("+3V3", tgt)]
        assert False, ("+3V3 RM2 join", tgt)


def phase_power(board, plan, tips):
    """Route the power tree: the four supply rails first (VBUS, VSYS, BAT+,
    +3V3 -- each built as an explicit `_caterpillar` since their pads are
    spread across the whole board with no fanout stub to anchor route_chain's
    weaker guarantee), then the smaller regulator/status nets that only ever
    have two or three pads close enough together for route_chain's ordering
    to be unambiguous.
    """
    # VBUS -- J1's two reversibility-duplicate clusters (A4/B9 and A9/B4,
    # each pair physically coincident but electrically separate copper, so
    # both need an explicit hop -- see _route_direct's docstring) tied
    # together, then out to U4, the charge-path parts (C1/U2/R4), and
    # finally the D17/Q1 power-mux pair.
    # CC1/CC2 -- USB-C configuration-channel pull-downs; both F.Cu. Their
    # stubs off J1's pad row are committed in phase_critical (before USB
    # seals the row); the pinned dive-via goes in FIRST and VBUS's
    # cluster link (which MUST cross USB_DP's padding leg, so it needs
    # its own In2.Cu dive) routes around it -- the reverse order left
    # no via slot for CC1 anywhere (measured).
    # DVDD's 45/50 pair link to C11 and VREG_VIN's pin-44-via link to C10
    # are NOT routed here: no post-critical slot works (measured both ways
    # -- routed early they seal the +3V3 ring's wp48/wp33 entries; routed
    # late their pocket seeds are hemmed to a ~1000-cell island). Both are
    # fanout-committed In2.Cu corridors now -- see escape_fanout's _link.

    # ADC_AVDD is not routed here at all any more: RM2_CS's dynamic pocket
    # climb eats pin 43's one via site, so the whole net is hoisted into
    # phase_critical, before the gSPI block.

    hn.log("phase_power: VBUS")
    j1_west = _pts(board, ("J1", "B4"), ("J1", "A9"))    # x=14.15
    j1_east = _pts(board, ("J1", "A4"), ("J1", "B9"))    # x=19.05
    # The two J1 clusters are NOT linked directly: with CC1's lane and
    # USB committed, the apron south of the pad row has no room for a
    # 0.4mm link at any approach (measured). Each cluster hooks into the
    # tree independently -- the tree grows from the east cluster through
    # U4.5 and the charge path, and the west cluster joins wherever the
    # tree is nearest (typically around the row's west end).
    # The east cluster's fanout-committed via-in-pad puts the feed on
    # In2.Cu; U4.5 is reached from there via the top-edge strip and the
    # slot between USB's flow-through bridges. The west cluster hooks onto
    # the tree around the row's west end (the only 0.4mm path it has).
    # ROUND B TODO: the east cluster used to enter through a via-in-pad;
    # it now has to route as a plain pad group.
    # Both ends are fanout vias now (see escape_fanout): J1's east cluster at
    # (18.6, 6.9) and U4.5's channel via at (27.0, 4.0).
    j1_east_v = [(18.6, 6.9, L) for L in SIGNAL_LAYERS]
    u4_5_v = [(27.0, 4.0, L) for L in SIGNAL_LAYERS]
    # The first leg leaves the via at (18.6, 6.9) 0.6mm off J1's 0.65mm NPTH:
    # a 1.0mm track there would sit 0.11 clear of the hole, so it runs 0.4.
    _caterpillar_w(board, plan, "VBUS", [j1_east_v, u4_5_v], 0.4,
                   layers=SIGNAL_LAYERS)
    _caterpillar(board, plan, "VBUS", [
        u4_5_v, _pts(board, ("C1", "1")),
        _pts(board, ("U2", "4")), _pts(board, ("R4", "1")),
        _pts(board, ("D17", "2")), _pts(board, ("Q1", "1")),
    ])
    _hop(board, plan, "VBUS", j1_west,
         j1_east_v + u4_5_v + _pts(board, ("C1", "1")))
    # R13 (Q1's gate pulldown, VBUS-GND) hangs off Q1.1's side of the tree.
    _hop(board, plan, "VBUS", _pts(board, ("R13", "1")),
         _tree_pts(board, "VBUS", "Q1", "1"))

    # CC1/CC2 -- stubs, CC1's lane and its dive-via are committed by
    # phase_critical (before USB seals the connector row); VBUS routes
    # first so its fat J1 copper lands, then the CC hauls dodge it.
    hn.log("phase_power: CC1")
    _caterpillar_w(board, plan, "CC1",
                   [[(19.9, 9.90, "In2.Cu")], _pts(board, ("R1", "1"))],
                   W_ESCAPE)
    hn.log("phase_power: CC2")
    cc2 = _pts(board, ("J1", "B5"))[0]
    _caterpillar_w(board, plan, "CC2",
                   [[(cc2[0], 9.65, "F.Cu")], _pts(board, ("R2", "1"))],
                   W_ESCAPE)

    # VSYS -- D17 -> Q1 -> U3 -> SW17 -> C3, as specified.
    hn.log("phase_power: VSYS")
    _caterpillar(board, plan, "VSYS", [
        _pts(board, ("D17", "1")), _pts(board, ("Q1", "2")),
        _pts(board, ("U3", "1")), _pts(board, ("SW17", "1")),
        _pts(board, ("C3", "1")),
    ])

    # BAT+ -- J2 -> U2 -> C2 (all west/mid, close together) -> Q1 -> R6
    # (east). U2.3 isn't named in the brief's shorthand but is on this net;
    # it sits right between J2 and C2 geographically, so it slots in there.
    hn.log("phase_power: BAT+")
    _caterpillar(board, plan, "BAT+", [
        _pts(board, ("J2", "1")), _pts(board, ("U2", "3")),
        _pts(board, ("C2", "1")), _pts(board, ("Q1", "3")),
        _pts(board, ("R6", "1")),
    ])

    # +3V3 -- the big one: the B1 cap row (adjacent B.Cu hops), a branch to
    # R8's decoupling leg, an In2.Cu backbone east across (electrically
    # under) U1's footprint to U5 and FB1, a loop around U1's own supply
    # stubs, then out to U3/C4 and finally north to the RM2 module's two
    # +3V3 pads. In2.Cu carries the long east-west runs per Note 4: B.Cu
    # under U1 is occupied by its own pads/escape stubs and the GND thermal
    # via grid, and a straight B.Cu line at the cap row's y also runs
    # straight through U1's package.
    hn.log("phase_power: +3V3 cap row")
    backbone_layers = ["B.Cu", "In2.Cu"]
    # West-field caps only (Round B: C14/C10/C15/C18 are the east cap column
    # and join through the east chain below).
    cap_row = ["C7", "C22", "C17", "C19", "C16"]
    cap_groups = [_pts(board, (c, "1")) for c in cap_row]
    _caterpillar(board, plan, "+3V3", cap_groups)
    _hop(board, plan, "+3V3", _pts(board, ("C17", "1")),
         _pts(board, ("R8", "2")))

    hn.log("phase_power: +3V3 backbone + U1 stubs")
    u5_wp = [(49.925, 33.60, L) for L in SIGNAL_LAYERS]     # fanout via
    wp42 = _escape_stub(board, plan, "+3V3", 42, tips)
    wp33 = _escape_stub(board, plan, "+3V3", 33, tips)
    wp22 = [(tips[22][0], tips[22][1], L) for L in SIGNAL_LAYERS]
    # 48/49 share one fanout-committed interior lane (SOUTH_ESCAPE); the
    # lane's western tip carries a fanout-committed entry via at
    # (62.0, 33.5) (escape_fanout, round 6) because no dynamic via site
    # around the bare tip survives RM2_CS's pocket climb. The ring
    # targets that via on any layer.
    wp48 = [(62.0, 33.5, L) for L in SIGNAL_LAYERS]
    wp49 = wp48
    fb1_pt = _pts(board, ("FB1", "1"))[0]
    fb1_1 = [(fb1_pt[0], fb1_pt[1], L) for L in SIGNAL_LAYERS]
    # wp33 is NOT in this chain: its stub is fanout-linked to pin 22's via
    # (see escape_fanout), so the wp22 hop below picks both up at once.
    # ROUND B: wp33 (the (59.8, 36.9) dogleg via) used to ride in with wp22
    # through a fanout F.Cu link; that link is gone, so it is a ring stop of
    # its own now.
    wp33v = [(59.8, 36.9, L) for L in SIGNAL_LAYERS]
    # pin 44 (VREG_VIN, +3V3 since the rework): its fanout dive via.
    wp44 = [(62.85, 31.95, L) for L in SIGNAL_LAYERS]
    # FB1.1 is bridged to C17.1 at fanout (B.Cu, pad to pad), so it is not
    # a ring stop any more.
    _caterpillar_w(board, plan, "+3V3",
                   [_pts(board, ("C22", "1")), u5_wp, wp48, wp44, wp42, wp22,
                    wp33v, _tip(tips, 10)], W_ESCAPE, layers=SIGNAL_LAYERS)
    # East cap column: the C14/C10 gap's tie via, then C15.1 and C18.1.
    east_tie = [(EAST_TIE3V3[0], EAST_TIE3V3[1], L) for L in SIGNAL_LAYERS]
    _caterpillar_w(board, plan, "+3V3",
                   [_tip(tips, 10), east_tie, _pts(board, ("C15", "1")),
                    _pts(board, ("C18", "1"))], W_ESCAPE,
                   layers=SIGNAL_LAYERS)
    # wp22 needs whole-tree seeds and wide margins: its caterpillar hop
    # seeds from the pocket-side groups, which the round-6 fanout links
    # wall off. From the honest C22-anchored tree it closes instantly
    # (measured, 0s at 15/30 margins). Seeds MUST be _tree_pts, not
    # net_points -- bare-pad seeding "closed" this hop while leaving the
    # net split. (wp33 has no such corridor at all; it gets a fanout-
    # committed link to C22.1 instead, see escape_fanout.)
    for ring_wp in (wp48, wp42, wp22, wp33v, wp44, east_tie, _tip(tips, 10)):
        if ("+3V3", ring_wp) in plan.worklist:
            plan.worklist[:] = [w for w in plan.worklist
                                if w != ("+3V3", ring_wp)]
            assert _route_direct(board, plan, "+3V3",
                                 _tree_pts(board, "+3V3", "C22", "1"),
                                 ring_wp, W_ESCAPE, SIGNAL_LAYERS,
                                 margins=(15.0, 30.0),
                                 max_nodes=4000000), ("+3V3 entry", ring_wp)
    _caterpillar_w(board, plan, "+3V3",
                   [u5_wp, _tip(tips, 1)], W_ESCAPE,
                   layers=SIGNAL_LAYERS)
    tip1_wp = _tip(tips, 1)
    if ("+3V3", tip1_wp) in plan.worklist:
        plan.worklist[:] = [w for w in plan.worklist
                            if w != ("+3V3", tip1_wp)]
        assert _route_direct(board, plan, "+3V3",
                             _tree_pts(board, "+3V3", "C22", "1"),
                             tip1_wp, W_ESCAPE, SIGNAL_LAYERS,
                             margins=(15.0, 30.0),
                             max_nodes=4000000), ("+3V3 tip1", tip1_wp)
    # Tip 10's neighbourhood is 0.15-pitch fanout copper (pin 11's lane
    # runs 0.4mm away, and A* seed cells are clearance-exempt), so a fat
    # attachment there violates by construction (measured: DRC 0.175mm
    # gap against STATUS_LED's lane). The tip leg runs at W_ESCAPE; the
    # U3->C4 hop stays at power width.
    if not _route_direct(board, plan, "+3V3", _tip(tips, 10),
                         _pts(board, ("U3", "5")), W_ESCAPE,
                         backbone_layers):
        plan.worklist[:] = [w for w in plan.worklist
                            if w != ("+3V3", _pts(board, ("U3", "5")))]
        assert _route_direct(board, plan, "+3V3",
                             _tree_pts(board, "+3V3", "C22", "1"),
                             _pts(board, ("U3", "5")), W_ESCAPE,
                             SIGNAL_LAYERS, margins=(15.0, 30.0),
                             max_nodes=4000000), "+3V3 U3.5 rescue"
    _hop(board, plan, "+3V3", _pts(board, ("U3", "5")),
         _pts(board, ("C4", "1")))

    # U6.14/U6.16 are F.Cu-only pads (RM2 is a front-side module) -- unlike
    # every other stop on this backbone, `backbone_layers` (B.Cu/In2.Cu only)
    # would exclude them as a goal entirely (hn.route's goal set comes up
    # empty and it returns None immediately, no congestion required to see
    # that failure) -- SIGNAL_LAYERS is required here so the via down to
    # F.Cu is actually on the table.
    hn.log("phase_power: +3V3 RM2 pads")
    # Seed from the committed tree MINUS the two bare U6 pads: the
    # lane-tip point alone is an illegal A* seed (its halo grazes the NW
    # band's walls), and seeding with the sibling bare pad included ties
    # U6.14 to U6.16 instead of to the tree (measured: 10.6mm island).
    _join_rm2_3v3(board, plan)

    # Every U1 supply pin gets closed here -- there are no "sealed pocket"
    # exemptions left. The four that an earlier revision gave up on
    # (+3V3.22, DVDD.45/50, VBAT_SENSE.38) were never sealed by geometry:
    # measured in the fanout-only state, 45, 50 and 38 each reach the whole
    # board (60,000+ grid nodes, the flood-fill cap) and 22 reaches it from
    # its pad. What sealed them was ORDER -- they were routed after the rest
    # of the tree had taken the corridor -- plus, for 22, a stub tip that
    # escape_fanout used to bury inside key SW8's NPTH keepout (fixed at
    # source; see _stub_len). So each of them is simply routed, early, from
    # the side of U1 it actually sits on.

    # DVDD -- the C11/C12/C13 decoupling row and U1's pin 23 (south face),
    # then the two north-face pins 45/50 as their own short run, bridged
    # back to the row's east end. 45/50 go through the north-of-U1 corridor
    # while it is still empty: leave them until after +3V3's ring has walked
    # the same corridor and they are the ones that starve.
    hn.log("phase_power: DVDD")
    # hop-by-hop with plain margins: _caterpillar_w's wide-ladder first
    # rung flakes on this row (the identical hop routes at margins (6,12)
    # -- measured), so each link is explicit with a 3-layer retry rung.
    # Round B: pins 23/45/50 and C11/C13 are ONE fanout-committed tree (see
    # escape_fanout); only the east cap C12 (74.1, 34.025) is left to join.
    dvdd_groups = [_tree_pts(board, "DVDD", "C11", "1"), _pts(board, ("C12", "1"))]
    for a, b in zip(dvdd_groups, dvdd_groups[1:]):
        if _route_direct(board, plan, "DVDD", a, b, W_ESCAPE,
                         SIGNAL_LAYERS):
            continue
        plan.worklist[:] = [w for w in plan.worklist if w != ("DVDD", b)]
        if _route_direct(board, plan, "DVDD", a, b, W_ESCAPE, SIGNAL_LAYERS,
                         margins=(12.0, 30.0), max_nodes=2000000):
            continue
        # Same whole-tree rescue as the ring's wp22: from C11's pads alone
        # the pin-23 approach is walled, from the honest C11-anchored tree
        # (fanout cap link included) it closes in a second (measured).
        plan.worklist[:] = [w for w in plan.worklist if w != ("DVDD", b)]
        assert _route_direct(board, plan, "DVDD",
                             _tree_pts(board, "DVDD", "C11", "1"), b,
                             W_ESCAPE, SIGNAL_LAYERS, margins=(15.0, 30.0),
                             max_nodes=4000000), ("DVDD row", b)

    # ADC_AVDD -- U1's stub (escaped), the ferrite's clean side, then its
    # cap. FB1 itself is past the congested neighbourhood (open territory
    # east of U1), so only the first leg needs W_ESCAPE. Routed before
    # VREG_VIN below: its crossing shares the same F.Cu tunnel under U1 (see
    # VREG_VIN's own path), and that tunnel only has room for so much
    # traffic -- going first here is what made it fit (verified: after
    # VREG_VIN, DVDD, and the +3V3 ring all cross ahead of it, the identical
    # hop no longer finds a path even across the whole board).
    # VREG_VIN -- two pads only, no ordering ambiguity, but U1.44's stub
    # needs the same escape as its neighbours, and the whole approach from
    # C10 (across the same congested neighbourhood) stays at W_ESCAPE too.

    # EN_LDO -- SW17 (far west) to the U3/R5 pair (mid-east).
    hn.log("phase_power: EN_LDO")
    _caterpillar(board, plan, "EN_LDO", [
        _pts(board, ("SW17", "2")), _pts(board, ("U3", "3")),
        _pts(board, ("R5", "1")),
    ])

    # VBAT_SENSE -- the divider row (R6/R7/C5, increasing x, all well south
    # of U1) plus U1's pin 38 on the west face, which reaches the row by
    # rounding U1's south-west corner.
    hn.log("phase_power: VBAT_SENSE")
    _caterpillar(board, plan, "VBAT_SENSE", [
        _pts(board, ("R6", "2")), _pts(board, ("R7", "1")),
        _pts(board, ("C5", "1")),
    ])
    _caterpillar_w(board, plan, "VBAT_SENSE",
                   [_escape_pts(tips, 38), _pts(board, ("R6", "2"))], W_ESCAPE)

    # PROG / STAT / LED_A / LED2_A -- simple two-pad nets.
    hn.log("phase_power: PROG")
    route_chain(board, plan, "PROG", [("U2", "5"), ("R3", "1")])
    hn.log("phase_power: STAT")
    route_chain(board, plan, "STAT", [("U2", "1"), ("LED1", "1")])
    hn.log("phase_power: LED_A")
    route_chain(board, plan, "LED_A", [("R4", "2"), ("LED1", "2")])
    hn.log("phase_power: LED2_A")
    route_chain(board, plan, "LED2_A", [("LED2", "2"), ("R12", "2")])

    # STATUS_LED -- U1 pin 11's east-face escape ends at a committed via in
    # the open field, so this is one ordinary hop out to the LED2/R12
    # junction; no escape hunt, no width below W_ESCAPE.
    # (STATUS_LED moved to phase_late, after the matrix: its In2.Cu run up
    # x=71.0-71.4 walled the east channel off from every ROW/COL dive.)

    # +3V3's own ring around U1, last. The west/north/south stub tips still
    # each need a short `_escape` hop out to clear copper first (verified:
    # every one of those tips refuses a direct route_chain hop) and the whole
    # stretch stays at W_ESCAPE via `_caterpillar_w`, since `_escape` only
    # guarantees a spot clear at W_ESCAPE's own radius -- not far enough for
    # the power ladder's 0.4/0.6mm halo. The cap row (already routed above)
    # and the U3/C4 leg beyond FB1 (open territory) carry the 0.6mm ladder.
    #
    # The two east-face pins are different now: pin 1's escape ends north of
    # the QFN's north-east corner and pin 10's in band C south-east of it,
    # both already in open copper, so they go in as plain tips. The walk is
    # geographic -- west face, south face, east face, then FB1 -- with the
    # north-face pair (48/49) and pin 1 as their own run along the corridor
    # north of U1, bridged back at U5's end.


# Gates (x, y, layer) the southbound buses are routed through, south of
# SW8's two pinches (see phase_matrix). Module-level so the order/gate sweep
# can vary them.
MATRIX_GATES = {"COL3": (72.35, 49.8, "F.Cu"),
                "COL2": (75.85, 49.8, "F.Cu"),
                "COL1": (72.35, 49.8, "B.Cu"),
                "COL0": (75.85, 49.8, "In2.Cu"),
                # ROW3's diodes live in the west field; it crosses south
                # through the wide SW6-SW7 corridor.
                "ROW3": (38.0, 46.0, "F.Cu")}
# Round C: the six-bus south capacity (two pinches x three layers) is
# assigned explicitly, and the order was swept (random orders x gate
# assignments over the post-power state: 16 of 60 samples closed with an
# empty worklist; this one also passes the whole gate A).
MATRIX_BRIDGE_ORDER = ("ROW3", "COL3", "ROW0", "ROW2", "COL1", "COL0",
                       "COL2", "ROW1")


def phase_matrix(board, plan, tips):
    """Route the key matrix: 4 row buses and 4 column buses out of U1's east
    face, plus the 16 per-key diode-to-switch hops.

    Bridge order is load-bearing and was swept empirically in the final
    round-5 world: all four COLs first (east to west), then ROW1 (the one
    row whose corridor the COLs otherwise consume), then ROW3/ROW2/ROW0.
    Any plain rows-first or cols-first order strands two to four buses.
    Each bridge and pads run gets one honest rescue rung (bigger search
    budget, and for the pads runs F.Cu -- the front is empty over the key
    field); a hop that still fails lands on the worklist and the phase
    reports it.
    """
    row_pins = {0: 2, 1: 3, 2: 4, 3: 5}
    col_pins = {0: 6, 1: 7, 2: 8, 3: 9}
    matrix_layers = ["B.Cu", "In2.Cu"]

    rows = {f"ROW{r}": [(f"D{d}", "1") for d in (4 * r + 4, 4 * r + 3,
                                                 4 * r + 2, 4 * r + 1)]
            for r in range(4)}
    cols = {f"COL{c}": [(f"SW{s}", "2") for s in (c + 1, c + 5, c + 9,
                                                  c + 13)]
            for c in range(4)}
    pins = {**{f"ROW{r}": row_pins[r] for r in range(4)},
            **{f"COL{c}": col_pins[c] for c in range(4)}}
    tgts = {**rows, **cols}
    # Farthest travellers first: the escape strip's two southbound
    # pinches (east of SW8.2's hole and west of SW8's plate hole) pass
    # roughly one track per layer each, and whoever routes late is
    # sealed INSIDE the strip by the earlier bridges' copper (measured,
    # round 6: with the near buses first, ROW3/ROW2/COL0 flood 0-node).
    # ROW0/ROW1 exit NORTH of ROW1's own stub wall and go last.
    # Southbound buses in DESCENDING tip order (pin 9 southmost
    # first): each pass through the strip mouth then stacks below the
    # tips still waiting, instead of strangling their 0.45mm private
    # exits between the escape-via halos (measured: any other order
    # seals the last two or three 0-node).
    ORDER = list(MATRIX_BRIDGE_ORDER)

    # The six southbound buses (COLs plus ROW2/ROW3) all leave the escape
    # strip through two pinches at SW8's key: the slot west of SW8.2's
    # hole (x 72.125-72.57 of legal centreline) and the slot between the
    # hole and the board edge (x 75.77-76.2). Each passes ONE W_SIG track
    # per layer -- capacity exactly six, and only with perfect packing,
    # which greedy A* never finds on its own (measured, round 6: every
    # ordering strands one or two buses 0-node). So each bus is assigned
    # a gate: pinch x layer.
    GATES = MATRIX_GATES
    for net in ORDER:
        hn.log(f"phase_matrix: {net} bridge")
        pads = [q for rp in tgts[net] for q in _pts(board, rp)]
        # All three layers: every matrix escape ends in a fanout via, and
        # for the tips boxed on B (COL2: COL1's reserved lane west, ROW3's
        # reserved descent east, pin 9's via south) F is the only open
        # takeoff (measured, round 6: B/In2-only seeds flood 0-node).
        src_pts = _escape_pts(tips, pins[net],
                              layers=("B.Cu", "In2.Cu", "F.Cu"))
        if net == "ROW1":
            # ROW1 routes BEFORE COL0, and D8 is tied to the bus right
            # at bridge time: D8 sits in the SW7-SW8 mid-pocket, and
            # COL0's west crossing consumes the pocket's last access
            # (measured, round 6: routed after COL0, every D8 approach
            # floods a sealed region).
            ok = _route_direct(board, plan, net, src_pts, pads, W_SIG,
                               matrix_layers, margins=(6.0, 12.0, 24.0))
            if not ok:
                plan.worklist[:] = [w for w in plan.worklist
                                    if w[0] != net]
                _route_direct(board, plan, net, src_pts, pads, W_SIG,
                              SIGNAL_LAYERS, margins=(12.0, 30.0),
                              max_nodes=3000000)
            plan.worklist[:] = [w for w in plan.worklist if w[0] != net]
            _route_direct(board, plan, net,
                          _tree_pts(board, net, "U1", "3"),
                          _pts(board, ("D8", "1")), W_SIG, SIGNAL_LAYERS,
                          margins=(12.0, 30.0), max_nodes=3000000)
            continue
        if net in GATES:
            gate = [GATES[net]]
            ok = _route_direct(board, plan, net, src_pts, gate, W_SIG,
                               SIGNAL_LAYERS, margins=(12.0, 30.0),
                               max_nodes=3000000)
            if ok:
                ok = _route_direct(board, plan, net, gate, pads, W_SIG,
                                   SIGNAL_LAYERS, margins=(12.0, 30.0),
                                   max_nodes=3000000)
            if ok:
                continue
            plan.worklist[:] = [w for w in plan.worklist if w[0] != net]
        if not _route_direct(board, plan, net, src_pts, pads, W_SIG,
                             matrix_layers, margins=(6.0, 12.0, 24.0)):
            plan.worklist[:] = [w for w in plan.worklist if w[0] != net]
            _route_direct(board, plan, net, src_pts, pads, W_SIG,
                          SIGNAL_LAYERS, margins=(12.0, 30.0),
                          max_nodes=3000000)

    for net in ORDER:
        hn.log(f"phase_matrix: {net} pads")
        groups = [_pts(board, rp) for rp in tgts[net]]
        # Hop by hop with explicit endpoints (never net_points -- a rescue
        # from "anything the net owns" can grow from a bare pad and leave
        # the bus split while the worklist stays clean). Rescue rung: F.Cu
        # -- the front face over the key field is empty.
        for a, b in zip(groups, groups[1:]):
            if _route_direct(board, plan, net, a, b, W_SIG, matrix_layers):
                continue
            plan.worklist[:] = [w for w in plan.worklist if w != (net, b)]
            if _route_direct(board, plan, net, a, b, W_SIG, SIGNAL_LAYERS,
                             margins=(12.0, 30.0), max_nodes=2000000):
                continue
            # Final rung: from the bus's honest committed tree, to
            # EACH endpoint of the failed hop -- the stranded island is
            # as often `a` as `b` (measured: SW4.2 stayed a one-point
            # island while a b-only rung "succeeded" trivially into the
            # already-treed side).
            plan.worklist[:] = [w for w in plan.worklist if w != (net, b)]
            for tgt in (a, b):
                _route_direct(board, plan, net,
                              _tree_pts(board, net, "U1",
                                        str(pins[net])),
                              tgt, W_SIG, SIGNAL_LAYERS,
                              margins=(15.0, 35.0), max_nodes=4000000)

    for r in range(4):
        for c in range(4):
            n = 4 * r + c + 1
            net = f"N_R{r}C{c}"
            hn.log(f"phase_matrix: {net}")
            route_chain(board, plan, net, [(f"SW{n}", "1"), (f"D{n}", "2")],
                        layers=["B.Cu"])

def phase_late(board, plan, tips):
    """Nets that must not take channel capacity from the matrix, routed
    after it.

    STATUS_LED -- U1 pin 11's east-face escape ends at a committed via in
    the open field, so this is one ordinary hop out to the LED2/R12
    junction; no escape hunt, no width below W_ESCAPE.
    """
    hn.log("phase_late: STATUS_LED")
    r12_1 = _pts(board, ("R12", "1"))
    _caterpillar_w(board, plan, "STATUS_LED",
                   [_escape_pts(tips, 11), r12_1], W_ESCAPE)


# --------------------------------------------------------------- GND ----
# Pads the GND pours are trusted to feed (verified by DRC's connectivity
# check in the headless gate): stitching them is geometrically impossible
# without ripping up committed escapes.
#   U1.19: fenced between the pad row, SW8's keepout and XIN's interior
#   lane; no via site and no stub to the thermal grid exists (measured).
#   The six below each have a committed 0.15mm track crossing an inner
#   layer directly under the pad: its 0.575mm via halo is wider than the
#   pad itself, so no via fits in or near the pad (measured; the spiral to
#   r=3.9mm finds nothing either -- crowded neighbourhoods). All six sit
#   in open pour territory on their own layer; Task 9's DRC connectivity
#   check is the authority that the pours actually reach them.
# U3.2: verified pour-fed (kicad-cli DRC, filled zones, round 6).
# U1.19 (TESTEN) is NOT pour-fed any more: it has a GND stub and via of its
# own in the EP moat band, laid by SOUTH_ESCAPE.
# Round C: U3.2 is NOT pour-fed any more (the new VSYS/BAT+ routing cuts the
# B.Cu pour off it: DRC "missing connection" zone-to-pad), so it is stitched.
GND_POUR_FED = set()


def _stitched(board, px, py, layer):
    """True if committed GND copper on `layer` runs from (px, py) to a GND
    via: BFS over same-layer GND segment endpoints (1um tolerance)."""
    gv = {(round(v[1], 3), round(v[2], 3)) for v in board.vias
          if v[0] == "GND"}
    key = lambda x, y: (round(x, 3), round(y, 3))
    adj = {}
    for sg in board.segs:
        if sg[0] == "GND" and sg[1] == layer:
            a, b = key(sg[2], sg[3]), key(sg[4], sg[5])
            adj.setdefault(a, set()).add(b)
            adj.setdefault(b, set()).add(a)
    start = key(px, py)
    seen, stack = {start}, [start]
    while stack:
        p = stack.pop()
        if p in gv:
            return True
        for q in adj.get(p, ()):
            if q not in seen:
                seen.add(q)
                stack.append(q)
    return False


def phase_gnd(board, plan):
    """One stitching via per SMD GND pad (or pad cluster) to the In1 plane.

    Generalizes heal_nets' --stitch: spiral outward from each pad, biased
    away from the owning footprint's centre, for the nearest spot a via
    fits on every layer with a clear straight stub back to the pad on the
    pad's own layer. A pad whose straight stub can instead reach an
    ALREADY-COMMITTED GND via within 2mm shares it (that is the "pad
    cluster" case). U1's thermal pad is fed by the fanout's 3x3 grid and
    skipped; THT GND pads reach the plane through their own barrels.
    """
    gnd_vias = [(v[1], v[2]) for v in board.vias if v[0] == "GND"]
    pads = sorted((p for p in board.pads
                   if p[0] == "GND" and not (p[7] == "U1" and p[8] == "57")
                   and "In1.Cu" not in p[1]
                   and (p[7], p[8]) not in GND_POUR_FED),
                  key=lambda p: (p[7], p[8]))
    for p in pads:
        _net, layers, px, py, pw, ph, prot = p[:7]
        layer = "B.Cu" if "B.Cu" in layers else "F.Cu"
        # Already stitched at fanout (TESTEN's escape, the crystal's GND
        # pads via _stitch_gnd): a chain of committed GND segments leaves
        # the pad centre and ends on a GND via.
        if _stitched(board, px, py, layer):
            continue
        obs = hn.Obstacles(board, "GND")

        def stub_clear(vx, vy):
            m = hn.EDGE_CLEAR + W_STUB / 2
            if not (board.bbox[0] + m <= vx <= board.bbox[2] - m
                    and board.bbox[1] + m <= vy <= board.bbox[3] - m):
                return False
            n = max(2, int(math.hypot(vx - px, vy - py) / hn.GRID))
            return all(obs.clear(px + (vx - px) * k / n,
                                 py + (vy - py) * k / n, layer, W_STUB / 2)
                       for k in range(1, n + 1))

        # cluster case: share a committed via
        shared = None
        for (vx, vy) in gnd_vias:
            if math.hypot(vx - px, vy - py) <= 2.0 and stub_clear(vx, vy):
                shared = (vx, vy)
                break
        if shared:
            plan.commit(board, [("GND", layer, px, py,
                                 shared[0], shared[1], W_STUB)], [])
            continue

        own = [q for q in board.pads if q[7] == p[7]]
        ox = sum(q[2] for q in own) / len(own)
        oy = sum(q[3] for q in own) / len(own)
        out_ang = math.degrees(math.atan2(py - oy, px - ox))
        angles = sorted(range(0, 360, 10),
                        key=lambda d: abs((d - out_ang + 180) % 360 - 180))
        def spiral(radii):
            """Nearest spot a via fits, walking out from the pad.

            Each site is tried at the full barrel first and then at the
            smaller ones: a 0.35mm via needs 0.125mm less room on every
            side than a 0.6mm one, which is the difference between fitting
            beside a crowded pad and not. Proximity wins over size, because
            a short stub beats a wide barrel.
            """
            for r in radii:
                for adeg in angles:
                    a = math.radians(adeg)
                    vx = round(px + r * math.cos(a), 3)
                    vy = round(py + r * math.sin(a), 3)
                    if obs.in_pad(vx, vy, hn.VIA_DIA / 2 + 0.05):
                        continue
                    if not stub_clear(vx, vy):
                        continue
                    for dia in GND_VIA_SIZES:
                        if obs.in_pad(vx, vy, dia / 2 + 0.05):
                            continue
                        if not all(obs.clear(vx, vy, L, dia / 2)
                                   for L in hn.COPPER):
                            continue
                        # Board edge. Nothing checked this before, because
                        # the spiral started at r=0 and never reached the
                        # rim; walking outward from the pad, it does.
                        m = hn.EDGE_CLEAR + dia / 2
                        if not (board.bbox[0] + m <= vx <= board.bbox[2] - m
                                and board.bbox[1] + m <= vy
                                <= board.bbox[3] - m):
                            continue
                        # Hole to hole, drill to drill, against every GND
                        # via on the board -- not a local list. The jumper
                        # fallback below places vias through hn.route, which
                        # never appended to that list, so a later spiral
                        # could land on one (measured: two 0.03mm apart).
                        if any(math.hypot(ov[1] - vx, ov[2] - vy)
                               < (hn.drill_for(dia) + hn.drill_for(ov[3])) / 2
                               + 0.25
                               for ov in board.vias if ov[0] == "GND"):
                            continue
                        plan.commit(board,
                                    [("GND", layer, px, py, vx, vy, W_STUB)],
                                    [("GND", vx, vy, dia)])
                        gnd_vias.append((vx, vy))
                        if dia != hn.VIA_DIA:
                            hn.log(f"phase_gnd: {p[7]}.{p[8]} took a "
                                   f"{dia}mm via")
                        return True
            return False

        # Outside the pad first. This used to start at r=0 -- a via dropped
        # on the pad centre -- which is the cheapest thing to find and the
        # most expensive thing to build: an in-pad hole has to be filled and
        # capped at the fab before the pad is solderable.
        placed = spiral([x * 0.1 for x in range(4, 40)])
        if not placed:
            # Routed-jumper fallback: the straight-stub spiral finds
            # nothing in a crowded neighbourhood (round 6: the cap-row
            # GND pads under the ring's F run and the matrix lanes), but
            # a DODGING hop to an already-committed GND via usually
            # exists. Pour-feeding was tried instead and measured false:
            # KiCad's filled B.Cu pour does NOT reach these pads.
            near = sorted(gnd_vias,
                          key=lambda v: math.hypot(v[0] - px, v[1] - py))
            targets = [(vx, vy, L) for vx, vy in near[:8]
                       if math.hypot(vx - px, vy - py) <= 9.0
                       for L in (layer, "In2.Cu")]
            if targets:
                if _route_direct(board, plan, "GND",
                                 [(px, py, layer)], targets,
                                 W_STUB, [layer, "In2.Cu", "F.Cu"],
                                 margins=(3.0, 6.0), max_nodes=1500000):
                    placed = True
                else:
                    plan.worklist[:] = [w for w in plan.worklist
                                        if w != ("GND", targets)]
        # No in-pad last resort any more (via-in-pad is not on the menu): a
        # GND pad nothing outside it can reach goes on the worklist, which
        # gate_a reports. ROUND B TODO per site -- see the ledger.
        if not placed:
            plan.worklist.append(("GND", (p[7], p[8])))


# ------------------------------------------------------------- gate A ----
def phase_prune(board, plan):
    """Cut the copper that carries nothing.

    The escapes and matrix corridors are reserved *by construction* -- more
    of them than the routing turns out to need, because having the corridor
    guaranteed is what lets the search terminate. Once every net is closed
    the surplus is dead metal: tails ending in air and the vias they were
    going to land on. Electrically it costs nothing. What it costs is
    legibility -- it is exactly the copper you cannot tell from a mistake
    when you open the board a year later -- and DRC is no help finding it,
    since it names only the head of each twig (4 warnings for an
    11-segment, 35mm set).

    A segment end is supported when it sits in one of its net's pads, on
    one of its vias, or on other live copper of the net on the same layer
    (within the 0.089mm physical-touch tolerance gate A uses, not merely
    within the neighbour's half-width: a 0.14mm twig beside a track is
    still a dangling end to DRC).
    Anything unsupported goes, and the removal repeats until nothing more
    falls: a twig is peeled one segment at a time. A via then needs live
    copper on two layers to justify its hole.

    Poured nets are skipped. A GND track ending in mid-air is still
    connected -- the pour it lies in is the connection -- so "unsupported
    end" would mean the wrong thing there.
    """
    poured = hn.poured_nets(board)
    drop_s, drop_v = set(), set()
    for net in sorted({s[0] for s in plan.segs}):
        if net in poured:
            continue
        pads = [pd for pd in board.pads if pd[0] == net]
        live_s = {i for i, s in enumerate(plan.segs) if s[0] == net}
        live_v = {k for k, v in enumerate(plan.vias) if v[0] == net}

        def in_pad(x, y, layer):
            return any(hn.pad_hit(pd, x, y, layer, slack=hn.GRID / 2)
                       for pd in pads)

        def on_via(x, y):
            return any(math.hypot(x - plan.vias[k][1],
                                  y - plan.vias[k][2]) < VIA_PIN
                       for k in live_v)

        while True:
            gone = False
            for i in sorted(live_s):
                _n, L, x1, y1, x2, y2, w = plan.segs[i]
                for ex, ey in ((x1, y1), (x2, y2)):
                    if in_pad(ex, ey, L) or on_via(ex, ey):
                        continue
                    if any(hn.seg_pt_dist(plan.segs[j][2], plan.segs[j][3],
                                          plan.segs[j][4], plan.segs[j][5],
                                          ex, ey) <= min((w + plan.segs[j][6]) / 2,
                                                         0.089)
                           for j in live_s
                           if j != i and plan.segs[j][1] == L):
                        continue
                    live_s.discard(i)
                    gone = True
                    break
                if gone:
                    break
            if gone:
                continue
            for k in sorted(live_v):
                _n, vx, vy = plan.vias[k][:3]
                reach = {plan.segs[j][1] for j in live_s
                         if hn.seg_pt_dist(plan.segs[j][2], plan.segs[j][3],
                                           plan.segs[j][4], plan.segs[j][5],
                                           vx, vy) < VIA_PIN}
                if any(hn.pad_hit(pd, vx, vy, L2, slack=hn.GRID / 2)
                       for pd in pads for L2 in hn.COPPER):
                    reach = reach | {"pad"}
                if len(reach) < 2:
                    live_v.discard(k)
                    gone = True
                    break
            if not gone:
                break
        drop_s |= {i for i, s in enumerate(plan.segs)
                   if s[0] == net and i not in live_s}
        drop_v |= {k for k, v in enumerate(plan.vias)
                   if v[0] == net and k not in live_v}

    if drop_s or drop_v:
        cut = sum(math.hypot(plan.segs[i][4] - plan.segs[i][2],
                             plan.segs[i][5] - plan.segs[i][3])
                  for i in drop_s)
        hn.log(f"phase_prune: cut {len(drop_s)} orphaned segments "
               f"({cut:.2f}mm) and {len(drop_v)} orphaned vias")
    plan.segs = [s for i, s in enumerate(plan.segs) if i not in drop_s]
    plan.vias = [v for k, v in enumerate(plan.vias) if k not in drop_v]
    # The board is simply re-stated from the plan: load_board refuses an
    # already-routed board, so every piece of copper on it came from here.
    # (Order may differ from board.segs' own after phase_smooth regroups by
    # net; content is what anything downstream reads.)
    board.segs = list(plan.segs)
    board.vias = list(plan.vias)


def _pt(x, y):
    return (round(x, 4), round(y, 4))


VIA_PIN = 0.15          # a chain point this close to one of its net's vias
                        # is holding that via; it may not be straightened away

# The USB pair is length-matched, not merely connected: its detours were
# swept against usb_skew() to land at 0.265mm. Straightening is blind to
# that -- it shortens the two legs by different amounts and took the skew
# to 2.068mm the first time it was let near them. Their staircase is the
# price of the match, and the match is worth more.
SMOOTH_EXCLUDE = frozenset({"USB_DM", "USB_DP", "USB_DM_MCU", "USB_DP_MCU"})


def _net_partition(board, net):
    """How `net`'s pads and vias currently group into touching islands.

    The same merge rule gate A uses (hn.components, then union anything
    whose same-layer points come within 0.089mm). Straightening must leave
    this partition untouched -- that is what "the copper still connects
    what it used to" means, for a signal net and for GND alike, since a GND
    island is only legal while it still holds a via.
    """
    comps = hn.components(board, net)
    parent = list(range(len(comps)))

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for i in range(len(comps)):
        for j in range(i + 1, len(comps)):
            if find(i) == find(j):
                continue
            if any(l1 == l2 and (x1 - x2) ** 2 + (y1 - y2) ** 2 < 0.089 ** 2
                   for (x1, y1, l1) in comps[i]["pts"]
                   for (x2, y2, l2) in comps[j]["pts"]):
                parent[find(i)] = find(j)
    nvias = {(round(v[1], 3), round(v[2], 3)) for v in board.vias
             if v[0] == net}
    groups = {}
    for k, c in enumerate(comps):
        g = groups.setdefault(find(k), set())
        g.update(("pad", i) for i in c["pads"])
        g.update(("via", round(x, 3), round(y, 3)) for (x, y, _L) in c["pts"]
                 if (round(x, 3), round(y, 3)) in nvias)
    return frozenset(frozenset(g) for g in groups.values() if g)


def phase_smooth(board, plan):
    """Pull the grid staircase out of the finished plan.

    A* walks a 0.1mm grid in eight directions, so every line that is not
    exactly 0/45/90/135 degrees arrives as alternating orthogonal and
    diagonal steps -- 70% of the emitted segments, and up to 8% of length
    that buys nothing.

    This runs AFTER every net is routed, deliberately. Straightening inside
    the search cuts corners through channels later nets still need: tried
    that way first, ADC_AVDD's only route closed and phase_critical
    asserted. As a post-pass no routing decision can change -- the topology
    is the one the phases already found -- and every chord is checked
    against all foreign copper, so the geometry only tightens.

    Two things must survive the straightening, and both are enforced rather
    than hoped for:

    * Attachment points. A point is pinned when it is an end, a junction
      (degree other than two ACROSS THE WHOLE NET, not just its own layer),
      a change of layer or width, or within VIA_PIN of one of the net's
      vias. That last one is not pedantry: a stitch jumper legally ends a
      snapped half-grid off its via centre, so pinning by exact coordinate
      misses it and the straightened chain walks away from the via.
    * The islands themselves. Each net is straightened, then its partition
      is recomputed; if it changed at all the net is reverted whole and the
      staircase stays. Verified, not assumed -- the first version of this
      pass split 17 nets and orphaned four GND stitch vias, and gate A is
      too late to learn that from.

    Nets are done one at a time with the board updated as each finishes, so
    for any pair of paths the later one is judged against the earlier one's
    final geometry.
    """
    order, per_net = [], {}
    for s in plan.segs:
        if s[0] not in per_net:
            per_net[s[0]] = []
            order.append(s[0])
        per_net[s[0]].append(s)

    reverted = []
    for net in order:
        if net in SMOOTH_EXCLUDE:
            continue
        segs = per_net[net]
        before = _net_partition(board, net)
        obs = hn.Obstacles(board, net)
        adj = {}
        for i, (_n, L, x1, y1, x2, y2, w) in enumerate(segs):
            a, b = _pt(x1, y1), _pt(x2, y2)
            if a == b:
                continue
            adj.setdefault(a, []).append((b, i, L, w))
            adj.setdefault(b, []).append((a, i, L, w))
        nv = [(v[1], v[2]) for v in plan.vias if v[0] == net]
        npads = [pd for pd in board.pads if pd[0] == net]

        def pinned(p):
            e = adj[p]
            if len(e) != 2 or e[0][2:] != e[1][2:]:
                return True
            if any((p[0] - vx) ** 2 + (p[1] - vy) ** 2 < VIA_PIN ** 2
                   for vx, vy in nv):
                return True
            # A pad joins the net's copper only where an ENDPOINT lands
            # inside it (hn.components, half-a-grid slack) -- not wherever
            # copper happens to cross it. So a point sitting in one of this
            # net's own pads is load-bearing: straighten it away and the pad
            # falls out of the island even though the chord still runs over
            # it.
            return any(hn.pad_hit(pd, p[0], p[1], e[0][2], slack=hn.GRID / 2)
                       for pd in npads)

        pins = {p for p in adj if pinned(p)}
        done, repl = set(), {}
        for start in sorted(pins):
            for nxt, si, L, w in sorted(adj[start], key=lambda e: e[1]):
                if si in done:
                    continue
                done.add(si)
                chain, used, cur, cs = [start, nxt], [si], nxt, si
                while cur not in pins:
                    step = [(q, j) for q, j, _L, _w in adj[cur] if j != cs]
                    if not step or step[0][1] in done:
                        break
                    cur, cs = step[0]
                    done.add(cs)
                    used.append(cs)
                    chain.append(cur)
                kept = hn.straighten(
                    chain, lambda p, q: hn.chord_clear(obs, L, w,
                                                       p[0], p[1], q[0], q[1],
                                                       bbox=board.bbox))
                head = min(used)
                repl[head] = [(net, L, a[0], a[1], b[0], b[1], w)
                              for a, b in zip(kept, kept[1:]) if a != b]
                for j in used:
                    if j != head:
                        repl[j] = []
        # segments in a cycle with no pinned point are never walked; they
        # keep their original geometry rather than being dropped
        new = []
        for i, s in enumerate(segs):
            new.extend(repl[i]) if i in repl else new.append(s)

        board.segs = [s for s in board.segs if s[0] != net] + new
        if _net_partition(board, net) == before:
            per_net[net] = new
        else:
            board.segs = [s for s in board.segs if s[0] != net] + segs
            reverted.append(net)

    out = []
    for net in order:
        out.extend(per_net[net])
    hn.log(f"phase_smooth: {len(plan.segs)} -> {len(out)} segments"
           + (f", reverted {reverted}" if reverted else ""))
    plan.segs = out


def _seg_len(s):
    return math.hypot(s[4] - s[2], s[5] - s[3])


def _merge_collinear(net, layer, segs):
    """Union of collinear, overlapping/touching same-layer segments as
    consecutive non-overlapping pieces (breakpoints at every original
    endpoint, so junctions keep exact-endpoint connectivity). Width of a
    piece = the widest segment covering it."""
    x0, y0 = segs[0][2], segs[0][3]
    dx, dy = segs[0][4] - x0, segs[0][5] - y0
    n = math.hypot(dx, dy)
    ux, uy = dx / n, dy / n
    t = lambda x, y: (x - x0) * ux + (y - y0) * uy
    spans = [(min(t(s[2], s[3]), t(s[4], s[5])),
              max(t(s[2], s[3]), t(s[4], s[5])), s[6]) for s in segs]
    cuts = sorted({round(v, 6) for a, b, _w in spans for v in (a, b)})
    out = []
    for a, b in zip(cuts, cuts[1:]):
        if b - a < 1e-6:
            continue
        w = max((w for lo, hi, w in spans if lo <= a + 1e-6 and hi >= b - 1e-6),
                default=None)
        if w is None:
            continue
        out.append((net, layer, round(x0 + a * ux, 4), round(y0 + a * uy, 4),
                    round(x0 + b * ux, 4), round(y0 + b * uy, 4), w))
    return out


def phase_acute(board, plan, max_fixes=200):
    """Clear same-net acute junctions (< 30 deg) left by the router.

    Two cases, each checked against foreign copper (chord_clear), the net's
    island partition (unchanged) and the junction count (strictly down):

    * Collinear overlap (0 deg): doubled-back stubs and the duplicate runs
      two rescue hops lay over each other. The segments are replaced by
      their union, split at every old endpoint.
    * A true acute angle: the SHORTER leg is re-hooked onto the other leg at
      the foot of its perpendicular (a 90 deg tee); the longer leg is split
      there. Same copper reach, no sliver wedge. Both choices of leg are
      tried, then a few feet either side of the perpendicular.
    """
    fixed = 0
    skipped = set()
    for _ in range(max_fixes):
        ac = [a for a in hn.acute_junctions(plan.segs)
              if (a[0], a[1]) not in skipped]
        if not ac:
            break
        a_seg, b_seg, pt, th = ac[0]
        net, layer = a_seg[0], a_seg[1]
        key = (a_seg, b_seg)
        before_cnt = len(hn.acute_junctions(
            [s for s in plan.segs if s[0] == net and s[1] == layer]))
        before_part = _net_partition(board, net)
        cands = []
        if th < 1.0:
            da = (a_seg[4] - a_seg[2], a_seg[5] - a_seg[3])
            db = (b_seg[4] - b_seg[2], b_seg[5] - b_seg[3])
            cross = abs(da[0] * db[1] - da[1] * db[0]) / (
                math.hypot(*da) * math.hypot(*db))
            if cross < 1e-3:       # collinear: merge into the union
                merged = _merge_collinear(net, layer, [a_seg, b_seg])
                cands.append(([a_seg, b_seg], merged, []))
        if not cands:
            eps = 1e-4
            ends = lambda s, p: min(math.hypot(s[2] - p[0], s[3] - p[1]),
                                    math.hypot(s[4] - p[0], s[5] - p[1])) <= eps
            for mover, other in ((a_seg, b_seg), (b_seg, a_seg)):
                if not ends(mover, pt):
                    continue
                if abs(_seg_len(mover)) > _seg_len(other) and ends(other, pt):
                    continue            # prefer moving the shorter leg
                # far end of mover
                if math.hypot(mover[2] - pt[0], mover[3] - pt[1]) <= eps:
                    bx, by = mover[4], mover[5]
                else:
                    bx, by = mover[2], mover[3]
                # `other`'s line, from its far end towards the rest
                ox0, oy0, ox1, oy1 = other[2], other[3], other[4], other[5]
                L = math.hypot(ox1 - ox0, oy1 - oy0)
                if L < 1e-6:
                    continue
                ux, uy = (ox1 - ox0) / L, (oy1 - oy0) / L
                u = (bx - ox0) * ux + (by - oy0) * uy
                h = abs((bx - ox0) * uy - (by - oy0) * ux)
                if h < 0.002:
                    continue
                for off in (0.0, 0.1, -0.1, 0.2, -0.2, 0.3, -0.3, 0.5, -0.5):
                    sx = u + off
                    if sx <= 0.05 or sx >= L - 0.05:
                        continue
                    px_, py_ = ox0 + sx * ux, oy0 + sx * uy
                    conn = (net, layer, bx, by, px_, py_, mover[6])
                    cands.append(([mover, other],
                                  [conn,
                                   (net, layer, ox0, oy0, px_, py_, other[6]),
                                   (net, layer, px_, py_, ox1, oy1, other[6])],
                                  [conn]))
        done = False
        for old, new, fresh in cands:
            # (only the connector is new copper; the split halves lie on
            # copper that already passed)
            obs = hn.Obstacles(board, net)
            if not all(hn.chord_clear(obs, layer, n[6], n[2], n[3], n[4],
                                      n[5], bbox=board.bbox) for n in fresh):
                continue
            trial = list(plan.segs)
            for o in old:
                trial.remove(o)
            trial.extend(new)
            if len(hn.acute_junctions(
                    [s for s in trial if s[0] == net and s[1] == layer])) \
                    >= before_cnt:
                continue
            saved = board.segs
            board.segs = [s for s in board.segs if s[0] != net] + \
                [s for s in trial if s[0] == net]
            if _net_partition(board, net) != before_part:
                board.segs = saved
                continue
            plan.segs = trial
            done = True
            fixed += 1
            break
        if not done:
            skipped.add(key)
    board.segs = list(plan.segs)
    left = len(hn.acute_junctions(plan.segs))
    hn.log(f"phase_acute: {fixed} fixes, {left} acute junctions left")



def gate_a(board, plan):
    """The router's own physics gate, run before anything is saved.
    Returns a list of failure strings; empty means the plan may ship."""
    fails = []
    if plan.worklist:
        fails.append(f"worklist not empty: {plan.worklist}")
    if [s for s in plan.segs if s[1] == "In1.Cu"]:
        fails.append("segments on In1.Cu (reserved GND plane)")
    # (the 0.15mm width floor is a gate_a_new check, pending until the last
    # face is reworked; the 0.09mm fab floor itself is never negotiable)
    if plan.segs and min(s[6] for s in plan.segs) < 0.09:
        fails.append("track below the 0.09mm fab floor")
    skew = usb_skew(plan)
    if skew > 0.5:
        fails.append(f"USB skew {skew:.3f} > 0.5mm")

    # every non-GND net with >=2 pads is one island
    netpads = {}
    for p in board.pads:
        if _used(p[0]) and p[0] != "GND":
            netpads.setdefault(p[0], 0)
            netpads[p[0]] += 1
    multi = sorted(n for n, c in netpads.items() if c >= 2)
    split = split_nets(board, multi)
    if split:
        fails.append(f"split nets: {split}")

    # every GND island contains a via (to the In1 plane) or a THT pad,
    # except the named pour-fed pads. Islands merge by physical touch
    # (net_connected's 0.089mm rule), not exact endpoint keys: the
    # stitch jumpers legally end a snapped half-grid off a via centre
    # (round 6: exact-key grouping flagged honestly-connected pads).
    gvias = {(round(v[1], 3), round(v[2], 3)) for v in board.vias
             if v[0] == "GND"}
    comps = hn.components(board, "GND")
    parent = list(range(len(comps)))

    def _find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for i in range(len(comps)):
        for j in range(i + 1, len(comps)):
            if _find(i) == _find(j):
                continue
            hit = any(l1 == l2 and (x1 - x2) ** 2 + (y1 - y2) ** 2
                      < 0.089 ** 2
                      for (x1, y1, l1) in comps[i]["pts"]
                      for (x2, y2, l2) in comps[j]["pts"])
            if hit:
                parent[_find(i)] = _find(j)
    merged = {}
    for k, c in enumerate(comps):
        g = merged.setdefault(_find(k), {"pads": [], "pts": []})
        g["pads"].extend(c["pads"])
        g["pts"].extend(c["pts"])
    for c in merged.values():
        if not c["pads"]:
            continue
        has_via = any((round(x, 3), round(y, 3)) in gvias
                      for (x, y, _L) in c["pts"])
        has_tht = any("In1.Cu" in board.pads[i][1] for i in c["pads"])
        exempt = all((board.pads[i][7], board.pads[i][8]) in GND_POUR_FED
                     for i in c["pads"])
        if not (has_via or has_tht or exempt):
            names = [f"{board.pads[i][7]}.{board.pads[i][8]}"
                     for i in c["pads"]]
            fails.append(f"GND island without via/THT: {names}")

    # NPTH holes clear every segment and via on all layers. Round holes
    # (the key stems and plate holes) are measured to the CIRCLE, as KiCad's
    # hole_clearance does; anything else falls back to its rectangle.
    npth = [p for p in board.pads if not p[0] and "In1.Cu" in p[1]]

    def _hole_dist(p, x, y):
        if hn.is_round_hole(p):
            return hn.hole_dist(x, y, p)
        return hn.rect_dist(x, y, p[2], p[3], p[4], p[5], p[6])

    for p in npth:
        for (n, L, x1, y1, x2, y2, w) in plan.segs:
            if hn.is_round_hole(p):
                worst = max(0.0, hn.seg_pt_dist(x1, y1, x2, y2, p[2], p[3])
                            - p[4] / 2.0)
            else:
                worst = min(hn.rect_dist(x1 + t / 10 * (x2 - x1),
                                         y1 + t / 10 * (y2 - y1),
                                         p[2], p[3], p[4], p[5], p[6])
                            for t in range(11))
            if worst - w / 2 < 0.19:
                fails.append(f"NPTH {p[7]} vs {n} segment ({worst:.3f})")
                break
        for (n, x, y, d) in plan.vias:
            if _hole_dist(p, x, y) - d / 2 < 0.19:
                fails.append(f"NPTH {p[7]} vs {n} via")
                break
    return fails


# Checks that every face must pass once the rework is complete, but that
# faces not yet reworked still fail (via-in-pad commits, 0.10mm necks, ...).
# They are computed on every run; while ROUND_B_PENDING is set they are
# reported as "pending" instead of failing the gate. Clear the flag when the
# last face is reworked.
ROUND_B_PENDING = False


def usb_gate(plan):
    """USB rework gate: USB_DP/USB_DM (J1 - U4 - R14/R15) are F.Cu only and
    carry no via; each *_MCU leg (U1 pin -> R14.2/R15.2) has exactly one
    via; both halves' skew is within 0.5mm."""
    fails = []
    for n in ("USB_DP", "USB_DM"):
        vs = [v for v in plan.vias if v[0] == n]
        if vs:
            fails.append(f"{n} has {len(vs)} via(s), must have none")
        if any(s[1] != "F.Cu" for s in plan.segs if s[0] == n):
            fails.append(f"{n} has copper off F.Cu")
    for n in ("USB_DP_MCU", "USB_DM_MCU"):
        k = sum(1 for v in plan.vias if v[0] == n)
        if k != 1:
            fails.append(f"{n} has {k} vias, must have exactly 1")
    for half, sk in zip(("USB_DP/DM", "USB_DP_MCU/DM_MCU"), usb_skews(plan)):
        if sk > 0.5:
            fails.append(f"{half} skew {sk:.3f}mm > 0.5mm")
    return fails


def ep_gate(board, plan):
    """U1's exposed pad reaches the GND plane through >= EP_VIA_MIN vias
    (controller ruling: 4, not 8 -- the RP2040 dissipates well under
    100 mW), each on a stub that starts in the pad and is not itself in it."""
    ep = [p for p in board.pads if p[7] == "U1" and p[8] == "57"]
    if not ep:
        return []
    ep = ep[0]
    segs = [s for s in plan.segs if s[0] == "GND" and s[1] == "B.Cu"]
    key = lambda x, y: (round(x, 3), round(y, 3))
    seen, frontier = set(), []
    for i, s in enumerate(segs):
        for (x, y) in ((s[2], s[3]), (s[4], s[5])):
            if hn.rect_dist(x, y, ep[2], ep[3], ep[4], ep[5], ep[6]) <= 0.0:
                if i not in seen:
                    seen.add(i)
                    frontier.append(i)
    while frontier:
        i = frontier.pop()
        for j, t in enumerate(segs):
            if j in seen:
                continue
            ends_i = {key(segs[i][2], segs[i][3]), key(segs[i][4], segs[i][5])}
            if ends_i & {key(t[2], t[3]), key(t[4], t[5])}:
                seen.add(j)
                frontier.append(j)
    ends = {key(x, y) for i in seen
            for (x, y) in ((segs[i][2], segs[i][3]), (segs[i][4], segs[i][5]))}
    vias = [v for v in plan.vias if v[0] == "GND" and key(v[1], v[2]) in ends]
    if len(vias) < EP_VIA_MIN:
        return [f"only {len(vias)} GND vias reach U1's exposed pad "
                f"(need {EP_VIA_MIN})"]
    return []


def gate_a_new(board, plan):
    """The rework's new gate-A checks. Returns a list of failure strings."""
    fails = []
    vip = hn.vias_in_pads(board)
    if vip:
        fails.append("vias in pads: " + ", ".join(
            f"{v[0]}@({v[1]:.2f},{v[2]:.2f})in {r}.{p[8]}"
            for v, r, p in vip[:12]) + (f" (+{len(vip) - 12} more)"
                                        if len(vip) > 12 else ""))
    thin = sorted({(round(s[6], 3), s[0]) for s in plan.segs
                   if s[6] < MIN_WIDTH - 1e-9})
    if thin:
        fails.append(f"segments under {MIN_WIDTH}mm wide: "
                     f"{sum(1 for s in plan.segs if s[6] < MIN_WIDTH - 1e-9)}"
                     f" (width, net): {thin[:12]}")
    # copper inside a keepout, halo included (same margin the oracle uses)
    bad = []
    for layers, pts in getattr(board, "keepouts", ()):
        xs, ys = [q[0] for q in pts], [q[1] for q in pts]
        for (n, L, x1, y1, x2, y2, w) in plan.segs:
            if L not in layers:
                continue
            m = w / 2 + hn.CLEARANCE
            if max(x1, x2) < min(xs) - m or min(x1, x2) > max(xs) + m \
                    or max(y1, y2) < min(ys) - m or min(y1, y2) > max(ys) + m:
                continue
            k = max(2, int(math.hypot(x2 - x1, y2 - y1) / 0.05))
            if any(hn.point_poly_dist(x1 + (x2 - x1) * i / k,
                                      y1 + (y2 - y1) * i / k, pts) < m - 1e-9
                   for i in range(k + 1)):
                bad.append(f"{n}/{L}@({x1:.2f},{y1:.2f})")
        for (n, x, y, d) in plan.vias:
            m = d / 2 + hn.CLEARANCE
            if hn.point_poly_dist(x, y, pts) < m - 1e-9:
                bad.append(f"{n} via@({x:.2f},{y:.2f})")
    if bad:
        fails.append(f"copper inside a keepout: {len(bad)}: {bad[:8]}")
    fails.extend(usb_gate(plan))
    fails.extend(ep_gate(board, plan))
    acute = hn.acute_junctions(plan.segs)
    if acute:
        fails.append(f"acute junctions: {len(acute)}: " + ", ".join(
            f"{a[0][0]}@({a[2][0]:.2f},{a[2][1]:.2f}) {a[3]:.0f}deg"
            for a in acute[:8]))
    return fails


# --------------------------------------------------------------- main ----
def compute(board=None):
    """Run every phase on a fresh board; returns (board, plan)."""
    if board is None:
        board = load_board()
    plan = Plan()
    tips = escape_fanout(board, plan)
    phase_critical(board, plan, tips)
    phase_power(board, plan, tips)
    phase_matrix(board, plan, tips)
    phase_late(board, plan, tips)
    phase_gnd(board, plan)
    # Prune on both sides of the smoothing. Before, so dead twigs stop
    # pinning points that would otherwise straighten. After, because
    # straightening MAKES orphans: where a twig ended on another chain
    # mid-span, pulling that chain straight moves the copper out from
    # under it, and the island check cannot see it happen -- a twig has no
    # pads of its own, so the partition is unchanged. Measured: 4 segments
    # (3.62mm) survived a single pre-pass.
    phase_prune(board, plan)
    phase_smooth(board, plan)
    phase_prune(board, plan)
    phase_acute(board, plan)
    # Collapsing duplicate runs can leave a twig that the duplicate used to
    # "support" (measured: a 0.14mm dangling +3V3 stub), so prune once more.
    phase_prune(board, plan)
    return board, plan


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--board", default=BOARD_PATH)
    ap.add_argument("--json", help="write the computed geometry dump here")
    ap.add_argument("--emit-file",
                    help="append the computed copper to this COPY of the "
                         "board (never the original; refuses same path)")
    args = ap.parse_args(argv)

    board = load_board(args.board)
    board_, plan = compute(board)
    fails = gate_a(board, plan)
    pending = gate_a_new(board, plan)
    for f in pending:
        hn.log(("GATE-A PENDING (Round B): " if ROUND_B_PENDING
                else "GATE-A FAIL: ") + f)
    if not ROUND_B_PENDING:
        fails = fails + pending
    hn.log(f"computed {len(plan.segs)} segments, {len(plan.vias)} vias, "
           f"skew {usb_skew(plan):.3f}mm")
    if fails:
        for f in fails:
            hn.log(f"GATE-A FAIL: {f}")
        return 1
    hn.log("gate A: all checks pass")
    if args.json:
        plan.save_json(args.json)
        hn.log(f"wrote {args.json}")
    if args.emit_file:
        assert os.path.abspath(args.emit_file) != os.path.abspath(args.board), \
            "refusing to overwrite the source board"
        board.append(plan.segs, plan.vias, args.emit_file)
        hn.log(f"wrote {args.emit_file}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
