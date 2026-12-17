import { useState } from "react";
import { motion } from "framer-motion";
import { SquarePen, MessageSquare, FolderGit2, Wrench, Settings, PanelLeftClose, PanelLeftOpen, Trash2, Check, X, type LucideIcon } from "lucide-react";
import { useChat } from "../lib/chat";
import type { ConversationSummary } from "../lib/api";

export type Page = "chat" | "projects" | "tools" | "settings";

interface NavProps { label: string; icon: LucideIcon; active: boolean; collapsed: boolean; onClick: () => void }

/** Top-level component (not defined inside Sidebar) so it keeps identity across renders. */
function NavButton({ label, icon: Icon, active, collapsed, onClick }: NavProps) {
  return (
    <button
      type="button"
      onClick={onClick}
      title={label}
      aria-label={label}
      aria-current={active ? "page" : undefined}
      className={`flex h-8 w-full shrink-0 items-center gap-3 rounded-lg px-2.5 text-[14px] transition-colors duration-150 hover:bg-surface ${
        active ? "text-white" : "text-soft hover:text-white"
      }`}
    >
      <Icon size={17} strokeWidth={1.6} className="shrink-0" />
      {!collapsed && <span className="truncate">{label}</span>}
    </button>
  );
}

interface RowProps { c: ConversationSummary; active: boolean; running: boolean; onOpen: () => void; onDelete: () => void }

/** Recent-chat row. Deleting needs an explicit second click (destructive-action confirmation). */
function ConversationRow({ c, active, running, onOpen, onDelete }: RowProps) {
  const [confirming, setConfirming] = useState(false);
  if (confirming) {
    return (
      <div className="flex h-8 shrink-0 items-center justify-between rounded-lg bg-surface pl-2.5 pr-1 text-[13px]">
        <span className="text-soft">Delete this chat?</span>
        <span className="flex">
          <button type="button" aria-label="Confirm delete" onClick={onDelete} className="flex h-6 w-6 items-center justify-center rounded-md text-bad hover:bg-raised"><Check size={14} /></button>
          <button type="button" aria-label="Cancel delete" onClick={() => setConfirming(false)} className="flex h-6 w-6 items-center justify-center rounded-md text-mute hover:bg-raised hover:text-white"><X size={14} /></button>
        </span>
      </div>
    );
  }
  return (
    <div className="group relative shrink-0">
      <button type="button" onClick={onOpen} title={c.title} aria-current={active ? "true" : undefined}
        className={`flex h-8 w-full items-center rounded-lg pl-2.5 pr-8 text-left text-[13.5px] transition-colors hover:bg-surface ${active ? "bg-surface text-white" : "text-soft hover:text-white"}`}>
        <span className="truncate">{c.title}</span>
        {running && <span className="ml-auto h-1.5 w-1.5 shrink-0 animate-pulse rounded-full bg-accent group-hover:hidden" title="ForgeAI is working on this" aria-label="Working" /* taste-skill-ignore: progress indicator for a running task */ />}
      </button>
      <button type="button" aria-label={`Delete chat: ${c.title}`} onClick={() => setConfirming(true)}
        className="absolute right-1 top-1 hidden h-6 w-6 items-center justify-center rounded-md text-mute hover:bg-raised hover:text-white focus-visible:flex group-hover:flex">
        <Trash2 size={14} strokeWidth={1.6} />
      </button>
    </div>
  );
}

interface Props { page: Page; onPage: (p: Page) => void; collapsed: boolean; onToggle: () => void }

/** Ruled T-frame sidebar: same ground as the page, 1px rule on the right, active item = brightness only. */
export default function Sidebar({ page, onPage, collapsed, onToggle }: Props) {
  const { conversations, activeId, activeRuns, newChat, select, remove } = useChat();

  return (
    <motion.aside
      initial={false}
      animate={{ width: collapsed ? 60 : 248 }}
      transition={{ type: "spring", stiffness: 420, damping: 38 }}
      className="flex h-full shrink-0 flex-col overflow-hidden border-r border-rule bg-ground" /* taste-skill-ignore: ruled T-frame shell */
    >
      <div className="flex h-16 shrink-0 items-center gap-3 border-b border-rule px-[14px]" /* taste-skill-ignore: ruled T-frame shell */>
        <span className="font-display text-[17px] font-semibold tracking-tight" title="ForgeAI">{collapsed ? "F" : "ForgeAI"}</span>
      </div>

      <nav className="flex min-h-0 flex-1 flex-col gap-0.5 px-2 pt-5" aria-label="Primary">
        {!collapsed && <p className="mb-2 px-2.5 text-xs text-mute">Workspace</p>}
        <NavButton label="New chat" icon={SquarePen} collapsed={collapsed} active={page === "chat" && activeId === null}
          onClick={() => { newChat(); onPage("chat"); }} />
        {activeId !== null && (
          <NavButton label="Current chat" icon={MessageSquare} collapsed={collapsed} active={page === "chat"} onClick={() => onPage("chat")} />
        )}
        <NavButton label="Projects" icon={FolderGit2} collapsed={collapsed} active={page === "projects"} onClick={() => onPage("projects")} />
        <NavButton label="Tools" icon={Wrench} collapsed={collapsed} active={page === "tools"} onClick={() => onPage("tools")} />

        {!collapsed && conversations.length > 0 && (
          <>
            <p className="mb-2 mt-6 shrink-0 px-2.5 text-xs text-mute">Recent</p>
            <div className="flex min-h-0 flex-1 flex-col gap-0.5 overflow-y-auto pb-2">
              {conversations.map((c) => (
                <ConversationRow key={c.id} c={c} active={page === "chat" && c.id === activeId} running={activeRuns.some((r) => r.conversation_id === c.id)}
                  onOpen={() => { onPage("chat"); void select(c.id); }}
                  onDelete={() => void remove(c.id)} />
              ))}
            </div>
          </>
        )}
      </nav>

      <div className="flex shrink-0 flex-col gap-0.5 px-2 pb-3 pt-2">
        <NavButton label="Settings" icon={Settings} collapsed={collapsed} active={page === "settings"} onClick={() => onPage("settings")} />
        <button
          type="button"
          onClick={onToggle}
          title={collapsed ? "Expand sidebar" : "Collapse sidebar"}
          aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
          className="flex h-8 w-full items-center gap-3 rounded-lg px-2.5 text-[14px] text-mute transition-colors hover:bg-surface hover:text-white"
        >
          {collapsed ? <PanelLeftOpen size={17} strokeWidth={1.6} /> : <><PanelLeftClose size={17} strokeWidth={1.6} /><span>Collapse</span></>}
        </button>
      </div>
    </motion.aside>
  );
}
