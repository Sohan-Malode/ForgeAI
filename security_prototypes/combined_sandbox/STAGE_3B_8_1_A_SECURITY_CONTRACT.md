# ForgeAI Stage 3B.8.1-A — Sandbox Security Contract

**Purpose:** Proposed contract for future ForgeAI sandbox components and their backend adapters.  
**Status:** Specification only. No control in this document is asserted to be implemented or verified.  
**Revision:** A.6, incorporating the A.5 independent review and resolving its specification findings.  
**Baseline:** `STAGE_3B_8_FINAL_SECURITY_AUDIT.md`, `STAGE_3B_8_1_REMEDIATION_ROADMAP.md`, and the A.1 review.

## 1. Normative language and evidence

“MUST” and “MUST NOT” state target requirements. Values marked **provisional** are ceilings for implementation and measurement, not proven product requirements. This specification describes desired behavior; it is not evidence that any launcher, policy, or workflow currently enforces it.

The only recorded combined CPython environment is Windows 11 Home Single Language x64 build 26300.9974 with CPython 3.13.14 x64. The recorded combined Python runtime network suite reported 23 passed, 0 failed, and 4 inconclusive. Network isolation remains **UNPROVEN**. Existing prototypes are standalone and are not integrated with production runners.

The intended OS boundary combines Windows AppContainer identity and ACL restrictions with Job Object process/resource/lifecycle controls. Python scanning and audit hooks remain separate defense in depth. This design does not claim VM isolation, kernel isolation, or protection from Windows kernel compromise.

## 2. Workload policies

### 2.1 Shared policy rules

- The backend resolves each request to a fixed workload enum and versioned policy from trusted server-side state. The caller cannot set or raise CPU, memory, time, process, filesystem, storage, or network limits.
- Production execution policies have `active_process_limit = 1` unless a future workload-specific review justifies another value. Child process creation is therefore unsupported in production policies by default. A separate fixed **test-only** Job policy may permit at most 4 processes for benign descendant-containment tests; it is compiled/configured only in the test harness and is not addressable by production requests.
- Every workload requests exactly zero AppContainer network capability SIDs. This is a configuration goal, not proof of network denial. Network policy and dependent feature gates are specified in Section 7.
- Filesystem grants are workload-specific and limited to exact runtime, fixed harness, immutable input snapshots, and designated writable roots. No workload is granted all of the user profile, ForgeAI repository/data root, system drive, or another run’s data.
- Every child-writable run file and per-run staged file is placed on a broker-managed, fixed-capacity, fixed-allocation VHDX (Section 5.3). Candidate/tool dependencies use the separate fixed persistent candidate VHDX in Section 5.4. Each NTFS volume maximum is its hard byte-capacity boundary; input file-count and per-file limits are admission checks, not substitutes for volume capacity. Job Objects, directory polling, preflight walks, and host free-space checks are not per-run quotas.
- Memory means the Job Object **job commit limit** (not RSS/working-set size). CPU means the Job Object CPU hard-cap rate applied to aggregate processor capacity as interpreted by the selected Windows API. These semantics and native values MUST be reported; CPU cap does not replace wall-clock timeout.
- Workload table time is the monotonic execution budget starting at child resume and including child execution plus bounded stdout/stderr drain. IPC, staging/VHD preparation, and cleanup have separate one-shot phase deadlines in Sections 5.3 and 6.1; retries never reset them. Cleanup beyond its initial grace enters `CLEANUP_PENDING` and never changes execution status to success.
- Table numbers are **provisional ceilings** until benchmarked against a fixed representative benign corpus. Exceeding a ceiling fails clearly; the launcher never increases a limit automatically.

### 2.2 Workload policy matrix (provisional)

| Workload | Read access | Write access | Max processes | Job commit limit | CPU hard cap | Execution deadline after resume (includes output drain) | Fixed run VHDX capacity (provisional) | Persistent candidate/tool dependency VHDX | Max child stdin | Max child stdout | Max child stderr |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| ToolFactory tool verification | Fixed runtime/harness; exact candidate source, declared tests, approved dependency tree | Per-run scratch only; candidate source/dependencies read-only | 1 | 256 MiB | 10% | 120 s for the complete required suite, including each test invocation and independent checks | 1 GiB | 2 GiB read-only | 256 KiB | 256 KiB | 64 KiB |
| Approved ToolFactory tool execution | Fixed runtime/harness; exact approved source and dependency tree | Per-call scratch only | 1 | 256 MiB | 10% | 15 s | 1 GiB | 2 GiB read-only | 256 KiB | 256 KiB | 64 KiB |
| Generated Python project testing | Fixed runtime/harness; immutable validated project snapshot, test files, explicitly approved dependencies | Full private project copy plus scratch; canonical source is read-only | 1 | 512 MiB | 10% | 60 s for the entire test suite | 3 GiB | As approved, read-only | 1 MiB | 256 KiB | 64 KiB |
| Generated Python project execution | Fixed runtime/harness; immutable snapshot and explicitly staged inputs | Full private project copy plus scratch; canonical source is read-only | 1 | 512 MiB | 10% | 60 s per run | 3 GiB | As approved, read-only | 1 MiB | 256 KiB | 64 KiB |
| Approved workspace script execution | Fixed runtime/harness; exact approved script snapshot and only workspace inputs authorized for that request | Per-run scratch only; no direct canonical workspace writes | 1 | 256 MiB | 10% | 30 s | 1 GiB | Not applicable | 256 KiB | 64 KiB | 64 KiB |
| Candidate package installation | Fixed runtime and trusted installer; approved wheelhouse and resolved lock manifest | Candidate-specific dependency VHDX writable only in install phase; run scratch only | 1 | 512 MiB | 20% | 300 s for the complete offline installation | 1 GiB | 2 GiB read/write | 1 MiB | 128 KiB | 128 KiB |
| Candidate package import and verification | Fixed runtime/harness; candidate source/tests and immutable candidate dependency tree | Per-run scratch only; candidate dependencies read-only | 1 | 512 MiB | 10% | 60 s for the complete required suite | 1 GiB | 2 GiB read-only | 256 KiB | 256 KiB | 64 KiB |

**Static web projects are not Python workloads.** Generated active HTML/JavaScript preview is disabled until a separate browser-origin/content policy is reviewed and implemented. Browser preview/rendering MUST NOT be represented as “Generated Python project execution” or served from the ForgeAI application origin as a substitute. A future preview requires a separately isolated origin, restrictive content policy, and no ambient access to ForgeAI local APIs.

### 2.3 Limit semantics and measurement

- The table’s time is the single post-resume workload deadline for the listed operation. For tool verification, the complete generated/model test suite and independent contract checks share the 120-second total; no test receives a fresh global budget. The pre-resume handshake is limited to 5 seconds per phase, VHD create/attach to 120 seconds, and staging/copy to the Section 2.4 deadline. Output drain is inside the workload deadline. Termination/emptiness has a 10-second initial grace; afterward the request becomes `CLEANUP_PENDING` while the guard continues safe recovery. Repair is a separate request with separate authorization and deadlines.
- CPU values are provisional aggregate Job Object hard-cap percentages, not per-core promises. Implementation MUST document the exact native rate-control mode and encoding and test observed behavior with stated scheduler tolerance.
- Memory values are Job commit ceilings. Tests MUST measure realistic usable Python allocations, not treat the configured limit as usable heap.
- Input/output values count bytes on child pipes after framing/serialization. Backend-to-broker control frames have separate limits in Section 6. Stdout and stderr are counted separately while streaming, include all bytes written by the child, and are never buffered without a cap.
- A workload exceeding CPU/time/memory/process/storage/stream limits terminates or fails the whole Job and returns a typed failure. Limits are not automatically raised for retries.

### 2.4 Provisional per-run storage and staging limits

These conservative starting values require workload measurement and may be lowered or raised only by reviewed, versioned policy changes. “Total bytes” counts logical file contents in the indicated staging tree; it does not itself provide the hard storage boundary. The fixed VHDX capacity column in Section 2.2 includes filesystem metadata/overhead and is the hard per-run volume ceiling:

| Input/output class | Max files | Max individual file | Max total bytes | Max relative path depth | Copy/extraction deadline |
|---|---:|---:|---:|---:|---:|
| Tool source, tests, approved tool inputs | 512 | 16 MiB | 64 MiB | 16 | 15 s |
| Python project source snapshot | 10,000 | 64 MiB | 1 GiB | 32 | 60 s |
| Python project private copy | 10,000 | 64 MiB | 1 GiB | 32 | 60 s |
| Workspace script and explicitly staged inputs | 2,000 | 32 MiB | 256 MiB | 24 | 30 s |
| Candidate wheelhouse | 100 artifacts | 64 MiB per wheel | 512 MiB | 8 | 60 s validation; install has its own 300 s deadline |
| Installed candidate dependency tree | 50,000 | 64 MiB | 1 GiB post-install acceptance threshold | 32 | included in 300 s install deadline |
| Per-run scratch | 10,000 | 64 MiB | 512 MiB | 32 | workload deadline |

Input snapshot file-count, path-depth, and byte limits are hard admission limits checked while the broker creates the immutable snapshot. The fixed VHDX maximum is the hard bound on all per-run bytes, including file contents, sparse allocations, streams, and filesystem metadata. This design does **not** establish a hard limit on the number of new files generated at runtime; runtime file-count values are measurement/UX thresholds only unless a separately reviewed filesystem enforcement mechanism is added. Do not describe them as a security quota. If the service cannot create, attach, validate, or restrict the fixed-size volume, it MUST reject the workload before child creation; no directory-based fallback is permitted.

The installed candidate dependency tree’s 1 GiB value in this table is a post-install acceptance threshold, not a write-time quota. Section 5.4 defines its measurement and promotion consequence; the 2 GiB candidate VHDX is the hard installation byte boundary.

For snapshot/staging rows, file-count, individual-file, total-byte, and path-depth values are admission limits enforced during broker-controlled copying. For the installed candidate tree row, file count, individual-file size, and 1 GiB aggregate values are post-install acceptance checks performed only after the install Job is empty and the tree is immutable. They are not write-time limits. The fixed candidate VHDX is the hard bound during installation; exceeding an acceptance threshold leaves the candidate non-runnable and ineligible for draft promotion.

## 3. Authorization and native launcher contract

