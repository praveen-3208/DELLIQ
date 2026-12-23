"use client";

import React, { Suspense, useCallback, useEffect, useRef, useState } from "react";
import { useSearchParams } from "next/navigation";
import {
  AlertTriangle,
  Ban,
  Bot,
  CheckCircle2,
  Hand,
  KeyRound,
  Package,
  Play,
  RefreshCw,
  Search,
  Send,
  ShieldAlert,
  ShieldCheck,
  UserCheck,
  X,
  XCircle,
} from "lucide-react";
import { useAuth } from "@/components/auth/auth-provider";
import { ApiError, delliqApi } from "@/lib/api";
import type {
  ConversationDetailResponse,
  ConversationSummary,
  OutboxActionRecord,
  ResolveUncertainReasonCode,
  ResolveUncertainResolution,
} from "@/lib/types";
import { cn, formatDateTime, formatINR, formatLabel, LANGUAGE_LABELS } from "@/lib/utils";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { EmptyState, ErrorState, LoadingState } from "@/components/ui/states";

const FILTERS = [
  { id: "all", label: "All" },
  { id: "needs_human", label: "Needs Human" },
  { id: "active", label: "AI Active" },
  { id: "resolved", label: "Resolved" },
  { id: "no_reply", label: "No Reply" },
  { id: "abusive", label: "Abusive Closed" },
  { id: "opted_out", label: "Opted Out" },
];

const REASON_OPTIONS: Record<
  ResolveUncertainResolution,
  Array<{ value: ResolveUncertainReasonCode; label: string }>
> = {
  mark_applied: [
    { value: "tms_timeline_confirmed", label: "TMS timeline confirmed" },
    { value: "courier_app_confirmed", label: "Courier app confirmed" },
    { value: "brand_ops_confirmed", label: "Brand ops confirmed" },
    { value: "other_verified", label: "Other verified evidence" },
  ],
  mark_not_applied_cancel: [
    { value: "tms_not_found_after_wait", label: "Not found on TMS after wait" },
    { value: "brand_ops_confirmed", label: "Brand ops confirmed not applied" },
    { value: "other_verified", label: "Other verified evidence" },
  ],
};

function outboxBadgeVariant(
  status: string
): "success" | "danger" | "warning" | "default" | "muted" {
  switch (status) {
    case "succeeded":
      return "success";
    case "needs_ops":
    case "uncertain_dispatch":
      return "danger";
    case "paused_human":
    case "dispatching":
    case "processing":
    case "failed_retryable":
      return "warning";
    case "cancelled":
      return "muted";
    default:
      return "default";
  }
}

function isAutoEscalatedUnassigned(item: {
  control_mode: string;
  state: string;
  assigned_agent_id?: string | null;
  takeover_source?: string | null;
}): boolean {
  if (item.assigned_agent_id) return false;
  return (
    item.state.startsWith("escalated_") ||
    (item.takeover_source === "no_reply_escalation" ||
      item.takeover_source === "customer_request")
  );
}

