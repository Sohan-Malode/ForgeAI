# ForgeAI Stage 3B.8.1-A.3 — Independent Security Contract Review

**Overall decision: REQUIRES REVISION.** A.2 resolves important parts of the four A.1 blockers, but it is not yet internally consistent or precise enough to implement the launcher and recovery lifecycle safely. Resolve the BLOCKER findings below, revise the contract, and obtain review before Stage B implementation.

## Scope and evidence boundary

Reviewed the A.2 contract, A.2 changelog, A.1 review, Stage 3B.8 audit, and remediation roadmap. This report evaluates the specification against those documents and their recorded prototype evidence. No code or tests were run. The prototypes remain separate feasibility work, and their recorded results do not establish that any A.2 control is implemented or verified.

The only recorded combined Python environment is Windows 11 Home Single Language x64 build 26300.9974 with CPython 3.13.14 x64. Existing network evidence remains **UNPROVEN**. A.2 correctly states that specification language is not implementation evidence.

## Original A.1 blocker disposition

| A.1 blocker | Status | Independent assessment |
|---|---|---|
| C-1: Request trust, policy selection, and approval binding | **PARTIALLY RESOLVED** | The backend-owned, expiring, single-use run handle and trusted manifest are a sound direction, and caller policy/approval/path/hash authority is disallowed. However, the same-user deployment choice is still open, and process/nonce authentication is not described consistently enough to determine the actual wire sequence. See B-1 and B-2. |
| C-2: IPC framing and channel ownership | **UNRESOLVED** | Child stdout/stderr are separated from control transport and Json.NET is selected, but the authentication/manifest/result message sequence contradicts itself and frame limits are not defined per message type/direction. See B-1. |
| C-3: Candidate package installation | **PARTIALLY RESOLVED** | Offline, wheel-only, candidate-specific installation and a staged pinned pip wheel are specified. Exact pinned artifacts, pip invocation/runtime compatibility, hash revalidation, host fetch boundary, and wheel-processing evidence remain open. See H-1 and H-2. |
| C-4: Project overlay semantics | **RESOLVED AT SPECIFICATION LEVEL** | Full private copy from an immutable snapshot, discard by default, approval-gated promotion, quotas, hardlink/reparse rejection, and static-web separation are specified. The quota enforcement mechanism and precise race-resistant snapshot method remain implementation blockers/high risks. See B-4 and H-3. |

## BLOCKER findings

### B-1 — Backend/launcher protocol has incompatible message counts and incomplete framing (**BLOCKER**)

**Contract references:** Sections 3.2, 3.3, 3.5, 6.1–6.3, and 11.  
**Why it matters:** Section 3.2 says the backend sends a nonce and run handle, the launcher returns the nonce in its first authenticated response, and only then the backend sends the manifest. That implies at least four directional frames: backend `launch`; launcher nonce acknowledgement; backend `resolved_manifest`; launcher terminal `result`. Section 6.1 instead says there are “exactly three messages” and describes only `launch`, `resolved_manifest`, and terminal `result`. Section 3.5 also says the run handle is consumed and the manifest resolved before setup, without specifying how that resolution is sequenced with launcher authentication. Implementers could disagree about when the backend trusts the process or discloses the manifest.

The framing section gives generic 1 MiB request and 512 KiB response limits but does not identify which direction/type uses which limit. It also says one transaction accepts one request and emits one response while describing multiple frames in both directions. The contract does not define required EOF/half-close points for the launcher input stream, whether a launcher must reject extra frames after manifest delivery, or what the backend does on early EOF, wrong nonce, timeout, malformed frame, or launcher exit during a phase. “Terminate the launcher” and “terminate the Job” are not interchangeable; at early handshake stages there may be no Job yet.

**Recommended resolution:** Define a typed stateful protocol and use the same state machine in Sections 3.2, 3.3, 3.5 and 6.1. For example:

1. Backend → launcher: `launch` containing request ID, opaque run handle, and fresh nonce.
2. Launcher → backend: `hello_ack` echoing nonce and reporting protocol version, PID/process identity, and launcher version/hash. Backend validates the live process handle/PID and trusted image before proceeding.
3. Backend → launcher: `resolved_manifest` for the atomically consumed handle, bound to that nonce/request ID.
4. Launcher → backend: exactly one terminal `result` or bounded terminal `error`.

