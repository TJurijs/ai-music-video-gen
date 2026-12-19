"use client";

import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, X, Loader2, SlidersHorizontal } from "lucide-react";
import ModelsButton from "./ModelsButton";
import { describeRoute, lengthLabel } from "@/lib/modelComparison";
import { api } from "@/lib/api";
import type { Project, Scene } from "@/lib/types";
import { isSceneBusy } from "@/lib/generationView";
import { videoCapabilities, videoProviderLabel, videoRate, videoResolutions } from "@/lib/videoModels";

const field = "mt-1.5 w-full rounded-lg border border-white/10 bg-surface px-3 py-2.5 text-sm text-zinc-100 focus:border-accent focus:outline-none disabled:opacity-50";

/** Project defaults can be saved or applied across existing scenes. */
export default function ProjectDefaults({ project, scenes, onDirtyChange, preventApply }: { project: Project; scenes: Scene[]; onDirtyChange?: (dirty: boolean) => void; preventApply?: boolean }) {
  const qc = useQueryClient();
  const { data: models } = useQuery({ queryKey: ["models"], queryFn: api.models.list });
  const [open, setOpen] = useState(false);
  const saved = {
    default_image_model: project.default_image_model || "gemini-3.1-flash-image",
    default_video_model: project.default_video_model || "wan-3.0",
    default_video_resolution: project.default_video_resolution || "720p",
  };
  const [draft, setDraft] = useState(saved);
  const [notice, setNotice] = useState("");
  const [skipped, setSkipped] = useState<{ order: number; reason: string }[]>([]);
  useEffect(() => { setDraft(saved); }, [project.id, saved.default_image_model, saved.default_video_model, saved.default_video_resolution]); // eslint-disable-line react-hooks/exhaustive-deps
  const dirty = Object.entries(saved).some(([key, value]) => draft[key as keyof typeof draft] !== value);
  const busy = scenes.some(isSceneBusy);
  const model = models?.video[draft.default_video_model];
  const caps = model ? videoCapabilities(model) : undefined;
  const image = models?.image[draft.default_image_model];
  const dialog = useRef<HTMLDialogElement>(null);
  const [confirmAll, setConfirmAll] = useState(false);
  useEffect(() => { onDirtyChange?.(dirty); }, [dirty, onDirtyChange]);
  useEffect(() => {
    if (!open || !dialog.current) return;
    const element = dialog.current;
    element.showModal();
    const previous = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => { element.close(); document.body.style.overflow = previous; };
  }, [open]);
  const chooseVideo = (key: string, resolution?: string) => {
    const next = models?.video[key];
    if (!next) return;
    const resolutions = videoResolutions(next);
    setDraft({ ...draft, default_video_model: key, default_video_resolution: resolution || (resolutions.includes(draft.default_video_resolution) ? draft.default_video_resolution : resolutions[0]) });
    setNotice("");
  };
  const qualities = model ? videoResolutions(model) : [draft.default_video_resolution];
  const rate = model && caps ? videoRate(model, draft.default_video_resolution, caps.audioReference) : undefined;
  const followsVideo = scenes.filter(scene => scene.video_model_override === false).length;
  const followsImage = scenes.filter(scene => !scene.image_model_override).length;
  const save = useMutation({
    mutationFn: async (applyAll: boolean) => {
      if (applyAll) return (await api.projects.applyGenerationDefaults(project.id, draft)).defaults_application;
      await api.projects.update(project.id, Object.fromEntries(Object.entries(draft).filter(([key, value]) => value !== saved[key as keyof typeof saved])));
      return null;
    },
    onSuccess: async (result) => {
      await qc.invalidateQueries({ queryKey: ["project", project.id] });
      setConfirmAll(false);
      setSkipped(result?.skipped_video || []);
      setNotice(result
        ? `Applied image defaults to ${result.image_scenes} scenes and video defaults to ${result.video_scenes} scenes.`
        : "Defaults saved. Each scene shows whether it follows defaults or uses an override.");
    },
  });
  const locked = busy || save.isPending || !!project.scene_plan_claim || !models;
  const unusable = !model || model.available === false || !image || image.available === false || !qualities.includes(draft.default_video_resolution) || !caps?.aspects.includes(project.aspect_ratio);
  const activeScenes = scenes.filter(scene => !caps?.durations.includes(Math.round(scene.audio_end - scene.audio_start)));
  return <>
    <button type="button" className="studio-button" onClick={()=>{setOpen(true);setConfirmAll(false);}} aria-haspopup="dialog" title="Generation defaults">
      <SlidersHorizontal className="h-3.5 w-3.5" />Defaults{dirty && <span aria-label="Unsaved" className="h-1.5 w-1.5 rounded-full bg-accent" />}
    </button>
    {open && <dialog ref={dialog} onCancel={event=>{event.preventDefault(); if(!save.isPending)setOpen(false);}}
      className="m-auto max-h-[92dvh] w-[calc(100%_-_1.5rem)] max-w-3xl overflow-auto rounded-2xl border border-white/15 bg-surface-1 p-0 text-zinc-100 shadow-2xl backdrop:bg-black/70" aria-label="Project generation defaults">
      <div className="flex items-start justify-between gap-3 border-b border-white/10 p-5">
        <div><h2 className="text-lg font-semibold">Generation defaults</h2>
          <p className="mt-1 text-[13px] text-zinc-400">For this plan version. Changes affect future renders. Saved media stays in history.</p></div>
        <button type="button" className="studio-button !px-2" aria-label="Close defaults" disabled={save.isPending} onClick={()=>setOpen(false)}><X className="h-4 w-4"/></button>
      </div>
      <div className="space-y-5 p-5" onChange={()=>setConfirmAll(false)}>
      <div className="grid gap-5 md:grid-cols-[minmax(0,1fr)_9rem]">
        <div className="min-w-0 md:col-span-2">
          <div className="flex items-center justify-between"><span className="text-[13px] font-medium">Images · portraits and stills</span>
            <ModelsButton compact disabled={locked} modelsKind="image" onPickImage={key=>{setDraft({...draft,default_image_model:key});setNotice("");setConfirmAll(false);}} /></div>
          <select aria-label="Default image model" className={field} value={draft.default_image_model} disabled={locked} onChange={e => { setDraft({ ...draft, default_image_model: e.target.value }); setNotice(""); }}>
            {!models?.image[draft.default_image_model] && <option value={draft.default_image_model}>{draft.default_image_model}</option>}
            {Object.entries(models?.image || {}).map(([key, value]) => <option key={key} value={key} disabled={value.available === false}>{value.name}{value.available === false ? " · unavailable" : ""}</option>)}
          </select>
          <p className="mt-2 text-xs text-zinc-400">OpenRouter · {followsImage} scenes follow this default{image?.max_reference_images ? " · up to " + image.max_reference_images + " references" : ""}{image ? " · ~$" + image.price_per_image + " / image" : ""}{image?.price_per_reference ? " + $" + image.price_per_reference + " / guide" : ""}{image?.billing === "tokens" && " · token estimate"}</p>
          {image?.role && <p className="mt-1 text-xs text-zinc-400">{image.role}</p>}
        </div>
        <div className="min-w-0">
          <div className="flex items-center justify-between"><span className="text-[13px] font-medium">Video · animation</span>
            <ModelsButton project={project} compact defaultModeOnly disabled={locked} onPickVideo={(key,route,res)=>{chooseVideo(key,res);setConfirmAll(false);}} /></div>
          <select aria-label="Default video model" className={field} value={draft.default_video_model} disabled={locked} onChange={e=>chooseVideo(e.target.value)}>
            {!models?.video[draft.default_video_model] && <option value={draft.default_video_model}>{draft.default_video_model} · saved selection</option>}
            {Object.entries(models?.video || {}).map(([key, value]) => <option key={key} value={key} disabled={value.available === false}>{value.name}{value.name.toLowerCase().includes("fal") ? "" : ` · ${videoProviderLabel(videoCapabilities(value).provider)}`}</option>)}
          </select><span className="mt-2 block text-xs font-normal text-zinc-500">{followsVideo} existing scenes follow this default.</span>
        </div>
        <label className="text-[13px] font-medium">Quality
          <select aria-label="Default video quality" className={field} value={draft.default_video_resolution} disabled={locked || !model} onChange={e => { setDraft({ ...draft, default_video_resolution: e.target.value }); setNotice(""); }}>
            {qualities.map(value => <option key={value} value={value}>{value}</option>)}
          </select>
          {rate != null && <span className="mt-2 block text-xs font-normal text-emerald-300">~${(60 * rate).toFixed(2)} / minute</span>}
        </label>
      </div>
      {caps && <div className="rounded-lg border border-white/10 bg-surface p-3 text-xs leading-relaxed text-zinc-300">
        <p><b className="text-zinc-100">{videoProviderLabel(caps.provider)} · {lengthLabel(caps.durations)}</b> · {describeRoute(caps)}</p>
        {model?.accepts_video_prompt === false && <p className="text-amber-200">{model.audio_note}</p>}
        {caps.minimumBillableSeconds && <p className="text-amber-200">Each generation is billed for at least {caps.minimumBillableSeconds} seconds.</p>}
        <p className="text-zinc-400">{caps.audioReference ? "The song is required." : model?.supports_audio_input ? "Song input is optional. Enable it per scene." : "The song is added at export."} Choose input mode, frame sources and duration in each scene.</p>
        {!!activeScenes.length && <p className="mt-1 text-amber-300">{activeScenes.length} scene lengths fall outside this mode. Applying to all skips incompatible video settings.</p>}
      </div>}
      {models && unusable && <p role="alert" className="text-xs text-amber-300">Choose available models and a resolution compatible with {project.aspect_ratio}.</p>}
      {preventApply && <p className="text-xs text-amber-300">Save or discard your scene or planning edits before changing project defaults.</p>}
      {busy && <p className="text-xs text-amber-300">Wait for running scenes to finish before changing defaults.</p>}
      {save.error && <p role="alert" className="text-sm text-red-300">{save.error instanceof Error ? save.error.message : "Could not save defaults."}</p>}
      {notice && !dirty && <p role="status" className="flex items-center gap-2 text-xs text-emerald-300"><Check className="h-3.5 w-3.5" />{notice}</p>}
      {notice && !dirty && !!skipped.length && <details className="rounded-lg border border-amber-400/20 px-3 py-2 text-xs text-amber-200">
        <summary className="cursor-pointer">{skipped.length} scenes kept their video settings</summary>
        <ul className="mt-2 space-y-1">
          {skipped.map(scene => <li key={scene.order}>Scene {scene.order} · {scene.reason}</li>)}
        </ul>
      </details>}
      <div className="border-t border-white/10 pt-4">
        {confirmAll && <p className="mb-3 text-[13px] text-amber-200">Replace all image overrides and all compatible video overrides in {scenes.length} scenes? Lengths stay the same. Incompatible video settings are listed after applying.</p>}
        <div className="flex flex-wrap justify-end gap-2">
          {confirmAll ? <button className="studio-button" onClick={()=>setConfirmAll(false)} disabled={save.isPending}>Cancel</button> : dirty && <button className="studio-button" onClick={()=>{setDraft(saved);save.reset();setNotice("");}} disabled={save.isPending}>Discard changes</button>}
          {!!scenes.length && <button type="button" disabled={locked || unusable || preventApply} onClick={()=>confirmAll ? save.mutate(true) : setConfirmAll(true)} className={confirmAll ? "studio-primary" : "studio-button"}>{save.isPending && save.variables && <Loader2 className="h-4 w-4 animate-spin"/>}{confirmAll ? "Replace compatible overrides" : "Apply to all scenes"}</button>}
          {!confirmAll && <button type="button" disabled={!dirty || locked || preventApply || unusable} onClick={()=>save.mutate(false)} className="studio-primary">{save.isPending && !save.variables && <Loader2 className="h-4 w-4 animate-spin" />}Save defaults</button>}
        </div>
        {!confirmAll && <p className="mt-3 text-right text-xs text-zinc-400">Save defaults keeps scene overrides. Apply to all replaces compatible overrides.</p>}
      </div>
    </div></dialog>}
  </>;
}
