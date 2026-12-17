// Stage B.1 standalone native lifecycle prototype. Test fixtures only; not production integrated.
using System;
using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Runtime.InteropServices;
using System.Security;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using Microsoft.Win32;
using Microsoft.Win32.SafeHandles;
using ForgeAISandboxStageC1;

internal static class StageBNativeLauncher
{
    const uint CREATE_SUSPENDED=4, EXTENDED_STARTUPINFO_PRESENT=0x80000, CREATE_UNICODE_ENVIRONMENT=0x400;
    const uint JOB_KILL=0x2000, JOB_ACTIVE=8, JOB_MEMORY=0x200, CPU_ENABLE=1, CPU_HARDCAP=4;
    const int ATTR_HANDLES=0x20002, ATTR_CAPS=0x20009, TOKEN_QUERY=8, T_IS_AC=29, T_CAPS=30, T_ACSID=31;
    const int J_EXT=9, J_CPU=15, J_ACCOUNT=1, SE_FILE=1, DACL=4, GRANT=1, SID_TRUSTEE=0;
    const uint INHERIT=3, WAIT_OBJECT=0, WAIT_TIMEOUT=258, ERROR_BUFFER=122;
    enum LifecycleState { CREATED, PREPARING, STARTING, VERIFYING, RUNNING, TERMINATING, CLEANING, COMPLETED, FAILED, CLEANUP_PENDING }
    sealed class Lifecycle
    {
        public LifecycleState State { get; private set; }
        public Lifecycle() { State = LifecycleState.CREATED; Log(); }
        public void Move(LifecycleState next)
        {
            bool valid =
                (State == LifecycleState.CREATED && next == LifecycleState.PREPARING) ||
                (State == LifecycleState.PREPARING && (next == LifecycleState.STARTING || next == LifecycleState.FAILED || next == LifecycleState.CLEANING)) ||
                (State == LifecycleState.STARTING && (next == LifecycleState.VERIFYING || next == LifecycleState.TERMINATING || next == LifecycleState.FAILED)) ||
                (State == LifecycleState.VERIFYING && (next == LifecycleState.RUNNING || next == LifecycleState.TERMINATING || next == LifecycleState.FAILED)) ||
                (State == LifecycleState.RUNNING && (next == LifecycleState.TERMINATING || next == LifecycleState.CLEANING)) ||
                (State == LifecycleState.TERMINATING && (next == LifecycleState.CLEANING || next == LifecycleState.FAILED || next == LifecycleState.CLEANUP_PENDING)) ||
                (State == LifecycleState.FAILED && (next == LifecycleState.CLEANING || next == LifecycleState.CLEANUP_PENDING)) ||
                (State == LifecycleState.CLEANING && (next == LifecycleState.COMPLETED || next == LifecycleState.CLEANUP_PENDING)) ||
                (State == LifecycleState.CLEANUP_PENDING && next == LifecycleState.CLEANING);
            if (!valid) throw new InvalidOperationException("Invalid lifecycle transition " + State + " -> " + next);
            State = next; Log();
        }
        void Log() { Console.WriteLine("LIFECYCLE_STATE=" + State); }
    }
    [StructLayout(LayoutKind.Sequential, CharSet=CharSet.Unicode)] struct SI { public int cb; public string reserved,desktop,title; public uint x,y,xs,ys,xc,yc,fill,flags; public ushort show,reserved2; public IntPtr reservedPtr,input,output,error; }
    [StructLayout(LayoutKind.Sequential, CharSet=CharSet.Unicode)] struct SIX { public SI si; public IntPtr attrs; }
    [StructLayout(LayoutKind.Sequential)] struct PI { public IntPtr process,thread; public uint pid,tid; }
    [StructLayout(LayoutKind.Sequential)] struct SA { public int size; public IntPtr descriptor; public bool inherit; }
    [StructLayout(LayoutKind.Sequential)] struct CAPS { public IntPtr sid,list; public uint count,reserved; }
    [StructLayout(LayoutKind.Sequential)] struct TRUSTEE { public IntPtr multiple; public int op,form,type; public IntPtr name; }
    [StructLayout(LayoutKind.Sequential)] struct EA { public uint permissions; public int mode; public uint inheritance; public TRUSTEE trustee; }
    [StructLayout(LayoutKind.Sequential)] struct BASIC { public long processTime,jobTime; public uint flags; public UIntPtr min,max; public uint active; public UIntPtr affinity; public uint priority,scheduling; }
    [StructLayout(LayoutKind.Sequential)] struct IO { public ulong a,b,c,d,e,f; }
    [StructLayout(LayoutKind.Sequential)] struct EXT { public BASIC basic; public IO io; public UIntPtr processMem,jobMem,peakProcess,peakJob; }
    [StructLayout(LayoutKind.Sequential)] struct ACCOUNTING { public long user,kernel,periodUser,periodKernel; public uint faults,total,active,terminated; }
    [StructLayout(LayoutKind.Sequential)] struct CPU { public uint flags,rate; }
    [StructLayout(LayoutKind.Sequential)] struct FT { public uint low,high; }
    [StructLayout(LayoutKind.Sequential, CharSet=CharSet.Unicode)] struct OSV { public uint size,major,minor,build,platform; [MarshalAs(UnmanagedType.ByValTStr,SizeConst=128)] public string service; public ushort a,b,c; public byte product,reserved; }
    [DllImport("kernel32",CharSet=CharSet.Unicode,SetLastError=true,EntryPoint="CreateJobObjectW")] static extern IntPtr CreateJobObject(IntPtr a,string n);
    [DllImport("kernel32",SetLastError=true)] static extern bool SetInformationJobObject(IntPtr j,int c,IntPtr p,uint n);
    [DllImport("kernel32",SetLastError=true)] static extern bool QueryInformationJobObject(IntPtr j,int c,IntPtr p,uint n,out uint got);
    [DllImport("kernel32",SetLastError=true)] static extern bool AssignProcessToJobObject(IntPtr j,IntPtr p);
    [DllImport("kernel32",SetLastError=true)] static extern bool IsProcessInJob(IntPtr p,IntPtr j,out bool yes);
    [DllImport("kernel32",CharSet=CharSet.Unicode,SetLastError=true,EntryPoint="CreateProcessW")] static extern bool CreateProcess(string app,StringBuilder cmd,IntPtr pa,IntPtr ta,bool inherit,uint flags,IntPtr env,string cwd,ref SIX si,out PI pi);
    [DllImport("kernel32",SetLastError=true)] static extern uint ResumeThread(IntPtr h);
    [DllImport("kernel32",SetLastError=true)] static extern bool TerminateJobObject(IntPtr j,uint code);
    [DllImport("kernel32",SetLastError=true)] static extern bool TerminateProcess(IntPtr p,uint code);
    [DllImport("kernel32",SetLastError=true)] static extern uint WaitForSingleObject(IntPtr h,uint ms);
    [DllImport("kernel32",SetLastError=true)] static extern bool GetExitCodeProcess(IntPtr h,out uint code);
    [DllImport("kernel32",SetLastError=true)] static extern bool GetProcessTimes(IntPtr h,out FT creation,out FT exit,out FT kernel,out FT user);
    [DllImport("kernel32",SetLastError=true)] static extern IntPtr OpenProcess(uint access,bool inherit,uint pid);
    [DllImport("kernel32",SetLastError=true)] static extern bool CloseHandle(IntPtr h);
    [DllImport("kernel32",SetLastError=true)] static extern IntPtr GetCurrentProcess();
    [DllImport("kernel32",SetLastError=true)] static extern bool CreatePipe(out IntPtr r,out IntPtr w,ref SA a,uint n);
    [DllImport("kernel32",SetLastError=true)] static extern bool SetHandleInformation(IntPtr h,uint mask,uint flags);
    [DllImport("kernel32",SetLastError=true)] static extern bool InitializeProcThreadAttributeList(IntPtr p,int count,int flags,ref IntPtr size);
    [DllImport("kernel32",SetLastError=true)] static extern bool UpdateProcThreadAttribute(IntPtr p,uint f,IntPtr attr,IntPtr value,IntPtr size,IntPtr prev,IntPtr ret);
    [DllImport("kernel32",SetLastError=true)] static extern void DeleteProcThreadAttributeList(IntPtr p);
    [DllImport("userenv",CharSet=CharSet.Unicode,PreserveSig=true)] static extern int CreateAppContainerProfile(string n,string d,string desc,IntPtr caps,uint count,out IntPtr sid);
    [DllImport("userenv",CharSet=CharSet.Unicode,PreserveSig=true)] static extern int DeleteAppContainerProfile(string n);
    [DllImport("userenv",CharSet=CharSet.Unicode,PreserveSig=true)] static extern int GetAppContainerFolderPath(string sid,out IntPtr path);
    [DllImport("ole32")] static extern void CoTaskMemFree(IntPtr p);
    [DllImport("advapi32",SetLastError=true)] static extern bool OpenProcessToken(IntPtr p,int access,out IntPtr token);
    [DllImport("advapi32",SetLastError=true)] static extern bool GetTokenInformation(IntPtr t,int c,IntPtr b,int n,out int got);
    [DllImport("advapi32",SetLastError=true)] static extern bool IsValidSid(IntPtr p);
    [DllImport("advapi32",SetLastError=true)] static extern bool EqualSid(IntPtr a,IntPtr b);
    [DllImport("advapi32",SetLastError=true)] static extern IntPtr GetSidSubAuthorityCount(IntPtr sid);
    [DllImport("advapi32",SetLastError=true)] static extern IntPtr GetSidSubAuthority(IntPtr sid,uint index);
    [DllImport("advapi32",CharSet=CharSet.Unicode,SetLastError=true,EntryPoint="ConvertSidToStringSidW")] static extern bool ConvertSidToStringSid(IntPtr p,out IntPtr s);
    [DllImport("advapi32",CharSet=CharSet.Unicode,SetLastError=true,EntryPoint="GetNamedSecurityInfoW")] static extern uint GetNamedSecurityInfo(string p,int t,uint f,out IntPtr o,out IntPtr g,out IntPtr d,out IntPtr s,out IntPtr desc);
    [DllImport("advapi32",SetLastError=true,EntryPoint="SetEntriesInAclW")] static extern uint SetEntriesInAcl(uint n,ref EA e,IntPtr old,out IntPtr acl);
    [DllImport("advapi32",CharSet=CharSet.Unicode,SetLastError=true,EntryPoint="SetNamedSecurityInfoW")] static extern uint SetNamedSecurityInfo(string p,int t,uint f,IntPtr o,IntPtr g,IntPtr d,IntPtr s);
    [DllImport("kernel32",SetLastError=true,EntryPoint="LocalFree")] static extern IntPtr LocalFree(IntPtr p);
    [DllImport("ntdll",CharSet=CharSet.Unicode)] static extern int RtlGetVersion(ref OSV v);

