#!/usr/bin/env python3
"""Tests for mini_footprints.py. Plain asserts; run `python3 -B test_mini_footprints.py`.

The byte-identity tests must run before generate_macropad_mini is imported
(importing it retargets gm.PROJ/PRJDIR), so they come first in TESTS.
"""
import hashlib
import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import generate_macropad as gm          # noqa: E402
import mini_footprints as mf            # noqa: E402
import mini_parts                       # noqa: E402

EXPECT = (486269,
          "c3b6c0a73de0d4c6531e2ac2619e9d469ef9a0bfdfe20ec6113861d72180200b")
OFFICIAL = os.path.join(os.path.dirname(os.path.abspath(__file__)), "docs",
                        "reference", "rm2", "rpi_rmc20452t.kicad_mod")

PAD_RE = re.compile(r'\(pad "([^"]*)" (\w+) (\w+) \(at ([-\d.]+) ([-\d.]+)'
                    r'(?: ([-\d.]+))?\) \(size ([-\d.]+) ([-\d.]+)\)'
                    r'(?: \(drill [-\d.]+\))? \(layers ([^)]*)\)(?: (\(net [^)]*\)))?')


def gm_hash():
    gm._ctr[0] = 0
    gm.FPBOX.clear()
    t = (gm.build_schematic() + gm.build_pcb() + gm.build_pro()
         + gm.build_dru(0.15))
    return len(t), hashlib.sha256(t.encode()).hexdigest()


def pads(fp):
    out = {}
    for m in PAD_RE.finditer(fp):
        out.setdefault(m.group(1), []).append(m)
    return out


def test_byte_identity_in_process():
    before = gm_hash()
    assert before == EXPECT, before
    with mf.lib_overrides():
        assert gm.fp_rm2 is mf.fp_rm2_mini
        for n in ("fp_gateron", "fp_crystal_smd", "fp_hole", "fp_rm2",
                  "fp_btn6mm", "fp_jst_sh"):
            assert getattr(gm, n) is not mf._ORIG[n], n
        # build something under the override so the UUID counter moves
        gm.fp_rm2("U6", 1, 2, None, rot=270)
    for n, f in mf._ORIG.items():
        assert getattr(gm, n) is f, n
    after = gm_hash()
    assert after == EXPECT, after


def test_byte_identity_fresh_process():
    code = ("import hashlib,generate_macropad as gm; gm.FPBOX.clear(); "
            "t=gm.build_schematic()+gm.build_pcb()+gm.build_pro()+"
            "gm.build_dru(0.15); print(len(t), hashlib.sha256("
            "t.encode()).hexdigest())")
    out = subprocess.run([sys.executable, "-B", "-c", code], cwd=HERE,
                         capture_output=True, text=True, check=True).stdout
    assert out.split()[-2:] == [str(EXPECT[0]), EXPECT[1]], out


def _xtal(side, rot=0):
    return mf.fp_crystal_3225_4p("Y1", "12MHz", 10, 20, rot, None,
                                 "XIN", "XOUT", side=side)


def test_crystal_front():
    fp = _xtal("F")
    p = pads(fp)
    assert sorted(p, key=int) == ["1", "2", "3", "4"]
    want = {"1": (-1.1, 0.85, "XIN"), "2": (1.1, 0.85, "GND"),
            "3": (1.1, -0.85, "XOUT"), "4": (-1.1, -0.85, "GND")}
    for num, (x, y, n) in want.items():
        m = p[num][0]
        assert (float(m.group(4)), float(m.group(5))) == (x, y), num
        assert (m.group(7), m.group(8)) == ("1.4", "1.2")
        assert m.group(3) == "roundrect"
        assert f'"{n}"' in m.group(10), (num, m.group(10))
        assert '"F.Cu" "F.Paste" "F.Mask"' == m.group(9)
    assert "roundrect_rratio 0.208333" in fp
    assert '(layer "F.CrtYd")' in fp and "(start -2.1 -1.75) (end 2.1 1.75)" in fp
    assert "(start -1.6 -1.25) (end 1.6 1.25)" in fp and '"F.Fab"' in fp
    assert 'F.SilkS' in fp and "Crystal_SMD_3225-4Pin_3.2x2.5mm.step" in fp
    assert fp.startswith('  (footprint "kbd:XTAL_3225" (layer "F.Cu")')


