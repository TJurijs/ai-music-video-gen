import { fmtCost } from "./cells/generate/shared";

export default function ProjectSpend({ total, current, compact = false }: {
  total: number | null;
  current?: number;
  compact?: boolean;
}) {
  if (total === null) return null;
  return <div title="Estimated spend in USD, including recorded takes and paid retries"
    className={"flex flex-wrap gap-x-4 gap-y-1 text-xs tabular-nums text-zinc-400 " +
      (compact ? "shrink-0 lg:flex-col lg:items-end" : "mt-3 justify-between")}>
    {current !== undefined && <span>This version <strong className="ml-1 font-medium text-zinc-200">{fmtCost(current)}</strong></span>}
    <span>{current !== undefined ? "All versions" : "Total cost"} <strong className="ml-1 font-semibold text-emerald-300">{fmtCost(total)}</strong></span>
  </div>;
}
