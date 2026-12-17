import type { ToolParam } from "./api";

export function buildToolArgs(toolParams: ToolParam[], vals: Record<string, string | boolean>): Record<string, unknown> | string {
  const out: Record<string, unknown> = {};
  for (const p of toolParams) {
    const v = vals[p.name];
    if (p.type === "boolean") {
      if (p.required || typeof v === "boolean") out[p.name] = v === true;
      continue;
    }
    const text = typeof v === "string" ? v : "";
    if (text === "" && !(p.type === "string" && p.required)) {
      if (p.required) return `'${p.name}' is required`;
      continue;
    }
    if (p.type === "number" || p.type === "integer") {
      const n = Number(text);
      if (Number.isNaN(n)) return `'${p.name}' must be a number`;
      out[p.name] = n;
    } else if (p.type === "list" || p.type === "object") {
      try { out[p.name] = JSON.parse(text); } catch { return `'${p.name}' must be valid JSON`; }
    } else out[p.name] = text;
  }
  return out;
}
