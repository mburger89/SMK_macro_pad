# Macropad "mini" variant — shrink the board to the key field

**Date:** 2026-08-15
**Status:** approved, ready for implementation planning

## Goal

Produce a variant of the 4×4 macropad whose outline is as close as possible
to the switch field itself, shrinking the right-hand side in particular.
Electronics move to the back of the board, under the keys. The USB-C
receptacle stays on the top (north) edge.

Result: **76.5 × 90.65 mm**, down from 120 × 100 mm — 36% narrower, 42% less
area — with no change to the circuit.

## What drives the size

| Constraint | Consequence |
|---|---|
| Socket pads reach 9.55 mm left / 7.75 mm right of each key centre | Width = 57.15 + 9.55 + 7.75 + 2 mm margin ≈ 76.5 mm |
| Key rows span 72.15 mm including courtyards | Fixed; the matrix is mechanical and cannot compress |
| USB-C must be on the north edge, footprint 10.64 × 9.42 mm | A north strip is mandatory |
| RM2 body is 14.5 × 16.5 mm | Too tall for the ~8.9 mm back bands, so the radio needs an edge strip |
| Hot-swap sockets stand 3.05 mm proud of the back | Back parts ≤3 mm hide under the taped-on cell |

The back under the keys is more usable than it looks. Per key cell the
obstacles are a Ø5.2 mm centre hole, two Ø3.0 mm leg holes at y≈+5, and the
two socket pads. Above those, each row leaves a clear band ~76 mm wide ×
8.9 mm tall, continuous across all four columns.

## Floorplan

```
      0                                              76.5
      +-----------------------------------------------+ 0
      | [RM2 14.5w]                      [USB-C]      |   north strip
      |  antenna edge flush to y=0                    |   y 0..17.5
      +-----------------------------------------------+ 17.5
      |   O      O      O      O    row 0  y=25.00    |
      |   ..... back band B1  y 32.4..41.3 .........  |
      |   O      O      O      O    row 1  y=44.05    |
      |   ..... back band B2  y 51.5..60.4 .........  |
      |   O      O      O      O    row 2  y=63.10    |
      |   ..... back band B3  y 70.5..79.4 .........  |
      |   O      O      O      O    row 3  y=82.15    |
      +-----------------------------------------------+ 90.65
```

Key centres: x = 10.55, 29.60, 48.65, 67.70; y = 25.00, 44.05, 63.10, 82.15.

**North strip (y 0..17.5).** RM2 rotated 90° at the west end with its antenna
edge flush to y=0, so the datasheet's 18.5 mm RF keepout falls off-board and
no on-board keepout zone is needed at all. Today's board spends 18.5 × 14.5 mm
of real estate on that zone; this variant spends none. USB-C sits at the east
end, ~58 mm away centre-to-centre. Status LED goes here, on the front, where
it is visible.

**Back bands.** B1 carries the RP2040 core (QFN-56, crystal, flash,
decoupling — about 30 mm of the 76 available). B2 carries power (LDO,
charger, P-FET mux, Schottky, VBAT divider). Both are under the cell;
everything in them is ≤1.1 mm tall against a 3.05 mm standoff.

**Cell (50 × 34 × 6 mm, ~1000 mAh).** Taped to the back across the sockets,
spanning x 13.25–63.25, y 30–64, positioned to leave B3 clear.

**B3 is the accessible band.** RESET, BOOTSEL, JST-SH and the slide switch
(actuator off the west edge) — the parts a user must reach, kept out from
under the cell.

**Mounting holes.** Two in the north strip, two in B3 near the side edges.
Not a four-corner pattern: below row 3 there is only ~1 mm of board. If the
case needs symmetry, the board must grow ~4 mm at the bottom.

## Accepted trade-off: radio next to USB

Placing the RM2 in the north strip rather than a south strip saves 8 mm of
board height and was chosen deliberately. The cost is that the antenna ends
up ~58 mm from the USB-C shell and shares an edge with the cable, which is
the least favourable neighbour for a 2.4 GHz antenna. The sister project
already lists RM2 antenna placement as unverified against real hardware;
this variant does not improve that and should be treated as pre-production
until measured. Mitigations applied: maximum lateral separation the width
allows, and the keepout region kept entirely off-board.

## Implementation

One new file, `generate_macropad_mini.py`, importing `generate_macropad.py`
(already import-safe — its build is guarded behind `__main__`).

Reused unchanged: every `fp_*` builder, `RP2040_PINOUT`, the net list,
`build_schematic()`, `build_pro()`, `build_dru()`, `export_libs()`, and the
existing checkers. The variant supplies its own `BOARD`, `BLOCKS`, zone set
and `build_pcb()`. Placement is what differs, so that is the one function
rewritten.

Base-module globals (`PROJ`, `PRJDIR`) are pointed at `smk_macropad_mini/`
before calling any reused function, so the existing project is never written
to. `guard_existing_board()` stays in force for the original.

The 2,000-line generator is deliberately *not* copied. The sister repo keeps
two near-identical generators and has already paid for it — commit b439f3d
had to fix one bug in both files.

Scope is placement only: the board ships ratsnest-only, as the current
generator does. Routing is a separate decision after reviewing the floorplan.

## Verification

Checks are written before the placement, and the placement moves until they
pass:

1. No back-side footprint overlaps any switch socket pad or NPTH hole — the
   bands are verified, not assumed
2. Tall parts (RM2, USB-C, RESET, BOOTSEL, JST, slide switch) lie outside
   the cell rectangle
3. `check_overlaps()` — no unexpected courtyard collisions
4. `check_blocks()` — every footprint inside exactly one floorplan block
5. Every footprint inside the outline, with ≥0.3 mm copper-to-edge
   clearance (the 1 mm side margins in the width calculation above are
   what buy this)
6. `check_schematic()` — every pin still connected (the schematic is
   untouched, so this should be unchanged)

Then `kicad-cli pcb drc` — unconnected items are expected on a ratsnest-only
board; what matters is that no clearance or edge violations appear — and a
top/bottom render to review before deciding about routing.

## Out of scope

- Routing (deferred by explicit decision)
- Any circuit, net or schematic change
- Changes to the existing `smk_macropad/` board
- Case/plate design
