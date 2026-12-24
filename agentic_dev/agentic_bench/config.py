"""Configuration loading.

`load_config()` returns a plain nested dict: built-in DEFAULTS, deep-merged with
config.toml, deep-merged with `--set section.key=value` overrides.
"""
from __future__ import annotations

import copy
import tomllib
from pathlib import Path
from typing import Any

PACKAGE_DIR = Path(__file__).resolve().parent
AGENTIC_DEV = PACKAGE_DIR.parent                     # agentic_dev/
DEFAULT_CONFIG_PATH = AGENTIC_DEV / "config.toml"
PROMPTS_DIR = AGENTIC_DEV / "prompts"
RUBRIC_DIR = AGENTIC_DEV / "rubric"
SPECS_DIR = AGENTIC_DEV / "specs"
TECHNOLOGIES_DIR = AGENTIC_DEV / "technologies"
PLUGINS_DIR = AGENTIC_DEV / "plugins"
BUILDER_TOOLKIT = PLUGINS_DIR / "builder-toolkit"
QA_TOOLKIT = PLUGINS_DIR / "qa-toolkit"
HARNESS_LIB = QA_TOOLKIT / "harness_lib"

# Container-side paths (docker sandbox mode).
CONTAINER_WORKDIR = "/work"
CONTAINER_PLUGINS_DIR = "/opt/agentic-bench/plugins"

DEFAULTS: dict[str, Any] = {
    "paths": {
        "runs_dir": "runs",
        "local_workdir_root": "~/.cache/agentic-bench/work",
    },
    "claude": {"bin": "claude", "extra_args": []},
    "sandbox": {
        "mode": "docker",
        "image": "agentic-bench:latest",
        "network": "bridge",
        "cpus": 4,
        "memory": "8g",
        "pass_env": ["ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN"],
        "local_allow_bypass": False,
        "local_setting_sources": "project,local",
    },
    "build": {
        "model": "opus",
        "effort": "",
        "max_parallel": 3,
        "self_tooling_phase": True,
        "enforce_delivery_hook": True,
        "prepare": {"max_turns": 40, "max_budget_usd": 3.0, "timeout_minutes": 20},
        "build": {"max_turns": 300, "max_budget_usd": 25.0, "timeout_minutes": 150},
    },
    "qa": {
        "model": "sonnet",
        "effort": "",
        "max_parallel": 3,
        "run_calibration": True,
        "repair_attempts": 2,
        "plan": {"max_turns": 100, "max_budget_usd": 8.0, "timeout_minutes": 45},
        "evaluate": {"max_turns": 250, "max_budget_usd": 15.0, "timeout_minutes": 120},
        "calibrate": {"max_turns": 40, "max_budget_usd": 4.0, "timeout_minutes": 20},
    },
    "harness": {
        "setup_timeout_minutes": 20,
        "build_timeout_minutes": 20,
        "test_timeout_minutes": 15,
        "acceptance_timeout_minutes": 20,
        "perf_timeout_minutes": 20,
    },
    "scoring": {"rubric": "rubric/rubric.toml"},
}


def deep_merge(base: dict, extra: dict) -> dict:
    """Return a new dict: `extra` merged into `base` recursively."""
    out = copy.deepcopy(base)
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = deep_merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def parse_value(raw: str) -> Any:
    """Parse an override value as TOML (numbers, bools, arrays, quoted strings),
    falling back to the raw string."""
    try:
        return tomllib.loads(f"v = {raw}")["v"]
    except tomllib.TOMLDecodeError:
        return raw


def apply_override(cfg: dict, assignment: str) -> None:
    """Apply one `section.sub.key=value` override in place."""
    if "=" not in assignment:
        raise ValueError(f"--set expects key=value, got {assignment!r}")
    dotted, raw = assignment.split("=", 1)
    keys = [k for k in dotted.strip().split(".") if k]
    if not keys:
        raise ValueError(f"empty key in --set {assignment!r}")
    node = cfg
    for key in keys[:-1]:
        nxt = node.get(key)
        if not isinstance(nxt, dict):
            nxt = {}
            node[key] = nxt
        node = nxt
    node[keys[-1]] = parse_value(raw.strip())


def load_config(path: str | Path | None = None, overrides: list[str] | None = None) -> dict:
    cfg = copy.deepcopy(DEFAULTS)
    cfg_path = Path(path) if path else DEFAULT_CONFIG_PATH
    if cfg_path.exists():
        with open(cfg_path, "rb") as f:
            cfg = deep_merge(cfg, tomllib.load(f))
    elif path:
        raise FileNotFoundError(f"config file not found: {cfg_path}")
    for assignment in overrides or []:
        apply_override(cfg, assignment)
    return cfg


def get(cfg: dict, dotted: str, default: Any = None) -> Any:
    """`get(cfg, "build.prepare.max_turns")`."""
    node: Any = cfg
    for key in dotted.split("."):
        if not isinstance(node, dict) or key not in node:
            return default
        node = node[key]
    return node


def resolve_path(p: str | Path) -> Path:
    """Expand ~ and make relative paths relative to agentic_dev/."""
    path = Path(p).expanduser()
    return path if path.is_absolute() else (AGENTIC_DEV / path).resolve()
