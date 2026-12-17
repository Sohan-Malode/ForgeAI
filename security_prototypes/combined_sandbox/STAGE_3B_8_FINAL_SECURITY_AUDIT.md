# ForgeAI Stage 3B.8 — Final Combined Sandbox Security Audit

**Audit type:** Read-only source and recorded-test review  
**Scope:** AppContainer, Job Object, combined sandbox, combined CPython runtime, and production execution paths  
**Decision:** **Not ready for production integration**

## Executive assessment

The prototypes show that this Windows 11 Home Single Language x64 host can launch a child with an AppContainer token and a Job Object, verify the token and queried job limits while the child is suspended, then resume it. The CPython runtime probe also demonstrates a permitted fixture read, denial of one outside fixture, scratch writes, standard streams, process limits, and Job Object descendant cleanup. These are useful feasibility results.

They are not a general security certification. Recorded test results cover only one Windows 11 Home Single Language machine/build and one CPython 3.13.14 x64 runtime. They exercise fixed benign scripts and particular test paths. They do not demonstrate protection against arbitrary generated code across the whole filesystem, all process-creation routes, all network paths, resource-exhaustion patterns, or failure of cleanup APIs.

Most importantly, **the combined prototype is not wired into ForgeAI**. Production tool, project, and workspace code still starts an ordinary Python subprocess. Stage 3A audit hooks and scanners are Python-level controls, not an OS boundary. The package installer also runs pip with the backend interpreter before candidate tests. Therefore the production behavior has none of the AppContainer or Job Object guarantees demonstrated by these prototypes.

Network isolation is **UNPROVEN**. The latest CPython runtime run recorded 23 passed, 0 failed, and 4 inconclusive checks. The passed count includes socket API operations and host controls, not successful security-denial checks. All four actual communication checks remained inconclusive. Zero token capability SIDs and profile-specific firewall block rules are evidence about configuration, not proof that all network access is blocked.

## Production-readiness assessments

| Area | Assessment | Basis |
|---|---|---|
| Prototype feasibility | **Demonstrated on the tested host** | Recorded runs verified AppContainer identity plus Job Object controls on a child; the Python runtime test also verified fixed benign CPython startup and selected ACL behavior. |
| Security guarantees demonstrated by tests | **Narrow and workload-specific** | Individual token, handle, fixture ACL, process, memory, CPU, and termination checks passed. Network communication was inconclusive; broad filesystem/process isolation was not tested. |
| Remaining security risks | **High** | Production runners remain ordinary processes with same-user access; candidate pip installation is outside OS isolation; some prototype cleanup and output paths are not robust against injected failure or hostile output. |
| Production integration readiness | **Not ready** | Requires a production-grade launcher boundary, per-workload policy, fail-closed lifecycle, bounded IPC, path/reparse handling, package verification isolation, and regression testing before generated code is launched this way. |
| Cross-PC compatibility readiness | **Not ready** | Only one Windows 11 Home Single Language build and CPython 3.13.14 x64 were exercised. No Windows 10, Windows 11 Pro, other Python, or second-PC result exists. Combined launchers do not yet have a release/signing pipeline. |

## Severity scale and evidence standard

- **Critical:** immediate, broad compromise of the current host is established by the reviewed implementation.
- **High:** a core security boundary is absent or an integration path could expose same-user resources to generated code.
- **Medium:** material lifecycle, validation, portability, or defense-in-depth gap that needs resolution before production use.
- **Low:** operational limitation with limited direct security impact.

“Verified” below means observed in source or in the recorded tests. “Inferred” means a realistic consequence of the architecture that has not been demonstrated as an exploit. “Untested” means the available tests do not resolve the question.

## Findings

### H-1 — Production execution has no OS-enforced sandbox

