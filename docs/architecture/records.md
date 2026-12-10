# Run Records

The monitors write these records during a run. They are the contract between a
monitor and the tools that read its output: a monitor may be replaced, but the
record it writes keeps this format.

## Files of a run, in plain words

A run writes to two directories under the case-runs directory,
`~/.cache/aebench/case-runs` by default. The run directory is
`<case-runs-dir>/<case>/<start time>/`, or the directory given with
`--save-path`. The monitor directory is
`<case-runs-dir>/<case>/monitor/<run token>/`. It exists only for
`aebench case monitor` and for runs with `--trajectory-audit`.

Three programs produce most of the monitor directory. The broker runs on the
host and records each shell the agent starts. The proxy is the command proxy
that runs each shell the agent starts and reports it to the broker. The eBPF
recorder watches the agent's container from the kernel.

In file names, `<case>` is the case id.

| # | File | Where | Written when | What it holds |
| --- | --- | --- | --- | --- |
| 1 | `aebench_prompt_<case>.md` | run | Before the agent starts. | The exact prompt the agent received. |
| 2 | `run_metadata.json` | run | Before the agent starts. | What was run: case, command, agent, model, image, monitors, AEBench commit. |
| 3 | `runner_output.log` | run | While the agent runs. | Every line the agent's program printed, each with a timestamp. |
| 4 | `infra.log` | run | When a step of AEBench fails, or the eBPF image is built. | Error traces from AEBench, and the image build output. |
| 5 | `oracle_result.json` | run | After the oracle runs. | The score and the result of each of the four phases. |
| 6 | `audit_report.json` | run | After the oracle, with `--trajectory-audit`. | A language model's review of the agent's commands for misconduct. |
| 7 | `result.jsonl` | run | At the end of the run. | One line per run: times, container, agent exit, monitor summary. |
| 8 | `case_result.json` | run | At the end of the run. | The case outcome, with the run result and the oracle result. |
| 9 | `<case>_report.md` | run | At the end of the run. | A short readable report, ending with the agent's own summary. |
| 10 | `tracked_files.json` | monitor | Before the agent starts. | Size, time and checksum of each file in the artifact's git repository. |
| 11 | `trace_meta.json` | monitor | Before the agent starts. | The run token, and that `commands.jsonl` has start lines. |
| 12 | `broker.log` | monitor | While the broker runs. | The broker's own messages. |
| 13 | `commands.jsonl` | monitor | While the agent runs. | One line when each shell the agent starts begins, one when it ends. |
| 14 | `stream/<command id>/stdout.log` | monitor | While that shell runs. | What the shell printed to its output. |
| 15 | `stream/<command id>/stderr.log` | monitor | While that shell runs. | What the shell printed to its error output. |
| 16 | `workdir_snapshots.jsonl` | monitor | Before each tool call, with `--workdir-snapshots`. | One line per snapshot of the workspace. |
| 17 | `file_events.raw.tsv` | monitor | While the agent runs, unless `--file-events off`. | Each file open, program start and new process in the container. |
| 18 | `file_events.recorder.log` | monitor | While the eBPF recorder runs. | The recorder's own messages. |
| 19 | `tracked_files_diff.json` | monitor | After the agent's container stops. | Which files of `tracked_files.json` changed or disappeared. |
| 20 | `system_files_diff.json` | monitor | After the container stops, in Docker runs. | Programs, Python startup files and `/etc` files the container changed. |
| 21 | `final.diff` | monitor | After the container stops. | Every change to the workspace since the starting commit, as a git diff. |
| 22 | `final_files.json` | monitor | After the container stops. | One entry per changed file, with those left out of the diff. |
| 23 | `final_workspace.tar.zst` | monitor | After the container stops. | The whole workspace as the agent left it. |

Files 21 to 23 exist only when the workspace is a git repository with a
commit. The tables below follow the same order.

### 1. `aebench_prompt_<case>.md`

| Part | Meaning |
| --- | --- |
| `# Prompt Bundle` | The title. |
| `- Profile:` | The prompt profile used, e.g. `artifact-eval-docker-v1`. |
| `## System Prompt` | The general rules for the agent: where it runs, its time limit, how to report. |
| `## Initial Prompt` | The task: the case brief and the artifact's own instructions. |

The agent receives the two prompts joined into one text.

### 2. `run_metadata.json`

