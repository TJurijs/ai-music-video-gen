"use client";
import { useQuery } from "@tanstack/react-query";
import { CheckCircle2, CircleAlert, KeyRound, Loader2, RefreshCw } from "lucide-react";
import { api } from "@/lib/api";

const providers = [
  { id: "openrouter", name: "OpenRouter", purpose: "Planning, images and video" },
  { id: "heygen", name: "HeyGen", purpose: "HeyGen Video and song references" },
  { id: "fal", name: "fal", purpose: "Kling frames & Elements, audio-guided video, transcription" },
] as const;

export default function ProviderKeyStatus() {
  const { data, error, isFetching, refetch } = useQuery({
    queryKey: ["provider-keys"], queryFn: api.providers.status, staleTime: 30_000,
  });
  const configured = providers.filter(p => data?.[p.id]).length;
  return <details className="studio-panel mb-5 px-4">
    <summary className="flex cursor-pointer flex-wrap items-center gap-2 py-3 text-xs text-zinc-400">
      <KeyRound className="h-4 w-4"/><span className="font-medium text-zinc-200">Provider keys</span>
      <span className={configured===providers.length?"text-emerald-300":"text-amber-300"}>{error ? "Unavailable" : data ? configured + " of " + providers.length + " configured" : "Checking…"}</span>
      <span className="ml-auto text-accent">View details</span>
    </summary>
    <div className="mb-4 flex items-center justify-between gap-3">
      <h2 id="provider-keys-title" className="flex items-center gap-2 text-sm font-semibold">Services</h2>
      <button type="button" onClick={() => refetch()} disabled={isFetching} className="flex items-center gap-1.5 rounded-lg border border-white/10 px-2.5 py-1.5 text-xs text-zinc-400 hover:text-white disabled:opacity-50">
        {isFetching ? <Loader2 className="h-3 w-3 animate-spin" /> : <RefreshCw className="h-3 w-3" />}Check again
      </button>
    </div>
    <div className="grid gap-3 sm:grid-cols-3">
      {providers.map(({ id, name, purpose }) => {
        const present = data?.[id];
        const known = !error && present !== undefined;
        return <div key={id} className="rounded-lg border border-white/5 bg-black/10 p-3">
          <div className="flex items-center justify-between gap-2"><span className="text-sm font-medium">{name}</span>
            <span className={`flex items-center gap-1.5 text-xs ${known ? present ? "text-emerald-300" : "text-amber-300" : "text-zinc-500"}`}>
              {known ? present ? <CheckCircle2 className="h-3.5 w-3.5" /> : <CircleAlert className="h-3.5 w-3.5" /> : null}
              {known ? present ? "Present" : "Missing" : error ? "Unavailable" : "Checking…"}
            </span>
          </div><p className="mt-1.5 text-[11px] text-zinc-500">{purpose}</p>
        </div>;
      })}
    </div>
    {error && <p role="alert" className="mt-3 text-xs text-amber-300">Could not check key status. {(error as Error).message}</p>}
    <p className="my-3 text-xs text-zinc-400">Keys stay on the server. This check covers configuration only. After changing backend/.env, restart the backend.</p>
  </details>;
}
