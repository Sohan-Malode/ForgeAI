[CmdletBinding()]
param(
    [switch]$RunExperiment
)

Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

if (-not $RunExperiment) {
    Write-Output 'No operation performed. Review README.md, then explicitly invoke with -RunExperiment from elevated Windows PowerShell 5.1.'
    exit 2
}

$script:Results = New-Object 'System.Collections.Generic.List[object]'
$script:Fatal = $false
$script:MandatoryIncomplete = $false
$script:TempDirectory = $null
$script:VhdPath = $null
$script:VhdHandle = [IntPtr]::Zero
$script:VhdCreated = $false
$script:AttachState = 'NOT_ATTEMPTED'
$script:PhysicalPath = $null
$script:DiskNumber = $null
$script:DiskGuid = $null
$script:PartitionNumber = $null
$script:PartitionGuid = $null
$script:PartitionOffset = $null
$script:PartitionSize = $null
$script:VolumePath = $null
$script:FileIdentity = $null
$script:FileAllocatedBytes = $null
$script:NativeTypeLoaded = $false

function Add-Result {
    param(
        [Parameter(Mandatory = $true)][string]$Name,
        [Parameter(Mandatory = $true)][ValidateSet('PASS','FAIL','INCONCLUSIVE','SKIPPED')][string]$Status,
        [Parameter(Mandatory = $true)][string]$Details,
        [Nullable[long]]$Win32Error = $null
    )
    $item = [ordered]@{ check = $Name; status = $Status; details = $Details }
    if ($null -ne $Win32Error) { $item.win32_error = [long]$Win32Error }
    $script:Results.Add([pscustomobject]$item)
    if ($Status -eq 'FAIL' -or $Status -eq 'INCONCLUSIVE') { $script:MandatoryIncomplete = $true }
}

function Stop-Experiment {
    param([string]$Message, [int]$Win32Error = 0)
    if ($Win32Error -ne 0) {
        Add-Result -Name 'Experiment stopped' -Status FAIL -Details $Message -Win32Error $Win32Error
    }
    else {
        Add-Result -Name 'Experiment stopped' -Status FAIL -Details $Message
    }
    $script:Fatal = $true
    throw $Message
}

function Assert-CurrentDiskIdentity {
    param([switch]$RequirePartition)

    if ($null -eq $script:DiskNumber -or [string]::IsNullOrWhiteSpace($script:PhysicalPath)) {
        throw 'No verified physical-disk identity is recorded.'
    }

    $pathNow = [ForgeAiVhdxNative]::GetVirtualDiskPhysicalPath($script:VhdHandle)
    if (-not [string]::Equals($pathNow, $script:PhysicalPath, [StringComparison]::OrdinalIgnoreCase)) {
        throw "Virtual disk physical path changed: expected '$($script:PhysicalPath)', observed '$pathNow'."
    }

    $disk = Get-Disk -Number $script:DiskNumber -ErrorAction Stop
    if ([uint64]$disk.Size -ne [uint64]$script:CapacityBytes) {
        throw "Disk capacity identity mismatch for disk $($script:DiskNumber)."
    }
    if ($disk.IsBoot -or $disk.IsSystem) {
        throw "Refusing operation: disk $($script:DiskNumber) is marked boot/system."
    }
    if ($null -ne $script:DiskGuid -and [string]$disk.Guid -ne [string]$script:DiskGuid) {
        throw "GPT disk GUID changed for disk $($script:DiskNumber)."
    }

    if ($RequirePartition) {
        if ($null -eq $script:PartitionNumber) { throw 'Partition identity was not captured.' }
        $part = Get-Partition -DiskNumber $script:DiskNumber -PartitionNumber $script:PartitionNumber -ErrorAction Stop
        if ([uint64]$part.Offset -ne [uint64]$script:PartitionOffset -or [uint64]$part.Size -ne [uint64]$script:PartitionSize) {
            throw 'Partition offset or size no longer matches the captured test partition.'
        }
        if ($null -ne $script:PartitionGuid -and [string]$part.Guid -ne [string]$script:PartitionGuid) {
            throw 'Partition GUID no longer matches the captured test partition.'
        }
    }
    return $disk
}

$script:CapacityBytes = [uint64]3GB
$script:HandleClosed = $false
$script:CleanupSafe = $false
$script:ExitCode = 1

