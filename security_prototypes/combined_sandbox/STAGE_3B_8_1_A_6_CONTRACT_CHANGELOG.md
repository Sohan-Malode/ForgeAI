# ForgeAI Stage 3B.8.1-A.6 — Security Contract Changelog

**Purpose:** Record the specification changes responding to the A.5 independent review.  
**Status:** Documentation-only revision. No proposed control is claimed implemented or verified.  
**Review status:** A.6 resolves the A.5 specification findings as written and is ready for another independent review. It does not approve Stage B implementation.

## Finding-by-finding disposition

| A.5 finding | A.6 disposition | Contract sections |
|---|---|---|
| BLOCKER — Terminal `result`/`error` schema contradiction | **Resolved at specification level.** `result` and `error` now have separate exact closed schemas and separate size caps. Errors have no status/result fields. A result requires verified cleanup; unresolved cleanup is only a non-success `error` with reason `CLEANUP_PENDING`. Phase-specific nonce nullability and examples are defined. | 6.1, 6.3, 9.1–9.2, 11 |
| BLOCKER — Guard journal permissions conflict with recovery duty | **Resolved at specification level.** Broker service SID is sole creator/authoritative writer/reconciler. It durably writes the run record and creates a per-run guard event file before resume. Cleanup guard SID receives only append-data and synchronization rights on a pre-opened file handle, plus restricted Job rights; it cannot create/read/rewrite/delete records or clean resources. Torn/partial logs and simultaneous service failure remain pending and fail closed. | 3.4, 4.1, 4.4, 9.1–9.2, 11 |
| HIGH — Backend transmits bearer handle before authenticating broker | **Resolved at specification level.** Backend validates and retains the connected broker process handle, token/SID, service instance, process creation identity, and executable file identity/signature/hash before sending any frame containing `run_handle`. `hello_ack` is an additional binding check, not first authentication. | 3.2, 3.5, 6.1, 11 |
| HIGH — Run-handle request/session binding unclear | **Resolved at specification level.** One transaction UUID is reused exactly from `stage_begin` through `stage_commit`, `prepare_run`, `run_handle_issued`, `launch`, and `resolved_manifest`. Connection nonces remain distinct per authenticated connection. Mismatch, replay, retry reuse, and concurrent consumption are rejected. | 3.1, 3.3, 3.5, 6.1, 9.1, 11 |
| HIGH — VHDX reservations lacked one atomic model | **Resolved at specification level.** Broker is the sole durable reservation-ledger writer across run and persistent candidate volumes; helper operations require one-use reservation IDs. States, charge/release rules, `CLEANUP_PENDING`, crash reconciliation, concurrent serialization, and a provisional 44 GiB aggregate virtual-capacity ceiling plus a separately computed physical-allocation budget are specified. | 4.4, 5.3–5.4, 9.1–9.2, 11 |
| MEDIUM — Candidate 1 GiB tree cap unclear | **Resolved at specification level.** 1 GiB is explicitly a post-install acceptance threshold measured after Job emptiness and tree immutability. It is not a write-time quota; the separate 2 GiB fixed VHDX is the hard storage boundary. Over-threshold candidates cannot promote to draft. | 2.4, 5.4, 11 |
| MEDIUM — Peer process identity vulnerable to PID reuse/exit races | **Resolved at specification level.** Both services open and retain process handles; checks bind PID to token/SID, process creation FILETIME, service instance, and protected executable file identity/provenance. Peer exit or changed pipe binding aborts the transaction. | 3.2, 6.1, 11 |
| MEDIUM — Simultaneous broker/guard failure lacked durable handoff | **Resolved at specification level.** The pre-resume broker record is durable before execution; guard observations are append-only and separately validated. If both services fail, kill-on-close is not proof; restart treats any run without verified cleanup as pending and preserves all resources/reservations until reconciliation. | 4.4, 9.1–9.2, 11 |
| LOW — A.4 changelog overstated B-1 resolution | **Superseded by this A.6 disposition.** The original A.4 changelog and A.5 independent review remain unchanged as historical documents. A.6 documents the precise schema correction and does not rely on the old changelog as normative. | 6.1, 9.1–9.2, this finding table |

## Detailed design decisions

### IPC and terminal outcomes

The successful launch remains exactly four frames: `launch`, `hello_ack`, `resolved_manifest`, and `result`. A terminal `error` is a separate closed schema and may terminate a failed transaction at the next broker response turn; pre-ack errors have `broker_nonce=null`, and post-ack errors carry the exact broker nonce. No IPC error is sent before a valid launch is parsed/authenticated. `CLEANUP_PENDING` has no result status and can only be returned as a non-success error or recorded locally if the pipe is unavailable. The exact fields, enums, limits, EOF behavior, examples, and transition rules are in Section 6.1 and referenced consistently from Sections 3 and 9.

