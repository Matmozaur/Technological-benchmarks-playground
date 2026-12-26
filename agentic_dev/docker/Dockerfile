# agentic-bench image: Claude Code plus every preinstalled toolchain (`make shell`).
#
#   docker build -t agentic-bench:latest \
#     --build-arg AGENT_UID=$(id -u) --build-arg AGENT_GID=$(id -g) \
#     -f docker/Dockerfile docker            # run from agentic_dev/
#
# Toolchains preinstalled: C/C++ (GCC, Clang, CMake), Python 3.12 (+ uv),
# Node.js (+ TypeScript, tsx), Go, Rust (rustup), Java 21 (+ Maven, Gradle), .NET 10 SDK.
# Builders may install more at run time (sudo works). See docker/README.md.

# ---- pinned versions (override with --build-arg) ----------------------------
ARG GO_VERSION=1.27.5
ARG NODE_MAJOR=22
ARG GRADLE_VERSION=9.9.4
ARG MAVEN_VERSION=3.9.16
ARG UV_VERSION=0.14.0
ARG RUST_TOOLCHAIN=stable
ARG DOTNET_CHANNEL=10.0
ARG CLAUDE_CODE_VERSION=latest
ARG AGENT_UID=1000
ARG AGENT_GID=1000

FROM ghcr.io/astral-sh/uv:${UV_VERSION} AS uv

FROM ubuntu:24.04

LABEL org.opencontainers.image.title="agentic-bench" \
      org.opencontainers.image.description="Multi-toolchain image for the agentic_dev benchmark"

SHELL ["/bin/bash", "-o", "pipefail", "-c"]

# HOME is deliberately not set: Docker derives it from the user (agent -> /home/agent,
# root -> /root), so root jobs never write root-owned files into the agent's home.
ENV DEBIAN_FRONTEND=noninteractive \
    LANG=C.UTF-8 \
    LC_ALL=C.UTF-8 \
    SHELL=/bin/bash \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    NPM_CONFIG_UPDATE_NOTIFIER=false \
    NPM_CONFIG_FUND=false \
    DISABLE_AUTOUPDATER=1 \
    JAVA_HOME=/usr/lib/jvm/java-21 \
    RUSTUP_HOME=/usr/local/rustup \
    DOTNET_ROOT=/usr/local/dotnet \
    DOTNET_CLI_TELEMETRY_OPTOUT=1 \
    DOTNET_NOLOGO=1 \
    PATH=/home/agent/.local/bin:/home/agent/.npm-global/bin:/home/agent/.cargo/bin:/home/agent/go/bin:/usr/local/cargo/bin:/usr/local/go/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin

# ---- system packages: C/C++, Python, Java, CLI tools ------------------------
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      ca-certificates curl wget git sudo tini coreutils less file procps psmisc time \
      iproute2 netcat-openbsd jq ripgrep sqlite3 unzip zip xz-utils hyperfine \
      build-essential gcc g++ clang libclang-rt-18-dev cmake make ninja-build pkg-config \
      libssl-dev zlib1g-dev libsqlite3-dev libicu74 \
      python3 python3-pip python3-venv python3-dev python-is-python3 \
      openjdk-21-jdk-headless \
 && rm -rf /var/lib/apt/lists/* \
 && ln -s "$(dirname "$(dirname "$(readlink -f "$(command -v javac)")")")" "$JAVA_HOME" \
 && git config --system init.defaultBranch main \
 && git config --system user.name "agentic-bench" \
 && git config --system user.email "agent@agentic-bench.invalid" \
 && git config --system --add safe.directory '*'

# ---- uv ----------------------------------------------------------------------
COPY --from=uv /uv /uvx /usr/local/bin/

# ---- Node.js (NodeSource) + TypeScript + tsx --------------------------------
ARG NODE_MAJOR
RUN install -d -m 0755 /etc/apt/keyrings \
 && curl -fsSL https://deb.nodesource.com/gpgkey/nodesource-repo.gpg.key -o /etc/apt/keyrings/nodesource.asc \
 && echo "deb [signed-by=/etc/apt/keyrings/nodesource.asc] https://deb.nodesource.com/node_${NODE_MAJOR}.x nodistro main" \
      > /etc/apt/sources.list.d/nodesource.list \
 && apt-get update \
 && apt-get install -y --no-install-recommends nodejs \
 && rm -rf /var/lib/apt/lists/* \
 && npm install -g typescript tsx \
 && npm cache clean --force \
 && rm -rf /root/.npm \
 && node --version && tsc --version

# ---- Go ------------------------------------------------------------------------
ARG GO_VERSION
RUN curl -fsSL "https://go.dev/dl/go${GO_VERSION}.linux-$(dpkg --print-architecture).tar.gz" -o /tmp/go.tgz \
 && tar -C /usr/local -xzf /tmp/go.tgz \
 && rm /tmp/go.tgz \
 && go version

# ---- Rust (rustup; toolchains shared and writable, cargo home per user) ----------
ARG RUST_TOOLCHAIN
RUN curl --proto '=https' --tlsv1.2 -fsSL https://sh.rustup.rs \
      | CARGO_HOME=/usr/local/cargo sh -s -- -y --no-modify-path --profile minimal \
          --default-toolchain "${RUST_TOOLCHAIN}" --component clippy --component rustfmt \
 && CARGO_HOME=/usr/local/cargo rustup set auto-self-update disable \
 && chmod -R a+w "$RUSTUP_HOME" /usr/local/cargo \
 && rm -rf /root/.cargo \
 && rustc --version && cargo --version

# ---- Gradle + Maven (JDK 21 comes from apt) ---------------------------------------
ARG GRADLE_VERSION
ARG MAVEN_VERSION
RUN curl -fsSL "https://services.gradle.org/distributions/gradle-${GRADLE_VERSION}-bin.zip" -o /tmp/gradle.zip \
 && unzip -q /tmp/gradle.zip -d /opt \
 && mv "/opt/gradle-${GRADLE_VERSION}" /opt/gradle \
 && rm /tmp/gradle.zip \
 && ln -s /opt/gradle/bin/gradle /usr/local/bin/gradle \
 && curl -fsSL "https://repo1.maven.org/maven2/org/apache/maven/apache-maven/${MAVEN_VERSION}/apache-maven-${MAVEN_VERSION}-bin.tar.gz" \
      | tar -xz -C /opt \
 && mv "/opt/apache-maven-${MAVEN_VERSION}" /opt/maven \
 && ln -s /opt/maven/bin/mvn /usr/local/bin/mvn \
 && java -version && mvn --version

# ---- .NET SDK (writable by the agent user, like RUSTUP_HOME) -------------------------
ARG DOTNET_CHANNEL
RUN curl -fsSL --retry 3 https://dot.net/v1/dotnet-install.sh -o /tmp/dotnet-install.sh \
 && bash /tmp/dotnet-install.sh --channel "${DOTNET_CHANNEL}" --install-dir /usr/local/dotnet --no-path \
 && rm /tmp/dotnet-install.sh \
 && chmod -R a+w /usr/local/dotnet \
 && ln -s /usr/local/dotnet/dotnet /usr/local/bin/dotnet \
 && dotnet --version

# ---- Claude Code CLI ---------------------------------------------------------------
# "latest" is resolved when this layer is built; pass an explicit version
# (or --no-cache) to pick up a newer release.
ARG CLAUDE_CODE_VERSION
RUN npm install -g "@anthropic-ai/claude-code@${CLAUDE_CODE_VERSION}" \
 && npm cache clean --force \
 && rm -rf /root/.npm /root/.claude /root/.claude.json \
 && claude --version

# ---- non-root user `agent` (bypassPermissions refuses to run as root) -----------------
ARG AGENT_UID
ARG AGENT_GID
RUN if [ "${AGENT_UID}" = 0 ]; then echo "AGENT_UID must not be 0" >&2; exit 1; fi \
 && if id -u ubuntu >/dev/null 2>&1; then userdel -r ubuntu 2>/dev/null || userdel ubuntu; fi \
 && other="$(getent passwd "${AGENT_UID}" | cut -d: -f1 || true)" \
 && if [ -n "$other" ]; then userdel "$other"; fi \
 && group="$(getent group "${AGENT_GID}" | cut -d: -f1 || true)" \
 && if [ -z "$group" ]; then groupadd -g "${AGENT_GID}" agent; group=agent; fi \
 && useradd -m -d /home/agent -s /bin/bash -u "${AGENT_UID}" -g "$group" agent \
 && printf '%s\n' \
      'agent ALL=(ALL) NOPASSWD:ALL' \
      'Defaults env_keep += "DEBIAN_FRONTEND LANG LC_ALL JAVA_HOME RUSTUP_HOME"' \
      'Defaults env_keep += "HTTP_PROXY HTTPS_PROXY NO_PROXY http_proxy https_proxy no_proxy"' \
      'Defaults secure_path="/usr/local/cargo/bin:/usr/local/go/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"' \
      > /etc/sudoers.d/agent \
 && chmod 0440 /etc/sudoers.d/agent \
 && visudo -cf /etc/sudoers.d/agent \
 && mkdir -p /work /home/agent/.local/bin /home/agent/.npm-global/bin /home/agent/.cargo/bin /home/agent/go/bin \
 && echo 'prefix=/home/agent/.npm-global' > /home/agent/.npmrc \
 && chown -R agent:"$group" /work /home/agent

USER agent
WORKDIR /work

ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["sleep", "infinity"]
