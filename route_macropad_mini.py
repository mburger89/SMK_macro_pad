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

BOARD_PATH = "smk_macropad_mini/smk_macropad_mini.kicad_pcb"
SIGNAL_LAYERS = ["F.Cu", "In2.Cu", "B.Cu"]     # In1.Cu is the GND plane
W_STUB, W_SIG = 0.15, 0.25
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
    def commit(self, board, segs, vias):
        self.segs += list(segs); self.vias += list(vias)
        board.segs += list(segs)
        board.vias += [(n, x, y, hn.VIA_DIA) for n, x, y in vias]
    def dump(self):
        return {
            "segments": [{"start_x_mm": x1, "start_y_mm": y1,
                          "end_x_mm": x2, "end_y_mm": y2,
                          "layer": L, "width_mm": w, "net": n}
                         for n, L, x1, y1, x2, y2, w in self.segs],
            "vias": [{"x_mm": x, "y_mm": y, "diameter_mm": hn.VIA_DIA,
                      "drill_mm": hn.VIA_DRILL, "net": n}
                     for n, x, y in self.vias]}
    def save_json(self, path):
        with open(path, "w") as f:
            json.dump(self.dump(), f, indent=1, sort_keys=True)

# U1 (RP2040, QFN-56) is on B.Cu, mirrored, at this centre.
U1_CENTER = (65.5, 37.185)
STUB_LEN = (0.4, 0.8)          # rank 0, rank 1 -- keeps adjacent 0.6mm vias apart
PAD_TIP_OFFSET = 0.3           # pad centre -> outer tip, along the face normal
THERMAL_STEP = 1.2             # 3x3 GND via grid inside the 5x5mm thermal pad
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
#   22 (+3V3), 23 (DVDD): zero -- key SW8's Ø5.2 keepout reaches y=41.175
#   once clearance is counted and the pad row's neighbours reach y=41.210, so
#   there is no legal southward stub at all for these two (nor for XIN's and
#   XOUT's pins 20/21, which is why they get 0 from _stub_len on their own).
#   They escape north instead, through SOUTH_ESCAPE.
STUB_OVERRIDE = {38: 0.0, 20: 0.0, 21: 0.0, 22: 0.0, 23: 0.0, 24: 0.0,
                 44: 0.0, 45: 0.0, 48: 0.0, 49: 0.0, 52: 0.0, 53: 0.0,
                 56: 0.0}

# Explicit escapes for faces where a radial stub cannot express what is
# needed. Same shape as east_escape_plan(): pin -> (polyline on B.Cu starting
# on the pad, needs_via), verified against the board before being committed.
#
# U1's south face has exactly one usable corridor for its four innermost
# pins: a 0.3mm-tall lane between the QFN's own thermal pad (south edge
# y=39.685) and its south pad row (north edge y=40.535). Pins 22 and 23 are
# the only two on this face with no southward escape at all, so they take it
# -- 23 westward, 22 eastward, which is the only planar split, since 23 sits
# west of 22. Neither carries a via: the lane is far too narrow for one
# (0.5mm of clearance needed on each side, 0.3mm available), and more to the
# point a via would block all four layers, where these plain B.Cu traces
# leave In2.Cu and F.Cu free for phase_critical to cross.
SOUTH_ESCAPE = {
    # DVDD pin 23: south through the one slot on this face -- between pin
    # 25's pad (right edge x=64.2) and SW8's keepout corner (65.1, 41.45) --
    # then west, under the corridor SWCLK/SWDIO/RUN fan out through, to a via
    # in open board. Routed explicitly, not searched: A* takes the cheaper
    # way (north into the thermal lane and west) and that mouth is the one
    # corridor phase_critical's RM2_CS has left.
    #
    # The 0.10mm neck is load-bearing and is the only sub-W_STUB width in
    # this file. The slot is 0.35mm of clear width; pin 24's pad centre --
    # and so SWCLK's own descent column, which A* can only put on the 0.1mm
    # grid -- sits at x=64.5, and the keepout allows a 0.15mm trace no
    # further east than 64.825. 64.825 - 64.5 = 0.325 < 0.35, so at W_STUB
    # the two cannot coexist and SWCLK stops routing. At 0.10mm the trace
    # clears the keepout out to x=64.85 and needs only 0.325mm to SWCLK, so
    # x=64.84 satisfies both with ~0.015mm to spare. 0.10mm is above this
    # board's own min_track_width and JLCPCB's 0.09mm floor alike.
    23: ([(64.9, 40.835), (64.9, 41.135), (64.87, 41.300), (64.84, 41.450),
          (64.84, 43.700), (64.50, 44.000), (63.20, 44.000)], True, 0.10),
    # The 3.2mm EP (datasheet size; the 5.0 oversize provably stranded these
    # pins -- ledger, round 5) opens a 1.2mm interior corridor on each of the
    # QFN's north and south sides: south edge y=38.785 + clearance to pad row
    # top y=40.535 - clearance leaves lane centres 39.03..40.26 at w=0.10.
    # Westbound lanes nest east-pin-deepest so no descent crosses a foreign
    # lane; the SW gate (between the west face's unused pads 29/30 and pad
    # 28's clearance) passes exactly ONE track at any legal clearance --
    # measured and topologically forced -- so it goes to the crystal (XOUT),
    # +3V3 dives to In2.Cu at an in-corridor via instead, and XIN leaves EAST
    # (the only pin with no used/stubbed neighbour east of it) to loop around
    # key SW8's keepout to the crystal from the south. XIN long is the
    # documented compromise of the round-5 user ruling (option A).
    #
    # +3V3 pin 22: west along the corridor's shallow lane, then a short jog
    # south to a via in the only all-layer-clear spot the corridor offers
    # (asserted at commit). phase_power picks it up on In2.Cu.
    22: ([(65.3, 40.835), (65.3, 39.45), (63.05, 39.45),
          (63.05, 40.00)], True, 0.10),
    # XOUT pin 21: deep lane west, then south through the one-track SW gate
    # into open board; phase_critical carries on to Y1.2 from the tail.
    21: ([(65.7, 40.835), (65.7, 39.10), (62.45, 39.10),
          (62.45, 41.60), (61.90, 42.10)], False, 0.10),
    # XIN pin 20: east along the corridor (the path pin 22 used before the
    # EP shrink), exiting at the QFN's SE corner pocket; phase_critical
    # loops it around SW8's keepout to Y1.1.
    20: ([(66.1, 40.835), (66.1, 40.20), (68.3, 40.20),
          (69.2, 40.90)], False, W_STUB),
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
          (62.75, 35.60)], True, 0.10),
    53: ([(66.9, 33.535), (66.9, 34.85), (63.45, 34.85), (63.45, 36.35),
          (63.30, 36.50)], True, 0.10),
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
    48: ([(64.9, 33.535), (64.9, 34.15)], False, 0.10),
    # The 64.9 vertex is load-bearing: 48's descent tees onto this lane
    # there, and the connectivity gate unions endpoints, not segment
    # interiors -- the tie must land on a polyline vertex.
    49: ([(65.3, 33.535), (65.3, 34.15), (64.9, 34.15), (62.3, 34.15)],
         False, 0.10),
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

