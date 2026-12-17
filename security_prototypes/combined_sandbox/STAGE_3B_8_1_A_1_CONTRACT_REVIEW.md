# ForgeAI Stage 3B.8.1-A.1 — Security Contract Review

**Review type:** Read-only design and evidence review.  
**Status:** No source, prototype, test, README, or contract files were changed. No code or tests were executed.  
**Decision:** **Requires another review before Stage B implementation.**

## Executive assessment

The contract is a useful, cautious target specification. It correctly separates proposed controls from implemented evidence, keeps Stage 3A checks, requires suspended creation and verification before resume, and explicitly leaves network isolation **UNPROVEN**. The prototype evidence supports feasibility of the basic AppContainer + Job Object launch sequence on one tested Windows 11 Home x64 machine, not production readiness or the proposed workload limits.

Several items prevent a direct implementation. The typed request gives the caller fields that appear to select policy or assert approval/source identity, while the contract says the trusted launcher selects policy. The native IPC framing, the backend-to-launcher transport, and the child’s raw standard streams are not tied together; the chosen native launcher also has no specified JSON parser. Candidate installation has no staged `pip`/installer in the tested Python runtime and no complete artifact-acquisition contract. Project overlay semantics are unresolved. Several numerical limits and the single-process rule are not validated against workloads, and one acceptance test requires a descendant even though the proposed production process limit forbids it.

### Evidence labels

- **Verified prototype evidence** means the behavior is recorded in inspected prototype source or its README/test report. It is limited to the prototype and its recorded machine.
- **Proposed contract** means a requirement or number in the reviewed specification; it is not evidence of implementation.
- **Assessment** means a design implication inferred from the inspected code and architecture.

## Critical issues

### C-1 — Request trust, policy selection, and approval binding are inconsistent (**BLOCKER**)

**Verified prototype evidence:** The current combined native harness accepts a fixed benign mode/payload and creates its own child; it is not a production request broker. Production APIs and database state hold tool/workspace approval context separately. The contract’s example request, by contrast, contains `policy_id`, `run_id`, `approved_files` paths/hashes, dependency-manifest hash, and workspace-approval data.

**Proposed contract conflict:** Shared rules say the caller cannot choose policy and that the trusted backend/native launcher selects it. A caller-provided `policy_id` can still be forged unless the contract defines who authenticates it and how the launcher maps an opaque request to trusted server-side state. File hashes and approval flags in an untrusted request are claims, not authorization evidence. A hash binds bytes only if the trusted service independently computed and stored it and the child is launched from those bound bytes.

**Risk/required change:** Before implementation, define the trust boundary and launch broker. Prefer an opaque, single-use run handle resolved by a trusted backend service to a server-owned immutable manifest and staging root. Derive workload policy from authenticated server-side state; do not accept policy limits, filesystem roots, approval booleans, or authoritative hashes from the client. Bind tool/project/workspace approval records to content hashes and recheck the staged object immediately before launch. Document the local same-user threat model, since a process running as the same user may be able to contact or impersonate a local broker unless it is authenticated.

### C-2 — IPC framing and channel ownership are undefined (**BLOCKER**)

**Verified prototype evidence:** The C# prototype passes explicit child stdin/stdout/stderr handles. The production Python harnesses exchange JSON on stdin and emit JSON/results on stdout; project and workspace runners also have their own process output handling. The prototype’s test reads use unbounded `ReadToEnd()` in multiple modes. The production harness has its own request and output caps, but the contract does not state whether the native launcher replaces or wraps that protocol.

**Proposed contract conflict:** The contract requires a 4-byte length-prefixed backend/native request and response, but also requires child standard streams. It does not define whether the framed request is sent to the native launcher, then decoded and re-serialized to the Python child, or whether child stdout itself is framed. It does not say how normal Python stdout, stderr, and protocol output stay distinct. A child can write arbitrary bytes to stdout, corrupting a protocol if that stream doubles as the response channel.

**Implementation risk:** The selected launcher is C# on .NET Framework. The contract requires duplicate-key rejection, finite-number checks, depth checks, and strict JSON validation but chooses no parser or validation layer. The current framework target does not provide the modern `System.Text.Json` API as a built-in dependency. Hand-written JSON parsing would be a security-sensitive implementation risk.