try {
    # Read-only host preflight. No VHDX API is called until every gate below passes.
    $isAdmin = ([Security.Principal.WindowsPrincipal]::new([Security.Principal.WindowsIdentity]::GetCurrent())).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    if (-not $isAdmin) { Stop-Experiment 'The current process is not elevated as an Administrator.' }

    $editionKey = Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion' -ErrorAction Stop
    $edition = [string]$editionKey.EditionID
    $productName = [string]$editionKey.ProductName
    $build = [int]$editionKey.CurrentBuildNumber
    $osArchitecture = if ([Environment]::Is64BitOperatingSystem) { 'x64' } else { 'x86' }
    $processArchitecture = if ([Environment]::Is64BitProcess) { 'x64' } else { 'x86' }
    $osDescription = "product=$productName; edition=$edition; build=$build; os_architecture=$osArchitecture; process_architecture=$processArchitecture"
    Add-Result -Name 'Windows environment' -Status PASS -Details $osDescription
    if ($edition -notmatch 'Core|Home' -or $osArchitecture -ne 'x64' -or $processArchitecture -ne 'x64' -or $build -lt 22000) {
        Stop-Experiment "This experiment targets Windows 11 Home x64. Detected $osDescription"
    }

    if ($PSVersionTable.PSVersion.Major -ne 5 -or $PSVersionTable.PSVersion.Minor -ne 1) {
        Stop-Experiment "Windows PowerShell 5.1 is required; detected $($PSVersionTable.PSVersion)."
    }
    $virtdiskDll = Join-Path $env:SystemRoot 'System32\virtdisk.dll'
    if (-not (Test-Path -LiteralPath $virtdiskDll -PathType Leaf)) { Stop-Experiment "Required API library not found: $virtdiskDll" }

    $tempRoot = [IO.Path]::GetFullPath([IO.Path]::GetTempPath())
    $root = [IO.Path]::GetPathRoot($tempRoot)
    if ([string]::IsNullOrWhiteSpace($root) -or $root.Length -lt 2 -or $root[1] -ne ':') {
        Stop-Experiment "The TEMP path is not on a local drive-letter volume: $tempRoot"
    }
    $driveLetter = [char]::ToUpperInvariant($root[0])
    $hostVolume = Get-Volume -DriveLetter $driveLetter -ErrorAction Stop
    if ([string]$hostVolume.FileSystem -ne 'NTFS') {
        Stop-Experiment "The VHDX host volume must be NTFS; detected '$($hostVolume.FileSystem)'."
    }
    $tempItem = Get-Item -LiteralPath $tempRoot -Force -ErrorAction Stop
    if (($tempItem.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
        Stop-Experiment "TEMP root is a reparse point: $tempRoot"
    }
    if (($tempItem.Attributes -band [IO.FileAttributes]::Compressed) -ne 0 -or
        ($tempItem.Attributes -band [IO.FileAttributes]::Encrypted) -ne 0) {
        Stop-Experiment 'TEMP root is compressed or EFS-encrypted; refusing to create a VHDX there.'
    }

    $allocationUnit = [uint64]$hostVolume.AllocationUnitSize
    if ($allocationUnit -lt 512 -or $allocationUnit -gt 2MB) {
        Stop-Experiment "Could not establish a supported NTFS allocation unit; observed $allocationUnit bytes."
    }
    $fivePercentReserve = [uint64][Math]::Ceiling([double]$hostVolume.Size * 0.05)
    $hostReserve = [Math]::Max([uint64]10GB, $fivePercentReserve)
    $creationHeadroom = [uint64]256MB
    $requiredFree = $script:CapacityBytes + $creationHeadroom + $hostReserve
    if ([uint64]$hostVolume.SizeRemaining -lt $requiredFree) {
        Stop-Experiment "Insufficient host free space. Required at least $requiredFree bytes (3 GiB VHDX + 256 MiB metadata headroom + host reserve $hostReserve); observed $($hostVolume.SizeRemaining)."
    }
    Add-Result -Name 'Host volume preflight' -Status PASS -Details "drive=$driveLetter`: filesystem=NTFS; allocation_unit=$allocationUnit; free=$($hostVolume.SizeRemaining); reserve=$hostReserve; temp=$tempRoot"

    $nativeSource = @'
using System;
using System.ComponentModel;
using System.IO;
using System.Text;
using System.Runtime.InteropServices;
using Microsoft.Win32.SafeHandles;

public static class ForgeAiVhdxNative
{
    public const uint ERROR_SUCCESS = 0;
    public const uint ERROR_INSUFFICIENT_BUFFER = 122;
    public const uint ERROR_NOT_ALL_ASSIGNED = 1300;
    public const uint ERROR_DISK_FULL = 112;
    public const uint ERROR_HANDLE_DISK_FULL = 39;
    public const uint ERROR_MORE_DATA = 234;
    public const uint CREATE_VIRTUAL_DISK_FLAG_FULL_PHYSICAL_ALLOCATION = 1;
    public const uint ATTACH_VIRTUAL_DISK_FLAG_NO_DRIVE_LETTER = 2;
    public const uint VIRTUAL_DISK_ACCESS_ATTACH_RW = 0x00020000;
    public const uint VIRTUAL_DISK_ACCESS_DETACH = 0x00040000;
    public const uint VIRTUAL_DISK_ACCESS_GET_INFO = 0x00080000;
    public const uint VIRTUAL_STORAGE_TYPE_DEVICE_VHDX = 3;
    public const uint CREATE_VIRTUAL_DISK_VERSION_2 = 2;
    public const uint GET_VIRTUAL_DISK_INFO_SIZE = 1;
    public const uint GET_VIRTUAL_DISK_INFO_IDENTIFIER = 2;
    public const uint GET_VIRTUAL_DISK_INFO_PROVIDER_SUBTYPE = 7;
    public const uint GET_VIRTUAL_DISK_INFO_IS_LOADED = 13;
    public const uint VHD_PROVIDER_SUBTYPE_FIXED = 2;
    public const uint OPEN_VIRTUAL_DISK_VERSION_1 = 1;
    public const uint FILE_ATTRIBUTE_SPARSE_FILE = 0x00000200;
    public const uint FILE_ATTRIBUTE_COMPRESSED = 0x00000800;
    public const uint FILE_ATTRIBUTE_ENCRYPTED = 0x00004000;
    public const uint FILE_ATTRIBUTE_DIRECTORY = 0x00000010;
    public const uint GENERIC_READ = 0x80000000;
    public const uint GENERIC_WRITE = 0x40000000;
    public const uint FILE_SHARE_READ = 1;
    public const uint FILE_SHARE_WRITE = 2;
    public const uint FILE_SHARE_DELETE = 4;
    public const uint OPEN_EXISTING = 3;
    public const uint CREATE_NEW = 1;
    public const uint FILE_FLAG_BACKUP_SEMANTICS = 0x02000000;
    public const uint FILE_FLAG_WRITE_THROUGH = 0x80000000;
    public const uint TOKEN_QUERY = 0x0008;
    public const uint TOKEN_ADJUST_PRIVILEGES = 0x0020;
    public const uint SE_PRIVILEGE_ENABLED = 0x00000002;
    public const uint FSCTL_QUERY_ALLOCATED_RANGES = 0x000940CF;

    [StructLayout(LayoutKind.Sequential, Pack = 4)]
    public struct VIRTUAL_STORAGE_TYPE { public uint DeviceId; public Guid VendorId; }

    [StructLayout(LayoutKind.Explicit, Size = 128)]
    public struct CREATE_VIRTUAL_DISK_PARAMETERS
    {
        [FieldOffset(0)] public uint Version;
        [FieldOffset(8)] public Guid UniqueId;
        [FieldOffset(24)] public ulong MaximumSize;
        [FieldOffset(32)] public uint BlockSizeInBytes;
        [FieldOffset(36)] public uint SectorSizeInBytes;
        [FieldOffset(40)] public uint PhysicalSectorSizeInBytes;
        [FieldOffset(48)] public IntPtr ParentPath;
        [FieldOffset(56)] public IntPtr SourcePath;
        [FieldOffset(64)] public uint OpenFlags;
        [FieldOffset(68)] public VIRTUAL_STORAGE_TYPE ParentVirtualStorageType;
        [FieldOffset(88)] public VIRTUAL_STORAGE_TYPE SourceVirtualStorageType;
        [FieldOffset(108)] public Guid ResiliencyGuid;
    }

    [StructLayout(LayoutKind.Sequential)]
    public struct OPEN_VIRTUAL_DISK_PARAMETERS { public uint Version; public uint RWDepth; }

    [StructLayout(LayoutKind.Sequential)]
    public struct ATTACH_VIRTUAL_DISK_PARAMETERS { public uint Version; public uint Reserved; }

    [StructLayout(LayoutKind.Explicit, Size = 32)]
    public struct GET_VIRTUAL_DISK_INFO
    {
        [FieldOffset(0)] public uint Version;
        [FieldOffset(8)] public ulong VirtualSize;
        [FieldOffset(16)] public ulong PhysicalSize;
        [FieldOffset(24)] public uint BlockSize;
        [FieldOffset(28)] public uint SectorSize;
        [FieldOffset(8)] public Guid Identifier;
        [FieldOffset(8)] public uint ProviderSubtype;
        [FieldOffset(8)] public int IsLoaded;
    }

    [StructLayout(LayoutKind.Sequential)]
    public struct FILE_STANDARD_INFO
    {
        public long AllocationSize;
        public long EndOfFile;
        public uint NumberOfLinks;
        public byte DeletePending;
        public byte Directory;
    }

    [StructLayout(LayoutKind.Sequential)]
    public struct BY_HANDLE_FILE_INFORMATION
    {
        public uint FileAttributes;
        public System.Runtime.InteropServices.ComTypes.FILETIME CreationTime;
        public System.Runtime.InteropServices.ComTypes.FILETIME LastAccessTime;
        public System.Runtime.InteropServices.ComTypes.FILETIME LastWriteTime;
        public uint VolumeSerialNumber;
        public uint FileSizeHigh;
        public uint FileSizeLow;
        public uint NumberOfLinks;
        public uint FileIndexHigh;
        public uint FileIndexLow;
    }

    [StructLayout(LayoutKind.Sequential)]
    public struct FILE_ALLOCATED_RANGE_BUFFER { public long FileOffset; public long Length; }

    [StructLayout(LayoutKind.Sequential)]
    private struct LUID { public uint LowPart; public int HighPart; }

    [DllImport("virtdisk.dll", CharSet = CharSet.Unicode)]
    public static extern uint CreateVirtualDisk(ref VIRTUAL_STORAGE_TYPE storageType, string path, uint accessMask,
        IntPtr securityDescriptor, uint flags, uint providerFlags, ref CREATE_VIRTUAL_DISK_PARAMETERS parameters,
        IntPtr overlapped, out IntPtr handle);

    [DllImport("virtdisk.dll", CharSet = CharSet.Unicode)]
    public static extern uint OpenVirtualDisk(ref VIRTUAL_STORAGE_TYPE storageType, string path, uint accessMask,
        uint flags, ref OPEN_VIRTUAL_DISK_PARAMETERS parameters, out IntPtr handle);

    [DllImport("virtdisk.dll")]
    public static extern uint GetVirtualDiskInformation(IntPtr handle, ref uint infoSize,
        ref GET_VIRTUAL_DISK_INFO info, IntPtr sizeUsed);

    [DllImport("virtdisk.dll", CharSet = CharSet.Unicode)]
    public static extern uint GetVirtualDiskPhysicalPath(IntPtr handle, ref uint pathSizeInBytes,
        StringBuilder path);

    [DllImport("virtdisk.dll")]
    public static extern uint AttachVirtualDisk(IntPtr handle, IntPtr securityDescriptor, uint flags,
        uint providerFlags, ref ATTACH_VIRTUAL_DISK_PARAMETERS parameters, IntPtr overlapped);

    [DllImport("virtdisk.dll")]
    public static extern uint DetachVirtualDisk(IntPtr handle, uint flags, uint providerFlags);

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    public static extern SafeFileHandle CreateFileW(string name, uint access, uint share, IntPtr security,
        uint creation, uint flags, IntPtr template);

    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern bool GetFileInformationByHandleEx(SafeFileHandle handle, int infoClass,
        out FILE_STANDARD_INFO info, uint size);

    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern bool GetFileInformationByHandle(SafeFileHandle handle,
        out BY_HANDLE_FILE_INFORMATION info);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool SetFileInformationByHandle(SafeFileHandle handle, int infoClass,
        ref byte info, uint size);

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    public static extern uint GetCompressedFileSizeW(string name, out uint highPart);

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    public static extern uint GetFileAttributesW(string name);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool DeviceIoControl(SafeFileHandle handle, uint controlCode,
        ref FILE_ALLOCATED_RANGE_BUFFER input, uint inputBytes, IntPtr output, uint outputBytes,
        out uint bytesReturned, IntPtr overlapped);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool OpenProcessToken(IntPtr process, uint access, out IntPtr token);

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern bool LookupPrivilegeValueW(string systemName, string name, out LUID luid);

    [DllImport("advapi32.dll", SetLastError = true)]
    private static extern bool GetTokenInformation(IntPtr token, int infoClass, IntPtr info,
        uint infoLength, out uint returnLength);

    [DllImport("advapi32.dll", SetLastError = true)]
    private static extern bool AdjustTokenPrivileges(IntPtr token, bool disableAll, IntPtr newState,
        uint bufferLength, IntPtr previousState, IntPtr returnLength);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool CloseHandle(IntPtr handle);

    public static bool CloseVirtualDiskHandle(IntPtr handle) { return CloseHandle(handle); }

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern void SetLastError(uint errorCode);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool WriteFile(SafeFileHandle handle, byte[] buffer, uint bytesToWrite,
        out uint bytesWritten, IntPtr overlapped);

    public static uint GetInfo(IntPtr handle, uint version, out GET_VIRTUAL_DISK_INFO info)
    {
        info = new GET_VIRTUAL_DISK_INFO();
        info.Version = version;
        uint size = (uint)Marshal.SizeOf(typeof(GET_VIRTUAL_DISK_INFO));
        return GetVirtualDiskInformation(handle, ref size, ref info, IntPtr.Zero);
    }

    public static string GetVirtualDiskPhysicalPath(IntPtr handle)
    {
        const int initialCapacityChars = 256;
        const int maxCapacityChars = 32768;
        int capacityChars = initialCapacityChars;
        while (capacityChars <= maxCapacityChars)
        {
            StringBuilder sb = new StringBuilder(capacityChars);
            // The Win32 API takes bytes. Derive that size from the actual UTF-16
            // StringBuilder capacity so the native buffer length cannot diverge.
            uint bufferBytes = checked((uint)(sb.Capacity * sizeof(char)));
            uint status = GetVirtualDiskPhysicalPath(handle, ref bufferBytes, sb);
            if (status == ERROR_SUCCESS) return sb.ToString();
            if (status != ERROR_INSUFFICIENT_BUFFER)
                throw new Win32Exception((int)status, "GetVirtualDiskPhysicalPath failed.");

            // The API may report the required size. Honor it only when it is even
            // and within the hard bound; otherwise grow geometrically, also bounded.
            int nextCapacityChars = capacityChars * 2;
            if ((bufferBytes & 1) == 0 && bufferBytes > (uint)(capacityChars * sizeof(char)))
            {
                ulong requiredChars = ((ulong)bufferBytes + sizeof(char) - 1) / sizeof(char);
                if (requiredChars > (ulong)nextCapacityChars) nextCapacityChars = (int)requiredChars;
            }
            if (nextCapacityChars <= capacityChars || nextCapacityChars > maxCapacityChars)
                throw new Win32Exception((int)ERROR_INSUFFICIENT_BUFFER,
                    "GetVirtualDiskPhysicalPath requires a buffer larger than the bounded maximum.");
            capacityChars = nextCapacityChars;
        }
        throw new Win32Exception((int)ERROR_INSUFFICIENT_BUFFER,
            "GetVirtualDiskPhysicalPath exceeded the bounded buffer capacity.");
    }

    public static string GetFileIdentity(string path)
    {
        using (SafeFileHandle h = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
            IntPtr.Zero, OPEN_EXISTING, FILE_FLAG_BACKUP_SEMANTICS, IntPtr.Zero))
        {
            if (h.IsInvalid) throw new Win32Exception(Marshal.GetLastWin32Error(), "Opening file for identity query failed.");
            BY_HANDLE_FILE_INFORMATION i;
            if (!GetFileInformationByHandle(h, out i)) throw new Win32Exception(Marshal.GetLastWin32Error(), "GetFileInformationByHandle failed.");
            return i.VolumeSerialNumber.ToString("X8") + ":" + i.FileIndexHigh.ToString("X8") + i.FileIndexLow.ToString("X8");
        }
    }

    public static object GetAllocationMeasurements(string path)
    {
        using (SafeFileHandle h = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
            IntPtr.Zero, OPEN_EXISTING, 0, IntPtr.Zero))
        {
            if (h.IsInvalid) throw new Win32Exception(Marshal.GetLastWin32Error(), "Opening VHDX for allocation query failed.");
            FILE_STANDARD_INFO standard;
            if (!GetFileInformationByHandleEx(h, 1, out standard, (uint)Marshal.SizeOf(typeof(FILE_STANDARD_INFO))))
                throw new Win32Exception(Marshal.GetLastWin32Error(), "GetFileInformationByHandleEx(FileStandardInfo) failed.");
            SetLastError(0);
            uint high;
            uint low = GetCompressedFileSizeW(path, out high);
            int compressedError = Marshal.GetLastWin32Error();
            if (low == UInt32.MaxValue && compressedError != 0)
                throw new Win32Exception(compressedError, "GetCompressedFileSizeW failed.");
            uint attrs = GetFileAttributesW(path);
            if (attrs == UInt32.MaxValue) throw new Win32Exception(Marshal.GetLastWin32Error(), "GetFileAttributesW failed.");

            long end = standard.EndOfFile;
            FILE_ALLOCATED_RANGE_BUFFER input = new FILE_ALLOCATED_RANGE_BUFFER();
            input.FileOffset = 0;
            input.Length = end;
            // Query in bounded pages. ERROR_MORE_DATA still returns complete range
            // records in the output buffer; continue strictly at the end of the last
            // record and require gap-free coverage from byte zero through EOF.
            int rangeRecordSize = Marshal.SizeOf(typeof(FILE_ALLOCATED_RANGE_BUFFER));
            int recordsPerPage = 256;
            int rangeBytes = recordsPerPage * rangeRecordSize;
            IntPtr output = Marshal.AllocHGlobal(rangeBytes);
            uint error = 0;
            long covered = 0;
            bool fullCoverage = false;
            int rangeCount = 0;
            try
            {
                long cursor = 0;
                bool queryComplete = false;
                while (cursor < end && !queryComplete)
                {
                    input.FileOffset = cursor;
                    input.Length = end - cursor;
                    uint returned;
                    bool ok = DeviceIoControl(h, FSCTL_QUERY_ALLOCATED_RANGES, ref input,
                        (uint)rangeRecordSize, output, (uint)rangeBytes, out returned, IntPtr.Zero);
                    uint pageError = ok ? ERROR_SUCCESS : (uint)Marshal.GetLastWin32Error();

                    if (!ok && pageError != ERROR_MORE_DATA)
                    {
                        error = pageError;
                        break;
                    }

                    if (returned == 0 || returned % (uint)rangeRecordSize != 0 || returned > (uint)rangeBytes)
                    {
                        // No progress on ERROR_MORE_DATA means pagination cannot prove
                        // coverage; never reinterpret a partial/empty page as success.
                        error = pageError == ERROR_SUCCESS ? ERROR_MORE_DATA : pageError;
                        break;
                    }

                    int pageCount = (int)(returned / (uint)rangeRecordSize);
                    bool malformed = false;
                    for (int n = 0; n < pageCount; n++)
                    {
                        IntPtr p = IntPtr.Add(output, n * rangeRecordSize);
                        FILE_ALLOCATED_RANGE_BUFFER r = (FILE_ALLOCATED_RANGE_BUFFER)Marshal.PtrToStructure(p, typeof(FILE_ALLOCATED_RANGE_BUFFER));
                        long rangeEnd;
                        if (r.FileOffset != cursor || r.Length <= 0 ||
                            r.FileOffset < 0 || r.Length > Int64.MaxValue - r.FileOffset)
                        {
                            malformed = true;
                            break;
                        }
                        rangeEnd = r.FileOffset + r.Length;
                        if (rangeEnd > end)
                        {
                            malformed = true;
                            break;
                        }
                        cursor = rangeEnd;
                        rangeCount++;
                    }

                    if (malformed)
                    {
                        error = ERROR_MORE_DATA;
                        break;
                    }
                    if (cursor >= end)
                    {
                        covered = cursor;
                        fullCoverage = true;
                        queryComplete = true;
                    }
                    else if (ok)
                    {
                        // A successful final page with bytes remaining means an
                        // unallocated gap or truncated result; do not infer coverage.
                        error = ERROR_MORE_DATA;
                        break;
                    }
                    else
                    {
                        // Continue only when ERROR_MORE_DATA supplied forward progress.
                        // A hole before the next allocation is detected by the next
                        // returned range's offset not equaling cursor.
                        error = ERROR_MORE_DATA;
                    }
                }
            }
            finally { Marshal.FreeHGlobal(output); }

            ulong compressed = ((ulong)high << 32) | low;
            return new AllocationMeasurement {
                EndOfFileBytes = end,
                StandardAllocationBytes = standard.AllocationSize,
                CompressedFileSizeBytes = compressed,
                Attributes = attrs,
                AllocatedRangeBytes = covered,
                AllocatedRangeCount = rangeCount,
                AllocatedRangesCoverFile = fullCoverage,
                AllocatedRangesError = error
            };
        }
    }

    public static uint GetPrivilegeState(string name, out bool present, out bool enabled)
    {
        present = false; enabled = false;
        int entrySize = 12;
        IntPtr token;
        if (!OpenProcessToken(System.Diagnostics.Process.GetCurrentProcess().Handle, TOKEN_QUERY | TOKEN_ADJUST_PRIVILEGES, out token))
            return (uint)Marshal.GetLastWin32Error();
        try
        {
            LUID wanted;
            if (!LookupPrivilegeValueW(null, name, out wanted)) return (uint)Marshal.GetLastWin32Error();
            uint needed;
            GetTokenInformation(token, 3, IntPtr.Zero, 0, out needed);
            int err = Marshal.GetLastWin32Error();
            if (needed == 0 || err != 122) return (uint)(err == 0 ? 87 : err);
            IntPtr buffer = Marshal.AllocHGlobal((int)needed);
            try
            {
                if (!GetTokenInformation(token, 3, buffer, needed, out needed)) return (uint)Marshal.GetLastWin32Error();
                uint count = (uint)Marshal.ReadInt32(buffer);
                int baseOffset = 4;
                for (uint i = 0; i < count; i++)
                {
                    int offset = baseOffset + (int)i * entrySize;
                    ulong low = (uint)Marshal.ReadInt32(buffer, offset);
                    long high = Marshal.ReadInt32(buffer, offset + 4);
                    uint attrs = (uint)Marshal.ReadInt32(buffer, offset + 8);
                    if ((uint)low == wanted.LowPart && (int)high == wanted.HighPart)
                    {
                        present = true;
                        enabled = (attrs & SE_PRIVILEGE_ENABLED) != 0;
                        break;
                    }
                }
            }
            finally { Marshal.FreeHGlobal(buffer); }

            if (!present) return ERROR_SUCCESS;
            if (enabled) return ERROR_SUCCESS;

            // Enable only a privilege already present in this process token. This does not
            // change account assignments or system policy.
            int tpSize = 4 + entrySize;
            IntPtr tp = Marshal.AllocHGlobal(tpSize);
            try
            {
                Marshal.WriteInt32(tp, 1);
                Marshal.WriteInt32(tp, 4, unchecked((int)wanted.LowPart));
                Marshal.WriteInt32(tp, 8, wanted.HighPart);
                Marshal.WriteInt32(tp, 12, (int)SE_PRIVILEGE_ENABLED);
                if (!AdjustTokenPrivileges(token, false, tp, 0, IntPtr.Zero, IntPtr.Zero)) return (uint)Marshal.GetLastWin32Error();
                int adjustError = Marshal.GetLastWin32Error();
                if (adjustError == ERROR_NOT_ALL_ASSIGNED) return ERROR_NOT_ALL_ASSIGNED;
            }
            finally { Marshal.FreeHGlobal(tp); }

            // Verify the token again after the process-local adjustment.
            return GetPrivilegeStateReadOnly(token, wanted, out present, out enabled);
        }
        finally { CloseHandle(token); }
    }

    private static uint GetPrivilegeStateReadOnly(IntPtr token, LUID wanted, out bool present, out bool enabled)
    {
        present = false; enabled = false;
        uint needed;
        GetTokenInformation(token, 3, IntPtr.Zero, 0, out needed);
        int err = Marshal.GetLastWin32Error();
        if (needed == 0 || err != 122) return (uint)(err == 0 ? 87 : err);
        IntPtr b = Marshal.AllocHGlobal((int)needed);
        try
        {
            if (!GetTokenInformation(token, 3, b, needed, out needed)) return (uint)Marshal.GetLastWin32Error();
            uint count = (uint)Marshal.ReadInt32(b);
            for (uint i = 0; i < count; i++)
            {
                int o = 4 + (int)i * 12;
                uint lo = (uint)Marshal.ReadInt32(b, o);
                int hi = Marshal.ReadInt32(b, o + 4);
                uint a = (uint)Marshal.ReadInt32(b, o + 8);
                if (lo == wanted.LowPart && hi == wanted.HighPart)
                { present = true; enabled = (a & SE_PRIVILEGE_ENABLED) != 0; break; }
            }
            return ERROR_SUCCESS;
        }
        finally { Marshal.FreeHGlobal(b); }
    }

    public static uint WriteUntilDiskFull(string volumeRoot, ulong maxBytes, int chunkBytes,
        out ulong bytesWrittenTotal, out uint writeError, out string filePath)
    {
        bytesWrittenTotal = 0; writeError = 0;
        filePath = volumeRoot.TrimEnd('\\') + "\\forgeai-vhdx-capacity-probe.bin";
        using (SafeFileHandle h = CreateFileW(filePath, GENERIC_WRITE, 0, IntPtr.Zero,
            CREATE_NEW, FILE_FLAG_WRITE_THROUGH, IntPtr.Zero))
        {
            if (h.IsInvalid) return (uint)Marshal.GetLastWin32Error();
            byte[] block = new byte[chunkBytes];
            for (int i = 0; i < block.Length; i++) block[i] = (byte)(i & 0xff);
            while (bytesWrittenTotal < maxBytes)
            {
                uint ask = (uint)Math.Min((ulong)chunkBytes, maxBytes - bytesWrittenTotal);
                uint wrote;
                if (!WriteFile(h, block, ask, out wrote, IntPtr.Zero))
                {
                    bytesWrittenTotal += wrote;
                    writeError = (uint)Marshal.GetLastWin32Error();
                    return ERROR_SUCCESS;
                }
                if (wrote == 0) { writeError = 29; return ERROR_SUCCESS; }
                bytesWrittenTotal += wrote;
                if (wrote != ask) { writeError = 29; return ERROR_SUCCESS; }
            }
            return ERROR_SUCCESS;
        }
    }

    public static uint DeleteExactFile(string path, string expectedIdentity)
    {
        // Open exclusively with DELETE access, verify the file ID on that same handle,
        // then mark that exact object for deletion to avoid a second path lookup.
        using (SafeFileHandle h = CreateFileW(path, GENERIC_READ | 0x00010000, 0,
            IntPtr.Zero, OPEN_EXISTING, 0, IntPtr.Zero))
        {
            if (h.IsInvalid) return (uint)Marshal.GetLastWin32Error();
            BY_HANDLE_FILE_INFORMATION i;
            if (!GetFileInformationByHandle(h, out i)) return (uint)Marshal.GetLastWin32Error();
            string observed = i.VolumeSerialNumber.ToString("X8") + ":" + i.FileIndexHigh.ToString("X8") + i.FileIndexLow.ToString("X8");
            if (!String.Equals(observed, expectedIdentity, StringComparison.OrdinalIgnoreCase)) return 1306;
            byte delete = 1;
            if (!SetFileInformationByHandle(h, 4, ref delete, 1)) return (uint)Marshal.GetLastWin32Error();
        }
        return ERROR_SUCCESS;
    }
}

