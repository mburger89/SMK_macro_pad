#!/usr/bin/env python3
"""Deterministic post-route silkscreen reference-label solver for the mini board.

Run under KiCad's bundled Python (it imports pcbnew):

    KPY=/Applications/KiCad/KiCad.app/Contents/Frameworks/Python.framework/Versions/Current/bin/python3
    $KPY place_labels_mini.py <board.kicad_pcb> --check
    $KPY place_labels_mini.py <board.kicad_pcb> --solve [--report out.json]

--check  lists every visible Reference label that collides; exit 1 if any.
--solve  moves only the colliding Reference fields (position, angle 0 or 90,
         size 1.0 mm, thickness 0.15 mm) to the nearest legal site on a fixed
         0.1 mm grid and saves with pcbnew.SaveBoard.  Nothing is saved when
         nothing collides, so a second run leaves the file byte-identical.
         Exit 2 if any label has no legal site.  Hidden labels are never moved
         and never act as obstacles.  Footprints are never moved.

Obstacles for a label on side S:
  * pads of footprints on S, plus every THT pad / NPTH hole on any side
    (own pads included: silk over copper is a DRC error)
  * other footprints' Fab body outlines on S (union bbox per footprint);
    for THT parts the courtyard counts as body and also blocks the part's
    own label
  * silk graphics and visible non-Reference silk text of footprints on S
  * KS-33 housing rectangle of each SW_Gateron_KS33_HS footprint, as a
    back-side (B) keepout, in the footprint's local frame
  * other visible Reference labels on S (at their current/solved position)
  * board-level gr_text / graphics on the S silk layer
  * Edge.Cuts geometry and the board bbox, inset 0.4 mm
Extra rule (applied when choosing a new site, as in the ad-hoc script): a
label must be nearer to its own part (pad bbox) than to any other part on the
same side (tolerance 0.4 mm, relaxed to 0 as a last resort).  Collisions are
detected with a 0.15 mm clearance; new sites first try 0.25 mm clearance.
"""
import argparse
import json
import math
import sys

import pcbnew

mm = pcbnew.ToMM
IU = pcbnew.FromMM

HOUSING = (-7.075, 2.455, 5.275, 7.995)   # local frame, back-side keepout
HOUSING_FP = "SW_Gateron_KS33_HS"
EDGE_INSET = 0.4
CHECK_MARGIN = 0.15       # clearance below which a label counts as colliding
# Tiers tried in order for a new site: (obstacle clearance, own-part-nearer tolerance).
# The last tier still clears CHECK_MARGIN, so a solved board always passes --check.
TIERS = ((0.25, 0.4), (CHECK_MARGIN, 0.4), (CHECK_MARGIN, 0.0), (CHECK_MARGIN, None))
GRID = 0.1
SEARCH_RADIUS = 8.0       # mm around the part bbox
ROT_PENALTY = 0.5         # mm-equivalent cost of a 90 degree label
LABEL_SIZE = 1.0
LABEL_THICK = 0.15


def box(bb):
    return [mm(bb.GetLeft()), mm(bb.GetTop()), mm(bb.GetRight()), mm(bb.GetBottom())]


def union(a, b):
    if a is None:
        return list(b)
    return [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])]


def overlap(a, c, m=0.0):
    return a[0] < c[2] + m and c[0] < a[2] + m and a[1] < c[3] + m and c[1] < a[3] + m


def dist_box(bx, pt):
    dx = max(bx[0] - pt[0], pt[0] - bx[2], 0.0)
    dy = max(bx[1] - pt[1], pt[1] - bx[3], 0.0)
    return math.hypot(dx, dy)


def text_box(t):
    """Tight ink box of a text item (what silk DRC sees), in mm."""
    return box(t.GetEffectiveTextShape().BBox())


def side_of_layer(layer):
    return "B" if layer == pcbnew.B_SilkS else "F"


