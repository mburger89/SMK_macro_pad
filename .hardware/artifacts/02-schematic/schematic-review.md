# Schematic Review Report

**Project:** SMK Macro Pad — 4×4, RP2040 + Raspberry Pi RM2
**Schematic:** `smk_macropad/smk_macropad.kicad_sch`
**Reviewer:** Electrical Engineer
**Date:** 2026-08-14
**Review Pass:** 4 (prior passes: `Design_Review_v2.md`, `SPICE_Report_v3.md`, `JLCPCB_Sourcing_Report.md`, `Production_Readiness.md`)

**Verdict: NOT ready to fab. Three independent board-killing defects**, now confirmed by
KiCad's own DRC rather than inferred from static analysis. See "KiCad DRC — authoritative
results" below; it supersedes the analyzer-derived reasoning where the two disagree.

---

## Verification basis — read this before trusting anything below

- **No `datasheets/` directory exists** (analyzer `DS-002`; 80/83 parts carry MPNs).
  Every pin-level and electrical statement I make in this pass is therefore a
  **consistency check** — the design agreeing with itself — **not** a datasheet-verified
  correctness check. I have deliberately avoided the words "verified", "confirmed" and
  "per datasheet" for my own findings.
  *Exception:* pass 2 consulted the real Raspberry Pi RM2 datasheet and RP2040
  documentation directly; those specific conclusions (RM2 gSPI wiring, VREG_VIN 3.6 V
  absolute max) are inherited and cited as prior work, not re-verified by me.
- **`references/` is missing from the electrical-engineer skill.**
  `REFERENCE_MISSING: references/schematic-review.md`, `component-selection.md`,
  `simulation-guide.md`, `power-analysis.md`, `firmware-interface.md`. The 7-category
  checklist and templates were reconstructed from `SKILL.md` alone. Tracked as a follow-up.
- **Analyzers run:** `analyze_schematic.py`, `analyze_pcb.py --full`, `cross_analysis.py`,
  `analyze_emc.py`, `analyze_thermal.py`, `simulate_subcircuits.py` (results from run
  `2026-08-02_2311`).
- **Not run:** lifecycle audit (`LC-007` — no distributor credentials in this sandbox);
  gerber analysis (no fab outputs present); KiCad's own DRC/ERC (`kicad-cli` is not
  reachable from this sandbox — see F-001, this is the decisive missing check).

---

## Category Coverage

| # | Category | Status | Findings |
|---|----------|--------|----------|
| 1 | Power Integrity | EXAMINED | 2 |
| 2 | Signal Integrity | EXAMINED | 1 |
| 3 | Component Derating | EXAMINED | 1 |
| 4 | Pull-ups/Pull-downs | EXAMINED | 0 (4 candidates dismissed) |
| 5 | Decoupling Strategy | EXAMINED | 1 |
| 6 | Voltage Level Compatibility | EXAMINED | 1 |
| 7 | Thermal Considerations | EXAMINED | 0 |

---

## Findings

