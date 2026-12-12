# Cupola Documentation

## 1. Architecture

Background on how things are put together. Good starting point before making changes to the codebase.

- [**Overview**](architecture/overview.md): what Cupola is, the four phases, how a task run works end-to-end, and the source layout
- [**Runtime**](architecture/runtime.md): workspaces, agent execution, Docker and local backends, output files
- [**Run records**](architecture/records.md): the log files Cupola writes for each run, and what their fields mean
- [**Oracle**](architecture/oracle.md): how oracle classes get discovered, how checks work, scoring
- [**Glossary**](architecture/glossary.md): public classes, models, enums, and functions grouped by module

## 2. How-to guides

Step-by-step instructions for common tasks.

- [**Run the benchmark**](howtos/run_benchmark.md): environment setup, running individual tasks or the full benchmark, understanding scores and output files
- [**Agent trace viewer**](howtos/view_agent_trace.md): export and view completed Codex or Claude Code runs
- [**Add a task**](howtos/add_task.md): scaffold a task bundle, write `task.toml`, implement oracle phases, test
- [**Add an agent harness**](howtos/add_agent.md): configure Codex or Claude Code authentication and add another CLI harness
- [**Run the tests**](howtos/testing.md): unit, functional, and integration tests with pytest
