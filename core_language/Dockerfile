FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential gcc g++ \
    openjdk-21-jdk-headless \
    python3 python3-venv python3-matplotlib \
    hyperfine coreutils \
    curl git ca-certificates xz-utils \
    && rm -rf /var/lib/apt/lists/*

# Go toolchain
ENV GO_VERSION=1.23.4
RUN curl -fsSL https://go.dev/dl/go${GO_VERSION}.linux-amd64.tar.gz | tar -C /usr/local -xz
ENV PATH="/usr/local/go/bin:${PATH}"

# Rust toolchain
RUN curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y --profile minimal
ENV PATH="/root/.cargo/bin:${PATH}"

# Mojo toolchain (installed from PyPI into an isolated venv)
RUN python3 -m venv /opt/mojo && \
    /opt/mojo/bin/pip install --no-cache-dir --upgrade pip && \
    /opt/mojo/bin/pip install --no-cache-dir mojo
ENV PATH="/opt/mojo/bin:${PATH}"

WORKDIR /app
COPY . /app

RUN mkdir -p /app/bin /app/bin/java

# Compile the AOT languages with aggressive optimisation.
RUN gcc -O3 -o /app/bin/c_bench c/bench.c -lpthread -lm
RUN g++ -O3 -std=c++20 -pthread -o /app/bin/cpp_bench cpp/bench.cpp
RUN cd rust && cargo build --release && cp target/release/rust_bench /app/bin/rust_bench
RUN cd go && go build -o /app/bin/go_bench .
RUN javac -d /app/bin/java java/Bench.java
RUN mojo build mojo/bench.mojo -o /app/bin/mojo_bench || echo "Mojo build skipped"

ENV RESULTS_DIR=/app/results BIN_DIR=/app/bin APP_DIR=/app CONFIG_PATH=/app/config.toml

WORKDIR /app/bench
# Use the system python explicitly (it has matplotlib); the Mojo venv python does not.
ENTRYPOINT ["/usr/bin/python3", "run_benchmarks.py"]
