#!/usr/bin/env python3
"""Export JLCPCB fabrication + assembly files for the mini board.

Produces, in --outdir (default smk_macropad_mini/fab/):
  gerbers.zip      Gerbers (Protel extensions) + Excellon drills + drill map
  jlc_bom.csv      Comment,Designator,Footprint,LCSC Part #
  jlc_cpl.csv      Designator,Mid X,Mid Y,Layer,Rotation
  cpl_review.md    per-part rotation audit + JLC preview checklist
  order_notes.md   JLC order options

Stdlib only, Python 3.9 compatible.  kicad-cli 10.x required.

Bottom-side rotation convention (ASSUMPTION, verify in JLC preview)
-------------------------------------------------------------------
kicad-cli `pcb export pos` (without --bottom-negate-x) writes the raw KiCad
footprint orientation and the true board X.  The kicad-jlcpcb-tools plugin
(fabrication.py, `_rotation_for_match`) feeds JLC exactly this way and mirrors
bottom parts as `rot = (180 - kicad_rot) % 360` before adding the correction
from its database; X is not negated.  We follow that: JLC's bottom CPL angle
is measured as if looking through the board from the top.  The per-footprint
offset from ROT_OFFSET is then added on top, per side.  This cannot be
verified offline, hence cpl_review.md and the mandatory preview check.

ROT_OFFSET provenance: seeded from memory of the rotation database used by
github.com/Bouni/kicad-jlcpcb-tools (regex patterns such as ^SOT-23 -> 180,
^SOIC- / ^QFN- / ^TQFP- -> 270, ^D_SOD-123 -> 180, ^LED_0603 -> 180,
^USB_C_Receptacle_HRO_TYPE-C-31-M-12 -> 180).  The DB is a runtime download in
the plugin and could not be fetched offline, so every non-zero entry and every
entry marked "unverified" must be confirmed in JLC's preview.
"""
import argparse
import csv
import importlib
import io
import os
import re
import subprocess
import sys
import zipfile

KICAD_CLI = "/opt/homebrew/bin/kicad-cli"
HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_OUTDIR = os.path.join(HERE, "smk_macropad_mini", "fab")

GERBER_LAYERS = ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu", "F.Paste", "B.Paste",
                 "F.SilkS", "B.SilkS", "F.Mask", "B.Mask", "Edge.Cuts"]

# Per-footprint, per-side extra rotation (degrees) added AFTER the bottom
# mirroring done in jlc_rotation().  Keyed by footprint name (no library
# prefix).  Missing "bottom" falls back to "top" (what the plugin DB does).
ROT_OFFSET = {
    "RC_0603": {"top": 0},
    "LED_0603": {"top": 180},                    # DB: ^LED_0603 180
    "D_SOD-123_Back": {"top": 180},              # DB: ^D_SOD-123 180
    "SOT-23": {"top": 180},                      # DB: ^SOT-23 180
    "SOT-23-5": {"top": 180},
    "SOT-23-6": {"top": 180},
    "RP2040_QFN56": {"top": 270},                # DB: ^QFN- 270 (unverified; skill says 90)
    "FLASH_USON8": {"top": 270},                 # unverified guess (DB: ^USON-/SOIC- 270)
    "XTAL_3225": {"top": 0},                     # unverified; check pad 1 in preview
    "USB_C_Receptacle_HRO_TYPE-C-31-M-12": {"top": 180},  # DB entry, unverified
    "JST_SH_SM02B_2pin_Back": {"top": 0},        # unverified
    "SW_PUSH_6mm_THT": {"top": 0},
    "SW_Slide_MSK12C02": {"top": 0},
    "SWD_HEADER_1x03": {"top": 0},
    "SW_Gateron_KS33_HS": {"top": 0},            # DNP, hand soldered
    "RM2_RADIO_MODULE_2": {"top": 0},            # DNP, hand soldered
}
UNVERIFIED = {"RP2040_QFN56", "FLASH_USON8", "XTAL_3225",
              "USB_C_Receptacle_HRO_TYPE-C-31-M-12", "JST_SH_SM02B_2pin_Back"}


