"use client";

import {
  BarChart3,
  CheckCircle2,
  Clock,
  MessageSquareText,
  ShieldCheck,
  TrendingUp,
} from "lucide-react";

const metrics = [
  { label: "Total Evaluations", value: "120", icon: BarChart3 },
  { label: "Successful Rescues", value: "68.7%", icon: CheckCircle2 },
  { label: "Human Escalations", value: "12", icon: MessageSquareText },
  { label: "Avg. Response Time", value: "42 sec", icon: Clock },
];

const reports = [
  { id: "EVAL-001", awb: "DEMO10001", outcome: "Rescued", score: "95%", status: "Passed" },
  { id: "EVAL-002", awb: "DEMO10002", outcome: "Human Escalation", score: "88%", status: "Passed" },
  { id: "EVAL-003", awb: "DEMO10003", outcome: "Rescued", score: "92%", status: "Passed" },
  { id: "EVAL-004", awb: "DEMO10004", outcome: "Pending Response", score: "74%", status: "Review" },
  { id: "EVAL-005", awb: "DEMO10005", outcome: "Rescued", score: "90%", status: "Passed" },
];

export default function EvaluatorReportsPage() {
  return (
    <div className="space-y-6">
      <div>
        <p className="text-sm font-medium text-cyan-400">
          PUBLIC READ-ONLY ENVIRONMENT
        </p>
        <h1 className="mt-1 text-2xl font-bold text-white">
          Evaluation Reports
        </h1>
        <p className="mt-2 text-sm text-slate-400">
          Explore sample delivery rescue performance and evaluation outcomes.
        </p>
      </div>

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        {metrics.map((metric) => {
          const Icon = metric.icon;
          return (
            <div
              key={metric.label}
              className="rounded-xl border border-white/10 bg-slate-900 p-5"
            >
              <Icon className="mb-3 text-cyan-400" size={21} />
              <p className="text-2xl font-bold text-white">{metric.value}</p>
              <p className="mt-1 text-sm text-slate-400">{metric.label}</p>
            </div>
          );
        })}
      </div>

      <div className="rounded-xl border border-white/10 bg-slate-900 p-5">
        <div className="mb-5 flex items-center gap-2">
          <TrendingUp className="text-cyan-400" />
          <h2 className="font-semibold text-white">Sample Evaluation Results</h2>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full min-w-[650px] text-left text-sm">
            <thead className="border-b border-white/10 text-slate-400">
              <tr>
                <th className="px-3 py-3">Evaluation ID</th>
                <th className="px-3 py-3">Shipment</th>
                <th className="px-3 py-3">Outcome</th>
                <th className="px-3 py-3">Score</th>
                <th className="px-3 py-3">Status</th>
              </tr>
            </thead>
            <tbody>
              {reports.map((report) => (
                <tr key={report.id} className="border-b border-white/5">
                  <td className="px-3 py-4 font-medium text-white">{report.id}</td>
                  <td className="px-3 py-4 text-slate-300">{report.awb}</td>
                  <td className="px-3 py-4 text-slate-300">{report.outcome}</td>
                  <td className="px-3 py-4 text-white">{report.score}</td>
                  <td className="px-3 py-4">
                    <span className={`rounded-full px-3 py-1 text-xs ${
                      report.status === "Passed"
                        ? "bg-green-500/10 text-green-400"
                        : "bg-amber-500/10 text-amber-400"
                    }`}>
                      {report.status}
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      <div className="rounded-xl border border-cyan-500/20 bg-cyan-500/5 p-4">
        <div className="flex items-center gap-2 text-cyan-300">
          <ShieldCheck size={18} />
          <p className="text-sm font-semibold">Sample Report Data</p>
        </div>
        <p className="mt-2 text-sm text-slate-400">
          These are illustrative evaluation records for the public demo.
          Scores and metrics are not live production measurements.
        </p>
      </div>
    </div>
  );
}
