#!/usr/bin/env python3
"""Unit tests for heal_nets' engine additions: copper keepouts, no_via_in_pad,
vias_in_pads and acute_junctions.

No pytest in this repo -- plain asserts, run with `python3 test_mini_engine.py`.
Boards are tiny synthetic files written to a temp dir.
"""
import os
import sys
import tempfile
import heal_nets as hn

FAILURES = []
TMP = tempfile.mkdtemp(prefix="mini_engine_")


def check(name, fn):
    try:
        fn()
        print(f"  ok   {name}")
    except Exception as e:
        FAILURES.append((name, e))
        print(f"  FAIL {name}: {e}")


# ------------------------------------------------------------ fixtures ----
def _pad(name, x, y, layer, net, w=1.0, h=1.0):
    return (f'\t\t(pad "{name}" smd rect (at {x} {y}) (size {w} {h}) '
            f'(layers "{layer}") (net "{net}"))\n')


def _fp(ref, pads):
    return (f'\t(footprint "T:{ref}" (at 0 0) (layer "F.Cu")\n'
            f'\t\t(property "Reference" "{ref}" (at 0 0))\n{pads}\t)\n')


def _zone_one_line(layers, pts):
    xy = " ".join(f"(xy {x} {y})" for x, y in pts)
    ly = " ".join(f'"{L}"' for L in layers)
    return (f'\t(zone (net 0) (net_name "") (layers {ly}) (hatch edge 0.5) '
            f'(keepout (tracks not_allowed) (vias not_allowed) '
            f'(pads allowed) (copperpour allowed) (footprints allowed)) '
            f'(polygon (pts {xy})))\n')


def _zone_multi_line(layer, pts):
    xy = "\n".join(f"\t\t\t\t(xy {x} {y})" for x, y in pts)
    return (f'\t(zone\n\t\t(net 0)\n\t\t(net_name "")\n\t\t(layer "{layer}")\n'
            f'\t\t(keepout\n\t\t\t(tracks not_allowed)\n\t\t\t(vias not_allowed)\n'
            f'\t\t)\n\t\t(polygon\n\t\t\t(pts\n{xy}\n\t\t\t)\n\t\t)\n\t)\n')


def write_board(name, body, size=20):
    path = os.path.join(TMP, name)
    with open(path, "w") as f:
        f.write('(kicad_pcb (version 20240108)\n'
                f'\t(gr_rect (start 0 0) (end {size} {size}) '
                '(layer "Edge.Cuts"))\n' + body + ')\n')
    return path


COLUMN = [(9, 0), (11, 0), (11, 20), (9, 20)]     # full-height wall x 9..11
TWO_PADS = _fp("R1", _pad("1", 3, 10, "F.Cu", "N") + _pad("2", 17, 10, "F.Cu", "N"))
SRC, DST = [(3, 10, "F.Cu")], [(17, 10, "F.Cu")]
BBOX = (0, 0, 20, 20)


def run_route(board, **kw):
    obs = hn.Obstacles(board, "N")
    return hn.route(board, obs, "N", SRC, DST, 0.15, BBOX, max_nodes=120000, **kw)


def segs_in_wall(res, layer=None):
    return [s for s in res[0]
            if (layer is None or s[1] == layer)
            and (9 - 0.1 < s[2] < 11 + 0.1 or 9 - 0.1 < s[4] < 11 + 0.1)]


# --------------------------------------------------------------- tests ----
def test_point_in_poly_and_dist():
    sq = [(0, 0), (2, 0), (2, 2), (0, 2)]
    assert hn.point_in_poly(1, 1, sq)
    assert not hn.point_in_poly(3, 1, sq)
    assert hn.point_poly_dist(1, 1, sq) == 0.0
    assert abs(hn.point_poly_dist(3, 1, sq) - 1.0) < 1e-9


def test_keepout_parse_single_line():
    b = hn.Board(write_board("k1.kicad_pcb",
                             TWO_PADS + _zone_one_line(["F.Cu", "B.Cu"], COLUMN)))
    assert len(b.keepouts) == 1, b.keepouts
    layers, pts = b.keepouts[0]
    assert layers == ("F.Cu", "B.Cu"), layers
    assert pts == [(float(x), float(y)) for x, y in COLUMN], pts


def test_keepout_parse_multi_line_and_wildcard():
    body = _zone_multi_line("In1.Cu", COLUMN) + _zone_one_line(["*.Cu"], COLUMN)
    b = hn.Board(write_board("k2.kicad_pcb", body))
    assert len(b.keepouts) == 2, b.keepouts
    assert b.keepouts[0][0] == ("In1.Cu",), b.keepouts[0][0]
    assert b.keepouts[0][1] == [(float(x), float(y)) for x, y in COLUMN]
    assert b.keepouts[1][0] == tuple(hn.COPPER), b.keepouts[1][0]


