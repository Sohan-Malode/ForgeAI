import { SseParser } from "./sse";

export interface Health {
  api: string;
  ollama: { connected: boolean; version?: string; error?: string; url: string };
  default_model: string;
  workspace: string;
}
export interface ModelInfo { name: string; size?: number; modified_at?: string; thinking?: boolean; vision?: boolean }

export interface RunsInfo { parallel: boolean; runs: ActiveRun[] }
export interface ActiveRun { conversation_id: number; title: string; started_at: string }
export interface ConversationSummary { id: number; title: string; created_at: string }
export interface ServerMessage { id: number; role: "user" | "assistant" | "system"; content: string; created_at: string }
export interface ConversationDetail extends ConversationSummary { messages: ServerMessage[] }

export type StepStatus = "pending" | "running" | "done" | "failed" | "blocked" | "skipped";
export interface Stats { prompt_tokens: number; prompt_s: number; reply_tokens: number; reply_s: number; load_s: number }
export interface StepView {
  id: number; title: string; tool: string | null; args: Record<string, unknown>;
  status: StepStatus; summary: string; detail: string; duration_ms: number;
}
export interface RunView {
  intent: string; goal: string; status: string; planner: string; note: string | null; steps: StepView[];
}
export interface RunRecord extends RunView { id: number; user_message_id: number | null; created_at: string }

export type StreamEvent =
  | { event: "cancelled"; data: Record<string, never> }
  | { event: "stats"; data: Stats }
  | { event: "planning"; data: { intent: string } }
  | { event: "plan"; data: RunView }
  | { event: "step"; data: Partial<StepView> & { id: number } }
  | { event: "verify"; data: { passed: number; failed: number; blocked: number; total: number } }
  | { event: "run"; data: RunView }
  | { event: "meta"; data: { title: string; model: string } }
  | { event: "thinking"; data: Record<string, never> }
  | { event: "token"; data: { t: string } }
  | { event: "error"; data: { message: string; message_id: number | null } }
  | { event: "done"; data: { message_id: number | null } };

export class ApiError extends Error {
  constructor(public status: number, message: string) { super(message); }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const r = await fetch(path, init);
  if (!r.ok) {
    let msg = `${r.status} ${r.statusText}`;
    try { const j = await r.json(); if (typeof j?.detail === "string") msg = j.detail; } catch { /* keep status text */ }
    throw new ApiError(r.status, msg);  // the server's explanation (e.g. why approval was refused) is shown to the user
  }
  return r.status === 204 ? (undefined as T) : r.json();
}

export interface ToolParam { name: string; type: string; description: string; required: boolean }
export interface Finding { severity: "block" | "warn"; message: string; line: number }
export interface ToolManifest {
  name: string; description: string; params: ToolParam[]; dependencies: string[]; requested_packages?: string[];
  status: "verification_candidate" | "draft" | "approved";
  enabled: boolean; created_at: string; approved_at: string | null; tests_passed: boolean | null; deps_installed: boolean;
  findings: Finding[]; request: string; model: string; repairs: number; test_plan?: Record<string, unknown>;
  verification_report?: { passed: number; total: number; ok: boolean; results: TestResult[] } | null; verification_error?: string | null;
}
export interface BuiltinTool { name: string; description: string; risk: string; params: Record<string, string> }
export interface TestResult { kind?: string; description: string; passed: boolean; args: Record<string, unknown>; expected: unknown; actual: unknown; error: string | null; duration_ms: number }
export interface HistoryEntry { ts: string; kind: string; ok: boolean; summary: string; source?: string; details?: unknown }
export interface ToolDetail {
  manifest: ToolManifest; source: string; history: HistoryEntry[];
  tests: { description: string; args: Record<string, unknown>; expected: unknown }[];
}
export interface RunResult { ok: boolean; result: unknown; error: string | null; log: string; duration_ms: number }
export interface WorkspaceEntry { name: string; kind: "dir" | "file"; size: number | null }
export interface WorkspaceChange { id: string; path: string; operation: "create" | "replace"; status: "pending" | "approved" | "rejected"; content_preview: string; created_at: number }
export interface WorkspaceExecutionResult { ok: boolean; exit_code?: number; output?: string; error?: string; timed_out?: boolean; duration_ms?: number }
export interface WorkspaceExecution { id: string; path: string; argv: string[]; file_sha256: string; status: "pending" | "running" | "completed" | "rejected"; created_at: number; approved_at: number | null; finished_at: number | null; result: WorkspaceExecutionResult | null }

