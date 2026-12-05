#!/usr/bin/env python3
"""Heal split nets on an already-routed KiCad 10 board.

WHY THIS EXISTS
---------------
`kicad-cli` cannot route -- it only exports and verifies (pcb export / pcb drc /
sch erc / sch export). KiCad has had no built-in autorouter since v5. So closing
the macro pad's 7 unconnected items automatically needs a router, and this is a
purpose-built one scoped to exactly that job.

It is deliberately NOT a general autorouter. It takes a board that is already
routed, finds the nets that are in more than one electrically-connected piece,
and searches for the minimum copper needed to join them -- treating every other
piece of copper on the board as an obstacle. Existing routing is never moved or
ripped up.

WHY NOT REUSE SMK_Keyboard/route_kbd_rp2040.py
----------------------------------------------
That router has the right primitives (net_components / astar / heal_all) and is
clearance-exact, but it is 2000 lines welded to the keyboard's own geometry,
hardcodes that project's board path, needs sexpdata + shapely, and parses the
KiCad 8 net format `(net N "name")`. This board is KiCad 10, which writes
`(net "name")`. Porting it was the larger job.

SAFETY MODEL
------------
* Never edits or deletes existing items -- it only appends segments and vias.
* Every candidate route is clearance-checked against all foreign copper before
  being accepted; a link it cannot solve is REPORTED, never fudged.
* Writes to a new file by default. Pass --in-place only once you've read the
  report.
* KiCad's own DRC is the acceptance test. This script's own clearance model is
  a conservative approximation, not a substitute for it.
"""
import argparse
import heapq
import math
import os
import re
import sys
from collections import defaultdict

# ---------------------------------------------------------------- geometry --
# Grid pitch for the search. 0.1mm keeps the state space tractable while being
# fine enough to thread the 0.4mm-pitch QFN escapes this board needs.
GRID = 0.1
COPPER = ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]
# Netclass Default on this board: clearance 0.2, track 0.25, via 0.6/0.3.
# Track width is deliberately taken from the net's existing copper instead
# (see width_for) so healed links match what is already there.
CLEARANCE = 0.2
# Opt-in: treat netless, all-layer CIRCLE pads (NPTH round holes) as the discs
# they are instead of their bounding squares. KiCad's hole_clearance measures
# to the true circle, so the square costs ~0.8mm of real room at each corner
# (a O5.2 key hole: 1.1mm). Off by default so the healer's behaviour on the
# full-size board stays exactly as it was.
ROUND_NPTH = False
EDGE_CLEAR = 0.3    # copper to board outline (JLCPCB: >= 0.2, 0.3 safe)
VIA_DIA, VIA_DRILL = 0.6, 0.3
# Smaller vias for pockets a 0.6mm barrel cannot fit. Every pair here keeps
# a 0.15mm annular ring, which is JLCPCB's ABSOLUTE minimum for 1oz
# multilayer (0.20 recommended) -- the same ring the default 0.6/0.3 via
# already runs at. 0.2mm is their standard minimum via drill; below that
# (0.15mm) is a costed option, and a 0.25/0.15 via would be a 0.05mm ring,
# a third of what they will accept. So the barrel shrinks by 0.1mm, not the
# 0.25mm a naive reading of "min via 0.25mm" suggests.
VIA_DRILLS = {0.6: 0.3, 0.55: 0.25, 0.5: 0.2}


def drill_for(dia):
    """The drill this via diameter is paired with."""
    if dia in VIA_DRILLS:
        return VIA_DRILLS[dia]
    # anything else: the largest drill that still leaves a 0.15mm ring
    return round(max([d for d in VIA_DRILLS.values() if (dia - d) / 2 >= 0.15]
                     or [min(VIA_DRILLS.values())]), 3)
VIA_COST = 12.0          # in grid steps -- discourages gratuitous layer changes
DEFAULT_WIDTH = 0.15


def log(*a):
    print(*a, file=sys.stderr)


