#!/usr/bin/env python3
"""Unit tests for the macropad mini variant.

No pytest in this repo -- plain asserts, run with `python3 test_macropad_mini.py`.
"""
import sys
import generate_macropad as gm
import generate_macropad_mini as mini
import heal_nets as hn
import route_macropad_mini as rt

FAILURES = []

def check(name, fn):
    try:
        fn()
        print(f"  ok   {name}")
    except Exception as e:
        FAILURES.append((name, e))
        print(f"  FAIL {name}: {e}")


# ---------------------------------------------------------- check_parens
def test_parens_balanced():
    out = gm.check_parens('(a (b "c)d") e)', "t")
    assert "end=0" in out, out

def test_parens_quote_aware():
    # The board title really does contain parentheses. A counter that is not
    # quote-aware mis-slices the file; this string must still read as balanced.
    gm.check_parens('(title "SMK Macro Pad (rev A)")', "t")

def test_parens_unbalanced_raises():
    try:
        gm.check_parens("(a (b)", "t")
    except AssertionError:
        return
    raise AssertionError("expected AssertionError for unbalanced input")

def test_parens_negative_depth_raises():
    try:
        gm.check_parens("(a)) (b", "t")
    except AssertionError:
        return
    raise AssertionError("expected AssertionError for negative depth")


# ---------------------------------------------------------- side="B" flip
def test_side_helpers():
    assert gm._sx("F", -0.775) == -0.775
    assert gm._sx("B", -0.775) == 0.775
    assert gm._sr("F", 90) == 90
    assert gm._sr("B", 90) == 270
    assert gm._sr("B", 0) == 0
    assert gm._sr("B", 180) == 180
    assert gm._sl("F", "F.SilkS") == "F.SilkS"
    assert gm._sl("B", "F.SilkS") == "B.SilkS"
    assert gm._sl("B", "Dwgs.User") == "Dwgs.User"
    assert gm._slayers("B", '"F.Cu" "F.Paste" "F.Mask"') == '"B.Cu" "B.Paste" "B.Mask"'

def test_0603_front_unchanged():
    # The F-side default must be byte-identical to a call without `side`.
    gm._ctr[0] = 0
    a = gm.fp_0603("R1", "5.1k", 10.0, 20.0, 0, None, "CC1", "GND")
    gm._ctr[0] = 0
    b = gm.fp_0603("R1", "5.1k", 10.0, 20.0, 0, None, "CC1", "GND", side="F")
    assert a == b, "explicit side='F' differs from the default"

def test_0603_back_flips_layers_and_x():
    gm._ctr[0] = 0
    s = gm.fp_0603("C99", "100n", 10.0, 20.0, 0, None, "GND", "+3V3", side="B")
    assert '(layer "B.Cu")' in s, "footprint not on B.Cu"
    assert '"B.Cu" "B.Paste" "B.Mask"' in s, "pads not on back copper"
    assert "F.Cu" not in s and "F.Paste" not in s, "front layers leaked through"
    assert '(layer "B.CrtYd")' in s and '(layer "B.SilkS")' in s
    # pad 1 sits at local -0.775 on the front, so +0.775 on the back
    assert '(pad "1" smd roundrect (at 0.775 0)' in s, s[:900]
    assert '(pad "2" smd roundrect (at -0.775 0)' in s, s[:900]

def test_flash8_back_mirrors_pin1_marker():
    # USON-8 is asymmetric: pins 1-4 are on local -X. On the back they must
    # move to +X, and the pin-1 silk tick with them.
    gm._ctr[0] = 0
    s = gm.fp_flash8("U5", 10.0, 20.0, 0, None, {})
    gm._ctr[0] = 0
    b = gm.fp_flash8("U5", 10.0, 20.0, 0, None, {}, side="B")
    assert '(pad "1" smd rect (at -1.275 -0.75)' in s, "front pad 1 moved"
    assert '(pad "1" smd rect (at 1.275 -0.75)' in b, "back pad 1 not mirrored"
    assert '(start 1.8 -1.15) (end 1 -1.15)' in b, "pin-1 silk tick not mirrored"

def test_rp2040_back_mirrors_pin1_and_sides():
    gm._ctr[0] = 0
    b = gm.fp_rp2040("U1", 10.0, 20.0, None, {}, side="B")
    # pin 1 is the first west pad at local x = -(3.5 + 0.3 - 0.15) = -3.65
    assert '(pad "1" smd rect (at 3.65 -2.6)' in b, "pin 1 not mirrored to +X"
    assert '(start 3.9 -3.9) (end 3.2 -3.9)' in b, "pin-1 silk L not mirrored"
    assert "F.Cu" not in b and "F.SilkS" not in b and "F.CrtYd" not in b

def test_sot23_5_back_mirrors():
    gm._ctr[0] = 0
    b = gm.fp_sot23_5("U3", "AP2112K-3.3", 10.0, 20.0, 0, None, {}, side="B")
    assert '(pad "1" smd rect (at 0.95 1.3)' in b, "pin 1 not mirrored"
    assert '(pad "3" smd rect (at -0.95 1.3)' in b, "pin 3 not mirrored"
    assert "F.Cu" not in b

def test_back_model_not_double_flipped():
    # KiCad flips a B.Cu footprint's model itself; an extra (0,180,0)/-1.6
    # transform flips it a second time and draws the part on the top face.
    gm._ctr[0] = 0
    assert gm._smodel("B") == {}, "back-side model must carry no extra flip"
    b = gm.fp_0603("C99", "100n", 10.0, 20.0, 0, None, "GND", "+3V3", side="B")
    assert "(rotate (xyz 0 180 0))" not in b, "3D model double-flipped for the back"
    assert "(offset (xyz 0 0 -1.6))" not in b, "3D model pushed through the board"

def test_sot23_back_mirrors():
    gm._ctr[0] = 0
    b = gm.fp_sot23("Q1", "DMG3415U", 10.0, 20.0, 0, None, {}, side="B")
    assert '(pad "1" smd rect (at 0.95 1.1)' in b, "pin 1 not mirrored"
    assert '(pad "2" smd rect (at -0.95 1.1)' in b, "pin 2 not mirrored"
    assert '(pad "3" smd rect (at 0 -1.1)' in b, "pin 3 should stay on the axis"
    assert "F." not in b, "front layer leaked into a back-side footprint"

def test_crystal_back_mirrors():
    gm._ctr[0] = 0
    b = gm.fp_crystal_smd("Y1", "12MHz", 10.0, 20.0, 0, None, "XIN", "XOUT",
                          side="B")
    assert '(pad "1" smd rect (at 1.3 0)' in b, "pad 1 not mirrored"
    assert '(pad "2" smd rect (at -1.3 0)' in b, "pad 2 not mirrored"
    assert "F." not in b, "front layer leaked into a back-side footprint"

def test_swd_header_back_swaps_layers_only():
    # Through-hole: every pad is on the local X axis, so there is nothing to
    # mirror. What must change is the silk/fab/courtyard side.
    gm._ctr[0] = 0
    b = gm.fp_swd_header("J3", 10.0, 20.0, 0, None, "SWCLK", "GND", "SWDIO",
                         side="B")
    assert '(layer "B.Cu")' in b, "footprint not on the back"
    # fp_swd_header hand-writes its thru_hole pad strings and always emits
    # the trailing angle field (unlike the shared pad() helper, which omits
    # it when zero); the committed, already-fabricated
    # smk_macropad/kbd.pretty/SWD_HEADER_1x03.kicad_mod library entry has
    # this exact "(at 0 2.54 0)" text on its front-side pad 1, so that is
    # the correct back-side text too -- only x/y may move, not the format.
    assert '(pad "1" thru_hole rect (at 0 2.54 0)' in b, "pad 1 moved off axis"
    assert '(layers "*.Cu" "*.Mask")' in b, "THT pads must stay on all copper"
    assert '(layer "B.SilkS")' in b and '(layer "B.CrtYd")' in b
    assert '(layer "B.Fab")' in b
    assert "F." not in b, "front layer leaked into a back-side footprint"


# ---------------------------------------------------------- fp_rm2 rotation
def test_rm2_default_unchanged():
    gm._ctr[0] = 0
    a = gm.fp_rm2("U6", 27.25, 88.5, None)
    gm._ctr[0] = 0
    b = gm.fp_rm2("U6", 27.25, 88.5, None, rot=0)
    assert a == b, "explicit rot=0 differs from the default"
    assert "RF KEEPOUT" in a, "default must still print the keepout marking"
    assert "(at 27.25 88.5)" in a, "default must not emit a rotation"

