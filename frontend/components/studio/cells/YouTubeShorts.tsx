"use client";
import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { ArrowUpRight, Check, Download, Loader2, Pause, Play, RotateCcw, Scissors, X, Youtube } from "lucide-react";
import { api, type ConnectionState, type ShortCut, type ShortPublish, type ShortRatio, type YouTubeShort, type YouTubeUpload } from "@/lib/api";
import { clockMs, cropGeometry, dragFocus, minShort, moveCut, sameCut, shortHeights, shortPlaylist, shortTitle } from "@/lib/youtubeShorts";
import { useConfirm } from "@/components/ConfirmDialog";
import type { Project, Scene } from "@/lib/types";
import ShortTimeline from "./ShortTimeline";

type Props = {
  assembly: number; project: Project; scenes: Scene[]; parent: YouTubeUpload;
  player: React.RefObject<HTMLVideoElement | null>; youtube?: ConnectionState["youtube"]; tags: string;
};

const working = (s: YouTubeShort) => s.status === "running" || s.status === "rendering";
const progress = (s: YouTubeShort) => s.status === "running" ? "Uploading Short · " + s.progress + "%"
  : s.title ? "Preparing Short for upload…" : "Preparing preview…";
const interval = (s: ShortCut) => clockMs(s.start_ms) + " – " + clockMs(s.end_ms);

export default function YouTubeShorts(props: Props) {
  const { assembly, player } = props;
  const [source, setSource] = useState<{url: string; start: number; duration: number}>();
  const [error, setError] = useState("");
  const shorts = useQuery({
    queryKey: ["youtube-shorts", assembly],
    queryFn: () => api.connections.shorts(assembly),
    refetchInterval: q => q.state.data?.some(working) ? 1200 : false,
    refetchOnWindowFocus: "always",
  });
  const rows = shorts.data ?? [];
  const active = rows.find(working);
  const published = rows.filter(s => s.video_id);
  const draft = active ?? rows.find(s => !s.video_id && (s.url || s.status === "failed"));
  function open() {
    const v = player.current;
    if (!v?.src || !Number.isFinite(v.duration) || v.duration < 1) {
      setError("Wait for the full video to load, then try again.");
      return;
    }
    v.pause();
    setError("");
    setSource({ url: v.currentSrc || v.src, start: Math.round(v.currentTime * 10) * 100,
      duration: Math.floor(v.duration * 10) * 100 });
  }
  return <div className="my-2 rounded-lg border border-white/10 bg-surface-2 px-3 py-2">
    <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
      <button type="button" className="studio-button !text-accent" disabled={shorts.isPending || shorts.isError} onClick={open}>
        <Scissors size={15}/>{active ? "View Short" : draft ? "Edit Short" : "Create Short"}
      </button>
      <span className="text-xs text-zinc-400">
        {active ? progress(active) : draft?.status === "failed" ? draft.message
          : draft ? "Local preview · " + interval(draft) : "Choose a clip and listen before sharing it on YouTube."}
      </span>
      {shorts.isError && <p className="text-xs text-amber-300">{shorts.error.message} <button type="button" className="underline" onClick={() => shorts.refetch()}>Retry</button></p>}
      {error && <span role="alert" className="text-xs text-amber-300">{error}</span>}
    </div>
    {published.map(short => <div key={short.id} className="mt-2 flex flex-wrap items-center gap-2 text-xs">
      <Check size={14} className="text-emerald-300"/>
      <span>{short.title} · {interval(short)} · {short.aspect_ratio} · {short.privacy}</span>
      <a target="_blank" rel="noreferrer" className="text-accent" href={"https://www.youtube.com/shorts/" + short.video_id}>View Short ↗</a>
      <a target="_blank" rel="noreferrer" className="text-accent" href={"https://studio.youtube.com/video/" + short.video_id + "/edit"}>Set related video in Studio ↗</a>
      {short.message && <span className="text-amber-300">{short.message}</span>}
    </div>)}
    {source && <ShortEditor {...props} source={source} initial={draft} rows={rows}
      refresh={async () => { await shorts.refetch(); }} close={() => setSource(undefined)} />}
  </div>;
}

