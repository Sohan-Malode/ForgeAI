import { test } from "node:test";
import assert from "node:assert/strict";
import { createEmbers, drawEmbers, emberAlpha, emberRgb, resizeEmbers, stepEmbers } from "../src/lib/embers.ts";

function seeded(seed: number) { let a = seed; return () => { a |= 0; a = (a + 0x6d2b79f5) | 0; let t = Math.imul(a ^ (a >>> 15), 1 | a); t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t; return ((t ^ (t >>> 14)) >>> 0) / 4294967296; }; }

test("embers stay in bounds, recycle, and never produce NaN over a long run", () => {
  const rng = seeded(7), w = 800, h = 500, es = createEmbers(60, w, h, rng);
  assert.equal(es.length, 60);
  for (let i = 0; i < 6000; i++) {          // 100 simulated seconds
    stepEmbers(es, 1 / 60, w, h, i / 60, rng);
    for (const e of es) {
      assert.ok(Number.isFinite(e.x) && Number.isFinite(e.y) && Number.isFinite(e.age));
      assert.ok(e.x > -30 && e.x < w + 30 && e.y > -30 && e.y < h + 60, `out of bounds: ${e.x},${e.y}`);
      assert.ok(e.age >= 0 && e.age <= e.life + 0.1);
    }
  }
});

test("colours cool from hot orange to the logo blue and stay valid", () => {
  assert.deepEqual(emberRgb(0), [255, 196, 90]); assert.deepEqual(emberRgb(1), [59, 130, 255]);
  assert.deepEqual(emberRgb(-5), emberRgb(0)); assert.deepEqual(emberRgb(9), emberRgb(1));
  for (let f = 0; f <= 1; f += 0.01) for (const c of emberRgb(f)) assert.ok(c >= 0 && c <= 255 && Number.isInteger(c));
  assert.ok(emberRgb(0.35)[0] > emberRgb(0.35)[2]); assert.ok(emberRgb(0.95)[2] > emberRgb(0.95)[0]);   // orange early, blue late
});

test("alpha fades in and out and respects intensity", () => {
  assert.equal(emberAlpha(0), 0); assert.ok(Math.abs(emberAlpha(1)) < 1e-9); assert.ok(emberAlpha(0.5) > emberAlpha(0.1));
  assert.ok(emberAlpha(0.5, 0.5) < emberAlpha(0.5, 1)); assert.equal(emberAlpha(0.5, 0), 0); assert.ok(emberAlpha(0.5, 9) <= 0.6 + 1e-9);
});

test("drawing issues sane canvas calls and restores the compositing mode", () => {
  const calls: string[] = []; const fills: string[] = [];
  const ctx = { clearRect: () => calls.push("clear"), beginPath: () => {}, arc: (x: number, y: number, r: number) => { assert.ok(Number.isFinite(x + y + r) && r > 0); calls.push("arc"); },
    fill: () => calls.push("fill"), set fillStyle(v: string) { fills.push(v); }, globalCompositeOperation: "source-over" } as unknown as CanvasRenderingContext2D;
  const rng = seeded(3); const es = createEmbers(20, 400, 300, rng); drawEmbers(ctx, es, 400, 300, 1);
  assert.equal(calls[0], "clear"); assert.ok(calls.filter((c) => c === "arc").length > 0); assert.equal((ctx as { globalCompositeOperation: string }).globalCompositeOperation, "source-over");
  for (const f of fills) assert.match(f, /^rgba\(\d{1,3},\d{1,3},\d{1,3},(0|0?\.\d+|1)\)$/);
  drawEmbers(ctx, [], 400, 300, 1);   // nothing to draw is fine
});

test("resizing keeps the same sparks (no restart), rescales them, and only adds or drops to match the density", () => {
  const rng = seeded(11), es = createEmbers(30, 800, 500, rng);
  const before = es.map((e) => ({ x: e.x, y: e.y, age: e.age, life: e.life }));
  const same = resizeEmbers(es, 30, 800, 500, 800, 500, rng);          // same size: untouched
  same.forEach((e, i) => { assert.equal(e.x, before[i].x); assert.equal(e.y, before[i].y); assert.equal(e.age, before[i].age); });
  const bigger = resizeEmbers(same, 45, 800, 500, 1600, 1000, rng);    // double size, more sparks
  assert.equal(bigger.length, 45);
  for (let i = 0; i < 30; i++) { assert.equal(bigger[i].x, before[i].x * 2); assert.equal(bigger[i].y, before[i].y * 2); assert.equal(bigger[i].age, before[i].age); assert.equal(bigger[i].life, before[i].life); }
  const smaller = resizeEmbers(bigger, 10, 1600, 1000, 400, 250, rng); // shrink: fewer sparks, survivors keep their age
  assert.equal(smaller.length, 10);
  for (let i = 0; i < 10; i++) assert.equal(smaller[i].age, before[i].age);
  assert.equal(resizeEmbers(smaller, 0, 400, 250, 400, 250, rng).length, 0);
  assert.equal(resizeEmbers([], 5, 0, 0, 300, 200, rng).length, 5);    // from nothing: a fresh field
});