**Required change:** Specify separate channels and ownership. One viable design is backend↔launcher framed IPC over a dedicated inherited pipe, with the launcher constructing a bounded child request on child stdin; child stdout/stderr are separately drained as bounded byte streams, and a trusted wrapper parses only the child’s bounded result. Select and pin a maintained parser or define a small non-JSON binary protocol. Specify what happens on malformed frames, early EOF, duplicate keys, oversized lengths, pipe backpressure, and timeouts. Avoid unbounded reads in the launcher and tests.

### C-3 — Candidate package installation is not implementable from the stated runtime (**BLOCKER**)

**Verified prototype evidence:** `python_runtime/stage_runtime.py` stages CPython 3.13.14 x64, core DLLs, `Lib`, `DLLs`, and runtime DLLs, while intentionally excluding `site-packages`, `ensurepip`, and `venv`. Thus the tested staged runtime does not contain `pip` or a virtual-environment installer.

**Proposed contract:** Candidate installation writes a candidate dependency root from an offline wheelhouse, with a 300-second timeout and 512 MiB memory, but does not define which trusted component populates the wheelhouse, selects transitive dependencies, verifies hashes, extracts wheels, or invokes installation.

**Risk/required change:** Do not add network access to the candidate. Define a trusted artifact acquisition and verification stage outside the sandbox, including approved index/source policy, complete pinned dependency closure, hash lock, wheel-only format, size/count limits, and an immutable handoff. Then define a sandboxed installer implementation that is itself staged or supplied as a reviewed trusted component. Treat wheel/archive parsing and install scripts as untrusted workload; do not run package hooks outside the candidate’s isolation. A later import/verification run must use the exact installed tree hash and same candidate identity. Package version strings alone are insufficient.

### C-4 — Project overlay behavior is unresolved and affects semantics (**BLOCKER**)

The contract proposes a disposable copy-on-write overlay for project testing and execution but leaves the implementation open. Windows has no generally available, built-in OverlayFS equivalent that can simply be assumed on Windows Home and Pro. The choices have materially different cost and semantics; see the overlay assessment below. The contract must decide whether writes are discarded, returned as a diff, or promoted through a separate approval workflow, and how source files are snapshotted and bound to approval. Stage B should not implement “overlay” as a label without these semantics.

### C-5 — “Network deny” goal conflicts with the evidence rule (**HIGH**)

The contract correctly says network isolation is **UNPROVEN** and says unresolved evidence must not be described as denial. However, workload policy also makes no-network a required target. It must explicitly distinguish “no network capabilities requested” from “network access is denied.” The prototype’s network suite has inconclusive communication outcomes; zero capability SIDs and timeouts do not establish comprehensive network denial. Decide whether Stage B may ship with network access merely not granted by design but not verified, and which operations must be disabled until a causal denial control is demonstrated. Do not turn the current evidence into a pass.

## Workload-by-workload policy review

All limits below are **proposed**, not demonstrated production settings. “One process” means one active process in the Job Object and therefore prohibits any child process, including otherwise benign helpers.

