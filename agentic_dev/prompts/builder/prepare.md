# Phase 1 of 2: prepare (plan and tooling, no production code)

You are building the software in `SPEC.md` in {{TECH_LABEL}} (`{{TECH_ID}}`),
run `{{RUN_ID}}`. `CLAUDE.md` holds the binding rules and the delivery contract.
This phase has a **small budget** of turns and cost, so be decisive. Phase 2
(build) resumes this session in a new process: tooling you set up here, and
the decisions in `PLAN.md`, carry over.

## Steps

1. **Read the spec completely.** Read `SPEC.md` from start to end, and every
   file in `spec_assets/` if it exists. Extract every requirement id with its
   priority, the full `## Interface` contract (kind, arguments and options,
   input rules, output formats, exit or status codes, error behaviour), and
   every number in the spec (limits, sizes, timings). Use
   `/builder-toolkit:spec-traceability` for the requirement list.
2. **Verify the toolchain** (see Environment in `CLAUDE.md`). Outside the
   workspace (in a `mktemp -d` directory), build and run a throwaway
   hello-world with one passing unit test, using the build tool and test
   framework you intend to use. If you plan third-party dependencies,
   confirm they resolve and install. Fix environment problems now, not in
   phase 2.
3. **Decide on tooling** (`/builder-toolkit:self-extend`). Add an extension
   only for a concrete, expected payoff on *this* spec, such as a repeated
   multi-step procedure, missing documentation for a library you depend on,
   or a missing system tool. Set it up now: MCP servers, plugins and
   subagents only become usable in phase 2. Verify that each one starts.
   Anything installed with `sudo` also goes into `scripts/setup.sh`.
   Create `EXTENSIONS.md` with one row per extension (name, type, phase,
   reason), or the single word `None`.
4. **Write `PLAN.md`** with these sections, concise but complete:
   - **Interpretation and assumptions**: each ambiguity in the spec and the
     interpretation you chose.
   - **Architecture**: components and their responsibilities, data flow, key
     data structures and algorithms, and the complexity of the hot path.
     Note how memory stays bounded where the spec implies streaming or limits.
   - **Module and file layout**, including where the tests live.
   - **Dependencies**: each one with an exact version and a justification,
     or "standard library only" and why.
   - **Interface details**: exact argument parsing or HTTP routing rules,
     output formatting, the exit and status code for every error class, and
     how `scripts/run.sh` launches the built artifact without changing the
     caller's working directory.
   - **Traceability**: one row for **every** requirement id:
     `| ID | Priority | Design element | Planned tests (unit / end-to-end) |`.
   - **Edge cases and failure modes**: invalid, empty, huge, binary and
     non-UTF-8 input, boundary values, signals and closed pipes,
     concurrency, and the planned behaviour for each.
   - **Risks and mitigations**.
   - **Build and test strategy**: what `setup.sh` (if needed), `build.sh`,
     `test.sh` and `run.sh` will do, and how you will verify a clean build
     in a fresh copy.
   - **Work order for phase 2**: MUST requirements first, then SHOULD, then MAY.
5. You may create the project manifest and lockfile if that is needed to
   prove that dependency resolution works. **Do not write production code
   or tests yet.**

## Finish

End with a summary of at most 10 lines: requirement count by priority, the
chosen architecture in one sentence, extensions added (or none), toolchain
check result, and the top risks. Do not ask anything. Phase 2 starts
automatically.
