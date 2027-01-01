"use client";

import {Suspense, useEffect, useRef, useState} from "react";
import Link from "next/link";
import {useRouter, useSearchParams} from "next/navigation";
import {useMutation, useQuery, useQueryClient} from "@tanstack/react-query";
import {ArrowLeft, ArrowUpRight, Check, ChevronRight, CircleCheck, CircleHelp, CircleAlert, Film, Instagram,
  Loader2, Music2, RefreshCw, Scissors, Search, Upload, Youtube} from "lucide-react";
import {api, type SocialSource} from "@/lib/api";
import {countPosts, failedFormats, filters, inProgress, platformOrder, playlistInterval, posted, publishing, type Decision, type HistoryState, type Library,
  type LibraryVideo, type Platform} from "@/lib/playlist";
import {formats, type Format} from "@/lib/release";
import {atLimit, networks, slotTime, type Limits} from "@/lib/social";
import {stage} from "@/lib/studioWorkflow";
import {ConnectionsLink} from "@/components/ConnectionsLink";
import StudioMark from "@/components/studio/StudioMark";
import {Publishing} from "@/components/studio/cells/StepSocialCell";
import {PublishingLimits, usePublishingLimits} from "@/components/studio/PublishingLimits";

const icons = {youtube:Youtube, tiktok:Music2, instagram:Instagram};
const color = {youtube:"text-red-400",tiktok:"text-cyan-300",instagram:"text-pink-400"};
const names = {full:"Full",short:"Short"};
const duration = (s:number)=>Math.floor(s/60)+":"+String(s%60).padStart(2,"0");
const watch = (id:string)=>"https://www.youtube.com/watch?v="+id;
const queryKey = ["playlist"];
type Filter = keyof typeof filters;
type Change = {id:string; decision:Decision} | {file:File; clip:string; id:string};
type Actions = {change:(action:Change)=>void; busy:boolean};

function Brand({platform:p}:{platform:Platform}){
  const Icon=icons[p];
  return <span className="inline-flex items-center gap-1.5 font-medium text-zinc-200"><Icon size={16} className={color[p]}/>{networks[p]}</span>;
}

type Capped=Map<string,Limits|undefined>;
function Status({item,platform,format,capped}:{item:LibraryVideo;platform:Platform;format:Format;capped:Capped}){
  const accounts=item.accounts.filter(a=>a.platform===platform);
  const yt=platform==="youtube";
  const done=yt?format==="full"||item.shorts.some(c=>c.method!=="title"):accounts.some(a=>posted(a[format]));
  const check=yt?format==="short" && !!item.shorts.length:accounts.some(a=>["review","unknown","failed"].includes(a[format]));
  const waiting=yt ? format==="short" && item.short_activity==="running" : accounts.some(a=>inProgress(a[format]));
  const failed=accounts.some(a=>a[format]==="failed");
  const locked=!done && !waiting && accounts.length>0 && accounts.every(a=>capped.has(a.id));
  const state=done?"Published":waiting?"In progress":locked?"Limit reached":failed?"Failed · Open to retry":check?"Check match":!yt && !accounts.length?"Connect account":"No match";
  const Icon=done?Check:waiting?Loader2:failed?CircleAlert:check?CircleHelp:null;
  return <span title={networks[platform]+" · "+names[format]+" · "+state}
    className={"inline-flex w-16 items-center justify-center gap-1 rounded-md py-1 text-xs "+
      (done?"bg-emerald-400/10 text-emerald-300":locked?"bg-white/[.03] text-zinc-500":check || waiting?"bg-amber-400/10 text-amber-300":"bg-white/[.04] text-zinc-400")}>
    {Icon && <Icon size={12} className={Icon===Loader2?"animate-spin":""}/>} {names[format]}<span className="sr-only"> {state}</span></span>;
}

