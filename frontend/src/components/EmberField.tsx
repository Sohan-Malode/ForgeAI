import { useEffect, useRef } from "react";
import { createEmbers, drawEmbers, resizeEmbers, stepEmbers, type Ember } from "../lib/embers";
import { useMotion } from "../lib/motion";

/** Decorative rising embers on a canvas. Paused when the tab is hidden or `active` is false, removed when motion is Off.
 *  The simulation lives in this component's effect, so as long as the component stays mounted (see App.tsx) the embers
 *  keep their positions across chat switches, page changes and window resizes: pausing and resuming never restarts them. */
export default function EmberField({ className = "", intensity = 1, active = true }: { className?: string; intensity?: number; active?: boolean }) {
  const ref = useRef<HTMLCanvasElement>(null);
  const { effective } = useMotion();
  const activeRef = useRef(active);
  activeRef.current = active;
  const sync = useRef<() => void>(() => {});

  useEffect(() => {
    const canvas = ref.current;
    if (!canvas || effective === "off") return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    let w = 0, h = 0, embers: Ember[] = [], raf = 0, last = performance.now(), running = false, disposed = false;
    const rng = Math.random;
    const target = () => Math.round(Math.min(90, (w * h) / 14000) * intensity * (effective === "subtle" ? 0.5 : 1));
    const resize = () => {
      const r = canvas.getBoundingClientRect();
      if (r.width < 1 || r.height < 1) return;   // hidden or collapsed: keep the field as it is
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      const oldW = w, oldH = h;
      w = r.width; h = r.height;
      canvas.width = Math.max(1, Math.round(w * dpr));
      canvas.height = Math.max(1, Math.round(h * dpr));
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      embers = oldW === 0 ? createEmbers(target(), w, h, rng) : resizeEmbers(embers, target(), oldW, oldH, w, h, rng);
      drawEmbers(ctx, embers, w, h, intensity);   // resizing clears the canvas; repaint at once so it never blinks
    };
    const frame = (t: number) => {
      if (!running) return;
      const dt = Math.min(0.05, (t - last) / 1000 || 0.016);
      last = t;
      stepEmbers(embers, dt, w, h, t / 1000, rng);
      drawEmbers(ctx, embers, w, h, intensity);
      raf = requestAnimationFrame(frame);
    };
    const start = () => { if (disposed || running || document.hidden || !activeRef.current) return; running = true; last = performance.now(); raf = requestAnimationFrame(frame); };
    const stop = () => { running = false; cancelAnimationFrame(raf); };
    sync.current = () => { if (activeRef.current && !document.hidden) start(); else stop(); };
    const onVisibility = () => sync.current();
    const ro = new ResizeObserver(resize);
    ro.observe(canvas);
    resize();
    sync.current();
    document.addEventListener("visibilitychange", onVisibility);
    return () => { disposed = true; stop(); ro.disconnect(); document.removeEventListener("visibilitychange", onVisibility); sync.current = () => {}; };
  }, [effective, intensity]);

  useEffect(() => { sync.current(); }, [active]);

  if (effective === "off") return null;
  return <canvas ref={ref} aria-hidden className={className} />;
}
