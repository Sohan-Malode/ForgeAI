# AppContainer feasibility prototype (Stage 3B.1)

This isolated prototype tests launching a benign Python probe in a Windows AppContainer. It is not integrated with ForgeAI's production runners, and it does not change Stage 3A protections.

## Current verification

The latest run was on Windows 11 Home Single Language 26H2, build 26300.9974, x64, CPython 3.13.14 x64, and Windows PowerShell 5.1. The caller token was not in the Administrators role. Seven preflight policy tests passed. Six prototype checks passed: PowerShell and staged Python both connected to the live host listener; the AppContainer token was verified with zero capability SIDs; Python exchanged stdin/stdout; the granted file was readable; and the outside file read failed with PermissionError (errno=13). The child loopback result was inconclusive. The launcher reported DACL restoration and profile deletion; the runner reported temporary runtime cleanup.

That is the only client configuration tested. Standard-user profile creation, ACL grant/restoration, and child execution all succeeded on this machine. Passing preflight on another Windows 10/11 Home/Pro x64 configuration means it meets eligibility checks; it does not establish compatibility. Windows 10, Windows 11 Pro, and other Python builds remain untested.

The AppContainer APIs are documented for desktop applications on Windows 8 and later, but API availability does not establish that this Python runtime staging or launcher works on every version or edition. [CreateAppContainerProfile requirements](https://learn.microsoft.com/windows/win32/api/userenv/nf-userenv-createappcontainerprofile)

## Prerequisites and preflight

The prototype currently admits only:

- Windows 10/11 client, x64, with a detected Home or Pro edition ID.
- CPython 3.13.14 x64 with `python.exe`, `python3.dll`, `python313.dll`, `Lib`, `DLLs`, `vcruntime140.dll`, and `vcruntime140_1.dll` available from the runtime or Windows system directory.
- .NET Framework 4.5+ Full runtime for the C# launcher.
- Windows PowerShell 5.1 or newer to run the scripts.

The exact Python version and dependencies are deliberately strict because only CPython 3.13.14 x64 has been tested. Preflight reports the Windows version/build, edition, OS architecture, Python implementation/version/architecture, and missing runtime components. Unsupported configurations stop before launcher build, AppContainer profile creation, ACL changes, or sandbox child launch. A preflight-eligible but untested Windows build is labeled as unverified.

To run from the repository root:

```powershell
Set-Location .\security_prototypes\appcontainer
.\run_tests.ps1
```

The checked-in prototype artifact is `dist\win-x64\AppContainerLauncher.exe` with a neighboring SHA-256 file. The test runner checks the hash pair before launch. End users do not compile the launcher. To verify the checksum manually in PowerShell:

```powershell
$expected = ((Get-Content .\dist\win-x64\AppContainerLauncher.exe.sha256 -Raw).Trim() -split '\s+')[0]
$actual = (Get-FileHash .\dist\win-x64\AppContainerLauncher.exe -Algorithm SHA256).Hash.ToLowerInvariant()
if ($expected -ne $actual) { throw 'Launcher checksum mismatch' }
```

Developers may explicitly rebuild the artifact with .\build.ps1 or run .\run_tests.ps1 -BuildLauncher. This requires the .NET Framework C# compiler on the development machine. The build script checks both 64-bit and 32-bit compiler locations and does not install tools. The current local x64 artifact SHA-256 is 76d8b56e3a889290cf7cbbb19cd4fe3affe703692001e162e802ece43380310c; CI should rebuild and publish its own artifact/checksum pair.

## GitHub build artifact

`ci\windows-build.yml` is a GitHub Actions workflow template that builds the x64 launcher and uploads the executable plus checksum as a short-lived workflow artifact. It does not publish a GitHub Release. GitHub only discovers workflows under the repository-root `.github/workflows/`; because this task is restricted to this prototype directory, the template is not active yet. Activating it requires copying it to that root location in a separately approved repository-level change. A future release can attach the verified artifact; no release has been published.

The launcher uses C# P/Invoke to call Win32 APIs; it is a managed executable, not a C++ native binary. CI builds the launcher so end users do not need Visual Studio, MSVC, or a compiler. The artifact still requires the .NET Framework runtime detected by preflight. Release signing and end-user distribution have not been configured.

## Security design

- A unique, capability-free AppContainer profile is required. Profile creation denial is fatal; there is no profileless SID or unsandboxed fallback.
- The launcher grants read/execute access only to the per-run staged runtime/probe directory, snapshots that directory's DACL, and restores it during cleanup.
- The Python child is created suspended with only stdin/stdout/stderr in the explicit inherited-handle list. Its token and expected AppContainer SID are checked before it resumes.
- The child environment includes only the AppContainer profile paths and `SystemRoot`. The profile folder is obtained through [`GetAppContainerFolderPath`](https://learn.microsoft.com/windows/win32/api/userenv/nf-userenv-getappcontainerfolderpath).
- No network capability is added. The launcher queries the child token capability SIDs and requires a count of zero. Host PowerShell and staged-Python positive controls verify the same listener before the AppContainer probe.
- The launcher waits up to 20 seconds and terminates the direct child on timeout. This is not a Job Object and does not constrain descendants, CPU, or memory.

This is a feasibility test, not an OS security certification. Python still shares the Windows kernel. Do not run generated or untrusted code with this prototype.

## Test result interpretation

The latest AppContainer socket result was Python TimeoutError with winerror=null and errno=null; no WSAEACCES code was observed. Both host-side controls connected successfully to the same listener. This is consistent with Windows AppContainer network isolation, which uses WFP filters that can silently drop traffic without the required capability ([Microsoft WFP/AppContainer troubleshooting](https://learn.microsoft.com/en-us/windows/security/operating-system-security/network-security/windows-firewall/troubleshooting-uwp-firewall)), but the timeout alone does not identify the filter or prove the exact cause. On this test machine, active firewall profiles were enabled with default outbound Allow and blocked-traffic logging disabled. Three local outbound block rules were also present, including a machine-specific rule that blocked loopback TCP for all programs; its local display name is omitted from this repository copy. WFP audit queries returned error 0x00000522 (required privilege not held), so a contribution from those environment firewall rules cannot be ruled out. Do not report this network check as verified isolation.

The filesystem probe requires a successful read of the permitted fixture and a denied read of the outside fixture (`PermissionError` with `errno=13`, or Win32 error 5). The test runner reports pass/fail/inconclusive counts separately.

## Troubleshooting

- **Preflight failure:** review the JSON environment report and the specific unsupported field. Install no dependencies automatically; use the documented CPython 3.13.14 x64 runtime and launcher artifact.
- **Launcher artifact missing:** obtain the `win-x64` artifact from the project release/distribution. Developers can build explicitly if the compiler is available. There is no ordinary unsandboxed launch fallback.
- **Profile or ACL permission denied:** the latest full test succeeded with the caller outside the Administrators role, so administrator privileges were not required in this configuration. The current user must be able to create its own AppContainer profile and have WRITE_DAC rights on the per-run directory it owns. If `CreateAppContainerProfile` returns `E_ACCESSDENIED` (`0x80070005`) or ACL APIs return Win32 error 5, setup stops; there is no self-elevation or fallback.
- **Profile-folder lookup fails:** the launcher reports the HRESULT and stops before process creation. The profileless fallback has been removed.
- **ACL update fails:** the launcher reports the Win32 error and stops before creating the Python child. If a later DACL restore fails, inspect the per-run directory ACL before retrying.
- **Network result is `INCONCLUSIVE` / timeout:** confirm the host positive control passed. The result only says the child did not reach the listener before timeout; investigate on that Windows build before claiming network denial.
- **Cleanup was interrupted:** the script removes temporary runtime/build data on ordinary exit, but a forced termination or power loss can interrupt cleanup. Inspect `tests\runtime-*` and the AppContainer profile/DACL before retrying.

## Limitations and next compatibility tests

- Only Windows 11 Home Single Language 26H2 build 26300.9974 and CPython 3.13.14 x64 have been tested. The current preflight found no missing runtime dependencies and detected .NET Framework Release 534296 (minimum accepted: 378389).
- Windows 10 Home/Pro and Windows 11 Pro are eligible candidates, not verified configurations. Windows 10 Home/Pro reached end of general support on October 14, 2025; use on those systems requires an applicable security-update arrangement or acceptance of the unsupported-OS risk. [Microsoft lifecycle notice](https://support.microsoft.com/en-us/windows/deployment/updates-lifecycle/windows-10-support-has-ended-on-october-14-2025)
- x86, ARM64, non-CPython runtimes, other Python versions, and editions outside the detected Home/Pro IDs are rejected.
- The CI workflow template builds on a Windows Server runner; that does not substitute for client Home/Pro and standard-user tests.
- Before claiming portability, test separate Windows 10 and 11 x64 Home and Pro PCs as standard users. In particular, diagnose network behavior without disabling firewall policy; the current child timeout has no native error code and remains inconclusive.
- Future Linux support should use a separate platform-specific security backend. This Windows prototype must never fall back to ordinary execution on other platforms.
