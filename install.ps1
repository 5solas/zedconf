<#
.SYNOPSIS
  Copies clangd-gen to the Zed data folder and prints the Zed task to add.

.DESCRIPTION
  Copies clangd-gen.exe, clangd_gen.py, tasking_clangd.h and scons_site_init.py to
  %LOCALAPPDATA%\Zed\clangd-gen\bin (or -Dest). Run it from an unpacked release zip
  (files next to this script) or from a clone of the repository (rust/target/release,
  python/, shared/; build the exe first, see README).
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
$here = $PSScriptRoot

# Works from a clone of the repository and from an unpacked release zip (all files next to this script).
function Find-Part([string]$name, [string]$inRepo) {
  $flat = Join-Path $here $name
  if (Test-Path $flat) { return $flat }
  $repoPath = Join-Path $here $inRepo
  if (Test-Path $repoPath) { return $repoPath }
  return $null
}

New-Item -ItemType Directory -Force -Path $Dest | Out-Null
$exe = Find-Part 'clangd-gen.exe' 'rust\target\release\clangd-gen.exe'
if ($exe) {
  Copy-Item $exe $Dest -Force
} else {
  Write-Warning "clangd-gen.exe not built yet; only the Python version (run with uv) is installed. Build: cd rust; cargo +stable-x86_64-pc-windows-gnu build --release"
}
foreach ($part in @(@('clangd_gen.py', 'python\clangd_gen.py'),
                    @('tasking_clangd.h', 'shared\tasking_clangd.h'),
                    @('scons_site_init.py', 'shared\scons_site_init.py'))) {
  $src = Find-Part $part[0] $part[1]
  if (-not $src) { throw "missing $($part[0]) next to install.ps1 (or $($part[1]) in the repository)" }
  Copy-Item $src $Dest -Force
}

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
