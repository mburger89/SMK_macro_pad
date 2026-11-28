#!/usr/bin/env python3
"""Generate a complete KiCad project (schematic + PCB) for a 4x4 (16-key)
wireless macro pad -- RP2040 chip-down + Raspberry Pi RM2 wireless module.

MCU:      RP2040 chip-down (QFN-56) + external QSPI flash + 12MHz crystal
Wireless: Raspberry Pi RM2 (Radio Module 2, RMC20452T) -- CYW43439 die on a
          1.5mm-pitch castellated module with integrated antenna, over gSPI,
          wired to the exact GPIO23/24/25/29 default pins the Pico SDK's
          cyw43-driver + BTstack expect (same as Pico W / Pico 2 W).
Matrix:   4x4 (16 keys), COL2ROW, one 1N4148W per key, Gateron KS-33 hot-swap
          sockets (same footprint as SMK_Keyboard's sister project).
Power:    Li-ion + MCP73831 charger + AP2112K-3.3 LDO + P-FET power mux +
          slide switch (hard off) -- same proven topology as the keyboard
          project, right-sized for this board's much smaller current draw
          (no per-key RGB here, so the mux diode is a small SOD-123, not the
          keyboard's 3A SMA part).
USB:      HRO TYPE-C-31-M-12 (16P USB 2.0 Type-C, official KiCad pad map)
Extras:   SWD debug header, RESET + BOOTSEL buttons, VBAT sense divider, one
          firmware-controlled status LED (spare GPIO8).

*** PROVENANCE ***
This file is a derivative of ~/esp/SMK_Keyboard/generate_kbd_rp2040.py (the
59-key wireless keyboard's RP2040 variant), reusing that project's exact
RP2040 QFN-56 pinout table, RM2 module pinout/footprint, and power/USB/
charger reference circuit verbatim (all of that was independently verified
there against real datasheets -- see that file's own header and
SMK_Keyboard/CLAUDE.md). What's NEW here: a much smaller 4x4 matrix (COL2ROW
still, GPIO0-3=ROW0-3 / GPIO4-7=COL0-3, freeing GPIO8-22/27/28 -- GPIO8 is
used for one status LED, the rest are spare), no RGB chain, no ESP32
variant, and a fresh (smaller) board layout/component placement chosen for
this design, not copied coordinate-for-coordinate from the keyboard.

*** VERIFICATION STATUS (read before fab) ***
- RP2040 pinout/QFN-56 pad geometry, RM2 pinout/gSPI wiring/footprint,
  MCP73831/AP2112K-3.3/USBLC6-2SC6/DMG3415U reference circuit, USB-C pad
  map, Gateron KS-33 hot-swap footprint: HIGH confidence -- transcribed
  unchanged from the sister project's own datasheet-verified work (see that
  project's file header for the specific datasheet sections cited).
- Matrix diode topology/wiring: HIGH confidence -- same COL2ROW pattern,
  same footprints, just a smaller (4x4) grid.
- Board layout / component placement: NEW for this board, placed with
  generous (not routing-optimized) spacing and a basic automated bounding-
  box overlap scan (see check_overlaps() below) rather than a full DRC
  pass. Routing is NOT done by this script -- it only places footprints and
  declares nets; the board ships as ratsnest-only. Route in KiCad's PCB
  editor (interactively, or adapt the sister project's route_kbd_rp2040.py
  A* router to this net list) before fab. Same phased approach as that
  project: generate -> place 3D models -> route -> DRC -> export -- this
  script only does the first step.
- RM2 antenna keepout zone placement: VERIFY like the sister project --
  not physically prototyped.
- Status LED (GPIO8) and battery-sense divider are this project's own
  additions, not present on the keyboard board; straightforward but unverified
  against a real assembled board.

Files are written in KiCad 8 format, which KiCad 9/10 open natively.
"""
import uuid, os, json, sys

OUT = os.path.dirname(os.path.abspath(__file__))
PROJ = "smk_macropad"
PRJDIR = os.path.join(OUT, PROJ)
os.makedirs(PRJDIR, exist_ok=True)

NS = uuid.UUID("2b6e6a7a-1234-5678-9abc-def012345678")
def U(*parts):
    return str(uuid.uuid5(NS, "/".join(str(p) for p in parts)))

_ctr = [0]
def NU(*parts):
    _ctr[0] += 1
    return str(uuid.uuid5(NS, "/".join(str(p) for p in parts) + f"#{_ctr[0]}"))

ROOT_UUID = U("root-sheet")

# ---------------------------------------------------------------- geometry
PITCH = 19.05
KEYS = [(r, c) for r in range(4) for c in range(4)]
assert len(KEYS) == 16

# ---------------------------------------------------------------- nets
NETS = ["", "GND", "+3V3", "VBUS", "VSYS", "BAT+", "EN_LDO", "VBAT_SENSE",
        "USB_DP", "USB_DM", "CC1", "CC2", "STAT", "PROG", "LED_A", "LED2_A",
        "RUN", "BOOTSEL",
        # RP2040 minimum system -- on-chip core regulator is a simple
        # linear/LDO type (VREG_VIN -> VREG_VOUT -> DVDD), NOT a buck
        # converter (RP2040 datasheet, "Core Supply Regulator" chapter) --
        # no external inductor, just decoupling.
        "VREG_VIN", "DVDD", "XIN", "XOUT",
        # ADC analog supply, isolated from IOVDD via a ferrite bead so the
        # battery-sense ADC (GPIO26) sees a quiet rail.
        "ADC_AVDD",
        "QSPI_SCLK", "QSPI_SS", "QSPI_SD0", "QSPI_SD1", "QSPI_SD2", "QSPI_SD3",
        "SWCLK", "SWDIO",
        # Wireless -- Raspberry Pi RM2 module, exact Pico W/Pico 2 W default
        # gSPI pin assignment (RM2 datasheet Table 1/2): GPIO23 (Wi-Fi on +
        # Bluetooth on, tied together), GPIO24 (shared data in/out/nIRQ via
        # two isolation resistors), GPIO25 (CS), GPIO29 (SCLK).
        "RM2_ON", "RM2_SCLK", "RM2_CS", "RM2_DATA", "RM2_DOUT", "RM2_NIRQ",
        # Firmware-controlled status LED on a spare GPIO.
        "STATUS_LED"]
ROWN = {r: len(NETS) + r for r in range(4)}
NETS += [f"ROW{r}" for r in range(4)]
COLN = {c: len(NETS) + c for c in range(4)}
NETS += [f"COL{c}" for c in range(4)]
KEYNET = {}
for (r, c) in KEYS:
    KEYNET[(r, c)] = len(NETS)
    NETS.append(f"N_R{r}C{c}")
NETI = {n: i for i, n in enumerate(NETS)}

# ---- RP2040 pinout: single source of truth for BOTH the schematic symbol
# and the PCB footprint pad numbers. Transcribed unchanged (pin numbers,
# dedicated-pin names, side rotation, RM2/core-supply/QSPI/SWD assignments)
# from SMK_Keyboard/generate_kbd_rp2040.py's own RP2040_PINOUT, itself
# verified against the real Raspberry Pi RP2040 Datasheet (Figure 3 "RP2040
# Pinout for QFN-56", Table 1 "Pin Descriptions", Table 2 "GPIO Bank 0
# Functions"). ONLY the matrix/spare-GPIO assignments differ from that
# file: this board needs just 8 matrix GPIOs (4 rows + 4 cols) instead of
# 17 (5 rows + 12 cols), so GPIO0-3/4-7 carry the matrix here, GPIO8 drives
# the status LED, and GPIO9-17/27/28 (this project's own choice of which
# real, verified pins to leave spare) are unconnected.
# Tuple: (pin_num, label, net_name)
RP2040_PINOUT = [
    (1, "IOVDD", "+3V3"),
    (2, "GPIO0", "ROW0"), (3, "GPIO1", "ROW1"), (4, "GPIO2", "ROW2"), (5, "GPIO3", "ROW3"),
    (6, "GPIO4", "COL0"), (7, "GPIO5", "COL1"), (8, "GPIO6", "COL2"), (9, "GPIO7", "COL3"),
    (10, "IOVDD", "+3V3"),
    (11, "GPIO8", "STATUS_LED"), (12, "GPIO9", None), (13, "GPIO10", None),
    (14, "GPIO11", None), (15, "GPIO12", None), (16, "GPIO13", None),
    (17, "GPIO14", None), (18, "GPIO15", None),
    (19, "TESTEN", "GND"),      # datasheet: "Factory test mode pin. Tie to GND."
    (20, "XIN", "XIN"), (21, "XOUT", "XOUT"),
    (22, "IOVDD", "+3V3"),
    (23, "DVDD", "DVDD"),
    (24, "SWCLK", "SWCLK"), (25, "SWDIO", "SWDIO"),
    (26, "RUN", "RUN"),
    (27, "GPIO16", None), (28, "GPIO17", None),
    (29, "GPIO18", None), (30, "GPIO19", None),
    (31, "GPIO20/UART1_TX", None), (32, "GPIO21/UART1_RX", None),
    (33, "IOVDD", "+3V3"),
    (34, "GPIO22/UART1_CTS", None), (35, "GPIO23/UART1_RTS", "RM2_ON"),
    (36, "GPIO24", "RM2_DATA"), (37, "GPIO25", "RM2_CS"),
    (38, "GPIO26/ADC0", "VBAT_SENSE"), (39, "GPIO27/ADC1", None),
    (40, "GPIO28/ADC2", None), (41, "GPIO29/ADC3", "RM2_SCLK"),
    (42, "IOVDD", "+3V3"),
    (43, "ADC_AVDD", "ADC_AVDD"),
    (44, "VREG_VIN", "VREG_VIN"), (45, "VREG_VOUT", "DVDD"),
    (46, "USB_DM", "USB_DM"), (47, "USB_DP", "USB_DP"),
    (48, "USB_VDD", "+3V3"),
    (49, "IOVDD", "+3V3"),
    (50, "DVDD", "DVDD"),
    (51, "QSPI_SD3", "QSPI_SD3"), (52, "QSPI_SCLK", "QSPI_SCLK"),
    (53, "QSPI_SD0", "QSPI_SD0"), (54, "QSPI_SD2", "QSPI_SD2"),
    (55, "QSPI_SD1", "QSPI_SD1"), (56, "QSPI_SS_N", "QSPI_SS"),
]
RP2040_THERMAL_PAD = 57  # exposed pad -- the chip's only ground connection

def net(name):
    if name is None:
        return ""
    return f'(net {NETI[name]} "{name}")'

# ---------------------------------------------------------------- pcb pads
def pad(num, ptype, shape, x, y, sx, sy, layers, netname=None, rot=0.0,
        drill=None, extra=""):
    d = f"(drill {drill}) " if drill else ""
    n = net(netname) if netname else ""
    numtxt = f'"{num}"'
    at = f"(at {x:g} {y:g}{'' if rot==0 else f' {rot:g}'})"
    return (f'    (pad {numtxt} {ptype} {shape} {at} (size {sx:g} {sy:g}) {d}'
            f'(layers {layers}) {n}{extra} (uuid "{NU("pad",num,x,y)}"))')

def npth(x, y, dia):
    return (f'    (pad "" np_thru_hole circle (at {x:g} {y:g}) (size {dia:g} {dia:g}) '
            f'(drill {dia:g}) (layers "F&B.Cu" "*.Mask") (uuid "{NU("npth",x,y)}"))')

def fpline(x1, y1, x2, y2, layer, w=0.15):
    return (f'    (fp_line (start {x1:g} {y1:g}) (end {x2:g} {y2:g}) '
            f'(stroke (width {w}) (type solid)) (layer "{layer}") (uuid "{NU("l",layer,x1,y1,x2,y2)}"))')

def fprect(x1, y1, x2, y2, layer, w=0.1):
    return (f'    (fp_rect (start {x1:g} {y1:g}) (end {x2:g} {y2:g}) '
            f'(stroke (width {w}) (type solid)) (fill none) (layer "{layer}") (uuid "{NU("r",layer,x1,y1,x2,y2)}"))')

def fparc(sx, sy, mx, my, ex, ey, layer, w=0.12):
    return (f'    (fp_arc (start {sx:g} {sy:g}) (mid {mx:g} {my:g}) (end {ex:g} {ey:g}) '
            f'(stroke (width {w}) (type solid)) (layer "{layer}") (uuid "{NU("a",layer,sx,sy,ex,ey)}"))')

# ---------------------------------------------------------------- 3D models
KICAD3D = "/Applications/KiCad/KiCad.app/Contents/SharedSupport/3dmodels"
PROJ3D = "${KIPRJMOD}/3dmodels"

def model(path, scale=(1, 1, 1), offset=(0, 0, 0), rotate=(0, 0, 0)):
    return (f'    (model "{path}"\n'
            f'      (offset (xyz {offset[0]:g} {offset[1]:g} {offset[2]:g}))\n'
            f'      (scale (xyz {scale[0]:g} {scale[1]:g} {scale[2]:g}))\n'
            f'      (rotate (xyz {rotate[0]:g} {rotate[1]:g} {rotate[2]:g}))\n'
            f'    )')

def fp_header(lib_fp, ref, val, x, y, rot, layer="F.Cu", attr="smd",
              ref_at=(0, -3.5), ref_layer=None, path_uuid=None, val_at=(0, 3.5)):
    rl = ref_layer or ("B.SilkS" if layer == "B.Cu" else "F.SilkS")
    fl = "B.Fab" if layer == "B.Cu" else "F.Fab"
    mirror = " (justify mirror)" if layer == "B.Cu" else ""
    p = f'  (path "/{path_uuid}")\n' if path_uuid else ""
    atrot = "" if rot == 0 else f" {rot:g}"
    return f'''  (footprint "{lib_fp}" (layer "{layer}")
  (uuid "{U("fp", ref)}")
  (at {x:g} {y:g}{atrot})
  (property "Reference" "{ref}" (at {ref_at[0]:g} {ref_at[1]:g} {(-rot)%360:g}) (layer "{rl}") (uuid "{U("fpref",ref)}")
    (effects (font (size 1 1) (thickness 0.15)){mirror})
  )
  (property "Value" "{val}" (at {val_at[0]:g} {val_at[1]:g} {(-rot)%360:g}) (layer "{fl}") (uuid "{U("fpval",ref)}")
    (effects (font (size 1 1) (thickness 0.15)){mirror})
  )
  (property "Footprint" "{lib_fp}" (at 0 0 0) (layer "{fl}") (hide yes) (uuid "{U("fpfp",ref)}")
    (effects (font (size 1.27 1.27))))
  (property "Datasheet" "" (at 0 0 0) (layer "{fl}") (hide yes) (uuid "{U("fpds",ref)}")
    (effects (font (size 1.27 1.27))))
  (property "Description" "" (at 0 0 0) (layer "{fl}") (hide yes) (uuid "{U("fpdesc",ref)}")
    (effects (font (size 1.27 1.27))))
{p}  (attr {attr})
'''

# ---- footprint bounding-box registry, for the overlap scan in main() ------
FPBOX = []  # (ref, x, y, halfx, halfy)  -- courtyard half-extents, rotation-aware
def track(ref, x, y, halfx, halfy, rot=0):
    if rot in (90, 270):
        halfx, halfy = halfy, halfx
    FPBOX.append((ref, x, y, halfx, halfy))

def track_box(ref, xlo, xhi, ylo, yhi):
    """Like track(), but for footprints whose courtyard is NOT centered on
    (x,y) (e.g. the Gateron hot-swap socket, whose back courtyard is
    -9.7..+7.9mm in X, not +-9.7) -- pass the real absolute bounds."""
    FPBOX.append((ref, (xlo + xhi) / 2, (ylo + yhi) / 2, (xhi - xlo) / 2, (yhi - ylo) / 2))


# ---- functional-block annotation -----------------------------------------
# Drawn on Cmts.User: a DOCUMENTATION layer. It is not copper, not
# silkscreen, and not plotted into the fab outputs, so these boxes make the
# layout readable in the editor without adding a single new DRC violation or
# changing the manufactured board in any way. (Putting them on F.SilkS would
# have meant real ink on the PCB and a fresh crop of silk-overlap errors.)
def build_blocks(blocks):
    out = []
    for name, x0, y0, x1, y1 in blocks:
        out.append(
            f'  (gr_rect (start {x0:g} {y0:g}) (end {x1:g} {y1:g}) '
            f'(stroke (width 0.15) (type dash)) (fill none) (layer "Cmts.User") '
            f'(uuid "{NU("blockrect", name)}"))')
        out.append(
            f'  (gr_text "{name}" (at {x0 + 1.5:g} {y0 + 2.5:g}) (layer "Cmts.User") '
            f'(uuid "{NU("blocktext", name)}")\n'
            f'    (effects (font (size 2 2) (thickness 0.3)) (justify left)))')
    return "\n".join(out) + "\n"