def test_rm2_rotated_270():
    gm._ctr[0] = 0
    s = gm.fp_rm2("U6", 68.0, 8.75, None, rot=270, ref_at=(0, 0),
                  val_at=(0, 0), keepout_text=False)
    assert "(at 68 8.75 270)" in s, s[:400]
    # every pad must carry the footprint rotation
    assert '(pad "3" smd rect (at -1.5 -7.25 270)' in s, "pad 3 missing rotation"
    assert '(pad "14" smd rect (at 8.25 4.5 270)' in s, "pad 14 missing rotation"
    assert "RF KEEPOUT" not in s, "keepout marking should be suppressed"

def test_rm2_keepout_text_follows_rotation():
    gm._ctr[0] = 0
    s = gm.fp_rm2("U6", 10.0, 10.0, None, rot=180)
    assert '(at -8.4 0 270)' in s, "keepout text angle did not follow rot"


# ---------------------------------------------------------- pack_row
def test_pack_row_eastward():
    got = mini.pack_row([("A", 1.5), ("B", 1.5), ("C", 2.0)], 10.0, 1.0, +1)
    # A: 1.0..4.0 centre 2.5 | gap 0.4 | B: 4.4..7.4 centre 5.9 | gap 0.4
    # C: 7.8..11.8 centre 9.8
    assert got == {"A": 2.5, "B": 5.9, "C": 9.8}, got

def test_pack_row_westward():
    got = mini.pack_row([("A", 1.5), ("B", 1.5)], 10.0, 57.6, -1)
    # A: 54.6..57.6 centre 56.1 | gap 0.4 | B: 51.2..54.2 centre 52.7
    assert got == {"A": 56.1, "B": 52.7}, got

def test_pack_row_custom_gap():
    got = mini.pack_row([("A", 1.0), ("B", 1.0)], 10.0, 0.0, +1, gap=1.0)
    assert got == {"A": 1.0, "B": 4.0}, got

def test_pack_row_empty():
    assert mini.pack_row([], 10.0, 1.0, +1) == {}


# ---------------------------------------------------------- constants
def test_board_and_bands_agree_with_the_key_field():
    # Every band must clear the real socket obstacles of the rows it sits
    # between: the lowest is the socket's plastic housing, whose B.SilkS
    # outline reaches key_y + 7.92 (NOT the Ø3.0 leg hole at key_y + 7.25,
    # which is 0.67mm shy of it and is what these bands were first cut from);
    # the highest is the Ø5.2 centre hole at key_y - 2.60. 0.15mm margin.
    ky = [mini.KY0 + i * gm.PITCH for i in range(4)]
    for i, name in enumerate(["B1", "B2", "B3"]):
        y0, y1 = mini.BANDS[name]
        assert abs(y0 - (ky[i] + 8.07)) < 1e-9, f"{name} top {y0}"
        assert abs(y1 - (ky[i + 1] - 2.75)) < 1e-9, f"{name} bottom {y1}"
    assert abs(mini.BAND_H - 8.23) < 1e-9, mini.BAND_H

def test_row_inset_fits_the_tallest_band_part():
    # A band row centre sits ROW_INSET from the band centre, so the tallest
    # part it can hold has courtyard half-height BAND_H/2 - ROW_INSET. The
    # SOT-23-5s (U2, U3) are the tallest at 2.00, and if ROW_INSET were left
    # at its pre-fix 2.20 they would hang 0.085mm out of the band.
    assert mini.BAND_H / 2 - mini.ROW_INSET >= 2.00, (
        "ROW_INSET %g leaves no room for a SOT-23-5 in a %gmm band"
        % (mini.ROW_INSET, mini.BAND_H))

def test_board_holds_the_switch_field():
    # leftmost socket courtyard edge is key_x - 9.7, rightmost is key_x + 7.9
    assert mini.KX0 - 9.7 >= mini.BOARD["x1"], "matrix hangs off the west edge"
    assert mini.KX0 + 3 * gm.PITCH + 7.9 <= mini.BOARD["x2"], "hangs off the east"
    assert mini.KY0 - 7.5 >= 17.5 - 1e-9, "row 0 intrudes into the north strip"
    assert mini.KY0 + 3 * gm.PITCH + 7.5 <= mini.BOARD["y2"], "row 3 hangs off"


# ---------------------------------------------------------- mini checks
def test_socket_obstacles_shape():
    obs = mini.socket_obstacles()
    # 16 keys x (1 centre hole + 2 leg holes + 2 pads + 1 plastic housing)
    assert len(obs) == 96, len(obs)
    kx, ky = mini.key_xy(0, 0)
    # the Ø5.2 centre hole of key (0,0)
    assert (kx - 2.6, ky - 2.6, kx + 2.6, ky + 2.6) in obs
    # socket pad 1: 2.55 square at local (-8.275, 4.7)
    assert (kx - 9.55, ky + 3.425, kx - 7.0, ky + 5.975) in obs

def test_socket_obstacles_include_the_plastic_housing():
    # THE regression test for the bug that made the whole board illegal: the
    # socket's housing was not modelled at all, so 13 pads sat under it. The
    # housing is the bounding box of fp_gateron's B.SilkS outline, local
    # (-7.0, 2.53) .. (5.2, 7.92) -- and it is the southernmost feature by
    # 0.67mm, which is what sets the top of every band.
    obs = mini.socket_obstacles()
    kx, ky = mini.key_xy(0, 0)
    assert (kx - 7.0, ky + 2.53, kx + 5.2, ky + 7.92) in obs, \
        "the socket housing is missing from socket_obstacles()"
    south = max(o[3] for o in obs if o[1] < ky + 10)
    assert abs(south - (ky + 7.92)) < 1e-9, \
        f"southernmost feature of row 0 is {south - ky:g}, expected 7.92"

def test_socket_obstacles_come_from_fp_gateron():
    # Derived, not transcribed. Every feature must be findable in the text
    # fp_gateron() actually emits, so the two can never drift apart again.
    fp = gm.fp_gateron("REF**", 0, 0, None, None, None)
    assert '(size 5.2 5.2)' in fp and '(at -8.275 4.7)' in fp
    assert '(end -2 7.92)' in fp or '(start -2 7.92)' in fp, \
        "fp_gateron's housing outline moved; socket_obstacles() must follow"
    assert len(mini.SOCKET_FEATURES) == 6, mini.SOCKET_FEATURES
    # three NPTH (both faces), two pads + the housing (back only)
    assert sum(1 for f in mini.SOCKET_FEATURES if f[4]) == 3

def test_back_clearance_catches_a_part_under_the_housing():
    # A spot inside the plastic housing but clear of every hole and pad: if
    # the housing were dropped from socket_obstacles() again, this passes.
    kx, ky = mini.key_xy(2, 2)
    try:
        mini.check_back_clearance({"C99": ("B", kx - 0.5, ky + 7.5, 0.3, 0.3)})
    except AssertionError as e:
        assert "C99" in str(e), e
        return
    raise AssertionError("a part under the socket's plastic housing was not caught")

def test_back_clearance_passes_for_a_band_part():
    # dead centre of B1, back side -- must be clear
    y0, y1 = mini.BANDS["B1"]
    mid = (y0 + y1) / 2
    mini.check_back_clearance({"C99": ("B", 40.0, mid, 1.5, 0.9)})

def test_back_clearance_catches_a_socket_collision():
    kx, ky = mini.key_xy(1, 1)
    try:
        mini.check_back_clearance({"C99": ("B", kx, ky, 1.5, 0.9)})
    except AssertionError as e:
        assert "C99" in str(e)
        return
    raise AssertionError("a part on top of a socket hole was not caught")

def test_back_clearance_checks_thru_holes_on_the_front_too():
    # The three NPTH go through the board, so a FRONT part collides with them
    # exactly as a back one does. The old guard skipped every front part on
    # the reasoning that "the sockets are on B.Cu" -- true of the two solder
    # pads and the housing, false of the holes.
    kx, ky = mini.key_xy(1, 1)
    try:
        mini.check_back_clearance({"R99": ("F", kx, ky, 1.5, 0.9)})
    except AssertionError as e:
        assert "R99" in str(e) and "through-board" in str(e), e
        return
    raise AssertionError("a front part sitting on the Ø5.2 centre hole was not caught")

def test_back_clearance_ignores_back_only_features_for_a_front_part():
    # The counterpart: socket pad 1 is B.Cu and the housing is B.SilkS, so a
    # FRONT part directly over pad 1 is fine. Same rectangle on the back is not.
    kx, ky = mini.key_xy(1, 1)
    px, py = kx - 8.275, ky + 4.7
    mini.check_back_clearance({"R99": ("F", px, py, 0.3, 0.3)})
    try:
        mini.check_back_clearance({"R99": ("B", px, py, 0.3, 0.3)})
    except AssertionError as e:
        assert "back-side" in str(e), e
        return
    raise AssertionError("a back part on socket pad 1 was not caught")

