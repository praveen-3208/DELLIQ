"use client";

import React, { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import {
  AlertOctagon,
  ArrowUpRight,
  CheckCircle2,
  CircleDollarSign,
  Clock3,
  MessageSquare,
  Package,
  RefreshCw,
  ShieldAlert,
  TrendingUp,
} from "lucide-react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { delliqApi } from "@/lib/api";
import type { OverviewResponse } from "@/lib/types";
import { formatDateTime, formatINR, formatLabel, LANGUAGE_LABELS } from "@/lib/utils";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { EmptyState, ErrorState, LoadingState } from "@/components/ui/states";

const CHART_COLORS = ["#10B981", "#3B82F6", "#60A5FA", "#F59E0B", "#F43F5E", "#8B5CF6"];

function KpiCard({
  label,
  value,
  sub,
  icon: Icon,
  accent = "blue",
}: {
  label: string;
  value: string | number;
  sub: string;
  icon: React.ComponentType<{ className?: string }>;
  accent?: "blue" | "emerald" | "amber" | "rose";
}) {
  const accentMap = {
    blue: "text-brand-glow bg-brand-blue/15 border-brand-blue/25",
    emerald: "text-emerald-300 bg-brand-emerald/15 border-brand-emerald/25",
    amber: "text-amber-300 bg-amber-500/15 border-amber-500/25",
    rose: "text-rose-300 bg-rose-500/15 border-rose-500/25",
  }[accent];

  return (
    <Card className="transition-all hover:border-navy-600">
      <CardContent className="p-5">
        <div className="flex items-start justify-between gap-3">
          <div className="space-y-1.5">
            <p className="text-xs font-medium uppercase tracking-wider text-slate-400">
              {label}
            </p>
            <p className="text-2xl font-bold tracking-tight text-white">{value}</p>
            <p className="text-xs text-slate-400">{sub}</p>
          </div>
          <div className={`rounded-lg border p-2.5 ${accentMap}`}>
            <Icon className="h-4 w-4" />
          </div>
        </div>
      </CardContent>
    </Card>
  );
}

export default function OverviewPage() {
  const [data, setData] = useState<OverviewResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await delliqApi.getOverview();
      setData(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load overview.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-4 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <div className="mb-1.5 flex items-center gap-2">
            <Badge variant="default">Rescue Control Tower</Badge>
            <Badge variant="muted">Live DB Source</Badge>
            {data && (
              <Badge variant={data.kpis.llm_provider === "mock" ? "warning" : "success"}>
                LLM: {data.kpis.llm_provider}
              </Badge>
            )}
          </div>
          <h1 className="text-2xl font-bold tracking-tight text-white sm:text-3xl">
            DELLIQ Overview
          </h1>
          <p className="mt-1 text-sm text-slate-400">
            Every failed delivery deserves a second chance. Real-time operational metrics from PostgreSQL.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button variant="secondary" size="sm" onClick={() => void load()}>
            <RefreshCw className="h-3.5 w-3.5" />
            Refresh
          </Button>
          <Link href="/simulator">
            <Button size="sm">
              Open Simulator
              <ArrowUpRight className="h-3.5 w-3.5" />
            </Button>
          </Link>
        </div>
      </div>

      {loading && <LoadingState label="Fetching Rescue Control Tower metrics..." />}
      {!loading && error && <ErrorState message={error} onRetry={() => void load()} />}

      {!loading && !error && data && (
        <>
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <KpiCard
              label="Total NDR Shipments"
              value={data.kpis.total_ndrs}
              sub={`${data.kpis.rto_count} marked RTO · ${data.kpis.opted_out_count} opted out`}
              icon={Package}
              accent="blue"
            />
            <KpiCard
              label="Customers Contacted"
              value={data.kpis.customers_contacted}
              sub={`${data.kpis.pending_conversations} pending active threads`}
              icon={MessageSquare}
              accent="blue"
            />
            <KpiCard
              label="Shipments Rescued"
              value={data.kpis.shipments_rescued}
              sub={`${data.kpis.rescue_rate_pct.toFixed(1)}% rescue success rate`}
              icon={CheckCircle2}
              accent="emerald"
            />
            <KpiCard
              label="Cost / Rescued"
              value={formatINR(data.kpis.cost_per_rescued_inr)}
              sub={`Target ≤ ${formatINR(data.kpis.cost_target_inr)} · Total ${formatINR(data.kpis.total_estimated_cost_inr)}`}
              icon={CircleDollarSign}
              accent={
                data.kpis.cost_per_rescued_inr <= data.kpis.cost_target_inr
                  ? "emerald"
                  : "rose"
              }
            />
          </div>

          <div className="grid gap-4 sm:grid-cols-3">
            <KpiCard
              label="Rescue Success %"
              value={`${data.kpis.rescue_rate_pct.toFixed(1)}%`}
              sub="Rescued ÷ Customers contacted"
              icon={TrendingUp}
              accent="emerald"
            />
            <KpiCard
              label="Pending Conversations"
              value={data.kpis.pending_conversations}
              sub="Awaiting reply, confirmation, or outbox"
              icon={Clock3}
              accent="blue"
            />
            <KpiCard
              label="Human Escalations"
              value={data.kpis.human_escalations}
              sub="Human takeover or no-reply / TMS handoff"
              icon={ShieldAlert}
              accent={data.kpis.human_escalations > 0 ? "amber" : "emerald"}
            />
          </div>

          {data.kpis.total_ndrs === 0 ? (
            <Card>
              <CardContent className="p-6">
                <EmptyState
                  title="No live NDR shipments ingested yet"
                  description="All figures above are real zeros from PostgreSQL — no fake live data is shown. Start a test conversation in the Chat Simulator or run the TMS poller worker to populate live NDR activity. You can also view the 300-case benchmark in Evaluation Reports."
                />
              </CardContent>
            </Card>
          ) : (
            <div className="grid gap-6 lg:grid-cols-2">
              <Card>
                <CardHeader>
                  <CardTitle>Failure Categories</CardTitle>
                  <CardDescription>Distribution of ingested NDR reason codes</CardDescription>
                </CardHeader>
                <CardContent className="h-72">
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart
                      data={data.failure_categories.map((d) => ({
                        ...d,
                        label: formatLabel(d.name),
                      }))}
                      layout="vertical"
                      margin={{ left: 16, right: 20 }}
                    >
                      <CartesianGrid stroke="#1D2C4D" strokeDasharray="3 3" horizontal={false} />
                      <XAxis type="number" stroke="#94A3B8" fontSize={12} />
                      <YAxis
                        type="category"
                        dataKey="label"
                        stroke="#CBD5E1"
                        fontSize={11}
                        width={140}
                      />
                      <Tooltip
                        contentStyle={{
                          background: "#0C1426",
                          border: "1px solid #1D2C4D",
                          borderRadius: 8,
                          color: "#F1F5F9",
                        }}
                      />
                      <Bar dataKey="count" radius={[0, 6, 6, 0]}>
                        {data.failure_categories.map((_, idx) => (
                          <Cell key={idx} fill={CHART_COLORS[idx % CHART_COLORS.length]} />
                        ))}
                      </Bar>
                    </BarChart>
                  </ResponsiveContainer>
                </CardContent>
              </Card>

              <Card>
                <CardHeader>
                  <CardTitle>Action &amp; Workflow Breakdown</CardTitle>
                  <CardDescription>Current state or final outcome across conversations</CardDescription>
                </CardHeader>
                <CardContent className="h-72">
                  <ResponsiveContainer width="100%" height="100%">
                    <PieChart>
                      <Pie
                        data={data.action_breakdown.map((d) => ({
                          ...d,
                          label: formatLabel(d.name),
                        }))}
                        dataKey="count"
                        nameKey="label"
                        cx="50%"
                        cy="50%"
                        innerRadius={58}
                        outerRadius={95}
                        paddingAngle={2}
                      >
                        {data.action_breakdown.map((_, idx) => (
                          <Cell key={idx} fill={CHART_COLORS[idx % CHART_COLORS.length]} />
                        ))}
                      </Pie>
                      <Tooltip
                        contentStyle={{
                          background: "#0C1426",
                          border: "1px solid #1D2C4D",
                          borderRadius: 8,
                          color: "#F1F5F9",
                        }}
                      />
                    </PieChart>
                  </ResponsiveContainer>
                  <div className="mt-2 flex flex-wrap justify-center gap-2">
                    {data.language_breakdown.map((l) => (
                      <Badge key={l.name} variant="muted">
                        {LANGUAGE_LABELS[l.name] || l.name}: {l.count}
                      </Badge>
                    ))}
                  </div>
                </CardContent>
              </Card>
            </div>
          )}

          <Card>
            <CardHeader className="flex flex-row items-center justify-between">
              <div>
                <CardTitle>Recent Shipment Activity</CardTitle>
                <CardDescription>Latest PII-free audit events from AI, workers, and ops desk</CardDescription>
              </div>
              <Link href="/inbox" className="text-xs font-medium text-brand-glow hover:underline">
                View Inbox →
              </Link>
            </CardHeader>
            <CardContent>
              {data.recent_activity.length === 0 ? (
                <EmptyState
                  title="No activity recorded yet"
                  description="Events will appear here as NDRs are ingested, messages are exchanged, or outbox writes complete."
                />
              ) : (
                <div className="divide-y divide-border">
                  {data.recent_activity.map((item) => (
                    <div
                      key={item.id}
                      className="flex flex-col gap-1 py-3 sm:flex-row sm:items-center sm:justify-between"
                    >
                      <div className="flex items-center gap-3">
                        <div className="rounded-lg bg-navy-800 p-2 text-brand-glow">
                          <AlertOctagon className="h-3.5 w-3.5" />
                        </div>
                        <div>
                          <p className="text-sm font-medium text-slate-100">
                            {formatLabel(item.event_type)}
                            {item.awb && (
                              <span className="ml-2 font-mono text-xs text-slate-400">
                                {item.awb}
                              </span>
                            )}
                          </p>
                          <p className="text-xs text-slate-400">
                            Actor: {formatLabel(item.actor_type)}
                          </p>
                        </div>
                      </div>
                      <span className="text-xs text-slate-500">
                        {formatDateTime(item.created_at)}
                      </span>
                    </div>
                  ))}
                </div>
              )}
            </CardContent>
          </Card>
        </>
      )}
    </div>
  );
}
