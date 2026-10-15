import { describe, expect, it } from "vitest";
import { previewSongWindow } from "./scenePreview";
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
