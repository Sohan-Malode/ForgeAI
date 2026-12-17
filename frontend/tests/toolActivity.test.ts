import assert from "node:assert/strict";
import test from "node:test";
import { parseToolTestReport } from "../src/lib/toolActivity.ts";

test("tool test activity exposes named generated and independent checks with failure details", () => {
  const report = {
    passed: 2,
    total: 3,
    ok: false,
    results: [
      { kind: "generated", description: "empty input", passed: false, args: { text: "" }, expected: 0, actual: 1, error: "output differs from expected", duration_ms: 3 },
      { kind: "contract", description: "Return contract for generated case 'empty input'", passed: true, args: { text: "" }, expected: "JSON value", actual: "1", error: null, duration_ms: 0 },
      { kind: "requirement", description: "Requirement edge: empty string for 'text'", passed: true, args: { text: "" }, expected: 0, actual: 0, error: null, duration_ms: 1 },
    ],
    warning: null,
  };
  const parsed = parseToolTestReport("Run the tests", JSON.stringify(report));
  assert.equal(parsed?.results[0].description, "empty input");
  assert.equal(parsed?.results[0].passed, false);
  assert.equal(parsed?.results[0].expected, 0);
  assert.equal(parsed?.results[0].actual, 1);
  assert.equal(parsed?.results[0].error, "output differs from expected");
  assert.equal(parsed?.results[1].kind, "contract");
  assert.equal(parsed?.results[2].kind, "requirement");
  assert.equal(parseToolTestReport("Write the code", JSON.stringify(report)), null);
});