function ShortEditor({ assembly, project, parent, player, scenes, tags, youtube, source, initial, rows, refresh, close }: Props & {
  source: {url: string; start: number; duration: number}; rows: YouTubeShort[]; initial?: YouTubeShort;
  refresh: () => Promise<void>; close: () => void;
}) {
  const confirm = useConfirm();
  const dialog = useRef<HTMLDialogElement>(null);
  const video = useRef<HTMLVideoElement>(null);
  const pendingSeek = useRef<number | null>(null);
  const total = source.duration;
  const [cut, setCut] = useState<ShortCut>(() => initial
    ? {start_ms: initial.start_ms, end_ms: initial.end_ms, focus: initial.focus, aspect_ratio: initial.aspect_ratio ?? "9:16"}
    : moveCut(source.start, 30000, total));
  const [editedTitle, setTitle] = useState<string | undefined>(() => initial?.title || undefined);
  const [picked, setPicked] = useState<string>();
  const [position, setPosition] = useState(cut.start_ms);
  const [playing, setPlaying] = useState(false);
  const [mediaError, setMediaError] = useState("");
  const [sourceRatio, setSourceRatio] = useState(() => {
    const full = player.current;
    return full?.videoHeight ? full.videoWidth / full.videoHeight : 16/9;
  });
  const { vertical, overflow } = cropGeometry(sourceRatio, cut.aspect_ratio);
  const canCrop = overflow > 0.0001;
  const drag = useRef<{ origin: number; focus: number; distance: number; moved: boolean } | null>(null);
  const [requested, setRequested] = useState(initial?.id);
  const [uploaded, setUploaded] = useState("");
  const channel = !youtube?.issue && youtube?.channel?.id === parent.channel_id ? youtube.channel : null;
  const original = useQuery({
    queryKey: ["youtube-video-title", assembly, parent.video_id],
    queryFn: () => api.connections.videoTitle(assembly),
    enabled: !!channel, retry: false, refetchOnWindowFocus: false,
  });
  const videoTitle = shortTitle(original.data?.title, parent.title, project.name);
  const title = editedTitle ?? videoTitle;
  const loadingTitle = editedTitle === undefined && original.isLoading;
  const canList = !!channel && !!youtube?.playlist_access;
  const lists = useQuery({
    queryKey: ["youtube-playlists", channel?.id], queryFn: () => api.connections.playlists(channel!.id),
    enabled: canList, staleTime: 60_000,
  });
  const options = canList ? lists.data ?? [] : [];
  const playlist = options.find(p => p.id === (picked ?? shortPlaylist(options)));
  const prepare = useMutation({
    mutationFn: (selection: ShortCut) => api.connections.prepareShort(assembly, selection),
    onSuccess: result => setRequested(result.id), onSettled: refresh,
  });
  const publish = useMutation({
    mutationFn: async ({id, meta, selection}: {id?: string; meta: ShortPublish; selection: ShortCut}) => {
      if (!id) return (await api.connections.uploadShort(assembly, selection, meta)).id;
      await api.connections.publishShort(assembly, id, meta);
      return id;
    },
    onSuccess: id => { setRequested(id); setUploaded(id); }, onSettled: refresh,
  });
  const active = rows.find(working);
  const row = rows.find(s => s.id === requested && sameCut(cut, s));
  const duplicate = rows.find(s => s.video_id && s.start_ms === cut.start_ms && s.end_ms === cut.end_ms);
  const busy = !!active || prepare.isPending || publish.isPending;
  const preview = row?.url ? row : null;
  const src = preview?.url ?? source.url;
  const offset = preview ? cut.start_ms : 0;
  const length = cut.end_ms - cut.start_ms;
  const validTitle = !!title.trim() && !/[<>]/.test(title);
  const canPublish = !duplicate && !busy && playlist && channel && validTitle && !loadingTitle && !mediaError && !lists.isError;
  const description = "full video https://www.youtube.com/watch?v=" + parent.video_id;

  useEffect(() => {
    const el = dialog.current!;
    el.showModal();
    return () => el.close();
  }, []);
  useEffect(() => {
    if (!playing) return;
    let frame: number;
    const tick = () => {
      const v = video.current;
      if (!v || v.paused) return;
      const ms = v.currentTime * 1000 + offset;
      setPosition(Math.min(cut.end_ms, ms));
      if (ms >= cut.end_ms) v.pause();
      else frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [playing, offset, cut.end_ms]);
  function seek(ms: number) {
    const v = video.current;
    v?.pause();
    if (v && v.readyState >= 1) v.currentTime = Math.max(0, ms - offset) / 1000;
    setPosition(ms);
  }
  function change(next: ShortCut, seekTo = next.start_ms) {
    if (busy) return;
    setMediaError("");
    prepare.reset();
    publish.reset();
    const nextPreview = rows.find(s => s.id === requested && s.url && sameCut(next, s));
    if ((nextPreview?.url ?? source.url) !== src) {
      pendingSeek.current = seekTo;
      video.current?.pause();
      setPlaying(false);
      setPosition(seekTo);
    } else if (seekTo !== position || next.start_ms !== cut.start_ms || next.end_ms !== cut.end_ms) {
      seek(seekTo);
    }
    setCut(next);
  }
  function play(restart = false) {
    const v = video.current;
    if (!v) return;
    if (!v.paused && !restart) { v.pause(); return; }
    if (restart || position < cut.start_ms || position >= cut.end_ms - 60) seek(cut.start_ms);
    setMediaError("");
    v.play().catch(e => {
      if (e.name !== "AbortError") setMediaError("Could not play this clip. Check the export and try again.");
    });
  }
  async function submit() {
    if (!canPublish || !channel || !playlist) return;
    video.current?.pause();
    if (!await confirm({
      title: "Publish this Short to " + channel.name + "?",
      message: "“" + title.trim() + "” · " + interval(cut) + " · " + cut.aspect_ratio + "\n" + description
        + "\n\nPublic · Anyone can watch after processing.\nPlaylist · " + playlist.name
        + "\nMade for kids? No\nMusic · Synthetic content disclosed · Notifications off"
        + (parent.privacy !== "public" ? "\nThe description will share the link to your " + parent.privacy + " full video." : "")
        + (!preview ? "\n\nStudio will render this selection and upload it automatically." : "")
        + (row?.status === "failed" ? "\nCheck YouTube Studio for a previous copy before retrying." : ""),
      confirmLabel: "Publish public Short",
    })) return;
    publish.mutate({ id: preview?.id, selection: cut, meta: { channel_id: channel.id, confirmed: true, title: title.trim(),
      playlist_id: playlist.id, tags: tags.split(",").map(tag => tag.trim()).filter(Boolean) } });
  }
  return <dialog ref={dialog} onCancel={close} aria-label="Create a YouTube Short"
    className="m-auto max-h-[95dvh] w-[96vw] max-w-[880px] overflow-y-auto rounded-2xl border border-white/10 bg-surface-1 p-0 text-[13px] text-zinc-100 shadow-2xl backdrop:bg-black/80">
    <header className="flex items-center justify-between gap-3 border-b border-white/10 px-5 py-3">
      <div className="flex items-center gap-2"><Scissors size={18} className="text-accent"/>
        <h3 className="text-base font-semibold">Create a YouTube Short</h3></div>
      <button type="button" aria-label="Close Short editor" className="studio-button !p-2" onClick={close}><X size={15}/></button>
    </header>
    <div className="grid items-start gap-5 p-4 sm:grid-cols-[minmax(190px,32%)_minmax(0,1fr)] sm:p-5">
      <div className="mx-auto w-full max-w-[260px]">
        <div className="relative mx-auto w-full overflow-hidden rounded-xl bg-black ring-1 ring-white/10"
          style={{aspectRatio: "1080 / " + shortHeights[cut.aspect_ratio], maxWidth: (52*1080/shortHeights[cut.aspect_ratio]) + "dvh"}}>
          <video ref={video} key={src} src={src} playsInline preload="auto" aria-label="Short video with original audio"
            className="absolute inset-0 h-full w-full object-cover" style={{objectPosition: cut.focus+"% "+cut.focus+"%"}}
            onLoadedMetadata={e => {
              if (!preview && e.currentTarget.videoHeight) setSourceRatio(e.currentTarget.videoWidth / e.currentTarget.videoHeight);
              seek(pendingSeek.current ?? cut.start_ms);
              pendingSeek.current = null;
            }}
            onPlaying={() => setPlaying(true)}
            onPause={() => setPlaying(false)}
            onTimeUpdate={e => {
              if (e.currentTarget.currentTime * 1000 + offset >= cut.end_ms) e.currentTarget.pause();
            }}
            onEnded={() => {setPlaying(false); setPosition(cut.end_ms);}}
            onError={() => setMediaError("Could not load the video. Check the saved export and try again.")}/>
          <button type="button" aria-label={playing ? "Pause Short" : "Play Short"}
            className={"absolute inset-0 flex select-none items-center justify-center " +
              (canCrop && !busy ? "touch-none cursor-grab active:cursor-grabbing" : "")}
            onPointerDown={e => {
              if (busy || !canCrop || e.button !== 0 || !e.isPrimary) return;
              e.currentTarget.setPointerCapture(e.pointerId);
              const rect = e.currentTarget.getBoundingClientRect();
              drag.current = { origin: vertical ? e.clientY : e.clientX, focus: cut.focus,
                distance: overflow * (vertical ? rect.height : rect.width), moved: false };
            }}
            onPointerMove={e => {
              const d = drag.current;
              if (!d || !e.currentTarget.hasPointerCapture(e.pointerId)) return;
              const delta = (vertical ? e.clientY : e.clientX) - d.origin;
              if (!d.moved && Math.abs(delta) < 3) return;
              d.moved = true;
              const focus = dragFocus(d.focus, delta, d.distance);
              if (focus !== cut.focus) change({...cut, focus}, position);
            }}
            onPointerCancel={() => { drag.current = null; }}
            onClick={e => {
              if (!drag.current?.moved || e.detail === 0) play();
              drag.current = null;
            }}>
            {!playing && <span className="rounded-full bg-black/60 p-4 text-white"><Play size={23} fill="currentColor"/></span>}
          </button>
          <span className="pointer-events-none absolute left-2 top-2 rounded bg-black/70 px-2 py-1 text-[11px] font-medium">
            {cut.aspect_ratio} · {preview ? "Final preview" : "Live crop"}
          </span>
        </div>
        <input aria-label="Scrub within the Short" type="range" className="mt-3 block w-full" min={cut.start_ms} max={cut.end_ms}
          value={Math.round(position)} step={1} onChange={e => seek(Number(e.target.value))}/>
        <div className="mt-2 flex items-center justify-between gap-1">
          <button type="button" className="studio-button !px-2" onClick={() => play()}>
            {playing ? <Pause size={13}/> : <Play size={13}/>} {playing ? "Pause" : "Listen"}
          </button>
          <span className="font-mono text-xs text-zinc-300">{clockMs(position)}</span>
          <button type="button" aria-label="Replay selection" title="Replay selection" className="studio-button !p-2" onClick={() => play(true)}><RotateCcw size={14}/></button>
        </div>
        {preview?.url && <a className="studio-button mt-3 w-full justify-center"
          href={new URL(preview.url, window.location.href).pathname} download={(title.trim() || "Short") + " - Short.mp4"}>
          <Download size={14}/> Save Short
        </a>}
        {mediaError && <p role="alert" className="mt-2 text-xs text-red-300">{mediaError}</p>}
      </div>
      <div className="min-w-0 space-y-4">
        <fieldset className="min-w-0 space-y-3" disabled={busy}>
          <ShortTimeline cut={cut} total={total} time={position} scenes={scenes} change={change}/>
          <div className="space-y-2 border-t border-white/10 pt-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="font-medium">Aspect ratio</span>
              <div role="group" aria-label="Aspect ratio" className="flex gap-1">
                {(Object.keys(shortHeights) as ShortRatio[]).map(ratio =>
                  <button type="button" key={ratio} aria-pressed={cut.aspect_ratio === ratio}
                    className="studio-button !gap-1.5 !px-2 aria-pressed:border-accent/60 aria-pressed:bg-accent/10 aria-pressed:text-accent"
                    onClick={() => change({...cut, aspect_ratio: ratio}, position)}>
                    <span aria-hidden className="h-3.5 rounded-[2px] border border-current"
                      style={{aspectRatio: "1080 / " + shortHeights[ratio]}}/>{ratio}
                  </button>)}
              </div>
            </div>
            {canCrop ? <>
              <div className="flex items-center gap-3 text-xs text-zinc-400">
                {vertical ? "Top" : "Left"}
                <input aria-label="Crop position" type="range" className="min-w-0 flex-1" min={0} max={100} value={cut.focus}
                  onChange={e => change({...cut, focus: Number(e.target.value)}, position)}/>
                {vertical ? "Bottom" : "Right"}
                <button type="button" className="text-accent" onClick={() => change({...cut, focus:50}, position)}>Center</button>
              </div>
              <p className="text-xs text-zinc-400">Drag the picture {vertical ? "up or down" : "left or right"} to frame the whole clip.</p>
            </> : <p className="text-xs text-zinc-400">The entire frame fits this ratio.</p>}
          </div>
          <div className="border-t border-white/10 pt-3">
            <div className="studio-label flex items-center justify-between">
              <label htmlFor="short-title">Short title · {title.length}/100</label>
              {editedTitle !== undefined && title !== videoTitle &&
                <button type="button" className="text-accent" onClick={() => setTitle(undefined)}>Use video title</button>}
            </div>
            <input id="short-title" className="studio-input" value={title} maxLength={100} onChange={e => setTitle(e.target.value)}/>
            {loadingTitle && <p className="mt-1 text-xs text-zinc-400">Checking the YouTube title…</p>}
            {!original.data && !parent.title && !loadingTitle && editedTitle === undefined &&
              <p className="mt-1 text-xs text-amber-300">YouTube title unavailable. Using the project name.{" "}
                {channel && <button type="button" className="underline" onClick={() => original.refetch()}>Retry</button>}</p>}
          </div>
          {!validTitle && <p role="alert" className="text-xs text-amber-300">Enter a title without angle brackets.</p>}
          <div className="break-words text-xs text-zinc-300"><span className="studio-label">Description</span>{description}</div>
          <div className="flex flex-wrap gap-1.5 text-xs">
            {["Public", "Not made for kids", "Music", "AI disclosed", "Notifications off"].map(text =>
              <span key={text} className="rounded-md bg-white/[0.06] px-2 py-1 text-zinc-300">{text}</span>)}
          </div>
          {canList ? <label className="block">
            <span className="studio-label">Playlist · {channel?.name}</span>
            <select className="studio-input" value={playlist?.id ?? ""} onChange={e => setPicked(e.target.value)}>
              <option value="" disabled>{lists.isPending ? "Loading playlists…" : "Choose your AI Music playlist"}</option>
              {options.map(p => <option key={p.id} value={p.id}>{p.name} · {p.privacy}</option>)}
            </select>
          </label> : <p className="rounded-lg border border-amber-400/20 bg-amber-400/5 p-3 text-xs leading-5 text-amber-100">
            {channel ? "To add this Short to AI Music, enable playlists for this channel in Connections."
              : "Reconnect the channel used for the full video to publish a Short."}{" "}
            <a href="/connections#youtube" target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 font-medium text-accent underline">
              {channel ? "Enable playlists" : "Connections"} <ArrowUpRight size={12}/></a>
          </p>}
          {canList && (lists.isError || (lists.isSuccess && !options.length)) && <p className="text-xs text-amber-300">
            {lists.isError ? lists.error.message : "No playlists found. Create your playlist in YouTube Studio."}{" "}
            <button type="button" className="underline" onClick={() => lists.refetch()}>Refresh playlists</button></p>}
        </fieldset>
        {length > 60000 && <p className="text-xs text-amber-300">YouTube blocks Shorts over one minute with an active Content ID claim.</p>}
        {row?.message && <p role="alert" className="text-xs text-amber-300">{row.message}</p>}
        {(prepare.error || publish.error) && <p role="alert" className="text-xs text-red-300">{(prepare.error ?? publish.error)?.message}</p>}
      </div>
    </div>
    <footer className="sticky bottom-0 flex flex-wrap items-center justify-between gap-2 border-t border-white/10 bg-surface-1 px-5 py-3">
        <span className="text-xs tabular-nums text-zinc-400">{interval(cut)} · 1080 × {shortHeights[cut.aspect_ratio]}</span>
          {busy ? <p role="status" className="flex items-center gap-2 text-accent">
            <Loader2 className="animate-spin" size={16}/>
            {active ? progress(active) : publish.isPending ? "Starting upload…" : "Preparing local preview…"}
          </p> : duplicate ? <p className="text-emerald-300" role="status">
            {uploaded === duplicate.id ? "Short uploaded. " : "Already uploaded. "}
            <a className="underline" target="_blank" rel="noreferrer" href={"https://studio.youtube.com/video/"+duplicate.video_id+"/edit"}>Set related video in Studio ↗</a>
          </p> : <div className="flex flex-wrap gap-2">
            {(!preview || mediaError) && <button type="button" className="studio-button" disabled={total < minShort} onClick={() => {
              video.current?.pause(); setMediaError(""); publish.reset(); prepare.mutate(cut);
            }}>Prepare preview</button>}
            <button type="button" className="studio-primary" disabled={!canPublish} onClick={submit}>
              <Youtube size={16}/> Upload to YouTube
            </button>
          </div>}
    </footer>
  </dialog>;
}
