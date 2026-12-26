"""A relay that has just started is not a relay with a fault. Run from tool/: python -m unittest discover tests"""
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import node_ops as ops  # noqa: E402
import node_watch as watch  # noqa: E402


def status(up, restarts="0", active="active", api=""):
    return ops.parse_status(f"active={active}\nrestarts={restarts}\nup_s={up}\napi={api}\n")


class Starting(unittest.TestCase):
    def test_a_fresh_start_is_no_problem(self):
        d = status(5)
        self.assertTrue(d["starting"])
        self.assertEqual(watch.problems(d, {}, {}), {})

    def test_no_answer_for_long_is_a_problem(self):
        self.assertIn("api", watch.problems(status(ops.START_S), {}, {}))

    def test_a_crash_loop_is_a_problem(self):
        self.assertIn("api", watch.problems(status(5, restarts="7"), {}, {}))

    def test_an_older_answer_without_the_time_is_a_problem(self):
        self.assertIn("api", watch.problems(status(""), {}, {}))

    def test_a_stopped_relay_is_a_problem(self):
        self.assertIn("down", watch.problems(status(5, active="failed"), {}, {}))

    def test_an_answer_ends_the_start(self):
        self.assertFalse(status(5, api='{"sync_status": {"synced": false}}')["starting"])

    @unittest.skipUnless(sys.platform.startswith("linux"), "the script runs on the server")
    def test_the_script_reads_the_time_since_the_start(self):
        now = float(Path("/proc/uptime").read_text().split()[0])
        age = min(40, now / 2)      # a fresh test machine can be younger than 40 seconds
        fake = f"systemctl() {{ case \"$*\" in *Monotonic*) echo {int((now - age) * 1e6)};; *is-active*) echo active;; esac; }}\n"
        out = subprocess.run(["bash", "-c", "UNIT=x\n" + fake + ops.STATUS], capture_output=True, text=True, timeout=30).stdout
        self.assertAlmostEqual(int(ops.parse_status(out)["up_s"]), age, delta=6)


if __name__ == "__main__":
    unittest.main()