def test_crystal_back_mirrored():
    fp = _xtal("B", rot=90)
    p = pads(fp)
    want = {"1": (1.1, 0.85), "2": (-1.1, 0.85), "3": (-1.1, -0.85),
            "4": (1.1, -0.85)}
    for num, (x, y) in want.items():
        m = p[num][0]
        assert (float(m.group(4)), float(m.group(5))) == (x, y), num
        assert float(m.group(6)) == 270.0            # _sr(B, 90)
        assert m.group(9) == '"B.Cu" "B.Paste" "B.Mask"'
    assert '(layer "B.CrtYd")' in fp and '(layer "B.Fab")' in fp
    assert '(layer "B.SilkS")' in fp and "F.SilkS" not in fp.split(
        '(model')[0].split('(attr')[1]
    assert '(footprint "kbd:XTAL_3225" (layer "B.Cu")' in fp
    # pin-1 silk L is mirrored to the +X side
    assert "(start 2.06 -1.71) (end 2.06 1.71)" in fp
    # library variant carries no nets
    lib = mf._crystal_lib("REF**", "XTAL", 0, 0, 0, None, None, None)
    assert "(net " not in lib


def _official_pads():
    txt = open(OFFICIAL).read()
    out = {}
    for m in re.finditer(r'\(pad "(\d+)" smd rect\s+\(at ([-\d.]+) ([-\d.]+)'
                         r'(?: ([-\d.]+))?\)\s+\(size ([-\d.]+) ([-\d.]+)\)',
                         txt):
        num, x, y, r, w, h = m.groups()
        w, h = float(w), float(h)
        if r and float(r) % 180 == 90:
            w, h = h, w
        out[num] = (float(x), float(y), w, h)
    return out


def test_rm2_matches_official():
    off = _official_pads()
    assert len(off) == 21
    fp = mf.fp_rm2_mini("U6", 68, 8.75, None, rot=0)
    p = pads(fp)
    assert len(p) == 21
    for num, (ox, oy, ow, oh) in off.items():
        m = p[num][0]
        lx, ly = float(m.group(4)), float(m.group(5))
        sx, sy = float(m.group(7)), float(m.group(8))
        # gm frame (lx, ly) = (y_off, -x_off) -> official (x, y) = (-ly, lx)
        assert abs(-ly - ox) < 1e-9 and abs(lx - oy) < 1e-9, (num, lx, ly)
        # official size is in its own frame (x wide, y tall) after rotation
        assert abs(sy - ow) < 1e-9 and abs(sx - oh) < 1e-9, (num, sx, sy)
    # pin 1 is on the +ly side (west side on the board at rot 270) and pin 1
    # is the pad nearest the antenna edge (smallest lx)
    assert all(float(p["1"][0].group(5)) > 0 for _ in [0])
    assert float(p["1"][0].group(4)) == min(
        float(p[str(n)][0].group(4)) for n in range(1, 8))
    # numbering runs counter-clockwise: 1..7 on +ly, 8..14 on +lx, 15..21 on -ly
    assert all(float(p[str(n)][0].group(5)) > 0 for n in range(1, 8))
    assert all(float(p[str(n)][0].group(4)) > 0 for n in range(8, 15))
    assert all(float(p[str(n)][0].group(5)) < 0 for n in range(15, 22))
    # board frame at rot 270: pad 1 lands at (61.25, 6.20) per rm2_geometry.md
    lx, ly = -2.55, 6.75
    import math
    r = math.radians(270)
    bx = 68 + lx * math.cos(r) + ly * math.sin(r)
    by = 8.75 - lx * math.sin(r) + ly * math.cos(r)
    assert abs(bx - 61.25) < 1e-9 and abs(by - 6.20) < 1e-9, (bx, by)


def test_rm2_nets_by_pin_number():
    fp = mf.fp_rm2_mini("U6", 68, 8.75, None, rot=270, ref_at=(0, 0),
                        val_at=(0, 0), keepout_text=False)
    p = pads(fp)
    want = {pin: ("GND" if pin in gm.RM2_GND_PINS else d)
            for pin, _x, _y, d in gm.RM2_PADS}
    for pin, n in want.items():
        net = p[str(pin)][0].group(10)
        if n is None:
            assert not net, (pin, net)
        else:
            assert f'"{n}"' in net, (pin, n, net)
    assert "RF KEEPOUT" not in fp
    assert "RF KEEPOUT" in mf.fp_rm2_mini("U6", 0, 0, None)
    # courtyard encloses pad copper (lx -8.25..8.75, ly +-7.75)
    m = re.search(r'F\.CrtYd.*', fp)
    assert "(start -8.55 -8.05) (end 9.05 8.05)" in fp
    assert "(start -8.25 -7.25) (end 8.25 7.25)" in fp      # body, Fab
    # pad rotation carries the footprint rotation, like gm
    assert float(p["1"][0].group(6)) == 270.0


