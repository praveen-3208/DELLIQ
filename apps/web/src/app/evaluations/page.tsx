"use client";

import React, { useCallback, useEffect, useState } from "react";
import { Award, CheckCircle2, Globe2, RefreshCw, ShieldCheck } from "lucide-react";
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
import type { EvalReportResponse } from "@/lib/types";
import { formatINR, formatLabel, LANGUAGE_LABELS } from "@/lib/utils";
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

export default function EvaluationsPage() {
  const [data, setData] = useState<EvalReportResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setData(await delliqApi.getLatestEvalReport());
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load evaluation report.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const report = data?.report;

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <div className="mb-1 flex items-center gap-2">
            <Badge variant="default">Evaluation Harness</Badge>
            <Badge variant="warning">Benchmark / Offline Eval Data</Badge>
          </div>
          <h1 className="text-2xl font-bold tracking-tight text-white">Evaluation Reports</h1>
          <p className="mt-1 text-sm text-slate-400">
            Loaded live from <code className="text-blue-300">evals/reports/latest.json</code> via{" "}
            <code className="text-blue-300">GET /api/ops/evaluations/latest</code>. Never hardcoded.
          </p>
        </div>
        <Button variant="secondary" size="sm" onClick={() => void load()}>
          <RefreshCw className="h-3.5 w-3.5" />
          Reload Report
        </Button>
      </div>

      {loading && <LoadingState label="Reading latest evaluation report from backend..." />}
      {!loading && error && <ErrorState message={error} onRetry={() => void load()} />}
      {!loading && !error && (!data?.available || !report) && (
        <EmptyState
          title="No evaluation report found"
          description="Run `apps/api/.venv/Scripts/python.exe evals/run_eval.py` to generate evals/reports/latest.json and refresh this page."
        />
      )}

      {!loading && !error && report && (
        <>
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-5">
            <Card>
              <CardContent className="p-5">
                <p className="text-xs uppercase tracking-wider text-slate-400">Passed / Total</p>
                <p className="mt-1.5 text-2xl font-bold text-white">
                  {report.passed_cases} / {report.total_cases}
                </p>
                <p className="mt-1 text-xs text-slate-400">{report.dataset}</p>
              </CardContent>
            </Card>
            <Card>
              <CardContent className="p-5">
                <p className="text-xs uppercase tracking-wider text-slate-400">Success Rate</p>
                <p className="mt-1.5 text-2xl font-bold text-emerald-300">
                  {report.success_rate_pct.toFixed(1)}%
                </p>
                <p className="mt-1 flex items-center gap-1 text-xs text-emerald-400">
                  <Award className="h-3.5 w-3.5" /> End-to-end eval
                </p>
              </CardContent>
            </Card>
            <Card>
              <CardContent className="p-5">
                <p className="text-xs uppercase tracking-wider text-slate-400">Policy Compliance</p>
                <p className="mt-1.5 text-2xl font-bold text-emerald-300">
                  {report.policy_compliance_pct.toFixed(1)}%
                </p>
                <p className="mt-1 flex items-center gap-1 text-xs text-slate-400">
                  <ShieldCheck className="h-3.5 w-3.5 text-brand-emerald" /> All guardrails
                </p>
              </CardContent>
            </Card>
            <Card>
              <CardContent className="p-5">
                <p className="text-xs uppercase tracking-wider text-slate-400">Language Match</p>
                <p className="mt-1.5 text-2xl font-bold text-brand-glow">
                  {report.language_match_pct.toFixed(1)}%
                </p>
                <p className="mt-1 flex items-center gap-1 text-xs text-slate-400">
                  <Globe2 className="h-3.5 w-3.5" /> EN / HI / Hinglish / TA
                </p>
              </CardContent>
            </Card>
            <Card>
              <CardContent className="p-5">
                <p className="text-xs uppercase tracking-wider text-slate-400">TMS Action Accuracy</p>
                <p className="mt-1.5 text-2xl font-bold text-emerald-300">
                  {report.tms_action_accuracy_pct.toFixed(1)}%
                </p>
                <p className="mt-1 text-xs text-slate-400">
                  Est. {formatINR(report.estimated_cost_per_rescued_inr)} / rescued ({report.llm_provider})
                </p>
              </CardContent>
            </Card>
          </div>

          <div className="grid gap-6 lg:grid-cols-2">
            <Card>
              <CardHeader>
                <CardTitle>Results by Workflow / Action</CardTitle>
                <CardDescription>Pass count per expected gold action</CardDescription>
              </CardHeader>
              <CardContent className="h-72">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart
                    data={Object.entries(report.by_action).map(([name, val]) => ({
                      name: formatLabel(name),
                      passed: val.passed,
                      total: val.total,
                      pct: val.pct,
                    }))}
                  >
                    <CartesianGrid stroke="#1D2C4D" strokeDasharray="3 3" />
                    <XAxis dataKey="name" stroke="#94A3B8" fontSize={10} angle={-25} textAnchor="end" height={60} />
                    <YAxis stroke="#94A3B8" fontSize={12} />
                    <Tooltip
                      contentStyle={{
                        background: "#0C1426",
                        border: "1px solid #1D2C4D",
                        borderRadius: 8,
                      }}
                    />
                    <Bar dataKey="passed" name="Passed" fill="#10B981" radius={[6, 6, 0, 0]} />
                  </BarChart>
                </ResponsiveContainer>
              </CardContent>
            </Card>

            <Card>
              <CardHeader>
                <CardTitle>Results by Language</CardTitle>
                <CardDescription>Multilingual accuracy across 4 scripts/styles</CardDescription>
              </CardHeader>
              <CardContent className="h-72">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart
                    data={Object.entries(report.by_language).map(([name, val]) => ({
                      name: LANGUAGE_LABELS[name] || name,
                      passed: val.passed,
                      total: val.total,
                      pct: val.pct,
                    }))}
                  >
                    <CartesianGrid stroke="#1D2C4D" strokeDasharray="3 3" />
                    <XAxis dataKey="name" stroke="#94A3B8" fontSize={12} />
                    <YAxis stroke="#94A3B8" fontSize={12} />
                    <Tooltip
                      contentStyle={{
                        background: "#0C1426",
                        border: "1px solid #1D2C4D",
                        borderRadius: 8,
                      }}
                    />
                    <Bar dataKey="passed" name="Passed" fill="#3B82F6" radius={[6, 6, 0, 0]} />
                  </BarChart>
                </ResponsiveContainer>
              </CardContent>
            </Card>
          </div>

          <Card>
            <CardHeader>
              <CardTitle>Failure Categories</CardTitle>
              <CardDescription>
                Active LLM: <span className="font-mono text-slate-200">{report.llm_provider}</span> (
                <span className="font-mono text-slate-200">{report.llm_model}</span>) · Rescued:{" "}
                {report.rescued_shipments}
              </CardDescription>
            </CardHeader>
            <CardContent>
              {Object.keys(report.failure_categories).length === 0 ? (
                <div className="flex items-center gap-2 rounded-lg border border-brand-emerald/30 bg-brand-emerald/10 p-4 text-sm text-emerald-200">
                  <CheckCircle2 className="h-4 w-4 text-brand-emerald" />
                  Zero failure categories recorded in the latest evaluation run.
                </div>
              ) : (
                <div className="divide-y divide-border">
                  {Object.entries(report.failure_categories).map(([cat, count]) => (
                    <div key={cat} className="flex items-center justify-between py-2.5 text-sm">
                      <span className="font-mono text-slate-200">{cat}</span>
                      <Badge variant="danger">{count}</Badge>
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
