#!/usr/bin/env python3
"""One-command, gated rebuild of the mini board (plan task T11).

    python3 build_mini.py [--root DIR] [--workdir DIR] [--keep] [--no-install]
                          [--skip-labels]

Steps (each failure exits non-zero, naming the step):
  1 preflight   no ~*.lck in smk_macropad_mini/ or smk_macropad/; smk_macropad/
                git-clean (skipped with a warning when --root is not a git repo)
  2 regenerate  rm the mini board, run generate_macropad_mini.py
  3 route       copy the project into a scratch dir, run route_macropad_mini.py
  4 fill        kicad-cli pcb drc --refill-zones --save-board (persist fills)
  5 labels      KiCad-python place_labels_mini.py --solve   (--skip-labels skips)
  6 drc gate    0 errors, 0 unconnected, 0 parity, warnings only in ALLOWED_WARNINGS
  7 erc gate    0 ERC errors (workdir schematic)
  8 safety      full-size board untouched (git diff) and generate_macropad byte hash
  9 install     copy the routed board over the repo's mini board (--no-install skips)
 10 summary

The generator writes into the repo's smk_macropad_mini/, so that dir is backed up
first and restored on any failure and on --no-install (a dry run leaves it as it was). Python 3.9 stdlib.
"""
import argparse
import glob
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

PROJ = "smk_macropad_mini"
KPY = ("/Applications/KiCad/KiCad.app/Contents/Frameworks/Python.framework/"
       "Versions/Current/bin/python3")
KICAD_CLI = shutil.which("kicad-cli") or "/opt/homebrew/bin/kicad-cli"

# Warning types that may remain in the DRC result. Start empty: every warning
# fails the build until it has been explained and added here with a reason.
ALLOWED_WARNINGS = set()

GM_LEN = 486269
GM_SHA = "c3b6c0a73de0d4c6531e2ac2619e9d469ef9a0bfdfe20ec6113861d72180200b"
GM_SNIPPET = ("import hashlib,generate_macropad as gm; gm.FPBOX.clear(); "
              "t=gm.build_schematic()+gm.build_pcb()+gm.build_pro()+gm.build_dru(0.15); "
              "print(len(t), hashlib.sha256(t.encode()).hexdigest())")

PROJECT_FILES = [f"{PROJ}.kicad_pro", f"{PROJ}.kicad_dru", f"{PROJ}.kicad_sch",
                 "fp-lib-table", "sym-lib-table", "kbd.kicad_sym"]


class BuildError(Exception):
    pass


# ---------------------------------------------------------------- pure gates

def find_locks(root):
    """KiCad lock files (~name.lck) in both project directories."""
    out = []
    for d in (PROJ, "smk_macropad"):
        out += sorted(glob.glob(os.path.join(root, d, "~*.lck")))
    return out


def drc_problems(data, allowed=ALLOWED_WARNINGS):
    """Return a list of human-readable gate failures for a DRC JSON dict."""
    probs = []
    viol = data.get("violations", [])
    errs = [v for v in viol if v.get("severity") == "error"]
    warns = [v for v in viol if v.get("severity") == "warning"]
    unconn = data.get("unconnected_items", [])
    parity = data.get("schematic_parity", [])
    if errs:
        probs.append(f"{len(errs)} DRC errors: {_by_type(errs)}")
    if unconn:
        probs.append(f"{len(unconn)} unconnected items")
    if parity:
        probs.append(f"{len(parity)} schematic parity problems: {_by_type(parity)}")
    bad = [w for w in warns if w.get("type") not in allowed]
    if bad:
        probs.append(f"{len(bad)} disallowed warnings: {_by_type(bad)}")
    return probs


def _by_type(items):
    c = {}
    for v in items:
        c[v.get("type", "?")] = c.get(v.get("type", "?"), 0) + 1
    return ", ".join(f"{k} x{n}" for k, n in sorted(c.items()))


def drc_counts(data):
    c = {}
    for v in data.get("violations", []):
        k = f"{v.get('severity', '?')}:{v.get('type', '?')}"
        c[k] = c.get(k, 0) + 1
    c["unconnected_items"] = len(data.get("unconnected_items", []))
    c["schematic_parity"] = len(data.get("schematic_parity", []))
    return c


def erc_error_count(data):
    return sum(1 for s in data.get("sheets", []) for v in s.get("violations", [])
               if v.get("severity") == "error")


def board_stats(path):
    txt = open(path).read()
    return (len(re.findall(r"^\s*\(segment\b", txt, re.M)),
            len(re.findall(r"^\s*\(via\b", txt, re.M)))


# ------------------------------------------------------------------ helpers