# ---------------------------------------------------------------- east face
# U1's east face is the one face a plain two-rank radial fan cannot escape.
# Pins 1..11 are an unbroken run of USED pins on 0.4mm pitch (y 34.585 ..
# 38.585, pad centres all at x=69.15, right edge 69.45), and the strip east
# of them is pinched by two 0603 parts sitting right on the escape row:
#
#   FB1 pad 2  x 70.375..71.275, y 34.635..35.635   (pad 1 at x 71.925..72.825)
#   C6  pad 2  x 70.375..71.275, y 38.735..39.735   (pad 1 at x 71.925..72.825)
#
# Three hard facts drive the plan below; all three were measured, not guessed:
#
#  1. A VIA at a radial stub tip is impossible anywhere on this face. A via
#     needs VIA_DIA/2 + w/2 + CLEARANCE = 0.575mm to a foreign trace, but a
#     neighbouring pin's stub runs 0.4mm away and parallel; the via would have
#     to sit east of BOTH neighbours' tips by 0.413mm, which is unsatisfiable
#     for two adjacent pins at once. So the escapes are explicit polylines
#     that carry each pin clear of the row before its via lands.
#  2. A 0.4mm-pitch bundle cannot turn steeply: two parallel 0.15mm traces
#     0.4mm apart in y have only 0.4/sqrt(1+m^2) of perpendicular clearance at
#     slope m, so m <= 0.553 before they violate the 0.35mm trace pitch. Every
#     bend below respects that.
#  3. Only three escapes can pass NORTH of FB1 and two SOUTH of C6:
#     - the corridor between the pad column (x>=69.725) and FB1 (x<=70.100)
#       is 0.375mm wide: exactly two 0.15mm traces (69.735 and 70.090),
#     - pin 1, the northernmost used pin, goes straight north off its own pad
#       (the only pad in that column is its own, so it costs nothing),
#     - the mirror corridor past C6 takes two.
#     That is 2 + 1 + 2 = 5 escapes around the ends, and the FB1<->C6 window
#     (y 35.910..38.460 -- 2.55mm) takes the other 6 straight through east.
#     11 used pins, 11 slots, no slack. Every coordinate below is asserted
#     against the real board before it is used.
EAST_LANE_W  = 69.735   # FB1/C6 corridor, inner lane (0.285 off the pad column)
EAST_LANE_E  = 70.090   # FB1/C6 corridor, outer lane (0.285 off FB1/C6 pad 2)
EAST_VIA_X   = 75.00    # via column in the open field east of FB1/C6

