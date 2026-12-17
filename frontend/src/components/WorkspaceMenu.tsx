import { useCallback, useEffect, useRef, useState } from "react";
import { ArrowUp, ChevronDown, File as FileIcon, Folder } from "lucide-react";
import { api, type WorkspaceEntry, type WorkspaceChange, type WorkspaceExecution } from "../lib/api";
import { baseName } from "../lib/format";
import { useHealth } from "../lib/health";

const fmtSize = (n: number | null) => (n == null ? "" : n < 1024 ? `${n} B` : n < 1048576 ? `${(n / 1024).toFixed(1)} KB` : `${(n / 1048576).toFixed(1)} MB`);

/** Top-bar workspace control: opens a read-only view of the files ForgeAI can see. */
export default function WorkspaceMenu() {
  const { health } = useHealth();
  const [open, setOpen] = useState(false);
  const [path, setPath] = useState(".");
  const [entries, setEntries] = useState<WorkspaceEntry[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [proposals, setProposals] = useState<WorkspaceChange[]>([]);
  const [executions, setExecutions] = useState<WorkspaceExecution[]>([]);
  const [changeBusy, setChangeBusy] = useState<string | null>(null);
  const [changeError, setChangeError] = useState<string | null>(null);
  const loadChanges = useCallback(() => {
    api.workspaceChanges().then((r) => setProposals(r.proposals)).catch((e) => setChangeError(String(e.message ?? e)));
    api.workspaceExecutions().then((r) => setExecutions(r.executions)).catch((e) => setChangeError(String(e.message ?? e)));
  }, []);
  const ref = useRef<HTMLDivElement>(null);

  const load = useCallback((p: string) => {
    api.workspace(p).then((r) => { setEntries(r.entries); setPath(p); setError(null); }).catch((e) => setError(String(e.message ?? e)));
  }, []);

  useEffect(() => { if (open) { load(path); loadChanges(); } }, [open, loadChanges]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => { if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false); };
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => { document.removeEventListener("mousedown", onDown); document.removeEventListener("keydown", onKey); };
  }, [open]);

  if (!health) return null;
  const up = path === "." ? null : path.includes("/") ? path.slice(0, path.lastIndexOf("/")) : ".";
  const join = (name: string) => (path === "." ? name : `${path}/${name}`);

  return (
    <div ref={ref} className="relative flex h-full items-stretch">
      <button type="button" onClick={() => setOpen((o) => !o)} aria-expanded={open} aria-haspopup="dialog"
        className="flex h-full items-center gap-2 border-l border-rule px-5 text-[13px] text-soft transition-colors hover:text-white" /* taste-skill-ignore: ruled T-frame shell */>
        <Folder size={15} strokeWidth={1.6} aria-hidden />
        <span className="max-w-[160px] truncate">{baseName(health.workspace)}</span>
        <ChevronDown size={14} strokeWidth={1.6} aria-hidden />
      </button>
      {open && (
        <div role="dialog" aria-label="Workspace files" className="absolute right-3 top-[60px] z-20 w-[360px] rounded-2xl bg-raised p-2">
          <div className="flex items-center gap-1 px-2 pb-2 pt-1 text-xs text-mute">
            {up !== null && (
              <button type="button" onClick={() => load(up)} aria-label="Up one folder" className="flex h-6 w-6 items-center justify-center rounded-md hover:bg-surface hover:text-white"><ArrowUp size={14} /></button>
            )}
            <span className="truncate">{path === "." ? "Workspace" : `Workspace / ${path.replaceAll("/", " / ")}`}</span>
          </div>
          <ul className="max-h-[300px] overflow-y-auto">
            {entries.map((e) => (
              <li key={e.name}>
                {e.kind === "dir" ? (
                  <button type="button" onClick={() => load(join(e.name))} className="flex h-8 w-full items-center gap-2.5 rounded-lg px-2 text-left text-[13.5px] hover:bg-surface">
                    <Folder size={15} strokeWidth={1.6} className="shrink-0 text-mute" aria-hidden /><span className="truncate">{e.name}</span>
                  </button>
                ) : (
                  <div className="flex h-8 items-center gap-2.5 px-2 text-[13.5px] text-soft">
                    <FileIcon size={15} strokeWidth={1.6} className="shrink-0 text-mute" aria-hidden />
                    <span className="min-w-0 flex-1 truncate">{e.name}</span><span className="shrink-0 text-xs text-mute">{fmtSize(e.size)}</span>
                  </div>
                )}
              </li>
            ))}
          </ul>
          {error && <p className="px-2 py-2 text-sm text-warn" role="alert">{error}</p>}
          {!error && entries.length === 0 && <p className="px-2 py-3 text-sm text-mute">This folder is empty.</p>}
          <div className="mt-3 border-t border-rule px-2 pt-3">
            <div className="mb-2 flex items-center justify-between"><p className="text-xs font-medium text-soft">Workspace change proposals</p><button type="button" onClick={loadChanges} className="text-xs text-mute hover:text-white">Refresh</button></div>
            {changeError && <p className="mb-2 text-xs text-bad" role="alert">{changeError}</p>}
            {proposals.filter((p) => p.status === "pending").length === 0 && <p className="py-2 text-xs text-mute">No pending proposals.</p>}
            <ul className="max-h-[220px] space-y-2 overflow-y-auto">
              {proposals.filter((p) => p.status === "pending").map((p) => <li key={p.id} className="rounded-lg bg-surface p-2">
                <p className="truncate text-xs text-white">{p.operation}: {p.path}</p>
                <pre className="mt-1 max-h-16 overflow-auto whitespace-pre-wrap break-all text-[10px] text-mute">{p.content_preview}</pre>
                <div className="mt-2 flex gap-2"><button type="button" disabled={!!changeBusy} onClick={async () => { setChangeBusy(p.id); setChangeError(null); try { await api.approveWorkspaceChange(p.id); loadChanges(); load(path); } catch (e) { setChangeError((e as Error).message); } finally { setChangeBusy(null); } }} className="rounded-md bg-white px-2 py-1 text-xs text-black disabled:opacity-50">{changeBusy === p.id ? "Working…" : "Approve"}</button>
                <button type="button" disabled={!!changeBusy} onClick={async () => { setChangeBusy(p.id); setChangeError(null); try { await api.rejectWorkspaceChange(p.id); loadChanges(); } catch (e) { setChangeError((e as Error).message); } finally { setChangeBusy(null); } }} className="rounded-md px-2 py-1 text-xs text-mute hover:text-white disabled:opacity-50">Reject</button></div>
              </li>)}
            </ul>
          </div>
          <div className="mt-3 border-t border-rule px-2 pt-3">
            <div className="mb-2 flex items-center justify-between"><p className="text-xs font-medium text-soft">Workspace execution proposals</p><button type="button" onClick={loadChanges} className="text-xs text-mute hover:text-white">Refresh</button></div>
            {executions.filter((e) => e.status === "pending").length === 0 && <p className="py-2 text-xs text-mute">No pending execution proposals.</p>}
            <ul className="max-h-[240px] space-y-2 overflow-y-auto">
              {executions.filter((e) => e.status === "pending").map((e) => <li key={e.id} className="rounded-lg bg-surface p-2">
                <p className="truncate text-xs text-white">Run Python: {e.path}</p>
                <p className="mt-1 break-all text-[10px] text-mute">ID: {e.id}</p>
                <div className="mt-2 flex gap-2">
                  <button type="button" disabled={!!changeBusy} onClick={async () => { setChangeBusy(e.id); setChangeError(null); try { await api.approveWorkspaceExecution(e.id); loadChanges(); } catch (err) { setChangeError((err as Error).message); } finally { setChangeBusy(null); } }} className="rounded-md bg-white px-2 py-1 text-xs text-black disabled:opacity-50">{changeBusy === e.id ? "Running…" : "Approve & run"}</button>
                  <button type="button" disabled={!!changeBusy} onClick={async () => { setChangeBusy(e.id); setChangeError(null); try { await api.rejectWorkspaceExecution(e.id); loadChanges(); } catch (err) { setChangeError((err as Error).message); } finally { setChangeBusy(null); } }} className="rounded-md px-2 py-1 text-xs text-mute hover:text-white disabled:opacity-50">Reject</button>
                </div>
              </li>)}
            </ul>
            <div className="mt-2 space-y-2">
              {executions.filter((e) => e.status === "completed" || e.status === "rejected").slice(0, 3).map((e) => <div key={e.id} className="rounded-lg bg-surface p-2">
                <p className="truncate text-xs text-white">{e.status === "rejected" ? "Rejected" : e.result?.ok ? "Execution succeeded" : "Execution failed"}: {e.path}</p>
                {e.result && <pre className="mt-1 max-h-24 overflow-auto whitespace-pre-wrap break-all text-[10px] text-mute">{e.result.output || e.result.error || `Exit code: ${e.result.exit_code}`}</pre>}
              </div>)}
            </div>
          </div>
          <p className="mt-2 px-2 pb-1 pt-2 text-xs text-mute">Workspace changes and Python execution require their respective permissions. Every proposal needs your explicit approval. Python execution is restricted, not a hardened OS sandbox.</p>
        </div>
      )}
    </div>
  );
}
