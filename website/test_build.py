"""Tests of the website generator (python3 -m unittest test_build). No network, no model calls."""
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

import build


def metric(mid, values, unit="", better="higher", group="Builder agent"):
    nums = {t: v for t, v in values.items() if v is not None}
    top = (min if better == "lower" else max)(nums.values()) if nums else None
    return {"id": mid, "name": mid, "group": group, "unit": unit, "better": better, "description": "a <b> metric",
            "values": values, "best": [t for t, v in nums.items() if v == top], "ratio": {}}


def write_run(root, run_id, qa, cost=None, rss=None, created="2026-12-26T10:00:00+00:00"):
    d = Path(root) / run_id
    d.mkdir(parents=True)
    techs = list(qa)
    ms = [metric("qa_score", qa, "/10"), metric("acceptance_pass_rate", {t: 100.0 for t in techs}, "%")]
    ms.append(metric("cost_usd", cost or {t: 1.0 for t in techs}, "$", "lower"))
    if rss:
        ms.append(metric("perf_peak_rss_mb", rss, "MB", "lower", "Performance"))
    run = {"run_id": run_id, "created_at": created, "spec": {"name": "demo", "source": "/home/me/specs/demo"},
           "technologies": [{"id": t, "label": {"csharp": "C# (.NET 10)", "go": "Go 1.27"}.get(t, t)} for t in techs],
           "build": {"model": "sonnet", "model_ids": {}, "effort": "medium"}, "qa": {"model": "opus"}}
    (d / "run.json").write_text(json.dumps(run))
    (d / "results.json").write_text(json.dumps({"technologies": techs, "metrics": ms, "warnings": []}))
    (d / "report.html").write_text('<html><body><main><h1>r</h1><h2 id="task">Task</h2><div class="card">'
                                   '<h3>demo &amp; co</h3><p>An overview.</p></div></main></body></html>')
    return d


class SiteTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.pub, self.site = self.tmp / "published", self.tmp / "_site"
        self.pub.mkdir()

    def test_empty_site(self):
        self.assertEqual(build.build(self.pub, self.site), [])
        self.assertIn("No runs have been published yet", (self.site / "index.html").read_text())

    def test_pages(self):
        src = write_run(self.pub, "r1", {"go": 9.0, "csharp": 8.0})
        build.build(self.pub, self.site)
        index = (self.site / "index.html").read_text()
        self.assertIn('href="runs/r1/index.html"', index)
        self.assertIn("demo &amp; co", index)
        page = (self.site / "runs/r1/index.html").read_text()
        link = '<p><a href="../../index.html" style="color:inherit">← All benchmark runs</a></p>'
        self.assertEqual(page.replace(link, ""), (src / "report.html").read_text())   # as it is

    def test_old_harness_caveat_names_only_old_runs(self):
        run = lambda i, h: {"id": i, "results": {"harness_sha256": h} if h else {}}  # noqa: E731
        text = build.old_harness_html([run("old", None), run("new", ["ab"])])
        self.assertIn("<code>old</code>", text)
        self.assertNotIn("<code>new</code>", text)
        self.assertEqual(build.old_harness_html([run("new", ["ab"])]), "")

    def test_removed_run_disappears(self):
        write_run(self.pub, "r1", {"go": 9.0})
        build.build(self.pub, self.site)
        (self.pub / "r1").rename(self.tmp / "gone")
        build.build(self.pub, self.site)
        self.assertFalse((self.site / "runs").exists())

    def test_rank_compares_within_each_run(self):
        # java only took part in the hard run, where it was the best: it must not lose to
        # technologies whose average is lifted by an easy run.
        write_run(self.pub, "easy", {"go": 10.0, "python": 9.0})
        write_run(self.pub, "hard", {"go": 5.0, "python": 6.0, "java": 7.0})
        rows = build.rank(build.load_published(self.pub), "qa_score")["rows"]
        self.assertEqual([(r["tech"], r["rank"], r["rel"], r["runs"]) for r in rows],
                         [("java", 1, 0, 1), ("go", 2, 1.0, 2), ("python", 2, 1.0, 2)])

    def test_rank_ratio_and_missing(self):
        write_run(self.pub, "a", {"go": 9.0, "c": 9.0}, cost={"go": 100, "c": 400})
        write_run(self.pub, "b", {"go": 9.0, "c": 9.0}, cost={"go": 100, "c": 100}, rss={"go": 5.0, "c": None})
        runs = build.load_published(self.pub)
        self.assertEqual([(r["tech"], r["rel"]) for r in build.rank(runs, "cost_usd")["rows"]], [("go", 1.0), ("c", 2.0)])
        self.assertEqual([r["tech"] for r in build.rank(runs, "perf_peak_rss_mb")["rows"]], ["go"])
        self.assertIsNone(build.rank(runs, "nope"))

    def test_unfinished_runs_are_refused(self):
        d = write_run(self.pub, "r1", {"go": None})
        with self.assertRaisesRegex(build.SiteError, "bench-qa"):
            build.load_run(d)
        (d / "report.html").unlink()
        with self.assertRaisesRegex(build.SiteError, "finalize r1"):
            build.load_run(d)

    def test_add_copies_three_files_without_the_local_path(self):
        src = self.tmp / "runs"
        (write_run(src, "r1", {"go": 9.0}) / "secret.log").write_text("x")
        dest = build.add("r1", src, self.pub)
        self.assertEqual(sorted(p.name for p in dest.iterdir()), sorted(build.FILES))
        self.assertNotIn("/home/", (dest / "run.json").read_text())
        self.assertIn("/home/", (src / "r1/run.json").read_text())
        with self.assertRaises(build.SiteError):
            build.add("../r1", src, self.pub)

    def test_short_names(self):
        for label, name in {"C# (.NET 10)": "C#", "C++20 (GCC/Clang, CMake)": "C++", "Python 3.12": "Python",
                            "C17 (GCC 13, CMake)": "C", "Rust (stable)": "Rust", "zig": "zig"}.items():
            self.assertEqual(build.short_name(label), name)

    def test_deploy_publishes_only_the_site(self):
        def git(cwd, *a):
            return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *a], cwd=cwd,
                                  check=True, capture_output=True, text=True).stdout.strip()
        repo, remote = self.tmp / "repo", self.tmp / "remote.git"
        repo.mkdir()
        git(self.tmp, "init", "-q", "--bare", str(remote))
        git(repo, "init", "-q", "-b", "main")
        git(repo, "config", "user.name", "t")
        git(repo, "config", "user.email", "t@example.com")
        git(repo, "remote", "add", "origin", str(remote))
        (repo / "private.txt").write_text("private")
        git(repo, "add", ".")
        git(repo, "commit", "-qm", "private work")
        build.build(self.pub, self.site)
        self.assertIn("pushed", build.deploy(repo=repo, site=self.site))
        self.assertIn("nothing to deploy", build.deploy(repo=repo, site=self.site))
        write_run(self.pub, "r1", {"go": 9.0})
        build.build(self.pub, self.site)
        self.assertIn("pushed", build.deploy(repo=repo, site=self.site))
        self.assertEqual(git(remote, "for-each-ref", "--format=%(refname)"), "refs/heads/gh-pages")
        self.assertEqual(git(remote, "rev-list", "--count", "gh-pages"), "2")
        self.assertEqual(git(remote, "ls-tree", "-r", "--name-only", "gh-pages").split(),
                         [".nojekyll", "index.html", "runs/r1/index.html"])
        self.assertEqual(git(repo, "status", "--porcelain"), "")


if __name__ == "__main__":
    unittest.main()
