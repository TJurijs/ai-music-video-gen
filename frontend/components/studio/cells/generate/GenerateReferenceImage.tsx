"use client";

import { useEffect, useRef, useState } from "react";
import { Check, Loader2, RefreshCw, Sparkles } from "lucide-react";
import { api, ApiError } from "@/lib/api";
import { imageEstimate, imageGuideError } from "@/lib/imageModels";
import type { ModelsConfig, ReferenceImage, ReferenceImageGenerationRequest, ReferenceImageGuide, Scene } from "@/lib/types";

const field = "w-full rounded-lg border border-white/15 bg-surface-2 px-2.5 py-2 text-xs text-zinc-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/60 disabled:opacity-50";

export default function GenerateReferenceImage({ scene, models, selectedId, disabled, onSelect }: {
  scene: Scene; models: ModelsConfig; selectedId?: number; disabled: boolean;
  onSelect: (image: ReferenceImage) => void;
}) {
  const [model, setModel] = useState(scene.image_model);
  const [shape, setShape] = useState("1:1");
  const [label, setLabel] = useState("");
  const [prompt, setPrompt] = useState("");
  const [guides, setGuides] = useState<ReferenceImageGuide[]>([]);
  const [selected, setSelected] = useState<string[]>([]);
  const [images, setImages] = useState<ReferenceImage[]>([]);
  const [loading, setLoading] = useState(true);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [uncertain, setUncertain] = useState(false);
  const [waitingId, setWaitingId] = useState<number | null>(null);
  const pendingRequest = useRef<ReferenceImageGenerationRequest | null>(null);
  const submitting = useRef(false);
  const onSelectRef = useRef(onSelect); onSelectRef.current = onSelect;
  const alive = useRef(true);
  const running = images.some(item => item.status === "pending" || item.status === "running");
  const locked = disabled || sending || running || uncertain;
  const config = models.image[model];
  const limit = config?.supports_reference_images ? config.max_reference_images ?? 8 : 0;
  const estimate = config && config.available !== false ? imageEstimate(config, selected.length) : null;
  const availableGuides: ReferenceImageGuide[] = [...guides, ...images.filter(image => image.status === "completed" && image.url && !guides.some(guide => guide.key === `generated-${image.id}`)).map(image => ({
    key: `generated-${image.id}`, label: image.label, kind: "AI image", url: image.url!,
    guide: { source: { source_kind: "generated_image" as const, source_generation_job_id: image.id } },
  }))];
  const selectedGuides = selected.map(key => availableGuides.find(item => item.key === key)).filter((item): item is ReferenceImageGuide => !!item);
  const invalid = imageGuideError(config, selected.length) || (selectedGuides.length !== selected.length
    ? "A selected image is unavailable. Clear the guides and choose again." : null);

  useEffect(() => {
    alive.current = true;
    let stopped = false;
    Promise.all([api.scenes.listReferenceGuides(scene.id), api.scenes.listReferenceImages(scene.id)]).then(([options, saved]) => {
      if (stopped) return;
      setGuides(options); setImages(saved);
      if (saved[0]?.status === "failed" && saved[0].error) setError(saved[0].error);
      const character = (scene.visual_references || []).find(item => item.role === "character");
      const referenceKey = `reference-${character?.id}`;
      const initial = character && options.find(item => item.key === referenceKey || item.aliases?.includes(referenceKey));
      if (initial && config?.supports_reference_images) {
        setSelected([initial.key]); setLabel(initial.label);
      }
    }).catch(cause => { if (!stopped) setError(cause instanceof Error ? cause.message : "Could not load saved images."); })
      .finally(() => { if (!stopped) setLoading(false); });
    return () => { stopped = true; alive.current = false; };
    // The selected scene is pinned while this picker is open.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [scene.id]);

  useEffect(() => {
    let stopped = false;
    let timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      try {
        const saved = await api.scenes.listReferenceImages(scene.id);
        if (stopped) return;
        setImages(saved);
        const completed = saved.find(item => item.id === waitingId && item.status === "completed" && item.url);
        if (completed) { onSelectRef.current(completed); setWaitingId(null); }
        const failed = saved.find(item => item.id === waitingId && (item.status === "failed" || item.status === "cancelled"));
        if (failed) { setError(failed.error || "Image generation did not complete."); setWaitingId(null); }
      } catch { /* Keep polling reads; never repeat the paid request here. */ }
      if (!stopped) timer = setTimeout(poll, 2500);
    };
    if (running || waitingId) timer = setTimeout(poll, 1500);
    return () => { stopped = true; clearTimeout(timer); };
  }, [scene.id, running, waitingId]);

  const preset = (angle: string) => {
    const subject = selectedGuides[0]?.label || label || "the person in the guide image";
    setLabel(selectedGuides[0]?.label || label);
    setPrompt(`Create one realistic ${angle} of ${subject}, matching the attached guide image. Preserve the same face, age, hairstyle, eye color, clothing, proportions and distinguishing features. Show just this one person clearly, with a natural pose and simple unobtrusive background. No new accessories, labels, borders or collage.`);
  };

  const generate = async () => {
    if (submitting.current || disabled || running || (!uncertain && invalid)) return;
    submitting.current = true; setSending(true); setError(null);
    const data = pendingRequest.current || {
      request_id: crypto.randomUUID(), prompt: prompt.trim(), label: label.trim() || "AI image",
      image_model: model, aspect_ratio: shape, guides: selectedGuides.map(item => item.guide),
    };
    pendingRequest.current = data;
    try {
      const image = await api.scenes.generateReferenceImage(scene.id, data);
      pendingRequest.current = null;
      if (!alive.current) return;
      setUncertain(false);
      setImages(previous => [image, ...previous.filter(item => item.id !== image.id)]);
      if (image.status === "completed" && image.url) onSelectRef.current(image);
      else if (image.status === "pending" || image.status === "running") setWaitingId(image.id);
      else setError(image.error || "This saved request did not complete. Start a new variation when ready.");
    } catch (cause) {
      if (!alive.current) return;
      const ambiguous = !(cause instanceof ApiError) || cause.status >= 500;
      if (!ambiguous) pendingRequest.current = null;
      setUncertain(ambiguous);
      setError(cause instanceof Error ? cause.message : "Could not start generation.");
    } finally { submitting.current = false; if (alive.current) setSending(false); }
  };

  return <div className="space-y-2">
    <p className="text-[11px] leading-relaxed text-zinc-400">Generate a reference without replacing your scene still or saved portraits.</p>
    <div className="grid grid-cols-[minmax(0,1fr)_6rem] gap-2">
      <label className="space-y-1 text-[11px] text-zinc-400"><span>Image model · OpenRouter</span><select aria-label="Reference image model" className={field} value={model} disabled={locked} onChange={event => setModel(event.target.value)}>
        {!config && <option value={model} disabled>{model || "Saved model"} · unavailable</option>}
        {Object.entries(models.image).filter(([key, item]) => item.available !== false || key === model).map(([key, item]) => <option key={key} value={key} disabled={item.available === false}>{item.name}</option>)}
      </select></label>
      <label className="space-y-1 text-[11px] text-zinc-400"><span>Shape</span><select aria-label="Reference image shape" className={field} value={shape} disabled={locked} onChange={event => setShape(event.target.value)}>{["1:1", "3:4", "4:3", "16:9", "9:16"].map(value => <option key={value}>{value}</option>)}</select></label>
    </div>
    <div>
      <div className="mb-1.5 flex items-center justify-between text-[11px]"><span className="font-medium text-zinc-200">Guide images <span className="font-normal text-zinc-400">· {selected.length}/{limit} selected</span></span>
        <button type="button" className="text-zinc-400 hover:text-white disabled:opacity-40" disabled={locked || !selected.length} onClick={() => setSelected([])}>Clear</button></div>
      <div className="flex max-h-40 flex-wrap gap-1.5 overflow-y-auto rounded-lg border border-white/10 p-2">
        {loading ? <p className="p-2 text-xs text-zinc-500">Loading saved images…</p> : !availableGuides.length ? <p className="p-2 text-xs text-zinc-500">No saved images yet. You can generate from text, or upload a guide using Add image first.</p> : availableGuides.map(item => <button type="button" key={item.key} aria-pressed={selected.includes(item.key)} aria-label={`Guide: ${item.label} · ${item.kind}`} title={`${item.label} · ${item.kind}`} disabled={locked || (!selected.includes(item.key) && (estimate == null || selected.length >= limit))}
          onClick={() => { setSelected(previous => previous.includes(item.key) ? previous.filter(key => key !== item.key) : [...previous, item.key]); }}
          className={`relative w-[4.4rem] overflow-hidden rounded-md border text-left disabled:opacity-40 ${selected.includes(item.key) ? "border-violet-400 bg-violet-500/10 ring-1 ring-violet-400/40" : "border-white/10 hover:border-white/30"}`}>
          <img src={item.url} alt="" className="h-14 w-full object-cover" />
          {selected.includes(item.key) && <span className="absolute right-1 top-1 rounded-full bg-violet-500 p-0.5"><Check className="h-2.5 w-2.5 text-white" /></span>}
          <span className="block truncate px-1 py-1 text-[10px] text-zinc-200">{item.label}</span>
        </button>)}
      </div>
      {invalid ? <p role="alert" className="mt-1 text-xs text-amber-300">{invalid}</p> :
        <p className="mt-1 text-[11px] text-zinc-400">{selectedGuides.length ? selectedGuides.map((item, i) => `Image ${i + 1} · ${item.label}`).join(" / ") : "Text only. Select a portrait to keep the same character, or a still to keep the setting."}</p>}
    </div>
    <div className="flex flex-wrap items-center gap-1.5 text-[10px] text-zinc-400"><span>Quick prompt:</span>{["three-quarter view", "side profile", "full-body view"].map(angle => <button type="button" key={angle} disabled={locked || !selected.length} onClick={() => preset(angle)} className="rounded border border-white/15 px-2 py-1 hover:bg-white/5 disabled:opacity-40">{angle}</button>)}</div>
    <label className="block space-y-1 text-[11px] text-zinc-400"><span>Describe the image</span><textarea aria-label="AI reference prompt" rows={3} maxLength={12000} value={prompt} disabled={locked} onChange={event => setPrompt(event.target.value)} placeholder="e.g. The same Visitor in a left-facing three-quarter view. Keep his face, hairstyle and ivory coat unchanged." className={`${field} resize-y leading-relaxed`} /></label>
    <label className="flex items-center gap-2 text-[11px] text-zinc-400"><span className="shrink-0">Save as</span><input aria-label="Generated reference label" maxLength={100} value={label} disabled={locked} onChange={event => setLabel(event.target.value)} placeholder="e.g. Visitor" className={field} /></label>
    <div className="flex flex-wrap items-center justify-between gap-2">
      {estimate != null && <span className="text-[11px] text-zinc-400">{config.billing === "tokens" ? "Token pricing · usage may vary" : config.price_per_reference ? `Includes $${config.price_per_reference} per guide` : "Guides included"}</span>}
      <button type="button" onClick={generate} disabled={disabled || sending || running || loading || (!uncertain && (!!invalid || prompt.trim().length < 3))} className="inline-flex items-center gap-1.5 rounded-lg bg-accent px-3 py-2 text-xs font-medium text-white hover:bg-accent-hover disabled:opacity-40">
        {sending || running ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : uncertain ? <RefreshCw className="h-3.5 w-3.5" /> : <Sparkles className="h-3.5 w-3.5" />}
        {sending ? "Submitting…" : running ? "Generating…" : uncertain ? "Check saved request" : estimate == null ? "Generate image" : `Generate image · ~$${estimate}`}
      </button>
    </div>
    {running && <p role="status" className="text-[11px] text-violet-200">You can close this picker. The result will remain in AI images when you return.</p>}
    {error && <p role="alert" className="rounded-lg border border-amber-400/20 bg-amber-400/5 p-2 text-[11px] leading-relaxed text-amber-200">{error}{uncertain && <span className="mt-1 block">Check saved request uses the same request ID to avoid a duplicate generation.</span>}</p>}
    {!!images.length && <div className="space-y-2 border-t border-white/10 pt-3">
      <p className="text-[11px] font-medium text-zinc-200">Saved AI images <span className="font-normal text-zinc-500">· this project</span></p>
      <div className="flex max-h-40 flex-wrap gap-2 overflow-y-auto">{images.map(image => <button type="button" key={image.id} disabled={disabled || !image.url || image.status !== "completed"} aria-label={`Preview AI image: ${image.label} · ${image.status}`} aria-pressed={selectedId === image.id} onClick={() => onSelect(image)} title={`${image.prompt}\n${image.error || models.image[image.image_model]?.name || image.image_model}`}
        className={`w-20 overflow-hidden rounded-lg border text-left disabled:cursor-default ${selectedId === image.id ? "border-violet-400 ring-1 ring-violet-400/40" : "border-white/10 hover:border-white/30"}`}>
        {image.url ? <img src={image.url} alt="" className="h-16 w-full object-cover" /> : <span className="flex h-16 items-center justify-center bg-surface-2 text-[10px] text-zinc-400">{image.status === "running" || image.status === "pending" ? <Loader2 className="h-4 w-4 animate-spin" /> : "Failed"}</span>}
        <span className="block truncate px-1.5 pt-1 text-[10px] text-zinc-200">{image.label}</span><span className="block px-1.5 pb-1 text-[9px] text-zinc-500">{image.status === "completed" ? `$${image.cost_usd.toFixed(3)}` : image.status}</span>
      </button>)}</div>
      <p className="text-[10px] text-zinc-500">Select a saved result to preview and attach it. Reusing an image is free.</p>
    </div>}
  </div>;
}
