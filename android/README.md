# Slotwatch for Android

> Unofficial community app by Zuizzi. Not affiliated with or endorsed by IceRoot.

[Slotwatch for Windows](../tool/README.md) on a phone (Android 8 or later): set up a relay or a forger on a fresh VPS, see their
state, your validators and your slot, follow the network live, restart and upgrade at a safe moment, read logs and reports, use an SSH terminal, open the validator page
and get alerts.

## Install

1. On the phone, open [IceRoot-Node-Tool.apk](https://github.com/Zuizzi/slotwatch/releases/latest/download/IceRoot-Node-Tool.apk).
2. Android asks to allow installs from your browser: allow it for this once.
3. Bring your nodes along: on the PC press **Settings > Export settings**, move the file to the phone, and import it under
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
| `../tool/core.py`, `../tool/node_*.py` | What both apps do: tasks, questions, setup, upgrades, status, slots, validator, export and import. Copied in by the build, not kept twice |
| `app/src/main/python/node_ssh.py`, `Ssh.kt` | SSH with [JSch](https://github.com/mwiede/jsch) and Bouncy Castle in the place of paramiko |
| `../tool/ui/` | The screens of both apps: plain HTML, CSS and JavaScript, all files in the app. Terminal: [xterm.js](https://xtermjs.org) (MIT, `xterm/LICENSE`); font: Saira (OFL, `../tool/ui/fonts`) |
| `../dashboard/` | The Live screen: the web dashboard itself, in a frame. Copied in by the build; `ui/frame.css` leaves out what the app has already |
| `MainActivity.kt`, `NodeService.kt`, `App.kt` | Web view, file dialogs, background checks, notifications, key store |

Python runs in the app through [Chaquopy](https://chaquo.com/chaquopy/). The version is `VERSION` in `../tool/iceroot_node_tool.pyw`.

```
cd android
./gradlew :app:assembleGithubDebug        # needs JDK 21, Python 3.12 and the Android SDK (platform 36)
```

Before the first build, put `payout-signer` into `../tool/` ([how](../signer/README.md)): the app copies it to the relay for the voter rewards.

## Tests

`.github/workflows/android.yml` runs all of them for every pull request.

| Test | What it covers |
|---|---|
| `SshTest.kt` | The SSH part against a real sshd: `SSH_TEST=$(test/sshd.sh /tmp/x 2297) ./gradlew :app:testGithubDebugUnitTest` |
| `test/ui.js` | Walks through the screens against stand-in servers (`test/standin.sh`), in a browser with `dev/serve.py` or in the app |
| `test/device.sh` | The app on an emulator: `ui.js`, Android's file dialogs, a file each way with the Windows code, alerts in the background, an update |

## Signing and releases

`release-tool.yml` builds the signed `IceRoot-Node-Tool.apk` with two repository secrets
([Settings > Secrets and variables > Actions](https://github.com/Zuizzi/slotwatch/settings/secrets/actions)).
Without them it stops and releases nothing.

| Secret | Value |
|---|---|
| `ANDROID_KEYSTORE_BASE64` | The keystore file as base64 |
| `ANDROID_KEYSTORE_PASSWORD` | Its password |

Keep the keystore safe and never commit it. Without it no update can be installed over the app: everyone would have to
uninstall first and lose the settings in it.

A signed build on your own computer: set `ANDROID_KEYSTORE` (path) and `ANDROID_KEYSTORE_PASSWORD`, then
`./gradlew :app:assembleGithubRelease`.

## Google Play

The app is built in two versions from the same code, with the same application ID and key:

| Version | Updates | Made by |
|---|---|---|
| `github` | By the app itself, from the GitHub release | `:app:assembleGithubRelease` (APK) |
| `play` | By Google Play. It has no permission to install apps and does not look for updates | `:app:bundlePlayRelease` (bundle) |

`release-tool.yml` builds both. The bundle is not in the release: download **google-play** from the workflow run's artifacts and
upload it in the [Play Console](https://play.google.com/console). The Play Console must sign with the key of this keystore
(Play App Signing, "export and upload a key"), or neither version can be installed over the other.

Google Play takes each version code only once, even for a file that was uploaded and discarded. To upload the same version again, build it
with `-Prebuild=1` (up to 9). The code is the version without dots and a build digit: 2.7.1 is 207010, with `-Prebuild=1` 207011.