# ------------------------------------------------------------- board model --
class Board:
    """Minimal reader/writer for a KiCad 10 .kicad_pcb.

    Only parses what the router needs (pads, segments, vias, board outline) and
    appends new items as text, so nothing else in the file is disturbed.
    """

    def __init__(self, path):
        self.path = path
        self.text = open(path).read()
        self.pads = []       # (net, layer_set, x, y, w, h, rot, ref, name, shape)
        self.segs = []       # (net, layer, x1, y1, x2, y2, width)
        self.vias = []       # (net, x, y, dia)
        self.keepouts = []   # (layers_tuple, [(x, y), ...]) -- copper keepout zones
        self._parse()

    # -- parsing -----------------------------------------------------------
    @staticmethod
    def _rot(x, y, deg):
        r = math.radians(deg)
        c, s = math.cos(r), math.sin(r)
        return x * c - y * s, x * s + y * c

    def _parse(self):
        t = self.text
        # Board outline (first Edge.Cuts rect) -- used to bound the search.
        # KiCad 10 writes each gr_rect field on its own tab-indented line, so
        # scan blocks rather than trying to match the whole shape with one regex.
        self.bbox = None
        for gm in re.finditer(r'\n[ \t]+\(gr_rect\b', t):
            blk = self._block(t, gm.start() + 1)
            if '"Edge.Cuts"' not in blk:
                continue
            st = re.search(r'\(start ([-\d.]+) ([-\d.]+)\)', blk)
            en = re.search(r'\(end ([-\d.]+) ([-\d.]+)\)', blk)
            if st and en:
                x0, y0 = float(st.group(1)), float(st.group(2))
                x1, y1 = float(en.group(1)), float(en.group(2))
                self.bbox = (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
                break
        if self.bbox is None:
            self.bbox = (0, 0, 300, 300)

        # Footprint pads. Footprints are top-level "\t(footprint" blocks.
        for fm in re.finditer(r'\n[ \t]+\(footprint ', t):
            blk = self._block(t, fm.start() + 1)
            am = re.search(r'\(at ([-\d.]+) ([-\d.]+)(?: ([-\d.]+))?\)', blk)
            if not am:
                continue
            fx, fy = float(am.group(1)), float(am.group(2))
            frot = float(am.group(3) or 0.0)
            rm = re.search(r'\(property "Reference" "([^"]*)"', blk)
            fref = rm.group(1) if rm else ""
            for pm in re.finditer(r'\(pad ', blk):
                pblk = self._block(blk, pm.start())
                pat = re.search(r'\(at ([-\d.]+) ([-\d.]+)(?: ([-\d.]+))?\)', pblk)
                sz = re.search(r'\(size ([\d.]+) ([\d.]+)\)', pblk)
                ly = re.search(r'\(layers ([^)]*)\)', pblk)
                nt = re.search(r'\(net\s+(?:\d+\s+)?"([^"]*)"\)', pblk)
                if not (pat and sz):
                    continue
                dx, dy = self._rot(float(pat.group(1)), float(pat.group(2)), -frot)
                layers = set()
                raw = (ly.group(1) if ly else "")
                if "*.Cu" in raw or "F&B.Cu" in raw:
                    layers = set(COPPER)
                else:
                    for L in COPPER:
                        if f'"{L}"' in raw:
                            layers.add(L)
                pnm = re.match(r'\(pad\s+"([^"]*)"', pblk)
                shm = re.match(r'\(pad\s+"[^"]*"\s+\w+\s+(\w+)', pblk)
                # A pad's angle in the file is ABSOLUTE (the footprint's
                # rotation is already folded in); adding frot again
                # double-counts it and swaps w/h for every pad of a
                # 90/270-rotated footprint (round 6: all 16 diode pads
                # were 0.2mm thinner than reality, 10 real DRC hits).
                self.pads.append((nt.group(1) if nt else "", layers,
                                  fx + dx, fy + dy,
                                  float(sz.group(1)), float(sz.group(2)),
                                  float(pat.group(3) or 0.0),
                                  fref, pnm.group(1) if pnm else "",
                                  shm.group(1) if shm else "rect"))
        self._parse_keepouts(t)
        # Tracks and vias (top-level).
        for sm in re.finditer(r'\n[ \t]+\(segment\b', t):
            blk = self._block(t, sm.start() + 1)
            st = re.search(r'\(start ([-\d.]+) ([-\d.]+)\)', blk)
            en = re.search(r'\(end ([-\d.]+) ([-\d.]+)\)', blk)
            w = re.search(r'\(width ([\d.]+)\)', blk)
            ly = re.search(r'\(layer "([^"]+)"\)', blk)
            nt = re.search(r'\(net\s+(?:\d+\s+)?"([^"]*)"\)', blk)
            if st and en and ly:
                self.segs.append((nt.group(1) if nt else "", ly.group(1),
                                  float(st.group(1)), float(st.group(2)),
                                  float(en.group(1)), float(en.group(2)),
                                  float(w.group(1)) if w else DEFAULT_WIDTH))
        for vm in re.finditer(r'\n[ \t]+\(via\b', t):
            blk = self._block(t, vm.start() + 1)
            at = re.search(r'\(at ([-\d.]+) ([-\d.]+)\)', blk)
            sz = re.search(r'\(size ([\d.]+)\)', blk)
            nt = re.search(r'\(net\s+(?:\d+\s+)?"([^"]*)"\)', blk)
            if at:
                self.vias.append((nt.group(1) if nt else "",
                                  float(at.group(1)), float(at.group(2)),
                                  float(sz.group(1)) if sz else VIA_DIA))

    def _parse_keepouts(self, t):
        """Collect `(zone ... (keepout ...) ... (polygon (pts (xy ..)..)))`.

        Block-scanned like the rest of _parse, so it is indifferent to
        whether the text is one line per zone (the generator's KiCad 8
        style) or one field per tab-indented line (KiCad 10 saves).
        `(layers ...)` or `(layer "X")` name the layers; `*.Cu` expands to
        every COPPER layer and `F&B.Cu` to F.Cu + B.Cu.
        """
        for zm in re.finditer(r'\(zone\b', t):
            blk = self._block(t, zm.start())
            if not re.search(r'\(keepout\b', blk):
                continue
            ly = re.search(r'\(layers?((?:\s+"[^"]*")+)\s*\)', blk)
            names = re.findall(r'"([^"]*)"', ly.group(1)) if ly else []
            layers = []
            for n in names:
                exp = list(COPPER) if n == "*.Cu" else \
                    ["F.Cu", "B.Cu"] if n == "F&B.Cu" else [n]
                for e in exp:
                    if e not in layers:
                        layers.append(e)
            for pm in re.finditer(r'\(polygon\b', blk):
                pblk = self._block(blk, pm.start())
                pts = [(float(a), float(b)) for a, b in
                       re.findall(r'\(xy\s+([-\d.eE+]+)\s+([-\d.eE+]+)\)', pblk)]
                if len(pts) >= 3 and layers:
                    self.keepouts.append((tuple(layers), pts))

    @staticmethod
    def _block(text, i):
        """Return the balanced s-expression starting at the '(' at/after i."""
        i = text.index("(", i)
        d, j = 0, i
        while j < len(text):
            if text[j] == "(":
                d += 1
            elif text[j] == ")":
                d -= 1
                if d == 0:
                    return text[i:j + 1]
            j += 1
        return text[i:]

    # -- writing -----------------------------------------------------------
    def append(self, new_segs, new_vias, out_path):
        import uuid as _uuid
        chunks = []
        for net, layer, x1, y1, x2, y2, w in new_segs:
            chunks.append(
                f'\t(segment\n\t\t(start {x1:g} {y1:g})\n\t\t(end {x2:g} {y2:g})\n'
                f'\t\t(width {w:g})\n\t\t(layer "{layer}")\n\t\t(net "{net}")\n'
                f'\t\t(uuid "{_uuid.uuid4()}")\n\t)\n')
        for v in new_vias:
            net, x, y = v[0], v[1], v[2]
            dia = v[3] if len(v) > 3 else VIA_DIA
            chunks.append(
                f'\t(via\n\t\t(at {x:g} {y:g})\n\t\t(size {dia:g})\n'
                f'\t\t(drill {drill_for(dia):g})\n\t\t(layers "F.Cu" "B.Cu")\n'
                f'\t\t(net "{net}")\n\t\t(uuid "{_uuid.uuid4()}")\n\t)\n')
        if not chunks:
            return False
        k = self.text.rstrip().rfind(")")          # final closing paren
        out = self.text[:k] + "".join(chunks) + self.text[k:]
        with open(out_path, "w") as f:
            f.write(out)
        return True


# --------------------------------------------------------- connectivity ----
def seg_pt_dist(x1, y1, x2, y2, px, py):
    dx, dy = x2 - x1, y2 - y1
    d2 = dx * dx + dy * dy
    t = 0.0 if d2 == 0 else max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / d2))
    return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))