### 3.1 Backend-owned run handle

After the backend has applied its existing server-side authorization and approval checks, it sends a separate authenticated `prepare_run` control request to the broker. A logical run has one backend-generated UUIDv4 `request_id` called `transaction_id`. This exact identifier is used without alteration in `stage_begin`, every `stage_file` header, `stage_commit`, `prepare_run`, `run_handle_issued`, `launch`, and `resolved_manifest`. No phase may substitute a new request/session identifier. A retry starts a new transaction with a new ID; it cannot reuse a completed, aborted, or consumed ID. Each authenticated pipe connection also has its own fresh nonce; the connection nonce is not the transaction ID. The staging bundle ID and internal run ID are separate broker-generated identifiers bound to the transaction ID.

The pre-transaction operation contains the transaction ID, workload enum, backend approval references, opaque service-owned staging bundle ID, canonical manifest digest, and bounded content metadata; it contains no caller-selected policy or arbitrary absolute path. The staging bundle is uploaded through a broker-controlled, bounded ingestion channel directly into a newly created run VHDX; the backend cannot provide a path for the broker to open. The broker confirms backend identity, validates the staged content and approval references, stores the canonical manifest and run record in protected state, then returns one `run_handle_issued` response with the same transaction ID. This preparation exchange is separate from the four-message successful launch transaction in Section 6.1. The broker registers the immutable run record and mints a cryptographically random, single-use opaque `run_handle` of at least 256 bits. The handle:

- Expires 60 seconds after issuance unless revoked earlier; it is bound to the authenticated backend service SID, exact transaction ID, staging bundle ID, workload, approval record, exact manifest digest, and policy version. The broker atomically consumes it only when a valid `launch` carries the same transaction ID and a verified backend peer identity. Expiry/revocation of an unconsumed handle prevents launch and starts broker-owned cleanup of its staged run volume/reservation; release occurs only after verified detach and deletion. If that cleanup cannot be completed, the transaction stays `CLEANUP_PENDING` and the reservation remains charged.
- Is resolved only from broker-owned protected state to workload, authorization/approval references, content hashes, immutable staging object identities, dependency lock, VHDX capacity class, and policy version. The service stores a keyed digest of the bearer handle rather than logging or persisting its clear value.
- Contains no path or policy authority by itself. The broker MUST NOT accept caller-supplied policy IDs, approval flags, roots, hashes, executable names, command strings, or raw Python source as authoritative input.
- Cannot be replayed, transferred to another backend service identity/request, or used after revocation or approval/content state changes. Concurrent use has one atomic winner; all other attempts fail. Rejected, expired, revoked, or consumed handles are not reactivated.

The pre-transaction `prepare_run` request schema uses exactly: `protocol_version=1`, `type="prepare_run"`, `request_id` equal to the transaction ID, `workload` (one Section 2 enum), `approval_refs` (1–32 opaque backend record IDs), `staging_bundle_id` (broker-issued 128-bit opaque ID), `manifest_sha256` (64 lowercase hex characters), and `client_nonce` (32 random bytes encoded base64url). Maximum encoded request is 64 KiB. It contains no paths, source bytes, policy values, hashes asserted as facts without a broker-registered staging bundle, or executable/command data. The response is exactly `protocol_version`, `type="run_handle_issued"`, the same request ID and connection nonce, `run_handle` (32 random bytes base64url), service-generated internal run ID, manifest digest, and UTC expiry; maximum encoded response is 16 KiB. Unknown/duplicate fields, unregistered bundles, stale approval references, invalid workload, nonce mismatch, request-ID mismatch, or limits fail without issuing a handle. The broker-controlled staging channel accepts only declared relative file entries and bounded file bytes; it writes directly into the newly created VHDX, verifies declared length/hash, and commits the immutable manifest before `prepare_run` can issue a handle. It creates no unbounded host-side spool or temporary archive.

The separate pre-run staging API is: `stage_begin` request (`protocol_version`, type, transaction ID as `request_id`, workload, approval references, declared entry count, total declared bytes, fresh stage-connection nonce; max 64 KiB) → `stage_ready` (same transaction ID and stage nonce, service-generated bundle ID, fixed volume capacity; max 4 KiB); then zero or more `stage_file` records (header max 4 KiB with the same transaction ID, stage nonce, bundle ID, ordinal, unique relative path, exact byte count and SHA-256, followed by exactly that many streamed raw bytes in chunks no larger than 64 KiB); then one `stage_commit` (same transaction ID, bundle ID, final entry count, total bytes, canonical manifest hash, stage nonce; max 16 KiB) → `stage_committed` (same transaction ID, bundle ID and manifest hash; max 4 KiB). Staging bundle IDs expire after 5 minutes and are one-use; the broker applies the Section 2.4 copy deadlines and an overall staging deadline that does not reset on retries. There are no path-based file opens from backend-supplied strings. The broker validates allowed relative names, rejects duplicates/traversal/reparse semantics, verifies streaming byte count and hash, enforces Section 2.4 admission limits and VHD capacity, and records file IDs itself. Early EOF, missing/extra bytes, duplicate records, invalid hashes, transaction-ID mismatch or disconnect aborts staging; the service does not issue a run handle. Since no child exists at this stage, the broker/volume helper may detach/delete a failed staging VHD only after confirming it is not mounted/in use and verifying its recorded identity.

The broker returns the handle only to the authenticated backend service over the protected service pipe. The backend keeps it in memory only for the launch transaction, never includes it in frontend/API responses, telemetry, exception text, crash reports, or ordinary logs, and clears its buffer after completion. Logs use only a non-reversible correlation digest. The broker can revoke any unconsumed handle; approval/content changes revoke it automatically. Backend termination revokes any handle that has not been consumed; a consumed active run is cancelled when its authenticated transaction pipe disconnects. Administrative cancellation revokes the capability and terminates the associated Job.

The broker stores an immutable run manifest after `prepare_run`. It binds each approved source/test/workspace snapshot and dependency artifact using SHA-256 plus Windows file identity captured from the object actually staged. Immediately before child creation, the broker reopens the verified immutable object without following reparse points, checks identity and digest, and executes from that same snapshot. A hash supplied by a caller is never sufficient authorization evidence.

### 3.2 Installed broker service and same-user threat model

Production uses a separately installed **ForgeAI Sandbox Broker Windows service**, not a directly launched same-user native worker. The backend is also hosted as a Windows service under a distinct service SID. The broker runs under a dedicated virtual service account/service SID, has no interactive logon, no network capability, and access only to its protected state root, launcher/runtime artifacts, run roots, and required Windows security APIs. The backend UI/client cannot open the broker pipe. The broker creates and supervises the Python child itself; there is no user-process launcher between the broker and child.

An elevated administrator is required once to install/register the broker and backend services, provision their protected directories and service SIDs, configure service recovery, and grant the narrowly required VHD manager privilege described in Section 5.3. Normal ForgeAI use is by a standard user through the backend service and requires no per-run elevation. If installation, service identity validation, privileges, or the broker pipe is unavailable, the security-backed execution feature fails closed; there is no direct same-user or ordinary subprocess mode.

The broker exposes a local named-pipe endpoint with `PIPE_REJECT_REMOTE_CLIENTS` and a restrictive DACL allowing only the backend service SID, broker service SID, and SYSTEM as needed. On every connection, the broker obtains the client PID, opens and retains a process handle with only required query/synchronize rights, impersonates the pipe client to inspect its token, and requires the configured backend service SID/logon identity and expected integrity/session. It verifies that the impersonated token belongs to the process referenced by the pipe PID and checks service instance, process creation time/creation identity, executable path from the retained process, and executable file identity/signature/hash against the protected installed service registration before accepting a request. It always reverts pipe impersonation on every path.

Before writing **any** frame containing the run handle, the backend obtains the server PID from its connected pipe, opens and retains a process handle with only required query/synchronize rights, and verifies the broker service SID/token, service instance, process creation time, executable identity, signature/hash, and live service state against the installed service registration. It fails closed if the peer exits, the process handle is signaled, identity checks disagree, or the pipe connection is replaced. This validation occurs before `launch`, not merely before trusting `hello_ack`. The backend retains the verified process handle through terminal-frame and EOF validation. The broker likewise retains the verified backend client process handle through transaction completion. PID values alone are never identity evidence; retaining process handles prevents PID reuse from changing the process being checked. A fresh nonce binds messages to a connection but is not a substitute for identity validation. Pipe names are not secrets; DACLs and client-token checks provide access control.

For both directions, process creation identity means the creation FILETIME queried through the retained process handle and bound to the service instance and pipe PID. Token SID, integrity/session, and executable path are queried against that same live process handle. The executable’s stable file identity, signature, and hash are checked against the protected installed service registration, not only a path string that may later resolve to another file. The `hello_ack` service PID MUST exactly equal the pipe server PID captured for the retained handle, and its SID, instance ID, version, and image hash MUST match the values verified from the live process and service registration. Each side verifies that its retained peer process handle remains unsignaled immediately before accepting the next protocol step and before accepting terminal completion. If the peer exits or the pipe connection changes, abort, revoke/consume the run handle as applicable, and fail closed.

This service boundary prevents an ordinary same-user desktop process from opening the broker endpoint or reading broker-owned run-handle state. It does not protect against SYSTEM/administrator compromise, a kernel compromise, compromise of the broker, or compromise of the trusted backend service. A compromised backend service can request malicious workload content within the fixed broker policy and its authorized input roots; the broker MUST still reject arbitrary executable/policy/root/limit requests and enforce AppContainer, Job, VHDX, and approval-manifest bindings. The broker is an OS boundary, not an independent application approval authority. Strong authorization integrity after backend compromise would require a separate approval-signing authority and is not claimed here.

Development uses the same broker service boundary and signed development artifacts with a separate test service SID/state root. There is no in-process broker or direct launcher fallback. Tests may inject faults via a broker-only test interface in non-release builds; the production service rejects test policies and injection commands.

### 3.3 Typed request and policy resolution

The authenticated `launch` message contains only:

```json
{
  "protocol_version": 1,
  "type": "launch",
  "request_id": "transaction-id-uuid-v4",
  "run_handle": "32-random-bytes-base64url",
  "client_nonce": "32-random-bytes-base64url"
}
```

