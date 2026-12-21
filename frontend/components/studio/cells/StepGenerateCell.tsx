"use client";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { Loader2, Image as ImageIcon, Video, RefreshCw, Search, ChevronDown, Link2, CheckCircle2, AlertCircle, Layers, Circle, ChevronLeft, ChevronRight } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api } from "@/lib/api";
import { useConfirm } from "@/components/ConfirmDialog";
import type { Project, Scene, GenerationJob, ProjectCosts, GenerationPhase } from "@/lib/types";
import { generationView, type SceneFilter } from "@/lib/generationView";
import { positionInScene, sceneAtPosition, songPosition } from "@/lib/planVersions";
import SceneGenRow from "./generate/SceneGenRow";
import { fmt, fmtCost } from "./generate/shared";

type BulkRequest = { phase: GenerationPhase; sceneIds: number[]; force?: boolean; title: string; confirmLabel: string };

export default function StepGenerateCell({ project, scenes, jobs, costs, onDirtyChange, targetScene, active }: {
  project: Project; scenes: Scene[]; jobs: GenerationJob[]; costs?: ProjectCosts;
  active: boolean;
  targetScene?: { id: number };
  onDirtyChange?: (dirty: boolean) => void;
}) {
  const qc = useQueryClient();
  const confirm = useConfirm();
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [checking, setChecking] = useState(false);
  const [selection, setSelection] = useState<number | null>(() =>
    typeof window === "undefined" ? null : sceneAtPosition(scenes, songPosition(window.location.search))
  );
  const [showBatch, setShowBatch] = useState(false);
  const [filter, setFilter] = useState<SceneFilter>("all");
  const [search, setSearch] = useState("");
  useEffect(() => {
    if (!targetScene) return;
    setSelection(targetScene.id);
    setFilter("all"); setSearch("");
  }, [targetScene]);
  const [dirtySceneIds, setDirtySceneIds] = useState<Set<number>>(() => new Set());
  useEffect(() => { onDirtyChange?.(dirtySceneIds.size > 0); }, [dirtySceneIds.size, onDirtyChange]);
  useEffect(() => () => onDirtyChange?.(false), [onDirtyChange]);
  useEffect(() => {
    if (!dirtySceneIds.size) return;
    const warn = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = ""; };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirtySceneIds.size]);
  const trackSettingsDirty = useCallback((sceneId: number, dirty: boolean) => {
    setDirtySceneIds((previous) => {
      if (previous.has(sceneId) === dirty) return previous;
      const next = new Set(previous);
      if (dirty) next.add(sceneId); else next.delete(sceneId);
      return next;
    });
  }, []);
  const submissionLock = useRef(false);
  const refresh = () => Promise.all([
    qc.invalidateQueries({ queryKey: ["project", project.id] }),
    qc.invalidateQueries({ queryKey: ["jobs", project.id] }),
  ]);
  const { data: models, error: modelsError, refetch: refreshModels } = useQuery({ queryKey: ["models"], queryFn: api.models.list });
  const view = useMemo(() => generationView({ ...project, scenes }, models, jobs), [project, scenes, models, jobs]);
  const generateBatch = useMutation({
    mutationFn: ({ phase, sceneIds, force }: BulkRequest) => api.generation.generateBatch(project.id, sceneIds, !!force, phase),
    onSettled: refresh,
  });

  const runBulk = async (request: BulkRequest) => {
    if (submissionLock.current || dirtySceneIds.size || !request.sceneIds.length) return;
    submissionLock.current = true;
    setError(null);
    setNotice(null);
    setChecking(true);
    try {
      const report = await api.generation.preflight(project.id, request.phase, request.sceneIds, !!request.force);
      const blocked = report.scenes.filter((scene) => !scene.ready);
      if (blocked.length) {
        setError(blocked.map((scene) => `Scene #${scene.scene_order}: ${scene.errors.join("; ")}`).join("\n"));
        return;
      }
      if (!report.scene_count) { setNotice("No scenes currently need this operation."); return; }
      const resumeCount = report.scenes.filter((scene) => scene.resuming).length;
      const warnings = Array.from(new Set(report.scenes.flatMap((scene) => scene.warnings)));
      const ok = await confirm({
        title: request.title,
        message: [
          `${report.scene_count} scene${report.scene_count === 1 ? "" : "s"} passed the readiness check.`,
          report.scenes.every(scene => scene.provider === "codex") ? null :
            `Estimated new API cost: ${fmtCost(report.estimated_cost)}.`,
          resumeCount ? `${resumeCount} existing provider job${resumeCount === 1 ? "" : "s"} will resume without submitting a new render.` : null,
          warnings.length ? `Notes:\n• ${warnings.slice(0, 4).join("\n• ")}` : null,
          "Existing successful variants stay in history.",
        ].filter(Boolean).join("\n\n"),
        confirmLabel: request.confirmLabel,
        destructive: !!request.force && request.phase === "all",
      });
      if (ok) {
        await generateBatch.mutateAsync(request);
        setNotice(`${report.scene_count} scene${report.scene_count === 1 ? "" : "s"} submitted. Progress updates automatically below.`);
      }
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not prepare generation.");
      await refresh();
    } finally {
      submissionLock.current = false;
      setChecking(false);
    }
  };



  const done = view.complete.length;
  const hasTakes = done + view.updated.length > 0;
  const running = view.running.length;
  const busy = checking || generateBatch.isPending || !models;
  const bulkBusy = busy || dirtySceneIds.size > 0;
  const filtered = filter === "all" ? view.scenes : view[filter];
  const shownScenes = filtered.filter(scene => {
    const term = search.trim().toLowerCase();
    if (/^#?\d+$/.test(term)) return scene.order === Number(term.replace("#",""));
    return [scene.description, scene.lyrics_segment, scene.video_model, models?.video[scene.video_model]?.name].join(" ").toLowerCase().includes(term);
  });
  const selected = shownScenes.find(s=>s.id===selection) || shownScenes.find(s=>!view.complete.includes(s)) || shownScenes[0];
  useEffect(() => {
    if (!active || !selected) return;
    const url = new URL(window.location.href);
    const at = positionInScene(selected, songPosition(url.search));
    if (url.searchParams.get("at") === String(at)) return;
    url.searchParams.set("at", String(at));
    window.history.replaceState(window.history.state, "", url);
  }, [active, selected]);
  useEffect(() => {
    // Stay on the shot that just finished so its new result can be reviewed.
    if (selected && selection === null && !targetScene) setSelection(selected.id);
  }, [selected, selection, targetScene]);
  const currentIndex = shownScenes.indexOf(selected);
  const choose = (id: number, clear = false) => {
    if (clear) { setFilter("all"); setSearch(""); }
    setSelection(id);
    window.scrollTo({top:0});
  };
  const navRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const active = navRef.current?.querySelector<HTMLButtonElement>('[aria-current="true"]');
    if (!active || !active.offsetWidth || !navRef.current) return;
    const rect = active.getBoundingClientRect();
    const box = navRef.current.getBoundingClientRect();
    if (rect.left < box.left || rect.right > box.right) navRef.current.scrollLeft += rect.left-box.left;
    if (rect.top < box.top || rect.bottom > box.bottom) navRef.current.scrollTop += rect.top-box.top;
  }, [selected?.id, targetScene]);
  if (!scenes.length) return <p className="pt-4 text-sm text-zinc-400">Create a scene plan to start generating.</p>;
  const filters: { key: SceneFilter; label: string; count: number }[] = [
    { key: "all", label: "All scenes", count: scenes.length },
    { key: "attention", label: "Needs attention", count: view.attention.length },
    { key: "running", label: "In progress", count: running },
    { key: "stills", label: "Needs a still", count: view.stills.length },
    { key: "videos", label: "Ready for video", count: view.videos.length },
    { key: "updated", label: "Updated", count: view.updated.length },
    { key: "complete", label: "Complete", count: done },
  ];

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-3">
        <div className="flex min-w-[8rem] flex-1 items-center gap-3">
          <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-surface-3" role="progressbar" aria-label="Completed scene videos" aria-valuemin={0} aria-valuemax={scenes.length} aria-valuenow={done}>
            <div className="h-full bg-emerald-400 transition-all" style={{width: done / scenes.length * 100 + "%"}} />
          </div>
          {running>0 && <span className="flex shrink-0 items-center gap-1.5 text-xs text-accent"><Loader2 className="h-3 w-3 animate-spin"/>{running} running</span>}
          {!!view.updated.length && <button className="flex shrink-0 items-center gap-1.5 text-xs text-sky-300" aria-pressed={filter === "updated"} onClick={()=>{setFilter(filter === "updated" ? "all" : "updated");setSearch("");}}>
            <RefreshCw className="h-3.5 w-3.5"/>{view.updated.length} updated
          </button>}
          {!!view.attention.length && <button className="flex items-center gap-1.5 text-xs text-amber-300" onClick={()=>{setFilter("attention");setSearch("");}}><AlertCircle className="h-3.5 w-3.5"/>{view.attention.length} need review</button>}
        </div>
        <button className="studio-button" aria-expanded={showBatch} onClick={()=>setShowBatch(!showBatch)}><Layers className="h-3.5 w-3.5"/>Batch actions<ChevronDown className={`h-3.5 w-3.5 ${showBatch?"rotate-180":""}`}/></button>
      </div>
      {showBatch && <div className="studio-panel space-y-3 p-4">
        <p className="text-[13px] text-zinc-300">Batch actions cover the whole plan, including hidden scenes. Review costs before submission. Linked scenes wait for the previous video.</p>
        <div className="flex flex-wrap gap-2">
          <button onClick={()=>runBulk({phase:"image",sceneIds:view.stills.map(s=>s.id),title:"Generate missing stills",confirmLabel:"Generate stills"})} disabled={bulkBusy || !view.stills.length} className="studio-button">
            <ImageIcon className="h-4 w-4"/>{view.stills.length ? "Generate missing stills · " + view.stills.length : "No missing stills"}
          </button>
          {!!view.updated.length && <button onClick={()=>runBulk({
            phase:"video", force:true, sceneIds:view.updated.map(s=>s.id),
            title:"Regenerate updated scenes " + view.updated.map(s=>s.order).join(", ") + "?",
            confirmLabel:"Regenerate updated videos",
          })} disabled={bulkBusy || running > 0} className="studio-button">
            <RefreshCw className="h-4 w-4"/>Regenerate updated videos · {view.updated.length}
          </button>}
          <button onClick={()=>runBulk({phase:"video",sceneIds:view.videos.map(s=>s.id),title:"Generate ready videos",confirmLabel:"Start videos"})} disabled={bulkBusy || !view.videos.length} className="studio-primary">
            <Video className="h-4 w-4"/>{view.videos.length ? "Generate ready videos · " + view.videos.length : done===scenes.length ? "Videos complete" : "No videos ready"}
          </button>
        </div>
      {(scenes.some((scene) => scene.reference_image_url) || hasTakes) && <details className="text-xs text-zinc-500">
        <summary className="cursor-pointer py-1">Regenerate existing work</summary>
        <p className="my-2">Creates new variants with a new provider cost. Review the estimate before confirming.</p>
        <div className="flex flex-wrap gap-2">
          <button disabled={bulkBusy || running > 0} onClick={() => runBulk({ phase: "image", sceneIds: scenes.map((scene) => scene.id), force: true, title: "Regenerate all stills", confirmLabel: "Regenerate stills" })} className="flex items-center gap-1.5 rounded-lg border border-white/10 bg-surface-2 px-3 py-2 text-zinc-300 hover:bg-surface-3 disabled:opacity-40"><RefreshCw className="h-3 w-3" />Regenerate all stills</button>
          {hasTakes && <button disabled={bulkBusy || running > 0} onClick={() => runBulk({ phase: "all", sceneIds: scenes.map((scene) => scene.id), force: true, title: "Regenerate every scene", confirmLabel: "Regenerate everything" })} className="rounded-lg border border-white/10 bg-surface-2 px-3 py-2 text-zinc-300 hover:bg-surface-3 disabled:opacity-40">Regenerate all stills & videos</button>}
        </div>
      </details>}
      </div>}
      {checking && <p role="status" className="flex items-center gap-2 text-xs text-zinc-400"><Loader2 className="h-3 w-3 animate-spin" />Checking scenes, estimating cost and preparing your request…</p>}
      {dirtySceneIds.size > 0 && <p role="status" className="text-xs text-amber-300">Save or cancel the settings on {dirtySceneIds.size} scene{dirtySceneIds.size === 1 ? "" : "s"} before starting batch generation. {Array.from(dirtySceneIds).map(id=><button key={id} onClick={()=>choose(id,true)} className="ml-2 underline">Scene {view.scenes.find(s=>s.id===id)?.order}</button>)}</p>}
      {notice && <p role="status" className="rounded-lg border border-emerald-800/40 bg-emerald-900/10 px-3 py-2 text-xs text-emerald-300">{notice}</p>}
      {modelsError && <div role="alert" className="flex items-center justify-between gap-2 rounded-lg border border-amber-800/40 p-3 text-xs text-amber-300"><span>Models could not be loaded. Generation is paused until they are available.</span><button onClick={() => refreshModels()} className="underline shrink-0">Try again</button></div>}

      {error && <div role="alert" className="flex items-start justify-between gap-3 whitespace-pre-line rounded-lg border border-red-800/40 bg-red-900/20 px-3 py-2 text-xs text-red-300"><span>{error}</span><button onClick={() => setError(null)} aria-label="Dismiss generation error" className="shrink-0 px-1 text-red-300">×</button></div>}

      <div className="grid min-w-0 items-start gap-4 lg:grid-cols-[minmax(225px,21%)_minmax(0,1fr)]">
        <aside className="studio-panel min-w-0 overflow-hidden lg:sticky lg:top-32" aria-label="Scene navigator">
          <div className="space-y-2 border-b border-white/10 p-3">
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-semibold">Scenes <span className="ml-1 text-xs font-normal text-zinc-400">{shownScenes.length}/{scenes.length}</span></h3>
              <div className="flex gap-1">
                <button aria-label="Previous scene" className="rounded border border-white/10 p-1.5 hover:bg-white/10 disabled:opacity-30" disabled={currentIndex<=0} onClick={()=>choose(shownScenes[currentIndex-1].id)}><ChevronLeft className="h-3.5 w-3.5"/></button>
                <button aria-label="Next scene" className="rounded border border-white/10 p-1.5 hover:bg-white/10 disabled:opacity-30" disabled={currentIndex<0 || currentIndex>=shownScenes.length-1} onClick={()=>choose(shownScenes[currentIndex+1].id)}><ChevronRight className="h-3.5 w-3.5"/></button>
              </div>
            </div>
            <div className="flex gap-2 lg:flex-col">
              <label className="relative min-w-0 flex-1"><Search className="absolute left-2.5 top-2.5 h-4 w-4 text-zinc-500" /><input value={search} onChange={event=>setSearch(event.target.value)} aria-label="Find a scene" placeholder="Search scenes" className="studio-input !pl-8" /></label>
              <select aria-label="Filter scenes" className="studio-input !w-[48%] lg:!w-full" value={filter} onChange={event=>setFilter(event.target.value as SceneFilter)}>
                {filters.map(item=><option key={item.key} value={item.key}>{item.label} · {item.count}</option>)}
              </select>
            </div>
            {(!!search || filter!=="all") && <button className="text-xs text-accent" onClick={()=>{setFilter("all");setSearch("");}}>Clear filters</button>}
          </div>
          <div className="flex gap-1 overflow-x-auto p-1.5 lg:max-h-[max(200px,calc(100dvh-310px))] lg:flex-col lg:overflow-y-auto" ref={navRef}>
            {shownScenes.map(scene=>{
              const source = scene.chain_from_prev ? view.scenes.find(s=>s.order===scene.order-1) : undefined;
              const image = scene.chain_from_prev
                ? (source?.video_timing_stale ? null : source?.extracted_last_frame_url)
                : scene.reference_image_url || scene.extracted_last_frame_url;
              const active = scene.id===selected?.id;
              const waiting = scene.chain_from_prev && !image;
              const state = view.running.includes(scene) ? "Running" : view.attention.includes(scene) ? "Review" : view.updated.includes(scene) ? "Updated" : view.complete.includes(scene) ? "Complete" : waiting ? "Waiting" : view.stills.includes(scene) ? "Needs still" : view.videos.includes(scene) ? "Ready" : "Setup";
              return <button type="button" key={scene.id} aria-current={active} onClick={()=>choose(scene.id)} title={scene.description || "Scene " + scene.order}
                className={`flex w-48 shrink-0 items-center gap-2.5 rounded-lg border p-2 text-left transition-colors lg:w-full ${active?"border-accent/40 bg-accent/10":"border-transparent hover:bg-white/[.05]"}`}>
                <span className="relative grid h-11 w-[68px] shrink-0 place-items-center overflow-hidden rounded-md border border-white/10 bg-surface">
                  {image ? <img alt="" src={image} loading="lazy" className="h-full w-full object-cover"/> : <ImageIcon className="h-4 w-4 text-zinc-500"/>}
                  {scene.chain_from_prev && <span title="Linked to previous scene" className="absolute bottom-0 right-0 rounded-tl bg-black/70 p-0.5 text-emerald-300"><Link2 className="h-3.5 w-3.5"/></span>}
                </span>
                <span className="min-w-0 flex-1">
                  <span className="flex items-center gap-1.5 text-[13px] font-semibold">Scene {scene.order}{dirtySceneIds.has(scene.id) && <span className="text-accent" title="Unsaved draft">●</span>}</span>
                  <span className="block truncate font-mono text-[11px] text-zinc-400">{fmt(scene.audio_start)}–{fmt(scene.audio_end)}</span>
                  <span className={`mt-0.5 flex items-center gap-1 text-[11px] ${state==="Complete"?"text-emerald-300":state==="Updated"?"text-sky-300":state==="Review"?"text-amber-300":"text-zinc-400"}`}>
                    {state==="Complete"?<CheckCircle2 className="h-3 w-3"/>:state==="Updated"?<RefreshCw className="h-3 w-3"/>:state==="Running"?<Loader2 className="h-3 w-3 animate-spin"/>:<Circle className="h-2.5 w-2.5"/>}{state}
                  </span>
                </span>
              </button>;
            })}
          </div>
        </aside>
        <div className="min-w-0">
          {view.scenes.filter(scene=>scene.id===selected?.id || dirtySceneIds.has(scene.id)).map(scene=><div key={scene.id} hidden={scene.id!==selected?.id}>
            <SceneGenRow active={active && scene.id === selected?.id} scene={scene} models={models} song={project.songs?.[0]} sceneCost={costs?.by_scene?.[scene.id] ?? 0}
              sceneJobs={view.jobsByScene.get(scene.id) || []} generationDisabled={busy} onRefresh={refresh} onSettingsDirtyChange={trackSettingsDirty} onNavigate={id=>choose(id,true)}/>
          </div>)}
          {!shownScenes.length && <div className="studio-panel px-4 py-10 text-center text-sm text-zinc-400">No matching scenes. <button onClick={()=>{setSearch("");setFilter("all");}} className="text-accent underline">Show all scenes</button></div>}
        </div>
      </div>
      {costs && costs.total_usd > 0 && <details className="rounded-lg border border-white/5 bg-surface-2 p-3 text-xs text-zinc-400">
        <summary className="cursor-pointer">Spent so far <span className="float-right font-mono text-green-400">{fmtCost(costs.total_usd)}</span></summary>
        <dl className="mt-3 space-y-1.5">{Object.entries(costs.by_type).filter(([, value]) => value > 0).map(([key, value]) => <div key={key} className="flex justify-between"><dt>{({ music: "Music", transcription: "Transcription", llm_plan: "Scene planning", llm_expand: "Prompt expansion", image: "Reference images", video: "Video clips", assembly: "Assembly" } as Record<string, string>)[key] || key}</dt><dd className="font-mono">{fmtCost(value)}</dd></div>)}</dl>
      </details>}
    </div>
  );
}