**Severity:** High  
**Component:** Production tool, project, and workspace runners  
**Evidence:** `backend/app/toolkit/sandbox.py:30-39` invokes `[sys.executable, ...]` with `subprocess.Popen`; `backend/app/projects/runner.py:28-38` and `backend/app/projects/workspace_runner.py:23-39` do the same. Their Python harnesses explicitly describe audit hooks as not being OS isolation (`backend/app/toolkit/harness_main.py:1-5`, `backend/app/projects/harness_project.py:1-5`, `backend/app/projects/workspace_harness.py:1-4`). The native prototypes are separate directories and no production runner imports or invokes them.  
**Verified:** production execution is an ordinary child process guarded by Python-level checks; AppContainer and Job Objects are not applied.  
**Risk:** if generated or user-supplied Python reaches an unblocked native/API path, exploits the interpreter or a dependency, or otherwise escapes Python-level checks, it runs under the ForgeAI backend account's Windows permissions. It may then affect files or processes that account can access. No specific Stage 3A bypass is asserted by this finding.  
**Recommended action:** do not route untrusted generated code to these runners as if they were OS-sandboxed. Integrate a separately maintained native launcher only after a threat-modelled design, per-workload allowlists, fail-closed launch/cleanup semantics, and the regression plan below are complete.

### H-2 — Candidate package installation runs outside AppContainer and Job Object isolation

**Severity:** High  
**Component:** `backend/app/toolkit/deps.py`, candidate verification flow  
**Evidence:** `deps.py:17-35` constructs a pip command using `sys.executable -m pip`, `--only-binary=:all:`, and `--target`; `backend/app/api/tools.py:83-120` requires explicit permissions/package approval and then calls this installer before testing. `backend/app/api/tools.py:94-103` checks the candidate state and approved package list.  
**Verified:** package approval is separate and explicit, binary wheels are required, and packages are placed in a tool-specific directory. The installer process itself does not use the AppContainer/Job Object prototypes.  
**Risk:** package resolution/download and pip's wheel processing occur with the backend account's normal OS permissions and network access. `--only-binary` avoids source-build hooks but is not an OS boundary or a supply-chain guarantee. Package specs may be unpinned under `valid_package` (`deps.py:9-14`), and transitive resolution is not represented as a locked, hashed artifact set.  
**Recommended action:** move candidate download/verification into a dedicated restricted environment; pin and hash the full dependency closure; verify artifacts before promotion; keep explicit package approval and the separate tool approval. Do not describe current package installation as isolated.

### H-3 — Prototype cleanup does not always wait for every process before removing access controls

**Severity:** High for production reuse; Medium for the standalone benign prototype  
**Component:** Combined CPython launcher cleanup  
**Evidence:** `python_runtime/launcher/PythonRuntimeLauncher.cs:90-92` kills the Job on assigned-child launch failure, waits only on the root process for up to five seconds, records a timeout, and then closes process/thread handles. The `finally` at `:107` restores ACLs and deletes the profile. `Job.Dispose()` at `:79-83` catches and suppresses a `TerminateJobObject` failure, closes the Job handle, and does not wait for the Job to become empty. The reported normal and injected-failure test run did not inject termination/wait failures.  
**Verified:** normal exit, timeout, forced launcher termination, and the tested injected setup/verification failures cleaned up on the tested machine.  
**Inferred risk:** if termination fails or a process remains alive beyond the wait, cleanup can proceed without proof that every descendant exited. Removing staging permissions or the profile while a descendant still runs can produce a race, stale resources, or incomplete cleanup. Kill-on-job-close is valuable, but the current error path does not verify completion after every close/termination failure.  
**Recommended action:** make cleanup report and propagate every failure; retain the Job until active-process count is zero; wait for all descendants before restoring/removing ACLs or staging data; keep a recoverable cleanup record when the OS refuses deletion. Add explicit injected terminate failure, wait failure, ACL restore failure, profile deletion failure, and job-not-empty tests.

### H-4 — Prototype IPC has no hard output or request-size bound

