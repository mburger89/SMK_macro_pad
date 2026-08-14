# Schematic Review Report

**Project:** SMK Macro Pad — 4×4, RP2040 + Raspberry Pi RM2
**Schematic:** `smk_macropad/smk_macropad.kicad_sch`
**Reviewer:** Electrical Engineer
**Date:** 2026-08-14
**Review Pass:** 4 (prior passes: `Design_Review_v2.md`, `SPICE_Report_v3.md`, `JLCPCB_Sourcing_Report.md`, `Production_Readiness.md`)

**Verdict: NOT ready to fab.** One critical power-integrity blocker is still open and is
independently confirmed by two detectors. Two further major findings (wireless decoupling,
ground-plane strategy) should be resolved before ordering.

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

**Summary:** 6 findings — **1 critical**, 3 major, 2 minor. Categories examined: **7/7**.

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

1. **Commit the board now** — the routed, hand-placed, MPN-populated design is uncommitted
   and one `generate_macropad.py` run from being lost (F-003).
2. **Close F-001** — add the copper, refill zones, run DRC, re-analyze until `+3V3` is one island.
3. **F-002** — add RM2 local decoupling. Cheap, and hard to retrofit after fab.
4. **F-004** — move GND to a real plane on In2.Cu before committing to this routing.
5. Sync datasheets, then re-run this review to convert consistency-level findings into
   verified ones.
