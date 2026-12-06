#!/usr/bin/env python3
"""Mini-board footprint corrections, kept out of generate_macropad.py.

Stdlib only. Every function mirrors the signature of the gm footprint it
replaces so it can be swapped in, either by the mini generator calling it
directly or, for the library export, through `lib_overrides()`.

generate_macropad.py stays untouched and its output byte-identical: gm globals
are only ever swapped inside the `lib_overrides()` context manager and are
restored in `finally`.
"""
import contextlib
import re

import generate_macropad as gm
import mini_parts

# The gm builders this module wraps. Captured at import so a wrapper can never
# end up calling itself while lib_overrides() has the swap active.
_ORIG = {name: getattr(gm, name) for name in (
    "fp_gateron", "fp_crystal_smd", "fp_hole", "fp_rm2", "fp_btn6mm",
    "fp_jst_sh", "fp_0603")}


# ------------------------------------------------------------ text helpers
def _set_value(fp, val):
    """Replace the Value property's text."""
    new, n = re.subn(r'(\(property "Value" ")[^"]*(")',
                     lambda m: m.group(1) + val + m.group(2), fp, count=1)
    assert n == 1, "footprint has no Value property"
    return new


def _fmt_attr(fp, add):
    """Add attribute tokens to the footprint's (attr ...) list (idempotent)."""
    m = re.search(r'\(attr ([^)]*)\)', fp)
    assert m, "footprint has no (attr ...)"
    toks = m.group(1).split()
    for t in add:
        if t not in toks:
            toks.append(t)
    return fp[:m.start()] + "(attr " + " ".join(toks) + ")" + fp[m.end():]


# ------------------------------------------------------- 12 MHz crystal, 4p
def fp_crystal_3225_4p(ref, val, x, y, rot, path_uuid, n_xin, n_xout,
                       n_gnd="GND", side="F"):
    """3225 four-pad crystal. Pad 1 = XIN, 3 = XOUT, 2/4 = GND.

    Pad plan and roundrect ratio are the stock KiCad
    Crystal_SMD_3225-4Pin_3.2x2.5mm. Pin 1 is bottom-left seen from the
    mounting side; side "B" mirrors X exactly like the other gm footprints.
    """
    s = gm.fp_header("kbd:XTAL_3225", ref, val, x, y, rot,
                     layer="B.Cu" if side == "B" else "F.Cu",
                     ref_at=(0, -2.4), path_uuid=path_uuid, val_at=(0, 2.4))
    lay = gm._slayers(side, '"F.Cu" "F.Paste" "F.Mask"')
    r = gm._sr(side, rot)
    rr = " (roundrect_rratio 0.208333)"
    b = []
    for num, px, py, n in ((1, -1.1, 0.85, n_xin), (2, 1.1, 0.85, n_gnd),
                           (3, 1.1, -0.85, n_xout), (4, -1.1, -0.85, n_gnd)):
        b.append(gm.pad(num, "smd", "roundrect", gm._sx(side, px), py, 1.4, 1.2,
                        lay, n, rot=r, extra=rr))
    b.append(gm.fprect(-1.6, -1.25, 1.6, 1.25, gm._sl(side, "F.Fab")))
    b.append(gm.fprect(-2.1, -1.75, 2.1, 1.75, gm._sl(side, "F.CrtYd"), 0.05))
    # pin-1 mark: the stock footprint's L along the west and south edges
    sil = gm._sl(side, "F.SilkS")
    b.append(gm.fpline(gm._sx(side, -2.06), -1.71, gm._sx(side, -2.06), 1.71,
                       sil, 0.12))
    b.append(gm.fpline(gm._sx(side, -2.06), 1.71, gm._sx(side, 2.06), 1.71,
                       sil, 0.12))
    b.append(gm.model(f"{gm.KICAD3D}/Crystal.3dshapes/"
                      "Crystal_SMD_3225-4Pin_3.2x2.5mm.step",
                      **gm._smodel(side)))
    return s + "\n".join(b) + "\n  )\n"


# ------------------------------------------------------------ RM2 (RMC20452T)
# Official Raspberry Pi footprint (RP-008966-DP-1), expressed in gm's frame:
# local -X is the antenna edge, (lx, ly) = (y_official, -x_official).
# Counter-clockwise numbering seen from the component side; 1.5 mm pitch;
# lands 1.0 x 2.0 with 0.5 mm overhang past the module edge.
def _rm2_pad_plan():
    plan = []
    for n in range(1, 8):
        plan.append((n, -2.55 + 1.5 * (n - 1), 6.75, 1.0, 2.0))
    for n in range(8, 15):
        plan.append((n, 7.75, 4.5 - 1.5 * (n - 8), 2.0, 1.0))
    for n in range(15, 22):
        plan.append((n, 6.45 - 1.5 * (n - 15), -6.75, 1.0, 2.0))
    return plan


RM2_PLAN = _rm2_pad_plan()
assert len(RM2_PLAN) == 21