def test_non_keepout_zone_ignored():
    body = ('\t(zone (net 1) (net_name "GND") (layer "F.Cu") (hatch edge 0.5) '
            '(fill yes) (polygon (pts (xy 0 0) (xy 5 0) (xy 5 5))))\n')
    assert hn.Board(write_board("k3.kicad_pcb", body)).keepouts == []


def test_default_route_without_keepout():
    b = hn.Board(write_board("a.kicad_pcb", TWO_PADS))
    res = run_route(b)
    assert res is not None and res[0], res
    assert not res[1], "straight shot needs no via"


def test_keepout_blocks_all_four_layers():
    b = hn.Board(write_board(
        "all.kicad_pcb", TWO_PADS + _zone_one_line(hn.COPPER, COLUMN)))
    assert run_route(b) is None


def test_keepout_wildcard_blocks_all_four_layers():
    b = hn.Board(write_board(
        "wild.kicad_pcb", TWO_PADS + _zone_one_line(["*.Cu"], COLUMN)))
    assert run_route(b) is None


def test_keepout_single_layer_only_blocks_that_layer():
    b = hn.Board(write_board(
        "one.kicad_pcb", TWO_PADS + _zone_multi_line("F.Cu", COLUMN)))
    res = run_route(b)
    assert res is not None, "other layers are free: must route around via vias"
    assert res[1], "must have hopped layers"
    assert not segs_in_wall(res, "F.Cu"), segs_in_wall(res, "F.Cu")
    for v in res[1]:
        assert not (9 - 0.3 < v[1] < 11 + 0.3), v   # via barrel crosses F.Cu


def test_keepout_halo_blocks_near_polygon():
    # Wall is thin (x 9.9..10.1) but the margin (halo + CLEARANCE) still
    # keeps the point 0.2 off it out of reach on a blocked layer.
    thin = [(9.9, 0), (10.1, 0), (10.1, 20), (9.9, 20)]
    b = hn.Board(write_board("halo.kicad_pcb",
                             TWO_PADS + _zone_one_line(hn.COPPER, thin)))
    obs = hn.Obstacles(b, "N")
    assert not obs.clear(10.0, 5.0, "F.Cu", 0.075)
    assert not obs.clear(10.2, 5.0, "F.Cu", 0.075)
    assert obs.clear(10.5, 5.0, "F.Cu", 0.075)


def test_no_via_in_pad_still_routes_off_pad():
    pads = _fp("R1", _pad("1", 3, 10, "F.Cu", "N", 2.0, 2.0) +
               _pad("2", 17, 10, "B.Cu", "N", 2.0, 2.0))
    b = hn.Board(write_board("nvip.kicad_pcb", pads))
    dst = [(17, 10, "B.Cu")]
    obs = hn.Obstacles(b, "N")
    res = hn.route(b, obs, "N", SRC, dst, 0.15, BBOX, no_via_in_pad=True)
    assert res is not None and res[1], res
    for v in res[1]:
        for p in b.pads:
            assert hn.rect_dist(v[1], v[2], p[2], p[3], p[4], p[5], p[6]) \
                >= hn.VIA_DIA / 2 + 0.05 - 1e-9, (v, p)


def test_no_via_in_pad_default_unchanged():
    pads = _fp("R1", _pad("1", 3, 10, "F.Cu", "N", 2.0, 2.0) +
               _pad("2", 17, 10, "B.Cu", "N", 2.0, 2.0))
    b = hn.Board(write_board("nvip2.kicad_pcb", pads))
    dst = [(17, 10, "B.Cu")]
    r_default = hn.route(b, hn.Obstacles(b, "N"), "N", SRC, dst, 0.15, BBOX)
    r_false = hn.route(b, hn.Obstacles(b, "N"), "N", SRC, dst, 0.15, BBOX,
                       no_via_in_pad=False)
    assert r_default == r_false and r_default is not None


def test_no_via_in_pad_rejects_when_no_off_pad_site():
    # Pads cover the whole 4x4 board: every via site touches a pad.
    pads = _fp("R1", _pad("1", 2, 2, "F.Cu", "N", 4.0, 4.0) +
               _pad("2", 2, 2, "B.Cu", "N", 4.0, 4.0))
    b = hn.Board(write_board("nvip3.kicad_pcb", pads, size=4))
    obs = hn.Obstacles(b, "N")
    src, dst = [(2, 2, "F.Cu")], [(2, 2, "B.Cu")]
    assert hn.route(b, obs, "N", src, dst, 0.15, (0, 0, 4, 4),
                    no_via_in_pad=True) is None


