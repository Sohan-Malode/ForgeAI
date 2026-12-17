// Stage 3B.1 proof of concept only. This launcher is not integrated with ForgeAI.
// It creates a capability-free AppContainer, grants it read/execute access to one
// prototype directory, starts Python suspended with explicit stdio handles, verifies
// the child token, resumes it, waits, and restores the directory's original DACL.
using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;

internal static class AppContainerLauncher
{
    private const uint EXTENDED_STARTUPINFO_PRESENT = 0x00080000;
    private const uint CREATE_SUSPENDED = 0x00000004;
    private const uint CREATE_UNICODE_ENVIRONMENT = 0x00000400;
    private const uint STARTF_USESTDHANDLES = 0x00000100;
    private const int PROC_THREAD_ATTRIBUTE_HANDLE_LIST = 0x00020002;
    private const int PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES = 0x00020009;
    private const int TOKEN_QUERY = 0x0008;
    private const int TokenIsAppContainer = 29;
    private const int TokenCapabilities = 30;
    private const int TokenAppContainerSid = 31;
    private const uint DACL_SECURITY_INFORMATION = 0x00000004;
    private const uint SUB_CONTAINERS_AND_OBJECTS_INHERIT = 0x00000003;
    private const uint GENERIC_READ = 0x80000000;
    private const uint GENERIC_EXECUTE = 0x20000000;
    private const int GRANT_ACCESS = 1;
    private const int TRUSTEE_IS_SID = 0;
    private const int SE_FILE_OBJECT = 1;
    private const uint ERROR_ALREADY_EXISTS_HR = 0x800700B7;
    private const uint INFINITE = 0xFFFFFFFF;
    private const uint WAIT_OBJECT_0 = 0;
    private const uint WAIT_TIMEOUT = 258;
    private const uint HANDLE_FLAG_INHERIT = 0x00000001;
    private const int TIMEOUT_MS = 20000;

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

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    private struct STARTUPINFOEX
    {
        public STARTUPINFO StartupInfo;
        public IntPtr lpAttributeList;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct PROCESS_INFORMATION
    {
        public IntPtr hProcess, hThread;
        public uint dwProcessId, dwThreadId;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct SECURITY_CAPABILITIES
    {
        public IntPtr AppContainerSid;
        public IntPtr Capabilities;
        public uint CapabilityCount;
        public uint Reserved;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct TRUSTEE
    {
        public IntPtr pMultipleTrustee;
        public int MultipleTrusteeOperation;
        public int TrusteeForm;
        public int TrusteeType;
        public IntPtr ptstrName;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct EXPLICIT_ACCESS
    {
        public uint grfAccessPermissions;
        public int grfAccessMode;
        public uint grfInheritance;
        public TRUSTEE Trustee;
    }

    private sealed class AclSnapshot : IDisposable
    {
        private readonly string path;
        private readonly IntPtr descriptor;
        private readonly IntPtr originalDacl;
        private bool grantApplied;
        private bool restored;

        public AclSnapshot(string directory)
        {
            path = directory;
            IntPtr owner, group, sacl;
            uint error = GetNamedSecurityInfo(path, SE_FILE_OBJECT, DACL_SECURITY_INFORMATION,
                out owner, out group, out originalDacl, out sacl, out descriptor);
            if (error != 0) throw new Win32Exception((int)error, "Could not snapshot DACL for " + path + " (Win32 " + error + ")");
        }

        public void GrantReadExecute(IntPtr sid)
        {
            EXPLICIT_ACCESS access = new EXPLICIT_ACCESS();
            access.grfAccessPermissions = GENERIC_READ | GENERIC_EXECUTE;
            access.grfAccessMode = GRANT_ACCESS;
            access.grfInheritance = SUB_CONTAINERS_AND_OBJECTS_INHERIT;
            access.Trustee.pMultipleTrustee = IntPtr.Zero;
            access.Trustee.MultipleTrusteeOperation = 0;
            access.Trustee.TrusteeForm = TRUSTEE_IS_SID;
            access.Trustee.TrusteeType = 0;
            access.Trustee.ptstrName = sid;

            IntPtr newDacl;
            uint error = SetEntriesInAcl(1, ref access, originalDacl, out newDacl);
            if (error != 0) throw new Win32Exception((int)error, "Could not build AppContainer DACL (Win32 " + error + ")");
            try
            {
                error = SetNamedSecurityInfo(path, SE_FILE_OBJECT, DACL_SECURITY_INFORMATION,
                    IntPtr.Zero, IntPtr.Zero, newDacl, IntPtr.Zero);
                if (error != 0) throw new Win32Exception((int)error, "Could not grant AppContainer access to " + path + " (Win32 " + error + ")");
                grantApplied = true;
                Console.Error.WriteLine("TEST_DIRECTORY_ACL_GRANTED=1");
            }
            finally { LocalFree(newDacl); }
        }

        public void Restore()
        {
            if (restored) return;
            if (!grantApplied) { restored = true; return; }
            uint error = SetNamedSecurityInfo(path, SE_FILE_OBJECT, DACL_SECURITY_INFORMATION,
                IntPtr.Zero, IntPtr.Zero, originalDacl, IntPtr.Zero);
            if (error != 0) throw new Win32Exception((int)error, "Could not restore original DACL for " + path + " (Win32 " + error + ")");
            restored = true;
            Console.Error.WriteLine("TEST_DIRECTORY_ACL_RESTORED=1");
        }

        public void Dispose()
        {
            try { Restore(); }
            finally { if (descriptor != IntPtr.Zero) LocalFree(descriptor); }
        }
    }

    [DllImport("userenv.dll", CharSet = CharSet.Unicode, PreserveSig = true)]
    private static extern int CreateAppContainerProfile(string name, string displayName, string description,
        IntPtr capabilities, uint capabilityCount, out IntPtr sid);

    [DllImport("userenv.dll", CharSet = CharSet.Unicode, PreserveSig = true)]
    private static extern int DeriveAppContainerSidFromAppContainerName(string name, out IntPtr sid);

    [DllImport("userenv.dll", CharSet = CharSet.Unicode, PreserveSig = true)]
    private static extern int DeleteAppContainerProfile(string name);

    [DllImport("userenv.dll", CharSet = CharSet.Unicode, PreserveSig = true)]
    private static extern int GetAppContainerFolderPath(string appContainerSid, out IntPtr path);

    [DllImport("ole32.dll")]
    private static extern void CoTaskMemFree(IntPtr memory);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool InitializeProcThreadAttributeList(IntPtr list, int count, int flags, ref IntPtr size);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool UpdateProcThreadAttribute(IntPtr list, uint flags, IntPtr attribute,
        IntPtr value, IntPtr size, IntPtr previousValue, IntPtr returnSize);

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern bool CreateProcess(string applicationName, StringBuilder commandLine,
        IntPtr processAttributes, IntPtr threadAttributes, bool inheritHandles, uint creationFlags,
        IntPtr environment, string currentDirectory, ref STARTUPINFOEX startupInfo,
        out PROCESS_INFORMATION processInformation);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern uint ResumeThread(IntPtr thread);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern uint WaitForSingleObject(IntPtr handle, uint milliseconds);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool TerminateProcess(IntPtr process, uint exitCode);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool GetExitCodeProcess(IntPtr process, out uint exitCode);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern IntPtr GetStdHandle(int handle);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool GetHandleInformation(IntPtr handle, out uint flags);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool SetHandleInformation(IntPtr handle, uint mask, uint flags);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool CloseHandle(IntPtr handle);

    [DllImport("advapi32.dll", SetLastError = true)]
    private static extern bool OpenProcessToken(IntPtr process, int desiredAccess, out IntPtr token);

    [DllImport("advapi32.dll", SetLastError = true)]
    private static extern bool GetTokenInformation(IntPtr token, int informationClass, IntPtr information,
        int informationLength, out int returnLength);

    [DllImport("advapi32.dll", SetLastError = true)]
    private static extern bool IsValidSid(IntPtr sid);

    [DllImport("advapi32.dll", CharSet = CharSet.Unicode, SetLastError = true, EntryPoint = "ConvertSidToStringSidW")]
    private static extern bool ConvertSidToStringSid(IntPtr sid, out IntPtr stringSid);

    [DllImport("advapi32.dll", SetLastError = true)]
    private static extern bool EqualSid(IntPtr sid1, IntPtr sid2);

    [DllImport("advapi32.dll", CharSet = CharSet.Unicode, SetLastError = true, EntryPoint = "GetNamedSecurityInfoW")]
    private static extern uint GetNamedSecurityInfo(string objectName, int objectType, uint securityInfo,
        out IntPtr owner, out IntPtr group, out IntPtr dacl, out IntPtr sacl, out IntPtr securityDescriptor);

    [DllImport("advapi32.dll", SetLastError = true, EntryPoint = "SetEntriesInAclW")]
    private static extern uint SetEntriesInAcl(uint count, ref EXPLICIT_ACCESS entries, IntPtr oldAcl, out IntPtr newAcl);

    [DllImport("advapi32.dll", CharSet = CharSet.Unicode, SetLastError = true, EntryPoint = "SetNamedSecurityInfoW")]
    private static extern uint SetNamedSecurityInfo(string objectName, int objectType, uint securityInfo,
        IntPtr owner, IntPtr group, IntPtr dacl, IntPtr sacl);

    [DllImport("kernel32.dll", SetLastError = true, EntryPoint = "LocalFree")]
    private static extern IntPtr LocalFree(IntPtr memory);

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

    private static string SidText(IntPtr sid)
    {
        IntPtr text;
        if (!ConvertSidToStringSid(sid, out text)) throw new Win32Exception(Marshal.GetLastWin32Error());
        try { return Marshal.PtrToStringUni(text); }
        finally { LocalFree(text); }
    }

    private static void VerifyAppContainerToken(IntPtr process, IntPtr expectedSid)
    {
        IntPtr token;
        if (!OpenProcessToken(process, TOKEN_QUERY, out token)) throw new Win32Exception(Marshal.GetLastWin32Error(), "OpenProcessToken failed");
        try
        {
            IntPtr flag = Marshal.AllocHGlobal(sizeof(int));
            try
            {
                int returned;
                if (!GetTokenInformation(token, TokenIsAppContainer, flag, sizeof(int), out returned))
                    throw new Win32Exception(Marshal.GetLastWin32Error(), "Could not query TokenIsAppContainer");
                if (Marshal.ReadInt32(flag) != 1) throw new InvalidOperationException("Child token is not an AppContainer token");
            }
            finally { Marshal.FreeHGlobal(flag); }

            int capabilityBytes;
            GetTokenInformation(token, TokenCapabilities, IntPtr.Zero, 0, out capabilityBytes);
            int capabilityQueryError = Marshal.GetLastWin32Error();
            if (capabilityBytes < sizeof(int) || capabilityQueryError != 122)
                throw new Win32Exception(capabilityQueryError, "Could not size TokenCapabilities buffer");
            IntPtr capabilityInfo = Marshal.AllocHGlobal(capabilityBytes);
            try
            {
                if (!GetTokenInformation(token, TokenCapabilities, capabilityInfo, capabilityBytes, out capabilityBytes))
                    throw new Win32Exception(Marshal.GetLastWin32Error(), "Could not query TokenCapabilities");
                int capabilityCount = Marshal.ReadInt32(capabilityInfo);
                int groupOffset = IntPtr.Size;
                int groupSize = IntPtr.Size == 8 ? 16 : 8;
                List<string> capabilitySids = new List<string>();
                for (int i = 0; i < capabilityCount; i++)
                {
                    IntPtr capabilitySid = Marshal.ReadIntPtr(capabilityInfo, groupOffset + i * groupSize);
                    capabilitySids.Add(SidText(capabilitySid));
                }
                if (capabilityCount != 0)
                    throw new InvalidOperationException("AppContainer token unexpectedly contains capabilities: " + String.Join(",", capabilitySids.ToArray()));
                Console.Error.WriteLine("TOKEN_CAPABILITIES_VERIFIED=1; CAPABILITY_COUNT=0; CAPABILITY_SIDS=none");
            }
            finally { Marshal.FreeHGlobal(capabilityInfo); }

            int needed;
            GetTokenInformation(token, TokenAppContainerSid, IntPtr.Zero, 0, out needed);
            int firstError = Marshal.GetLastWin32Error();
            if (needed <= IntPtr.Size || firstError != 122) throw new Win32Exception(firstError, "Could not size TokenAppContainerSid buffer");
            IntPtr info = Marshal.AllocHGlobal(needed);
            try
            {
                if (!GetTokenInformation(token, TokenAppContainerSid, info, needed, out needed))
                    throw new Win32Exception(Marshal.GetLastWin32Error(), "Could not query TokenAppContainerSid");
                IntPtr actualSid = Marshal.ReadIntPtr(info);
                if (actualSid == IntPtr.Zero || !IsValidSid(actualSid) || !EqualSid(expectedSid, actualSid))
                    throw new InvalidOperationException("Child token AppContainer SID does not match the created profile");
                Console.Error.WriteLine("APPCONTAINER_VERIFIED=1; TOKEN_IS_APPCONTAINER=1; APP_CONTAINER_SID=" + SidText(actualSid));
            }
            finally { Marshal.FreeHGlobal(info); }
        }
        finally { CloseHandle(token); }
    }

    private static IntPtr BuildEnvironment(IntPtr appContainerSid)
    {
        string systemRoot = Environment.GetEnvironmentVariable("SystemRoot");
        if (String.IsNullOrEmpty(systemRoot)) throw new InvalidOperationException("SystemRoot is unavailable");
        IntPtr folderPointer;
        int hr = GetAppContainerFolderPath(SidText(appContainerSid), out folderPointer);
        if (hr != 0)
            throw new COMException("GetAppContainerFolderPath failed (HRESULT 0x" +
                unchecked((uint)hr).ToString("X8") + ")", hr);
        string appContainerFolder;
        try { appContainerFolder = Marshal.PtrToStringUni(folderPointer); }
        finally { CoTaskMemFree(folderPointer); }

        // CreateProcess replaces the caller environment when lpEnvironment is
        // non-null. Supply the AppContainer's documented profile paths so its
        // initialization does not depend on ambient host environment variables.
        // StringToHGlobalUni appends the second NUL required by the block format.
        string temp = Path.Combine(appContainerFolder, "Temp");
        string block = "LOCALAPPDATA=" + appContainerFolder + "\0SystemRoot=" + systemRoot +
            "\0TEMP=" + temp + "\0TMP=" + temp + "\0";
        IntPtr memory = Marshal.StringToHGlobalUni(block);
        return memory;
    }

    private static int Run(string[] args)
    {
        if (args.Length != 4)
        {
            Console.Error.WriteLine("Usage: AppContainerLauncher.exe <python.exe> <test.py> <allowed-dir> <denied-file>");
            return 64;
        }
        string python = Path.GetFullPath(args[0]);
        string script = Path.GetFullPath(args[1]);
        string allowedDir = Path.GetFullPath(args[2]);
        string deniedFile = Path.GetFullPath(args[3]);
        if (!File.Exists(python) || !File.Exists(script) || !Directory.Exists(allowedDir) || !File.Exists(deniedFile))
            throw new FileNotFoundException("One or more prototype paths do not exist");

        string profileName = "ForgeAIStage3B1" + Guid.NewGuid().ToString("N");
        IntPtr appContainerSid = IntPtr.Zero;
        bool profileCreated = false;
        AclSnapshot acl = null;
        PROCESS_INFORMATION processInfo = new PROCESS_INFORMATION();
        bool processStarted = false;
        IntPtr attributeList = IntPtr.Zero;
        IntPtr environment = IntPtr.Zero;
        IntPtr securityCapabilities = IntPtr.Zero;
        IntPtr handleList = IntPtr.Zero;
        List<IntPtr> stdHandles = new List<IntPtr>();
        Dictionary<IntPtr, uint> originalHandleFlags = new Dictionary<IntPtr, uint>();
        int exitCode = 1;

        try
        {
            int hr = CreateAppContainerProfile(profileName, profileName, "Temporary ForgeAI AppContainer feasibility test",
                IntPtr.Zero, 0, out appContainerSid);
            if (hr == 0) profileCreated = true;
            else if (unchecked((uint)hr) == ERROR_ALREADY_EXISTS_HR)
            {
                hr = DeriveAppContainerSidFromAppContainerName(profileName, out appContainerSid);
                if (hr != 0)
                    throw new COMException("DeriveAppContainerSidFromAppContainerName failed (HRESULT 0x" +
                        unchecked((uint)hr).ToString("X8") + ")", hr);
            }
            else
            {
                throw new COMException("CreateAppContainerProfile failed (HRESULT 0x" +
                    unchecked((uint)hr).ToString("X8") + "); profile creation is required and no fallback is allowed", hr);
            }
            Console.Error.WriteLine("PROFILE_STATUS=" + (profileCreated ? "CREATED" : "REUSED"));

            if (appContainerSid == IntPtr.Zero || !IsValidSid(appContainerSid))
                throw new InvalidOperationException("Windows did not return a valid AppContainer SID");

            acl = new AclSnapshot(allowedDir);
            acl.GrantReadExecute(appContainerSid);

            IntPtr stdin = GetStdHandle(-10);
            IntPtr stdout = GetStdHandle(-11);
            IntPtr stderr = GetStdHandle(-12);
            IntPtr[] standard = new IntPtr[] { stdin, stdout, stderr };
            for (int i = 0; i < standard.Length; i++)
            {
                IntPtr h = standard[i];
                if (h == IntPtr.Zero || h == new IntPtr(-1)) throw new InvalidOperationException("Launcher requires inherited stdin/stdout/stderr handles");
                uint flags;
                if (!GetHandleInformation(h, out flags)) throw new Win32Exception(Marshal.GetLastWin32Error(), "Invalid standard handle");
                originalHandleFlags[h] = flags;
                if (!SetHandleInformation(h, HANDLE_FLAG_INHERIT, HANDLE_FLAG_INHERIT))
                    throw new Win32Exception(Marshal.GetLastWin32Error(), "Could not enable explicit standard-handle inheritance");
                if (!stdHandles.Contains(h)) stdHandles.Add(h);
            }

            IntPtr attributeBytes = IntPtr.Zero;
            InitializeProcThreadAttributeList(IntPtr.Zero, 2, 0, ref attributeBytes);
            if (attributeBytes == IntPtr.Zero) throw new InvalidOperationException("Could not size process attribute list");
            attributeList = Marshal.AllocHGlobal(attributeBytes);
            if (!InitializeProcThreadAttributeList(attributeList, 2, 0, ref attributeBytes))
                throw new Win32Exception(Marshal.GetLastWin32Error(), "InitializeProcThreadAttributeList failed");

            SECURITY_CAPABILITIES sc = new SECURITY_CAPABILITIES();
            sc.AppContainerSid = appContainerSid;
            sc.Capabilities = IntPtr.Zero;
            sc.CapabilityCount = 0;
            sc.Reserved = 0;
            securityCapabilities = Marshal.AllocHGlobal(Marshal.SizeOf(typeof(SECURITY_CAPABILITIES)));
            Marshal.StructureToPtr(sc, securityCapabilities, false);
            if (!UpdateProcThreadAttribute(attributeList, 0, new IntPtr(PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES),
                securityCapabilities, new IntPtr(Marshal.SizeOf(typeof(SECURITY_CAPABILITIES))), IntPtr.Zero, IntPtr.Zero))
                throw new Win32Exception(Marshal.GetLastWin32Error(), "Could not set AppContainer process attribute");

            handleList = Marshal.AllocHGlobal(stdHandles.Count * IntPtr.Size);
            for (int i = 0; i < stdHandles.Count; i++) Marshal.WriteIntPtr(handleList, i * IntPtr.Size, stdHandles[i]);
            if (!UpdateProcThreadAttribute(attributeList, 0, new IntPtr(PROC_THREAD_ATTRIBUTE_HANDLE_LIST),
                handleList, new IntPtr(stdHandles.Count * IntPtr.Size), IntPtr.Zero, IntPtr.Zero))
                throw new Win32Exception(Marshal.GetLastWin32Error(), "Could not set explicit inherited handle list");

            STARTUPINFOEX startup = new STARTUPINFOEX();
            startup.StartupInfo.cb = Marshal.SizeOf(typeof(STARTUPINFOEX));
            startup.StartupInfo.dwFlags = STARTF_USESTDHANDLES;
            startup.StartupInfo.hStdInput = stdin;
            startup.StartupInfo.hStdOutput = stdout;
            startup.StartupInfo.hStdError = stderr;
            startup.lpAttributeList = attributeList;
            environment = BuildEnvironment(appContainerSid);

            string command = Quote(python) + " -I -S -B " + Quote(script) + " " + Quote(deniedFile);
            StringBuilder mutableCommand = new StringBuilder(command);
            if (!CreateProcess(python, mutableCommand, IntPtr.Zero, IntPtr.Zero, true,
                EXTENDED_STARTUPINFO_PRESENT | CREATE_SUSPENDED | CREATE_UNICODE_ENVIRONMENT,
                environment, allowedDir, ref startup, out processInfo))
            {
                int createError = Marshal.GetLastWin32Error();
                throw new Win32Exception(createError, "CreateProcess(AppContainer) failed (Win32 " + createError + ")");
            }
            processStarted = true;

            VerifyAppContainerToken(processInfo.hProcess, appContainerSid);
            uint previousSuspendCount = ResumeThread(processInfo.hThread);
            if (previousSuspendCount == 0xFFFFFFFF) throw new Win32Exception(Marshal.GetLastWin32Error(), "ResumeThread failed");

            uint wait = WaitForSingleObject(processInfo.hProcess, TIMEOUT_MS);
            if (wait == WAIT_TIMEOUT)
            {
                TerminateProcess(processInfo.hProcess, 124);
                WaitForSingleObject(processInfo.hProcess, INFINITE);
                Console.Error.WriteLine("Python child exceeded the prototype's 20 second limit");
                return 124;
            }
            if (wait != WAIT_OBJECT_0) throw new Win32Exception(Marshal.GetLastWin32Error(), "WaitForSingleObject failed");
            uint childExit;
            if (!GetExitCodeProcess(processInfo.hProcess, out childExit)) throw new Win32Exception(Marshal.GetLastWin32Error(), "GetExitCodeProcess failed");
            exitCode = unchecked((int)childExit);
            return exitCode;
        }
        finally
        {
            if (processStarted && processInfo.hProcess != IntPtr.Zero)
            {
                uint wait = WaitForSingleObject(processInfo.hProcess, 0);
                if (wait != WAIT_OBJECT_0)
                {
                    TerminateProcess(processInfo.hProcess, 125);
                    WaitForSingleObject(processInfo.hProcess, INFINITE);
                }
            }
            if (processInfo.hThread != IntPtr.Zero) CloseHandle(processInfo.hThread);
            if (processInfo.hProcess != IntPtr.Zero) CloseHandle(processInfo.hProcess);
            foreach (KeyValuePair<IntPtr, uint> item in originalHandleFlags)
                SetHandleInformation(item.Key, HANDLE_FLAG_INHERIT, item.Value & HANDLE_FLAG_INHERIT);
            if (attributeList != IntPtr.Zero)
            {
                DeleteProcThreadAttributeList(attributeList);
                Marshal.FreeHGlobal(attributeList);
            }
            if (securityCapabilities != IntPtr.Zero) Marshal.FreeHGlobal(securityCapabilities);
            if (handleList != IntPtr.Zero) Marshal.FreeHGlobal(handleList);
            if (environment != IntPtr.Zero) Marshal.FreeHGlobal(environment);
            if (acl != null) acl.Dispose();
            if (profileCreated)
            {
                int deleteHr = DeleteAppContainerProfile(profileName);
                if (deleteHr != 0) Console.Error.WriteLine("WARNING: DeleteAppContainerProfile failed: HRESULT 0x" + unchecked((uint)deleteHr).ToString("X8"));
                else Console.Error.WriteLine("PROFILE_DELETED=1");
            }
            if (appContainerSid != IntPtr.Zero) LocalFree(appContainerSid);
        }
    }

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern void DeleteProcThreadAttributeList(IntPtr list);

    public static int Main(string[] args)
    {
        try { return Run(args); }
        catch (Exception ex)
        {
            Console.Error.WriteLine("AppContainer launcher error: " + ex.GetType().Name + ": " + ex.Message);
            return 70;
        }
    }
}
