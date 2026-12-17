import { useState } from "react";
import { motion } from "framer-motion";
import { Ban, Check, ChevronDown, ChevronRight, Circle, Copy, ListChecks, Loader2, Minus, X } from "lucide-react";
import type { RunView, StepView } from "../lib/api";
import { useNav } from "../lib/nav";
import { useMotion } from "../lib/motion";
import { parseToolTestReport } from "../lib/toolActivity";

const INTENT: Record<string, string> = {
  chat: "Chat", coding_help: "Coding help", build_app: "Build an app", build_tool: "Build a tool",
  analyze_files: "Analyze files", modify_project: "Modify a project", debug: "Debug",
  organize_files: "Organize files", automate: "Automate a task",
};
const STATUS: Record<string, { label: string; tone: string }> = {
  planning: { label: "Planning", tone: "text-soft" }, running: { label: "Running", tone: "text-soft" },
  completed: { label: "Completed", tone: "text-ok" }, partial: { label: "Partly done", tone: "text-warn" },
  blocked: { label: "Not available yet", tone: "text-warn" }, failed: { label: "Failed", tone: "text-bad" },
  cancelled: { label: "Stopped", tone: "text-mute" },
};

function StepIcon({ status }: { status: StepView["status"] }) {
  const cls = "mt-0.5 shrink-0";
  if (status === "done") return <Check size={15} strokeWidth={2} className={`${cls} text-ok`} aria-label="Done" />;
  if (status === "failed") return <X size={15} strokeWidth={2} className={`${cls} text-bad`} aria-label="Failed" />;
  if (status === "skipped") return <Minus size={15} strokeWidth={1.8} className={`${cls} text-mute`} aria-label="Skipped" />;
  if (status === "blocked") return <Ban size={15} strokeWidth={1.8} className={`${cls} text-warn`} aria-label="Not available yet" />;
  if (status === "running") return <Loader2 size={15} strokeWidth={2} className={`${cls} animate-spin text-soft`} /* taste-skill-ignore: progress indicator for a running step */ aria-label="Running" />;
  return <Circle size={15} strokeWidth={1.6} className={`${cls} text-mute`} aria-label="Waiting" />;
}

function StepRow({ step, index, animate, shift }: { step: StepView; index: number; animate: boolean; shift: number }) {
  const [open, setOpen] = useState(false);
  const [copied, setCopied] = useState(false);
  const argText = step.tool ? Object.values(step.args).map((v) => (typeof v === "string" ? v : JSON.stringify(v))).join(", ") : "";
  const meta = [step.tool ? `${step.tool}${argText ? ` · ${argText}` : ""}` : null,
    step.summary || null, step.duration_ms > 0 ? `${(step.duration_ms / 1000).toFixed(1)}s` : null].filter(Boolean).join(" · ");
  const canOpen = !!step.detail;
  const codeSource = step.title === "Write the code" && !!step.detail;
  const testReport = parseToolTestReport(step.title, step.detail);
  const copySource = async () => {
    try {
      await navigator.clipboard.writeText(step.detail);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    } catch {
      setCopied(false);
    }
  };
  return (
    <motion.li className="py-1.5" initial={animate ? { opacity: 0, x: -shift } : false} animate={{ opacity: 1, x: 0 }} transition={{ delay: animate ? Math.min(index, 6) * 0.06 : 0, duration: 0.22 }}>
      <div className="flex items-start gap-3">
        <StepIcon status={step.status} />
        <div className="min-w-0 flex-1">
          <p className="text-[13.5px] leading-snug">{step.title}</p>
          {meta && <p className="mt-0.5 truncate text-xs text-mute" title={meta}>{meta}</p>}
        </div>
        {canOpen && <div className="flex shrink-0 items-center gap-1">
          {codeSource && <button type="button" onClick={copySource} className="flex items-center gap-1 rounded-md px-2 py-0.5 text-xs text-mute transition-colors hover:bg-raised hover:text-white" aria-label="Copy generated Python code">
            <Copy size={13} aria-hidden />{copied ? "Copied" : "Copy code"}
          </button>}
          <button type="button" onClick={() => setOpen((o) => !o)} aria-expanded={open}
            className="shrink-0 rounded-md px-2 py-0.5 text-xs text-mute transition-colors hover:bg-raised hover:text-white">
            {open ? "Hide" : codeSource ? "View code" : testReport ? "View tests" : "Output"}
          </button>
        </div>}
      </div>
      {open && codeSource && <pre className="code-literal ml-7 mt-2 max-h-[36rem] overflow-auto rounded-lg bg-raised p-4 text-xs leading-relaxed"><code>{step.detail}</code></pre>}
      {open && testReport && <ul className="ml-7 mt-2 space-y-2">
        {testReport.results.map((result, i) => <li key={`${result.kind}-${i}`} className="rounded-lg bg-raised p-3 text-xs">
          <div className="flex flex-wrap items-center gap-2">
            <span className={`rounded-full px-2 py-0.5 font-medium ${result.passed ? "bg-emerald-950 text-emerald-300" : "bg-red-950 text-red-300"}`}>{result.passed ? "Passed" : "Failed"}</span>
            <span className="text-mute">{result.kind === "requirement" ? "Requirement-derived edge check" : result.kind === "contract" ? "Independent contract check" : "Generated test"}</span>
            <span className="font-medium text-soft">{result.description}</span>
          </div>
          <p className="mt-2 text-mute">Arguments</p><pre className="mt-0.5 whitespace-pre-wrap break-words text-soft">{JSON.stringify(result.args, null, 2)}</pre>
          <p className="mt-2 text-mute">Expected</p><pre className="mt-0.5 max-h-40 overflow-auto whitespace-pre-wrap break-words text-soft">{JSON.stringify(result.expected, null, 2)}</pre>
          <p className="mt-2 text-mute">Actual</p><pre className="mt-0.5 max-h-40 overflow-auto whitespace-pre-wrap break-words text-soft">{JSON.stringify(result.actual, null, 2)}</pre>
          {!result.passed && <p className="mt-2 text-red-300">Failure reason: {result.error || "Output differs from expected"}</p>}
        </li>)}
      </ul>}
      {open && testReport?.warning && <p className="ml-7 mt-2 text-xs text-warn">{testReport.warning}</p>}
      {open && !codeSource && !testReport && <pre className="code-literal ml-7 mt-2 max-h-56 overflow-auto rounded-lg bg-raised p-3 text-xs">{step.detail}</pre>}
    </motion.li>
  );
}

