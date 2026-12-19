"use client";
import { useEffect, useRef, useState } from "react";
import { ChevronDown, Loader2, SlidersHorizontal } from "lucide-react";
import ModelsButton from "../../ModelsButton";
import { describeRoute, lengthLabel, modeLabel } from "@/lib/modelComparison";
import { api } from "@/lib/api";
import { useConfirm } from "@/components/ConfirmDialog";
import { isSceneBusy } from "@/lib/generationView";
import type { ModelsConfig, Project, Scene, VideoCapabilities } from "@/lib/types";
import { videoCapabilityRoutes, billableVideoSeconds, endFrameSupport, usesSongAudio, videoCapabilities, videoProviderLabel, videoRate, videoResolutions } from "@/lib/videoModels";
import { implicitReferenceCharacters, klingReferenceInputs, videoReferenceRoleIssue, videoVisualReferences } from "@/lib/visualReferenceReadiness";
import { videoPromptReferenceIssue } from "@/lib/videoPromptReferences";
import { fmt, fmtCost } from "./shared";
import EndFramePicker from "./EndFramePicker";
import KlingElementsPicker from "./KlingElementsPicker";

export default function SceneVideoSettings({ scene, project, models, disabled, onRefresh, onError, onDirtyChange, onSavingChange, onChooseLastFrame, onChooseFirstFrame, onAddReference }: {
  scene: Scene; project?: Project; models: ModelsConfig; disabled: boolean;
  onRefresh: () => void; onError: (message: string | null) => void;
  onDirtyChange: (dirty: boolean) => void; onSavingChange: (saving: boolean) => void;
  onChooseFirstFrame?: () => void;
  onAddReference?: () => void;
  onChooseLastFrame?: () => void;
}) {
  const confirm = useConfirm();
  const savedImageKey = scene.image_model_override ? scene.image_model : "default";
  const savedLength = Number((scene.audio_end - scene.audio_start).toFixed(3));
  const savedAudio = usesSongAudio(models.video[scene.video_model], scene.audio_sync_enabled);
  const savedMode = scene.video_reference_mode || "frame";
  const [expanded, setExpanded] = useState(!scene.video_url || !!scene.video_timing_stale);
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
  const wanWithSong = !model && modelKey === "wan-2.7" && scene.audio_sync_enabled
    && models.video["wan-2.7-fal"] && models.video["wan-2.7-fal"].available !== false;
  const audio = usesSongAudio(model, songSync);
  const capabilities = videoCapabilities(model, audio, referenceMode);
  const lastFrameTooLong = !!capabilities.endFrameMaxSeconds && length > capabilities.endFrameMaxSeconds;
  const provider = videoProviderLabel(capabilities.provider);
  const routes = model ? videoCapabilityRoutes(model) : [];
  const durations = capabilities.durations;
  const qualities = capabilities.resolutions;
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
  const draftScene = { ...scene, video_model: modelKey, audio_sync_enabled: audio, video_reference_mode: referenceMode, kling_elements: elements };
  const promptReferenceIssue = videoPromptReferenceIssue(draftScene, model);
  const addedReferences = videoVisualReferences(draftScene);
  const attachedInputs = klingReferenceInputs(draftScene, model);
  const attachedElementCount = attachedInputs.elements.length;
  const individualReferenceCount = attachedInputs.images.length;
  const combinedElementCount = elements.length + attachedElementCount;
  const namedCharacters = implicitReferenceCharacters(draftScene, project, "video");
  const portraits = namedCharacters.filter(character => !!character.reference_image_url);
  const sceneImageReference = audio && capabilities.imageReferences;
  const referencesUsed = addedReferences.length + (capabilities.characterReferences && !model?.fal_kling_mode ? portraits.length : 0) + (sceneImageReference && (chainFromPrevious ? previousScene?.extracted_last_frame_url : scene.reference_image_url) ? 1 : 0);
  const referenceLimit = capabilities.maxReferenceImages;
  const refsOverLimit = !model?.fal_kling_mode && referenceLimit != null && referencesUsed > referenceLimit;
  const incompatibleReference = addedReferences.find(reference => videoReferenceRoleIssue(draftScene, model, reference.role));
  const referenceValidation = incompatibleReference ? `${incompatibleReference.label || "An added reference"} cannot be sent in this video mode. Set it to Still only in Add image references, or choose a compatible mode.`
    : model?.fal_kling_mode && combinedElementCount > 3 ? "Kling accepts up to 3 multi-view character Elements."
    : model?.fal_kling_mode === "o3" && combinedElementCount + individualReferenceCount > 4 ? "This O3 workflow accepts up to 4 Elements and individual reference images total."
    : refsOverLimit ? `${referencesUsed} video reference images selected; this mode accepts ${referenceLimit}. Set some to Still only or remove them.`
    : null;
  const validation = scene.target_end_frame_url && !capabilities.lastFrame ? "Cancel changes, remove the saved last frame, then switch modes. Or choose a mode with a last frame."
    : scene.target_end_frame_url && lastFrameTooLong ? "Shorten to " + capabilities.endFrameMaxSeconds + "s or remove the last frame."
    : !model ? "Choose an available video model."
    : model.available === false ? model.unavailable_reason || "This model is unavailable."
    : !routes.some(route=>route.mode===capabilities.mode) ? "Choose an available input mode."
    : chainFromPrevious && !previousScene ? "Use this scene’s still. There is no preceding scene."
    : referenceValidation ? referenceValidation
    : model.fal_kling_mode && elements.some(e => !e.frontal_asset_id || !e.reference_asset_ids.length || e.reference_asset_ids.includes(e.frontal_asset_id)) ? "Each Element needs a front view and at least one distinct additional view."
    : !lengthSupported ? `${model.name} cannot render ${length}s in this mode. Choose a supported length or another model.`
    : !qualities.includes(quality) ? "Choose a supported quality."
    : project && !capabilities.aspects.includes(project.aspect_ratio) ? `${model.name} does not support ${project.aspect_ratio}.`
    : timingChanged && affectedScenes.some(isSceneBusy) ? "Wait for this scene and later scenes to finish rendering before changing length."
    : null;
  const rate = model ? videoRate(model, quality, audio, referenceMode === "character", length) : undefined;
  const cost = rate === undefined ? undefined : rate * billableVideoSeconds(length, capabilities) + (model?.input_image_price || 0) * (capabilities.firstFrame ? 1 + Number(!!scene.target_end_frame_url) : referencesUsed);
  const guidedFrames = capabilities.frameAnchoring === "guided";
  const minimum = capabilities.minimumBillableSeconds;
  const opening = chainFromPrevious ? (previousScene?.video_timing_stale ? null : previousScene?.extracted_last_frame_url) : scene.reference_image_url;
  const routeName = modeLabel(capabilities);
  const imageModel = models.image[imageKey==="default" ? project?.default_image_model || scene.image_model : imageKey];
  const estimatedEnd = fmt(scene.audio_start + length);
  useEffect(() => {
    setImageKey(savedImageKey); setModelKey(scene.video_model); setLength(savedLength); setQuality(scene.resolution);
    setSongSync(savedAudio); setReferenceMode(savedMode); setChainFromPrevious(!!scene.chain_from_prev);
    setUseDefaults(scene.video_model_override === false);
    setElements(JSON.parse(savedElements));
  }, [scene.id, scene.video_model, savedLength, scene.resolution, savedAudio, savedImageKey, savedMode, scene.chain_from_prev, scene.video_model_override, savedElements]);
  useEffect(() => { onDirtyChange(dirty || endFrameDirty); }, [dirty, endFrameDirty, onDirtyChange]);
  useEffect(() => { onSavingChange(saving || endFrameSaving); }, [saving, endFrameSaving, onSavingChange]);
  useEffect(() => () => { onDirtyChange(false); onSavingChange(false); }, [onDirtyChange, onSavingChange]);

  const chooseRoute = (key: string, route: VideoCapabilities, pickedQuality?: string) => {
    setModelKey(key); setSongSync(route.audioReference);
    setQuality(pickedQuality || (route.resolutions.includes(quality) ? quality : route.resolutions[0]));
    setReferenceMode(route.mode === "character" ? "character" : "frame");
    if (route.mode === "character") setChainFromPrevious(false);
    setUseDefaults(false); setInputPanel(null);
  };
  const selectModel = (key: string) => {
    const next = models.video[key];
    if (!next) return;
    const available = videoCapabilityRoutes(next);
    const route = available.find(item=>item.mode===capabilities.mode)
      || available.find(item=>item.mode==="frame") || available[0];
    if (route) chooseRoute(key,route);
  };
  const restoreDefaults = () => {
    const key = project?.default_video_model;
    const defaultModel = key && models.video[key];
    if (!key || !defaultModel) return;
    const requiredAudio = usesSongAudio(defaultModel, false);
    const options = videoResolutions(defaultModel, requiredAudio);
    setModelKey(key); setSongSync(requiredAudio); setUseDefaults(true); setInputPanel(null);
    setQuality(options.includes(project?.default_video_resolution || "") ? project!.default_video_resolution! : options[0]);
    setReferenceMode("frame");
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
  const selectClass = "studio-input";

  const canEditEndFrame = (!lastFrameTooLong && endFrameSupport(models.video[scene.video_model], savedAudio) === "app" && savedMode !== "character") || !!scene.target_end_frame_url;
  const endPanelVisible = inputPanel === "end" || endFrameDirty || endFrameSaving;
  const togglePanel = (panel: typeof inputPanel) => setInputPanel(current => current === panel ? null : panel);

  const draftLocked = locked || dirty;
  const sourceLabel = capabilities.mode === "character" ? "Opening" : guidedFrames ? "Opening guide" : sceneImageReference ? "Scene reference" : "First frame";
  const endLabel = guidedFrames ? "Ending guide" : "Last frame";
  const noOpening = capabilities.mode === "character";
  const canAdd = capabilities.imageReferences || capabilities.characterReferences;
  return <section className="border-b border-white/10 bg-surface-1" aria-label={`Generation settings for scene ${scene.order}`}>
    <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1 px-4 py-2 text-xs" data-testid="scene-settings-summary">
      <button type="button" aria-expanded={expanded} aria-controls={`scene-settings-${scene.id}`} onClick={()=>setExpanded(!expanded)} className="flex min-w-0 items-center gap-2 py-1.5 text-left text-zinc-200 hover:text-accent">
        <SlidersHorizontal className="h-4 w-4 shrink-0 text-accent"/>
        <span className="shrink-0 font-semibold">Settings & inputs</span><ChevronDown className={`h-3 w-3 shrink-0 ${expanded?"rotate-180":""}`}/>
        <span className="truncate">{model?.name || modelKey}</span>
      </button>
      <span className="text-zinc-400">{model ? provider : "Legacy selection"} · {length}s · {quality}</span>
      <span className="min-w-0 truncate text-zinc-400">{model ? routeName : "Choose a model for new renders"}</span>
      <span className="ml-auto flex items-center gap-2">
        {dirty || endFrameDirty ? <span className="text-amber-300">Unsaved</span> : <span className="text-zinc-400">{useDefaults?"Project default":"Override"}</span>}
        {model?.accepts_video_prompt === false && <span className="text-amber-200">Still + song only · no video prompt</span>}
        {minimum ? <span className="text-amber-200">{minimum}s min billed</span> : null}
        {lengthSupported && cost!=null && <span className="font-mono text-emerald-300" title="Estimated cost of next video">~{fmtCost(cost)}</span>}
      </span>
    </div>
    <div id={`scene-settings-${scene.id}`} hidden={!expanded} className="border-t border-white/[.07] px-4 py-3" data-testid="scene-settings-editor">
      <div className="grid grid-cols-2 items-start gap-3 md:grid-cols-[minmax(0,1.3fr)_7rem_6rem_minmax(0,1fr)]">
        <div className="col-span-2 min-w-0 md:col-span-1">
          <div className="studio-label flex justify-between"><span>Video model</span>
            <ModelsButton compact project={project} sceneLength={length} onPickVideo={chooseRoute} disabled={locked}/>
          </div>
          <select aria-label={`Video model for scene ${scene.order}`} className={selectClass} value={modelKey} disabled={locked} onChange={event=>selectModel(event.target.value)}>
            {!model && <option value={modelKey} disabled>{modelKey} · saved model</option>}
            {Object.entries(models.video).map(([key,item])=><option key={key} value={key} disabled={item.available===false}>{item.name.replace(/( · fal| \(fal\))$/,"")} · {Array.from(new Set(videoCapabilityRoutes(item).map(r=>videoProviderLabel(r.provider)))).join(" / ")}{item.available===false?" · unavailable":""}</option>)}
          </select>
        </div>
        <label><span className="studio-label">Length · sec</span>
          {durations.length > 30 && durations.length === durations[durations.length-1] - durations[0] + 1
            ? <input aria-label={`Video length for scene ${scene.order}`} type="number" step={1} min={durations[0]} max={durations[durations.length-1]} className={selectClass} value={length || ""} disabled={locked} onChange={e=>setLength(Number(e.target.value))}/>
            : <select aria-label={`Video length for scene ${scene.order}`} className={selectClass} value={length} disabled={locked || !model} onChange={event=>setLength(Number(event.target.value))}>
              {!durations.includes(length) && <option value={length}>{length}s{!model || lengthSupported?"":" · change"}</option>}
              {durations.map(value=><option key={value} value={value}>{value}s</option>)}
            </select>}
        </label>
        <label><span className="studio-label">Quality</span>
          <select aria-label={`Video quality for scene ${scene.order}`} className={selectClass} value={quality} disabled={locked || !model} onChange={event=>{setQuality(event.target.value);setUseDefaults(false);}}>
            {!qualities.includes(quality) && <option value={quality}>{quality}{model ? " · unavailable" : ""}</option>}
            {qualities.map(value=><option key={value}>{value}</option>)}
          </select>
        </label>
        <div className="col-span-2 min-w-0 md:col-span-1">
          <div className="studio-label flex justify-between"><span>Still image</span><ModelsButton compact modelsKind="image" disabled={locked} onPickImage={setImageKey}/></div>
          <select aria-label={`Image model for scene ${scene.order}`} className={selectClass} value={imageKey} disabled={locked} onChange={event=>setImageKey(event.target.value)}>
            <option value="default">Default · {models.image[project?.default_image_model || scene.image_model]?.name || project?.default_image_model || scene.image_model}</option>
            {imageKey!=="default" && !models.image[imageKey] && <option value={imageKey}>{imageKey} · unavailable</option>}
            {Object.entries(models.image).map(([key,item])=><option key={key} value={key} disabled={item.available===false}>{item.name}{item.available===false?" · unavailable":""}</option>)}
          </select>
        </div>
      </div>
      {!model && <div className="mt-3 rounded-lg bg-surface-2 p-3 text-xs leading-relaxed text-zinc-300">
        This saved model is no longer listed for new renders. Choosing another model leaves saved clips and images unchanged.
        {wanWithSong && <button type="button" className="ml-2 text-accent" disabled={locked} onClick={()=>selectModel("wan-2.7-fal")}>Select Wan 2.7 on fal with song</button>}
      </div>}
      {model && <>
      <div className="mt-3 flex flex-wrap items-center gap-2">
        <span className="mr-1 text-xs font-medium text-zinc-400">Video inputs</span>
        {routes.map(route=><button type="button" key={route.mode} aria-pressed={capabilities.mode===route.mode} disabled={locked} onClick={()=>{if(capabilities.mode!==route.mode)chooseRoute(modelKey,route);}}
          title={describeRoute(route)} className={`rounded-md border px-2.5 py-1.5 text-xs font-medium disabled:opacity-60 ${capabilities.mode===route.mode?"border-accent/40 bg-accent/10 text-accent":"border-white/10 text-zinc-300 hover:bg-white/5"}`}>
          {modeLabel(route)}{routes.length>1 && <span className="ml-1.5 font-normal opacity-75">{videoProviderLabel(route.provider)}</span>}
        </button>)}
        <button type="button" className="ml-auto text-xs text-zinc-300 underline decoration-zinc-600 underline-offset-4" aria-expanded={inputPanel==="help"} onClick={()=>togglePanel("help")}>Limits & help</button>
        {project?.default_video_model && !useDefaults && <button type="button" disabled={locked || !models.video[project.default_video_model]} onClick={restoreDefaults} className="ml-2 text-xs text-accent disabled:opacity-40">Use video defaults</button>}
      </div>
      <p className="mt-2 text-xs leading-relaxed text-zinc-400">{lengthLabel(durations)} · {describeRoute(capabilities)}. {capabilities.audioReference ? "The model receives this song excerpt, including any vocals." : routes.some(r=>r.audioReference) ? "Select a song mode to send audio." : "Song added at export."}</p>
      <div className="mt-3 grid grid-cols-2 gap-2 text-xs md:grid-cols-4">
        <div className="min-w-0 rounded-lg border border-white/10 bg-surface-2 p-2.5">
          <div className="flex items-center justify-between gap-1"><span className="font-medium">{sourceLabel}</span>{opening && !noOpening && <img alt="" src={opening} className="h-5 w-8 rounded object-cover"/>}</div>
          {noOpening ? <p className="mt-2 text-zinc-400">Composed from references. Chaining is off.</p> : <>
            <select className="mt-2 h-8 w-full min-w-0 rounded-md border border-white/10 bg-surface px-1.5 text-xs" aria-label={`Image source for scene ${scene.order}`} value={chainFromPrevious?"previous":"scene"} disabled={locked} onChange={e=>setChainFromPrevious(e.target.value==="previous")}>
              <option value="scene">This scene’s still</option><option value="previous" disabled={!previousScene}>{previousScene ? "Link · scene " + previousScene.order + " end" : "No previous scene"}</option>
            </select>
            {capabilities.firstFrame && <button type="button" className="mt-2 text-accent disabled:opacity-50" onClick={onChooseFirstFrame} disabled={draftLocked || !onChooseFirstFrame}>Choose image…</button>}
            {sceneImageReference && <p className="mt-2 text-zinc-400">{!opening && referencesUsed > 0 && !chainFromPrevious ? "Optional · composing from references" : "Guides composition"}</p>}
          </>}
        </div>
        <div className="min-w-0 rounded-lg border border-white/10 bg-surface-2 p-2.5">
          <div className="flex items-center justify-between gap-1"><span className="font-medium">{endLabel}</span>
            {scene.target_end_frame_url && <button type="button" onClick={()=>togglePanel("end")}><img alt="Saved target" src={scene.target_end_frame_url} className="h-6 w-10 rounded object-cover"/></button>}</div>
          <p className="mt-2 text-zinc-400">{scene.target_end_frame_url?"Saved target":lastFrameTooLong?"Available up to " + capabilities.endFrameMaxSeconds + "s":capabilities.lastFrame?"Optional":"Unavailable in this mode"}</p>
          {((capabilities.lastFrame && !lastFrameTooLong) || scene.target_end_frame_url) && <div className="mt-2 flex flex-wrap gap-2">
            {capabilities.lastFrame && <button type="button" className="text-accent disabled:opacity-50" disabled={draftLocked || !onChooseLastFrame || !canEditEndFrame} onClick={onChooseLastFrame}>Choose image…</button>}
            <button type="button" className="text-zinc-300 underline underline-offset-4" aria-expanded={endPanelVisible} onClick={()=>togglePanel("end")}>{scene.target_end_frame_url?"Manage":"More"}</button>
          </div>}
        </div>
        <div className="min-w-0 rounded-lg border border-white/10 bg-surface-2 p-2.5">
          <span className="font-medium">Video references</span>
          <p className="mt-2 text-zinc-400">{model?.fal_kling_mode ? (individualReferenceCount ? individualReferenceCount + " images · " : "") + combinedElementCount + "/3 Elements" : canAdd ? referencesUsed + (referenceLimit==null?" attached":" / "+referenceLimit+" used") : "Show the cast in the first frame"}</p>
          {canAdd && <button type="button" className="mt-2 mr-2 text-accent disabled:opacity-50" disabled={draftLocked || !onAddReference} onClick={onAddReference}>Add image…</button>}
          {model?.fal_kling_mode && <button type="button" className="mt-2 text-zinc-300 underline underline-offset-4" aria-expanded={inputPanel==="elements"} onClick={()=>togglePanel("elements")}>Multi-view</button>}
          {capabilities.characterReferences && !model?.fal_kling_mode && !!namedCharacters.length && <div className="mt-2 flex flex-wrap gap-1">{namedCharacters.map(c=><span key={c.id} className="flex items-center gap-1 text-[11px]">{c.reference_image_url && <img alt="" src={c.reference_image_url} className="h-5 w-5 rounded-full object-cover"/>}{c.name}{!c.reference_image_url && " · no portrait"}</span>)}</div>}
        </div>
        <div className="min-w-0 rounded-lg border border-white/10 bg-surface-2 p-2.5">
          <span className="font-medium">Song input</span>
          <p className="mt-2 text-zinc-400">{audio ? (capabilities.audioRole==="drive"?"Audio driven":"Reference") + (model?.requires_audio_input ? " · required" : "") : routes.some(r=>r.audioReference) ? "Off · select a song mode" : "Unavailable"}</p>
          {audio ? <span className="mt-2 block font-mono text-zinc-200">{fmt(scene.audio_start)}–{estimatedEnd}</span> : <span className="mt-2 block text-zinc-400">Original track at export</span>}
        </div>
      </div>
      <div id={`scene-elements-${scene.id}`} hidden={inputPanel !== "elements" || !model?.fal_kling_mode} className="mt-2 rounded-lg border border-white/10 bg-surface-2/50 p-2">
        {model?.fal_kling_mode && <KlingElementsPicker characters={project?.characters || []} value={elements} onChange={setElements} disabled={locked} canEnter={model.fal_kling_mode === "o3"} otherElementCount={attachedElementCount} />}
      </div>
      </>}
      {/* Keep the target editor mounted while hidden so its unsaved upload and save lock survive closing the panel. */}
      <div id={`scene-end-frame-${scene.id}`} hidden={!endPanelVisible} className="mt-2">
        {canEditEndFrame ? <EndFramePicker scene={scene} project={project} guided={guidedFrames} disabled={disabled || saving || dirty} onRefresh={onRefresh} onError={onError} onDirtyChange={setEndFrameDirty} onSavingChange={setEndFrameSaving} />
          : capabilities.lastFrame && <p className="text-[11px] text-amber-300">Save the model and input settings before choosing a last-frame target.</p>}
        {onChooseLastFrame && canEditEndFrame && <button type="button" disabled={locked || dirty || !capabilities.lastFrame} onClick={onChooseLastFrame} className="mt-2 text-[11px] text-accent hover:text-accent-hover disabled:opacity-40">Choose any image / video frame…</button>}
      </div>
      <div id={`scene-input-help-${scene.id}`} hidden={inputPanel !== "help"} className="mt-2 space-y-1 rounded-lg border border-white/10 bg-surface-2/50 px-3 py-2 text-[11px] text-zinc-400">
        <p className="text-zinc-200">{model?.tagline}</p>
        <p>Stills · OpenRouter · {imageModel?.max_reference_images ? "up to " + imageModel.max_reference_images + " reference images" : "see image model details"}. Changes affect future renders.</p>
        <p>{audio ? `${fmt(scene.audio_start)}–${fmt(scene.audio_start + length)} of your song guides the performance. Lip sync can vary.` : "Audio reference is off. The original song is added during preview and final assembly."}</p>
        {guidedFrames && <p>The stills guide the opening and ending through the prompt. The generated frames can differ from the stills.</p>}
        <p>{model?.fal_kling_mode ? `${individualReferenceCount ? `${individualReferenceCount} individual image reference(s), plus ` : ""}${combinedElementCount}/3 multi-view Elements. ${model.fal_kling_mode === "o3" ? "One portrait is enough for appearance guidance: use Add image and Video only. Add extra views under the same name to create an Element. " : ""}Only explicitly attached references and selected Elements are sent; prompt names alone do not add portraits.`
          : capabilities.characterReferences || capabilities.imageReferences ? `${capabilities.characterReferences ? "Named cast portraits are included. " : ""}Added references are sent when marked Video or Both.${referenceLimit == null ? " The provider image limit is not verified." : ` ${referencesUsed}/${referenceLimit} image slots used.`}${sceneImageReference ? " The scene image uses one slot and guides composition, not the exact first frame." : ""}`
          : "Separate reference images are not sent in this mode; appearance comes from the supplied frames."}</p>
        <p>Manage scene images, captured video frames and uploads in Add image. Still-only references are used to compose the first frame; they do not use video reference slots. A named character attachment replaces that character’s automatic portrait for the selected use.</p>
        {capabilities.restrictions.length > 0 && <ul className="list-disc space-y-0.5 pl-4">{capabilities.restrictions.map(text => <li key={text}>{text}</li>)}</ul>}
      </div>
      {chainFromPrevious && (capabilities.firstFrame || sceneImageReference) && (!previousScene?.extracted_last_frame_url || previousScene.video_timing_stale) && <p className="mt-2 text-[11px] text-amber-300">Generate scene {scene.order - 1} before using its final frame.</p>}
      {timingChanged && <p className="mt-2 text-[11px] text-amber-300">Changing length moves later scenes in the song. Review the timing change before saving.</p>}
      {promptReferenceIssue && <p role="alert" className="mt-2 rounded-md border border-amber-400/30 bg-amber-400/5 px-2.5 py-2 text-[11px] leading-relaxed text-amber-200">{promptReferenceIssue} {dirty && !validation ? "You can save this model choice, then edit the video prompt before generating." : "Edit the video prompt before generating."}</p>}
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
