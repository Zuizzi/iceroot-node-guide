"""Mainnet is built in but closed."""
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import node_net as net  # noqa: E402
import node_ops as ops  # noqa: E402
import node_sync as sync  # noqa: E402
import node_watch as watch  # noqa: E402


class Nets(unittest.TestCase):
    def test_old_nodes_are_on_the_testnet(self):
        self.assertIs(net.of({"host": "a"}), net.TESTNET)
        self.assertIs(net.need(None), net.TESTNET)
        self.assertEqual((ops.CHAIN_ID, ops.GENESIS), (net.TESTNET.chain_id, net.TESTNET.genesis))

    def test_mainnet_is_closed(self):
        self.assertEqual(net.choices(), [["testnet", "Testnet", True], ["mainnet", "Mainnet (not open yet)", False]])
        cfg = {"nodes": []}
        for key in ("mainnet", "other"):
            with self.assertRaises(net.Closed):
                watch.upsert_node(cfg, "h", 22, "u", "k", network=key)
        self.assertEqual(cfg["nodes"], [])

    def test_open_alone_is_not_enough(self):
        """Without the genesis and the API addresses it stays closed."""
        with mock.patch.dict(net.NETS, mainnet=replace(net.MAINNET, open=True)):
            self.assertRaises(net.Closed, net.need, "mainnet")

    def test_import_refuses_other_networks(self):
        p = {"nodes": [{"host": "h", "port": 22, "user": "u", "network": "mainnet"}], "keys": {}}
        with self.assertRaisesRegex(sync.SyncError, "not open"):
            sync._clean(p)


if __name__ == "__main__":
    unittest.main()
