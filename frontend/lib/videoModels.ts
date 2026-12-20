import type { Scene, VideoCapabilities, VideoModel } from "./types";

/** Keep every selector and readiness hint aligned with the route we will submit. */
export function usesSongAudio(model: VideoModel | undefined, enabled = false): boolean {
  const connected = model?.routes ? model.routes.some(route => route.mode === "audio") : !!model?.supports_audio_input;
  return connected && (!!model?.requires_audio_input || enabled);
}

export function videoDurations(model: VideoModel, audioSync = false): number[] {
  const mode = usesSongAudio(model, audioSync) ? "audio" : "frame";
  return model.routes?.find(route => route.mode === mode)?.durations
    || (mode === "audio" ? model.audio_durations || model.durations : model.durations);
}

export function videoResolutions(model: VideoModel, audioSync = false): string[] {
  const mode = usesSongAudio(model, audioSync) ? "audio" : "frame";
  return model.routes?.find(route => route.mode === mode)?.resolutions
    || (mode === "audio" ? model.audio_resolutions || model.resolutions : model.resolutions);
}

export function videoAspects(model: VideoModel, audioSync = false): string[] {
  const mode = usesSongAudio(model, audioSync) ? "audio" : "frame";
  return model.routes?.find(route => route.mode === mode)?.aspects
    || (mode === "audio" ? model.audio_aspects || model.aspects : model.aspects);
}

export function videoRate(model: VideoModel, resolution: string, audioSync = false, characterMode = false, seconds = 60): number | undefined {
  const rate = usesSongAudio(model, audioSync) ? model.audio_pricing?.[resolution]
    : characterMode && model.reference_pricing ? model.reference_pricing[resolution]
    : model.pricing[resolution]?.without_audio;
  if (rate != null && model.long_clip_after && seconds > model.long_clip_after)
    return rate * (model.long_clip_multiplier ?? 1);
  return rate;
}

export function billableVideoSeconds(duration: number, route: Pick<VideoCapabilities, "minimumBillableSeconds">): number {
  return Math.max(duration, route.minimumBillableSeconds ?? 0);
}

export function audioUsesFirstFrame(model: VideoModel | undefined): boolean {
  if (model?.routes) return !!model.routes.find(route => route.mode === "audio")?.firstFrame;
  return model?.audio_input_mode === "ltx_a2v" || model?.audio_input_mode === "h3_turbo" || model?.audio_input_mode === "h3_director";
}

/** Match the connected backend end-frame route, rather than provider-only flags. */
export function endFrameSupport(model: VideoModel | undefined, audioSync = false): "app" | "provider" | "other-mode" | "none" {
  if (model?.routes?.some(route => route.mode === (usesSongAudio(model, audioSync) ? "audio" : "frame") && route.lastFrame)) return "app";
  if (model?.routes) {
    if (usesSongAudio(model, audioSync) && model.routes.some(route => route.lastFrame)) return "other-mode";
    return model.supports_last_frame ? "provider" : "none";
  }
  if (!model?.supports_last_frame) return "none";
  if (usesSongAudio(model, audioSync)) return model.supports_audio_end_frame ? "app" : "other-mode";
  // Without a route contract an upstream flag alone cannot confirm a connected target.
  return "provider";
}

/** The provider receiving the next generation, including mandatory audio routes. */
export function videoProvider(model: VideoModel | undefined, audioSync = false): "fal" | "openrouter" {
  const route = model?.routes?.find(item => item.mode === (usesSongAudio(model, audioSync) ? "audio" : "frame"));
  if (route) return route.provider;
  return usesSongAudio(model, audioSync) ? "fal" : model?.provider || "openrouter";
}

export function videoProviderLabel(provider: "fal" | "openrouter"): string {
  return provider === "fal" ? "fal" : "OpenRouter";
}

/** Every connected route, even when the comparison is showing only one price. */
export function videoProviderRoutes(model: VideoModel) {
  if (model.routes) {
    const standard = model.routes.find(route => route.mode !== "audio");
    const audio = model.routes.find(route => route.mode === "audio");
    return [
      ...(standard ? [{ provider: standard.provider, label: `${videoProviderLabel(standard.provider)} · standard` }] : []),
      ...(audio ? [{ provider: audio.provider, label: `${videoProviderLabel(audio.provider)} · audio reference` }] : []),
    ];
  }
  return [
    ...(!model.requires_audio_input ? [{ provider: model.provider || "openrouter", label: `${videoProviderLabel(model.provider || "openrouter")} · standard` }] : []),
    ...(model.supports_audio_input ? [{ provider: videoProvider(model, true), label: `${videoProviderLabel(videoProvider(model, true))} · audio reference` }] : []),
  ];
}

