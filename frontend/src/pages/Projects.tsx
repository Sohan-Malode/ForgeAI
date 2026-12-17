import { useCallback, useEffect, useState } from "react";
import { Check, Minus, X } from "lucide-react";
import { api, type HistoryEntry, type ProjectCheck, type ProjectDetail, type ProjectEval, type ProjectManifest, type ProjectRun, type ProjectTests } from "../lib/api";
import { useHealth } from "../lib/health";
import { useNav } from "../lib/nav";
import Markdown from "../components/Markdown";
import { Pill, Section, fenced } from "../components/ui";

const STATUS: Record<string, { label: string; tone: string }> = {
  passing: { label: "Checks passing", tone: "text-ok" }, failing: { label: "Has problems", tone: "text-bad" }, unchecked: { label: "Not checked", tone: "text-mute" },
};
const LANG: Record<string, string> = { py: "python", js: "javascript", mjs: "javascript", css: "css", html: "html", json: "json", md: "markdown", svg: "xml" };
const kb = (n: number) => (n < 1024 ? `${n} B` : `${(n / 1024).toFixed(1)} KB`);
const when = (iso: string) => { const d = new Date(iso); return isNaN(+d) ? iso : d.toLocaleString(); };

function FileViewer({ name, path }: { name: string; path: string }) {
  const [text, setText] = useState<{ content: string; truncated: boolean } | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    let alive = true;
    setText(null); setErr(null);
    api.projectFile(name, path).then((r) => { if (alive) setText(r); }).catch((e) => { if (alive) setErr((e as Error).message); });
    return () => { alive = false; };
  }, [name, path]);
  if (err) return <p className="text-sm text-bad" role="alert">{err}</p>;
  if (!text) return <p className="text-sm text-mute">Loading…</p>;
  const ext = path.split(".").pop() ?? "";
  return <div><Markdown text={fenced(text.content, LANG[ext] ?? "")} />{text.truncated && <p className="text-xs text-mute">Showing the first 200 KB.</p>}</div>;
}

function Results({ checks, tests }: { checks: ProjectCheck[]; tests: ProjectTests | null }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="rounded-2xl bg-surface px-5 py-2">
      {checks.map((c, i) => (
        <div key={i} className="py-2 text-sm">
          <p className="flex items-center gap-2">
            {c.ok ? (c.warn ? <Minus size={15} className="text-warn" aria-label="Warning" /> : <Check size={15} className="text-ok" aria-label="Passed" />) : <X size={15} className="text-bad" aria-label="Failed" />}
            {c.name}
          </p>
          {c.detail && <p className={`ml-6 mt-0.5 text-xs ${c.ok ? "text-mute" : "text-bad"}`}>{c.detail}</p>}
        </div>
      ))}
      {tests && (
        <div className="py-2 text-sm">
          <p className="flex items-center gap-2">
            {tests.exit_code === 0 && tests.count > 0 ? <Check size={15} className="text-ok" aria-label="Passed" /> : <X size={15} className="text-bad" aria-label="Failed" />}
            Unit tests: {tests.count} run{tests.timed_out ? ", timed out" : tests.exit_code === 0 ? ", all passed" : ", failed"} · {(tests.duration_ms / 1000).toFixed(1)}s
            <button type="button" onClick={() => setOpen((o) => !o)} aria-expanded={open} className="ml-auto rounded-md px-2 py-0.5 text-xs text-mute hover:bg-raised hover:text-white">{open ? "Hide output" : "Output"}</button>
          </p>
          {open && <pre className="code-literal mt-2 max-h-64 overflow-auto rounded-lg bg-raised p-3 text-xs">{tests.output}</pre>}
        </div>
      )}
      {checks.length === 0 && !tests && <p className="py-2 text-sm text-mute">No results yet. Run the tests.</p>}
    </div>
  );
}

