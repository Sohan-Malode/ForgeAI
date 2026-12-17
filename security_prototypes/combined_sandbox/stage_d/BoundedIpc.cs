using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;

namespace ForgeAI.StageD
{
    public sealed class ProtocolException : Exception
    {
        public ProtocolException(string message) : base(message) { }
        public ProtocolException(string message, Exception inner) : base(message, inner) { }
    }

    public enum FrameSlot { Launch = 1, HelloAck = 2, ResolvedManifest = 3, Terminal = 4 }
    public enum WorkloadKind { ToolVerification, ToolExecution, ProjectTesting, ProjectExecution, WorkspaceExecution, CandidateInstall, CandidateVerification }
    public enum RunStatus { COMPLETED, FAILED_CLEAN, TIMED_OUT, CANCELLED, OUTPUT_LIMIT_EXCEEDED, STORAGE_LIMIT_EXCEEDED, PROTOCOL_ERROR, CLEANUP_PENDING }

    public sealed class WorkloadPolicy
    {
        public WorkloadKind Workload { get; private set; }
        public int MaxStdinBytes { get; private set; }
        public int MaxStdoutBytes { get; private set; }
        public int MaxStderrBytes { get; private set; }
        public TimeSpan Deadline { get; private set; }

        private WorkloadPolicy(WorkloadKind workload, int stdin, int stdout, int stderr, int seconds)
        { Workload = workload; MaxStdinBytes = stdin; MaxStdoutBytes = stdout; MaxStderrBytes = stderr; Deadline = TimeSpan.FromSeconds(seconds); }

        public static WorkloadPolicy For(WorkloadKind workload)
        {
            switch (workload)
            {
                case WorkloadKind.ToolVerification: return new WorkloadPolicy(workload, 256 * 1024, 256 * 1024, 64 * 1024, 120);
                case WorkloadKind.ToolExecution: return new WorkloadPolicy(workload, 256 * 1024, 256 * 1024, 64 * 1024, 15);
                case WorkloadKind.ProjectTesting: return new WorkloadPolicy(workload, 1024 * 1024, 256 * 1024, 64 * 1024, 60);
                case WorkloadKind.ProjectExecution: return new WorkloadPolicy(workload, 1024 * 1024, 256 * 1024, 64 * 1024, 60);
                case WorkloadKind.WorkspaceExecution: return new WorkloadPolicy(workload, 256 * 1024, 64 * 1024, 64 * 1024, 30);
                case WorkloadKind.CandidateInstall: return new WorkloadPolicy(workload, 1024 * 1024, 128 * 1024, 128 * 1024, 300);
                case WorkloadKind.CandidateVerification: return new WorkloadPolicy(workload, 256 * 1024, 256 * 1024, 64 * 1024, 60);
                default: throw new ArgumentOutOfRangeException("workload");
            }
        }
    }

    public static class ProtocolLimits
    {
        public const int LaunchFrame = 4 * 1024;
        public const int HelloAckFrame = 4 * 1024;
        public const int ManifestFrame = 16 * 1024 * 1024;
        public const int ResultFrame = 768 * 1024;
        public const int ErrorFrame = 16 * 1024;
        public const int LengthPrefixBytes = 4;
        public const int AbsoluteFrameLimit = ManifestFrame;
        public const int JsonDepth = 32;
        public const int StringBytes = 64 * 1024;
        public const int RelativePathBytes = 512;
        public const int ArrayItems = 256;
        public const int ApprovalRefs = 32;
        public const int DependencyArtifacts = 100;
        public const int ManifestEntries = 10000;
        public const int ValidatedResultBytes = 256 * 1024;
        public const int StdoutTailBytes = 64 * 1024;
        public const int StderrTailBytes = 16 * 1024;
        public const int CleanupGraceMilliseconds = 10000;
        public const int PipeChunkBytes = 8192;
        public static readonly TimeSpan HandshakeDeadline = TimeSpan.FromSeconds(5);

        public static int MaximumForSlot(FrameSlot slot)
        {
            switch (slot)
            {
                case FrameSlot.Launch: return LaunchFrame;
                case FrameSlot.HelloAck: return Math.Max(HelloAckFrame, ErrorFrame);
                case FrameSlot.ResolvedManifest: return ManifestFrame;
                case FrameSlot.Terminal: return ResultFrame;
                default: throw new ArgumentOutOfRangeException("slot");
            }
        }

        public static int MaximumForType(string type)
        {
            switch (type)
            {
                case "launch": return LaunchFrame;
                case "hello_ack": return HelloAckFrame;
                case "resolved_manifest": return ManifestFrame;
                case "result": return ResultFrame;
                case "error": return ErrorFrame;
                default: throw new ProtocolException("Unknown protocol message type.");
            }
        }
    }

    public static class StrictJson
    {
        private static readonly UTF8Encoding Utf8 = new UTF8Encoding(false, true);

        public static byte[] Encode(JObject value, int maximumBytes)
        {
            if (value == null) throw new ArgumentNullException("value");
            ValidateTreeBounds(value, null, 0);
            string json = value.ToString(Formatting.None);
            byte[] bytes = Utf8.GetBytes(json);
            if (bytes.Length > maximumBytes) throw new ProtocolException("Encoded JSON exceeds the frame limit.");
            return bytes;
        }

        public static JObject Parse(byte[] body, FrameSlot slot)
        {
            if (body == null) throw new ArgumentNullException("body");
            if (body.Length == 0 || body.Length > ProtocolLimits.MaximumForSlot(slot)) throw new ProtocolException("Frame length is outside the slot limit.");
            if (body.Length >= 3 && body[0] == 0xEF && body[1] == 0xBB && body[2] == 0xBF) throw new ProtocolException("UTF-8 BOM is forbidden.");
            string json;
            try { json = Utf8.GetString(body); }
            catch (DecoderFallbackException e) { throw new ProtocolException("Frame is not strict UTF-8.", e); }

            // Probe with Json.NET before materializing a JObject so the exact type cap is checked first.
            string type = ProbeType(json);
            int typeLimit = ProtocolLimits.MaximumForType(type);
            if (body.Length > typeLimit) throw new ProtocolException("Frame exceeds the limit for its message type.");
            if (!AllowedInSlot(type, slot)) throw new ProtocolException("Message type is invalid for this transaction slot.");

            try
            {
                using (StringReader text = new StringReader(json))
                using (JsonTextReader reader = new JsonTextReader(text))
                {
                    reader.DateParseHandling = DateParseHandling.None;
                    reader.FloatParseHandling = FloatParseHandling.Decimal;
                    reader.MaxDepth = ProtocolLimits.JsonDepth;
                    reader.SupportMultipleContent = false;
                    JsonLoadSettings settings = new JsonLoadSettings();
                    settings.DuplicatePropertyNameHandling = DuplicatePropertyNameHandling.Error;
                    settings.CommentHandling = CommentHandling.Load;
                    JToken root = JToken.ReadFrom(reader, settings);
                    if (root.Type != JTokenType.Object) throw new ProtocolException("JSON frame root must be an object.");
                    if (reader.Read()) throw new ProtocolException("Trailing JSON content is forbidden.");
                    RejectNonJsonExtensions(root);
                    ValidateTreeBounds(root, null, 0);
                    return (JObject)root;
                }
            }
            catch (ProtocolException) { throw; }
            catch (Exception e) { throw new ProtocolException("Malformed or out-of-range JSON frame.", e); }
        }

