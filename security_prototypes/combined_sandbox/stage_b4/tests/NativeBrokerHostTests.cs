using System;
using System.Collections.Generic;
using System.Linq;
using System.IO;
using ForgeAI.StageB2;
using ForgeAI.StageB4;

internal static class NativeBrokerHostTests
{
    private static int passed,failed,skipped,inconclusive;
    private static void Check(string name,Action action){try{action();passed++;Console.WriteLine("PASS "+name);}catch(Exception e){failed++;Console.WriteLine("FAIL "+name+" :: "+e.GetType().Name+":"+e.Message);}}
    private static void Throws<T>(Action a)where T:Exception{try{a();}catch(T){return;}throw new Exception("Expected "+typeof(T).Name);}
    private sealed class MemoryJournal:IRunJournal{private readonly List<JournalRecord> rows=new List<JournalRecord>();public void AppendDurable(JournalRecord r){r.Sequence=rows.Count+1;rows.Add(JournalRecord.FromJson(r.ToJson()));}public IList<JournalRecord> ReadAll(){return rows.Select(x=>JournalRecord.FromJson(x.ToJson())).ToList();}}
    private sealed class MemoryLedger:ILedgerPersistence{private List<LedgerReservation> rows=new List<LedgerReservation>();public IList<LedgerReservation> Load(){return rows.ToList();}public void Commit(IList<LedgerReservation> next){rows=next.ToList();}}
    private sealed class Services:IBrokerRunServices
    {public bool Empty=true,RootExited=true,CleanupOk=true,TerminateOk=true;public int Cleanups;public bool StartReady(Guid run,out int error){error=0;return true;}public bool RequestTerminationAndVerifyEmpty(Guid run,out uint active,out int error){active=0;error=0;return true;}public bool QueryEmpty(out uint active,out int error){active=Empty?0U:1U;error=0;return true;}public bool WaitUntilEmpty(TimeSpan grace,out uint active,out int error){active=Empty?0U:1U;error=0;return Empty;}public bool QueryRootProcessExited(out int error){error=0;return RootExited;}public bool Terminate(out int error){error=TerminateOk?0:5;if(TerminateOk){Empty=true;RootExited=true;}return TerminateOk;}public bool CleanupExactRecordedResources(out string failed){Cleanups++;failed=CleanupOk?"":"injected";return CleanupOk;}public IPreparedBrokerChild PrepareSuspended(TrustedRunRecord record,Newtonsoft.Json.Linq.JObject manifest,ForgeAI.StageD.WorkloadPolicy policy){throw new NotSupportedException("No child launch in lifecycle recovery tests.");}}
    private sealed class Platform:INativeBrokerPlatform
    {public IRunJournal Journal{get;private set;}public ResourceLedger Ledger{get;private set;}public IEnumerable<LedgerReservation> Observed=new LedgerReservation[0];public IBrokerRunServices RecoveryServices;public Platform(IRunJournal j,ILedgerPersistence l){Journal=j;Ledger=new ResourceLedger(1024,l);}public IEnumerable<LedgerReservation> ObserveStorageForStartupReconciliation(){return Observed;}public IBrokerRunServices CreateRunServicesBeforeResources(JournalRecord r){return RecoveryServices;}public IBrokerRunServices OpenRecoveryServices(JournalRecord r){return RecoveryServices;}}
    private static JournalRecord Record(string state){return new JournalRecord{TransactionId=Guid.NewGuid(),InternalRunId=Guid.NewGuid(),State=state,CleanupState="PENDING",BootId="test",ReservationIds=new string[0]};}
    private sealed class Clock:IMonotonicClock{public long Timestamp{get;private set;}public DateTime UtcNow{get{return DateTime.UtcNow;}}}
    private static RunHandleRegistry Registry(){return new RunHandleRegistry(Enumerable.Repeat((byte)9,32).ToArray(),new Clock());}
    private static NativeBrokerHost Host(RunHandleRegistry handles,Platform p){return new NativeBrokerHost(handles,new ServiceIdentityRegistration(),new ServiceIdentityRegistration(),(uint)System.Diagnostics.Process.GetCurrentProcess().Id,p);}
    private static int Main()
    {
        Check("startup recovery verifies empty Job and root exit before cleanup",delegate{MemoryJournal j=new MemoryJournal();JournalRecord r=Record("RUNNING");j.AppendDurable(r);Services s=new Services();Platform p=new Platform(j,new MemoryLedger()){RecoveryServices=s};using(RunHandleRegistry handles=Registry()){NativeBrokerHost host=Host(handles,p);BrokerHostReport report=host.StartupReport;if(!report.Ready||report.Recovered!=1||s.Cleanups!=1||j.ReadAll().Last().State!="COMPLETED")throw new Exception("verified recovery did not complete");}});
        Check("missing recovery controller preserves CLEANUP_PENDING and blocks new host work",delegate{MemoryJournal j=new MemoryJournal();JournalRecord r=Record("RUNNING");j.AppendDurable(r);Platform p=new Platform(j,new MemoryLedger());using(RunHandleRegistry handles=Registry()){NativeBrokerHost host=Host(handles,p);BrokerHostReport report=host.StartupReport;if(report.Ready||report.Pending!=1||j.ReadAll().Last().State!="CLEANUP_PENDING")throw new Exception("missing native recovery handles were treated as clean");}});
        Check("recovery termination failure keeps resources pending",delegate{MemoryJournal j=new MemoryJournal();JournalRecord r=Record("RUNNING");j.AppendDurable(r);Services s=new Services{Empty=false,RootExited=false,TerminateOk=false};Platform p=new Platform(j,new MemoryLedger()){RecoveryServices=s};using(RunHandleRegistry handles=Registry()){BrokerHostReport report=Host(handles,p).StartupReport;if(report.Ready||report.Pending!=1||s.Cleanups!=0||j.ReadAll().Last().State!="CLEANUP_PENDING")throw new Exception("failed Job termination released resources");}});
        Check("startup ledger reconciliation failure blocks host readiness",delegate{MemoryJournal j=new MemoryJournal();Platform p=new Platform(j,new MemoryLedger()){Observed=null};using(RunHandleRegistry handles=Registry()){BrokerHostReport report=Host(handles,p).StartupReport;if(report.Ready||String.IsNullOrEmpty(report.Failure))throw new Exception("missing storage observation did not fail closed");}});
        Check("development platform refuses ordinary unsandboxed fallback",delegate{MemoryJournal j=new MemoryJournal();ResourceLedger ledger=new ResourceLedger(1024,new MemoryLedger());ledger.Reconcile(new LedgerReservation[0]);FailClosedNativePlatform p=new FailClosedNativePlatform(j,ledger,delegate{return new LedgerReservation[0];});Throws<BrokerException>(delegate{p.CreateRunServicesBeforeResources(Record("PREPARED"));});});
        inconclusive++;Console.WriteLine("INCONCLUSIVE end-to-end native host handshake and AppContainer child launch :: Installed service identities and successful AppContainer profile creation are unavailable; host remains fail-closed before child creation.");
        Console.WriteLine("STAGE_B4_SUMMARY=passed:"+passed+" failed:"+failed+" skipped:"+skipped+" inconclusive:"+inconclusive);
        Console.WriteLine("STAGE_B4_TEST_MODE=journal-ledger-recovery=fakes;native-pipe-process-authentication=StageB3-real-tests;Job-child-execution=fakes-or-blocked");
        return failed==0?0:1;
    }
}
