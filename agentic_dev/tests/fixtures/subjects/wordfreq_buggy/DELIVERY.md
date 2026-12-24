# Delivery

| Requirement | Status | Implemented | Tested |
| ----------- | ------ | ----------- | ------ |
| FR-1 | done | `main()` file / stdin / `-` | tests/wordfreq_test.py |
| FR-2 | done | `count_stream()` | test_count_stream_chunk_boundary |
| FR-3 | done | `main()` sort + text output | test_example |
| FR-4 | done | `--top` in `parse_args()` | test_example |
| FR-5 | done | `--min-length` | - |
| FR-6 | done | `--format json` | - |
| IR-1 | done | `UsageError` → 2, `OSError` → 1 | test_usage_error |
| NFR-1 | done | 1 MiB chunked streaming | - |
| NFR-2 | done | bytes-level regex, no decoding | - |

Known limitations: none. Extensions used: none.
