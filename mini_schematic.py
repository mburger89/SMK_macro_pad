#!/usr/bin/env python3
"""Schematic + symbol library for the mini macropad (fab rework, T6).

The mini owns its circuit. `build_schematic_mini()` is a copy of
`generate_macropad.build_schematic`'s body with the rework deltas applied,
reusing gm's drawing primitives. gm itself is never edited and none of its
module state is left changed: the two uuid counters the primitives advance
(`gm._ctr`, `gm._pwr_ctr`) are reset for a deterministic mini sheet and
restored afterwards, so the full-size output stays byte-identical.

Deltas vs the full-size circuit
  * Q1 AO3401A: S (pin 2) on VSYS, D (pin 3) on BAT+; R13 100k VBUS-GND.
  * VREG_VIN is gone: U1 pin 44 and C10 sit on +3V3.
  * Y1 is a 4-pin crystal (XTAL_GND24, pins 2/4 on GND); R16 1k sits between
    XOUT and XOUT_XTAL; C20 on XIN, C21 on XOUT_XTAL (15p).
  * R14/R15 27R in series with USB_DP/USB_DM: connector/ESD side keeps
    USB_DP/DM, U1 pins 46/47 go to USB_DP_MCU/USB_DM_MCU.
  * C23 100n + C24 10u local decoupling for the RM2.
  * Values and MPN/Manufacturer/LCSC fields come from mini_parts.PARTS;
    DNP_REFS get (dnp yes).
  * 16 global labels N_R{r}C{c}, 4 PWR_FLAGs, RP2040/RM2 pin types fixed.

Stdlib only, Python 3.9 compatible.
"""
import re

import generate_macropad as gm
import mini_parts as mp

# ---------------------------------------------------------------- unconnected
# KiCad names a pin that carries only a no-connect flag
# `unconnected-(REF-PINNAME-PadN)`, with "/" written as "{slash}".


def unconnected_net(ref, pin_name, pad):
    return "unconnected-({}-{}-Pad{})".format(
        ref, str(pin_name).replace("/", "{slash}"), pad)


_J1_NC = (("A8", "SBU1"), ("B8", "SBU2"))


def _nc_pad_nets():
    d = {}
    for num, label, netname in gm.RP2040_PINOUT:
        if netname is None:
            d[("U1", str(num))] = unconnected_net("U1", label, num)
    for pad, pname in _J1_NC:
        d[("J1", pad)] = unconnected_net("J1", pname, pad)
    d[("U3", "4")] = unconnected_net("U3", "NC", 4)
    return d


NC_PAD_NETS = _nc_pad_nets()
assert len(NC_PAD_NETS) == 19

# U1 pinout for the mini: pin 44 on +3V3, USB pins on the *_MCU nets.
_PIN_NET_OVERRIDE = {44: "+3V3", 46: "USB_DM_MCU", 47: "USB_DP_MCU"}
RP2040_PINOUT_MINI = [(n, l, _PIN_NET_OVERRIDE.get(n, net))
                      for (n, l, net) in gm.RP2040_PINOUT]

NETS_MINI = ([n for n in gm.NETS if n != "VREG_VIN"]
             + ["XOUT_XTAL", "USB_DP_MCU", "USB_DM_MCU"]
             + list(NC_PAD_NETS.values()))
assert len(set(NETS_MINI)) == len(NETS_MINI) and "VREG_VIN" not in NETS_MINI


def net_tables(nets=None):
    """(NETI, ROWN, COLN, KEYNET) consistent with `nets` (default NETS_MINI),
    mirroring how generate_macropad derives them from its own NETS."""
    nets = NETS_MINI if nets is None else nets
    neti = {n: i for i, n in enumerate(nets)}
    rown = {r: neti[f"ROW{r}"] for r in range(4)}
    coln = {c: neti[f"COL{c}"] for c in range(4)}
    keynet = {(r, c): neti[f"N_R{r}C{c}"] for (r, c) in gm.KEYS}
    return neti, rown, coln, keynet


