import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { api, ApiError, attachChat, streamChat, type ActiveRun, type ConversationAttachment, type ConversationSummary, type FileRef, type RunRecord, type RunView, type Stats, type StreamEvent } from "./api";
import { applyStep, attachFiles, attachRuns, settleStopped, type HistoryMessage } from "./run";
import { useHealth } from "./health";

export interface UiMessage extends HistoryMessage {
  planning?: boolean;  // the planner is working out the steps
  run?: RunView;       // plan and step progress for this turn
  stats?: Stats;       // timing of this reply as measured by Ollama (not stored)
  pending?: boolean;   // assistant message waiting for its first token
  thinking?: boolean;  // model is reasoning (text not shown)
  error?: string;
}

interface ChatState {
  conversations: ConversationSummary[];
  activeId: number | null;
  messages: UiMessage[];
  streaming: boolean;                 // this view is following a live run
  activeRuns: ActiveRun[];            // every run the server is working on (several only when "Run several chats at once" is on)
  parallel: boolean;                  // that setting
  busyElsewhere: ActiveRun | null;    // parallel off: a run in ANOTHER conversation blocks new requests (one at a time)
  model: string;
  setModel: (m: string) => void;
  supportsThinking: boolean;
  think: boolean;
  setThink: (v: boolean) => void;
  listError?: string;
  send: (text: string, files?: FileRef[]) => Promise<void>;
  stop: () => void;
  cancelRun: (id: number) => void;
  select: (id: number) => Promise<void>;
  newChat: () => void;
  remove: (id: number) => Promise<void>;
  reset: () => Promise<void>;         // reload the conversation list (e.g. after clearing all conversations) and start fresh
}
const Ctx = createContext<ChatState | null>(null);
export function useChat(): ChatState {
  const v = useContext(Ctx);
  if (!v) throw new Error("useChat must be used inside ChatProvider");
  return v;
}

let seq = 0;
const nextKey = (p: string) => `${p}${Date.now()}-${seq++}`;
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

