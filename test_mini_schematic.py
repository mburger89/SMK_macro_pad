#!/usr/bin/env python3
"""Tests for mini_schematic.py. Plain asserts; run `python3 test_mini_schematic.py`.

ERC / netlist checks need kicad-cli and are skipped (with a note) when it is
not installed.
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile

import generate_macropad as gm
import mini_parts as mp
import mini_schematic as ms

HERE = os.path.dirname(os.path.abspath(__file__))
MINI_DIR = os.path.join(HERE, "smk_macropad_mini")
GM_LEN, GM_SHA = 486269, "c3b6c0a73de0d4c6531e2ac2619e9d469ef9a0bfdfe20ec6113861d72180200b"

_SCH = ms.build_schematic_mini()


def _kicad_cli():
    for c in (shutil.which("kicad-cli"), "/opt/homebrew/bin/kicad-cli"):
        if c and os.path.exists(c):
            return c
    return None


def _project(tmp):
    """Write the mini sheet + libs + project files into `tmp`."""
    with open(os.path.join(tmp, "smk_macropad_mini.kicad_sch"), "w") as f:
        f.write(ms.build_schematic_mini())
    sym = ms.build_lib_symbols_mini(include_power_flag=False).replace('(symbol "kbd:', '(symbol "')
    with open(os.path.join(tmp, "kbd.kicad_sym"), "w") as f:
        f.write('(kicad_symbol_lib (version 20231120) (generator "kicad_symbol_editor") '
                '(generator_version "8.0")\n' + sym + ')\n')
    for n in ("smk_macropad_mini.kicad_pro", "sym-lib-table", "fp-lib-table"):
        src = os.path.join(MINI_DIR, n)
        if os.path.exists(src):
            shutil.copy(src, tmp)
    pretty = os.path.join(MINI_DIR, "kbd.pretty")
    if os.path.isdir(pretty):
        shutil.copytree(pretty, os.path.join(tmp, "kbd.pretty"))
    return os.path.join(tmp, "smk_macropad_mini.kicad_sch")


def _sexpr(text):
    toks = re.findall(r'\(|\)|"(?:[^"\\]|\\.)*"|[^\s()]+', text)
    i = 0

    def rd():
        nonlocal i
        i += 1
        out = []
        while toks[i] != ')':
            if toks[i] == '(':
                out.append(rd())
            else:
                out.append(toks[i].strip('"'))
                i += 1
        i += 1
        return out
    return rd()


_NETLIST = {}


def _netlist():
    """{net name: [(ref, pin), ...]} from kicad-cli, or None if unavailable."""
    if "n" in _NETLIST:
        return _NETLIST["n"]
    cli = _kicad_cli()
    if not cli:
        _NETLIST["n"] = None
        return None
    with tempfile.TemporaryDirectory() as tmp:
        sch = _project(tmp)
        out = os.path.join(tmp, "n.net")
        subprocess.run([cli, "sch", "export", "netlist", "--format", "kicadsexpr",
                        "-o", out, sch], check=True, capture_output=True)
        root = _sexpr(open(out).read())
    d = {}
    for sec in root:
        if isinstance(sec, list) and sec and sec[0] == "nets":
            for n in sec[1:]:
                name = [x for x in n if isinstance(x, list) and x[0] == "name"][0][1]
                d[name] = [(x[1][1], x[2][1]) for x in n
                           if isinstance(x, list) and x[0] == "node"]
    _NETLIST["n"] = d
    return d


def _pins_of(nets, ref):
    return {p: n for n, l in nets.items() for r, p in l if r == ref}


# ------------------------------------------------------------------ text
def test_connectivity_check_passes():
    with tempfile.TemporaryDirectory() as tmp:
        sch = _project(tmp)
        msg = gm.check_schematic(sch, os.path.join(tmp, "kbd.kicad_sym"))
        assert "every one landed" in msg, msg
        gm.check_parens(open(sch).read(), "sch")


def test_no_vreg_vin_net():
    assert '(global_label "VREG_VIN"' not in _SCH
    assert "VREG_VIN" not in ms.NETS_MINI
    # U1 pin 44 itself still exists in the symbol, but lands on +3V3
    assert (44, "VREG_VIN", "+3V3") in ms.RP2040_PINOUT_MINI


def test_key_labels():
    names = re.findall(r'\(global_label "(N_R\dC\d)" \(shape passive\)', _SCH)
    assert sorted(names) == sorted(f"N_R{r}C{c}" for r in range(4) for c in range(4)), names


def test_four_pwr_flags():
    flags = re.findall(r'\(lib_id "power:PWR_FLAG"\)', _SCH)
    assert len(flags) == 4, len(flags)
    assert _SCH.count('(symbol "power:PWR_FLAG"') == 1


def test_values_fields_footprints():
    seen = {}
    for m in re.finditer(r'\n  \(symbol \(lib_id "kbd:(\w[^"]*)"\)(.*?)\n  \)', _SCH, re.S):
        lib, body = m.groups()
        ref = re.search(r'\(property "Reference" "([^"]+)"', body).group(1)
        if ref.startswith("#"):
            continue
        val = re.search(r'\(property "Value" "([^"]*)"', body).group(1)
        fp = re.search(r'\(property "Footprint" "([^"]*)"', body).group(1)
        seen[ref] = (val, fp, body)
    expect = set(mp.PARTS) - mp.BOARD_ONLY
    assert set(seen) == expect, (sorted(set(seen) ^ expect))
    for ref, (val, fp, body) in seen.items():
        p = mp.PARTS[ref]
        assert val == p.value, (ref, val, p.value)
        want_fp = ms._FP_OVERRIDE.get(ref, p.lib_fp)
        assert fp == want_fp, (ref, fp, want_fp)
        for k, v in mp.fields(ref).items():
            assert f'(property "{k}" "{v}"' in body, (ref, k)
        dnp = "(dnp yes)" in body
        assert dnp == (ref in mp.DNP_REFS), ref


def test_unconnected_names():
    assert ms.unconnected_net("U1", "GPIO20/UART1_TX", 31) == \
        "unconnected-(U1-GPIO20{slash}UART1_TX-Pad31)"
    assert len(ms.NC_PAD_NETS) == 19 and len(set(ms.NC_PAD_NETS.values())) == 19
    u1 = sorted(int(p) for (r, p) in ms.NC_PAD_NETS if r == "U1")
    assert u1 == list(range(12, 19)) + list(range(27, 33)) + [34, 39, 40], u1
    assert ("J1", "A8") in ms.NC_PAD_NETS and ("J1", "B8") in ms.NC_PAD_NETS
    assert ms.NC_PAD_NETS[("U3", "4")] == "unconnected-(U3-NC-Pad4)"


def test_nets_mini():
    base = [n for n in gm.NETS if n != "VREG_VIN"]
    assert ms.NETS_MINI[:len(base)] == base
    assert ms.NETS_MINI[len(base):len(base) + 3] == ["XOUT_XTAL", "USB_DP_MCU", "USB_DM_MCU"]
    assert ms.NETS_MINI[len(base) + 3:] == list(ms.NC_PAD_NETS.values())
    neti, rown, coln, keynet = ms.net_tables()
    assert ms.NETS_MINI[rown[2]] == "ROW2" and ms.NETS_MINI[coln[3]] == "COL3"
    assert ms.NETS_MINI[keynet[(1, 2)]] == "N_R1C2"


def test_lib_symbol_postprocessing():
    lib = ms.build_lib_symbols_mini()
    i, j = ms._top_block_span(lib, '    (symbol "kbd:RP2040"')
    rp = lib[i:j]
    types = {int(n): t for t, n in re.findall(
        r'\(pin (\w+) line \(at [^)]*\) \(length [^)]*\)\s*\n\s*\(name "[^"]*" [^\n]*\n'
        r'\s*\(number "(\d+)"', rp)}
    for n in (1, 10, 22, 33, 42, 49, 48, 23, 50, 43, 44):
        assert types[n] == "power_in", (n, types[n])
    assert types[45] == "power_out" and types[19] == "input"
    assert sum(1 for t in types.values() if t != "bidirectional") == 14   # +EPAD power_in
    # RM2: hidden GND pins stacked on pin 1
    i, j = ms._top_block_span(lib, '    (symbol "kbd:RM2_MODULE"')
    rm = lib[i:j]
    for n in ("4", "7", "11", "15", "21"):
        assert re.search(r'\(pin power_in line \(at 0 -8.89 90\) \(length 2.54\) hide\s*\n'
                         r'\s*\(name "GND"[^\n]*\n\s*\(number "%s"' % n, rm), n
    assert 'pin power_in line (at 0 -8.89 90) (length 2.54)\n' in rm      # pin 1 visible
    u6 = re.search(r'\(symbol \(lib_id "kbd:RM2_MODULE"\).*?\n  \)', _SCH, re.S).group(0)
    for n in ("1", "4", "7", "11", "15", "21"):
        assert f'(pin "{n}"' in u6, n
    # new symbols
    assert '(symbol "kbd:XTAL_GND24"' in lib and '(symbol "power:PWR_FLAG"' in lib
    assert '(symbol "power:PWR_FLAG"' not in ms.build_lib_symbols_mini(False)
    assert "DMG3415U" not in lib
    xt = lib[lib.index('(symbol "kbd:XTAL_GND24"'):]
    xt = xt[:xt.index('(symbol "kbd:RM2_MODULE"')]
    assert len(re.findall(r'\(pin passive line', xt)) == 4


def test_gm_untouched_in_process():
    """gm's own uuid counters are not reset by build_schematic, so a second gm
    build in one process legitimately differs. Run the check in a fresh process:
    my builders first, then gm's hash, which must still be the baseline."""
    code = ("import hashlib,generate_macropad as gm,mini_schematic as ms\n"
            "ms.build_schematic_mini(); ms.build_lib_symbols_mini()\n"
            "assert (gm._ctr[0], gm._pwr_ctr[0]) == (0, 0)\n"
            "gm.FPBOX.clear()\n"
            "t=gm.build_schematic()+gm.build_pcb()+gm.build_pro()+gm.build_dru(0.15)\n"
            "print(len(t), hashlib.sha256(t.encode()).hexdigest())\n")
    out = subprocess.run([sys.executable, "-B", "-c", code], cwd=HERE, check=True,
                         capture_output=True, text=True).stdout.split("\n")[-2]
    assert out == "%d %s" % (GM_LEN, GM_SHA), out


