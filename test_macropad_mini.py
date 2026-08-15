#!/usr/bin/env python3
"""Unit tests for the macropad mini variant.

No pytest in this repo -- plain asserts, run with `python3 test_macropad_mini.py`.
"""
import sys
import generate_macropad as gm

FAILURES = []

def check(name, fn):
    try:
        fn()
        print(f"  ok   {name}")
    except Exception as e:
        FAILURES.append((name, e))
        print(f"  FAIL {name}: {e}")


# ---------------------------------------------------------- check_parens
def test_parens_balanced():
    out = gm.check_parens('(a (b "c)d") e)', "t")
    assert "end=0" in out, out

def test_parens_quote_aware():
    # The board title really does contain parentheses. A counter that is not
    # quote-aware mis-slices the file; this string must still read as balanced.
    gm.check_parens('(title "SMK Macro Pad (rev A)")', "t")

def test_parens_unbalanced_raises():
    try:
        gm.check_parens("(a (b)", "t")
    except AssertionError:
        return
    raise AssertionError("expected AssertionError for unbalanced input")

def test_parens_negative_depth_raises():
    try:
        gm.check_parens("(a)) (b", "t")
    except AssertionError:
        return
    raise AssertionError("expected AssertionError for negative depth")


TESTS = [
    ("parens: balanced", test_parens_balanced),
    ("parens: quote aware", test_parens_quote_aware),
    ("parens: unbalanced raises", test_parens_unbalanced_raises),
    ("parens: negative depth raises", test_parens_negative_depth_raises),
]

if __name__ == "__main__":
    for name, fn in TESTS:
        check(name, fn)
    print(f"\n{len(TESTS) - len(FAILURES)}/{len(TESTS)} passed")
    sys.exit(1 if FAILURES else 0)
