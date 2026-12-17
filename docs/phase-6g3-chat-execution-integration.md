# Phase 6G.3: Chat execution proposal integration

## What changed

- The `execute_code` intent now connects to the existing approved Python execution API.
- The chat agent extracts one explicitly named `.py` workspace path and creates an execution proposal with an empty argument list.
- Creating a proposal does not execute the file. The proposal remains pending until the user approves it.
- The Workspace menu now lists pending execution proposals and provides **Approve & run** and **Reject** actions.
- The Workspace menu also shows the latest completed/rejected execution outcomes, including captured output.
- Both `Program execution` and `Approved Python execution` permissions must be enabled.

## User flow

1. Ask ForgeAI to run one existing Python file in the workspace, naming its relative path.
2. ForgeAI creates a pending execution proposal and returns its ID and status.
3. Open Workspace, review the execution proposal, then choose **Approve & run** or **Reject**.
4. After approval, the menu refreshes and displays the real result.

## Current limits

- Chat integration supports one explicitly named `.py` file per request.
- Chat-created execution proposals use no command-line arguments (`argv: []`).
- The UI approval action runs the file immediately after explicit approval.
- The Python runner's Python-level restrictions are not a hardened OS sandbox. Do not run hostile or untrusted scripts; use Windows Sandbox or a VM for those.

## Verification

- `backend/tests/test_agent.py`: 30 passed.
- `backend/tests/test_workspace_executions.py` and `backend/tests/test_settings_logic.py`: 23 passed.
- Frontend production build was not run in this environment because dependency installation did not finish. Run `npm ci` and `npm run build` from `frontend/` on the target machine or CI before release.