def check_blocks(blocks):
    """Assert the floorplan actually holds: blocks must not overlap each
    other, and every placed footprint must sit inside exactly one block
    (mounting holes excepted -- they live in the corners on purpose).

    This is what stops the 'clustering' from silently decaying the next time
    a part is moved: put a component in the wrong place and the build fails.
    """
    errs = []
    for i in range(len(blocks)):
        n1, ax0, ay0, ax1, ay1 = blocks[i]
        for j in range(i + 1, len(blocks)):
            n2, bx0, by0, bx1, by1 = blocks[j]
            if ax0 < bx1 and bx0 < ax1 and ay0 < by1 and by0 < ay1:
                errs.append("blocks overlap: {!r} and {!r}".format(n1, n2))
    for ref, cx, cy, hx, hy in FPBOX:
        if ref.startswith("H"):
            continue  # mounting holes are intentionally outside the blocks
        inside = [n for (n, x0, y0, x1, y1) in blocks
                  if cx - hx >= x0 - 1e-6 and cx + hx <= x1 + 1e-6
                  and cy - hy >= y0 - 1e-6 and cy + hy <= y1 + 1e-6]
        if not inside:
            near = [(n, round(max(x0 - (cx - hx), (cx + hx) - x1,
                                  y0 - (cy - hy), (cy + hy) - y1), 2))
                    for (n, x0, y0, x1, y1) in blocks]
            worst = min(near, key=lambda t: t[1])
            errs.append("{} at ({:g},{:g}) is not fully inside any block "
                        "(closest {!r}, overhangs by {}mm)".format(
                            ref, cx, cy, worst[0], worst[1]))
        elif len(inside) > 1:
            errs.append("{} sits in multiple blocks: {}".format(ref, inside))
    if errs:
        raise AssertionError("floorplan violations:\n  " + "\n  ".join(errs))
    return "floorplan: {} blocks, no overlaps, every component contained".format(len(blocks))

# ---- back-side placement helpers ------------------------------------------
# Flipping a part to the back is NOT just a layer relabel. The .kicad_pcb
# frame is top-view, and a part on the back presents its mirror image when
# seen from the top -- so local X must be negated and pad angles inverted,
# exactly as KiCad's own flip does. Verified against the real board: SW1 at
# (154.4, 134.1) on B.Cu has pad 1 at local (-8.275, 4.7), and a routed
# track lands on (146.125, 138.8) -- the literal sum, with no mirroring
# applied by KiCad. KiCad reads the file as written, so the mirroring has to
# be in what we write.
#
# NOTE the library footprints in kbd.pretty stay front-side. A back-placed
# instance therefore differs from its library entry, and KiCad's "Update
# Footprints from Library" would silently un-flip it. See README.
def _sx(side, x):
    """Negate a local X coordinate for a back-side placement."""
    return -x if side == "B" else x

def _sr(side, r):
    """Mirroring about the Y axis negates angles: R(theta') = R(-theta)."""
    return (-r) % 360 if side == "B" else r

def _sl(side, layer):
    """F.SilkS -> B.SilkS etc. Non-sided layers (Dwgs.User) pass through."""
    return ("B." + layer[2:]) if side == "B" and layer.startswith("F.") else layer

def _slayers(side, layers):
    """'"F.Cu" "F.Paste" "F.Mask"' -> the B.Cu equivalent."""
    return layers.replace("F.", "B.") if side == "B" else layers

def _smodel(side):
    """3D model kwargs for a part placed on side `side`.

    Deliberately none for side B: KiCad already flips a back-side footprint's
    model to the bottom face. The old (0,180,0)/-1.6 transform flipped it a
    second time and drew every back part on the TOP surface (verified in
    KiCad 10 renders; the untransformed SOD-123 diodes were always right)."""
    return {}

# ---- Gateron KS-33 hot-swap socket footprint (pads on back copper) --------
def fp_gateron(ref, x, y, n_pad1, n_pad2, path_uuid):
    s = fp_header("kbd:SW_Gateron_KS33_HS", ref, "KS-2P02B01-02", x, y, 0,
                  layer="B.Cu", attr="smd",
                  ref_at=(0, -8.7), path_uuid=path_uuid, val_at=(0, 8.7))
    body = []
    body.append(fprect(-7.0, -7.0, 7.0, 7.0, "F.Fab"))
    body.append(fprect(-7.5, -7.5, 7.5, 7.5, "F.CrtYd", 0.05))
    body.append(fprect(-9.7, -7.5, 7.9, 7.5, "B.CrtYd", 0.05))
    body.append(fprect(-9.525, -9.525, 9.525, 9.525, "Dwgs.User"))
    for ln in [(-7,2.53,-3,2.53),(-1.5,3.58,-3,2.53),(-1.5,3.58,5.2,3.58),
               (5.2,3.58,5.2,4.08),(-7,2.53,-7,3.03),(-7,6.37,-7,6.87),
               (-7,6.87,-3.5,6.87),(-2,7.92,-3.5,6.87),(-2,7.92,5.2,7.92),
               (5.2,7.92,5.2,7.42)]:
        body.append(fpline(*ln, "B.SilkS", 0.15))
    body.append(npth(0, 0, 5.2))
    body.append(npth(-4.4, 4.7, 3.0))
    body.append(npth(2.6, 5.75, 3.0))
    body.append(pad(1, "smd", "rect", -8.275, 4.7, 2.55, 2.55,
                    '"B.Cu" "B.Paste" "B.Mask"', n_pad1))
    body.append(pad(2, "smd", "rect", 6.475, 5.75, 2.55, 2.55,
                    '"B.Cu" "B.Paste" "B.Mask"', n_pad2))
    # Both models were checked against edge-on and bottom renders in KiCad 10.
    # Switch: the STEP's lower housing reaches 3.0mm below its origin, so it
    # is lifted 3.0mm further (-1.6 -> -4.6) to sit ON the top surface rather
    # than poke 1.4mm out of the back. Socket: no z offset (it hangs 1.85mm
    # below the back), and turned 180 deg about Z so its body lands south of
    # the key centre, over the pads and leg holes, not north of it.
    body.append(model(f"{PROJ3D}/Gateron_KS-33.step",
                      rotate=(0, 180, 0), offset=(0, 0, -4.6)))
    body.append(model(f"{PROJ3D}/gateron_socket.wrl", scale=(1, 1, 1),
                      rotate=(0, 180, 180), offset=(0, 0, 0)))
    return s + "\n".join(body) + "\n  )\n"

# ---- SOD-123 diode on the back --------------------------------------------
def fp_diode(ref, x, y, rot, n_k, n_a, path_uuid, val="1N4148W"):
    s = fp_header("kbd:D_SOD-123_Back", ref, val, x, y, rot,
                  layer="B.Cu", attr="smd", ref_at=(0, -2.2), val_at=(0, 2.2),
                  path_uuid=path_uuid)
    b = []
    b.append(pad(1, "smd", "rect", -1.635, 0, 1.0, 1.2,
                 '"B.Cu" "B.Paste" "B.Mask"', n_k, rot=rot))
    b.append(pad(2, "smd", "rect", 1.635, 0, 1.0, 1.2,
                 '"B.Cu" "B.Paste" "B.Mask"', n_a, rot=rot))
    b.append(fprect(-1.4, -0.9, 1.4, 0.9, "B.Fab"))
    b.append(fpline(-2.3, -1.0, -2.3, 1.0, "B.SilkS", 0.15))
    b.append(fpline(-2.3, -1.0, 1.6, -1.0, "B.SilkS", 0.15))
    b.append(fpline(-2.3, 1.0, 1.6, 1.0, "B.SilkS", 0.15))
    b.append(fprect(-2.5, -1.15, 2.5, 1.15, "B.CrtYd", 0.05))
    b.append(model(f"{KICAD3D}/Diode_SMD.3dshapes/D_SOD-123.step"))
    return s + "\n".join(b) + "\n  )\n"

# ---- USB-C HRO TYPE-C-31-M-12 (official KiCad pad map) ---------------------
def fp_usbc(ref, x, y, rot, path_uuid, padnet):
    s = fp_header("kbd:USB_C_Receptacle_HRO_TYPE-C-31-M-12", ref, "TYPE-C-31-M-12",
                  x, y, rot, ref_at=(0, -5.6), path_uuid=path_uuid, val_at=(0, 5.1))
    b = []
    sig = [("A1", -3.25, 0.6), ("B12", -3.25, 0.6), ("A4", -2.45, 0.6),
           ("B9", -2.45, 0.6), ("B8", -1.75, 0.3), ("A5", -1.25, 0.3),
           ("B7", -0.75, 0.3), ("A6", -0.25, 0.3), ("A7", 0.25, 0.3),
           ("B6", 0.75, 0.3), ("A8", 1.25, 0.3), ("B5", 1.75, 0.3),
           ("B4", 2.45, 0.6), ("A9", 2.45, 0.6), ("B1", 3.25, 0.6),
           ("A12", 3.25, 0.6)]
    for name, px, w in sig:
        b.append(pad(name, "smd", "rect", px, -4.045, w, 1.45,
                     '"F.Cu" "F.Paste" "F.Mask"', padnet.get(name), rot=rot))
    for px, py, h, dh in [(4.32, 1.05, 1.6, 1.2), (-4.32, 1.05, 1.6, 1.2),
                          (4.32, -3.13, 2.1, 1.7), (-4.32, -3.13, 2.1, 1.7)]:
        b.append(f'    (pad "S1" thru_hole oval (at {px:g} {py:g} {rot:g}) (size 1 {h:g}) '
                 f'(drill oval 0.6 {dh:g}) (layers "*.Cu" "*.Mask") {net(padnet.get("S1"))} '
                 f'(uuid "{NU("usbs1", px, py)}"))')
    b.append(npth(2.89, -2.6, 0.65))
    b.append(npth(-2.89, -2.6, 0.65))
    b.append(fprect(-4.47, -3.65, 4.47, 3.65, "F.Fab"))
    b.append(fprect(-5.32, -5.27, 5.32, 4.15, "F.CrtYd", 0.05))
    b.append(fpline(-4.7, 2.0, -4.7, 3.9, "F.SilkS"))
    b.append(fpline(4.7, 2.0, 4.7, 3.9, "F.SilkS"))
    b.append(fpline(-4.7, 3.9, 4.7, 3.9, "F.SilkS"))
    b.append(model(f"{PROJ3D}/usb_c_hro.wrl", scale=(1, 1, 1)))
    return s + "\n".join(b) + "\n  )\n"

# ---- small generic packages ------------------------------------------------
def fp_sot23_5(ref, val, x, y, rot, path_uuid, pinnet, npins=5, side="F"):
    s = fp_header(f"kbd:SOT-23-{npins}", ref, val, x, y, rot,
                  layer="B.Cu" if side == "B" else "F.Cu",
                  ref_at=(0, -2.7), path_uuid=path_uuid, val_at=(0, 2.7))
    lay = _slayers(side, '"F.Cu" "F.Paste" "F.Mask"')
    b = []
    bot = [(1, -0.95), (2, 0.0), (3, 0.95)]
    top = [(4, 0.95), (5, -0.95)] if npins == 5 else [(4, 0.95), (5, 0.0), (6, -0.95)]
    for n, px in bot:
        b.append(pad(n, "smd", "rect", _sx(side, px), 1.3, 0.6, 1.2,
                     lay, pinnet.get(n), rot=_sr(side, rot)))
    for n, px in top:
        b.append(pad(n, "smd", "rect", _sx(side, px), -1.3, 0.6, 1.2,
                     lay, pinnet.get(n), rot=_sr(side, rot)))
    b.append(fprect(-1.45, -0.85, 1.45, 0.85, _sl(side, "F.Fab")))
    b.append(fpline(_sx(side, -1.45), 1.0, _sx(side, -1.45), 0.85,
                    _sl(side, "F.SilkS")))
    b.append(fpline(_sx(side, -1.7), 1.75, _sx(side, -1.45), 1.75,
                    _sl(side, "F.SilkS")))
    b.append(fprect(-1.7, -2.0, 1.7, 2.0, _sl(side, "F.CrtYd"), 0.05))
    b.append(model(f"{KICAD3D}/Package_TO_SOT_SMD.3dshapes/SOT-23-{npins}.step",
                   **_smodel(side)))
    return s + "\n".join(b) + "\n  )\n"

def fp_sot23(ref, val, x, y, rot, path_uuid, pinnet, side="F"):
    s = fp_header("kbd:SOT-23", ref, val, x, y, rot,
                  layer="B.Cu" if side == "B" else "F.Cu",
                  ref_at=(0, -2.7), path_uuid=path_uuid, val_at=(0, 2.7))
    lay = _slayers(side, '"F.Cu" "F.Paste" "F.Mask"')
    b = []
    b.append(pad(1, "smd", "rect", _sx(side, -0.95), 1.1, 0.9, 1.0,
                 lay, pinnet.get(1), rot=_sr(side, rot)))
    b.append(pad(2, "smd", "rect", _sx(side, 0.95), 1.1, 0.9, 1.0,
                 lay, pinnet.get(2), rot=_sr(side, rot)))
    b.append(pad(3, "smd", "rect", 0.0, -1.1, 0.9, 1.0,
                 lay, pinnet.get(3), rot=_sr(side, rot)))
    b.append(fprect(-1.45, -0.65, 1.45, 0.65, _sl(side, "F.Fab")))
    b.append(fprect(-1.7, -1.8, 1.7, 1.8, _sl(side, "F.CrtYd"), 0.05))
    b.append(model(f"{KICAD3D}/Package_TO_SOT_SMD.3dshapes/SOT-23.step",
                   **_smodel(side)))
    return s + "\n".join(b) + "\n  )\n"

def fp_0603(ref, val, x, y, rot, path_uuid, n1, n2, led=False, side="F"):
    s = fp_header("kbd:LED_0603" if led else "kbd:RC_0603", ref, val, x, y, rot,
                  layer="B.Cu" if side == "B" else "F.Cu",
                  ref_at=(0, -1.5), path_uuid=path_uuid, val_at=(0, 1.5))
    lay = _slayers(side, '"F.Cu" "F.Paste" "F.Mask"')
    b = []
    b.append(pad(1, "smd", "roundrect", _sx(side, -0.775), 0, 0.9, 1.0,
                 lay, n1, rot=_sr(side, rot),
                 extra=" (roundrect_rratio 0.25)"))
    b.append(pad(2, "smd", "roundrect", _sx(side, 0.775), 0, 0.9, 1.0,
                 lay, n2, rot=_sr(side, rot),
                 extra=" (roundrect_rratio 0.25)"))
    b.append(fprect(-0.8, -0.4, 0.8, 0.4, _sl(side, "F.Fab")))
    if led:
        b.append(fpline(_sx(side, -1.6), -0.75, _sx(side, -1.6), 0.75,
                        _sl(side, "F.SilkS")))
    b.append(fpline(-1.48, -0.75, 1.48, -0.75, _sl(side, "F.SilkS")))
    b.append(fpline(-1.48, 0.75, 1.48, 0.75, _sl(side, "F.SilkS")))
    b.append(fprect(-1.5, -0.9, 1.5, 0.9, _sl(side, "F.CrtYd"), 0.05))
    if led:
        b.append(model(f"{KICAD3D}/LED_SMD.3dshapes/LED_0603_1608Metric.step",
                       **_smodel(side)))
    else:
        b.append(model(f"{KICAD3D}/Resistor_SMD.3dshapes/R_0603_1608Metric.step",
                       **_smodel(side)))
    return s + "\n".join(b) + "\n  )\n"

def fp_jst_sh(ref, x, y, rot, path_uuid, n1, n2):
    """JST SH SM02B-SRSS-TB horizontal, mounted on the BACK side."""
    s = fp_header("kbd:JST_SH_SM02B_2pin_Back", ref, "Battery JST-SH", x, y, rot,
                  layer="B.Cu", attr="smd", ref_at=(0, -4.6), path_uuid=path_uuid,
                  val_at=(0, 4.4))
    b = []
    b.append(pad(1, "smd", "roundrect", 0.5, -2.0, 0.6, 1.55,
                 '"B.Cu" "B.Paste" "B.Mask"', n1, rot=rot,
                 extra=" (roundrect_rratio 0.25)"))
    b.append(pad(2, "smd", "roundrect", -0.5, -2.0, 0.6, 1.55,
                 '"B.Cu" "B.Paste" "B.Mask"', n2, rot=rot,
                 extra=" (roundrect_rratio 0.25)"))
    for mx in (-1.8, 1.8):
        b.append('    (pad "MP" smd roundrect (at %g 1.875 %g) (size 1.2 1.8) '
             '(layers "B.Cu" "B.Paste" "B.Mask") (roundrect_rratio 0.208333) '
             '(uuid "%s"))' % (mx, rot, NU("jstmp", ref, mx)))
    b.append(fprect(-2.0, -1.675, 2.0, 2.575, "B.Fab"))
    b.append(fpline(-2.11, 0.715, -2.11, -1.785, "B.SilkS"))
    b.append(fpline(2.11, 0.715, 2.11, -1.785, "B.SilkS"))
    b.append(fpline(-0.94, 2.685, 0.94, 2.685, "B.SilkS"))
    plus = '    (fp_text user "+" (at 1.7 -3.1) (layer "B.SilkS") (uuid "%s")\n'
    plus += '      (effects (font (size 1 1) (thickness 0.15)) (justify mirror)))'
    b.append(plus % NU("jsttxt", ref))
    b.append(fprect(-2.9, -3.28, 2.9, 3.28, "B.CrtYd", 0.05))
    b.append(model(f"{PROJ3D}/jst_sh_2p.wrl", scale=(1, 1, 1)))
    return s + "\n".join(b) + "\n  )\n"

