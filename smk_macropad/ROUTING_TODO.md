# Routing worklist — 7 unconnected items

**Status:** 3 defects, 7 unconnected items, all confirmed by KiCad DRC (zone refill +
schematic parity enabled) on 2026-08-14. Each is independently fatal.
**Verification target:** DRC → Unconnected Items must reach **0**.

> **Read this first.** Every one of these gaps looks like a short straight-line
> patch and **none of them is**. I checked each proposed straight segment against
> the real pad and track geometry; all three cross foreign copper. Use the
> interactive router (`X`) so KiCad enforces clearance while you draw.

---

## 1. `+3V3` — 4 links (the big one)

`+3V3` is in **5 islands**. Island 1 contains **U3.5, the LDO output** — so this
isn't only VREG_VIN being unfed, it's most of the +3V3 distribution never reaching
the regulator.

| Island | Members |
|---|---|
| 0 | C7.1, C14.1, C15.1, C16.1, C17.1, C18.1, C19.1, FB1.1, R8.2, **U1.33, U1.42, U1.48** |
| 1 | C4.1, **U1.10, U1.22, U3.5 ← LDO OUT**, U6.14, U6.16 |
| 2 | C22.1, **U1.1** |
| 3 | C10.1, **U1.44 ← VREG_VIN** |
| 4 | **U1.49**, U5.8 |

U1's top pad row (all at y = 137.850, 0.4 mm pitch):

| x | 235.200 | 235.600 | 236.000 | 236.400 | 236.800 | 237.200 | 237.600 | 238.000 |
|---|---|---|---|---|---|---|---|---|
| pad | 50 | **49** | **48** | 47 | 46 | 45 | **44** | 43 |
| net | DVDD | **+3V3** | **+3V3** | USB_DP | USB_DM | DVDD | **+3V3** | ADC_AVDD |

**Do:**

- **49 → 48** is the one safe direct link: adjacent pads, 0.4 mm, same net.
- **44 → 48/49** must go **around**. A straight run crosses pins **47 (USB_DP),
  46 (USB_DM) and 45 (DVDD)** — four nets shorted. Pad 44 already escapes north to
  (237.600, 137.305); continue west *above* the pad row, then drop onto 48/49.
- **U1.1 (231.750, 138.900) → U1.10 (231.750, 142.500)** — both on the west pad
  column. A straight vertical run crosses **pins 2–9** (ROW0–3 / COL0–3). Escape
  west out of the column, run vertically clear of it, come back in.
- Tie the result into island 1 so everything reaches **U3.5**.

Other +3V3 pads for reference: U1.22 (235.600, 145.150), U1.33 (239.050, 142.500),
U1.42 (239.050, 138.900).

---

## 2. `GND` — U5.4 (QSPI flash ground)

The flash's ground pad is isolated from the GND pour. The RP2040 boots from this
part, so without a return it never runs.

- **U5.4 @ (231.925, 134.750)**, F.Cu.
- U5 is USON-8, 0.5 mm pitch. Its west column runs
  pad1 (133.250) / pad2 (133.750) / pad3 (134.250) / **pad4 (134.750)** — pad 4 is
  the **bottom** of that column, so **south and west are clear**.
- Nearest existing GND via is (234.225, 139.400), 5.19 mm away — don't chase it.
  Escape south-west a short distance and drop a via to the B.Cu pour.

---

## 3. `USB_DM` / `USB_DP` — both data lines broken

### USB_DM — J1 pad B7

- **J1.B7 @ (245.900, 126.245)** is alone; the rest of USB_DM
  (J1.A7, U1.46, U4.1, U4.6) is one island.
- The existing track ends at **A7 @ (244.900, 126.245)** — also USB_DM, 1.0 mm away.
  **But A6 @ (245.400, 126.245) is USB_DP and sits directly between them.** A
  straight run shorts D+ to D−.
- J1's pads are a single row at y = 126.245 on 0.5 mm pitch. Escape B7
  **perpendicular to the row (south, +y — away from the connector body)**, then run
  west and rejoin.

### USB_DP — U4 pad 3

- **U4.3 @ (236.750, 132.000)** and **U4.4 @ (236.750, 134.600)** are both USB_DP
  (signal passes through the USBLC6), 2.6 mm apart, same x.
- A straight vertical link between them is **not** clear: a **VBUS track crosses at
  y ≈ 132.88, x 236.18 → 237.28**. Route around it.
- U4 (SOT-23-6) neighbours: pad 2 GND (237.700, 132.000), pad 5 VBUS
  (237.700, 134.600), pad 1 USB_DM (238.650, 132.000), pad 6 USB_DM (238.650, 134.600).
  West of x = 236.75 is the clearer side.

---

## Verify when done

1. Inspect → Design Rules Checker, with **Refill all zones** and **Test for parity**
   both ticked.
2. **Unconnected Items → 0.** That is the pass condition.
3. Violations should stay at the current baseline — 16 courtyard overlaps (the
   intentional switch/diode-under-key arrangement) and silkscreen cosmetics. Any
   *new* clearance or shorting violation means a link went through something.

Already fixed and verified this pass: **LED2 polarity** (rotated 180° + pad nets
swapped; `net_conflict` 58 → 56).

Known-benign warnings, not worth chasing: 83 `footprint_symbol_field_mismatch`
(BOM metadata on symbols only), 32 of the `net_conflict`s (the matrix `N_R{r}C{c}`
nets vs the schematic's auto-named locals), 5 more (RM2's GND pads 4/7/11/15/21,
which the symbol doesn't individually expose), 4 `extra_footprint` (H1–H4 mounting
holes, PCB-only by design).