`request_id` is the unchanged transaction ID from staging and preparation. The backend authenticates the broker peer before sending this `launch`; after a valid `hello_ack`, it sends `resolved_manifest` with the same transaction ID and both nonces. The broker has already registered the exact manifest and approval references when it minted the handle. It compares the manifest’s canonical digest and all security-sensitive fields against the broker-owned record. The manifest is data, not authority. The broker derives workload, interpreter, harness, policy, environment, working directory, ACLs, VHDX size, deadline and stream caps from its fixed policy table and registered run record. Neither the frontend nor a general API caller can select a broader policy.

The broker MUST NOT accept an arbitrary executable, command line, user-supplied environment block, absolute staging root, user-selected policy, or command that bypasses the fixed Python harness. Tool arguments are validated by the trusted backend against the declared specification and independently bounded/validated by the child harness; this does not replace source snapshot/hash binding.

### 3.4 AppContainer and Job Object contract

- Create the AppContainer identity/profile according to the selected lifecycle policy and grant only per-run ACLs. Initially configure exactly zero capability SIDs.
- Before resume, verify `TokenIsAppContainer`, exact expected AppContainer SID, exact capability SID set, `IsProcessInJob` for the expected Job, and queried Job limits/flags against the internal policy. Any failed, unavailable, or ambiguous verification is fatal.
- Configure a per-run named Job Object before assignment with a random non-reused name and DACL granting access only to the broker and its cleanup guard service SIDs. Apply kill-on-last-handle-close, active-process limit, job commit limit, CPU hard cap, and no breakaway permission. The broker retains the required control/query handle. The guard’s duplicate handle is limited to `JOB_OBJECT_QUERY`, `JOB_OBJECT_TERMINATE`, and `SYNCHRONIZE`; it receives no rights to assign processes, change Job limits, duplicate handles, or change policy. Both handles are retained before resume. The production process limit is one. A fixed test-only Job policy may use a maximum of four solely in non-release standalone test harnesses.
- The Job limits process and resource lifecycle. It does not itself enforce filesystem or network policy.

### 3.5 Suspended launch and resume gate

1. The backend authenticates and retains the connected broker process handle/token/service identity/provenance before it transmits `launch`; the broker authenticates and retains the backend process handle/token/service identity/provenance before accepting any request.
2. Receive `launch` with the transaction ID and atomically consume the broker-owned 60-second run handle only if the handle record has that exact transaction ID and backend service identity. Send `hello_ack` with the same transaction ID, echoed launch nonce, a fresh broker nonce, and broker identity. This acknowledgement binds the transaction; it is not the backend's first broker-identity check. Do not disclose the registered manifest until the backend rechecks the retained live broker process handle and validates the acknowledgement.
3. Receive exactly one `resolved_manifest` with the same transaction ID and both nonces; compare its canonical digest to the broker-owned run record and revalidate authorization, immutable content identities, quota class, and policy version. Reject any request/session ID, staging bundle ID, or nonce mismatch; a consumed, expired, revoked, aborted, or completed handle is never reactivated.
4. Verify that `prepare_run` created/attached the fixed-size run VHDX, mounted it without a drive letter, and copied/hash-verified all input data inside it; recheck volume identity/capacity. For candidate/tool dependencies, attach the registered persistent dependency VHDX in the policy-selected read-only or install-only read/write mode.
5. Create/configure the AppContainer and named Job Object; query exact token/profile and Job settings. Give the cleanup guard its restricted duplicate Job handle and require an authenticated guardian-ready acknowledgement.
6. Create explicit child stdin/stdout/stderr pipes and a strict inherited-handle whitelist. The child must not inherit either backend/broker named-pipe handle or VHD manager control handles.
7. Build `STARTUPINFOEX` with `PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES` and `PROC_THREAD_ATTRIBUTE_HANDLE_LIST`.
8. Create the fixed interpreter/harness with `CREATE_SUSPENDED | EXTENDED_STARTUPINFO_PRESENT` and a minimal environment/current directory.
9. Assign the suspended child to the Job. Verify token identity/capabilities, Job membership/limits, process image identity, expected inherited handles, manifest content identity, VHD attachment/volume identity, and all mandatory setup results.
10. Resume only if every check succeeds. On any failure, do not resume; terminate the suspended process or entire Job, have the guard verify Job emptiness, then enter cleanup.

No security failure may cause ordinary `subprocess.Popen` execution of the same workload. The production API must continue to enforce the existing separate package-approval and tool-approval workflows.

## 4. Filesystem snapshot, project copy, and ACL contract

### 4.1 Trusted roots and run layout

The broker owns a protected sandbox root whose parent cannot be modified by the backend client, generated code, or other untrusted principals. Each run receives a fresh service-generated internal ID; unused roots are not created:

```text
<protected-broker-root>/runs/<internal-run-id>/
  run.vhdx       # fixed-size, fixed-allocation per-run volume image
  recovery.json  # broker-authoritative journal; never child/guard-writable
  guard-events/<run-id>.log  # broker-created; guard append-only for this run
  mounted/       # service mount point or volume GUID path, no drive letter
    input/       # immutable source, test, workspace, or wheel snapshot
    wheelhouse/  # candidate-only approved offline wheel set, read-only in child
    scratch/     # child-writable, bounded by fixed volume capacity
    project-copy/# complete private writable Python project copy
    result/      # broker-owned; child has no write access
<protected-broker-root>/candidate-volumes/<candidate-version-id>/
  deps.vhdx     # separate fixed-size persistent dependency volume; Section 5.4
runtime/         # shared fixed CPython runtime, immutable and ACL restricted
harness/         # shared fixed harness/parser/installer, immutable and ACL restricted
```

The broker and restricted volume helper own the VHDX backing files. Only directories needed by a workload are created and ACLed. Unused subdirectories are omitted. Input snapshots are copied into the mounted run volume, not hardlinks or writable aliases to canonical source. A candidate dependency VHDX is separate from the run VHDX and mounted read-only except during its approved installation transaction. Shared runtime/harness files remain outside both and are read-only.

### 4.2 Immutable snapshots and safe traversal

- Validate every component beneath a trusted root; reject traversal, absolute/drive/UNC/ADS/device paths, NULs, unsafe alternate separators, reparse points (including junctions/symlinks), and unsafe hard-link aliases.
- Open entries using reparse-aware Windows APIs and copy file contents into a newly created private snapshot. Do not preserve untrusted ACLs, reparse points, or hard-link relationships. Fail on identity or content changes during copy.
- Use the copied immutable snapshot—not a path reopened in the original workspace—for execution. Verify its digest and file identity against the broker-owned manifest immediately before launch.
- Bind workspace/tool approval to exact bytes. If approved content changes, invalidate the run handle and require the existing approval flow again.
- No child can modify `runtime/`, `harness/`, `input/`, `wheelhouse/`, or dependency volumes during verify/execute; candidate installation is the sole phase allowed to write its dedicated candidate dependency VHDX.

### 4.3 Python project copy semantics

For generated Python project testing and execution, the initial Windows implementation is an immutable validated source snapshot followed by a **full private per-run copy** under the run root. The original canonical project remains unchanged. Relative writes operate only in `project-copy/` and `scratch/`. Runtime modifications are discarded by default after successful verified cleanup.

Any output promotion requires a separate explicit proposal showing bounded paths, hashes, and content changes, followed by the existing user approval workflow. Promotion copies approved bytes back through the trusted backend; the child never writes directly to canonical project/workspace paths. Failed tests never create a successful project promotion.

Before copying, enforce the Section 2.4 file count, total bytes, individual file size, path depth, and copy deadline. Reject reparse points and unsafe hardlink cases. The copy process MUST be race resistant and must revalidate identities/digests at the staging boundary.

Hard links MUST NOT be used as a writable overlay. ProjFS, block cloning, Windows Sandbox, and other optional virtualization mechanisms are not baseline dependencies. A future optimization may use a capability-probed implementation only if it preserves the same snapshot, write isolation, and cleanup semantics and has an ordinary full-copy path with equivalent security. Static web projects are excluded from this Python copy-run policy and require their own reviewed browser/serving contract.

### 4.4 ACL grant, cleanup and recovery

