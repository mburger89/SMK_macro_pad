#!/usr/bin/env python3
"""Route the mini board. Computes with heal_nets' engine; emits either a
JSON payload shaped for the KiCad MCP (pcb_add_tracks / pcb_add_vias -- the
primary path, lands as undo steps in the open editor) or via file-append
for headless runs and tests. See docs/superpowers/specs/2026-08-15-mini-
routing-design.md. Refuses an already-routed board: the sanctioned re-run
is regenerate-then-route, and the day this board is hand-edited that
refusal is what protects the edits."""
import json, sys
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

if __name__ == "__main__":
    pass
