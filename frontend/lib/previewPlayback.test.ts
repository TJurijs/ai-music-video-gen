import { afterEach, expect, it, vi } from "vitest";
import { createPreviewPlayback } from "./previewPlayback";
import type { Scene } from "./types";

class Media extends EventTarget {
  currentTime = 0;
  duration = 2;
  paused = true;
  muted = false;
  seeking = false;
  ended = false;
  readyState = 4;
  playbackRate = 1;
  error: string | null = null;
  private source = "";
  set src(value: string) {
    this.source = value;
    this.error = null;
    this.currentTime = 0;
    this.ended = false;
  }
  getAttribute() { return this.source; }
  play = vi.fn(async () => { this.paused = false; });
  pause = vi.fn(() => { this.paused = true; });
}

function setup(chained: number[] = []) {
  let tick: (() => void) | null = null;
  vi.stubGlobal("requestAnimationFrame", (fn: () => void) => { tick = fn; return 1; });
  vi.stubGlobal("cancelAnimationFrame", () => { tick = null; });
  const clips = [10, 12, 14].map(start => ({
    scene: {id: start, order: start / 2, chain_from_prev: chained.includes(start)} as Scene,
    start, end: start + 2, src: start + ".mp4",
  }));
  const [song, a, b] = [new Media(), new Media(), new Media()];
  const state = vi.fn(), index = vi.fn();
  const controller = createPreviewPlayback(clips, song as unknown as HTMLAudioElement,
    [a, b] as unknown as [HTMLVideoElement, HTMLVideoElement], index, state);
  controller.seek(10);
  controller.play();
  return { song, a, b, controller, state, index, step: () => tick?.() };
}
afterEach(() => vi.unstubAllGlobals());

it("preloads both sides of a linked cut and keeps unrelated takes direct", () => {
  const { song, a, b, step } = setup([12]);
  expect(a.getAttribute()).toBe("/api/scenes/10/autoplay?source=10.mp4");
  expect(b.getAttribute()).toBe("/api/scenes/12/autoplay?source=12.mp4");
  song.currentTime = 12;
  step();
  step();
  expect(a.getAttribute()).toBe("14.mp4");
  expect(song.play).toHaveBeenCalledTimes(1);
  expect(song.pause).not.toHaveBeenCalled();
});

it("falls back once to the selected take when a matched preview fails", () => {
  const { song, a, b, controller, state, step } = setup([10, 14]);
  expect(a.getAttribute()).toBe("/api/scenes/10/autoplay?source=10.mp4");
  expect(b.getAttribute()).toBe("/api/scenes/12/autoplay?source=12.mp4");
  b.error = "stale";
  step();
  expect(b.getAttribute()).toBe("12.mp4");
  expect(b.paused && b.muted).toBe(true);
  song.currentTime = 12;
  step();
  expect(song.pause).not.toHaveBeenCalled();
  controller.seek(14.5);
  expect(a.getAttribute()).toBe("/api/scenes/14/autoplay?source=14.mp4");
  a.error = "missing";
  step();
  expect(a.getAttribute()).toBe("14.mp4");
  expect(a.currentTime).toBe(0.5);
  expect(song.currentTime).toBe(14.5);
  a.error = "missing";
  step();
  expect(state).toHaveBeenLastCalledWith("paused", expect.stringContaining("scene 7"));
});

it("preloads one muted picture, hands off on song time and stops cleanly", () => {
  const { song, a, b, controller, state, index, step } = setup();
  expect([a.getAttribute(), b.getAttribute()]).toEqual(["10.mp4", "12.mp4"]);
  expect(a.muted && b.muted && b.paused).toBe(true);
  a.duration = 2.5;
  song.currentTime = 12.004;
  step();
  expect(index).toHaveBeenLastCalledWith(1);
  expect([a.paused, b.paused, song.paused]).toEqual([true, false, false]);
  step();
  expect(a.getAttribute()).toBe("14.mp4");
  b.currentTime = b.duration = 1.8;
  b.paused = b.ended = true;
  song.currentTime = 13.95;
  step();
  expect(b.play).toHaveBeenCalledTimes(1);
  song.currentTime = 14;
  step();
  expect(index).toHaveBeenLastCalledWith(2);
  expect(song.play).toHaveBeenCalledTimes(1);
  expect(song.pause).not.toHaveBeenCalled();
  song.currentTime = 16;
  step();
  expect(state).toHaveBeenLastCalledWith("ended", undefined);
  expect(a.paused && b.paused && song.paused).toBe(true);
  controller.play();
  expect(song.currentTime).toBe(10);
  controller.dispose();
  expect(a.paused && b.paused && song.paused).toBe(true);
  expect(step()).toBeUndefined();
});

it("waits at a slow cut without losing the previous picture, then resumes", () => {
  const { song, a, b, state, index, step } = setup();
  b.readyState = 1;
  song.currentTime = 12;
  step();
  expect(song.paused && a.paused && b.paused).toBe(true);
  expect(index).toHaveBeenLastCalledWith(0);
  expect(a.getAttribute()).toBe("10.mp4");
  expect(state).toHaveBeenLastCalledWith("waiting", undefined);
  b.readyState = 4;
  step();
  expect(index).toHaveBeenLastCalledWith(1);
  expect(song.paused || b.paused).toBe(false);
  expect(song.currentTime).toBe(12);
});

it("rewinds the hidden incoming clip before replaying a cut", () => {
  const { song, b, controller, step } = setup();
  song.currentTime = 12;
  step();
  song.currentTime = 13;
  b.currentTime = 1;
  b.playbackRate = 1.06;
  controller.seek(10.5);
  step();
  expect([b.paused, b.currentTime, b.playbackRate]).toEqual([true, 0, 1]);
  song.currentTime = 12;
  step();
  expect(b.paused).toBe(false);
  expect(song.pause).not.toHaveBeenCalled();
});

it("keeps the song clock steady and lets the picture catch up", () => {
  const { song, a, step } = setup();
  song.currentTime = 11;
  a.currentTime = 0.95;
  step();
  expect(a.playbackRate).toBeGreaterThan(1);
  a.currentTime = 0.999;
  step();
  expect(a.playbackRate).toBe(1);
  expect(song.currentTime).toBe(11);
  expect(song.pause).not.toHaveBeenCalled();
});

it("seeks across cuts while paused and reports failed media without playing through it", () => {
  const { song, a, b, controller, state, index, step } = setup();
  controller.pause();
  controller.seek(14.5);
  expect([a.currentTime, a.paused, song.paused]).toEqual([0.5, true, true]);
  expect(index).toHaveBeenLastCalledWith(2);
  controller.seek(12.75);
  expect(b.currentTime).toBe(0.75);
  controller.play();
  b.error = "missing";
  step();
  expect(state).toHaveBeenLastCalledWith("paused", expect.stringContaining("scene 6"));
  expect(a.paused && b.paused && song.paused).toBe(true);
});
