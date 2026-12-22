"use client";

import React, { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { ArrowRight, RefreshCw, Search, Shield } from "lucide-react";
import { delliqApi } from "@/lib/api";
import type { ShipmentItem } from "@/lib/types";
import { formatDateTime, formatLabel, LANGUAGE_LABELS } from "@/lib/utils";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { EmptyState, ErrorState, LoadingState } from "@/components/ui/states";

const REASONS = [
  "",
  "CUSTOMER_NOT_REACHABLE",
  "ADDRESS_ISSUE",
  "FUTURE_DELIVERY_REQUESTED",
  "COD_NOT_READY",
  "CUSTOMER_REFUSED",
];

function statusVariant(item: ShipmentItem) {
  if (item.is_opted_out) return "danger" as const;
  if (item.control_mode === "human" || item.conversation_state?.startsWith("escalated_"))
    return "warning" as const;
  if (["reattempt", "address_update", "prepaid"].includes(item.outcome_action || ""))
    return "success" as const;
  return "default" as const;
}

export default function ShipmentsPage() {
  const [items, setItems] = useState<ShipmentItem[]>([]);
  const [total, setTotal] = useState(0);
  const [q, setQ] = useState("");
  const [reason, setReason] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await delliqApi.getShipments({
        q: q || undefined,
        reason_code: reason || undefined,
        limit: 100,
      });
      setItems(res.items);
      setTotal(res.total);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load shipments.");
    } finally {
      setLoading(false);
    }
  }, [q, reason]);

  useEffect(() => {
    const t = setTimeout(() => void load(), 200);
    return () => clearTimeout(t);
  }, [load]);

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <div className="mb-1 flex items-center gap-2">
            <Badge variant="default">NDR Shipments</Badge>
            <Badge variant="success">
              <Shield className="h-3 w-3" />
              PII Masked
            </Badge>
          </div>
          <h1 className="text-2xl font-bold tracking-tight text-white">
            Ingested NDR Shipments
          </h1>
          <p className="mt-1 text-sm text-slate-400">
            Phone numbers and street addresses are encrypted at rest and never exposed in list APIs.
          </p>
        </div>
        <Button variant="secondary" size="sm" onClick={() => void load()}>
          <RefreshCw className="h-3.5 w-3.5" />
          Refresh ({total})
        </Button>
      </div>

      <Card>
        <CardContent className="flex flex-col gap-3 p-4 sm:flex-row">
          <div className="relative flex-1">
            <Search className="absolute left-3 top-3 h-4 w-4 text-slate-500" />
            <Input
              value={q}
              onChange={(e) => setQ(e.target.value)}
              placeholder="Search by AWB, NDR ID, brand, city, or customer name..."
              className="pl-9"
            />
          </div>
          <select
            value={reason}
            onChange={(e) => setReason(e.target.value)}
            className="h-10 rounded-lg border border-border bg-navy-900 px-3 text-sm text-slate-200 focus:border-brand-blue focus:outline-none"
          >
            {REASONS.map((r) => (
              <option key={r || "all"} value={r}>
                {r ? formatLabel(r) : "All Failure Reasons"}
              </option>
            ))}
          </select>
        </CardContent>
      </Card>

      {loading && <LoadingState label="Loading NDR shipments from PostgreSQL..." />}
      {!loading && error && <ErrorState message={error} onRetry={() => void load()} />}
      {!loading && !error && items.length === 0 && (
        <EmptyState
          title="No matching NDR shipments"
          description="Ingest open NDRs via the TMS polling worker or start a conversation from the Customer Chat Simulator to see shipments here."
        />
      )}

      {!loading && !error && items.length > 0 && (
        <Card className="overflow-hidden">
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="border-b border-border bg-navy-900/90 text-xs uppercase tracking-wider text-slate-400">
                <tr>
                  <th className="px-4 py-3">AWB / Brand</th>
                  <th className="px-4 py-3">Customer / City</th>
                  <th className="px-4 py-3">Failure Reason</th>
                  <th className="px-4 py-3">COD</th>
                  <th className="px-4 py-3">Lang</th>
                  <th className="px-4 py-3">Status</th>
                  <th className="px-4 py-3">Updated</th>
                  <th className="px-4 py-3 text-right">Thread</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {items.map((item) => (
                  <tr key={item.id} className="transition-colors hover:bg-navy-800/60">
                    <td className="px-4 py-3">
                      <p className="font-mono text-xs font-semibold text-white">{item.awb}</p>
                      <p className="text-xs text-slate-400">
                        {item.brand} · {item.item_name}
                      </p>
                    </td>
                    <td className="px-4 py-3">
                      <p className="text-xs font-medium text-slate-100">{item.customer_name}</p>
                      <p className="text-xs text-slate-400">
                        {item.city} ({item.pincode})
                      </p>
                    </td>
                    <td className="px-4 py-3">
                      <p className="text-xs font-medium text-slate-200">
                        {formatLabel(item.reason_code)}
                      </p>
                      <p className="text-[11px] text-slate-500">Attempt #{item.attempt_no}</p>
                    </td>
                    <td className="px-4 py-3 text-xs font-medium text-slate-200">
                      ₹{item.cod_amount}
                    </td>
                    <td className="px-4 py-3">
                      <Badge variant="muted">
                        {LANGUAGE_LABELS[item.detected_language || item.preferred_language || "unknown"] ||
                          "Pending"}
                      </Badge>
                    </td>
                    <td className="px-4 py-3">
                      <Badge variant={statusVariant(item)}>
                        {formatLabel(item.outcome_action || item.conversation_state || item.tms_status)}
                      </Badge>
                    </td>
                    <td className="px-4 py-3 text-xs text-slate-400">
                      {formatDateTime(item.attempted_at)}
                    </td>
                    <td className="px-4 py-3 text-right">
                      {item.conversation_id ? (
                        <Link
                          href={`/inbox?conversation=${encodeURIComponent(item.conversation_id)}`}
                          className="inline-flex items-center gap-1 text-xs font-medium text-brand-glow hover:underline"
                        >
                          Open <ArrowRight className="h-3 w-3" />
                        </Link>
                      ) : (
                        <span className="text-xs text-slate-500">—</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      )}
    </div>
  );
}
