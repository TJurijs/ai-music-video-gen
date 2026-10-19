"use client";
import { useEffect, useRef, useState } from "react";
import { ChevronDown, Image as ImageIcon, Loader2, SlidersHorizontal, Users, Video } from "lucide-react";
import { api } from "@/lib/api";
import { useConfirm } from "@/components/ConfirmDialog";
import { isSceneBusy } from "@/lib/generationView";
import type { ModelsConfig, Project, Scene } from "@/lib/types";
import { endFrameSupport, usesSongAudio, videoAspects, videoCapabilities, videoDurations, videoProvider, videoProviderLabel, videoRate, videoResolutions, videoSettingsForScene } from "@/lib/videoModels";
import { fmt, fmtCost, textMentionsCharacter } from "./shared";
import EndFramePicker from "./EndFramePicker";
import KlingElementsPicker from "./KlingElementsPicker";

export default function SceneVideoSettings({ scene, project, models, disabled, onRefresh, onError, onDirtyChange, onSavingChange }: {
  scene: Scene; project?: Project; models: ModelsConfig; disabled: boolean;
  onRefresh: () => void; onError: (message: string | null) => void;
  onDirtyChange: (dirty: boolean) => void; onSavingChange: (saving: boolean) => void;
}) {
  const confirm = useConfirm();
  const savedImageKey = scene.image_model_override ? scene.image_model : "default";
  const savedLength = Number((scene.audio_end - scene.audio_start).toFixed(3));
  const savedAudio = usesSongAudio(models.video[scene.video_model], scene.audio_sync_enabled);
  const savedMode = scene.video_reference_mode || "frame";
  const [expanded, setExpanded] = useState(false);
  const [inputPanel, setInputPanel] = useState<"end" | "elements" | "help" | null>(null);
  const [modelKey, setModelKey] = useState(scene.video_model);
  const [imageKey, setImageKey] = useState(savedImageKey);
  const [length, setLength] = useState(savedLength);
  const [quality, setQuality] = useState(scene.resolution);
  const [songSync, setSongSync] = useState(savedAudio);
  const [referenceMode, setReferenceMode] = useState<"frame" | "character">(savedMode);
  const [chainFromPrevious, setChainFromPrevious] = useState(!!scene.chain_from_prev);
  const savedElements = JSON.stringify(scene.kling_elements || []);
  const [elements, setElements] = useState(scene.kling_elements || []);
  const [useDefaults, setUseDefaults] = useState(scene.video_model_override === false);
  const [saving, setSaving] = useState(false);
  const [endFrameDirty, setEndFrameDirty] = useState(false);
  const [endFrameSaving, setEndFrameSaving] = useState(false);
  const submissionLock = useRef(false);
  const model = models.video[modelKey];
  const audio = usesSongAudio(model, songSync);
  const capabilities = videoCapabilities(model, audio, referenceMode);
  const provider = videoProviderLabel(capabilities.provider);
  const durations = model ? videoDurations(model, audio) : [];
  const qualities = model ? videoResolutions(model, audio) : [];
  const previousScene = project?.scenes?.find(candidate => candidate.order === scene.order - 1);
  const timingChanged = Math.abs(length - savedLength) > 0.001;
  const dirty = imageKey !== savedImageKey || modelKey !== scene.video_model || timingChanged || quality !== scene.resolution
    || audio !== savedAudio || referenceMode !== savedMode || chainFromPrevious !== !!scene.chain_from_prev
    || useDefaults !== (scene.video_model_override === false) || JSON.stringify(elements) !== savedElements;
  const laterScenes = (project?.scenes || []).filter(candidate => candidate.order > scene.order);
  const affectedScenes = [scene, ...laterScenes];
  const affectedVideos = affectedScenes.filter(candidate => candidate.video_url).length;
  // Recovered fractional tails remain exact. Only deliberate timing edits choose a new provider length.
  const lengthSupported = timingChanged ? durations.includes(length) : durations.includes(Math.round(length));
  const validation = scene.target_end_frame_url && !capabilities.lastFrame ? "Remove the saved last frame before switching to this input mode."
    : !model ? "Choose an available video model."
    : model.available === false ? model.unavailable_reason || "This model is unavailable."
    : model.fal_kling_mode && elements.some(e => !e.frontal_asset_id || !e.reference_asset_ids.length || e.reference_asset_ids.includes(e.frontal_asset_id)) ? "Each Element needs a front view and at least one distinct additional view."
    : !lengthSupported ? `${model.name} cannot render ${length}s in this mode. Choose a supported length or another model.`
    : !qualities.includes(quality) ? "Choose a supported quality."
    : project && !videoAspects(model, audio).includes(project.aspect_ratio) ? `${model.name} does not support ${project.aspect_ratio}.`
    : timingChanged && affectedScenes.some(isSceneBusy) ? "Wait for this scene and later scenes to finish rendering before changing length."
    : null;
  const rate = model ? videoRate(model, quality, audio, referenceMode === "character") : undefined;
  const savedProvider = videoProviderLabel(videoProvider(models.video[scene.video_model], savedAudio));
  const savedInputLabel = savedAudio ? "Song + " + (videoCapabilities(models.video[scene.video_model], true).firstFrame ? "first frame" : "image references")
    : savedMode === "character" ? "Character portraits" : scene.chain_from_prev ? `First frame from scene ${scene.order - 1}` : "Scene first frame";
  const referenceText = `${scene.video_prompt || ""} ${scene.image_prompt || ""} ${scene.description || ""}`;
  const namedCharacters = (project?.characters || []).filter(character => textMentionsCharacter(referenceText, character.name));
  const portraits = namedCharacters.filter(character => !!character.reference_image_url);
  const sceneImageReference = audio && capabilities.imageReferences;
  const referencesUsed = capabilities.characterReferences ? portraits.length + (sceneImageReference ? 1 : 0) : 0;
  const referenceLimit = capabilities.maxReferenceImages;
  const refsOverLimit = referenceLimit != null && referencesUsed > referenceLimit;

  useEffect(() => {
    setImageKey(savedImageKey); setModelKey(scene.video_model); setLength(savedLength); setQuality(scene.resolution);
    setSongSync(savedAudio); setReferenceMode(savedMode); setChainFromPrevious(!!scene.chain_from_prev);
    setUseDefaults(scene.video_model_override === false);
    setElements(JSON.parse(savedElements));
  }, [scene.id, scene.video_model, savedLength, scene.resolution, savedAudio, savedImageKey, savedMode, scene.chain_from_prev, scene.video_model_override, savedElements]);
  useEffect(() => { onDirtyChange(dirty || endFrameDirty); }, [dirty, endFrameDirty, onDirtyChange]);
  useEffect(() => { onSavingChange(saving || endFrameSaving); }, [saving, endFrameSaving, onSavingChange]);
  useEffect(() => () => { onDirtyChange(false); onSavingChange(false); }, [onDirtyChange, onSavingChange]);

  const selectModel = (key: string) => {
    const next = models.video[key];
    if (!next) return;
    const settings = videoSettingsForScene(next, { ...scene, resolution: quality, audio_sync_enabled: songSync, audio_end: scene.audio_start + length });
    setModelKey(key); setSongSync(settings.audio_sync_enabled); setQuality(settings.resolution); setUseDefaults(false); setInputPanel(null);
    if (!next.supports_reference_images || settings.audio_sync_enabled || next.fal_kling_mode) setReferenceMode("frame");
  };
  const selectAudio = (enabled: boolean) => {
    setSongSync(enabled); setUseDefaults(false); setInputPanel(null);
    if (enabled) setReferenceMode("frame");
    else if (referenceMode === "character") setChainFromPrevious(false);
    const available = videoResolutions(model, enabled);
    if (!available.includes(quality)) setQuality(available[0]);
  };
  const selectMode = (mode: "frame" | "character") => {
    setReferenceMode(mode); setUseDefaults(false); setInputPanel(null);
    if (mode === "character") setChainFromPrevious(false);
  };
  const restoreDefaults = () => {
    const key = project?.default_video_model;
    const defaultModel = key && models.video[key];
    if (!key || !defaultModel) return;
    const requiredAudio = usesSongAudio(defaultModel, false);
    const options = videoResolutions(defaultModel, requiredAudio);
    setModelKey(key); setSongSync(requiredAudio); setUseDefaults(true); setInputPanel(null);
    setQuality(options.includes(project?.default_video_resolution || "") ? project!.default_video_resolution! : options[0]);
    if (!defaultModel.supports_reference_images || requiredAudio || defaultModel.fal_kling_mode) setReferenceMode("frame");
  };
  const reset = () => {
    setImageKey(savedImageKey); setModelKey(scene.video_model); setLength(savedLength); setQuality(scene.resolution);
    setSongSync(savedAudio); setReferenceMode(savedMode); setChainFromPrevious(!!scene.chain_from_prev);
    setUseDefaults(scene.video_model_override === false); setInputPanel(null); onError(null);
    setElements(JSON.parse(savedElements));
  };
  const save = async () => {
    if (!dirty || validation || disabled || endFrameDirty || endFrameSaving || submissionLock.current) return;
    submissionLock.current = true; setSaving(true); onSavingChange(true); onError(null);
    try {
      if (timingChanged) {
        const delta = Number((length - savedLength).toFixed(3));
        const ok = await confirm({
          title: `Change scene ${scene.order} to ${length}s?`,
          message: [
            `This scene keeps its start time and changes from ${savedLength}s to ${length}s.`,
            laterScenes.length ? `${laterScenes.length} later scene${laterScenes.length === 1 ? " moves" : "s move"} ${Math.abs(delta)}s ${delta > 0 ? "later" : "earlier"} in the song. Their lengths stay the same, with no new gaps or overlaps.` : "This changes where the scene plan ends.",
            affectedVideos ? `${affectedVideos} existing video${affectedVideos === 1 ? " needs" : "s need"} regeneration for the new song timing. Originals stay in variant history.` : null,
            "Lyrics are updated for the new timing. Review scene descriptions and prompts before generating.",
          ].filter(Boolean).join("\n\n"), confirmLabel: "Change scene timing",
        });
        if (!ok) return;
      }
      const settings = {
        ...(useDefaults ? { video_model_override: false } : { video_model_override: true, video_model: modelKey, resolution: quality, audio_sync_enabled: audio }),
        video_reference_mode: referenceMode, chain_from_prev: chainFromPrevious,
        ...(model?.fal_kling_mode ? { kling_elements: elements } : {}),
        ...(imageKey !== savedImageKey ? { image_model_override: imageKey !== "default", ...(imageKey !== "default" ? { image_model: imageKey } : {}) } : {}),
      };
      if (timingChanged) await api.scenes.updateTiming(scene.id, { ...settings, duration: length });
      else await api.scenes.update(scene.id, settings);
      await onRefresh();
    } catch (cause) { onError(cause instanceof Error ? cause.message : "Could not save scene settings."); }
    finally { submissionLock.current = false; setSaving(false); onSavingChange(false); }
  };
  const locked = disabled || saving || endFrameDirty || endFrameSaving;
  const selectClass = "h-8 w-full min-w-0 rounded-md border border-white/15 bg-surface-2 px-2 text-[11px] text-zinc-200 outline-none focus-visible:ring-2 focus-visible:ring-accent/60 disabled:opacity-50";
  const labelClass = "flex min-w-0 items-center gap-1.5 text-[11px] text-zinc-500";
  const panelButtonClass = "inline-flex h-8 shrink-0 items-center gap-1.5 rounded-md border border-white/10 px-2 text-[11px] text-zinc-300 hover:bg-white/5 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent disabled:cursor-default disabled:opacity-40";
  const canEditEndFrame = (endFrameSupport(models.video[scene.video_model], savedAudio) === "app" && savedMode !== "character") || !!scene.target_end_frame_url;
  const endPanelVisible = inputPanel === "end" || endFrameDirty || endFrameSaving;
  const togglePanel = (panel: typeof inputPanel) => setInputPanel(current => current === panel ? null : panel);

  return <section className="border-b border-white/10 bg-black/10" aria-label={`Generation settings for scene ${scene.order}`}>
    <div className="flex h-10 min-w-0 items-center gap-2 px-3 text-[11px]" data-testid="scene-settings-summary">
      <Video className="h-3 w-3 shrink-0 text-accent" />
      <span className="min-w-0 max-w-48 truncate font-medium text-zinc-200" title={models.video[scene.video_model]?.name || scene.video_model}>{(models.video[scene.video_model]?.name || scene.video_model).replace(" · fal", "")}</span>
      <span className="shrink-0 rounded border border-white/10 px-1 text-[9px] text-zinc-500">{savedProvider}</span>
      <span className="shrink-0 whitespace-nowrap text-zinc-400">{savedLength}s · {scene.resolution}</span>
      <span className="hidden min-w-0 truncate border-l border-white/10 pl-2 text-zinc-500 sm:block" title={`${savedInputLabel} · ${scene.video_model_override === false ? "Project default" : "Scene override"}`}>{savedInputLabel}{models.video[scene.video_model]?.fal_kling_mode ? ` · ${(scene.kling_elements || []).length} Elements` : ""}{scene.target_end_frame_url ? " · Last frame" : ""}</span>
      {(dirty || endFrameDirty) && <span className="shrink-0 text-[10px] text-amber-300">Unsaved</span>}
      <button type="button" aria-expanded={expanded} aria-controls={`scene-settings-${scene.id}`} onClick={() => setExpanded(!expanded)} className="ml-auto inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-md px-2 py-1.5 text-[10px] text-zinc-400 hover:bg-white/5 hover:text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent">
        <SlidersHorizontal className="h-3 w-3" /><span className="hidden sm:inline">Settings & inputs</span><span className="sm:hidden">Inputs</span><ChevronDown className={`h-3 w-3 transition-transform ${expanded ? "rotate-180" : ""}`} />
      </button>
    </div>
    <div id={`scene-settings-${scene.id}`} hidden={!expanded} className="border-t border-white/5 px-3 py-2" data-testid="scene-settings-editor">
      <div className="flex flex-wrap items-center gap-2">
        <label className={`${labelClass} w-full sm:w-auto sm:flex-[1.2_1_14rem]`}><Video className="h-3 w-3 shrink-0" /><span className="sr-only">Video model</span>
          <select aria-label={`Video model for scene ${scene.order}`} className={selectClass} value={modelKey} disabled={locked} onChange={event => selectModel(event.target.value)}>
            {!models.video[modelKey] && <option value={modelKey}>{modelKey} · unavailable</option>}
            {Object.entries(models.video).map(([key, item]) => <option key={key} value={key} disabled={item.available === false}>{item.name}{item.available === false ? " · unavailable" : ""}</option>)}
          </select>
        </label>
        <label className={`${labelClass} w-24`}><span>Length</span>
          <select aria-label={`Video length for scene ${scene.order}`} className={selectClass} value={length} disabled={locked} onChange={event => setLength(Number(event.target.value))}>
            {!durations.includes(length) && <option value={length}>{length}s{lengthSupported ? " · current" : " · unsupported"}</option>}
            {durations.map(value => <option key={value} value={value}>{value}s</option>)}
          </select>
        </label>
        <label className={`${labelClass} w-28`}><span>Quality</span>
          <select aria-label={`Video quality for scene ${scene.order}`} className={selectClass} value={quality} disabled={locked} onChange={event => { setQuality(event.target.value); setUseDefaults(false); }}>
            {!qualities.includes(quality) && <option value={quality}>{quality} · unavailable</option>}
            {qualities.map(value => <option key={value} value={value}>{value}</option>)}
          </select>
        </label>
        <span className="shrink-0 text-[10px] text-zinc-400" title="Video generation provider">{provider}</span>
        <span className="shrink-0 text-[10px] text-emerald-300" title="Estimated cost per video">{rate !== undefined ? `~${fmtCost(rate * length)}` : "Price varies"}</span>
        <label className={`${labelClass} w-full sm:w-auto sm:flex-[1_1_13rem]`} title="Still image model · OpenRouter"><ImageIcon className="h-3 w-3 shrink-0" /><span>Still</span>
        <select aria-label={`Image model for scene ${scene.order}`} className={selectClass} value={imageKey} disabled={locked} onChange={event => setImageKey(event.target.value)}>
          <option value="default">Default · {models.image[project?.default_image_model || scene.image_model]?.name || project?.default_image_model || scene.image_model}</option>
          {imageKey !== "default" && !models.image[imageKey] && <option value={imageKey}>{imageKey} · unavailable</option>}
          {Object.entries(models.image).map(([key, item]) => <option key={key} value={key} disabled={item.available === false}>{item.name}{item.available === false ? " · unavailable" : ""}</option>)}
        </select>
        </label>
      </div>
      <div className="mt-2 flex flex-wrap items-center gap-2">
        {!audio && model?.supports_reference_images && !model.fal_kling_mode ? <label className={`${labelClass} w-48`}><span>Input</span>
          <select aria-label={`Visual input mode for scene ${scene.order}`} className={selectClass} value={referenceMode} disabled={locked} onChange={event => selectMode(event.target.value as "frame" | "character")}>
            <option value="frame">First frame</option><option value="character">Character references</option>
          </select>
        </label> : <span className="text-[11px] text-zinc-400">{capabilities.firstFrame ? "First frame" : sceneImageReference ? "Image references" : "Visual inputs"}{model?.fal_kling_mode ? " + Elements" : ""}</span>}
        {(capabilities.firstFrame || sceneImageReference) && <label className={`${labelClass} w-48`} title={sceneImageReference ? "Composition reference only; does not anchor the opening frame." : "Choose the exact opening frame."}>
          <span className="sr-only">Image source</span>
          <select aria-label={`Image source for scene ${scene.order}`} className={selectClass} value={chainFromPrevious ? "previous" : "scene"} disabled={locked} onChange={event => setChainFromPrevious(event.target.value === "previous")}>
            <option value="scene">This scene’s still</option><option value="previous" disabled={!previousScene}>{previousScene ? `Scene ${previousScene.order} · final frame` : "Previous scene · unavailable"}</option>
          </select>
        </label>}
        {model?.fal_kling_mode ? <button type="button" className={panelButtonClass} aria-expanded={inputPanel === "elements"} aria-controls={`scene-elements-${scene.id}`} onClick={() => togglePanel("elements")}><Users className="h-3 w-3" />Elements {elements.length}/3<ChevronDown className={`h-3 w-3 ${inputPanel === "elements" ? "rotate-180" : ""}`} /></button>
          : capabilities.characterReferences ? <div className="flex min-w-0 flex-wrap items-center gap-1" aria-label="Character portraits sent to video" title={`Named portraits guide identity, not the opening frame. ${referenceLimit != null ? `${referencesUsed}/${referenceLimit} image slots used.` : "Provider image limit not verified."}`}>
            <Users className="mr-0.5 h-3 w-3 shrink-0 text-zinc-500" />
            {namedCharacters.map(character => <span key={character.id} className={`inline-flex h-8 items-center gap-1 rounded-md border px-1.5 text-[11px] ${character.reference_image_url ? "border-white/10 text-zinc-300" : "border-amber-500/25 text-amber-300"}`}>
              {character.reference_image_url && <img src={character.reference_image_url} alt="" className="h-6 w-5 rounded object-cover" />}{character.name}{!character.reference_image_url && " · missing portrait"}
            </span>)}
            {!namedCharacters.length && <span className="text-[11px] text-amber-300">No named portraits</span>}
            {referenceLimit != null && <span className="ml-1 text-[10px] text-zinc-500">{referencesUsed}/{referenceLimit}</span>}
          </div> : <span className="text-[10px] text-zinc-500" title="Separate character portraits are not sent in this mode. Appearance comes from the first frame.">Characters: in frame</span>}
        <label className={`${labelClass} w-40`} title={audio ? `${fmt(scene.audio_start)}–${fmt(scene.audio_start + length)} of the song guides the performance. Lip sync can vary.` : "The original song is added during final assembly, but does not guide this generation."}><span>Audio</span>
          <select aria-label={`Audio reference for scene ${scene.order}`} className={selectClass} value={audio ? "on" : "off"} disabled={locked || !model?.supports_audio_input || model.requires_audio_input} onChange={event => selectAudio(event.target.value === "on")}>
            <option value="off">{model?.supports_audio_input ? "Reference off" : "Not supported"}</option>
            {model?.supports_audio_input && <option value="on">{model.requires_audio_input ? "Song · required" : "Scene song"}</option>}
          </select>
        </label>
        <button type="button" className={panelButtonClass} disabled={!canEditEndFrame && !capabilities.lastFrame} aria-expanded={endPanelVisible} aria-controls={`scene-end-frame-${scene.id}`} onClick={() => togglePanel("end")} title={!canEditEndFrame && !capabilities.lastFrame ? "Last-frame targets are unavailable in this model and input mode." : "Choose or upload an image to guide the ending."}>
          {scene.target_end_frame_url && <img src={scene.target_end_frame_url} alt="" className="h-5 w-7 rounded object-cover" />}Last frame{scene.target_end_frame_url ? " · set" : ""}<ChevronDown className={`h-3 w-3 ${endPanelVisible ? "rotate-180" : ""}`} />
        </button>
        <button type="button" className="h-8 text-[10px] text-zinc-500 hover:text-zinc-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent" aria-expanded={inputPanel === "help"} aria-controls={`scene-input-help-${scene.id}`} onClick={() => togglePanel("help")}>Limits & help</button>
        {project?.default_video_model && <button type="button" disabled={locked || useDefaults} onClick={restoreDefaults} title="Use project video defaults for the next generation" className="ml-auto h-8 text-[10px] text-accent hover:text-accent-hover disabled:text-zinc-500">{useDefaults ? "Project defaults" : "Use defaults"}</button>}
      </div>
      <div id={`scene-elements-${scene.id}`} hidden={inputPanel !== "elements" || !model?.fal_kling_mode} className="mt-2 rounded-lg border border-white/10 bg-surface-2/50 p-2">
        {model?.fal_kling_mode && <KlingElementsPicker characters={project?.characters || []} value={elements} onChange={setElements} disabled={locked} canEnter={model.fal_kling_mode === "o3"} />}
      </div>
      {/* Keep the target editor mounted while hidden so its unsaved upload and save lock survive closing the panel. */}
      <div id={`scene-end-frame-${scene.id}`} hidden={!endPanelVisible} className="mt-2">
        {canEditEndFrame ? <EndFramePicker scene={scene} project={project} disabled={disabled || saving || dirty} onRefresh={onRefresh} onError={onError} onDirtyChange={setEndFrameDirty} onSavingChange={setEndFrameSaving} />
          : capabilities.lastFrame && <p className="text-[11px] text-amber-300">Save the model and input settings before choosing a last-frame target.</p>}
      </div>
      <div id={`scene-input-help-${scene.id}`} hidden={inputPanel !== "help"} className="mt-2 space-y-1 rounded-lg border border-white/10 bg-surface-2/50 px-3 py-2 text-[11px] text-zinc-400">
        <p>Still images use OpenRouter. These settings apply to the next generation; saved videos stay in history.</p>
        <p>{audio ? `${fmt(scene.audio_start)}–${fmt(scene.audio_start + length)} of your song guides the performance. Lip sync can vary.` : "Audio reference is off. The original song is added during preview and final assembly."}</p>
        <p>{capabilities.characterReferences ? `Named characters in this scene’s prompts supply their saved portraits for identity.${referenceLimit == null ? " The provider image limit is not verified." : ` ${referencesUsed}/${referenceLimit} image slots used.`}${sceneImageReference ? " The scene image uses one slot and guides composition, not the exact first frame." : ""}` : "Separate character portraits are not sent in this mode; appearance comes from the supplied frames or explicitly chosen Elements."}</p>
        {capabilities.restrictions.length > 0 && <ul className="list-disc space-y-0.5 pl-4">{capabilities.restrictions.map(text => <li key={text}>{text}</li>)}</ul>}
      </div>
      {chainFromPrevious && (capabilities.firstFrame || sceneImageReference) && (!previousScene?.extracted_last_frame_url || previousScene.video_timing_stale) && <p className="mt-2 text-[11px] text-amber-300">Generate scene {scene.order - 1} before using its final frame.</p>}
      {refsOverLimit && <p className="mt-2 text-[11px] text-amber-300">Too many image references. Reduce the named cast before generating.</p>}
      {timingChanged && <p className="mt-2 text-[11px] text-amber-300">Changing length moves later scenes in the song. Review the timing change before saving.</p>}
    </div>
    {(dirty || endFrameDirty || (expanded && validation)) && <div className="flex flex-wrap items-center justify-between gap-2 border-t border-white/5 px-3 py-2 text-[11px]">
      <p role="status" className={validation ? "text-amber-300" : "text-zinc-400"}>{validation || (dirty ? "Unsaved changes · save before generating" : "Save or cancel the last-frame target before generating.")}</p>
      {dirty && <div className="flex shrink-0 gap-2">
        <button type="button" disabled={saving} onClick={reset} className="rounded-md border border-white/10 px-2.5 py-1.5 text-zinc-300 hover:bg-white/5 disabled:opacity-50">Cancel changes</button>
        <button type="button" disabled={locked || !!validation} onClick={save} className="flex items-center gap-1.5 rounded-md bg-accent px-2.5 py-1.5 font-medium text-white hover:bg-accent-hover disabled:opacity-50">{saving && <Loader2 className="h-3.5 w-3.5 animate-spin" />}{timingChanged ? "Save length & settings" : "Save settings"}</button>
      </div>}
    </div>}
  </section>;
}
