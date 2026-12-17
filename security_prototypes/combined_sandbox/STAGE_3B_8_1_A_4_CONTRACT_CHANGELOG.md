# ForgeAI Stage 3B.8.1-A.4 — Contract Changelog

**Purpose:** Record the specification decisions made for the four BLOCKER findings in the A.3 independent review.  
**Status:** Documentation-only revision. No proposed control is claimed implemented or verified.  
**Review outcome requested:** Independent review before Stage B; this changelog does not approve Stage B.

## Blocker resolution summary

| Finding | A.4 disposition |
|---|---|
| B-1: Inconsistent IPC sequence and framing | Resolved at specification level: four normal launch-transaction messages; preparation/staging exchanges explicitly separate; type/direction-specific caps, schemas, transitions, EOF/disconnect and error behavior defined. |
| B-2: Same-user deployment and handle trust | Resolved at specification level: production uses installed backend and broker Windows services under distinct service SIDs; administrator installation, service identity checks, protected named pipes, service-owned handles, TTL, replay/revocation and redaction are specified. Backend compromise limits are stated. |
| B-3: Cleanup owner may disappear | Resolved at specification level: broker owns process/Job/volume/ACL/profile cleanup; cleanup guard retains a restricted duplicate Job handle before resume; lifecycle behavior covers backend, broker, guard, child, restart and unqueryable Job cases. Resources stay pending without proof of emptiness. |
| B-4: No hard per-run disk quota mechanism | Resolved at specification level for byte capacity: fixed-size, full-physical-allocation VHDX volumes with bounded virtual capacity are selected. Run volumes and persistent candidate dependency volumes are separate. Feature remains disabled until the documented setup works on the declared machine. Runtime-created file-count is explicitly not claimed as a hard quota. |

## B-1 — One transaction protocol

**Decision:** The broker service is the native launcher endpoint. The normal launch transaction contains exactly:

1. Backend → broker: `launch`.
2. Broker → backend: `hello_ack`.
3. Backend → broker: `resolved_manifest`.
4. Broker → backend: one terminal `result` or `error`.

`hello_ack` includes a fresh broker nonce and service identity. The nonce binds this connection but is not treated as authentication; backend/service SID, live PID/token, signed image/hash, and protected pipe ACL checks establish identity. The broker consumes a 60-second run handle at launch, and sends no manifest until the backend verifies the service identity. Exact schemas, strict parsing, bounds per direction/type, malformed/duplicate/out-of-order handling, pipe disconnect cancellation, deadlines, and failure-phase termination are recorded in the contract.

Pre-transaction staging and `prepare_run` exchanges are explicitly separate. Staging streams bounded file entries directly into the run VHDX; it creates no unbounded host spool. These setup operations do not change the four-message launch sequence.

**Contract sections changed:** Sections 3.1–3.5, 6.1–6.3, 9.1, and 11. Section 3.1 defines service-issued handle/preparation and staging records; Section 6.1 defines the four launch messages and limits; Section 3.5/9 define launch and failure order.

## B-2 — Separately installed broker/service model

**Decision:** Production uses a separately installed broker service and backend service under distinct service SIDs, with a separate restricted volume helper and cleanup guard. A one-time elevated installer registers services, protects state roots, configures recovery, and assigns the required VHD attachment privilege. Normal user operations run through the backend service without per-run elevation. The frontend cannot access broker pipes or receive run handles.

The broker validates backend token/PID/image/service identity and binds handles to approval references, manifest digest, workload and policy. Handles are random 256-bit values, expire in 60 seconds, are atomically single-use, revocable, stored as keyed digests in protected state, and redacted from API responses/logs. The broker trusts the backend service for application-level approval decisions; a compromised backend can request malicious workloads within fixed broker policies and authorized input roots. The broker does not claim to preserve application authorization integrity after backend compromise; that would require a separate approval-signing authority.

**Trade-off:** This adds administrator-required installation, service maintenance, release signing, and service recovery. It gives the broker a distinct service identity from desktop same-user processes and creates a durable place to own handles and Job objects. Direct same-user launch is prohibited in production and development; there is no fallback.

**Contract sections changed:** Sections 3.1–3.5, 4.1/4.4, 6.1, 8, 9, 10 and 11.

## B-3 — Durable cleanup owner and failure lifecycle

**Decision:** The broker owns child process/thread/pipe handles, named Job handles, mounted-volume identities, ACL restoration authorization, AppContainer cleanup, recovery state and terminal outcomes. A restricted cleanup-guard service holds a duplicate Job handle before resume and can query/terminate the Job, but cannot change policy, restore ACLs, detach/delete VHDX, or approve results. Both handles are protected by per-run Job DACLs.

The contract defines normal completion, backend disconnect, broker failure, guard failure, child timeout/forced termination, service restart, unexpected Windows restart, and recovery when the original Job cannot be queried. `KILL_ON_JOB_CLOSE` is defense in depth, never proof of emptiness. Same-boot recovery cannot restore ACLs or remove profiles/volumes without a valid query proving zero members; it retains resources as `CLEANUP_PENDING`. After reboot, the service still verifies volume identity/detachment before cleanup.

