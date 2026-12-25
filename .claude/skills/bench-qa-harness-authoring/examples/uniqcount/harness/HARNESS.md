# Harness — uniqcount (example)

Shared black-box harness, written from SPEC.md only. Drives the subject exclusively through
`scripts/run.sh` (via `harness_lib.Subject`). Python 3 standard library + `harness_lib` only.

```bash
bash run_acceptance.sh <subject_dir> <out_dir>   # -> <out_dir>/acceptance.json (28 tests, < 1 min)
bash run_perf.sh       <subject_dir> <out_dir>   # -> <out_dir>/perf.json (5 metrics, < 5 min)
python3 -m harness_lib.runner --tests tests --list   # (with PYTHONPATH=.) list tests, no subject needed
```

## Coverage
| Requirement | Tests |
| ----------- | ----- |
| FR-1 | cli.stdin_basic, cli.file_arg, cli.dash_is_stdin, cli.file_and_options_any_order |
| FR-2 | cli.order_by_count_then_line, cli.tie_byte_order, cli.no_trailing_newline, cli.empty_input, cli.empty_lines_count, cli.crlf_is_part_of_line |
| FR-3 | cli.ignore_case_merges, cli.ignore_case_prints_lower |
| FR-4 | cli.min_count_filters, cli.min_count_equals_form |
| FR-5 | cli.json_shape, cli.json_counts_before_filter |
| IR-1 | cli.missing_file_exit1, cli.directory_exit1, cli.usage.*, cli.error_output_hygiene |
| NFR-1 | perf: wall_s_100mb, peak_rss_mb_100mb, wall_s_1m_distinct, peak_rss_mb_1m_distinct; startup_s |

## Notes
* Ambiguities and the interpretations accepted: see TEST_PLAN.md.
* Error tests split exit codes (`cli.usage.*`) from output hygiene (`cli.error_output_hygiene`) so a build
  with correct exit codes but noisy stderr gets partial credit.
* `HARNESS_PERF_SCALE=0.01 bash run_perf.sh ...` runs the perf workloads at 1 % size (self-check).
