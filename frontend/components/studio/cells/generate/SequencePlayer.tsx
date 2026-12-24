"use client";
import { useLayoutEffect, useRef, useState, type RefObject } from "react";
import { Loader2, Maximize, Minimize, Pause, Play, RotateCcw, SkipBack, SkipForward } from "lucide-react";
import { createPreviewPlayback, type PlaybackState } from "@/lib/previewPlayback";
import type { PreviewClip } from "@/lib/scenePreview";
import { fmt } from "./shared";

export default function SequencePlayer({ clips, index, onIndex, songUrl, player, muted, resume, stop }: {
  clips: PreviewClip[]; index: number; onIndex: (index: number) => void; songUrl: string;
  player: RefObject<HTMLMediaElement | null>; muted: boolean; stop: string;
  resume: { time: number; playing: boolean; volume: number };
}) {
  const panel = useRef<HTMLDivElement>(null);
  const first = useRef<HTMLVideoElement>(null);
  const second = useRef<HTMLVideoElement>(null);
  const playback = useRef<ReturnType<typeof createPreviewPlayback> | null>(null);
  const [time, setTime] = useState(resume.time);
  const [state, setState] = useState<PlaybackState>("paused");
  const [message, setMessage] = useState("");
  const [full, setFull] = useState(false);
  const playing = state === "playing" || state === "waiting";
  const current = clips[index];
  const next = clips[index + 1];
  const start = clips[0].start;
  const end = clips[clips.length - 1].end;

  useLayoutEffect(() => {
    const song = player.current as HTMLAudioElement;
    const controller = createPreviewPlayback(clips, song, [first.current!, second.current!], onIndex,
      (status, error) => { setState(status); setMessage(error || ""); });
    playback.current = controller;
    song.volume = resume.volume;
    controller.seek(resume.time);
    if (resume.playing) controller.play();
    const visibility = () => { if (document.hidden) controller.pause(); };
    const fullscreen = () => setFull(document.fullscreenElement === panel.current);
    document.addEventListener("visibilitychange", visibility);
    document.addEventListener("fullscreenchange", fullscreen);
    return () => {
      controller.dispose();
      playback.current = null;
      document.removeEventListener("visibilitychange", visibility);
      document.removeEventListener("fullscreenchange", fullscreen);
    };
  }, [clips, onIndex, player, resume]);

  function toggle() {
    if (playing) playback.current?.pause();
    else playback.current?.play();
  }

  function seek(target: number) {
    playback.current?.seek(target);
    setTime(target);
  }

  function replayCut() {
    const before = clips[index - 1];
    seek(Math.max(before.start, current.start - 1.5));
    playback.current?.play();
  }

  const control = "rounded-md p-2 text-zinc-200 hover:bg-white/10 hover:text-white disabled:opacity-30";
  return <div ref={panel} className="flex flex-col justify-center bg-surface-1"
    onKeyDown={e => {
      if (e.code === "Space" && !(e.target instanceof HTMLButtonElement)) { e.preventDefault(); toggle(); }
    }}>
    <audio ref={el => { player.current = el; }} src={songUrl} preload="auto" muted={muted}
      onTimeUpdate={e => setTime(e.currentTarget.currentTime)} />
    <div className={`relative bg-black ${full ? "min-h-0 flex-1" : "aspect-video max-h-[70vh]"}`}>
      {[first, second].map((ref, slot) => (
        <video key={slot} ref={ref} muted playsInline preload="auto" disablePictureInPicture
          aria-hidden={slot !== index % 2} aria-label={slot === index % 2 ? `Scene ${current.scene.order} video preview` : undefined}
          className={`absolute inset-0 size-full object-contain ${slot === index % 2 ? "" : "opacity-0"}`} />
      ))}
      <button type="button" className="absolute inset-0 flex items-center justify-center" onClick={toggle}
        aria-label={playing ? "Pause preview" : "Play preview"}>
        {state === "waiting" && <Loader2 className="size-8 animate-spin" />}
        {!playing && <span className="rounded-full bg-black/60 p-4"><Play className="size-6 fill-current" /></span>}
      </button>
    </div>
    <div className="px-3 pb-2 pt-1">
      <div className="relative flex h-7 items-center">
        <input type="range" min={start} max={end} step="any" value={state === "ended" ? end : time}
          className="h-7 w-full cursor-pointer accent-accent" aria-label="Seek across scenes"
          aria-valuetext={`Scene ${current.scene.order}, ${fmt(time)}`}
          onChange={e => seek(e.currentTarget.valueAsNumber)} />
        <div className="pointer-events-none absolute inset-x-2 top-0 h-1">
          {clips.slice(1).map(clip => <span key={clip.scene.id} className="absolute h-1 w-px bg-zinc-400"
            style={{ left: `${100 * (clip.start - start) / (end - start)}%` }} />)}
        </div>
      </div>
      <div className="flex flex-wrap items-center gap-1">
        <button type="button" className={control} disabled={!index} aria-label="Previous scene in preview"
          onClick={() => seek(clips[index - 1].start)}><SkipBack size={16} /></button>
        <button type="button" className={control} aria-label={playing ? "Pause" : "Play"} onClick={toggle}>
          {playing ? <Pause size={18} className="fill-current" /> : <Play size={18} className="fill-current" />}
        </button>
        <button type="button" className={control} disabled={!next} aria-label="Next scene in preview"
          onClick={() => seek(next.start)}><SkipForward size={16} /></button>
        <span className="mx-1 font-mono text-xs tabular-nums text-zinc-300">{fmt(state === "ended" ? end : time)} / {fmt(end)}</span>
        <button type="button" className="studio-button ml-auto !px-2" onClick={replayCut} disabled={!index}
          title="Play from 1.5 seconds before the last cut"><RotateCcw size={14} />Replay cut</button>
        {document.fullscreenEnabled && <button type="button" className={control} aria-label={full ? "Exit fullscreen" : "Fullscreen"}
          onClick={() => full ? document.exitFullscreen() : panel.current?.requestFullscreen()}>
          {full ? <Minimize size={16} /> : <Maximize size={16} />}
        </button>}
      </div>
      <div className="flex items-center justify-between gap-2 px-1 pt-1 text-xs text-zinc-400" role="status">
        <span>{full && `Scene #${current.scene.order} · `}{next ? `Next · Scene #${next.scene.order} at ${fmt(next.start)}` : stop}</span>
        <span className="text-amber-300">{message}</span>
      </div>
    </div>
  </div>;
}