| Workload | Assessment | Finding |
|---|---|---|
| ToolFactory tool verification | 256 MiB may be workable for small pure-Python functions but is unvalidated for common scientific/data libraries. A 10% aggregate CPU hard cap can make tests very slow; 30 seconds per invocation plus 120 seconds per suite needs a rule for whether limits stack and whether repair attempts share an overall deadline. The full declared test suite and independent checks must be included in suite accounting. One process blocks test code that legitimately spawns helpers; if such behavior is intentionally unsupported, make that contract explicit and test the denial. | **HIGH** |
| Approved ToolFactory execution | 256 MiB/10%/15 seconds may reject legitimate tools with large inputs, imports, or slower algorithms. Current production tool run timeout is shorter (10 seconds), so the proposed limit changes behavior and needs an explicit migration/UX decision. Input/output caps require a definition of whether JSON envelope bytes, decoded args, returned value, and logs all count. One process is a reasonable conservative initial rule only if subprocess use is intentionally unsupported. | **HIGH** |
| Generated project testing | 512 MiB and 60 seconds may be too small for `unittest discover`, import-heavy projects, or suites with multiple tests. A single 60-second budget for the whole suite may conflict with per-test behavior. The workspace/project tree has no proposed file-count, total-byte, per-file, symlink/reparse-point, or traversal limits. “Disposable COW overlay” is not yet an implementable Windows mechanism. | **HIGH** |
| Generated project execution | “Project execution” needs a workload boundary: current project kinds include web/static previews as well as executable scripts. Browser-served web projects have a different process/network/file model and should not be silently mapped to the Python runner policy. The 60-second timeout and 512 MiB ceiling may be wrong for long-lived interactive workloads; if execution must be short-lived, state that user-visible constraint. Overlay writes need a defined discard/export/promote behavior. | **HIGH** |
| Approved workspace script execution | Read-only workspace plus scratch writes preserves the current intended model, but the policy must define whether the script sees the full workspace or only the approved file and explicitly required imports. Current approval hash checking can still have a time-of-check/time-of-use gap unless launch uses a sealed snapshot or revalidates file identity and content at the final boundary. 30 seconds is compatible with the existing maximum but not evidence of acceptable workload latency. | **MEDIUM** |
| Candidate package installation | 300 seconds is plausible for offline installation but cannot be judged without a wheel-count/total-size cap. 512 MiB may be low for extracting larger dependency sets. A 20% CPU cap may make installation impractical. Installation should not be combined with ordinary code verification in the same request or permission set. It needs write access only to one candidate dependency root and scratch; package cache and base runtime must be read-only. No network capability is appropriate, but the host artifact acquisition process is outside this policy and needs its own contract. | **BLOCKER** |
| Candidate import and verification | 512 MiB/60 seconds needs representative import/test measurements. It must see a read-only candidate package tree and cannot mutate either the base runtime or package artifact after hash approval. The exact imported tree hash must be the one produced by the approved install. One process may prevent test tools with subprocesses. Candidate must remain non-runnable and unapproved after any failure. | **HIGH** |

### One-process policy and Job Object tests (**HIGH**)

The proposed production `active_process_limit = 1` is a defensible least-privilege default if all seven workloads prohibit subprocesses. It is not compatible with acceptance tests that spawn a child, test whole-tree termination, or retain a pipe in a descendant. The contract should distinguish:

1. Production workload policy: `1` if subprocess execution is explicitly unsupported.
2. Dedicated test-only policy: a small, fixed allowance (for example 2–4) for testing process containment and tree cleanup, with no production request able to select it.

The acceptance test should prove a child is contained under the test-only policy and prove that the production policy prevents child creation. Do not weaken production limits for test convenience. Python `multiprocessing`, `subprocess`, test runners, and package installer subprocess behavior must be inventoried before setting limits.

## Resource-limit recommendations

1. **Treat current values as provisional.** Collect peak private commit, CPU time, wall time, input sizes, and output sizes from a fixed benign corpus on the only currently tested configuration. Include cold-start imports and worst-case supported workload examples. Select defaults with measured headroom and a hard upper cap. **HIGH**
2. **Define memory semantics.** The prototype uses Job Object job-memory limits; this is a job commit limit, not an RSS/resident-memory limit. Report the exact Windows limit flag and measured query value. Python’s recorded 128 MiB test reached `MemoryError` around 112 MiB, illustrating overhead and that a nominal cap is not equivalent to usable heap. **HIGH**
3. **Define CPU semantics.** A Job Object CPU hard cap is an aggregate scheduling cap, not a per-process percentage or wall-clock deadline. Record whether values are 10%/20% of one logical processor’s capacity or of total machine capacity, and ensure the launcher converts percent to the native API units correctly. Keep a separate wall timeout and cancellation deadline. **HIGH**
4. **Define timeout layering.** Give each workload one hard end-to-end deadline covering launch, IPC, execution, drain, and cleanup, with optional per-test sub-deadlines that cannot extend the global deadline. State whether the 30s tool test plus 120s suite means 120s total or 120s after per-test budgets. Repairs must have a separate bounded lifecycle or share a request-wide ceiling. **HIGH**
5. **Define byte accounting.** Clarify whether input limits include framing and UTF-8 bytes, and whether stdout/stderr counts include wrapper output, logs, and JSON. Apply byte limits while streaming, not after buffering. On overflow, stop input, terminate the Job, drain/close handles safely, and report an explicit limit reason. The proposed response cap must be at least the sum of independently allowed stdout, stderr, and bounded metadata or those outputs must be returned separately. **HIGH**
6. **Add storage limits.** Job Objects do not limit disk writes. Set per-run maximum file count, total scratch bytes, individual file size, and candidate dependency-tree size; enforce them with a quota mechanism or a trusted broker that stops/terminates on quota breach. **HIGH**

