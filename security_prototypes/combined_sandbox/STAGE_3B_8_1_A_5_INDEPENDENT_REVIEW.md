# ForgeAI Stage 3B.8.1-A.5 — Independent Review of A.4 Security Contract

**Overall decision: REQUIRES REVISION.** A.4 resolves the major architectural choices behind the four A.3 blockers, but the launch error schema and cleanup journal authority remain internally inconsistent. The run-handle binding/authentication order and quota accounting also need tighter normative language before Stage B implementation planning can use the contract as a single source of truth.

## Scope and evidence

This review compared the A.4 contract with its changelog, the A.3 independent review, A.2 changelog, remediation roadmap, and final Stage 3B.8 audit. No code, tests, Windows settings, or services were run or changed. Historical prototype results are treated as historical evidence only; they do not verify the proposed service, VHDX, authorization, or cleanup design.

The contract correctly labels itself as proposed, says controls are not implemented or verified, limits recorded runtime evidence to Windows 11 Home Single Language x64 build 26300.9974 and CPython 3.13.14 x64, and keeps network isolation **UNPROVEN** (A.4 Sections 1, 7, and 8). The service, VHDX, and recovery mechanisms below are therefore specification proposals, not demonstrated controls.

## A.3 blocker disposition

| A.3 blocker | Disposition | Review |
|---|---|---|
| B-1 — Inconsistent IPC sequence/framing | **Partially resolved** | The successful transaction is now four messages and the preparation/staging operations are separated. However, Section 6.1 gives the terminal `result`/`error` a shared field list, then defines `error` as a smaller, different closed schema. Section 6.1 also has inconsistent error descriptions. This must be reconciled before independent implementations can share a protocol. |
| B-2 — Same-user trust/deployment choice | **Mostly resolved; one authorization detail remains** | A.4 selects separate backend and broker services, distinct service SIDs, protected pipes, one-time administrative installation, handle expiry/replay controls, and an explicit backend-compromise boundary. It does not explicitly require the backend to authenticate the pipe server before it transmits the bearer run handle, and does not normatively equate the preparation request ID with the launch transaction request ID. |
| B-3 — Surviving cleanup owner | **Partially resolved** | The broker and guard own Job handles and the guard can terminate/query the Job. However, the guard is described as able to persist pending records in Sections 4.4/9.2 while Section 9.1 limits it to Job query/termination and signaling the broker. The simultaneous broker/guard failure case also lacks a precise durable-record ownership/reconciliation rule. |
| B-4 — Enforceable per-run storage quota | **Resolved for hard byte capacity, with explicit scope limitation** | A fixed-allocation VHDX is selected as the hard byte boundary, with separate run and persistent candidate dependency volumes and fail-closed compatibility gates. Runtime-created file count is explicitly not a hard quota. The proposed 1 GiB candidate installed-tree cap and cross-volume reservation accounting still need clarification; neither should be represented as enforced until specified and tested. |

## Findings

### BLOCKER — Terminal `error` schema is contradictory

**Contract references:** Sections 6.1–6.3, especially 6.1 protocol table and exact schemas (lines 250–258), and Section 9.1 terminal-result step (lines 368–389). A.4 changelog B-1.

**Evidence:** The Section 6.1 message-4 table describes a terminal `result` **or** terminal `error` as carrying status, cleanup state, child exit code, validated result, output observations, resource/volume/Job observations, and bounded error codes. Immediately after, the exact schema gives `error` only `protocol_version`, `type`, `request_id`, `client_nonce`, nullable `broker_nonce`, `reason`, `phase`, `cleanup_state`, and Win32/HRESULT codes. Section 6.1 later summarizes `error` as containing protocol/type/request ID, reason, phase, cleanup state, and codes, omitting the nonce fields. These are three incompatible descriptions of what one closed `error` object contains.

The protocol does not consistently state whether the message-4 table’s `status` and workload observations apply only to `result` or also to `error`. This matters for early errors and `CLEANUP_PENDING`: an implementer could reject a valid response, accept fields another implementation treats as forbidden, or incorrectly convert pending cleanup to a success-shaped result.

**Required resolution:** Define separate message-4 rows and exact schemas for `result` and `error`. Make the error fields, nullable fields, enum values, and maximum sizes identical in every section. State that a pending cleanup response is non-success regardless of whether it is encoded as `error` or a result status. Generate or maintain one normative schema/state machine and reference it from Sections 3, 6, and 9. Add examples for errors before `hello_ack`, after manifest acceptance, and during cleanup, including which nonce values are present.

### BLOCKER — Cleanup guard journal rights conflict with its recovery duty

