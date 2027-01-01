"use client";
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowUpRight, Loader2, Music2, RefreshCw } from "lucide-react";
import { api } from "@/lib/api";

export function useSuno() {
  const status = useQuery({queryKey: ["suno", "status"], queryFn: api.suno.status,
    refetchOnWindowFocus: "always", refetchInterval: q => q.state.data?.pending ? 1800 : false});
  const usage = useQuery({queryKey: ["suno", "usage"], queryFn: api.suno.usage,
    enabled: !!status.data?.connected, retry: false, staleTime: 30000});
  const access = !!status.data?.workspace_access;
  const workspaces = useQuery({queryKey: ["suno", "workspaces"], queryFn: api.suno.workspaces,
    enabled: access && !status.data?.pending, retry: false, staleTime: 60000});
  return {status, usage, connected: !!status.data?.connected, access, workspaces};
}

export default function SunoConnection({ compact = false }: {compact?: boolean}) {
  const qc = useQueryClient();
  const {status, usage, connected, access, workspaces} = useSuno();
  const [link, setLink] = useState("");
  const setup = useMutation({mutationFn: api.suno.setup, retry: false,
    onSuccess: data => qc.setQueryData(["suno", "workspaces"], data)});
  const change = useMutation({
    mutationFn: async (action: "connect" | "workspaces" | "disconnect") => {
      setLink("");
      if (action === "disconnect") return api.suno.disconnect();
      const popup = window.open("about:blank", "_blank");
      try {
        const {url} = await api.suno.connect(action === "workspaces");
        setLink(url);
        if (popup && !popup.closed) { popup.opener = null; popup.location.replace(url); }
      } catch (e) { popup?.close(); throw e; }
    },
    onSettled: async () => {
      qc.removeQueries({queryKey: ["suno", "usage"]});
      qc.removeQueries({queryKey: ["suno", "workspaces"]});
      await status.refetch();
    },
  });
  const pending = status.data?.pending;
  const error = change.error?.message || status.error?.message || status.data?.issue || (connected && usage.error?.message);
  return <article id="suno" className={compact ? "space-y-2" : "studio-panel mt-3 space-y-3 p-5"}>
    <div className="flex flex-wrap items-center justify-between gap-2">
      <div className="flex flex-wrap items-center gap-2">
        <Music2 size={17} className="text-accent"/>
        <h3 className="font-semibold">Suno</h3>
        <span className={"rounded-full px-2.5 py-1 text-xs " + (connected ? "bg-emerald-400/10 text-emerald-300" : "bg-white/5 text-zinc-300")}>
          {status.isPending ? "Checking…" : pending ? "Waiting for sign-in" : connected ?
            (usage.data ? [usage.data.plan, usage.data.credits != null && usage.data.credits + " credits left"].filter(Boolean).join(" · ") : "Connected") : "Not connected"}
        </span>
        {connected && <button type="button" className="text-zinc-400 hover:text-white" aria-label="Refresh Suno credits"
          onClick={() => usage.refetch()}><RefreshCw size={13} className={usage.isFetching ? "animate-spin" : ""}/></button>}
      </div>
      {(!connected || !compact) && !(pending && connected) && <button type="button" disabled={change.isPending || status.isPending || status.isError}
        className={connected || pending ? "studio-button" : "studio-primary"} onClick={() => change.mutate(!connected && !pending ? "connect" : "disconnect")}>
        {change.isPending && <Loader2 className="animate-spin" size={14}/>}
        {pending ? "Cancel sign-in" : connected ? "Disconnect" : "Connect Suno"}
        {!connected && !pending && <ArrowUpRight size={14}/>}
      </button>}
    </div>
    {!compact && <p className="text-[13px] leading-5 text-zinc-300">Use your Suno plan through MCP. Songs go to your Suno library.
      Sign-in and balance checks are free. Generation uses your song credits.</p>}
    {connected && !pending && <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-zinc-400">
      {!access ? <>
        <p>Allow Suno library management to separate draft takes from your picks.</p>
        <button type="button" className="studio-button" disabled={change.isPending} onClick={() => change.mutate("workspaces")}>Enable workspaces</button>
      </> : workspaces.isPending ? <span>Checking Suno workspaces…</span> : workspaces.isError ?
        <p className="text-amber-300">{workspaces.error.message} <button type="button" className="underline" onClick={() => workspaces.refetch()}>Check again</button></p>
        : workspaces.data.ready ? <span>New takes go to Studio Drafts. Keep moves your picks to Studio Keepers. Both appear in All Songs.</span>
        : <><p>Create Studio Drafts and Studio Keepers in your Suno account.</p>
          <button type="button" className="studio-button" disabled={setup.isPending} onClick={() => setup.mutate()}>
            {setup.isPending ? "Setting up…" : "Set up workspaces"}</button></>}
      {setup.isError && <p className="text-amber-300">{setup.error.message}</p>}
    </div>}
    {pending && <p className="text-xs text-zinc-300">Finish signing in on the Suno tab, then return here.{" "}
      {link && <a className="text-accent underline" target="_blank" rel="noreferrer" href={link}>Open Suno sign-in</a>}</p>}
    {error && <p role="alert" className="text-xs text-amber-300">{error}{" "}
      {status.isError && <button className="underline" onClick={() => status.refetch()}>Retry</button>}</p>}
  </article>;
}
