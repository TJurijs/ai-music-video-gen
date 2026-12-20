import { expect, test } from "vitest";
import { assistantRates, resolveAssistant } from "./assistants";
import { videoRate } from "./videoModels";
import { matchesCapabilityFilters, modeLabel } from "./modelComparison";
import type { VideoCapabilities, VideoModel } from "./types";

const current = { name: "Gemini Helium", model_id: "google/gemini-helium", input_per_million: 1.5, output_per_million: 7.5 };
const original = { name: "Gemini 3.5 Flash Lite", model_id: "google/gemini-3.5-flash-lite" };
const models = { llm: { helium: current, flash: original }, video: {}, image: {} };

test("assistant selection preserves the configured default and passes a full model id", () => {
  expect(resolveAssistant(models, "").active).toEqual(original);
  expect(resolveAssistant(models, current.model_id).active).toEqual(current);
  expect(resolveAssistant({ ...models, default_llm_model: current.model_id }, "").active).toEqual(current);
  expect(resolveAssistant({ ...models, llm: { helium: { ...current, available: false }, flash: original } }, current.model_id).active).toBeUndefined();
  expect(resolveAssistant(models, "google/gemini-3-flash-preview").active).toBeUndefined();
  expect(assistantRates(current)).toContain("$7.5 out");
});

test("H3 Max Lip Sync applies the long clip surcharge to the whole clip only after 15s", () => {
  expect(modeLabel({ audioReference: true, firstFrame: true, lastFrame: false } as VideoCapabilities)).toBe("Song + first frame");
  const model = { requires_audio_input: true, supports_audio_input: true, audio_pricing: { "768p": 0.08 },
    long_clip_after: 15, long_clip_multiplier: 1.2 } as unknown as VideoModel;
  expect(videoRate(model, "768p", true, false, 15)).toBeCloseTo(0.08);
  expect(videoRate(model, "768p", true, false, 16)).toBeCloseTo(0.096);
});

test("last-frame filtering checks the length of an Omni shot", () => {
  const route = { firstFrame: true, lastFrame: true, endFrameMaxSeconds: 10, durations: [10, 11] } as VideoCapabilities;
  const filters = { provider: "all", quality: "all", first: true, last: true, characters: false, audio: false };
  expect(matchesCapabilityFilters(route, { ...filters, duration: 10 })).toBe(true);
  expect(matchesCapabilityFilters(route, { ...filters, duration: 11 })).toBe(false);
  expect(matchesCapabilityFilters(route, { ...filters, duration: 11, last: false })).toBe(true);
});
