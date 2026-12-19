import { describe, expect, it } from "vitest";
import { archivedPortraits, hasEarlierPlanMedia, portraitCover } from "./projectMedia";
import type { GenerationJob, Project, SceneAsset } from "./types";

describe("recovered project media", () => {
  it("uses the current plan’s active portrait as a cover", () => {
    const project = { id: 2, characters: [
      { project_id: 3, reference_image_url: "another.jpg" },
      { project_id: 2, portraits: [{ url: "inactive.jpg" }] },
      { project_id: 2, reference_image_url: "active.jpg" },
    ] } as Project;
    expect(portraitCover(project)).toBe("active.jpg");
    expect(portraitCover({ ...project, characters: [] })).toBeUndefined();
  });

  it("shows each local archived portrait once and excludes foreign, invalid and scene jobs", () => {
    const url = "/storage/2/characters/char_4_1778530089.jpg";
    const job = { project_id: 2, job_type: "image", status: "completed", result_url: url } as GenerationJob;
    expect(archivedPortraits(2, [
      job, job, { ...job, project_id: 3 }, { ...job, result_url: url.replace("/2/", "/3/") },
      { ...job, result_url: url + "/../test.png" }, { ...job, result_url: "https://example.com" + url },
    ])).toEqual([url]);
    expect(archivedPortraits(2, [
      { ...job, status: "failed" }, { ...job, scene_id: 3 }, { ...job, job_type: "video" },
    ])).toEqual([]);
  });

  it("shows the older-plan notice only while a restored version is active", () => {
    const take = { is_active: true, metadata_json: '{"recovered_from":"earlier_plan"}' } as SceneAsset;
    expect(hasEarlierPlanMedia([{ assets: [take] }])).toBe(true);
    expect(hasEarlierPlanMedia([{ assets: [
      { ...take, is_active: false }, { ...take, metadata_json: "{recovered_from" }, { ...take, metadata_json: "{}" },
    ] }])).toBe(false);
  });
});