# ---------------------------------------------------------------- kicad-cli
def test_netlist_checks():
    nets = _netlist()
    if nets is None:
        print("    (kicad-cli not found: skipped)")
        return
    assert _pins_of(nets, "Q1") == {"1": "VBUS", "2": "VSYS", "3": "BAT+"}
    assert not [n for n in nets if "VREG" in n]
    assert _pins_of(nets, "C10") == {"1": "+3V3", "2": "GND"}
    assert sorted(n for n in nets if re.fullmatch(r"N_R\dC\d", n)) == \
        sorted(f"N_R{r}C{c}" for r in range(4) for c in range(4))
    u1 = _pins_of(nets, "U1")
    assert u1["44"] == "+3V3" and u1["46"] == "USB_DM_MCU" and u1["47"] == "USB_DP_MCU"
    assert _pins_of(nets, "Y1") == {"1": "XIN", "2": "GND", "3": "XOUT_XTAL", "4": "GND"}
    assert _pins_of(nets, "R16") == {"1": "XOUT", "2": "XOUT_XTAL"}
    assert _pins_of(nets, "C20") == {"1": "XIN", "2": "GND"}
    assert _pins_of(nets, "C21") == {"1": "XOUT_XTAL", "2": "GND"}
    assert _pins_of(nets, "R14") == {"1": "USB_DP", "2": "USB_DP_MCU"}
    assert _pins_of(nets, "R15") == {"1": "USB_DM", "2": "USB_DM_MCU"}
    assert _pins_of(nets, "R13") == {"1": "VBUS", "2": "GND"}
    for c in ("C23", "C24"):
        assert _pins_of(nets, c) == {"1": "+3V3", "2": "GND"}
    assert {p for r, p in nets["USB_DP"] if r == "U4"} == {"3", "4"}
    nc = {n: l for n, l in nets.items() if n.startswith("unconnected-")}
    assert set(nc) == set(ms.NC_PAD_NETS.values()), set(nc) ^ set(ms.NC_PAD_NETS.values())
    for (ref, pad), name in ms.NC_PAD_NETS.items():
        assert nc[name] == [(ref, pad)], (name, nc[name])
    assert set(nets) - {""} == set(ms.NETS_MINI) - {""}


def test_erc_clean():
    cli = _kicad_cli()
    if not cli:
        print("    (kicad-cli not found: skipped)")
        return
    import json
    with tempfile.TemporaryDirectory() as tmp:
        sch = _project(tmp)
        out = os.path.join(tmp, "erc.json")
        subprocess.run([cli, "sch", "erc", "--format", "json", "--severity-error",
                        "--severity-warning", "-o", out, sch],
                       check=True, capture_output=True)
        d = json.load(open(out))
    bad = [(v["severity"], v["type"], v["description"])
           for s in d["sheets"] for v in s["violations"]]
    assert not bad, bad[:10]


TESTS = [test_connectivity_check_passes, test_no_vreg_vin_net, test_key_labels,
         test_four_pwr_flags, test_values_fields_footprints, test_unconnected_names,
         test_nets_mini, test_lib_symbol_postprocessing, test_gm_untouched_in_process,
         test_netlist_checks, test_erc_clean]


def main():
    failed = 0
    for t in TESTS:
        try:
            t()
            print("PASS", t.__name__)
        except Exception as e:  # noqa: BLE001
            failed += 1
            print("FAIL", t.__name__, "--", repr(e)[:300])
    print("%d/%d passed" % (len(TESTS) - failed, len(TESTS)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