def fp_slide(ref, x, y, rot, path_uuid, pinnet):
    s = fp_header("kbd:SW_Slide_MSK12C02", ref, "PWR MSK-12C02", x, y, rot,
                  ref_at=(0, -3.2), path_uuid=path_uuid, val_at=(0, 3.6))
    b = []
    for n, px in [(1, -2.5), (2, 0.0), (3, 2.5)]:
        b.append(pad(n, "smd", "rect", px, 2.0, 0.7, 1.6,
                     '"F.Cu" "F.Paste" "F.Mask"', pinnet.get(n), rot=rot))
    for px in (-4.4, 4.4):
        b.append(f'    (pad "" smd rect (at {px:g} 0 {rot:g}) (size 1.2 2.4) '
                 f'(layers "F.Cu" "F.Paste" "F.Mask") (uuid "{NU("slm",ref,px)}"))')
    b.append(fprect(-4.5, -1.8, 4.5, 1.4, "F.Fab"))
    b.append(fpline(-4.5, -1.9, 4.5, -1.9, "F.SilkS"))
    b.append(fpline(0, -1.9, 0, -2.6, "F.SilkS"))
    b.append(fpline(-0.5, -2.2, 0, -2.6, "F.SilkS"))
    b.append(fpline(0.5, -2.2, 0, -2.6, "F.SilkS"))
    b.append(fprect(-5.3, -2.9, 5.3, 3.1, "F.CrtYd", 0.05))
    b.append(model(f"{PROJ3D}/slide_msk12c02.wrl", scale=(1, 1, 1)))
    return s + "\n".join(b) + "\n  )\n"

def fp_btn6mm(ref, val, x, y, rot, path_uuid, n1, n2, side="F"):
    layer = "B.Cu" if side == "B" else "F.Cu"
    s = fp_header("kbd:SW_PUSH_6mm_THT", ref, val, x, y, rot, layer=layer,
                  attr="through_hole", ref_at=(0, -4.6), path_uuid=path_uuid,
                  val_at=(0, 4.6))
    b = []
    for px in (-3.25, 3.25):
        b.append(f'    (pad "1" thru_hole circle (at {px:g} -2.25 {rot:g}) (size 2 2) (drill 1.05) '
                 f'(layers "*.Cu" "*.Mask") {net(n1)} (uuid "{NU("btn1",ref,px)}"))')
        b.append(f'    (pad "2" thru_hole circle (at {px:g} 2.25 {rot:g}) (size 2 2) (drill 1.05) '
                 f'(layers "*.Cu" "*.Mask") {net(n2)} (uuid "{NU("btn2",ref,px)}"))')
    # outline segments gapped around the pad field (keeps silk off pad copper)
    for (x1, y1, x2, y2) in ((-1.9, -3, 1.9, -3), (-1.9, 3, 1.9, 3),
                             (-3, -0.75, -3, 0.75), (3, -0.75, 3, 0.75)):
        b.append(fpline(x1, y1, x2, y2, side + ".SilkS", 0.15))
    b.append(fprect(-3.0, -3.0, 3.0, 3.0, side + ".Fab"))
    b.append(fprect(-4.4, -3.5, 4.4, 3.5, side + ".CrtYd", 0.05))
    b.append(model(f"{KICAD3D}/Button_Switch_THT.3dshapes/SW_PUSH_6mm.step"))
    return s + "\n".join(b) + "\n  )\n"

def fp_swd_header(ref, x, y, rot, path_uuid, n_swclk, n_gnd, n_swdio, side="F"):
    s = fp_header("kbd:SWD_HEADER_1x03", ref, "SWD_DEBUG", x, y, rot,
                  layer="B.Cu" if side == "B" else "F.Cu",
                  attr="through_hole", ref_at=(0, -3.5), path_uuid=path_uuid,
                  val_at=(0, 3.5))
    b = []
    pins = [(1, 2.54, n_swclk), (2, 0, n_gnd), (3, -2.54, n_swdio)]
    for num, py, n in pins:
        shape = "rect" if num == 1 else "circle"
        b.append(f'    (pad "{num}" thru_hole {shape} (at 0 {py:g} {_sr(side, rot):g}) (size 1.7 1.7) (drill 1.0) '
                 f'(layers "*.Cu" "*.Mask") {net(n)} (uuid "{NU("swd",ref,num)}"))')
    sk = _sl(side, "F.SilkS")
    b.append(fpline(-1.5, -3.81, 1.5, -3.81, sk))
    b.append(fpline(-1.5, 3.81, 1.5, 3.81, sk))
    b.append(fpline(-1.5, -3.81, -1.5, 3.81, sk))
    b.append(fpline(1.5, -3.81, 1.5, 3.81, sk))
    b.append(fprect(-1.3, -3.6, 1.3, 3.6, _sl(side, "F.Fab")))
    b.append(fprect(-2.2, -4.6, 2.2, 4.6, _sl(side, "F.CrtYd"), 0.05))
    return s + "\n".join(b) + "\n  )\n"

def fp_hole(ref, x, y):
    s = fp_header("kbd:MountingHole_M2", ref, "M2", x, y, 0,
                  attr="exclude_from_pos_files exclude_from_bom",
                  ref_at=(0, -2.8), val_at=(0, 2.8))
    b = [npth(0, 0, 2.4),
         f'    (fp_circle (center 0 0) (end 2.3 0) (stroke (width 0.15) (type solid)) (fill none) (layer "F.SilkS") (uuid "{U("holec",ref)}"))',
         f'    (fp_circle (center 0 0) (end 2.4 0) (stroke (width 0.05) (type solid)) (fill none) (layer "F.CrtYd") (uuid "{U("holecy",ref)}"))']
    return s + "\n".join(b) + "\n  )\n"

# ---- RP2040 (QFN-56, 7x7mm, 0.4mm pitch) -----------------------------------
def fp_rp2040(ref, x, y, path_uuid, pinnet, side="F", ep=5.0):
    s = fp_header("kbd:RP2040_QFN56", ref, "RP2040", x, y, 0,
                  layer="B.Cu" if side == "B" else "F.Cu",
                  ref_at=(0, -4.5), path_uuid=path_uuid, val_at=(0, 4.8))
    lay = _slayers(side, '"F.Cu" "F.Paste" "F.Mask"')
    b = []
    half_body = 3.5
    pad_len, pad_w = 0.6, 0.20
    pitch = 0.4
    n_side = 14
    offs = [(-((n_side - 1) / 2) + i) * pitch for i in range(n_side)]
    edge = half_body + pad_len / 2 - 0.15
    pin = 1
    for oy in offs:
        b.append(pad(pin, "smd", "rect", _sx(side, -edge), oy, pad_len, pad_w,
                     lay, pinnet.get(pin)))
        pin += 1
    for ox in offs:
        b.append(pad(pin, "smd", "rect", _sx(side, ox), edge, pad_w, pad_len,
                     lay, pinnet.get(pin)))
        pin += 1
    for oy in reversed(offs):
        b.append(pad(pin, "smd", "rect", _sx(side, edge), oy, pad_len, pad_w,
                     lay, pinnet.get(pin)))
        pin += 1
    for ox in reversed(offs):
        b.append(pad(pin, "smd", "rect", _sx(side, ox), -edge, pad_w, pad_len,
                     lay, pinnet.get(pin)))
        pin += 1
    # The exposed pad is parameterised because the RP2040 datasheet land
    # pattern uses 3.2 x 3.2mm; the main board shipped with 5.0 (kept as
    # the default so its regeneration stays byte-identical), but on the
    # mini the 5.0 oversize pinches the QFN's interior escape corridors to
    # 0.85mm (two tracks at 0.2 clearance) and provably strands three
    # south-face pins -- see the mini routing ledger, round 5.
    b.append(pad(57, "smd", "rect", 0, 0, ep, ep,
                 lay, pinnet.get(57), extra=" (zone_connect 2)"))
    b.append(fprect(-3.5, -3.5, 3.5, 3.5, _sl(side, "F.Fab")))
    b.append(fprect(-4.2, -4.2, 4.2, 4.2, _sl(side, "F.CrtYd"), 0.05))
    b.append(fpline(_sx(side, -3.9), -3.9, _sx(side, -3.2), -3.9,
                    _sl(side, "F.SilkS")))
    b.append(fpline(_sx(side, -3.9), -3.9, _sx(side, -3.9), -3.2,
                    _sl(side, "F.SilkS")))
    b.append(model(f"{KICAD3D}/Package_DFN_QFN.3dshapes/"
                    "QFN-56-1EP_7x7mm_P0.4mm_EP3.2x3.2mm.step", **_smodel(side)))
    return s + "\n".join(b) + "\n  )\n"

# ---- External QSPI NOR flash, small 8-pad USON-8 package -------------------
def fp_flash8(ref, x, y, rot, path_uuid, pinnet, side="F"):
    s = fp_header("kbd:FLASH_USON8", ref, "W25Q16JVUXIQ", x, y, rot,
                  layer="B.Cu" if side == "B" else "F.Cu",
                  ref_at=(0, -2.2), path_uuid=path_uuid, val_at=(0, 2.2))
    lay = _slayers(side, '"F.Cu" "F.Paste" "F.Mask"')
    b = []
    ys = [-0.75, -0.25, 0.25, 0.75]
    pad_len, pad_w = 0.45, 0.25
    pad_x = 1.275
    for i, py in enumerate(ys, start=1):
        b.append(pad(i, "smd", "rect", _sx(side, -pad_x), py, pad_len, pad_w,
                     lay, pinnet.get(i), rot=_sr(side, rot)))
    for i, py in enumerate(reversed(ys), start=5):
        b.append(pad(i, "smd", "rect", _sx(side, pad_x), py, pad_len, pad_w,
                     lay, pinnet.get(i), rot=_sr(side, rot)))
    b.append(fprect(-1.5, -1.0, 1.5, 1.0, _sl(side, "F.Fab")))
    b.append(fpline(_sx(side, -1.8), -1.15, _sx(side, -1.0), -1.15,
                    _sl(side, "F.SilkS")))
    b.append(fprect(-1.8, -1.3, 1.8, 1.3, _sl(side, "F.CrtYd"), 0.05))
    b.append(model(f"{KICAD3D}/Package_SON.3dshapes/"
                    "Winbond_USON-8-1EP_3x2mm_P0.5mm_EP0.2x1.6mm.step",
                   **_smodel(side)))
    return s + "\n".join(b) + "\n  )\n"

# ---- 2-pin crystal, small SMD (3.2x2.5mm) ----------------------------------
def fp_crystal_smd(ref, val, x, y, rot, path_uuid, n1, n2, side="F"):
    s = fp_header("kbd:XTAL_3225", ref, val, x, y, rot,
                  layer="B.Cu" if side == "B" else "F.Cu",
                  ref_at=(0, -2.0), path_uuid=path_uuid, val_at=(0, 2.0))
    lay = _slayers(side, '"F.Cu" "F.Paste" "F.Mask"')
    b = []
    b.append(pad(1, "smd", "rect", _sx(side, -1.3), 0, 1.0, 1.4,
                 lay, n1, rot=_sr(side, rot)))
    b.append(pad(2, "smd", "rect", _sx(side, 1.3), 0, 1.0, 1.4,
                 lay, n2, rot=_sr(side, rot)))
    b.append(fprect(-1.6, -1.25, 1.6, 1.25, _sl(side, "F.Fab")))
    b.append(fprect(-1.9, -1.55, 1.9, 1.55, _sl(side, "F.CrtYd"), 0.05))
    b.append(model(f"{KICAD3D}/Crystal.3dshapes/"
                    "Crystal_SMD_3225-4Pin_3.2x2.5mm.step", **_smodel(side)))
    return s + "\n".join(b) + "\n  )\n"

# ---- Raspberry Pi RM2 (Radio Module 2) -- 21-pad castellated, 1.5mm pitch -
# Pinout/dimensions transcribed unchanged from the sister project's
# RM2_PADS (itself from the official Raspberry Pi RM2 datasheet, Release 7,
# Table 2 "The function of each pin" and Figure 6 "PCB footprint"). Module
# body 14.5 x 16.5mm; RF keepout 18.5mm beyond one 14.5mm edge. Local -X is
# the antenna/blank edge; place with that side toward a real board edge so
# the keepout falls off the board. `rot` turns the whole module: KiCad maps
# local (lx, ly) to board (x + lx*cosR + ly*sinR, y - lx*sinR + ly*cosR), so
# R=270 sends local -X to board -Y (off the north edge) and R=90 sends it to
# board +Y (off the south edge).
RM2_PADS = [
    (1, -4.5, -7.25, None), (2, -3.0, -7.25, None), (3, -1.5, -7.25, "RM2_SCLK"),
    (4, 0.0, -7.25, None), (5, 1.5, -7.25, "RM2_DATA"), (6, 3.0, -7.25, "RM2_DOUT"),
    (7, 4.5, -7.25, None), (8, 8.25, -4.5, None), (9, 8.25, -3.0, "RM2_CS"),
    (10, 8.25, -1.5, "RM2_NIRQ"), (11, 8.25, 0.0, None), (12, 8.25, 1.5, "RM2_ON"),
    (13, 8.25, 3.0, "RM2_ON"), (14, 8.25, 4.5, "+3V3"), (15, 4.5, 7.25, None),
    (16, 3.0, 7.25, "+3V3"), (17, 1.5, 7.25, None), (18, 0.0, 7.25, None),
    (19, -1.5, 7.25, None), (20, -3.0, 7.25, None), (21, -4.5, 7.25, None),
]
RM2_GND_PINS = {1, 4, 7, 11, 15, 21}
assert len(RM2_PADS) == 21

def fp_rm2(ref, x, y, path_uuid, rot=0, ref_at=(-13.0, -7.0),
           val_at=(-13.0, 7.5), keepout_text=True):
    s = fp_header("kbd:RM2_RADIO_MODULE_2", ref, "RMC20452T", x, y, rot,
                  ref_at=ref_at, path_uuid=path_uuid, val_at=val_at)
    b = []
    for pin, px, py, default in RM2_PADS:
        n = "GND" if pin in RM2_GND_PINS else default
        b.append(pad(pin, "smd", "rect", px, py, 1.0, 1.0,
                     '"F.Cu" "F.Paste" "F.Mask"', n, rot=rot))
    b.append(fprect(-8.25, -7.25, 8.25, 7.25, "F.Fab"))
    b.append(fprect(-8.55, -7.55, 8.55, 7.55, "F.CrtYd", 0.05))
    b.append(fpline(-8.25, -7.25, -6.5, -7.25, "F.SilkS"))
    b.append(fpline(-8.25, 7.25, -6.5, 7.25, "F.SilkS"))
    b.append(fpline(-8.25, -7.25, -8.25, -5.5, "F.SilkS"))
    b.append(fpline(-8.25, 7.25, -8.25, 5.5, "F.SilkS"))
    # Marks the on-board half of the RF keepout. Pass keepout_text=False when
    # the module hangs off a board edge and the keepout is entirely off-board
    # -- there is nothing to mark, and the text would land past Edge.Cuts.
    if keepout_text:
        b.append(f'''    (fp_text user "RF KEEPOUT" (at -8.4 0 {(90 + rot) % 360:g}) (layer "F.SilkS") (uuid "{U('rm2txt',ref)}")
      (effects (font (size 1.0 1.0) (thickness 0.15))))''')
    return s + "\n".join(b) + "\n  )\n"

# ============================================================ SCHEMATIC ====
GRID = 1.27
def g(v):
    assert abs(v / GRID - round(v / GRID)) < 1e-6, f"off grid: {v}"
    return f"{v:g}"

FONT = "(effects (font (size 1.27 1.27)))"

# Rails that get a drawn power port instead of a text label. "up" = the
# usual arrow drawn above the connection point; "down" = the GND bars.
POWER_SYMS = [("GND", "down"), ("+3V3", "up"), ("VSYS", "up"),
              ("VBUS", "up"), ("BAT+", "up")]
POWER_NETS = {n for n, _ in POWER_SYMS}

def sch_wire(x1, y1, x2, y2):
    return (f'  (wire (pts (xy {g(x1)} {g(y1)}) (xy {g(x2)} {g(y2)})) '
            f'(stroke (width 0) (type default)) (uuid "{NU("w")}"))')

def sch_glabel(name, x, y, rot, shape="bidirectional"):
    just = {0: "left", 180: "right", 90: "left", 270: "right"}[rot]
    return f'''  (global_label "{name}" (shape {shape}) (at {g(x)} {g(y)} {rot}) (fields_autoplaced yes)
    (effects (font (size 1.27 1.27)) (justify {just}))
    (uuid "{NU("gl", name)}")
    (property "Intersheetrefs" "${{INTERSHEET_REFS}}" (at {g(x)} {g(y)} 0)
      (effects (font (size 1.27 1.27)) (hide yes)))
  )'''

def sch_nc(x, y):
    return f'  (no_connect (at {g(x)} {g(y)}) (uuid "{NU("nc")}"))'

def sch_text(txt, x, y, size=2.54):
    return (f'  (text "{txt}" (exclude_from_sim no) (at {g(x)} {g(y)} 0) '
            f'(effects (font (size {size} {size}) (thickness 0.3) bold) (justify left bottom)) (uuid "{NU("t")}"))')

def sym_pin(ptype, x, y, rot, name, number, length=2.54, hide=False):
    h = " hide" if hide else ""
    return f'''      (pin {ptype} line (at {g(x)} {g(y)} {rot}) (length {length:g}){h}
        (name "{name}" {FONT})
        (number "{number}" {FONT})
      )'''