Set a separate maximum frame size for each message type and direction, including encoded manifest and result. Define legal state transitions, one-frame-at-a-time reads, no unknown/duplicate messages, deadlines, EOF/half-close rules, and what process/Job (if any) is terminated at every failure phase. Specify that no manifest is sent before successful hello verification. Keep child stdin/stdout/stderr as already separated in Section 6.2. Add protocol transcript/state-machine tests before launcher integration.

### B-2 — Same-user trust decision and authentication architecture are still open (**BLOCKER**)

**Contract references:** Sections 3.1–3.3, 10 item 1, 11; A.2 changelog C-1.  
**Why it matters:** A.2 appropriately admits that unnamed pipe possession does not isolate malicious same-user processes. It then makes public deployment contingent on either accepting that limitation or introducing a distinct-identity service, while Section 10 leaves that decision open. This is a material architecture decision: it determines installation/admin requirements, which process owns the run-handle state, how handles are resolved, who survives backend crashes, and whether same-user local processes can steal or use launch capabilities. The protocol’s nonce echo is not by itself mutual authentication; a process that receives the challenge can echo it.

The contract also does not define how run handles are protected from logs, API responses, crash dumps, or accidental exposure to the frontend. It says the backend creates and atomically consumes them, but does not define a strict TTL, storage boundary, or whether native launch is permitted to resolve them after the originating API request/session is gone.

**Recommended resolution:** Before Stage B, choose one model. Either (a) explicitly scope Stage B and production to a trusted single-user desktop where malicious same-user processes are outside the threat model, document this as a residual risk, and prevent the handle from reaching the frontend/logging paths; or (b) specify a service/broker identity, installation privilege, authenticated client identity, pipe ACL, handle-resolution API, and recovery ownership. Define handle TTL, opaque-token storage, atomic consumption behavior under concurrent requests, revocation, redaction, and the relationship to backend session/authorization. Do not describe nonce echo as authentication of a malicious same-user peer.

### B-3 — Forced launcher/parent termination lacks a surviving cleanup owner (**BLOCKER**)

**Contract references:** Sections 4.4, 9, 10 item 3, and 11.  
**Why it matters:** A.2 requires Job emptiness verification before ACL restoration/profile/staging cleanup and says cleanup-pending resources must be retained. It also says kill-on-job-close is required after parent interruption. If the native launcher owns the Job handle and is forcibly terminated, handle close triggers Job termination, but there may be no surviving process holding/querying the unnamed Job, waiting for emptiness, restoring ACLs, or recording the final state. The contract itself leaves a persistent broker/recovery owner undecided. KILL_ON_JOB_CLOSE requests termination; it does not give the dead launcher evidence that the Job emptied or safely complete cleanup. A recovery process also cannot reliably query an unnamed Job after its last handle closes.

**Recommended resolution:** Specify a surviving supervisor/owner before implementation. The preferred model is a trusted broker/service that owns the Job handle, receives launcher/backend lifecycle events, calls `TerminateJobObject`, verifies active process count/Job emptiness, and alone authorizes ACL/profile/staging cleanup. If direct process ownership is retained, specify how another durable process obtains and retains a valid Job handle before launch, and how it recovers after abrupt launcher death. Define ownership transfer, parent death, launcher forced kill, broker crash/restart, reboot, and `CLEANUP_PENDING` reconciliation. Do not claim the recovery requirement is met by kill-on-close alone.

### B-4 — Required per-run disk quotas have no selected enforceable mechanism (**BLOCKER**)

**Contract references:** Sections 2.1, 2.4, 4.3, 5.2, 9, and 11.  
**Why it matters:** The contract requires hard file-count, per-file size, total-byte, scratch, and candidate-tree limits and says the “trusted launcher/broker MUST enforce” them, terminating the Job on breach. It does not specify how. A preflight directory walk is explicitly insufficient; asynchronous polling of a writable directory can race with rapid creation/write and allow disk exhaustion before detection. Job Objects do not limit filesystem bytes. The existing prototypes do not demonstrate per-run disk quotas.

