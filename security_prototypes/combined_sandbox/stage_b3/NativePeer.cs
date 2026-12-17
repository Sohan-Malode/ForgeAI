using System;
using System.ComponentModel;
using System.IO;
using System.Runtime.InteropServices;
using System.Security.Principal;
using System.Security.Cryptography;
using System.Security;
using System.Security.Cryptography.X509Certificates;
using System.Text;
using Microsoft.Win32.SafeHandles;
using ForgeAI.StageB2;

namespace ForgeAI.StageB3
{
    // Native transport and identity adapter for the Stage B.3 isolated prototype.
    // Production registrations must come from protected installer/service state.
    public sealed class NativePipe : Stream
    {
        private SafeFileHandle handle;
        private readonly bool server;
        public string Name { get; private set; }
        public bool IsServer { get { return server; } }
        public bool IsClosed { get { return handle == null || handle.IsClosed || handle.IsInvalid; } }

        private NativePipe(string name, SafeFileHandle pipe, bool isServer) { Name=name; handle=pipe; server=isServer; }

        public static NativePipe CreateServer(string name, string[] allowedSids)
        {
            ValidatePipeName(name);
            if (allowedSids == null || allowedSids.Length < 1 || allowedSids.Length > 8) throw new ArgumentException("A bounded explicit pipe SID allowlist is required.");
            StringBuilder sddl=new StringBuilder("D:P");
            foreach(string sid in allowedSids)
            {
                SecurityIdentifier parsed=new SecurityIdentifier(sid);
                if(parsed.IsWellKnown(WellKnownSidType.WorldSid)||parsed.IsWellKnown(WellKnownSidType.AuthenticatedUserSid)||parsed.IsWellKnown(WellKnownSidType.BuiltinUsersSid))
                    throw new ArgumentException("Broad well-known SIDs are forbidden in the pipe DACL.");
                sddl.Append("(A;;GA;;;").Append(parsed.Value).Append(')');
            }
            sddl.Append("(A;;GA;;;SY)");
            IntPtr sd=IntPtr.Zero;
            try
            {
                uint descriptorBytes;if(!Native.ConvertStringSecurityDescriptorToSecurityDescriptor(sddl.ToString(),1,out sd,out descriptorBytes))throw Win("ConvertStringSecurityDescriptorToSecurityDescriptorW");
                Native.SECURITY_ATTRIBUTES sa=new Native.SECURITY_ATTRIBUTES{Length=Marshal.SizeOf(typeof(Native.SECURITY_ATTRIBUTES)),SecurityDescriptor=sd,InheritHandle=false};
                const uint PIPE_ACCESS_DUPLEX=0x3, FILE_FLAG_FIRST_PIPE_INSTANCE=0x00080000, PIPE_REJECT_REMOTE_CLIENTS=0x8;
                IntPtr raw=Native.CreateNamedPipe(name,PIPE_ACCESS_DUPLEX|FILE_FLAG_FIRST_PIPE_INSTANCE,PIPE_REJECT_REMOTE_CLIENTS,1,64*1024,64*1024,0,ref sa);
                if(raw==Native.INVALID_HANDLE_VALUE)throw Win("CreateNamedPipeW");
                return new NativePipe(name,new SafeFileHandle(raw,true),true);
            }
            finally{if(sd!=IntPtr.Zero)Native.LocalFree(sd);}
        }

        public static NativePipe ConnectClient(string name)
        {
            ValidatePipeName(name);
            const uint GENERIC_READ=0x80000000, GENERIC_WRITE=0x40000000, OPEN_EXISTING=3;
            IntPtr raw=Native.CreateFile(name,GENERIC_READ|GENERIC_WRITE,0,IntPtr.Zero,OPEN_EXISTING,0,IntPtr.Zero);
            if(raw==Native.INVALID_HANDLE_VALUE)throw Win("CreateFileW(named pipe client)");
            return new NativePipe(name,new SafeFileHandle(raw,true),false);
        }