**Severity:** Medium for prototype reuse; Low for current fixed benign modes  
**Component:** `combined_sandbox/launcher/CombinedSandbox.cs`, `combined_sandbox/python_runtime/launcher/PythonRuntimeLauncher.cs`  
**Evidence:** combined test cases read complete streams via `StreamReader.ReadToEnd()` (for example `CombinedSandbox.cs:417-418`, `:427-428`, `:437-442`). CPython runtime modes read a complete line with `ReadLine()` and later read stderr with `ReadToEnd()` (`PythonRuntimeLauncher.cs:121`, `:137`). The Python probe reads all stdin with `sys.stdin.buffer.read()` (`python_runtime/tests/probe.py:16-19`). These harnesses contain fixed benign test code, but no byte budget is enforced at the launcher boundary.  
**Verified:** the documented tests exercise stdin/stdout/stderr and explicit child-handle lists; they do not test hostile/unbounded output.  
**Risk:** if the IPC code is reused for generated tools, a child can fill parent memory or keep a pipe open through a descendant, blocking a `ReadToEnd()` indefinitely. An oversized request can similarly consume memory before policy checks. Production Python runners have output limits (`toolkit/sandbox.py:17,42-47`; project/workspace runner limits), but direct `proc.kill()` is not Job Object tree termination.  
**Recommended action:** implement bounded framed IPC, independent stdout/stderr readers, byte caps, cancellation, bounded request validation, and whole-job termination; test infinite output and a descendant that retains inherited pipe handles.

### M-1 — Filesystem validation covers selected fixtures, not the whole host filesystem

**Severity:** Medium  
**Component:** AppContainer and combined prototype ACL policy  
**Evidence:** the combined CPython launcher grants AppContainer read/execute to the staged runtime and one allowed fixture, plus scratch read/write (`python_runtime/launcher/PythonRuntimeLauncher.cs:97`). The combined native harness grants access to its test executable and fixture (`combined_sandbox/launcher/CombinedSandbox.cs:203-224`). Recorded tests read one permitted fixture and fail one outside-fixture read.  
**Verified:** the child was observed reading the permitted file and receiving `PermissionError`/Win32 denial for the selected outside file in the CPython test. The C# combined test likewise documents one denied fixture read.  
**Not demonstrated:** denial across personal profile directories, all unrelated application data, alternate volumes, mapped/network drives, device paths, Windows shared directories, or files whose DACL grants broad AppContainer-related groups. Zero capability SIDs do not by themselves prove filesystem denial. The ACL code adds an allow ACE to selected objects; it is not an exhaustive explicit deny policy for every other object.  
**Recommended action:** production must use a fresh per-run staging root with explicit file/directory ACL review, an explicit policy for system/runtime files, and tests for representative sensitive files and alternate path forms. Document any system-readable paths. Treat AppContainer's default Windows access checks as part of the boundary, but validate them on each supported Windows build.

### M-2 — Reparse-point and path-race handling is insufficient for a production launcher

**Severity:** Medium  
**Component:** Prototype path inputs and production workspace approvals  
**Evidence:** the runtime launcher calls `Path.GetFullPath` on its command-line inputs (`python_runtime/launcher/PythonRuntimeLauncher.cs:94`) and then applies ACLs by path (`:97`); it does not validate that each canonical path remains below a designated root or reject reparse points. Test scripts themselves construct a unique run directory and check cleanup bounds (`python_runtime/run_tests.ps1:4-9,28-39`), so the exercised invocation is controlled. Production `safe_join` resolves paths and rejects escape (`backend/app/core/security.py:23-37`), and workspace APIs check symlinks and hash approval contents (`backend/app/api/workspace_executions.py:64-76,111-120`).  
**Verified:** prototype CLI arguments are trusted local test inputs; the prototype tests do not exercise malicious reparse points or concurrent path replacement. Production checks resolve and validate paths before execution/modification.  
**Inferred risk:** path-based ACL changes and later process opens can be subject to junction/reparse and time-of-check/time-of-use races if an attacker can mutate a parent directory. Workspace execution hashes the target before a later subprocess opens it, without holding an immutable file handle; a concurrent workspace writer may replace the file between verification and open. Similar races may affect workspace proposal replacement.  
**Recommended action:** canonicalize and validate all paths inside a unique root, reject reparse points on every component, use directory handles/handle-relative operations where available, prevent untrusted writes to staging parents, and bind the approved hash to the exact file object opened for execution.

