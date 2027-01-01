import type { GenerationJob, ModelsConfig, Project, Scene } from "./types";
import { textMentionsCharacter } from "../components/studio/cells/generate/shared";
import { audioUsesFirstFrame, usesSongAudio, videoCapabilities } from "./videoModels";
import { visualReferenceReadiness, videoVisualReferences } from "./visualReferenceReadiness";
import { videoPromptReferenceIssue } from "./videoPromptReferences";

export type SceneFilter = "all" | "attention" | "running" | "stills" | "videos" | "updated" | "complete";

export function singleGenerationForce(scene: Scene, phase: "image" | "video" | "all", requested: boolean, resuming: boolean): boolean {
  if (resuming && phase !== "image") return false;
  return requested || (phase !== "image" && scene.status === "done");
}

export function isSceneBusy(scene: Scene): boolean {
  return !!scene.generation_run_id || ["generating_image", "generating_video"].includes(scene.status);
}

// A playable take can still predate edits. Keep this separate from timing
// errors and from unfinished work, so normal batches never replace it.
export function hasVideoUpdates(scene: Scene): boolean {
  if (scene.status !== "done" || scene.video_timing_stale || isSceneBusy(scene)) return false;
  const take = scene.assets?.find(asset => asset.asset_type === "video" && asset.is_active);
  if (!take) return false;

  // Older takes have no prompt snapshot. Compare the active revision with
  // the last saved prompt before the take, including edits reverted by typing.
  const versions = scene.prompt_versions?.filter(v => v.prompt_type === "video") ?? [];
  const current = versions.find(v => v.is_active);
  if (current && current.created_at > take.created_at) {
    const previous = versions.filter(v => v.created_at <= take.created_at)
      .sort((a, b) => b.created_at.localeCompare(a.created_at))[0];
    if (current.text.trim() !== previous?.text.trim()) {
      if (take.model_used !== "uploaded") return true;
      // An edit of a Studio take can be regenerated from a new motion
      // prompt. Keep unrelated imports out of the paid batch.
      try {
        const source = JSON.parse(take.metadata_json || "{}")?.source_asset_id;
        return scene.assets?.some(a => a.id === source && a.asset_type === "video"
          && !!a.model_used && a.model_used !== "uploaded") ?? false;
      } catch {
        return false;
      }
    }
  }
  if (take.model_used === "uploaded" || !take.metadata_json) return false;
  try {
    const recorded = JSON.parse(take.metadata_json);
    if (typeof recorded?.target_end_frame_used === "boolean" &&
        recorded.target_end_frame_used !== !!(scene.target_end_frame_url || scene.target_end_frame_path)) return true;
    if (recorded?.target_end_frame_path && scene.target_end_frame_path &&
        recorded.target_end_frame_path !== scene.target_end_frame_path) return true;
    if (recorded?.reference_mode === "frame" && !recorded.chained_from && !scene.chain_from_prev) {
      const first = scene.assets?.find(asset => asset.asset_type === "image" && asset.is_active);
      if (first && first.created_at > take.created_at) return true;
    }
  } catch {
    // Historical uploads may have incomplete provider metadata.
  }
  return false;
}

export function isVideoComplete(scene: Scene): boolean {
  return scene.status === "done" && !scene.video_timing_stale && !isSceneBusy(scene) && !hasVideoUpdates(scene);
}

export function hasResumableVideoJob(jobs: GenerationJob[]): boolean {
  return jobs.some((job) => job.job_type === "video"
    && (!!job.external_id || (job.provider === "fal" && !!job.request_json))
    && job.status === "running" && ["fal", "openrouter"].includes(job.provider));
}

function hasVideoReferences(scene: Scene, project: Project) {
  const text = [scene.description, scene.image_prompt, scene.video_prompt].join(" ");
  return videoVisualReferences(scene).length > 0 || project.characters?.some(
    character => !!character.reference_image_url && textMentionsCharacter(text, character.name));
}

