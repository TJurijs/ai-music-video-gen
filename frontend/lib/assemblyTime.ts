/** Older servers returned UTC without a zone, which Date.parse treats as local time. */
export function assemblyTime(value?: string | null): number | null {
  if (!value) return null;
  const iso = /(?:Z|[+-]\d{2}:?\d{2})$/i.test(value) ? value : value + "Z";
  const time = Date.parse(iso);
  return Number.isFinite(time) ? time : null;
}

export function assemblyElapsed(startedAt: string | null | undefined, now: number): number {
  const start = assemblyTime(startedAt);
  return start === null ? 0 : Math.max(0, Math.floor((now - start) / 1000));
}
