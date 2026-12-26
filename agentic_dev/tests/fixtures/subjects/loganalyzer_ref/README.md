# log-analyzer (reference fixture)

Single-file Python implementation of `specs/log-analyzer`, used by the test
suite to prove that the shared harness accepts a correct delivery.

- Build: `bash scripts/build.sh` (syntax check only)
- Test: `bash scripts/test.sh`
- Run: `bash scripts/run.sh summary|top [options] [FILE...]`

Design: one streaming pass; durations are kept as a value → count map, so
memory depends on distinct values, not on the number of lines.
