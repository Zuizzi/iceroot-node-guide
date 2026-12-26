"""Makes a settings file with the Windows tool's own code: python test/seed.py PRIVATE_KEY OUT, or --check FILE."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tool"))
import node_sync as sync  # noqa: E402

PASSWORD = "a long password"
if sys.argv[1] == "--check":        # a file from the Android app opens here
    p = sync.read(Path(sys.argv[2]).read_bytes(), PASSWORD)
    print(p["by"], len(p["nodes"]), "nodes", len(p["keys"]), "keys", len(p["known_hosts"]), "server keys")
    sys.exit(0 if p["keys"] and len(p["nodes"]) == 2 and p["known_hosts"] else 1)
Path(sys.argv[2]).write_bytes(sync.pack(sync.collect({"key": sys.argv[1], "nodes": []}, "test/seed.py"), PASSWORD))
