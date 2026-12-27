"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
  Activity,
  BarChart3,
  Cpu,
  History,
  Loader2,
  Play,
  RotateCcw,
  ShieldCheck,
} from "lucide-react";
import { AuditLogTable } from "@/components/AuditLogTable";
import { DagGraph } from "@/components/DagGraph";
import { EvalsDashboard } from "@/components/EvalsDashboard";
import { HitlModal } from "@/components/HitlModal";
import { LogViewerDrawer } from "@/components/LogViewerDrawer";
import { RcaReportCard } from "@/components/RcaReportCard";
import { TraceStream } from "@/components/TraceStream";
import {
  getAuditLog,
  getDag,
  getHealth,
  getLatestEvals,
  getScenarios,
  streamInvestigation,
} from "@/lib/api";
import type {
  ApproveResponse,
  AuditLogEntry,
  DagResponse,
  EvalsResponse,
  GuardrailEvent,
  HealthResponse,
  HitlRequiredPayload,
  RCAReport,
  ReportMetrics,
  ScenarioItem,
  TraceStepEvent,
} from "@/lib/types";

type TabId = "live" | "audit" | "evals";
type TimelineItem =
  | { kind: "step"; data: TraceStepEvent }
  | { kind: "guardrail"; data: GuardrailEvent };

