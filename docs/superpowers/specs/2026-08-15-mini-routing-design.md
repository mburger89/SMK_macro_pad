# Routing the mini board — scripted, fab-ready

**Date:** 2026-08-15
**Status:** approved in design review, ready for implementation planning
**Board:** `smk_macropad_mini/smk_macropad_mini.kicad_pcb` — 76.5 × 90.65 mm,
4-layer, 87 footprints, currently 0 segments / 143 unconnected items.

## Goal

Route the mini board completely, by script: **0 unconnected items and a
clean DRC at JLCPCB 4-layer/1oz limits**. Not "mostly routed" — orderable.
The routing must be reproducible from source like everything else in this
repo: one command regenerates the placement, one command re-derives every
track.

## Decisions already made (do not relitigate)

1. **Fab-ready target.** 0 unconnected, 0 copper violations.
2. **Layer stack.** The board is fabricated 4-layer; In1/In2 were empty.
   Now: `F.Cu` signal + GND pour, `In1.Cu` **solid GND plane (reserved —
   the router may never touch it)**, `In2.Cu` signal, `B.Cu` signal + GND
   pour.
3. **Approach.** Extend `heal_nets.py` (in-repo, 627 lines, stdlib-only,
   KiCad-10 native, import-safe) into a full router, driven by a new
   `route_macropad_mini.py`. Freerouting was rejected (`kicad-cli` has no
   DSN export — verified — so it cannot be scripted); the sister project's
   router was rejected (KiCad-8 net format, 2060 lines welded to keyboard
   geometry, needs sexpdata + shapely).

## Architecture

```
python3 generate_macropad_mini.py    # placement + zones   (unrouted board)
python3 route_macropad_mini.py       # tracks + vias, in place
```

**Zones are placement, tracks are routing.** The In1 GND plane is emitted
by the *generator*, next to the existing F.Cu/B.Cu pours. The router only
ever adds segments and vias.

`route_macropad_mini.py` imports `heal_nets` as a library — `Board`,
`Obstacles`, `route`, `components`, `width_for` — it does not fork it.
No new dependencies; the compute layer stays stdlib.

### Emission and verification go through the KiCad MCP (user directive)

The router's *computation* is pure Python — the MCP does not route. But
everything that touches KiCad goes through the MCP bridge (live IPC,
verified connected, KiCad 10.0.5, the mini board open in the editor):

| Step | Tool |
|---|---|
| write tracks | `pcb_add_tracks` (batched; lands as proper undo steps) |
| write vias | `pcb_add_vias` |
| refill pours | `pcb_refill_zones` |
| DRC | `pcb_run_drc` (refill + schematic parity on by default) |
| per-net status | `pcb_net_report` |
| renders | `pcb_render` |
| persist | `pcb_save` |
| after regeneration | `kicad_refresh_editor` so the open editor reloads from disk |

