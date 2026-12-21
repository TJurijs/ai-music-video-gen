import { expect, it } from "vitest";
import { nextStep, stage } from "./studioWorkflow";
import { versionHref } from "./planVersions";

it("takes a ready song to the plan, then optional casting and generation", () => {
  expect(nextStep(stage.song, false, false, false)).toBeNull();
  expect(nextStep(stage.song, false, true, false)).toBe(2);
  expect(nextStep(stage.plan, false, true, false)).toBeNull();
  expect(nextStep(stage.plan, true, true, false)).toBe(3);
  expect(nextStep(stage.characters, true, true, false)).toBe(4);
  expect(nextStep(stage.generate, true, true, false)).toBeNull();
  expect(nextStep(stage.generate, true, true, true)).toBe(5);
  expect(nextStep(stage.export, true, true, true)).toBeNull();
});

it("supports early casting and keeps version links on the intended step", () => {
  expect(nextStep(stage.characters, false, true, false)).toBe(stage.plan);
  expect(nextStep(stage.characters, false, false, false)).toBe(stage.song);
  expect(versionHref(21, stage.plan, null)).toBe("/projects/21?step=2");
  expect(versionHref(21, stage.characters, 42)).toBe("/projects/21?step=3");
});
