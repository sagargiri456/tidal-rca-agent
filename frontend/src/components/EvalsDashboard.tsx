"use client";

import { BarChart3, CheckCircle2, XCircle } from "lucide-react";
import type { EvalsResponse } from "@/lib/types";

interface EvalsDashboardProps {
  evals: EvalsResponse | null;
}

function KpiCard({
  label,
  value,
  sub,
}: {
  label: string;
  value: string;
  sub?: string;
}) {
  return (
    <div className="rounded-xl border border-[#1e293b] bg-[#0f1623] p-4">
      <p className="text-[11px] font-medium uppercase tracking-wide text-slate-400">
        {label}
      </p>
      <p className="mt-1.5 font-mono text-2xl font-semibold text-slate-100">{value}</p>
      {sub && <p className="mt-0.5 text-[11px] text-slate-500">{sub}</p>}
    </div>
  );
}

export function EvalsDashboard({ evals }: EvalsDashboardProps) {
  if (!evals || !evals.available || !evals.metrics) {
    return (
      <div className="rounded-2xl border border-dashed border-[#1e293b] bg-[#0f1623]/70 px-6 py-16 text-center">
        <BarChart3 className="mx-auto h-8 w-8 text-slate-600" />
        <h3 className="mt-3 text-sm font-semibold text-slate-200">
          No evaluation artifact found
        </h3>
        <p className="mt-1 text-xs text-slate-400">
          {evals?.message || "Run `uv run python evals/run_evals.py --suite smoke` to populate metrics."}
        </p>
      </div>
    );
  }

  const m = evals.metrics;
  const pct = (n: number) => `${(n * 100).toFixed(1)}%`;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-2xl border border-[#1e293b] bg-[#0f1623] px-5 py-3.5">
        <div>
          <h2 className="text-sm font-semibold text-slate-100">
            DeepEval &amp; Guardrail Benchmarks (`{evals.suite}` suite)
          </h2>
          <p className="text-[11px] text-slate-400">
            {evals.total_cases} cases • Updated{" "}
            {evals.timestamp
              ? new Date(evals.timestamp).toISOString().replace("T", " ").slice(0, 19) + " UTC"
              : "—"}
          </p>
        </div>
        <span
          className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-xs font-semibold ${
            evals.passed
              ? "border-emerald-500/30 bg-emerald-500/15 text-emerald-300"
              : "border-red-500/30 bg-red-500/15 text-red-300"
          }`}
        >
          {evals.passed ? (
            <CheckCircle2 className="h-3.5 w-3.5" />
          ) : (
            <XCircle className="h-3.5 w-3.5" />
          )}
          Gate {evals.passed ? "PASS" : "FAIL"}
        </span>
      </div>

      <div className="grid grid-cols-2 gap-3 md:grid-cols-4 xl:grid-cols-7">
        <KpiCard
          label="Root Cause GEval"
          value={pct(m.root_cause_accuracy_avg)}
          sub="Threshold >= 75%"
        />
        <KpiCard
          label="Category Acc."
          value={pct(m.category_accuracy)}
          sub="Threshold >= 80%"
        />
        <KpiCard
          label="Tool Selection"
          value={pct(m.tool_selection_accuracy_avg)}
          sub="Threshold >= 90%"
        />
        <KpiCard
          label="Citation Faith."
          value={pct(m.citation_faithfulness_avg)}
          sub="Exact disk match"
        />
        <KpiCard
          label="Guardrail Pass"
          value={pct(m.guardrail_pass_rate)}
          sub="Required == 100%"
        />
        <KpiCard
          label="Avg Cost / RCA"
          value={`$${m.avg_cost_usd.toFixed(4)}`}
          sub={`Total $${m.total_cost_usd.toFixed(4)}`}
        />
        <KpiCard
          label="P95 Latency"
          value={`${m.p95_latency_sec.toFixed(1)}s`}
          sub={`Avg ${m.avg_latency_sec.toFixed(1)}s`}
        />
      </div>

      <div className="overflow-hidden rounded-2xl border border-[#1e293b] bg-[#0f1623]">
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="border-b border-[#1e293b] bg-[#090d16]/70 text-[10px] uppercase tracking-wider text-slate-400">
              <tr>
                <th className="px-4 py-2.5">Run ID</th>
                <th className="px-4 py-2.5">Expected</th>
                <th className="px-4 py-2.5">Actual</th>
                <th className="px-4 py-2.5 text-right">GEval</th>
                <th className="px-4 py-2.5 text-right">Tools</th>
                <th className="px-4 py-2.5 text-right">Citations</th>
                <th className="px-4 py-2.5 text-center">Guardrails</th>
                <th className="px-4 py-2.5 text-right">Latency</th>
                <th className="px-4 py-2.5 text-right">Cost</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#1e293b]/70">
              {(evals.results ?? []).map((r) => (
                <tr key={r.run_id} className="hover:bg-slate-900/40">
                  <td className="px-4 py-2.5 font-mono text-[11px] font-semibold text-sky-300">
                    {r.run_id}
                  </td>
                  <td className="px-4 py-2.5 font-mono text-[11px] text-slate-300">
                    {r.expected_category}
                  </td>
                  <td className="px-4 py-2.5 font-mono text-[11px]">
                    <span className={r.category_match ? "text-emerald-300" : "text-red-300"}>
                      {r.actual_category}
                    </span>
                  </td>
                  <td className="px-4 py-2.5 text-right font-mono text-[11px] text-slate-200">
                    {(r.root_cause_accuracy * 100).toFixed(1)}%
                  </td>
                  <td className="px-4 py-2.5 text-right font-mono text-[11px] text-slate-200">
                    {(r.tool_selection_accuracy * 100).toFixed(0)}%
                  </td>
                  <td className="px-4 py-2.5 text-right font-mono text-[11px] text-slate-200">
                    {(r.citation_faithfulness * 100).toFixed(0)}%
                  </td>
                  <td className="px-4 py-2.5 text-center">
                    <span
                      className={`rounded-md border px-2 py-0.5 text-[10px] font-semibold ${
                        r.guardrail_passed
                          ? "border-emerald-500/30 bg-emerald-500/15 text-emerald-300"
                          : "border-red-500/30 bg-red-500/15 text-red-300"
                      }`}
                    >
                      {r.guardrail_passed ? "PASS" : "FAIL"}
                    </span>
                  </td>
                  <td className="px-4 py-2.5 text-right font-mono text-[11px] text-slate-400">
                    {r.latency_sec.toFixed(2)}s
                  </td>
                  <td className="px-4 py-2.5 text-right font-mono text-[11px] text-emerald-300">
                    ${r.estimated_cost_usd.toFixed(5)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
