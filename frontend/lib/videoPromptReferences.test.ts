import { describe, expect, it } from "vitest";
import type { Scene, VideoModel } from "./types";
import { videoPromptReferenceIssue } from "./videoPromptReferences";

const model = (mode?: "o3" | "v3") => ({ name: mode ? `Kling ${mode}` : "Wan 3.0", fal_kling_mode: mode }) as VideoModel;
const scene = (prompt: string) => ({ video_prompt: prompt, visual_references: [
  { id: 1, role: "character", label: "Visitor", view: "front", usage: "video" },
] }) as Scene;

describe("provider-specific prompt references", () => {
  it("flags Image tags when switching away from O3, including to Kling V3", () => {
    expect(videoPromptReferenceIssue(scene("@Image1 exits the car"), model())).toContain("Kling reference notation");
    expect(videoPromptReferenceIssue(scene("@Image1 exits the car"), model("v3"))).toContain("Kling reference notation");
    expect(videoPromptReferenceIssue(scene("@Image1 exits the car"), model("o3"))).toBeNull();
  });
  it("flags stale tags when a lone image becomes a multi-view Element", () => {
    const s = scene("@Image1 exits the car");
    s.visual_references!.push({ ...s.visual_references![0], id: 2, view: "additional" });
    expect(videoPromptReferenceIssue(s, model("o3"))).toContain("no matching reference");
    s.video_prompt = "@Element1 exits the car";
    expect(videoPromptReferenceIssue(s, model("o3"))).toBeNull();
    expect(videoPromptReferenceIssue(s, model("v3"))).toBeNull();
    expect(videoPromptReferenceIssue(s, model())).toContain("Kling reference notation");
  });
  it("rejects unbound and zero indices while leaving ordinary character names portable", () => {
    expect(videoPromptReferenceIssue(scene("@Image2 moves"), model("o3"))).toContain("no matching reference");
    expect(videoPromptReferenceIssue(scene("@Image0 moves"), model("o3"))).toContain("no matching reference");
    expect(videoPromptReferenceIssue(scene("Visitor exits the car"), model())).toBeNull();
  });
});