**Contract references:** Sections 3.4 (line 120), 4.4 (lines 183–187), and 9.1–9.2 (lines 371, 381, 387). A.4 changelog B-3.

**Evidence:** Section 4.4 says both broker and guard store `CLEANUP_PENDING` records; Section 9.2 says the guard “writes a protected pending record” after broker failure; Section 9.1 says the guard receives only rights to query/terminate the Job and signal the broker. The contract never grants the guard narrowly scoped journal-write rights or describes a separate durable journal service. It also says the broker and guard maintain a durable journal without defining which identity may create, append, or reconcile records.

The no-child-cleanup rule is clear: neither actor may restore ACLs, delete profiles, detach volumes, or remove VHDX while a Job member may exist (Sections 4.4 and 5.3). The ambiguity is the evidence owner when the broker is unavailable. If the guard cannot persist the pending state, recovery after simultaneous service failure may have no durable per-run state; if it has broad write access, its stated restricted role is not accurate.

**Required resolution:** Specify the journal writer and ACL explicitly. A viable design could give the guard append-only access to a fixed-schema per-run journal area, restricted to a broker-created run ID and cleanup observations, while denying policy/authorization changes and resource deletion; alternatively, define a separate durable recovery service. Require the run record and recovery intent to be durably created before child resume. Define broker+guard simultaneous failure, reboot reconciliation, stale/partial journal records, and the exact proof required before any ACL/profile/volume cleanup.

### HIGH — Backend sends the bearer run handle before authenticating the pipe server

**Contract references:** Sections 3.1–3.2 (lines 71–94), 3.5 (lines 125–127), and 6.1 (lines 247–254).

**Evidence:** `launch` contains the 256-bit `run_handle` (Section 6.1). The backend is described as validating the broker’s live PID/token, service SID, and signed image before trusting `hello_ack`; the message sequence sends `launch` first and `hello_ack` second. The contract requires that no **manifest** be sent before broker verification, but does not require the backend to verify the pipe server’s process/token/image before sending the bearer handle.

The run handle is not caller policy authority, and the broker still requires its own stored run record and manifest match. Nonetheless, sending it to an unverified pipe server exposes a capability and enables handle theft, replay attempts, or denial of service. The service SID DACL reduces the attack surface but does not replace the stated server identity check.

**Required resolution:** Require the backend to obtain and validate the connected pipe server PID, process token/service SID, image identity/hash, and registered service instance through a race-resistant process handle **before writing `launch`**. Treat `hello_ack` nonce echo as transaction freshness only. If pre-send validation is not possible, add a non-secret broker-first challenge/identity message and revise the exact message count and schemas consistently.

### HIGH — Run-handle binding between preparation and launch is underspecified

**Contract references:** Sections 3.1 (lines 71–82), 6.1 (lines 247–256), and 9.1 (lines 346–354).

**Evidence:** The handle is bound to a backend service SID and “client request/session,” while `prepare_run` has its own UUID `request_id` and `launch` has a backend-generated UUID `request_id`. The contract does not explicitly require these IDs to be identical, define a separate immutable run/session identifier that appears in both, or say exactly which ID is stored in the broker’s handle record. Section 9 shows staging, `prepare_run`, handle issuance, then launch, but that sequence alone does not define the equality check.

**Required resolution:** Specify whether one UUID is reused across `stage_begin`, `prepare_run`, `launch`, and `resolved_manifest`, or define distinct IDs and their binding rules. The broker must reject any launch whose request/session binding does not match the handle record, with concurrent and replay cases covered by atomic-consumption tests.

### HIGH — Fixed-volume accounting needs one atomic reservation model

**Contract references:** Sections 5.3–5.4 (lines 211–235), 9, and 11 (lines 418–420). A.4 changelog B-4.

**Evidence:** Run disks use a durable concurrency ledger with a maximum of four active volumes and a host reserve; persistent candidate volumes have a separate cap of 16 and reserve checks. The contract does not state that both classes use one atomic reservation ledger, how the privileged helper and broker serialize concurrent create/attach requests, or when reservations are released after failed creation, detach, or deletion. It also acknowledges external processes can consume host free space after a check.

Fixed allocation means the host file does not dynamically expand past its fixed size, and each mounted volume supplies the proposed per-run byte boundary. External disk consumption can still cause allocation failure, which the contract correctly says must fail closed. The remaining gap is whether ForgeAI’s own concurrent requests can oversubscribe its configured run-plus-persistent allocation or incorrectly release a reservation while a VHDX remains attached/pending.

