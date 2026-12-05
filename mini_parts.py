#!/usr/bin/env python3
"""Single source of truth for every part on the mini macropad.

Stdlib only. `PARTS` maps each reference to a `Part`; the generators, the
schematic builder and the JLC BOM/CPL export all read from here.

LCSC numbers, Basic/Extended status and stock were checked against the
jlcsearch / wmsc.lcsc.com APIs on VERIFIED. Stock moves daily; re-check before
ordering. DNP parts keep their MPN but carry lcsc="" so they never reach the
JLC BOM.
"""
from collections import namedtuple

Part = namedtuple("Part", "value lib_fp mpn manufacturer lcsc dnp note")

VERIFIED = "2026-11-28"

DNP_REFS = {"U6"} | {f"SW{i}" for i in range(1, 17)}
BOARD_ONLY = {"H1", "H2", "H3", "H4"}

_RC = "kbd:RC_0603"
_D = "kbd:D_SOD-123_Back"
_SW = "kbd:SW_Gateron_KS33_HS"

PARTS = {}


def _add(refs, value, lib_fp, mpn, mfr, lcsc, dnp=False, note=""):
    for r in refs:
        PARTS[r] = Part(value, lib_fp, mpn, mfr, lcsc, dnp, note)


# ---- capacitors
_add(["C1", "C2"], "4.7u", _RC, "CL10A475KO8NNNC", "Samsung", "C19666",
     note="Basic, 16V X5R. LCSC own stock 0; check JLC library stock")
_add(["C3", "C10", "C11"], "1u", _RC, "CL10A105KB8NNNC", "Samsung", "C15849",
     note="Basic, 50V X5R")
_add(["C4", "C7"], "10u", _RC, "CL10A106KP8NNNC", "Samsung", "C19702",
     note="Basic, 10V X5R, 2.8M stock. Both sit on +3V3, so 10V is ample; "
          "C96446 (25V) showed 0 LCSC stock on 2026-11-28")
_add(["C5", "C6", "C9", "C12", "C13", "C14", "C15", "C16", "C17", "C18",
      "C19", "C22", "C23"], "100n", _RC, "CC0603KRX7R9BB104", "Yageo",
     "C14663", note="Basic, 50V X7R. LCSC stock ~4k; check JLC library stock"
     " (C23 = RM2 local decoupling)")
_add(["C20", "C21"], "15p", _RC, "CL10C150JB8NNNC", "Samsung", "C1644",
     note="Basic, 50V C0G +/-5%, 93k stock. Pico-style load caps for a "
          "9-10 pF crystal")
_add(["C24"], "10u", _RC, "CL10A106KP8NNNC", "Samsung", "C19702",
     note="Basic, 10V X5R, 2.8M stock. RM2 bulk cap on +3V3 (>=10V rating "
          "met exactly); C96446 25V is the alt but had 0 stock")

# ---- diodes, LEDs
_add([f"D{i}" for i in range(1, 17)], "1N4148W", _D, "1N4148W",
     "ST(Semtech)", "C81598", note="Basic, SOD-123 standard land; B-side CPL "
     "rotation must be checked")
_add(["D17"], "B5819W", _D, "B5819W SL", "JSCJ", "C8598",
     note="Basic, 1A 40V Schottky SOD-123")
_add(["LED1"], "CHG", "kbd:LED_0603", "KT-0603R", "Hubei KENTO", "C2286",
     note="Basic, red. Check cathode marking vs footprint for CPL rotation")
_add(["LED2"], "STATUS", "kbd:LED_0603", "19-217/G7C-AN1P2/6T", "Everlight",
     "C2986030",
     note="Extended, 0603, Vf 2.0V typ @ 25mA (yellow-green 569 nm; true "
          "green is Vf 2.6-3.3V, too high for 330R at 3.3V). Alt C965805 "
          "XL-1608SYGC-06 (Vf 2.2V). Check cathode marking vs footprint")

# ---- ferrite
_add(["FB1"], "BLM18PG121SN1D", _RC, "BLM18PG121SN1D", "muRata", "C14709",
     note="Basic, 120R@100MHz 2A; ADC_AVDD filter")

# ---- connectors
_add(["J1"], "TYPE-C-31-M-12", "kbd:USB_C_Receptacle_HRO_TYPE-C-31-M-12",
     "TYPE-C-31-M-12", "Korean Hroparts", "C165948", note="Extended, SMD")
_add(["J2"], "JST-SH-2 SM02B", "kbd:JST_SH_SM02B_2pin_Back",
     "SM02B-SRSS-TB(LF)(SN)", "JST", "C160402", note="Extended, SMD "
     "side-entry 1.0 mm")
_add(["J3"], "SWD_DEBUG", "kbd:SWD_HEADER_1x03", "PZ254V-21-03-A60-1900",
     "XFCN", "C46971109",
     note="Extended, THT 1x3 2.54 mm male header (C5156075 is 1x30, not "
          "used). UNVERIFIED: manufacturer, pin length (listing says 10 mm "
          "overall) and datasheet. Exact PZ254V-11-03P is C492402 but had "
          "0 stock. THT on back side: JLC manual-solder fee or hand-solder")

