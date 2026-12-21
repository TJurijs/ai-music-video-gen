"use client";
import { ReactNode, useEffect, useState } from "react";
import { stage } from "@/lib/studioWorkflow";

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

export default function Cell({
  step, title, subtitle, status, expanded, children, badge, optional,
}: Props) {
  const locked = status === "locked";
  // Keep a visited workspace mounted so tab navigation preserves drafts and
  // in-flight planning. Only the selected workflow stage is visible.
  const [visited, setVisited] = useState(expanded);
  useEffect(() => { if (expanded) setVisited(true); }, [expanded]);

  return <section id={`cell-${step}`} hidden={!expanded} className="relative min-w-0">
    <header className="mb-4 flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1">
      <h2 className="text-xl font-semibold tracking-tight">{title}</h2>
      {optional && <span className="rounded border border-white/15 px-1.5 py-0.5 text-xs text-zinc-400">Optional</span>}
      {subtitle && <span className="min-w-0 truncate text-[13px] text-zinc-400">{subtitle}</span>}
      <div className="ml-auto">{badge}</div>
    </header>
    {(expanded || visited) && !locked && <div id={`cell-content-${step}`} className={step === stage.song || step === stage.characters ? "studio-panel px-4 pb-4 sm:px-5 sm:pb-5" : "min-w-0"}>{children}</div>}
  </section>;
}
