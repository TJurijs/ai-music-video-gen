import type { ImageModel } from "./types";

/** Match server-side fixed input fees. Token rates remain estimates. */
export function imageEstimate(model: ImageModel, references = 0): string {
  const price = model.price_per_image + references * (model.price_per_reference ?? 0);
  return price.toFixed(4).replace(/(\.\d{2})0{2}$/, "$1").replace(/(\.\d{3})0$/, "$1");
}

export function imagePriceLabel(model: ImageModel, references = 0): string {
  return model.billing === "plan" ? "ChatGPT plan" : "~$" + imageEstimate(model, references);
}

export function imageProvider(model?: ImageModel): string {
  return model?.provider === "codex" ? "ChatGPT via Codex" : "OpenRouter";
}

export function imageGuideError(model: ImageModel | undefined, count: number): string | null {
  if (!model || model.available === false) {
    return model?.unavailable_reason || "Choose an available image model before generating.";
  }
  if (!count) return null;
  if (!model.supports_reference_images) return "This model takes text only. Clear the guides or choose another model.";
  const limit = model.max_reference_images;
  if (limit == null || count <= limit) return null;
  const excess = count - limit;
  return `${model.name} accepts up to ${limit} images. Remove ${excess} guide${excess === 1 ? "" : "s"} or choose another model.`;
}