- New run roots and VHD volumes receive service-controlled DACLs before content is copied. Stop before child creation if ACL application or verification fails. Grant the AppContainer only minimum read/execute and per-run write rights.
- The broker is the cleanup authority. A separate restricted cleanup-guard service holds its limited duplicate named Job handle and pre-opened event-file handle before resume. Same-boot cleanup requires the broker to wait on the root process handle, query Job accounting until active process count is zero, and verify that no child/thread handle remains unsignaled; the guard independently queries/waits and appends its observation. The broker does not treat a guard event alone as authority to clean. If the broker cannot query, the guard terminates/waits and records an observation, but resource cleanup waits for broker recovery. Neither identity restores ACLs, removes a profile, detaches/deletes VHDX, or removes staging while any Job member may exist.
- Every Job wait/emptiness result MUST be checked. On timeout, the broker/guard retries bounded `TerminateJobObject` attempts and waits; if emptiness cannot be established or queried, retain the Job handle, VHDX, mount, ACLs and profile and enter `CLEANUP_PENDING`.
- Before launch, the broker durably creates the authoritative per-run recovery record under its protected service-owned root with transaction/run IDs, boot ID, reservation IDs, exact run/candidate VHDX identities, and a generated non-reused Job name in state `PREPARED`. As setup proceeds, it appends and durably flushes resource identities and state transitions before proceeding where ordering permits. In particular, before `ResumeThread`, the record MUST include the actual named Job identity and policy, process PID plus creation FILETIME, suspended/assigned state, AppContainer identity, mounted-volume identities, ACL/profile state, and both broker/guard ownership state. The guard-event file and all handles are opened before resume. If any required record append/flush fails, the child remains suspended and is terminated; recovery treats the transaction as pending if cleanup cannot be verified. The durable record must always allow an incomplete run to be treated as pending after a crash. It contains no capability or clear run handle.
- The broker service SID is the sole creator, authoritative writer, and reconciler of the recovery journal and storage ledger. Before resume it creates one per-run guard-event file under the protected journal root and explicitly opens/duplicates only that file handle to the cleanup-guard service SID. The event-file DACL grants the guard only `FILE_APPEND_DATA | SYNCHRONIZE` for that run; it does not grant directory access or generic write. The guard cannot create/enumerate files or directories, read or rewrite the authoritative journal, truncate/delete files, change DACLs, or modify authorization/policy/volume records. The guard may append only a fixed-size, versioned record with the broker-generated run ID, `guard_instance_id`, monotonic sequence within that guard instance, event enum (`GUARD_STARTED`, `TERMINATE_REQUESTED`, `JOB_EMPTY`, `JOB_QUERY_FAILED`, or `GUARD_STOPPING`), observation time, active-member count when available, and bounded Win32/HRESULT codes. No paths, source data, handles, or arbitrary text are accepted. Only the broker service SID can create/reconcile authoritative records; only the cleanup-guard service SID can append to its pre-opened per-run event handle. `SYSTEM`/administrator recovery is outside the untrusted-process threat model and does not authorize bypassing broker identity/emptiness checks.
- Journal records are length-prefixed, bounded, versioned, sequence-checked, and integrity-checked. The broker flushes the initial run record and guard-event file before child resume. Each guard process uses a new `guard_instance_id`; sequence numbers are monotonic within that instance so the guard needs no read access to resume logging. A partial/torn final append, invalid checksum/schema, sequence gap within an instance, unknown record, or conflicting event is not repaired by guessing: recovery treats the run as `CLEANUP_PENDING`, preserves all resources, and records the journal defect when a trusted writer returns. Recovery reads the authoritative broker journal plus valid guard events, never accepts guard data as approval or policy authority, and never uses an incomplete event as proof of Job emptiness.
- `CLEANUP_PENDING` records include transaction/run ID, reservation IDs/states, previous/current boot identifier, active PIDs, named Job name and accounting/query results, Win32/HRESULT failures, profile identity, VHDX file and volume identities, mount state, ACL before/after state, and completed/failed cleanup actions. The broker writes this state in the authoritative journal; the guard can append observations only to the pre-created guard-event file.
- Quarantine unresolved run roots and VHDX images; never reuse them. Recovery first opens the named Job with service-only access and verifies emptiness. If the original Job cannot be opened/queried, no ACL restoration, profile deletion, detach, or image deletion is allowed in the same boot. Leave resources intact and require service recovery or an operator-approved reboot/recovery procedure. After a boot-ID change, the service still verifies that the old VHDX is the recorded object and safely detached before deletion; boot change is evidence no old process survived, not evidence the image is detached.
- Backend termination closes its client pipes; the broker cancels the run, terminates the whole Job, and records the result. Broker failure is handled by the guard using its already duplicated Job handle and append-only event file. If broker and guard fail simultaneously, last-handle close invokes kill-on-close, but this is not proof of emptiness; the pre-resume broker record remains durable and the last valid guard event may be absent. On service restart the broker marks any run without a durable verified-cleanup transition `CLEANUP_PENDING`, opens/queries the named Job, and preserves resources if it cannot prove emptiness. No cleanup is allowed solely because both services stopped or because the system rebooted.

## 5. Storage quotas and candidate package workflow

### 5.1 Trusted artifact acquisition (outside sandbox execution)

Artifact acquisition is a distinct backend operation, never part of candidate execution. Before retrieval, resolve the user’s package request to the complete dependency closure and present exact package names, pinned versions, source/index, wheel filenames, and SHA-256 hashes for explicit user approval. A version range alone is not approval of a resolved package set.

The trusted fetcher may retrieve only approved artifacts from configured sources using authenticated TLS and bounded redirects. It enforces Section 2.4 count/size limits, verifies each approved hash, rejects source distributions and unexpected files, and stores a read-only candidate-specific wheelhouse. No fetched package is imported or executed by the fetcher. The request is rejected if a fully pinned/hash-verified wheel closure cannot be obtained.

This acquisition service has a separate host-side network threat model and is not protected by the generated-code AppContainer policy. Its allowed hosts, TLS behavior, redirect policy, cache ownership/retention, and operating-system restrictions require a separate implementation review. The sandbox itself receives no network capability for package acquisition.

### 5.2 Isolated candidate installation

The currently staged prototype runtime excludes `pip` and `ensurepip`; therefore Stage B MUST supply an installer explicitly. The selected design is a pinned, hash-verified `pip` wheel (including its vendored runtime dependencies) staged as trusted read-only harness content. Its exact version/hash and compatibility with the supported CPython runtime are fixed in the broker release manifest. The installer runs as Python code inside the same AppContainer and Job Object as the candidate installation workload; it is never invoked by host Python or an ordinary subprocess.

Installation is offline, wheel-only, candidate-specific, and uses a fixed command equivalent to `--no-index --find-links <verified-wheelhouse> --only-binary=:all: --no-deps --target <candidate-deps>`, with every item in the already approved transitive closure explicitly supplied. The implementation MUST demonstrate that no build backend, setup script, wheel entry point, package import, or other package code runs outside the sandbox. The approved lock defines the full transitive closure; dependency resolution does not contact an index inside the sandbox.

The installer validates wheel ZIP paths and metadata before extraction, rejects traversal/absolute paths, reparse/hard-link semantics, duplicate/conflicting entries, excessive compression ratios, file count/size/total size, and unsupported wheel tags. Package installation may write only to the new candidate target and scratch. It cannot modify the base runtime, installer, wheelhouse, another candidate, or canonical source. On any failure, the candidate remains non-runnable and unapproved; it is retained only as a quarantined repair candidate according to lifecycle policy.

After installation and Job emptiness, the broker creates a deterministic manifest of installed relative paths, sizes and hashes, then makes the tree immutable/read-only. Candidate import/verification receives that exact tree read-only and rechecks the manifest before launch. Any changed file invalidates verification and requires a new install/approval cycle. Passing verification can promote only to a draft; the separate tool approval step remains mandatory for execution.

### 5.3 Broker-managed fixed VHDX per-run quota

**Selected design:** each run gets a newly created, fixed-size VHDX with a fixed NTFS virtual-volume capacity selected from the workload policy table in Section 2.2. All per-run input snapshots and child-writable run data—including project copies, wheelhouse, and scratch—reside inside that run volume. Installed dependencies reside on the separate persistent candidate/tool volume in Section 5.4. Shared runtime and harness files remain in a protected, read-only service root. The child never receives a VHDX backing-file path or handle.

**Single reservation authority:** the broker service is the sole durable reservation-ledger writer for both temporary run VHDXs and persistent candidate/tool VHDXs. The ledger is protected service state and uses a serialized, crash-recoverable transaction for every allocation. The broker reserves the full fixed physical allocation and consumes the applicable concurrency/candidate slot before asking the volume helper to create anything. The helper MUST reject create/attach requests lacking a broker-authenticated, one-use reservation ID containing the allowed volume class, maximum capacity, transaction ID, and generated target identity; it cannot create an unledgered volume or choose a larger capacity. Repeated helper requests are idempotent by reservation ID.

The reservation lifecycle is `RESERVED` → `CREATING` → `COMMITTED_ACTIVE` for a run, or `RETAINED_CANDIDATE` for a persistent candidate volume. Any uncertain create/format/attach/cleanup result becomes `CLEANUP_PENDING`; its reserved bytes and slot remain charged. Run reservations are released only after the exact VHDX file identity is verified deleted and detached. A candidate reservation remains charged while retained, quarantined, or referenced; it is released only after explicit deletion approval, no active Job/reference, verified detach, and verified deletion. A failed/partial create retains its reservation until the helper proves that no matching file/attachment remains or has safely deleted the exact partial object. Host free-space checks never release or reduce an existing reservation.

All run and candidate reservations share one transaction lock and durable ledger. Concurrent staging, install, execution, cleanup, and deletion requests serialize the reservation decision so counts and bytes cannot race across separate broker workers or volume-helper calls. The broker checks both the provisional per-class limits (at most four active/preparing run volumes and 16 retained candidate/tool volumes) and the sum of full physical allocations against its configured ForgeAI allocation and host reserve. “Active/preparing” includes `RESERVED`, `CREATING`, `COMMITTED_ACTIVE`, and `CLEANUP_PENDING`; retained/quarantined candidates count until `RELEASED`. On broker restart, new reservations are blocked until the ledger is reconciled against the protected run records and exact VHDX/volume identities. Missing, corrupt, partial, or unmatched ledger/disk state is conservatively charged and quarantined; it is never treated as free space by assumption. Actual VHD creation can still fail if unrelated host activity consumes space after the free-space check; such failure is fail-closed and does not weaken the per-run volume limit.

The service uses the documented Windows Virtual Disk API (`CreateVirtualDisk`, `OpenVirtualDisk`, `AttachVirtualDisk`, `DetachVirtualDisk`, and information/query calls) and creates a **fixed** VHDX using full physical allocation. A fixed disk is preallocated to the selected maximum; a dynamically expanding/sparse VHDX is rejected because its host file grows on writes and can exhaust the host volume. The mounted filesystem’s capacity is the per-run hard boundary: writes beyond it fail with disk-full status. The candidate dependency VHDX uses the separate bounded persistent policy in Section 5.4. File count, individual file size, path depth and logical project limits remain additional policy restrictions.

The volume helper is a narrow, separately installed privileged service component. An elevated administrator installs/registers services and assigns the volume helper the required `SE_MANAGE_VOLUME_PRIVILEGE` for attachment; Microsoft documents `AttachVirtualDisk` failure when the caller lacks this privilege. The helper runs under a dedicated service SID, accepts only broker-authenticated requests for service-generated run IDs and fixed capacity classes, and can operate only on VHDX files under its protected root. It rejects arbitrary paths, sizes, parent/source disks, and caller-selected mount points. The backend and Python child receive no volume-management privilege. The main broker and cleanup guard run under separate service SIDs with only their required protected-root, process, Job, AppContainer, and ACL access.

The VHDX is stored on an uncompressed, non-EFS host volume in a service-only directory. The helper verifies fixed type, maximum size, physical allocation, file identity, and attachment identity before the broker uses it. Mount without a drive letter; expose only the recorded volume-GUID path. Apply a restrictive volume-root DACL before copying data, then per-tree AppContainer ACLs. A mounted VHD is not assumed to be isolated from administrators; the boundary is the child’s access token and ACLs, while the backing image is service-only.

