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

export type PreviewClip = { scene: Scene; src: string; start: number; end: number };

// Begin at the clicked take, even if an earlier scene is missing. Never preview
// a false cut by skipping a gap or playing an older take against new lyrics.
export function previewSequence(first: Scene, scenes: Scene[], songDuration?: number) {
  const clips: PreviewClip[] = [];
  const rest = scenes.filter(s => s.project_id === first.project_id && s.order > first.order)
    .sort((a, b) => a.order - b.order);
  const limit = songDuration && songDuration > 0 ? songDuration : Infinity;
  for (const scene of [first, ...rest]) {
    const previous = clips.at(-1);
    if (previous && scene.order !== previous.scene.order + 1) {
      return { clips, stop: `Scene ${previous.scene.order + 1} is missing.` };
    }
    if (!scene.video_url) return { clips, stop: `Scene ${scene.order} has no video yet.` };
    const timing = previewSongWindow(scene);
    if (!timing || scene.video_timing_stale
      || Math.abs(timing.start - scene.audio_start) > 0.001 || Math.abs(timing.end - scene.audio_end) > 0.001) {
      return { clips, stop: `Scene ${scene.order} needs a video for its current timing.` };
    }
    const { audio_start: start, audio_end: end } = scene;
    if (!Number.isFinite(start) || !Number.isFinite(end) || start < 0 || end <= start
      || (previous && Math.abs(start - previous.end) > 0.001)) {
      return { clips, stop: `Check the timing of scene ${scene.order}.` };
    }
    if (start >= limit) break;
    if (previous) previous.end = start;
    clips.push({ scene, src: scene.video_url, start, end: Math.min(end, limit) });
    if (end >= limit) break;
  }
  return { clips, stop: "End of sequence." };
}

// Absolute positions also handle scrubbing across several cuts in either direction.
export function previewIndex(clips: PreviewClip[], time: number) {
  const index = clips.findIndex(clip => time < clip.end);
  return index < 0 ? clips.length - 1 : index;
}
