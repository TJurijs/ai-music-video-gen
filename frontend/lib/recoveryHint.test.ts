import { expect, it } from "vitest";
import { recoveryHint } from "./recoveryHint";

it("identifies a fal prompt violation even with a billing-like request ID", () => {
  const result = recoveryHint('fal result (422) for request 01a15fbf-517a0b402775 {"msg":"prompt: size must be between 0 and 2500","input":{"prompt":"credits"}}');
  expect(result).toContain("2500 characters");
});
it("distinguishes real payment and rate limits from arbitrary digits", () => {
  expect(recoveryHint("HTTP 402")).toContain("credits");
  expect(recoveryHint("Provider failed (429)")).toContain("busy");
  expect(recoveryHint("Interrupted request 402abcdef429")).toContain("Resume");
});
