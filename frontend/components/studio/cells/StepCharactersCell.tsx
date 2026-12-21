"use client";
import AssistantPicker, { useAssistant } from "@/components/studio/AssistantPicker";

import { useCallback, useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Check, History, Loader2, Pencil, Plus, Sparkles, Trash2, Upload, UserRound, Wand2, X, ZoomIn,
} from "lucide-react";
import { api } from "@/lib/api";
import { imagePriceLabel, imageGuideError, imageProvider } from "@/lib/imageModels";
import { useConfirm } from "@/components/ConfirmDialog";
import type { Character, ModelsConfig, Project, Scene, Song, ThemeAnalysis } from "@/lib/types";
import { textMentionsCharacter } from "./generate/shared";
import Lightbox from "../Lightbox";
import ModelsButton from "../ModelsButton";
import { ImageModelOptions } from "../ModelOptions";

const descriptionField = "studio-input block !h-auto min-h-24 resize-y py-2 leading-relaxed";
const quietButton = "inline-flex min-h-8 items-center gap-1.5 rounded-md text-xs text-zinc-400 hover:text-white disabled:opacity-50";
const deleteButton = "inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg text-zinc-400 hover:bg-rose-400/10 hover:text-rose-300 disabled:opacity-40";

function Alert({ message }: { message: string }) {
  return <p role="alert" className="break-words rounded-lg border border-rose-400/20 bg-rose-400/5 px-3 py-2 text-xs leading-relaxed text-rose-200">{message}</p>;
}

function suggestionStyle(project: Project, song?: Song) {
  if (project.style) return project.style;
  try {
    return (JSON.parse(song?.theme_analysis || "{}") as ThemeAnalysis).suggested_visual_style || "";
  } catch {
    return "";
  }
}

