$ErrorActionPreference = "Stop"

Set-Location -LiteralPath $PSScriptRoot

python -m pip install -U pip
python -m pip install -e .
python -m pip install pyinstaller

pyinstaller --noconfirm --clean --onefile --name "mo2-path-wizard" --paths ".\\src" ".\\src\\mo2_path_wizard\\__main__.py"
$icon = Join-Path ([IO.Path]::GetTempPath()) "mo2-path-wizard.ico"
python -c "import sys; from pathlib import Path; from mo2_path_wizard.look import write_app_icon; write_app_icon(Path(sys.argv[1]))" $icon
if ($LASTEXITCODE -ne 0) { throw "icon failed" }
pyinstaller --noconfirm --clean --onefile --windowed --icon $icon --name "mo2-path-wizard-gui" --paths ".\\src" ".\\src\\mo2_path_wizard\\gui.py"

Write-Host "Build complete. See .\\dist\\"
