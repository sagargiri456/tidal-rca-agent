"use client";

import {
  Activity,
  ShieldAlert,
  ShieldBan,
  ShieldCheck,
  ShieldQuestion,
  Loader2,
  PauseCircle,
} from "lucide-react";
import type { GuardrailEvent, TraceStepEvent } from "@/lib/types";

type TimelineItem =
  | { kind: "step"; data: TraceStepEvent }
  | { kind: "guardrail"; data: GuardrailEvent };

function guardrailBadge(action: GuardrailEvent["action"]) {
  switch (action) {
    case "REDACTED":
      return {
        cls: "bg-sky-500/15 text-sky-300 border-sky-500/30",
        Icon: ShieldAlert,
      };
    case "FLAGGED":
      return {
        cls: "bg-amber-500/15 text-amber-300 border-amber-500/30",
        Icon: ShieldAlert,
      };
    case "BLOCKED":
      return {
        cls: "bg-red-500/15 text-red-300 border-red-500/30",
        Icon: ShieldBan,
      };
    case "ESCALATED":
      return {
        cls: "bg-orange-500/15 text-orange-300 border-orange-500/30",
        Icon: ShieldQuestion,
      };
    case "PAUSED":
      return {
        cls: "bg-violet-500/15 text-violet-300 border-violet-500/30",
        Icon: PauseCircle,
      };
    default:
      return {
        cls: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30",
        Icon: ShieldCheck,
      };
  }
}

interface TraceStreamProps {
  items: TimelineItem[];
  running: boolean;
}

export function TraceStream({ items, running }: TraceStreamProps) {
  return (
    <div className="rounded-2xl border border-[#1e293b] bg-[#0f1623]">
      <div className="flex items-center justify-between border-b border-[#1e293b] px-4 py-2.5">
        <div className="flex items-center gap-2">
          <Activity className="h-4 w-4 text-sky-400" />
          <h2 className="text-sm font-semibold text-slate-100">
            Live Agent Trace &amp; Guardrails
          </h2>
        </div>
        {running && (
          <span className="inline-flex items-center gap-1.5 rounded-full bg-sky-500/15 px-2.5 py-0.5 text-[11px] font-medium text-sky-300">
            <Loader2 className="h-3 w-3 animate-spin" />
            Streaming SSE
          </span>
        )}
      </div>

      <div className="max-h-[340px] overflow-y-auto px-4 py-3">
        {items.length === 0 ? (
          <p className="py-8 text-center text-xs text-slate-500">
            Click <span className="font-semibold text-slate-300">Trigger Investigation</span> to stream LangGraph nodes and guardrail events in real time.
          </p>
        ) : (
          <ol className="space-y-2.5 border-l border-[#1e293b] pl-4">
            {items.map((item, idx) => {
              if (item.kind === "step") {
                return (
                  <li key={`s-${idx}`} className="relative">
                    <span className="absolute -left-[21px] top-1.5 h-2.5 w-2.5 rounded-full border border-sky-400 bg-[#0f1623]" />
                    <div className="flex items-baseline justify-between gap-2">
                      <span className="font-mono text-[11px] font-semibold text-sky-300">
                        {item.data.node}
                      </span>
                      <span className="font-mono text-[10px] text-slate-500">
                        +{(item.data.elapsed_ms / 1000).toFixed(2)}s
                      </span>
                    </div>
                    <p className="mt-0.5 text-xs text-slate-300">{item.data.summary}</p>
                  </li>
                );
              }

              const g = item.data;
              const badge = guardrailBadge(g.action);
              const Icon = badge.Icon;
              return (
                <li
                  key={`g-${idx}`}
                  className="relative rounded-lg border border-[#1e293b] bg-[#141d2e] p-2.5"
                >
                  <span className="absolute -left-[21px] top-3 h-2.5 w-2.5 rounded-full bg-amber-400" />
                  <div className="flex flex-wrap items-center gap-2">
                    <span
                      className={`inline-flex items-center gap-1 rounded-md border px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide ${badge.cls}`}
                    >
                      <Icon className="h-3 w-3" />
                      {g.action}
                    </span>
                    <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                      {g.layer}
                    </span>
                    <span className="font-mono text-[11px] text-slate-200">{g.check}</span>
                  </div>
                  <p className="mt-1 text-[11px] text-slate-400">{g.detail}</p>
                </li>
              );
            })}
          </ol>
        )}
      </div>
    </div>
  );
}