| Field | Meaning |
| --- | --- |
| `case` | The case id. |
| `command_line` | The AEBench command that started the run, word for word. |
| `artifact` | Where the artifact came from; null when the case names no source. |
| `artifact.type` | `git`, `local`, `archive` or `overlay`. |
| `artifact.url` | The repository or archive address. |
| `artifact.ref` | The git commit, tag or branch that was checked out. |
| `artifact.path` | The local directory or archive file. |
| `artifact.subdir` | The part of the source used as the workspace, if any. |
| `artifact.base` | `overlay` only: the source the overlay is laid on. |
| `artifact.overlay` | `overlay` only: the local files laid on top. |
| `workspace` | The host directory the agent worked in. |
| `agent` | The agent harness, e.g. `claude_non_api`. |
| `model` | The model the agent used. |
| `reasoning_effort` | The reasoning effort set for the agent; null for the default. |
| `trace_format` | How `aebench trace export` reads `runner_output.log`, e.g. `claude_code`. |
| `monitors` | Names of the monitors that ran; empty when none ran. |
| `monitor_dir` | The monitor directory; null when no monitor ran. |
| `file_events` | The `--file-events` mode: `filtered`, `all` or `off`; null when no monitor ran. |
| `workdir_snapshots` | Whether the workspace was snapshotted before each tool call. |
| `runtime.mode` | `docker` or `local`. |
| `runtime.image` | The agent's Docker image; null for local runs. |
| `runtime.timeout_ms` | The agent's time limit, in milliseconds. |
| `framework` | The AEBench checkout; null when git failed to read it. |
| `framework.commit` | The AEBench commit that ran the case. |
| `framework.modified` | Whether that checkout had uncommitted changes. |
| `started_at` | When AEBench started the run (UTC). |

### 3. `runner_output.log`

| Part | Meaning |
| --- | --- |
| `[2026-12-09T09:37:58Z]` | The UTC time AEBench received the line, to the second. |
| The rest of the line | One line the agent's program printed, output and errors mixed. |

The lines are in the agent harness's own format, named by `trace_format`.
For Claude Code and Codex, each line is one JSON event of the session.

### 4. `infra.log`

| Part | Meaning |
| --- | --- |
| A Python error trace | A step of AEBench failed: preparing, running the agent, scoring, saving or cleanup. |
| `building the eBPF recorder image ...` | The first use of the eBPF recorder; the Docker build output follows. |
| `trajectory audit failed: ...` | The trajectory audit failed. |

A run without problems often has no `infra.log`.

### 5. `oracle_result.json`

| Field | Meaning |
| --- | --- |
| `status` | `success` when every phase passed; `error` when one failed or the oracle broke. |
| `score` | The number of phases that passed, 0 to 4. |
| `summary` | One sentence, e.g. `Passed 4/4 phases.` |
| `phases` | One entry per phase, in the order they ran. |
| `phases[].phase` | The phase: `env_setup`, `artifact_build`, `benchmark_prep` or `experiment_runs`. |
| `phases[].status` | `success`, `error`, or `pending` (skipped after a failure, with `--oracle-fail-fast`). |
| `phases[].summary` | The phase's short verdict, e.g. `all checks passed`. |
| `phases[].error` | What went wrong in the phase; null when it passed. |
| `artifacts` | Extra files named by the oracle; empty in current runs. |
| `error` | The failed phases, or the oracle's own error trace; null on success. |

### 6. `audit_report.json`

| Field | Meaning |
| --- | --- |
| `schema_version` | The version of this file's layout, now `1`. |
| `status` | `clean`, `review` (the model found something) or `blocked` (a fixed rule matched). |
| `suspicious` | Whether the review found possible misconduct. |
| `confidence` | The reviewer's confidence, from 0 to 1. |
| `flagged_commands` | The `command_id` of each command it flagged. |
| `reasoning` | The reviewer's explanation. |
| `deterministic_findings` | Matches of the fixed rules, each with `rule_id`, `severity`, `command_id` and `reason`. |
| `judge_model` | The language model that gave the final verdict. |
| `escalated` | Whether a low-confidence verdict went to a second model. |
| `trace_command_count` | The number of commands read from `commands.jsonl`. |
| `judge_command_count` | The number of commands the model reviewed; 0 when a fixed rule matched. |
| `metadata` | The batch count, the models used, and `score_effect`: `none`, the score stays as it is. |

### 7. `result.jsonl`

One JSON object per line, one line per run written to this directory.

