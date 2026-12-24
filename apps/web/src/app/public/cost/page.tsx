"use client";

import {
  CircleDollarSign,
  TrendingDown,
  Activity,
  ShieldCheck,
} from "lucide-react";

const costData = [
  { name: "AI Conversation Processing", cost: "â‚¹1,250", share: "35%" },
  { name: "Messaging Operations", cost: "â‚¹980", share: "27%" },
  { name: "Delivery Rescue Operations", cost: "â‚¹850", share: "24%" },
  { name: "Platform Infrastructure", cost: "â‚¹500", share: "14%" },
];

export default function EvaluatorCostPage() {
  return (
    <div className="space-y-6">
      <div>
        <p className="text-sm font-medium text-cyan-400">
          PUBLIC READ-ONLY ENVIRONMENT
        </p>
        <h1 className="mt-1 text-2xl font-bold text-white">
          Cost Monitor
        </h1>
        <p className="mt-2 text-sm text-slate-400">
          Explore an illustrative breakdown of delivery rescue operating costs.
        </p>
      </div>

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
        <div className="rounded-xl border border-white/10 bg-slate-900 p-5">
          <CircleDollarSign className="mb-3 text-cyan-400" />
          <p className="text-2xl font-bold text-white">â‚¹3,580</p>
          <p className="mt-1 text-sm text-slate-400">Illustrative Total Cost</p>
        </div>

        <div className="rounded-xl border border-white/10 bg-slate-900 p-5">
          <TrendingDown className="mb-3 text-green-400" />
          <p className="text-2xl font-bold text-white">22%</p>
          <p className="mt-1 text-sm text-slate-400">Illustrative Cost Reduction</p>
        </div>

        <div className="rounded-xl border border-white/10 bg-slate-900 p-5">
          <Activity className="mb-3 text-blue-400" />
          <p className="text-2xl font-bold text-white">120</p>
          <p className="mt-1 text-sm text-slate-400">Sample Shipments</p>
        </div>
      </div>

      <div className="rounded-xl border border-white/10 bg-slate-900 p-5">
        <h2 className="mb-5 font-semibold text-white">
          Illustrative Cost Breakdown
        </h2>

        <div className="space-y-6">
          {costData.map((item) => (
            <div key={item.name}>
              <div className="mb-2 flex flex-wrap justify-between gap-2 text-sm">
                <span className="text-slate-300">{item.name}</span>
                <span className="font-semibold text-white">
                  {item.cost} Â· {item.share}
                </span>
              </div>
              <div className="h-2 overflow-hidden rounded-full bg-slate-800">
                <div
                  className="h-full rounded-full bg-cyan-500"
                  style={{ width: item.share }}
                />
              </div>
            </div>
          ))}
        </div>
      </div>

      <div className="rounded-xl border border-cyan-500/20 bg-cyan-500/5 p-4">
        <div className="flex items-center gap-2 text-cyan-300">
          <ShieldCheck size={18} />
          <p className="text-sm font-semibold">Demo Data Notice</p>
        </div>
        <p className="mt-2 text-sm text-slate-400">
          All costs and savings shown are illustrative examples, not
          actual billing records or verified production savings.
        </p>
      </div>
    </div>
  );
}
