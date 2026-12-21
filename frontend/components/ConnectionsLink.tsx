"use client";
import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { Cable, KeyRound, ArrowRight } from "lucide-react";
import { api } from "@/lib/api";

export function ConnectionsLink({ fromProject = false }: { fromProject?: boolean }) {
  return <Link href="/connections" target={fromProject ? "_blank" : undefined} rel="noopener"
    aria-label="Connections" title={fromProject ? "Open Connections in a new tab" : "Connections"} className="studio-button">
    <Cable size={15} /><span className={fromProject ? "hidden xl:inline" : ""}>Connections</span>
  </Link>;
}

export function MissingKeys() {
  const { data } = useQuery({ queryKey: ["provider-keys"], queryFn: api.providers.status, refetchOnWindowFocus: "always" });
  if (!data || (data.fal && data.openrouter)) return null;
  const missing = [!data.openrouter && "OpenRouter", !data.fal && "fal"].filter(Boolean).join(" and ");
  return <Link href="/connections" className="studio-panel mb-5 flex flex-wrap items-center gap-2 px-4 py-3 text-sm text-zinc-300 hover:border-accent/50">
    <KeyRound size={15} className="text-accent" />Set up {missing} to use their models
    <span className="ml-auto flex items-center gap-1 text-xs text-accent">Connections <ArrowRight size={14} /></span>
  </Link>;
}