### M-3 — AppContainer-only prototype does not contain descendants and reports some cleanup failures weakly

**Severity:** Medium  
**Component:** `appcontainer/launcher/AppContainerLauncher.cs`  
**Evidence:** the standalone AppContainer launcher creates the child suspended and checks its token before `ResumeThread` (`AppContainerLauncher.cs:455-468`), but it has no Job Object; timeout handling calls `TerminateProcess` on the direct child (`:470-478,486-494`). In cleanup, ACL restoration occurs before profile deletion (`:507-512`); profile deletion failure is printed as a warning rather than changing the run result (`:510-512`).  
**Verified:** its recorded test checks the direct child, one allowed/denied fixture, and cleanup on the successful path. This prototype does not claim descendant containment.  
**Risk:** a descendant, if one can be created, is not terminated by killing only the root. An ACL restoration exception can interrupt subsequent cleanup; profile-deletion failure is not necessarily reflected in a failing exit result.  
**Recommended action:** use Job Object containment and wait-empty semantics for any production process; make each cleanup step independent, aggregate failures, and fail the run if DACL restoration/profile cleanup fails.

### M-4 — Job Object alone is not an access-control boundary

**Severity:** Medium  
**Component:** `job_objects/` prototype  
**Evidence:** the prototype uses Job Object limits and `CREATE_SUSPENDED` assignment (`JobObjectPrototype.cs:210-246,326-355`) and its README explicitly says Job Objects do not isolate files or networks. Its tests verify process membership, termination, and selected process/memory/CPU limits.  
**Verified:** nine recorded checks passed on the stated host; AppContainer and ACL behavior were not part of this standalone test.  
**Risk:** a Job Object limits process accounting and lifecycle, not the child’s file, registry, token, or network access. It cannot substitute for AppContainer/ACL policy. CPU hard-cap observations are scheduler-dependent; the README notes this.  
**Recommended action:** retain Job Objects only as one layer in the combined launch design and query configured limits before resume. Never describe Job Objects as a filesystem/network sandbox.

### M-5 — AppContainer network isolation remains unproven

**Severity:** High as a production requirement; no successful bypass was demonstrated  
**Component:** CPython runtime network probe  
**Evidence:** `python_runtime/launcher/PythonRuntimeLauncher.cs:85-88,90` verifies `TokenIsAppContainer`, expected SID and zero capability SIDs before resume. `python_runtime/tests/probe.py:89-165` performs loopback TCP/UDP operations, bind/listen, and a host-to-child probe. The latest README result (`python_runtime/README.md`, Stage 3B.7 section) records **23 passed, 0 failed, 4 inconclusive**. Host TCP/UDP controls passed; sandbox TCP timed out, UDP send returned but no datagram arrived, and host-to-sandbox returned WSA 10061 (`WSAECONNREFUSED`).  
**Verified diagnostics:** latest run's Windows Firewall Operational log recorded profile-specific inbound/outbound block rules (event 2097) and deletion during cleanup (event 2052). WFP Operational was enabled but had no packet-drop entry correlated with these probes. `auditpol` failed with `0x00000522`; `Get-NetFirewallProfile` failed with `0x80041003`; loopback-exemption listing had no matching current profile SID.  
**Interpretation:** observed failures are consistent with AppContainer/Windows Firewall policy, but timeout/refusal and rule registration do not establish which WFP filter handled each packet. Socket creation, bind, and listening succeeded. Zero capabilities do not establish comprehensive network isolation.  
**Recommended action:** keep network access marked **UNPROVEN**. Before production, test controlled endpoints on multiple supported configurations with policy-specific WFP evidence where permitted, cover IPv4/IPv6 and egress paths, and fail closed if required network policy cannot be established. Never add a loopback exemption or capability merely to make the test pass.

### M-6 — Compatibility and distribution are not production-ready