**Recommended resolution:** Select and validate an enforcement architecture before Stage B. Specify the actual mechanism and its failure behavior—for example, a per-run bounded virtual disk/volume managed by a privileged broker, or a reviewed filesystem mediation/quota implementation. A polling monitor is acceptable only if it can be shown to enforce a hard bound under adversarial write rates and races. Define quota accounting for sparse files, alternate data streams, directory metadata, hard links, and concurrent writes. If no hard quota mechanism is available on the declared Windows Home configuration, revise the supported configuration or scope and do not claim the proposed hard disk limits are enforced.

## HIGH findings

### H-1 — Installer design is plausible but not yet a reproducible, validated procedure (**HIGH**)

**Contract references:** Sections 2.2, 2.4, 3.5, 5.1–5.2, 11; A.2 changelog C-3.  
**Why it matters:** Supplying a pinned pip wheel inside the AppContainer + Job is a practical direction and addresses the staged runtime’s missing pip. But the contract leaves the exact pip version/hash, Python invocation under the isolated runtime, compatibility with CPython 3.13.14, and exact approved requirements format open. The shown `--no-deps` flow requires every transitive wheel to be explicitly supplied; it does not itself prove that the supplied set is a valid, complete closure. The manifest needs to bind package name/version, wheel tags, exact wheel bytes, and target Python/platform. Each wheel must be rechecked immediately before installation from the immutable wheelhouse. The contract requires proof that no package/build code executes outside the Job but does not state how this is tested.

**Recommended resolution:** Pin the installer wheel and its hash in a signed launcher manifest; specify the fixed invocation and the lock format that lists every dependency with exact filename, version, tag, and hash. Validate all files before starting pip, recheck hashes immediately before execution, use a read-only wheelhouse, and run installer parsing/extraction only inside the sandbox. Require a benign instrumented package fixture proving no host import/build hook occurs, and verify package tree hashes after installation. Keep the candidate non-runnable on every install failure.

### H-2 — Host artifact acquisition is trusted but its network and parsing boundary is underspecified (**HIGH**)

**Contract references:** Sections 5.1, 7.1–7.3, 10 items 4–5, and 11.  
**Why it matters:** The fetcher is explicitly outside the generated-code sandbox. A.2 correctly makes package approval cover the resolved closure and hashes, but “configured sources,” authenticated TLS, bounded redirects, and archive validation are not yet precise. Host-side metadata/archive parsing can expose the backend to malformed package responses; allowing a user-supplied index/URL could create SSRF or access local services. The approved hash is meaningful only when the trusted resolver independently establishes it and the user approves the resolved artifact set.

**Recommended resolution:** Restrict to administrator/configuration-controlled package sources or a reviewed index policy; define redirect host checks, DNS/IP restrictions, TLS validation, proxy behavior, timeouts, response size, and cache isolation. Keep host fetch limited to bounded download and byte hashing; defer archive inspection/extraction to the sandbox unless the host parser is independently hardened. Require the user to approve the final dependency closure before fetch/install, and bind that approval to exact hashes.

### H-3 — Snapshot identity and TOCTOU rules need concrete Windows operations (**HIGH**)

**Contract references:** Sections 3.1, 3.5, 4.1–4.3, 11; audit M-1/M-2.  
**Why it matters:** The design specifies immutable snapshots, Windows file identity, reparse-point rejection, content hashes, and use of the same staged copy. This is directionally sound, but “reopen the verified immutable object” and “same snapshot” do not define how the process image/script is prevented from changing between verification and interpreter open. The private root’s protection against same-user mutation depends on the unresolved trust model. Hardlink aliases are said to be rejected, but full copying into new files can instead safely break those aliases; the exact rule and identity checks should be consistent. No prototype evidence establishes race-resistant production snapshot creation.

**Recommended resolution:** Specify handle-based traversal/copy with reparse-aware opens, volume/file IDs, before/after size/time/hash checks, exclusive private destination creation, restrictive ACL before population, no untrusted ACL inheritance, and a final manifest verification after copy. Protect the staging parent from the generated process and define the same-user protection boundary. Ensure the interpreter receives only the immutable staging path whose identity/hash was verified. Add synchronized race tests for source replacement, parent rename, reparse insertion, hardlink alias mutation, and cleanup-root substitution.

### H-4 — Static web preview is excluded from Python policy but its interim product gate is ambiguous (**HIGH**)