# ---------------------------------------------------------------- lib symbols
_FONT = gm.FONT
_RM2_EXTRA_GND = ["4", "7", "11", "15", "21"]
_POWER_LIB = ("/Applications/KiCad/KiCad.app/Contents/SharedSupport/symbols/"
              "power.kicad_sym")

# RP2040 electrical types by pin NUMBER (the symbol draws everything bidir).
_RP_TYPES = {1: "power_in", 10: "power_in", 22: "power_in", 33: "power_in",
             42: "power_in", 49: "power_in",            # IOVDD
             48: "power_in",                            # USB_VDD
             23: "power_in", 50: "power_in",            # DVDD
             43: "power_in",                            # ADC_AVDD
             44: "power_in",                            # VREG_VIN
             45: "power_out",                           # VREG_VOUT
             19: "input"}                               # TESTEN
assert len(_RP_TYPES) == 13


def _top_block_span(text, header):
    """(start, end) of the top-level (4-space indented) symbol `header`."""
    i = text.index(header)
    m = re.compile(r'\n    \(symbol "').search(text, i + len(header))
    return i, (m.start() if m else len(text))


def _edit_block(text, header, fn):
    i, j = _top_block_span(text, header)
    return text[:i] + fn(text[i:j]) + text[j:]


def _retype_rp2040(block):
    pat = re.compile(
        r'(\(pin )(\w+)( line \(at [^)]*\) \(length [^)]*\)(?: hide)?\s*\n'
        r'\s*\(name "[^"]*" [^\n]*\n\s*\(number ")(\d+)(")')
    n = [0]

    def sub(m):
        num = int(m.group(4))
        if num not in _RP_TYPES:
            return m.group(0)
        n[0] += 1
        return m.group(1) + _RP_TYPES[num] + m.group(3) + m.group(4) + m.group(5)

    out = pat.sub(sub, block)
    assert n[0] == 13, "expected 13 RP2040 pin-type substitutions, got %d" % n[0]
    return out


def _add_rm2_gnd(block):
    anchor = ('      (pin power_in line (at 0 -8.89 90) (length 2.54)\n'
              '        (name "GND" ' + _FONT + ')\n'
              '        (number "1" ' + _FONT + ')\n'
              '      )\n')
    assert block.count(anchor) == 1
    add = "".join(
        f'      (pin power_in line (at 0 -8.89 90) (length 2.54) hide\n'
        f'        (name "GND" {_FONT})\n'
        f'        (number "{n}" {_FONT})\n'
        f'      )\n' for n in _RM2_EXTRA_GND)
    return block.replace(anchor, anchor + add)


def _xtal_gnd24():
    """4-pin crystal: 1 and 3 are the crystal, 2 and 4 the grounded case pads
    (both on the bottom edge so one GND port serves them)."""
    s = gm.lib_header("XTAL_GND24", "Y", "12MHz")
    s += '''      (symbol "XTAL_GND24_0_1"
        (rectangle (start -0.508 1.524) (end 0.508 -1.524)
          (stroke (width 0.254) (type default)) (fill (type none)))
        (polyline (pts (xy -1.27 1.27) (xy -1.27 -1.27))
          (stroke (width 0.508) (type default)) (fill (type none)))
        (polyline (pts (xy 1.27 1.27) (xy 1.27 -1.27))
          (stroke (width 0.508) (type default)) (fill (type none)))
        (polyline (pts (xy -2.54 0) (xy -1.27 0))
          (stroke (width 0) (type default)) (fill (type none)))
        (polyline (pts (xy 2.54 0) (xy 1.27 0))
          (stroke (width 0) (type default)) (fill (type none)))
        (rectangle (start -2.54 2.54) (end 2.54 -2.54)
          (stroke (width 0) (type dash)) (fill (type none)))
      )
      (symbol "XTAL_GND24_1_1"
'''
    s += gm.sym_pin("passive", -5.08, 0, 0, "1", "1") + "\n"
    s += gm.sym_pin("passive", -1.27, -5.08, 90, "GND", "2") + "\n"
    s += gm.sym_pin("passive", 5.08, 0, 180, "3", "3") + "\n"
    s += gm.sym_pin("passive", 1.27, -5.08, 90, "GND", "4") + "\n"
    s += "      )\n    )\n"
    return s


