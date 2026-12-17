using System;
using System.Collections.Generic;
using System.Globalization;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using ForgeAI.StageD;

namespace ForgeAI.StageB2
{
    public enum BrokerRunState
    {
        PREPARED, HANDLE_ISSUED, HANDLE_CONSUMED, HELLO_ACK_SENT, MANIFEST_VERIFIED,
        STARTING, RUNNING, TERMINATING, CLEANING, COMPLETED, FAILED_CLEAN, CLEANUP_PENDING
    }

    public enum ReservationState { RESERVED, CREATING, COMMITTED_ACTIVE, RETAINED_CANDIDATE, CLEANUP_PENDING, RELEASED }
    public enum VolumeClass { Run, Candidate }

    public sealed class BrokerException : Exception
    {
        public string Code { get; private set; }
        public BrokerException(string code, string message) : base(message) { Code = code; }
    }

    // Captured from one retained process handle by the platform adapter. The lease must
    // keep that exact handle open for the whole protocol, preventing PID reuse substitution.
    public sealed class ProcessIdentity
    {
        public uint ProcessId { get; private set; }
        public ulong CreationFileTime { get; private set; }
        public string TokenSid { get; private set; }
        public string ServiceSid { get; private set; }
        public string ServiceInstanceId { get; private set; }
        public string ImagePath { get; private set; }
        public string ImageFileIdentity { get; private set; }
        public string ImageSha256 { get; private set; }
        public string SignatureIdentity { get; private set; }
        public uint SessionId { get; private set; }
        public uint IntegrityRid { get; private set; }

        public ProcessIdentity(uint pid, ulong creation, string tokenSid, string serviceSid, string instance,
            string imagePath, string fileIdentity, string imageHash, string signature, uint sessionId, uint integrityRid)
        {
            ProcessId = pid; CreationFileTime = creation; TokenSid = tokenSid; ServiceSid = serviceSid;
            ServiceInstanceId = instance; ImagePath = imagePath; ImageFileIdentity = fileIdentity;
            ImageSha256 = imageHash; SignatureIdentity = signature; SessionId = sessionId; IntegrityRid = integrityRid;
        }
    }

    public interface IRetainedProcessPeer : IDisposable
    {
        ProcessIdentity Identity { get; }
        bool IsSignaled { get; }
    }

    public sealed class ServiceIdentityRegistration
    {
        public string TokenSid, ServiceSid, ServiceInstanceId, ServiceVersion, ImagePath, ImageFileIdentity, ImageSha256, SignatureIdentity;
        public uint SessionId, IntegrityRid;
    }

    public static class PeerAuthenticator
    {
        public static ProcessIdentity Authenticate(IRetainedProcessPeer lease, uint pipePid, ServiceIdentityRegistration expected)
        {
            if (lease == null || expected == null || lease.Identity == null) throw new BrokerException("PEER_INVALID", "Peer identity evidence is unavailable.");
            if (lease.IsSignaled) throw new BrokerException("PEER_EXITED", "Peer exited before identity validation.");
            ProcessIdentity actual = lease.Identity;
            if (lease.IsSignaled || actual.ProcessId == 0 || actual.ProcessId != pipePid || actual.CreationFileTime == 0 ||
                !Eq(actual.TokenSid, expected.TokenSid) || !Eq(actual.ServiceSid, expected.ServiceSid) ||
                !Eq(actual.ServiceInstanceId, expected.ServiceInstanceId) || !Eq(actual.ImagePath, expected.ImagePath) ||
                !Eq(actual.ImageFileIdentity, expected.ImageFileIdentity) || !Eq(actual.ImageSha256, expected.ImageSha256) ||
                !Eq(actual.SignatureIdentity, expected.SignatureIdentity) || actual.SessionId != expected.SessionId ||
                actual.IntegrityRid != expected.IntegrityRid)
                throw new BrokerException("PEER_INVALID", "Peer process handle, creation identity, token, service instance, or executable provenance did not match registration.");
            if (lease.IsSignaled) throw new BrokerException("PEER_EXITED", "Peer exited during identity validation.");
            return actual;
        }
        public static void RequireStillLive(IRetainedProcessPeer lease)
        { if (lease == null || lease.IsSignaled) throw new BrokerException("PEER_EXITED", "Retained peer process exited during the transaction."); }
        private static bool Eq(string a, string b) { return !String.IsNullOrEmpty(a) && String.Equals(a, b, StringComparison.OrdinalIgnoreCase); }
    }

    public sealed class TrustedRunRecord
    {
        private readonly JObject manifest;
        private readonly string[] approvalRefs;
        public Guid TransactionId { get; private set; }
        public Guid InternalRunId { get; private set; }
        public Guid StagingBundleId { get; private set; }
        public string Workload { get; private set; }
        public JObject Manifest { get { return (JObject)manifest.DeepClone(); } }
        public string ManifestSha256 { get; private set; }
        public string BackendServiceSid { get; private set; }
        public string ApprovalDigest { get; private set; }
        public string[] ApprovalRefs { get { return (string[])approvalRefs.Clone(); } }
        public string PolicyVersion { get; private set; }
        internal TrustedRunRecord(Guid transaction, Guid run, Guid bundle, string workload, JObject manifest,
            string backendSid, string[] approvalRefs, string policyVersion)
        {
            if (transaction == Guid.Empty || run == Guid.Empty || bundle == Guid.Empty || manifest == null ||
                String.IsNullOrEmpty(workload) || String.IsNullOrEmpty(backendSid) || approvalRefs == null || approvalRefs.Length < 1 || approvalRefs.Length > ProtocolLimits.ApprovalRefs || String.IsNullOrEmpty(policyVersion))
                throw new ArgumentException("Trusted broker run record is incomplete.");
            string[] workloads=Enum.GetNames(typeof(WorkloadKind));
            if(!workloads.Contains(workload,StringComparer.Ordinal))throw new ArgumentException("Workload is not an existing Stage D WorkloadKind enum value.");
            if(approvalRefs.Any(String.IsNullOrWhiteSpace)||approvalRefs.Distinct(StringComparer.Ordinal).Count()!=approvalRefs.Length)throw new ArgumentException("Approval references must be nonempty and unique.");
            TransactionId = transaction; InternalRunId = run; StagingBundleId = bundle; Workload = workload;
            this.manifest = (JObject)manifest.DeepClone(); BackendServiceSid = backendSid; this.approvalRefs = (string[])approvalRefs.Clone(); PolicyVersion = policyVersion;
            ApprovalDigest = Hash(Encoding.UTF8.GetBytes(String.Join("\n", this.approvalRefs.OrderBy(x => x, StringComparer.Ordinal))));
            ManifestSha256 = Hash(StrictJson.CanonicalManifestBytes(this.manifest));
        }
        internal static string Hash(byte[] bytes)
        { using (SHA256 sha = SHA256.Create()) return Hex(sha.ComputeHash(bytes)); }
        internal static string Hex(byte[] b) { return BitConverter.ToString(b).Replace("-", "").ToLowerInvariant(); }
    }

    public sealed class PrepareRunRequest
    {
        public string RequestId, Workload, StagingBundleId, ManifestSha256, ClientNonce;
        public string[] ApprovalRefs;
    }

    public sealed class IssuedRunHandle : IDisposable
    {
        public string ClearHandle { get; private set; }
        public JObject Response { get; private set; }
        internal IssuedRunHandle(string clear, JObject response) { ClearHandle = clear; Response = response; }
        public void ClearAfterTransmissionOrCompletion(){ClearHandle=String.Empty;if(Response!=null){Response["run_handle"]=JValue.CreateNull();Response=null;}}
        public void Dispose(){ClearAfterTransmissionOrCompletion();}
    }

    public interface IMonotonicClock { long Timestamp { get; } DateTime UtcNow { get; } }
    public sealed class SystemMonotonicClock : IMonotonicClock
    { public long Timestamp { get { return Stopwatch.GetTimestamp(); } } public DateTime UtcNow { get { return DateTime.UtcNow; } } }

