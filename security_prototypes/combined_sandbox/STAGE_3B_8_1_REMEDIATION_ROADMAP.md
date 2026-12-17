# ForgeAI Stage 3B.8.1 — Security Remediation Roadmap

**Basis:** `security_prototypes/combined_sandbox/STAGE_3B_8_FINAL_SECURITY_AUDIT.md` and a read-only cross-check of the current prototype and production execution paths.  
**Status:** Planning only. No finding is asserted as resolved.  
**Production decision today:** Not ready for production integration.

## 1. Scope and planning assumptions

The remediation target is a Windows native launch service used by the production backend, with AppContainer as the filesystem/access-control layer and Job Objects as the process/resource/lifecycle layer. Python audit hooks and static scanning remain defense in depth. The native launcher is a separate security component; production must fail closed if it is unavailable or any launch check fails. No ordinary `subprocess.Popen` fallback may run generated code after a native launch failure.

This roadmap preserves current user authorization behavior: tool approval remains separate from package approval; project execution retains its existing review/test path; workspace scripts retain their proposal/approval flow; workspace changes retain proposal approval. Server-side API checks remain authoritative. Frontend controls are not a security boundary.

The proposed sandbox policy starts with no network capability. The current network result remains **UNPROVEN**. A zero-capability token and observed firewall rules are not accepted as proof of comprehensive network denial. Package retrieval must therefore be designed as an explicit, separate artifact-acquisition step; package code installation, import, and testing must happen offline in the candidate environment.

## 2. Stage overview and dependencies

| Stage | Focus | Findings | Dependencies |
|---|---|---|---|
| A. Security contract and evidence baseline | Threat model, per-workload policies, error states, test result vocabulary, compatibility target | H-1, M-1, M-4, M-5, M-6, L-1 | None. Can begin immediately. |
| B. Native production launcher and lifecycle | One suspended launch sequence, verification, Job containment, reliable cleanup, fail-closed integration interface | H-1, H-3, M-3, M-4 | Stage A launch contract. |
| C. Filesystem and path integrity | Per-workload ACL allowlists, reparse handling, race-resistant path binding | M-1, M-2 | Stage A policy; can be developed in parallel with launcher internals, but required before connecting production runners. |
| D. Bounded IPC and resource accounting | Framed input, capped output, deadlines, cancellation, process-tree cleanup | H-4, H-3 | Stage A protocol. Can proceed alongside C; final tests require B. |
| E. Network policy verification | Positive controls, policy evidence, explicit outcome classifications | M-5 | Stage A. Can proceed independently in the prototypes; must be complete before making any network-denial claim or enabling workloads that require denied networking. |
| F. Candidate dependency pipeline | Explicit approval, pinned artifact set, isolated offline install/import/test, promotion rules | H-2, M-1, H-4, M-5 | B, C, D, and an approved network/artifact-acquisition design. |
| G. Distribution and compatibility | CI builds, signing/provenance, preflight, client test matrix | M-6, L-1 | Can start early for pipeline design; final evidence requires stable native launcher and supported-configuration definition. |
| H. End-to-end production validation and cutover | API integration and regression evidence for all workload types | H-1 through M-6, L-1 | A–G. No production rollout before entry criteria in Section 6 pass. |

Stages C, D, E, and the initial work in G can be developed independently after Stage A defines their interfaces. Stage B must precede end-to-end runner integration. Stage F must not start production package execution until B–D are available. Stage H is strictly dependent on all applicable work.

## 3. Per-finding remediation plans

### H-1 — Production execution lacks OS-enforced sandboxing

**Required technical changes**

- Create a production launcher API that accepts a typed workload request, not an arbitrary command line. It must select a fixed interpreter and fixed harness, validate the workload identity and canonical roots, and construct a per-run policy.
- Use the combined native sequence: create the AppContainer profile; establish the exact filesystem grants; configure and query Job Object limits; create the child suspended with AppContainer security capabilities and an explicit inherited-handle list; assign it to the Job; verify token identity, capability set, Job membership and limits; resume only after every check succeeds.
- Keep Stage 3A scanners/audit hooks enabled as an independent defense layer. They do not replace Windows access checks or Job controls.
- Replace production direct Python launches in `backend/app/toolkit/sandbox.py`, `backend/app/projects/runner.py`, and `backend/app/projects/workspace_runner.py` with calls through the native launch interface. Make unavailable launcher, unsupported platform, malformed request, or failed verification return a hard error. No fallback to current ordinary subprocess execution.
- Preserve API checks and approval states at the backend layer. The launcher must not become an authorization decision-maker.

