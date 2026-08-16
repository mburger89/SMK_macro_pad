# Mini Board Routing Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Route `smk_macropad_mini` completely by script — 0 unconnected items, clean DRC at JLCPCB 4-layer/1oz limits — with tracks emitted into the live KiCad editor through the MCP bridge.

**Architecture:** A new `route_macropad_mini.py` computes all geometry using `heal_nets.py`'s engine (`Board`, `Obstacles`, `route`, `components`), phase by phase: QFN escape stubs first, then USB pair, gSPI, crystal, power, matrix, GND stitching. The compute layer is pure stdlib and deterministic; emission has two backends — a JSON dump shaped exactly like the MCP `pcb_add_tracks`/`pcb_add_vias` payloads (primary), and `heal_nets.Board.append` file-append (headless/tests).

**Tech Stack:** Python 3 stdlib only. KiCad 10.0.5 via the MCP bridge (`pcb_add_tracks`, `pcb_add_vias`, `pcb_refill_zones`, `pcb_run_drc`, `pcb_render`, `pcb_save`, `kicad_refresh_editor`). `kicad-cli` for headless DRC.

**Spec:** `docs/superpowers/specs/2026-08-15-mini-routing-design.md`

## Global Constraints

- `In1.Cu` is a reserved GND plane: **zero router segments on it, asserted at save time**.
- Layer discipline: F.Cu = north strip + USB pair + long N-S crossings; In2.Cu = power backbone + overflow; B.Cu = band-local, QFN escapes, crystal, matrix.
- Widths (from the board's `TRACK_WIDTHS` presets): escape stubs **0.15**, signals **0.25**, +3V3/VSYS **0.60 necking to 0.40**, VBUS/BAT+ **1.00 necking to 0.40**. Necking only through a pinch, never as a run's default.
- Vias: 0.6 mm dia / 0.3 mm drill (netclass default), through-hole only.
- Clearance 0.2 mm copper-copper (`heal_nets.CLEARANCE`); grid 0.1 mm.
- No track ever passes between two QFN pins (0.2 mm pad-edge gap). All escapes radial, 0.15 mm stubs, two depth ranks 0.4/0.8 mm.
- USB pair length skew ≤ 0.5 mm, measured and reported.
- `route_macropad_mini.py` refuses to run on a board that already contains segments. Never pass `--force` to any generator. `git status --short smk_macropad/` must print nothing before every commit.
- `heal_nets.py`'s CLI behaviour must not change (it still heals the main board). All engine changes backward-compatible.
- Determinism: the computed geometry dump is byte-identical across runs on the same board. No RNG; sorted iteration.
- Tests are plain asserts in `test_macropad_mini.py`, run `python3 test_macropad_mini.py`. Currently 48/48.
- DRC always with zone refill (`pcb_run_drc` defaults on; headless add `--refill-zones`).

---

## Spec deviation, found while reading the engine

The spec lists "NPTH and `*.Cu` pads block all four copper layers" as an
engine *change*. Reading `heal_nets.Board._parse` shows the parser already
expands `"*.Cu"` and `"F&B.Cu"` layer sets to all of `COPPER`. Task 1
therefore **verifies this by test instead of patching it**; code changes
only if a test proves a real hole. The `allowed_layers` change (Task 2) is
real: `route()` hardcodes the module-global `COPPER` list in three places
(start/goal building, grid stepping, via landing).

## Engine facts every task relies on (verified against source)

- `Board.pads` tuples: `(net, layers:set, x, y, w, h, rot, fref, padname)` — ref and pad name are fields 7 and 8.
- `Board.segs`: `(net, layer, x1, y1, x2, y2, width)`. `Board.vias`: `(net, x, y, dia)`.
- `route(board, obs, net, src, dst, width, bbox, max_nodes=400000)` — `src`/`dst` are iterables of `(x, y, layername)`; returns `(segs, vias)` in the tuple shapes above with vias as `(net, x, y)`, or `None` on failure.
- `Obstacles(board, net)` indexes everything *foreign* to `net` from `board.segs/vias/pads` at construction time — so committing plan copper into the in-memory `board.segs`/`board.vias` before building the next net's `Obstacles` makes earlier routing an obstacle automatically.
- `Board.append(new_segs, new_vias, out_path)` writes the file-append output; via layers hardcoded `"F.Cu" "B.Cu"` = through via, correct for this stack.
- `components(board, net)` → list of islands, each holding its pads and `(x, y, layer)` points.
- U1 at (65.5, 37.185) on B.Cu. Faces after mirror: N = QSPI+USB+supplies, E = matrix+STATUS_LED, S = crystal+SWD+RUN, W = RM2 nets. 42 pins used.
- USB via pocket: x 64.8–68.8, y ≈ 30.4–33.2 (between key (0,3)'s leg holes).
- The socket *housing* is not a copper obstacle. B.Cu obstacles are pads, NPTH, copper.

## File structure

| File | Responsibility |
|---|---|
| `heal_nets.py` (modify) | engine only: `allowed_layers` on `route()`; parser fix only if Task 1's tests fail |
| `route_macropad_mini.py` (create) | everything board-specific: phases, widths, waypoints, Gate A, dump, emitters |
| `test_macropad_mini.py` (modify) | all new tests appended, same plain-assert style |
| `smk_macropad_mini/route_geometry.json` (generated) | deterministic dump; the MCP payload; the Gate C artifact |

---

### Task 1: Prove the engine's hole model (tests only, code only if they fail)

**Files:**
- Test: `test_macropad_mini.py`
- Modify (only on test failure): `heal_nets.py` `_parse` / `Obstacles.clear`

**Interfaces:**
- Consumes: `heal_nets.Board`, `heal_nets.Obstacles`, `heal_nets.route`
- Produces: confidence, and two regression tests later tasks assume

- [ ] **Step 1: Write the failing-or-passing tests**

Append above `TESTS = [...]` (add `import heal_nets as hn` next to the other imports):

```python
# ---------------------------------------------------------- routing engine
def _mini_board():
    return hn.Board("smk_macropad_mini/smk_macropad_mini.kicad_pcb")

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
```

`TESTS` entries:

```python
    ("engine: NPTH blocks all layers", test_npth_blocks_every_copper_layer),
    ("engine: via clears all layers", test_via_clearance_checked_on_all_layers),
```

- [ ] **Step 2: Run** `python3 test_macropad_mini.py` — expect **50/50** if the parser is as read. If either fails, the minimal fix lives in `Board._parse`'s layer-set expansion (`"*.Cu" in raw or "F&B.Cu" in raw → set(COPPER)`); make it pass without changing any other behaviour, then re-run the healer's own smoke: `python3 heal_nets.py smk_macropad/smk_macropad.kicad_pcb --nets +3V3 2>&1 | head -5` must still parse and report (do NOT pass `--in-place`).

- [ ] **Step 3: Commit** — `git add test_macropad_mini.py heal_nets.py && git commit -m "Prove the routing engine's NPTH and via hole model by test"`

---

### Task 2: `allowed_layers` on `heal_nets.route()`

**Files:**
- Modify: `heal_nets.py` (`route()` only)
- Test: `test_macropad_mini.py`

**Interfaces:**
- Produces: `route(board, obs, net, src, dst, width, bbox, max_nodes=400000, allowed_layers=None)` — `None` means all of `COPPER` (unchanged behaviour); otherwise a sequence of layer names the path may step on and vias may land on. Via *clearance* still checks every physical layer.

- [ ] **Step 1: Write the failing tests**

```python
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
    got = hn.route(b, obs, "TESTNET",
                   [(30.0, 45.0, "F.Cu")], [(46.0, 45.0, "B.Cu")],
                   0.25, (27.0, 42.0, 49.0, 48.0),
                   allowed_layers=["F.Cu", "B.Cu"])
    assert got is not None
    # the path may only ever exist on the two allowed layers
    segs, vias = got
    assert {s[1] for s in segs} <= {"F.Cu", "B.Cu"}, segs
```

`TESTS` entries follow the naming pattern (`"engine: allowed_layers …"` ×3).

- [ ] **Step 2: Run** — expect 3 failures (`TypeError: unexpected keyword`).

- [ ] **Step 3: Implement.** In `route()`:

```python
def route(board, obs, net, src, dst, width, bbox, max_nodes=400000,
          allowed_layers=None):
    """A* from any point in `src` to any point in `dst`. Returns (segs, vias).

    `allowed_layers` restricts which copper layers the path may STEP on and
    a via may LAND on; via clearance still checks every physical layer,
    because the barrel drills through all of them. None = all of COPPER.
    """
    allowed = set(range(len(COPPER))) if allowed_layers is None \
        else {COPPER.index(L) for L in allowed_layers}
```

Then three guards: in `ok()` add `if li not in allowed: return False`; when
seeding `starts`/`goals`, drop any point whose layer index is not in
`allowed` (and return `None` if that empties either set); in the via loop
change `for nl in range(len(COPPER)):` to `for nl in allowed:`. The
all-layer barrel-clearance check stays untouched.

- [ ] **Step 4: Run** — expect **53/53**. Also re-run the healer smoke from Task 1 Step 2 (no `--in-place`).

- [ ] **Step 5: Commit** — `"Add allowed_layers to heal_nets.route so a plane layer can be reserved"`

---

### Task 3: `route_macropad_mini.py` scaffold — plan model, dump, emitters, refusal

**Files:**
- Create: `route_macropad_mini.py`
- Test: `test_macropad_mini.py`

**Interfaces:**
- Produces (module `route_macropad_mini`, import-safe, build guarded behind `__main__`):
  - `BOARD_PATH = "smk_macropad_mini/smk_macropad_mini.kicad_pcb"`
  - `SIGNAL_LAYERS = ["F.Cu", "In2.Cu", "B.Cu"]` (In1 reserved)
  - `W_STUB, W_SIG = 0.15, 0.25`; `W_POWER = {"+3V3": (0.6, 0.4), "VSYS": (0.6, 0.4), "VBUS": (1.0, 0.4), "BAT+": (1.0, 0.4)}`
  - `class Plan:` with `.segs` `[(net, layer, x1, y1, x2, y2, w)]`, `.vias` `[(net, x, y)]`, `commit(board, segs, vias)` (extends both the plan AND the in-memory `board.segs/vias` so later `Obstacles` see it), `dump()` → dict shaped for the MCP, `save_json(path)`
  - `pad_pts(board, ref, pad)` → list of `(x, y, layer)` for that pad (one entry per copper layer it is on)
  - `load_board()` → `hn.Board`, raising `SystemExit` if `board.segs` is non-empty ("already routed — regenerate first")
- Consumes: Tasks 1–2's engine.

- [ ] **Step 1: Write the failing tests**

```python
import route_macropad_mini as rt

def test_router_refuses_a_routed_board(tmp_hint="scratch copy"):
    import shutil, tempfile, os
    d = tempfile.mkdtemp()
    p = os.path.join(d, "b.kicad_pcb")
    shutil.copy("smk_macropad_mini/smk_macropad_mini.kicad_pcb", p)
    b = hn.Board(p)
    b.append([("GND", "F.Cu", 1.0, 1.0, 2.0, 1.0, 0.25)], [], p)
    try:
        rt.load_board(p)
    except SystemExit:
        return
    raise AssertionError("router ran on a board that already has segments")

def test_pad_pts_finds_u1_usb():
    b = rt.load_board()
    pts = rt.pad_pts(b, "U1", "47")     # USB_DP
    assert pts and all(L == "B.Cu" for _, _, L in pts), pts

def test_plan_commit_feeds_obstacles():
    b = rt.load_board()
    plan = rt.Plan()
    plan.commit(b, [("COL0", "In2.Cu", 30.0, 45.0, 40.0, 45.0, 0.25)], [])
    obs = hn.Obstacles(b, "ROW0")       # a DIFFERENT net
    assert not obs.clear(35.0, 45.0, "In2.Cu", 0.125), \
        "committed plan copper is invisible to the next net"

def test_dump_is_deterministic_and_mcp_shaped():
    b1, b2 = rt.load_board(), rt.load_board()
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
```

`TESTS` entries ×4 (`"router: …"`).

- [ ] **Step 2: Run** — expect `ModuleNotFoundError`.

- [ ] **Step 3: Implement the module** (docstring in house style: WHY the two
  backends exist, WHY it refuses routed boards, pointer to the spec):

```python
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
```

(`main()` arrives in Task 8; keep `if __name__ == "__main__": pass` for now.)

- [ ] **Step 4: Run** — expect **57/57**. **Step 5: Commit** — `"Add the mini router's scaffold: plan model, MCP-shaped dump, refusal guard"`

---

### Task 4: QFN escape fanout and the thermal via grid

**Files:**
- Modify: `route_macropad_mini.py`
- Test: `test_macropad_mini.py`

**Interfaces:**
- Produces: `escape_fanout(board, plan)` → dict `{pin_number: (tip_x, tip_y)}` for all 42 used pins; commits 0.15 mm B.Cu stubs in two ranks (0.4/0.8 mm past the pad tip) and the 3×3 GND thermal grid (vias at U1 centre + {-1.2, 0, +1.2}²). Skips unused pins (`net == ""` or GND pin 19, which ties to the plane via the nearest thermal via).
- Consumes: `pad_pts`, `Plan.commit`.

- [ ] **Step 1: Failing tests**

```python
def test_fanout_produces_42_stubs_two_ranks():
    b = rt.load_board(); plan = rt.Plan()
    tips = rt.escape_fanout(b, plan)
    assert len(tips) == 42, len(tips)
    assert all(s[6] == rt.W_STUB for s in plan.segs if s[0] != "GND")
    # two distinct stub lengths per face -> at least two distinct tip
    # distances from the pad row
    import math
    lens = {round(math.hypot(s[4]-s[2], s[5]-s[3]), 2) for s in plan.segs
            if s[6] == rt.W_STUB}
    assert len(lens) >= 2, lens

def test_fanout_stub_clears_neighbour_pads():
    # every stub, treated as foreign copper, must clear every U1 pad of a
    # DIFFERENT net by >= 0.2 -- the 0.225mm arithmetic, proven on real pads
    b = rt.load_board(); plan = rt.Plan()
    rt.escape_fanout(b, plan)
    u1 = [p for p in b.pads if p[7] == "U1" and p[8] != "57"]
    for n, L, x1, y1, x2, y2, w in plan.segs:
        if w != rt.W_STUB: continue
        for p in u1:
            if p[0] == n: continue
            d = hn.seg_pt_dist(x1, y1, x2, y2, p[2], p[3])
            assert d - w/2 - max(p[4], p[5])/2 >= 0.19, (n, p[8], d)

def test_thermal_grid_is_nine_gnd_vias_inside_the_pad():
    b = rt.load_board(); plan = rt.Plan()
    rt.escape_fanout(b, plan)
    g = [(x, y) for n, x, y in plan.vias if n == "GND"]
    assert len(g) >= 9
    assert all(abs(x-65.5) <= 2.2 and abs(y-37.185) <= 2.2 for x, y in g[:9])
```

(The clearance assertion uses `max(w,h)/2` — pads are 0.6×0.2 rotated per
face, so this is conservative; if it trips on the *along-axis* neighbour
sharing the escape ray, exempt same-face pads at the same x/y coordinate.)

- [ ] **Step 2: Run** — fail (`AttributeError: escape_fanout`).

- [ ] **Step 3: Implement.** Face detection: `dx, dy = px - 65.5, py - 37.185`;
dominant axis picks N/E/S/W; the stub runs outward along that axis from the
pad's outer tip (pad centre + 0.3 toward the face). Rank by parity of the
pin's index within its sorted face list: even → 0.4, odd → 0.8. GND pin 19
gets no stub (plane). Thermal grid: 9 GND vias at `(65.5+dx, 37.185+dy)`
for `dx, dy ∈ {-1.2, 0, 1.2}`. Commit stubs+vias through `plan.commit`.

- [ ] **Step 4: Run** — **60/60**. **Step 5: Commit** — `"Add the QFN escape fanout: 42 radial stubs in two ranks plus the thermal via grid"`

---

### Task 5: The chain driver — waypoint routing with a retry ladder

**Files:**
- Modify: `route_macropad_mini.py`
- Test: `test_macropad_mini.py`

**Interfaces:**
- Produces:
  - `net_points(board, plan, net)` → every `(x, y, layer)` the net already owns: pad points + committed plan seg endpoints/via positions (vias on every SIGNAL layer).
  - `route_chain(board, plan, net, targets, width=None, layers=None, margins=(6.0, 12.0, 24.0))` — for each target (a `(ref, pad)` tuple or raw `(x, y, layer)` point): try `hn.route` from the net's existing points to the target, widening the bbox margin per the ladder; for power nets also step down the `W_POWER` neck ladder before giving up. Success commits via `plan.commit`; failure appends `(net, target)` to `plan.worklist` and returns False.
  - `Plan.worklist` (add to Task 3's class: `self.worklist = []`).
- Consumes: Tasks 2–4.

- [ ] **Step 1: Failing tests**

```python
def test_route_chain_connects_two_real_pads():
    b = rt.load_board(); plan = rt.Plan()
    # R10 pad 1 and R11 pad 1 share RM2_DATA, ~4.5mm apart in the strip
    ok = rt.route_chain(b, plan, "RM2_DATA", [("R10", "1"), ("R11", "1")])
    assert ok and plan.segs and not plan.worklist

def test_route_chain_respects_layer_restriction():
    b = rt.load_board(); plan = rt.Plan()
    rt.route_chain(b, plan, "RM2_DATA", [("R10", "1"), ("R11", "1")],
                   layers=["F.Cu"])
    assert {s[1] for s in plan.segs} <= {"F.Cu"}

def test_route_chain_failure_lands_on_worklist():
    b = rt.load_board(); plan = rt.Plan()
    ok = rt.route_chain(b, plan, "RM2_DATA",
                        [("R10", "1"), (200.0, 200.0, "F.Cu")],
                        margins=(1.0,))
    assert not ok and plan.worklist
```

- [ ] **Step 2: Run** — fail. **Step 3: Implement** per the interface: width
defaults `W_POWER.get(net, (W_SIG,))[0]`; neck ladder = the tuple's tail;
`layers` defaults to `SIGNAL_LAYERS` (never In1); bbox = bounding box of
src∪dst points padded by the margin, clamped to the board. **Step 4: Run** —
**63/63**. **Step 5: Commit** — `"Add the chain driver: existing-copper-aware routing with retry ladders"`

---

### Task 6: Critical nets — USB pair, RM2 gSPI, crystal, SWD

**Files:**
- Modify: `route_macropad_mini.py`
- Test: `test_macropad_mini.py`

**Interfaces:**
- Produces: `phase_critical(board, plan, tips)` routing, in order:
  1. `XIN`, `XOUT`: U1 stub tips → Y1 pads, `layers=["B.Cu"]` (no vias — enforced by the layer restriction: both ends are B.Cu).
  2. USB: `USB_DM` then `USB_DP`, each J1 pad → U4 pad → U1 stub tip, `layers=["F.Cu", "B.Cu"]` with waypoint `(66.8, 31.8, "F.Cu")` for DM and `(66.0, 31.8, "F.Cu")` for DP (inside the verified pocket) so both dive in the same corridor. After both: `usb_skew(plan)` → |ΣDM − ΣDP| in mm; assert ≤ 0.5 in Gate A, report always.
  3. RM2 nets `RM2_SCLK, RM2_DATA, RM2_DOUT, RM2_NIRQ, RM2_CS, RM2_ON`: module pads → (R10/R11 where the net passes through them) → U1 west stub tips, `layers=SIGNAL_LAYERS`.
  4. `SWCLK, SWDIO, RUN, BOOTSEL, QSPI_SS` tail to R9/J3/SW18/SW19.
- Produces: `usb_skew(plan) -> float`.

- [ ] **Step 1: Failing test**

```python
def test_phase_critical_closes_its_nets():
    b = rt.load_board(); plan = rt.Plan()
    tips = rt.escape_fanout(b, plan)
    rt.phase_critical(b, plan, tips)
    assert not plan.worklist, plan.worklist
    assert rt.usb_skew(plan) <= 0.5, rt.usb_skew(plan)
    # crystal never left B.Cu and never used a via
    xt = [s for s in plan.segs if s[0] in ("XIN", "XOUT")]
    assert xt and all(s[1] == "B.Cu" for s in xt)
    assert not [v for v in plan.vias if v[0] in ("XIN", "XOUT")]
```

- [ ] **Step 2: Run** — fail. **Step 3: Implement**, respecting net order above; QSPI (`QSPI_SCLK/SD0-3/SS` to U5) also belongs here, B.Cu-preferred with In2 fallback. **Step 4: Run** — expect **64/64**; if a chain starves, adjust its waypoints — never the gate. **Step 5: Commit** — `"Route the critical nets: crystal, USB pair, RM2 gSPI, QSPI, debug"`

---

### Task 7: Power tree and matrix phases

**Files:**
- Modify: `route_macropad_mini.py`
- Test: `test_macropad_mini.py`

**Interfaces:**
- Produces: `phase_power(board, plan, tips)` — chains for `VBUS` (J1/U4 → C1 → U2 → D17), `VSYS` (D17 → Q1 → U3 → SW17 → C3), `BAT+` (J2 → Q1 → C2 → R6), `+3V3` (U3 → C4 → backbone along In2 to B1's cap row → each U1 supply stub → RM2 pads), `DVDD`, `VREG_VIN`, `ADC_AVDD`, `EN_LDO`, `VBAT_SENSE`, `PROG`, `STAT`, `LED_A`, `LED2_A`, `STATUS_LED`, `XIN/XOUT` already done, `CC1`, `CC2`, `RUN` tail if left.
- Produces: `phase_matrix(board, plan, tips)` — `ROW0-3` (diode cathodes → U1 east tips), `COL0-3` (switch pads → U1 east tips), 16 × `N_R{r}C{c}` (switch pad 1 → its diode's anode, short B.Cu hops).

- [ ] **Step 1: Failing test**

```python
def test_power_and_matrix_close():
    b = rt.load_board(); plan = rt.Plan()
    tips = rt.escape_fanout(b, plan)
    rt.phase_critical(b, plan, tips)
    rt.phase_power(b, plan, tips)
    rt.phase_matrix(b, plan, tips)
    assert not plan.worklist, plan.worklist
    # power ran wide: at least one VBUS segment at 1.0 and one +3V3 at 0.6
    assert any(s[0] == "VBUS" and s[6] == 1.0 for s in plan.segs)
    assert any(s[0] == "+3V3" and s[6] == 0.6 for s in plan.segs)
```

- [ ] **Step 2: Run** — fail. **Step 3: Implement.** Matrix chains derive their
pad lists from the board (`pad_pts`), not typed coordinates; per-key nets
route `SW{n}.1 → D{n}.2`. **Step 4: Run** — **65/65** (this test is slow —
minutes are acceptable; print progress via `hn.log`). **Step 5: Commit** —
`"Route the power tree and the key matrix"`

---

### Task 8: GND stitching, Gate A, `main()`

**Files:**
- Modify: `route_macropad_mini.py`
- Test: `test_macropad_mini.py`

**Interfaces:**
- Produces:
  - `phase_gnd(board, plan)` — for every SMD GND pad: if no GND via is within 2.5 mm of it, route a short stub from the pad to a new via (the via connects to the In1 plane by definition). Through-hole GND pads need nothing.
  - `gate_a(board, plan)` → list of failures (empty = pass): In1 has zero plan segments; every plan seg/via clears every NPTH on all layers (reuse `Obstacles` with a synthetic empty net); every non-GND multi-pad net = 1 island via `hn.components`; every GND island contains a via or a through-hole pad; `usb_skew ≤ 0.5`; worklist empty.
  - `main()` — load (refusal guard), fanout, phases in spec order, `gate_a`, `save_json("smk_macropad_mini/route_geometry.json")`, then `--emit-file` writes via `Board.append` (re-reading a fresh `Board` so in-memory mutations don't double), else prints the summary report (segment/via counts, total length, per-net status, skew). Non-zero exit if Gate A fails.
- Consumes: everything prior.

- [ ] **Step 1: Failing test**

```python
def test_full_route_passes_gate_a():
    b = rt.load_board(); plan = rt.Plan()
    tips = rt.escape_fanout(b, plan)
    rt.phase_critical(b, plan, tips)
    rt.phase_power(b, plan, tips)
    rt.phase_matrix(b, plan, tips)
    rt.phase_gnd(b, plan)
    fails = rt.gate_a(b, plan)
    assert not fails, fails
    assert not [s for s in plan.segs if s[1] == "In1.Cu"]

def test_geometry_dump_matches_across_two_full_runs():
    import json
    outs = []
    for _ in range(2):
        b = rt.load_board(); plan = rt.Plan()
        tips = rt.escape_fanout(b, plan)
        rt.phase_critical(b, plan, tips); rt.phase_power(b, plan, tips)
        rt.phase_matrix(b, plan, tips);   rt.phase_gnd(b, plan)
        outs.append(json.dumps(plan.dump(), sort_keys=True))
    assert outs[0] == outs[1], "routing is not deterministic"
```

- [ ] **Step 2: Run** — fail. **Step 3: Implement.** The islands check for
GND must be run against a Board copy that includes plan copper (already true
— `plan.commit` mutated it). **Step 4: Run** — **67/67**. **Step 5: Commit**
— `"Add GND stitching, Gate A self-checks, and the router's main()"`

Note: Tasks 6–8's tests re-route the whole board several times; if the full
suite exceeds ~10 minutes, mark the heavy tests with a `SLOW` env-var guard
(`if os.environ.get("SKIP_SLOW"): return`) — but they must run in CI-style
full runs and before every commit in Tasks 6–10.

---

### Task 9: Headless integration — file-append run, DRC to zero on a scratch copy

**Files:**
- Verify only; waypoint edits to `route_macropad_mini.py` as needed.

- [ ] **Step 1:** Copy the pristine board to scratch, run `python3 route_macropad_mini.py --board <scratch> --emit-file`, expect exit 0.
- [ ] **Step 2:** Headless DRC on the scratch copy:
```bash
/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli pcb drc --format json \
  --severity-error --severity-warning --schematic-parity --refill-zones \
  -o /tmp/routed-drc.json <scratch>
```
Required: **0 unconnected**, 0 clearance / copper-edge / hole-clearance / hole-near-hole, no shorts; baseline classes (36 courtyard, 39 lib-mismatch, 52+1 silk, parity 37+16+4+3) not grown; `starved_thermal` ≤ 6.
- [ ] **Step 3:** Any violation → fix the *waypoints/order in the script*, regenerate scratch, repeat. Never edit the scratch board. Record each iteration's violation count in the commit message or report.
- [ ] **Step 4:** Full test suite still green. **Commit** — `"Tune the router to a clean headless DRC"` (script changes only; scratch is not committed).

---

### Task 10: Live MCP emission, Gate B/D on the real board, docs

This task is driven by the controller (MCP tools are the agent's, not the script's).

- [ ] **Step 1:** Confirm `mcp: kicad_status` shows the mini board open; `pcb_summary` shows 0 tracks. If the board on disk is stale, regenerate (`rm` + generator) and `kicad_refresh_editor(pcb)`.
- [ ] **Step 2:** Run `python3 route_macropad_mini.py` (dump-only). Read `smk_macropad_mini/route_geometry.json`.
- [ ] **Step 3:** Feed it through the bridge in batches of ≤200: `pcb_add_tracks(segments=...)`, `pcb_add_vias(vias=...)`.
- [ ] **Step 4:** `pcb_refill_zones`, then `pcb_run_drc` (defaults: refill+parity). Gate B thresholds as Task 9 Step 2. On failure: `pcb_summary`/`pcb_net_report` to diagnose; fixes go into the script; reset the board (regenerate + refresh) and re-emit — never hand-fix live copper.
- [ ] **Step 5:** `pcb_render` top and bottom; READ both images; confirm the routing visually (bands used, no spaghetti over the antenna region, USB pair visibly paired).
- [ ] **Step 6:** `pcb_save`. Then `git add smk_macropad_mini/ route_macropad_mini.py && git status --short smk_macropad/` (must be empty).
- [ ] **Step 7:** README: extend the Mini variant section — routed by `route_macropad_mini.py`, the re-run contract verbatim from the spec, and the warning that hand-edits end the regenerate-freely era (guard takes over). Update the DRC table to the routed numbers.
- [ ] **Step 8: Commit** — `"Route the mini board: 0 unconnected, clean DRC"` — and push.

---

## Self-review notes

- Spec coverage: engine changes (T1 verification-only — deviation recorded, T2), scaffold+backends+refusal (T3), fanout+thermal (T4), driver (T5), routing order phases (T6–T8), Gate A (T8), Gate B headless (T9), MCP emission + Gate B/D live + docs (T10), determinism (T3, T8 tests), widths table (T3/T5/T7), re-run contract (T3 refusal + T10 Step 1 + README).
- Interfaces checked for name/shape consistency: `Plan.commit/dump/save_json/worklist`, `pad_pts`, `route_chain`, `escape_fanout` tips dict, `phase_*`, `gate_a`, `usb_skew`.
- Waypoint coordinates in T6 are starting values; the tests and gates are the contract, the coordinates are tunable.
