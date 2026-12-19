"use client";

import { useEffect, useRef, useState } from "react";
import { Loader2, Pause, Play } from "lucide-react";
import { api } from "@/lib/api";
import type { Scene } from "@/lib/types";
import { seconds, timecode } from "../planTools";
import { fmt } from "./shared";

/** Play the saved edit even before a still or video exists. The server bounds the audio. */
export default function SceneMusicPlayer({ scene, songId }: { scene: Scene; songId: number }) {
  const audio = useRef<HTMLAudioElement>(null);
  const [playing, setPlaying] = useState(false);
  const [loading, setLoading] = useState(false);
  const [failed, setFailed] = useState(false);
  const [elapsed, setElapsed] = useState(0);
  const duration = seconds(scene.audio_end - scene.audio_start);
  const src = api.scenes.audioChunkUrl(scene.id) + `?preview=true&v=${songId}-${scene.audio_start}-${scene.audio_end}`;
  const action = failed ? "Retry" : playing ? "Pause" : elapsed > 0 ? "Resume" : "Play";

  useEffect(() => {
    const player = audio.current;
    return () => player?.pause();
  }, []);

  function showError() {
    setFailed(true);
    setLoading(false);
    setPlaying(false);
    setElapsed(0);
  }

  async function toggle() {
    const player = audio.current;
    if (!player) return;
    if (!player.paused) {
      player.pause();
      return;
    }
    document.querySelectorAll<HTMLMediaElement>("audio, video").forEach(other => {
      if (other !== player && !other.paused) other.pause();
    });
    if (failed) player.load();
    setFailed(false);
    if (player.ended || player.currentTime >= duration) player.currentTime = 0;
    try {
      await player.play();
    } catch (error) {
      if (error instanceof DOMException && error.name === "AbortError") return;
      showError();
    }
  }

  return <div className="flex min-w-0 flex-[1_1_20rem] items-center gap-3 xl:max-w-sm">
    <audio ref={audio} preload="none" src={src}
      onPlay={() => setPlaying(true)} onWaiting={() => setLoading(true)} onPlaying={() => setLoading(false)}
      onPause={() => { setPlaying(false); setLoading(false); }}
      onTimeUpdate={event => setElapsed(event.currentTarget.ended ? 0 : event.currentTarget.currentTime)}
      onEnded={() => { setPlaying(false); setElapsed(0); }}
      onError={showError} />
    <button type="button" onClick={toggle}
      aria-label={`${action} music for scene ${scene.order}`}
      title={`Original song · ${timecode(scene.audio_start)}–${timecode(scene.audio_end)}`}
      className="inline-flex h-9 shrink-0 items-center justify-center gap-2 rounded-lg border border-accent/30 bg-accent/10 px-3 text-[13px] font-semibold text-accent transition-colors hover:border-accent/60 hover:bg-accent/20">
      {loading && playing ? <Loader2 className="size-4 animate-spin"/> : playing ? <Pause className="size-3.5 fill-current"/> : <Play className="size-3.5 fill-current"/>}
      {action} music
    </button>
    {failed ? <span role="alert" className="text-xs text-amber-300">Couldn’t load the song excerpt.</span> : <>
      <input type="range" min={0} step="any" max={duration} value={Math.min(duration, elapsed)}
        aria-label={`Seek within scene ${scene.order} music`} aria-valuetext={`${fmt(elapsed)} of ${timecode(duration)}`}
        className="h-7 w-0 min-w-0 flex-1 cursor-pointer accent-accent"
        onChange={event => {
          const player = audio.current;
          if (!player) return;
          const time = event.currentTarget.valueAsNumber;
          player.currentTime = time;
          setElapsed(time);
        }} />
      <span className="shrink-0 font-mono text-xs tabular-nums text-zinc-400">
        <span className="text-zinc-200">{fmt(elapsed)}</span> / {timecode(duration)}
      </span>
    </>}
  </div>;
}
