# ForgeAI Stage 3B.8.1-A.7 — Independent Security Contract Review

**Overall decision: APPROVED FOR STAGE B DESIGN HANDOFF.** A.6 resolves each finding recorded in the A.5 review at the specification level. The contract is sufficiently coherent to begin Stage B detailed design and implementation planning, subject to the qualifications and gates below. This is not approval to implement production integration or to enable any sandboxed workload.

## Scope and evidence boundary

This review compared the A.6 contract and A.6 changelog with the unchanged A.5 review, A.4 changelog, A.3 review, remediation roadmap, and Stage 3B.8 final audit. The contract is treated as a proposal, not evidence of implementation. No code or tests were run, and no control described in the contract is claimed implemented or verified. The only recorded prototype environment remains Windows 11 Home Single Language x64 build 26300.9974 with CPython 3.13.14 x64. Network isolation remains **UNPROVEN**.

## A.5 finding-by-finding disposition

| A.5 finding | Disposition | Independent assessment |
|---|---|---|
| BLOCKER — Terminal `result`/`error` schema contradiction | **Resolved at specification level** | Section 6.1 separates the exact closed schemas and frame ceilings. `error` has no workload status/result/output fields; `result` requires `cleanup_state="VERIFIED"`. Nonce nullability and error-phase rules are stated, and Sections 6.3 and 9.2 prohibit representing `CLEANUP_PENDING` as success. See the remaining implementation questions under H-1, but there is no remaining A.5 schema contradiction. |
| BLOCKER — Cleanup guard journal rights conflict with recovery duty | **Resolved at specification level** | Sections 4.4 and 9.1–9.2 establish the broker service SID as authoritative journal/ledger creator, writer, and reconciler. The guard receives a pre-opened per-run event handle with append/synchronization rights and restricted Job rights; its events cannot authorize cleanup. Durable pre-resume state, torn records, and simultaneous failure are explicitly handled as pending. |
| HIGH — Backend transmitted bearer handle before broker authentication | **Resolved at specification level** | Sections 3.2, 3.5, and 6.1 require backend validation of the connected broker process/service before it sends `launch` containing the bearer handle. The `hello_ack` is an additional binding check, not the first identity check. The broker also authenticates the backend client. |
| HIGH — Run-handle request/session binding unclear | **Resolved at specification level** | Section 3.1 uses one unchanged UUID transaction ID through staging, `prepare_run`, handle issuance, launch, and manifest. Section 6.1 repeats the identity relation; mismatch, replay, expired/consumed handle, and concurrent use are rejected. |
| HIGH — Fixed-volume accounting lacked one atomic model | **Resolved at specification level** | Sections 5.3–5.4 define one broker-owned durable ledger for temporary run and persistent candidate/tool VHDXs; reservations precede helper creation, pending/partial objects remain charged, and release follows verified detach and deletion. Concurrent operations serialize and restart reconciliation fails closed. The physical-allocation calculation remains an implementation/evidence gate (H-1). |
| MEDIUM — Candidate 1 GiB installed-tree threshold unclear | **Resolved at specification level** | Sections 2.4 and 5.4 explicitly classify 1 GiB as a post-install acceptance threshold after Job emptiness and immutable-tree measurement, not a write-time quota. The candidate VHDX’s 2 GiB capacity is the proposed hard boundary. An over-threshold install cannot promote to draft. |
| MEDIUM — Peer identity vulnerable to PID reuse/exit races | **Resolved at specification level** | Sections 3.2 and 6.1 bind peer checks to retained process handles, token/SID, creation FILETIME, service instance, and protected executable provenance; they require live-handle checks and abort on peer exit or pipe replacement. PID values alone are expressly insufficient. |
| MEDIUM — Simultaneous broker/guard failure lacked durable handoff | **Resolved at specification level** | Sections 4.4 and 9.2 define a flushed pre-resume record, guard observations, and restart reconciliation. Simultaneous failure or absent/torn guard observations never authorizes cleanup or reservation release; unresolved state remains pending. |
| LOW — A.4 changelog overstated B-1 resolution | **Resolved / superseded in the current revision** | A.6 provides its own disposition and the normative contract now has separate schemas. A.4’s changelog remains historically unchanged, appropriately; it is not treated as the current protocol authority. |

## New findings

### HIGH — Physical-allocation bound needs an independently reviewable implementation definition

**Contract references:** Sections 5.3 (especially the `physical_allocation_upper_bound` requirement) and 10.4; acceptance criterion 11.6.

**Evidence and reasoning:** A.6 correctly separates 44 GiB of aggregate virtual capacity from physical backing allocation and requires reservations for a deterministic upper bound that includes VHDX metadata and host allocation rounding. It also requires refusal where the bound cannot be computed and compares reported actual allocation with the reservation. However, the formula and the authority for validating it are not specified. The same privileged volume helper is described as supplying the bound and reporting actual allocation. A faulty or incorrectly parameterized estimate could under-reserve ForgeAI’s aggregate physical disk use while still satisfying the text superficially.