function ProgramRunner({ name, onDone }: { name: string; onDone: () => void }) {
  const [args, setArgs] = useState("");
  const [stdin, setStdin] = useState("");
  const [busy, setBusy] = useState(false);
  const [res, setRes] = useState<ProjectRun | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const run = async () => {
    setBusy(true); setErr(null); setRes(null);
    try { setRes(await api.runProject(name, args.trim() ? args.trim().split(/\s+/) : [], stdin)); onDone(); } catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  };
  const cls = "w-full rounded-lg bg-raised px-3 py-2 text-sm placeholder:text-mute focus:outline-none";
  return (
    <div className="rounded-2xl bg-surface p-5">
      <label htmlFor="run-args" className="mb-1.5 block text-[13px] text-soft">Arguments <span className="text-mute">· separated by spaces</span></label>
      <input id="run-args" className={cls} value={args} onChange={(e) => setArgs(e.target.value)} />
      <label htmlFor="run-stdin" className="mb-1.5 mt-4 block text-[13px] text-soft">Input <span className="text-mute">· what the program reads from the keyboard</span></label>
      <textarea id="run-stdin" rows={2} className={cls} value={stdin} onChange={(e) => setStdin(e.target.value)} />
      <div className="mt-4"><Pill primary onClick={run} disabled={busy}>{busy ? "Running…" : "Run in sandbox"}</Pill></div>
      <p className="mt-2 text-xs text-mute">The program cannot use the network or start processes, and can only write inside its own project folder.</p>
      {err && <p className="mt-3 text-sm text-bad" role="alert">{err}</p>}
      {res && (
        <div className="mt-4">
          <p className={`text-xs ${res.ok ? "text-ok" : "text-bad"}`}>{res.timed_out ? "Stopped at the time limit" : `Exit code ${res.exit_code}`} · {(res.duration_ms / 1000).toFixed(1)}s</p>
          <pre className="code-literal mt-2 max-h-72 overflow-auto rounded-lg bg-raised p-3 text-xs">{res.output || "(no output)"}</pre>
        </div>
      )}
    </div>
  );
}

function ProjectDetailView({ name, onChanged, onDeleted }: { name: string; onChanged: () => void; onDeleted: () => void }) {
  const { health } = useHealth();
  const [d, setD] = useState<ProjectDetail | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [file, setFile] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);
  const [lastEval, setLastEval] = useState<Pick<ProjectEval, "checks" | "tests"> | null>(null);

  const reload = useCallback(async () => {
    try {
      const x = await api.project(name);
      setD(x); setErr(null);
      const t = x.history.find((h) => h.kind === "test")?.details as { checks?: ProjectCheck[]; tests?: ProjectTests | null } | undefined;
      setLastEval(t?.checks ? { checks: t.checks, tests: t.tests ?? null } : null);
    } catch (e) { setErr((e as Error).message); }
  }, [name]);
  useEffect(() => { setD(null); setNotice(null); setConfirmDelete(false); setFile(null); void reload(); }, [reload]);

  if (!d) return <p className={`text-sm ${err ? "text-bad" : "text-mute"}`}>{err ?? "Loading…"}</p>;
  const m: ProjectManifest = d.manifest;
  const st = STATUS[m.status] ?? STATUS.unchecked;
  const test = async () => {
    setBusy(true); setNotice(null); setErr(null);
    try { const r = await api.testProject(name); setNotice(r.ok ? "All checks passed." : `Problems found: ${r.problems.join("; ").slice(0, 300)}`); await reload(); onChanged(); }
    catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  };
  const previewUrl = `/api/projects/${name}/preview/`;
  return (
    <div>
      <div className="flex items-baseline gap-3">
        <h2 className="font-display text-xl font-semibold tracking-tight">{m.name}</h2>
        <span className="text-xs text-mute">{m.kind === "web" ? "Website" : "Python program"}</span><span className={`text-xs ${st.tone}`}>{st.label}</span>
      </div>
      <p className="mt-1.5 text-[15px] text-soft">{m.description}</p>
      {m.request && <p className="mt-1 text-xs text-mute">Requested: “{m.request}”</p>}
      <p className="mt-1 break-all text-xs text-mute">Folder: {health ? `${health.workspace}\\projects\\${m.name}` : `workspace/projects/${m.name}`}</p>

      <div className="mt-5 flex flex-wrap items-center gap-2">
        <Pill primary disabled={busy} onClick={test}>{busy ? "Checking…" : "Run tests"}</Pill>
        {m.kind === "web" && <a href={previewUrl} target="_blank" rel="noopener noreferrer" className="flex h-9 items-center rounded-full bg-raised px-4 text-sm font-medium hover:bg-[#23272e]">Open preview in a new tab</a>}
        <a href={`/api/projects/${name}/zip`} className="flex h-9 items-center rounded-full bg-raised px-4 text-sm font-medium hover:bg-[#23272e]">Download .zip</a>
        {confirmDelete ? (
          <span className="flex items-center gap-2 text-sm"><span className="text-soft">Delete this project and all its files?</span>
            <Pill danger disabled={busy} onClick={async () => { setBusy(true); try { await api.deleteProject(name); onDeleted(); } catch (e) { setErr((e as Error).message); setBusy(false); } }}>Delete</Pill>
            <Pill onClick={() => setConfirmDelete(false)}>Cancel</Pill></span>
        ) : <Pill danger onClick={() => setConfirmDelete(true)}>Delete</Pill>}
      </div>
      {notice && <p className="mt-3 text-sm text-soft" role="status">{notice}</p>}
      {err && <p className="mt-3 text-sm text-bad" role="alert">{err}</p>}

      {m.kind === "web" && (
        <Section title="Preview">
          <div className="overflow-hidden rounded-2xl bg-white">
            <iframe key={reloadKey} title={`Preview of ${m.name}`} src={previewUrl} sandbox="allow-scripts allow-forms allow-modals" className="h-[460px] w-full border-0 bg-white" />
          </div>
          <div className="mt-2 flex items-center justify-between gap-4 text-xs text-mute">
            <span>Runs isolated: no network, and anything the page saves resets when it reloads.</span>
            <button type="button" onClick={() => setReloadKey((k) => k + 1)} className="shrink-0 rounded-md px-2 py-1 hover:bg-raised hover:text-white">Reload</button>
          </div>
        </Section>
      )}
      {m.kind === "python" && <Section title="Run"><ProgramRunner name={name} onDone={() => { void reload(); }} /></Section>}

      <Section title="Checks and tests"><Results checks={lastEval?.checks ?? []} tests={lastEval?.tests ?? null} /></Section>

      <Section title={`Files · ${m.files.length}`}>
        <ul className="rounded-2xl bg-surface px-2 py-2">
          {m.files.map((f) => (
            <li key={f.path}>
              <button type="button" onClick={() => setFile(file === f.path ? null : f.path)} aria-expanded={file === f.path}
                className={`flex w-full items-baseline justify-between gap-4 rounded-lg px-3 py-2 text-left text-sm transition-colors hover:bg-raised ${file === f.path ? "bg-raised text-white" : "text-soft"}`}>
                <span className="min-w-0 truncate">{f.path}{f.purpose ? <span className="ml-2 text-xs text-mute">{f.purpose}</span> : null}</span>
                <span className="shrink-0 text-xs text-mute">{kb(f.size)}</span>
              </button>
              {file === f.path && <div className="px-3 pb-3 pt-1"><FileViewer name={name} path={f.path} /></div>}
            </li>
          ))}
          {m.files.length === 0 && <li className="px-3 py-2 text-sm text-mute">No files.</li>}
        </ul>
      </Section>

      <Section title="History">
        <ul className="rounded-2xl bg-surface px-5 py-2">
          {d.history.map((h: HistoryEntry, i) => (
            <li key={i} className="flex items-baseline justify-between gap-4 py-2 text-[13px]">
              <span className={h.ok ? "text-soft" : "text-bad"}>{h.kind} · {h.summary}</span><span className="shrink-0 text-xs text-mute">{when(h.ts)}</span>
            </li>
          ))}
          {d.history.length === 0 && <li className="py-2 text-sm text-mute">Nothing yet.</li>}
        </ul>
      </Section>
    </div>
  );
}

