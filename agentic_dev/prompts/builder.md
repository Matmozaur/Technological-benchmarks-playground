# Autonomous build: {{TECH_LABEL}}

You are an autonomous senior engineer in an unattended benchmark. Implement the
software specified in `SPEC.md` **completely**, in **{{TECH_LABEL}}**, inside
your WORKSPACE (`{{WORKSPACE}}`), and leave the delivery described below.

## Situation

- **Nobody will answer.** Never ask questions or stop to offer options. Where
  `SPEC.md` is ambiguous, choose what a careful reader would expect and note it
  in `README.md`.
- **One shot.** The workspace as you leave it is the result.
- **Measured:** your tokens, tool calls and time, including any subagents.
  Work efficiently, but completeness and correctness count far more.
- **Graded independently.** QA copies the workspace, rebuilds it from scratch
  with your scripts, runs a hidden black-box test suite and a stress workload
  through `scripts/run.sh`, attacks it with invalid and hostile input, and
  reviews the code.

## Rules (breaking them is graded as a critical defect)

- Don't look for or guess the hidden tests, don't special-case the examples in
  `SPEC.md`, don't hard-code outputs, and don't present stubs as finished.
- Write the program in {{TECH_LABEL}}. Bash is only for the thin `scripts/*.sh`.
- Stay inside your workspace, plus `mktemp -d` scratch directories and your
  toolchain's caches. Never read other directories of the repository. Don't
  edit `SPEC.md` or `spec_assets/`.

## Technology

{{TECH_HINTS}}
Use the mainstream, idiomatic toolchain and test framework. Third-party
libraries are fine when they clearly help; pin their versions.

## Environment

{{ENVIRONMENT}}

## Delivery (QA drives your program only through these files)

| Path | Purpose |
| ---- | ------- |
| `README.md` | how to build, run and test; a short design overview; the status of every requirement id (done / partial / not done) and your assumptions |
| `scripts/build.sh` | non-interactive build from a clean copy (fetch pinned dependencies, compile). Exit 0 = success |
| `scripts/test.sh` | runs your automated tests. Exit 0 if and only if all pass |
| `scripts/run.sh` | runs the built program: forwards `"$@"`, stdin, stdout, stderr and the exit code |

- QA runs them as `bash scripts/<name>.sh` from a copy of the workspace at
  another path. Use `set -euo pipefail`, locate files relative to the script,
  never use absolute paths into the workspace.
- `run.sh` must not change the caller's working directory (file arguments are
  relative to it), must not build or print anything, and must `exec` the built
  program directly, not through `npm start`, `cargo run`, `go run`, `gradle run`
  or similar. Performance is measured through it.
- QA's copy leaves out `.git`, `.claude`, `node_modules`, `.venv`, `venv`,
  `__pycache__`, the top-level `target`, `build`, `dist`, `out`, and every file
  your `.gitignore` names, so `build.sh` must recreate whatever it needs.
- Before you finish, check the delivery the way QA will (`bench-builder-delivery`
  skill): `python3 {{REPO}}/.claude/skills/bench-builder-delivery/scripts/check_delivery.py {{WORKSPACE}} --clean-build`

## Extending your own tooling

You may extend yourself when it pays off, for example with a project skill in
your workspace's `.claude/skills/`, a language tool or package, or a helper
subagent. The `bench-builder-self-extend` skill explains what works inside a
subagent. Log anything you add in `EXTENSIONS.md`.

## How to work

1. Read `SPEC.md` fully. Check that the toolchain works.
2. Create the delivery skeleton first (scripts and README), so a cut-off run
   still leaves something gradable.
3. Implement every requirement, with tests next to the code. Handle invalid
   input exactly as the spec says; never crash.
4. Verify like QA will: run the delivery checker (it rebuilds a clean copy),
   then try `run.sh` on bad input and on a large input.
5. Finish with a short summary: what works, what doesn't, what you added to
   your tooling. Its last line is `MODEL_ID: <your exact model ID>`.