export default function StepCharactersCell({
  project, characters, song, archive, planBusy, planDrafts, onDirtyChange,
}: { project: Project; characters: Character[]; song?: Song; archive: string[]; planBusy: boolean; planDrafts: boolean; onDirtyChange: (dirty: boolean) => void }) {
  const qc = useQueryClient();
  const { modelId } = useAssistant(project.id);
  const { data: models, error: modelError, refetch } = useQuery({
    queryKey: ["models"], queryFn: api.models.list, enabled: characters.length > 0,
  });
  const anyGenerating = characters.some(c => c.portrait_status === "generating");
  useEffect(() => {
    if (!anyGenerating) return;
    const id = setInterval(() => {
      qc.invalidateQueries({ queryKey: ["project", project.id] });
    }, 2500);
    return () => clearInterval(id);
  }, [anyGenerating, project.id, qc]);
  const [panel, setPanel] = useState<"add" | "suggest" | null>(null);
  const [form, setForm] = useState({ name: "", description: "" });
  const [style, setStyle] = useState<string | null>(null);
  const [count, setCount] = useState(3);
  const sceneCount = project.scenes?.length ?? 0;
  const [preview, setPreview] = useState<{ src: string; caption: string } | null>(null);
  const refresh = () => qc.invalidateQueries({ queryKey: ["project", project.id] });
  const visualStyle = style ?? suggestionStyle(project, song);
  const [drafts, setDrafts] = useState<Set<number>>(() => new Set());
  const trackDraft = useCallback((id: number, dirty: boolean) => {
    setDrafts(previous => {
      if (previous.has(id) === dirty) return previous;
      const next = new Set(previous);
      if (dirty) next.add(id); else next.delete(id);
      return next;
    });
  }, []);
  const dirty = drafts.size > 0 || (panel === "add" && !!(form.name.trim() || form.description.trim()));
  useEffect(() => { onDirtyChange(dirty); }, [dirty, onDirtyChange]);
  useEffect(() => () => onDirtyChange(false), [onDirtyChange]);

  const add = useMutation({
    mutationFn: () => api.projects.addCharacter(project.id, {
      name: form.name.trim(), description: form.description.trim(), trigger_word: "",
    }),
    onSuccess: () => {
      setForm({ name: "", description: "" });
      setPanel(null);
      return refresh();
    },
  });
  const suggest = useMutation({
    mutationFn: () => api.projects.suggestCharacters(project.id, { count, visual_style: visualStyle, llm_model: modelId }),
    onSuccess: data => {
      if (data.characters.length) setPanel(null);
      return Promise.all([refresh(), qc.invalidateQueries({ queryKey: ["costs", project.id] })]);
    },
  });
  const ready = characters.filter(c => c.reference_image_url).length;

  return <div className="space-y-4 pt-4 sm:pt-5">
    <div className="flex flex-wrap items-center gap-3">
      <div className="min-w-0 flex-1 basis-80">
        <h3 className="text-sm font-semibold">
          {characters.length ? `${ready} of ${characters.length} portraits ready` : "Keep returning characters recognizable"}
        </h3>
        <p className="mt-1 max-w-3xl text-[13px] leading-relaxed text-zinc-400">
          Name a character in a scene to use their active portrait for its still. For video, choose a mode with character references or include them in the first frame.
        </p>
      </div>
      {!panel && <div className="flex flex-wrap gap-2">
        <button type="button" className="studio-button" onClick={() => { suggest.reset(); setPanel("suggest"); }}>
          <Wand2 className="h-4 w-4" /> {sceneCount ? "Suggest from scene plan" : "Suggest with AI"}
        </button>
        <button type="button" className="studio-primary" onClick={() => { add.reset(); setPanel("add"); }}>
          <Plus className="h-4 w-4" /> Add character
        </button>
      </div>}
    </div>

    <AssistantPicker projectId={project.id} label="Character writing" disabled={suggest.isPending} />
    {panel === "add" && <form className="space-y-3 rounded-xl border border-white/10 bg-surface-2 p-4"
      onSubmit={event => {
        event.preventDefault();
        if (form.name.trim() && form.description.trim() && !add.isPending) add.mutate();
      }}>
      <label className="block max-w-md">
        <span className="studio-label">Character name</span>
        <input required autoFocus className="studio-input" placeholder="e.g. Lena" value={form.name} disabled={add.isPending}
          onChange={event => setForm({ ...form, name: event.target.value })} />
      </label>
      <label className="block">
        <span className="studio-label">Description</span>
        <textarea required rows={3} className={descriptionField} placeholder="Describe their face, hair, clothing and distinguishing details."
          value={form.description} disabled={add.isPending} onChange={event => setForm({ ...form, description: event.target.value })} />
      </label>
      {add.error && <Alert message={add.error.message} />}
      <div className="flex flex-wrap items-center gap-2">
        <p className="mr-auto text-xs text-zinc-400">Upload or generate a portrait after saving.</p>
        <button type="button" className="studio-button" disabled={add.isPending} onClick={() => setPanel(null)}>Cancel</button>
        <button type="submit" className="studio-primary" disabled={add.isPending || !form.name.trim() || !form.description.trim()}>
          {add.isPending ? "Adding…" : "Save character"}
        </button>
      </div>
    </form>}

    {panel === "suggest" && <div className="space-y-3 rounded-xl border border-white/10 bg-surface-2 p-4">
      <p className="text-[13px] text-zinc-300">{sceneCount
        ? "AI looks for recurring characters in your saved scenes, keeps their names and skips characters already added."
        : "AI suggests characters from your brief, song and visual style."} You choose which portraits to generate.</p>
      <div className="grid gap-3 sm:grid-cols-[minmax(0,1fr)_10rem]">
        <label>
          <span className="studio-label">Visual style</span>
          <input autoFocus className="studio-input" placeholder="e.g. Documentary portraits in winter light" value={visualStyle}
            disabled={suggest.isPending} onChange={event => setStyle(event.target.value)} />
        </label>
        <label>
          <span className="studio-label">{sceneCount ? "Add up to" : "New characters"}</span>
          <select className="studio-input" value={count} disabled={suggest.isPending} onChange={event => setCount(Number(event.target.value))}>
            {[1, 2, 3, 4, 5, 6].map(n => <option key={n}>{n}</option>)}
          </select>
        </label>
      </div>
      {suggest.error && <Alert message={suggest.error.message} />}
      {suggest.isSuccess && !suggest.data.characters.length && <p role="status" className="text-xs text-amber-300">No new characters found. You can add a character manually or continue to Generate.</p>}
      <div className="flex flex-wrap items-center gap-2">
        <p className="mr-auto text-xs text-zinc-400">
          {planBusy ? "Waiting for scene planning to finish." : planDrafts ? "Only saved edits will be used. Save changes first to include them."
            : sceneCount ? `Uses ${sceneCount} saved scene${sceneCount === 1 ? "" : "s"} in this version. Prompts stay unchanged.`
            : "Create a scene plan first to get suggestions based on your shots."}
        </p>
        <button type="button" className="studio-button" disabled={suggest.isPending} onClick={() => setPanel(null)}>Cancel</button>
        <button type="button" className="studio-primary" onClick={() => suggest.mutate()} disabled={planBusy || suggest.isPending || !modelId}>
          {suggest.isPending ? <Loader2 className="h-4 w-4 animate-spin" /> : <Wand2 className="h-4 w-4" />}
          {suggest.isPending ? "Creating…" : sceneCount ? `Add up to ${count} with AI` : `Add ${count} with AI`}
        </button>
      </div>
    </div>}

    {modelError && !!characters.length && <div role="alert" className="flex flex-wrap items-center gap-2 text-xs text-amber-300">
      Couldn’t refresh image models. <button type="button" className="underline" onClick={() => refetch()}>Try again</button>
    </div>}
    {characters.map(character => <CharacterRow
      key={character.id} character={character} projectId={project.id} models={models} scenes={project.scenes}
      defaultImageModel={project.default_image_model} onRefresh={refresh} onDraft={trackDraft}
      onPreview={(src, description) => setPreview({
        src, caption: [character.name, description && (description.length > 130 ? description.slice(0, 130) + "…" : description)].filter(Boolean).join(" · "),
      })}
    />)}
    {!!archive.length && <details className="studio-panel p-4">
      <summary className="cursor-pointer text-sm font-medium">Earlier cast portraits · {archive.length}</summary>
      <p className="my-3 text-xs text-zinc-400">These images come from earlier drafts. Generations use the active portraits above.</p>
      <div className="grid grid-cols-3 gap-3 sm:grid-cols-4 lg:grid-cols-6">
        {archive.map((src, index) => {
          const caption = `Earlier cast portrait ${archive.length - index}`;
          return <button key={src} type="button" className="aspect-square cursor-zoom-in overflow-hidden rounded-lg bg-black/30"
            onClick={() => setPreview({ src, caption })}>
            <img src={src} loading="lazy" alt={caption} className="h-full w-full object-contain" />
          </button>;
        })}
      </div>
    </details>}
    {preview && <Lightbox src={preview.src} caption={preview.caption} onClose={() => setPreview(null)} />}
  </div>;
}

