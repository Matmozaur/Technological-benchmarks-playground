# smoke-wordfreq — shared harness

Black-box, technology-agnostic harness for `specs/smoke-wordfreq/SPEC.md`, built on
`harness_lib` (ARCHITECTURE.md §6). It reaches the subject only through
`scripts/run.sh` (arguments, stdin, stdout, stderr, exit code) and never modifies it.
It was written from SPEC.md alone, never from an implementation.

```bash
bash run_acceptance.sh <subject_dir> <out_dir>   # -> acceptance.json, acceptance.log
bash run_perf.sh       <subject_dir> <out_dir>   # -> perf.json, perf_details.json
python3 -m harness_lib.runner --tests tests --list   # self-check (PYTHONPATH = this dir)
```

Paths may be relative to any working directory. Both scripts always write their
JSON. When `harness_lib/` has not been copied next to them (running straight from
the repository), they fall back to `$HARNESS_LIB_PARENT`, then to
`../../..` (agentic_dev/, which holds `harness_lib/`).

## Design rules

* **Oracle from the spec.** `tests/_common.py` holds a ten-line oracle written from
  SPEC.md (*Words*, *Output*). Most tests compare the subject's output with it.
* **One rule, one test.** The exact text format (`<count>\t<word>\n`) is asserted by
  `output.text_format_exact` and friends. Every other test parses the output
  leniently (any whitespace, blank lines ignored). Tests that are about splitting
  or counting (FR-1, FR-2, NFR-2) compare counts and ignore order. Order is checked
  only by FR-3/FR-4/FR-6 tests. So one formatting or tie-order bug fails the tests
  for that rule, not the whole suite.
* **Errors.** Each error case asserts the specified exit code, empty stdout and a
  non-empty stderr. The rule that stderr is exactly one line is checked once, over
  all error cases, by `errors.stderr_single_line`. Message text is never asserted.
* **Acceptable alternatives are accepted.** Repeated options (`--top 1 --top 2`):
  last wins, first wins, or exit 2 all pass, but a crash fails. A `--top` value
  beyond 64 bits: full output or exit 2 both pass. Odd arguments (`--top +3`,
  `--format JSON`, `--`): any exit code from 0 to 2 passes, as long as nothing
  crashes and nothing reaches stdout on a non-zero exit.
* **Not asserted (not specified):** precedence between a usage error and an
  unreadable FILE, the stderr text, stderr content on success, and whether
  `--format` is case-sensitive.

## Requirement → tests (acceptance)

104 tests in 7 modules. Tags: functional 33, edge_case 29, invalid_input 25,
robustness 16, concurrency 1.

