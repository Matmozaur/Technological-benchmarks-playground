# agentic-bench sandbox image

`agentic-bench:latest` is the disposable container every benchmark job runs in:
one container per build and one per QA evaluation (see
`docs/ARCHITECTURE.md` §4.2). The orchestrator starts it with
`docker run -d … agentic-bench:latest sleep infinity`, bind-mounts the job's work
dir at `/work` and the plugins read-only at `/opt/agentic-bench/plugins`, and runs
everything with `docker exec`. The QA phase uses a fresh container from the same
image, so a build that works here works for QA.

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
bind-mounted `/work` belong to you on the host. The stock `ubuntu` user (uid 1000)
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

**Not preinstalled:** .NET and Kotlin. The `csharp` and `kotlin` technology
profiles install them in their `setup` (run as root at the start of every build
and QA job): the .NET 10 SDK (current LTS; .NET 8 left support in November 2026)
goes to `/usr/local/dotnet`, made world-writable like `RUSTUP_HOME`
(`DOTNET_ROOT` is already set in the image), and the Kotlin compiler goes to
`/opt/kotlinc`. Both are symlinked into `/usr/local/bin`. Each job downloads
roughly 100 to 250 MB for this, which took about 3 s (Kotlin) and 12 s (.NET) on
a fast connection.

Environment: `LANG=C.UTF-8`, `PYTHONUNBUFFERED=1`, `DISABLE_AUTOUPDATER=1`,
`DOTNET_CLI_TELEMETRY_OPTOUT=1`, `DOTNET_NOLOGO=1`, and npm/pip update notices are
off. `HOME` is not set in the image, so Docker derives it per user and root jobs
(`docker exec -u root`) use `/root` without writing root-owned files into the
agent's home. `sudo` keeps `PATH` (via `secure_path`), `JAVA_HOME`,
`RUSTUP_HOME`, `DOTNET_ROOT` and the proxy variables.

## Adding a toolchain

1. **Per technology (preferred for big or rarely used toolchains):** put an
   idempotent install script in the profile's `setup` (see
   `technologies/kotlin.toml`). It runs as root in every fresh container before
   the build and before QA. Install into a system location and symlink into
   `/usr/local/bin`, and print the version in `check`. Nothing in the image needs
   to change.
2. **In the image (for toolchains several technologies share, or to save the
   per-job download):** add an apt package to the first `RUN`, or a new pinned
   `ARG` and `RUN` layer next to the Go/Rust ones. Keep package caches writable
   by `agent` (a home-relative default, or a world-writable system directory as
   for `RUSTUP_HOME`), add any `bin` directory to `PATH` and to `secure_path` in
   the sudoers line, and rebuild. Because profile `setup` scripts skip work that
   is already done, baking a toolchain into the image only makes them faster.

Then run `python3 -m agentic_bench doctor` to execute every profile's `check`.

## Authentication

The image contains no credentials. The orchestrator forwards the host variables
listed in `config.toml` `sandbox.pass_env` into each container when they are set:

* `ANTHROPIC_API_KEY`: a Console API key, billed per token.
* `CLAUDE_CODE_OAUTH_TOKEN`: a long-lived token for a Claude subscription,
  created on the host with `claude setup-token`.
* Bedrock / Vertex / gateway variables (`CLAUDE_CODE_USE_BEDROCK`,
  `ANTHROPIC_BASE_URL`, …) and HTTP(S) proxies are forwarded the same way.

If both `ANTHROPIC_API_KEY` and `CLAUDE_CODE_OAUTH_TOKEN` are set, the API key
wins. Unset it on the host if you mean to use the subscription token. Nothing
from your host `~/.claude` is mounted, so personal settings, plugins and MCP
servers do not leak into the benchmark.

Manual smoke test (this costs tokens):

```bash
docker run --rm -e ANTHROPIC_API_KEY agentic-bench:latest \
  claude -p "Reply with OK" --max-turns 1
```

## Security note

Agents run Claude Code with `--permission-mode bypassPermissions`: they can run
any command, use `sudo`, install packages and reach the network (`sandbox.network
= "bridge"`, needed for the Claude API and package registries). The container
limits damage to the host: only the job's work dir is mounted read-write, CPU and
memory are capped, and the container is thrown away after the job. **It is not a
hard security boundary.** A container shares the host kernel, the bind-mounted
work dir is writable, and the network is open, so an agent could exfiltrate the
credentials passed in or anything in `/work`. Use a dedicated API key with a spend
limit, do not mount anything sensitive, and run the benchmark on a machine or VM
you are comfortable exposing to arbitrary code. `sandbox.network = "none"` blocks
egress, but it also blocks the Claude API unless you provide a proxy.