class FabError(Exception):
    pass


def natural_key(ref):
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", ref)]


def strip_lib(fp):
    return fp.split(":", 1)[-1]


# --------------------------------------------------------------- rotation
def jlc_rotation(ref, footprint, side, kicad_rot):
    """Single place for all CPL rotation logic.

    side is "top" or "bottom".  Returns (offset, final_rotation) with the
    final rotation normalised to [0, 360).
    """
    side = side.lower()
    if side not in ("top", "bottom"):
        raise FabError("bad side %r for %s" % (side, ref))
    entry = ROT_OFFSET.get(strip_lib(footprint), {})
    offset = entry.get(side, entry.get("top", 0))
    base = float(kicad_rot)
    if side == "bottom":
        base = 180.0 - base          # mirror, see module docstring
    final = (base + offset) % 360.0
    final = round(final, 4)
    if final == 360.0:
        final = 0.0
    return offset, final


# ------------------------------------------------------------- kicad-cli
def run_cli(args):
    p = subprocess.run([KICAD_CLI] + args, stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, universal_newlines=True)
    if p.returncode != 0:
        raise FabError("kicad-cli %s failed (%d):\n%s\n%s"
                       % (" ".join(args[:3]), p.returncode, p.stdout, p.stderr))
    return p.stdout


def export_gerbers(board, outdir):
    gdir = os.path.join(outdir, "gerbers")
    os.makedirs(gdir, exist_ok=True)
    for f in os.listdir(gdir):
        os.remove(os.path.join(gdir, f))
    run_cli(["pcb", "export", "gerbers", "--layers", ",".join(GERBER_LAYERS),
             "-o", gdir, board])
    run_cli(["pcb", "export", "drill", "--format", "excellon",
             "--excellon-units", "mm", "--excellon-separate-th",
             "--generate-map", "--map-format", "pdf", "-o", gdir + os.sep, board])
    zpath = os.path.join(outdir, "gerbers.zip")
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(os.listdir(gdir)):
            z.write(os.path.join(gdir, f), f)
    return zpath


def read_bom_rows(sch, tmp):
    out = os.path.join(tmp, "bom_raw.csv")
    run_cli(["sch", "export", "bom", "--fields", "Reference,Value,Footprint,LCSC,DNP",
             "--labels", "Reference,Value,Footprint,LCSC,DNP",
             "--exclude-dnp", "--ref-range-delimiter", "", "-o", out, sch])
    with open(out, newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    # kicad may list several refs in one row when grouped; split them.
    flat = []
    for r in rows:
        for ref in re.split(r"[,\s]+", r["Reference"].strip()):
            if ref:
                flat.append({"ref": ref, "value": r["Value"].strip(),
                             "footprint": strip_lib(r["Footprint"].strip()),
                             "lcsc": r["LCSC"].strip(),
                             "dnp": r.get("DNP", "").strip()})
    return flat


def group_bom(rows):
    """Group by (value, footprint, lcsc) -> list of JLC BOM rows."""
    groups = {}
    for r in rows:
        groups.setdefault((r["value"], r["footprint"], r["lcsc"]), []).append(r["ref"])
    out = []
    for (value, fp, lcsc), refs in groups.items():
        refs = sorted(refs, key=natural_key)
        out.append({"Comment": value, "Designator": ",".join(refs),
                    "Footprint": fp, "LCSC Part #": lcsc, "_refs": refs})
    out.sort(key=lambda g: natural_key(g["_refs"][0]))
    return out


def write_bom(groups, path):
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["Comment", "Designator", "Footprint", "LCSC Part #"])
        for g in groups:
            w.writerow([g["Comment"], g["Designator"], g["Footprint"], g["LCSC Part #"]])