The fixed volume contains sparse files, alternate data streams, directory metadata, and concurrent writes within its virtual capacity; none may grow the backing VHDX beyond its preallocated fixed maximum. The child can fill its own volume, causing ordinary writes to fail. Disk-full is reported as `STORAGE_LIMIT_EXCEEDED` when observed by the harness/broker; the broker terminates the Job on an observed quota breach and always enforces the workload deadline. A child that catches disk-full may continue computation, but cannot write beyond the volume; it remains subject to CPU/time/process limits.

The provisional maximum **virtual capacity** across ForgeAI volumes is 44 GiB: four run reservations at the largest current run-volume class (4 × 3 GiB = 12 GiB) plus 16 persistent candidate/tool volumes (16 × 2 GiB = 32 GiB). This is not the physical backing-file budget because VHDX metadata and host filesystem allocation rounding add bytes. For every permitted volume class and supported host volume, the helper must supply a deterministic `physical_allocation_upper_bound(capacity, format, host_allocation_unit)` that includes the complete VHDX structure and host allocation rounding. The broker reserves that upper bound before creation; the aggregate physical ForgeAI budget is exactly four upper bounds for the largest run class plus 16 upper bounds for 2 GiB candidate volumes. The helper must refuse a format/host volume when it cannot compute and verify this bound, and report actual allocated bytes after creation; actual bytes may not exceed the reservation. This is a derived provisional ceiling, not measured capacity; any change to per-class sizes/counts/format requires a reviewed policy version and recomputation before allocation. The host system reserve (initial proposal: max(10 GiB, 5% of host volume capacity)) is separate and must remain unallocated by ForgeAI. The broker refuses a reservation if the ledger’s total, any class count, or the host-reserve check would be exceeded; fixed-disk creation still fails closed if outside host activity consumes space after the check. Existing fixed volumes do not expand, so unrelated host activity cannot increase ForgeAI’s own allocated VHDX sizes, but it can cause staging/create operations to fail.

On same-boot cleanup, the broker first verifies through its Job handle that the active process count is zero and the root process handle is signaled; it reconciles the guard’s independent observation, closes child handles, and confirms no process holds the mounted volume. The helper then detaches the exact recorded virtual disk, verifies it is no longer attached, closes VHD handles, and only then deletes the backing image by verified file identity. After a verified boot-ID change, the prior process tree cannot survive, but the broker must still prove the exact recorded volume is detached and unused by any current process. Any failed or ambiguous check leaves the image, mount, ACLs/profile as applicable, and storage reservation intact in `CLEANUP_PENDING`; it is never detached or deleted while a child may use it.