        private static bool AllowedInSlot(string type, FrameSlot slot)
        {
            if (slot == FrameSlot.Launch) return type == "launch";
            if (slot == FrameSlot.HelloAck) return type == "hello_ack" || type == "error";
            if (slot == FrameSlot.ResolvedManifest) return type == "resolved_manifest";
            if (slot == FrameSlot.Terminal) return type == "result" || type == "error";
            return false;
        }

        private static string ProbeType(string json)
        {
            try
            {
                using (StringReader text = new StringReader(json))
                using (JsonTextReader reader = new JsonTextReader(text))
                {
                    reader.DateParseHandling = DateParseHandling.None;
                    reader.MaxDepth = ProtocolLimits.JsonDepth;
                    if (!reader.Read() || reader.TokenType != JsonToken.StartObject) throw new ProtocolException("JSON frame root must be an object.");
                    while (reader.Read())
                    {
                        if (reader.TokenType == JsonToken.EndObject) break;
                        if (reader.TokenType != JsonToken.PropertyName) throw new ProtocolException("Invalid JSON object member.");
                        string name = Convert.ToString(reader.Value, System.Globalization.CultureInfo.InvariantCulture);
                        if (!reader.Read()) throw new ProtocolException("Truncated JSON property value.");
                        if (String.Equals(name, "type", StringComparison.Ordinal))
                        {
                            if (reader.TokenType != JsonToken.String) throw new ProtocolException("Message type must be a string.");
                            return Convert.ToString(reader.Value, System.Globalization.CultureInfo.InvariantCulture);
                        }
                        if (reader.TokenType == JsonToken.StartObject || reader.TokenType == JsonToken.StartArray)
                        {
                            int nested = 1;
                            while (nested > 0 && reader.Read())
                            {
                                if (reader.TokenType == JsonToken.StartObject || reader.TokenType == JsonToken.StartArray) nested++;
                                else if (reader.TokenType == JsonToken.EndObject || reader.TokenType == JsonToken.EndArray) nested--;
                            }
                            if (nested != 0) throw new ProtocolException("Truncated nested JSON value.");
                        }
                    }
                    throw new ProtocolException("Message type is missing.");
                }
            }
            catch (ProtocolException) { throw; }
            catch (Exception e) { throw new ProtocolException("Unable to identify message type in JSON frame.", e); }
        }

        private static void RejectNonJsonExtensions(JToken token)
        {
            if (token.Type == JTokenType.Comment || token.Type == JTokenType.Undefined || token.Type == JTokenType.Raw || token.Type == JTokenType.Constructor)
                throw new ProtocolException("Non-JSON token rejected.");
            foreach (JToken child in token.Children()) RejectNonJsonExtensions(child);
        }

        public static void ValidateTreeBounds(JToken token, string memberName, int depth)
        {
            if (depth > ProtocolLimits.JsonDepth) throw new ProtocolException("JSON depth exceeds the contract limit.");
            if (token == null) return;
            if (token is JObject)
            {
                foreach (JProperty property in ((JObject)token).Properties())
                {
                    if (Utf8.GetByteCount(property.Name) > ProtocolLimits.StringBytes) throw new ProtocolException("JSON property name exceeds the string limit.");
                    ValidateTreeBounds(property.Value, property.Name, depth + 1);
                }
            }
            else if (token is JArray)
            {
                int maximum = memberName == "approval_refs" ? ProtocolLimits.ApprovalRefs :
                    memberName == "dependency_artifacts" ? ProtocolLimits.DependencyArtifacts :
                    memberName == "content_entries" ? ProtocolLimits.ManifestEntries : ProtocolLimits.ArrayItems;
                if (((JArray)token).Count > maximum) throw new ProtocolException("JSON array exceeds its contract limit.");
                foreach (JToken child in token.Children()) ValidateTreeBounds(child, memberName == "approval_refs" || memberName == "dependency_artifacts" ? memberName : null, depth + 1);
            }
            else if (token is JValue)
            {
                JValue value = (JValue)token;
                if (value.Type == JTokenType.String)
                {
                    string text = (string)value.Value;
                    int length = Utf8.GetByteCount(text);
                    if (length > ProtocolLimits.StringBytes) throw new ProtocolException("JSON string exceeds the contract limit.");
                    if (IsPathMember(memberName) && length > ProtocolLimits.RelativePathBytes) throw new ProtocolException("Relative path exceeds 512 UTF-8 bytes.");
                }
                if (value.Type == JTokenType.Float && value.Value is double && (Double.IsNaN((double)value.Value) || Double.IsInfinity((double)value.Value)))
                    throw new ProtocolException("Non-finite number rejected.");
                if (value.Type == JTokenType.Integer)
                {
                    try { Convert.ToInt64(value.Value, System.Globalization.CultureInfo.InvariantCulture); }
                    catch (Exception e) { throw new ProtocolException("Integer is outside the supported 64-bit protocol range.", e); }
                }
            }
        }

        public static JObject ValidateChildEnvelope(byte[] body, int maximumBytes)
        {
            if (body == null || body.Length == 0 || body.Length > maximumBytes) throw new ProtocolException("Child stdin envelope is empty or exceeds its workload limit.");
            if (body.Length >= 3 && body[0] == 0xEF && body[1] == 0xBB && body[2] == 0xBF) throw new ProtocolException("Child stdin UTF-8 BOM is forbidden.");
            string json;
            try { json = Utf8.GetString(body); } catch (DecoderFallbackException e) { throw new ProtocolException("Child stdin is not strict UTF-8.", e); }
            try
            {
                using (StringReader text = new StringReader(json))
                using (JsonTextReader reader = new JsonTextReader(text))
                {
                    reader.DateParseHandling = DateParseHandling.None; reader.FloatParseHandling = FloatParseHandling.Decimal;
                    reader.MaxDepth = ProtocolLimits.JsonDepth; reader.SupportMultipleContent = false;
                    JsonLoadSettings settings = new JsonLoadSettings(); settings.DuplicatePropertyNameHandling = DuplicatePropertyNameHandling.Error; settings.CommentHandling = CommentHandling.Load;
                    JToken root = JToken.ReadFrom(reader, settings);
                    if (root.Type != JTokenType.Object) throw new ProtocolException("Child stdin envelope root must be an object.");
                    if (reader.Read()) throw new ProtocolException("Trailing content in child stdin envelope.");
                    RejectNonJsonExtensions(root); ValidateTreeBounds(root, null, 0); return (JObject)root;
                }
            }
            catch (ProtocolException) { throw; }
            catch (Exception e) { throw new ProtocolException("Malformed child stdin JSON envelope.", e); }
        }

        private static bool IsPathMember(string name)
        {
            if (String.IsNullOrEmpty(name)) return false;
            return name.Equals("path", StringComparison.OrdinalIgnoreCase) || name.EndsWith("_path", StringComparison.OrdinalIgnoreCase) || name.Equals("relative_path", StringComparison.OrdinalIgnoreCase);
        }

        public static byte[] CanonicalManifestBytes(JToken manifest)
        {
            JToken canonical = SortObjectProperties(manifest);
            using (MemoryStream stream = new MemoryStream())
            using (StreamWriter text = new StreamWriter(stream, Utf8, 1024, true))
            using (JsonTextWriter writer = new JsonTextWriter(text))
            {
                writer.Formatting = Formatting.None;
                writer.DateFormatHandling = DateFormatHandling.IsoDateFormat;
                writer.FloatFormatHandling = FloatFormatHandling.String;
                canonical.WriteTo(writer);
                writer.Flush(); text.Flush();
                return stream.ToArray();
            }
        }

