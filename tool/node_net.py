"""IceRoot Node Tool - the networks: what differs between the testnet and mainnet (no GUI code, no other imports).

Mainnet is built in but closed: MAINNET has the documented values only, and nothing can be added, set up, asked or sent
there. To open it: fill in what is None from IceRoot's own publications, set open=True, and give the scripts that still name
the testnet (node_ops, node_setup, node_forger, node_validator, node_payout, the signer and dashboard/) the node's network.
"""
from dataclasses import dataclass, fields


@dataclass(frozen=True)
class Net:
    key: str
    label: str
    open: bool                  # may the apps use it?
    chain_id: int
    prefix: str                 # of account addresses, without the "1"
    unit: str                   # what an amount is called in the apps; the API says ROOT on both
    p2p: int
    api: int
    indexer: int
    genesis: str | None
    public_relay: str | None    # public API addresses
    public_indexer: str | None
    reward_start: int | None    # blocks before this height paid nothing
    seeds: bool                 # node_setup.SEEDS and the built-in files of a release are for this network


TESTNET = Net("testnet", "Testnet", True, 17668, "tice", "tROOT", 17668, 17669, 17670,
              "355df584875be7a1f2d5c581afc3e6cb161e70fc9ea114922336139c16a9f454",
              "https://api-testnet.iceroot.com/api", "https://api-testnet.iceroot.com/indexer/api", 32437, True)
# Documented on docs.iceroot.com (validator hardening, ports). Genesis, public API and first paid block are not published yet.
MAINNET = Net("mainnet", "Mainnet", False, 7668, "ice", "ROOT", 7668, 7669, 7670, None, None, None, None, False)
UNIT = TESTNET.unit         # for texts; take the node's own network once mainnet opens
NETS = {n.key: n for n in (TESTNET, MAINNET)}


class Closed(ValueError):
    """Something was asked for a network that the apps do not serve yet."""


def of(node):
    """The network of a saved node. Nodes from before the networks existed are on the testnet."""
    return NETS.get((node or {}).get("network") or TESTNET.key, MAINNET)


def need(key):
    """The network with this key, when it is open. Everything that adds a node or connects to one asks here."""
    net = NETS.get(key or TESTNET.key)
    if not net or not net.open or missing(net):
        raise Closed(f"{net.label if net else 'This network'} is not open in this version. Nothing was done.")
    return net


def missing(net):
    """Names of the values that are still unknown."""
    return [f.name for f in fields(net) if getattr(net, f.name) is None]


def choices():
    """[key, label, can it be chosen] for the apps' lists."""
    return [[n.key, n.label if n.open else f"{n.label} (not open yet)", n.open and not missing(n)] for n in NETS.values()]
