# Agent Trace Viewer

AEBench can export a completed Codex or Claude Code run as a static website.
The viewer shows the prompt, agent events, tool calls, command output, run
details, and oracle results.

![AEBench agent trace viewer](https://github.com/user-attachments/assets/35b2583d-3df7-4c36-876f-0fe81918009b)

## Export a Run

When `aebench case run` starts, it prints the directory where it will save the
run data. `aebench case monitor` prints the same directory:

```text
Output: /home/cc/.cache/aebench/case-runs/osdi24_kondo/2026-08-06_04-41-59_094599
```

After the case finishes, pass this directory to `aebench trace export`:

```bash
uv run aebench trace export \
  /home/cc/.cache/aebench/case-runs/osdi24_kondo/2026-08-06_04-41-59_094599 \
  --output-dir /tmp/aebench-traces

uv run aebench trace serve /tmp/aebench-traces --port 8766
```

Open `http://127.0.0.1:8766`. Export more run directories to
`/tmp/aebench-traces` to add them to the same site.

## Watch a Run Live

`aebench trace follow` prints a short line per agent event of the newest run
under the case-runs directory as it happens, and moves on to each run started
after it. Pass a run directory to follow that run instead.

`aebench console` shows the same events full screen, in the current terminal:

```text
╭──────────────────────────────────────────────────────────────╮
│ aebench> case monitor osdi24_kondo --agent claude_non_api    │
│          --model claude-opus-5-5                             │
╰──────────────────────────────────────────────────────────────╯
 osdi24_kondo · claude_non_api · running 06:12 · 41 commands · 7 snapshots
 03:24:54 aebench  Output: ~/.cache/aebench/case-runs/osdi24_kondo/...
 03:25:14 shell    cat README.md
 03:31:40 error    exit 1: make verify-all
```

Type any `aebench` command at the prompt and press Enter. The command runs in
the background, so the prompt is free at once, and its output appears in the
timeline as `aebench` lines, between the agent's events. The status line shows
the followed run's case, elapsed time, and, for `case monitor`, the commands and
snapshots recorded so far. Keys:

* Enter runs the command; Up and Down walk through earlier commands, which are
  kept in `~/.cache/aebench/console/history`.
* Ctrl-C interrupts the newest command still running. With none running, a
  second Ctrl-C quits.
* Ctrl-Q quits; while commands run, it asks for a second Ctrl-Q, which also
  interrupts them.

## View Traces From a Chameleon Instance

Run the export command above on the Chameleon instance. Then start the viewer
there:

```bash
uv run aebench trace serve /tmp/aebench-traces --port 8766
```

On your local computer, open an SSH tunnel to the Chameleon instance:

```bash
ssh -N -L 8766:127.0.0.1:8766 cc@<floating-ip>
```

Keep this command running. Open `http://127.0.0.1:8766` on your local computer.

## Input Files

If the run contains oracle re-evaluations, the viewer uses the latest
`oracle-evaluations/*/evaluation.json` result as the current score.

The exporter reads these files from the run output directory:

- `runner_output.log`
- `result.jsonl`
- `case_result.json`
- `aebench_prompt_<case-id>.md`, when present

The runner adds a UTC timestamp to each line in `runner_output.log`. The
exporter uses this timestamp when an agent event has no timestamp.

The exporter removes values from environment variables whose names contain
`KEY`, `TOKEN`, or `SECRET`. Review the exported files before publishing them.

This only removes secret values present in the environment on the computer
running the export. It does not guarantee that credentials from another
computer or an earlier run are removed.

## View Shared Trajectories

The [shared trajectory repository](https://github.com/AEBench/aebench_eval_traj)
stores each run under `<case>/<run-number>/run`. Export that `run` directory:

```bash
git clone https://github.com/AEBench/aebench_eval_traj.git

uv run aebench trace export aebench_eval_traj/asplos24_gaia/3/run \
  --output-dir /tmp/aebench-traces

uv run aebench trace serve /tmp/aebench-traces --port 8766
```

The viewer shows the agent transcript saved by `case monitor`, including its
tool calls and results. The separate `monitor/commands.jsonl` and captured
streams remain in the shared repository; the viewer does not display them.
