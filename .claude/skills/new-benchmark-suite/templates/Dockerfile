FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive

# Measurement tooling + runner deps. Add every subject's toolchain below, pinned.
RUN apt-get update && apt-get install -y --no-install-recommends \
    python3 python3-matplotlib \
    hyperfine coreutils ca-certificates curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY . /app
RUN mkdir -p /app/bin

# Build every subject with release/optimised settings — the SAME commands as the
# Makefile `local-build` targets (keep both in sync), e.g.:
# RUN cd go && go build -o /app/bin/go_bench .

ENV RESULTS_DIR=/app/results BIN_DIR=/app/bin APP_DIR=/app CONFIG_PATH=/app/config.toml

WORKDIR /app/bench
ENTRYPOINT ["/usr/bin/python3", "run_benchmarks.py"]