    internal sealed class HandleEntry
    {
        public TrustedRunRecord Record;
        public byte[] KeyedDigest;
        public long IssuedTimestamp;
        public string BackendInstance;
        public bool Consumed, Revoked;
    }

    // The trusted record is broker-owned; clear handles exist only in the returned response
    // buffer and are immediately keyed-hashed for lookup. This prototype registry is in-memory.
    public sealed class RunHandleRegistry : IDisposable
    {
        private readonly object gate = new object();
        private readonly Dictionary<Guid, TrustedRunRecord> trusted = new Dictionary<Guid, TrustedRunRecord>();
        private readonly Dictionary<string, HandleEntry> handles = new Dictionary<string, HandleEntry>(StringComparer.Ordinal);
        private readonly HashSet<Guid> terminalTransactions = new HashSet<Guid>();
        private readonly byte[] digestKey;
        private readonly IMonotonicClock clock;
        private bool disposed;
        private static readonly TimeSpan Lifetime = TimeSpan.FromSeconds(60);

        public RunHandleRegistry(byte[] protectedDigestKey,IMonotonicClock monotonicClock=null)
        {
            if (protectedDigestKey == null || protectedDigestKey.Length < 32) throw new ArgumentException("Broker handle-digest key must contain at least 256 bits.");
            digestKey = (byte[])protectedDigestKey.Clone();
            clock=monotonicClock??new SystemMonotonicClock();
        }
        internal void RegisterTrustedRun(TrustedRunRecord record)
        {
            lock (gate) { EnsureOpen(); if (trusted.ContainsKey(record.TransactionId) || terminalTransactions.Contains(record.TransactionId) || trusted.Values.Any(x => x.InternalRunId == record.InternalRunId)) throw new BrokerException("REPLAY", "Transaction or internal run ID has already been registered."); trusted.Add(record.TransactionId, record); }
        }
        public IssuedRunHandle Prepare(JObject wireRequest, IRetainedProcessPeer backendPeer, uint pipeClientPid, ServiceIdentityRegistration expectedBackend)
        {
            ProcessIdentity authenticatedBackend = PeerAuthenticator.Authenticate(backendPeer, pipeClientPid, expectedBackend);
            PrepareRunRequest request = ParsePrepareRequest(wireRequest);
            Guid tx; if (!Guid.TryParseExact(request.RequestId, "D", out tx) || tx == Guid.Empty) throw new BrokerException("SCHEMA_INVALID", "request_id is not a UUID transaction ID.");
            byte[] nonce = DecodeNonce(request.ClientNonce);
            try
            {
            lock (gate)
            {
                EnsureOpen();
                TrustedRunRecord record; if (!trusted.TryGetValue(tx, out record)) throw new BrokerException("HANDLE_INVALID", "No backend-authorized broker record exists for this transaction.");
                if (!Eq(authenticatedBackend.ServiceSid, record.BackendServiceSid) || !Eq(authenticatedBackend.ServiceInstanceId, expectedBackend.ServiceInstanceId)) throw new BrokerException("PEER_INVALID", "Prepare request came from a different backend identity.");
                if (!Eq(request.Workload, record.Workload) || !Eq(request.StagingBundleId, record.StagingBundleId.ToString("D")) || !Eq(request.ManifestSha256, record.ManifestSha256) || !request.ApprovalRefs.SequenceEqual(record.ApprovalRefs, StringComparer.Ordinal)) throw new BrokerException("POLICY_REJECTED", "Caller preparation fields do not match broker-owned authorization and manifest state.");
                if (handles.Values.Any(h => h.Record.TransactionId == tx)) throw new BrokerException("REPLAY", "A run handle was already issued for this transaction.");
                string clear = RandomHandle(); byte[] digest = Digest(clear);
                HandleEntry entry = new HandleEntry { Record = record, KeyedDigest = digest, IssuedTimestamp = clock.Timestamp, BackendInstance = expectedBackend.ServiceInstanceId };
                handles.Add(TrustedRunRecord.Hex(digest), entry);
                JObject response = new JObject {
                    { "protocol_version", 1 }, { "type", "run_handle_issued" }, { "request_id", tx.ToString("D") },
                    { "client_nonce", request.ClientNonce }, { "run_handle", clear }, { "internal_run_id", record.InternalRunId.ToString("D") },
                    { "manifest_sha256", record.ManifestSha256 }, { "expires_utc", clock.UtcNow.Add(Lifetime).ToString("o", CultureInfo.InvariantCulture) }
                };
                // Validate encoded response against the contract-defined 16 KiB preparation response cap.
                if (StrictJson.Encode(response, 16 * 1024).Length == 0) throw new BrokerException("INTERNAL_FAILURE", "Handle response encoding failed.");
                return new IssuedRunHandle(clear, response);
            }
            }
            finally { Array.Clear(nonce, 0, nonce.Length); }
        }
        public IssuedRunHandle Prepare(byte[] requestBody, IRetainedProcessPeer backendPeer, uint pipeClientPid, ServiceIdentityRegistration expectedBackend)
        {
            if(requestBody==null||requestBody.Length==0||requestBody.Length>64*1024)throw new BrokerException("SCHEMA_INVALID","prepare_run body is empty or exceeds its contract frame cap.");
            if(requestBody.Length>=3&&requestBody[0]==0xEF&&requestBody[1]==0xBB&&requestBody[2]==0xBF)throw new BrokerException("SCHEMA_INVALID","UTF-8 BOM is forbidden.");
            string json;try{json=new UTF8Encoding(false,true).GetString(requestBody);}catch{throw new BrokerException("SCHEMA_INVALID","prepare_run is not strict UTF-8.");}
            JObject parsed;try{using(StringReader sr=new StringReader(json))using(JsonTextReader reader=new JsonTextReader(sr)){reader.DateParseHandling=DateParseHandling.None;reader.MaxDepth=ProtocolLimits.JsonDepth;reader.SupportMultipleContent=false;JsonLoadSettings settings=new JsonLoadSettings();settings.DuplicatePropertyNameHandling=DuplicatePropertyNameHandling.Error;settings.CommentHandling=CommentHandling.Load;JToken token=JToken.ReadFrom(reader,settings);parsed=token as JObject;if(parsed==null||reader.Read())throw new BrokerException("SCHEMA_INVALID","prepare_run must be one JSON object with no trailing content.");}}catch(BrokerException){throw;}catch{throw new BrokerException("SCHEMA_INVALID","prepare_run JSON is malformed or has duplicate fields.");}
            StrictJson.ValidateTreeBounds(parsed,null,0);return Prepare(parsed,backendPeer,pipeClientPid,expectedBackend);
        }
        public TrustedRunRecord Consume(JObject launch, IRetainedProcessPeer backendPeer, uint pipeClientPid, ServiceIdentityRegistration expectedBackend)
        {
            ProcessIdentity authenticatedBackend = PeerAuthenticator.Authenticate(backendPeer, pipeClientPid, expectedBackend);
            MessageSchema.Validate(launch);
            if ((string)launch["type"] != "launch") throw new BrokerException("SCHEMA_INVALID", "Expected a launch frame.");
            Guid tx = Guid.ParseExact((string)launch["request_id"], "D"); string handle = (string)launch["run_handle"];
            byte[] digest = Digest(handle); string key = TrustedRunRecord.Hex(digest);
            lock (gate)
            {
                EnsureOpen(); HandleEntry entry;
                if (!handles.TryGetValue(key, out entry)) throw new BrokerException("HANDLE_INVALID", "Unknown run handle.");
                if (entry.Consumed || terminalTransactions.Contains(tx)) throw new BrokerException("REPLAY", "Run handle or transaction was already consumed.");
                if (entry.Revoked) throw new BrokerException("HANDLE_INVALID", "Run handle was revoked.");
                long elapsed=clock.Timestamp-entry.IssuedTimestamp;if(elapsed<0||elapsed>=Lifetime.TotalSeconds*Stopwatch.Frequency){entry.Revoked=true;throw new BrokerException("HANDLE_EXPIRED","Run handle expired.");}
                if (tx != entry.Record.TransactionId || !Eq(authenticatedBackend.ServiceSid, entry.Record.BackendServiceSid) || !Eq(authenticatedBackend.ServiceInstanceId, entry.BackendInstance)) throw new BrokerException("HANDLE_INVALID", "Transaction/backend binding mismatch.");
                entry.Consumed = true; terminalTransactions.Add(tx); return entry.Record;
            }
        }
        public void RevokeUnconsumed(Guid tx)
        { lock (gate) { foreach (HandleEntry entry in handles.Values.Where(x => x.Record.TransactionId == tx)) if (!entry.Consumed) entry.Revoked = true; } }
        private byte[] Digest(string handle)
        {
            byte[] clear = DecodeNonce(handle);
            try { using (HMACSHA256 h = new HMACSHA256(digestKey)) return h.ComputeHash(clear); }
            finally { Array.Clear(clear, 0, clear.Length); }
        }
        private static string RandomHandle()
        { byte[] b = new byte[32]; using (RandomNumberGenerator rng = RandomNumberGenerator.Create()) rng.GetBytes(b); try { return Convert.ToBase64String(b).TrimEnd('=').Replace('+', '-').Replace('/', '_'); } finally { Array.Clear(b, 0, b.Length); } }
        private static byte[] DecodeNonce(string value)
        {
            if (String.IsNullOrEmpty(value) || value.IndexOf('=') >= 0 || value.Any(c=>!(c>='A'&&c<='Z'||c>='a'&&c<='z'||c>='0'&&c<='9'||c=='_'||c=='-'))) throw new BrokerException("SCHEMA_INVALID", "Expected canonical unpadded base64url encoding.");
            string s = value.Replace('-', '+').Replace('_', '/'); while (s.Length % 4 != 0) s += "=";
            byte[] b; try { b = Convert.FromBase64String(s); } catch { throw new BrokerException("SCHEMA_INVALID", "Invalid base64url value."); }
            string canonical=Convert.ToBase64String(b).TrimEnd('=').Replace('+','-').Replace('/','_');
            if (b.Length != 32||!String.Equals(canonical,value,StringComparison.Ordinal)) { Array.Clear(b, 0, b.Length); throw new BrokerException("SCHEMA_INVALID", "Value must be canonical base64url encoding of exactly 32 random bytes."); }
            return b;
        }
        private static bool Eq(string a, string b) { return String.Equals(a, b, StringComparison.Ordinal); }
        private static PrepareRunRequest ParsePrepareRequest(JObject request)
        {
            if (request == null) throw new BrokerException("SCHEMA_INVALID", "Preparation request is missing.");
            string[] expected = {"protocol_version","type","request_id","workload","approval_refs","staging_bundle_id","manifest_sha256","client_nonce"};
            if (request.Properties().Count()!=expected.Length || request.Properties().Any(p=>!expected.Contains(p.Name,StringComparer.Ordinal))) throw new BrokerException("SCHEMA_INVALID","Preparation request fields are not the exact contract schema.");
            StrictJson.Encode(request,64*1024);
            if(request["protocol_version"].Type!=JTokenType.Integer||(int)request["protocol_version"]!=1||(string)request["type"]!="prepare_run")throw new BrokerException("SCHEMA_INVALID","Unsupported preparation protocol version/type.");
            JArray approvals=request["approval_refs"] as JArray;if(approvals==null||approvals.Count<1||approvals.Count>ProtocolLimits.ApprovalRefs||approvals.Any(x=>x.Type!=JTokenType.String||String.IsNullOrWhiteSpace((string)x)))throw new BrokerException("SCHEMA_INVALID","approval_refs must contain 1 through 32 opaque string IDs.");
            string digest=(string)request["manifest_sha256"];if(digest==null||digest.Length!=64||digest.Any(c=>!(c>='0'&&c<='9'||c>='a'&&c<='f')))throw new BrokerException("SCHEMA_INVALID","manifest_sha256 must be 64 lowercase hexadecimal characters.");
            string bundle=(string)request["staging_bundle_id"];Guid bundleId;if(!Guid.TryParseExact(bundle,"D",out bundleId)||bundleId==Guid.Empty)throw new BrokerException("SCHEMA_INVALID","staging_bundle_id must be a broker-issued 128-bit ID.");
            string requestId=(string)request["request_id"];Guid transaction;if(!Guid.TryParseExact(requestId,"D",out transaction)||requestId[14]!='4'||"89abAB".IndexOf(requestId[19])<0)throw new BrokerException("SCHEMA_INVALID","request_id must be a UUIDv4 transaction ID.");
            byte[] nonce=DecodeNonce((string)request["client_nonce"]);Array.Clear(nonce,0,nonce.Length);
            return new PrepareRunRequest{RequestId=requestId,Workload=(string)request["workload"],ApprovalRefs=approvals.Select(x=>(string)x).ToArray(),StagingBundleId=bundle,ManifestSha256=digest,ClientNonce=(string)request["client_nonce"]};
        }
        private void EnsureOpen() { if (disposed) throw new ObjectDisposedException("RunHandleRegistry"); }
        public void Dispose() { lock (gate) { if (disposed) return; disposed = true; foreach (HandleEntry e in handles.Values) Array.Clear(e.KeyedDigest, 0, e.KeyedDigest.Length); Array.Clear(digestKey, 0, digestKey.Length); handles.Clear(); trusted.Clear(); } }
    }

