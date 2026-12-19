import { describe, expect, it } from "vitest";
import type { ModelsConfig, Project, Scene, SceneVisualReference, VideoCapabilities, VideoModel } from "./types";
import { implicitReferenceCharacters, visualReferenceReadiness } from "./visualReferenceReadiness";
import { generationView, videoReadinessReason } from "./generationView";

const route: VideoCapabilities = {
  provider: "openrouter", mode: "character", firstFrame: false, lastFrame: false,
  characterReferences: true, imageReferences: true, maxReferenceImages: 3,
  audioReference: false, maxAudioReferences: 0, durations: [5], resolutions: ["720p"],
  aspects: ["16:9"], restrictions: [], referenceNote: "",
};
const model = { name: "Reference model", supports_reference_images: true, durations: [5], routes: [route] } as VideoModel;
const models = { video: { test: model }, image: {}, llm: {} } as ModelsConfig;
const ref = (id: number, changes: Partial<SceneVisualReference> = {}): SceneVisualReference => ({
  id, scene_id: 1, role: "location", usage: "video", label: "Alley", view: "front",
  url: `/snapshot-${id}.png`, source_kind: "video_frame", created_at: "", ...changes,
});
const scene = (changes: Partial<Scene> = {}): Scene => ({
  id: 1, project_id: 1, order: 1, audio_start: 0, audio_end: 5, duration: 5,
  video_model: "test", image_model: "image", video_reference_mode: "character", resolution: "720p",
  status: "pending", align_to_beats: false, prompts_expanded: true, created_at: "",
  visual_references: [ref(1)], ...changes,
});
const project = (s: Scene): Project => ({
  id: 1, name: "Test", aspect_ratio: "16:9", scenes: [s], created_at: "", updated_at: "",
  characters: [{ id: 4, project_id: 1, name: "Anna", description: "", reference_image_url: "/anna.png", created_at: "" }],
});

describe("added reference generation readiness", () => {
  it("offers a reference-only video with a captured location and no saved character or first frame", () => {
    const s = scene();
    expect(videoReadinessReason(s, project(s), models)).toBeNull();
    expect(generationView(project(s), models, []).videos.map(item => item.id)).toEqual([1]);
    expect(generationView(project(s), models, []).stills).toHaveLength(0);
  });
  it("does not count still-only references as video inputs", () => {
    const s = scene({ visual_references: [ref(1, { usage: "image" })] });
    expect(videoReadinessReason(s, project(s), models)).toContain("Add image");
  });
  it("replaces an implicit portrait only for the selected phase and matching character role", () => {
    const s = scene({ description: "Anna in the alley", visual_references: [ref(1, { role: "character", usage: "image", label: "  ANNA  " })] });
    expect(implicitReferenceCharacters(s, project(s), "image")).toHaveLength(0);
    expect(implicitReferenceCharacters(s, project(s), "video")).toHaveLength(1);
    s.visual_references![0].role = "location";
    expect(implicitReferenceCharacters(s, project(s), "image")).toHaveLength(1);
  });
  it("counts explicit references and remaining implicit portraits against the same limit", () => {
    const s = scene({ description: "Anna in the alley", visual_references: [ref(1), ref(2), ref(3)] });
    expect(visualReferenceReadiness(s, project(s), model)).toContain("4 video reference images");
    s.visual_references![0] = ref(1, { role: "character", label: "Anna" });
    expect(visualReferenceReadiness(s, project(s), model)).toBeNull();
  });
  it("blocks incompatible references even when a valid first frame exists", () => {
    const s = scene({ video_reference_mode: "frame", reference_image_url: "/first.png" });
    const frameModel = { ...model, routes: [{ ...route, mode: "frame" as const, firstFrame: true, characterReferences: false, imageReferences: false }] };
    expect(visualReferenceReadiness(s, project(s), frameModel)).toContain("cannot receive separate references");
  });
  it("requires complete Kling character views and counts legacy Elements alongside them", () => {
    const kling = { ...model, fal_kling_mode: "v3" as const };
    const s = scene({ visual_references: [ref(1, { role: "character", label: "Anna" })] });
    expect(visualReferenceReadiness(s, project(s), kling)).toContain("one front view");
    s.visual_references!.push(ref(2, { role: "character", label: " anna ", view: "additional" }));
    expect(visualReferenceReadiness(s, project(s), kling)).toBeNull();
    s.kling_elements = [1, 2, 3].map(character_id => ({ character_id, frontal_asset_id: 10, reference_asset_ids: [11] }));
    expect(visualReferenceReadiness(s, project(s), kling)).toContain("up to 3 multi-view");
  });
  it("accepts a single O3 portrait without requiring extra views, while preserving incomplete Element warnings", () => {
    const kling = { ...model, fal_kling_mode: "o3" as const };
    const s = scene({ visual_references: [ref(1, { role: "character", label: "Anna" })] });
    expect(visualReferenceReadiness(s, project(s), kling)).toBeNull();
    s.visual_references![0].view = "additional";
    expect(visualReferenceReadiness(s, project(s), kling)).toContain("one front view");
  });
  it("counts O3 images and multi-view Elements as distinct reference inputs", () => {
    const kling = { ...model, fal_kling_mode: "o3" as const };
    const s = scene({ visual_references: [ref(1), ref(2), ref(3), ref(4), ref(5)] });
    expect(visualReferenceReadiness(s, project(s), kling)).toContain("up to 4");
    s.visual_references!.pop();
    expect(visualReferenceReadiness(s, project(s), kling)).toBeNull();
  });
});