The current CPU prototype recorded scheduler-dependent behavior; its result is not sufficient to validate exact latency or fairness for production. Limits should be documented with tolerance and tested under load, not asserted as exact wall-clock guarantees.

## Project overlay implementation assessment

### Recommended first implementation: immutable source snapshot plus full private copy (**HIGH**)

Create a trusted, immutable source snapshot after validating and hashing project files. Copy it into a unique per-run directory on the same controlled volume, apply a restrictive ACL, and execute from that copy. Keep the source snapshot read-only to the child. After termination and verified Job emptiness, collect a bounded manifest/diff from the run copy. Discard it by default; only a separate user-reviewed workspace/project proposal may export selected outputs. This is slower and uses disk proportional to project size, but its behavior is portable and testable on the current Windows Home setup without assuming optional features.

Define limits for file count, total bytes, path depth/name length, and copy duration. Reject reparse points and hard links in the input tree or copy file contents by handles while checking file identity. Revalidate source identities/hashes during or immediately before snapshot creation to close path races. Do not copy ACLs from untrusted source trees.

### Alternatives and compatibility

- **Hard links:** Not a safe writable overlay. Writes or truncation through the run tree affect the same underlying file as the source. Reject for mutable run trees.
- **NTFS block cloning / `FSCTL_DUPLICATE_EXTENTS_TO_FILE`:** May reduce copy cost but is not a portable Windows 10/11 filesystem guarantee. Microsoft’s API page does not specify a supported minimum client, and block cloning depends on filesystem/storage support. Use only as an optional optimization with capability probing and a full-copy fallback that preserves the same security semantics; never treat it as the isolation boundary. [Microsoft API documentation](https://learn.microsoft.com/en-us/windows/win32/api/winioctl/ni-winioctl-fsctl_duplicate_extents_to_file)
- **ProjFS:** Projects a backing store as a file tree, but is an optional Windows component that must be enabled (Microsoft documents elevation for enabling it); it is a separate provider implementation with reparse-point/lifecycle complexity. It cannot be a baseline requirement for an unprivileged Home installation. [Microsoft ProjFS overview](https://learn.microsoft.com/en-us/windows/win32/projfs/projected-file-system), [enabling ProjFS](https://learn.microsoft.com/en-us/windows/win32/projfs/enabling-windows-projected-file-system)
- **Windows Sandbox / VM / containers:** Not suitable as an assumed baseline because the project explicitly targets Home and does not assume these features are installed. They could be future optional backends with separate support gates.

**Decision required:** Specify project outputs and current project kinds. Python projects can use a copy-run-diff flow. Static web projects should be separately scoped: serving/rendering content is not equivalent to running a generated Python process, and browser-side active content has a different security boundary.

## Windows API and compatibility risks

| Finding | Review |
|---|---|
| Suspended creation ordering | **ACCEPTABLE:** The combined prototype’s sequence—create restricted AppContainer identity/ACLs, configure Job, create suspended with `STARTUPINFOEX`, assign to Job, verify token and membership, then resume—is supported by the inspected prototype pattern. Keep every failure path fail-closed and wait for termination before resource cleanup. This is prototype evidence only, not production verification. |
| Job emptiness before cleanup | **HIGH:** The combined prototype has cleanup paths that wait for root termination and call `WaitEmpty`, but at least one path ignores the boolean result; `Child.Dispose` also ignores the Job-empty result. The contract’s requirement to verify emptiness is stronger than current evidence. Define bounded wait, escalation, persistent `CLEANUP_PENDING`, and never restore ACL/delete staging while any member may remain. |
| Job limits and nested jobs | **MEDIUM:** The prototype tests establish behavior only on the one recorded Windows build. Existing host/job nesting, UI launchers, debuggers, and parent process job membership can affect assignment. Preflight must query actual assignment and fail closed; report `ERROR_ACCESS_DENIED` or the exact API result without fallback. Do not claim all Home/Pro versions based on one machine. |
| AppContainer ACL scope | **HIGH:** ACL grants must cover the staged interpreter, required DLLs and stdlib files as well as test/workload inputs. The prototype’s runtime staging is intentionally narrow, but packaged runtime dependencies and Windows loader access need per-file/dir inventory. DACL snapshots and restoration need concurrency-safe ownership and handling of inherited ACEs. |
| Profile lifecycle | **MEDIUM:** Profile create/delete is recorded, but shared/reused profile concurrency and cleanup after process or host crash require a recovery policy. Deleting a profile is not equivalent to revoking all ACEs already added to arbitrary objects. Prefer stable dedicated profile identity with narrowly managed grants and a reconciliation journal, or prove per-run profile lifecycle concurrency. |
| Python runtime | **HIGH:** The evidence is CPython 3.13.14 x64 on one Windows 11 Home build. Staging the tested Store-installed runtime into a private directory is useful evidence but not a reproducible distribution strategy across PCs. Confirm VC runtime availability, DLL search behavior, isolated `-I -S` mode, encodings/temp paths, and all required stdlib resources in a clean supported install. |
| Native launcher distribution | **MEDIUM:** Prototype compilation depends on a local .NET Framework compiler; release artifacts, signing, hashes, update policy, and supported runtime prerequisite are not finalized. Pin toolchain, build reproducibly in CI, sign binaries, publish checksums, and verify artifact signatures/hashes before use. Keep native component separate as specified. |

## IPC and bounded-output implementation risks

The proposed four-byte little-endian frame is implementable, but requires precise operational rules:

- Reject zero, oversized, truncated, malformed, and inconsistent lengths before allocating a body buffer.
- Parse strict UTF-8 and reject duplicate keys, non-finite values, excessive nesting, invalid surrogate sequences, and unknown security-sensitive fields.
- Limit every field in encoded bytes and decoded semantic units; Unicode character count and UTF-8 byte count differ.
- Define whether launcher owns protocol framing or a broker does. Never multiplex arbitrary child stdout with framed control messages.
- Read stdout/stderr concurrently in fixed-size chunks under one monotonic deadline. Sequential draining can deadlock if the other pipe fills. Never call `ReadToEnd()` on untrusted child output.
- Cap queued bytes as well as final bytes. If output exceeds its cap, terminate the complete Job, wait for emptiness, and then return a bounded structured overflow result.
- Handle input backpressure: a child may not read stdin; a writer must not block the timeout/cancellation thread.
- Define whether EOF is required after the one frame and whether multiple frames are allowed. For one request per process, reject trailing data.
- Bound launcher/backend diagnostic text; exception messages and paths can reveal local information.

These are **HIGH** implementation requirements, not verified controls. The current combined prototype’s `ReadToEnd()` behavior must not be copied into production.

## Missing decisions before Stage B

1. **BLOCKER — Trust/API model:** Who can invoke the native launcher? How is the caller authenticated? How are database approval and immutable source/dependency hashes bound to the launch request? What protects same-user local IPC?
2. **BLOCKER — Protocol ownership:** Exact backend↔native and native↔child channels, parser dependency, framing behavior, response schema, and cancellation semantics.
3. **BLOCKER — Candidate install supply chain:** Trusted artifact acquisition, exact transitive lock/hash format, installer implementation without current staged `pip`, wheelhouse limits, extraction controls, and package-tree promotion hash.
4. **BLOCKER — Project overlay:** Full copy versus optional optimization; source snapshot format; discard/export/promotion behavior; project file count/size and handling of web projects.
5. **HIGH — Network objective:** Whether Stage B is permitted when network denial is still unproven, and which features remain disabled. Define sufficient causal evidence; host positive control plus causal policy telemetry/packet result or equivalent, not timeout alone.
6. **HIGH — Policy measurements:** Validate memory, CPU, timeout, process, stdin/stdout/stderr, disk and project-size values against representative test corpora. Define fallback if workload exceeds policy (fail with clear reason, never silently raise limits).
7. **HIGH — Process model:** Explicitly prohibit subprocesses in production workloads or designate specific workload policies allowing them. Separate test-only tree policy from production policy.
8. **HIGH — Python scope:** Specify which project kinds execute Python, whether generated tests can import dependencies, and which runner/helper files are trusted and staged.
9. **MEDIUM — Filesystem roots:** Exact staged roots, runtime and OS DLL access, scratch/temp paths, environment variables, current directory, and whether an approved workspace script receives whole workspace or only selected inputs.
10. **MEDIUM — Cleanup recovery:** State durable record format/location, retry/reconciliation strategy after ForgeAI crash, behavior on reboot, and who can clean a quarantined directory/profile.
11. **MEDIUM — Compatibility:** Pin tested Windows build/Python exactly for initial gate; define how launcher version and policy version are negotiated and how incompatible artifacts fail closed.

## Revised recommendations

1. Resolve C-1 through C-4 before writing production launcher or adapter code.
2. Keep the seven policy values as **provisional ceilings**. Start with measured input/output/storage caps and conservative deadlines, then tune from a fixed benign corpus. Document API-specific semantics (Job memory limit, CPU cap units, total deadline).
3. Use one-process production limits only after documenting no-subprocess behavior and adding separate test-only Job policy for containment tests.
4. Implement project execution from an immutable source snapshot using a full private copy first. Preserve the original project; discard output by default and use existing proposal/approval paths for any export. Add optional block-clone optimization only after separate compatibility tests.
5. Keep candidate package download outside execution isolation as a trusted, constrained acquisition step; verify complete lock/hash closure, then pass a read-only wheelhouse to an isolated installer. Do not permit package code or installer subprocesses outside the Job.
6. Separate network intent from evidence in API/UI/status. Until policy denial has causal evidence, expose “network isolation unverified” and disable workflows whose safety depends on denial.
7. Add a policy matrix keyed by workload enum and versioned in the native launcher. Requests should identify a trusted opaque job, not set policy or assert approvals.
8. Make output collection asynchronous and bounded; enforce cleanup gates on verified Job emptiness and record unresolved cleanup for recovery.
9. Stage B should begin with a non-production launcher adapter and test harness. Production integration only after compatibility, failure injection, resource-bound, authorization, and regression gates pass on every declared supported environment.

## Stage B readiness decision

**Requires another review; not ready for Stage B implementation.**

The combined prototype supports feasibility of applying AppContainer and Job Object controls to one suspended child on the recorded machine. It does not establish production request authorization, the proposed IPC contract, candidate package installation, Windows project overlay semantics, bounded production IPC, broad compatibility, or network isolation. The BLOCKER decisions above must be resolved in a revised contract. After that revision, review the final interface and measurable acceptance criteria before implementation begins. Network isolation must remain **UNPROVEN** unless separately established with sufficient causal evidence.

## Sources inspected

- `STAGE_3B_8_1_A_SECURITY_CONTRACT.md` (proposed contract)
- `STAGE_3B_8_1_REMEDIATION_ROADMAP.md` and `STAGE_3B_8_FINAL_SECURITY_AUDIT.md`
- Combined launcher and test source under `combined_sandbox/launcher/`
- Python staging/preflight/reliability source and README under `combined_sandbox/python_runtime/`
- Standalone AppContainer and Job Object prototype source and READMEs
- Production ToolFactory, project, workspace, candidate dependency, and API implementation for comparison
- Microsoft documentation for [FSCTL_DUPLICATE_EXTENTS_TO_FILE](https://learn.microsoft.com/en-us/windows/win32/api/winioctl/ni-winioctl-fsctl_duplicate_extents_to_file) and [Windows Projected File System](https://learn.microsoft.com/en-us/windows/win32/projfs/projected-file-system)

No tests or prototype executables were run for this review. Recorded results were read from existing documentation only.
