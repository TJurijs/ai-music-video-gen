"use client";
import { useEffect, useRef, useState } from "react";
import { ImagePlus, Loader2 } from "lucide-react";
import { api } from "@/lib/api";
import type { Project, Scene } from "@/lib/types";

export default function EndFramePicker({ scene, project, disabled, guided = false, onRefresh, onError, onDirtyChange, onSavingChange }: {
  scene: Scene; project?: Project; disabled: boolean; onRefresh: () => void;
  guided?: boolean;
  onError: (message: string | null) => void; onDirtyChange: (dirty: boolean) => void; onSavingChange: (saving: boolean) => void;
}) {
  // Saved snapshots can be a middle video frame, a still or an upload. They
  // are not equivalent to re-capturing the source video's current opening.
  const saved = scene.target_end_frame_url ? "saved" : "";
  const [sourceId, setSourceId] = useState(saved);
  const [upload, setUpload] = useState<File | null>(null);
  const [uploadPreview, setUploadPreview] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const submission = useRef(false);
  const dirty = sourceId !== saved || upload !== null;
  const sources = (project?.scenes || []).filter(item => item.id !== scene.id && item.video_url && !item.video_timing_stale);
  const savedSource = project?.scenes?.find(item => item.id === scene.target_end_frame_source_scene_id);
  useEffect(() => { setSourceId(saved); setUpload(null); }, [scene.id, saved, scene.target_end_frame_url]);
  useEffect(() => {
    if (!upload) { setUploadPreview(null); return; }
    const url = URL.createObjectURL(upload); setUploadPreview(url);
    return () => URL.revokeObjectURL(url);
  }, [upload]);
  useEffect(() => { onDirtyChange(dirty); }, [dirty, onDirtyChange]);
  useEffect(() => () => { onDirtyChange(false); onSavingChange(false); }, [onDirtyChange, onSavingChange]);

  const save = async () => {
    if (disabled || saving || !dirty || submission.current || sourceId === "saved" || (sourceId === "upload" && !upload)) return;
    submission.current = true; setSaving(true); onSavingChange(true); onError(null);
    try {
      if (sourceId === "upload" && upload) await api.scenes.uploadEndFrame(scene.id, upload);
      else await api.scenes.setEndFrame(scene.id, sourceId ? Number(sourceId) : null);
      await onRefresh();
    } catch (error) { onError(error instanceof Error ? error.message : "Could not save last-frame target."); }
    finally { submission.current = false; setSaving(false); onSavingChange(false); }
  };
  return <div className="flex flex-wrap items-center gap-2 rounded-lg border border-white/10 bg-surface-2/50 p-2 text-[11px]">
    <label className="flex min-w-0 flex-[1_1_16rem] items-center gap-2 text-zinc-400"><span className="shrink-0">{guided ? "Ending guide" : "Last frame"}</span>
      <select aria-label={`Target end frame for scene ${scene.order}`} value={sourceId} disabled={disabled || saving} onChange={event => { setSourceId(event.target.value); setUpload(null); }} className="h-8 w-full min-w-0 rounded-md border border-white/15 bg-surface-2 px-2 text-[11px] text-zinc-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/60 disabled:opacity-50">
        <option value="">None · model chooses the ending</option>
        {saved && <option value="saved">Saved target{savedSource ? ` · Scene ${savedSource.order}` : ""}</option>}
        <option value="upload">Upload a target image</option>
        {sources.map(item => <option key={item.id} value={item.id}>Scene {item.order} · opening frame</option>)}
      </select>
    </label>
    {sourceId === "upload" && <label className={`flex h-8 max-w-64 cursor-pointer items-center gap-2 rounded-md border border-dashed border-white/20 px-2 text-[11px] text-zinc-300 hover:bg-white/5 ${disabled || saving ? "pointer-events-none opacity-50" : ""}`}>
      <ImagePlus className="h-4 w-4 shrink-0" /><span className="min-w-0 truncate">{upload?.name || "Choose PNG, JPEG or WebP"}</span>
      <input type="file" accept="image/png,image/jpeg,image/webp" className="sr-only" aria-label={`Upload last frame for scene ${scene.order}`} disabled={disabled || saving} onChange={event => { const file = event.target.files?.[0]; if (file) setUpload(file); event.target.value = ""; }} />
    </label>}
    {(uploadPreview || scene.target_end_frame_url) && <a href={uploadPreview || scene.target_end_frame_url!} target="_blank" rel="noreferrer" aria-label={uploadPreview ? "View new last-frame image" : "View saved last-frame target"} title={uploadPreview ? "New image · save to use it" : `Saved target snapshot${savedSource ? ` · scene ${savedSource.order}` : ""}`}><img src={uploadPreview || scene.target_end_frame_url!} alt={uploadPreview ? "New last-frame target, not saved" : "Saved last-frame target"} className="h-8 w-12 rounded border border-white/10 object-cover" /></a>}
    <span className="text-[10px] text-zinc-500" title="A saved target stays pinned even if its source video changes. Check the rendered transition before assembly.">{guided ? "Prompt-guided composition" : "Optional ending guide"}</span>
    {dirty && <div className="flex flex-wrap items-center gap-2">
      <p role="status" className="text-[11px] text-amber-300">{sourceId === "upload" && !upload ? "Choose an image before saving." : "Unsaved last-frame target"}</p>
      <div className="flex flex-wrap justify-end gap-2">
        <button type="button" disabled={saving} onClick={() => { setSourceId(saved); setUpload(null); }} className="rounded-md px-2 py-1.5 text-zinc-400 hover:text-white disabled:opacity-50">Cancel target</button>
        <button type="button" disabled={disabled || saving || (sourceId === "upload" && !upload)} onClick={save} className="inline-flex items-center gap-1.5 rounded-md bg-accent px-2.5 py-1.5 text-white hover:bg-accent-hover disabled:opacity-50">{saving && <Loader2 className="h-3.5 w-3.5 animate-spin" />}{saving ? "Saving…" : sourceId ? "Save last frame" : "Remove last frame"}</button>
      </div>
    </div>}
  </div>;
}
