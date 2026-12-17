# ForgeAI VHDX Feasibility Experiment

This isolated PowerShell 5.1 experiment checks whether a fixed, fully allocated 3 GiB VHDX can be created, measured, attached without a drive letter, formatted, filled to its virtual capacity, detached, and deleted on the current Windows 11 Home x64 machine.

It is not part of ForgeAI production code and installs no service or driver. The script contains in-memory C# P/Invoke declarations for `virtdisk.dll` and filesystem APIs; it creates no compiled launcher. The experiment has **not** been run as part of preparing this prototype.

## Prerequisites

- Windows PowerShell 5.1, 64-bit, run as Administrator.
- Windows 11 Home x64 and the `virtdisk.dll` Virtual Disk API.
- `SeManageVolumePrivilege` already assigned to the elevated process token. If present but disabled, the script enables it only in its own process token. It does not change user-right assignments or local security policy. If the privilege is absent or cannot be enabled, it stops before any VHDX API operation.
- The Windows Storage PowerShell module and its `Get-Disk`, `Initialize-Disk`, `New-Partition`, `Format-Volume`, `Get-Partition`, and `Get-Volume` cmdlets.
- The `%TEMP%` host volume must be local NTFS, uncompressed and non-EFS. The temporary directory itself and the created backing file are checked for reparse, compressed, encrypted, or sparse attributes.
- Free host storage must cover 3 GiB, a 256 MiB creation/metadata headroom, and a reserve of `max(10 GiB, 5% of host volume capacity)`. The script rejects the run if it cannot establish these values.

The script never grants privileges, changes permanent ACLs, changes firewall/security policy, or installs services. It does not use dynamic or sparse VHDX files.

## Run

Review the script first. Then open **Windows PowerShell as Administrator** and invoke it explicitly:

```powershell
& '.\security_prototypes\vhdx_feasibility\vhdx_feasibility.ps1' -RunExperiment
```

Without `-RunExperiment`, the script exits without performing the experiment. It does not launch UAC or self-elevate.

## Operations performed

1. Read OS edition/build/architecture, token privilege state, host filesystem, allocation unit, and free-space reserve.
2. Create a unique directory below `%TEMP%` and create a 3 GiB VHDX with `CREATE_VIRTUAL_DISK_FLAG_FULL_PHYSICAL_ALLOCATION`. Creation uses the version-2 API with `VIRTUAL_DISK_ACCESS_NONE`, then reopens the exact image with attach/query rights.
3. Query the VHD identifier, fixed provider subtype, virtual and provider-reported physical sizes.
4. Independently inspect the backing file using `GetFileInformationByHandleEx(FileStandardInfo)`, `GetCompressedFileSizeW`, and `FSCTL_QUERY_ALLOCATED_RANGES`. The proposed file-allocation upper bound is `ceil(EOF / NTFS allocation unit) * NTFS allocation unit`; EOF includes the VHDX container structures. This bound applies to the backing file’s NTFS allocation only, not all host-volume metadata or unrelated disk usage. Sparse/compressed/EFS files, inconsistent measurements, any unallocated range, or allocation exceeding the bound prevent a PASS.
5. Attach using `ATTACH_VIRTUAL_DISK_FLAG_NO_DRIVE_LETTER`. Resolve the physical device path from the VHD handle and verify disk number, capacity, RAW partition state, and boot/system flags before initialization.
6. Immediately before disk initialization, partition creation, formatting, and the write test, recheck the physical path and disk/partition identity. The experiment initializes GPT, creates one partition without a drive letter, and quick-formats it as NTFS. **Formatting writes filesystem metadata to the temporary virtual disk.**
7. Write deterministic bytes through the verified volume GUID path, in 1 MiB chunks, with a strict maximum of virtual capacity plus one chunk. **This writes up to approximately 3 GiB inside the temporary virtual disk.** Only Win32 disk-full codes 112 or 39 count as a successful capacity test; other errors fail the check.
8. In `finally`, query loaded state, verify the same attached disk identity, detach, verify not-loaded state and absence of the matching disk, close the VHD handle, compare the original backing-file identity, and delete only that exact file. The temporary directory is removed only after it is empty.

## Output and evidence

The script emits one JSON report to the console with `PASS`, `FAIL`, `INCONCLUSIVE`, or `SKIPPED` for each check. It records environment details, Windows API/Win32 errors, VHD identifier and sizing, host allocation measurements, upper-bound calculation, disk/partition/volume identities, bytes written, disk-full code, and cleanup state. Overall `PASS` requires all reached mandatory checks and cleanup to pass; an inconclusive check cannot produce an overall pass.

`CreateVirtualDisk` and `GetVirtualDiskInformation` return Win32 status codes directly; filesystem calls record `GetLastError` where applicable. A failure does not get relabeled as disk-full or cleanup success.

## Failure and recovery

- All checks before `CreateVirtualDisk` are read-only. A failed preflight stops before a VHDX operation.
- If `CreateVirtualDisk` returns an error and leaves a partial file, the script does not delete that unverified artifact.
- If attachment state, physical disk identity, VHD identity, file identity, or detach/delete state is uncertain, cleanup stops and preserves the artifact. The JSON report prints the exact recovery path and error details. An administrator must inspect the VHD attachment state and disk identity before manually detaching or deleting it.
- The script never force-detaches, formats an unidentified disk, deletes an image that may be attached, or recursively removes a nonempty temporary directory.
- A failed experiment may therefore intentionally leave an artifact for administrator recovery; do not delete it until attachment/use has been checked.

## Limitations

- This is a one-host experiment, not compatibility evidence for other Windows editions/builds.
- The calculated bound covers the VHDX backing file’s allocation on the measured NTFS host volume. One 3 GiB sample does not validate a general multi-volume ledger, concurrent reservation accounting, other cluster sizes, or a production physical-allocation helper.
- PowerShell Storage cmdlets provide disk/partition identity observations; the experiment does not exercise service identities or broker authorization.
- It does not validate production broker services, crash recovery, AppContainer ACLs, aggregate storage accounting, package installation, or network isolation. Network isolation remains **UNPROVEN**.
- Passing this test would establish only that the tested operations succeeded on this specific machine and build. It would not authorize production integration or replace the Stage B acceptance gates.
