import { test } from "node:test";
import assert from "node:assert/strict";
import { applyStep, attachFiles, attachRuns, settleStopped } from "../src/lib/run.ts";

const step = (id: number, status: string) => ({ id, title: `s${id}`, tool: null, args: {}, status, summary: "", detail: "", duration_ms: 0 });
const run = (status: string, steps: ReturnType<typeof step>[]) => ({ intent: "analyze_files", goal: "g", status, planner: "llm", note: null, steps }) as never;

test("applyStep updates only the matching step", () => {
  const r = applyStep(run("running", [step(1, "pending"), step(2, "pending")]), { id: 2, status: "done", summary: "ok" } as never);
  assert.deepEqual(r.steps.map((s) => s.status), ["pending", "done"]);
  assert.equal(applyStep(r, { id: 99, status: "failed" } as never).steps.length, 2);
});

test("settleStopped cancels an unfinished run and fails running steps", () => {
  const r = settleStopped(run("running", [step(1, "done"), step(2, "running"), step(3, "pending")]));
  assert.equal(r.status, "cancelled");
  assert.deepEqual(r.steps.map((s) => s.status), ["done", "failed", "pending"]);
  const done = run("completed", [step(1, "done")]);
  assert.equal(settleStopped(done), done);
});

test("attachRuns puts each run on the assistant reply after its user message", () => {
  const msgs = [
    { id: 1, role: "user", content: "hi", created_at: "" }, { id: 2, role: "assistant", content: "hello", created_at: "" },
    { id: 3, role: "user", content: "read a.txt", created_at: "" }, { id: 4, role: "system", content: "x", created_at: "" },
    { id: 5, role: "assistant", content: "done", created_at: "" },
  ] as never;
  const out = attachRuns(msgs, [{ id: 10, user_message_id: 3, created_at: "", ...(run("completed", [step(1, "done")]) as object) }] as never);
  assert.deepEqual(out.map((m) => [m.key, !!m.run]), [["s1", false], ["s2", false], ["s3", false], ["s5", true]]);
});

test("attachFiles shows each stored attachment on its own user message only", () => {
  const history = [{ key: "s1", role: "user", content: "summarize" }, { key: "s2", role: "assistant", content: "ok" }, { key: "s3", role: "user", content: "and now?" }] as never;
  const atts = [{ message_id: 1, upload_id: "aaaaaaaaaaaa", name: "a.pdf", kind: "pdf", size: 10 }, { message_id: 1, upload_id: "bbbbbbbbbbbb", name: "b.csv", kind: "csv", size: 20 }, { message_id: 2, upload_id: "cccccccccccc", name: "x.txt", kind: "text", size: 5 }] as never;
  const out = attachFiles(history, atts);
  assert.deepEqual(out.map((m) => m.files?.map((f) => f.name) ?? null), [["a.pdf", "b.csv"], null, null]);   // never on assistant messages, none on message 3
  assert.equal(attachFiles(history, []), history);
});
