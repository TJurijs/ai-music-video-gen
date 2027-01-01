"use client";
import {useEffect, useMemo, useRef, useState} from "react";
import Link from "next/link";
import {useMutation, useQuery, useQueryClient} from "@tanstack/react-query";
import {ArrowRight, ArrowUpRight, CheckCircle2, Download, Film, Instagram, Loader2, Music2, Scissors, Smartphone, Youtube} from "lucide-react";
import {api} from "@/lib/api";
import type {LibraryRelease} from "@/lib/playlist";
import type {Project, Scene, Song} from "@/lib/types";
import {releaseCut} from "@/lib/release";
import {suggestedHashtags} from "@/lib/hashtags";
import {useVideoHashtags} from "./VideoHashtags";
import {clockMs, releaseTitle} from "@/lib/youtubeShorts";
import {youtubeLyrics, youtubeTags} from "@/lib/youtubeDefaults";
import {initialCaption, networks, onProfile, type Network} from "@/lib/social";
import {useAccounts} from "../ZernioAccounts";
import YouTubePanel from "./YouTubePanel";
import YouTubeShorts from "./YouTubeShorts";
import ZernioPanel, {PostReceipt} from "./ZernioPanel";
import ReleasePanel from "./ReleasePanel";
import {useThumbnail, YouTubeThumbnail} from "./YouTubeThumbnails";

type Props = {
  project: Project; song?: Song; scenes: Scene[]; active: boolean;
  status?: string; ready: boolean; assembly?: number; url?: string | null;
  canAssemble: boolean; canGenerate: boolean; onAssembly: () => void; refresh: () => void;
};

const platforms = [
  ["youtube", Youtube, "text-red-400"], ["tiktok", Music2, "text-cyan-300"], ["instagram", Instagram, "text-pink-400"],
] as const;

export default function StepSocialCell(props: Props) {
  const {active, ready, status, assembly, url, canGenerate, canAssemble, onAssembly, refresh} = props;
  if (!status || status === "running") return <p role="status" className="flex items-center gap-2 text-sm text-zinc-300">
    <Loader2 className="animate-spin text-accent" size={16}/>{status ? "Assembling your video…" : "Checking your video…"}</p>;
  if (!ready || !assembly || !url) return <div className="studio-panel space-y-5 p-6">
    <div className="flex items-center gap-3">{platforms.map(([network, Icon, color]) => <Icon key={network} className={color} size={22}/>)}</div>
    <div><h3 className="font-semibold">{status === "error" ? "Could not check the export" : "Start with a complete video"}</h3>
      <p className="mt-1 text-sm text-zinc-400">After assembly, share the full video or choose a short clip for YouTube, TikTok and Instagram.</p></div>
    <div className="flex flex-wrap gap-3">
      {status === "error" ? <button className="studio-primary" onClick={refresh}>Retry</button> :
        canGenerate && <button className="studio-primary" onClick={onAssembly}>{canAssemble ? "Open Assembly" : "Finish scenes"}<ArrowRight size={14}/></button>}
      <Link href="/social" className="studio-button">Open another video</Link>
      <Link href="/connections#youtube" target="_blank" className="studio-button">Connect YouTube <ArrowUpRight size={13}/></Link>
      <Link href="/connections#zernio" target="_blank" className="studio-button">Set up Zernio <ArrowUpRight size={13}/></Link>
    </div>
  </div>;
  return <Publishing key={assembly} project={props.project} scenes={props.scenes} song={props.song}
    active={active} assembly={assembly} url={url + (url.includes("?") ? "&" : "?") + "assembly=" + assembly}/>;
}

