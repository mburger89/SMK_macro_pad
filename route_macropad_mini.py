#!/usr/bin/env python3
"""Route the mini board. Computes with heal_nets' engine; emits either a
JSON payload shaped for the KiCad MCP (pcb_add_tracks / pcb_add_vias -- the
primary path, lands as undo steps in the open editor) or via file-append
for headless runs and tests. See docs/superpowers/specs/2026-08-15-mini-
routing-design.md. Refuses an already-routed board: the sanctioned re-run
is regenerate-then-route, and the day this board is hand-edited that
refusal is what protects the edits."""
import json, math, sys
import heal_nets as hn

BOARD_PATH = "smk_macropad_mini/smk_macropad_mini.kicad_pcb"
SIGNAL_LAYERS = ["F.Cu", "In2.Cu", "B.Cu"]     # In1.Cu is the GND plane
W_STUB, W_SIG = 0.15, 0.25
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

def escape_fanout(board, plan):
    """Commit radial escape stubs for every used U1 pin plus the thermal via
    grid. Returns {pin_number: (tip_x, tip_y)} for the pins that got a stub.

    Face is derived from each pad's own coordinates (dominant axis off the
    package centre) -- never hardcoded -- so the back-side mirror baked into
    the pad positions is honoured automatically. Rank alternates 0/1 by a
    pin's position in its face's own sorted list (by the coordinate running
    along that face), independent of which pins are actually used, so two
    physically adjacent escapes are never both the short rank.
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
    for face, plist in faces.items():
        nx, ny = NORMAL[face]
        for rank, p in enumerate(plist):
            net, _layers, x, y = p[0], p[1], p[2], p[3]
            pin = int(p[8])
            if not net or net == "GND":
                continue          # unused, or pin 19/TESTEN -- plane feeds it
            tx0 = x + nx * PAD_TIP_OFFSET
            ty0 = y + ny * PAD_TIP_OFFSET
            length = STUB_LEN[rank % 2]
            tx1 = tx0 + nx * length
            ty1 = ty0 + ny * length
            segs.append((net, "B.Cu", tx0, ty0, tx1, ty1, W_STUB))
            tips[pin] = (tx1, ty1)

    plan.commit(board, segs, [])

    vias = [("GND", cx + dx, cy + dy)
            for dx in (-THERMAL_STEP, 0, THERMAL_STEP)
            for dy in (-THERMAL_STEP, 0, THERMAL_STEP)]
    plan.commit(board, [], vias)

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

def usb_skew(plan):
    """|sum of USB_DM segment lengths - sum of USB_DP segment lengths|, in mm.
    A rough proxy for the two differential legs being length-matched."""
    def total(net):
        return sum(math.hypot(x2 - x1, y2 - y1)
                   for n, L, x1, y1, x2, y2, w in plan.segs if n == net)
    return abs(total("USB_DM") - total("USB_DP"))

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
    # 1) Crystal -- both legs stay on B.Cu (no vias: a via needs 2 layers).
    hn.log("phase_critical: XIN")
    route_chain(board, plan, "XIN", [("Y1", "1"), ("C20", "1")],
                layers=["B.Cu"])
    hn.log("phase_critical: XOUT")
    route_chain(board, plan, "XOUT", [("Y1", "2"), ("C21", "1")],
                layers=["B.Cu"])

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
        _route_direct(board, plan, net, pad_pts(board, "U4", u4_pads[0]),
                     pad_pts(board, "U4", u4_pads[1]), W_ESCAPE, usb_layers)
        _route_direct(board, plan, net, pad_pts(board, "J1", j1_pads[0]),
                     pad_pts(board, "J1", j1_pads[1]), W_ESCAPE, usb_layers)
        _route_direct(board, plan, net, stub + wp, u4, W_ESCAPE, usb_layers)
        if u4_j1_via is None:
            _route_direct(board, plan, net, u4, j1, W_ESCAPE, usb_layers)
        else:
            _route_direct(board, plan, net, u4, [u4_j1_via], W_ESCAPE, usb_layers)
            _route_direct(board, plan, net, [u4_j1_via], j1, W_ESCAPE, usb_layers)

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
    route_usb_leg("USB_DM", 46, (66.8, 31.8, "F.Cu"), ("1", "6"), ("A7", "B7"),
                  u4_j1_via=(20.3, 16.0, "F.Cu"))
    route_usb_leg("USB_DP", 47, (66.0, 31.8, "F.Cu"), ("3", "4"), ("A6", "B6"))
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

    def route_qspi(net, *targets):
        hn.log(f"phase_critical: {net}")
        if route_chain(board, plan, net, list(targets),
                       width=W_QSPI, layers=qspi_layers):
            return

        def clear(t):
            plan.worklist[:] = [w for w in plan.worklist if w != (net, t)]

        for t in targets:
            clear(t)
        # Layer-only ladder -- W_QSPI is already the legal floor (0.15mm),
        # so there is no lower width left to neck down to. A net that still
        # doesn't fit through the west corridor at legal width and either
        # layer set needs an explicit In2.Cu bypass chain instead (see the
        # four bypasses below); a prior version of this function papered
        # over that with a stub->waypoint->pad fallback at sub-floor width
        # that also mismatched its own worklist bookkeeping on partial
        # failure -- removed rather than fixed, since the explicit bypass
        # chains are simpler and honest about what's actually happening.
        if route_chain(board, plan, net, list(targets),
                       width=W_QSPI, layers=SIGNAL_LAYERS):
            return
        for t in targets:
            clear(t)
        plan.worklist.append((net, targets[-1]))

    hn.log("phase_critical: QSPI_SD2")
    route_chain(board, plan, "QSPI_SD2", [(69.9, 33.3, "In2.Cu"), ("U5", "3")],
                layers=qspi_layers)

    hn.log("phase_critical: QSPI_SD1")
    route_chain(board, plan, "QSPI_SD1", [(70.9, 33.0, "In2.Cu"), ("U5", "2")],
                layers=qspi_layers)

    hn.log("phase_critical: QSPI_SD3")
    route_chain(board, plan, "QSPI_SD3", [(70.9, 36.5, "In2.Cu"), ("U5", "7")],
                layers=qspi_layers)

    hn.log("phase_critical: QSPI_SCLK")
    route_chain(board, plan, "QSPI_SCLK", [(70.9, 37.5, "In2.Cu"), ("U5", "6")],
                layers=qspi_layers)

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
    hn.log("phase_power: VBUS")
    j1_west = _pts(board, ("J1", "B4"), ("J1", "A9"))    # x=14.15
    j1_east = _pts(board, ("J1", "A4"), ("J1", "B9"))    # x=19.05
    _caterpillar(board, plan, "VBUS", [
        j1_west, j1_east, _pts(board, ("U4", "5")), _pts(board, ("C1", "1")),
        _pts(board, ("U2", "4")), _pts(board, ("R4", "1")),
        _pts(board, ("D17", "2")), _pts(board, ("Q1", "1")),
    ])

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

    # U1's whole perimeter -- the escape fan interleaved with the GND
    # thermal via grid, plus phase_critical's own USB dive / RM2_CS/RM2_ON
    # detours / crystal / RUN / SWD stubs -- leaves most of the QFN's supply
    # pins with an escape route, but a handful sit in a genuine dead pocket:
    # a flood fill from the stub tip (every grid point reachable at
    # W_ESCAPE's own width, following vias wherever legal, no destination
    # needed) hits a hard wall within 20 grid steps for U1 pins 45, 50
    # (DVDD), 38 (VBAT_SENSE) and 22 (+3V3) -- verified by literally
    # counting the reachable set (13, 101, 179, and 1 node respectively, vs.
    # 300000+ -- the search cap -- for every OTHER supply pin checked the
    # same way). No width down to the 0.09mm floor and no layer combination
    # changes that: the pocket is topologically sealed by already-committed
    # copper this task may not touch (phase_critical is prior, tested work).
    # Those four pins are left as bare, unrouted pads -- a real gap this
    # phase cannot close, called out in the task report for whoever revisits
    # phase_critical's footprint near U1's QFN.

    # DVDD -- the C11/C12/C13 decoupling row, then U1's pin 23 stub (its
    # only DVDD pin with a way out -- see the note above for 45/50).
    hn.log("phase_power: DVDD")
    dvdd_wp23 = _escape_stub(board, plan, "DVDD", 23, tips)
    _caterpillar_w(board, plan, "DVDD", [
        _pts(board, ("C13", "1")), _pts(board, ("C12", "1")),
        _pts(board, ("C11", "1")), dvdd_wp23,
    ], W_ESCAPE)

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
    _caterpillar_w(board, plan, "ADC_AVDD", [avdd_wp, fb1_2], W_ESCAPE)
    _caterpillar(board, plan, "ADC_AVDD", [fb1_2, _pts(board, ("C6", "1"))])

    # VREG_VIN -- two pads only, no ordering ambiguity, but U1.44's stub
    # needs the same escape as its neighbours, and the whole approach from
    # C10 (across the same congested neighbourhood) stays at W_ESCAPE too.
    hn.log("phase_power: VREG_VIN")
    vin_wp = _escape_stub(board, plan, "VREG_VIN", 44, tips)
    _caterpillar_w(board, plan, "VREG_VIN",
                  [_pts(board, ("C10", "1")), vin_wp], W_ESCAPE)

    # EN_LDO -- SW17 (far west) to the U3/R5 pair (mid-east).
    hn.log("phase_power: EN_LDO")
    _caterpillar(board, plan, "EN_LDO", [
        _pts(board, ("SW17", "2")), _pts(board, ("U3", "3")),
        _pts(board, ("R5", "1")),
    ])

    # VBAT_SENSE -- U1's only pin on this net is 38, one of the sealed
    # pockets called out above, so this phase can only close the divider's
    # own row (R6/R7/C5, increasing x); pin 38 stays bare.
    hn.log("phase_power: VBAT_SENSE")
    _caterpillar(board, plan, "VBAT_SENSE", [
        _pts(board, ("R6", "2")), _pts(board, ("R7", "1")),
        _pts(board, ("C5", "1")),
    ])

    # PROG / STAT / LED_A / LED2_A -- simple two-pad nets.
    hn.log("phase_power: PROG")
    route_chain(board, plan, "PROG", [("U2", "5"), ("R3", "1")])
    hn.log("phase_power: STAT")
    route_chain(board, plan, "STAT", [("U2", "1"), ("LED1", "1")])
    hn.log("phase_power: LED_A")
    route_chain(board, plan, "LED_A", [("R4", "2"), ("LED1", "2")])
    hn.log("phase_power: LED2_A")
    route_chain(board, plan, "LED2_A", [("LED2", "2"), ("R12", "2")])

    # STATUS_LED -- U1's east stub (escaped) down to the LED2/R12 junction.
    # The departure leg stays at W_ESCAPE (same congested neighbourhood as
    # every other U1 tip above); R12 is far off in open territory.
    hn.log("phase_power: STATUS_LED")
    status_wp = _escape_stub(board, plan, "STATUS_LED", 11, tips)
    r12_1 = _pts(board, ("R12", "1"))
    _caterpillar_w(board, plan, "STATUS_LED", [status_wp, r12_1], W_ESCAPE)

    # +3V3's own ring around U1's remaining stubs, last: each stub tip gets
    # its own short `_escape`/`_escape_stub` hop out to clear copper first
    # (verified: every one of these tips refused a direct route_chain hop),
    # then the backbone runs between those escaped waypoints, not the raw
    # tips. `_escape` only guarantees a spot clear at W_ESCAPE's own radius
    # -- verified NOT far enough for the power ladder's 0.4/0.6mm halo -- so
    # the whole stretch between U5's row and FB1 stays at W_ESCAPE via
    # `_caterpillar_w`; the cap row (already routed above) and U3/C4 beyond
    # FB1 (open territory east of U1) are what carry the 0.6mm ladder. Pin
    # 22 (south face) is skipped entirely -- it's one of the sealed pockets
    # called out above (a lone, 1-node-reachable island; not a corridor
    # question at all) -- leaving +3V3 connected through the rest of the
    # ring, which doesn't cost the "at least one 0.6mm segment" requirement
    # already met by the cap row.
    hn.log("phase_power: +3V3 backbone + U1 stubs")
    u5_8 = _pts(board, ("U5", "8"))[0]
    u5_wp = _escape(board, plan, "+3V3", (u5_8[0], u5_8[1]))
    u1_ring = [42, 33, 10, 1, 49, 48]     # walk U1's +3V3 stubs in order
    ring_wps = [_escape_stub(board, plan, "+3V3", p, tips) for p in u1_ring]
    fb1_1 = _pts(board, ("FB1", "1"))
    _caterpillar_w(board, plan, "+3V3", [_pts(board, ("C22", "1")), u5_wp]
                  + ring_wps + [fb1_1], W_ESCAPE, layers=backbone_layers)
    _caterpillar(board, plan, "+3V3",
                [fb1_1, _pts(board, ("U3", "5")), _pts(board, ("C4", "1"))],
                layers=backbone_layers)

    # U6.14/U6.16 are F.Cu-only pads (RM2 is a front-side module) -- unlike
    # every other stop on this backbone, `backbone_layers` (B.Cu/In2.Cu only)
    # would exclude them as a goal entirely (hn.route's goal set comes up
    # empty and it returns None immediately, no congestion required to see
    # that failure) -- SIGNAL_LAYERS is required here so the via down to
    # F.Cu is actually on the table.
    hn.log("phase_power: +3V3 RM2 pads")
    _caterpillar_w(board, plan, "+3V3", [
        ring_wps[-1], _pts(board, ("U6", "14")), _pts(board, ("U6", "16")),
    ], W_ESCAPE)

    # CC1/CC2 -- USB-C configuration-channel pull-downs; both F.Cu, both
    # left unrouted by phase_critical (its own brief only ever mentions the
    # crystal/USB/RM2/SWD-QSPI critical path). J1's A5/B5 pads sit in the
    # same tight F.Cu row as CC1/CC2's neighbours (CC1/CC2 themselves, plus
    # USB_DM/DP's A6/A7/B6/B7 -- all at the connector's 0.5mm pad pitch) --
    # each needs its own escape off J1 before it can widen out to R1/R2.
    hn.log("phase_power: CC1")
    cc1_wp = _escape(board, plan, "CC1", _pts(board, ("J1", "A5"))[0][:2],
                     layer="F.Cu")
    _caterpillar_w(board, plan, "CC1", [cc1_wp, _pts(board, ("R1", "1"))],
                  W_ESCAPE)
    hn.log("phase_power: CC2")
    cc2_wp = _escape(board, plan, "CC2", _pts(board, ("J1", "B5"))[0][:2],
                     layer="F.Cu")
    _caterpillar_w(board, plan, "CC2", [cc2_wp, _pts(board, ("R2", "1"))],
                  W_ESCAPE)

def phase_matrix(board, plan, tips):
    """Route the key matrix: 4 row buses and 4 column buses out of U1's east
    face, plus the 16 per-key diode-to-switch hops.

    ROW/COL buses each start from a stub tip escape_fanout already committed
    and walk outward to their four pads, nearest first, via `_caterpillar_w`
    -- route_chain's weaker guarantee is a bad fit here too: all four pads
    of a bus share one net with nothing else nearby to disambiguate, but a
    wrong nearest-owned-copper pick would still just wire two of the bus's
    own pads together in the wrong order, which is harmless for THIS chain
    (it's a real bus, every pad belongs together) -- the actual reason for
    `_caterpillar_w` here is the In2.Cu requirement: a ROW bus running east
    to west along its diode row's y crosses every intervening key column's
    Ø5.2 centre-hole keepout on B.Cu, and a COL bus's initial east-to-west
    reach from U1's stub crosses the same holes before it ever reaches its
    own north-south corridor.

    U1's east face (pins 1 through 11 -- ROW0-3, COL0-3, +3V3 x2, and
    STATUS_LED -- an unbroken run of used pins with no spare one anywhere in
    it to give a neighbour room) turns out to be oversubscribed: verified by
    exhaustive flood fill (not a node-budget search -- a plain BFS that
    terminates on its own, well under any cap), pin 1's and pin 10's stubs
    (+3V3) and pin 11's (STATUS_LED) each still reach essentially the whole
    board after escape_fanout, but by the time phase_power's own routing
    for THOSE nets has claimed its share of the tight space immediately
    around U1, EVERY ROW/COL pin's stub (pins 2-9) is left in a sealed
    pocket of 1-225 grid points -- not "hard to search", genuinely
    disconnected from the rest of the board at any legal width (0.09mm
    checked explicitly) on any layer, including via In2.Cu (a via needs
    0.3mm clearance on all four layers simultaneously; nothing that close to
    this 0.4mm-pitch row clears that on more than one pin at a time). ROW0
    (pin 2) is additionally boxed in by FB1's own footprint (a 0.9x1.0mm pad
    sitting 0.125mm from its tip) independent of any of this. `_escape_far`
    below still tries -- it is what closes the pins that DO have a way out
    elsewhere in this file -- but for these eight, every attempt is
    expected to fail, and does; see the task report for the full finding.
    """
    row_pins = {0: 2, 1: 3, 2: 4, 3: 5}
    col_pins = {0: 6, 1: 7, 2: 8, 3: 9}
    matrix_layers = ["B.Cu", "In2.Cu"]

    # A stub tip that `_escape_far` can't bridge to its bus (all eight, on
    # the current board -- see this function's docstring) is left as a bare,
    # unrouted U1 pad: not attempted as a route_chain/_caterpillar_w target,
    # so it never lands on `plan.worklist` claiming a fixable failure it
    # isn't. The bus's own diode/switch row still gets built as its own
    # connected run (real, useful copper for whoever relieves U1's east
    # face later) even though nothing currently ties it back to the QFN.
    for r in range(4):
        net = f"ROW{r}"
        hn.log(f"phase_matrix: {net}")
        diodes = [4 * r + 4, 4 * r + 3, 4 * r + 2, 4 * r + 1]  # east -> west
        first = _pts(board, (f"D{diodes[0]}", "1"))
        rest = [_pts(board, (f"D{d}", "1")) for d in diodes[1:]]
        if not _escape_far(board, plan, net, tips[row_pins[r]], first, W_SIG,
                           matrix_layers):
            hn.log(f"phase_matrix: {net} pin stays UNROUTED (sealed pocket)")
        _caterpillar_w(board, plan, net, [first] + rest, W_SIG,
                      layers=matrix_layers)

    for c in range(4):
        net = f"COL{c}"
        hn.log(f"phase_matrix: {net}")
        sws = [c + 1, c + 5, c + 9, c + 13]                    # north -> south
        first = _pts(board, (f"SW{sws[0]}", "2"))
        rest = [_pts(board, (f"SW{s}", "2")) for s in sws[1:]]
        if not _escape_far(board, plan, net, tips[col_pins[c]], first, W_SIG,
                           matrix_layers):
            hn.log(f"phase_matrix: {net} pin stays UNROUTED (sealed pocket)")
        _caterpillar_w(board, plan, net, [first] + rest, W_SIG,
                      layers=matrix_layers)

    for r in range(4):
        for c in range(4):
            n = 4 * r + c + 1
            net = f"N_R{r}C{c}"
            hn.log(f"phase_matrix: {net}")
            route_chain(board, plan, net, [(f"SW{n}", "1"), (f"D{n}", "2")],
                        layers=["B.Cu"])

if __name__ == "__main__":
    pass
