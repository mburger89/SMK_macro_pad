#!/usr/bin/env python3
"""Tests for mini_parts.py. Plain asserts; run `python3 test_mini_parts.py`."""
import re
import sys
import generate_macropad as gm
import generate_macropad_mini as mini
import mini_parts as mp

NEW_REFS = {"R13", "R14", "R15", "R16", "C23", "C24"}


def _placed():
    gm.FPBOX.clear()
    mini.build_pcb()
    return set(mini.PLACED)


def test_every_placed_ref_has_entry():
    missing = (_placed() | NEW_REFS) - set(mp.PARTS)
    assert not missing, sorted(missing)


def test_lcsc_numbers():
    for ref, p in mp.PARTS.items():
        if ref in mp.DNP_REFS or ref in mp.BOARD_ONLY:
            continue
        assert re.match(r"^C\d+$", p.lcsc), (ref, p.lcsc)


def test_dnp_set_exact():
    assert mp.DNP_REFS == {"U6"} | {f"SW{i}" for i in range(1, 17)}
    assert {r for r, p in mp.PARTS.items() if p.dnp} == mp.DNP_REFS
    for r in mp.DNP_REFS:
        assert mp.PARTS[r].lcsc == "" and mp.PARTS[r].mpn, r


def test_board_only():
    assert mp.BOARD_ONLY == {"H1", "H2", "H3", "H4"}
    assert mp.BOARD_ONLY <= set(mp.PARTS)


def test_fields():
    for ref in mp.PARTS:
        f = mp.fields(ref)
        assert set(f) == {"MPN", "Manufacturer", "LCSC"}, ref
    assert mp.fields("Q1")["LCSC"] == "C15127"


def test_decisions():
    P = mp.PARTS
    assert P["R3"].value == "6.8k"
    assert P["SW19"].value == "BOOTSEL"
    assert P["U2"].value == "MCP73831-2ACI/OT"
    assert P["C20"].value == P["C21"].value == "15p"
    assert P["U5"].lcsc == "C2986331" and "fp_flash8" in P["U5"].note
    assert P["J3"].lcsc != "C5156075"
    assert P["LED1"].lcsc == "C2286"
    assert re.match(r"^\d{4}-\d{2}-\d{2}$", mp.VERIFIED)


TESTS = [(n[5:].replace("_", " "), f) for n, f in sorted(globals().items())
         if n.startswith("test_") and callable(f)]

if __name__ == "__main__":
    bad = 0
    for name, fn in TESTS:
        try:
            fn()
            print(f"  ok   {name}")
        except Exception as e:
            bad += 1
            print(f"  FAIL {name}: {e!r}")
    print(f"{len(TESTS) - bad}/{len(TESTS)} passed")
    sys.exit(1 if bad else 0)