/** Client hints only; the server preflight remains authoritative before every submission. */
export function videoReadinessReason(scene: Scene, project: Project, models?: ModelsConfig): string | null {
  if (!models) return "Loading available models…";
  const model = models.video[scene.video_model];
  if (!model) return "This video model has retired. Choose another in Settings & inputs for new renders.";
  if (model.available === false) return model.unavailable_reason || "This video model is unavailable. Choose another model.";
  const route = videoCapabilities(model, !!scene.audio_sync_enabled, scene.video_reference_mode);
  if ((scene.target_end_frame_path || scene.target_end_frame_url) && !route.lastFrame)
    return "This mode cannot use the saved last frame. Remove the target or choose a compatible mode.";
  if ((scene.target_end_frame_path || scene.target_end_frame_url) && route.endFrameMaxSeconds && scene.audio_end - scene.audio_start > route.endFrameMaxSeconds)
    return "Shorten this scene to " + route.endFrameMaxSeconds + "s or remove the last frame.";
  if (model.routes && !model.routes.some(r => r.mode === route.mode))
    return "Select an available video input mode before generating.";
  const promptIssue = videoPromptReferenceIssue(scene, model);
  if (promptIssue) return promptIssue;
  const referenceIssue = visualReferenceReadiness(scene, project, model);
  if (referenceIssue) return referenceIssue;
  if (model.fal_kling_mode && (scene.kling_elements || []).some(e => !e.frontal_asset_id || !e.reference_asset_ids.length)) return "Choose a front view and an additional view for each Kling Element in Settings & inputs.";
  const duration = Math.round(scene.audio_end - scene.audio_start);
  const audioSync = usesSongAudio(model, scene.audio_sync_enabled);
  if (!route.durations.includes(duration)) return `${model.name} cannot render ${duration}s in this mode. Choose a compatible video model or enable song sync.`;
  if (route.aspects && !route.aspects.includes(project.aspect_ratio)) return `${model.name} does not support this project's ${project.aspect_ratio} aspect ratio.`;
  if (route.resolutions && !route.resolutions.includes(scene.resolution)) return `Choose a supported resolution for ${model.name}.`;
  const previous = project.scenes?.find((candidate) => candidate.order === scene.order - 1);
  if (scene.chain_from_prev && previous?.video_timing_stale) return `Regenerate scene #${previous.order} for its new timing before using its final frame.`;
  const hasFrame = scene.chain_from_prev ? !!previous?.extracted_last_frame_url : !!scene.reference_image_url;
  if (scene.chain_from_prev && !hasFrame) return `Generate scene #${scene.order - 1} first to use its final frame.`;
  const hasReferences = hasVideoReferences(scene, project);
  if (audioSync) {
    if (!project.songs?.some((song) => song.file_url || song.file_path)) return "Add a song file before using audio sync.";
    if (!audioUsesFirstFrame(model) && hasReferences) return null;
  } else if (scene.video_reference_mode === "character") {
    if (!model.supports_reference_images) return "Choose a model with character references, or switch to First frame mode.";
    if (scene.chain_from_prev) return "Disconnect this scene from the previous scene to use character references.";
    return hasReferences ? null : "Use Add image to attach a video reference, or name a character with a saved portrait in this scene’s prompt.";
  }
  if (!hasFrame) return audioSync && !route.firstFrame
    ? "Attach a video reference, name a saved portrait, or generate a scene image."
    : "Generate and review the first frame, then generate the video.";
  return null;
}

export function generationView(project: Project, models: ModelsConfig | undefined, jobs: GenerationJob[]) {
  const scenes = [...(project.scenes || [])].sort((a, b) => a.order - b.order);
  const jobsByScene = new Map<number, GenerationJob[]>();
  for (const job of jobs) {
    if (job.scene_id != null) jobsByScene.set(job.scene_id, [...(jobsByScene.get(job.scene_id) || []), job]);
  }
  const running = scenes.filter(isSceneBusy);
  const idle = scenes.filter((scene) => !isSceneBusy(scene));
  const complete = idle.filter(isVideoComplete);
  const updated = idle.filter(hasVideoUpdates);
  // Preserve successful videos and never enqueue a second task for a claimed scene.
  const unfinished = idle.filter((scene) => scene.video_timing_stale || (!scene.video_url && scene.status !== "done"));
  const missingStills = unfinished.filter((scene) => {
    const model = models?.video[scene.video_model];
    const audioSync = usesSongAudio(model, scene.audio_sync_enabled);
    const characterOnly = !audioSync && model?.supports_reference_images && scene.video_reference_mode === "character";
    if (audioSync && !audioUsesFirstFrame(model) && hasVideoReferences(scene, project)) return false;
    return !scene.reference_image_url && !scene.chain_from_prev && !characterOnly
      && !hasResumableVideoJob(jobsByScene.get(scene.id) || []);
  });
  const retired = new Set<number>();
  const stills = missingStills.filter(scene => {
    const image = models?.image[scene.image_model];
    if (!models || image && image.available !== false) return true;
    retired.add(scene.id);
    return false;
  });
  if (models) {
    for (const scene of unfinished) {
      const video = models.video[scene.video_model];
      if (!video || video.available === false) retired.add(scene.id);
    }
  }
  const attention = idle.filter((scene) => retired.has(scene.id) || !!scene.video_timing_stale || !!scene.error_message
    || ["error", "cancelled"].includes(scene.status) || hasResumableVideoJob(jobsByScene.get(scene.id) || []));
  const videos = idle.filter((scene) => hasResumableVideoJob(jobsByScene.get(scene.id) || [])
    || ((scene.video_timing_stale || (!scene.video_url && scene.status !== "done")) && videoReadinessReason(scene, project, models) === null));
  return { scenes, running, attention, complete, updated, stills, videos, jobsByScene };
}
