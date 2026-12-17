# ForgeAI Stage 3B.8.1-A.2 — Contract Changelog

**Purpose:** Record how the A.2 specification responds to the four BLOCKER findings in the A.1 review.  
**Status:** Documentation-only specification update. No implementation or control is claimed as present or verified.

## Blocker resolutions

### C-1 — Request trust, policy selection, and approval binding

**Decision adopted:** The backend issues a cryptographically random, expiring, single-use opaque run handle. The handle resolves only through backend-owned state to workload, authorization, approvals, immutable content hashes/identities, staging information, and fixed policy. The client cannot provide authoritative policy IDs, approval flags, filesystem roots, executable paths, or hashes. The backend launches the native component directly over dedicated unnamed pipes with an explicit inherited-handle list, per-launch nonce, process/PID binding, and launcher provenance check.

**Contract sections changed:**

- Section 3.1 defines the one-use run handle, trusted resolver, immutable manifest, and launch-bound content checks.
- Section 3.2 defines the direct process/unnamed-pipe authentication model and clearly bounds its same-user guarantee.
- Section 3.3 replaces the caller-heavy request example with a minimal protocol request and trusted policy resolution.
- Section 3.5 and Section 9 bind authorization, manifest validation, and resume/cleanup gates into the lifecycle.
- Section 11 adds authorization, forgery, replay, and same-user boundary acceptance tests.

**Remaining question:** Whether production accepts the documented limitation against malicious same-user processes or requires a separately installed broker/service identity. This is an explicit pre-production gate.

### C-2 — IPC framing, parser, and stream ownership

**Decision adopted:** There are two distinct protocols. Backend↔launcher uses one bounded length-prefixed control request/response over private inherited pipes. Launcher↔Python uses a separate bounded JSON request on child stdin and independently drained raw stdout/stderr pipes. Child output is parsed only as one strict harness result envelope and never serves as backend control traffic. The selected parser is pinned Newtonsoft.Json (Json.NET) compatible with the C#/.NET Framework launcher; custom JSON parsing is prohibited.

**Contract sections changed:**

- Section 3.2 chooses the private channel and nonce behavior.
- Section 6.1 specifies backend/native frames, limits, strict validation and pinned parser behavior.
- Section 6.2 defines child channels, one-result validation, byte accounting and bounded concurrent draining.
- Section 6.3 defines backpressure, overflow, timeout, cancellation and whole-Job termination.
- Section 11 adds malformed frame, flood, result-envelope, pipe-retention and bounded-memory tests.

**Remaining question:** The exact Newtonsoft.Json package/assembly version and hash must be pinned during implementation and included in launcher provenance. Its parser settings and schema validation require code review and tests.

### C-3 — Candidate package installation

**Decision adopted:** Package resolution/acquisition is a separate trusted, explicitly approved host operation that resolves the complete pinned dependency closure and approves exact wheel hashes before retrieval. Sandbox installation is offline, wheel-only, candidate-specific, and uses a pinned, hash-verified pip wheel staged in the trusted read-only harness because the current staged CPython omits pip/ensurepip. Pip and wheel handling execute inside the same AppContainer + Job as candidate installation. The resulting dependency tree is hashed into an immutable manifest and rechecked for verification. No host-side import/build hook is allowed.

**Contract sections changed:**

- Sections 2.2 and 2.4 define installation resource, artifact and installed-tree quotas.
- Section 5.1 separates trusted artifact acquisition and requires exact closure approval and hashes.
- Section 5.2 defines the staged installer, offline wheel-only install, archive checks, per-candidate target, and post-install immutable manifest.
- Sections 3.5, 4.2, 4.4 and 9 bind installation to the common suspended launch and safe cleanup lifecycle.
- Section 11 adds installation isolation, no-host-execution, package-tree integrity and candidate lifecycle evidence.

**Remaining question:** The exact pip release/hash, invocation under isolated Python, and proof that it processes wheels without running package/build code outside the sandbox must be validated before the candidate-install workload is implemented.

### C-4 — Project overlay semantics

**Decision adopted:** Python project testing/execution starts from a validated immutable snapshot and makes a full private per-run copy. The canonical project is preserved; run modifications are discarded by default. Promotion occurs only through a separate explicit proposal and existing user approval workflow. File count, total bytes, individual file size, relative path depth, and copy deadlines are bounded. Reparse points and unsafe hardlink cases are rejected. Hard links are not used as a writable overlay; optional ProjFS/block-clone optimizations are not assumed. Static web preview is a different workload and remains outside this Python policy pending a separate security contract.

**Contract sections changed:**

- Sections 2.2 and 2.4 distinguish Python project workloads and set provisional project/storage quotas.
- Section 4.1 defines per-run roots and immutable snapshots.
- Sections 4.2–4.3 define safe snapshot copying, full-copy semantics, discard-by-default, and approved promotion.
- Sections 2.2 and 4.3 explicitly separate static web preview from Python execution.
- Section 11 adds tests that canonical project content remains unchanged and promotion requires separate approval.

**Remaining question:** Product review must approve proposal format/conflict behavior for output promotion and decide how static web preview is handled while its separate policy is absent.

## Additional A.1 review findings incorporated

- **Provisional limits clarified:** Section 2 defines Job commit memory semantics, aggregate CPU hard-cap semantics, one end-to-end deadline, byte-counting, and a no-auto-raise rule. Table values remain provisional pending benchmark corpus evidence.
- **One-process conflict resolved:** Production policies retain one active process by default. A fixed test-only policy allows at most four processes for descendant containment tests and is not selectable by production requests. Section 11 requires both production denial and test-policy containment evidence.
- **Storage quotas added:** Section 2.4 defines provisional per-workload file count, individual file size, total bytes, path depth, and staging/extraction deadlines. Enforcement must be race-resistant and is separate from Job Object limits.
- **Network evidence and gates clarified:** Section 7 keeps network isolation explicitly **UNPROVEN**, distinguishes no capabilities from denial, defines workflows that remain disabled if they rely on verified network denial, and preserves causal evidence requirements.
- **Cleanup strengthened:** Sections 4.4 and 9 require checked Job emptiness before ACL/profile/staging cleanup, persistent `CLEANUP_PENDING` evidence, quarantine, and recovery only after identity and process rechecks.
- **Windows support remains narrow:** Section 8 retains the single recorded Windows 11 Home Single Language x64 / CPython 3.13.14 x64 configuration as the only test evidence. No other platform/version is claimed supported.

## Remaining unresolved decisions and review gates

1. Accept the same-user threat limitation or design/install a separate service broker identity.
2. Measure and approve memory, CPU, wall-time, stream, storage, and project-size limits on a representative benign corpus.
3. Select recovery ownership for parent interruption and reboot, including whether a persistent broker is required.
4. Review trusted package sources, redirects/TLS, cache retention, and artifact approval UX.
5. Pin and test the installer artifact and prove its execution remains inside the combined sandbox.
6. Define a separate browser/static-web preview security policy.
7. Resolve AppContainer profile lifecycle, CI signing/provenance, update, and revocation.
8. Keep network-dependent or network-denial-dependent workflows disabled until evidence supports the required claim; decide residual risk for local-only workflows.
9. Approve the project-output proposal format and conflict handling.

## Review status

The A.2 contract resolves the four BLOCKER findings at the specification level and is ready for **independent review before Stage B**. It is not approval to begin production integration. Stage B remains gated on independent review of this revision, the open decisions above, measured limits, and the acceptance evidence in Section 11 of the contract. Network isolation remains **UNPROVEN**; no proposed control is claimed implemented or verified.