def test_vias_in_pads():
    body = _fp("U1", _pad("1", 5, 5, "F.Cu", "A", 1.0, 1.0)) + \
        '\t(via (at 5.2 5.0) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net "B"))\n' + \
        '\t(via (at 5.1 5.0) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net "A"))\n' + \
        '\t(via (at 9 9) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net "A"))\n'
    b = hn.Board(write_board("vip.kicad_pcb", body))
    hits = hn.vias_in_pads(b)
    assert len(hits) == 2, hits                       # foreign AND own net
    assert {h[1] for h in hits} == {"U1"}
    assert {h[0][1] for h in hits} == {5.2, 5.1}


def test_vias_in_pads_ignores_through_hole():
    th = ('\t\t(pad "1" thru_hole circle (at 5 5) (size 1.6 1.6) '
          '(layers "*.Cu" "*.Mask") (net "A"))\n')
    body = _fp("J1", th) + \
        '\t(via (at 5 5) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net "A"))\n'
    assert hn.vias_in_pads(hn.Board(write_board("vth.kicad_pcb", body))) == []


def S(net, layer, x1, y1, x2, y2, w=0.15):
    return (net, layer, x1, y1, x2, y2, w)


def test_acute_shared_endpoint():
    a, b = S("N", "F.Cu", 0, 0, 5, 0), S("N", "F.Cu", 0, 0, 5, 1)   # ~11 deg
    out = hn.acute_junctions([a, b])
    assert len(out) == 1 and out[0][2] == (0, 0), out
    assert 10 < out[0][3] < 12, out


def test_acute_ignores_right_angle_and_collinear():
    segs = [S("N", "F.Cu", 0, 0, 5, 0), S("N", "F.Cu", 5, 0, 5, 5),    # 90
            S("N", "F.Cu", 5, 0, 10, 0)]                                # 180 / 90
    assert hn.acute_junctions(segs) == []


def test_acute_tee_into_interior():
    run = S("N", "F.Cu", 0, 0, 10, 0)
    spur = S("N", "F.Cu", 5, 0, 8, 1)       # leaves the tee point at ~18 deg
    out = hn.acute_junctions([run, spur])
    assert len(out) == 1 and out[0][2] == (5, 0), out
    assert out[0][3] < 20, out
    assert hn.acute_junctions([run, S("N", "F.Cu", 5, 0, 5, 3)]) == []


def test_acute_requires_same_net_and_layer():
    a = S("N", "F.Cu", 0, 0, 5, 0)
    assert hn.acute_junctions([a, S("M", "F.Cu", 0, 0, 5, 1)]) == []
    assert hn.acute_junctions([a, S("N", "B.Cu", 0, 0, 5, 1)]) == []
    assert hn.acute_junctions([a, S("N", "F.Cu", 0, 0, 5, 1)], min_deg=5.0) == []


TESTS = [
    ("geom: point_in_poly / dist", test_point_in_poly_and_dist),
    ("keepout: parse single-line", test_keepout_parse_single_line),
    ("keepout: parse multi-line + *.Cu", test_keepout_parse_multi_line_and_wildcard),
    ("keepout: plain zone ignored", test_non_keepout_zone_ignored),
    ("route: baseline straight", test_default_route_without_keepout),
    ("keepout: blocks four layers", test_keepout_blocks_all_four_layers),
    ("keepout: *.Cu blocks four layers", test_keepout_wildcard_blocks_all_four_layers),
    ("keepout: single layer only", test_keepout_single_layer_only_blocks_that_layer),
    ("keepout: halo margin", test_keepout_halo_blocks_near_polygon),
    ("via-in-pad: routes off pad", test_no_via_in_pad_still_routes_off_pad),
    ("via-in-pad: default unchanged", test_no_via_in_pad_default_unchanged),
    ("via-in-pad: rejects when no site", test_no_via_in_pad_rejects_when_no_off_pad_site),
    ("vias_in_pads: smd any net", test_vias_in_pads),
    ("vias_in_pads: ignores TH", test_vias_in_pads_ignores_through_hole),
    ("acute: shared endpoint", test_acute_shared_endpoint),
    ("acute: right/collinear ok", test_acute_ignores_right_angle_and_collinear),
    ("acute: tee", test_acute_tee_into_interior),
    ("acute: net/layer filter", test_acute_requires_same_net_and_layer),
]

if __name__ == "__main__":
    for name, fn in TESTS:
        check(name, fn)
    print(f"\n{len(TESTS) - len(FAILURES)}/{len(TESTS)} passed")
    sys.exit(1 if FAILURES else 0)
