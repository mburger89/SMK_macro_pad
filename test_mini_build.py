#!/usr/bin/env python3
"""Unit tests for build_mini.py gates (no KiCad needed)."""
import os
import sys
import tempfile

import build_mini as b


def v(t, sev):
    return {"type": t, "severity": sev}


def test_clean():
    assert b.drc_problems({"violations": [], "unconnected_items": [], "schematic_parity": []}) == []


def test_errors():
    p = b.drc_problems({"violations": [v("clearance", "error"), v("clearance", "error")]})
    assert len(p) == 1 and "2 DRC errors" in p[0] and "clearance x2" in p[0]


def test_unconnected_and_parity():
    p = b.drc_problems({"violations": [], "unconnected_items": [{}],
                        "schematic_parity": [{"type": "missing_footprint"}]})
    assert len(p) == 2 and any("unconnected" in x for x in p) and any("parity" in x for x in p)


def test_warnings():
    d = {"violations": [v("silk_overlap", "warning")]}
    assert "disallowed warnings" in b.drc_problems(d)[0]
    assert b.drc_problems(d, allowed={"silk_overlap"}) == []
    assert b.ALLOWED_WARNINGS == set()  # documented start state


def test_counts_and_erc():
    c = b.drc_counts({"violations": [v("a", "warning")], "unconnected_items": [1, 2]})
    assert c["warning:a"] == 1 and c["unconnected_items"] == 2
    e = {"sheets": [{"violations": [v("x", "error"), v("y", "warning")]}]}
    assert b.erc_error_count(e) == 1


def test_lock_refusal():
    with tempfile.TemporaryDirectory() as r:
        os.makedirs(os.path.join(r, "smk_macropad_mini"))
        os.makedirs(os.path.join(r, "smk_macropad"))
        assert b.find_locks(r) == []
        open(os.path.join(r, "smk_macropad", "~x.kicad_pcb.lck"), "w").close()
        assert len(b.find_locks(r)) == 1
        try:
            b.build(type("A", (), dict(root=r, workdir=os.path.join(r, "w"), no_install=True,
                                       skip_labels=True, keep=False))())
            assert False, "should refuse"
        except b.BuildError as e:
            assert "lock files" in str(e)


def test_step_order():
    src = open(b.__file__).read()
    assert src.index('"7 ERC gate"') < src.index('"9 install"')
    assert src.index('"8 safety"') < src.index('"9 install"')


def test_restore_on_failure():
    with tempfile.TemporaryDirectory() as r:
        prj = os.path.join(r, "smk_macropad_mini")
        os.makedirs(prj)
        os.makedirs(os.path.join(r, "smk_macropad"))
        open(os.path.join(prj, "a.txt"), "w").write("orig")
        a = type("A", (), dict(root=r, workdir=os.path.join(r, "w"), no_install=False,
                               skip_labels=True, keep=False))()
        try:
            b.build(a)   # no generator in r: step 2 fails after the backup
            assert False
        except b.BuildError:
            pass
        assert open(os.path.join(prj, "a.txt")).read() == "orig"


TESTS = [v_ for k, v_ in sorted(globals().items()) if k.startswith("test_")]

if __name__ == "__main__":
    fails = 0
    for t in TESTS:
        try:
            t()
            print("ok   %s" % t.__name__)
        except Exception as e:  # noqa
            fails += 1
            print("FAIL %s: %r" % (t.__name__, e))
    print("%d tests, %d failed" % (len(TESTS), fails))
    sys.exit(1 if fails else 0)
