#!/bin/bash
# Runs the debug app on a connected emulator (android-34 google_apis, for adb root) against test/standin.sh.
# Usage: [VIDEO=FILE.mp4] test/device.sh APK USER KEY [PICTURES]. Needs node with playwright, and python with paramiko.
set -Eeuo pipefail      # so no grep -q behind adb: it ends early and adb fails
APK=$1; ACCOUNT=$2; KEY=$3; PICS=${4:-}
cd "$(dirname "$0")/.."
PKG=io.github.zuizzi.nodetool; T=$(mktemp -d)
try() { for _ in $(seq "$1"); do "${@:2}" >/dev/null 2>&1 && return 0; sleep 1; done; echo "FAILED: ${*:2}"; "${@:2}" || true; adb shell dumpsys alarm | grep -B1 -A3 "Alarm{.*$PKG" | head -20; notes || true; return 1; }
notes() { adb shell dumpsys notification --noredact | grep -E "pkg=$PKG|android.title=|android.text=" | grep -A2 "pkg=$PKG"; }
says() { notes | grep "$1" >/dev/null; }
service() { adb shell dumpsys activity services $PKG | grep "isForeground=true" >/dev/null; }
alarm() { adb shell dumpsys alarm | grep -A6 "$PKG" | grep "walarm\*:check"; }
no_service() { ! service; }
shows() { adb shell uiautomator dump /sdcard/ui.xml >/dev/null && adb shell cat /sdcard/ui.xml | tr '>' '\n' | grep -iE "$1" | grep bounds >/dev/null; }
tap() { local b; try 20 shows "$1"; b=$(adb shell cat /sdcard/ui.xml | tr '>' '\n' | grep -iE "$1" | tail -1 | grep -oE 'bounds="[^"]*"' | grep -oE '[0-9]+' | tr '\n' ' ')
  read -r x1 y1 x2 y2 <<< "$b"; adb shell input tap $(((x1 + x2) / 2)) $(((y1 + y2) / 2)); }
page() { node -e '
const { _android } = require("playwright");
(async () => { const [d] = await _android.devices(); const p = await (await d.webView({ pkg: "'$PKG'" })).page();
  console.log(JSON.stringify(await p.evaluate(process.argv[1]))); await d.close(); })().catch(e => { console.error(e); process.exit(1); });' "$1"; }

trap 'echo "FAILED at line $LINENO"; adb shell pidof $PKG || echo "the app is not running"; adb shell dumpsys activity exit-info $PKG | grep -E "timestamp|reason|description" | head -9; adb logcat -d -b events | grep $PKG | grep -E "am_(kill|proc_died|anr|crash|low)" | tail; adb logcat -d | grep -E "lowmemorykiller|ANR in|WebViewUpdate|ForegroundService" | tail -8 | cut -c1-220; adb logcat -d -b crash | cut -c1-200 | head -60; adb logcat -d | grep -iE " nodetool|python|chromium" | cut -c1-200 | tail -30' ERR

adb root >/dev/null; adb wait-for-device
# A new emulator's Play services restart themselves now and then, and Android ends every app that uses their fonts with them
adb shell pm disable-user com.google.android.gms >/dev/null || true
adb uninstall $PKG >/dev/null 2>&1 || true
adb install "$APK"
adb shell pm grant $PKG android.permission.POST_NOTIFICATIONS
echo "== the first start"
adb shell am start -W -n $PKG/.MainActivity
python3 test/seed.py "$KEY" "$T/seed"
adb push "$T/seed" /data/local/tmp/seed >/dev/null; adb shell chmod 644 /data/local/tmp/seed
adb shell run-as $PKG cp /data/local/tmp/seed files/seed
echo "== the screens"
node test/ui.js device 10.0.2.2 "$ACCOUNT" "/data/data/$PKG/files/seed" $PICS
try 20 no_service

echo "== a file through Android's own dialogs, and into the desktop code"
adb shell am force-stop $PKG; adb shell am start -W -n $PKG/.MainActivity >/dev/null     # ui.js took the dialogs away
try 20 eval "page 'document.querySelectorAll(\"#h-body [data-open]\").length' | grep -x 2 >/dev/null"
page 'ask("export", { keys: true, password: "a long password", again: "a long password" }).then(r => { handle(r); return 1; })'
tap 'text="save"'
try 20 adb shell 'test -s /sdcard/Download/iceroot-settings-*'      # Android creates it empty, then the app writes
f=$(adb shell ls /sdcard/Download/ | grep iceroot | tail -1 | tr -d '\r'); [ -n "$f" ]
adb pull "/sdcard/Download/$f" "$T/out" >/dev/null; python3 test/seed.py --check "$T/out"
page 'Native.pick("settings")'
tap "text=\"$f\""
try 20 eval "page 'document.querySelector(\"dialog[open] h2\")?.textContent' | grep -i import >/dev/null"

echo "== alerts with the app in the background"
# VIDEO=FILE.mp4 films this part: Google Play wants to see why the app runs in the background
film() { [ -z "${VIDEO:-}" ] || "$@"; }
if [ -n "${VIDEO:-}" ]; then adb shell screenrecord --time-limit 90 --bit-rate 4000000 /sdcard/film.mp4 & FILM=$!; sleep 2; fi
page 'document.querySelector("nav [data-go=settings]").click()'; film sleep 2
page 'document.querySelector("#settings [data-go=alerts]").click()'; film sleep 3
page 'document.querySelector("#alerts [data-a=enabled]").click()'
try 20 service; try 20 says "Watching 2 nodes"
try 10 alarm
film sleep 3
adb shell input keyevent KEYCODE_HOME; sleep 2
film adb shell cmd statusbar expand-notifications; film sleep 4
sudo -u "$ACCOUNT" touch "/home/$ACCOUNT/.standin/forger-off"
for _ in 1 2 3; do adb shell am broadcast -n $PKG/.Wake -a check >/dev/null; sleep 6; done
notes; try 20 says "Forger stopped"
if [ -n "${VIDEO:-}" ]; then
  sleep 5; adb shell cmd statusbar collapse; sleep 1
  adb shell pkill -INT screenrecord || true; wait "$FILM" || true; sleep 1
  adb pull /sdcard/film.mp4 "$VIDEO" >/dev/null
fi
sudo -u "$ACCOUNT" rm "/home/$ACCOUNT/.standin/forger-off"

echo "== an update of the app: the checks go on by themselves"
adb install -r "$APK"; try 40 service; try 40 says "Watching 2 nodes"
try 10 alarm
adb shell am start -W -n $PKG/.MainActivity >/dev/null; sleep 3
page 'ask("alerts", { enabled: false })'; try 20 no_service
if adb logcat -d | grep -A15 "FATAL EXCEPTION" | grep -A15 $PKG; then exit 1; fi
echo "all passed"
