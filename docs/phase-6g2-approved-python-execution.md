# Phase 6G.2: Approved workspace Python execution

## What this adds

- A separate execution-request API for one existing `.py` file inside the workspace.
- Execution requests remain pending until the user explicitly approves them.
- A request can be rejected without running it, and each request is single-use.
- A separate Settings permission, `Approve Python file execution`, is disabled by default. The existing `Run generated code` permission must also be enabled.
- Arguments are passed as a list of plain strings, not through a shell.
- A separate Python child process is started with isolated mode (`-I`), a minimal environment, a maximum 30-second timeout, and a 64 KB captured-output limit.
- The child-process audit hook and guarded imports block common network/process APIs and writes outside its temporary execution directory.
- Execution requests and outcomes are stored under `data/workspace_executions`; events are added to the audit log.

## API

- `POST /api/workspace/executions` with `{ "path": "relative/file.py", "argv": [] }` creates a pending request. It does not execute the file.
- `GET /api/workspace/executions` lists requests and their outcomes.
- `POST /api/workspace/executions/{id}/approve` consumes the pending request and runs it once.
- `POST /api/workspace/executions/{id}/reject` rejects a pending request.

Both `allow_program_runs` and `allow_approved_python_runs` must be enabled. The new permission defaults to false.

## Important security limitation

This is a restricted local runner with defense-in-depth controls, **not a hardened OS sandbox**. Python audit hooks and import guards can be bypassed by sufficiently capable malicious code, especially through native extensions or interpreter/runtime vulnerabilities. The child process is not placed in a Windows Job Object or restricted token in this phase. Do not run untrusted code with sensitive files or credentials accessible to the Windows account. For hostile code, use a dedicated Windows Sandbox or virtual machine with no shared folders, credentials, or network access.

The runner does not enable shell commands, package installation, or automatic execution from the chat agent. The API is not yet connected to the chat planner or a frontend approval panel; this phase establishes and tests the backend execution workflow first.