| Req | Tests |
| --- | ----- |
| **FR-1** input from FILE / stdin / `-` | `input.file_argument`, `input.stdin_when_no_file`, `input.dash_reads_stdin`, `input.dash_with_options_any_order`, `input.file_ignores_stdin`, `input.options_after_file`, `input.options_mixed_order`, `input.path_with_spaces_and_unicode`, `input.empty_file`, `input.empty_stdin`, `input.dev_null_file`, `input.no_trailing_newline`, `input.large_stdin_pipe` (8 MB through a pipe), `input.named_pipe_file` (FIFO, not seekable), `input.json_from_file`, `robust.parallel_invocations` (8 concurrent runs), `robust.unrelated_cwd` (relative FILE, other cwd), `robust.read_only_input_file`, `robust.input_not_modified`, `words.invalid_utf8_file`, `errors.missing_file`, `errors.file_is_directory`, `errors.permission_denied`, `errors.success_after_error_is_clean` |
| **FR-2** word splitting, case-insensitive | `words.case_insensitive`, `words.printed_lowercase`, `words.punctuation_separators`, `words.underscore_hyphen_apostrophe`, `words.digits_are_words` (leading zeros kept), `words.alphanumeric_mix`, `words.only_separators`, `words.whitespace_variants`, `words.crlf_line_endings`, `words.nul_and_control_bytes`, `words.non_ascii_letters_are_separators` (café → caf), `words.cjk_and_emoji_separators`, `words.unicode_case_mapping_traps` (Kelvin sign, İ, ſ, full-width, non-ASCII digits), `words.invalid_utf8_bytes`, `words.random_binary_input`, `words.long_word_10mb` (no token-length limit), `words.many_unique_words` (200k), `words.word_spanning_buffer_boundaries` (1 KiB…4 MiB, FILE and pipe), `input.no_trailing_newline`, `output.random_corpus_matches_oracle`, `min_length.measured_after_splitting`, `json.no_words_input`, `robust.parallel_invocations`, `robust.c_locale` |
| **FR-3** text format and order | `output.text_format_exact`, `output.explicit_text_format`, `output.spec_example_top2`, `output.sorted_by_count_desc`, `output.ties_by_word_ascending`, `output.ties_byte_order_digits_first` (`10` < `1a` < `9` < `a1`), `output.ties_prefix_ordering`, `output.random_corpus_matches_oracle`, `output.random_corpus_exact_bytes`, `output.large_counts` (1.2M occurrences), `output.deterministic`, `top.cut_after_tie_ordering`, `json.order_and_counts_match_text`, `words.printed_lowercase`, `words.only_separators`, `input.empty_file`, `input.empty_stdin`, `input.dev_null_file` |
| **FR-4** `--top N` | `top.limits_entries`, `top.equals_form`, `top.one`, `top.larger_than_unique_count`, `top.equal_to_unique_count`, `top.cut_after_tie_ordering`, `top.on_random_corpus`, `top.with_empty_input`, `top.huge_value`, `output.spec_example_top2`, `input.dash_with_options_any_order`, `input.options_after_file`, `input.options_mixed_order`, `min_length.applied_before_top`, `json.counts_after_min_length_before_top`, `json.top_truncates_only_the_list`, `errors.repeated_option` |
| **FR-5** `--min-length L` | `min_length.filters_short_words`, `min_length.equals_form`, `min_length.one_is_default`, `min_length.boundary_inclusive`, `min_length.digits_count_as_characters`, `min_length.measured_after_splitting`, `min_length.filters_everything`, `min_length.applied_before_top`, `input.options_mixed_order`, `json.counts_after_min_length_before_top`, `json.min_length_filters_everything` |
| **FR-6** `--format json` | `json.spec_example`, `json.shape_exact_keys`, `json.single_object_then_newline`, `json.order_and_counts_match_text`, `json.empty_input`, `json.no_words_input`, `json.counts_after_min_length_before_top`, `json.top_truncates_only_the_list`, `json.min_length_filters_everything`, `input.options_mixed_order`, `input.json_from_file`, `output.explicit_text_format`, `errors.missing_file_with_json_format` |
| **IR-1** exit codes / error behaviour | exit 2: `errors.unknown_long_option`, `errors.unknown_short_option`, `errors.unknown_option_with_value`, `errors.top_missing_value`, `errors.top_non_integer`, `errors.top_zero`, `errors.top_negative`, `errors.top_float`, `errors.top_empty_equals`, `errors.min_length_zero`, `errors.min_length_negative`, `errors.min_length_non_integer`, `errors.min_length_missing_value`, `errors.format_unknown`, `errors.format_missing_value`, `errors.format_empty_equals`, `errors.two_files`, `errors.dash_and_file`, `errors.usage_error_with_valid_options`. Exit 1: `errors.missing_file`, `errors.file_is_directory`, `errors.permission_denied` (skipped as root), `errors.missing_file_with_json_format`, `errors.missing_file_with_top`. Cross-cutting: `errors.stderr_single_line`, `errors.repeated_option`, `errors.weird_arguments_never_crash`, `errors.success_after_error_is_clean`, `top.huge_value` |
| **NFR-1** streaming, 200 MB < 20 s | perf only (below) |
| **NFR-2** invalid UTF-8 never crashes | `words.invalid_utf8_bytes`, `words.invalid_utf8_file` (UTF-16 / Latin-1), `words.random_binary_input` (1 MiB random bytes), `words.nul_and_control_bytes`, `robust.c_locale` (LANG=C) |

## Performance (`perf/perf_wordfreq.py`, NFR-1)

Input sizes are multiplied by `HARNESS_PERF_SCALE` (default 1.0; 0.01 for a quick
self-check). The timeout per run is `HARNESS_PERF_RUN_TIMEOUT` (default 120 s).
Every run is checked: a run with wrong output does not produce a value, and the
metric gets `value: null` plus an `error`.

| Metric | Kind | Better | Workload |
| ------ | ---- | ------ | -------- |
| `throughput_mb_per_s` | performance | higher | 200 MB generated text (50k-word Zipf vocabulary, mixed case, punctuation, CRLF, UTF-8 dashes) read from FILE; median of up to 3 runs (time budget 60 s); full output checked against exact counts |
| `wall_time_large_input_s` | performance | lower | same runs (NFR-1 bound: 20 s; met / not met is written to `notes`) |
| `peak_rss_large_input_mb` | resource | lower | same runs, peak RSS of the process tree |
| `memory_growth_ratio_4x` | resource | lower | one repeated word (`lorem Lorem LOREM`), 50 MB versus 200 MB: ratio of peak RSS (≈ 1.0 when streaming) |
| `wall_time_unique_words_s` | performance | lower | 2M distinct words, each once (memory that grows with unique words is allowed; this measures by how much); output spot-checked |
| `peak_rss_unique_words_mb` | resource | lower | same runs |
| `startup_time_ms` | resource | lower | `--top 1` on a 3-word stdin, median of 7 runs (includes the `run.sh` wrapper) |
| `baseline_rss_mb` | resource | lower | same runs |

A fast native implementation finishes the whole perf run in well under a minute.
The pure-Python reference fixture takes about 40 s. Generated inputs go to a temp
dir that is deleted afterwards (about 200 MB of free disk is needed at scale 1.0).
`perf_details.json` keeps every individual run (`wall_s_all`, RSS, errors).

The memory ratio is only meaningful at scale ≥ ~0.25: with small inputs the
baseline footprint and read-buffer sizes dominate it.
