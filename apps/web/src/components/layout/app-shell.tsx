
"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  Activity,
  BarChart3,
  Bot,
  CircleDollarSign,
  LayoutDashboard,
  Menu,
  MessageSquareText,
  PackageSearch,
  ShieldCheck,
  X,
} from "lucide-react";
import { cn } from "@/lib/utils";
import {
  AuthProvider,
  OperatorSessionBadge,
} from "@/components/auth/auth-provider";
import {
  EvaluatorAuthProvider,
  EvaluatorSessionBadge,
} from "@/components/auth/evaluator-auth-provider";
import { delliqApi } from "@/lib/api";

const NAV_ITEMS = [
  { href: "/", label: "Overview", icon: LayoutDashboard },
  { href: "/shipments", label: "NDR Shipments", icon: PackageSearch },
  { href: "/inbox", label: "Unified Inbox", icon: MessageSquareText },
  { href: "/simulator", label: "Chat Simulator", icon: Bot },
  { href: "/evaluations", label: "Evaluation Reports", icon: BarChart3 },
  { href: "/cost", label: "Cost Monitor", icon: CircleDollarSign },
  { href: "/system", label: "System Status", icon: Activity },
];

const DEMO_NAV_ITEMS = [
  { href: "/public", label: "Overview", icon: LayoutDashboard },
  { href: "/public/shipments", label: "NDR Shipments", icon: PackageSearch },
  { href: "/public/inbox", label: "Unified Inbox", icon: MessageSquareText },
  { href: "/public/simulator", label: "Chat Simulator", icon: Bot },
  { href: "/public/evaluations", label: "Evaluation Reports", icon: BarChart3 },
  { href: "/public/cost", label: "Cost Monitor", icon: CircleDollarSign },
  { href: "/public/system", label: "System Status", icon: Activity },
];

function EvaluatorDemoShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const [mobileOpen, setMobileOpen] = useState(false);

  const sidebar = (
    <div className="flex h-full flex-col">
      <div className="flex items-center gap-3 border-b border-border px-5 py-5">
        <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-gradient-to-br from-brand-blue to-brand-emerald shadow-glowBlue">
          <ShieldCheck className="h-5 w-5 text-white" />
        </div>
        <div>
          <div className="flex items-center gap-1.5">
            <span className="text-base font-bold text-white">DELLIQ</span>
            <span className="rounded bg-brand-emerald/20 px-1.5 py-0.5 text-[10px] font-semibold uppercase text-emerald-300">
              Demo
            </span>
          </div>
          <p className="text-[11px] text-slate-400">
            Intelligent Delivery Rescue
          </p>
        </div>
      </div>

      <nav className="flex-1 space-y-1 overflow-y-auto px-3 py-4">
        <p className="px-3 pb-2 text-[10px] font-semibold uppercase tracking-widest text-slate-500">
          Public Command Center
        </p>

        {DEMO_NAV_ITEMS.map((item) => {
          const active =
            item.href === "/public"
              ? pathname === item.href
              : pathname.startsWith(item.href);

          const Icon = item.icon;

          return (
            <Link
              key={item.href}
              href={item.href}
              onClick={() => setMobileOpen(false)}
              className={cn(
                "group flex items-center gap-3 rounded-lg px-3 py-2.5 text-sm font-medium transition-all",
                active
                  ? "bg-gradient-to-r from-brand-electric/25 to-brand-blue/5 text-white ring-1 ring-brand-blue/35"
                  : "text-slate-400 hover:bg-navy-800 hover:text-slate-100"
              )}
            >
              <Icon
                className={cn(
                  "h-4 w-4 shrink-0",
                  active ? "text-brand-glow" : "text-slate-500"
                )}
              />
              <span className="truncate">{item.label}</span>
            </Link>
          );
        })}
      </nav>

      <div className="border-t border-border p-4 space-y-3">
        <EvaluatorSessionBadge />
        <div className="rounded-lg border border-emerald-500/20 bg-navy-900/90 p-3">
          <p className="text-xs font-semibold text-emerald-300">
            Public Read-Only Mode
          </p>
          <p className="mt-2 text-[11px] leading-relaxed text-slate-400">
            Synthetic data · Read-only demonstration
          </p>
        </div>
      </div>
    </div>
  );

  return (
    <div className="flex min-h-screen bg-navy-950 text-slate-100 delliq-grid-bg">
      <aside className="fixed inset-y-0 left-0 z-30 hidden w-64 border-r border-border bg-navy-900/95 backdrop-blur md:block">
        {sidebar}
      </aside>

      {mobileOpen && (
        <div className="fixed inset-0 z-50 flex md:hidden">
          <div
            className="fixed inset-0 bg-black/70"
            onClick={() => setMobileOpen(false)}
          />
          <aside className="relative z-10 h-full w-64 border-r border-border bg-navy-900">
            <button
              type="button"
              onClick={() => setMobileOpen(false)}
              className="absolute right-3 top-4 rounded-lg p-1.5 text-slate-400"
              aria-label="Close navigation"
            >
              <X className="h-5 w-5" />
            </button>
            {sidebar}
          </aside>
        </div>
      )}

      <div className="flex min-h-screen flex-1 flex-col md:pl-64">
        <header className="sticky top-0 z-20 flex h-14 items-center justify-between border-b border-border bg-navy-950/85 px-4 md:hidden">
          <button
            type="button"
            onClick={() => setMobileOpen(true)}
            className="rounded-lg border border-border bg-navy-900 p-2"
            aria-label="Open navigation"
          >
            <Menu className="h-4 w-4" />
          </button>
          <span className="text-sm font-bold text-white">DELLIQ</span>
          <span className="text-xs text-emerald-300">Evaluator</span>
        </header>

        <main className="mx-auto w-full max-w-[1440px] flex-1 px-4 py-6 sm:px-6 lg:px-8">
          {children}
        </main>
      </div>
    </div>
  );
}

