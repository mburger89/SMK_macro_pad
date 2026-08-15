# SMK Macropad — Production Readiness

*Refreshed 2026-08-14. Everything under "Verified this pass" was measured against
the current board; everything under "Carried forward" is from earlier passes and
has **not** been re-checked.*

> ## ⚠️ Do not run "Update Footprints from Library" on this board
>
> **Tools → Update Footprints from Library breaks SW18 and SW19.** Both 6 mm THT
> tactile switches are mounted on the **back**, and the update re-places their
> pads without preserving the mirrored orientation, so **pad 1 and pad 2 swap
> sides**. RUN and BOOTSEL then land on the GND pads. Observed damage: 6 shorts,
> 6 hole-clearance errors, 4 solder-mask bridges, 6 unconnected items.
>
> It gives no warning while doing this — the report prints
> `(no changes)` for **all 89 footprints**, including the two it just broke.
>
> This is not a defect in `kbd.pretty/SW_PUSH_6mm_THT.kicad_mod`. That footprint
> is correct: pad 1 at y −2.25, pad 2 at y +2.25, matching the board. The fault
> is in how the update handles back-mounted footprints.
>
> The 6 `lib_footprint_mismatch` DRC warnings tempt you to run it. **Don't.**
> Those warnings are cosmetic — redundant rotation angles the board generator
> baked into pad definitions. The copper was measured and is correct in all six
> cases (C23, C24, LED2, J1, SW18, SW19).
>
> If you ever must run it, commit first, and afterwards check SW18/SW19 pad 1 is
> at y = 123.45 (not 127.95). Recovery is `git checkout` of the .kicad_pcb
> followed by **File → Revert** in KiCad — Undo does not reliably back it out.

---

## Verdict

**No hard blockers remain.** Both blockers in the previous revision of this
document were already fixed, and the RF section — the last open design question —
has been corrected against the RM2 datasheet.

What stands between here and an order is process, not design: export gerbers and
check them, and decide how the four unassemblable BOM lines are handled.

---

## Verified this pass (2026-08-14)

### DRC — 0 errors, 0 unconnected

| Category | Count | Status |
|---|---|---|
| `courtyards_overlap` | 16 | **accepted** — hot-swap socket courtyard covers the whole 14 mm key envelope with the diode inside it, both on B.Cu. Physically fine; no pads collide |
| `silk_over_copper` | 8 | **accepted** — SW18/SW19 footprint silk rectangle over its own THT pads. A library cosmetic issue, moot if those switches become SMD |
| `lib_footprint_mismatch` | 6 | **accepted, do not "fix"** — see the warning above |
| `silk_edge_clearance` | 2 | **accepted** — USB-C connector silk at the board edge, inherent to an edge-mounted part |
| **Total** | **32** | all warnings, **no errors** |

Schematic parity: 116 issues, none of them defects — 85 field mismatches (BOM
metadata on symbols only), 24 net conflicts, 4 extra footprints (H1–H4, PCB-only
by design), 3 footprint/symbol mismatches.

The 24 net conflicts break down as 16 unused RP2040 GPIO pads, 5 RM2 GND pads the
symbol does not expose individually, 2 USB-C sideband pins and U3's NC pin. All
are "pad has no net, and the schematic agrees" — nothing electrical.

### RF section — corrected, and the reason the title block warning existed

The `antenna_keepout` rule area was **18.5 × 14.5 mm**; the RM2 datasheet
(Figure 6) specifies **35.5 × 18.5 mm**. The 14.5 figure is the *module's* width,
not the keepout's. It was also positioned to start at the module body edge, so it
protected empty board east of the RM2 while the antenna itself sat over solid
ground pour.

Measured before the fix: copper covered **100 % of the antenna strip on F.Cu,
B.Cu and In2.Cu**. Datasheet §2.6: *"The area around the antenna must be clear of
grounding to prevent shielding and de-tuning of the antenna."*

Now 35.5 × 18.5 mm on all four copper layers, positioned just clear of pins 1 and
21 so the module still grounds normally. **Antenna strip measured copper-free on
every layer.** The rule area also now disallows tracks and pads, not just vias and
pour, which is what the datasheet requires.

