<#
.SYNOPSIS
  Copies clangd-gen to the Zed data folder and prints the Zed task to add.

.DESCRIPTION
  Copies rust/target/release/clangd-gen.exe (build it first, see README),
  python/clangd_gen.py, shared/tasking_clangd.h and shared/scons_site_init.py to
  %LOCALAPPDATA%\Zed\clangd-gen\bin (or -Dest).
  It does not edit any Zed or clangd settings: it prints the tasks.json block
  for you to paste with "zed: open tasks".

.EXAMPLE
  ./install.ps1
  ./install.ps1 -Dest D:\tools\clangd-gen
#>
param(
  [string]$Dest = (Join-Path $env:LOCALAPPDATA 'Zed\clangd-gen\bin')
)
$ErrorActionPreference = 'Stop'
$repo = $PSScriptRoot
$exe = Join-Path $repo 'rust\target\release\clangd-gen.exe'

New-Item -ItemType Directory -Force -Path $Dest | Out-Null
if (Test-Path $exe) {
  Copy-Item $exe $Dest -Force
} else {
  Write-Warning "clangd-gen.exe not built yet; only the Python version (run with uv) is installed. Build: cd rust; cargo +stable-x86_64-pc-windows-gnu build --release"
}
Copy-Item (Join-Path $repo 'python\clangd_gen.py') $Dest -Force
Copy-Item (Join-Path $repo 'shared\tasking_clangd.h') $Dest -Force
Copy-Item (Join-Path $repo 'shared\scons_site_init.py') $Dest -Force

$bin = ($Dest -replace '\\', '/')
Write-Host "Installed to $Dest"
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
  Write-Warning "uv not found on PATH: the Python version runs with 'uv run --script' (install uv, e.g. 'scoop install uv' or 'winget install astral-sh.uv')."
}
# The Rust exe when it was built, else the Python version through uv.
if (Test-Path (Join-Path $Dest 'clangd-gen.exe')) {
  $cmd = "$bin/clangd-gen.exe"; $pre = ''
} else {
  $cmd = 'uv'; $pre = """run"", ""-q"", ""--script"", ""$bin/clangd_gen.py"", "
}
Write-Host ""
Write-Host "Add to %APPDATA%\Zed\tasks.json (command palette: zed: open tasks):"
Write-Host @"
  {
    "label": "clangd-gen: set up this project",
    "command": "$cmd",
    "args": [$pre"`$ZED_WORKTREE_ROOT"],
    "reveal": "no_focus",
    "hide": "on_success"
  },
  {
    "label": "clangd-gen: forget this project",
    "command": "$cmd",
    "args": [$pre"`$ZED_WORKTREE_ROOT", "--remove"],
    "reveal": "always"
  },
  {
    "label": "clangd-gen (python, uv): set up this project",
    "command": "uv",
    "args": ["run", "-q", "--script", "$bin/clangd_gen.py", "`$ZED_WORKTREE_ROOT"],
    "reveal": "no_focus",
    "hide": "on_success"
  }
"@
Write-Host "SCons projects: add  ""env"": { ""CLANGD_GEN_SCONS"": ""C:/Python27/Scripts/scons.bat"" }  to the first task if needed."
Write-Host "Key binding example: config/zed/keymap.json"
