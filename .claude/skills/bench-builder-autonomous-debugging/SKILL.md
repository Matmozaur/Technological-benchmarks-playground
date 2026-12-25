---
name: bench-builder-autonomous-debugging
description: Disciplined, human-free loop for fixing build errors, failing tests, crashes, hangs and toolchain or dependency problems - read the whole error, reproduce minimally, test one hypothesis at a time, consult official docs, time-box, fall back to simpler designs, and never weaken tests to go green. Use whenever a build, test, lint or run command fails, or when the same error has come back after a fix attempt.
---

# Autonomous debugging

No one will answer questions, and every turn costs tokens and wall-clock
time, both of which are scored. Thrashing between approaches is the most
expensive failure mode. Work the loop below.

## The loop

1. **Read the whole error.** Capture full output to a file and read the
   *first* error, not just the last line. Later errors are often follow-on
   noise:
   `bash scripts/build.sh > /tmp/build.log 2>&1; echo "exit=$?"; grep -n -m5 -iE 'error|fail|panic|exception' /tmp/build.log`
   Then read the lines around the first hit.
2. **Classify it.** It is one of: syntax/type error · missing
   dependency/tool · wrong API or version · logic bug (wrong output) ·
   environment (path, permissions, network, locale) · flaky (timing, order,
   ports) · resource (timeout, out of memory).
3. **Reproduce it minimally.** Run the single failing test, or the smallest
   input or command that fails, and keep that command handy. Do not re-run
   the whole suite to check one fix.
4. **Test one hypothesis.** State it in one sentence and make the smallest
   change that would confirm or refute it. Re-run the minimal reproduction.
   If the hypothesis was wrong, **revert the change** before trying the next
   one. Do not stack speculative edits.
5. **Check the source of truth.** For any API, flag or config question, read
   the installed version's documentation: `--help`, man pages, the
   dependency's source in the local cache, or official docs through
   WebFetch/WebSearch when available. Check the version you actually have,
   and do not guess from memory.
6. **Confirm and widen.** Once the minimal reproduction passes, run the full
   test suite once to catch regressions.

## Time boxes and fallbacks

- **3 failed hypotheses on the same error** means stop. Re-read the error
  and the spec from scratch, then write down what you know and do not know.
- **About 20 turns, or about 10% of the budget, on one problem** means
  switch to a simpler design. Examples: a standard-library feature instead
  of an exotic dependency, a synchronous design instead of async, a simpler
  data structure, or a well-known stable library version instead of the
  latest one.
- **A toolchain or dependency fight** (resolver conflicts, a native build
  failing): pin a known-good version, use the package the image already
  has, or remove the dependency. Put any system package you install into
  `scripts/setup.sh`.
- Do not let one SHOULD or MAY requirement block MUST requirements. Park
  it, deliver the rest, and come back if there is budget left.

## Never

- Delete, skip, comment out or loosen assertions in a test just to turn it
  green. Change a test only when it is provably wrong about the spec, and say
  why in `DELIVERY.md`.
- Special-case test inputs in production code.
- Swallow errors (`catch {}`, `|| true`, `2>/dev/null`) to hide a failure.
- Change `SPEC.md` or reinterpret it more loosely to match what the code
  happens to do.
- Leave background servers or watchers running after a test. Kill what you
  start.

## Common environment traps

- A port is already in use: pick a free one (`PORT=0`, or try several), and
  always kill the server in a `trap`.
- A test hangs: run it with `timeout 60 <cmd>`. A hang usually comes from a
  read on stdin with no input, or a server that was never stopped.
- Output differs only by a trailing newline, CRLF, locale or sort order:
  diff with `cat -A` / `od -c`.
- Relative paths break when a script runs from another directory: resolve
  paths from the script's location (see `delivery-contract`).
- No network in the sandbox: vendor what you need, or use packages already
  present in the image.

## When something still fails

Record it honestly. Mark the requirement `partial` or `not_done`, describe
the symptom, the root cause if known, and what you tried under *Known
limitations* in `DELIVERY.md` and in `delivery.json.known_limitations`. Then
deliver everything else. A working, honest partial delivery scores far
better than a broken or misreported one.
