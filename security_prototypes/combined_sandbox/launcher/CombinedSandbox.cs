// Standalone combined AppContainer + Job Object feasibility probe.
// Benign test process only; this launcher is not part of ForgeAI production runners.
using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Security;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using Microsoft.Win32.SafeHandles;
using Microsoft.Win32;

internal static class CombinedSandbox
{
    const uint CREATE_SUSPENDED = 0x00000004, EXTENDED_STARTUPINFO_PRESENT = 0x00080000;
    const uint CREATE_UNICODE_ENVIRONMENT = 0x00000400, STARTF_USESTDHANDLES = 0x00000100;
    const uint HANDLE_FLAG_INHERIT = 1, JOB_OBJECT_LIMIT_ACTIVE_PROCESS = 8;
    const uint JOB_OBJECT_LIMIT_JOB_MEMORY = 0x200, JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000;
    const uint JOB_OBJECT_CPU_RATE_CONTROL_ENABLE = 1, JOB_OBJECT_CPU_RATE_CONTROL_HARD_CAP = 4;
    const int PROC_THREAD_ATTRIBUTE_HANDLE_LIST = 0x00020002;
    const int PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES = 0x00020009;
    const int TOKEN_QUERY = 8, TokenIsAppContainer = 29, TokenCapabilities = 30, TokenAppContainerSid = 31;
    const int JobObjectBasicAccountingInformation = 1, JobObjectExtendedLimitInformation = 9, JobObjectCpuRateControlInformation = 15;
    const uint GENERIC_READ = 0x80000000, GENERIC_EXECUTE = 0x20000000;
    const int SE_FILE_OBJECT = 1, DACL_SECURITY_INFORMATION = 4, GRANT_ACCESS = 1, TRUSTEE_IS_SID = 0;
    const uint SUB_CONTAINERS_AND_OBJECTS_INHERIT = 3, WAIT_OBJECT_0 = 0, WAIT_TIMEOUT = 258, WAIT_FAILED = 0xffffffff;
    const uint INFINITE = 0xffffffff, ERROR_INSUFFICIENT_BUFFER = 122, ERROR_INVALID_PARAMETER = 87;
    const int ERROR_NOT_ENOUGH_QUOTA = 1816, DEFAULT_TIMEOUT_MS = 8000;

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    struct STARTUPINFO
    {
        public int cb; public string lpReserved, lpDesktop, lpTitle;
        public uint dwX, dwY, dwXSize, dwYSize, dwXCountChars, dwYCountChars, dwFillAttribute, dwFlags;
        public ushort wShowWindow, cbReserved2; public IntPtr lpReserved2, hStdInput, hStdOutput, hStdError;
    }
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    struct STARTUPINFOEX { public STARTUPINFO StartupInfo; public IntPtr lpAttributeList; }
    [StructLayout(LayoutKind.Sequential)] struct PROCESS_INFORMATION { public IntPtr hProcess, hThread; public uint dwProcessId, dwThreadId; }
    [StructLayout(LayoutKind.Sequential)] struct SECURITY_ATTRIBUTES { public int nLength; public IntPtr lpSecurityDescriptor; public bool bInheritHandle; }
    [StructLayout(LayoutKind.Sequential)] struct SECURITY_CAPABILITIES { public IntPtr AppContainerSid, Capabilities; public uint CapabilityCount, Reserved; }
    [StructLayout(LayoutKind.Sequential)] struct SID_AND_ATTRIBUTES { public IntPtr Sid; public uint Attributes; }
    [StructLayout(LayoutKind.Sequential)] struct TRUSTEE
    {
        public IntPtr pMultipleTrustee; public int MultipleTrusteeOperation, TrusteeForm, TrusteeType; public IntPtr ptstrName;
    }
    [StructLayout(LayoutKind.Sequential)] struct EXPLICIT_ACCESS { public uint grfAccessPermissions; public int grfAccessMode; public uint grfInheritance; public TRUSTEE Trustee; }
    [StructLayout(LayoutKind.Sequential)] struct JOB_BASIC_LIMIT_INFORMATION
    {
        public long PerProcessUserTimeLimit, PerJobUserTimeLimit; public uint LimitFlags;
        public UIntPtr MinimumWorkingSetSize, MaximumWorkingSetSize; public uint ActiveProcessLimit;
        public UIntPtr Affinity; public uint PriorityClass, SchedulingClass;
    }
    [StructLayout(LayoutKind.Sequential)] struct IO_COUNTERS
    { public ulong ReadOperationCount, WriteOperationCount, OtherOperationCount, ReadTransferCount, WriteTransferCount, OtherTransferCount; }
    [StructLayout(LayoutKind.Sequential)] struct JOB_EXTENDED_LIMIT_INFORMATION
    {
        public JOB_BASIC_LIMIT_INFORMATION BasicLimitInformation; public IO_COUNTERS IoInfo;
        public UIntPtr ProcessMemoryLimit, JobMemoryLimit, PeakProcessMemoryUsed, PeakJobMemoryUsed;
    }
    [StructLayout(LayoutKind.Sequential)] struct JOB_BASIC_ACCOUNTING_INFORMATION
    { public long TotalUserTime, TotalKernelTime, ThisPeriodTotalUserTime, ThisPeriodTotalKernelTime; public uint TotalPageFaultCount, TotalProcesses, ActiveProcesses, TotalTerminatedProcesses; }
    [StructLayout(LayoutKind.Sequential)] struct CPU_RATE_INFORMATION { public uint ControlFlags, CpuRate; }
    [StructLayout(LayoutKind.Sequential)] struct FILETIME { public uint Low, High; }
    [StructLayout(LayoutKind.Sequential)] struct BY_HANDLE_FILE_INFORMATION
    {
        public uint FileAttributes; public FILETIME CreationTime, LastAccessTime, LastWriteTime;
        public uint VolumeSerialNumber, FileSizeHigh, FileSizeLow, NumberOfLinks, FileIndexHigh, FileIndexLow;
    }
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)] struct RTL_OSVERSIONINFOEX
    {
        public uint Size, MajorVersion, MinorVersion, BuildNumber, PlatformId;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 128)] public string ServicePack;
        public ushort ServicePackMajor, ServicePackMinor, SuiteMask; public byte ProductType, Reserved;
    }
    [StructLayout(LayoutKind.Explicit, Size = 4)] struct SYSTEM_INFO_UNION
    { [FieldOffset(0)] public uint OemId; [FieldOffset(0)] public ushort ProcessorArchitecture; [FieldOffset(2)] public ushort Reserved; }
    [StructLayout(LayoutKind.Sequential)] struct SYSTEM_INFO
    {
        public SYSTEM_INFO_UNION Processor; public uint PageSize; public IntPtr MinimumApplicationAddress, MaximumApplicationAddress;
        public UIntPtr ActiveProcessorMask; public uint NumberOfProcessors, ProcessorType, AllocationGranularity; public ushort ProcessorLevel, ProcessorRevision;
    }

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true, EntryPoint = "CreateJobObjectW")]
    static extern IntPtr CreateJobObject(IntPtr attributes, string name);
    [DllImport("kernel32.dll", SetLastError = true)] static extern bool SetInformationJobObject(IntPtr job, int infoClass, IntPtr info, uint length);
    [DllImport("kernel32.dll", SetLastError = true)] static extern bool QueryInformationJobObject(IntPtr job, int infoClass, IntPtr info, uint length, out uint returned);
    [DllImport("kernel32.dll", SetLastError = true)] static extern bool AssignProcessToJobObject(IntPtr job, IntPtr process);
    [DllImport("kernel32.dll", SetLastError = true)] static extern bool IsProcessInJob(IntPtr process, IntPtr job, out bool result);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true, EntryPoint = "CreateProcessW")]
    static extern bool CreateProcess(string app, StringBuilder command, IntPtr procAttr, IntPtr threadAttr, bool inherit,
        uint flags, IntPtr environment, string cwd, ref STARTUPINFOEX startup, out PROCESS_INFORMATION info);
    [DllImport("kernel32.dll", SetLastError = true)] static extern uint ResumeThread(IntPtr thread);
    [DllImport("kernel32.dll", SetLastError = true)] static extern bool TerminateJobObject(IntPtr job, uint exitCode);
    [DllImport("kernel32.dll", SetLastError = true)] static extern bool TerminateProcess(IntPtr process, uint exitCode);
    [DllImport("kernel32.dll", SetLastError = true)] static extern uint WaitForSingleObject(IntPtr handle, uint ms);
    [DllImport("kernel32.dll", SetLastError = true)] static extern bool GetExitCodeProcess(IntPtr process, out uint code);
    [DllImport("kernel32.dll", SetLastError = true)] static extern bool GetProcessTimes(IntPtr process, out FILETIME creation, out FILETIME exit, out FILETIME kernel, out FILETIME user);
    [DllImport("kernel32.dll", SetLastError = true)] static extern IntPtr OpenProcess(uint access, bool inherit, uint pid);
    [DllImport("kernel32.dll", SetLastError = true)] static extern bool CloseHandle(IntPtr handle);
    [DllImport("kernel32.dll", SetLastError = true)] static extern bool CreatePipe(out IntPtr read, out IntPtr write, ref SECURITY_ATTRIBUTES attributes, uint size);
    [DllImport("kernel32.dll", SetLastError = true)] static extern bool SetHandleInformation(IntPtr handle, uint mask, uint flags);
    [DllImport("kernel32.dll", SetLastError = true)] static extern bool GetHandleInformation(IntPtr handle, out uint flags);
    [DllImport("kernel32.dll", SetLastError = true)] static extern bool GetFileInformationByHandle(IntPtr handle, out BY_HANDLE_FILE_INFORMATION info);
    [DllImport("kernel32.dll", SetLastError = true, EntryPoint = "CreateEventW")] static extern IntPtr CreateEvent(IntPtr attrs, bool manual, bool initial, string name);
    [DllImport("kernel32.dll", SetLastError = true)] static extern bool VirtualFree(IntPtr address, UIntPtr size, uint type);
    [DllImport("kernel32.dll", SetLastError = true)] static extern IntPtr VirtualAlloc(IntPtr address, UIntPtr size, uint type, uint protect);
    [DllImport("kernel32.dll")] static extern void GetNativeSystemInfo(out SYSTEM_INFO info);
    [DllImport("ntdll.dll", CharSet = CharSet.Unicode)] static extern int RtlGetVersion(ref RTL_OSVERSIONINFOEX info);
    [DllImport("userenv.dll", CharSet = CharSet.Unicode, PreserveSig = true)] static extern int CreateAppContainerProfile(string name, string display, string description, IntPtr caps, uint count, out IntPtr sid);
    [DllImport("userenv.dll", CharSet = CharSet.Unicode, PreserveSig = true)] static extern int DeleteAppContainerProfile(string name);
    [DllImport("userenv.dll", CharSet = CharSet.Unicode, PreserveSig = true)] static extern int GetAppContainerFolderPath(string sid, out IntPtr path);
    [DllImport("ole32.dll")] static extern void CoTaskMemFree(IntPtr memory);
    [DllImport("advapi32.dll", SetLastError = true)] static extern bool OpenProcessToken(IntPtr process, int access, out IntPtr token);
    [DllImport("advapi32.dll", SetLastError = true)] static extern bool GetTokenInformation(IntPtr token, int infoClass, IntPtr buffer, int size, out int returned);
    [DllImport("advapi32.dll", SetLastError = true)] static extern bool IsValidSid(IntPtr sid);
    [DllImport("advapi32.dll", SetLastError = true)] static extern bool EqualSid(IntPtr sid1, IntPtr sid2);
    [DllImport("advapi32.dll", CharSet = CharSet.Unicode, SetLastError = true, EntryPoint = "ConvertSidToStringSidW")] static extern bool ConvertSidToStringSid(IntPtr sid, out IntPtr text);
    [DllImport("advapi32.dll", CharSet = CharSet.Unicode, SetLastError = true, EntryPoint = "GetNamedSecurityInfoW")]
    static extern uint GetNamedSecurityInfo(string path, int type, uint info, out IntPtr owner, out IntPtr group, out IntPtr dacl, out IntPtr sacl, out IntPtr descriptor);
    [DllImport("advapi32.dll", SetLastError = true, EntryPoint = "SetEntriesInAclW")] static extern uint SetEntriesInAcl(uint count, ref EXPLICIT_ACCESS access, IntPtr oldAcl, out IntPtr newAcl);
    [DllImport("advapi32.dll", CharSet = CharSet.Unicode, SetLastError = true, EntryPoint = "SetNamedSecurityInfoW")]
    static extern uint SetNamedSecurityInfo(string path, int type, uint info, IntPtr owner, IntPtr group, IntPtr dacl, IntPtr sacl);
    [DllImport("kernel32.dll", SetLastError = true, EntryPoint = "LocalFree")] static extern IntPtr LocalFree(IntPtr memory);
    [DllImport("kernel32.dll", SetLastError = true)] static extern bool InitializeProcThreadAttributeList(IntPtr list, int count, int flags, ref IntPtr size);
    [DllImport("kernel32.dll", SetLastError = true)] static extern bool UpdateProcThreadAttribute(IntPtr list, uint flags, IntPtr attribute, IntPtr value, IntPtr size, IntPtr previous, IntPtr returnSize);
    [DllImport("kernel32.dll", SetLastError = true)] static extern void DeleteProcThreadAttributeList(IntPtr list);

    static string exePath, testRoot, allowedDir, allowedFile, deniedFile, profileName;
    static IntPtr appSid = IntPtr.Zero;
    static int passed, failed, resumeCalls;
    static bool lastHandleListExplicit;
    static bool profileCreated;
    static readonly List<string> cleanupWarnings = new List<string>();
    static Exception Win32(string op) { int e = Marshal.GetLastWin32Error(); return new Win32Exception(e, op + " failed (Win32 " + e + ")"); }
    static string Quote(string s)
    {
        StringBuilder b = new StringBuilder("\""); int slashes = 0;
        foreach (char c in s) { if (c == '\\') { slashes++; continue; } if (c == '"') { b.Append('\\', slashes * 2 + 1).Append('"'); slashes = 0; continue; } b.Append('\\', slashes).Append(c); slashes = 0; }
        return b.Append('\\', slashes * 2).Append('"').ToString();
    }
    static string Cmd(string args) { return Quote(exePath) + " " + args; }
    static string SidText(IntPtr sid) { IntPtr p; if (!ConvertSidToStringSid(sid, out p)) throw Win32("ConvertSidToStringSid"); try { return Marshal.PtrToStringUni(p); } finally { LocalFree(p); } }

    sealed class Job : IDisposable
    {
        public IntPtr Handle; public uint ActiveLimit; public ulong MemoryLimit; public uint CpuRate;
        public Job(uint active, ulong memory, uint cpu)
        {
            Handle = CreateJobObject(IntPtr.Zero, null); if (Handle == IntPtr.Zero) throw Win32("CreateJobObjectW");
            ActiveLimit = active; MemoryLimit = memory; CpuRate = cpu;
            try { Configure(); } catch { CloseHandle(Handle); Handle = IntPtr.Zero; throw; }
        }
        void Configure()
        {
            JOB_EXTENDED_LIMIT_INFORMATION x = new JOB_EXTENDED_LIMIT_INFORMATION();
            x.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE | JOB_OBJECT_LIMIT_ACTIVE_PROCESS | JOB_OBJECT_LIMIT_JOB_MEMORY;
            x.BasicLimitInformation.ActiveProcessLimit = ActiveLimit; x.JobMemoryLimit = new UIntPtr(MemoryLimit);
            SetStruct(Handle, JobObjectExtendedLimitInformation, x, "SetInformationJobObject(ExtendedLimitInformation)");
            CPU_RATE_INFORMATION c = new CPU_RATE_INFORMATION { ControlFlags = JOB_OBJECT_CPU_RATE_CONTROL_ENABLE | JOB_OBJECT_CPU_RATE_CONTROL_HARD_CAP, CpuRate = CpuRate };
            SetStruct(Handle, JobObjectCpuRateControlInformation, c, "SetInformationJobObject(CpuRateControlInformation)");
        }
        public void Verify()
        {
            JOB_EXTENDED_LIMIT_INFORMATION x = QueryStruct<JOB_EXTENDED_LIMIT_INFORMATION>(Handle, JobObjectExtendedLimitInformation, "QueryInformationJobObject(ExtendedLimitInformation)");
            CPU_RATE_INFORMATION c = QueryStruct<CPU_RATE_INFORMATION>(Handle, JobObjectCpuRateControlInformation, "QueryInformationJobObject(CpuRateControlInformation)");
            uint expected = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE | JOB_OBJECT_LIMIT_ACTIVE_PROCESS | JOB_OBJECT_LIMIT_JOB_MEMORY;
            if ((x.BasicLimitInformation.LimitFlags & expected) != expected || x.BasicLimitInformation.ActiveProcessLimit != ActiveLimit || x.JobMemoryLimit.ToUInt64() != MemoryLimit ||
                c.ControlFlags != (JOB_OBJECT_CPU_RATE_CONTROL_ENABLE | JOB_OBJECT_CPU_RATE_CONTROL_HARD_CAP) || c.CpuRate != CpuRate)
                throw new InvalidOperationException("Queried Job Object limits differ from configured policy");
            Console.WriteLine("JOB_LIMITS_VERIFIED=1;KILL_ON_JOB_CLOSE=1;ACTIVE_PROCESS_LIMIT=" + ActiveLimit + ";JOB_MEMORY_BYTES=" + MemoryLimit + ";CPU_RATE=" + CpuRate + "/10000");
        }
        public uint ActiveCount() { return QueryStruct<JOB_BASIC_ACCOUNTING_INFORMATION>(Handle, JobObjectBasicAccountingInformation, "QueryInformationJobObject(BasicAccountingInformation)").ActiveProcesses; }
        public bool WaitEmpty(int ms)
        {
            Stopwatch sw = Stopwatch.StartNew(); while (sw.ElapsedMilliseconds < ms) { if (ActiveCount() == 0) return true; Thread.Sleep(25); } return ActiveCount() == 0;
        }
        public bool Terminate(uint code) { if (!TerminateJobObject(Handle, code)) throw Win32("TerminateJobObject"); return true; }
        public void Dispose()
        {
            if (Handle == IntPtr.Zero) return;
            try
            {
                if (ActiveCount() != 0)
                {
                    try { Terminate(125); } catch (Exception e) { cleanupWarnings.Add("JOB_TERMINATE=" + e.Message); }
                    if (!WaitEmpty(5000)) cleanupWarnings.Add("JOB_NOT_EMPTY_BEFORE_CLOSE=1;KILL_ON_JOB_CLOSE will be the final cleanup action");
                }
            }
            catch (Exception e) { cleanupWarnings.Add("JOB_ACCOUNTING=" + e.Message); try { Terminate(125); } catch { } }
            if (!CloseHandle(Handle)) cleanupWarnings.Add("JOB_CLOSE_WIN32=" + Marshal.GetLastWin32Error());
            Handle = IntPtr.Zero;
        }
    }
    static void SetStruct<T>(IntPtr h, int cls, T value, string name) where T : struct
    { int size = Marshal.SizeOf(typeof(T)); IntPtr p = Marshal.AllocHGlobal(size); try { Marshal.StructureToPtr(value, p, false); if (!SetInformationJobObject(h, cls, p, (uint)size)) throw Win32(name); } finally { Marshal.FreeHGlobal(p); } }
    static T QueryStruct<T>(IntPtr h, int cls, string name) where T : struct
    { int size = Marshal.SizeOf(typeof(T)); IntPtr p = Marshal.AllocHGlobal(size); try { uint got; if (!QueryInformationJobObject(h, cls, p, (uint)size, out got)) throw Win32(name); return (T)Marshal.PtrToStructure(p, typeof(T)); } finally { Marshal.FreeHGlobal(p); } }

    sealed class AclSnapshot : IDisposable
    {
        readonly string path; readonly IntPtr descriptor, originalDacl; bool applied, restored;
        public AclSnapshot(string p)
        {
            path = p; IntPtr owner, group, sacl; uint e = GetNamedSecurityInfo(path, SE_FILE_OBJECT, DACL_SECURITY_INFORMATION, out owner, out group, out originalDacl, out sacl, out descriptor);
            if (e != 0) throw new Win32Exception((int)e, "GetNamedSecurityInfo(" + path + ") failed (Win32 " + e + ")");
        }
        public void Grant(IntPtr sid, bool isDirectory)
        {
            EXPLICIT_ACCESS a = new EXPLICIT_ACCESS { grfAccessPermissions = GENERIC_READ | GENERIC_EXECUTE, grfAccessMode = GRANT_ACCESS, grfInheritance = isDirectory ? SUB_CONTAINERS_AND_OBJECTS_INHERIT : 0 };
            a.Trustee.TrusteeForm = TRUSTEE_IS_SID; a.Trustee.ptstrName = sid; IntPtr dacl; uint e = SetEntriesInAcl(1, ref a, originalDacl, out dacl);
            if (e != 0) throw new Win32Exception((int)e, "SetEntriesInAcl failed (Win32 " + e + ")");
            try { e = SetNamedSecurityInfo(path, SE_FILE_OBJECT, DACL_SECURITY_INFORMATION, IntPtr.Zero, IntPtr.Zero, dacl, IntPtr.Zero); if (e != 0) throw new Win32Exception((int)e, "SetNamedSecurityInfo grant failed (Win32 " + e + ")"); applied = true; }
            finally { LocalFree(dacl); }
        }
        public void Restore()
        {
            if (restored) return; if (applied) { uint e = SetNamedSecurityInfo(path, SE_FILE_OBJECT, DACL_SECURITY_INFORMATION, IntPtr.Zero, IntPtr.Zero, originalDacl, IntPtr.Zero); if (e != 0) throw new Win32Exception((int)e, "DACL restore failed for " + path + " (Win32 " + e + ")"); }
            restored = true;
        }
        public void Dispose() { try { Restore(); } finally { if (descriptor != IntPtr.Zero) LocalFree(descriptor); } }
    }

    sealed class PipeSet : IDisposable
    {
        public IntPtr ChildIn, ParentIn, ParentOut, ChildOut, ParentErr, ChildErr;
        public FileStream Input, OutputRaw, ErrorRaw; public StreamWriter Writer; public StreamReader Reader, ErrorReader;
        public PipeSet()
        {
            try
            {
                SECURITY_ATTRIBUTES sa = new SECURITY_ATTRIBUTES { nLength = Marshal.SizeOf(typeof(SECURITY_ATTRIBUTES)), bInheritHandle = true };
                if (!CreatePipe(out ChildIn, out ParentIn, ref sa, 0)) throw Win32("CreatePipe(stdin)");
                if (!CreatePipe(out ParentOut, out ChildOut, ref sa, 0)) throw Win32("CreatePipe(stdout)");
                if (!CreatePipe(out ParentErr, out ChildErr, ref sa, 0)) throw Win32("CreatePipe(stderr)");
                if (!SetHandleInformation(ParentIn, HANDLE_FLAG_INHERIT, 0) || !SetHandleInformation(ParentOut, HANDLE_FLAG_INHERIT, 0) || !SetHandleInformation(ParentErr, HANDLE_FLAG_INHERIT, 0)) throw Win32("SetHandleInformation(parent pipe ends)");
                Input = new FileStream(new SafeFileHandle(ParentIn, false), FileAccess.Write); Writer = new StreamWriter(Input, new UTF8Encoding(false)) { AutoFlush = true };
                OutputRaw = new FileStream(new SafeFileHandle(ParentOut, false), FileAccess.Read); Reader = new StreamReader(OutputRaw, Encoding.UTF8);
                ErrorRaw = new FileStream(new SafeFileHandle(ParentErr, false), FileAccess.Read); ErrorReader = new StreamReader(ErrorRaw, Encoding.UTF8);
            }
            catch { Dispose(); throw; }
        }
        public IntPtr[] ChildHandles { get { return new IntPtr[] { ChildIn, ChildOut, ChildErr }; } }
        public void CloseChildEnds() { foreach (IntPtr h in ChildHandles) if (h != IntPtr.Zero) { CloseHandle(h); if (h == ChildIn) ChildIn = IntPtr.Zero; if (h == ChildOut) ChildOut = IntPtr.Zero; if (h == ChildErr) ChildErr = IntPtr.Zero; } }
        public void Dispose()
        {
            try { if (Writer != null) Writer.Dispose(); } catch { }
            try { if (Reader != null) Reader.Dispose(); } catch { }
            try { if (ErrorReader != null) ErrorReader.Dispose(); } catch { }
            CloseChildEnds(); if (ParentIn != IntPtr.Zero) CloseHandle(ParentIn); if (ParentOut != IntPtr.Zero) CloseHandle(ParentOut); if (ParentErr != IntPtr.Zero) CloseHandle(ParentErr);
        }
    }
    sealed class Child : IDisposable
    {
        public PROCESS_INFORMATION Info; public Job Job; public PipeSet Pipes; public bool Resumed;
        public Child(PROCESS_INFORMATION pi, Job job, PipeSet pipes) { Info = pi; Job = job; Pipes = pipes; }
        public void Resume() { resumeCalls++; uint prev = ResumeThread(Info.hThread); if (prev == 0xffffffff) throw Win32("ResumeThread"); Resumed = true; Pipes.CloseChildEnds(); }
        public bool Wait(int ms) { return WaitForSingleObject(Info.hProcess, (uint)ms) == WAIT_OBJECT_0; }
        public void StopJob() { if (Job != null) Job.Terminate(124); else if (!TerminateProcess(Info.hProcess, 124)) throw Win32("TerminateProcess(unassigned suspended process)"); }
        public void Dispose()
        {
            if (Info.hProcess != IntPtr.Zero && WaitForSingleObject(Info.hProcess, 0) == WAIT_TIMEOUT)
            {
                try { if (Job != null && Resumed) Job.Terminate(125); else TerminateProcess(Info.hProcess, 125); } catch { }
                WaitForSingleObject(Info.hProcess, INFINITE); if (Job != null) Job.WaitEmpty(5000);
            }
            if (Pipes != null) Pipes.Dispose(); if (Info.hThread != IntPtr.Zero) CloseHandle(Info.hThread); if (Info.hProcess != IntPtr.Zero) CloseHandle(Info.hProcess);
        }
    }

    static string AppFolder()
    {
        IntPtr p; int hr = GetAppContainerFolderPath(SidText(appSid), out p); if (hr != 0) throw new COMException("GetAppContainerFolderPath failed (HRESULT 0x" + unchecked((uint)hr).ToString("X8") + ")", hr);
        try { return Marshal.PtrToStringUni(p); } finally { CoTaskMemFree(p); }
    }
    static IntPtr EnvironmentBlock()
    {
        string root = Environment.GetEnvironmentVariable("SystemRoot"); if (String.IsNullOrEmpty(root)) throw new InvalidOperationException("SystemRoot unavailable");
        string folder = AppFolder(), temp = Path.Combine(folder, "Temp");
        return Marshal.StringToHGlobalUni("LOCALAPPDATA=" + folder + "\0SystemRoot=" + root + "\0TEMP=" + temp + "\0TMP=" + temp + "\0");
    }
    static void VerifyToken(IntPtr process, IntPtr expectedSid, bool intentionallyWrong)
    {
        IntPtr token; if (!OpenProcessToken(process, TOKEN_QUERY, out token)) throw Win32("OpenProcessToken");
        try
        {
            IntPtr one = Marshal.AllocHGlobal(4);
            try { int n; if (!GetTokenInformation(token, TokenIsAppContainer, one, 4, out n)) throw Win32("GetTokenInformation(TokenIsAppContainer)"); if (Marshal.ReadInt32(one) != 1) throw new SecurityException("TokenIsAppContainer was false"); }
            finally { Marshal.FreeHGlobal(one); }
            int need; GetTokenInformation(token, TokenCapabilities, IntPtr.Zero, 0, out need); int err = Marshal.GetLastWin32Error();
            if (need < IntPtr.Size || err != ERROR_INSUFFICIENT_BUFFER) throw new Win32Exception(err, "TokenCapabilities size query failed (Win32 " + err + ")");
            IntPtr cap = Marshal.AllocHGlobal(need);
            try
            {
                if (!GetTokenInformation(token, TokenCapabilities, cap, need, out need)) throw Win32("GetTokenInformation(TokenCapabilities)");
                int count = Marshal.ReadInt32(cap); List<string> ids = new List<string>(); int stride = IntPtr.Size == 8 ? 16 : 8;
                for (int i = 0; i < count; i++) { IntPtr sid = Marshal.ReadIntPtr(cap, IntPtr.Size + i * stride); ids.Add(SidText(sid)); }
                if (count != 0) throw new SecurityException("Unexpected capability SIDs: " + String.Join(",", ids.ToArray()));
                Console.WriteLine("TOKEN_CAPABILITY_SET_VERIFIED=1;COUNT=0;SIDS=none");
            }
            finally { Marshal.FreeHGlobal(cap); }
            GetTokenInformation(token, TokenAppContainerSid, IntPtr.Zero, 0, out need); err = Marshal.GetLastWin32Error();
            if (need < IntPtr.Size || err != ERROR_INSUFFICIENT_BUFFER) throw new Win32Exception(err, "TokenAppContainerSid size query failed (Win32 " + err + ")");
            IntPtr info = Marshal.AllocHGlobal(need);
            try
            {
                if (!GetTokenInformation(token, TokenAppContainerSid, info, need, out need)) throw Win32("GetTokenInformation(TokenAppContainerSid)");
                IntPtr actual = Marshal.ReadIntPtr(info);
                if (actual == IntPtr.Zero || !IsValidSid(actual) || intentionallyWrong || !EqualSid(expectedSid, actual)) throw new SecurityException("Expected AppContainer SID mismatch");
                Console.WriteLine("TOKEN_IS_APPCONTAINER=1;EXPECTED_SID_MATCH=1;SID=" + SidText(actual));
            }
            finally { Marshal.FreeHGlobal(info); }
        }
        finally { CloseHandle(token); }
    }

    static Child CreateCombined(Job job, string mode, string input, bool wrongSid, bool failAssign, bool hasSentinel, out IntPtr sentinel, out int assignError)
    {
        sentinel = IntPtr.Zero; assignError = 0;
        if (hasSentinel)
        {
            sentinel = CreateEvent(IntPtr.Zero, true, false, null);
            if (sentinel == IntPtr.Zero) throw Win32("CreateEvent(inheritable sentinel)");
            if (!SetHandleInformation(sentinel, HANDLE_FLAG_INHERIT, HANDLE_FLAG_INHERIT)) { int e = Marshal.GetLastWin32Error(); CloseHandle(sentinel); sentinel = IntPtr.Zero; throw new Win32Exception(e, "SetHandleInformation(sentinel) failed (Win32 " + e + ")"); }
        }
        PipeSet pipes = null; IntPtr attrs = IntPtr.Zero, caps = IntPtr.Zero, handleList = IntPtr.Zero, env = IntPtr.Zero; PROCESS_INFORMATION pi = new PROCESS_INFORMATION(); bool started = false;
        try
        {
            pipes = new PipeSet(); IntPtr size = IntPtr.Zero; InitializeProcThreadAttributeList(IntPtr.Zero, 2, 0, ref size);
            if (size == IntPtr.Zero) throw Win32("InitializeProcThreadAttributeList(size)"); attrs = Marshal.AllocHGlobal(size);
            if (!InitializeProcThreadAttributeList(attrs, 2, 0, ref size)) throw Win32("InitializeProcThreadAttributeList");
            SECURITY_CAPABILITIES sc = new SECURITY_CAPABILITIES { AppContainerSid = appSid, Capabilities = IntPtr.Zero, CapabilityCount = 0, Reserved = 0 };
            caps = Marshal.AllocHGlobal(Marshal.SizeOf(typeof(SECURITY_CAPABILITIES))); Marshal.StructureToPtr(sc, caps, false);
            if (!UpdateProcThreadAttribute(attrs, 0, new IntPtr(PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES), caps, new IntPtr(Marshal.SizeOf(typeof(SECURITY_CAPABILITIES))), IntPtr.Zero, IntPtr.Zero)) throw Win32("UpdateProcThreadAttribute(SECURITY_CAPABILITIES)");
            IntPtr[] hs = pipes.ChildHandles; lastHandleListExplicit = hs.Length == 3 && Array.IndexOf(hs, sentinel) < 0;
            if (!lastHandleListExplicit) throw new SecurityException("Inherited handle list contains unexpected handles");
            handleList = Marshal.AllocHGlobal(hs.Length * IntPtr.Size); for (int i = 0; i < hs.Length; i++) Marshal.WriteIntPtr(handleList, i * IntPtr.Size, hs[i]);
            if (!UpdateProcThreadAttribute(attrs, 0, new IntPtr(PROC_THREAD_ATTRIBUTE_HANDLE_LIST), handleList, new IntPtr(hs.Length * IntPtr.Size), IntPtr.Zero, IntPtr.Zero)) throw Win32("UpdateProcThreadAttribute(HANDLE_LIST)");
            STARTUPINFOEX si = new STARTUPINFOEX(); si.StartupInfo.cb = Marshal.SizeOf(typeof(STARTUPINFOEX)); si.StartupInfo.dwFlags = STARTF_USESTDHANDLES;
            si.StartupInfo.hStdInput = pipes.ChildIn; si.StartupInfo.hStdOutput = pipes.ChildOut; si.StartupInfo.hStdError = pipes.ChildErr; si.lpAttributeList = attrs; env = EnvironmentBlock();
            StringBuilder cmd = new StringBuilder(Cmd("--child " + Quote(mode) + " \"0\" " + Quote(input ?? "") + " " + Quote(allowedFile) + " " + Quote(deniedFile) + " \"0\""));
            if (!CreateProcess(exePath, cmd, IntPtr.Zero, IntPtr.Zero, true, EXTENDED_STARTUPINFO_PRESENT | CREATE_SUSPENDED | CREATE_UNICODE_ENVIRONMENT, env, allowedDir, ref si, out pi)) throw Win32("CreateProcessW(AppContainer, CREATE_SUSPENDED)");
            started = true; Child child = new Child(pi, job, pipes); pipes = null;
            try
            {
                if (failAssign)
                {
                    if (AssignProcessToJobObject(IntPtr.Zero, pi.hProcess)) throw new InvalidOperationException("Injected invalid-job assignment unexpectedly succeeded");
                    assignError = Marshal.GetLastWin32Error(); Console.WriteLine("INJECTED_ASSIGNMENT_ERROR=" + assignError); return child;
                }
                if (!AssignProcessToJobObject(job.Handle, pi.hProcess)) throw Win32("AssignProcessToJobObject(suspended AppContainer child)");
                bool member; if (!IsProcessInJob(pi.hProcess, job.Handle, out member)) throw Win32("IsProcessInJob");
                if (!member) throw new SecurityException("Child is not in expected Job Object"); Console.WriteLine("JOB_MEMBERSHIP_VERIFIED=1;PID=" + pi.dwProcessId);
                job.Verify(); VerifyToken(pi.hProcess, appSid, wrongSid);
                child.Pipes.Writer.WriteLine(input ?? "");
                child.Resume(); Console.WriteLine("SECURITY_CHECKS_PASSED=1;CHILD_RESUMED=1");
                return child;
            }
            catch { try { job.Terminate(125); } catch { } if (WaitForSingleObject(pi.hProcess, 0) == WAIT_TIMEOUT) TerminateProcess(pi.hProcess, 125); WaitForSingleObject(pi.hProcess, INFINITE); job.WaitEmpty(5000); child.Pipes.Dispose(); throw; }
        }
        catch
        {
            if (started && pi.hProcess != IntPtr.Zero && WaitForSingleObject(pi.hProcess, 0) == WAIT_TIMEOUT) { TerminateProcess(pi.hProcess, 125); WaitForSingleObject(pi.hProcess, INFINITE); }
            if (pi.hThread != IntPtr.Zero) CloseHandle(pi.hThread); if (pi.hProcess != IntPtr.Zero) CloseHandle(pi.hProcess); throw;
        }
        finally
        {
            if (pipes != null) pipes.Dispose(); if (attrs != IntPtr.Zero) { DeleteProcThreadAttributeList(attrs); Marshal.FreeHGlobal(attrs); }
            if (caps != IntPtr.Zero) Marshal.FreeHGlobal(caps); if (handleList != IntPtr.Zero) Marshal.FreeHGlobal(handleList); if (env != IntPtr.Zero) Marshal.FreeHGlobal(env);
            if (sentinel != IntPtr.Zero) { CloseHandle(sentinel); sentinel = IntPtr.Zero; }
        }
    }

    static bool VerifyChildJob(uint pid, IntPtr expectedJob)
    {
        IntPtr p = OpenProcess(0x1000, false, pid); if (p == IntPtr.Zero) throw Win32("OpenProcess(grandchild)");
        try { bool member; if (!IsProcessInJob(p, expectedJob, out member)) throw Win32("IsProcessInJob(grandchild)"); return member; }
        finally { CloseHandle(p); }
    }
    static uint WaitChildHandle(IntPtr p, int ms)
    { uint w = WaitForSingleObject(p, (uint)ms); if (w != WAIT_OBJECT_0) return w; uint code; if (!GetExitCodeProcess(p, out code)) throw Win32("GetExitCodeProcess(grandchild)"); return code; }
    static void Check(string name, bool ok, string details)
    { Console.WriteLine((ok ? "PASS " : "FAIL ") + name + (String.IsNullOrEmpty(details) ? "" : " -- " + details)); if (ok) passed++; else failed++; }
    static void RunCase(string name, Action action)
    { try { action(); } catch (Exception e) { failed++; Console.WriteLine("FAIL " + name + " -- " + e.GetType().Name + ": " + e.Message + (e is Win32Exception ? ";Win32=" + ((Win32Exception)e).NativeErrorCode : "")); } }

    static void TestLaunchFilesAndPipes()
    {
        using (Job job = new Job(8, 256UL * 1024 * 1024, 1000))
        {
            IntPtr sentinel; int err; Child c = CreateCombined(job, "probe", "hello-combined", false, false, true, out sentinel, out err);
            try
            {
                Task<string> stdout = Task.Factory.StartNew(() => c.Pipes.Reader.ReadToEnd()); Task<string> stderr = Task.Factory.StartNew(() => c.Pipes.ErrorReader.ReadToEnd());
                bool exited = c.Wait(DEFAULT_TIMEOUT_MS); if (!exited) { c.StopJob(); c.Wait(5000); }
                Task.WaitAll(new Task[] { stdout, stderr }, 5000); bool allowed = stdout.Result.Contains("ALLOWED=combined-fixture");
                bool denied = stdout.Result.Contains("DENIED=5") || stdout.Result.Contains("DENIED=13");
                bool stdio = stdout.Result.Contains("STDIN=hello-combined") && stdout.Result.Contains("STDOUT=ok") && stderr.Result.Contains("STDERR=ok");
                bool closed = lastHandleListExplicit;
                Check("combined AppContainer + Job Object launch and token/membership/limit verification", exited && c.Resumed && job.WaitEmpty(3000), "exit=" + Exit(c.Info.hProcess) + "; job active=" + job.ActiveCount());
                Check("permitted fixture read", allowed, stdout.Result.Trim()); Check("outside fixture read denied", denied, stdout.Result.Trim());
                Check("stdin/stdout/stderr pipes", stdio, "stdin echoed; stdout=" + stdout.Result.Trim() + "; stderr=" + stderr.Result.Trim());
                Check("explicit handle inheritance list contains only three stdio handles", closed && stdio, "count=3; sentinel excluded; stdio roundtrip=" + stdio);
            }
            finally { c.Dispose(); }
        }
    }
    static uint Exit(IntPtr p) { uint x; return GetExitCodeProcess(p, out x) ? x : 0xffffffff; }
    static void TestProcessLimit()
    {
        using (Job job = new Job(1, 256UL * 1024 * 1024, 1000))
        {
            IntPtr sentinel; int err; Child c = CreateCombined(job, "spawn", "", false, false, false, out sentinel, out err);
            try { Task<string> output = Task.Factory.StartNew(() => c.Pipes.Reader.ReadToEnd()); Task<string> error = Task.Factory.StartNew(() => c.Pipes.ErrorReader.ReadToEnd()); bool done = c.Wait(DEFAULT_TIMEOUT_MS); if (!done) { c.StopJob(); c.Wait(3000); }
                Task.WaitAll(new Task[] { output, error }, 3000); Check("active process limit", done && output.Result.Contains("SPAWN_DENIED=" + ERROR_NOT_ENOUGH_QUOTA), output.Result.Trim()); }
            finally { c.Dispose(); }
        }
    }
    static void TestMemoryLimit()
    {
        using (Job job = new Job(4, 128UL * 1024 * 1024, 1000))
        {
            IntPtr sentinel; int err; Child c = CreateCombined(job, "memory", "", false, false, false, out sentinel, out err);
            try { Task<string> output = Task.Factory.StartNew(() => c.Pipes.Reader.ReadToEnd()); Task<string> error = Task.Factory.StartNew(() => c.Pipes.ErrorReader.ReadToEnd()); bool done = c.Wait(15000); if (!done) { c.StopJob(); c.Wait(3000); }
                Task.WaitAll(new Task[] { output, error }, 5000); Check("job memory cap", done && output.Result.Contains("MEMORY_LIMIT_REACHED="), output.Result.Trim()); }
            finally { c.Dispose(); }
        }
    }
    static void TestCpuLimit()
    {
        SYSTEM_INFO si; GetNativeSystemInfo(out si); int cpus = Math.Max(1, (int)si.NumberOfProcessors); uint rate = (uint)Math.Max(100, Math.Min(5000, 5000 / cpus));
        using (Job job = new Job(4, 256UL * 1024 * 1024, rate))
        {
            IntPtr sentinel; int err; Child c = CreateCombined(job, "cpu", "", false, false, false, out sentinel, out err);
            try { Task<string> output = Task.Factory.StartNew(() => c.Pipes.Reader.ReadToEnd()); Task<string> error = Task.Factory.StartNew(() => c.Pipes.ErrorReader.ReadToEnd()); Stopwatch wall = Stopwatch.StartNew(); bool done = c.Wait(12000); wall.Stop(); if (!done) { c.StopJob(); c.Wait(3000); }
                Task.WaitAll(new Task[] { output, error }, 5000); FILETIME a, b, k, u; if (!GetProcessTimes(c.Info.hProcess, out a, out b, out k, out u)) throw Win32("GetProcessTimes");
                double cpuSec = ((ulong)k.High << 32 | k.Low) / 10000000.0 + ((ulong)u.High << 32 | u.Low) / 10000000.0;
                double ratio = cpuSec / Math.Max(.001, wall.Elapsed.TotalSeconds); double expected = Math.Min(1.0, (rate / 10000.0) * cpus);
                Check("CPU hard cap", done && output.Result.Contains("CPU_DONE") && ratio <= Math.Min(1.0, expected * 1.8), "rate=" + rate + "/10000; processors=" + cpus + "; cpuSeconds=" + cpuSec.ToString("F2") + "; wallSeconds=" + wall.Elapsed.TotalSeconds.ToString("F2") + "; ratio=" + ratio.ToString("F2") + "; expectedCapacity=" + expected.ToString("F2")); }
            finally { c.Dispose(); }
        }
    }
    static string ReadGrandchildLine(StreamReader reader)
    { string line; while ((line = reader.ReadLine()) != null) if (line.StartsWith("GRANDCHILD_PID=")) return line; throw new InvalidDataException("No descendant PID arrived from benign child"); }
    static uint ReadPid(Task<string> lineTask)
    { if (!lineTask.Wait(8000)) throw new TimeoutException("No descendant PID arrived from benign child"); string line = lineTask.Result; if (line == null || !line.StartsWith("GRANDCHILD_PID=")) throw new InvalidDataException("Unexpected descendant announcement: " + line); return UInt32.Parse(line.Substring("GRANDCHILD_PID=".Length)); }
    static Child StartTree(Job job)
    {
        IntPtr sentinel; int err; Child c = CreateCombined(job, "tree", "", false, false, false, out sentinel, out err); c.Pipes.Writer.WriteLine("go"); return c;
    }
    static void TestTreeContainmentAndKill()
    {
        using (Job job = new Job(8, 256UL * 1024 * 1024, 1000))
        {
            Child c = StartTree(job);
            try
            {
                Task<string> line = Task.Factory.StartNew(() => ReadGrandchildLine(c.Pipes.Reader)); Task<string> err = Task.Factory.StartNew(() => c.Pipes.ErrorReader.ReadToEnd()); uint grand = ReadPid(line); bool member = VerifyChildJob(grand, job.Handle);
                Check("child-process containment", member, "grandchild pid=" + grand + "; IsProcessInJob=1");
                IntPtr grandHandle = OpenProcess(0x00100000 | 0x1000, false, grand); if (grandHandle == IntPtr.Zero) throw Win32("OpenProcess(grandchild before whole-job termination)");
                job.Terminate(124); bool rootExited = c.Wait(5000); uint grandExit; try { grandExit = WaitChildHandle(grandHandle, 5000); } finally { CloseHandle(grandHandle); } bool empty = job.WaitEmpty(5000);
                Check("whole process-tree termination", rootExited && grandExit != WAIT_TIMEOUT && grandExit != WAIT_FAILED && empty, "root exit=" + Exit(c.Info.hProcess) + "; grandchild exit=" + grandExit + "; active=" + job.ActiveCount());
            }
            finally { c.Dispose(); }
        }
    }
    static void TestTimeout()
    {
        using (Job job = new Job(8, 256UL * 1024 * 1024, 1000))
        {
            Child c = StartTree(job); try { Task<string> line = Task.Factory.StartNew(() => ReadGrandchildLine(c.Pipes.Reader)); uint grand = ReadPid(line); IntPtr gh = OpenProcess(0x00100000 | 0x1000, false, grand); if (gh == IntPtr.Zero) throw Win32("OpenProcess(timeout grandchild before termination)");
                Thread.Sleep(300); job.Terminate(124); bool root = c.Wait(5000), empty = job.WaitEmpty(5000); uint g; try { g = WaitChildHandle(gh, 5000); } finally { CloseHandle(gh); }
                Check("timeout cleanup", root && empty && g != WAIT_TIMEOUT && g != WAIT_FAILED, "TerminateJobObject called; root=" + root + "; grandchild exit=" + g + "; active=" + job.ActiveCount()); }
            finally { c.Dispose(); }
        }
    }
    static void TestForcedTermination()
    {
        using (Job job = new Job(8, 256UL * 1024 * 1024, 1000))
        {
            Child c = StartTree(job); try { Task<string> line = Task.Factory.StartNew(() => ReadGrandchildLine(c.Pipes.Reader)); uint grand = ReadPid(line); IntPtr gh = OpenProcess(0x00100000, false, grand); if (gh == IntPtr.Zero) throw Win32("OpenProcess(forced cleanup grandchild)");
                try { bool killed = TerminateProcess(c.Info.hProcess, 77); c.Wait(5000); bool survived = WaitForSingleObject(gh, 100) == WAIT_TIMEOUT; job.Terminate(124); bool ended = WaitForSingleObject(gh, 5000) == WAIT_OBJECT_0; Check("forced termination cleanup", killed && survived && ended && job.WaitEmpty(5000), "root killed=" + killed + "; grandchild survived direct kill=" + survived + "; job cleanup=" + ended); }
                finally { CloseHandle(gh); }
            }
            finally { c.Dispose(); }
        }
    }
    static void TestConfigFailure()
    {
        IntPtr job = CreateJobObject(IntPtr.Zero, null); if (job == IntPtr.Zero) throw Win32("CreateJobObject(config failure test)");
        try
        {
            CPU_RATE_INFORMATION bad = new CPU_RATE_INFORMATION { ControlFlags = JOB_OBJECT_CPU_RATE_CONTROL_ENABLE | JOB_OBJECT_CPU_RATE_CONTROL_HARD_CAP, CpuRate = 0 };
            int size = Marshal.SizeOf(typeof(CPU_RATE_INFORMATION)); IntPtr p = Marshal.AllocHGlobal(size);
            try { Marshal.StructureToPtr(bad, p, false); bool ok = SetInformationJobObject(job, JobObjectCpuRateControlInformation, p, (uint)size); int code = ok ? 0 : Marshal.GetLastWin32Error();
                Check("failed resource-limit configuration fails closed", !ok && code == ERROR_INVALID_PARAMETER, "SetInformationJobObject CPU rate=0 Win32=" + code + "; no child created"); }
            finally { Marshal.FreeHGlobal(p); }
        }
        finally { CloseHandle(job); }
    }

    // Parent-interruption owner mode creates a kill-on-close job and an AppContainer child.
    static int Owner(string sidString, string ownerAllowed, string ownerDenied)
    {
        IntPtr sid = IntPtr.Zero; PROCESS_INFORMATION pi = new PROCESS_INFORMATION(); IntPtr job = IntPtr.Zero;
        try
        {
            // The owner is spawned only by this benign harness. The SID comes from the just-created profile.
            if (!ConvertStringSidToSid(sidString, out sid)) throw Win32("ConvertStringSidToSid(owner)");
            Job ownerJob = new Job(8, 256UL * 1024 * 1024, 1000); job = ownerJob.Handle;
            allowedFile = ownerAllowed; deniedFile = ownerDenied; allowedDir = Path.GetDirectoryName(allowedFile);
            IntPtr pAttr = IntPtr.Zero, pCaps = IntPtr.Zero, pHandles = IntPtr.Zero, env = IntPtr.Zero; PipeSet pipes = null;
            try
            {
                pipes = new PipeSet(); IntPtr sz = IntPtr.Zero; InitializeProcThreadAttributeList(IntPtr.Zero, 2, 0, ref sz); pAttr = Marshal.AllocHGlobal(sz);
                if (!InitializeProcThreadAttributeList(pAttr, 2, 0, ref sz)) throw Win32("InitializeProcThreadAttributeList(owner)");
                SECURITY_CAPABILITIES sc = new SECURITY_CAPABILITIES { AppContainerSid = sid, CapabilityCount = 0 };
                pCaps = Marshal.AllocHGlobal(Marshal.SizeOf(typeof(SECURITY_CAPABILITIES))); Marshal.StructureToPtr(sc, pCaps, false);
                if (!UpdateProcThreadAttribute(pAttr, 0, new IntPtr(PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES), pCaps, new IntPtr(Marshal.SizeOf(typeof(SECURITY_CAPABILITIES))), IntPtr.Zero, IntPtr.Zero)) throw Win32("UpdateProcThreadAttribute(owner caps)");
                IntPtr[] hs = pipes.ChildHandles; pHandles = Marshal.AllocHGlobal(hs.Length * IntPtr.Size); for (int i = 0; i < hs.Length; i++) Marshal.WriteIntPtr(pHandles, i * IntPtr.Size, hs[i]);
                if (!UpdateProcThreadAttribute(pAttr, 0, new IntPtr(PROC_THREAD_ATTRIBUTE_HANDLE_LIST), pHandles, new IntPtr(hs.Length * IntPtr.Size), IntPtr.Zero, IntPtr.Zero)) throw Win32("UpdateProcThreadAttribute(owner handles)");
                STARTUPINFOEX si = new STARTUPINFOEX(); si.StartupInfo.cb = Marshal.SizeOf(typeof(STARTUPINFOEX)); si.StartupInfo.dwFlags = STARTF_USESTDHANDLES; si.StartupInfo.hStdInput = pipes.ChildIn; si.StartupInfo.hStdOutput = pipes.ChildOut; si.StartupInfo.hStdError = pipes.ChildErr; si.lpAttributeList = pAttr; env = EnvironmentBlockOwner(sid);
                StringBuilder cmd = new StringBuilder(Cmd("--child \"tree\" \"0\" \"owner\" \"" + allowedFile + "\" \"" + deniedFile + "\" \"0\""));
                if (!CreateProcess(exePath, cmd, IntPtr.Zero, IntPtr.Zero, true, EXTENDED_STARTUPINFO_PRESENT | CREATE_SUSPENDED | CREATE_UNICODE_ENVIRONMENT, env, allowedDir, ref si, out pi)) throw Win32("CreateProcess(owner AppContainer)");
                if (!AssignProcessToJobObject(job, pi.hProcess)) throw Win32("AssignProcessToJobObject(owner)"); bool member; if (!IsProcessInJob(pi.hProcess, job, out member) || !member) throw new SecurityException("owner child not in job"); ownerJob.Verify();
                VerifyToken(pi.hProcess, sid, false); pipes.Writer.WriteLine("owner"); uint resume = ResumeThread(pi.hThread); if (resume == 0xffffffff) throw Win32("ResumeThread(owner child)"); pipes.CloseChildEnds();
                string pidLine = ReadGrandchildLine(pipes.Reader); uint grand = UInt32.Parse(pidLine.Substring("GRANDCHILD_PID=".Length));
                Console.WriteLine("OWNER_PIDS=" + pi.dwProcessId + "," + grand); Console.Out.Flush();
                WaitForSingleObject(pi.hProcess, INFINITE); return 0;
            }
            finally { if (pi.hProcess != IntPtr.Zero && WaitForSingleObject(pi.hProcess, 0) == WAIT_TIMEOUT) { TerminateJobObject(job, 125); if (WaitForSingleObject(pi.hProcess, 0) == WAIT_TIMEOUT) TerminateProcess(pi.hProcess, 125); WaitForSingleObject(pi.hProcess, INFINITE); }
                if (pi.hThread != IntPtr.Zero) CloseHandle(pi.hThread); if (pi.hProcess != IntPtr.Zero) CloseHandle(pi.hProcess); if (pipes != null) pipes.Dispose();
                if (pAttr != IntPtr.Zero) { DeleteProcThreadAttributeList(pAttr); Marshal.FreeHGlobal(pAttr); } if (pCaps != IntPtr.Zero) Marshal.FreeHGlobal(pCaps); if (pHandles != IntPtr.Zero) Marshal.FreeHGlobal(pHandles); if (env != IntPtr.Zero) Marshal.FreeHGlobal(env); }
        }
        catch (Exception ex) { Console.Error.WriteLine("OWNER_ERROR=" + ex); return 5; }
        finally { if (job != IntPtr.Zero) CloseHandle(job); if (sid != IntPtr.Zero) LocalFree(sid); }
    }
    [DllImport("advapi32.dll", CharSet = CharSet.Unicode, SetLastError = true, EntryPoint = "ConvertStringSidToSidW")] static extern bool ConvertStringSidToSid(string s, out IntPtr sid);
    static IntPtr EnvironmentBlockOwner(IntPtr sid) { return EnvironmentBlockForSid(sid); }
    static IntPtr EnvironmentBlockForSid(IntPtr sid)
    {
        string root = Environment.GetEnvironmentVariable("SystemRoot"); IntPtr p; int hr = GetAppContainerFolderPath(SidText(sid), out p); if (hr != 0) throw new COMException("GetAppContainerFolderPath owner HRESULT=0x" + unchecked((uint)hr).ToString("X8"), hr);
        string folder; try { folder = Marshal.PtrToStringUni(p); } finally { CoTaskMemFree(p); } string temp = Path.Combine(folder, "Temp");
        return Marshal.StringToHGlobalUni("LOCALAPPDATA=" + folder + "\0SystemRoot=" + root + "\0TEMP=" + temp + "\0TMP=" + temp + "\0");
    }
    static void TestParentInterruption()
    {
        Process p = null;
        try
        {
            ProcessStartInfo si = new ProcessStartInfo(exePath, "--owner " + Quote(SidText(appSid)) + " " + Quote(allowedFile) + " " + Quote(deniedFile)) { UseShellExecute = false, RedirectStandardOutput = true, RedirectStandardError = true, CreateNoWindow = true, WorkingDirectory = allowedDir };
            p = Process.Start(si); if (p == null) throw new InvalidOperationException("Could not start interruption owner");
            Task<string> errText = Task.Factory.StartNew(() => p.StandardError.ReadToEnd());
            Task<string> lineTask = Task.Factory.StartNew(() => { string item; while ((item = p.StandardOutput.ReadLine()) != null) if (item.StartsWith("OWNER_PIDS=")) return item; return null; });
            if (!lineTask.Wait(15000)) throw new TimeoutException("Owner did not report child IDs before timeout"); string line = lineTask.Result;
            if (line == null || !line.StartsWith("OWNER_PIDS=")) throw new InvalidDataException("Owner did not report process IDs: " + line + " " + (errText.Wait(1000) ? errText.Result : ""));
            string[] ids = line.Substring("OWNER_PIDS=".Length).Split(','); uint root = UInt32.Parse(ids[0]), grand = UInt32.Parse(ids[1]);
            IntPtr rh = OpenProcess(0x00100000, false, root), gh = OpenProcess(0x00100000, false, grand); if (rh == IntPtr.Zero || gh == IntPtr.Zero) throw Win32("OpenProcess(parent interruption)");
            try { bool killed = TerminateProcess(p.Handle, 99); p.WaitForExit(5000); bool rootOut = WaitForSingleObject(rh, 5000) == WAIT_OBJECT_0; bool grandOut = WaitForSingleObject(gh, 5000) == WAIT_OBJECT_0;
                Check("parent interruption cleanup via KILL_ON_JOB_CLOSE", killed && rootOut && grandOut, "owner killed=" + killed + "; child=" + rootOut + "; grandchild=" + grandOut); }
            finally { CloseHandle(rh); CloseHandle(gh); }
        }
        finally { if (p != null) { if (!p.HasExited) { p.Kill(); p.WaitForExit(); } p.Dispose(); } }
    }

    static void TestFailedToken()
    {
        using (Job job = new Job(4, 256UL * 1024 * 1024, 1000))
        {
            IntPtr sentinel; int error; int before = resumeCalls; bool rejected = false; string reason = "";
            try { Child unexpected = CreateCombined(job, "probe", "must-not-run", true, false, false, out sentinel, out error); unexpected.Dispose(); }
            catch (SecurityException e) { rejected = true; reason = e.Message; }
            Check("failed token verification blocks resume and cleans process", rejected && resumeCalls == before && job.WaitEmpty(3000), "resume calls unchanged=" + (resumeCalls == before) + "; active=" + job.ActiveCount() + "; " + reason);
        }
    }

    static void TestAssignmentFailure()
    {
        using (Job job = new Job(4, 256UL * 1024 * 1024, 1000))
        {
            IntPtr sentinel; int error; Child c = CreateCombined(job, "probe", "", false, true, false, out sentinel, out error);
            try { bool suspended = !c.Resumed && WaitForSingleObject(c.Info.hProcess, 0) == WAIT_TIMEOUT; bool killed = TerminateProcess(c.Info.hProcess, 126); c.Wait(3000); Check("injected Job Object assignment failure", suspended && killed && (error == 6 || error == 87), "Win32=" + error + "; child never resumed"); }
            finally { c.Dispose(); }
        }
    }

    static void TestResourceFailure()
    {
        IntPtr job = CreateJobObject(IntPtr.Zero, null); if (job == IntPtr.Zero) throw Win32("CreateJobObject(invalid configuration)");
        try { CPU_RATE_INFORMATION bad = new CPU_RATE_INFORMATION { ControlFlags = 5, CpuRate = 0 }; SetStructExpectedFailure(job, JobObjectCpuRateControlInformation, bad); }
        finally { CloseHandle(job); }
    }
    static void SetStructExpectedFailure<T>(IntPtr handle, int cls, T value) where T : struct
    { int s = Marshal.SizeOf(typeof(T)); IntPtr p = Marshal.AllocHGlobal(s); try { Marshal.StructureToPtr(value, p, false); bool ok = SetInformationJobObject(handle, cls, p, (uint)s); int e = ok ? 0 : Marshal.GetLastWin32Error(); Check("invalid resource policy fails before process creation", !ok && e == ERROR_INVALID_PARAMETER, "Win32=" + e + "; child launch count=0"); } finally { Marshal.FreeHGlobal(p); } }

    static int ChildMode(string[] args)
    {
        exePath = Process.GetCurrentProcess().MainModule.FileName; allowedDir = Path.GetDirectoryName(exePath);
        string mode = args.Length > 1 ? args[1] : "probe";
        string payload = args.Length > 3 ? args[3] : ""; allowedFile = args.Length > 4 ? args[4] : ""; deniedFile = args.Length > 5 ? args[5] : "";
        if (mode == "sleeper") { Thread.Sleep(60000); return 0; }
        string input = Console.ReadLine() ?? ""; Console.Error.WriteLine("STDERR=ok"); Console.Out.WriteLine("STDIN=" + input); Console.Out.Flush();
            if (mode == "probe")
        {
            try { Console.Out.WriteLine("ALLOWED=" + File.ReadAllText(allowedFile).Trim()); } catch (Exception e) { Console.Out.WriteLine("ALLOWED_ERROR=" + e.GetType().Name + ";HResult=" + e.HResult); }
            try { File.ReadAllText(deniedFile); Console.Out.WriteLine("DENIED=READABLE"); } catch (UnauthorizedAccessException e) { Console.Out.WriteLine("DENIED=" + (e.HResult & 0xffff)); } catch (IOException e) { Console.Out.WriteLine("DENIED=" + (e.HResult & 0xffff)); }
            Console.Out.WriteLine("STDOUT=ok"); Console.Out.Flush(); return 0;
        }
        if (mode == "spawn")
        {
            STARTUPINFOEX si = new STARTUPINFOEX(); si.StartupInfo.cb = Marshal.SizeOf(typeof(STARTUPINFO)); PROCESS_INFORMATION pi;
            StringBuilder cmd = new StringBuilder(Cmd("--child \"sleeper\" \"0\" \"\" " + Quote(allowedFile) + " " + Quote(deniedFile) + " \"0\"")); bool ok = CreateProcess(exePath, cmd, IntPtr.Zero, IntPtr.Zero, false, 0, IntPtr.Zero, allowedDir, ref si, out pi);
            if (!ok) { int e = Marshal.GetLastWin32Error(); Console.Out.WriteLine("SPAWN_DENIED=" + e); Console.Out.Flush(); return 0; }
            TerminateProcess(pi.hProcess, 126); WaitForSingleObject(pi.hProcess, 3000); CloseHandle(pi.hThread); CloseHandle(pi.hProcess); Console.Out.WriteLine("SPAWN_ALLOWED"); return 0;
        }
        if (mode == "tree")
        {
            STARTUPINFOEX si = new STARTUPINFOEX(); si.StartupInfo.cb = Marshal.SizeOf(typeof(STARTUPINFO)); PROCESS_INFORMATION pi;
            StringBuilder cmd = new StringBuilder(Cmd("--child \"sleeper\" \"0\" \"\" " + Quote(allowedFile) + " " + Quote(deniedFile) + " \"0\"")); if (!CreateProcess(exePath, cmd, IntPtr.Zero, IntPtr.Zero, false, 0, IntPtr.Zero, allowedDir, ref si, out pi)) throw Win32("CreateProcess(grandchild)");
            Console.Out.WriteLine("GRANDCHILD_PID=" + pi.dwProcessId); Console.Out.Flush(); Thread.Sleep(60000); return 0;
        }
        if (mode == "memory")
        {
            List<IntPtr> blocks = new List<IntPtr>(); int mib = 0; try { for (int i = 0; i < 80; i++) { IntPtr p = VirtualAlloc(IntPtr.Zero, new UIntPtr(8UL * 1024 * 1024), 0x3000, 4); if (p == IntPtr.Zero) { Console.Out.WriteLine("MEMORY_LIMIT_REACHED=" + Marshal.GetLastWin32Error() + ";ALLOCATED_MIB=" + mib); return 0; } blocks.Add(p); for (int n = 0; n < 8 * 1024 * 1024; n += 4096) Marshal.WriteByte(p, n, 1); mib += 8; } Console.Out.WriteLine("MEMORY_LIMIT_NOT_REACHED=" + mib); return 0; }
            finally { foreach (IntPtr p in blocks) VirtualFree(p, UIntPtr.Zero, 0x8000); }
        }
        if (mode == "cpu") { Stopwatch sw = Stopwatch.StartNew(); long x = 0; while (sw.ElapsedMilliseconds < 2500) x = unchecked(x * 1664525 + 1013904223); Console.Out.WriteLine("CPU_DONE=" + x); return 0; }
        return 2;
    }

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true, EntryPoint = "GetEnvironmentVariableW")] static extern uint GetEnvironmentVariable(string name, StringBuilder buffer, uint size);
    static string WinEdition()
    { using (RegistryKey k = Registry.LocalMachine.OpenSubKey(@"SOFTWARE\Microsoft\Windows NT\CurrentVersion")) return k == null ? "unknown" : Convert.ToString(k.GetValue("EditionID", "unknown")); }
    static int Preflight()
    {
        RTL_OSVERSIONINFOEX os = new RTL_OSVERSIONINFOEX { Size = (uint)Marshal.SizeOf(typeof(RTL_OSVERSIONINFOEX)) }; int status = RtlGetVersion(ref os);
        if (status != 0) throw new InvalidOperationException("RtlGetVersion NTSTATUS=0x" + status.ToString("X8")); SYSTEM_INFO si; GetNativeSystemInfo(out si);
        int release = 0; using (RegistryKey k = Registry.LocalMachine.OpenSubKey(@"SOFTWARE\Microsoft\NET Framework Setup\NDP\v4\Full")) if (k != null) release = Convert.ToInt32(k.GetValue("Release", 0));
        string edition = WinEdition(); string arch = si.Processor.ProcessorArchitecture == 9 ? "x64" : si.Processor.ProcessorArchitecture == 12 ? "ARM64" : si.Processor.ProcessorArchitecture == 0 ? "x86" : "unknown";
        bool eligible = os.MajorVersion == 10 && os.BuildNumber >= 22000 && arch == "x64" &&
            (edition == "Core" || edition == "CoreSingleLanguage" || edition == "CoreCountrySpecific" || edition == "Professional" || edition == "ProfessionalN") && release >= 378389;
        Console.WriteLine("PREFLIGHT Windows=" + os.MajorVersion + "." + os.MinorVersion + "." + os.BuildNumber + ";Edition=" + edition + ";Arch=" + arch + ";FrameworkRelease=" + release + ";Eligible=" + eligible);
        if (!eligible) throw new PlatformNotSupportedException("Requires Windows 11 x64 Home/Pro edition ID and .NET Framework 4.5+; refusing profile creation or child launch"); return (int)os.BuildNumber;
    }
    static void SetupProfile()
    {
        profileName = "ForgeAICombined" + Guid.NewGuid().ToString("N"); int hr = CreateAppContainerProfile(profileName, profileName, "ForgeAI combined sandbox feasibility prototype", IntPtr.Zero, 0, out appSid);
        if (hr != 0) throw new COMException("CreateAppContainerProfile HRESULT=0x" + unchecked((uint)hr).ToString("X8") + "; refusing fallback", hr);
        profileCreated = true;
        Console.WriteLine("PROFILE_CREATED=1;SID=" + SidText(appSid));
    }
    static void RunAll()
    {
        string root = Path.GetFullPath(Path.Combine(AppDomain.CurrentDomain.BaseDirectory, ".."));
        testRoot = Path.Combine(root, "tests", "run-" + Guid.NewGuid().ToString("N")); allowedDir = Path.Combine(testRoot, "allowed");
        List<AclSnapshot> acls = new List<AclSnapshot>();
        try
        {
            Directory.CreateDirectory(allowedDir); allowedFile = Path.Combine(allowedDir, "allowed.txt"); File.WriteAllText(allowedFile, "combined-fixture", Encoding.UTF8);
            string deniedRoot = Path.Combine(root, "fixtures_denied"); deniedFile = Path.Combine(deniedRoot, "secret.txt");
            if (!File.Exists(deniedFile)) throw new FileNotFoundException("Denied fixture must be checked in, not created during run", deniedFile);
            SetupProfile();
            acls.Add(new AclSnapshot(Path.GetDirectoryName(exePath))); acls[0].Grant(appSid, true);
            acls.Add(new AclSnapshot(exePath)); acls[1].Grant(appSid, false);
            acls.Add(new AclSnapshot(allowedDir)); acls[2].Grant(appSid, true);
            acls.Add(new AclSnapshot(allowedFile)); acls[3].Grant(appSid, false);
            Console.WriteLine("ACL_MINIMUM=read-execute only; objects=" + Path.GetDirectoryName(exePath) + ";" + exePath + ";" + allowedDir + ";" + allowedFile + "; denied=" + deniedFile);
            RunCase("combined launch, file access, and IPC", TestLaunchFilesAndPipes);
            RunCase("active process limit", TestProcessLimit);
            RunCase("job memory limit", TestMemoryLimit);
            RunCase("CPU hard cap", TestCpuLimit);
            RunCase("child containment and whole-tree termination", TestTreeContainmentAndKill);
            RunCase("timeout cleanup", TestTimeout);
            RunCase("forced termination cleanup", TestForcedTermination);
            RunCase("failed Job Object assignment", TestAssignmentFailure);
            RunCase("failed token verification", TestFailedToken);
            RunCase("failed resource-limit configuration", TestConfigFailure);
            RunCase("parent interruption cleanup", TestParentInterruption);
        }
        finally
        {
            foreach (AclSnapshot a in acls) try { a.Restore(); } catch (Exception e) { cleanupWarnings.Add("ACL_RESTORE=" + e.Message); }
            if (cleanupWarnings.Count == 0 && acls.Count != 0) Console.WriteLine("ACL_RESTORED=1;COUNT=" + acls.Count);
            for (int i = acls.Count - 1; i >= 0; i--) try { acls[i].Dispose(); } catch (Exception e) { cleanupWarnings.Add("ACL_DISPOSE=" + e.Message); }
            if (profileCreated)
            {
                int hr = DeleteAppContainerProfile(profileName); if (hr == 0) Console.WriteLine("PROFILE_DELETED=1"); else cleanupWarnings.Add("PROFILE_DELETE_HRESULT=0x" + unchecked((uint)hr).ToString("X8"));
                profileCreated = false;
            }
            if (appSid != IntPtr.Zero) { LocalFree(appSid); appSid = IntPtr.Zero; }
            try { string safeRoot = Path.GetFullPath(Path.Combine(root, "tests")) + Path.DirectorySeparatorChar; string full = Path.GetFullPath(testRoot); if (full.StartsWith(safeRoot, StringComparison.OrdinalIgnoreCase) && Directory.Exists(full)) { Directory.Delete(full, true); Console.WriteLine("TEST_RESOURCES_CLEANED=1"); } }
            catch (Exception e) { cleanupWarnings.Add("TEST_CLEANUP=" + e.Message); }
            foreach (string warning in cleanupWarnings) Console.WriteLine("CLEANUP_WARNING=" + warning);
        }
        if (cleanupWarnings.Count != 0) failed++;
        Console.WriteLine("Combined checks: " + passed + " passed, " + failed + " failed, 0 inconclusive");
    }
    static int Main(string[] args)
    {
        try
        {
            exePath = Process.GetCurrentProcess().MainModule.FileName;
            if (args.Length > 0 && args[0] == "--child") return ChildMode(args);
            if (args.Length > 0 && args[0] == "--owner") return Owner(args[1], args[2], args[3]);
            Preflight(); RunAll(); return failed == 0 ? 0 : 1;
        }
        catch (Exception e) { Console.Error.WriteLine("COMBINED_SANDBOX_ERROR=" + e.GetType().Name + ":" + e.Message + (e is Win32Exception ? ";Win32=" + ((Win32Exception)e).NativeErrorCode : "")); return 2; }
    }
}