def fp_rm2_mini(ref, x, y, path_uuid, rot=0, ref_at=(-13.0, -7.0),
                val_at=(-13.0, 7.5), keepout_text=True):
    """gm.fp_rm2 with the official pad geometry. Nets stay by pin number."""
    s = gm.fp_header("kbd:RM2_RADIO_MODULE_2", ref, "RMC20452T", x, y, rot,
                     ref_at=ref_at, path_uuid=path_uuid, val_at=val_at)
    default = {pin: d for pin, _px, _py, d in gm.RM2_PADS}
    b = []
    for pin, px, py, sx, sy in RM2_PLAN:
        n = "GND" if pin in gm.RM2_GND_PINS else default[pin]
        b.append(gm.pad(pin, "smd", "rect", px, py, sx, sy,
                        '"F.Cu" "F.Paste" "F.Mask"', n, rot=rot))
    # body 14.5 x 16.5
    b.append(gm.fprect(-8.25, -7.25, 8.25, 7.25, "F.Fab"))
    # courtyard encloses the pad overhang (copper to lx 8.75, ly +-7.75) + 0.3
    b.append(gm.fprect(-8.55, -8.05, 9.05, 8.05, "F.CrtYd", 0.05))
    # silk: corner brackets on the antenna end (as gm), clear of pad copper
    b.append(gm.fpline(-8.25, -7.25, -6.5, -7.25, "F.SilkS"))
    b.append(gm.fpline(-8.25, 7.25, -6.5, 7.25, "F.SilkS"))
    b.append(gm.fpline(-8.25, -7.25, -8.25, -5.5, "F.SilkS"))
    b.append(gm.fpline(-8.25, 7.25, -8.25, 5.5, "F.SilkS"))
    # pin-1 mark: a dot on the module-body side of pad 1, clear of copper
    b.append(f'    (fp_circle (center -4.0 6.75) (end -3.8 6.75) (stroke (width 0.15) '
             f'(type solid)) (fill none) (layer "F.SilkS") '
             f'(uuid "{gm.U("rm2pin1", ref)}"))')
    if keepout_text:
        b.append(f'''    (fp_text user "RF KEEPOUT" (at -8.4 0 {(90 + rot) % 360:g}) (layer "F.SilkS") (uuid "{gm.U('rm2txt',ref)}")
      (effects (font (size 1.0 1.0) (thickness 0.15))))''')
    return s + "\n".join(b) + "\n  )\n"


# ----------------------------------------------------------------- gateron
GATERON_POLY = [(-2.85, -2.85), (2.85, -2.85), (2.85, 2.2), (8.0, 2.2),
                (8.0, 8.25), (-9.8, 8.25), (-9.8, 2.2), (-2.85, 2.2)]
_BCRT_RE = re.compile(
    r'    \(fp_rect \(start [-\d.]+ [-\d.]+\) \(end [-\d.]+ [-\d.]+\) '
    r'\(stroke \(width [\d.]+\) \(type solid\)\) \(fill none\) '
    r'\(layer "B\.CrtYd"\) \(uuid "([^"]+)"\)\)')


def gateron_courtyard(fp_text):
    """Swap fp_gateron's B.CrtYd rect for the 8-point poly, keeping its uuid."""
    pts = " ".join(f"(xy {px:g} {py:g})" for px, py in GATERON_POLY)

    def sub(m):
        return (f'    (fp_poly (pts {pts}) (stroke (width 0.05) (type solid)) '
                f'(fill none) (layer "B.CrtYd") (uuid "{m.group(1)}"))')
    new, n = _BCRT_RE.subn(sub, fp_text)
    assert n == 1, f"expected exactly one B.CrtYd rect, replaced {n}"
    return new


def fp_gateron_mini(*a, **k):
    return gateron_courtyard(_ORIG["fp_gateron"](*a, **k))


# -------------------------------------------------------------------- hole
def fp_hole_mini(ref, x, y):
    s = _ORIG["fp_hole"](ref, x, y)
    old = "(attr exclude_from_pos_files exclude_from_bom)"
    assert s.count(old) == 1
    return s.replace(old, "(attr board_only exclude_from_pos_files "
                          "exclude_from_bom)")


# ------------------------------------------------------- fields, DNP, value
_DESC_RE = re.compile(
    r'(  \(property "Description" "[^"]*" \(at 0 0 0\) \(layer "([^"]+)"\) '
    r'\(hide yes\) \(uuid "[^"]+"\)\n    \(effects \(font \(size 1\.27 1\.27\)\)\)\)\n)')


