# Run Records

The monitors write these records during a run. They are the contract between a
monitor and the tools that read its output: a monitor may be replaced, but the
record it writes keeps this format.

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