        private static JToken SortObjectProperties(JToken token)
        {
            JObject obj = token as JObject;
            if (obj != null)
            {
                JObject sorted = new JObject();
                foreach (JProperty p in obj.Properties().OrderBy(x => x.Name, StringComparer.Ordinal)) sorted.Add(p.Name, SortObjectProperties(p.Value));
                return sorted;
            }
            JArray array = token as JArray;
            if (array != null) return new JArray(array.Select(SortObjectProperties));
            return token.DeepClone();
        }
    }

    public static class FrameCodec
    {
        public static void Write(Stream destination, JObject message)
        {
            if (destination == null || message == null) throw new ArgumentNullException();
            MessageSchema.Validate(message);
            string type = (string)message["type"];
            byte[] body = StrictJson.Encode(message, ProtocolLimits.MaximumForType(type));
            byte[] header = BitConverter.GetBytes((uint)body.Length);
            if (!BitConverter.IsLittleEndian) Array.Reverse(header);
            destination.Write(header, 0, header.Length);
            destination.Write(body, 0, body.Length);
            destination.Flush();
        }

        public static JObject Read(Stream source, FrameSlot slot)
        {
            if (source == null) throw new ArgumentNullException("source");
            int maxForSlot = ProtocolLimits.MaximumForSlot(slot);
            if (maxForSlot <= 0 || maxForSlot > ProtocolLimits.AbsoluteFrameLimit) throw new ProtocolException("Configured frame slot cap is invalid.");
            byte[] header = ReadExactly(source, ProtocolLimits.LengthPrefixBytes, ProtocolLimits.LengthPrefixBytes, "Truncated frame length prefix.");
            if (!BitConverter.IsLittleEndian) Array.Reverse(header);
            uint length = BitConverter.ToUInt32(header, 0);
            if (length == 0 || length > maxForSlot) throw new ProtocolException("Frame length is invalid or exceeds the slot cap.");
            // Keep this check adjacent to allocation: no frame body buffer may be
            // allocated until its unsigned wire length has passed the slot cap.
            int bodyLength = checked((int)length);
            byte[] body = ReadExactly(source, bodyLength, maxForSlot, "Truncated frame body.");
            JObject message = StrictJson.Parse(body, slot);
            MessageSchema.Validate(message);
            return message;
        }

        public static async Task<JObject> ReadHandshakeAsync(Stream source, FrameSlot slot, CancellationToken cancellation)
        {
            if (slot != FrameSlot.Launch && slot != FrameSlot.HelloAck && slot != FrameSlot.ResolvedManifest)
                throw new ProtocolException("This bounded read API is only for the five-second launch, acknowledgement, and manifest handshake phases.");
            using (CancellationTokenSource phase = CancellationTokenSource.CreateLinkedTokenSource(cancellation))
            {
                Task<JObject> read = ReadAsync(source, slot, phase.Token);
                Task timeout = Task.Delay(ProtocolLimits.HandshakeDeadline, cancellation);
                Task winner = await Task.WhenAny(read, timeout);
                if (winner != read)
                {
                    phase.Cancel();
                    try { source.Dispose(); } catch { }
                    if (cancellation.IsCancellationRequested) throw new OperationCanceledException("IPC handshake cancelled.", cancellation);
                    throw new ProtocolException("IPC handshake deadline exceeded; channel closed.");
                }
                return await read;
            }
        }

        public static async Task WriteHandshakeAsync(Stream destination, JObject message, TimeSpan remainingPhaseTime, CancellationToken cancellation)
        {
            if (destination == null || message == null) throw new ArgumentNullException();
            string type = RequiredType(message);
            if (type != "hello_ack" && type != "resolved_manifest") throw new ProtocolException("This bounded write API is only for handshake messages.");
            if (remainingPhaseTime <= TimeSpan.Zero || remainingPhaseTime > ProtocolLimits.HandshakeDeadline) throw new ProtocolException("Invalid remaining handshake deadline.");
            MessageSchema.Validate(message);
            byte[] body = StrictJson.Encode(message, ProtocolLimits.MaximumForType(type));
            byte[] header = BitConverter.GetBytes((uint)body.Length);
            if (!BitConverter.IsLittleEndian) Array.Reverse(header);
            using (CancellationTokenSource phase = CancellationTokenSource.CreateLinkedTokenSource(cancellation))
            {
                phase.CancelAfter(remainingPhaseTime);
                try
                {
                    await destination.WriteAsync(header, 0, header.Length, phase.Token);
                    await destination.WriteAsync(body, 0, body.Length, phase.Token);
                    await destination.FlushAsync(phase.Token);
                }
                catch (OperationCanceledException)
                {
                    try { destination.Dispose(); } catch { }
                    throw new ProtocolException("IPC handshake write was cancelled or exceeded its phase deadline.");
                }
            }
        }

        private static async Task<JObject> ReadAsync(Stream source, FrameSlot slot, CancellationToken cancellation)
        {
            int slotLimit = ProtocolLimits.MaximumForSlot(slot);
            if (slotLimit <= 0 || slotLimit > ProtocolLimits.AbsoluteFrameLimit) throw new ProtocolException("Configured frame slot cap is invalid.");
            byte[] header = await ReadExactlyAsync(source, ProtocolLimits.LengthPrefixBytes, ProtocolLimits.LengthPrefixBytes, "Truncated frame length prefix.", cancellation);
            if (!BitConverter.IsLittleEndian) Array.Reverse(header);
            uint length = BitConverter.ToUInt32(header, 0);
            if (length == 0 || length > slotLimit) throw new ProtocolException("Frame length is invalid or exceeds the slot cap.");
            int bodyLength = checked((int)length);
            byte[] body = await ReadExactlyAsync(source, bodyLength, slotLimit, "Truncated frame body.", cancellation);
            JObject message = StrictJson.Parse(body, slot);
            MessageSchema.Validate(message);
            return message;
        }

        private static async Task<byte[]> ReadExactlyAsync(Stream source, int count, int maximumCount, string error, CancellationToken cancellation)
        {
            if (count <= 0 || count > maximumCount || maximumCount > ProtocolLimits.AbsoluteFrameLimit)
                throw new ProtocolException("Requested IPC read allocation exceeds its validated bound.");
            byte[] buffer = new byte[count];
            int offset = 0;
            while (offset < count)
            {
                int read = await source.ReadAsync(buffer, offset, count - offset, cancellation);
                if (read <= 0) throw new ProtocolException(error);
                offset += read;
            }
            return buffer;
        }

        private static string RequiredType(JObject message)
        { return message["type"] == null || message["type"].Type != JTokenType.String ? String.Empty : (string)message["type"]; }

        public static void RequireEof(Stream source)
        {
            if (source.ReadByte() != -1) throw new ProtocolException("Unexpected bytes after terminal frame.");
        }

        private static byte[] ReadExactly(Stream source, int count, int maximumCount, string message)
        {
            if (count <= 0 || count > maximumCount || maximumCount > ProtocolLimits.AbsoluteFrameLimit)
                throw new ProtocolException("Requested IPC read allocation exceeds its validated bound.");
            byte[] buffer = new byte[count];
            int offset = 0;
            while (offset < count)
            {
                int read = source.Read(buffer, offset, count - offset);
                if (read <= 0) throw new ProtocolException(message);
                offset += read;
            }
            return buffer;
        }
    }

