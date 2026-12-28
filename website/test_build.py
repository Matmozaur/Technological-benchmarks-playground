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
        self.assertIn('href="tasks/demo/index.html"', index)                  # summary links the dashboard
        self.assertIn("demo &amp; co", index)
        self.assertIn("<b>Highest QA score</b>: Go 9.00 · C# 8.00", index)
        task = (self.site / "tasks/demo/index.html").read_text()
        self.assertIn('href="../../runs/r1/index.html"', task)                # dashboard links the report
        self.assertIn("One run so far", task)
        self.assertIn('<ol class="bar">', task)
        page = (self.site / "runs/r1/index.html").read_text()
        back = ('<p><a href="../../index.html" style="color:inherit">← All tasks</a> · '
                '<a href="../../tasks/demo/index.html" style="color:inherit">demo dashboard</a></p>')
        self.assertEqual(page.replace(back, ""), (src / "report.html").read_text())   # as it is

    def test_runs_of_a_task_are_combined_by_median(self):
        write_run(self.pub, "a", {"go": 9.0, "c": 6.0}, cost={"go": 1.0, "c": 4.0}, created="2026-12-01T00:00:00+00:00")
        write_run(self.pub, "b", {"go": 7.0, "c": 8.0}, cost={"go": 2.0, "c": 4.0}, created="2026-12-02T00:00:00+00:00")
        write_run(self.pub, "c", {"go": 8.0, "java": 9.5}, cost={"go": 3.0, "java": 1.0},
                  rss={"go": 5.0, "java": None}, created="2026-12-03T00:00:00+00:00")
        tasks = build.by_task(build.load_published(self.pub))
        self.assertEqual([(n, [r["id"] for r in rs]) for n, rs in tasks], [("demo", ["c", "b", "a"])])
        agg = build.aggregate(tasks[0][1])
        self.assertEqual(agg["qa_score"]["values"], {"go": 8.0, "java": 9.5, "c": 7.0})     # medians
        self.assertEqual(agg["qa_score"]["runs"], {"go": 3, "java": 1, "c": 2})
        self.assertEqual(agg["cost_usd"]["values"], {"go": 2.0, "java": 1.0, "c": 4.0})
        self.assertEqual(agg["cost_usd"]["ratio"], {"go": 2.0, "java": 1.0, "c": 4.0})       # from the medians
        self.assertEqual(agg["perf_peak_rss_mb"]["values"], {"go": 5.0})                    # missing left out
        self.assertEqual(build.position(agg["qa_score"], "go"), 2)
        build.build(self.pub, self.site)
        self.assertIn("medians over 3 runs", (self.site / "tasks/demo/index.html").read_text())

    def test_ties_are_joined_readably(self):
        m = {"better": "lower", "unit": "$", "values": {"a": 1.0, "b": 1.0, "c": 1.0, "d": 2.0}}
        self.assertEqual(build.best_of(m, {"a": "A", "b": "B", "c": "C"}), "A, B and C ($1.00)")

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

    def test_published_names_leave_out_the_time(self):
        src = self.tmp / "runs"
        for run_id in ("20261226-101500-demo", "20261226-180000-demo"):
            write_run(src, run_id, {"go": 9.0})
        add = lambda run_id: build.add(run_id, src, self.pub).name  # noqa: E731
        self.assertEqual(add("20261226-101500-demo"), "20261226-demo")
        self.assertEqual(add("20261226-180000-demo"), "20261226-demo-2")     # same day, same task
        self.assertEqual(add("20261226-101500-demo"), "20261226-demo")       # added again: same place
        self.assertEqual(add("20261226-180000-demo"), "20261226-demo-2")

    def test_short_names(self):
        for label, name in {"C# (.NET 10)": "C#", "C++20 (GCC/Clang, CMake)": "C++", "Python 3.12": "Python",
                            "C17 (GCC 13, CMake)": "C", "Rust (stable)": "Rust", "zig": "zig"}.items():
            self.assertEqual(build.short_name(label), name)

    def test_deploy_needs_everything_on_main(self):
        def git(cwd, *a):
            return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *a], cwd=cwd,
                                  check=True, capture_output=True, text=True).stdout.strip()
        repo, remote, started = self.tmp / "repo", self.tmp / "remote.git", []
        git(self.tmp, "init", "-q", "--bare", str(remote))
        git(self.tmp, "init", "-q", "-b", "main", str(repo))
        git(repo, "remote", "add", "origin", str(remote))
        (repo / "website").mkdir()
        page = repo / "website" / "page"
        page.write_text("1")
        git(repo, "add", ".")
        git(repo, "commit", "-qm", "1")
        git(repo, "push", "-q", "origin", "main")
        (repo / "notes.txt").write_text("not part of the site")
        self.assertIn("started", build.deploy(repo, started.append))
        page.write_text("2")
        with self.assertRaisesRegex(build.SiteError, "commit"):
            build.deploy(repo, started.append)
        git(repo, "commit", "-qam", "2")
        with self.assertRaisesRegex(build.SiteError, "push"):
            build.deploy(repo, started.append)
        self.assertEqual(started, [repo])


if __name__ == "__main__":
    unittest.main()
