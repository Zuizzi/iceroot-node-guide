"""What the forger's log says about signing. Runs the real status script on Linux with a stand-in journalctl."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import node_forger as forger  # noqa: E402
import node_watch as watch  # noqa: E402


def line(level, text):
    return f"[2026-12-23 09:43:26.475] \x1b[37m{level}\x1b[39m: \x1b[36m{text}\x1b[39m"


LINK = line("WARNING", "The relay at 192.0.2.1:17668 could not be linked: Connection refused (os error 111) \u203c")
BLOCK = line("INFO", "Validator example forged a new block abc at height 124,909")
UNSIGNED = line("WARNING", "Validator will not sign: the validator has no signing record")
KEY = line("WARNING", "The relay at 192.0.2.1:17668 refused the link of validator x: validator_key_mismatch \u203c")


@unittest.skipUnless(sys.platform.startswith("linux"), "the script runs on the server")
class Refusal(unittest.TestCase):
    def status(self, *lines):
        with tempfile.TemporaryDirectory() as home:
            (Path(home) / "log").write_text("\n".join(lines) + "\n", "utf-8")
            for name, body in (("journalctl", 'cat "$HOME/log"'), ("systemctl", "echo active"), ("heartwood", ":")):
                f = Path(home) / name
                f.write_text("#!/bin/sh\n" + body + "\n")
                f.chmod(0o755)
            out = subprocess.run(["bash", "-c", forger.FORGER_STATUS], capture_output=True, text=True, timeout=30,
                                 env={**os.environ, "HOME": home, "PATH": home + os.pathsep + os.environ["PATH"]}).stdout
        return forger.parse_forger_status(out)

    def test_a_relay_that_was_away_is_no_refusal(self):
        d = self.status(LINK)
        self.assertEqual(d["refuse"], "")
        self.assertEqual(d["active"], "active")

    def test_a_block_after_a_refusal_clears_it(self):
        self.assertEqual(self.status(UNSIGNED, BLOCK)["refuse"], "")

    def test_a_refusal_after_the_last_block_counts(self):
        d = self.status(BLOCK, UNSIGNED, LINK)
        self.assertIn("will not sign", d["refuse"])
        self.assertIn("refuse", watch.forger_problems({**d, "records": 1}, {}, {}))

    def test_a_refused_key_counts(self):
        self.assertIn("validator_key_mismatch", self.status(KEY)["refuse"])

    def test_a_link_after_a_refused_key_clears_it(self):
        linked = line("INFO", "The forger is linked to the relay at 192.0.2.1:17668")
        self.assertEqual(self.status(KEY, linked)["refuse"], "")
        self.assertIn("will not sign", self.status(UNSIGNED, linked)["refuse"])

    def test_lines_come_without_colour_codes(self):
        d = self.status(UNSIGNED)
        self.assertNotIn("\x1b", d["refuse"] + d["lastlog"])
        self.assertNotIn("[37m", d["refuse"] + d["lastlog"])


if __name__ == "__main__":
    unittest.main()