def test_back_clearance_ignores_the_matrix_itself():
    # D5's courtyard clips its own socket's pad 1 by 0.075mm -- inherited,
    # already fabricated, and not what this check is about.
    kx, ky = mini.key_xy(1, 1)
    mini.check_back_clearance({"D5": ("B", kx - 8.5, ky + 1.0, 1.15, 2.5)})

def test_cell_clearance_catches_a_tall_part_in_the_cell():
    gm.FPBOX.clear()
    gm.track("J2", 38.0, 47.0, 2.9, 3.28)   # mid-cell
    try:
        mini.check_cell_clearance()
    except AssertionError as e:
        assert "J2" in str(e)
        return
    finally:
        gm.FPBOX.clear()
    raise AssertionError("a tall part inside the cell was not caught")

def test_cell_clearance_allows_a_tall_part_outside():
    gm.FPBOX.clear()
    gm.track("J2", 12.0, 74.95, 2.9, 3.28)  # band B3, below the cell
    try:
        mini.check_cell_clearance()
    finally:
        gm.FPBOX.clear()

def test_blocks_grouped_allows_cross_group_overlap():
    gm.FPBOX.clear()
    gm.track("C99", 40.0, 36.85, 1.5, 0.9)          # elec, inside B1
    gm.track("SW1", *mini.key_xy(0, 0), 8.8, 7.5)   # matrix, overlaps B1
    try:
        mini.check_blocks_grouped()
    finally:
        gm.FPBOX.clear()

def test_blocks_grouped_catches_a_homeless_part():
    gm.FPBOX.clear()
    gm.track("C99", 40.0, 46.0, 1.5, 0.9)   # between B1 and B2, in no block
    try:
        mini.check_blocks_grouped()
    except AssertionError as e:
        assert "C99" in str(e)
        return
    finally:
        gm.FPBOX.clear()
    raise AssertionError("a part outside every elec block was not caught")

def test_on_board_catches_copper_past_the_edge():
    fp = gm.fp_0603("R99", "1k", 0.2, 40.0, 0, None, "GND", "GND")
    try:
        mini.check_on_board([fp])
    except AssertionError as e:
        assert "R99" in str(e)
        return
    raise AssertionError("copper hanging off the west edge was not caught")

def test_on_board_passes_for_an_interior_part():
    mini.check_on_board([gm.fp_0603("R99", "1k", 40.0, 40.0, 0, None, "GND", "GND")])

def test_on_board_handles_a_rotated_footprint():
    # SW17's real placement: a slide switch turned 90 degrees so its actuator
    # points out through the west edge. Its widest copper is a mounting pad
    # 2.4mm across at x = 3.45, so it reaches x = 2.25 -- comfortably inside.
    mini.check_on_board([gm.fp_slide("SW17", 3.45, 8.75, 90, None,
                                     {1: "VSYS", 2: "EN_LDO", 3: "GND"})])

def test_on_board_catches_a_rotated_part_over_the_edge():
    # Same part 2.45mm further west: the mounting pad now reaches x = -0.2.
    try:
        mini.check_on_board([gm.fp_slide("SW17", 1.0, 8.75, 90, None,
                                         {1: "VSYS", 2: "EN_LDO", 3: "GND"})])
    except AssertionError as e:
        assert "SW17" in str(e)
        return
    raise AssertionError("rotated copper off the west edge was not caught")

def test_on_board_swaps_pad_extents_when_rotated():
    # The discriminating case. At rot 90 fp_slide's 1.2 x 2.4 mounting pad is
    # rendered 2.4 wide, so at x=1.0 it reaches -0.2 and must be caught. If the
    # 90/270 extents swap were dropped the pad would read as 1.2 wide, reach
    # only 0.4, and slip through -- so this test fails loudly if `swap` breaks.
    try:
        mini.check_on_board([gm.fp_slide("SW17", 1.0, 8.75, 90, None, {})])
    except AssertionError as e:
        assert "x=-0.2" in str(e) or "-0.2" in str(e), str(e)
        return
    raise AssertionError("the 90/270 extents swap is not being applied")

# ---------------------------------------------------------- mounting holes
def _hole_placed(xy):
    return {f"H{i+1}": ("F", x, y, 1.2, 1.2) for i, (x, y) in enumerate(xy)}

def test_mounting_holes_clear_every_switch_body():
    # THE regression test for four unusable mounting holes. A fastener seat
    # is FASTENER_CLEAR_R around the hole and it must clear the switch body
    # (key_x +- 7.0, key_y +- 7.0) on the front -- that is where the screw
    # head goes. All four holes used to sit inside one.
    r = mini.FASTENER_CLEAR_R
    for hx, hy in mini.MOUNT_XY:
        for row in range(4):
            for col in range(4):
                kx, ky = mini.key_xy(row, col)
                assert not (hx - r < kx + 7.0 and kx - 7.0 < hx + r and
                            hy - r < ky + 7.0 and ky - 7.0 < hy + r), (
                    f"hole at ({hx:g},{hy:g}) is inside key ({row},{col})'s body")

def test_hole_clearance_catches_a_hole_under_a_switch():
    # The pre-fix position of H1. Moving a hole back under a switch body must
    # fail the build, not be waved through as an "expected" band overlap.
    try:
        mini.check_hole_clearance(_hole_placed([(3.50, 36.85)]))
    except AssertionError as e:
        assert "H1" in str(e) and "switch body" in str(e), e
        return
    raise AssertionError("a mounting hole under a switch body was not caught")

def test_hole_clearance_passes_for_the_real_positions():
    assert "4 holes" in mini.check_hole_clearance(_hole_placed(mini.MOUNT_XY))

def test_hole_clearance_catches_a_hole_on_a_band_part():
    # The other half of the constraint: the fastener's nut/standoff lands on
    # the BACK, among the band electronics.
    hx, hy = mini.MOUNT_XY[0]
    placed = _hole_placed([(hx, hy)])
    placed["C99"] = ("B", hx, hy, 1.5, 0.9)
    try:
        mini.check_hole_clearance(placed)
    except AssertionError as e:
        assert "C99" in str(e), e
        return
    raise AssertionError("a band part in a fastener seat was not caught")

def test_the_real_board_places_four_usable_holes():
    # Integration: build the actual placement and check the holes in it.
    # band=True is what made switch-vs-hole collisions read as intentional.
    # Band parts are safe because they are on the BACK in a socket-free
    # strip; a fastener lands on the FRONT, so a hole must never claim that
    # exemption -- and with it gone, a hole under a switch is a build failure.
    import io, contextlib
    gm.FPBOX.clear()
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            mini.build_pcb()
        holes = sorted(r for r in mini.PLACED if r.startswith("H"))
        assert holes == ["H1", "H2", "H3", "H4"], holes
        assert not any(r.startswith("H") for r in mini.BAND_REFS), mini.BAND_REFS
        assert not mini._expected_overlap_mini("SW5", "H1")
        for ref, (x, y) in zip(holes, mini.MOUNT_XY):
            assert mini.PLACED[ref][1:3] == (x, y), (ref, mini.PLACED[ref])
        mini.check_hole_clearance(mini.PLACED)
        mini.check_back_clearance(mini.PLACED)
    finally:
        gm.FPBOX.clear()


def test_expected_overlap_mini():
    mini.BAND_REFS.clear()
    mini.BAND_REFS.add("C99")
    assert mini._expected_overlap_mini("SW7", "D7")     # base rule survives
    assert mini._expected_overlap_mini("SW3", "C99")    # band part under a socket
    assert mini._expected_overlap_mini("C99", "SW3")    # order independent
    assert not mini._expected_overlap_mini("SW17", "C99")  # SW17 is the slide switch
    assert not mini._expected_overlap_mini("C99", "C98")   # two band parts colliding
    mini.BAND_REFS.clear()


# ---------------------------------------------------------- routing engine
_UNROUTED = None

def _unrouted_board():
    """Path to a freshly generated, *unrouted* copy of the mini board.

    The committed board carries routed copper now, so these tests cannot
    read it: rt.load_board() refuses a board that already has segments, and
    the free space the route() tests probe is full of tracks. Rebuild the
    same placement from source into a temp file instead -- same generator,
    no routing -- so the engine sees the board it is meant to route.
    """
    global _UNROUTED
    if _UNROUTED is None:
        import os, tempfile
        gm.FPBOX.clear()
        pcb = mini.build_pcb()
        _UNROUTED = os.path.join(tempfile.mkdtemp(), "unrouted.kicad_pcb")
        with open(_UNROUTED, "w") as f:
            f.write(pcb)
    return _UNROUTED

def _mini_board():
    return hn.Board(_unrouted_board())