def east_escape_plan():
    """{pin: (polyline of (x, y) on B.Cu, needs_via)} for U1's east face.

    The polyline starts ON the pin's own pad (or at its outer edge) and ends
    either at the via that puts the net on In2.Cu, or -- for the two +3V3
    pins, which phase_power consumes on B.Cu -- in open copper.
    """
    P = {}
    # pin 1 (+3V3): straight north off its own pad, up the QFN's north-east
    # corner into open territory. Pin 1 is the northernmost used pin on this
    # face and the pad blocking that column is its OWN, so this costs nothing
    # -- in particular it leaves the thermal-pad lane (x ~ 68.3, the only way
    # down U1's east side inside the package outline) free, which
    # phase_critical's QSPI_SD0 needs and which an earlier revision of this
    # plan stole, failing SD0 outright.
    P[1] = ([(69.15, 34.585), (69.15, 32.60)], False)
    # pins 2, 3 (ROW0, ROW1): the two FB1-corridor lanes, north into band A
    # (y <= 34.36 is clear of FB1 entirely), then east to the via column.
    P[2] = ([(69.45, 34.985), (EAST_LANE_W, 34.985), (EAST_LANE_W, 33.80),
             (74.00, 33.80), (75.90, 33.10)], True)
    P[3] = ([(69.45, 35.385), (EAST_LANE_E, 35.385), (EAST_LANE_E, 34.30),
             (74.00, 34.30), (75.90, 34.20)], True)
    # pins 4..9 (ROW2, ROW3, COL0..COL3): the middle bundle. Stage 1 (out to
    # x=70.10) lifts pin 4 clear of FB1's south edge and cascades just enough
    # onto the pins below it to hold 0.37mm pitch; stage 2 (to x=73.10, east
    # of both 0603s) opens the bundle to 0.49mm; stage 3 fans it to the
    # 0.85mm via pitch the column needs.
    stage1 = (35.95, 36.32, 36.69, 37.06, 37.43, 37.80)   # at x = 70.10
    stage2 = (35.95, 36.44, 36.93, 37.42, 37.91, 38.40)   # at x = 73.10
    col    = (35.05, 35.90, 36.75, 37.60, 38.45, 39.30)   # at x = EAST_VIA_X
    pady   = {4: 35.785, 5: 36.185, 6: 36.585, 7: 36.985, 8: 37.385, 9: 37.785}
    for i, pin in enumerate((4, 5, 6, 7, 8, 9)):
        P[pin] = ([(69.45, pady[pin]), (70.10, stage1[i]),
                   (73.10, stage2[i]), (EAST_VIA_X, col[i])], True)
    # pins 10, 11 (+3V3, STATUS_LED): south down the C6 corridor into band C
    # (y >= 40.1 is clear of C6 and of U1's unused pads 12-14).
    P[10] = ([(69.45, 38.185), (EAST_LANE_E, 38.185), (EAST_LANE_E, 40.15),
              (74.00, 40.15)], False)
    # Pin 11 hugs y=40.55 on its way east (0.40 off pin 10's lane) so that
    # the strip between it and SW8's keepout (top edge 41.45) stays a legal
    # one-track channel at y~=41.1: that channel is XIN's only way out of
    # the QFN's SE pocket toward the crystal (round-5 ruling -- XIN loops
    # east and south around SW8, since the SW gate passes only one track
    # and XOUT has it). C6/FB1 stay reachable from the south through the
    # 39.735..40.475 strip north of pin 10's lane.
    P[11] = ([(69.45, 38.585), (EAST_LANE_W, 38.585), (EAST_LANE_W, 40.55),
              (74.00, 40.55), (EAST_VIA_X, 40.90)], True)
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
POCKET_VIA_PINS = ((50, None),)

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
        got = hn.route(board, obs, net, [(tx, ty, "B.Cu")],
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
            if not net or net == "GND":
                continue          # unused, or pin 19/TESTEN -- plane feeds it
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

    # East face: explicit escapes with their vias placed as part of the
    # fanout, before anything else routes, and verified against the board.
    paths = east_escape_plan()
    east_nets = {int(p[8]): p[0] for p in faces["E"] if p[8].isdigit()}
    used = {pin: net for pin, net in east_nets.items() if net and net != "GND"}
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
    plan.commit(board, esegs, evias)

    vias = [("GND", cx + dx, cy + dy)
            for dx in (-THERMAL_STEP, 0, THERMAL_STEP)
            for dy in (-THERMAL_STEP, 0, THERMAL_STEP)]
    plan.commit(board, [], vias)

    # N/S/W pins whose lane phase_critical closes behind them (see
    # POCKET_VIA_PINS): claim the via now, while the lane is still open.
    for pin, steer in POCKET_VIA_PINS:
        tips[pin] = _pocket_via(board, plan, nets_by_pin[pin], pin, tips,
                                steer=steer)

    # DVDD's pins 45 and 50 both end at vias inside the NW pocket, and once
    # phase_critical has threaded USB's dives and the QSPI pin hops through
    # that pocket the two can no longer be joined on any layer (measured).
    # Link them NOW on the still-empty In2.Cu, dog-legged to keep 0.65mm
    # off USB_DP's dive waypoint at (66.0, 31.8).
    x50, y50 = tips[50]
    link = [(x50, y50), (65.3, 32.55), (64.5, 32.55), (63.9, 32.1),
            (63.7, 31.75)]
    lsegs = [("DVDD", "In2.Cu", a[0], a[1], b[0], b[1], W_STUB)
             for a, b in zip(link, link[1:])]
    lobs = hn.Obstacles(board, "DVDD")
    for (_n, _l, x1, y1, x2, y2, w) in lsegs:
        for tf in [i / 10 for i in range(11)]:
            px, py = x1 + tf * (x2 - x1), y1 + tf * (y2 - y1)
            assert lobs.clear(px, py, "In2.Cu", w / 2), (px, py)
    plan.commit(board, lsegs, [])

    # +3V3's FB1.1 pad sits inside the FB1/C6 moat; after ADC_AVDD's window
    # route the pad is unreachable on B.Cu (measured). Claim a via-in-pad
    # now so phase_power can feed it on In2.Cu from the open east field.
    fb1_1 = [p for p in board.pads if p[7] == "FB1" and p[8] == "1"][0]
    fobs = hn.Obstacles(board, "+3V3")
    assert all(fobs.clear(fb1_1[2], fb1_1[3], L, hn.VIA_DIA / 2)
               for L in hn.COPPER), "FB1.1 via-in-pad blocked"
    plan.commit(board, [], [("+3V3", fb1_1[2], fb1_1[3])])

    return tips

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
    for n, x, y in plan.vias:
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
                r = hn.route(board, obs, net, src, dst, w, bbox,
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


def usb_skew(plan):
    """|sum of USB_DM segment lengths - sum of USB_DP segment lengths|, in mm.
    A rough proxy for the two differential legs being length-matched."""
    def total(net):
        return sum(math.hypot(x2 - x1, y2 - y1)
                   for n, L, x1, y1, x2, y2, w in plan.segs if n == net)
    return abs(total("USB_DM") - total("USB_DP"))

# USB length-matching detour vias, one per leg (None = direct U4->J1 hop).
# Values are swept against usb_skew() on the real phase; see route_usb_leg.
# (A dive->U4 "long leg" detour was tried instead and reverted: any bulge
# big enough to close the skew re-shapes both lines' mid-board corridors
# and starves half the power tree downstream -- measured.)
# The second stop pins DP's final approach to A6/B6 tight against key
# (0,0)'s keepout, keeping the strip east of x~17.5 at y 9.4-10.4 free --
# that strip is CC1's only escape (see phase_power).
USB_DP_PAD = ((20.3, 13.5, "F.Cu"), (19.3, 11.0, "F.Cu"),
              (17.4, 10.1, "F.Cu"))
USB_DM_PAD = None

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
        r = hn.route(board, obs, net, src, dst, width, bbox,
                     allowed_layers=layers, max_nodes=max_nodes)
        if r is not None:
            segs, vias = r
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
            esc_r = hn.route(board, obs, net, [(x0, y0, escape_layer)], wp,
                             W_ESCAPE, esc_bbox, allowed_layers=[escape_layer])
            if esc_r is None:
                continue
            for margin in margins:
                xs = [wx] + [d[0] for d in dst]
                ys = [wy] + [d[1] for d in dst]
                far_bbox = (max(bx0, min(xs) - margin), max(by0, min(ys) - margin),
                            min(bx1, max(xs) + margin), min(by1, max(ys) + margin))
                far_r = hn.route(board, obs, net, wp, dst, width, far_bbox,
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

def phase_critical(board, plan, tips):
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
    # 1) Crystal -- both legs stay on B.Cu (no vias). Every hop names its
    # exact endpoints (_caterpillar_w, not route_chain): a plain chain here
    # grew its tree from the Y1/C20 cluster and left the U1 pin its own
    # island while the worklist stayed empty -- the weak-guarantee failure
    # net_connected() exists to catch. XIN's escape leaves the QFN at the
    # SE pocket (see SOUTH_ESCAPE), so its run to Y1.1 loops east of SW8's
    # keepout through the y~=41.1 channel under pin 11's lane, south past
    # the keepout, and back west along the key-row gap -- the documented
    # round-5 compromise. XOUT exits the SW gate right next to the crystal.
    # XOUT first: its short SW-gate-to-Y1.2 diagonal crosses the ground XIN's
    # long loop later approaches Y1.1 over; routed second it gets walled in
    # (verified) while XIN's loop has room to route around XOUT instead.
    hn.log("phase_critical: XOUT")
    tip21 = [(tips[21][0], tips[21][1], "B.Cu")]
    _caterpillar_w(board, plan, "XOUT",
                   [tip21, pad_pts(board, "Y1", "2")], W_SIG,
                   layers=["B.Cu"], margins=(3.0, 6.0, 12.0))
    _caterpillar_w(board, plan, "XOUT",
                   [pad_pts(board, "Y1", "2"), pad_pts(board, "C21", "1")],
                   W_SIG, layers=["B.Cu"], margins=(3.0, 6.0))
    hn.log("phase_critical: XIN")
    tip20 = [(tips[20][0], tips[20][1], "B.Cu")]
    _caterpillar_w(board, plan, "XIN",
                   [tip20, [(70.9, 41.10, "B.Cu")], [(70.9, 46.95, "B.Cu")],
                    pad_pts(board, "Y1", "1")], W_SIG, layers=["B.Cu"],
                   margins=(3.0, 6.0, 12.0))
    _caterpillar_w(board, plan, "XIN",
                   [pad_pts(board, "Y1", "1"), pad_pts(board, "C20", "1")],
                   W_SIG, layers=["B.Cu"], margins=(3.0, 6.0))

    # 2) USB pair -- dive at the verified via-pocket waypoint right next to
    # the U1 stub, then run the corridor across the board to U4 (a
    # flow-through ESD part: pins 1/6 and 3/4 are the same net on opposite
    # sides) and finally to J1's reversibility-duplicate pads. U4's two pins
    # and J1's two pins are each other's nearest neighbour, so they always
    # link to each other first (see _route_direct); the tree is then bridged
    # to each cluster explicitly, by name, in the direction stub -> U4 -> J1.
    usb_layers = ["F.Cu", "B.Cu"]

    def route_usb_leg(net, pin, dive, u4_pads, j1_pads, u4_j1_via=None):
        hn.log(f"phase_critical: {net}")
        stub = [(tips[pin][0], tips[pin][1], "B.Cu")]
        wp = [(dive[0], dive[1], dive[2])]
        u4 = pad_pts(board, "U4", u4_pads[0]) + pad_pts(board, "U4", u4_pads[1])
        j1 = pad_pts(board, "J1", j1_pads[0]) + pad_pts(board, "J1", j1_pads[1])
        _route_direct(board, plan, net, stub, wp, W_ESCAPE, usb_layers)
        # Tight margins: these flow-through bridges must stay straight
        # columns along their own pads -- a wiggle eats the 0.95mm slot
        # VBUS's U4.5 approach needs between them (measured).
        _route_direct(board, plan, net, pad_pts(board, "U4", u4_pads[0]),
                     pad_pts(board, "U4", u4_pads[1]), W_ESCAPE, usb_layers,
                     margins=(0.5, 1.0))
        _route_direct(board, plan, net, pad_pts(board, "J1", j1_pads[0]),
                     pad_pts(board, "J1", j1_pads[1]), W_ESCAPE, usb_layers)
        _route_direct(board, plan, net, stub + wp, u4, W_ESCAPE, usb_layers)
        if u4_j1_via is None:
            _route_direct(board, plan, net, u4, j1, W_ESCAPE, usb_layers)
        else:
            stops = ([u4_j1_via] if isinstance(u4_j1_via[0], (int, float))
                     else list(u4_j1_via))
            frm = u4
            for stop in stops:
                _route_direct(board, plan, net, frm, [stop], W_ESCAPE,
                              usb_layers)
                frm = [stop]
            _route_direct(board, plan, net, frm, j1, W_ESCAPE, usb_layers)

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
        _route_direct(board, plan, cc_net, [cc], [(cc[0], 9.62, "F.Cu")],
                      W_ESCAPE, ["F.Cu"], margins=(2.0, 4.0))
    # CC1's full escape is claimed BY CONSTRUCTION: a 0.09mm lane east
    # through the pad row's clearance shadow to the only via region that
    # exists down there (east of x 19.55 -- scanned), dodging USB_DP's
    # pinned approach. The haul to R1 runs on In2.Cu in phase_power, after
    # VBUS, so both sides route around each other's committed copper.
    cc1p = _pts(board, ("J1", "A5"))[0]
    cc1_lane = [(cc1p[0], 9.62), (19.6, 9.62), (19.9, 9.90)]
    cc1_segs = [("CC1", "F.Cu", a[0], a[1], b[0], b[1], 0.09)
                for a, b in zip(cc1_lane, cc1_lane[1:])]
    cc1_obs = hn.Obstacles(board, "CC1")
    for (_n, _l, x1, y1, x2, y2, w) in cc1_segs:
        for tf in [i / 10 for i in range(11)]:
            px, py = x1 + tf * (x2 - x1), y1 + tf * (y2 - y1)
            assert cc1_obs.clear(px, py, "F.Cu", w / 2), ("CC1 lane", px, py)
    assert all(cc1_obs.clear(19.9, 9.90, L, hn.VIA_DIA / 2)
               for L in hn.COPPER), "CC1 via blocked"
    plan.commit(board, cc1_segs, [("CC1", 19.9, 9.90)])
    # VBUS's east cluster (A4/B9) gets a via-in-pad -- standard for USB-C
    # VBUS -- so the 5V feed leaves on In2.Cu. At 0.4mm J1 is a fortress:
    # shield tabs wall the north, and the apron south of the pad row has
    # exactly one track's worth of room, which CC1's lane owns (measured).
    vb_obs = hn.Obstacles(board, "VBUS")
    assert all(vb_obs.clear(19.05, 8.645, L, hn.VIA_DIA / 2)
               for L in hn.COPPER), "VBUS via-in-pad blocked"
    plan.commit(board, [], [("VBUS", 19.05, 8.645)])

    # DP first: its dive waypoint (66.0) is the inner one; with DM routed
    # first, DM's dive claims a B.Cu shortcut through the pocket the 3.2mm
    # EP opened and walls DP's only approach (verified). DM's own waypoint
    # sits further east with room to route around DP's committed dive.
    # Padding vias (module constants, swept against the measured usb_skew):
    # in the round-5 world DP lands ~7mm shorter than DM, so DP carries the
    # length-matching detour on its U4->J1 leg and DM runs direct.
    route_usb_leg("USB_DP", 47, (66.0, 31.8, "F.Cu"), ("3", "4"), ("A6", "B6"),
                  u4_j1_via=USB_DP_PAD)
    route_usb_leg("USB_DM", 46, (66.8, 31.8, "F.Cu"), ("1", "6"), ("A7", "B7"),
                  u4_j1_via=USB_DM_PAD)
    hn.log(f"phase_critical: usb_skew = {usb_skew(plan):.3f} mm")

    # 3) RM2 gSPI -- module pads, through the isolation resistors where the
    # net actually passes through them, back to U1's west-face stub tips.
    # RM2_DATA (R10/R11, 4.76mm apart) and RM2_ON (U6.12/13, 1.5mm apart)
    # have the same close-sibling-pair issue as USB, fixed the same way.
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
    hn.log("phase_critical: RM2_CS")
    stub37 = [(tips[37][0], tips[37][1], "B.Cu")]
    mid_cs = [(69.0, 18.0, "B.Cu")]
    _route_direct(board, plan, "RM2_CS", stub37, mid_cs, W_ESCAPE,
                 ["B.Cu", "In2.Cu"])
    _route_direct(board, plan, "RM2_CS", mid_cs, pad_pts(board, "U6", "9"),
                 W_ESCAPE, SIGNAL_LAYERS)

    hn.log("phase_critical: RM2_ON")
    stub35 = [(tips[35][0], tips[35][1], "B.Cu")]
    u6_12, u6_13 = pad_pts(board, "U6", "12"), pad_pts(board, "U6", "13")
    mid_on = [(68.0, 21.0, "B.Cu")]
    _route_direct(board, plan, "RM2_ON", u6_12, u6_13, W_ESCAPE, SIGNAL_LAYERS)
    _route_direct(board, plan, "RM2_ON", stub35, mid_on, W_ESCAPE,
                 ["B.Cu", "In2.Cu"])
    _route_direct(board, plan, "RM2_ON", mid_on, u6_12 + u6_13, W_ESCAPE,
                 SIGNAL_LAYERS)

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
    stub26 = [(tips[26][0], tips[26][1], "B.Cu")]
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

    # SD3 first: its stub is the only remaining pocket-bound QSPI escape
    # (SCLK/SD0 leave through the interior, see SOUTH_ESCAPE) and SD2/SD1's
    # eastbound hops seal it if they go before it (verified: SD2-first
    # strands SD3, SD3-first closes all six with zero splits). SCLK and SD0
    # run straight to U5 from their interior tips -- no east waypoint.
    route_qspi("QSPI_SD3", (70.9, 36.5, "In2.Cu"), ("U5", "7"))
    route_qspi("QSPI_SD2", (69.9, 33.3, "In2.Cu"), ("U5", "3"))
    route_qspi("QSPI_SD1", (70.9, 33.0, "In2.Cu"), ("U5", "2"))
    route_qspi("QSPI_SCLK", ("U5", "6"))
    route_qspi("QSPI_SD0", ("U5", "5"))
    route_qspi("QSPI_SS", ("U5", "1"), ("R9", "2"))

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
    j1_east_v = [(19.05, 8.645, L) for L in SIGNAL_LAYERS]
    _caterpillar(board, plan, "VBUS", [
        j1_east_v, _pts(board, ("U4", "5")), _pts(board, ("C1", "1")),
        _pts(board, ("U2", "4")), _pts(board, ("R4", "1")),
        _pts(board, ("D17", "2")), _pts(board, ("Q1", "1")),
    ])
    _hop(board, plan, "VBUS", j1_west,
         j1_east_v + _pts(board, ("U4", "5"), ("C1", "1")))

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
                   [[(cc2[0], 9.62, "F.Cu")], _pts(board, ("R2", "1"))],
                   W_ESCAPE)

    # VSYS -- D17 -> Q1 -> U3 -> SW17 -> C3, as specified.
    hn.log("phase_power: VSYS")
    _caterpillar(board, plan, "VSYS", [
        _pts(board, ("D17", "1")), _pts(board, ("Q1", "3")),
        _pts(board, ("U3", "1")), _pts(board, ("SW17", "1")),
        _pts(board, ("C3", "1")),
    ])

    # BAT+ -- J2 -> U2 -> C2 (all west/mid, close together) -> Q1 -> R6
    # (east). U2.3 isn't named in the brief's shorthand but is on this net;
    # it sits right between J2 and C2 geographically, so it slots in there.
    hn.log("phase_power: BAT+")
    _caterpillar(board, plan, "BAT+", [
        _pts(board, ("J2", "1")), _pts(board, ("U2", "3")),
        _pts(board, ("C2", "1")), _pts(board, ("Q1", "2")),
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
    cap_row = ["C19", "C18", "C17", "C16", "C15", "C14", "C7", "C22"]
    cap_groups = [_pts(board, (c, "1")) for c in cap_row]
    _caterpillar(board, plan, "+3V3", cap_groups)
    _hop(board, plan, "+3V3", _pts(board, ("C17", "1")),
         _pts(board, ("R8", "2")))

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
    _caterpillar_w(board, plan, "DVDD", [
        _pts(board, ("C13", "1")), _pts(board, ("C12", "1")),
        _pts(board, ("C11", "1")), _escape_pts(tips, 23),
    ], W_ESCAPE)
    # 45 and 50 are pre-linked at fanout (vias + In2 tie); one hop joins
    # the pair to the decoupling row.
    _caterpillar_w(board, plan, "DVDD",
                   [_escape_pts(tips, 45), _pts(board, ("C11", "1"))],
                   W_ESCAPE)

    # ADC_AVDD -- U1's stub (escaped), the ferrite's clean side, then its
    # cap. FB1 itself is past the congested neighbourhood (open territory
    # east of U1), so only the first leg needs W_ESCAPE. Routed before
    # VREG_VIN below: its crossing shares the same F.Cu tunnel under U1 (see
    # VREG_VIN's own path), and that tunnel only has room for so much
    # traffic -- going first here is what made it fit (verified: after
    # VREG_VIN, DVDD, and the +3V3 ring all cross ahead of it, the identical
    # hop no longer finds a path even across the whole board).
    hn.log("phase_power: ADC_AVDD")
    avdd_wp = _escape_stub(board, plan, "ADC_AVDD", 43, tips)
    fb1_2 = _pts(board, ("FB1", "2"))
    c6_1 = _pts(board, ("C6", "1"))
    # FB1 sits INSIDE the ring U1's east-face escapes draw around it: ROW0's
    # and ROW1's lanes occupy the whole corridor between U1's pad column and
    # FB1 (that corridor is 0.375mm wide and they are what it is for), and the
    # middle bundle runs along FB1's south edge. What is left is a window east
    # of FB1 -- y 34.65..35.60, x 71.6..73.5, between ROW1's eastward run and
    # the bundle's first track -- reachable only from the open field further
    # east. So ADC_AVDD gets an explicit In2.Cu waypoint out there and comes
    # back in westward, which is the same bypass pattern phase_critical's QSPI
    # nets use for the same reason. Then FB1 -> C6 from inside.
    _caterpillar_w(board, plan, "ADC_AVDD",
                   [avdd_wp, [(74.2, 34.70, "In2.Cu")], fb1_2], W_ESCAPE)
    _caterpillar(board, plan, "ADC_AVDD", [fb1_2, c6_1])

    # VREG_VIN -- two pads only, no ordering ambiguity, but U1.44's stub
    # needs the same escape as its neighbours, and the whole approach from
    # C10 (across the same congested neighbourhood) stays at W_ESCAPE too.
    hn.log("phase_power: VREG_VIN")
    vin_via = [(tips[44][0], tips[44][1], L) for L in SIGNAL_LAYERS]
    _caterpillar_w(board, plan, "VREG_VIN",
                  [_pts(board, ("C10", "1")), vin_via], W_ESCAPE)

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
    hn.log("phase_power: STATUS_LED")
    r12_1 = _pts(board, ("R12", "1"))
    _caterpillar_w(board, plan, "STATUS_LED",
                   [_escape_pts(tips, 11), r12_1], W_ESCAPE)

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
    hn.log("phase_power: +3V3 backbone + U1 stubs")
    u5_8 = _pts(board, ("U5", "8"))[0]
    u5_wp = _escape(board, plan, "+3V3", (u5_8[0], u5_8[1]))
    wp42 = _escape_stub(board, plan, "+3V3", 42, tips)
    wp33 = _escape_stub(board, plan, "+3V3", 33, tips)
    wp22 = _tip(tips, 22)
    # 48/49 share one fanout-committed interior lane (SOUTH_ESCAPE); the
    # ring picks the pair up at the lane's western end, in open copper.
    wp48 = [(tips[49][0], tips[49][1], "B.Cu")]
    wp49 = wp48
    fb1_pt = _pts(board, ("FB1", "1"))[0]
    fb1_1 = [(fb1_pt[0], fb1_pt[1], L) for L in SIGNAL_LAYERS]
    _caterpillar_w(board, plan, "+3V3",
                   [_pts(board, ("C22", "1")), u5_wp, wp42, wp33, wp22,
                    _tip(tips, 10), fb1_1], W_ESCAPE, layers=SIGNAL_LAYERS)
    _caterpillar_w(board, plan, "+3V3",
                   [u5_wp, wp48, _tip(tips, 1)], W_ESCAPE,
                   layers=SIGNAL_LAYERS)
    _caterpillar(board, plan, "+3V3",
                [_tip(tips, 10), _pts(board, ("U3", "5")),
                 _pts(board, ("C4", "1"))], layers=backbone_layers)

    # U6.14/U6.16 are F.Cu-only pads (RM2 is a front-side module) -- unlike
    # every other stop on this backbone, `backbone_layers` (B.Cu/In2.Cu only)
    # would exclude them as a goal entirely (hn.route's goal set comes up
    # empty and it returns None immediately, no congestion required to see
    # that failure) -- SIGNAL_LAYERS is required here so the via down to
    # F.Cu is actually on the table.
    hn.log("phase_power: +3V3 RM2 pads")
    _caterpillar_w(board, plan, "+3V3", [
        wp49, _pts(board, ("U6", "14")), _pts(board, ("U6", "16")),
    ], W_ESCAPE)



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
    ORDER = ["COL3", "COL2", "COL1", "COL0", "ROW1", "ROW3", "ROW2", "ROW0"]

    for net in ORDER:
        hn.log(f"phase_matrix: {net} bridge")
        pads = [q for rp in tgts[net] for q in _pts(board, rp)]
        src_pts = _escape_pts(tips, pins[net])
        if not _route_direct(board, plan, net, src_pts, pads, W_SIG,
                             matrix_layers, margins=(6.0, 12.0, 24.0)):
            plan.worklist[:] = [w for w in plan.worklist if w[0] != net]
            _route_direct(board, plan, net, src_pts, pads, W_SIG,
                          matrix_layers, margins=(12.0, 30.0),
                          max_nodes=2000000)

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
            _route_direct(board, plan, net, a, b, W_SIG, SIGNAL_LAYERS,
                          margins=(12.0, 30.0), max_nodes=2000000)

    for r in range(4):
        for c in range(4):
            n = 4 * r + c + 1
            net = f"N_R{r}C{c}"
            hn.log(f"phase_matrix: {net}")
            route_chain(board, plan, net, [(f"SW{n}", "1"), (f"D{n}", "2")],
                        layers=["B.Cu"])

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
GND_POUR_FED = {("U1", "19"), ("C20", "2"), ("C21", "2"), ("C6", "2"),
                ("C7", "2"), ("U3", "2"), ("U4", "2")}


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
        obs = hn.Obstacles(board, "GND")

        def stub_clear(vx, vy):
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
        placed = False
        # r=0 and small in-pad offsets first: via-in-pad, for pads whose
        # whole neighbourhood is committed copper (the FB1/C6 moat, the
        # crystal nest, U4). A single inner-layer track under the pad
        # centre is dodged by shifting the via toward a pad edge.
        for r in [0.0, 0.2, 0.3, 0.4] + [x * 0.1 for x in range(5, 40)]:
            for adeg in angles:
                a = math.radians(adeg)
                vx = round(px + r * math.cos(a), 3)
                vy = round(py + r * math.sin(a), 3)
                if not all(obs.clear(vx, vy, L, hn.VIA_DIA / 2)
                           for L in hn.COPPER):
                    continue
                if not stub_clear(vx, vy):
                    continue
                plan.commit(board, [("GND", layer, px, py, vx, vy, W_STUB)],
                            [("GND", vx, vy)])
                gnd_vias.append((vx, vy))
                placed = True
                break
            if placed:
                break
        if not placed:
            plan.worklist.append(("GND", (p[7], p[8])))


# ------------------------------------------------------------- gate A ----
def gate_a(board, plan):
    """The router's own physics gate, run before anything is saved.
    Returns a list of failure strings; empty means the plan may ship."""
    fails = []
    if plan.worklist:
        fails.append(f"worklist not empty: {plan.worklist}")
    if [s for s in plan.segs if s[1] == "In1.Cu"]:
        fails.append("segments on In1.Cu (reserved GND plane)")
    if plan.segs and min(s[6] for s in plan.segs) < 0.09:
        fails.append("track below the 0.09mm fab floor")
    skew = usb_skew(plan)
    if skew > 0.5:
        fails.append(f"USB skew {skew:.3f} > 0.5mm")

    # every non-GND net with >=2 pads is one island
    netpads = {}
    for p in board.pads:
        if p[0] and p[0] != "GND":
            netpads.setdefault(p[0], 0)
            netpads[p[0]] += 1
    multi = sorted(n for n, c in netpads.items() if c >= 2)
    split = split_nets(board, multi)
    if split:
        fails.append(f"split nets: {split}")

    # every GND island contains a via (to the In1 plane) or a THT pad,
    # except the named pour-fed pads
    gvias = {(round(v[1], 3), round(v[2], 3)) for v in board.vias
             if v[0] == "GND"}
    for c in hn.components(board, "GND"):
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

    # NPTH holes clear every segment and via on all layers
    npth = [p for p in board.pads if not p[0] and "In1.Cu" in p[1]]
    for p in npth:
        for (n, L, x1, y1, x2, y2, w) in plan.segs:
            worst = min(hn.rect_dist(x1 + t / 10 * (x2 - x1),
                                     y1 + t / 10 * (y2 - y1),
                                     p[2], p[3], p[4], p[5], p[6])
                        for t in range(11))
            if worst - w / 2 < 0.19:
                fails.append(f"NPTH {p[7]} vs {n} segment ({worst:.3f})")
                break
        for (n, x, y) in plan.vias:
            if hn.rect_dist(x, y, p[2], p[3], p[4], p[5], p[6])                     - hn.VIA_DIA / 2 < 0.19:
                fails.append(f"NPTH {p[7]} vs {n} via")
                break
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
    phase_gnd(board, plan)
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