**Component:** New production launcher boundary and the three production runner adapters; combined prototype is the starting reference, not a drop-in production binary.  
**Dependencies:** Stages A–D; workload-specific policies from the dedicated strategies below.  
**Required tests / expected results:** Each adapter successfully launches only its fixed benign test workload; token/SID/capabilities/job policy are verified before execution; injected failures at every pre-resume step leave the marker absent and the whole Job empty; launcher missing or failing never executes the ordinary Python fallback; direct API calls still enforce the same approval/settings permissions.  
**Resolution evidence:** reviewed launch-state diagram and API contract; native logs with token/job verification before resume; end-to-end tests through production endpoints; trace proving no direct subprocess fallback remains for these code paths; independent code review.  
**Before production integration:** **Yes — absolute blocker.**

### H-2 — Candidate package installation runs outside isolation

**Required technical changes**

- Keep explicit approval of the candidate's package list. Extend approval to the exact versions and artifact hashes that will be installed; show the resolved transitive dependency closure and source/index to the user before installation.
- Separate artifact acquisition from package execution. Acquire only the approved wheel artifacts into a quarantine/wheelhouse with size, archive path, package identity, version, and hash validation. No package import or install hook runs during acquisition.
- Stage a trusted installer and its required runtime into the candidate-specific root. Run installation offline inside the same AppContainer and Job Object framework with only candidate/runtime read access, candidate install-directory write access, no network capability, bounded input/output/time, and strict process/memory limits.
- Do not install into the main ForgeAI interpreter, global site-packages, another tool's dependency directory, or a shared mutable environment. Bind candidate verification to the exact installed artifact hashes.
- Run the complete independent and model-generated test suite in the candidate sandbox. Promote only after all required checks pass. Preserve candidate state for repair on failure, require new explicit approval for new package hashes, and retain the separate tool approval before runnable/agent execution.

**Component:** `backend/app/toolkit/deps.py`, `backend/app/api/tools.py`, candidate persistence, artifact acquisition, and new isolated installer mode.  
**Dependencies:** Stages B, C, D, and E; artifact hash/approval contract from Stage A.  
**Required tests / expected results:** no package access before approval; altered package/version/hash rejected; unapproved transitive package cannot be installed; offline installation succeeds from approved wheels; installer cannot read or write outside candidate/runtime/scratch; installer cannot create a surviving descendant; failing import/test leaves a non-runnable candidate; passed tests promote to draft only; tool remains unapproved/disabled until separate approval; no package reaches host site-packages.  
**Resolution evidence:** audit record of user-approved exact artifacts; hash manifest matching the installed files; process token/job and filesystem policy evidence for install and import tests; database/disk state transition tests confirming candidate → draft without implicit tool approval; dependency tree report.  
**Before production integration:** **Yes — package-dependent candidate verification is blocked until this path is isolated.** Until completed, the feature must remain disabled or candidates requiring packages must not proceed to installation/testing.

### H-3 — Cleanup does not always verify Job Object emptiness

**Required technical changes**

- Replace best-effort cleanup with a lifecycle state machine that owns the Job, process/thread handles, pipes, ACL snapshots, profile, and staging directory until completion.
- On any failure after process creation, call `TerminateJobObject`; check its return; wait for Job active-process count to reach zero with a bounded cleanup deadline; if the Job is not empty, retry/escalate only through documented safe termination steps and report a hard cleanup failure. Do not restore ACLs, delete the profile, or remove staging while any process in the Job may still be using it.
- Verify each process/thread/pipe handle close and each ACL/profile/directory cleanup action. Continue independent cleanup actions after one cleanup error, aggregate all errors, and return nonzero. Never suppress a termination failure into a successful result.
- Define recovery for unrecoverable cleanup failure: retain the protected run directory and profile, record their identifiers and exact failure, and surface operator cleanup instructions. Avoid deleting files around a live child.
- Add parent-death/Job-handle closure behavior for launcher crashes, and verify cleanup from an observer process.