**Disposition:** This does not negate the A.5 atomic-ledger resolution: the accounting model and fail-closed rule are now stated. It is a **Stage B design/implementation gate**, not a reason to reject design handoff. The design must define the supported VHDX format/version and host allocation unit, provide a reviewed deterministic bound (or conservative fixed allocation), identify an independent verification path for actual backing-file allocation, and test the bound on each supported host filesystem. Until then, volume creation and affected workloads must remain disabled.

### MEDIUM — Error reason, phase, and cleanup-state cross-field validity is only partly enumerated

**Contract references:** Section 6.1 exact `error` schema and enums; Sections 6.1–6.3 transition rules; Section 9.2 lifecycle outcomes; acceptance criterion 11.3.

**Evidence and reasoning:** The contract now makes the fields and individual enum sets exact, and explicitly constrains `CLEANUP_PENDING`. It does not enumerate the complete allowed cross-product of `reason`, `phase`, and `cleanup_state`. For example, the contract does not explicitly say whether `reason="HANDLE_INVALID"` may be paired with `phase="CLEANUP"`, or whether `cleanup_state="NOT_STARTED"` is valid with every non-cleanup reason. It gives a coherent example and some local constraints, but separate implementations could accept different combinations while each honors the field schema.

**Recommended resolution:** For Stage B, publish one machine-readable schema/state table that defines allowed reason/phase/cleanup-state tuples by protocol state, including errors before/after acknowledgement, before/after manifest, and cleanup. Reject all unspecified combinations. This is a useful precision improvement, but current lifecycle prose is adequate to start detailed protocol design; it does not reintroduce the A.5 terminal-schema contradiction.

### LOW — Duplicate parser-selection paragraph

**Contract references:** Section 6.1, consecutive parser-selection paragraphs.

**Evidence and reasoning:** The contract repeats the Newtonsoft.Json selection and pinning requirement twice, once describing duplicate-property/encoding behavior and once saying explicit schemas. The paragraphs are substantively compatible but create avoidable maintenance drift risk.

**Recommended resolution:** Consolidate them when the contract is next edited. The exact parser version/hash is expressly left as a pre-implementation decision, so this duplication does not block design handoff.

## Cross-check of high-risk topics

### IPC, nonce, and lifecycle consistency

Sections 3.1 and 6.1 distinguish staging/preparation from the successful launch exchange. The successful exchange is four frames: `launch`, `hello_ack`, `resolved_manifest`, and terminal `result`; terminal `error` replaces the broker’s next response on failure and is never combined with `result`. Section 6.1 defines separate frame caps, strict closed schemas, the null broker nonce only when no acknowledgement was sent, and exact acknowledgement nonce use afterward. It also says malformed or unauthenticated pre-launch traffic is closed without an error frame, which is consistent with the error schema requiring a structurally valid launch ID and client nonce.

The manifest deadline is the only expressly described post-ack error before slot 3; after that, a valid manifest leads to one slot-4 terminal outcome. Pipe ordering and the full-duplex connection semantics are defined, and EOF before a valid terminal frame cannot be success. `CLEANUP_PENDING` is an error/recovery state, not a result status. The contract is substantially implementable, with the reason/phase tuple table noted above recommended before independent implementations are finalized.

### Broker authentication, run-handle binding, and process identity

Sections 3.1–3.3 and 6.1 consistently keep authority in backend-owned state and broker-owned protected records. Caller input cannot choose policy, executable, roots, limits, or authoritative hashes. A single transaction ID binds staging through manifest resolution; the handle is one-use, expiring, revocable, bound to backend identity and immutable content, and atomically consumed. The backend authenticates the broker before sending `launch`; both sides retain process handles and bind process creation identity and service instance to the pipe peer. The contract appropriately documents the backend-compromise boundary rather than asserting independent authorization after backend compromise.

Implementation must still prove the Windows API sequence used to obtain the pipe PID, open/retain the process handle, verify service identity and executable provenance, and detect process exit/pipe replacement. Those are tests and implementation gates, not omissions that invalidate the proposed design.

### Cleanup journal, Job emptiness, and crash recovery

Sections 4.4 and 9 define a least-privilege journal arrangement: only the broker service SID creates/reconciles authoritative records; the guard appends fixed-schema events through a pre-opened per-run handle and has no directory or cleanup authority. The pre-resume record captures Job and process identity and relevant resource state; failure to durably write it prevents resume. A partial/torn record or simultaneous service failure is pending, not inferred as clean. Cleanup requires Job emptiness evidence and exact volume identity/detachment; reservations remain charged until verified deletion. There is no described path that authorizes ACL/profile/VHD deletion while a Job member may still exist.