**Severity:** Medium  
**Component:** build, release, and preflight across prototypes  
**Evidence:** runtime preflight accepts only Windows 11 x64 Home/Pro IDs and CPython 3.13.14 x64 (`python_runtime/preflight.py:51-73`). Its README states the only tested configuration was Windows 11 Home Single Language build 26300.9974 with that Python version. The AppContainer README likewise reports one tested client; the Job Object and combined READMEs report only this host. `appcontainer/ci/windows-build.yml:1-3` is a template, not an active root workflow; it uploads an artifact but does not release or sign it. The combined and Python runtime build scripts require a local .NET Framework `csc.exe` (`combined_sandbox/build.ps1:7-16`; `python_runtime/build.ps1:3-8`).  
**Verified:** one host configuration has recorded test evidence. Other eligible configurations are not claimed as compatible. The standalone AppContainer artifact has a sidecar SHA-256, but a checksum distributed beside an artifact does not authenticate publisher identity.  
**Risk:** users on other PCs may lack the expected runtime/compiler, encounter API or ACL differences, or obtain a substituted launcher. Windows 10, Windows 11 Pro, additional Home variants, other Python builds, ARM64, and second-PC behavior have not been validated.  
**Recommended action:** add CI build/release provenance for every native component, Authenticode signing, signed checksum/provenance publication, exact versioned artifacts, and a client compatibility matrix. Until those exist, keep these prototypes opt-in and local.

### L-1 — Test counts are evidence for these benign cases, not a general assurance level

**Severity:** Low (interpretation risk)  
**Component:** All prototype test suites  
**Evidence:** recorded README totals: AppContainer seven preflight policy checks and six prototype checks (with its loopback behavior inconclusive); Job Objects 9 passed; combined native 16 passed; combined CPython latest 23 passed, 0 failed, 4 inconclusive. The prototype scripts use fixed benign modes.  
**Recommended action:** preserve counts exactly as reported, publish raw logs with each artifact, and add hostile-behavior regression tests only using controlled fixed fixtures and failure injection. Do not promote an inconclusive result to a security pass.

## Control inventory

### Controls demonstrated or present in source

- AppContainer profiles are created with no capability SIDs in the combined launchers. The CPython launcher verifies `TokenIsAppContainer`, expected profile SID, and zero capability SIDs before resuming.
- Combined launchers create children suspended. The combined launcher applies AppContainer startup attributes and an explicit three-handle stdio list, assigns the process to a Job Object, checks membership and queried limits, and then resumes.
- Job Objects configure kill-on-job-close, active-process, job-memory, and CPU hard-cap limits. Recorded tests exercise selected limits and root/descendant termination.
- ACL snapshots are restored on the tested successful cleanup path. The Python runtime run reported 12 snapshots restored, profile deletion HRESULT `0x00000000`, and staged/build data removed.
- The CPython preflight rejects non-Windows, unsupported architecture/edition, non-CPython or non-3.13.14 runtimes, missing runtime files/DLLs, and insufficient .NET Framework version before the sandbox test run.
- Production API code has explicit permission checks and separate tool approval/enable state (`backend/app/api/tools.py:51-75,83-120,215-250`). Workspace execution uses proposal/approval endpoints and compares a recorded hash at approval (`backend/app/api/workspace_executions.py:58-80,98-132`). Workspace path resolution rejects traversal (`backend/app/core/security.py:23-37`).
- Production tool/project/workspace runners cap output and set timeouts. Those are availability controls, not process-tree isolation.

### Controls not established by these prototypes

- Comprehensive denial of user-profile or unrelated-file access; denial was tested only for selected fixture paths.
- Comprehensive network isolation. It remains **UNPROVEN**.
- Containment of arbitrary generated code, interpreter vulnerabilities, extension/native behavior, or every possible process creation route.
- Robust cleanup after actual `TerminateJobObject`, wait, ACL restore, profile deletion, pipe, or disk cleanup failures.
- Production package downloads and verification inside AppContainer/Job Object isolation.
- Bounded IPC for arbitrary generated code in the native prototypes.
- Compatibility beyond one Windows 11 Home Single Language x64 host/build and CPython 3.13.14 x64.
- Authenticode signing, release provenance, active combined-sandbox CI release, or Linux implementation.

