#!/usr/bin/env python3
"""Unit tests for export_fab_mini.py (no kicad-cli needed)."""
import sys

import export_fab_mini as f


def test_rotation_top():
    assert f.jlc_rotation("R1", "RC_0603", "top", 90) == (0, 90)
    assert f.jlc_rotation("Q1", "SOT-23", "top", 90) == (180, 270)
    assert f.jlc_rotation("Q1", "kbd:SOT-23", "top", 270) == (180, 90)
    assert f.jlc_rotation("U1", "RP2040_QFN56", "top", 0)[1] == 270 % 360


def test_rotation_bottom():
    # bottom mirrors: (180 - rot) + offset
    assert f.jlc_rotation("C1", "RC_0603", "bottom", 0) == (0, 180)
    assert f.jlc_rotation("C1", "RC_0603", "bottom", 90) == (0, 90)
    assert f.jlc_rotation("D1", "D_SOD-123_Back", "bottom", 0) == (180, 0)
    assert f.jlc_rotation("U3", "SOT-23-5", "bottom", 270) == (180, 90)


def test_rotation_unknown_and_per_side():
    assert f.jlc_rotation("X1", "NO_SUCH_FP", "top", 45) == (0, 45)
    f.ROT_OFFSET["_T"] = {"top": 90, "bottom": 270}
    try:
        assert f.jlc_rotation("X", "_T", "top", 0) == (90, 90)
        assert f.jlc_rotation("X", "_T", "bottom", 0) == (270, 90)
    finally:
        del f.ROT_OFFSET["_T"]
    try:
        f.jlc_rotation("X", "RC_0603", "left", 0)
        assert False
    except f.FabError:
        pass


def test_bom_grouping():
    rows = [dict(ref=r, value=v, footprint="RC_0603", lcsc=l, dnp="")
            for r, v, l in [("C10", "1u", "C1"), ("C2", "1u", "C1"),
                            ("C3", "1u", "C9"), ("R1", "10k", "C2")]]
    g = f.group_bom(rows)
    assert len(g) == 3
    first = [x for x in g if x["Comment"] == "1u" and x["LCSC Part #"] == "C1"][0]
    assert first["Designator"] == "C2,C10"


def test_set_check():
    f.check_sets(["C1", "R2"], ["R2", "C1"])
    try:
        f.check_sets(["C1", "H1"], ["C1", "R2"])
        assert False
    except f.FabError as e:
        assert "H1" in str(e) and "R2" in str(e)


def test_cpl_filtering():
    raw = [dict(Ref="C1", Val="1u", Package="RC_0603", PosX="1", PosY="2", Rot="0", Side="bottom"),
           dict(Ref="H1", Val="", Package="MountingHole_M2", PosX="1", PosY="2", Rot="0", Side="top"),
           dict(Ref="U6", Val="", Package="RM2_RADIO_MODULE_2", PosX="1", PosY="2", Rot="0", Side="top"),
           dict(Ref="Q1", Val="", Package="SOT-23", PosX="1", PosY="2", Rot="90", Side="top")]
    cpl, review = f.build_cpl(raw, {"U6"})
    assert [c["Designator"] for c in cpl] == ["C1", "Q1"]
    assert cpl[0]["Layer"] == "Bottom" and cpl[0]["Rotation"] == "180"
    assert cpl[1]["Rotation"] == "270"


class P:
    def __init__(self, value, lcsc="C1", dnp=False):
        self.value, self.lcsc, self.dnp = value, lcsc, dnp


class M:
    PARTS = {"C1": P("1u"), "U6": P("RM2", "", True), "H1": P("", "")}
    DNP_REFS = {"U6"}
    BOARD_ONLY = {"H1"}


def test_cross_check():
    ok = [dict(ref="C1", value="1u", footprint="x", lcsc="C1", dnp="")]
    assert f.cross_check(ok, M) == []
    bad = [dict(ref="C1", value="2u", footprint="x", lcsc="", dnp=""),
           dict(ref="U6", value="RM2", footprint="x", lcsc="C5", dnp=""),
           dict(ref="H1", value="", footprint="x", lcsc="C5", dnp="")]
    text = "\n".join(f.cross_check(bad, M))
    for s in ("no LCSC", "value mismatch", "DNP ref U6", "board-only ref H1"):
        assert s in text, s


TESTS = [v for k, v in sorted(globals().items()) if k.startswith("test_")]

if __name__ == "__main__":
    fails = 0
    for t in TESTS:
        try:
            t()
            print("ok   %s" % t.__name__)
        except Exception as e:  # noqa
            fails += 1
            print("FAIL %s: %r" % (t.__name__, e))
    print("%d tests, %d failed" % (len(TESTS), fails))
    sys.exit(1 if fails else 0)