def test_npth_blocks_every_copper_layer():
    # Key (0,0)'s Ø5.2 centre NPTH is at (10.55, 25.0). A point on In2.Cu
    # inside that hole must be reported blocked for ANY net.
    b = _mini_board()
    obs = hn.Obstacles(b, "COL0")
    for layer in ("F.Cu", "In1.Cu", "In2.Cu", "B.Cu"):
        assert not obs.clear(10.55, 25.0, layer, 0.125), \
            f"NPTH does not block {layer}"

def test_via_clearance_checked_on_all_layers():
    # route() must refuse to drop a via whose barrel would clip foreign
    # copper on ANY layer. Plant a fake In2 track and confirm a via cannot
    # land on top of it even when routing F.Cu -> B.Cu.
    b = _mini_board()
    b.segs.append(("FOREIGN", "In2.Cu", 38.0, 45.0, 42.0, 45.0, 0.25))
    obs = hn.Obstacles(b, "TESTNET")
    assert not all(obs.clear(40.0, 45.0, L, hn.VIA_DIA / 2)
                   for L in hn.COPPER), "via barrel ignores inner-layer copper"

def test_phase_prune_peels_a_twig_but_keeps_the_route():
    # A tail hanging off a real route carries nothing and must go, one
    # segment at a time; the copper that reaches a pad must stay.
    b = _mini_board()
    plan = rt.Plan()
    a = rt.pad_pts(b, "U1", 26)[0]             # RUN at U1
    c = rt.pad_pts(b, "C9", 1)[0]              # RUN at C9 -- the other end
    keep = [("RUN", "B.Cu", a[0], a[1], c[0], c[1], 0.15)]
    mid = ((a[0] + c[0]) / 2, (a[1] + c[1]) / 2)
    twig = [("RUN", "B.Cu", mid[0], mid[1], mid[0], mid[1] - 1.0, 0.15),
            ("RUN", "B.Cu", mid[0], mid[1] - 1.0, mid[0] - 0.6, mid[1] - 1.0, 0.15)]
    plan.commit(b, keep + twig, [])
    rt.phase_prune(b, plan)
    assert plan.segs == keep, f"expected the twig gone, got {plan.segs}"

def test_phase_prune_leaves_poured_nets_alone():
    # A GND track ending in mid-air is connected -- by the pour it lies in.
    b = _mini_board()
    plan = rt.Plan()
    stub = [("GND", "B.Cu", 30.0, 60.0, 31.0, 60.0, 0.15)]
    plan.commit(b, stub, [])
    rt.phase_prune(b, plan)
    assert plan.segs == stub, "pruned copper that the GND pour connects"

def test_phase_prune_drops_a_via_left_on_one_layer():
    # A via with live copper on only one side is just a hole.
    b = _mini_board()
    plan = rt.Plan()
    pad = rt.pad_pts(b, "U1", 26)[0]
    plan.commit(b, [("RUN", "B.Cu", pad[0], pad[1], pad[0] - 1.0, pad[1], 0.15)],
                [("RUN", pad[0] - 1.0, pad[1])])
    rt.phase_prune(b, plan)
    assert not plan.vias, "kept a via with copper on one layer only"

def test_straighten_keeps_only_the_corners_it_needs():
    # Pure geometry: a staircase between two points collapses to one chord
    # when everything is reachable, and survives intact when nothing is.
    stair = [(0.0, 0.0)]
    for i in range(20):
        stair.append((stair[-1][0] + 0.1, stair[-1][1]))
        stair.append((stair[-1][0], stair[-1][1] + 0.1))
    assert hn.straighten(stair, lambda a, b: True) == [stair[0], stair[-1]]
    near = hn.straighten(stair, lambda a, b: abs(a[0] - b[0])
                         + abs(a[1] - b[1]) < 0.15)
    assert near == stair, "nothing reachable, yet points were dropped"

def test_chord_clear_sees_what_a_point_check_would_miss():
    # The chord test must fail on copper BETWEEN its endpoints, which is
    # exactly what the endpoint-only checks of the A* cannot see.
    b = _mini_board()
    obs = hn.Obstacles(b, "TESTNET")
    # key (0,0)'s O5.2 centre NPTH sits at (10.55, 25.0); both ends of this
    # chord are outside it, the middle is not
    assert obs.clear(7.0, 25.0, "F.Cu", 0.075)
    assert obs.clear(14.0, 25.0, "F.Cu", 0.075)
    assert not hn.chord_clear(obs, "F.Cu", 0.15, 7.0, 25.0, 14.0, 25.0), \
        "chord drove straight through a mounting hole"
    # the open strip between SW6 and SW7 takes one
    assert hn.chord_clear(obs, "F.Cu", 0.15, 35.0, 45.0, 43.0, 45.0)

def test_phase_smooth_straightens_a_staircase_and_keeps_its_ends():
    # End to end on the real board: a hand-built staircase in open copper
    # comes back as fewer, longer segments with the same two endpoints.
    b = _mini_board()
    plan = rt.Plan()
    x, y, segs = 35.0, 45.0, []
    for i in range(40):
        segs.append(("TESTNET", "F.Cu", x, y, x + 0.1, y, 0.15))
        x += 0.1
        segs.append(("TESTNET", "F.Cu", x, y, x, y + 0.1, 0.15))
        y += 0.1
    plan.commit(b, segs, [])
    # phase_smooth rounds to 4dp, which is below the 0.1mm grid and only
    # tidies float drift from the accumulated steps
    ends = tuple(round(v, 4) for v in
                 (segs[0][2], segs[0][3], segs[-1][4], segs[-1][5]))
    rt.phase_smooth(b, plan)
    assert len(plan.segs) < len(segs) / 4, \
        f"{len(segs)} -> {len(plan.segs)} segments is not a simplification"
    assert tuple(round(v, 4) for v in
                 (plan.segs[0][2], plan.segs[0][3],
                  plan.segs[-1][4], plan.segs[-1][5])) == ends, "endpoints moved"
    for a, c in zip(plan.segs, plan.segs[1:]):
        assert (a[4], a[5]) == (c[2], c[3]), "smoothed path is not continuous"
    assert [s for s in b.segs if s[0] == "TESTNET"] == plan.segs, \
        "board copper was not updated with the straightened geometry"

def test_allowed_layers_excludes_in1_from_stepping():
    b = _mini_board()
    obs = hn.Obstacles(b, "TESTNET")
    got = hn.route(b, obs, "TESTNET",
                   [(38.0, 45.0, "F.Cu")], [(38.0, 45.0, "In1.Cu")],
                   0.25, (35.0, 42.0, 41.0, 48.0),
                   allowed_layers=["F.Cu", "In2.Cu", "B.Cu"])
    assert got is None, "route landed on a forbidden layer"

def test_allowed_layers_default_is_all_four():
    b = _mini_board()
    obs = hn.Obstacles(b, "TESTNET")
    got = hn.route(b, obs, "TESTNET",
                   [(38.0, 45.0, "F.Cu")], [(38.0, 45.0, "B.Cu")],
                   0.25, (35.0, 42.0, 41.0, 48.0))
    assert got is not None, "default behaviour changed"
    segs, vias = got
    assert vias, "a layer change needs a via"

def test_allowed_layers_via_never_lands_on_in1():
    b = _mini_board()
    obs = hn.Obstacles(b, "TESTNET")
    # (30,45)/(46,45) from the plan sit inside SW6/SW7's socket-housing
    # keepouts (5.2mm boxes centred on their mounting holes); shifted to the
    # open strip between them, verified clear on F.Cu and B.Cu.
    got = hn.route(b, obs, "TESTNET",
                   [(35.0, 45.0, "F.Cu")], [(43.0, 45.0, "B.Cu")],
                   0.25, (32.0, 42.0, 46.0, 48.0),
                   allowed_layers=["F.Cu", "B.Cu"])
    assert got is not None
    # the path may only ever exist on the two allowed layers
    segs, vias = got
    assert {s[1] for s in segs} <= {"F.Cu", "B.Cu"}, segs


# ---------------------------------------------------------- router scaffold
def test_router_refuses_a_routed_board(tmp_hint="scratch copy"):
    import shutil, tempfile, os
    d = tempfile.mkdtemp()
    p = os.path.join(d, "b.kicad_pcb")
    # Start from the *unrouted* board, so the single segment appended below
    # is the only copper on it -- otherwise the refusal proves nothing about
    # this test's own doing.
    shutil.copy(_unrouted_board(), p)
    b = hn.Board(p)
    assert not b.segs, "fixture board is not unrouted"
    b.append([("GND", "F.Cu", 1.0, 1.0, 2.0, 1.0, 0.25)], [], p)
    try:
        rt.load_board(p)
    except SystemExit:
        return
    raise AssertionError("router ran on a board that already has segments")

def test_pad_pts_finds_u1_usb():
    b = rt.load_board(_unrouted_board())
    pts = rt.pad_pts(b, "U1", "47")     # USB_DP
    assert pts and all(L == "B.Cu" for _, _, L in pts), pts