**Component:** `combined_sandbox/launcher/CombinedSandbox.cs`, `combined_sandbox/python_runtime/launcher/PythonRuntimeLauncher.cs`, `appcontainer/launcher/AppContainerLauncher.cs`, and production launcher.  
**Dependencies:** Stage B launch contract. Can be implemented in parallel with bounded IPC but must pass before production runner migration.  
**Required tests / expected results:** injected `TerminateJobObject` failure; job active count never reaches zero; process wait failure/timeout; ACL restore failure; profile delete failure; staging delete failure; forced launcher death; descendant retaining a pipe. Every case reports the exact Win32/HRESULT and leaves no falsely successful result. Staging/profile cleanup happens only after verified Job emptiness; if emptiness cannot be proven, the retained resource is reported for recovery.  
**Resolution evidence:** structured cleanup report for every resource; automated assertions for Job active count zero before ACL/profile/directory cleanup; fault-injection matrix and second-process observer logs.  
**Before production integration:** **Yes.**

### H-4 — IPC has no hard input/output limits

**Required technical changes**

- Replace line/EOF-based arbitrary reads with a versioned, length-prefixed protocol with a strict maximum request size, field sizes, nesting depth, and encoding.
- Enforce independent byte budgets for stdout and stderr using concurrent readers; stop reading once a limit is exceeded, terminate the entire Job, and return a distinct output-limit outcome. Avoid unbounded `ReadToEnd()` and unbounded log accumulation.
- Set execution, startup, shutdown, and cleanup deadlines. Avoid blocking cleanup behind a stream read if a descendant inherits a pipe. Use `CancelIoEx`/pipe closure or equivalent safe cancellation where applicable, then terminate/wait the Job.
- Keep generated stdout separate from machine protocol where possible; validate the response schema and result-size ceiling in the parent.

**Component:** combined launcher IPC, Python runtime launcher, backend runner adapters, and request/response schemas.  
**Dependencies:** Stage A protocol definition; final process-tree tests require Stage B. Can be developed in parallel with C.  
**Required tests / expected results:** oversized input rejected before child creation; output floods on stdout and stderr stop at the configured cap; descendant holding stdout/stderr open does not hang request completion; timeout/output overflow kills the full tree; valid JSON/stdin/stdout/stderr round-trips remain functional; malformed, truncated, or extra frames fail closed.  
**Resolution evidence:** published protocol limits; tests record bytes accepted/emitted and termination timing; memory remains bounded under flood fixtures; no blocking `ReadToEnd` remains on untrusted process output.  
**Before production integration:** **Yes.**

### M-1 — Filesystem restrictions have limited coverage

**Required technical changes**

- Define explicit per-workload read/write allowlists, including required CPython DLL/runtime files and narrowly scoped data directories. Use a unique, non-user-writable staging root for every run.
- Grant only the required AppContainer SID rights. For every writable path, distinguish read, create, append, modify, delete, and execute needs. Keep tool/project/workspace/candidate data roots separate.
- Inventory inherited ACL and Windows shared-resource behavior. Treat default DACL grants and system paths as part of the threat model; test rather than assuming that adding a narrow ACE denies every other path.
- Ensure generated code cannot write to the backend's tool store, settings, database, logs, source tree, or another run's staging/dependency directory.

**Component:** combined CPython staging/ACL implementation and production workload-policy builder; retain `appcontainer/` as a single-process comparison only.  
**Dependencies:** Stage A policy; Stage C path integrity.  
**Required tests / expected results:** intended runtime/import files are readable; explicit allowed inputs are readable; personal documents, ForgeAI database/config/source, sibling tool/candidate data, unrelated scratch, alternate volumes, mapped paths, and device/UNC path attempts are denied where policy requires; expected scratch/project writes succeed only in that workload's writable root; create/rename/delete/reparse operations follow declared rights. Tests must report access denied separately from missing file and other errors.  
**Resolution evidence:** machine-readable ACL policy plus captured effective access checks; test matrix for each path class on each supported OS; review confirming no broad write grant or shared mutable root.  
**Before production integration:** **Yes for each workload path being integrated.**

