# agentic_dev — benchmark technologies for fully autonomous one-shot development.
#
# The benchmark itself runs inside Claude Code: /bench-run and /bench-qa.
# These targets only prepare the environment and run the free, deterministic parts.
#
#   make image                    # build the polyglot image (toolchains + Claude Code)
#   make shell                    # start Claude Code inside the image, repo mounted (recommended)
#   make doctor                   # check python, git and the toolchains
#   make test                     # helper, hooks, spec harnesses, end to end (free)
#   make status RUN=<run_id>      # state of a run
#   make finalize RUN=<run_id>    # regenerate results.json, the report and charts (free)
#   make list                     # list runs
#
# Overrides: SET="harness.perf_scale=0.1"   CLAUDE_ARGS="--permission-mode auto"

PY          ?= python3
BENCH       := $(PY) -m agentic_bench
IMAGE       ?= agentic-bench:latest
REPO        := $(abspath ..)
SETFLAGS    := $(foreach s,$(SET),--set $(s))
CPUS        ?= 8
MEMORY      ?= 16g
CLAUDE_ARGS ?=

.PHONY: help image shell doctor test status finalize list

help:
	@sed -n '2,14p' Makefile | sed 's/^# \{0,1\}//'

image:
	docker build -t $(IMAGE) --build-arg AGENT_UID=$(shell id -u) --build-arg AGENT_GID=$(shell id -g) \
		-f docker/Dockerfile docker

# Claude Code inside the image: every builder gets the same toolchains and may use sudo,
# and nothing it does touches your machine outside the mounted repo. Credentials come from
# CLAUDE_CODE_OAUTH_TOKEN (`claude setup-token`) or ANTHROPIC_API_KEY in your environment.
shell:
	docker run --rm -it --init --cpus $(CPUS) --memory $(MEMORY) \
		-v "$(REPO):/repo" -w /repo \
		-e AGENTIC_BENCH_IN_IMAGE=1 -e CLAUDE_CODE_OAUTH_TOKEN -e ANTHROPIC_API_KEY \
		-e HTTP_PROXY -e HTTPS_PROXY -e NO_PROXY \
		$(IMAGE) claude $(CLAUDE_ARGS)

doctor:
	$(BENCH) $(SETFLAGS) doctor

test:
	$(PY) -m unittest discover -s tests

status:
	$(BENCH) status $(RUN)

finalize:
	$(BENCH) $(SETFLAGS) finalize $(RUN)

list:
	$(BENCH) list