function InboxInner() {
  const { isLeadOrAdmin } = useAuth();
  const searchParams = useSearchParams();
  const initialId = searchParams.get("conversation");

  const [items, setItems] = useState<ConversationSummary[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(initialId);
  const [detail, setDetail] = useState<ConversationDetailResponse | null>(null);
  const [q, setQ] = useState("");
  const [filter, setFilter] = useState("all");
  const [language, setLanguage] = useState("");
  const [draftsByConvo, setDraftsByConvo] = useState<Record<string, string>>({});
  const [loadingList, setLoadingList] = useState(true);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [actionNotice, setActionNotice] = useState<string | null>(null);
  const [isConflict, setIsConflict] = useState(false);

  // Resolve Uncertain modal state (bearer token stays strictly ephemeral in memory)
  const [resolvingOutbox, setResolvingOutbox] = useState<OutboxActionRecord | null>(null);
  const [resolution, setResolution] = useState<ResolveUncertainResolution>("mark_applied");
  const [reasonCode, setReasonCode] =
    useState<ResolveUncertainReasonCode>("tms_timeline_confirmed");
  const [operatorNote, setOperatorNote] = useState("");
  const [operatorToken, setOperatorToken] = useState("");
  const [verifiedInTms, setVerifiedInTms] = useState(false);
  const [riskAcknowledged, setRiskAcknowledged] = useState(false);
  const [modalError, setModalError] = useState<string | null>(null);
  const [submittingResolve, setSubmittingResolve] = useState(false);

  const listSeqRef = useRef(0);
  const detailSeqRef = useRef(0);
  const currentDraft = selectedId ? draftsByConvo[selectedId] ?? "" : "";

  const setCurrentDraft = (value: string) => {
    if (!selectedId) return;
    setDraftsByConvo((prev) => ({ ...prev, [selectedId]: value }));
  };

  const resetResolveModal = () => {
    setResolvingOutbox(null);
    setResolution("mark_applied");
    setReasonCode("tms_timeline_confirmed");
    setOperatorNote("");
    setOperatorToken("");
    setVerifiedInTms(false);
    setRiskAcknowledged(false);
    setModalError(null);
  };

  const loadList = useCallback(
    async (opts?: { silent?: boolean }) => {
      const seq = ++listSeqRef.current;
      if (!opts?.silent) {
        setLoadingList(true);
        setError(null);
      }
      try {
        const res = await delliqApi.getConversations({
          q: q || undefined,
          filter,
          language: language || undefined,
        });
        if (opts?.silent && seq !== listSeqRef.current) return;
        setItems(res.items);
        if (!selectedId && res.items.length > 0 && !opts?.silent) {
          setSelectedId(res.items[0].id);
        }
      } catch (err) {
        if (!opts?.silent) {
          setError(err instanceof Error ? err.message : "Failed to load inbox.");
        }
      } finally {
        if (!opts?.silent) setLoadingList(false);
      }
    },
    [q, filter, language, selectedId]
  );

  const loadDetail = useCallback(async (id: string, opts?: { silent?: boolean }) => {
    const seq = ++detailSeqRef.current;
    if (!opts?.silent) {
      setLoadingDetail(true);
      setActionError(null);
      setIsConflict(false);
    }
    try {
      const res = await delliqApi.getConversationDetail(id);
      if (opts?.silent && seq !== detailSeqRef.current) return;
      setDetail(res);
    } catch (err) {
      if (!opts?.silent) {
        setActionError(err instanceof Error ? err.message : "Failed to load thread.");
      }
    } finally {
      if (!opts?.silent) setLoadingDetail(false);
    }
  }, []);

  useEffect(() => {
    const t = setTimeout(() => void loadList(), 150);
    return () => clearTimeout(t);
  }, [loadList]);

  useEffect(() => {
    if (selectedId) {
      void loadDetail(selectedId);
    } else {
      setDetail(null);
    }
  }, [selectedId, loadDetail]);

  // Quiet 10s background poll — pauses while hidden, sending, or modal open; never touches drafts/filters.
  useEffect(() => {
    const interval = setInterval(() => {
      if (typeof document !== "undefined" && document.hidden) return;
      if (sending || submittingResolve || resolvingOutbox) return;
      void loadList({ silent: true });
      if (selectedId) {
        void loadDetail(selectedId, { silent: true });
      }
    }, 10000);
    return () => clearInterval(interval);
  }, [loadList, loadDetail, selectedId, sending, submittingResolve, resolvingOutbox]);

  const handleActionFailure = async (err: unknown, fallback: string) => {
    const conflict = err instanceof ApiError && err.status === 409;
    setIsConflict(conflict);
    setActionError(err instanceof Error ? err.message : fallback);
    if (conflict && selectedId) {
      await Promise.all([loadDetail(selectedId, { silent: true }), loadList({ silent: true })]);
    }
  };

  const handleTakeover = async () => {
    if (!selectedId || !detail) return;
    setSending(true);
    setActionError(null);
    setActionNotice(null);
    setIsConflict(false);
    try {
      await delliqApi.takeoverConversation(
        selectedId,
        detail.conversation.version
      );
      setActionNotice("Human takeover active. AI responses and automated non-opt-out writes are paused.");
      await Promise.all([loadDetail(selectedId, { silent: true }), loadList({ silent: true })]);
    } catch (err) {
      await handleActionFailure(err, "Takeover failed.");
    } finally {
      setSending(false);
    }
  };

  const handleRelease = async () => {
    if (!selectedId || !detail) return;
    setSending(true);
    setActionError(null);
    setActionNotice(null);
    setIsConflict(false);
    try {
      const res = await delliqApi.releaseConversation(selectedId, {
        expected_version: detail.conversation.version,
        resume_paused_outbox: false,
      });
      setActionNotice(
        `Released to AI (state restored to ${formatLabel(res.state)}). Paused outbox rows remain held for explicit review.`
      );
      await Promise.all([loadDetail(selectedId, { silent: true }), loadList({ silent: true })]);
    } catch (err) {
      await handleActionFailure(err, "Release failed.");
    } finally {
      setSending(false);
    }
  };

  const handleSendReply = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedId || !detail || !currentDraft.trim()) return;
    setSending(true);
    setActionError(null);
    setActionNotice(null);
    setIsConflict(false);
    const textToSend = currentDraft.trim();
    try {
      await delliqApi.sendHumanMessage(
        selectedId,
        textToSend,
        detail.conversation.version
      );
      setCurrentDraft("");
      await Promise.all([loadDetail(selectedId, { silent: true }), loadList({ silent: true })]);
    } catch (err) {
      await handleActionFailure(err, "Failed to send message.");
    } finally {
      setSending(false);
    }
  };

  const handleResumeOutbox = async (outboxId: string) => {
    if (!selectedId) return;
    setSending(true);
    setActionError(null);
    setActionNotice(null);
    setIsConflict(false);
    try {
      const res = await delliqApi.resumeOutboxEntry(selectedId, outboxId);
      setActionNotice(
        res.resumed > 0
          ? "Paused outbox action resumed for dispatch."
          : res.cancelled > 0
          ? "Paused outbox action was superseded or expired and marked cancelled."
          : "No paused outbox entry required changes."
      );
      await loadDetail(selectedId, { silent: true });
    } catch (err) {
      await handleActionFailure(err, "Failed to resume outbox action.");
    } finally {
      setSending(false);
    }
  };

  const handleCancelOutbox = async (outboxId: string) => {
    if (!selectedId) return;
    setSending(true);
    setActionError(null);
    setActionNotice(null);
    setIsConflict(false);
    try {
      await delliqApi.cancelOutboxEntry(selectedId, outboxId);
      setActionNotice("Outbox action cancelled.");
      await loadDetail(selectedId, { silent: true });
    } catch (err) {
      await handleActionFailure(err, "Failed to cancel outbox action.");
    } finally {
      setSending(false);
    }
  };

  const handleReconcileOutbox = async (outboxId: string) => {
    if (!selectedId) return;
    setSending(true);
    setActionError(null);
    setActionNotice(null);
    setIsConflict(false);
    try {
      const res = await delliqApi.reconcileOutboxEntry(selectedId, outboxId);
      setActionNotice(
        res.reconciled
          ? "Causal evidence matched on TMS timeline; outbox action marked succeeded."
          : `Reconciliation kept status '${formatLabel(res.status)}'${res.reason ? ` (${res.reason})` : ""}.`
      );
      await loadDetail(selectedId, { silent: true });
    } catch (err) {
      await handleActionFailure(err, "Failed to reconcile outbox action.");
    } finally {
      setSending(false);
    }
  };

  const handleResolutionChange = (next: ResolveUncertainResolution) => {
    setResolution(next);
    setReasonCode(REASON_OPTIONS[next][0].value);
  };

  const handleSubmitResolve = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedId || !resolvingOutbox) return;
    if (!operatorToken.trim()) {
      setModalError("Operator bearer token is required.");
      return;
    }
    if (!verifiedInTms || !riskAcknowledged) {
      setModalError("Both verification and risk acknowledgement checkboxes must be confirmed.");
      return;
    }

    setSubmittingResolve(true);
    setModalError(null);
    const tokenToUse = operatorToken.trim();
    // Clear token from React state immediately before dispatching request
    setOperatorToken("");

    try {
      const res = await delliqApi.resolveUncertainOutbox(
        selectedId,
        resolvingOutbox.id,
        {
          resolution,
          reason_code: reasonCode,
          operator_note: operatorNote.trim() ? operatorNote.trim() : null,
          operator_verified_in_tms: verifiedInTms,
          confirm_risk_acknowledged: riskAcknowledged,
        },
        tokenToUse
      );
      resetResolveModal();
      setActionNotice(
        `Resolved uncertain write as ${formatLabel(res.status)} by ${res.resolved_by} (${res.operator_role}).`
      );
      await Promise.all([loadDetail(selectedId, { silent: true }), loadList({ silent: true })]);
    } catch (err) {
      if (err instanceof ApiError) {
        if (err.status === 401) {
          setModalError("Unauthorized (401): invalid, missing, or revoked operator token.");
        } else if (err.status === 403) {
          setModalError(
            `Forbidden (403): ${err.message}`
          );
        } else if (err.status === 503) {
          setModalError(
            "Operator auth is not configured on the backend (503). Uncertain resolution is fail-closed."
          );
        } else if (err.status === 422) {
          setModalError(`Validation failed (422): ${err.message}`);
        } else {
          setModalError(err.message);
        }
      } else {
        setModalError(err instanceof Error ? err.message : "Resolution failed.");
      }
    } finally {
      setSubmittingResolve(false);
    }
  };

  const convoClosed =
    Boolean(detail?.conversation.is_opted_out) ||
    detail?.conversation.control_mode === "closed";
  const convoResolved = detail?.conversation.state === "resolved";
  const takeoverDisabled =
    sending || convoClosed || convoResolved || Boolean(detail?.conversation.has_in_flight_write);

  return (
    <div className="space-y-5">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <div className="mb-1 flex items-center gap-2">
            <Badge variant="default">Unified Multilingual Inbox</Badge>
            <Badge variant="muted">EN · हिन्दी · Hinglish · தமிழ்</Badge>
          </div>
          <h1 className="text-2xl font-bold tracking-tight text-white">NDR Desk Inbox</h1>
          <p className="mt-1 text-sm text-slate-400">
            Inspect every conversation, take over atomically (blocks during in-flight or uncertain TMS writes), and manage outbox safety gates.
          </p>
        </div>
        <Button variant="secondary" size="sm" onClick={() => void loadList()}>
          <RefreshCw className="h-3.5 w-3.5" />
          Refresh
        </Button>
      </div>

      {/* Filters */}
      <div className="flex flex-col gap-3 lg:flex-row lg:items-center">
        <div className="relative flex-1">
          <Search className="absolute left-3 top-3 h-4 w-4 text-slate-500" />
          <Input
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="Search AWB, brand, city, or customer..."
            className="pl-9"
          />
        </div>
        <select
          value={language}
          onChange={(e) => setLanguage(e.target.value)}
          className="h-10 rounded-lg border border-border bg-navy-900 px-3 text-sm text-slate-200 focus:border-brand-blue focus:outline-none"
        >
          <option value="">All Languages</option>
          <option value="en">English</option>
          <option value="hi">हिन्दी (Hindi)</option>
          <option value="hinglish">Hinglish</option>
          <option value="ta">தமிழ் (Tamil)</option>
        </select>
        <div className="flex flex-wrap gap-1.5">
          {FILTERS.map((f) => (
            <button
              key={f.id}
              type="button"
              onClick={() => setFilter(f.id)}
              className={cn(
                "rounded-full border px-3 py-1.5 text-xs font-medium transition-colors",
                filter === f.id
                  ? "border-brand-blue bg-brand-blue/20 text-blue-200"
                  : "border-border bg-navy-900 text-slate-400 hover:text-slate-100"
              )}
            >
              {f.label}
            </button>
          ))}
        </div>
      </div>

      {error && <ErrorState message={error} onRetry={() => void loadList()} />}

      <div className="grid gap-5 lg:grid-cols-12">
        {/* Left pane: conversation list */}
        <Card className="flex max-h-[760px] flex-col overflow-hidden lg:col-span-4">
          <div className="border-b border-border px-4 py-3 text-xs font-semibold uppercase tracking-wider text-slate-400">
            Conversations ({items.length})
          </div>
          <div className="flex-1 divide-y divide-border overflow-y-auto">
            {loadingList ? (
              <div className="p-6">
                <LoadingState label="Loading threads..." />
              </div>
            ) : items.length === 0 ? (
              <div className="p-6">
                <EmptyState
                  title="No conversations yet"
                  description="Start a session in the Chat Simulator or ingest NDRs via the TMS worker."
                />
              </div>
            ) : (
              items.map((item) => {
                const autoEsc = isAutoEscalatedUnassigned(item);
                const hasDraft = Boolean(draftsByConvo[item.id]?.trim());
                return (
                  <button
                    key={item.id}
                    type="button"
                    onClick={() => setSelectedId(item.id)}
                    className={cn(
                      "w-full p-4 text-left transition-colors hover:bg-navy-800/70",
                      selectedId === item.id &&
                        "bg-brand-blue/10 ring-1 ring-inset ring-brand-blue/40"
                    )}
                  >
                    <div className="flex items-start justify-between gap-2">
                      <span className="font-mono text-xs font-semibold text-white">
                        {item.awb}
                      </span>
                      <Badge
                        variant={
                          item.is_opted_out
                            ? "danger"
                            : item.control_mode === "human" && item.assigned_agent_id
                            ? "warning"
                            : autoEsc
                            ? "default"
                            : item.state === "resolved"
                            ? "success"
                            : item.control_mode === "closed"
                            ? "muted"
                            : "default"
                        }
                      >
                        {item.is_opted_out
                          ? "STOP"
                          : item.control_mode === "human" && item.assigned_agent_id
                          ? "Human Active"
                          : autoEsc
                          ? "Unassigned Escalation"
                          : formatLabel(item.outcome_action || item.state)}
                      </Badge>
                    </div>
                    <p className="mt-1 text-xs font-medium text-slate-200">
                      {item.customer_name} · {item.brand} ({item.city})
                    </p>
                    <p className="mt-1 truncate text-xs text-slate-400">
                      {item.last_message || formatLabel(item.reason_code)}
                    </p>
                    <div className="mt-2 flex items-center justify-between text-[11px] text-slate-500">
                      <span>
                        {LANGUAGE_LABELS[item.detected_language] || item.detected_language}
                        {hasDraft && (
                          <span className="ml-1.5 text-amber-300">· Draft</span>
                        )}
                      </span>
                      <span>{formatDateTime(item.last_message_at || item.updated_at)}</span>
                    </div>
                  </button>
                );
              })
            )}
          </div>
        </Card>

        {/* Right pane: thread + context + controls */}
        <Card className="flex min-h-[580px] max-h-[760px] flex-col overflow-hidden lg:col-span-8">
          {!selectedId ? (
            <div className="flex flex-1 items-center justify-center p-8">
              <EmptyState
                title="Select a conversation"
                description="Choose an NDR shipment thread from the left pane to view full UTF-8 chat history and takeover controls."
              />
            </div>
          ) : loadingDetail || !detail ? (
            <div className="flex flex-1 items-center justify-center p-8">
              <LoadingState label="Loading conversation detail..." />
            </div>
          ) : (
            <>
              {/* Thread header */}
              <div className="flex flex-col gap-3 border-b border-border bg-navy-900/80 p-4 sm:flex-row sm:items-center sm:justify-between">
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <Package className="h-4 w-4 text-brand-glow" />
                    <span className="font-mono text-sm font-bold text-white">
                      {detail.shipment.awb}
                    </span>
                    <Badge variant="muted">{detail.shipment.brand}</Badge>
                    <Badge variant="muted">{formatLabel(detail.shipment.reason_code)}</Badge>
                    {detail.conversation.is_opted_out ? (
                      <Badge variant="danger">Control: OPTED OUT</Badge>
                    ) : detail.conversation.control_mode === "human" &&
                      detail.conversation.assigned_agent_id ? (
                      <Badge variant="warning">
                        Human Active ({detail.conversation.assigned_agent_id})
                      </Badge>
                    ) : isAutoEscalatedUnassigned(detail.conversation) ? (
                      <Badge variant="default">
                        Unassigned Auto-Escalation
                        {detail.conversation.takeover_source
                          ? ` · ${formatLabel(detail.conversation.takeover_source)}`
                          : ""}
                      </Badge>
                    ) : detail.conversation.control_mode === "closed" ? (
                      <Badge variant="muted">Control: CLOSED</Badge>
                    ) : (
                      <Badge variant="success">
                        Control: AI · v{detail.conversation.version}
                      </Badge>
                    )}
                    {detail.conversation.has_in_flight_write && (
                      <Badge variant="danger">
                        <AlertTriangle className="h-3 w-3" />
                        Write In-Flight / Uncertain
                      </Badge>
                    )}
                  </div>
                  <p className="mt-1 text-xs text-slate-400">
                    {detail.shipment.customer_name} · {detail.shipment.city} ({detail.shipment.pincode}) · COD ₹
                    {detail.shipment.cod_amount} · Est. cost{" "}
                    {formatINR(detail.conversation.estimated_cost_inr)} · State:{" "}
                    {formatLabel(detail.conversation.state)}
                    {detail.conversation.pre_takeover_state
                      ? ` (prior: ${formatLabel(detail.conversation.pre_takeover_state)})`
                      : ""}
                  </p>
                </div>

                <div className="flex shrink-0 items-center gap-2">
                  {detail.conversation.is_opted_out ? (
                    <Badge variant="danger">
                      <Ban className="h-3 w-3" />
                      Opted Out (Locked)
                    </Badge>
                  ) : detail.conversation.control_mode === "human" ? (
                    <Button
                      variant="success"
                      size="sm"
                      disabled={sending || convoResolved}
                      onClick={() => void handleRelease()}
                    >
                      <Bot className="h-3.5 w-3.5" />
                      Release to AI
                    </Button>
                  ) : (
                    <Button
                      variant="secondary"
                      size="sm"
                      disabled={takeoverDisabled}
                      title={
                        detail.conversation.has_in_flight_write
                          ? "Blocked while a non-opt-out TMS write is processing, dispatching, or uncertain."
                          : convoResolved
                          ? "Resolved conversations cannot be taken over."
                          : undefined
                      }
                      onClick={() => void handleTakeover()}
                    >
                      <Hand className="h-3.5 w-3.5" />
                      Take Over
                    </Button>
                  )}
                </div>
              </div>

              {actionError && (
                <div
                  className={cn(
                    "flex items-start gap-2 border-b px-4 py-2.5 text-xs",
                    isConflict
                      ? "border-amber-500/40 bg-amber-500/10 text-amber-100"
                      : "border-rose-500/30 bg-rose-500/10 text-rose-200"
                  )}
                >
                  <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                  <span>
                    {isConflict && <strong className="mr-1">Conflict (409):</strong>}
                    {actionError}
                  </span>
                </div>
              )}

              {actionNotice && (
                <div className="flex items-start justify-between gap-2 border-b border-emerald-500/30 bg-emerald-500/10 px-4 py-2 text-xs text-emerald-200">
                  <span>{actionNotice}</span>
                  <button
                    type="button"
                    className="text-emerald-300/80 hover:text-emerald-100"
                    onClick={() => setActionNotice(null)}
                  >
                    <X className="h-3.5 w-3.5" />
                  </button>
                </div>
              )}

              {/* Messages + Outbox + Audit */}
              <div className="flex-1 space-y-3 overflow-y-auto p-4">
                {detail.messages.map((m) => {
                  const isInbound = m.direction === "inbound";
                  const isHuman = m.sender_type === "human_agent";
                  return (
                    <div
                      key={m.id}
                      className={cn("flex flex-col", isInbound ? "items-start" : "items-end")}
                    >
                      <div
                        className={cn(
                          "max-w-[85%] rounded-2xl px-4 py-2.5 text-sm leading-relaxed",
                          isInbound
                            ? "rounded-bl-sm border border-border bg-navy-800 text-slate-100"
                            : isHuman
                            ? "rounded-br-sm border border-amber-500/35 bg-amber-500/15 text-amber-100"
                            : "rounded-br-sm border border-brand-blue/35 bg-brand-electric/25 text-blue-50"
                        )}
                      >
                        <p className="whitespace-pre-wrap break-words">{m.text}</p>
                      </div>
                      <span className="mt-1 flex items-center gap-1.5 px-1 text-[10px] text-slate-500">
                        {isHuman && <UserCheck className="h-3 w-3 text-amber-400" />}
                        {formatLabel(m.sender_type)}
                        {m.is_reminder && " (Reminder 1/1)"}
                        {" · "}
                        {formatDateTime(m.created_at)}
                      </span>
                    </div>
                  );
                })}

                {/* TMS Writeback Outbox */}
                {detail.outbox_actions.length > 0 && (
                  <div className="mt-4 rounded-xl border border-brand-emerald/25 bg-brand-emerald/5 p-3">
                    <p className="mb-2 flex items-center gap-1.5 text-xs font-semibold text-emerald-300">
                      <ShieldCheck className="h-3.5 w-3.5" />
                      TMS Writeback Outbox (Backend Verified)
                    </p>
                    <div className="space-y-2">
                      {detail.outbox_actions.map((ob) => (
                        <div
                          key={ob.id}
                          className="rounded-lg border border-border/60 bg-navy-900/90 px-3 py-2 text-xs"
                        >
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <div className="min-w-0">
                              <span className="font-medium text-slate-100">
                                {formatLabel(ob.action_type)}
                              </span>
                              <span className="ml-2 font-mono text-[10px] text-slate-500">
                                key: {ob.idempotency_key.slice(0, 14)}…
                              </span>
                              {ob.dispatch_attempt_id && (
                                <span className="ml-2 font-mono text-[10px] text-slate-500">
                                  attempt: {ob.dispatch_attempt_id.slice(0, 8)}
                                </span>
                              )}
                            </div>
                            <Badge variant={outboxBadgeVariant(ob.status)}>
                              {ob.status === "succeeded" && <CheckCircle2 className="h-3 w-3" />}
                              {ob.status === "uncertain_dispatch" && (
                                <AlertTriangle className="h-3 w-3" />
                              )}
                              {formatLabel(ob.status)}
                            </Badge>
                          </div>

                          {(ob.last_error || ob.reconcile_attempts > 0 || ob.lease_expires_at) && (
                            <p className="mt-1 text-[11px] text-slate-400">
                              Attempts: {ob.attempts}
                              {ob.reconcile_attempts > 0
                                ? ` · Reconcile checks: ${ob.reconcile_attempts}`
                                : ""}
                              {ob.last_error ? ` · ${ob.last_error}` : ""}
                              {ob.lease_expires_at
                                ? ` · Lease until ${formatDateTime(ob.lease_expires_at)}`
                                : ""}
                            </p>
                          )}

                          {/* Action Controls */}
                          {(ob.status === "paused_human" ||
                            ob.status === "pending" ||
                            ob.status === "failed_retryable" ||
                            ob.status === "uncertain_dispatch") && (
                            <div className="mt-2 flex flex-wrap gap-2">
                              {ob.status === "paused_human" && isLeadOrAdmin && (
                                <Button
                                  size="sm"
                                  variant="success"
                                  disabled={sending}
                                  onClick={() => void handleResumeOutbox(ob.id)}
                                >
                                  <Play className="h-3 w-3" />
                                  Resume
                                </Button>
                              )}
                              {(ob.status === "paused_human" ||
                                ob.status === "pending" ||
                                ob.status === "failed_retryable") &&
                                isLeadOrAdmin && (
                                <Button
                                  size="sm"
                                  variant="secondary"
                                  disabled={sending}
                                  onClick={() => void handleCancelOutbox(ob.id)}
                                >
                                  <XCircle className="h-3 w-3" />
                                  Cancel
                                </Button>
                              )}
                              {ob.status === "uncertain_dispatch" && (
                                <>
                                  <Button
                                    size="sm"
                                    variant="secondary"
                                    disabled={sending}
                                    onClick={() => void handleReconcileOutbox(ob.id)}
                                  >
                                    <RefreshCw className="h-3 w-3" />
                                    Reconcile (GET)
                                  </Button>
                                  {isLeadOrAdmin && (
                                    <Button
                                      size="sm"
                                      variant="danger"
                                      disabled={sending}
                                      onClick={() => {
                                        setResolvingOutbox(ob);
                                        setModalError(null);
                                      }}
                                    >
                                      <ShieldAlert className="h-3 w-3" />
                                      Resolve Uncertain
                                    </Button>
                                  )}
                                </>
                              )}
                            </div>
                          )}
                        </div>
                      ))}
                    </div>
                  </div>
                )}

                {/* Audit Trail */}
                {detail.audit_events.length > 0 && (
                  <div className="mt-3 rounded-xl border border-border bg-navy-900/50 p-3">
                    <p className="mb-2 text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                      Audit Events
                    </p>
                    <div className="space-y-1.5">
                      {detail.audit_events.slice(0, 10).map((ev) => {
                        const role =
                          typeof ev.metadata?.operator_role === "string"
                            ? ev.metadata.operator_role
                            : null;
                        const reason =
                          typeof ev.metadata?.reason_code === "string"
                            ? ev.metadata.reason_code
                            : null;
                        return (
                          <div
                            key={ev.id}
                            className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-400"
                          >
                            <span className="truncate">
                              <span className="font-medium text-slate-200">
                                {formatLabel(ev.event_type)}
                              </span>
                              {ev.actor_id && (
                                <span className="ml-1.5 font-mono text-slate-300">
                                  by {ev.actor_id}
                                </span>
                              )}
                              {role && (
                                <span className="ml-1 rounded bg-navy-800 px-1.5 py-0.5 text-[10px] text-blue-300">
                                  {role}
                                </span>
                              )}
                              {reason && (
                                <span className="ml-1.5 text-slate-400">({reason})</span>
                              )}
                            </span>
                            <span className="shrink-0 text-[10px] text-slate-500">
                              {formatDateTime(ev.created_at)}
                            </span>
                          </div>
                        );
                      })}
                    </div>
                  </div>
                )}
              </div>

              {/* Human Reply Composer */}
              <form
                onSubmit={(e) => void handleSendReply(e)}
                className="flex items-center gap-2 border-t border-border bg-navy-900/80 p-3"
              >
                <Input
                  value={currentDraft}
                  onChange={(e) => setCurrentDraft(e.target.value)}
                  disabled={convoClosed || sending}
                  placeholder={
                    detail.conversation.is_opted_out
                      ? "Customer opted out (STOP) — outbound messaging permanently blocked."
                      : detail.conversation.control_mode === "closed"
                      ? "Conversation is closed — outbound messaging blocked."
                      : "Reply as ops desk agent (auto-activates Human Takeover lock)..."
                  }
                />
                <Button
                  type="submit"
                  disabled={convoClosed || sending || !currentDraft.trim()}
                >
                  <Send className="h-4 w-4" />
                  Send
                </Button>
              </form>
            </>
          )}
        </Card>
      </div>

      {/* RBAC-Protected Resolve Uncertain Modal */}
      {resolvingOutbox && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4 backdrop-blur-sm"
          role="dialog"
          aria-modal="true"
          aria-labelledby="resolve-uncertain-title"
        >
          <Card className="w-full max-w-lg border-rose-500/40 bg-navy-900 p-5 shadow-2xl">
            <div className="mb-3 flex items-start justify-between gap-3">
              <div>
                <h2
                  id="resolve-uncertain-title"
                  className="flex items-center gap-2 text-base font-semibold text-white"
                >
                  <ShieldAlert className="h-4 w-4 text-rose-400" />
                  Resolve Uncertain TMS Write
                </h2>
                <p className="mt-1 text-xs text-slate-400">
                  {formatLabel(resolvingOutbox.action_type)} · Outbox{" "}
                  <span className="font-mono text-slate-300">
                    {resolvingOutbox.id.slice(0, 8)}…
                  </span>
                  . Requires <code className="text-blue-300">ops_lead</code> or{" "}
                  <code className="text-blue-300">admin</code> Bearer credentials.
                </p>
              </div>
              <button
                type="button"
                className="text-slate-400 hover:text-white"
                onClick={resetResolveModal}
                disabled={submittingResolve}
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            {modalError && (
              <div className="mb-3 rounded-lg border border-rose-500/40 bg-rose-500/10 px-3 py-2 text-xs text-rose-200">
                {modalError}
              </div>
            )}

            <form onSubmit={(e) => void handleSubmitResolve(e)} className="space-y-3.5 text-xs">
              <div>
                <label className="mb-1 block font-medium text-slate-300">Resolution</label>
                <select
                  value={resolution}
                  onChange={(e) =>
                    handleResolutionChange(e.target.value as ResolveUncertainResolution)
                  }
                  disabled={submittingResolve}
                  className="h-9 w-full rounded-lg border border-border bg-navy-950 px-3 text-xs text-slate-100 focus:border-brand-blue focus:outline-none"
                >
                  <option value="mark_applied">Mark Applied (Succeeded on TMS)</option>
                  <option value="mark_not_applied_cancel">
                    Mark Not Applied &amp; Cancel
                  </option>
                </select>
              </div>

              <div>
                <label className="mb-1 block font-medium text-slate-300">Reason Code</label>
                <select
                  value={reasonCode}
                  onChange={(e) =>
                    setReasonCode(e.target.value as ResolveUncertainReasonCode)
                  }
                  disabled={submittingResolve}
                  className="h-9 w-full rounded-lg border border-border bg-navy-950 px-3 text-xs text-slate-100 focus:border-brand-blue focus:outline-none"
                >
                  {REASON_OPTIONS[resolution].map((opt) => (
                    <option key={opt.value} value={opt.value}>
                      {opt.label} ({opt.value})
                    </option>
                  ))}
                </select>
              </div>

              <div>
                <label className="mb-1 block font-medium text-slate-300">
                  Operator Note (optional, max 160 chars)
                </label>
                <Input
                  value={operatorNote}
                  onChange={(e) => setOperatorNote(e.target.value)}
                  maxLength={160}
                  disabled={submittingResolve}
                  placeholder="Short non-PII verification note..."
                />
                <p className="mt-1 text-[10px] text-amber-300/90">
                  Do NOT enter customer names, phone numbers, addresses, emails, or pincodes.
                  Raw notes are never stored in immutable audit events. ({operatorNote.length}/160)
                </p>
              </div>

              <div>
                <label className="mb-1 flex items-center gap-1.5 font-medium text-slate-300">
                  <KeyRound className="h-3.5 w-3.5 text-brand-glow" />
                  Operator Bearer Token (ephemeral, cleared on submit/close)
                </label>
                <Input
                  type="password"
                  autoComplete="off"
                  value={operatorToken}
                  onChange={(e) => setOperatorToken(e.target.value)}
                  disabled={submittingResolve}
                  placeholder="Enter ops_lead / admin token..."
                  required
                />
              </div>

              <label className="flex items-start gap-2 rounded-lg border border-border bg-navy-950/70 p-2.5 text-slate-300">
                <input
                  type="checkbox"
                  checked={verifiedInTms}
                  onChange={(e) => setVerifiedInTms(e.target.checked)}
                  disabled={submittingResolve}
                  className="mt-0.5 accent-emerald-500"
                />
                <span>
                  I have independently verified this write status directly in TMS or with
                  operations.
                </span>
              </label>

              <label className="flex items-start gap-2 rounded-lg border border-border bg-navy-950/70 p-2.5 text-slate-300">
                <input
                  type="checkbox"
                  checked={riskAcknowledged}
                  onChange={(e) => setRiskAcknowledged(e.target.checked)}
                  disabled={submittingResolve}
                  className="mt-0.5 accent-rose-500"
                />
                <span>
                  I acknowledge a delayed external request may still settle on TMS and that
                  this action is permanently recorded in the audit log.
                </span>
              </label>

              <div className="flex justify-end gap-2 pt-2">
                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  disabled={submittingResolve}
                  onClick={resetResolveModal}
                >
                  Cancel
                </Button>
                <Button
                  type="submit"
                  variant="danger"
                  size="sm"
                  disabled={
                    submittingResolve ||
                    !operatorToken.trim() ||
                    !verifiedInTms ||
                    !riskAcknowledged
                  }
                >
                  {submittingResolve ? "Submitting..." : "Confirm Resolution"}
                </Button>
              </div>
            </form>
          </Card>
        </div>
      )}
    </div>
  );
}

export default function InboxPage() {
  return (
    <Suspense fallback={<LoadingState label="Initializing Unified Inbox..." />}>
      <InboxInner />
    </Suspense>
  );
}