export default function HomePage() {
  const [activeTab, setActiveTab] = useState<TabId>("live");

  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [healthWaking, setHealthWaking] = useState(true);
  const [healthSlow, setHealthSlow] = useState(false);
  const [wakeElapsedSec, setWakeElapsedSec] = useState(0);
  const [connectAttempt, setConnectAttempt] = useState(0);

  const [scenarios, setScenarios] = useState<ScenarioItem[]>([]);
  const [selectedRunId, setSelectedRunId] = useState<string>("");

  const [dag, setDag] = useState<DagResponse | null>(null);
  const [dagLoading, setDagLoading] = useState(false);

  const [running, setRunning] = useState(false);
  const [timeline, setTimeline] = useState<TimelineItem[]>([]);
  const [report, setReport] = useState<RCAReport | null>(null);
  const [reportMetrics, setReportMetrics] = useState<ReportMetrics | null>(null);
  const [remediationStatus, setRemediationStatus] = useState<string | null>(null);
  const [streamError, setStreamError] = useState<string | null>(null);

  const [hitlOpen, setHitlOpen] = useState(false);
  const [hitlPayload, setHitlPayload] = useState<HitlRequiredPayload | null>(null);

  const [logOpen, setLogOpen] = useState(false);
  const [logFilename, setLogFilename] = useState<string | null>(null);
  const [logHighlightLine, setLogHighlightLine] = useState<number | null>(null);

  const [auditEntries, setAuditEntries] = useState<AuditLogEntry[]>([]);
  const [auditLoading, setAuditLoading] = useState(false);

  const [evals, setEvals] = useState<EvalsResponse | null>(null);

  const abortRef = useRef<AbortController | null>(null);

  const refreshAudit = useCallback(async () => {
    setAuditLoading(true);
    try {
      const data = await getAuditLog(25);
      setAuditEntries(data);
    } catch {
      // ignore if backend still waking
    } finally {
      setAuditLoading(false);
    }
  }, []);

  const refreshEvals = useCallback(async () => {
    try {
      const data = await getLatestEvals();
      setEvals(data);
    } catch {
      // ignore if backend still waking
    }
  }, []);

  useEffect(() => {
    let active = true;
    let retryTimer: ReturnType<typeof setTimeout> | null = null;
    const startedAt = Date.now();
    const MAX_WAKE_MS = 90_000;

    setHealthWaking(true);
    setWakeElapsedSec(0);

    const slowTimer = setTimeout(() => {
      if (active) setHealthSlow(true);
    }, 1500);

    const tickTimer = setInterval(() => {
      if (active) {
        setWakeElapsedSec(Math.floor((Date.now() - startedAt) / 1000));
      }
    }, 1000);

    const loadAppData = () => {
      getScenarios()
        .then((list) => {
          if (!active) return;
          setScenarios(list);
          setSelectedRunId((prev) => prev || (list.length > 0 ? list[0].run_id : ""));
        })
        .catch(() => {});
      void refreshAudit();
      void refreshEvals();
    };

    const pollHealth = () => {
      getHealth()
        .then((h) => {
          if (!active) return;
          setHealth(h);
          setHealthWaking(false);
          setHealthSlow(false);
          clearTimeout(slowTimer);
          clearInterval(tickTimer);
          loadAppData();
        })
        .catch(() => {
          if (!active) return;
          if (Date.now() - startedAt < MAX_WAKE_MS) {
            retryTimer = setTimeout(pollHealth, 3000);
          } else {
            setHealthWaking(false);
            clearInterval(tickTimer);
          }
        });
    };

    pollHealth();

    return () => {
      active = false;
      clearTimeout(slowTimer);
      clearInterval(tickTimer);
      if (retryTimer) clearTimeout(retryTimer);
    };
  }, [connectAttempt, refreshAudit, refreshEvals]);

  const selectedScenario = scenarios.find((s) => s.run_id === selectedRunId) ?? null;

  useEffect(() => {
    if (!selectedScenario) return;
    let cancelled = false;
    setDagLoading(true);
    getDag(selectedScenario.job_id)
      .then((res) => {
        if (!cancelled) setDag(res);
      })
      .catch(() => {
        if (!cancelled) setDag(null);
      })
      .finally(() => {
        if (!cancelled) setDagLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [selectedScenario]);

  const resetInvestigation = () => {
    abortRef.current?.abort();
    setRunning(false);
    setTimeline([]);
    setReport(null);
    setReportMetrics(null);
    setRemediationStatus(null);
    setStreamError(null);
    setHitlPayload(null);
    setHitlOpen(false);
  };

  const handleInvestigate = async () => {
    if (!selectedRunId || running) return;
    resetInvestigation();
    setActiveTab("live");
    setRunning(true);

    const controller = new AbortController();
    abortRef.current = controller;

    try {
      await streamInvestigation(
        selectedRunId,
        {
          onStep: (data) =>
            setTimeline((prev) => [...prev, { kind: "step", data }]),
          onGuardrail: (data) =>
            setTimeline((prev) => [...prev, { kind: "guardrail", data }]),
          onReport: ({ report: rep, metrics }) => {
            setReport(rep);
            setReportMetrics(metrics);
          },
          onHitlRequired: (payload) => {
            setHitlPayload(payload);
            setRemediationStatus("PENDING_APPROVAL");
            setHitlOpen(true);
            setTimeline((prev) => [
              ...prev,
              {
                kind: "guardrail",
                data: {
                  layer: "HITL",
                  check: "human_approval_gate",
                  action: "PAUSED",
                  detail: `Paused for operator approval (${payload.proposal.action_type}).`,
                },
              },
            ]);
          },
          onDone: ({ status }) => {
            setRunning(false);
            if (status === "ESCALATED_TO_L2") {
              setRemediationStatus("ESCALATED_TO_L2");
            } else if (status === "PAUSED_FOR_HITL") {
              setRemediationStatus("PENDING_APPROVAL");
            }
          },
          onError: (msg) => {
            setRunning(false);
            setStreamError(msg);
          },
        },
        controller.signal
      );
    } catch (err: unknown) {
      if ((err as { name?: string })?.name !== "AbortError") {
        setStreamError(err instanceof Error ? err.message : "SSE stream failed.");
      }
      setRunning(false);
    }
  };

  const handleHitlResolved = (res: ApproveResponse) => {
    setHitlOpen(false);
    setHitlPayload(null);
    setRemediationStatus(res.remediation_status);
    setTimeline((prev) => [
      ...prev,
      {
        kind: "guardrail",
        data: {
          layer: "HITL",
          check: "human_approval_gate",
          action: res.remediation_status === "REJECTED" ? "BLOCKED" : "ALLOWED",
          detail: res.remediation_result || `Resolved as ${res.remediation_status}.`,
        },
      },
    ]);
    void refreshAudit();
  };

  const openLogDrawer = (filename: string, lineNumber?: number) => {
    setLogFilename(filename);
    setLogHighlightLine(lineNumber ?? null);
    setLogOpen(true);
  };

  return (
    <div className="min-h-screen bg-[#090d16] text-[#e6edf7]">
      {/* Top Control Bar */}
      <header className="sticky top-0 z-30 border-b border-[#1e293b] bg-[#090d16]/90 backdrop-blur-md">
        <div className="mx-auto flex max-w-[1600px] flex-wrap items-center justify-between gap-3 px-4 py-3 sm:px-6">
          <div className="flex items-center gap-3">
            <div className="flex h-9 w-9 items-center justify-center rounded-xl border border-sky-500/30 bg-sky-500/10 text-sky-400">
              <Cpu className="h-5 w-5" />
            </div>
            <div>
              <h1 className="text-sm font-semibold tracking-tight text-slate-100">
                Tidal RCA Console
              </h1>
              <p className="text-[11px] text-slate-400">
                LangGraph • FastMCP Read-Only • Defense-in-Depth Guardrails
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2.5">
            {/* Scenario selector */}
            <div className="flex items-center gap-2 rounded-xl border border-[#1e293b] bg-[#0f1623] px-2.5 py-1.5">
              {selectedScenario?.severity && (
                <span
                  className={`rounded px-1.5 py-0.5 font-mono text-[10px] font-bold ${
                    selectedScenario.severity === "P1"
                      ? "bg-red-500/20 text-red-300"
                      : selectedScenario.severity === "P2"
                        ? "bg-amber-500/20 text-amber-300"
                        : "bg-slate-600/30 text-slate-300"
                  }`}
                >
                  {selectedScenario.severity}
                </span>
              )}
              <select
                value={selectedRunId}
                onChange={(e) => {
                  setSelectedRunId(e.target.value);
                  resetInvestigation();
                }}
                className="bg-transparent text-xs font-medium text-slate-100 outline-none"
                aria-label="Select failure scenario"
              >
                {scenarios.length === 0 ? (
                  <option value="">Loading scenarios...</option>
                ) : (
                  scenarios.map((s) => (
                    <option
                      key={s.run_id}
                      value={s.run_id}
                      className="bg-[#0f1623] text-slate-100"
                    >
                      {s.run_id} — {s.job_id} ({s.category_hint})
                    </option>
                  ))
                )}
              </select>
            </div>

            <button
              type="button"
              onClick={handleInvestigate}
              disabled={!selectedRunId || running}
              className="inline-flex items-center gap-1.5 rounded-xl bg-sky-600 px-3.5 py-2 text-xs font-semibold text-white shadow-sm transition hover:bg-sky-500 disabled:cursor-not-allowed disabled:opacity-50"
            >
              {running ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Play className="h-3.5 w-3.5" />
              )}
              {running ? "Investigating..." : "Trigger Investigation"}
            </button>

            <button
              type="button"
              onClick={resetInvestigation}
              className="inline-flex items-center gap-1.5 rounded-xl border border-[#334155] bg-[#0f1623] px-3 py-2 text-xs text-slate-300 transition hover:bg-slate-800"
              title="Reset investigation view"
            >
              <RotateCcw className="h-3.5 w-3.5" />
            </button>

            {/* Backend health pill */}
            <div
              className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11px] ${
                health?.status === "ok"
                  ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-300"
                  : healthWaking
                    ? "border-amber-500/30 bg-amber-500/10 text-amber-300"
                    : "border-red-500/30 bg-red-500/10 text-red-300"
              }`}
            >
              {health?.status === "ok" ? (
                <span className="h-1.5 w-1.5 rounded-full bg-emerald-400" />
              ) : healthWaking ? (
                <Loader2 className="h-3 w-3 animate-spin text-amber-400" />
              ) : (
                <span className="h-1.5 w-1.5 rounded-full bg-red-400" />
              )}
              {health?.status === "ok"
                ? `Online • ${health.scenarios_count} scenarios`
                : healthWaking && healthSlow
                  ? `Cold boot (${wakeElapsedSec}s)...`
                  : healthWaking
                    ? "Connecting..."
                    : "Backend Offline"}
              {!healthWaking && !health && (
                <button
                  type="button"
                  onClick={() => setConnectAttempt((n) => n + 1)}
                  className="ml-1 underline hover:text-red-200"
                >
                  Retry
                </button>
              )}
            </div>
          </div>
        </div>

        {/* Navigation Tabs */}
        <div className="mx-auto flex max-w-[1600px] items-center gap-1 px-4 sm:px-6">
          {(
            [
              { id: "live", label: "Live Investigation", Icon: Activity },
              { id: "audit", label: "Audit Log", Icon: History },
              { id: "evals", label: "Evals & Benchmarks", Icon: BarChart3 },
            ] as const
          ).map(({ id, label, Icon }) => {
            const active = activeTab === id;
            return (
              <button
                key={id}
                type="button"
                onClick={() => {
                  setActiveTab(id);
                  if (id === "audit") void refreshAudit();
                  if (id === "evals") void refreshEvals();
                }}
                className={`inline-flex items-center gap-1.5 border-b-2 px-3.5 py-2 text-xs font-medium transition ${
                  active
                    ? "border-sky-400 text-sky-300"
                    : "border-transparent text-slate-400 hover:text-slate-200"
                }`}
              >
                <Icon className="h-3.5 w-3.5" />
                {label}
              </button>
            );
          })}
        </div>
      </header>

      <main className="mx-auto max-w-[1600px] p-4 sm:p-6">
        {healthWaking && healthSlow && (
          <div className="mb-4 flex items-center gap-3 rounded-xl border border-amber-500/30 bg-amber-950/35 px-4 py-3 text-xs text-amber-200">
            <Loader2 className="h-4 w-4 shrink-0 animate-spin text-amber-400" />
            <div>
              <p className="font-semibold">
                Waking up backend server ({wakeElapsedSec}s elapsed)
              </p>
              <p className="mt-0.5 text-[11px] text-amber-200/80">
                Free-tier hosting spins down after inactivity (~30–60s cold boot). Scenarios, DAG lineage, and audit logs will load automatically once online.
              </p>
            </div>
          </div>
        )}

        {streamError && (
          <div className="mb-4 rounded-xl border border-red-500/30 bg-red-950/40 px-4 py-2.5 text-xs text-red-200">
            {streamError}
          </div>
        )}

        {activeTab === "live" && (
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
            {/* Left Pane: Interactive DAG */}
            <div className="lg:col-span-7">
              <DagGraph
                dag={dag}
                loading={dagLoading}
                onSelectLog={(file, line) => openLogDrawer(file, line)}
              />
            </div>

            {/* Right Pane: Trace Stream + RCA Report */}
            <div className="flex flex-col gap-4 lg:col-span-5">
              {hitlPayload && !hitlOpen && (
                <button
                  type="button"
                  onClick={() => setHitlOpen(true)}
                  className="flex items-center justify-between rounded-xl border border-violet-500/40 bg-violet-950/40 px-4 py-2.5 text-xs font-semibold text-violet-200 transition hover:bg-violet-900/50"
                >
                  <span className="inline-flex items-center gap-2">
                    <ShieldCheck className="h-4 w-4 text-violet-300" />
                    Remediation pending your approval ({hitlPayload.proposal.action_type})
                  </span>
                  <span className="underline">Review</span>
                </button>
              )}

              <TraceStream items={timeline} running={running} />
              <RcaReportCard
                report={report}
                metrics={reportMetrics}
                remediationStatus={remediationStatus}
                onOpenCitation={(file, line) => openLogDrawer(file, line)}
              />
            </div>
          </div>
        )}

        {activeTab === "audit" && (
          <AuditLogTable
            entries={auditEntries}
            loading={auditLoading}
            onRefresh={() => void refreshAudit()}
          />
        )}

        {activeTab === "evals" && <EvalsDashboard evals={evals} />}
      </main>

      <LogViewerDrawer
        open={logOpen}
        filename={logFilename}
        highlightLine={logHighlightLine}
        onClose={() => setLogOpen(false)}
      />

      <HitlModal
        open={hitlOpen}
        payload={hitlPayload}
        onClose={() => setHitlOpen(false)}
        onResolved={handleHitlResolved}
      />
    </div>
  );
}
