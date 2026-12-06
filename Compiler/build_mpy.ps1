# Build .mpy bytecode for Pico 2 W (MicroPython 1.29 / mpy v6.3).
#
# Tools live in Compiler\ (this folder). Sources and .mpy outputs live in pico\.
#
# Edit pico\*.py, then:
#   double-click Compiler\build_mpy.bat
# Flash (Thonny closed):
#   double-click Compiler\build_and_flash.bat
#
# Adding more modules later:
#   1) Put the name (without .py) in $ModulesList below, OR pass -Modules netreq,updater
#   2) Keep editing the .py in pico\; the board runs the .mpy
# main.py is special: it compiles to app_main.mpy, and the device main.py is a tiny stub.

param(
    [switch]$Flash,
    [string]$Port = "COM5",
    # Extra same-name modules to compile (comma-separated), e.g. -Modules netreq,updater,fc_history
    [string]$Modules = ""
)

$ErrorActionPreference = "Stop"
$tools = $PSScriptRoot
# Sources: local Android project uses ..\pico\; MarksMetarMaps GitHub repo uses parent (repo root).
# To force a folder, set $pico to a full path here instead of the auto-detect below.
$parent = Split-Path $tools -Parent
$picoBeside = Join-Path $parent "pico"
if (Test-Path (Join-Path $picoBeside "main.py")) {
    $pico = $picoBeside
} elseif (Test-Path (Join-Path $parent "main.py")) {
    $pico = $parent
} else {
    throw "Firmware sources not found. Expected $picoBeside\main.py or $parent\main.py"
}

# Same-name modules: foo.py -> foo.mpy (add future large modules here).
$ModulesList = @(
    "wifi_manager"
    # "netreq"
    # "updater"
    # "fc_history"
    # "fc_forecast"
)

if ($Modules.Trim()) {
    foreach ($m in ($Modules -split ",")) {
        $name = $m.Trim()
        if ($name -and ($ModulesList -notcontains $name)) {
            $ModulesList += $name
        }
    }
}

# Prefer mpy-cross.exe in Compiler\, then user-site installs.
$mpyCross = Join-Path $tools "mpy-cross.exe"
if (-not (Test-Path $mpyCross)) {
    $mpyCross = Join-Path $env:APPDATA "Python\Python313\site-packages\mpy_cross\mpy-cross.exe"
}
if (-not (Test-Path $mpyCross)) {
    $mpyCross = Join-Path $env:APPDATA "Python\Python312\site-packages\mpy_cross\mpy-cross.exe"
}
if (-not (Test-Path $mpyCross)) {
    Write-Host "mpy-cross not found. Expected Compiler\mpy-cross.exe or install with:"
    Write-Host '  py -m pip install --user "mpy-cross==1.29.0.post2"'
    exit 1
}

$ver = & $mpyCross --version 2>&1
Write-Host "Using: $ver"
Write-Host "Sources: $pico"

$built = @()

# main.py -> app_main.mpy (device boots a stub that imports app_main)
$mainPy = Join-Path $pico "main.py"
$appMpy = Join-Path $pico "app_main.mpy"
if (-not (Test-Path $mainPy)) { throw "Missing $mainPy" }
Write-Host "Compiling app_main.mpy from main.py ..."
& $mpyCross -X heapsize=64m -O2 -s app_main.py -o $appMpy $mainPy
if ($LASTEXITCODE -ne 0) { throw "mpy-cross failed for main.py" }
$built += $appMpy

foreach ($mod in $ModulesList) {
    $src = Join-Path $pico "$mod.py"
    $out = Join-Path $pico "$mod.mpy"
    if (-not (Test-Path $src)) {
        Write-Host "Skip $mod (no $mod.py)"
        continue
    }
    Write-Host "Compiling $mod.mpy ..."
    & $mpyCross -X heapsize=32m -O2 -o $out $src
    if ($LASTEXITCODE -ne 0) { throw "mpy-cross failed for $mod.py" }
    $built += $out
}

Write-Host "Built:"
$built | ForEach-Object {
    $i = Get-Item $_
    Write-Host ("  {0}  {1} bytes" -f $i.Name, $i.Length)
}

if (-not $Flash) {
    Write-Host "Done. Flash with: build_and_flash.bat  (or build_mpy.ps1 -Flash)"
    exit 0
}

$py = "C:\Program Files\Python313\python.exe"
if (-not (Test-Path $py)) { $py = "python" }
$launcher = Join-Path $env:TEMP "pico_main_launcher.py"
@"
# Thin boot stub: full firmware is precompiled app_main.mpy (from main.py).
import app_main
"@ | Set-Content -Path $launcher -Encoding ascii

Write-Host "Flashing to $Port ..."
& $py -m mpremote connect $Port cp $appMpy :app_main.mpy
& $py -m mpremote connect $Port cp $launcher :main.py

$removePy = @()
foreach ($mod in $ModulesList) {
    $out = Join-Path $pico "$mod.mpy"
    if (-not (Test-Path $out)) { continue }
    & $py -m mpremote connect $Port cp $out ":$mod.mpy"
    $removePy += "$mod.py"
}

# Prefer .mpy over leftover .py of the same module name on the device
if ($removePy.Count -gt 0) {
    $rmList = ($removePy | ForEach-Object { "'$_'" }) -join ","
    $rmCode = @"
import os
for n in ($rmList):
    try:
        os.remove(n)
        print('removed', n)
    except OSError:
        pass
"@
    & $py -m mpremote connect $Port exec $rmCode
}

& $py -m mpremote connect $Port reset
Write-Host "Flashed and reset."
