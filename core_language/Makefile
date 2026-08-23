# Benchmark orchestration.
#
# Docker (recommended) — build once, then run whichever benchmark you want:
#   make build
#   make loop                 # single task, all languages
#   make matmul
#   make concurrency
#   make string
#   make bench                # all tasks
#   make loop LANGS="c rust go"# restrict languages
#   make list                 # show selectable tasks/languages
#   make loop GPU=1           # also grant the container GPU access
#
# Container resource limits (CPU/threads, RAM, GPU count) live in .env.
#
# Local (no Docker) — requires host toolchains (gcc, g++, cargo, go, javac, mojo,
# python3, hyperfine); mirror the same task selection with TASK/LANGS:
#   make local-build
#   make local-run TASK=loop LANGS="c rust"
#
# Sizes, run counts and the per-command time limit live in config.toml.

COMPOSE_FILES := -f docker-compose.yml $(if $(GPU),-f docker-compose.gpu.yml,)
COMPOSE := docker compose $(COMPOSE_FILES)
LANGFLAG := $(if $(LANGS),--lang $(LANGS),)
BIN := bin

.PHONY: build bench loop matmul concurrency string list shell clean \
        loop_opt matmul_opt \
        local-build local-run c cpp rust go java mojo

## ----- Docker targets -----
build:
	$(COMPOSE) build

bench:
	$(COMPOSE) run --rm benchmarks $(LANGFLAG)

loop matmul concurrency string loop_opt matmul_opt:
	$(COMPOSE) run --rm benchmarks --task $@ $(LANGFLAG)

list:
	$(COMPOSE) run --rm benchmarks --list $(LANGFLAG)

shell:
	$(COMPOSE) run --rm --entrypoint bash benchmarks

## ----- Local (non-Docker) targets -----
local-build: c cpp rust go java mojo

$(BIN):
	mkdir -p $(BIN)/java

c: | $(BIN)
	gcc -O3 -o $(BIN)/c_bench c/bench.c -lpthread -lm

cpp: | $(BIN)
	g++ -O3 -std=c++20 -pthread -o $(BIN)/cpp_bench cpp/bench.cpp

rust: | $(BIN)
	cd rust && cargo build --release && cp target/release/rust_bench ../$(BIN)/rust_bench

go: | $(BIN)
	cd go && go build -o ../$(BIN)/go_bench .

java: | $(BIN)
	javac -d $(BIN)/java java/Bench.java

mojo: | $(BIN)
	command -v mojo >/dev/null 2>&1 && mojo build mojo/bench.mojo -o $(BIN)/mojo_bench || echo "mojo not found, skipping"

local-run:
	RESULTS_DIR=$(CURDIR)/results BIN_DIR=$(CURDIR)/$(BIN) APP_DIR=$(CURDIR) \
	CONFIG_PATH=$(CURDIR)/config.toml \
		python3 bench/run_benchmarks.py \
		$(if $(TASK),--task $(TASK),) $(LANGFLAG)

clean:
	rm -rf $(BIN) results rust/target
