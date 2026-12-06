# Mini Board Fab Rework Implementation Plan

> **For agentic workers:** carry this out task by task, as the controller assigns. Never commit; the user commits at the **[C#]** points. Inputs and decisions are in `$S/inputs.md`.

**Goal:** Make `smk_macropad_mini` ready for JLCPCB Standard (two-sided) PCBA.
- Fix the verified blockers (Q1 source/drain swapped, VREG_VIN floating, 2-pad crystal footprint, no RM2 antenna keepout, likely wrong RM2 pad geometry) and the review majors (Q1 gate pulldown, 27 Ω USB resistors, RP2040 and RM2 decoupling, crystal placement, no via-in-pad, 0.15 mm minimum width, USB pair on one layer).
- Make the schematic, DRC and silkscreen cleanup into code.
- Regenerate and re-route.
- Produce Gerbers, drill files, and a JLC BOM and CPL.

**Approach:** every fix lives in mini-only code: `generate_macropad_mini.py` plus the new `mini_*.py` modules, `route_macropad_mini.py` and `heal_nets.py`. `generate_macropad.py` and `smk_macropad/` get **zero edits**, and the full-size output stays byte-identical. The board is regenerated, then re-routed. Nothing is hand-patched.

`$R` = `/Users/maxburger/esp/SMK_macro_pad`
`$S` = `/private/tmp/claude-501/-Users-maxburger-esp-kicad-mcp/36533793-c8ae-444f-9bf7-2ef7bbe5799b/scratchpad/rework`

## User decisions (final)
- **Fab:** JLCPCB Standard PCBA, both sides, 4-layer, 1 oz.
- **Q1:** AO3401A (C15127). G = VBUS, S = VSYS, D = BAT+. R13 100 k pulls the gate down to GND.
- **Crystal:** Pico setup. 12 MHz 3225 4-pad, CL ~10 pF (ABM8-272-T3 equivalent), C20/C21 15 pF, R16 1 k in series on XOUT.
- **LEDs:** LED1 CHG red, LED2 STATUS green (low Vf, ≤ 2.2 V typ).
- **Hand-soldered by the user:** RM2 (U6) and the KS-33 sockets (SW1–16). They are DNP, excluded from the JLC BOM and CPL, and get no paste.
- **R3:** 6.8 k is intentional (~150 mA for a 150 mAh cell).
- **Full-size board:** not built. Record its shared bugs in the docs only.

## A. Riskiest unknowns
1. **The router may not converge after B1 is re-placed. This is the dominant risk.**
   - `route_macropad_mini.py` has about 170 hard-coded coordinate tuples tuned to today's B1. These will break:
     - `SOUTH_ESCAPE` pins 20–23 and 44
     - in `escape_fanout`: `_link("DVDD"/"VREG_VIN")`, `ring33_b/f`, the fixed GND stitches for C20/C21/C6/U4, the FB1.1 via-in-pad, and `dm_jump`/`dp_jump`
     - `USB_DP_HAUL`/`USB_DM_HAUL`
     - the XIN waypoints in `phase_critical`
     - in `phase_power`: the J1 VBUS via-in-pad (19.05, 8.645) and the Q1 pad roles
   - **De-risking:**
     - U1 stays at (65.5, 37.185).
     - The new east caps reuse FB1/C6's exact pad rectangles.
     - The T2 spike runs before any polish.
     - Routing goes in stages (R0 baseline → R1 circuit and rules with HEAD-like placement → R3 final placement), each with a failure ledger.
   - **Fallback ladder:** relax distance targets → one via each on XIN/XOUT → 0.5 mm vias → named via-in-pad with JLC resin fill. The last step needs the user's sign-off.
2. **B5: the RM2 footprint is probably wrong.**
   - The sister project derived the pads from "centered spans" in the dimension callouts.
   - RM2 datasheet Release 7, Figures 6 and 7: pin 1's centre is about 5.4–5.5 mm from the antenna edge, against 3.75 mm in `fp_rm2`.
   - The keepout is 35.5 × 18.5 mm centred on the module. It reaches 5.0 mm inside the antenna end, which would put today's pins 1 and 21 inside it.
   - The land may be 1.0 × 2.0 mm with a 0.5 mm overhang.
   - T1 measures this. Gate **G1** is the user accepting the corrected pads.
   - PDF: `~/esp/SMK_Keyboard/datasheets/RP-008943-DS-7-Radio Module 2 Datasheet.pdf` (Figure 6 is a raster image).
3. **Decoupling within 2–3 mm cannot be done on B.Cu** for U1's north and south supply pins: the north has zero room up to the row-0 housing, and the south runs into SW8's NPTH. The only way to get there is an F.Cu strip, y 32.5–36.55, between the row-0 and row-1 switch F.CrtYd, directly over U1's north half. Gate **G2**: the user OKs F-side parts there (plate or keycap clearance).
4. **JLC bottom-side CPL rotation** can't be verified offline. Use an offset table plus a mandatory check in JLC's preview (T12).
5. **Parts to verify:**
   - crystal: CL 8–10 pF, ESR ≤ 60 Ω, pinout 1/3 crystal, 2/4 GND
   - LED2 green part
   - U5 substitute GD25Q16EEIGR (C2986331): check its land against `fp_flash8`
6. **The 0.15 mm width floor** removes the 0.10 mm necks (DVDD-23 slot, QSPI interior lanes, the 48/49 lanes, the CC1 0.09 lane). Those escapes must be re-derived in T8/T9.

## B. Corrections to inputs.md
- **HEAD `f17ac82` is this session's unpushed commit.** It changed `generate_macropad.py` and `smk_macropad/`. The full-size byte baseline is **HEAD: 486269 bytes**, sha256 `c3b6c0a73de0d4c6531e2ac2619e9d469ef9a0bfdfe20ec6113861d72180200b`. HANDOFF's 485682 is stale.
- **The B4 keepout on the board is x 50.25–76.5, y 0–5.5.** R10 (55.5, 4.0) and part of LED1 sit inside it and must move. The generator docstring line "only 0.5mm of board falls inside" is wrong.
- **Stock 3225-4Pin pads are 1.4 × 1.2** (not 1.15). The courtyard is ±2.1 × ±1.75.
- **The old KS-33 courtyard is 17.6 × 15**, not 19.4 × 15.
- **M-008 baseline:**
  - 60 vias overlap SMD pads, 14 of them on KS-33 socket pads.
  - The 12 vias under U1's body sit outside the 3.2 mm EP and are tented.
  - 22 segments are under 0.15 mm (minimum 0.09).
- **The comment in `build_pcb()` about U1's pin faces is the front-side map.** U1 is mirrored, so pins 1–14 face east and 29–42 face west. FB1/C6 (ADC_AVDD, pin 43 at the NW corner) are on the wrong side; their current spots are next to IOVDD pins 1 and 10.
- **M-006 supersedes the router's documented round-5 "XIN long" ruling.** Say so in HANDOFF.

## C. The seam: mini owns its circuit
`generate_macropad_mini.main()` calls `gm.build_schematic()` verbatim, and its circuit details are hard-coded inside closures.

**Decision:**
- New `mini_schematic.py` holds `build_schematic_mini()`: a copy of HEAD's `gm.build_schematic` body, edited, reusing gm's primitives.
- `build_lib_symbols_mini()` = `gm.build_lib_symbols()` + asserted post-processing + new symbols.
- Footprint deltas go in `mini_footprints.py`.
- gm globals are swapped **only inside context managers** (`mini_nets()`, `lib_overrides()`).

**Byte-identity check** (after every generator task, in a fresh process that does not import mini):
```
cd $R && git diff --exit-code HEAD -- generate_macropad.py smk_macropad/ && git status --short smk_macropad/
python3 -B -c "import hashlib,generate_macropad as gm; gm.FPBOX.clear(); t=gm.build_schematic()+gm.build_pcb()+gm.build_pro()+gm.build_dru(0.15); print(len(t), hashlib.sha256(t.encode()).hexdigest())"
```
Expected: no diff, empty status, `486269 c3b6c0a7…200b`. Add a unit test that the gm hash is unchanged before and after entering and leaving `lib_overrides()` and `mini_nets()`.

## D. Standard commands
| What | Command |
|---|---|
| DRC | `kicad-cli pcb drc --format json --severity-error --severity-warning --schematic-parity --refill-zones [--save-board] -o $S/x.json <board>` |
| ERC | `kicad-cli sch erc --format json --severity-error --severity-warning -o $S/erc.json $R/smk_macropad_mini/smk_macropad_mini.kicad_sch` |
| Tests | `python3 test_macropad_mini.py` |
| KiCad python | `KPY=/Applications/KiCad/KiCad.app/Contents/Frameworks/Python.framework/Versions/Current/bin/python3` (pcbnew 10.0.8) |
| Regenerate | `rm -f smk_macropad_mini/smk_macropad_mini.kicad_pcb && python3 generate_macropad_mini.py` |

`kicad-cli` is at `/opt/homebrew/bin/kicad-cli` (10.0.8).

**Never:**
- pass `--force`
- edit `generate_macropad.py` or `smk_macropad/`
- run any `git stash` command
- run "Update Footprints from Library"
- hand-edit a routed board
- commit

## E. Tasks

| Wave | Tasks |
|---|---|
| 0 | T0 (controller) |
| 1 (parallel, separate files) | T1, T2, T3, T5, T10, T12a |
| 2 (parallel) | T4, T6; both need T3, and T4's RM2 part needs G1 |
| Gates | G1 (RM2 geometry), G2 (placement variant and F-side OK) |
| 3 (sequential, shared files) | T7a → T8 → T7b → T9 |
| 4 | T11 → T13 → T12b; T14 runs alongside T12b |

Each wave-1/2 task writes its tests in its own `test_mini_<area>.py`, in plain-assert runner style. T14 wires them into `test_macropad_mini.py`.

### T0: Pre-flight (controller)
1. Make sure no KiCad lock file is live, and delete the stale one.
2. Record `git stash list`, `git status` and HEAD into `$S/reference/`.
3. Preserve the six hand-edited files in `$S/reference/` (`.kicad_pcb`, `.kicad_sch`, `.kicad_pro`, `.kicad_dru`, `kbd.kicad_sym`, `kbd.pretty/SW_Gateron_KS33_HS.kicad_mod`), plus `git diff` as `handedits.diff`. Verify them with shasum.
4. Restore those six paths from HEAD.
5. Take baselines:
   - the gm hash
   - tests: 74/75, with "side: back model flipped" failing
   - router R0 in scratch: about 1538 segments / 252 vias, "gate A: all checks pass"
6. **T0b:** replace `test_back_model_is_flipped` with `test_back_model_not_double_flipped`. It asserts `gm._smodel("B") == {}` and that the B-side fp_0603 has `(rotate (xyz 0 0 0))` and `(offset (xyz 0 0 0))`. Expected: 75/75.

**[C0]**

### T1: RM2 geometry and keepout (research → `$S/rm2_geometry.md`)
- Extract the Figure 6/7 rasters (`pdfimages -png`; run helper Python with `-I`).
- Measure in pixels, scaled from the 14.5/16.5/35.5/30.0 callouts. Cross-check that bottom-row pin 8 lands 2.75 mm from the edge.
- Report: pin 1 and pin 7 centres from the antenna edge, land length/width/overhang, and the keepout polygon in footprint-local and board coordinates. Expected board keepout after rot 270, clipped: x 50.25–76.5, y 0–5.5.
- If the result differs from `gm.RM2_PADS` by more than 0.3 mm, flag it for G1. The user may supply Raspberry Pi's footprint files.

### T2: Placement and routability spike (scratch only, throwaway)
- Work on copies in `$S/spike/` and hack in Variant A and Variant B (section F), with crude net changes: VREG_VIN → +3V3, the USB/XOUT splits, the new parts.
- Run the generator checks, then `rt.compute()` phase by phase. Wrap each phase so the first `AssertionError` or worklist item is logged.
- Deliverable `$S/spike/report.md`, per variant:
  - whether the checks pass
  - cap-pad → pin-pad distance for each U1 supply pin
  - which crystal option is reachable (F1/F2)
  - which router reservations break
  - an effort estimate
- Feeds **G2**.

### T3: `mini_parts.py` + `test_mini_parts.py`
- `PARTS: dict[ref, Part(value, lib_fp, mpn, manufacturer, lcsc, dnp, note)]`, `fields(ref)`, `DNP_REFS = {U6, SW1..16}`, `BOARD_ONLY = {H1..H4}`.
- Seed it from `$S/../lcsc/lcsc_map.csv`.
- **New parts:**

  | Ref | Part | Role |
  |---|---|---|
  | R13 | 100 k (C25803) | VBUS–GND |
  | R14 | 27 Ω 1% 0603 | USB_DP |
  | R15 | 27 Ω 1% 0603 | USB_DM |
  | R16 | 1 k (C21190) | XOUT series |
  | C23 | 100 n (C14663) | RM2 |
  | C24 | 10 µ | RM2 |

- **Changed parts:**
  - C20/C21 → 15 pF C0G basic
  - Q1 → AO3401A C15127
  - Y1 → per A5
  - LED1 red C2286
  - LED2 green
  - U5 GD25Q16EEIGR C2986331, flagged
  - J3 → an exact 1×3 2.54 mm header (C5156075 is 1×30)
- **Value fixes:** SW19 `BOOTSEL`; U2 `MCP73831-2ACI/OT`; J2 a single string, the same on schematic and PCB.
- Verify every LCSC number with the `kicad-happy:lcsc` skill (stock, basic or extended) and record the date.
- **Tests:**
  - every placed ref has an entry
  - every non-DNP, non-H ref has an LCSC number matching `^C\d+$`
  - the DNP set is exact

### T5: `heal_nets.py` engine (backward-compatible) + `test_mini_engine.py`
- `Board._parse` collects `self.keepouts = [(layers, pts)]` from zones with `(keepout …)`. It must handle both single-line and multi-line formats. Add `point_in_poly`.
- `Obstacles`: a point within `halo` of a keepout on that layer counts as blocked.
- `route(..., no_via_in_pad=False)`: when True, reject vias with `obs.in_pad(x, y, vdia/2 + 0.05)`.
- New helpers: `vias_in_pads(board)` and `acute_junctions(segs, min_deg=30.0)`, which flags same-net, same-layer segments meeting at a point or teeing into a segment.
- **Verify:**
  - new tests pass
  - `python3 heal_nets.py smk_macropad/smk_macropad.kicad_pcb --nets +3V3 2>&1 | head -5` is identical before and after (never `--in-place`)
  - existing tests pass

### T10: `place_labels_mini.py` (runs under `$KPY`, uses pcbnew)
- Codifies `$S/../fab/place.py`. CLI: `$KPY place_labels_mini.py <board> --check|--solve`.
- `--solve` moves Reference fields only (position, 0°/90° angle, size 1.0/0.15) and saves. It exits non-zero if any label has no legal site.
- **Obstacles:**
  - other parts' pads and holes
  - Fab bodies
  - silk
  - the KS-33 housing (-7.075, 2.455)..(5.275, 7.995) as a back keepout
  - other labels
  - gr_text
  - a 0.4 mm edge inset
- Deterministic: sorted, 0.1 mm grid, covers every visible reference.
- **Verify** on `$S/reference/smk_macropad_mini.kicad_pcb` copied into scratch:
  - pos export is identical before and after
  - silk DRC counts are 0
  - running it twice gives the same result

### T12a: `export_fab_mini.py` skeleton + `test_mini_fab.py`
- Output goes to `$R/smk_macropad_mini/fab/` (gitignored).
- **Gerbers:** F/In1/In2/B.Cu, F/B Paste, Silk, Mask, Edge.Cuts.
- **Drill:** Excellon with PTH/NPTH separated, plus a map. Zip it with the Gerbers.
- **BOM:** `kicad-cli sch export bom`, including LCSC and excluding DNP. Group it into `jlc_bom.csv` with columns `Comment,Designator,Footprint,LCSC Part #`. Cross-check against `mini_parts.PARTS`; abort on a mismatch, a missing LCSC number, or any DNP or H ref.
- **CPL:** `kicad-cli pcb export pos --format csv --units mm --side both --exclude-dnp`.
  - Drop H*.
  - Columns `Designator,Mid X,Mid Y,Layer,Rotation`, with Layer Top/Bottom. No `--bottom-negate-x`.
  - All rotation logic lives in `jlc_rotation(row)`, which applies `ROT_OFFSET[lib_fp][side]`. Seed the table from the kicad-jlcpcb-tools database: SOT-23/-5/-6 +180, QFN +90/270, SOD-123 +180, USB-C per its entry.
  - Assert the CPL designators equal the BOM designators.
  - Write `cpl_review.md` for the user to check in JLC's preview.
- Develop it against the HEAD board in scratch.

### T4: `mini_footprints.py` + `test_mini_footprints.py` (needs T3; RM2 part needs G1)
- `fp_crystal_3225_4p(...)`:
  - lib id stays `kbd:XTAL_3225`
  - pads 1 (-1.1, 0.85), 2 (1.1, 0.85), 3 (1.1, -0.85), 4 (-1.1, -0.85), roundrect 1.4 × 1.2, built with `gm._sx/_sr/_slayers`
  - nets: 1 = XIN, 3 = XOUT_XTAL, 2/4 = GND
  - courtyard ±2.1 × ±1.75, Fab ±1.6 × 1.25, pin-1 mark, stock STEP model
- `gateron_courtyard(fp)`: replace the B.CrtYd rect with the 8-point poly from inputs.md, keeping the uuid. Assert exactly one replacement.
- `fp_hole_mini`: attributes `board_only exclude_from_pos_files exclude_from_bom`.
- `with_fields(fp, ref)`: add hidden MPN/Manufacturer/LCSC properties with uuid `gm.U("fpfield", ref, key)`, and set Value from PARTS.
- `dnp(fp)`: add the dnp attribute and strip paste, for U6 and SW1–16.
- `fp_rm2_mini`: the G1 geometry.
- `fp_btn6mm_mini`: model offset fix (~(-3.25, 2.25, 0); verify in a render).
- `fp_jst_sh_mini`: value fix.
- `lib_overrides()` context manager: swaps the gm footprint and symbol builders during `gm.export_libs()` and restores them in `finally`.
- **Tests:**
  - the 4-pad geometry mirrored for side B
  - the courtyard poly
  - hole attributes
  - fields
  - `_socket_features()` still returns 6
  - the gm hash is unchanged across `lib_overrides()`

### T6: `mini_schematic.py` + `test_mini_schematic.py` (needs T3)
`build_schematic_mini()` is a copy of HEAD's `gm.build_schematic`, with these deltas:
1. **Q1:** S (pin 2) → VSYS, D (pin 3) → BAT+. Value AO3401A.
2. **VREG_VIN:** U1 pin 44 → +3V3 (local pinout copy). C10 → +3V3/GND.
3. **Crystal:** Y1 gets the new `XTAL_GND24` symbol, with pins 2/4 on GND. R16 sits between XOUT and XOUT_XTAL. C20 on XIN and C21 on XOUT_XTAL, both 15 pF.
4. **USB:** R14 USB_DP ↔ USB_DP_MCU and R15 USB_DM ↔ USB_DM_MCU. The connector/ESD side keeps USB_DP/DM; U1 pins 46/47 go to the `*_MCU` nets.
5. **Gate pulldown:** R13 between VBUS and GND.
6. **RM2 decoupling:** C23 and C24 on +3V3/GND.
7. **Values and fields:** values come from PARTS, and `sym_inst(props=fields(ref))` carries the fields. Add `(dnp yes)` for DNP_REFS. LEDs read CHG red / STATUS green.
8. **Key nets:** 16 global labels `N_R{r}C{c}` (passive), on the SW pin 1 / D pin 2 wire.
9. **PWR_FLAGs** on GND, VSYS, VBUS and ADC_AVDD. Reference: `$S/../sch/edit.py`.
10. **Stale text:** fix the "NOT routed" SWD line and "18p".

`build_lib_symbols_mini()`:
- RP2040 pin types by pin number:
  - IOVDD ×6, USB_VDD 48, DVDD 23/50, ADC_AVDD 43, VREG_VIN 44 → `power_in`
  - VREG_VOUT 45 → `power_out`
  - TESTEN 19 → `input`
  - Assert 13 substitutions.
- RM2: hidden power_in GND pins 4, 7, 11, 15, 21, stacked on pin 1. Add them to U6's instance pins.
- New `XTAL_GND24` and `PWR_FLAG` symbols.

Unconnected nets:
- `unconnected_net(ref, pin_name, pad)` returns `unconnected-(REF-PIN{slash}...-PadN)`.
- `NC_PAD_NETS` covers 19 pads: U1 pads 12–18, 27–32, 34, 39, 40; J1 A8/B8; U3 pad 4. The exact names are in `$S/../sch/par2.json`.

`NETS_MINI` = gm.NETS − VREG_VIN + XOUT_XTAL, USB_DP_MCU, USB_DM_MCU + the 19 unconnected nets.

**Tests:**
- `gm.check_schematic` passes on a tempdir output
- Q1 nets are correct
- no VREG_VIN anywhere
- 16 N_R labels
- 4 PWR_FLAGs

### T7a: Wire the circuit into `generate_macropad_mini.py` (placement near HEAD; needs T4, T6, G1)
**`mini_nets()` context:** rebinds gm.NETS/NETI. `build_pcb()` runs its whole body inside it.

**`build_pcb()` changes:**
- Q1 gets `{1: VBUS, 2: VSYS, 3: BAT+}`.
- `rp_net`: 44 → +3V3, 46/47 → `*_MCU`, NC pads → NC_PAD_NETS. Do the same for J1 A8/B8 and U3.4.
- Wrappers:
  - every footprint goes through `with_fields`
  - DNP on U6 and SW1–16
  - holes use `fp_hole_mini`
  - KS-33 gets `gateron_courtyard`
  - RM2 uses `fp_rm2_mini`
  - Y1 uses `fp_crystal_3225_4p` at the old spot, with `place(..., 2.1, 1.75)`
- **North strip front row** must end west of x = 49.75. Candidate: R1 30.6, R2 34.0, LED2 37.4, R12 40.8, LED1 44.2, R10 47.6 at y = 4.0. Or R10 goes to (55.5, 7.0) with R11 at (55.5, 9.6). T2 picks.
- C23 (100 n) at (59.4, 16.0) rot 90 and C24 (10 µ) at (59.4, 12.4) rot 90, both F.Cu, west of U6.
- R13 goes in B2 row B under Q1.
- R14, R15 and R16 go wherever T2 shows the router is disturbed least.

**Keepout:** one rule-area zone per the T1 polygon on F.Cu, In1.Cu, In2.Cu and B.Cu, with `(keepout (tracks not_allowed)(vias not_allowed)(pads allowed)(copperpour not_allowed)(footprints allowed))`.

**New checks:**
- `check_keepout_pads()`: no pad except U6's inside the keepout.
- `check_front_clearance()`: F-side parts against the switch F.CrtYd ±7.5 and the NPTH.

**`build_pro_mini()`:** `gm.build_pro(min_hole=0.2)` JSON, plus `rule_severities: {"lib_footprint_mismatch": "ignore"}` and `min_track_width` 0.15.

**`build_dru_mini()`:** `gm.build_dru(0.15)`, plus:
- the two scoped courtyard rules from `$S/reference/*.kicad_dru` (D* vs SW* -2 mm; SW* vs U1/U2/U3 -0.5 mm), extended only for pairs that are proven to have real copper gaps;
- `(rule "GND pads: one resolved spoke" (constraint min_resolved_spokes 1) (condition "A.Type == 'Pad' && A.NetName == 'GND'"))`. Every SMD GND pad also has a router stitch via, which T8 gates. This avoids the tombstoning risk of `zone_connect 2`. J1 A12/B1/S1 may still use `(zone_connect 2)`.

**`main()`:** write `build_schematic_mini()`, and run `with lib_overrides(): gm.export_libs()`.

**Comment fixes:** the mirrored pin-face comment and the keepout docstring.

**Verify:**
- the generator checks print
- byte identity holds
- ERC has 0 errors
- unrouted DRC: parity 0, courtyards 0, items_not_allowed 0
- the new tests pass
- list the router tests that are known to fail at this point

### T8: Router stages R1/R2, circuit and rules (needs T5, T7a)
**`_route()` wrapper:** every `hn.route(` call goes through it with `no_via_in_pad=True`.

**Remove the deliberate in-pad commits:**
- the FB1.1 via in `escape_fanout`
- `j1_east_v` in `phase_power`
- the `phase_gnd` `spiral(..., allow_in_pad=True)` fallback

**Widths:** floor of 0.15 mm. Raise the 0.10 widths in `SOUTH_ESCAPE` and the 0.09 CC1 lane, and re-derive any escape that `_assert_escapes` rejects.

**Nets:**
- VREG_VIN → +3V3
- USB_DP/DM run J1 ↔ U4 ↔ R14/R15 on F.Cu only
- `*_MCU` legs: U1 pin → one dive via → R pad
- XOUT → R16 → XOUT_XTAL → Y1.3/C21
- swap Q1's roles in the VSYS/BAT+ caterpillars
- add R13 to VBUS
- add C23/C24 to +3V3
- update the U6 pads

**U1.19:** `SOUTH_ESCAPE[19] = ([(66.5,40.835),(66.5,41.3),(65.6,41.75)], True, W_STUB)`. Remove U1.19 from `GND_POUR_FED`, and stitch U3.2 if possible.

**`phase_smooth`:** revert any straightening that creates `hn.acute_junctions`.

**`usb_skew`:** check both halves.

**`gate_a` new failures:**
- `vias_in_pads` is non-empty
- any segment is under 0.15 mm
- any copper is inside the keepout plus its halo
- any acute junction
- USB_DP/DM has any via, or a `*_MCU` net doesn't have exactly 1 via
- skew > 0.5 mm on either half
- U1.19 or U1.57 is an island without a via

**Verify:**
- the router exits 0 on a scratch unrouted board
- `--emit-file` into a scratch project, then DRC: 0 errors, 0 unconnected
- update the router tests' net lists
- report the M-008 cost: via-in-pad 60 → 0, plus the via and length deltas

**[C1]** after T3–T8 are green.

### T7b: Final B1 placement (needs G2, T8)
- Implement the chosen variant from section F.
- Add BLOCKS entries "B1S crystal pocket (back)" and, for Variant B, "FS front strip", with block_group `"fstrip"`. Pocket and strip parts get `band=True`.
- **Verify:**
  - the generator checks pass
  - `check_front_clearance` passes
  - `check_hole_clearance` passes (H2 seat ≤ y 36.985)
  - courtyard DRC is 0 under the scoped rules
  - byte identity holds

### T9: Router stage R3 (needs T7b; iterative, ledger in `$S/router_ledger.md`)
**Rework the reservations against the new placement:**
- **South (crystal):** F1 is preferred. XOUT goes through the SW gate to R16, XIN through the south slot, and DVDD-23 is re-homed via the interior ring. F2 is the fallback: XIN loops SE around SW8's hole.
- **West:** W1/W2 caps; the ring33 link.
- **North (Variant B):** the F-strip caps tie to the escape vias of pins 44, 45, 50, 48/49 and 42. R14/R15 go at the USB dive vias.
- **East:** C14/C15 take the old FB1/C6 rectangles. Retarget the C6 GND stitch to C15.

**`decap_report(board, plan)`:** prints, for each U1 supply pin, the straight-line and routed distance to its cap.

**Gates:**
- the decap report meets the G2 targets
- XIN, XOUT and XOUT_XTAL are B.Cu only with no vias, at most 15 mm long under F1 or 25 mm under F2 (today 71 mm)
- all T8 gates still hold

**Timebox:** two rounds, then step down the fallback ladder with the user's sign-off.

### T11: `build_mini.py` orchestrator (needs T8/T9, T10)
1. Refuse to run if a lock file exists or `smk_macropad/` is dirty.
2. Regenerate.
3. Route into a scratch project (copied project files, 3dmodels symlinked).
4. DRC with `--refill-zones --save-board`.
5. `$KPY place_labels_mini.py --solve`.
6. Run the final DRC gate.
7. Install the board into the repo.
8. Run the ERC gate.
9. Print a summary.

**[C2]**

### T12b: Fab outputs (needs T13)
- Run `python3 export_fab_mini.py`. The user checks `cpl_review.md` in JLC's preview, and confirmed corrections go back into `ROT_OFFSET`.
- **JLC order options:**
  - 4 layers, 1.6 mm, JLC04161H-7628, 1 oz outer
  - vias tented
  - PCBA Standard, both sides
  - edge rails, fiducials and tooling holes added by JLC
  - confirm parts placement
  - THT: JLC solders SW18/SW19 (TS665CJ; verify its pitch) and J3

### T13: Verification gates (controller), in order
1. `build_mini.py`: DRC 0 errors and 0 unconnected; every warning explained. Expect 0 for `courtyards_overlap`, `lib_footprint_mismatch`, `starved_thermal`, silk*, dangling, `copper_sliver` and `items_not_allowed`.
2. ERC: 0 errors.
3. Parity: 0.
4. Tests: all pass.
5. Renders: top, bottom, and the copper in the keepout region.
6. Blocker spot checks, by script, on the board plus the netlist:
   - **B1:** Q1 1/2/3 = VBUS/VSYS/BAT+
   - **B2:** U1.44 = +3V3, C10 = {+3V3, GND}, no VREG_VIN net
   - **B3:** Y1 has 4 pads; 2/4 = GND, 1 = XIN, 3 = XOUT_XTAL; R16 is in series
   - **B4:** the keepout is on all 4 layers, with no segment, via or fill inside it
   - **B5:** U6's pads match T1
7. `git diff --exit-code HEAD -- generate_macropad.py smk_macropad/`, the gm hash, and `git stash list` unchanged.

### T14: Docs and test integration (alongside T12b)
**`test_macropad_mini.py`:** imports the `test_mini_*` TESTS lists.

**README:**
- R3 6.8 k ≈ 150 mA
- VREG_VIN tied to +3V3
- Q1 AO3401A, S = VSYS, D = BAT+, plus the R13 pulldown
- crystal 3225 4-pad, 15 pF caps, R16 1 k
- 27 Ω USB resistors
- RM2 decoupling, keepout and pads
- DNP and hand-solder notes
- the U5 substitute
- LED colours
- the `build_mini.py` / `export_fab_mini.py` workflow
- the DRC numbers

**HANDOFF.md:**
- current state
- the pipeline
- the KiCad python requirement
- the 486269 baseline
- the mini schematic has now diverged
- **bugs left in the full-size board:** Q1 S/D, VREG_VIN, the 2-pad crystal, RM2 pads and keepout, pin types, no 27 Ω, no gate pulldown, no RM2 decoupling
- the superseded round-5 XIN ruling
- landmines

**[C3]**

## F. Placement candidates for T2 (mm)
U1 is fixed at (65.5, 37.185), with courtyard 61.3..69.7 × 32.985..41.385. The H2 seat is x 56.175–60.175, y 32.985–36.985.

**Variant A (B.Cu only):**
- **East:** C14 100 n (pin 1) at (71.6, 35.135) and C15 100 n (pin 10) at (71.6, 39.235). +3V3 on the west pad, ~1.1–1.3 mm to the pin.
- **West block:** x ≤ 60.9, y 37.05–41.25, with rows W1 y = 37.95 and W2 y = 40.35, and slots at x 59.4 / 56.0 / 52.6.
  - W1-59.4: C16 (pin 33, ~0.9 mm)
  - W2-59.4: R16, near the SW-gate exit (61.9, 42.1)
  - the rest: C20, C21, C13 (DVDD-23), FB1/C6 (ADC_AVDD, ~6–7 mm from pin 43), C17
- **SW crystal pocket:** x 60.45–65.0, y 41.30–46.35. Y1 at ~(62.65, 43.4), courtyard 60.55–64.75 × 41.65–45.15. That is 0.35 mm to SW8's hole box and 0.2 mm to D8.
- **North-face pins 42–50 (C10, C11, C12, C18):** about 5–9 mm away is the best B.Cu can do.
- **R14/R15:** F.Cu north strip, about 15 mm from U1. Acceptable at Full Speed, but misses the "few mm" target.

**Variant B (A plus an F strip; needs G2):**
- F.Cu rows FS1 y = 33.6 (courtyard 32.7–34.5) and FS2 y = 35.6 (34.7–36.5), with slots at x 62.0 / 65.4 / 68.8 / 72.2.
- The strip holds R14/R15 at the USB dive vias, plus C10 (pin 44), C11 1 µ (pin 45), C12 (pin 50), C18 (pins 48/49) and C17 (pin 42).
- Each one ties to its pin's escape via at about 2–3 mm.

## G. Cost and risk
- **M-008 (no via-in-pad):** 60 → 0. Each needs a 0.6–1.0 mm dog-bone. Most failure-prone at the U6 pads, J1 VBUS, matrix diodes and U4.
- **M-011:** up to 22 necks need re-deriving.
- **M-010:** DM's 9 layer hops drop to 0 on F.Cu. The keepout doesn't touch the USB path (x < 50).
- **Effort:** about 2–5 router rounds for T8 and T9. Everything else is mechanical.

Sources:
- RM2 datasheet: https://datasheets.raspberrypi.com/rm2/rm2-datasheet.pdf (RP-008943-DS-7)
- local copy: `~/esp/SMK_Keyboard/datasheets/`

---

## H. Gate decisions and wave-1 results (2026-11-28)

**G1: RM2 geometry. ACCEPTED (official footprint).**
- T1's source is Raspberry Pi's official KiCad footprint RP-008966-DP-1. It agrees with KiCad's `RF_Module:RMC20452T` and with the datasheet's Figure 6 to about ±0.05 mm.
- The generator's `RM2_PADS` is **mirrored**: it numbers clockwise, but the module numbers counter-clockwise. Every pad is also 0.5–2 mm off, and the pads are 1×1 instead of 1×2 with a 0.5 mm overhang.
- True geometry, local frame with the antenna at -X:
  - pins 1–7 at lx = -2.55 + 1.5(n-1), ly = +6.75, pad 1.0×2.0
  - pins 8–14 at lx = +7.75, ly = +4.5 - 1.5(n-8), pad 2.0×1.0
  - pins 15–21 at lx = 6.45 - 1.5(n-15), ly = -6.75, pad 1.0×2.0
- The pin→net mapping by pin number is unchanged.
- Keepout, footprint-local: (-21.75,-17.75)..(-3.25,17.75). On the board, clipped: x 50.25–76.5, y 0–5.5.
- Report: `$S/rm2_geometry.md`. Official files: `$S/dl/rpi/kicad/rpi_rmc20452t.kicad_mod` and `RPI_RMC20452T.kicad_sym`.
- The full-size board shares this bug. Record it in the docs only.

**G2: the user chose BACK SIDE ONLY, so Variant A.**
- No F.Cu parts between the key rows. Decoupling for the north-face pins will sit about 5–18 mm away.
- Within Variant A, order row A and the west block so the **most important caps sit closest**:
  1. C11 1 µF on VREG_VOUT (pin 45), for regulator stability
  2. C10 1 µF on VREG_VIN (pin 44)
  3. C12 on DVDD 50
  4. C18 on USB_VDD 48 / IOVDD 49
  5. C17 on IOVDD 42
- C13 and C19 for pins 22/23 go at W2 (about 4.2–4.6 mm) if the crystal still fits.
- Report the final decap table (`decap_report`). Moving H2 is out of scope; it's a mechanical decision.

**T2 spike findings** (full text in the controller's notes; the spike files are in `$S/spike/`):
- R0 baseline: 1538 segments, 252 vias, gate A green, 157 s.
- Variant A passes all the generator checks, with the R14/R15 F.Cu north-strip spots at (36.0, 8.5) and (39.4, 8.5).
- D8's courtyard (y 42.55–47.55) blocks west of the crystal pocket, so C20, C21 and R16 sit in row W2, 3–10 mm from Y1.
- Y1 should be at rot 90 or 180 (y = 43.5 avoids U1's courtyard).
- Under today's escape plan XIN is 28–32 mm and XOUT 47 mm. Reaching the 15 mm (F1) or 25 mm (F2) gates needs **new south escapes for pins 19–23**, not edits to the reservations.
- Breakage inventory: 19 router sites.
  - 9 dynamic:
    - SOUTH_ESCAPE[21], [23]
    - `_link("VREG_VIN")`, `_link("DVDD")`
    - the RM2_ON jumper (60.75, 37.385)
    - the fixed GND stitches for C20/C21/C6
    - `dm_jump`
    - the pin-48 via (62.0, 33.5)
  - 10 static:
    - the crystal block in `phase_critical`
    - the USB hauls, `dp_jump` and `usb_skew`
    - the Q1 roles in `phase_power`
    - the +3V3 ring and `cap_row`
    - the DVDD groups
    - the FB1.1 via-in-pad
    - the FB1/C6 In2 hops
    - RUN, R8 and C9
    - `GND_POUR_FED` and the stitch targets
    - the J1 VBUS via-in-pad
- Budget: 4–6 router rounds.

**Part fixes after T3:**
- C4 and C7 change to C19702 (10 V, both on +3V3).
- **Y1 (C362368) pinout is unverified.** T4 must confirm 1/3 = crystal and 2/4 = GND from its datasheet, or choose a crystal whose pinout is confirmed.
- LED2 is C2986030 (yellow-green 569 nm, Vf 2.0 V), the classic "green" indicator.

**Execution change:**
- With G2 decided, **T7a places the final Variant A layout directly** (T7b folds into T7a).
- **T8 and T9 merge** into one iterative router task with a ledger in `$S/router_ledger.md`.