function Cover({item}:{item:LibraryVideo}){
  const [failed,fail]=useState(false);
  return <div className="relative grid aspect-video w-[94px] shrink-0 place-items-center overflow-hidden rounded-md bg-surface-3 lg:w-[116px]">
    {failed || item.privacy!=="public"?<Film className="text-zinc-500" size={18}/>:
      <img alt="" className="absolute inset-0 h-full w-full object-cover" loading="lazy" referrerPolicy="no-referrer"
        onError={()=>fail(true)} src={"https://i.ytimg.com/vi/"+item.id+"/mqdefault.jpg"}/>}
    <span className="absolute bottom-1 right-1 rounded bg-black/80 px-1 text-[11px] tabular-nums">{duration(item.duration)}</span>
  </div>;
}

function RetrySummary({item,capped}:{item:LibraryVideo;capped:Capped}){
  const failures=failedFormats(item);
  const waiting=failures.every(f=>capped.has(f.id));
  const labels=platformOrder.flatMap(p=>{
    const parts=failures.filter(f=>f.platform===p).map(f=>names[f.format]);
    return parts.length?[networks[p]+" "+parts.join(" + ")]:[];
  });
  const account=failures[0].id;
  const info=failures.every(f=>f.id===account) && capped.get(account);
  const when=info && (failures.length>1?info.pair_at:info.next_at);
  return <span className={waiting?"text-zinc-400":"text-amber-300"}>{waiting?"Limit reached · ":"Retry "}{labels.join(" · ")}
    {when && " · Retry ~"+slotTime(when)}</span>;
}

function Overview({data,capped}:{data:Library;capped:Capped}){
  const [search,find]=useState("");
  const [filter,set]=useState<Filter>("All songs");
  const items=data.items;
  const rows=items.filter(filters[filter]).filter(r=>[r.title,r.filename,...r.shorts.map(c=>c.title)].join(" ").toLowerCase().includes(search.trim().toLowerCase()));
  const grid="items-center gap-3 px-4 lg:grid-cols-[minmax(0,1fr)_143px_143px_143px] lg:pr-11";
  return <>
    <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
      <a href={"https://www.youtube.com/playlist?list="+data.playlist_id} className="inline-flex items-center gap-2 text-sm font-medium hover:text-accent" target="_blank" rel="noreferrer">
        <Youtube className="text-red-400" size={17}/>{data.title}<span className="text-zinc-400">{items.length}</span><ArrowUpRight size={13}/>
      </a>
      <div className="flex flex-wrap gap-2">
        <label className="relative min-w-0 flex-1 sm:w-56"><Search size={16} className="absolute left-3 top-2.5 text-zinc-500"/>
          <input type="search" aria-label="Search playlist" placeholder="Find a song" value={search} onChange={e=>find(e.target.value)} className="studio-input !bg-surface-1 !pl-9"/></label>
        <select aria-label="Filter playlist" className="studio-input !w-auto" value={filter} onChange={e=>set(e.target.value as Filter)}>
          {(Object.keys(filters) as Filter[]).map(label=><option key={label} value={label}>{label} ({items.filter(filters[label]).length})</option>)}
        </select>
      </div>
    </div>
    <div className="studio-panel divide-y divide-white/[.07] overflow-hidden">
      <div className={grid+" hidden bg-white/[.02] py-3 text-center text-xs text-zinc-400 lg:grid"}>
        <span className="text-left">Song</span>{platformOrder.map(p=><div key={p}><Brand platform={p}/></div>)}
      </div>
      {rows.map(item=><Link className={grid+" group relative grid py-4 hover:bg-white/[.035]"} key={item.id} href={"/social?video="+item.id}>
        <div className="flex min-w-0 items-center gap-3">
          <Cover item={item}/>
          <div className="min-w-0"><h2 className="text-sm font-medium leading-5 group-hover:text-accent">{item.title}</h2>
            <p className="mt-1 text-xs leading-5 text-zinc-400">
              {publishing(item)?"Publishing…":item.short_activity==="rendering"?"Preparing Short…":
              failedFormats(item).length?<RetrySummary item={item} capped={capped}/>:
              countPosts(item)===6?"View posts":!item.url?"Attach full MP4":item.shorts.some(s=>s.method==="title")?
              <span className="text-amber-300">Check Short match</span>:item.shorts.some(s=>!s.local)?"Attach Short or choose a cut":item.has_clip?"Continue publishing":"Choose Short"}
              {!!item.thumbnail_errors?.length && <span className="block text-amber-300">
                YouTube thumbnail{item.thumbnail_errors.length>1?"s":""} failed · {item.thumbnail_errors.map(f=>names[f]).join(" + ")}
              </span>}
            </p>
          </div>
          <ChevronRight size={16} aria-hidden="true" className="ml-auto shrink-0 text-zinc-400 group-hover:text-accent lg:absolute lg:right-4 lg:top-1/2 lg:-translate-y-1/2"/>
        </div>
        {platformOrder.map(p=><div key={p} className="flex items-center justify-between gap-1.5 text-xs lg:justify-center">
          <span className="lg:hidden"><Brand platform={p}/></span>
          <div className="flex gap-1">{formats.map(f=><Status item={item} platform={p} format={f} capped={capped} key={f}/>)}</div>
        </div>)}
      </Link>)}
      {!rows.length && <p className="p-8 text-center text-sm text-zinc-400">No songs match this view.</p>}
    </div>
  </>;
}