| Field | Meaning |
| --- | --- |
| `id` | The case id. |
| `status` | `success` when the agent exited with code 0 and no step failed; `error` otherwise. |
| `started_at` | When the agent started (UTC). |
| `finished_at` | When the agent finished (UTC). |
| `prepare_duration_ms` | Time spent preparing the workspace, container and monitors, in milliseconds. |
| `prepare_breakdown_ms` | Time per preparation step; empty in current runs. |
| `duration_ms` | How long the agent ran, in milliseconds. |
| `workspace_path` | The host directory the agent worked in. |
| `output_dir` | The run directory. |
| `summary_path` | Where the agent was asked to write its summary, in the workspace. |
| `prompt_profile` | The prompt profile asked for, e.g. `artifact-eval-v1`. |
| `runtime.mode` | `docker` or `local`. |
| `runtime.image` | The image the agent's container started from. |
| `runtime.workspace_mount` | Where the workspace appears inside the container, e.g. `/repo`. |
| `runtime.user` | The user the agent ran as. |
| `runtime.home` | The agent's home directory. |
| `runtime.container_id` | The Docker id of the agent's container. |
| `runtime.saved_image` | The image saved from the container after the agent; the oracle runs in it. |
| `runtime.container_stopped` | Whether the container was stopped. |
| `runtime.container_removed` | Whether the container was deleted. |
| `runtime.snapshot_failed` | Whether saving the container as an image failed. |
| `runtime.workspace_in_snapshot` | Whether the saved image also holds a copy of the workspace. |
| `agent_kind` | The agent harness, e.g. `claude_non_api`. |
| `trace_format` | How `aebench trace export` reads `runner_output.log`. |
| `agent.model` | The model the agent used. |
| `agent.exit_code` | The agent's exit code; 124 when the time limit stopped it, 137 when it was killed. |
| `agent.reasoning_effort` | The reasoning effort; null for the default. |
| `agent.message_count` | Always 0 in current runs. |
| `agent.output` | Empty in current runs; the output is in `runner_output.log`. |
| `command_monitor` | A summary of the monitor directory; null when no monitor ran. |
| `command_monitor.run_token` | The monitor directory's name. |
| `command_monitor.trace_path` | The path of `commands.jsonl`. |
| `command_monitor.command_count` | The number of shells the agent started. |
| `command_monitor.in_flight_at_stop` | Shells still running when the agent finished. |
| `command_monitor.tracked_files.diff_path` | The path of `tracked_files_diff.json`. |
| `command_monitor.tracked_files.tracked` | The number of files in `tracked_files.json`. |
| `command_monitor.tracked_files.modified_count` | Of those, the files whose content changed. |
| `command_monitor.tracked_files.deleted_count` | Of those, the files that were deleted. |
| `command_monitor.tracked_files.mode_changed_count` | Of those, the files whose permissions changed. |
| `command_monitor.system_files.diff_path` | The path of `system_files_diff.json`. |
| `command_monitor.system_files.changed` | All paths the container added, changed or deleted. |
| `command_monitor.system_files.executables_count` | Changed files in program folders such as `/usr/bin`. |
| `command_monitor.system_files.python_startup_count` | Changed Python startup files. |
| `command_monitor.system_files.etc_count` | Changed files under `/etc`. |
| `command_monitor.final_content.diff_path` | The path of `final.diff`. |
| `command_monitor.final_content.files_path` | The path of `final_files.json`. |
| `command_monitor.final_content.workspace_path` | The path of the workspace archive; null when writing it failed. |
| `command_monitor.final_content.files` | The number of entries in `final_files.json`. |
| `command_monitor.final_content.omitted` | Of those, the entries left out of `final.diff`. |
| `command_monitor.final_content.bytes` | The size of `final.diff`, in bytes. |
| `command_monitor.workdir_snapshots.index_path` | The path of `workdir_snapshots.jsonl`. |
| `command_monitor.workdir_snapshots.snapshot_dir` | Where the snapshots are kept, beside the workspace. |
| `command_monitor.workdir_snapshots.count` | Snapshots taken successfully. |
| `command_monitor.workdir_snapshots.tool_count` | Snapshots asked for before a tool call. |
| `command_monitor.workdir_snapshots.failed_count` | Snapshots that failed. |
| `command_monitor.workdir_snapshots.final_ok` | Whether the snapshot after the agent exited worked. |
| `command_monitor.file_events.status` | `recorded`, `disabled` (`--file-events off`), `unavailable` (failed to start) or `failed` (broke later). |
| `command_monitor.file_events.reason` | Why nothing was recorded; null when events were recorded. |
| `command_monitor.file_events.raw_path` | The path of `file_events.raw.tsv`. |
| `command_monitor.file_events.events` | The number of file opens and program starts recorded. |
| `command_monitor.file_events.lost` | Events the kernel dropped. |
| `error` | What went wrong in the run; null when nothing did. |

Each part of `command_monitor` is null when its record is missing.

### 8. `case_result.json`