class Solver:
    def __init__(self, path):
        self.path = path
        self.board = pcbnew.LoadBoard(path)
        self.fps = sorted(self.board.GetFootprints(), key=lambda f: f.GetReference())
        self.by_ref = {f.GetReference(): f for f in self.fps}
        self._build_static()
        self._build_labels()

    # ---- obstacle model ------------------------------------------------
    def _build_static(self):
        b = self.board
        self.static = {"F": [], "B": []}      # (box, kind, owner)
        any_side = []
        for g in self.fps:
            ref = g.GetReference()
            fab_union = {"F": None, "B": None}
            body_union = {"F": None, "B": None}
            tht = any(p.GetAttribute() == pcbnew.PAD_ATTRIB_PTH for p in g.Pads())
            for p in g.Pads():
                pb = box(p.GetBoundingBox())
                if p.HasHole() or p.GetAttribute() in (pcbnew.PAD_ATTRIB_PTH, pcbnew.PAD_ATTRIB_NPTH):
                    any_side.append((pb, "hole", ref))
                else:
                    for s, cu in (("F", pcbnew.F_Cu), ("B", pcbnew.B_Cu)):
                        if p.IsOnLayer(cu):
                            self.static[s].append((pb, "pad", ref))
            for it in g.GraphicalItems():
                lay = it.GetLayer()
                for s, silk, fab, cyd in (("F", pcbnew.F_SilkS, pcbnew.F_Fab, pcbnew.F_CrtYd),
                                          ("B", pcbnew.B_SilkS, pcbnew.B_Fab, pcbnew.B_CrtYd)):
                    if lay == cyd and tht:
                        # THT bodies (tact switches, headers) hide silk: courtyard counts as
                        # body, and unlike a normal Fab outline it also blocks its own label
                        body_union[s] = union(body_union[s], box(it.GetBoundingBox()))
                    if lay == silk:
                        if isinstance(it, pcbnew.PCB_TEXT) and not it.IsVisible():
                            continue
                        self.static[s].append((box(it.GetBoundingBox()), "silk", ref))
                    elif lay == fab:
                        fab_union[s] = union(fab_union[s], box(it.GetBoundingBox()))
            for s in "FB":
                if fab_union[s]:
                    self.static[s].append((fab_union[s], "fab", ref))
                if body_union[s]:
                    self.static[s].append((body_union[s], "body", ref))
            # visible non-reference fields on silk
            for fld in g.GetFields():
                if fld.GetName() == "Reference" or not fld.IsVisible():
                    continue
                if fld.GetLayer() in (pcbnew.F_SilkS, pcbnew.B_SilkS):
                    self.static[side_of_layer(fld.GetLayer())].append(
                        (text_box(fld), "silk", ref))
            if str(g.GetFPID().GetLibItemName()) == HOUSING_FP:
                # housing rectangle in local frame, rotated with the footprint
                a = math.radians(g.GetOrientationDegrees())
                ca, sa = math.cos(a), math.sin(a)
                px, py = mm(g.GetPosition().x), mm(g.GetPosition().y)
                xs, ys = [], []
                for lx, ly in ((HOUSING[0], HOUSING[1]), (HOUSING[2], HOUSING[1]),
                               (HOUSING[2], HOUSING[3]), (HOUSING[0], HOUSING[3])):
                    # KiCad y axis points down: positive angle = counter-clockwise on screen
                    xs.append(px + lx * ca + ly * sa)
                    ys.append(py - lx * sa + ly * ca)
                self.static["B"].append(([min(xs), min(ys), max(xs), max(ys)], "housing", ref))
        for s in "FB":
            self.static[s].extend(any_side)
        # board-level graphics and text
        edge = None
        for d in b.GetDrawings():
            lay = d.GetLayer()
            if lay == pcbnew.Edge_Cuts:
                eb = box(d.GetBoundingBox())
                edge = union(edge, eb)
                m = EDGE_INSET
                if d.GetShape() == pcbnew.SHAPE_T_RECT:
                    # outline rectangle: only the four sides are obstacles
                    parts = [[eb[0], eb[1], eb[2], eb[1]], [eb[0], eb[3], eb[2], eb[3]],
                             [eb[0], eb[1], eb[0], eb[3]], [eb[2], eb[1], eb[2], eb[3]]]
                else:
                    parts = [eb]
                for q in parts:
                    for s in "FB":
                        self.static[s].append(([q[0] - m, q[1] - m, q[2] + m, q[3] + m], "edge", ""))
            elif lay in (pcbnew.F_SilkS, pcbnew.B_SilkS):
                self.static[side_of_layer(lay)].append((box(d.GetBoundingBox()), "gr", ""))
        self.edge = edge
        # nearest-own-part boxes (pad bbox) per side
        self.partbox = {}
        self.padboxes = {}
        for g in self.fps:
            bs = [box(p.GetBoundingBox()) for p in g.Pads() if p.GetNumber() != ""]
            if bs:
                self.padboxes[g.GetReference()] = bs
                pb = None
                for x in bs:
                    pb = union(pb, x)
                self.partbox[g.GetReference()] = pb
        self.part_side = {g.GetReference(): ("B" if g.IsFlipped() else "F") for g in self.fps}

    def _build_labels(self):
        self.labels = {}   # ref -> dict(side, cx, cy, w, h)  (current bbox)
        for g in self.fps:
            t = g.Reference()
            if not t.IsVisible():
                continue
            bx = text_box(t)
            self.labels[g.GetReference()] = dict(side=side_of_layer(t.GetLayer()), bx=bx)

    # ---- collision tests -------------------------------------------------
    def collisions(self, ref, bx, side, margin=CHECK_MARGIN, ownfab=False):
        res = []
        for (o, kind, owner) in self.static[side]:
            if kind == "fab" and owner == ref and not ownfab:
                continue
            # a part's own graphics/pads only have to be not overlapped
            if overlap(bx, o, 0.0 if owner == ref else margin):
                res.append((kind, owner))
        for r2, L2 in self.labels.items():
            if r2 != ref and L2["side"] == side and overlap(bx, L2["bx"], margin):
                res.append(("label", r2))
        if self.edge and (bx[0] < self.edge[0] or bx[1] < self.edge[1]
                          or bx[2] > self.edge[2] or bx[3] > self.edge[3]):
            res.append(("outside", ""))
        return res

    def nearest_is_own(self, ref, bx, side, tol):
        if tol is None:
            return True
        pt = ((bx[0] + bx[2]) / 2, (bx[1] + bx[3]) / 2)
        own = self.padboxes.get(ref)
        if not own:
            return True
        do = min(dist_box(b, pt) for b in own)
        for r2, pbs in self.padboxes.items():
            if r2 == ref or self.part_side[r2] != side:
                continue
            if min(dist_box(b, pt) for b in pbs) <= do + tol:
                return False
        return True

    def check_all(self):
        bad = {}
        for ref in sorted(self.labels):
            L = self.labels[ref]
            c = self.collisions(ref, L["bx"], L["side"])
            if c:
                bad[ref] = c
        return bad

    # ---- solving ---------------------------------------------------------
    def _offsets(self, ref):
        """Return {rot: (dx, dy, w, h)}: label bbox centre offset from the text
        anchor, and bbox size, at size 1.0/0.15 for angle 0 and 90."""
        t = self.by_ref[ref].Reference()
        saved = (t.GetPosition(), t.GetTextAngleDegrees(), t.GetTextSize(), t.GetTextThickness())
        t.SetTextSize(pcbnew.VECTOR2I(IU(LABEL_SIZE), IU(LABEL_SIZE)))
        t.SetTextThickness(IU(LABEL_THICK))
        out = {}
        anchor = pcbnew.VECTOR2I(IU(50), IU(50))
        for rot in (0, 90):
            t.SetPosition(anchor)
            t.SetTextAngleDegrees(rot)
            bx = text_box(t)
            out[rot] = ((bx[0] + bx[2]) / 2 - 50.0, (bx[1] + bx[3]) / 2 - 50.0,
                        bx[2] - bx[0], bx[3] - bx[1])
        t.SetPosition(saved[0])
        t.SetTextAngleDegrees(saved[1])
        t.SetTextSize(saved[2])
        t.SetTextThickness(saved[3])
        return out

    def find_site(self, ref):
        g = self.by_ref[ref]
        side = self.labels[ref]["side"]
        offs = self._offsets(ref)
        pb = self.partbox.get(ref)
        if pb is None:
            p = g.GetPosition()
            pb = [mm(p.x), mm(p.y), mm(p.x), mm(p.y)]
        pcx, pcy = (pb[0] + pb[2]) / 2, (pb[1] + pb[3]) / 2
        x0 = math.floor((pb[0] - SEARCH_RADIUS) / GRID)
        x1 = math.ceil((pb[2] + SEARCH_RADIUS) / GRID)
        y0 = math.floor((pb[1] - SEARCH_RADIUS) / GRID)
        y1 = math.ceil((pb[3] + SEARCH_RADIUS) / GRID)
        cands = []
        for rot in (0, 90):
            dx, dy, w, h = offs[rot]
            for ix in range(x0, x1 + 1):
                for iy in range(y0, y1 + 1):
                    ax, ay = ix * GRID, iy * GRID        # text anchor on grid
                    cx, cy = ax + dx, ay + dy
                    d = dist_box(pb, (cx, cy))
                    if d > SEARCH_RADIUS:
                        continue
                    cost = round(d + ROT_PENALTY * (rot == 90), 4)
                    ang = round(math.atan2(cy - pcy, cx - pcx), 6)
                    cands.append((cost, ang, rot, ix, iy, cx, cy, w, h))
        cands.sort(key=lambda c: c[:5])
        # cheap prefilter of obstacles to the search window
        win = [pb[0] - SEARCH_RADIUS - 2, pb[1] - SEARCH_RADIUS - 2,
               pb[2] + SEARCH_RADIUS + 2, pb[3] + SEARCH_RADIUS + 2]
        saved_static = self.static[side]
        self.static[side] = [o for o in saved_static if overlap(o[0], win)]
        try:
            for margin, tol in TIERS:
                for (cost, ang, rot, ix, iy, cx, cy, w, h) in cands:
                    bx = [cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2]
                    if self.collisions(ref, bx, side, margin, ownfab=True):
                        continue
                    if not self.nearest_is_own(ref, bx, side, tol):
                        continue
                    return dict(rot=rot, ax=ix * GRID, ay=iy * GRID, bx=bx, tol=tol)
        finally:
            self.static[side] = saved_static
        return None

    def solve(self):
        moves, failed = {}, []
        bad0 = self.check_all()
        for ref in sorted(self.labels):
            L = self.labels[ref]
            c = self.collisions(ref, L["bx"], L["side"])
            if not c:
                continue
            site = self.find_site(ref)
            if site is None:
                failed.append(ref)
                continue
            t = self.by_ref[ref].Reference()
            old = (mm(t.GetPosition().x), mm(t.GetPosition().y), t.GetTextAngleDegrees())
            t.SetTextSize(pcbnew.VECTOR2I(IU(LABEL_SIZE), IU(LABEL_SIZE)))
            t.SetTextThickness(IU(LABEL_THICK))
            t.SetTextAngleDegrees(site["rot"])
            t.SetPosition(pcbnew.VECTOR2I(IU(site["ax"]), IU(site["ay"])))
            L["bx"] = text_box(t)
            moves[ref] = dict(was=dict(x=old[0], y=old[1], angle=old[2]),
                              now=dict(x=site["ax"], y=site["ay"], angle=site["rot"]),
                              collided_with=[list(x) for x in c],
                              ambiguous=site["tol"] is None)
        return bad0, moves, failed

    def save(self):
        pcbnew.SaveBoard(self.path, self.board)


