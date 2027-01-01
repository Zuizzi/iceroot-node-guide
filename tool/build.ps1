# Builds the Windows program into dist\IceRoot Node Tool and tests the package itself. Used by release-tool.yml and windows.yml.
# Needs Python with tool\requirements.txt and pyinstaller, and tool\payout-signer (signer/README.md).
$ErrorActionPreference = "Stop"
Set-Location "$PSScriptRoot\.."
$v = [regex]::Match((Get-Content tool\iceroot_node_tool.pyw -Raw), '(?m)^VERSION = "(.*)"').Groups[1].Value
$n = ($v.Split(".") + "0") -join ", "
@"
VSVersionInfo(ffi=FixedFileInfo(filevers=($n), prodvers=($n)), kids=[
  StringFileInfo([StringTable("040904B0", [StringStruct("FileDescription", "Slotwatch"), StringStruct("ProductName", "Slotwatch"),
    StringStruct("CompanyName", "Zuizzi (unofficial community app)"), StringStruct("FileVersion", "$v"), StringStruct("ProductVersion", "$v")])]),
  VarFileInfo([VarStruct("Translation", [1033, 1200])])])
"@ | Set-Content build-version.txt -Encoding utf8
Copy-Item tool\node_payout.py tool\payout-engine     # its source runs on the relay; the program itself has only bytecode
$data = "tool/heartwood-health.sh;.", "tool/icon.ico;.", "tool/CHANGELOG.md;.", "tool/payout-signer;.", "tool/payout-engine;.", "tool/ui;ui",
        "dashboard/index.html;slotwatch", "dashboard/app.js;slotwatch", "dashboard/more.js;slotwatch", "dashboard/style.css;slotwatch" | ForEach-Object { "--add-data", $_ }
# The program keeps its old file name, so that pinned and start-up entries of older versions still find it
python -m PyInstaller --noconfirm --clean --windowed --name "IceRoot Node Tool" --icon tool/icon.ico --version-file build-version.txt @data `
  --collect-submodules pystray --distpath dist --workpath build tool/iceroot_node_tool.pyw
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }
$was = $env:APPDATA
$env:APPDATA = "$env:TEMP\selftest"
New-Item -ItemType Directory -Force $env:APPDATA | Out-Null
$p = Start-Process -FilePath "dist\IceRoot Node Tool\IceRoot Node Tool.exe" -ArgumentList "--selftest" -Wait -PassThru
Get-Content "$env:APPDATA\IceRootNodeTool\selftest.txt"
$env:APPDATA = $was
if ($p.ExitCode -ne 0) { throw "self-test failed" }
$iscc = "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe"
if (-not (Test-Path $iscc)) { choco install innosetup -y --no-progress }
if (-not (Test-Path $iscc)) { $iscc = (Get-Command iscc.exe).Source }
& $iscc "/DAppVer=$v" tool\installer.iss
if ($LASTEXITCODE -ne 0) { throw "ISCC failed" }
Compress-Archive -Path "dist\IceRoot Node Tool" -DestinationPath dist\IceRoot-Node-Tool-Portable.zip -Force
