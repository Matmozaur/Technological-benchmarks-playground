# agentic-bench image

`agentic-bench:latest` holds every toolchain the technology profiles need, plus
Claude Code. `make shell` starts Claude Code inside it with the repository mounted
at `/repo`. Every builder subagent then gets the same toolchains and passwordless
`sudo`, and nothing it does reaches your machine outside the mounted repository.
The QA clean rebuild runs in the same environment, so a build that works there works
for QA.

## Build

From `agentic_dev/`:

```bash
docker build -t agentic-bench:latest \
  --build-arg AGENT_UID=$(id -u) --build-arg AGENT_GID=$(id -g) \
  -f docker/Dockerfile docker
```

(`make image` does the same.) The first build takes about 5 minutes on a fast
connection. The image is about 4.3 GB on disk (1.2 GB compressed).

`AGENT_UID` / `AGENT_GID` (default 1000/1000) set the ids of the container user
`agent`. Match them to your host user so that files the agents write into the
mounted repository belong to you on the host. The stock `ubuntu` user (uid 1000)
is removed. If the gid already exists in the image, that group is reused.

Other build args, all pinned at the top of the Dockerfile:

| Arg                   | Default  | Notes |
| --------------------- | -------- | ----- |
| `GO_VERSION`          | 1.27.5   | tarball from go.dev |
| `NODE_MAJOR`          | 22       | NodeSource apt repo (LTS line) |
| `GRADLE_VERSION`      | 9.9.4    | services.gradle.org |
| `MAVEN_VERSION`       | 3.9.16   | Maven Central |
| `UV_VERSION`          | 0.14.0   | copied from `ghcr.io/astral-sh/uv` |
| `RUST_TOOLCHAIN`      | stable   | rustup toolchain name |
| `CLAUDE_CODE_VERSION` | latest   | npm `@anthropic-ai/claude-code` |

`latest` is resolved when that layer is built and then cached. To update Claude
Code, pass an explicit version (`--build-arg CLAUDE_CODE_VERSION=2.1.358`) or
build with `--no-cache`. Version-bearing technology labels (`technologies/*.toml`)
should be updated together with these args.

## What is installed

| Area        | Contents |
| ----------- | -------- |
| Base        | Ubuntu 24.04. Non-root user `agent` with passwordless `sudo`, `HOME=/home/agent`, `WORKDIR /work`. `tini` is PID 1 (reaps orphaned processes, forwards SIGTERM), default command `sleep infinity` |
| C / C++     | build-essential, GCC 13, Clang 18 (+ sanitizer runtime), CMake, Make, Ninja, pkg-config, libssl-dev, zlib1g-dev, libsqlite3-dev |
| Python      | Python 3.12 (`python3`, `python`), pip, venv, python3-dev, `uv`/`uvx`. The system interpreter is externally managed (PEP 668). Use a venv or uv |
| Node.js     | Node.js 22 LTS + npm, global `typescript` (`tsc`) and `tsx`. `npm install -g` as `agent` goes to `~/.npm-global` (on PATH) |
| Go          | `/usr/local/go`. `GOPATH` is the default `~/go` (`~/go/bin` on PATH) |
| Rust        | rustup with the stable toolchain, minimal profile + clippy + rustfmt. `RUSTUP_HOME=/usr/local/rustup` (world-writable, so `rustup component/target add` works). `CARGO_HOME` is per user (`~/.cargo`), proxies are in `/usr/local/cargo/bin` |
| JVM         | OpenJDK 21 (`JAVA_HOME=/usr/lib/jvm/java-21`), Maven (`/opt/maven`), Gradle (`/opt/gradle`) |
| Agent       | Claude Code CLI (`claude`, npm global install, on PATH for every user). Auto-updates are disabled (`DISABLE_AUTOUPDATER=1`) |
| Tools       | git (system identity `agentic-bench`, `safe.directory=*`), curl, wget, jq, ripgrep, sqlite3, zip/unzip, xz-utils, procps, psmisc, `/usr/bin/time`, iproute2, netcat-openbsd, less, file, hyperfine, coreutils (`timeout`) |

Builders may install anything else they need at run time (`sudo apt-get …`); that
time and those tokens count toward their cost, the same for every technology.

Environment: `LANG=C.UTF-8`, `PYTHONUNBUFFERED=1`, `DISABLE_AUTOUPDATER=1`,
and npm/pip update notices are off. `sudo` keeps `PATH` (via `secure_path`),
`JAVA_HOME`, `RUSTUP_HOME` and the proxy variables.

## Adding a toolchain

Add an apt package to the first `RUN`, or a new pinned `ARG` and `RUN` layer next to
the Go/Rust ones. Keep package caches writable by `agent`, add any `bin` directory
to `PATH` and to `secure_path` in the sudoers line, and rebuild. Add a
`technologies/<id>.toml` profile with a `check` command, then run
`python3 -m agentic_bench doctor`.

## Authentication

The image contains no credentials. `make shell` forwards these host variables
into the container when they are set:

* `CLAUDE_CODE_OAUTH_TOKEN`: a long-lived token for a Claude subscription,
  created on the host with `claude setup-token`.
* `ANTHROPIC_API_KEY`: a Console API key, billed per token.

If both are set, the API key wins. Unset it on the host if you mean to use the
subscription token. Nothing from your host `~/.claude` is mounted, so your
personal settings, plugins and MCP servers stay out of the benchmark; the
repository's own `.claude/` (skills, agents, hooks) is what Claude Code loads.

## Security note

Inside the image you may start Claude Code with a permissive mode so the
parallel builders don't stall on prompts, for example
`make shell CLAUDE_ARGS="--permission-mode auto"` or, only because the container
is disposable, `CLAUDE_ARGS="--dangerously-skip-permissions"`. Agents can then
run arbitrary commands as `agent` (with sudo) inside the container, and they can
write to the mounted repository: the benchmark's guard hook keeps each agent in
its own directory, but it is a best-effort barrier, not a security boundary.
Network access is on (the Claude API needs it).
