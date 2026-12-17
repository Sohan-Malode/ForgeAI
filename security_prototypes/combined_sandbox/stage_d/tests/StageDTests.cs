using System;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using ForgeAI.StageD;
using Newtonsoft.Json.Linq;

internal static class StageDTests
{
    private static int passed;
    private static int failed;
    private static int skipped;
    private static int inconclusive;

    private static void Check(string name, Action test)
    {
        try { test(); passed++; Console.WriteLine("PASS " + name); }
        catch (Exception e) { failed++; Console.WriteLine("FAIL " + name + " :: " + e.GetType().Name + ": " + e.Message); }
    }

    private static void CheckAsync(string name, Func<Task> test)
    {
        try { test().GetAwaiter().GetResult(); passed++; Console.WriteLine("PASS " + name); }
        catch (Exception e) { failed++; Console.WriteLine("FAIL " + name + " :: " + e.GetType().Name + ": " + e.Message); }
    }

    private static void Throws<T>(Action action) where T : Exception
    {
        try { action(); } catch (T) { return; }
        throw new Exception("Expected " + typeof(T).Name + ".");
    }

    private static string Nonce { get { return Convert.ToBase64String(new byte[32]).TrimEnd('=').Replace('+', '-').Replace('/', '_'); } }
    private static string Hash(string text)
    {
        using (SHA256 sha = SHA256.Create()) return BitConverter.ToString(sha.ComputeHash(Encoding.UTF8.GetBytes(text))).Replace("-", "").ToLowerInvariant();
    }
    private static JObject Launch()
    {
        return new JObject {
            { "protocol_version", 1 }, { "type", "launch" },
            { "request_id", "11111111-1111-4111-8111-111111111111" },
            { "run_handle", Nonce }, { "client_nonce", Nonce }
        };
    }
    private static JObject Ack()
    {
        return new JObject {
            { "protocol_version", 1 }, { "type", "hello_ack" },
            { "request_id", "11111111-1111-4111-8111-111111111111" },
            { "client_nonce", Nonce }, { "broker_nonce", Nonce },
            { "broker_service_instance_id", "22222222-2222-4222-8222-222222222222" },
            { "service_pid", 1234 }, { "service_sid", "S-1-5-80-1" },
            { "service_version", "test" }, { "image_sha256", new string('a', 64) }
        };
    }
    private static JObject Manifest(JObject manifest)
    {
        byte[] canonical = StrictJson.CanonicalManifestBytes(manifest);
        string digest;
        using (SHA256 sha = SHA256.Create()) digest = BitConverter.ToString(sha.ComputeHash(canonical)).Replace("-", "").ToLowerInvariant();
        return new JObject {
            { "protocol_version", 1 }, { "type", "resolved_manifest" },
            { "request_id", "11111111-1111-4111-8111-111111111111" },
            { "client_nonce", Nonce }, { "broker_nonce", Nonce }, { "run_handle", Nonce },
            { "manifest_sha256", digest }, { "manifest", manifest }
        };
    }
    private static JObject Error(string reason, string phase, string cleanup, JToken brokerNonce)
    {
        return new JObject {
            { "protocol_version", 1 }, { "type", "error" },
            { "request_id", "11111111-1111-4111-8111-111111111111" }, { "client_nonce", Nonce },
            { "broker_nonce", brokerNonce }, { "reason", reason }, { "phase", phase },
            { "cleanup_state", cleanup }, { "win32_hresult_codes", new JArray() }
        };
    }
    private static JObject Result()
    {
        return new JObject {
            { "protocol_version", 1 }, { "type", "result" },
            { "request_id", "11111111-1111-4111-8111-111111111111" }, { "client_nonce", Nonce }, { "broker_nonce", Nonce },
            { "status", "COMPLETED" }, { "cleanup_state", "VERIFIED" }, { "child_exit_code", 0 },
            { "validated_result", new JObject { { "ok", true } } }, { "stdout_bytes", 0 }, { "stderr_bytes", 0 },
            { "stdout_sha256", new string('0', 64) }, { "stderr_sha256", new string('0', 64) },
            { "stdout_tail_base64", "" }, { "stderr_tail_base64", "" },
            { "resource_observations", new JObject {
                { "duration_ms", 1 }, { "configured_cpu_rate_units", 1000 }, { "configured_job_commit_limit_bytes", 268435456 },
                { "peak_job_commit_bytes", 1024 }, { "configured_process_limit", 1 }, { "peak_active_process_count", 1 }
            } },
            { "volume_observations", new JObject {
                { "run_volume_guid", "33333333-3333-4333-8333-333333333333" }, { "capacity_bytes", 1073741824 },
                { "disk_full", false }, { "candidate_volume_guid", JValue.CreateNull() }
            } },
            { "job_observations", new JObject {
                { "job_empty", true }, { "active_member_count", 0 }, { "configured_limits_digest", new string('0', 64) }
            } },
            { "win32_hresult_codes", new JArray() }
        };
    }

