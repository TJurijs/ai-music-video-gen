"use client";
import AssistantPicker, { useAssistant } from "@/components/studio/AssistantPicker";

import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CopyPlus, Film, Link2, Loader2, Plus, Trash2, Wand2, X } from "lucide-react";
import { api } from "@/lib/api";
import { useConfirm } from "@/components/ConfirmDialog";
import { isSceneBusy } from "@/lib/generationView";
import { stage } from "@/lib/studioWorkflow";
import { versionHref } from "@/lib/planVersions";
import { describeRoute, lengthLabel, modeLabel, routeRole, suggestedRoute } from "@/lib/modelComparison";
import type { Project, Song, Scene, VideoCapabilities } from "@/lib/types";
import { billableVideoSeconds, videoCapabilityRoutes, videoProviderLabel, videoRate } from "@/lib/videoModels";
import ModelsButton from "../ModelsButton";
import { VideoModelOptions } from "../ModelOptions";
import { fmtCost, mostCommon } from "./generate/shared";
import PlanCutList, { field, LengthField, primary, secondary } from "./PlanCutList";
import { hasSavedPrefix, nearestLength, seconds, timecode, timingOffset } from "./planTools";

type Panel = "ai" | "manual" | "version" | null;
type Mode = VideoCapabilities["mode"];
interface Props {
  project: Project; song?: Song; scenes: Scene[];
  onOpenScene?: (id: number) => void; onDirtyChange?: (dirty: boolean) => void;
  versions: { name: string }[];
  newVersionRequest: number;
  onBusyChange: (busy: boolean) => void;
  externalDrafts?: boolean;
  castDrafts?: boolean;
}
interface SavedTiming {
  outline?: {duration: number}[];
  video_model: string;
  resolution: string;
  preferred_length: number;
  audio_sync_enabled: boolean;
  video_reference_mode?: "frame" | "character";
  chain_scenes?: boolean;
  brief?: string;
}

function savedOutline(project: Project): SavedTiming | undefined {
  try {
    const saved = JSON.parse(project.scene_timing_plan_json || "null");
    if (Array.isArray(saved?.outline) && saved.outline.every((item: { duration: number }) => item?.duration > 0)) return saved;
  } catch { /* Older projects may have no stored outline. */ }
}