# ---- library symbols -------------------------------------------------------
def lib_header(name, refpfx, value, hide_pin_names=True, hide_pin_numbers=False):
    pn = "(pin_numbers hide) " if hide_pin_numbers else ""
    pnames = "(pin_names (offset 0.254) hide)" if hide_pin_names else "(pin_names (offset 0.254))"
    return f'''    (symbol "kbd:{name}" {pn}{pnames} (exclude_from_sim no) (in_bom yes) (on_board yes)
      (property "Reference" "{refpfx}" (at 0 2.54 0) {FONT})
      (property "Value" "{value}" (at 0 -2.54 0) {FONT})
      (property "Footprint" "" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))
      (property "Datasheet" "~" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))
      (property "Description" "" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))
'''

def two_pin_sym(name, refpfx, value, body):
    s = lib_header(name, refpfx, value)
    s += f'      (symbol "{name}_0_1"\n{body}      )\n'
    s += f'      (symbol "{name}_1_1"\n'
    s += sym_pin("passive", -3.81, 0, 0, "1", "1", length=1.27) + "\n"
    s += sym_pin("passive", 3.81, 0, 180, "2", "2", length=1.27) + "\n"
    s += "      )\n    )\n"
    return s

def build_lib_symbols():
    L = []
    # --- switch ---
    body = ('        (circle (center -1.27 0) (radius 0.508) (stroke (width 0) (type default)) (fill (type none)))\n'
            '        (circle (center 1.27 0) (radius 0.508) (stroke (width 0) (type default)) (fill (type none)))\n'
            '        (polyline (pts (xy -1.27 0.254) (xy 1.905 2.286)) (stroke (width 0) (type default)) (fill (type none)))\n')
    s = lib_header("SW_Push", "SW", "SW_Push")
    s += f'      (symbol "SW_Push_0_1"\n{body}      )\n      (symbol "SW_Push_1_1"\n'
    s += sym_pin("passive", -2.54, 0, 0, "1", "1", length=1.27) + "\n"
    s += sym_pin("passive", 2.54, 0, 180, "2", "2", length=1.27) + "\n"
    s += "      )\n    )\n"
    L.append(s)
    # --- diode (pin1=K left, pin2=A right) ---
    body = ('        (polyline (pts (xy -1.27 1.27) (xy -1.27 -1.27)) (stroke (width 0.254) (type default)) (fill (type none)))\n'
            '        (polyline (pts (xy 1.27 1.27) (xy 1.27 -1.27) (xy -1.27 0) (xy 1.27 1.27)) (stroke (width 0.254) (type default)) (fill (type outline)))\n')
    L.append(two_pin_sym("D_kbd", "D", "1N4148W", body))
    # --- schottky ---
    body = ('        (polyline (pts (xy -1.27 1.27) (xy -1.27 -1.27)) (stroke (width 0.254) (type default)) (fill (type none)))\n'
            '        (polyline (pts (xy -1.27 1.27) (xy -1.905 1.27) (xy -1.905 0.635)) (stroke (width 0.254) (type default)) (fill (type none)))\n'
            '        (polyline (pts (xy 1.27 1.27) (xy 1.27 -1.27) (xy -1.27 0) (xy 1.27 1.27)) (stroke (width 0.254) (type default)) (fill (type outline)))\n')
    L.append(two_pin_sym("D_Schottky_kbd", "D", "B5819W", body))
    # --- R ---
    body = '        (rectangle (start -2.54 1.016) (end 2.54 -1.016) (stroke (width 0.254) (type default)) (fill (type none)))\n'
    L.append(two_pin_sym("R_kbd", "R", "R", body))
    # --- C ---
    body = ('        (polyline (pts (xy -0.508 1.905) (xy -0.508 -1.905)) (stroke (width 0.508) (type default)) (fill (type none)))\n'
            '        (polyline (pts (xy 0.508 1.905) (xy 0.508 -1.905)) (stroke (width 0.508) (type default)) (fill (type none)))\n')
    s = lib_header("C_kbd", "C", "C")
    s += f'      (symbol "C_kbd_0_1"\n{body}      )\n      (symbol "C_kbd_1_1"\n'
    s += sym_pin("passive", -3.81, 0, 0, "1", "1", length=3.302) + "\n"
    s += sym_pin("passive", 3.81, 0, 180, "2", "2", length=3.302) + "\n"
    s += "      )\n    )\n"
    L.append(s)
    # --- LED (pin1=K left) ---
    body = ('        (polyline (pts (xy -1.27 1.27) (xy -1.27 -1.27)) (stroke (width 0.254) (type default)) (fill (type none)))\n'
            '        (polyline (pts (xy 1.27 1.27) (xy 1.27 -1.27) (xy -1.27 0) (xy 1.27 1.27)) (stroke (width 0.254) (type default)) (fill (type outline)))\n'
            '        (polyline (pts (xy 0 2.54) (xy 1.016 3.556)) (stroke (width 0.1524) (type default)) (fill (type none)))\n')
    L.append(two_pin_sym("LED_kbd", "D", "LED", body))
    # --- SWD debug header (3-pin, 2.54mm) ---
    def simple_box_sym(name, refpfx, value, w, pins):
        top = max(p[2] for p in pins) + 2.54
        bot = min(p[2] for p in pins) - 2.54
        s = lib_header(name, refpfx, value)
        s += f'''      (symbol "{name}_0_1"
        (rectangle (start {g(-w/2)} {g(top)}) (end {g(w/2)} {g(bot)})
          (stroke (width 0.254) (type default)) (fill (type background)))
      )
      (symbol "{name}_1_1"
'''
        for (pt, x, y, rot, pn, num, hide) in pins:
            s += sym_pin(pt, x, y, rot, pn, num, hide=hide) + "\n"
        s += "      )\n    )\n"
        return s
    L.append(simple_box_sym("SWD_HEADER_kbd", "J", "SWD_DEBUG", 5.08, [
        ("passive", -5.08, 2.54, 0, "SWCLK", "1", False),
        ("passive", -5.08, 0, 0, "GND", "2", False),
        ("passive", -5.08, -2.54, 0, "SWDIO", "3", False),
    ]))

    def boxsym(name, refpfx, value, w, pinlist):
        s = lib_header(name, refpfx, value, hide_pin_names=False)
        top = max(p[2] for p in pinlist) + 2.54
        bot = min(p[2] for p in pinlist) - 2.54
        s += f'''      (symbol "{name}_0_1"
        (rectangle (start {g(-w/2)} {g(top)}) (end {g(w/2)} {g(bot)})
          (stroke (width 0.254) (type default)) (fill (type background)))
      )
      (symbol "{name}_1_1"
'''
        for (pt, x, yy, rot, pn, num) in pinlist:
            s += sym_pin(pt, x, yy, rot, pn, str(num)) + "\n"
        s += "      )\n    )\n"
        return s

    # --- RP2040 (QFN-56 chip-down) ---
    rp_pins = []
    left_half = RP2040_PINOUT[:28]
    right_half = RP2040_PINOUT[28:]
    y = 2.54 * (len(left_half) - 1) / 2
    for (num, label, _net) in left_half:
        rp_pins.append(("bidirectional", -15.24, y, 0, label, num))
        y -= 2.54
    y = 2.54 * (len(right_half) - 1) / 2
    for (num, label, _net) in right_half:
        rp_pins.append(("bidirectional", 15.24, y, 180, label, num))
        y -= 2.54
    rp_pins.append(("power_in", 0, -2.54 * (len(left_half) / 2) - 2.54, 90, "EPAD", RP2040_THERMAL_PAD))
    L.append(boxsym("RP2040", "U", "RP2040 (VERIFY pinout before fab)", 30.48, rp_pins))

    # --- external QSPI flash ---
    L.append(boxsym("FLASH_QSPI", "U", "W25Q16JVUXIQ", 15.24, [
        ("passive", -10.16, 3.81, 0, "CS", 1),
        ("passive", -10.16, 1.27, 0, "DO/IO1", 2),
        ("passive", -10.16, -1.27, 0, "WP/IO2", 3),
        ("power_in", -10.16, -3.81, 0, "GND", 4),
        ("passive", 10.16, -3.81, 180, "DI/IO0", 5),
        ("passive", 10.16, -1.27, 180, "CLK", 6),
        ("passive", 10.16, 1.27, 180, "HOLD/IO3", 7),
        ("power_in", 10.16, 3.81, 180, "VCC", 8)]))

    # --- 2-pin crystal ---
    body = ('        (rectangle (start -2.032 1.27) (end 2.032 -1.27) '
            '(stroke (width 0.254) (type default)) (fill (type none)))\n')
    L.append(two_pin_sym("XTAL", "Y", "12MHz", body))

    # --- Raspberry Pi RM2 wireless module ---
    L.append(boxsym("RM2_MODULE", "U", "RMC20452T", 17.78, [
        ("input", -10.16, 6.35, 0, "SCLK", 3),
        ("bidirectional", -10.16, 3.81, 0, "DATA_IN", 5),
        ("output", -10.16, 1.27, 0, "DATA_OUT", 6),
        ("input", -10.16, -1.27, 0, "CS#", 9),
        ("output", -10.16, -3.81, 0, "nIRQ", 10),
        ("input", -10.16, -6.35, 0, "WL_ON", 12),
        ("input", 10.16, 6.35, 180, "BT_ON", 13),
        ("power_in", 10.16, 3.81, 180, "VDDIO", 14),
        ("power_in", 10.16, 1.27, 180, "VIN", 16),
        ("power_in", 0, -8.89, 90, "GND", 1)]))

    # --- MCP73831 (SOT-23-5) ---
    L.append(boxsym("MCP73831", "U", "MCP73831-2ACI/OT", 15.24, [
        ("power_in", -10.16, 2.54, 0, "VDD", 4),
        ("power_in", -10.16, -2.54, 0, "VSS", 2),
        ("power_out", 10.16, 2.54, 180, "VBAT", 3),
        ("open_collector", 10.16, 0, 180, "STAT", 1),
        ("passive", 10.16, -2.54, 180, "PROG", 5)]))
    # --- AP2112K-3.3 ---
    L.append(boxsym("AP2112K-3.3", "U", "AP2112K-3.3", 15.24, [
        ("power_in", -10.16, 2.54, 0, "VIN", 1),
        ("input", -10.16, 0, 0, "EN", 3),
        ("power_in", -10.16, -2.54, 0, "GND", 2),
        ("power_out", 10.16, 2.54, 180, "VOUT", 5),
        ("no_connect", 10.16, -2.54, 180, "NC", 4)]))
    # --- P-MOSFET DMG3415U ---
    L.append(boxsym("Q_PMOS_GSD", "Q", "DMG3415U", 10.16, [
        ("input", -7.62, 0, 0, "G", 1),
        ("passive", 0, 5.08, 270, "S", 2),
        ("passive", 0, -5.08, 90, "D", 3)]))
    # --- USBLC6-2SC6 ---
    L.append(boxsym("USBLC6-2SC6", "U", "USBLC6-2SC6", 12.7, [
        ("passive", -8.89, 2.54, 0, "IO1", 1),
        ("power_in", -8.89, 0, 0, "GND", 2),
        ("passive", -8.89, -2.54, 0, "IO2", 3),
        ("passive", 8.89, 2.54, 180, "IO2", 4),
        ("power_in", 8.89, 0, 180, "VBUS", 5),
        ("passive", 8.89, -2.54, 180, "IO1", 6)]))
    # --- USB-C connector ---
    upins = [("passive", 13.97, 12.7, 180, "VBUS", "A4"),
             ("passive", 13.97, 10.16, 180, "VBUS", "B9"),
             ("passive", 13.97, 7.62, 180, "VBUS", "A9"),
             ("passive", 13.97, 5.08, 180, "VBUS", "B4"),
             ("passive", 13.97, 1.27, 180, "CC1", "A5"),
             ("passive", 13.97, -1.27, 180, "CC2", "B5"),
             ("passive", 13.97, -5.08, 180, "D+", "A6"),
             ("passive", 13.97, -7.62, 180, "D+", "B6"),
             ("passive", 13.97, -10.16, 180, "D-", "A7"),
             ("passive", 13.97, -12.7, 180, "D-", "B7"),
             ("no_connect", 13.97, -16.51, 180, "SBU1", "A8"),
             ("no_connect", 13.97, -19.05, 180, "SBU2", "B8"),
             ("passive", -13.97, -16.51, 0, "GND", "A1"),
             ("passive", -13.97, -19.05, 0, "GND", "B1"),
             ("passive", -13.97, -21.59, 0, "GND", "A12"),
             ("passive", -13.97, -24.13, 0, "GND", "B12"),
             ("passive", -13.97, -26.67, 0, "SHIELD", "S1")]
    s = lib_header("USB_C_16P", "J", "TYPE-C-31-M-12", hide_pin_names=False)
    s += '''      (symbol "USB_C_16P_0_1"
        (rectangle (start -11.43 15.24) (end 11.43 -29.21)
          (stroke (width 0.254) (type default)) (fill (type background)))
      )
      (symbol "USB_C_16P_1_1"
'''
    for (pt, x, yy, rot, pn, num) in upins:
        s += sym_pin(pt, x, yy, rot, pn, num) + "\n"
    s += "      )\n    )\n"
    L.append(s)
    # --- SPDT slide switch ---
    s = lib_header("SW_SPDT_Slide", "SW", "MSK-12C02")
    s += '''      (symbol "SW_SPDT_Slide_0_1"
        (circle (center -2.032 0) (radius 0.508) (stroke (width 0) (type default)) (fill (type none)))
        (circle (center 2.032 1.27) (radius 0.508) (stroke (width 0) (type default)) (fill (type none)))
        (circle (center 2.032 -1.27) (radius 0.508) (stroke (width 0) (type default)) (fill (type none)))
        (polyline (pts (xy -1.524 0) (xy 1.524 1.016)) (stroke (width 0.254) (type default)) (fill (type none)))
      )
      (symbol "SW_SPDT_Slide_1_1"
'''
    s += sym_pin("passive", 5.08, 1.27, 180, "A", "1", length=2.54) + "\n"
    s += sym_pin("passive", -5.08, 0, 0, "C", "2", length=2.54) + "\n"
    s += sym_pin("passive", 5.08, -1.27, 180, "B", "3", length=2.54) + "\n"
    s += "      )\n    )\n"
    L.append(s)

    # --- battery connector -------------------------------------------
    # A real 2-pin connector symbol. J2 previously borrowed the resistor
    # symbol as a stand-in, which read as "there is a resistor here".
    L.append(boxsym("Conn_Battery", "J", "JST-SH-2 SM02B", 10.16, [
        ("passive", 7.62, 2.54, 180, "BAT+", 1),
        ("passive", 7.62, -2.54, 180, "BAT-", 2)]))

    # --- power ports --------------------------------------------------
    # These replace the sea of GND/+3V3/VSYS/VBUS/BAT+ global labels: 41%
    # of every label on the old sheet was a power rail. KiCad resolves a
    # power port by the NAME OF ITS HIDDEN POWER PIN, so the symbol name,
    # the Value property and the pin name are deliberately kept identical
    # -- change one without the others and the net silently splits.
    for pname, updown in POWER_SYMS:
        if updown == "up":
            body = ('        (polyline (pts (xy 0 0) (xy 0 2.54)) (stroke (width 0) (type default)) (fill (type none)))\n'
                    '        (polyline (pts (xy -0.762 1.27) (xy 0 2.54)) (stroke (width 0) (type default)) (fill (type none)))\n'
                    '        (polyline (pts (xy 0 2.54) (xy 0.762 1.27)) (stroke (width 0) (type default)) (fill (type none)))\n')
            prot, vy = 90, 3.81
        else:
            body = ('        (polyline (pts (xy 0 0) (xy 0 -1.27) (xy 1.27 -1.27) (xy 0 -2.54) '
                    '(xy -1.27 -1.27) (xy 0 -1.27)) (stroke (width 0) (type default)) (fill (type none)))\n')
            prot, vy = 270, -3.81
        L.append(
            f'    (symbol "kbd:{pname}" (power) (pin_names (offset 0)) (exclude_from_sim no) (in_bom no) (on_board yes)\n'
            f'      (property "Reference" "#PWR" (at 0 -6.35 0) (effects (font (size 1.27 1.27)) (hide yes)))\n'
            f'      (property "Value" "{pname}" (at 0 {vy:g} 0) {FONT})\n'
            f'      (property "Footprint" "" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))\n'
            f'      (property "Datasheet" "" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))\n'
            f'      (property "Description" "" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))\n'
            f'      (symbol "{pname}_0_1"\n{body}      )\n'
            f'      (symbol "{pname}_1_1"\n'
            f'        (pin power_in line (at 0 0 {prot}) (length 1.27) hide\n'
            f'          (name "{pname}" {FONT})\n'
            f'          (number "1" {FONT})\n'
            f'        )\n'
            f'      )\n    )\n')
    return "\n".join(L)

