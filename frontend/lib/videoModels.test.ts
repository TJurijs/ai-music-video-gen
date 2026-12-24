import { describe, expect, it } from "vitest";
import type { Scene, VideoModel } from "./types";
import {
  audioUsesFirstFrame, endFrameSupport, usesSongAudio, videoAspects, videoDurations,
  videoProvider, videoProviderRoutes, videoRate, videoResolutions, videoSettingsForScene,
  videoCapabilities, videoCapabilityRoutes, billableVideoSeconds,
} from "./videoModels";

const frameModel: VideoModel = {
  name: "Frame example", model_id: "example/frame", tier: "mid", tagline: "",
  durations: Array.from({ length: 9 }, (_, i) => i + 2),
  audio_durations: Array.from({ length: 14 }, (_, i) => i + 2),
  resolutions: ["720p", "1080p"], audio_resolutions: ["720p", "1080p"],
  aspects: ["16:9", "9:16", "1:1"],
  pricing: { "720p": { with_audio: 0.1, without_audio: 0.1 }, "1080p": { with_audio: 0.1, without_audio: 0.1 } },
  audio_pricing: { "720p": 0.1, "1080p": 0.15 }, max_duration: 10,
  supports_audio_input: true, audio_input_mode: "ltx_a2v",
  supports_first_frame: true, supports_last_frame: true, supports_reference_images: true,
};
const ltx: VideoModel = {
  ...frameModel, name: "LTX 2.5 Fast", model_id: "lightricks/ltx-2.5/audio-to-video/fast",
  provider: "fal", requires_audio_input: true, audio_input_mode: "ltx_a2v",
  durations: Array.from({ length: 19 }, (_, i) => i + 2),
  audio_durations: Array.from({ length: 19 }, (_, i) => i + 2),
  resolutions: ["1080p"], audio_resolutions: ["1080p"], aspects: ["16:9", "9:16"],
  audio_pricing: { "1080p": 0.13 },
  pricing: { "1080p": { with_audio: 0.13, without_audio: 0.13 } },
  supports_last_frame: false, supports_reference_images: false, max_duration: 20,
};
const referenceModel: VideoModel = {
  ...frameModel, name: "Reference example", model_id: "example/references", audio_input_mode: "wan_r2v", max_reference_images: 50,
  durations: Array.from({ length: 29 }, (_, i) => i + 2), max_duration: 30,
  resolutions: ["480p", "720p", "1080p"], audio_resolutions: ["480p", "720p", "1080p"],
  audio_pricing: { "480p": 0.05, "720p": 0.1, "1080p": 0.2 },
};
const scene = (changes: Partial<Scene> = {}): Scene => ({
  id: 1, project_id: 1, order: 1, audio_start: 30, audio_end: 45, duration: 15,
  video_model: "old", image_model: "test", resolution: "720p", status: "pending",
  align_to_beats: false, prompts_expanded: true, created_at: "", ...changes,
});

