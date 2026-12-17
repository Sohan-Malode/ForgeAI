# Windows Job Object Feasibility Prototype

This standalone prototype checks whether Windows Job Objects can provide process-tree containment and practical resource limits for a benign child process. It is not connected to ForgeAI's production runners and does not execute generated or untrusted code.

## What it demonstrates

- Creates a Job Object and configures kill-on-job-close, active-process, job-memory, and CPU hard-cap limits.
- Launches each test child with `CreateProcess` and `CREATE_SUSPENDED`, assigns it to the Job Object, verifies membership, and only then resumes its primary thread. Assignment or verification failure terminates the suspended child and fails the test; there is no unsandboxed fallback.
- Checks that a child-created grandchild inherits Job Object membership.
- Uses `TerminateJobObject` for whole-job termination and checks timeout, forced-root-termination, and parent-interruption cleanup paths.
- Exercises active-process, memory, and CPU limits where the host supports them.
- Checks nested Job Object assignment because the invoking process may itself be inside a Job Object.

Job Objects manage Windows process groups and resource/accounting limits. They do **not** provide filesystem or network isolation, restrict access to personal files, or form a general security sandbox. This prototype does not replace AppContainer or Stage 3A Python restrictions, and it is not a production security boundary by itself.

## Requirements

- Windows x64 and Windows PowerShell 5.1 or newer.
- A .NET Framework C# compiler already present on the machine. The build script looks for `csc.exe` under `%WINDIR%\Microsoft.NET\Framework64\v4.0.30319\` and then `%WINDIR%\Microsoft.NET\Framework\v4.0.30319\`. It installs nothing and fails if neither compiler is present.
- No Python, Visual Studio, C++ compiler, external package, or elevation prompt is used. Standard-user behavior was not separately verified. The exact observed host was Windows 11 Home Single Language, x64, build 26300, PowerShell 5.1, running under a parent already contained in a Job Object. Other Windows editions/builds were not tested.

## Build and run

From this directory in Windows PowerShell:

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\build.ps1
.\build\JobObjectPrototype.exe
```

Or run the complete standalone test sequence, which builds and removes the temporary executable:

```powershell
.\run_tests.ps1
```

`run_tests.ps1` also removes its unique `tests\run-*` directory. The scripts validate that cleanup paths stay under this prototype directory. A nonzero exit code indicates a failed or inconclusive check.

## Latest observed run

Tested on Windows 11 Home Single Language x64, Windows version reported by `RtlGetVersion` as `10.0.26300`, 8 logical processors, .NET CLR `4.0.30319.42000`, PowerShell `5.1.26100.9818`.

| Check | Result and observed behavior |
|---|---|
| Suspended child assignment and normal exit | Passed; child exited with code 23 after resume. |
| `TerminateJobObject` on root and grandchild | Passed; root exit code 124; both processes signaled terminated. |
| Timeout cleanup | Passed; timeout path terminated root and grandchild using `TerminateJobObject`. |
| Forced root termination | Passed; grandchild remained alive after terminating only the root, then was terminated by `TerminateJobObject`. |
| Active-process limit | Passed; second process creation was denied with Win32 error 1816 (`ERROR_NOT_ENOUGH_QUOTA`). |
| Job memory limit | Passed; with a 96 MiB job limit, allocation stopped at 80 MiB with Win32 error 1455 (`ERROR_COMMITMENT_LIMIT`). |
| CPU hard cap | Passed; configured rate 625/10000 (6.25% of aggregate processor capacity on 8 processors); observed CPU 1.16 s over 2.08 s wall time (ratio 0.56, expected capacity 0.50). Timing is scheduler-dependent. |
| Nested Job Objects | Passed; current process was already in a Job Object, and outer and inner membership checks both succeeded. |
| Parent interruption cleanup | Passed; forcibly terminating the owner process closed the kill-on-job-close handle and both root and grandchild exited. |

Run totals: **9 passed, 0 failed, 0 inconclusive**. Temporary test resources and the build artifact were reported cleaned. These results establish observed behavior on this host only; they are not a compatibility claim for other Windows releases or configurations.

## Limitations and interpretation

- This tests Job Object behavior only. It does not test AppContainer, ACL design, network restrictions, or production integration.
- The CPU hard cap is enforced by Windows scheduling and is not a precise wall-clock quota; observed ratios vary with scheduling and machine load.
- Memory allocation failure codes and the point of failure can vary with host memory pressure and Windows configuration.
- Nested Job Objects worked on the tested Windows 11 Home host, including when the parent process already belonged to a Job Object. Other host nesting policies and launch contexts remain unverified. The launcher fails closed if assignment/configuration fails.
- The prototype uses a benign copy of its own executable as a test child. It does not accept arbitrary commands or source code.
- Job Object limits do not establish an OS security boundary for filesystem or network access. Further isolation work is required before considering untrusted tool execution.

## Files

- `launcher/JobObjectPrototype.cs` — native Win32 interop and benign test harness.
- `build.ps1` — compiles the standalone x64 launcher with an already installed .NET Framework compiler.
- `run_tests.ps1` — builds, runs tests, and cleans prototype-local artifacts.
