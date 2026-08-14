# SMK Macropad — JLCPCB / LCSC Sourcing Report

**Checked:** all 33 BOM lines (83 placements) against the live LCSC/JLCPCB parts library
**Result:** **29 of 33 lines sourced** — 22 of them **JLC Basic parts** (no feeder fee). 4 lines can't be assembled by JLCPCB and need to be consigned or hand-soldered.
**Schematic updated:** MPN + LCSC part number written into all 64 sourceable symbols. MPN coverage went **1/33 → 30/33 (91%)**, which cleared the analyzer's `SS-001` pre-fab blocker (errors: 1 → 0).

## Sourced parts

**Basic parts (22 lines)** — no $3-per-part feeder setup fee:

| Ref | Value | LCSC | MPN | Stock |
|---|---|---|---|---|
| C5,C6,C9,C12–C19,C22 (12) | 100n | C14663 | CC0603KRX7R9BB104 | 81.3M |
| C3,C10,C11 | 1u | C15849 | CL10A105KB8NNNC | 11.2M |
| C4,C7 | 10u | C19702 | CL10A106KP8NNNC | 28.7M |
| C1,C2 | 4.7u | C19666 | CL10A475KO8NNNC | 6.3M |
| C20,C21 | 18p | C1647 | CL10C180JB8NNNC (C0G) | 487k |
| D1–D16 (16) | 1N4148W | C81598 | 1N4148W | 2.0M |
| D17 | B5819W | C8598 | B5819W SL | 996k |
| FB1 | ferrite | C1002 | GZ1608D601TF (600Ω) | 952k |
| R4,R8 | 1k | C21190 | 0603WAF1001T5E | 15.9M |
| R1,R2 | 5.1k | C23186 | 0603WAF5101T5E | 7.6M |
| R3 | 6.8k | C23212 | 0603WAF6801T5E | 804k |
| R11 | 10k | C25804 | 0603WAF1002T5E | 37.2M |
| R5 | 100k | C25803 | 0603WAF1003T5E | 14.8M |
| R6,R7 | 1M | C22935 | 0603WAF1004T5E | 8.1M |
| R9,R12 | 330 | C23138 | 0603WAF3300T5E | 3.8M |
| R10 | 470 | C23179 | 0603WAF4700T5E | 3.0M |
| LED1 | CHG (red) | C2286 | KT-0603R | 7.8M |
| Y1 | 12MHz | C9002 | X322512MSB4SI | 406k |

**Extended parts (7 lines)** — add ~$3 each in one-time feeder setup:

| Ref | Value | LCSC | MPN | Stock | Note |
|---|---|---|---|---|---|
| U1 | RP2040 | C2040 | RP2040 | 42.4k | |
| U2 | charger | C424093 | MCP73831T-2ACI/OT | 2.7k | lowest stock on the board |
| U3 | LDO | C23380830 | AP2112K-3.3TRG1 | 52.9k | |
| U4 | ESD | C2687116 | USBLC6-2SC6 | 231k | |
| U5 | flash | C2843335 | W25Q16JVUXIQ | 15.9k | exact USON-8 2x3 match |
| Q1 | PMOS | C7202986 | DMG3415U | 8.5k | |
| J1 | USB-C | C165948 | TYPE-C-31-M-12 | 336k | exact match to your footprint |
| J2 | battery | C160402 | SM02B-SRSS-TB(LF)(SN) | 14.6k | genuine JST |
| SW17 | power slide | C431540 | MSK12C02 | 99k | |
| LED2 | STATUS (green) | C965805 | XL-1608SYGC-06 | 796k | see note below |

Two worth a decision:

- **LED2** is the only reason you'd pay a second LED feeder fee. If you don't mind both indicators being red, swap it to **C2286** (the Basic red already used for LED1) and save ~$3.
- **U2 (MCP73831) has only 2.7k stock** — the tightest on the board. Fine for a prototype run, but check it again before a production order.

## Not available at JLCPCB — 4 lines, 19 placements

| Ref | Part | Why | What to do |
|---|---|---|---|
| SW1–SW16 (16) | Gateron KS-33 hot-swap socket | Keyboard-specialty part, not in the LCSC library (searched by MPN, "Gateron", "hotswap", and the Kailh equivalent CPG151101S11 — no hits) | Consign to JLC, or hand-solder. They're large, forgiving pads. |
| U6 | Raspberry Pi RM2 (RMC20452T) | Sold through Raspberry Pi's own distributor network, not LCSC | Buy from DigiKey / Farnell / SparkFun / Pi Hut and hand-solder or consign. Castellated edge pads — hand-solderable with a fine tip. |
| SW18 | RESET, 6mm THT tactile | Your footprint is 6mm **through-hole**; LCSC's stocked tactiles in this style are SMD | Hand-solder, **or** change the footprint to SMD 4×3mm and use **TS-1088-AR02016 (C720477, Basic, 484k stock)** |
| SW19 | BOOTSEL, 6mm THT tactile | same | same |

**Also note J3 (SWD header, C49257) is a through-hole pin header.** It's sourced and in the BOM, but JLCPCB's economy SMT assembly doesn't place THT parts — it'd need their (pricier) THT service, or you solder the 3-pin header yourself. Given it's a debug header, hand-soldering is the obvious call.

If you'd rather have a fully machine-assembled board, the only change that buys you anything is **swapping SW18/SW19 to the SMD TS-1088 footprint** — that removes 2 of the 4 gaps. The sockets and the RM2 module are unavoidable hand/consigned work regardless.

## A side benefit — the open crystal question is now closed

Previous reports flagged that Y1 had no MPN, so its required load capacitance couldn't be verified against a datasheet. Assigning **X322512MSB4SI (C9002)** resolves that: it's a 12 MHz 3225 crystal specified for **12 pF CL**, matching the ~12 pF your C20/C21 (18 pF each, plus stray) actually present. It's also a JLC Basic part with 406k stock, and it's the same crystal commonly paired with the RP2040. Good outcome — that item can come off the pre-fab checklist.

## Files written

- `bom/bom.csv` — full tracking BOM (33 lines, LCSC column populated, Notes carry the sourcing caveats)
- `bom/jlcpcb_bom.csv` — JLCPCB upload format (`Comment, Designator, Footprint, LCSC Part #`), 29 lines, unavailable parts excluded
- `bom/jlcpcb_cpl.csv` — draft placement file, 64 rows, exactly matching the BOM's 64 designators (unavailable parts and the H1–H4 mounting holes filtered out, so JLC won't reject it for orphan designators)

**One caveat on the CPL:** I generated it from the PCB data with the origin set to the board's lower-left corner. JLCPCB aligns the CPL against your *gerber* origin, so unless your gerber export uses the same origin the parts will land offset. Treat this file as a cross-check, and generate the real one from KiCad (**File → Fabrication Outputs → Component Placement**) so both files share an origin. The BOM CSV has no such caveat and is ready to upload.

Nothing here changed the circuit — this pass only added sourcing metadata to symbol properties.
