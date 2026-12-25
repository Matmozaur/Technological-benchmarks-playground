"""harness_lib — technology-agnostic black-box test harness library (stdlib only).

Shared by every agentic_dev harness (ARCHITECTURE.md §6 / §6.1). The harness
copies this package verbatim into ``<harness>/harness_lib/``; never edit the copy.

    from harness_lib import Subject, test, run_tests, perf, skip, expect_exit

See README.md in this directory for the full API and examples.
"""
from __future__ import annotations

from . import measure, perf
from .expect import (
    diff_text, expect, expect_empty_stdout, expect_eq, expect_exit, expect_json, expect_no_crash,
    expect_ok, expect_status, expect_stderr_lines, expect_stderr_nonempty, expect_stdout,
)
from .subject import HttpResult, RunResult, Server, ServerStartError, Subject, free_port, kill_all_live
from .testing import Context, SkipTest, TestCase, discover, registry, run_tests, skip, test

__version__ = "1.0"

__all__ = [
    "Subject", "RunResult", "Server", "HttpResult", "ServerStartError", "free_port", "kill_all_live",
    "test", "skip", "SkipTest", "Context", "TestCase", "run_tests", "discover", "registry",
    "perf", "measure",
    "expect", "expect_eq", "expect_exit", "expect_ok", "expect_stdout", "expect_empty_stdout",
    "expect_stderr_nonempty", "expect_stderr_lines", "expect_json", "expect_no_crash", "expect_status",
    "diff_text", "__version__",
]