The design is conservative under simultaneous failure: it may retain resources and require operator recovery, but it does not convert lack of evidence into permission to clean. Guard append durability and service recovery must be exercised on Windows before enabling workloads.

### VHDX accounting and candidate installed tree

The ledger model in Sections 5.3–5.4 covers both volume classes and defines reservation, commit/retention, pending cleanup, deletion, and release semantics. Concurrent broker operations are serialized and recovery blocks new reservations until reconciliation. The text acknowledges unrelated host activity can still cause allocation failure and does not promise host-wide free-space guarantees. The 1 GiB installed-tree number is clearly post-install acceptance, while the candidate volume is the hard candidate-write capacity. A.6 does not claim that writes over 1 GiB are prevented.

The exact physical upper-bound method remains a significant validation gate as described above. The stated 44 GiB virtual cap and physical budget are provisional, not measured guarantees.

### Package installation, projects, filesystem, and limits

Sections 5.1–5.2 separate approved artifact acquisition from offline candidate installation; require explicit approval of the resolved pinned/hash-verified wheel closure; place pip and package installation inside the AppContainer+Job; and retain separate draft and tool-approval transitions. The source identifies the missing pip/ensurepip in the staged runtime and does not claim installation has been verified. Artifact fetcher network/source policy, installer hash, wheel validation, Python compatibility, and proof against host-side package execution remain explicit gates.

Sections 4.2–4.3 require private immutable snapshots/full project copies, reject traversal/reparse/hardlink hazards, preserve canonical project source, discard runtime changes by default, and permit promotion only through a separate approved proposal. Section 2.2 explicitly disables active static-web preview pending a separate browser-origin policy. The workload limits are marked provisional; Section 2 defines Job commit and CPU semantics, one-process production policy, execution deadlines, stream limits, and fixed-volume capacities. Measurements and Windows VHDX behavior remain unverified.

### Network

Sections 1, 2.1, and 7 keep network isolation explicitly **UNPROVEN**, distinguish zero configured capability SIDs from proof of denial, and gate workflows whose safety depends on denial. Local-only use requires explicit risk acceptance and cannot be called network-isolated. No finding in this review changes that status.

## Remaining implementation and evidence gates

These are not A.5 specification blockers, but must be resolved before enabling the corresponding functionality:

- Windows 11 Home VHDX creation/attachment, privilege assignment, ACLs, AppContainer access, full allocation, disk-full behavior, detach, and cleanup.
- A reviewed physical allocation bound and independent check, as described in HIGH finding above.
- Broker/backend/guard/helper service identities, pipe ACLs, retained process-handle checks, signed provenance, and standard-user operation after an elevated install.
- Durable journal flush, guard append behavior, Job-empty verification, simultaneous-failure recovery, reboot recovery, and `CLEANUP_PENDING` operator recovery.
- Artifact fetcher source/redirect/TLS/network policy; exact pinned pip artifact and invocation; wheel closure/path/hash validation; isolated installation; installed-tree manifest integrity; and no package execution outside isolation.
- Representative measurements for provisional CPU, memory, execution time, streams, storage, and concurrency limits.
- Exact Newtonsoft.Json release/hash and the complete error tuple table before protocol implementation is frozen.
- Causal network-denial evidence on each claimed environment. Until such evidence exists, network isolation remains **UNPROVEN** and dependent workflows remain disabled.
- Signing, update/revocation, CI distribution, profile lifecycle, project output promotion, and production integration review.

## Stage B design-handoff scope and prohibitions

The approval is limited to **design handoff**: Stage B may begin detailed component/API designs, service and identity diagrams, native launcher sequencing, bounded IPC schema artifacts, ledger/recovery state-machine designs, workload policy implementations on paper, and test plans. It may also identify the exact Windows API experiments needed to resolve the unverified gates, provided they do not alter the system or claim security guarantees.

This review does **not** approve production implementation, integration into ForgeAI runners, enabling package installation or generated-code execution, declaring Windows configurations supported, claiming OS-level or network isolation, weakening Stage 3A checks, changing service/ACL/firewall/VHDX configuration, or treating prototype results as proof of the proposed service architecture. Each gate must be implemented, tested, independently reviewed, and explicitly approved in a later stage before production cutover. No unsandboxed fallback is permitted.

## Final decision

**APPROVED FOR STAGE B DESIGN HANDOFF.** All nine A.5 findings are resolved or superseded at specification level, and no remaining contradiction requires another contract revision before detailed design can begin. The HIGH physical-allocation-bound gate and MEDIUM protocol-tuple precision recommendation must be carried into Stage B. This is not approval for production integration. Network isolation remains **UNPROVEN**; no proposed control is claimed implemented or verified.

No code or tests were run. No system, service, Windows, firewall, VHDX, package, or production execution-path changes were made.