    public sealed class BrokerProtocolSession : IDisposable
    {
        private enum SessionState { New, Acked, ManifestAccepted, Terminal }
        private readonly RunHandleRegistry registry;
        private readonly ServiceIdentityRegistration backendRegistration;
        private readonly ServiceIdentityRegistration brokerRegistration;
        private readonly uint brokerProcessId;
        private readonly IRetainedProcessPeer backendPeer;
        private readonly uint pipeClientPid;
        private TrustedRunRecord record;
        private string clientNonce, brokerNonce, runHandle;
        private SessionState state;
        public BrokerProtocolSession(RunHandleRegistry handles, ServiceIdentityRegistration backend, ServiceIdentityRegistration broker, uint brokerPid, IRetainedProcessPeer peer, uint pipePid)
        { registry = handles; backendRegistration = backend; brokerRegistration=broker; brokerProcessId=brokerPid; backendPeer = peer; pipeClientPid = pipePid; state = SessionState.New; }
        public TrustedRunRecord AuthorizedRecord { get { if(record==null)throw new BrokerException("PROTOCOL_ERROR","No transaction has been authorized by this session.");return record; } }
        public JObject AcceptLaunch(JObject launch)
        {
            if (state != SessionState.New) throw new BrokerException("PROTOCOL_ERROR", "Duplicate or out-of-order launch request.");
            PeerAuthenticator.Authenticate(backendPeer, pipeClientPid, backendRegistration);
            record = registry.Consume(launch, backendPeer, pipeClientPid, backendRegistration);PeerAuthenticator.RequireStillLive(backendPeer); clientNonce = (string)launch["client_nonce"]; runHandle = (string)launch["run_handle"]; brokerNonce = NewNonce();
            JObject ack = new JObject {
                { "protocol_version", 1 }, { "type", "hello_ack" }, { "request_id", record.TransactionId.ToString("D") },
                { "client_nonce", clientNonce }, { "broker_nonce", brokerNonce },
                { "broker_service_instance_id", brokerRegistration.ServiceInstanceId }, { "service_pid", brokerProcessId },
                { "service_sid", brokerRegistration.ServiceSid }, { "service_version", brokerRegistration.ServiceVersion }, { "image_sha256", brokerRegistration.ImageSha256 }
            };
            state = SessionState.Acked; return ack;
        }
        public JObject AcceptResolvedManifest(JObject message)
        {
            if (state != SessionState.Acked) throw new BrokerException("PROTOCOL_ERROR", "Manifest arrived outside the post-ack phase.");
            PeerAuthenticator.RequireStillLive(backendPeer);
            MessageSchema.Validate(message);
            if (!Eq((string)message["request_id"], record.TransactionId.ToString("D")) || !Eq((string)message["client_nonce"], clientNonce) ||
                !Eq((string)message["broker_nonce"], brokerNonce) || !Eq((string)message["run_handle"], runHandle)) throw new BrokerException("PROTOCOL_ERROR", "Manifest transaction, nonce, or handle binding mismatch.");
            string digest = TrustedRunRecord.Hash(StrictJson.CanonicalManifestBytes((JObject)message["manifest"]));
            if (!Eq(digest, record.ManifestSha256) || !JToken.DeepEquals(message["manifest"], record.Manifest)) throw new BrokerException("POLICY_REJECTED", "Manifest differs from broker-owned immutable authorization data.");
            state = SessionState.ManifestAccepted; return (JObject)record.Manifest.DeepClone();
        }
        public void MarkTerminal() { if (state != SessionState.ManifestAccepted) throw new BrokerException("PROTOCOL_ERROR", "Terminal frame before trusted manifest acceptance."); PeerAuthenticator.RequireStillLive(backendPeer); state = SessionState.Terminal; runHandle=null;clientNonce=null;brokerNonce=null; }
        public void Dispose(){runHandle=null;clientNonce=null;brokerNonce=null;record=null;backendPeer.Dispose();}
        private static string NewNonce() { byte[] b = new byte[32]; using (RandomNumberGenerator rng = RandomNumberGenerator.Create()) rng.GetBytes(b); try { return Convert.ToBase64String(b).TrimEnd('=').Replace('+','-').Replace('/','_'); } finally { Array.Clear(b,0,b.Length); } }
        private static bool Eq(string a,string b) { return String.Equals(a,b,StringComparison.Ordinal); }
    }

