import { AlertTriangle, Inbox, Loader2 } from "lucide-react";
import { Button } from "./button";

export function LoadingState({ label = "Loading live backend data..." }: { label?: string }) {
  return (
    <div className="flex flex-col items-center justify-center gap-3 rounded-xl border border-dashed border-border bg-navy-900/50 p-12 text-center">
      <Loader2 className="h-6 w-6 animate-spin text-brand-glow" />
      <p className="text-sm text-slate-400">{label}</p>
    </div>
  );
}

export function ErrorState({
  message,
  onRetry,
}: {
  message: string;
  onRetry?: () => void;
}) {
  return (
    <div className="flex flex-col items-center justify-center gap-3 rounded-xl border border-rose-500/30 bg-rose-500/10 p-8 text-center">
      <AlertTriangle className="h-6 w-6 text-rose-400" />
      <div className="max-w-lg space-y-1">
        <p className="text-sm font-medium text-rose-200">Backend Connection Issue</p>
        <p className="text-xs text-rose-200/80">{message}</p>
      </div>
      {onRetry && (
        <Button variant="secondary" size="sm" onClick={onRetry}>
          Retry Connection
        </Button>
      )}
    </div>
  );
}

export function EmptyState({
  title,
  description,
}: {
  title: string;
  description: string;
}) {
  return (
    <div className="flex flex-col items-center justify-center gap-2 rounded-xl border border-dashed border-border bg-navy-900/40 p-10 text-center">
      <Inbox className="h-6 w-6 text-slate-500" />
      <p className="text-sm font-medium text-slate-200">{title}</p>
      <p className="max-w-md text-xs text-slate-400">{description}</p>
    </div>
  );
}
