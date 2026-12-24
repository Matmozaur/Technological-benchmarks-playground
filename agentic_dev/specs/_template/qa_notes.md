# QA notes — <name> (hidden from builders)

<!--
TEMPLATE. Seen only by the QA agents (phase A writes the shared harness from
SPEC.md + this file; phase B uses it for exploratory testing). Never copy text
from here into SPEC.md. Give the EXPECTED RESULT next to every probe and
double-check it against SPEC.md: a wrong note becomes a harness test that
fails for every technology.
-->

<How to use the worked examples / assets as golden tests; setup hints such as
"always start the server with a fresh DATA_DIR".>

## Edge cases worth probing

<!-- Group by requirement ID. Inputs that the spec allows but that are easy to
get wrong, boundary values (limit and limit + 1), every error path, encoding
traps (invalid UTF-8, byte vs character length, NUL), ordering and tie-breaks,
empty input. -->

### Input handling (FR-1, IR-1)
- Empty input → prints nothing, exit 0. `-` reads stdin. A missing file listed
  after a valid one → exit 1, nothing on stdout.
- `--limit 0`, `--limit -1`, `--limit abc`, `--limit` without value → exit 2.

### Output (FR-2, FR-3)
- Ties in count → key ascending in byte order (`B` before `a`).

## Stress parameters

<!-- Exact, reproducible workloads (fixed seed, keep the generator in
harness/perf/): sizes, key cardinalities, concurrency, durations, what to
measure (wall time, peak RSS, p50/p95/p99, errors). Include a doubling check
for streaming/bounded-memory requirements and the adversarial cases (a single
huge line, a decompression bomb, 100 MB of random bytes, huge request bodies,
races, kill -9 at awkward moments, corrupt state on disk). -->

- NFR-1: 1 GB generated input with 100 000 distinct keys → wall time and peak
  RSS; the same with 2 GB → peak RSS must not grow by more than 25 %.

## Ambiguities QA must tolerate

<!-- Every point SPEC.md marks implementation-defined, plus legal variations
(error message wording, JSON whitespace, extra stderr lines ...). -->

- Repeating an option: last-wins or exit 2.
- Wording after `error: `.

## Change request (extensibility probe)

<!-- Exactly ONE, under exactly this heading. Realistic, not already required
or hinted by SPEC.md, touching several layers (e.g. parsing + validation +
output, or API + storage + concurrency), precise enough to test (formats,
error codes, limits), asks to update the delivered tests, and takes a
competent developer familiar with the code about one hour or less. -->

<Feature description, 1–2 paragraphs.> Update the delivered tests accordingly.
