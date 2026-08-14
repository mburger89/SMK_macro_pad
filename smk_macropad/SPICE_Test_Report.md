# SMK Macropad — SPICE / Circuit Validation Report

**Project:** SMK Macro Pad — 4x4, RP2040 + Raspberry Pi RM2 wireless
**Schematic:** smk_macropad.kicad_sch (rev A)
**Date:** 2026-08-02

## Methodology note

The specialized `kicad-happy:spice` / `kicad-happy:kicad` plugins that the electrical-engineer
skill normally delegates to aren't installed in this environment, and the sandbox has no
root access to install the `ngspice` binary (apt and conda mirrors are network-blocked).
Instead: component values and net topology were read directly out of
`smk_macropad.kicad_sch`, and the two circuits that are genuinely worth simulating
numerically (the battery-voltage divider) were run through **ahkab**, a pure-Python
SPICE-equivalent engine (DC operating-point + transient), installed on the fly. Everything
else below is a standard hand-calculation, which is how an EE would validate a resistor
network or a crystal load-cap anyway — SPICE doesn't add anything for a plain divider or
series R-LED chain. The script is included (`simulation_results.py`) so you can rerun or
extend it.

## Bottom line

The digital/MCU side of this board (RP2040, crystal, decoupling, ADC filtering, USB-C CC
pull-downs) tracks the official Raspberry Pi Pico reference design almost value-for-value,
which is reassuring — that circuit is proven in the field. The parts that are custom to
this design (Li-ion charging, power-path, battery-sense divider) are where the real risk
lives, and one of them (charge current) needs a decision from you before fab. The title
block itself already flags the RM2 wireless module and BOOTSEL wiring as open items — I
couldn't resolve those from the schematic alone (they need the RM2 module datasheet
pinout, not SPICE), so treat this report as complementary to that existing TODO, not a
replacement for it.

## Findings