        public void WaitForClient()
        {
            EnsureOpen(); if(!server)throw new InvalidOperationException("Only a server pipe can accept a client.");
            if(!Native.ConnectNamedPipe(handle,IntPtr.Zero)){int error=Marshal.GetLastWin32Error();if(error!=535)throw new Win32Exception(error,"ConnectNamedPipe failed; Win32="+error);}
        }

        public uint GetPeerProcessId()
        {
            EnsureOpen();uint pid;
            bool ok=server?Native.GetNamedPipeClientProcessId(handle,out pid):Native.GetNamedPipeServerProcessId(handle,out pid);
            if(!ok)throw Win(server?"GetNamedPipeClientProcessId":"GetNamedPipeServerProcessId");
            if(pid==0)throw new IOException("Named-pipe peer PID was zero.");return pid;
        }

        // ImpersonateNamedPipeClient applies to the client that has written data.
        // Wait for at least one byte, but do not parse or accept that frame first.
        public void WaitForClientBytes(TimeSpan timeout)
        {
            EnsureOpen();if(!server||timeout<=TimeSpan.Zero||timeout>TimeSpan.FromSeconds(5))throw new ArgumentOutOfRangeException("timeout");DateTime deadline=DateTime.UtcNow+timeout;
            do{uint available;if(!Native.PeekNamedPipe(handle,IntPtr.Zero,0,IntPtr.Zero,out available,IntPtr.Zero)){int e=Marshal.GetLastWin32Error();throw new Win32Exception(e,"PeekNamedPipe failed; Win32="+e);}if(available>0)return;System.Threading.Thread.Sleep(10);}while(DateTime.UtcNow<deadline);
            throw new TimeoutException("No client authentication bytes arrived before the bounded handshake deadline.");
        }

        // Call after reading the bounded first frame, before the broker consumes
        // authorization or advances protocol state. Windows requires client data
        // to have arrived before it will provide the pipe impersonation token.
        public void VerifyImpersonatedClientToken(NativeProcessPeer processPeer,string requiredServiceSid)
        {
            VerifyImpersonatedClientTokenCore(processPeer,requiredServiceSid,true);
        }
        internal void VerifyImpersonatedClientTokenForDiagnostics(NativeProcessPeer processPeer)
        {
            VerifyImpersonatedClientTokenCore(processPeer,null,false);
        }
        private void VerifyImpersonatedClientTokenCore(NativeProcessPeer processPeer,string requiredServiceSid,bool requireServiceSid)
        {
            EnsureOpen();if(!server||processPeer==null||(requireServiceSid&&String.IsNullOrWhiteSpace(requiredServiceSid)))throw new SecurityException("Broker authentication requires a server pipe, retained process peer, and registered service SID.");
            if(!Native.ImpersonateNamedPipeClient(handle))throw Win("ImpersonateNamedPipeClient");SafeAccessTokenHandle token=null;Exception failure=null;
            try
            {
                if(!Native.OpenThreadToken(Native.GetCurrentThread(),0x0008,true,out token))throw Win("OpenThreadToken(pipe client)");
                string user=NativeProcessPeer.ReadUserSidForToken(token);uint session=NativeProcessPeer.ReadSessionIdForToken(token),integrity=NativeProcessPeer.ReadIntegrityRidForToken(token);
                if(requireServiceSid&&!NativeProcessPeer.TokenHasEnabledGroup(token,requiredServiceSid))throw new SecurityException("Impersonated pipe token lacks the expected enabled backend service SID.");
                if(!String.Equals(user,processPeer.Identity.TokenSid,StringComparison.OrdinalIgnoreCase)||session!=processPeer.Identity.SessionId||integrity!=processPeer.Identity.IntegrityRid||(requireServiceSid&&!String.Equals(requiredServiceSid,processPeer.Identity.ServiceSid,StringComparison.OrdinalIgnoreCase)))throw new SecurityException("Impersonated pipe token does not match the retained client process token identity.");
            }
            catch(Exception e){failure=e;}
            finally
            {
                if(token!=null)token.Dispose();bool reverted=Native.RevertToSelf();if(!reverted){Win32Exception revert=Win("RevertToSelf after pipe authentication");throw new SecurityException("Pipe client impersonation could not be reverted; connection must be discarded.",revert);}
            }
            if(failure!=null)throw failure;
        }