const labels:Record<HistoryState,string> = {
  posted:"Marked posted", missing:"To publish", unmatched:"No match found", review:"Possible match",
  processing:"Processing",published:"Published",submitting:"Submitting",uploading:"Uploading",failed:"Failed",unknown:"Check account",
};

function Detail({data,item,change,busy}:{data:Library;item:LibraryVideo}&Actions){
  function picker(label:string,clip=""){
    return <label className="studio-button relative cursor-pointer overflow-hidden focus-within:ring-2 focus-within:ring-accent">
      <Upload size={14}/>{label}<input type="file" accept=".mp4,video/mp4" disabled={busy}
        className="absolute inset-0 h-full w-full cursor-pointer opacity-0" onChange={e=>{
          const file=e.target.files?.[0];
          if(file)change({id:item.id,file,clip});
          e.target.value="";
        }}/></label>;
  }
  return <div className="space-y-5">
    <div className="flex flex-wrap items-center justify-between gap-3">
      <div><Link href="/social" className="inline-flex items-center gap-1 text-xs text-accent"><ArrowLeft size={14}/>{data.title}</Link>
        <h1 className="mt-2 text-xl font-semibold">{item.title}</h1></div>
      <span className="inline-flex items-center gap-2 rounded-full bg-white/5 px-3 py-1.5 text-sm text-zinc-300"><CircleCheck size={16} className="text-emerald-300"/>{countPosts(item)} of 6 posted</span>
    </div>
    {!!item.assembly && !!item.url && !!item.project_id && <Publishing key={item.assembly} active assembly={item.assembly}
      url={item.url} library={{item,channelId:data.channel_id,playlistId:data.playlist_id}} scenes={[]}
      project={{id:item.project_id,name:item.title,aspect_ratio:"16:9",created_at:item.source_created_at??item.id,updated_at:data.updated}}/>}
    <details className="studio-panel px-4 text-[13px]" open={!item.url || item.shorts.some(c=>!c.local || c.method==="title") || item.accounts.some(a=>a.full==="review"||a.short==="review")}>
      <summary className="cursor-pointer py-3 font-medium text-zinc-300 hover:text-accent">Files and posting history</summary>
      <section className="divide-y divide-white/10 border-t border-white/10">
      <div className="flex flex-wrap items-center justify-between gap-3 py-4">
        <div className="flex items-center gap-3"><Cover item={item}/><div>
          <a target="_blank" rel="noreferrer" className="inline-flex items-center gap-2 hover:text-accent" href={watch(item.id)}>
            <Youtube size={16} className="text-red-400"/>Full video · {item.privacy}<ArrowUpRight size={13}/></a>
          <p className="mt-1 text-xs text-zinc-400">{item.source || item.filename || "No local file"}</p>
        </div></div>
        {!item.url && <div className="flex flex-wrap items-center gap-3">
          <a className="studio-button" href={"https://studio.youtube.com/video/"+item.id+"/edit"} target="_blank" rel="noreferrer">YouTube Studio <ArrowUpRight size={14}/></a>
          {picker("Attach full MP4")}</div>}
      </div>
      {item.shorts.map(s=><div key={s.id} className="flex flex-wrap items-center justify-between gap-2 py-3">
        <div><a target="_blank" rel="noreferrer" className="inline-flex items-center gap-2 hover:text-accent" href={"https://www.youtube.com/shorts/"+s.id}>
          <Scissors size={15}/>Short · {s.title} · {duration(s.duration)}<ArrowUpRight size={13}/></a>
          <p className="mt-1 text-xs text-zinc-400">{s.method==="title"?"Matched by title only. Is this the same song?":s.local?"Local copy available":s.method==="link"?"Linked to the full video in its description.":"Linked YouTube Short"}</p>
        </div>
        {s.method==="title"?<div className="flex flex-wrap gap-2">
          <button className="studio-button" disabled={busy} onClick={()=>change({id:s.id,decision:{slot:"pair",value:"full"}})}>Separate video</button>
          <button className="studio-primary" disabled={busy} onClick={()=>change({id:s.id,decision:{slot:"pair",value:item.id}})}>Confirm match</button>
        </div>:!s.local && item.url && picker("Attach Short MP4",s.id)}
      </div>)}
      {!item.url?<p className="py-3 text-xs leading-5 text-zinc-400">Attach your original MP4 or a copy downloaded from YouTube Studio to preview, trim and publish. Studio checks the length and audio. Up to 1 GB per file.</p>
        :!item.shorts.length && <div className="flex flex-wrap items-center justify-between gap-2 py-3">
          <span className="text-zinc-400">Choose a cut above or attach your own portrait or square clip.</span>{picker("Attach a Short","new")}</div>}
      <details className="py-3" open={!item.url || item.accounts.some(a=>a.full==="review"||a.short==="review")}>
        <summary className="cursor-pointer text-xs font-medium text-accent">Check existing posts · Mark anything you already published</summary>
        <div className="mt-3 grid gap-2 sm:grid-cols-2">{item.accounts.map(a=>
          <div key={a.id} className="space-y-2 rounded-lg bg-surface p-3 text-xs">
            <div className="flex flex-wrap items-center gap-2"><Brand platform={a.platform}/><span className="text-zinc-400">@{a.username.replace(/^@/,"")}</span>
              {a.candidate && <a className="text-accent" target="_blank" rel="noreferrer" href={a.candidate}>Check possible match ↗</a>}</div>
            {formats.map(slot=>{
              const status=a[slot];
              const manual=["posted","missing"].includes(status);
              return <div className="flex flex-wrap items-center justify-between gap-2" key={slot}>
                <span className={posted(status)?"text-emerald-300":"text-zinc-400"}>{names[slot]} · {labels[status]}</span>
                {["posted","missing","review","unmatched","unknown","failed"].includes(status) &&
                  <select className="studio-input !h-8 !w-auto !text-xs" aria-label={a.username+" "+names[slot]+" history"}
                    disabled={busy} value={manual?status:"reset"} onChange={e=>change({id:item.id,decision:{slot,account_id:a.id,value:e.target.value}})}>
                    <option value="reset">Use history</option><option value="posted">Already posted</option><option value="missing">To publish</option>
                  </select>}
              </div>;
            })}
          </div>)}</div>
        {!item.accounts.length && <Link href="/connections#zernio" className="text-accent">Check Zernio accounts ↗</Link>}
      </details>
    </section>
    </details>
  </div>;
}