### M-2 — Reparse-point and path-race handling

**Required technical changes**

- Validate every CLI/API-supplied path against an explicitly supplied root; do not rely only on `Path.GetFullPath` or a prior `resolve()` check.
- Reject reparse points/junctions/symlinks at every path component in the staging, workspace, project, candidate, and cleanup paths. Protect parent directories against attacker-controlled mutation.
- Use handle-based Windows APIs where possible: open with reparse-point semantics, query the final path/object identity, apply ACLs to the opened object, and pass/execute the same opened file or immutable staged copy that was approved.
- For workspace execution, bind the proposal hash to an immutable copy or file handle used for execution. Recheck authorization and the file identity at launch; avoid hashing one object and later opening a path that can resolve to another.
- For workspace changes, perform the final identity/existence/hash validation and replacement atomically relative to the same directory handle, with race tests.

**Component:** production `core/security.py`, `workspace_executions.py`, `workspace_changes.py`, project/tool stores, prototype launch path validation, and cleanup scripts.  
**Dependencies:** Stage A path contract. Can be developed independently from B internals, but required before production ACL assignment or filesystem access.  
**Required tests / expected results:** `..`, absolute/drive/UNC/ADS/device paths, symlink/junction in every component, reparse target inside/outside root, parent swap between validation and use, file replacement after approval hash, and cleanup-root substitution all fail closed; benign nested paths remain usable.  
**Resolution evidence:** race-oriented regression tests with synchronization hooks; logged final object identity and approved hash match; no test can redirect ACL or execution outside the unique root.  
**Before production integration:** **Yes.**

### M-3 — Standalone AppContainer cleanup limitations

**Required technical changes**

- Either mark the standalone AppContainer launcher as deprecated/non-production and prevent it being presented as the production path, or align its lifecycle with the combined launcher: Job containment, full descendant wait, independent cleanup stages, hard failure on ACL/profile deletion errors, and structured cleanup evidence.
- Ensure cleanup continues after an ACL restore error while preserving the error and not deleting files still in use. Return nonzero if any security resource remains.

**Component:** `security_prototypes/appcontainer/launcher/AppContainerLauncher.cs` and README; combined launcher should be the sole future production implementation.  
**Dependencies:** Stage B cleanup contract.  
**Required tests / expected results:** if maintained as executable prototype, inject ACL restore/profile deletion failures and a benign descendant; verify no cleanup error is silently reported as success and the whole Job exits before profile/staging cleanup. If deprecated, test that documentation/artifact metadata clearly labels it standalone and not used by production.  
**Resolution evidence:** test log with Job empty and cleanup statuses, or documented removal from all production/release selection paths (without deleting historical prototype unless separately authorized).  
**Before production integration:** **Not independently, if the AppContainer-only launcher is explicitly excluded from production. Yes if it remains an officially supported runnable security sample.**

### M-4 — Job Object limitations

**Required technical changes**

- Keep Job Objects scoped to process-tree/resource control; do not treat them as file, registry, token, or network isolation.
- Specify workload-specific active-process, memory, CPU, and wall-time policies. Query and compare all configured limits before resume. Include a kill-on-close Job and no breakaway flags unless a future, reviewed use case requires them.
- Pair the Job with AppContainer and ACL policy in production. Do not integrate the standalone Job Object launcher as a security sandbox by itself.

**Component:** `job_objects/` documentation and combined production policy/launcher.  
**Dependencies:** Stage A resource contract; Stage B combined launch implementation.  
**Required tests / expected results:** each workload's process tree remains in the assigned Job, configured limits read back exactly, active-process/memory/CPU/time limits trigger expected outcomes, nested Job assignment failures stop before resume, and whole-job cancellation leaves zero active members. CPU tests report tolerances and do not imply precise wall-clock quotas.  
**Resolution evidence:** queried limit values in run metadata; test matrix for supported host job nesting; documented distinction between resource control and access control.  
**Before production integration:** **Yes as a combined-layer requirement, but Job Objects alone cannot resolve H-1 or M-1/M-5.**

