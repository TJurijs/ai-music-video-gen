import type { ModelsConfig, Scene, VisualInputCrop, VisualInputPurpose, VisualReferenceRole, VisualReferenceUsage } from "./types";
import { videoCapabilities, videoProviderLabel } from "./videoModels";

/** A pinned ending can differ from every image version, even in its source scene. */
export function initialFrameSource(scene: Scene, scenes: Scene[], purpose: VisualInputPurpose) {
  if (purpose === "last_frame" && scene.target_end_frame_url) {
    return { kind: "scene_end" as const, id: scene.id };
  }
  const still = (purpose === "last_frame" && scenes.find(s => s.order === scene.order + 1 && s.reference_image_url))
    || (purpose !== "reference" && scene.reference_image_url && scene)
    || scenes.find(s => s.id !== scene.id && s.reference_image_url)
    || scenes.find(s => s.reference_image_url);
  return { kind: still ? "scene_image" as const : "upload" as const, id: still?.id ?? null };
}

/** Explain the actual saved route; never silently switch mode or drop an image. */
export function visualInputUnavailableReason(
  scene: Scene, models: ModelsConfig, purpose: VisualInputPurpose,
  role: VisualReferenceRole, usage: VisualReferenceUsage,
): string | null {
  const model = models.video[scene.video_model];
  const route = videoCapabilities(model, !!scene.audio_sync_enabled, scene.video_reference_mode || "frame");
  const provider = videoProviderLabel(route.provider);
  const videoName = model ? `${model.name} · ${provider}` : "The selected video model";
  if (purpose === "first_frame") {
    if (model?.available === false) return `${videoName} is unavailable. Choose another video model in Settings & inputs.`;
    return route.firstFrame ? null : `${videoName} does not accept an exact first frame in this mode. Choose a frame-capable mode in Settings & inputs, or use this image as a reference.`;
  }
  if (purpose === "last_frame") {
    if (model?.available === false) return `${videoName} is unavailable. Choose another video model in Settings & inputs.`;
    return route.lastFrame ? null : `${videoName} does not accept a last-frame target in this mode. Change the model or input mode in Settings & inputs.`;
  }
  if (usage !== "video") {
    const imageModel = models.image[scene.image_model];
    if (!imageModel || imageModel.available === false || imageModel.supports_reference_images === false) {
      return "The selected image model does not accept reference images. Choose another image model in Settings & inputs.";
    }
  }
  if (usage !== "image") {
    if (!model || model.available === false) return `${videoName} is unavailable. Choose another video model in Settings & inputs.`;
    if (role === "location" && ((model.fal_kling_mode && model.fal_kling_mode !== "o3") || !route.imageReferences)) {
      return `${videoName} does not accept separate location images in this mode. Use this reference to compose the still, then animate that first frame.`;
    }
    if (role === "character" && !route.characterReferences) {
      return `${videoName} does not accept separate character images in this mode. Change the input mode, or include the character when generating the still.`;
    }
  }
  return null;
}

/** Pointer positions are fractions of the displayed image, independent of pixels. */
export function cropFromPoints(start: { x: number; y: number }, end: { x: number; y: number }): VisualInputCrop | undefined {
  const clamp = (value: number) => Math.min(1, Math.max(0, value));
  const x = clamp(Math.min(start.x, end.x));
  const y = clamp(Math.min(start.y, end.y));
  const width = clamp(Math.max(start.x, end.x)) - x;
  const height = clamp(Math.max(start.y, end.y)) - y;
  if (width < 0.01 || height < 0.01) return undefined;
  return { x, y, width, height };
}

export function frameTime(seconds: number): string {
  const safe = Number.isFinite(seconds) ? Math.round(Math.max(0, seconds) * 100) / 100 : 0;
  const minutes = Math.floor(safe / 60);
  return `${String(minutes).padStart(2, "0")}:${(safe % 60).toFixed(2).padStart(5, "0")}`;
}
