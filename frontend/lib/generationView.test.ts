import { describe, expect, it } from "vitest";
import { generationView, singleGenerationForce, videoReadinessReason } from "./generationView";
import type { GenerationJob, ModelsConfig, Project, Scene } from "./types";

const scene = (id: number, changes: Partial<Scene> = {}): Scene => ({
  id, project_id: 1, order: id, audio_start: 0, audio_end: 5, duration: 5,
  video_model: "test", image_model: "test", resolution: "720p", status: "pending",
  align_to_beats: false, prompts_expanded: true, created_at: "", ...changes,
});
const models = { video: { test: { name: "Test", durations: [5], supports_reference_images: true } }, image: { test: {name: "Still"} }, llm: {} } as unknown as ModelsConfig;
const project = (scenes: Scene[]): Project => ({ id: 1, name: "Test", aspect_ratio: "16:9", created_at: "", updated_at: "", scenes });

describe("generation work selection", () => {
  const rendered = scene(7, {
    status: "done", video_url: "/take.mp4",
    assets: [{ id: 8, scene_id: 7, asset_type: "video", url: "/take.mp4", cost_usd: 1,
      is_active: true, model_used: "test", created_at: "2026-03-03T11:00:00" }],
    prompt_versions: [
      { id: 1, scene_id: 7, prompt_type: "video", text: "Lift the bass", source: "manual", cost_usd: 0,
        is_active: false, created_at: "2026-03-03T10:00:00" },
      { id: 2, scene_id: 7, prompt_type: "video", text: "Guide the strap by hand", source: "manual", cost_usd: 0,
        is_active: true, created_at: "2026-03-03T12:00:00" },
    ],
  });
  it("separates changed prompts from complete videos and ordinary batches", () => {
    const view = generationView(project([rendered]), models, []);
    expect(view.updated.map(s => s.video_url)).toEqual(["/take.mp4"]);
    expect(view.complete).toEqual([]);
    expect(view.stills).toEqual([]);
    expect(view.videos).toEqual([]);
  });
  it("clears Updated when the video is replaced or the edit is undone", () => {
    const replacement = { ...rendered, assets: [{ ...rendered.assets![0], created_at: "2026-03-03T13:00:00" }] };
    const reverted = { ...rendered, prompt_versions: rendered.prompt_versions!.map(v => ({ ...v, text: "Lift the bass" })) };
    for (const clip of [replacement, reverted]) {
      const view = generationView(project([clip]), models, []);
      expect(view.updated).toEqual([]);
      expect(view.complete).toEqual([clip]);
    }
  });
  it("offers a new motion prompt on a local edit of a generated take, excluding independent imports", () => {
    const source = { ...rendered.assets![0], is_active: false };
    const upload = { ...source, id: 9, is_active: true, model_used: "uploaded",
      metadata_json: JSON.stringify({source_asset_id: source.id}) };
    const edited = { ...rendered, assets: [source, upload] };
    const view = generationView(project([edited]), models, []);
    expect(view.updated).toEqual([edited]);
    expect(view.videos).toEqual([]);
    for (const clip of [
      { ...edited, assets: [upload] },
      { ...edited, assets: [source, { ...upload, metadata_json: "{}" }] },
      { ...edited, assets: [source, { ...upload, metadata_json: "invalid" }] },
      { ...edited, assets: [source, { ...upload, created_at: "2026-03-03T13:00:00" }] },
    ]) expect(generationView(project([clip]), models, []).complete).toEqual([clip]);
  });
  it("detects removal of the render's last frame and keeps running takes separate", () => {
    const clip = { ...rendered, prompt_versions: [], assets: [{ ...rendered.assets![0],
      metadata_json: JSON.stringify({ target_end_frame_used: true }) }] };
    expect(generationView(project([clip]), models, []).updated).toEqual([clip]);
    expect(generationView(project([{ ...clip, generation_run_id: "busy" }]), models, []).updated).toEqual([]);
    expect(generationView(project([{ ...clip, video_timing_stale: true }]), models, []).updated).toEqual([]);
  });

  it("keeps past clips playable when the video model has retired", () => {
    const clip = scene(1, { status: "done", video_model: "archived", video_url: "/archive.mp4" });
    const p = project([clip]);
    const view = generationView(p, models, []);
    expect(view.complete[0].video_url).toBe("/archive.mp4");
    expect(view.attention).toEqual([]);
    expect(view.videos).toEqual([]);
    expect(videoReadinessReason(clip, p, models)).toContain("retired");
  });
  it("only requests a replacement model for unfinished work that needs it", () => {
    const p = project([
      scene(1, { image_model: "archived" }),
      scene(2, { image_model: "archived", reference_image_url: "/old.png" }),
      scene(3, { video_model: "archived", reference_image_url: "/saved.png" }),
      scene(4),
    ]);
    const view = generationView(p, models, []);
    expect(view.attention.map(s => s.id)).toEqual([1, 3]);
    expect(view.stills.map(s => s.id)).toEqual([4]);
    expect(view.videos.map(s => s.id)).toEqual([2]);
  });
  it("requests explicit regeneration for a completed scene even when its video URL is missing", () => {
    expect(singleGenerationForce(scene(1, { status: "done", video_url: undefined }), "video", false, false)).toBe(true);
    expect(singleGenerationForce(scene(1, { status: "done" }), "all", false, false)).toBe(true);
    expect(singleGenerationForce(scene(1), "video", false, false)).toBe(false);
    expect(singleGenerationForce(scene(1, { status: "done" }), "image", false, false)).toBe(false);
    expect(singleGenerationForce(scene(1, { status: "done" }), "video", true, true)).toBe(false);
    expect(singleGenerationForce(scene(1), "image", true, true)).toBe(true);
  });
  it("offers recovery for a saved fal submission with its queue details", () => {
    const p = project([scene(1, { video_model: "removed", status: "error" })]);
    const jobs = [{ id: 1, scene_id: 1, provider: "fal", job_type: "video", status: "running", request_json: '{"submission":{"request_id":"saved"}}' }] as GenerationJob[];
    expect(generationView(p, models, jobs).videos.map(s => s.id)).toEqual([1]);
  });

  it("excludes queued work and successful videos from bulk actions", () => {
    const view = generationView(project([
      scene(1, { generation_run_id: "claimed" }),
      scene(2, { status: "error", video_url: "/old.mp4" }),
      scene(3),
      scene(4, { reference_image_url: "/still.jpg", status: "image_ready" }),
    ]), models, []);
    expect(view.running.map((s) => s.id)).toEqual([1]);
    expect(view.stills.map((s) => s.id)).toEqual([3]);
    expect(view.videos.map((s) => s.id)).toEqual([4]);
    expect(view.attention.map((s) => s.id)).toEqual([2]);
  });

  it("requires the previous final frame even if a chained scene has its own still", () => {
    const p = project([scene(1), scene(2, { chain_from_prev: true, reference_image_url: "/still.jpg" })]);
    expect(videoReadinessReason(p.scenes![1], p, models)).toContain("Generate scene #1 first");
    expect(generationView(p, models, []).videos).toHaveLength(0);
  });

  it("accepts character mode without a still when the named portrait is ready", () => {
    const p = project([scene(1, { video_reference_mode: "character", description: "Al walks" })]);
    p.characters = [{ id: 1, project_id: 1, name: "Al", description: "", reference_image_url: "/al.jpg", created_at: "" }];
    expect(generationView(p, models, []).stills).toHaveLength(0);
    expect(generationView(p, models, []).videos).toHaveLength(1);
  });

  it("offers provider resume even if the old inputs or selected model no longer work", () => {
    const p = project([scene(1, { video_model: "removed", status: "error" })]);
    const jobs = [{ id: 1, scene_id: 1, provider: "openrouter", job_type: "video", status: "running", external_id: "paid-job" }] as GenerationJob[];
    const view = generationView(p, models, jobs);
    expect(view.stills).toHaveLength(0);
    expect(view.videos.map((s) => s.id)).toEqual([1]);
  });

  it("keeps failed replacement renders discoverable alongside their previous successful clip", () => {
    const p = project([scene(1, { status: "done", video_url: "/previous.mp4", error_message: "Connection interrupted" })]);
    const jobs = [{ id: 1, scene_id: 1, provider: "fal", job_type: "video", status: "running", external_id: "paid-job" }] as GenerationJob[];
    const view = generationView(p, models, jobs);
    expect(view.complete).toHaveLength(1);
    expect(view.attention).toHaveLength(1);
    expect(view.videos).toHaveLength(1);
  });

  it("offers stills when frame-based audio overrides a saved character-reference preference", () => {
    const audioModels = { ...models, video: { test: { ...models.video.test, supports_audio_input: true, audio_input_mode: "h3_turbo" as const } } };
    const p = project([scene(1, { video_reference_mode: "character", audio_sync_enabled: true })]);
    expect(generationView(p, audioModels, []).stills).toHaveLength(1);
  });

  it("offers a replacement for a stale video while keeping the original preview", () => {
    const previous = scene(1, { status: "done", video_url: "/previous.mp4", reference_image_url: "/still.jpg", video_timing_stale: true });
    const view = generationView(project([previous]), models, []);
    expect(view.complete).toHaveLength(0);
    expect(view.attention.map((item) => item.id)).toEqual([1]);
    expect(view.videos.map((item) => item.id)).toEqual([1]);
    expect(view.videos[0].video_url).toBe("/previous.mp4");
    expect(view.stills).toHaveLength(0);
  });

  it("does not enqueue a stale video until its required still exists", () => {
    const previous = scene(1, { video_url: "/previous.mp4", video_timing_stale: true });
    const view = generationView(project([previous]), models, []);
    expect(view.stills.map((item) => item.id)).toEqual([1]);
    expect(view.videos).toHaveLength(0);
  });

  it("waits for the previous scene's new render before chaining from a stale clip", () => {
    const p = project([
      scene(1, { video_url: "/old.mp4", extracted_last_frame_url: "/old-last.jpg", video_timing_stale: true }),
      scene(2, { chain_from_prev: true }),
    ]);
    expect(videoReadinessReason(p.scenes![1], p, models)).toContain("Regenerate scene #1");
    expect(generationView(p, models, []).videos).toHaveLength(0);
  });
});

