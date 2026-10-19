import type { VideoCapabilities } from "./types";

export function comparisonResolution(route: VideoCapabilities, quality: string): string {
  return quality !== "all" ? quality : route.resolutions.includes("720p") ? "720p" : route.resolutions[0];
}

/** AND these fields on a single route. Never combine incompatible modes. */
export function matchesCapabilityFilters(route: VideoCapabilities, filters: {
  provider: string; quality: string; first: boolean; last: boolean;
  characters: boolean; audio: boolean; duration?: number; aspect?: string;
}): boolean {
  return (filters.provider === "all" || route.provider === filters.provider)
    && (filters.quality === "all" || route.resolutions.includes(filters.quality))
    && (!filters.first || route.firstFrame) && (!filters.last || route.lastFrame)
    && (!filters.characters || route.characterReferences) && (!filters.audio || route.audioReference)
    && (!filters.aspect || filters.aspect === "all" || route.aspects.includes(filters.aspect))
    && (filters.duration == null || route.durations.includes(filters.duration));
}
