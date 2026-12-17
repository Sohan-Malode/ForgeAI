using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Threading;
using System.Threading.Tasks;
using Newtonsoft.Json.Linq;
using ForgeAI.StageB2;
using ForgeAI.StageB3;
using ForgeAI.StageD;

namespace ForgeAI.StageB4
{
    public interface IPreparedBrokerChild : IDisposable
    {
        LauncherVerification Verification { get; }
        uint ProcessId { get; }
        ulong ProcessCreationFileTime { get; }
        string JobName { get; }
        string JobPolicy { get; }
        string AppContainerSid { get; }
        string RunVolumeIdentity { get; }
        string CandidateVolumeIdentity { get; }
        string[] ReservationIds { get; }
        JObject InputEnvelope { get; }
        ChildPipes Pipes { get; }
        Task<int> ChildExit { get; }
        IJobControl JobControl { get; }
        uint ResumePrimaryThread();
        JObject CreateTerminalResult(SupervisionResult result, string transactionId, string clientNonce, string brokerNonce);
    }

    // Implementations return lifecycle controllers without starting execution.
    // The host durably records PREPARED before PrepareSuspended may create resources.
    // Implementations must durably reserve storage before volume creation and keep
    // all resources owned until exact cleanup proof is available. PrepareSuspended
    // must never resume the child.
    public interface IBrokerRunServices : ICleanupGuard, IJobRecoveryProbe, IResourceCleanup
    {
        IPreparedBrokerChild PrepareSuspended(TrustedRunRecord authorized, JObject verifiedManifest, WorkloadPolicy fixedPolicy);
    }

    public interface INativeBrokerPlatform
    {
        IRunJournal Journal { get; }
        ResourceLedger Ledger { get; }
        IEnumerable<LedgerReservation> ObserveStorageForStartupReconciliation();
        IBrokerRunServices CreateRunServicesBeforeResources(JournalRecord initialRecord);
        IBrokerRunServices OpenRecoveryServices(JournalRecord pendingRecord);
    }

    public sealed class BrokerHostReport
    {
        public bool Ready { get; internal set; }
        public int Recovered { get; internal set; }
        public int Pending { get; internal set; }
        public string Failure { get; internal set; }
    }

    // One-connection-per-transaction broker host. Native service installation and
    // protected registration loading remain the responsibility of the future installer.
    public sealed class NativeBrokerHost
    {
        private readonly object gate=new object();
        private readonly RunHandleRegistry registry;
        private readonly ServiceIdentityRegistration backendRegistration,brokerRegistration;
        private readonly uint brokerProcessId;
        private readonly INativeBrokerPlatform platform;
        private bool ready;
        private string startupFailure;
        public BrokerHostReport StartupReport { get; private set; }

        public NativeBrokerHost(RunHandleRegistry handles,ServiceIdentityRegistration backend,ServiceIdentityRegistration broker,uint currentBrokerPid,INativeBrokerPlatform nativePlatform)
        {
            if(handles==null||backend==null||broker==null||currentBrokerPid==0||nativePlatform==null)throw new ArgumentNullException();
            registry=handles;backendRegistration=backend;brokerRegistration=broker;brokerProcessId=currentBrokerPid;platform=nativePlatform;
            BrokerHostReport report=RecoverAtStartup();StartupReport=report;ready=report.Ready;startupFailure=report.Failure;
        }

        public BrokerHostReport RecoverAtStartup()
        {
            BrokerHostReport report=new BrokerHostReport();
            try
            {
                if(platform.Journal==null||platform.Ledger==null)throw new BrokerException("RECOVERY_REQUIRED","Authoritative journal and resource ledger are required.");
                platform.Ledger.Reconcile(platform.ObserveStorageForStartupReconciliation());
                IList<JournalRecord> rows=platform.Journal.ReadAll();
                foreach(JournalRecord last in rows.GroupBy(x=>x.InternalRunId).Select(g=>g.OrderBy(x=>x.Sequence).Last()))
                {
                    if(last.State=="COMPLETED"&&last.CleanupState=="VERIFIED")continue;
                    IBrokerRunServices services=platform.OpenRecoveryServices(last);
                    if(services==null){last.State="CLEANUP_PENDING";last.CleanupState="PENDING";platform.Journal.AppendDurable(last);report.Pending++;continue;}
                    BrokerRunState recovered=BrokerLifecycle.Recover(platform.Journal,services,services,last);
                    if(recovered==BrokerRunState.COMPLETED)report.Recovered++;else report.Pending++;
                }
                report.Ready=report.Pending==0; if(!report.Ready)report.Failure="One or more transactions remain CLEANUP_PENDING; new execution is blocked.";
            }
            catch(Exception e){report.Ready=false;report.Failure="Startup reconciliation failed closed: "+e.GetType().Name+":"+e.Message;}
            return report;
        }

