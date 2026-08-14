# SMK Macropad — SPICE Verification (v3, real ngspice)

**Simulator:** ngspice 42, built from source in the sandbox — no longer a stand-in
**Runner:** `kicad-happy:spice` → `simulate_subcircuits.py --analysis-dir analysis/`
**Result:** 10 subcircuits simulated in 0.064 s — **9 pass, 1 warn, 0 fail, 0 skip**
**Design changes needed from SPICE:** none. One earlier finding of mine is **retracted** (details below).

## Getting a real simulator running

The previous two passes couldn't run `kicad-happy:spice` because no SPICE binary was available and the usual install paths were blocked (no root for apt, conda/sourceforge/codeload all blocked by the sandbox's network allowlist). This time I found `archive.ubuntu.com` reachable and worked from there. Prebuilt arm64 ngspice packages there target glibc ≥ 2.38 and this box is on 2.35, so a binary drop-in wasn't possible — I built from source instead, which first meant bootstrapping the whole autotools chain (none of it was installed):

m4 1.4.19 → bison 3.8.2 → flex 2.6.4 → autoconf 2.71 → automake 1.16.5 → libtool 2.4.7 → **ngspice 42**

Sanity-checked before trusting it: a 1 MΩ/1 MΩ divider off 3.7 V returned exactly 1.850000 V.

**On your Mac this is one command — `brew install ngspice`** — and `kicad-happy:spice` will pick it up automatically. The build above was only needed inside my sandbox.

## Results

| Subcircuit | Status | Expected | Simulated | Error |
|---|---|---|---|---|
| Voltage divider R6/R7 (VBAT_SENSE) | **pass** | 1.65 V @ 3.3 V in | 1.65 V | 0.00 % |
| RC filter R8/C9 (RUN reset, 1k/100n) | **pass** | fc 1591.55 Hz | 1587.77 Hz | 0.24 % |
| Decoupling C4/C15/C16/C18/C19 (+3V3) | pass | — | 0.007 Ω @ 1 MHz | — |
| Decoupling C1 / C2 (charger in/out) | pass | — | 0.031 Ω @ 1 MHz | — |
| Decoupling C3/C10 (VSYS) | pass | — | 0.078 Ω @ 1 MHz | — |
| Decoupling C13/C12/C11 (DVDD core) | pass | — | 0.131 Ω @ 1 MHz | — |
| Decoupling C5 (VBAT_SENSE filter) | pass | — | 1.589 Ω @ 1 MHz | — |
| Inrush C4/C15/C16/C18/C19 | pass | 3.3 V, ~0.137 A | settles 3.3 V | 0.00 % |
| Crystal Y1 (12 MHz + C20/C21) | **warn** | — | — | tool bug, see below |

The RUN reset RC (R8/C9) gives a ~100 µs release delay, and every power rail's decoupling impedance is in the milliohm range at 1 MHz except C5 — which is a signal filter on the ADC node, not a power rail, so its 1.6 Ω is expected and the analyzer simply binned it under "decoupling."

## The one WARN is a bug in the tool, not your board

`kicad-happy:spice` reported "Series resonance 0.000 MHz deviates 100.0% from nominal" on Y1. That's a defect in its generated testbench, confirmed from the ngspice log:

```
Error: argument out of range for divide
Error: Can't evaluate "v(xtal1) / i(vac)"
```

The generated netlist drives the crystal with `IAC ... AC 0` — an AC source of amplitude zero — then divides by that current to get impedance. Zero current, divide-by-zero, no result, and the missing measurement gets reported as "0.000 MHz" and scored as a 100 % deviation.

I rewrote the testbench to drive AC current and measure voltage. Swept properly (the motional arm's Q is ~2×10⁷, so its resonance is only ~0.5 Hz wide and needs a very narrow sweep to see at all), it behaves exactly as it should:

- series resonance **12.0001648 MHz**, |Z|min = **30.00 Ω** = Rm
- matches the closed-form `1/(2π√(LmCm))` to 7 decimal places

So the crystal circuit passes. Load caps C20/C21 (18 pF each) are present and give CL ≈ 12 pF including stray, matching the Pico reference design. The genuine open item on Y1 is unchanged from before and isn't something SPICE can settle: **Y1 has no MPN in the BOM**, so there's no datasheet to confirm its specified CL is ~12 pF. Worth pinning down before ordering.

## Retraction — my earlier ADC warning was wrong

In both previous reports I flagged the battery-sense divider as having a settling problem, claiming a cold ADC sample would be off by ~742 mV (~921 LSB), and recommended discarding the first few ADC reads. **That was wrong on two counts, and real SPICE caught it:**

1. **I missed C5.** There is already a 100 nF cap (C5) on the VBAT_SENSE node. My hand-built model only had the divider's 500 kΩ Thevenin resistance feeding the ADC's ~5 pF sample cap. C5 was in the schematic the whole time — I simply didn't have net-level extraction in pass 1, and in pass 2 I carried the number forward without re-deriving it. That's on me.
2. **I modeled the wrong event.** What I actually simulated was a power-on transient charging from 0 V, then described it as a per-sample error. Sampling and power-on are different events on different timescales.

Simulated as-built, with C5 in place: the ADC reads **1.850000 V** with an error of ~1×10⁻¹⁵ V — under a thousandth of an LSB. There is no per-sample settling problem, and my advice to throw away the first few reads would not have helped anything.

The real (much smaller) caveat is the **power-on** settling, which is the opposite timescale from what I described — 500 kΩ × 100 nF = 50 ms, so ~250 ms to settle:

| after power-on | V(VBAT_SENSE) | vs 1.850 V final |
|---|---|---|
| 10 ms | 0.335 V | −82 % |
| 50 ms | 1.169 V | −37 % |
| 150 ms | 1.758 V | −5.0 % |
| 250 ms | 1.838 V | −0.7 % |
| 400 ms | 1.849 V | −0.03 % |

**Actionable:** firmware should wait ~300–400 ms after boot before trusting the first battery reading. Discarding a few reads microseconds apart — my old advice — would not have fixed this, since the timescale is hundreds of milliseconds. I've added this note to the README next to the battery-sense pin row.

## Earlier fixes re-verified

Both edits from the previous pass are intact and now confirmed by simulation rather than inspection:

- **R3 = 6.8 kΩ** → 147 mA charge current (≈1C for your 150 mAh cell), down from 2.0 kΩ / 500 mA.
- **VREG_VIN merged into VSYS** — RP2040 pin 44 now sits on the VSYS net with Q1/D17/SW17/U3.VIN/C10. The R6/R7 divider simulating at exactly 1.65 V also independently confirms the sense chain is intact after those edits.

## Bottom line

SPICE found no design defects. The board's analog behaviour checks out: divider ratio exact, reset RC correct, decoupling impedance healthy, inrush bounded, crystal resonant where it should be. Net change from this pass is one README firmware note and one retracted warning — the design is in better shape than my previous two reports implied.

Still open, unchanged and not SPICE-answerable: Y1 needs an MPN so its CL spec can be verified, and the BOM overall is at 1/33 MPN coverage, which the analyzer flags as a pre-fab blocker for ordering.