def _pwr_flag_symbol():
    """KiCad 10's own power:PWR_FLAG, re-indented into the embedded form."""
    t = open(_POWER_LIB).read()
    i = t.index('\n\t(symbol "PWR_FLAG"') + 1
    # the block ends at the first line that is exactly "\t)"
    j = t.index("\n\t)\n", i) + len("\n\t)")
    blk = t[i:j].replace('(symbol "PWR_FLAG"', '(symbol "power:PWR_FLAG"', 1)
    out = []
    for ln in blk.split("\n"):
        k = len(ln) - len(ln.lstrip("\t"))
        out.append("  " * (k + 1) + ln.lstrip("\t"))
    return "\n".join(out) + "\n"


def build_lib_symbols_mini(include_power_flag=True):
    """gm.build_lib_symbols() plus the mini deltas. With
    `include_power_flag=False` the result is suitable for kbd.kicad_sym
    (PWR_FLAG lives in KiCad's global `power` library, not the project's)."""
    t = gm.build_lib_symbols()
    t = _edit_block(t, '    (symbol "kbd:RP2040"', _retype_rp2040)
    t = _edit_block(t, '    (symbol "kbd:RM2_MODULE"', _add_rm2_gnd)
    # Q1 became AO3401A
    old = '(property "Value" "DMG3415U" '
    i, j = _top_block_span(t, '    (symbol "kbd:Q_PMOS_GSD"')
    assert t[i:j].count(old) == 1
    t = t[:i] + t[i:j].replace(old, '(property "Value" "AO3401A" ') + t[j:]
    # new 4-pin crystal right after the 2-pin one
    k = t.index('    (symbol "kbd:RM2_MODULE"')
    # (the 2-pin XTAL is the last thing before the RM2 symbol)
    t = t[:k] + _xtal_gnd24() + t[k:]
    if include_power_flag:
        t = t.rstrip("\n") + "\n" + _pwr_flag_symbol()
    return t


# ---------------------------------------------------------------- schematic
_FP_OVERRIDE = {"Y1": "kbd:XTAL_3225"}   # lib id stays XTAL_3225 (plan T4)

# Floorplan (same seven blocks as gm.SCH_BLOCKS).
SCH_BLOCKS_MINI = list(gm.SCH_BLOCKS)


def _set_prop_at(inst, prop, x, y):
    pat = re.compile(r'(\(property "%s" "[^"]*" \(at )[-\d.]+ [-\d.]+( )' % prop)
    out, n = pat.subn(lambda m: m.group(1) + "%s %s" % (gm.g(x), gm.g(y)) + m.group(2),
                      inst, count=1)
    assert n == 1, prop
    return out


def build_schematic_mini():
    saved = (gm._ctr[0], gm._pwr_ctr[0])
    gm._ctr[0] = 0
    gm._pwr_ctr[0] = 0
    try:
        return _build()
    finally:
        gm._ctr[0], gm._pwr_ctr[0] = saved