    public sealed class BackendHandshake : IDisposable
    {
        private readonly ServiceIdentityRegistration expectedBroker;
        private readonly IRetainedProcessPeer retainedBroker;
        private readonly uint pipeServerPid;
        private readonly LaunchExchange exchange = new LaunchExchange();
        private string transactionId,clientNonce,runHandle,brokerNonce;
        public BackendHandshake(ServiceIdentityRegistration broker, IRetainedProcessPeer peer, uint serverPid)
        { expectedBroker = broker; retainedBroker = peer; pipeServerPid = serverPid; }
        public void AuthenticateBeforeSendingHandle(JObject launch)
        {
            PeerAuthenticator.Authenticate(retainedBroker, pipeServerPid, expectedBroker);
            exchange.Begin(launch);
            transactionId=(string)launch["request_id"];clientNonce=(string)launch["client_nonce"];runHandle=(string)launch["run_handle"];
        }
        public void AcceptAcknowledgement(JObject ack)
        {
            MessageSchema.Validate(ack);
            if((string)ack["type"]!="hello_ack")throw new BrokerException("PROTOCOL_ERROR","Use the phase-specific pre-ack error path for terminal errors.");
            PeerAuthenticator.RequireStillLive(retainedBroker);
            ProcessIdentity actual = PeerAuthenticator.Authenticate(retainedBroker, pipeServerPid, expectedBroker);
            if ((uint)ack["service_pid"] != actual.ProcessId || !String.Equals((string)ack["service_sid"], expectedBroker.ServiceSid, StringComparison.Ordinal) ||
                !String.Equals((string)ack["broker_service_instance_id"], expectedBroker.ServiceInstanceId, StringComparison.Ordinal) ||
                !String.Equals((string)ack["service_version"], expectedBroker.ServiceVersion, StringComparison.Ordinal) ||
                !String.Equals((string)ack["image_sha256"], expectedBroker.ImageSha256, StringComparison.OrdinalIgnoreCase)) throw new BrokerException("PEER_INVALID", "hello_ack identity does not match the authenticated retained broker process.");
            exchange.AcceptAcknowledgement(ack);
            if((string)ack["type"]=="hello_ack")brokerNonce=(string)ack["broker_nonce"];
        }
        public void AcceptPreAcknowledgementError(JObject error,Stream terminalPipe)
        {PeerAuthenticator.RequireStillLive(retainedBroker);MessageSchema.Validate(error);if((string)error["type"]!="error"||error["broker_nonce"].Type!=JTokenType.Null)throw new BrokerException("PROTOCOL_ERROR","Pre-ack error must be terminal and have a null broker nonce.");exchange.AcceptAcknowledgement(error);exchange.RequireTerminalEof(terminalPipe);Clear();retainedBroker.Dispose();}
        public void AcceptPreManifestError(JObject error,Stream terminalPipe)
        {PeerAuthenticator.RequireStillLive(retainedBroker);exchange.AcceptPreManifestError(error);exchange.RequireTerminalEof(terminalPipe);Clear();retainedBroker.Dispose();}
        public JObject CreateResolvedManifest(TrustedRunRecord trusted)
        {
            PeerAuthenticator.RequireStillLive(retainedBroker);
            if(trusted==null||!String.Equals(trusted.TransactionId.ToString("D"),transactionId,StringComparison.Ordinal))throw new BrokerException("POLICY_REJECTED","Backend trusted record does not match the authenticated launch transaction.");
            JObject manifest=trusted.Manifest;
            JObject frame=new JObject{{"protocol_version",1},{"type","resolved_manifest"},{"request_id",transactionId},{"client_nonce",clientNonce},{"broker_nonce",brokerNonce},{"run_handle",runHandle},{"manifest_sha256",trusted.ManifestSha256},{"manifest",manifest}};
            return exchange.BindManifest(frame);
        }
        public void AcceptTerminal(JObject terminal, Stream terminalPipe)
        { PeerAuthenticator.RequireStillLive(retainedBroker); exchange.AcceptTerminal(terminal); exchange.RequireTerminalEof(terminalPipe); Clear(); retainedBroker.Dispose(); }
        private void Clear(){exchange.ClearSensitiveState();transactionId=null;clientNonce=null;runHandle=null;brokerNonce=null;}
        public void Dispose(){Clear();retainedBroker.Dispose();}
    }

    public sealed class JournalRecord
    {
        public long Sequence;
        public Guid TransactionId, InternalRunId;
        public string State, BootId, JobName, JobPolicy, ProcessCreationFileTime, AppContainerSid;
        public string RunVolumeIdentity, CandidateVolumeIdentity, CleanupState;
        public string[] ReservationIds;
        public bool Suspended, Assigned, GuardHandleReady, ProfileCreated, AclApplied;
        public uint? ProcessId;
        public int[] ErrorCodes;
        public JObject ToJson()
        {
            return new JObject {
                {"version",1},{"sequence",Sequence},{"transaction_id",TransactionId.ToString("D")},{"internal_run_id",InternalRunId.ToString("D")},
                {"state",State},{"boot_id",BootId??""},{"job_name",JobName??""},{"job_policy",JobPolicy??""},
                {"process_id",ProcessId.HasValue?(JToken)new JValue(ProcessId.Value):JValue.CreateNull()},{"process_creation_filetime",ProcessCreationFileTime??""},
                {"appcontainer_sid",AppContainerSid??""},{"run_volume_identity",RunVolumeIdentity??""},{"candidate_volume_identity",CandidateVolumeIdentity??""},
                {"reservation_ids",new JArray(ReservationIds??new string[0])},{"suspended",Suspended},{"assigned",Assigned},
                {"guard_handle_ready",GuardHandleReady},{"profile_created",ProfileCreated},{"acl_applied",AclApplied},
                {"cleanup_state",CleanupState??"PENDING"},{"error_codes",new JArray(ErrorCodes??new int[0])}
            };
        }
        public static JournalRecord FromJson(JObject j)
        {
            string[] fields={"version","sequence","transaction_id","internal_run_id","state","boot_id","job_name","job_policy","process_id","process_creation_filetime","appcontainer_sid","run_volume_identity","candidate_volume_identity","reservation_ids","suspended","assigned","guard_handle_ready","profile_created","acl_applied","cleanup_state","error_codes"};
            if(j==null||j.Properties().Count()!=fields.Length||j.Properties().Any(p=>!fields.Contains(p.Name,StringComparer.Ordinal)))throw new BrokerException("JOURNAL_INVALID","Journal record schema has missing or unknown fields.");
            if ((int)j["version"]!=1) throw new BrokerException("JOURNAL_INVALID","Unknown journal version.");
            return new JournalRecord { Sequence=(long)j["sequence"],TransactionId=Guid.Parse((string)j["transaction_id"]),InternalRunId=Guid.Parse((string)j["internal_run_id"]),
                State=(string)j["state"],BootId=(string)j["boot_id"],JobName=(string)j["job_name"],JobPolicy=(string)j["job_policy"],
                ProcessId=j["process_id"].Type==JTokenType.Null?(uint?)null:(uint)j["process_id"],ProcessCreationFileTime=(string)j["process_creation_filetime"],
                AppContainerSid=(string)j["appcontainer_sid"],RunVolumeIdentity=(string)j["run_volume_identity"],CandidateVolumeIdentity=(string)j["candidate_volume_identity"],
                ReservationIds=((JArray)j["reservation_ids"]).Select(x=>(string)x).ToArray(),Suspended=(bool)j["suspended"],Assigned=(bool)j["assigned"],
                GuardHandleReady=(bool)j["guard_handle_ready"],ProfileCreated=(bool)j["profile_created"],AclApplied=(bool)j["acl_applied"],CleanupState=(string)j["cleanup_state"],ErrorCodes=((JArray)j["error_codes"]).Select(x=>(int)x).ToArray() };
        }
    }

