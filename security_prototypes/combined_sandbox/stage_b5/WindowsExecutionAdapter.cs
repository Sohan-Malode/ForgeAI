// Stage B.5 isolated Windows execution adapter. This is prototype-only and is not
// registered with production ForgeAI runners.
using System;
using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Security;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using Microsoft.Win32.SafeHandles;
using Newtonsoft.Json.Linq;
using ForgeAI.StageB2;
using ForgeAI.StageB4;
using ForgeAI.StageD;
using ForgeAISandboxStageC1;

namespace ForgeAI.StageB5
{
    public sealed class AdapterPreflight
    {
        public bool Ready { get; internal set; }
        public string Operation { get; internal set; }
        public int? HResult { get; internal set; }
        public string Detail { get; internal set; }
        public override string ToString() { return "READY="+Ready+" OPERATION="+Operation+" HRESULT="+(HResult.HasValue?"0x"+unchecked((uint)HResult.Value).ToString("X8"):"NONE")+" DETAIL="+Detail; }
    }

    // The broker resolves these values from its consumed TrustedRunRecord and its
    // immutable staging manifest. Callers and frontend messages cannot construct one.
    public sealed class TrustedLaunchMaterial
    {
        internal TrustedLaunchMaterial() { }
        public string ProfileName { get; internal set; }
        public WindowsAppContainerProfile Profile { get; internal set; }
        public string AppContainerSid { get; internal set; }
        public string Executable { get; internal set; }
        public string HarnessScript { get; internal set; }
        public string WorkingDirectory { get; internal set; }
        public string RunVolumeIdentity { get; internal set; }
        public string CandidateVolumeIdentity { get; internal set; }
        public string[] ReservationIds { get; internal set; }
        public string ExecutableSha256 { get; internal set; }
        public System.Collections.Generic.IDictionary<string,string> Environment { get; internal set; }
        public JObject ChildInput { get; internal set; }
        public bool ExactAclAndPathIdentityVerified { get; internal set; }
        public PathIntegrity PathGuard { get; internal set; }
        public bool GuardHandlesReady { get; internal set; }
        public uint MaxProcesses { get; internal set; }
        public ulong JobCommitLimit { get; internal set; }
        public uint CpuRateUnits { get; internal set; }
    }

    public interface ITrustedLaunchMaterialProvider
    {
        TrustedLaunchMaterial Resolve(TrustedRunRecord authorized, JObject verifiedManifest, WorkloadPolicy policy);
        JObject CreateValidatedTerminalResult(TrustedLaunchMaterial material, SupervisionResult result, string transactionId, string clientNonce, string brokerNonce);
        // Restore exact ACLs and detach/delete only resources whose recorded identities
        // match. AppContainer profile deletion is performed separately by its owner.
        void CleanupAfterVerifiedJobEmpty(TrustedLaunchMaterial material);
    }

    // No default provider is supplied: until the contract's VHDX, ACL, durable
    // accounting and profile lifecycle gates exist, refusing is the only safe mode.
    public sealed class FailClosedLaunchMaterialProvider : ITrustedLaunchMaterialProvider
    {
        public TrustedLaunchMaterial Resolve(TrustedRunRecord authorized, JObject verifiedManifest, WorkloadPolicy policy)
        { throw new BrokerException("VOLUME_FAILED", "Stage B.5 preflight blocked before AppContainer creation: trusted fixed-capacity run-volume and exact ACL provider is unavailable; VHDX remains deferred."); }
        public JObject CreateValidatedTerminalResult(TrustedLaunchMaterial material,SupervisionResult result,string tx,string clientNonce,string brokerNonce)
        { throw new BrokerException("PROCESS_FAILED","No trusted fixed-harness result validator is configured; successful result emission is disabled."); }
        public void CleanupAfterVerifiedJobEmpty(TrustedLaunchMaterial material)
        { throw new BrokerException("CLEANUP_PENDING", "No verified native resource provider owns cleanup for this run."); }
    }

    public sealed class WindowsAdapterPreflight
    {
        // The observed E_ACCESSDENIED is historical evidence. This method performs
        // no profile creation and never retries the API.
        public AdapterPreflight CheckWithoutProfileMutation()
        {
            if (!Environment.Is64BitOperatingSystem || Environment.OSVersion.Platform != PlatformID.Win32NT)
                return new AdapterPreflight { Ready=false, Operation="PlatformPreflight", Detail="Windows x64 is required." };
            return new AdapterPreflight { Ready=false, Operation="userenv.dll!CreateAppContainerProfile (historical blocker; not invoked)", HResult=unchecked((int)0x80070005), Detail="Prior Stage B runs observed E_ACCESSDENIED before child creation. This preflight did not retry profile creation. VHDX and exact ACL providers are also unavailable." };
        }
    }

