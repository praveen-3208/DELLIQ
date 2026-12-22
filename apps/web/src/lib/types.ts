export interface KpiSummary {
  total_ndrs: number;
  customers_contacted: number;
  shipments_rescued: number;
  rescue_rate_pct: number;
  pending_conversations: number;
  human_escalations: number;
  opted_out_count: number;
  rto_count: number;
  cost_per_rescued_inr: number;
  cost_target_inr: number;
  total_estimated_cost_inr: number;
  llm_provider: string;
}

export interface NamedCount {
  name: string;
  count: number;
}

export interface ActivityItem {
  id: string;
  conversation_id?: string | null;
  awb?: string | null;
  actor_type: string;
  actor_id?: string | null;
  event_type: string;
  metadata: Record<string, unknown>;
  created_at: string;
}

export interface OverviewResponse {
  data_source: string;
  kpis: KpiSummary;
  action_breakdown: NamedCount[];
  failure_categories: NamedCount[];
  language_breakdown: NamedCount[];
  recent_activity: ActivityItem[];
}

export interface ShipmentItem {
  id: string;
  ndr_id: string;
  awb: string;
  brand: string;
  reason_code: string;
  courier_remark: string;
  attempt_no: number;
  attempted_at: string;
  payment_mode: string;
  cod_amount: number;
  customer_name: string;
  preferred_language: string | null;
  city: string;
  pincode: string;
  item_name: string;
  tms_status: string;
  ingest_source: string;
  conversation_id: string | null;
  conversation_state: string | null;
  control_mode: string | null;
  takeover_source?: string | null;
  outcome_action: string | null;
  detected_language: string | null;
  is_opted_out: boolean;
  reminder_count: number;
}

export interface ShipmentsResponse {
  total: number;
  limit: number;
  offset: number;
  items: ShipmentItem[];
}

export interface ConversationSummary {
  id: string;
  awb: string;
  ndr_id: string;
  brand: string;
  item_name: string;
  customer_name: string;
  city: string;
  pincode: string;
  cod_amount: number;
  reason_code: string;
  state: string;
  control_mode: string;
  assigned_agent_id?: string | null;
  takeover_source?: string | null;
  detected_language: string;
  is_opted_out: boolean;
  outcome_action: string | null;
  escalation_reason: string | null;
  reminder_count: number;
  last_message: string | null;
  last_message_at: string | null;
  updated_at: string;
}

export interface ConversationsResponse {
  total: number;
  items: ConversationSummary[];
}

export interface MessageRecord {
  id: string;
  direction: string;
  sender_type: string;
  text: string;
  language: string | null;
  is_reminder: boolean;
  created_at: string;
}

export interface OutboxActionRecord {
  id: string;
  action_type: string;
  idempotency_key: string;
  status: string;
  attempts: number;
  last_http_status: number | null;
  last_error: string | null;
  lease_expires_at: string | null;
  dispatch_attempt_id: string | null;
  dispatch_started_at: string | null;
  reconcile_attempts: number;
  completed_at: string | null;
  created_at: string;
}

export type ResolveUncertainResolution = "mark_applied" | "mark_not_applied_cancel";

export type ResolveUncertainReasonCode =
  | "tms_timeline_confirmed"
  | "courier_app_confirmed"
  | "tms_not_found_after_wait"
  | "brand_ops_confirmed"
  | "other_verified";

export interface ResolveUncertainPayload {
  resolution: ResolveUncertainResolution;
  reason_code: ResolveUncertainReasonCode;
  operator_note?: string | null;
  operator_verified_in_tms: boolean;
  confirm_risk_acknowledged: boolean;
}

export interface ResolveUncertainResponse {
  outbox_id: string;
  status: string;
  resolution: string;
  reason_code: string;
  resolved_by: string;
  operator_role: string;
  resolved_at: string;
}

export interface ReconcileOutboxResponse {
  outbox_id?: string;
  status: string;
  reconciled?: boolean;
  reason?: string;
  error?: string;
}

export interface ConversationDetailResponse {
  conversation: {
    id: string;
    state: string;
    control_mode: string;
    assigned_agent_id: string | null;
    pre_takeover_state: string | null;
    takeover_source: string | null;
    version: number;
    detected_language: string | null;
    is_opted_out: boolean;
    reminder_count: number;
    outcome_action: string | null;
    escalation_reason: string | null;
    has_in_flight_write: boolean;
    first_contacted_at: string | null;
    reminded_at: string | null;
    resolved_at: string | null;
    updated_at: string;
    estimated_cost_inr: number;
  };
  shipment: {
    ndr_id: string;
    awb: string;
    brand: string;
    reason_code: string;
    courier_remark: string;
    attempt_no: number;
    attempted_at: string;
    payment_mode: string;
    cod_amount: number;
    customer_name: string;
    preferred_language: string | null;
    city: string;
    pincode: string;
    item_name: string;
    tms_status: string;
    ingest_source: string;
  };
  messages: MessageRecord[];
  outbox_actions: OutboxActionRecord[];
  audit_events: ActivityItem[];
}

export interface EvalReport {
  dataset: string;
  llm_provider: string;
  llm_model: string;
  total_cases: number;
  passed_cases: number;
  success_rate_pct: number;
  policy_compliance_pct: number;
  language_match_pct: number;
  tms_action_accuracy_pct: number;
  rescued_shipments: number;
  total_estimated_cost_inr: number;
  estimated_cost_per_rescued_inr: number;
  by_action: Record<string, { passed: number; total: number; pct: number }>;
  by_language: Record<string, { passed: number; total: number; pct: number }>;
  failure_categories: Record<string, number>;
  sample_failures: Array<Record<string, unknown>>;
}

export interface EvalReportResponse {
  available: boolean;
  report: EvalReport | null;
}

export interface CostResponse {
  total_estimated_cost_inr: number;
  rescued_shipments: number;
  cost_per_rescued_inr: number;
  cost_target_inr: number;
  remaining_budget_per_rescue_inr: number;
  llm_provider: string;
  llm_model: string;
  is_mock_provider: boolean;
  by_category: Array<{ category: string; units: number; total_cost_inr: number }>;
}

export interface SystemStatusResponse {
  service: string;
  version: string;
  environment: string;
  timestamp: string;
  database: { connected: boolean; error: string | null };
  llm: { provider: string; model: string; api_key_configured: boolean };
  tms: {
    base_url: string;
    max_requests_per_minute: number;
    api_key_configured: boolean;
    webhook_secret_configured: boolean;
  };
  security: {
    pii_encryption_configured: boolean;
    pii_hmac_configured: boolean;
    operator_auth_configured: boolean;
  };
  policies: {
    timezone: string;
    reminder_delay_minutes: number;
    handoff_delay_minutes: number;
    max_reminders: number;
    cost_alert_threshold_inr: number;
    outbox_dispatch_deadline_seconds: number;
    outbox_lease_ttl_seconds: number;
  };
  outbox_counts: Record<string, number>;
  opt_out_registry_count: number;
}
