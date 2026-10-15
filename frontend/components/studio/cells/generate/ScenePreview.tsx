"use client";
import { useState, useEffect, useRef } from "react";
import type { Scene, Song } from "@/lib/types";
import { previewSongWindow } from "@/lib/scenePreview";
import { fmt } from "./shared";

export default function ScenePreview({ scene, song, onClose }: { scene: Scene; song?: Song; onClose: () => void }) {
  const [songOn, setSongOn] = useState(!!song?.file_url);
  const videoRef = useRef<HTMLVideoElement>(null);
  const [failed, setFailed] = useState(false);
  const songUrl = song?.file_url;
  const window = previewSongWindow(scene);
  const start = window?.start;
  const end = window?.end;
  const withSong = !!songUrl && !!window;
  // The backend caches a local mux of the exact clip and original excerpt.
  // Include source versions so changing the active clip cannot reuse stale UI media.
  const source = withSong
    ? `/api/scenes/${scene.id}/preview-video?version=${encodeURIComponent([scene.video_url, songUrl, start, end].join("|"))}`
    : scene.video_url;

  useEffect(() => {
    const v = videoRef.current;
    // A song player or another clip behind the modal must not double the audio.
    document.querySelectorAll<HTMLMediaElement>("audio, video").forEach((media) => {
      if (media !== v) media.pause();
    });
  }, []);

  useEffect(() => { setFailed(false); }, [source]);

  return (
    <div
      className="fixed inset-0 bg-black/80 flex items-center justify-center z-50 p-6"
      onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}
    >
      <div className="bg-surface-2 border border-white/10 rounded-xl overflow-hidden max-w-4xl w-full" onMouseDown={(e) => e.stopPropagation()}>
        <div className="p-3 border-b border-white/10 flex items-center justify-between">
          <div className="flex items-center gap-3">
            <span className="text-sm font-medium">Scene #{scene.order}</span>
            <span className="text-[10px] font-mono text-zinc-500">
              {fmt(start ?? scene.audio_start)}–{fmt(end ?? scene.audio_end)} · {scene.resolution}
            </span>
          </div>
          <div className="flex items-center gap-2">
            {songUrl && window && (
              <button
                onClick={() => setSongOn((v) => !v)}
                className={`text-xs px-2.5 py-1 rounded-md border transition-colors ${
                  songOn
                    ? "bg-accent/30 border-accent/50 text-accent"
                    : "bg-surface-3 border-white/10 text-zinc-400"
                }`}
                title="Toggle song audio overlay"
              >
                {songOn ? "🔊 Song: ON" : "🔇 Song: OFF"}
              </button>
            )}
            <button onClick={onClose} aria-label="Close scene preview" className="text-zinc-400 hover:text-white px-2">×</button>
          </div>
        </div>
        <video
          ref={videoRef}
          key={source}
          aria-label={`Scene ${scene.order} video preview`}
          src={source}
          className="w-full max-h-[70vh] bg-black"
          controls
          autoPlay
          loop
          muted={!withSong || !songOn}
          onVolumeChange={(event) => {
            if (withSong) setSongOn(!event.currentTarget.muted);
          }}
          onError={() => setFailed(true)}
        />
        {failed && <p role="alert" className="text-xs text-amber-300 px-3 py-2">Could not load the preview. Close and reopen it to retry.</p>}
        <p className="text-[10px] text-zinc-500 px-3 py-2 border-t border-white/5">
          {!window
            ? "This video's song timing is unknown after a timing change. Regenerate it to preview with the song."
            : "Preview plays the original song and video together. Generated video audio is excluded."}
          {window && scene.video_timing_stale && " Playing the excerpt used for this version; current scene timing has changed."}
        </p>
      </div>
    </div>
  );
}