**Contract references:** Sections 2.2 and 4.3, Section 10 item 6, and 11.  
**Why it matters:** A.2 correctly says static web preview is not Python execution and requires a separate browser policy. However, “any preview feature whose safety depends on OS-enforced network or filesystem isolation remains disabled” does not clearly say whether current generated HTML/JavaScript previews are disabled, sandboxed on a separate origin, or served by the existing frontend origin. Browser-side active content can interact with the ForgeAI origin and local APIs even though no Python process is launched.

**Recommended resolution:** State that generated active web preview is disabled until a separate browser-origin/content-security policy is reviewed, or define the exact isolated origin, CSP, API separation, and browser permissions required for preview. Do not route web projects through the Python execution policy.

### H-5 — Deadline accounting and cancellation phases need one consistent budget model (**HIGH**)

**Contract references:** Sections 2.1–2.3, 3.5, 6.3, and 9.  
**Why it matters:** Section 2.1 calls the workload value an end-to-end deadline “from request acceptance through bounded output collection,” while saying setup and cleanup are separately bounded and cannot extend execution. Section 2.3 calls the table value the deadline for the listed operation. It remains unclear whether launch/setup consumes the 120-second tool suite deadline, whether output drain/Job termination consumes it, and whether a cleanup-pending run can remain beyond it. Different interpretations produce different timeout behavior.

**Recommended resolution:** Define one absolute transaction deadline plus named sub-budgets: authorization/staging, launch-to-resume, child execution, output drain, termination/Job-empty wait, and cleanup. State which are within the workload budget and which have separate bounded grace periods; none should restart or extend the absolute deadline. Specify which timeout outcome is reported if execution ends before the deadline but cleanup does not.

### H-6 — Limits are implementable as proposals but not ready as deployment policy (**HIGH**)

**Contract references:** Sections 2.2–2.4, 10 item 2, and 11.  
**Why it matters:** Job commit limit and CPU hard-cap semantics are clearer than in A.1, and the values are honestly marked provisional. Yet the exact CPU API mode/rate conversion and scheduler tolerance are deferred, and there is no measurement corpus/results. The table does not separately define disk quota mechanism (B-4), thread count/handle count, environment-variable limits, or total returned-result bytes after JSON escaping. One-process operation is conservative and consistent with the production contract; a test-only four-process policy resolves the descendant-test conflict, but the test policy must not be compiled into or selectable from release builds.

**Recommended resolution:** Keep limits provisional in the implementation branch, not user-facing as guaranteed supported policy. Specify a policy schema/version and test-only build separation. Benchmark cold start, imports, valid large inputs, suite runtime and memory, and output escaping. Define thread/handle limits if the threat model requires them, plus exact API units and all byte accounting.

### H-7 — Candidate manifest/list caps and result encoding need reconciliation (**HIGH**)

**Contract references:** Sections 2.2–2.4, 5.1–5.2, 6.1–6.3.  
**Why it matters:** The manifest may contain up to 100 artifacts and 64 KiB encoded, while the dependency tree can contain 50,000 files and 1 GiB. The backend/native request frame is 1 MiB and response frame 512 KiB. These limits might work if the child result is summarized and stored out-of-band, but that is not explicitly specified. Base64/JSON escaping can expand child stdout/stderr or artifact metadata and make the response exceed 512 KiB even while raw stream caps are obeyed.

**Recommended resolution:** Define which metadata is in the control response versus stored in a protected result object; set the exact result schema cap after encoding; ensure it can represent all allowed statuses, cleanup errors, resource observations and bounded output tails. Return digests/byte counts rather than copying large child streams or manifests into the frame.

## MEDIUM findings

### M-1 — AppContainer profile and ACL cleanup recovery remains a policy choice

**Contract references:** Sections 3.4, 4.4, 9, and 10 item 7; audit M-3. The contract does not select per-run versus reusable profile lifecycle, nor define profile deletion/ACL reconciliation after restart. Select the lifecycle with the recovery owner (B-3), and test parallel runs, stale ACE cleanup, ACL restore failure, and profile deletion failure. The current standalone AppContainer cleanup evidence is not sufficient to establish the combined production recovery behavior.

### M-2 — Process/handle limit policy is coherent but needs an explicit release boundary

**Contract references:** Sections 2.1, 3.4, and 11; A.1 review’s one-process finding. Production limit 1 and test-only limit ≤4 resolve the original contradiction. However, the phrase “compiled/configured only in the test harness” should become an artifact/build requirement: production binaries must reject the test policy and must not contain an endpoint to select it. Test whether Python/package workflows function without subprocesses under the one-process limit.

