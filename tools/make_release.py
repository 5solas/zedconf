#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.8"
# dependencies = []
# ///
"""Build the Windows release zip of clangd-gen.

usage: uv run tools/make_release.py            (run `uv run tests/run_tests.py` first)

1. checks that rust/Cargo.toml and python/clangd_gen.py have the same version;
2. builds the Rust exe (release, windows-gnu toolchain, static C runtime) with local source
   paths remapped, and checks that no local path (home, toolchain, repository) is left in it;
3. checks that both implementations print `clangd-gen <version>`;
4. writes dist/clangd-gen-v<version>-windows-x64.zip and dist/SHA256SUMS.txt.

Zip layout (flat, install.ps1 finds the files next to itself):
  clangd-gen-v<version>-windows-x64/
    clangd-gen.exe  clangd_gen.py  tasking_clangd.h  scons_site_init.py  install.ps1
    README.md  AGENTS.md  docs/*.md  config/zed/tasks.json  config/zed/keymap.json  config/clangd/config.yaml

Publishing (needs gh, see AGENTS.md "배포"):
  git tag v<version> && git push origin v<version>
  gh release create v<version> dist/clangd-gen-v<version>-windows-x64.zip dist/SHA256SUMS.txt --notes-file <notes>
"""
import hashlib
import os
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
DIST = REPO / "dist"
TOOLCHAIN = "+stable-x86_64-pc-windows-gnu"

# (path in the repository, path inside the zip folder)
FILES = [
    ("rust/target/release/clangd-gen.exe", "clangd-gen.exe"),
    ("python/clangd_gen.py", "clangd_gen.py"),
    ("shared/tasking_clangd.h", "tasking_clangd.h"),
    ("shared/scons_site_init.py", "scons_site_init.py"),
    ("install.ps1", "install.ps1"),
    ("README.md", "README.md"),
    ("AGENTS.md", "AGENTS.md"),
    ("docs/design.md", "docs/design.md"),
    ("docs/tasking.md", "docs/tasking.md"),
    ("docs/background.md", "docs/background.md"),
    ("config/zed/tasks.json", "config/zed/tasks.json"),
    ("config/zed/keymap.json", "config/zed/keymap.json"),
    ("config/clangd/config.yaml", "config/clangd/config.yaml"),
]


def fail(msg):
    sys.exit(f"make_release: {msg}")


def versions():
    cargo = re.search(r'^version = "([^"]+)"', (REPO / "rust/Cargo.toml").read_text(encoding="utf-8"), re.M)
    py = re.search(r'^__version__ = "([^"]+)"', (REPO / "python/clangd_gen.py").read_text(encoding="utf-8"), re.M)
    if not cargo or not py:
        fail("version not found in rust/Cargo.toml or python/clangd_gen.py")
    if cargo.group(1) != py.group(1):
        fail(f"version mismatch: Cargo.toml {cargo.group(1)} vs clangd_gen.py {py.group(1)}")
    return cargo.group(1)


def main():
    version = versions()
    cargo = shutil.which("cargo") or fail("cargo not on PATH")
    rustc = shutil.which("rustc") or fail("rustc not on PATH")
    # Panic locations embed source paths: the toolchain's (under the user's home folder) and this
    # repository's. Remap them so the published exe carries no local paths. RUSTFLAGS replaces the
    # rustflags of rust/.cargo/config.toml, so the static C runtime flag is repeated here.
    sysroot = subprocess.run([rustc, TOOLCHAIN, "--print", "sysroot"], capture_output=True, text=True,
                             check=True).stdout.strip()
    home = str(Path.home())
    remaps = [(home, "~"), (sysroot, "/rust-toolchain"), (str(REPO), "/clangd-gen")]
    flags = ["-C", "target-feature=+crt-static"] + [f"--remap-path-prefix={a}={b}" for a, b in remaps]
    env = dict(os.environ, CARGO_ENCODED_RUSTFLAGS="\x1f".join(flags))
    env.pop("RUSTFLAGS", None)
    subprocess.run([cargo, TOOLCHAIN, "build", "--release", "--manifest-path", str(REPO / "rust/Cargo.toml")],
                   check=True, env=env)
    exe_bytes = (REPO / FILES[0][0]).read_bytes()
    for local in {home, sysroot, str(REPO)}:
        for form in {local, local.replace("\\", "/")}:
            if form.encode() in exe_bytes:
                fail(f"the exe still contains a local path: {form}")

    want = f"clangd-gen {version}"
    uv = shutil.which("uv") or fail("uv not on PATH")
    for cmd in ([str(REPO / FILES[0][0]), "--version"],
                [uv, "run", "-q", "--script", str(REPO / "python/clangd_gen.py"), "--version"]):
        out = subprocess.run(cmd, capture_output=True, text=True).stdout.strip()
        if out != want:
            fail(f"{cmd[0]} --version printed {out!r}, expected {want!r}")

    name = f"clangd-gen-v{version}-windows-x64"
    DIST.mkdir(exist_ok=True)
    zip_path = DIST / f"{name}.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for src, dst in FILES:
            p = REPO / src
            if not p.is_file():
                fail(f"missing {src}")
            z.write(p, f"{name}/{dst}")
    digest = hashlib.sha256(zip_path.read_bytes()).hexdigest()
    (DIST / "SHA256SUMS.txt").write_text(f"{digest}  {zip_path.name}\n", encoding="utf-8", newline="\n")
    print(f"{zip_path}  ({zip_path.stat().st_size:,} bytes)\nsha256 {digest}")


if __name__ == "__main__":
    main()
