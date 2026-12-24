"use client";
import AssistantPicker, { useAssistant } from "@/components/studio/AssistantPicker";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Image as ImageIcon, Video, Square, Trash2, Link2, Download, Wand2, Loader2, X, Users, ImageOff, AlertCircle, MoreHorizontal } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { imagePriceLabel, imageProvider } from "@/lib/imageModels";
import { modeLabel } from "@/lib/modelComparison";
import { api } from "@/lib/api";
import { useConfirm } from "@/components/ConfirmDialog";
import type { Project, Scene, Song, GenerationJob, ModelsConfig, VisualInputPurpose, VisualReferenceUsage } from "@/lib/types";
import { hasResumableVideoJob, hasVideoUpdates, isSceneBusy, singleGenerationForce, videoReadinessReason } from "@/lib/generationView";
import { implicitReferenceCharacters, videoVisualReferences } from "@/lib/visualReferenceReadiness";
import Lightbox from "../../Lightbox";
import ScenePreview from "./ScenePreview";
import SceneBrief from "./DescriptionWithPromptTooltip";
import { StatusPill, ExpandedBadge, SceneErrorBanner } from "./SceneStatus";
import FrameSlot from "./FrameSlot";
import SceneVideoSettings from "./SceneVideoSettings";
import StillReferenceInputs from "./StillReferenceInputs";
import VisualInputPicker from "./VisualInputPicker";
import VisualReferenceStrip from "./VisualReferenceStrip";
import { fmt, fmtCost } from "./shared";
import { audioUsesFirstFrame, usesSongAudio, videoCapabilities, videoProvider } from "@/lib/videoModels";