**Contract sections changed:** Sections 3.2/3.4/3.5, 4.4, 9.1–9.2, and 11.

## B-4 — Hard byte quota using fixed VHDX volumes

**Decision:** Each run uses a fixed-size, full-physical-allocation VHDX, mounted without a drive letter. Run-specific inputs and writes live inside its NTFS volume. Writes cannot exceed the volume capacity; dynamic/sparse VHDX, directory polling, host free-space checks, and Job Objects are rejected as the hard per-run quota mechanism. The broker reserves/preallocates capacity before launch, limits active run volumes to four initially, maintains a host free-space reserve, and fails closed on volume creation/attachment/verification failure.

Candidate/tool dependencies persist on a separate candidate-specific fixed VHDX (provisional 2 GiB capacity, 1 GiB logical package tree). It is writable only during an explicitly approved install, then detached and mounted read-only for verification/execution. A provisional global cap of 16 persistent candidate/tool volumes bounds ForgeAI’s preallocated dependency storage. A successful candidate can remain a draft with its dependency tree while the separate tool approval remains required.

Microsoft documentation supports VHD APIs on Windows client systems and states that `AttachVirtualDisk` requires `SE_MANAGE_VOLUME_PRIVILEGE`; VHD documentation distinguishes preallocated fixed disks from dynamically expanding disks. The docs do not verify the exact Windows 11 Home Single Language build, service identity/privilege setup, AppContainer ACLs, or end-to-end lifecycle. Stage B must test those on the declared machine; if the privileged helper or VHD path fails, OS-sandboxed workloads and package installation are disabled with no directory fallback. The service requires an elevated one-time install.

The fixed virtual capacity bounds bytes, including sparse-file allocations, alternate data streams, filesystem metadata and concurrent writes inside the volume. It does not impose a hard limit on runtime-created file count. Input snapshot counts remain hard admission limits; generated runtime file-count thresholds are advisory until a separate filesystem enforcement mechanism is selected and tested.

**Contract sections changed:** Sections 2.1–2.4, 3.1–3.5, 4.1–4.4, 5.3–5.4, 8–11.

## Additional consistency changes

- Workload table distinguishes each run VHDX from persistent candidate/tool dependency VHDX.
- Python projects retain full private copies, canonical source remains unchanged, runtime changes are discarded by default, and output promotion still requires a separate proposal and explicit approval.
- Package approval remains separate from tool approval; package verification can create only a draft.
- Production process limit remains one; a separate non-release test-only Job policy remains available for descendant tests.
- Generated active web preview is disabled until a separate browser-origin/content policy is reviewed and implemented.
- Network isolation remains **UNPROVEN**. Workflows relying on verified network denial remain disabled.
- Section 11 acceptance criteria now cover service authentication, message state, VHDX behavior, recovery ownership, hard byte caps, and the explicit runtime file-count limitation.

## Remaining HIGH decisions and implementation prerequisites

1. **Windows Home VHD validation:** Exercise fixed VHDX creation/full allocation, attach/detach, `SE_MANAGE_VOLUME_PRIVILEGE` assignment, NTFS formatting, mounted-volume ACLs, AppContainer access, disk-full behavior, ACL restoration and cleanup on Windows 11 Home Single Language build 26300.9974. No support claim before these tests.
2. **Broker/guard service implementation:** Review service SID configuration, pipe impersonation/client identity validation, image provenance, recovery actions, named Job object namespace/DACL, handle duplication, service crashes, restart and reboot behavior.
3. **Privileged helper review:** Minimize and review the service component holding volume-management privilege; test that it accepts only broker-authorized run IDs/capacity classes and paths under its protected root.
4. **Runtime file-count cap:** Decide whether to add a separately enforced filesystem control or retain file count as an advisory/functional limit. Do not describe it as a hard quota without evidence.
5. **Resource and disk capacity measurement:** Benchmark provisional run/candidate VHD sizes, preallocation latency, concurrency/reserve policy, CPU/memory/time/stream limits, and supported workload sizes.
6. **Package supply chain:** Pin and test the pip artifact/invocation; verify full transitive wheel closure, hash checks, archive validation, host fetcher allowlists/redirect/DNS/TLS behavior, and that package code does not execute outside the sandbox.
7. **Staging API hardening:** Implement `stage_begin`/`stage_file`/`stage_commit` with exact byte caps, hash/EOF tests, disconnect cleanup, and no unbounded host spool.
8. **Release provenance:** Pin the Json.NET assembly, sign broker/backend/helper artifacts, define publisher trust and revocation, and test clean standard-user operation after elevated install.
9. **Profile lifecycle and promotion:** Test per-run/reusable AppContainer cleanup, persistent candidate volume deletion/reclamation, draft retention and explicit project output promotion.
10. **Network policy:** Keep network isolation **UNPROVEN**. Run causal tests per Section 7.3 before enabling workflows whose safety depends on denial.

## Review status

B-1, B-2, B-3 and B-4 are resolved at the **specification level**. VHDX and service compatibility on the declared Windows Home machine are not yet demonstrated. The revised contract is ready for another independent review, not Stage B approval. No code or tests were run for A.4, and no proposed control is claimed implemented or verified.