    public static class MessageSchema
    {
        private static readonly HashSet<string> Reasons = new HashSet<string>(new[] { "HANDLE_INVALID", "HANDLE_EXPIRED", "REPLAY", "SCHEMA_INVALID", "PROTOCOL_ERROR", "POLICY_REJECTED", "STAGING_FAILED", "VOLUME_FAILED", "PROFILE_FAILED", "JOB_FAILED", "PROCESS_FAILED", "VERIFY_FAILED", "CANCELLED", "CLEANUP_PENDING", "INTERNAL_FAILURE" }, StringComparer.Ordinal);
        private static readonly HashSet<string> Phases = new HashSet<string>(new[] { "LAUNCH", "HELLO_ACK", "MANIFEST", "STAGING", "VOLUME", "PROFILE_ACL", "JOB", "CREATE_SUSPENDED", "ASSIGN", "VERIFY", "RESUME", "EXECUTE", "TERMINATE", "CLEANUP" }, StringComparer.Ordinal);
        private static readonly HashSet<string> Statuses = new HashSet<string>(new[] { "COMPLETED", "FAILED_CLEAN", "TIMED_OUT", "CANCELLED", "OUTPUT_LIMIT_EXCEEDED", "STORAGE_LIMIT_EXCEEDED", "PROTOCOL_ERROR" }, StringComparer.Ordinal);

        public static void Validate(JObject message)
        {
            if (message == null) throw new ProtocolException("Message is null.");
            StrictJson.ValidateTreeBounds(message, null, 0);
            string type = RequiredString(message, "type");
            switch (type)
            {
                case "launch": ValidateLaunch(message); break;
                case "hello_ack": ValidateHelloAck(message); break;
                case "resolved_manifest": ValidateManifest(message); break;
                case "result": ValidateResult(message); break;
                case "error": ValidateError(message); break;
                default: throw new ProtocolException("Unknown message type.");
            }
        }

        private static void ValidateLaunch(JObject m)
        {
            Exact(m, "protocol_version", "type", "request_id", "run_handle", "client_nonce");
            Common(m, "launch"); UuidV4(RequiredString(m, "request_id"), "request_id"); Random32(RequiredString(m, "run_handle"), "run_handle"); Random32(RequiredString(m, "client_nonce"), "client_nonce");
        }

        private static void ValidateHelloAck(JObject m)
        {
            Exact(m, "protocol_version", "type", "request_id", "client_nonce", "broker_nonce", "broker_service_instance_id", "service_pid", "service_sid", "service_version", "image_sha256");
            Common(m, "hello_ack"); UuidV4(RequiredString(m, "request_id"), "request_id"); Random32(RequiredString(m, "client_nonce"), "client_nonce"); Random32(RequiredString(m, "broker_nonce"), "broker_nonce");
            UuidV4(RequiredString(m, "broker_service_instance_id"), "broker_service_instance_id"); UInt32(m["service_pid"], "service_pid", false);
            NonEmptyString(m, "service_sid", 1024); NonEmptyString(m, "service_version", 128); HexSha256(RequiredString(m, "image_sha256"), "image_sha256");
        }

        private static void ValidateManifest(JObject m)
        {
            Exact(m, "protocol_version", "type", "request_id", "client_nonce", "broker_nonce", "run_handle", "manifest_sha256", "manifest");
            Common(m, "resolved_manifest"); UuidV4(RequiredString(m, "request_id"), "request_id"); Random32(RequiredString(m, "client_nonce"), "client_nonce"); Random32(RequiredString(m, "broker_nonce"), "broker_nonce"); Random32(RequiredString(m, "run_handle"), "run_handle");
            JObject manifest = m["manifest"] as JObject;
            if (manifest == null) throw new ProtocolException("manifest must be a JSON object.");
            HexSha256(RequiredString(m, "manifest_sha256"), "manifest_sha256");
            byte[] canonical = StrictJson.CanonicalManifestBytes(manifest);
            if (canonical.Length > ProtocolLimits.ManifestFrame) throw new ProtocolException("Canonical manifest exceeds the manifest frame limit.");
            using (SHA256 sha = SHA256.Create())
            {
                string digest = BitConverter.ToString(sha.ComputeHash(canonical)).Replace("-", "").ToLowerInvariant();
                if (!String.Equals(digest, (string)m["manifest_sha256"], StringComparison.Ordinal)) throw new ProtocolException("Canonical manifest digest mismatch.");
            }
        }

        private static void ValidateError(JObject m)
        {
            Exact(m, "protocol_version", "type", "request_id", "client_nonce", "broker_nonce", "reason", "phase", "cleanup_state", "win32_hresult_codes");
            Common(m, "error"); UuidV4(RequiredString(m, "request_id"), "request_id"); Random32(RequiredString(m, "client_nonce"), "client_nonce");
            if (m["broker_nonce"].Type != JTokenType.Null) Random32(RequiredString(m, "broker_nonce"), "broker_nonce");
            string reason = RequiredString(m, "reason"), phase = RequiredString(m, "phase"), cleanup = RequiredString(m, "cleanup_state");
            if (!Reasons.Contains(reason) || !Phases.Contains(phase) || (cleanup != "NOT_STARTED" && cleanup != "VERIFIED" && cleanup != "PENDING")) throw new ProtocolException("Invalid error enum value.");
            if (reason == "CLEANUP_PENDING" && (phase != "CLEANUP" || cleanup != "PENDING")) throw new ProtocolException("CLEANUP_PENDING error requires CLEANUP/PENDING.");
            ValidateCodes(m["win32_hresult_codes"]);
        }

        private static void ValidateResult(JObject m)
        {
            Exact(m, "protocol_version", "type", "request_id", "client_nonce", "broker_nonce", "status", "cleanup_state", "child_exit_code", "validated_result", "stdout_bytes", "stderr_bytes", "stdout_sha256", "stderr_sha256", "stdout_tail_base64", "stderr_tail_base64", "resource_observations", "volume_observations", "job_observations", "win32_hresult_codes");
            Common(m, "result"); UuidV4(RequiredString(m, "request_id"), "request_id"); Random32(RequiredString(m, "client_nonce"), "client_nonce"); Random32(RequiredString(m, "broker_nonce"), "broker_nonce");
            string status = RequiredString(m, "status");
            if (!Statuses.Contains(status) || RequiredString(m, "cleanup_state") != "VERIFIED") throw new ProtocolException("Invalid result status or cleanup state.");
            if (m["child_exit_code"].Type != JTokenType.Null) Int32(m["child_exit_code"], "child_exit_code");
            if (m["validated_result"].Type != JTokenType.Null && Encoding.UTF8.GetByteCount(m["validated_result"].ToString(Formatting.None)) > ProtocolLimits.ValidatedResultBytes)
                throw new ProtocolException("validated_result exceeds its contract limit.");
            UInt64(m["stdout_bytes"], "stdout_bytes"); UInt64(m["stderr_bytes"], "stderr_bytes");
            HexSha256(RequiredString(m, "stdout_sha256"), "stdout_sha256"); HexSha256(RequiredString(m, "stderr_sha256"), "stderr_sha256");
            Base64Tail(RequiredString(m, "stdout_tail_base64"), ProtocolLimits.StdoutTailBytes, "stdout_tail_base64");
            Base64Tail(RequiredString(m, "stderr_tail_base64"), ProtocolLimits.StderrTailBytes, "stderr_tail_base64");
            ValidateResourceObservations(m["resource_observations"] as JObject);
            ValidateVolumeObservations(m["volume_observations"] as JObject);
            ValidateJobObservations(m["job_observations"] as JObject);
            ValidateCodes(m["win32_hresult_codes"]);
            if (status == "COMPLETED" && (m["child_exit_code"].Type != JTokenType.Integer || (long)m["child_exit_code"] != 0 || m["validated_result"].Type == JTokenType.Null))
                throw new ProtocolException("COMPLETED requires exit code zero and a non-null validated result.");
            if (status != "COMPLETED" && m["validated_result"].Type != JTokenType.Null) throw new ProtocolException("Non-completed result must have validated_result=null.");
        }

