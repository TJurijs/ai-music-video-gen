import { describe, expect, it } from "vitest";
import { assemblyRanges, contiguousDoneSequence } from "./sceneSequence";
import type { Scene } from "./types";

function scene(id: number, order: number, status: Scene["status"]): Scene {
  return {
    id,
    project_id: 1,
    order,
    audio_start: order - 1,
    audio_end: order,
    duration: 1,
    status,
    video_model: "test",
    image_model: "test",
    resolution: "720p",
    align_to_beats: true,
    prompts_expanded: false,
    created_at: "2026-01-01T00:00:00Z",
  };
}

it("caps the last shot at the song end without scaling earlier cut positions", () => {
  const clips = [scene(1, 3, "done"), scene(2, 4, "done"), scene(3, 5, "done")];
  expect(assemblyRanges(clips, 2.4).map(({ start, end }) => [start, end]))
    .toEqual([[0, 1], [1, 2], [2, 2.4]]);
  expect(assemblyRanges(clips, 0).map(({ end }) => end)).toEqual([1, 2, 3]);
  expect(assemblyRanges(clips, 1.5).map(({ end }) => end)).toEqual([1, 1.5]);
});

describe("contiguousDoneSequence", () => {
  it("sorts scenes and returns only the finished prefix", () => {
    const result = contiguousDoneSequence([
      scene(3, 3, "done"),
      scene(1, 1, "done"),
      scene(2, 2, "pending"),
    ]);
    expect(result.orderedScenes.map((item) => item.order)).toEqual([1, 2, 3]);
    expect(result.doneScenes.map((item) => item.order)).toEqual([1]);
    expect(result.hasCompletedAfterGap).toBe(true);
  });

  it("stops at a previously rendered clip whose timing changed", () => {
    const result = contiguousDoneSequence([scene(1,1,"done"), {...scene(2,2,"done"),video_timing_stale:true}]);
    expect(result.doneScenes).toHaveLength(1);
    expect(result.hasCompletedAfterGap).toBe(false);
  });

  it("allows a normal partial prefix when nothing is complete after it", () => {
    const result = contiguousDoneSequence([
      scene(1, 1, "done"),
      scene(2, 2, "image_ready"),
    ]);
    expect(result.doneScenes).toHaveLength(1);
    expect(result.hasCompletedAfterGap).toBe(false);
  });
});
