import { memo, useEffect, useRef } from "react";
import { motion } from "framer-motion";
import type { Stats } from "../lib/api";
import { useChat, type UiMessage } from "../lib/chat";
import { useMotion } from "../lib/motion";
import ActivityCard from "./ActivityCard";
import Markdown from "./Markdown";
import { FileChip } from "./ui";

function Waiting({ label }: { label: string }) {
  return (
    <p className="flex items-center gap-2 py-1 text-sm text-mute" role="status">
      <span className="flex gap-1" aria-hidden>
        {[0, 150, 300].map((d) => <span key={d} className="h-1.5 w-1.5 animate-pulse rounded-full bg-mute" style={{ animationDelay: `${d}ms` }} /* taste-skill-ignore: loading feedback while the model starts */ />)}
      </span>
      {label}
    </p>
  );
}

function statsLine(s: Stats): string {
  const parts = [`Prompt ${s.prompt_tokens.toLocaleString()} tokens in ${s.prompt_s}s`];
  if (s.reply_tokens > 0) parts.push(`reply ${s.reply_tokens.toLocaleString()} tokens${s.reply_s > 0 ? ` at ${(s.reply_tokens / s.reply_s).toFixed(1)}/s` : ""}`);
  if (s.load_s >= 1) parts.push(`model load ${s.load_s}s`);
  return parts.join(" · ");
}

function waitingLabel(m: UiMessage): string {
  if (m.planning) return "Planning…";
  if (m.run) return "Writing the answer…";
  return m.thinking ? "Thinking…" : "Waiting for the model…";
}

const Row = memo(function Row({ m, live, caret }: { m: UiMessage; live: boolean; caret: boolean }) {
  const fresh = !m.key.startsWith("s"); // messages loaded from history don't animate in
  const motionProps = fresh ? { initial: { opacity: 0, y: 6 }, animate: { opacity: 1, y: 0 }, transition: { duration: 0.18 } } : {};
  if (m.role === "user") {
    return (
      <motion.div {...motionProps} className="flex flex-col items-end gap-2">
        {m.files && m.files.length > 0 && <div className="flex max-w-[85%] flex-wrap justify-end gap-2">{m.files.map((f) => <FileChip key={f.id} name={f.name} kind={f.kind} size={f.size} />)}</div>}
        <p className="max-w-[85%] whitespace-pre-wrap break-words rounded-2xl bg-raised px-4 py-2.5 text-[15px] leading-relaxed">{m.content}</p>
      </motion.div>
    );
  }
  return (
    <motion.div {...motionProps} className="flex gap-3">
      <img src="/brand/chat-logo.png" alt="ForgeAI" className="mt-0.5 h-7 w-7 shrink-0 rounded-full object-cover" />
      <div className="min-w-0 flex-1">
        {m.run && <ActivityCard run={m.run} />}
        {m.content ? <>{<Markdown text={m.content} />}{live && caret && <span className="caret" aria-hidden />}</> : m.error ? null : m.run && m.run.status !== "running" && m.run.status !== "planning" && !m.pending ? null : <Waiting label={waitingLabel(m)} />}
        {m.stats && <p className="mt-3 text-xs text-mute">{statsLine(m.stats)}</p>}
        {m.error && <p className="mt-3 rounded-xl bg-surface px-4 py-3 text-sm text-bad" role="alert">{m.error}</p>}
      </div>
    </motion.div>
  );
});

export default function MessageList() {
  const { messages, streaming } = useChat();
  const { effective } = useMotion();
  const ref = useRef<HTMLDivElement>(null);
  const stick = useRef(true);

  const onScroll = () => {
    const el = ref.current;
    if (el) stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
  };
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const last = messages[messages.length - 1];
    if (last?.pending) stick.current = true; // a new turn always follows the bottom
    if (stick.current) el.scrollTop = el.scrollHeight;
  }, [messages]);

  return (
    <div ref={ref} onScroll={onScroll} className="min-h-0 flex-1 overflow-y-auto">
      <div className="mx-auto flex w-full max-w-[760px] flex-col gap-7 px-6 py-8">
        {messages.map((m, i) => <Row key={m.key} m={m} live={streaming && i === messages.length - 1 && m.role === "assistant"} caret={effective !== "off"} />)}
      </div>
    </div>
  );
}