export function ChatProvider({ children }: { children: ReactNode }) {
  const { health, models } = useHealth();
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [listError, setListError] = useState<string | undefined>();
  const [activeId, setActiveId] = useState<number | null>(null);
  const [messages, setMessages] = useState<UiMessage[]>([]);
  const [streaming, setStreaming] = useState(false);
  const [activeRuns, setActiveRuns] = useState<ActiveRun[]>([]);
  const [parallel, setParallel] = useState(false);
  const activeRun = activeRuns[0] ?? null;
  const [chosenModel, setModel] = useState<string | null>(null);
  const model = chosenModel ?? health?.default_model ?? "";
  const supportsThinking = models.find((m) => m.name === model)?.thinking === true;
  // Off by default: reasoning models are slow on CPU. The choice is remembered.
  const [think, setThinkState] = useState(() => { try { return localStorage.getItem("forgeai.think") === "1"; } catch { return false; } });
  const setThink = useCallback((v: boolean) => {
    setThinkState(v);
    try { localStorage.setItem("forgeai.think", v ? "1" : "0"); } catch { /* storage unavailable */ }
  }, []);

  const activeIdRef = useRef<number | null>(null);
  const subRef = useRef<AbortController | null>(null);   // our live subscription to a run. Aborting it never stops the run.
  const streamingRef = useRef(false);
  const selectSeq = useRef(0);
  const activeRunsRef = useRef<ActiveRun[]>([]);
  const runningIn = (id: number) => activeRunsRef.current.some((r) => r.conversation_id === id);
  const autoAttached = useRef(false);
  useEffect(() => { activeRunsRef.current = activeRuns; }, [activeRuns]);

  const backendUp = !!health;
  useEffect(() => {
    if (!backendUp) return;
    let alive = true;
    api.listConversations()
      .then((l) => { if (alive) { setConversations(l); setListError(undefined); } })
      .catch((e) => { if (alive) setListError(String(e)); });
    return () => { alive = false; };
  }, [backendUp]);

  // Which run is the server working on? (tiny request, every few seconds)
  const refreshActive = useCallback(async () => { try { const r = await api.runs(); setActiveRuns(r.runs); setParallel(r.parallel); } catch { /* backend briefly unreachable */ } }, []);
  useEffect(() => {
    if (!backendUp) return;
    void refreshActive();
    const id = setInterval(refreshActive, 4000);
    return () => clearInterval(id);
  }, [backendUp, refreshActive]);

  // Leaving the app only detaches this view; the server keeps the run going.
  useEffect(() => () => subRef.current?.abort(), []);

  /** Stop following a run (the run itself keeps going on the server). */
  const detach = useCallback(() => {
    subRef.current?.abort();
    subRef.current = null;
    streamingRef.current = false;
    setStreaming(false);
  }, []);

  /** Follow a run's events into the assistant message `botKey`. Used for both a new request and a re-attach. */
  const runStream = useCallback(async (
    botKey: string,
    open: (signal: AbortSignal, onEvent: (e: StreamEvent) => void) => Promise<void>,
  ): Promise<"ok" | "not-found"> => {
    const ctrl = new AbortController();
    subRef.current = ctrl;
    streamingRef.current = true;
    setStreaming(true);

    const patchBot = (p: Partial<UiMessage>) => setMessages((m) => m.map((x) => (x.key === botKey ? { ...x, ...p } : x)));
    // Batch tokens into one state update per animation frame.
    let buffer = "";
    let raf = 0;
    let gotText = false;
    const flush = () => {
      if (raf) { cancelAnimationFrame(raf); raf = 0; }
      if (!buffer) return;
      const chunk = buffer;
      buffer = "";
      setMessages((m) => m.map((x) => (x.key === botKey ? { ...x, content: x.content + chunk, pending: false, thinking: false } : x)));
    };
    const onEvent = (e: StreamEvent) => {
      switch (e.event) {
        case "meta":
          setConversations((l) => l.map((c) => (c.id === activeIdRef.current ? { ...c, title: e.data.title } : c)));
          void refreshActive();
          break;
        case "thinking": if (!gotText) patchBot({ thinking: true }); break;
        case "stats": patchBot({ stats: e.data }); break;
        case "planning": patchBot({ planning: true }); break;
        case "plan": patchBot({ planning: false, run: e.data }); break;
        case "step": {
          const update = e.data;
          setMessages((m) => m.map((x) => (x.key === botKey && x.run ? { ...x, run: applyStep(x.run, update) } : x)));
          break;
        }
        case "run": patchBot({ run: e.data }); break;
        case "token":
          gotText = true;
          buffer += e.data.t;
          if (!raf) raf = requestAnimationFrame(flush);
          break;
        case "error": flush(); patchBot({ pending: false, thinking: false, error: e.data.message }); break;
        case "cancelled": flush(); patchBot({ pending: false, planning: false, thinking: false }); break;
        case "done":
          flush();
          if (!gotText) patchBot({ pending: false, thinking: false, error: "The model returned an empty response." });
          break;
      }
    };

    let notFound = false;
    try {
      await open(ctrl.signal, onEvent);
    } catch (err) {
      if (err instanceof ApiError && err.status === 404) notFound = true;
      else if (!ctrl.signal.aborted) patchBot({ pending: false, thinking: false, error: err instanceof Error ? err.message : String(err) });
    } finally {
      flush();
      // Stopped or dropped mid-run: nothing may stay "running". Drop an empty placeholder with no plan.
      setMessages((m) => m
        .map((x) => (x.key === botKey ? { ...x, pending: false, planning: false, run: x.run ? settleStopped(x.run) : x.run } : x))
        .filter((x) => !(x.key === botKey && !x.content && !x.error && !x.run && !notFound)));
      if (subRef.current === ctrl) {   // still the current subscription (not replaced by a newer one)
        subRef.current = null;
        streamingRef.current = false;
        setStreaming(false);
      }
      void refreshActive();
    }
    return notFound ? "not-found" : "ok";
  }, [refreshActive]);

  const loadConversation = useCallback(async (id: number) => {
    const [d, runs, atts] = await Promise.all([api.getConversation(id), api.getRuns(id).catch(() => [] as RunRecord[]), api.conversationAttachments(id).catch(() => [] as ConversationAttachment[])]);
    return attachFiles(attachRuns(d.messages, runs), atts);
  }, []);

  const newChat = useCallback(() => {
    detach();
    selectSeq.current++;
    activeIdRef.current = null;
    setActiveId(null);
    setMessages([]);
  }, [detach]);

  const select = useCallback(async (id: number) => {
    if (id === activeIdRef.current && (streamingRef.current || !runningIn(id))) return; // already showing it
    detach();
    const mine = ++selectSeq.current;
    const [history, act] = await Promise.all([loadConversation(id), api.runs().catch(() => null)]);
    if (mine !== selectSeq.current) return; // a newer selection won
    activeIdRef.current = id;
    setActiveId(id);
    if (act) { setActiveRuns(act.runs); setParallel(act.parallel); }
    if (act?.runs.some((r) => r.conversation_id === id)) {
      // Still running on the server: show what exists, then replay and follow its progress.
      const botKey = nextKey("a");
      setMessages([...history, { key: botKey, role: "assistant", content: "", pending: true }]);
      const res = await runStream(botKey, (signal, onEvent) => attachChat(id, signal, onEvent));
      if (res === "not-found" && mine === selectSeq.current) setMessages(await loadConversation(id)); // it finished meanwhile
    } else {
      setMessages(history);
    }
  }, [detach, loadConversation, runStream]);

  // After a reload: if the server is still working on something, pick it up again.
  useEffect(() => {
    if (autoAttached.current || !activeRun) return;
    autoAttached.current = true;
    if (activeIdRef.current === null && !streamingRef.current) void select(activeRun.conversation_id);
  }, [activeRun, select]);

  const cancelRun = useCallback((id: number) => { void api.cancelRun(id).catch(() => { /* nothing to cancel */ }); }, []);

  const stop = useCallback(() => {
    const id = activeIdRef.current;
    if (id !== null) cancelRun(id);
    const sub = subRef.current;   // fallback if the server cannot be reached to confirm
    setTimeout(() => { if (sub && subRef.current === sub) sub.abort(); }, 4000);
  }, [cancelRun]);

  const remove = useCallback(async (id: number) => {
    if (runningIn(id)) {   // a conversation cannot be deleted while it is being worked on
      cancelRun(id);
      for (let i = 0; i < 20; i++) { await sleep(250); const r = await api.runs().catch(() => null); if (!r || !r.runs.some((x) => x.conversation_id === id)) break; }
    }
    await api.deleteConversation(id);
    setConversations((l) => l.filter((c) => c.id !== id));
    if (activeIdRef.current === id) newChat();
  }, [cancelRun, newChat]);

  const reset = useCallback(async () => {
    newChat();
    try { setConversations(await api.listConversations()); setListError(undefined); } catch (e) { setListError(String(e)); }
  }, [newChat]);

  const send = useCallback(async (text: string, files: FileRef[] = []) => {
    const content = text.trim();
    if (!content || streamingRef.current) return;
    const botKey = nextKey("a");
    setMessages((m) => [...m, { key: nextKey("u"), role: "user", content, files: files.length ? files : undefined }, { key: botKey, role: "assistant", content: "", pending: true }]);
    await runStream(botKey, async (signal, onEvent) => {
      let convId = activeIdRef.current;
      if (convId === null) {
        const c = await api.createConversation();
        convId = c.id;
        activeIdRef.current = c.id;
        setActiveId(c.id);
        setConversations((l) => [c, ...l]);
      }
      await streamChat(convId, content, model, supportsThinking ? think : undefined, files.map((f) => f.id), signal, onEvent);
    });
  }, [model, supportsThinking, think, runStream]);

  // With several chats allowed nothing in another conversation blocks sending; a run in THIS conversation is covered by `streaming`.
  const busyElsewhere = useMemo(() => (parallel ? null : (activeRuns.find((r) => r.conversation_id !== activeId) ?? null)), [parallel, activeRuns, activeId]);

  const value = useMemo<ChatState>(
    () => ({ conversations, activeId, messages, streaming, activeRuns, parallel, busyElsewhere, model, setModel, supportsThinking, think, setThink, listError, send, stop, cancelRun, select, newChat, remove, reset }),
    [conversations, activeId, messages, streaming, activeRuns, parallel, busyElsewhere, model, supportsThinking, think, setThink, listError, send, stop, cancelRun, select, newChat, remove, reset],
  );
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}