def rect_dist(px, py, cx, cy, w, h, rot):
    """Distance from a point to a rotated rectangle (0 if inside).

    Pads must NOT be modelled as bounding discs: a USB-C pad is 0.3 x 1.45mm,
    so a max-dimension disc has a 0.725mm radius and makes its 0.5mm-pitch
    neighbours look permanently unreachable. That single approximation was
    enough to make the J1.B7 link unroutable.
    """
    dx, dy = px - cx, py - cy
    r = math.radians(-rot)
    c, s = math.cos(r), math.sin(r)
    lx, ly = dx * c - dy * s, dx * s + dy * c
    ex = max(abs(lx) - w / 2.0, 0.0)
    ey = max(abs(ly) - h / 2.0, 0.0)
    return math.hypot(ex, ey)


def point_in_poly(x, y, pts):
    """Even-odd ray cast. Points exactly on an edge may go either way; use
    `point_poly_dist` when the boundary matters."""
    inside = False
    n = len(pts)
    for i in range(n):
        xa, ya = pts[i]
        xb, yb = pts[(i + 1) % n]
        if (ya > y) != (yb > y):
            if x < xa + (y - ya) * (xb - xa) / (yb - ya):
                inside = not inside
    return inside


def point_poly_dist(x, y, pts):
    """Distance from a point to a polygon: 0 inside, else to the nearest edge."""
    if point_in_poly(x, y, pts):
        return 0.0
    n = len(pts)
    return min(seg_pt_dist(pts[i][0], pts[i][1],
                           pts[(i + 1) % n][0], pts[(i + 1) % n][1], x, y)
               for i in range(n))


def is_round_hole(p):
    """A netless circle pad on every copper layer: a round NPTH."""
    return (ROUND_NPTH and not p[0] and len(p[1]) >= len(COPPER)
            and len(p) > 9 and p[9] == "circle")


def hole_dist(px, py, p):
    """Distance from a point to the edge of a round hole pad (0 inside)."""
    return max(0.0, math.hypot(px - p[2], py - p[3]) - p[4] / 2.0)


def pad_hit(pad, x, y, layer, slack=0.0):
    net, layers, px, py, w, h, rot = pad[:7]
    if layer not in layers:
        return False
    return rect_dist(x, y, px, py, w, h, rot) <= slack


def poured_nets(board):
    r"""Nets that own a copper zone.

    Two formats to satisfy: this repo's generator writes
    `(zone (net 1) (net_name "GND") ...)`, KiCad's own save writes
    `(zone\n\t(net "GND") ...)`. And `\(zone` without a word boundary also
    matches the `(zone_connect N)` inside every footprint, which is how the
    old pattern found "GND" -- by picking up whatever `(net "...")` came
    within 400 characters of a footprint's pad. It happened to be right on
    this board and is right nowhere by construction.
    """
    out = set()
    for m in re.finditer(r'\(zone\b', board.text):
        blk = board.text[m.start():m.start() + 600]
        nm = re.search(r'\(net_name "([^"]+)"\)', blk) or \
            re.search(r'\(net "([^"]+)"\)', blk)
        if nm:
            out.add(nm.group(1))
    return out