public sealed class AllocationMeasurement
{
    public long EndOfFileBytes;
    public long StandardAllocationBytes;
    public ulong CompressedFileSizeBytes;
    public uint Attributes;
    public long AllocatedRangeBytes;
    public int AllocatedRangeCount;
    public bool AllocatedRangesCoverFile;
    public uint AllocatedRangesError;
}
'@

    Add-Type -TypeDefinition $nativeSource -Language CSharp -ErrorAction Stop
    $script:NativeTypeLoaded = $true

    $privPresent = $false
    $privEnabled = $false
    $privError = [ForgeAiVhdxNative]::GetPrivilegeState('SeManageVolumePrivilege', [ref]$privPresent, [ref]$privEnabled)
    if ($privError -ne 0 -or -not $privPresent -or -not $privEnabled) {
        Stop-Experiment "SeManageVolumePrivilege is unavailable or could not be enabled in this process token. present=$privPresent enabled=$privEnabled win32=$privError" ([int]$privError)
    }
    Add-Result -Name 'Administrator and volume privilege' -Status PASS -Details 'Elevated administrator token confirmed; SeManageVolumePrivilege was present in this token and enabled only for this process if necessary. No account assignment or system policy was changed.'

    $storageCommands = @('Get-Disk','Initialize-Disk','New-Partition','Format-Volume','Get-Partition','Get-Volume')
    foreach ($commandName in $storageCommands) {
        if (-not (Get-Command $commandName -ErrorAction SilentlyContinue)) { Stop-Experiment "Required Storage cmdlet is unavailable: $commandName" }
    }
    Add-Result -Name 'Windows Virtual Disk API and Storage cmdlets' -Status PASS -Details "virtdisk.dll present at $virtdiskDll; required Storage cmdlets are available. This confirms library/cmdlet presence, not successful API operation."

    $script:TempDirectory = Join-Path $tempRoot ('ForgeAI-Vhdx-Feasibility-' + [Guid]::NewGuid().ToString('N'))
    $script:VhdPath = Join-Path $script:TempDirectory 'probe-fixed-3gib.vhdx'
    if (Test-Path -LiteralPath $script:TempDirectory) { Stop-Experiment "Generated unique temporary directory already exists: $($script:TempDirectory)" }
    New-Item -ItemType Directory -Path $script:TempDirectory -ErrorAction Stop | Out-Null
    $createdDir = Get-Item -LiteralPath $script:TempDirectory -Force
    if (($createdDir.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0 -or
        ($createdDir.Attributes -band [IO.FileAttributes]::Compressed) -ne 0 -or
        ($createdDir.Attributes -band [IO.FileAttributes]::Encrypted) -ne 0) {
        Stop-Experiment 'Temporary directory is a reparse point, compressed, or EFS-encrypted.'
    }

    $storageType = New-Object ForgeAiVhdxNative+VIRTUAL_STORAGE_TYPE
    $storageType.DeviceId = [ForgeAiVhdxNative]::VIRTUAL_STORAGE_TYPE_DEVICE_VHDX
    $storageType.VendorId = [Guid]'EC984AEC-A0F9-47e9-901F-71415A66345B'
    $createParams = New-Object ForgeAiVhdxNative+CREATE_VIRTUAL_DISK_PARAMETERS
    $createParams.Version = [ForgeAiVhdxNative]::CREATE_VIRTUAL_DISK_VERSION_2
    $createParams.UniqueId = [Guid]::NewGuid()
    $createParams.MaximumSize = $script:CapacityBytes
    $createParams.BlockSizeInBytes = 2MB
    $createParams.SectorSizeInBytes = 512
    $createParams.PhysicalSectorSizeInBytes = 4096
    $createParams.ParentPath = [IntPtr]::Zero
    $createParams.SourcePath = [IntPtr]::Zero
    $createParams.OpenFlags = 0
    $createParams.ResiliencyGuid = [Guid]::Empty

    $createdHandle = [IntPtr]::Zero
    # Version 2 requires VIRTUAL_DISK_ACCESS_NONE at creation. Reopen afterward with the
    # minimum attach/query rights needed by this experiment.
    $createStatus = [ForgeAiVhdxNative]::CreateVirtualDisk([ref]$storageType, $script:VhdPath,
        0,
        [IntPtr]::Zero, [ForgeAiVhdxNative]::CREATE_VIRTUAL_DISK_FLAG_FULL_PHYSICAL_ALLOCATION,
        0, [ref]$createParams, [IntPtr]::Zero, [ref]$createdHandle)
    if ($createStatus -ne 0 -or $createdHandle -eq [IntPtr]::Zero) {
        Stop-Experiment "CreateVirtualDisk failed; win32=$createStatus. Any partial artifact is preserved for recovery." ([int]$createStatus)
    }
    $script:VhdHandle = $createdHandle
    $script:VhdCreated = $true
    $script:AttachState = 'DETACHED'
    $script:FileIdentity = [ForgeAiVhdxNative]::GetFileIdentity($script:VhdPath)
    if (-not [ForgeAiVhdxNative]::CloseVirtualDiskHandle($createdHandle)) {
        Stop-Experiment "Could not close CreateVirtualDisk handle; win32=$([Runtime.InteropServices.Marshal]::GetLastWin32Error())."
    }
    $script:VhdHandle = [IntPtr]::Zero
    $openParams = New-Object ForgeAiVhdxNative+OPEN_VIRTUAL_DISK_PARAMETERS
    $openParams.Version = [ForgeAiVhdxNative]::OPEN_VIRTUAL_DISK_VERSION_1
    $openParams.RWDepth = 0
    $openedHandle = [IntPtr]::Zero
    $openStatus = [ForgeAiVhdxNative]::OpenVirtualDisk([ref]$storageType, $script:VhdPath,
        ([ForgeAiVhdxNative]::VIRTUAL_DISK_ACCESS_ATTACH_RW -bor
            [ForgeAiVhdxNative]::VIRTUAL_DISK_ACCESS_DETACH -bor
            [ForgeAiVhdxNative]::VIRTUAL_DISK_ACCESS_GET_INFO),
        0, [ref]$openParams, [ref]$openedHandle)
    if ($openStatus -ne 0 -or $openedHandle -eq [IntPtr]::Zero) {
        Stop-Experiment "OpenVirtualDisk after creation failed; win32=$openStatus. Artifact is preserved for administrator recovery." ([int]$openStatus)
    }
    $script:VhdHandle = $openedHandle
    Add-Result -Name 'Fixed VHDX creation' -Status PASS -Details "CreateVirtualDisk returned 0; path=$($script:VhdPath); virtual_capacity=$($script:CapacityBytes); flags=FULL_PHYSICAL_ALLOCATION; vhd_identifier=$($createParams.UniqueId)"

    $sizeInfo = New-Object ForgeAiVhdxNative+GET_VIRTUAL_DISK_INFO
    $querySizeStatus = [ForgeAiVhdxNative]::GetInfo($script:VhdHandle, [ForgeAiVhdxNative]::GET_VIRTUAL_DISK_INFO_SIZE, [ref]$sizeInfo)
    if ($querySizeStatus -ne 0) { Stop-Experiment "GetVirtualDiskInformation(SIZE) failed; win32=$querySizeStatus." ([int]$querySizeStatus) }
    if ([uint64]$sizeInfo.VirtualSize -ne $script:CapacityBytes) { Stop-Experiment "Virtual capacity mismatch: expected $script:CapacityBytes, observed $($sizeInfo.VirtualSize)." }
    $subtypeInfo = New-Object ForgeAiVhdxNative+GET_VIRTUAL_DISK_INFO
    $subtypeStatus = [ForgeAiVhdxNative]::GetInfo($script:VhdHandle, [ForgeAiVhdxNative]::GET_VIRTUAL_DISK_INFO_PROVIDER_SUBTYPE, [ref]$subtypeInfo)
    if ($subtypeStatus -ne 0) { Stop-Experiment "GetVirtualDiskInformation(PROVIDER_SUBTYPE) failed; win32=$subtypeStatus." ([int]$subtypeStatus) }
    if ([uint32]$subtypeInfo.ProviderSubtype -ne [ForgeAiVhdxNative]::VHD_PROVIDER_SUBTYPE_FIXED) {
        Stop-Experiment "VHD subtype is not fixed; subtype=$($subtypeInfo.ProviderSubtype)."
    }
    $idInfo = New-Object ForgeAiVhdxNative+GET_VIRTUAL_DISK_INFO
    $idStatus = [ForgeAiVhdxNative]::GetInfo($script:VhdHandle, [ForgeAiVhdxNative]::GET_VIRTUAL_DISK_INFO_IDENTIFIER, [ref]$idInfo)
    if ($idStatus -ne 0 -or $idInfo.Identifier -ne $createParams.UniqueId) {
        Stop-Experiment "GetVirtualDiskInformation(IDENTIFIER) failed or returned a different VHD ID; win32=$idStatus; expected=$($createParams.UniqueId); observed=$($idInfo.Identifier)." ([int]$idStatus)
    }
    Add-Result -Name 'VHDX subtype and capacity' -Status PASS -Details "provider_subtype=$($subtypeInfo.ProviderSubtype) (fixed); virtual_size=$($sizeInfo.VirtualSize); VHD-reported_physical_size=$($sizeInfo.PhysicalSize); block=$($sizeInfo.BlockSize); sector=$($sizeInfo.SectorSize)"

    $measure = [ForgeAiVhdxNative]::GetAllocationMeasurements($script:VhdPath)
    $script:FileAllocatedBytes = [uint64]$measure.StandardAllocationBytes
    $upperBound = [uint64]([Math]::Ceiling([double]$measure.EndOfFileBytes / [double]$allocationUnit) * [double]$allocationUnit)
    $fileSparse = (($measure.Attributes -band [ForgeAiVhdxNative]::FILE_ATTRIBUTE_SPARSE_FILE) -ne 0)
    $fileCompressed = (($measure.Attributes -band [ForgeAiVhdxNative]::FILE_ATTRIBUTE_COMPRESSED) -ne 0)
    $fileEncrypted = (($measure.Attributes -band [ForgeAiVhdxNative]::FILE_ATTRIBUTE_ENCRYPTED) -ne 0)
    $allocationDetails = "EOF=$($measure.EndOfFileBytes); FileStandardInfo.AllocationSize=$($measure.StandardAllocationBytes); GetCompressedFileSize=$($measure.CompressedFileSizeBytes); allocated_ranges=$($measure.AllocatedRangeCount); ranges_bytes=$($measure.AllocatedRangeBytes); ranges_cover_file=$($measure.AllocatedRangesCoverFile); ranges_error=$($measure.AllocatedRangesError); cluster=$allocationUnit; calculated_upper_bound=$upperBound; sparse=$fileSparse; compressed=$fileCompressed; encrypted=$fileEncrypted"
    if ([uint64]$sizeInfo.PhysicalSize -lt $script:CapacityBytes -or [uint64]$sizeInfo.PhysicalSize -gt $upperBound -or
        $fileSparse -or $fileCompressed -or $fileEncrypted -or
        [uint64]$measure.StandardAllocationBytes -lt $script:CapacityBytes -or
        [uint64]$measure.StandardAllocationBytes -ne [uint64]$measure.CompressedFileSizeBytes -or
        [uint64]$measure.StandardAllocationBytes -ne $upperBound) {
        Add-Result -Name 'Independent host-file allocation' -Status FAIL -Details $allocationDetails
        Stop-Experiment 'Backing VHDX allocation was sparse, compressed, encrypted, smaller than capacity, inconsistent across filesystem APIs, or above its calculated upper bound.'
    }
    if (-not $measure.AllocatedRangesCoverFile -or [uint64]$measure.AllocatedRangeBytes -lt [uint64]$measure.EndOfFileBytes) {
        Add-Result -Name 'Allocated-range coverage' -Status INCONCLUSIVE -Details $allocationDetails -Win32Error ([long]$measure.AllocatedRangesError)
        Stop-Experiment 'FSCTL_QUERY_ALLOCATED_RANGES did not prove full backing-file allocation. The disk will not be attached.' ([int]$measure.AllocatedRangesError)
    }
    Add-Result -Name 'Independent host-file allocation' -Status PASS -Details $allocationDetails

    $attachParams = New-Object ForgeAiVhdxNative+ATTACH_VIRTUAL_DISK_PARAMETERS
    $attachParams.Version = 1
    $attachStatus = [ForgeAiVhdxNative]::AttachVirtualDisk($script:VhdHandle, [IntPtr]::Zero,
        [ForgeAiVhdxNative]::ATTACH_VIRTUAL_DISK_FLAG_NO_DRIVE_LETTER, 0, [ref]$attachParams, [IntPtr]::Zero)
    if ($attachStatus -ne 0) { Stop-Experiment "AttachVirtualDisk(NO_DRIVE_LETTER) failed; win32=$attachStatus." ([int]$attachStatus) }
    $script:AttachState = 'ATTACHED'
    $script:PhysicalPath = [ForgeAiVhdxNative]::GetVirtualDiskPhysicalPath($script:VhdHandle)
    if ($script:PhysicalPath -notmatch '^\\\\\.\\PhysicalDrive([0-9]+)$') {
        Stop-Experiment "Unexpected physical disk path returned: $($script:PhysicalPath)"
    }
    $script:DiskNumber = [int]$Matches[1]
    $disk = Get-Disk -Number $script:DiskNumber -ErrorAction Stop
    if ([uint64]$disk.Size -ne $script:CapacityBytes -or $disk.IsBoot -or $disk.IsSystem -or [string]$disk.PartitionStyle -ne 'RAW') {
        Stop-Experiment "Attached disk identity/precondition mismatch: number=$($script:DiskNumber); size=$($disk.Size); style=$($disk.PartitionStyle); boot=$($disk.IsBoot); system=$($disk.IsSystem)."
    }
    $loadedInfo = New-Object ForgeAiVhdxNative+GET_VIRTUAL_DISK_INFO
    $loadedStatus = [ForgeAiVhdxNative]::GetInfo($script:VhdHandle, [ForgeAiVhdxNative]::GET_VIRTUAL_DISK_INFO_IS_LOADED, [ref]$loadedInfo)
    if ($loadedStatus -ne 0 -or $loadedInfo.IsLoaded -ne 1) { Stop-Experiment "Could not verify attached state; win32=$loadedStatus; loaded=$($loadedInfo.IsLoaded)." ([int]$loadedStatus) }
    Add-Result -Name 'Attach without drive letter and initial disk identity' -Status PASS -Details "physical_path=$($script:PhysicalPath); disk_number=$($script:DiskNumber); size=$($disk.Size); style=$($disk.PartitionStyle); boot=$($disk.IsBoot); system=$($disk.IsSystem); loaded=$($loadedInfo.IsLoaded)"

    # Identity is rechecked immediately before each destructive Storage operation.
    $disk = Assert-CurrentDiskIdentity
    if ([string]$disk.PartitionStyle -ne 'RAW') { Stop-Experiment "Disk no longer RAW immediately before initialization; style=$($disk.PartitionStyle)." }
    Initialize-Disk -Number $script:DiskNumber -PartitionStyle GPT -ErrorAction Stop | Out-Null
    $disk = Get-Disk -Number $script:DiskNumber -ErrorAction Stop
    if ([string]$disk.PartitionStyle -ne 'GPT' -or [string]::IsNullOrWhiteSpace([string]$disk.Guid)) {
        Stop-Experiment 'GPT initialization did not produce a verifiable GPT disk identity.'
    }
    $script:DiskGuid = [string]$disk.Guid
    Add-Result -Name 'GPT initialization' -Status PASS -Details "disk=$($script:DiskNumber); GPT_GUID=$($script:DiskGuid)"

    $disk = Assert-CurrentDiskIdentity
    if ([string]$disk.PartitionStyle -ne 'GPT') { Stop-Experiment "Disk is not GPT immediately before partition creation; style=$($disk.PartitionStyle)." }
    $existingParts = @(Get-Partition -DiskNumber $script:DiskNumber -ErrorAction Stop)
    if ($existingParts.Count -ne 0) { Stop-Experiment "Unexpected partition(s) appeared on test disk before partition creation: count=$($existingParts.Count)." }
    $disk = Assert-CurrentDiskIdentity
    if ([string]$disk.PartitionStyle -ne 'GPT') { Stop-Experiment 'Disk identity/style changed immediately before partition creation.' }
    $part = New-Partition -DiskNumber $script:DiskNumber -UseMaximumSize -ErrorAction Stop
    $script:PartitionNumber = [int]$part.PartitionNumber
    $script:PartitionGuid = [string]$part.Guid
    $script:PartitionOffset = [uint64]$part.Offset
    $script:PartitionSize = [uint64]$part.Size
    $allParts = @(Get-Partition -DiskNumber $script:DiskNumber -ErrorAction Stop)
    if ($allParts.Count -ne 1 -or [string]::IsNullOrWhiteSpace($script:PartitionGuid) -or
        $script:PartitionOffset -le 0 -or ($script:PartitionOffset + $script:PartitionSize) -gt $script:CapacityBytes -or
        $part.DriveLetter) {
        Stop-Experiment "New partition identity/bounds/drive-letter verification failed; count=$($allParts.Count); guid=$($script:PartitionGuid); letter=$($part.DriveLetter)."
    }
    $null = Assert-CurrentDiskIdentity -RequirePartition
    Add-Result -Name 'Partition creation and identity' -Status PASS -Details "disk=$($script:DiskNumber); disk_guid=$($script:DiskGuid); partition=$($script:PartitionNumber); partition_guid=$($script:PartitionGuid); offset=$($script:PartitionOffset); size=$($script:PartitionSize); drive_letter=$($part.DriveLetter)"

    # Formatting is destructive. Revalidate VHD-to-physical-path, disk GUID, and partition identity immediately first.
    $null = Assert-CurrentDiskIdentity -RequirePartition
    $partNow = Get-Partition -DiskNumber $script:DiskNumber -PartitionNumber $script:PartitionNumber -ErrorAction Stop
    $null = Assert-CurrentDiskIdentity -RequirePartition
    if ([string]$partNow.Guid -ne [string]$script:PartitionGuid -or $partNow.DriveLetter -or
        [uint64]$partNow.Offset -ne $script:PartitionOffset -or [uint64]$partNow.Size -ne $script:PartitionSize) {
        Stop-Experiment 'Partition identity changed immediately before format; refusing to format.'
    }
    Format-Volume -Partition $partNow -FileSystem NTFS -NewFileSystemLabel 'ForgeAI-VHDX-Probe' -Confirm:$false -ErrorAction Stop | Out-Null
    $volume = Get-Volume -Partition (Get-Partition -DiskNumber $script:DiskNumber -PartitionNumber $script:PartitionNumber -ErrorAction Stop) -ErrorAction Stop
    if ([string]$volume.FileSystem -ne 'NTFS' -or $partNow.DriveLetter) { Stop-Experiment "Format verification failed or a drive letter appeared; filesystem=$($volume.FileSystem); drive_letter=$($partNow.DriveLetter)." }
    $formattedPartition = Get-Partition -DiskNumber $script:DiskNumber -PartitionNumber $script:PartitionNumber -ErrorAction Stop
    if ($formattedPartition.DriveLetter) { Stop-Experiment "A drive letter was assigned during formatting: '$($formattedPartition.DriveLetter)'." }
    $script:VolumePath = [string]$volume.Path
    if ($script:VolumePath -notmatch '^\\\\\?\\Volume\{[0-9A-Fa-f-]+\}\\$') {
        Stop-Experiment "Expected a volume GUID path with no drive letter; observed '$($script:VolumePath)'."
    }
    $null = Assert-CurrentDiskIdentity -RequirePartition
    Add-Result -Name 'NTFS format without drive letter' -Status PASS -Details "filesystem=$($volume.FileSystem); volume_path=$($script:VolumePath); drive_letter=$($volume.DriveLetter); disk_guid=$($script:DiskGuid); partition_guid=$($script:PartitionGuid)"

    # Writing is bounded to virtual capacity plus one 1 MiB detection chunk. The file handle is opened
    # through the verified volume-GUID path; no drive letter or unrelated disk path is used.
    $null = Assert-CurrentDiskIdentity -RequirePartition
    $volumeCheck = Get-Volume -Partition (Get-Partition -DiskNumber $script:DiskNumber -PartitionNumber $script:PartitionNumber -ErrorAction Stop) -ErrorAction Stop
    if ([string]$volumeCheck.Path -ne $script:VolumePath -or $volumeCheck.DriveLetter) { Stop-Experiment 'Volume identity changed immediately before bounded disk-full write test.' }
    $written = [uint64]0
    $writeError = [uint32]0
    $writePath = $null
    $writeStatus = [ForgeAiVhdxNative]::WriteUntilDiskFull($script:VolumePath, ($script:CapacityBytes + 1MB), 1MB,
        [ref]$written, [ref]$writeError, [ref]$writePath)
    if ($writeStatus -ne 0) { Stop-Experiment "Could not create bounded write-test file; win32=$writeStatus." ([int]$writeStatus) }
    $diskFull = ($writeError -eq [ForgeAiVhdxNative]::ERROR_DISK_FULL -or $writeError -eq [ForgeAiVhdxNative]::ERROR_HANDLE_DISK_FULL)
    if (-not $diskFull) {
        Add-Result -Name 'Bounded disk-full write test' -Status FAIL -Details "bytes_written=$written; write_error=$writeError; max_bytes=$($script:CapacityBytes + 1MB); test_file=$writePath" -Win32Error ([long]$writeError)
        Stop-Experiment 'A genuine disk-full error was not observed within the strict write bound.' ([int]$writeError)
    }
    Add-Result -Name 'Bounded disk-full write test' -Status PASS -Details "bytes_written=$written; disk_full_win32=$writeError; max_bytes=$($script:CapacityBytes + 1MB); test_file=$writePath"

    $script:ExitCode = 0
}
catch {
    if (-not $script:Fatal) {
        $nativeError = 0
        if ($_.Exception -is [ComponentModel.Win32Exception]) { $nativeError = $_.Exception.NativeErrorCode }
        Add-Result -Name 'Unhandled experiment error' -Status FAIL -Details $_.Exception.ToString() -Win32Error $nativeError
        $script:Fatal = $true
    }
}
finally {
    # Cleanup is deliberately proof-gated. An unknown attachment state, changed file identity,
    # or failed API query preserves the image and reports its exact path for manual recovery.
    if ($script:VhdCreated -and $script:NativeTypeLoaded -and $script:VhdHandle -ne [IntPtr]::Zero) {
        $canDelete = $false
        try {
            $loaded = New-Object ForgeAiVhdxNative+GET_VIRTUAL_DISK_INFO
            $ls = [ForgeAiVhdxNative]::GetInfo($script:VhdHandle, [ForgeAiVhdxNative]::GET_VIRTUAL_DISK_INFO_IS_LOADED, [ref]$loaded)
            if ($ls -ne 0) { throw "Could not query attached state; win32=$ls." }
            if ($loaded.IsLoaded -eq 1) {
                if ($script:AttachState -ne 'ATTACHED') { throw 'Virtual disk reports loaded but attachment identity was not verified.' }
                $currentPath = [ForgeAiVhdxNative]::GetVirtualDiskPhysicalPath($script:VhdHandle)
                if (-not [string]::Equals($currentPath, $script:PhysicalPath, [StringComparison]::OrdinalIgnoreCase)) {
                    throw 'Physical path changed; refusing detach.'
                }
                if ($null -ne $script:PartitionNumber) { $null = Assert-CurrentDiskIdentity -RequirePartition }
                else { $null = Assert-CurrentDiskIdentity }
                $currentDisk = Get-Disk -Number $script:DiskNumber -ErrorAction Stop
                if ([uint64]$currentDisk.Size -ne $script:CapacityBytes -or $currentDisk.IsBoot -or $currentDisk.IsSystem -or
                    ($null -ne $script:DiskGuid -and [string]$currentDisk.Guid -ne [string]$script:DiskGuid)) {
                    throw 'Disk identity did not match immediately before detach; preserving artifact.'
                }
                $detachStatus = [ForgeAiVhdxNative]::DetachVirtualDisk($script:VhdHandle, 0, 0)
                if ($detachStatus -ne 0) { throw "DetachVirtualDisk failed; win32=$detachStatus." }
                $script:AttachState = 'DETACHED'
                $verifyLoaded = New-Object ForgeAiVhdxNative+GET_VIRTUAL_DISK_INFO
                $verifyStatus = [ForgeAiVhdxNative]::GetInfo($script:VhdHandle, [ForgeAiVhdxNative]::GET_VIRTUAL_DISK_INFO_IS_LOADED, [ref]$verifyLoaded)
                if ($verifyStatus -ne 0 -or $verifyLoaded.IsLoaded -ne 0) { throw "Detach verification failed; win32=$verifyStatus; loaded=$($verifyLoaded.IsLoaded)." }
                $remainingDisk = @(Get-Disk -ErrorAction Stop | Where-Object {
                    [uint64]$_.Size -eq $script:CapacityBytes -and
                    $null -ne $script:DiskGuid -and [string]$_.Guid -eq [string]$script:DiskGuid
                })
                if ($remainingDisk.Count -gt 0) { throw "The VHD's GPT identity still appears attached after detach: disk=$($remainingDisk[0].Number)." }
            }
            elseif ($loaded.IsLoaded -ne 0) { throw "Unknown VHD loaded state: $($loaded.IsLoaded)." }

            if ($script:VhdHandle -ne [IntPtr]::Zero) {
                if (-not [ForgeAiVhdxNative]::CloseVirtualDiskHandle($script:VhdHandle)) {
                    throw "CloseVirtualDiskHandle failed before backing-file deletion; win32=$([Runtime.InteropServices.Marshal]::GetLastWin32Error())."
                }
                $script:VhdHandle = [IntPtr]::Zero
            }

            if (Test-Path -LiteralPath $script:VhdPath) {
                if ([string]::IsNullOrWhiteSpace($script:FileIdentity)) { throw 'No original file identity was captured; refusing deletion.' }
                $identityNow = [ForgeAiVhdxNative]::GetFileIdentity($script:VhdPath)
                if ($identityNow -ne $script:FileIdentity) { throw 'Backing-file identity changed; refusing deletion.' }
                $deleteStatus = [ForgeAiVhdxNative]::DeleteExactFile($script:VhdPath, $script:FileIdentity)
                if ($deleteStatus -ne 0) { throw "Exact backing-file deletion failed; win32=$deleteStatus." }
                if (Test-Path -LiteralPath $script:VhdPath) { throw 'Backing file still exists after DeleteFileW succeeded.' }
            }
            $canDelete = $true
            Add-Result -Name 'Detach and exact image deletion' -Status PASS -Details 'VHD is verified not loaded; attached disk is absent; original file identity matched; DeleteFileW succeeded; backing path is absent.'
        }
        catch {
            $script:CleanupSafe = $false
            $script:AttachState = 'DETACH_OR_STATE_UNCERTAIN'
            Add-Result -Name 'Cleanup verification' -Status FAIL -Details ("Artifact preserved at '{0}'. Recovery requires administrator verification of attachment state, disk identity, and then an exact detach/delete. Cause: {1}" -f $script:VhdPath, $_.Exception.ToString())
        }

        if ($script:VhdHandle -ne [IntPtr]::Zero -and $canDelete) {
            [void][ForgeAiVhdxNative]::CloseVirtualDiskHandle($script:VhdHandle)
            $script:VhdHandle = [IntPtr]::Zero
        }
        if ($canDelete -and $null -ne $script:TempDirectory -and (Test-Path -LiteralPath $script:TempDirectory)) {
            try {
                $remaining = @(Get-ChildItem -LiteralPath $script:TempDirectory -Force -ErrorAction Stop)
                if ($remaining.Count -eq 0) {
                    Remove-Item -LiteralPath $script:TempDirectory -ErrorAction Stop
                    if (Test-Path -LiteralPath $script:TempDirectory) { throw 'Temporary directory still exists after removal.' }
                    Add-Result -Name 'Temporary directory cleanup' -Status PASS -Details 'Unique temporary directory was empty and removed.'
                }
                else {
                    Add-Result -Name 'Temporary directory cleanup' -Status FAIL -Details "Directory preserved because it contains unexpected artifacts: $($script:TempDirectory)"
                }
            }
            catch { Add-Result -Name 'Temporary directory cleanup' -Status FAIL -Details $_.Exception.ToString() }
        }
    }
    elseif ($null -ne $script:TempDirectory -and (Test-Path -LiteralPath $script:TempDirectory)) {
        # No VHD handle was returned. Never delete a possibly partial VHDX without an API query.
        try {
            $children = @(Get-ChildItem -LiteralPath $script:TempDirectory -Force -ErrorAction Stop)
            if ($children.Count -eq 0) {
                Remove-Item -LiteralPath $script:TempDirectory -ErrorAction Stop
                if (Test-Path -LiteralPath $script:TempDirectory) { throw 'Empty temporary directory still exists after removal.' }
                Add-Result -Name 'Empty temporary directory cleanup' -Status PASS -Details 'No VHDX artifact existed; empty directory removed.'
            }
            else {
                Add-Result -Name 'Cleanup verification' -Status INCONCLUSIVE -Details "A partial/unverified artifact is preserved at '$($script:TempDirectory)'. Do not delete until an administrator verifies no attachment or use."
            }
        }
        catch { Add-Result -Name 'Cleanup verification' -Status FAIL -Details ("Could not verify or remove the empty temporary directory; preserve '$($script:TempDirectory)'. Cause: {0}" -f $_.Exception.ToString()) }
    }
    elseif ($null -ne $script:TempDirectory) {
        Add-Result -Name 'Cleanup verification' -Status PASS -Details 'No temporary directory or VHDX artifact remains.'
    }
    else {
        Add-Result -Name 'Cleanup verification' -Status SKIPPED -Details 'Preflight stopped before temporary resources were created.'
    }
}

$allPassed = ($script:Results.Count -gt 0)
foreach ($r in $script:Results) { if ($r.status -ne 'PASS' -and $r.status -ne 'SKIPPED') { $allPassed = $false } }
$report = [ordered]@{
    experiment = 'ForgeAI isolated fixed VHDX feasibility'
    overall = if ($allPassed -and -not $script:Fatal) { 'PASS' } elseif ($script:Results.status -contains 'INCONCLUSIVE') { 'INCONCLUSIVE' } else { 'FAIL' }
    environment = [ordered]@{ powershell = $PSVersionTable.PSVersion.ToString(); temp_directory = $script:TempDirectory; vhd_path = $script:VhdPath; capacity_bytes = $script:CapacityBytes }
    checks = @($script:Results)
    artifact_recovery_path = if ($script:VhdPath -and (Test-Path -LiteralPath $script:VhdPath)) { $script:VhdPath } elseif ($script:TempDirectory -and (Test-Path -LiteralPath $script:TempDirectory)) { $script:TempDirectory } else { $null }
}
$report | ConvertTo-Json -Depth 8
if (-not $allPassed -or $script:Fatal) { exit 1 }
exit 0
