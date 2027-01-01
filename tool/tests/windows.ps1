# Uses the built app on a Windows desktop (windows.yml). It changes the user's own settings, so run it only on a throw-away PC.
$ErrorActionPreference = "Stop"
Set-Location "$PSScriptRoot\..\.."
New-Item -ItemType Directory -Force pictures | Out-Null
$dir = "$env:LOCALAPPDATA\Programs\IceRoot Node Tool"; $exe = "$dir\IceRoot Node Tool.exe"; $data = "$env:APPDATA\IceRootNodeTool"
$menu = "$env:APPDATA\Microsoft\Windows\Start Menu\Programs"; $startup = "$menu\Startup\IceRoot Node Tool.cmd"
$env:SLOTWATCH_DEBUG_PORT = "9222"
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
Add-Type 'using System; using System.Text; using System.Runtime.InteropServices; public class W {
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern IntPtr FindWindow(string c, string t);
  [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
  [DllImport("user32.dll")] public static extern bool PostMessage(IntPtr h, uint m, IntPtr w, IntPtr l);
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h); }'
function Until($what, $sec, $test) { $t = Get-Date; while (-not (& $test)) { if (((Get-Date) - $t).TotalSeconds -gt $sec) { Picture "failed"; throw "FAILED: $what" }; Start-Sleep -Milliseconds 300 }; "ok: $what" }
function Picture($name) { $b = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds; $i = New-Object System.Drawing.Bitmap $b.Width, $b.Height
  $g = [System.Drawing.Graphics]::FromImage($i); $g.CopyFromScreen($b.Location, [System.Drawing.Point]::Empty, $b.Size); $i.Save("$PWD\pictures\$name.png"); $g.Dispose() }
function Window($t = "Slotwatch") { $h = [W]::FindWindow([NullString]::Value, $t); ($h -ne [IntPtr]::Zero) -and [W]::IsWindowVisible($h) }
function Running { @(Get-Process "IceRoot Node Tool" -ErrorAction SilentlyContinue).Count }
# -Wait would also wait for the app that the installer starts
function Install($setup) { $p = Start-Process $setup "/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /CLOSEAPPLICATIONS" -PassThru; if (-not $p.WaitForExit(180000)) { Picture "failed"; throw "FAILED: $setup does not end" } }
function Page($part) { node tool/tests/windows.js $part; if ($LASTEXITCODE -ne 0) { Picture "failed-$part"; throw "FAILED: $part" } }

"== the last release, with settings of its own"
gh release download --pattern IceRoot-Node-Tool-Setup.exe --dir old
Install old\IceRoot-Node-Tool-Setup.exe
Get-Process "IceRoot Node Tool" -ErrorAction SilentlyContinue | Stop-Process -Force; Start-Sleep 2
Remove-Item "$data\config.json" -ErrorAction SilentlyContinue; New-Item -ItemType Directory -Force $data | Out-Null
'{"theme": "dark", "nodes": [{"name": "tnode@192.0.2.1", "host": "192.0.2.1", "port": 22, "user": "tnode", "role": "relay", "watch": true}]}' | Set-Content "$data\config.json" -Encoding ascii
Install dist\IceRoot-Node-Tool-Setup.exe      # as the app's own update does
Until "the update opens the app" 60 { Window }
if ((Test-Path "$menu\IceRoot Node Tool.lnk") -or -not (Test-Path "$menu\Slotwatch.lnk")) { throw "FAILED: the Start menu entry" }

"== the screens"
Page "first"
Picture "window"

"== the countdown window"
Page "countdown-on"
Until "the small window" 20 { Window "Your slot" }
Start-Sleep 3; Picture "countdown"
Page "countdown-off"
Until "it closes" 10 { -not (Window "Your slot") }

"== a file through Windows' own dialog"
Page "export"
Until "the save dialog" 20 { Window "Save As" }
$file = "$env:USERPROFILE\Downloads\test.iceroot"
[W]::SetForegroundWindow([W]::FindWindow([NullString]::Value, "Save As")) | Out-Null; Start-Sleep 1
[System.Windows.Forms.SendKeys]::SendWait("^a$file{ENTER}")
Until "the file is there" 20 { (Test-Path $file) -and (Get-Item $file).Length -gt 200 }
$env:SETTINGS_FILE = $file
Page "import"

"== start with Windows, the tray"
Page "alerts-on"
if (-not (Test-Path $startup)) { throw "FAILED: no start-up entry" }; Get-Content $startup
$h = [W]::FindWindow([NullString]::Value, "Slotwatch")
[W]::PostMessage($h, 0x0010, [IntPtr]::Zero, [IntPtr]::Zero) | Out-Null     # the window's X
Until "it goes to the tray" 15 { -not (Window) }
if ((Running) -lt 1) { throw "FAILED: it ended" }
Start-Sleep 2; Picture "tray"
Start-Process $exe
Until "a second start shows the window" 15 { Window }
Start-Sleep 2; if ((Running) -ne 1) { throw "FAILED: it runs twice" }
Page "alerts-off"
if (Test-Path $startup) { throw "FAILED: the start-up entry stays" }
[W]::PostMessage([W]::FindWindow([NullString]::Value, "Slotwatch"), 0x0010, [IntPtr]::Zero, [IntPtr]::Zero) | Out-Null
Until "it ends with its window" 20 { (Running) -eq 0 }

"== a start without a window"
$c = Get-Content "$data\config.json" -Raw | ConvertFrom-Json
if (-not $c.window.w) { throw "FAILED: the size of the window is not kept" }
Start-Process $exe "--tray"; Start-Sleep 8
if ((Window) -or (Running) -ne 1) { Picture "failed"; throw "FAILED: --tray" }
Start-Process $exe; Until "it opens" 15 { Window }
Page "again"
Stop-Process -Name "IceRoot Node Tool" -Force
"all passed"
