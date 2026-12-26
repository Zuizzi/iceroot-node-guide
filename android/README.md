# IceRoot Node Tool for Android

> Unofficial community app by Zuizzi. Not affiliated with or endorsed by IceRoot.

The [Windows tool](../tool/README.md) on a phone (Android 8 or later): set up a relay or a forger on a fresh VPS, see their
state, your validators and your slot, follow the network in Slotwatch, restart and upgrade at a safe moment, read logs and reports, use an SSH terminal, open the validator page
and get alerts.

## Install

1. On the phone, open [IceRoot-Node-Tool.apk](https://github.com/Zuizzi/iceroot-node-guide/releases/latest/download/IceRoot-Node-Tool.apk).
2. Android asks to allow installs from your browser: allow it for this once.
3. Bring your nodes along: in the Windows tool press **Export / import**, move the file to the phone, and import it under
   **Settings**. Delete the file afterwards: together with its password it opens your servers.

New versions show up in the app under **Settings**. The app downloads them from the GitHub release and checks the SHA-256;
Android accepts an update only when it is signed with the same key.

## What is different from Windows

- **Alerts** need a permanent notification: Android stops apps in the background without one. A sleeping phone can run a
  check some minutes late. Phones that stop background apps anyway need **Settings > Battery settings**.
- A setup, an upgrade or a timed restart goes on with the screen off. If Android ends the app in the middle, an upgrade still
  finishes on the server, and a setup continues from its last step.
- SSH keys and settings are in the app's private storage and are left out of Android's backups. **Export settings** is the backup.
- Passwords of an unfinished setup are sealed with a key in the phone's key store. Other passwords are never stored.
- With alerts on in both apps, both check the nodes and both tell you.

## How it is built

| Part | What it does |
|---|---|
| `../tool/node_*.py` | The Windows tool's own node code: setup, upgrades, status, slots, validator, export and import. Copied in by the build, not kept twice |
| `app/src/main/python/core.py` | What the Windows tool's window does, for the phone: tasks, questions, the state for the screens |
| `app/src/main/python/node_ssh.py`, `Ssh.kt` | SSH with [JSch](https://github.com/mwiede/jsch) and Bouncy Castle in the place of paramiko |
| `app/src/main/assets/ui/` | The screens: plain HTML, CSS and JavaScript, all files in the app. Terminal: [xterm.js](https://xtermjs.org) (MIT, `xterm/LICENSE`); font: Saira (OFL, `../tool/fonts`) |
| `app/src/main/python/node_seats.py` | Your validators on the start screen: rank, seat margin, record |
| `../dashboard/` | The Slotwatch screen: the web dashboard itself, in a frame. Copied in by the build; `assets/ui/frame.css` leaves out what the app has already |
| `MainActivity.kt`, `NodeService.kt`, `App.kt` | Web view, file dialogs, background checks, notifications, key store |

Python runs in the app through [Chaquopy](https://chaquo.com/chaquopy/). The version is `VERSION` in `../tool/iceroot_node_tool.pyw`.

```
cd android
./gradlew :app:assembleDebug        # needs JDK 21, Python 3.12 and the Android SDK (platform 36)
```

## Tests

`.github/workflows/android.yml` runs all of them for every pull request.

| Test | What it covers |
|---|---|
| `SshTest.kt` | The SSH part against a real sshd: `SSH_TEST=$(test/sshd.sh /tmp/x 2297) ./gradlew :app:testDebugUnitTest` |
| `test/test_seats.py` | The figures of your validators: `python -m unittest discover -s test` |
| `test/ui.js` | Walks through the screens against stand-in servers (`test/standin.sh`), in a browser with `dev/serve.py` or in the app |
| `test/device.sh` | The app on an emulator: `ui.js`, Android's file dialogs, a file each way with the Windows code, alerts in the background, an update |

## Signing and releases

`release-tool.yml` builds the signed `IceRoot-Node-Tool.apk` with two repository secrets
([Settings > Secrets and variables > Actions](https://github.com/Zuizzi/iceroot-node-guide/settings/secrets/actions)).
Without them it stops and releases nothing.

| Secret | Value |
|---|---|
| `ANDROID_KEYSTORE_BASE64` | The keystore file as base64 |
| `ANDROID_KEYSTORE_PASSWORD` | Its password |

Keep the keystore safe and never commit it. Without it no update can be installed over the app: everyone would have to
uninstall first and lose the settings in it.

A signed build on your own computer: set `ANDROID_KEYSTORE` (path) and `ANDROID_KEYSTORE_PASSWORD`, then
`./gradlew :app:assembleRelease`.
