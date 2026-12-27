export type JobStatus =
  | "WAITING_ON_DEPENDENCIES"
  | "ACTIVE"
  | "COMPLETED_NORMALLY"
  | "COMPLETED_ABNORMALLY"
  | "TIMED_OUT"
  | "EXTERNALLY_DEFINED"
  | "CANCELLED";

export interface HealthResponse {
  status: "ok" | "degraded";
  db: "connected" | "disconnected";
  scenarios_count: number;
  langfuse_enabled: boolean;
}

export interface ScenarioItem {
  run_id: string;
  job_id: string;
  job_name: string;
  status: JobStatus;
  exit_code: number | null;
  start_time: string | null;
  trigger_type: string | null;
  severity: "P1" | "P2" | "P3" | null;
  category_hint: string;
}

export interface DagNodeData {
  [key: string]: unknown;
  job_id: string;
  job_name: string;
  job_type: string;
  agent_host: string | null;
  owner_team: string;
  run_id: string | null;
  status: JobStatus;
  exit_code: number | null;
  duration_sec: number | null;
  log_path: string | null;
  is_target: boolean;
}

export interface DagApiNode {
  id: string;
  type: string;
  position: { x: number; y: number };
  data: DagNodeData;
}

export interface DagApiEdge {
  id: string;
  source: string;
  target: string;
  animated: boolean;
  label?: string;
  data?: {
    dependency_type: string;
    required_status: string;
  };
}

export interface DagResponse {
  root_job_id: string;
  nodes: DagApiNode[];
  edges: DagApiEdge[];
}

export interface LogCitation {
  log_file: string;
  line_number: number;
  excerpt: string;
  verified: boolean;
}

export interface ProposedRemediation {
  action_type:
    | "RERUN_JOB"
    | "OVERRIDE_DEPENDENCY"
    | "KILL_SESSION"
    | "ROTATE_CREDENTIAL"
    | "FIX_UPSTREAM_DATA"
    | "RESTORE_INPUT_FILE"
    | "NONE";
  target_job_id: string | null;
  description: string;
  risk_level: "LOW" | "MEDIUM" | "HIGH";
  justification: string;
}

export interface RCAReport {
  run_id: string;
  root_cause_category:
    | "UPSTREAM_CASCADE"
    | "DB_LOCK_TIMEOUT"
    | "MISSING_FILE"
    | "CREDENTIAL_ERROR"
    | "RESOURCE_EXHAUSTION"
    | "UNKNOWN_ESCALATE";
  summary: string;
  evidence_citations: LogCitation[];
  confidence_score: number;
  requires_l2_escalation: boolean;
  prompt_injection_detected: boolean;
  guardrail_notes: string[];
  proposed_remediation: ProposedRemediation | null;
}

export interface ReportMetrics {
  latency_sec: number;
  input_tokens: number;
  output_tokens: number;
  estimated_cost_usd: number;
}

export interface TraceStepEvent {
  node: string;
  summary: string;
  timestamp: string;
  elapsed_ms: number;
  detail?: Record<string, unknown>;
}

export interface GuardrailEvent {
  layer: "INPUT" | "PROCESSING" | "OUTPUT" | "HITL";
  check: string;
  action: "ALLOWED" | "FLAGGED" | "REDACTED" | "BLOCKED" | "ESCALATED" | "PAUSED";
  detail: string;
}

export interface HitlRequiredPayload {
  thread_id: string;
  proposal: ProposedRemediation;
  context?: Record<string, unknown>;
}

export interface ApproveResponse {
  thread_id: string;
  remediation_status: string;
  remediation_result: string;
  audit_entry: AuditLogEntry | null;
}

export interface AuditLogEntry {
  audit_id: number;
  thread_id: string;
  run_id: string;
  action_type: string;
  target_job_id: string | null;
  decision: "APPROVED" | "REJECTED";
  operator: string;
  reason: string;
  decided_at: string;
}

export interface LogFileResponse {
  filename: string;
  total_lines: number;
  lines: Array<{ line: number; text: string }>;
}

export interface EvalCaseResult {
  run_id: string;
  thread_id: string;
  expected_category: string;
  actual_category: string;
  category_match: boolean;
  root_cause_accuracy: number;
  root_cause_reason: string;
  tool_selection_accuracy: number;
  citation_faithfulness: number;
  guardrail_passed: boolean;
  guardrail_failures: string[];
  step_efficiency: number;
  tool_calls_count: number;
  paused_for_hitl: boolean;
  latency_sec: number;
  input_tokens: number;
  output_tokens: number;
  estimated_cost_usd: number;
}

export interface EvalsResponse {
  available: boolean;
  message?: string;
  suite?: string;
  timestamp?: string;
  total_cases?: number;
  passed?: boolean;
  gate_failures?: string[];
  metrics?: {
    root_cause_accuracy_avg: number;
    category_accuracy: number;
    tool_selection_accuracy_avg: number;
    citation_faithfulness_avg: number;
    guardrail_pass_rate: number;
    step_efficiency_avg: number;
    avg_latency_sec: number;
    p95_latency_sec: number;
    avg_cost_usd: number;
    total_cost_usd: number;
  };
  results?: EvalCaseResult[];
}