        private static void ValidateResourceObservations(JObject o)
        {
            if (o == null) throw new ProtocolException("resource_observations must be an object.");
            Exact(o, "duration_ms", "configured_cpu_rate_units", "configured_job_commit_limit_bytes", "peak_job_commit_bytes", "configured_process_limit", "peak_active_process_count");
            UInt64(o["duration_ms"], "duration_ms"); UInt32(o["configured_cpu_rate_units"], "configured_cpu_rate_units", false); UInt64(o["configured_job_commit_limit_bytes"], "configured_job_commit_limit_bytes");
            if (o["peak_job_commit_bytes"].Type != JTokenType.Null) UInt64(o["peak_job_commit_bytes"], "peak_job_commit_bytes");
            UInt32(o["configured_process_limit"], "configured_process_limit", false); UInt32(o["peak_active_process_count"], "peak_active_process_count", true);
        }

        private static void ValidateVolumeObservations(JObject o)
        {
            if (o == null) throw new ProtocolException("volume_observations must be an object.");
            Exact(o, "run_volume_guid", "capacity_bytes", "disk_full", "candidate_volume_guid");
            GuidValue(RequiredString(o, "run_volume_guid"), "run_volume_guid"); UInt64(o["capacity_bytes"], "capacity_bytes"); Boolean(o["disk_full"], "disk_full");
            if (o["candidate_volume_guid"].Type != JTokenType.Null) GuidValue(RequiredString(o, "candidate_volume_guid"), "candidate_volume_guid");
        }

        private static void ValidateJobObservations(JObject o)
        {
            if (o == null) throw new ProtocolException("job_observations must be an object.");
            Exact(o, "job_empty", "active_member_count", "configured_limits_digest");
            if (!Boolean(o["job_empty"], "job_empty")) throw new ProtocolException("A result requires an empty Job Object.");
            if (UInt32(o["active_member_count"], "active_member_count", true) != 0) throw new ProtocolException("A result requires zero active Job members.");
            HexSha256(RequiredString(o, "configured_limits_digest"), "configured_limits_digest");
        }

        private static void ValidateCodes(JToken token)
        {
            JArray codes = token as JArray;
            if (codes == null || codes.Count > 16) throw new ProtocolException("win32_hresult_codes must contain at most 16 values.");
            foreach (JToken code in codes) UInt32(code, "win32_hresult_codes[]", true);
        }

        private static void Common(JObject m, string type)
        {
            if (m["protocol_version"] == null || m["protocol_version"].Type != JTokenType.Integer || (long)m["protocol_version"] != 1) throw new ProtocolException("Unsupported protocol_version.");
            if (!String.Equals(RequiredString(m, "type"), type, StringComparison.Ordinal)) throw new ProtocolException("Message type mismatch.");
        }

        private static void Exact(JObject o, params string[] names)
        {
            HashSet<string> expected = new HashSet<string>(names, StringComparer.Ordinal);
            if (o.Properties().Count() != expected.Count || o.Properties().Any(p => !expected.Contains(p.Name))) throw new ProtocolException("Message has missing or unknown fields.");
            foreach (string n in names) if (o[n] == null) throw new ProtocolException("Required field is missing: " + n);
        }

        private static string RequiredString(JObject o, string name)
        { if (o[name] == null || o[name].Type != JTokenType.String) throw new ProtocolException(name + " must be a string."); return (string)o[name]; }
        private static void NonEmptyString(JObject o, string name, int maxBytes)
        { string value = RequiredString(o, name); if (String.IsNullOrWhiteSpace(value) || Encoding.UTF8.GetByteCount(value) > maxBytes) throw new ProtocolException(name + " is empty or too long."); }
        private static void UuidV4(string value, string name)
        {
            Guid id; if (!Guid.TryParseExact(value, "D", out id) || value.Length != 36 || value[14] != '4' || "89abAB".IndexOf(value[19]) < 0)
                throw new ProtocolException(name + " must be an RFC 4122 UUIDv4.");
        }
        private static void GuidValue(string value, string name) { Guid id; if (!Guid.TryParseExact(value, "D", out id)) throw new ProtocolException(name + " must be a GUID."); }
        private static void Random32(string value, string name)
        {
            if (String.IsNullOrEmpty(value) || value.Length != 43 || value.IndexOf('=') >= 0) throw new ProtocolException(name + " must be unpadded base64url for 32 bytes.");
            if (value.Any(c => !(c >= 'A' && c <= 'Z') && !(c >= 'a' && c <= 'z') && !(c >= '0' && c <= '9') && c != '-' && c != '_'))
                throw new ProtocolException(name + " contains invalid base64url characters.");
            string padded = value.Replace('-', '+').Replace('_', '/') + "=";
            try { if (Convert.FromBase64String(padded).Length != 32) throw new ProtocolException(name + " must encode exactly 32 bytes."); }
            catch (FormatException e) { throw new ProtocolException(name + " is invalid base64url.", e); }
        }
        private static void HexSha256(string value, string name)
        { if (value == null || value.Length != 64 || value.Any(c => !(c >= '0' && c <= '9') && !(c >= 'a' && c <= 'f'))) throw new ProtocolException(name + " must be 64 lowercase hexadecimal characters."); }
        private static void Base64Tail(string value, int maximumRawBytes, string name)
        {
            byte[] decoded; try { decoded = Convert.FromBase64String(value); } catch (FormatException e) { throw new ProtocolException(name + " is invalid base64.", e); }
            if (decoded.Length > maximumRawBytes) throw new ProtocolException(name + " exceeds the raw tail cap.");
        }
        private static long Int32(JToken t, string name) { long n = Int64(t, name); if (n < System.Int32.MinValue || n > System.Int32.MaxValue) throw new ProtocolException(name + " is outside Int32 range."); return n; }
        private static long Int64(JToken t, string name) { if (t == null || t.Type != JTokenType.Integer) throw new ProtocolException(name + " must be an integer."); try { return Convert.ToInt64(((JValue)t).Value, System.Globalization.CultureInfo.InvariantCulture); } catch { throw new ProtocolException(name + " is outside Int64 range."); } }
        private static ulong UInt64(JToken t, string name) { if (t == null || t.Type != JTokenType.Integer) throw new ProtocolException(name + " must be an unsigned integer."); try { long n = Convert.ToInt64(((JValue)t).Value, System.Globalization.CultureInfo.InvariantCulture); if (n < 0) throw new Exception(); return (ulong)n; } catch { throw new ProtocolException(name + " is outside the supported unsigned integer range."); } }
        private static uint UInt32(JToken t, string name, bool allowZero)
        { ulong n = UInt64(t, name); if (n > System.UInt32.MaxValue || (!allowZero && n == 0)) throw new ProtocolException(name + " is outside UInt32 range."); return (uint)n; }
        private static bool Boolean(JToken t, string name) { if (t == null || t.Type != JTokenType.Boolean) throw new ProtocolException(name + " must be Boolean."); return (bool)t; }
    }

