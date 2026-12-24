"use client";

import { useState } from "react";
import {
  Search,
  MessageSquareText,
  Clock,
  CheckCircle2,
  AlertTriangle,
} from "lucide-react";

const conversations = [
  {
    awb: "DEMO10001",
    customer: "Ananya Sharma",
    brand: "Plum",
    city: "Coimbatore",
    status: "Needs Human",
    message: "My order has not arrived. Can you help?",
    language: "English",
  },
  {
    awb: "DEMO10002",
    customer: "Rahul Verma",
    brand: "boAt",
    city: "Chennai",
    status: "AI Active",
    message: "I was not available when the delivery agent came.",
    language: "English",
  },
  {
    awb: "DEMO10003",
    customer: "Priya Nair",
    brand: "Wakefit",
    city: "Bengaluru",
    status: "Resolved",
    message: "Please arrange delivery for tomorrow.",
    language: "English",
  },
  {
    awb: "DEMO10004",
    customer: "Arjun Kumar",
    brand: "Lenskart",
    city: "Hyderabad",
    status: "AI Active",
    message: "I can receive the package in the evening.",
    language: "English",
  },
  {
    awb: "DEMO10005",
    customer: "Meera Iyer",
    brand: "Mamaearth",
    city: "Madurai",
    status: "Needs Human",
    message: "I need assistance with my delivery.",
    language: "English",
  },
];

export default function EvaluatorInboxPage() {
  const [search, setSearch] = useState("");

  const filtered = conversations.filter((item) =>
    `${item.awb} ${item.customer} ${item.brand} ${item.city}`
      .toLowerCase()
      .includes(search.toLowerCase())
  );

  const statusStyle = (status: string) => {
    if (status === "Resolved") return "bg-green-500/10 text-green-400";
    if (status === "Needs Human") return "bg-amber-500/10 text-amber-400";
    return "bg-blue-500/10 text-blue-400";
  };

  return (
    <div className="space-y-6">
      <div>
        <p className="text-sm text-cyan-400 font-medium">
          PUBLIC READ-ONLY ENVIRONMENT
        </p>
        <h1 className="text-2xl font-bold text-white mt-1">
          Unified Inbox
        </h1>
        <p className="text-sm text-slate-400 mt-2">
          Explore synthetic customer conversations and delivery rescue
          statuses.
        </p>
      </div>

      <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
        <div className="rounded-xl border border-white/10 bg-slate-900 p-5">
          <MessageSquareText className="text-cyan-400 mb-3" />
          <p className="text-2xl font-bold text-white">05</p>
          <p className="text-sm text-slate-400">Sample Conversations</p>
        </div>

        <div className="rounded-xl border border-white/10 bg-slate-900 p-5">
          <AlertTriangle className="text-amber-400 mb-3" />
          <p className="text-2xl font-bold text-white">02</p>
          <p className="text-sm text-slate-400">Needs Human</p>
        </div>

        <div className="rounded-xl border border-white/10 bg-slate-900 p-5">
          <CheckCircle2 className="text-green-400 mb-3" />
          <p className="text-2xl font-bold text-white">01</p>
          <p className="text-sm text-slate-400">Resolved</p>
        </div>
      </div>

      <div className="rounded-xl border border-white/10 bg-slate-900 p-5">
        <div className="flex items-center gap-3 mb-5">
          <Search className="text-slate-400" />
          <input
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search AWB, customer, brand, or city..."
            className="w-full bg-transparent text-white outline-none placeholder:text-slate-500"
          />
        </div>

        <div className="space-y-3">
          {filtered.map((item) => (
            <div
              key={item.awb}
              className="rounded-lg border border-white/10 p-4 hover:border-cyan-500/40 transition"
            >
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <p className="font-semibold text-white">{item.awb}</p>
                  <p className="text-sm text-slate-400 mt-1">
                    {item.customer} Â· {item.brand} Â· {item.city}
                  </p>
                </div>
                <span
                  className={`rounded-full px-3 py-1 text-xs font-medium ${statusStyle(
                    item.status
                  )}`}
                >
                  {item.status}
                </span>
              </div>

              <p className="text-sm text-slate-300 mt-4">
                {item.message}
              </p>

              <div className="flex items-center gap-2 text-xs text-slate-500 mt-3">
                <Clock size={14} />
                Synthetic conversation Â· {item.language}
              </div>
            </div>
          ))}

          {filtered.length === 0 && (
            <p className="text-center text-slate-400 py-8">
              No matching conversations found.
            </p>
          )}
        </div>
      </div>

      <div className="rounded-xl border border-cyan-500/20 bg-cyan-500/5 p-4">
        <p className="text-sm font-semibold text-cyan-300">
          Public Safety Notice
        </p>
        <p className="text-sm text-slate-400 mt-1">
          All conversations shown here are synthetic demo records.
          This public page does not access live customer inboxes or
          perform real delivery actions.
        </p>
      </div>
    </div>
  );
}