    // One explicit profile-create attempt for a run. A nonzero HRESULT is returned
    // with the exact API and is never retried, elevated, or replaced with an ordinary
    // process. The caller owns this object until Job emptiness and root exit are proven.
    public sealed class WindowsAppContainerProfile : IDisposable
    {
        [DllImport("userenv.dll",CharSet=CharSet.Unicode,PreserveSig=true)] static extern int CreateAppContainerProfile(string name,string display,string description,IntPtr capabilities,uint count,out IntPtr sid);
        [DllImport("userenv.dll",CharSet=CharSet.Unicode,PreserveSig=true)] static extern int DeleteAppContainerProfile(string name);
        [DllImport("advapi32.dll",CharSet=CharSet.Unicode,SetLastError=true)] static extern bool ConvertSidToStringSid(IntPtr sid,out IntPtr text);
        [DllImport("kernel32.dll")] static extern IntPtr LocalFree(IntPtr value);
        [DllImport("ole32.dll")] static extern void CoTaskMemFree(IntPtr value);
        public string Name{get;private set;} public string Sid{get;private set;} bool created,deleted;
        static readonly System.Collections.Generic.List<WindowsAppContainerProfile> PendingProfiles=new System.Collections.Generic.List<WindowsAppContainerProfile>();
        private WindowsAppContainerProfile(){}
        public static WindowsAppContainerProfile CreateOnce()
        {
            if(Environment.OSVersion.Platform!=PlatformID.Win32NT)throw new PlatformNotSupportedException("AppContainer profiles require Windows.");
            WindowsAppContainerProfile result=new WindowsAppContainerProfile();result.Name="ForgeAI-B5-"+Guid.NewGuid().ToString("N");IntPtr sid=IntPtr.Zero;
            int hr=CreateAppContainerProfile(result.Name,result.Name,"ForgeAI isolated Stage B.5 execution",IntPtr.Zero,0,out sid);
            if(hr!=0){if(sid!=IntPtr.Zero)CoTaskMemFree(sid);throw new BrokerException("PROFILE_FAILED","userenv.dll!CreateAppContainerProfile failed for generated profile name "+result.Name+"; HRESULT=0x"+unchecked((uint)hr).ToString("X8")+". No retry or fallback was attempted.");}
            result.created=true;
            try{IntPtr text;if(sid==IntPtr.Zero||!ConvertSidToStringSid(sid,out text))throw new Win32Exception(Marshal.GetLastWin32Error(),"ConvertSidToStringSid failed after CreateAppContainerProfile.");try{result.Sid=Marshal.PtrToStringUni(text);}finally{LocalFree(text);}return result;}
            catch{lock(PendingProfiles)PendingProfiles.Add(result);throw new BrokerException("CLEANUP_PENDING","AppContainer profile was created but SID conversion failed; profile "+result.Name+" is preserved for recovery.");}
            finally{if(sid!=IntPtr.Zero)CoTaskMemFree(sid);}
        }
        public void DeleteAfterVerifiedEmptyJob(bool jobEmpty,bool rootExited)
        {if(!jobEmpty||!rootExited)throw new BrokerException("CLEANUP_PENDING","Profile deletion requires verified empty Job and exited root process.");if(!created||deleted)throw new InvalidOperationException("Only a profile created by this instance can be deleted once.");int hr=DeleteAppContainerProfile(Name);if(hr!=0)throw new BrokerException("CLEANUP_PENDING","userenv.dll!DeleteAppContainerProfile failed for "+Name+"; HRESULT=0x"+unchecked((uint)hr).ToString("X8")+". Profile artifacts are preserved.");deleted=true;}
        public void Dispose(){if(created&&!deleted)throw new BrokerException("CLEANUP_PENDING","Created AppContainer profile remains pending; automatic deletion without Job-empty evidence is forbidden.");}
    }

    // Real Job Object control used by BoundedSupervisor. Disposal deliberately
    // retains a non-empty/unverifiable Job handle so kill-on-close cannot be mistaken
    // for proof of cleanup.
    public sealed class WindowsJobObject : IJobControl, IDisposable
    {
        const int JobObjectBasicAccountingInformation=1, JobObjectExtendedLimitInformation=9, JobObjectCpuRateControlInformation=15;
        const uint KillOnJobClose=0x2000, ActiveProcess=0x8, JobMemory=0x200, CpuEnable=0x1, CpuHardCap=0x4;
        [StructLayout(LayoutKind.Sequential)] struct BasicLimit { public long PerProcessTime,PerJobTime; public uint LimitFlags; public UIntPtr MinWorkingSet,MaxWorkingSet; public uint ActiveProcessLimit; public UIntPtr Affinity; public uint PriorityClass,SchedulingClass; }
        [StructLayout(LayoutKind.Sequential)] struct IoCounters { public ulong ReadOps,WriteOps,OtherOps,ReadBytes,WriteBytes,OtherBytes; }
        [StructLayout(LayoutKind.Sequential)] struct ExtendedLimit { public BasicLimit Basic; public IoCounters Io; public UIntPtr ProcessMemory,JobMemory,PeakProcessMemory,PeakJobMemory; }
        [StructLayout(LayoutKind.Sequential)] struct CpuInfo { public uint ControlFlags,CpuRate; }
        [StructLayout(LayoutKind.Sequential)] struct Accounting { public long User,Kernel,PeriodUser,PeriodKernel; public uint Faults,Total,Active,Terminated; }
        [DllImport("kernel32.dll",CharSet=CharSet.Unicode,SetLastError=true,EntryPoint="CreateJobObjectW")] static extern IntPtr CreateJobObject(IntPtr attrs,string name);
        [DllImport("kernel32.dll",SetLastError=true)] static extern bool SetInformationJobObject(IntPtr job,int cls,IntPtr info,uint size);
        [DllImport("kernel32.dll",SetLastError=true)] static extern bool QueryInformationJobObject(IntPtr job,int cls,IntPtr info,uint size,out uint returned);
        [DllImport("kernel32.dll",SetLastError=true)] static extern bool TerminateJobObjectNative(IntPtr job,uint code);
        [DllImport("kernel32.dll",SetLastError=true)] static extern bool AssignProcessToJobObject(IntPtr job,IntPtr process);
        [DllImport("kernel32.dll",SetLastError=true)] static extern bool CloseHandle(IntPtr handle);
        IntPtr handle; readonly uint processes,cpu; readonly ulong commit;
        public string Name { get; private set; }
        internal WindowsJobObject(string name,uint maxProcesses,ulong jobCommitLimit,uint cpuRateUnits)
        {
            if(String.IsNullOrWhiteSpace(name)||maxProcesses!=1||jobCommitLimit<64UL*1024*1024||jobCommitLimit>1024UL*1024*1024||cpuRateUnits<100||cpuRateUnits>10000)throw new ArgumentOutOfRangeException("Fixed contract Job limits are invalid.");
            Name=name;processes=maxProcesses;commit=jobCommitLimit;cpu=cpuRateUnits;handle=CreateJobObject(IntPtr.Zero,name);if(handle==IntPtr.Zero)throw Win32("CreateJobObjectW");
            try{ExtendedLimit x=new ExtendedLimit();x.Basic.LimitFlags=KillOnJobClose|ActiveProcess|JobMemory;x.Basic.ActiveProcessLimit=maxProcesses;x.JobMemory=new UIntPtr(jobCommitLimit);Set(JobObjectExtendedLimitInformation,x);Set(JobObjectCpuRateControlInformation,new CpuInfo{ControlFlags=CpuEnable|CpuHardCap,CpuRate=cpuRateUnits});VerifyConfiguredLimits();}
            catch{CloseHandle(handle);handle=IntPtr.Zero;throw;}
        }
        public void VerifyConfiguredLimits()
        {
            ExtendedLimit x=Query<ExtendedLimit>(JobObjectExtendedLimitInformation);CpuInfo c=Query<CpuInfo>(JobObjectCpuRateControlInformation);
            uint required=KillOnJobClose|ActiveProcess|JobMemory;if((x.Basic.LimitFlags&required)!=required||x.Basic.ActiveProcessLimit!=processes||x.JobMemory.ToUInt64()!=commit||c.CpuRate!=cpu||(c.ControlFlags&(CpuEnable|CpuHardCap))!=(CpuEnable|CpuHardCap))throw new SecurityException("Queried Job Object limits differ from fixed policy.");
        }
        internal IntPtr Handle{get{EnsureOpen();return handle;}}
        internal bool Assign(IntPtr process){EnsureOpen();return AssignProcessToJobObject(handle,process);}
        public void TerminateJob(uint exitCode){EnsureOpen();if(!TerminateJobObjectNative(handle,exitCode))throw Win32("TerminateJobObject");}
        public bool WaitUntilEmpty(TimeSpan timeout){if(timeout<TimeSpan.Zero)throw new ArgumentOutOfRangeException("timeout");Stopwatch sw=Stopwatch.StartNew();do{if(Query<Accounting>(JobObjectBasicAccountingInformation).Active==0)return true;Thread.Sleep(25);}while(sw.Elapsed<timeout);return Query<Accounting>(JobObjectBasicAccountingInformation).Active==0;}
        public void Dispose(){if(handle==IntPtr.Zero)return;if(!WaitUntilEmpty(TimeSpan.Zero))throw new BrokerException("CLEANUP_PENDING","Job Object is not proven empty; retaining Job handle and all dependent resources.");if(!CloseHandle(handle))throw Win32("CloseHandle(Job Object)");handle=IntPtr.Zero;}
        private void EnsureOpen(){if(handle==IntPtr.Zero)throw new ObjectDisposedException("WindowsJobObject");}
        void Set<T>(int cls,T value)where T:struct{int n=Marshal.SizeOf(typeof(T));IntPtr p=Marshal.AllocHGlobal(n);try{Marshal.StructureToPtr(value,p,false);if(!SetInformationJobObject(handle,cls,p,(uint)n))throw Win32("SetInformationJobObject("+cls+")");}finally{Marshal.FreeHGlobal(p);}}
        T Query<T>(int cls)where T:struct{EnsureOpen();int n=Marshal.SizeOf(typeof(T));IntPtr p=Marshal.AllocHGlobal(n);try{uint got;if(!QueryInformationJobObject(handle,cls,p,(uint)n,out got))throw Win32("QueryInformationJobObject("+cls+")");if(got<n)throw new Win32Exception(0,"Short Job Object query response.");return (T)Marshal.PtrToStructure(p,typeof(T));}finally{Marshal.FreeHGlobal(p);}}
        static Win32Exception Win32(string op){int e=Marshal.GetLastWin32Error();return new Win32Exception(e,op+" failed; Win32="+e);}
    }

