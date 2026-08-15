# Macropad "mini" variant Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Generate a 76.5 × 90.65 mm variant of the 4×4 macropad whose outline is just big enough for the switch field, with the electronics moved to the back of the board between the key rows and the USB-C receptacle on the north edge.

**Architecture:** One new module, `generate_macropad_mini.py`, imports `generate_macropad.py` and reuses its footprint builders, net list, schematic, project/DRU writers and library exporter. The variant supplies only its own board outline, floorplan, placement and geometric checks. Two small, backward-compatible additions are made to the base module (a `side="B"` parameter on the footprint builders that need it, and a `rot` parameter on `fp_rm2`) because the variant's whole premise — components on the back — is not expressible with the current builders.

**Tech Stack:** Python 3 (stdlib only, no test framework installed), KiCad 10.0.5 file formats written as text, `kicad-cli` for DRC and rendering.

**Spec:** `docs/superpowers/specs/2026-08-15-macropad-mini-variant-design.md`

---

## Two deviations from the spec, and why

Read these before starting. Both were discovered while reading the base
generator, and both are load-bearing.

**1. The spec says "Reused unchanged: every `fp_*` builder." That is not
possible.** `fp_0603`, `fp_sot23`, `fp_sot23_5`, `fp_rp2040`, `fp_flash8`,
`fp_crystal_smd` and `fp_swd_header` emit `"F.Cu" "F.Paste" "F.Mask"` pads
and `F.SilkS`/`F.Fab`/`F.CrtYd` graphics with no way to ask for the back.
Only `fp_gateron`, `fp_diode` and `fp_jst_sh` are back-side, and they are
back-side *natively* — drawn as back patterns, not flipped front ones.
Since the variant's premise is "electronics on the back", those seven
builders gain a `side="F"` parameter. Task 2 does this.

Flipping to the back requires negating local X, not just relabelling
layers. A part on the back, viewed from the top (which is the frame the
`.kicad_pcb` uses), presents its mirror image. Relabelling alone would
produce a mirrored, unbuildable land pattern for every asymmetric part.

This was verified against the real board rather than assumed. `SW1` sits at
`(154.4, 134.1)` on `B.Cu` with pad 1 at local `(-8.275, 4.7)`; a routed
track lands on `(146.125, 138.8)` = `(154.4 - 8.275, 134.1 + 4.7)`, and
nothing lands on the X-mirrored `(162.675, 138.8)`. So **KiCad reads
back-side footprint child coordinates literally, with no mirroring of its
own** — which is exactly why the generator must do the mirroring itself.

**2. `check_blocks()` cannot express this floorplan.** The back bands sit
*inside* the switch courtyards — that is the whole point of the design, and
it is unavoidable: courtyard-to-courtyard the row gap is only 4.05 mm, which
cannot hold the 8.4 mm RP2040. Measured against the real obstacles (the
Ø5.2 centre hole, the two Ø3.0 leg holes and the two socket pads) the gap is
8.90 mm, which can. So the matrix block and the band blocks overlap by
design, and `check_blocks()` treats any block overlap as a violation.

The variant therefore uses `check_blocks_grouped()`, which adds a group tag
to each block: blocks must not overlap *within* a group, and every footprint
must sit inside exactly one block of *its own* group. Cross-group overlap
(bands vs. matrix) is permitted. `check_overlaps()` is reused as-is, with
`_expected_overlap` swapped for a variant that also expects
switch-vs-band-part collisions. The real guarantee comes from
`check_back_clearance()` (Task 5), which checks band parts against actual
pads and holes rather than courtyards.

Neither change touches the existing `smk_macropad/` board. Tasks 1–3 each
prove the base module's output is byte-identical afterwards.

## Global Constraints

- Board outline: **76.5 × 90.65 mm**, `x1=0, y1=0` (from the spec)
- Key pitch **19.05 mm**, key centres x = 10.55, 29.60, 48.65, 67.70 and
  y = 25.00, 44.05, 63.10, 82.15 (from the spec)