**Documented capability versus ForgeAI support:** Microsoft documents the Virtual Disk APIs for Windows client versions and documents fixed versus dynamically expanding VHD behavior. The `AttachVirtualDisk` API specifically requires `SE_MANAGE_VOLUME_PRIVILEGE`; Windows Disk Management’s VHD workflow also requires administrator/Backup Operators rights. These API documents do not certify ForgeAI’s exact Windows 11 Home Single Language build, service-account privilege configuration, VHDX/NTFS ACL behavior, or AppContainer access to the mounted volume. Those must be tested on the declared machine before this policy is enabled. Sources: [Virtual Disk API overview](https://learn.microsoft.com/en-us/windows/win32/vstor/about-vhd), [CreateVirtualDisk](https://learn.microsoft.com/en-us/windows/win32/api/virtdisk/nf-virtdisk-createvirtualdisk), [AttachVirtualDisk requirements](https://learn.microsoft.com/en-us/windows/win32/api/virtdisk/nf-virtdisk-attachvirtualdisk), [VHD management prerequisites](https://learn.microsoft.com/en-us/windows-server/storage/disk-management/manage-virtual-hard-disks).

**Alternatives rejected as the hard boundary:** dynamic VHDX (host allocation grows), directory polling/preflight scans (raceable), host free-space checks (not per-run), Job Objects (no disk quota), NTFS host-volume free space or per-user quota without a proven per-run identity/accounting mapping, and filesystem hardlinks (not a writable isolation boundary). If fixed VHDX creation/attachment cannot be supported with the installed privileged helper on the configured Windows edition, ForgeAI MUST disable OS-sandboxed execution and candidate installation on that system; no weaker directory fallback is allowed.

### 5.4 Persistent approved dependency volumes

Candidate/tool dependencies must survive the short-lived run VHDX so a verified draft can later be executed. They therefore reside on a separate **candidate-specific fixed VHDX** with a proposed 2 GiB virtual capacity and a 1 GiB post-install acceptance threshold for the logical installed tree. The 1 GiB value is not a write-time cap; Section 5.4 specifies its measurement and promotion consequence. The volume is created by the same helper, fixed-allocated, service-only at the backing-file level, and mounted read/write only for the explicitly approved installation transaction. After install succeeds and the tree manifest is recorded, the broker detaches and reattaches it read-only for import/verification and later approved tool execution. A child cannot remount or modify the backing image.

Each installation attempt uses a new candidate-volume identity; it never overwrites a previously successful draft’s dependency image. The 1 GiB logical installed-tree figure is a **post-install acceptance threshold**, not an enforced write quota: after the install Job is empty and the tree is immutable, the broker measures the installed files and rejects draft promotion if the total logical installed-file bytes exceed the threshold. The 2 GiB fixed VHDX capacity remains the hard storage boundary during installation. No claim is made that writes above 1 GiB are prevented while the Job runs. A failed install/test or threshold check remains non-runnable and may retain a quarantined candidate volume for repair evidence. Repair creates a new versioned volume; passing verification promotes only to draft and keeps tool approval separate. Volume deletion requires explicit candidate/draft deletion, no active Job references, verified detachment, broker-owned retention/quota checks, and successful reservation release under the single ledger in Section 5.3.

The proposed global cap is 16 persistent candidate/tool dependency volumes (32 GiB fixed allocation total). The broker reserves this capacity against host free space before creation and rejects new package candidates when the cap or reserve is reached; the user must explicitly remove an eligible candidate/draft to reclaim capacity. The 16-volume cap and 2 GiB capacity are provisional and require measurement. This persistent store is not counted as a run VHDX; each execution still gets a fresh run VHDX. VHDX attach, read-only enforcement, cross-run access isolation, hash stability, capacity reclamation and failure recovery require dedicated tests on the declared Windows configuration before package-dependent drafts are enabled.

## 6. IPC and bounded data contract

### 6.1 Backend-to-broker transaction protocol

The broker service is the native launcher endpoint. It uses one authenticated, full-duplex local named-pipe connection per transaction, with `PIPE_REJECT_REMOTE_CLIENTS`, restrictive service-SID DACLs, and the token/process checks in Section 3.2. Child stdin/stdout/stderr remain separate pipes. A frame is a four-byte unsigned little-endian body length followed by exactly that many strict UTF-8 JSON bytes without BOM. Maximums below apply to the encoded JSON body, excluding the four-byte prefix; receivers validate length before allocation.

The successful launch transaction has exactly four frames, in this order. The transaction ID is the same UUIDv4 across staging, preparation, handle issuance, `launch`, and `resolved_manifest` (Section 3.1). `client_nonce` is fresh for this launch pipe and `broker_nonce` is fresh for this launch transaction. A successful transaction consists of rows 1–4a; row 4b is an alternative terminal error frame and is never combined with a `result`.

| Slot | Direction/type | Exact closed schema (fields only) | Maximum encoded JSON body |
|---:|---|---|---:|
| 1 | Backend → broker `launch` | `protocol_version=1`, `type="launch"`, `request_id` (transaction UUIDv4), `run_handle` (base64url of exactly 32 random bytes), `client_nonce` (base64url of exactly 32 random bytes) | 4 KiB |
| 2 | Broker → backend `hello_ack` | `protocol_version=1`, `type="hello_ack"`, exact `request_id`, exact `client_nonce` echo, fresh `broker_nonce` (32 random bytes base64url), broker service instance ID, service PID, service SID, service version, signed image SHA-256 | 4 KiB |
| 3 | Backend → broker `resolved_manifest` | `protocol_version=1`, `type="resolved_manifest"`, exact `request_id`, exact `client_nonce`, exact `broker_nonce`, exact `run_handle`, canonical manifest SHA-256, `manifest` | 16 MiB |
| 4a | Broker → backend terminal `result` | `protocol_version=1`, `type="result"`, exact `request_id`, exact `client_nonce`, exact `broker_nonce`, `status`, `cleanup_state="VERIFIED"`, `child_exit_code`, `validated_result`, stdout/stderr byte counts, SHA-256 digests and bounded base64 tails, `resource_observations`, `volume_observations`, `job_observations`, bounded Win32/HRESULT code list | 768 KiB |
| 4b | Broker → backend terminal `error` (alternative at the next broker response turn; may end a failed transaction before slot 3) | `protocol_version=1`, `type="error"`, exact `request_id`, exact `client_nonce`, `broker_nonce` (null only if `hello_ack` was never sent; otherwise exact nonce), `reason`, `phase`, `cleanup_state`, bounded Win32/HRESULT code list | 16 KiB |

Rows 4a and 4b are different, strict, closed schemas. `result` has exactly the fields in row 4a. `child_exit_code` is an integer or null; `validated_result` is a schema-validated JSON value or null (maximum 256 KiB encoded). Stdout and stderr counts are unsigned byte counts; each digest is SHA-256; tails are at most 64 KiB raw stdout and 16 KiB raw stderr. `resource_observations` has exactly `duration_ms`, configured CPU rate units, configured Job commit limit bytes, peak Job commit bytes or null, configured process limit, and peak active process count. `volume_observations` has exactly run-volume GUID, capacity bytes, disk-full boolean, and candidate-volume GUID or null. `job_observations` has exactly `job_empty` (true), active member count (zero), and configured-limit digest. The code list has at most 16 numeric Win32/HRESULT values. `status` is exactly one of `COMPLETED`, `FAILED_CLEAN`, `TIMED_OUT`, `CANCELLED`, `OUTPUT_LIMIT_EXCEEDED`, `STORAGE_LIMIT_EXCEEDED`, or `PROTOCOL_ERROR`. `COMPLETED` additionally requires child exit code zero and a valid non-null workload result. Every other result status requires `validated_result=null`. A `result` is legal only after cleanup is fully verified; its cleanup state is always `VERIFIED`.

`error` has exactly the fields in row 4b; it has no `status`, child exit code, workload result, output tail, or resource observation fields. `request_id` and `client_nonce` are non-null because an error frame is sent only after a structurally valid `launch` with a valid transaction ID and nonce has been received. `broker_nonce` is null exactly when the broker did not send `hello_ack`; otherwise it must equal the nonce from that acknowledgement. `reason` is exactly one of `HANDLE_INVALID`, `HANDLE_EXPIRED`, `REPLAY`, `SCHEMA_INVALID`, `PROTOCOL_ERROR`, `POLICY_REJECTED`, `STAGING_FAILED`, `VOLUME_FAILED`, `PROFILE_FAILED`, `JOB_FAILED`, `PROCESS_FAILED`, `VERIFY_FAILED`, `CANCELLED`, `CLEANUP_PENDING`, or `INTERNAL_FAILURE`. `phase` is exactly one of `LAUNCH`, `HELLO_ACK`, `MANIFEST`, `STAGING`, `VOLUME`, `PROFILE_ACL`, `JOB`, `CREATE_SUSPENDED`, `ASSIGN`, `VERIFY`, `RESUME`, `EXECUTE`, `TERMINATE`, or `CLEANUP`. `cleanup_state` is exactly `NOT_STARTED`, `VERIFIED`, or `PENDING`. `NOT_STARTED` is valid only when no cleanup-managed resource was created; `VERIFIED` means all applicable child/Job/ACL/profile/volume cleanup required for that failure was checked and completed; `PENDING` means at least one required check or cleanup action is unresolved. `reason="CLEANUP_PENDING"` requires `phase="CLEANUP"` and `cleanup_state="PENDING"`. Every `error` is a failure and MUST NOT be interpreted as a successful run.

The preparation and staging schemas remain separate pre-transaction APIs in Section 3.1; they are not frames in this launch transaction. The handle-issued response uses the same transaction ID as `prepare_run` and launch, and the nonce for that preparation connection. Stage frames use the transaction ID and the single stage-connection nonce established by `stage_begin`; no stage nonce is reused as the launch nonce.

For any JSON frame, depth is at most 32; ordinary strings are at most 64 KiB UTF-8; relative content paths are at most 512 bytes UTF-8 with no absolute/device/ADS/traversal components. Generic arrays are at most 256 elements; `approval_refs` are at most 32, dependency artifacts at most 100, and manifest `content_entries` at most 10,000. The manifest SHA-256 covers its canonical UTF-8 representation. Reject duplicate keys, unknown fields, invalid UTF-8, non-finite/out-of-range numbers, invalid UUID/nonce/handle encodings, unsupported protocol versions, transaction-ID/nonce mismatch, excess entries, and manifest digest mismatch. No arbitrary command line, executable, user-supplied environment block, user-selected policy, or raw Python source appears in `launch`.

The backend authenticates the named-pipe server’s retained process handle, token, service SID, process creation identity, executable provenance, and registered service instance **before writing slot 1**. The broker authenticates the named-pipe client by retained process handle plus impersonated token/SID/provenance before accepting slot 1. `hello_ack` nonce echo provides freshness/binding only and is not authentication. The broker atomically consumes the handle only if `request_id` equals the handle record’s transaction ID and all service/run bindings match. Slot 3 must carry that same transaction ID, both launch nonces, handle, bundle, and exact broker-owned manifest; caller values never create authority.

Errors have one phase-specific rule. Before a valid `launch` is parsed (including unauthenticated pipe clients, malformed/oversized/truncated slot 1, or invalid nonce encoding), the broker closes without an IPC error frame. After a valid launch but before `hello_ack` is sent, the broker may send one terminal `error` in slot 2 with `broker_nonce=null`, then close. After `hello_ack`, the broker accepts exactly one slot-3 manifest; it does not send an unsolicited intermediate frame. A valid manifest is followed by exactly one terminal slot-4 `result` or `error`. If the manifest deadline expires or the backend disconnects, the broker terminates/cancels as applicable and may send terminal `error` with both nonces if the pipe is usable. An invalid acknowledgement causes the backend to close without sending the manifest; it never sends the handle to an unverified peer because the peer was authenticated before slot 1.

The legal successful state sequence is:

```text
PIPE_CONNECTED
  -> BROKER_PEER_PROCESS_HANDLE_AND_IDENTITY_VERIFIED_BY_BACKEND
  -> BACKEND_CLIENT_PROCESS_HANDLE_AND_IDENTITY_VERIFIED_BY_BROKER
  -> VALID_LAUNCH_RECEIVED_AND_HANDLE_ATOMICALLY_CONSUMED
  -> HELLO_ACK_SENT_AND_BACKEND_BINDING_RECHECKED
  -> MANIFEST_RECEIVED_AND_MATCHED_TO_TRANSACTION_AND_BROKER_RECORD
  -> RUN_PREPARED_AND_EXECUTED
  -> CLEANUP_VERIFIED
  -> ONE_RESULT_SENT
  -> PIPE_CLOSED
```

For errors, a valid launch may transition directly to one terminal `error` instead of `hello_ack`; it has a null `broker_nonce`. After `hello_ack`, a terminal error may end the exchange before a manifest only on a manifest-deadline/control failure, or may follow a received manifest in the terminal response position (slot 4). In either case it carries the exact broker nonce. `error` is terminal in every phase. No second terminal frame is permitted. A `result` may only follow verified cleanup. If cleanup is unresolved, no result is sent: the broker records `CLEANUP_PENDING` and sends an `error` with `reason="CLEANUP_PENDING"`, `phase="CLEANUP"`, and `cleanup_state="PENDING"` if possible. That response cannot contain a success status/result because the `error` schema has neither field.

Duplicate, reordered, unknown, or extra frames are protocol errors. The backend sends one `launch`, waits for either `hello_ack` or a terminal slot-2 error, sends one manifest only after validating `hello_ack`, then sends nothing further. The broker accepts exactly one manifest and never interprets data after a terminal frame as another transaction. A queued/in-flight manifest after a terminal error is discarded; the backend stops writing and closes on any terminal error. On detecting extra frames before terminal completion, the broker terminates the active Job if one exists, verifies emptiness, and sends one terminal error if the pipe remains usable.

EOF and cancellation rules:

- The full-duplex pipe has no directional half-close. Backend stops writing after slot 3. Broker sends one terminal frame, flushes, and closes its endpoint. The backend accepts completion only after a valid terminal frame followed by EOF; EOF before a terminal frame is failure/cancellation, never success.
- EOF before a valid launch is closed without an IPC error. EOF after valid launch but before a manifest is cancellation/failure; no child resumes, and any created Job/resources are handled under Section 9. EOF/disconnect during execution cancels the complete Job; if the pipe is gone, the broker records status and does not claim the backend received it.
- Broker disconnect before terminal response is unknown completion to the backend and failure, never success; the guard and restart recovery follow Section 9. Extra bytes after a terminal frame are invalid and cannot create a second transaction.
- Frame lengths are checked against the per-type limits before allocation. Invalid JSON, duplicate keys, extra fields, unknown enums, invalid transaction/nonces, and incomplete frames are rejected. Where a valid launch exists and the pipe remains safe, send one schema-valid terminal `error`; otherwise close. Invalidate/revoke the handle on any attempted launch; no ordinary-process fallback is allowed.
- Failure before Job creation removes only resources whose exact identity and unattached/not-in-use state are verified. Failure after Job creation requires verified zero members. Failure after suspended child creation never resumes; terminate the process/Job and wait for zero members. Failure after resume terminates the whole Job. If emptiness cannot be proven, preserve all dependent resources and enter `CLEANUP_PENDING`.

Handshake deadlines are 5 seconds for connection and process identity validation, 5 seconds from slot 1 to `hello_ack` or terminal error, and 5 seconds from `hello_ack` to complete slot 3. Snapshot/VHD preparation uses Section 2.4 deadlines and the proposed 120-second VHD create/attach ceiling. Each deadline is monotonic and starts once; retries do not reset it. The Section 2 workload deadline starts at child resume and includes bounded output drain. Termination/Job-empty verification receives a separate 10-second initial grace; thereafter `CLEANUP_PENDING` is failure and recovery may continue without claiming completion. Backend cancellation is pipe disconnect, not a new in-band message.

**Normative error examples** (UUIDs/nonces are illustrative; omitted from neither schema):

Early handle rejection before acknowledgement (terminal slot 2):

```json
{"protocol_version":1,"type":"error","request_id":"11111111-1111-4111-8111-111111111111","client_nonce":"AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA","broker_nonce":null,"reason":"HANDLE_INVALID","phase":"LAUNCH","cleanup_state":"NOT_STARTED","win32_hresult_codes":[]}
```

This `HANDLE_INVALID` example denotes a structurally valid transaction ID with no matching broker-owned run record or cleanup-managed resources. An expired/revoked handle with an existing staged volume instead reports `cleanup_state="VERIFIED"` only after that volume is detached/deleted and its reservation released, or `cleanup_state="PENDING"` with `reason="CLEANUP_PENDING"` if any check remains unresolved.

Cleanup could not be verified after execution (terminal slot 4; never success):

```json
{"protocol_version":1,"type":"error","request_id":"11111111-1111-4111-8111-111111111111","client_nonce":"AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8","broker_nonce":"AQIDBAUGBwgJCgsMDQ4PEBESExQVFhcYGRobHB0eHyA","reason":"CLEANUP_PENDING","phase":"CLEANUP","cleanup_state":"PENDING","win32_hresult_codes":[5]}
```

Use **Newtonsoft.Json (Json.NET)** pinned to an exact maintained release and assembly hash compatible with the service target runtime. Set duplicate-property rejection, bounded depth/length, strict numeric/encoding behavior, and the exact closed schemas above. Do not write a custom JSON parser. The chosen exact release must be reviewed/pinned before implementation; parser upgrades require security review and regression tests.

Use **Newtonsoft.Json (Json.NET)** pinned to an exact maintained release and assembly hash compatible with the service target runtime. Set duplicate-property rejection, bounded depth/length, strict numeric/encoding behavior, and explicit schemas. Do not write a custom JSON parser. The chosen exact release must be reviewed/pinned before implementation; parser upgrades require security review and regression tests.

### 6.2 Native-to-Python child protocol and streams

The broker creates three distinct child pipes:

1. **Child stdin:** one bounded JSON request envelope produced by the trusted launcher from the authorized manifest; it is not the backend/native frame. The launcher serializes with the selected parser and closes stdin after the one message.
2. **Child stdout:** arbitrary child bytes, including the fixed harness’s result envelope. It is never used as backend/native control transport.
3. **Child stderr:** arbitrary diagnostics, independently bounded and never parsed as a control response.

The fixed trusted harness emits exactly one result JSON envelope on stdout, with a schema/version/status and bounded result object. The broker accepts it only if exit status is expected, there is exactly one complete envelope with no trailing non-whitespace bytes, strict encoding/schema/type/size validation succeeds, and it matches the request ID/run nonce as applicable. A generated tool’s return value is data inside the harness envelope and is validated against the declared result contract; it cannot set authorization or cleanup status. Any malformed/duplicate/extra result is a failed workload.

The broker drains stdout and stderr concurrently in fixed-size chunks under one monotonic deadline, with independent counters and bounded queues. No unbounded `ReadToEnd()` or post-hoc-only caps are allowed. Child stdin writers must be cancellable and cannot block deadline enforcement. Pipe errors, early EOF, incomplete envelopes, excess bytes, invalid encoding, or a pipe retained by a descendant are distinct failure reasons.

### 6.3 Limits, cancellation and overflow

Per-workload child stdin/stdout/stderr limits are in Section 2. Control frame limits are separate. Stream caps count raw bytes before decode. On output overflow, the broker stops accepting data, invokes `TerminateJobObject`, verifies Job emptiness, and returns a `result` with status `OUTPUT_LIMIT_EXCEEDED` only after cleanup is verified. If cleanup cannot be verified, it sends no `result`; it returns a terminal `error` with reason `CLEANUP_PENDING` and cleanup state `PENDING` under Section 6.1, or closes the pipe and records the pending state if transport is unusable.

The broker owns the execution deadline and ignores any extension supplied by a caller. Cancellation, timeout, malformed result, pipe failure, and overflow terminate the complete Job. Readers/writers must be cancellation-safe; closing one pipe must not prevent draining/closing the others. All errors and output tails returned to the backend are bounded and escaped by the selected JSON parser.

## 7. Network policy and feature gates

### 7.1 Current status and intended policy

Network isolation remains **UNPROVEN**. Zero capability SIDs, socket errors, timeouts, listener behavior, or firewall rule-registration events alone do not prove that AppContainer policy caused a denial. No network capability is added by this contract.

Intended sandbox policy is no network access for ToolFactory verification/execution, Python project test/execution, workspace script execution, candidate installation, and candidate import/verification. Candidate installation receives a local approved wheelhouse. Trusted artifact acquisition is a separate explicitly approved host operation and is not evidence that sandboxed Python is network-isolated.

### 7.2 Workflow gating while unproven

- Any workflow whose authorization or safety case depends on proving that generated code cannot communicate over a network MUST remain disabled until independent causal evidence satisfies Section 7.3.
- In particular, external-network-dependent generated tools/projects, automatic verification/repair that assumes no network access, and any “safe offline execution” claim are disabled. A network-using package’s import/verification and any draft promotion that requires network denial are disabled.
- Local-only workloads may proceed only under an explicit product/security decision that accepts the residual network risk and presents the limitation; they MUST NOT be labeled network-isolated. Production integration requiring the stated no-network guarantee is blocked while it remains unproven.
- Artifact fetching may proceed only through the separate trusted, user-approved and hash-pinned acquisition workflow in Section 5.1; it does not grant the sandbox network access.

### 7.3 Evidence threshold

Before a network-denial claim, tests must include host positive controls and sandbox tests for socket creation, loopback bind/listen, host-to-sandbox and sandbox-to-host TCP, TCP request/reply, and UDP send/receive, reporting Winsock/Win32 errors and outcomes separately. Tests must correlate process/AppContainer identity, endpoint, protocol, timestamps, and read-only WFP/firewall diagnostics or other causal policy evidence; must distinguish policy from firewall, endpoint absence, loopback filtering, and test defects; and must repeat on every claimed Windows configuration. Timeouts or inconclusive telemetry remain inconclusive. No firewall changes, exemptions, or network capability additions are permitted to make tests pass.

## 8. Supported environment

### Recorded test evidence

- Windows 11 Home Single Language x64, version 26H2, build 26300.9974.
- CPython 3.13.14 x64.
- The standalone AppContainer, Job Object, combined launcher, and Python runtime tests were recorded on this one host. Existing results are not changed by this specification. Network isolation is not proven.

### Proposed initial support gate

The first support target remains only the recorded Windows edition/build and CPython implementation/version/architecture, and requires an elevated one-time installer to register the backend, broker, cleanup guard and restricted volume helper. Normal runs use the installed services as a standard user without per-run elevation. The Windows Virtual Disk APIs are documented for Windows client systems and `AttachVirtualDisk` requires `SE_MANAGE_VOLUME_PRIVILEGE`; Microsoft documentation does not establish this exact Windows 11 Home Single Language build, service-account setup, mounted-volume AppContainer ACLs, or disk-full behavior as tested. Those tests are mandatory before enabling the feature on this machine. If the required service privilege cannot be installed or the fixed VHDX path fails, OS-sandboxed workloads and candidate installation are unavailable and fail closed. All other Windows editions/builds, Python versions/implementations/architectures, and launcher/runtime combinations fail preflight until separately tested. Linux requires a separate platform security backend; no unsandboxed fallback is allowed.

## 9. Failure and cleanup state machine

### 9.1 Launch and cleanup state machine

```text
STAGE_BEGIN (backend service authenticated; approval references validated)
  -> TRANSACTION_ID_BOUND_AND_STORAGE_RESERVED_IN_BROKER_LEDGER
  -> FIXED_VHDX_CREATED_ATTACHED_AND_VERIFIED
  -> STAGING_FILES_STREAMED_AND_HASHED_INSIDE_VHDX
  -> STAGE_COMMIT_VERIFIED
  -> PREPARE_RUN (manifest/approval record registered)
  -> RUN_HANDLE_ISSUED (60-second TTL; broker state only)
  -> BROKER_RECOVERY_RECORD_AND_GUARD_EVENT_FILE_DURABLY_FLUSHED
  -> LAUNCH (message 1)
  -> HELLO_ACK (message 2; broker identity was authenticated before message 1)
  -> RESOLVED_MANIFEST (message 3; matches broker record)
  -> RUN_VOLUME_REVALIDATED
  -> PROFILE_ACLS_AND_NAMED_JOB_CONFIGURED
  -> GUARD_HANDLE_DUPLICATED_AND_ACKNOWLEDGED
  -> CHILD_CREATED_SUSPENDED_AND_ASSIGNED
  -> TOKEN_HANDLES_LIMITS_CONTENT_AND_VOLUME_VERIFIED
  -> RESUMED
  -> RUNNING_WITH_BOUNDED_IPC
  -> TERMINATING
  -> JOB_EMPTY_VERIFIED_BY_BROKER_AND_GUARD
  -> CHILD_HANDLES_CLOSED
  -> ACLS_RESTORED_AND_PROFILE_CLEANED
  -> RUN_VHDX_DETACHED_VERIFIED_AND_DELETED
  -> RUN_RESERVATION_RELEASED_AFTER_VERIFIED_DELETION
  -> CANDIDATE_VHDX_DETACHED_AND_RETAINED_OR_EXPLICITLY_DELETED
  -> TERMINAL RESULT (only if cleanup is verified; otherwise terminal ERROR)
```

Any authorization, channel, schema, hash, volume, quota, staging, ACL, profile, Job, token, handle, content, or policy failure prevents resume or terminates the entire Job. Before resume, the broker recovery record and guard-event file must be durably flushed, and the storage reservation must be committed to the appropriate active/retained state. The broker owns the named Job handle, child process/thread/pipe handles, mounted-volume identity, ACL restoration authority, AppContainer cleanup, authoritative recovery journal, storage ledger, and terminal state. The cleanup guard receives only its restricted Job rights, the pre-opened append-only event-file handle for that run, and a signal channel to the broker; it cannot restore ACLs, change policy, reconcile the authoritative journal/ledger, detach/delete VHDX files, or approve results. The backend does not own cleanup handles.

### 9.2 Required lifecycle behavior

| Event | Required broker/guard behavior |
|---|---|
| Unconsumed run-handle expiry/revocation | Broker prevents launch, records the transaction as expired/revoked, detaches/deletes the exact staged run VHDX, and releases its reservation only after verified deletion. If any identity, detach, deletion, or ledger check is unresolved, it retains the volume/reservation and records `CLEANUP_PENDING`; a pre-ack terminal `error` has a null `broker_nonce`. |
| Normal completion | Broker stops accepting child output at caps, obtains child exit, and independently verifies zero Job members using its handle and guard observation. It closes child handles, authorizes ACL/profile cleanup, asks the volume helper to detach and verify the exact run VHDX, then deletes it by file identity. Only after verified deletion does it mark the run reservation released. A persistent candidate/tool dependency VHDX is detached and retained read-only after its manifest is committed; its reservation remains charged. Deletion requires explicit candidate/draft removal, no active Job/reference, verified detachment, and verified file deletion before release. It sends terminal `result` only after every required cleanup check succeeds. |
| Backend termination/disconnect | Broker treats the transaction disconnect as cancellation, calls `TerminateJobObject`, and asks the guard to verify emptiness. Broker retains ownership and completes safe cleanup; no response is assumed by the dead backend. |
| Launcher/worker forced termination | Production has no separate transient launcher process; the service is the launch authority. If a broker worker thread/process fails while the service remains alive, the service/guard retains the named Job handle and terminates/waits. |
| Child timeout/forced termination | Broker calls `TerminateJobObject`, waits/query-checks the entire Job through both handles, then proceeds to cleanup. Root PID exit alone is not sufficient. |
| Broker service failure | Cleanup guard uses only its duplicated Job handle to terminate/query, appends fixed-schema observations to the pre-opened per-run event file, and signals the service. It cannot write the broker journal or clean resources. On restart, broker reconciles its durable pre-resume record and guard events, then verifies Job emptiness and volume state before cleanup. |
| Cleanup guard failure | Broker retains its own Job handle, terminates/query-checks the Job, records guard loss, and verifies emptiness itself. It does not rely on the guard acknowledgement after guard loss. If the broker also fails, the durable pre-resume record and last valid guard event remain for recovery. |
| Broker and guard simultaneous failure | Last-handle close invokes kill-on-close, but proves neither termination nor emptiness. The pre-resume broker record remains durable; a missing/torn guard event is treated as no verified observation. No ACL/profile/VHD cleanup or reservation release occurs. The restarted broker treats the run as `CLEANUP_PENDING` and reconciles Job and VHD identity before proceeding. |
| Broker restart | Before accepting new reservations or launches, service startup reads and validates the authoritative journal, guard events, ledger, service/boot identity, and exact VHDX identities. It reopens the per-run named Job with service-only ACL or queries the live guard. It proceeds only after verified emptiness; otherwise resources and reservations stay pending. |
| Windows restart/unexpected shutdown | After a verified boot-ID change, prior-boot processes cannot remain alive, but this alone does not prove a VHD is detached, identify its current mount state, or authorize deletion. The broker verifies the old record/boot ID, exact VHDX file and volume identities, no current attachment/use, and ledger consistency before cleanup/release. Any uncertainty remains pending. |
| Original Job cannot be queried | Same boot: retain mounted volume, ACLs, profile, journal, guard events, and backing file; do not restore or delete. Recovery waits for successful named-Job reopen or a live guard. After a verified boot-ID change, the prior process tree is gone, but cleanup still requires exact volume identity and verified detachment/no current use. Failure remains pending. |

The broker maintains the authoritative durable recovery journal and transactional storage ledger; the guard holds only the per-run append-only event handle described in Section 4.4. Both records identify transaction/run ID, boot ID, Job identity, process observations, exact VHDX/volume/file identities, ACL/profile state, errors, and completed actions without clear run handles. `KILL_ON_JOB_CLOSE` is defense in depth only; it does not prove Job emptiness or authorize storage cleanup. No failure path resumes a child, retries in an ordinary process, releases an uncertain reservation, or silently raises limits.

Terminal workload outcomes are `COMPLETED`, `FAILED_CLEAN`, `TIMED_OUT`, `CANCELLED`, `OUTPUT_LIMIT_EXCEEDED`, `STORAGE_LIMIT_EXCEEDED`, and `PROTOCOL_ERROR`; these may be returned as `result` only after cleanup is verified. `CLEANUP_PENDING` is a recovery state, never a result status. If cleanup exceeds the initial grace or any required check is unresolved, the broker records `CLEANUP_PENDING` in its authoritative journal and may send only a bounded terminal `error` with reason `CLEANUP_PENDING`, phase `CLEANUP`, and cleanup state `PENDING`; it MUST NOT send a `result` or success-shaped field. Guard recovery continues independently and can append observations but cannot turn pending cleanup into success.

## 10. Decisions remaining before production integration

The A.6 revision addresses all A.5 specification findings; this does not verify implementation feasibility or approve Stage B. The following remain implementation prerequisites and review gates:

1. **HIGH — Volume helper validation:** Test the exact Virtual Disk API, privilege assignment, fixed VHDX allocation, attach/detach, AppContainer access, ACLs and disk-full behavior on Windows 11 Home Single Language build 26300.9974. If unsupported, disable the feature on that configuration.
2. **HIGH — Service security:** Implement/review service SIDs, the pre-launch process-handle identity checks, pipe DACLs, backend compromise behavior, service recovery actions, and privileged volume-helper attack surface.
3. **HIGH — Guard/job recovery:** Test the restricted Job rights and append-only event-file ACL, pre-resume durable record flush, torn/partial journal handling, `OpenJobObject` after broker restart, simultaneous broker/guard failure, Job emptiness proof, and reboot recovery. No behavior is assumed from the prototype.
4. **HIGH — Fixed-disk capacity/accounting:** Benchmark preallocation time and disk use; validate the provisional 44 GiB ForgeAI ceiling, ledger serialization/crash recovery, per-workload capacities, host reserve, and volume suitability. Reject compressed/EFS host volumes and allocation failures.
5. **MEDIUM — Runtime file-count policy:** Runtime-created file count is intentionally advisory, not a security quota. If a future product requirement needs a hard count, select a separately reviewed and tested mechanism; do not infer it from the VHDX byte cap.
6. **HIGH — Staging ingestion protocol:** Implement and test the bounded stage-bundle begin/file/commit messages, unified transaction ID, per-connection nonce, chunk sizes, upload EOF, hash verification, cancellation and volume-full behavior. No host-side unbounded spool or caller path may be introduced.
7. **HIGH — Trusted artifact fetcher:** Review allowed package indexes, redirects/TLS, DNS/IP restrictions, artifact retention, and hash approval UI. Host fetcher risks remain separate.
8. **HIGH — Installer details:** Pin/test a specific pip artifact and isolated invocation, ZIP validation, wheel compatibility, exact closure, and proof no package/build code runs outside the Job before enabling candidate installs.
9. **MEDIUM — Measured runtime limits:** Benchmark provisional memory, CPU, execution, stream, file-count/admission, and path-depth limits on a fixed corpus. CPU units/tolerance and thread/handle limits must be selected.
10. **MEDIUM — Profile lifecycle and release:** Select per-run versus reusable AppContainer profiles, CI signing/provenance/update/revocation process, and supported-user permissions.
11. **MEDIUM — Project export:** Approve proposal format, conflict handling, and content review for explicit output promotion.
12. **MEDIUM — Network:** Network remains UNPROVEN. Any workflow whose safety depends on verified denial remains disabled; decide residual risk for local-only workloads without changing that evidence status.

## 11. Stage B acceptance criteria

Stage B completion requires code review and evidence for all applicable criteria; this specification alone satisfies none:

- An elevated installer registers backend, broker, cleanup guard and narrow VHD helper under distinct service SIDs. Standard-user runs work without per-run elevation; uninstalled/unsupported configurations fail before child creation.
- Broker-issued handles are unguessable, one-use, expiring, atomically bound to the same transaction ID across staging/preparation/issuance/launch/manifest, authenticated to the broker transaction, bound to authorization and immutable content, absent from frontend/logs, and protected against replay. Tests cover ID mismatch, races, expiry, revocation, client SID/PID/image spoofing, PID reuse, peer exit, and unauthorized pipe clients.
- The successful launch transaction uses exactly `launch`, `hello_ack`, `resolved_manifest`, and one `result`. Terminal `error` is a separate exact schema and may replace the broker’s next response under Section 6.1 phase rules. Preparation messages remain separate and specified. Every type/direction frame cap, exact result/error schema, nonce nullability, EOF, duplicate/unknown/trailing frame, timeout, malformed input, cancellation/disconnect and pre/post-Job failure is tested against the shared schema/state machine. `CLEANUP_PENDING` can only be represented by a non-success `error`, never a `result`.
- Backend and broker authenticate service identities independently of nonce echo. Both retain process handles and verify process creation identity, token/SID, executable file identity/signature/hash, and registered service instance; the backend completes this check before sending `launch` or the run handle.
- A pinned Newtonsoft.Json assembly rejects duplicate keys and malformed/oversized/truncated frames; the exact parser/version/hash is in release provenance. No custom parser is used.
- Backend/broker control IPC never shares child stdin/stdout/stderr. Child floods, malformed/extra result envelopes, retained pipes, invalid result fields and backpressure terminate the whole Job within bounded buffers/deadlines.
- Fixed-size, full-physical-allocation VHDX creation, attach, mount without drive letter, ACLs, virtual capacity, disk-full handling, detach and deletion are demonstrated on Windows 11 Home Single Language build 26300.9974 with the installed broker/helper identities. Test sparse files, ADS, metadata, concurrent writes, simultaneous run reservation, host reserve, compressed/EFS rejection and interruption. If not demonstrated, OS-sandboxed workloads remain disabled on that configuration.
- Run-volume capacity never grows after creation. One broker-owned transactional ledger reserves both run and persistent candidate volumes before helper creation, holds reservations through `CLEANUP_PENDING`, and releases them only after verified deletion (or retains candidate-volume charges). Concurrent create/delete/recovery requests cannot exceed the provisional 44 GiB aggregate virtual capacity or the separately computed physical-allocation budget/host reserve. Input file-count/path-depth limits are hard snapshot admission checks. Runtime-created file-count values are advisory, never hard quotas; the VHDX capacity is the hard writable-storage boundary. The 1 GiB installed-tree value is a post-install acceptance threshold, not a write-time quota.
- Snapshot staging copies exact approved bytes into service-owned VHDs, verifies hashes/file IDs, rejects traversal/reparse points, does not preserve hardlinks/ACLs, and passes synchronized source-swap/parent-rename races. Canonical project/workspace data remains unchanged.
- Project tests/execution use full private copies; modifications are discarded unless separately proposed and approved. Generated active web preview remains disabled until its separate browser-origin policy is implemented.
- Candidate artifact resolution is explicitly approved for the full pinned/hash-verified wheel closure. A pinned installer runs only inside AppContainer + Job; no package code executes during host acquisition; install is offline/candidate-specific; installed-tree manifest is immutable and rechecked before verification.
- Suspended child is assigned and token, exact capabilities, membership, limits, handles, process image and content are verified before resume; injected failures prove no Python marker executes.
- Broker and cleanup guard hold their precisely scoped Job handles before resume; the broker recovery record and per-run guard-event file are durably flushed before resume. Failure injection covers broker failure, guard failure, simultaneous failure, torn records, forced worker termination, child timeout, VHD detach failure, and Windows restart. No ACL/profile/VHD cleanup occurs without verified Job emptiness and volume detachment; when the Job cannot be queried, resources and reservations remain pending.
- Production process count stays one; a separate fixed test-only policy proves descendant containment without being present/selectable in release builds.
- Network remains marked **UNPROVEN** until Section 7.3 evidence establishes causation on each supported environment. Workflows requiring verified denial remain disabled until then.
- Existing Stage 3A scanner behavior and server-side package approval, candidate state, separate tool approval, workspace proposal approval, and project workflows retain direct-API regression coverage.
- Results report pass/fail/skipped/inconclusive separately, OS/Python/service/artifact identity and hashes, policy version, exact Windows error codes, Job-empty/VHD state, and cleanup status.

**No proposed control is claimed implemented or verified.** This A.6 specification resolves the A.5 findings at the design level; Windows 11 Home VHDX/service/ACL behavior, package installation, measured resource limits, signing, and production integration remain unverified gates in Section 10. Network isolation remains **UNPROVEN**.