def is_git_repo(root):
    r = subprocess.run(["git", "-C", root, "rev-parse", "--show-toplevel"],
                       capture_output=True, text=True)
    return r.returncode == 0 and os.path.realpath(r.stdout.strip()) == os.path.realpath(root)


def run(cmd, cwd, log, what, ok=(0,)):
    """Run a command, tee its output to a log file, raise BuildError on failure."""
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    with open(log, "w") as f:
        f.write(f"$ {' '.join(cmd)}\n[exit {r.returncode}]\n{r.stdout}\n--- stderr ---\n{r.stderr}")
    if r.returncode not in ok:
        tail = "\n".join((r.stdout + r.stderr).strip().splitlines()[-15:])
        raise BuildError(f"{what} failed (exit {r.returncode}); log {log}\n{tail}")
    return r


class Timer:
    def __init__(self):
        self.rows = []

    def step(self, name):
        t = self

        class _C:
            def __enter__(s):
                s.t0 = time.time()
                print(f"== {name}", flush=True)

            def __exit__(s, *exc):
                t.rows.append((name, time.time() - s.t0))
        return _C()


# -------------------------------------------------------------------- main

def _build(a, backup):
    root = os.path.abspath(a.root)
    prj = os.path.join(root, PROJ)
    repo_board = os.path.join(prj, f"{PROJ}.kicad_pcb")
    tm = Timer()
    summary = {}
    if a.workdir:
        work = os.path.abspath(a.workdir)
        os.makedirs(work, exist_ok=True)
    else:
        work = tempfile.mkdtemp(prefix="build_mini_")
    summary["workdir"] = work
    git = is_git_repo(root)

    with tm.step("1 preflight"):
        locks = find_locks(root)
        if locks:
            raise BuildError("lock files present (close KiCad first):\n  " + "\n  ".join(locks))
        if git:
            r = subprocess.run(["git", "-C", root, "status", "--porcelain", "smk_macropad/"],
                               capture_output=True, text=True)
            if r.stdout.strip():
                raise BuildError("smk_macropad/ is not git-clean:\n" + r.stdout)
        else:
            print(f"WARNING: {root} is not a git repo; git checks skipped")

    with tm.step("2 regenerate"):
        if os.path.isdir(prj):
            shutil.copytree(prj, backup, symlinks=True)
        else:
            raise BuildError(f"{prj} not found")
        if os.path.exists(repo_board):
            os.remove(repo_board)
        r = run([sys.executable, "generate_macropad_mini.py"], root,
                os.path.join(work, "generate.log"), "generate_macropad_mini.py")
        if "UNEXPECTED OVERLAPS" in r.stdout or re.search(r"^FAIL", r.stdout, re.M):
            raise BuildError("generator check reported a failure; see generate.log")
        if not os.path.exists(repo_board):
            raise BuildError("generator did not write the board")

    with tm.step("3 route in scratch"):
        un_dir = os.path.join(work, "unrouted")
        pdir = os.path.join(work, PROJ)
        for d in (un_dir, pdir):
            if os.path.isdir(d):
                shutil.rmtree(d)
            os.makedirs(d)
        un = os.path.join(un_dir, f"{PROJ}.kicad_pcb")
        shutil.copy2(repo_board, un)
        for f in PROJECT_FILES:
            shutil.copy2(os.path.join(prj, f), pdir)
        shutil.copytree(os.path.join(prj, "kbd.pretty"), os.path.join(pdir, "kbd.pretty"))
        link = os.path.join(pdir, "3dmodels")
        target = os.path.realpath(os.path.join(prj, "3dmodels"))
        if os.path.exists(target):
            os.symlink(target, link)
        else:
            print("WARNING: 3dmodels not found; not linked")
        routed = os.path.join(pdir, f"{PROJ}.kicad_pcb")
        run([sys.executable, "route_macropad_mini.py", "--board", un,
             "--json", os.path.join(work, "route.json"), "--emit-file", routed],
            root, os.path.join(work, "route.log"), "router (gate A)")
        if not os.path.exists(routed):
            raise BuildError("router exited 0 but wrote no routed board")

    with tm.step("4 fill zones"):
        run([KICAD_CLI, "pcb", "drc", "--refill-zones", "--save-board", "--format", "json",
             "-o", os.path.join(work, "fill_drc.json"), routed],
            work, os.path.join(work, "fill.log"), "zone fill")

    summary["labels_moved"] = None
    with tm.step("5 labels"):
        if a.skip_labels:
            print("skipped (--skip-labels)")
        else:
            r = run([KPY, "place_labels_mini.py", routed, "--solve",
                     "--report", os.path.join(work, "labels.json")], root,
                    os.path.join(work, "labels.log"), "label solver")
            m = re.search(r"(\d+) moved, (\d+) failed", r.stdout)
            summary["labels_moved"] = int(m.group(1)) if m else None

    with tm.step("6 DRC gate"):
        drc_json = os.path.join(work, "drc.json")
        run([KICAD_CLI, "pcb", "drc", "--format", "json", "--severity-error",
             "--severity-warning", "--schematic-parity", "--refill-zones",
             "-o", drc_json, routed], work, os.path.join(work, "drc.log"), "DRC")
        data = json.load(open(drc_json))
        summary["drc"] = drc_counts(data)
        probs = drc_problems(data)
        if probs:
            raise BuildError("DRC gate failed (see %s):\n  %s" % (drc_json, "\n  ".join(probs)))

    with tm.step("7 ERC gate"):
        erc_json = os.path.join(work, "erc.json")
        sch = os.path.join(pdir, f"{PROJ}.kicad_sch")
        run([KICAD_CLI, "sch", "erc", "--format", "json", "--severity-error",
             "--severity-warning", "-o", erc_json, sch], work,
            os.path.join(work, "erc.log"), "ERC")
        n = erc_error_count(json.load(open(erc_json)))
        summary["erc_errors"] = n
        if n:
            raise BuildError(f"ERC gate failed: {n} errors (see {erc_json})")

    with tm.step("8 safety"):
        if git:
            r = subprocess.run(["git", "-C", root, "diff", "--exit-code", "HEAD", "--",
                                "generate_macropad.py", "smk_macropad/"],
                               capture_output=True, text=True)
            if r.returncode:
                raise BuildError("full-size board changed vs HEAD:\n" + r.stdout[:2000])
        r = subprocess.run([sys.executable, "-B", "-c", GM_SNIPPET], cwd=root,
                           capture_output=True, text=True)
        got = (r.stdout.strip().splitlines() or [''])[-1].split()
        if r.returncode or got != [str(GM_LEN), GM_SHA]:
            raise BuildError(f"generate_macropad hash mismatch: got {r.stdout.strip() or r.stderr[-300:]!r}")

    with tm.step("9 install"):
        if a.no_install:
            print("skipped (--no-install)")
        else:
            shutil.copy2(routed, repo_board)
            print(f"installed -> {repo_board}")
    summary["installed"] = not a.no_install

    summary["segments"], summary["vias"] = board_stats(routed)
    return summary, tm, work