# ---- schematic symbol instance ---------------------------------------------
def sym_inst(lib, ref, val, x, y, rot, pin_nums, footprint="", props=None):
    rr = f" {rot}"
    pins = "\n".join(f'    (pin "{n}" (uuid "{NU("ipin", ref, n)}"))' for n in pin_nums)
    extra = "".join(
        f'\n    (property "{k}" "{v}" (at {g(x)} {g(y)} 0) '
        f'(effects (font (size 1.27 1.27)) (hide yes)))'
        for k, v in (props or {}).items())
    return f'''  (symbol (lib_id "kbd:{lib}") (at {g(x)} {g(y)}{rr}) (unit 1)
    (exclude_from_sim no) (in_bom yes) (on_board yes) (dnp no) (fields_autoplaced yes)
    (uuid "{U("sym", ref)}")
    (property "Reference" "{ref}" (at {g(x)} {g(y - 5.08)} 0) {FONT})
    (property "Value" "{val}" (at {g(x)} {g(y + 5.08)} 0) {FONT})
    (property "Footprint" "{footprint}" (at {g(x)} {g(y)} 0) (effects (font (size 1.27 1.27)) (hide yes)))
    (property "Datasheet" "~" (at {g(x)} {g(y)} 0) (effects (font (size 1.27 1.27)) (hide yes)))
    (property "Description" "" (at {g(x)} {g(y)} 0) (effects (font (size 1.27 1.27)) (hide yes))){extra}
{pins}
  )'''

def sch_frame(name, x0, y0, x1, y1):
    """Dashed group box around a functional block, mirroring the PCB's
    Cmts.User blocks so the two documents read the same way."""
    return (f'  (rectangle (start {g(x0)} {g(y0)}) (end {g(x1)} {g(y1)})\n'
            f'    (stroke (width 0.254) (type dash)) (fill (type none))\n'
            f'    (uuid "{NU("frame", name)}"))')

_pwr_ctr = [0]
def power_inst(net, x, y):
    """Place a power port. Its (hidden) pin sits at the symbol origin, so
    the placement coordinate IS the electrical connection point."""
    _pwr_ctr[0] += 1
    ref = f"#PWR{_pwr_ctr[0]:03d}"
    down = net == "GND"
    vy = y + 3.81 if down else y - 3.81
    return f'''  (symbol (lib_id "kbd:{net}") (at {g(x)} {g(y)} 0) (unit 1)
    (exclude_from_sim no) (in_bom no) (on_board yes) (dnp no) (fields_autoplaced yes)
    (uuid "{NU("pwrsym", ref)}")
    (property "Reference" "{ref}" (at {g(x)} {g(y)} 0) (effects (font (size 1.27 1.27)) (hide yes)))
    (property "Value" "{net}" (at {g(x)} {g(vy)} 0) {FONT})
    (property "Footprint" "" (at {g(x)} {g(y)} 0) (effects (font (size 1.27 1.27)) (hide yes)))
    (property "Datasheet" "" (at {g(x)} {g(y)} 0) (effects (font (size 1.27 1.27)) (hide yes)))
    (pin "1" (uuid "{NU("pwrpin", ref)}"))
  )'''


# Sheet floorplan -- deliberately the same seven groupings as the PCB.
SCH_BLOCKS = [
    ("KEY MATRIX  4x4  (COL2ROW, one 1N4148W per key)", 12.7,  17.78, 179.07, 107.95),
    ("RP2040  U1",                                     190.5,  53.34, 302.26, 163.83),
    ("RP2040 SUPPORT  (flash, crystal, decoupling)",   311.15, 17.78, 452.12, 163.83),
    ("WIRELESS  (RM2 module, gSPI)",                   464.82, 17.78, 581.66, 130.81),
    ("POWER  (mux, LDO, on/off, VBAT sense)",          190.5, 177.80, 302.26, 320.04),
    ("USB-C + CHARGER + BATTERY",                       12.7, 121.92, 179.07, 320.04),
    ("DEBUG + STATUS LED",                             311.15, 177.80, 452.12, 266.70),
]


def build_schematic():
    parts, labels, wires, ncs, texts, frames = [], [], [], [], [], []
    _pwr_ctr[0] = 0

    for name, x0, y0, x1, y1 in SCH_BLOCKS:
        frames.append(sch_frame(name, x0, y0, x1, y1))
        texts.append(sch_text(name, x0, y0 - 1.27, 3.0))

    def attach(net, px, py, side):
        """Connect the pin at (px,py) to `net`.

        Power rails get a real power port on a 2.54mm stub in direction
        `side`; every other net keeps a global label AT the pin. Labels
        are only used for signals that genuinely leave their block --
        drawing those as wires across the sheet would be far less
        readable, which is why a good schematic mixes both.
        """
        if net in POWER_NETS:
            dx, dy = {"L": (-2.54, 0), "R": (2.54, 0),
                      "U": (0, -2.54), "D": (0, 2.54)}[side]
            wires.append(sch_wire(px, py, px + dx, py + dy))
            parts.append(power_inst(net, px + dx, py + dy))
        else:
            labels.append(sch_glabel(
                net, px, py, {"L": 180, "R": 0, "U": 270, "D": 90}[side]))

    def two_pin(ref, lib, val, x, y, n_left, n_right, fp, pin_x=3.81):
        parts.append(sym_inst(lib, ref, val, x, y, 0, ["1", "2"], fp))
        attach(n_left, x - pin_x, y, "L")
        attach(n_right, x + pin_x, y, "R")

    R_ = "kbd:RC_0603"
    C_ = "kbd:RC_0603"

    # ================================================ KEY MATRIX =====
    for i, (r, c) in enumerate(KEYS):
        xo = 20.32 + c * 38.1
        yo = 30.48 + r * 17.78
        sock_note = ("Hot-swap socket (soldered, PCB assembly). A Gateron "
                     "KS-33 switch + keycap plug in and are ordered "
                     "separately -- keyboard vendors, not on DigiKey.")
        labels.append(sch_glabel(f"COL{c}", xo, yo, 180))
        wires.append(sch_wire(xo, yo, xo + 2.54, yo))
        parts.append(sym_inst("SW_Push", f"SW{i+1}", "KS-2P02B01-02",
                              xo + 5.08, yo, 180, ["1", "2"],
                              "kbd:SW_Gateron_KS33_HS",
                              props={"MPN": "KS-2P02B01-02",
                                     "Manufacturer": "Gateron",
                                     "BOM Comments": sock_note}))
        wires.append(sch_wire(xo + 7.62, yo, xo + 10.16, yo))
        parts.append(sym_inst("D_kbd", f"D{i+1}", "1N4148W", xo + 13.97, yo,
                              180, ["1", "2"], "kbd:D_SOD-123_Back"))
        labels.append(sch_glabel(f"ROW{r}", xo + 17.78, yo, 0))

    # ================================================ RP2040 U1 ======
    mx, my = 246.38, 106.68
    rp_pin_nums = [str(n) for (n, _l, _net) in RP2040_PINOUT] + [str(RP2040_THERMAL_PAD)]
    parts.append(sym_inst("RP2040", "U1", "RP2040", mx, my, 0, rp_pin_nums, "kbd:RP2040_QFN56"))
    left_half, right_half = RP2040_PINOUT[:28], RP2040_PINOUT[28:]
    # KiCad symbol pin Y is authored Y-up while the sheet is Y-down, so a
    # symbol at rot=0 puts pin (lx,ly) at (cx+lx, cy-ly). Getting this
    # sign wrong is exactly how labels end up floating near, but not on,
    # their pins -- silently disconnected despite looking right.
    y0 = 2.54 * (len(left_half) - 1) / 2
    for i, (num, label, netname) in enumerate(left_half):
        py = my - (y0 - i * 2.54)
        if netname is None:
            ncs.append(sch_nc(mx - 15.24, py))
        else:
            attach(netname, mx - 15.24, py, "L")
    y0 = 2.54 * (len(right_half) - 1) / 2
    for i, (num, label, netname) in enumerate(right_half):
        py = my - (y0 - i * 2.54)
        if netname is None:
            ncs.append(sch_nc(mx + 15.24, py))
        else:
            attach(netname, mx + 15.24, py, "R")
    attach("GND", mx, my + 2.54 * (len(left_half) / 2) + 2.54, "D")   # exposed pad

    # ================================================ RP2040 SUPPORT =
    # QSPI flash
    fx, fy = 356.87, 40.64
    parts.append(sym_inst("FLASH_QSPI", "U5", "W25Q16JVUXIQ", fx, fy, 0,
                          ["1", "2", "3", "4", "5", "6", "7", "8"], "kbd:FLASH_USON8"))
    for lx, ly, net in [(-10.16, 3.81, "QSPI_SS"), (-10.16, 1.27, "QSPI_SD1"),
                        (-10.16, -1.27, "QSPI_SD2"), (-10.16, -3.81, "GND")]:
        attach(net, fx + lx, fy - ly, "L")
    for lx, ly, net in [(10.16, -3.81, "QSPI_SD0"), (10.16, -1.27, "QSPI_SCLK"),
                        (10.16, 1.27, "QSPI_SD3"), (10.16, 3.81, "+3V3")]:
        attach(net, fx + lx, fy - ly, "R")
    two_pin("C22", "C_kbd", "100n", 419.1, 30.48, "+3V3", "GND", C_)
    # 12MHz crystal + load caps
    parts.append(sym_inst("XTAL", "Y1", "12MHz", 356.87, 63.5, 0, ["1", "2"], "kbd:XTAL_3225"))
    attach("XIN", 353.06, 63.5, "L")
    attach("XOUT", 360.68, 63.5, "R")
    two_pin("C20", "C_kbd", "18p", 419.1, 60.96, "XIN", "GND", C_)
    two_pin("C21", "C_kbd", "18p", 419.1, 71.12, "XOUT", "GND", C_)
    texts.append(sch_text("Core supply: on-chip regulator is LINEAR (VREG_VIN -> VREG_VOUT -> DVDD), "
                          "no external inductor. One 100nF per IOVDD pin.", 316.23, 78.74, 2.0))
    decoup = [("C11", "1u", "DVDD", "GND"), ("C12", "100n", "DVDD", "GND"),
              ("C13", "100n", "DVDD", "GND"), ("C10", "1u", "VREG_VIN", "GND"),
              ("C7", "10u", "+3V3", "GND"), ("C14", "100n", "+3V3", "GND"),
              ("C15", "100n", "+3V3", "GND"), ("C16", "100n", "+3V3", "GND"),
              ("C17", "100n", "+3V3", "GND"), ("C18", "100n", "+3V3", "GND"),
              ("C19", "100n", "+3V3", "GND"), ("FB1", "ferrite", "+3V3", "ADC_AVDD"),
              ("C6", "100n", "ADC_AVDD", "GND"), ("R8", "1k", "RUN", "+3V3"),
              ("C9", "100n", "RUN", "GND")]
    for idx, (ref, val, n1, n2) in enumerate(decoup):
        col, row = idx // 8, idx % 8
        lib = "R_kbd" if ref in ("R8", "FB1") else "C_kbd"
        two_pin(ref, lib, val, 356.87 + col * 62.23, 88.9 + row * 8.89, n1, n2, R_)

    # ================================================ WIRELESS =======
    wx, wy = 508.0, 63.5
    texts.append(sch_text("gSPI on the Pico W default GPIOs (23/24/25/29) so the "
                          "pico-sdk cyw43 driver works unmodified.", 469.9, 27.94, 2.0))
    parts.append(sym_inst("RM2_MODULE", "U6", "RMC20452T", wx, wy, 0,
                          ["3", "5", "6", "9", "10", "12", "13", "14", "16", "1"],
                          "kbd:RM2_RADIO_MODULE_2"))
    for ly, net in [(6.35, "RM2_SCLK"), (3.81, "RM2_DATA"), (1.27, "RM2_DOUT"),
                    (-1.27, "RM2_CS"), (-3.81, "RM2_NIRQ"), (-6.35, "RM2_ON")]:
        attach(net, wx - 10.16, wy - ly, "L")
    for ly, net in [(6.35, "RM2_ON"), (3.81, "+3V3"), (1.27, "+3V3")]:
        attach(net, wx + 10.16, wy - ly, "R")
    attach("GND", wx, wy + 8.89, "D")
    texts.append(sch_text("R10/R11 isolate the shared data/nIRQ line (RM2 datasheet Table 2)",
                          469.9, 93.98, 2.0))
    two_pin("R10", "R_kbd", "470", 508.0, 101.6, "RM2_DATA", "RM2_DOUT", R_)
    two_pin("R11", "R_kbd", "10k", 508.0, 111.76, "RM2_DATA", "RM2_NIRQ", R_)

    # ================================================ POWER ==========
    texts.append(sch_text("VBUS -o|>-+- VSYS  <- BAT+ via P-FET;  VSYS -> LDO -> +3V3, "
                          "gated by the slide switch (true off).", 195.58, 184.15, 2.0))
    two_pin("D17", "D_Schottky_kbd", "B5819W", 236.22, 194.31, "VSYS", "VBUS",
            "kbd:D_SOD-123_Back")
    qx, qy = 236.22, 218.44
    parts.append(sym_inst("Q_PMOS_GSD", "Q1", "DMG3415U", qx, qy, 0, ["1", "2", "3"], "kbd:SOT-23"))
    attach("VBUS", qx - 7.62, qy, "L")
    attach("BAT+", qx, qy - 5.08, "U")
    attach("VSYS", qx, qy + 5.08, "D")
    lx, ly_ = 236.22, 246.38
    parts.append(sym_inst("AP2112K-3.3", "U3", "AP2112K-3.3", lx, ly_, 0,
                          ["1", "2", "3", "4", "5"], "kbd:SOT-23-5"))
    attach("VSYS", lx - 10.16, ly_ - 2.54, "L")
    attach("EN_LDO", lx - 10.16, ly_, "L")
    attach("GND", lx - 10.16, ly_ + 2.54, "L")
    attach("+3V3", lx + 10.16, ly_ - 2.54, "R")
    ncs.append(sch_nc(lx + 10.16, ly_ + 2.54))
    two_pin("C3", "C_kbd", "1u", 279.4, 246.38, "VSYS", "GND", C_)
    two_pin("C4", "C_kbd", "10u", 279.4, 256.54, "+3V3", "GND", C_)
    sx, sy = 236.22, 275.59
    parts.append(sym_inst("SW_SPDT_Slide", "SW17", "PWR MSK-12C02", sx, sy, 0,
                          ["1", "2", "3"], "kbd:SW_Slide_MSK12C02"))
    attach("EN_LDO", sx - 5.08, sy, "L")
    attach("VSYS", sx + 5.08, sy - 1.27, "R")
    attach("GND", sx + 5.08, sy + 1.27, "R")
    two_pin("R5", "R_kbd", "100k", 279.4, 275.59, "EN_LDO", "GND", R_)
    texts.append(sch_text("VBAT sense: 1M/1M divider into GPIO26/ADC0", 195.58, 292.1, 2.0))
    two_pin("R6", "R_kbd", "1M", 236.22, 299.72, "BAT+", "VBAT_SENSE", R_)
    two_pin("R7", "R_kbd", "1M", 236.22, 309.88, "VBAT_SENSE", "GND", R_)
    two_pin("C5", "C_kbd", "100n", 279.4, 309.88, "VBAT_SENSE", "GND", C_)

    # ================================================ USB + CHARGER ==
    ux, uy = 60.96, 168.91
    parts.append(sym_inst("USB_C_16P", "J1", "TYPE-C-31-M-12", ux, uy, 0,
                          ["A1", "A4", "A5", "A6", "A7", "A8", "A9", "A12",
                           "B1", "B4", "B5", "B6", "B7", "B8", "B9", "B12", "S1"],
                          "kbd:USB_C_Receptacle_HRO_TYPE-C-31-M-12"))
    for ly, net in [(12.7, "VBUS"), (10.16, "VBUS"), (7.62, "VBUS"), (5.08, "VBUS"),
                    (1.27, "CC1"), (-1.27, "CC2"), (-5.08, "USB_DP"), (-7.62, "USB_DP"),
                    (-10.16, "USB_DM"), (-12.7, "USB_DM")]:
        attach(net, ux + 13.97, uy - ly, "R")
    ncs.append(sch_nc(ux + 13.97, uy + 16.51))
    ncs.append(sch_nc(ux + 13.97, uy + 19.05))
    for ly in (-16.51, -19.05, -21.59, -24.13, -26.67):
        attach("GND", ux - 13.97, uy - ly, "L")
    two_pin("R1", "R_kbd", "5.1k", 118.11, 167.64, "CC1", "GND", R_)
    two_pin("R2", "R_kbd", "5.1k", 118.11, 177.8, "CC2", "GND", R_)
    ex, ey = 60.96, 219.71
    parts.append(sym_inst("USBLC6-2SC6", "U4", "USBLC6-2SC6", ex, ey, 0,
                          ["1", "2", "3", "4", "5", "6"], "kbd:SOT-23-6"))
    attach("USB_DM", ex - 8.89, ey - 2.54, "L")
    attach("GND", ex - 8.89, ey, "L")
    attach("USB_DP", ex - 8.89, ey + 2.54, "L")
    attach("USB_DP", ex + 8.89, ey - 2.54, "R")
    attach("VBUS", ex + 8.89, ey, "R")
    attach("USB_DM", ex + 8.89, ey + 2.54, "R")
    texts.append(sch_text("Li-ion charger, 150mA / ~1C for a 150mAh cell (6.8k PROG). "
                          "Charging works with the power switch OFF -- the charger "
                          "sits before the switch.",
                          17.78, 240.03, 2.0))
    cx, cy = 60.96, 254.0
    parts.append(sym_inst("MCP73831", "U2", "MCP73831-2ACI/OT", cx, cy, 0,
                          ["1", "2", "3", "4", "5"], "kbd:SOT-23-5"))
    attach("VBUS", cx - 10.16, cy - 2.54, "L")
    attach("GND", cx - 10.16, cy + 2.54, "L")
    attach("BAT+", cx + 10.16, cy - 2.54, "R")
    attach("STAT", cx + 10.16, cy, "R")
    attach("PROG", cx + 10.16, cy + 2.54, "R")
    two_pin("R3", "R_kbd", "6.8k", 118.11, 256.54, "PROG", "GND", R_)
    two_pin("C1", "C_kbd", "4.7u", 118.11, 266.7, "VBUS", "GND", C_)
    two_pin("C2", "C_kbd", "4.7u", 118.11, 276.86, "BAT+", "GND", C_)
    two_pin("R4", "R_kbd", "1k", 60.96, 289.56, "VBUS", "LED_A", R_)
    # LED1 anode = LED_A (fed from VBUS through R4); cathode = STAT, which
    # the MCP73831 pulls low while charging.
    two_pin("LED1", "LED_kbd", "CHG", 118.11, 289.56, "STAT", "LED_A", "kbd:LED_0603")
    jx, jy = 60.96, 306.07
    parts.append(sym_inst("Conn_Battery", "J2", "JST-SH-2 SM02B", jx, jy, 0,
                          ["1", "2"], "kbd:JST_SH_SM02B_2pin_Back"))
    attach("BAT+", jx + 7.62, jy - 2.54, "R")
    attach("GND", jx + 7.62, jy + 2.54, "R")

    # ================================================ DEBUG + LED ====
    texts.append(sch_text("SWD header is placed but NOT routed on the PCB -- route by hand.",
                          316.23, 184.15, 2.0))
    dx_, dy_ = 356.87, 200.66
    parts.append(sym_inst("SWD_HEADER_kbd", "J3", "SWD_DEBUG", dx_, dy_, 0,
                          ["1", "2", "3"], "kbd:SWD_HEADER_1x03"))
    attach("SWCLK", dx_ - 5.08, dy_ - 2.54, "L")
    attach("GND", dx_ - 5.08, dy_, "L")
    attach("SWDIO", dx_ - 5.08, dy_ + 2.54, "L")
    parts.append(sym_inst("SW_Push", "SW18", "RESET", dx_, 226.06, 0, ["1", "2"],
                          "kbd:SW_PUSH_6mm_THT"))
    attach("RUN", dx_ - 2.54, 226.06, "L")
    attach("GND", dx_ + 2.54, 226.06, "R")
    parts.append(sym_inst("SW_Push", "SW19", "BOOTSEL (VERIFY)", dx_, 238.76, 0, ["1", "2"],
                          "kbd:SW_PUSH_6mm_THT"))
    attach("BOOTSEL", dx_ - 2.54, 238.76, "L")
    attach("GND", dx_ + 2.54, 238.76, "R")
    two_pin("R9", "R_kbd", "330", 419.1, 238.76, "BOOTSEL", "QSPI_SS", R_)
    # LED2: anode driven from GPIO8 through R12, cathode to GND. The old
    # sheet had this backwards (anode on GND), which could never light.
    two_pin("R12", "R_kbd", "330", 419.1, 254.0, "STATUS_LED", "LED2_A", R_)
    two_pin("LED2", "LED_kbd", "STATUS", 356.87, 254.0, "GND", "LED2_A", "kbd:LED_0603")

    texts.append(sch_text("GPIO map:  ROW0-3 = GPIO0-3   COL0-3 = GPIO4-7   "
                          "STATUS_LED = GPIO8   VBAT_SENSE = GPIO26/ADC0   "
                          "gSPI (RM2) = GPIO23/24/25/29   BOOTSEL+RESET = USB bootloader",
                          12.7, 331.47, 2.2))

    body = "\n".join(texts + frames + [p for p in parts if p] + wires + labels + ncs)
    return f'''(kicad_sch (version 20231120) (generator "eeschema") (generator_version "8.0")
  (uuid "{ROOT_UUID}")
  (paper "A2")
  (title_block
    (title "SMK Macro Pad -- 4x4, RP2040 + Raspberry Pi RM2 wireless")
    (company "")
    (rev "A")
    (comment 1 "RP2040 chip-down + RM2 wireless module (VERIFY before fab), Li-ion, hot-swap Gateron KS-33")
  )
  (lib_symbols
{build_lib_symbols()}  )
{body}
  (sheet_instances (path "/" (page "1")))
)
'''

