"""Every path of a run (see docs/ARCHITECTURE.md §4). Nothing else hard-codes run paths.

Two kinds of directories exist:
* *out* dirs — always inside the run dir (`runs/<run_id>/...`): metadata, transcripts,
  scorecards, scores, reports.
* *work* dirs — where an agent's cwd lives. In docker mode they are the out dirs; in
  local mode they live under `paths.local_workdir_root/<run_id>/...`, outside the repo,
  so that the repo's CLAUDE.md files never load into benchmark agents.
"""
from __future__ import annotations

import datetime as _dt
import threading
from pathlib import Path
from typing import Callable

from . import util
from .config import get, resolve_path

_run_json_lock = threading.Lock()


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

    # ------------------------------------------------------------ run level
    @property
    def run_json(self) -> Path:
        return self.root / "run.json"

    @property
    def spec_dir(self) -> Path:
        """Frozen copy of the spec directory (including hidden QA files)."""
        return self.root / "spec"

    @property
    def builds_dir(self) -> Path:
        return self.root / "builds"

    @property
    def qa_dir(self) -> Path:
        return self.root / "qa"

    @property
    def scores_json(self) -> Path:
        return self.root / "scores.json"

    @property
    def scores_preliminary_json(self) -> Path:
        return self.root / "scores.preliminary.json"

    @property
    def report_dir(self) -> Path:
        return self.root / "report"

    def work_root(self, mode: str) -> Path:
        if mode == "docker":
            return self.root
        base = Path(get(self.cfg, "paths.local_workdir_root", "~/.cache/agentic-bench/work"))
        return base.expanduser().resolve() / self.run_id

    # ---------------------------------------------------------------- build
    def build_dir(self, tech: str) -> Path:
        return self.builds_dir / tech

    def build_json(self, tech: str) -> Path:
        return self.build_dir(tech) / "build.json"

    def build_transcript(self, tech: str, phase: str) -> Path:
        return self.build_dir(tech) / f"transcript.{phase}.jsonl"

    def build_sandbox_log(self, tech: str) -> Path:
        return self.build_dir(tech) / "sandbox.log"

    def build_workspace(self, tech: str, mode: str) -> Path:
        """Where a NEW build workspace is created. Afterwards, `build.json.workspace`
        is authoritative (use `delivered_workspace`)."""
        return self.work_root(mode) / "builds" / tech / "workspace"

    def delivered_workspace(self, tech: str) -> Path | None:
        data = util.read_json(self.build_json(tech), {}) or {}
        ws = data.get("workspace")
        return Path(ws) if ws else None

    def built_technologies(self) -> list[str]:
        if not self.builds_dir.is_dir():
            return []
        return sorted(p.name for p in self.builds_dir.iterdir() if (p / "build.json").is_file())

    # ------------------------------------------------------------------- qa
    def qa_plan_out(self) -> Path:
        return self.qa_dir / "plan"

    def qa_plan_work(self, mode: str) -> Path:
        return self.work_root(mode) / "qa" / "plan"

    def qa_tech_out(self, tech: str) -> Path:
        return self.qa_dir / tech

    def qa_tech_work(self, tech: str, mode: str) -> Path:
        return self.work_root(mode) / "qa" / tech

    def scorecard(self, tech: str) -> Path:
        return self.qa_tech_out(tech) / "scorecard.json"

    def qa_report(self, tech: str) -> Path:
        return self.qa_tech_out(tech) / "QA_REPORT.md"

    def harness_results(self, tech: str) -> Path:
        return self.qa_tech_out(tech) / "harness_results"

    def calibration_out(self) -> Path:
        return self.qa_dir / "calibration"

    def calibration_work(self, mode: str) -> Path:
        return self.work_root(mode) / "qa" / "calibration"

    def calibration_json(self) -> Path:
        return self.calibration_out() / "calibration.json"

    # ------------------------------------------------------------- metadata
    def load_run(self) -> dict:
        data = util.read_json(self.run_json)
        if data is None:
            raise FileNotFoundError(f"run not found: {self.root}")
        return data

    def save_run(self, data: dict) -> None:
        with _run_json_lock:
            util.write_json(self.run_json, data)

    def update_run(self, fn: Callable[[dict], None]) -> dict:
        """Read-modify-write run.json under a process-wide lock (thread safe)."""
        with _run_json_lock:
            data = util.read_json(self.run_json, {}) or {}
            fn(data)
            util.write_json(self.run_json, data)
            return data

    def set_status(self, section: str, key: str, status: str) -> None:
        """run.json[section]["status"][key] = status (section = "build" | "qa")."""
        def _set(d: dict) -> None:
            d.setdefault(section, {}).setdefault("status", {})[key] = status
        self.update_run(_set)

    def technologies(self) -> list[dict]:
        return self.load_run().get("technologies", [])
