import type { Project, Scene, SceneVisualReference, VideoModel } from "./types";
import { usesSongAudio, videoCapabilities } from "./videoModels";
import { textMentionsCharacter } from "../components/studio/cells/generate/shared";

export const videoVisualReferences = (scene: Scene) =>
  (scene.visual_references || []).filter(reference => reference.usage !== "image");

export const referenceName = (name: string) => name.trim().replace(/\s+/g, " ").toLocaleLowerCase();

export function implicitReferenceCharacters(scene: Scene, project: Project | undefined, usage: "image" | "video") {
  const names = new Set((scene.visual_references || []).filter(reference => reference.role === "character"
    && (reference.usage === usage || reference.usage === "both")).map(reference => referenceName(reference.label)));
  const text = `${scene.description || ""} ${scene.image_prompt || ""} ${scene.video_prompt || ""}`;
  return (project?.characters || []).filter(character => !names.has(referenceName(character.name)) && textMentionsCharacter(text, character.name));
}

export function videoReferenceRoleIssue(scene: Scene, model: VideoModel | undefined, role: SceneVisualReference["role"]): string | null {
  const route = videoCapabilities(model, usesSongAudio(model, scene.audio_sync_enabled), scene.video_reference_mode);
  if (model?.fal_kling_mode) return role === "character" || model.fal_kling_mode === "o3" ? null : "Kling V3 accepts character Elements, not separate location images. Use this reference to generate the still first.";
  if (role === "character" ? route.characterReferences : route.imageReferences) return null;
  return "This video mode cannot receive separate references. Use them for the still, or change the model/input mode in Settings & inputs.";
}

/** A single O3 front view is an individual image; adding extra views creates an Element. */
export function klingReferenceInputs(scene: Scene, model?: VideoModel) {
  const references = videoVisualReferences(scene);
  const groups = new Map<string, SceneVisualReference[]>();
  references.filter(reference => reference.role === "character").forEach(reference => {
    const key = referenceName(reference.label);
    groups.set(key, [...(groups.get(key) || []), reference]);
  });
  const images = model?.fal_kling_mode === "o3" ? references.filter(reference => reference.role === "location"
    || (reference.view === "front" && groups.get(referenceName(reference.label))?.length === 1)) : [];
  const individualIds = new Set(images.map(reference => reference.id));
  const elements = [...groups.values()].filter(views => !individualIds.has(views[0].id));
  return { images, elements };
}

/** Useful immediate hints; backend validates file contents and provider contracts before submission. */
export function visualReferenceReadiness(scene: Scene, project: Project, model: VideoModel): string | null {
  const references = videoVisualReferences(scene);
  for (const reference of references) {
    const issue = videoReferenceRoleIssue(scene, model, reference.role);
    if (issue) return `${reference.label}: ${issue}`;
  }
  if (model.fal_kling_mode) {
    const { images, elements } = klingReferenceInputs(scene, model);
    if (elements.length + (scene.kling_elements || []).length > 3) return "Kling accepts up to 3 multi-view character Elements.";
    if (model.fal_kling_mode === "o3" && images.length + elements.length + (scene.kling_elements || []).length > 4)
      return "This O3 workflow accepts up to 4 individual images and Elements total. Set some references to Still only or remove them.";
    for (const views of elements) {
      if (!referenceName(views[0].label)) return "Give each character reference a name.";
      if (views.filter(view => view.view === "front").length !== 1 || views.filter(view => view.view === "additional").length < 1 || views.length > 4)
        return `${views[0].label} needs one front view and 1–3 additional views for Kling. Use Add image with the same character name.`;
    }
    return null;
  }
  const route = videoCapabilities(model, usesSongAudio(model, scene.audio_sync_enabled), scene.video_reference_mode);
  const namedCount = route.characterReferences ? implicitReferenceCharacters(scene, project, "video").filter(character => character.reference_image_url).length : 0;
  const sceneGuide = scene.chain_from_prev ? project.scenes?.find(s => s.order === scene.order - 1)?.extracted_last_frame_url : scene.reference_image_url;
  const count = references.length + namedCount + (route.mode === "audio" && route.imageReferences && sceneGuide ? 1 : 0);
  if (route.maxReferenceImages != null && count > route.maxReferenceImages)
    return `${count} video reference images selected; this mode accepts ${route.maxReferenceImages}. Set some references to Still only or remove them.`;
  return null;
}
