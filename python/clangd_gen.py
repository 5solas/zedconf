#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.8"
# dependencies = []
# ///
"""clangd-gen (Python implementation): sets up clangd for a C project without
writing anything into the project folder.

Run it with uv (standard library only; uv picks a Python >= 3.8 and never
creates a .venv or uv.lock in the current folder for a --script run):
       uv run --script clangd_gen.py [ROOT] [--log BUILD_LOG] [--ctc TASKING_CTC_DIR] [--std STD]
                                     [--scons SCONS_COMMAND] [--scons-args ARGS]
       uv run --script clangd_gen.py [ROOT] --remove
       uv run --script clangd_gen.py --list
Plain `python clangd_gen.py ...` (Python >= 3.8) works too.

Outputs, all outside ROOT:
  <data>/projects/<id>/compile_commands.json   the compile database
  <data>/tasking_clangd.h                      TASKING emulation header (TASKING projects)
  <clangd user config.yaml>                    one managed block per project:
                                               If PathMatch ROOT -> CompilationDatabase <data>/projects/<id>
<data>  = $CLANGD_GEN_HOME, else %LOCALAPPDATA%/Zed/clangd-gen (Windows) or ~/.local/share/zed/clangd-gen
config  = $CLANGD_GEN_CONFIG, else clangd's user config file (%LOCALAPPDATA%/clangd/config.yaml on Windows)

The Rust implementation in ../rust must produce byte-identical files; tests/run_tests.py checks that.
See ../AGENTS.md for the rules both implementations follow.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

# Keep equal to version in rust/Cargo.toml (tools/make_release.py and tests check it).
__version__ = "0.1.0"

SKIP_DIRS = {"build", "out", "dist", "node_modules"}  # plus every name starting with "."
TOOL_NAMES = {"cctc", "cctc.exe", "ctc", "ctc.exe"}
BEGIN, END = "# >>> clangd-gen ", "# <<< clangd-gen "
ASCII_SPACE = " \t\n\r\x0b\x0c"
WINDOWS = os.name == "nt"


# ----------------------------------------------------------------- ascii ----
# ASCII-only helpers so that Python and Rust agree on every byte.
def alower(s):
    return "".join(chr(ord(c) + 32) if "A" <= c <= "Z" else c for c in s)


def aupper(s):
    return "".join(chr(ord(c) - 32) if "a" <= c <= "z" else c for c in s)


def is_word(c):
    return c.isascii() and (c.isalnum() or c == "_")


def lines_keepends(text):
    """Split after each LF, keeping it (like Rust str::split_inclusive)."""
    parts = text.split("\n")
    out = [p + "\n" for p in parts[:-1]]
    if parts[-1]:
        out.append(parts[-1])
    return out


def lines_of(text):
    """Split on LF only and drop a trailing CR (like Rust str::lines)."""
    out = text.split("\n")
    if out and out[-1] == "":
        out.pop()
    return [l[:-1] if l.endswith("\r") else l for l in out]


def read_lossy(path):
    """Bytes decoded as UTF-8 with U+FFFD for bad bytes; no newline translation."""
    with open(path, "rb") as f:
        return f.read().decode("utf-8", errors="replace")


def read_strict(path):
    """For the clangd config: refuse to rewrite a file we cannot decode."""
    with open(path, "rb") as f:
        return f.read().decode("utf-8")


# ----------------------------------------------------------------- paths ----
def norm(path, base=None):
    """Absolute, lexically normalized, forward slashes. No symlink resolution."""
    p = path.replace("\\", "/")
    absolute = p.startswith("/") or (len(p) > 1 and p[1] == ":")
    if not absolute and base is not None:
        p = base.rstrip("/") + "/" + p
    head = ""
    if len(p) > 1 and p[1] == ":":
        head, p = p[:2], p[2:]
    parts = []
    for part in p.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            if parts:
                parts.pop()
        else:
            parts.append(part)
    return head + "/" + "/".join(parts)


def data_home():
    if os.environ.get("CLANGD_GEN_HOME"):
        return norm(os.environ["CLANGD_GEN_HOME"], norm(os.getcwd()))
    if WINDOWS:
        return norm(os.environ["LOCALAPPDATA"]) + "/Zed/clangd-gen"
    base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return norm(base) + "/zed/clangd-gen"


def clangd_config_path():
    if os.environ.get("CLANGD_GEN_CONFIG"):
        return norm(os.environ["CLANGD_GEN_CONFIG"], norm(os.getcwd()))
    if WINDOWS:
        return norm(os.environ["LOCALAPPDATA"]) + "/clangd/config.yaml"
    if sys.platform == "darwin":
        return norm(os.path.expanduser("~/Library/Preferences")) + "/clangd/config.yaml"
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return norm(base) + "/clangd/config.yaml"


def fnv1a64(text):
    h = 0xCBF29CE484222325
    for b in text.encode("utf-8"):
        h = ((h ^ b) * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
    return h


def project_id(root):
    key = alower(root) if WINDOWS else root
    name = root.rstrip("/").rsplit("/", 1)[-1] or "root"
    name = "".join(c if (c.isascii() and (c.isalnum() or c in "._-")) else "_" for c in name)
    return f"{name}-{fnv1a64(key):016x}"


# ------------------------------------------------------------ tokenizing ----
def split_args(text):
    """Whitespace split; ' and " group and are removed; backslash is literal.
    Returns None when a quote is not closed (the line is then ignored)."""
    out, cur, quote, has = [], [], None, False
    for c in text:
        if quote:
            if c == quote:
                quote = None
            else:
                cur.append(c)
        elif c in "\"'":
            quote, has = c, True
        elif c in ASCII_SPACE:
            if has:
                out.append("".join(cur))
                cur, has = [], False
        else:
            cur.append(c)
            has = True
    if quote:
        return None
    if has:
        out.append("".join(cur))
    return out


def has_word(text, word):
    """word occurs with no [a-z0-9_] right before or after it (text is lower-case)."""
    start = 0
    while True:
        i = text.find(word, start)
        if i < 0:
            return False
        before = text[i - 1] if i > 0 else " "
        after = text[i + len(word)] if i + len(word) < len(text) else " "
        if not is_word(before) and not is_word(after):
            return True
        start = i + 1


def mentions_tasking(text):
    low = alower(text)
    return has_word(low, "cctc") or has_word(low, "ctc")


def basename(p):
    return p.replace("\\", "/").rsplit("/", 1)[-1]


def dirname(p):
    p = p.replace("\\", "/")
    return p.rsplit("/", 1)[0] if "/" in p else ""


# ------------------------------------------------------ TASKING options ----
_option_files = {}


def option_file_tokens(path):
    if path not in _option_files:
        try:
            text = read_lossy(path)
            _option_files[path] = split_args(text) or []
        except OSError:
            _option_files[path] = None
    return _option_files[path]


def translate(args, cwd, seen):
    """cctc/ctc options -> clang flags. Returns (flags, sources, iso_found)."""
    flags, sources, iso = [], [], False
    i = 0
    while i < len(args):
        a = args[i]

        def value(short, long):
            nonlocal i
            if a.startswith(long):
                return a[len(long):]
            if a == short and i + 1 < len(args):
                i += 1
                return args[i]
            return a[len(short):]

        if a.startswith("--include-directory=") or a.startswith("-I"):
            for p in value("-I", "--include-directory=").split(","):
                if p:
                    flags.append("-I" + norm(p, cwd))
        elif a.startswith("--define=") or a.startswith("-D"):
            v = value("-D", "--define=")
            if v:
                flags.append("-D" + v)
        elif a.startswith("--undefine=") or a.startswith("-U"):
            v = value("-U", "--undefine=")
            if v:
                flags.append("-U" + v)
        elif a.startswith("--include-file=") or a.startswith("-H"):
            for p in value("-H", "--include-file=").split(","):
                if p:
                    flags += ["-include", norm(p, cwd)]
        elif a.startswith("--cpu=") or (a.startswith("-C") and len(a) > 2):
            cpu = alower(value("-C", "--cpu="))
            if not any(f.startswith("-D__CPU__") for f in flags):
                flags.append(f"-D__CPU__={cpu}")
            flags.append(f"-D__CPU_{aupper(cpu)}__")
        elif a.startswith("--core="):
            flags.append("-D__CORE_" + aupper(a[len("--core="):]).replace(".", "") + "__")
        elif a in ("--iso=90", "--iso=99", "--iso=11", "-c90", "-c99", "-c11"):
            flags.append("-std=c" + a[-2:])
            iso = True
        elif a in ("-u", "--uchar"):
            flags.append("-funsigned-char")
        elif a.startswith("--option-file=") or a.startswith("-f"):
            f = norm(value("-f", "--option-file="), cwd)
            tokens = option_file_tokens(f) if f not in seen else None
            if tokens is not None:
                more, srcs, iso2 = translate(tokens, cwd, seen | {f})
                flags += more
                sources += srcs
                iso = iso or iso2
        elif a == "-o":
            i += 1
        elif not a.startswith("-") and alower(a).endswith(".c"):
            sources.append(norm(a, cwd))
        i += 1
    return flags, sources, iso


def entries_from_text(text, cwd, std):
    """Parse build output. Returns ({file: (directory, flags, source arg)}, [tool dirs]).
    Later lines win."""
    entries, tool_dirs = {}, []
    for line in lines_of(text):
        if "ctc" not in alower(line):
            continue
        tokens = split_args(line.lstrip("+ \t"))
        if not tokens:
            continue
        for k, tok in enumerate(tokens):
            if alower(basename(tok)) in TOOL_NAMES:
                tool_dirs.append(dirname(tok))
                flags, sources, iso = translate(tokens[k + 1:], cwd, frozenset())
                if not iso:
                    flags.insert(0, "-std=" + std)
                for src in sources:
                    entries[src] = (cwd, flags, src)
                break
    return entries, tool_dirs


SCONSTRUCT_NAMES = ["SConstruct", "Sconstruct", "sconstruct", "SConstruct.py", "Sconstruct.py", "sconstruct.py"]


def shared_file(name):
    """A file from ../shared (repository) or next to this script (installed copy)."""
    here = Path(__file__).resolve().parent
    p = here / name
    return p if p.exists() else here.parent / "shared" / name


def has_sconstruct(root):
    return any(os.path.isfile(f"{root}/{n}") for n in SCONSTRUCT_NAMES)


def run_scons(root, home, scons_cmd, scons_args):
    """`scons -n -Q --site-dir=<hook>`: SCons prints every compile command without
    running it and without writing .sconsign (see shared/scons_site_init.py).
    Returns (output text or None, note)."""
    cmd = split_args(scons_cmd) or []
    if not cmd:
        return None, "SCons command is empty"
    exe = cmd[0] if ("/" in cmd[0] or "\\" in cmd[0]) else shutil.which(cmd[0])
    if not exe:
        return None, f"{cmd[0]} not found on PATH (use --scons or CLANGD_GEN_SCONS)"
    site = home + "/scons-site"
    write_if_changed(site + "/site_init.py", shared_file("scons_site_init.py").read_bytes())
    full = [exe, *cmd[1:], "-n", "-Q", "--site-dir=" + site, *(split_args(scons_args or "") or [])]
    tmp = tempfile.mkdtemp(prefix="clangd-gen-scons-")
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", CLANGD_GEN_SCONSIGN=tmp + "/sconsign")
    try:
        r = subprocess.run(full, cwd=root, env=env, capture_output=True, encoding="utf-8", errors="replace")
    except OSError:
        return None, f"cannot run {cmd[0]}"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return r.stdout + "\n" + r.stderr, f"SCons dry run printed no cctc/ctc command (exit {r.returncode})"


def run_dry_make(makefile):
    cwd = dirname(makefile)
    if shutil.which("amk"):
        cmd = ["amk", "-a", "-n", "-f", basename(makefile)]
    elif shutil.which("make"):
        cmd = ["make", "-B", "-n", "-f", basename(makefile)]
    else:
        return "", cwd
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, encoding="utf-8", errors="replace")
    return r.stdout + "\n" + r.stderr, cwd


def find_ctc_dir(opt_ctc, tool_dirs):
    if opt_ctc:
        return norm(opt_ctc, norm(os.getcwd()))
    for d in tool_dirs:  # .../ctc/bin/cctc -> .../ctc
        if d:
            ctc = dirname(norm(d, norm(os.getcwd())))
            if os.path.isdir(ctc + "/include"):
                return ctc
    if os.environ.get("TASKING_CTC"):
        return norm(os.environ["TASKING_CTC"], norm(os.getcwd()))
    if WINDOWS:
        found = []
        for pf in sorted(os.listdir("C:/")):
            if pf.startswith("Program Files") and os.path.isdir(f"C:/{pf}/TASKING"):
                for v in sorted(os.listdir(f"C:/{pf}/TASKING")):
                    if os.path.isdir(f"C:/{pf}/TASKING/{v}/ctc/include"):
                        found.append(f"C:/{pf}/TASKING/{v}/ctc")
        if found:
            return found[-1]
    return None


# ------------------------------------------------------------- the walk ----
def walk(root):
    """Returns c files (relative), header dirs (relative, '' = root),
    TASKING makefiles (absolute, sorted shallow first), lsl_found."""
    c_files, h_dirs, makefiles, lsl = [], set(), [], False
    stack = [("", 0)]
    while stack:
        rel, depth = stack.pop()
        full = root + ("/" + rel if rel else "")
        try:
            entries = list(os.scandir(full))
        except OSError:
            continue
        for e in entries:
            name = e.name
            r = f"{rel}/{name}" if rel else name
            if e.is_dir(follow_symlinks=False):
                if not name.startswith(".") and name not in SKIP_DIRS:
                    stack.append((r, depth + 1))
            elif e.is_file(follow_symlinks=False):
                if name.endswith(".c"):
                    c_files.append(r)
                elif name.endswith(".h"):
                    h_dirs.add(rel)
                elif alower(name) == "makefile":
                    try:
                        if mentions_tasking(read_lossy(e.path)):
                            makefiles.append((depth, f"{root}/{r}"))
                    except OSError:
                        pass
                elif alower(name).endswith(".lsl") and depth <= 1:
                    lsl = True
    makefiles.sort()
    return sorted(c_files), h_dirs, [m for _, m in makefiles], lsl


def scan_entries(root, c_files, h_dirs, std):
    inc = set()
    for d in h_dirs:  # the folder and its parents, so "x.h" and "sub/x.h" both resolve
        while d:
            inc.add(d)
            d = d.rsplit("/", 1)[0] if "/" in d else ""
    inc_flags = ["-I."] + ["-I" + d for d in sorted(inc)]
    return {f"{root}/{c}": (root, [f"-std={std}", *inc_flags], c)
            for c in c_files}


def from_cmake(root, proj_dir):
    if not os.path.isfile(root + "/CMakeLists.txt") or not shutil.which("cmake"):
        return None
    build = proj_dir + "/cmake-build"
    gen = "Ninja" if shutil.which("ninja") else ("MinGW Makefiles" if WINDOWS else "Unix Makefiles")
    cmd = ["cmake", "-S", root, "-B", build, "-G", gen, "-DCMAKE_EXPORT_COMPILE_COMMANDS=ON"]
    if WINDOWS and "CC" not in os.environ and shutil.which("gcc"):
        cmd.append("-DCMAKE_C_COMPILER=gcc")
    r = subprocess.run(cmd, capture_output=True, encoding="utf-8", errors="replace")
    cdb = build + "/compile_commands.json"
    if r.returncode != 0 or not os.path.isfile(cdb):
        sys.stderr.write(r.stdout + r.stderr)
        return None
    return Path(cdb).read_bytes()


# --------------------------------------------------------------- output ----
def json_str(s):
    out = ['"']
    for c in s:
        if c == '"':
            out.append('\\"')
        elif c == "\\":
            out.append("\\\\")
        elif c == "\n":
            out.append("\\n")
        elif c == "\r":
            out.append("\\r")
        elif c == "\t":
            out.append("\\t")
        elif ord(c) < 0x20:
            out.append(f"\\u{ord(c):04x}")
        else:
            out.append(c)
    out.append('"')
    return "".join(out)


RSP_MIN_FLAGS = 4


def rsp_safe(flag):
    # Windows and Linux clang read backslashes and quotes in response files differently.
    return '"' not in flag and "\\" not in flag


def with_response_files(entries, proj_dir):
    """A flag list used by 2+ entries, with RSP_MIN_FLAGS+ flags that are all rsp_safe,
    goes to one response file; those entries get "@file" instead of the flags.
    entries: {file: (directory, flags, source arg)} -> ({file: (directory, args)}, {rsp name: text})"""
    # Count uses by content. Entries of one build line (or of a folder scan) share
    # one list object, so each distinct list is turned into a tuple only once.
    key_of, uses = {}, {}
    for _, flags, _ in entries.values():
        k = key_of.get(id(flags))
        if k is None:
            k = key_of[id(flags)] = tuple(flags)
        uses[k] = uses.get(k, 0) + 1
    at_arg, rsp = {}, {}
    for k, n in uses.items():
        if n >= 2 and len(k) >= RSP_MIN_FLAGS and all(rsp_safe(f) for f in k):
            name = f"flags-{fnv1a64(chr(10).join(k)):016x}.rsp"
            rsp[name] = "".join(f'"{f}"\n' for f in k)
            at_arg[k] = "@" + proj_dir + "/" + name
    out = {}
    for file, (directory, flags, src) in entries.items():
        at = at_arg.get(key_of[id(flags)])
        out[file] = (directory, ["clang", "-xc", *([at] if at else flags), "-c", src])
    return out, rsp


def write_response_files(proj_dir, rsp):
    for name, text in rsp.items():
        write_if_changed(f"{proj_dir}/{name}", text)
    if os.path.isdir(proj_dir):
        for name in os.listdir(proj_dir):
            if name.startswith("flags-") and name.endswith(".rsp") and name not in rsp:
                os.remove(f"{proj_dir}/{name}")


def cdb_json(entries):
    """Same layout as json.dumps(indent=2); written by hand so Rust can match it byte for byte."""
    if not entries:
        return "[]\n"
    items = []
    for file in sorted(entries):
        directory, args = entries[file]
        arg_lines = ",\n".join("      " + json_str(a) for a in args)
        items.append("  {\n"
                     f'    "directory": {json_str(directory)},\n'
                     f'    "file": {json_str(file)},\n'
                     f'    "arguments": [\n{arg_lines}\n    ]\n'
                     "  }")
    return "[\n" + ",\n".join(items) + "\n]\n"


def write_if_changed(path, data):
    data = data.encode("utf-8") if isinstance(data, str) else data
    p = Path(path)
    if p.exists() and p.read_bytes() == data:
        return False
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)
    return True


def yaml_str(s):
    return "'" + s.replace("'", "''") + "'"


def regex_escape(s):
    return "".join("\\" + c if c in "\\.^$|?*+()[]{}" else c for c in s)


def make_block(pid, root, proj_dir, add):
    lines = [f"{BEGIN}{pid} {root}", "---", "If:",
             f"  PathMatch: {yaml_str(regex_escape(root.rstrip('/')) + '/.*')}",
             "CompileFlags:", f"  CompilationDatabase: {yaml_str(proj_dir)}"]
    if add:
        lines.append("  Add:")
        lines += [f"    - {yaml_str(a)}" for a in add]
    lines.append(f"{END}{pid}")
    return "\n".join(lines) + "\n"


def split_config(text):
    """Returns (user text, [(id, block text)]). Managed blocks always sit at the end."""
    user, blocks, cur_id, cur = [], [], None, []
    for line in lines_keepends(text):
        if cur_id is None and line.startswith(BEGIN):
            cur_id, cur = line[len(BEGIN):].split(" ", 1)[0].strip(), [line]
        elif cur_id is not None:
            cur.append(line)
            if line.startswith(END + cur_id):
                blocks.append((cur_id, "".join(cur)))
                cur_id = None
        else:
            user.append(line)
    if cur_id is not None:  # unterminated block: keep it as is
        blocks.append((cur_id, "".join(cur)))
    return "".join(user), blocks


def join_config(user, blocks):
    user = user.rstrip("\n")
    parts = ([user + "\n"] if user else []) + [b if b.endswith("\n") else b + "\n" for _, b in blocks]
    return "\n".join(parts)


def update_config(cfg_path, pid, block):
    try:
        text = read_strict(cfg_path)
    except OSError:
        text = ""
    user, blocks = split_config(text)
    blocks = [(i, b) for i, b in blocks if i != pid]
    if block:
        blocks.append((pid, block))
    return write_if_changed(cfg_path, join_config(user, blocks))


# ----------------------------------------------------------------- main ----
def main():
    ap = argparse.ArgumentParser(description="Set up clangd for a C project without touching it.")
    ap.add_argument("root", nargs="?", default=os.getcwd())
    ap.add_argument("--log", help="build log with cctc/ctc command lines")
    ap.add_argument("--ctc", help="TASKING ctc folder, e.g. C:/Program Files/TASKING/TriCore v6.3r1/ctc")
    ap.add_argument("--std", help="C standard when the build does not say (TASKING: c11, else c17)")
    ap.add_argument("--scons", help='SCons command, e.g. "C:/Python27/Scripts/scons.bat" or '
                    '"C:/Python27/python.exe C:/Python27/Scripts/scons.py" (default: $CLANGD_GEN_SCONS or scons)')
    ap.add_argument("--scons-args", help='extra SCons arguments, e.g. "BUILD=debug"')
    ap.add_argument("--remove", action="store_true", help="forget this project")
    ap.add_argument("--list", action="store_true", help="list managed projects")
    ap.add_argument("--version", action="version", version=f"clangd-gen {__version__}")
    opt = ap.parse_args()

    cfg = clangd_config_path()
    if opt.list:
        try:
            _, blocks = split_config(read_strict(cfg))
        except OSError:
            blocks = []
        for _, b in blocks:
            print(b.splitlines()[0][len(BEGIN):])
        return 0

    cwd = norm(os.getcwd())
    root = norm(opt.root, cwd)
    if not os.path.isdir(root):
        sys.exit(f"clangd-gen: not a folder: {root}")
    home = data_home()
    pid = project_id(root)
    proj_dir = f"{home}/projects/{pid}"

    if opt.remove:
        changed = update_config(cfg, pid, None)
        shutil.rmtree(proj_dir, ignore_errors=True)
        print(f"clangd-gen: removed {root}\n  config : {cfg} ({'updated' if changed else 'unchanged'})")
        return 0

    c_files, h_dirs, makefiles, lsl = walk(root)
    tasking = bool(opt.log) or bool(makefiles) or lsl
    if not tasking and os.path.isfile(root + "/.cproject"):
        tasking = "tasking" in alower(read_lossy(root + "/.cproject"))

    entries, tool_dirs, source, raw_cdb, notes = {}, [], None, None, []
    if opt.log:
        log = norm(opt.log, cwd)
        if not os.path.isfile(log):
            log = norm(opt.log, root)
        entries, tool_dirs = entries_from_text(read_lossy(log), root, opt.std or "c11")
        source = f"build log {log}"
    elif has_sconstruct(root):
        scons_cmd = opt.scons or os.environ.get("CLANGD_GEN_SCONS") or "scons"
        text, note = run_scons(root, home, scons_cmd, opt.scons_args)
        if text is not None:
            entries, tool_dirs = entries_from_text(text, root, opt.std or "c11")
        if entries:
            source, tasking = "scons dry run", True
        else:
            notes.append(note)
    std = opt.std or ("c11" if tasking else "c17")
    if source is None and not opt.log:
        if tasking:
            for mk in makefiles:
                text, mk_dir = run_dry_make(mk)
                entries, tool_dirs = entries_from_text(text, mk_dir, std)
                if entries:
                    source = f"dry run of {mk}"
                    break
        else:
            raw_cdb = from_cmake(root, proj_dir)
            if raw_cdb is not None:
                source = "cmake"
    if source is None:
        entries, source = scan_entries(root, c_files, h_dirs, std), "folder scan"

    final, rsp = with_response_files(entries, proj_dir)
    write_response_files(proj_dir, {} if raw_cdb is not None else rsp)
    db_changed = write_if_changed(proj_dir + "/compile_commands.json",
                                  raw_cdb if raw_cdb is not None else cdb_json(final))
    write_if_changed(proj_dir + "/root.txt", root + "\n")

    add, ctc = [], None
    if tasking:
        write_if_changed(home + "/tasking_clangd.h", shared_file("tasking_clangd.h").read_bytes())
        add = ["--target=i686-unknown-none-elf", "-ffreestanding", "-fgnuc-version=0", "-ffixed-point",
               "-include", home + "/tasking_clangd.h", "-Wno-unknown-pragmas"]
        ctc = find_ctc_dir(opt.ctc, tool_dirs)
        if ctc:
            add += ["-idirafter", ctc + "/include"]
    cfg_changed = update_config(cfg, pid, make_block(pid, root, proj_dir, add))

    n = raw_cdb.count(b'"file"') if raw_cdb is not None else len(entries)
    print(f"clangd-gen: {root}\n"
          f"  source : {source}\n"
          f"  entries: {n}\n"
          f"  tasking: {('yes, ctc ' + ctc) if ctc else ('yes, ctc not found (use --ctc)' if tasking else 'no')}\n"
          f"  db     : {proj_dir}/compile_commands.json ({'written' if db_changed else 'unchanged'})\n"
          f"  config : {cfg} ({'updated' if cfg_changed else 'unchanged'})")
    for note in notes:
        print(f"  note   : {note}")
    if os.path.exists(root + "/.clangd") or os.path.exists(root + "/compile_commands.json"):
        print("  note   : the project has its own .clangd or compile_commands.json; "
              "a project .clangd takes priority over the user config")
    return 0


if __name__ == "__main__":
    sys.exit(main())
