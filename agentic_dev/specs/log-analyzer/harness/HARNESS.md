# log-analyzer — shared harness

Black-box harness for `specs/log-analyzer/SPEC.md`, built on `harness_lib`. It
reaches the subject only through `scripts/run.sh` and never modifies it.

```bash
bash run_acceptance.sh <subject_dir> <out_dir>   # -> acceptance.json
bash run_perf.sh       <subject_dir> <out_dir>   # -> perf.json (HARNESS_PERF_SCALE=0.01 for a quick check)
```

* `tests/_common.py` holds an oracle written from SPEC.md; tests compare the
  subject's output with it and parse output leniently. The exact text formats
  are checked by `summary.text_format_exact` and `top.text_format_exact` only.
* Parsing cases (FR-2) are checked through `summary` counts.
* Each error case asserts the exit code, empty stdout and a stderr message.
* NFR-1 is covered by the perf workload (`perf/perf_logs.py`), not by acceptance
  tests. It validates every run; a wrong answer produces no value.

The reference implementation in `agentic_dev/tests/fixtures/subjects/loganalyzer_ref`
passes every test (`python3 -m unittest tests.test_spec_harnesses`).