    public interface IRunJournal { void AppendDurable(JournalRecord record); IList<JournalRecord> ReadAll(); }

    internal static class BrokerStateCodec
    {
        internal const int MaximumRecordBytes=64*1024;
        internal static JObject ParseStrictObject(byte[] body,string code)
        {
            try{using(StringReader sr=new StringReader(new UTF8Encoding(false,true).GetString(body)))using(JsonTextReader reader=new JsonTextReader(sr)){reader.DateParseHandling=DateParseHandling.None;reader.MaxDepth=ProtocolLimits.JsonDepth;reader.SupportMultipleContent=false;JsonLoadSettings settings=new JsonLoadSettings();settings.DuplicatePropertyNameHandling=DuplicatePropertyNameHandling.Error;settings.CommentHandling=CommentHandling.Load;JToken token=JToken.ReadFrom(reader,settings);JObject obj=token as JObject;if(obj==null||reader.Read())throw new Exception();return obj;}}
            catch{throw new BrokerException(code,"Broker state record is malformed, duplicated, or contains trailing data.");}
        }
    }

    public sealed class FileLedgerPersistence : ILedgerPersistence
    {
        private readonly string path; private readonly object gate=new object(); private long version;
        public FileLedgerPersistence(string brokerOwnedPath){if(String.IsNullOrWhiteSpace(brokerOwnedPath))throw new ArgumentException("Ledger path required.");path=brokerOwnedPath;IList<LedgerReservation> ignored=Load();}
        public IList<LedgerReservation> Load()
        {
            lock(gate){List<LedgerReservation> last=new List<LedgerReservation>();if(!File.Exists(path))return last;using(FileStream f=new FileStream(path,FileMode.Open,FileAccess.Read,FileShare.ReadWrite)){long expected=1;while(f.Position<f.Length){byte[] h=ReadExact(f,4);uint n=BitConverter.ToUInt32(h,0);if(n==0||n>BrokerStateCodec.MaximumRecordBytes)throw new BrokerException("LEDGER_INVALID","Ledger snapshot length is invalid.");byte[] body=ReadExact(f,checked((int)n));byte[] claimed=ReadExact(f,32),actual;using(SHA256 sha=SHA256.Create())actual=sha.ComputeHash(body);if(!FixedEquals(claimed,actual))throw new BrokerException("LEDGER_INVALID","Ledger snapshot integrity check failed.");JObject root=BrokerStateCodec.ParseStrictObject(body,"LEDGER_INVALID");string[] rootFields={"version","sequence","reservations"};if(root.Properties().Count()!=rootFields.Length||root.Properties().Any(p=>!rootFields.Contains(p.Name,StringComparer.Ordinal)))throw new BrokerException("LEDGER_INVALID","Ledger snapshot has missing or unknown fields.");if((int)root["version"]!=1||(long)root["sequence"]!=expected++)throw new BrokerException("LEDGER_INVALID","Ledger version/sequence mismatch; reservation state is quarantined.");JArray array=root["reservations"] as JArray;if(array==null)throw new BrokerException("LEDGER_INVALID","Ledger reservation array is missing.");last=array.Select(ParseReservation).ToList();}version=expected-1;return last;}}
        }
        public void Commit(IList<LedgerReservation> next)
        {
            lock(gate){JArray items=new JArray(next.Select(SerializeReservation));JObject root=new JObject{{"version",1},{"sequence",version+1},{"reservations",items}};byte[] body=Encoding.UTF8.GetBytes(root.ToString(Formatting.None)),hash;if(body.Length>BrokerStateCodec.MaximumRecordBytes)throw new BrokerException("LEDGER_INVALID","Ledger snapshot exceeds its bounded internal storage encoding.");using(SHA256 sha=SHA256.Create())hash=sha.ComputeHash(body);byte[] header=BitConverter.GetBytes((uint)body.Length);using(FileStream f=new FileStream(path,FileMode.Append,FileAccess.Write,FileShare.Read)){f.Write(header,0,4);f.Write(body,0,body.Length);f.Write(hash,0,hash.Length);f.Flush(true);}version++;}
        }
        private static JObject SerializeReservation(LedgerReservation r){return new JObject{{"id",r.Id.ToString("D")},{"transaction_id",r.TransactionId.ToString("D")},{"class",r.Class.ToString()},{"physical_upper_bound",r.PhysicalUpperBound.ToString(CultureInfo.InvariantCulture)},{"state",r.State.ToString()},{"backing_file_identity",r.BackingFileIdentity??""},{"volume_identity",r.VolumeIdentity??""},{"actual_allocated_bytes",r.ActualAllocatedBytes.ToString(CultureInfo.InvariantCulture)}};}
        private static LedgerReservation ParseReservation(JToken t){JObject o=t as JObject;string[] fields={"id","transaction_id","class","physical_upper_bound","state","backing_file_identity","volume_identity","actual_allocated_bytes"};if(o==null||o.Properties().Count()!=fields.Length||o.Properties().Any(p=>!fields.Contains(p.Name,StringComparer.Ordinal)))throw new BrokerException("LEDGER_INVALID","Invalid ledger reservation schema.");VolumeClass c;ReservationState s;if(!Enum.TryParse((string)o["class"],out c)||!Enum.TryParse((string)o["state"],out s))throw new BrokerException("LEDGER_INVALID","Unknown ledger enum.");return new LedgerReservation{Id=Guid.Parse((string)o["id"]),TransactionId=Guid.Parse((string)o["transaction_id"]),Class=c,PhysicalUpperBound=UInt64.Parse((string)o["physical_upper_bound"],CultureInfo.InvariantCulture),State=s,BackingFileIdentity=(string)o["backing_file_identity"],VolumeIdentity=(string)o["volume_identity"],ActualAllocatedBytes=UInt64.Parse((string)o["actual_allocated_bytes"],CultureInfo.InvariantCulture)};}
        private static byte[] ReadExact(Stream s,int n){byte[] b=new byte[n];int o=0;while(o<n){int r=s.Read(b,o,n-o);if(r<=0)throw new BrokerException("LEDGER_INVALID","Torn ledger transaction; block allocations pending reconciliation.");o+=r;}return b;}
        private static bool FixedEquals(byte[] a,byte[] b){if(a.Length!=b.Length)return false;int d=0;for(int i=0;i<a.Length;i++)d|=a[i]^b[i];return d==0;}
    }

