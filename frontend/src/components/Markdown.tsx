import { Children, isValidElement, memo, useState, type ComponentPropsWithoutRef, type ReactNode } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import rehypeHighlight from "rehype-highlight";
import { Check, Copy } from "lucide-react";
import "highlight.js/styles/github-dark.css";

// Hoisted so the arrays keep identity across renders.
const REMARK = [remarkGfm];
const REHYPE: [typeof rehypeHighlight, { detect: boolean; ignoreMissing: boolean }][] = [[rehypeHighlight, { detect: false, ignoreMissing: true }]];

function textOf(node: ReactNode): string {
  if (node == null || typeof node === "boolean") return "";
  if (typeof node === "string" || typeof node === "number") return String(node);
  if (Array.isArray(node)) return node.map(textOf).join("");
  if (isValidElement(node)) return textOf((node.props as { children?: ReactNode }).children);
  return "";
}
function languageOf(children: ReactNode): string {
  const el = Children.toArray(children)[0];
  if (isValidElement(el)) {
    const m = /language-([\w+-]+)/.exec((el.props as { className?: string }).className ?? "");
    if (m) return m[1];
  }
  return "";
}

function Pre({ children }: ComponentPropsWithoutRef<"pre">) {
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(textOf(children).replace(/\n$/, ""));
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch { /* clipboard unavailable */ }
  };
  return (
    <div className="my-4 overflow-hidden rounded-xl bg-surface">
      <div className="flex h-9 items-center justify-between pl-4 pr-2 text-xs text-mute">
        <span>{languageOf(children) || "code"}</span>
        <button type="button" onClick={copy} aria-label="Copy code"
          className="flex h-7 items-center gap-1.5 rounded-md px-2 transition-colors hover:bg-raised hover:text-white">
          {copied ? <Check size={14} strokeWidth={1.8} /> : <Copy size={14} strokeWidth={1.8} />}
          {copied ? "Copied" : "Copy"}
        </button>
      </div>
      <pre className="overflow-x-auto px-4 pb-4 text-[13px] leading-relaxed">{children}</pre>
    </div>
  );
}

function A({ href, children }: ComponentPropsWithoutRef<"a">) {
  return <a href={href} target="_blank" rel="noopener noreferrer">{children}</a>;
}
const COMPONENTS = { pre: Pre, a: A };

/** Renders model output. Raw HTML is never rendered (react-markdown default). */
const Markdown = memo(function Markdown({ text }: { text: string }) {
  return (
    <div className="md">
      <ReactMarkdown remarkPlugins={REMARK} rehypePlugins={REHYPE} components={COMPONENTS}>{text}</ReactMarkdown>
    </div>
  );
});
export default Markdown;
