# Builds dist\ZofaxClipping-Setup.exe on a Windows PC.
# Needs: Python 3.12 (python.org, tick "Add to PATH") and Inno Setup 6 (jrsoftware.org/isdl.php).
# Run from the repo root in PowerShell:   powershell -ExecutionPolicy Bypass -File desktop\build_windows.ps1
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)

python -m venv .venv-build
.\.venv-build\Scripts\python -m pip install --upgrade pip
.\.venv-build\Scripts\pip install -r backend\requirements.txt -r desktop\requirements.txt

if (-not (Test-Path desktop\ffmpeg\ffmpeg.exe)) {
  Write-Host "Downloading ffmpeg..."
  $zip = "$env:TEMP\ffmpeg.zip"
  Invoke-WebRequest "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip" -OutFile $zip
  Expand-Archive $zip -DestinationPath "$env:TEMP\ffmpeg" -Force
  New-Item -ItemType Directory -Force desktop\ffmpeg | Out-Null
  Get-ChildItem "$env:TEMP\ffmpeg" -Recurse -Include ffmpeg.exe,ffprobe.exe | Copy-Item -Destination desktop\ffmpeg
}

.\.venv-build\Scripts\pyinstaller desktop\clipper.spec --noconfirm --distpath dist --workpath build

$iscc = "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe"
if (-not (Test-Path $iscc)) { $iscc = "$env:ProgramFiles\Inno Setup 6\ISCC.exe" }
if (-not (Test-Path $iscc)) { throw "Inno Setup 6 not found. Install it from https://jrsoftware.org/isdl.php" }
& $iscc desktop\installer.iss

Write-Host ""
Write-Host "Done: dist\ZofaxClipping-Setup.exe"
