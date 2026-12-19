import type { Scene } from "./types";

/** A shortened final shot leaves the earlier song cuts in place. */
export function assemblyRanges(scenes: Scene[], duration: number) {
  if (!scenes.length) return [];
  const origin = scenes[0].audio_start;
  const total = duration > 0 && Number.isFinite(duration) ? duration : scenes[scenes.length - 1].audio_end - origin;
  return scenes.map((scene, i) => ({
    scene,
    start: scene.audio_start - origin,
    end: i + 1 < scenes.length ? Math.min(total, scenes[i + 1].audio_start - origin) : total,
  })).filter(range => range.end > range.start);
}

export interface ContiguousSceneSequence {
  orderedScenes: Scene[];
  doneScenes: Scene[];
  hasCompletedAfterGap: boolean;
}

/** Return the finished prefix that can be assembled from scene 1 onward. */
export function contiguousDoneSequence(scenes: Scene[]): ContiguousSceneSequence {
  const orderedScenes = [...scenes].sort((a, b) => a.order - b.order);
  let doneCount = 0;
  while (
    doneCount < orderedScenes.length
    && orderedScenes[doneCount].status === "done" && !orderedScenes[doneCount].video_timing_stale
  ) {
    doneCount += 1;
  }
  return {
    orderedScenes,
    doneScenes: orderedScenes.slice(0, doneCount),
    hasCompletedAfterGap: orderedScenes
      .slice(doneCount)
      .some((scene) => scene.status === "done" && !scene.video_timing_stale),
  };
}