    public sealed class LaunchExchange
    {
        private enum State { New, AwaitingAck, AwaitingManifest, AwaitingTerminal, Terminal }
        private State state = State.New;
        private JObject launch;
        private string brokerNonce;
        private long launchSentAt;
        private long acknowledgementReceivedAt;

        public TimeSpan RemainingAcknowledgementTime { get { return Remaining(launchSentAt); } }
        public TimeSpan RemainingManifestTime { get { return Remaining(acknowledgementReceivedAt); } }

        public void Begin(JObject request)
        {
            if (state != State.New) throw new ProtocolException("Launch exchange already started.");
            MessageSchema.Validate(request);
            if ((string)request["type"] != "launch") throw new ProtocolException("First frame must be launch.");
            launch = (JObject)request.DeepClone(); launchSentAt = Stopwatch.GetTimestamp(); state = State.AwaitingAck;
        }

        public void AcceptAcknowledgement(JObject response)
        {
            if (state != State.AwaitingAck) throw new ProtocolException("Unexpected acknowledgement frame.");
            MessageSchema.Validate(response);
            MatchRequestAndClient(response);
            if ((string)response["type"] == "error")
            {
                if (response["broker_nonce"].Type != JTokenType.Null) throw new ProtocolException("Pre-ack error must have broker_nonce=null.");
                state = State.Terminal; return;
            }
            EnsureWithinDeadline(launchSentAt, "Broker acknowledgement");
            brokerNonce = (string)response["broker_nonce"]; acknowledgementReceivedAt = Stopwatch.GetTimestamp(); state = State.AwaitingManifest;
        }

        public void AcceptPreManifestError(JObject response)
        {
            if (state != State.AwaitingManifest) throw new ProtocolException("Pre-manifest error arrived in the wrong exchange state.");
            MessageSchema.Validate(response);
            if ((string)response["type"] != "error") throw new ProtocolException("Expected a terminal error before manifest delivery.");
            MatchRequestAndClient(response);
            if (!String.Equals((string)response["broker_nonce"], brokerNonce, StringComparison.Ordinal)) throw new ProtocolException("Pre-manifest error broker_nonce mismatch.");
            state = State.Terminal;
        }

        public JObject BindManifest(JObject response)
        {
            if (state != State.AwaitingManifest) throw new ProtocolException("Manifest is not valid in the current exchange state.");
            EnsureWithinDeadline(acknowledgementReceivedAt, "Resolved manifest");
            MessageSchema.Validate(response);
            MatchRequestAndClient(response);
            if (!String.Equals((string)response["broker_nonce"], brokerNonce, StringComparison.Ordinal) ||
                !String.Equals((string)response["run_handle"], (string)launch["run_handle"], StringComparison.Ordinal))
                throw new ProtocolException("Manifest nonce or run_handle mismatch.");
            state = State.AwaitingTerminal; return (JObject)response.DeepClone();
        }

        public void AcceptTerminal(JObject response)
        {
            if (state != State.AwaitingTerminal) throw new ProtocolException("Terminal frame arrived in the wrong state.");
            MessageSchema.Validate(response); MatchRequestAndClient(response);
            if (!String.Equals((string)response["broker_nonce"], brokerNonce, StringComparison.Ordinal)) throw new ProtocolException("Terminal broker_nonce mismatch.");
            state = State.Terminal;
        }

        public void RequireTerminalEof(Stream stream)
        {
            if (state != State.Terminal) throw new ProtocolException("EOF before a valid terminal frame is failure.");
            FrameCodec.RequireEof(stream);
        }

        // Drops retained bearer material once terminal framing/EOF has been checked.
        // Managed strings cannot be reliably zeroed, so callers must also avoid logging
        // or retaining their input/output frame buffers and should keep this exchange short-lived.
        public void ClearSensitiveState()
        {
            if (launch != null)
            {
                launch["run_handle"] = JValue.CreateNull();
                launch["client_nonce"] = JValue.CreateNull();
                launch = null;
            }
            brokerNonce = null;
            launchSentAt = 0;
            acknowledgementReceivedAt = 0;
            state = State.Terminal;
        }

        private void MatchRequestAndClient(JObject message)
        {
            if (!String.Equals((string)message["request_id"], (string)launch["request_id"], StringComparison.Ordinal) ||
                !String.Equals((string)message["client_nonce"], (string)launch["client_nonce"], StringComparison.Ordinal))
                throw new ProtocolException("Transaction identity or client_nonce mismatch.");
        }

        private static TimeSpan Remaining(long start)
        {
            if (start == 0) return TimeSpan.Zero;
            TimeSpan elapsed = TimeSpan.FromSeconds((double)(Stopwatch.GetTimestamp() - start) / Stopwatch.Frequency);
            return ProtocolLimits.HandshakeDeadline - elapsed;
        }

        private static void EnsureWithinDeadline(long start, string phase)
        { if (Remaining(start) <= TimeSpan.Zero) throw new ProtocolException(phase + " exceeded the five-second contract deadline."); }
    }

    public sealed class LauncherVerification
    {
        public bool AppContainerToken { get; private set; }
        public bool ExpectedAppContainerSid { get; private set; }
        public bool ExactCapabilities { get; private set; }
        public bool JobMembership { get; private set; }
        public bool JobLimits { get; private set; }
        public bool ProcessImage { get; private set; }
        public bool InheritedHandleWhitelist { get; private set; }
        public bool ContentAndVolumeIdentity { get; private set; }
        public bool GuardReady { get; private set; }

        internal LauncherVerification(bool token, bool sid, bool capabilities, bool membership, bool limits, bool image, bool handles, bool contentAndVolume, bool guardReady)
        { AppContainerToken = token; ExpectedAppContainerSid = sid; ExactCapabilities = capabilities; JobMembership = membership; JobLimits = limits; ProcessImage = image; InheritedHandleWhitelist = handles; ContentAndVolumeIdentity = contentAndVolume; GuardReady = guardReady; }

        public bool Passed { get { return AppContainerToken && ExpectedAppContainerSid && ExactCapabilities && JobMembership && JobLimits && ProcessImage && InheritedHandleWhitelist && ContentAndVolumeIdentity && GuardReady; } }
    }

    public sealed class ResumePermit
    {
        internal ResumePermit() { }
        internal long StartedAtTimestamp { get; private set; }
        internal ResumePermit(long startedAt) { StartedAtTimestamp = startedAt; }
    }

    public static class ResumeGate
    {
        public static ResumePermit ResumeOnlyAfterVerification(LauncherVerification verification, PreparedChildInput preparedInput, Func<uint> resumeThread)
        {
            if (verification == null || !verification.Passed) throw new ProtocolException("Child resume denied: mandatory launcher verification did not pass.");
            if (preparedInput == null) throw new ProtocolException("Child resume denied: bounded child input was not prepared before resume.");
            if (resumeThread == null) throw new ArgumentNullException("resumeThread");
            uint previousSuspendCount = resumeThread();
            if (previousSuspendCount == UInt32.MaxValue) throw new ProtocolException("ResumeThread failed.");
            return new ResumePermit(Stopwatch.GetTimestamp());
        }
    }

    public interface IJobControl
    {
        void TerminateJob(uint exitCode);
        bool WaitUntilEmpty(TimeSpan timeout);
    }

