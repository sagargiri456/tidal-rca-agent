import type {
  ApproveResponse,
  AuditLogEntry,
  DagResponse,
  EvalsResponse,
  GuardrailEvent,
  HealthResponse,
  HitlRequiredPayload,
  LogFileResponse,
  RCAReport,
  ReportMetrics,
  ScenarioItem,
  TraceStepEvent,
} from "./types";

const API_BASE = (process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000").replace(
  /\/+$/,
  ""
);

async function fetchJson<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    ...init,
    cache: "no-store",
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers ?? {}),
    },
  });
  if (!res.ok) {
    const text = await res.text().catch(() => res.statusText);
    throw new Error(`HTTP ${res.status}: ${text}`);
  }
  return (await res.json()) as T;
}

export function getHealth(): Promise<HealthResponse> {
  return fetchJson<HealthResponse>("/health");
}

export function getScenarios(): Promise<ScenarioItem[]> {
  return fetchJson<ScenarioItem[]>("/api/scenarios");
}

export function getDag(jobId: string): Promise<DagResponse> {
  return fetchJson<DagResponse>(`/api/dag/${encodeURIComponent(jobId)}`);
}

export function getLogFile(filename: string): Promise<LogFileResponse> {
  const encoded = filename
    .split("/")
    .map((part) => encodeURIComponent(part))
    .join("/");
  return fetchJson<LogFileResponse>(`/api/logs/${encoded}`);
}

export function getAuditLog(limit = 25): Promise<AuditLogEntry[]> {
  return fetchJson<AuditLogEntry[]>(`/api/audit-log?limit=${limit}`);
}

export function getLatestEvals(): Promise<EvalsResponse> {
  return fetchJson<EvalsResponse>("/api/evals/latest");
}

export function approveRemediation(
  threadId: string,
  payload: { approved: boolean; operator: string; reason: string }
): Promise<ApproveResponse> {
  return fetchJson<ApproveResponse>(`/api/approve/${encodeURIComponent(threadId)}`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export interface StreamHandlers {
  onStep: (event: TraceStepEvent) => void;
  onGuardrail: (event: GuardrailEvent) => void;
  onReport: (payload: { report: RCAReport; metrics: ReportMetrics }) => void;
  onHitlRequired: (payload: HitlRequiredPayload) => void;
  onDone: (payload: {
    thread_id: string;
    status: "PAUSED_FOR_HITL" | "ESCALATED_TO_L2" | "COMPLETED";
    guardrail_count?: number;
  }) => void;
  onError: (message: string) => void;
}

/**
 * Stream POST /api/investigate/{run_id} using fetch() + ReadableStream SSE parsing
 * (native EventSource only supports GET).
 */
export async function streamInvestigation(
  runId: string,
  handlers: StreamHandlers,
  signal?: AbortSignal
): Promise<void> {
  const res = await fetch(`${API_BASE}/api/investigate/${encodeURIComponent(runId)}`, {
    method: "POST",
    headers: {
      Accept: "text/event-stream",
    },
    signal,
  });

  if (!res.ok || !res.body) {
    handlers.onError(`Failed to start investigation stream (HTTP ${res.status}).`);
    return;
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";

  const dispatchBlock = (block: string) => {
    const lines = block.split(/\r?\n/);
    let eventName = "message";
    const dataLines: string[] = [];

    for (const line of lines) {
      if (!line || line.startsWith(":")) {
        continue; // ignore SSE keep-alive comments
      }
      if (line.startsWith("event:")) {
        eventName = line.slice(6).trim();
      } else if (line.startsWith("data:")) {
        dataLines.push(line.slice(5).trimStart());
      }
    }

    if (dataLines.length === 0) return;
    const rawData = dataLines.join("\n");

    let parsed: unknown;
    try {
      parsed = JSON.parse(rawData);
    } catch {
      parsed = rawData;
    }

    if (eventName === "step") {
      handlers.onStep(parsed as TraceStepEvent);
    } else if (eventName === "guardrail") {
      handlers.onGuardrail(parsed as GuardrailEvent);
    } else if (eventName === "report") {
      handlers.onReport(parsed as { report: RCAReport; metrics: ReportMetrics });
    } else if (eventName === "hitl_required") {
      handlers.onHitlRequired(parsed as HitlRequiredPayload);
    } else if (eventName === "done") {
      handlers.onDone(
        parsed as {
          thread_id: string;
          status: "PAUSED_FOR_HITL" | "ESCALATED_TO_L2" | "COMPLETED";
          guardrail_count?: number;
        }
      );
    } else if (eventName === "error") {
      const msg =
        typeof parsed === "object" && parsed !== null && "message" in parsed
          ? String((parsed as { message: unknown }).message)
          : String(parsed);
      handlers.onError(msg);
    }
  };

  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });

    let sepIndex = buffer.indexOf("\n\n");
    let sepLen = 2;
    const crlfSep = buffer.indexOf("\r\n\r\n");
    if (crlfSep !== -1 && (sepIndex === -1 || crlfSep < sepIndex)) {
      sepIndex = crlfSep;
      sepLen = 4;
    }

    while (sepIndex !== -1) {
      const block = buffer.slice(0, sepIndex);
      buffer = buffer.slice(sepIndex + sepLen);
      dispatchBlock(block);

      sepIndex = buffer.indexOf("\n\n");
      sepLen = 2;
      const nextCrlf = buffer.indexOf("\r\n\r\n");
      if (nextCrlf !== -1 && (sepIndex === -1 || nextCrlf < sepIndex)) {
        sepIndex = nextCrlf;
        sepLen = 4;
      }
    }
  }

  if (buffer.trim()) {
    dispatchBlock(buffer);
  }
}
