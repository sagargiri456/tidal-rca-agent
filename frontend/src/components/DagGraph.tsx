"use client";

import { useMemo } from "react";
import {
  Background,
  BackgroundVariant,
  Controls,
  Handle,
  MiniMap,
  Position,
  ReactFlow,
  type Edge,
  type Node,
  type NodeProps,
} from "@xyflow/react";
import { AlertTriangle, CheckCircle2, Clock, Loader2 } from "lucide-react";
import type { DagNodeData, DagResponse, JobStatus } from "@/lib/types";

function statusStyles(status: JobStatus, isTarget: boolean) {
  if (status === "COMPLETED_NORMALLY") {
    return {
      border: isTarget ? "border-emerald-400 ring-2 ring-emerald-400/30" : "border-emerald-500/60",
      bg: "bg-emerald-950/35",
      badge: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30",
      dot: "#10b981",
      Icon: CheckCircle2,
    };
  }
  if (status === "COMPLETED_ABNORMALLY" || status === "TIMED_OUT") {
    return {
      border: isTarget ? "border-red-400 ring-2 ring-red-500/40" : "border-red-500/70",
      bg: "bg-red-950/40",
      badge: "bg-red-500/15 text-red-300 border-red-500/30",
      dot: "#ef4444",
      Icon: AlertTriangle,
    };
  }
  if (status === "ACTIVE") {
    return {
      border: "border-amber-400/80",
      bg: "bg-amber-950/35",
      badge: "bg-amber-500/15 text-amber-300 border-amber-500/30",
      dot: "#f59e0b",
      Icon: Loader2,
    };
  }
  return {
    border: "border-amber-500/50",
    bg: "bg-slate-900/90",
    badge: "bg-amber-500/10 text-amber-200 border-amber-500/20",
    dot: "#f59e0b",
    Icon: Clock,
  };
}

function TidalDagNode({ data }: NodeProps<Node<DagNodeData>>) {
  const style = statusStyles(data.status, data.is_target);
  const Icon = style.Icon;

  return (
    <div
      className={`min-w-[225px] max-w-[245px] rounded-xl border px-3.5 py-2.5 shadow-lg backdrop-blur-sm transition ${style.border} ${style.bg}`}
    >
      <Handle
        type="target"
        position={Position.Left}
        className="!h-2.5 !w-2.5 !border-slate-800 !bg-slate-400"
      />

      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <div className="flex items-center gap-1.5">
            <span className="truncate font-mono text-[11px] font-semibold text-slate-100">
              {data.job_id}
            </span>
            {data.is_target && (
              <span className="rounded bg-sky-500/20 px-1.5 py-0.5 text-[9px] font-semibold uppercase tracking-wide text-sky-300">
                Target
              </span>
            )}
          </div>
          <p className="mt-0.5 truncate text-[11px] text-slate-400">{data.job_name}</p>
        </div>
        <Icon
          className={`h-4 w-4 shrink-0 ${
            data.status === "ACTIVE" ? "animate-spin text-amber-400" : ""
          }`}
          style={{ color: style.dot }}
        />
      </div>

      <div className="mt-2 flex items-center justify-between gap-2">
        <span
          className={`inline-flex items-center rounded-md border px-1.5 py-0.5 text-[9px] font-semibold uppercase tracking-wide ${style.badge}`}
        >
          {data.status.replaceAll("_", " ")}
        </span>
        {data.exit_code !== null && data.exit_code !== undefined && (
          <span className="font-mono text-[10px] text-slate-300">
            exit:{data.exit_code}
          </span>
        )}
      </div>

      <div className="mt-1.5 flex items-center justify-between text-[10px] text-slate-500">
        <span className="truncate">{data.owner_team}</span>
        <span className="font-mono">{data.job_type}</span>
      </div>

      <Handle
        type="source"
        position={Position.Right}
        className="!h-2.5 !w-2.5 !border-slate-800 !bg-slate-400"
      />
    </div>
  );
}

const nodeTypes = { tidalNode: TidalDagNode };

