import type { Scene } from "./types";

// Preview an older variant against the excerpt it was generated for, even if
// the scene's settings have since moved to a different part of the song.
export function previewSongWindow(scene: Scene) {
  const asset = scene.assets?.find((a) => a.asset_type === "video" && a.is_active);
  try {
    const meta = JSON.parse(asset?.metadata_json || "{}");
    const start = meta?.audio_start;
    const end = meta?.audio_end;
    if (typeof start === "number" && typeof end === "number"
      && Number.isFinite(start) && Number.isFinite(end) && start >= 0 && end > start) {
      return { start, end };
    }
  } catch { /* Legacy uploads may not have timing metadata. */ }
  return scene.video_timing_stale ? null : { start: scene.audio_start, end: scene.audio_end };
}