def test_gateron_courtyard():
    fp = gm.fp_gateron("SW1", 0, 0, "+3V3", "VBUS", None)
    assert fp.count('(layer "B.CrtYd")') == 1 and "fp_rect" in fp
    uid = re.search(r'\(fp_rect \(start -9\.7 -7\.5\).*?\(layer "B\.CrtYd"\) '
                    r'\(uuid "([^"]+)"\)', fp).group(1)
    new = mf.gateron_courtyard(fp)
    assert "(start -9.7 -7.5) (end 7.9 7.5)" not in new
    assert ("(fp_poly (pts (xy -2.85 -2.85) (xy 2.85 -2.85) (xy 2.85 2.2) "
            "(xy 8 2.2) (xy 8 8.25) (xy -9.8 8.25) (xy -9.8 2.2) "
            "(xy -2.85 2.2))") in new
    assert f'(layer "B.CrtYd") (uuid "{uid}")' in new
    assert new.count('(layer "B.CrtYd")') == 1
    assert new.count("(fp_poly") == 1
    # F.CrtYd untouched
    assert '(layer "F.CrtYd")' in new
    # second application must fail loudly (no rect left)
    try:
        mf.gateron_courtyard(new)
    except AssertionError:
        pass
    else:
        raise AssertionError("expected AssertionError")


def test_0603_silk_trimmed_and_full_size_untouched():
    mini = mf.fp_0603_mini("R1", "1k", 0, 0, 0, None, "+3V3", "GND", led=True, side="B")
    full = gm.fp_0603("R1", "1k", 0, 0, 0, None, "+3V3", "GND", led=True, side="B")
    assert "(start -1.3 -0.75) (end 1.3 -0.75)" in mini
    assert "(start -1.3 0.75) (end 1.3 0.75)" in mini
    assert "1.48" in full and "1.48" not in mini
    assert "(start -1.6 -0.75)" in mini or "(start 1.6 -0.75)" in mini  # LED bar stays


def test_hole_attrs():
    fp = mf.fp_hole_mini("H1", 5, 5)
    assert "(attr board_only exclude_from_pos_files exclude_from_bom)" in fp
    assert fp.count("(attr ") == 1


def test_fields_and_value():
    fp = gm.fp_0603("R14", "27", 1, 2, 0, None, "+3V3", "VBUS")
    out = mf.with_fields(fp, "R14")
    p = mini_parts.PARTS["R14"]
    assert f'(property "Value" "{p.value}"' in out
    for key, val in mini_parts.fields("R14").items():
        assert val
        want = (f'(property "{key}" "{val}" (at 0 0 0) (layer "F.Fab") '
                f'(hide yes) (uuid "{gm.U("fpfield", "R14", key)}")')
        assert want in out, key
    # same formatting as the Description property, placed right after it
    assert out.index('(property "Description"') < out.index('(property "MPN"')
    assert out.index('(property "MPN"') < out.index("(attr ")
    # back-side layer is followed
    d = mf.with_fields(gm.fp_diode("D1", 0, 0, 0, "+3V3", "VBUS", None), "D1")
    assert '(property "LCSC" "C81598" (at 0 0 0) (layer "B.Fab")' in d
    # empty values are skipped (DNP parts have no LCSC)
    sw = mf.with_fields(gm.fp_gateron("SW1", 0, 0, "+3V3", "VBUS", None), "SW1")
    assert '(property "MPN" "KS-2P02B01-02"' in sw
    assert '(property "LCSC"' not in sw
    assert '(property "Manufacturer" "Gateron"' in sw
    assert '(property "Value" "KS-2P02B01-02"' in sw
    h = mf.with_fields(mf.fp_hole_mini("H1", 0, 0), "H1")
    assert '(property "MPN"' not in h and '(property "Value" "M2"' in h