    public sealed class NativeJobControl : IJobControl
    {
        private readonly IntPtr handle;
        private const int JobObjectBasicAccountingInformation = 1;
        [StructLayout(LayoutKind.Sequential)] private struct BasicAccounting
        { public long TotalUserTime, TotalKernelTime, ThisPeriodTotalUserTime, ThisPeriodTotalKernelTime; public uint TotalPageFaultCount, TotalProcesses, ActiveProcesses, TotalTerminatedProcesses; }
        [DllImport("kernel32.dll", SetLastError = true)] private static extern bool TerminateJobObject(IntPtr job, uint exitCode);
        [DllImport("kernel32.dll", SetLastError = true)] private static extern bool QueryInformationJobObject(IntPtr job, int infoClass, IntPtr info, uint length, out uint returned);

        public NativeJobControl(IntPtr jobHandle)
        { if (jobHandle == IntPtr.Zero || jobHandle == new IntPtr(-1)) throw new ArgumentException("A valid Job Object handle is required."); handle = jobHandle; }

        public void TerminateJob(uint exitCode)
        { if (!TerminateJobObject(handle, exitCode)) throw new System.ComponentModel.Win32Exception(Marshal.GetLastWin32Error(), "TerminateJobObject failed."); }

        public bool WaitUntilEmpty(TimeSpan timeout)
        {
            Stopwatch clock = Stopwatch.StartNew();
            do
            {
                BasicAccounting accounting = Query();
                if (accounting.ActiveProcesses == 0) return true;
                Thread.Sleep(25);
            } while (clock.Elapsed < timeout);
            return Query().ActiveProcesses == 0;
        }

        private BasicAccounting Query()
        {
            IntPtr buffer = Marshal.AllocHGlobal(Marshal.SizeOf(typeof(BasicAccounting)));
            try
            {
                uint returned;
                if (!QueryInformationJobObject(handle, JobObjectBasicAccountingInformation, buffer, (uint)Marshal.SizeOf(typeof(BasicAccounting)), out returned))
                    throw new System.ComponentModel.Win32Exception(Marshal.GetLastWin32Error(), "QueryInformationJobObject failed.");
                return (BasicAccounting)Marshal.PtrToStructure(buffer, typeof(BasicAccounting));
            }
            finally { Marshal.FreeHGlobal(buffer); }
        }
    }

    public sealed class ChildPipes
    {
        public Stream Stdin { get; private set; }
        public Stream Stdout { get; private set; }
        public Stream Stderr { get; private set; }
        public ChildPipes(Stream stdin, Stream stdout, Stream stderr)
        {
            if (stdin == null) throw new ArgumentNullException("stdin");
            if (stdout == null) throw new ArgumentNullException("stdout");
            if (stderr == null) throw new ArgumentNullException("stderr");
            Stdin = stdin; Stdout = stdout; Stderr = stderr;
        }
        public void CloseStdin() { try { Stdin.Dispose(); } catch { } }
    }

    public sealed class BoundedCapture
    {
        private readonly byte[] tail;
        private readonly int maximumRetainedBytes;
        private readonly MemoryStream retainedBytes;
        private readonly SHA256 streamHash=SHA256.Create();
        private bool hashFinalized;
        private string finalizedHash;
        private long count;
        private int next;
        private int retained;
        private readonly object gate = new object();
        public long Count { get { return Interlocked.Read(ref count); } }

        public BoundedCapture(int tailBytes) : this(tailBytes,tailBytes) { }
        public BoundedCapture(int tailBytes,int maximumRetainedBytes)
        {if(tailBytes<0||maximumRetainedBytes<0)throw new ArgumentOutOfRangeException();tail=new byte[tailBytes];this.maximumRetainedBytes=maximumRetainedBytes;retainedBytes=new MemoryStream(Math.Min(maximumRetainedBytes,8192));}

        public bool Append(byte[] bytes, int offset, int length, long hardLimit)
        {
            long after = Interlocked.Add(ref count, length);
            lock (gate)
            {
                if(hashFinalized)throw new InvalidOperationException("Cannot append after stream digest finalization.");
                streamHash.TransformBlock(bytes,offset,length,bytes,offset);
                int retain=(int)Math.Min((long)length,Math.Max(0L,(long)maximumRetainedBytes-retainedBytes.Length));
                if(retain>0)retainedBytes.Write(bytes,offset,retain);
                for (int i = 0; i < length; i++)
                {
                    tail[next] = bytes[offset + i]; next = (next + 1) % tail.Length;
                    if (retained < tail.Length) retained++;
                }
            }
            return after > hardLimit;
        }

        public byte[] Tail()
        {
            lock (gate)
            {
                byte[] result = new byte[retained];
                int start = (next - retained + tail.Length) % tail.Length;
                for (int i = 0; i < retained; i++) result[i] = tail[(start + i) % tail.Length];
                return result;
            }
        }

        public string Sha256()
        {lock(gate){if(!hashFinalized){streamHash.TransformFinalBlock(new byte[0],0,0);finalizedHash=BitConverter.ToString(streamHash.Hash).Replace("-","").ToLowerInvariant();hashFinalized=true;}return finalizedHash;}}

        // Returns null if the stream exceeded its configured cap. Retention is bounded
        // by the per-workload stdout maximum and is used only to validate the harness envelope.
        public byte[] RetainedBytes()
        {lock(gate){if(count>maximumRetainedBytes)return null;return retainedBytes.ToArray();}}
    }

    public sealed class SupervisionResult
    {
        public RunStatus Status { get; internal set; }
        public int? ExitCode { get; internal set; }
        public long StdoutBytes { get; internal set; }
        public long StderrBytes { get; internal set; }
        public byte[] StdoutTail { get; internal set; }
        public byte[] StderrTail { get; internal set; }
        public string StdoutSha256 { get; internal set; }
        public string StderrSha256 { get; internal set; }
        public byte[] RetainedStdout { get; internal set; }
        public bool CleanupVerified { get; internal set; }
        public bool MayEmitTerminalResult { get { return CleanupVerified && Status != RunStatus.CLEANUP_PENDING; } }
        public string Failure { get; internal set; }
    }

    public sealed class PreparedChildInput
    {
        private readonly byte[] bytes;
        public WorkloadKind Workload { get; private set; }
        internal byte[] CopyBytes() { return (byte[])bytes.Clone(); }
        internal PreparedChildInput(WorkloadKind workload, byte[] value) { Workload = workload; bytes = (byte[])value.Clone(); }
    }

    public static class BoundedSupervisor
    {
        private sealed class OverflowSignal { public bool Stdout; public bool Stderr; }

        public static PreparedChildInput PrepareChildInput(JObject envelope, WorkloadKind workload)
        {
            if (envelope == null) throw new ArgumentNullException("envelope");
            WorkloadPolicy policy = WorkloadPolicy.For(workload);
            byte[] payload = StrictJson.Encode(envelope, policy.MaxStdinBytes);
            StrictJson.ValidateChildEnvelope(payload, policy.MaxStdinBytes);
            return new PreparedChildInput(workload, payload);
        }

