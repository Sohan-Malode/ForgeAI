import type { ReactNode } from "react";
import { FileText, Image as ImageIcon, Table, X } from "lucide-react";
import { groupOf, sizeLabel } from "../lib/files";

export function Section({ title, children }: { title: string; children: ReactNode }) {
  return <section className="mt-8"><h3 className="mb-3 text-[13px] text-mute">{title}</h3>{children}</section>;
}

/** Pill button. `primary` = white-on-black (the one main action), `danger` = destructive. */
export const Pill = ({ children, onClick, disabled, primary, danger }: { children: ReactNode; onClick: () => void; disabled?: boolean; primary?: boolean; danger?: boolean }) => (
  <button type="button" onClick={onClick} disabled={disabled}
    className={`flex h-9 items-center rounded-full px-4 text-sm font-medium transition-opacity disabled:cursor-not-allowed disabled:opacity-40 ${
      primary ? "bg-white text-black" : danger ? "bg-raised text-bad" : "bg-raised text-ink hover:bg-[#23272e]"}`}>{children}</button>
);

/** A fenced code block that cannot be broken by backticks inside the code. */
export const fenced = (code: string, lang = "") => {
  const longest = Math.max(2, ...(code.match(/`+/g) ?? []).map((m) => m.length));
  const fence = "`".repeat(longest + 1);
  return `${fence}${lang}\n${code}\n${fence}`;
};

/** An on/off switch. */
export function Toggle({ checked, onChange, label, disabled }: { checked: boolean; onChange: (v: boolean) => void; label: string; disabled?: boolean }) {
  return (
    <button type="button" role="switch" aria-checked={checked} aria-label={label} disabled={disabled} onClick={() => onChange(!checked)}
      className={`relative h-6 w-11 shrink-0 rounded-full transition-colors disabled:cursor-not-allowed disabled:opacity-40 ${checked ? "bg-white" : "bg-raised"}`}>
      <span className={`absolute top-1 h-4 w-4 rounded-full transition-[left,background-color] ${checked ? "left-6 bg-black" : "left-1 bg-mute"}`} />
    </button>
  );
}

/** A small set of mutually exclusive choices. */
export function Segmented<T extends string>({ value, options, onChange, label }: { value: T; options: { value: T; label: string }[]; onChange: (v: T) => void; label: string }) {
  return (
    <div role="radiogroup" aria-label={label} className="inline-flex rounded-full bg-raised p-1">
      {options.map((o) => (
        <button key={o.value} type="button" role="radio" aria-checked={value === o.value} onClick={() => onChange(o.value)}
          className={`h-7 rounded-full px-3.5 text-[13px] transition-colors ${value === o.value ? "bg-white font-medium text-black" : "text-soft hover:text-white"}`}>{o.label}</button>
      ))}
    </div>
  );
}

/** A small chip for an attached file. Pass onRemove to make it removable (while composing). */
export function FileChip({ name, kind, size, status, error, onRemove }: { name: string; kind: string; size: number; status?: "uploading" | "ready" | "error"; error?: string; onRemove?: () => void }) {
  const Icon = { document: FileText, table: Table, image: ImageIcon }[groupOf(kind)];
  return (
    <span className={`inline-flex max-w-full items-center gap-2 rounded-full bg-raised py-1 pl-3 text-[13px] ${onRemove ? "pr-1" : "pr-3"}`} title={error ?? name}>
      <Icon size={14} strokeWidth={1.6} className={`shrink-0 ${status === "error" ? "text-bad" : "text-mute"}`} aria-hidden />
      <span className="max-w-[180px] truncate">{name}</span>
      <span className={`shrink-0 text-xs ${status === "error" ? "text-bad" : "text-mute"}`}>{status === "uploading" ? "Reading\u2026" : status === "error" ? "Failed" : sizeLabel(size)}</span>
      {onRemove && <button type="button" onClick={onRemove} aria-label={`Remove ${name}`} className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-mute hover:bg-surface hover:text-white"><X size={13} /></button>}
    </span>
  );
}
