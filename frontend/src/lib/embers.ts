/** Ember simulation for the loading and welcome screens: sparks rise from the bottom, sway, and cool from hot
 *  orange to the logo's blue as they age. Pure functions (no React) so they can be unit tested and drawn anywhere. */
export interface Ember { x: number; y: number; vx: number; vy: number; r: number; age: number; life: number; phase: number }
export type Rng = () => number;

function spawn(w: number, h: number, rng: Rng, anywhere: boolean): Ember {
  const life = 5 + rng() * 7;
  return {
    x: rng() * w,
    y: anywhere ? rng() * h : h + 10 + rng() * 40,
    vx: (rng() - 0.5) * 8,
    vy: -(14 + rng() * 26),
    r: 0.7 + rng() * 1.9,
    age: anywhere ? rng() * life : 0,
    life,
    phase: rng() * Math.PI * 2,
  };
}

export function createEmbers(count: number, w: number, h: number, rng: Rng): Ember[] {
  return Array.from({ length: Math.max(0, count) }, () => spawn(w, h, rng, true));
}

/** Fit an existing field to a new canvas size WITHOUT restarting it: sparks keep their relative position and age,
 *  extra ones are dropped or added so the density stays right. (Re-creating the field would make the animation jump.) */
export function resizeEmbers(es: Ember[], count: number, oldW: number, oldH: number, w: number, h: number, rng: Rng): Ember[] {
  const sx = oldW > 0 ? w / oldW : 1, sy = oldH > 0 ? h / oldH : 1;
  const out = es.slice(0, Math.max(0, count));
  for (const e of out) { e.x *= sx; e.y *= sy; }
  while (out.length < count) out.push(spawn(w, h, rng, true));
  return out;
}

/** Advance the simulation by dt seconds (mutates the array in place). */
export function stepEmbers(es: Ember[], dt: number, w: number, h: number, t: number, rng: Rng): void {
  for (let i = 0; i < es.length; i++) {
    const e = es[i];
    e.age += dt;
    e.x += (e.vx + Math.sin(t * 0.9 + e.phase) * 10) * dt;
    e.y += e.vy * dt;
    if (e.age >= e.life || e.y < -20 || e.x < -20 || e.x > w + 20) es[i] = spawn(w, h, rng, false);
  }
}

const STOPS: [number, [number, number, number]][] = [
  [0, [255, 196, 90]], [0.35, [255, 122, 26]], [0.7, [150, 120, 210]], [1, [59, 130, 255]],
];

/** Colour of an ember at age fraction f (0 = newborn and hot, 1 = cooled to the logo's blue). */
export function emberRgb(f: number): [number, number, number] {
  const x = Math.min(1, Math.max(0, f));
  for (let i = 1; i < STOPS.length; i++) {
    if (x <= STOPS[i][0]) {
      const [a, ca] = STOPS[i - 1];
      const [b, cb] = STOPS[i];
      const k = (x - a) / (b - a);
      return [0, 1, 2].map((j) => Math.round(ca[j] + (cb[j] - ca[j]) * k)) as [number, number, number];
    }
  }
  return STOPS[STOPS.length - 1][1];
}

export function emberAlpha(f: number, intensity = 1): number {
  const x = Math.min(1, Math.max(0, f));
  return Math.sin(Math.PI * x) * 0.6 * Math.min(1, Math.max(0, intensity));   // fades in, peaks mid-life, fades out
}

export function drawEmbers(ctx: CanvasRenderingContext2D, es: Ember[], w: number, h: number, intensity = 1): void {
  ctx.clearRect(0, 0, w, h);
  ctx.globalCompositeOperation = "lighter";
  for (const e of es) {
    const f = e.age / e.life;
    const a = emberAlpha(f, intensity);
    if (a <= 0.005) continue;
    const [r, g, b] = emberRgb(f);
    ctx.fillStyle = `rgba(${r},${g},${b},${(a * 0.18).toFixed(3)})`;   // soft halo
    ctx.beginPath(); ctx.arc(e.x, e.y, e.r * 3.2, 0, Math.PI * 2); ctx.fill();
    ctx.fillStyle = `rgba(${r},${g},${b},${a.toFixed(3)})`;           // bright core
    ctx.beginPath(); ctx.arc(e.x, e.y, e.r, 0, Math.PI * 2); ctx.fill();
  }
  ctx.globalCompositeOperation = "source-over";
}