def build(a):
    """Run the flow. The repo's mini project dir is backed up before the
    generator touches it and restored on any failure and on --no-install, so
    only a fully green installing build changes the repo."""
    root = os.path.abspath(a.root)
    prj = os.path.join(root, PROJ)
    holder = tempfile.mkdtemp(prefix="build_mini_bak_")
    backup = os.path.join(holder, PROJ)
    ok = False
    try:
        res = _build(a, backup)
        ok = True
        return res
    finally:
        if os.path.isdir(backup) and not (ok and not a.no_install):
            shutil.rmtree(prj, ignore_errors=True)
            shutil.copytree(backup, prj, symlinks=True)
            print(f"repo {PROJ}/ restored to its pre-build state")
        shutil.rmtree(holder, ignore_errors=True)


def print_summary(summary, tm):
    print("\n==== SUMMARY ====")
    for k, v in sorted(summary.get("drc", {}).items()):
        if v:
            print(f"  DRC {k}: {v}")
    print(f"  DRC total entries: {sum(summary.get('drc', {}).values())}")
    print(f"  ERC errors: {summary.get('erc_errors')}")
    print(f"  segments: {summary.get('segments')}  vias: {summary.get('vias')}")
    print(f"  labels moved: {summary.get('labels_moved')}")
    print(f"  installed: {summary.get('installed')}")
    for name, dt in tm.rows:
        print(f"  {name}: {dt:.1f}s")
    print(f"  workdir: {summary.get('workdir')}")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", default=os.path.dirname(os.path.abspath(__file__)),
                    help="repo root (default: this script's directory)")
    ap.add_argument("--workdir", help="scratch build dir (default: a fresh temp dir)")
    ap.add_argument("--keep", action="store_true",
                    help="keep the workdir on success (always kept on failure)")
    ap.add_argument("--no-install", action="store_true",
                    help="dry run: do not copy the routed board into the repo")
    ap.add_argument("--skip-labels", action="store_true", help="skip the silk label solver")
    a = ap.parse_args(argv)
    try:
        summary, tm, work = build(a)
    except BuildError as e:
        print(f"\nBUILD FAILED: {e}", file=sys.stderr)
        return 1
    print_summary(summary, tm)
    if a.keep or a.workdir:
        print(f"workdir kept: {work}")
    else:
        shutil.rmtree(work, ignore_errors=True)
        print("workdir removed (pass --keep or --workdir to keep it)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