**Required resolution:** Define a single durable, transactional reservation authority covering active run VHDXs and persistent candidate/tool VHDXs. Reserve before create; commit only after helper verification; retain reservations through `CLEANUP_PENDING`; release only after verified detach and deletion or documented persistent retention. Define crash recovery/reconciliation and concurrent-request tests. Keep the stated caveat that no ForgeAI ledger can guarantee free host space against unrelated processes.

### MEDIUM — Candidate installed-tree cap is not distinguished from the hard volume cap

**Contract references:** Sections 2.2, 2.4, 5.2, and 5.4 (lines 31–65, 199–207, 231–235).

**Evidence:** The candidate dependency VHDX has a 2 GiB virtual capacity and a “1 GiB logical installed-tree cap.” The hard storage rule says the VHDX capacity is the hard byte boundary and runtime file count is not a hard quota, but it does not specify whether the 1 GiB logical tree cap is admission validation after installation, a limit enforced during extraction, or merely a provisional UX threshold. A child could consume more than 1 GiB while remaining within the 2 GiB volume unless an additional control rejects or terminates it.

**Required resolution:** Label the 1 GiB figure explicitly as a post-install acceptance/measurement limit or define and test a hard enforcement mechanism. Do not describe it as a security quota unless writes above it are prevented.

### MEDIUM — Service identity checks need race-resistant process binding

**Contract references:** Section 3.2 (line 92), Section 6.1 (lines 254–258), and Section 11 (lines 413–415).

**Evidence:** The backend/broker check pipe peer PID, token, SID, executable path/signature/hash, and service state. The contract does not specify opening and retaining a process handle tied to that PID before querying identity, or how PID reuse/process replacement is ruled out across the checks and transaction. This is a design precision gap, not evidence that an implemented check is vulnerable.

**Required resolution:** Bind the pipe peer to a process handle obtained from the pipe PID; query token and image provenance through that handle, verify expected service instance/creation identity, and retain/recheck the handle for the transaction. Specify equivalent protection for the backend client check and test PID reuse/peer exit races.

### MEDIUM — Guard and broker simultaneous failure has no durable ownership handoff

**Contract references:** Sections 4.4 and 9.1–9.2 (lines 187, 381–389).

**Evidence:** The contract says that if broker and guard both fail, last-handle close invokes kill-on-close and service restart attempts to reopen/query the named Job. It also says that an unqueryable same-boot Job requires retaining resources and waiting for recovery. It does not define which surviving component records the transition if both services die before writing the journal, how service-manager restart order is controlled, or whether the job name/run record was made durable before launch. This overlaps the BLOCKER journal-permission issue but merits a specific failure-injection acceptance case.

**Required resolution:** Make a durable run/Job record before resume and require startup reconciliation by a named recovery owner. Specify the state if both owners are unavailable and the Job cannot be reopened: no resource cleanup, no success, durable operator-visible pending state once a trusted owner returns.

### LOW — Change log overstates that all B-1 details are reconciled

**Contract reference:** A.4 changelog Sections “Blocker resolution summary” and “B-1”; contract Section 6.1.

**Evidence:** The changelog says type/direction-specific schemas and terminal error behavior are defined, but the contract’s message-4 table and closed `error` schema disagree (BLOCKER above). This is a documentation-status accuracy issue; it does not create a separate control beyond the protocol blocker.

**Recommended action:** After revising the contract, update the changelog disposition to match the independent review. Do not treat the changelog as normative over the contract.

## Review by requested area

### IPC consistency

The successful normal launch sequence is consistently four messages: `launch`, `hello_ack`, `resolved_manifest`, and one terminal `result` or `error` (Sections 6.1, 9.1, and 11). Preparation (`prepare_run`) and the `stage_begin`/`stage_file`/`stage_commit` exchange are separately identified. The framing, strict UTF-8/JSON constraints, per-message body ceilings, nonce binding, no-manifest-before-identity-check, duplicate/unknown-frame rejection, EOF/disconnect cancellation, deadlines, and whole-Job failure handling are materially improved.

The terminal error schema conflict is a blocker. The “successful transaction” sequence is clear, but error paths need one canonical schema and explicit distinction between a bounded error and a result carrying `CLEANUP_PENDING`. `COMPLETED` requires verified cleanup, and Section 9 explicitly forbids success while cleanup is pending; this is a sound rule once the incompatible message descriptions are reconciled.

### Service architecture and authorization

The separate backend/broker service model, distinct service SIDs, one-time elevated installation, named-pipe ACLs, backend client impersonation/token/PID checks, image provenance, expiring single-use handles, revocation, protected state, and backend-compromise limitations address the A.3 architecture blocker at the design level. There is no direct same-user worker or ordinary subprocess fallback.

