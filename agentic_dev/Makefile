# agentic_dev — benchmark technologies for fully autonomous one-shot development.
#
#   make image                                   # build the sandbox image (once)
#   make doctor                                  # check docker, image, credentials, toolchains
#   make run  SPEC=log-analyzer TECH="python go rust" MODEL=opus      # build phase (costs money)
#   make qa   RUN=<run_id> QA_MODEL=sonnet       # QA phase, started separately (costs money)
#   make report RUN=<run_id>                     # re-render the report
#   make test                                    # unit + end-to-end tests with a fake claude (free)
#
# Extra config overrides: SET="build.build.max_budget_usd=10 qa.max_parallel=2"
# Sandbox mode:           SANDBOX=local  (also needs SET="sandbox.local_allow_bypass=true")

PY          ?= python3
BENCH       := $(PY) -m agentic_bench
IMAGE       ?= agentic-bench:latest
SPEC        ?= smoke-wordfreq
TECH        ?= python go
PHASE       ?= all
SETFLAGS    := $(foreach s,$(SET),--set $(s))
MODELFLAG   := $(if $(MODEL),--model $(MODEL),)
QAMODELFLAG := $(if $(QA_MODEL),--model $(QA_MODEL),)
SANDBOXFLAG := $(if $(SANDBOX),--sandbox $(SANDBOX),)
TECHFLAG    := $(if $(TECHS),--tech $(TECHS),)
SMOKEMODEL  := $(if $(MODEL),$(MODEL),haiku)

.PHONY: help image doctor run build qa score report status list test smoke validate-plugins

help:
	@sed -n '2,11p' Makefile | sed 's/^# \{0,1\}//'

image:
	docker build -t $(IMAGE) --build-arg AGENT_UID=$(shell id -u) --build-arg AGENT_GID=$(shell id -g) \
		-f docker/Dockerfile docker

doctor:
	$(BENCH) doctor $(SANDBOXFLAG) $(SETFLAGS)

run:
	$(BENCH) run --spec $(SPEC) --tech $(TECH) $(MODELFLAG) $(SANDBOXFLAG) $(SETFLAGS)

# Re-run builds of an existing run:  make build RUN=<id> [TECHS="go"] [SET=...]
build:
	$(BENCH) build $(RUN) $(TECHFLAG) $(MODELFLAG) $(SANDBOXFLAG) --force $(SETFLAGS)

qa:
	$(BENCH) qa $(RUN) $(QAMODELFLAG) $(TECHFLAG) --phase $(PHASE) $(SANDBOXFLAG) $(SETFLAGS)

score:
	$(BENCH) score $(RUN) $(SETFLAGS)

report:
	$(BENCH) report $(RUN) $(SETFLAGS)

status:
	$(BENCH) status $(RUN)

list:
	$(BENCH) list

test:
	$(PY) -m unittest discover -s tests

# Cheapest REAL end-to-end build (costs a little money): tiny spec, two languages, small budgets.
smoke:
	$(BENCH) run --spec smoke-wordfreq --tech python go --model $(SMOKEMODEL) $(SANDBOXFLAG) \
		--set build.prepare.max_budget_usd=0.5 --set build.build.max_budget_usd=2 $(SETFLAGS)

validate-plugins:
	claude plugin validate plugins/agentic-bench
	claude plugin validate plugins/builder-toolkit
	claude plugin validate plugins/qa-toolkit
