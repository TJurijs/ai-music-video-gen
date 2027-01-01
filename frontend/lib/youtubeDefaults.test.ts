import { describe, expect, it } from "vitest";
import type { Project, Scene, Song } from "./types";
import { defaultPlaylist, initialAudience, initialVisibility, savedThumbnail, sceneMatches, tagLength, thumbnailAction, thumbnailChanged, youtubeLyrics, youtubeTags } from "./youtubeDefaults";

const project = { name: "Metro Remix", style: "cinematic", story_seed: "Two strangers sing a duet" } as Project;
const song = { title: "Имя твоё", lyrics: "Имя твоё — Любовь.\nИмя твоё — Прощай." } as Song;
const scene = { order: 4, lyrics_segment: "Имя твоё", description: "An empty train", video_prompt: "He reads a book" } as Scene;

describe("YouTube export", () => {
  it("only preselects a unique AI Music videos playlist for public uploads", () => {
    const items = [{ id: "p", name: "AI Music Videos" }, { id: "q", name: "Other" }];
    expect(defaultPlaylist(items, "public")).toBe("p");
    expect(defaultPlaylist(items, "private")).toBe("");
    expect(defaultPlaylist(items, "unlisted")).toBe("");
    expect(defaultPlaylist([...items, { id: "z", name: "AI Music videos" }], "public")).toBe("");
    expect(defaultPlaylist([], "public")).toBe("");
  });
  it("starts public with a general audience", () => {
    expect(initialVisibility).toBe("public");
    expect(initialAudience).toBe("general");
  });
  it("keeps the chosen thumbnail when opening an older export", () => {
    const file = { name: "cover.jpg" } as File;
    expect(savedThumbnail({ files: [file, { name: "unused.jpg" } as File] })).toBe(file);
    expect(savedThumbnail({ file })).toBe(file);
    expect(savedThumbnail({ files: [] })).toBeNull();
    expect(savedThumbnail()).toBeNull();
  });
  it("only offers YouTube updates for a new selection, including the first frame", async () => {
    const saved = {file: new File(["old"], "saved.jpg"), frameMs: 0};
    expect(await thumbnailChanged(saved, saved)).toBe(false);
    expect(await thumbnailChanged(saved, {file: null})).toBe(false);
    expect(await thumbnailChanged(saved, {file: new File(["recaptured"], "frame.jpg"), frameMs: 0})).toBe(false);
    expect(await thumbnailChanged(saved, {file: new File(["old"], "renamed.jpg")})).toBe(false);
    expect(await thumbnailChanged(saved, {file: new File(["new"], "saved.jpg"), frameMs: 1200})).toBe(true);
    expect(await thumbnailChanged({file: null}, saved)).toBe(true);
  });
  it("offers a manual retry only for the exact failed cover after reopening a video", async () => {
    const saved = {file: new File(["abc"], "frame.jpg"), frameMs: 0};
    const failedHash = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad";
    expect(await thumbnailAction(saved, saved, failedHash)).toBe("retry");
    expect(await thumbnailAction(saved, saved, null)).toBeNull();
    expect(await thumbnailAction(saved, saved, "different")).toBeNull();
    expect(await thumbnailAction(saved, {file:null}, failedHash)).toBeNull();
    expect(await thumbnailAction(saved, {file:new File(["xyz"], "frame.jpg")}, failedHash)).toBe("update");
  });
  it("uses the lyrics before transcription or scene fallbacks, without analysis errors", () => {
    expect(youtubeLyrics({ ...song, lyrics: song.lyrics + "\n\n[Analysis error: debug]" }, [scene])).toBe(song.lyrics);
    const words = [{ word: "Hello", start: 1, end: 2 }, { word: "there", start: 3.2, end: 4 }];
    expect(youtubeLyrics({ ...song, lyrics: undefined, transcription_json: JSON.stringify(words) }, [scene])).toBe("Hello\nthere");
    expect(youtubeLyrics({ ...song, lyrics: undefined, transcription_json: "invalid" }, [scene])).toBe("Имя твоё");
    expect(youtubeLyrics(undefined, [])).toBe("");
  });
  it("builds editable local suggestions from song language, subject and style", () => {
    const tags = youtubeTags(project, song, [scene], song.lyrics!).split(", ");
    expect(tags).not.toContain(song.title);
    expect(tags).not.toContain(project.name);
    expect(tags).toEqual(expect.arrayContaining(["AI music video", "русская песня", "duet", "metro", "love song", "remix"]));
    expect(tags).not.toContain("jazz");
    expect(youtubeTags({ ...project, style: "jazz club in monochrome" }, undefined, [], "")).toContain("jazz");
    expect(tagLength(tags)).toBeLessThanOrEqual(500);
    expect(tagLength(["two words", "one"])).toBe(15);
  });
  it("keeps generated titles and filename fallbacks out of tags", () => {
    const upload = { ...song, title: "Jazz Remix (34)", artist: "Violet" };
    const sameName = { ...project, name: upload.title };
    const tags = youtubeTags(sameName, upload, [], "").split(", ");
    expect(tags).toContain("Violet");
    expect(tags).not.toContain(upload.title);
    expect(tags).not.toContain("jazz");
    expect(youtubeTags(sameName, undefined, [], "")).not.toContain(upload.title);
    expect(youtubeTags({ ...project, style: "jazz" }, { ...song, title: "Jazz" }, [], "").split(", ")).not.toContain("jazz");
  });
  it("finds scenes by exact number, lyric spelling and action", () => {
    for (const q of ["4", "#4", "ТВОЕ", "твоё", "book", "train", ""]) expect(sceneMatches(scene, q)).toBe(true);
    expect(sceneMatches(scene, "44")).toBe(false);
    expect(sceneMatches(scene, "unknown")).toBe(false);
  });
});
