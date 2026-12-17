import { useHealth } from "../lib/health";
import { formatGB } from "../lib/format";
import Composer from "../components/Composer";

type Tone = "ok" | "warn" | "bad" | "idle";
const DOT: Record<Tone, string> = { ok: "bg-ok", warn: "bg-warn", bad: "bg-bad", idle: "bg-mute" };

function Station({ name, state, tone, detail }: { name: string; state: string; tone: Tone; detail: string }) {
  return (
    <div className="min-w-0 rounded-2xl bg-surface p-5">
      <p className="text-[13px] text-mute">{name}</p>
      <p className="mt-2 flex items-center gap-2 font-display text-[17px] font-medium">
        <span className={`h-2 w-2 shrink-0 rounded-full ${DOT[tone]}`} aria-hidden />
        {state}
      </p>
      <p className="mt-1.5 truncate text-xs text-mute" title={detail}>{detail}</p>
    </div>
  );
}

export default function Home() {
  const { health, error, models, modelError, loading } = useHealth();

  const connected = !!health?.ollama.connected;
  const wanted = health?.default_model;
  const installed = models.find((m) => m.name === wanted);

  // The screen's one question: "Is the forge ready to build?" — answered from live data.
  let finding = "Checking the local services…";
  if (!loading) {
    if (!health) finding = "The ForgeAI backend isn't reachable. Start it with Start ForgeAI.bat, then reload.";
    else if (!connected) finding = `Ollama isn't reachable at ${health.ollama.url}. Start Ollama and this page will update by itself.`;
    else if (!installed) finding = `Ollama is running, but ${wanted} isn't installed. Run: ollama pull ${wanted}`;
    else finding = `Ollama ${health.ollama.version} is running and ${wanted} is ready.`;
  }

  const maxSize = Math.max(1, ...models.map((m) => m.size ?? 0));

  return (
    <div className="relative min-h-full">
    <div className="relative mx-auto w-full max-w-[880px] px-8 py-12">
      <img src="/brand/forgeai-logo.png" alt="ForgeAI" className="h-14 w-14 object-contain" />
      <h2 className="mt-6 font-display text-[34px] font-semibold leading-tight tracking-tight">What do you want to forge?</h2>
      <p className="mt-2 text-[15px] text-soft" aria-live="polite">{finding}</p>

      <div className="mt-8"><Composer /></div>

      <h3 className="mb-3 mt-12 text-[13px] text-mute">Your forge</h3>
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
        <Station name="Engine" tone={!health ? "bad" : connected ? "ok" : "warn"}
          state={!health ? "Backend offline" : connected ? "Ollama running" : "Not reachable"}
          detail={health?.ollama.url ?? error ?? "—"} />
        <Station name="Model" tone={!connected ? "idle" : installed ? "ok" : "warn"}
          state={!connected ? "Unknown" : installed ? "Ready" : "Not installed"}
          detail={wanted ?? "—"} />
        <Station name="Workspace" tone={health ? "ok" : "idle"}
          state={health ? "Sandboxed" : "Unknown"}
          detail={health?.workspace ?? "—"} />
      </div>

      <h3 className="mb-3 mt-10 text-[13px] text-mute">Installed models by size</h3>
      <div className="rounded-2xl bg-surface p-5">
        {modelError && <p className="text-sm text-warn">{modelError}</p>}
        {!modelError && !connected && <p className="text-sm text-mute">Connect Ollama to see your models.</p>}
        {!modelError && connected && models.length === 0 && <p className="text-sm text-mute">Ollama reports no installed models.</p>}
        <ul className="space-y-4">
          {models.map((m) => (
            <li key={m.name}>
              <div className="flex items-baseline justify-between text-sm">
                <span className="truncate">{m.name}{m.name === wanted && <span className="ml-2 text-xs text-mute">default</span>}</span>
                <span className="ml-4 shrink-0 text-soft">{formatGB(m.size)}</span>
              </div>
              <div className="mt-2 h-1.5 rounded-full bg-raised" role="img" aria-label={`${m.name}: ${formatGB(m.size)}`}>
                <div className="h-full rounded-full bg-accent" style={{ width: `${Math.max(2, ((m.size ?? 0) / maxSize) * 100)}%` }} />
              </div>
            </li>
          ))}
        </ul>
      </div>
    </div>
    </div>
  );
}
