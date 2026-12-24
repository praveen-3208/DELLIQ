"use client";

import React, { createContext, useContext } from "react";
import { Button } from "@/components/ui/button";

interface EvaluatorAuthContextValue {
  authenticated: boolean;
  signOut: () => void;
}

const EvaluatorAuthContext = createContext<EvaluatorAuthContextValue>({
  authenticated: true,
  signOut: () => undefined,
});

export function useEvaluatorAuth(): EvaluatorAuthContextValue {
  return useContext(EvaluatorAuthContext);
}

export function EvaluatorAuthProvider({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <EvaluatorAuthContext.Provider
      value={{ authenticated: true, signOut: () => undefined }}
    >
      {children}
    </EvaluatorAuthContext.Provider>
  );
}

export function EvaluatorSessionBadge() {
  return (
    <span className="text-xs font-medium text-emerald-300">
      Public Read-Only Mode
    </span>
  );
}
