# Builds the app, the speech helper and the installer.   powershell -File packaging\build.ps1
# Output: dist\ClientAssistant\ (the program) and two installers in packaging\output\ :
#   ClientAssistant-Full-Setup-<ver>.exe  everything inside, nothing to download (about 1.5 GB)
#   ClientAssistant-Setup-<ver>.exe       small; downloads its models on first start
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

uv sync --frozen
uv sync --frozen --project piper-helper --group build
uv run pytest -q -m "not slow"
if ($LASTEXITCODE -ne 0) { throw "tests failed; not building" }

uv run python packaging\make_icon.py   # the app and installer icon, drawn by assistant.ui.icon
if ($LASTEXITCODE -ne 0) { throw "icon generation failed" }

Remove-Item -Recurse -Force dist, build -ErrorAction SilentlyContinue
uv run pyinstaller --noconfirm --distpath dist --workpath build packaging\assistant.spec
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }
uv run --project piper-helper --group build pyinstaller --noconfirm --distpath dist --workpath build\helper packaging\piper-helper.spec
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }

$app = "dist\ClientAssistant"
Copy-Item -Recurse dist\piper-helper "$app\piper-helper"
New-Item -ItemType Directory -Force "$app\config", "$app\docs", "$app\licences" | Out-Null
foreach ($f in "default.yaml", "allowlist.yaml", "profile.example.yaml", "messages.en-GB.yaml", "models.manifest.json") {
    Copy-Item "config\$f" "$app\config\$f"
}
Copy-Item docs\CONSENT.md, docs\DEPENDENCIES.md "$app\docs\"
Copy-Item packaging\CREDITS.txt, packaging\GPL-3.0.txt "$app\licences\"
# GPL-3.0 helper: ship its source alongside it (section 4 of the GPL).
New-Item -ItemType Directory -Force "$app\piper-helper\source" | Out-Null
Copy-Item piper-helper\piper_helper.py, piper-helper\pyproject.toml, piper-helper\uv.lock, piper-helper\README.md "$app\piper-helper\source\"

# ---- Code signing (placeholder: see README "Signing") -------------------------------------
# Do NOT sign a release with a test certificate. When the owner has the certificate:
#   signtool sign /fd SHA256 /tr http://timestamp.digicert.com /td SHA256 /a "$app\ClientAssistant.exe"
#   signtool sign ... "$app\piper-helper\piper-helper.exe"
# and set SignTool in installer.iss so the setup and uninstaller are signed too.

$iscc = @("$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe", "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) { throw "Inno Setup 6 is not installed (winget install JRSoftware.InnoSetup)" }
& $iscc packaging\installer.iss
if ($LASTEXITCODE -ne 0) { throw "Inno Setup failed" }

# D71: the full installer. Every file is checked against the manifest first (missing ones are fetched).
uv run python scripts\fetch_models.py
if ($LASTEXITCODE -ne 0) { throw "model files are missing or damaged" }
& $iscc /DFull packaging\installer.iss
if ($LASTEXITCODE -ne 0) { throw "Inno Setup failed (full installer)" }
