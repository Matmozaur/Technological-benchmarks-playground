"""technologies.py: profile resolution, generic fallback, ids."""
from __future__ import annotations

import io
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agentic_bench import technologies  # noqa: E402
from agentic_bench.technologies import (  # noqa: E402
    Technology, list_profiles, resolve_technology, tech_id, technology_from_json,
)


class TechnologiesTest(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = Path(tempfile.mkdtemp(prefix="abench-tech-"))
        (self.dir / "python.toml").write_text(
            'id = "python"\nlabel = "Python 3.12"\nhints = """\nPython is on PATH.\n"""\n'
            'check = "python3 --version"\n', encoding="utf-8")
        (self.dir / "cpp.toml").write_text(
            'id = "cpp"\nlabel = "C++20"\nhints = "Use CMake."\n'
            'check = "g++ --version"\n', encoding="utf-8")
        self.patch = mock.patch.object(technologies, "TECHNOLOGIES_DIR", self.dir)
        self.patch.start()

    def tearDown(self) -> None:
        self.patch.stop()
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_profile(self) -> None:
        t = resolve_technology("python")
        self.assertEqual((t.id, t.label, t.has_profile), ("python", "Python 3.12", True))
        self.assertEqual(t.hints, "Python is on PATH.")
        self.assertEqual(t.check, "python3 --version")
        self.assertEqual(t.to_json(), {"id": "python", "label": "Python 3.12", "has_profile": True})

    def test_case_and_symbols(self) -> None:
        self.assertEqual(resolve_technology("PYTHON").id, "python")
        t = resolve_technology("C++")
        self.assertEqual((t.id, t.has_profile), ("cpp", True))
        self.assertEqual(tech_id("C#"), "csharp")
        self.assertEqual(tech_id("F#"), "fsharp")
        self.assertEqual(tech_id("C"), "c")
        self.assertEqual(tech_id("Python 3.12"), "python-3.12")
        self.assertNotEqual(tech_id("C"), tech_id("C++"))

    def test_generic(self) -> None:
        t = resolve_technology("Zig 0.13")
        self.assertEqual((t.id, t.label, t.has_profile), ("zig-0.13", "Zig 0.13", False))
        self.assertEqual(t.hints, "Implement it in Zig 0.13.")
        self.assertEqual(t.check, "")
        with self.assertRaises(ValueError):
            resolve_technology("  ")

    def test_explicit_toml_path(self) -> None:
        other = self.dir / "sub"
        other.mkdir()
        p = other / "elixir.toml"
        p.write_text('id = "elixir"\nlabel = "Elixir"\nhints = "mix is available."\n', encoding="utf-8")
        t = resolve_technology(str(p))
        self.assertEqual((t.id, t.label, t.has_profile), ("elixir", "Elixir", True))

    def test_id_mismatch_uses_file_name(self) -> None:
        (self.dir / "go.toml").write_text('id = "golang"\nlabel = "Go"\n', encoding="utf-8")
        with redirect_stderr(io.StringIO()):
            t = resolve_technology("go")
        self.assertEqual(t.id, "go")
        self.assertEqual(t.hints, "Implement it in Go.")

    def test_from_json_roundtrip(self) -> None:
        generic = resolve_technology("Odin")
        back = technology_from_json(generic.to_json())
        self.assertEqual((back.id, back.label, back.hints, back.has_profile),
                         (generic.id, generic.label, generic.hints, False))
        prof = technology_from_json({"id": "python", "label": "x", "has_profile": True})
        self.assertEqual(prof.label, "Python 3.12")
        with redirect_stderr(io.StringIO()):
            gone = technology_from_json({"id": "rust", "label": "Rust", "has_profile": True})
        self.assertEqual((gone.id, gone.label, gone.has_profile), ("rust", "Rust", False))

    def test_list_profiles_skips_bad_files(self) -> None:
        (self.dir / "broken.toml").write_text("id = = nope", encoding="utf-8")
        with redirect_stderr(io.StringIO()):
            ids = [t.id for t in list_profiles()]
        self.assertEqual(ids, ["cpp", "python"])
        self.assertEqual(list_profiles(self.dir / "missing"), [])

    def test_repo_profiles_are_valid(self) -> None:
        """Every shipped profile loads, has a check and matches its file name."""
        repo_dir = Path(__file__).resolve().parent.parent / "technologies"
        files = sorted(repo_dir.glob("*.toml"))
        if not files:
            self.skipTest("no technology profiles in the repo yet")
        for f in files:
            t = technologies.load_profile(f)
            self.assertIsInstance(t, Technology)
            self.assertEqual(t.id, f.stem)
            self.assertTrue(t.label and t.hints and t.check, f.name)
            self.assertIsInstance(t.build_cache, tuple, f.name)

    def test_build_cache_must_be_a_list_of_strings(self) -> None:
        f = self.dir / "zig.toml"
        f.write_text('label = "Zig"\nbuild_cache = ["zig-cache", ".zig-cache"]\n')
        self.assertEqual(technologies.load_profile(f).build_cache, ("zig-cache", ".zig-cache"))
        f.write_text('label = "Zig"\nbuild_cache = "zig-cache"\n')
        with self.assertRaises(ValueError):
            technologies.load_profile(f)


if __name__ == "__main__":
    unittest.main()
