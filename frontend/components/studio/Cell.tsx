"use client";
import { ReactNode, useEffect, useState } from "react";
import { Check, Loader2, AlertCircle, Circle } from "lucide-react";

export type CellStatus = "locked" | "ready" | "running" | "complete" | "error" | "skipped";

interface Props {
  step: number;
  title: string;
  subtitle?: string;
  status: CellStatus;
  expanded: boolean;
  children: ReactNode;
  badge?: ReactNode;
  optional?: boolean;
}

const STATUS_RING: Record<CellStatus, string> = {
  locked: "bg-surface-3 text-zinc-600 border-white/5",
  ready: "bg-surface-2 text-zinc-300 border-accent/40",
  running: "bg-accent/20 text-accent border-accent",
  complete: "bg-green-900/30 text-green-400 border-green-700/50",
  error: "bg-red-900/30 text-red-400 border-red-700/50",
  skipped: "bg-surface-3 text-zinc-500 border-white/5",
};

const STATUS_ICON: Record<CellStatus, ReactNode> = {
  locked: <Circle className="w-3.5 h-3.5" />,
  ready: <Circle className="w-3.5 h-3.5" />,
  running: <Loader2 className="w-3.5 h-3.5 animate-spin" />,
  complete: <Check className="w-3.5 h-3.5" strokeWidth={3} />,
  error: <AlertCircle className="w-3.5 h-3.5" />,
  skipped: <Circle className="w-3.5 h-3.5" />,
};

export default function Cell({
  step, title, subtitle, status, expanded, children, badge, optional,
}: Props) {
  const locked = status === "locked";
  // Keep a visited workspace mounted so tab navigation preserves drafts and
  // in-flight planning. Only the selected workflow stage is visible.
  const [visited, setVisited] = useState(expanded);
  useEffect(() => { if (expanded) setVisited(true); }, [expanded]);

  return (
    <section
      id={`cell-${step}`}
      hidden={!expanded}
      className={`relative scroll-mt-24 rounded-2xl border transition-all ${
        locked ? "border-white/5 opacity-50" : "border-white/10 bg-surface-1"
      } ${expanded ? "shadow-2xl shadow-black/40" : ""}`}
    >
      <header className="flex w-full items-center gap-4 px-5 py-5 text-left">
        {/* Step indicator circle */}
        <div
          className={`shrink-0 w-9 h-9 rounded-full border flex items-center justify-center font-semibold text-xs ${STATUS_RING[status]}`}
        >
          {status === "ready" || status === "locked" ? step : STATUS_ICON[status]}
        </div>

        {/* Title block */}
        <div className="flex-1 min-w-0">
          <div className="flex items-center gap-2 flex-wrap">
            <h2 className={`text-sm font-semibold ${locked ? "text-zinc-600" : "text-white"}`}>
              {title}
            </h2>
            {optional && (
              <span className="text-[10px] uppercase tracking-wide text-zinc-600 font-medium">
                Optional
              </span>
            )}
            {badge}
          </div>
          {subtitle && <p className="text-sm text-zinc-400 mt-1">{subtitle}</p>}
        </div>

      </header>

      {(expanded || visited) && !locked && (
        <div id={`cell-content-${step}`} className="px-3 sm:px-5 pb-5 pt-1 border-t border-white/5">{children}</div>
      )}
    </section>
  );
}
