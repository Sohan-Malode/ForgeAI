export interface ToolTestReportRow {
  kind: "generated" | "contract" | "requirement";
  description: string;
  passed: boolean;
  args: Record<string, unknown>;
  expected: unknown;
  actual: unknown;
  error: string | null;
  duration_ms: number;
}

export interface ToolTestReport {
  passed: number;
  total: number;
  ok: boolean;
  results: ToolTestReportRow[];
  warning?: string | null;
}

export function parseToolTestReport(title: string, detail: string): ToolTestReport | null {
  if (title !== "Run the tests") return null;
  try {
    const value: unknown = JSON.parse(detail);
    if (!value || typeof value !== "object") return null;
    const report = value as Partial<ToolTestReport>;
    if (!Array.isArray(report.results) || typeof report.passed !== "number" || typeof report.total !== "number") return null;
    return report as ToolTestReport;
  } catch {
    return null;
  }
}
