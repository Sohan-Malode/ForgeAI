import { useEffect, useRef, useState, type DragEvent, type KeyboardEvent } from "react";
import { ArrowUp, Lightbulb, Paperclip, Square } from "lucide-react";
import { api, type UploadMeta } from "../lib/api";
import { useChat } from "../lib/chat";
import { ACCEPT, checkFile } from "../lib/files";
import { useHealth } from "../lib/health";
import { FileChip } from "./ui";

interface Item { key: string; name: string; size: number; status: "uploading" | "ready" | "error"; meta?: UploadMeta; error?: string }
let seq = 0;

/** Message box: Enter sends, Shift+Enter inserts a newline, Stop cancels a running reply. Files can be attached with the
 *  paperclip or dropped on the box; they are read on the server in an isolated process before sending. */
export default function Composer() {
  const { send, stop, streaming, model, setModel, supportsThinking, think, setThink, busyElsewhere, select, cancelRun } = useChat();
  const { health, models } = useHealth();
  const [text, setText] = useState("");
  const [files, setFiles] = useState<Item[]>([]);
  const [dragging, setDragging] = useState(false);
  const ref = useRef<HTMLTextAreaElement>(null);
  const picker = useRef<HTMLInputElement>(null);

  const connected = !!health?.ollama.connected;
  const ready = files.filter((f) => f.status === "ready" && f.meta);
  const busyUploading = files.some((f) => f.status === "uploading");
  const canSend = connected && !streaming && !busyElsewhere && !busyUploading && (text.trim().length > 0 || ready.length > 0);
  const currentModel = models.find((m) => m.name === model);
  const hasImage = ready.some((f) => f.meta?.kind === "image");

  // Auto-grow up to 200px.
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 200)}px`;
  }, [text]);

  const addFiles = (list: FileList | File[]) => {
    let count = files.filter((f) => f.status !== "error").length;
    for (const file of Array.from(list)) {
      const problem = checkFile(file, count);
      const key = `f${Date.now()}-${seq++}`;
      if (problem) { setFiles((fs) => [...fs, { key, name: file.name, size: file.size, status: "error", error: problem }]); continue; }
      count++;
      setFiles((fs) => [...fs, { key, name: file.name, size: file.size, status: "uploading" }]);
      api.uploadFile(file)
        .then((meta) => setFiles((fs) => fs.map((f) => (f.key === key ? { ...f, status: "ready", meta } : f))))
        .catch((e) => setFiles((fs) => fs.map((f) => (f.key === key ? { ...f, status: "error", error: (e as Error).message } : f))));
    }
  };
  const removeFile = (item: Item) => {
    if (item.meta) void api.deleteFile(item.meta.id).catch(() => { /* already gone */ });
    setFiles((fs) => fs.filter((f) => f.key !== item.key));
  };
  const onDrop = (e: DragEvent) => { e.preventDefault(); setDragging(false); if (e.dataTransfer.files.length) addFiles(e.dataTransfer.files); };

  const submit = () => {
    if (!canSend) return;
    const t = text.trim() || "Please look at the attached file(s).";
    const metas = ready.map((f) => f.meta!);
    setText("");
    setFiles([]);
    void send(t, metas);
  };
  const onKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      submit();
    }
  };

  const names = models.map((m) => m.name);
  const options = model && !names.includes(model) ? [model, ...names] : names;

  return (
    <div className={`rounded-2xl p-3 transition-colors ${dragging ? "bg-raised" : "bg-surface"}`}
      onDragOver={(e) => { e.preventDefault(); setDragging(true); }} onDragLeave={() => setDragging(false)} onDrop={onDrop}>
      {busyElsewhere && (
        <div className="mb-2 flex flex-wrap items-center gap-x-3 gap-y-1 rounded-xl bg-raised px-3 py-2 text-[13px]" role="status">
          <span className="min-w-0 flex-1 text-soft">ForgeAI is still working on <span className="text-white">“{busyElsewhere.title || "another chat"}”</span>. It keeps going in the background; new requests wait until it is done.</span>
          <button type="button" onClick={() => void select(busyElsewhere.conversation_id)} className="rounded-md px-2 py-1 text-white hover:bg-surface">Open it</button>
          <button type="button" onClick={() => cancelRun(busyElsewhere.conversation_id)} className="rounded-md px-2 py-1 text-bad hover:bg-surface">Stop it</button>
        </div>
      )}
      {files.length > 0 && (
        <div className="mb-2 flex flex-wrap gap-2 px-1">
          {files.map((f) => <FileChip key={f.key} name={f.name} kind={f.meta?.kind ?? "document"} size={f.size} status={f.status} error={f.error} onRemove={() => removeFile(f)} />)}
        </div>
      )}
      {files.some((f) => f.status === "error") && <p className="mb-2 px-2 text-xs text-bad" role="alert">{files.filter((f) => f.status === "error").map((f) => `${f.name}: ${f.error}`).join(" ")}</p>}
      {hasImage && currentModel && !currentModel.vision && <p className="mb-2 px-2 text-xs text-warn">The selected model cannot see images. Pick a vision model (for example llava or qwen2.5vl) to have the picture itself analysed.</p>}
      <textarea
        ref={ref}
        value={text}
        onChange={(e) => setText(e.target.value)}
        onKeyDown={onKeyDown}
        rows={1}
        maxLength={20000}
        aria-label="Message ForgeAI"
        placeholder={connected ? "Describe what you want to build, or drop a file here…" : "Ollama isn't reachable. Start it to chat."}
        className="block max-h-[200px] w-full resize-none bg-transparent px-2 py-1.5 text-[15px] text-ink placeholder:text-mute focus:outline-none"
      />
      <div className="mt-1 flex items-center justify-between gap-3">
        <div className="flex min-w-0 items-center gap-1">
          <input ref={picker} type="file" multiple accept={ACCEPT} className="hidden" onChange={(e) => { if (e.target.files) addFiles(e.target.files); e.target.value = ""; }} />
          <button type="button" onClick={() => picker.current?.click()} aria-label="Attach a file" title="Attach PDF, Word, Excel, CSV, JSON, text or image files"
            className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full text-soft transition-colors hover:bg-raised hover:text-white">
            <Paperclip size={18} strokeWidth={1.6} />
          </button>
          {options.length > 0 && (
            <select
              value={model}
              onChange={(e) => setModel(e.target.value)}
              disabled={streaming}
              aria-label="Model"
              className="h-9 max-w-[220px] cursor-pointer truncate rounded-full bg-transparent px-3 text-[13px] text-soft transition-colors hover:bg-raised disabled:cursor-not-allowed [&>option]:bg-raised"
            >
              {options.map((n) => <option key={n} value={n}>{n}</option>)}
            </select>
          )}
          {supportsThinking && (
            <button type="button" onClick={() => setThink(!think)} disabled={streaming} aria-pressed={think}
              title={think ? "Thinking on: the model reasons first (slower, often better)" : "Thinking off: faster replies"}
              className={`flex h-9 items-center gap-1.5 rounded-full px-3 text-[13px] transition-colors hover:bg-raised disabled:cursor-not-allowed ${think ? "bg-raised text-white" : "text-mute"}`}>
              <Lightbulb size={15} strokeWidth={1.6} /> Think
            </button>
          )}
        </div>
        {/* Primary control by inversion: white pill, black text. */}
        {streaming ? (
          <button type="button" onClick={stop} aria-label="Stop generating"
            className="flex h-9 items-center gap-2 rounded-full bg-white pl-4 pr-3.5 text-sm font-medium text-black">
            Stop <Square size={12} strokeWidth={0} fill="currentColor" />
          </button>
        ) : (
          <button type="button" onClick={submit} disabled={!canSend} aria-label="Send"
            className="flex h-9 items-center gap-1.5 rounded-full bg-white pl-4 pr-3 text-sm font-medium text-black transition-opacity disabled:cursor-not-allowed disabled:opacity-30">
            Send <ArrowUp size={16} strokeWidth={2} />
          </button>
        )}
      </div>
    </div>
  );
}
