import type { Scene } from "@/lib/types";
import { fmt } from "./generate/shared";

export const seconds = (value: number) => Number(value.toFixed(3));
export function timecode(value: number) {
  const rounded = seconds(value);
  return fmt(rounded) + (rounded % 1 ? seconds(rounded % 1).toString().slice(1) : "");
}

export function nearestLength(lengths: number[], wanted: number) {
  return lengths.reduce((best, value) =>
    Math.abs(value - wanted) < Math.abs(best - wanted) ? value : best, lengths[0] ?? wanted);
}

export function timingOffset(start: number, previousEnd: number) {
  const diff = seconds(start - previousEnd);
  return Math.abs(diff) <= 0.001 ? "" : `${Math.abs(diff)}s ${diff > 0 ? "gap" : "overlap"}`;
}

type Cut = Pick<Scene, "order" | "audio_start" | "audio_end">;

/** Song coverage is defined by the actual cuts, not the sum of render lengths. */
export function timelineSummary(scenes: Cut[], songDuration: number) {
  const last = scenes.at(-1);
  const end = last?.audio_end || 0;
  const breaks = scenes.flatMap((scene, i) => {
    const issue = timingOffset(scene.audio_start, scenes[i - 1]?.audio_end || 0);
    return issue ? [{ index: i, issue }] : [];
  });
  const tail = seconds(end - songDuration);
  if (breaks.length) {
    const { issue, index } = breaks[0];
    const label = index ? `${issue} before scene ${scenes[index].order}` : `Starts ${timecode(scenes[0].audio_start)} into song`;
    return { breaks, complete: false, label: label + (breaks.length > 1 ? ` · ${breaks.length - 1} more` : "") };
  }
  if (!songDuration) return { breaks, complete: false, label: `${timecode(end)} planned` };
  if (last && last.audio_start >= songDuration) return { breaks, complete: false, label: "Scenes extend beyond the song" };
  if (tail < 0) return { breaks, complete: false, label: `${timecode(-tail)} remaining` };
  return { breaks, complete: true, label: tail ? `Full song · trim ${tail}s on export` : "Full song" };
}

export function hasSavedPrefix(scenes: Cut[], durations: number[]) {
  let start = 0;
  return !!scenes.length && durations.length > scenes.length && scenes.every((scene, index) => {
    const end = start + durations[index];
    const matches = scene.order === index + 1 && scene.audio_start === start && scene.audio_end === end;
    start = end;
    return matches;
  });
}