export interface ProjectFile { path: string; purpose: string; size: number; sha256: string }
export interface ProjectManifest {
  name: string; description: string; kind: "web" | "python"; request: string; model: string; entry: string | null;
  files: ProjectFile[]; status: "unchecked" | "passing" | "failing"; created_at: string; last_checked: string | null; repairs: number;
}
export interface ProjectCheck { name: string; ok: boolean; detail: string; warn: boolean }
export interface ProjectTests { ran: boolean; count: number; exit_code: number | null; output: string; timed_out: boolean; duration_ms: number }
export interface ProjectEval { ok: boolean; checks: ProjectCheck[]; tests: ProjectTests | null; problems: string[] }
export interface ProjectDetail { manifest: ProjectManifest; history: HistoryEntry[] }
export interface ProjectRun { ok: boolean; exit_code: number | null; output: string; timed_out: boolean; duration_ms: number }

export interface SettingField { key: string; label: string; type: "string" | "url" | "int"; help: string; min?: number; max?: number; value: string | number; default: string | number }
export interface PermissionField { key: string; label: string; help: string; value: boolean; default: boolean }
export interface SettingsPayload { fields: SettingField[]; permissions: PermissionField[]; readonly: { host: string; port: number; workspace: string; data: string } }
export interface MemoryNote { id: number; text: string; source: string; created_at: string }
export interface StorageInfo { items: { label: string; path: string; bytes: number }[]; total: number }
export interface AuditEntry { ts: string; event: string; [k: string]: unknown }

export interface FileRef { id: string; name: string; kind: string; size: number }
export interface UploadMeta extends FileRef { summary: string; truncated: boolean; chars: number }
export interface ConversationAttachment { message_id: number; upload_id: string; name: string; kind: string; size: number }

