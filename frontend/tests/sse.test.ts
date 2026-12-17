import { test } from "node:test";
import assert from "node:assert/strict";
import { SseParser } from "../src/lib/sse.ts";

test("parses events split across arbitrary chunk boundaries", () => {
  const raw = 'event: token\ndata: {"t": "a\\nb"}\n\nevent: done\ndata: {"message_id": 3}\n\n';
  for (let size = 1; size <= raw.length; size += 7) {
    const p = new SseParser();
    const got = [];
    for (let i = 0; i < raw.length; i += size) got.push(...p.push(raw.slice(i, i + size)));
    assert.deepEqual(got, [
      { event: "token", data: { t: "a\nb" } },
      { event: "done", data: { message_id: 3 } },
    ]);
  }
});

test("ignores comments, malformed JSON and incomplete trailing events", () => {
  const p = new SseParser();
  const got = p.push(': keep-alive\n\nevent: x\ndata: {bad\n\nevent: ok\ndata: {"a":1}\n\nevent: partial\ndata: {"b"');
  assert.deepEqual(got, [{ event: "ok", data: { a: 1 } }]);
});
