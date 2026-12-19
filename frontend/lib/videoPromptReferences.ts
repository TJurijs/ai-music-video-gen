import type { Scene, VideoModel } from "./types";
import { klingReferenceInputs } from "./visualReferenceReadiness";

/** Saved provider tags must not silently carry into a different model or input binding. */
export function videoPromptReferenceIssue(scene: Scene, model?: VideoModel): string | null {
  if (!model) return null;
  const tags = [...new Set((scene.video_prompt || scene.description || "").match(/@(Image|Element)\d+\b/g) || [])];
  const incompatible = tags.filter(tag => tag.startsWith("@Image") ? model.fal_kling_mode !== "o3" : !model.fal_kling_mode);
  if (incompatible.length) return `Review video prompt: ${incompatible.join(", ")} uses Kling reference notation that ${model.name} cannot use in this app. Replace the tags with character/location names and review the selected model's reference inputs before generating.`;
  if (!tags.length || !model.fal_kling_mode) return null;
  const { images, elements } = klingReferenceInputs(scene, model);
  const elementCount = elements.length + (scene.kling_elements || []).length;
  const missing = tags.filter(tag => {
    const count = tag.startsWith("@Image") ? images.length : elementCount;
    const number = Number(tag.match(/\d+$/)?.[0]);
    return number < 1 || number > count;
  });
  return missing.length ? `Review video prompt: ${missing.join(", ")} has no matching reference in the current inputs. Update the prompt after changing reference images or character Elements.` : null;
}
