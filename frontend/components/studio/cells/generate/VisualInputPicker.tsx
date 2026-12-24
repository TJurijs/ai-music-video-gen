"use client";

import { useEffect, useLayoutEffect, useId, useRef, useState, type PointerEvent } from "react";
import { createPortal } from "react-dom";
import { Check, Crop, Film, ImagePlus, Loader2, Sparkles, Upload, Users, X } from "lucide-react";
import { api } from "@/lib/api";
import type {
  CharacterPortrait, ModelsConfig, Project, Scene, SceneAsset, VisualInputCrop,
  VisualInputPurpose, VisualInputRequest, VisualReferenceRole, VisualReferenceUsage, ReferenceImage,
} from "@/lib/types";
import { videoCapabilities, videoProviderLabel } from "@/lib/videoModels";
import { cropFromPoints, frameTime, initialFrameSource, visualInputUnavailableReason } from "@/lib/visualInputs";
import GenerateReferenceImage from "./GenerateReferenceImage";

type SourceKind = VisualInputRequest["source_kind"];
type UseAs = "location" | "character" | "first_frame" | "last_frame";
type Props = {
  scene: Scene;
  project: Project;
  models: ModelsConfig;
  defaultPurpose?: VisualInputPurpose;
  defaultUsage?: VisualReferenceUsage;
  onClose: () => void;
  onSaved: (scene: Scene) => void | Promise<void>;
};

const fieldClass = "h-9 w-full min-w-0 rounded-lg border border-white/15 bg-surface-2 px-2.5 text-xs text-zinc-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/60 disabled:opacity-50";
const sourceChoices = [
  { value: "scene_image", label: "Scene image", icon: ImagePlus },
  { value: "scene_end", label: "Saved ending", icon: ImagePlus },
  { value: "video_frame", label: "Video frame", icon: Film },
  { value: "portrait", label: "Portrait", icon: Users },
  { value: "upload", label: "Upload", icon: Upload },
  { value: "generated_image", label: "Generate with AI", icon: Sparkles },
] as const;