### M-3 — Supported environment and launcher provenance are incomplete for implementation

**Contract references:** Sections 3.2, 8, 10 item 7, and 11; audit M-6. Narrow platform claims are appropriate. “Expected signed launcher image/version” needs a trust root, signing and revocation policy, path protection, and a development/test artifact model. The contract also requires a standard-user gate but does not specify which operations require elevation. Resolve release and permission details before declaring support; this is not evidence that current builds are signed or portable.

### M-4 — Test results and controls must remain distinct

**Contract references:** Sections 1, 7, 8, and 11; audit L-1. A.2 preserves 23 passed/0 failed/4 inconclusive and calls network unproven. Stage B evidence should identify environment, launcher hash, policy, exact API errors, and cleanup status. Keep functional test pass counts separate from security claims; a passing prototype test cannot establish the production adapter or cross-PC behavior.

## Areas that are sufficiently specified at design level

- **Project overlay:** Section 4.3 selects a full private copy, preserves canonical source, discards changes by default, and requires separate approval for promotion. This resolves the A.1 overlay semantics blocker at the specification level. Implementation still depends on B-4 quota enforcement and H-3 snapshot safety.
- **Approval separation:** Sections 3.5, 5.2 and 11 preserve explicit package approval, candidate verification, draft promotion, and separate tool approval. No automatic approval is specified.
- **Zero network capability vs. denial:** Sections 2.1 and 7 distinguish the configuration intent from a verified network guarantee. This is correct. Network remains **UNPROVEN**.
- **Suspended process sequence:** Section 3.5 orders suspended creation, Job assignment, token/membership/limit/handle verification, and resume. This matches the combined prototype pattern as recorded, but does not prove production enforcement.
- **No ordinary-process fallback:** Sections 3.3, 3.5 and 9 explicitly prohibit it.

## Decisions required before Stage B

1. Resolve the exact backend/launcher message state machine, including the nonce acknowledgement and per-message/direction frame limits (B-1).
2. Choose and document the same-user threat/deployment model and handle protection/TTL/storage (B-2).
3. Select a durable owner for the Job handle, cleanup verification, and `CLEANUP_PENDING` recovery after parent or launcher death (B-3).
4. Select a hard per-run disk quota enforcement mechanism compatible with the supported Windows Home configuration, or revise the requirement/support scope (B-4).
5. Pin/test the pip wheel, invocation, dependency lock, and isolated wheel handling (H-1); complete trusted fetcher controls (H-2) before enabling candidate package workflows.
6. Specify concrete race-resistant Windows snapshot operations and tests (H-3).
7. Decide the interim static web preview gate (H-4).
8. Reconcile end-to-end and cleanup deadline budgets (H-5), then measure provisional values (H-6).
9. Set response/result encoding limits and out-of-band result handling (H-7).
10. Select profile lifecycle, signing/provenance, and supported standard-user permissions (M-1/M-3).

## Specification quality versus implementation evidence

A.2 has improved specification quality: it makes caller authority narrower, separates control and child streams, selects a parser family, defines an offline candidate workflow, chooses project-copy semantics, retains explicit network uncertainty, and strengthens cleanup requirements. Those are design decisions, not implemented controls.

The existing prototypes demonstrate selected AppContainer, Job Object, combined-launch, and CPython-runtime behaviors only on the recorded machine. They do not demonstrate the A.2 handshake, per-message framed protocol, authorization binding, per-run hard disk quotas, durable cleanup supervisor, production wheel installer, private project copy adapter, or production API integration. No new tests were run for this review.

## Final decision and next findings to resolve

**REQUIRES REVISION; not approved for Stage B implementation.** The project can proceed to another specification revision. Resolve **B-1 IPC sequencing/framing, B-2 same-user authorization/deployment choice, B-3 surviving cleanup owner, and B-4 enforceable disk quotas** first. Then resolve the high-priority installer, snapshot, static preview, deadline, measured limits, and result-size details before treating the contract as implementation-ready.

Network isolation remains **UNPROVEN**. Any workflow whose safety case depends on verified network denial must remain disabled until the required causal evidence is available; the contract must not convert no capability SIDs or timeouts into a denial claim.