export function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const [mobileOpen, setMobileOpen] = useState(false);

  const [backendStatus, setBackendStatus] = useState<
    "checking" | "ok" | "degraded" | "offline"
  >("checking");

  const [provider, setProvider] = useState<string>("mock");

  useEffect(() => {
    let active = true;

    const probe = async () => {
      try {
        const res = await delliqApi.getHealth();

        if (!active) return;

        setBackendStatus(res.status === "ok" ? "ok" : "degraded");
        setProvider(res.llm_provider || "mock");
      } catch {
        if (!active) return;
        setBackendStatus("offline");
      }
    };

    void probe();

    const timer = setInterval(probe, 30000);

    return () => {
      active = false;
      clearInterval(timer);
    };
  }, []);

  const statusMeta = {
    checking: { dot: "bg-slate-400", text: "Checking API" },
    ok: { dot: "bg-brand-emerald animate-pulse", text: "Backend Online" },
    degraded: { dot: "bg-amber-400", text: "DB Degraded" },
    offline: { dot: "bg-rose-500", text: "API Offline" },
  }[backendStatus];

  const SidebarContent = (
    <div className="flex h-full flex-col">
      <div className="flex items-center gap-3 border-b border-border px-5 py-5">
        <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-gradient-to-br from-brand-blue to-brand-emerald shadow-glowBlue">
          <ShieldCheck className="h-5 w-5 text-white" />
        </div>

        <div className="min-w-0">
          <div className="flex items-center gap-1.5">
            <span className="text-base font-bold tracking-tight text-white">
              DELLIQ
            </span>
            <span className="rounded bg-brand-blue/20 px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wider text-blue-300">
              Ops
            </span>
          </div>
          <p className="truncate text-[11px] text-slate-400">
            Intelligent Delivery Rescue
          </p>
        </div>
      </div>

      <nav className="flex-1 space-y-1 overflow-y-auto px-3 py-4">
        <p className="px-3 pb-2 text-[10px] font-semibold uppercase tracking-widest text-slate-500">
          Command Center
        </p>

        {NAV_ITEMS.map((item) => {
          const isActive =
            item.href === "/"
              ? pathname === "/"
              : pathname.startsWith(item.href);

          const Icon = item.icon;

          return (
            <Link
              key={item.href}
              href={item.href}
              onClick={() => setMobileOpen(false)}
              className={cn(
                "group flex items-center gap-3 rounded-lg px-3 py-2.5 text-sm font-medium transition-all",
                isActive
                  ? "bg-gradient-to-r from-brand-electric/25 to-brand-blue/5 text-white ring-1 ring-brand-blue/35"
                  : "text-slate-400 hover:bg-navy-800 hover:text-slate-100"
              )}
            >
              <Icon
                className={cn(
                  "h-4 w-4 shrink-0 transition-colors",
                  isActive
                    ? "text-brand-glow"
                    : "text-slate-500 group-hover:text-slate-300"
                )}
              />
              <span className="truncate">{item.label}</span>
            </Link>
          );
        })}
      </nav>

      <div className="border-t border-border p-4">
        <OperatorSessionBadge />

        <div className="rounded-lg border border-border bg-navy-900/90 p-3">
          <div className="flex items-center justify-between gap-2">
            <span className="flex items-center gap-2 text-xs font-medium text-slate-200">
              <span className={cn("h-2 w-2 rounded-full", statusMeta.dot)} />
              {statusMeta.text}
            </span>

            <span className="rounded bg-navy-800 px-1.5 py-0.5 text-[10px] font-medium uppercase text-emerald-300">
              {provider}
            </span>
          </div>

          <p className="mt-2 text-[11px] leading-relaxed text-slate-400">
            &ldquo;Every failed delivery deserves a second chance.&rdquo;
          </p>
        </div>
      </div>
    </div>
  );

  if (pathname === "/" || pathname.startsWith("/public")) {
    return (
      <EvaluatorAuthProvider>
        <EvaluatorDemoShell>{children}</EvaluatorDemoShell>
      </EvaluatorAuthProvider>
    );
  }

  return (
    <AuthProvider>
      <div className="flex min-h-screen bg-navy-950 text-slate-100 delliq-grid-bg">
        {/* Desktop Sidebar */}
        <aside className="fixed inset-y-0 left-0 z-30 hidden w-64 border-r border-border bg-navy-900/95 backdrop-blur md:block">
          {SidebarContent}
        </aside>

        {/* Mobile Drawer */}
        {mobileOpen && (
          <div className="fixed inset-0 z-50 flex md:hidden">
            <div
              className="fixed inset-0 bg-black/70 backdrop-blur-sm"
              onClick={() => setMobileOpen(false)}
            />
            <aside className="relative z-10 h-full w-64 border-r border-border bg-navy-900">
              <button
                type="button"
                onClick={() => setMobileOpen(false)}
                className="absolute right-3 top-4 rounded-lg p-1.5 text-slate-400 hover:bg-navy-800 hover:text-white"
                aria-label="Close navigation"
              >
                <X className="h-5 w-5" />
              </button>
              {SidebarContent}
            </aside>
          </div>
        )}

        {/* Main Content */}
        <div className="flex min-h-screen flex-1 flex-col md:pl-64">
          <header className="sticky top-0 z-20 flex h-14 items-center justify-between border-b border-border bg-navy-950/85 px-4 backdrop-blur md:hidden">
            <button
              type="button"
              onClick={() => setMobileOpen(true)}
              className="rounded-lg border border-border bg-navy-900 p-2 text-slate-200"
              aria-label="Open navigation"
            >
              <Menu className="h-4 w-4" />
            </button>

            <span className="text-sm font-bold tracking-tight text-white">
              DELLIQ Ops
            </span>

            <span className={cn("h-2.5 w-2.5 rounded-full", statusMeta.dot)} />
          </header>

          <main className="mx-auto w-full max-w-[1440px] flex-1 px-4 py-6 sm:px-6 lg:px-8">
            {children}
          </main>
        </div>
      </div>
    </AuthProvider>
  );
}