export default function SceneGenRow({
  active, scene, models, song, sceneCost, sceneJobs, onRefresh, generationDisabled = false, onSettingsDirtyChange, onNavigate,
}: {
  active: boolean;
  scene: Scene;
  models?: ModelsConfig;
  song?: Song;
  sceneCost: number;
  sceneJobs: GenerationJob[];
  onRefresh: () => void;
  generationDisabled?: boolean;
  onNavigate: (id: number) => void;
  onSettingsDirtyChange?: (sceneId: number, dirty: boolean) => void;
}) {
  const qc = useQueryClient();
  const confirm = useConfirm();
  const [actionError, setActionError] = useState<string | null>(null);
  const [checkingPreflight, setCheckingPreflight] = useState(false);
  const [settingsDirty, setSettingsDirty] = useState(false);
  const [settingsSaving, setSettingsSaving] = useState(false);
  const [pickerIntent, setPickerIntent] = useState<{ purpose: VisualInputPurpose; usage: VisualReferenceUsage } | null>(null);
  const submissionLock = useRef(false);
  useEffect(() => { onSettingsDirtyChange?.(scene.id, settingsDirty || !!pickerIntent); }, [onSettingsDirtyChange, scene.id, settingsDirty, pickerIntent]);
  useEffect(() => () => { onSettingsDirtyChange?.(scene.id, false); }, [onSettingsDirtyChange, scene.id]);
  const referenceSaved = (updated: Scene) => {
    qc.setQueryData<Project>(["project", scene.project_id], current => current ? {
      ...current, scenes: current.scenes?.map(item => item.id === updated.id ? updated : item),
    } : current);
    onRefresh();
  };
  const removeReference = useMutation({
    mutationFn: (id: number) => api.scenes.deleteVisualReference(scene.id, id),
    onSuccess: referenceSaved,
    onError: (error) => setActionError(error.message),
  });
  const changeReferenceUsage = useMutation({
    mutationFn: ({ id, usage }: { id: number; usage: VisualReferenceUsage }) => api.scenes.updateVisualReference(scene.id, id, { usage }),
    onSuccess: referenceSaved,
    onError: (error) => setActionError(error.message),
  });

  const generate = useMutation({
    mutationFn: ({ phase, force }: { phase: "image" | "video" | "all"; force: boolean }) =>
      api.generation.generateScene(scene.id, force, phase),
    onSuccess: onRefresh,
    onError: (error) => setActionError((error as Error).message),
  });
  const cancel = useMutation({
    mutationFn: () => api.generation.cancelScene(scene.id),
    onSuccess: onRefresh,
    onError: (error) => setActionError((error as Error).message),
  });
  const activate = useMutation({
    mutationFn: (assetId: number) => api.scenes.activateAsset(scene.id, assetId),
    onSuccess: onRefresh,
    onError: (error) => setActionError((error as Error).message),
  });
  const deleteAsset = useMutation({
    mutationFn: (assetId: number) => api.scenes.deleteAsset(scene.id, assetId),
    onSuccess: onRefresh,
    onError: (error) => setActionError(error.message),
  });
  const clearScene = useMutation({
    mutationFn: () => api.scenes.clear(scene.id),
    onSuccess: onRefresh,
    onError: (error) => setActionError(error.message),
  });
  // Full scene delete (different from clear-assets above). Cascades to all
  // assets + prompt versions. Backend also auto-unlinks the NEXT scene's
  // chain_from_prev if it pointed here, so we don't leave a dangling chain.
  const deleteScene = useMutation({
    mutationFn: () => api.scenes.delete(scene.id),
    onSuccess: onRefresh,
    onError: (error) => setActionError(error.message),
  });
  const uploadVideo = useMutation({
    mutationFn: (file: File) => api.scenes.uploadVideo(scene.id, file),
    onSuccess: onRefresh,
    onError: (error) => setActionError((error as Error).message),
  });
  const uploadImage = useMutation({
    mutationFn: (file: File) => api.scenes.uploadImage(scene.id, file),
    onSuccess: onRefresh,
    onError: (error) => setActionError(error.message),
  });
  const activatePrompt = useMutation({
    mutationFn: (versionId: number) => api.scenes.activatePrompt(scene.id, versionId),
    onSuccess: onRefresh,
    onError: (error) => setActionError(error.message),
  });
  const deletePrompt = useMutation({
    mutationFn: (versionId: number) => api.scenes.deletePrompt(scene.id, versionId),
    onSuccess: onRefresh,
    onError: (error) => setActionError(error.message),
  });
  const [showPreview, setShowPreview] = useState(false);
  const [showImage, setShowImage] = useState(false);

  // Vision-grounded continuation prompt. Generates video + image prompts for
  // this chained scene by feeding the LLM the PREV scene's actual last frame
  // as visual context, so the motion flows naturally from where the previous
  // clip ended (no teleporting characters, no jump cuts).
  const { modelId: writer } = useAssistant(scene.project_id);
  const continuationPrompt = useMutation({
    mutationFn: () => api.scenes.generateContinuationPrompt(scene.id, writer),
    onSuccess: onRefresh,
  });
  const continuationErr = continuationPrompt.error instanceof Error
    ? continuationPrompt.error.message
    : null;

  // "Chain to next" — creates scene N+1 (or enables chain on existing N+1).
  // The icon on THIS row reflects the state of the NEXT scene's chain,
  // because that's the relationship the user is controlling. See backend
  // `/scenes/{id}/chain-next` for the three cases (create / enable / no-op).
  const chainNext = useMutation({
    mutationFn: () => api.scenes.chainToNext(scene.id),
    onSuccess: async () => { await onRefresh(); const next = qc.getQueryData<Project>(["project", scene.project_id])?.scenes?.find(s => s.order===scene.order+1); if(next) onNavigate(next.id); },
  });
  const chainNextErr = chainNext.error instanceof Error ? chainNext.error.message : null;

  // A scene is already busy as soon as the backend claims it. The worker may
  // not have advanced the public status from "pending" yet, so relying only on
  // generating_* hides Stop and leaves the generation buttons incorrectly live.
  const hasGenerationClaim = !!scene.generation_run_id;
  const isRunning = isSceneBusy(scene);
  const updated = hasVideoUpdates(scene);
  const hasImage = !!scene.reference_image_url;
  const hasVideo = !!scene.video_url;
  const imageAssets = scene.assets?.filter((a) => a.asset_type === "image") || [];
  const videoAssets = scene.assets?.filter((a) => a.asset_type === "video") || [];

  // Pull adjacent scenes from the cached project query.
  //  - prevScene: the one before this one. Used to display the chained
  //    first-frame on THIS scene's left slot (when this scene is chained).
  //  - nextScene: the one after this one. Drives the NEW "chain to next"
  //    icon — it represents whether the NEXT clip picks up exactly where
  //    THIS one ends, not whether this one picks up from the prev.
  const project = qc.getQueryData<Project>(["project", scene.project_id]);
  const allScenes: Scene[] = project?.scenes || [];
  const prevScene = allScenes.find((s) => s.order === scene.order - 1);
  const nextScene = allScenes.find((s) => s.order === scene.order + 1);
  // True if this scene's video acts as the visual anchor for scene N+1.
  // = next scene exists AND has chain_from_prev=true.
  const nextChainedFromHere = !!nextScene && !!nextScene.chain_from_prev;
  // chainActive (kept for the existing first-frame display logic): is THIS
  // scene chained from prev? That's still the field driving rendering — the
  // icon's semantics just point the other direction now.
  const canChain = scene.order > 1;
  const chainActive = !!scene.chain_from_prev && canChain;
  const hasChainFrame = chainActive && !!prevScene?.extracted_last_frame_url && !prevScene?.video_timing_stale;

  const videoModelCfg = models?.video?.[scene.video_model];
  const audioSyncActive = usesSongAudio(videoModelCfg, scene.audio_sync_enabled);
  const audioUsesFrame = audioSyncActive && audioUsesFirstFrame(videoModelCfg);
  const videoRoute = videoCapabilities(videoModelCfg, audioSyncActive, scene.video_reference_mode);
  const characterReferenceMode = (
    !audioSyncActive
    && !!videoModelCfg?.supports_reference_images
    && scene.video_reference_mode === "character"
  );
  const nextVideoProvider = videoProvider(videoModelCfg, audioSyncActive);
  // Show the same named portraits used by preflight; route readiness is shared with bulk generation.
  const namedReferenceCharacters = implicitReferenceCharacters(scene, project, "image");
  const passedCharacterReferences = implicitReferenceCharacters(scene, project, "video").filter(character => !!character.reference_image_url);
  const addedVideoReferences = videoVisualReferences(scene);
  const videoReferenceCount = passedCharacterReferences.length + addedVideoReferences.length;
  const addedStillReferenceCount = (scene.visual_references || []).filter(reference => reference.usage !== "video").length;
  const resumable = !isRunning && hasResumableVideoJob(sceneJobs);
  const videoBlockedReason = project ? videoReadinessReason(scene, project, models) : "Refreshing project settings…";
  const canGenerateVideo = resumable || !videoBlockedReason;
  const actionBusy = generationDisabled || generate.isPending || checkingPreflight || isRunning || settingsSaving
    || uploadImage.isPending || uploadVideo.isPending || activate.isPending || deleteAsset.isPending || clearScene.isPending || deleteScene.isPending
    || activatePrompt.isPending || deletePrompt.isPending || continuationPrompt.isPending || chainNext.isPending
    || !!pickerIntent || removeReference.isPending || changeReferenceUsage.isPending;
  const stillModel = models?.image[scene.image_model];
  const stillLimit = stillModel?.supports_reference_images===false ? 0 : stillModel?.max_reference_images;
  const stillCount = namedReferenceCharacters.filter(c=>c.reference_image_url).length + addedStillReferenceCount;
  const overLimit = stillLimit != null && stillCount > stillLimit;
  const imageUnavailable = stillModel?.available === false || !stillModel || overLimit;

  const activeVideoAsset = videoAssets.find((a) => a.is_active);
  // Pull the recorded provider from the active video asset's metadata_json.
  const renderedVideoProvider = (() => {
    if (!activeVideoAsset?.metadata_json || activeVideoAsset.model_used === "uploaded") return null;
    try {
      const meta = JSON.parse(activeVideoAsset.metadata_json);
      return meta.provider || "openrouter";
    } catch {
      return null;
    }
  })();
  const renderedVideoResolution = (() => {
    if (!activeVideoAsset?.metadata_json) return null;
    try {
      return JSON.parse(activeVideoAsset.metadata_json).resolution || null;
    } catch {
      return null;
    }
  })();

  const runSingleGeneration = async (
    phase: "image" | "video" | "all",
    force: boolean,
  ) => {
    if (submissionLock.current || actionBusy || settingsDirty) return;
    force = singleGenerationForce(scene, phase, force, resumable);
    submissionLock.current = true;
    setActionError(null);
    setCheckingPreflight(true);
    try {
      const report = await api.generation.preflight(
        scene.project_id,
        phase,
        [scene.id],
        force,
      );
      const item = report.scenes[0];
      if (!item) {
        setActionError("This scene is not eligible for the requested operation.");
        return;
      }
      if (!item.ready) {
        setActionError(item.errors.join("\n"));
        return;
      }
      const ok = await confirm({
        title: item.resuming ? `Resume video for scene #${scene.order}?` : `${force ? "Generate a new" : "Generate"} ${phase === "image" ? "still" : "video"} for scene #${scene.order}?`,
        message: [
          item.resuming ? null : phase === "image"
            ? [stillModel?.name, imageProvider(stillModel), stillCount + " guide images"].filter(Boolean).join(" · ")
            : [videoModelCfg?.name, scene.resolution, Number((scene.audio_end-scene.audio_start).toFixed(3)) + "s", modeLabel(videoRoute)].filter(Boolean).join(" · "),
          item.resuming || phase === "image" ? null : [
            chainActive ? "Linked from scene " + (scene.order-1)
              : videoRoute.firstFrame ? videoRoute.frameAnchoring === "guided" ? "Opening guide" : "Scene first frame"
              : audioSyncActive && hasImage ? "Scene image as a guide" : null,
            scene.target_end_frame_url ? videoRoute.frameAnchoring === "guided" ? "Ending guide" : "Last frame" : null,
            videoModelCfg?.fal_kling_mode ? (scene.kling_elements || []).length + " saved Elements + " + addedVideoReferences.length + " attached images"
              : videoRoute.characterReferences ? videoReferenceCount + " cast / location references" : null,
            audioSyncActive ? "Song " + fmt(scene.audio_start) + "–" + fmt(scene.audio_end) : "Song at export",
          ].filter(Boolean).join(" · "),
          item.provider === "codex" ? null : "Estimated new cost " + fmtCost(item.estimated_cost) + (item.provider ? " via " + item.provider : ""),
          item.resuming ? "Continue checking the existing provider job. A new render will not be submitted." : null,
          item.will_generate_image && phase !== "image"
            ? "A reference still will be generated first and is included in the estimate."
            : null,
          item.warnings.length ? `• ${item.warnings.join("\n• ")}` : null,
          force ? "The current successful asset remains in variant history." : null,
        ].filter(Boolean).join("\n\n"),
        confirmLabel: item.resuming ? "Resume video" : phase === "image" ? "Generate still" : "Generate video",
      });
      if (ok) await generate.mutateAsync({ phase, force });
    } catch (error) {
      setActionError((error as Error).message || "Preflight failed");
      onRefresh();
    } finally {
      submissionLock.current = false;
      setCheckingPreflight(false);
    }
  };

  return (
    <div id={`scene-${scene.id}`} className={`bg-surface-1 rounded-xl min-w-0 border ${
      scene.status === "done" ? "border-white/10" :
      scene.status === "error" ? "border-red-700/40" :
      isRunning ? "border-accent/40" : "border-white/5"
    }`}>
      {/* Top row: scene #, time, status, description, action buttons */}
      <div className="flex flex-wrap items-center gap-2 px-4 py-3 border-b border-white/5">
        <span className="text-base font-semibold text-zinc-100 shrink-0">
          Scene {scene.order}
        </span>
        <span className="text-[11px] font-mono text-zinc-400 shrink-0">
          {fmt(scene.audio_start)}–{fmt(scene.audio_end)}
        </span>
        <StatusPill status={scene.cancel_requested ? "stopping" : hasGenerationClaim && !["generating_image", "generating_video"].includes(scene.status) ? "queued" : updated ? "updated" : scene.status} />
        <ExpandedBadge expanded={!!scene.prompts_expanded} />
        {sceneCost > 0 && (
          <span
            className="text-xs font-mono text-zinc-400 shrink-0"
            title={sceneJobs.map((j) => `${j.job_type}: ${fmtCost(j.cost_usd)} — ${j.cost_detail || ""}`).join("\n")}
          >
            Spent {fmtCost(sceneCost)}
          </span>
        )}
        <div className="flex-1" />
        {/* Existing links are edited on the receiving scene, beside its source image. */}
        {nextChainedFromHere && <button type="button" onClick={()=>onNavigate(nextScene.id)} className="inline-flex items-center gap-1.5 text-[11px] text-emerald-300 hover:underline" title={`Scene ${nextScene.order} uses this video’s final image. Change its source in Settings & inputs.`}><Link2 className="h-3.5 w-3.5" /> Continues into {nextScene.order}</button>}
        {!nextScene && (!song?.duration || scene.audio_end < song.duration - 0.001) && <button type="button"
          onClick={async () => {
            const seconds = Number((scene.audio_end - scene.audio_start).toFixed(3));
            const remaining = song?.duration ? Math.max(0, song.duration - scene.audio_end) : null;
            if (await confirm({
              title: "Add linked scene " + (scene.order + 1) + "?",
              message: "Creates a " + seconds + "s scene starting at " + fmt(scene.audio_end) + " with this video’s final frame as its source. You can edit the length and prompts before rendering."
                + (remaining !== null && remaining < seconds ? " Only " + remaining.toFixed(1) + "s of song remain. Check the length in Scene plan." : ""),
              confirmLabel: "Add linked scene",
            })) chainNext.mutate();
          }}
          disabled={actionBusy || settingsDirty}
          className="inline-flex items-center gap-1.5 shrink-0 px-2 py-1.5 rounded-lg text-[11px] text-zinc-400 transition-colors hover:bg-white/5 hover:text-emerald-300 disabled:opacity-50"
          title={`Add scene ${scene.order + 1} using this scene’s final frame. Its prompts can then be written with Write continuation.`}
        >
          {chainNext.isPending
            ? <Loader2 className="w-3.5 h-3.5 animate-spin" />
            : <Link2 className="w-3.5 h-3.5" />}
          Add continuation
        </button>}
        {/* Vision-grounded continuation prompt — populates THIS scene's
            prompts using the PREV scene's actual rendered last frame. Only
            meaningful when this scene is chained from prev AND prev's video
            has been rendered (so the extracted last frame is on disk).
            Hidden otherwise (the backend would 400 with "generate prev
            scene first" — better to just not show the button). */}
        {chainActive && hasChainFrame && videoModelCfg?.accepts_video_prompt !== false && <>
          <AssistantPicker projectId={scene.project_id} disabled={continuationPrompt.isPending} />
          <button
            onClick={() => continuationPrompt.mutate()}
            disabled={!writer || continuationPrompt.isPending || actionBusy || settingsDirty}
            className="inline-flex items-center gap-1.5 shrink-0 px-2 py-1.5 text-[11px] rounded-lg transition-colors text-zinc-400 hover:bg-white/5 hover:text-violet-300 disabled:opacity-50"
            title={
              `Write a video prompt using the saved brief and the final frame of scene ${prevScene?.order ?? scene.order - 1}. ` +
              `The image is treated as an opening anchor or a composition reference according to this model's input mode. ` +
              (scene.video_prompt
                ? "Creates a new active prompt version; the previous prompt stays in history."
                : "Fills in the empty prompts so you can generate video next.")
            }
          >
            {continuationPrompt.isPending
              ? <Loader2 className="w-3.5 h-3.5 animate-spin" />
              : <Wand2 className="w-3.5 h-3.5" />}
            Write continuation
          </button>
        </>}
        {isRunning && (
          <button type="button" onClick={() => cancel.mutate()} disabled={cancel.isPending || scene.cancel_requested} className="flex shrink-0 items-center gap-1.5 rounded-lg border border-red-500/30 bg-red-500/15 px-3 py-2 text-xs text-red-300 hover:bg-red-500/30 disabled:opacity-50">
            <Square className="h-3.5 w-3.5" />{scene.cancel_requested ? "Stopping…" : "Stop generation"}
          </button>
        )}
        <details className="relative" onKeyDown={event => { if (event.key === "Escape") event.currentTarget.open = false; }}>
          <summary className="flex cursor-pointer list-none items-center gap-1 rounded-lg border border-white/10 px-2 py-1.5 text-[11px] text-zinc-400 hover:bg-white/5" aria-label={`More actions for scene ${scene.order}`}><MoreHorizontal className="h-4 w-4" /> More</summary>
          <div className="absolute right-0 top-full z-30 mt-2 w-52 space-y-1 rounded-xl border border-white/15 bg-surface-2 p-2 shadow-xl">
        {song && hasVideo && <a href={`/api/scenes/${scene.id}/preview-video?download=true`} download
          className="flex w-full items-center gap-2 rounded-lg px-2 py-2 text-left text-xs text-zinc-300 hover:bg-white/5">
          <Download className="w-3.5 h-3.5" /> Download video with song
        </a>}
        {song && (
          <a
            href={api.scenes.audioChunkUrl(scene.id)}
            download
            className="flex w-full items-center gap-2 rounded-lg px-2 py-2 text-left text-xs text-zinc-300 hover:bg-white/5"
            title={`Download this scene's audio segment (${fmt(scene.audio_start)}–${fmt(scene.audio_end)}, sliced from the song). Use it to test models in their web UI with the exact audio our backend would send.`}
          >
            <Download className="w-3.5 h-3.5" />
            Download song segment
          </a>
        )}
        {!isRunning && (hasImage || hasVideo || (scene.assets?.length || 0) > 0) && (
          <button
            onClick={async () => {
              if (await confirm({
                title: `Clear scene #${scene.order}`,
                message: "Clear all generated content for this scene?\nDescription and prompts stay; images and videos will be deleted.",
                confirmLabel: "Clear scene",
                destructive: true,
              })) {
                clearScene.mutate();
              }
            }}
            disabled={actionBusy || settingsDirty}
            className="flex w-full items-center gap-2 rounded-lg px-2 py-2 text-left text-xs text-zinc-300 hover:bg-red-500/10 hover:text-red-300 disabled:opacity-50"
            title="Clear all generated assets for this scene (keeps description and prompts so you can regenerate)"
          >
            <Trash2 className="w-3.5 h-3.5" />
            Clear generated assets
          </button>
        )}
        {/* Full scene delete — removes the row itself, all its assets, all
            its prompt versions, and unlinks the next scene's chain_from_prev
            if it pointed here. Distinct from the clear-assets trash above:
            this is a "remove this scene from the plan" action. Always visible
            (you may want to delete a scene that hasn't been generated yet). */}
        {!isRunning && (
          <button
            onClick={async () => {
              const willUnlinkNext = !!nextChainedFromHere;
              const assetCount = scene.assets?.length || 0;
              const msg = [
                `Permanently remove scene #${scene.order} from this project.`,
                assetCount > 0
                  ? `${assetCount} asset${assetCount === 1 ? "" : "s"} (images / videos / prompt versions) will be deleted too.`
                  : "No assets to delete.",
                willUnlinkNext
                  ? `Scene #${nextScene?.order} was chained from here — its chain will be cleared (the scene itself stays in place; you can re-chain or generate it standalone).`
                  : null,
              ].filter(Boolean).join("\n");
              if (await confirm({
                title: `Delete scene #${scene.order}?`,
                message: msg,
                confirmLabel: "Delete scene",
                destructive: true,
              })) {
                deleteScene.mutate();
              }
            }}
            disabled={actionBusy || settingsDirty}
            className="flex w-full items-center gap-2 rounded-lg px-2 py-2 text-left text-xs text-red-300 hover:bg-red-500/10 disabled:opacity-50"
            title={
              nextChainedFromHere
                ? `Delete scene #${scene.order} entirely. Also unlinks scene #${nextScene?.order} (its chain to this scene will clear).`
                : `Delete scene #${scene.order} entirely (removes from the plan + all its assets + prompt history).`
            }
          >
            <X className="w-3.5 h-3.5" />
            Delete scene
          </button>
        )}
          </div>
        </details>
      </div>

      <SceneBrief scene={scene} song={active ? song : undefined} />
      {models && <SceneVideoSettings scene={scene} project={project} models={models} disabled={actionBusy} onRefresh={onRefresh} onError={setActionError} onDirtyChange={setSettingsDirty} onSavingChange={setSettingsSaving}
        onChooseFirstFrame={resumable ? undefined : () => setPickerIntent({purpose:"first_frame",usage:"video"})}
        onAddReference={resumable ? undefined : () => setPickerIntent({purpose:"reference",usage:"video"})}
        onChooseLastFrame={resumable ? undefined : () => setPickerIntent({ purpose: "last_frame", usage: "video" })} />}
      {models && project && <VisualReferenceStrip scene={scene} project={project} models={models} disabled={actionBusy || settingsDirty || resumable}
        onAdd={() => { setActionError(null); setPickerIntent({ purpose: "reference", usage: characterReferenceMode ? "video" : "image" }); }}
        onRemove={id => removeReference.mutate(id)} onUsageChange={(id, usage) => changeReferenceUsage.mutate({ id, usage })} />}

      {scene.error_message && (
        <SceneErrorBanner
          scene={scene}
          onSoftened={onRefresh}
          onDismissed={onRefresh}
        />
      )}
      {!isRunning && !settingsDirty && !resumable && videoBlockedReason && !!models && (!hasVideo || videoModelCfg) && (
        <div className="mx-3 mt-2 rounded-md border border-amber-700/40 bg-amber-900/20 px-2.5 py-2 text-[11px] text-amber-300">
          <span className="font-medium">{hasVideo ? "Before regenerating" : "Next step"} · </span>{videoBlockedReason}
        </div>
      )}
      {!isRunning && !settingsDirty && imageUnavailable && models && (!hasImage || stillModel) && <p className="mx-3 mt-2 rounded-md border border-amber-700/40 px-2.5 py-2 text-xs text-amber-300">{overLimit ? `The still has ${stillCount} references and this model allows ${stillLimit}. Reduce the references or change the model.` : stillModel?.unavailable_reason || "The selected still model has retired."} Choose a different still image model in Settings & inputs.</p>}
      {resumable && <p className="mx-3 mt-2 rounded-md border border-sky-700/40 bg-sky-900/15 px-2.5 py-2 text-xs text-sky-200">A submitted video job can be resumed. Check its result before starting another render.</p>}
      {checkingPreflight && <p role="status" className="mx-3 mt-2 text-xs text-zinc-400">Checking settings and estimated cost…</p>}
      {actionError && (
        <div className="mx-3 mt-2 flex items-start justify-between gap-2 whitespace-pre-line rounded-md border border-red-800/40 bg-red-900/20 px-2.5 py-2 text-[11px] text-red-300">
          <span>{actionError}</span>
          <button
            type="button"
            onClick={() => setActionError(null)}
            className="shrink-0 text-red-400/70 hover:text-red-200"
            aria-label="Dismiss scene action error"
          >
            ×
          </button>
        </div>
      )}
      {continuationErr && (
        <div className="mx-3 mt-1 mb-1 bg-amber-900/20 border border-amber-800/40 rounded-md px-2.5 py-1.5 text-[11px] text-amber-300 flex items-start justify-between gap-2">
          <div>
            <span className="font-medium">Couldn't generate continuation prompt: </span>
            {continuationErr.length > 300 ? continuationErr.slice(0, 300) + "…" : continuationErr}
          </div>
          <button
            onClick={() => continuationPrompt.reset()}
            className="text-amber-400/60 hover:text-amber-200 shrink-0"
            title="Dismiss"
          >✕</button>
        </div>
      )}
      {chainNextErr && (
        <div className="mx-3 mt-1 mb-1 bg-amber-900/20 border border-amber-800/40 rounded-md px-2.5 py-1.5 text-[11px] text-amber-300 flex items-start justify-between gap-2">
          <div>
            <span className="font-medium">Couldn't chain to next: </span>
            {chainNextErr.length > 300 ? chainNextErr.slice(0, 300) + "…" : chainNextErr}
          </div>
          <button
            onClick={() => chainNext.reset()}
            className="text-amber-400/60 hover:text-amber-200 shrink-0"
            title="Dismiss"
          >✕</button>
        </div>
      )}
      {/* Saved inputs and rendered output remain visible while settings are collapsed. */}
      <div className="grid grid-cols-1 gap-3 p-3 md:grid-cols-2">
        {characterReferenceMode ? (
          <div className="bg-surface-3 rounded-xl border border-violet-500/25 p-3 flex flex-col gap-3">
            <div className="flex items-center justify-between gap-2">
              <span className="text-xs font-medium text-text-secondary flex items-center gap-1.5">
                <Users className="w-3 h-3 text-violet-400" />
                Video image references
              </span>
              <span className="text-[10px] text-violet-300 bg-violet-500/10 border border-violet-500/25 rounded px-1.5 py-0.5">
                {videoReferenceCount} image{videoReferenceCount === 1 ? "" : "s"}
              </span>
            </div>

            <div className="aspect-video rounded border border-violet-500/20 bg-violet-500/[0.04] px-3 flex flex-col justify-center gap-2">
              <div>
                <div className="flex items-center gap-1.5 text-[11px] font-medium text-violet-200">
                  <ImageOff className="w-3.5 h-3.5 shrink-0" />
                  No first frame is sent
                </div>
                <p className="text-xs leading-relaxed text-zinc-400 mt-1">
                  The prompt controls the opening composition. These images guide character identity and the setting.
                </p>
              </div>

              {videoReferenceCount > 0 ? (
                <div className="flex items-center gap-1.5 flex-wrap">
                  {addedVideoReferences.map(reference => <span key={`reference-${reference.id}`} className="flex items-center gap-1.5 rounded-full bg-surface-2 border border-violet-500/25 pr-2" title={`${reference.label} · ${reference.role} · managed in the image inputs row above`}>
                    <img src={reference.url} alt="" className="w-6 h-6 rounded-full object-cover" /><span className="text-xs text-violet-200">{reference.label}</span>
                  </span>)}
                  {passedCharacterReferences.map((character) => (
                    <div
                      key={character.id}
                      className="flex items-center gap-1.5 rounded-full bg-surface-2 border border-violet-500/25 pr-2"
                      title={`${character.name} will be sent as a character reference`}
                    >
                      <img
                        src={character.reference_image_url}
                        alt=""
                        className="w-6 h-6 rounded-full object-cover border border-violet-400/30"
                      />
                      <span className="text-xs font-medium text-violet-200">{character.name}</span>
                    </div>
                  ))}
                </div>
              ) : (
                <div className="flex items-start gap-1.5 text-xs leading-relaxed text-amber-300">
                  <AlertCircle className="w-3 h-3 mt-0.5 shrink-0" />
                  Use Add image to attach a video reference, or name a saved character in the prompt.
                </div>
              )}
            </div>

            <div className="flex items-center justify-between gap-2">
              <p className="text-[11px] leading-relaxed text-zinc-400">
                {videoReferenceCount > 0
                  ? `${videoReferenceCount} reference image${videoReferenceCount === 1 ? "" : "s"} will be sent; the saved still is bypassed.`
                  : "Add a reference before generating the video."}
              </p>
              {hasImage && (
                <button
                  type="button"
                  onClick={() => setShowImage(true)}
                  className="shrink-0 text-[11px] text-text-secondary hover:text-text-primary underline underline-offset-2"
                  title="View the saved still; it will not be sent in Character mode"
                >
                  View saved still
                </button>
              )}
            </div>
            <StillReferenceInputs limit={stillLimit} references={namedReferenceCharacters} sceneOrder={scene.order} addedReferenceCount={addedStillReferenceCount} />
            <div className="flex flex-wrap items-center gap-2">
              <button type="button" disabled={actionBusy || settingsDirty || imageUnavailable} onClick={() => runSingleGeneration("image", hasImage)} className="inline-flex items-center gap-2 rounded-lg border border-blue-500/30 bg-blue-500/15 px-3 py-2 text-xs text-blue-300 hover:bg-blue-500/25 disabled:opacity-50">
                {scene.status === "generating_image" ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <ImageIcon className="h-3.5 w-3.5" />}{hasImage ? "New still" : "Generate still"}{stillModel && !imageUnavailable && <span>{imagePriceLabel(stillModel, stillCount)}</span>}
              </button>
              <span className="text-[10px] text-zinc-500">To animate this still, choose First frame in Settings & inputs.</span>
            </div>
          </div>
        ) : (
        <FrameSlot
          title={videoRoute.frameAnchoring === "guided" ? "Opening guide" : audioSyncActive && !audioUsesFrame ? "Scene image reference" : "First frame"}
          assetType="image"
          assets={imageAssets}
          activeUrl={scene.reference_image_url}
          renderedWithLabel={(() => {
            const activeImg = imageAssets.find((a) => a.is_active);
            if (!activeImg) return null;
            if (activeImg.model_used === "reference-snapshot") return "Selected image";
            if (activeImg.model_used === "uploaded") return "Uploaded still";
            return models?.image?.[activeImg.model_used || ""]?.name
              || activeImg.model_used
              || null;
          })()}
          renderedProvider={(() => {
            const asset = imageAssets.find(item => item.is_active);
            if (!asset || ["uploaded","reference-snapshot"].includes(asset.model_used || "")) return null;
            try { return asset.metadata_json ? JSON.parse(asset.metadata_json).provider || "openrouter" : "openrouter"; }
            catch { return "openrouter"; }
          })()}
          nextModelLabel={stillModel?.name}
          nextProvider={stillModel && imageProvider(stillModel)}
          renderedResolution={null}
          nextResolution={null}
          disabled={actionBusy || settingsDirty}
          onUpload={(file) => uploadImage.mutate(file)}
          uploadLabel={chainActive ? "Upload a scene image and use it instead of the previous scene’s final frame" : "Upload a first frame or scene reference image"}
          uploading={uploadImage.isPending}
          onOpenLightbox={() => {
            // The slot shows either the scene's own rendered still OR the
            // chained prev-scene's extracted last frame. Use whichever is
            // currently being displayed so the lightbox opens the same image
            // the user clicked, not a stale `reference_image_url` of null.
            const displayed = chainActive
              ? prevScene?.extracted_last_frame_url
              : scene.reference_image_url;
            if (displayed) setShowImage(true);
          }}
          onActivate={(id) => activate.mutateAsync(id).then(() => undefined)}
          onDelete={(id) => deleteAsset.mutate(id)}
          modelLookup={models?.image}
          scene={scene}
          onPromptActivate={(id) => activatePrompt.mutate(id)}
          onPromptDelete={(id) => deletePrompt.mutate(id)}
          chainedFromUrl={hasChainFrame ? (prevScene?.extracted_last_frame_url ?? null) : null}
          chainedFromOrder={chainActive ? prevScene?.order ?? null : null}
          onDownloadUrl={
            (chainActive ? hasChainFrame : hasImage)
              ? api.scenes.firstFrameUrl(scene.id)
              : null
          }
          onDownloadLabel={
            chainActive
              ? `Download the chained first frame (scene #${prevScene?.order ?? scene.order - 1}'s extracted last frame)`
              : "Download this scene's reference still"
          }
          inputSummary={!chainActive && project ? <StillReferenceInputs limit={stillLimit} references={namedReferenceCharacters} sceneOrder={scene.order} addedReferenceCount={addedStillReferenceCount} /> : undefined}
          actionButton={
            chainActive ? <button className="studio-button" type="button" onClick={()=>prevScene && onNavigate(prevScene.id)} disabled={!prevScene}><Link2 className="h-3.5 w-3.5"/>Go to source · scene {prevScene?.order ?? scene.order - 1}</button>
            : <div className="flex flex-wrap gap-2"><button type="button" disabled={actionBusy || settingsDirty || imageUnavailable} onClick={() => runSingleGeneration("image", hasImage)} className="inline-flex items-center gap-2 rounded-lg border border-blue-500/30 bg-blue-500/15 px-3 py-2 text-xs text-blue-300 hover:bg-blue-500/25 disabled:opacity-50">
              {scene.status === "generating_image" ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <ImageIcon className="h-3.5 w-3.5" />}{imageAssets.length > 0 ? "New still" : "Generate still"}{stillModel && !imageUnavailable && <span>{imagePriceLabel(stillModel, stillCount)}</span>}
            </button>
            {videoRoute.firstFrame && <button className="studio-button" disabled={actionBusy || settingsDirty || resumable} type="button" onClick={()=>setPickerIntent({purpose:"first_frame",usage:"video"})}>Choose image…</button>}</div>
          }
        />
        )}

        <FrameSlot
          title="Video"
          assetType="video"
          assets={videoAssets}
          activeUrl={scene.video_url}
          renderedWithLabel={
            activeVideoAsset
              ? (activeVideoAsset.model_used?.includes(" + ")
                  ? activeVideoAsset.model_used
                  : (models?.video?.[activeVideoAsset.model_used || ""]?.name || activeVideoAsset.model_used || null))
              : null
          }
          renderedProvider={renderedVideoProvider}
          renderedResolution={renderedVideoResolution}
          nextModelLabel={videoModelCfg?.name}
          nextProvider={nextVideoProvider}
          nextResolution={scene.resolution}
          inputSummary={videoModelCfg && <div className="flex flex-wrap items-center gap-x-3 gap-y-2 rounded-lg border border-white/10 bg-surface-1 p-2.5 text-xs">
            {updated && <span className="w-full text-sky-300">This take uses earlier inputs. Regenerate to see the saved changes.</span>}
            {videoModelCfg?.accepts_video_prompt === false && <span className="text-amber-200">Still + song only. The video prompt stays saved and is skipped for this render.</span>}
            {videoRoute.lastFrame && (!videoRoute.endFrameMaxSeconds || scene.audio_end - scene.audio_start <= videoRoute.endFrameMaxSeconds) && <button type="button" className="flex items-center gap-2 text-left text-accent disabled:opacity-60" disabled={actionBusy || settingsDirty || resumable} onClick={()=>setPickerIntent({purpose:"last_frame",usage:"video"})}>
              {scene.target_end_frame_url ? <img src={scene.target_end_frame_url} className="h-9 w-16 rounded object-cover" alt="Saved target"/> : <ImageIcon className="h-4 w-4"/>}
              {scene.target_end_frame_url ? "Change" : "Add"} {videoRoute.frameAnchoring==="guided"?"ending guide":"last frame"}
            </button>}
            <span className="text-zinc-400">{audioSyncActive ? "Song · " + fmt(scene.audio_start) + "–" + fmt(scene.audio_end) : "Song at export"}</span>
            {videoRoute.characterReferences && <span className="text-zinc-300">{videoModelCfg?.fal_kling_mode ? (scene.kling_elements||[]).length+" selected Elements · "+addedVideoReferences.length+" attached images" : videoReferenceCount + " cast / location refs"}</span>}
          </div>}
          disabled={actionBusy || settingsDirty}
          onDownloadUrl={hasVideo ? scene.video_url : null}
          onDownloadLabel="Download the active video"
          onUpload={(f) => uploadVideo.mutate(f)}
          uploadLabel="Upload an MP4 as this scene's video — skips generation, saves as a new variant. Useful for plugging in a clip you rendered elsewhere."
          uploading={uploadVideo.isPending}
          onOpenLightbox={() => scene.video_url && setShowPreview(true)}
          onActivate={(id) => activate.mutateAsync(id).then(() => undefined)}
          onDelete={(id) => deleteAsset.mutate(id)}
          modelLookup={models?.video}
          scene={scene}
          onPromptActivate={(id) => activatePrompt.mutate(id)}
          onPromptDelete={(id) => deletePrompt.mutate(id)}
          actionButton={
            <button
              type="button"
              disabled={actionBusy || settingsDirty || !canGenerateVideo}
              onClick={() => runSingleGeneration("video", !resumable && hasVideo)}
              className={hasVideo ? "studio-button" : "studio-primary"}
              title={settingsDirty ? "Save or cancel the scene settings before generating."
                : resumable ? "Retrieve the saved provider job without submitting a new render."
                : videoBlockedReason || (hasVideo ? "Generate another video variant; existing versions stay in history." : "Generate using this scene’s saved video settings.")}
            >
              {scene.status === "generating_video" ? <Loader2 className="h-3 w-3 animate-spin" /> : <Video className="h-3 w-3" />}
              {resumable ? "Resume video" : scene.video_timing_stale || scene.status === "done" ? "Regenerate video" : videoAssets.length > 0 ? "New video" : "Generate video"}
            </button>
          }
        />
      </div>

      {pickerIntent && project && models && <VisualInputPicker scene={scene} project={project} models={models}
        defaultPurpose={pickerIntent.purpose} defaultUsage={pickerIntent.usage}
        onClose={() => setPickerIntent(null)} onSaved={referenceSaved} />}
      {active && showPreview && hasVideo && (
        <ScenePreview scene={scene} scenes={allScenes} song={song} onClose={() => setShowPreview(false)} />
      )}
      {showImage && (() => {
        // Open whichever image is currently shown in the slot. For chained
        // scenes that's the prev-scene's extracted last frame; otherwise
        // this scene's own reference still.
        const displayed = chainActive
          ? prevScene?.extracted_last_frame_url
          : scene.reference_image_url;
        if (!displayed) return null;
        const caption = chainActive
          ? `Scene #${scene.order} first frame — chained from scene #${prevScene?.order ?? scene.order - 1}'s extracted last frame`
          : `Scene #${scene.order} reference still — ${scene.description?.slice(0, 80) || ""}`;
        return (
          <Lightbox
            src={displayed}
            caption={caption}
            onClose={() => setShowImage(false)}
          />
        );
      })()}
    </div>
  );
}
