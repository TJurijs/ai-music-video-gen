import { Github, Check, ArrowUpRight, CircleDashed } from "lucide-react";
import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";

export default function ProjectRepoLink({ id, dirty = false, compact = false }: {
  id: number; dirty?: boolean; compact?: boolean;
}) {
  const { data: link, isError } = useQuery({
    queryKey: ["project", id, "repository"], queryFn: () => api.projects.repository(id),
    refetchInterval: 15000, refetchOnWindowFocus: true,
  });
  if (isError) return <span className="text-[11px] text-amber-300">Sync unavailable</span>;
  if (!link) return null;
  const synced = !dirty && link.state === "synced";
  const state = dirty ? "Unsaved edits" : synced ? "Synced" : link.state === "changed" ? "Local changes" : "Check pending";
  const detail = `${link.repository} · ${state}\nCompared with GitHub snapshot ${link.revision.slice(0, 7)}. Includes the saved plan, audio and images. Excludes videos and credentials. Changes are pushed manually.`;
  return <a href={`https://github.com/${link.repository}`} target="_blank" rel="noopener noreferrer"
    title={detail} aria-label={`GitHub · ${link.repository} · ${state} · open repository`}
    className="inline-flex min-w-0 items-center gap-1.5 rounded text-[11px] text-zinc-300 hover:text-white focus-visible:outline-accent">
    <Github className="size-3.5 shrink-0" />
    <span className={compact ? "sr-only" : "hidden max-w-36 truncate xl:inline"}>{link.repository.split("/")[1]}</span>
    <span className={`inline-flex shrink-0 items-center gap-1 ${synced ? "text-emerald-300" : "text-amber-300"}`}>
      {synced ? <Check className="size-3" /> : <CircleDashed className="size-3" />}{state}
    </span>
    <ArrowUpRight className="size-3 shrink-0" />
  </a>;
}
