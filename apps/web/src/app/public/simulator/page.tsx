"use client";

import { useState } from "react";
import {
  Bot,
  Send,
  User,
  RotateCcw,
  ShieldCheck,
} from "lucide-react";

type Message = {
  role: "customer" | "assistant";
  text: string;
};

export default function EvaluatorSimulatorPage() {
  const [input, setInput] = useState("");
  const [messages, setMessages] = useState<Message[]>([
    {
      role: "assistant",
      text: "Hello! I'm DELLIQ's delivery rescue assistant. How can I help you with your delivery today?",
    },
  ]);

  function sendMessage() {
    const text = input.trim();
    if (!text) return;

    const customerMessage: Message = {
      role: "customer",
      text,
    };

    const lower = text.toLowerCase();

    let reply =
      "Thank you for the information. I can help you with your delivery. Could you please confirm a suitable delivery time?";

    if (
      lower.includes("tomorrow") ||
      lower.includes("reschedule")
    ) {
      reply =
        "Certainly! I can record your preferred delivery date in this demo. Would tomorrow morning or evening be more convenient?";
    } else if (
      lower.includes("not home") ||
      lower.includes("unavailable")
    ) {
      reply =
        "I understand. Sorry we missed you. Please share a convenient time when someone will be available to receive the package.";
    } else if (
      lower.includes("address") ||
      lower.includes("location")
    ) {
      reply =
        "I understand you want to update the delivery location. For this public demo, no real address changes are made. A delivery operator would verify the request.";
    } else if (
      lower.includes("angry") ||
      lower.includes("complaint") ||
      lower.includes("bad")
    ) {
      reply =
        "I'm sorry for the inconvenience. I understand your frustration. I'll mark this scenario for human assistance in the demo.";
    } else if (
      lower.includes("thank")
    ) {
      reply =
        "You're welcome! Thank you for helping us arrange a successful delivery.";
    }

    setMessages((previous) => [
      ...previous,
      customerMessage,
      { role: "assistant", text: reply },
    ]);

    setInput("");
  }

  function resetChat() {
    setMessages([
      {
        role: "assistant",
        text: "Hello! I'm DELLIQ's delivery rescue assistant. How can I help you with your delivery today?",
      },
    ]);
    setInput("");
  }

  return (
    <div className="space-y-6">
      <div>
        <p className="text-sm font-medium text-cyan-400">
          PUBLIC READ-ONLY ENVIRONMENT
        </p>
        <h1 className="text-2xl font-bold text-white mt-1">
          Customer Chat Simulator
        </h1>
        <p className="text-sm text-slate-400 mt-2">
          Test sample customer conversations and explore DELLIQ's
          delivery rescue responses.
        </p>
      </div>

      <div className="rounded-xl border border-white/10 bg-slate-900 overflow-hidden">
        <div className="flex items-center justify-between border-b border-white/10 p-4">
          <div className="flex items-center gap-3">
            <div className="rounded-full bg-cyan-500/10 p-2">
              <Bot className="text-cyan-400" />
            </div>
            <div>
              <p className="font-semibold text-white">
                DELLIQ Rescue Assistant
              </p>
              <p className="text-xs text-green-400">
                Demo simulation active
              </p>
            </div>
          </div>

          <button
            onClick={resetChat}
            className="flex items-center gap-2 rounded-lg border border-white/10 px-3 py-2 text-sm text-slate-300 hover:bg-white/5"
          >
            <RotateCcw size={15} />
            Reset
          </button>
        </div>

        <div className="h-[420px] overflow-y-auto space-y-4 p-4">
          {messages.map((message, index) => (
            <div
              key={index}
              className={`flex gap-3 ${
                message.role === "customer"
                  ? "justify-end"
                  : "justify-start"
              }`}
            >
              {message.role === "assistant" && (
                <div className="h-8 w-8 shrink-0 rounded-full bg-cyan-500/10 flex items-center justify-center">
                  <Bot size={17} className="text-cyan-400" />
                </div>
              )}

              <div
                className={`max-w-[80%] rounded-xl px-4 py-3 text-sm leading-6 ${
                  message.role === "customer"
                    ? "bg-cyan-600 text-white"
                    : "bg-slate-800 text-slate-200"
                }`}
              >
                {message.text}
              </div>

              {message.role === "customer" && (
                <div className="h-8 w-8 shrink-0 rounded-full bg-slate-700 flex items-center justify-center">
                  <User size={17} className="text-slate-300" />
                </div>
              )}
            </div>
          ))}
        </div>

        <div className="border-t border-white/10 p-4">
          <div className="flex gap-3">
            <input
              value={input}
              onChange={(event) => setInput(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === "Enter") sendMessage();
              }}
              placeholder="Type a customer message..."
              className="min-w-0 flex-1 rounded-lg border border-white/10 bg-slate-800 px-4 py-3 text-sm text-white outline-none focus:border-cyan-500"
            />

            <button
              onClick={sendMessage}
              disabled={!input.trim()}
              className="rounded-lg bg-cyan-600 px-4 py-3 text-white hover:bg-cyan-500 disabled:opacity-40"
            >
              <Send size={18} />
            </button>
          </div>
        </div>
      </div>

      <div className="rounded-xl border border-cyan-500/20 bg-cyan-500/5 p-4">
        <div className="flex items-center gap-2 text-cyan-300">
          <ShieldCheck size={18} />
          <p className="text-sm font-semibold">
            Safe Demo Mode
          </p>
        </div>
        <p className="mt-2 text-sm text-slate-400">
          This is a local scripted simulation. Responses are
          predefined examples, not live AI processing. No real
          customer messages, shipment updates, or TMS actions
          are performed.
        </p>
      </div>
    </div>
  );
}