def test_plan_commit_feeds_obstacles():
    b = rt.load_board(_unrouted_board())
    plan = rt.Plan()
    plan.commit(b, [("COL0", "In2.Cu", 30.0, 45.0, 40.0, 45.0, 0.25)], [])
    obs = hn.Obstacles(b, "ROW0")       # a DIFFERENT net
    assert not obs.clear(35.0, 45.0, "In2.Cu", 0.125), \
        "committed plan copper is invisible to the next net"

def test_dump_is_deterministic_and_mcp_shaped():
    b1, b2 = rt.load_board(_unrouted_board()), rt.load_board(_unrouted_board())
    p1, p2 = rt.Plan(), rt.Plan()
    for p, b in ((p1, b1), (p2, b2)):
        p.commit(b, [("GND", "B.Cu", 1.0, 2.0, 3.0, 2.0, 0.25)],
                 [("GND", 2.0, 2.0)])
    import json
    assert json.dumps(p1.dump(), sort_keys=True) == \
           json.dumps(p2.dump(), sort_keys=True)
    d = p1.dump()
    s, v = d["segments"][0], d["vias"][0]
    assert set(s) == {"start_x_mm", "start_y_mm", "end_x_mm", "end_y_mm",
                      "layer", "width_mm", "net"}
    assert set(v) == {"x_mm", "y_mm", "diameter_mm", "drill_mm", "net"}


def test_fanout_produces_42_stubs_two_ranks():
    # NOTE: despite the test's name (kept as specified), the RP2040 pinout
    # actually wired up in generate_macropad.py's RP2040_PINOUT leaves 17
    # of U1's 56 perimeter pins unused (16 spare GPIOs with net None, plus
    # pin 19/TESTEN tied to GND) -- 39 used pins, not 42. The design doc's
    # per-face table (14+11+9+8=42) predates that final GPIO allocation and
    # was never reconciled with it; 39 is what the on-disk board actually
    # has, confirmed against the raw .kicad_pcb pad text.
    b = rt.load_board(_unrouted_board()); plan = rt.Plan()
    tips = rt.escape_fanout(b, plan)
    # 39 signal pins + pin 19 (TESTEN, now its own GND via in the EP moat)
    assert len(tips) == 40, len(tips)
    # every fanout segment is a plain W_STUB stub/lane, one of the 0.10mm
    # interior/apron lanes (SOUTH_ESCAPE), or a W_SIG reserved matrix-column
    # corridor (COL0-COL3 southbound reservations) -- nothing below the
    # 0.09mm floor, nothing above signal width
    ws = {s[6] for s in plan.segs if s[0] != "GND"}
    assert ws <= {rt.W_STUB, rt.W_SIG}, ws
    assert min(ws) >= rt.MIN_WIDTH, ws       # Round B: no 0.10/0.09 necks left
    # two distinct stub lengths per face -> at least two distinct tip
    # distances from the pad row
    import math
    lens = {round(math.hypot(s[4]-s[2], s[5]-s[3]), 2) for s in plan.segs
            if s[6] == rt.W_STUB}
    assert len(lens) >= 2, lens

def test_fanout_stub_clears_neighbour_pads():
    # every stub, treated as foreign copper, must clear every U1 pad of a
    # DIFFERENT net by >= 0.2 -- the 0.225mm arithmetic, proven on real pads.
    # Exempt same-face pads sharing the escape ray's fixed coordinate (all
    # pins on one face share one x, for E/W, or one y, for N/S): the
    # max(w,h)/2 bound used below is conservative for a rotated pad and
    # trips on that in-line neighbour even though the real 0.2mm-tall edge
    # clears by 0.225mm.
    b = rt.load_board(_unrouted_board()); plan = rt.Plan()
    rt.escape_fanout(b, plan)
    u1 = [p for p in b.pads if p[7] == "U1" and p[8] != "57"]
    # exact rotated-rect clearance, sampled along each committed segment:
    # every fanout segment clears every U1 pad of a DIFFERENT net by the
    # 0.2mm netclass clearance (0.19 allows float fuzz)
    for n, L, x1, y1, x2, y2, w in plan.segs:
        for p in u1:
            if p[0] == n or L not in p[1]:
                continue
            worst = min(hn.rect_dist(x1 + t / 20 * (x2 - x1),
                                     y1 + t / 20 * (y2 - y1),
                                     p[2], p[3], p[4], p[5], p[6])
                        for t in range(21))
            assert worst - w / 2 >= 0.19, (n, p[8], worst)

def test_ep_is_grounded_from_outside_the_pad():
    # U1's exposed pad is the die ground and must reach the plane, but not
    # through holes in the pad itself: nine holes in a 3.2mm pad is the one
    # case on this board that really forces filled-and-capped vias at the
    # fab. The vias ring the pad instead, each on a stub back to it.
    import math
    b = rt.load_board(_unrouted_board()); plan = rt.Plan()
    rt.escape_fanout(b, plan)
    ep = [p for p in b.pads if p[7] == "U1" and p[8] == "57"][0]
    ring = [(x, y) for n, x, y, _d in plan.vias if n == "GND"
            and max(abs(x - ep[2]), abs(y - ep[3])) <= rt.EP_HALF + 1.75]
    assert len(ring) >= 4, f"only {len(ring)} GND vias reached the pad"
    for x, y in ring:
        assert hn.rect_dist(x, y, ep[2], ep[3], ep[4], ep[5], ep[6]) \
            >= hn.VIA_DIA / 2, f"via ({x},{y}) is inside the exposed pad"
        assert any(min(math.hypot(s[2] - x, s[3] - y),
                       math.hypot(s[4] - x, s[5] - y)) < 0.01
                   for s in plan.segs if s[0] == "GND"), \
            f"via ({x},{y}) has no stub back to the pad"

def test_via_sizes_all_keep_the_annular_minimum():
    # Every barrel the router may use has to keep JLCPCB's 0.15mm absolute
    # annular ring for 1oz multilayer. A 0.35/0.2 via looks tempting in a
    # tight pocket and is half that -- the ladder must not grow one.
    for dia in rt.GND_VIA_SIZES:
        drill = hn.drill_for(dia)
        assert (dia - drill) / 2 >= 0.1499, \
            f"{dia}mm via on a {drill}mm drill is a {(dia-drill)/2}mm ring"
        assert drill >= 0.2, f"{drill}mm drill is below JLCPCB's standard 0.2"
    assert rt.GND_VIA_SIZES[0] == hn.VIA_DIA, "widest must be the default"
    assert list(rt.GND_VIA_SIZES) == sorted(rt.GND_VIA_SIZES, reverse=True), \
        "sizes must be tried widest first"

def test_plan_via_defaults_to_the_full_barrel():
    # Call sites that do not care pass (net, x, y) and must get 0.6mm.
    b = _mini_board()
    plan = rt.Plan()
    plan.commit(b, [], [("GND", 30.0, 60.0), ("GND", 32.0, 60.0, 0.5)])
    assert plan.vias == [("GND", 30.0, 60.0, hn.VIA_DIA),
                         ("GND", 32.0, 60.0, 0.5)], plan.vias
    assert b.vias[-2:] == plan.vias, "board and plan disagree on via size"
    d = plan.dump()["vias"]
    assert d[0]["diameter_mm"] == hn.VIA_DIA and d[0]["drill_mm"] == 0.3
    assert d[1]["diameter_mm"] == 0.5 and d[1]["drill_mm"] == 0.2

def test_in_pad_sees_the_vias_own_net():
    # The clearance oracle exempts same-net copper by design, so a via would
    # never see a pad on its own net. in_pad is the second opinion that does.
    b = _mini_board()
    obs = hn.Obstacles(b, "GND")
    ep = [p for p in b.pads if p[7] == "U1" and p[8] == "57"][0]
    assert obs.clear(ep[2], ep[3], "B.Cu", 0.3), "oracle changed meaning"
    assert obs.in_pad(ep[2], ep[3], 0.3), "in_pad is blind to a same-net pad"
    # (38, 55) is open board between the key rows -- no pad of any net
    assert not obs.in_pad(38.0, 55.0, 0.3), "in_pad sees a phantom"


# ---------------------------------------------------------- chain driver
def test_route_chain_connects_two_real_pads():
    b = rt.load_board(_unrouted_board()); plan = rt.Plan()
    # R10 pad 1 and R11 pad 1 share RM2_DATA, ~4.5mm apart in the strip
    ok = rt.route_chain(b, plan, "RM2_DATA", [("R10", "1"), ("R11", "1")])
    assert ok and plan.segs and not plan.worklist