        public override int Read(byte[] buffer,int offset,int count)
        {
            EnsureOpen();ValidateBuffer(buffer,offset,count);if(count==0)return 0;uint read;
            if(!Native.ReadFile(handle,buffer,checked((uint)count),out read,IntPtr.Zero)){int error=Marshal.GetLastWin32Error();if(error==109||error==233)return 0;throw new Win32Exception(error,"ReadFile(named pipe) failed; Win32="+error);}
            return checked((int)read);
        }
        public override void Write(byte[] buffer,int offset,int count)
        {
            EnsureOpen();ValidateBuffer(buffer,offset,count);int done=0;
            while(done<count){uint written;if(!Native.WriteFile(handle,buffer,checked((uint)(count-done)),out written,IntPtr.Zero)){int error=Marshal.GetLastWin32Error();throw new Win32Exception(error,"WriteFile(named pipe) failed; Win32="+error);}if(written==0)throw new IOException("WriteFile(named pipe) made no progress.");done+=checked((int)written);}
        }
        public override void Flush(){EnsureOpen();if(!Native.FlushFileBuffers(handle))throw Win("FlushFileBuffers(named pipe)");}
        protected override void Dispose(bool disposing){if(disposing&&handle!=null){handle.Dispose();handle=null;}base.Dispose(disposing);}
        public override bool CanRead{get{return !IsClosed;}} public override bool CanWrite{get{return !IsClosed;}} public override bool CanSeek{get{return false;}}
        public override long Length{get{throw new NotSupportedException();}} public override long Position{get{throw new NotSupportedException();}set{throw new NotSupportedException();}}
        public override long Seek(long o,SeekOrigin so){throw new NotSupportedException();} public override void SetLength(long v){throw new NotSupportedException();}
        internal SafeFileHandle DangerousHandle{get{EnsureOpen();return handle;}}
        private void EnsureOpen(){if(IsClosed)throw new ObjectDisposedException("NativePipe");}
        private static void ValidatePipeName(string name){if(String.IsNullOrWhiteSpace(name)||!name.StartsWith(@"\\.\pipe\ForgeAI.StageB3.",StringComparison.Ordinal)||name.Length>240||name.IndexOfAny(new[]{'/','\0'})>=0)throw new ArgumentException("Pipe name must use the bounded ForgeAI Stage B.3 local namespace.");}
        private static void ValidateBuffer(byte[] b,int o,int c){if(b==null||o<0||c<0||o>b.Length-c)throw new ArgumentOutOfRangeException();}
        private static Win32Exception Win(string api){int e=Marshal.GetLastWin32Error();return new Win32Exception(e,api+" failed; Win32="+e);}
    }

    // Retains the exact process object selected by the pipe PID. PID reuse cannot
    // retarget this SafeProcessHandle; IsSignaled and creation FILETIME are checked
    // before every protocol step by callers.
    public sealed class NativeProcessPeer : IRetainedProcessPeer
    {
        private SafeProcessHandle process;
        private readonly ProcessIdentity identity;
        private readonly ulong creationFileTime;
        public ProcessIdentity Identity { get { return identity; } }
        public bool IsSignaled { get { if(process==null||process.IsClosed||process.IsInvalid)return true;uint result=Native.WaitForSingleObject(process,0);if(result==0)return true;if(result==0x00000102)return false;if(result==0xFFFFFFFF)throw Win("WaitForSingleObject(peer process)");throw new SecurityException("Unexpected wait status while checking the retained peer process."); } }
        public bool HandleClosed { get { return process==null||process.IsClosed; } }

        private NativeProcessPeer(SafeProcessHandle h,ProcessIdentity i,ulong creation){process=h;identity=i;creationFileTime=creation;}

