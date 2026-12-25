# Test plan — uniqcount (example)

## Requirement → tests
| Req | Priority | Acceptance tests | Perf | Exploratory (QA phase B) |
| --- | -------- | ---------------- | ---- | ------------------------ |
| FR-1 | MUST | cli.stdin_basic, cli.file_arg, cli.dash_is_stdin, cli.file_and_options_any_order | – | huge file, FIFO |
| FR-2 | MUST | cli.order_by_count_then_line, cli.tie_byte_order, cli.no_trailing_newline, cli.empty_input, cli.empty_lines_count, cli.crlf_is_part_of_line | – | fuzz vs oracle |
| FR-3 | SHOULD | cli.ignore_case_merges, cli.ignore_case_prints_lower | – | – |
| FR-4 | SHOULD | cli.min_count_filters, cli.min_count_equals_form | – | – |
| FR-5 | MAY | cli.json_shape, cli.json_counts_before_filter | – | – |
| IR-1 | MUST | cli.missing_file_exit1, cli.directory_exit1, cli.usage.* (exit 2), cli.error_output_hygiene (stderr/stdout of all usage errors) | – | signals, closed stdout |
| NFR-1 | SHOULD | – | wall_s_100mb, peak_rss_mb_100mb, peak_rss_mb_1m_distinct | scaling 1x/4x/16x |

## Interpretations of ambiguous text
* "one-line message": we require ≥ 1 and ≤ 2 non-empty stderr lines (a wrapper may add a line);
  message wording is never asserted.
* `--format json` with invalid UTF-8 lines is not specified → not tested.
* Repeated options (`--min-count 2 --min-count 3`): not specified → not asserted (exploratory only:
  must not crash).
* The trailing `\r` of a CRLF line is part of the line (spec: "bytes not containing \n").

## Perf workloads (sizes are for HARNESS_PERF_SCALE=1)
* 100 MB, 10 000 distinct lines, Zipf-ish repetition — wall time (performance), peak RSS (resource).
* 1 000 000 distinct lines (~13 MB) — wall time (performance), peak RSS (resource).
* Startup: 1-line input, median of 5 runs (resource).
Every timed run is validated (exit 0 and the expected first output line) — a fast wrong run is no measurement.
