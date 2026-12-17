import { useCallback, useEffect, useState, type ReactNode } from "react";
import { api, type AuditEntry, type MemoryNote, type SettingField, type SettingsPayload, type StorageInfo } from "../lib/api";
import { formatGB } from "../lib/format";
import { useChat } from "../lib/chat";
import { useHealth } from "../lib/health";
import { useMotion, type MotionLevel } from "../lib/motion";
import { Pill, Segmented, Toggle } from "../components/ui";

function Block({ title, hint, children }: { title: string; hint: string; children: ReactNode }) {
  return (
    <section className="grid grid-cols-1 gap-4 py-8 first:pt-0 md:grid-cols-[260px_1fr] md:gap-10">
      <div><h3 className="text-base font-medium">{title}</h3><p className="mt-1 text-sm text-mute">{hint}</p></div>
      <div className="min-w-0 rounded-2xl bg-surface px-5 py-2">{children}</div>
    </section>
  );
}
const Row = ({ k, v }: { k: string; v: string }) => (
  <div className="flex items-baseline justify-between gap-6 py-3">
    <span className="shrink-0 text-sm text-mute">{k}</span>
    <span className="min-w-0 truncate text-right text-[13px]" title={v}>{v}</span>
  </div>
);
const size = (n: number) => (n < 1024 ? `${n} B` : n < 1048576 ? `${(n / 1024).toFixed(1)} KB` : n < 1073741824 ? `${(n / 1048576).toFixed(1)} MB` : `${(n / 1073741824).toFixed(2)} GB`);
const when = (iso: string) => { const d = new Date(iso); return isNaN(+d) ? iso : d.toLocaleString(); };

/** One editable setting. Saves only when changed; the server's explanation is shown if it refuses. */
function FieldEditor({ f, options, onSave }: { f: SettingField; options?: string[]; onSave: (key: string, value: string | number | null) => Promise<void> }) {
  const [draft, setDraft] = useState(String(f.value));
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => setDraft(String(f.value)), [f.value]);
  const parsed = f.type === "int" ? Number(draft) : draft;
  const changed = draft !== String(f.value);
  const save = async (v: string | number | null) => { setBusy(true); setErr(null); try { await onSave(f.key, v); } catch (e) { setErr((e as Error).message); } finally { setBusy(false); } };
  const cls = "h-9 w-full rounded-lg bg-raised px-3 text-sm focus:outline-none";
  return (
    <div className="py-3">
      <label htmlFor={`f-${f.key}`} className="mb-1.5 block text-sm">{f.label}</label>
      <div className="flex items-center gap-2">
        {options ? (
          <select id={`f-${f.key}`} className={cls} value={draft} onChange={(e) => setDraft(e.target.value)}>
            {[...new Set([draft, ...options])].map((o) => <option key={o} value={o}>{o}</option>)}
          </select>
        ) : (
          <input id={`f-${f.key}`} className={cls} inputMode={f.type === "int" ? "numeric" : "text"} value={draft} onChange={(e) => setDraft(e.target.value)} />
        )}
        {changed && <Pill primary disabled={busy || (f.type === "int" && Number.isNaN(parsed))} onClick={() => save(parsed)}>{busy ? "Saving…" : "Save"}</Pill>}
      </div>
      <p className="mt-1.5 text-xs text-mute">{f.help}{f.type === "int" ? ` (${f.min}\u2013${f.max})` : ""}</p>
      {f.value !== f.default && !changed && <button type="button" onClick={() => save(null)} className="mt-1 text-xs text-soft underline-offset-2 hover:text-white hover:underline">Reset to default ({String(f.default)})</button>}
      {err && <p className="mt-1.5 text-sm text-bad" role="alert">{err}</p>}
    </div>
  );
}

function ConfirmButton({ label, confirmLabel, onConfirm, disabled }: { label: string; confirmLabel: string; onConfirm: () => Promise<void> | void; disabled?: boolean }) {
  const [asking, setAsking] = useState(false);
  const [busy, setBusy] = useState(false);
  if (!asking) return <Pill danger disabled={disabled} onClick={() => setAsking(true)}>{label}</Pill>;
  return (
    <span className="flex items-center gap-2 text-sm"><span className="text-soft">Are you sure?</span>
      <Pill danger disabled={busy} onClick={async () => { setBusy(true); try { await onConfirm(); } finally { setBusy(false); setAsking(false); } }}>{confirmLabel}</Pill>
      <Pill onClick={() => setAsking(false)}>Cancel</Pill></span>
  );
}