describe("audio-driven scene readiness", () => {
  const audioModels = {
    ...models,
    video: {
      frameModel: {
        ...models.video.test, name: "Frame example", durations: [5, 10], audio_durations: [5, 10, 15],
        resolutions: ["720p", "1080p"], audio_resolutions: ["720p", "1080p"],
        aspects: ["16:9", "9:16"], supports_audio_input: true, audio_input_mode: "ltx_a2v" as const,
      },
      ltx: {
        ...models.video.test, name: "LTX 2.5 Fast", durations: [5, 10, 15, 20],
        resolutions: ["1080p"], aspects: ["16:9", "9:16"], requires_audio_input: true,
        supports_audio_input: true, supports_reference_images: false, audio_input_mode: "ltx_a2v" as const,
      },
      guides: {
        ...models.video.test, supports_audio_input: true, audio_input_mode: "wan_r2v" as const,
      },
      referenceModel: {
        ...models.video.test, name: "Reference example", durations: [5, 15, 30], audio_durations: [5, 15],
        resolutions: ["480p", "720p", "1080p"], aspects: ["16:9", "9:16"],
        supports_audio_input: true, audio_input_mode: "wan_r2v" as const,
      },
    },
  };
  const withSong = (scenes: Scene[]): Project => ({
    ...project(scenes),
    songs: [{ id: 1, project_id: 1, title: "Track", source: "upload", status: "ready", file_url: "/song.mp3", created_at: "" }],
    characters: [{ id: 1, project_id: 1, name: "Al", description: "", reference_image_url: "/al.jpg", created_at: "" }],
  });

  it("accepts a 15-second scene only when its audio route is active", () => {
    const s = scene(1, { video_model: "frameModel", audio_end: 15, reference_image_url: "/first.jpg" });
    const p = withSong([s]);
    expect(videoReadinessReason(s, p, audioModels)).toContain("cannot render 15s");
    expect(videoReadinessReason({ ...s, audio_sync_enabled: true }, p, audioModels)).toBeNull();
  });

  it("allows song input with portraits while enforcing its shorter audio limit", () => {
    const s = scene(1, { video_model: "referenceModel", audio_end: 15, description: "Al sings", audio_sync_enabled: true });
    expect(videoReadinessReason(s, withSong([s]), audioModels)).toBeNull();
    expect(videoReadinessReason(s, project([s]), audioModels)).toContain("Add a song file");
    const longer = { ...s, audio_end: 30, reference_image_url: "/scene.jpg" };
    expect(videoReadinessReason(longer, withSong([longer]), audioModels)).toContain("cannot render 30s");
    expect(videoReadinessReason({ ...longer, audio_sync_enabled: false }, withSong([longer]), audioModels)).toBeNull();
  });

  it("omits a still for portrait-guided audio but requires a linked ending when explicitly selected", () => {
    const s = scene(2, { video_model: "referenceModel", description: "Al sings", audio_sync_enabled: true });
    const p = withSong([s]);
    expect(generationView(p, audioModels, []).stills).toHaveLength(0);
    expect(videoReadinessReason({...s,chain_from_prev:true},p,audioModels)).toContain("Generate scene #1 first");
    expect(videoReadinessReason({...s,target_end_frame_url:"/last.jpg"},p,audioModels)).toContain("saved last frame");
  });

  it("requires the song for LTX even if a saved scene has its audio flag off", () => {
    const s = scene(1, { video_model: "ltx", audio_end: 15, resolution: "1080p", reference_image_url: "/first.jpg", audio_sync_enabled: false });
    expect(videoReadinessReason(s, project([s]), audioModels)).toContain("Add a song file");
    expect(videoReadinessReason(s, withSong([s]), audioModels)).toBeNull();
  });

  it("requires a scene first frame for LTX even when a named portrait is ready", () => {
    const s = scene(1, { video_model: "ltx", resolution: "1080p", description: "Al sings", video_reference_mode: "character" });
    const p = withSong([s]);
    expect(videoReadinessReason(s, p, audioModels)).toContain("Generate and review the first frame");
    expect(generationView(p, audioModels, []).stills.map((item) => item.id)).toEqual([1]);
    expect(generationView(p, audioModels, []).videos).toHaveLength(0);
    const referenceScene = { ...s, video_model: "guides", audio_sync_enabled: true };
    expect(videoReadinessReason(referenceScene, withSong([referenceScene]), audioModels)).toBeNull();
  });

  it("requires the previous rendered final frame for chained LTX scenes", () => {
    const s = scene(2, { video_model: "ltx", resolution: "1080p", description: "Al sings", chain_from_prev: true, reference_image_url: "/own-still.jpg" });
    const p = withSong([scene(1), s]);
    expect(videoReadinessReason(s, p, audioModels)).toContain("Generate scene #1 first");
    p.scenes![0].extracted_last_frame_url = "/previous-last.jpg";
    expect(videoReadinessReason(s, p, audioModels)).toBeNull();
  });

  it("blocks unsupported LTX resolution and aspect before offering generation", () => {
    const s = scene(1, { video_model: "ltx", reference_image_url: "/first.jpg" });
    expect(videoReadinessReason(s, withSong([s]), audioModels)).toContain("supported resolution");
    const square = { ...withSong([s]), aspect_ratio: "1:1" };
    expect(videoReadinessReason({ ...s, resolution: "1080p" }, square, audioModels)).toContain("1:1 aspect ratio");
  });
});