    // Broker-side append-only prototype journal. A torn record is corruption, never guessed away.
    // Service-SID ACL provisioning is an installation responsibility and is not implemented here.
    public sealed class FileRunJournal : IRunJournal
    {
        private readonly string path; private readonly object gate=new object(); private long sequence;
        public FileRunJournal(string brokerOwnedPath) { if(String.IsNullOrWhiteSpace(brokerOwnedPath))throw new ArgumentException("Journal path required.");path=brokerOwnedPath; if(File.Exists(path))sequence=ReadAll().Count; }
        public void AppendDurable(JournalRecord record)
        {
            lock(gate){long nextSequence=sequence+1;record.Sequence=nextSequence;byte[] body=Encoding.UTF8.GetBytes(record.ToJson().ToString(Formatting.None));if(body.Length>BrokerStateCodec.MaximumRecordBytes)throw new BrokerException("JOURNAL_INVALID","Journal record exceeds its bounded internal storage encoding.");byte[] digest;
                using(SHA256 sha=SHA256.Create())digest=sha.ComputeHash(body);byte[] header=BitConverter.GetBytes((uint)body.Length);
                using(FileStream f=new FileStream(path,FileMode.Append,FileAccess.Write,FileShare.Read)){f.Write(header,0,header.Length);f.Write(body,0,body.Length);f.Write(digest,0,digest.Length);f.Flush(true);}sequence=nextSequence;}
        }
        public IList<JournalRecord> ReadAll()
        {
            lock(gate){List<JournalRecord> records=new List<JournalRecord>();if(!File.Exists(path))return records;
                using(FileStream f=new FileStream(path,FileMode.Open,FileAccess.Read,FileShare.ReadWrite)){long expected=1;while(f.Position<f.Length){byte[] h=ReadExact(f,4);uint len=BitConverter.ToUInt32(h,0);if(len==0||len>BrokerStateCodec.MaximumRecordBytes)throw new BrokerException("JOURNAL_INVALID","Journal record length is invalid.");byte[] body=ReadExact(f,checked((int)len));byte[] claimed=ReadExact(f,32);byte[] actual;using(SHA256 sha=SHA256.Create())actual=sha.ComputeHash(body);if(!FixedEquals(claimed,actual))throw new BrokerException("JOURNAL_INVALID","Journal record integrity check failed.");JObject json=BrokerStateCodec.ParseStrictObject(body,"JOURNAL_INVALID");JournalRecord r=JournalRecord.FromJson(json);if(r.Sequence!=expected++)throw new BrokerException("JOURNAL_INVALID","Journal sequence gap or replay detected.");records.Add(r);}}
                sequence=records.Count;return records;}
        }
        private static byte[] ReadExact(Stream s,int count){byte[] b=new byte[count];int o=0;while(o<count){int n=s.Read(b,o,count-o);if(n<=0)throw new BrokerException("JOURNAL_INVALID","Torn or partial journal record; preserve resources.");o+=n;}return b;}
        private static bool FixedEquals(byte[] a,byte[] b){if(a.Length!=b.Length)return false;int x=0;for(int i=0;i<a.Length;i++)x|=a[i]^b[i];return x==0;}
    }

    public enum GuardEventKind { GUARD_STARTED, TERMINATE_REQUESTED, JOB_EMPTY, JOB_QUERY_FAILED, GUARD_STOPPING }
    public sealed class GuardEvent
    {
        public Guid RunId, GuardInstanceId; public long Sequence; public GuardEventKind Event; public long ObservationUtcTicks; public uint? ActiveMembers; public int[] ErrorCodes;
    }
    public interface ICleanupGuard
    {
        bool StartReady(Guid runId, out int errorCode);
        bool RequestTerminationAndVerifyEmpty(Guid runId, out uint activeMembers, out int errorCode);
    }
    public interface IJobRecoveryProbe { bool QueryEmpty(out uint activeMembers, out int errorCode); bool WaitUntilEmpty(TimeSpan grace,out uint activeMembers,out int errorCode); bool QueryRootProcessExited(out int errorCode); bool Terminate(out int errorCode); }
    public interface IResourceCleanup { bool CleanupExactRecordedResources(out string failedStep); }

