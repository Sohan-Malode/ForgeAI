# Phase 6G: Approved workspace file changes

This phase adds a two-step API for creating and replacing text files in the configured
ForgeAI workspace. It does not expose arbitrary command execution or Python execution.

## API

- `POST /api/workspace/changes` creates a pending proposal.
- `GET /api/workspace/changes` lists proposals.
- `POST /api/workspace/changes/{id}/approve` applies a pending proposal.
- `POST /api/workspace/changes/{id}/reject` rejects a pending proposal.

Example create proposal:

```json
{
  "path": "examples/hello.py",
  "content": "print('hello')",
  "operation": "create"
}
```

Replacing a file requires `operation: "replace"` and the current file's SHA-256
in `expected_sha256`. The server checks that hash again at approval time, so a
file changed after the proposal was made is not overwritten.

## Safety properties

- All paths are resolved under the configured workspace using `safe_join`.
- Absolute paths, traversal, drive paths, and symlink targets are rejected.
- Creating an existing file is rejected.
- Replacing an existing file requires an explicit current SHA-256.
- A proposal is single-use and its content hash is checked before writing.
- File content is limited to 256 KB.
- Proposals are stored under the ForgeAI data directory and audited.

## Current limitation

These endpoints are the backend approval foundation. The main chat agent and
frontend do not yet create, display, or approve these proposals. Python execution
is intentionally not part of this phase. The next integration step is to add
proposal creation to the agent and a review/approve/reject interface to the UI.

## Desktop UI integration

The workspace dropdown now includes a pending-proposal review area. Approve applies a proposal and refreshes the visible workspace; Reject marks it rejected. The permission `allow_workspace_changes` is disabled by default and must be enabled in Settings > Permissions before proposals can be created, approved, or rejected. The API enforces this permission server-side. Listing pending proposals remains read-only.

Python execution is not enabled by this feature. Workspace changes are limited to explicit create/replace proposals and require a separate approval action.
