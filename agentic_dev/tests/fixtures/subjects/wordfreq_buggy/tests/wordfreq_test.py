"""Delivered tests of the reference wordfreq (fixture)."""
import io
import os
import subprocess
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

import wordfreq  # noqa: E402


def run(args, stdin=b""):
    return subprocess.run(["bash", os.path.join(ROOT, "scripts", "run.sh"), *args],
                          input=stdin, capture_output=True)


class WordfreqTest(unittest.TestCase):
    def test_count_stream_chunk_boundary(self):
        old = wordfreq.CHUNK
        wordfreq.CHUNK = 3
        try:
            counts = wordfreq.count_stream(io.BytesIO(b"abcdef abc-ABC"))
        finally:
            wordfreq.CHUNK = old
        self.assertEqual(counts, {b"abcdef": 1, b"abc": 2})

    def test_example(self):
        r = run(["--top", "2"], b"the cat The dog\nthe cat\n")   # (no ties: the tie-order bug goes unnoticed)
        self.assertEqual(r.returncode, 0)
        self.assertEqual(r.stdout, b"3\tthe\n2\tcat\n")

    def test_usage_error(self):
        r = run(["--top", "0"])
        self.assertEqual(r.returncode, 1)
        self.assertEqual(r.stdout, b"")


if __name__ == "__main__":
    unittest.main()
