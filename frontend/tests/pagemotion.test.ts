import { test } from "node:test";
import assert from "node:assert/strict";
import { loadingMinMs, pageEnter, welcomeEmberIntensity, type MotionLevel } from "../src/lib/pagemotion.ts";

const levels: MotionLevel[] = ["full", "subtle", "off"];

test("a page change never goes dark, so it cannot flicker", () => {
  for (const l of levels) { const p = pageEnter(l); assert.ok(p.initial.opacity >= 0.3, `${l} starts too transparent`); assert.ok(p.initial.opacity <= 1); }
});

test("Subtle is Full made smaller and quicker, and still visibly animated; Off is instant", () => {
  const full = pageEnter("full"), subtle = pageEnter("subtle"), off = pageEnter("off");
  assert.ok(subtle.initial.y > 0 && subtle.initial.y < full.initial.y);
  assert.ok(subtle.transition.duration > 0 && subtle.transition.duration < full.transition.duration);
  assert.ok(subtle.initial.opacity < 1);
  assert.deepEqual(off, { initial: { opacity: 1, y: 0 }, transition: { duration: 0 } });
});

test("Subtle keeps the embers and the loading screen, only gentler; Off removes them", () => {
  assert.ok(welcomeEmberIntensity("subtle") > 0 && welcomeEmberIntensity("subtle") < welcomeEmberIntensity("full"));
  assert.equal(welcomeEmberIntensity("off"), 0);
  assert.ok(loadingMinMs("subtle") > 0 && loadingMinMs("subtle") < loadingMinMs("full")); assert.equal(loadingMinMs("off"), 0);
});
