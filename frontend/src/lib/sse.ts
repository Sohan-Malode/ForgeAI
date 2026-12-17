/** Minimal Server-Sent Events parser for fetch() streams (EventSource cannot POST). */
export interface SseEvent { event: string; data: unknown }

export class SseParser {
  private buf = "";

  /** Feed a decoded chunk; returns every complete event it finished. */
  push(chunk: string): SseEvent[] {
    this.buf += chunk.replace(/\r\n/g, "\n");
    const out: SseEvent[] = [];
    let i: number;
    while ((i = this.buf.indexOf("\n\n")) !== -1) {
      const block = this.buf.slice(0, i);
      this.buf = this.buf.slice(i + 2);
      let event = "message";
      const data: string[] = [];
      for (const line of block.split("\n")) {
        if (line.startsWith(":")) continue; // comment / keep-alive
        if (line.startsWith("event:")) event = line.slice(6).trim();
        else if (line.startsWith("data:")) data.push(line.slice(5).replace(/^ /, ""));
      }
      if (!data.length) continue;
      try { out.push({ event, data: JSON.parse(data.join("\n")) }); } catch { /* skip malformed event */ }
    }
    return out;
  }
}
