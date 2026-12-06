# Handoff — SMK Macro Pad (mini board, fab handoff)

**Branch:** `feat/mini-routing`. **Repo:** `/Users/maxburger/esp/SMK_macro_pad`.
Python generators are the source of truth; the KiCad files are build artifacts.

> **The full-size board (`generate_macropad.py`, `smk_macropad/`) was NOT
> reworked and is NOT fab-ready.** It is deliberately frozen (output
> byte-identical) and shares bugs B1-B5 below. Fix them in the generator
> before anyone builds or orders it.

## Current state

- Mini board: `smk_macropad_mini/smk_macropad_mini.kicad_pcb`, routed and
  installed. DRC 0 errors / 0 warnings / 0 unconnected / 0 schematic parity.
  ERC 0. 1663 segments, 213 vias.
- Fab files (gitignored): `smk_macropad_mini/fab/` holds `gerbers.zip`,
  drill, `jlc_bom.csv`, `jlc_cpl.csv`, `cpl_review.md`, `order_notes.md`.
- Hard design rules held: XIN/XOUT/XOUT_XTAL on B.Cu with no vias (about
  11-12 mm); USB DP/DM on F.Cu with no vias (skew 0.326 mm; `*_MCU` legs 1 via
  each, skew 0.240 mm); 4 EP thermal vias, 0.15 mm minimum width, no via in
  pad; no copper in the RM2 keepout (x 50.25-76.5, y 0-5.5, all layers).
- Blockers fixed on the mini, still present on the full-size board:
  - B1: Q1 (AO3401A) source/drain swapped; now pads 1/2/3 = VBUS/VSYS/BAT+.
  - B2: VREG_VIN floated; now tied to +3V3.
  - B3: 2-pad crystal; now 4-pad 3225 12 MHz, 15 pF caps, 1 k XOUT series.
  - B4: no RM2 antenna keepout; keepout zone added.
  - B5: RM2 footprint mirrored with wrong geometry; now Raspberry Pi's
    official geometry (`docs/reference/rm2/`).

## Fab-handoff checklist

### 1. Order settings (from `fab/order_notes.md`)
- [ ] JLCPCB Standard PCBA, assemble both sides.
- [ ] 4 layers, 1.6 mm, JLC04161H-7628 stackup, 1 oz outer copper.
      Board colour: `order_notes.md` does not specify one; choose it at order.
- [ ] Vias tented. Edge rails, fiducials and tooling holes added by JLC.
- [ ] Upload `gerbers.zip`, `jlc_bom.csv` and `jlc_cpl.csv`.

### 2. MUST check in JLC's placement preview: bottom-side rotations
The CPL convention is bottom: `final = (180 - KiCad rot + offset) mod 360`;
top: `final = (KiCad rot + offset) mod 360`. **It is unverified.** The offsets
(`ROT_OFFSET` in `export_fab_mini.py`) were seeded from memory of the
Bouni/kicad-jlcpcb-tools rotation database, which could not be fetched offline.
- [ ] Unverified `ROT_OFFSET` footprints: RP2040_QFN56, FLASH_USON8,
      XTAL_3225, the USB-C connector (HRO TYPE-C-31-M-12), JST SH (J2).
- [ ] Polarity: LED1/LED2 cathodes, D1-D17, Q1, U2/U3/U4.
- [ ] Walk the footprint-by-side checklist at the bottom of `fab/cpl_review.md`.
- [ ] Feed every confirmed correction back into `ROT_OFFSET` in
      `export_fab_mini.py`, then re-export.

### 3. Parts to verify before ordering
- [ ] **U5 GD25Q16EEIGR (C2986331):** substitute for the out-of-stock
      W25Q16JVUXIQ (C2843335). Check its USON-8 land (pad pitch/size, exposed
      pad) against the `FLASH_USON8` footprint.
- [ ] **J3 SWD header C46971109** (XFCN PZ254V-21-03-A60-1900): manufacturer,
      datasheet and pin length (listing says 10 mm overall) are unverified.
- [ ] **SW18/SW19 TS665CJ C393938:** check the pin pitch against the 6 mm THT
      footprint.
- [ ] **Stock of every part**, especially those flagged "LCSC stock 0, check
      JLC library stock" in `mini_parts.py` (the 16 V X5R capacitor note).

### 4. Hand-solder list (not in BOM/CPL, no paste)
- U6, the RM2 module (RMC20452T).
- SW1-SW16, Gateron KS-33 hot-swap sockets.
- Optional: J3, SW18, SW19 (THT on the back). Otherwise JLC charges its
  manual-solder fee.

### 5. Cosmetic, known
- 11 silk ref labels were placed by the label solver's fallback ("not nearest
  to own part") and sit away from their parts: C10, C12, C14, C19, C22, FB1,
  Q1, R8, U3, U5, Y1. Labels around U1 on the back are crowded. Silk DRC is 0.

## Superseded: the round-5 XIN ruling
The router documented a round-5 ruling called "XIN long" (a long XIN route was
accepted; the exact original wording is not reproduced in the current docs).
Under the old escape plan XIN ran 28-32 mm and XOUT 47 mm. **Decision M-006
supersedes it.** Rule now: XIN, XOUT and XOUT_XTAL on B.Cu only, no vias, at
most 15 mm each. The installed board has XIN 11.02, XOUT 11.62, XOUT_XTAL
12.01 mm. Do not re-open the long-XIN ruling.

## How to regenerate
```bash
python3 -B build_mini.py        # ~6 min, deterministic; installs the board
python3 -B export_fab_mini.py   # writes smk_macropad_mini/fab/
```
- **All fixes go in generator/router/export code** (`mini_schematic.py`,
  `generate_macropad_mini.py`, `mini_footprints.py`, `mini_parts.py`,
  `route_macropad_mini.py`, `place_labels_mini.py`, `export_fab_mini.py`),
  **never in hand-patched board files**. The next build overwrites them.
- Needs KiCad's bundled python (for the label solver) and `kicad-cli` 10.x.
  Close KiCad first: `build_mini.py` refuses to run with lock files present.
- Tests (plain asserts, run each): `test_macropad_mini.py`,
  `test_mini_engine.py`, `test_mini_footprints.py`, `test_mini_parts.py`,
  `test_mini_schematic.py`, `test_mini_fab.py`, `test_mini_build.py`.
  `test_macropad_mini.py` does not yet aggregate the others.
- Full history of routing rounds: `docs/superpowers/rework/router_ledger.md`.
  Plan: `docs/superpowers/plans/2026-11-28-mini-fab-rework.md`.

## Landmines
1. **Never run "Update Footprints from Library"** on the mini board: most
   parts are mirrored onto B.Cu and KiCad would un-flip them.
2. The full-size generator's output must stay byte-identical unless you are
   deliberately fixing B1-B5 there. Its HEAD baseline is 486269 bytes, sha256
   `c3b6c0a73de0d4c6531e2ac2619e9d469ef9a0bfdfe20ec6113861d72180200b`.
   Do not use `--force` on it.
3. The mini schematic has diverged from the full-size one (it is owned by
   `mini_schematic.py`).
4. DRC needs `--refill-zones`, otherwise clearance is judged against empty
   pours.
5. `core.symlinks` must be `true`: `smk_macropad_mini/3dmodels` is a symlink.
6. RM2 antenna placement (north edge, 51.6 mm from USB-C) and the whole
   design are unprototyped; the board has never been fabricated.