interface DagGraphProps {
  dag: DagResponse | null;
  loading: boolean;
  onSelectLog?: (filename: string, line?: number) => void;
}

export function DagGraph({ dag, loading, onSelectLog }: DagGraphProps) {
  const nodes = useMemo<Node<DagNodeData>[]>(
    () =>
      (dag?.nodes ?? []).map((n) => ({
        id: n.id,
        type: "tidalNode",
        position: n.position,
        data: n.data,
      })),
    [dag]
  );

  const edges = useMemo<Edge[]>(
    () =>
      (dag?.edges ?? []).map((e) => ({
        id: e.id,
        source: e.source,
        target: e.target,
        animated: e.animated,
        style: {
          stroke: e.animated ? "#f87171" : "#475569",
          strokeWidth: e.animated ? 2.2 : 1.5,
        },
        label: e.label ? e.label.replaceAll("_", " ") : undefined,
        labelStyle: { fill: "#94a3b8", fontSize: 9, fontFamily: "var(--font-mono)" },
        labelBgStyle: { fill: "#0f1623", fillOpacity: 0.9 },
      })),
    [dag]
  );

  return (
    <div className="flex h-full min-h-[460px] flex-col overflow-hidden rounded-2xl border border-[#1e293b] bg-[#0f1623]">
      <div className="flex items-center justify-between border-b border-[#1e293b] px-4 py-2.5">
        <div>
          <h2 className="text-sm font-semibold text-slate-100">Dependency DAG</h2>
          <p className="text-[11px] text-slate-400">
            {dag ? `Root job: ${dag.root_job_id} (${nodes.length} nodes)` : "Select a scenario to inspect upstream & downstream lineage"}
          </p>
        </div>
        <div className="hidden items-center gap-3 text-[10px] text-slate-400 sm:flex">
          <span className="inline-flex items-center gap-1">
            <span className="h-2 w-2 rounded-full bg-emerald-500" /> OK
          </span>
          <span className="inline-flex items-center gap-1">
            <span className="h-2 w-2 rounded-full bg-amber-500" /> Active / Wait
          </span>
          <span className="inline-flex items-center gap-1">
            <span className="h-2 w-2 rounded-full bg-red-500" /> Failed / Timeout
          </span>
        </div>
      </div>

      <div className="relative flex-1">
        {loading && (
          <div className="absolute inset-0 z-10 flex items-center justify-center bg-[#090d16]/70 backdrop-blur-xs">
            <div className="flex items-center gap-2 text-xs text-slate-300">
              <Loader2 className="h-4 w-4 animate-spin text-sky-400" />
              Loading job DAG...
            </div>
          </div>
        )}
        {!loading && nodes.length === 0 ? (
          <div className="flex h-full items-center justify-center text-xs text-slate-500">
            No DAG data loaded yet.
          </div>
        ) : (
          <ReactFlow
            nodes={nodes}
            edges={edges}
            nodeTypes={nodeTypes}
            fitView
            fitViewOptions={{ padding: 0.28 }}
            colorMode="dark"
            onNodeClick={(_evt, node) => {
              if (node.data.log_path && onSelectLog) {
                onSelectLog(node.data.log_path);
              }
            }}
            proOptions={{ hideAttribution: true }}
          >
            <Background variant={BackgroundVariant.Dots} gap={18} size={1} color="#1e293b" />
            <Controls showInteractive={false} />
            <MiniMap
              pannable
              zoomable
              nodeColor={(n) => {
                const status = (n.data as DagNodeData)?.status;
                if (status === "COMPLETED_NORMALLY") return "#10b981";
                if (status === "COMPLETED_ABNORMALLY" || status === "TIMED_OUT") return "#ef4444";
                return "#f59e0b";
              }}
              maskColor="rgba(9, 13, 22, 0.72)"
              style={{ backgroundColor: "#0f1623", border: "1px solid #1e293b" }}
            />
          </ReactFlow>
        )}
      </div>
    </div>
  );
}