## Production integration risks by workload

1. **ToolFactory tools:** current generated tools execute in the backend user's normal process token context through `toolkit/sandbox.py`; their Python audit hook is defense in depth. Third-party packages are installed by host `pip` first. Integrating the native launcher must keep package approval and tool approval separate, isolate package installation as well as imports/tests, and preserve result/test protocol without granting access to the backend's data directory.
2. **Projects:** project programs/tests currently run in ordinary subprocesses with Python audit-hook restrictions. Projects intentionally need project-folder writes, while test/runtime scratch should be separate. A policy that grants all of the workspace or backend root would overgrant.
3. **Workspace scripts:** these have a separate approval workflow and only target approved `.py` paths, but the runner remains ordinary `Popen`; the production hash check has a file-replacement race unless it executes the same opened file object. Any native integration must keep approval checks server-side; frontend state is not an authorization boundary.
4. **Candidate dependencies:** the runtime staging prototype deliberately excludes third-party packages. It therefore does not establish that wheels can be imported in the proposed candidate environment, that package DLL loading works under the ACL policy, or that candidate dependency installation is safely isolated.

Each workload needs a distinct, minimal filesystem grant and Job policy. Tool calls normally need read-only tool source/dependencies, narrowly selected Python runtime files, and a scratch directory. Project execution may need project-local writes and a separate scratch root. Workspace execution should usually receive read-only workspace access plus scratch, unless approved operations explicitly require writes. Candidate installation needs a disposable candidate root and no access to the backend's tool library or user workspace. None of these production profiles is implemented here.

## Required gates before production integration

1. **Threat model and OS policy:** define data/process/network boundaries and Windows access expectations per workload. Prove exact file access using representative sensitive files and reparse-point cases. Keep network marked unproven until policy-specific evidence and cross-PC tests exist.
2. **Launcher lifecycle:** use one native launch path with suspended creation, AppContainer attributes, explicit handle inheritance, Job assignment, token/job verification, resource-policy verification, then resume. Any failure must terminate the whole Job, verify job-empty, close all handles, restore ACLs, delete the profile, and return a failure without continuing. Do not allow ordinary-process fallback.
3. **Bounded IPC and process policy:** frame/limit stdin, stdout, and stderr; impose output and execution quotas; prove descendant containment and cancellation. Add failure injection for every native call and cleanup operation.
4. **Path integrity:** canonicalize trusted roots, reject reparse points and traversal for every path component, and eliminate approval-hash/open TOCTOU races. Apply ACLs only to paths beneath a private unique run directory that untrusted actors cannot mutate.
5. **Candidate package workflow:** install and import only after explicit approval; isolate pip and test processes; pin/hash the full dependency closure; promote only after complete verification; preserve the separate tool approval gate.
6. **Distribution and compatibility:** sign native binaries, publish provenance/checksums through an active CI release workflow, and test standard-user operation on more than one Windows 11 Home and Pro PC before claiming compatibility. Decide explicitly whether Windows 10 is supported. Test each Python runtime build admitted by preflight.
7. **Production regressions:** ensure direct API calls cannot bypass approval; ensure disabled/unapproved tools cannot execute; run Windows sandbox lifecycle tests through real ToolFactory/project/workspace APIs; verify audit trails and cleanup; verify no production code path can fall back to unsandboxed subprocess execution.

## Final recommendation

**Not ready for production integration.** The prototypes establish valuable feasibility for combining AppContainer identity, selected ACL grants, and Job Object controls on one Windows 11 Home machine. They do not yet establish a production-grade security boundary: network isolation is unproven, filesystem coverage is narrow, cleanup failure behavior needs strengthening, IPC is not bounded in the native harnesses, package installation remains outside OS isolation, portability/signing are incomplete, and production runners have not been migrated. Continue using the prototypes only for controlled benign validation until the gates above are met and independently reviewed.
