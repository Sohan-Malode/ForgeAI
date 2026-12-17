// Standalone Job Object feasibility prototype. This is not integrated with ForgeAI.
using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;

internal static class JobObjectPrototype
{
    private const uint CREATE_SUSPENDED = 0x00000004;
    private const uint PROCESS_TERMINATE = 0x0001;
    private const uint PROCESS_QUERY_LIMITED_INFORMATION = 0x1000;
    private const uint SYNCHRONIZE = 0x00100000;
    private const uint WAIT_OBJECT_0 = 0;
    private const uint WAIT_TIMEOUT = 258;
    private const uint INFINITE = 0xFFFFFFFF;
    private const uint JOB_OBJECT_LIMIT_ACTIVE_PROCESS = 0x00000008;
    private const uint JOB_OBJECT_LIMIT_PROCESS_MEMORY = 0x00000100;
    private const uint JOB_OBJECT_LIMIT_JOB_MEMORY = 0x00000200;
    private const uint JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000;
    private const int JobObjectBasicAccountingInformation = 1;
    private const int JobObjectExtendedLimitInformation = 9;
    private const int JobObjectCpuRateControlInformation = 15;
    private const uint JOB_OBJECT_CPU_RATE_CONTROL_ENABLE = 0x1;
    private const uint JOB_OBJECT_CPU_RATE_CONTROL_HARD_CAP = 0x4;
    private const uint MEM_COMMIT = 0x1000;
    private const uint MEM_RESERVE = 0x2000;
    private const uint MEM_RELEASE = 0x8000;
    private const uint PAGE_READWRITE = 0x04;
    private const int ERROR_NOT_ENOUGH_QUOTA = 1816;
    private const int ERROR_ACCESS_DENIED = 5;
    private const int ROOT_WAIT_MS = 8000;
    private const int TREE_READY_MS = 8000;

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    private struct STARTUPINFO
    {
        public int cb;
        public string lpReserved;
        public string lpDesktop;
        public string lpTitle;
        public uint dwX, dwY, dwXSize, dwYSize, dwXCountChars, dwYCountChars, dwFillAttribute, dwFlags;
        public ushort wShowWindow, cbReserved2;
        public IntPtr lpReserved2;
        public IntPtr hStdInput, hStdOutput, hStdError;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct PROCESS_INFORMATION
    {
        public IntPtr hProcess, hThread;
        public uint dwProcessId, dwThreadId;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct JOBOBJECT_BASIC_LIMIT_INFORMATION
    {
        public long PerProcessUserTimeLimit;
        public long PerJobUserTimeLimit;
        public uint LimitFlags;
        public UIntPtr MinimumWorkingSetSize;
        public UIntPtr MaximumWorkingSetSize;
        public uint ActiveProcessLimit;
        public UIntPtr Affinity;
        public uint PriorityClass;
        public uint SchedulingClass;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct IO_COUNTERS
    {
        public ulong ReadOperationCount, WriteOperationCount, OtherOperationCount;
        public ulong ReadTransferCount, WriteTransferCount, OtherTransferCount;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct JOBOBJECT_EXTENDED_LIMIT_INFORMATION
    {
        public JOBOBJECT_BASIC_LIMIT_INFORMATION BasicLimitInformation;
        public IO_COUNTERS IoInfo;
        public UIntPtr ProcessMemoryLimit;
        public UIntPtr JobMemoryLimit;
        public UIntPtr PeakProcessMemoryUsed;
        public UIntPtr PeakJobMemoryUsed;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct JOBOBJECT_BASIC_ACCOUNTING_INFORMATION
    {
        public long TotalUserTime, TotalKernelTime, ThisPeriodTotalUserTime, ThisPeriodTotalKernelTime;
        public uint TotalPageFaultCount, TotalProcesses, ActiveProcesses, TotalTerminatedProcesses;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct JOBOBJECT_CPU_RATE_CONTROL_INFORMATION
    {
        public uint ControlFlags;
        public uint CpuRate;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct FILETIME
    {
        public uint Low, High;
    }

    [StructLayout(LayoutKind.Explicit, Size = 4)]
    private struct SYSTEM_INFO_UNION
    {
        [FieldOffset(0)]
        public uint OemId;
        [FieldOffset(0)]
        public ushort ProcessorArchitecture;
        [FieldOffset(2)]
        public ushort Reserved;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct SYSTEM_INFO
    {
        public SYSTEM_INFO_UNION Processor;
        public uint PageSize;
        public IntPtr MinimumApplicationAddress, MaximumApplicationAddress;
        public UIntPtr ActiveProcessorMask;
        public uint NumberOfProcessors, ProcessorType, AllocationGranularity;
        public ushort ProcessorLevel, ProcessorRevision;
    }

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    private struct RTL_OSVERSIONINFOEX
    {
        public uint Size, MajorVersion, MinorVersion, BuildNumber, PlatformId;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 128)] public string ServicePack;
        public ushort ServicePackMajor, ServicePackMinor, SuiteMask;
        public byte ProductType, Reserved;
    }

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true, EntryPoint = "CreateJobObjectW")]
    private static extern IntPtr CreateJobObject(IntPtr attributes, string name);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool SetInformationJobObject(IntPtr job, int informationClass, IntPtr information, uint informationLength);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool QueryInformationJobObject(IntPtr job, int informationClass, IntPtr information, uint informationLength, out uint returnLength);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool AssignProcessToJobObject(IntPtr job, IntPtr process);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool IsProcessInJob(IntPtr process, IntPtr job, out bool result);

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true, EntryPoint = "CreateProcessW")]
    private static extern bool CreateProcess(string applicationName, StringBuilder commandLine,
        IntPtr processAttributes, IntPtr threadAttributes, bool inheritHandles, uint creationFlags,
        IntPtr environment, string currentDirectory, ref STARTUPINFO startupInfo, out PROCESS_INFORMATION processInformation);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern uint ResumeThread(IntPtr thread);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool TerminateJobObject(IntPtr job, uint exitCode);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool TerminateProcess(IntPtr process, uint exitCode);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern uint WaitForSingleObject(IntPtr handle, uint milliseconds);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool GetExitCodeProcess(IntPtr process, out uint exitCode);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool GetProcessTimes(IntPtr process, out FILETIME creation, out FILETIME exit,
        out FILETIME kernel, out FILETIME user);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern IntPtr OpenProcess(uint desiredAccess, bool inheritHandle, uint processId);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool CloseHandle(IntPtr handle);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern IntPtr VirtualAlloc(IntPtr address, UIntPtr size, uint allocationType, uint protect);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool VirtualFree(IntPtr address, UIntPtr size, uint freeType);

    [DllImport("kernel32.dll")]
    private static extern void GetNativeSystemInfo(out SYSTEM_INFO systemInfo);

    [DllImport("ntdll.dll", CharSet = CharSet.Unicode)]
    private static extern int RtlGetVersion(ref RTL_OSVERSIONINFOEX versionInfo);

    private sealed class Job : IDisposable
    {
        public readonly IntPtr Handle;
        public readonly string Name;

        public Job(string name)
        {
            Name = name;
            Handle = CreateJobObject(IntPtr.Zero, null);
            if (Handle == IntPtr.Zero) throw Win32("CreateJobObjectW");
        }

        public void Configure(uint flags, uint activeProcessLimit, ulong jobMemoryLimit)
        {
            JOBOBJECT_EXTENDED_LIMIT_INFORMATION info = new JOBOBJECT_EXTENDED_LIMIT_INFORMATION();
            info.BasicLimitInformation.LimitFlags = flags;
            info.BasicLimitInformation.ActiveProcessLimit = activeProcessLimit;
            info.JobMemoryLimit = new UIntPtr(jobMemoryLimit);
            IntPtr memory = Marshal.AllocHGlobal(Marshal.SizeOf(typeof(JOBOBJECT_EXTENDED_LIMIT_INFORMATION)));
            try
            {
                Marshal.StructureToPtr(info, memory, false);
                if (!SetInformationJobObject(Handle, JobObjectExtendedLimitInformation, memory,
                    (uint)Marshal.SizeOf(typeof(JOBOBJECT_EXTENDED_LIMIT_INFORMATION))))
                    throw Win32("SetInformationJobObject(ExtendedLimitInformation)");
            }
            finally { Marshal.FreeHGlobal(memory); }
        }

        public void SetCpuHardCap(uint cpuRate)
        {
            JOBOBJECT_CPU_RATE_CONTROL_INFORMATION info = new JOBOBJECT_CPU_RATE_CONTROL_INFORMATION();
            info.ControlFlags = JOB_OBJECT_CPU_RATE_CONTROL_ENABLE | JOB_OBJECT_CPU_RATE_CONTROL_HARD_CAP;
            info.CpuRate = cpuRate;
            IntPtr memory = Marshal.AllocHGlobal(Marshal.SizeOf(typeof(JOBOBJECT_CPU_RATE_CONTROL_INFORMATION)));
            try
            {
                Marshal.StructureToPtr(info, memory, false);
                if (!SetInformationJobObject(Handle, JobObjectCpuRateControlInformation, memory,
                    (uint)Marshal.SizeOf(typeof(JOBOBJECT_CPU_RATE_CONTROL_INFORMATION))))
                    throw Win32("SetInformationJobObject(CpuRateControlInformation)");
            }
            finally { Marshal.FreeHGlobal(memory); }
        }

        public void Dispose()
        {
            if (Handle != IntPtr.Zero) CloseHandle(Handle);
        }
    }

    private sealed class Child : IDisposable
    {
        public PROCESS_INFORMATION Info;
        public readonly IntPtr JobHandle;
        public bool Resumed;

        public Child(PROCESS_INFORMATION info, IntPtr jobHandle, bool resumed)
        {
            Info = info;
            JobHandle = jobHandle;
            Resumed = resumed;
        }

        public void Resume()
        {
            if (Resumed) return;
            uint previous = ResumeThread(Info.hThread);
            if (previous == 0xFFFFFFFF) throw Win32("ResumeThread");
            Resumed = true;
        }

        public void Dispose()
        {
            if (Info.hProcess != IntPtr.Zero)
            {
                if (WaitForSingleObject(Info.hProcess, 0) == WAIT_TIMEOUT)
                {
                    if (JobHandle != IntPtr.Zero) TerminateJobObject(JobHandle, 125);
                    else TerminateProcess(Info.hProcess, 125);
                    WaitForSingleObject(Info.hProcess, 3000);
                }
            }
            if (Info.hThread != IntPtr.Zero) CloseHandle(Info.hThread);
            if (Info.hProcess != IntPtr.Zero) CloseHandle(Info.hProcess);
        }
    }

    private static int failures;
    private static int inconclusive;
    private static string exePath;
    private static string testDirectory;

    private static Win32Exception Win32(string operation)
    {
        int code = Marshal.GetLastWin32Error();
        return new Win32Exception(code, operation + " failed (Win32 " + code + ")");
    }

    private static string Quote(string value)
    {
        StringBuilder result = new StringBuilder();
        result.Append('"');
        int slashes = 0;
        foreach (char c in value)
        {
            if (c == '\\') { slashes++; continue; }
            if (c == '"')
            {
                result.Append('\\', slashes * 2 + 1);
                result.Append('"');
                slashes = 0;
                continue;
            }
            result.Append('\\', slashes);
            slashes = 0;
            result.Append(c);
        }
        result.Append('\\', slashes * 2);
        result.Append('"');
        return result.ToString();
    }

    private static string Command(string arguments)
    {
        return Quote(exePath) + " " + arguments;
    }

    private static Child CreateSuspended(string arguments, IntPtr jobHandle, bool assignToJob)
    {
        STARTUPINFO startup = new STARTUPINFO();
        startup.cb = Marshal.SizeOf(typeof(STARTUPINFO));
        PROCESS_INFORMATION processInfo;
        StringBuilder commandLine = new StringBuilder(Command(arguments));
        if (!CreateProcess(exePath, commandLine, IntPtr.Zero, IntPtr.Zero, false, CREATE_SUSPENDED,
            IntPtr.Zero, Path.GetDirectoryName(exePath), ref startup, out processInfo))
            throw Win32("CreateProcess(CREATE_SUSPENDED)");

        Child child = new Child(processInfo, jobHandle, false);
        try
        {
            if (assignToJob)
            {
                if (!AssignProcessToJobObject(jobHandle, processInfo.hProcess))
                    throw Win32("AssignProcessToJobObject; child remains suspended and will not execute");
                bool member;
                if (!IsProcessInJob(processInfo.hProcess, jobHandle, out member)) throw Win32("IsProcessInJob(job)");
                if (!member) throw new InvalidOperationException("Process was not a member of its assigned Job Object; refusing to resume it");
            }
            return child;
        }
        catch
        {
            TerminateProcess(processInfo.hProcess, 126);
            WaitForSingleObject(processInfo.hProcess, 3000);
            child.Dispose();
            throw;
        }
    }

    private static string Marker(string label)
    {
        return Path.Combine(testDirectory, label + "-" + Guid.NewGuid().ToString("N") + ".txt");
    }

    private static string WaitForFile(string path, int timeoutMs)
    {
        Stopwatch timer = Stopwatch.StartNew();
        while (timer.ElapsedMilliseconds < timeoutMs)
        {
            if (File.Exists(path)) return File.ReadAllText(path);
            Thread.Sleep(20);
        }
        throw new TimeoutException("Timed out waiting for child marker " + Path.GetFileName(path));
    }

    private static Dictionary<string, string> ParseMarker(string value)
    {
        Dictionary<string, string> result = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
        string[] fields = value.Split(';');
        foreach (string field in fields)
        {
            int equals = field.IndexOf('=');
            if (equals > 0) result[field.Substring(0, equals)] = field.Substring(equals + 1);
        }
        return result;
    }

    private static void Report(string name, bool passed, string details)
    {
        Console.WriteLine((passed ? "PASS " : "FAIL ") + name + (String.IsNullOrEmpty(details) ? "" : " -- " + details));
        if (!passed) failures++;
    }

    private static void Inconclusive(string name, string details)
    {
        Console.WriteLine("INCONCLUSIVE " + name + " -- " + details);
        inconclusive++;
    }

    private static void RunCase(string name, Action action)
    {
        try { action(); }
        catch (Exception ex)
        {
            int code = ex is Win32Exception ? ((Win32Exception)ex).NativeErrorCode : 0;
            Report(name, false, ex.GetType().Name + ": " + ex.Message + (code == 0 ? "" : "; Win32=" + code));
        }
    }

    private static void WriteMarker(string path, string value)
    {
        File.WriteAllText(path, value);
    }

    private static bool IsAlive(IntPtr process)
    {
        return WaitForSingleObject(process, 0) == WAIT_TIMEOUT;
    }

    private static bool WaitExited(IntPtr process, int timeoutMs)
    {
        uint result = WaitForSingleObject(process, (uint)timeoutMs);
        if (result == WAIT_OBJECT_0) return true;
        if (result == WAIT_TIMEOUT) return false;
        throw Win32("WaitForSingleObject");
    }

    private static uint ExitCode(IntPtr process)
    {
        uint code;
        if (!GetExitCodeProcess(process, out code)) throw Win32("GetExitCodeProcess");
        return code;
    }

    private static string[] StartTree(Job job, string label, out Child root, string suppliedRootMarker, string suppliedGrandMarker)
    {
        string rootMarker = suppliedRootMarker ?? Marker(label + "-root");
        string grandMarker = suppliedGrandMarker ?? Marker(label + "-grandchild");
        root = CreateSuspended("--child-tree " + Quote(rootMarker) + " " + Quote(grandMarker) + " 60000", job.Handle, true);
        root.Resume();
        string rootText = WaitForFile(rootMarker, TREE_READY_MS);
        string grandText = WaitForFile(grandMarker, TREE_READY_MS);
        Dictionary<string, string> rootData = ParseMarker(rootText);
        Dictionary<string, string> grandData = ParseMarker(grandText);
        if (!rootData.ContainsKey("ROOT_PID") || !rootData.ContainsKey("CHILD_PID") ||
            rootData["CHILD_IN_JOB"] != "1" || grandData["IN_JOB"] != "1")
            throw new InvalidOperationException("Grandchild Job Object inheritance/verification failed. root=" + rootText + " grandchild=" + grandText);
        return new string[] { rootText, grandText, rootMarker, grandMarker };
    }

    private static void TestNormalExit()
    {
        using (Job job = new Job("normal-exit"))
        {
            job.Configure(JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE, 0, 0);
            string marker = Marker("normal-exit");
            using (Child child = CreateSuspended("--child-exit " + Quote(marker) + " 23", job.Handle, true))
            {
                child.Resume();
                bool exited = WaitExited(child.Info.hProcess, ROOT_WAIT_MS);
                uint exitCode = ExitCode(child.Info.hProcess);
                Report("Suspended child assigned before resume exits normally", exited && exitCode == 23,
                    "pid=" + child.Info.dwProcessId + "; exit=" + exitCode);
            }
        }
    }

    private static void TestTerminateJobTree()
    {
        using (Job job = new Job("terminate-job-tree"))
        {
            job.Configure(JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE, 0, 0);
            Child root = null;
            try
            {
                string[] markers = StartTree(job, "terminate-tree", out root, null, null);
                Dictionary<string, string> rootData = ParseMarker(markers[0]);
                Dictionary<string, string> grandData = ParseMarker(markers[1]);
                IntPtr grand = OpenProcess(SYNCHRONIZE, false, UInt32.Parse(grandData["PID"]));
                if (grand == IntPtr.Zero) throw Win32("OpenProcess(grandchild before TerminateJobObject)");
                try
                {
                    bool grandAliveBefore = WaitForSingleObject(grand, 0) == WAIT_TIMEOUT;
                    bool terminated = TerminateJobObject(job.Handle, 124);
                    int rootExited = WaitExited(root.Info.hProcess, 5000) ? 1 : 0;
                    int grandExited = WaitExited(grand, 5000) ? 1 : 0;
                    uint code = ExitCode(root.Info.hProcess);
                    Report("TerminateJobObject terminates the root and inherited grandchild", grandAliveBefore && terminated && rootExited == 1 && grandExited == 1 && code == 124,
                        "root=" + rootData["ROOT_PID"] + "; grandchild=" + grandData["PID"] + "; rootExit=" + code);
                }
                finally { CloseHandle(grand); }
            }
            finally { if (root != null) root.Dispose(); }
        }
    }

    private static void TestTimeout()
    {
        using (Job job = new Job("timeout"))
        {
            job.Configure(JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE, 0, 0);
            Child root = null;
            try
            {
                string[] markers = StartTree(job, "timeout-tree", out root, null, null);
                Dictionary<string, string> grandData = ParseMarker(markers[1]);
                IntPtr grand = OpenProcess(SYNCHRONIZE, false, UInt32.Parse(grandData["PID"]));
                if (grand == IntPtr.Zero) throw Win32("OpenProcess(timeout grandchild before termination)");
                try
                {
                    bool grandAliveBefore = WaitForSingleObject(grand, 0) == WAIT_TIMEOUT;
                    bool didTimeout = !WaitExited(root.Info.hProcess, 300);
                    bool terminated = TerminateJobObject(job.Handle, 124);
                    bool rootExited = WaitExited(root.Info.hProcess, 5000);
                    bool grandExited = WaitExited(grand, 5000);
                    Report("Timeout path calls TerminateJobObject and reaps the whole tree", grandAliveBefore && didTimeout && terminated && rootExited && grandExited,
                        "root=" + root.Info.dwProcessId + "; grandchild=" + grandData["PID"] + "; TerminateJobObject=1");
                }
                finally { CloseHandle(grand); }
            }
            finally { if (root != null) root.Dispose(); }
        }
    }

    private static void TestForcedRootTermination()
    {
        using (Job job = new Job("forced-root"))
        {
            job.Configure(JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE, 0, 0);
            Child root = null;
            try
            {
                string[] markers = StartTree(job, "forced-root-tree", out root, null, null);
                Dictionary<string, string> grandData = ParseMarker(markers[1]);
                IntPtr grand = OpenProcess(SYNCHRONIZE, false, UInt32.Parse(grandData["PID"]));
                if (grand == IntPtr.Zero) throw Win32("OpenProcess(forced root grandchild)");
                try
                {
                    bool rootKilled = TerminateProcess(root.Info.hProcess, 77);
                    bool rootExited = WaitExited(root.Info.hProcess, 3000);
                    bool grandSurvivedRootKill = !WaitExited(grand, 300);
                    bool jobKilled = TerminateJobObject(job.Handle, 124);
                    bool grandExited = WaitExited(grand, 5000);
                    Report("Forced root termination is followed by whole-job descendant cleanup", rootKilled && rootExited && grandSurvivedRootKill && jobKilled && grandExited,
                        "rootKilled=" + rootKilled + "; grandchildSurvivedRootKill=" + grandSurvivedRootKill + "; TerminateJobObject cleaned descendant=" + grandExited);
                }
                finally { CloseHandle(grand); }
            }
            finally { if (root != null) root.Dispose(); }
        }
    }

    private static void TestActiveProcessLimit()
    {
        using (Job job = new Job("active-process-limit"))
        {
            job.Configure(JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE | JOB_OBJECT_LIMIT_ACTIVE_PROCESS, 1, 0);
            string marker = Marker("active-limit");
            using (Child child = CreateSuspended("--child-spawn-check " + Quote(marker), job.Handle, true))
            {
                child.Resume();
                if (!WaitExited(child.Info.hProcess, ROOT_WAIT_MS)) throw new TimeoutException("Active-process-limit child did not exit");
                string result = WaitForFile(marker, 1000);
                Dictionary<string, string> fields = ParseMarker(result);
                bool expected = fields.ContainsKey("WIN32") && Int32.Parse(fields["WIN32"]) == ERROR_NOT_ENOUGH_QUOTA;
                Report("Active-process limit rejects a second process", expected, result.Trim());
            }
        }
    }

    private static void TestJobMemoryLimit()
    {
        using (Job job = new Job("memory-limit"))
        {
            ulong limit = 96UL * 1024UL * 1024UL;
            job.Configure(JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE | JOB_OBJECT_LIMIT_JOB_MEMORY, 0, limit);
            string marker = Marker("memory-limit");
            using (Child child = CreateSuspended("--child-memory " + Quote(marker) + " 256", job.Handle, true))
            {
                child.Resume();
                bool exited = WaitExited(child.Info.hProcess, 12000);
                if (!exited)
                {
                    TerminateJobObject(job.Handle, 124);
                    WaitExited(child.Info.hProcess, 3000);
                    Report("Job memory limit bounds committed memory", false, "child exceeded the test deadline; TerminateJobObject cleanup issued");
                    return;
                }
                string result = WaitForFile(marker, 1000);
                Dictionary<string, string> fields = ParseMarker(result);
                bool limited = fields.ContainsKey("STATUS") && fields["STATUS"] == "LIMIT_REACHED";
                Report("Job memory limit bounds committed memory", limited, result.Trim() + "; jobLimitBytes=" + limit);
            }
        }
    }

    private static double FileTimeSeconds(FILETIME time)
    {
        ulong ticks = ((ulong)time.High << 32) | time.Low;
        return ticks / 10000000.0;
    }

    private static void TestCpuHardCap()
    {
        SYSTEM_INFO systemInfo;
        GetNativeSystemInfo(out systemInfo);
        int processors = Math.Max(1, (int)systemInfo.NumberOfProcessors);
        uint cpuRate = (uint)Math.Max(100, Math.Min(5000, 5000 / processors));
        using (Job job = new Job("cpu-hard-cap"))
        {
            job.Configure(JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE, 0, 0);
            try { job.SetCpuHardCap(cpuRate); }
            catch (Win32Exception ex)
            {
                Inconclusive("CPU hard-cap feasibility", ex.Message + "; Win32=" + ex.NativeErrorCode);
                return;
            }
            string marker = Marker("cpu-cap");
            Stopwatch wall = Stopwatch.StartNew();
            using (Child child = CreateSuspended("--child-cpu " + Quote(marker) + " 1800", job.Handle, true))
            {
                wall.Start();
                child.Resume();
                bool exited = WaitExited(child.Info.hProcess, 10000);
                wall.Stop();
                if (!exited)
                {
                    TerminateJobObject(job.Handle, 124);
                    WaitExited(child.Info.hProcess, 3000);
                    Report("CPU hard-cap limits a CPU-bound child", false, "child exceeded deadline; job cleanup issued");
                    return;
                }
                FILETIME creation, exit, kernel, user;
                if (!GetProcessTimes(child.Info.hProcess, out creation, out exit, out kernel, out user)) throw Win32("GetProcessTimes");
                double cpuSeconds = FileTimeSeconds(user) + FileTimeSeconds(kernel);
                double ratio = cpuSeconds / Math.Max(0.01, wall.Elapsed.TotalSeconds);
                double configuredCapacity = Math.Max(0.01, cpuRate * processors / 10000.0);
                bool limited = ratio <= configuredCapacity + 0.35;
                Report("CPU hard-cap limits a CPU-bound child", limited,
                    "rate=" + cpuRate + "/10000; processors=" + processors + "; CPUseconds=" + cpuSeconds.ToString("F2") +
                    "; wallSeconds=" + wall.Elapsed.TotalSeconds.ToString("F2") + "; ratio=" + ratio.ToString("F2") +
                    "; expectedCapacity=" + configuredCapacity.ToString("F2"));
            }
        }
    }

    private static void TestNestedJobs()
    {
        using (Job outer = new Job("nested-outer"))
        using (Job inner = new Job("nested-inner"))
        {
            outer.Configure(JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE, 0, 0);
            inner.Configure(JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE, 0, 0);
            string marker = Marker("nested-jobs");
            Child child = CreateSuspended("--child-exit " + Quote(marker) + " 19", outer.Handle, true);
            try
            {
                if (!AssignProcessToJobObject(inner.Handle, child.Info.hProcess))
                {
                    int error = Marshal.GetLastWin32Error();
                    Inconclusive("Nested Job Object assignment on this Windows edition", "AssignProcessToJobObject(inner) Win32=" + error + " (" + new Win32Exception(error).Message + ")");
                    return;
                }
                bool outerMember, innerMember;
                if (!IsProcessInJob(child.Info.hProcess, outer.Handle, out outerMember)) throw Win32("IsProcessInJob(outer)");
                if (!IsProcessInJob(child.Info.hProcess, inner.Handle, out innerMember)) throw Win32("IsProcessInJob(inner)");
                child.Resume();
                bool exited = WaitExited(child.Info.hProcess, ROOT_WAIT_MS);
                Report("Nested Job Object assignment and membership checks", outerMember && innerMember && exited,
                    "outerMember=" + outerMember + "; innerMember=" + innerMember + "; exit=" + ExitCode(child.Info.hProcess));
            }
            finally { child.Dispose(); }
        }
    }

    private static IntPtr OpenSync(uint pid)
    {
        IntPtr handle = OpenProcess(SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION, false, pid);
        if (handle == IntPtr.Zero) throw Win32("OpenProcess(pid=" + pid + ")");
        return handle;
    }

    private static void TestParentInterruption()
    {
        string rootMarker = Marker("interrupt-root");
        string grandMarker = Marker("interrupt-grand");
        string ownerReady = Marker("interrupt-owner-ready");
        Process owner = null;
        IntPtr rootHandle = IntPtr.Zero, grandHandle = IntPtr.Zero;
        try
        {
            ProcessStartInfo start = new ProcessStartInfo();
            start.FileName = exePath;
            start.Arguments = "--interrupt-owner " + Quote(rootMarker) + " " + Quote(grandMarker) + " " + Quote(ownerReady);
            start.UseShellExecute = false;
            start.CreateNoWindow = true;
            owner = Process.Start(start);
            if (owner == null) throw new InvalidOperationException("Could not start interruption-owner helper");
            WaitForFile(ownerReady, 12000);
            Dictionary<string, string> rootData = ParseMarker(File.ReadAllText(rootMarker));
            Dictionary<string, string> grandData = ParseMarker(File.ReadAllText(grandMarker));
            uint rootPid = UInt32.Parse(rootData["ROOT_PID"]);
            uint grandPid = UInt32.Parse(grandData["PID"]);
            rootHandle = OpenSync(rootPid);
            grandHandle = OpenSync(grandPid);
            bool bothAliveBefore = IsAlive(rootHandle) && IsAlive(grandHandle);
            bool ownerKilled = TerminateProcess(owner.Handle, 99);
            owner.WaitForExit(5000);
            bool rootExited = WaitExited(rootHandle, 5000);
            bool grandExited = WaitExited(grandHandle, 5000);
            Report("Forced parent interruption closes kill-on-job-close handle and reaps descendants",
                bothAliveBefore && ownerKilled && rootExited && grandExited,
                "ownerKilled=" + ownerKilled + "; root=" + rootPid + "; grandchild=" + grandPid +
                "; rootExited=" + rootExited + "; grandchildExited=" + grandExited);
        }
        finally
        {
            if (owner != null)
            {
                if (!owner.HasExited) owner.Kill();
                owner.WaitForExit();
                owner.Dispose();
            }
            if (rootHandle != IntPtr.Zero) CloseHandle(rootHandle);
            if (grandHandle != IntPtr.Zero) CloseHandle(grandHandle);
        }
    }

    private static void RunAllTests()
    {
        string prototypeRoot = Path.GetFullPath(Path.Combine(AppDomain.CurrentDomain.BaseDirectory, ".."));
        string testsRoot = Path.Combine(prototypeRoot, "tests");
        Directory.CreateDirectory(testsRoot);
        testDirectory = Path.Combine(testsRoot, "run-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(testDirectory);
        RTL_OSVERSIONINFOEX os = new RTL_OSVERSIONINFOEX();
        os.Size = (uint)Marshal.SizeOf(typeof(RTL_OSVERSIONINFOEX));
        int versionStatus = RtlGetVersion(ref os);
        if (versionStatus != 0) throw new InvalidOperationException("RtlGetVersion failed; NTSTATUS=0x" + versionStatus.ToString("X8"));
        Console.WriteLine("Environment: Windows=" + os.MajorVersion + "." + os.MinorVersion + "." + os.BuildNumber + "; Architecture=" + (IntPtr.Size * 8) + "-bit" +
            "; Processors=" + Environment.ProcessorCount + "; CLR=" + Environment.Version);
        Console.WriteLine("Parent process in an existing Job Object: " + IsCurrentProcessInAnyJob());
        Console.WriteLine("Test workspace: " + testDirectory);
        try
        {
            RunCase("normal child exit", TestNormalExit);
            RunCase("TerminateJobObject process-tree cleanup", TestTerminateJobTree);
            RunCase("timeout process-tree cleanup", TestTimeout);
            RunCase("forced child termination cleanup", TestForcedRootTermination);
            RunCase("active-process limit", TestActiveProcessLimit);
            RunCase("job memory limit", TestJobMemoryLimit);
            RunCase("CPU hard-cap limit", TestCpuHardCap);
            RunCase("nested Job Object compatibility", TestNestedJobs);
            RunCase("parent interruption cleanup", TestParentInterruption);
        }
        finally
        {
            try
            {
                string fullRoot = Path.GetFullPath(testsRoot) + Path.DirectorySeparatorChar;
                string fullTarget = Path.GetFullPath(testDirectory);
                if (fullTarget.StartsWith(fullRoot, StringComparison.OrdinalIgnoreCase) && Directory.Exists(fullTarget))
                {
                    Directory.Delete(fullTarget, true);
                    Console.WriteLine("TEST_RESOURCES_CLEANED=1");
                }
            }
            catch (Exception ex) { Console.WriteLine("CLEANUP_WARNING=" + ex.Message); failures++; }
        }
        Console.WriteLine("Job Object checks: " + (9 - failures - inconclusive) + " passed, " + failures + " failed, " + inconclusive + " inconclusive.");
    }

    private static bool IsCurrentProcessInAnyJob()
    {
        bool result;
        if (!IsProcessInJob(Process.GetCurrentProcess().Handle, IntPtr.Zero, out result)) throw Win32("IsProcessInJob(current process)");
        return result;
    }

    private static int Worker(string[] args)
    {
        string mode = args[0];
        if (mode == "--child-exit")
        {
            WriteMarker(args[1], "READY;PID=" + Process.GetCurrentProcess().Id);
            return Int32.Parse(args[2]);
        }
        if (mode == "--grandchild-sleep")
        {
            bool inJob;
            if (!IsProcessInJob(Process.GetCurrentProcess().Handle, IntPtr.Zero, out inJob)) throw Win32("IsProcessInJob(grandchild)");
            WriteMarker(args[1], "GRANDCHILD_READY;PID=" + Process.GetCurrentProcess().Id + ";IN_JOB=" + (inJob ? "1" : "0"));
            Thread.Sleep(Int32.Parse(args[2]));
            return 0;
        }
        if (mode == "--child-tree")
        {
            string rootMarker = args[1], grandMarker = args[2];
            int sleepMs = Int32.Parse(args[3]);
            Child grandchild = CreateSuspended("--grandchild-sleep " + Quote(grandMarker) + " " + sleepMs, IntPtr.Zero, false);
            try
            {
                bool inJob;
                if (!IsProcessInJob(grandchild.Info.hProcess, IntPtr.Zero, out inJob)) throw Win32("IsProcessInJob(suspended grandchild)");
                WriteMarker(rootMarker, "TREE_READY;ROOT_PID=" + Process.GetCurrentProcess().Id + ";CHILD_PID=" + grandchild.Info.dwProcessId +
                    ";CHILD_IN_JOB=" + (inJob ? "1" : "0"));
                if (!inJob) throw new InvalidOperationException("Grandchild was not inherited into the root Job Object");
                grandchild.Resume();
                Thread.Sleep(sleepMs);
                return 0;
            }
            finally { grandchild.Dispose(); }
        }
        if (mode == "--child-spawn-check")
        {
            STARTUPINFO startup = new STARTUPINFO();
            startup.cb = Marshal.SizeOf(typeof(STARTUPINFO));
            PROCESS_INFORMATION processInfo;
            StringBuilder cmd = new StringBuilder(Command("--child-exit " + Quote(args[1]) + " 0"));
            if (!CreateProcess(exePath, cmd, IntPtr.Zero, IntPtr.Zero, false, CREATE_SUSPENDED,
                IntPtr.Zero, Path.GetDirectoryName(exePath), ref startup, out processInfo))
            {
                int error = Marshal.GetLastWin32Error();
                WriteMarker(args[1], "SPAWN_DENIED;WIN32=" + error);
                return 0;
            }
            TerminateProcess(processInfo.hProcess, 126);
            WaitForSingleObject(processInfo.hProcess, 3000);
            CloseHandle(processInfo.hThread);
            CloseHandle(processInfo.hProcess);
            WriteMarker(args[1], "SPAWN_ALLOWED;PID=" + processInfo.dwProcessId);
            return 0;
        }
        if (mode == "--child-memory")
        {
            string marker = args[1];
            int maxMiB = Int32.Parse(args[2]);
            List<IntPtr> blocks = new List<IntPtr>();
            int allocatedMiB = 0;
            try
            {
                for (int i = 0; i < maxMiB / 4; i++)
                {
                    IntPtr block = VirtualAlloc(IntPtr.Zero, new UIntPtr(4UL * 1024UL * 1024UL), MEM_COMMIT | MEM_RESERVE, PAGE_READWRITE);
                    if (block == IntPtr.Zero)
                    {
                        int error = Marshal.GetLastWin32Error();
                        WriteMarker(marker, "STATUS=LIMIT_REACHED;WIN32=" + error + ";ALLOCATED_MIB=" + allocatedMiB);
                        return 0;
                    }
                    blocks.Add(block);
                    for (int offset = 0; offset < 4 * 1024 * 1024; offset += 4096) Marshal.WriteByte(block, offset, 1);
                    allocatedMiB += 4;
                }
                WriteMarker(marker, "STATUS=LIMIT_NOT_REACHED;ALLOCATED_MIB=" + allocatedMiB);
                return 0;
            }
            finally
            {
                foreach (IntPtr block in blocks) VirtualFree(block, UIntPtr.Zero, MEM_RELEASE);
            }
        }
        if (mode == "--child-cpu")
        {
            string marker = args[1];
            int durationMs = Int32.Parse(args[2]);
            WriteMarker(marker, "CPU_READY;PID=" + Process.GetCurrentProcess().Id);
            Stopwatch watch = Stopwatch.StartNew();
            long value = 1;
            while (watch.ElapsedMilliseconds < durationMs) value = unchecked(value * 6364136223846793005L + 1);
            GC.KeepAlive(value);
            return 0;
        }
        if (mode == "--interrupt-owner")
        {
            string rootMarker = args[1], grandMarker = args[2], ready = args[3];
            using (Job job = new Job("interrupt-owner"))
            {
                job.Configure(JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE, 0, 0);
                Child root = null;
                try
                {
                    StartTree(job, "interrupt-owned-tree", out root, rootMarker, grandMarker);
                    WriteMarker(ready, "OWNER_READY;PID=" + Process.GetCurrentProcess().Id);
                    Thread.Sleep(Timeout.Infinite);
                    return 0;
                }
                finally { if (root != null) root.Dispose(); }
            }
        }
        throw new ArgumentException("Unknown worker mode " + mode);
    }

    public static int Main(string[] args)
    {
        try
        {
            exePath = Process.GetCurrentProcess().MainModule.FileName;
            if (args.Length > 0 && args[0].StartsWith("--")) return Worker(args);
            if (Environment.OSVersion.Platform != PlatformID.Win32NT || IntPtr.Size != 8)
            {
                Console.Error.WriteLine("Unsupported host: Windows x64 is required.");
                return 3;
            }
            RunAllTests();
            return failures == 0 && inconclusive == 0 ? 0 : 1;
        }
        catch (Exception ex)
        {
            int code = ex is Win32Exception ? ((Win32Exception)ex).NativeErrorCode : 0;
            Console.Error.WriteLine("Job Object prototype error: " + ex.GetType().Name + ": " + ex.Message +
                (code == 0 ? "" : "; Win32=" + code));
            return 2;
        }
    }
}
