# Run Records

The monitors write these records during a run. They are the contract between a
monitor and the tools that read its output: a monitor may be replaced, but the
record it writes keeps this format.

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
| `repeat` | first ns, container pid, process start ns, repeats, last ns | `filtered` only, at the end: a process opened the same file in the same mode again. First ns, pid and start identify the printed open. |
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
| A process's repeated opens of a file in the same mode | each printed | first printed, the rest counted in a `repeat` row |
| Writes, execs and forks otherwise | kept | kept |

In `filtered` mode, repeats are keyed by (container pid, process start, device,
inode, read or write). At most `map cap` keys are remembered; after that, repeats
of new keys are printed like first opens and the record ends with `capped`.

### Joining with commands.jsonl

A process is identified by its container pid and its start time, so a reused pid
is a different process. `commands.jsonl` gives start times in clock ticks
(`start_ticks`, from `/proc/<pid>/stat`), this record in nanoseconds since boot:
`start_ticks = start_ns // 10_000_000` (100 ticks per second). The `fork` rows
give the process tree, so an event can be attributed to the nearest process a
command record names (the shim, its child, or an orphan it adopted).
