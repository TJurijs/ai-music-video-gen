import { describe, expect, it } from "vitest";
import { assemblyElapsed, assemblyTime } from "./assemblyTime";

describe("assembly clock", () => {
  const start = Date.UTC(2026, 11, 24, 21, 50, 21, 31);

  it.each([
    "2026-12-24T21:50:21.031039",
    "2026-12-24T21:50:21.031+00:00",
    "2026-12-24T21:50:21.031Z",
    "2026-12-24T23:50:21.031+02:00",
    "2026-12-24T16:50:21.031-05:00",
  ])("times %s from the same instant regardless of local timezone", value => {
    expect(assemblyTime(value)).toBe(start);
    expect(assemblyElapsed(value, start + 45999)).toBe(45);
    expect(assemblyElapsed(value, start + 46000)).toBe(46);
  });

  it("handles missing, invalid and future start times", () => {
    expect(assemblyTime("invalid")).toBeNull();
    expect(assemblyElapsed(null, start)).toBe(0);
    expect(assemblyElapsed("invalid", start)).toBe(0);
    expect(assemblyElapsed("2026-12-24T21:50:22", start)).toBe(0);
  });
});