def test_route_chain_respects_layer_restriction():
    b = rt.load_board(_unrouted_board()); plan = rt.Plan()
    ok = rt.route_chain(b, plan, "RM2_DATA", [("R10", "1"), ("R11", "1")],
                        layers=["F.Cu"])
    assert ok and plan.segs and not plan.worklist
    assert {s[1] for s in plan.segs} <= {"F.Cu"}

def test_route_chain_failure_lands_on_worklist():
    b = rt.load_board(_unrouted_board()); plan = rt.Plan()
    ok = rt.route_chain(b, plan, "RM2_DATA",
                        [("R10", "1"), (200.0, 200.0, "F.Cu")],
                        margins=(1.0,))
    assert not ok and plan.worklist


# ---------------------------------------------------------- critical phase
def test_phase_critical_closes_its_nets():
    b = rt.load_board(_unrouted_board()); plan = rt.Plan()
    tips = rt.escape_fanout(b, plan)
    rt.phase_critical(b, plan, tips)
    assert not plan.worklist, plan.worklist
    assert rt.usb_skew(plan) <= 0.5, rt.usb_skew(plan)
    # THE honest gate: every routed net is one electrically-connected
    # island (route_chain's weak guarantee cannot vouch for this; the tree
    # at 146b32b had six critical nets silently split at the U1 pin)
    crit = ["XIN", "XOUT", "USB_DP", "USB_DM", "RM2_SCLK", "RM2_DATA",
            "RM2_DOUT", "RM2_NIRQ", "RM2_CS", "RM2_ON", "RUN", "SWCLK",
            "SWDIO", "BOOTSEL", "QSPI_SD0", "QSPI_SD1", "QSPI_SD2",
            "QSPI_SD3", "QSPI_SCLK", "QSPI_SS"]
    # (CC1/CC2 are deliberately partial here -- their stubs/lane/via are
    # committed by critical, the hauls run in phase_power, gated there.)
    assert not rt.split_nets(b, crit), rt.split_nets(b, crit)
    # no segment is narrower than the board's/JLCPCB's 0.09mm legal floor --
    # regression net for the QSPI necked-below-floor bug
    assert min(s[6] for s in plan.segs) >= 0.09, "sub-floor track width"
    # USB (Round B): J1-U4-R14/R15 on F.Cu with no via, one dive via per
    # *_MCU leg, both halves matched
    assert not rt.usb_gate(plan), rt.usb_gate(plan)
    # crystal never left B.Cu and never used a via
    xt = [s for s in plan.segs if s[0] in ("XIN", "XOUT")]
    assert xt and all(s[1] == "B.Cu" for s in xt)
    assert not [v for v in plan.vias if v[0] in ("XIN", "XOUT")]


def test_power_and_matrix_close():
    b = rt.load_board(_unrouted_board()); plan = rt.Plan()
    tips = rt.escape_fanout(b, plan)
    rt.phase_critical(b, plan, tips)
    rt.phase_power(b, plan, tips)
    rt.phase_matrix(b, plan, tips)
    rt.phase_late(b, plan, tips)      # STATUS_LED routes after the matrix
    assert not plan.worklist, plan.worklist
    # power ran wide: at least one VBUS segment at 1.0 and one +3V3 at 0.6
    assert any(s[0] == "VBUS" and s[6] == 1.0 for s in plan.segs)
    assert any(s[0] == "+3V3" and s[6] == 0.6 for s in plan.segs)
    # the honest gates over the whole tree: every routed net one island,
    # nothing under the fab floor, In1.Cu untouched, USB still matched
    nets = (["VBUS", "VSYS", "BAT+", "+3V3", "DVDD", "ADC_AVDD",
             "EN_LDO", "VBAT_SENSE", "PROG", "STAT", "LED_A", "LED2_A",
             "STATUS_LED", "CC1", "CC2"]
            + [f"ROW{r}" for r in range(4)] + [f"COL{c}" for c in range(4)]
            + [f"N_R{r}C{c}" for r in range(4) for c in range(4)])
    assert not rt.split_nets(b, nets), rt.split_nets(b, nets)
    assert min(s[6] for s in plan.segs) >= 0.09
    assert not [s for s in plan.segs if s[1] == "In1.Cu"]
    assert rt.usb_skew(plan) <= 0.5, rt.usb_skew(plan)



# ------------------------------------------------- south face + crystal ----
def _south_nets(b):
    return {int(p[8]): p[0] for p in b.pads
            if p[7] == "U1" and p[8].isdigit()}


def test_south_escapes_are_legal_on_the_fresh_board():
    # Round A: pins 19..26 are hand-laid polylines. _assert_escapes proves
    # each clears every foreign pad, the other escapes, and its own via.
    b = rt.load_board(_unrouted_board())
    nets = _south_nets(b)
    south = {p: s for p, s in rt.SOUTH_ESCAPE.items() if 19 <= p <= 26}
    assert sorted(south) == list(range(19, 27)), sorted(south)
    rt._assert_escapes(b, south, {p: nets[p] for p in south})
    # nothing under the fab floor, nothing in a pad
    for p, (pts, needs_via, *w) in south.items():
        assert (w[0] if w else rt.W_STUB) >= rt.MIN_WIDTH, p
        if needs_via:
            vx, vy = pts[-1]
            assert not hn.Obstacles(b, nets[p]).in_pad(
                vx, vy, hn.VIA_DIA / 2 + 0.05), f"pin {p} via is in a pad"


def test_crystal_is_b_cu_only_no_vias_within_f1():
    import math
    b = rt.load_board(_unrouted_board())
    south = rt.SOUTH_ESCAPE
    def plen(pts):
        return sum(math.hypot(q[0] - p[0], q[1] - p[1])
                   for p, q in zip(pts, pts[1:]))
    assert south[20][1] is False and south[21][1] is False   # no via
    assert plen(south[20][0]) <= rt.CRYSTAL_BUDGET, plen(south[20][0])
    assert plen(south[21][0]) <= rt.CRYSTAL_BUDGET, plen(south[21][0])
    xt, xw = rt.CRYSTAL_XTAL
    assert plen(xt) <= rt.CRYSTAL_BUDGET and xw >= rt.MIN_WIDTH
    # the XTAL run clears everything the south pins left behind
    plan = rt.Plan()
    nets = _south_nets(b)
    sub = {p: s for p, s in south.items() if 19 <= p <= 26}
    rt._assert_escapes(b, sub, {p: nets[p] for p in sub})
    for p, (pts, nv, *w) in sorted(sub.items()):
        plan.commit(b, [(nets[p], "B.Cu", a[0], a[1], c[0], c[1],
                         w[0] if w else rt.W_STUB)
                        for a, c in zip(pts, pts[1:])],
                    [(nets[p], pts[-1][0], pts[-1][1])] if nv else [])
    obs = hn.Obstacles(b, "XOUT_XTAL")
    for (x1, y1), (x2, y2) in zip(xt, xt[1:]):
        n = max(2, int(math.hypot(x2 - x1, y2 - y1) / 0.02))
        assert all(obs.clear(x1 + (x2 - x1) * k / n, y1 + (y2 - y1) * k / n,
                             "B.Cu", xw / 2) for k in range(n + 1)), (x1, y1)


def test_gate_a_new_checks_fire():
    # gate_a_new must flag a via in a pad, a thin track, copper in the
    # keepout, and an acute junction -- the four rework checks.
    b = rt.load_board(_unrouted_board()); plan = rt.Plan()
    pad = [p for p in b.pads if p[7] == "R16" and p[8] == "1"][0]
    plan.commit(b, [("XOUT", "B.Cu", pad[2], pad[3], pad[2] + 1, pad[3], 0.10)],
                [("XOUT", pad[2], pad[3])])
    ko = b.keepouts[0][1]
    plan.commit(b, [("X", "F.Cu", ko[0][0] + 1, ko[0][1] + 1,
                     ko[0][0] + 2, ko[0][1] + 1, 0.15),
                    ("Y", "B.Cu", 40.0, 40.0, 41.0, 40.0, 0.15),
                    ("Y", "B.Cu", 40.0, 40.0, 41.0, 40.2, 0.15)], [])
    msgs = " | ".join(rt.gate_a_new(b, plan))
    for key in ("vias in pads", "under 0.15", "keepout", "acute"):
        assert key in msgs, (key, msgs)


def test_nc_nets_are_not_signals():
    assert not rt._used("") and not rt._used(None)
    assert not rt._used("unconnected-(U1-GPIO12-Pad15)")
    assert rt._used("GND") and rt._used("XIN")