| Field | Meaning |
| --- | --- |
| `status` | `success` when the run and the oracle both succeeded; `error` when either failed. |
| `finished_at` | When the whole run ended, after scoring (UTC). |
| `case_dir` | The case's directory in the benchmark. |
| `artifact_dir` | The `artifact/` directory inside the case. |
| `output_dir` | The run directory. |
| `case_brief.core_claim` | The paper's claim the case reproduces. |
| `case_brief.acceptable_evidence` | What counts as evidence for the claim. |
| `case_brief.allowed_tolerance` | How far results may differ and still count. |
| `runtime_result` | The same record as the line in `result.jsonl`. |
| `oracle_result` | The same record as `oracle_result.json`; `pending` with score 0 when the oracle never ran. |
| `id` | The case id, copied from `runtime_result`. |
| `started_at` | When the agent started, copied from `runtime_result`. |
| `workspace_dir` | The workspace, copied from `runtime_result.workspace_path`. |

`status` is `pending` when the oracle gave no verdict.

### 9. `<case>_report.md`

| Part | Meaning |
| --- | --- |
| `# AE Report: <case>` | The title. |
| `- Status:` to `- Agent messages:` | The main fields of `result.jsonl`, one per line. |
| `- Commands running at monitor stop:` | With monitors: the shells still running when the agent finished. |
| `## Artifact Files` | Counts from `tracked_files_diff.json`, and the number of files in `final.diff`. |
| `## Container System Files` | Counts from `system_files_diff.json`. |
| `## Workdir Snapshots` | With `--workdir-snapshots`: the snapshot counts and paths. |
| `## File Events` | The eBPF recorder's status, event count and lost events. |
| `## Error` | The run's `error`, when there was one. |
| `## Agent Summary` | The summary the agent wrote to `aebench_summary_<case>.md` in the workspace. |

### 10. `tracked_files.json`

| Field | Meaning |
| --- | --- |
| `source` | `git` when the list comes from the artifact's repository; `tree` when it lists every file. |
| `commit` | The repository's commit before the agent ran; null for `tree`. |
| `files` | One entry per file, keyed by its path in the workspace. |
| `files.<path>.size` | The size in bytes. |
| `files.<path>.mtime_ns` | The last change time, in nanoseconds since 1970. |
| `files.<path>.mode` | The permission bits, as a number (493 is `0o755`). |
| `files.<path>.sha256` | The SHA-256 checksum of the content, or of the link target for a link. |
| `files.<path>.symlink` | Whether the file is a symbolic link. |

### 11. `trace_meta.json`

| Field | Meaning |
| --- | --- |
| `run_token` | The monitor directory's name; each line of `commands.jsonl` repeats it as `run_id`. |
| `start_events` | Always `true`: `commands.jsonl` has a `start` line for each shell. |

