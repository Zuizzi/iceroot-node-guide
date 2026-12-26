"""Settings go from one device to another through an encrypted file. Run from tool/: python -m unittest discover tests"""
import base64
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import node_ops as ops  # noqa: E402
import node_sync as sync  # noqa: E402
import node_watch as watch  # noqa: E402

PW = "correct horse battery"
HOSTKEY = base64.b64encode(b"a server's key").decode()


class Device:
    """A PC or a phone: its own app folder and SSH key folder."""

    def __init__(self, test):
        self.dir = Path(tempfile.mkdtemp())
        self.env = {"APPDATA": str(self.dir)}
        with self:
            self.cfg = watch.migrate({"key": str(self.dir / "ssh" / "tool"), "nodes": [], "validator": {}})

    def __enter__(self):
        self.patch = mock.patch.dict(os.environ, self.env)
        self.patch.start()

    def __exit__(self, *_a):
        self.patch.stop()


class Sync(unittest.TestCase):
    def setUp(self):
        self.pc, self.phone = Device(self), Device(self)
        with self.pc:
            key = str(ops.ensure_key(self.pc.cfg["key"])[0])
            watch.upsert_node(self.pc.cfg, "192.0.2.1", 22, "node", key, role="relay", name="relay")
            watch.upsert_node(self.pc.cfg, "192.0.2.2", 2222, "node", key, role="forger", relay="relay", name="forger",
                              address="tice1abc", link="wireguard")
            ops.known_hosts_path().write_text(f"192.0.2.1 ssh-ed25519 {HOSTKEY}\n[192.0.2.2]:2222 ssh-ed25519 {HOSTKEY}\n"
                                              f"198.51.100.9 ssh-ed25519 {HOSTKEY}\n")
            self.pc.cfg["alerts"].update(enabled=True, interval=10, tray=True)
            self.pc.cfg["validator"] = {"address": "tice1abc", "node": "relay", "checks": {"synced": True}}

    def send(self, keys=True, pw=PW):
        with self.pc:
            return sync.pack(sync.collect(self.pc.cfg, "test", keys), pw)

    def get(self, blob, pw=PW):
        with self.phone:
            p = sync.read(blob, pw)
            self.asked = sync.preview(self.phone.cfg, p)
            return sync.apply(self.phone.cfg, p)

    def test_an_empty_device_gets_everything_it_needs_to_log_in(self):
        self.get(self.send())
        c = self.phone.cfg
        self.assertEqual([(n["name"], n["host"], n["port"], n["role"]) for n in c["nodes"]],
                         [("relay", "192.0.2.1", 22, "relay"), ("forger", "192.0.2.2", 2222, "forger")])
        self.assertEqual({n["key"] for n in c["nodes"]}, {c["key"]})
        self.assertEqual(Path(c["key"]).read_text(), Path(self.pc.cfg["key"]).read_text())
        with self.phone:
            self.assertEqual([r[0] for r in sync._known()], ["192.0.2.1", "[192.0.2.2]:2222"])    # not the third server
        self.assertEqual((c["alerts"]["interval"], c["validator"]["address"]), (10, "tice1abc"))
        self.assertFalse(c["alerts"]["enabled"])    # each device decides for itself

    def test_own_keys_and_trusted_servers_stay(self):
        with self.phone:
            own = ops.ensure_key(self.phone.cfg["key"])[0].read_text()
            mine = base64.b64encode(b"another key").decode()
            ops.known_hosts_path().write_text(f"192.0.2.1 ssh-ed25519 {mine}\n")
        said = self.get(self.send())
        c = self.phone.cfg
        self.assertEqual(Path(c["key"]).read_text(), own)
        self.assertEqual(Path(c["nodes"][0]["key"]).read_text(), Path(self.pc.cfg["key"]).read_text())
        with self.phone:
            self.assertIn(("192.0.2.1", "ssh-ed25519", mine), sync._known())
            self.assertEqual(len(sync._known()), 2)
        self.assertIn("192.0.2.1", said[-1])

    def test_twice_is_the_same_as_once(self):
        self.get(self.send())
        once = json.dumps(self.phone.cfg)
        self.get(self.send())
        self.assertEqual(json.dumps(self.phone.cfg), once)
        self.assertIn("Already here and updated: 2 nodes", self.asked)

    def test_names_that_differ_still_find_the_relay(self):
        with self.phone:
            watch.upsert_node(self.phone.cfg, "192.0.2.1", 22, "node", self.phone.cfg["key"], name="my relay")
            watch.upsert_node(self.phone.cfg, "203.0.113.5", 22, "node", self.phone.cfg["key"], name="forger")
        self.get(self.send())
        n = {x["host"]: x for x in self.phone.cfg["nodes"]}
        self.assertEqual((n["192.0.2.1"]["name"], n["192.0.2.2"]["name"]), ("my relay", "forger (2)"))
        self.assertEqual(n["192.0.2.2"]["relay"], "my relay")
        self.assertEqual(self.phone.cfg["validator"]["node"], "my relay")

    def test_tracked_validators_are_added_to_those_here(self):
        self.pc.cfg["validator"]["more"] = ["tice1one", "tice1two", "no address!", 5]
        self.phone.cfg["validator"] = {"more": ["tice1two", "tice1three"]}
        self.get(self.send())
        self.assertEqual(self.phone.cfg["validator"]["more"], ["tice1two", "tice1three", "tice1one"])

    def test_without_keys_none_is_in_the_file(self):
        with self.pc:
            p = sync.collect(self.pc.cfg, "test", False)
        self.assertNotIn("PRIVATE KEY", json.dumps(p))
        self.get(self.send(keys=False))
        self.assertFalse(Path(self.phone.cfg["key"]).exists())

    def test_nothing_can_be_read_without_the_password(self):
        blob = self.send()
        for word in (b"192.0.2", b"PRIVATE", b"tice1"):
            self.assertNotIn(word, blob)
        for bad in (blob.replace(b'"n": 65536', b'"n": 32768'), blob):
            with self.assertRaisesRegex(sync.SyncError, "Wrong password"):
                self.get(bad, PW if bad != blob else "another password")
        for junk in (b"", b"[]", b"\xff\x00", b'{"format": "x"}'):
            with self.assertRaisesRegex(sync.SyncError, "not a settings file"):
                self.get(junk)
        with self.assertRaisesRegex(sync.SyncError, "at least 10"):
            self.send(pw="short")

    def test_values_that_could_reach_a_command_are_refused(self):
        with self.pc:
            for field, value in (("host", "-oProxyCommand=x"), ("host", "a b"), ("user", "x;reboot"), ("port", 0)):
                p = sync.collect(self.pc.cfg, "test")
                p["nodes"][0][field] = value
                with self.assertRaisesRegex(sync.SyncError, "damaged"):
                    sync.read(sync.pack(p, PW), PW)


if __name__ == "__main__":
    unittest.main()