        public static NativeProcessPeer AuthenticatePipeProcessPeer(NativePipe pipe,ServiceIdentityRegistration registered)
        {
            if(pipe==null||registered==null)throw new ArgumentNullException();
            if(String.IsNullOrWhiteSpace(registered.ServiceSid)||String.IsNullOrWhiteSpace(registered.ServiceInstanceId)||String.IsNullOrWhiteSpace(registered.ImageSha256)||String.IsNullOrWhiteSpace(registered.SignatureIdentity))
                throw new SecurityException("A protected service registration including SID, instance, image hash, and signer identity is required.");
            uint pid=pipe.GetPeerProcessId();NativeProcessPeer peer=OpenAndCapture(pid,registered.ServiceSid,registered.ServiceInstanceId,true);
            try{ValidatePipePidBinding(peer,pid);PeerAuthenticator.Authenticate(peer,pid,registered);peer.Revalidate();return peer;}catch{peer.Dispose();throw;}
        }

        // Used by non-service feasibility tests only. It captures genuine Windows
        // process/token/file evidence but deliberately does not claim service authentication.
        internal static NativeProcessPeer CaptureForDiagnostics(uint pid)
        {return OpenAndCapture(pid,null,null,false);}

        public static void ValidatePipePidBinding(IRetainedProcessPeer peer,uint pipePid)
        {if(peer==null||peer.Identity==null||pipePid==0||peer.IsSignaled||peer.Identity.ProcessId!=pipePid||peer.Identity.CreationFileTime==0)throw new BrokerException("PEER_INVALID","Pipe PID does not bind to a live retained process handle and creation identity.");}

        public void Revalidate()
        {
            if(IsSignaled)throw new BrokerException("PEER_EXITED","Retained named-pipe peer process has exited.");
            ulong now=ReadCreationTime(process);if(now==0||now!=creationFileTime||now!=identity.CreationFileTime)throw new BrokerException("PEER_INVALID","Retained process creation identity changed or could not be verified.");
            PeerAuthenticator.RequireStillLive(this);
        }

        public void Dispose(){if(process!=null){process.Dispose();process=null;}}

        private static NativeProcessPeer OpenAndCapture(uint pid,string expectedServiceSid,string serviceInstance,bool requireTrustedSignature=false)
        {
            const uint PROCESS_QUERY_LIMITED_INFORMATION=0x1000,SYNCHRONIZE=0x00100000,TOKEN_QUERY=0x0008;
            SafeProcessHandle p=Native.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION|SYNCHRONIZE,false,pid);
            if(p==null||p.IsInvalid)throw Win("OpenProcess(peer PID)");
            try
            {
                uint actualPid=Native.GetProcessId(p);if(actualPid==0||actualPid!=pid)throw new BrokerException("PEER_INVALID","Process handle PID does not match the named-pipe peer PID.");
                ulong created=ReadCreationTime(p);if(created==0)throw new BrokerException("PEER_INVALID","Process creation FILETIME is unavailable.");
                SafeAccessTokenHandle token;if(!Native.OpenProcessToken(p,TOKEN_QUERY,out token))throw Win("OpenProcessToken(peer)");
                using(token)
                {
                    string userSid=ReadUserSid(token);uint session=ReadSessionId(token),integrity=ReadIntegrityRid(token);string serviceSid=null;
                    if(!String.IsNullOrEmpty(expectedServiceSid)){if(!HasEnabledGroup(token,expectedServiceSid))throw new BrokerException("PEER_INVALID","Peer token does not contain the registered service SID as an enabled group.");serviceSid=expectedServiceSid;}
                    string image=ReadImagePath(p);string fileId,imageHash,signer;
                    ReadImageEvidence(image,requireTrustedSignature,out fileId,out imageHash,out signer);
                    ProcessIdentity i=new ProcessIdentity(actualPid,created,userSid,serviceSid,serviceInstance,image,fileId,imageHash,signer,session,integrity);
                    return new NativeProcessPeer(p,i,created);
                }
            }
            catch{p.Dispose();throw;}
        }

