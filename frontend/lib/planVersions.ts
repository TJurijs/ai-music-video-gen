import type { Scene } from "./types";

type Cut = Pick<Scene, "id" | "audio_start" | "audio_end">;

export function songPosition(search: string) {
  const raw = new URLSearchParams(search).get("at");
  if (!raw?.trim()) return null;
  const at = Number(raw);
  return Number.isFinite(at) && at >= 0 ? at : null;
}

// Cuts are half-open. Prefer the latest starting take if a test overlaps a full take.
export function sceneAtPosition(scenes: Cut[], at: number | null) {
  if (at === null) return null;
  let match: Cut | undefined;
  for (const scene of scenes) {
    if (scene.audio_start <= at && at < scene.audio_end && (!match || scene.audio_start > match.audio_start)) {
      match = scene;
    }
  }
  return match?.id ?? null;
}

// Retain the original time inside a merged shot so a round trip returns to the same short shot.
export function positionInScene(scene: Cut, at: number | null) {
  return at !== null && scene.audio_start <= at && at < scene.audio_end ? at : scene.audio_start;
}

export function versionHref(projectId: number, step: number, at: number | null) {
  return `/projects/${projectId}?step=${step}` + (step === 4 && at !== null ? `&at=${at}` : "");
}
