# Handoff — SMK Macro Pad

**Written:** 2026-08-15. **Repo:** `/Users/maxburger/esp/SMK_macro_pad`,
public at `github.com/mburger89/SMK_macro_pad`, MIT.
**State:** `master`, clean, in sync with origin, HEAD `723f4f9`.

---

## What this repo is

A 4×4 wireless macro pad — RP2040 + Raspberry Pi RM2 — where **Python
generators are the source of truth and the KiCad files are build artifacts.**
Two boards share one circuit:

| | `smk_macropad/` | `smk_macropad_mini/` |
|---|---|---|
| Size | 120 × 100 mm | **76.5 × 90.65 mm** (−42% area) |
| Generator | `generate_macropad.py` (2100 lines) | `generate_macropad_mini.py` (1060 lines) |
| Electronics | east column, front | **on the back**, in bands between key rows |
| Routing | hand-routed, 792 segments | **none — 0 segments** |
| Status | diverged from its generator; hand-edited | freshly generated, generator-faithful |

`generate_macropad_mini.py` **imports** `generate_macropad.py` rather than
forking it, so a footprint fix reaches both boards. Its schematic is
byte-identical to the base board's — same circuit, only placement differs.

Tests: `python3 test_macropad_mini.py` → **48/48**, stdlib only, no pytest.

---

## THE TASK IN FLIGHT: route the mini board

The user asked to route `smk_macropad_mini`. We are **mid-design, not
implementing**. Nothing has been written yet.

### Decisions already made by the user — do not relitigate

1. **Target: fab-ready.** 0 unconnected items, DRC clean at JLCPCB 4-layer/1oz
   limits. Not "mostly routed, finish by hand."
2. **Layer stack.** The board is fabricated 4-layer but `In1.Cu` and `In2.Cu`
   were **completely empty**. User chose:
   - `F.Cu` — signal + GND pour
   - `In1.Cu` — **solid GND plane, reserved, router must not use it**
   - `In2.Cu` — signal
   - `B.Cu` — signal + GND pour
3. **Approach: extend `heal_nets.py` into a full router** (rather than
   Freerouting, or hand-routing in KiCad).

### Why that approach

`heal_nets.py` (627 lines, in-repo, **stdlib only, KiCad-10 native,
import-safe**) already has the whole engine, and exports it:

| Export | What it does |
|---|---|
| `Board(path)` | parses pads/segments/vias/outline; appends new items as text so nothing else is disturbed |
| `Obstacles(board, net)` | spatially-bucketed clearance oracle over *foreign* copper |
| `route(board, obs, net, src, dst, width, bbox, max_nodes)` | 4-layer A*, via cost 12 grid steps, returns `(segs, vias)` |
| `components(board, net)` | union-find over a net's own copper → components with pads and points |
| `width_for(board, net)` | width taken from the net's existing copper |

Constants: `GRID = 0.1`, `CLEARANCE = 0.2`, `VIA_DIA/DRILL = 0.6/0.3`,
`DEFAULT_WIDTH = 0.15`.

The alternatives were rejected for concrete reasons:
- **Freerouting** — `kicad-cli` has **no Specctra DSN export** (verified
  against the full export list), so it cannot be scripted; needs GUI or the
  IPC API. Not installed; Java is present at `/usr/bin/java`. Also the
  routing would live only in the board file.
