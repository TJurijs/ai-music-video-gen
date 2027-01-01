"use client";
import {useQuery} from "@tanstack/react-query";
import {ArrowUpRight, RefreshCw} from "lucide-react";
import {api} from "@/lib/api";
import {networks} from "@/lib/social";

export function useAccounts(source?: string, active = true) {
  const enabled = source === "local" || source === "environment";
  const accounts = useQuery({queryKey: ["zernio","accounts"], queryFn: api.social.accounts,
    enabled: active && enabled, staleTime: 30000, retry: false, refetchOnWindowFocus: "always"});
  return {enabled, accounts};
}

export function ConnectAccounts() {
  return <a className="inline-flex items-center gap-1 text-xs text-accent hover:underline" target="_blank" rel="noreferrer"
    href="https://zernio.com/dashboard">Manage accounts in Zernio <ArrowUpRight size={13}/></a>;
}

export default function ZernioAccounts({source}: {source: string}) {
  const {enabled, accounts} = useAccounts(source);
  return <div className="space-y-3 text-xs text-zinc-400">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <ConnectAccounts/>
      {enabled && <button className="studio-button" disabled={accounts.isFetching} onClick={() => accounts.refetch()}>
        <RefreshCw size={13} className={accounts.isFetching ? "animate-spin" : ""}/>Refresh accounts</button>}
    </div>
    {!enabled ? <p>Connect TikTok and an Instagram professional account in Zernio, then save an API key above.</p>
      : accounts.isError ? <p role="alert" className="text-amber-300">{accounts.error.message}</p>
      : accounts.isPending ? <p>Checking accounts…</p> : !accounts.data.length ?
        <p>Key verified. No connected TikTok or Instagram accounts were found.</p> :
        <ul className="space-y-2">{accounts.data.map(a => <li className="flex gap-2" key={a.id}>
          <span className="text-zinc-200">{networks[a.platform]} · @{a.username.replace(/^@/,"")}</span>
          <span className={a.reconnect ? "text-amber-300" : "text-emerald-300"}>{a.reconnect ? "Reconnect in Zernio" : "Connected"}</span>
        </li>)}</ul>}
  </div>;
}
