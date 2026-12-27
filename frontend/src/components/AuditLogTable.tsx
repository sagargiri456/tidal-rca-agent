"use client";

import { RefreshCw } from "lucide-react";
import type { AuditLogEntry } from "@/lib/types";

interface AuditLogTableProps {
  entries: AuditLogEntry[];
  loading: boolean;
  onRefresh: () => void;
}

export function AuditLogTable({ entries, loading, onRefresh }: AuditLogTableProps) {
  return (
    <div className="overflow-hidden rounded-2xl border border-[#1e293b] bg-[#0f1623]">
      <div className="flex items-center justify-between border-b border-[#1e293b] px-5 py-3.5">
        <div>
          <h2 className="text-sm font-semibold text-slate-100">
            Remediation Audit Log
          </h2>
          <p className="text-[11px] text-slate-400">
            Immutable operator decisions persisted in PostgreSQL (`remediation_audit_log`)
          </p>
        </div>
        <button
          type="button"
          onClick={onRefresh}
          className="inline-flex items-center gap-1.5 rounded-lg border border-[#334155] bg-[#141d2e] px-3 py-1.5 text-xs text-slate-200 transition hover:bg-slate-800"
        >
          <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
          Refresh
        </button>
      </div>

      <div className="overflow-x-auto">
        <table className="w-full text-left text-xs">
          <thead className="border-b border-[#1e293b] bg-[#090d16]/70 text-[10px] uppercase tracking-wider text-slate-400">
            <tr>
              <th className="px-4 py-2.5">Timestamp (UTC)</th>
              <th className="px-4 py-2.5">Thread ID</th>
              <th className="px-4 py-2.5">Run ID</th>
              <th className="px-4 py-2.5">Action</th>
              <th className="px-4 py-2.5">Target Job</th>
              <th className="px-4 py-2.5">Decision</th>
              <th className="px-4 py-2.5">Operator</th>
              <th className="px-4 py-2.5">Reason</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-[#1e293b]/70">
            {entries.length === 0 ? (
              <tr>
                <td colSpan={8} className="px-4 py-10 text-center text-slate-500">
                  No HITL approval or rejection decisions recorded yet.
                </td>
              </tr>
            ) : (
              entries.map((row) => (
                <tr key={row.audit_id} className="hover:bg-slate-900/40">
                  <td className="whitespace-nowrap px-4 py-2.5 font-mono text-[11px] text-slate-400">
                    {new Date(row.decided_at).toISOString().replace("T", " ").slice(0, 19)}
                  </td>
                  <td className="whitespace-nowrap px-4 py-2.5 font-mono text-[11px] text-slate-300">
                    {row.thread_id}
                  </td>
                  <td className="whitespace-nowrap px-4 py-2.5 font-mono text-[11px] text-sky-300">
                    {row.run_id}
                  </td>
                  <td className="whitespace-nowrap px-4 py-2.5 font-mono text-[11px] text-slate-200">
                    {row.action_type}
                  </td>
                  <td className="whitespace-nowrap px-4 py-2.5 font-mono text-[11px] text-slate-400">
                    {row.target_job_id || "—"}
                  </td>
                  <td className="whitespace-nowrap px-4 py-2.5">
                    <span
                      className={`rounded-md border px-2 py-0.5 text-[10px] font-semibold ${
                        row.decision === "APPROVED"
                          ? "border-emerald-500/30 bg-emerald-500/15 text-emerald-300"
                          : "border-red-500/30 bg-red-500/15 text-red-300"
                      }`}
                    >
                      {row.decision}
                    </span>
                  </td>
                  <td className="whitespace-nowrap px-4 py-2.5 text-slate-300">
                    {row.operator}
                  </td>
                  <td className="max-w-xs truncate px-4 py-2.5 text-slate-400" title={row.reason}>
                    {row.reason || "—"}
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}
