"use client";

import {
  Activity,
  Server,
  Database,
  Bot,
  ShieldCheck,
  CheckCircle2,
  Cpu,
  Network,
} from "lucide-react";

const services = [
  {
    name: "DELLIQ Web Interface",
    detail: "Evaluator dashboard and navigation",
    status: "Available",
    icon: Network,
  },
  {
    name: "API Service",
    detail: "Backend service component",
    status: "Demo status",
    icon: Server,
  },
  {
    name: "Database Layer",
    detail: "Shipment and conversation data layer",
    status: "Demo status",
    icon: Database,
  },
  {
    name: "Rescue Assistant",
    detail: "Customer conversation workflow",
    status: "Simulated",
    icon: Bot,
  },
];

export default function EvaluatorSystemPage() {
  return (
    <div className="space-y-6">
      <div>
        <p className="text-sm font-medium text-cyan-400">
          PUBLIC READ-ONLY ENVIRONMENT
        </p>
        <h1 className="mt-1 text-2xl font-bold text-white">
          System Status
        </h1>
        <p className="mt-2 text-sm text-slate-400">
          Explore DELLIQ's high-level architecture and service components.
        </p>
      </div>

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
        <div className="rounded-xl border border-white/10 bg-slate-900 p-5">
          <Activity className="mb-3 text-cyan-400" />
          <p className="text-xl font-bold text-white">DEMO</p>
          <p className="mt-1 text-sm text-slate-400">Environment</p>
        </div>

        <div className="rounded-xl border border-white/10 bg-slate-900 p-5">
          <Cpu className="mb-3 text-blue-400" />
          <p className="text-xl font-bold text-white">Modular</p>
          <p className="mt-1 text-sm text-slate-400">Architecture</p>
        </div>

        <div className="rounded-xl border border-white/10 bg-slate-900 p-5">
          <ShieldCheck className="mb-3 text-green-400" />
          <p className="text-xl font-bold text-white">Isolated</p>
          <p className="mt-1 text-sm text-slate-400">Public Demo Mode</p>
        </div>
      </div>

      <div className="rounded-xl border border-white/10 bg-slate-900 p-5">
        <h2 className="mb-5 font-semibold text-white">
          Platform Components
        </h2>

        <div className="space-y-3">
          {services.map((service) => {
            const Icon = service.icon;

            return (
              <div
                key={service.name}
                className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-white/10 p-4"
              >
                <div className="flex items-center gap-3">
                  <div className="rounded-lg bg-slate-800 p-2">
                    <Icon className="text-cyan-400" size={20} />
                  </div>
                  <div>
                    <p className="font-medium text-white">
                      {service.name}
                    </p>
                    <p className="text-xs text-slate-400 mt-1">
                      {service.detail}
                    </p>
                  </div>
                </div>

                <span className="rounded-full bg-slate-700 px-3 py-1 text-xs text-slate-300">
                  {service.status}
                </span>
              </div>
            );
          })}
        </div>
      </div>

      <div className="rounded-xl border border-white/10 bg-slate-900 p-5">
        <h2 className="mb-4 font-semibold text-white">
          DELLIQ Architecture
        </h2>

        <div className="space-y-2 text-center">
          {[
            "Customer / Evaluator Interface",
            "Conversation and Rescue Workflow",
            "Decision and Escalation Layer",
            "Shipment and TMS Integration Layer",
          ].map((item, index) => (
            <div key={item}>
              <div className="rounded-lg border border-cyan-500/20 bg-cyan-500/5 p-3 text-sm text-slate-200">
                {item}
              </div>
              {index !== 3 && (
                <div className="py-1 text-cyan-400">â†“</div>
              )}
            </div>
          ))}
        </div>
      </div>

      <div className="rounded-xl border border-cyan-500/20 bg-cyan-500/5 p-4">
        <div className="flex items-center gap-2 text-cyan-300">
          <CheckCircle2 size={18} />
          <p className="text-sm font-semibold">
            PUBLIC READ-ONLY ENVIRONMENT
          </p>
        </div>
        <p className="mt-2 text-sm text-slate-400">
          This page displays an architectural overview, not live
          infrastructure monitoring. Service labels are illustrative.
          No credentials, customer records, or internal service secrets
          are displayed.
        </p>
      </div>
    </div>
  );
}