function PlaylistPage(){
  const router=useRouter();
  const params=useSearchParams();
  const video=params.get("video");
  const sourceId=params.get("source");
  const sources=useQuery({queryKey:["social-sources"],queryFn:api.social.sources,retry:false,staleTime:15000});
  const files=sources.data?.files??[];
  const source=files.find(s=>s.standalone && String(s.id)===sourceId);
  const qc=useQueryClient();
  const library=useQuery({queryKey,queryFn:api.library.get,retry:false,staleTime:0,
    refetchInterval:q=>playlistInterval(q.state.data,!!video),refetchIntervalInBackground:true,
    refetchOnWindowFocus:"always"});
  const data=library.data;
  const item=data?.items.find(i=>i.id===(video||source?.video_id));
  function choose(file:SocialSource){
    const imported=file.video_id && data?.items.some(i=>i.id===file.video_id);
    router.push(imported?"/social?video="+file.video_id:file.standalone?"/social?source="+file.id:"/projects/"+file.project_id+"?step="+stage.social);
  }
  const open=useMutation({mutationFn:(file:File)=>api.social.open(sources.data!.media_origin,file),retry:false,
    onSuccess:async result=>{
      const refreshed=await sources.refetch();
      const existing=refreshed.data?.files.find(s=>s.id===result.id);
      if(existing)choose(existing);
      else if(result.video_id)router.push("/social?video="+encodeURIComponent(result.video_id));
      else router.push("/social?source="+result.id);
    }});

  const save=useMutation({mutationFn:async(action:Change|"refresh")=>{
    await qc.cancelQueries({queryKey});
    if(action==="refresh")return api.library.refresh();
    if("decision" in action)return api.library.decide(action.id,action.decision);
    return api.library.attach(data!.media_origin,action.id,action.file,action.clip);
  },onSuccess:async updated=>{
    qc.setQueryData(queryKey,updated);
    await qc.invalidateQueries({queryKey:["social-sources"]});
    if(item?.assembly)await qc.invalidateQueries({queryKey:["youtube-shorts",item.assembly]});
  }});
  const busy=open.isPending || save.isPending;
  const home=!video && !sourceId;
  const limits=usePublishingLimits(home);
  const capped:Capped=new Map(limits.uploads.filter(l=>atLimit(l.query.data)).map(l=>[l.account.id,l.query.data]));
  const wasInDetail=useRef(!home);
  useEffect(()=>{
    // Returning to the list can reuse the same page and its idle polling timer.
    if(home && wasInDetail.current) void qc.invalidateQueries({queryKey});
    wasInDetail.current=!home;
  },[home,qc]);
  const problem=open.error||save.error||(sourceId||home?sources.error:null)||(video?library.error:null);
  return <div className="min-h-screen">
    <header className="border-b border-white/10 bg-surface-1">
      <div className="workspace flex flex-wrap items-center justify-between gap-3 py-4">
        <Link href="/projects" className="flex items-center gap-2.5 font-semibold tracking-tight"><StudioMark/>Music Video Studio</Link>
        <div className="flex flex-wrap gap-2">
          <Link className="studio-button" href="/projects"><ArrowLeft size={14}/>Projects</Link><ConnectionsLink/>
        </div>
      </div>
    </header>
    <main className="workspace space-y-5 pb-14 pt-6">
      {home && <div className="flex flex-wrap items-center justify-between gap-4">
        <div><h1 className="text-2xl font-semibold tracking-tight">Social Media</h1>
          <p className="mt-1 text-sm text-zinc-400">Choose a video, cut a Short and publish both versions.</p>
        </div>
        <div className="flex w-full min-w-0 items-stretch gap-2 sm:w-auto">
          {files.length>0 && <select aria-label="Open a local video or project export" className="studio-input min-w-0 flex-1 truncate sm:!w-64 sm:flex-none" disabled={busy || library.isPending} value=""
            onChange={e=>{const file=files.find(f=>String(f.id)===e.target.value);if(file)choose(file);}}>
            <option value="" disabled>Saved videos &amp; exports</option>
            {[true,false].map(local=>{
              const list=files.filter(f=>f.standalone===local);
              return list.length?<optgroup key={String(local)} label={local?"Opened MP4s":"Project exports"}>
                {list.map(f=><option key={f.id} value={f.id}>{f.title} · {new Date(f.created).toLocaleDateString()}</option>)}
              </optgroup>:null;
            })}
          </select>}
          <label className="studio-primary relative shrink-0 cursor-pointer overflow-hidden focus-within:ring-2 focus-within:ring-accent" title="Open a local MP4 with sound, up to 1 GB">
            {open.isPending?<Loader2 size={16} className="animate-spin"/>:<Upload size={16}/>}{open.isPending?"Opening…":"Open MP4"}
            <input type="file" accept=".mp4,video/mp4" disabled={busy || !sources.data} className="absolute inset-0 h-full w-full cursor-pointer opacity-0"
              onChange={e=>{const file=e.target.files?.[0];if(file)open.mutate(file);e.target.value="";}}/>
          </label>
        </div>
      </div>}
      {home && <PublishingLimits limits={limits}/>}
      {problem && <p role="alert" className="text-sm text-amber-300">{problem.message}</p>}
      {((library.isPending && !sourceId) || (sourceId && sources.isPending) || save.isPending) && <p role="status" className="flex items-center gap-2 text-sm text-zinc-300"><Loader2 size={16} className="animate-spin"/>
        {save.variables==="refresh"?"Checking YouTube and Zernio…":save.isPending?"Updating local files and history…":"Opening library…"}</p>}
      {item && data ? <Detail key={item.id} data={data} item={item} busy={busy} change={save.mutate}/>:
        source ? <div className="space-y-5">
          <div><Link href="/social" className="inline-flex items-center gap-1 text-xs text-accent"><ArrowLeft size={14}/>Social Media</Link>
            <h1 className="mt-2 text-xl font-semibold">{source.title}</h1></div>
          <Publishing key={source.id} active assembly={source.id} url={source.url} scenes={[]}
            project={{id:source.project_id,name:source.title,aspect_ratio:"16:9",created_at:source.created,updated_at:source.created}}/>
        </div> : !home ? !library.isPending && !sources.isPending && <div className="studio-panel space-y-3 p-5 text-sm">
          <p>This video is unavailable. Check your channel or open the original MP4.</p>
          <Link className="studio-button" href="/social"><ArrowLeft size={14}/>Choose another video</Link>
        </div> : !library.isPending && <>
          {data?<Overview data={data} capped={capped}/>:<p className="text-sm text-zinc-400">{library.error?.message || "Import your AI Music videos playlist to find existing Shorts and see which posts are missing."}</p>}
          <div className="flex flex-wrap items-center justify-between gap-3 text-xs text-zinc-400">
            {data && <span>Playlist imported {new Date(data.updated).toLocaleString()} · Upload status updates automatically. Older posts may be missing.</span>}
            {library.error && <Link href="/connections#youtube" className="text-accent">Check YouTube connection ↗</Link>}
            <button disabled={busy} className="studio-button" onClick={()=>save.mutate("refresh")}>
              <RefreshCw size={14} className={save.isPending?"animate-spin":""}/>{data?"Refresh playlist":"Import playlist"}</button>
          </div>
        </>}
    </main>
  </div>;
}

export default function SocialPage(){
  return <Suspense fallback={<p>Loading library…</p>}><PlaylistPage/></Suspense>;
}