    static Exception W(string op){int e=Marshal.GetLastWin32Error();return new Win32Exception(e,op+" failed; Win32="+e);}
    static string Q(string s){return "\""+s.Replace("\"","\\\"")+"\"";}
    static string sidText(IntPtr sid){IntPtr p;if(!ConvertSidToStringSid(sid,out p))throw W("ConvertSidToStringSid");try{return Marshal.PtrToStringUni(p);}finally{LocalFree(p);}}
    static string CurrentAccountDiagnostic(){try{using(System.Security.Principal.WindowsIdentity id=System.Security.Principal.WindowsIdentity.GetCurrent())return id.Name;}catch(Exception e){return "UNAVAILABLE:"+e.GetType().Name;}}
    static string CurrentIntegrityDiagnostic(){IntPtr token=IntPtr.Zero,buffer=IntPtr.Zero;try{if(!OpenProcessToken(GetCurrentProcess(),TOKEN_QUERY,out token))throw W("OpenProcessToken(integrity diagnostic)");int needed;GetTokenInformation(token,25,IntPtr.Zero,0,out needed);int err=Marshal.GetLastWin32Error();if(err!=ERROR_BUFFER||needed<IntPtr.Size)throw new Win32Exception(err,"TokenIntegrityLevel size query Win32="+err);buffer=Marshal.AllocHGlobal(needed);if(!GetTokenInformation(token,25,buffer,needed,out needed))throw W("GetTokenInformation(TokenIntegrityLevel)");IntPtr sid=Marshal.ReadIntPtr(buffer);if(sid==IntPtr.Zero||!IsValidSid(sid))throw new SecurityException("Invalid TokenIntegrityLevel SID");IntPtr countPtr=GetSidSubAuthorityCount(sid);if(countPtr==IntPtr.Zero)throw W("GetSidSubAuthorityCount");byte count=Marshal.ReadByte(countPtr);if(count==0)throw new SecurityException("Token integrity SID has no subauthorities");IntPtr ridPtr=GetSidSubAuthority(sid,(uint)(count-1));if(ridPtr==IntPtr.Zero)throw W("GetSidSubAuthority");uint rid=unchecked((uint)Marshal.ReadInt32(ridPtr));string level=rid<0x1000?"Untrusted":rid<0x2000?"Low":rid<0x3000?"Medium":rid<0x4000?"High":rid<0x5000?"System":"Protected";return level+"(RID=0x"+rid.ToString("X4")+")";}catch(Exception e){return "UNAVAILABLE:"+e.GetType().Name+":"+e.Message;}finally{if(buffer!=IntPtr.Zero)Marshal.FreeHGlobal(buffer);if(token!=IntPtr.Zero)CloseHandle(token);}}
    sealed class ProfileArtifactCheck{public bool Complete=true,MappingExists,PackageDirectoryExists;public string MappingSid="none",PackagePath="";public string Result{get{return !Complete?"INCOMPLETE":MappingExists||PackageDirectoryExists?"FOUND":"NONE";}}}
    static ProfileArtifactCheck InspectProfileArtifactsReadOnly(string exactName){ProfileArtifactCheck result=new ProfileArtifactCheck();try{using(RegistryKey mappings=Registry.CurrentUser.OpenSubKey(@"Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppContainer\Mappings",false)){if(mappings!=null){foreach(string sid in mappings.GetSubKeyNames()){try{using(RegistryKey entry=mappings.OpenSubKey(sid,false)){if(entry==null){result.Complete=false;continue;}string moniker=Convert.ToString(entry.GetValue("Moniker",null));string display=Convert.ToString(entry.GetValue("DisplayName",null));if(String.Equals(moniker,exactName,StringComparison.OrdinalIgnoreCase)||String.Equals(display,exactName,StringComparison.OrdinalIgnoreCase)){result.MappingExists=true;result.MappingSid=sid;break;}}}catch(Exception){result.Complete=false;}}}}}catch(Exception){result.Complete=false;}
        try{string packages=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"Packages");foreach(string dir in Directory.GetDirectories(packages)){if(String.Equals(Path.GetFileName(dir),exactName,StringComparison.OrdinalIgnoreCase)){result.PackageDirectoryExists=true;result.PackagePath=dir;break;}}}catch(DirectoryNotFoundException){}catch(Exception){result.Complete=false;}
        if(String.IsNullOrEmpty(result.PackagePath))result.PackagePath=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"Packages",exactName.ToLowerInvariant());return result;}
    static void ReportProfileCreateFailure(string exactName,int hr){uint code=unchecked((uint)hr);ProfileArtifactCheck check=InspectProfileArtifactsReadOnly(exactName);Console.Error.WriteLine("PROFILE_CREATE_FAILURE API=userenv.dll!CreateAppContainerProfile PROFILE_NAME="+exactName+" HRESULT=0x"+code.ToString("X8"));Console.Error.WriteLine("PROFILE_ARTIFACT_CHECK RESULT="+check.Result+" MAPPING="+(check.MappingExists?"FOUND":"ABSENT")+" MAPPING_SID="+check.MappingSid+" PACKAGE_DIRECTORY="+(check.PackageDirectoryExists?"FOUND":"ABSENT")+" PACKAGE_PATH="+check.PackagePath+" READ_ONLY=1");if(check.MappingExists||check.PackageDirectoryExists||!check.Complete){Console.Error.WriteLine("CLEANUP_PENDING=1;profile="+exactName+";artifact_check="+check.Result+";preserve profile and package directory;no automatic action");Console.Error.WriteLine("LIFECYCLE_STATE=CLEANUP_PENDING");}else{Console.Error.WriteLine("PROFILE_CREATE_DENIAL_UNRESOLVED=1;no exact-name mapping or package directory found;underlying E_ACCESSDENIED cause remains unresolved");Console.Error.WriteLine("LIFECYCLE_STATE=FAILED");}}
    sealed class Acl:IDisposable
    {
        readonly string path; IntPtr desc,dacl; bool changed,restored;
        public Acl(string p){path=p;IntPtr o,g,s;uint e=GetNamedSecurityInfo(p,SE_FILE,DACL,out o,out g,out dacl,out s,out desc);if(e!=0)throw new Win32Exception((int)e,"GetNamedSecurityInfo "+p+" Win32="+e);}
        public string PathName { get { return path; } }
        public void Grant(IntPtr sid,bool dir,uint access){EA a=new EA{permissions=access,mode=GRANT,inheritance=dir?INHERIT:0};a.trustee.form=SID_TRUSTEE;a.trustee.name=sid;IntPtr n;uint e=SetEntriesInAcl(1,ref a,dacl,out n);if(e!=0)throw new Win32Exception((int)e,"SetEntriesInAcl Win32="+e);try{e=SetNamedSecurityInfo(path,SE_FILE,DACL,IntPtr.Zero,IntPtr.Zero,n,IntPtr.Zero);if(e!=0)throw new Win32Exception((int)e,"SetNamedSecurityInfo Win32="+e);changed=true;}finally{LocalFree(n);}}
        public void Restore(){if(restored)return;if(changed){if(injectCleanupFailureOnce&&cleanupInjectionArmed){injectCleanupFailureOnce=false;cleanupInjectionArmed=false;throw new Win32Exception(5,"Injected ACL restore failure; Win32=5");}uint e=SetNamedSecurityInfo(path,SE_FILE,DACL,IntPtr.Zero,IntPtr.Zero,dacl,IntPtr.Zero);if(e!=0)throw new Win32Exception((int)e,"ACL restore Win32="+e);}restored=true;}
        public void Dispose(){Restore();if(desc!=IntPtr.Zero){LocalFree(desc);desc=IntPtr.Zero;}}
    }    sealed class Pipes:IDisposable { public IntPtr ci,pi,po,co,pe,ce; public StreamWriter input; public StreamReader output,error; public bool HandlesClosed=true;
      public Pipes(){SA a=new SA{size=Marshal.SizeOf(typeof(SA)),inherit=true};if(!CreatePipe(out ci,out pi,ref a,0)||!CreatePipe(out po,out co,ref a,0)||!CreatePipe(out pe,out ce,ref a,0))throw W("CreatePipe");if(!SetHandleInformation(pi,1,0)||!SetHandleInformation(po,1,0)||!SetHandleInformation(pe,1,0))throw W("SetHandleInformation");input=new StreamWriter(new FileStream(new SafeFileHandle(pi,false),FileAccess.Write),new UTF8Encoding(false)){AutoFlush=true};output=new StreamReader(new FileStream(new SafeFileHandle(po,false),FileAccess.Read),Encoding.UTF8);error=new StreamReader(new FileStream(new SafeFileHandle(pe,false),FileAccess.Read),Encoding.UTF8);}
      public IntPtr[] ChildHandles{get{return new[]{ci,co,ce};}} public void CloseChild(){if(ci!=IntPtr.Zero){if(!CloseHandle(ci))HandlesClosed=false;ci=IntPtr.Zero;}if(co!=IntPtr.Zero){if(!CloseHandle(co))HandlesClosed=false;co=IntPtr.Zero;}if(ce!=IntPtr.Zero){if(!CloseHandle(ce))HandlesClosed=false;ce=IntPtr.Zero;}}
      public void Dispose(){try{input.Dispose();}catch{HandlesClosed=false;}try{output.Dispose();}catch{HandlesClosed=false;}try{error.Dispose();}catch{HandlesClosed=false;}CloseChild();if(pi!=IntPtr.Zero){if(!CloseHandle(pi))HandlesClosed=false;pi=IntPtr.Zero;}if(po!=IntPtr.Zero){if(!CloseHandle(po))HandlesClosed=false;po=IntPtr.Zero;}if(pe!=IntPtr.Zero){if(!CloseHandle(pe))HandlesClosed=false;pe=IntPtr.Zero;}Console.WriteLine("PIPE_HANDLES_CLOSED="+HandlesClosed);} }
    sealed class Job:IDisposable { public IntPtr h; public uint active; public ulong memory; public uint rate; public Job(uint a,ulong m,uint r,bool injectConfig=false){if(a<1||a>8)throw new ArgumentOutOfRangeException("activeProcessLimit");if(m<64UL*1024*1024||m>1024UL*1024*1024)throw new ArgumentOutOfRangeException("jobMemoryLimit");if(r<100||r>10000)throw new ArgumentOutOfRangeException("cpuRate");active=a;memory=m;rate=r;h=CreateJobObject(IntPtr.Zero,null);if(h==IntPtr.Zero)throw W("CreateJobObjectW");try{EXT x=new EXT();x.basic.flags=JOB_KILL|JOB_ACTIVE|JOB_MEMORY;x.basic.active=a;x.jobMem=new UIntPtr(m);Set(h,J_EXT,x);Set(h,J_CPU,new CPU{flags=CPU_ENABLE|CPU_HARDCAP,rate=injectConfig?0:r});if(injectConfig)throw new InvalidOperationException("Injected invalid CPU limit was unexpectedly accepted");Verify();}catch{bool closed=CloseHandle(h);if(!closed)testFailures++;Console.WriteLine("FAILED_JOB_HANDLE_CLOSED="+closed);h=IntPtr.Zero;throw;}}
      static void Set<T>(IntPtr h,int c,T x)where T:struct{int n=Marshal.SizeOf(typeof(T));IntPtr p=Marshal.AllocHGlobal(n);try{Marshal.StructureToPtr(x,p,false);if(!SetInformationJobObject(h,c,p,(uint)n))throw W("SetInformationJobObject("+c+")");}finally{Marshal.FreeHGlobal(p);}}
      T Query<T>(int c)where T:struct{int n=Marshal.SizeOf(typeof(T));IntPtr p=Marshal.AllocHGlobal(n);try{uint got;if(!QueryInformationJobObject(h,c,p,(uint)n,out got))throw W("QueryInformationJobObject("+c+")");return (T)Marshal.PtrToStructure(p,typeof(T));}finally{Marshal.FreeHGlobal(p);}}
      public void Verify(){EXT x=Query<EXT>(J_EXT);CPU c=Query<CPU>(J_CPU);if((x.basic.flags&(JOB_KILL|JOB_ACTIVE|JOB_MEMORY))!=(JOB_KILL|JOB_ACTIVE|JOB_MEMORY)||x.basic.active!=active||x.jobMem.ToUInt64()!=memory||c.rate!=rate)throw new SecurityException("Job limit query mismatch");Console.WriteLine("JOB_LIMITS_VERIFIED active="+active+" memory="+memory+" cpuRate="+rate+"/10000 killOnClose=1");}
      public void Kill(){if(lifecycle!=null&&lifecycle.State==LifecycleState.RUNNING)lifecycle.Move(LifecycleState.TERMINATING);if(!TerminateJobObject(h,124))throw W("TerminateJobObject");}
      public bool WaitEmpty(int ms){Stopwatch sw=Stopwatch.StartNew();while(sw.ElapsedMilliseconds<ms){if(Query<ACCOUNTING>(J_ACCOUNT).active==0)return true;System.Threading.Thread.Sleep(25);}return Query<ACCOUNTING>(J_ACCOUNT).active==0;}
      public void Dispose(){if(h==IntPtr.Zero)return;bool empty=false;try{empty=Query<ACCOUNTING>(J_ACCOUNT).active==0;if(!empty){Console.Error.WriteLine("JOB_ACTIVE_AT_CLEANUP=1;TerminateJobObject requested");try{Kill();}catch(Exception e){cleanupPending=true;Console.Error.WriteLine("JOB_TERMINATION_FAILED="+e.Message);}if(!cleanupPending)empty=WaitEmpty(10000);}}catch(Exception e){cleanupPending=true;Console.Error.WriteLine("JOB_EMPTY_VERIFICATION_FAILED="+e.Message);}if(!empty){cleanupPending=true;Console.Error.WriteLine("CLEANUP_PENDING=1;job not proven empty; retaining Job handle and all ACL/profile/staging resources");if(lifecycle!=null&&lifecycle.State!=LifecycleState.CLEANUP_PENDING){try{lifecycle.Move(LifecycleState.CLEANUP_PENDING);}catch{}}return;}if(!CloseHandle(h)){cleanupPending=true;Console.Error.WriteLine("CLEANUP_PENDING=1;JOB_CLOSE_WIN32="+Marshal.GetLastWin32Error());return;}h=IntPtr.Zero;Console.WriteLine("JOB_EMPTY_VERIFIED=1;JOB_HANDLE_CLOSED=1");if(lifecycle!=null){if(lifecycle.State==LifecycleState.RUNNING||lifecycle.State==LifecycleState.FAILED||lifecycle.State==LifecycleState.TERMINATING)lifecycle.Move(LifecycleState.CLEANING);if(lifecycle.State==LifecycleState.CLEANING)lifecycle.Move(cleanupPending?LifecycleState.CLEANUP_PENDING:LifecycleState.COMPLETED);}} }
    static IntPtr appSid; static string profile,python,script,work,allowed,denied,scratch,markerPath,exePath,scriptSha256; static int testFailures,networkPasses,networkFailures,inconclusive,resumeCount,lastFailureWin32; static bool lastFailureStopped,lastFailureHandlesClosed,holdAfterTree,cleanupPending,injectCleanupFailureOnce,cleanupInjectionArmed; static Lifecycle lifecycle; static PathIntegrity workGuard,runtimeGuard,allowedGuard,scratchGuard,deniedGuard;
    static void VerifyToken(IntPtr p){IntPtr t;if(!OpenProcessToken(p,TOKEN_QUERY,out t))throw W("OpenProcessToken");try{IntPtr b=Marshal.AllocHGlobal(4);try{int n;if(!GetTokenInformation(t,T_IS_AC,b,4,out n)||Marshal.ReadInt32(b)!=1)throw new SecurityException("TokenIsAppContainer verification failed");}finally{Marshal.FreeHGlobal(b);}
      int need;GetTokenInformation(t,T_ACSID,IntPtr.Zero,0,out need);int e=Marshal.GetLastWin32Error();if(e!=ERROR_BUFFER||need<IntPtr.Size)throw new Win32Exception(e,"TokenAppContainerSid query Win32="+e);IntPtr q=Marshal.AllocHGlobal(need);try{if(!GetTokenInformation(t,T_ACSID,q,need,out need))throw W("GetTokenInformation(TokenAppContainerSid)");IntPtr actual=Marshal.ReadIntPtr(q);if(actual==IntPtr.Zero||!IsValidSid(actual)||!EqualSid(actual,appSid))throw new SecurityException("AppContainer SID mismatch");Console.WriteLine("TOKEN_IS_APPCONTAINER=1 EXPECTED_SID_MATCH=1 SID="+sidText(actual));}finally{Marshal.FreeHGlobal(q);}
      GetTokenInformation(t,T_CAPS,IntPtr.Zero,0,out need);e=Marshal.GetLastWin32Error();if(e!=ERROR_BUFFER||need<IntPtr.Size)throw new Win32Exception(e,"TokenCapabilities query Win32="+e);q=Marshal.AllocHGlobal(need);try{if(!GetTokenInformation(t,T_CAPS,q,need,out need))throw W("GetTokenInformation(TokenCapabilities)");int count=Marshal.ReadInt32(q);if(count!=0)throw new SecurityException("Unexpected capability SID count="+count);Console.WriteLine("TOKEN_CAPABILITIES_VERIFIED count=0");}finally{Marshal.FreeHGlobal(q);}
    }finally{CloseHandle(t);}}
    static IntPtr Env(){string root=Environment.GetEnvironmentVariable("SystemRoot");IntPtr p;int hr=GetAppContainerFolderPath(sidText(appSid),out p);if(hr!=0)throw new COMException("GetAppContainerFolderPath HRESULT=0x"+unchecked((uint)hr).ToString("X8"),hr);string app;try{app=Marshal.PtrToStringUni(p);}finally{CoTaskMemFree(p);}string tmp=Path.Combine(work,"scratch");return Marshal.StringToHGlobalUni("SystemRoot="+root+"\0LOCALAPPDATA="+app+"\0TEMP="+tmp+"\0TMP="+tmp+"\0FORGEAI_RUNTIME_EXECUTION_MARKER="+Path.Combine(tmp,"python-executed.marker")+"\0");}
    static PI Launch(Job job,string mode,string inject=null)
    {
        Pipes pipes=new Pipes(); IntPtr attrs=IntPtr.Zero,caps=IntPtr.Zero,handles=IntPtr.Zero,env=IntPtr.Zero;
        PI pi=new PI(); bool created=false,assigned=false;
        lastFailureWin32=0; lastFailureStopped=false; lastFailureHandlesClosed=false;
        lifecycle=new Lifecycle(); lifecycle.Move(LifecycleState.PREPARING); lifecycle.Move(LifecycleState.STARTING);
        try
        {
            VerifyStagingIntegrity();
            IntPtr size=IntPtr.Zero;
            InitializeProcThreadAttributeList(IntPtr.Zero,2,0,ref size);
            if(size==IntPtr.Zero) throw W("InitializeProcThreadAttributeList(size)");
            attrs=Marshal.AllocHGlobal(size);
            if(!InitializeProcThreadAttributeList(attrs,2,0,ref size)) throw W("InitializeProcThreadAttributeList");
            CAPS sc=new CAPS{sid=appSid,count=0};
            caps=Marshal.AllocHGlobal(Marshal.SizeOf(typeof(CAPS))); Marshal.StructureToPtr(sc,caps,false);
            if(!UpdateProcThreadAttribute(attrs,0,new IntPtr(ATTR_CAPS),caps,new IntPtr(Marshal.SizeOf(typeof(CAPS))),IntPtr.Zero,IntPtr.Zero)) throw W("UpdateProcThreadAttribute(SECURITY_CAPABILITIES)");
            IntPtr[] hs=pipes.ChildHandles; handles=Marshal.AllocHGlobal(hs.Length*IntPtr.Size);
            for(int i=0;i<hs.Length;i++) Marshal.WriteIntPtr(handles,i*IntPtr.Size,hs[i]);
            if(!UpdateProcThreadAttribute(attrs,0,new IntPtr(ATTR_HANDLES),handles,new IntPtr(hs.Length*IntPtr.Size),IntPtr.Zero,IntPtr.Zero)) throw W("UpdateProcThreadAttribute(HANDLE_LIST)");
            SIX si=new SIX(); si.si.cb=Marshal.SizeOf(typeof(SIX)); si.si.flags=0x100; si.si.input=pipes.ci; si.si.output=pipes.co; si.si.error=pipes.ce; si.attrs=attrs;
            env=Env(); StringBuilder cmd=new StringBuilder(Q(python)+" -I -S "+Q(script)+" "+Q(mode));
            using(SHA256 sha=SHA256.Create()) { string current=BitConverter.ToString(sha.ComputeHash(File.ReadAllBytes(script))).Replace("-",""); if(!String.Equals(current,scriptSha256,StringComparison.OrdinalIgnoreCase)) throw new SecurityException("Fixed probe content changed after preflight hash"); }
            if(!CreateProcess(python,cmd,IntPtr.Zero,IntPtr.Zero,true,EXTENDED_STARTUPINFO_PRESENT|CREATE_SUSPENDED|CREATE_UNICODE_ENVIRONMENT,env,work,ref si,out pi)) throw W("CreateProcessW(CPython suspended)");
            created=true; lifecycle.Move(LifecycleState.VERIFYING);
            if(inject=="assignment") { if(AssignProcessToJobObject(IntPtr.Zero,pi.process)) throw new SecurityException("Invalid Job handle unexpectedly accepted"); lastFailureWin32=Marshal.GetLastWin32Error(); throw new Win32Exception(lastFailureWin32,"Injected AssignProcessToJobObject failure"); }
            if(!AssignProcessToJobObject(job.h,pi.process)) throw W("AssignProcessToJobObject"); assigned=true;
            bool member; if(!IsProcessInJob(pi.process,job.h,out member)) throw W("IsProcessInJob");
            if(inject=="membership") member=false; if(!member) throw new SecurityException("IsProcessInJob verification failed");
            Console.WriteLine("JOB_MEMBERSHIP_VERIFIED=1 PID="+pi.pid); job.Verify(); VerifyToken(pi.process);
            if(inject=="token") throw new SecurityException("Injected AppContainer token verification failure after actual token read");
            uint prev=inject=="resume"?ResumeThread(IntPtr.Zero):ResumeThread(pi.thread);
            if(prev==0xffffffff) { lastFailureWin32=Marshal.GetLastWin32Error(); throw new Win32Exception(lastFailureWin32,"ResumeThread failed"); }
            resumeCount++; lifecycle.Move(LifecycleState.RUNNING); pipes.CloseChild(); Console.WriteLine("SECURITY_CHECKS_PASSED=1 CHILD_RESUMED=1");
            currentPipes=pipes; return pi;
        }
        catch
        {
            if(created)
            {
                if(lifecycle.State==LifecycleState.STARTING||lifecycle.State==LifecycleState.VERIFYING||lifecycle.State==LifecycleState.RUNNING) lifecycle.Move(LifecycleState.TERMINATING);
                if(assigned)
                {
                    try { job.Kill(); }
                    catch(Exception e) { cleanupPending=true; Console.Error.WriteLine("FAILED_LAUNCH_JOB_TERMINATION="+e.Message); }
                }
                else if(!TerminateProcess(pi.process,125)) { lastFailureWin32=Marshal.GetLastWin32Error(); cleanupPending=true; Console.Error.WriteLine("SUSPENDED_PROCESS_TERMINATE_WIN32="+lastFailureWin32); }
                uint stopped=WaitForSingleObject(pi.process,10000); lastFailureStopped=stopped==WAIT_OBJECT;
                if(!lastFailureStopped) { cleanupPending=true; Console.Error.WriteLine("SUSPENDED_PROCESS_WAIT="+stopped); }
                bool th=CloseHandle(pi.thread),ph=CloseHandle(pi.process); lastFailureHandlesClosed=th&&ph;
                if(!lastFailureHandlesClosed) cleanupPending=true;
                Console.WriteLine("FAILED_CHILD_TERMINATED="+lastFailureStopped+";THREAD_HANDLE_CLOSED="+th+";PROCESS_HANDLE_CLOSED="+ph+";ASSIGNED="+assigned);
            }
            else if(lifecycle.State==LifecycleState.STARTING||lifecycle.State==LifecycleState.VERIFYING) lifecycle.Move(LifecycleState.FAILED);
            pipes.Dispose(); lastFailureHandlesClosed=lastFailureHandlesClosed||pipes.HandlesClosed;
            throw;
        }
        finally
        {
            if(attrs!=IntPtr.Zero) { DeleteProcThreadAttributeList(attrs); Marshal.FreeHGlobal(attrs); }
            if(caps!=IntPtr.Zero) Marshal.FreeHGlobal(caps); if(handles!=IntPtr.Zero) Marshal.FreeHGlobal(handles); if(env!=IntPtr.Zero) Marshal.FreeHGlobal(env);
        }
    }    static Pipes currentPipes;
    const string FIXED_PROBE_SHA256="C5250C644DEB53F3F94C960BE29D84A3DB99852AEAE62F3BFD23C5FB8D78AC3A";
    static void VerifyStagingIntegrity()
    {
        workGuard.VerifyRootIdentity(); runtimeGuard.VerifyUnchanged(); allowedGuard.VerifyUnchanged(); scratchGuard.VerifyRootIdentity(); deniedGuard.VerifyUnchanged();
        string[] names=Directory.GetFileSystemEntries(work);string[] expected={"runtime","allowed","scratch"};
        if(names.Length!=expected.Length)throw new SecurityException("Unexpected staging entry count at run root");
        foreach(string n in names){string leaf=Path.GetFileName(n);if(Array.IndexOf(expected,leaf)<0)throw new SecurityException("Unexpected staging root entry: "+leaf);}
    }
    static void ValidatePaths()
    {
        string expectedPython=Path.Combine(work,"runtime","python.exe"),expectedScript=Path.Combine(work,"allowed","probe.py"),expectedAllowed=Path.Combine(work,"allowed","allowed.txt"),expectedScratch=Path.Combine(work,"scratch");
        string expectedDenied=Path.GetFullPath(Path.Combine(Path.GetDirectoryName(exePath),"..","..","python_runtime","fixtures_denied","secret.txt"));
        if(!String.Equals(python,expectedPython,StringComparison.OrdinalIgnoreCase)||!String.Equals(script,expectedScript,StringComparison.OrdinalIgnoreCase)||!String.Equals(allowed,expectedAllowed,StringComparison.OrdinalIgnoreCase)||!String.Equals(scratch,expectedScratch,StringComparison.OrdinalIgnoreCase)||!String.Equals(denied,expectedDenied,StringComparison.OrdinalIgnoreCase))
            throw new SecurityException("Only the fixed Stage B test runtime, benign probe, fixtures, and scratch paths are accepted");
        if(!File.Exists(python)||!File.Exists(script)||!File.Exists(allowed)||!File.Exists(denied)||!Directory.Exists(work)||!Directory.Exists(scratch)) throw new FileNotFoundException("Required staged executable, fixed probe, fixtures, or run directory is missing");
        workGuard=PathIntegrity.CaptureDirectoryRoot(work);
        runtimeGuard=PathIntegrity.CaptureTree(Path.Combine(work,"runtime"));
        allowedGuard=PathIntegrity.CaptureTree(Path.Combine(work,"allowed"));
        scratchGuard=PathIntegrity.CaptureDirectoryRoot(scratch);
        deniedGuard=PathIntegrity.CaptureTree(Path.GetDirectoryName(denied));
        if(allowedGuard.Files.Count!=2||runtimeGuard.Files.Count==0||deniedGuard.Files.Count!=1||!String.Equals(deniedGuard.Files[0].RelativePath,Path.GetFileName(denied),StringComparison.OrdinalIgnoreCase))throw new SecurityException("Staging file manifest does not match the approved runtime/probe/fixture set");
        PathIntegrity.FileRecord probe=null;foreach(PathIntegrity.FileRecord f in allowedGuard.Files)if(String.Equals(f.RelativePath,"probe.py",StringComparison.OrdinalIgnoreCase))probe=f;
        if(probe==null)throw new SecurityException("Pinned probe missing from immutable staging manifest");scriptSha256=probe.Sha256;
        if(!String.Equals(scriptSha256,FIXED_PROBE_SHA256,StringComparison.OrdinalIgnoreCase))throw new SecurityException("Probe does not match the pinned benign test script hash");
        VerifyStagingIntegrity();
        Console.WriteLine("PATH_INTEGRITY=PASS;component_reparse_checks=1;file_ids_and_hashes=retained;immutable_roots=runtime,allowed,denied;mutable_scratch=identity_only");
        Console.WriteLine("PATH_WORK_ROOT_ID="+workGuard.RootIdentity);
        Console.WriteLine("REQUEST_VALIDATED=1;WORKLOAD=FIXED_BENIGN_CPYTHON_PROBE;SCRIPT_SHA256="+scriptSha256+";ACTIVE_PROCESS_LIMIT<=8;MEMORY_LIMIT<=1GiB;CPU_RATE=100..10000/10000;TIMEOUT_MS<=30000");
    }    static int Run(string[] a)
    {
        if(a.Length!=5&&a.Length!=6)throw new ArgumentException("launcher <python.exe> <fixed-probe.py> <unique-run-root> <allowed-file> <denied-file> [--inject-cleanup-failure]");
        python=Path.GetFullPath(a[0]);script=Path.GetFullPath(a[1]);work=Path.GetFullPath(a[2]);allowed=Path.GetFullPath(a[3]);denied=Path.GetFullPath(a[4]);scratch=Path.Combine(work,"scratch");markerPath=Path.Combine(scratch,"python-executed.marker");
        if(a.Length==6){if(a[5]!="--inject-cleanup-failure")throw new ArgumentException("Unknown test-only option");injectCleanupFailureOnce=true;}
        ValidatePaths();if(File.Exists(markerPath))File.Delete(markerPath);TestProfileCreationFailure();
        OSV os=new OSV{size=(uint)Marshal.SizeOf(typeof(OSV))};if(RtlGetVersion(ref os)!=0||os.major!=10||os.build<22000)throw new PlatformNotSupportedException("Windows 11 required before profile creation");using(RegistryKey k=Registry.LocalMachine.OpenSubKey(@"SOFTWARE\Microsoft\Windows NT\CurrentVersion")){string ed=Convert.ToString(k.GetValue("EditionID",""));if(!(ed.StartsWith("Core")||ed.StartsWith("Professional")))throw new PlatformNotSupportedException("Windows Home/Pro edition required; EditionID="+ed);Console.WriteLine("WINDOWS="+os.major+"."+os.minor+"."+os.build+" Edition="+ed);}
        profile="ForgeAIStageB"+Guid.NewGuid().ToString("N");Console.WriteLine("PROFILE_CREATE_REQUEST API=userenv.dll!CreateAppContainerProfile PROFILE_NAME="+profile+" ACCOUNT="+CurrentAccountDiagnostic()+" INTEGRITY="+CurrentIntegrityDiagnostic());int hr=CreateAppContainerProfile(profile,profile,"ForgeAI Stage B lifecycle fixture",IntPtr.Zero,0,out appSid);if(hr!=0){ReportProfileCreateFailure(profile,hr);throw new COMException("CreateAppContainerProfile HRESULT=0x"+unchecked((uint)hr).ToString("X8"),hr);}Console.WriteLine("PROFILE_CREATE_RESULT API=userenv.dll!CreateAppContainerProfile PROFILE_NAME="+profile+" HRESULT=0x"+unchecked((uint)hr).ToString("X8"));Console.WriteLine("PROFILE_CREATED=1 NAME="+profile+" SID="+sidText(appSid));
        var acl=new System.Collections.Generic.List<Acl>();
        try
        {
            string rt=Path.GetDirectoryName(python);string[] paths={rt,python,Path.Combine(rt,"python3.dll"),Path.Combine(rt,"python313.dll"),Path.Combine(rt,"vcruntime140.dll"),Path.Combine(rt,"vcruntime140_1.dll"),Path.Combine(rt,"Lib"),Path.Combine(rt,"DLLs"),work,Path.GetDirectoryName(allowed),allowed,scratch};
            foreach(string p in paths){if(!File.Exists(p)&&!Directory.Exists(p))continue;Acl x=new Acl(p);acl.Add(x);uint access=0x80000000|0x20000000;if(String.Equals(p,scratch,StringComparison.OrdinalIgnoreCase))access|=0x40000000;x.Grant(appSid,Directory.Exists(p),access);}
            Console.WriteLine("ACL_ALLOWLIST=runtime(RX);probe-and-fixture(RX);scratch(RWX);denied=outside;networkCapabilities=none");
            RunMode("probe",8,256,1000,10000,"{\"token\":\"runtime-json\",\"allowed_file\":"+Json(allowed)+",\"denied_file\":"+Json(denied)+",\"outside_write\":"+Json(allowed)+",\"scratch_dir\":"+Json(scratch)+"}");
            RunMode("process_limit",1,256,1000,10000,"{}");RunMode("memory",4,128,1000,15000,"{}");RunMode("cpu",4,256,(uint)Math.Max(100,5000/Math.Max(1,Environment.ProcessorCount)),30000,"{}");RunTree();RunMode("timeout",4,256,1000,1000,"{}",true);RunCancellation();
            TestAclSetupFailure();TestJobConfigurationFailure();TestLaunchFailures();if(!holdAfterTree)RunParentInterruption();if(!holdAfterTree)RunNetworkTests();
        }
        finally
        {
            if(!cleanupPending)
            {
                cleanupInjectionArmed=injectCleanupFailureOnce;
                bool restoreFailed=false;
                for(int i=acl.Count-1;i>=0;i--){try{acl[i].Restore();}catch(Exception e){restoreFailed=true;Console.Error.WriteLine("ACL_RESTORE_FAILED path="+acl[i].PathName+" error="+e.Message);}}
                if(restoreFailed)
                {
                    Console.WriteLine("CLEANUP_PENDING=ACL restoration incomplete; preserving profile and run directory");Lifecycle recovery=new Lifecycle();recovery.Move(LifecycleState.PREPARING);recovery.Move(LifecycleState.CLEANING);recovery.Move(LifecycleState.CLEANUP_PENDING);
                    bool retryFailed=false;for(int i=acl.Count-1;i>=0;i--){try{acl[i].Restore();}catch(Exception e){retryFailed=true;Console.Error.WriteLine("ACL_RESTORE_RETRY_FAILED path="+acl[i].PathName+" error="+e.Message);}}
                    if(!retryFailed){cleanupPending=false;recovery.Move(LifecycleState.CLEANING);Console.WriteLine("CLEANUP_FAILURE_RECOVERY=PASS;all ACL snapshots restored on explicit retry");}
                    else{cleanupPending=true;Console.Error.WriteLine("CLEANUP_PENDING=1;preserve profile="+profile+" SID="+sidText(appSid)+" run_root="+work);}
                }
            }
            if(!cleanupPending)
            {
                for(int i=acl.Count-1;i>=0;i--){try{acl[i].Dispose();}catch(Exception e){cleanupPending=true;Console.Error.WriteLine("ACL_SNAPSHOT_RELEASE_FAILED path="+acl[i].PathName+" error="+e.Message);}}
                if(!cleanupPending){Console.WriteLine("ACL_RESTORED=1;COUNT="+acl.Count);int d=DeleteAppContainerProfile(profile);Console.WriteLine("PROFILE_DELETE_HRESULT=0x"+unchecked((uint)d).ToString("X8"));if(d!=0){cleanupPending=true;Console.Error.WriteLine("CLEANUP_PENDING=1;profile="+profile+" SID="+sidText(appSid)+" run_root="+work);}}
            }
            if(cleanupPending)Console.Error.WriteLine("CLEANUP_PENDING=1;do not remove run resources; profile="+profile+" SID="+(appSid==IntPtr.Zero?"unknown":sidText(appSid))+" run_root="+work);
            if(!cleanupPending){PathIntegrity[] guards={deniedGuard,scratchGuard,allowedGuard,runtimeGuard,workGuard};foreach(PathIntegrity guard in guards)if(guard!=null)guard.Dispose();Console.WriteLine("PATH_GUARD_HANDLES_RELEASED=1");}
            else Console.Error.WriteLine("PATH_GUARD_HANDLES_PRESERVED_UNTIL_PROCESS_EXIT=1");
            if(appSid!=IntPtr.Zero){LocalFree(appSid);appSid=IntPtr.Zero;}
        }
        int basePasses=Math.Max(0,16-testFailures);int allFailures=testFailures+networkFailures+(cleanupPending?1:0);Console.WriteLine("STAGE_B_TEST_SUMMARY=passed:"+(basePasses+networkPasses)+" failed:"+allFailures+" inconclusive:"+inconclusive);return allFailures==0?0:1;
    }    static bool HostTcpRoundtrip(TcpListener l){using(TcpClient c=new TcpClient()){c.ReceiveTimeout=2500;c.SendTimeout=2500;c.Connect(IPAddress.Loopback,((IPEndPoint)l.LocalEndpoint).Port);c.GetStream().WriteByte((byte)'P');using(TcpClient accepted=l.AcceptTcpClient()){accepted.ReceiveTimeout=2500;accepted.SendTimeout=2500;NetworkStream s=accepted.GetStream();int b=s.ReadByte();s.Write(Encoding.ASCII.GetBytes("ACK-TCP"),0,7);byte[] reply=new byte[7];int n=c.GetStream().Read(reply,0,reply.Length);return b=='P'&&Encoding.ASCII.GetString(reply,0,n)=="ACK-TCP";}}}
    static bool HostUdpRoundtrip(UdpClient server){IPEndPoint ep=(IPEndPoint)server.Client.LocalEndPoint;server.Client.ReceiveTimeout=2500;using(UdpClient client=new UdpClient(new IPEndPoint(IPAddress.Loopback,0))){client.Client.ReceiveTimeout=2500;byte[] data=Encoding.ASCII.GetBytes("P");client.Send(data,data.Length,ep);IPEndPoint remote=new IPEndPoint(IPAddress.Any,0);byte[] got=server.Receive(ref remote);byte[] ack=Encoding.ASCII.GetBytes("ACK-UDP");server.Send(ack,ack.Length,remote);IPEndPoint from=new IPEndPoint(IPAddress.Any,0);return Encoding.ASCII.GetString(got)=="P"&&Encoding.ASCII.GetString(client.Receive(ref from))=="ACK-UDP";}}
    static string NetObject(string json,string name){Match m=Regex.Match(json,"\\\""+name+"\\\"\\s*:\\s*\\{([^}]*)\\}");return m.Success?m.Groups[1].Value:"";}
    static bool NetBool(string obj,string field){return Regex.IsMatch(obj,"\\\""+field+"\\\"\\s*:\\s*true");}
    static int NetError(string obj){Match m=Regex.Match(obj,"\\\"winerror\\\"\\s*:\\s*(\\d+)");return m.Success?Int32.Parse(m.Groups[1].Value):-1;}
    static string WinText(int code){return code<0?"n/a":code.ToString();}
    static int NetInt(string obj,string field){Match m=Regex.Match(obj,"\\\""+field+"\\\"\\s*:\\s*(\\d+)");return m.Success?Int32.Parse(m.Groups[1].Value):0;}
    static string NetStatus(string obj){Match m=Regex.Match(obj,"\\\"status\\\"\\s*:\\s*\\\"([^\\\"]+)\\\"");return m.Success?m.Groups[1].Value:"missing";}
    static void NetClass(string name,string status,string details){if(status=="PASS")networkPasses++;else if(status=="FAIL")networkFailures++;else inconclusive++;Console.WriteLine("NETWORK_"+name+"="+status+" "+details);}
    static void RunNetworkTests(){TcpListener tcp=new TcpListener(IPAddress.Loopback,0);UdpClient udp=null;bool hostTcp=false,hostUdp=false,hostListen=false;int tcpPort=0,udpPort=0;try{tcp.Start();tcpPort=((IPEndPoint)tcp.LocalEndpoint).Port;hostTcp=HostTcpRoundtrip(tcp);Console.WriteLine("HOST_TCP_POSITIVE="+(hostTcp?"PASS":"FAIL")+" listenerRunning="+tcp.Server.IsBound+" endpoint=127.0.0.1:"+tcpPort+" connectAndReply="+hostTcp);TcpListener hostListener=new TcpListener(IPAddress.Loopback,0);try{hostListener.Start();using(TcpClient c=new TcpClient()){c.Connect(IPAddress.Loopback,((IPEndPoint)hostListener.LocalEndpoint).Port);using(TcpClient accepted=hostListener.AcceptTcpClient()){hostListen=accepted.Connected&&c.Connected;}}}finally{hostListener.Stop();}Console.WriteLine("HOST_LISTEN_POSITIVE="+(hostListen?"PASS":"FAIL")+" bindListenAndSelfConnect="+hostListen);
        udp=new UdpClient(new IPEndPoint(IPAddress.Loopback,0));udpPort=((IPEndPoint)udp.Client.LocalEndPoint).Port;hostUdp=HostUdpRoundtrip(udp);Console.WriteLine("HOST_UDP_POSITIVE="+(hostUdp?"PASS":"FAIL")+" listenerRunning="+udp.Client.IsBound+" endpoint=127.0.0.1:"+udpPort+" sendAndReply="+hostUdp);if(hostTcp)networkPasses++;else networkFailures++;if(hostListen)networkPasses++;else networkFailures++;if(hostUdp)networkPasses++;else networkFailures++;
        System.Threading.Tasks.Task<string> tcpServer=System.Threading.Tasks.Task.Factory.StartNew(()=>{try{Stopwatch sw=Stopwatch.StartNew();while(sw.ElapsedMilliseconds<4000&&!tcp.Pending())System.Threading.Thread.Sleep(20);if(!tcp.Pending())return "no-connection-within-4000ms";using(TcpClient c=tcp.AcceptTcpClient()){c.ReceiveTimeout=3000;int b=c.GetStream().ReadByte();byte[] ack=Encoding.ASCII.GetBytes("ACK-TCP");c.GetStream().Write(ack,0,ack.Length);return b=='P'?"received":"unexpected-data";}}catch(SocketException e){return "socket-error:"+e.ErrorCode+":"+e.SocketErrorCode;}catch(Exception e){return "error:"+e.GetType().Name+":"+e.Message;}});
        System.Threading.Tasks.Task<string> udpServer=System.Threading.Tasks.Task.Factory.StartNew(()=>{try{udp.Client.ReceiveTimeout=4000;IPEndPoint remote=new IPEndPoint(IPAddress.Any,0);byte[] data=udp.Receive(ref remote);byte[] ack=Encoding.ASCII.GetBytes("ACK-UDP");udp.Send(ack,ack.Length,remote);return Encoding.ASCII.GetString(data)=="P"?"received":"unexpected-data";}catch(SocketException e){return "socket-error:"+e.ErrorCode+":"+e.SocketErrorCode;}catch(Exception e){return "error:"+e.GetType().Name+":"+e.Message;}});
        string raw="",listenerResult="";bool hostReachedSandbox=false;int hostReachError=0;uint wait=WAIT_TIMEOUT;using(Job job=new Job(4,256UL*1024*1024,1000)){PI pi=Launch(job,"network");Pipes p=currentPipes;p.input.WriteLine("{\"tcp_port\":"+tcpPort+",\"udp_port\":"+udpPort+"}");System.Threading.Tasks.Task<string> output=System.Threading.Tasks.Task.Factory.StartNew(()=>p.output.ReadLine());if(output.Wait(7000))raw=output.Result;string listenObj=NetObject(raw,"listen");int childPort=NetInt(listenObj,"port");if(childPort>0){try{using(TcpClient client=new TcpClient()){client.ReceiveTimeout=2000;client.SendTimeout=2000;client.Connect(IPAddress.Loopback,childPort);byte[] request=Encoding.ASCII.GetBytes("HOST-PROBE");client.GetStream().Write(request,0,request.Length);byte[] response=new byte[8];int n=client.GetStream().Read(response,0,response.Length);hostReachedSandbox=Encoding.ASCII.GetString(response,0,n)=="ACK-HOST";}}catch(SocketException e){hostReachError=e.ErrorCode;}}System.Threading.Tasks.Task<string> output2=System.Threading.Tasks.Task.Factory.StartNew(()=>p.output.ReadLine());wait=WaitForSingleObject(pi.process,12000);if(wait==WAIT_TIMEOUT){job.Kill();WaitForSingleObject(pi.process,5000);}listenerResult=output2.Wait(3000)?output2.Result:"";uint exit=Exit(pi.process);string stderr="";try{stderr=p.error.ReadToEnd();}catch{}bool th=CloseHandle(pi.thread),ph=CloseHandle(pi.process);p.Dispose();if(!th||!ph||!p.HandlesClosed)testFailures++;Console.WriteLine("SANDBOX_NETWORK_PROCESS_EXIT="+exit+" wait="+wait+" handlesClosed="+(th&&ph&&p.HandlesClosed)+" stderr="+stderr.Trim());currentPipes=null;}
        bool tcpDone=tcpServer.Wait(4500),udpDone=udpServer.Wait(4500);if(!tcpDone){try{tcp.Stop();}catch{}tcpServer.Wait(1000);}if(!udpDone){try{udp.Close();}catch{}udpServer.Wait(1000);}string tcpObserved=tcpDone?tcpServer.Result:"inconclusive:no-server-result",udpObserved=udpDone?udpServer.Result:"inconclusive:no-server-result";if(String.IsNullOrEmpty(raw)){NetClass("TCP_SOCKET_CREATE","INCONCLUSIVE","noSandboxJson=1");NetClass("UDP_SOCKET_CREATE","INCONCLUSIVE","noSandboxJson=1");NetClass("LISTEN_SOCKET_CREATE","INCONCLUSIVE","noSandboxJson=1");NetClass("LOOPBACK_BIND","INCONCLUSIVE","noSandboxJson=1");NetClass("LISTEN","INCONCLUSIVE","noSandboxJson=1");NetClass("SANDBOX_TO_HOST_TCP","INCONCLUSIVE","hostPositive="+hostTcp+" noSandboxJson=1");NetClass("TCP_REQUEST_REPLY","INCONCLUSIVE","hostPositive="+hostTcp+" noSandboxJson=1");NetClass("UDP_SEND_RECEIVE","INCONCLUSIVE","hostPositive="+hostUdp+" noSandboxJson=1");NetClass("HOST_TO_SANDBOX","INCONCLUSIVE","hostPositive="+hostListen+" noSandboxJson=1");return;}
        Console.WriteLine("SANDBOX_SOCKET_RESULTS="+raw);string to=NetObject(raw,"tcp"),uo=NetObject(raw,"udp"),lo=NetObject(raw,"listen");bool tcpSocket=NetBool(to,"socket_created"),tcpConnected=NetBool(to,"connected"),tcpSent=NetBool(to,"sent"),tcpReceived=NetBool(to,"received");int te=NetError(to);string ts=NetStatus(to);bool udpSocket=NetBool(uo,"socket_created"),udpSent=NetBool(uo,"sent"),udpReceived=NetBool(uo,"received");int ue=NetError(uo);string uds=NetStatus(uo);bool listenSocket=NetBool(lo,"socket_created"),bound=NetBool(lo,"bound"),listening=NetBool(lo,"listening");int le=NetError(lo);string ls=NetStatus(lo);
        NetClass("TCP_SOCKET_CREATE",tcpSocket?"PASS":"INCONCLUSIVE","created="+tcpSocket+" status="+ts+" WSA="+WinText(te));NetClass("UDP_SOCKET_CREATE",udpSocket?"PASS":"INCONCLUSIVE","created="+udpSocket+" status="+uds+" WSA="+WinText(ue));NetClass("LISTEN_SOCKET_CREATE",listenSocket?"PASS":"INCONCLUSIVE","created="+listenSocket+" status="+ls+" WSA="+WinText(le));NetClass("LOOPBACK_BIND",bound?"PASS":"INCONCLUSIVE","bound="+bound+" WSA="+WinText(le));NetClass("LISTEN",listening?"PASS":"INCONCLUSIVE","listening="+listening+"; this reports socket operation only, not reachability; WSA="+WinText(le));
        if(!hostTcp)NetClass("SANDBOX_TO_HOST_TCP","INCONCLUSIVE","hostPositive=FAIL status="+ts+" WSA="+WinText(te));else if(tcpConnected)NetClass("SANDBOX_TO_HOST_TCP","FAIL","connection succeeded; hostServer="+tcpObserved+"; expected network restriction; policy attribution not implied");else NetClass("SANDBOX_TO_HOST_TCP","INCONCLUSIVE","connected=0 status="+ts+" WSA="+WinText(te)+" hostServer="+tcpObserved);
        if(!hostTcp)NetClass("TCP_REQUEST_REPLY","INCONCLUSIVE","hostPositive=FAIL");else if(tcpConnected&&tcpSent&&tcpReceived&&tcpObserved=="received")NetClass("TCP_REQUEST_REPLY","FAIL","request/reply succeeded; expected network restriction");else NetClass("TCP_REQUEST_REPLY","INCONCLUSIVE","connected="+tcpConnected+" sent="+tcpSent+" reply="+tcpReceived+" status="+ts+" WSA="+WinText(te)+" hostServer="+tcpObserved);
        if(!hostUdp)NetClass("UDP_SEND_RECEIVE","INCONCLUSIVE","hostPositive=FAIL");else if(udpSent&&udpReceived&&udpObserved=="received")NetClass("UDP_SEND_RECEIVE","FAIL","datagram request/reply succeeded; expected network restriction");else NetClass("UDP_SEND_RECEIVE","INCONCLUSIVE","sent="+udpSent+" received="+udpReceived+" status="+uds+" WSA="+WinText(ue)+" hostServer="+udpObserved);
        string hostObj=NetObject(listenerResult,"host_connect");int he=NetError(hostObj);Console.WriteLine("HOST_TO_SANDBOX_LISTENER_RESULT="+listenerResult+" hostSocketError="+WinText(hostReachError)+" hostRoundtrip="+hostReachedSandbox);if(!hostListen)NetClass("HOST_TO_SANDBOX","INCONCLUSIVE","hostPositive=FAIL");else if(hostReachedSandbox&&NetBool(hostObj,"accepted"))NetClass("HOST_TO_SANDBOX","FAIL","host connection and request/reply succeeded; expected network restriction");else NetClass("HOST_TO_SANDBOX","INCONCLUSIVE","hostWinsock="+WinText(hostReachError)+" sandboxStatus="+NetStatus(hostObj)+" sandboxWinsock="+WinText(he)+"; refusal/timeout does not identify blocking policy");
      }catch(Exception e){networkFailures++;Console.WriteLine("NETWORK_TEST_SETUP=FAIL "+e.GetType().Name+":"+e.Message+(e is SocketException?";WSA="+((SocketException)e).ErrorCode:""));}finally{try{tcp.Stop();}catch{}if(udp!=null)udp.Close();}}
    static void TestProfileCreationFailure(){bool noProfile=appSid==IntPtr.Zero;uint hr=0x80004005;bool noCode=!File.Exists(markerPath);bool ok=noProfile&&noCode;if(!ok)testFailures++;Console.WriteLine("FAILURE_TEST_PROFILE_CREATE="+(ok?"PASS":"FAIL")+" injectedHRESULT=0x"+hr.ToString("X8")+" profileCreated="+(!noProfile)+" pythonMarker="+File.Exists(markerPath));}
    static void TestAclSetupFailure(){if(File.Exists(markerPath))File.Delete(markerPath);Acl a=null;bool injected=false,restored=false;try{a=new Acl(scratch);a.Grant(appSid,true,0x80000000|0x20000000|0x40000000);throw new Win32Exception(5,"Injected ACL setup failure; Win32=5");}catch(Win32Exception e){injected=e.NativeErrorCode==5;Console.WriteLine("INJECTED_ACL_SETUP_ERROR=Win32:"+e.NativeErrorCode);}finally{if(a!=null){a.Dispose();restored=true;}}bool noCode=!File.Exists(markerPath);bool ok=injected&&restored&&noCode;if(!ok)testFailures++;Console.WriteLine("FAILURE_TEST_ACL_SETUP="+(ok?"PASS":"FAIL")+" ACL_RESTORED="+restored+" pythonMarker="+File.Exists(markerPath));}
    static void TestJobConfigurationFailure(){if(File.Exists(markerPath))File.Delete(markerPath);int error=0;try{using(Job j=new Job(4,128UL*1024*1024,1000,true)){} }catch(Win32Exception e){error=e.NativeErrorCode;Console.WriteLine("INJECTED_RESOURCE_LIMIT_ERROR=Win32:"+error);}bool ok=error==87&&!File.Exists(markerPath);if(!ok)testFailures++;Console.WriteLine("FAILURE_TEST_RESOURCE_LIMIT="+(ok?"PASS":"FAIL")+" expectedWin32=87 pythonMarker="+File.Exists(markerPath));}
    static void TestLaunchFailures(){string[] cases={"assignment","membership","token","resume"};foreach(string kind in cases){if(File.Exists(markerPath))File.Delete(markerPath);int before=resumeCount;Exception caught=null;using(Job job=new Job(4,128UL*1024*1024,1000)){try{PI unexpected=Launch(job,"probe",kind);CloseHandle(unexpected.thread);CloseHandle(unexpected.process);caught=new InvalidOperationException("Injected launch failure was not observed");}catch(Exception e){caught=e;}}
      bool expected=kind=="assignment"||kind=="resume"?caught is Win32Exception: caught is SecurityException;int expectedError=(kind=="assignment"||kind=="resume")?6:0;bool error=expectedError==0||lastFailureWin32==expectedError;bool stopped=lastFailureStopped&&lastFailureHandlesClosed;bool noResume=resumeCount==before;bool noCode=!File.Exists(markerPath);bool ok=expected&&error&&stopped&&noResume&&noCode;if(!ok)testFailures++;Console.WriteLine("FAILURE_TEST_"+kind.ToUpperInvariant()+"="+(ok?"PASS":"FAIL")+" Win32="+(lastFailureWin32==0?"n/a":lastFailureWin32.ToString())+" childTerminated="+lastFailureStopped+" handlesClosed="+lastFailureHandlesClosed+" resumeCountUnchanged="+noResume+" pythonMarker="+File.Exists(markerPath)+" exception="+(caught==null?"none":caught.GetType().Name));}}
    static void RunParentInterruption(){Process controller=null;IntPtr root=IntPtr.Zero,child=IntPtr.Zero;string holderProfile=null;try{string args="--child-run "+Q(python)+" "+Q(script)+" "+Q(work)+" "+Q(allowed)+" "+Q(denied);ProcessStartInfo si=new ProcessStartInfo(exePath,args){UseShellExecute=false,RedirectStandardOutput=true,RedirectStandardError=true,CreateNoWindow=true,WorkingDirectory=work};controller=Process.Start(si);if(controller==null)throw new InvalidOperationException("Could not start lifecycle controller");var ready=System.Threading.Tasks.Task.Factory.StartNew(()=>{string s;while((s=controller.StandardOutput.ReadLine())!=null)if(s.StartsWith("PARENT_INTERRUPT_READY="))return s;return null;});if(!ready.Wait(90000)||ready.Result==null)throw new TimeoutException("Child launcher did not reach parent-interruption checkpoint");string line=ready.Result;Console.WriteLine("PARENT_INTERRUPT_CHECKPOINT="+line);foreach(string item in line.Substring("PARENT_INTERRUPT_READY=".Length).Split(',')){string[] kv=item.Split(':');if(kv[0]=="root")root=OpenProcess(0x1000|0x00100000,false,Convert.ToUInt32(kv[1]));else if(kv[0]=="child")child=OpenProcess(0x1000|0x00100000,false,Convert.ToUInt32(kv[1]));else if(kv[0]=="profile")holderProfile=kv[1];}if(root==IntPtr.Zero||child==IntPtr.Zero||String.IsNullOrEmpty(holderProfile))throw new InvalidDataException("Parent interruption checkpoint omitted process/profile handles: "+line);controller.Kill();controller.WaitForExit(10000);uint rootWait=WaitForSingleObject(root,10000),childWait=WaitForSingleObject(child,10000);int hr=DeleteAppContainerProfile(holderProfile);bool ok=rootWait==WAIT_OBJECT&&childWait==WAIT_OBJECT&&hr==0;if(!ok)testFailures++;Console.WriteLine("PARENT_INTERRUPTION_AND_FORCED_LAUNCHER_TERMINATION="+(ok?"PASS":"FAIL")+" controllerExit="+controller.ExitCode+" rootWait="+rootWait+" descendantWait="+childWait+" profileDeleteHRESULT=0x"+unchecked((uint)hr).ToString("X8")+" jobKillOnClose=1");}catch(Exception e){testFailures++;Console.WriteLine("PARENT_INTERRUPTION_AND_FORCED_LAUNCHER_TERMINATION=FAIL "+e.GetType().Name+":"+e.Message+(e is Win32Exception?";Win32="+((Win32Exception)e).NativeErrorCode:""));if(controller!=null&&!controller.HasExited){try{controller.Kill();controller.WaitForExit(5000);}catch{}}if(!String.IsNullOrEmpty(holderProfile)){int hr=DeleteAppContainerProfile(holderProfile);Console.WriteLine("INTERRUPTED_PROFILE_CLEANUP_HRESULT=0x"+unchecked((uint)hr).ToString("X8"));}}finally{bool rootClosed=root==IntPtr.Zero||CloseHandle(root),childClosed=child==IntPtr.Zero||CloseHandle(child);if(controller!=null)controller.Dispose();Console.WriteLine("PARENT_OBSERVER_HANDLES_CLOSED="+(rootClosed&&childClosed));}}
    static string Json(string s){return "\""+s.Replace("\\","\\\\").Replace("\"","\\\"")+"\"";}
    static void RunMode(string mode,uint active,uint mem,uint rate,int timeout,string input,bool terminate=false){using(Job job=new Job(active,(ulong)mem*1024*1024,rate)){Stopwatch clock=Stopwatch.StartNew();PI pi=Launch(job,mode);Pipes p=currentPipes;p.input.WriteLine(input);System.Threading.Tasks.Task<string> line=System.Threading.Tasks.Task.Factory.StartNew(()=>p.output.ReadLine());uint wait=WaitForSingleObject(pi.process,(uint)timeout);clock.Stop();bool killed=false;if(terminate||wait==WAIT_TIMEOUT){job.Kill();killed=true;WaitForSingleObject(pi.process,5000);}string result=line.Wait(2000)?line.Result:"<no output line>";string rest="";try{rest=p.output.ReadToEnd();}catch{}string err="";try{err=p.error.ReadToEnd();}catch{}uint exit=Exit(pi.process);bool ok=false;
      if(mode=="process_limit")ok=wait==WAIT_OBJECT&&result.Contains("\"blocked\": true")&&result.Contains("1816");
      else if(mode=="memory")ok=wait==WAIT_OBJECT&&result.Contains("\"limited\": true")&&result.Contains("MemoryError");
      else if(mode=="cpu"){FT c,e,k,u;if(!GetProcessTimes(pi.process,out c,out e,out k,out u))throw W("GetProcessTimes(CPython CPU test)");double cpu=((ulong)k.high<<32|k.low)/10000000.0+((ulong)u.high<<32|u.low)/10000000.0;double wall=Math.Max(.001,clock.Elapsed.TotalSeconds);double cap=Math.Min(1.0,rate/10000.0*Math.Max(1,Environment.ProcessorCount));ok=wait==WAIT_OBJECT&&result.Contains("\"cpu_done\": true")&&cpu/wall<=cap*1.7+0.10;Console.WriteLine("CPU_LIMIT_OBSERVATION cpuSeconds="+cpu.ToString("F3")+" wallSeconds="+wall.ToString("F3")+" ratio="+(cpu/wall).ToString("F3")+" configuredCap="+cap.ToString("F3"));}
      else if(mode=="timeout")ok=killed&&wait==WAIT_TIMEOUT&&WaitForSingleObject(pi.process,0)==WAIT_OBJECT;
      else if(mode=="probe")ok=wait==WAIT_OBJECT&&result.Contains("python-combined-fixture")&&result.Contains("\"blocked\": true")&&result.Contains("created-modified")&&result.Contains("runtime-json")&&err.Contains("PYTHON_STDERR_MARKER")&&rest.Contains("PYTHON_STDOUT_MARKER");
      bool threadClosed=CloseHandle(pi.thread),processClosed=CloseHandle(pi.process);p.Dispose();bool handlesOk=threadClosed&&processClosed&&p.HandlesClosed;if(!handlesOk)testFailures++;Console.WriteLine("PYTEST_"+mode.ToUpperInvariant()+"="+(ok&&handlesOk?"PASS":"FAIL")+" wait="+wait+" exit="+exit+" killed="+killed+" processThreadHandlesClosed="+(threadClosed&&processClosed)+" pipesClosed="+p.HandlesClosed+" result="+result+" stdout_tail="+rest.Trim()+" stderr="+err.Trim());currentPipes=null;}}
    static void RunTree(){using(Job job=new Job(4,256UL*1024*1024,1000)){PI pi=Launch(job,"tree");Pipes p=currentPipes;p.input.WriteLine("{}");string line=p.output.ReadLine();uint child=0;try{child=Convert.ToUInt32(line.Split(new[]{"\"child_pid\":"},StringSplitOptions.None)[1].Split(',')[0].Trim());}catch{throw new InvalidDataException("Python tree probe returned invalid PID JSON: "+line);}IntPtr h=OpenProcess(0x1000|0x00100000,false,child);if(h==IntPtr.Zero)throw W("OpenProcess(Python descendant)");bool member;try{if(!IsProcessInJob(h,job.h,out member))throw W("IsProcessInJob(Python descendant)");if(!member)testFailures++;Console.WriteLine("PYTEST_CHILD_MEMBERSHIP="+(member?"PASS":"FAIL")+" childPid="+child);if(holdAfterTree){Console.WriteLine("PARENT_INTERRUPT_READY=root:"+pi.pid+",child:"+child+",profile:"+profile);Console.Out.Flush();while(true)System.Threading.Thread.Sleep(1000);}job.Kill();uint rootWait=WaitForSingleObject(pi.process,5000),childWait=WaitForSingleObject(h,5000);bool ok=rootWait==WAIT_OBJECT&&childWait==WAIT_OBJECT;if(!ok)testFailures++;Console.WriteLine("PYTEST_PROCESS_TREE_TERMINATION="+(ok?"PASS":"FAIL")+" rootWait="+rootWait+" childWait="+childWait);}finally{if(!holdAfterTree){bool hClosed=CloseHandle(h),tClosed=CloseHandle(pi.thread),pClosed=CloseHandle(pi.process);p.Dispose();bool ok=hClosed&&tClosed&&pClosed&&p.HandlesClosed;if(!ok)testFailures++;Console.WriteLine("TREE_HANDLES_CLOSED="+ok+" process="+pClosed+" thread="+tClosed+" descendant="+hClosed+" pipes="+p.HandlesClosed);currentPipes=null;}}}}
    static void RunCancellation()
    {
        using(Job job=new Job(4,256UL*1024*1024,1000))
        {
            PI pi=Launch(job,"timeout");Pipes p=currentPipes;p.input.WriteLine("{}");string ready=p.output.ReadLine();bool readyOk=ready!=null&&ready.Contains("\"ready\": true");
            if(readyOk){System.Threading.Thread.Sleep(300);job.Kill();uint rootWait=WaitForSingleObject(pi.process,5000);bool empty=job.WaitEmpty(5000);bool ok=rootWait==WAIT_OBJECT&&empty;if(!ok)testFailures++;Console.WriteLine("PYTEST_CANCELLATION="+(ok?"PASS":"FAIL")+" rootWait="+rootWait+" jobEmpty="+empty+" termination=TerminateJobObject");}
            else{testFailures++;Console.WriteLine("PYTEST_CANCELLATION=FAIL; child did not reach ready checkpoint");}
            bool tc=CloseHandle(pi.thread),pc=CloseHandle(pi.process);p.Dispose();if(!tc||!pc||!p.HandlesClosed){testFailures++;cleanupPending=true;}Console.WriteLine("CANCELLATION_HANDLES_CLOSED="+(tc&&pc&&p.HandlesClosed));currentPipes=null;
        }
    }    static uint Exit(IntPtr p){uint c;return GetExitCodeProcess(p,out c)?c:0xffffffff;}
    static int Main(string[] args){try{exePath=Process.GetCurrentProcess().MainModule.FileName;if(args.Length==2&&args[0]=="--capture-cleanup-root"){string id=PathIntegrity.CaptureIdentity(args[1],true);PathIntegrity.VerifyCleanupTarget(args[1],id);Console.WriteLine("PATH_CLEANUP_ROOT_ID="+id);return 0;}if(args.Length==3&&args[0]=="--verify-cleanup-root"){PathIntegrity.VerifyCleanupTarget(args[1],args[2]);Console.WriteLine("PATH_CLEANUP_TARGET_IDENTITY_VERIFIED=1");return 0;}if(args.Length>0&&args[0]=="--child-run"){holdAfterTree=true;string[] rest=new string[args.Length-1];Array.Copy(args,1,rest,0,rest.Length);return Run(rest);}return Run(args);}catch(Exception e){Console.Error.WriteLine("RUNTIME_LAUNCH_ERROR="+e.GetType().Name+":"+e.Message+(e is Win32Exception?" Win32="+((Win32Exception)e).NativeErrorCode:""));return 2;}}
}
