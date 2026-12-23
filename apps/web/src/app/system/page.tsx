"use client";

import React, { useCallback, useEffect, useState } from "react";
import { CheckCircle2, Database, Lock, RefreshCw, Server, ShieldAlert, XCircle } from "lucide-react";
import { API_BASE_URL, delliqApi } from "@/lib/api";
import type { SystemStatusResponse } from "@/lib/types";
import { formatDateTime, formatLabel } from "@/lib/utils";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { ErrorState, LoadingState } from "@/components/ui/states";

function BoolRow({ label, ok, okText = "Configured", badText = "Missing" }: { label: string; ok: boolean; okText?: string; badText?: string }) {
  return (
    <div className="flex items-center justify-between py-2.5 text-sm">
      <span className="text-slate-300">{label}</span>
      <span className="flex items-center gap-1.5">
        {ok ? (
          <CheckCircle2 className="h-4 w-4 text-brand-emerald" />
        ) : (
          <XCircle className="h-4 w-4 text-amber-400" />
        )}
        <span className={ok ? "text-xs font-medium text-emerald-300" : "text-xs font-medium text-amber-300"}>
          {ok ? okText : badText}
        </span>
      </span>
    </div>
  );
}

export default function SystemPage() {
  const [data, setData] = useState<SystemStatusResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setData(await delliqApi.getSystemStatus());
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load system status.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <div className="mb-1 flex items-center gap-2">
            <Badge variant="default">System Status</Badge>
            <Badge variant="muted">Secrets Redacted</Badge>
          </div>
          <h1 className="text-2xl font-bold tracking-tight text-white">Platform Health &amp; Controls</h1>
          <p className="mt-1 text-sm text-slate-400">
            API URL: <span className="font-mono text-slate-300">{API_BASE_URL || "same-origin (/api)"}</span> (only boolean configuration flags are returned).
          </p>
        </div>
        <Button variant="secondary" size="sm" onClick={() => void load()}>
          <RefreshCw className="h-3.5 w-3.5" />
          Refresh
        </Button>
      </div>

      {loading && <LoadingState label="Checking backend health..." />}
      {!loading && error && <ErrorState message={error} onRetry={() => void load()} />}

      {!loading && !error && data && (
        <div className="grid gap-6 lg:grid-cols-2">
          <Card>
            <CardHeader>
              <CardTitle className="flex items-center gap-2">
                <Database className="h-4 w-4 text-brand-glow" />
                Core Infrastructure
              </CardTitle>
              <CardDescription>
                {data.service} v{data.version} · Checked {formatDateTime(data.timestamp)}
              </CardDescription>
            </CardHeader>
            <CardContent className="divide-y divide-border">
              <BoolRow
                label="PostgreSQL Database"
                ok={data.database.connected}
                okText="Connected"
                badText={data.database.error || "Disconnected"}
              />
              <div className="flex items-center justify-between py-2.5 text-sm">
                <span className="text-slate-300">Environment</span>
                <Badge variant="muted">{data.environment}</Badge>
              </div>
              <div className="flex items-center justify-between py-2.5 text-sm">
                <span className="text-slate-300">Global Opt-Out Registry</span>
                <span className="font-mono text-xs text-white">{data.opt_out_registry_count} phone hashes</span>
              </div>
              <div className="flex items-center justify-between py-2.5 text-sm">
                <span className="text-slate-300">LLM Provider / Model</span>
                <span className="font-mono text-xs text-emerald-300">
                  {data.llm.provider} / {data.llm.model}
                </span>
              </div>
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle className="flex items-center gap-2">
                <Lock className="h-4 w-4 text-brand-emerald" />
                Security &amp; TMS Configuration
              </CardTitle>
              <CardDescription>Secret values are never sent to the browser</CardDescription>
            </CardHeader>
            <CardContent className="divide-y divide-border">
              <BoolRow label="PII AES-256-GCM Key" ok={data.security.pii_encryption_configured} />
              <BoolRow label="PII HMAC-SHA256 Key" ok={data.security.pii_hmac_configured} />
              <BoolRow
                label="Operator Auth (all /api/ops/* routes)"
                ok={data.security.operator_auth_configured}
                okText="Configured"
                badText="Fail-closed (unset)"
              />
              <BoolRow label="TMS Sandbox API Key" ok={data.tms.api_key_configured} />
              <BoolRow label="TMS Webhook Secret" ok={data.tms.webhook_secret_configured} />
              <div className="flex items-center justify-between py-2.5 text-sm">
                <span className="text-slate-300">TMS Rate Limit Ceiling</span>
                <span className="font-mono text-xs text-blue-300">
                  {data.tms.max_requests_per_minute} req/min (cap 30)
                </span>
              </div>
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle className="flex items-center gap-2">
                <Server className="h-4 w-4 text-brand-glow" />
                Transactional Outbox Queue
              </CardTitle>
              <CardDescription>Idempotent TMS writeback ledger counts</CardDescription>
            </CardHeader>
            <CardContent>
              <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">
                {[
                  "pending",
                  "processing",
                  "dispatching",
                  "uncertain_dispatch",
                  "succeeded",
                  "failed_retryable",
                  "needs_ops",
                  "paused_human",
                  "cancelled",
                ].map((s) => (
                  <div key={s} className="rounded-lg border border-border bg-navy-900 p-3">
                    <p className="text-[11px] uppercase tracking-wider text-slate-400">
                      {formatLabel(s)}
                    </p>
                    <p className="mt-1 text-xl font-bold text-white">
                      {data.outbox_counts[s] || 0}
                    </p>
                  </div>
                ))}
              </div>
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle className="flex items-center gap-2">
                <ShieldAlert className="h-4 w-4 text-amber-400" />
                Active Policy Guardrails
              </CardTitle>
              <CardDescription>Enforced deterministically in backend code</CardDescription>
            </CardHeader>
            <CardContent className="divide-y divide-border text-sm">
              <div className="flex items-center justify-between py-2.5">
                <span className="text-slate-300">Scheduling Timezone</span>
                <span className="font-mono text-xs text-white">{data.policies.timezone} (no Sundays)</span>
              </div>
              <div className="flex items-center justify-between py-2.5">
                <span className="text-slate-300">Max Reminders</span>
                <Badge variant="success">{data.policies.max_reminders} max</Badge>
              </div>
              <div className="flex items-center justify-between py-2.5">
                <span className="text-slate-300">Reminder / Handoff Delay</span>
                <span className="font-mono text-xs text-slate-200">
                  {data.policies.reminder_delay_minutes}m / {data.policies.handoff_delay_minutes}m
                </span>
              </div>
              <div className="flex items-center justify-between py-2.5">
                <span className="text-slate-300">Cost Alert Threshold</span>
                <span className="font-mono text-xs text-emerald-300">
                  ₹{data.policies.cost_alert_threshold_inr.toFixed(2)} / rescue
                </span>
              </div>
              <div className="flex items-center justify-between py-2.5">
                <span className="text-slate-300">Outbox Dispatch Deadline / Lease TTL</span>
                <span className="font-mono text-xs text-slate-200">
                  {data.policies.outbox_dispatch_deadline_seconds}s /{" "}
                  {data.policies.outbox_lease_ttl_seconds}s
                </span>
              </div>
            </CardContent>
          </Card>
        </div>
      )}
    </div>
  );
}