# ---- transistor
_add(["Q1"], "AO3401A", "kbd:SOT-23", "AO3401A", "AOS", "C15127",
     note="Basic, P-FET, 291k stock. Pins 1 G, 2 S, 3 D")

# ---- resistors
_add(["R1", "R2"], "5.1k", _RC, "0603WAF5101T5E", "UNI-ROYAL", "C23186",
     note="Basic 1%")
_add(["R3"], "6.8k", _RC, "0603WAF6801T5E", "UNI-ROYAL", "C23212",
     note="Basic 1%. PROG; 6.8k (~150 mA for a 150 mAh cell) is intentional")
_add(["R4", "R8", "R16"], "1k", _RC, "0603WAF1001T5E", "UNI-ROYAL",
     "C21190", note="Basic 1% (R16 = XOUT series)")
_add(["R5", "R13"], "100k", _RC, "0603WAF1003T5E", "UNI-ROYAL", "C25803",
     note="Basic 1% (R13 = Q1 gate pulldown VBUS-GND)")
_add(["R6", "R7"], "1M", _RC, "0603WAF1004T5E", "UNI-ROYAL", "C22935",
     note="Basic 1%")
_add(["R9", "R12"], "330", _RC, "0603WAF3300T5E", "UNI-ROYAL", "C23138",
     note="Basic 1%; LCSC stock was 0 earlier, verify JLC stock")
_add(["R10"], "470", _RC, "0603WAF4700T5E", "UNI-ROYAL", "C23179",
     note="Basic 1%")
_add(["R11"], "10k", _RC, "0603WAF1002T5E", "UNI-ROYAL", "C25804",
     note="Basic 1%; LCSC stock was 0 earlier, verify JLC stock")
_add(["R14", "R15"], "27", _RC, "FRC0603F27R0TS", "Viking", "C2907021",
     note="Extended 1%, 139k stock (USB series). No Basic 27R exists; "
          "0603WAF270JT5E C25190 is Extended and only 5%")

# ---- switches
_add(["SW17"], "PWR MSK-12C02", "kbd:SW_Slide_MSK12C02", "MSK12C02",
     "SHOU HAN", "C431540", note="Extended, SMD slide switch")
_add(["SW18"], "RESET", "kbd:SW_PUSH_6mm_THT", "TS665CJ", "SHOU HAN",
     "C393938", note="Extended, THT on back: manual-solder fee or hand-solder")
_add(["SW19"], "BOOTSEL", "kbd:SW_PUSH_6mm_THT", "TS665CJ", "SHOU HAN",
     "C393938", note="Extended, THT on back: manual-solder fee or hand-solder")
_add([f"SW{i}" for i in range(1, 17)], "KS-2P02B01-02", _SW,
     "KS-2P02B01-02", "Gateron", "", dnp=True,
     note="DNP: hand-soldered KS-33 socket, not on LCSC")

# ---- ICs
_add(["U1"], "RP2040", "kbd:RP2040_QFN56", "RP2040", "Raspberry Pi", "C2040",
     note="Extended, LQFN-56 7x7")
_add(["U2"], "MCP73831-2ACI/OT", "kbd:SOT-23-5", "MCP73831T-2ACI/OT",
     "Microchip", "C424093", note="Extended. 2ACI = 4.2V; not C14879 (2ATI)")
_add(["U3"], "AP2112K-3.3", "kbd:SOT-23-5", "AP2112K-3.3TRG1", "Diodes Inc",
     "C51118", note="Extended")
_add(["U4"], "USBLC6-2SC6", "kbd:SOT-23-6", "USBLC6-2SC6", "ST", "C7519",
     note="Extended")
_add(["U5"], "GD25Q16EEIGR", "kbd:FLASH_USON8", "GD25Q16EEIGR", "GigaDevice",
     "C2986331",
     note="Extended, USON-8 2x3, 3.7k stock. Substitute for out-of-stock "
          "W25Q16JVUXIQ (C2843335). MUST check its land against fp_flash8 "
          "(pad pitch/size, exposed pad) before ordering")
_add(["U6"], "RMC20452T", "kbd:RM2_RADIO_MODULE_2", "RMC20452T",
     "Raspberry Pi", "", dnp=True,
     note="DNP: hand-soldered RM2 module, not on LCSC")

# ---- crystal
_add(["Y1"], "12MHz", "kbd:XTAL_3225", "TXM12M0004322CBCDO00T", "YJX",
     "C362368",
     note="Extended, 3225 4-pad, 12 MHz, CL 9 pF, ESR 60 ohm, +/-10 ppm, 31k "
          "stock. Closest in-stock match to ABM8-272-T3. Pinout VERIFIED "
          "2026-11-28 from the datasheet bottom-view drawing: pads 1/3 = "
          "crystal, 2/4 = not connected to the blank (GND); numbering matches "
          "KiCad Crystal_SMD_3225-4Pin. ABM8G C596904 is ESR 120R, worse")

# ---- board-only
_add(sorted(BOARD_ONLY), "M2", "kbd:MountingHole_M2", "", "", "",
     note="Mounting hole, no part; board-only, excluded from BOM/CPL")


def fields(ref):
    p = PARTS[ref]
    return {"MPN": p.mpn, "Manufacturer": p.manufacturer, "LCSC": p.lcsc}
