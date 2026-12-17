# Phase 6G.4: Evidence-based debugging and approved repair proposals

## What changed

- Debug requests for a named Python file now use a direct evidence-loading path instead of asking the planner to inspect unrelated files.
- The debug evidence loader reads only the named workspace `.py` file and the latest completed execution record for that exact path.
- Repair generation is blocked if the file hash differs from the latest completed execution, preventing stale failures from being used against newer source.
- Source files larger than 64 KiB and files that are not valid UTF-8 are rejected for autonomous repair rather than silently truncated or re-encoded.
- Identical model output is rejected instead of creating a no-op replacement proposal.
- The execution evidence includes the actual status, exit code, captured output/error, timeout flag, and duration returned by the execution API.
- Requests to repair a named failing/broken script are routed to `repair_code` rather than ordinary diagnosis.
- The repair generator receives the actual source and latest completed execution result, then returns a complete replacement proposal for the same path.
- Replacement proposals use the existing SHA-256 guarded workspace-change API. The file is not changed until the user approves it.
- Running the repaired file remains a separate action requiring a new execution proposal and explicit approval.
- The model is instructed to preserve intended behavior and not remove deliberate failure behavior unless the user explicitly asks for that behavior to change.

## User workflow

1. Run a workspace Python file through the approved execution workflow.
2. Ask ForgeAI to diagnose the named file. It reads that file and its latest completed execution result only.
3. Ask ForgeAI to repair the failing file. It creates a pending replacement proposal.
4. Review and approve the replacement in Workspace change proposals.
5. Ask ForgeAI to run the same file. It creates a pending execution proposal.
6. Review and approve execution. ForgeAI reports the real captured result. A successful exit code is required before it can claim the run succeeded.

## Memory isolation in this release

The release database is prepared without any conversation, message, run-history, attachment-link, or saved-memory rows. The existing Settings row is retained. Workspace files are retained. Prior chat history and saved memory notes are not imported into this release.

## Safety boundaries

- No automatic file overwrite: replacement requires explicit approval.
- No automatic code execution after replacement approval: execution requires a separate explicit approval.
- Replacement uses the current file SHA-256, so stale proposals are rejected.
- A repair proposal is created only when the latest execution hash matches the complete current source.
- Execution uses the existing approved Python runner and its configured timeout.
- The Python runner is restricted but is not a hardened operating-system sandbox. Do not run untrusted code.

## Verification

Targeted backend tests covering agent intent/orchestration, chat logic, settings, workspace changes, and approved workspace executions passed. The complete backend test suite did not finish within the available test window. Frontend production build was not revalidated in this environment; the release includes the previously built frontend assets because this phase changes backend behavior only.
