"use client";
import { useEffect, useRef, useState } from "react";
import { GripVertical } from "lucide-react";
import type { ShortCut } from "@/lib/api";
import { assemblyRanges } from "@/lib/sceneSequence";
import type { Scene } from "@/lib/types";
import { clockMs, moveCut, parseMs, trimCut } from "@/lib/youtubeShorts";

type Edge = "start_ms" | "end_ms";

// Sample imported videos locally without moving the editor's playhead.
function Filmstrip({src}: {src:string}) {
  const strip = useRef<HTMLCanvasElement>(null);
  useEffect(()=>{
    const ctx=strip.current?.getContext("2d");
    if(!ctx) return;
    const video=document.createElement("video");
    video.muted=true;
    video.playsInline=true;
    video.preload="metadata";
    let frame=0;
    function seek(){
      if(frame<10 && Number.isFinite(video.duration)) video.currentTime=(frame+.5)*video.duration/10;
    }
    video.onloadedmetadata=seek;
    video.onseeked=()=>{
      const {videoWidth:w,videoHeight:h}=video;
      if(!w || !h)return;
      const side=Math.min(w,h);
      ctx.drawImage(video,(w-side)/2,(h-side)/2,side,side,frame*112,0,112,112);
      frame++;
      seek();
    };
    video.src=src;
    return ()=>{video.onloadedmetadata=video.onseeked=null;video.removeAttribute("src");video.load();};
  },[src]);
  return <canvas aria-hidden ref={strip} width={1120} height={112} className="absolute inset-0 h-full w-full"/>;
}

function TimeField({ label, value, onChange }: { label: string; value: number; onChange: (value: number) => void }) {
  const [draft, setDraft] = useState<string>();
  const invalid = draft !== undefined && parseMs(draft) === null;
  return <label className="min-w-0 flex-1">
    <span className="studio-label">{label}</span>
    <input className="studio-input font-mono tabular-nums" aria-invalid={invalid} value={draft ?? clockMs(value)}
      onChange={e => setDraft(e.target.value)}
      onFocus={e => e.currentTarget.select()}
      onKeyDown={e => {
        if (e.key === "Enter") e.currentTarget.blur();
        if (e.key === "ArrowUp" || e.key === "ArrowDown") {
          e.preventDefault();
          setDraft(undefined);
          onChange(value + (e.key === "ArrowUp" ? 100 : -100));
        }
      }}
      onBlur={() => {
        const parsed = draft === undefined ? null : parseMs(draft);
        if (parsed !== null) onChange(parsed);
        setDraft(undefined);
      }}/>
    {invalid && <span className="text-xs text-amber-300">Use 0:30.0 or seconds</span>}
  </label>;
}

