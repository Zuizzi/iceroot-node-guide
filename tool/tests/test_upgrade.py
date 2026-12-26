"""The upgrade on the server: real scripts, with stand-ins for heartwood and systemctl."""
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import node_ops as ops  # noqa: E402
import node_watch as watch  # noqa: E402

HEARTWOOD = """#!/bin/sh
echo "heartwood $*" >> "$HOME/calls"
case "$*" in *"--yes"*) echo "stopped relay"; sleep "${SLOW:-0}"; echo "started relay";; esac
"""
SYSTEMCTL = """#!/bin/sh
case "$*" in *" cat "*relay*) echo "ExecStart=/x/heartwood relay run --passphrase-file=%h/node.pass";;
  *is-active*forger*) exit 3;; esac
"""


class LocalNode:
    """Runs a script as Node.run does; the first `drops` connections break after half a second."""

    def __init__(self, home, drops=0, slow=0):
        self.drops, self.closed = drops, 0
        self.env = {**os.environ, "HOME": str(home), "SLOW": str(slow), "PATH": f"{home}/bin:" + os.environ["PATH"]}

    def close(self):
        self.closed += 1

    def run(self, script, on_line=None):
        p = subprocess.Popen(["bash", "-s"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             env=self.env, text=True)
        drop, self.drops = self.drops > 0, self.drops - 1
        if drop:
            threading.Timer(0.5, p.kill).start()
        p.stdin.write(ops.PRE.replace("$HOME/.local/bin", self.env["HOME"] + "/bin") + "\n" + script + "\n")
        p.stdin.close()
        out = []
        for s in p.stdout:
            out.append(s.rstrip("\n"))
            if on_line:
                on_line(out[-1])
            if drop and p.poll() is not None:
                break
        p.stdout.close()
        rc = p.wait()
        return (-1 if drop else rc), "\n".join(out)


@unittest.skipUnless(sys.platform.startswith("linux"), "the scripts run on the server")
class Upgrade(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.home = Path(t.name)
        (self.home / "bin").mkdir()
        for name, body in (("heartwood", HEARTWOOD), ("systemctl", SYSTEMCTL)):
            (self.home / "bin" / name).write_text(body)
            (self.home / "bin" / name).chmod(0o755)
        (self.home / "node.pass").write_text("x\n")

    def upgrade(self, **kw):
        lines = []
        rc = ops.run_detached(LocalNode(self.home, **kw), ops.upgrade_script("v0.2.1-testnet.1", False),
                              lines.append, pause=0.1)
        calls = self.home / "calls"
        return rc, lines, calls.read_text() if calls.exists() else ""

    def test_restarts_the_relay_only(self):
        rc, lines, calls = self.upgrade()
        self.assertEqual(rc, 0, lines)
        self.assertIn("--to v0.2.1-testnet.1 --yes --restart-relay --sync-timeout 30m", calls)
        self.assertNotIn("--restart ", calls)

    def test_the_indexer_note_is_for_releases_before_0_2_1(self):
        db = self.home / ".local/share/x/testnet/indexer/index.sqlite"
        db.parent.mkdir(parents=True)
        db.write_text("")
        for old, shown in (("v0.2.0-testnet.1", True), ("v0.2.1-testnet.1", False), ("v0.2.2-testnet.1", False)):
            hw = self.home / "bin/heartwood"
            hw.unlink()     # the last run may still be ending, and a running file can not be written to
            hw.write_text(
                HEARTWOOD.replace("\n", f'\n[ "$1" = version ] && {{ echo "release: {old}"; exit; }}\n', 1))
            hw.chmod(0o755)
            rc, lines, _ = self.upgrade()
            self.assertEqual(rc, 0, lines)
            self.assertEqual(any("indexer" in s for s in lines), shown, old)

    def test_goes_on_when_the_connection_drops(self):
        rc, lines, calls = self.upgrade(drops=2, slow=2)
        self.assertEqual(rc, 0, lines)
        self.assertEqual(calls.count("--yes"), 1)
        self.assertEqual(lines.count("stopped relay"), 1)
        self.assertEqual(lines.count("started relay"), 1)
        self.assertTrue(any("Connection lost" in s for s in lines))

    def test_a_missing_passphrase_file_stops_it_first(self):
        (self.home / "node.pass").unlink()
        rc, lines, calls = self.upgrade()
        self.assertEqual(rc, 5, lines)
        self.assertEqual(calls, "")

    def test_a_failed_update_is_reported_and_the_network_files_come_back(self):
        crypto = self.home / ".config/heartwood/testnet/crypto"
        crypto.mkdir(parents=True)
        (crypto / "network.json").write_text("{}")
        hw = self.home / "bin/heartwood"
        hw.write_text(HEARTWOOD.replace('echo "started relay"', "exit 1"))
        self.assertEqual(self.upgrade()[0], 1)
        self.assertTrue((crypto / "network.json").exists())

    def test_a_second_upgrade_waits_for_the_first(self):
        first = threading.Thread(target=self.upgrade, kwargs={"slow": 2})
        first.start()
        time.sleep(1)
        self.assertEqual(self.upgrade()[0], 97)
        first.join()


class Activation(unittest.TestCase):
    API = ('{"sync_status":{"synced":%s,"stage":"%s","current_index":9},"genesis_block_identifier":{"hash":"'
           + ops.GENESIS + '"},"metadata":{"chain_id":%d,"unknown_activation":{"height":200000,"seats":%d,"of":53,'
           '"upgrade_required":%s}}}')

    def problems(self, *a):
        return watch.problems(ops.parse_status("active=active\napi=" + self.API % a), {"unsynced": 9}, {})

    def test_an_announced_upgrade_alerts_early(self):
        p = self.problems("true", "idle", ops.CHAIN_ID, 4, "false")
        self.assertEqual(list(p), ["upgrade"])
        self.assertIn("200000", p["upgrade"])

    def test_a_held_relay_names_the_upgrade_not_the_sync(self):
        p = self.problems("false", "upgrade_required", ops.CHAIN_ID, 40, "true")
        self.assertEqual(list(p), ["upgrade"])
        self.assertIn("stops there", p["upgrade"])


if __name__ == "__main__":
    unittest.main()
