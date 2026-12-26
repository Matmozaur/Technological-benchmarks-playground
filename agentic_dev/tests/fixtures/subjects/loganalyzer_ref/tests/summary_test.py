import subprocess
import unittest
from pathlib import Path

RUN = Path(__file__).resolve().parents[1] / "scripts" / "run.sh"


class SummaryTest(unittest.TestCase):
    def test_percentiles(self):
        log = "".join(f"2026-03-14T09:00:00Z 10.0.0.1 GET /a 200 1 {d}\n" for d in (5, 1, 9, 3))
        out = subprocess.run(["bash", str(RUN), "summary"], input=log.encode(), capture_output=True).stdout.decode()
        self.assertIn("p50_ms: 3\n", out)
        self.assertIn("p90_ms: 9\n", out)


if __name__ == "__main__":
    unittest.main()