export function Publishing({assembly, project, song, scenes, active, url, library}: Pick<Props,"project" | "song" | "scenes" | "active"> & {assembly: number; url: string; library?:LibraryRelease}) {
  const qc = useQueryClient();
  const player = useRef<HTMLVideoElement>(null);
  const preview = useRef<HTMLVideoElement>(null);
  const thumbnail = useThumbnail([project.id,project.created_at,assembly].join("/"));
  const [together, setTogether] = useState(true);
  const [platform, choose] = useState<"youtube" | Network>("youtube");
  const [short, setShort] = useState(false);
  const [selected, select] = useState("");
  const [captions, setCaptions] = useState<Record<string, string>>({});
  const [loaded, setLoaded] = useState("");
  const [failed, setFailed] = useState("");
  const [duration, setDuration] = useState(0);
  const connection = useQuery({queryKey: ["connections"], queryFn: api.connections.status, enabled: active, refetchOnWindowFocus: "always"});
  const yt = connection.data?.youtube;
  const paused = connection.data?.tiktok_paused ?? true;
  const {enabled, accounts} = useAccounts(connection.data?.providers.zernio?.source, active);
  const upload = useQuery({queryKey: ["youtube-upload", assembly], queryFn: () => api.connections.uploadStatus(assembly),
    refetchInterval: q => q.state.data?.status === "running" ? 1500 : false});
  const parent = upload.data;
  const [titleEdit, setTitle] = useState<string>();
  const liveTitle = useQuery({queryKey:["youtube-video-title",assembly,parent?.video_id],
    queryFn:()=>api.connections.videoTitle(assembly), retry:false, staleTime:300000, refetchOnWindowFocus:false,
    enabled:active && !yt?.issue && !!parent?.video_id && parent.channel_id===yt?.channel?.id});
  const title = titleEdit ?? releaseTitle(library?.item.title || liveTitle.data?.title, parent?.title, project.name);
  const clips = useQuery({queryKey: ["youtube-shorts", assembly], queryFn: () => api.connections.shorts(assembly),
    enabled: active, refetchInterval: q => q.state.data?.some(s => s.status === "running" || s.status === "rendering") ? 1800 :
      q.state.data?.some(s=>s.thumbnail_pending) ? 5000 : false});
  const {cuts,clip:chosen,missing} = releaseCut(clips.data??[],selected,!!library);
  const shortThumbnail=useThumbnail(chosen?"short/"+assembly+"/"+chosen.id:"");
  // Keep the preview stable if another tab prepares a different Short.
  useEffect(()=>{
    if(!selected && chosen)select(chosen.id);
  },[selected,chosen]);
  const clip = short ? chosen : undefined;
  const source = short ? clip?.id : "full";
  const social = useQuery({queryKey: ["social", assembly], queryFn: () => api.social.status(assembly),
    enabled: active, retry: false, refetchOnWindowFocus: "always",
    refetchInterval: q => q.state.data?.videos.some(v => v.status === "rendering") ||
      q.state.data?.posts.some(p => ["uploading","submitting"].includes(p.status)) ? 2000 :
      q.state.data?.posts.some(p=>p.status==="processing") ? 4000 : false});
  const prepare = useMutation({mutationFn: (id: string) => api.social.prepare(assembly, id), retry: false,
    onSettled: () => qc.invalidateQueries({queryKey: ["social", assembly]})});
  const video = social.data?.videos.find(v => v.source === source);
  const posts = social.data?.posts ?? [];
  const archived = clips.data?.filter(s=>s.status==="removed")??[];
  const currentPosts = posts.filter(p => p.video_id === video?.id);
  const forSocial = platform !== "youtube";
  const preparing = video?.status === "rendering" || prepare.isPending;
  const socialUrl = forSocial ? video?.url : null;
  const src = socialUrl || (short ? clip?.url : null);
  const label = short ? "Short clip" : "Full video";
  const lyrics = youtubeLyrics(song, scenes);
  const tags = youtubeTags(project, song, scenes, lyrics);
  const suggestions = useMemo(()=>suggestedHashtags(title, song?.artist, tags, {
    ...liveTitle.data, details:[project.description,project.story_seed,project.style].filter(Boolean).join("\n"),
  }),[title,song?.artist,tags,liveTitle.data,project.description,project.story_seed,project.style]);
  const hashtags = useVideoHashtags(project.id,assembly,suggestions);
  const checkingTitle = liveTitle.isLoading && (titleEdit===undefined || !hashtags.manual);
  const seconds = short && clip ? clip.end_ms - clip.start_ms : duration;
  const format = socialUrl ? (short ? "9:16" : "Original framing") : clip?.aspect_ratio ?? project.aspect_ratio;
  useEffect(() => {
    player.current?.pause();
    preview.current?.pause();
  }, [platform, short, active, src, together]);
  const readyLabel = (network: Network) => {
    if(network==="tiktok" && paused)return "Paused";
    const count = accounts.data?.filter(a => a.platform === network && !a.reconnect).length;
    return !enabled ? "Add Zernio key" : accounts.isError ? "Check connection" :
      accounts.isPending ? "Checking…" : count ? count + (count === 1 ? " account" : " accounts") : "Connect account";
  };
  return <div className="space-y-4">
    {!library && !together && <button className="studio-button" type="button" onClick={()=>setTogether(true)}>Back to all platforms</button>}
    {parent?.video_id && !parent.title && !library && !liveTitle.data && !checkingTitle && titleEdit===undefined &&
      <p className="text-xs text-amber-300">YouTube title unavailable. Using the project name.{" "}
        {liveTitle.isError && <button type="button" className="underline" onClick={()=>liveTitle.refetch()}>Retry</button>}</p>}
    <div hidden={!together}>
      <ReleasePanel assembly={assembly} library={library} tiktokPaused={paused} title={title} setTitle={setTitle} song={song} scenes={scenes} active={active && together} url={url}
        missingCut={missing} cuts={cuts} rows={clips.data??[]} clip={chosen} select={select} parent={parent} yt={yt} enabled={enabled}
        accounts={accounts.data??[]} loading={checkingTitle || connection.isPending || clips.isPending || social.isPending || upload.isPending || enabled && accounts.isPending}
        accountError={accounts.error?.message} videos={social.data?.videos??[]} posts={posts} lyrics={lyrics} tags={tags}
        hashtags={hashtags} thumbnail={thumbnail} shortThumbnail={shortThumbnail} error={(connection.error || clips.error || social.error || upload.error)?.message}/>
      {missing && !clips.isFetching && !clips.data?.some(r=>r.status==="rendering") && cuts.length>0 &&
        <button type="button" className="studio-button mt-3" onClick={()=>select(cuts[0].id)}>Use previous Short</button>}
      {!library && <div className="mt-4 flex flex-wrap items-center gap-5 text-xs text-zinc-400">
        <button type="button" className="hover:text-accent" onClick={()=>setTogether(false)}>Individual posts</button>
        <Link href="/social" className="hover:text-accent">Choose another video</Link>
      </div>}
    </div>
    {!library && !together && <div className="space-y-4">
    <div role="group" aria-label="Publishing platform" className="grid grid-cols-3 gap-2 sm:gap-3">
      {platforms.map(([id, Icon, color]) => {
        const sent = id === "youtube" ? (short ? clip?.video_id : parent?.video_id) : currentPosts.some(p => p.platform === id && p.status === "published");
        const subtitle = id === "youtube" ? yt?.channel?.name ?? "Connect channel" : readyLabel(id);
        return <button type="button" key={id} aria-pressed={id === platform} onClick={() => choose(id)}
          className="studio-panel flex min-w-0 flex-col items-center gap-2 px-2 py-3 text-left hover:border-white/25 aria-pressed:border-accent/70 aria-pressed:bg-accent/[0.06] sm:flex-row sm:gap-3 sm:p-4">
          <Icon size={22} className={color + " shrink-0"}/>
          <span className="min-w-0 max-w-full text-center sm:text-left">
            <span className="block text-sm font-semibold">{networks[id]}</span>
            <span className="mt-0.5 block truncate text-xs text-zinc-400">{subtitle}</span>
          </span>
          {sent && <CheckCircle2 className="shrink-0 text-emerald-300 sm:ml-auto" size={16} aria-label="Published"/>}
        </button>;
      })}
    </div>
    {social.isError && <p className="text-sm text-amber-300" role="alert">{social.error.message} <button className="underline" onClick={() => social.refetch()}>Refresh</button></p>}
    <div className="grid min-w-0 items-start gap-4 lg:grid-cols-[minmax(0,1.35fr)_minmax(360px,1fr)]">
      <div className="min-w-0 space-y-3">
        <section className="studio-panel overflow-hidden">
          <div className="flex flex-wrap items-center justify-between gap-3 p-3">
            <div className="inline-flex gap-1 rounded-lg bg-surface p-1" role="group" aria-label="Video version">
              {([["Full video", Film],["Short clip", Scissors]] as const).map(([text,Icon],i) =>
                <button type="button" key={text} aria-pressed={short === !!i} onClick={() => {setShort(!!i); prepare.reset();}}
                  className="flex items-center gap-2 rounded-md px-3 py-2 text-xs font-medium text-zinc-400 aria-pressed:bg-surface-3 aria-pressed:text-accent">
                  <Icon size={14}/>{text}</button>)}
            </div>
            <span className="text-xs tabular-nums text-zinc-400">{short && !clip ? "Full video source" : socialUrl ? "Social preview" : "Original"}
              {seconds > 0 && " · " + clockMs(seconds)} · {format}</span>
          </div>
          {short && cuts.length > 0 && <div className="px-3 pb-3">
            <select className="studio-input" aria-label="Saved clip" value={clip?.id} onChange={e => {select(e.target.value);prepare.reset();}}>
              {cuts.map((c,i) => <option value={c.id} key={c.id}>{c.title || "Clip " + (cuts.length-i)} · {clockMs(c.start_ms)} – {clockMs(c.end_ms)} · {c.aspect_ratio}{c.video_id ? " · YouTube" : ""}</option>)}
            </select>
          </div>}
          <video ref={player} src={url} controls playsInline preload="metadata" aria-label="Full video with audio"
            className={(src ? "hidden " : "block ") + "max-h-[55vh] w-full bg-black"}
            onLoadedMetadata={e => setDuration(Math.round(e.currentTarget.duration * 1000))} onError={() => setFailed(url)}/>
          {src && <video ref={preview} src={src} key={src} controls playsInline aria-label="Selected preview with audio"
            className="block max-h-[55vh] w-full bg-black" onLoadedData={() => {setLoaded(src);setFailed("");}} onError={() => setFailed(src)}/>}
          {failed === (src || url) && <p className="p-3 text-xs text-amber-300">Could not load the video. Check the export in Assembly.</p>}
          {forSocial && source && <div className="flex flex-wrap items-center justify-between gap-3 p-3 text-xs text-zinc-400">
            {socialUrl ? <><span>{video!.width} × {video!.height} · {(video!.size/1000000).toFixed(1)} MB · Ready for both platforms</span>
              <a className="studio-button" download href={new URL(socialUrl,window.location.href).pathname}><Download size={14}/>Download</a></>
              : preparing ? <span className="flex items-center gap-2" role="status"><Loader2 className="animate-spin text-accent" size={16}/>Preparing preview on this computer…</span> : <>
                <p className="min-w-48 flex-1 leading-5">{short ? "Fit the Short into 9:16 with a blurred background if needed." : "Keep the original framing for TikTok and Instagram."}</p>
                <button className="studio-button !text-accent" disabled={social.isPending || social.isError}
                  onClick={() => prepare.mutate(source)}><Smartphone size={15}/>Prepare preview</button>
              </>}
            {(video?.message || prepare.isError) && <p className="w-full text-amber-300" role="alert">{video?.message || prepare.error?.message}</p>}
          </div>}
        </section>
        {forSocial && !!source && <YouTubeThumbnail key={source} state={short?shortThumbnail:thumbnail}
          format={short?"short":"full"} scenes={short?[]:scenes} player={src?preview:player}/>}
        {short && <YouTubeShorts assembly={assembly} thumbnail={shortThumbnail} parent={forSocial ? null : parent} localOnly={forSocial} player={player} videoTitle={title} checkingTitle={checkingTitle} scenes={scenes}
          selected={clip?.id} hashtags={hashtags} youtube={yt} onOpen={() => preview.current?.pause()} onPrepared={select}/>}
      </div>
      <div className="min-w-0 space-y-3">
        <div hidden={forSocial || short}>
          <YouTubePanel assembly={assembly} hashtags={hashtags} title={title} setTitle={setTitle} lyrics={lyrics} scenes={scenes} player={player} thumbnail={thumbnail}/>
        </div>
        {!forSocial && short && <div className="studio-panel space-y-3 p-4 text-[13px]">
          <h3 className="flex items-center gap-2 font-semibold"><Youtube size={18} className="text-red-400"/>YouTube Short</h3>
          {parent?.video_id ? <><p className="leading-5 text-zinc-300">{clip?.video_id ? "This Short is on YouTube. Choose TikTok or Instagram to reuse it, or create another Short below the player." : "Review the crop, title and playlist in the Short editor before uploading."}</p>
            <div className="rounded-lg bg-surface p-3 text-xs text-zinc-400">Full video · {liveTitle.data?.title || parent.title || project.name}</div></> :
            <><p className="text-zinc-300">Publish the full video first so viewers can find it on your channel. You can already prepare a clip for the other channels.</p>
            <button type="button" className="studio-button" onClick={() => setShort(false)}>Open full video <ArrowRight size={14}/></button></>}
        </div>}
        {platform==="tiktok" && paused ? <div className="studio-panel p-4 text-sm">TikTok publishing is paused. <Link className="text-accent" href="/connections#zernio">Open Connections</Link></div> :
        forSocial && source && <ZernioPanel key={platform + source} platform={platform} format={short?"short":"full"} assembly={assembly} video={video} label={label}
          hashtags={hashtags} thumbnail={short?shortThumbnail:thumbnail} caption={account=>initialCaption(title, short, onProfile(posts,account,social.data?.videos.find(v=>v.source==="full")), [])}
          drafts={captions} draftKey={platform + "/" + source}
          onEdit={(key, text) => setCaptions(current => ({...current, [key]: text}))}
          accounts={(accounts.data ?? []).filter(a => a.platform === platform)}
          loading={accounts.isPending} enabled={enabled} error={accounts.error?.message} refresh={() => accounts.refetch()}
          posts={currentPosts} playable={!checkingTitle && !!socialUrl && loaded === socialUrl && failed !== socialUrl && !social.isError}/>}
        {forSocial && short && !clip && <div className="studio-panel space-y-3 p-4 text-[13px]">
          <h3 className="font-semibold">Short clip for {networks[platform]}</h3>
          <p className="leading-5 text-zinc-300">Choose Create Short under the player, trim your clip and prepare a preview. You can reuse the same cut on all three platforms.</p>
          {!enabled && <Link className="studio-button" href="/connections#zernio" target="_blank">Add Zernio key <ArrowUpRight size={14}/></Link>}
        </div>}
      </div>
    </div>
    </div>
    }
    {(posts.length > 0 || archived.length>0) && <details className="studio-panel space-y-3 p-4"
      open={posts.some(p=>["unknown","processing","uploading","submitting"].includes(p.status))}>
      <summary className="cursor-pointer text-xs font-medium text-zinc-300">Publishing history
        {posts.some(p=>p.status==="failed") && <span className="ml-2 text-amber-300">Check failed posts</span>}</summary>
      {archived.map(c=><div key={c.id} className="flex flex-wrap items-center gap-2 rounded-lg border border-white/10 bg-surface p-3 text-xs">
        <strong>Removed</strong> · YouTube Short · {c.title || c.removed_video_id}
        {c.url && <a className="ml-auto text-accent" href={c.url} target="_blank" rel="noreferrer">View local copy ↗</a>}
      </div>)}
      {posts.map(post => {
        const item = social.data?.videos.find(v => v.id === post.video_id);
        const cut = clips.data?.find(c => c.id === item?.source);
        return <div key={post.id} className="space-y-1">
          <p className="text-xs text-zinc-400">{cut?.imported ? "Short · "+cut.title : cut ? "Short · " + clockMs(cut.start_ms) + " – " + clockMs(cut.end_ms) : "Full video"}</p>
          <PostReceipt assembly={assembly} post={post} format={item?.source==="full" ? "Full video" : "Short"} active={active && enabled && !(post.platform==="tiktok" && paused)}/>
        </div>;
      })}
    </details>}
  </div>;
}