export default function ShortTimeline({ total, cut, time, scenes, change, src }: {
  src?:string;
  total: number; cut: ShortCut; time: number; scenes: Scene[];
  change: (cut: ShortCut, seekTo?: number) => void;
}) {
  const drag = useRef<{ initial: ShortCut; edge: Edge | "move"; origin: number } | null>(null);
  const duration = cut.end_ms - cut.start_ms;
  const ranges = assemblyRanges(scenes, total / 1000);
  const at = (e: React.PointerEvent<HTMLDivElement>) => {
    const rect = e.currentTarget.getBoundingClientRect();
    return Math.round((e.clientX - rect.left) / rect.width * total / 100) * 100;
  };
  function trim(c: ShortCut, edge: Edge, value: number) {
    const next = trimCut(c, edge, value, total);
    change(next, edge === "start_ms" ? next.start_ms : next.end_ms - 42);
  }
  function move(value: number, length = duration) {
    change(moveCut(value, length, total, cut));
  }
  const pos = (ms: number) => (ms / total * 100) + "%";
  return <div className="space-y-3">
    <div className="flex items-center justify-between gap-2">
      <h4 className="font-medium">Choose a section</h4>
      <span className="text-xs text-accent tabular-nums">{(duration / 1000).toFixed(1)} s selected</span>
    </div>
    <div>
      <div className="relative mx-2 h-16 cursor-crosshair touch-none select-none"
        onPointerDown={e => {
          if (e.button !== 0 || !e.isPrimary) return;
          const part = (e.target as HTMLElement).closest<HTMLElement>("[data-trim]")?.dataset.trim;
          const origin = at(e);
          const initial = part ? cut : moveCut(origin - duration / 2, duration, total, cut);
          drag.current = { origin, initial, edge: part === "start_ms" || part === "end_ms" ? part : "move" };
          e.currentTarget.setPointerCapture(e.pointerId);
          if (!part) change(initial);
        }}
        onPointerMove={e => {
          const d = drag.current;
          if (!d || !e.isPrimary) return;
          const delta = at(e) - d.origin;
          if (d.edge === "move") move(d.initial.start_ms + delta);
          else trim(d.initial, d.edge, d.initial[d.edge] + delta);
        }}
        onLostPointerCapture={() => { drag.current = null; }}>
        <div className="pointer-events-none absolute inset-0 flex overflow-hidden rounded-md bg-surface-3">
          {!ranges.length && src && <Filmstrip src={src}/>}
          {ranges.map(({ scene, start, end }) => {
            const src = scene.extracted_last_frame_url || scene.reference_image_url;
            return <div key={scene.id} className="h-full min-w-0 border-r border-black/40" style={{ width: pos((end-start)*1000) }}>
              {src && <img alt="" src={src} className="h-full w-full object-cover" draggable={false}/>}
            </div>;
          })}
          <div className="absolute inset-y-0 left-0 bg-black/65" style={{width: pos(cut.start_ms)}}/>
          <div className="absolute inset-y-0 right-0 bg-black/65" style={{width: pos(total-cut.end_ms)}}/>
          <div className="absolute inset-y-0 w-0.5 bg-white shadow" style={{left: pos(time)}}/>
        </div>
        <div data-trim="move" className="absolute inset-y-0 cursor-grab border-y-2 border-accent bg-accent/10 active:cursor-grabbing"
          style={{left: pos(cut.start_ms), width: pos(duration)}}>
          {(["start_ms", "end_ms"] as const).map(edge => <span key={edge} data-trim={edge}
            className={`absolute -inset-y-0.5 flex w-4 cursor-ew-resize items-center justify-center rounded bg-accent text-black ${edge === "start_ms" ? "-left-3" : "-right-3"}`}>
            <GripVertical size={14} />
          </span>)}
        </div>
      </div>
      <div className="mt-1 flex justify-between text-[11px] text-zinc-400">
        <span>0:00</span><span>Drag to move · Pull the ends to trim</span><span>{clockMs(total)}</span>
      </div>
    </div>
    <div className="flex flex-wrap items-end gap-2">
      <TimeField label="Start" value={cut.start_ms} onChange={t => move(t)} />
      <TimeField label="End" value={cut.end_ms} onChange={t => trim(cut, "end_ms", t)} />
      <div className="flex h-9 gap-1">
        {[15, 30, 60].map(sec => <button key={sec} type="button" disabled={total < sec*1000}
          className="studio-button !px-2 aria-pressed:border-accent/60 aria-pressed:text-accent" aria-pressed={duration === sec*1000}
          onClick={() => move(cut.start_ms, sec*1000)}>{sec}s</button>)}
      </div>
    </div>
    {ranges.length>0 && <label className="block">
      <span className="sr-only">Start at scene</span>
      <select className="studio-input" value="" onChange={e => {
        const start = Number(e.target.value);
        move(start, Math.min(duration, total - start));
      }}>
        <option value="" disabled>Start at a scene or lyric…</option>
        {ranges.map(({ scene, start }) => <option key={scene.id} value={Math.round(start * 1000)}>
          #{scene.order} · {clockMs(start*1000)} · {(scene.lyrics_segment || scene.description || "").slice(0, 68)}
        </option>)}
      </select>
    </label>}
  </div>;
}