### M-5 — Network isolation remains unproven

**Required technical changes**

- Define whether each workload requires zero network access. Default generated tools/projects/workspaces/candidate imports to no network capability. Keep this policy distinct from whether a socket can be created or bound.
- Extend controlled tests to local TCP/UDP in both directions and to approved non-loopback test endpoints only where required by the policy. Every communication probe needs a host positive control and separate socket/create/bind/listen/connect/send/receive/request-reply result.
- Collect read-only WFP/Firewall diagnostics with profile name/SID and timestamps correlated to each probe. Record auditing availability and permissions. Do not infer denial from timeout or refusal alone; no loopback exemption or firewall change is allowed as a test workaround.
- For package distribution, prefer offline wheelhouse installation. If any workload needs network, implement an explicit, separate network policy and test it independently; do not grant broad network capabilities to generated code.

**Component:** Python runtime network harness/README, native launcher policy, candidate artifact acquisition.  
**Dependencies:** Stage A network threat model. Tests can proceed independently; package design depends on its conclusion.  
**Required tests / expected results:** repeated host controls succeed; sandbox tests produce policy-specific denial evidence for every required-deny path, or are explicitly labeled inconclusive. Test IPv4 and IPv6, loopback and representative routed egress as permitted by the test environment. Include a separate positive case for any intentionally permitted service. No timeout-only result may be counted as a passing security control.  
**Resolution evidence:** reproducible packet/filter evidence tied to the exact AppContainer SID and process; cross-PC results on every supported OS edition/build; explicit policy review. If the environment cannot provide causal evidence, the finding remains open and the product must not claim network isolation.  
**Before production integration:** **Yes if production promises or depends on network denial. If not, network use must be an explicit accepted residual risk and disabled by policy where possible; do not represent it as resolved.**

### M-6 — Compatibility and distribution

**Required technical changes**

- Decide the supported Windows editions/builds, Python implementation/version/architecture, .NET/native runtime dependencies, and minimum privilege requirements. Preflight must reject unsupported environments before profile creation or child creation.
- Build native launchers in a root-discoverable CI workflow; produce reproducible/versioned artifacts, signed provenance and SHA-256 manifests. Authenticode-sign release binaries. A checksum sidecar alone is not publisher authentication.
- Keep platform security backends separate so Linux support can later use a distinct implementation; Windows-specific APIs must not silently degrade into ordinary process launches.
- Test standard-user setup and cleanup. Document exact failures and recovery steps; do not make unsupported Home/Pro/Windows 10 claims based on eligibility checks.

**Component:** all prototype preflights/build scripts, repository CI/release, native artifact packaging and production launcher selection.  
**Dependencies:** compatibility policy can start in Stage A; release artifacts depend on stable B launcher.  
**Required tests / expected results:** clean install/run from a second PC for each claimed supported configuration; preflight rejects unsupported OS/Python/architecture/compiler/runtime before profile creation; signature and provenance verification rejects modified launcher; no compiler is required for end users; standard-user operation and cleanup pass; release artifact matches CI source/build metadata.  
**Resolution evidence:** published support matrix with actual test date/build/runtime; CI run and signed release provenance; verified Authenticode chain and hash; preflight rejection logs.  
**Before production integration:** **For internal integration on the only validated machine, signing/second-PC coverage could be a staged rollout gate; before release to users or any cross-PC compatibility claim, yes. The production launcher must still have an exact supported-platform gate before first integration.**

### L-1 — Test evidence and reporting limitations

**Required technical changes**

- Preserve individual check results (pass, fail, inconclusive, skipped) rather than relying only on a final total. A `PASS` must represent the stated expected behavior; socket setup success is not a network-denial pass.
- Store raw logs with run ID, OS edition/build/revision, architecture, Python/runtime version, launcher hash/signature, profile SID, configured policies, Win32/HRESULTs, and cleanup results.
- Separate benign functionality tests, controlled fault injection, security-denial tests, and environment-dependent tests. Mark tests that require elevated diagnostics as unavailable/inconclusive, not passed.
- Add CI assertions that README result summaries match machine-readable output. Never rewrite prior results when later harness expectations change; append a new run record.

