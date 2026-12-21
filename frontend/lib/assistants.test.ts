import { expect, test } from "vitest";
import { assistantRates, resolveAssistant } from "./assistants";
import { videoRate } from "./videoModels";
import { matchesCapabilityFilters, modeLabel } from "./modelComparison";
import type { VideoCapabilities, VideoModel } from "./types";

const current = { name: "Gemini Helium", model_id: "google/gemini-helium", input_per_million: 1.5, output_per_million: 7.5 };
const original = { name: "Gemini 3.5 Flash Lite", model_id: "google/gemini-3.5-flash-lite" };
const models = { llm: { helium: current, flash: original }, video: {}, image: {} };

test("ChatGPT keeps the chosen reasoning level across writing tools and fails closed on disconnect", () => {
  const gpt = { provider: "codex" as const, model_id: "codex/gpt-test", name: "GPT Test",
    reasoning_efforts: ["low", "medium", "high"], default_effort: "medium" };
  const connected = { ...models, llm: { ...models.llm, gpt } };
  expect(resolveAssistant(connected, gpt.model_id).modelId).toBe(gpt.model_id);
  const choice = gpt.model_id + ":high";
  expect(resolveAssistant(connected, choice)).toMatchObject({ modelId: choice, effort: "high", active: gpt });
  expect(resolveAssistant(connected, gpt.model_id + ":invalid").modelId).toBeUndefined();
  expect(resolveAssistant(models, choice).modelId).toBeUndefined();
  expect(assistantRates(gpt)).toContain("ChatGPT plan");
});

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