export default function VisualInputPicker({
  scene, project, models, defaultPurpose = "reference", defaultUsage = "image", onClose, onSaved,
}: Props) {
  const titleId = useId();
  const descriptionId = useId();
  const dialogRef = useRef<HTMLDivElement>(null);
  const imageRef = useRef<HTMLImageElement>(null);
  const videoRef = useRef<HTMLVideoElement>(null);
  const submission = useRef(false);
  const closeRef = useRef(onClose);
  closeRef.current = onClose;
  const allScenes = [...(project.scenes || [])].sort((a, b) => a.order - b.order);
  const initialSource = initialFrameSource(scene, allScenes, defaultPurpose);
  const [sourceKind, setSourceKind] = useState<SourceKind>(initialSource.kind);
  const [sourceSceneId, setSourceSceneId] = useState<number | null>(initialSource.id);
  const [sourceCharacterId, setSourceCharacterId] = useState<number | null>(project.characters?.find(item => item.reference_image_url)?.id || null);
  const [assets, setAssets] = useState<SceneAsset[]>([]);
  const [portraits, setPortraits] = useState<CharacterPortrait[]>([]);
  const [assetId, setAssetId] = useState<number | null>(null);
  const [portraitId, setPortraitId] = useState<number | null>(null);
  const [upload, setUpload] = useState<File | null>(null);
  const [uploadUrl, setUploadUrl] = useState("");
  const [generated, setGenerated] = useState<ReferenceImage | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [useAs, setUseAs] = useState<UseAs>(defaultPurpose === "reference" ? (defaultUsage==="video" && models.video[scene.video_model]?.fal_kling_mode==="v3" ? "character" : "location") : defaultPurpose);
  const [usage, setUsage] = useState<VisualReferenceUsage>(defaultUsage);
  const [label, setLabel] = useState("");
  const [view, setView] = useState<"front" | "additional">("front");
  const [videoDuration, setVideoDuration] = useState(0);
  const [timestamp, setTimestamp] = useState(0);
  const [mediaReady, setMediaReady] = useState(false);
  const [playing, setPlaying] = useState(false);
  const [cropMode, setCropMode] = useState(false);
  const [crop, setCrop] = useState<VisualInputCrop>();
  const [dragStart, setDragStart] = useState<{ x: number; y: number } | null>(null);
  const scenesFor = (kind: SourceKind) => allScenes.filter(item =>
    kind === "scene_end" ? item.target_end_frame_url : kind === "video_frame" ? item.video_url : item.reference_image_url);
  const availableScenes = scenesFor(sourceKind);
  const selectedScene = allScenes.find(item => item.id === sourceSceneId);
  const selectedCharacter = project.characters?.find(item => item.id === sourceCharacterId);
  const selectedAsset = assets.find(item => item.id === assetId);
  const selectedPortrait = portraits.find(item => item.id === portraitId);
  const previewUrl = sourceKind === "scene_end" ? selectedScene?.target_end_frame_url
    : sourceKind === "generated_image" ? generated?.url : sourceKind === "upload" ? uploadUrl : sourceKind === "portrait" ? selectedPortrait?.url : selectedAsset?.url;
  const purpose: VisualInputPurpose = useAs === "first_frame" || useAs === "last_frame" ? useAs : "reference";
  const role: VisualReferenceRole = useAs === "character" ? "character" : "location";
  const model = models.video[scene.video_model];
  const route = videoCapabilities(model, !!scene.audio_sync_enabled, scene.video_reference_mode || "frame");
  const guided = route.frameAnchoring === "guided";
  const firstFrameLabel = guided ? "Opening guide" : "First frame";
  const lastFrameLabel = guided ? "Ending guide" : "Last frame";
  const kling = !!model?.fal_kling_mode && purpose === "reference" && usage !== "image" && role === "character";
  const namedGroups = [...new Set((scene.visual_references || []).filter(ref => ref.role === "character" && ref.usage !== "image" && ref.view === "front").map(ref => ref.label))];
  const unsupportedReason = visualInputUnavailableReason(scene, models, purpose, role, usage);
  const videoScopeReason = visualInputUnavailableReason(scene, models, "reference", role, "video");
  const missingGroup = kling && view === "additional" && !namedGroups.includes(label);
  const duplicateFront = kling && view === "front" && namedGroups.some(name => name.toLocaleLowerCase() === label.trim().toLocaleLowerCase());
  const unchangedEnding = sourceKind === "scene_end" && sourceSceneId === scene.id && purpose === "last_frame" && !crop;
  const canUse = !!previewUrl && !unchangedEnding && mediaReady && !loading && !saving && !unsupportedReason
    && !(role === "character" && purpose === "reference" && !label.trim()) && !missingGroup && !duplicateFront && !playing && !dragStart;
  const sourceDescription = sourceKind === "scene_end" ? `Scene ${selectedScene?.order} · saved last frame`
    : sourceKind === "upload" ? upload?.name || "Uploaded image"
    : sourceKind === "generated_image" ? generated?.label || "AI image"
    : sourceKind === "portrait" ? selectedCharacter?.name || "Portrait"
    : `Scene ${selectedScene?.order || ""}${sourceKind === "video_frame" ? ` · ${frameTime(timestamp)}` : ""}`;

  useEffect(() => {
    const previousFocus = document.activeElement as HTMLElement | null;
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    dialogRef.current?.focus();
    const onKey = (event: KeyboardEvent) => {
      if (document.querySelector("dialog[open]")) return;
      if (event.key === "Escape") {
        event.preventDefault(); event.stopPropagation();
        if (!submission.current) closeRef.current();
      }
      if (event.key !== "Tab") return;
      const nodes = Array.from(dialogRef.current?.querySelectorAll<HTMLElement>('button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), video[controls], [tabindex="0"]') || []).filter(node => node.getClientRects().length > 0);
      const first = nodes[0]; const last = nodes[nodes.length - 1];
      if (event.shiftKey && (document.activeElement === first || document.activeElement === dialogRef.current)) { event.preventDefault(); last?.focus(); }
      else if (!event.shiftKey && (document.activeElement === last || document.activeElement === dialogRef.current)) { event.preventDefault(); first?.focus(); }
    };
    document.addEventListener("keydown", onKey, true);
    return () => {
      document.removeEventListener("keydown", onKey, true);
      document.body.style.overflow = previousOverflow;
      previousFocus?.focus();
    };
  }, []);

  useEffect(() => {
    if (!upload) { setUploadUrl(""); return; }
    const url = URL.createObjectURL(upload); setUploadUrl(url);
    return () => URL.revokeObjectURL(url);
  }, [upload]);

  // A cached still can finish loading before passive effects run. Reset on commit,
  // and accept an already decoded preview without waiting for another load event.
  useLayoutEffect(() => {
    const image = imageRef.current;
    setCrop(undefined); setCropMode(false); setDragStart(null); setPlaying(false);
    setMediaReady(!!previewUrl && !!image?.complete && image.naturalWidth > 0);
    setVideoDuration(0); setTimestamp(0);
  }, [previewUrl, sourceKind]);

  useEffect(() => {
    if (sourceKind !== "scene_image" && sourceKind !== "video_frame") return;
    let cancelled = false;
    setAssets([]); setAssetId(null); setError(null);
    if (sourceSceneId === null) { setLoading(false); return; }
    setLoading(true);
    api.scenes.listAssets(sourceSceneId).then(result => {
      if (cancelled) return;
      const filtered = result.filter(item => item.asset_type === (sourceKind === "video_frame" ? "video" : "image"));
      setAssets(filtered);
      setAssetId(filtered.find(item => item.is_active)?.id || filtered[0]?.id || null);
    }).catch(cause => { if (!cancelled) setError(cause instanceof Error ? cause.message : "Could not load saved scene images."); })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [sourceKind, sourceSceneId]);

  useEffect(() => {
    if (sourceKind !== "portrait") return;
    let cancelled = false;
    setPortraits([]); setPortraitId(null); setError(null);
    if (sourceCharacterId === null) { setLoading(false); return; }
    setLoading(true);
    api.projects.listPortraits(project.id, sourceCharacterId).then(result => {
      if (cancelled) return;
      setPortraits(result); setPortraitId(result.find(item => item.is_active)?.id || result[0]?.id || null);
    }).catch(cause => { if (!cancelled) setError(cause instanceof Error ? cause.message : "Could not load portraits."); })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [sourceKind, sourceCharacterId, project.id]);

  const chooseSource = (next: SourceKind) => {
    if (saving) return;
    videoRef.current?.pause(); setError(null); setSourceKind(next); setLoading(false);
    if (next === "scene_image" || next === "scene_end" || next === "video_frame") {
      const candidates = scenesFor(next);
      if (!candidates.some(item => item.id === sourceSceneId)) setSourceSceneId(candidates.find(item => item.id === scene.id)?.id || candidates[0]?.id || null);
    }
    if (next === "portrait" && purpose === "reference") {
      setUseAs("character"); setLabel(selectedCharacter?.name || "");
    }
  };
  const seek = (value: number) => {
    const video = videoRef.current;
    if (!video || !Number.isFinite(value) || !videoDuration) return;
    video.pause(); setCrop(undefined);
    const next = Math.max(0, Math.min(value, Math.max(0, videoDuration - 0.001)));
    if (Math.abs(video.currentTime - next) < 0.0001) return;
    setMediaReady(false); setTimestamp(next); video.currentTime = next;
  };
  const point = (event: PointerEvent<HTMLDivElement>) => {
    const rect = event.currentTarget.getBoundingClientRect();
    return { x: (event.clientX - rect.left) / rect.width, y: (event.clientY - rect.top) / rect.height };
  };
  const submit = async () => {
    if (!canUse || submission.current) return;
    submission.current = true; setSaving(true); setError(null); videoRef.current?.pause();
    const data: VisualInputRequest = {
      source_kind: sourceKind, purpose, role, usage: purpose === "reference" ? usage : "video",
      label: label.trim() || sourceDescription, view: role === "character" ? view : "front", ...(crop ? { crop } : {}),
      ...(sourceKind === "scene_end" ? { source_scene_id: selectedScene?.id } : {}),
      ...((sourceKind === "scene_image" || sourceKind === "video_frame") && selectedAsset ? { source_scene_id: selectedAsset.scene_id, source_asset_id: selectedAsset.id } : {}),
      ...(sourceKind === "video_frame" ? { timestamp_seconds: timestamp } : {}),
      ...(sourceKind === "portrait" && selectedPortrait ? { source_character_id: selectedPortrait.character_id, portrait_asset_id: selectedPortrait.id } : {}),
      ...(sourceKind === "generated_image" && generated ? { source_generation_job_id: generated.id } : {}),
    };
    try {
      const updated = sourceKind === "upload" && upload
        ? await api.scenes.uploadVisualInput(scene.id, upload, data)
        : await api.scenes.addVisualInput(scene.id, data);
      await onSaved(updated);
      onClose();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not save this image.");
    } finally { submission.current = false; setSaving(false); }
  };

  if (typeof document === "undefined") return null;
  return createPortal(
    <div className="fixed inset-0 z-[70] flex items-center justify-center bg-black/75 p-3 backdrop-blur-sm sm:p-6"
      onMouseDown={event => { if (event.target === event.currentTarget && !submission.current) onClose(); }}>
      <div ref={dialogRef} role="dialog" aria-modal="true" aria-labelledby={titleId} aria-describedby={descriptionId} tabIndex={-1}
        className={`flex ${sourceKind === "generated_image" ? "max-h-[96vh]" : "max-h-[92vh]"} w-full max-w-4xl flex-col overflow-hidden rounded-xl border border-white/15 bg-surface shadow-2xl outline-none`}>
        <header className="flex items-start justify-between gap-4 border-b border-white/10 px-5 py-4">
          <div><h2 id={titleId} className="text-base font-semibold text-white">{defaultPurpose==="last_frame"? "Choose ending": defaultPurpose==="first_frame" ? "Choose opening" : "Add image reference"} · Scene {scene.order}</h2>
            <p id={descriptionId} className="mt-1 text-xs text-zinc-400">Choose or generate an image, then decide how to use it.</p></div>
          <button type="button" aria-label="Close image picker" disabled={saving} onClick={onClose} className="rounded-md p-1 text-zinc-400 hover:bg-white/10 hover:text-white disabled:opacity-40"><X className="h-5 w-5" /></button>
        </header>
        <div className="grid min-h-0 overflow-y-auto md:grid-cols-[minmax(0,1.6fr)_minmax(16rem,1fr)]">
          <section aria-label="Choose image source" className="min-w-0 space-y-3 p-4 md:border-r md:border-white/10">
            <div className="flex flex-wrap gap-1 rounded-lg bg-surface-2 p-1" aria-label="Image sources">
              {sourceChoices.filter(item => item.value !== "scene_end" || scenesFor("scene_end").length).map(({ value, label: title, icon: Icon }) => <button type="button" key={value} aria-pressed={sourceKind === value} disabled={saving} onClick={() => chooseSource(value)}
                className={`flex grow items-center justify-center gap-1.5 rounded-md px-2 py-2 text-[11px] transition-colors ${sourceKind === value ? "bg-accent/20 text-accent ring-1 ring-accent/40" : "text-zinc-400 hover:bg-white/5 hover:text-white"} disabled:opacity-40`}>
                <Icon className="hidden h-3.5 w-3.5 shrink-0 sm:block" />{title}</button>)}
            </div>
            {sourceKind === "generated_image" && <GenerateReferenceImage scene={scene} models={models} selectedId={generated?.id} disabled={saving} onSelect={image => {
              setGenerated(image); setLabel(image.label); setError(null);
              if (purpose === "reference" && (project.characters?.some(character => character.name.toLocaleLowerCase() === image.label.toLocaleLowerCase()) || namedGroups.some(name => name.toLocaleLowerCase() === image.label.toLocaleLowerCase()))) {
                setUseAs("character");
                const group = namedGroups.find(name => name.toLocaleLowerCase() === image.label.toLocaleLowerCase());
                setView(group ? "additional" : "front");
                if (group) setLabel(group);
              }
            }} />}
            {sourceKind === "scene_end" && <label className="block space-y-1 text-[11px] text-zinc-400">
              <span>Saved last frame</span>
              <select aria-label="Saved ending scene" className={fieldClass} value={sourceSceneId ?? ""} disabled={saving}
                onChange={event => { setSourceSceneId(Number(event.target.value)); setError(null); }}>
                {availableScenes.map(item => <option key={item.id} value={item.id}>Scene {item.order}{item.id === scene.id ? " · this scene" : ""} · last frame</option>)}
              </select>
              {unchangedEnding && <span className="block text-emerald-300">Current ending. Choose another source above or crop this frame.</span>}
            </label>}
            {(sourceKind === "scene_image" || sourceKind === "video_frame") && <div className="grid grid-cols-[minmax(0,1fr)_minmax(0,1fr)] gap-2">
              <label className="space-y-1 text-[11px] text-zinc-400"><span>Source scene</span><select aria-label="Reference source scene" className={fieldClass} value={sourceSceneId || ""} disabled={saving || !availableScenes.length} onChange={event => setSourceSceneId(Number(event.target.value))}>
                {!availableScenes.length && <option value="">No saved {sourceKind === "video_frame" ? "videos" : "images"} yet</option>}
                {availableScenes.map(item => <option key={item.id} value={item.id}>Scene {item.order}{item.id === scene.id ? " · this scene" : ""}{item.description ? ` · ${item.description.slice(0, 50)}` : ""}</option>)}
              </select></label>
              <label className="space-y-1 text-[11px] text-zinc-400"><span>Saved version</span><select aria-label="Reference source version" className={fieldClass} value={assetId || ""} disabled={saving || loading || !assets.length} onChange={event => { setAssetId(Number(event.target.value)); setError(null); }}>
                {!assets.length && <option value="">{loading ? "Loading…" : "No saved versions"}</option>}
                {assets.map((item, index) => <option key={item.id} value={item.id}>Version {assets.length - index}{item.is_active ? " · active" : ""}</option>)}
              </select></label>
            </div>}
            {sourceKind === "portrait" && <div className="grid grid-cols-2 gap-2">
              <label className="space-y-1 text-[11px] text-zinc-400"><span>Character</span><select aria-label="Reference portrait character" className={fieldClass} value={sourceCharacterId || ""} disabled={saving || !project.characters?.length} onChange={event => { const id = Number(event.target.value); setSourceCharacterId(id); if (role === "character") setLabel(project.characters?.find(item => item.id === id)?.name || ""); }}>
                {!project.characters?.length && <option value="">No characters yet</option>}
                {project.characters?.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
              </select></label>
              <label className="space-y-1 text-[11px] text-zinc-400"><span>Portrait version</span><select aria-label="Reference portrait version" className={fieldClass} value={portraitId || ""} disabled={saving || loading || !portraits.length} onChange={event => { setPortraitId(Number(event.target.value)); setError(null); }}>
                {!portraits.length && <option value="">{loading ? "Loading…" : "No portraits yet"}</option>}
                {portraits.map((item, index) => <option key={item.id} value={item.id}>Portrait {portraits.length - index}{item.is_active ? " · active" : ""}</option>)}
              </select></label>
            </div>}
            {sourceKind === "upload" && <label className={`flex cursor-pointer items-center justify-center gap-2 rounded-lg border border-dashed border-white/25 px-3 py-3 text-xs text-zinc-300 hover:bg-white/5 ${saving ? "pointer-events-none opacity-50" : ""}`}>
              <Upload className="h-4 w-4" /><span className="truncate">{upload?.name || "Choose PNG, JPEG or WebP"}</span>
              <input type="file" aria-label="Upload reference image" accept="image/png,image/jpeg,image/webp" className="sr-only" disabled={saving} onChange={event => {
                const file = event.target.files?.[0]; event.target.value = "";
                if (!file) return;
                if (!["image/png", "image/jpeg", "image/webp"].includes(file.type)) { setError("Choose a PNG, JPEG or WebP image."); return; }
                setUpload(file); setError(null);
              }} />
            </label>}
            <div className={`flex ${sourceKind === "generated_image" && !previewUrl ? "min-h-16" : "min-h-48"} items-center justify-center overflow-hidden rounded-lg border border-white/10 bg-black/50`}>
              {loading ? <div role="status" className="flex items-center gap-2 p-12 text-xs text-zinc-400"><Loader2 className="h-4 w-4 animate-spin" />Loading saved images…</div>
                : previewUrl ? <div className="relative mx-auto flex w-fit max-w-full flex-col">
                  <div className="relative w-fit max-w-full">
                    {sourceKind === "video_frame" ? <video key={previewUrl} ref={videoRef} src={previewUrl} controls={!cropMode && !saving} preload="auto" muted playsInline
                      aria-label="Choose reference video frame" className="block max-h-[40vh] max-w-full"
                      onLoadedMetadata={event => { setVideoDuration(Number.isFinite(event.currentTarget.duration) ? event.currentTarget.duration : 0); }}
                      onLoadedData={() => setMediaReady(true)} onSeeked={event => {
                        if (videoDuration > 0 && event.currentTarget.currentTime >= videoDuration) { seek(videoDuration - 0.001); return; }
                        setTimestamp(event.currentTarget.currentTime); setMediaReady(true);
                      }}
                      onSeeking={() => setMediaReady(false)}
                      onTimeUpdate={event => setTimestamp(event.currentTarget.currentTime)}
                      onPlay={() => { setPlaying(true); setCrop(undefined); }}
                      onPause={event => { setPlaying(false); setTimestamp(event.currentTarget.currentTime); }}
                      onEnded={() => seek(Math.max(0, videoDuration - 0.001))}
                      onError={() => { setMediaReady(false); setError("Could not load this video. Choose another saved version."); }} />
                      : <img key={previewUrl} ref={imageRef} src={previewUrl} alt={`Selected source: ${sourceDescription}`} className="block max-h-[40vh] max-w-full object-contain"
                        onLoad={() => setMediaReady(true)} onError={() => { setMediaReady(false); setError("Could not load this image. Choose another saved version."); }} />}
                    {(cropMode || crop) && <div className={`absolute inset-0 ${cropMode ? "touch-none cursor-crosshair" : "pointer-events-none"}`} aria-label="Drag to crop the selected image"
                      onPointerDown={event => { if (!cropMode || saving || !mediaReady) return; event.currentTarget.setPointerCapture(event.pointerId); const start = point(event); setDragStart(start); setCrop(undefined); }}
                      onPointerMove={event => { if (dragStart) setCrop(cropFromPoints(dragStart, point(event))); }}
                      onPointerUp={event => { if (dragStart) setCrop(cropFromPoints(dragStart, point(event))); setDragStart(null); if (event.currentTarget.hasPointerCapture(event.pointerId)) event.currentTarget.releasePointerCapture(event.pointerId); }}
                      onPointerCancel={() => setDragStart(null)}>
                      {crop && <div className="pointer-events-none absolute border-2 border-accent bg-accent/10 shadow-[0_0_0_999px_rgba(0,0,0,0.45)]" style={{ left: `${crop.x * 100}%`, top: `${crop.y * 100}%`, width: `${crop.width * 100}%`, height: `${crop.height * 100}%` }} />}
                    </div>}
                  </div>
                </div> : <p className="max-w-xs p-8 text-center text-xs leading-relaxed text-zinc-500">{sourceKind === "generated_image" ? "Your generated image will appear here for review. It is only attached when you choose Add reference or Use as a frame." : sourceKind === "video_frame" ? "Choose a scene with a saved video to capture any frame." : sourceKind === "portrait" ? "Choose a character with a saved portrait, or upload an image." : "Choose a saved scene image, a video frame, or upload an image."}</p>}
            </div>
            {sourceKind === "video_frame" && previewUrl && <div className="space-y-2">
              <div className="flex items-center justify-between gap-3 text-[11px]"><span className="font-mono text-zinc-200">{frameTime(timestamp)} / {frameTime(videoDuration)}</span>
                <label className="flex items-center gap-2 text-zinc-400">Seconds<input aria-label="Reference frame time in seconds" type="number" min={0} max={Math.max(0, videoDuration - 0.001)} step="0.01" value={Number(timestamp.toFixed(3))} disabled={saving || !videoDuration} onChange={event => seek(event.target.valueAsNumber)} className={`${fieldClass} !h-7 !w-20 !px-2`} /></label></div>
              <input type="range" aria-label="Scrub reference video" min={0} max={Math.max(0, videoDuration - 0.001)} step="0.001" value={timestamp} disabled={saving || !videoDuration} onChange={event => seek(Number(event.target.value))} className="w-full accent-accent" />
              <p className="text-[11px] text-zinc-400">{playing ? "Pause the video on the frame you want to use." : "The displayed frame will be copied at this time."}</p>
            </div>}
            {previewUrl && mediaReady && <div className="flex flex-wrap items-center gap-2 text-[11px]">
              <button type="button" disabled={saving || playing} aria-pressed={cropMode} onClick={() => { videoRef.current?.pause(); setCropMode(!cropMode); }}
                className={`inline-flex items-center gap-1.5 rounded-md border px-2 py-1.5 ${cropMode ? "border-accent/50 bg-accent/15 text-accent" : "border-white/15 text-zinc-300 hover:bg-white/5"} disabled:opacity-40`}><Crop className="h-3.5 w-3.5" />{cropMode ? "Finish crop" : "Crop image"}</button>
              {crop && <button type="button" disabled={saving} onClick={() => setCrop(undefined)} className="text-zinc-400 hover:text-white">Reset crop</button>}
              <span className="text-zinc-500">{cropMode ? "Drag around the person or area to keep." : crop ? `Crop selected · ${Math.round(crop.width * 100)}% × ${Math.round(crop.height * 100)}%` : "Optional · isolate a character or a location detail."}</span>
            </div>}
          </section>
          <section aria-label="Image usage" className="space-y-4 border-t border-white/10 p-4 md:border-t-0">
            <div>
              <p className="mb-2 text-xs font-medium text-zinc-200">Use this image as</p>
              <div className="space-y-1.5">
                {([
                  { key: "location", title: "Location / appearance", hint: "Guide the setting, objects or visual style." },
                  { key: "character", title: "Character reference", hint: "Guide this person's appearance." },
                  { key: "first_frame", title: firstFrameLabel, hint: guided ? "Guide the opening composition through the prompt." : "Use this image as the video’s opening frame." },
                  { key: "last_frame", title: lastFrameLabel, hint: guided ? "Guide the ending composition through the prompt." : "Send this image as the video’s ending target." },
                ] as const).map(item => {
                  const reason = item.key === "first_frame" || item.key === "last_frame" ? visualInputUnavailableReason(scene, models, item.key, "location", "video") : null;
                  return <button key={item.key} type="button" aria-pressed={useAs === item.key} aria-label={`Use as ${item.title}`} disabled={saving || !!reason} title={reason || item.hint}
                    onClick={() => { setUseAs(item.key); if (item.key === "character" && !label && selectedCharacter && sourceKind === "portrait") setLabel(selectedCharacter.name); }}
                    className={`flex w-full items-start gap-2 rounded-lg border px-3 py-2 text-left disabled:cursor-not-allowed disabled:opacity-40 ${useAs === item.key ? "border-accent/60 bg-accent/10" : "border-white/10 hover:bg-white/5"}`}>
                    <span className={`mt-0.5 flex h-3.5 w-3.5 shrink-0 items-center justify-center rounded-full border ${useAs === item.key ? "border-violet-400 bg-violet-400 text-surface" : "border-zinc-600"}`}>{useAs === item.key && <Check className="h-2.5 w-2.5" />}</span>
                    <span><span className="block text-xs font-medium text-zinc-100">{item.title}</span><span className="mt-0.5 block text-[10px] leading-relaxed text-zinc-400">{reason ? "Unavailable in the current video mode" : item.hint}</span></span>
                  </button>;
                })}
              </div>
            </div>
            {purpose === "reference" ? <>
              <div><p className="mb-1.5 text-[11px] font-medium text-zinc-300">Send with</p><div className="grid grid-cols-3 gap-1">
                {([{ key: "image", label: "Still image" }, { key: "video", label: "Video" }, { key: "both", label: "Both" }] as const).map(item => {
                  const reason = visualInputUnavailableReason(scene, models, purpose, role, item.key);
                  return <button type="button" key={item.key} aria-pressed={usage === item.key} disabled={saving || !!reason} title={reason || `Use this reference for ${item.label.toLowerCase()} generation`} onClick={() => setUsage(item.key)} className={`rounded-md border px-2 py-2 text-[11px] disabled:cursor-not-allowed disabled:opacity-40 ${usage === item.key ? "border-accent/60 bg-accent/15 text-accent" : "border-white/10 text-zinc-300 hover:bg-white/5"}`}>{item.label}</button>;
                })}
              </div>
                <p className="mt-2 text-[11px] leading-relaxed text-zinc-400">{usage === "image" ? "Used to generate the scene still. Animate that still to carry its setting and cast into the video." : usage === "video" ? "Sent directly to the video model alongside its other supported inputs." : "Sent when generating the still and again when generating the video."}</p>
                {usage === "image" && videoScopeReason && <p className="mt-2 text-[10px] leading-relaxed text-zinc-500">{videoScopeReason}</p>}
              </div>
              <label className="block space-y-1.5 text-[11px] text-zinc-400"><span>{role === "character" ? "Character name" : "Reference label"}{role === "character" ? " · required" : " · optional"}</span>
                {kling && view === "additional" ? <select aria-label="Character reference name" className={fieldClass} value={label} disabled={saving} onChange={event => setLabel(event.target.value)}><option value="">Choose the same character</option>{namedGroups.map(name => <option key={name} value={name}>{name}</option>)}</select>
                  : <input aria-label={role === "character" ? "Character reference name" : "Location reference label"} maxLength={100} value={label} disabled={saving} onChange={event => setLabel(event.target.value)} placeholder={role === "character" ? "e.g. Lyra" : "e.g. Alley by the red door"} className={fieldClass} />}
              </label>
              {kling && <div className="space-y-2 rounded-lg border border-violet-400/20 bg-violet-500/5 p-2.5">
                <label className="flex items-center gap-2 text-[11px] text-zinc-300"><span className="shrink-0">Character view</span><select aria-label="Kling character reference view" className={fieldClass} value={view} disabled={saving} onChange={event => { const next = event.target.value as "front" | "additional"; setView(next); if (next === "additional" && !namedGroups.includes(label)) setLabel(namedGroups[0] || ""); }}><option value="front">{model?.fal_kling_mode === "o3" ? "Single image / front view" : "Front view"}</option><option value="additional" disabled={!namedGroups.length}>Additional Element view</option></select></label>
                <p className="text-[10px] leading-relaxed text-zinc-400">{model?.fal_kling_mode === "o3" ? "One image is enough for O3 appearance guidance. Optionally add 1–3 extra views under the same character name to create a multi-view Element. Characters may enter later." : "Kling V3 needs a front view + 1–3 different views per Element. Include the character in a supplied first or last frame."}</p>
                {duplicateFront && <p className="text-[10px] leading-relaxed text-amber-200">This character already has a front view. Choose Additional view to add another image.</p>}
              </div>}
            </> : <p className="text-[11px] leading-relaxed text-zinc-400">{purpose === "first_frame" ? "Saves a new active scene still and turns off previous-scene chaining. Existing image versions stay in history. No image generation is needed." : "Saves a separate ending target. Your first frame stays unchanged. The model will try to reach this composition; review the rendered transition."}</p>}
            <div className="border-t border-white/10 pt-3 text-[10px] leading-relaxed text-zinc-500">
              <p>Video: {model?.name || scene.video_model} · {videoProviderLabel(route.provider)}</p>
              <p>Still: {models.image[scene.image_model]?.name || scene.image_model}</p>
              <p className="mt-2">Copied images stay pinned if the original scene or portrait changes.</p>
            </div>
            {unsupportedReason && <p role="status" className="rounded-md border border-amber-400/20 bg-amber-400/5 p-2 text-[11px] leading-relaxed text-amber-200">{unsupportedReason}</p>}
          </section>
        </div>
        <footer className="flex shrink-0 flex-wrap items-center justify-between gap-3 border-t border-white/10 px-5 py-3">
          <div className="min-w-0 flex-1">{error ? <p role="alert" className="text-xs text-red-300">{error}</p> : <p className="text-[11px] text-zinc-500">{previewUrl ? `${sourceDescription}${crop ? " · cropped" : ""}` : "Select an image to continue."}<span className="block">This saves a snapshot. Rendering is separate.</span></p>}</div>
          <div className="flex shrink-0 items-center gap-2">
            <button type="button" disabled={saving} onClick={onClose} className="rounded-lg px-3 py-2 text-xs text-zinc-400 hover:bg-white/5 hover:text-white disabled:opacity-50">Cancel</button>
            <button type="button" disabled={!canUse} onClick={submit} className="inline-flex items-center gap-2 rounded-lg bg-accent px-4 py-2 text-xs font-medium text-white hover:bg-accent-hover disabled:cursor-not-allowed disabled:opacity-40">
              {saving ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Check className="h-3.5 w-3.5" />}{saving ? "Saving…" : purpose === "first_frame" ? `Use as ${firstFrameLabel.toLowerCase()}` : purpose === "last_frame" ? `Use as ${lastFrameLabel.toLowerCase()}` : sourceKind === "video_frame" ? "Use this frame" : "Add reference"}
            </button>
          </div>
        </footer>
      </div>
    </div>, document.body,
  );
}