export default function Settings() {
  const { health, error, models, modelError } = useHealth();
  const { level, setLevel, systemReduced } = useMotion();
  const { reset } = useChat();
  const [cfg, setCfg] = useState<SettingsPayload | null>(null);
  const [cfgErr, setCfgErr] = useState<string | null>(null);
  const [notes, setNotes] = useState<MemoryNote[]>([]);
  const [noteDraft, setNoteDraft] = useState("");
  const [noteErr, setNoteErr] = useState<string | null>(null);
  const [storage, setStorage] = useState<StorageInfo | null>(null);
  const [audit, setAudit] = useState<AuditEntry[]>([]);
  const [msg, setMsg] = useState<string | null>(null);

  const loadAll = useCallback(() => {
    api.settings().then((c) => { setCfg(c); setCfgErr(null); }).catch((e) => setCfgErr((e as Error).message));
    api.memory().then(setNotes).catch(() => {});
    api.storage().then(setStorage).catch(() => {});
    api.audit(50).then(setAudit).catch(() => {});
  }, []);
  useEffect(loadAll, [loadAll]);

  const saveValue = async (key: string, value: string | number | null) => { setCfg(await api.updateSettings({ values: { [key]: value } })); setMsg("Saved."); api.audit(50).then(setAudit).catch(() => {}); };
  const savePermission = async (key: string, value: boolean) => { try { setCfg(await api.updateSettings({ permissions: { [key]: value } })); setMsg("Saved."); api.audit(50).then(setAudit).catch(() => {}); } catch (e) { setMsg((e as Error).message); } };
  const field = (key: string) => cfg?.fields.find((f) => f.key === key);
  const addNote = async () => { setNoteErr(null); try { await api.addMemory(noteDraft); setNoteDraft(""); setNotes(await api.memory()); } catch (e) { setNoteErr((e as Error).message); } };

  return (
    <div className="mx-auto w-full max-w-[1000px] px-8 py-10">
      <h2 className="font-display text-2xl font-semibold tracking-tight">Settings</h2>
      <p className="mb-8 mt-1 text-sm text-mute">Changes apply immediately and are kept between sessions.</p>
      {cfgErr && <p className="mb-4 text-sm text-bad" role="alert">{cfgErr}</p>}
      {msg && <p className="mb-4 text-sm text-soft" role="status">{msg}</p>}

      <Block title="Connection" hint="The local services ForgeAI talks to. Nothing leaves this computer unless you allow it.">
        {health ? <>
          <Row k="API" v={health.api} />
          <Row k="Ollama" v={health.ollama.connected ? `connected, v${health.ollama.version}` : `unreachable: ${health.ollama.error ?? ""}`} />
        </> : <p className="py-3 text-sm text-bad">Backend unreachable: {error}</p>}
        {field("ollama_url") && <FieldEditor f={field("ollama_url")!} onSave={saveValue} />}
      </Block>

      <Block title="Models" hint="Installed in Ollama. The default is used unless you pick another in the message box.">
        {field("default_model") && <FieldEditor f={field("default_model")!} options={models.map((m) => m.name)} onSave={saveValue} />}
        {field("context_tokens") && <FieldEditor f={field("context_tokens")!} onSave={saveValue} />}
        {modelError && <p className="py-2 text-sm text-warn">{modelError}</p>}
        {models.map((m) => <Row key={m.name} k={m.name} v={`${formatGB(m.size)}${m.thinking ? " · reasoning" : ""}${m.vision ? " · sees images" : ""}`} />)}
        {!modelError && models.length === 0 && <p className="py-3 text-sm text-mute">No models reported.</p>}
      </Block>

      <Block title="Permissions" hint="What ForgeAI is allowed to do. These are enforced by the server, not just hidden in the interface.">
        {cfg?.permissions.map((p) => (
          <div key={p.key} className="flex items-start justify-between gap-6 py-3">
            <div><p className="text-sm">{p.label}</p><p className="mt-0.5 text-xs text-mute">{p.help}</p></div>
            <Toggle checked={p.value} label={p.label} onChange={(v) => void savePermission(p.key, v)} />
          </div>
        ))}
      </Block>

      <Block title="Limits" hint="Time limits that stop runaway work. Lower is safer, higher gives slow computers more room.">
        {["tool_run_timeout_s", "project_run_timeout_s", "project_test_timeout_s", "tool_gen_timeout_s", "project_gen_timeout_s"].map((k) => field(k) && <FieldEditor key={k} f={field(k)!} onSave={saveValue} />)}
      </Block>

      <Block title="Memory" hint="Notes ForgeAI keeps and uses in every chat. Say “remember that …” in chat, or add one here. Secrets are refused.">
        {notes.map((n) => (
          <div key={n.id} className="flex items-start justify-between gap-4 py-2.5">
            <p className="min-w-0 text-sm">{n.text}</p>
            <button type="button" onClick={async () => { await api.deleteMemory(n.id); setNotes(await api.memory()); }} aria-label={`Delete note: ${n.text}`} className="shrink-0 rounded-md px-2 py-0.5 text-xs text-mute hover:bg-raised hover:text-bad">Delete</button>
          </div>
        ))}
        {notes.length === 0 && <p className="py-3 text-sm text-mute">Nothing remembered yet.</p>}
        <div className="flex items-center gap-2 py-3">
          <input aria-label="New memory note" className="h-9 w-full rounded-lg bg-raised px-3 text-sm focus:outline-none" placeholder="For example: I prefer short answers" value={noteDraft} maxLength={300}
            onChange={(e) => setNoteDraft(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter" && noteDraft.trim().length >= 3) void addNote(); }} />
          <Pill disabled={noteDraft.trim().length < 3} onClick={addNote}>Add</Pill>
        </div>
        {noteErr && <p className="pb-3 text-sm text-bad" role="alert">{noteErr}</p>}
        {notes.length > 0 && <div className="pb-3"><ConfirmButton label="Clear all notes" confirmLabel="Clear" onConfirm={async () => { await api.clearMemory(); setNotes(await api.memory()); }} /></div>}
      </Block>

      <Block title="Appearance" hint="Motion is richest on the loading and welcome screens and calm where you read and work.">
        <div className="flex items-center justify-between gap-6 py-3">
          <div><p className="text-sm">Motion</p><p className="mt-0.5 text-xs text-mute">{systemReduced ? "Off: your system asks for reduced motion." : "Full: embers, slides and staggered reveals. Subtle: the same, smaller and quicker. Off: none."}</p></div>
          <Segmented<MotionLevel> label="Motion" value={systemReduced ? "off" : level} onChange={setLevel}
            options={[{ value: "full", label: "Full" }, { value: "subtle", label: "Subtle" }, { value: "off", label: "Off" }]} />
        </div>
        <Row k="Theme" v="Dark" />
      </Block>

      <Block title="Storage" hint="What ForgeAI keeps on this computer.">
        {storage?.items.map((i) => <Row key={i.label} k={i.label} v={size(i.bytes)} />)}
        {storage && <Row k="Total" v={size(storage.total)} />}
        <div className="flex flex-wrap gap-2 py-3">
        <ConfirmButton label="Delete all uploaded files" confirmLabel="Delete files"
          onConfirm={async () => { try { const r = await api.clearUploads(); setMsg(`Deleted ${r.deleted} uploaded file(s).`); loadAll(); } catch (e) { setMsg((e as Error).message); } }} />
        </div>
        <div className="py-3"><ConfirmButton label="Delete all conversations" confirmLabel="Delete all"
          onConfirm={async () => { try { const r = await api.clearConversations(); setMsg(`Deleted ${r.deleted} conversation(s).`); await reset(); loadAll(); } catch (e) { setMsg((e as Error).message); } }} /></div>
        {cfg && <><Row k="Workspace folder" v={cfg.readonly.workspace} /><Row k="Data folder" v={cfg.readonly.data} /><Row k="Server" v={`${cfg.readonly.host}:${cfg.readonly.port}`} /></>}
      </Block>

      <Block title="Activity log" hint="A record of sensitive actions: approvals, runs, deletions and settings changes.">
        {audit.map((a, i) => {
          const { ts, event, ...rest } = a;
          const detail = Object.entries(rest).map(([k, v]) => `${k}: ${String(v)}`).join(" · ");
          return <div key={i} className="flex items-baseline justify-between gap-4 py-2 text-[13px]"><span className="min-w-0 truncate text-soft">{event.replaceAll("_", " ")}{detail ? <span className="ml-2 text-xs text-mute">{detail}</span> : null}</span><span className="shrink-0 text-xs text-mute">{when(ts)}</span></div>;
        })}
        {audit.length === 0 && <p className="py-3 text-sm text-mute">Nothing recorded yet.</p>}
        {audit.length > 0 && <div className="py-3"><ConfirmButton label="Clear log" confirmLabel="Clear" onConfirm={async () => { await api.clearAudit(); setAudit(await api.audit(50)); }} /></div>}
      </Block>
    </div>
  );
}