def read_cpl_rows(board, tmp):
    out = os.path.join(tmp, "pos_raw.csv")
    run_cli(["pcb", "export", "pos", "--format", "csv", "--units", "mm",
             "--side", "both", "--exclude-dnp", "-o", out, board])
    with open(out, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def build_cpl(raw_rows, dnp_refs):
    cpl, review = [], []
    for r in raw_rows:
        ref = r["Ref"]
        if re.match(r"^H\d", ref) or ref in dnp_refs:
            continue
        side = r["Side"].strip().lower()
        fp = strip_lib(r["Package"])
        krot = float(r["Rot"])
        off, final = jlc_rotation(ref, fp, side, krot)
        cpl.append({"Designator": ref, "Mid X": "%.4f" % float(r["PosX"]),
                    "Mid Y": "%.4f" % float(r["PosY"]),
                    "Layer": "Top" if side == "top" else "Bottom",
                    "Rotation": "%g" % final})
        review.append({"ref": ref, "fp": fp, "side": side, "krot": krot,
                       "off": off, "final": final})
    cpl.sort(key=lambda r: natural_key(r["Designator"]))
    review.sort(key=lambda r: natural_key(r["ref"]))
    return cpl, review


def write_cpl(cpl, path):
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["Designator", "Mid X", "Mid Y", "Layer", "Rotation"])
        w.writeheader()
        w.writerows(cpl)


def check_sets(cpl_refs, bom_refs):
    cpl_refs, bom_refs = set(cpl_refs), set(bom_refs)
    if cpl_refs != bom_refs:
        raise FabError("CPL/BOM designator mismatch: only in CPL %s; only in BOM %s"
                       % (sorted(cpl_refs - bom_refs, key=natural_key),
                          sorted(bom_refs - cpl_refs, key=natural_key)))


# ------------------------------------------------------------ cross-check
def load_parts(modname):
    try:
        return importlib.import_module(modname)
    except ImportError as e:
        sys.stderr.write("\n" + "!" * 70 + "\n"
                         "WARNING: cannot import %r (%s).\n"
                         "WARNING: BOM/PARTS CROSS-CHECK SKIPPED. Do NOT order from this output.\n"
                         % (modname, e) + "!" * 70 + "\n\n")
        return None


def cross_check(bom_rows, parts_mod):
    """Return list of problems (empty = ok)."""
    problems = []
    parts = parts_mod.PARTS
    dnp = set(parts_mod.DNP_REFS)
    board_only = set(parts_mod.BOARD_ONLY)
    by_ref = {r["ref"]: r for r in bom_rows}
    for ref, r in sorted(by_ref.items(), key=lambda kv: natural_key(kv[0])):
        if ref in dnp:
            problems.append("DNP ref %s is in the BOM" % ref)
        if re.match(r"^H\d", ref) or ref in board_only:
            problems.append("board-only ref %s is in the BOM" % ref)
        if not r["lcsc"]:
            problems.append("%s has no LCSC number" % ref)
        p = parts.get(ref)
        if p is None:
            problems.append("%s is in the BOM but not in PARTS" % ref)
            continue
        if p.value != r["value"]:
            problems.append("%s value mismatch: schematic %r vs PARTS %r"
                            % (ref, r["value"], p.value))
        if getattr(p, "lcsc", None) and p.lcsc != r["lcsc"]:
            problems.append("%s LCSC mismatch: schematic %r vs PARTS %r"
                            % (ref, r["lcsc"], p.lcsc))
    expected = {ref for ref, p in parts.items()
                if ref not in dnp and ref not in board_only and not getattr(p, "dnp", False)}
    for ref in sorted(expected - set(by_ref), key=natural_key):
        problems.append("%s expected in BOM (PARTS) but missing" % ref)
    return problems