const json = (body: unknown): RequestInit => ({ method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

export const api = {
  workspace: (path = ".") => request<{ path: string; root: string; entries: WorkspaceEntry[] }>(`/api/workspace/files?path=${encodeURIComponent(path)}`),
  workspaceChanges: () => request<{ proposals: WorkspaceChange[] }>("/api/workspace/changes"),
  approveWorkspaceChange: (id: string) => request<{ ok: boolean; path: string; sha256: string; bytes: number }>(`/api/workspace/changes/${id}/approve`, { method: "POST" }),
  rejectWorkspaceChange: (id: string) => request<{ ok: boolean; status: string }>(`/api/workspace/changes/${id}/reject`, { method: "POST" }),
  workspaceExecutions: () => request<{ executions: WorkspaceExecution[] }>("/api/workspace/executions"),
  approveWorkspaceExecution: (id: string) => request<WorkspaceExecution>(`/api/workspace/executions/${id}/approve`, { method: "POST" }),
  rejectWorkspaceExecution: (id: string) => request<{ ok: boolean; status: string }>(`/api/workspace/executions/${id}/reject`, { method: "POST" }),
  tools: () => request<{ builtin: BuiltinTool[]; tools: ToolManifest[] }>("/api/tools"),
  tool: (name: string) => request<ToolDetail>(`/api/tools/${name}`),
  approveTool: (name: string, approveDependencies: boolean) => request<ToolManifest>(`/api/tools/${name}/approve`, json({ approve_dependencies: approveDependencies })),
  verifyToolCandidate: (name: string, approvedPackages: string[]) => request<ToolManifest>(`/api/tools/${name}/verify-candidate`, json({ approved_packages: approvedPackages })),
  setToolEnabled: (name: string, enabled: boolean) => request<ToolManifest>(`/api/tools/${name}/enabled`, json({ enabled })),
  testTool: (name: string) => request<{ passed: number; total: number; ok: boolean; results: TestResult[] }>(`/api/tools/${name}/test`, { method: "POST" }),
  runTool: (name: string, args: Record<string, unknown>) => request<RunResult>(`/api/tools/${name}/run`, json({ args })),
  deleteTool: (name: string) => request<void>(`/api/tools/${name}`, { method: "DELETE" }),
  uploadFile: async (file: File): Promise<UploadMeta> => {
    const form = new FormData();
    form.append("file", file);
    const r = await fetch("/api/files", { method: "POST", body: form });   // the browser sets the multipart header
    if (!r.ok) throw await errorFrom(r);
    return r.json();
  },
  deleteFile: (id: string) => request<void>(`/api/files/${id}`, { method: "DELETE" }),
  clearUploads: () => request<{ deleted: number }>("/api/storage/clear-uploads", json({ confirm: true })),
  conversationAttachments: (id: number) => request<ConversationAttachment[]>(`/api/conversations/${id}/attachments`),
  settings: () => request<SettingsPayload>("/api/settings"),
  updateSettings: (body: { values?: Record<string, unknown>; permissions?: Record<string, boolean> }) =>
    request<SettingsPayload>("/api/settings", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }),
  memory: () => request<MemoryNote[]>("/api/memory"),
  addMemory: (text: string) => request<MemoryNote>("/api/memory", json({ text })),
  deleteMemory: (id: number) => request<void>(`/api/memory/${id}`, { method: "DELETE" }),
  clearMemory: () => request<void>("/api/memory?confirm=true", { method: "DELETE" }),
  storage: () => request<StorageInfo>("/api/storage"),
  clearConversations: () => request<{ deleted: number }>("/api/storage/clear-conversations", json({ confirm: true })),
  audit: (limit = 50) => request<AuditEntry[]>(`/api/audit?limit=${limit}`),
  clearAudit: () => request<{ cleared: boolean }>("/api/audit/clear", json({ confirm: true })),
  projects: () => request<ProjectManifest[]>("/api/projects"),
  project: (name: string) => request<ProjectDetail>(`/api/projects/${name}`),
  projectFile: (name: string, path: string) => request<{ path: string; content: string; truncated: boolean }>(`/api/projects/${name}/file?path=${encodeURIComponent(path)}`),
  testProject: (name: string) => request<ProjectEval>(`/api/projects/${name}/test`, { method: "POST" }),
  runProject: (name: string, args: string[], stdin: string) => request<ProjectRun>(`/api/projects/${name}/run`, json({ args, stdin })),
  deleteProject: (name: string) => request<void>(`/api/projects/${name}`, { method: "DELETE" }),
  health: () => request<Health>("/api/health"),
  models: () => request<{ models: ModelInfo[]; error?: string }>("/api/models"),
  listConversations: () => request<ConversationSummary[]>("/api/conversations"),
  createConversation: () => request<ConversationSummary>("/api/conversations", { method: "POST" }),
  getConversation: (id: number) => request<ConversationDetail>(`/api/conversations/${id}`),
  getRuns: (id: number) => request<RunRecord[]>(`/api/conversations/${id}/runs`),
  deleteConversation: (id: number) => request<void>(`/api/conversations/${id}`, { method: "DELETE" }),
  activeRun: () => request<ActiveRun | null>("/api/runs/active"),
  runs: () => request<RunsInfo>("/api/runs"),
  cancelRun: (id: number) => request<{ cancelled: boolean }>(`/api/conversations/${id}/cancel`, { method: "POST" }),
};

async function errorFrom(r: Response): Promise<ApiError> {
  let detail = `${r.status} ${r.statusText}`;
  try { const j = await r.json(); if (j?.detail) detail = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail); } catch { /* keep status text */ }
  return new ApiError(r.status, detail);
}

async function readEvents(r: Response, onEvent: (e: StreamEvent) => void): Promise<void> {
  const reader = r.body!.getReader();
  const decoder = new TextDecoder();
  const parser = new SseParser();
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    for (const ev of parser.push(decoder.decode(value, { stream: true }))) onEvent(ev as StreamEvent);
  }
}

/** POST a message. The server runs it in the background; this just follows its events until it ends or is aborted
 *  (aborting only detaches this view, it does not stop the run). */
export async function streamChat(
  conversationId: number, content: string, model: string, think: boolean | undefined, attachments: string[],
  signal: AbortSignal, onEvent: (e: StreamEvent) => void,
): Promise<void> {
  const r = await fetch(`/api/conversations/${conversationId}/stream`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ content, model, think, attachments }),
    signal,
  });
  if (!r.ok || !r.body) throw await errorFrom(r);
  await readEvents(r, onEvent);
}

/** Re-attach to a run that is in progress: replays everything so far, then follows live. 404 = nothing running. */
export async function attachChat(conversationId: number, signal: AbortSignal, onEvent: (e: StreamEvent) => void): Promise<void> {
  const r = await fetch(`/api/conversations/${conversationId}/stream`, { signal });
  if (!r.ok || !r.body) throw await errorFrom(r);
  await readEvents(r, onEvent);
}
