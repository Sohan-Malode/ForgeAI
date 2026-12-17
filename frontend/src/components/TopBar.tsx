import { useHealth } from "../lib/health";
import WorkspaceMenu from "./WorkspaceMenu";

type Tone = "ok" | "warn" | "bad" | "idle";
const DOT: Record<Tone, string> = { ok: "bg-ok", warn: "bg-warn", bad: "bg-bad", idle: "bg-mute" };

/** 64px bar on the page ground; the status and workspace sit at the right end behind a full-height divider. */
export default function TopBar({ title }: { title: string }) {
  const { health, error, loading } = useHealth();
  let tone: Tone = "idle", label = "Connecting…";
  if (!loading) {
    if (!health) { tone = "bad"; label = "Backend offline"; }
    else if (!health.ollama.connected) { tone = "warn"; label = "Ollama unreachable"; }
    else { tone = "ok"; label = `Ollama ${health.ollama.version ?? ""} · ${health.default_model}`; }
  }
  return (
    <header className="flex h-16 shrink-0 items-center justify-between border-b border-rule pl-8" /* taste-skill-ignore: ruled T-frame shell */>
      <h1 className="font-display text-[15px] font-medium">{title}</h1>
      <div className="flex h-full items-center">
        <div className="flex items-center gap-2 pr-5 text-[13px] text-soft" title={error ?? health?.ollama.error ?? ""} role="status">
          <span className={`h-2 w-2 rounded-full ${DOT[tone]}`} aria-hidden />
          {label}
        </div>
        <WorkspaceMenu />
      </div>
    </header>
  );
}
