"use client";

import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, ChevronDown, Loader2, SlidersHorizontal } from "lucide-react";
import { api } from "@/lib/api";
import type { Project, Scene } from "@/lib/types";
import { isSceneBusy } from "@/lib/generationView";
import { videoCapabilities, videoProviderLabel, videoResolutions } from "@/lib/videoModels";

const field = "mt-1.5 w-full rounded-lg border border-white/10 bg-surface px-3 py-2.5 text-sm text-zinc-100 focus:border-accent focus:outline-none disabled:opacity-50";

/** Project defaults are inherited explicitly; existing overrides remain per scene. */
export default function ProjectDefaults({ project, scenes }: { project: Project; scenes: Scene[] }) {
  const qc = useQueryClient();
  const { data: models } = useQuery({ queryKey: ["models"], queryFn: api.models.list });
  const [open, setOpen] = useState(false);
  const saved = {
    default_image_model: project.default_image_model || "gemini-3.1-flash-image",
    default_video_model: project.default_video_model || "kling-v3.0-pro",
    default_video_resolution: project.default_video_resolution || "720p",
  };
  const [draft, setDraft] = useState(saved);
  const [notice, setNotice] = useState("");
  useEffect(() => { setDraft(saved); }, [project.id, saved.default_image_model, saved.default_video_model, saved.default_video_resolution]); // eslint-disable-line react-hooks/exhaustive-deps
  const dirty = Object.entries(saved).some(([key, value]) => draft[key as keyof typeof draft] !== value);
  const busy = scenes.some(isSceneBusy);
  const model = models?.video[draft.default_video_model];
  const caps = model ? videoCapabilities(model) : undefined;
  const savedVideo = models?.video[saved.default_video_model];
  const qualities = model ? videoResolutions(model) : [draft.default_video_resolution];
  const followsVideo = scenes.filter(scene => scene.video_model_override === false).length;
  const followsImage = scenes.filter(scene => !scene.image_model_override).length;
  const save = useMutation({
    mutationFn: () => api.projects.update(project.id, Object.fromEntries(Object.entries(draft).filter(([key, value]) => value !== saved[key as keyof typeof saved]))),
    onSuccess: async () => {
      await qc.invalidateQueries({ queryKey: ["project", project.id] });
      setNotice("Defaults saved. Each scene shows whether it follows defaults or uses an override.");
    },
  });
  return <section className="rounded-xl border border-white/10 bg-surface-2/60" aria-label="Project generation defaults">
    <button type="button" onClick={() => setOpen(!open)} aria-expanded={open} aria-controls="project-default-controls" className="flex w-full items-center gap-3 px-4 py-3.5 text-left">
      <SlidersHorizontal className="h-4 w-4 shrink-0 text-violet-300" />
      <div className="min-w-0 flex-1"><h2 className="text-sm font-medium">Generation defaults</h2><p className="mt-0.5 truncate text-xs text-zinc-400">{models?.image[saved.default_image_model]?.name || "Image model"}<span className="mx-2 text-zinc-600">/</span>{savedVideo?.name || "Video model"} · {saved.default_video_resolution}<span className="ml-2 hidden sm:inline">· Override in any scene</span></p></div>
      {dirty && <span className="text-xs text-amber-300">Unsaved</span>}<ChevronDown className={`h-4 w-4 text-zinc-400 transition-transform ${open ? "rotate-180" : ""}`} />
    </button>
    {open && <div id="project-default-controls" className="space-y-4 border-t border-white/10 p-4 sm:p-5">
      <p className="max-w-3xl text-sm leading-relaxed text-zinc-400">Set a starting point for new scenes. Scenes following defaults update their next generation settings; scene overrides and existing renders are kept.</p>
      <div className="grid gap-4 md:grid-cols-3">
        <label className="text-xs font-medium text-zinc-300">Default image model
          <select aria-label="Default image model" className={field} value={draft.default_image_model} disabled={!models || busy || save.isPending} onChange={e => { setDraft({ ...draft, default_image_model: e.target.value }); setNotice(""); }}>
            {!models?.image[draft.default_image_model] && <option value={draft.default_image_model}>{draft.default_image_model}</option>}
            {Object.entries(models?.image || {}).map(([key, value]) => <option key={key} value={key} disabled={value.available === false}>{value.name}{value.available === false ? " · unavailable" : ""}</option>)}
          </select><span className="mt-2 block text-xs font-normal text-zinc-500">OpenRouter · {followsImage} existing scenes follow this default.</span>
        </label>
        <label className="text-xs font-medium text-zinc-300">Default video model
          <select aria-label="Default video model" className={field} value={draft.default_video_model} disabled={!models || busy || save.isPending} onChange={e => {
            const next = models?.video[e.target.value];
            const resolutions = next ? videoResolutions(next) : [];
            setDraft({ ...draft, default_video_model: e.target.value, default_video_resolution: resolutions.includes(draft.default_video_resolution) ? draft.default_video_resolution : resolutions[0] || "720p" }); setNotice("");
          }}>
            {!models?.video[draft.default_video_model] && <option value={draft.default_video_model}>{draft.default_video_model} · saved selection</option>}
            {Object.entries(models?.video || {}).map(([key, value]) => <option key={key} value={key}>{value.name}{value.name.includes("· fal") ? "" : ` · ${videoProviderLabel(videoCapabilities(value).provider)}`}</option>)}
          </select><span className="mt-2 block text-xs font-normal text-zinc-500">{followsVideo} existing scenes follow this default.</span>
        </label>
        <label className="text-xs font-medium text-zinc-300">Default video quality
          <select aria-label="Default video quality" className={field} value={draft.default_video_resolution} disabled={!model || busy || save.isPending} onChange={e => { setDraft({ ...draft, default_video_resolution: e.target.value }); setNotice(""); }}>
            {qualities.map(value => <option key={value} value={value}>{value}</option>)}
          </select><span className="mt-2 block text-xs font-normal text-zinc-500">Available qualities follow the model and provider.</span>
        </label>
      </div>
      {caps && <p className="rounded-lg bg-black/15 px-3 py-2.5 text-xs leading-relaxed text-zinc-400"><span className="text-zinc-200">{videoProviderLabel(caps.provider)}</span> · {caps.audioReference ? "This model requires the scene’s song segment." : "Audio reference starts off; enable it per scene when supported."} Frame sources, reference portraits and scene length are set in the scene editor.</p>}
      {busy && <p className="text-xs text-amber-300">Wait for running scenes to finish before changing defaults.</p>}
      {save.error && <p role="alert" className="text-sm text-red-300">{save.error instanceof Error ? save.error.message : "Could not save defaults."}</p>}
      {notice && !dirty && <p role="status" className="flex items-center gap-2 text-xs text-emerald-300"><Check className="h-3.5 w-3.5" />{notice}</p>}
      <div className="flex justify-end gap-2">
        {dirty && <button type="button" onClick={() => { setDraft(saved); save.reset(); }} disabled={save.isPending} className="rounded-lg border border-white/10 px-3 py-2 text-xs text-zinc-300">Discard changes</button>}
        <button type="button" disabled={!dirty || busy || save.isPending || !models} onClick={() => save.mutate()} className="flex items-center gap-2 rounded-lg bg-accent px-4 py-2 text-xs font-medium text-white hover:bg-accent-hover disabled:opacity-40">{save.isPending && <Loader2 className="h-3.5 w-3.5 animate-spin" />}Save defaults</button>
      </div>
    </div>}
  </section>;
}
