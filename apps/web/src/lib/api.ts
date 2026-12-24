
import type {
  ConversationDetailResponse,
  ConversationsResponse,
  CostResponse,
  EvalReportResponse,
  OverviewResponse,
  ReconcileOutboxResponse,
  ResolveUncertainPayload,
  ResolveUncertainResponse,
  ShipmentsResponse,
  SystemStatusResponse,
} from "./types";

// Use nullish coalescing so empty string enables same-origin API paths.
export const API_BASE_URL = (
  process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://127.0.0.1:8000"
).replace(/\/$/, "");

// Strictly in-memory tokens. Never persist to localStorage/sessionStorage.
let _operatorToken: string | null = null;
let _evaluatorToken: string | null = null;
let _onUnauthorized: (() => void) | null = null;

export function setOperatorToken(token: string | null): void {
  _operatorToken = token ? token.trim() || null : null;
}

export function setEvaluatorToken(token: string | null): void {
  _evaluatorToken = token ? token.trim() || null : null;
}

export function setUnauthorizedHandler(handler: (() => void) | null): void {
  _onUnauthorized = handler;
}

export class ApiError extends Error {
  status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

async function request<T>(
  path: string,
  init?: RequestInit,
  options?: { skipUnauthorizedCallback?: boolean }
): Promise<T> {
  const customHeaders = new Headers(init?.headers || {});

  if (!customHeaders.has("Content-Type")) {
    customHeaders.set("Content-Type", "application/json");
  }

  const hasExplicitAuth = customHeaders.has("Authorization");

  // Operator credentials are restricted to Ops API endpoints.
  if (
    !hasExplicitAuth &&
    path.startsWith("/api/ops") &&
    _operatorToken
  ) {
    customHeaders.set("Authorization", `Bearer ${_operatorToken}`);
  }

  // Evaluator credentials are restricted to this one endpoint.
  if (
    !hasExplicitAuth &&
    path === "/api/evaluator/me" &&
    _evaluatorToken
  ) {
    customHeaders.set("Authorization", `Bearer ${_evaluatorToken}`);
  }

  let response: Response;

  try {
    response = await fetch(`${API_BASE_URL}${path}`, {
      ...init,
      headers: customHeaders,
      cache: "no-store",
    });
  } catch {
    const target = API_BASE_URL || "same-origin /api";
    throw new ApiError(
      `Unable to reach backend API at ${target}. Confirm FastAPI is running.`,
      0
    );
  }

  if (!response.ok) {
    if (
      response.status === 401 &&
      path.startsWith("/api/ops") &&
      !hasExplicitAuth &&
      !options?.skipUnauthorizedCallback
    ) {
      _onUnauthorized?.();
    }

    let detail = `Request failed (${response.status})`;

    try {
      const payload = (await response.json()) as {
        detail?: string | Array<{ msg?: string }>;
      };

      if (typeof payload?.detail === "string") {
        detail = payload.detail;
      } else if (
        Array.isArray(payload?.detail) &&
        payload.detail.length > 0
      ) {
        // Never echo validation input that may contain PII.
        const messages = payload.detail
          .map((item) => item?.msg)
          .filter((msg): msg is string => Boolean(msg));

        if (messages.length > 0) {
          detail = messages.join("; ");
        }
      }
    } catch {
      // Ignore non-JSON errors.
    }

    throw new ApiError(detail, response.status);
  }

  return (await response.json()) as T;
}

export const delliqApi = {
  getHealth: () =>
    request<{
      status: string;
      database: { connected: boolean; error: string | null };
      llm_provider: string;
    }>("/healthz"),

  // Existing operator authentication.
  getMe: (tokenOverride?: string) =>
    request<{
      operator_id: string;
      role: "ops_agent" | "ops_lead" | "admin";
    }>(
      "/api/ops/me",
      tokenOverride
        ? { headers: { Authorization: `Bearer ${tokenOverride}` } }
        : undefined,
      { skipUnauthorizedCallback: Boolean(tokenOverride) }
    ),

  // Separate evaluator authentication.
  getEvaluatorMe: (tokenOverride?: string) =>
    request<{ role: "evaluator" }>(
      "/api/evaluator/me",
      tokenOverride
        ? { headers: { Authorization: `Bearer ${tokenOverride}` } }
        : undefined
    ),

  getOverview: () => request<OverviewResponse>("/api/ops/overview"),

  getShipments: (params?: {
    q?: string;
    reason_code?: string;
    tms_status?: string;
    brand?: string;
    limit?: number;
    offset?: number;
  }) => {
    const sp = new URLSearchParams();

    if (params?.q) sp.set("q", params.q);
    if (params?.reason_code) sp.set("reason_code", params.reason_code);
    if (params?.tms_status) sp.set("tms_status", params.tms_status);
    if (params?.brand) sp.set("brand", params.brand);
    if (params?.limit) sp.set("limit", String(params.limit));
    if (params?.offset) sp.set("offset", String(params.offset));

    const qs = sp.toString();

    return request<ShipmentsResponse>(
      `/api/ops/shipments${qs ? `?${qs}` : ""}`
    );
  },

  getConversations: (params?: {
    q?: string;
    filter?: string;
    reason_code?: string;
    language?: string;
  }) => {
    const sp = new URLSearchParams();

    if (params?.q) sp.set("q", params.q);
    if (params?.filter) sp.set("filter", params.filter);
    if (params?.reason_code) sp.set("reason_code", params.reason_code);
    if (params?.language) sp.set("language", params.language);

    const qs = sp.toString();

    return request<ConversationsResponse>(
      `/api/ops/conversations${qs ? `?${qs}` : ""}`
    );
  },

  getConversationDetail: (id: string) =>
    request<ConversationDetailResponse>(
      `/api/ops/conversations/${encodeURIComponent(id)}`
    ),

  takeoverConversation: (id: string, expected_version?: number) =>
    request<{
      conversation_id: string;
      control_mode: string;
      state: string;
      assigned_agent_id: string | null;
      takeover_source: string | null;
      pre_takeover_state: string | null;
      version: number;
    }>(
      `/api/ops/conversations/${encodeURIComponent(id)}/takeover`,
      {
        method: "POST",
        body: JSON.stringify(
          expected_version !== undefined ? { expected_version } : {}
        ),
      }
    ),

  releaseConversation: (
    id: string,
    options?: {
      expected_version?: number;
      resume_paused_outbox?: boolean;
    }
  ) =>
    request<{
      conversation_id: string;
      control_mode: string;
      state: string;
      assigned_agent_id: string | null;
      version: number;
      outbox_resume: { resumed: number; cancelled: number };
    }>(
      `/api/ops/conversations/${encodeURIComponent(id)}/release`,
      {
        method: "POST",
        body: JSON.stringify({
          ...(options?.expected_version !== undefined
            ? { expected_version: options.expected_version }
            : {}),
          resume_paused_outbox: Boolean(options?.resume_paused_outbox),
        }),
      }
    ),

  sendHumanMessage: (
    id: string,
    text: string,
    expected_version?: number
  ) =>
    request<{
      id: string;
      conversation_id: string;
      control_mode: string;
      version: number;
      text: string;
      created_at: string;
    }>(
      `/api/ops/conversations/${encodeURIComponent(id)}/messages`,
      {
        method: "POST",
        body: JSON.stringify({
          text,
          ...(expected_version !== undefined
            ? { expected_version }
            : {}),
        }),
      }
    ),

  resumeOutboxEntry: (conversationId: string, outboxId: string) =>
    request<{
      outbox_id: string;
      resumed: number;
      cancelled: number;
    }>(
      `/api/ops/conversations/${encodeURIComponent(
        conversationId
      )}/outbox/${encodeURIComponent(outboxId)}/resume`,
      {
        method: "POST",
        body: JSON.stringify({}),
      }
    ),

  cancelOutboxEntry: (conversationId: string, outboxId: string) =>
    request<{ outbox_id: string; status: string }>(
      `/api/ops/conversations/${encodeURIComponent(
        conversationId
      )}/outbox/${encodeURIComponent(outboxId)}/cancel`,
      {
        method: "POST",
        body: JSON.stringify({}),
      }
    ),

  reconcileOutboxEntry: (conversationId: string, outboxId: string) =>
    request<ReconcileOutboxResponse>(
      `/api/ops/conversations/${encodeURIComponent(
        conversationId
      )}/outbox/${encodeURIComponent(outboxId)}/reconcile`,
      { method: "POST" }
    ),

  resolveUncertainOutbox: (
    conversationId: string,
    outboxId: string,
    payload: ResolveUncertainPayload,
    operatorToken: string
  ) =>
    request<ResolveUncertainResponse>(
      `/api/ops/conversations/${encodeURIComponent(
        conversationId
      )}/outbox/${encodeURIComponent(outboxId)}/resolve-uncertain`,
      {
        method: "POST",
        headers: {
          Authorization: `Bearer ${operatorToken}`,
        },
        body: JSON.stringify(payload),
      }
    ),

  getLatestEvalReport: () =>
    request<EvalReportResponse>("/api/ops/evaluations/latest"),

  getCostMonitor: () =>
    request<CostResponse>("/api/ops/cost"),

  getSystemStatus: () =>
    request<SystemStatusResponse>("/api/ops/system"),

  // Exact mandatory evaluation API hooks (NEVER renamed or altered).
  createEvalConversation: (
    awb: string,
    tms_api_key: string,
    evalApiKey?: string
  ) =>
    request<{ conversation_id: string; messages: Array<{ text: string }> }>(
      "/api/eval/conversations",
      {
        method: "POST",
        headers: evalApiKey?.trim()
          ? { "X-Eval-API-Key": evalApiKey.trim() }
          : undefined,
        body: JSON.stringify({ awb, tms_api_key }),
      }
    ),

  sendEvalMessage: (
    conversationId: string,
    text: string,
    evalApiKey?: string
  ) =>
    request<{ messages: Array<{ text: string }> }>(
      `/api/eval/conversations/${encodeURIComponent(
        conversationId
      )}/messages`,
      {
        method: "POST",
        headers: evalApiKey?.trim()
          ? { "X-Eval-API-Key": evalApiKey.trim() }
          : undefined,
        body: JSON.stringify({ text }),
      }
    ),
};