def components(board, net):
    """Union-find over this net's own copper; returns list of components.

    Each component is a dict with the pads it contains and the (x, y, layer)
    points that belong to it, so the router knows where it may start and end.
    """
    parent = {}

    def find(a):
        parent.setdefault(a, a)
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    def union(a, b):
        parent[find(a)] = find(b)

    key = lambda x, y, l: (round(x, 3), round(y, 3), l)
    for n, layer, x1, y1, x2, y2, w in board.segs:
        if n != net:
            continue
        union(key(x1, y1, layer), key(x2, y2, layer))
    for n, x, y, d in board.vias:
        if n != net:
            continue
        ks = [key(x, y, L) for L in COPPER]
        for k in ks[1:]:
            union(ks[0], k)
    # Attach pads to any coincident copper point.
    padkeys = {}
    for i, pad in enumerate(board.pads):
        if pad[0] != net:
            continue
        pk = ("pad", i)
        parent.setdefault(pk, pk)
        padkeys[i] = pk
        for k in list(parent):
            # KiCad connects on geometric overlap, not exact endpoint match.
            # The A* grid is 0.1mm and pad centres are not grid-aligned, so a
            # legitimate connection can land a few tens of microns outside the
            # pad rectangle. Allow half a grid step.
            if isinstance(k[0], float) and pad_hit(pad, k[0], k[1], k[2],
                                                   slack=GRID / 2):
                union(pk, k)
    groups = defaultdict(lambda: {"pads": [], "pts": []})
    for i, pk in padkeys.items():
        groups[find(pk)]["pads"].append(i)
    for k in list(parent):
        if isinstance(k[0], float):
            groups[find(k)]["pts"].append(k)
    # A component can be a bare pad with no copper attached at all (J1.B7 is
    # exactly that). Without this its "pts" list is empty, there is no point
    # for A* to start from, and the link is silently skipped -- so seed every
    # component with its own pad centres on each layer the pad occupies.
    for i, pk in padkeys.items():
        pad = board.pads[i]
        g = groups[find(pk)]
        for L in pad[1]:
            p = (round(pad[2], 3), round(pad[3], 3), L)
            if p not in g["pts"]:
                g["pts"].append(p)
    # Only components that actually contain a pad matter electrically.
    return [g for g in groups.values() if g["pads"]]


