import type { ProjectCosts, Scene } from "./types";

// The API returns versions in creation order, including any newly created draft.
export function selectedVersion<T extends {id: number}>(versions: T[], selection?: number) {
  return versions.find(v => v.id === selection) ?? versions.at(-1);
}

// Each version's job total already includes earlier takes and retries.
// Wait for every version instead of presenting a partial sum as the total.
export function allVersionsCost(costs: (Pick<ProjectCosts, "total_usd"> | undefined)[]) {
  if (!costs.length) return null;
  let units = 0;
  for (const cost of costs) {
    if (!cost || !Number.isFinite(cost.total_usd)) return null;
    // The costs endpoint reports amounts to four decimal places.
    units += Math.round(cost.total_usd * 10000);
  }
  return units / 10000;
}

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