function CharacterRow({
  character, projectId, defaultImageModel, models, scenes, onRefresh, onPreview, onDraft,
}: {
  character: Character;
  projectId: number;
  defaultImageModel?: string;
  models?: ModelsConfig;
  scenes?: Scene[];
  onRefresh: () => Promise<void>;
  onDraft: (id: number, dirty: boolean) => void;
  onPreview: (src: string, description?: string | null) => void;
}) {
  const confirm = useConfirm();
  const fileRef = useRef<HTMLInputElement>(null);
  const [modelChoice, setModelChoice] = useState("default");
  const [edit, setEdit] = useState<{ name: string; description: string } | null>(null);
  const [expanded, setExpanded] = useState(false);
  const [showPortraits, setShowPortraits] = useState(false);
  const [variantEdit, setVariantEdit] = useState<{ id: number; description: string } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const portraits = character.portraits || [];
  const dirty = !!edit && (edit.name !== character.name || edit.description !== (character.description ?? ""))
    || !!variantEdit && variantEdit.description !== (portraits.find(p => p.id === variantEdit.id)?.description ?? "");
  useEffect(() => {
    if (!dirty) return;
    onDraft(character.id, true);
    return () => onDraft(character.id, false);
  }, [character.id, dirty, onDraft]);
  const active = portraits.find(p => p.is_active);
  const modelKey = modelChoice === "default" ? defaultImageModel || "" : modelChoice;
  const model = models?.image[modelKey];
  const modelProblem = models && imageGuideError(model, 0);
  const price = model && !modelProblem ? imagePriceLabel(model) : null;
  const modelName = (key?: string | null) => key === "uploaded" ? "Uploaded" : key ? models?.image[key]?.name || key : "Saved portrait";
  const portrait = character.reference_image_url;
  const mentions = scenes?.filter(s => textMentionsCharacter(
    [s.description, s.image_prompt, s.video_prompt].join(" "), character.name,
  )).map(s => s.order).sort((a, b) => a - b) ?? [];

  const handlers = {
    onMutate: () => setError(null),
    onError: (reason: Error) => setError(reason.message),
    onSuccess: onRefresh,
  };
  const upload = useMutation({
    ...handlers, mutationFn: (file: File) => api.projects.uploadCharacterImage(projectId, character.id, file),
  });
  const generate = useMutation({
    ...handlers, mutationFn: () => api.projects.generateCharacterPortrait(projectId, character.id, modelKey),
  });
  const remove = useMutation({
    ...handlers, mutationFn: () => api.projects.deleteCharacter(projectId, character.id),
  });
  const save = useMutation({
    ...handlers,
    mutationFn: (draft: { name: string; description: string }) => api.projects.updateCharacter(projectId, character.id, {
      name: draft.name.trim(), description: draft.description.trim(),
    }),
    onSuccess: async () => { await onRefresh(); setEdit(null); },
  });
  const { modelId } = useAssistant(projectId);
  const expand = useMutation({
    ...handlers, mutationFn: () => api.projects.expandCharacter(projectId, character.id, modelId),
  });
  const rewrite = useMutation({
    ...handlers, mutationFn: () => api.projects.regenerateCharacter(projectId, character.id, modelId),
  });
  const activate = useMutation({
    ...handlers, mutationFn: (assetId: number) => api.projects.activatePortrait(projectId, character.id, assetId),
  });
  const deletePortrait = useMutation({
    ...handlers, mutationFn: (assetId: number) => api.projects.deletePortrait(projectId, character.id, assetId),
  });
  const saveVariant = useMutation({
    ...handlers, mutationFn: (draft: { id: number; description: string }) =>
      api.projects.updatePortraitDescription(projectId, character.id, draft.id, draft.description.trim()),
    onSuccess: async () => { await onRefresh(); setVariantEdit(null); },
  });
  const generating = character.portrait_status === "generating" || generate.isPending;
  const busy = generating || upload.isPending || remove.isPending || save.isPending || expand.isPending || rewrite.isPending
    || activate.isPending || deletePortrait.isPending || saveVariant.isPending;
  const locked = busy || !!edit || !!variantEdit;
  const galleryId = `portrait-versions-${character.id}`;

  return <article aria-label={character.name} className="min-w-0 space-y-3 rounded-xl border border-white/10 bg-surface-2 p-3 sm:p-4"
    onKeyDown={event => {
      if (event.key === "Escape" && showPortraits && !variantEdit && !(event.target as HTMLElement).closest("dialog")) setShowPortraits(false);
    }}>
    <div className="grid grid-cols-[5.5rem_minmax(0,1fr)] items-start gap-3 sm:grid-cols-[8rem_minmax(0,1fr)] sm:gap-4 lg:grid-cols-[9rem_minmax(0,1fr)_minmax(19rem,24rem)]">
      <button type="button" disabled={!portrait && locked} className={`group relative aspect-square w-full overflow-hidden rounded-xl border border-white/10 bg-surface transition-colors hover:border-accent/70 ${portrait ? "cursor-zoom-in" : ""}`}
        aria-label={portrait ? `Preview ${character.name}’s portrait` : `Upload a portrait for ${character.name}`}
        onClick={() => portrait ? onPreview(portrait, character.description) : fileRef.current?.click()}>
        {portrait ? <>
          <img src={portrait} className="h-full w-full object-cover" alt={character.name} />
          <span className="absolute inset-0 grid place-items-center bg-black/35 opacity-0 transition-opacity group-hover:opacity-100 group-focus-visible:opacity-100">
            <ZoomIn className="h-6 w-6 text-white" />
          </span>
        </> : <span className="flex h-full flex-col items-center justify-center gap-2 text-xs text-zinc-400">
          <UserRound className="h-7 w-7" /> Upload
        </span>}
        {(generating || upload.isPending) && <span className="absolute inset-0 grid place-items-center bg-black/60">
          <Loader2 className="h-6 w-6 animate-spin text-accent" />
        </span>}
      </button>

      {edit ? <div className="col-span-full min-w-0 space-y-2 sm:col-span-1">
        <label className="block">
          <span className="studio-label">Character name</span>
          <input autoFocus className="studio-input" value={edit.name} disabled={busy}
            onChange={event => setEdit({ ...edit, name: event.target.value })} />
        </label>
        <label className="block">
          <span className="studio-label">Description</span>
          <textarea rows={4} className={descriptionField} value={edit.description} disabled={busy}
            onChange={event => setEdit({ ...edit, description: event.target.value })} />
        </label>
        <div className="flex flex-wrap items-center gap-2">
          <button type="button" className="studio-primary" disabled={busy || !edit.name.trim() || !edit.description.trim()} onClick={() => save.mutate(edit)}>
            {save.isPending ? "Saving…" : "Save changes"}
          </button>
          <button type="button" className="studio-button" disabled={busy} onClick={() => setEdit(null)}>Cancel</button>
          <span className="text-xs text-zinc-400">Saving keeps the current portrait.</span>
        </div>
      </div> : <div className="min-w-0 space-y-1">
        <div className="flex min-w-0 flex-wrap items-center gap-x-3">
          <h3 className="min-w-0 break-words text-base font-semibold">{character.name}</h3>
          {!!scenes?.length && <span className={mentions.length ? "text-xs text-zinc-400" : "text-xs text-amber-300"}
            title={mentions.length ? "Scenes " + mentions.join(", ") : "Use this name in a saved scene description or prompt to match the portrait."}>
            {mentions.length ? `Named in ${mentions.length} scene${mentions.length === 1 ? "" : "s"}` : "Name missing from plan"}
          </span>}
          <button type="button" className={deleteButton + " ml-auto"} title="Delete character" aria-label={`Delete ${character.name}`}
            disabled={locked} onClick={async () => {
              if (await confirm({
                title: `Delete ${character.name}?`, destructive: true, confirmLabel: "Delete character",
                message: "This permanently removes the character and their saved portraits from this project.",
              })) remove.mutate();
            }}><Trash2 className="h-4 w-4" /></button>
        </div>
        <p className={`break-words text-xs ${portrait ? "text-emerald-300" : "text-zinc-400"}`}>
          {portrait ? `Active · ${modelName(active?.model_used)}` : "No portrait yet"}
        </p>
        <p className={`break-words text-[13px] leading-relaxed text-zinc-300 ${expanded ? "whitespace-pre-wrap" : "line-clamp-3"}`}>{character.description}</p>
        <div className="flex flex-wrap items-center gap-x-4">
          <button type="button" disabled={locked} className={quietButton} onClick={() => setEdit({ name: character.name, description: character.description })}>
            <Pencil className="h-3.5 w-3.5" /> Edit
          </button>
          {character.description && <button type="button" disabled={locked || !modelId} className={quietButton} onClick={async () => {
            if (await confirm({
              title: "Expand this description?",
              message: "Add detail using the saved scenes that mention this character, the project style and the song theme. Existing portraits stay saved.",
              confirmLabel: "Expand with AI",
            })) expand.mutate();
          }}><Wand2 className="h-3.5 w-3.5" />{expand.isPending ? "Expanding…" : "Expand with AI"}</button>}
          <button type="button" disabled={locked || !modelId} className={quietButton} onClick={async () => {
            if (await confirm({
              title: `Rewrite ${character.name}’s description?`,
              message: "AI will replace the description using the name, matching scenes, project style and song theme. Your portraits stay saved.",
              confirmLabel: "Rewrite with AI",
            })) rewrite.mutate();
          }}>
            {rewrite.isPending ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Wand2 className="h-3.5 w-3.5" />}
            {rewrite.isPending ? "Rewriting…" : "Rewrite with AI"}
          </button>
          {character.description && <button type="button" className={quietButton} aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>
            {expanded ? "Show less" : "Full description"}
          </button>}
          {!!portraits.length && <button type="button" className={quietButton + " !text-accent"} aria-expanded={showPortraits}
            aria-controls={galleryId} disabled={!!variantEdit} onClick={() => setShowPortraits(!showPortraits)}>
            <History className="h-3.5 w-3.5" /> Versions ({portraits.length})
          </button>}
        </div>
      </div>}

      <div className="col-span-full min-w-0 space-y-2 border-t border-white/10 pt-3 lg:col-span-1 lg:border-l lg:border-t-0 lg:pl-5 lg:pt-0">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <label className="text-xs font-medium text-zinc-300" htmlFor={`portrait-model-${character.id}`}>Next portrait · {imageProvider(model)}</label>
          <ModelsButton modelsKind="image" compact disabled={locked} onPickImage={setModelChoice} />
        </div>
        <select id={`portrait-model-${character.id}`} aria-label={`Portrait model for ${character.name}`}
          className="studio-input" value={modelChoice} disabled={locked || !models} onChange={event => setModelChoice(event.target.value)}>
          <ImageModelOptions models={models} selected={modelChoice} defaultKey={defaultImageModel ?? ""} price />
        </select>
        {modelProblem ? <p role="alert" className="text-xs text-amber-300">{modelProblem}</p> :
          model?.role && <p className="text-xs text-zinc-400">{model.role}{model.billing === "tokens" && " · Token pricing"}</p>}
        <input ref={fileRef} type="file" accept="image/jpeg,image/png,image/webp" className="hidden" disabled={locked}
          onChange={event => { const file = event.target.files?.[0]; if (file) upload.mutate(file); event.target.value = ""; }} />
        <div className="flex flex-wrap gap-2">
          <button type="button" className="studio-primary flex-auto" disabled={locked || !price} onClick={() => generate.mutate()}
            title={portrait ? "Create a new active portrait and keep older versions" : "Create the first portrait"}>
            {generating ? <Loader2 className="h-4 w-4 animate-spin" /> : <Sparkles className="h-4 w-4" />}
            {generating ? "Generating…" : portrait ? "New version" : "Generate portrait"}
            {!generating && price && <span className="whitespace-nowrap font-mono text-xs">{price}</span>}
          </button>
          <button type="button" className="studio-button" disabled={locked} onClick={() => fileRef.current?.click()}
            aria-label={`Upload portrait for ${character.name}`} title="Upload JPG, PNG or WebP">
            <Upload className="h-4 w-4" /> {upload.isPending ? "Uploading…" : "Upload"}
          </button>
        </div>
        {generating && <p className="text-xs text-accent" role="status">Creating a portrait with {modelName(character.portrait_model || modelKey)}…</p>}
        {(edit || variantEdit) && <p className="text-xs text-zinc-400">Save or cancel your edits before creating a portrait.</p>}
      </div>
    </div>

    {error && <Alert message={error} />}
    {!generating && character.portrait_status === "error" && <Alert message={`The last portrait generation failed. ${character.portrait_error || "Check the prompt and model."}`} />}

    {showPortraits && !!portraits.length && <section id={galleryId} className="space-y-3 border-t border-white/10 pt-3">
      <div className="flex items-start gap-2">
        <div className="min-w-0 flex-1">
          <h4 className="text-sm font-semibold">Portrait versions</h4>
          <p className="mt-1 text-xs leading-relaxed text-zinc-400">Preview any image at full size. Using a version also restores its saved description, if present.</p>
        </div>
        <button type="button" className="studio-button" disabled={!!variantEdit} onClick={() => setShowPortraits(false)}>
          <X className="h-4 w-4" /> Close
        </button>
      </div>
      <div className="grid gap-3 [grid-template-columns:repeat(auto-fill,minmax(min(100%,13rem),1fr))]">
        {portraits.map((p, index) => {
          const label = `Version ${portraits.length - index}`;
          return <div key={p.id} className={`min-w-0 overflow-hidden rounded-xl border bg-surface-1 ${p.is_active ? "border-accent" : "border-white/10"}`}>
            <button type="button" className="group relative block aspect-square w-full cursor-zoom-in bg-black/30 focus-visible:outline-offset-[-3px]"
              aria-label={`Preview ${character.name} · ${label}`} onClick={() => onPreview(p.url, p.description)}>
              <img src={p.url} className="h-full w-full object-contain" loading="lazy" alt={`${character.name} · ${label}`} />
              <span className="absolute left-2 top-2 rounded-md bg-black/70 px-2 py-1 text-xs text-zinc-100">{label}</span>
              <ZoomIn className="absolute bottom-2 right-2 h-7 w-7 rounded-lg bg-black/60 p-1.5 text-white opacity-0 group-hover:opacity-100" />
            </button>
            <div className="space-y-2.5 p-3">
              <div className="flex items-center justify-between gap-2">
                {p.is_active ? <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-accent">
                  <Check className="h-4 w-4" /> Active portrait
                </span> : <button type="button" disabled={locked} onClick={() => activate.mutate(p.id)} className="studio-button">
                  {activate.isPending && activate.variables === p.id ? "Applying…" : "Use portrait"}
                </button>}
                <button type="button" className={deleteButton} aria-label={`Delete ${character.name} · ${label}`} disabled={locked}
                  onClick={async () => {
                    if (await confirm({
                      title: `Delete ${label}?`, destructive: true, confirmLabel: "Delete version",
                      message: `This permanently removes the portrait and its saved description.${p.is_active ? portraits.length > 1 ? " A different portrait will become active." : " This character will have no portrait." : ""}`,
                    })) deletePortrait.mutate(p.id);
                  }}><Trash2 className="h-4 w-4" /></button>
              </div>
              <div className="break-words text-xs leading-relaxed text-zinc-400" title={new Date(p.created_at).toLocaleString()}>
                {modelName(p.model_used)}{p.cost_usd > 0 && ` · $${Number(p.cost_usd.toFixed(4))}`}
              </div>
              {variantEdit?.id === p.id ? <div className="space-y-2">
                <label className="block">
                  <span className="studio-label">{p.is_active ? "Active character description" : "Saved description"}</span>
                  <textarea rows={5} autoFocus disabled={busy} className={descriptionField} value={variantEdit.description}
                    onChange={event => setVariantEdit({ ...variantEdit, description: event.target.value })} />
                </label>
                <div className="flex flex-wrap gap-2">
                  <button type="button" className="studio-button" disabled={busy} onClick={() => setVariantEdit(null)}>Cancel</button>
                  <button type="button" className="studio-primary" disabled={busy || (p.is_active && !variantEdit.description.trim())}
                    onClick={() => saveVariant.mutate(variantEdit)}>{saveVariant.isPending ? "Saving…" : "Save"}</button>
                </div>
              </div> : <div>
                <p className="line-clamp-4 break-words text-xs leading-relaxed text-zinc-300" title={p.description || undefined}>
                  {p.description || "No saved description"}
                </p>
                <button type="button" className={quietButton} disabled={locked}
                  onClick={() => setVariantEdit({ id: p.id, description: p.description || "" })}>
                  <Pencil className="h-3.5 w-3.5" /> Edit description
                </button>
              </div>}
            </div>
          </div>;
        })}
      </div>
    </section>}
  </article>;
}
