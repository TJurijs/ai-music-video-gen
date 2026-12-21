import { describe, expect, it } from "vitest";
import { imageEstimate, imageGuideError, imagePriceLabel, imageProvider } from "./imageModels";
import type { ImageModel } from "./types";

const model: ImageModel = {
  name: "Editing", model_id: "image", price_per_image: 0.02, price_per_reference: 0.008,
  supports_reference_images: true, max_reference_images: 10,
};

describe("image guides", () => {
  it("distinguishes plan usage from a dollar estimate", () => {
    const connected = { ...model, provider: "codex" as const, billing: "plan" as const, price_per_image: 0 };
    expect(imagePriceLabel(connected, 2)).toBe("ChatGPT plan");
    expect(imageProvider(connected)).toContain("ChatGPT");
    expect(imagePriceLabel(model, 3)).toBe("~$0.044");
  });
  it("counts each reference and keeps meaningful fractional cents", () => {
    expect(imageEstimate(model)).toBe("0.02");
    expect(imageEstimate(model, 3)).toBe("0.044");
    expect(imageEstimate({ ...model, price_per_reference: 0, price_per_image: 0.0225 }, 6)).toBe("0.0225");
  });
  it("surfaces stale models and selections above a new model’s limit", () => {
    expect(imageGuideError(undefined, 0)).toMatch(/available/);
    expect(imageGuideError({ ...model, available: false, unavailable_reason: "Retired" }, 0)).toBe("Retired");
    expect(imageGuideError(model, 10)).toBeNull();
    expect(imageGuideError({ ...model, max_reference_images: 5 }, 7)).toContain("Remove 2 guides");
    expect(imageGuideError({ ...model, supports_reference_images: false }, 1)).toMatch(/text only/);
  });
});