# ============================================================ PCB ==========
BOARD = dict(x1=0.0, y1=0.0, x2=120.0, y2=100.0)

def build_pcb():
    fps = []

    # ================================================================
    # FLOORPLAN -- seven labelled functional blocks, packed to keep the
    # board small. Each block is (name, x0, y0, x1, y1); build_blocks()
    # draws it on Cmts.User, a DOCUMENTATION layer, so the grouping is
    # visible in the editor without adding copper, silkscreen or fab
    # output (and therefore without a single new DRC violation).
    # check_blocks() then asserts blocks never overlap and every
    # footprint lands inside exactly one of them.
    #
    # PACKING NOTES -- what actually sets the board size:
    #   * The 4x4 matrix is immovable: 19.05mm key pitch is mechanical,
    #     so it is a fixed ~75 x 73mm rectangle and dominates the board.
    #     Everything else is fitted around it, not the other way round.
    #   * The RM2's antenna keepout (18.5 x 14.5mm of mandated-empty
    #     board) must point off a real edge, and the module+keepout
    #     strip is 35mm long, so wireless has to sit on the west edge
    #     in the band below the matrix -- the only west-edge run tall
    #     enough for it.
    #   * USB-C and the power slide switch need board edges too (north
    #     and east respectively).
    #   * The x81.5-88 channel between the matrix and the east column
    #     is left deliberately: it carries the matrix->MCU fanout and
    #     hosts two mounting holes, so it is working space, not waste.
    # Result: 120 x 100mm at ~75% block coverage, down from 190 x 110
    # at 52% -- a 43% smaller board for the same circuit.
    # ================================================================
    BLOCKS = [
        ("WIRELESS -- RM2 module (gSPI)",         17.0,  80.5,  44.0,  97.0),
        ("4x4 KEY MATRIX -- COL2ROW",              6.0,   7.0,  81.5,  80.5),
        ("USB-C + ESD",                           91.0,   0.4, 118.5,  12.0),
        ("RP2040 CORE -- flash, xtal, decoupl.",  88.0,  13.0, 117.0,  41.0),
        ("POWER -- mux, LDO, switch, VBAT sense", 88.0,  44.0, 119.5,  70.0),
        ("CHARGER + INDICATORS + BATTERY",        88.0,  75.0, 117.0,  98.0),
        ("DEBUG -- SWD, RESET, BOOTSEL",          46.0,  81.5,  78.0,  96.0),
    ]

    # ---------------------------------------------- KEY MATRIX -------
    # Placed first: it is the fixed point the rest of the floorplan is
    # built around. KX0/KY0 chosen so the leftmost diode courtyard
    # (x-8.5, rotated 270) still clears the west mounting hole.
    KX0, KY0 = 16.0, 15.0
    def key_xy(r, c):
        return (KX0 + c * PITCH, KY0 + r * PITCH)
    for i, (r, c) in enumerate(KEYS):
        x, y = key_xy(r, c)
        n_sw = f"N_R{r}C{c}"
        fps.append(fp_gateron(f"SW{i+1}", x, y, n_sw, f"COL{c}", U("sym", f"SW{i+1}")))
        track_box(f"SW{i+1}", x - 9.7, x + 7.9, y - 7.5, y + 7.5)  # real (asymmetric) back courtyard
        # Each key's diode tucks under its own switch. rot=270, so its
        # courtyard is the 2.5 x 1.15mm land turned on its side -- pass
        # the rotation to track() or the scan checks the wrong extents.
        fps.append(fp_diode(f"D{i+1}", x - 8.5, y + 1.0, 270, f"ROW{r}", n_sw, U("sym", f"D{i+1}")))
        track(f"D{i+1}", x - 8.5, y + 1.0, 2.5, 1.15, rot=270)

    # ---------------------------------------------- WIRELESS ---------
    # West edge, in the band below the matrix -- the antenna keepout
    # (fp_rm2's local -X side) then points straight off the board.
    rm2_x, rm2_y = 27.25, 88.5
    fps.append(fp_rm2("U6", rm2_x, rm2_y, U("sym", "U6")))
    track("U6", rm2_x, rm2_y, 8.55, 7.55)
    fps.append(fp_0603("R10", "470", 39.0, 84.0, 0, U("sym", "R10"), "RM2_DATA", "RM2_DOUT"))
    track("R10", 39.0, 84.0, 1.5, 0.9)
    fps.append(fp_0603("R11", "10k", 39.0, 89.0, 0, U("sym", "R11"), "RM2_DATA", "RM2_NIRQ"))
    track("R11", 39.0, 89.0, 1.5, 0.9)

    # ---------------------------------------------- USB-C + ESD ------
    # Receptacle on the NORTH edge (cable exits away from the user);
    # rot=180 puts the mouth toward -Y with the pads south of it.
    usb_net = {"A1": "GND", "B12": "GND", "A12": "GND", "B1": "GND", "S1": "GND",
               "A4": "VBUS", "B9": "VBUS", "A9": "VBUS", "B4": "VBUS",
               "A5": "CC1", "B5": "CC2", "A6": "USB_DP", "B6": "USB_DP",
               "A7": "USB_DM", "B7": "USB_DM", "A8": None, "B8": None}
    fps.append(fp_usbc("J1", 100.0, 5.0, 180, U("sym", "J1"), usb_net))
    track_box("J1", 94.68, 105.32, 0.85, 10.27)
    fps.append(fp_sot23_5("U4", "USBLC6-2SC6", 112.0, 5.0, 0, U("sym", "U4"),
                          {1: "USB_DM", 2: "GND", 3: "USB_DP", 4: "USB_DP",
                           5: "VBUS", 6: "USB_DM"}, npins=6))
    track("U4", 112.0, 5.0, 1.7, 2.0)
    fps.append(fp_0603("R1", "5.1k", 112.0, 10.0, 0, U("sym", "R1"), "CC1", "GND"))
    track("R1", 112.0, 10.0, 1.5, 0.9)
    fps.append(fp_0603("R2", "5.1k", 116.0, 10.0, 0, U("sym", "R2"), "CC2", "GND"))
    track("R2", 116.0, 10.0, 1.5, 0.9)

    # ---------------------------------------------- RP2040 CORE ------
    # QFN-56 pin sides: 1-14 west, 15-28 south, 29-42 east, 43-56 north.
    # So the matrix nets leave WEST across the channel toward the keys,
    # QSPI + USB leave NORTH, and crystal/SWD/RUN leave SOUTH. Support
    # parts sit on whichever side of U1 their pins actually exit.
    u1x, u1y = 97.0, 28.0
    rp_net = {n: netname for (n, _label, netname) in RP2040_PINOUT}
    rp_net[57] = "GND"
    fps.append(fp_rp2040("U1", u1x, u1y, U("sym", "U1"), rp_net))
    track("U1", u1x, u1y, 4.2, 4.2)
    fps.append(fp_flash8("U5", 97.0, 18.0, 0, U("sym", "U5"),
                         {1: "QSPI_SS", 2: "QSPI_SD1", 3: "QSPI_SD2", 4: "GND",
                          5: "QSPI_SD0", 6: "QSPI_SCLK", 7: "QSPI_SD3", 8: "+3V3"}))
    track("U5", 97.0, 18.0, 1.8, 1.3)
    fps.append(fp_0603("C22", "100n", 91.0, 18.0, 0, U("sym", "C22"), "+3V3", "GND"))
    track("C22", 91.0, 18.0, 1.5, 0.9)
    fps.append(fp_crystal_smd("Y1", "12MHz", 97.0, 38.0, 0, U("sym", "Y1"), "XIN", "XOUT"))
    track("Y1", 97.0, 38.0, 1.9, 1.55)
    fps.append(fp_0603("C20", "18p", 91.5, 38.0, 0, U("sym", "C20"), "XIN", "GND"))
    track("C20", 91.5, 38.0, 1.5, 0.9)
    fps.append(fp_0603("C21", "18p", 102.5, 38.0, 0, U("sym", "C21"), "XOUT", "GND"))
    track("C21", 102.5, 38.0, 1.5, 0.9)
    # Decoupling farm: a dense 3 x 5 grid east of U1 (was 5 x 3 -- the
    # taller, narrower shape is what lets the east column be 31mm wide
    # instead of 48mm, and it still clears U1's courtyard by >3mm).
    decoupling = [
        ("C11", "1u",   "DVDD",      "GND"),
        ("C12", "100n", "DVDD",      "GND"),
        ("C13", "100n", "DVDD",      "GND"),
        ("C10", "1u",   "VREG_VIN",  "GND"),
        ("C7",  "10u",  "+3V3",      "GND"),
        ("C14", "100n", "+3V3",      "GND"),
        ("C15", "100n", "+3V3",      "GND"),
        ("C16", "100n", "+3V3",      "GND"),
        ("C17", "100n", "+3V3",      "GND"),
        ("C18", "100n", "+3V3",      "GND"),
        ("C19", "100n", "+3V3",      "GND"),
        ("FB1", "ferrite", "+3V3",   "ADC_AVDD"),
        ("C6",  "100n", "ADC_AVDD",  "GND"),
        ("R8",  "1k",   "RUN",       "+3V3"),
        ("C9",  "100n", "RUN",       "GND"),
    ]
    for idx, (ref, val, n1, n2) in enumerate(decoupling):
        col, row = idx % 3, idx // 3
        dx, dy = 106.0 + col * 4.0, 17.0 + row * 4.0
        fps.append(fp_0603(ref, val, dx, dy, 0, U("sym", ref), n1, n2))
        track(ref, dx, dy, 1.5, 0.9)

    # ---------------------------------------------- POWER ------------
    # Row 1 is the power path read left-to-right:
    # VBUS -> D17 -> VSYS <- Q1 <- BAT+ , then VSYS -> U3 -> +3V3.
    fps.append(fp_diode("D17", 93.0, 50.0, 0, "VSYS", "VBUS", U("sym", "D17"), val="B5819W"))
    track("D17", 93.0, 50.0, 2.5, 1.15)
    fps.append(fp_sot23("Q1", "DMG3415U", 101.0, 50.0, 0, U("sym", "Q1"),
                        {1: "VBUS", 2: "BAT+", 3: "VSYS"}))
    track("Q1", 101.0, 50.0, 1.7, 1.8)
    fps.append(fp_sot23_5("U3", "AP2112K-3.3", 110.0, 50.0, 0, U("sym", "U3"),
                          {1: "VSYS", 2: "GND", 3: "EN_LDO", 4: None, 5: "+3V3"}))
    track("U3", 110.0, 50.0, 1.7, 2.0)
    fps.append(fp_0603("C3", "1u", 116.0, 50.0, 0, U("sym", "C3"), "VSYS", "GND"))
    track("C3", 116.0, 50.0, 1.5, 0.9)
    # Row 2: LDO enable pulldown, then the battery-sense divider (kept
    # in POWER because it senses BAT+, on the east end nearest U1's
    # ADC pin 38 which exits U1's east side).
    for ref, val, n1, n2, px in [("R5", "100k", "EN_LDO", "GND", 93.0),
                                 ("R6", "1M", "BAT+", "VBAT_SENSE", 99.0),
                                 ("R7", "1M", "VBAT_SENSE", "GND", 103.0),
                                 ("C5", "100n", "VBAT_SENSE", "GND", 107.0),
                                 ("C4", "10u", "+3V3", "GND", 113.0)]:
        fps.append(fp_0603(ref, val, px, 56.0, 0, U("sym", ref), n1, n2))
        track(ref, px, 56.0, 1.5, 0.9)
    # Slide switch rotated onto the EAST board edge so the actuator is
    # reachable from outside a case (fp_slide's lever points local -Y;
    # at rot=90 that becomes +X, i.e. out through the edge).
    fps.append(fp_slide("SW17", 116.0, 63.0, 90, U("sym", "SW17"),
                        {1: "VSYS", 2: "EN_LDO", 3: "GND"}))
    track("SW17", 116.0, 63.0, 5.3, 3.1, rot=90)

    # ------------------------------- CHARGER + INDICATORS + BATTERY --
    # Row 1 the charger proper, row 2 both LEDs side by side so the
    # indicators are together, then the battery connector below.
    for ref, val, n1, n2, px in [("C1", "4.7u", "VBUS", "GND", 93.0),
                                 ("R3", "6.8k", "PROG", "GND", 107.0),
                                 ("C2", "4.7u", "BAT+", "GND", 111.0)]:
        fps.append(fp_0603(ref, val, px, 79.0, 0, U("sym", ref), n1, n2))
        track(ref, px, 79.0, 1.5, 0.9)
    fps.append(fp_sot23_5("U2", "MCP73831", 100.0, 79.0, 0, U("sym", "U2"),
                          {1: "STAT", 2: "GND", 3: "BAT+", 4: "VBUS", 5: "PROG"}))
    track("U2", 100.0, 79.0, 1.7, 2.0)
    fps.append(fp_0603("R4", "1k", 93.0, 86.0, 0, U("sym", "R4"), "VBUS", "LED_A"))
    track("R4", 93.0, 86.0, 1.5, 0.9)
    fps.append(fp_0603("LED1", "CHG", 99.0, 86.0, 0, U("sym", "LED1"), "STAT", "LED_A", led=True))
    track("LED1", 99.0, 86.0, 1.5, 0.9)
    fps.append(fp_0603("R12", "330", 105.0, 86.0, 0, U("sym", "R12"), "STATUS_LED", "LED2_A"))
    track("R12", 105.0, 86.0, 1.5, 0.9)
    # POLARITY FIX: pad 1 of fp_0603 is the cathode (it carries the silk
    # cathode bar), so pad1=GND / pad2=LED2_A puts the anode on the
    # GPIO-driven side. It was the other way round, which tied the anode
    # to GND and the cathode to the GPIO through R12 -- an arrangement
    # that can never light, since it would need the GPIO to go below 0V.
    # LED1 (charge) was already correct: cathode on STAT, which the
    # MCP73831 pulls low while charging.
    fps.append(fp_0603("LED2", "STATUS", 111.0, 86.0, 0, U("sym", "LED2"), "GND", "LED2_A", led=True))
    track("LED2", 111.0, 86.0, 1.5, 0.9)
    fps.append(fp_jst_sh("J2", 100.0, 93.0, 0, U("sym", "J2"), "BAT+", "GND"))
    track("J2", 100.0, 93.0, 2.9, 3.28)

    # ---------------------------------------------- DEBUG ------------
    # South strip under the matrix, beside the wireless block.
    fps.append(fp_swd_header("J3", 51.0, 90.0, 90, U("sym", "J3"), "SWCLK", "GND", "SWDIO"))
    track("J3", 51.0, 90.0, 2.2, 4.6, rot=90)
    fps.append(fp_btn6mm("SW18", "RESET", 62.0, 90.0, 0, U("sym", "SW18"), "RUN", "GND", side="B"))
    track("SW18", 62.0, 90.0, 4.4, 3.5)
    fps.append(fp_btn6mm("SW19", "BOOTSEL", 73.0, 90.0, 0, U("sym", "SW19"), "BOOTSEL", "GND", side="B"))
    track("SW19", 73.0, 90.0, 4.4, 3.5)
    fps.append(fp_0603("R9", "330", 51.0, 84.0, 0, U("sym", "R9"), "BOOTSEL", "QSPI_SS"))
    track("R9", 51.0, 84.0, 1.5, 0.9)

    # ---------------------------------------------- mounting holes ---
    # Deliberately block-less, tucked into the leftover slivers: two on
    # the west margin either side of the matrix, one in the top-right
    # corner past the CC resistors, one in the POWER/CHARGER gap.
    for hi, (hx, hy) in enumerate([(3.0, 3.0), (117.0, 3.0),
                                   (3.0, 76.0), (117.0, 72.0)], start=1):
        fps.append(fp_hole(f"H{hi}", hx, hy))
        track(f"H{hi}", hx, hy, 2.4, 2.4)

    blocks_gfx = build_blocks(BLOCKS)
    print(check_blocks(BLOCKS))
    nets_decl = "\n".join(f'  (net {i} "{n}")' for i, n in enumerate(NETS))
    b = BOARD
    edge = (f'  (gr_rect (start {b["x1"]} {b["y1"]}) (end {b["x2"]} {b["y2"]}) '
            f'(stroke (width 0.1) (type solid)) (fill none) (layer "Edge.Cuts") (uuid "{NU("edge")}"))')
    # Shortened and moved into the thin north strip above the matrix --
    # the old text sat at y=105, off the bottom of the repacked board.
    title = (f'  (gr_text "SMK MACRO PAD 4x4 -- RP2040 + RM2  rev A" '
             f'(at 8 4) (layer "F.SilkS") (uuid "{NU("gt")}")\n'
             f'    (effects (font (size 2 2) (thickness 0.3)) (justify left)))')
    # RM2's own antenna is integrated inside the module; the keepout below is
    # genuinely empty board area west of U6, sized per the RM2 datasheet's
    # own "RF KEEP OUT" box (18.5mm x 14.5mm). Forbidding vias/pour there
    # (not tracks/pads/footprints, which simply aren't placed here anyway)
    # matches the sister project's own keepout-zone convention.
    kx0, kx1 = rm2_x - 26.75, rm2_x - 8.25
    ky0, ky1 = rm2_y - 7.25, rm2_y + 7.25
    zones = f'''  (zone (net 0) (net_name "") (layers "F.Cu" "B.Cu") (uuid "{NU("antzone")}") (name "antenna_keepout") (hatch edge 0.508)
    (connect_pads (clearance 0))
    (min_thickness 0.254) (filled_areas_thickness no)
    (keepout (tracks allowed) (vias not_allowed) (pads allowed) (copperpour not_allowed) (footprints allowed))
    (fill (thermal_gap 0.508) (thermal_bridge_width 0.508))
    (polygon (pts (xy {kx0:g} {ky0:g}) (xy {kx0:g} {ky1:g}) (xy {kx1:g} {ky1:g}) (xy {kx1:g} {ky0:g})))
  )
'''
    for layer in ("F.Cu", "B.Cu"):
        zones += f'''  (zone (net {NETI["GND"]}) (net_name "GND") (layer "{layer}") (uuid "{NU("zone", layer)}") (hatch edge 0.5)
    (connect_pads (clearance 0.5))
    (min_thickness 0.25) (filled_areas_thickness no)
    (fill yes (thermal_gap 0.5) (thermal_bridge_width 0.5))
    (polygon (pts (xy {b["x1"]} {b["y1"]}) (xy {b["x2"]} {b["y1"]}) (xy {b["x2"]} {b["y2"]}) (xy {b["x1"]} {b["y2"]})))
  )
'''
    return f'''(kicad_pcb (version 20240108) (generator "pcbnew") (generator_version "8.0")
  (general (thickness 1.6) (legacy_teardrops no))
  (paper "A3")
  (title_block
    (title "SMK Macro Pad -- 4x4, RP2040 + RM2 wireless (VERIFY RF section before fab)")
    (rev "A")
  )
  (layers
    (0 "F.Cu" signal)
    (1 "In1.Cu" signal)
    (2 "In2.Cu" signal)
    (31 "B.Cu" signal)
    (32 "B.Adhes" user "B.Adhesive")
    (33 "F.Adhes" user "F.Adhesive")
    (34 "B.Paste" user)
    (35 "F.Paste" user)
    (36 "B.SilkS" user "B.Silkscreen")
    (37 "F.SilkS" user "F.Silkscreen")
    (38 "B.Mask" user)
    (39 "F.Mask" user)
    (40 "Dwgs.User" user "User.Drawings")
    (41 "Cmts.User" user "User.Comments")
    (42 "Eco1.User" user "User.Eco1")
    (43 "Eco2.User" user "User.Eco2")
    (44 "Edge.Cuts" user)
    (45 "Margin" user)
    (46 "B.CrtYd" user "B.Courtyard")
    (47 "F.CrtYd" user "F.Courtyard")
    (48 "B.Fab" user)
    (49 "F.Fab" user)
  )
  (setup
    (stackup
      (layer "F.Cu" (type "copper") (thickness 0.035))
      (layer "dielectric 1" (type "prepreg") (thickness 0.2104) (material "FR4")
        (epsilon_r 4.4) (loss_tangent 0.02))
      (layer "In1.Cu" (type "copper") (thickness 0.035))
      (layer "dielectric 2" (type "core") (thickness 1.065) (material "FR4")
        (epsilon_r 4.4) (loss_tangent 0.02))
      (layer "In2.Cu" (type "copper") (thickness 0.035))
      (layer "dielectric 3" (type "prepreg") (thickness 0.2104) (material "FR4")
        (epsilon_r 4.4) (loss_tangent 0.02))
      (layer "B.Cu" (type "copper") (thickness 0.035))
      (layer "F.SilkS" (type "Top Silk Screen"))
      (layer "F.Paste" (type "Top Solder Paste"))
      (layer "F.Mask" (type "Top Solder Mask") (thickness 0.01))
      (layer "B.Mask" (type "Bottom Solder Mask") (thickness 0.01))
      (layer "B.Paste" (type "Bottom Solder Paste"))
      (layer "B.SilkS" (type "Bottom Silk Screen"))
      (copper_finish "None")
      (dielectric_constraints no)
    )
    (pad_to_mask_clearance 0)
    (allow_soldermask_bridges_in_footprints no)
    (pcbplotparams
      (layerselection 0x00010fc_ffffffff)
      (plot_on_all_layers_selection 0x0000000_00000000)
      (disableapertmacros no)
      (usegerberextensions no)
      (usegerberattributes yes)
      (usegerberadvancedattributes yes)
      (creategerberjobfile yes)
      (dashed_line_dash_ratio 12.000000)
      (dashed_line_gap_ratio 3.000000)
      (svgprecision 4)
      (plotframeref no)
      (viasonmask no)
      (mode 1)
      (useauxorigin no)
      (hpglpennumber 1)
      (hpglpenspeed 20)
      (hpglpendiameter 15.000000)
      (pdf_front_fp_property_popups yes)
      (pdf_back_fp_property_popups yes)
      (dxfpolygonmode yes)
      (dxfimperialunits yes)
      (dxfusepcbnewfont yes)
      (psnegative no)
      (psa4output no)
      (plotreference yes)
      (plotvalue yes)
      (plotfptext yes)
      (plotinvisibletext no)
      (sketchpadsonfab no)
      (subtractmaskfromsilk no)
      (outputformat 1)
      (mirror no)
      (drillshape 1)
      (scaleselection 1)
      (outputdirectory "")
    )
  )
{nets_decl}
{"".join(fps)}
{edge}
{title}
{blocks_gfx}
{zones})
'''