    // The B.4 integration seam intentionally refuses child creation until a reviewed
    // immutable snapshot/VHDX+ACL provider and profile identity provider are supplied.
    // It preserves B.2 authorization and B.4's lifecycle and never starts ordinary Python.
    public sealed class WindowsExecutionAdapter : INativeBrokerPlatform
    {
        readonly INativeBrokerPlatform persistence; readonly ITrustedLaunchMaterialProvider materialProvider; readonly Func<AdapterPreflight> preflight;
        public WindowsExecutionAdapter(INativeBrokerPlatform persistence,ITrustedLaunchMaterialProvider provider):this(persistence,provider,new WindowsAdapterPreflight().CheckWithoutProfileMutation){}
        public WindowsExecutionAdapter(INativeBrokerPlatform persistence,ITrustedLaunchMaterialProvider provider,Func<AdapterPreflight> verifiedEnvironmentGate){if(persistence==null)throw new ArgumentNullException("persistence");this.persistence=persistence;materialProvider=provider??new FailClosedLaunchMaterialProvider();preflight=verifiedEnvironmentGate??new WindowsAdapterPreflight().CheckWithoutProfileMutation;}
        public IRunJournal Journal{get{return persistence.Journal;}} public ResourceLedger Ledger{get{return persistence.Ledger;}}
        public System.Collections.Generic.IEnumerable<LedgerReservation> ObserveStorageForStartupReconciliation(){return persistence.ObserveStorageForStartupReconciliation();}
        public IBrokerRunServices CreateRunServicesBeforeResources(JournalRecord initialRecord){return new WindowsBrokerRunServices(persistence.CreateRunServicesBeforeResources(initialRecord),materialProvider,preflight);}
        public IBrokerRunServices OpenRecoveryServices(JournalRecord pendingRecord){return persistence.OpenRecoveryServices(pendingRecord);}
    }

