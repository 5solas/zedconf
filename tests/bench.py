#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.8"
# dependencies = []
# ///
"""Speed comparison of the two implementations on a generated project.
The Python implementation runs through `uv run --script`, as in run_tests.py.

usage: uv run tests/bench.py [DIRS] [FILES_PER_DIR] [LOG_LINES]
       defaults: 2000 dirs x 20 files (40,000 files), 20,000 compile lines

Scenario "scan": a big tree without build system (folder walk + JSON).
Scenario "log" : a big cctc build log whose lines use an option file (-f).
Each tool runs 3 times per scenario; the best wall time is shown. The first
run warms the OS file cache, so the numbers compare the tools, not the disk.
"""
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from run_tests import IMPLS, EXE  # noqa: E402


def make_tree(root, dirs, per_dir):
    for d in range(dirs):
        sub = root / f"mod{d // 100:03d}" / f"part{d:05d}"
        sub.mkdir(parents=True)
        for f in range(per_dir):
            ext = ".h" if f % 4 == 0 else ".c"
            (sub / f"f{f:03d}{ext}").write_text("int x;\n")


def make_log(root, lines):
    (root / "inc.opt").write_text("\n".join(f'-I"inc/dir{i}"' for i in range(40)) + "\n")
    with open(root / "build.log", "w") as f:
        for i in range(lines):
            f.write(f'+ "C:/TASKING/ctc/bin/ctc" --core=tc1.6.2 -Ctc37x -f inc.opt -DID={i} '
                    f'--iso=99 -o out/f{i}.src src/m{i // 100}/f{i}.c\n')


def best_of(cmd, env, n=3):
    times = []
    for _ in range(n):
        t = time.perf_counter()
        r = subprocess.run(cmd, env=env, capture_output=True, text=True)
        times.append(time.perf_counter() - t)
        if r.returncode != 0:
            sys.exit(r.stdout + r.stderr)
    return min(times)


def main():
    dirs, per_dir, lines = (int(a) for a in (sys.argv[1:] + ["2000", "20", "20000"])[:3]) if len(sys.argv) > 1 else (2000, 20, 20000)
    if not EXE.exists():
        sys.exit(f"{EXE} missing: build it first")
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        scan_root, log_root = tmp / "scan", tmp / "log"
        make_tree(scan_root, dirs, per_dir)
        log_root.mkdir()
        make_log(log_root, lines)
        print(f"scan: {dirs * per_dir:,} files in {dirs:,} folders | log: {lines:,} compile lines | "
              f"{os.cpu_count()} CPUs\n")
        print(f"{'scenario':10}{'python':>10}{'rust':>10}{'speed-up':>10}")
        for name, args in (("scan", [str(scan_root)]), ("log", [str(log_root), "--log", "build.log"])):
            t = {}
            for impl in IMPLS:
                env = dict(os.environ, CLANGD_GEN_HOME=str(tmp / f"home-{impl}"),
                           CLANGD_GEN_CONFIG=str(tmp / f"cfg-{impl}.yaml"))
                t[impl] = best_of(IMPLS[impl] + args, env)
            print(f"{name:10}{t['python']:>9.3f}s{t['rust']:>9.3f}s{t['python'] / t['rust']:>9.1f}x")


if __name__ == "__main__":
    main()