/** Live activity for one agent turn: the plan, each step's status, and what the tools returned. */
export default function ActivityCard({ run }: { run: RunView }) {
  const [open, setOpen] = useState(true);
  const st = STATUS[run.status] ?? STATUS.running;
  const done = run.steps.filter((s) => s.status === "done").length;
  const { openTool, openProject } = useNav();
  const { effective } = useMotion();
  const live = effective !== "off" && (run.status === "running" || run.status === "planning");
  const shift = effective === "full" ? 6 : 3;
  const toolResult = run.intent === "build_tool" ? run.steps.find((s) => s.status === "done" && typeof s.args?.tool === "string") : undefined;
  const drafted = toolResult?.args.tool;
  const project = run.intent === "build_app" ? run.steps.find((s) => s.status === "done" && typeof s.args?.project === "string")?.args.project : undefined;
  return (
    <div className="mb-4 rounded-2xl bg-surface px-4 py-3">
      <button type="button" onClick={() => setOpen((o) => !o)} aria-expanded={open} className="flex w-full items-center gap-2.5 text-left">
        <ListChecks size={16} strokeWidth={1.6} className="shrink-0 text-mute" aria-hidden />
        <span className="min-w-0 flex-1 truncate text-sm font-medium">{INTENT[run.intent] ?? run.intent}</span>
        <span className="shrink-0 text-xs text-mute">{done}/{run.steps.length} steps</span>
        <span className={`shrink-0 text-xs ${st.tone}`}>{st.label}</span>
        {open ? <ChevronDown size={15} className="shrink-0 text-mute" aria-hidden /> : <ChevronRight size={15} className="shrink-0 text-mute" aria-hidden />}
      </button>
      {open && (
        <div className="mt-2">
          {run.goal && <p className="text-[13px] text-soft">{run.goal}</p>}
          {run.note && <p className="mt-2 text-xs text-warn">{run.note}</p>}
          <ul className="mt-2">{run.steps.map((s, i) => <StepRow key={s.id} step={s} index={i} animate={live} shift={shift} />)}</ul>
          {typeof project === "string" && (
            <button type="button" onClick={() => openProject(project)}
              className="mt-3 flex h-9 items-center rounded-full bg-white px-4 text-sm font-medium text-black">
              Open {project} in Projects
            </button>
          )}
          {typeof drafted === "string" && (
            <button type="button" onClick={() => openTool(drafted)}
              className="mt-3 flex h-9 items-center rounded-full bg-white px-4 text-sm font-medium text-black">
              {toolResult?.args?.candidate ? `Review ${drafted} candidate in Tools` : `Review ${drafted} in Tools`}
            </button>
          )}
        </div>
      )}
    </div>
  );
}