    private static byte[] RawFrame(string json)
    {
        byte[] body = Encoding.UTF8.GetBytes(json);
        byte[] header = BitConverter.GetBytes((uint)body.Length);
        return header.Concat(body).ToArray();
    }

    private sealed class FakeJob : IJobControl
    {
        public bool Empty = true;
        public int Terminations;
        public Action OnTerminate;
        public void TerminateJob(uint code) { Terminations++; if (OnTerminate != null) OnTerminate(); }
        public bool WaitUntilEmpty(TimeSpan timeout) { return Empty; }
    }

    private sealed class CapturingInputStream : MemoryStream
    {
        public byte[] Snapshot() { return ToArray(); }
    }

    private sealed class HeaderOnlyStream : Stream
    {
        private readonly byte[] header;
        private int position;
        public int BytesRead { get; private set; }
        public bool BodyReadAttempted { get; private set; }
        public HeaderOnlyStream(uint declaredLength)
        {
            header = BitConverter.GetBytes(declaredLength);
            if (!BitConverter.IsLittleEndian) Array.Reverse(header);
        }
        public override bool CanRead { get { return true; } }
        public override bool CanSeek { get { return false; } }
        public override bool CanWrite { get { return false; } }
        public override long Length { get { throw new NotSupportedException(); } }
        public override long Position { get { throw new NotSupportedException(); } set { throw new NotSupportedException(); } }
        public override int Read(byte[] buffer, int offset, int count)
        {
            if (position >= header.Length) { BodyReadAttempted = true; throw new Exception("Body read attempted after invalid declared length."); }
            int take = Math.Min(count, header.Length - position);
            Buffer.BlockCopy(header, position, buffer, offset, take); position += take; BytesRead += take; return take;
        }
        public override void Flush() { }
        public override long Seek(long offset, SeekOrigin origin) { throw new NotSupportedException(); }
        public override void SetLength(long value) { throw new NotSupportedException(); }
        public override void Write(byte[] buffer, int offset, int count) { throw new NotSupportedException(); }
    }

    private sealed class Barrier
    {
        private int readers;
        private readonly TaskCompletionSource<bool> ready = new TaskCompletionSource<bool>();
        public Task Ready { get { return ready.Task; } }
        public void Signal() { if (Interlocked.Increment(ref readers) == 2) ready.TrySetResult(true); }
    }

    private sealed class BarrierStream : Stream
    {
        private readonly Barrier barrier;
        private bool sent;
        private readonly byte value;
        public BarrierStream(Barrier barrier, byte value) { this.barrier = barrier; this.value = value; }
        public override bool CanRead { get { return true; } }
        public override bool CanSeek { get { return false; } }
        public override bool CanWrite { get { return false; } }
        public override long Length { get { throw new NotSupportedException(); } }
        public override long Position { get { throw new NotSupportedException(); } set { throw new NotSupportedException(); } }
        public override int Read(byte[] buffer, int offset, int count) { throw new NotSupportedException(); }
        public override async Task<int> ReadAsync(byte[] buffer, int offset, int count, CancellationToken cancellationToken)
        {
            barrier.Signal(); await barrier.Ready;
            if (sent) return 0;
            sent = true; buffer[offset] = value; return 1;
        }
        public override void Flush() { }
        public override long Seek(long offset, SeekOrigin origin) { throw new NotSupportedException(); }
        public override void SetLength(long value) { throw new NotSupportedException(); }
        public override void Write(byte[] buffer, int offset, int count) { throw new NotSupportedException(); }
    }