        // The caller must create the server pipe with the protected service-SID DACL
        // from NativePipe.CreateServer. This method performs process provenance checks,
        // reads one bounded launch frame, verifies the impersonation token before
        // consuming authorization, and then applies the shared B.2/D protocol gates.
        public async Task ServeConnectionAsync(NativePipe pipe,CancellationToken cancellation)
        {
            if(pipe==null)throw new ArgumentNullException("pipe");NativeProcessPeer peer=null;BrokerProtocolSession session=null;BrokerLifecycle lifecycle=null;IBrokerRunServices services=null;IPreparedBrokerChild child=null;CancellationTokenSource supervision=null;Task peerWatch=null;
            string tx=null,clientNonce=null,brokerNonce=null;bool launchParsed=false,authorizationConsumed=false,terminalWritten=false;string phase="LAUNCH";JournalRecord pendingRecord=null;
            lock(gate){if(!ready)throw new BrokerException("RECOVERY_REQUIRED",startupFailure??"Broker is not ready after recovery.");}
            try
            {
                pipe.WaitForClient();
                peer=NativeProcessPeer.AuthenticatePipeProcessPeer(pipe,backendRegistration);
                supervision=CancellationTokenSource.CreateLinkedTokenSource(cancellation);peerWatch=WatchPeerAsync(pipe,peer,supervision);
                JObject launch=await FrameCodec.ReadHandshakeAsync(pipe,FrameSlot.Launch,supervision.Token).ConfigureAwait(false);
                launchParsed=true;tx=(string)launch["request_id"];clientNonce=(string)launch["client_nonce"];
                // Windows requires client data to arrive before impersonation. The
                // bounded launch has been parsed but is not consumed as authority yet.
                pipe.VerifyImpersonatedClientToken(peer,backendRegistration.ServiceSid);
                RequirePeer(pipe,peer);
                session=new BrokerProtocolSession(registry,backendRegistration,brokerRegistration,brokerProcessId,peer,pipe.GetPeerProcessId());
                JObject ack=session.AcceptLaunch(launch);authorizationConsumed=true;brokerNonce=(string)ack["broker_nonce"];
                TrustedRunRecord authorized=session.AuthorizedRecord;
                JournalRecord initial=new JournalRecord{TransactionId=authorized.TransactionId,InternalRunId=authorized.InternalRunId,State="PREPARED",BootId=Environment.OSVersion.VersionString,ReservationIds=new string[0],CleanupState="PENDING"};pendingRecord=initial;
                services=platform.CreateRunServicesBeforeResources(initial);
                if(services==null)throw new BrokerException("CLEANUP_PENDING","Run lifecycle handles could not be prepared.");
                lifecycle=new BrokerLifecycle(platform.Journal,services,services,services,initial);
                lifecycle.RecordPrepared();lifecycle.RecordHandleIssued();lifecycle.RecordHandleConsumed();lifecycle.RecordHelloAckSent();
                supervision.Token.ThrowIfCancellationRequested();RequirePeer(pipe,peer);
                FrameCodec.Write(pipe,ack);
                phase="MANIFEST";
                JObject manifestFrame=await FrameCodec.ReadHandshakeAsync(pipe,FrameSlot.ResolvedManifest,supervision.Token).ConfigureAwait(false);
                RequirePeer(pipe,peer);
                JObject manifest=session.AcceptResolvedManifest(manifestFrame);
                lifecycle.RecordManifestVerified();phase="JOB";
                WorkloadKind workload;if(!Enum.TryParse(authorized.Workload,false,out workload)||!Enum.IsDefined(typeof(WorkloadKind),workload))throw new BrokerException("POLICY_REJECTED","Authorized workload is not defined by the fixed Stage D policy table.");
                WorkloadPolicy policy=WorkloadPolicy.For(workload);
                phase="CREATE_SUSPENDED";child=services.PrepareSuspended(authorized,manifest,policy);
                if(child==null)throw new BrokerException("PROCESS_FAILED","Native platform returned no suspended child.");
                PreparedChildInput input=BoundedSupervisor.PrepareChildInput(child.InputEnvelope,workload);
                phase="VERIFY";
                lifecycle.BeforeResume(child.Verification,child.ProcessId,child.ProcessCreationFileTime,child.JobName,child.JobPolicy,child.AppContainerSid,child.RunVolumeIdentity,child.CandidateVolumeIdentity,child.ReservationIds);
                phase="RESUME";
                ResumePermit permit=lifecycle.ResumeAfterDurablePreResumeRecord(child.Verification,input,child.ResumePrimaryThread);
                lifecycle.MarkRunning();phase="EXECUTE";
                SupervisionResult run=await BoundedSupervisor.RunAsync(permit,child.Pipes,child.ChildExit,child.JobControl,policy,input,supervision.Token).ConfigureAwait(false);
                BrokerRunState cleaned=lifecycle.StopAndCleanup(true,true);
                if(cleaned!=BrokerRunState.COMPLETED||!run.CleanupVerified||!run.MayEmitTerminalResult)
                {
                    phase="CLEANUP";JObject pending=Error(tx,clientNonce,brokerNonce,"CLEANUP_PENDING","CLEANUP","PENDING");RequirePeer(pipe,peer);session.MarkTerminal();FrameCodec.Write(pipe,pending);terminalWritten=true;return;
                }
                JObject terminal=child.CreateTerminalResult(run,tx,clientNonce,brokerNonce);
                MessageSchema.Validate(terminal);
                if((string)terminal["type"]!="result"||(string)terminal["request_id"]!=tx||(string)terminal["client_nonce"]!=clientNonce||(string)terminal["broker_nonce"]!=brokerNonce||(string)terminal["cleanup_state"]!="VERIFIED")throw new BrokerException("PROTOCOL_ERROR","Execution platform produced a terminal frame outside the exact successful result contract.");
                RequirePeer(pipe,peer);session.MarkTerminal();FrameCodec.Write(pipe,terminal);terminalWritten=true;
            }
            catch(OperationCanceledException)
            {
                if(lifecycle!=null&&lifecycle.State==BrokerRunState.RUNNING)lifecycle.StopAndCleanup(true,true);
                else if(lifecycle!=null&&lifecycle.State!=BrokerRunState.CLEANUP_PENDING&&lifecycle.State!=BrokerRunState.COMPLETED&&lifecycle.State!=BrokerRunState.FAILED_CLEAN)lifecycle.FailClosedBeforeResume(1223);
                if(launchParsed&&!terminalWritten){bool pending=lifecycle!=null&&lifecycle.State==BrokerRunState.CLEANUP_PENDING||authorizationConsumed&&lifecycle==null;if(pending&&pendingRecord!=null&&lifecycle==null)PersistPendingRecord(pendingRecord,-1);string cleanup=pending?"PENDING":"NOT_STARTED";TryWriteError(pipe,tx,clientNonce,brokerNonce,pending?"CLEANUP_PENDING":"CANCELLED",pending?"CLEANUP":phase,cleanup);}
            }
            catch(Exception e)
            {
                bool pending=lifecycle==null&&authorizationConsumed;
                try
                {
                    if(lifecycle!=null&&lifecycle.State==BrokerRunState.RUNNING)pending=lifecycle.StopAndCleanup(true,true)!=BrokerRunState.COMPLETED;
                    else if(lifecycle!=null&&lifecycle.State==BrokerRunState.CLEANUP_PENDING)pending=true;
                    else if(lifecycle!=null&&(lifecycle.State==BrokerRunState.COMPLETED||lifecycle.State==BrokerRunState.FAILED_CLEAN))pending=false;
                    else if(lifecycle!=null&&lifecycle.State!=BrokerRunState.CLEANUP_PENDING&&lifecycle.State!=BrokerRunState.COMPLETED&&lifecycle.State!=BrokerRunState.FAILED_CLEAN){lifecycle.FailClosedBeforeResume(e.HResult);pending=true;}
                }
                catch{pending=true;}
                if(launchParsed&&!terminalWritten)
                {
                    string reason=e is ProtocolException?"PROTOCOL_ERROR":e is BrokerException?((BrokerException)e).Code:"INTERNAL_FAILURE";
                    if(reason=="CLEANUP_PENDING")phase="CLEANUP";
                    string cleanup=pending?"PENDING":child==null?"NOT_STARTED":"VERIFIED";
                    if(authorizationConsumed&&lifecycle==null)cleanup="PENDING";
                    if(cleanup=="PENDING"){reason="CLEANUP_PENDING";phase="CLEANUP";if(pendingRecord!=null&&lifecycle==null)PersistPendingRecord(pendingRecord,e.HResult);}
                    TryWriteError(pipe,tx,clientNonce,brokerNonce,reason,phase,cleanup);
                }
                else if(launchParsed&&lifecycle==null)TryWriteError(pipe,tx,clientNonce,brokerNonce,"CLEANUP_PENDING","CLEANUP","PENDING");
            }
            finally
            {
                if(child!=null)try{child.Dispose();}catch{}
                if(session!=null)session.Dispose();else if(peer!=null)peer.Dispose();
                if(supervision!=null){try{supervision.Cancel();}catch{}if(peerWatch!=null)try{peerWatch.GetAwaiter().GetResult();}catch{}supervision.Dispose();}
                pipe.Dispose();
            }
        }