# -------------------------------------------------------------- obstacles --
class Obstacles:
    """Clearance oracle: is a point on a layer clear of all FOREIGN copper?"""

    def __init__(self, board, net):
        self.net = net
        self.segs = [s for s in board.segs if s[0] != net]
        self.vias = [v for v in board.vias if v[0] != net]
        self.pads = [p for p in board.pads if p[0] != net]
        # Foreign copper is what `clear` judges, but some callers need to
        # know about pads on the via's OWN net too -- same-net copper is
        # exempt from the oracle by design, so a via placed by this net
        # would never see them. Indexed separately so `clear` keeps its
        # meaning.
        self.padgrid = defaultdict(list)
        # Keepout polygons per copper layer: (xmin, ymin, xmax, ymax, pts).
        self.keepouts = defaultdict(list)
        for layers, pts in getattr(board, "keepouts", ()):
            xs, ys = [q[0] for q in pts], [q[1] for q in pts]
            for L in layers:
                self.keepouts[L].append((min(xs), min(ys), max(xs), max(ys), pts))
        # Spatial bucketing keeps the per-point query cheap.
        self.cell = 2.0
        self.grid = defaultdict(list)
        # Insertion must cover every cell the obstacle can influence: its
        # own half-extent, plus CLEARANCE, plus the largest query halo the
        # router ever uses (a 1.0mm power track's half-width). A query
        # then only needs its own cell. The previous radii under-covered
        # by up to a full cell -- vias were inserted into ONE cell -- and
        # queries near a cell boundary missed obstacles just across it
        # (measured on the mini board: 144 hairline clearance violations
        # and 15 track-via shorts, every one a neighbouring-cell miss).
        reach = CLEARANCE + 0.5 + 0.05
        for s in self.segs:
            for c in self._cells_seg(s[2], s[3], s[4], s[5],
                                     s[6] / 2 + reach):
                self.grid[c].append(("s", s))
        for v in self.vias:
            for c in self._cells_box(v[1], v[2], v[3] / 2 + reach):
                self.grid[c].append(("v", v))
        for p in self.pads:
            for c in self._cells_box(p[2], p[3],
                                     math.hypot(p[4], p[5]) / 2 + reach):
                self.grid[c].append(("p", p))
        for p in board.pads:
            for c in self._cells_box(p[2], p[3],
                                     math.hypot(p[4], p[5]) / 2 + reach):
                self.padgrid[c].append(p)

    def _cell(self, x, y):
        return (int(x // self.cell), int(y // self.cell))

    def _cells_box(self, x, y, r):
        out = set()
        for gx in range(int((x - r) // self.cell), int((x + r) // self.cell) + 1):
            for gy in range(int((y - r) // self.cell), int((y + r) // self.cell) + 1):
                out.add((gx, gy))
        return out

    def _cells_seg(self, x1, y1, x2, y2, r):
        out = set()
        n = max(1, int(math.hypot(x2 - x1, y2 - y1) / self.cell) + 1)
        for i in range(n + 1):
            t = i / n
            out |= self._cells_box(x1 + t * (x2 - x1), y1 + t * (y2 - y1), r)
        return out

    def in_pad(self, x, y, halo, layer=None):
        """Does a disc of radius `halo` touch ANY pad, this net's included?

        `layer` restricts the test to pads present on that layer; a via
        drills every layer, so it asks about all of them and leaves it None.
        """
        for p in self.padgrid.get(self._cell(x, y), ()):
            if layer is not None and layer not in p[1]:
                continue
            if rect_dist(x, y, p[2], p[3], p[4], p[5], p[6]) < halo:
                return True
        return False

    def clear(self, x, y, layer, halo):
        """True if a disc of radius `halo` at (x,y,layer) touches no foreign copper.

        A copper keepout polygon on `layer` blocks the point when it is
        inside it or within halo + CLEARANCE of it (same margin as copper).
        """
        if self.keepouts:
            m = halo + CLEARANCE
            for x0, y0, x1, y1, pts in self.keepouts.get(layer, ()):
                if x0 - m <= x <= x1 + m and y0 - m <= y <= y1 + m \
                        and point_poly_dist(x, y, pts) < m:
                    return False
        for kind, it in self.grid.get(self._cell(x, y), ()):
            if kind == "s":
                _, sl, x1, y1, x2, y2, w = it
                if sl != layer:
                    continue
                if seg_pt_dist(x1, y1, x2, y2, x, y) < halo + w / 2 + CLEARANCE:
                    return False
            elif kind == "v":
                _, vx, vy, d = it
                if math.hypot(vx - x, vy - y) < halo + d / 2 + CLEARANCE:
                    return False
            else:
                _, layers, px, py, w, h, rot = it[:7]
                if layer not in layers:
                    continue
                if is_round_hole(it):
                    if hole_dist(x, y, it) < halo + CLEARANCE:
                        return False
                    continue
                if rect_dist(x, y, px, py, w, h, rot) < halo + CLEARANCE:
                    return False
        return True


# ------------------------------------------------------------------ A* -----
def route(board, obs, net, src, dst, width, bbox, max_nodes=400000,
          allowed_layers=None, via_dia=None, no_via_in_pad=False):
    """A* from any point in `src` to any point in `dst`. Returns (segs, vias).

    `allowed_layers` restricts which copper layers the path may STEP on and
    a via may LAND on; via clearance still checks every physical layer,
    because the barrel drills through all of them. None = all of COPPER.

    The path comes back on the grid, staircase and all. Straightening is a
    separate, later step (`straighten`) -- doing it here would let an early
    net cut a corner through a channel a later net still needs.
    """
    own_vias = [(v[1], v[2]) for v in board.vias if v[0] == net]
    vdia = VIA_DIA if via_dia is None else via_dia
    allowed = set(range(len(COPPER))) if allowed_layers is None \
        else {COPPER.index(L) for L in allowed_layers}
    halo = width / 2.0
    x0, y0, x1, y1 = bbox
    gx0, gy0 = int(x0 / GRID), int(y0 / GRID)
    gx1, gy1 = int(x1 / GRID), int(y1 / GRID)
    # Copper must keep EDGE_CLEAR off the board outline; the search bbox
    # only clamps to the outline itself, so tracks (and via barrels, which
    # stick out further when halo < VIA_DIA/2) get their own inset.
    ebx0, eby0 = board.bbox[0] + EDGE_CLEAR + halo, \
        board.bbox[1] + EDGE_CLEAR + halo
    ebx1, eby1 = board.bbox[2] - EDGE_CLEAR - halo, \
        board.bbox[3] - EDGE_CLEAR - halo
    vbx0, vby0 = board.bbox[0] + EDGE_CLEAR + vdia / 2, \
        board.bbox[1] + EDGE_CLEAR + vdia / 2
    vbx1, vby1 = board.bbox[2] - EDGE_CLEAR - vdia / 2, \
        board.bbox[3] - EDGE_CLEAR - vdia / 2

    def ok(ix, iy, li):
        if li not in allowed:
            return False
        x, y = ix * GRID, iy * GRID
        if not (gx0 <= ix <= gx1 and gy0 <= iy <= gy1):
            return False
        if not (ebx0 <= x <= ebx1 and eby0 <= y <= eby1):
            return False
        return obs.clear(x, y, COPPER[li], halo)

    starts, goals = set(), set()
    for pts, bag in ((src, starts), (dst, goals)):
        for (px, py, pl) in pts:
            li = COPPER.index(pl)
            if li not in allowed:
                continue
            # Grid-snapping can move an off-grid point INTO an obstacle's
            # clearance ring (measured: a stub tip 0.575mm from a via
            # snapped to 0.566 and, start cells being exempt, emitted an
            # illegal connector). Prefer a legal cell among the snap and
            # its neighbours; keep the raw snap only if none is legal
            # (tips in tight-but-legal fanout geometry still work).
            cx, cy = int(round(px / GRID)), int(round(py / GRID))
            cands = [(cx, cy), (cx + 1, cy), (cx - 1, cy),
                     (cx, cy + 1), (cx, cy - 1)]
            legal = [c for c in cands
                     if math.hypot(c[0] * GRID - px, c[1] * GRID - py)
                     <= GRID and ok(c[0], c[1], li)]
            if legal:
                bag.add((legal[0][0], legal[0][1], li))
            else:
                bag.add((cx, cy, li))
    if not starts or not goals:
        return None
    goal_xy = [(gx * GRID, gy * GRID) for gx, gy, _ in goals]

    def h(ix, iy):
        x, y = ix * GRID, iy * GRID
        return min(math.hypot(x - gx, y - gy) for gx, gy in goal_xy) / GRID

    openq = []
    for s in starts:
        heapq.heappush(openq, (h(s[0], s[1]), 0.0, s, None))
    came, best, seen = {}, {}, 0
    STEPS = [(1, 0, 1.0), (-1, 0, 1.0), (0, 1, 1.0), (0, -1, 1.0),
             (1, 1, 1.414), (1, -1, 1.414), (-1, 1, 1.414), (-1, -1, 1.414)]
    while openq:
        f, g, cur, prev = heapq.heappop(openq)
        if cur in came:
            continue
        came[cur] = prev
        seen += 1
        if seen > max_nodes:
            return None
        if cur in goals:
            # reconstruct
            path, n = [], cur
            while n is not None:
                path.append(n)
                n = came[n]
            path.reverse()
            return _emit(path, net, width, vdia)
        ix, iy, li = cur
        for dx, dy, c in STEPS:
            nx, ny = ix + dx, iy + dy
            if (nx, ny, li) in came or not ok(nx, ny, li):
                continue
            # A diagonal step's 45-degree segment cuts the corner of any
            # obstacle that both endpoint checks clear (measured: DRC
            # clearance misses up to 0.075mm against pad corners). Allow
            # it only when both orthogonal neighbours are clear too, AND
            # the segment midpoint itself (the four node checks still
            # admit ~0.01mm undercuts against via barrels -- measured).
            if dx and dy:
                if not (ok(ix + dx, iy, li) and ok(ix, iy + dy, li)):
                    continue
                if not obs.clear((ix + dx / 2) * GRID,
                                 (iy + dy / 2) * GRID, COPPER[li], halo):
                    continue
            ng = g + c
            if ng < best.get((nx, ny, li), 1e18):
                best[(nx, ny, li)] = ng
                heapq.heappush(openq, (ng + h(nx, ny), ng, (nx, ny, li), cur))
        for nl in allowed:
            if nl == li or (ix, iy, nl) in came:
                continue
            if not (vbx0 <= ix * GRID <= vbx1 and
                    vby0 <= iy * GRID <= vby1):
                continue
            # Optionally keep vias off ALL pad copper, own net included.
            if no_via_in_pad and obs.in_pad(ix * GRID, iy * GRID,
                                            vdia / 2 + 0.05):
                continue
            # A via must clear foreign copper on EVERY layer it passes.
            if not all(obs.clear(ix * GRID, iy * GRID, COPPER[k], vdia / 2)
                       for k in range(len(COPPER))):
                continue
            # ...and keep hole-to-hole distance from the net's OWN vias too
            # (same-net barrels may touch, but drills must stay 0.25mm
            # apart; without this the router stacks a second via next to --
            # or exactly on -- an earlier one of the same net).
            if any(math.hypot(vx - ix * GRID, vy - iy * GRID) < 0.6
                   for vx, vy in own_vias):
                continue
            ng = g + VIA_COST
            if ng < best.get((ix, iy, nl), 1e18):
                best[(ix, iy, nl)] = ng
                heapq.heappush(openq, (ng + h(ix, iy), ng, (ix, iy, nl), cur))
    return None


def vias_in_pads(board):
    """Vias whose barrel overlaps SMD pad copper of ANY net.

    Returns [(via, ref, pad)] with via = (net, x, y, dia) and pad the full
    Board.pads tuple (pad[7] is the footprint ref, pad[8] the pad name).
    SMD = a pad on fewer than all copper layers (through-hole pads span all).
    """
    out = []
    for v in board.vias:
        for p in board.pads:
            if len(p[1]) >= len(COPPER):
                continue
            if rect_dist(v[1], v[2], p[2], p[3], p[4], p[5], p[6]) < v[3] / 2:
                out.append((v, p[7], p))
    return out


def acute_junctions(segs, min_deg=30.0):
    """Same-net, same-layer segment pairs meeting at an angle < min_deg.

    `segs` uses Board.segs tuples: (net, layer, x1, y1, x2, y2, width).
    Pairs meet where they share an endpoint, or where one's endpoint lies on
    the other's interior (a tee). The angle is between the two segments'
    directions leaving the junction, so a straight continuation is 180 and
    fine. Returns [(segA, segB, (x, y), angle_deg)].
    """
    eps = 1e-4
    out = []
    groups = defaultdict(list)
    for s in segs:
        if math.hypot(s[4] - s[2], s[5] - s[3]) > eps:
            groups[(s[0], s[1])].append(s)

    def ang(ax, ay, bx, by):
        c = (ax * bx + ay * by) / (math.hypot(ax, ay) * math.hypot(bx, by))
        return math.degrees(math.acos(max(-1.0, min(1.0, c))))

    for g in groups.values():
        seen = set()
        for i, a in enumerate(g):
            for j in range(i + 1, len(g)):
                b = g[j]
                ends_a = ((a[2], a[3], a[4], a[5]), (a[4], a[5], a[2], a[3]))
                ends_b = ((b[2], b[3], b[4], b[5]), (b[4], b[5], b[2], b[3]))
                cands = []   # (junction pt, dir a, dir b)
                for ax, ay, ox, oy in ends_a:
                    for bx, by, px, py in ends_b:
                        if math.hypot(ax - bx, ay - by) <= eps:
                            cands.append(((ax, ay), (ox - ax, oy - ay),
                                          (px - bx, py - by)))
                if not cands:
                    for (s1, s2, e1) in ((a, b, ends_a), (b, a, ends_b)):
                        for ex, ey, ox, oy in e1:
                            if seg_pt_dist(s2[2], s2[3], s2[4], s2[5],
                                           ex, ey) > eps:
                                continue
                            d = ((ox - ex, oy - ey))
                            for qx, qy in ((s2[4], s2[5]), (s2[2], s2[3])):
                                cands.append(((ex, ey), d, (qx - ex, qy - ey)))
                for pt, da, db in cands:
                    th = ang(da[0], da[1], db[0], db[1])
                    key = (i, j, round(pt[0], 3), round(pt[1], 3))
                    if th < min_deg and key not in seen:
                        seen.add(key)
                        out.append((a, b, pt, th))
    return out


def _emit(path, net, width, vdia=VIA_DIA):
    """Collapse a grid path into straight runs + vias."""
    segs, vias = [], []
    run = [path[0]]
    for node in path[1:]:
        if node[2] != run[-1][2]:                       # layer change -> via
            _flush(run, segs, net, width)
            vias.append((net, run[-1][0] * GRID, run[-1][1] * GRID, vdia))
            run = [node]
            continue
        if len(run) >= 2:
            ax = run[-1][0] - run[-2][0]
            ay = run[-1][1] - run[-2][1]
            bx = node[0] - run[-1][0]
            by = node[1] - run[-1][1]
            if (ax, ay) != (bx, by):                    # direction change
                _flush(run, segs, net, width)
                run = [run[-1]]
        run.append(node)
    _flush(run, segs, net, width)
    return segs, vias


def _flush(run, segs, net, width):
    if len(run) < 2:
        return
    a, b = run[0], run[-1]
    if a[:2] == b[:2]:
        return
    segs.append((net, COPPER[a[2]], a[0] * GRID, a[1] * GRID,
                 b[0] * GRID, b[1] * GRID, width))


def chord_clear(obs, layer, width, x1, y1, x2, y2, step=GRID / 4, bbox=None):
    """True when the straight chord keeps `width/2` off all foreign copper.

    Sampling at GRID/4 leaves gaps under 1um between the sample discs -- an
    order below the clearances being judged.

    `bbox` is the board outline. obs knows nothing about it, and a chord is
    free to bulge towards an edge that the polyline it replaces kept away
    from -- so both ends are required to sit inside the EDGE_CLEAR inset,
    which (the inset being a rectangle, and rectangles being convex) puts
    the whole chord inside it too. Grid-routed points are already inside by
    construction; hand-placed escape geometry is not checked anywhere else.
    """
    if bbox is not None:
        m = EDGE_CLEAR + width / 2.0
        if not (bbox[0] + m <= min(x1, x2) and max(x1, x2) <= bbox[2] - m
                and bbox[1] + m <= min(y1, y2) and max(y1, y2) <= bbox[3] - m):
            return False
    n = max(2, int(math.hypot(x2 - x1, y2 - y1) / step))
    for i in range(n + 1):
        t = i / n
        if not obs.clear(x1 + (x2 - x1) * t, y1 + (y2 - y1) * t,
                         layer, width / 2.0):
            return False
    return True


def straighten(pts, reach):
    """Line-of-sight simplification: keep the corners the geometry needs.

    `pts` is a polyline; `reach(a, b)` says whether the straight chord from
    point a to point b is legal. Returns the subset of `pts` that survives,
    first and last always included.

    A* walks a 0.1mm grid in eight directions, so any line that is not
    exactly 0/45/90/135 degrees arrives as an alternating staircase. Pulling
    the string tight removes it: from each anchor take the farthest point
    still reachable by a legal chord, keep that one, carry on from it.

    The far end is found by doubling and then bisecting, which assumes a
    chord that is blocked stays blocked as it grows -- not true in general.
    A miss costs one extra corner and nothing else: every chord that
    survives has been checked, so the result is never illegal.
    """
    if len(pts) < 3:
        return list(pts)
    out, i = [pts[0]], 0
    while i < len(pts) - 1:
        far, j = i + 1, i + 2
        while j < len(pts) and reach(pts[i], pts[j]):
            far, j = j, i + 2 * (j - i)
        lo, hi = far, min(len(pts) - 1, j)
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if reach(pts[i], pts[mid]):
                lo = mid
            else:
                hi = mid - 1
        out.append(pts[lo])
        i = lo
    return out


def width_for(board, net):
    """Match the width the net already uses, so healed copper looks native."""
    ws = [s[6] for s in board.segs if s[0] == net]
    return min(ws) if ws else DEFAULT_WIDTH


# ----------------------------------------------------------------- main ----
def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("board")
    ap.add_argument("--nets", nargs="*", help="restrict to these nets")
    ap.add_argument("--in-place", action="store_true",
                    help="overwrite the board (default: write <board>.healed.kicad_pcb)")
    ap.add_argument("--margin", type=float, default=8.0,
                    help="search box padding around the two components, mm")
    ap.add_argument("--allow-poured", action="store_true",
                    help="also heal nets that have a copper zone (unsafe: zone "
                         "fill is not modelled, see note in main)")
    ap.add_argument("--stitch", nargs="*", default=[], metavar="REF.PAD",
                    help="drop a stitching via beside these pads to tie them "
                         "into their net's pour, e.g. U5.4")
    args = ap.parse_args()

    b = Board(args.board)
    log(f"board: {len(b.pads)} pads, {len(b.segs)} segments, {len(b.vias)} vias, "
        f"outline {b.bbox[2]-b.bbox[0]:g} x {b.bbox[3]-b.bbox[1]:g} mm")

    nets = sorted({p[0] for p in b.pads if p[0]})
    if args.nets:
        nets = [n for n in nets if n in args.nets]

    # Nets carried by a copper pour are NOT safely healable here: this router
    # models tracks, vias and pads but not filled zones, so a poured net looks
    # shattered into dozens of components when it is actually fine. Healing it
    # would carpet the board in unnecessary copper. (Observed: GND reported 36
    # components and 35 "gaps" when KiCad says only one pad is truly loose.)
    # For a poured net the correct fix is a stitching via to the pour, not a
    # track -- see --stitch.
    poured = poured_nets(b)
    skipped = [n for n in nets if n in poured]
    if skipped and not args.allow_poured:
        log(f"skipping poured net(s) {', '.join(sorted(skipped))} -- "
            f"zone fill is not modelled; use --stitch for those")
        nets = [n for n in nets if n not in poured]

    split = []
    for n in nets:
        comps = components(b, n)
        if len(comps) > 1:
            split.append((n, comps))
    log(f"\nsplit nets: {len(split)}")
    for n, comps in split:
        log(f"  {n}: {len(comps)} components "
            f"-> {len(comps)-1} link(s) needed")

    all_segs, all_vias, failed = [], [], []
    for n, comps in split:
        obs = Obstacles(b, n)
        w = width_for(b, n)
        # Greedily join the nearest pair until one component remains.
        while len(comps) > 1:
            best = None
            for i in range(len(comps)):
                for j in range(i + 1, len(comps)):
                    for pa in comps[i]["pts"] or []:
                        for pb in comps[j]["pts"] or []:
                            d = math.hypot(pa[0] - pb[0], pa[1] - pb[1])
                            if best is None or d < best[0]:
                                best = (d, i, j)
            if best is None:
                break
            d, i, j = best
            xs = [p[0] for p in comps[i]["pts"] + comps[j]["pts"]]
            ys = [p[1] for p in comps[i]["pts"] + comps[j]["pts"]]
            bbox = (min(xs) - args.margin, min(ys) - args.margin,
                    max(xs) + args.margin, max(ys) + args.margin)
            r = route(b, obs, n, comps[i]["pts"], comps[j]["pts"], w, bbox)
            if r is None:
                failed.append((n, d))
                log(f"  FAILED {n}: no legal path for a {d:.2f}mm gap")
                break
            segs, vias = r
            all_segs += segs
            all_vias += vias
            # Merge and let the new copper count as connective tissue.
            for s in segs:
                b.segs.append(s)
            for v in vias:
                b.vias.append((v[0], v[1], v[2], VIA_DIA))
            obs = Obstacles(b, n)
            merged = dict(comps[i])
            merged["pads"] = comps[i]["pads"] + comps[j]["pads"]
            merged["pts"] = comps[i]["pts"] + comps[j]["pts"] + \
                [(s[2], s[3], s[1]) for s in segs] + [(s[4], s[5], s[1]) for s in segs]
            comps = [c for k, c in enumerate(comps) if k not in (i, j)] + [merged]
            log(f"  {n}: joined a {d:.2f}mm gap with {len(segs)} segment(s), "
                f"{len(vias)} via(s)")

    # -- stitching vias for pads stranded from their own pour ---------------
    # A poured net reaches most pads through the zone fill. When one pad is
    # missed, the fix is a via next to it (which the pour then engulfs on the
    # far layer) plus a short stub -- NOT a long track across the board.
    for spec in args.stitch:
        ref, _, pnum = spec.partition(".")
        idx = None
        for i, p in enumerate(b.pads):
            if p[7] == ref and p[8] == pnum:
                idx = i
                break
        if idx is None:
            log(f"  stitch {spec}: pad not found")
            continue
        net, layers, px, py, pw, ph, prot = b.pads[idx][:7]
        obs = Obstacles(b, net)
        w = width_for(b, net)
        placed = False
        # Bias the search away from the owning footprint's centre so the via
        # lands outside the package rather than under it (a via under a USON
        # invites solder wicking and is awkward to inspect).
        own = [q for q in b.pads if q[7] == ref]
        ox = sum(q[2] for q in own) / len(own)
        oy = sum(q[3] for q in own) / len(own)
        out_ang = math.degrees(math.atan2(py - oy, px - ox))
        angles = sorted(range(0, 360, 10),
                        key=lambda d: abs((d - out_ang + 180) % 360 - 180))
        # Spiral outward for the nearest spot a via fits on every layer, with
        # a clear straight stub back to the pad.
        for r in [x * 0.1 for x in range(8, 40)]:
            for adeg in angles:
                a = math.radians(adeg)
                vx, vy = px + r * math.cos(a), py + r * math.sin(a)
                if not all(obs.clear(vx, vy, L, VIA_DIA / 2) for L in COPPER):
                    continue
                n = max(2, int(r / GRID))
                if not all(obs.clear(px + (vx - px) * k / n,
                                     py + (vy - py) * k / n,
                                     COPPER[0], w / 2) for k in range(1, n + 1)):
                    continue
                all_segs.append((net, COPPER[0], px, py, round(vx, 3), round(vy, 3), w))
                all_vias.append((net, round(vx, 3), round(vy, 3)))
                log(f"  stitch {spec}: via at ({vx:.3f},{vy:.3f}), "
                    f"{r:.2f}mm stub on {COPPER[0]}")
                placed = True
                break
            if placed:
                break
        if not placed:
            failed.append((spec, 0.0))
            log(f"  FAILED stitch {spec}: no clear via site within 4mm")

    log(f"\nnew copper: {len(all_segs)} segments, {len(all_vias)} vias")
    if failed:
        log("UNSOLVED (reported, not fudged):")
        for n, d in failed:
            log(f"   {n}: {d:.2f}mm gap")
    out = args.board if args.in_place else args.board.replace(".kicad_pcb",
                                                              ".healed.kicad_pcb")
    if b.append(all_segs, all_vias, out):
        log(f"wrote {out}")
    else:
        log("nothing to write")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
