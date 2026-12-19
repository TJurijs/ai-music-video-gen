"use client";

import { useEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { PanelsTopLeft, Loader2, X } from "lucide-react";
import { api } from "@/lib/api";
import type { Project, Scene, VideoCapabilities } from "@/lib/types";
import VideoModelCheatSheet from "./cells/generate/VideoModelCheatSheet";

export type LibraryKind = "video" | "image" | "llm";
export type LibraryProps = {
  project?: Project; scenes?: Scene[]; modelsKind?: LibraryKind;
  onPickVideo?: (key: string, route: VideoCapabilities, resolution?: string) => void;
  onPickImage?: (key: string) => void; onPickLLM?: (key: string) => void;
  triggerLabel?: string; compact?: boolean; disabled?: boolean;
  defaultModeOnly?: boolean; sceneLength?: number;
};

export default function ModelsButton(props: LibraryProps) {
  const { project, modelsKind = "video", triggerLabel, compact, disabled } = props;
  const [kind, setKind] = useState<LibraryKind>(modelsKind);
  const choosing = !!(props.onPickImage || props.onPickLLM || props.onPickVideo);
  const [open, setOpen] = useState(false);
  const dialog = useRef<HTMLDialogElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const { data: models, error, isFetching, refetch } = useQuery({ queryKey: ["models"], queryFn: api.models.list, enabled: open, staleTime: 0 });
  useEffect(() => {
    if (!open || !dialog.current) return;
    const element = dialog.current;
    element.showModal();
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => { element.close(); document.body.style.overflow = previousOverflow; button.current?.focus(); };
  }, [open]);
  return <>
    <button ref={button} type="button" disabled={disabled} onClick={() => {setKind(modelsKind); setOpen(true);}} aria-haspopup="dialog"
      className={compact ? "inline-flex shrink-0 items-center gap-1 text-xs font-medium text-accent hover:underline disabled:opacity-50" : "studio-button"}>
      <PanelsTopLeft className="h-3.5 w-3.5" />{triggerLabel || (compact ? "Compare" : "Models")}
    </button>
    {open && <dialog ref={dialog} aria-labelledby="models-title" aria-describedby="models-description" onCancel={(event) => { event.preventDefault(); setOpen(false); }} onMouseDown={(event) => { if (event.target === event.currentTarget) setOpen(false); }} className="m-auto max-h-[90dvh] w-[calc(100%_-_2rem)] max-w-[90rem] overflow-hidden rounded-2xl border border-white/10 bg-surface-1 p-0 text-white shadow-2xl backdrop:bg-black/70 backdrop:backdrop-blur-sm">
      <div className="flex max-h-[90dvh] flex-col">
        <div className="flex shrink-0 items-start justify-between gap-4 border-b border-white/10 px-3 py-3 sm:px-5">
          <div><h2 id="models-title" className="text-lg font-semibold">{choosing ? "Choose a model" : "Models & capabilities"}</h2>
            <p id="models-description" className="mt-1 text-[13px] text-zinc-400">{kind === "video"
              ? props.defaultModeOnly ? "Defaults set the model and quality. Choose optional reference modes in each scene." : "Filter by the inputs you need together. Choose a mode to compare providers and prices."
              : kind === "image" ? "Create portraits, scene stills and reference images. Prices are estimates in USD."
              : "Planning models write scene descriptions and prompts from your brief, lyrics and song timing."}</p>
            {!choosing && <div className="mt-2 flex flex-wrap gap-1">{(["video","image","llm"] as const).map(item =>
              <button type="button" key={item} aria-pressed={kind===item} onClick={()=>setKind(item)}
                className={`rounded-lg px-2 py-1.5 sm:px-4 text-[13px] font-medium ${kind===item ? "bg-accent/15 text-accent" : "text-zinc-400 hover:bg-white/5"}`}>
                {{video:"Video",image:"Images",llm:"Planning"}[item]} {models && <span className="ml-1 text-xs opacity-70">{Object.values(models[item]).filter(m=>m.available!==false).length}</span>}
              </button>)}</div>}
          </div>
          <button type="button" aria-label="Close model comparison" onClick={() => setOpen(false)} className="rounded-lg p-1.5 text-zinc-400 hover:bg-white/5 hover:text-white"><X className="h-5 w-5" /></button>
        </div>
        <div className="min-h-0 overflow-y-auto overscroll-contain p-3 sm:px-5">
          {error && <div role="alert" className="mb-4 rounded-lg border border-amber-500/20 bg-amber-500/10 p-3 text-xs text-amber-200"><p>{error instanceof Error ? error.message : "Could not load models."}</p><button type="button" onClick={() => refetch()} disabled={isFetching} className="mt-2 underline disabled:opacity-50">Try again</button></div>}
          {models ? <VideoModelCheatSheet {...props} models={models} modelsKind={kind} key={kind} close={() => setOpen(false)} /> : !error && <p role="status" className="flex items-center gap-2 py-8 text-sm text-zinc-400"><Loader2 className="h-4 w-4 animate-spin" />Loading models…</p>}
        </div>
      </div>
    </dialog>}
  </>;
}