        private static void TryWriteError(Stream pipe,string tx,string clientNonce,string brokerNonce,string reason,string phase,string cleanup)
        {
            if(String.IsNullOrEmpty(tx)||String.IsNullOrEmpty(clientNonce))return;
            if(reason=="CLEANUP_PENDING"){phase="CLEANUP";cleanup="PENDING";}
            string[] reasons={"HANDLE_INVALID","HANDLE_EXPIRED","REPLAY","SCHEMA_INVALID","PROTOCOL_ERROR","POLICY_REJECTED","STAGING_FAILED","VOLUME_FAILED","PROFILE_FAILED","JOB_FAILED","PROCESS_FAILED","VERIFY_FAILED","CANCELLED","CLEANUP_PENDING","INTERNAL_FAILURE"};
            string[] phases={"LAUNCH","HELLO_ACK","MANIFEST","STAGING","VOLUME","PROFILE_ACL","JOB","CREATE_SUSPENDED","ASSIGN","VERIFY","RESUME","EXECUTE","TERMINATE","CLEANUP"};
            if(!reasons.Contains(reason,StringComparer.Ordinal))reason="INTERNAL_FAILURE";if(!phases.Contains(phase,StringComparer.Ordinal))phase="LAUNCH";
            JObject error=Error(tx,clientNonce,brokerNonce,reason,phase,cleanup);
            try{MessageSchema.Validate(error);FrameCodec.Write(pipe,error);}catch{}
        }
        private static JObject Error(string tx,string nonce,string brokerNonce,string reason,string phase,string cleanup)
        {return new JObject{{"protocol_version",1},{"type","error"},{"request_id",tx},{"client_nonce",nonce},{"broker_nonce",brokerNonce==null?(JToken)JValue.CreateNull():new JValue(brokerNonce)},{"reason",reason},{"phase",phase},{"cleanup_state",cleanup},{"win32_hresult_codes",new JArray()}};}
        private static void RequirePeer(NativePipe pipe,NativeProcessPeer peer)
        {peer.Revalidate();if(pipe.GetPeerProcessId()!=peer.Identity.ProcessId)throw new BrokerException("PEER_INVALID","Named-pipe peer PID changed during the authenticated session.");}
        private static async Task WatchPeerAsync(NativePipe pipe,NativeProcessPeer peer,CancellationTokenSource cancellation)
        {while(!cancellation.IsCancellationRequested){try{RequirePeer(pipe,peer);}catch{try{cancellation.Cancel();}catch{}return;}try{await Task.Delay(50,cancellation.Token).ConfigureAwait(false);}catch(OperationCanceledException){return;}}}
        private void PersistPendingRecord(JournalRecord pending,int error)
        {try{pending.State="CLEANUP_PENDING";pending.CleanupState="PENDING";if(error!=0)pending.ErrorCodes=(pending.ErrorCodes??new int[0]).Concat(new[]{error}).Take(16).ToArray();platform.Journal.AppendDurable(pending);}catch{}}
    }

    // Development-only implementation. It deliberately refuses before creating a
    // child because the installed service identity/AppContainer/VHDX platform adapter
    // is not present in this prototype tree; there is no ordinary-process fallback.
    public sealed class FailClosedNativePlatform : INativeBrokerPlatform
    {
        public IRunJournal Journal { get; private set; }
        public ResourceLedger Ledger { get; private set; }
        private readonly Func<IEnumerable<LedgerReservation>> observe;
        public FailClosedNativePlatform(IRunJournal journal,ResourceLedger ledger,Func<IEnumerable<LedgerReservation>> observeStorage){Journal=journal;Ledger=ledger;observe=observeStorage;}
        public IEnumerable<LedgerReservation> ObserveStorageForStartupReconciliation(){if(observe==null)throw new BrokerException("RECOVERY_REQUIRED","Native storage identity provider is unavailable.");return observe();}
        public IBrokerRunServices CreateRunServicesBeforeResources(JournalRecord initialRecord){throw new BrokerException("PROCESS_FAILED","Combined AppContainer/Job/VHDX execution adapter is unavailable; refusing unsandboxed launch.");}
        public IBrokerRunServices OpenRecoveryServices(JournalRecord pendingRecord){return null;}
    }
}
