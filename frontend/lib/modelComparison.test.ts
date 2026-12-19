import { describe, expect, it } from "vitest";
import type { VideoCapabilities } from "./types";
import { comparisonResolution, matchesCapabilityFilters } from "./modelComparison";

const frame: VideoCapabilities = { provider: "openrouter", mode: "frame", firstFrame: true, lastFrame: true, characterReferences: false, imageReferences: false, maxReferenceImages: 0, audioReference: false, maxAudioReferences: 0, durations: [8, 15], resolutions: ["720p", "1080p"], aspects: ["16:9"], restrictions: [], referenceNote: "" };
const filters = { provider: "all", quality: "all", first: true, last: false, characters: true, audio: false };
describe("same-mode comparison filtering", () => {
  it("does not combine capabilities from mutually exclusive routes", () => {
    const character = { ...frame, mode: "character" as const, firstFrame: false, lastFrame: false, characterReferences: true };
    expect([frame, character].some(r => matchesCapabilityFilters(r, filters))).toBe(false);
    expect(matchesCapabilityFilters({ ...frame, provider: "fal", characterReferences: true }, filters)).toBe(true);
  });
  it("ANDs provider, length, resolution and audio with visual inputs", () => {
    const combined = { ...frame, provider: "fal" as const, characterReferences: true };
    expect(matchesCapabilityFilters(combined, { ...filters, provider: "fal", quality: "1080p", duration: 8, last: true })).toBe(true);
    for (const change of [{ provider: "heygen" }, { quality: "480p" }, { duration: 6 }, { audio: true }, { aspect: "21:9" }]) expect(matchesCapabilityFilters(combined, { ...filters, ...change })).toBe(false);
  });
  it("matches the same displayed format while preserving the provider key", () => {
    const route = { ...frame, resolutions:["4k"] };
    expect(matchesCapabilityFilters(route,{...filters,characters:false,quality:"4K"})).toBe(true);
    expect(comparisonResolution(route,"4K")).toBe("4k");
  });

  it("shows a price resolution actually supported by the route", () => {
    expect(comparisonResolution(frame, "all")).toBe("720p");
    expect(comparisonResolution({ ...frame, resolutions: ["1080p"] }, "all")).toBe("1080p");
  });
});
