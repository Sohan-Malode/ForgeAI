import { useCallback, useEffect, useState } from "react";
import { Check, Minus, X } from "lucide-react";
import { api, type BuiltinTool, type HistoryEntry, type RunResult, type TestResult, type ToolDetail, type ToolManifest, type ToolParam } from "../lib/api";
import { useNav } from "../lib/nav";
import Markdown from "../components/Markdown";
import { Pill, Section, fenced } from "../components/ui";
import { buildToolArgs } from "../lib/toolArgs";

type Selection = { kind: "user" | "builtin"; name: string } | null;
const STATUS: Record<string, { label: string; tone: string }> = {
  verification_candidate: { label: "Needs package approval", tone: "text-warn" },
  draft: { label: "Draft", tone: "text-warn" }, enabled: { label: "Enabled", tone: "text-ok" }, disabled: { label: "Disabled", tone: "text-mute" },
};
const statusOf = (m: ToolManifest) => (m.status === "verification_candidate" ? "verification_candidate" : m.status === "draft" ? "draft" : m.enabled ? "enabled" : "disabled");
const when = (iso: string) => { const d = new Date(iso); return isNaN(+d) ? iso : d.toLocaleString(); };

function RunForm({ tool, onDone }: { tool: ToolManifest; onDone: () => void }) {
  const [vals, setVals] = useState<Record<string, string | boolean>>({});
  const [busy, setBusy] = useState(false);
  const [res, setRes] = useState<RunResult | null>(null);
  const [err, setErr] = useState<string | null>(null);

  const run = async () => {
    const args = buildToolArgs(tool.params, vals);
    if (typeof args === "string") { setErr(args); return; }
    setBusy(true); setErr(null); setRes(null);
    try { setRes(await api.runTool(tool.name, args)); onDone(); } catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  };
  const field = (p: ToolParam) => {
    const id = `arg-${p.name}`;
    const cls = "w-full rounded-lg bg-raised px-3 py-2 text-sm placeholder:text-mute focus:outline-none";
    if (p.type === "boolean" && !p.required) return <select id={id} aria-label={p.name} className={cls} value={typeof vals[p.name] === "boolean" ? String(vals[p.name]) : ""} onChange={(e) => {
      const next = { ...vals };
      if (e.target.value === "") delete next[p.name];
      else next[p.name] = e.target.value === "true";
      setVals(next);
    }}><option value="">Use default</option><option value="true">True</option><option value="false">False</option></select>;
    if (p.type === "boolean") return <label className="flex items-center gap-2 text-sm"><input id={id} type="checkbox" checked={vals[p.name] === true} onChange={(e) => setVals({ ...vals, [p.name]: e.target.checked })} />{p.name}</label>;
    if (p.type === "list" || p.type === "object") return <textarea id={id} rows={3} className={cls} placeholder={p.type === "list" ? "[1, 2, 3]" : "{\"key\": \"value\"}"} value={String(vals[p.name] ?? "")} onChange={(e) => setVals({ ...vals, [p.name]: e.target.value })} />;
    if (p.type === "string") return <textarea id={id} rows={2} className={cls} value={String(vals[p.name] ?? "")} onChange={(e) => setVals({ ...vals, [p.name]: e.target.value })} />;
    return <input id={id} inputMode="decimal" className={cls} value={String(vals[p.name] ?? "")} onChange={(e) => setVals({ ...vals, [p.name]: e.target.value })} />;
  };
  return (
    <div className="rounded-2xl bg-surface p-5">
      <div className="space-y-4">
        {tool.params.map((p) => (
          <div key={p.name}>
            {p.type !== "boolean" && <label htmlFor={`arg-${p.name}`} className="mb-1.5 block text-[13px] text-soft">{p.name} <span className="text-mute">· {p.type}{p.required ? "" : ", optional"}</span></label>}
            {field(p)}
            {p.description && <p className="mt-1 text-xs text-mute">{p.description}</p>}
          </div>
        ))}
        {tool.params.length === 0 && <p className="text-sm text-mute">This tool takes no arguments.</p>}
      </div>
      <div className="mt-4"><Pill primary onClick={run} disabled={busy}>{busy ? "Running…" : "Run in sandbox"}</Pill></div>
      {err && <p className="mt-3 text-sm text-bad" role="alert">{err}</p>}
      {res && (
        <div className="mt-4">
          <p className={`text-xs ${res.ok ? "text-ok" : "text-bad"}`}>{res.ok ? `Finished in ${res.duration_ms} ms` : `Failed: ${res.error}`}</p>
          {res.ok && <pre className="code-literal mt-2 max-h-64 overflow-auto rounded-lg bg-raised p-3 text-xs">{typeof res.result === "string" ? res.result : JSON.stringify(res.result, null, 2)}</pre>}
          {res.log && <pre className="code-literal mt-2 max-h-32 overflow-auto rounded-lg bg-raised p-3 text-xs text-mute">{res.log}</pre>}
        </div>
      )}
    </div>
  );
}

