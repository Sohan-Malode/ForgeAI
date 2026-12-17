/** Rules for attaching files (pure, so they can be tested). The server enforces the same limits again. */
export const MAX_FILES = 3;
export const MAX_BYTES = 25_000_000;
export const EXTENSIONS = [".pdf", ".docx", ".xlsx", ".csv", ".tsv", ".json", ".txt", ".md", ".py", ".js", ".mjs", ".ts", ".tsx", ".jsx", ".html", ".css", ".xml",
  ".yaml", ".yml", ".toml", ".ini", ".log", ".sql", ".sh", ".bat", ".c", ".cpp", ".h", ".java", ".go", ".rs", ".rb", ".php", ".cs", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"];
export const ACCEPT = EXTENSIONS.join(",");

export const extensionOf = (name: string): string => { const i = name.lastIndexOf("."); return i > 0 ? name.slice(i).toLowerCase() : ""; };

export function sizeLabel(n: number): string {
  return n < 1024 ? `${n} B` : n < 1_048_576 ? `${(n / 1024).toFixed(0)} KB` : `${(n / 1_048_576).toFixed(1)} MB`;
}

/** Why a file cannot be attached, or null if it can. `already` = files already attached to this message. */
export function checkFile(file: { name: string; size: number }, already: number): string | null {
  if (already >= MAX_FILES) return `You can attach up to ${MAX_FILES} files to one message.`;
  if (!EXTENSIONS.includes(extensionOf(file.name))) return "That file type is not supported.";
  if (file.size === 0) return "The file is empty.";
  if (file.size > MAX_BYTES) return `The file is larger than ${MAX_BYTES / 1_000_000} MB.`;
  return null;
}

export type FileGroup = "document" | "table" | "image";
export function groupOf(kind: string): FileGroup { return kind === "image" ? "image" : kind === "csv" || kind === "xlsx" ? "table" : "document"; }