- USB-C receptacle on the **north edge**, always (the user's hard constraint)
- Back bands: **B1 y 32.40–41.30, B2 y 51.45–60.35, B3 y 70.50–79.40**,
  usable x 1.0–75.5
- Cell rectangle **50 × 34 × 6 mm** at x 13.25–63.25, y 30.00–64.00 (from
  the spec); nothing taller than the **3.05 mm** socket standoff inside it
- Minimum copper-to-edge clearance **0.3 mm** (matches
  `build_pro()`'s `min_copper_edge_clearance`)
- No routing. The board ships ratsnest-only, as `generate_macropad.py` does.
- No circuit, net or schematic change. `build_schematic()` is reused verbatim.
- The existing `smk_macropad/` board must not be written to. It contains
  792 routed segments and `guard_existing_board()` protects it; never pass
  `--force` while working on this plan.

---

### Task 1: Extract the paren-balance check in the base module

The paren-depth scan inside `main()` encodes a subtle, hard-won fact: KiCad
s-expressions must balance, and quoted strings hide parentheses from a naive
counter. The sister repo lost real time to a scanner that was not
quote-aware. The variant needs the same check, so it becomes a named
function rather than a second copy.

**Files:**
- Modify: `generate_macropad.py:2001-2014` (inside `main()`)
- Test: `test_macropad_mini.py` (create)

**Interfaces:**
- Produces: `check_parens(text: str, label: str) -> str` — raises
  `AssertionError` if the s-expression is unbalanced or ever goes negative;
  returns a one-line human-readable summary otherwise.

- [ ] **Step 1: Write the failing test**

Create `test_macropad_mini.py`:

```python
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
```

- [ ] **Step 2: Run the test and watch it fail**

Run: `python3 test_macropad_mini.py`
Expected: FAIL on all four with `AttributeError: module 'generate_macropad' has no attribute 'check_parens'`

- [ ] **Step 3: Capture the base module's current output as a baseline**

This proves the refactor changes nothing. Run from the repo root:

```bash
mkdir -p /tmp/mini-baseline
python3 - <<'EOF' > /tmp/mini-baseline/before.txt
import generate_macropad as gm
print(gm.build_pcb())
print(gm.build_schematic())
print(gm.build_pro())
print(gm.build_dru(0.15))
EOF
wc -c /tmp/mini-baseline/before.txt
```

Note: importing `generate_macropad` is safe — its build is guarded behind
`if __name__ == "__main__"`. It does call `os.makedirs(PRJDIR, exist_ok=True)`
at import, which is a no-op since `smk_macropad/` already exists.

- [ ] **Step 4: Add `check_parens()` and call it from `main()`**

Insert immediately above `def guard_existing_board():` in
`generate_macropad.py`:

```python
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
```

Then replace `generate_macropad.py:2001-2014` — this block:

```python
    for name in (f"{PROJ}.kicad_sch", f"{PROJ}.kicad_pcb"):
        t = open(os.path.join(PRJDIR, name)).read()
        depth = 0; instr = False; mind = 99
        for ch in t:
            if ch == '"':
                instr = not instr
            elif not instr:
                if ch == '(':
                    depth += 1
                elif ch == ')':
                    depth -= 1
                    mind = min(mind, depth)
        print(f"{name}: paren depth end={depth} (must be 0), min={mind}")
        assert depth == 0 and mind >= 0
```

with:

```python
    for name in (f"{PROJ}.kicad_sch", f"{PROJ}.kicad_pcb"):
        print(check_parens(open(os.path.join(PRJDIR, name)).read(), name))
```

- [ ] **Step 5: Run the tests and verify they pass**

Run: `python3 test_macropad_mini.py`
Expected: `4/4 passed`

- [ ] **Step 6: Prove the base module's output is unchanged**

```bash
python3 - <<'EOF' > /tmp/mini-baseline/after.txt
import generate_macropad as gm
print(gm.build_pcb())
print(gm.build_schematic())
print(gm.build_pro())
print(gm.build_dru(0.15))
EOF
diff /tmp/mini-baseline/before.txt /tmp/mini-baseline/after.txt && echo "IDENTICAL"
```

Expected: `IDENTICAL`. If it differs, the refactor is wrong — revert and retry.

- [ ] **Step 7: Commit**

```bash
git add generate_macropad.py test_macropad_mini.py
git commit -m "Extract the quote-aware paren-balance check into check_parens()"
```

---

### Task 2: Add `side="B"` support to the footprint builders

Seven builders gain a `side` parameter. `fp_header` already produces correct
back-side output when passed `layer="B.Cu"` (it swaps the reference to
`B.SilkS`, the fab layer to `B.Fab`, and adds `(justify mirror)`), so the
work in each builder is: swap the pad and graphic layer names, negate
asymmetric local X coordinates, negate pad angles, and flip the 3D model.

Rectangles in these builders are all X-symmetric (`-a, -b, a, b`), so
negating both X values would produce the same rectangle un-normalised.
Leave those X values alone and change only the layer name.

**Files:**
- Modify: `generate_macropad.py` — add helpers above `def fp_gateron`
  (around line 295), then `fp_0603`, `fp_sot23`, `fp_sot23_5`, `fp_rp2040`,
  `fp_flash8`, `fp_crystal_smd`, `fp_swd_header`
- Test: `test_macropad_mini.py`

**Interfaces:**
- Consumes: `check_parens()` from Task 1 (not used here, but the test file
  from Task 1 is extended, not replaced)
- Produces:
  - `_sx(side, x) -> float` — negate X when `side == "B"`
  - `_sr(side, r) -> float` — negate an angle mod 360 when `side == "B"`
  - `_sl(side, layer) -> str` — `"F.SilkS"` → `"B.SilkS"` when `side == "B"`
  - `_slayers(side, layers) -> str` — `'"F.Cu" "F.Paste" "F.Mask"'` → the B form
  - `_smodel(side) -> dict` — `{}` or `{"rotate": (0, 180, 0), "offset": (0, 0, -1.6)}`
  - `fp_0603(ref, val, x, y, rot, path_uuid, n1, n2, led=False, side="F")`
  - `fp_sot23(ref, val, x, y, rot, path_uuid, pinnet, side="F")`
  - `fp_sot23_5(ref, val, x, y, rot, path_uuid, pinnet, npins=5, side="F")`
  - `fp_rp2040(ref, x, y, path_uuid, pinnet, side="F")`
  - `fp_flash8(ref, x, y, rot, path_uuid, pinnet, side="F")`
  - `fp_crystal_smd(ref, val, x, y, rot, path_uuid, n1, n2, side="F")`
  - `fp_swd_header(ref, x, y, rot, path_uuid, n_swclk, n_gnd, n_swdio, side="F")`

  Every one keeps `side="F"` as the default and byte-identical F-side output.

- [ ] **Step 1: Write the failing tests**

Append to `test_macropad_mini.py`, above the `TESTS = [...]` list:

```python
# ---------------------------------------------------------- side="B" flip
def test_side_helpers():
    assert gm._sx("F", -0.775) == -0.775
    assert gm._sx("B", -0.775) == 0.775
    assert gm._sr("F", 90) == 90
    assert gm._sr("B", 90) == 270
    assert gm._sr("B", 0) == 0
    assert gm._sr("B", 180) == 180
    assert gm._sl("F", "F.SilkS") == "F.SilkS"
    assert gm._sl("B", "F.SilkS") == "B.SilkS"
    assert gm._sl("B", "Dwgs.User") == "Dwgs.User"
    assert gm._slayers("B", '"F.Cu" "F.Paste" "F.Mask"') == '"B.Cu" "B.Paste" "B.Mask"'

def test_0603_front_unchanged():
    # The F-side default must be byte-identical to a call without `side`.
    gm._ctr[0] = 0
    a = gm.fp_0603("R1", "5.1k", 10.0, 20.0, 0, None, "CC1", "GND")
    gm._ctr[0] = 0
    b = gm.fp_0603("R1", "5.1k", 10.0, 20.0, 0, None, "CC1", "GND", side="F")
    assert a == b, "explicit side='F' differs from the default"

def test_0603_back_flips_layers_and_x():
    gm._ctr[0] = 0
    s = gm.fp_0603("C99", "100n", 10.0, 20.0, 0, None, "GND", "+3V3", side="B")
    assert '(layer "B.Cu")' in s, "footprint not on B.Cu"
    assert '"B.Cu" "B.Paste" "B.Mask"' in s, "pads not on back copper"
    assert "F.Cu" not in s and "F.Paste" not in s, "front layers leaked through"
    assert '(layer "B.CrtYd")' in s and '(layer "B.SilkS")' in s
    # pad 1 sits at local -0.775 on the front, so +0.775 on the back
    assert '(pad "1" smd roundrect (at 0.775 0)' in s, s[:900]
    assert '(pad "2" smd roundrect (at -0.775 0)' in s, s[:900]

def test_flash8_back_mirrors_pin1_marker():
    # USON-8 is asymmetric: pins 1-4 are on local -X. On the back they must
    # move to +X, and the pin-1 silk tick with them.
    gm._ctr[0] = 0
    s = gm.fp_flash8("U5", 10.0, 20.0, 0, None, {})
    gm._ctr[0] = 0
    b = gm.fp_flash8("U5", 10.0, 20.0, 0, None, {}, side="B")
    assert '(pad "1" smd rect (at -1.275 -0.75)' in s, "front pad 1 moved"
    assert '(pad "1" smd rect (at 1.275 -0.75)' in b, "back pad 1 not mirrored"
    assert '(start 1.8 -1.15) (end 1 -1.15)' in b, "pin-1 silk tick not mirrored"

def test_rp2040_back_mirrors_pin1_and_sides():
    gm._ctr[0] = 0
    b = gm.fp_rp2040("U1", 10.0, 20.0, None, {}, side="B")
    # pin 1 is the first west pad at local x = -(3.5 + 0.3 - 0.15) = -3.65
    assert '(pad "1" smd rect (at 3.65 -2.6)' in b, "pin 1 not mirrored to +X"
    assert '(start 3.9 -3.9) (end 3.2 -3.9)' in b, "pin-1 silk L not mirrored"
    assert "F.Cu" not in b and "F.SilkS" not in b and "F.CrtYd" not in b

def test_sot23_5_back_mirrors():
    gm._ctr[0] = 0
    b = gm.fp_sot23_5("U3", "AP2112K-3.3", 10.0, 20.0, 0, None, {}, side="B")
    assert '(pad "1" smd rect (at 0.95 1.3)' in b, "pin 1 not mirrored"
    assert '(pad "3" smd rect (at -0.95 1.3)' in b, "pin 3 not mirrored"
    assert "F.Cu" not in b

def test_back_model_is_flipped():
    gm._ctr[0] = 0
    b = gm.fp_0603("C99", "100n", 10.0, 20.0, 0, None, "GND", "+3V3", side="B")
    assert "(rotate (xyz 0 180 0))" in b, "3D model not flipped for the back"
    assert "(offset (xyz 0 0 -1.6))" in b, "3D model not offset through the board"
```

And add to `TESTS`:

```python
    ("side: helpers", test_side_helpers),
    ("side: 0603 front unchanged", test_0603_front_unchanged),
    ("side: 0603 back flips", test_0603_back_flips_layers_and_x),
    ("side: flash8 back mirrors", test_flash8_back_mirrors_pin1_marker),
    ("side: rp2040 back mirrors", test_rp2040_back_mirrors_pin1_and_sides),
    ("side: sot23-5 back mirrors", test_sot23_5_back_mirrors),
    ("side: back model flipped", test_back_model_is_flipped),
```

- [ ] **Step 2: Run the tests and watch them fail**

Run: `python3 test_macropad_mini.py`
Expected: the four Task-1 tests pass; the seven new ones fail with
`AttributeError: module 'generate_macropad' has no attribute '_sx'` and
`TypeError: fp_0603() got an unexpected keyword argument 'side'`.

- [ ] **Step 3: Add the side helpers**

Insert immediately above the `# ---- Gateron KS-33 hot-swap socket footprint`
comment (around `generate_macropad.py:295`):

```python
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
    """3D model kwargs that push the part through the board and flip it,
    matching what fp_gateron already does for its back-mounted socket."""
    return {"rotate": (0, 180, 0), "offset": (0, 0, -1.6)} if side == "B" else {}
```

- [ ] **Step 4: Convert `fp_0603`**

Replace the whole of `fp_0603` (`generate_macropad.py:406-426`) with:

```python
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
```

- [ ] **Step 5: Convert `fp_sot23_5` and `fp_sot23`**

Replace `generate_macropad.py:372-404` with:

```python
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
```

- [ ] **Step 6: Convert `fp_rp2040`, `fp_flash8`, `fp_crystal_smd`, `fp_swd_header`**

Replace `generate_macropad.py:519-554` (`fp_rp2040`) with:

```python
def fp_rp2040(ref, x, y, path_uuid, pinnet, side="F"):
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
    b.append(pad(57, "smd", "rect", 0, 0, 5.0, 5.0,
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
```

Replace `generate_macropad.py:556-575` (`fp_flash8`) with:

```python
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
```

Replace `generate_macropad.py:577-591` (`fp_crystal_smd`) with:

```python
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
```

Replace `generate_macropad.py:491-507` (`fp_swd_header`) with:

```python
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
```

Note `fp_swd_header` is through-hole: its pads stay on `"*.Cu" "*.Mask"` and
its X coordinates are all zero, so `side` only moves the silkscreen and fab
graphics — which is the whole visible difference for a THT part.

- [ ] **Step 7: Run the tests and verify they pass**

Run: `python3 test_macropad_mini.py`
Expected: `11/11 passed`

- [ ] **Step 8: Prove the base module's output is unchanged**

```bash
python3 - <<'EOF' > /tmp/mini-baseline/after2.txt
import generate_macropad as gm
print(gm.build_pcb())
print(gm.build_schematic())
print(gm.build_pro())
print(gm.build_dru(0.15))
EOF
diff /tmp/mini-baseline/before.txt /tmp/mini-baseline/after2.txt && echo "IDENTICAL"
```

Expected: `IDENTICAL`. `export_libs()` calls every builder with the default
`side="F"`, so `kbd.pretty` is unaffected too.

- [ ] **Step 9: Commit**

```bash
git add generate_macropad.py test_macropad_mini.py
git commit -m "Add side='B' to the footprint builders that need back placement"
```

---

### Task 3: Give `fp_rm2` a rotation

The mini variant stands the RM2 on end in the north strip so its antenna
edge faces off the top of the board. `fp_rm2` currently hardcodes rotation 0
and says so in its comment. It also needs its reference text moved (at
rot 270 the default `ref_at=(-13.0, -7.0)` lands off the board) and its
"RF KEEPOUT" silk suppressed (there is no on-board keepout to mark).

**Files:**
- Modify: `generate_macropad.py:593-627` (the RM2 comment and `fp_rm2`)
- Test: `test_macropad_mini.py`

**Interfaces:**
- Produces: `fp_rm2(ref, x, y, path_uuid, rot=0, ref_at=(-13.0, -7.0), val_at=(-13.0, 7.5), keepout_text=True)`
  — defaults reproduce today's output byte-for-byte.

The rotation maths, for the placement task that follows. KiCad maps a local
point `(lx, ly)` on a footprint at `(x, y, R)` to board
`(x + lx·cosR + ly·sinR, y − lx·sinR + ly·cosR)`. At **R = 270** that is
`(x − ly, y + lx)`, so local −X (the antenna edge) points to board −Y, i.e.
off the north edge. R = 90 would point it south, into the board.

- [ ] **Step 1: Write the failing tests**

Append to `test_macropad_mini.py`:

```python
# ---------------------------------------------------------- fp_rm2 rotation
def test_rm2_default_unchanged():
    gm._ctr[0] = 0
    a = gm.fp_rm2("U6", 27.25, 88.5, None)
    gm._ctr[0] = 0
    b = gm.fp_rm2("U6", 27.25, 88.5, None, rot=0)
    assert a == b, "explicit rot=0 differs from the default"
    assert "RF KEEPOUT" in a, "default must still print the keepout marking"
    assert "(at 27.25 88.5)" in a, "default must not emit a rotation"

def test_rm2_rotated_270():
    gm._ctr[0] = 0
    s = gm.fp_rm2("U6", 68.0, 8.75, None, rot=270, ref_at=(0, 0),
                  val_at=(0, 0), keepout_text=False)
    assert "(at 68 8.75 270)" in s, s[:400]
    # every pad must carry the footprint rotation
    assert '(pad "3" smd rect (at -1.5 -7.25 270)' in s, "pad 3 missing rotation"
    assert '(pad "14" smd rect (at 8.25 4.5 270)' in s, "pad 14 missing rotation"
    assert "RF KEEPOUT" not in s, "keepout marking should be suppressed"

def test_rm2_keepout_text_follows_rotation():
    gm._ctr[0] = 0
    s = gm.fp_rm2("U6", 10.0, 10.0, None, rot=180)
    assert '(at -8.4 0 270)' in s, "keepout text angle did not follow rot"
```

Add to `TESTS`:

```python
    ("rm2: default unchanged", test_rm2_default_unchanged),
    ("rm2: rotated 270", test_rm2_rotated_270),
    ("rm2: keepout text angle", test_rm2_keepout_text_follows_rotation),
```

- [ ] **Step 2: Run the tests and watch them fail**

Run: `python3 test_macropad_mini.py`
Expected: the three new tests fail with
`TypeError: fp_rm2() got an unexpected keyword argument 'rot'`.

- [ ] **Step 3: Update the comment above `RM2_PADS`**

Replace this sentence in the block comment at `generate_macropad.py:593-598`:

```
# body 14.5 x 16.5mm; RF keepout 18.5mm beyond one 14.5mm edge. No separate
# rot param -- local +X points away from the antenna/blank edge (into the
# board interior); place with the keepout side (local -X) toward a real
# board edge.
```

with:

```
# body 14.5 x 16.5mm; RF keepout 18.5mm beyond one 14.5mm edge. Local -X is
# the antenna/blank edge; place with that side toward a real board edge so
# the keepout falls off the board. `rot` turns the whole module: KiCad maps
# local (lx, ly) to board (x + lx*cosR + ly*sinR, y - lx*sinR + ly*cosR), so
# R=270 sends local -X to board -Y (off the north edge) and R=90 sends it to
# board +Y (off the south edge).
```

- [ ] **Step 4: Rewrite `fp_rm2`**

Replace `generate_macropad.py:611-627` with:

```python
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
```

- [ ] **Step 5: Run the tests and verify they pass**

Run: `python3 test_macropad_mini.py`
Expected: `14/14 passed`

- [ ] **Step 6: Prove the base module's output is unchanged**

```bash
python3 - <<'EOF' > /tmp/mini-baseline/after3.txt
import generate_macropad as gm
print(gm.build_pcb())
print(gm.build_schematic())
print(gm.build_pro())
print(gm.build_dru(0.15))
EOF
diff /tmp/mini-baseline/before.txt /tmp/mini-baseline/after3.txt && echo "IDENTICAL"
```

Expected: `IDENTICAL`.

- [ ] **Step 7: Commit**

```bash
git add generate_macropad.py test_macropad_mini.py
git commit -m "Give fp_rm2 a rot parameter and an optional keepout marking"
```

---

### Task 4: Mini module skeleton, geometry constants and the row packer

The variant module. This task lands the constants and the one non-trivial
placement helper: a left-to-right (or right-to-left) packer that walks a
band row, spacing parts by their courtyard half-widths.

**Files:**
- Create: `generate_macropad_mini.py`
- Test: `test_macropad_mini.py`

**Interfaces:**
- Consumes: `generate_macropad` as `gm` (all builders, `gm.FPBOX`,
  `gm.track`, `gm.track_box`, `gm.NETS`, `gm.NETI`, `gm.U`, `gm.NU`)
- Produces:
  - `BOARD` — `dict(x1=0.0, y1=0.0, x2=76.5, y2=90.65)`
  - `KX0, KY0` — `10.55, 25.00`
  - `BANDS` — `{"B1": (32.40, 41.30), "B2": (51.45, 60.35), "B3": (70.50, 79.40)}`
  - `CELL` — `(13.25, 30.00, 63.25, 64.00)`
  - `BLOCKS` — list of `(name, group, x0, y0, x1, y1)`
  - `BAND_REFS` — a `set` the packer fills in, consumed by Task 5's
    expected-overlap rule
  - `pack_row(items, y, x_start, direction, gap=0.4) -> dict[str, float]` —
    maps ref to its centre X

`pack_row` takes `items` as a list of `(ref, halfx)` and returns
`{ref: centre_x}`. `direction` is `+1` (west to east, `x_start` is the left
edge of the first part) or `-1` (east to west, `x_start` is the right edge of
the first part). It does not place anything; it only computes X, so it is
pure and directly testable.

- [ ] **Step 1: Write the failing tests**

Append to `test_macropad_mini.py` — note the new import at the top of the
file, which must be added alongside `import generate_macropad as gm`:

```python
import generate_macropad_mini as mini
```

```python
# ---------------------------------------------------------- pack_row
def test_pack_row_eastward():
    got = mini.pack_row([("A", 1.5), ("B", 1.5), ("C", 2.0)], 10.0, 1.0, +1)
    # A: 1.0..4.0 centre 2.5 | gap 0.4 | B: 4.4..7.4 centre 5.9 | gap 0.4
    # C: 7.8..11.8 centre 9.8
    assert got == {"A": 2.5, "B": 5.9, "C": 9.8}, got

def test_pack_row_westward():
    got = mini.pack_row([("A", 1.5), ("B", 1.5)], 10.0, 57.6, -1)
    # A: 54.6..57.6 centre 56.1 | gap 0.4 | B: 51.2..54.2 centre 52.7
    assert got == {"A": 56.1, "B": 52.7}, got

def test_pack_row_custom_gap():
    got = mini.pack_row([("A", 1.0), ("B", 1.0)], 10.0, 0.0, +1, gap=1.0)
    assert got == {"A": 1.0, "B": 4.0}, got

def test_pack_row_empty():
    assert mini.pack_row([], 10.0, 1.0, +1) == {}


# ---------------------------------------------------------- constants
def test_board_and_bands_agree_with_the_key_field():
    # Every band must clear the real socket obstacles of the rows it sits
    # between: the lowest is the Ø3.0 leg hole at key_y + 5.75 (so +7.25),
    # the highest is the Ø5.2 centre hole at key_y - 2.60. 0.15mm margin.
    ky = [mini.KY0 + i * gm.PITCH for i in range(4)]
    for i, name in enumerate(["B1", "B2", "B3"]):
        y0, y1 = mini.BANDS[name]
        assert abs(y0 - (ky[i] + 7.40)) < 1e-9, f"{name} top {y0}"
        assert abs(y1 - (ky[i + 1] - 2.75)) < 1e-9, f"{name} bottom {y1}"

def test_board_holds_the_switch_field():
    # leftmost socket courtyard edge is key_x - 9.7, rightmost is key_x + 7.9
    assert mini.KX0 - 9.7 >= mini.BOARD["x1"], "matrix hangs off the west edge"
    assert mini.KX0 + 3 * gm.PITCH + 7.9 <= mini.BOARD["x2"], "hangs off the east"
    assert mini.KY0 - 7.5 >= 17.5 - 1e-9, "row 0 intrudes into the north strip"
    assert mini.KY0 + 3 * gm.PITCH + 7.5 <= mini.BOARD["y2"], "row 3 hangs off"
```

Add to `TESTS`:

```python
    ("pack_row: eastward", test_pack_row_eastward),
    ("pack_row: westward", test_pack_row_westward),
    ("pack_row: custom gap", test_pack_row_custom_gap),
    ("pack_row: empty", test_pack_row_empty),
    ("mini: bands clear the sockets", test_board_and_bands_agree_with_the_key_field),
    ("mini: board holds the field", test_board_holds_the_switch_field),
```

- [ ] **Step 2: Run the tests and watch them fail**

Run: `python3 test_macropad_mini.py`
Expected: `ModuleNotFoundError: No module named 'generate_macropad_mini'`

- [ ] **Step 3: Create the module skeleton**

Create `generate_macropad_mini.py`:

```python
#!/usr/bin/env python3
"""SMK Macro Pad 4x4 -- "mini" variant: the board shrunk to the key field.

Same circuit, same nets, same schematic and the same footprint library as
generate_macropad.py. The only thing that differs is placement -- so this
module imports that one and rewrites build_pcb(), rather than forking two
thousand lines. (The sister repo keeps two near-identical generators and
has already paid for it: commit b439f3d had to fix one bug in both files.)

WHAT SHRANK, AND HOW
  120 x 100mm -> 76.5 x 90.65mm: 36% narrower, 42% less area.
  * The 4x4 matrix is mechanical and immovable, so it sets the floor: the
    socket courtyards reach 9.7mm left and 7.9mm right of each key centre,
    which is what fixes the width at 76.5mm.
  * The old board's whole east electronics column is gone. Everything in it
    moved to the BACK, into the three clear bands between the key rows.
    Courtyard-to-courtyard those bands are only 4.05mm, but the real
    obstacles under a key are just the Ø5.2 centre hole, two Ø3.0 leg holes
    and the two socket pads -- which leaves 8.90mm, enough for the RP2040.
  * The RM2 stands on end in the north strip with its antenna edge against
    y=0, so the datasheet's 18.5mm RF keepout falls off the board and costs
    no area at all. The old board spent 18.5 x 14.5mm on it.

WHAT IS UNVERIFIED
  Everything the base generator lists, plus: the antenna now shares the
  north edge with the USB-C cable, about 62mm away. That is the least
  favourable neighbour for a 2.4GHz antenna, and it was chosen deliberately
  to save 8mm of board height. Treat as pre-production until measured.
  See docs/superpowers/specs/2026-08-15-macropad-mini-variant-design.md.

CAUTION -- back-side parts. Most electronics here are placed on B.Cu using
generate_macropad.py's side="B" support, which mirrors local X. The library
footprints in kbd.pretty stay front-side, so KiCad's "Update Footprints from
Library" would silently un-flip every one of them. Do not run it.

Routing is NOT done here; the board ships ratsnest-only.
"""
import math
import os
import re

import generate_macropad as gm

# ---- repoint the base module at this variant's project directory ----------
# Every reused function (main's writers, guard_existing_board, export_libs,
# check_schematic) reads gm.PROJ / gm.PRJDIR at call time, so setting them
# here is enough to keep the existing smk_macropad/ board untouched.
PROJ = "smk_macropad_mini"
PRJDIR = os.path.join(gm.OUT, PROJ)
gm.PROJ = PROJ
gm.PRJDIR = PRJDIR
os.makedirs(PRJDIR, exist_ok=True)

# ============================================================ geometry =====
BOARD = dict(x1=0.0, y1=0.0, x2=76.5, y2=90.65)

# Key field. KX0/KY0 put the leftmost socket courtyard 0.85mm inside the west
# edge and row 0's courtyard exactly on the north strip boundary.
KX0, KY0 = 10.55, 25.00

def key_xy(r, c):
    return (KX0 + c * gm.PITCH, KY0 + r * gm.PITCH)

# North strip: the only full-width band with no keys in it. USB-C, RM2, the
# power switch, the debug/programming parts and the status LED live here.
NORTH_Y1 = 17.5

# Back bands, between the key rows. Derived, not guessed:
#   top    = key_y + 7.25 (bottom of the Ø3.0 leg hole at +5.75) + 0.15
#   bottom = key_y - 2.60 (top of the Ø5.2 centre hole)          - 0.15
# Every socket pad and hole of both neighbouring rows lies outside this
# range, at every X -- which is why band parts need no X planning at all.
BANDS = {
    "B1": (32.40, 41.30),   # RP2040 core
    "B2": (51.45, 60.35),   # power path
    "B3": (70.50, 79.40),   # charger, battery, mounting
}
BAND_X0, BAND_X1 = 1.0, 75.5

# Two rows per band, 2.20mm either side of centre. Holds anything with a
# courtyard half-height <= 2.20 (0603, SOT-23, SOT-23-5, USON-8, 3225, SOD-123).
ROW_INSET = 2.20

def band_rows(name):
    y0, y1 = BANDS[name]
    mid = (y0 + y1) / 2
    return (mid - ROW_INSET, mid + ROW_INSET)

# Battery cell, taped to the back across the socket standoffs. Nothing taller
# than the 3.05mm standoff may sit inside this rectangle.
CELL = (13.25, 30.00, 63.25, 64.00)
CELL_MAX_HEIGHT = 3.05

# Refs whose footprints are taller than the standoff. Checked against CELL.
TALL_REFS = {"U6", "J1", "SW17", "SW18", "SW19", "J3", "J2"}

MATRIX_REFS = ({f"SW{i}" for i in range(1, 17)} |
               {f"D{i}" for i in range(1, 17)})

# ---- floorplan blocks, with groups ---------------------------------------
# The bands sit INSIDE the switch courtyards on purpose (see the module
# docstring), so the matrix block and the band blocks overlap. Grouping is
# what makes the containment check still mean something: blocks may not
# overlap within a group, and each footprint must land in exactly one block
# of its own group.
BLOCKS = [
    ("NORTH -- RM2, USB-C, debug, indicators", "elec",
     0.0, 0.0, BOARD["x2"], NORTH_Y1),
    ("B1 -- RP2040 core (back)", "elec",
     BAND_X0, BANDS["B1"][0], BAND_X1, BANDS["B1"][1]),
    ("B2 -- power (back)", "elec",
     BAND_X0, BANDS["B2"][0], BAND_X1, BANDS["B2"][1]),
    ("B3 -- charger + battery (back)", "elec",
     BAND_X0, BANDS["B3"][0], BAND_X1, BANDS["B3"][1]),
    ("4x4 KEY MATRIX -- COL2ROW", "matrix",
     0.8, NORTH_Y1, 75.7, 89.7),
]

def block_group(ref):
    return "matrix" if ref in MATRIX_REFS else "elec"

# Refs placed inside a back band. Filled in by build_pcb(); read by the
# expected-overlap rule, which has only refs to work with.
BAND_REFS = set()


# ============================================================ packing ======
def pack_row(items, y, x_start, direction, gap=0.4):
    """Lay parts along a band row and return {ref: centre_x}.

    `items` is [(ref, courtyard_half_width), ...] in the order they should
    appear. `direction` is +1 to run east from x_start (the left edge of the
    first part) or -1 to run west from it (the right edge of the first part).

    Pure: computes X only, places nothing. `y` is accepted so callers read
    naturally and so a future variant can vary spacing by row.
    """
    out = {}
    cursor = x_start
    for i, (ref, halfx) in enumerate(items):
        if i:
            cursor += direction * gap
        out[ref] = cursor + direction * halfx
        cursor += direction * 2 * halfx
    return out
```

- [ ] **Step 4: Run the tests and verify they pass**

Run: `python3 test_macropad_mini.py`
Expected: `20/20 passed`

- [ ] **Step 5: Commit**

```bash
git add generate_macropad_mini.py test_macropad_mini.py
git commit -m "Add the mini variant skeleton: geometry, floorplan blocks, row packer"
```

---

### Task 5: The four geometric checks

These are the arbiters. Written before the placement, so the placement moves
until they pass. Each reads `gm.FPBOX` (the courtyard registry the base
module already maintains) or the generated footprint text.

**Files:**
- Modify: `generate_macropad_mini.py`
- Test: `test_macropad_mini.py`

**Interfaces:**
- Consumes: `BOARD`, `BANDS`, `CELL`, `TALL_REFS`, `BLOCKS`, `block_group`,
  `BAND_REFS`, `KX0`, `KY0`, `key_xy` from Task 4; `gm.FPBOX`
- Produces:
  - `socket_obstacles() -> list[(x0, y0, x1, y1)]` — every socket pad and
    NPTH hole of all 16 keys, as absolute board rectangles
  - `check_back_clearance(placed) -> str` — spec check 1
  - `check_cell_clearance() -> str` — spec check 2
  - `check_blocks_grouped() -> str` — spec check 4
  - `check_on_board(fps) -> str` — spec check 5
  - `_expected_overlap_mini(r1, r2) -> bool` — installed over
    `gm._expected_overlap` so `gm.check_overlaps()` (spec check 3) stays usable

  `placed` is `{ref: (side, x, y, halfx, halfy)}`, built by `build_pcb()`.
  `fps` is the list of footprint strings `build_pcb()` accumulates.
  Each check raises `AssertionError` listing every violation, or returns a
  one-line summary.

- [ ] **Step 1: Write the failing tests**

Append to `test_macropad_mini.py`:

```python
# ---------------------------------------------------------- mini checks
def test_socket_obstacles_shape():
    obs = mini.socket_obstacles()
    # 16 keys x (1 centre hole + 2 leg holes + 2 pads)
    assert len(obs) == 80, len(obs)
    kx, ky = mini.key_xy(0, 0)
    # the Ø5.2 centre hole of key (0,0)
    assert (kx - 2.6, ky - 2.6, kx + 2.6, ky + 2.6) in obs
    # socket pad 1: 2.55 square at local (-8.275, 4.7)
    assert (kx - 9.55, ky + 3.425, kx - 7.0, ky + 5.975) in obs

def test_back_clearance_passes_for_a_band_part():
    # dead centre of B1, back side -- must be clear
    y0, y1 = mini.BANDS["B1"]
    mid = (y0 + y1) / 2
    mini.check_back_clearance({"C99": ("B", 40.0, mid, 1.5, 0.9)})

def test_back_clearance_catches_a_socket_collision():
    kx, ky = mini.key_xy(1, 1)
    try:
        mini.check_back_clearance({"C99": ("B", kx, ky, 1.5, 0.9)})
    except AssertionError as e:
        assert "C99" in str(e)
        return
    raise AssertionError("a part on top of a socket hole was not caught")

def test_back_clearance_ignores_front_parts():
    kx, ky = mini.key_xy(1, 1)
    mini.check_back_clearance({"R99": ("F", kx, ky, 1.5, 0.9)})

def test_back_clearance_ignores_the_matrix_itself():
    # D5's courtyard clips its own socket's pad 1 by 0.075mm -- inherited,
    # already fabricated, and not what this check is about.
    kx, ky = mini.key_xy(1, 1)
    mini.check_back_clearance({"D5": ("B", kx - 8.5, ky + 1.0, 1.15, 2.5)})

def test_cell_clearance_catches_a_tall_part_in_the_cell():
    gm.FPBOX.clear()
    gm.track("J2", 38.0, 47.0, 2.9, 3.28)   # mid-cell
    try:
        mini.check_cell_clearance()
    except AssertionError as e:
        assert "J2" in str(e)
        return
    finally:
        gm.FPBOX.clear()
    raise AssertionError("a tall part inside the cell was not caught")

def test_cell_clearance_allows_a_tall_part_outside():
    gm.FPBOX.clear()
    gm.track("J2", 12.0, 74.95, 2.9, 3.28)  # band B3, below the cell
    try:
        mini.check_cell_clearance()
    finally:
        gm.FPBOX.clear()

def test_blocks_grouped_allows_cross_group_overlap():
    gm.FPBOX.clear()
    gm.track("C99", 40.0, 36.85, 1.5, 0.9)          # elec, inside B1
    gm.track("SW1", *mini.key_xy(0, 0), 8.8, 7.5)   # matrix, overlaps B1
    try:
        mini.check_blocks_grouped()
    finally:
        gm.FPBOX.clear()

def test_blocks_grouped_catches_a_homeless_part():
    gm.FPBOX.clear()
    gm.track("C99", 40.0, 46.0, 1.5, 0.9)   # between B1 and B2, in no block
    try:
        mini.check_blocks_grouped()
    except AssertionError as e:
        assert "C99" in str(e)
        return
    finally:
        gm.FPBOX.clear()
    raise AssertionError("a part outside every elec block was not caught")

def test_on_board_catches_copper_past_the_edge():
    fp = gm.fp_0603("R99", "1k", 0.2, 40.0, 0, None, "GND", "GND")
    try:
        mini.check_on_board([fp])
    except AssertionError as e:
        assert "R99" in str(e)
        return
    raise AssertionError("copper hanging off the west edge was not caught")

def test_on_board_passes_for_an_interior_part():
    mini.check_on_board([gm.fp_0603("R99", "1k", 40.0, 40.0, 0, None, "GND", "GND")])

def test_expected_overlap_mini():
    mini.BAND_REFS.clear()
    mini.BAND_REFS.add("C99")
    assert mini._expected_overlap_mini("SW7", "D7")     # base rule survives
    assert mini._expected_overlap_mini("SW3", "C99")    # band part under a socket
    assert mini._expected_overlap_mini("C99", "SW3")    # order independent
    assert not mini._expected_overlap_mini("SW17", "C99")  # SW17 is the slide switch
    assert not mini._expected_overlap_mini("C99", "C98")   # two band parts colliding
    mini.BAND_REFS.clear()
```

Add to `TESTS`:

```python
    ("check: socket obstacles", test_socket_obstacles_shape),
    ("check: back clearance ok", test_back_clearance_passes_for_a_band_part),
    ("check: back clearance catches", test_back_clearance_catches_a_socket_collision),
    ("check: back clearance skips front", test_back_clearance_ignores_front_parts),
    ("check: back clearance skips matrix", test_back_clearance_ignores_the_matrix_itself),
    ("check: cell catches tall part", test_cell_clearance_catches_a_tall_part_in_the_cell),
    ("check: cell allows outside", test_cell_clearance_allows_a_tall_part_outside),
    ("check: groups allow overlap", test_blocks_grouped_allows_cross_group_overlap),
    ("check: groups catch homeless", test_blocks_grouped_catches_a_homeless_part),
    ("check: on-board catches edge", test_on_board_catches_copper_past_the_edge),
    ("check: on-board passes inside", test_on_board_passes_for_an_interior_part),
    ("check: expected-overlap rule", test_expected_overlap_mini),
```

- [ ] **Step 2: Run the tests and watch them fail**

Run: `python3 test_macropad_mini.py`
Expected: twelve failures, all `AttributeError` on the missing check functions.

- [ ] **Step 3: Write the checks**

Append to `generate_macropad_mini.py`:

```python
# ============================================================ checks =======
# The bands are not assumed clear -- they are proved clear, against the real
# pads and holes rather than against courtyards. That distinction is the
# whole design: courtyard-to-courtyard a row gap is 4.05mm and holds
# nothing; obstacle-to-obstacle it is 8.90mm and holds the RP2040.
SOCKET_PAD = 2.55 / 2
def socket_obstacles():
    """Every socket pad and NPTH hole of all 16 keys, as board rectangles."""
    out = []
    for r in range(4):
        for c in range(4):
            kx, ky = key_xy(r, c)
            for ox, oy, rad in [(0.0, 0.0, 2.6),          # Ø5.2 centre hole
                                (-4.4, 4.7, 1.5),         # Ø3.0 leg hole
                                (2.6, 5.75, 1.5)]:        # Ø3.0 leg hole
                out.append((kx + ox - rad, ky + oy - rad,
                            kx + ox + rad, ky + oy + rad))
            for ox, oy in [(-8.275, 4.7), (6.475, 5.75)]: # 2.55 square pads
                out.append((kx + ox - SOCKET_PAD, ky + oy - SOCKET_PAD,
                            kx + ox + SOCKET_PAD, ky + oy + SOCKET_PAD))
    return out


def check_back_clearance(placed):
    """CHECK 1 -- no back-side part touches a socket pad or hole.

    `placed` maps ref -> (side, x, y, halfx, halfy). Front-side parts are
    skipped: the sockets are on B.Cu, so a front part cannot hit them.

    The matrix itself is skipped too. Each key's diode tucks under its own
    switch -- the arrangement inherited from the sister keyboard -- and its
    COURTYARD does clip socket pad 1 by 0.075mm. Its copper does not: the
    diode's pad reaches key_y + 3.135 and the socket pad starts at
    key_y + 3.425, so they clear by 0.29mm. That pair is a property of the
    key cell, already on the fabricated main board, and is not what this
    check is for -- it is here to prove the BAND electronics are clear.
    """
    obs = socket_obstacles()
    errs = []
    for ref, (side, x, y, hx, hy) in sorted(placed.items()):
        if side != "B" or ref in MATRIX_REFS:
            continue
        x0, y0, x1, y1 = x - hx, y - hy, x + hx, y + hy
        for ox0, oy0, ox1, oy1 in obs:
            if x0 < ox1 and ox0 < x1 and y0 < oy1 and oy0 < y1:
                errs.append("{} ({:g},{:g}) overlaps a socket obstacle at "
                            "({:g},{:g})-({:g},{:g})".format(
                                ref, x, y, ox0, oy0, ox1, oy1))
                break
    if errs:
        raise AssertionError("back-side clearance violations:\n  "
                             + "\n  ".join(errs))
    n = sum(1 for r, (s, *_) in placed.items()
            if s == "B" and r not in MATRIX_REFS)
    return ("back clearance: {} back-side parts, none touching any of the {} "
            "socket pads/holes".format(n, len(obs)))


def check_cell_clearance():
    """CHECK 2 -- nothing taller than the socket standoff sits under the cell.

    The cell is taped across the sockets, which stand 3.05mm proud. Anything
    shorter than that hides underneath; anything taller has to be outside
    the cell rectangle. Reads gm.FPBOX, so it sees whatever was placed.
    """
    cx0, cy0, cx1, cy1 = CELL
    errs = []
    for ref, x, y, hx, hy in gm.FPBOX:
        if ref not in TALL_REFS:
            continue
        if x - hx < cx1 and cx0 < x + hx and y - hy < cy1 and cy0 < y + hy:
            errs.append("{} at ({:g},{:g}) is taller than the {:g}mm standoff "
                        "and sits inside the cell rectangle".format(
                            ref, x, y, CELL_MAX_HEIGHT))
    if errs:
        raise AssertionError("cell clearance violations:\n  " + "\n  ".join(errs))
    return ("cell clearance: {}x{}mm cell at ({:g},{:g}), no tall part "
            "underneath".format(round(cx1 - cx0), round(cy1 - cy0), cx0, cy0))


def check_blocks_grouped():
    """CHECK 4 -- grouped floorplan containment.

    Same contract as gm.check_blocks(), with one relaxation: blocks carry a
    group, and only same-group blocks must be disjoint. The back bands
    deliberately overlap the matrix block (that IS the design), so a
    side-agnostic 2D containment check cannot be used unmodified.
    """
    errs = []
    for i in range(len(BLOCKS)):
        n1, g1, ax0, ay0, ax1, ay1 = BLOCKS[i]
        for j in range(i + 1, len(BLOCKS)):
            n2, g2, bx0, by0, bx1, by1 = BLOCKS[j]
            if g1 != g2:
                continue
            if ax0 < bx1 and bx0 < ax1 and ay0 < by1 and by0 < ay1:
                errs.append("blocks overlap within group {!r}: {!r} and {!r}"
                            .format(g1, n1, n2))
    for ref, cx, cy, hx, hy in gm.FPBOX:
        if ref.startswith("H"):
            continue  # mounting holes are intentionally outside the blocks
        grp = block_group(ref)
        inside = [n for (n, g, x0, y0, x1, y1) in BLOCKS
                  if g == grp
                  and cx - hx >= x0 - 1e-6 and cx + hx <= x1 + 1e-6
                  and cy - hy >= y0 - 1e-6 and cy + hy <= y1 + 1e-6]
        if not inside:
            near = [(n, round(max(x0 - (cx - hx), (cx + hx) - x1,
                                  y0 - (cy - hy), (cy + hy) - y1), 2))
                    for (n, g, x0, y0, x1, y1) in BLOCKS if g == grp]
            worst = min(near, key=lambda t: t[1]) if near else ("<none>", 0)
            errs.append("{} at ({:g},{:g}) is not fully inside any {!r} block "
                        "(closest {!r}, overhangs by {}mm)".format(
                            ref, cx, cy, grp, worst[0], worst[1]))
        elif len(inside) > 1:
            errs.append("{} sits in multiple {!r} blocks: {}".format(
                ref, grp, inside))
    if errs:
        raise AssertionError("floorplan violations:\n  " + "\n  ".join(errs))
    return ("floorplan: {} blocks in {} groups, no same-group overlaps, every "
            "component contained".format(
                len(BLOCKS), len({g for _, g, *_ in BLOCKS})))


# Pads look like:  (pad "1" smd rect (at -0.775 0 90) (size 0.9 1) ...
# Two \S+ swallow the type and shape; the optional third `at` value is the
# pad angle, which these builders always set equal to the footprint's.
_PAD_RE = re.compile(
    r'\(pad "([^"]*)" \S+ \S+ \(at ([-\d.]+) ([-\d.]+)(?: ([-\d.]+))?\) '
    r'\(size ([\d.]+) ([\d.]+)\)')
_HEAD_RE = re.compile(r'\n  \(at ([-\d.]+) ([-\d.]+)(?: ([-\d.]+))?\)\n')
_REF_RE = re.compile(r'\(property "Reference" "([^"]+)"')

def _pads_of(fp):
    """Yield (num, lx, ly, sx, sy) for every pad in a footprint string."""
    for m in _PAD_RE.finditer(fp):
        yield (m.group(1), float(m.group(2)), float(m.group(3)),
               float(m.group(5)), float(m.group(6)))


EDGE_CLEAR = 0.3
def check_on_board(fps):
    """CHECK 5 -- every pad's copper sits >= EDGE_CLEAR inside Edge.Cuts.

    Courtyards are allowed to graze the outline -- the RM2's does, by
    design, because that is how the RF keepout gets pushed off the board --
    but copper never is. Reads the pads back out of the generated text
    rather than trusting a parallel bookkeeping table, so it cannot drift
    from what actually lands in the file. np_thru_hole pads are matched too,
    so mounting and socket holes are checked as well.
    """
    errs = []
    for fp in fps:
        ref, head = _REF_RE.search(fp), _HEAD_RE.search(fp)
        if not ref or not head:
            continue
        ref = ref.group(1)
        fx, fy = float(head.group(1)), float(head.group(2))
        frot = float(head.group(3) or 0.0)
        cs, sn = math.cos(math.radians(frot)), math.sin(math.radians(frot))
        swap = abs(frot % 180 - 90) < 1e-6   # 90/270 swaps a pad's extents
        for num, lx, ly, sx, sy in _pads_of(fp):
            bx = fx + lx * cs + ly * sn
            by = fy - lx * sn + ly * cs
            if swap:
                sx, sy = sy, sx
            for lo, hi, axis in [(bx - sx / 2, bx + sx / 2, "x"),
                                 (by - sy / 2, by + sy / 2, "y")]:
                bl, bh = BOARD[axis + "1"], BOARD[axis + "2"]
                if lo < bl + EDGE_CLEAR - 1e-6 or hi > bh - EDGE_CLEAR + 1e-6:
                    errs.append("{} pad {} spans {}={:g}..{:g}, outside the "
                                "{:g}..{:g} outline less {}mm".format(
                                    ref, num, axis, lo, hi, bl, bh, EDGE_CLEAR))
    if errs:
        raise AssertionError("copper-to-edge violations:\n  "
                             + "\n  ".join(sorted(set(errs))))
    return ("copper-to-edge: every pad on {} footprints is >= {}mm inside "
            "Edge.Cuts".format(len(fps), EDGE_CLEAR))


# ---- CHECK 3 -- reuse gm.check_overlaps() with an extended expectation ----
# gm.check_overlaps() reads the module-global _expected_overlap, so swapping
# that global is enough to teach it this variant's one legitimate new
# collision: band electronics living inside the switch courtyards.
_gm_expected_overlap = gm._expected_overlap

def _expected_overlap_mini(r1, r2):
    if _gm_expected_overlap(r1, r2):
        return True          # each key's diode under its own switch
    sw = {f"SW{i}" for i in range(1, 17)}
    return ((r1 in sw and r2 in BAND_REFS) or
            (r2 in sw and r1 in BAND_REFS))

gm._expected_overlap = _expected_overlap_mini
```

- [ ] **Step 4: Run the tests and verify they pass**

Run: `python3 test_macropad_mini.py`
Expected: `32/32 passed`

- [ ] **Step 5: Commit**

```bash
git add generate_macropad_mini.py test_macropad_mini.py
git commit -m "Add the mini variant's four geometric checks"
```

---

### Task 6: Placement — key matrix and north strip

The matrix first (it is the fixed point), then the one strip with no keys in
it. Every coordinate below was checked for courtyard collisions by hand; the
checks in Task 8 are what confirm it.

**Files:**
- Modify: `generate_macropad_mini.py`
- Test: run `python3 -c "import generate_macropad_mini as m; m.build_pcb()"`

**Interfaces:**
- Consumes: everything from Tasks 4–5, plus `gm.fp_gateron`, `gm.fp_diode`,
  `gm.fp_usbc`, `gm.fp_sot23_5`, `gm.fp_0603`, `gm.fp_slide`,
  `gm.fp_btn6mm`, `gm.fp_swd_header`, `gm.fp_rm2`, `gm.fp_hole`, `gm.U`,
  `gm.track`, `gm.track_box`
- Produces: `build_pcb() -> str` (partial — bands and the file wrapper come
  in Tasks 7 and 8), plus the module-level accumulator `PLACED` that
  `check_back_clearance()` consumes

North strip contents and why each is where it is:

| ref | part | side | rot | x | y |
|---|---|---|---|---|---|
| SW17 | slide switch | F | 90 | 3.45 | 8.75 |
| J1 | USB-C | F | 180 | 16.60 | 4.60 |
| U4 | USBLC6 ESD | F | 0 | 27.00 | 4.00 |
| J3 | SWD header | B | 0 | 30.50 | 12.20 |
| R1 | 5.1k CC1 | F | 0 | 32.50 | 4.00 |
| SW18 | RESET | B | 0 | 11.20 | 13.85 |
| SW19 | BOOTSEL | B | 0 | 21.20 | 13.85 |
| R2 | 5.1k CC2 | F | 0 | 37.00 | 4.00 |
| R9 | 330 BOOTSEL | B | 0 | 36.00 | 13.85 |
| LED2 | STATUS | F | 0 | 41.50 | 4.00 |
| R12 | 330 | F | 0 | 46.00 | 4.00 |
| LED1 | CHG | F | 0 | 50.50 | 4.00 |
| R10 | 470 | F | 0 | 55.50 | 4.00 |
| R11 | 10k | F | 0 | 55.50 | 8.50 |
| U6 | RM2 | F | 270 | 68.00 | 8.75 |

`SW17` at rot 90 sends its lever (local −Y) to board −X, out through the west
edge. `J1` at rot 180 faces the north edge, unchanged from the base board;
`y=4.60` puts its courtyard at 0.45–9.87, which is 0.48 mm clear of the
`SW18`/`SW19` row below it. `U6` at rot 270 sends its antenna edge (local −X)
to board −Y, off the north edge; at `y=8.75` its courtyard runs 0.20–17.30
and its body edge sits at y=0.50, so 0.5 mm of board falls inside the nominal
RF keepout — small enough that no keepout zone is emitted. Both LEDs are on
the front here, where they can be seen.

Three departures from the spec's north strip, all forced by geometry:

- **The RM2 is at the east end and the USB-C at the west**, not the other way
  round. The RM2's signal pads exit its board-south and board-east faces, and
  `U1` sits at x 62 in band B1 directly below; the spec's west-end RM2 would
  put every gSPI net on a trip across the whole board. Antenna-to-cable
  separation goes *up*, from the spec's 58 mm to 62 mm.
- **RESET, BOOTSEL, the SWD header and the slide switch are here, not in
  band B3.** They are the tall parts, and an 8.9 mm band cannot hold a slide
  switch turned to face the west edge (10.6 mm) or a SWD header (9.2 mm).
  Putting them on the top edge also makes them genuinely reachable, which is
  what the spec wanted from B3 in the first place. B3 keeps the charger and
  the battery connector.
- **Rotation 270, not 90.** Both stand the module on end; only 270 points the
  antenna edge off the *north* edge. See the mapping in Task 3.

- [ ] **Step 1: Add the placement bookkeeping and the matrix**

Append to `generate_macropad_mini.py`:

```python
# ============================================================ PCB ==========
# ref -> (side, x, y, halfx, halfy). Parallel to gm.FPBOX, but carries the
# side, which check_back_clearance() needs and FPBOX does not record.
PLACED = {}

def place(ref, side, x, y, halfx, halfy, rot=0, band=None):
    """Register a footprint's courtyard with both registries at once."""
    if rot in (90, 270):
        halfx, halfy = halfy, halfx
    gm.FPBOX.append((ref, x, y, halfx, halfy))
    PLACED[ref] = (side, x, y, halfx, halfy)
    if band:
        BAND_REFS.add(ref)


def place_box(ref, side, xlo, xhi, ylo, yhi, band=None):
    """place() for footprints whose courtyard is not centred on the origin --
    the Gateron socket (-9.7..+7.9 in X) and the USB-C receptacle."""
    place(ref, side, (xlo + xhi) / 2, (ylo + yhi) / 2,
          (xhi - xlo) / 2, (yhi - ylo) / 2, band=band)


def build_pcb():
    fps = []
    gm.FPBOX.clear()
    PLACED.clear()
    BAND_REFS.clear()

    # ---------------------------------------------- KEY MATRIX -------
    # The fixed point. 19.05mm pitch is mechanical, so this rectangle is
    # what every other number on the board is fitted around.
    for i, (r, c) in enumerate(gm.KEYS):
        x, y = key_xy(r, c)
        n_sw = f"N_R{r}C{c}"
        fps.append(gm.fp_gateron(f"SW{i+1}", x, y, n_sw, f"COL{c}",
                                 gm.U("sym", f"SW{i+1}")))
        # the socket's back courtyard is asymmetric: -9.7 .. +7.9 in X
        place_box(f"SW{i+1}", "B", x - 9.7, x + 7.9, y - 7.5, y + 7.5)
        # Each key's diode tucks under its own switch. rot=270, so its
        # courtyard is the 2.5 x 1.15mm land turned on its side -- pass the
        # rotation to place() or the checks scan the wrong extents.
        fps.append(gm.fp_diode(f"D{i+1}", x - 8.5, y + 1.0, 270, f"ROW{r}",
                               n_sw, gm.U("sym", f"D{i+1}")))
        place(f"D{i+1}", "B", x - 8.5, y + 1.0, 2.5, 1.15, rot=270)
    return fps
```

- [ ] **Step 2: Verify the matrix places without collisions**

```bash
python3 - <<'EOF'
import generate_macropad_mini as m, generate_macropad as gm
fps = m.build_pcb()
print(len(fps), "footprints")
print(m.check_back_clearance(m.PLACED))
u, e = gm.check_overlaps()
print(f"{len(e)} expected, {len(u)} unexpected overlaps")
assert not u, u
EOF
```

Expected: `32 footprints`, back clearance passes, `16 expected, 0 unexpected`.

The 16 expected overlaps are each key's diode under its own switch — the base
module's original rule, still in force through `_expected_overlap_mini`.

- [ ] **Step 3: Add the north strip**

Insert before `return fps` in `build_pcb()`:

```python
    # ---------------------------------------------- NORTH STRIP ------
    # The only full-width band with no keys in it, so everything that needs
    # a board edge, a user's finger or a line of sight lives here.

    # Power switch on the WEST edge: fp_slide's lever points local -Y, and
    # rot=90 turns that into board -X, straight out through the edge.
    fps.append(gm.fp_slide("SW17", 3.45, 8.75, 90, gm.U("sym", "SW17"),
                           {1: "VSYS", 2: "EN_LDO", 3: "GND"}))
    place("SW17", "F", 3.45, 8.75, 5.3, 3.1, rot=90)

    # USB-C on the NORTH edge (the one placement the user fixed). rot=180
    # points the mouth toward -Y with the pads south of it.
    usb_net = {"A1": "GND", "B12": "GND", "A12": "GND", "B1": "GND", "S1": "GND",
               "A4": "VBUS", "B9": "VBUS", "A9": "VBUS", "B4": "VBUS",
               "A5": "CC1", "B5": "CC2", "A6": "USB_DP", "B6": "USB_DP",
               "A7": "USB_DM", "B7": "USB_DM", "A8": None, "B8": None}
    # Courtyard is 5.32 either side in X, but -4.15 .. +5.27 in Y, and rot=180
    # flips that to -5.27 .. +4.15 -- hence place_box rather than place.
    ux, uy = 16.60, 4.60
    fps.append(gm.fp_usbc("J1", ux, uy, 180, gm.U("sym", "J1"), usb_net))
    place_box("J1", "F", ux - 5.32, ux + 5.32, uy - 4.15, uy + 5.27)

    fps.append(gm.fp_sot23_5("U4", "USBLC6-2SC6", 27.00, 4.00, 0,
                             gm.U("sym", "U4"),
                             {1: "USB_DM", 2: "GND", 3: "USB_DP", 4: "USB_DP",
                              5: "VBUS", 6: "USB_DM"}, npins=6))
    place("U4", "F", 27.00, 4.00, 1.7, 2.0)

    # Front-side passives and indicators, west to east along the top.
    for ref, val, n1, n2, px, py, led in [
            ("R1", "5.1k", "CC1", "GND", 32.50, 4.00, False),
            ("R2", "5.1k", "CC2", "GND", 37.00, 4.00, False),
            ("LED2", "STATUS", "GND", "LED2_A", 41.50, 4.00, True),
            ("R12", "330", "STATUS_LED", "LED2_A", 46.00, 4.00, False),
            ("LED1", "CHG", "STAT", "LED_A", 50.50, 4.00, True),
            ("R10", "470", "RM2_DATA", "RM2_DOUT", 55.50, 4.00, False),
            ("R11", "10k", "RM2_DATA", "RM2_NIRQ", 55.50, 8.50, False)]:
        fps.append(gm.fp_0603(ref, val, px, py, 0, gm.U("sym", ref), n1, n2,
                              led=led))
        place(ref, "F", px, py, 1.5, 0.9)

    # Debug and programming, on the BACK so their through-hole leads come out
    # in the strip rather than under the switch plate.
    fps.append(gm.fp_btn6mm("SW18", "RESET", 11.20, 13.85, 0,
                            gm.U("sym", "SW18"), "RUN", "GND", side="B"))
    place("SW18", "B", 11.20, 13.85, 4.4, 3.5)
    fps.append(gm.fp_btn6mm("SW19", "BOOTSEL", 21.20, 13.85, 0,
                            gm.U("sym", "SW19"), "BOOTSEL", "GND", side="B"))
    place("SW19", "B", 21.20, 13.85, 4.4, 3.5)
    fps.append(gm.fp_swd_header("J3", 30.50, 12.20, 0, gm.U("sym", "J3"),
                                "SWCLK", "GND", "SWDIO", side="B"))
    place("J3", "B", 30.50, 12.20, 2.2, 4.6)
    fps.append(gm.fp_0603("R9", "330", 36.00, 13.85, 0, gm.U("sym", "R9"),
                          "BOOTSEL", "QSPI_SS", side="B"))
    place("R9", "B", 36.00, 13.85, 1.5, 0.9)

    # RM2 stood on end at the EAST end: rot=270 sends its antenna edge
    # (local -X) to board -Y, so the 18.5mm RF keepout falls off the north
    # edge and costs no board area. The reference text goes to the module
    # centre because the default ref_at is out in the keepout, off-board;
    # the "RF KEEPOUT" marking is dropped for the same reason.
    fps.append(gm.fp_rm2("U6", 68.00, 8.75, gm.U("sym", "U6"), rot=270,
                         ref_at=(0, 0), val_at=(0, 0), keepout_text=False))
    place("U6", "F", 68.00, 8.75, 8.55, 7.55, rot=270)
```

- [ ] **Step 4: Verify the north strip places cleanly**

```bash
python3 - <<'EOF'
import generate_macropad_mini as m, generate_macropad as gm
fps = m.build_pcb()
print(len(fps), "footprints")
print(m.check_back_clearance(m.PLACED))
print(m.check_cell_clearance())
u, e = gm.check_overlaps()
print(f"{len(e)} expected, {len(u)} unexpected")
for r1, r2, amt in u:
    print(f"  {r1} <-> {r2}: {amt:.2f}mm")
assert not u
EOF
```

Expected: `47 footprints`, both checks pass, `16 expected, 0 unexpected`.
If an unexpected pair appears, nudge the offending X in the table above and
re-run — the check is the arbiter, not the table.

- [ ] **Step 5: Commit**

```bash
git add generate_macropad_mini.py
git commit -m "Place the mini variant's key matrix and north strip"
```

---

### Task 7: Placement — the three back bands

Everything the old board kept in its east column, now packed into the three
clear strips between the key rows. All back-side, all rot 0.

**Files:**
- Modify: `generate_macropad_mini.py`
- Test: run the checks as in Task 6

**Interfaces:**
- Consumes: `pack_row()`, `band_rows()`, `place()` and the builders' new
  `side="B"`
- Produces: `build_pcb()` returning all 87 footprints

Band contents, in packing order. Courtyard half-widths in brackets.

**B1 — RP2040 core.** `U1` sits at x 62.00 on the band centreline (its 4.2
half-height needs the full 8.9mm band), close to both the RM2 above it and
the USB-C's escape. The QFN's north pads face row A, its south pads face
row B — so the flash and the +3V3 decoupling go in row A, the crystal and
its caps in row B, matching which side of the die their pins exit.

- row A (y 34.65), packed **west** from x 57.60:
  `U5`[1.8], `C22`[1.5], `C7`[1.5], `C14`[1.5], `C15`[1.5], `C16`[1.5],
  `C17`[1.5], `C18`[1.5], `C19`[1.5]
- row B (y 39.05), packed **west** from x 57.60:
  `Y1`[1.9], `C20`[1.5], `C21`[1.5], `C10`[1.5], `C11`[1.5], `C12`[1.5],
  `C13`[1.5], `R8`[1.5], `C9`[1.5]
- row A, packed **east** from x 66.40: `FB1`[1.5]
- row B, packed **east** from x 66.40: `C6`[1.5]
- `H1` at (3.50, 36.85), `H2` at (73.00, 36.85)

**B2 — power.** Packed east-to-west from x 75.5 so the power path sits under
`U1` and feeds its decoupling from below.

- row A (y 53.70), packed **west** from x 75.50:
  `C4`[1.5], `C3`[1.5], `U3`[1.7], `Q1`[1.7], `D17`[2.5]
- row B (y 58.10), packed **west** from x 75.50:
  `C5`[1.5], `R7`[1.5], `R6`[1.5], `R5`[1.5]

**B3 — charger, battery, mounting.** Below the cell, so the JST is reachable.

- `H3` at (3.50, 74.95), `J2` at (12.00, 74.95), `H4` at (73.00, 74.95)
- row A (y 72.75), packed **east** from x 17.00:
  `C1`[1.5], `U2`[1.7], `R3`[1.5], `C2`[1.5], `R4`[1.5]
- row B (y 77.15): empty — reserved for the board's silkscreen title.

All three bands' row positions come from `band_rows()`, which is
`band centre ± 2.20`. The numbers above are what it returns; they are here so
the ordering is readable, not as a second source of truth.

- [ ] **Step 1: Add the bands**

Insert before `return fps` in `build_pcb()`:

```python
    # ---------------------------------------------- BACK BANDS -------
    # Everything below is on B.Cu, inside the switch courtyards. That is
    # deliberate and it is what makes the board this small; see the module
    # docstring. check_back_clearance() proves each part clears the real
    # pads and holes.
    P = 1.5   # 0603 courtyard half-width
    b1a, b1b = band_rows("B1")
    b2a, b2b = band_rows("B2")
    b3a, _b3b = band_rows("B3")

    def put_0603(ref, val, n1, n2, px, py, led=False):
        fps.append(gm.fp_0603(ref, val, px, py, 0, gm.U("sym", ref), n1, n2,
                              led=led, side="B"))
        place(ref, "B", px, py, 1.5, 0.9, band=True)

    # ---- B1: RP2040 core ----
    # QFN-56 sides: 1-14 west, 15-28 south, 29-42 east, 43-56 north. QSPI and
    # USB leave north (row A, toward the USB-C), crystal and SWD leave south
    # (row B), the matrix leaves west, the RM2 nets leave east.
    u1x, u1y = 62.00, sum(BANDS["B1"]) / 2
    rp_net = {n: netname for (n, _label, netname) in gm.RP2040_PINOUT}
    rp_net[57] = "GND"
    fps.append(gm.fp_rp2040("U1", u1x, u1y, gm.U("sym", "U1"), rp_net, side="B"))
    place("U1", "B", u1x, u1y, 4.2, 4.2, band=True)

    xa = pack_row([("U5", 1.8), ("C22", P), ("C7", P), ("C14", P), ("C15", P),
                   ("C16", P), ("C17", P), ("C18", P), ("C19", P)],
                  b1a, 57.60, -1)
    xb = pack_row([("Y1", 1.9), ("C20", P), ("C21", P), ("C10", P), ("C11", P),
                   ("C12", P), ("C13", P), ("R8", P), ("C9", P)],
                  b1b, 57.60, -1)
    xa.update(pack_row([("FB1", P)], b1a, 66.40, +1))
    xb.update(pack_row([("C6", P)], b1b, 66.40, +1))

    fps.append(gm.fp_flash8("U5", xa["U5"], b1a, 0, gm.U("sym", "U5"),
                            {1: "QSPI_SS", 2: "QSPI_SD1", 3: "QSPI_SD2",
                             4: "GND", 5: "QSPI_SD0", 6: "QSPI_SCLK",
                             7: "QSPI_SD3", 8: "+3V3"}, side="B"))
    place("U5", "B", xa["U5"], b1a, 1.8, 1.3, band=True)
    fps.append(gm.fp_crystal_smd("Y1", "12MHz", xb["Y1"], b1b, 0,
                                 gm.U("sym", "Y1"), "XIN", "XOUT", side="B"))
    place("Y1", "B", xb["Y1"], b1b, 1.9, 1.55, band=True)

    for ref, val, n1, n2 in [
            ("C22", "100n", "+3V3", "GND"),
            ("C7",  "10u",  "+3V3", "GND"),
            ("C14", "100n", "+3V3", "GND"), ("C15", "100n", "+3V3", "GND"),
            ("C16", "100n", "+3V3", "GND"), ("C17", "100n", "+3V3", "GND"),
            ("C18", "100n", "+3V3", "GND"), ("C19", "100n", "+3V3", "GND"),
            ("FB1", "ferrite", "+3V3", "ADC_AVDD")]:
        put_0603(ref, val, n1, n2, xa[ref], b1a)
    for ref, val, n1, n2 in [
            ("C20", "18p",  "XIN", "GND"), ("C21", "18p", "XOUT", "GND"),
            ("C10", "1u",   "VREG_VIN", "GND"),
            ("C11", "1u",   "DVDD", "GND"),
            ("C12", "100n", "DVDD", "GND"), ("C13", "100n", "DVDD", "GND"),
            ("R8",  "1k",   "RUN", "+3V3"), ("C9", "100n", "RUN", "GND"),
            ("C6",  "100n", "ADC_AVDD", "GND")]:
        put_0603(ref, val, n1, n2, xb[ref], b1b)

    # ---- B2: power path, VBUS -> D17 -> VSYS <- Q1 <- BAT+, VSYS -> U3 ----
    xa = pack_row([("C4", P), ("C3", P), ("U3", 1.7), ("Q1", 1.7), ("D17", 2.5)],
                  b2a, 75.50, -1)
    xb = pack_row([("C5", P), ("R7", P), ("R6", P), ("R5", P)], b2b, 75.50, -1)

    fps.append(gm.fp_diode("D17", xa["D17"], b2a, 0, "VSYS", "VBUS",
                           gm.U("sym", "D17"), val="B5819W"))
    place("D17", "B", xa["D17"], b2a, 2.5, 1.15, band=True)
    fps.append(gm.fp_sot23("Q1", "DMG3415U", xa["Q1"], b2a, 0, gm.U("sym", "Q1"),
                           {1: "VBUS", 2: "BAT+", 3: "VSYS"}, side="B"))
    place("Q1", "B", xa["Q1"], b2a, 1.7, 1.8, band=True)
    fps.append(gm.fp_sot23_5("U3", "AP2112K-3.3", xa["U3"], b2a, 0,
                             gm.U("sym", "U3"),
                             {1: "VSYS", 2: "GND", 3: "EN_LDO", 4: None,
                              5: "+3V3"}, side="B"))
    place("U3", "B", xa["U3"], b2a, 1.7, 2.0, band=True)
    put_0603("C3", "1u", "VSYS", "GND", xa["C3"], b2a)
    put_0603("C4", "10u", "+3V3", "GND", xa["C4"], b2a)
    for ref, val, n1, n2 in [("R5", "100k", "EN_LDO", "GND"),
                             ("R6", "1M", "BAT+", "VBAT_SENSE"),
                             ("R7", "1M", "VBAT_SENSE", "GND"),
                             ("C5", "100n", "VBAT_SENSE", "GND")]:
        put_0603(ref, val, n1, n2, xb[ref], b2b)

    # ---- B3: charger and battery, below the cell so the JST is reachable ----
    fps.append(gm.fp_jst_sh("J2", 12.00, 74.95, 0, gm.U("sym", "J2"),
                            "BAT+", "GND"))
    place("J2", "B", 12.00, 74.95, 2.9, 3.28, band=True)

    xa = pack_row([("C1", P), ("U2", 1.7), ("R3", P), ("C2", P), ("R4", P)],
                  b3a, 17.00, +1)
    fps.append(gm.fp_sot23_5("U2", "MCP73831", xa["U2"], b3a, 0,
                             gm.U("sym", "U2"),
                             {1: "STAT", 2: "GND", 3: "BAT+", 4: "VBUS",
                              5: "PROG"}, side="B"))
    place("U2", "B", xa["U2"], b3a, 1.7, 2.0, band=True)
    for ref, val, n1, n2 in [("C1", "4.7u", "VBUS", "GND"),
                             ("R3", "6.8k", "PROG", "GND"),
                             ("C2", "4.7u", "BAT+", "GND"),
                             ("R4", "1k", "VBUS", "LED_A")]:
        put_0603(ref, val, n1, n2, xa[ref], b3a)

    # ---------------------------------------------- mounting holes ---
    # Two in B1, two in B3, at the extreme west and east of each: a
    # 69.5 x 38.1mm rectangle. The spec put two of them in the north strip,
    # but that strip's west and east ends are taken by the slide switch, the
    # USB-C and the RM2, and its middle is a poor place for a screw. Below
    # row 3 there is only 1mm of board, so a true four-corner pattern is not
    # available at this size -- the spec already flags that as the cost of
    # the shrink. band=True because these sit inside the switch courtyards
    # like everything else in a band.
    for hi, (hx, hy) in enumerate([(3.50, 36.85), (73.00, 36.85),
                                   (3.50, 74.95), (73.00, 74.95)], start=1):
        fps.append(gm.fp_hole(f"H{hi}", hx, hy))
        place(f"H{hi}", "B", hx, hy, 2.4, 2.4, band=True)
```

- [ ] **Step 2: Run every geometric check**

```bash
python3 - <<'EOF'
import generate_macropad_mini as m, generate_macropad as gm
fps = m.build_pcb()
print(len(fps), "footprints")
print(m.check_back_clearance(m.PLACED))
print(m.check_cell_clearance())
print(m.check_blocks_grouped())
print(m.check_on_board(fps))
u, e = gm.check_overlaps()
print(f"overlaps: {len(e)} expected, {len(u)} unexpected")
for r1, r2, amt in u:
    print(f"  {r1} <-> {r2}: {amt:.2f}mm")
assert not u
EOF
```

Expected: `87 footprints` and all five checks passing with 0 unexpected
overlaps. If a check fails, adjust the coordinate it names and re-run. The
usual failure is a packed row running past `BAND_X0`/`BAND_X1` — move a part
to the other row or the other end.

- [ ] **Step 3: Commit**

```bash
git add generate_macropad_mini.py
git commit -m "Place the mini variant's three back bands"
```

---

### Task 8: Board file, zones, and `main()`

Wrap the footprints in a `.kicad_pcb`, write the project, and wire up the
whole build.

**Files:**
- Modify: `generate_macropad_mini.py`

**Interfaces:**
- Consumes: `gm.build_blocks`, `gm.NETS`, `gm.NETI`, `gm.NU`,
  `gm.build_schematic`, `gm.build_pro`, `gm.build_dru`, `gm.export_libs`,
  `gm.check_fab_limits`, `gm.check_parens`, `gm.guard_existing_board`
- Produces: `build_pcb() -> str` (now the complete file) and `main()`

Two differences from the base board's wrapper:

- **No antenna keepout zone.** The RM2's keepout is off-board; only 0.5 mm
  of board falls inside it. The old board spent 18.5 × 14.5 mm on a zone.
- **The title moves to `B.SilkS`.** The front is switch bodies edge to edge
  and the north strip is full, so the only clear silkscreen on the board is
  band B3's empty second row. Back silk needs `(justify mirror)`.

- [ ] **Step 1: Close out `build_pcb()`**

Replace the bare `return fps` at the end of `build_pcb()` with:

```python
    # ---------------------------------------------- board file -------
    blocks_gfx = gm.build_blocks([(n, x0, y0, x1, y1)
                                  for (n, _g, x0, y0, x1, y1) in BLOCKS])
    print(check_blocks_grouped())
    print(check_back_clearance(PLACED))
    print(check_cell_clearance())
    print(check_on_board(fps))

    nets_decl = "\n".join(f'  (net {i} "{n}")' for i, n in enumerate(gm.NETS))
    b = BOARD
    edge = (f'  (gr_rect (start {b["x1"]} {b["y1"]}) (end {b["x2"]} {b["y2"]}) '
            f'(stroke (width 0.1) (type solid)) (fill none) (layer "Edge.Cuts") '
            f'(uuid "{gm.NU("edge")}"))')
    # B.SilkS, in band B3's empty second row -- the only clear silkscreen on
    # the board. Back silk has to be mirrored or it reads backwards.
    title = (f'  (gr_text "SMK MACRO PAD 4x4 MINI -- RP2040 + RM2  rev A" '
             f'(at 2.5 77.6) (layer "B.SilkS") (uuid "{gm.NU("gt")}")\n'
             f'    (effects (font (size 1.5 1.5) (thickness 0.25)) '
             f'(justify left mirror)))')
    # NO antenna keepout zone. U6 is rotated so its RF keepout points off the
    # north edge; only 0.5mm of board falls inside it. The base board spends
    # 18.5 x 14.5mm on a keepout zone -- this variant spends none, which is a
    # meaningful part of how it got smaller.
    zones = ""
    for layer in ("F.Cu", "B.Cu"):
        zones += f'''  (zone (net {gm.NETI["GND"]}) (net_name "GND") (layer "{layer}") (uuid "{gm.NU("zone", layer)}") (hatch edge 0.5)
    (connect_pads (clearance 0.5))
    (min_thickness 0.25) (filled_areas_thickness no)
    (fill yes (thermal_gap 0.5) (thermal_bridge_width 0.5))
    (polygon (pts (xy {b["x1"]} {b["y1"]}) (xy {b["x2"]} {b["y1"]}) (xy {b["x2"]} {b["y2"]}) (xy {b["x1"]} {b["y2"]})))
  )
'''
    return _PCB_TEMPLATE.format(
        nets_decl=nets_decl, fps="".join(fps), edge=edge, title=title,
        blocks_gfx=blocks_gfx, zones=zones)
```

`build_pcb()` now returns the finished file as a string rather than the list
of footprints, so the ad-hoc verification snippets from Tasks 6 and 7 no
longer apply — the checks run inside it, and `main()` prints their output.

- [ ] **Step 2: Add the file template**

The base module inlines its `(kicad_pcb ...)` wrapper as an f-string inside
`build_pcb()`. Copy that wrapper — `generate_macropad.py:1484-1582`, from
`(kicad_pcb (version 20240108)` through the closing `{zones})` — into a
module-level `_PCB_TEMPLATE` in `generate_macropad_mini.py`, converting the
f-string interpolations to `str.format` fields. Six fields remain:
`{nets_decl}`, `{fps}`, `{edge}`, `{title}`, `{blocks_gfx}`, `{zones}`. The
copied text contains no literal `{` or `}` — grep to confirm before
converting, and double any that turn up.

Change exactly one line of the copied text — the title block:

```
    (title "SMK Macro Pad MINI -- 4x4, RP2040 + RM2 wireless, back-mounted electronics")
```

Everything else (layers, stackup, `pcbplotparams`) is copied verbatim: the
stackup is a property of the order class, not of this layout, and the two
boards share it.

Place `_PCB_TEMPLATE` immediately above `def build_pcb():`.

- [ ] **Step 3: Add `main()`**

Append to `generate_macropad_mini.py`:

```python
# ============================================================ main =========
def main():
    gm.FPBOX.clear()
    gm.guard_existing_board()          # reads gm.PRJDIR -- repointed at import
    print(gm.check_fab_limits())
    sch = gm.build_schematic()         # identical circuit, reused verbatim
    pcb = build_pcb()
    pro = gm.build_pro()
    dru = gm.build_dru(0.15)
    for name, content in [(f"{PROJ}.kicad_sch", sch), (f"{PROJ}.kicad_pcb", pcb),
                          (f"{PROJ}.kicad_pro", pro), (f"{PROJ}.kicad_dru", dru)]:
        with open(os.path.join(PRJDIR, name), "w") as f:
            f.write(content)
        print(f"wrote {name}  ({len(content)//1024} kB)")
    for name in (f"{PROJ}.kicad_sch", f"{PROJ}.kicad_pcb"):
        print(gm.check_parens(open(os.path.join(PRJDIR, name)).read(), name))
    unexpected, expected = gm.check_overlaps()
    print("overlap scan: {} expected (each key's diode under its own switch, "
          "plus band electronics inside the socket courtyards), {} unexpected"
          .format(len(expected), len(unexpected)))
    if unexpected:
        print("UNEXPECTED OVERLAPS -- investigate:")
        for r1, r2, amt in unexpected:
            print(f"  {r1} <-> {r2}: overlap ~{amt:.2f}mm (courtyard bounding boxes)")
        raise SystemExit(1)
    # Writes kbd.pretty / kbd.kicad_sym / the lib tables into PRJDIR, and on
    # the way through runs check_schematic() -- spec CHECK 6, "every pin
    # still connected". The schematic is reused verbatim, so it should read
    # exactly as it does for the main board.
    gm.export_libs()


if __name__ == "__main__":
    main()
```

- [ ] **Step 4: Generate the board**

```bash
python3 generate_macropad_mini.py
ls -la smk_macropad_mini/
```

Expected: every check printing a pass line, `0 unexpected` overlaps, and
`smk_macropad_mini/` containing `.kicad_sch`, `.kicad_pcb`, `.kicad_pro`,
`.kicad_dru`, `kbd.pretty/`, `kbd.kicad_sym`, `fp-lib-table`, `sym-lib-table`.

- [ ] **Step 5: Confirm the existing board was not touched**

```bash
git status --short smk_macropad/
```

Expected: no output. If `smk_macropad/` shows changes, the `gm.PROJ`/
`gm.PRJDIR` repointing failed — stop and fix it before going further.

- [ ] **Step 6: Run the unit tests once more**

Run: `python3 test_macropad_mini.py`
Expected: `32/32 passed`. (Importing the module runs no build, so the tests
are unaffected by `main()`.)

- [ ] **Step 7: Commit**

```bash
git add generate_macropad_mini.py smk_macropad_mini/
git commit -m "Generate the mini variant board: zones, outline, project files"
```

---

### Task 9: DRC, render, and the README note

The generated board is ratsnest-only, so unconnected items are expected.
What must be clean is clearance, edge and hole violations, plus schematic
parity.

**Files:**
- Modify: `README.md`
- Verify: `smk_macropad_mini/smk_macropad_mini.kicad_pcb`

- [ ] **Step 1: Run DRC with schematic parity**

```bash
/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli pcb drc \
  --format json --severity-error --severity-warning --schematic-parity \
  -o /tmp/mini-drc.json \
  smk_macropad_mini/smk_macropad_mini.kicad_pcb
python3 - <<'EOF'
import json, collections
d = json.load(open("/tmp/mini-drc.json"))
for section in ("violations", "unconnected_items", "schematic_parity"):
    items = d.get(section, [])
    c = collections.Counter(i["type"] for i in items)
    print(f"{section}: {len(items)}")
    for t, n in c.most_common():
        print(f"    {n:4d}  {t}")
EOF
```

Expected: `unconnected_items` around 250 (every net, unrouted — this is
normal for a ratsnest-only board). `violations` should contain **no**
`clearance`, `copper_edge_clearance`, `hole_clearance`, `hole_near_hole` or
`courtyards_overlap` entries. `schematic_parity` should be empty or contain
only footprint-field notes.

If a real violation appears, fix the placement in Task 6 or 7, regenerate,
and re-run. Do not proceed with clearance or edge violations outstanding.

- [ ] **Step 2: Render both sides and look at them**

```bash
/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli pcb render \
  --side top  -o /tmp/mini-top.png --width 1600 --height 1900 \
  smk_macropad_mini/smk_macropad_mini.kicad_pcb
/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli pcb render \
  --side bottom -o /tmp/mini-bottom.png --width 1600 --height 1900 \
  smk_macropad_mini/smk_macropad_mini.kicad_pcb
```

Read both images. Confirm by eye:
- the switch field fills the board with only a thin margin
- the RM2 stands at the top right with its blank antenna edge against the
  north edge, and the USB-C is on the north edge
- the back shows three tidy horizontal bands of parts threading between the
  socket holes, with `U1` in the top band
- `U5`'s pin-1 marker and `U1`'s pin-1 corner appear mirrored relative to
  the front-side library rendering — that is the back-side flip working

This is the review the spec asks for before deciding anything about routing.

- [ ] **Step 3: Note the variant and its one hazard in the README**

Add to `README.md`, in the same voice as the surrounding text:

```markdown
## Mini variant

`generate_macropad_mini.py` builds `smk_macropad_mini/`: the same circuit on
a 76.5 x 90.65mm board (down from 120 x 100mm, 42% less area) by shrinking
the outline to the switch field and moving the electronics to the back,
into the clear bands between the key rows. Design notes:
`docs/superpowers/specs/2026-08-15-macropad-mini-variant-design.md`.

It imports `generate_macropad.py` rather than forking it, so a fix to a
footprint builder reaches both boards.

**Do not run "Update Footprints from Library" on the mini board.** Most of
its parts are placed on B.Cu by mirroring a front-side library footprint,
so KiCad would silently un-flip every one of them. This is the same hazard
the main board already carries, for the same reason.
```

- [ ] **Step 4: Commit**

```bash
git add README.md
git commit -m "Document the mini variant and its update-from-library hazard"
```

---

## What this plan does not do

- **No routing.** Deferred by explicit decision; the board ships
  ratsnest-only exactly as `generate_macropad.py`'s does. The placement is
  routing-*aware* (the QFN's pin sides face the parts that use them, the
  power path reads left to right, the RM2's isolation resistors sit beside
  it) but nothing is connected.
- **No circuit change.** `build_schematic()` is reused verbatim, so the
  netlist is identical to the main board's and `check_schematic()` passes
  unchanged.
- **No change to `smk_macropad/`.** Tasks 1–3 each prove the base module's
  output is byte-identical; Task 8 step 5 proves the directory is untouched.
- **No case or plate design.**
- **The RF question is not resolved.** The antenna is now 62mm from the
  USB-C shell on the same edge — the least favourable neighbour it could
  have. That was chosen deliberately to save 8mm of board height, and it is
  written up in the spec's "Accepted trade-off" section. This board should
  be treated as pre-production until a real one is measured.