# ============================================================ project ======
# ---- JLCPCB fab capability floor for THIS board's order class -------------
# This board is a 4-LAYER (multilayer) design with 1oz outer copper -- see the
# stackup in build_pcb(). JLCPCB's minimums depend on BOTH the layer-count
# class and the copper weight, so these numbers are specifically the
# multilayer/1oz row, NOT the (looser) 2-layer/1oz row:
#
#   min track width    0.09 mm (3.5 mil)
#   min copper spacing 0.09 mm (3.5 mil)
#   min via drill      0.15 mm absolute / 0.20 mm PREFERRED (0.15-0.20 works
#                      but with tighter tolerance + yield risk)
#   min via diameter   0.25 mm (pad)
#   min annular ring   0.15 mm (multilayer, 1oz)
#   min hole-to-hole   0.20 mm
#   min silkscreen     0.15 mm line width, 1.0 mm text height
#
# Source: https://jlcpcb.com/capabilities/pcb-capabilities, via the sister
# project's own vendored copy of that table
# (~/esp/SMK_Keyboard/.claude/skills/jlcpcb-dfm/references/jlcpcb-capabilities.md,
# fetched 2026-07-25). Re-check the live page before ordering -- JLCPCB
# revises these periodically.
#
# NOTE these are the "would JLCPCB reject the gerbers" FLOOR, not this
# project's working targets. Every preset below deliberately sits above the
# floor with real margin; check_fab_limits() asserts that, so an ill-advised
# edit fails the build loudly instead of silently shipping an unmanufacturable
# number.
JLC = dict(
    min_track_width=0.09,
    min_clearance=0.09,
    min_via_drill=0.20,      # the PREFERRED minimum, not the 0.15 absolute
    min_via_diameter=0.25,
    min_annular_ring=0.15,
    min_hole_to_hole=0.20,
    min_silk_text_height=1.0,
    min_silk_line_width=0.15,
)

# ---- Pre-defined track widths (KiCad Board Setup -> Pre-defined Sizes) ----
# These populate the PCB editor's track-width dropdown so a width can be
# picked while routing instead of typed. Current ratings below are IPC-2221
# external-layer, 1oz copper, 10 degC rise -- comfortably above anything this
# board actually draws (RP2040 + RM2 + 16 keys, no RGB chain: the sister
# keyboard's 2.12A per-key-RGB budget does NOT apply here), so these are
# chosen for routability and JLCPCB margin rather than being current-limited.
TRACK_WIDTHS = [
    0.15,   # fine escape -- RP2040 QFN-56 0.4mm-pitch fanout   (~0.6A)
    0.25,   # default signal, matches the Default netclass       (~0.85A)
    0.40,   # wide signal / short power hop                      (~1.2A)
    0.60,   # power rails: +3V3, VSYS                            (~1.6A)
    1.00,   # VBUS / BAT+ / charge path                          (~2.4A)
]

# ---- Pre-defined via sizes: (pad diameter, drill) in mm ------------------
# Annular ring = (diameter - drill) / 2, and every entry below keeps that at
# or above JLCPCB's 0.15mm multilayer/1oz minimum (asserted in
# check_fab_limits()). Drills are all >= 0.20mm, JLCPCB's *preferred* via
# drill minimum, so none of these lands in the 0.15-0.20mm tighter-tolerance
# band. No blind/buried vias anywhere -- JLCPCB's standard service is
# through-hole only, which is exactly why the sister project abandoned its
# chip-down CYW43439 (it needed HDI/via-in-pad) in favour of the RM2 module
# this board also uses.
VIA_SIZES = [
    (0.50, 0.20),   # fine escape via, under/near the QFN fanout (ring 0.15)
    (0.60, 0.30),   # default, matches the Default netclass      (ring 0.15)
    (0.80, 0.40),   # power via                                  (ring 0.20)
    (1.00, 0.50),   # heavy power / GND stitching                (ring 0.25)
]

# ---- Pre-defined differential pair geometry ------------------------------
# The only real diff pair on this board is USB D+/D- (J1 -> U4 -> RP2040
# pins 46/47). IMPORTANT, and deliberately understated: this is a GEOMETRY
# preset, not a verified 90-ohm solution. Actual differential impedance
# depends on the finished stackup's dielectric heights and Er, which JLCPCB
# sets at build time -- hitting a real 90 ohm +/-10% requires their
# controlled-impedance service (available on 4+ layer orders) and/or a field
# solver, neither of which a geometry generator can substitute for. USB 2.0
# Full Speed over the few cm of trace on a board this size is very tolerant,
# so the pragmatic answer is: route it as a tight, length-matched pair with
# a solid reference plane and don't pay for controlled impedance unless a
# board comes back failing enumeration.
# (width, gap, via_gap) in mm
DIFF_PAIRS = [
    (0.20, 0.15, 0.25),
]

def check_fab_limits():
    """Assert every pre-defined size clears the JLCPCB floor for this board's
    order class. Called from main() so a bad edit fails the build loudly."""
    errs = []
    for w in TRACK_WIDTHS:
        if w < JLC["min_track_width"]:
            errs.append(f"track width {w}mm < JLCPCB min {JLC['min_track_width']}mm")
    for dia, drill in VIA_SIZES:
        ring = (dia - drill) / 2
        if dia < JLC["min_via_diameter"]:
            errs.append(f"via dia {dia}mm < JLCPCB min {JLC['min_via_diameter']}mm")
        if drill < JLC["min_via_drill"]:
            errs.append(f"via drill {drill}mm < JLCPCB preferred min {JLC['min_via_drill']}mm")
        if ring < JLC["min_annular_ring"] - 1e-9:
            errs.append(f"via {dia}/{drill} annular ring {ring:.3f}mm "
                        f"< JLCPCB min {JLC['min_annular_ring']}mm")
    for w, gap, _vg in DIFF_PAIRS:
        if w < JLC["min_track_width"]:
            errs.append(f"diff pair width {w}mm < JLCPCB min {JLC['min_track_width']}mm")
        if gap < JLC["min_clearance"]:
            errs.append(f"diff pair gap {gap}mm < JLCPCB min {JLC['min_clearance']}mm")
    if errs:
        raise AssertionError("JLCPCB capability violations:\n  " + "\n  ".join(errs))
    return (f"fab limits: {len(TRACK_WIDTHS)} track widths, {len(VIA_SIZES)} via sizes, "
            f"{len(DIFF_PAIRS)} diff-pair preset(s) -- all clear JLCPCB "
            f"multilayer/1oz minimums")