The compute layer is backend-independent: it produces a plain list of
segments and vias. The MCP emitter is the primary backend; a file-append
emitter (heal_nets' existing `_emit` path) remains so the test suite and
any headless run work without a GUI. Both consume the same geometry.

### Engine changes to `heal_nets.py` (all backward-compatible)

| Change | Why |
|---|---|
| `route(..., allowed_layers=None)` — default all four | The only way to reserve In1. `route()` currently hardcodes the module-global `COPPER` list for both grid-stepping and via clearance. |
| NPTH and `*.Cu` pads block **all four copper layers** | A drill hole doesn't care what layer you're on. 52 NPTH punch through the key field; the parser currently reads layer sets textually and would let In2 tracks cross a Ø5.2 hole. |
| Via clearance already checks every layer | Keep; verify by test. |

`heal_nets.py`'s CLI behaviour is unchanged — the healer still works on the
main board exactly as before.

### Layer discipline

| Layer | Discipline |
|---|---|
| F.Cu | north-strip parts, the **USB pair end-to-end**, long north↔south crossings over the key field |
| In1.Cu | GND plane. Zero segments, asserted at save time. |
| In2.Cu | power distribution (+3V3, VSYS, VBUS backbone), east-west overflow, matrix bus runs |
| B.Cu | everything local in band B1/B2/B3, QFN escapes, the crystal, the matrix's per-key wiring |

Rationale established during design: F.Cu is nearly empty outside the north
strip (all electronics are on the back; only NPTH punch through), and it
sits 0.21 mm above the In1 plane versus In2's 1.065 mm core — tighter
return coupling and fewer vias for exactly the signals that care (USB,
gSPI). The 1.45 mm back-side corridors between key columns are *not* used
for crossings.

A clarification that widens B.Cu: the socket **housing** blocks component
placement, not copper — tracks and (masked) vias run under it freely. The
routing obstacles on B.Cu are the socket pads, the NPTH holes, and other
copper. `socket_obstacles()`'s housing rectangle is a placement concern and
is not fed to the router as a copper obstacle.

### What the GND plane buys

54 of ~180 pad connections are GND. Each becomes one stitching via to In1
(machinery generalized from `heal_nets`' existing `--stitch`). That
includes every decoupling return and U1's thermal pad. What remains is
~40 signal nets plus the power tree.

## Routing order (scarcest resource first, stubs before routes)

1. **QFN escape fanout** — committed stubs for all 42 used U1 pins before
   any net routes. Sequential-greedy routing sealing pins in is the
   documented failure mode of the sister project's router; stubs-first is
   the antidote.
2. **USB differential pair** — J1 → U4 → U1 pins 46/47, coupled pair on
   F.Cu, two vias per line, length-matched (skew ≤ 0.5 mm, measured).
3. **RM2 gSPI + control** — RM2's south/east pads to U1's west face; short.
4. **Crystal** — XIN/XOUT on B.Cu only, no vias, minimal loop.
5. **Power tree** — VBUS → D17 → VSYS → (Q1, U3) → +3V3 backbone, mostly
   In2. Then EN_LDO, VBAT_SENSE divider, charger nets, LEDs.
6. **Matrix** — ROW0-3/COL0-3 buses and 16 per-key nets; geometric,
   regular, B.Cu with In2 for bus runs.
7. **GND stitching** — one via per SMD GND pad (or pad cluster) to In1.
8. **Heal + verify** — `components()` per net until one island each, then
   the DRC gate.

### Track widths

Taken from the board's own `TRACK_WIDTHS` presets, not invented:

| Copper | Width |
|---|---|
| QFN escape stubs (only) | 0.15 mm |
| Signals (USB, gSPI, matrix, control) | 0.25 mm |
| +3V3, VSYS backbone | 0.60 mm, necking to 0.40 where obstacles force it |
| VBUS, BAT+ (charge path) | 1.00 mm, necking to 0.40 where obstacles force it |

Necking is allowed only through a pinch, never as the run's default — the
router picks the wide width and retries narrower per-segment on failure.

**On failure, no rip-up.** The runner retries a starving net with a wider
bbox, then with explicit waypoint hints; anything still failing lands in a
named worklist and the run exits non-zero. The loop to fab-ready is: adjust
order/hints *in the script* and re-run. Never hand-copper.

## The QFN-56 fanout (U1 at (65.5, 37.185), B.Cu, mirrored)

Governing numbers, verified against the pad geometry:

- Pitch 0.4 mm, pads 0.6 × 0.2 mm. A **0.15 mm stub straight out along the
  pad axis** clears the neighbouring pad by 0.225 mm ≥ 0.2 mm — legal.
- The gap between adjacent pad edges is exactly 0.2 mm: **no track ever
  passes between two pins.** All escapes are radial.
- Stub depths stagger in two ranks (0.4 / 0.8 mm) so 0.6 mm vias on
  adjacent escapes never collide.

Per-face plan (U1's faces after the back-side mirror, all verified):

| Face | Used pins | Consumption |
|---|---|---|
| North (14/14) | QSPI ×6 → turn west on B.Cu to U5 (flash). USB 46/47 → vias to F.Cu in the **verified 4 mm pocket** between key (0,3)'s leg holes (x 64.8–68.8, y ≈ 30.4–33.2). VREG_VIN/DVDD/+3V3/ADC_AVDD → decoupling caps on B.Cu. |
| East (11/14) | ROW0-3, COL0-3, STATUS_LED → immediate vias to In2 (the B.Cu margin east of U1 is blocked by key column 3's socket pads reaching x 75.45). |
| South (9/14) | XIN/XOUT → crystal on B.Cu, no vias. SWCLK/SWDIO/RUN → F.Cu toward J3/SW18 in the north strip. |
| West (8/14) | RM2_ON/DATA/CS/SCLK, VBAT_SENSE → north on B.Cu/In2 toward the module. |

**Thermal pad** (5 × 5 mm, GND, `zone_connect 2`): a 3×3 via grid straight
to In1 — its only ground connection and its heat path. Via-in-pad on a
back-side thermal pad is standard and within JLCPCB capability.

## Verification — four gates

**Gate A — router self-checks, before saving.** In1 has zero segments
(asserted). Every NPTH clears every track and via on all four layers.
Every net = one island from `components()`, with GND's connectivity model
extended so a stitch via to the plane counts. USB pair skew computed,
≤ 0.5 mm. Any failure aborts the save — the router never writes a board
that flunks its own physics.

**Gate B — KiCad DRC, the authority.**
```
kicad-cli pcb drc --format json --severity-error --severity-warning \
  --schematic-parity --refill-zones -o /tmp/mini-drc.json \
  smk_macropad_mini/smk_macropad_mini.kicad_pcb
```
Required: **0 unconnected** (from 143), 0 `clearance`,
0 `copper_edge_clearance`, 0 `hole_clearance`, 0 `hole_near_hole`, no
shorts. The pre-routing baseline classes (36 courtyard, 39 lib-mismatch,
52 silk, 1 silk-edge, parity 37+16+4+3) must not grow. `starved_thermal`
is expected to shrink or vanish once real copper feeds the pours.
`--refill-zones` is mandatory — without it DRC judges clearance against
empty pours (the sister project logged 14 phantom violations that way).

Fab floor sanity: narrowest copper is the 0.15 mm stub (JLCPCB floor
0.09); the 0.6/0.3 via is exactly at their 0.15 mm annular minimum, already
enforced by the project `.dru`.

**Gate C — tests** (extend `test_macropad_mini.py`, plain asserts):
`allowed_layers` genuinely excludes In1 from both stepping and via
placement; NPTH blocks all four layers; the stub-clearance arithmetic;
**determinism** — running the compute layer twice on the same board yields
a byte-identical geometry dump (no RNG, sorted iteration everywhere).
Determinism is asserted on the router's *computed* segment/via list, not
on the `.kicad_pcb`: KiCad assigns fresh UUIDs to IPC-added items, so the
board file itself cannot be byte-stable under MCP emission. Tests run
headless against the compute layer and the file-append emitter.

**Gate D — eyeballs.** Renders of both sides, read by a human, plus a
summary report: segment/via counts, total copper length, per-net status,
and an empty worklist.

## The re-run contract

```
rm -f smk_macropad_mini/smk_macropad_mini.kicad_pcb
python3 generate_macropad_mini.py     # rebuild placement on disk
# kicad_refresh_editor(pcb)           # open editor reloads from disk
python3 route_macropad_mini.py        # compute; emit via MCP; refill; DRC; save
```

Deleting a fully script-produced file is safe, and `guard_existing_board()`
stays untouched — no `--force`, no sentinel hacks. With the board open in
KiCad, `kicad_refresh_editor` replaces "close KiCad" after regeneration.
**The day the routed board is hand-edited in KiCad, the deleting stops,
and the guard protects it exactly as it protects the main board.**
Symmetrically, `route_macropad_mini.py` refuses to run on a board that
already contains segments (checked via `pcb_summary` on the live board, or
the file when headless).

## Out of scope

- The silkscreen cleanup pass (52 violations) — separate, pre-fab task.
- The 37 schematic-parity `net_conflict` notes (anonymous per-key wires in
  the shared schematic) — pre-existing, fixing them changes the main board.
- Any placement change. If routing proves a placement genuinely unroutable,
  that is a stop-and-report, not a silent move.
- RF validation of the RM2 antenna — still pre-production until a real
  board is measured.
- Changes to the main board or its healer CLI behaviour.
