"use client";
import { useState } from "react";
import { ImagePlus, X } from "lucide-react";
import type { ModelsConfig, Project, Scene, SceneVisualReference, VisualReferenceUsage } from "@/lib/types";
import { frameTime, visualInputUnavailableReason } from "@/lib/visualInputs";
import { klingReferenceInputs } from "@/lib/visualReferenceReadiness";
import Lightbox from "../../Lightbox";

export default function VisualReferenceStrip({ scene, project, models, disabled, onAdd, onRemove, onUsageChange }: {
  scene: Scene; project: Project; models: ModelsConfig; disabled: boolean;
  onAdd: () => void; onRemove: (id: number) => void;
  onUsageChange: (id: number, usage: VisualReferenceUsage) => void;
}) {
  const [preview, setPreview] = useState<SceneVisualReference | null>(null);
  const references = scene.visual_references || [];
  const individualReferenceIds = new Set(klingReferenceInputs(scene, models.video[scene.video_model]).images.map(reference => reference.id));
  const incompatibility = references.map(reference => {
    const reason = visualInputUnavailableReason(scene, models, "reference", reference.role, reference.usage);
    return reason ? `${reference.label}: ${reason}` : null;
  }).find(Boolean);
  const sourceLabel = (reference: SceneVisualReference) => {
    const source = project.scenes?.find(candidate => candidate.id === reference.source_scene_id);
    const time = reference.timestamp_seconds;
    if (reference.source_kind === "video_frame") return `${source ? `Scene ${source.order}` : "Saved video"} · ${frameTime(time || 0)}`;
    if (reference.source_kind === "scene_image") return source ? `Scene ${source.order} · still` : "Saved scene image";
    if (reference.source_kind === "generated_image") return "AI image";
    return reference.source_kind === "portrait" ? "Saved portrait" : "Uploaded image";
  };
  return <section aria-label={`Image inputs for scene ${scene.order}`} className="border-b border-white/10 px-4 py-3">
    <div className="flex flex-wrap items-center gap-2">
      <button type="button" onClick={onAdd} disabled={disabled} className="inline-flex h-8 shrink-0 items-center gap-1.5 rounded-md border border-blue-400/25 bg-blue-400/5 px-2.5 text-[11px] text-blue-200 hover:bg-blue-400/10 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-400 disabled:opacity-50"><ImagePlus className="h-3.5 w-3.5" />Add image reference</button>
      {!references.length && <span className="text-[11px] text-zinc-500">Guide the still or video with a portrait, location, upload or frame from another scene.</span>}
      {references.map(reference => {
        const issue = visualInputUnavailableReason(scene, models, "reference", reference.role, reference.usage);
        const unsupported = !!issue;
        return <div key={reference.id} className={`flex min-w-0 items-center gap-2 rounded-md border py-1 pl-1 pr-1.5 ${unsupported ? "border-amber-500/40 bg-amber-500/5" : "border-white/10 bg-surface-2"}`}>
          <button type="button" onClick={() => setPreview(reference)} className="flex min-w-0 items-center gap-2 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent" aria-label={`Preview ${reference.label} reference`} title="Saved snapshot · click to inspect">
            <img src={reference.url} alt="" className="h-9 w-12 shrink-0 rounded object-cover" />
            <span className="min-w-0 max-w-44"><span className="block truncate text-[11px] text-zinc-200">{reference.label}</span><span className="block truncate text-[9px] text-zinc-500">{reference.role === "character" ? `Character${models.video[scene.video_model]?.fal_kling_mode && reference.usage !== "image" ? ` · ${individualReferenceIds.has(reference.id) ? "single image" : reference.view === "front" ? "Element front" : "Element extra view"}` : ""}` : "Location / appearance"} · {sourceLabel(reference)}</span></span>
          </button>
          <select aria-label={`Use ${reference.label} reference ${reference.id} for`} title={unsupported ? issue! : "Choose which generation receives this reference"} disabled={disabled} value={reference.usage} onChange={event => onUsageChange(reference.id, event.target.value as VisualReferenceUsage)} className={`h-7 max-w-24 rounded border border-white/10 bg-surface px-1 text-[10px] outline-none focus-visible:ring-2 focus-visible:ring-accent disabled:opacity-50 ${unsupported ? "text-amber-300" : "text-blue-200"}`}>
            <option value="image" disabled={!!visualInputUnavailableReason(scene, models, "reference", reference.role, "image")}>Still only</option><option value="video" disabled={!!visualInputUnavailableReason(scene, models, "reference", reference.role, "video")}>Video only</option><option value="both" disabled={!!visualInputUnavailableReason(scene, models, "reference", reference.role, "both")}>Still + video</option>
          </select>
          <button type="button" aria-label={`Remove ${reference.label} reference ${reference.id}`} title="Remove this attachment" disabled={disabled} onClick={() => onRemove(reference.id)} className="rounded p-1 text-zinc-500 hover:text-red-300 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent disabled:opacity-50"><X className="h-3 w-3" /></button>
        </div>;
      })}
    </div>
    {incompatibility && <p className="mt-1.5 text-[11px] text-amber-300">{incompatibility}</p>}
    {preview && <Lightbox src={preview.url} alt={preview.label} caption={`${preview.label} · ${sourceLabel(preview)} · Saved snapshot`} onClose={() => setPreview(null)} />}
  </section>;
}
