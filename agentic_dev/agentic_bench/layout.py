"""Every path of a run (docs/ARCHITECTURE.md §4). Nothing else hard-codes run paths.

* `runs/<run_id>/` (paths.runs_dir): measured outputs. Only the helper writes here;
  a project hook blocks hand edits.
* `work/<run_id>/` (paths.work_dir): where the subagents work. The helper copies
  their results to `runs/`.
"""
from __future__ import annotations

import datetime as _dt
from pathlib import Path
from typing import Callable

from . import util
from .config import get, resolve_path


def runs_root(cfg: dict) -> Path:
    return resolve_path(get(cfg, "paths.runs_dir", "runs"))


def new_run_id(spec_name: str) -> str:
    stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    return f"{stamp}-{util.slugify(spec_name)}"


def list_runs(cfg: dict) -> list[str]:
    root = runs_root(cfg)
    if not root.is_dir():
        return []
    return sorted(p.name for p in root.iterdir() if (p / "run.json").is_file())


class RunLayout:
    def __init__(self, cfg: dict, run_id: str):
        self.cfg = cfg
        self.run_id = run_id
        self.root = runs_root(cfg) / run_id
        self.work = resolve_path(get(cfg, "paths.work_dir", "work")) / run_id

    # outputs (runs/<id>/)
    @property
    def run_json(self) -> Path:
        return self.root / "run.json"

    @property
    def spec_dir(self) -> Path:
        return self.root / "spec"

    @property
    def results_json(self) -> Path:
        return self.root / "results.json"

    @property
    def report_md(self) -> Path:
        return self.root / "report.md"

    @property
    def report_html(self) -> Path:
        return self.root / "report.html"

    @property
    def charts_dir(self) -> Path:
        return self.root / "charts"

    def build_json(self, tech: str) -> Path:
        return self.root / "builds" / tech / "build.json"

    def qa_out(self, tech: str) -> Path:
        return self.root / "qa" / tech

    def scorecard(self, tech: str) -> Path:
        return self.qa_out(tech) / "scorecard.json"

    def harness_results(self, tech: str) -> Path:
        return self.qa_out(tech) / "harness_results"

    # work areas (work/<id>/)
    def build_work(self, tech: str) -> Path:
        return self.work / "builds" / tech

    def workspace(self, tech: str) -> Path:
        return self.build_work(tech) / "workspace"

    def qa_work(self, tech: str) -> Path:
        return self.work / "qa" / tech

    # run.json
    def load_run(self) -> dict:
        data = util.read_json(self.run_json)
        if data is None:
            raise FileNotFoundError(f"run not found: {self.root}")
        return data

    def update_run(self, fn: Callable[[dict], None]) -> dict:
        data = self.load_run()
        fn(data)
        util.write_json(self.run_json, data)
        return data

    def set_status(self, section: str, tech: str, status: str) -> None:
        self.update_run(lambda d: d.setdefault(section, {}).setdefault("status", {}).__setitem__(tech, status))

    def tech_ids(self) -> list[str]:
        return [t["id"] for t in self.load_run().get("technologies", [])]