def with_fields(fp_text, ref):
    """Add hidden MPN / Manufacturer / LCSC properties and set Value."""
    part = mini_parts.PARTS[ref]
    fp_text = _set_value(fp_text, part.value)
    m = _DESC_RE.search(fp_text)
    assert m, "no hidden Description property to anchor on"
    layer = m.group(2)
    add = ""
    for key, val in mini_parts.fields(ref).items():
        if not val:
            continue
        add += (f'  (property "{key}" "{val}" (at 0 0 0) (layer "{layer}") '
                f'(hide yes) (uuid "{gm.U("fpfield", ref, key)}")\n'
                f'    (effects (font (size 1.27 1.27))))\n')
    return fp_text[:m.end()] + add + fp_text[m.end():]


_LAYERS_RE = re.compile(r'\(layers ([^)]*)\)')


def dnp(fp_text):
    """Mark do-not-populate and drop paste from every pad (hand-soldered)."""
    out = []
    for line in fp_text.split("\n"):
        if line.lstrip().startswith("(pad "):
            def strip(m):
                toks = [t for t in re.findall(r'"[^"]*"', m.group(1))
                        if not t.strip('"').endswith("Paste")]
                return "(layers " + " ".join(toks) + ")"
            line = _LAYERS_RE.sub(strip, line)
        out.append(line)
    return _fmt_attr("\n".join(out), ["dnp"])


# ---------------------------------------------------------- 6 mm tact switch
# The stock SW_PUSH_6mm.step has its origin on pin 1; its pad field spans
# x 0..6.5, y 0..4.5 (board-y down), centroid (3.25, 2.25). gm's footprint is
# centred on the pad centroid, so the model must shift by -centroid. KiCad's
# model offset Y points up, hence (-3.25, +2.25).
BTN6MM_OFFSET = (-3.25, 2.25, 0)


def fp_btn6mm_mini(ref, val, x, y, rot, path_uuid, n1, n2, side="F"):
    s = _ORIG["fp_btn6mm"](ref, val, x, y, rot, path_uuid, n1, n2, side)
    old = gm.model(f"{gm.KICAD3D}/Button_Switch_THT.3dshapes/SW_PUSH_6mm.step")
    new = gm.model(f"{gm.KICAD3D}/Button_Switch_THT.3dshapes/SW_PUSH_6mm.step",
                   offset=BTN6MM_OFFSET)
    assert s.count(old) == 1
    return s.replace(old, new)


# -------------------------------------------------------------------- JST SH
def fp_jst_sh_mini(ref, x, y, rot, path_uuid, n1, n2):
    s = _ORIG["fp_jst_sh"](ref, x, y, rot, path_uuid, n1, n2)
    return _set_value(s, mini_parts.PARTS["J2"].value)


# ------------------------------------------------------------------ 0603
# gm's 0603 silk bars run +-1.48 mm, so two 0603s on the 3.1 mm pitch of the
# mini's back-side passive rows leave a 0.14 mm gap between bars: a
# silk_overlap warning for every neighbouring pair. Trim them to +-1.3 mm
# (still outside the pads, which end at +-1.225). The LED polarity bar at
# x -1.6 is a different line and stays.
SILK_0603_HALF = 1.3


def fp_0603_mini(*a, **k):
    s = _ORIG["fp_0603"](*a, **k)
    n = 0
    out = []
    for line in s.split("\n"):
        if line.lstrip().startswith("(fp_line") and "SilkS" in line \
                and "(start -1.48 " in line and "(end 1.48 " in line:
            line = line.replace("(start -1.48 ", f"(start -{SILK_0603_HALF:g} ")
            line = line.replace("(end 1.48 ", f"(end {SILK_0603_HALF:g} ")
            n += 1
        out.append(line)
    assert n == 2, f"expected 2 silk bars, trimmed {n}"
    return "\n".join(out)


# ---------------------------------------------------------- library override
def _crystal_lib(*a, **k):
    """Library entry: no nets, so n_gnd is None."""
    k.setdefault("n_gnd", None)
    return fp_crystal_3225_4p(*a, **k)


@contextlib.contextmanager
def lib_overrides(symbols_fn=None):
    """Swap gm's footprint builders (and optionally build_lib_symbols) for the
    mini ones, so gm.export_libs() writes corrected library footprints.

    `symbols_fn`, if given, replaces gm.build_lib_symbols (the schematic
    module supplies it). Everything, including gm's UUID counter, is restored
    in `finally`, so gm's own output is unaffected.
    """
    swaps = {
        "fp_gateron": fp_gateron_mini,
        "fp_crystal_smd": _crystal_lib,
        "fp_hole": fp_hole_mini,
        "fp_rm2": fp_rm2_mini,
        "fp_btn6mm": fp_btn6mm_mini,
        "fp_jst_sh": fp_jst_sh_mini,
        "fp_0603": fp_0603_mini,
    }
    if symbols_fn is not None:
        swaps["build_lib_symbols"] = symbols_fn
    saved = {k: getattr(gm, k) for k in swaps}
    ctr = gm._ctr[0]
    try:
        for k, v in swaps.items():
            setattr(gm, k, v)
        yield
    finally:
        for k, v in saved.items():
            setattr(gm, k, v)
        gm._ctr[0] = ctr