| ID | Severity | Area | Component/Net | Finding |
|----|----------|------|---------------|---------|
| F-1 | **Major** | Battery charging | U2 (MCP73831), R3 = 2.0kΩ | R3 programs the MCP73831 to **500 mA** fast-charge current — the chip's absolute maximum. `Iset(mA) = 1000 / Rprog(kΩ)`. Charging a small Li-ion/LiPo pouch cell (commonly 100–400 mAh in a macropad) at 500 mA means 1.25–5C, well above the standard 0.5–1C safe charge rate and a real fire/swelling risk if the cell is small. **Confirm the actual battery's mAh and max charge C-rating, then re-size R3** (e.g. a 150 mAh cell wants ≤150 mA → Rprog ≈ 6.7kΩ). |
| F-2 | **Minor** | Battery sense | R6/R7 = 1MΩ/1MΩ → `VBAT_SENSE` → RP2040 ADC | Divider ratio is correct (0.500, confirmed by SPICE DC sweep) and keeps VBAT_SENSE safely under the 3.3V ADC ceiling across the full Li-ion range (3.0–4.2V → 1.5–2.1V). However the divider's Thevenin resistance is 500kΩ — high compared to what an ADC sample cap settles quickly against. Transient SPICE shows a cold sample would be ~921 LSB off after one 2µs conversion window (see Test 2). This is a **software-fixable** issue (discard the first few ADC reads, or read repeatedly and average) rather than a hardware bug, but if you want it clean in hardware, drop to something like 200k/200k or add a small (~100nF) cap at the tap. Raspberry Pi Pico's own VSYS-sense divider uses 200k/100k for exactly this reason. |
| F-3 | **Minor** | Power path | Q1 (DMG3415U PMOS) + D17 (B5819W Schottky) near VBUS/BAT+/EN_LDO | This looks like the standard VBUS-present power-mux / LDO-enable pattern, but I could not fully trace gate/drain/source connectivity from the raw schematic text (no netlist tool available in this sandbox — KiCad itself isn't installed here). **Worth a visual double-check in KiCad** that Q1's body diode orientation and D17's polarity don't create a reverse-current path from BAT+ back into VBUS (or vice versa) when both are present. |
| F-4 | Info / already flagged by you | RM2 wireless module | U6 (RMC20452T), R8/R10/R11 nearby | Title block says "VERIFY before fab" and SW19 is literally labeled "BOOTSEL (VERIFY)". These pull-up/series resistors near U6 need cross-checking against the RM2 module's own datasheet (recommended RUN/BOOTSEL passthrough resistor values, UART levels) — outside what schematic-value inspection or SPICE can confirm. Flagging so it doesn't get lost. |
| F-5 | Pass | USB-C | R1 = R2 = 5.1kΩ on CC1/CC2 | Correct value per USB Type-C spec for a UFP (device) — tells the host "5V @ default current, no e-marked cable needed." No issue. |
| F-6 | Pass | RP2040 crystal | Y1 (12MHz) + C20/C21 (18pF) | Load cap CL ≈ 9pF (caps alone) + ~2–3pF PCB stray ≈ 11–12pF, matching the values used on the official Pico reference design. **Confirm Y1's datasheet CL rating** lands near this (most 12MHz SMD crystals used with RP2040 are rated 8–10pF, so this is in the right ballpark, possibly on the slightly-high side which just pulls frequency a hair low — not a functional problem). |
| F-7 | Pass | RP2040 decoupling | C10/C11 (1µF core), C12–C19 (100nF distributed), C9 + FB1 (ADC_AVDD filter) | Matches the Pico reference decoupling/filtering strategy pin-for-pin in intent. No SMPS inductor is needed here — FB1 is correctly a ferrite bead filtering ADC_AVDD from digital 3V3, not a switching-regulator inductor (I initially suspected it might be miswired as one; the net name `ADC_AVDD` right at FB1's pin rules that out). |
| F-8 | Pass | Charge-status LED | LED1 "CHG": VBUS → R4 (1kΩ) → LED → MCP73831 STAT (open-drain) | ~2.75 mA at VBUS=5V with a ~2.0V Vf LED — dim-but-visible, safe, well under the STAT pin's sink rating. |
| F-9 | Needs your input | 3.3V rail headroom | U3 AP2112K-3.3, C4/C7 = 10µF | Decoupling (10µF in/out) exceeds the datasheet minimum (1µF) — good for stability, no concern there. Dropout is ~250mV typical, so the LDO needs ≥~3.55V in to hold a clean 3.3V out. A Li-ion cell sagging toward its ~3.0V empty point under load (e.g. RM2 TX burst) would be inside dropout — worth checking your cell's protection-circuit cutoff voltage is comfortably above 3.55V under worst-case load, or accept a bit of rail sag near empty (RP2040's own spec tolerates down to ~2.97V, so there's some margin even so). |

## Simulation output (ahkab)

```
TEST 1: VBAT_SENSE divider (R6=R7=1M) -- DC operating point sweep
  VBAT=3.00V -> VBAT_SENSE=1.5000V  (ratio=0.500, headroom OK)
  VBAT=3.30V -> VBAT_SENSE=1.6500V  (ratio=0.500, headroom OK)
  VBAT=3.70V -> VBAT_SENSE=1.8500V  (ratio=0.500, headroom OK)
  VBAT=4.00V -> VBAT_SENSE=2.0000V  (ratio=0.500, headroom OK)
  VBAT=4.20V -> VBAT_SENSE=2.1000V  (ratio=0.500, headroom OK)

TEST 2: VBAT_SENSE settling into RP2040 ADC sample cap (Rth=500k, Cs~5pF)
  RC time constant tau = 2.50 us
  t=2.00us  V=0.9078V  (55.0% settled)
  t=7.50us  V=1.5678V  (95.0% settled)
  t=12.50us V=1.6389V  (99.3% settled)
  Cold-sample error after one 2us conversion window: 742mV = 921 LSB
```

Full script: `simulation_results.py` (run with `pip install ahkab scipy` then `python3 simulation_results.py`).

## What to do next

1. Confirm the battery's mAh/C-rating and resize R3 accordingly (F-1) — this is the one item I'd actually block fab on.
2. Visually re-check Q1/D17 power-path polarity in KiCad's schematic editor (F-3) — five minutes, cheap insurance.
3. Close out your own "VERIFY before fab" and "BOOTSEL (VERIFY)" notes against the RM2 module datasheet (F-4) — unrelated to anything I checked here.
4. Everything else (F-2, F-5–F-9) is either a pass or a minor/optional tweak.
