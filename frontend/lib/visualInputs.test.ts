import { describe, expect, it } from "vitest";
import type { ModelsConfig, Scene, VideoCapabilities, VideoModel } from "./types";
import { cropFromPoints, frameTime, initialFrameSource, visualInputUnavailableReason } from "./visualInputs";

const route: VideoCapabilities = {
  provider: "openrouter", mode: "frame", firstFrame: true, lastFrame: true,
  characterReferences: false, imageReferences: false, maxReferenceImages: 0,
  audioReference: false, maxAudioReferences: 0, durations: [15], resolutions: ["720p"],
  aspects: ["16:9"], restrictions: [], referenceNote: "",
};
const model: VideoModel = {
  name: "Test model", model_id: "test/model", tier: "mid", tagline: "",
  durations: [15], resolutions: ["720p"], aspects: ["16:9"],
  supports_first_frame: true, supports_last_frame: true, supports_reference_images: true,
  pricing: { "720p": { with_audio: 0, without_audio: 0 } }, max_duration: 15,
  routes: [route],
};
const scene = {
  video_model: "test", image_model: "image", video_reference_mode: "frame", audio_sync_enabled: false,
} as Scene;
const config = (changes: Partial<VideoModel> = {}): ModelsConfig => ({
  video: { test: { ...model, ...changes } },
  image: { image: { name: "Image model", model_id: "image", price_per_image: 0, supports_reference_images: true } },
  llm: {},
});

describe("opening the frame picker", () => {
  const first = { ...scene, id: 8, order: 1, reference_image_url: "one.png" };
  const last = { ...scene, id: 51, order: 23, reference_image_url: "start.png", target_end_frame_url: "end.png" };
  it("uses the clicked shot's pinned ending even if it came from an upload", () => {
    expect(initialFrameSource(last, [first, last], "last_frame")).toEqual({kind:"scene_end",id:51});
    expect(initialFrameSource(last, [first, last], "first_frame")).toEqual({kind:"scene_image",id:51});
  });
  it("suggests the next opening only when there is no ending", () => {
    const previous = { ...first, id: 37, order: 22 };
    expect(initialFrameSource(previous, [first,previous,last], "last_frame")).toEqual({kind:"scene_image",id:51});
  });
});

describe("visual input role and scope validation", () => {
  it("allows still composition references even when the video accepts no separate references", () => {
    expect(visualInputUnavailableReason(scene, config(), "reference", "location", "image")).toBeNull();
    expect(visualInputUnavailableReason(scene, config(), "reference", "character", "image")).toBeNull();
    expect(visualInputUnavailableReason(scene, config(), "reference", "location", "both")).toContain("does not accept separate location");
    expect(visualInputUnavailableReason(scene, config(), "reference", "character", "video")).toContain("does not accept separate character");
  });

  it("does not confuse supported flags with the current route's exact frame inputs", () => {
    const models = config({ supports_audio_input: true, routes: [
      route,
      { ...route, mode: "audio", provider: "fal", firstFrame: false, lastFrame: false, audioReference: true, imageReferences: true, characterReferences: true },
    ] });
    const audioScene = { ...scene, audio_sync_enabled: true };
    expect(visualInputUnavailableReason(scene, models, "first_frame", "location", "video")).toBeNull();
    expect(visualInputUnavailableReason(audioScene, models, "first_frame", "location", "video")).toContain("does not accept an exact first frame");
    expect(visualInputUnavailableReason(audioScene, models, "last_frame", "location", "video")).toContain("does not accept a last-frame target");
    expect(visualInputUnavailableReason(audioScene, models, "reference", "location", "both")).toBeNull();
  });

  it("requires the selected character mode instead of switching modes behind the user's back", () => {
    const models = config({ routes: [route, { ...route, mode: "character", firstFrame: false, lastFrame: false, imageReferences: true, characterReferences: true }] });
    expect(visualInputUnavailableReason(scene, models, "reference", "character", "video")).not.toBeNull();
    expect(visualInputUnavailableReason({ ...scene, video_reference_mode: "character" }, models, "reference", "character", "video")).toBeNull();
  });

  it("supports O3 individual character and location images alongside a first frame", () => {
    const models = config({ fal_kling_mode: "o3", routes: [{ ...route, provider: "fal", characterReferences: true, imageReferences: true, maxCharacters: 3, minImagesPerCharacter: 2, maxImagesPerCharacter: 4 }] });
    expect(visualInputUnavailableReason(scene, models, "first_frame", "location", "video")).toBeNull();
    expect(visualInputUnavailableReason(scene, models, "reference", "character", "both")).toBeNull();
    expect(visualInputUnavailableReason(scene, models, "reference", "location", "video")).toBeNull();
    models.video.test.fal_kling_mode = "v3";
    expect(visualInputUnavailableReason(scene, models, "reference", "location", "video")).not.toBeNull();
  });

  it("does not send image references to an image model that cannot use them", () => {
    const models = config({ routes: [{ ...route, characterReferences: true, imageReferences: true }] });
    models.image.image.supports_reference_images = false;
    expect(visualInputUnavailableReason(scene, models, "reference", "character", "image")).toContain("image model does not accept");
    expect(visualInputUnavailableReason(scene, models, "reference", "character", "both")).toContain("image model does not accept");
    expect(visualInputUnavailableReason(scene, models, "reference", "character", "video")).toBeNull();
  });
});

describe("video-frame crop coordinates", () => {
  it("normalizes reverse dragging and clamps to source bounds", () => {
    const crop = cropFromPoints({ x: 0.75, y: 0.9 }, { x: -0.3, y: 0.2 })!;
    expect(crop.x).toBe(0);
    expect(crop.y).toBe(0.2);
    expect(crop.width).toBe(0.75);
    expect(crop.height).toBeCloseTo(0.7);
    expect(cropFromPoints({ x: -0.1, y: 0 }, { x: 1.1, y: 1.5 })).toEqual({ x: 0, y: 0, width: 1, height: 1 });
  });

  it("rejects a click or a tiny accidental drag instead of saving an unusable crop", () => {
    expect(cropFromPoints({ x: 0.2, y: 0.3 }, { x: 0.2, y: 0.3 })).toBeUndefined();
    expect(cropFromPoints({ x: 0.2, y: 0.3 }, { x: 0.201, y: 0.8 })).toBeUndefined();
  });

  it("shows precise timestamps including rounding at a minute boundary", () => {
    expect(frameTime(7.2)).toBe("00:07.20");
    expect(frameTime(59.999)).toBe("01:00.00");
    expect(frameTime(Number.NaN)).toBe("00:00.00");
  });
});
