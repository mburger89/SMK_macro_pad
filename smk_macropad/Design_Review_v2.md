# SMK Macropad — Design Review v2 (kicad-happy)

**Schematic:** smk_macropad.kicad_sch — **1 critical bug fixed** this pass
**Tools used:** `kicad-happy:kicad` (analyze_schematic, analyze_pcb --full, cross_analysis), `kicad-happy:emc`, manufacturer datasheet (Raspberry Pi RM2)
**Not available:** `kicad-happy:spice` requires an ngspice/LTspice/Xyce binary; the sandbox has no root and apt/conda mirrors are network-blocked, so none could be installed. Numbers below for the battery-sense divider come from the ahkab run in the previous report — now cross-checked against the analyzer's real netlist rather than my manual reading, so they're on firmer ground than before.

## Fixed this pass

**RP2040's core-regulator input (VREG_VIN, pin 44) was electrically floating.** The schematic had two different global-label texts — `VREG_VIN` at the pin and `VSYS` on the actual supply rail — that look adjacent on the page but KiCad treats as two unconnected nets. Net extraction confirmed pin 44 had *only* a decoupling cap (C10) on it, no path to any supply. RP2040 uses this pin to power its internal 1.1V core regulator (which in turn generates DVDD) — without it, the chip does not boot at all. This is a "board is dead on arrival" class bug, more severe than anything I found in the first pass, and it was invisible to a component-value read of the schematic (which is all I could do before kicad-happy was installed) — it only shows up from actual net-connectivity extraction.

**Fix:** renamed both `VREG_VIN` global labels to `VSYS`, matching how Raspberry Pi's own Pico schematic wires this pin. Re-ran the schematic analyzer afterward — pin 44 now correctly shows up on the VSYS net alongside Q1/D17/SW17/U3.VIN, and the "VSYS has no declared source"-adjacent warning for VREG_VIN is gone. No new findings introduced.

## Re-examined from the first report — all confirmed correct (reversed my own earlier guesses)

The first pass, done without a netlist tool, got some of this right by luck and one thing (Q1/D17 power path) I explicitly flagged as unverified. With real net extraction this time, all of the following check out:

- **Q1 (PMOS) / D17 (Schottky) battery-vs-USB power mux**: Q1 gate=VBUS, source=BAT+, drain=VSYS; D17 anode=VBUS, cathode=VSYS. This is the standard Adafruit/SparkFun LiPo power-mux pattern — when VBUS is present the PMOS turns off (gate above source) and D17 alone feeds VSYS from USB; when VBUS is absent the PMOS turns on and feeds VSYS from the battery. Correct.
- **EN_LDO / R5 / SW17**: SW17 is the physical power slide switch, wired A=VSYS, C=EN_LDO, B=GND — it directly selects the LDO enable pin high or low. R5 (100k) is a pull-down to GND for a defined off-state. This is a manual hardware power switch, not a digital pull-up circuit — the analyzer's PU-001 "missing pull-up" warning on this net is a false positive (it doesn't recognize a mechanical SPDT-switch-driven enable as a valid source). Correct as-is.
- **STAT / LED1 (CHG indicator)**: MCP73831's open-drain STAT pin sinks an LED (via R4, from VBUS) with no MCU pin reading it — same PU-001 false positive as above, no bug.
- **BOOTSEL / QSPI_SS / R9 / SW19**: exactly the standard RP2040 boot-select circuit — SW19 pulls QSPI_SS low through a 330Ω series resistor to force USB-bootloader mode. The analyzer's PR-002 "SPI CS missing pull-up" is a generic SPI-bus rule that doesn't know about this RP2040-specific pattern — false positive, no bug.
- **RM2 wireless module gSPI wiring (R9/R10/R11) — the item your own title block flagged "VERIFY before fab"**: I pulled Raspberry Pi's official RM2 datasheet (`rm2-datasheet.pdf`, Table 1/Table 2) and it matches your schematic exactly: DATA_IN direct to GPIO24, DATA_OUT via a **470Ω** resistor to the same GPIO24 (R10 = 470Ω ✓), nIRQ via a **10kΩ** resistor to the same GPIO24 (R11 = 10kΩ ✓). This is Raspberry Pi's documented "3 signals share one GPIO" gSPI trick, not a wiring mistake. Every other U6 pin (SCLK, CS, WL_ON/BT_ON tied together, VDDIO, VIN) also matches the datasheet's default pinout. **You can close out the "VERIFY before fab" note on the wireless module — it's correct.**

## Fixed after you confirmed the cell (~150mAh)

**R3 changed from 2.0kΩ (500mA, the chip's absolute max) to 6.8kΩ (147mA, ≈1C for a 150mAh cell).** `Iset(mA) = 1000/Rprog(kΩ)`. Updated in the schematic, the PCB footprint value, and `generate_macropad.py` (so a future regeneration doesn't silently revert it). Re-ran the schematic analyzer afterward — clean, no new findings.

## Battery-sense divider (still valid from the SPICE run, now confirmed against the real netlist)

R6 (BAT+→tap) and R7 (tap→GND), both 1MΩ, feeding RP2040 GPIO26/ADC0 — confirmed by net extraction (not just component values this time). Ratio 0.500 across the full Li-ion range (3.0–4.2V → 1.5–2.1V, safely under the 3.3V ADC ceiling). The transient settling concern from the first report stands: 500kΩ Thevenin impedance into the ADC sample cap settles slowly (~2.5µs time constant), so a cold single-shot read can be off by a large margin — a firmware-side fix (discard first few reads) is the standard mitigation; optionally drop to 200k/200k in hardware if you want it clean without firmware workarounds.

## PCB and EMC findings (layout-level — out of SPICE scope, not auto-fixed)

Running the full kicad-happy suite also covers the PCB and EMC, which the first pass (schematic-only) couldn't see at all. Headline items, for awareness — these need visual judgment in KiCad's PCB editor, so I didn't attempt blind file edits:

- **Diode/switch courtyard overlaps (16x, D1–D16 vs SW1–SW16)**: consistent ~10.5mm² overlap on every single key — looks like your intentional dense per-switch-diode layout style rather than a mistake, but worth one visual confirmation that it's courtyard-only (no actual copper/pad collision). The project's `DRC.rpt` on disk is stale (dated before your last PCB edit) and separately shows 143 "missing connection" items from that older, not-yet-fully-routed state — the *current* file routes clean (0 unrouted nets, confirmed by the analyzer's live PCB stats).
- **EMC**: the bulk of the 91 EMC findings trace back to one structural cause — your 4-layer stackup has adjacent signal layers (F.Cu next to In1.Cu, In2.Cu next to B.Cu) with no dedicated ground plane between them, which is what's driving most of the "reference plane gap" and "missing stitching via" findings on clock/SPI nets. That's a stackup decision, not a wiring bug — worth a look if EMC compliance matters for this build, otherwise typical for a hobby 4-layer board.
- Missing fiducials, no test points, a couple of silkscreen-over-copper spots — routine DFM polish items for whenever you're prepping the JLCPCB/PCBWay order, not functional blockers.

Happy to dig into any of these in more depth if useful — just say which one.