def build_pro(min_hole=0.3):
    return json.dumps({
        "board": {
            "3dviewports": [],
            "design_settings": {
                "defaults": {
                    "text_height": 1.0, "text_width": 1.0, "text_thickness": 0.15,
                    "line_thickness": 0.15,
                },
                # DRC floor -- JLCPCB's published minimums for this board's
                # order class (4-layer, 1oz outer). See the JLC dict above for
                # the source. Values KiCad would otherwise default to something
                # looser than JLCPCB (annular ring, silkscreen text) are set
                # explicitly here rather than left to KiCad's defaults.
                "rules": {
                    "min_clearance": JLC["min_clearance"],
                    "min_copper_edge_clearance": 0.3,
                    "min_hole_clearance": 0.20,
                    "min_hole_to_hole": 0.25,      # JLC floor is 0.20; keep margin
                    "min_track_width": JLC["min_track_width"],
                    # Vias and component holes share this rule in KiCad.
                    # 0.3 is this project's own conservative floor, not a fab
                    # limit: JLCPCB's standard multilayer minimum via drill is
                    # 0.2mm (0.15mm exists but is a costed option). A board
                    # that uses smaller barrels to keep vias out of pads has
                    # to say so -- see the mini.
                    "min_through_hole_diameter": min_hole,
                    "min_via_diameter": JLC["min_via_diameter"],
                    # KiCad's own default here is 0.10mm, which is BELOW
                    # JLCPCB's 0.15mm multilayer/1oz annular minimum -- left
                    # alone, DRC would happily pass vias the fab then rejects.
                    "min_via_annular_width": JLC["min_annular_ring"],
                    # Likewise: KiCad defaults to 0.8mm text / 0.08mm stroke,
                    # both under JLCPCB's silkscreen minimums. The .kicad_dru
                    # enforces these too (belt and braces -- the .dru survives
                    # a Board Setup reset, these values don't).
                    "min_text_height": JLC["min_silk_text_height"],
                    "min_text_thickness": JLC["min_silk_line_width"],
                },
                # Pre-defined sizes -- these are what populate the track-width
                # and via-size dropdowns in the PCB editor while routing.
                # KiCad reserves index 0 of each list for the "use netclass
                # value" entry the dropdown shows at the top, hence the
                # leading zeros; the real presets follow.
                # VERIFIED live in KiCad 10 (2026-07-27): the toolbar dropdowns
                # render index 0 as "Track: use netclass width" / "Via: use
                # netclass sizes" (NOT a literal 0.0000 mm entry), and Board
                # Setup -> Pre-defined Sizes lists exactly the 5 track widths
                # and 4 via sizes below with no stray zero row. Dropping these
                # leading zeros would silently consume the first real preset
                # as the netclass slot instead.
                "track_widths": [0.0] + TRACK_WIDTHS,
                "via_dimensions": ([{"diameter": 0.0, "drill": 0.0}] +
                                   [{"diameter": d, "drill": dr} for d, dr in VIA_SIZES]),
                "diff_pair_dimensions": ([{"width": 0.0, "gap": 0.0, "via_gap": 0.0}] +
                                         [{"width": w, "gap": g, "via_gap": vg}
                                          for w, g, vg in DIFF_PAIRS]),
            },
            "layer_presets": [], "viewports": [],
        },
        "boards": [], "cvpcb": {"equivalence_files": []},
        "libraries": {"pinned_footprint_libs": [], "pinned_symbol_libs": []},
        "meta": {"filename": f"{PROJ}.kicad_pro", "version": 1},
        "net_settings": {
            "classes": [{
                "name": "Default", "priority": 2147483647,
                "clearance": 0.2, "track_width": 0.25,
                "via_diameter": 0.6, "via_drill": 0.3,
                "microvia_diameter": 0.3, "microvia_drill": 0.1,
                "diff_pair_width": 0.2, "diff_pair_gap": 0.25,
                "diff_pair_via_gap": 0.25,
                "bus_width": 12, "line_style": 0, "wire_width": 6,
                "pcb_color": "rgba(0, 0, 0, 0.000)",
                "schematic_color": "rgba(0, 0, 0, 0.000)",
            }],
            "meta": {"version": 3},
        },
        "pcbnew": {"last_paths": {}, "page_layout_descr_file": ""},
        "schematic": {
            "annotate_start_num": 0, "drawing": {},
            "legacy_lib_dir": "", "legacy_lib_list": [],
            "meta": {"version": 1},
        },
        "sheets": [[ROOT_UUID, "Root"]],
        "text_variables": {},
    }, indent=2)

# ---------------------------------------------------- JLCPCB custom design rules
def build_dru(min_annular_ring):
    return f'''(version 1)

(rule "JLCPCB min annular ring (round PTH)"
\t(constraint annular_width (min {min_annular_ring}mm))
\t(condition "A.Type == 'Pad' && A.Pad_Type == 'Through-hole'")
)

(rule "JLCPCB min silkscreen text height"
\t(layer "F.SilkS")
\t(constraint text_height (min 1.0mm))
)

(rule "JLCPCB min silkscreen text height (back)"
\t(layer "B.SilkS")
\t(constraint text_height (min 1.0mm))
)

(rule "JLCPCB min silkscreen text thickness"
\t(layer "F.SilkS")
\t(constraint text_thickness (min 0.15mm))
)

(rule "JLCPCB min silkscreen text thickness (back)"
\t(layer "B.SilkS")
\t(constraint text_thickness (min 0.15mm))
)
'''

# ---------------------------------------------------- schematic connectivity
# The failure mode this exists to catch: a label or wire that sits NEAR a
# pin instead of exactly ON it. The schematic still looks correct, but the
# pin is electrically floating. A review of the sister project found exactly
# that -- labels ~5mm off their pins, silently disconnected -- so this check
# reads the generated files back and proves every pin is actually landed on.
#
# It derives pin positions from the emitted kbd.kicad_sym rather than from
# the placement code, so the two can't drift apart: change a pin in the
# library and forget the schematic, and this fails.
def check_schematic(sch_path, sym_path):
    import re as _re

    def blocks(text, head):
        """Yield (name, body) for each top-level (symbol "name" ...) block."""
        out = []
        for m in _re.finditer(head, text):
            depth, i = 0, m.start()
            while i < len(text):
                if text[i] == '(':
                    depth += 1
                elif text[i] == ')':
                    depth -= 1
                    if depth == 0:
                        break
                i += 1
            out.append((m.group(1), text[m.start():i + 1]))
        return out

    sym = open(sym_path).read()
    pins = {}          # lib symbol name -> [(lx, ly), ...]
    # Top-level lib symbols are written at 4-space indent; the per-unit
    # sub-symbols ("NAME_0_1") sit deeper, so this only picks up the real ones.
    for name, body in blocks(sym, r'\n    \(symbol "([^"]+)"'):
        pins[name] = [(float(a), float(b)) for a, b, _r in
                      _re.findall(r'\(pin \w+ \w+ \(at ([-\d.]+) ([-\d.]+) ([-\d.]+)\)', body)]

    sch = open(sch_path).read()
    R = lambda a, b: (round(float(a), 3), round(float(b), 3))

    wire_ends = []
    for a, b, c, d in _re.findall(
            r'\(wire\s*\(pts\s*\(xy ([-\d.]+) ([-\d.]+)\)\s*\(xy ([-\d.]+) ([-\d.]+)\)', sch):
        wire_ends.append((R(a, b), R(c, d)))
    anchors = set()   # labels / no-connects: things that terminate a net by themselves
    for a, b in _re.findall(r'\(global_label "[^"]+"\s*\(shape \w+\)\s*\(at ([-\d.]+) ([-\d.]+)', sch):
        anchors.add(R(a, b))
    for a, b in _re.findall(r'\(no_connect\s*\(at ([-\d.]+) ([-\d.]+)\)', sch):
        anchors.add(R(a, b))

    # Instances. Power ports have their single pin at the placement point.
    inst = _re.findall(
        r'\(symbol\s*\(lib_id "kbd:([^"]+)"\)\s*\(at ([-\d.]+) ([-\d.]+) ([-\d.]+)\)', sch)
    pin_pts = set()
    for lib, x, y, rot in inst:
        if lib in POWER_NETS:
            pin_pts.add(R(x, y))

    landed = set(anchors) | pin_pts
    for p, q in wire_ends:
        landed.add(p)
        landed.add(q)

    errs, checked = [], 0
    for lib, x, y, rot in inst:
        if lib in POWER_NETS:
            continue
        cx, cy, rr = float(x), float(y), float(rot)
        if lib not in pins:
            errs.append("no library symbol for placed instance {!r}".format(lib))
            continue
        for lx, ly in pins[lib]:
            # Sheet is Y-down while symbol pin Y is authored Y-up.
            if rr == 0:
                px, py = cx + lx, cy - ly
            elif rr == 180:
                px, py = cx - lx, cy + ly
            elif rr == 90:
                px, py = cx + ly, cy + lx
            elif rr == 270:
                px, py = cx - ly, cy - lx
            else:
                errs.append("unsupported instance rotation {} on {}".format(rr, lib))
                continue
            checked += 1
            pin_pts.add((round(px, 3), round(py, 3)))
            if (round(px, 3), round(py, 3)) not in landed:
                errs.append("{} pin at ({:g},{:g}) has nothing attached "
                            "(floating)".format(lib, px, py))

    # A pin can look "landed" simply because a wire ends on it while the
    # wire's OTHER end goes nowhere -- delete a power port and the pin
    # still passes, but the net is broken. So every wire end must itself
    # terminate on a pin, a label, a no-connect, or another wire.
    from collections import Counter as _Counter
    endpoint_uses = _Counter()
    for p, q in wire_ends:
        endpoint_uses[p] += 1
        endpoint_uses[q] += 1
    for p, q in wire_ends:
        for e in (p, q):
            if e in pin_pts or e in anchors or endpoint_uses[e] >= 2:
                continue
            errs.append("wire end at ({:g},{:g}) dangles -- no pin, label, "
                        "no-connect or other wire there".format(*e))

    # Guard against silent vacuous success. This check once "passed" with 0
    # pins because the file had been re-saved by KiCad into a multi-line
    # format the regexes no longer matched -- reporting all-clear on an empty
    # set is worse than not checking at all.
    if checked < 100:
        raise AssertionError(
            "schematic connectivity: only {} pins found -- the parser matched "
            "almost nothing, so this result is meaningless. The .kicad_sch "
            "format has probably changed.".format(checked))
    if errs:
        raise AssertionError("schematic connectivity ({} problems):\n  {}".format(
            len(errs), "\n  ".join(errs[:25])))
    return "schematic: {} pins, every one landed on a wire/label/power port/no-connect".format(checked)


# ---------------------------------------------------- bounding-box overlap scan
def _expected_overlap(r1, r2):
    """Each key's diode is deliberately tucked under its own switch (the
    per-key arrangement inherited from the sister keyboard). Treat SWn/Dn
    with the SAME index as expected; anything else is a real finding."""
    import re as _re
    a, b = sorted([r1, r2])          # 'D7' sorts before 'SW7'
    ma = _re.fullmatch(r"D(\d+)", a)
    mb = _re.fullmatch(r"SW(\d+)", b)
    return bool(ma and mb and ma.group(1) == mb.group(1))


def check_overlaps():
    """Returns (unexpected, expected) courtyard bounding-box collisions."""
    unexpected, expected = [], []
    for i in range(len(FPBOX)):
        r1, x1, y1, hx1, hy1 = FPBOX[i]
        for j in range(i + 1, len(FPBOX)):
            r2, x2, y2, hx2, hy2 = FPBOX[j]
            if abs(x1 - x2) < (hx1 + hx2) and abs(y1 - y2) < (hy1 + hy2):
                ox = (hx1 + hx2) - abs(x1 - x2)
                oy = (hy1 + hy2) - abs(y1 - y2)
                (expected if _expected_overlap(r1, r2) else unexpected).append(
                    (r1, r2, min(ox, oy)))
    return unexpected, expected

# ============================================================ main =========
def check_parens(text, label):
    """Assert a KiCad s-expression file balances.

    QUOTE-AWARE ON PURPOSE. The board title contains parentheses, so a
    counter that does not skip quoted strings mis-slices the file and
    reports phantom imbalance. The sister project lost real time to
    exactly this; see smk_kbd_rp2040/ROUTING_TODO.md.
    """
    depth = 0
    instr = False
    mind = 99
    for ch in text:
        if ch == '"':
            instr = not instr
        elif not instr:
            if ch == '(':
                depth += 1
            elif ch == ')':
                depth -= 1
                mind = min(mind, depth)
    assert depth == 0 and mind >= 0, (
        f"{label}: unbalanced s-expression (end={depth}, min={mind})")
    return f"{label}: paren depth end={depth} (must be 0), min={mind}"


def guard_existing_board():
    """Refuse to clobber a board that has been routed or hand-edited.

    Learned the hard way. This generator emits an UNROUTED board using its own
    placement, so the files it writes are build artifacts only up until someone
    opens KiCad. After that the .kicad_pcb is the source of truth for layout,
    and re-running this script silently destroys it -- in the incident that
    prompted this guard that meant 779 routed track segments, 65 vias, 70
    hand-placed footprints, a fixed LED2 polarity and every populated MPN,
    all gone in one command. It was recoverable only because the board
    happened to be committed.

    Pass --force to override (and commit first).
    """
    path = os.path.join(PRJDIR, f"{PROJ}.kicad_pcb")
    if "--force" in sys.argv or not os.path.exists(path):
        return
    t = open(path).read()
    segs = t.count("(segment")
    vias = t.count("(via\n") + t.count("(via ")
    if segs or vias:
        raise SystemExit(
            f"\nREFUSING to regenerate: {path}\n"
            f"  already contains {segs} track segments and {vias} vias.\n\n"
            "  Regenerating writes an UNROUTED board and would destroy that\n"
            "  routing, along with any hand placement and populated MPNs.\n"
            "  The board file is the source of truth for layout once it has\n"
            "  been opened in KiCad.\n\n"
            "  If you really mean to: commit the board first, then re-run\n"
            "  with --force.\n")


def main():
    FPBOX.clear()
    guard_existing_board()
    print(check_fab_limits())
    sch = build_schematic()
    pcb = build_pcb()
    pro = build_pro()
    dru = build_dru(0.15)
    for name, content in [(f"{PROJ}.kicad_sch", sch), (f"{PROJ}.kicad_pcb", pcb),
                          (f"{PROJ}.kicad_pro", pro), (f"{PROJ}.kicad_dru", dru)]:
        with open(os.path.join(PRJDIR, name), "w") as f:
            f.write(content)
        print(f"wrote {name}  ({len(content)//1024} kB)")
    for name in (f"{PROJ}.kicad_sch", f"{PROJ}.kicad_pcb"):
        print(check_parens(open(os.path.join(PRJDIR, name)).read(), name))
    unexpected, expected = check_overlaps()
    print("overlap scan: {} expected (each key's diode under its own switch), "
          "{} unexpected".format(len(expected), len(unexpected)))
    if unexpected:
        print("UNEXPECTED OVERLAPS -- investigate:")
        for r1, r2, amt in unexpected:
            print(f"  {r1} <-> {r2}: overlap ~{amt:.2f}mm (courtyard bounding boxes)")

# ==================================================== project libraries ====
def export_libs():
    pretty = os.path.join(PRJDIR, "kbd.pretty")
    os.makedirs(pretty, exist_ok=True)
    empty = {}
    items = [
        ("SW_Gateron_KS33_HS", fp_gateron("REF**", 0, 0, None, None, None)),
        ("D_SOD-123_Back", fp_diode("REF**", 0, 0, 0, None, None, None)),
        ("USB_C_Receptacle_HRO_TYPE-C-31-M-12", fp_usbc("REF**", 0, 0, 0, None, empty)),
        ("SOT-23-5", fp_sot23_5("REF**", "SOT-23-5", 0, 0, 0, None, empty)),
        ("SOT-23-6", fp_sot23_5("REF**", "SOT-23-6", 0, 0, 0, None, empty, npins=6)),
        ("SOT-23", fp_sot23("REF**", "SOT-23", 0, 0, 0, None, empty)),
        ("RC_0603", fp_0603("REF**", "0603", 0, 0, 0, None, None, None)),
        ("LED_0603", fp_0603("REF**", "LED", 0, 0, 0, None, None, None, led=True)),
        ("JST_SH_SM02B_2pin_Back", fp_jst_sh("REF**", 0, 0, 0, None, None, None)),
        ("SW_Slide_MSK12C02", fp_slide("REF**", 0, 0, 0, None, empty)),
        ("SW_PUSH_6mm_THT", fp_btn6mm("REF**", "SW", 0, 0, 0, None, None, None)),
        ("MountingHole_M2", fp_hole("REF**", 0, 0)),
        ("RP2040_QFN56", fp_rp2040("REF**", 0, 0, None, empty)),
        ("FLASH_USON8", fp_flash8("REF**", 0, 0, 0, None, empty)),
        ("XTAL_3225", fp_crystal_smd("REF**", "XTAL", 0, 0, 0, None, None, None)),
        ("RM2_RADIO_MODULE_2", fp_rm2("REF**", 0, 0, None)),
        ("SWD_HEADER_1x03", fp_swd_header("REF**", 0, 0, 0, None, None, None, None)),
    ]
    for name, body in items:
        txt = body.strip()
        assert txt.startswith('(footprint')
        txt = txt.replace(f'(footprint "kbd:{name}"',
                          f'(footprint "{name}" (version 20240108) (generator "pcbnew")', 1)
        with open(os.path.join(pretty, f"{name}.kicad_mod"), "w") as f:
            f.write(txt + "\n")
    sym = build_lib_symbols().replace('(symbol "kbd:', '(symbol "')
    sym_path = os.path.join(PRJDIR, "kbd.kicad_sym")
    with open(sym_path, "w") as f:
        f.write(f'(kicad_symbol_lib (version 20231120) (generator "kicad_symbol_editor") (generator_version "8.0")\n{sym})\n')
    # Now that the symbol library exists on disk, read both files back and
    # prove every schematic pin is actually connected.
    print(check_schematic(os.path.join(PRJDIR, f"{PROJ}.kicad_sch"), sym_path))
    with open(os.path.join(PRJDIR, "fp-lib-table"), "w") as f:
        f.write('(fp_lib_table\n  (version 7)\n  (lib (name "kbd")(type "KiCad")(uri "${KIPRJMOD}/kbd.pretty")(options "")(descr "project macro pad footprints"))\n)\n')
    with open(os.path.join(PRJDIR, "sym-lib-table"), "w") as f:
        f.write('(sym_lib_table\n  (version 7)\n  (lib (name "kbd")(type "KiCad")(uri "${KIPRJMOD}/kbd.kicad_sym")(options "")(descr "project macro pad symbols"))\n)\n')
    print(f"wrote kbd.pretty ({len(items)} footprints), kbd.kicad_sym, lib tables")

main_orig = main
def main():
    main_orig()
    export_libs()


# Guarded so the module can be imported (e.g. by verification scripts)
# without regenerating anything -- importing used to run the whole build.
if __name__ == "__main__":
    main()
