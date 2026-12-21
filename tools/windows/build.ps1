# Build dist\StarEdge\StarEdge.exe. Run from the repository root in PowerShell:
#   powershell -ExecutionPolicy Bypass -File tools\windows\build.ps1
$ErrorActionPreference = "Stop"
$root = Resolve-Path "$PSScriptRoot\..\.."
Set-Location $root

if (-not (Test-Path .venv)) { py -3 -m venv .venv }
.\.venv\Scripts\python -m pip install --upgrade pip
.\.venv\Scripts\pip install -r requirements-windows.txt pyinstaller

# DejaVu: the Edge is drawn in it and Windows doesn't have it (free licence)
$fonts = "staredge\fonts"
if (-not (Test-Path "$fonts\DejaVuSans.ttf")) {
    New-Item -ItemType Directory -Force $fonts, build | Out-Null
    $zip = "build\dejavu.zip"
    Invoke-WebRequest "https://github.com/dejavu-fonts/dejavu-fonts/releases/download/version_2_37/dejavu-fonts-ttf-2.37.zip" -OutFile $zip
    Expand-Archive $zip -DestinationPath build\dejavu -Force
    foreach ($f in "DejaVuSans.ttf", "DejaVuSans-Bold.ttf", "DejaVuSansMono.ttf", "DejaVuSansMono-Bold.ttf", "LICENSE") {
        Copy-Item (Get-ChildItem -Recurse build\dejavu -Filter $f | Select-Object -First 1).FullName $fonts
    }
}

New-Item -ItemType Directory -Force build | Out-Null
.\.venv\Scripts\python -c "from PIL import Image; Image.open('staredge/icon.png').save('build/staredge.ico', sizes=[(16,16),(32,32),(48,48),(256,256)])"
.\.venv\Scripts\pyinstaller --noconfirm --distpath dist --workpath build\pyinstaller tools\windows\staredge.spec
Write-Host "Built dist\StarEdge\StarEdge.exe"