describe("route-aware video model settings", () => {
  it.each(["h3_max", "h3_turbo"] as const)("keeps both frame controls and the song for %s", mode => {
    const model: VideoModel = {
      ...frameModel, provider: "fal", audio_input_mode: mode, requires_audio_input: true,
      supports_audio_end_frame: true, supports_reference_images: false,
      audio_resolutions: ["480p", "768p", "1080p"], max_duration: 15,
    };
    const current = scene({ audio_sync_enabled: true, resolution: "1080p" });
    expect(videoSettingsForScene(model, current)).toEqual({ audio_sync_enabled: true, resolution: "1080p" });
    expect(videoCapabilityRoutes(model)).toMatchObject([{
      mode: "audio", firstFrame: true, lastFrame: true, characterReferences: false, audioReference: true,
    }]);
  });

  it("selects the longer audio route to preserve a 15-second scene", () => {
    expect(videoDurations(frameModel, false)).not.toContain(15);
    expect(videoDurations(frameModel, true)).toContain(15);
    const settings = videoSettingsForScene(frameModel, scene());
    expect(settings).toEqual({ audio_sync_enabled: true, resolution: "720p" });
    expect(videoDurations(frameModel, settings.audio_sync_enabled)).toContain(15);
  });

  it("keeps short scenes on the selected standard route", () => {
    expect(videoSettingsForScene(frameModel, scene({ audio_end: 40 })))
      .toEqual({ audio_sync_enabled: false, resolution: "720p" });
    expect(videoSettingsForScene(frameModel, scene({ audio_end: 40, audio_sync_enabled: true })))
      .toEqual({ audio_sync_enabled: true, resolution: "720p" });
  });

  it("requires audio and selects the supported resolution when switching to LTX", () => {
    expect(usesSongAudio(ltx, false)).toBe(true);
    expect(videoSettingsForScene(ltx, scene({ audio_sync_enabled: false })))
      .toEqual({ audio_sync_enabled: true, resolution: "1080p" });
    expect(videoResolutions(ltx, false)).toEqual(["1080p"]);
    expect(videoAspects(ltx, false)).toEqual(["16:9", "9:16"]);
  });

  it("keeps Pro's song input separate from its optional ending frame", () => {
    const pro: VideoModel = {
      ...ltx, name: "LTX 2.5 Pro", model_id: "lightricks/ltx-2.5/image-to-video/pro",
      requires_audio_input: false, supports_last_frame: true, max_duration: 10,
      durations: [6, 8, 10], resolutions: ["720p", "1080p"],
      audio_durations: [2, 3, 4, 5, 6, 7, 8, 9, 10], audio_pricing: { "1080p": 0.17 },
      pricing: { "720p": { with_audio: 0.12, without_audio: 0.12 }, "1080p": { with_audio: 0.17, without_audio: 0.17 } },
    };
    pro.routes = videoCapabilityRoutes(pro).map(route => ({ ...route, lastFrame: route.mode === "frame" }));
    expect(videoSettingsForScene(pro, scene({ audio_end: 36, audio_sync_enabled: true })))
      .toEqual({ audio_sync_enabled: true, resolution: "1080p" });
    expect(videoSettingsForScene(pro, scene({ audio_end: 36, audio_sync_enabled: false })))
      .toEqual({ audio_sync_enabled: false, resolution: "720p" });
    expect(videoDurations(pro, true)).toContain(5);
    expect(videoDurations(pro, false)).not.toContain(5);
    expect(videoRate(pro, "1080p", true)! * 6).toBeCloseTo(1.02);
    expect(videoRate(pro, "720p", true)).toBeUndefined();
    expect(endFrameSupport(pro, true)).toBe("other-mode");
    expect(endFrameSupport(pro, false)).toBe("app");
  });

  it("uses the selected route's rate when pricing the same 15-second scene", () => {
    expect(videoRate(frameModel, "1080p", false)! * 15).toBeCloseTo(1.5);
    expect(videoRate(frameModel, "1080p", true)! * 15).toBeCloseTo(2.25);
    expect(videoRate(ltx, "1080p", false)! * 15).toBeCloseTo(1.95);
    expect(videoRate(ltx, "720p", true)).toBeUndefined();
  });

  it("clears stale audio settings for a model without an audio route", () => {
    const standard = { ...frameModel, supports_audio_input: false, audio_durations: undefined };
    expect(videoSettingsForScene(standard, scene({ audio_end: 40, audio_sync_enabled: true })))
      .toEqual({ audio_sync_enabled: false, resolution: "720p" });
    expect(usesSongAudio(undefined, true)).toBe(false);
  });

  it("distinguishes frame-driven audio from portrait references", () => {
    expect(audioUsesFirstFrame(frameModel)).toBe(true);
    expect(audioUsesFirstFrame(ltx)).toBe(true);
    expect(audioUsesFirstFrame({ ...frameModel, audio_input_mode: "wan_r2v" })).toBe(false);
  });

  it("uses fal image references and the supplied audio route limits", () => {
    expect(videoProvider(referenceModel, false)).toBe("openrouter");
    expect(videoProvider(referenceModel, true)).toBe("fal");
    expect(audioUsesFirstFrame(referenceModel)).toBe(false);
    expect(videoDurations(referenceModel, false)).toContain(30);
    expect(videoDurations(referenceModel, true)).toContain(15);
    expect(videoDurations(referenceModel, true)).not.toContain(16);
    expect(videoResolutions(referenceModel, true)).toEqual(["480p", "720p", "1080p"]);
    expect(videoRate(referenceModel, "1080p", true)! * 15).toBeCloseTo(3);
    expect(videoSettingsForScene(referenceModel, scene({ audio_sync_enabled: true })))
      .toEqual({ audio_sync_enabled: true, resolution: "720p" });
  });

  it("lists every connected provider without advertising a standard route for audio-only models", () => {
    expect(videoProviderRoutes(referenceModel)).toEqual([
      { provider: "openrouter", label: "OpenRouter · standard" },
      { provider: "fal", label: "fal · audio reference" },
    ]);
    expect(videoProviderRoutes(ltx)).toEqual([{ provider: "fal", label: "fal · audio reference" }]);
    expect(videoProvider(ltx, false)).toBe("fal");
    expect(videoProviderRoutes({ ...referenceModel, supports_audio_input: false })).toHaveLength(1);
  });

  it("only includes connected end-frame routes in the current mode", () => {
    const closingModel = { ...referenceModel, routes: videoCapabilityRoutes(referenceModel).map(r => ({ ...r, lastFrame: r.mode === "frame" })) };
    expect(endFrameSupport(closingModel, false)).toBe("app");
    expect(endFrameSupport(closingModel, true)).toBe("other-mode");
    expect(endFrameSupport(frameModel, false)).toBe("provider");
    expect(endFrameSupport({ ...referenceModel, provider: "fal" })).toBe("provider");
    expect(endFrameSupport({ ...referenceModel, supports_last_frame: false })).toBe("none");
    expect(endFrameSupport(ltx, true)).toBe("none");
    expect(endFrameSupport(undefined)).toBe("none");
    const candidates = [closingModel, frameModel, ltx];
    expect(candidates.filter(model => endFrameSupport(model, false) === "app")).toEqual([closingModel]);
    expect(candidates.filter(model => endFrameSupport(model, true) === "app")).toEqual([]);
  });

  it("describes each valid input combination rather than combining incompatible feature flags", () => {
    const frame = videoCapabilities(referenceModel);
    const character = videoCapabilities(referenceModel, false, "character");
    const audio = videoCapabilities(referenceModel, true, "character");
    expect(frame).toMatchObject({ provider: "openrouter", mode: "frame", firstFrame: true, lastFrame: false, characterReferences: false });
    expect(character).toMatchObject({ mode: "character", firstFrame: false, lastFrame: false, characterReferences: true, maxReferenceImages: 50 });
    expect(audio).toMatchObject({ provider: "fal", mode: "audio", firstFrame: false, lastFrame: false, imageReferences: true, maxReferenceImages: 50, maxAudioReferences: 1 });
    expect(videoCapabilities(frameModel, true, "character")).toMatchObject({ mode: "audio", firstFrame: true, characterReferences: false, maxReferenceImages: 0 });
    expect(videoCapabilityRoutes(ltx).map(route => route.mode)).toEqual(["audio"]);
  });

  it("takes connected route contracts as authority over broad upstream flags", () => {
    const route = { ...videoCapabilities(referenceModel), lastFrame: false, durations: [5], resolutions: ["480p"], aspects: ["1:1"] };
    const model = { ...referenceModel, routes: [route] };
    expect(videoCapabilities(model)).toBe(route);
    expect(videoDurations(model)).toEqual([5]);
    expect(videoResolutions(model)).toEqual(["480p"]);
    expect(videoAspects(model)).toEqual(["1:1"]);
    expect(usesSongAudio(model, true)).toBe(false);
    expect(videoProviderRoutes(model)).toEqual([{ provider: "openrouter", label: "OpenRouter · standard" }]);
    expect(endFrameSupport(model)).toBe("provider");
    expect(videoCapabilities(model, false, "character")).toMatchObject({ firstFrame: false, imageReferences: false });
  });

  it("handles a missing model without advertising inputs or durations", () => {
    expect(videoCapabilities(undefined)).toMatchObject({ firstFrame: false, imageReferences: false, durations: [] });
  });

  it("uses the billing minimum for short Director sessions only", () => {
    expect(billableVideoSeconds(8, { minimumBillableSeconds: 60 })).toBe(60);
    expect(billableVideoSeconds(75, { minimumBillableSeconds: 60 })).toBe(75);
    expect(billableVideoSeconds(8, {})).toBe(8);
  });

  it("preserves both frame inputs and activates the required song when selecting a guided route", () => {
    const model: VideoModel = {
      ...frameModel,
      requires_audio_input: true,
      routes: [{
        ...videoCapabilities(frameModel, true),
        firstFrame: true,
        lastFrame: true,
        frameAnchoring: "guided",
        durations: [8, 15],
      }],
    };
    expect(videoSettingsForScene(model, scene({ audio_sync_enabled: false })).audio_sync_enabled).toBe(true);
    expect(videoCapabilities(model)).toMatchObject({
      mode: "audio", firstFrame: true, lastFrame: true, frameAnchoring: "guided",
    });
    expect(endFrameSupport(model)).toBe("app");
  });
});
