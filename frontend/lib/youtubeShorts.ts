import type { ShortCut, ShortRatio } from "./api";

export const maxShort = 180_000;
export const minShort = 1_000;

export function releaseTitle(live: string | undefined, uploaded: string | null | undefined, project: string) {
  return live?.trim() || uploaded?.trim() || project.trim();
}

export const shortHeights = {"9:16": 1920, "3:4": 1440, "4:5": 1350, "1:1": 1080} satisfies Record<ShortRatio, number>;

// object-fit: cover leaves extra picture on exactly one axis. Dragging the
// picture right reveals the left side, so the focus percentage decreases.
export function cropGeometry(sourceRatio: number, ratio: ShortRatio) {
  const scale = sourceRatio * shortHeights[ratio] / 1080;
  const vertical = scale < 1;
  return { vertical, overflow: vertical ? 1 / scale - 1 : scale - 1 };
}

export function dragFocus(initial: number, pixels: number, overflow: number) {
  return overflow > 0 ? clamp(initial - pixels * 100 / overflow, 0, 100) : initial;
}

export function shortPlaylist(items: { id: string; name: string }[]) {
  const normalized = (s: string) => s.trim().replace(/\s+/g, " ").toLowerCase();
  for (const name of ["ai music", "ai music videos"]) {
    const matches = items.filter(p => normalized(p.name) === name);
    if (matches.length) return matches.length === 1 ? matches[0].id : "";
  }
  return "";
}

export function clockMs(ms: number) {
  const tenths = Math.round(ms / 100);
  return Math.floor(tenths / 600) + ":" + String(Math.floor(tenths / 10) % 60).padStart(2, "0") + "." + tenths % 10;
}

export function parseMs(text: string) {
  const match = /^(?:(\d{1,4}):)?(\d{1,6}(?:[.,]\d{1,3})?)$/.exec(text.trim());
  if (!match) return null;
  const seconds = Number(match[2].replace(",", "."));
  if (match[1] && seconds >= 60) return null;
  return Math.round((Number(match[1] ?? 0) * 60 + seconds) * 1000);
}

const clamp = (n: number, min: number, max: number) => Math.min(max, Math.max(min, Math.round(n)));

export function moveCut(start: number, duration: number, total: number,
  framing: Pick<ShortCut, "focus" | "aspect_ratio" | "fit"> = {focus: 50, aspect_ratio: "9:16"}): ShortCut {
  const length = clamp(duration, minShort, Math.min(total, maxShort));
  const start_ms = clamp(start, 0, total - length);
  return { start_ms, end_ms: start_ms + length, focus: framing.focus, aspect_ratio: framing.aspect_ratio,
    ...(framing.fit ? {fit:true} : {}) };
}

export function trimCut(cut: ShortCut, edge: "start_ms" | "end_ms", time: number, total: number): ShortCut {
  const { start_ms: start, end_ms: end } = cut;
  return edge === "start_ms"
    ? { ...cut, start_ms: clamp(time, Math.max(0, end - maxShort), end - minShort) }
    : { ...cut, end_ms: clamp(time, start + minShort, Math.min(total, start + maxShort)) };
}

export function sameCut(a: ShortCut, b: ShortCut) {
  return a.start_ms === b.start_ms && a.end_ms === b.end_ms && a.focus === b.focus &&
    a.aspect_ratio === b.aspect_ratio && !!a.fit === !!b.fit;
}
