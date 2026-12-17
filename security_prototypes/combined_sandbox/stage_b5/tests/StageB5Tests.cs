using System;
using System.ComponentModel;
using System.Diagnostics;
using System.Security;
using System.Security.Cryptography;
using System.Text;
using ForgeAI.StageB5;
using ForgeAI.StageD;

internal static class StageB5Tests
{
    static int passed,failed,skipped,inconclusive;
    static void Check(string name,Action test){try{test();passed++;Console.WriteLine("PASS "+name);}catch(Exception e){failed++;Console.WriteLine("FAIL "+name+" :: "+e.GetType().Name+":"+e.Message);}}
    static void Throws<T>(Action test)where T:Exception{try{test();}catch(T){return;}throw new Exception("Expected "+typeof(T).Name);}
    static int Main()
    {
        Check("preflight reports historical AppContainer denial without retry",delegate{AdapterPreflight p=new WindowsAdapterPreflight().CheckWithoutProfileMutation();if(p.Ready||p.HResult!=unchecked((int)0x80070005)||!p.Operation.Contains("not invoked"))throw new Exception("Preflight did not clearly preserve unresolved HRESULT evidence.");});
        Check("missing volume provider fails before profile or child setup",delegate{Throws<ForgeAI.StageB2.BrokerException>(delegate{new FailClosedLaunchMaterialProvider().Resolve(null,null,WorkloadPolicy.For(WorkloadKind.ToolExecution));});});
        Check("real Windows Job Object creates, applies and re-queries limits",delegate{if(Environment.OSVersion.Platform!=PlatformID.Win32NT)throw new PlatformNotSupportedException();using(WindowsJobObject j=new WindowsJobObject("ForgeAI.StageB5."+Guid.NewGuid().ToString("N"),1,256UL*1024*1024,1000)){j.VerifyConfiguredLimits();if(!j.WaitUntilEmpty(TimeSpan.Zero))throw new Exception("New Job unexpectedly has members.");}});
        Check("invalid active process limit rejected before Job creation",delegate{Throws<ArgumentOutOfRangeException>(delegate{new WindowsJobObject("bad-limit",2,256UL*1024*1024,1000);});});
        Check("out-of-policy memory ceiling rejected before Job creation",delegate{Throws<ArgumentOutOfRangeException>(delegate{new WindowsJobObject("bad-memory",1,2UL*1024*1024*1024,1000);});});
        Check("out-of-policy CPU rate rejected before Job creation",delegate{Throws<ArgumentOutOfRangeException>(delegate{new WindowsJobObject("bad-cpu",1,256UL*1024*1024,10001);});});
        Check("every mandatory verification failure blocks ResumeThread",delegate{for(int bit=0;bit<9;bit++){bool[] v={true,true,true,true,true,true,true,true,true};v[bit]=false;LauncherVerification verification=new LauncherVerification(v[0],v[1],v[2],v[3],v[4],v[5],v[6],v[7],v[8]);int resumes=0;Throws<ProtocolException>(delegate{ResumeGate.ResumeOnlyAfterVerification(verification,null,delegate{resumes++;return 1;});});if(resumes!=0)throw new Exception("ResumeThread callback ran for failed verification index "+bit);}});
        Check("resume API failure cannot produce resume permit",delegate{LauncherVerification verification=new LauncherVerification(true,true,true,true,true,true,true,true,true);PreparedChildInput input=BoundedSupervisor.PrepareChildInput(new Newtonsoft.Json.Linq.JObject{{"protocol_version",1},{"request_id","fixed"},{"run_nonce","fixed"},{"arguments",new Newtonsoft.Json.Linq.JObject()}},WorkloadKind.ToolExecution);Throws<ProtocolException>(delegate{ResumeGate.ResumeOnlyAfterVerification(verification,input,delegate{return UInt32.MaxValue;});});});
        Check("bounded stream capture retains exact digest and capped stdout bytes",delegate{byte[] bytes=Encoding.UTF8.GetBytes("bounded child output");BoundedCapture capture=new BoundedCapture(8,64);capture.Append(bytes,0,bytes.Length,64);string expected;using(SHA256 sha=SHA256.Create())expected=BitConverter.ToString(sha.ComputeHash(bytes)).Replace("-","").ToLowerInvariant();if(capture.Sha256()!=expected||!Encoding.UTF8.GetString(capture.RetainedBytes()).Equals("bounded child output",StringComparison.Ordinal))throw new Exception("Full-stream digest or capped retention mismatch.");});
        inconclusive++;
        Console.WriteLine("INCONCLUSIVE real suspended AppContainer Python child, token/SID/capability verification, pipe IO, timeout/cancel, descendant termination and profile cleanup :: Existing environment has historical CreateAppContainerProfile HRESULT 0x80070005; VHDX/ACL material provider is unavailable; no profile creation or child launch was attempted.");
        Console.WriteLine("STAGE_B5_SUMMARY=passed:"+passed+" failed:"+failed+" skipped:"+skipped+" inconclusive:"+inconclusive);
        Console.WriteLine("STAGE_B5_API_COVERAGE=real=CreateJobObjectW,SetInformationJobObject,QueryInformationJobObject;mocked=ResumeGate callback fault injection;child_process=not_created;AppContainer_API=not_called");
        return failed==0?0:1;
    }
}