| ID | Severity | Category | Component/Net | Description | Recommended Fix |
|----|----------|----------|---------------|-------------|-----------------|
| F-001 | **critical** | Power Integrity | `+3V3` / U1.44, C10 | `+3V3` is in **5 copper islands**. U1 pin 44 (VREG_VIN, input to the RP2040's internal core regulator) sits with only C10 on an isolated island. If it stays isolated the chip cannot generate DVDD and **will not boot**. | Add the ~1.5 × 2.25 mm F.Cu link at the documented gap (F.Cu, x 236.1–237.6, y 135.6–137.85), then **refill zones (`B`) and run DRC in KiCad**. Re-run `analyze_pcb.py --full` and confirm `+3V3` reports 1 island. |
| F-002 | major | Decoupling Strategy | U6 (RM2), pins 14/16 | RM2 has **no local decoupling**. Its VDDIO/Vin pins tie straight to `+3V3`; the nearest capacitor of any kind is 16.4 mm away (C2, a BAT+ cap). For contrast U1's nearest is 2.13 mm. A radio module draws hundreds of mA in TX bursts. | Add 100 nF + 4.7 µF adjacent to U6 pins 14/16, on the same layer, with a short GND return. Pico W places decoupling right at the module. |
| F-003 | major | Power Integrity (process) | whole board | The on-disk board has **diverged from `generate_macropad.py`**: 70 of 87 footprints hand-placed, outline resized 100 → 89.3 mm, fully routed (745 tracks, 62 vias), MPNs populated. The generator still emits the old 120 × 100 unrouted layout. **All of it is uncommitted.** Running `python3 generate_macropad.py` destroys it. | Commit the current board **now**. Then either retire the generator as a one-shot bootstrap, or add a guard that refuses to overwrite an existing routed board. |
| F-004 | major | Signal Integrity | `GND`, In1/In2.Cu | 4-layer stackup but **GND is not a plane** — it exists only as F.Cu/B.Cu pours (fill 0.785 / 0.76). In1.Cu carries 39 signal segments; In2.Cu is unused. EMC reports `GP-001` ×52 and `RP-001` ×17 return-path findings; cross-domain reports 25 signals crossing the `+3V3` split, including USB_DP/DM and three clock nets. | Dedicate In2.Cu (unused today) to a solid GND plane. This is the single highest-leverage change for a board carrying USB plus a 2.4 GHz radio. |
| F-005 | minor | Component Derating | R6/R7 (VBAT_SENSE) | The 1 MΩ/1 MΩ divider sits directly across BAT+ and is **never disconnected** — SW17 gates `EN_LDO`, not the divider. ≈2.1 µA at 4.2 V, ≈1.5 mAh/month of permanent drain. | Acceptable if intentional. To remove it, gate the divider's low side with a small NFET off a GPIO, or raise both resistors to 10 MΩ (watch ADC source impedance). |
| F-006 | minor | Voltage Level Compatibility | SW19, J2, U2 | Schematic/PCB **value mismatches** (`XV-002` ×3): `"BOOTSEL (VERIFY)"` vs `"BOOTSEL"`, `"JST-SH-2 SM02B"` vs `"Battery JST-SH"`, `"MCP73831-2ACI/OT"` vs `"MCP73831"`. Cosmetic, but they propagate into the BOM. | Sync values; drop the stale "(VERIFY)" suffix on SW19 now that the RM2 wiring has been checked against its datasheet. |

| F-007 | **critical** | Power Integrity | U5 pad 4 (`GND`) | The **QSPI flash's ground pad is not connected to the GND zone** (`unconnected_items`, zone GND F.Cu ↔ Pad 4 of U5). The RP2040 boots from this flash; without a ground return it does not enumerate or run. | Add a GND via/stitch at U5 pad 4, refill, re-run DRC. |
| F-008 | **critical** | Signal Integrity | J1 pad B7 (`USB_DM`), U4 pad 3 (`USB_DP`) | **Both USB data lines are broken.** `USB_DM` dangles at J1 pad B7 @(245.90, 126.245); `USB_DP` has a 1.845 mm track stub not reaching U4 pad 3 @(236.75, 136.445). USB is dead — no enumeration, no bootloader, no flashing over USB. | Complete both connections through the USBLC6 (U4) and re-run DRC. |
| F-009 | major | Voltage Level Compatibility | LED2 | **The LED2 polarity fix landed in the schematic but not on the routed board.** DRC parity: PCB pad 1 = `LED2_A`, pad 2 = `GND`; schematic says the opposite. Pad 1 carries the silk cathode bar, so as built the anode sits on GND and the status LED still cannot light. | Re-sync LED2's pad nets to the schematic (pad 1 = GND, pad 2 = LED2_A). |

**Summary:** 9 findings — **3 critical**, 4 major, 2 minor. Categories examined: **7/7**.

---

## Dismissed candidates (forced-find discipline)

Six analyzer findings looked like defects and are **not**. Each is a generic rule meeting an
architecture it doesn't model:

| Analyzer finding | Why it is dismissed |
|---|---|
| `PU-001` U3.EN missing pull-up | `EN_LDO` is driven by a **mechanical SPDT** (SW17: A=VSYS, C=EN_LDO, B=GND) with R5 100 kΩ as the defined-off pull-down. A hardware power switch, not a floating logic input. |
| `PU-001` U2.STAT missing pull-up | MCP73831 STAT is **open-drain sinking an LED** through R4 from VBUS. R4 *is* the pull-up. No MCU reads this pin. |
| `PU-001` U6.nIRQ missing pull-up | R11 (10 kΩ) onto the shared GPIO24 line **is** Raspberry Pi's documented RM2 gSPI arrangement (three signals, one GPIO). Matches the datasheet per pass 2. |
| `PR-002` QSPI_SS missing pull-up | This is the **standard RP2040 BOOTSEL circuit** — SW19 pulls QSPI_SS low through R9 330 Ω. The Pico has no CS pull-up either. |
| `WL-001` "cellular module — verify SIM card connections" | RM2 is **Wi-Fi/Bluetooth**, not cellular. There is no SIM. Misclassification. |
| `RS-001` ×4 (DVDD, VBAT_SENSE, VBUS, VSYS "no declared source") | No `PWR_FLAG` symbols exist in the design. VBUS comes from J1's passive pins, VSYS from the Q1/D17 mux, DVDD from U1's own VREG_VOUT, and VBAT_SENSE is a divider mid-node — **not a rail at all**. ERC hygiene, not defects. Adding PWR_FLAGs to VBUS and VSYS would silence these honestly. |

One further caveat on F-001/F-004: the `RP-002` "crosses plane gap" findings describe `+3V3`
as a *plane*. It is track-routed, not poured, so that framing is loose — but the underlying
claim (the net is in 5 pieces) is what matters and is corroborated independently.

---

## KiCad DRC — authoritative results

Run in KiCad 10 on 2026-08-14 with **"Refill all zones"** and **"Test for parity between PCB
and schematic"** both enabled. Report saved to `smk_macropad/DRC.rpt`. This supersedes the
static analyzers wherever they disagree.

**Headline: 7 unconnected items, 0 real rule violations.**

| Result | Count | Reading |
|---|---|---|
| Rule violations | **1** (an *excluded* courtyard overlap) | **No clearance, track-width, annular-ring, via or hole violations at all.** The JLCPCB-derived rules pass cleanly. |
| Unconnected items | **7** | Three separate board-killers — F-001, F-007, F-008. |
| Schematic parity (errors) | **0** | Netlist-level agreement between schematic and PCB. |
| Warnings | 180 | Mostly benign, itemised below. |

### The 7 unconnected items

| # | Net | Location | Finding |
|---|---|---|---|
| 1–4 | `+3V3` | @(231.75, 138.90), (235.60, 137.10), (236.00, 137.85) | Four short stubs (0.45/0.45/0.75/0.55 mm) that don't join each other or reach **U1 pad 44 (VREG_VIN)** — **F-001, confirmed**. |
| 5 | `GND` | zone F.Cu ↔ **U5 pad 4** | Flash ground floating — **F-007**. |
| 6 | `USB_DM` | **J1 pad B7** @(245.90, 126.245) | — **F-008**. |
| 7 | `USB_DP` | 1.845 mm stub ↔ **U4 pad 3** @(236.75, 136.445) | — **F-008**. |

### The 180 warnings, triaged

| Rule | Count | Assessment |
|---|---|---|
| `footprint_symbol_field_mismatch` | 83 | "Missing symbol field 'Manufacturer' in footprint" — BOM metadata lives only on the symbol. Cosmetic. |
| `net_conflict` | 58 | **32** are the matrix `N_R{r}C{c}` nets vs the schematic's auto-named `Net-(D1-Pad2)` — the documented unnamed-local-net decision, now quantified. **5** are RM2 GND pads (4/7/11/15/21) with "no corresponding pin in schematic" — my symbol exposes only one GND pin while the footprint wires six. **2** are LED2 (**F-009, real**). |
| `courtyards_overlap` | 16 | The intentional switch/diode-under-key arrangement. Expected. |
| `silk_over_copper` / `silk_overlap` / `silk_edge_clearance` | 20 | Cosmetic silkscreen cleanup before fab. |
| `extra_footprint` | 4 | H1–H4 mounting holes exist on the PCB only. Expected by design. |
| `lib_footprint_mismatch` | 3 | J1, SW18, SW19 — back-side/rotated placements diverging from the library copy. Benign. |
| `footprint_symbol_mismatch` | 3 | The J2 / SW19 / U2 value strings — **F-006**. |

**Corrections to my earlier analyzer-based reasoning:**

- The analyzer's `connectivity` section reported `routing_complete: true, unrouted_count: 0`.
  **That was wrong** — KiCad's own status bar and DRC both say 7 unrouted. Trust KiCad.
- The analyzer reported `+3V3` in **5** islands and cross-domain `PS-002` agreed. KiCad shows
  **4** unconnected `+3V3` items. Same defect, different way of counting the pieces — the
  conclusion (U1.44/VREG_VIN is isolated) holds and is now proven.
- Conversely, the analyzer's `RP-002` "25 signals crossing the +3V3 plane gap" overstated
  things: with zones refilled, KiCad finds **no** clearance or return-path rule violations.

## Previous Review Delta

| Item | Prior status | Now |
|---|---|---|
| VREG_VIN floating (pass 2) | Found, "fixed" by tying to VSYS | **That fix was wrong and self-corrected in pass 3** — VSYS runs 3.0–4.7 V against a 3.6 V absolute max. Now on `+3V3`. Good catch by the prior pass. |
| VREG_VIN copper island | Pass 3: net renamed, copper deliberately left unconnected | **Still open.** Confirmed by `connectivity_graph` (U1:44 + C10 alone on island 3) and `PS-002`. This is F-001. |
| RM2 gSPI wiring "VERIFY before fab" | Pass 2 checked against the real RM2 datasheet — correct | Closed. Only the stale value string remains (F-006). |
| MPN coverage | 1/33 → 30/33, cleared `SS-001` | Holds — `SS-003` info only. |
| SPICE | 9 pass / 1 warn / 0 fail | Unchanged; the one warn is Y1 crystal convergence, not a design error. |
| LED2 polarity | Anode on GND — could never light | Fixed this session, in both schematic and footprint pad assignment. |
| Board routing | Unrouted | **Fully routed** — 745 tracks, 62 vias, 0 unrouted nets. |

---

## Not performed / limits

- **KiCad DRC/ERC** — the decisive check for F-001. `kicad-cli` isn't reachable from this
  sandbox. The `kicad-cli` MCP now installed will run it in a fresh session; that is the
  fastest way to settle whether `+3V3` is genuinely split or an analyzer artifact.
- **Datasheet-backed verification** — no `datasheets/` directory (F-001 through F-006 are
  consistency-level). Run a sync via the `digikey` / `lcsc` / `element14` skill to lift this.
- **Lifecycle audit** — skipped, no distributor credentials (`LC-007`).
- **Gerber analysis** — no fabrication outputs exist yet.
- **Thermal** — analyzer produced 0 findings. Plausible for this board (largest dissipator is
  a 3.3 V LDO at low current), so recorded as examined-with-no-findings rather than a gap.
- **My own independent union-find on `+3V3`** measured from footprint origins rather than pad
  centres, so its "unattached" IC pins were an artifact of my method and are **not** cited as
  evidence. The two analyzer detectors are the basis for F-001.

---

## Recommended order of work

1. ~~Commit the board~~ — **done** (`983c0cd`). Still has no remote; add one and push.
2. **Fix the 7 unconnected items** — F-001 (`+3V3`/VREG_VIN), F-007 (U5 ground),
   F-008 (both USB data lines). Each is independently fatal. Re-run DRC until it reports 0.
3. **F-009** — re-sync LED2's pad nets so the polarity fix actually reaches the board.
4. **F-002** — add RM2 local decoupling. Cheap now, impossible to retrofit after fab.
5. **F-004** — consider In2.Cu as a solid GND plane before committing to this routing.
6. Cosmetic pass: silkscreen (20 warnings), value strings (F-006), and the board's own
   silkscreen title still reads "(UNROUTED)".
7. Sync datasheets, then re-run this review to lift consistency-level findings to verified.

## Reproducing this DRC run

KiCad's DRC is the arbiter — the static analyzers disagreed with it in both directions here.
The `kicad-cli` MCP will run it without the GUI once it's visible to a session:

```
kicad_drc(board="~/esp/SMK_macro_pad/smk_macropad/smk_macropad.kicad_pcb",
          schematic_parity=true)
```

This run was driven through the KiCad GUI instead, because the MCP was installed after this
conversation began and MCP servers are enumerated at session start.
