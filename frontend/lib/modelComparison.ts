import type { VideoCapabilities } from "./types";

export function comparisonResolution(route: VideoCapabilities, quality: string): string {
  return quality !== "all" ? route.resolutions.find(r => r.toLowerCase() === quality.toLowerCase()) ?? quality : route.resolutions.includes("720p") ? "720p" : route.resolutions[0];
}

/** AND these fields on a single route. Never combine incompatible modes. */
export function matchesCapabilityFilters(route: VideoCapabilities, filters: {
  provider: string; quality: string; first: boolean; last: boolean;
  images?: boolean; exact?: boolean; entering?: boolean; drive?: boolean;
  characters: boolean; audio: boolean; duration?: number; aspect?: string;
}): boolean {
  return (filters.provider === "all" || route.provider === filters.provider)
    && (filters.quality === "all" || route.resolutions.some(r => r.toLowerCase() === filters.quality.toLowerCase()))
    && (!filters.first || route.firstFrame) && (!filters.last || route.lastFrame)
    && (!filters.last || !filters.duration || !route.endFrameMaxSeconds || filters.duration <= route.endFrameMaxSeconds)
    && (!filters.characters || route.characterReferences) && (!filters.audio || route.audioReference)
    && (!filters.images || allowsLooseImages(route))
    && (!filters.exact || (route.firstFrame && route.frameAnchoring !== "guided"))
    && (!filters.entering || !!route.charactersMayEnter)
    && (!filters.drive || (route.audioReference && route.audioRole === "drive"))
    && (!filters.aspect || filters.aspect === "all" || route.aspects.includes(filters.aspect))
    && (filters.duration == null || route.durations.includes(filters.duration));
}

export function allowsLooseImages(route: VideoCapabilities) {
  return route.imageReferences && (!route.minImagesPerCharacter || !!route.individualImageReferences);
}

export function lengthLabel(values: number[]) {
  const sorted = [...new Set(values)].sort((a,b) => a-b);
  if (!sorted.length) return "Unavailable";
  if (sorted.length === 1) return sorted[0] + "s";
  return sorted.length === sorted[sorted.length - 1] - sorted[0] + 1
    ? sorted[0] + "–" + sorted[sorted.length - 1] + "s" : sorted.join(", ") + "s";
}

export function songRole(route: VideoCapabilities) {
  return route.audioReference ? route.audioRole === "drive" ? "Drives motion" : "Reference" : "Off";
}

export function describeRoute(route: VideoCapabilities): string {
  const parts: string[] = [];
  if (route.endFrameMaxSeconds) parts.push("First frame + optional last up to " + route.endFrameMaxSeconds + "s");
  else if (route.firstFrame) parts.push(route.frameAnchoring === "guided"
    ? (route.lastFrame ? "Opening and ending guides" : "Opening guide")
    : (route.lastFrame ? "First frame + optional last" : "First frame"));
  if (route.minImagesPerCharacter) {
    parts.push(route.individualImageReferences
      ? "Up to " + route.maxReferenceInputs + " images or Elements"
      : "Up to " + route.maxCharacters + " characters (" + route.minImagesPerCharacter + "–" + route.maxImagesPerCharacter + " views each)");
  } else if (route.characterReferences || route.imageReferences) {
    parts.push((route.maxReferenceImages ? "Up to " + route.maxReferenceImages + " " : "") + "reference images");
  }
  if (route.audioReference) parts.push(route.audioRole === "drive" ? "Song drives performance" : "Song reference");
  return parts.join(" · ") || "No compatible inputs";
}

export function modeLabel(route: VideoCapabilities) {
  if (route.audioReference) return route.frameAnchoring === "guided" ? "Song + guides"
    : !route.firstFrame ? "Song + references" : route.lastFrame ? "Song + frames" : "Song + first frame";
  if (route.mode === "character") return "References only";
  if (route.individualImageReferences) return "Frames + references";
  if (route.minImagesPerCharacter) return "Frames + Elements";
  return route.lastFrame ? "First + optional last" : "First frame";
}
