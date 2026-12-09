#!/usr/bin/env python3
"""End-to-end tests for both implementations of clangd-gen.

usage: python tests/run_tests.py            (build the Rust binary first, see README)

Part A - parity and "project untouched", with CLANGD_GEN_HOME / CLANGD_GEN_CONFIG
         pointing into a temp folder:
  * every scenario runs with the Python and the Rust implementation;
  * the files they write (compile_commands.json, root.txt, config.yaml) must be
    byte-identical once each run's temp data folder is replaced by <HOME>;
  * the project folder must have exactly the same files, sizes and mtimes afterwards.
Part B - clangd really uses the result (needs clangd on PATH):
  * clangd reads only its real user config, so this part temporarily rewrites
    %LOCALAPPDATA%/clangd/config.yaml (~/.config/clangd/config.yaml on Linux)
    and restores the original afterwards, even on failure;
  * `clangd --check` must report no diagnostics. Lines like "E[...] tweak: ... FAIL"
    are clangd testing its own refactorings and are ignored.
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
FIX = REPO / "tests" / "fixtures"
EXE = REPO / "rust" / "target" / "release" / ("clangd-gen.exe" if os.name == "nt" else "clangd-gen")
IMPLS = {
    "python": [sys.executable, str(REPO / "python" / "clangd_gen.py")],
    "rust": [str(EXE)],
}
DIAG = re.compile(r"^E\[[^\]]+\] \[([^\]]+)\] (.*)$", re.M)
MINGW_USER_CONFIG = "# my own settings\r\nCompileFlags:\r\n  Add: [--target=x86_64-w64-mingw32]\r\n"
WINDOWS = os.name == "nt"
results = []


def report(name, problems):
    results.append((name, problems))


def snapshot(root):
    return sorted((str(p.relative_to(root)), p.stat().st_size, p.stat().st_mtime_ns)
                  for p in Path(root).rglob("*"))


def run(impl, args, home, cfg, cwd=None):
    env = dict(os.environ, CLANGD_GEN_HOME=str(home), CLANGD_GEN_CONFIG=str(cfg))
    if cfg is None:
        env.pop("CLANGD_GEN_CONFIG")
    r = subprocess.run(IMPLS[impl] + args, env=env, cwd=cwd, capture_output=True,
                       text=True, encoding="utf-8", errors="replace")
    return r.returncode, r.stdout + r.stderr


def posix(p):
    return str(p).replace("\\", "/")


def outputs(home, cfg):
    """Every file the tool wrote, with the data folder path made neutral."""
    files = {}
    for p in sorted(Path(home).rglob("*")):
        rel = posix(p.relative_to(home))
        if p.is_file() and "/cmake-build/" not in "/" + rel:
            files[rel] = p.read_bytes()
    if Path(cfg).exists():
        files["<config>"] = Path(cfg).read_bytes()
    h = posix(home).encode()
    return {k: v.replace(h, b"<HOME>") for k, v in files.items()}


def prepare(name, tmp, ctc):
    """Copy a fixture to tmp/<name>/proj and fill in its templates."""
    root = Path(tmp) / name / "proj"
    shutil.copytree(FIX / name.split("+")[0], root)
    for tpl in list(root.rglob("*.in")):
        text = tpl.read_text().replace("@CTC@", posix(ctc)).replace("@CTC_WIN@", str(ctc).replace("/", "\\"))
        tpl.with_suffix("").write_text(text)
        tpl.unlink()
    return root


SCENARIOS = [
    # name, fixture-derived extra args, text the summary must contain
    ("pc_scan", [], "source : folder scan"),
    ("cmake", [], "source : cmake"),
    ("tasking", [], "source : dry run of"),
    ("tasking+log", ["--log", "build.log"], "source : build log"),
]


def part_a(tmp, ctc):
    for name, extra, expect in SCENARIOS:
        if name == "cmake" and not (shutil.which("cmake") and (not WINDOWS or shutil.which("gcc"))):
            report(f"A {name}: skipped (cmake/gcc missing)", [])
            continue
        if name == "tasking" and not (shutil.which("amk") or shutil.which("make")):
            report(f"A {name}: skipped (no amk/make)", [])
            continue
        root = prepare(name, tmp, ctc)
        if name == "tasking+log":
            (root / "Debug" / "makefile").unlink(missing_ok=True)
        before = snapshot(root)
        outs = {}
        for impl in IMPLS:
            home, cfg = Path(tmp) / name / f"home-{impl}", Path(tmp) / name / f"cfg-{impl}" / "config.yaml"
            cfg.parent.mkdir(parents=True)
            cfg.write_bytes(MINGW_USER_CONFIG.encode())
            code, out = run(impl, [str(root), *extra], home, cfg, cwd=root)
            problems = [] if code == 0 and expect in out else [f"exit {code}, output:\n{out}"]
            if snapshot(root) != before:
                problems.append("project folder changed")
            text = cfg.read_text(encoding="utf-8", newline="")
            if not text.startswith(MINGW_USER_CONFIG):
                problems.append("user part of config.yaml was not kept byte for byte")
            report(f"A {name} [{impl}]", problems)
            outs[impl] = outputs(home, cfg)
            # second run must change nothing
            code, out2 = run(impl, [str(root), *extra], home, cfg, cwd=root)
            if not (re.search(r"db     : .*\(unchanged\)", out2) and re.search(r"config : .*\(unchanged\)", out2)):
                report(f"A {name} [{impl}] rerun is a no-op", [out2])
        report(f"A {name}: python and rust wrote identical files",
               [] if outs["python"] == outs["rust"] else [diff(outs["python"], outs["rust"])])
        cdb = outs["rust"].get(next((k for k in outs["rust"] if k.endswith("compile_commands.json")), ""), b"")
        rsp = b"".join(v for k, v in outs["rust"].items() if k.endswith(".rsp"))
        if name == "pc_scan":
            problems = [] if b'"@<HOME>/projects/' in cdb else ["entries do not use a response file"]
            if b'"-Iinclude/my lib"\n' not in rsp:
                problems.append('response file lacks the quoted "-Iinclude/my lib"')
            report("A pc_scan: shared flags moved to a response file", problems)
        if name == "tasking+log":
            # main.c has a flag with a backslash -> stays inline; timer.c -> response file
            ok = b'"-DOUT_DIR=C:\\\\out"' in cdb and cdb.count(b'"@<HOME>/projects/') == 2
            report("A tasking+log: unsafe flags stay inline, others use a response file",
                   [] if ok else [cdb.decode(errors="replace")])
        if name.startswith("tasking"):
            want = [b"-D__CORE_TC162__"] + ([b"-D__CPU_TC37X__", b"-std=c99"] if name == "tasking" else [b"-std=c11"])
            missing = [w.decode() for w in want if w not in cdb + rsp]
            cfg_text = outs["rust"]["<config>"]
            for w in (b"--target=i686-unknown-none-elf", b"<HOME>/tasking_clangd.h", b"fake_tasking/ctc/include"):
                if w not in cfg_text:
                    missing.append(w.decode())
            report(f"A {name}: TASKING flags present", [f"missing {m}" for m in missing])


def diff(a, b):
    lines = []
    for k in sorted(set(a) | set(b)):
        if a.get(k) != b.get(k):
            lines.append(f"{k} differs:\n--- python\n{a.get(k, b'<missing>').decode(errors='replace')[:1500]}\n"
                         f"--- rust\n{b.get(k, b'<missing>').decode(errors='replace')[:1500]}")
    return "\n".join(lines)


def part_a_remove_list(tmp, ctc):
    root = prepare("pc_scan", Path(tmp) / "rm", ctc)
    for impl in IMPLS:
        home, cfg = Path(tmp) / "rm" / f"home-{impl}", Path(tmp) / "rm" / f"cfg-{impl}.yaml"
        cfg.write_bytes(MINGW_USER_CONFIG.encode())
        run(impl, [str(root)], home, cfg)
        _, listed = run(impl, ["--list"], home, cfg)
        problems = [] if posix(root) in listed else [f"--list lacks project: {listed}"]
        run(impl, [str(root), "--remove"], home, cfg)
        if cfg.read_bytes() != MINGW_USER_CONFIG.encode():
            problems.append("config after --remove is not the original user text")
        if any((Path(home) / "projects").iterdir()):
            problems.append("project data folder not removed")
        report(f"A --list/--remove [{impl}]", problems)


def clangd_errors(root, rel):
    r = subprocess.run(["clangd", f"--check={posix(Path(root) / rel)}"], capture_output=True,
                       text=True, errors="ignore")
    return [f"{rel}: [{c}] {m}" for c, m in DIAG.findall(r.stdout + r.stderr)], r.stdout + r.stderr


def real_config_path():
    if WINDOWS:
        return Path(os.environ["LOCALAPPDATA"]) / "clangd" / "config.yaml"
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "clangd" / "config.yaml"


def part_b(tmp, ctc):
    if not shutil.which("clangd"):
        report("B clangd: skipped (clangd not on PATH)", [])
        return
    real = real_config_path()
    backup = real.read_bytes() if real.exists() else None
    try:
        for impl in IMPLS:
            real.parent.mkdir(parents=True, exist_ok=True)
            real.write_bytes((MINGW_USER_CONFIG if WINDOWS else "").encode())
            home = Path(tmp) / "b" / f"home-{impl}"
            cases = [("pc_scan", [], ["src/main.c", "src/net/net.h"]),
                     ("tasking+log", ["--log", "build.log"], ["src/main.c", "src/drv/timer.c", "include/board.h"])]
            if shutil.which("amk") or shutil.which("make"):
                cases.append(("tasking", [], ["src/main.c", "src/drv/timer.c", "include/board.h"]))
            for name, extra, files in cases:
                root = prepare(name, Path(tmp) / "b" / impl, ctc)
                if name == "tasking+log":
                    (root / "Debug" / "makefile").unlink(missing_ok=True)
                before = snapshot(root)
                code, out = run(impl, [str(root), *extra], home, None, cwd=root)
                problems = [] if code == 0 else [out]
                for rel in files:
                    errs, raw = clangd_errors(root, rel)
                    problems += errs
                    if name.startswith("tasking") and rel.endswith(".c") and "-triple i686" not in raw:
                        problems.append(f"{rel}: TASKING target not used (MinGW target won?)")
                if snapshot(root) != before:
                    problems.append("project folder changed")
                report(f"B clangd {name} [{impl}]: no diagnostics", problems)
    finally:
        if backup is None:
            real.unlink(missing_ok=True)
        else:
            real.write_bytes(backup)


def main():
    if not EXE.exists():
        sys.exit(f"{EXE} missing: build it first (see README)")
    with tempfile.TemporaryDirectory() as tmp:
        ctc = Path(tmp) / "fake_tasking" / "ctc"
        shutil.copytree(FIX / "fake_tasking", ctc.parent)
        part_a(tmp, ctc)
        part_a_remove_list(tmp, ctc)
        part_b(tmp, ctc)
    failed = 0
    for name, problems in results:
        print(("PASS " if not problems else "FAIL ") + name)
        for p in problems:
            print("     " + p.replace("\n", "\n     "))
        failed += bool(problems)
    print(f"\n{len(results) - failed}/{len(results)} passed")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