function Tests({ tests, last }: { tests: ToolDetail["tests"]; last: TestResult[] | null }) {
  return (
    <ul className="rounded-2xl bg-surface px-5 py-2">
      {tests.map((t, i) => {
        const r = last?.[i];
        return (
          <li key={i} className="py-2.5">
            <p className="flex items-center gap-2 text-sm">
              {r ? (r.passed ? <Check size={15} className="text-ok" aria-label="Passed" /> : <X size={15} className="text-bad" aria-label="Failed" />) : <Minus size={15} className="text-mute" aria-label="Not run" />}
              {t.description}
            </p>
            <p className="ml-6 mt-0.5 text-xs text-mute">input {JSON.stringify(t.args)} → expected {JSON.stringify(t.expected)}{r && !r.passed ? ` · got ${r.error === "output differs from expected" ? JSON.stringify(r.actual) : r.error}` : ""}</p>
          </li>
        );
      })}
    </ul>
  );
}

function UserToolDetail({ name, onChanged, onDeleted }: { name: string; onChanged: () => void; onDeleted: () => void }) {
  const [d, setD] = useState<ToolDetail | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [okDeps, setOkDeps] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [lastTests, setLastTests] = useState<TestResult[] | null>(null);

  const reload = useCallback(async () => {
    try {
      const x = await api.tool(name);
      setD(x); setErr(null);
      const t = x.history.find((h) => h.kind === "verification" || h.kind === "test");
      setLastTests(Array.isArray(t?.details) ? (t!.details as TestResult[]) : null);
    } catch (e) { setErr((e as Error).message); }
  }, [name]);
  useEffect(() => { setD(null); setNotice(null); setConfirmDelete(false); setOkDeps(false); void reload(); }, [reload]);

  const act = async (fn: () => Promise<unknown>, msg?: string) => {
    setBusy(true); setNotice(null); setErr(null);
    try { await fn(); if (msg) setNotice(msg); await reload(); onChanged(); } catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  };
  if (!d) return <p className={`text-sm ${err ? "text-bad" : "text-mute"}`}>{err ?? "Loading…"}</p>;

  const m = d.manifest;
  const st = STATUS[statusOf(m)];
  const needsDeps = m.dependencies.length > 0 && !m.deps_installed;
  const warns = m.findings.filter((f) => f.severity === "warn");
  return (
    <div>
      <div className="flex items-baseline gap-3">
        <h2 className="font-display text-xl font-semibold tracking-tight">{m.name}</h2>
        <span className={`text-xs ${st.tone}`}>{st.label}</span>
      </div>
      <p className="mt-1.5 text-[15px] text-soft">{m.description}</p>
      {m.request && <p className="mt-1 text-xs text-mute">Requested: “{m.request}”</p>}

      <div className="mt-5 flex flex-wrap items-center gap-2">
        {m.status === "draft" && <Pill primary disabled={busy || (needsDeps && !okDeps)} onClick={() => act(() => api.approveTool(name, okDeps), "Approved and enabled.")}>{busy ? "Working…" : "Approve and enable"}</Pill>}
        {m.status === "verification_candidate" && <Pill primary disabled={busy || (!m.deps_installed && !okDeps)} onClick={() => act(() => api.verifyToolCandidate(name, m.dependencies), "Candidate status updated; review the verification result below.")}>{busy ? "Installing and testing…" : m.deps_installed ? "Run verification again" : "Approve packages and verify"}</Pill>}
        {m.status === "approved" && <Pill disabled={busy} onClick={() => act(() => api.setToolEnabled(name, !m.enabled))}>{m.enabled ? "Disable" : "Enable"}</Pill>}
        {m.status !== "verification_candidate" && <Pill disabled={busy} onClick={() => act(() => api.testTool(name).then((r) => setNotice(`${r.passed}/${r.total} tests passed`)))}>Re-run tests</Pill>}
        {confirmDelete ? (
          <span className="flex items-center gap-2 text-sm"><span className="text-soft">Delete this tool and its history?</span>
            <Pill danger disabled={busy} onClick={() => act(async () => { await api.deleteTool(name); onDeleted(); })}>Delete</Pill>
            <Pill onClick={() => setConfirmDelete(false)}>Cancel</Pill></span>
        ) : <Pill danger onClick={() => setConfirmDelete(true)}>Delete</Pill>}
      </div>
      {needsDeps && m.status === "draft" && (
        <label className="mt-4 flex items-start gap-2 rounded-2xl bg-surface p-4 text-sm">
          <input type="checkbox" className="mt-1" checked={okDeps} onChange={(e) => setOkDeps(e.target.checked)} />
          <span>Install <span className="text-white">{m.dependencies.join(", ")}</span> from PyPI (prebuilt packages only) for this tool. They are installed into the tool's own folder and the tests run afterwards.</span>
        </label>
      )}
      {m.status === "verification_candidate" && (
        <div className="mt-4 rounded-2xl bg-surface p-4 text-sm">
          <h3 className="font-medium text-white">Package approval and verification</h3>
          <p className="mt-1 text-soft">Requested packages: <span className="text-white">{m.dependencies.map((p) => `${p}${p.includes("==") ? "" : " (latest compatible; unpinned)"}`).join(", ") || "none"}</span></p>
          {m.test_plan && <div className="mt-3"><p className="text-soft">Test plan</p><pre className="code-literal mt-1 max-h-48 overflow-auto rounded-lg bg-raised p-3 text-xs">{JSON.stringify(m.test_plan, null, 2)}</pre></div>}
          {m.verification_error && <p className="mt-3 text-bad" role="alert">{m.verification_error}</p>}
          {m.verification_report && <ul className="mt-3 space-y-2" aria-label="Verification results">{m.verification_report.results.map((r, i) => (
            <li key={i} className="rounded-lg bg-raised p-3 text-xs">
              <p className={r.passed ? "text-ok" : "text-bad"}>{r.passed ? "Passed" : "Failed"} · {r.kind ?? "test"} · {r.description}</p>
              <p className="mt-1 text-mute">Expected: {JSON.stringify(r.expected)} · Actual: {JSON.stringify(r.actual)}</p>
              {!r.passed && r.error && <p className="mt-1 text-bad">Reason: {r.error}</p>}
            </li>
          ))}</ul>}
          {!m.deps_installed && <label className="mt-3 flex items-start gap-2 text-soft">
            <input type="checkbox" className="mt-1" checked={okDeps} onChange={(e) => setOkDeps(e.target.checked)} />
            <span>I approve installing these exact packages into this candidate's isolated folder. ForgeAI will run the complete test suite afterward; passing tests create a draft only.</span>
          </label>}
          {m.tests_passed === false && <p className="mt-3 text-warn">Verification failed. ForgeAI tried automatic repairs using these failure details. The candidate remains saved and is not approved or runnable; retry verification to start another repair attempt.</p>}
        </div>
      )}
      {notice && <p className="mt-3 text-sm text-ok" role="status">{notice}</p>}
      {err && <p className="mt-3 text-sm text-bad" role="alert">{err}</p>}

      <Section title="Safety">
        <div className="rounded-2xl bg-surface p-5 text-sm">
          <p className="text-soft">{m.findings.some((f) => f.severity === "block") ? "Blocking issues found." : "Passed the safety scan: no files, network, processes or dynamic code."}</p>
          {warns.map((f, i) => <p key={i} className="mt-1.5 text-xs text-warn">{f.message}{f.line ? ` (line ${f.line})` : ""}</p>)}
          <p className="mt-3 text-xs text-mute">Tools run in a separate process with a time limit, an empty scratch folder and a blocked network. This reduces risk but is not a full sandbox, so read the code below before approving.</p>
        </div>
      </Section>

      {m.status === "approved" && m.enabled && <Section title="Run"><RunForm tool={m} onDone={() => { void reload(); }} /></Section>}

      <Section title={`Tests ${m.tests_passed === true ? "· passing" : m.tests_passed === false ? "· failing" : "· not run yet"}`}><Tests tests={d.tests} last={lastTests} /></Section>
      <Section title="Parameters">
        <ul className="rounded-2xl bg-surface px-5 py-2">
          {m.params.map((p) => <li key={p.name} className="py-2 text-sm">{p.name} <span className="text-mute">· {p.type}{p.required ? "" : ", optional"}{p.description ? ` · ${p.description}` : ""}</span></li>)}
          {m.params.length === 0 && <li className="py-2 text-sm text-mute">None</li>}
        </ul>
      </Section>
      <Section title="Source"><Markdown text={fenced(d.source, "python")} /></Section>
      <Section title="History">
        <ul className="rounded-2xl bg-surface px-5 py-2">
          {d.history.map((h: HistoryEntry, i) => (
            <li key={i} className="flex items-baseline justify-between gap-4 py-2 text-[13px]">
              <span className={h.ok ? "text-soft" : "text-bad"}>{h.kind}{h.source ? ` (${h.source})` : ""} · {h.summary}</span><span className="shrink-0 text-xs text-mute">{when(h.ts)}</span>
            </li>
          ))}
          {d.history.length === 0 && <li className="py-2 text-sm text-mute">Nothing yet.</li>}
        </ul>
      </Section>
    </div>
  );
}

