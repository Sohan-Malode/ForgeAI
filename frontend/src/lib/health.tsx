import { createContext, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { api, type Health, type ModelInfo } from "./api";

interface HealthState {
  health: Health | null;      // null => backend unreachable
  error: string | null;
  models: ModelInfo[];
  modelError?: string;
  loading: boolean;           // true until the first poll resolves
}
const Ctx = createContext<HealthState>({ health: null, error: null, models: [], loading: true });
export const useHealth = () => useContext(Ctx);

/** One shared poll for the whole app (avoids each screen polling separately). */
export function HealthProvider({ children, intervalMs = 5000 }: { children: ReactNode; intervalMs?: number }) {
  const [health, setHealth] = useState<Health | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [models, setModels] = useState<ModelInfo[]>([]);
  const [modelError, setModelError] = useState<string | undefined>();
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let alive = true;
    const tick = async () => {
      try { const h = await api.health(); if (alive) { setHealth(h); setError(null); } }
      catch (e) { if (alive) { setHealth(null); setError(String(e)); } }
      finally { if (alive) setLoading(false); }
    };
    tick();
    const id = setInterval(tick, intervalMs);
    return () => { alive = false; clearInterval(id); };
  }, [intervalMs]);

  const connected = health?.ollama.connected ?? false;
  useEffect(() => {
    if (!connected) { setModels([]); return; }
    let alive = true;
    api.models()
      .then((r) => { if (alive) { setModels(r.models); setModelError(r.error); } })
      .catch((e) => { if (alive) setModelError(String(e)); });
    return () => { alive = false; };
  }, [connected]);

  const value = useMemo(() => ({ health, error, models, modelError, loading }), [health, error, models, modelError, loading]);
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}
