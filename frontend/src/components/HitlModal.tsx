"use client";

import { useState } from "react";
import { CheckCircle2, Loader2, ShieldAlert, XCircle } from "lucide-react";
import { approveRemediation } from "@/lib/api";
import type { ApproveResponse, HitlRequiredPayload } from "@/lib/types";

interface HitlModalProps {
  open: boolean;
  payload: HitlRequiredPayload | null;
  onClose: () => void;
  onResolved: (res: ApproveResponse) => void;
}

const RISK_STYLES = {
  LOW: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30",
  MEDIUM: "bg-amber-500/15 text-amber-300 border-amber-500/30",
  HIGH: "bg-red-500/15 text-red-300 border-red-500/30",
};

export function HitlModal({ open, payload, onClose, onResolved }: HitlModalProps) {
  const [operator, setOperator] = useState("oncall_engineer");
  const [reason, setReason] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (!open || !payload) return null;

  const { proposal, thread_id } = payload;

  const handleDecision = async (approved: boolean) => {
    setSubmitting(true);
    setError(null);
    try {
      const res = await approveRemediation(thread_id, {
        approved,
        operator: operator.trim() || "oncall_engineer",
        reason: reason.trim(),
      });
      setReason("");
      onResolved(res);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to submit decision.");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4 backdrop-blur-xs">
      <div className="w-full max-w-lg rounded-2xl border border-violet-500/40 bg-[#0f1623] p-5 shadow-2xl">
        <div className="flex items-start justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <div className="rounded-xl bg-violet-500/15 p-2 text-violet-300">
              <ShieldAlert className="h-5 w-5" />
            </div>
            <div>
              <h3 className="text-sm font-semibold text-slate-100">
                Human-in-the-Loop Approval Required
              </h3>
              <p className="font-mono text-[10px] text-slate-400">
                thread: {thread_id}
              </p>
            </div>
          </div>
          <span
            className={`rounded-md border px-2 py-0.5 text-[10px] font-semibold uppercase ${
              RISK_STYLES[proposal.risk_level]
            }`}
          >
            {proposal.risk_level} Risk
          </span>
        </div>

        <div className="mt-4 space-y-2.5 rounded-xl border border-[#1e293b] bg-[#090d16] p-3.5 text-xs">
          <div className="flex items-center justify-between gap-2">
            <span className="text-slate-400">Action Type</span>
            <span className="font-mono font-semibold text-sky-300">
              {proposal.action_type}
            </span>
          </div>
          <div className="flex items-center justify-between gap-2">
            <span className="text-slate-400">Target Job</span>
            <span className="font-mono text-slate-200">
              {proposal.target_job_id || "—"}
            </span>
          </div>
          <div className="border-t border-[#1e293b] pt-2">
            <p className="text-[11px] font-semibold text-slate-400">Proposed Action</p>
            <p className="mt-0.5 text-slate-200">{proposal.description}</p>
          </div>
          <div>
            <p className="text-[11px] font-semibold text-slate-400">Justification</p>
            <p className="mt-0.5 text-slate-300">{proposal.justification}</p>
          </div>
        </div>

        <div className="mt-4 space-y-3">
          <div>
            <label className="mb-1 block text-[11px] font-medium text-slate-400">
              Operator
            </label>
            <input
              type="text"
              value={operator}
              onChange={(e) => setOperator(e.target.value)}
              className="w-full rounded-lg border border-[#334155] bg-[#090d16] px-3 py-1.5 text-xs text-slate-100 outline-none focus:border-sky-400"
            />
          </div>
          <div>
            <label className="mb-1 block text-[11px] font-medium text-slate-400">
              Decision Reason (optional)
            </label>
            <textarea
              rows={2}
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              placeholder="e.g., Confirmed upstream extract completed cleanly."
              className="w-full rounded-lg border border-[#334155] bg-[#090d16] px-3 py-1.5 text-xs text-slate-100 outline-none focus:border-sky-400"
            />
          </div>
        </div>

        {error && (
          <p className="mt-3 rounded-lg border border-red-500/30 bg-red-950/40 px-3 py-2 text-xs text-red-300">
            {error}
          </p>
        )}

        <div className="mt-5 flex items-center justify-end gap-2.5">
          <button
            type="button"
            disabled={submitting}
            onClick={onClose}
            className="rounded-lg border border-[#334155] px-3 py-1.5 text-xs text-slate-300 transition hover:bg-slate-800 disabled:opacity-50"
          >
            Inspect First
          </button>
          <button
            type="button"
            disabled={submitting}
            onClick={() => handleDecision(false)}
            className="inline-flex items-center gap-1.5 rounded-lg border border-red-500/40 bg-red-950/50 px-3.5 py-1.5 text-xs font-semibold text-red-200 transition hover:bg-red-900/60 disabled:opacity-50"
          >
            {submitting ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <XCircle className="h-3.5 w-3.5" />
            )}
            Reject
          </button>
          <button
            type="button"
            disabled={submitting}
            onClick={() => handleDecision(true)}
            className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3.5 py-1.5 text-xs font-semibold text-white transition hover:bg-emerald-500 disabled:opacity-50"
          >
            {submitting ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <CheckCircle2 className="h-3.5 w-3.5" />
            )}
            Approve Remediation
          </button>
        </div>
      </div>
    </div>
  );
}