/** Switching to a model may require its audio route to keep the scene's fixed length. */
export function videoSettingsForScene(model: VideoModel, scene: Scene) {
  const duration = Math.round(scene.audio_end - scene.audio_start);
  const needsAudioForLength = !videoDurations(model, false).includes(duration)
    && usesSongAudio(model, true) && videoDurations(model, true).includes(duration);
  const audio_sync_enabled = usesSongAudio(model, !!scene.audio_sync_enabled || needsAudioForLength);
  const resolutions = videoResolutions(model, audio_sync_enabled);
  return {
    audio_sync_enabled,
    resolution: resolutions.includes(scene.resolution) ? scene.resolution : resolutions[0],
  };
}

/** The backend is authoritative. The fallback supports an older running backend during updates. */
export function videoCapabilityRoutes(model: VideoModel): VideoCapabilities[] {
  if (model.routes) return model.routes;
  const makeRoute = (mode: VideoCapabilities["mode"], inputs: Partial<VideoCapabilities>): VideoCapabilities => ({
    provider: videoProvider(model, mode === "audio"), mode,
    firstFrame: false, lastFrame: false, characterReferences: false, imageReferences: false,
    maxReferenceImages: 0, audioReference: mode === "audio", maxAudioReferences: mode === "audio" ? 1 : 0,
    durations: videoDurations(model, mode === "audio"), resolutions: videoResolutions(model, mode === "audio"),
    aspects: videoAspects(model, mode === "audio"), restrictions: [], referenceNote: "", ...inputs,
  });
  const routes: VideoCapabilities[] = [];
  if (!model.requires_audio_input) {
    routes.push(makeRoute("frame", {
      firstFrame: model.supports_first_frame, lastFrame: endFrameSupport(model) === "app",
      referenceNote: "Uses one scene image or the previous video's final frame as the first frame.",
      restrictions: ["Separate character portraits are not sent in first-frame mode."],
    }));
    if (model.supports_reference_images) routes.push(makeRoute("character", {
      characterReferences: true, imageReferences: true, maxReferenceImages: model.max_reference_images ?? null,
      referenceNote: "Sends active portraits of cast members named in the scene description or prompts. The scene still is not sent.",
      restrictions: ["Character references cannot be combined with first or target end frames.", "Turn off previous-scene chaining to use character references."],
    }));
  }
  if (model.supports_audio_input) {
    const firstFrame = audioUsesFirstFrame(model);
    const lastFrame = firstFrame && endFrameSupport(model, true) === "app";
    routes.push(makeRoute("audio", {
      firstFrame, lastFrame, characterReferences: !firstFrame, imageReferences: !firstFrame,
      maxReferenceImages: firstFrame ? 0 : model.max_reference_images ?? null,
      referenceNote: firstFrame
        ? "Sends one first frame and this scene's song segment. Character appearance comes from the first frame."
        : "Sends this scene's song segment, its scene image (or previous video's final frame), and named cast portraits as references.",
      restrictions: firstFrame
        ? [lastFrame ? "Include all characters in the opening frame." : "Separate character references and target end frames are not accepted in this audio mode."]
        : ["Image references guide appearance and composition; they do not fix the first frame.", "The image limit includes the scene image and all named character portraits.", "Target end frames cannot be combined with audio references."],
    }));
  }
  return routes;
}

/** Capabilities of the selected mode, for input slots and generation summaries. */
export function videoCapabilities(model: VideoModel | undefined, audioSync = false, referenceMode: "frame" | "character" = "frame"): VideoCapabilities {
  if (!model) return {
    provider: "openrouter", mode: referenceMode,
    firstFrame: false, lastFrame: false, characterReferences: false, imageReferences: false,
    maxReferenceImages: 0, audioReference: false, maxAudioReferences: 0,
    durations: [], resolutions: [], aspects: [],
    restrictions: ["Choose an available model to see its supported inputs."],
    referenceNote: "Model information is unavailable.",
  };
  const routes = videoCapabilityRoutes(model);
  const mode = usesSongAudio(model, audioSync) ? "audio" : referenceMode;
  const selected = routes.find(route => route.mode === mode);
  if (selected) return selected;
  // Do not advertise a different mode as if the invalid selection could submit.
  return {
    provider: videoProvider(model, audioSync), mode,
    firstFrame: false, lastFrame: false, characterReferences: false, imageReferences: false,
    maxReferenceImages: 0, audioReference: false, maxAudioReferences: 0,
    durations: videoDurations(model, audioSync), resolutions: videoResolutions(model, audioSync), aspects: videoAspects(model, audioSync),
    restrictions: ["This model does not support the selected input mode. Choose a supported mode before generating."],
    referenceNote: "This input combination is unavailable.",
  };
}
