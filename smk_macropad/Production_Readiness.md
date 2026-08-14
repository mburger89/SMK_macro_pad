# SMK Macropad — Production Readiness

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

**Verdict: NOT ready to order. One hard blocker remains, and it needs ~1.7 mm of copper in KiCad.**

> **Stale as of 2026-08-14.** Both blockers below are resolved: `VREG_VIN` is on
> `+3V3` and fully routed (DRC reports 0 unconnected), and DRC has been re-run
> against the current board. The RF keepout has also been corrected to the RM2
> datasheet. Outstanding items are now the 32 accepted DRC warnings — see the
> commit history.

Everything else is either already fixed, a known consigned-parts decision, or optional polish.

---

## 1. BLOCKER — RP2040 core-regulator input, and a correction to my own earlier fix

This is the same bug I've been chasing for three passes, and I got the fix **wrong** the first time. Full story, because it matters:

- **Original defect:** `VREG_VIN` (U1 pin 44, the input to RP2040's internal 1.1 V core LDO) was on its own isolated net with nothing but decoupling cap C10. No supply. The chip cannot boot.
- **My pass-2 "fix":** I tied it to **VSYS**. **That was wrong and would have destroyed the chip.** Raspberry Pi's RP2040 documentation specifies VREG_VIN as *"Power input for the internal core voltage regulator, nominal voltage 1.8 V to 3.3 V"* (absolute max 3.6 V). VSYS on this board runs **3.0–4.7 V** (4.2 V from the battery, or 5 V VBUS less the D17 Schottky drop). I'd have put up to 4.7 V onto a 3.6 V-max pin.
- **Corrected now:** VREG_VIN is on **+3V3** (the AP2112K output), matching the Pico reference design. Verified — U1.44 and C10.1 now sit on the +3V3 net alongside IOVDD and USB_VDD.
- **Also corrected:** the fix had **never reached the PCB at all**. The board file still had a `VREG_VIN` net right up until this pass. I've renamed it to `+3V3` there too.

### What you still have to do

Renaming the PCB net made U1.44 and C10 *members* of +3V3, but their copper is still a **physically isolated island** — I deliberately added no copper, since I can't run DRC here and didn't want to risk a short.

- Island sits at roughly **x 237.6–243.6, y 135.6–137.8 on F.Cu** (the 7 short traces between U1 pin 44 and C10).
- Nearest existing +3V3 copper is **1.66 mm away, at (236.10, 136.60) on F.Cu**.
- Open the board in KiCad — you'll now see a ratsnest airwire showing exactly this gap — and route it. It's a short hop on the same layer.

Then **refill zones (`B`) and re-run DRC.**

## 2. BLOCKER — DRC has not been run against the current board

`DRC.rpt` on disk is dated **27 Jul**; the PCB was last modified **1 Aug**, and I've changed a net since. That report's 143 "missing connection" entries reflect an old, half-routed state and are not meaningful now — but neither is its silence on current problems. Re-run it after the fix above. This is a gate item, not a finding.

## 3. Assembly — 19 placements JLCPCB cannot do (already known, decision needed)

From the sourcing pass: **16 hot-swap sockets**, **U6 (RM2 module)**, **SW18/SW19** (6 mm THT tactiles), and **J3** (THT SWD header) can't go through economy SMT assembly. Consign or hand-solder. The one worth changing is SW18/SW19 → SMD footprint (`TS-1088-AR02016`, C720477, JLC Basic) if you want fewer hand-soldered parts; the sockets and RM2 are unavoidable either way.

The fab gate still reports "3 components missing MPN" (SW18, SW19, U6) — that's expected and not a real blocker, since those are exactly the consigned parts.

## 4. Verified good — no action

- **Key matrix wiring is correct.** I checked all 16 keys pad-by-pad: every `Dn.2 ↔ SWn.1` pairing, plus every ROW and COL assignment, is **identical between schematic and PCB**. A miswired matrix would have passed DRC and produced a dead keyboard, so this was worth confirming explicitly.
- **All nets routed** (60/60), zones filled (GND 78%/76% on F.Cu/B.Cu), DFM tier "standard" — 0.15 mm min track, 0.3 mm min drill, 0.15 mm annular ring, all comfortably inside JLCPCB capability.
- SPICE: 9 pass / 1 warn (the warn was a bug in the tool's testbench, not your board).

## 5. Should fix before ordering — not strictly blocking

| Item | Detail |
|---|---|
| **SW17 0.38 mm from board edge** | JLC may flag it during assembly review. Presumably intentional so the slide actuator clears the case — just be ready to confirm it. |
| **Untented via-in-pad on D17.1** | Solder can wick down the via and starve the joint on a power-path Schottky. Tent it, or move the via off-pad. |
| **U1 ground/thermal pad has 3 vias** | Analyzer wants ~12. Low-power board so thermally fine, but more vias improve ground integrity under the QFN. |
| **16 courtyard overlaps (diode vs socket)** | Expected for a hot-swap keyboard — the socket's courtyard covers the whole 14 mm key envelope and the diode sits inside it, both on B.Cu. Physically fine, but your DRC will never be clean until you shrink the socket courtyard or set that rule's severity to ignore. Worth a quick visual check that no *pads* actually collide. |
| **Matrix nets unnamed in schematic** | The 16 diode↔switch nets are auto-named `__unnamed_N` in the schematic but `N_R0C0`-style in the PCB. They're correctly paired today (verified above), but if you ever run **Update PCB from Schematic**, KiCad will treat them as different nets and rewire. Add matching labels in the schematic to make this safe. |

## 6. Worth considering — stackup and EMC

The board declares a **4-layer** stackup, but:

- **In2.Cu is completely empty** — zero copper.
- **In1.Cu carries only 39 tracks** (vs 502 on F.Cu, 204 on B.Cu).
- The **GND pours are on the outer layers** (F.Cu and B.Cu), not on an inner plane.

This is what's driving the bulk of the 91 EMC findings — no solid reference plane, so clock and SPI nets have broken return paths, and the analyzer sees adjacent signal layers throughout. Two sensible directions:

- **Better EMC:** move GND to a solid inner plane (In1 or In2) and push signals outward. Meaningful re-layout, but fixes most findings at once.
- **Cheaper:** In1 only carries 39 tracks — if those can be rerouted onto F/B, you could order this as a **2-layer** board and drop the cost substantially.

Neither is a blocker for a hobby/personal build. It matters if you ever intend to sell this or need CE/FCC marking.

## 7. Not assessed

- **Gerbers** — not exported yet, so no gerber/drill verification was possible. Export and re-check before ordering.
- **Datasheet-level pin verification** — 0 datasheets on disk, so IC pin claims in earlier reviews are consistency-checked against the netlist, not verified against manufacturer PDFs. The exceptions are RP2040 and RM2, which I checked directly against Raspberry Pi's published documents.
- **Thermal** — analyzer returned no findings (low-power board, nothing to model).

---

## Short version

1. Route the 1.7 mm +3V3 connection to U1 pin 44 — **the board will not boot without it.**
2. Refill zones, re-run DRC, export gerbers.
3. Decide on SW18/SW19 (SMD swap vs hand-solder); accept consigned sockets + RM2.
4. Optional: tent the D17 via, add U1 ground vias, label the matrix nets, revisit the stackup.