**Component:** test harnesses and READMEs in all four prototype areas, plus CI and future production security telemetry.  
**Dependencies:** Stage A evidence schema. Can proceed independently from launcher work; final reports depend on each later test stage.  
**Required tests / expected results:** deliberately produce one pass, failure, inconclusive, and skipped result; summary totals match raw records; timeout without cause is inconclusive; cleanup errors force a failed run; build hash and environment identity are present; prior results remain immutable.  
**Resolution evidence:** sample machine-readable run record and matching human report; CI consistency test; independent review of classification logic.  
**Before production integration:** **Yes as the verification/reporting gate; it does not itself provide isolation.**

## 4. Workload-specific remediation strategies

### ToolFactory execution

- Route tool tests and approved tool calls through the production native launch service (H-1). Keep `scan_code`, Python audit hooks, argument coercion, output JSON validation, and the separate approved/enabled checks.
- Give each invocation read-only access to that tool's source and only its verified dependency directory, required CPython files, and a private scratch root. Do not mount the whole ForgeAI data root or other tools' data (M-1).
- Use a small process limit and workload-specific memory/CPU/deadline policy. Kill the entire Job on timeout or output overflow (H-3, H-4, M-4).
- ToolFactory candidates that do not need packages can be verified with stdlib-only policy. Candidates with dependencies use the separate H-2 pipeline and stay non-runnable until all required tests pass.
- Keep package approval distinct from tool approval. Passing the candidate suite creates only a draft; a separate user action remains necessary to approve/enable it.

### Project execution

- Use a per-project ACL policy: project source/data read access; project-local writes only when required by the execution contract; a separate scratch directory for temp files; no access to backend metadata, database, sibling projects, tools, or user profile beyond required runtime files.
- Preserve the project factory's existing plan/write/check/test/repair behavior, but execute test and run phases under different declared permissions if their needs differ. Run tests and repairs with the same resource and output controls.
- Resolve project path and file identity once; reject reparse points and bind the executed tree to the validated snapshot. Do not grant broader workspace access just because the project resides there.
- Verify project output limits, deadline, process tree, and cleanup under interruption. Project writes should be atomically staged or snapshotted so generated code cannot modify its own policy/configuration.

### Workspace execution

- Preserve the two-step proposal and approval records, server-side permission checks, and approval hash. Bind the hash to the exact immutable file object/snapshot passed to the sandbox so a concurrent replacement cannot change the approved code (M-2).
- Give approved scripts read-only workspace access by default, private scratch write access, and no write access to ForgeAI metadata or unrelated projects. If intended workspace writes are later added, model them as a separate explicit capability or proposal, not broad write permission.
- Validate every path component and reject reparse points at proposal time and launch time. Protect staging and scratch roots from workspace-controlled mutation.
- Keep execution timeout, 64 KB output ceiling or a reviewed replacement, and API run permissions. Job termination must cover descendants. The frontend approval UI remains advisory; API checks must reject direct unauthorized requests.

### Candidate package installation and verification

- Candidate state remains non-runnable before and during package handling. Approval should identify exact direct and transitive packages, versions, hashes, and artifact source. Changes in the resolved set require renewed explicit approval.
- Acquire artifacts without importing them; validate package identity, archive member paths, size limits, and hashes. Keep acquisition/network functionality in a separate narrowly scoped component. Do not interpret this as package-code isolation.
- Install from an approved local wheelhouse in a candidate-specific AppContainer + Job Object environment with network disabled, write access limited to the candidate environment and scratch, and no access to main ForgeAI Python packages or other candidates.
- Start a clean verification child using the candidate's staged runtime/dependencies; import packages and execute complete deterministic plus model-generated tests under the same policy. Bound install/test I/O, CPU, memory, process count, and time.
- On failure, retain a non-runnable candidate for repair, remove only candidate-owned partial artifacts after all Job members exit, and never enable/approve it. On success, promote only to draft; keep separate tool approval/enable state.