        private static string ReadUserSid(SafeAccessTokenHandle token){byte[] b=TokenInfo(token,1);GCHandle pin=GCHandle.Alloc(b,GCHandleType.Pinned);try{return SidToString(Marshal.ReadIntPtr(pin.AddrOfPinnedObject()));}finally{pin.Free();}}
        private static uint ReadSessionId(SafeAccessTokenHandle token){byte[] b=TokenInfo(token,12);return BitConverter.ToUInt32(b,0);}
        private static uint ReadIntegrityRid(SafeAccessTokenHandle token){byte[] b=TokenInfo(token,25);GCHandle pin=GCHandle.Alloc(b,GCHandleType.Pinned);try{IntPtr sid=Marshal.ReadIntPtr(pin.AddrOfPinnedObject());if(sid==IntPtr.Zero||!Native.IsValidSid(sid))throw new SecurityException("Invalid token integrity SID.");IntPtr count=Native.GetSidSubAuthorityCount(sid);if(count==IntPtr.Zero)throw Win("GetSidSubAuthorityCount");byte n=Marshal.ReadByte(count);if(n==0)throw new SecurityException("Token integrity SID has no subauthorities.");IntPtr rid=Native.GetSidSubAuthority(sid,(uint)(n-1));if(rid==IntPtr.Zero)throw Win("GetSidSubAuthority");return unchecked((uint)Marshal.ReadInt32(rid));}finally{pin.Free();}}
        private static bool HasEnabledGroup(SafeAccessTokenHandle token,string expectedSid){byte[] b=TokenInfo(token,2);GCHandle pin=GCHandle.Alloc(b,GCHandleType.Pinned);try{IntPtr start=pin.AddrOfPinnedObject();uint count=unchecked((uint)Marshal.ReadInt32(start));int offset=Marshal.OffsetOf(typeof(Native.TOKEN_GROUPS_ONE),"First").ToInt32(),size=Marshal.SizeOf(typeof(Native.SID_AND_ATTRIBUTES));for(uint n=0;n<count;n++){IntPtr item=IntPtr.Add(start,checked(offset+(int)n*size));IntPtr sid=Marshal.ReadIntPtr(item);uint attributes=unchecked((uint)Marshal.ReadInt32(item,IntPtr.Size));if(sid!=IntPtr.Zero&&(attributes&0x4)!=0&&String.Equals(SidToString(sid),expectedSid,StringComparison.OrdinalIgnoreCase))return true;}return false;}finally{pin.Free();}}
        internal static string ReadUserSidForToken(SafeAccessTokenHandle token){return ReadUserSid(token);} internal static uint ReadSessionIdForToken(SafeAccessTokenHandle token){return ReadSessionId(token);} internal static uint ReadIntegrityRidForToken(SafeAccessTokenHandle token){return ReadIntegrityRid(token);} internal static bool TokenHasEnabledGroup(SafeAccessTokenHandle token,string sid){return HasEnabledGroup(token,sid);}
        private static byte[] TokenInfo(SafeAccessTokenHandle token,int kind){int need;if(Native.GetTokenInformation(token,kind,null,0,out need)||Marshal.GetLastWin32Error()!=122||need<=0||need>1024*1024)throw Win("GetTokenInformation(size)");byte[] b=new byte[need];if(!Native.GetTokenInformation(token,kind,b,need,out need))throw Win("GetTokenInformation");return b;}
        private static string SidToString(IntPtr sid){if(sid==IntPtr.Zero||!Native.IsValidSid(sid))throw new SecurityException("Invalid token SID.");IntPtr text;if(!Native.ConvertSidToStringSid(sid,out text))throw Win("ConvertSidToStringSidW");try{return Marshal.PtrToStringUni(text);}finally{Native.LocalFree(text);}}
        private static string ReadImagePath(SafeProcessHandle p){int size=32768;StringBuilder path=new StringBuilder(size);if(!Native.QueryFullProcessImageName(p,0,path,ref size))throw Win("QueryFullProcessImageNameW");if(size<=0||size>=path.Capacity)throw new SecurityException("Peer image path was empty or truncated.");return path.ToString();}
        private static ulong ReadCreationTime(SafeProcessHandle p){Native.FILETIME creation,exit,kernel,user;if(!Native.GetProcessTimes(p,out creation,out exit,out kernel,out user))throw Win("GetProcessTimes");return ((ulong)creation.High<<32)|creation.Low;}
        private static void ReadImageEvidence(string path,bool requireTrustedSignature,out string identity,out string hash,out string signer)
        {
            const uint GENERIC_READ=0x80000000,FILE_SHARE_READ=1,OPEN_EXISTING=3,FILE_FLAG_SEQUENTIAL_SCAN=0x08000000,FILE_FLAG_OPEN_REPARSE_POINT=0x00200000;
            IntPtr raw=Native.CreateFile(path,GENERIC_READ,FILE_SHARE_READ,IntPtr.Zero,OPEN_EXISTING,FILE_FLAG_SEQUENTIAL_SCAN|FILE_FLAG_OPEN_REPARSE_POINT,IntPtr.Zero);
            if(raw==Native.INVALID_HANDLE_VALUE)throw Win("CreateFileW(peer image)");
            using(SafeFileHandle f=new SafeFileHandle(raw,true))
            {
                Native.BY_HANDLE_FILE_INFORMATION info;if(!Native.GetFileInformationByHandle(f,out info))throw Win("GetFileInformationByHandle(peer image)");
                if((info.FileAttributes&0x400)!=0)throw new SecurityException("Peer executable is a reparse point.");
                identity=info.VolumeSerialNumber.ToString("X8")+":"+info.FileIndexHigh.ToString("X8")+info.FileIndexLow.ToString("X8");
                IntPtr duplicate;if(!Native.DuplicateHandle(Native.GetCurrentProcess(),f,Native.GetCurrentProcess(),out duplicate,0,false,2))throw Win("DuplicateHandle(peer image hash)");
                using(SafeFileHandle copy=new SafeFileHandle(duplicate,true))using(FileStream stream=new FileStream(copy,FileAccess.Read,64*1024,false))using(SHA256 sha=SHA256.Create())hash=Hex(sha.ComputeHash(stream));
                long position;if(!Native.SetFilePointerEx(f,0,out position,0))throw Win("SetFilePointerEx(peer image)");
                signer=VerifyAuthenticode(path,requireTrustedSignature,f);
            }
        }
        private static string VerifyAuthenticode(string path,bool required,SafeFileHandle imageHandle)
        {
            Guid action=new Guid("00AAC56B-CD44-11D0-8CC2-00C04FC295EE");IntPtr filePath=Marshal.StringToHGlobalUni(path),fileInfoPtr=IntPtr.Zero;Native.WINTRUST_FILE_INFO fi=new Native.WINTRUST_FILE_INFO{cbStruct=(uint)Marshal.SizeOf(typeof(Native.WINTRUST_FILE_INFO)),pcwszFilePath=filePath,hFile=imageHandle.DangerousGetHandle()};
            try{fileInfoPtr=Marshal.AllocHGlobal(Marshal.SizeOf(typeof(Native.WINTRUST_FILE_INFO)));Marshal.StructureToPtr(fi,fileInfoPtr,false);Native.WINTRUST_DATA wd=new Native.WINTRUST_DATA{cbStruct=(uint)Marshal.SizeOf(typeof(Native.WINTRUST_DATA)),dwUIChoice=2,fdwRevocationChecks=0,dwUnionChoice=1,pFile=fileInfoPtr,dwStateAction=1,dwProvFlags=0x00001000};int status=Native.WinVerifyTrust(IntPtr.Zero,ref action,ref wd);wd.dwStateAction=2;Native.WinVerifyTrust(IntPtr.Zero,ref action,ref wd);if(status!=0){if(required)throw new SecurityException("WinVerifyTrust rejected or could not verify peer image; HRESULT=0x"+unchecked((uint)status).ToString("X8"));return null;}using(X509Certificate cert=X509Certificate.CreateFromSignedFile(path))using(X509Certificate2 cert2=new X509Certificate2(cert))return cert2.Thumbprint;}catch(SecurityException){throw;}catch(Exception e){if(required)throw new SecurityException("Peer image signer identity is unavailable.",e);return null;}finally{if(fileInfoPtr!=IntPtr.Zero)Marshal.FreeHGlobal(fileInfoPtr);Marshal.FreeHGlobal(filePath);}
        }
        private static string Hex(byte[] b){return BitConverter.ToString(b).Replace("-","").ToLowerInvariant();}
        private static Win32Exception Win(string api){int e=Marshal.GetLastWin32Error();return new Win32Exception(e,api+" failed; Win32="+e);}
    }

    internal static class Native
    {
        internal static readonly IntPtr INVALID_HANDLE_VALUE=new IntPtr(-1);
        [StructLayout(LayoutKind.Sequential)] internal struct SECURITY_ATTRIBUTES{public int Length;public IntPtr SecurityDescriptor;[MarshalAs(UnmanagedType.Bool)]public bool InheritHandle;}
        [StructLayout(LayoutKind.Sequential)] internal struct FILETIME{public uint Low,High;}
        [StructLayout(LayoutKind.Sequential)] internal struct BY_HANDLE_FILE_INFORMATION{public uint FileAttributes;public FILETIME CreationTime,LastAccessTime,LastWriteTime;public uint VolumeSerialNumber,FileSizeHigh,FileSizeLow,NumberOfLinks,FileIndexHigh,FileIndexLow;}
        [StructLayout(LayoutKind.Sequential)] internal struct SID_AND_ATTRIBUTES{public IntPtr Sid;public uint Attributes;}
        [StructLayout(LayoutKind.Sequential)] internal struct TOKEN_GROUPS_ONE{public uint GroupCount;public SID_AND_ATTRIBUTES First;}
        [StructLayout(LayoutKind.Sequential)] internal struct WINTRUST_FILE_INFO{public uint cbStruct;public IntPtr pcwszFilePath,hFile,pgKnownSubject;}
        [StructLayout(LayoutKind.Sequential)] internal struct WINTRUST_DATA{public uint cbStruct;public IntPtr pPolicyCallbackData,pSIPClientData;public uint dwUIChoice,fdwRevocationChecks,dwUnionChoice;public IntPtr pFile;public uint dwStateAction;public IntPtr hWVTStateData,pwszURLReference;public uint dwProvFlags,dwUIContext;}
        [DllImport("kernel32.dll",CharSet=CharSet.Unicode,SetLastError=true,EntryPoint="CreateNamedPipeW")]internal static extern IntPtr CreateNamedPipe(string name,uint openMode,uint pipeMode,uint maxInstances,uint outBuffer,uint inBuffer,uint timeout,ref SECURITY_ATTRIBUTES sa);
        [DllImport("kernel32.dll",CharSet=CharSet.Unicode,SetLastError=true,EntryPoint="CreateFileW")]internal static extern IntPtr CreateFile(string name,uint access,uint share,IntPtr security,uint creation,uint flags,IntPtr template);
        [DllImport("advapi32.dll",CharSet=CharSet.Unicode,SetLastError=true,EntryPoint="ConvertStringSecurityDescriptorToSecurityDescriptorW")]internal static extern bool ConvertStringSecurityDescriptorToSecurityDescriptor(string sddl,uint revision,out IntPtr descriptor,out uint size);
        [DllImport("kernel32.dll",SetLastError=true)]internal static extern IntPtr LocalFree(IntPtr p);
        [DllImport("kernel32.dll",SetLastError=true)]internal static extern bool ConnectNamedPipe(SafeFileHandle pipe,IntPtr overlapped);
        [DllImport("kernel32.dll",SetLastError=true)]internal static extern bool GetNamedPipeClientProcessId(SafeFileHandle pipe,out uint pid);
        [DllImport("kernel32.dll",SetLastError=true)]internal static extern bool GetNamedPipeServerProcessId(SafeFileHandle pipe,out uint pid);
        [DllImport("kernel32.dll",SetLastError=true)]internal static extern bool ReadFile(SafeFileHandle h,byte[] b,uint n,out uint read,IntPtr overlapped);
        [DllImport("kernel32.dll",SetLastError=true)]internal static extern bool WriteFile(SafeFileHandle h,byte[] b,uint n,out uint written,IntPtr overlapped);
        [DllImport("kernel32.dll",SetLastError=true)]internal static extern bool FlushFileBuffers(SafeFileHandle h);
        [DllImport("kernel32.dll",SetLastError=true)]internal static extern bool PeekNamedPipe(SafeFileHandle pipe,IntPtr buffer,uint size,IntPtr read,out uint available,IntPtr leftThisMessage);
        [DllImport("advapi32.dll",SetLastError=true)]internal static extern bool ImpersonateNamedPipeClient(SafeFileHandle pipe);
        [DllImport("advapi32.dll",SetLastError=true)]internal static extern bool OpenThreadToken(IntPtr thread,uint access,[MarshalAs(UnmanagedType.Bool)]bool openAsSelf,out SafeAccessTokenHandle token);
        [DllImport("kernel32.dll")]internal static extern IntPtr GetCurrentThread();
        [DllImport("advapi32.dll",SetLastError=true)]internal static extern bool RevertToSelf();
        [DllImport("kernel32.dll",SetLastError=true)]internal static extern SafeProcessHandle OpenProcess(uint access,[MarshalAs(UnmanagedType.Bool)]bool inherit,uint pid);
        [DllImport("kernel32.dll",SetLastError=true)]internal static extern IntPtr GetCurrentProcess();
        [DllImport("kernel32.dll",SetLastError=true)]internal static extern bool DuplicateHandle(IntPtr sourceProcess,SafeFileHandle sourceHandle,IntPtr targetProcess,out IntPtr targetHandle,uint access,[MarshalAs(UnmanagedType.Bool)]bool inherit,uint options);
        [DllImport("kernel32.dll",SetLastError=true)]internal static extern uint GetProcessId(SafeProcessHandle process);
        [DllImport("kernel32.dll",SetLastError=true)]internal static extern uint WaitForSingleObject(SafeProcessHandle h,uint milliseconds);
        [DllImport("kernel32.dll",SetLastError=true)]internal static extern bool GetProcessTimes(SafeProcessHandle h,out FILETIME creation,out FILETIME exit,out FILETIME kernel,out FILETIME user);
        [DllImport("kernel32.dll",CharSet=CharSet.Unicode,SetLastError=true,EntryPoint="QueryFullProcessImageNameW")]internal static extern bool QueryFullProcessImageName(SafeProcessHandle h,uint flags,StringBuilder path,ref int size);
        [DllImport("advapi32.dll",SetLastError=true)]internal static extern bool OpenProcessToken(SafeProcessHandle p,uint access,out SafeAccessTokenHandle token);
        [DllImport("advapi32.dll",SetLastError=true)]internal static extern bool GetTokenInformation(SafeAccessTokenHandle token,int kind,byte[] buffer,int size,out int needed);
        [DllImport("advapi32.dll",CharSet=CharSet.Unicode,SetLastError=true,EntryPoint="ConvertSidToStringSidW")]internal static extern bool ConvertSidToStringSid(IntPtr sid,out IntPtr text);
        [DllImport("advapi32.dll",SetLastError=true)]internal static extern bool IsValidSid(IntPtr sid);
        [DllImport("advapi32.dll",SetLastError=true)]internal static extern IntPtr GetSidSubAuthorityCount(IntPtr sid);
        [DllImport("advapi32.dll",SetLastError=true)]internal static extern IntPtr GetSidSubAuthority(IntPtr sid,uint index);
        [DllImport("kernel32.dll",SetLastError=true)]internal static extern bool GetFileInformationByHandle(SafeFileHandle h,out BY_HANDLE_FILE_INFORMATION info);
        [DllImport("kernel32.dll",SetLastError=true)]internal static extern bool SetFilePointerEx(SafeFileHandle h,long distance,out long newPosition,uint moveMethod);
        [DllImport("wintrust.dll",SetLastError=true,ExactSpelling=true)]internal static extern int WinVerifyTrust(IntPtr hwnd,[In]ref Guid action,[In,Out]ref WINTRUST_DATA data);
    }
}