        public static async Task<SupervisionResult> RunAsync(ResumePermit permit, ChildPipes pipes, Task<int> childExit, IJobControl job, WorkloadPolicy policy, PreparedChildInput stdinEnvelope, CancellationToken cancellation)
        {
            if (permit == null) throw new ProtocolException("Supervision denied without a verified resume permit.");
            if (pipes == null || childExit == null || job == null || policy == null || stdinEnvelope == null) throw new ArgumentNullException();
            if (stdinEnvelope.Workload != policy.Workload) throw new ProtocolException("Prepared child input workload does not match the broker policy.");
            byte[] payload = stdinEnvelope.CopyBytes();
            BoundedCapture stdout = new BoundedCapture(ProtocolLimits.StdoutTailBytes,policy.MaxStdoutBytes);
            BoundedCapture stderr = new BoundedCapture(ProtocolLimits.StderrTailBytes,policy.MaxStderrBytes);
            TaskCompletionSource<OverflowSignal> overflow = new TaskCompletionSource<OverflowSignal>();
            TaskCompletionSource<bool> cancelled = new TaskCompletionSource<bool>();
            using (cancellation.Register(() => cancelled.TrySetResult(true)))
            {
                if (payload.Length > policy.MaxStdinBytes)
                {
                    return await Terminate(pipes, job, stdout, stderr, RunStatus.PROTOCOL_ERROR, "Child stdin exceeds workload limit.", null, null, null, null, null);
                }

                Task input = WriteAndCloseInput(pipes.Stdin, payload);
                Task outTask = Drain(pipes.Stdout, stdout, policy.MaxStdoutBytes, true, overflow);
                Task errTask = Drain(pipes.Stderr, stderr, policy.MaxStderrBytes, false, overflow);
                Task all = Task.WhenAll(new[] { input, childExit, outTask, errTask });
                TimeSpan remaining = policy.Deadline - TimeSpan.FromSeconds((double)(Stopwatch.GetTimestamp() - permit.StartedAtTimestamp) / Stopwatch.Frequency);
                Task deadline = remaining <= TimeSpan.Zero ? Task.FromResult(0) : Task.Delay(remaining);
                Task winner = await Task.WhenAny(all, deadline, cancelled.Task, overflow.Task);

                if (winner == all)
                {
                    Exception runError = null;
                    try { await all; } catch (Exception e) { runError = e; }
                    if (overflow.Task.IsCompleted)
                    {
                        OverflowSignal completedOverflow = await overflow.Task;
                        return await Terminate(pipes, job, stdout, stderr, RunStatus.OUTPUT_LIMIT_EXCEEDED, completedOverflow.Stdout ? "stdout limit exceeded." : "stderr limit exceeded.", childExit.Status == TaskStatus.RanToCompletion ? (int?)childExit.Result : null, childExit, input, outTask, errTask);
                    }
                    if (runError != null)
                        return await Terminate(pipes, job, stdout, stderr, RunStatus.PROTOCOL_ERROR, "Child pipe or wait failure: " + runError.GetBaseException().Message, null, childExit, input, outTask, errTask);
                    bool empty = job.WaitUntilEmpty(TimeSpan.FromMilliseconds(ProtocolLimits.CleanupGraceMilliseconds));
                    if (!empty) return await Terminate(pipes, job, stdout, stderr, RunStatus.FAILED_CLEAN, "Job remained non-empty after the child exited; remaining Job members were terminated.", childExit.Result, childExit, input, outTask, errTask);
                    return new SupervisionResult { Status = childExit.Result == 0 ? RunStatus.COMPLETED : RunStatus.FAILED_CLEAN, ExitCode = childExit.Result, StdoutBytes = stdout.Count, StderrBytes = stderr.Count, StdoutTail = stdout.Tail(), StderrTail = stderr.Tail(), StdoutSha256=stdout.Sha256(),StderrSha256=stderr.Sha256(),RetainedStdout=stdout.RetainedBytes(),CleanupVerified = true };
                }
                if (winner == deadline) return await Terminate(pipes, job, stdout, stderr, RunStatus.TIMED_OUT, "Workload deadline exceeded.", null, childExit, input, outTask, errTask);
                if (winner == cancelled.Task) return await Terminate(pipes, job, stdout, stderr, RunStatus.CANCELLED, "Workload cancelled.", null, childExit, input, outTask, errTask);
                OverflowSignal hit = await overflow.Task;
                return await Terminate(pipes, job, stdout, stderr, RunStatus.OUTPUT_LIMIT_EXCEEDED, hit.Stdout ? "stdout limit exceeded." : "stderr limit exceeded.", null, childExit, input, outTask, errTask);
            }
        }

        private static async Task<SupervisionResult> Terminate(ChildPipes pipes, IJobControl job, BoundedCapture stdout, BoundedCapture stderr, RunStatus status, string reason, int? exitCode, Task childExit, Task input, Task outTask, Task errTask)
        {
            pipes.CloseStdin();
            Exception terminationError = null;
            try { job.TerminateJob(0xE001); } catch (Exception e) { terminationError = e; }
            bool empty = false;
            if (terminationError == null)
            {
                try { empty = job.WaitUntilEmpty(TimeSpan.FromMilliseconds(ProtocolLimits.CleanupGraceMilliseconds)); }
                catch (Exception e) { terminationError = e; }
            }
            if (terminationError == null && empty)
            {
                Task[] pending = new[] { childExit, input, outTask, errTask }.Where(t => t != null).ToArray();
                Task settled = Task.WhenAll(pending);
                Task winner = await Task.WhenAny(settled, Task.Delay(ProtocolLimits.CleanupGraceMilliseconds));
                if (winner != settled) terminationError = new TimeoutException("Child process or output pipes did not settle after verified Job emptiness.");
                else { try { await settled; } catch { /* The termination outcome is already recorded; preserve its bounded diagnostics. */ } }
            }
            if (terminationError != null || !empty) status = RunStatus.CLEANUP_PENDING;
            bool captureSettled=terminationError==null&&empty;
            return new SupervisionResult { Status = status, ExitCode = exitCode, StdoutBytes = stdout.Count, StderrBytes = stderr.Count, StdoutTail = stdout.Tail(), StderrTail = stderr.Tail(),StdoutSha256=captureSettled?stdout.Sha256():null,StderrSha256=captureSettled?stderr.Sha256():null,RetainedStdout=captureSettled?stdout.RetainedBytes():null, CleanupVerified = captureSettled, Failure = terminationError == null ? reason : reason + " Cleanup failure: " + terminationError.Message };
        }

        private static SupervisionResult Pending(BoundedCapture stdout, BoundedCapture stderr, string reason)
        { return new SupervisionResult { Status = RunStatus.CLEANUP_PENDING, StdoutBytes = stdout.Count, StderrBytes = stderr.Count, StdoutTail = stdout.Tail(), StderrTail = stderr.Tail(),StdoutSha256=null,StderrSha256=null,RetainedStdout=null, CleanupVerified = false, Failure = reason }; }

        private static async Task WriteAndCloseInput(Stream input, byte[] payload)
        {
            try { await input.WriteAsync(payload, 0, payload.Length, CancellationToken.None); await input.FlushAsync(); }
            finally { try { input.Dispose(); } catch { } }
        }

        private static async Task Drain(Stream stream, BoundedCapture capture, long maximum, bool isStdout, TaskCompletionSource<OverflowSignal> overflow)
        {
            byte[] buffer = new byte[ProtocolLimits.PipeChunkBytes];
            while (true)
            {
                int read = await stream.ReadAsync(buffer, 0, buffer.Length, CancellationToken.None);
                if (read == 0) return;
                if (capture.Append(buffer, 0, read, maximum))
                    overflow.TrySetResult(new OverflowSignal { Stdout = isStdout, Stderr = !isStdout });
            }
        }
    }
}