    sealed class WindowsBrokerRunServices : IBrokerRunServices
    {
        readonly IBrokerRunServices lifecycle; readonly ITrustedLaunchMaterialProvider materials; readonly Func<AdapterPreflight> preflight;
        NativePreparedChild child; bool nativePreparationPending;
        internal WindowsBrokerRunServices(IBrokerRunServices lifecycle, ITrustedLaunchMaterialProvider materials,Func<AdapterPreflight> preflight){if(lifecycle==null)throw new BrokerException("CLEANUP_PENDING","Native lifecycle/guard controller is unavailable.");this.lifecycle=lifecycle;this.materials=materials;this.preflight=preflight;}
        public bool StartReady(Guid id,out int error){return lifecycle.StartReady(id,out error);}
        public bool RequestTerminationAndVerifyEmpty(Guid id,out uint active,out int error){if(nativePreparationPending){active=UInt32.MaxValue;error=1460;return false;}try{if(child!=null)child.TerminateJob(0xB5);uint guardActive;int guardError;bool guard=lifecycle.RequestTerminationAndVerifyEmpty(id,out guardActive,out guardError);bool empty=child==null?guard:child.WaitUntilEmpty(TimeSpan.FromSeconds(10));active=empty?0U:Math.Max(guardActive,1U);error=empty?guardError:guardError==0?1460:guardError;return guard&&empty;}catch(Exception e){active=UInt32.MaxValue;error=e.HResult;return false;}}
        public bool QueryEmpty(out uint active,out int error){if(nativePreparationPending){active=UInt32.MaxValue;error=1460;return false;}if(child!=null)return child.QueryEmpty(out active,out error);return lifecycle.QueryEmpty(out active,out error);}
        public bool WaitUntilEmpty(TimeSpan t,out uint active,out int error){if(nativePreparationPending){active=UInt32.MaxValue;error=1460;return false;}if(child!=null){bool empty=child.WaitUntilEmpty(t);active=empty?0U:1U;error=empty?0:1460;return empty;}return lifecycle.WaitUntilEmpty(t,out active,out error);}
        public bool QueryRootProcessExited(out int error){if(nativePreparationPending){error=1460;return false;}return child!=null?child.QueryRootExited(out error):lifecycle.QueryRootProcessExited(out error);}
        public bool Terminate(out int error){if(nativePreparationPending){error=1460;return false;}if(child==null)return lifecycle.Terminate(out error);try{child.TerminateJob(0xB5);error=0;return true;}catch(Exception e){error=e.HResult;return false;}}
        public bool CleanupExactRecordedResources(out string failed){if(nativePreparationPending){failed="Native child setup has unverified process/Job handles; refusing resource cleanup.";return false;}if(child==null)return lifecycle.CleanupExactRecordedResources(out failed);try{child.CleanupVerifiedResources();return lifecycle.CleanupExactRecordedResources(out failed);}catch(Exception e){failed=e.GetType().Name+":"+e.Message;return false;}}
        public IPreparedBrokerChild PrepareSuspended(TrustedRunRecord authorized,JObject manifest,WorkloadPolicy policy){AdapterPreflight p=preflight();if(p==null||!p.Ready)throw new BrokerException("PROFILE_FAILED","Stage B.5 launch preflight blocked: "+(p==null?"preflight returned no result":p.ToString()));TrustedLaunchMaterial m=materials.Resolve(authorized,manifest,policy);if(m==null)throw new BrokerException("PROCESS_FAILED","Trusted launch material resolver returned null.");try{child=NativePreparedChild.Create(m,policy,materials);return child;}catch(BrokerException e){if(e.Code=="CLEANUP_PENDING")nativePreparationPending=true;throw;}}
    }

