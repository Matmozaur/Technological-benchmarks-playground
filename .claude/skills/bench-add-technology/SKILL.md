---
name: bench-add-technology
description: Add or edit an agentic_bench technology profile (agentic_dev/technologies/<id>.toml - id, label, neutral hints, optional root setup script, doctor check) for a programming language or stack, verify it with doctor, and decide when the docker/Dockerfile image should be extended instead. Use when the user wants to benchmark a language/runtime/framework that has no profile yet, or a toolchain is missing in the sandbox.
argument-hint: "<technology name, e.g. zig | elixir | swift | deno>"
---

# Add a technology profile

Request: `$ARGUMENTS`

Any string passed to `--tech` already works without a profile. It gets
label = the string, hints = "Implement it in <name>.", no setup, and no
doctor check. Add a profile when the toolchain needs installing, or when
the builder should know factual details about the environment (versions,
package managers).

## 1. Look at the existing profiles first

```bash
cd agentic_dev && ls technologies/ && cat technologies/python.toml technologies/kotlin.toml
```

Match their length and tone. **Fairness is the product.** Hints must be
short, factual and symmetric across technologies.

## 2. Write `technologies/<id>.toml`

The id is the normalised `--tech` string: lower case, `++` → `pp`,
`#` → `sharp`, `+` → `plus`, other symbols slugified. So `C++` becomes
`cpp`, `C#` becomes `csharp` and `Python 3.12` becomes `python-3.12`. The
file name must equal the id.

```toml
id = "zig"                          # must equal the file name
label = "Zig 0.15"                  # human readable, include the major version
hints = """
Implement it in Zig. Zig 0.15 is on PATH as zig. Third-party packages via the
Zig package manager are allowed.
"""
# Optional. Runs as ROOT in each fresh harness container (phase B0) before the delivery's
# own setup.sh; must be idempotent. Builders don't run it: when Claude Code itself runs
# in the image, extend docker/Dockerfile instead (section 4).
setup = '''
set -eu
ZIG_VERSION=0.15.1
if [ ! -x /opt/zig/zig ]; then
  tmp="$(mktemp -d)"
  curl -fsSL --retry 3 -o "$tmp/zig.tar.xz" "https://ziglang.org/download/${ZIG_VERSION}/zig-$(uname -m)-linux-${ZIG_VERSION}.tar.xz"
  mkdir -p /opt/zig && tar -xJf "$tmp/zig.tar.xz" -C /opt/zig --strip-components=1
  rm -rf "$tmp"
fi
ln -sf /opt/zig/zig /usr/local/bin/zig
'''
check = "zig version"               # doctor runs this to verify the toolchain
```

Rules for **hints**: say what is installed and where, which package or
build tools exist, and whether third-party packages are allowed. Leave out
design advice, library or framework recommendations, coding style, test
frameworks and tips that other profiles lack. Two to four lines.

Rules for **setup**:
- Pin versions and check before installing, so a re-run does nothing.
- Use `curl --retry` and verify checksums when the vendor publishes them.
- Keep it fast, because it runs for every build and every QA job.
- Never print secrets.
- Remember that `sandbox.network = "none"` breaks downloads.

Install system packages with `apt-get install -y -qq` (setup runs as root;
set `DEBIAN_FRONTEND=noninteractive`).

## 3. Verify (free)

```bash
cd agentic_dev
python3 -c "from agentic_bench.technologies import load_profile as l; t = l('technologies/<id>.toml'); print(t.id, '|', t.label, '|', t.hints[:80], '| setup:', bool(t.setup), '| check:', t.check)"
python3 -m agentic_bench doctor             # the toolchain checks must be OK
```

To test `setup` + `check` by hand in the image:

```bash
docker run --rm --user root --entrypoint bash agentic-bench:latest -c "$(python3 -c "import tomllib; d = tomllib.load(open('technologies/<id>.toml', 'rb')); print(d.get('setup', '') + chr(10) + d.get('check', ''))")"
```

Run `make test` when you also touched code.

## 4. Profile setup or Dockerfile?

Extend `docker/Dockerfile` (then `make image` and `doctor`) instead of
using `setup` when:

- the install takes more than about 1–2 minutes or downloads hundreds of
  MB, because it is repeated for every job
- runs should work with `sandbox.network = "none"`, or downloads are
  unreliable
- the toolchain is needed in many runs, or by QA tooling as well

Keep image changes **symmetric**. Install toolchains only. Do not pre-fetch
dependencies, caches or templates for one technology, since that hands it
an advantage. Mention the change in `docker/README.md`.

## 5. Finish

Report the new profile, the doctor output and the label. The technology is
now usable with `--tech <id>` in `/bench-run`.