    public sealed class BrokerLifecycle
    {
        private readonly object gate=new object(); private readonly IRunJournal journal; private readonly ICleanupGuard guard;
        private readonly IJobRecoveryProbe job; private readonly IResourceCleanup cleanup;
        private readonly JournalRecord record; private BrokerRunState state; private bool preparedDurable;
        public BrokerRunState State { get { lock(gate)return state; } }
        public BrokerLifecycle(IRunJournal journal,ICleanupGuard guard,IJobRecoveryProbe job,IResourceCleanup cleanup,JournalRecord initial)
        {if(journal==null||guard==null||job==null||cleanup==null||initial==null)throw new ArgumentNullException();this.journal=journal;this.guard=guard;this.job=job;this.cleanup=cleanup;record=initial;state=BrokerRunState.PREPARED;}
        public void RecordPrepared(){lock(gate){Require(BrokerRunState.PREPARED);if(preparedDurable)throw new BrokerException("LIFECYCLE_INVALID","Initial PREPARED record was already written.");record.State="PREPARED";record.CleanupState="PENDING";journal.AppendDurable(record);preparedDurable=true;}}
        public void RecordHandleIssued(){RecordTransition(BrokerRunState.PREPARED,BrokerRunState.HANDLE_ISSUED,"HANDLE_ISSUED");}
        public void RecordHandleConsumed(){RecordTransition(BrokerRunState.HANDLE_ISSUED,BrokerRunState.HANDLE_CONSUMED,"HANDLE_CONSUMED");}
        public void RecordHelloAckSent(){RecordTransition(BrokerRunState.HANDLE_CONSUMED,BrokerRunState.HELLO_ACK_SENT,"HELLO_ACK_SENT");}
        public void RecordManifestVerified(){RecordTransition(BrokerRunState.HELLO_ACK_SENT,BrokerRunState.MANIFEST_VERIFIED,"MANIFEST_VERIFIED");}
        public void BeforeResume(LauncherVerification verification,uint pid,ulong creationFileTime,string jobName,string policy,string appSid,string runVolume,string candidateVolume,string[] reservations)
        {
            lock(gate)
            {
                Require(BrokerRunState.MANIFEST_VERIFIED);
                bool evidence=preparedDurable&&verification!=null&&verification.Passed&&pid!=0&&creationFileTime!=0&&!String.IsNullOrEmpty(jobName)&&!String.IsNullOrEmpty(policy)&&!String.IsNullOrEmpty(appSid)&&!String.IsNullOrEmpty(runVolume)&&reservations!=null;
                if(!evidence){FailPreResume(0);throw new BrokerException("VERIFY_FAILED","Durable pre-resume record requires a prior PREPARED journal and complete verified process, Job, volume, ACL/profile and guard evidence.");}
                record.State="STARTING";record.ProcessId=pid;record.ProcessCreationFileTime=creationFileTime.ToString(CultureInfo.InvariantCulture);record.JobName=jobName;record.JobPolicy=policy;record.AppContainerSid=appSid;record.RunVolumeIdentity=runVolume;record.CandidateVolumeIdentity=candidateVolume;record.ReservationIds=(string[])reservations.Clone();record.Suspended=true;record.Assigned=true;record.GuardHandleReady=verification.GuardReady;record.ProfileCreated=true;record.AclApplied=true;record.CleanupState="PENDING";
                try{journal.AppendDurable(record);}catch{FailPreResume(1);throw new BrokerException("CLEANUP_PENDING","Pre-resume journal flush failed; suspended Job termination was requested and resources remain pending.");}
                int guardError=0;bool ready=false;try{ready=guard.StartReady(record.InternalRunId,out guardError);}catch{guardError=1;}
                if(!ready){record.GuardHandleReady=false;FailPreResume(guardError);throw new BrokerException("CLEANUP_PENDING","Cleanup guard did not acknowledge its pre-open Job/event handles; suspended child was not resumed.");}
                state=BrokerRunState.STARTING;
            }
        }
        public ResumePermit ResumeAfterDurablePreResumeRecord(LauncherVerification verification,PreparedChildInput preparedInput,Func<uint> resumeThread)
        {lock(gate){Require(BrokerRunState.STARTING);try{IList<JournalRecord> all=journal.ReadAll();JournalRecord durable=all.LastOrDefault(x=>x.TransactionId==record.TransactionId&&x.InternalRunId==record.InternalRunId);if(durable==null||durable.State!="STARTING"||!durable.Suspended||!durable.Assigned||!durable.GuardHandleReady)throw new BrokerException("JOURNAL_INVALID","Complete durable pre-resume record is absent.");return ResumeGate.ResumeOnlyAfterVerification(verification,preparedInput,resumeThread);}catch{FailPreResume(0);throw;}}}
        public void MarkRunning(){lock(gate){Require(BrokerRunState.STARTING);record.State="RUNNING";try{journal.AppendDurable(record);state=BrokerRunState.RUNNING;}catch{FailPreResume(1);throw;}}}
        public void FailClosedBeforeResume(int errorCode)
        {lock(gate){if(state==BrokerRunState.RUNNING||state==BrokerRunState.COMPLETED||state==BrokerRunState.FAILED_CLEAN)throw new BrokerException("LIFECYCLE_INVALID","Pre-resume failure path cannot be used after execution starts or completes.");FailPreResume(errorCode);}}
        public BrokerRunState StopAndCleanup(bool brokerAlive,bool guardAlive)
        {
            lock(gate){if(state!=BrokerRunState.RUNNING&&state!=BrokerRunState.STARTING&&state!=BrokerRunState.CLEANUP_PENDING)throw new BrokerException("LIFECYCLE_INVALID","Run cannot enter cleanup from current state.");state=BrokerRunState.TERMINATING;
                if(!brokerAlive){if(guardAlive){try{uint observed;int guardError;guard.RequestTerminationAndVerifyEmpty(record.InternalRunId,out observed,out guardError);}catch{}}record.State="CLEANUP_PENDING";record.CleanupState="PENDING";state=BrokerRunState.CLEANUP_PENDING;return state;}
                record.State="TERMINATING";bool journalReady=true;try{journal.AppendDurable(record);}catch{journalReady=false;}
                try
                {
                    uint guardMembers=UInt32.MaxValue;int guardError=0;bool guardVerified=false;
                    if(guardAlive){try{guardVerified=guard.RequestTerminationAndVerifyEmpty(record.InternalRunId,out guardMembers,out guardError)&&guardMembers==0;}catch{guardError=1;guardVerified=false;}}
                    int termError=0;uint active=UInt32.MaxValue;int queryError=0,rootError=0;bool terminated=job.Terminate(out termError);bool queried=terminated&&job.WaitUntilEmpty(TimeSpan.FromMilliseconds(ProtocolLimits.CleanupGraceMilliseconds),out active,out queryError);bool rootExited=queried&&job.QueryRootProcessExited(out rootError);bool empty=queried&&active==0&&rootExited;
                    if(!empty||!guardVerified||!journalReady){record.ErrorCodes=(record.ErrorCodes??new int[0]).Concat(new[]{termError,queryError,rootError,guardError}).Where(x=>x!=0).ToArray();return PersistPending();}
                    state=BrokerRunState.CLEANING;record.State="CLEANING";journal.AppendDurable(record);string failed;
                    if(!cleanup.CleanupExactRecordedResources(out failed))return PersistPending();
                    record.State="COMPLETED";record.CleanupState="VERIFIED";journal.AppendDurable(record);state=BrokerRunState.COMPLETED;return state;
                }
                catch { return PersistPending(); }}
        }
        public static BrokerRunState Recover(IRunJournal journal,IJobRecoveryProbe job,IResourceCleanup cleanup,JournalRecord last)
        {
            if(journal==null||job==null||cleanup==null||last==null)return BrokerRunState.CLEANUP_PENDING;
            if(last.CleanupState=="VERIFIED"&&last.State=="COMPLETED")return BrokerRunState.COMPLETED;
            try {uint active;int error=0,rootError=0;if(!job.QueryEmpty(out active,out error)||active!=0||!job.QueryRootProcessExited(out rootError)){if(!job.Terminate(out error)||!job.WaitUntilEmpty(TimeSpan.FromMilliseconds(ProtocolLimits.CleanupGraceMilliseconds),out active,out error)||active!=0||!job.QueryRootProcessExited(out rootError)){last.State="CLEANUP_PENDING";last.CleanupState="PENDING";last.ErrorCodes=(last.ErrorCodes??new int[0]).Concat(new[]{error,rootError}).Where(x=>x!=0).ToArray();journal.AppendDurable(last);return BrokerRunState.CLEANUP_PENDING;}}
                string failed;if(!cleanup.CleanupExactRecordedResources(out failed)){last.State="CLEANUP_PENDING";last.CleanupState="PENDING";journal.AppendDurable(last);return BrokerRunState.CLEANUP_PENDING;}
                last.State="COMPLETED";last.CleanupState="VERIFIED";journal.AppendDurable(last);return BrokerRunState.COMPLETED;}
            catch { try{last.State="CLEANUP_PENDING";last.CleanupState="PENDING";journal.AppendDurable(last);}catch{}return BrokerRunState.CLEANUP_PENDING; }
        }
        private BrokerRunState PersistPending(){record.State="CLEANUP_PENDING";record.CleanupState="PENDING";try{journal.AppendDurable(record);}catch{}state=BrokerRunState.CLEANUP_PENDING;return state;}
        private void FailPreResume(int errorCode){int terminateError=0,queryError=0;uint active=UInt32.MaxValue;try{job.Terminate(out terminateError);job.WaitUntilEmpty(TimeSpan.FromMilliseconds(ProtocolLimits.CleanupGraceMilliseconds),out active,out queryError);}catch{queryError=1;}record.ErrorCodes=(record.ErrorCodes??new int[0]).Concat(new[]{errorCode,terminateError,queryError}).Where(x=>x!=0).ToArray();record.State="CLEANUP_PENDING";record.CleanupState="PENDING";try{journal.AppendDurable(record);}catch{}state=BrokerRunState.CLEANUP_PENDING;}
        private void RecordTransition(BrokerRunState expected,BrokerRunState next,string durableState){lock(gate){Require(expected);if(expected==BrokerRunState.PREPARED&&!preparedDurable)throw new BrokerException("JOURNAL_INVALID","Cannot issue a capability before PREPARED is durable.");record.State=durableState;journal.AppendDurable(record);state=next;}}
        private void Require(BrokerRunState expected){if(state!=expected)throw new BrokerException("LIFECYCLE_INVALID","Unexpected broker lifecycle state.");}
    }

