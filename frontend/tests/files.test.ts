import { test } from "node:test";
import assert from "node:assert/strict";
import { ACCEPT, MAX_BYTES, MAX_FILES, checkFile, extensionOf, groupOf, sizeLabel } from "../src/lib/files.ts";

test("only supported, non-empty, reasonably sized files are accepted, at most three per message", () => {
  assert.equal(checkFile({ name: "report.PDF", size: 1000 }, 0), null);
  assert.equal(checkFile({ name: "photo.jpeg", size: MAX_BYTES }, 2), null);
  assert.match(checkFile({ name: "a.pdf", size: 10 }, MAX_FILES)!, /up to 3 files/);
  assert.match(checkFile({ name: "virus.exe", size: 10 }, 0)!, /not supported/);
  for (const bad of ["macro.docm", "sheet.xlsm", "archive.zip", "noextension", "script.bat.exe", ".pdf"]) assert.ok(checkFile({ name: bad, size: 10 }, 0), bad);
  assert.match(checkFile({ name: "a.csv", size: 0 }, 0)!, /empty/);
  assert.match(checkFile({ name: "a.csv", size: MAX_BYTES + 1 }, 0)!, /larger than 25 MB/);
});

test("helpers", () => {
  assert.equal(extensionOf("a.b.TXT"), ".txt"); assert.equal(extensionOf("none"), ""); assert.equal(extensionOf(".hidden"), "");
  assert.equal(sizeLabel(500), "500 B"); assert.equal(sizeLabel(2048), "2 KB"); assert.equal(sizeLabel(3_145_728), "3.0 MB");
  assert.equal(groupOf("image"), "image"); assert.equal(groupOf("xlsx"), "table"); assert.equal(groupOf("csv"), "table"); assert.equal(groupOf("pdf"), "document");
  assert.ok(ACCEPT.includes(".pdf") && ACCEPT.includes(".png") && !ACCEPT.includes(".exe"));
});
