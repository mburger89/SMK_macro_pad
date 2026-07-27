# SMK Macro Pad — 4×4, RP2040 + Raspberry Pi RM2 wireless

A 16-key (4×4) wireless macro pad. KiCad hardware project, generated from a
Python script rather than hand-drawn in the GUI — the `.kicad_pcb`/
`.kicad_sch` files are build artifacts of `generate_macropad.py`, not the
source of truth. This is a sibling project to `~/esp/SMK_Keyboard`
(59-key wireless keyboard) and deliberately reuses that project's
RP2040/RM2/power reference circuit and footprints.

- **MCU:** RP2040 chip-down (QFN-56) + external W25Q16JV QSPI flash + 12MHz
  crystal (RP2040 has no internal flash — this is required, not optional).
- **Wireless:** Raspberry Pi RM2 (Radio Module 2, RMC20452T) — the same
  CYW43439 die used in Pico W, packaged on a 1.5mm-pitch castellated module
  with an integrated, pre-tuned antenna. Wired to gSPI on GPIO23/24/25/29 —
  the exact default pins the Pico SDK's `cyw43-driver` + BTstack expect, so
  firmware can use the same software stack as Pico W/Pico 2 W unmodified.
- **Matrix:** 4×4, COL2ROW, one 1N4148W diode per key, Gateron KS-33
  hot-swap sockets (same footprint as the keyboard project).
- **Power:** USB-C (HRO TYPE-C-31-M-12) → USBLC6-2SC6 ESD → MCP73831 Li-ion
  charger (500mA via 2.0kΩ PROG) → power mux (small SOD-123 Schottky from
  VBUS, DMG3415U P-FET from battery) → VSYS → AP2112K-3.3 LDO → +3V3, gated
  by a slide switch (true hardware off). Battery-voltage sense via a
  1MΩ/1MΩ divider into an ADC-capable GPIO.
- **Extras:** SWD debug header, RESET + BOOTSEL buttons, one
  firmware-controlled status LED (GPIO8).

Open `smk_macropad/smk_macropad.kicad_pro` in KiCad 9/10 (files are written
in KiCad 8 format, which later versions read natively).

## Why this looks like the keyboard project

Rather than re-deriving a wireless RP2040 design from scratch, this reuses
the sister project's already-datasheet-verified work: the RP2040 QFN-56
pinout table, the RM2 module's pinout/footprint/gSPI wiring, and the
USB/charger/LDO/power-mux reference circuit are transcribed unchanged from
`SMK_Keyboard/generate_kbd_rp2040.py` (see that file's own header for the
specific datasheet sections each of those was checked against). What's new
here is a much smaller 4×4 matrix, no per-key RGB, no ESP32 variant, and a
fresh board layout sized for 16 keys instead of 59.

## GPIO map

| Function | GPIO | Net |
|---|---|---|
| Matrix rows | GPIO0–3 | ROW0–3 |
| Matrix columns | GPIO4–7 | COL0–3 |
| Status LED | GPIO8 | STATUS_LED |
| *(spare)* | GPIO9–17, 27, 28 | — |
| RM2 WL_ON + BT_ON | GPIO23 | RM2_ON |
| RM2 gSPI data/nIRQ | GPIO24 | RM2_DATA (→ RM2_DOUT via 470Ω, RM2_NIRQ via 10kΩ) |
| RM2 gSPI CS | GPIO25 | RM2_CS |
| RM2 gSPI CLK | GPIO29 | RM2_SCLK |
| Battery sense | GPIO26/ADC0 | VBAT_SENSE |
| SWD | GPIO24(SWCLK)/GPIO25(SWDIO)* | SWCLK/SWDIO |

\* RP2040's dedicated SWCLK/SWDIO pins (24/25 on the QFN-56 pinout) are
separate from the GPIO24/25 numbers used above for RM2 — same pin-number
coincidence as the sister project, not a conflict (see `RP2040_PINOUT` in
the generator for the authoritative pin table).

## Build pipeline

1. `generate_macropad.py` — emits the full KiCad project (schematic + PCB,
   footprints, symbols) from scratch into `smk_macropad/`. Stdlib only
   (`uuid`, `os`, `json`) — no venv needed. Re-run any time to regenerate
   after editing the script; it overwrites the project directory contents.
   Includes a basic automated bounding-box overlap scan (prints warnings
   for any two footprint courtyards that collide) as a sanity check —
   see `check_overlaps()`.
2. **Not yet done: routing.** This script only places footprints and
   declares nets — the board ships as ratsnest-only (no `(segment ...)`
   tracks). Route it either interactively in KiCad's PCB editor, or by
   adapting the sister project's `route_kbd_rp2040.py` A* router to this
   net list (same net names/topology, much smaller board).
3. **Not yet done: fab export.** Once routed, fill zones and export
   Gerbers using KiCad's own bundled Python (needs `pcbnew`), the same way
   the keyboard project's `export_fab.py` does.

## Verification status (read before fab)

- RP2040 pinout/QFN-56 pad geometry, RM2 pinout/gSPI wiring/footprint,
  MCP73831/AP2112K-3.3/USBLC6-2SC6/DMG3415U reference circuit, USB-C pad
  map, Gateron KS-33 hot-swap footprint: **high confidence** — unchanged
  from the sister project's own datasheet-checked work.
- Matrix diode topology/wiring: **high confidence** — same COL2ROW pattern
  and footprints as the verified keyboard, just a smaller grid.
- Board layout/component placement: **new for this board.** Placed with
  generous spacing and checked with the script's own bounding-box overlap
  scan, but NOT run through KiCad's real DRC or a routed check. Expect to
  nudge a few parts once you open it in KiCad, especially anywhere near
  the RP2040/flash cluster (a small courtyard overlap between U1 and U5 is
  inherited from the same tight spacing the keyboard project uses there —
  cosmetic, not a copper-clearance issue).
- Each matrix key's diode (`SW{n}` / `D{n}`) shows as a courtyard overlap
  in the scan — this is expected and intentional (same relative offset the
  keyboard project uses across all 59 of its keys), not a new problem.
- RM2 antenna keepout zone (west edge) placement: **VERIFY** — not
  physically prototyped, same caveat as the keyboard project.
- Status LED (GPIO8) and battery-sense divider are this project's own
  additions (not present on the keyboard board) — straightforward, but
  unverified against a real assembled board.

## Repo contents

- `generate_macropad.py` — the actual source of truth (see above).
- `smk_macropad/` — generated KiCad project (`.kicad_pro/.kicad_sch/.kicad_pcb`,
  `kbd.kicad_sym`, `kbd.pretty/`, library tables).
- `smk_macropad/3dmodels/` — hand-authored/vendor 3D models copied from the
  sister project (Gateron switch/socket, USB-C, JST-SH, slide switch).
- Datasheets for the RP2040/RM2/etc. are not duplicated here — see
  `~/esp/SMK_Keyboard/datasheets/` for the same parts' reference PDFs.
