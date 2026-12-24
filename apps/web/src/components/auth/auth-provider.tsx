
"use client";

import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useState,
} from "react";
import Link from "next/link";
import {
  AlertTriangle,
  KeyRound,
  Lock,
  LogOut,
  ShieldCheck,
} from "lucide-react";
import {
  ApiError,
  delliqApi,
  setOperatorToken,
  setUnauthorizedHandler,
} from "@/lib/api";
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

export interface AuthenticatedOperatorInfo {
  operator_id: string;
  role: "ops_agent" | "ops_lead" | "admin";
}

interface AuthContextValue {
  operator: AuthenticatedOperatorInfo | null;
  isLeadOrAdmin: boolean;
  signOut: () => void;
}

const AuthContext = createContext<AuthContextValue>({
  operator: null,
  isLeadOrAdmin: false,
  signOut: () => undefined,
});

export function useAuth(): AuthContextValue {
  return useContext(AuthContext);
}

/**
 * In-memory operator authentication provider.
 *
 * Security invariants:
 * - Bearer tokens exist strictly in React/module memory.
 * - Never uses localStorage or sessionStorage.
 * - Cleared on sign-out, HTTP 401, or browser tab close.
 * - Backend validates every /api/ops/* request independently.
 */
export function AuthProvider({
  children,
}: {
  children: React.ReactNode;
}) {
  const [operator, setOperator] =
    useState<AuthenticatedOperatorInfo | null>(null);
  const [tokenInput, setTokenInput] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const signOut = useCallback(() => {
    setOperatorToken(null);
    setOperator(null);
    setTokenInput("");
  }, []);

  useEffect(() => {
    setUnauthorizedHandler(() => {
      setOperatorToken(null);
      setOperator(null);
      setError(
        "Your session token was rejected or revoked. Please sign in again."
      );
    });

    return () => setUnauthorizedHandler(null);
  }, []);

  const handleSignIn = async (e: React.FormEvent) => {
    e.preventDefault();

    const candidate = tokenInput.trim();
    if (!candidate) return;

    setTokenInput("");
    setSubmitting(true);
    setError(null);

    try {
      const me = await delliqApi.getMe(candidate);
      setOperatorToken(candidate);
      setOperator(me);
    } catch (err) {
      setOperatorToken(null);
      setOperator(null);

      if (err instanceof ApiError) {
        if (err.status === 401) {
          setError("Invalid or revoked operator Bearer token (401).");
        } else if (err.status === 403) {
          setError(
            "Access forbidden (403). Operator auth requires HTTPS outside loopback development."
          );
        } else if (err.status === 503) {
          setError(
            "Operator authentication is not configured on the backend (503). Fail-closed."
          );
        } else {
          setError(err.message);
        }
      } else {
        setError(
          err instanceof Error
            ? err.message
            : "Unable to verify credentials."
        );
      }
    } finally {
      setSubmitting(false);
    }
  };

  if (!operator) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-navy-950 p-4 text-slate-100 delliq-grid-bg">
        <Card className="w-full max-w-md border-border bg-navy-900/95 shadow-2xl">
          <CardHeader className="space-y-2 text-center">
            <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-xl bg-gradient-to-br from-brand-blue to-brand-emerald shadow-glowBlue">
              <ShieldCheck className="h-6 w-6 text-white" />
            </div>

            <CardTitle className="text-xl text-white">
              DELLIQ Ops Sign-In
            </CardTitle>

            <CardDescription>
              Enter your operator Bearer token. Credentials are held strictly
              in memory and never stored in browser storage.
            </CardDescription>
          </CardHeader>

          <CardContent className="space-y-4">
            {error && (
              <div className="flex items-start gap-2 rounded-lg border border-rose-500/40 bg-rose-500/10 p-3 text-xs text-rose-200">
                <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                <span>{error}</span>
              </div>
            )}

            <form
              onSubmit={(e) => void handleSignIn(e)}
              className="space-y-3"
            >
              <div>
                <label className="mb-1.5 flex items-center gap-1.5 text-xs font-medium text-slate-300">
                  <KeyRound className="h-3.5 w-3.5 text-brand-glow" />
                  Operator Bearer Token
                </label>

                <Input
                  type="password"
                  autoComplete="off"
                  value={tokenInput}
                  onChange={(e) => setTokenInput(e.target.value)}
                  disabled={submitting}
                  placeholder="Paste ops_agent / ops_lead / admin token..."
                  required
                />
              </div>

              <Button
                type="submit"
                className="w-full"
                disabled={submitting || !tokenInput.trim()}
              >
                <Lock className="h-4 w-4" />
                {submitting ? "Verifying..." : "Sign In"}
              </Button>
            </form>

            <p className="text-center text-[11px] text-slate-500">
              All{" "}
              <code className="text-slate-400">/api/ops/*</code>{" "}
              endpoints require backend-verified RBAC. Closing this tab clears
              the token.
            </p>

            {/* Separate evaluator entry point */}
            <div className="border-t border-border pt-4 text-center">
              <p className="mb-2 text-xs text-slate-400">
                Participating as an evaluator?
              </p>

              <Link
                href="/"
                className="text-sm font-medium text-brand-glow transition-colors hover:text-white"
              >
                Open Public DELLIQ Dashboard
              </Link>
            </div>
          </CardContent>
        </Card>
      </div>
    );
  }

  return (
    <AuthContext.Provider
      value={{
        operator,
        isLeadOrAdmin:
          operator.role === "ops_lead" || operator.role === "admin",
        signOut,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
}

export function OperatorSessionBadge() {
  const { operator, signOut } = useAuth();

  if (!operator) return null;

  return (
    <div className="mb-3 rounded-lg border border-border bg-navy-950/70 p-2.5">
      <div className="flex items-center justify-between gap-2">
        <div className="min-w-0">
          <p className="truncate font-mono text-xs font-medium text-slate-100">
            {operator.operator_id}
          </p>

          <Badge
            variant={operator.role === "ops_agent" ? "muted" : "default"}
            className="mt-1"
          >
            {operator.role}
          </Badge>
        </div>

        <Button
          type="button"
          variant="ghost"
          size="sm"
          onClick={signOut}
          title="Sign out and clear in-memory token"
          aria-label="Sign out"
        >
          <LogOut className="h-3.5 w-3.5" />
        </Button>
      </div>
    </div>
  );
}
