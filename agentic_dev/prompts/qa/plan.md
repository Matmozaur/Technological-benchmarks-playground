# Phase A: write the shared harness (run {{RUN_ID}})

Follow the rules in `CLAUDE.md`. Work through the steps in order. You have no
subject: everything comes from `SPEC.md`, plus `qa_notes.md`, which is present
in this run: **{{HAS_QA_NOTES}}**.

## 1. Understand

Read `SPEC.md` completely, every file in `spec_assets/`, `qa_notes.md` if
present, and `harness/harness_lib/` (all modules; the docstrings are the API).
Load `/qa-toolkit:harness-authoring`.

## 2. Analyse every requirement

For each requirement id, write down:
- what is observable from outside;
- its positive, boundary, invalid-input and weird-behaviour cases;
- whether it is perf-relevant;
- every ambiguity, and the set of interpretations you will accept.

Weird behaviour includes empty input, missing trailing newline, CRLF, NUL
and invalid UTF-8 bytes, huge single tokens or lines, repeated or conflicting
options, option and argument order, `-` for stdin, a closed stdout pipe, and,
for http, concurrent requests, malformed JSON, wrong methods, unknown
routes, oversized bodies and missing headers.

Assert only spec-required behaviour. For behaviour the spec leaves open,
assert only universal expectations that a requirement backs, for example
"terminates within the timeout" or "error exit code as specified". A
requirement that cannot be tested black-box gets no test. Mark it "phase B"
in the matrix and say how evaluators should check it.

## 3. Write TEST_PLAN.md

Use these sections:
1. **Strategy**: harness layout, how the subject is driven, timeouts,
   determinism.
2. **Requirement → tests matrix**: one row for **every** requirement id:
   `| ID | Priority | Test ids | Coverage notes |`. Rows that cannot be
   tested say "phase B: <how to check>".
3. **Case catalogue** by tag: functional, edge_case, invalid_input,
   robustness, concurrency, security.
4. **Performance and stress**: each workload's generator, sizes, seed,
   repeats, metrics (name, unit, better, kind), expected duration for a
   reasonable implementation, timeout, and correctness check.
5. **Ambiguities**: each one, the interpretations accepted, and how the
   tests tolerate them.
6. **Exploratory ideas for phase B**: what evaluators should probe by hand
   beyond the harness, such as signals, resource exhaustion, scaling curves,
   security probes and soak tests.

## 4. Write the harness

Write `harness/tests/*.py` by area, `harness/perf/*.py`,
`harness/run_acceptance.sh`, `harness/run_perf.sh` and `harness/HARNESS.md`,
following the contract in `CLAUDE.md`. Test failure messages must be
diagnostic: say what was sent, what was expected and what came back
(truncated). The `expect_*` helpers do this. Every subprocess and server is
bounded by a timeout and cleaned up. A misbehaving subject must not hang or
crash the whole run.

## 5. Write CHANGE_REQUEST.md

Write one realistic change request for the extensibility probe.
- If `qa_notes.md` contains a change request, use it. Make it precise; do
  not replace it.
- Otherwise write one that a competent developer can implement in **under
  about 1 hour**, including tests. It must interact with existing behaviour
  (a new option or field that flows through parsing, core logic and output),
  not be an isolated add-on. It must not already be required by `SPEC.md`,
  and it must not depend on technology.
- Use these sections: *Motivation*; *Required behaviour* (exact interface,
  formats and error codes); *Acceptance criteria* (concrete
  input → expected output examples); *Tests* ("add or update the delivered
  automated tests"); *Out of scope*.

## 6. Self-check (mandatory)

1. Run `python3 -m py_compile` on every `.py` file you wrote.
2. List the discovered tests (`harness_lib` has a list/discovery mode; see its
   runner docstring). Verify that:
   - ids are unique;
   - tags come from the allowed set;
   - every requirement id used exists in `SPEC.md`;
   - every testable requirement is covered;
   - `HARNESS.md` and `TEST_PLAN.md` match the code.
3. Robustness of the harness itself. Run both scripts, from a different
   working directory and with relative paths:
   (a) against a non-existent subject directory;
   (b) against a dummy subject (a temp dir with a `delivery.json` of the
       spec's kind and a `scripts/run.sh` that exits 1 immediately).
   Both runs must finish promptly and write valid JSON. Every test must come
   out failed or errored, and every perf metric `null` with an error.
4. **Strongly recommended** if it fits in about a third of your budget:
   write a throwaway reference implementation of the spec in Python under
   a `mktemp -d` directory, outside this one, with a `delivery.json` and
   `scripts/run.sh`. Run the full harness against it. Each failure is a bug
   either in the reference or in the harness; fix it until they agree.
   Check the perf durations against your sizing targets, then delete the
   reference. Never ship it or mention it in `harness/`.

## 7. Finish

End with a summary of at most 12 lines:
- number of tests per requirement;
- perf metrics;
- requirements left to phase B;
- the main ambiguities and how you handled them;
- self-check results.

Do not ask anything.
