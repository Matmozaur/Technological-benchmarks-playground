# builder-toolkit

Claude Code plugin loaded (`--plugin-dir`) into **every** builder session of the
`agentic_bench` benchmark (see `../../docs/ARCHITECTURE.md` §5). It is identical
for every technology and contains no technology-specific advice, so it never
favours one technology over another.

## Components

| Component | Path | Purpose |
| --------- | ---- | ------- |
| Skill `delivery-contract` | `skills/delivery-contract/` | The delivery contract (§5.1) as a checklist, script templates for cli/http, clean-copy self-verification, and `scripts/check_delivery.py` |
| Skill `spec-traceability` | `skills/spec-traceability/` | Requirement → code → test mapping, DELIVERY.md checklist; `scripts/req_matrix.py` coverage table |
| Skill `autonomous-debugging` | `skills/autonomous-debugging/` | Human-free debugging loop: one hypothesis at a time, time boxes, fallbacks, never weaken tests |
| Skill `self-extend` | `skills/self-extend/` | How to add project skills, subagents, MCP servers, plugins, system packages and language tools mid-run, and how to log them in `EXTENSIONS.md` |
| Stop hook | `hooks/hooks.json`, `hooks/check_delivery.py` | Blocks finishing while the delivery contract is unmet |
| Shared rules | `hooks/delivery_rules.py` | The single implementation of the contract checks, used by the hook and by both scripts |

Invoked as `/builder-toolkit:<skill>` or picked automatically from the skill
descriptions.

## Stop hook behaviour

- It does nothing unless `AGENTIC_BENCH_ENFORCE_DELIVERY=1` **and**
  `AGENTIC_BENCH_PHASE=build`. The orchestrator sets both from
  `build.enforce_delivery_hook` in `config.toml`.
- It validates the workspace given in the hook input's `cwd`. If problems
  remain, it prints `{"decision": "block", "reason": ...}`, and the reason
  lists the problems for the agent to fix.
- It blocks at most 3 times per session and phase. Set
  `AGENTIC_BENCH_DELIVERY_MAX_BLOCKS` to change the limit. The counter lives
  in `<workspace>/.claude/.delivery_hook_blocks`, which QA does not copy.
- It never fails the session: on any internal error it allows the stop and
  prints nothing.

The rules are those of ARCHITECTURE §5.1:

- `delivery.json` exists and parses, and contains `kind` (`cli`|`http`,
  matching `SPEC.md`), `build`, `test` and `run`.
- Every referenced script exists (`setup` is optional or `null`).
- `kind: http` requires an `http` object.
- `README.md` and `DELIVERY.md` are each larger than 200 bytes.
- `DELIVERY.md` mentions every requirement ID in `SPEC.md`.

Softer issues are reported as non-blocking warnings: missing statuses,
invalid status values, scripts that do not resolve paths from their own
location, and a missing `EXTENSIONS.md`.

## Installing outside the benchmark (optional)

Benchmark runs never install it; the orchestrator passes `--plugin-dir`. To
try the skills in an ordinary session, install it from this repo's
marketplace (`tech-benchmarks`):

```
/plugin install builder-toolkit --marketplace Matmozaur/Technological-benchmarks-playground
```

The Stop hook stays inactive there unless `AGENTIC_BENCH_ENFORCE_DELIVERY=1`
and `AGENTIC_BENCH_PHASE=build` are set.

## Manual use

```bash
python3 plugins/builder-toolkit/skills/delivery-contract/scripts/check_delivery.py <workspace> [--json]
python3 plugins/builder-toolkit/skills/spec-traceability/scripts/req_matrix.py <workspace> [--markdown|--json|--fail-on-gaps]
claude plugin validate --strict plugins/builder-toolkit
```

Everything runs on the Python 3 standard library only.
