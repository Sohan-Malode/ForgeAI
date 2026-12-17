import type { ConversationAttachment, FileRef, RunRecord, RunView, ServerMessage, StepView } from "./api";

export interface HistoryMessage {
  key: string;
  role: "user" | "assistant";
  content: string;
  run?: RunView;
  files?: FileRef[];   // files attached to a user message
}

/** Merge a streamed step update into a run (no-op for unknown step ids). */
export function applyStep(run: RunView, update: Partial<StepView> & { id: number }): RunView {
  return { ...run, steps: run.steps.map((s) => (s.id === update.id ? { ...s, ...update } : s)) };
}

/** The user pressed Stop (or the connection dropped) mid-run: nothing may stay "running". */
export function settleStopped(run: RunView): RunView {
  if (run.status !== "planning" && run.status !== "running") return run;
  return {
    ...run,
    status: "cancelled",
    steps: run.steps.map((s) => (s.status === "running" ? { ...s, status: "failed" as const, summary: "Stopped" } : s)),
  };
}

/** Rebuild the thread from stored messages; each run is shown on the assistant reply that followed its user message. */
export function attachRuns(messages: ServerMessage[], runs: RunRecord[]): HistoryMessage[] {
  const byUser = new Map(runs.map((r) => [r.user_message_id, r]));
  const out: HistoryMessage[] = [];
  let pending: RunView | undefined;
  for (const m of messages) {
    if (m.role === "user") {
      out.push({ key: `s${m.id}`, role: "user", content: m.content });
      pending = byUser.get(m.id);
    } else if (m.role === "assistant") {
      out.push({ key: `s${m.id}`, role: "assistant", content: m.content, run: pending });
      pending = undefined;
    }
  }
  return out;
}

/** Show each stored attachment on the user message it was sent with. */
export function attachFiles(history: HistoryMessage[], atts: ConversationAttachment[]): HistoryMessage[] {
  if (atts.length === 0) return history;
  const byKey = new Map<string, FileRef[]>();
  for (const a of atts) {
    const key = `s${a.message_id}`;
    byKey.set(key, [...(byKey.get(key) ?? []), { id: a.upload_id, name: a.name, kind: a.kind, size: a.size }]);
  }
  return history.map((m) => (m.role === "user" && byKey.has(m.key) ? { ...m, files: byKey.get(m.key) } : m));
}
