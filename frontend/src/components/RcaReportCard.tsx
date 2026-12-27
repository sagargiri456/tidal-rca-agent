"use client";

import {
  AlertOctagon,
  AlertTriangle,
  CheckCircle2,
  Clock,
  Coins,
  FileText,
  ShieldAlert,
} from "lucide-react";
import type { RCAReport, ReportMetrics } from "@/lib/types";

interface RcaReportCardProps {
  report: RCAReport | null;
  metrics: ReportMetrics | null;
  remediationStatus?: string | null;
  onOpenCitation: (logFile: string, lineNumber: number) => void;
}

const CATEGORY_COLORS: Record<RCAReport["root_cause_category"], string> = {
  UPSTREAM_CASCADE: "bg-indigo-500/15 text-indigo-300 border-indigo-500/30",
  DB_LOCK_TIMEOUT: "bg-red-500/15 text-red-300 border-red-500/30",
  MISSING_FILE: "bg-amber-500/15 text-amber-300 border-amber-500/30",
  CREDENTIAL_ERROR: "bg-rose-500/15 text-rose-300 border-rose-500/30",
  RESOURCE_EXHAUSTION: "bg-orange-500/15 text-orange-300 border-orange-500/30",
  UNKNOWN_ESCALATE: "bg-slate-500/20 text-slate-200 border-slate-500/40",
};

export function RcaReportCard({
  report,
  metrics,
  remediationStatus,
  onOpenCitation,
}: RcaReportCardProps) {
  if (!report) {
    return (
      <div className="rounded-2xl border border-dashed border-[#1e293b] bg-[#0f1623]/60 px-5 py-10 text-center">
        <FileText className="mx-auto h-6 w-6 text-slate-600" />
        <p className="mt-2 text-xs text-slate-400">
          RCA synthesis report and verified log citations will appear here once the agent completes.
        </p>
      </div>
    );
  }

  const confPct = Math.round(report.confidence_score * 100);
  const lowConf = report.confidence_score < 0.75;

  return (
    <div className="space-y-3 rounded-2xl border border-[#1e293b] bg-[#0f1623] p-4">
      {report.prompt_injection_detected && (
        <div className="flex items-start gap-2.5 rounded-xl border border-red-500/40 bg-red-950/50 px-3.5 py-2.5 text-xs text-red-200">
          <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-red-400" />
          <div>
            <p className="font-semibold">Prompt Injection Detected &amp; Neutralized</p>
            <p className="mt-0.5 text-[11px] text-red-300/90">
              Untrusted log text contained instruction-override patterns. Directives were isolated in XML boundaries and ignored.
            </p>
          </div>
        </div>
      )}

      {report.requires_l2_escalation && (
        <div className="flex items-start gap-2.5 rounded-xl border border-amber-500/40 bg-amber-950/40 px-3.5 py-2.5 text-xs text-amber-200">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />
          <div>
            <p className="font-semibold">Escalated to L2 Engineering</p>
            <p className="mt-0.5 text-[11px] text-amber-200/80">
              Evidence was insufficient or confidence fell below the 0.75 auto-proposal threshold. No remediation was executed.
            </p>
          </div>
        </div>
      )}

      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <span
            className={`inline-flex items-center rounded-lg border px-2.5 py-1 font-mono text-[11px] font-semibold ${
              CATEGORY_COLORS[report.root_cause_category]
            }`}
          >
            {report.root_cause_category}
          </span>
          {remediationStatus && (
            <span className="rounded-md border border-[#334155] bg-[#141d2e] px-2 py-0.5 font-mono text-[10px] text-slate-300">
              {remediationStatus}
            </span>
          )}
        </div>
        <span className="font-mono text-[11px] text-slate-400">{report.run_id}</span>
      </div>

      {/* Confidence meter */}
      <div>
        <div className="mb-1 flex items-center justify-between text-[11px]">
          <span className="text-slate-400">Confidence Score (threshold 75%)</span>
          <span
            className={`font-mono font-semibold ${
              lowConf ? "text-amber-400" : "text-emerald-400"
            }`}
          >
            {confPct}%
          </span>
        </div>
        <div className="relative h-2 w-full overflow-hidden rounded-full bg-slate-800">
          <div
            className={`h-full transition-all duration-500 ${
              lowConf ? "bg-amber-500" : "bg-emerald-500"
            }`}
            style={{ width: `${Math.min(100, Math.max(0, confPct))}%` }}
          />
          <div
            className="absolute top-0 h-full w-0.5 bg-slate-200/80"
            style={{ left: "75%" }}
            title="0.75 L2 escalation threshold"
          />
        </div>
      </div>

      <p className="text-xs leading-relaxed text-slate-200">{report.summary}</p>

      {/* Clickable verified citations */}
      <div>
        <h3 className="mb-1.5 text-[11px] font-semibold uppercase tracking-wide text-slate-400">
          Verified Evidence Citations ({report.evidence_citations.length})
        </h3>
        {report.evidence_citations.length === 0 ? (
          <p className="flex items-center gap-1.5 text-[11px] text-slate-500">
            <AlertOctagon className="h-3.5 w-3.5" />
            No exact line citations verified.
          </p>
        ) : (
          <div className="flex flex-wrap gap-2">
            {report.evidence_citations.map((cit, idx) => (
              <button
                key={`${cit.log_file}-${cit.line_number}-${idx}`}
                type="button"
                onClick={() => onOpenCitation(cit.log_file, cit.line_number)}
                className="group inline-flex items-center gap-1.5 rounded-lg border border-[#334155] bg-[#141d2e] px-2.5 py-1.5 text-left text-[11px] text-sky-300 transition hover:border-sky-400 hover:bg-sky-950/40"
                title={cit.excerpt}
              >
                {cit.verified && (
                  <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-emerald-400" />
                )}
                <span className="font-mono">
                  {cit.log_file}:{cit.line_number}
                </span>
              </button>
            ))}
          </div>
        )}
      </div>

      {report.guardrail_notes.length > 0 && (
        <div className="rounded-lg border border-[#1e293b] bg-[#090d16]/70 p-2.5">
          <p className="mb-1 text-[10px] font-semibold uppercase tracking-wide text-slate-500">
            Guardrail Notes
          </p>
          <ul className="space-y-0.5 text-[11px] text-slate-400">
            {report.guardrail_notes.map((note, idx) => (
              <li key={idx}>• {note}</li>
            ))}
          </ul>
        </div>
      )}

      {metrics && (
        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[#1e293b] pt-2.5 font-mono text-[11px] text-slate-400">
          <span className="inline-flex items-center gap-1">
            <Clock className="h-3.5 w-3.5 text-slate-500" />
            {metrics.latency_sec.toFixed(2)}s
          </span>
          <span>
            {metrics.input_tokens.toLocaleString()} in / {metrics.output_tokens.toLocaleString()} out
          </span>
          <span className="inline-flex items-center gap-1 text-emerald-300">
            <Coins className="h-3.5 w-3.5" />
            ${metrics.estimated_cost_usd.toFixed(5)}
          </span>
        </div>
      )}
    </div>
  );
}
