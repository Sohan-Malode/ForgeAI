import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { MotionConfig } from "framer-motion";

import type { MotionLevel } from "./pagemotion";
export type { MotionLevel } from "./pagemotion";
const KEY = "forgeai.motion";
const read = (): MotionLevel => { try { const v = localStorage.getItem(KEY); return v === "subtle" || v === "off" ? v : "full"; } catch { return "full"; } };

interface MotionState { level: MotionLevel; setLevel: (l: MotionLevel) => void; effective: MotionLevel; systemReduced: boolean; seconds: (ms: number) => number }
const Ctx = createContext<MotionState>({ level: "full", setLevel: () => {}, effective: "full", systemReduced: false, seconds: (ms) => ms / 1000 });
export const useMotion = () => useContext(Ctx);

export function MotionProvider({ children }: { children: ReactNode }) {
  const [level, setLevelState] = useState<MotionLevel>(read);
  const [systemReduced, setSystemReduced] = useState(() => window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false);
  useEffect(() => {
    const mq = window.matchMedia?.("(prefers-reduced-motion: reduce)");
    if (!mq) return;
    const on = (e: MediaQueryListEvent) => setSystemReduced(e.matches);
    mq.addEventListener("change", on);
    return () => mq.removeEventListener("change", on);
  }, []);
  const setLevel = useCallback((l: MotionLevel) => { setLevelState(l); try { localStorage.setItem(KEY, l); } catch { /* storage unavailable */ } }, []);
  const effective: MotionLevel = systemReduced ? "off" : level;
  const value = useMemo<MotionState>(() => ({ level, setLevel, effective, systemReduced, seconds: (ms) => (effective === "off" ? 0 : ms / 1000) }), [level, setLevel, effective, systemReduced]);
  return <Ctx.Provider value={value}><MotionConfig reducedMotion={effective === "off" ? "always" : "never"}>{children}</MotionConfig></Ctx.Provider>;
}
