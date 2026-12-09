# Case Runs and Scoring

This checkout supports agent runs for one case and standalone oracle execution. Commands that run multiple cases remain unavailable.

## 1. Prerequisites

- Python 3.11+
- [uv](https://docs.astral.sh/uv/) for dependencies
- Docker for isolated agent runs

Install dependencies from the repo root:

```bash
uv sync --dev
```

Run CLI commands with `src` on `PYTHONPATH`:

```bash
PYTHONPATH=src uv run aebench --help
PYTHONPATH=src uv run aebench case --help
```

## 2. Workspace Setup

AEBench discovers its workspace by walking up from the current directory until it finds `aebench.toml` or `cases.json`. Run commands from the repo root unless you intentionally want another workspace root.

Initialize a fresh workspace:

```bash
PYTHONPATH=src uv run aebench init
```

This creates the workspace structure and initializes user config at `~/.config/aebench/config.toml`.

## 3. Validate a Case

Validate the case bundle before running or debugging any oracle logic:

```bash
PYTHONPATH=src uv run aebench case validate osdi24_anvil
PYTHONPATH=src uv run aebench case validate cases/osdi24_anvil
```

Expected successful output:

```text
Case bundle is valid: /path/to/AEBench/cases/osdi24_anvil
```

## 4. Run Just the Oracle

To score an already prepared artifact workspace without running an agent:

```bash
PYTHONPATH=src uv run aebench case oracle osdi24_anvil \
  --workspace-dir /path/to/artifact/workspace \
  --output-dir /tmp/aebench-osdi24-anvil-oracle
```

`--workspace-dir` should point at the directory containing the files produced by the artifact setup, build, preparation, and experiments. If omitted, the oracle uses the case directory as the workspace, which is useful only for simple smoke checks.

Expected output shape:

```text
Oracle status: success
Score: 4/4
```

If a phase fails, the remaining phases still run and the score counts every phase that passed. With `--oracle-fail-fast`, later phases remain pending after the first failed phase.

## 5. Run an Agent

On a Chameleon instance, install the project dependencies and build the agent
runtime image:

```bash
uv sync --dev
docker build -t agent-env:latest .
```

The image includes the Codex and Claude Code CLIs. No agent CLI installation is
required on the Chameleon instance.

For a ChatGPT subscription, run `codex login` on your local computer. Copy the
generated auth file to the Chameleon instance:

```bash
scp ~/.codex/auth.json cc@<floating-ip>:~/codex_auth.json
```

On the Chameleon instance:

```bash
mkdir -p ~/.config/aebench
chmod 700 ~/.config/aebench
install -m 600 ~/codex_auth.json ~/.config/aebench/codex_auth.json
rm ~/codex_auth.json
export AEBENCH_CODEX_AUTH_FILE=~/.config/aebench/codex_auth.json

uv run aebench case run asplos24_gaia \
  --agent codex_non_api \
  --model gpt-5.5
```

For a Claude subscription, run `claude setup-token` on your local computer. Copy
the printed token into `~/.config/aebench/claude_oauth_token`; the file must
contain only the token. Restrict access to the file and copy it to the Chameleon
instance:

```bash
chmod 600 ~/.config/aebench/claude_oauth_token
scp ~/.config/aebench/claude_oauth_token cc@<floating-ip>:~/claude_oauth_token
```

On the Chameleon instance:

```bash
mkdir -p ~/.config/aebench
chmod 700 ~/.config/aebench
install -m 600 ~/claude_oauth_token ~/.config/aebench/claude_oauth_token
rm ~/claude_oauth_token
export AEBENCH_CLAUDE_OAUTH_TOKEN_FILE=~/.config/aebench/claude_oauth_token

uv run aebench case run osdi24_kondo \
  --agent claude_non_api \
  --model claude-opus-4-8
```

See [Adding an Agent Harness](add_agent.md) for alternate auth file locations
and credential handling.

To use API keys instead of subscriptions, select `codex` or `claude`:

```bash
export OPENAI_API_KEY=...
uv run aebench case run asplos24_gaia \
  --agent codex \
  --model gpt-5.5

export ANTHROPIC_API_KEY=...
uv run aebench case run osdi24_kondo \
  --agent claude \
  --model claude-opus-4-8
```

The four built-in harnesses are:

| `--agent` | Credential |
| --- | --- |
| `codex` | `OPENAI_API_KEY` or `CODEX_API_KEY` |
| `claude` | `ANTHROPIC_API_KEY` |
| `codex_non_api` | ChatGPT subscription auth file |
| `claude_non_api` | Claude subscription OAuth token |

AEBench passes `--model` to the selected CLI. The examples above use the models
tested with this implementation. Use a case ID from `cases.json` and a model
available to the selected account.

The command prints the run output directory before it starts the agent. It
prints the case status and oracle score after the run finishes.

If a case manifest sets `[run.artifact_requirements] host_docker = true`, add
`--allow-host-docker` to its `aebench case run` command. This mounts the host
Docker socket and gives the agent control of the Chameleon instance's Docker
daemon. Cases with only `docker = true` need no option: they get a Docker daemon
of their own.

If a case sets `[run.runtime] mode = "local"`, add `--allow-unsafe-local`.
This runs agent commands directly on the Chameleon instance. Use either option
only on a disposable instance.

## 6. Record the Agent's Commands

`aebench case monitor` takes the same options as `case run` and additionally
records every shell the agent starts:

```bash
uv run aebench case monitor osdi24_kondo \
  --agent codex_non_api \
  --model gpt-5.5
```

It prints where the trace landed and how many commands reached the broker:

```text
Command trace: /home/cc/.cache/aebench/case-runs/osdi24_kondo/monitor/9f2c1ab4/commands.jsonl
Commands recorded: 148
```

Requirements and caveats:

- Rebuild the agent image first (`docker build -t agent-env:latest .`).
  The image carries the shim; an older image fails the run with a message
  saying so rather than running unmonitored.
- The case must use `runtime.mode = "docker"`.
- A low command count is meaningful: the trace holds one record per shell
  invocation, so an agent CLI that reuses a single shell produces few records.
  See `docs/architecture/runtime.md` for the full coverage limits.
- Pass `--socket-dir` if the default socket location is unusable. The path must
  be short, since a unix socket path cannot exceed 107 bytes.

### Workdir snapshots

`--workdir-snapshots` additionally takes a btrfs snapshot of the whole
workspace before every tool call the agent makes (Claude Code agents only:
`claude`, `claude_non_api`). Set up a btrfs filesystem once, as root:

```bash
sudo apt install btrfs-progs
sudo scripts/setup_btrfs_workspace_root.sh /data/btrfs-workspaces.img 100G /mnt/btrfs "$USER"
export AEBENCH_BTRFS_WORKSPACE_ROOT=/mnt/btrfs/workspaces
```

A case that uses Docker sees the workspace at its host path, so pick a root
whose name does not give the benchmark away.

Then:

```bash
uv run aebench case monitor osdi24_kondo --agent claude --model claude-opus-5-5 \
  --workdir-snapshots
```

```text
Workdir snapshots: 214 taken (212 before tool calls, 0 failed, final ok) in /mnt/btrfs/workspaces/osdi24_kondo-3f9a1c2e/snapshots (.../monitor/9f2c1ab4/workdir_snapshots.jsonl)
```

- Snapshot `000000` is the workspace before the agent starts, each tool call
  gets one before it runs, and the last is taken after the agent exits. Each
  line of `workdir_snapshots.jsonl` maps a snapshot number to the
  `tool_use_id` and tool name it preceded, matching the Claude transcript.
- A snapshot that cannot be taken stops the agent: no tool runs unsnapshotted,
  and the run ends in an error.
- The workspace and its snapshots are kept after the run, even with
  `--cleanup-workspace`. Plain `rm -r` cannot remove read-only snapshots; use
  `sudo btrfs subvolume delete <snapshots>/* <workspace>`.


### File events

`aebench case monitor` also records the container's file opens, program runs
and process forks with eBPF, from a recorder container next to the agent's
(never inside it). The events land in `file_events.raw.tsv` in the monitor
directory, and the run prints how many were recorded and lost.

- `--file-events filtered` (default) drops pseudo-files, system-library reads and
  a process's repeated opens for reading in the kernel; `all` keeps every event;
  `off` records none.
- The recorder needs privileged containers and builds its own image on first use.
  If it cannot start, the run continues without file events.
- The record's format and what each mode drops: `docs/architecture/records.md`.

## 7. Unavailable Runner Commands

The CLI accepts these commands but reports that they are unavailable:

```bash
PYTHONPATH=src uv run aebench run
PYTHONPATH=src uv run aebench case export osdi24_anvil --output /tmp/tasks.jsonl
PYTHONPATH=src uv run aebench case summarize /tmp/case-output --output-dir /tmp/summary
PYTHONPATH=src uv run aebench runtime run --input-file /tmp/tasks.jsonl
```

They exit with messages such as:

```text
benchmark runner is unavailable in this checkout
case export is unavailable in this checkout
case summarize is unavailable in this checkout
runtime run is unavailable in this checkout
```

## 8. How Scoring Works

Each case declares an `expected_score` in `case.toml`, usually `4`, one point per phase:

- **4/4**: full reproduction
- **3/4**: partial; usually means experiment runs failed
- **2/4**: build succeeded but benchmark prep failed
- **1/4**: only environment setup passed
- **0/4**: no phase passed

The four standard phases are:

- `env_setup`
- `artifact_build`
- `benchmark_prep`
- `experiment_runs`

## 9. Configuration

### Environment variables

```bash
export AEBENCH_DEFAULT_DOCKER_IMAGE=my-registry/my-image:latest
export AEBENCH_PRESERVE_FAILED_WORKSPACE=true
export AEBENCH_EPHEMERAL_WORKSPACE_ROOT=/fast-ssd/workspaces
export AEBENCH_COMMAND_SOCKET_ROOT=/tmp/run-sockets
```

`AEBENCH_EPHEMERAL_WORKSPACE_ROOT` is where each run's workspace is created
(default `/tmp/workspaces`, as `<root>/<random>/<upstream repository name>`). A
case that uses Docker sees this path, so keep its name neutral.

`AEBENCH_COMMAND_SOCKET_ROOT` is where `aebench case monitor` allocates its
per-run command socket. Keep it short: a unix socket path cannot exceed 107
bytes, and the run fails with that message rather than binding a truncated
path.

Select the harness and model explicitly with `--agent` and `--model` for every run.

### User config

Create `~/.config/aebench/config.toml`:

```toml
[logging]
level = "info"
```

### Workspace config

`aebench.toml` in the project root:

```toml
[cache.git]
root = "~/.cache/aebench/git"
max_size_bytes = 10_737_418_240  # 10 GB
```

## 10. Debugging

**Validate the case bundle first:**

```bash
PYTHONPATH=src uv run aebench case validate osdi24_anvil
```

**Run the oracle with an explicit artifact workspace:**

```bash
PYTHONPATH=src uv run aebench case oracle osdi24_anvil \
  --workspace-dir /path/to/artifact/workspace \
  --output-dir /tmp/aebench-oracle-check
```

**Inspect the oracle output directory:**

```bash
find /tmp/aebench-oracle-check -maxdepth 2 -type f -print
```
