import { describe, expect, it } from "vitest";
import { lengthLabel } from "../../../lib/modelComparison";
import { hasSavedPrefix, nearestLength, timecode, timelineSummary } from "./planTools";

const cut = (order: number, audio_start: number, audio_end: number) => ({ order, audio_start, audio_end });

describe("Scene plan timing", () => {
  it("counts a padded ending once and reports how much export will trim", () => {
    expect(timelineSummary([cut(1, 0, 118), cut(2, 118, 128)], 127.6))
      .toMatchObject({ complete: true, label: "Full song · trim 0.4s on export" });
    expect(timecode(127.6)).toBe("2:07.6");
  });

  it("does not mistake an equal sum of clip lengths for a continuous timeline", () => {
    expect(timelineSummary([cut(1, 0, 10), cut(2, 9.5, 19.5)], 20))
      .toMatchObject({ complete: false, label: "0.5s overlap before scene 2" });
    expect(timelineSummary([cut(1, 0, 10), cut(2, 11, 21)], 20))
      .toMatchObject({ complete: false, label: "1s gap before scene 2" });
    expect(timelineSummary([cut(1, 0, 10), cut(2, 10, 20)], 9).complete).toBe(false);
  });

  it("resumes only a contiguous matching prefix of a saved plan", () => {
    expect(hasSavedPrefix([cut(1, 0, 3), cut(2, 3, 10)], [3, 7, 5])).toBe(true);
    expect(hasSavedPrefix([cut(1, 0, 3), cut(3, 3, 10)], [3, 7, 5])).toBe(false);
    expect(hasSavedPrefix([cut(1, 0, 3), cut(2, 4, 10)], [3, 7, 5])).toBe(false);
    expect(hasSavedPrefix([cut(1, 0, 3)], [3])).toBe(false);
  });

  it("keeps gaps in discrete routes and compresses long takes", () => {
    expect(lengthLabel([5, 8, 10])).toBe("5, 8, 10s");
    expect(nearestLength([5, 8, 10], 7)).toBe(8);
    expect(lengthLabel(Array.from({ length: 896 }, (_, n) => n + 5))).toBe("5–900s");
  });
});