def fmt(c):
    return ", ".join(f"{k}:{o}" if o else k for k, o in c)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("board")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--check", action="store_true")
    g.add_argument("--solve", action="store_true")
    ap.add_argument("--report", help="write a JSON report here")
    a = ap.parse_args()

    s = Solver(a.board)
    hidden = sorted(g.GetReference() for g in s.fps if not g.Reference().IsVisible())
    if a.check:
        bad = s.check_all()
        for ref, c in bad.items():
            print(f"COLLIDE {ref} [{s.labels[ref]['side']}]: {fmt(c)}")
        print(f"{len(bad)} colliding of {len(s.labels)} visible labels; hidden (ignored): {len(hidden)}")
        if a.report:
            json.dump(dict(colliding={r: [list(x) for x in c] for r, c in bad.items()},
                           hidden=hidden), open(a.report, "w"), indent=1, sort_keys=True)
        sys.exit(1 if bad else 0)

    bad0, moves, failed = s.solve()
    for ref in sorted(moves):
        m = moves[ref]
        print(f"MOVE {ref}: ({m['was']['x']:.2f},{m['was']['y']:.2f},{m['was']['angle']:.0f}) -> "
              f"({m['now']['x']:.1f},{m['now']['y']:.1f},{m['now']['angle']}) [{fmt([tuple(x) for x in m['collided_with']])}]"
              + (" (WARNING: not nearest to own part)" if m["ambiguous"] else ""))
    for ref in failed:
        print(f"FAIL {ref}: no legal site")
    if moves:
        s.save()
    print(f"{len(moves)} moved, {len(failed)} failed, hidden untouched: {len(hidden)}"
          + ("" if moves else " (board not rewritten)"))
    if a.report:
        json.dump(dict(moved=moves, failed=failed, hidden=hidden,
                       initially_colliding=sorted(bad0)), open(a.report, "w"), indent=1, sort_keys=True)
    sys.exit(2 if failed else 0)


if __name__ == "__main__":
    main()