export default function Projects() {
  const { focusProject, clearProjectFocus } = useNav();
  const [list, setList] = useState<ProjectManifest[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [sel, setSel] = useState<string | null>(null);
  const refresh = useCallback(() => { api.projects().then((r) => { setList(r); setError(null); }).catch((e) => setError((e as Error).message)); }, []);
  useEffect(refresh, [refresh]);
  useEffect(() => { if (focusProject) { setSel(focusProject); clearProjectFocus(); refresh(); } }, [focusProject, clearProjectFocus, refresh]);

  return (
    <div className="mx-auto w-full max-w-[1100px] px-8 py-10">
      <h2 className="font-display text-2xl font-semibold tracking-tight">Projects</h2>
      <p className="mb-8 mt-1 text-sm text-mute">Ask in chat, for example “Build a landing page for a bakery” or “Create a Python program that converts temperatures”. Each project gets its own folder in your workspace.</p>
      {error && <p className="mb-4 text-sm text-bad" role="alert">{error}</p>}
      <div className="grid grid-cols-1 gap-8 md:grid-cols-[300px_1fr]">
        <div>
          {list && list.length === 0 && <p className="px-3 text-sm text-mute">No projects yet.</p>}
          {list?.map((p) => {
            const s = STATUS[p.status] ?? STATUS.unchecked;
            return (
              <button key={p.name} type="button" onClick={() => setSel(p.name)} aria-current={sel === p.name ? "true" : undefined}
                className={`flex w-full items-center justify-between gap-3 rounded-lg px-3 py-2 text-left transition-colors hover:bg-surface ${sel === p.name ? "bg-surface text-white" : "text-soft"}`}>
                <span className="min-w-0 truncate text-sm">{p.name}</span><span className={`shrink-0 text-xs ${s.tone}`}>{p.kind === "web" ? "web" : "python"}</span>
              </button>
            );
          })}
        </div>
        <div className="min-w-0">
          {!sel && <div className="rounded-2xl bg-surface p-6 text-[15px] text-soft">Select a project to see its files, check results and history{list && list.length > 0 ? "" : ", or ask ForgeAI in chat to build one"}.</div>}
          {sel && <ProjectDetailView key={sel} name={sel} onChanged={refresh} onDeleted={() => { setSel(null); refresh(); }} />}
        </div>
      </div>
    </div>
  );
}
