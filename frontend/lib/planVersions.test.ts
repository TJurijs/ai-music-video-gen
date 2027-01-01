import { describe, expect, it } from "vitest";
import { allVersionsCost, positionInScene, sceneAtPosition, selectedVersion, songPosition, versionHref } from "./planVersions";

it("opens the last created version and preserves an explicit older choice", () => {
  const versions = [{id: 6}, {id: 7}, {id: 9}];
  expect(selectedVersion(versions)?.id).toBe(9);
  expect(selectedVersion(versions, 6)?.id).toBe(6);
  expect(selectedVersion(versions, 8)?.id).toBe(9);
  expect(selectedVersion([])).toBeUndefined();
});

describe("export costs", () => {
  it("counts each version once, including versions with no recorded charges", () => {
    expect(allVersionsCost([0, 11.52, 10.4, 11.76].map(total_usd => ({ total_usd })))).toBe(33.68);
    expect(allVersionsCost([{ total_usd: 0 }])).toBe(0);
  });

  it("adds sub-cent charges before rounding for display", () => {
    expect(allVersionsCost([{ total_usd: 0.0061 }, { total_usd: 0.0062 }])).toBe(0.0123);
  });

  it("does not display an incomplete total", () => {
    expect(allVersionsCost([])).toBeNull();
    expect(allVersionsCost([{ total_usd: 1.5 }, undefined])).toBeNull();
  });
});

const first = { id: 7, audio_start: 28, audio_end: 32 };
const reply = { id: 8, audio_start: 32, audio_end: 36 };
const duet = { id: 37, audio_start: 28, audio_end: 36 };

describe("switching scene plans", () => {
  it("keeps the reply selected after a round trip through a combined scene", () => {
    const at = positionInScene(reply, null);
    expect(sceneAtPosition([duet], at)).toBe(duet.id);
    const back = positionInScene(duet, at);
    expect(sceneAtPosition([first, reply], back)).toBe(reply.id);
    expect(positionInScene(first, back)).toBe(28);
  });

  it("selects the shot that starts at a cut, and a later starting test when takes overlap", () => {
    expect(sceneAtPosition([first, reply], 31.999)).toBe(first.id);
    expect(sceneAtPosition([reply, first], 32)).toBe(reply.id);
    expect(sceneAtPosition([duet, reply], 32.375)).toBe(reply.id);
    expect(sceneAtPosition([reply, duet], 32.375)).toBe(reply.id);
  });

  it("leaves the normal Generate selection alone for missing times and gaps", () => {
    for (const search of ["", "?at=", "?at=-1", "?at=oops", "?at=Infinity", "?at= "]) {
      expect(songPosition(search)).toBeNull();
      expect(sceneAtPosition([first, reply], songPosition(search))).toBeNull();
    }
    expect(sceneAtPosition([reply], 30)).toBeNull();
    expect(sceneAtPosition([reply], 36)).toBeNull();
    expect(sceneAtPosition([], 0)).toBeNull();
  });

  it("preserves the workflow step and carries song time only for Generate", () => {
    expect(versionHref(13, 4, songPosition("?at=0"))).toBe("/projects/13?step=4&at=0");
    expect(versionHref(13, 4, songPosition("?step=4&at=32.375"))).toBe("/projects/13?step=4&at=32.375");
    expect(versionHref(13, 4, null)).toBe("/projects/13?step=4");
    for (const step of [1, 2, 3, 5]) expect(versionHref(12, step, 32)).toBe(`/projects/12?step=${step}`);
  });
});