    // Pre-resume native process launch is not enabled until a concrete reviewed
    // profile/ACL/VHDX provider is available. The type is the only code path permitted
    // to create a process; failure during preparation occurs before CreateProcessW.
    sealed class NativePreparedChild : IPreparedBrokerChild
    {
        const uint CreateSuspended=0x4,CreateUnicodeEnvironment=0x400,ExtendedStartupInfoPresent=0x80000;
        const uint HandleFlagInherit=1,AttributeHandleList=0x20002,AttributeSecurityCapabilities=0x20009;
        const uint TokenQuery=0x8,WaitObject0=0,WaitTimeout=258;
        const int TokenIsAppContainer=29,TokenAppContainerSid=31,TokenCapabilities=30;
        static readonly System.Collections.Generic.List<object> PendingNativeResources=new System.Collections.Generic.List<object>();
        static readonly object PendingGate=new object();
        [StructLayout(LayoutKind.Sequential)] struct SecurityAttributes { public int Length; public IntPtr SecurityDescriptor; [MarshalAs(UnmanagedType.Bool)] public bool Inherit; }
        [StructLayout(LayoutKind.Sequential,CharSet=CharSet.Unicode)] struct StartupInfo { public int Size; public string Reserved,Desktop,Title; public uint X,Y,XSize,YSize,XCountChars,YCountChars,FillAttribute,Flags; public ushort ShowWindow,Reserved2; public IntPtr Reserved2Ptr,StdInput,StdOutput,StdError; }
        [StructLayout(LayoutKind.Sequential,CharSet=CharSet.Unicode)] struct StartupInfoEx { public StartupInfo Startup; public IntPtr Attributes; }
        [StructLayout(LayoutKind.Sequential)] struct ProcessInformation { public IntPtr Process,Thread; public uint ProcessId,ThreadId; }
        [StructLayout(LayoutKind.Sequential)] struct SecurityCapabilities { public IntPtr AppContainerSid,Capabilities; public uint CapabilityCount,Reserved; }
        [DllImport("kernel32.dll",SetLastError=true)] static extern bool CreatePipe(out IntPtr read,out IntPtr write,ref SecurityAttributes attrs,uint size);
        [DllImport("kernel32.dll",SetLastError=true)] static extern bool SetHandleInformation(IntPtr handle,uint mask,uint flags);
        [DllImport("kernel32.dll",SetLastError=true)] static extern bool InitializeProcThreadAttributeList(IntPtr list,int count,int flags,ref IntPtr size);
        [DllImport("kernel32.dll",SetLastError=true)] static extern bool UpdateProcThreadAttribute(IntPtr list,uint flags,IntPtr attribute,IntPtr value,IntPtr size,IntPtr previous,IntPtr returned);
        [DllImport("kernel32.dll",SetLastError=true)] static extern void DeleteProcThreadAttributeList(IntPtr list);
        [DllImport("kernel32.dll",CharSet=CharSet.Unicode,SetLastError=true,EntryPoint="CreateProcessW")] static extern bool CreateProcess(string app,StringBuilder command,IntPtr processAttributes,IntPtr threadAttributes,bool inherit,uint flags,IntPtr environment,string cwd,ref StartupInfoEx startup,out ProcessInformation process);
        [DllImport("kernel32.dll",SetLastError=true)] static extern uint ResumeThread(IntPtr thread);
        [DllImport("kernel32.dll",SetLastError=true)] static extern uint WaitForSingleObject(IntPtr handle,uint milliseconds);
        [DllImport("kernel32.dll",SetLastError=true)] static extern bool GetExitCodeProcess(IntPtr process,out uint code);
        [DllImport("kernel32.dll",SetLastError=true)] static extern bool CloseHandle(IntPtr handle);
        [DllImport("kernel32.dll",SetLastError=true)] static extern bool IsProcessInJob(IntPtr process,IntPtr job,out bool result);
        [DllImport("advapi32.dll",SetLastError=true)] static extern bool OpenProcessToken(IntPtr process,uint access,out IntPtr token);
        [DllImport("advapi32.dll",SetLastError=true)] static extern bool GetTokenInformation(IntPtr token,int cls,IntPtr buffer,int bytes,out int needed);
        [DllImport("advapi32.dll",CharSet=CharSet.Unicode,SetLastError=true)] static extern bool ConvertStringSidToSid(string sid,out IntPtr result);
        [DllImport("advapi32.dll",SetLastError=true)] static extern bool EqualSid(IntPtr a,IntPtr b);
        [DllImport("kernel32.dll",SetLastError=true)] static extern bool GetProcessTimes(IntPtr process,out long creation,out long exit,out long kernel,out long user);
        [DllImport("kernel32.dll",CharSet=CharSet.Unicode,SetLastError=true,EntryPoint="QueryFullProcessImageNameW")] static extern bool QueryFullProcessImageName(IntPtr process,uint flags,StringBuilder path,ref uint size);
        readonly TrustedLaunchMaterial material; readonly WindowsJobObject job; readonly ITrustedLaunchMaterialProvider provider;
        readonly ProcessInformation pi; readonly ChildPipes pipes; readonly Task<int> childExit; readonly LauncherVerification verification; bool disposed;
        NativePreparedChild(TrustedLaunchMaterial m,WindowsJobObject j,ITrustedLaunchMaterialProvider p,ProcessInformation process,ChildPipes childPipes,LauncherVerification verified,long creation)
        {material=m;job=j;provider=p;pi=process;pipes=childPipes;verification=verified;ProcessId=process.ProcessId;ProcessCreationFileTime=unchecked((ulong)creation);childExit=Task.Run(delegate{uint wait=WaitForSingleObject(pi.Process,UInt32.MaxValue);if(wait!=WaitObject0)throw Win32("WaitForSingleObject(child)");uint code;if(!GetExitCodeProcess(pi.Process,out code))throw Win32("GetExitCodeProcess");return unchecked((int)code);});}
        public static NativePreparedChild Create(TrustedLaunchMaterial material,WorkloadPolicy policy,ITrustedLaunchMaterialProvider provider)
        {
            if(material==null||policy==null)throw new ArgumentNullException();
            uint expectedMemory,expectedCpu;FixedPolicy(policy.Workload,out expectedMemory,out expectedCpu);
            if(material.MaxProcesses!=1||material.JobCommitLimit!=(ulong)expectedMemory*1024UL*1024UL||material.CpuRateUnits!=expectedCpu)throw new BrokerException("POLICY_REJECTED","Launch material Job limits differ from the fixed workload policy.");
            if(!material.ExactAclAndPathIdentityVerified||material.PathGuard==null||material.Profile==null||!material.GuardHandlesReady||String.IsNullOrEmpty(material.AppContainerSid)||!String.Equals(material.Profile.Sid,material.AppContainerSid,StringComparison.OrdinalIgnoreCase)||String.IsNullOrEmpty(material.RunVolumeIdentity)||String.IsNullOrEmpty(material.ExecutableSha256)||String.IsNullOrEmpty(material.Executable)||String.IsNullOrEmpty(material.HarnessScript)||String.IsNullOrEmpty(material.WorkingDirectory)||String.IsNullOrEmpty(material.ProfileName)||material.ChildInput==null)throw new BrokerException("VERIFY_FAILED","Preflight requires Stage C.1 path identity guard, exact AppContainer profile/SID, ACL/path identity, fixed run volume, executable hash and guard evidence.");
            if(Environment.OSVersion.Platform!=PlatformID.Win32NT)throw new BrokerException("PROCESS_FAILED","Native AppContainer execution is Windows-only.");
            WindowsJobObject job=new WindowsJobObject(material.ProfileName+"-job",material.MaxProcesses,material.JobCommitLimit,material.CpuRateUnits);
            IntPtr appSid=IntPtr.Zero,attrs=IntPtr.Zero,caps=IntPtr.Zero,handles=IntPtr.Zero,environment=IntPtr.Zero;IntPtr childIn=IntPtr.Zero,parentIn=IntPtr.Zero,parentOut=IntPtr.Zero,childOut=IntPtr.Zero,parentErr=IntPtr.Zero,childErr=IntPtr.Zero;
            ProcessInformation pi=new ProcessInformation();bool created=false,assigned=false,preserveNative=false;ChildPipes parentPipes=null;
            try
            {
                // Verify executable bytes before process creation; provider has already
                // validated every path component and held its staging identity evidence.
                using(SHA256 sha=SHA256.Create())using(FileStream f=new FileStream(material.Executable,FileMode.Open,FileAccess.Read,FileShare.Read))
                {string digest=BitConverter.ToString(sha.ComputeHash(f)).Replace("-","").ToLowerInvariant();if(!String.Equals(digest,material.ExecutableSha256,StringComparison.Ordinal))throw new SecurityException("Trusted executable hash changed before launch.");}
                material.PathGuard.VerifyUnchanged();
                if(!ConvertStringSidToSid(material.AppContainerSid,out appSid))throw Win32("ConvertStringSidToSid(AppContainer)");
                SecurityAttributes sa=new SecurityAttributes{Length=Marshal.SizeOf(typeof(SecurityAttributes)),Inherit=true};
                if(!CreatePipe(out childIn,out parentIn,ref sa,0)||!CreatePipe(out parentOut,out childOut,ref sa,0)||!CreatePipe(out parentErr,out childErr,ref sa,0))throw Win32("CreatePipe(child stdio)");
                if(!SetHandleInformation(parentIn,HandleFlagInherit,0)||!SetHandleInformation(parentOut,HandleFlagInherit,0)||!SetHandleInformation(parentErr,HandleFlagInherit,0))throw Win32("SetHandleInformation(parent pipe)");
                IntPtr attrSize=IntPtr.Zero;InitializeProcThreadAttributeList(IntPtr.Zero,2,0,ref attrSize);if(attrSize==IntPtr.Zero)throw Win32("InitializeProcThreadAttributeList(size)");attrs=Marshal.AllocHGlobal(attrSize);
                if(!InitializeProcThreadAttributeList(attrs,2,0,ref attrSize))throw Win32("InitializeProcThreadAttributeList");
                SecurityCapabilities sc=new SecurityCapabilities{AppContainerSid=appSid,Capabilities=IntPtr.Zero,CapabilityCount=0};caps=Marshal.AllocHGlobal(Marshal.SizeOf(typeof(SecurityCapabilities)));Marshal.StructureToPtr(sc,caps,false);
                if(!UpdateProcThreadAttribute(attrs,0,new IntPtr(AttributeSecurityCapabilities),caps,new IntPtr(Marshal.SizeOf(typeof(SecurityCapabilities))),IntPtr.Zero,IntPtr.Zero))throw Win32("UpdateProcThreadAttribute(SECURITY_CAPABILITIES)");
                IntPtr[] inherited=new[]{childIn,childOut,childErr};handles=Marshal.AllocHGlobal(inherited.Length*IntPtr.Size);for(int i=0;i<inherited.Length;i++)Marshal.WriteIntPtr(handles,i*IntPtr.Size,inherited[i]);
                if(!UpdateProcThreadAttribute(attrs,0,new IntPtr(AttributeHandleList),handles,new IntPtr(inherited.Length*IntPtr.Size),IntPtr.Zero,IntPtr.Zero))throw Win32("UpdateProcThreadAttribute(HANDLE_LIST)");
                StartupInfoEx sx=new StartupInfoEx();sx.Startup.Size=Marshal.SizeOf(typeof(StartupInfoEx));sx.Startup.Flags=0x100;sx.Startup.StdInput=childIn;sx.Startup.StdOutput=childOut;sx.Startup.StdError=childErr;sx.Attributes=attrs;
                StringBuilder command=new StringBuilder(QuoteArg(material.Executable)+" -I -S "+QuoteArg(material.HarnessScript));
                environment=BuildEnvironment(material.Environment);
                if(!CreateProcess(material.Executable,command,IntPtr.Zero,IntPtr.Zero,true,CreateSuspended|ExtendedStartupInfoPresent|CreateUnicodeEnvironment,environment,material.WorkingDirectory,ref sx,out pi))throw Win32("CreateProcessW(CREATE_SUSPENDED, AppContainer)");created=true;
                CloseRequired(ref childIn,"CloseHandle(child stdin)");CloseRequired(ref childOut,"CloseHandle(child stdout)");CloseRequired(ref childErr,"CloseHandle(child stderr)");
                if(!job.Assign(pi.Process))throw Win32("AssignProcessToJobObject");assigned=true;
                bool inJob;if(!IsProcessInJob(pi.Process,job.Handle,out inJob))throw Win32("IsProcessInJob");if(!inJob)throw new SecurityException("Suspended process is not in the configured Job.");
                StringBuilder actualImage=new StringBuilder(32768);uint imageChars=(uint)actualImage.Capacity;if(!QueryFullProcessImageName(pi.Process,0,actualImage,ref imageChars))throw Win32("QueryFullProcessImageNameW(child)");
                if(!String.Equals(NormalizeImage(actualImage.ToString()),NormalizeImage(material.Executable),StringComparison.OrdinalIgnoreCase))throw new SecurityException("Created child image path does not match the fixed trusted interpreter path.");
                VerifyToken(pi.Process,appSid);
                job.VerifyConfiguredLimits();
                long creation,exit,kernel,user;if(!GetProcessTimes(pi.Process,out creation,out exit,out kernel,out user)||creation==0)throw Win32("GetProcessTimes(child creation identity)");
                // Retain parent pipe handles and process/thread handles. Stage D owns
                // bounded concurrent draining and the only resume call.
                parentPipes=new ChildPipes(new FileStream(new SafeFileHandle(parentIn,true),FileAccess.Write,8192,false),new FileStream(new SafeFileHandle(parentOut,true),FileAccess.Read,8192,false),new FileStream(new SafeFileHandle(parentErr,true),FileAccess.Read,8192,false));parentIn=parentOut=parentErr=IntPtr.Zero;
                LauncherVerification v=new LauncherVerification(true,true,true,true,true,true,true,true,material.GuardHandlesReady);
                NativePreparedChild result=new NativePreparedChild(material,job,provider,pi,parentPipes,v,creation);pi=new ProcessInformation();created=false;job=null;
                return result;
            }
            catch
            {
                if(created){try{if(assigned)job.TerminateJob(0xB5);else TerminateProcessSafe(pi.Process,0xB5);if(!job.WaitUntilEmpty(TimeSpan.FromSeconds(10)))throw new BrokerException("CLEANUP_PENDING","Failed launch cleanup did not verify Job emptiness; preserving staging/profile resources.");uint rootWait=WaitForSingleObject(pi.Process,10000);if(rootWait!=WaitObject0)throw new BrokerException("CLEANUP_PENDING","Root process exit was not verified after Job cleanup.");provider.CleanupAfterVerifiedJobEmpty(material);}catch{preserveNative=true;HoldPending(new object[]{material,job,pi,parentPipes,childIn,parentIn,parentOut,childOut,parentErr,childErr});throw new BrokerException("CLEANUP_PENDING","Failed launch cleanup is unverified; preserving process, Job, pipes and staging handles.");}}
                else {try{provider.CleanupAfterVerifiedJobEmpty(material);}catch{preserveNative=true;HoldPending(new object[]{material,job,pi,parentPipes,childIn,parentIn,parentOut,childOut,parentErr,childErr});throw new BrokerException("CLEANUP_PENDING","Prelaunch resource cleanup failed; preserving staging/profile resources.");}}
                throw;
            }
            finally
            {
                if(attrs!=IntPtr.Zero){DeleteProcThreadAttributeList(attrs);Marshal.FreeHGlobal(attrs);}if(caps!=IntPtr.Zero)Marshal.FreeHGlobal(caps);if(handles!=IntPtr.Zero)Marshal.FreeHGlobal(handles);if(appSid!=IntPtr.Zero)LocalFree(appSid);if(environment!=IntPtr.Zero)Marshal.FreeHGlobal(environment);
                if(!preserveNative){bool handlesClosed=true;handlesClosed=CloseIf(childIn)&&handlesClosed;handlesClosed=CloseIf(childOut)&&handlesClosed;handlesClosed=CloseIf(childErr)&&handlesClosed;handlesClosed=CloseIf(parentIn)&&handlesClosed;handlesClosed=CloseIf(parentOut)&&handlesClosed;handlesClosed=CloseIf(parentErr)&&handlesClosed;if(pi.Thread!=IntPtr.Zero&&!CloseHandle(pi.Thread)){HoldPending(pi.Thread);handlesClosed=false;}if(pi.Process!=IntPtr.Zero&&!CloseHandle(pi.Process)){HoldPending(pi.Process);handlesClosed=false;}if(job!=null)try{job.Dispose();}catch{HoldPending(new object[]{material,job,pi,parentPipes});handlesClosed=false;}if(!handlesClosed)throw new BrokerException("CLEANUP_PENDING","One or more native launch handles could not be closed; preserving a pending handle record.");}
            }
        }
        public LauncherVerification Verification{get{return verification;}} public uint ProcessId{get;private set;} public ulong ProcessCreationFileTime{get;private set;} public string JobName{get{return job.Name;}} public string JobPolicy{get{return "active=1;commit="+material.JobCommitLimit+";cpu="+material.CpuRateUnits+"";}} public string AppContainerSid{get{return material.AppContainerSid;}} public string RunVolumeIdentity{get{return material.RunVolumeIdentity;}} public string CandidateVolumeIdentity{get{return material.CandidateVolumeIdentity;}} public string[] ReservationIds{get{return material.ReservationIds??new string[0];}} public JObject InputEnvelope{get{return material.ChildInput;}} public ChildPipes Pipes{get{return pipes;}} public Task<int> ChildExit{get{return childExit;}} public IJobControl JobControl{get{return job;}}
        public uint ResumePrimaryThread(){if(disposed||pi.Thread==IntPtr.Zero)throw new ObjectDisposedException("NativePreparedChild");uint previous=ResumeThread(pi.Thread);if(previous==UInt32.MaxValue)throw Win32("ResumeThread");if(previous!=1)throw new SecurityException("Unexpected primary-thread suspend count; Job termination is required.");return previous;}
        public JObject CreateTerminalResult(SupervisionResult r,string tx,string cn,string bn){if(r==null||!r.CleanupVerified||!r.MayEmitTerminalResult)throw new BrokerException("CLEANUP_PENDING","Terminal result is forbidden without verified cleanup.");if(String.IsNullOrEmpty(r.StdoutSha256)||String.IsNullOrEmpty(r.StderrSha256))throw new BrokerException("PROCESS_FAILED","Complete output digests are unavailable.");JObject message=provider.CreateValidatedTerminalResult(material,r,tx,cn,bn);MessageSchema.Validate(message);if((string)message["type"]!="result"||(string)message["request_id"]!=tx||(string)message["client_nonce"]!=cn||(string)message["broker_nonce"]!=bn||(string)message["status"]!=r.Status.ToString()||(string)message["cleanup_state"]!="VERIFIED"||(string)message["stdout_sha256"]!=r.StdoutSha256||(string)message["stderr_sha256"]!=r.StderrSha256||(long)message["stdout_bytes"]!=r.StdoutBytes||(long)message["stderr_bytes"]!=r.StderrBytes)throw new BrokerException("PROTOCOL_ERROR","Trusted result validator produced fields inconsistent with supervised output or transaction identity.");return message;}
        public bool QueryEmpty(out uint active,out int error){try{bool empty=job.WaitUntilEmpty(TimeSpan.Zero);active=empty?0U:1U;error=0;return true;}catch(Exception e){active=UInt32.MaxValue;error=e.HResult;return false;}}
        public bool WaitUntilEmpty(TimeSpan timeout){return job.WaitUntilEmpty(timeout);}
        public bool QueryRootExited(out int error){uint wait=WaitForSingleObject(pi.Process,0);if(wait==WaitObject0){error=0;return true;}error=wait==WaitTimeout?258:Marshal.GetLastWin32Error();return false;}
        public void TerminateJob(uint code){job.TerminateJob(code);}
        public void CleanupVerifiedResources(){if(disposed)return;bool empty=false;try{empty=job.WaitUntilEmpty(TimeSpan.Zero);}catch{}int rootError;if(!empty||!QueryRootExited(out rootError)){HoldPending(this);throw new BrokerException("CLEANUP_PENDING","Retaining process, Job, pipes, profile and staging resources because Job emptiness/root exit is unverified.");}try{material.PathGuard.VerifyUnchanged();pipes.Stdin.Dispose();pipes.Stdout.Dispose();pipes.Stderr.Dispose();if(!CloseHandle(pi.Thread))throw Win32("CloseHandle(child thread)");if(!CloseHandle(pi.Process))throw Win32("CloseHandle(child process)");job.Dispose();material.PathGuard.Dispose();provider.CleanupAfterVerifiedJobEmpty(material);material.Profile.DeleteAfterVerifiedEmptyJob(true,true);material.Profile.Dispose();disposed=true;}catch(Exception e){HoldPending(this);throw new BrokerException("CLEANUP_PENDING","Process, pipe, Job, profile or staging cleanup was not fully verified; resources remain pending. "+e.GetType().Name+":"+e.Message);}}
        public void Dispose(){if(disposed)return;int error;if(!QueryRootExited(out error)||!job.WaitUntilEmpty(TimeSpan.Zero)){HoldPending(this);throw new BrokerException("CLEANUP_PENDING","Child Dispose requires root exit and verified Job emptiness.");}CleanupVerifiedResources();}
        static bool VerifyToken(IntPtr process,IntPtr expectedSid)
        {
            IntPtr token=IntPtr.Zero;try{if(!OpenProcessToken(process,TokenQuery,out token))throw Win32("OpenProcessToken(child)");int required;IntPtr b=Marshal.AllocHGlobal(4);try{if(!GetTokenInformation(token,TokenIsAppContainer,b,4,out required)||Marshal.ReadInt32(b)!=1)throw new SecurityException("TokenIsAppContainer verification failed.");}finally{Marshal.FreeHGlobal(b);}if(!GetTokenInformation(token,TokenAppContainerSid,IntPtr.Zero,0,out required)||required<IntPtr.Size)throw Win32("GetTokenInformation(TokenAppContainerSid size)");b=Marshal.AllocHGlobal(required);try{if(!GetTokenInformation(token,TokenAppContainerSid,b,required,out required))throw Win32("GetTokenInformation(TokenAppContainerSid)");IntPtr actual=Marshal.ReadIntPtr(b);if(actual==IntPtr.Zero||!EqualSid(actual,expectedSid))throw new SecurityException("AppContainer SID mismatch.");}finally{Marshal.FreeHGlobal(b);}bool sizeExpected=!GetTokenInformation(token,TokenCapabilities,IntPtr.Zero,0,out required);int sizeError=Marshal.GetLastWin32Error();if(!sizeExpected||sizeError!=122||required<4)throw new Win32Exception(sizeError,"TokenCapabilities size query did not return ERROR_INSUFFICIENT_BUFFER.");b=Marshal.AllocHGlobal(required);try{if(!GetTokenInformation(token,TokenCapabilities,b,required,out required))throw Win32("GetTokenInformation(TokenCapabilities)");if(Marshal.ReadInt32(b)!=0)throw new SecurityException("Unexpected AppContainer capability SID present.");}finally{Marshal.FreeHGlobal(b);}return true;}finally{if(token!=IntPtr.Zero)CloseHandle(token);}
        }
        static void FixedPolicy(WorkloadKind kind,out uint memoryMiB,out uint cpu){switch(kind){case WorkloadKind.ToolVerification:case WorkloadKind.ToolExecution:case WorkloadKind.WorkspaceExecution:memoryMiB=256;cpu=1000;return;case WorkloadKind.ProjectTesting:case WorkloadKind.ProjectExecution:case WorkloadKind.CandidateVerification:memoryMiB=512;cpu=1000;return;case WorkloadKind.CandidateInstall:memoryMiB=512;cpu=2000;return;default:throw new BrokerException("POLICY_REJECTED","Unknown workload Job policy.");}}
        static void HoldPending(object item){lock(PendingGate)PendingNativeResources.Add(item);}
        static string QuoteArg(string s){StringBuilder b=new StringBuilder();b.Append('"');int slashes=0;foreach(char c in s){if(c=='\\'){slashes++;continue;}if(c=='"'){b.Append('\\',slashes*2+1);b.Append('"');slashes=0;continue;}b.Append('\\',slashes);slashes=0;b.Append(c);}b.Append('\\',slashes*2);b.Append('"');return b.ToString();}
        static string NormalizeImage(string p){if(String.IsNullOrWhiteSpace(p))return "";if(p.StartsWith("\\\\?\\",StringComparison.Ordinal))p=p.Substring(4);return Path.GetFullPath(p).TrimEnd('\\');}
        static IntPtr BuildEnvironment(System.Collections.Generic.IDictionary<string,string> values){if(values==null||values.Count==0)throw new SecurityException("Explicit child environment allowlist is required.");string[] allowed={"SystemRoot","TEMP","TMP","PATH"};StringBuilder b=new StringBuilder();var seen=new System.Collections.Generic.HashSet<string>(StringComparer.OrdinalIgnoreCase);foreach(var pair in values.OrderBy(x=>x.Key,StringComparer.OrdinalIgnoreCase)){if(!allowed.Contains(pair.Key,StringComparer.OrdinalIgnoreCase)||!seen.Add(pair.Key)||String.IsNullOrEmpty(pair.Value)||pair.Key.IndexOf('=')>=0||pair.Key.IndexOf('\0')>=0||pair.Value.IndexOf('\0')>=0)throw new SecurityException("Child environment contains an unsupported, duplicate, or malformed variable.");b.Append(pair.Key).Append('=').Append(pair.Value).Append('\0');}b.Append('\0');if(b.Length>32768)throw new SecurityException("Child environment block exceeds the bounded environment limit.");return Marshal.StringToHGlobalUni(b.ToString());}
        static bool CloseIf(IntPtr h){if(h==IntPtr.Zero)return true;if(CloseHandle(h))return true;int e=Marshal.GetLastWin32Error();HoldPending(h);Console.Error.WriteLine("NATIVE_HANDLE_CLOSE_PENDING=1;WIN32="+e);return false;}
        static void CloseRequired(ref IntPtr h,string operation){if(h==IntPtr.Zero)return;if(!CloseHandle(h))throw Win32(operation);h=IntPtr.Zero;}
        static void TerminateProcessSafe(IntPtr p,uint code){if(p!=IntPtr.Zero&&!TerminateProcessNative(p,code))throw Win32("TerminateProcess(suspended child)");}
        [DllImport("kernel32.dll",SetLastError=true)] static extern bool TerminateProcessNative(IntPtr process,uint code);
        [DllImport("kernel32.dll")] static extern IntPtr LocalFree(IntPtr p);
        static Win32Exception Win32(string op){int e=Marshal.GetLastWin32Error();return new Win32Exception(e,op+" failed; Win32="+e);}
    }
}