    private static LauncherVerification Verified()
    { return new LauncherVerification(true, true, true, true, true, true, true, true, true); }

    private static async Task<SupervisionResult> RunFake(WorkloadKind workload, Stream stdout, Stream stderr, Task<int> exit, FakeJob job, CancellationToken cancellation)
    {
        CapturingInputStream input = new CapturingInputStream();
        ChildPipes pipes = new ChildPipes(input, stdout, stderr);
        PreparedChildInput envelope = BoundedSupervisor.PrepareChildInput(new JObject { { "args", new JObject { { "x", 1 } } } }, workload);
        ResumePermit permit = ResumeGate.ResumeOnlyAfterVerification(Verified(), envelope, delegate { return 1; });
        SupervisionResult result = await BoundedSupervisor.RunAsync(permit, pipes, exit, job, WorkloadPolicy.For(workload), envelope, cancellation);
        if (input.Snapshot().Length == 0) throw new Exception("bounded child stdin was not written.");
        return result;
    }

    public static int Main()
    {
        Check("valid launch framing round-trip", delegate {
            MemoryStream stream = new MemoryStream(); FrameCodec.Write(stream, Launch()); stream.Position = 0;
            JObject parsed = FrameCodec.Read(stream, FrameSlot.Launch); if ((string)parsed["type"] != "launch") throw new Exception("wrong type");
        });
        Check("truncated frame header rejected", delegate { Throws<ProtocolException>(delegate { FrameCodec.Read(new MemoryStream(new byte[] { 1, 2, 3 }), FrameSlot.Launch); }); });
        Check("truncated frame body rejected", delegate { Throws<ProtocolException>(delegate { FrameCodec.Read(new MemoryStream(new byte[] { 4, 0, 0, 0, 1 }), FrameSlot.Launch); }); });
        Check("oversized declared launch length rejected before body read/allocation", delegate {
            HeaderOnlyStream source = new HeaderOnlyStream((uint)(ProtocolLimits.LaunchFrame + 1));
            Throws<ProtocolException>(delegate { FrameCodec.Read(source, FrameSlot.Launch); });
            if (source.BytesRead != ProtocolLimits.LengthPrefixBytes || source.BodyReadAttempted) throw new Exception("Frame body was accessed before the declared slot limit was enforced.");
        });
        Check("maximum unsigned declared length rejected before body read/allocation", delegate {
            HeaderOnlyStream source = new HeaderOnlyStream(UInt32.MaxValue);
            Throws<ProtocolException>(delegate { FrameCodec.Read(source, FrameSlot.ResolvedManifest); });
            if (source.BytesRead != ProtocolLimits.LengthPrefixBytes || source.BodyReadAttempted) throw new Exception("Oversized body was read or allocated.");
        });
        Check("oversized terminal declared length rejected before body read/allocation", delegate {
            HeaderOnlyStream source = new HeaderOnlyStream((uint)(ProtocolLimits.ResultFrame + 1));
            Throws<ProtocolException>(delegate { FrameCodec.Read(source, FrameSlot.Terminal); });
            if (source.BytesRead != ProtocolLimits.LengthPrefixBytes || source.BodyReadAttempted) throw new Exception("Terminal body was accessed before the result-sized slot limit was enforced.");
        });
        Check("malformed JSON rejected", delegate { Throws<ProtocolException>(delegate { FrameCodec.Read(new MemoryStream(RawFrame("{\"protocol_version\":")), FrameSlot.Launch); }); });
        Check("duplicate JSON keys rejected", delegate { Throws<ProtocolException>(delegate { FrameCodec.Read(new MemoryStream(RawFrame("{\"protocol_version\":1,\"protocol_version\":1,\"type\":\"launch\"}")), FrameSlot.Launch); }); });
        Check("invalid UTF-8 rejected", delegate {
            byte[] bytes = new byte[] { 3, 0, 0, 0, 0x7B, 0xFF, 0x7D }; Throws<ProtocolException>(delegate { FrameCodec.Read(new MemoryStream(bytes), FrameSlot.Launch); });
        });
        Check("unexpected type rejected by slot", delegate { Throws<ProtocolException>(delegate { FrameCodec.Read(new MemoryStream(RawFrame("{\"type\":\"result\"}")), FrameSlot.Launch); }); });
        Check("unknown message type rejected before schema processing", delegate { Throws<ProtocolException>(delegate { StrictJson.Parse(Encoding.UTF8.GetBytes("{\"type\":\"unknown\"}"), FrameSlot.Launch); }); });
        Check("error message-specific frame cap enforced", delegate {
            string json = "{\"protocol_version\":1,\"type\":\"error\",\"request_id\":\"11111111-1111-4111-8111-111111111111\",\"client_nonce\":\"" + Nonce + "\",\"broker_nonce\":null,\"reason\":\"HANDLE_INVALID\",\"phase\":\"LAUNCH\",\"cleanup_state\":\"NOT_STARTED\",\"win32_hresult_codes\":[],\"padding\":\"" + new string('x', ProtocolLimits.ErrorFrame) + "\"}";
            Throws<ProtocolException>(delegate { StrictJson.Parse(Encoding.UTF8.GetBytes(json), FrameSlot.Terminal); });
        });
        Check("unknown fields rejected", delegate { JObject m = Launch(); m["unexpected"] = true; Throws<ProtocolException>(delegate { MessageSchema.Validate(m); }); });
        Check("invalid protocol version rejected", delegate { JObject m = Launch(); m["protocol_version"] = 2; Throws<ProtocolException>(delegate { MessageSchema.Validate(m); }); });
        Check("invalid UUIDv4 rejected", delegate { JObject m = Launch(); m["request_id"] = "11111111-1111-1111-8111-111111111111"; Throws<ProtocolException>(delegate { MessageSchema.Validate(m); }); });
        Check("invalid nonce rejected", delegate { JObject m = Launch(); m["client_nonce"] = "short"; Throws<ProtocolException>(delegate { MessageSchema.Validate(m); }); });
        Check("JSON depth over 32 rejected", delegate {
            string json = "{\"protocol_version\":1,\"type\":\"launch\",\"request_id\":\"11111111-1111-4111-8111-111111111111\",\"run_handle\":\"" + Nonce + "\",\"client_nonce\":\"" + Nonce + "\",\"nested\":" + new string('[', 33) + "0" + new string(']', 33) + "}";
            Throws<ProtocolException>(delegate { StrictJson.Parse(Encoding.UTF8.GetBytes(json), FrameSlot.Launch); });
        });
        Check("64 KiB string boundary enforced", delegate {
            JObject tree = new JObject { { "text", new string('a', ProtocolLimits.StringBytes + 1) } };
            Throws<ProtocolException>(delegate { StrictJson.Encode(tree, ProtocolLimits.ManifestFrame); });
        });
        Check("generic array limit enforced", delegate {
            JArray values = new JArray(); for (int i = 0; i <= ProtocolLimits.ArrayItems; i++) values.Add(i);
            JObject tree = new JObject { { "values", values } };
            Throws<ProtocolException>(delegate { StrictJson.Encode(tree, ProtocolLimits.ManifestFrame); });
        });
        Check("manifest path byte limit enforced", delegate {
            JObject manifest = new JObject { { "relative_path", new string('a', ProtocolLimits.RelativePathBytes + 1) } };
            JObject message = Manifest(manifest); Throws<ProtocolException>(delegate { MessageSchema.Validate(message); });
        });
        Check("manifest digest verified", delegate { MessageSchema.Validate(Manifest(new JObject { { "kind", "tool" } })); });
        Check("manifest digest mismatch rejected", delegate { JObject m = Manifest(new JObject()); m["manifest_sha256"] = new string('0', 64); Throws<ProtocolException>(delegate { MessageSchema.Validate(m); }); });
        Check("valid pre-ack error schema", delegate { MessageSchema.Validate(Error("HANDLE_INVALID", "LAUNCH", "NOT_STARTED", JValue.CreateNull())); });
        Check("CLEANUP_PENDING cannot be success-shaped", delegate {
            JObject m = Result(); m["status"] = "CLEANUP_PENDING"; m["cleanup_state"] = "PENDING"; Throws<ProtocolException>(delegate { MessageSchema.Validate(m); });
        });
        Check("CLEANUP_PENDING error requires cleanup phase and pending state", delegate { Throws<ProtocolException>(delegate { MessageSchema.Validate(Error("CLEANUP_PENDING", "EXECUTE", "VERIFIED", JValue.CreateNull())); }); });
        Check("valid result schema requires verified empty Job", delegate { MessageSchema.Validate(Result()); });
        Check("result with non-empty Job rejected", delegate { JObject m = Result(); m["job_observations"]["job_empty"] = false; Throws<ProtocolException>(delegate { MessageSchema.Validate(m); }); });
        Check("result frame round-trip", delegate { MemoryStream stream = new MemoryStream(); FrameCodec.Write(stream, Result()); stream.Position = 0; FrameCodec.Read(stream, FrameSlot.Terminal); });
        Check("error typed limit rejected", delegate {
            string json = "{\"protocol_version\":1,\"type\":\"error\",\"request_id\":\"11111111-1111-4111-8111-111111111111\",\"client_nonce\":\"" + Nonce + "\",\"broker_nonce\":null,\"reason\":\"HANDLE_INVALID\",\"phase\":\"LAUNCH\",\"cleanup_state\":\"NOT_STARTED\",\"win32_hresult_codes\":[],\"padding\":\"" + new string('x', ProtocolLimits.ErrorFrame) + "\"}";
            Throws<ProtocolException>(delegate { StrictJson.Parse(Encoding.UTF8.GetBytes(json), FrameSlot.Terminal); });
        });
        Check("terminal frame requires EOF", delegate { Throws<ProtocolException>(delegate { FrameCodec.RequireEof(new MemoryStream(new byte[] { 1 })); }); });
        Check("resume gate does not call ResumeThread on verification failure", delegate {
            int calls = 0; LauncherVerification bad = new LauncherVerification(true, true, true, false, true, true, true, true, true);
            PreparedChildInput prepared = BoundedSupervisor.PrepareChildInput(new JObject { { "args", new JObject() } }, WorkloadKind.ToolExecution);
            Throws<ProtocolException>(delegate { ResumeGate.ResumeOnlyAfterVerification(bad, prepared, delegate { calls++; return 1; }); });
            if (calls != 0) throw new Exception("ResumeThread callback ran before all checks passed.");
        });
        Check("resume gate returns permit only after every check", delegate {
            int calls = 0; PreparedChildInput prepared = BoundedSupervisor.PrepareChildInput(new JObject { { "args", new JObject() } }, WorkloadKind.ToolExecution);
            ResumePermit permit = ResumeGate.ResumeOnlyAfterVerification(Verified(), prepared, delegate { calls++; return 1; });
            if (calls != 1 || permit == null) throw new Exception("resume permit was not issued correctly.");
        });
        Check("resume gate refuses to resume without prevalidated child input", delegate {
            int calls = 0; Throws<ProtocolException>(delegate { ResumeGate.ResumeOnlyAfterVerification(Verified(), null, delegate { calls++; return 1; }); });
            if (calls != 0) throw new Exception("resume callback ran without prevalidated input.");
        });
        Check("child input aggregate byte limit uses workload policy", delegate {
            JArray args = new JArray();
            for (int i = 0; i < 5; i++) args.Add(new string('x', 60 * 1024));
            JObject envelope = new JObject { { "args", args } };
            Throws<ProtocolException>(delegate { BoundedSupervisor.PrepareChildInput(envelope, WorkloadKind.ToolExecution); });
            PreparedChildInput projectEnvelope = BoundedSupervisor.PrepareChildInput(envelope, WorkloadKind.ProjectTesting);
            if (projectEnvelope == null) throw new Exception("valid project input envelope rejected.");
        });
        Check("workload stream and deadline policies match contract", delegate {
            WorkloadPolicy tool = WorkloadPolicy.For(WorkloadKind.ToolExecution);
            WorkloadPolicy project = WorkloadPolicy.For(WorkloadKind.ProjectTesting);
            WorkloadPolicy workspace = WorkloadPolicy.For(WorkloadKind.WorkspaceExecution);
            WorkloadPolicy install = WorkloadPolicy.For(WorkloadKind.CandidateInstall);
            if (tool.MaxStdinBytes != 262144 || tool.MaxStdoutBytes != 262144 || tool.MaxStderrBytes != 65536 || tool.Deadline.TotalSeconds != 15) throw new Exception("tool policy mismatch");
            if (project.MaxStdinBytes != 1048576 || project.Deadline.TotalSeconds != 60) throw new Exception("project policy mismatch");
            if (workspace.MaxStdoutBytes != 65536 || workspace.Deadline.TotalSeconds != 30) throw new Exception("workspace policy mismatch");
            if (install.MaxStdoutBytes != 131072 || install.MaxStderrBytes != 131072 || install.Deadline.TotalSeconds != 300) throw new Exception("install policy mismatch");
        });
        CheckAsync("stdout and stderr are drained concurrently", async delegate {
            Barrier barrier = new Barrier(); FakeJob job = new FakeJob(); Task<int> exit = Task.FromResult(0);
            SupervisionResult result = await RunFake(WorkloadKind.WorkspaceExecution, new BarrierStream(barrier, 1), new BarrierStream(barrier, 2), exit, job, CancellationToken.None);
            if (result.Status != RunStatus.COMPLETED || result.StdoutBytes != 1 || result.StderrBytes != 1) throw new Exception("concurrent drain failed");
        });
        CheckAsync("stdout overflow terminates Job and returns only after empty", async delegate {
            FakeJob job = new FakeJob(); TaskCompletionSource<int> exit = new TaskCompletionSource<int>(); job.OnTerminate = delegate { exit.TrySetResult(124); };
            byte[] flood = new byte[WorkloadPolicy.For(WorkloadKind.ToolExecution).MaxStdoutBytes + 1];
            SupervisionResult result = await RunFake(WorkloadKind.ToolExecution, new MemoryStream(flood), new MemoryStream(), exit.Task, job, CancellationToken.None);
            if (result.Status != RunStatus.OUTPUT_LIMIT_EXCEEDED || !result.CleanupVerified || !result.MayEmitTerminalResult || job.Terminations != 1) throw new Exception("overflow handling failed");
        });
        CheckAsync("stderr overflow terminates Job", async delegate {
            FakeJob job = new FakeJob(); TaskCompletionSource<int> exit = new TaskCompletionSource<int>(); job.OnTerminate = delegate { exit.TrySetResult(124); };
            byte[] flood = new byte[WorkloadPolicy.For(WorkloadKind.ToolExecution).MaxStderrBytes + 1];
            SupervisionResult result = await RunFake(WorkloadKind.ToolExecution, new MemoryStream(), new MemoryStream(flood), exit.Task, job, CancellationToken.None);
            if (result.Status != RunStatus.OUTPUT_LIMIT_EXCEEDED || !result.CleanupVerified || job.Terminations != 1) throw new Exception("stderr overflow handling failed");
        });
        CheckAsync("timeout terminates Job and waits for cleanup", async delegate {
            FakeJob job = new FakeJob(); TaskCompletionSource<int> exit = new TaskCompletionSource<int>(); job.OnTerminate = delegate { exit.TrySetResult(124); };
            SupervisionResult result = await RunFake(WorkloadKind.ToolExecution, new MemoryStream(), new MemoryStream(), exit.Task, job, CancellationToken.None);
            if (result.Status != RunStatus.TIMED_OUT || !result.CleanupVerified || job.Terminations != 1) throw new Exception("timeout handling failed");
        });
        CheckAsync("cancellation terminates Job and waits for cleanup", async delegate {
            FakeJob job = new FakeJob(); TaskCompletionSource<int> exit = new TaskCompletionSource<int>(); job.OnTerminate = delegate { exit.TrySetResult(124); };
            using (CancellationTokenSource cts = new CancellationTokenSource()) { cts.CancelAfter(100);
                SupervisionResult result = await RunFake(WorkloadKind.ToolExecution, new MemoryStream(), new MemoryStream(), exit.Task, job, cts.Token);
                if (result.Status != RunStatus.CANCELLED || !result.CleanupVerified || job.Terminations != 1) throw new Exception("cancellation handling failed"); }
        });
        CheckAsync("cleanup failure becomes CLEANUP_PENDING and cannot emit result", async delegate {
            FakeJob job = new FakeJob(); job.Empty = false; TaskCompletionSource<int> exit = new TaskCompletionSource<int>(); job.OnTerminate = delegate { exit.TrySetResult(124); };
            byte[] flood = new byte[WorkloadPolicy.For(WorkloadKind.ToolExecution).MaxStdoutBytes + 1];
            SupervisionResult result = await RunFake(WorkloadKind.ToolExecution, new MemoryStream(flood), new MemoryStream(), exit.Task, job, CancellationToken.None);
            if (result.Status != RunStatus.CLEANUP_PENDING || result.CleanupVerified || result.MayEmitTerminalResult) throw new Exception("cleanup pending behavior failed");
        });
        Check("launch exchange rejects transaction mismatch", delegate {
            LaunchExchange exchange = new LaunchExchange(); exchange.Begin(Launch()); JObject ack = Ack(); ack["request_id"] = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
            Throws<ProtocolException>(delegate { exchange.AcceptAcknowledgement(ack); });
        });
        Check("launch exchange rejects manifest nonce mismatch", delegate {
            LaunchExchange exchange = new LaunchExchange(); exchange.Begin(Launch()); exchange.AcceptAcknowledgement(Ack());
            JObject manifest = Manifest(new JObject()); manifest["broker_nonce"] = Convert.ToBase64String(Enumerable.Repeat((byte)1, 32).ToArray()).TrimEnd('=').Replace('+', '-').Replace('/', '_');
            Throws<ProtocolException>(delegate { exchange.BindManifest(manifest); });
        });
        Check("launch exchange accepts only ordered successful messages", delegate {
            LaunchExchange exchange = new LaunchExchange(); exchange.Begin(Launch()); exchange.AcceptAcknowledgement(Ack());
            exchange.BindManifest(Manifest(new JObject())); JObject result = Result(); exchange.AcceptTerminal(result);
            exchange.RequireTerminalEof(new MemoryStream());
        });
        Check("valid broker nonce null error is only accepted before ack", delegate {
            LaunchExchange exchange = new LaunchExchange(); exchange.Begin(Launch()); exchange.AcceptAcknowledgement(Error("HANDLE_INVALID", "LAUNCH", "NOT_STARTED", JValue.CreateNull()));
            Throws<ProtocolException>(delegate { exchange.BindManifest(Manifest(new JObject())); });
        });

        Console.WriteLine("STAGE_D_SUMMARY=passed:" + passed + " failed:" + failed + " skipped:" + skipped + " inconclusive:" + inconclusive);
        return failed == 0 ? 0 : 1;
    }
}
