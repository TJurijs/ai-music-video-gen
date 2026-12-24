import { describe, expect, it } from "vitest";
import { previewIndex, previewSequence, previewSongWindow } from "./scenePreview";
import type { Scene } from "./types";

describe("preview song timing", () => {
  const scene = { audio_start: 40, audio_end: 50 } as Scene;
  it("uses the active video's original excerpt after scene timing changes", () => {
    expect(previewSongWindow({ ...scene, video_timing_stale: true, assets: [
      { asset_type: "video", is_active: false, metadata_json: '{"audio_start":10,"audio_end":20}' },
      { asset_type: "video", is_active: true, metadata_json: '{"audio_start":26,"audio_end":39}' },
    ] as Scene["assets"] })).toEqual({ start: 26, end: 39 });
  });
  it("uses scene timing for legacy media, but never guesses a stale excerpt", () => {
    expect(previewSongWindow(scene)).toEqual({ start: 40, end: 50 });
    expect(previewSongWindow({ ...scene, video_timing_stale: true })).toBeNull();
  });
});

describe("autoplay sequence", () => {
  const scene = (order: number) => ({
    project_id: 7, id: order, order, video_url: `/${order}.mp4`,
    audio_start: order * 2, audio_end: order * 2 + 2,
  } as Scene);
  it("starts at the clicked scene and uses active takes in project order", () => {
    const first = scene(5);
    const { clips } = previewSequence(first, [scene(7), scene(1), { ...scene(6), project_id: 8 }, scene(6), first], 15.4);
    expect(clips.map(c => [c.src, c.start, c.end])).toEqual([
      ["/5.mp4", 10, 12], ["/6.mp4", 12, 14], ["/7.mp4", 14, 15.4],
    ]);
    expect([11.99, 12, 14, 15.4, 10].map(t => previewIndex(clips, t))).toEqual([0, 1, 2, 2, 0]);
  });
  it.each([
    {video_url: undefined}, {video_timing_stale: true}, {audio_start: 7.5}, {audio_start: 8.5},
    {assets: [{asset_type: "video", is_active: true, metadata_json: '{"audio_start":5,"audio_end":7}'}] as Scene["assets"]},
  ])("stops at a gap or incompatible take %o", changes => {
    const result = previewSequence(scene(2), [scene(3), { ...scene(4), ...changes }, scene(5)]);
    expect(result.clips.map(c => c.scene.order)).toEqual([2, 3]);
    expect(result.stop).toContain("4");
  });
  it("never jumps over a removed scene or starts on a stale take", () => {
    expect(previewSequence(scene(2), [scene(4)]).clips).toHaveLength(1);
    expect(previewSequence({...scene(2), video_timing_stale: true}, [scene(3)]).clips).toHaveLength(0);
  });
});
