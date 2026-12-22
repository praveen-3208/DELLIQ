"use client";

import React, { useCallback, useEffect, useState } from "react";
import { CircleDollarSign, Cpu, RefreshCw, ShieldCheck, TrendingDown } from "lucide-react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { delliqApi } from "@/lib/api";
import type { CostResponse } from "@/lib/types";
import { formatINR, formatLabel } from "@/lib/utils";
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

export default function CostPage() {
  const [data, setData] = useState<CostResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setData(await delliqApi.getCostMonitor());
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load cost metrics.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const pctUsed =
    data && data.cost_target_inr > 0
      ? Math.min(100, (data.cost_per_rescued_inr / data.cost_target_inr) * 100)
      : 0;

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <div className="mb-1 flex items-center gap-2">
            <Badge variant="success">Unit Economics</Badge>
            {data && (
              <Badge variant={data.is_mock_provider ? "warning" : "default"}>
                {data.is_mock_provider ? "Mock Provider (₹0 API Cost)" : `Live: ${data.llm_provider}`}
              </Badge>
            )}
          </div>
          <h1 className="text-2xl font-bold tracking-tight text-white">Cost Monitor</h1>
          <p className="mt-1 text-sm text-slate-400">
            Finance guardrail tracking estimated AI &amp; messaging cost against the ₹10.00 per rescued shipment target.
          </p>
        </div>
        <Button variant="secondary" size="sm" onClick={() => void load()}>
          <RefreshCw className="h-3.5 w-3.5" />
          Refresh
        </Button>
      </div>

      {loading && <LoadingState label="Loading cost ledger..." />}
      {!loading && error && <ErrorState message={error} onRetry={() => void load()} />}

      {!loading && !error && data && (
        <>
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <Card>
              <CardContent className="p-5">
                <p className="text-xs uppercase tracking-wider text-slate-400">
                  Total Estimated AI Cost
                </p>
                <p className="mt-1.5 text-2xl font-bold text-white">
                  {formatINR(data.total_estimated_cost_inr)}
                </p>
                <p className="mt-1 text-xs text-slate-400">
                  Across {data.rescued_shipments} rescued shipment(s)
                </p>
              </CardContent>
            </Card>
            <Card>
              <CardContent className="p-5">
                <p className="text-xs uppercase tracking-wider text-slate-400">
                  Cost per Rescued
                </p>
                <p
                  className={`mt-1.5 text-2xl font-bold ${
                    data.cost_per_rescued_inr <= data.cost_target_inr
                      ? "text-emerald-300"
                      : "text-rose-300"
                  }`}
                >
                  {formatINR(data.cost_per_rescued_inr)}
                </p>
                <p className="mt-1 text-xs text-slate-400">Actual cost_ledger ratio</p>
              </CardContent>
            </Card>
            <Card>
              <CardContent className="p-5">
                <p className="text-xs uppercase tracking-wider text-slate-400">Finance Target</p>
                <p className="mt-1.5 text-2xl font-bold text-brand-glow">
                  {formatINR(data.cost_target_inr)}
                </p>
                <p className="mt-1 text-xs text-slate-400">Maximum per rescued shipment</p>
              </CardContent>
            </Card>
            <Card>
              <CardContent className="p-5">
                <p className="text-xs uppercase tracking-wider text-slate-400">
                  Remaining Budget / Rescue
                </p>
                <p className="mt-1.5 text-2xl font-bold text-emerald-300">
                  {formatINR(data.remaining_budget_per_rescue_inr)}
                </p>
                <p className="mt-1 text-xs text-slate-400">Headroom under target</p>
              </CardContent>
            </Card>
          </div>

          <Card>
            <CardHeader>
              <CardTitle className="flex items-center gap-2">
                <TrendingDown className="h-4 w-4 text-brand-emerald" />
                Budget Utilization vs {formatINR(data.cost_target_inr)} Target
              </CardTitle>
              <CardDescription>
                Active Provider: <span className="font-mono text-slate-200">{data.llm_provider}</span> · Model:{" "}
                <span className="font-mono text-slate-200">{data.llm_model}</span>
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-3">
              <div className="h-4 w-full overflow-hidden rounded-full bg-navy-900 ring-1 ring-border">
                <div
                  className={`h-full transition-all ${
                    pctUsed <= 80 ? "bg-brand-emerald" : pctUsed <= 100 ? "bg-amber-400" : "bg-rose-500"
                  }`}
                  style={{ width: `${Math.max(pctUsed, 2)}%` }}
                />
              </div>
              <div className="flex items-center justify-between text-xs text-slate-400">
                <span>₹0.00</span>
                <span className="font-medium text-emerald-300">
                  {pctUsed.toFixed(1)}% of target used
                </span>
                <span>{formatINR(data.cost_target_inr)}</span>
              </div>
              {data.is_mock_provider && (
                <div className="flex items-start gap-3 rounded-lg border border-amber-500/25 bg-amber-500/10 p-3 text-xs text-amber-200">
                  <Cpu className="mt-0.5 h-4 w-4 shrink-0" />
                  <p>
                    <strong>Mock LLM Provider Active:</strong> Costs are genuinely ₹0.00 during local testing. When switching{" "}
                    <code className="rounded bg-navy-900 px-1 py-0.5">LLM_PROVIDER</code> to a real provider later, configure{" "}
                    <code className="rounded bg-navy-900 px-1 py-0.5">LLM_INPUT_COST_PER_1K_INR</code> and{" "}
                    <code className="rounded bg-navy-900 px-1 py-0.5">LLM_OUTPUT_COST_PER_1K_INR</code> in{" "}
                    <code className="rounded bg-navy-900 px-1 py-0.5">.env</code> to monitor live spend.
                  </p>
                </div>
              )}
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle className="flex items-center gap-2">
                <CircleDollarSign className="h-4 w-4 text-brand-glow" />
                Cost Ledger Breakdown by Category
              </CardTitle>
              <CardDescription>Aggregated directly from PostgreSQL cost_ledger</CardDescription>
            </CardHeader>
            <CardContent>
              {data.by_category.length === 0 ? (
                <EmptyState
                  title="No ledger entries yet"
                  description="Cost entries are recorded automatically when conversations invoke the LLM provider or outbound messaging channel."
                />
              ) : (
                <div className="h-64">
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart
                      data={data.by_category.map((c) => ({
                        ...c,
                        label: formatLabel(c.category),
                      }))}
                    >
                      <CartesianGrid stroke="#1D2C4D" strokeDasharray="3 3" />
                      <XAxis dataKey="label" stroke="#94A3B8" fontSize={12} />
                      <YAxis stroke="#94A3B8" fontSize={12} />
                      <Tooltip
                        contentStyle={{
                          background: "#0C1426",
                          border: "1px solid #1D2C4D",
                          borderRadius: 8,
                        }}
                      />
                      <Bar dataKey="total_cost_inr" name="Cost (INR)" fill="#10B981" radius={[6, 6, 0, 0]} />
                    </BarChart>
                  </ResponsiveContainer>
                </div>
              )}
            </CardContent>
          </Card>

          <div className="flex items-center gap-2 text-xs text-slate-400">
            <ShieldCheck className="h-4 w-4 text-brand-emerald" />
            RTO prevention saves INR 150–200 in two-way freight per rescued COD shipment (client brief).
          </div>
        </>
      )}
    </div>
  );
}