def test_dnp_strips_paste():
    for fp in (gm.fp_gateron("SW1", 0, 0, "+3V3", "VBUS", None),
               mf.fp_rm2_mini("U6", 0, 0, None)):
        out = mf.dnp(fp)
        assert "Paste" not in re.sub(r'\(fp_[a-z]+.*', '', "\n".join(
            l for l in out.split("\n") if l.lstrip().startswith("(pad ")))
        assert not any("Paste" in l for l in out.split("\n")
                       if l.lstrip().startswith("(pad "))
        assert "(attr smd dnp)" in out
        assert out.count("(pad ") == fp.count("(pad ")
        assert mf.dnp(out) == out                      # idempotent
    # mixed thru-hole attrs keep their tokens
    sw = mf.dnp(gm.fp_btn6mm("SW18", "RESET", 0, 0, 0, None, None, None))
    assert "(attr through_hole dnp)" in sw


def test_btn6mm_offset():
    gm._ctr[0] = 0
    fp = mf.fp_btn6mm_mini("SW18", "RESET", 1, 2, 0, None, "+3V3", "VBUS")
    gm._ctr[0] = 0
    ref = gm.fp_btn6mm("SW18", "RESET", 1, 2, 0, None, "+3V3", "VBUS")
    gm._ctr[0] = 0
    assert "(offset (xyz -3.25 2.25 0))" in fp
    assert fp.replace("(offset (xyz -3.25 2.25 0))",
                      "(offset (xyz 0 0 0))") == ref


def test_jst_value():
    fp = mf.fp_jst_sh_mini("J2", 0, 0, 0, None, "+3V3", "VBUS")
    assert '(property "Value" "JST-SH-2 SM02B"' in fp
    assert "Battery JST-SH" not in fp


def test_socket_features_with_wrapped_gateron():
    import generate_macropad_mini as mini        # noqa: E402 (late on purpose)
    assert len(mini._socket_features()) == 6
    with mf.lib_overrides():
        assert len(mini._socket_features()) == 6
    assert len(mini._socket_features()) == 6


def test_export_libs_under_override():
    import generate_macropad_mini as mini
    old = (gm.PRJDIR, gm.check_schematic)
    with tempfile.TemporaryDirectory() as d:
        gm.PRJDIR = d
        gm.check_schematic = lambda *a, **k: "ok"
        try:
            with mf.lib_overrides():
                gm.export_libs()
        finally:
            gm.PRJDIR, gm.check_schematic = old
        pretty = os.path.join(d, "kbd.pretty")
        x = open(os.path.join(pretty, "XTAL_3225.kicad_mod")).read()
        assert x.count('(pad "') == 4 and "(net " not in x
        r = open(os.path.join(pretty, "RM2_RADIO_MODULE_2.kicad_mod")).read()
        assert r.count('(pad "') == 21 and "(size 1 2)" in r
        g = open(os.path.join(pretty, "SW_Gateron_KS33_HS.kicad_mod")).read()
        assert "fp_poly" in g
        h = open(os.path.join(pretty, "MountingHole_M2.kicad_mod")).read()
        assert "board_only" in h
        b = open(os.path.join(pretty, "SW_PUSH_6mm_THT.kicad_mod")).read()
        assert "(xyz -3.25 2.25 0)" in b
    for n, f in mf._ORIG.items():
        assert getattr(gm, n) is f, n


TESTS = [
    test_byte_identity_in_process,
    test_byte_identity_fresh_process,
    test_crystal_front,
    test_crystal_back_mirrored,
    test_rm2_matches_official,
    test_rm2_nets_by_pin_number,
    test_gateron_courtyard,
    test_0603_silk_trimmed_and_full_size_untouched,
    test_hole_attrs,
    test_fields_and_value,
    test_dnp_strips_paste,
    test_btn6mm_offset,
    test_jst_value,
    test_socket_features_with_wrapped_gateron,
    test_export_libs_under_override,
]


if __name__ == "__main__":
    failed = 0
    for t in TESTS:
        try:
            t()
            print("PASS", t.__name__)
        except Exception as e:                      # noqa: BLE001
            failed += 1
            import traceback
            print("FAIL", t.__name__, repr(e))
            traceback.print_exc()
    print(f"{len(TESTS) - failed}/{len(TESTS)} passed")
    sys.exit(1 if failed else 0)