## 5. Independent versus ordered work

**Can start independently after Stage A:**

- H-4 protocol and output cap implementation in a prototype branch, as long as its wire contract is agreed before production integration.
- M-5 read-only diagnostics/network test design; no firewall or capability changes.
- M-6 CI/release workflow and compatibility matrix design.
- L-1 machine-readable test reporting and immutable run-result format.
- M-2 path/reparse regression fixtures and production path-operation design.

**Must be ordered:**

1. Stage A defines workload identities, path policies, network policy, launcher API, IPC contract, result vocabulary, and supported OS/Python versions.
2. Stage B produces the fail-closed combined launcher and verified cleanup lifecycle.
3. Stages C and D harden paths/ACLs and IPC; they may be developed concurrently with B internals, but all are required before production runner calls the launcher.
4. Stage E determines network policy evidence. Stage F package handling depends on an explicit network/artifact acquisition decision and on B–D.
5. Stage G publishes only stable, signed and support-matrix-tested artifacts.
6. Stage H migrates each workload behind its API adapter, then validates authorization, isolation and cleanup end to end. Migrate one workload class at a time with no unsafe fallback.

## 6. Proposed sequence and production-integration entry criteria

### Proposed stage sequence

1. **3B.8.1-A — Security contract:** threat model, supported configurations, workload policies, network-denial requirement, IPC schema, result classifications, error/cleanup state machine.
2. **3B.8.1-B — Combined launcher hardening:** handle ownership, suspended launch, exact verification, Job policy, fail-closed paths, cleanup fault injection and wait-empty guarantee.
3. **3B.8.1-C — ACL and path integrity:** per-workload file policy, reparse rejection, private staging roots, race-resistant approval/hash binding.
4. **3B.8.1-D — Bounded IPC:** input frames, output caps, independent stream drain, cancellation and process-tree termination.
5. **3B.8.1-E — Network evidence:** controlled positive controls and causal diagnostics; retain “unproven” unless tests demonstrate the declared policy.
6. **3B.8.1-F — Candidate packages:** exact approval manifest, artifact acquisition, isolated offline installation, import/test isolation, candidate-only promotion.
7. **3B.8.1-G — Compatibility and release:** active CI build, signed artifacts/provenance, standard-user tests, second-PC/edition matrix.
8. **3B.8.1-H — Production adapters:** integrate ToolFactory, project, and workspace execution separately; preserve API approvals and test each failure path end to end.

### Entry criteria

Production integration may begin only when all of the following have evidence:

- A stable native launcher API and exact workload policy exist; unsupported platform or any native failure stops execution with no ordinary-process fallback.
- Token/AppContainer SID/capability state, Job membership, and every configured limit are verified before resume on the supported configurations.
- Job termination, active-process count zero, handle closure, ACL restoration, profile deletion, and staging cleanup are independently verified; injected cleanup failures cannot produce a success result.
- Per-workload filesystem allowlists cover intended reads/writes and deny representative sensitive/unrelated paths; path/reparse/TOCTOU tests prove the exact approved object is used.
- IPC has documented input/output limits and tests demonstrate bounded memory, prompt cancellation, and process-tree termination under floods and inherited-pipe conditions.
- Candidate package installation and verification are isolated, offline after approved artifact acquisition, hash-pinned, and cannot alter the main Python environment; candidate success does not bypass separate tool approval.
- Network policy has an explicit product decision. If network denial is promised or required, policy-specific evidence exists on supported systems. Otherwise the residual risk is accepted explicitly and no isolation claim is made; network use remains disabled unless separately approved.
- Signed, provenance-bearing native artifacts and a tested support matrix exist for every platform/version the product claims. Preflight rejects all others.
- End-to-end API tests prove tool approval, project workflows, workspace proposal/approval, package approval, disabled-tool rejection, and direct-request authorization all remain enforced after migration.
- Test reports preserve pass/fail/inconclusive/skipped separately, include environment and artifact identity, and do not count a timeout or missing diagnostic as a security pass.

Until these criteria are met, the prototypes should remain standalone benign feasibility tests and production execution should not be described as OS-sandboxed.