def _build():
    parts, labels, wires, ncs, texts, frames = [], [], [], [], [], []
    flags = []

    for name, x0, y0, x1, y1 in SCH_BLOCKS_MINI:
        frames.append(gm.sch_frame(name, x0, y0, x1, y1))
        texts.append(gm.sch_text(name, x0, y0 - 1.27, 3.0))

    def attach(net, px, py, side):
        if net in gm.POWER_NETS:
            dx, dy = {"L": (-2.54, 0), "R": (2.54, 0),
                      "U": (0, -2.54), "D": (0, 2.54)}[side]
            wires.append(gm.sch_wire(px, py, px + dx, py + dy))
            parts.append(gm.power_inst(net, px + dx, py + dy))
            return (px + dx, py + dy)
        labels.append(gm.sch_glabel(
            net, px, py, {"L": 180, "R": 0, "U": 270, "D": 90}[side]))
        return (px, py)

    def inst(lib, ref, x, y, rot, pin_nums, extra_props=None):
        p = mp.PARTS[ref]
        props = dict(mp.fields(ref))
        props.update(extra_props or {})
        s = gm.sym_inst(lib, ref, p.value, x, y, rot, pin_nums,
                        _FP_OVERRIDE.get(ref, p.lib_fp), props=props)
        if ref in mp.DNP_REFS:
            assert s.count("(dnp no)") == 1
            s = s.replace("(dnp no)", "(dnp yes)")
        return s

    def two_pin(ref, lib, x, y, n_left, n_right, pin_x=3.81):
        parts.append(inst(lib, ref, x, y, 0, ["1", "2"]))
        attach(n_left, x - pin_x, y, "L")
        attach(n_right, x + pin_x, y, "R")

    # ================================================ KEY MATRIX =====
    for i, (r, c) in enumerate(gm.KEYS):
        xo = 20.32 + c * 38.1
        yo = 30.48 + r * 17.78
        sock_note = ("Hot-swap socket (hand-soldered, DNP). A Gateron "
                     "KS-33 switch + keycap plug in and are ordered "
                     "separately -- keyboard vendors, not on DigiKey.")
        labels.append(gm.sch_glabel(f"COL{c}", xo, yo, 180))
        wires.append(gm.sch_wire(xo, yo, xo + 2.54, yo))
        parts.append(inst("SW_Push", f"SW{i+1}", xo + 5.08, yo, 180, ["1", "2"],
                          {"BOM Comments": sock_note}))
        wires.append(gm.sch_wire(xo + 7.62, yo, xo + 10.16, yo))
        # switch-to-diode node: named N_R{r}C{c}, passive label on the wire
        labels.append(gm.sch_glabel(f"N_R{r}C{c}", xo + 8.89, yo, 90, "passive"))
        parts.append(inst("D_kbd", f"D{i+1}", xo + 13.97, yo, 180, ["1", "2"]))
        labels.append(gm.sch_glabel(f"ROW{r}", xo + 17.78, yo, 0))

    # ================================================ RP2040 U1 ======
    mx, my = 246.38, 106.68
    rp_pin_nums = [str(n) for (n, _l, _net) in RP2040_PINOUT_MINI] + [str(gm.RP2040_THERMAL_PAD)]
    parts.append(inst("RP2040", "U1", mx, my, 0, rp_pin_nums))
    left_half, right_half = RP2040_PINOUT_MINI[:28], RP2040_PINOUT_MINI[28:]
    pt = {}
    y0 = 2.54 * (len(left_half) - 1) / 2
    for i, (num, label, netname) in enumerate(left_half):
        py = my - (y0 - i * 2.54)
        if netname is None:
            ncs.append(gm.sch_nc(mx - 15.24, py))
        else:
            pt[num] = attach(netname, mx - 15.24, py, "L")
    y0 = 2.54 * (len(right_half) - 1) / 2
    for i, (num, label, netname) in enumerate(right_half):
        py = my - (y0 - i * 2.54)
        if netname is None:
            ncs.append(gm.sch_nc(mx + 15.24, py))
        else:
            pt[num] = attach(netname, mx + 15.24, py, "R")
    attach("GND", mx, my + 2.54 * (len(left_half) / 2) + 2.54, "D")   # exposed pad

    # ================================================ RP2040 SUPPORT =
    fx, fy = 356.87, 40.64
    parts.append(inst("FLASH_QSPI", "U5", fx, fy, 0,
                      ["1", "2", "3", "4", "5", "6", "7", "8"]))
    for lx, ly, net in [(-10.16, 3.81, "QSPI_SS"), (-10.16, 1.27, "QSPI_SD1"),
                        (-10.16, -1.27, "QSPI_SD2"), (-10.16, -3.81, "GND")]:
        attach(net, fx + lx, fy - ly, "L")
    for lx, ly, net in [(10.16, -3.81, "QSPI_SD0"), (10.16, -1.27, "QSPI_SCLK"),
                        (10.16, 1.27, "QSPI_SD3"), (10.16, 3.81, "+3V3")]:
        attach(net, fx + lx, fy - ly, "R")
    two_pin("C22", "C_kbd", 419.1, 30.48, "+3V3", "GND")

    # 12 MHz crystal, Pico style: R16 in series on XOUT, 15p load caps.
    yx, yy = 356.87, 63.5
    parts.append(_set_prop_at(_set_prop_at(
        inst("XTAL_GND24", "Y1", yx, yy, 0, ["1", "2", "3", "4"]),
        "Reference", yx, yy - 7.62), "Value", yx, yy - 5.08))
    attach("XIN", yx - 5.08, yy, "L")
    attach("XOUT_XTAL", yx + 5.08, yy, "R")
    gx2, gy2 = attach("GND", yx - 1.27, yy + 5.08, "D")      # pin 2 + GND port
    wires.append(gm.sch_wire(yx + 1.27, yy + 5.08, yx + 1.27, gy2))   # pin 4
    wires.append(gm.sch_wire(yx + 1.27, gy2, gx2, gy2))
    two_pin("R16", "R_kbd", 393.7, 63.5, "XOUT", "XOUT_XTAL")
    two_pin("C20", "C_kbd", 419.1, 60.96, "XIN", "GND")
    two_pin("C21", "C_kbd", 419.1, 71.12, "XOUT_XTAL", "GND")
    texts.append(gm.sch_text(
        "Core supply: linear on-chip regulator (VREG_VIN tied to +3V3 -> VREG_VOUT -> "
        "DVDD), no external inductor. One 100nF per IOVDD pin.", 316.23, 78.74, 2.0))
    decoup = [("C11", "DVDD", "GND"), ("C12", "DVDD", "GND"),
              ("C13", "DVDD", "GND"), ("C10", "+3V3", "GND"),
              ("C7", "+3V3", "GND"), ("C14", "+3V3", "GND"),
              ("C15", "+3V3", "GND"), ("C16", "+3V3", "GND"),
              ("C17", "+3V3", "GND"), ("C18", "+3V3", "GND"),
              ("C19", "+3V3", "GND"), ("FB1", "+3V3", "ADC_AVDD"),
              ("C6", "ADC_AVDD", "GND"), ("R8", "RUN", "+3V3"),
              ("C9", "RUN", "GND")]
    adc_flag_at = None
    for idx, (ref, n1, n2) in enumerate(decoup):
        col, row = idx // 8, idx % 8
        lib = "R_kbd" if ref in ("R8", "FB1") else "C_kbd"
        cx_, cy_ = 356.87 + col * 62.23, 88.9 + row * 8.89
        two_pin(ref, lib, cx_, cy_, n1, n2)
        if ref == "FB1":
            adc_flag_at = (cx_ + 3.81, cy_)       # ADC_AVDD label at FB1.2

    # ================================================ WIRELESS =======
    wx, wy = 508.0, 63.5
    texts.append(gm.sch_text("gSPI on the Pico W default GPIOs (23/24/25/29) so the "
                             "pico-sdk cyw43 driver works unmodified.", 469.9, 27.94, 2.0))
    parts.append(inst("RM2_MODULE", "U6", wx, wy, 0,
                      ["3", "5", "6", "9", "10", "12", "13", "14", "16", "1"]
                      + _RM2_EXTRA_GND))
    for ly, net in [(6.35, "RM2_SCLK"), (3.81, "RM2_DATA"), (1.27, "RM2_DOUT"),
                    (-1.27, "RM2_CS"), (-3.81, "RM2_NIRQ"), (-6.35, "RM2_ON")]:
        attach(net, wx - 10.16, wy - ly, "L")
    for ly, net in [(6.35, "RM2_ON"), (3.81, "+3V3"), (1.27, "+3V3")]:
        attach(net, wx + 10.16, wy - ly, "R")
    attach("GND", wx, wy + 8.89, "D")
    texts.append(gm.sch_text("R10/R11 isolate the shared data/nIRQ line (RM2 datasheet Table 2)",
                             469.9, 93.98, 2.0))
    two_pin("R10", "R_kbd", 508.0, 101.6, "RM2_DATA", "RM2_DOUT")
    two_pin("R11", "R_kbd", 508.0, 111.76, "RM2_DATA", "RM2_NIRQ")
    texts.append(gm.sch_text("RM2 supply decoupling (placed at the module)",
                             533.4, 93.98, 2.0))
    two_pin("C23", "C_kbd", 546.1, 101.6, "+3V3", "GND")
    two_pin("C24", "C_kbd", 546.1, 111.76, "+3V3", "GND")

    # ================================================ POWER ==========
    texts.append(gm.sch_text("VBUS -o|>-+- VSYS  <- BAT+ via P-FET;  VSYS -> LDO -> +3V3, "
                             "gated by the slide switch (true off).", 195.58, 184.15, 2.0))
    d17_l = (236.22 - 3.81, 194.31)
    d17_r = (236.22 + 3.81, 194.31)
    two_pin("D17", "D_Schottky_kbd", 236.22, 194.31, "VSYS", "VBUS")
    vsys_port, vbus_port = d17_l, d17_r        # D17 pin points
    qx, qy = 236.22, 218.44
    parts.append(inst("Q_PMOS_GSD", "Q1", qx, qy, 0, ["1", "2", "3"]))
    attach("VBUS", qx - 7.62, qy, "L")          # G
    attach("VSYS", qx, qy - 5.08, "U")          # S (pin 2)
    attach("BAT+", qx, qy + 5.08, "D")          # D (pin 3)
    two_pin("R13", "R_kbd", 279.4, 218.44, "VBUS", "GND")
    texts.append(gm.sch_text("R13: Q1 gate pulldown", 264.16, 228.6, 1.5))
    lx, ly_ = 236.22, 246.38
    parts.append(inst("AP2112K-3.3", "U3", lx, ly_, 0, ["1", "2", "3", "4", "5"]))
    attach("VSYS", lx - 10.16, ly_ - 2.54, "L")
    attach("EN_LDO", lx - 10.16, ly_, "L")
    attach("GND", lx - 10.16, ly_ + 2.54, "L")
    attach("+3V3", lx + 10.16, ly_ - 2.54, "R")
    ncs.append(gm.sch_nc(lx + 10.16, ly_ + 2.54))
    two_pin("C3", "C_kbd", 279.4, 246.38, "VSYS", "GND")
    two_pin("C4", "C_kbd", 279.4, 256.54, "+3V3", "GND")
    sx, sy = 236.22, 275.59
    parts.append(inst("SW_SPDT_Slide", "SW17", sx, sy, 0, ["1", "2", "3"]))
    attach("EN_LDO", sx - 5.08, sy, "L")
    attach("VSYS", sx + 5.08, sy - 1.27, "R")
    attach("GND", sx + 5.08, sy + 1.27, "R")
    two_pin("R5", "R_kbd", 279.4, 275.59, "EN_LDO", "GND")
    texts.append(gm.sch_text("VBAT sense: 1M/1M divider into GPIO26/ADC0", 195.58, 292.1, 2.0))
    two_pin("R6", "R_kbd", 236.22, 299.72, "BAT+", "VBAT_SENSE")
    two_pin("R7", "R_kbd", 236.22, 309.88, "VBAT_SENSE", "GND")
    two_pin("C5", "C_kbd", 279.4, 309.88, "VBAT_SENSE", "GND")

    # ================================================ USB + CHARGER ==
    ux, uy = 60.96, 168.91
    parts.append(inst("USB_C_16P", "J1", ux, uy, 0,
                      ["A1", "A4", "A5", "A6", "A7", "A8", "A9", "A12",
                       "B1", "B4", "B5", "B6", "B7", "B8", "B9", "B12", "S1"]))
    for ly, net in [(12.7, "VBUS"), (10.16, "VBUS"), (7.62, "VBUS"), (5.08, "VBUS"),
                    (1.27, "CC1"), (-1.27, "CC2"), (-5.08, "USB_DP"), (-7.62, "USB_DP"),
                    (-10.16, "USB_DM"), (-12.7, "USB_DM")]:
        attach(net, ux + 13.97, uy - ly, "R")
    ncs.append(gm.sch_nc(ux + 13.97, uy + 16.51))
    ncs.append(gm.sch_nc(ux + 13.97, uy + 19.05))
    for ly in (-16.51, -19.05, -21.59, -24.13, -26.67):
        attach("GND", ux - 13.97, uy - ly, "L")
    two_pin("R1", "R_kbd", 118.11, 167.64, "CC1", "GND")
    two_pin("R2", "R_kbd", 118.11, 177.8, "CC2", "GND")
    texts.append(gm.sch_text("27R USB series", 139.7, 191.77, 1.5))
    two_pin("R14", "R_kbd", 118.11, 190.5, "USB_DP", "USB_DP_MCU")
    two_pin("R15", "R_kbd", 118.11, 200.66, "USB_DM", "USB_DM_MCU")
    ex, ey = 60.96, 219.71
    parts.append(inst("USBLC6-2SC6", "U4", ex, ey, 0, ["1", "2", "3", "4", "5", "6"]))
    attach("USB_DM", ex - 8.89, ey - 2.54, "L")
    attach("GND", ex - 8.89, ey, "L")
    attach("USB_DP", ex - 8.89, ey + 2.54, "L")
    attach("USB_DP", ex + 8.89, ey - 2.54, "R")
    attach("VBUS", ex + 8.89, ey, "R")
    attach("USB_DM", ex + 8.89, ey + 2.54, "R")
    texts.append(gm.sch_text("Li-ion charger, 150mA / ~1C for a 150mAh cell (6.8k PROG). "
                             "Charging works with the power switch OFF -- the charger "
                             "sits before the switch.",
                             17.78, 240.03, 2.0))
    cx, cy = 60.96, 254.0
    parts.append(inst("MCP73831", "U2", cx, cy, 0, ["1", "2", "3", "4", "5"]))
    attach("VBUS", cx - 10.16, cy - 2.54, "L")
    attach("GND", cx - 10.16, cy + 2.54, "L")
    attach("BAT+", cx + 10.16, cy - 2.54, "R")
    attach("STAT", cx + 10.16, cy, "R")
    attach("PROG", cx + 10.16, cy + 2.54, "R")
    two_pin("R3", "R_kbd", 118.11, 256.54, "PROG", "GND")
    two_pin("C1", "C_kbd", 118.11, 266.7, "VBUS", "GND")
    two_pin("C2", "C_kbd", 118.11, 276.86, "BAT+", "GND")
    two_pin("R4", "R_kbd", 60.96, 289.56, "VBUS", "LED_A")
    # LED1 (red) anode = LED_A (fed from VBUS through R4); cathode = STAT.
    two_pin("LED1", "LED_kbd", 118.11, 289.56, "STAT", "LED_A")
    jx, jy = 60.96, 306.07
    parts.append(inst("Conn_Battery", "J2", jx, jy, 0, ["1", "2"]))
    attach("BAT+", jx + 7.62, jy - 2.54, "R")
    attach("GND", jx + 7.62, jy + 2.54, "R")
    gnd_flag_at = (jx + 7.62, jy + 2.54)       # J2 pin 2 (BAT-)

    # ================================================ DEBUG + LED ====
    texts.append(gm.sch_text("SWD debug header: SWCLK / GND / SWDIO (3-pin 2.54 mm).",
                             316.23, 184.15, 2.0))
    dx_, dy_ = 356.87, 200.66
    parts.append(inst("SWD_HEADER_kbd", "J3", dx_, dy_, 0, ["1", "2", "3"]))
    attach("SWCLK", dx_ - 5.08, dy_ - 2.54, "L")
    attach("GND", dx_ - 5.08, dy_, "L")
    attach("SWDIO", dx_ - 5.08, dy_ + 2.54, "L")
    parts.append(inst("SW_Push", "SW18", dx_, 226.06, 0, ["1", "2"]))
    attach("RUN", dx_ - 2.54, 226.06, "L")
    attach("GND", dx_ + 2.54, 226.06, "R")
    parts.append(inst("SW_Push", "SW19", dx_, 238.76, 0, ["1", "2"]))
    attach("BOOTSEL", dx_ - 2.54, 238.76, "L")
    attach("GND", dx_ + 2.54, 238.76, "R")
    two_pin("R9", "R_kbd", 419.1, 238.76, "BOOTSEL", "QSPI_SS")
    two_pin("R12", "R_kbd", 419.1, 254.0, "STATUS_LED", "LED2_A")
    two_pin("LED2", "LED_kbd", 356.87, 254.0, "GND", "LED2_A")
    texts.append(gm.sch_text("LED1 = CHG (red), LED2 = STATUS (green)",
                             316.23, 264.16, 1.5))

    texts.append(gm.sch_text("GPIO map:  ROW0-3 = GPIO0-3   COL0-3 = GPIO4-7   "
                             "STATUS_LED = GPIO8   VBAT_SENSE = GPIO26/ADC0   "
                             "gSPI (RM2) = GPIO23/24/25/29   BOOTSEL+RESET = USB bootloader",
                             12.7, 331.47, 2.2))

    # ================================================ PWR_FLAGs ======
    # One driver per rail that is only fed through passives/connectors:
    # GND (J2 pin 2), VSYS and VBUS (D17 pins), ADC_AVDD (FB1 output). Each
    # flag sits directly on a pin point (no wire: gm.check_schematic only
    # knows kbd: symbols, so a wire to a power:PWR_FLAG would "dangle").
    def flag(n, x, y):
        fx_ = x
        ref = "#FLG%02d" % n
        flags.append(f'''  (symbol (lib_id "power:PWR_FLAG") (at {gm.g(fx_)} {gm.g(y)} 0) (unit 1)
    (exclude_from_sim no) (in_bom no) (on_board yes) (dnp no) (fields_autoplaced yes)
    (uuid "{gm.U("sym", ref)}")
    (property "Reference" "{ref}" (at {gm.g(fx_)} {gm.g(y)} 0) (effects (font (size 1.27 1.27)) (hide yes)))
    (property "Value" "PWR_FLAG" (at {gm.g(fx_)} {gm.g(y + 3.81)} 0) {_FONT})
    (property "Footprint" "" (at {gm.g(fx_)} {gm.g(y)} 0) (effects (font (size 1.27 1.27)) (hide yes)))
    (property "Datasheet" "~" (at {gm.g(fx_)} {gm.g(y)} 0) (effects (font (size 1.27 1.27)) (hide yes)))
    (pin "1" (uuid "{gm.U("flagpin", ref)}"))
  )''')

    flag(1, *gnd_flag_at)
    flag(2, *vsys_port)
    flag(3, *vbus_port)
    flag(4, *adc_flag_at)

    body = "\n".join(texts + frames + [p for p in parts if p] + flags + wires
                     + labels + ncs)
    return f'''(kicad_sch (version 20231120) (generator "eeschema") (generator_version "8.0")
  (uuid "{gm.ROOT_UUID}")
  (paper "A2")
  (title_block
    (title "SMK Macro Pad Mini -- 4x4, RP2040 + Raspberry Pi RM2 wireless")
    (company "")
    (rev "B")
    (comment 1 "RP2040 chip-down + RM2 wireless module (hand-soldered), Li-ion, hot-swap Gateron KS-33")
  )
  (lib_symbols
{build_lib_symbols_mini()}  )
{body}
  (sheet_instances (path "/" (page "1")))
)
'''
