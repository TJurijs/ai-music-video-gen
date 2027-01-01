"use client";
import { useEffect, useRef, useState } from "react";
import { Camera, ChevronLeft, ChevronRight, X } from "lucide-react";
import { assemblyRanges } from "@/lib/sceneSequence";
import { sceneMatches, thumbnailLimit } from "@/lib/youtubeDefaults";
import type { Scene } from "@/lib/types";

function clock(seconds: number) {
  const centiseconds = Math.round(seconds * 100);
  return Math.floor(centiseconds / 6000) + ":" + String(Math.floor(centiseconds / 100) % 60).padStart(2, "0")
    + "." + String(centiseconds % 100).padStart(2, "0");
}

async function capture(video: HTMLVideoElement, name: string) {
  video.pause();
  if (video.seeking || video.readyState < 2 || !video.videoWidth) throw new Error("Wait for the frame to load.");
  const canvas = document.createElement("canvas");
  const scale = Math.min(1, 1920 / Math.max(video.videoWidth, video.videoHeight));
  canvas.width = Math.round(video.videoWidth * scale);
  canvas.height = Math.round(video.videoHeight * scale);
  canvas.getContext("2d")!.drawImage(video, 0, 0, canvas.width, canvas.height);
  for (const quality of [0.94, 0.85, 0.72]) {
    const blob = await new Promise<Blob | null>(resolve => canvas.toBlob(resolve, "image/jpeg", quality));
    if (blob && blob.size <= thumbnailLimit) return new File([blob], name, { type: blob.type });
  }
  throw new Error("Could not save this frame under 2 MB. Try a different frame.");
}

export default function VideoFramePicker({ scenes, src, start, onChoose, onClose }: {
  scenes: Scene[]; src: string; start: number; onChoose: (file: File, frameMs:number) => void; onClose: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const player = useRef<HTMLVideoElement>(null);
  const [query, setQuery] = useState("");
  const [time, setTime] = useState(start);
  const [duration, setDuration] = useState(0);
  const [ready, setReady] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    const el = dialog.current!;
    el.showModal();
    return () => el.close();
  }, []);
  function seek(t: number) {
    const video = player.current;
    if (!video || !Number.isFinite(video.duration) || saving) return;
    video.pause();
    video.currentTime = Math.max(0, Math.min(t, video.duration - 0.001));
    setTime(video.currentTime);
    setReady(!video.seeking && video.readyState >= 2);
  }
  const matches = assemblyRanges(scenes, duration).filter(r => sceneMatches(r.scene, query));
  async function choose() {
    if (saving || !player.current) return;
    setSaving(true);
    setError("");
    try {
      const v=player.current;
      v.pause();
      const ms=Math.max(0, Math.min(Math.round(v.currentTime*1000),Math.floor(v.duration*1000)-1));
      const stamp = clock(ms/1000).replace(":", "-");
      const file = await capture(v, "thumbnail-" + stamp + ".jpg");
      if (dialog.current?.open) onChoose(file,ms);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not capture this frame.");
      setSaving(false);
    }
  }
  return <dialog ref={dialog} onCancel={onClose} aria-label="Find a thumbnail frame"
    className="m-auto max-h-[95dvh] w-[96vw] max-w-5xl overflow-y-auto rounded-xl border border-white/10 bg-surface-1 p-4 text-zinc-100 shadow-2xl backdrop:bg-black/80">
    <div className="mb-3 flex items-center justify-between">
      <h3 className="font-semibold">Thumbnail · Find a frame</h3>
      <button type="button" className="studio-button" aria-label="Close frame picker" onClick={onClose}><X size={15}/></button>
    </div>
    <div className={scenes.length ? "grid gap-4 md:grid-cols-[minmax(0,1fr)_16rem]" : "grid"}>
      <div className="min-w-0">
        <video ref={player} crossOrigin="anonymous" src={src} controls playsInline muted preload="auto" aria-label="Thumbnail preview"
          className="mx-auto h-[54vh] w-full rounded-lg bg-black object-contain"
          onLoadedMetadata={e => { setDuration(e.currentTarget.duration); if (start) seek(start); }}
          onTimeUpdate={e => setTime(e.currentTarget.currentTime)}
          onSeeking={() => setReady(false)}
          onLoadedData={e => setReady(!e.currentTarget.seeking)}
          onSeeked={e => {setReady(true); setTime(e.currentTarget.currentTime);}}
          onError={() => setError("Could not load the export. Close the picker and refresh the page.")} />
        <input aria-label="Scrub to a frame" type="range" min={0} step="any" max={duration} value={Math.min(time, duration)}
          className="mt-3 block w-full accent-accent" onChange={e => seek(Number(e.target.value))} />
        <div className="mt-2 flex flex-wrap items-center gap-2">
          <button type="button" className="studio-button" aria-label="Previous frame" disabled={!duration} onClick={() => seek(time - 1 / 24)}><ChevronLeft size={14}/></button>
          <span className="text-xs tabular-nums">{clock(time)}</span>
          <button type="button" className="studio-button" aria-label="Next frame" disabled={!duration} onClick={() => seek(time + 1 / 24)}><ChevronRight size={14}/></button>
          <button type="button" className="studio-primary ml-auto" disabled={!ready || saving} onClick={choose}><Camera size={15}/>Use this frame</button>
        </div>
        {error && <p role="alert" className="mt-2 text-xs text-amber-300">{error}</p>}
      </div>
      {!!scenes.length && <div className="flex min-h-0 flex-col gap-2">
        <input type="search" aria-label="Search scenes and lyrics" className="studio-input shrink-0" value={query} onChange={e => setQuery(e.target.value)}
          placeholder="Scene number, lyrics or action" onKeyDown={e => { if (e.key === "Enter") e.preventDefault(); }} />
        <div className="max-h-44 space-y-1 overflow-y-auto md:h-0 md:max-h-none md:grow">
          {matches.map(({scene, start, end}) =>
            <button type="button" key={scene.id} disabled={!duration} onClick={() => seek((start + end) / 2)}
              className={"block w-full rounded-lg border px-3 py-2 text-left text-xs hover:bg-white/10 " +
              (time >= start && time < end ? "border-accent/70 bg-accent/10" : "border-transparent bg-white/[0.03]")}>
              <span className="flex justify-between font-medium">Scene {scene.order}<span className="font-mono text-zinc-400">{clock(start)}</span></span>
              <span className="mt-1 line-clamp-2 text-zinc-400">{scene.lyrics_segment || scene.description || "Instrumental"}</span>
            </button>)}
          {!matches.length && <p className="py-2 text-xs text-zinc-400">No matches. Try a lyric or scene number.</p>}
        </div>
      </div>}
    </div>
  </dialog>;
}
