"use client";

import React, { useState } from "react";
import {
  AlertTriangle,
  Bot,
  CheckCircle2,
  KeyRound,
  RotateCcw,
  Send,
  ShieldCheck,
  User,
} from "lucide-react";
import { delliqApi } from "@/lib/api";
import type { ConversationDetailResponse } from "@/lib/types";
import { cn, formatLabel } from "@/lib/utils";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Input } from "@/components/ui/input";

interface ChatBubble {
  role: "customer" | "agent";
  text: string;
}

const QUICK_PHRASES = [
  { lang: "EN", text: "Deliver tomorrow evening" },
  { lang: "EN", text: "Yes, correct" },
  { lang: "Hinglish", text: "Haan chahiye, parso subah bhej do" },
  { lang: "हिन्दी", text: "नकद नहीं था। क्या मैं ऑनलाइन भुगतान कर सकता हूँ?" },
  { lang: "தமிழ்", text: "ஆம் வேண்டும். நாளை மாலை வாருங்கள்." },
  { lang: "STOP", text: "STOP" },
  { lang: "Discount", text: "Give me 20% discount" },
  { lang: "Bad PIN", text: "Address galat hai. Flat 302, Shanti Apartments, SBI ATM ke paas, pincode 41102" },
];

export default function SimulatorPage() {
  const [awb, setAwb] = useState("");
  const [tmsApiKey, setTmsApiKey] = useState("");
  const [evalApiKey, setEvalApiKey] = useState("");
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [bubbles, setBubbles] = useState<ChatBubble[]>([]);
  const [messageInput, setMessageInput] = useState("");
  const [detail, setDetail] = useState<ConversationDetailResponse | null>(null);
  const [suppressionNotice, setSuppressionNotice] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const refreshDetail = async (id: string) => {
    try {
      setDetail(await delliqApi.getConversationDetail(id));
    } catch {
      // detail view is supplementary; don't overwrite chat bubbles
    }
  };

  const handleStart = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!awb.trim() || !tmsApiKey.trim()) return;
    setLoading(true);
    setError(null);
    setBubbles([]);
    setDetail(null);
    try {
      const res = await delliqApi.createEvalConversation(
        awb.trim(),
        tmsApiKey.trim(),
        evalApiKey.trim() || undefined
      );
      setConversationId(res.conversation_id);
      setBubbles(res.messages.map((m) => ({ role: "agent", text: m.text })));
      await refreshDetail(res.conversation_id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to start conversation.");
    } finally {
      setLoading(false);
    }
  };

  const handleSend = async (textToSend?: string) => {
    const text = (textToSend ?? messageInput).trim();
    if (!conversationId || !text) return;
    setLoading(true);
    setError(null);
    setBubbles((prev) => [...prev, { role: "customer", text }]);
    if (!textToSend) setMessageInput("");
    try {
      const res = await delliqApi.sendEvalMessage(
        conversationId,
        text,
        evalApiKey.trim() || undefined
      );
      if (res.messages.length > 0) {
        setSuppressionNotice(null);
        setBubbles((prev) => [
          ...prev,
          ...res.messages.map((m) => ({ role: "agent" as const, text: m.text })),
        ]);
      } else {
        setSuppressionNotice(
          "Automated reply suppressed (empty response): conversation is under Human Takeover, opted out (STOP), or closed."
        );
      }
      await refreshDetail(conversationId);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to send message.");
    } finally {
      setLoading(false);
    }
  };

  const handleReset = () => {
    setConversationId(null);
    setBubbles([]);
    setDetail(null);
    setSuppressionNotice(null);
    setError(null);
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <div className="mb-1 flex items-center gap-2">
            <Badge variant="default">Mandatory Eval API</Badge>
            <Badge variant="success">Live Backend Responses</Badge>
          </div>
          <h1 className="text-2xl font-bold tracking-tight text-white">
            Customer Chat Simulator
          </h1>
          <p className="mt-1 text-sm text-slate-400">
            Calls <code className="text-blue-300">POST /api/eval/conversations</code> and{" "}
            <code className="text-blue-300">POST /api/eval/conversations/&#123;id&#125;/messages</code> directly.
            TMS actions appear only after backend outbox confirmation.
          </p>
        </div>
        {conversationId && (
          <Button variant="secondary" size="sm" onClick={handleReset}>
            <RotateCcw className="h-3.5 w-3.5" />
            New Session
          </Button>
        )}
      </div>

      <div className="grid gap-6 lg:grid-cols-12">
        {/* Session setup & shipment status */}
        <div className="space-y-5 lg:col-span-4">
          <Card>
            <CardHeader>
              <CardTitle className="flex items-center gap-2">
                <KeyRound className="h-4 w-4 text-brand-glow" />
                Start Conversation
              </CardTitle>
              <CardDescription>
                Your sandbox key is sent once to the backend and never persisted in browser storage.
              </CardDescription>
            </CardHeader>
            <CardContent>
              <form onSubmit={(e) => void handleStart(e)} className="space-y-3">
                <div>
                  <label className="mb-1 block text-xs font-medium text-slate-300">
                    Shipment AWB
                  </label>
                  <Input
                    value={awb}
                    onChange={(e) => setAwb(e.target.value)}
                    placeholder="e.g. DLVSAMPLE100000"
                    disabled={loading}
                    required
                  />
                </div>
                <div>
                  <label className="mb-1 block text-xs font-medium text-slate-300">
                    TMS Sandbox API Key
                  </label>
                  <Input
                    type="password"
                    value={tmsApiKey}
                    onChange={(e) => setTmsApiKey(e.target.value)}
                    placeholder="Enter sandbox tenant key..."
                    disabled={loading}
                    autoComplete="off"
                    required
                  />
                </div>
                <div>
                  <label className="mb-1 block text-xs font-medium text-slate-300">
                    Eval API Key (optional, ephemeral)
                  </label>
                  <Input
                    type="password"
                    value={evalApiKey}
                    onChange={(e) => setEvalApiKey(e.target.value)}
                    placeholder="Only if EVAL_API_KEY is enabled..."
                    disabled={loading}
                    autoComplete="off"
                  />
                </div>
                <Button type="submit" className="w-full" disabled={loading}>
                  <Bot className="h-4 w-4" />
                  {loading && !conversationId ? "Starting..." : "Start Eval Conversation"}
                </Button>
              </form>
            </CardContent>
          </Card>

          {detail && (
            <Card>
              <CardHeader>
                <CardTitle className="flex items-center gap-2">
                  <ShieldCheck className="h-4 w-4 text-brand-emerald" />
                  Live Workflow &amp; TMS Status
                </CardTitle>
                <CardDescription>Fetched directly from backend DB</CardDescription>
              </CardHeader>
              <CardContent className="space-y-3 text-xs">
                <div className="flex items-center justify-between">
                  <span className="text-slate-400">AWB</span>
                  <span className="font-mono font-semibold text-white">{detail.shipment.awb}</span>
                </div>
                <div className="flex items-center justify-between">
                  <span className="text-slate-400">Failure Reason</span>
                  <Badge variant="muted">{formatLabel(detail.shipment.reason_code)}</Badge>
                </div>
                <div className="flex items-center justify-between">
                  <span className="text-slate-400">State</span>
                  <Badge variant={detail.conversation.state === "resolved" ? "success" : "default"}>
                    {formatLabel(detail.conversation.state)}
                  </Badge>
                </div>
                <div className="flex items-center justify-between">
                  <span className="text-slate-400">Control Mode</span>
                  <Badge variant={detail.conversation.control_mode === "human" ? "warning" : "muted"}>
                    {detail.conversation.control_mode.toUpperCase()}
                  </Badge>
                </div>
                <div className="flex items-center justify-between">
                  <span className="text-slate-400">Detected Language</span>
                  <span className="text-slate-200">{detail.conversation.detected_language || "—"}</span>
                </div>

                <div className="border-t border-border pt-3">
                  <p className="mb-2 font-semibold text-slate-300">Confirmed TMS Outbox Writes</p>
                  {detail.outbox_actions.length === 0 ? (
                    <p className="text-slate-500">No TMS writeback confirmed yet.</p>
                  ) : (
                    <div className="space-y-1.5">
                      {detail.outbox_actions.map((ob) => (
                        <div
                          key={ob.id}
                          className="flex items-center justify-between rounded-lg bg-navy-900 px-2.5 py-1.5"
                        >
                          <span className="text-slate-200">{formatLabel(ob.action_type)}</span>
                          <Badge
                            variant={
                              ob.status === "succeeded"
                                ? "success"
                                : ob.status === "needs_ops" ||
                                  ob.status === "uncertain_dispatch"
                                ? "danger"
                                : ob.status === "cancelled"
                                ? "muted"
                                : "warning"
                            }
                          >
                            {ob.status === "succeeded" && <CheckCircle2 className="h-3 w-3" />}
                            {ob.status === "uncertain_dispatch" && (
                              <AlertTriangle className="h-3 w-3" />
                            )}
                            {formatLabel(ob.status)}
                          </Badge>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              </CardContent>
            </Card>
          )}
        </div>

        {/* Chat window */}
        <Card className="flex min-h-[560px] flex-col overflow-hidden lg:col-span-8">
          <div className="flex items-center justify-between border-b border-border bg-navy-900/80 px-4 py-3">
            <div className="flex items-center gap-2">
              <Bot className="h-4 w-4 text-brand-emerald" />
              <span className="text-sm font-semibold text-white">
                {conversationId ? `Session ${conversationId.slice(0, 8)}…` : "Awaiting Session"}
              </span>
            </div>
            <Badge variant="muted">EN · हिन्दी · Hinglish · தமிழ்</Badge>
          </div>

          {error && (
            <div className="border-b border-rose-500/30 bg-rose-500/10 px-4 py-2.5 text-xs text-rose-200">
              {error}
            </div>
          )}

          {suppressionNotice && (
            <div className="flex items-start gap-2 border-b border-amber-500/35 bg-amber-500/10 px-4 py-2.5 text-xs text-amber-100">
              <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-300" />
              <span>{suppressionNotice}</span>
            </div>
          )}

          <div className="flex-1 space-y-3 overflow-y-auto p-4">
            {bubbles.length === 0 ? (
              <div className="flex h-full flex-col items-center justify-center gap-2 text-center text-slate-400">
                <Bot className="h-8 w-8 text-slate-600" />
                <p className="text-sm font-medium text-slate-300">
                  Enter an AWB and TMS sandbox key to start
                </p>
                <p className="max-w-sm text-xs">
                  Every message flows through the real DELLIQ policy engine, PII redactor, multilingual agent, and transactional outbox.
                </p>
              </div>
            ) : (
              bubbles.map((b, idx) => (
                <div
                  key={idx}
                  className={cn(
                    "flex flex-col",
                    b.role === "customer" ? "items-end" : "items-start"
                  )}
                >
                  <div
                    className={cn(
                      "max-w-[82%] rounded-2xl px-4 py-2.5 text-sm leading-relaxed",
                      b.role === "customer"
                        ? "rounded-br-sm bg-brand-electric text-white"
                        : "rounded-bl-sm border border-border bg-navy-800 text-slate-100"
                    )}
                  >
                    <p className="whitespace-pre-wrap break-words">{b.text}</p>
                  </div>
                  <span className="mt-1 flex items-center gap-1 px-1 text-[10px] text-slate-500">
                    {b.role === "customer" ? (
                      <>
                        <User className="h-3 w-3" /> Customer
                      </>
                    ) : (
                      <>
                        <Bot className="h-3 w-3 text-brand-emerald" /> DELLIQ Agent
                      </>
                    )}
                  </span>
                </div>
              ))
            )}
          </div>

          {conversationId && (
            <div className="border-t border-border bg-navy-900/60 px-3 pt-2.5">
              <div className="flex flex-wrap gap-1.5 pb-2">
                {QUICK_PHRASES.map((p) => (
                  <button
                    key={p.text}
                    type="button"
                    disabled={loading}
                    onClick={() => void handleSend(p.text)}
                    className="rounded-full border border-border bg-navy-800 px-2.5 py-1 text-[11px] text-slate-300 transition-colors hover:border-brand-blue hover:text-white disabled:opacity-50"
                  >
                    <span className="mr-1 font-semibold text-brand-glow">{p.lang}:</span>
                    {p.text.length > 28 ? `${p.text.slice(0, 28)}…` : p.text}
                  </button>
                ))}
              </div>
            </div>
          )}

          <form
            onSubmit={(e) => {
              e.preventDefault();
              void handleSend();
            }}
            className="flex items-center gap-2 border-t border-border bg-navy-900/90 p-3"
          >
            <Input
              value={messageInput}
              onChange={(e) => setMessageInput(e.target.value)}
              disabled={!conversationId || loading}
              placeholder={
                conversationId
                  ? "Type customer reply in English, Hindi, Hinglish, or Tamil..."
                  : "Start a conversation first..."
              }
            />
            <Button type="submit" disabled={!conversationId || loading || !messageInput.trim()}>
              <Send className="h-4 w-4" />
              Send
            </Button>
          </form>
        </Card>
      </div>
    </div>
  );
}