- **Sister project's `route_kbd_rp2040.py`** (`~/esp/SMK_Keyboard/`) — a real
  2060-line router, but welded to keyboard geometry, **KiCad 8 net format**
  (`(net N "name")` vs KiCad 10's `(net "name")`), and needs `sexpdata` +
  `shapely`. `heal_nets.py` exists *because* porting it was judged the larger
  job. Still worth reading for its `escape_fan()` QFN-fanout technique and its
  candid docstring about where sequential-greedy routing starves.

### The design as presented so far

**Section 1 (presented, not yet approved) — architecture and pipeline:**

```
python3 generate_macropad_mini.py    # placement + zones (unrouted)
python3 route_macropad_mini.py       # tracks + vias, in place
```

Key points:
- **Zones are placement, tracks are routing.** The new `In1.Cu` GND plane is
  emitted by the *generator*, not the router.
- New `route_macropad_mini.py` imports `heal_nets` as a library, no fork.
- `heal_nets.route()` needs one **backward-compatible** change: an
  `allowed_layers` argument defaulting to all four. It currently hardcodes the
  global `COPPER` list for both stepping and via-clearance, so there is no way
  to reserve In1 without it.
- **The GND plane is what makes this tractable: 54 of ~180 pad connections
  become one via each, straight down to In1.** That includes the RP2040
  thermal pad and every decoupling return.

**Sections NOT yet written** — this is where to pick up:
- Section 2: routing order and the starvation problem (sequential greed is
  what defeated the sister project's router — each routed net consumes a
  corridor the next one needed). Proposed ordering was: USB pair → RM2 gSPI →
  crystal → power → matrix → everything else, then heal.
- Section 3: RP2040 QFN-56 0.4 mm-pitch escape fanout.
- Section 4: verification — 0 unconnected, DRC clean, plus the generator's
  existing geometric checks.

Then: write the spec to `docs/superpowers/specs/`, get user review, then
`writing-plans`.

### Routing problem, by the numbers

- **61 nets** need routing; **0 segments** exist today.
- GND 54 pads, +3V3 22 pads, VBUS 10, DVDD 6, then the 8 matrix buses
  (ROW0-3/COL0-3, 5 pads each) and 16 per-key nets.
- Hard parts: the RP2040 QFN-56 fanout at 0.4 mm pitch; and getting USB D±
  plus RM2 gSPI from the north strip down to U1 in band B1, crossing the row-0
  key field where back-side gaps between socket obstacles are only **1.75 mm**.
- Easy parts: the matrix is highly regular; `In2.Cu` is completely empty
  underneath the key field, which is exactly where `B.Cu` is congested.

---

## Landmines — read before touching anything

1. **`smk_macropad/` is a fabricated, hand-routed board with 792 segments.**
   `guard_existing_board()` refuses to overwrite it. **Never pass `--force`.**
   Every task in the mini-variant build verified `git status --short
   smk_macropad/` printed nothing before committing. Keep doing that.
2. **Routing ends the mini board's regenerate-freely era.** Once tracks exist,
   `guard_existing_board()` protects it too, and the `.kicad_pcb` becomes
   authoritative for layout. Re-running the *router* is fine; re-running the
   *generator* is destructive.
3. **Do not run "Update Footprints from Library" on the mini board.** Most of
   its parts are placed on `B.Cu` by mirroring a front-side library footprint,
   so KiCad would silently un-flip every one of them.
4. **`heal_nets.py` does not model zone fill.** For *healing* that matters — a
   poured net looks shattered into dozens of components (GND reported 36
   components when only one pad was genuinely loose), which is why `main()`
   skips poured nets and offers `--stitch`. For *routing* it is harmless:
   zones are poured after and yield to tracks. But it is exactly why In1 must
   be reserved — the router would happily carve channels through the plane.
5. **The base generator's output must stay byte-identical** when touching
   `generate_macropad.py`. The check used throughout, adapt as needed:
   ```
   # dump build_pcb/build_schematic/build_pro/build_dru from HEAD vs a copy
   # of the pre-change file, diff. Expect 485682 bytes, IDENTICAL.
   ```
6. **`core.symlinks` was `false`** in `.git/config` and has been set to `true`.
   If it reverts, `smk_macropad_mini/3dmodels` checks out as a 24-byte text
   file instead of a symlink and KiCad silently loses all 3D models — which
   are the only independent *mechanical* check this board has.
7. **KiCad must be closed** before renaming/moving anything, and it holds a
   lock file at `smk_macropad/~smk_macropad.kicad_pro.lck`.

---

## Verification commands that work

```bash
# tests
python3 test_macropad_mini.py                      # expect 48/48

# regenerate the mini board (safe; writes only smk_macropad_mini/)
python3 generate_macropad_mini.py

# DRC — --refill-zones is REQUIRED. A freshly generated board declares its
# GND pours with no filled-polygon data, so without it DRC judges clearance
# against empty pours. The sister project logged 14 phantom violations this way.
/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli pcb drc \
  --format json --severity-error --severity-warning --schematic-parity \
  --refill-zones -o /tmp/mini-drc.json \
  smk_macropad_mini/smk_macropad_mini.kicad_pcb

# renders (the only mechanical check — 3D models resolve via the symlink)
/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli pcb render \
  --side bottom -o /tmp/mini-bottom.png --width 1400 --height 1700 \
  smk_macropad_mini/smk_macropad_mini.kicad_pcb
```

### Current DRC baseline (unrouted)

134 violations, **143 unconnected**, and the copper gate is clean:
**0 `clearance`, 0 `copper_edge_clearance`, 0 `hole_clearance`,
0 `hole_near_hole`, 0 `npth_inside_courtyard`.**

Remaining, all understood and none blocking:

| Count | Type | Assessment |
|---|---|---|
| 143 | `unconnected_items` | expected — board is unrouted. **This is what routing must drive to 0.** |
| 39 | `lib_footprint_mismatch` | benign — back-side instances differ from their front-side library copies by design |
| 36 | `courtyards_overlap` | expected — every one pairs a switch with a back-side band part. Real clearance is proven by `check_back_clearance()` against actual pads/holes, not courtyards |
| 30 / 22 | `silk_over_copper` / `silk_overlap` | **real remaining work** — needs a silkscreen cleanup pass before fab |
| 6 | `starved_thermal` | GND zone spoke count; resolves on routing + refill |
| 1 | `silk_edge_clearance` | SW17's reference field overhangs the west edge; accepted |

Also outstanding: **37 schematic-parity `net_conflict` entries**, all of the
harmless "no corresponding pin found" class, not "pad net doesn't match".
32 are the per-key switch↔diode nets: the generator names them `N_R{r}C{c}`
on the PCB but leaves them as **anonymous wires in the schematic** —
`N_R0C0` appears 0 times in the generated `.kicad_sch`. Pre-existing in the
shared `build_schematic()`; fixing it would change the main board too, so it
was ruled out of scope. Fix location if ever wanted: `build_schematic()` in
`generate_macropad.py`.

---

## The mini variant's own architecture (for context)

`generate_macropad_mini.py` sets `gm.PROJ`/`gm.PRJDIR` at import to repoint
the base module at `smk_macropad_mini/` — that repointing is the *only* thing
protecting the fabricated board, and it works because every reader of those
globals looks them up at call time.

Geometry, all derived rather than typed:
- `KX0, KY0 = 10.55, 25.00`, pitch 19.05 → key centres x = 10.55/29.60/48.65/67.70,
  y = 25.00/44.05/63.10/82.15
- `BANDS`: B1 (33.07, 41.30), B2 (52.12, 60.35), B3 (71.17, 79.40), usable
  x 1.0–75.5, `ROW_INSET = 2.05`
- `SOCKET_FEATURES` is **parsed out of `gm.fp_gateron()`'s own emitted text**,
  6 features per key, 96 total — pads, the three NPTH, and the plastic housing
  bounding box. Module-level asserts tie `BAND_TOP_OFF`/`BAND_BOT_OFF` to it,
  so changing the footprint fails the *import* rather than silently shipping
  stale bands.
- Mounting holes: H1–H4 at a 38.1 × 38.1 mm square pattern, each with Ø4 mm of
  clear surface on both faces (M2 socket-head + round standoff; no washers).

Checks that gate every build, all raising `AssertionError` with the offending
refs: `check_back_clearance` (per-obstacle sidedness — the 3 NPTH are checked
on *both* faces), `check_cell_clearance`, `check_blocks_grouped`,
`check_on_board` (parses pads back out of the emitted text), `check_hole_clearance`,
plus the base module's `check_overlaps` with an extended expected-overlap rule.

**One rotation fact worth keeping.** KiCad maps footprint-local `(lx, ly)` to
board `(fx + lx·cosR + ly·sinR, fy − lx·sinR + ly·cosR)`. The sign was
confirmed empirically against the *fabricated* board: of its rotated
footprints only `SW17` (a slide switch) is asymmetric enough to discriminate,
and under this convention 2 of its pads land exactly on routed track
endpoints, versus 0 under the opposite sign.

---

## Known pre-production risks

- **RM2 antenna placement is unverified.** It now shares the north edge with
  the USB-C cable, 51.6 mm centre-to-centre — the least favourable neighbour
  for 2.4 GHz, chosen deliberately to save 8 mm of board height. Never
  prototyped.
- Silkscreen needs a cleanup pass (52 combined violations).
- Mounting pattern leaves the outer ~19 mm of board unsupported; Ø4 mm seats
  are the geometric maximum at this size.
- `.hardware/artifacts/02-schematic/schematic-review.md` opens with "NOT ready
  to fab, three board-killing defects" — that is a **2026-08-14 review of the
  main board** and may be stale. Do not read it as a verdict on the mini.

---

## Working agreements from this session

- Plans and specs live in `docs/superpowers/plans/` and `docs/superpowers/specs/`.
- Comments explain **why**, not what — that is the house style throughout both
  generators, and reviewers checked for it.
- Numbers get *derived from* or *verified against* real geometry, not
  hand-transcribed. Two genuine defects in this board were found exactly
  because a reviewer re-derived instead of trusting a table: 13 pads sitting
  under socket housings, and all four mounting holes drilled under switch
  bodies.
- Verify claims independently before accepting them. Several subagent reports
  in this build were correct but incomplete, and one controller-supplied test
  assertion was simply wrong.
