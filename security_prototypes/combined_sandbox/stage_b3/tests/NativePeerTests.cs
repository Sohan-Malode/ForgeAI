using System;
using System.Diagnostics;
using System.IO;
using System.Security.Principal;
using System.Security.Cryptography;
using System.Threading;
using System.Threading.Tasks;
using Newtonsoft.Json.Linq;
using ForgeAI.StageD;
using ForgeAI.StageB3;
using ForgeAI.StageB2;

internal static class NativePeerTests
{
    private static int passed,failed,skipped,inconclusive;
    private static string exe;
    private static void Check(string name,Action test){try{test();passed++;Console.WriteLine("PASS "+name);}catch(Exception e){failed++;Console.WriteLine("FAIL "+name+" :: "+e.GetType().Name+":"+e.Message);}}
    private static void Inconclusive(string name,string reason){inconclusive++;Console.WriteLine("INCONCLUSIVE "+name+" :: "+reason);}
    private static void Throws<T>(Action action)where T:Exception{try{action();}catch(T){return;}throw new Exception("Expected "+typeof(T).Name);}
    private static string B64(byte[] b){return Convert.ToBase64String(b).TrimEnd('=').Replace('+','-').Replace('/','_');}
    private static JObject Launch(Guid tx,string handle,string nonce){return new JObject{{"protocol_version",1},{"type","launch"},{"request_id",tx.ToString("D")},{"run_handle",handle},{"client_nonce",nonce}};}
    private static JObject Ack(JObject launch,string brokerNonce,uint pid,string sid,string instance,string hash){return new JObject{{"protocol_version",1},{"type","hello_ack"},{"request_id",(string)launch["request_id"]},{"client_nonce",(string)launch["client_nonce"]},{"broker_nonce",brokerNonce},{"broker_service_instance_id",instance},{"service_pid",pid},{"service_sid",sid},{"service_version","prototype"},{"image_sha256",hash}};}
    private static Process StartChild(string name,string mode){ProcessStartInfo s=new ProcessStartInfo{FileName=exe,Arguments="--pipe-client "+name+" "+mode,UseShellExecute=false,CreateNoWindow=true,WorkingDirectory=Path.GetDirectoryName(exe)};return Process.Start(s);}
    private static void StopChild(Process child){if(child==null)return;try{if(!child.HasExited)child.Kill();child.WaitForExit(5000);}catch{}}
    private static void Child(string[] args)
    {
        using(NativePipe pipe=NativePipe.ConnectClient(args[1]))
        {
            if(args[2]=="disconnect")return;
            byte[] handle=new byte[32],nonce=new byte[32];using(RandomNumberGenerator rng=RandomNumberGenerator.Create()){rng.GetBytes(handle);rng.GetBytes(nonce);}
            JObject launch=Launch(Guid.NewGuid(),B64(handle),B64(nonce));FrameCodec.Write(pipe,launch);
            JObject ack=FrameCodec.Read(pipe,FrameSlot.HelloAck);if((string)ack["type"]!="hello_ack"||(string)ack["request_id"]!=(string)launch["request_id"]||(string)ack["client_nonce"]!=(string)launch["client_nonce"])Environment.Exit(9);
            if(args[2]=="hold")Thread.Sleep(Timeout.Infinite);
        }
    }
    private static int Main(string[] args)
    {
        if(args.Length>0&&args[0]=="--pipe-client"){try{Child(args);return 0;}catch(Exception e){Console.Error.WriteLine("PIPE_CLIENT_ERROR="+e.GetType().Name+":"+e.Message);return 2;}}
        exe=Path.GetFullPath(System.Reflection.Assembly.GetExecutingAssembly().Location);
        if(!Environment.OSVersion.Platform.ToString().StartsWith("Win",StringComparison.OrdinalIgnoreCase)){Console.WriteLine("STAGE_B3_SUMMARY=passed:0 failed:0 skipped:0 inconclusive:1");Console.WriteLine("INCONCLUSIVE=Windows named-pipe APIs unavailable");return 0;}
        string sid=WindowsIdentity.GetCurrent().User.Value;

        Check("real local named-pipe peer PID, retained handle, token, creation time and image evidence",delegate
        {
            string name=@"\\.\pipe\ForgeAI.StageB3."+Guid.NewGuid().ToString("N");using(NativePipe server=NativePipe.CreateServer(name,new[]{sid}))using(Process child=StartChild(name,"exit"))
            {
                try{server.WaitForClient();uint pipePid=server.GetPeerProcessId();if(pipePid!=(uint)child.Id)throw new Exception("GetNamedPipeClientProcessId mismatch");
                using(NativeProcessPeer peer=NativeProcessPeer.CaptureForDiagnostics(pipePid))
                {
                    NativeProcessPeer.ValidatePipePidBinding(peer,pipePid);if(peer.Identity.CreationFileTime==0||peer.Identity.TokenSid!=sid||String.IsNullOrEmpty(peer.Identity.ImageFileIdentity)||peer.Identity.ImageSha256.Length!=64||!String.Equals(peer.Identity.ImagePath,exe,StringComparison.OrdinalIgnoreCase))throw new Exception("Native identity mismatch: creation="+peer.Identity.CreationFileTime+" token="+peer.Identity.TokenSid+" expected_token="+sid+" file_id="+peer.Identity.ImageFileIdentity+" sha256_length="+(peer.Identity.ImageSha256==null?-1:peer.Identity.ImageSha256.Length)+" image="+peer.Identity.ImagePath+" expected_image="+exe);
                    server.WaitForClientBytes(TimeSpan.FromSeconds(5));JObject launch=FrameCodec.Read(server,FrameSlot.Launch);server.VerifyImpersonatedClientTokenForDiagnostics(peer);FrameCodec.Write(server,Ack(launch,B64(new byte[32]),(uint)Process.GetCurrentProcess().Id,sid,Guid.NewGuid().ToString("D"),new string('a',64)));
                    child.WaitForExit(5000);if(!child.HasExited||child.ExitCode!=0)throw new Exception("Benign pipe client did not exit normally");Throws<BrokerException>(delegate{peer.Revalidate();});
                }
                }finally{StopChild(child);}
            }
        });

        Check("unexpected client PID is rejected against the actual pipe identity",delegate
        {
            string name=@"\\.\pipe\ForgeAI.StageB3."+Guid.NewGuid().ToString("N");using(NativePipe server=NativePipe.CreateServer(name,new[]{sid}))using(Process child=StartChild(name,"hold"))
            {try{server.WaitForClient();uint actual=server.GetPeerProcessId();using(NativeProcessPeer peer=NativeProcessPeer.CaptureForDiagnostics(actual)){Throws<BrokerException>(delegate{NativeProcessPeer.ValidatePipePidBinding(peer,actual+1);});child.Kill();child.WaitForExit(5000);Throws<BrokerException>(delegate{peer.Revalidate();});}}finally{StopChild(child);}}
        });

        Check("client disconnect during authentication fails closed and closes retained handles",delegate
        {
            string name=@"\\.\pipe\ForgeAI.StageB3."+Guid.NewGuid().ToString("N");using(NativePipe server=NativePipe.CreateServer(name,new[]{sid}))using(Process child=StartChild(name,"disconnect"))
            {try{server.WaitForClient();uint pid=server.GetPeerProcessId();using(NativeProcessPeer peer=NativeProcessPeer.CaptureForDiagnostics(pid)){child.WaitForExit(5000);if(!child.HasExited)throw new Exception("disconnecting child remained alive");Throws<ProtocolException>(delegate{FrameCodec.Read(server,FrameSlot.Launch);});Throws<BrokerException>(delegate{peer.Revalidate();});}}finally{StopChild(child);}}
        });

        Check("retained broker process handle detects authenticated-session termination",delegate
        {
            string name=@"\\.\pipe\ForgeAI.StageB3."+Guid.NewGuid().ToString("N");using(NativePipe server=NativePipe.CreateServer(name,new[]{sid}))using(Process child=StartChild(name,"hold"))
            {try{server.WaitForClient();uint pid=server.GetPeerProcessId();using(NativeProcessPeer peer=NativeProcessPeer.CaptureForDiagnostics(pid)){server.WaitForClientBytes(TimeSpan.FromSeconds(5));JObject launch=FrameCodec.Read(server,FrameSlot.Launch);FrameCodec.Write(server,Ack(launch,B64(new byte[32]),(uint)Process.GetCurrentProcess().Id,sid,Guid.NewGuid().ToString("D"),new string('b',64)));Thread.Sleep(100);child.Kill();child.WaitForExit(5000);Throws<BrokerException>(delegate{peer.Revalidate();});}}finally{StopChild(child);}}
        });

        Check("pipe and retained process handles close after successful and failed identity paths",delegate
        {
            string name=@"\\.\pipe\ForgeAI.StageB3."+Guid.NewGuid().ToString("N");NativePipe server=NativePipe.CreateServer(name,new[]{sid});Process child=null;NativeProcessPeer peer=null;
            try{child=StartChild(name,"hold");server.WaitForClient();uint pid=server.GetPeerProcessId();peer=NativeProcessPeer.CaptureForDiagnostics(pid);Throws<BrokerException>(delegate{NativeProcessPeer.ValidatePipePidBinding(peer,pid+1);});child.Kill();child.WaitForExit(5000);Throws<BrokerException>(delegate{peer.Revalidate();});}
            finally{if(peer!=null)peer.Dispose();StopChild(child);server.Dispose();}
            if(peer!=null&&!peer.HandleClosed)throw new Exception("retained process handle remained open");if(!server.IsClosed)throw new Exception("named-pipe handle remained open");
        });

        Check("invalid transaction, nonce, replay and protocol sequence rejected by Stage D state machine",delegate
        {
            byte[] h=new byte[32],n=new byte[32],bn=new byte[32];new Random(1).NextBytes(h);new Random(2).NextBytes(n);new Random(3).NextBytes(bn);JObject launch=Launch(Guid.NewGuid(),B64(h),B64(n));LaunchExchange x=new LaunchExchange();x.Begin(launch);Throws<ProtocolException>(delegate{x.Begin(launch);});JObject ack=Ack(launch,B64(bn),(uint)Process.GetCurrentProcess().Id,sid,Guid.NewGuid().ToString("D"),new string('c',64));x.AcceptAcknowledgement(ack);
            JObject manifest=new JObject{{"workload","tool_execution"},{"content_entries",new JArray()}};string digest=BitConverter.ToString(System.Security.Cryptography.SHA256.Create().ComputeHash(StrictJson.CanonicalManifestBytes(manifest))).Replace("-","").ToLowerInvariant();
            JObject wrongTx=new JObject{{"protocol_version",1},{"type","resolved_manifest"},{"request_id",Guid.NewGuid().ToString("D")},{"client_nonce",B64(n)},{"broker_nonce",B64(bn)},{"run_handle",B64(h)},{"manifest_sha256",digest},{"manifest",manifest}};Throws<ProtocolException>(delegate{x.BindManifest(wrongTx);});
            JObject wrongNonce=(JObject)wrongTx.DeepClone();wrongNonce["request_id"]=(string)launch["request_id"];wrongNonce["client_nonce"]=B64(new byte[32]);Throws<ProtocolException>(delegate{x.BindManifest(wrongNonce);});
            Throws<ProtocolException>(delegate{new LaunchExchange().AcceptTerminal(new JObject());});
        });

        Inconclusive("registered backend and broker service SID/signature acceptance","No Stage B.3 services or protected signed service registrations are installed; the native service-authentication entry point fails closed until given an installed ServiceIdentityRegistration.");
        Inconclusive("forced PID reuse substitution","Windows does not provide a safe deterministic way to force reuse of a particular PID; retained-handle exit and creation-time checks were exercised instead.");
        Inconclusive("peer impersonation-token versus process-token service identity comparison","A service-token fixture is unavailable without installing services; production path checks the enabled service SID on the retained process token and registered image provenance.");
        Console.WriteLine("STAGE_B3_SUMMARY=passed:"+passed+" failed:"+failed+" skipped:"+skipped+" inconclusive:"+inconclusive);
        Console.WriteLine("STAGE_B3_NATIVE_APIS_EXERCISED=CreateNamedPipeW,ConvertStringSecurityDescriptorToSecurityDescriptorW,ConnectNamedPipe,PeekNamedPipe,GetNamedPipeClientProcessId,ReadFile,WriteFile,FlushFileBuffers,ImpersonateNamedPipeClient,OpenThreadToken,RevertToSelf,OpenProcess,GetProcessId,GetProcessTimes,WaitForSingleObject,OpenProcessToken,GetTokenInformation,IsValidSid,GetSidSubAuthorityCount,GetSidSubAuthority,ConvertSidToStringSidW,QueryFullProcessImageNameW,CreateFileW,GetFileInformationByHandle,GetCurrentProcess,DuplicateHandle,SetFilePointerEx,WinVerifyTrust,LocalFree");
        Console.WriteLine("STAGE_B3_TEST_SCOPE=local-user-pipe-and-retained-process-evidence-real;service-identity-and-PID-reuse-inconclusive;protocol-state-tests=real-StageD-code");
        return failed==0?0:1;
    }
}
