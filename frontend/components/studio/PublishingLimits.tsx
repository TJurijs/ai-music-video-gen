"use client";

import {useQueries, useQuery} from "@tanstack/react-query";
import {Instagram, Music2, RefreshCw, Youtube} from "lucide-react";
import {api, type ThumbnailLimit} from "@/lib/api";
import {atLimit, limitText, nextSlots, networks, slotTime, type Account} from "@/lib/social";
import {useAccounts} from "./ZernioAccounts";

function limitQuery(account?:Account, active=true) {
  return {
    queryKey:["zernio","limits",account?.id,account?.platform],
    queryFn:()=>api.social.limits(account!.id,account!.platform),
    enabled:active && !!account && !account.reconnect, retry:false, staleTime:30000,
    refetchInterval:60000, refetchOnWindowFocus:"always" as const,
  };
}

export function useLimits(account?:Account, active=true) {
  return useQuery(limitQuery(account,active));
}

export function useThumbnailLimit(channel?:string,active=true) {
  return useQuery({
    queryKey:["youtube-thumbnail-limit",channel], queryFn:()=>api.connections.thumbnailLimit(channel!),
    enabled:!!channel && active, retry:false, staleTime:10000, refetchOnWindowFocus:"always",
    refetchInterval:30000,
  });
}

export function retryHint(limit:ThumbnailLimit) {
  const label=limit.source==="retry_after"?"Retry after":limit.source==="daily_quota"?"Daily quota resets":"Estimated retry";
  return label+" "+slotTime(limit.retry_at);
}

export function Remaining({query}:{query:ReturnType<typeof useLimits>}) {
  const info=query.data;
  const times=info && nextSlots(info);
  return <div className="text-xs leading-5 text-zinc-400">
    <div className="flex flex-wrap items-center gap-x-1.5">
      {query.isError ? <span className="text-amber-300">Limits unavailable</span> : info ?
        <><span className={atLimit(info)?"font-medium text-amber-300":"font-medium text-zinc-200"}>{limitText(info)}</span>
          <span>· {info.window==="day"?"UTC day":"rolling 24h"}</span></> :
        <span>Checking limits…</span>}
      {query.isError && <button type="button" className="text-accent hover:underline" disabled={query.isFetching}
        onClick={()=>query.refetch()}>Check again</button>}
    </div>
    {!query.isError && times && <div>{times}</div>}
    {!query.isError && info && !info.allowed && info.remaining!==0 && <div>Publishing restricted</div>}
  </div>;
}

function AccountLimit({account,showName,query}:{account:Account;showName:boolean;query:ReturnType<typeof useLimits>}) {
  const info=query.data;
  const tiktok=account.platform==="tiktok";
  const limited=atLimit(info);
  const timing=info && nextSlots(info);
  return <div className="min-w-0 space-y-1 px-4 py-3">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <span className="inline-flex min-w-0 items-center gap-2 text-sm font-medium">
        {tiktok?<Music2 size={16} className="shrink-0 text-cyan-300"/>:<Instagram size={16} className="shrink-0 text-pink-400"/>}
        <span className="truncate">{networks[account.platform]}{showName && " @"+account.username.replace(/^@/,"")}</span>
      </span>
      <span className={"text-[13px] font-medium tabular-nums "+(query.isError || limited?"text-amber-300":info?"text-emerald-300":"text-zinc-400")}>
        {query.isError?"Unavailable":info?limitText(info):"Checking…"}
      </span>
    </div>
    <p className="text-xs leading-5 tabular-nums text-zinc-400">
      {query.isError?"Refresh to check this account.":!info?"Checking upload limits…":timing ||
        (!info.allowed && info.remaining!==0?"Publishing restricted":(limited?"Limit reached · ":"")+
          (info.window==="day"?"Resets at midnight UTC":"Rolling 24 hours"))}
    </p>
  </div>;
}

export function usePublishingLimits(active:boolean){
  const {data}=useQuery({queryKey:["connections"],queryFn:api.connections.status,staleTime:30000,enabled:active});
  const {accounts,enabled}=useAccounts(data?.providers.zernio?.source,active);
  const visible=active && enabled ? (accounts.data??[]).filter(a=>!a.reconnect && (a.platform!=="tiktok" || data?.tiktok_paused===false)) : [];
  const queries=useQueries({queries:visible.map(a=>limitQuery(a))});
  const thumbnails=useThumbnailLimit(data?.youtube.channel?.id,active);
  return {uploads:visible.map((account,i)=>({account,query:queries[i]})),thumbnails};
}

export function PublishingLimits({limits}:{limits:ReturnType<typeof usePublishingLimits>}){
  const {uploads,thumbnails}=limits;
  const limit=thumbnails.data;
  if(!uploads.length && !limit)return null;
  const queries=[...uploads.map(u=>u.query),...(thumbnails.isEnabled?[thumbnails]:[])];
  const busy=queries.some(q=>q.isFetching);
  return <section aria-label="Remaining uploads" className="studio-panel overflow-hidden">
    <header className="flex items-center justify-between gap-3 border-b border-white/[.07] bg-white/[.02] px-4 py-2">
      <h2 className="text-[13px] font-medium text-zinc-200">Publishing limits</h2>
      <button type="button" onClick={()=>queries.forEach(q=>void q.refetch())} disabled={busy}
        aria-label="Refresh publishing limits" className="inline-flex items-center gap-1.5 py-0.5 text-xs text-zinc-400 hover:text-accent disabled:opacity-70">
        <RefreshCw size={13} className={busy?"animate-spin":""}/>Refresh
      </button>
    </header>
    <div className="grid gap-px bg-white/[.07] [grid-template-columns:repeat(auto-fit,minmax(min(100%,17rem),1fr))] [&>*]:bg-surface-1">
      {limit && <div className="min-w-0 space-y-1 px-4 py-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span className="inline-flex items-center gap-2 text-sm font-medium"><Youtube size={16} className="text-red-400"/>YouTube thumbnails</span>
          <span className="text-[13px] font-medium text-amber-300">Limited</span>
        </div>
        <p className="text-xs leading-5 tabular-nums text-zinc-400">{retryHint(limit)}</p>
      </div>}
      {uploads.map(({account:a,query})=><AccountLimit key={a.id} account={a} query={query}
        showName={uploads.filter(b=>b.account.platform===a.platform).length>1}/>)}
    </div>
  </section>;
}
