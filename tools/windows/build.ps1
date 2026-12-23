# Build dist\StarEdge\StarEdge.exe and its zip. Run from the repository root in PowerShell:
#   powershell -ExecutionPolicy Bypass -File tools\windows\build.ps1 [-Ocr]
param([switch]$Ocr)
$ErrorActionPreference = "Stop"
Set-Location (Resolve-Path "$PSScriptRoot\..\..")

if (-not (Test-Path .venv-build)) { py -3 -m venv .venv-build }
$python = ".\.venv-build\Scripts\python"
& $python -m pip install -r tools\package\requirements.txt
$flags = @()
if ($Ocr) { & $python -m pip install -r requirements-ocr.txt; $flags = @("--ocr") }
& $python tools\package\build.py @flags
exit $LASTEXITCODE