Consequential layout changes: C2 relocated to (240.10, 172.90) rotated 90°, and
BAT+ rerouted via B.Cu — the F.Cu corridor between U2 and the keepout is blocked
by a GND track at y = 168.8 and a PROG track at y = 166.516, leaving a 0.15 mm
slot. B.Cu and both inner layers were empty there.

### Key matrix nets are now labelled

The 16 diode↔switch nets were auto-named in the schematic but `N_R{r}C{c}` on the
PCB. Sixteen global labels were added, taking net conflicts from 56 to 24.
**Update PCB from Schematic is now safe for the matrix** — previously it would
have rewired all 16 keys.

### Board geometry

| | |
|---|---|
| Footprints / nets / pads | 89 / 61 / 343 |
| Tracks / vias | 792 / 68 |
| Copper layers | 4 — F.Cu 545 tracks, B.Cu 207, In1.Cu 40, In2.Cu 0 |
| GND pours | F.Cu, B.Cu, In2.Cu (all filled) |
| Total track length | 2402 mm |
| Board size | 119.1 × 89.4 mm |
| Min track / drill / annular | 0.15 / 0.30 / 0.15 mm — comfortably inside JLCPCB capability |
| Via geometry | 0.6 / 0.3 mm, uniform across all 68 |

---

## Before you order

1. **Export gerbers and drill files, and check them.** Never done — no gerber
   verification has been performed at any point.
2. **Update the title block.** It still reads *"VERIFY RF section before fab"*.
   That verification is now done; the text will otherwise outlive its purpose.
3. **Decide the four consigned BOM lines** (below).
4. Re-run DRC after any further edits. Expect 32 warnings, 0 errors.

---

## Assembly — carried forward from the sourcing pass

29 of 33 BOM lines are sourced, 22 of them JLC Basic parts with no feeder fee.
**19 placements JLCPCB cannot do**: 16 hot-swap sockets, U6 (RM2 module),
SW18/SW19 (6 mm THT tactiles) and J3 (THT SWD header). Consign or hand-solder.

The one worth changing is **SW18/SW19 → SMD** (`TS-1088-AR02016`, C720477, JLC
Basic) if you want fewer hand-soldered parts — and it would also retire 8 of the
32 DRC warnings and the back-mounted-footprint hazard described at the top of this
document. The sockets and the RM2 are unavoidable either way.

The fab gate's "3 components missing MPN" (SW18, SW19, U6) is expected — those are
exactly the consigned parts.

---

## Optional improvements — none blocking

| Item | Note |
|---|---|
| **SW17 0.38 mm from board edge** | Presumably intentional so the slide actuator clears the case. Be ready to confirm it during assembly review |
| **Untented via-in-pad on D17.1** | Solder can wick down the via and starve the joint on a power-path Schottky. Explicitly deferred as not worth the cost |
| **U1 thermal pad has 3 vias** | Analyzer wants ~12. Thermally fine on a board this low-power; more vias would improve ground integrity under the QFN |
| **16 courtyard overlaps** | DRC will never be clean until the socket courtyard is shrunk or the rule severity set to ignore |

---

## Stackup and EMC — carried forward, partly superseded

An earlier pass reported In2.Cu as completely empty and the GND pours as
outer-layer only. **That is no longer true**: In2.Cu now carries a filled GND
pour, added in commit `9c5f0e3`. The EMC findings from that pass (91) predate
both that change and the RF keepout correction, so they should be regenerated
before being acted on.

What still holds: In1.Cu carries only 40 tracks. If those could move to F/B, the
board could be ordered as **2-layer** and cost substantially less. Not a blocker
for a personal build; it matters if you intend to sell this or need CE/FCC
marking.

---

## Not assessed

- **Gerbers** — never exported, so no gerber or drill verification exists.
- **Datasheet-level pin verification** — only the RM2 has been checked against
  the manufacturer document (this pass, for the antenna keepout). RP2040 was
  checked in an earlier pass. Other ICs are consistency-checked against the
  netlist, not against manufacturer PDFs.
- **Thermal** — analyzer returned no findings; low-power board, nothing to model.
- **EMC** — see above; the existing findings are stale.

## Carried forward, not re-verified this pass

- Key matrix wiring checked pad-by-pad (every `Dn.2 ↔ SWn.1`, every ROW/COL
  assignment) and found identical between schematic and PCB.
- SPICE: 9 pass / 1 warn, where the warn was a testbench bug rather than a board
  defect.
- The sourcing figures above.