export default function StepPlanCell({ project, song, scenes: sourceScenes, onOpenScene, onDirtyChange, externalDrafts, castDrafts, versions, newVersionRequest, onBusyChange }: Props) {
  const confirm = useConfirm();
  const qc = useQueryClient();
  const catalog = useQuery({ queryKey: ["models"], queryFn: api.models.list });
  const models = catalog.data;
  const scenes = [...sourceScenes].sort((a, b) => a.order - b.order);
  const last = scenes.at(-1);
  const songDuration = song?.duration ?? 0;
  const ready = song?.status === "ready" && songDuration > 0;
  const [panel, setPanel] = useState<Panel>(scenes.length ? null : "ai");
  const [selected, setSelected] = useState<number | null>(null);
  const [editing, setEditing] = useState(false);
  const [editorBusy, setEditorBusy] = useState(false);
  const [versionName, setVersionName] = useState("");
  const [copyScenes, setCopyScenes] = useState(true);
  const [manualStart, setManualStart] = useState<string>();
  const [description, setDescription] = useState("");
  const [localBrief, setLocalBrief] = useState<string>();
  const savedBrief = project.story_seed ?? project.description ?? "";
  const brief = localBrief ?? savedBrief;
  const briefDirty = brief.trim() !== savedBrief.trim();
  const dirty = editing || briefDirty || !!description.trim();
  const unsavedBeforeCopy = dirty || externalDrafts || castDrafts;
  useEffect(() => { onDirtyChange?.(dirty); }, [dirty, onDirtyChange]);
  useEffect(() => () => onDirtyChange?.(false), [onDirtyChange]);

  const saved = savedOutline(project);
  const [timing, setTiming] = useState<"adaptive" | "fixed">(scenes.length ? project.scene_length_mode || "fixed" : "adaptive");
  const [video, setVideo] = useState<{ key: string; resolution: string; mode: Mode }>();
  const [target, setTarget] = useState<number>();
  const [linkCuts, setLinkCuts] = useState(saved?.chain_scenes ?? (scenes.length > 1 && scenes.slice(1).every(s => s.chain_from_prev)));
  const { modelId: llmId } = useAssistant(project.id);
  const videoKey = video?.key ?? (project.default_video_model || "happywan");
  const model = models?.video[videoKey];
  const routes = model ? videoCapabilityRoutes(model) : [];
  const previousMode = saved?.audio_sync_enabled || (!saved && last?.audio_sync_enabled)
    ? "audio" : (saved?.video_reference_mode ?? last?.video_reference_mode ?? "frame");
  const route = routes.find(r => r.mode === (video?.mode || previousMode)) ?? routes[0];
  const quality = video?.resolution ?? project.default_video_resolution ?? route?.resolutions[0] ?? "";
  const lengths = route?.durations ?? [];
  const savedLength = project.target_scene_duration ?? (Number(mostCommon(scenes.map(s => String(Math.round(s.audio_end - s.audio_start))))) || 8);
  const length = target ?? nearestLength(lengths, savedLength);
  const selectModel = (key: string, picked?: VideoCapabilities, resolution?: string) => {
    const selectedModel = models?.video[key];
    if (!selectedModel) return;
    const available = videoCapabilityRoutes(selectedModel);
    const next = picked ?? suggestedRoute(selectedModel, available, route?.mode);
    if (!next) return;
    const wanted = resolution || quality;
    setVideo({ key, mode: next.mode, resolution: next.resolutions.includes(wanted) ? wanted : next.resolutions[0] });
    setTarget(nearestLength(next.durations, length || 8));
    if (!next.firstFrame) setLinkCuts(false);
  };
  const chain = !!route?.firstFrame && linkCuts;
  const audio = route?.mode === "audio";
  const reference = route?.mode === "character" ? "character" : "frame";
  const validation = !models ? "Loading available models…"
    : !model || model.available === false ? model?.unavailable_reason || "Select an available video model."
    : !route ? "Choose a video model with connected inputs."
    : !route.aspects.includes(project.aspect_ratio) ? `Choose a model and inputs that support ${project.aspect_ratio}.`
    : !route.resolutions.includes(quality) ? "Select a supported resolution."
    : !lengths.includes(length) ? `Choose a supported clip length (${lengthLabel(lengths)}).` : "";
  const ai = panel === "ai";
  const manual = panel === "manual";
  const fixed = timing === "fixed";
  const start = manualStart ?? String(last?.audio_end ?? 0);
  const end = seconds(Number(start) + length);
  const offset = timingOffset(Number(start), last?.audio_end ?? 0);
  const plannedCount = length ? Math.ceil(songDuration / length) : 0;
  const tail = seconds(plannedCount * length - songDuration);
  const remaining = Math.ceil(songDuration - (manual ? Number(start) : 0));
  const fit = remaining > 0 ? lengths.find(n => n >= remaining) : undefined;
  const rate = model && route ? videoRate(model, quality, audio, reference === "character", length) : undefined;
  const imageFee = model?.input_image_price ?? 0;
  const clipPrice = route && rate != null && !validation
    ? rate * billableVideoSeconds(length, route) + (route.firstFrame ? imageFee : 0) : undefined;
  const refresh = () => qc.invalidateQueries({ queryKey: ["project", project.id] });
  const nextVersion = (id: number) => window.location.assign(versionHref(id, stage.plan, null));
  const createVersion = useMutation({
    mutationFn: () => api.projects.createPlanVersion(project.id, versionName.trim(), copyScenes),
    onSuccess: version => nextVersion(version.id),
  });
  const saveBrief = useMutation({
    mutationFn: () => api.projects.update(project.id, { story_seed: brief.trim() }),
    onSuccess: async () => { await refresh(); setLocalBrief(undefined); },
  });
  const addScene = useMutation({
    mutationFn: () => api.scenes.create({
      project_id: project.id, order: (last?.order ?? 0) + 1,
      audio_start: Number(start), audio_end: end, description: description.trim(),
      video_model: videoKey, resolution: quality, audio_sync_enabled: audio,
      video_reference_mode: reference, chain_from_prev: chain && !!last,
    }),
    onSuccess: async scene => {
      await refresh();
      setDescription(""); setManualStart(undefined); setPanel(null);
      showCut(scene.id);
    },
  });
  const clearAll = useMutation({
    mutationFn: () => api.scenes.deleteAll(project.id),
    onSuccess: () => { setSelected(null); setPanel("ai"); },
    onSettled: refresh,
  });

  // One request per batch. A lost response can still be billed, so only resume
  // from a freshly read, matching prefix after an explicit user action.
  const [running, setRunning] = useState(false);
  const [stopping, setStopping] = useState(false);
  const [progress, setProgress] = useState<{ saved: number; total: number }>();
  const [error, setError] = useState<string>();
  const active = useRef(false);
  const stop = useRef(false);
  useEffect(() => () => { stop.current = true; }, []);
  const planning = running || !!project.scene_plan_claim;
  useEffect(() => {
    if (!planning) return;
    const poll = setInterval(() => qc.invalidateQueries({ queryKey: ["project", project.id] }), 2000);
    return () => clearInterval(poll);
  }, [qc, project.id, planning]);

  const busy = planning || saveBrief.isPending || clearAll.isPending || createVersion.isPending || addScene.isPending || editorBusy;
  useEffect(() => { onBusyChange(busy); }, [busy, onBusyChange]);
  useEffect(() => () => onBusyChange(false), [onBusyChange]);
  const inFlight = scenes.some(isSceneBusy);
  const blockWrite = busy || inFlight || !!externalDrafts || editing;
  const canPlan = ready && !!llmId && !blockWrite && !validation;
  const savedFixed = project.scene_length_mode === "fixed" && !!project.target_scene_duration && !!project.scene_plan_token;
  const savedLengths = saved?.outline?.map(item => item.duration)
    ?? (savedFixed && savedLength > 0 ? Array.from({ length: Math.ceil(songDuration / savedLength) }, () => savedLength) : []);
  const resumable = hasSavedPrefix(scenes, savedLengths);
  const samePlan = !briefDirty && timing === project.scene_length_mode && length === savedLength
    && videoKey === project.default_video_model && quality === project.default_video_resolution
    && (!saved || (saved.video_model === videoKey && saved.resolution === quality && audio === saved.audio_sync_enabled
      && (saved.chain_scenes ?? false) === chain && (saved.video_reference_mode ?? "frame") === reference
      && (saved.brief || "") === brief.trim()));

  const runPlan = async (single: boolean, startFrom = 0) => {
    if (active.current || !canPlan || !song) return;
    if (!startFrom && scenes.length && !await confirm({
      title: single ? "Replace the plan with just scene 1?" : "Replace this version’s scenes?",
      message: `After the first successful batch, this removes all ${scenes.length} scenes and their images, videos and prompt history from this version. This cannot be undone. To keep the current work, create a new version first.`,
      confirmLabel: single ? "Replace with scene 1" : "Replace plan", destructive: true,
    })) return;
    if (active.current) return;
    active.current = true;
    stop.current = false;
    setStopping(false); setError(undefined); setProgress(undefined); setRunning(true);
    let cursor = startFrom;
    try {
      const token = (startFrom && project.scene_plan_token) || crypto.randomUUID();
      while (!stop.current) {
        const data = await api.scenes.generateBatch({
          project_id: project.id, song_id: song.id, plan_token: token,
          video_model: videoKey, resolution: quality, timing_mode: timing,
          audio_sync_enabled: audio, video_reference_mode: reference, chain_scenes: chain,
          target_scene_duration: length, llm_model: llmId, story_seed: brief.trim(),
          start_index: cursor, batch_size: single ? 1 : 3,
        });
        setProgress({ saved: data.scenes_so_far, total: data.total_planned });
        await refresh();
        if (single || !data.has_more || data.next_start_index == null) break;
        if (data.next_start_index <= cursor) throw new Error("No new scenes were saved.");
        cursor = data.next_start_index;
      }
      setPanel(null); setLocalBrief(undefined);
    } catch (e) {
      setError(`Planning paused at scene ${cursor + 1}. ${e instanceof Error ? e.message : "The request failed."}`);
      await refresh();
    } finally {
      active.current = false;
      setRunning(false);
    }
  };

  function showCut(id: number) {
    setSelected(id);
    requestAnimationFrame(() => document.getElementById(`plan-cut-${id}`)?.scrollIntoView({ block: "nearest" }));
  }
  const chooseCut = async (id: number) => {
    if (editorBusy) return;
    if (editing && !await confirm({
      title: "Discard unsaved scene edits?", message: "Your changes to this scene will be lost.", confirmLabel: "Discard edits", destructive: true,
    })) return;
    if (id === selected) setSelected(null);
    else showCut(id);
  };
  const togglePanel = (next: Panel) => {
    if (panel === next) { setPanel(null); return; }
    if (next === "version") {
      let number = versions.length + 1;
      while (versions.some(item => item.name.toLowerCase() === `v${number}`)) number++;
      setVersionName(`V${number}`); setCopyScenes(!!scenes.length); createVersion.reset();
    }
    setPanel(next);
  };
  const openedVersionRequest = useRef(0);
  useEffect(() => {
    if (newVersionRequest === openedVersionRequest.current) return;
    openedVersionRequest.current = newVersionRequest;
    if (panel !== "version") togglePanel("version");
  }, [newVersionRequest]);
  const clear = async () => {
    if (await confirm({
      title: "Clear this version?", destructive: true, confirmLabel: "Delete all scenes",
      message: "Permanently remove every scene, its saved media and prompt history from this version. The song and cast will stay.",
    })) clearAll.mutate();
  };

  return <div className="space-y-5">
    <section aria-label="Plan tools" className="studio-panel">
      <div className="flex flex-wrap items-center gap-2 p-3">
        <button type="button" className={secondary} disabled={busy || !ready} aria-expanded={panel === "version"} onClick={() => togglePanel("version")}>
          <CopyPlus className="size-3.5" />New version
        </button>
        <span className="hidden flex-1 sm:block" />
        <button type="button" className="studio-button aria-expanded:border-accent/50 aria-expanded:bg-accent/10 aria-expanded:text-accent" disabled={busy || !ready} aria-expanded={ai} onClick={() => togglePanel("ai")}>
          <Wand2 className="size-3.5" />{scenes.length ? "Brief & AI planner" : "Plan with AI"}{briefDirty && " •"}
        </button>
        <button type="button" className="studio-button aria-expanded:border-accent/50 aria-expanded:bg-accent/10 aria-expanded:text-accent" disabled={busy || !ready} aria-expanded={manual} onClick={() => togglePanel("manual")}>
          <Plus className="size-4" />Add scene{description.trim() && " •"}
        </button>
      </div>
      {panel === "version" && <form className="space-y-3 border-t border-white/10 p-4 text-xs text-zinc-300" onSubmit={e => {
        e.preventDefault();
        if (versionName.trim() && !busy && !unsavedBeforeCopy) createVersion.mutate();
      }}>
        <div className="flex flex-wrap items-end gap-3">
          <label className="min-w-[140px] flex-1 space-y-1.5"><span>Version name</span>
            <input maxLength={80} required className={field} disabled={busy} value={versionName} onChange={e => setVersionName(e.target.value)} />
          </label>
          <label className="min-w-0 flex-[2_1_260px] space-y-1.5"><span>Include</span>
            <select className={field} disabled={busy} value={copyScenes ? "copy" : "empty"} onChange={e => setCopyScenes(e.target.value === "copy")}>
              {scenes.length > 0 && <option value="copy">Song, cast, cuts, prompts and frames</option>}
              <option value="empty">Song and cast · start a new plan</option>
            </select>
          </label>
          <button type="button" className={secondary} disabled={busy} onClick={() => setPanel(null)}>Cancel</button>
          <button type="submit" className={primary} disabled={busy || !versionName.trim() || unsavedBeforeCopy}>
            {createVersion.isPending ? "Creating…" : "Create version"}
          </button>
        </div>
        <p className="text-zinc-400">Both options keep the saved brief, style and active portraits. Rendered videos, extra references and history stay in this version.</p>
        {unsavedBeforeCopy && <p className="text-amber-300">Save or reset your drafts before creating another version.</p>}
        {createVersion.error && <p role="alert" className="text-red-300">{createVersion.error.message}</p>}
      </form>}

      {(ai || manual) && ready && <div className="space-y-4 border-t border-white/10 p-4 text-xs text-zinc-300 sm:p-5">
        {ai && <div className="grid gap-4 lg:grid-cols-[minmax(0,2fr)_minmax(260px,1fr)]">
          <div className="min-w-0">
            <div className="mb-1.5 flex flex-wrap items-baseline justify-between gap-1">
              <label className="text-[13px] font-medium text-zinc-100" htmlFor="plan-brief">Creative brief</label>
              <button type="button" className="text-accent hover:underline disabled:no-underline disabled:text-zinc-400"
                disabled={!briefDirty || busy} onClick={() => saveBrief.mutate()}>
                {saveBrief.isPending ? "Saving…" : briefDirty ? "Save brief" : savedBrief ? "Saved" : "Optional"}
              </button>
            </div>
            <textarea id="plan-brief" rows={4} disabled={busy} className={field + " leading-relaxed"}
              placeholder="Describe the story and how it ends. Name any characters you already know, or let the plan establish them. You can add portraits next."
              value={brief} onChange={event => setLocalBrief(event.target.value)} />
            {saveBrief.error && <p role="alert" className="mt-1 text-red-300">{saveBrief.error.message}</p>}
          </div>
          <AssistantPicker projectId={project.id} planning disabled={busy} />
        </div>}

        <div className={ai ? "border-t border-white/10 pt-4" : ""}>
          <div className="grid items-end gap-3 sm:grid-cols-2 lg:grid-cols-[minmax(0,1.4fr)_minmax(0,1fr)_minmax(110px,0.5fr)_minmax(0,1fr)]">
            <div className="min-w-0">
              <div className="mb-1.5 flex items-center justify-between gap-2">
                <label htmlFor="planning-video" className="text-[13px] font-medium text-zinc-100">Video model</label>
                <ModelsButton modelsKind="video" project={project} scenes={scenes} onPickVideo={selectModel} compact disabled={busy} />
              </div>
              <select id="planning-video" aria-label="Video model for planning" value={videoKey} disabled={busy} className={field}
                onChange={event => selectModel(event.target.value)}>
                <VideoModelOptions models={models} selected={videoKey} />
              </select>
            </div>
            <label className="min-w-0 space-y-1.5">
              <span>Video inputs</span>
              <select className={field} disabled={busy || routes.length < 2}
                value={route?.mode ?? ""} onChange={event => selectModel(videoKey, routes.find(item => item.mode === event.target.value))}>
                {routes.map(item => <option key={item.mode} value={item.mode}>{modeLabel(item)}</option>)}
              </select>
            </label>
            <label className="min-w-0 space-y-1.5"><span>Resolution</span>
              <select aria-label="Planning video quality" className={field} disabled={busy}
                value={quality} onChange={event => selectModel(videoKey, route, event.target.value)}>
                {!route?.resolutions.includes(quality) && <option value={quality} disabled>{quality} · unavailable</option>}
                {route?.resolutions.map(value => <option key={value}>{value}</option>)}
              </select>
            </label>
            <label className="min-w-0 space-y-1.5"><span>{manual ? "Opening" : "Between scenes"}</span>
              <select className={field} value={chain && (!manual || last) ? "chain" : "cut"}
                disabled={busy || !route?.firstFrame || (manual && !last)}
                onChange={event => setLinkCuts(event.target.value === "chain")}>
                <option value="cut">{route && !route.firstFrame ? "Independent references" : manual ? route?.frameAnchoring === "guided" ? "Own opening guide" : "Own first frame" : "Independent shots"}</option>
                <option value="chain">{manual ? "Previous final frame" : "Chain from previous"}</option>
              </select>
            </label>
          </div>
          {route && <div className="mt-2.5 space-y-1 text-xs leading-relaxed text-zinc-400">
            <p><span className="font-medium text-zinc-200">{videoProviderLabel(route.provider)}</span> · {model && routeRole(model,route) && routeRole(model,route) + " · "}{describeRoute(route)} · {lengthLabel(lengths)}
              {!route.audioReference && " · Song added at export"}
              {route.mode === "character" && " · Attach images or name cast with portraits in each prompt."}
            </p>
            {chain && (!manual || last) && <p className="flex items-start gap-1.5 text-amber-200">
              <Link2 className="mt-0.5 size-3.5 shrink-0" />
              {route.frameAnchoring === "guided" ? "The previous ending guides the opening composition." : "Each linked clip starts from the previous video’s final frame."} Render linked scenes in order.
            </p>}
          </div>}
        </div>

        <div className="grid items-end gap-3 sm:grid-cols-2 lg:grid-cols-[minmax(190px,1fr)_minmax(120px,0.55fr)_minmax(0,2.4fr)]">
          {ai ? <label className="min-w-0 space-y-1.5"><span>Split the song</span>
            <select aria-label="Scene timing mode" className={field} value={timing} disabled={busy}
              onChange={event => setTiming(event.target.value as "fixed" | "adaptive")}>
              <option value="adaptive">Follow music & lyrics</option>
              <option value="fixed">Fixed length</option>
            </select>
          </label> : <label className="min-w-0 space-y-1.5"><span>Song start (s)</span>
            <input type="number" step="any" min={0} value={start} disabled={busy} className={field}
              onChange={event => setManualStart(event.target.value)} />
          </label>}
          <fieldset className="min-w-0" disabled={busy}>
            <label className="space-y-1.5"><span>{manual || fixed ? "Clip length (s)" : "Target length (s)"}</span>
              <LengthField lengths={lengths} value={length} onChange={setTarget} label="Planned scene length" />
            </label>
          </fieldset>
          <div className="space-y-1 sm:col-span-2 lg:col-span-1">
            {manual && offset && last && <button type="button" className="text-accent hover:underline" disabled={busy}
              onClick={() => setManualStart(undefined)}>Start after scene {last.order}</button>}
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
              {!!length && <span className="font-medium tabular-nums text-zinc-100">
                {manual ? `Scene ${(last?.order ?? 0) + 1} · ${timecode(Number(start))}–${timecode(end)}`
                  : `${fixed ? "" : "About "}${plannedCount} ${plannedCount === 1 ? "scene" : "scenes"} · ${timecode(songDuration)} song`}
              </span>}
              {fit && (length !== fit || (!fixed && ai)) && <button type="button" className="text-accent hover:underline" disabled={busy}
                onClick={() => { setTarget(fit); if (ai) setTiming("fixed"); }}>
                {manual && last ? "Fit remaining song" : "One continuous take"} · {fit}s
              </button>}
            </div>
            <p className="leading-relaxed text-zinc-400">
              {manual ? (offset ? `${offset} from the previous cut.` : "Enter a description now or write prompts later.")
                : fixed ? `Each clip renders at ${length}s.${tail > 0 ? " Export trims the last " + tail + "s." : ""}`
                : "Cuts can vary with lyrics, musical sections and action within the model’s supported lengths."}
            </p>
          </div>
        </div>
        {manual && <label className="block space-y-1.5"><span>Scene description · optional</span>
          <textarea rows={2} className={field} placeholder="What should happen in this shot?" disabled={busy}
            value={description} onChange={event => setDescription(event.target.value)} />
        </label>}
        {catalog.error && <p role="alert" className="text-red-300">Couldn’t load models. <button className="underline" onClick={() => catalog.refetch()}>Retry</button></p>}
        {model?.accepts_video_prompt === false && <p className="text-amber-200">{model.audio_note}</p>}
        {validation && !catalog.error && <p role="status" className="text-amber-300">{validation}</p>}
        {manual && (!start || Number(start) < 0 || Number(start) >= songDuration) && <p className="text-amber-300">
          Choose a start within the song. For an alternate take, use an earlier start or create a new version.
        </p>}
        {manual && !!offset && !!last && <p className="text-amber-300">
          {Number(start) < last.audio_end ? "This overlap creates an alternate take." : "This leaves part of the song uncovered."} A continuous export needs consecutive cuts.
        </p>}
        {clipPrice != null && <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-zinc-400">
          <Film className="size-3.5" />
          <span>Estimated video cost</span>
          <span className="text-zinc-200">{fmtCost(clipPrice)} per {length}s clip</span>
          {!manual && fixed && plannedCount > 1 && <span>· {fmtCost(clipPrice * plannedCount)} for {plannedCount} clips</span>}
          {imageFee > 0 && <span>· {fmtCost(imageFee)} per {route?.firstFrame ? "additional " : ""}input image</span>}
          {!!route?.minimumBillableSeconds && <span className="text-amber-300">· {route.minimumBillableSeconds}s minimum billing per clip</span>}
        </div>}
        {(editing || externalDrafts || inFlight) && <p className="text-amber-300">
          {inFlight ? "Wait for generation to finish." : "Save or reset open scene or default edits before changing the plan."}
        </p>}

        {ai && !planning && <div className="flex flex-wrap items-center justify-end gap-2 border-t border-white/10 pt-4">
          <p className="mr-auto max-w-xl flex-[1_1_260px] leading-relaxed text-zinc-400">
            {last ? <>Replanning replaces this version’s scenes and media. <button type="button" className="text-accent hover:underline" disabled={busy}
              onClick={() => togglePanel("version")}>Create a version</button> to keep the current cut.</>
              : "Planning saves your brief and sets the video model and quality as defaults. Adjust each shot in Generate."}
          </p>
          <button type="button" className={secondary} disabled={!canPlan} onClick={() => runPlan(true)}>
            {last ? "Replace with scene 1 only" : "Plan scene 1 only"}
          </button>
          <button type="button" className={last ? secondary : primary} disabled={!canPlan} onClick={() => runPlan(false)}>
            <Wand2 className="size-3.5" />{last ? "Replace plan" : "Plan full song"}
          </button>
        </div>}
        {manual && <div className="flex flex-wrap items-center justify-end gap-3 border-t border-white/10 pt-4">
          <span className="mr-auto text-zinc-400">Creates one editable scene without an AI call.</span>
          <button type="button" className={secondary} disabled={busy} onClick={() => { setDescription(""); setManualStart(undefined); setPanel(null); }}>Cancel</button>
          <button type="button" className={primary} onClick={() => addScene.mutate()}
            disabled={blockWrite || !!validation || !start || Number(start) < 0 || Number(start) >= songDuration}>
            <Plus className="size-3.5" />{addScene.isPending ? "Adding…" : `Add scene ${(last?.order ?? 0) + 1}`}
          </button>
        </div>}
        {manual && addScene.error && <p role="alert" className="text-red-300">{addScene.error.message}</p>}
      </div>}
    </section>
    {!ready && <p className="text-sm text-zinc-400">Add and analyze a song to plan new scenes.</p>}
    {planning && <div role="status" className="studio-panel space-y-2 p-4 text-xs">
      <div className="flex flex-wrap items-center gap-2"><Loader2 className="size-3.5 animate-spin text-accent" />
        {progress && running ? `Planned ${progress.saved} of ${progress.total} scenes` : "Planning scenes…"}
        {running && <button type="button" onClick={() => { stop.current = true; setStopping(true); }} disabled={stopping} className="ml-auto text-zinc-300 hover:text-accent">
          {stopping ? "Stopping after this batch…" : "Stop after current batch"}
        </button>}
      </div>
      {running && progress && <progress className="h-1 w-full" value={progress.saved} max={progress.total} />}
    </div>}
    {error && <div role="alert" className="flex gap-2 rounded-lg border border-red-400/20 bg-red-400/5 p-3 text-xs text-red-300">
      <div className="min-w-0 flex-1 break-words">{error.slice(0, 600)}
        <p className="mt-1 text-zinc-300">A disconnected request may still finish. Review saved scenes before planning again.</p>
      </div>
      <button type="button" aria-label="Dismiss planning error" onClick={() => setError(undefined)}><X className="size-4" /></button>
    </div>}
    {!planning && resumable && <div className="studio-panel flex flex-wrap items-center gap-2 p-3 text-xs text-zinc-300">
      <span className="mr-auto">{savedLengths.length - scenes.length} scenes left to plan. {samePlan
        ? "Continue with the current cuts and prompts."
        : "Restore the original planning settings and brief to continue."}</span>
      <button type="button" disabled={!canPlan || !samePlan} onClick={() => runPlan(true, scenes.length)} className={secondary}>Plan next scene</button>
      <button type="button" disabled={!canPlan || !samePlan} onClick={() => runPlan(false, scenes.length)} className={primary}>Continue plan</button>
    </div>}
    {last && <>
      <PlanCutList scenes={scenes} songDuration={songDuration} models={models} selected={selected}
        onSelect={chooseCut} onOpenScene={onOpenScene && (id => {
          if (!editorBusy && !editing) onOpenScene(id);
          else if (selected) showCut(selected);
        })}
        disabled={planning || createVersion.isPending || addScene.isPending || clearAll.isPending || !!externalDrafts}
        onEdited={setEditing} onBusy={setEditorBusy} refresh={refresh} assistant={llmId} briefDirty={briefDirty} />
      <div className="flex flex-wrap items-center justify-between gap-3 text-xs text-zinc-400">
        <p>{editing ? "Save or reset this scene before opening it in Generate." : "Select a scene to edit timing and prompts. Open it in Generate to set frames and references."}</p>
        <button type="button" className="flex items-center gap-1.5 hover:text-red-300 disabled:opacity-50" onClick={clear} disabled={blockWrite}>
          <Trash2 className="size-3.5" />Clear all scenes
        </button>
      </div>
    </>}
    {clearAll.error && <p role="alert" className="text-xs text-red-300">{clearAll.error.message}</p>}
  </div>;
}