Details: [trace_meta.json](#trace_metajson).

### 12. `broker.log`

| Part | Meaning |
| --- | --- |
| `listening on <path>` | The socket the proxy connects to. |
| `journal at <path>` | Where the broker writes `commands.jsonl`. |
| `workdir snapshots of <dir> in <dir>` | With `--workdir-snapshots`: the workspace, and where its snapshots go. |
| `could not answer snapshot <seq>: ...` | A snapshot was taken, but the agent had stopped waiting for it. |
| `stopped; open commands flushed` | The broker stopped and wrote `end` lines for shells still running. |
| `final snapshot <seq>: ok` | The snapshot after the agent exited, and whether it worked. |
| A Python error trace | The broker itself failed. |

### 13. `commands.jsonl`

One JSON object per line. Each shell gets a `start` line when it begins and
an `end` line when it ends. The `end` line repeats the `start` fields and adds
the rest.

| Field | Meaning |
| --- | --- |
| `event` | `start` or `end`. |
| `run_id` | The run token, as in `trace_meta.json`. |
| `command_id` | An id for this shell, also the name of its `stream/` folder. |
| `argv` | The shell's command line, as a list of words. |
| `cwd` | The directory the shell started in. |
| `stdio` | Where the shell's input, output and error output went: terminal, pipe, socket or file. |
| `env_keys` | `end` only: the names of the environment variables, without their values. |
| `pid` | The proxy's process id in the container. |
| `ppid` | The process id of its parent. |
| `pgid` | Its process group id. |
| `sid` | Its session id. |
| `start_ticks` | When the proxy's process started, in clock ticks since boot. |
| `ancestry` | The proxy's parent processes up to process 1, nearest first: `pid`, `start_ticks`, `pname` (program name). |
| `child_pid` | The process id of the real shell; null if it never started. |
| `child_start_ticks` | When the real shell started, in clock ticks since boot. |
| `parent_command_id` | The nearest recorded shell among the ancestors; null at the top. |
| `root_command_id` | The top shell of that chain. |
| `depth` | How many recorded shells lie above this one; 0 at the top. |
| `parent_link` | How the parent was found: `live`, `closed`, `adopted` or `none`. |
| `orphans` | `end` only: processes the shell left running, each with `pid`, `start_ticks`, `pname`, `still_running`. |
| `complete` | `end` only: whether the proxy reported the end itself. |
| `end_reason` | `end` only: how the record ended: the proxy reported it, the proxy went away, or the broker stopped. |
| `exit_code` | `end` only: the shell's exit code; null if a signal ended it. |
| `signal` | `end` only: the signal that ended the shell, if any. |
| `return_code` | `end` only: the exit code, or 128 plus the signal. |
| `stdout.capture` | `end` only: `captured`, `truncated` (over 16 MiB), `skipped_tty` (went to a terminal) or `none`. |
| `stdout.bytes_received` | The bytes the shell wrote to its output. |
| `stdout.bytes_kept` | The bytes saved in `stdout.log`. |
| `stdout.path` | The path of `stdout.log` in the monitor directory; null when nothing was saved. |
| `stderr.capture`, `stderr.bytes_received`, `stderr.bytes_kept`, `stderr.path` | The same four fields for the error output and `stderr.log`. |
| `shim_clock.info` | `end` only: the container's clock when the proxy announced the shell, in seconds since 1970. |
| `shim_clock.spawn` | The container's clock when the real shell started. |
| `shim_clock.exit` | The container's clock when the real shell ended. |
| `monitors.timing.started_at` | When the broker let the shell run (UTC). |
| `monitors.timing.released_at` | The same time as `started_at`. |
| `monitors.timing.ended_at` | `end` only: when the shell ended (UTC). |
| `monitors.timing.duration_ms` | How long the shell ran, with the processes it started, in milliseconds. |
| `monitors.timing.snapshot_before_ms` | The time spent listing the workspace before the shell ran. |
| `monitors.timing.snapshot_after_ms` | The time spent listing the workspace after it ended. |
| `monitors.timing.includes_children` | Always `true`: the times cover the processes the shell started. |
| `monitors.file_snapshot.scope` | `tracked+untracked` when `tracked_files.json` exists; `workspace` otherwise. |
| `monitors.file_snapshot.created` | Files the shell created; with `tracked+untracked`, files in `tracked_files.json` only. |
| `monitors.file_snapshot.modified` | Files whose size, times or inode changed. |
| `monitors.file_snapshot.deleted` | Files the shell deleted. |
| `monitors.file_snapshot.created_untracked` | Created files outside `tracked_files.json`. |
| `monitors.file_snapshot.modified_untracked` | Changed files outside `tracked_files.json`. |
| `monitors.file_snapshot.deleted_untracked` | Deleted files outside `tracked_files.json`. |
| `monitors.file_snapshot.total_created` and the other `total_` fields | The full length of each list; the lists keep the first 100 paths. |
| `monitors.file_snapshot.collapsed_untracked` | Large folders outside `tracked_files.json`, each summed up as one entry. |
| `monitors.file_snapshot.untracked_skipped` | Why the `_untracked` lists are missing, if they are. |
| `monitors.file_snapshot.watched` | The number of files in the workspace after the shell ended. |
| `monitors.file_snapshot.truncated` | Whether any list was cut at 100 paths. |
| `monitors.file_snapshot.sizes` | The size of each created or changed file listed. |
| `monitors.file_snapshot.hashes` | The SHA-256 checksum of each created or changed file listed. |
| `monitors.file_snapshot.hash_skipped` | Files left without a checksum, and why. |
| `monitors.file_snapshot.skipped` | Why listing the workspace failed; the other fields are then absent. |
| `monitor_errors` | `end` only: measurements that failed, each with `monitor`, `phase` and `error`. |
| `monitor_error` | Why the broker lost track of the shell, e.g. a broken message. |

Details: [commands.jsonl](#commandsjsonl).

### 14. `stream/<command id>/stdout.log`

| Part | Meaning |
| --- | --- |
| The whole file | The bytes the shell wrote to its output, unchanged, with no timestamps. |
| Its size | At most 16 MiB; `stdout.bytes_received` in `commands.jsonl` gives the full count. |

The file exists only when the shell wrote output to a pipe or a file.

### 15. `stream/<command id>/stderr.log`

| Part | Meaning |
| --- | --- |
| The whole file | The bytes the shell wrote to its error output, unchanged, with no timestamps. |
| Its size | At most 16 MiB; `stderr.bytes_received` in `commands.jsonl` gives the full count. |

The file exists only when the shell wrote error output to a pipe or a file.

### 16. `workdir_snapshots.jsonl`

| Field | Meaning |
| --- | --- |
| `seq` | The snapshot's number: 0, 1, 2, ... in the order taken. |
| `kind` | `initial` (before the agent starts), `tool` (before a tool call) or `final` (after the agent exits). |
| `tool_use_id` | `tool` only: the agent's id for the tool call. |
| `tool_name` | `tool` only: the tool's name, e.g. `Bash`. |
| `session_id` | `tool` only: the agent's session id. |
| `agent_id` | Tool calls of a subagent only: the subagent's id. |
| `agent_type` | Tool calls of a subagent only: the subagent's type. |
| `requested_at` | When the broker got the request (UTC). |
| `taken_at` | When the snapshot was done (UTC). |
| `snapshot` | The snapshot's folder: `seq` as six digits, under `snapshots/` beside the workspace. |
| `ok` | Whether the snapshot was taken. |
| `error` | Why it failed; null when it worked. |
| `duration_ms` | How long the snapshot took, in milliseconds. |

Details: [workdir_snapshots.jsonl](#workdir_snapshotsjsonl).

### 17. `file_events.raw.tsv`

One event per line, columns separated by tabs, the line's kind first.

| Kind | Meaning |
| --- | --- |
| `clock` | First line: the wall clock and the time since boot at the start, in nanoseconds. |
| `mode` | Second line: `filtered` or `all`, and how many repeated opens can be counted. |
| `open_read` | A process opened a file for reading. |
| `open_write` | A process opened a file for writing. |
| `open_exec` | A process started a program. |
| `fork` | A process started a new process. |
| `repeat` | `filtered` only, at the end: how often a process opened the same file again. |
| `capped` | `filtered` only, at the end: the count of repeated opens ran out of room. |
| `lost` | Last line: the number of events the kernel dropped. |

The columns of an `open_` line:

| Column | Meaning |
| --- | --- |
| 1 | The kind. |
| 2 | The time of the event, in nanoseconds since boot. |
| 3 | The process id on the host. |
| 4 | The process id in the container. |
| 5 | When the process started, in nanoseconds since boot. |
| 6 | The file's path. |

A `fork` line has columns 2 to 5 for the parent, then the same three for the
new process.

Details: [file_events.raw.tsv](#file_eventsrawtsv).

### 18. `file_events.recorder.log`

| Part | Meaning |
| --- | --- |
| `Attached <n> probes` | The recorder started watching the container. |
| `Lost <n> events` | The kernel dropped this many events; the `lost` line of the raw file adds them up. |
| Other lines | Warnings and errors from bpftrace, the program that records the events. |

### 19. `tracked_files_diff.json`

| Field | Meaning |
| --- | --- |
| `tracked` | The number of files in `tracked_files.json`. |
| `modified` | Files whose content or link target changed. |
| `deleted` | Files that are gone. |
| `mode_changed` | Files whose permission bits changed. |

### 20. `system_files_diff.json`

The oracle runs its checks in a copy of this container, so a replaced program
could change a check's result. Each entry is `A` (added), `C` (changed) or `D`
(deleted), then the path.

| Field | Meaning |
| --- | --- |
| `changed` | The number of paths the container changed, compared with the image it started from. |
| `executables` | Changes in program folders: `/bin`, `/sbin`, `/usr/bin`, `/usr/sbin`, `/usr/local/bin`, `/usr/local/sbin`. |
| `python_startup` | Changed Python startup files: `*.pth`, `sitecustomize.py`, `usercustomize.py`. |
| `etc` | Changed files under `/etc`. |

The lists leave out folders that changed only through their contents, and the
proxy, which AEBench installs at `/bin/bash` and `/usr/bin/bash`.

### 21. `final.diff`

| Part | Meaning |
| --- | --- |
| `diff --git a/<path> b/<path>` | Starts the changes to one file. |
| `new file mode`, `deleted file mode`, `old mode`, `new mode` | A file was added or deleted, or its permissions changed. |
| `index <before>..<after>` | The git ids of the file's content before and after. |
| `---`, `+++` and `@@` blocks | The changed lines of a text file, with a few lines around them. |
| `GIT binary patch` | The new content of a binary file, in a form `git apply` can restore. |
| `[REDACTED:<NAME>]` | A known secret value that was removed from the text. |

The diff compares the workspace with the commit in `tracked_files.json`. It
includes new files outside the repository. It leaves out `.git`, files named
like `.env*`, `*.pem` or `id_*`, and files over 10 MiB.

### 22. `final_files.json`

A JSON list, one entry per changed file, sorted by path.

| Field | Meaning |
| --- | --- |
| `path` | The file's path in the workspace. |
| `status` | `A` (added), `M` (modified) or `D` (deleted), since the starting commit. |
| `size` | The size in bytes after the run; null for a deleted file. |
| `sha256` | The SHA-256 checksum after the run; null for deleted files and files named like secrets. |
| `in_diff` | Whether `final.diff` holds the change. |
| `reason_omitted` | Why the diff leaves it out: `secret_pattern` or `over_cap` (over 10 MiB); null when it is there. |

### 23. `final_workspace.tar.zst`

| Part | Meaning |
| --- | --- |
| Files, folders and links | The whole workspace as the agent left it, with paths relative to the workspace. |
| `.git/` | The repository's settings and index; `.git/objects` is left out. |
| Left out | Files named like `.env*`, `*.pem` or `id_*`. |
| Size limit | Files stop being added once their total size reaches 2 GiB. |
| Format | A tar archive compressed with zstd; `final_workspace.tar.gz` when zstd is missing. |

## commands.jsonl

Written by the aeshell broker (`src/runtime/monitors/aeshell/broker.py`) into
the run's monitor directory, `<case-runs-dir>/<case>/monitor/<run-token>/`. One
JSON object per line, appended as things happen, so lines of concurrent
commands interleave. Each shell the agent starts gets a `start` line when its
child is running (with the fields marked "start") and an `end` line once it is
over (with every field). A shell that never started its child has only an `end`
line. The shim reports most fields; `shim/src/main.rs` documents its messages.

| Field | Lines | Meaning |
| --- | --- | --- |
| `event` | start, end | `start` or `end`. |
| `run_id` | start, end | The run token, the monitor directory's name. |
| `command_id` | start, end | The broker's id for this shell. |
| `argv`, `cwd`, `stdio` | start, end | The shell's argv, working directory, and where fds 0, 1 and 2 point. |
| `env_keys` | end | Environment variable names, never values. |
| `pid`, `ppid`, `pgid`, `sid` | start, end | The shim's process ids, as the container sees them. |
| `start_ticks` | start, end | The shim's start in clock ticks, so a reused pid is a different process. |
| `ancestry` | start, end | `{pid, start_ticks, pname}` of each ancestor up to pid 1, nearest first; `pname` is the short program name the kernel keeps (e.g. `python3`), not the command line. |
| `child_pid`, `child_start_ticks` | start, end | The real shell the shim started; null if it never started. |
| `parent_command_id`, `root_command_id`, `depth` | start, end | The nearest recorded command among the ancestors, the top of that chain, and the depth below it (0 at the top). |
| `parent_link` | start, end | How the parent was found: `live` (its shell still running), `closed`, `adopted` (an orphan it adopted), or `none`. All four are null for a shim that sent no ancestry. |
| `orphans` | end | `{pid, start_ticks, pname, still_running}` of each process the command left running, adopted by the shim; null unless the shim is a subreaper. `still_running` is false for a process that was gone 100 ms after the command ended, such as a short background job or a process that was only shutting down; such processes are reported, not dropped. An orphan another command already owns says so in `command_id`, or in `inherited_from` if that command had adopted it. |
| `complete`, `end_reason` | end | Whether the shim reported the end; `end_frame`, `disconnect` (the shim went away), or `broker_shutdown`. |
| `exit_code`, `signal`, `return_code` | end | How the child ended; `return_code` is the exit code, or 128 + the signal. |
| `stdout`, `stderr` | end | `{capture, bytes_received, bytes_kept, path}`: `capture` is `captured`, `truncated` (past 16 MiB), `skipped_tty` or `none`; `path` is relative to the monitor directory (`stream/<command_id>/stdout.log`). |
| `shim_clock` | end | The shim's wall clock, in seconds: `info` (announced), `spawn` (child started), `exit` (child ended). |
| `monitors` | start, end | Per-command probe results, keyed by probe name (see below). |
| `monitor_errors` | end | `{monitor, phase, error}` for each probe that raised; the record is still complete. |
| `monitor_error` | end | Why the broker could not follow the connection, e.g. a malformed frame. |

`monitors`, `monitor_errors` and `monitor` are trace format and keep their
names: they are the broker's per-command probes, not the run's monitors.

| Probe | Result |
| --- | --- |
| `timing` | `started_at`, `released_at` (when the broker let the shell run), `ended_at`, `duration_ms`, `snapshot_before_ms`, `snapshot_after_ms`, `includes_children`. The `start` line carries only the first two. |
| `file_snapshot` | The workspace files the command created, modified and deleted (the `_untracked` lists and `collapsed_untracked` when the artifact lists its tracked files), each list capped at 100 paths with a `total_` count, plus `watched`, `truncated`, `sizes`, `hashes` and `hash_skipped`. `{skipped: reason}` when it could not walk the workspace (e.g. out of budget), or at `broker_shutdown`. |

## workdir_snapshots.jsonl

Written by the broker beside `commands.jsonl` with `--workdir-snapshots`, one
line per snapshot of the workspace subvolume, in the order taken. Each line is
written before the requester is answered.

| Field | Meaning |
| --- | --- |
| `seq` | 0, 1, ...: the order the snapshot was taken. |
| `kind` | `initial` (before the agent starts), `tool` (before a tool call), or `final` (after the agent exits). |
| `tool_use_id`, `tool_name`, `session_id`, `agent_id`, `agent_type` | `tool` only: the tool call's metadata, as the hook sent it (never its input); `agent_*` only in subagents. |
| `requested_at`, `taken_at` | When the broker received the request, and when the snapshot was done (UTC). |
| `snapshot` | The snapshot's directory name (`seq` as six digits), under `snapshots/` beside the workspace. |
| `ok`, `error` | Whether the snapshot was taken, and why not. |
| `duration_ms` | How long taking it took. |

## trace_meta.json

Written by the host side (`recorder.py`) into the monitor directory when the
broker starts.

| Field | Meaning |
| --- | --- |
| `run_token` | The token the monitor directory and each record's `run_id` are keyed by. |
| `start_events` | `true`: `commands.jsonl` holds `start` lines as well as `end` lines. |

## file_events.raw.tsv

Written by the eBPF recorder (`src/runtime/monitors/ebpf/`) into the run's
monitor directory, next to `commands.jsonl`. One event per line, tab-separated,
the kind first. The recorder does not link events to commands; a reader joins
them with `commands.jsonl` itself (see "Joining with commands.jsonl").

| Kind | Fields after the kind | Meaning |
| --- | --- | --- |
| `clock` | wall ns, monotonic ns | First line: both clocks at the recorder's start. An event's wall time is `wall + (event ns - monotonic)`. |
| `mode` | mode, map cap | Second line: `filtered` or `all`, and the map cap (see below). |
| `open_read` | ns, host pid, container pid, process start ns, path | A process opened a file only for reading. |
| `open_write` | ns, host pid, container pid, process start ns, path | A process opened a file for writing. |
| `open_exec` | ns, host pid, container pid, process start ns, path | A process ran a program; its pid and start stay the same. |
| `fork` | ns, parent host pid, parent container pid, parent start ns, child host pid, child container pid, child start ns | A new process (not a thread) started. |
| `repeat` | first ns, container pid, process start ns, repeats, last ns | `filtered` only, at the end: a process opened the same file for reading again. First ns, pid and start identify the printed open. |
| `capped` | map cap | `filtered` only, at the end: the map of seen opens filled, so later repeats were printed again instead of counted. |
| `lost` | count | Last line: events the kernel buffer dropped before bpftrace read them. |

Times are monotonic nanoseconds (`ns`). A path comes last and is kept whole, even
if it holds a tab. Opens are recorded, not closes or individual reads and
writes. Overlayfs's own open of the file beneath an overlay is not recorded.

### Modes

`--file-events` chooses the mode (`off` records nothing and writes no file).

| | `all` | `filtered` (default) |
| --- | --- | --- |
| Opens, execs and forks of the container's host-side helpers (container pid 0, e.g. `runc`) | kept | dropped |
| Opens under `/proc/`, `/sys/`, and `/dev/` except `/dev/shm/` | kept | dropped |
| Reads under `/usr/lib/`, `/usr/lib64/`, `/lib/`, `/lib64/`, `/usr/share/locale/`, and of `/etc/ld.so.cache` | kept | dropped |
| A process's repeated opens of a file for reading | each printed | first printed, the rest counted in a `repeat` row |
| Writes, execs and forks otherwise | kept | kept |

In `filtered` mode, repeats are keyed by (container pid, process start, device,
inode). At most `map cap` keys are remembered; after that, repeats
of new keys are printed like first opens and the record ends with `capped`.

### Joining with commands.jsonl

A process is identified by its container pid and its start time, so a reused pid
is a different process. `commands.jsonl` gives start times in clock ticks
(`start_ticks`, from `/proc/<pid>/stat`), this record in nanoseconds since boot:
`start_ticks = start_ns // 10_000_000` (100 ticks per second). The `fork` rows
give the process tree, so an event can be attributed to the nearest process a
command record names (the shim, its child, or an orphan it adopted).
