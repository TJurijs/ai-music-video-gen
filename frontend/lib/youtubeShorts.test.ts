import { describe, expect, it } from "vitest";
import { clockMs, cropGeometry, dragFocus, moveCut, parseMs, releaseTitle, sameCut, shortPlaylist, trimCut } from "./youtubeShorts";

describe("YouTube Shorts", () => {
  it("copies the current full video title and keeps credits even on fallback", () => {
    const title = "Я пришёл к старику берберу - Поэт | Official video";
    expect(releaseTitle(title, "Earlier", "Project")).toBe(title);
    expect(releaseTitle(undefined, title, "Project")).toBe(title);
    expect(releaseTitle(undefined, null, "A — B")).toBe("A — B");
    expect(releaseTitle(undefined, null, "a".repeat(110))).toHaveLength(110);
  });
  it("moves the image in the drag direction within each frame", () => {
    expect(cropGeometry(16/9, "1:1").vertical).toBe(false);
    expect(cropGeometry(9/16, "4:5").vertical).toBe(true);
    expect(cropGeometry(9/16, "9:16").overflow).toBe(0);
    expect(dragFocus(50, 25, 100)).toBe(25);
    expect(dragFocus(25, -300, 100)).toBe(100);
    expect(dragFocus(50, 300, 100)).toBe(0);
    expect(dragFocus(50, 20, 0)).toBe(50);
  });
  it("prefers AI Music and also recognizes AI Music Videos, avoiding guesses", () => {
    const a = { name: " AI  Music ", id: "ai" };
    const b = { name: "AI Music videos", id: "b" };
    expect(shortPlaylist([b, a])).toBe("ai");
    expect(shortPlaylist([b])).toBe("b");
    expect(shortPlaylist([a, { ...a, id: "another" }])).toBe("");
    expect(shortPlaylist([{ name: "my AI music", id: "a" }])).toBe("");
  });
  it("moves the range together and trims either edge within bounds", () => {
    const range = moveCut(41000, 30000, 126000, {focus: 30, aspect_ratio: "4:5"});
    expect(range).toEqual({start_ms: 41000, end_ms: 71000, focus: 30, aspect_ratio: "4:5"});
    expect(moveCut(125000, 30000, 126000)).toEqual({start_ms: 96000, end_ms: 126000, focus: 50, aspect_ratio: "9:16"});
    expect(moveCut(400, 30000, 12000, range)).toEqual({start_ms: 0, end_ms:12000, focus: 30, aspect_ratio: "4:5"});
    expect(trimCut(range, "start_ms", 42000, 126000).aspect_ratio).toBe("4:5");
    expect(sameCut(range, {...range, aspect_ratio:"9:16"})).toBe(false);
    expect(sameCut(range, {...range, fit:true})).toBe(false);
    expect(moveCut(2000,3000,6000,{...range,fit:true}).fit).toBe(true);
    expect(moveCut(-1000, 190000, 200000).end_ms).toBe(180000);
    expect(trimCut(range, "start_ms", 90000, 126000).start_ms).toBe(70000);
    expect(trimCut(range, "end_ms", 30000, 126000).end_ms).toBe(42000);
    expect(trimCut(range, "end_ms", 200000, 126000).end_ms).toBe(126000);
    expect(trimCut(range, "end_ms", 400000, 500000).end_ms).toBe(221000);
    expect(sameCut(range, {...range, focus: 31})).toBe(false);
    expect(sameCut(range, {...range, start_ms: 41100})).toBe(false);
    expect(sameCut(range, {...range, end_ms: 71100})).toBe(false);
    expect(sameCut(range, {...range})).toBe(true);
  });
  it("accepts minutes, seconds and tenths for exact trims", () => {
    expect(parseMs("1:04.2")).toBe(64200);
    expect(parseMs("64,2")).toBe(64200);
    expect(parseMs("0:65")).toBeNull();
    expect(parseMs("no")).toBeNull();
    expect(clockMs(64200)).toBe("1:04.2");
    expect(clockMs(59999)).toBe("1:00.0");
  });
});