Before Stage B, specify server authentication before `launch` sends the bearer handle and bind the preparation ID to the launch ID. Use a process handle to eliminate PID-reuse races. The backend remains the application approval authority; the contract is explicit that broker isolation does not preserve approval integrity after backend compromise. No independent approval-signing authority is claimed.

### Cleanup and recovery

The broker owns the Job and process handles, and the guard holds a duplicate Job handle before resume. Both can terminate/query; the contract requires empty-Job verification before ACL/profile/VHD cleanup, preserves resources when the Job cannot be queried, treats kill-on-close as insufficient evidence, and prevents `CLEANUP_PENDING` from becoming success. Normal, backend-disconnect, broker-failure, guard-failure, restart, reboot, and unqueryable-Job cases are covered.

The guard’s journal write authority and simultaneous failure handoff remain unresolved. No explicit path currently authorizes cleanup while a child might remain; the main risk is loss or ambiguity of durable recovery evidence. Clarify the journal ACL/owner and require pre-resume durable state so resource cleanup is always gated by evidence.

### VHDX storage boundary

The contract separates the disposable run VHDX from the persistent candidate dependency VHDX. Run snapshots, wheelhouse, project copy, scratch, and results have distinct locations; installed candidate dependencies persist separately. It specifies fixed allocation, volume capacity as the hard byte boundary, disk-full handling, a durable ledger, helper-owned attach/detach, and fail-closed cleanup. Project execution uses an immutable snapshot plus full private copy, discards changes by default, and requires explicit approval for output promotion. Static web preview is excluded.

The Windows 11 Home environment is not represented as tested for the VHDX service/privilege/ACL behavior; Section 8 correctly gates enablement on exact-machine evidence. Runtime file count is explicitly not a hard quota. Clarify the 1 GiB candidate-tree cap and make run/candidate reservation accounting one atomic model. The fixed VHDX plan resolves the original byte-quota mechanism blocker at specification level, not implementation level.

### Package installation and project isolation

The package design requires explicit approval of the resolved closure, pinned/hash-verified wheels, offline candidate-specific installation in the AppContainer + Job, no host package import, immutable installed-tree manifest, and a separate tool approval step. The exact pip artifact/invocation, wheel closure validation, host fetcher restrictions, and proof of no host-side package execution remain implementation gates in Sections 5 and 10. This is candidly disclosed.

The project design uses a full private per-run copy, keeps canonical source unchanged, discards runtime modifications by default, and routes promotion through a separate proposal/approval flow. Static web preview remains disabled. These requirements are internally consistent.

### Evidence, resources, and network

The contract distinguishes recorded prototype evidence from its proposed service/VHDX design and calls workload limits provisional. It requires implementation tests and keeps unsupported Windows/Python combinations fail-closed. Network is explicitly **UNPROVEN**; zero capability SIDs and timeouts are not accepted as proof. Workflows that depend on proven network denial remain gated, while local-only workloads require an explicit risk decision.

## Decisions required before implementation planning

1. Resolve the separate `result` and `error` schemas, including nonce presence and pending-cleanup behavior, in one normative protocol definition.
2. Require broker peer authentication before transmitting `run_handle`; define the exact handle-to-request/session ID equality across staging, preparation, and launch.
3. Define the cleanup guard’s least-privilege journal write path, durable pre-resume record, simultaneous service-failure recovery owner, and service restart reconciliation.
4. Define one atomic reservation ledger for both run and candidate VHDXs, including when reservations commit/release and how pending/partial VHDs are counted.
5. State whether the 1 GiB candidate installed-tree cap is a hard limit or an acceptance threshold; retain the explicit non-hard status of runtime-created file-count limits.
6. Specify race-resistant pipe-peer process identity checks and retain a process handle for each authenticated transaction.
7. Keep the exact Windows Home VHDX/service/ACL implementation, installer/pip pipeline, measured limits, and network-denial evidence as implementation gates. Do not enable workflows whose safety depends on network denial while it is unproven.

## Stage B design-handoff decision

**A.4 is not yet ready for Stage B design handoff as an implementation contract.** Its architecture is substantially more precise than A.2 and addresses the intended choices for service isolation, cleanup supervision, and hard byte capacity. However, the terminal error schema and cleanup guard journal authority are direct contradictions in normative requirements, and the authorization binding/order is not complete enough to prevent differing implementations. Resolve the BLOCKER and HIGH findings above, revise the contract/changelog, and obtain another independent review before Stage B implementation planning. This report does not authorize implementation.

No proposed security control is claimed implemented or verified. No tests or code were run. Network isolation remains **UNPROVEN**.