# --------------------------------------------------------------- reports
def write_review(review, path):
    lines = ["# CPL rotation review", "",
             "Generated by export_fab_mini.py. Bottom convention: final = (180 - KiCad rot + offset) mod 360;",
             "top: final = (KiCad rot + offset) mod 360. Offsets come from `ROT_OFFSET` (unverified until",
             "checked in JLC's preview).", "",
             "| Ref | Footprint | Side | KiCad rot | Offset | Final rot |",
             "|---|---|---|---|---|---|"]
    for r in review:
        lines.append("| %s | %s | %s | %g | %g | %g |" % (r["ref"], r["fp"], r["side"],
                                                          r["krot"], r["off"], r["final"]))
    combos = sorted({(r["fp"], r["side"]) for r in review})
    lines += ["", "## Checklist before paying", "",
              "Upload gerbers.zip, jlc_bom.csv and jlc_cpl.csv to JLC and open the PCBA preview.",
              "For every unique footprint x side below, zoom in and confirm pin 1 / polarity and",
              "body orientation match the board. Put any correction back into `ROT_OFFSET`.", ""]
    for fp, side in combos:
        flag = " (offset unverified)" if fp in UNVERIFIED else ""
        lines.append("- [ ] %s on %s%s" % (fp, side, flag))
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")


ORDER_NOTES = """# JLCPCB order options

- 4 layers, 1.6 mm, JLC04161H-7628 stackup, 1 oz outer copper
- Vias tented
- PCBA: Standard, assemble both sides
- Edge rails, fiducials and tooling holes added by JLC
- Confirm parts placement in the preview (see cpl_review.md)
- THT: JLC solders SW18/SW19 (TS665CJ; verify its pitch) and J3
- Hand-soldered by you, not in BOM/CPL: RM2 (U6) and the KS-33 sockets (SW1-16)
"""


# ------------------------------------------------------------------ main
def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--board", default=os.path.join(HERE, "smk_macropad_mini", "smk_macropad_mini.kicad_pcb"))
    ap.add_argument("--sch", default=os.path.join(HERE, "smk_macropad_mini", "smk_macropad_mini.kicad_sch"))
    ap.add_argument("--outdir", default=DEFAULT_OUTDIR)
    ap.add_argument("--parts-module", default="mini_parts")
    a = ap.parse_args(argv)
    os.makedirs(a.outdir, exist_ok=True)
    sys.path.insert(0, HERE)
    try:
        parts_mod = load_parts(a.parts_module)
        dnp_refs = set(parts_mod.DNP_REFS) if parts_mod else set()
        bom_rows = read_bom_rows(a.sch, a.outdir)
        if parts_mod:
            problems = cross_check(bom_rows, parts_mod)
            if problems:
                raise FabError("BOM cross-check failed:\n  " + "\n  ".join(problems))
        else:
            for r in bom_rows:
                if re.match(r"^H\d", r["ref"]):
                    raise FabError("H* ref %s in BOM" % r["ref"])
                if r["dnp"] and r["dnp"].lower() not in ("0", "false", "no"):
                    raise FabError("DNP ref %s in BOM" % r["ref"])
            missing = [r["ref"] for r in bom_rows if not r["lcsc"]]
            if missing:
                sys.stderr.write("WARNING: %d parts have no LCSC number (%s...)\n"
                                 % (len(missing), ",".join(missing[:5])))
        groups = group_bom(bom_rows)
        write_bom(groups, os.path.join(a.outdir, "jlc_bom.csv"))
        cpl, review = build_cpl(read_cpl_rows(a.board, a.outdir), dnp_refs)
        check_sets([c["Designator"] for c in cpl], [r["ref"] for r in bom_rows])
        write_cpl(cpl, os.path.join(a.outdir, "jlc_cpl.csv"))
        write_review(review, os.path.join(a.outdir, "cpl_review.md"))
        with open(os.path.join(a.outdir, "order_notes.md"), "w", encoding="utf-8") as fh:
            fh.write(ORDER_NOTES)
        zpath = export_gerbers(a.board, a.outdir)
        for tmpf in ("bom_raw.csv", "pos_raw.csv"):
            try:
                os.remove(os.path.join(a.outdir, tmpf))
            except OSError:
                pass
    except FabError as e:
        sys.stderr.write("ERROR: %s\n" % e)
        return 1
    print("wrote %s, jlc_bom.csv, jlc_cpl.csv, cpl_review.md, order_notes.md in %s"
          % (os.path.basename(zpath), a.outdir))
    return 0


if __name__ == "__main__":
    sys.exit(main())