def test_gate_a_green_and_deterministic():
    # the full pipeline (fanout, critical, power, matrix, GND stitching)
    # passes the router's own physics gate, and running it twice yields a
    # byte-identical geometry dump (no RNG, sorted iteration everywhere)
    import json as _json
    b1, p1 = rt.compute(rt.load_board(_unrouted_board()))
    fails = rt.gate_a(b1, p1)
    assert not fails, fails
    # GND stitching happened at scale: one via per SMD GND pad or cluster
    gnd_vias = [v for v in p1.vias if v[0] == "GND"]
    assert len(gnd_vias) >= 40, len(gnd_vias)
    b2, p2 = rt.compute(rt.load_board(_unrouted_board()))
    assert (_json.dumps(p1.dump(), sort_keys=True)
            == _json.dumps(p2.dump(), sort_keys=True)), "non-deterministic"

# ---- mini-only circuit and rework checks (generate_macropad_mini) ----------
def _gm_hash():
    import hashlib
    # gm numbers UUIDs from module-level counters; start each hash from 0 so
    # two hashes in one process are comparable, and put the counters back.
    saved = (gm._ctr[0], gm._pwr_ctr[0])
    gm._ctr[0] = gm._pwr_ctr[0] = 0
    gm.FPBOX.clear()
    try:
        t = (gm.build_schematic() + gm.build_pcb() + gm.build_pro()
             + gm.build_dru(0.15))
    finally:
        gm.FPBOX.clear()
        gm._ctr[0], gm._pwr_ctr[0] = saved
    return hashlib.sha256(t.encode()).hexdigest()

def test_mini_nets_restores_gm_tables():
    before = (gm.NETS, gm.NETI, gm.ROWN, gm.COLN, gm.KEYNET)
    h0 = _gm_hash()
    with mini.mini_nets():
        assert "VREG_VIN" not in gm.NETS and "XOUT_XTAL" in gm.NETS
        assert gm.NETI["USB_DM_MCU"] == gm.NETS.index("USB_DM_MCU")
        assert gm.NETS is not before[0]
    after = (gm.NETS, gm.NETI, gm.ROWN, gm.COLN, gm.KEYNET)
    assert all(a is b for a, b in zip(before, after)), "gm tables not restored"
    assert "VREG_VIN" in gm.NETS
    assert _gm_hash() == h0, "gm output changed across mini_nets()"

def _mini_fps():
    import io, contextlib
    gm.FPBOX.clear()
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            mini.build_pcb()
        return list(mini.build_pcb.last_fps)
    finally:
        gm.FPBOX.clear()

def test_rm2_keepout_slab_and_pad_check():
    assert mini.rm2_keepout() == (50.25, 0.0, 76.5, 5.5), mini.rm2_keepout()
    fps = _mini_fps()
    assert "no pad but U6" in mini.check_keepout_pads(fps)
    # a resistor dropped into the slab (the old R10 spot) must be caught
    bad = gm.fp_0603("R10", "470", 55.5, 4.0, 0, None, "RM2_DATA", "RM2_DOUT")
    try:
        mini.check_keepout_pads(fps + [bad])
    except AssertionError as e:
        assert "R10" in str(e), e
        return
    raise AssertionError("a pad inside the RM2 keepout was not caught")

def test_keepout_zone_is_a_four_layer_rule_area():
    z = mini.keepout_zone()
    assert '(layers "F.Cu" "In1.Cu" "In2.Cu" "B.Cu")' in z
    assert "(tracks not_allowed)" in z and "(vias not_allowed)" in z
    assert "(copperpour not_allowed)" in z
    import tempfile, os
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "k.kicad_pcb")
        open(path, "w").write("(kicad_pcb\n" + z + ")\n")
        ko = hn.Board(path).keepouts
    assert ko == [(("F.Cu", "In1.Cu", "In2.Cu", "B.Cu"),
                   [(50.25, 0.0), (76.5, 0.0), (76.5, 5.5), (50.25, 5.5)])], ko

def test_decap_table_covers_every_supply_pin():
    rows = mini.decap_table(_mini_fps())
    pins = {r[0] for r in rows}
    assert pins == {"U1.%d" % n for n in (1, 10, 22, 23, 33, 42, 43, 44, 45,
                                         48, 49, 50)} | {"U6.14", "U6.16"}, pins
    d = {r[0]: r[4] for r in rows}
    assert d["U1.33"] < 1.0 and d["U1.1"] < 1.5 and d["U1.10"] < 1.5, d
    assert d["U6.14"] < 1.5 and d["U6.16"] < 1.5, d
    dedicated = {c: mm for c, _p, mm in mini.dedicated_table(_mini_fps())}
    # placement priority: C11 nearest of the north-face caps, then C10, C12, C18
    assert dedicated["C11"] <= dedicated["C10"] <= dedicated["C12"] \
        <= dedicated["C18"], dedicated

def test_mini_pro_and_dru():
    import json
    d = json.loads(mini.build_pro_mini())["board"]["design_settings"]
    assert d["rule_severities"] == {"lib_footprint_mismatch": "ignore"}
    assert d["rules"]["min_track_width"] == 0.15
    dru = mini.build_dru_mini()
    assert dru.startswith(gm.build_dru(0.15))
    assert "min_resolved_spokes 1" in dru and "courtyard_clearance" in dru

def test_every_footprint_carries_fields_and_dnp():
    import re
    fps = _mini_fps()
    by_ref = {re.search(r'\(property "Reference" "([^"]+)"', f).group(1): f
              for f in fps}
    for ref in ("U6", "SW1", "SW16"):
        assert "dnp" in re.search(r"\(attr ([^)]*)\)", by_ref[ref]).group(1), ref
    assert "dnp" not in re.search(r"\(attr ([^)]*)\)", by_ref["U1"]).group(1)
    for ref, f in by_ref.items():
        assert '(property "LCSC"' in f or ref.startswith("H"), ref


