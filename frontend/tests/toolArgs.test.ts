import assert from "node:assert/strict";
import test from "node:test";
import { buildToolArgs } from "../src/lib/toolArgs.ts";
import type { ToolParam } from "../src/lib/api.ts";

const optionalBoolean: ToolParam = { name: "enabled", type: "boolean", description: "", required: false };

test("an unset optional boolean is omitted so Python applies its default", () => {
  assert.deepEqual(buildToolArgs([optionalBoolean], {}), {});
});

test("explicit true and false values are both sent", () => {
  assert.deepEqual(buildToolArgs([optionalBoolean], { enabled: true }), { enabled: true });
  assert.deepEqual(buildToolArgs([optionalBoolean], { enabled: false }), { enabled: false });
});

test("an unset required boolean remains false", () => {
  assert.deepEqual(buildToolArgs([{ ...optionalBoolean, required: true }], {}), { enabled: false });
});
