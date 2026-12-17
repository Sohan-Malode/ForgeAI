# Combined AppContainer + Job Object Feasibility Prototype

Standalone proof of concept for applying Windows AppContainer identity/capability restrictions and Job Object process/resource controls to the same benign child. It is not integrated with ForgeAI and does not execute generated tools, projects, workspace scripts, or package code.

## Design

The C# launcher calls documented Win32 APIs directly through P/Invoke. It creates a unique, zero-capability AppContainer profile, grants read/execute access only to the prototype executable and one fixture directory/file, then creates/configures a Job Object. It sets `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`, an active-process limit, a job memory limit, and a CPU hard cap.

The launcher constructs one `STARTUPINFOEX` attribute list with `PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES` and `PROC_THREAD_ATTRIBUTE_HANDLE_LIST`. Only three explicit anonymous pipe handles are listed for inheritance: stdin, stdout, and stderr. The harness creates an inheritable sentinel handle, confirms it is absent from the exact three-handle list, and verifies the child can use all three listed streams.

The child is created with `CREATE_SUSPENDED | EXTENDED_STARTUPINFO_PRESENT`. The launcher assigns it to the Job Object, verifies job membership and queried limits, verifies `TokenIsAppContainer`, the expected AppContainer SID, and the exact empty capability SID set, then resumes it. Any failed check terminates the suspended process/job and does not fall back to ordinary execution.

The prototype restores DACL snapshots, waits for the job to become empty, closes the job and process handles, deletes its temporary AppContainer profile, and removes its unique test directory. A cleanup error is reported and makes the test run fail.

## Prerequisites and run

- Windows 11 x64 with a detected Home or Pro edition ID. Windows 10 and Windows 11 Pro have not been tested; admission by the preflight is not a compatibility claim.
- Windows PowerShell 5.1+ and .NET Framework 4.5+ Full runtime.
- An already-installed .NET Framework C# compiler (`csc.exe`) at the standard Framework path. No compiler or package is installed automatically. End users do not need Python, Visual Studio, MSVC, or a C++ toolchain.
- No administrator rights are requested. Standard-user behavior must still be confirmed on additional machines.

From this directory in PowerShell:

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\run_tests.ps1
```

For a persistent local build, use `.\build.ps1`; its output is `build\CombinedSandbox.exe`. `run_tests.ps1` removes its build artifact after running. The native component is kept separate from ForgeAI's Python backend. A future GitHub release should publish architecture-specific signed artifacts and checksums/provenance; this prototype does not configure publishing or code signing.

## Tests performed by the harness

- Combined launch and independent verification of AppContainer token, SID, capability set, Job Object membership, and configured limits.
- Read permitted fixture and attempt a read from the separate denied fixture.
- Verify stdin/stdout/stderr communication and explicit handle inheritance.
- Active-process limit, memory limit, and CPU hard cap.
- Spawn a benign child process and verify inherited Job Object membership.
- Whole-job termination, timeout cleanup, forced root termination followed by whole-job cleanup, and forced parent interruption with kill-on-job-close.
- Inject Job Object assignment failure, expected-token mismatch, and invalid CPU-limit configuration; verify the child never resumes and the failure path cleans up.

The denied fixture is under `fixtures_denied\` and is never granted an AppContainer ACE. Test output includes Win32 errors, token SID/capability information, job membership/limit data, and cleanup markers. A child network attempt is not used as a pass condition: an absent network capability is checked in the token, but timeouts alone would not prove network denial. The Windows Firewall is never changed.

## Results

Verified by the standalone `run_tests.ps1` run on Windows version `10.0.26300`, edition `CoreSingleLanguage` (Windows 11 Home Single Language), x64, PowerShell `5.1.26100.9818`, .NET Framework Release `534296`. The C# probe does not use Python.

**Result: 16 passed, 0 failed, 0 inconclusive.** The same child reported `TokenIsAppContainer=1`, matched the created AppContainer SID, had exactly zero capability SIDs, was confirmed in its Job Object, and saw the queried resource limits before resume. The normal case exited with code 0. The permitted fixture read succeeded; the outside fixture read failed with Win32 **5** (`ERROR_ACCESS_DENIED`). Stdin, stdout, and stderr worked; the attribute list contained exactly three stdio handles and excluded the sentinel.

The active-process limit denied creation of the second process with Win32 **1816** (`ERROR_NOT_ENOUGH_QUOTA`). A 128 MiB job memory limit stopped committed allocation at 112 MiB with Win32 **1455** (`ERROR_COMMITMENT_LIMIT`). The CPU test configured rate `625/10000` on 8 processors and observed 1.52 CPU seconds over 2.62 wall seconds (ratio 0.58; expected aggregate capacity 0.50).

The launcher confirmed the spawned grandchild with `IsProcessInJob=1`. `TerminateJobObject` ended the root and grandchild with exit code 124 and active process count zero. Timeout, forced-root-termination, and parent-interruption cleanup passed. Injected Job assignment failure returned Win32 **6** (`ERROR_INVALID_HANDLE`) and the child was not resumed. An injected expected-SID mismatch was rejected with no resume call and zero active job processes. Invalid CPU rate configuration returned Win32 **87** (`ERROR_INVALID_PARAMETER`) before any child launch.

Cleanup reported four ACL snapshots restored, the temporary profile deleted, the run directory removed, and the compiled build artifact removed. These results verify combined behavior on this host only.

## Limitations

- Only the combined prototype's tested Windows configuration can be reported as verified. Other Windows 11 builds, Home variants, Pro, Windows 10, Python runtimes, and architectures remain unverified or are rejected by preflight.
- This uses a managed C# launcher that calls Windows APIs. It proves no filesystem/network isolation beyond the specific benign file checks, and no network denial is claimed. Zero token capabilities were verified; a network connectivity test was not part of this run.
- Job Objects provide process-tree/resource controls, not a VM or complete security boundary. CPU scheduling and memory allocation behavior vary by host.
- AppContainer and Job Object mechanisms share the Windows kernel. The tests do not certify resistance to kernel vulnerabilities, system misconfiguration, or every Windows API escape route.
- The test only adjusts ACLs on prototype-owned temporary directories and executable files. Production integration would require per-run staging, reparse-point defenses, exact workload policies, package isolation, API authorization preservation, and a broader compatibility matrix.
- This prototype has no production runner integration, package installer, GitHub Release, signing, or Linux backend.