### Recovery journal and guard authority

The broker service SID owns and reconciles the authoritative journal and storage ledger. Before resume, it flushes the initial run record and creates a per-run guard-event file. The cleanup guard receives an already-opened handle with only `FILE_APPEND_DATA | SYNCHRONIZE` for that file and a Job handle limited to query, terminate, and synchronization. Its versioned events carry a per-guard-instance sequence. It cannot access the journal directory, alter policy, or detach/delete resources. Partial or conflicting data is treated as pending, not repaired by inference. Simultaneous broker/guard failure leaves the durable pre-resume record; startup reconciliation does not free reservations or clean resources without proof.

### Identity and run-handle binding

The backend authenticates the connected broker peer before writing `launch` or disclosing the handle. Both directions retain a process handle and compare live token/service identity, process creation identity, registered service instance, and protected executable identity. A single immutable transaction ID spans staging, preparation, handle issuance, launch, and manifest. Pipe nonces are fresh per connection and are never used as authorization. The handle remains one-use, expiring, revocable, and bound to the transaction and service identity.

### VHDX accounting and candidate threshold

The broker’s durable transactional ledger reserves both temporary run and persistent candidate volumes before helper creation. Reservations remain charged through partial/unknown creation, active execution, retention, and `CLEANUP_PENDING`; they are released only after the exact object is verified detached and deleted. The provisional aggregate virtual-capacity ceiling is derived from current largest classes: 4 × 3 GiB run volumes plus 16 × 2 GiB candidate/tool volumes = 44 GiB, separate from the host free-space reserve. Because VHDX metadata and host allocation rounding add physical bytes, the broker also enforces the aggregate of deterministic helper-reported physical-allocation upper bounds, which include format and host allocation units; it fails closed if an upper bound cannot be established or actual allocation exceeds reservation. The helper cannot create an unreserved volume. The 1 GiB installed-tree figure is an acceptance threshold evaluated after installation exits and the tree is immutable, not a security quota.

## Existing A.3 blocker status after A.6

| A.3 blocker | A.6 status |
|---|---|
| B-1 — IPC sequence and framing | Resolved at specification level, including distinct terminal schemas and error-phase nonce rules. |
| B-2 — Same-user trust/deployment and handle binding | Resolved at specification level with separate services, pre-launch peer authentication, retained process handles, and transaction-ID binding. Backend-compromise limitations remain explicit. |
| B-3 — Surviving cleanup owner | Resolved at specification level with broker-owned durable records/ledger and restricted guard append events; service recovery remains unverified. |
| B-4 — Hard per-run disk quota | Resolved for bytes at specification level through fixed VHDX capacity and transactional reservations. Runtime file count remains explicitly advisory; the 1 GiB candidate-tree measure is an acceptance threshold. |

## Remaining implementation gates and explicit limitations

No A.5 specification finding remains unresolved by A.6. The following are deliberately left as implementation/evidence gates, not silently treated as decisions already proved:

- Windows 11 Home Single Language VHDX creation/attachment, service privileges, mounted-volume ACLs, AppContainer access, disk-full behavior, and cleanup are unverified. Unsupported behavior must disable the feature without fallback.
- The broker, backend, cleanup guard, volume helper, installer, service identities, named-pipe ACLs, recovery, signing, updates, and standard-user deployment are proposed and untested.
- Package artifact resolution, pinned pip delivery/invocation, wheel closure/hash/archive validation, no-host-execution evidence, and candidate lifecycle remain unverified.
- Memory, CPU, time, stream, per-workload volume sizes, the 44 GiB aggregate virtual-capacity ceiling, physical-allocation upper bounds, and host reserve are provisional and require representative measurement.
- Runtime-created file count has no hard cap in this design. A future hard count requirement needs a separately reviewed enforcement mechanism.
- The 44 GiB aggregate virtual-capacity ceiling, physical-allocation upper bounds, and all individual workload/resource values remain provisional; representative measurements may require a reviewed policy revision. The Windows Home compatibility test determines whether the selected VHDX/service architecture can be used at all on the recorded machine.
- Network isolation remains **UNPROVEN**. No capability SID set, timeout, or socket failure is treated as proof. Workflows dependent on verified network denial remain gated.
- Production execution integration is not implemented or authorized by this specification revision.

No code or tests were run. No controls are claimed implemented or verified. This changelog does not alter the A.5 review or earlier historical reports.