TESTS = [
    ("pack_row: eastward", test_pack_row_eastward),
    ("pack_row: westward", test_pack_row_westward),
    ("pack_row: custom gap", test_pack_row_custom_gap),
    ("pack_row: empty", test_pack_row_empty),
    ("mini: bands clear the sockets", test_board_and_bands_agree_with_the_key_field),
    ("mini: row inset fits a SOT-23-5", test_row_inset_fits_the_tallest_band_part),
    ("mini: board holds the field", test_board_holds_the_switch_field),
    ("parens: balanced", test_parens_balanced),
    ("parens: quote aware", test_parens_quote_aware),
    ("parens: unbalanced raises", test_parens_unbalanced_raises),
    ("parens: negative depth raises", test_parens_negative_depth_raises),
    ("side: helpers", test_side_helpers),
    ("side: 0603 front unchanged", test_0603_front_unchanged),
    ("side: 0603 back flips", test_0603_back_flips_layers_and_x),
    ("side: flash8 back mirrors", test_flash8_back_mirrors_pin1_marker),
    ("side: rp2040 back mirrors", test_rp2040_back_mirrors_pin1_and_sides),
    ("side: sot23-5 back mirrors", test_sot23_5_back_mirrors),
    ("side: back model not double-flipped", test_back_model_not_double_flipped),
    ("side: sot23 back mirrors", test_sot23_back_mirrors),
    ("side: crystal back mirrors", test_crystal_back_mirrors),
    ("side: swd header back swaps layers", test_swd_header_back_swaps_layers_only),
    ("rm2: default unchanged", test_rm2_default_unchanged),
    ("rm2: rotated 270", test_rm2_rotated_270),
    ("rm2: keepout text angle", test_rm2_keepout_text_follows_rotation),
    ("check: socket obstacles", test_socket_obstacles_shape),
    ("check: socket housing modelled", test_socket_obstacles_include_the_plastic_housing),
    ("check: obstacles derived from fp_gateron", test_socket_obstacles_come_from_fp_gateron),
    ("check: back clearance ok", test_back_clearance_passes_for_a_band_part),
    ("check: back clearance catches", test_back_clearance_catches_a_socket_collision),
    ("check: catches a part under the housing", test_back_clearance_catches_a_part_under_the_housing),
    ("check: NPTH checked on the front too", test_back_clearance_checks_thru_holes_on_the_front_too),
    ("check: back-only features skip front", test_back_clearance_ignores_back_only_features_for_a_front_part),
    ("check: back clearance skips matrix", test_back_clearance_ignores_the_matrix_itself),
    ("holes: clear every switch body", test_mounting_holes_clear_every_switch_body),
    ("holes: catches one under a switch", test_hole_clearance_catches_a_hole_under_a_switch),
    ("holes: real positions pass", test_hole_clearance_passes_for_the_real_positions),
    ("holes: catches a band part in the seat", test_hole_clearance_catches_a_hole_on_a_band_part),
    ("holes: the real board places four", test_the_real_board_places_four_usable_holes),
    ("check: cell catches tall part", test_cell_clearance_catches_a_tall_part_in_the_cell),
    ("check: cell allows outside", test_cell_clearance_allows_a_tall_part_outside),
    ("check: groups allow overlap", test_blocks_grouped_allows_cross_group_overlap),
    ("check: groups catch homeless", test_blocks_grouped_catches_a_homeless_part),
    ("check: on-board catches edge", test_on_board_catches_copper_past_the_edge),
    ("check: on-board passes inside", test_on_board_passes_for_an_interior_part),
    ("check: on-board rotated part", test_on_board_handles_a_rotated_footprint),
    ("check: on-board rotated over edge", test_on_board_catches_a_rotated_part_over_the_edge),
    ("check: on-board swaps extents", test_on_board_swaps_pad_extents_when_rotated),
    ("check: expected-overlap rule", test_expected_overlap_mini),
    ("engine: NPTH blocks all layers", test_npth_blocks_every_copper_layer),
    ("engine: via clears all layers", test_via_clearance_checked_on_all_layers),
    ("phase: prune peels a twig", test_phase_prune_peels_a_twig_but_keeps_the_route),
    ("phase: prune spares poured nets", test_phase_prune_leaves_poured_nets_alone),
    ("phase: prune drops a one-sided via", test_phase_prune_drops_a_via_left_on_one_layer),
    ("engine: straighten keeps needed corners", test_straighten_keeps_only_the_corners_it_needs),
    ("engine: chord_clear sees between ends", test_chord_clear_sees_what_a_point_check_would_miss),
    ("phase: smooth straightens a staircase", test_phase_smooth_straightens_a_staircase_and_keeps_its_ends),
    ("engine: allowed_layers excludes stepping", test_allowed_layers_excludes_in1_from_stepping),
    ("engine: allowed_layers default", test_allowed_layers_default_is_all_four),
    ("engine: allowed_layers via landing", test_allowed_layers_via_never_lands_on_in1),
    ("router: refuses routed board", test_router_refuses_a_routed_board),
    ("router: pad_pts", test_pad_pts_finds_u1_usb),
    ("router: plan commit feeds obstacles", test_plan_commit_feeds_obstacles),
    ("router: dump deterministic + MCP-shaped", test_dump_is_deterministic_and_mcp_shaped),
    ("fanout: 42 stubs two ranks", test_fanout_produces_42_stubs_two_ranks),
    ("fanout: stubs clear neighbours", test_fanout_stub_clears_neighbour_pads),
    ("fanout: EP grounded from outside", test_ep_is_grounded_from_outside_the_pad),
    ("engine: via sizes keep annular min", test_via_sizes_all_keep_the_annular_minimum),
    ("plan: via size defaults + dump", test_plan_via_defaults_to_the_full_barrel),
    ("engine: in_pad sees own-net pads", test_in_pad_sees_the_vias_own_net),
    ("driver: chain connects pads", test_route_chain_connects_two_real_pads),
    ("driver: layer restriction", test_route_chain_respects_layer_restriction),
    ("driver: failure -> worklist", test_route_chain_failure_lands_on_worklist),
    ("phase: critical closes its nets", test_phase_critical_closes_its_nets),
    ("phase: power and matrix close", test_power_and_matrix_close),
    ("router: south escapes legal on the fresh board",
     test_south_escapes_are_legal_on_the_fresh_board),
    ("router: crystal B.Cu only, no vias, within F1",
     test_crystal_is_b_cu_only_no_vias_within_f1),
    ("router: gate A new checks fire", test_gate_a_new_checks_fire),
    ("router: NC nets are not signals", test_nc_nets_are_not_signals),
    ("gate A: green + deterministic", test_gate_a_green_and_deterministic),
    ("mini: mini_nets restores gm tables", test_mini_nets_restores_gm_tables),
    ("mini: RM2 keepout slab + pad check", test_rm2_keepout_slab_and_pad_check),
    ("mini: keepout zone parses (4 layers)", test_keepout_zone_is_a_four_layer_rule_area),
    ("mini: decap table covers supply pins", test_decap_table_covers_every_supply_pin),
    ("mini: pro + dru deltas", test_mini_pro_and_dru),
    ("mini: fields + DNP on every footprint", test_every_footprint_carries_fields_and_dnp),
]

if __name__ == "__main__":
    for name, fn in TESTS:
        check(name, fn)
    print(f"\n{len(TESTS) - len(FAILURES)}/{len(TESTS)} passed")
    sys.exit(1 if FAILURES else 0)


# ------------------------------------------------- Round B: east / N / USB --
def test_east_escape_plan_is_legal_and_has_no_wall_crossings():
    # escape_fanout asserts every east polyline and via against the real
    # board (pairwise too); the plan must also leave pin 1 open (+3V3 north)
    # and dive five pins INSIDE the package, one per 0.8mm
    b = rt.load_board(_unrouted_board()); plan = rt.Plan()
    tips = rt.escape_fanout(b, plan)            # raises on any illegal escape
    P = rt.east_escape_plan()
    assert sorted(P) == list(range(1, 12))
    assert [p for p, (pts, v) in P.items() if not v] == [1]
    inside = sorted(p for p, (pts, v) in P.items() if pts[-1][0] == rt.EAST_IN_X)
    assert inside == [2, 4, 6, 8, 10], inside
    # the two cap tie vias carry stubs into both pads (no via in a pad)
    assert not hn.vias_in_pads(b)


def test_widths_in_round_b_faces_are_at_the_floor():
    b = rt.load_board(_unrouted_board()); plan = rt.Plan()
    rt.escape_fanout(b, plan)
    thin = [s for s in plan.segs if s[6] < rt.MIN_WIDTH - 1e-9]
    assert not thin, thin[:4]


def test_dvdd_is_one_island_after_fanout():
    # pins 23/45/50 and C11/C13 are one fanout-committed tree (only the
    # east cap C12 joins later). _tree_pts merges by physical touch, the
    # same rule the connectivity gate uses.
    b = rt.load_board(_unrouted_board()); plan = rt.Plan()
    rt.escape_fanout(b, plan)
    tree = rt._tree_pts(b, "DVDD", "C11", "1")
    for ref, pad in (("U1", "23"), ("U1", "45"), ("U1", "50"),
                     ("C13", "1")):
        p = [q for q in b.pads if q[7] == ref and q[8] == pad][0]
        assert any(L in p[1] and hn.pad_hit(p, x, y, L, slack=0.1)
                   for (x, y, L) in tree), (ref, pad)
    c12 = [q for q in b.pads if q[7] == "C12" and q[8] == "1"][0]
    assert not any(hn.pad_hit(c12, x, y, L, slack=0.1)
                   for (x, y, L) in tree), "C12 joins later, in phase_power"


def test_vreg_vin_lane_is_gone_and_pin44_is_3v3():
    b = rt.load_board(_unrouted_board()); plan = rt.Plan()
    rt.escape_fanout(b, plan)
    assert not [s for s in plan.segs if s[0] == "VREG_VIN"]
    p44 = [p for p in b.pads if p[7] == "U1" and p[8] == "44"][0]
    assert p44[0] == "+3V3"


def test_usb_gate_fires():
    b = rt.load_board(_unrouted_board()); plan = rt.Plan()
    plan.commit(b, [("USB_DP", "B.Cu", 10, 10, 11, 10, 0.15),
                    ("USB_DM", "F.Cu", 10, 12, 20, 12, 0.15)],
                [("USB_DP", 10, 10), ("USB_DP_MCU", 12, 12),
                 ("USB_DP_MCU", 14, 14)])
    msg = " | ".join(rt.usb_gate(plan))
    for key in ("USB_DP has 1 via", "off F.Cu", "USB_DP_MCU has 2 vias",
                "USB_DM_MCU has 0 vias", "skew"):
        assert key in msg, (key, msg)


def test_usb_legs_after_critical():
    b = rt.load_board(_unrouted_board()); plan = rt.Plan()
    tips = rt.escape_fanout(b, plan)
    rt.phase_critical(b, plan, tips)
    assert not rt.usb_gate(plan), rt.usb_gate(plan)
    for n in ("USB_DP", "USB_DM"):
        assert not [v for v in plan.vias if v[0] == n]
    for n, r in (("USB_DP_MCU", "R14"), ("USB_DM_MCU", "R15")):
        assert len([v for v in plan.vias if v[0] == n]) == 1
        assert [s for s in plan.segs if s[0] == n and s[1] == "F.Cu"]
    sk = rt.usb_skews(plan)
    assert max(sk) <= 0.5, sk


def test_phase_smooth_leaves_usb_alone():
    assert {"USB_DM", "USB_DP", "USB_DM_MCU", "USB_DP_MCU"} <= rt.SMOOTH_EXCLUDE


def test_ep_gate_counts_vias_on_stubs():
    b = rt.load_board(_unrouted_board()); plan = rt.Plan()
    rt.escape_fanout(b, plan)
    assert not rt.ep_gate(b, plan)
    empty = rt.Plan()
    assert "only 0 GND vias" in " ".join(rt.ep_gate(b, empty))