    public sealed class LedgerReservation
    {
        public Guid Id,TransactionId; public VolumeClass Class; public ulong PhysicalUpperBound,ActualAllocatedBytes; public ReservationState State; public string BackingFileIdentity,VolumeIdentity;
    }
    public sealed class VerifiedVolumeCleanupProof
    {
        public Guid ReservationId { get; private set; }
        public string FileIdentity { get; private set; }
        public string VolumeIdentity { get; private set; }
        public bool DetachedAndDeleted { get; private set; }
        internal VerifiedVolumeCleanupProof(Guid reservationId,string fileIdentity,string volumeIdentity,bool detachedAndDeleted){ReservationId=reservationId;FileIdentity=fileIdentity;VolumeIdentity=volumeIdentity;DetachedAndDeleted=detachedAndDeleted;}
    }
    public interface ILedgerPersistence { IList<LedgerReservation> Load(); void Commit(IList<LedgerReservation> next); }
    public sealed class ResourceLedger
    {
        private readonly object gate=new object();private readonly ILedgerPersistence persistence;private readonly List<LedgerReservation> entries=new List<LedgerReservation>();private readonly ulong budget;private bool reconciled;
        public ResourceLedger(ulong configuredPhysicalBudget,ILedgerPersistence durableStore){if(configuredPhysicalBudget==0)throw new ArgumentOutOfRangeException("configuredPhysicalBudget");if(durableStore==null)throw new ArgumentNullException("durableStore");budget=configuredPhysicalBudget;persistence=durableStore;IList<LedgerReservation> loaded=persistence.Load();if(loaded!=null)entries.AddRange(loaded.Select(CloneOne));}
        public LedgerReservation Reserve(Guid tx,VolumeClass cls,ulong physicalUpperBound)
        {
            lock(gate){EnsureReconciled();if(tx==Guid.Empty||physicalUpperBound==0)throw new BrokerException("POLICY_REJECTED","Invalid reservation request.");int runs=entries.Count(x=>x.Class==VolumeClass.Run&&x.State!=ReservationState.RELEASED);int candidates=entries.Count(x=>x.Class==VolumeClass.Candidate&&x.State!=ReservationState.RELEASED);ulong used=entries.Where(x=>x.State!=ReservationState.RELEASED).Aggregate(0UL,(sum,x)=>checked(sum+x.PhysicalUpperBound));
                if((cls==VolumeClass.Run&&runs>=4)||(cls==VolumeClass.Candidate&&candidates>=16)||used>budget||physicalUpperBound>budget-used)throw new BrokerException("POLICY_REJECTED","Storage reservation limit would be exceeded.");
                LedgerReservation r=new LedgerReservation{Id=Guid.NewGuid(),TransactionId=tx,Class=cls,PhysicalUpperBound=physicalUpperBound,State=ReservationState.RESERVED};List<LedgerReservation> next=Clone();next.Add(r);persistence.Commit(next);entries.Add(r);return CloneOne(r);}
        }
        public void Transition(Guid id,ReservationState nextState)
        {
            if(nextState==ReservationState.RELEASED)throw new BrokerException("CLEANUP_PENDING","Reservation release requires broker-issued exact detach and deletion evidence.");
            lock(gate){EnsureReconciled();LedgerReservation old=entries.SingleOrDefault(x=>x.Id==id);if(old==null||old.State==ReservationState.RELEASED)throw new BrokerException("LEDGER_INVALID","Reservation not found or already released.");if(nextState==ReservationState.RETAINED_CANDIDATE&&old.Class!=VolumeClass.Candidate)throw new BrokerException("LEDGER_INVALID","Run volume cannot become retained candidate storage.");if(!AllowedTransition(old.State,nextState))throw new BrokerException("LEDGER_INVALID","Illegal reservation state transition.");List<LedgerReservation> next=Clone();next.Single(x=>x.Id==id).State=nextState;persistence.Commit(next);old.State=nextState;}
        }
        internal void BindCreatedVolume(Guid id,string backingFileIdentity,string volumeIdentity,ulong actualAllocatedBytes)
        {if(String.IsNullOrWhiteSpace(backingFileIdentity)||String.IsNullOrWhiteSpace(volumeIdentity))throw new BrokerException("LEDGER_INVALID","Created volume identities are required.");lock(gate){EnsureReconciled();LedgerReservation old=entries.SingleOrDefault(x=>x.Id==id);if(old==null||old.State!=ReservationState.CREATING||!String.IsNullOrEmpty(old.BackingFileIdentity)||!String.IsNullOrEmpty(old.VolumeIdentity))throw new BrokerException("LEDGER_INVALID","Volume identity can be bound exactly once while CREATING.");List<LedgerReservation> next=Clone();LedgerReservation updated=next.Single(x=>x.Id==id);updated.BackingFileIdentity=backingFileIdentity;updated.VolumeIdentity=volumeIdentity;updated.ActualAllocatedBytes=actualAllocatedBytes;if(actualAllocatedBytes>old.PhysicalUpperBound)updated.State=ReservationState.CLEANUP_PENDING;persistence.Commit(next);entries.Clear();entries.AddRange(next);if(actualAllocatedBytes>old.PhysicalUpperBound)throw new BrokerException("CLEANUP_PENDING","Observed physical allocation exceeds its reservation; retain volume and reservation pending cleanup.");}}
        internal void ReleaseAfterVerifiedDeletion(Guid id,VerifiedVolumeCleanupProof proof)
        {if(proof==null||proof.ReservationId!=id||!proof.DetachedAndDeleted||String.IsNullOrEmpty(proof.FileIdentity)||String.IsNullOrEmpty(proof.VolumeIdentity))throw new BrokerException("CLEANUP_PENDING","Exact matching detach/deletion proof is absent.");lock(gate){EnsureReconciled();LedgerReservation old=entries.SingleOrDefault(x=>x.Id==id);if(old==null||old.State==ReservationState.RELEASED||!AllowedTransition(old.State,ReservationState.RELEASED)||String.IsNullOrEmpty(old.BackingFileIdentity)||String.IsNullOrEmpty(old.VolumeIdentity)||!String.Equals(old.BackingFileIdentity,proof.FileIdentity,StringComparison.Ordinal)||!String.Equals(old.VolumeIdentity,proof.VolumeIdentity,StringComparison.Ordinal))throw new BrokerException("CLEANUP_PENDING","Cleanup proof does not match the exact identities bound to this reservation.");List<LedgerReservation> next=Clone();next.Single(x=>x.Id==id).State=ReservationState.RELEASED;persistence.Commit(next);old.State=ReservationState.RELEASED;}}
        public IList<LedgerReservation> Snapshot(){lock(gate)return Clone().AsReadOnly();}
        public void Reconcile(IEnumerable<LedgerReservation> observed)
        {lock(gate){reconciled=false;List<LedgerReservation> next=Clone();if(observed==null){foreach(LedgerReservation x in next)if(x.State!=ReservationState.RELEASED)x.State=ReservationState.CLEANUP_PENDING;persistence.Commit(next);entries.Clear();entries.AddRange(next);throw new BrokerException("LEDGER_INVALID","Missing disk state is charged as CLEANUP_PENDING; it is never free capacity.");}Dictionary<Guid,LedgerReservation> actual=observed.ToDictionary(x=>x.Id);HashSet<Guid> known=new HashSet<Guid>(next.Select(x=>x.Id));foreach(LedgerReservation old in next){LedgerReservation seen;if(!actual.TryGetValue(old.Id,out seen)){if(old.State!=ReservationState.RELEASED)old.State=ReservationState.CLEANUP_PENDING;}else if(seen.TransactionId!=old.TransactionId||seen.PhysicalUpperBound!=old.PhysicalUpperBound||seen.Class!=old.Class||!String.Equals(seen.BackingFileIdentity??"",old.BackingFileIdentity??"",StringComparison.Ordinal)||!String.Equals(seen.VolumeIdentity??"",old.VolumeIdentity??"",StringComparison.Ordinal)||seen.ActualAllocatedBytes!=old.ActualAllocatedBytes)old.State=ReservationState.CLEANUP_PENDING;}foreach(LedgerReservation extra in actual.Values.Where(x=>!known.Contains(x.Id))){LedgerReservation q=CloneOne(extra);q.State=ReservationState.CLEANUP_PENDING;next.Add(q);}persistence.Commit(next);entries.Clear();entries.AddRange(next);reconciled=true;}}
        private void EnsureReconciled(){if(!reconciled)throw new BrokerException("LEDGER_INVALID","New reservations and state changes are blocked until startup reconciliation succeeds.");}
        private static bool AllowedTransition(ReservationState from,ReservationState to){if(from==ReservationState.RESERVED)return to==ReservationState.CREATING||to==ReservationState.CLEANUP_PENDING||to==ReservationState.RELEASED;if(from==ReservationState.CREATING)return to==ReservationState.COMMITTED_ACTIVE||to==ReservationState.RETAINED_CANDIDATE||to==ReservationState.CLEANUP_PENDING;if(from==ReservationState.COMMITTED_ACTIVE||from==ReservationState.RETAINED_CANDIDATE)return to==ReservationState.CLEANUP_PENDING||to==ReservationState.RELEASED;if(from==ReservationState.CLEANUP_PENDING)return to==ReservationState.RELEASED;return false;}
        private List<LedgerReservation> Clone(){return entries.Select(CloneOne).ToList();}
        private static LedgerReservation CloneOne(LedgerReservation x){return new LedgerReservation{Id=x.Id,TransactionId=x.TransactionId,Class=x.Class,PhysicalUpperBound=x.PhysicalUpperBound,State=x.State,BackingFileIdentity=x.BackingFileIdentity,VolumeIdentity=x.VolumeIdentity,ActualAllocatedBytes=x.ActualAllocatedBytes};}
    }
}
