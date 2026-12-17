# Phase 6G.1: AI-generated workspace file proposals

The main chat agent can now turn a clear file-creation request into a pending workspace-change proposal when **Settings > Permissions > Approve workspace file changes** is enabled.

## Flow

1. The intent classifier identifies a file-creation request.
2. The configured Ollama model generates one relative file path and complete text content using a constrained JSON schema.
3. ForgeAI submits the result through the same `propose_change` API path used by the Swagger and UI workflows.
4. The proposal appears in **Workspace change proposals** for review.
5. The file is not written until the user explicitly approves it in the UI.

## Safety and current limits

- No direct file-write tool is exposed to the chat agent.
- The workspace-change permission is checked before generation and again by the proposal API.
- Existing targets are not overwritten by this flow. If the generated path already exists, proposal creation fails and the user can request a different filename.
- Path validation, symlink checks, size limits, pending-proposal limits, audit logging, content integrity checks, stale-target checks, and single-use approval remain in the existing proposal API.
- This phase supports one new text file per request.
- Arbitrary code execution is not enabled by this feature.
- The frontend proposal list can be refreshed manually after the assistant reports the pending proposal.

## Test

Ask ForgeAI: `Create a Python file named hello.py in my workspace that prints Hello from ForgeAI.`

Expected: the chat run reports a pending proposal, the file is not yet present, and the proposal appears in the Workspace dropdown after Refresh. Approve it to write the file.
