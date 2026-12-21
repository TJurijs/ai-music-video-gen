"use client";
import AssistantPicker from "@/components/studio/AssistantPicker";

import { useEffect, useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { ArrowUpRight, Check, ChevronDown, Film, Link2, Loader2, Music2, Trash2, Wand2 } from "lucide-react";
import { useConfirm } from "@/components/ConfirmDialog";
import { api } from "@/lib/api";
import { hasVideoUpdates, isSceneBusy, isVideoComplete } from "@/lib/generationView";
import { describeRoute, lengthLabel } from "@/lib/modelComparison";
import type { ModelsConfig, Scene, VideoModel } from "@/lib/types";
import { videoCapabilities, videoProviderLabel } from "@/lib/videoModels";
import { seconds, timecode, timelineSummary, timingOffset } from "./planTools";

export const field = "studio-input block font-normal !h-auto py-2 placeholder:text-zinc-500";
export const secondary = "studio-button";
export const primary = "studio-primary";

export function LengthField({ lengths, value, label, onChange }: {
  lengths: number[]; value: number; label: string; onChange: (value: number) => void;
}) {
  if (lengths.length > 30) return (
    <input className={field} type="number" step={1} min={lengths[0]} max={lengths.at(-1)}
      aria-label={label} value={value || ""} onChange={event => onChange(Number(event.target.value))} />
  );
  return (
    <select className={field} aria-label={label} value={value} onChange={e => onChange(Number(e.target.value))}>
      {!lengths.includes(value) && <option value={value} disabled>{value}s</option>}
      {lengths.map(value => <option key={value} value={value}>{value}s</option>)}
    </select>
  );
}

interface ListProps {
  scenes: Scene[];
  songDuration: number;
  models?: ModelsConfig;
  selected: number | null;
  onSelect: (id: number) => void;
  onOpenScene?: (id: number) => void;
  refresh: () => Promise<unknown>;
  disabled: boolean;
  onEdited: (dirty: boolean) => void;
  onBusy: (busy: boolean) => void;
  assistant?: string;
  briefDirty: boolean;
}

export default function PlanCutList(props: ListProps) {
  const { scenes, songDuration, models, selected, onSelect, onOpenScene } = props;
  const { breaks, complete, label } = timelineSummary(scenes, songDuration);
  const end = scenes.at(-1)?.audio_end || 0;
  const upper = Math.max(end, songDuration, 1);
  const ready = scenes.filter(isVideoComplete).length;
  const updated = scenes.filter(hasVideoUpdates).length;

  return (
    <section aria-label="Planned scenes" className="space-y-3">
      <div className="space-y-2.5">
        <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1 text-xs text-zinc-400">
          <h3 className="text-sm font-semibold text-zinc-100">{scenes.length} {scenes.length === 1 ? "scene" : "scenes"}</h3>
          <span>{ready} complete</span>
          {!!updated && <span className="text-sky-300">{updated} updated</span>}
          <span className="ml-auto tabular-nums">{timecode(end)} / {timecode(songDuration)}</span>
          <span className={complete ? "text-emerald-300" : "text-amber-300"}>{label}</span>
        </div>
        {!breaks.length && <div aria-label="Scene timeline" className="flex gap-px overflow-x-auto rounded bg-white/[0.04]">
          {scenes.map(scene => {
            const length = seconds(scene.audio_end - scene.audio_start);
            const title = `Scene ${scene.order} · ${timecode(scene.audio_start)}–${timecode(scene.audio_end)} · ${length}s`;
            return <button type="button" key={scene.id} title={title} aria-label={title} aria-pressed={selected === scene.id}
              style={{ flex: `${length} 0 0px` }} onClick={() => onSelect(scene.id)}
              className={`h-7 min-w-min whitespace-nowrap text-[11px] font-medium tabular-nums focus-visible:outline-offset-[-2px] ${
                selected === scene.id ? "bg-accent text-zinc-950" : hasVideoUpdates(scene) ? "bg-sky-400/15 text-sky-200 hover:bg-sky-400/25" : isVideoComplete(scene)
                  ? "bg-emerald-400/15 text-emerald-100 hover:bg-emerald-400/25"
                  : "bg-white/[0.07] text-zinc-300 hover:bg-white/15"}`}>
              <span className="inline-block min-w-6 px-1">{scene.order}{length / upper >= 0.12 ? ` · ${length}s` : ""}</span>
            </button>;
          })}
          {end < upper && <div style={{ flex: `${upper - end} 1 0%` }} aria-label="Unplanned song" />}
        </div>}
      </div>
      <div className="divide-y divide-white/10 rounded-lg border border-white/10 bg-surface-1">
        {scenes.map((scene, index) => {
          const expanded = scene.id === selected;
          const previous = scenes[index - 1];
          const image = scene.chain_from_prev ? previous?.extracted_last_frame_url : scene.reference_image_url;
          const offset = breaks.find(item => item.index === index)?.issue;
          const busy = isSceneBusy(scene);
          const model = models?.video[scene.video_model];
          const route = videoCapabilities(model, scene.audio_sync_enabled, scene.video_reference_mode);
          const generationMode = !model ? (models ? "Retired model" : "Loading…") : scene.chain_from_prev
            ? `From ${scene.order - 1}` : !route.firstFrame ? "References" : route.frameAnchoring === "guided" ? "Opening guide" : "First frame";
          return <div key={scene.id} id={`plan-cut-${scene.id}`} className={`scroll-mt-36 ${expanded ? "bg-white/[0.03]" : ""}`}>
            <div className="flex items-center px-2 hover:bg-white/[0.025]">
              <button type="button" aria-expanded={expanded} onClick={() => onSelect(scene.id)}
                className="flex min-w-0 flex-1 items-center gap-2.5 py-2.5 text-left sm:gap-4">
                <span className="w-6 shrink-0 text-center font-mono text-xs text-zinc-400">{String(scene.order).padStart(2, "0")}</span>
                <span className="hidden h-10 w-[72px] shrink-0 items-center justify-center overflow-hidden rounded bg-black/30 sm:flex">
                  {image ? <img src={image} alt="" className="h-full w-full object-cover" loading="lazy" /> : <Film className="size-4 text-zinc-500" />}
                </span>
                <span className="w-[66px] shrink-0 text-[11px] tabular-nums text-zinc-400 sm:w-[112px]">
                  <span className="block text-zinc-200">{timecode(scene.audio_start)}<span className="hidden sm:inline"> – {timecode(scene.audio_end)}</span></span>
                  <span className={offset ? "text-amber-300" : ""}>{offset || `${seconds(scene.audio_end - scene.audio_start)}s`}</span>
                </span>
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-[13px] text-zinc-100">{hasVideoUpdates(scene) && <span className="mr-2 text-xs text-sky-300">Updated</span>}{scene.description || "Untitled scene"}</span>
                  <span className="mt-0.5 block truncate text-xs text-zinc-400">{scene.lyrics_segment || "No timed lyrics"}</span>
                </span>
                <span className="hidden w-44 shrink-0 text-right text-[11px] text-zinc-400 lg:block">
                  <span className="block truncate text-xs text-zinc-300">{model?.name || scene.video_model}</span>
                  {scene.chain_from_prev && <Link2 className="mr-1 inline size-3" />}{generationMode}
                  {model && scene.target_end_frame_url && (route.frameAnchoring === "guided" ? " + end guide" : " + last")}{route.audioReference && " + song"}
                </span>
                <span className="hidden w-5 shrink-0 sm:block">
                  {busy ? <Loader2 aria-label="Generating" className="size-4 animate-spin text-accent" />
                    : scene.status === "error" || scene.video_timing_stale ? <span className="text-amber-300" title="Review in Generate">!</span>
                    : isVideoComplete(scene) ? <Check aria-label="Rendered" className="size-4 text-emerald-300" /> : null}
                </span>
                <ChevronDown className={`size-4 shrink-0 transition-transform ${expanded ? "rotate-180 text-accent" : "text-zinc-400"}`} />
              </button>
              {onOpenScene && <button type="button" onClick={() => onOpenScene(scene.id)}
                title={`Open scene ${scene.order} in Generate`} aria-label={`Open scene ${scene.order} in Generate`}
                className="ml-1 rounded p-2 text-zinc-400 hover:bg-white/5 hover:text-accent sm:ml-3"><ArrowUpRight className="size-4" /></button>}
            </div>
            {expanded && <CutEditor {...props} index={index} model={model} />}
          </div>;
        })}
      </div>
    </section>
  );
}

function CutEditor({ scenes, index, model, disabled, refresh, onEdited, onBusy, onOpenScene, assistant, briefDirty }: ListProps & {
  index: number; model?: VideoModel;
}) {
  const scene = scenes[index], previous = scenes[index - 1], next = scenes[index + 1];
  const confirm = useConfirm();
  const route = videoCapabilities(model, scene.audio_sync_enabled, scene.video_reference_mode);
  const supportsChain = !!previous && scene.order === previous.order + 1 && route.firstFrame;
  const [text, setText] = useState<Partial<Record<"description" | "image_prompt" | "video_prompt", string>>>({});
  const [chain, setChain] = useState<boolean>();
  const [start, setStart] = useState<string>(), [end, setEnd] = useState<string>();
  const originalLength = seconds(scene.audio_end - scene.audio_start);
  const from = start ?? String(scene.audio_start), until = end ?? String(scene.audio_end);
  const length = seconds(Number(until) - Number(from));
  const later = scenes.slice(index + 1);
  const canShift = !!next && later.every((item, i) => !timingOffset(item.audio_start, scenes[index + i].audio_end));
  const [shift, setShift] = useState(canShift);
  const ripple = shift && canShift;
  const timingChanged = Number(from) !== scene.audio_start || Number(until) !== scene.audio_end || !from || !until;
  const changedText = Object.fromEntries(Object.entries(text).filter(([key, value]) => value !== (scene[key as keyof Scene] ?? "")));
  const chained = chain ?? !!scene.chain_from_prev;
  const inputChanged = chained !== !!scene.chain_from_prev;
  const hasChanges = Object.keys(changedText).length > 0 || inputChanged;
  const dirty = hasChanges || timingChanged;
  const reset = () => { setText({}); setChain(undefined); setStart(undefined); setEnd(undefined); };
  const mutation = useMutation({
    mutationFn: async (action: "save" | "expand" | "remove") => {
      if (action === "remove") return api.scenes.delete(scene.id);
      if (action === "expand") {
        await api.scenes.expandPrompts(scene.id, assistant);
      } else {
        const patch = { ...changedText, ...(inputChanged ? { chain_from_prev: chained } : {}) };
        if (timingChanged && ripple) {
          await api.scenes.updateTiming(scene.id, { duration: length });
        } else {
          await api.scenes.update(scene.id, { ...patch, ...(timingChanged ? { audio_start: Number(from), audio_end: Number(until) } : {}) });
        }
      }
    },
    onSuccess: async () => { await refresh(); reset(); },
  });
  const pending = mutation.isPending;
  useEffect(() => { onEdited(dirty); }, [dirty, onEdited]);
  useEffect(() => { onBusy(pending); }, [pending, onBusy]);
  useEffect(() => () => { onEdited(false); onBusy(false); }, [onEdited, onBusy]);
  const locked = pending || disabled || isSceneBusy(scene);
  const timingProblem = timingChanged && (
    !from || !until || Number(from) < 0 || length <= 0 ? "Set a start of zero or later and an end after the start."
    : !model || model.available === false ? "Pick an available video model in Generate to change this scene’s timing."
    : !route.durations.includes(length) ? `Choose a clip length supported by ${model.name} (${lengthLabel(route.durations)}).`
    : ripple && later.some(isSceneBusy) ? "Wait for later scenes to finish rendering."
    : null);
  const after = timingChanged && !ripple && next ? timingOffset(next.audio_start, Number(until)) : "";
  const before = timingChanged && !ripple ? timingOffset(Number(from), previous?.audio_end ?? 0) : "";
  const affected = ripple ? [scene, ...later] : [scene];
  const videos = affected.filter(item => item.video_url && !item.video_timing_stale).length;
  const needsTimingSave = ripple && timingChanged;
  const onSave = async () => {
    if (timingChanged && (videos || ripple || before || after)) {
      if (!await confirm({
        title: `Change timing for scene ${scene.order}?`,
        message: [
          `New range ${timecode(Number(from))}–${timecode(Number(until))} (${length}s).`,
          ripple && `Shift all ${later.length} following scenes by ${seconds(length - originalLength)}s and update the lyrics.`,
          before && `${before} before this scene.`, after && `${after} after this scene.`,
          videos > 0 && `${videos} existing video${videos === 1 ? "" : "s"} will need regeneration. Previous versions stay in history.`,
        ].filter(Boolean).join(" "),
        confirmLabel: "Apply timing",
      })) return;
    }
    mutation.mutate("save");
  };
  const remove = async () => {
    if (await confirm({
      title: `Delete scene ${scene.order}?`,
      message: [
        "This permanently removes the scene, its saved media and prompt history from this version.",
        next && "Later clips stay at their current song times.",
        next?.chain_from_prev && `Scene ${next.order} will lose its link to this scene.`,
      ].filter(Boolean).join(" "),
      destructive: true, confirmLabel: "Delete scene",
    })) mutation.mutate("remove");
  };
  return <div className="space-y-3 border-t border-white/5 p-3 text-xs text-zinc-300 sm:px-5 sm:py-4">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <div className="min-w-0">
        <span className="font-medium text-zinc-100">{model?.name ?? scene.video_model} · {scene.resolution}</span>
        {model ? <span className="ml-1.5 text-zinc-400">· {videoProviderLabel(route.provider)} · {describeRoute(route)} · {lengthLabel(route.durations)}</span>
          : <span className="ml-1.5 text-amber-300">Choose a current video model in Generate to change timing.</span>}
      </div>
      {onOpenScene && <button type="button" className="inline-flex items-center gap-1 font-medium text-accent"
        disabled={dirty || pending} onClick={() => onOpenScene(scene.id)}>Frames & references <ArrowUpRight className="size-3.5" /></button>}
    </div>
    <fieldset disabled={locked || hasChanges} className="space-y-2">
      <div className="grid gap-2.5 sm:grid-cols-3 lg:grid-cols-[1fr_1fr_1fr_1.7fr]">
        <label className="space-y-1"><span>Start (s)</span>
          <input type="number" min={0} step="any" value={from} disabled={ripple}
            onChange={event => setStart(event.target.value)} className={field} />
        </label>
        <label className="space-y-1"><span>Clip length (s)</span>
          <LengthField value={length} label={`Scene ${scene.order} length in seconds`} lengths={route.durations}
            onChange={value => setEnd(String(seconds(Number(from) + value)))} />
        </label>
        <label className="space-y-1"><span>End (s)</span>
          <input type="number" step="any" value={until} onChange={event => setEnd(event.target.value)} className={field} />
        </label>
        {next && <label className="space-y-1 sm:col-span-3 lg:col-span-1"><span>Following scenes</span>
          <select className={field} value={ripple ? "shift" : "keep"} onChange={event => {
            setShift(event.target.value === "shift");
            if (event.target.value === "shift") setStart(undefined);
          }}>
            <option value="shift" disabled={!canShift}>Move with this cut</option>
            <option value="keep">Keep current times</option>
          </select>
        </label>}
      </div>
      {next && !canShift && <p className="text-zinc-400">Close gaps or overlaps in the remaining scenes to shift them together.</p>}
      {hasChanges && <p className="text-zinc-400">Save your edits before changing timing.</p>}
      {timingProblem ? <p className="text-amber-300">{timingProblem}</p> : timingChanged && <p className="text-amber-300">
        {ripple && `Moves ${later.length} following scene${later.length === 1 ? "" : "s"} by ${seconds(length - originalLength)}s. `}
        {before && `${before} before this clip. `}{after && `${after} after this clip. `}
        {videos > 0 && `${videos} video${videos === 1 ? "" : "s"} will need regeneration. `}
        Lyrics update after saving.
      </p>}
    </fieldset>
    <fieldset className="min-w-0 space-y-3" disabled={locked || timingChanged}>
      {(supportsChain || chained) && <label className="flex cursor-pointer items-start gap-2">
        <input type="checkbox" className="mt-px accent-accent" checked={chained} disabled={!chained && !supportsChain}
          onChange={event => setChain(event.target.checked)} />
        <span>Use scene {scene.order - 1}’s final frame as this scene’s {route.frameAnchoring === "guided" || !route.firstFrame ? "opening guide" : "first frame"}.
          {chained && !previous?.extracted_last_frame_url && <span className="ml-1 text-zinc-400">Render the previous scene first.</span>}
        </span>
      </label>}
      {scene.lyrics_segment && <p className="flex gap-2 leading-relaxed text-zinc-400"><Music2 className="mt-0.5 size-3.5 shrink-0" />{scene.lyrics_segment}</p>}
      <label className="block space-y-1"><span>Scene description</span>
        <textarea rows={2} placeholder="What changes during this shot?" value={text.description ?? scene.description ?? ""}
          onChange={event => setText({ ...text, description: event.target.value })} className={field + " leading-relaxed"} />
      </label>
      <details>
        <summary className="flex cursor-pointer items-center gap-1 py-1 font-medium text-zinc-200">Image & video prompts <ChevronDown className="size-3.5 text-zinc-400" /></summary>
        <div className="mt-2 grid gap-3 md:grid-cols-2">
          {(["image_prompt", "video_prompt"] as const).map(key => (
            <label key={key} className="space-y-1">
              <span>{key === "image_prompt" ? "Opening image" : "Video action"}</span>
              <textarea rows={5} value={text[key] ?? scene[key] ?? ""} className={field + " leading-relaxed"}
                onChange={event => setText({ ...text, [key]: event.target.value })} />
            </label>
          ))}
        </div>
        <div className="mt-2 flex flex-wrap items-center gap-3">
          <AssistantPicker projectId={scene.project_id} disabled={pending} />
          <button type="button" disabled={dirty || briefDirty || !assistant}
            onClick={() => mutation.mutate("expand")} className={secondary}>
            <Wand2 className="size-3.5" />{pending && mutation.variables === "expand" ? "Writing…" : "Rewrite prompts with AI"}
          </button>
          <span className="text-zinc-400">{dirty || briefDirty ? "Save the brief and scene first." : assistant
            ? "Saves both prompts as new versions." : "Choose a planning assistant first."}</span>
        </div>
      </details>
    </fieldset>
    {mutation.error && <p role="alert" className="break-words text-red-300">{mutation.error.message}</p>}
    <div className="flex flex-wrap items-center gap-2 border-t border-white/10 pt-3">
      <button type="button" onClick={remove} disabled={locked} className="mr-auto flex items-center gap-1.5 py-1.5 text-zinc-400 hover:text-red-300 disabled:opacity-50">
        <Trash2 className="size-3.5" /> Delete scene
      </button>
      {mutation.isSuccess && !dirty && <span role="status" className="text-emerald-300">Saved</span>}
      {dirty && <button type="button" disabled={pending} className={secondary} onClick={() => { reset(); mutation.reset(); }}>Reset</button>}
      <button type="button" className={primary} onClick={onSave} disabled={locked || !dirty || !!timingProblem}>
        {pending && mutation.variables === "save" ? "Saving…" : needsTimingSave ? "Apply timing" : "Save scene"}
      </button>
    </div>
  </div>;
}
