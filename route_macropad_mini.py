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
W_QSPI = 0.08       # QSPI's escape stubs sit in the same tight row PLUS the
                    # USB dive corridor overlaps it (Note 4's "USB via
                    # pocket" and the QSPI escape row are the same
                    # rectangle) -- even W_ESCAPE is too wide for six
                    # signals plus USB to coexist there; verified this is a
                    # via-clearance (not search-radius) limit: neither a
                    # bigger margins tuple nor F.Cu as a third layer changes
                    # the outcome, only trace width does

def _route_direct(board, plan, net, src, dst, width, layers,
                   margins=(6.0, 12.0, 24.0)):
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
                     allowed_layers=layers)
        if r is not None:
            segs, vias = r
            plan.commit(board, segs, vias)
            return True
    plan.worklist.append((net, dst))
    return False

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
    # the interference. Six signals plus USB still don't all fit through
    # that row on the FIRST try at W_QSPI: whichever net goes last can get
    # sealed into a same-net-only pocket right at its own stub, with A*
    # exhausting its open queue in under 30 nodes -- independent of trace
    # width or margin, since the ladder alone never rescues it (confirmed
    # by sweeping both against the real route_chain result). What does
    # rescue it: an explicit waypoint south of U5 (west-column pads U5.5/
    # U5.6/U5.7 face north into the row; the east-column pads U5.1/U5.2/
    # U5.3 that share this problem are one hop further from it), which
    # walks the hop around the entire contested corridor instead of asking
    # A* to find that detour on its own from a tiny local pocket. Net order
    # below (verified empirically) leaves at most one net needing this
    # rescue; the width/layer ladder still runs first in case a future
    # edit changes which one that is.
    qspi_layers = ["B.Cu", "In2.Cu"]
    qspi_via_south = (55.0, 37.5, "B.Cu")   # clear of U5's own footprint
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
        for w in (W_ESCAPE, 0.10, 0.06):
            for layers in (qspi_layers, SIGNAL_LAYERS):
                if route_chain(board, plan, net, list(targets),
                              width=w, layers=layers):
                    return
                for t in targets:
                    clear(t)
        # Last resort: an explicit stub -> waypoint -> pad chain, a
        # documented deviation per the brief's Note 8 for a chain that
        # starves past the normal ladder. Uses the U1 stub tip specifically
        # (not net_points, which would also include the still-bare target
        # pad -- exactly the pad closest to this waypoint, so a route_chain-
        # style "everything the net owns" src would connect the waypoint
        # back to the pad it's trying to reach instead of to the stub).
        last = targets[-1]
        pin = qspi_pins[net]
        stub = [(tips[pin][0], tips[pin][1], "B.Cu")]
        dst = pad_pts(board, *last)
        if (_route_direct(board, plan, net, stub, [qspi_via_south], W_QSPI,
                          qspi_layers)
                and _route_direct(board, plan, net, [qspi_via_south], dst,
                                  W_QSPI, qspi_layers)):
            return
        clear(last)
        plan.worklist.append((net, last))

    # QSPI_SD1 goes first, via an explicit east-In2 bypass chain: routed
    # after the others, its stub gets sealed into a same-net pocket by the
    # west corridor they consume (see note above). (70.9, 33.0) is a via
    # site clear on every copper layer on the stub-only state, before any
    # QSPI net has routed -- confirmed directly against the board.
    hn.log("phase_critical: QSPI_SD1")
    route_chain(board, plan, "QSPI_SD1", [(70.9, 33.0, "In2.Cu"), ("U5", "2")],
                layers=["B.Cu", "In2.Cu"])

    route_qspi("QSPI_SD0", ("U5", "5"))
    route_qspi("QSPI_SCLK", ("U5", "6"))

    # QSPI_SD3 is the corridor's sixth net -- the B.Cu west corridor holds
    # only five, so like SD1 it goes around on In2 via the east corridor.
    # Proven from the worst-case committed state: 3 vias, no starvation.
    hn.log("phase_critical: QSPI_SD3")
    route_chain(board, plan, "QSPI_SD3", [(70.9, 36.5, "In2.Cu"), ("U5", "7")],
                layers=["B.Cu", "In2.Cu"])

    route_qspi("QSPI_SS", ("U5", "1"), ("R9", "2"))
    route_qspi("QSPI_SD2", ("U5", "3"))

if __name__ == "__main__":
    pass