function BuiltinDetail({ t }: { t: BuiltinTool }) {
  return (
    <div>
      <h2 className="font-display text-xl font-semibold tracking-tight">{t.name}</h2>
      <p className="mt-1.5 text-[15px] text-soft">{t.description}</p>
      <p className="mt-1 text-xs text-mute">Built in · {t.risk === "read" ? "read-only, confined to the workspace folder" : t.risk}</p>
      <Section title="Parameters"><ul className="rounded-2xl bg-surface px-5 py-2">
        {Object.entries(t.params).map(([k, v]) => <li key={k} className="py-2 text-sm">{k} <span className="text-mute">· {v}</span></li>)}
      </ul></Section>
    </div>
  );
}

export default function Tools() {
  const { focusTool, clearToolFocus: clearFocus } = useNav();
  const [list, setList] = useState<{ builtin: BuiltinTool[]; tools: ToolManifest[] } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [sel, setSel] = useState<Selection>(null);

  const refresh = useCallback(() => { api.tools().then((r) => { setList(r); setError(null); }).catch((e) => setError((e as Error).message)); }, []);
  useEffect(refresh, [refresh]);
  useEffect(() => { if (focusTool) { setSel({ kind: "user", name: focusTool }); clearFocus(); refresh(); } }, [focusTool, clearFocus, refresh]);

  const row = (key: string, label: string, sub: string, tone: string, active: boolean, onClick: () => void) => (
    <button key={key} type="button" onClick={onClick} aria-current={active ? "true" : undefined}
      className={`flex w-full items-center justify-between gap-3 rounded-lg px-3 py-2 text-left transition-colors hover:bg-surface ${active ? "bg-surface text-white" : "text-soft"}`}>
      <span className="min-w-0 truncate text-sm">{label}</span><span className={`shrink-0 text-xs ${tone}`}>{sub}</span>
    </button>
  );

  return (
    <div className="mx-auto w-full max-w-[1100px] px-8 py-10">
      <h2 className="font-display text-2xl font-semibold tracking-tight">Tools</h2>
      <p className="mb-8 mt-1 text-sm text-mute">Reusable tools ForgeAI can use. Ask in chat, for example “Create a tool that converts CSV text to JSON”. New tools start as drafts and need your approval.</p>
      {error && <p className="mb-4 text-sm text-bad" role="alert">{error}</p>}
      <div className="grid grid-cols-1 gap-8 md:grid-cols-[300px_1fr]">
        <div>
          <h3 className="mb-2 px-3 text-xs text-mute">Your tools</h3>
          {list && list.tools.length === 0 && <p className="px-3 pb-2 text-sm text-mute">None yet.</p>}
          {list?.tools.map((m) => { const s = STATUS[statusOf(m)]; return row(m.name, m.name, s.label, s.tone, sel?.kind === "user" && sel.name === m.name, () => setSel({ kind: "user", name: m.name })); })}
          <h3 className="mb-2 mt-6 px-3 text-xs text-mute">Built in</h3>
          {list?.builtin.map((t) => row(t.name, t.name, "read-only", "text-mute", sel?.kind === "builtin" && sel.name === t.name, () => setSel({ kind: "builtin", name: t.name })))}
        </div>
        <div className="min-w-0">
          {!sel && <div className="rounded-2xl bg-surface p-6 text-[15px] text-soft">Select a tool to see its code, tests, history and, once approved, run it.</div>}
          {sel?.kind === "user" && <UserToolDetail key={sel.name} name={sel.name} onChanged={refresh} onDeleted={() => { setSel(null); refresh(); }} />}
          {sel?.kind === "builtin" && list && (() => { const t = list.builtin.find((b) => b.name === sel.name); return t ? <BuiltinDetail t={t} /> : null; })()}
        </div>
      </div>
    </div>
  );
}
