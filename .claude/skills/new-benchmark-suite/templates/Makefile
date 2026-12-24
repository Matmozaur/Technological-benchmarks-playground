# {{TITLE}} benchmark orchestration.
#
# Docker (recommended):
#   make build                 # build the image (all toolchains)
#   make bench                 # run every enabled task
#   make sum                   # run a single task
#   make bench SUBJECTS="python go"   # restrict subjects
#   make check                 # every subject prints identical output per task
#   make list                  # show selectable tasks/subjects
#
# Local (host toolchains + hyperfine):
#   make local-build
#   make local-run TASK=sum SUBJECTS="python"
#
# Sizes / run counts live in config.toml; container limits in .env.

COMPOSE := docker compose -f docker-compose.yml
SUBJECTFLAG := $(if $(SUBJECTS),--subject $(SUBJECTS),)
BIN := bin
TASKS := sum

.PHONY: build bench check list shell clean local-build local-run local-check $(TASKS)

## ----- Docker targets -----
build:
	$(COMPOSE) build

bench:
	$(COMPOSE) run --rm benchmarks $(SUBJECTFLAG)

$(TASKS):
	$(COMPOSE) run --rm benchmarks --task $@ $(SUBJECTFLAG)

check:
	$(COMPOSE) run --rm benchmarks --check $(SUBJECTFLAG)

list:
	$(COMPOSE) run --rm benchmarks --list $(SUBJECTFLAG)

shell:
	$(COMPOSE) run --rm --entrypoint bash benchmarks

## ----- Local (non-Docker) targets -----
$(BIN):
	mkdir -p $(BIN)

# One target per compiled subject, same flags as the Dockerfile, e.g.:
# go: | $(BIN)
# 	cd go && go build -o ../$(BIN)/go_bench .
local-build: | $(BIN)

LOCAL_ENV = RESULTS_DIR=$(CURDIR)/results BIN_DIR=$(CURDIR)/$(BIN) APP_DIR=$(CURDIR) \
	CONFIG_PATH=$(CURDIR)/config.toml

local-run:
	$(LOCAL_ENV) python3 bench/run_benchmarks.py $(if $(TASK),--task $(TASK),) $(SUBJECTFLAG)

local-check:
	$(LOCAL_ENV) python3 bench/run_benchmarks.py --check $(if $(TASK),--task $(TASK),) $(SUBJECTFLAG)

clean:
	rm -rf $(BIN) results
