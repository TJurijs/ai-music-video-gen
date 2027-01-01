"use client";
import { useLayoutEffect, useRef, useState } from "react";
import { Volume2, VolumeX, X } from "lucide-react";
import type { Scene, Song } from "@/lib/types";
import { previewSequence, previewSongWindow } from "@/lib/scenePreview";
import { timecode } from "../planTools";
import SequencePlayer from "./SequencePlayer";

const preference = "musicvideo.preview.autoplay";

export default function ScenePreview({ scene, scenes, song, onClose }: {
  scene: Scene; scenes: Scene[]; song?: Song; onClose: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const player = useRef<HTMLMediaElement | null>(null);
  // Keep the selected versions stable while the project polls for new renders.
  const [{ clips, stop }] = useState(() => previewSequence(scene, scenes, song?.duration));
  const songUrl = song?.file_url;
  const available = !!songUrl && clips.length > 1;
  const [autoplay, setAutoplay] = useState(() => {
    try { return available && localStorage.getItem(preference) === "true"; } catch { return false; }
  });
  const [index, setIndex] = useState(0);
  const current = clips[index]?.scene ?? scene;
  const timing = previewSongWindow(current);
  const start = timing?.start ?? current.audio_start;
  const end = timing?.end ?? current.audio_end;
  const withSong = !!songUrl && !!timing;
  const [songOn, setSongOn] = useState(!!songUrl);
  const [failed, setFailed] = useState(false);
  const [resume, setResume] = useState({ time: start, playing: true, volume: 1 });
  const source = withSong
    ? `/api/scenes/${current.id}/preview-video?version=${encodeURIComponent([current.video_url, songUrl, start, end].join("|"))}`
    : current.video_url;

  useLayoutEffect(() => {
    const el = dialog.current!;
    el.showModal();
    document.querySelectorAll<HTMLMediaElement>("audio, video").forEach(media => {
      if (!el.contains(media)) media.pause();
    });
    return () => el.close();
  }, []);

  function toggleAutoplay() {
    const media = player.current;
    if (media) {
      // The single-clip player measures time from zero. The sequence uses song time.
      const time = media.currentTime + (autoplay ? 0 : start);
      setResume({ time: time >= start && time < end ? time : start, playing: !media.paused, volume: media.volume });
      media.pause();
    }
    try { localStorage.setItem(preference, String(!autoplay)); } catch { /* Private browsing. */ }
    setFailed(false);
    setAutoplay(!autoplay);
  }

  return (
    <dialog ref={dialog} onCancel={onClose} aria-label="Scene preview"
      onMouseDown={e => { if (e.target === e.currentTarget) onClose(); }}
      className="m-auto w-[96vw] max-w-4xl max-h-[96dvh] rounded-xl border border-white/10 bg-surface-1 p-0 text-zinc-100 shadow-2xl backdrop:bg-black/85">
      <div>
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-white/10 px-4 py-3">
          <div className="flex flex-wrap items-baseline gap-x-3">
            <span className="text-sm font-semibold">Scene #{current.order}</span>
            <span className="font-mono text-xs text-zinc-400">{timecode(start)}–{timecode(end)} · {current.resolution}</span>
          </div>
          <div className="ml-auto flex items-center gap-2">
            <button type="button" role="switch" aria-checked={autoplay} disabled={!available}
              title={available ? "Play consecutive scenes with the original song and match chained clips as in Assembly." : !songUrl ? "Autoplay needs the project song." : stop}
              onClick={toggleAutoplay} className="studio-button !border-transparent !bg-transparent">
              Autoplay
              <span className={`flex h-5 w-9 items-center rounded-full p-0.5 ${autoplay ? "bg-accent" : "bg-zinc-600"}`}>
                <span className={`size-4 rounded-full transition-transform ${autoplay ? "translate-x-4 bg-surface" : "bg-white"}`} />
              </span>
            </button>
            {withSong && (
              <button type="button" onClick={() => setSongOn(v => !v)} className="studio-button"
                aria-pressed={songOn} title={songOn ? "Mute song" : "Unmute song"}>
                {songOn ? <Volume2 className="size-4 text-accent" /> : <VolumeX className="size-4" />} Song
              </button>
            )}
            <button type="button" onClick={onClose} aria-label="Close scene preview" className="p-2 text-zinc-400 hover:text-white">
              <X className="size-4" />
            </button>
          </div>
        </div>
        {autoplay && songUrl ? (
          <SequencePlayer clips={clips} index={index} onIndex={setIndex} stop={stop}
            songUrl={songUrl} muted={!songOn} player={player} resume={resume} />
        ) : <>
          <video ref={el => { player.current = el; }} key={source}
            aria-label={`Scene ${current.order} video preview`} src={source}
            className="w-full max-h-[70vh] bg-black" controls playsInline autoPlay={resume.playing} loop muted={!withSong || !songOn}
            onLoadedMetadata={({ currentTarget: v }) => {
              v.volume = resume.volume;
              if (resume.time > start && resume.time - start < v.duration) v.currentTime = resume.time - start;
            }}
            onVolumeChange={event => { if (withSong) setSongOn(!event.currentTarget.muted); }}
            onError={() => setFailed(true)}
          />
          {failed && <p role="alert" className="text-xs text-amber-300 px-4 py-2">Could not load the preview. Close and reopen it to retry.</p>}
          <p className="border-t border-white/5 px-4 py-2 text-xs text-zinc-400">
            {!timing ? "This video’s original song timing is unknown. Regenerate it to preview with the song."
              : current.video_timing_stale ? "Playing the original excerpt for this take. The scene timing has changed."
              : !songUrl ? "No project song available."
              : available ? "Looping this scene with the original song. Turn on Autoplay to review the next cut."
              : `Looping this scene. ${stop}`}
          </p>
        </>}
      </div>
    </dialog>
  );
}
