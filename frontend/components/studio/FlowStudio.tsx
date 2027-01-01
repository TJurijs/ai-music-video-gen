"use client";
import AssistantPicker, { useAssistant } from "@/components/studio/AssistantPicker";
import { useState, useEffect } from "react";
import { useRouter } from "next/navigation";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ChevronDown, ChevronRight, GitBranch, Wand2, Pencil, Loader2, Check, LockKeyhole, AlertCircle,
} from "lucide-react";
import { api } from "@/lib/api";
import type { Project, Song, Scene, GenerationJob, Character, ProjectCosts } from "@/lib/types";
import Cell, { type CellStatus } from "./Cell";
import StepSongCell from "./cells/StepSongCell";
import StepCharactersCell from "./cells/StepCharactersCell";
import StepPlanCell from "./cells/StepPlanCell";
import StepGenerateCell from "./cells/StepGenerateCell";
import StepAssembleCell from "./cells/StepAssembleCell";
import StepSocialCell from "./cells/StepSocialCell";
import { isSceneBusy, isVideoComplete } from "@/lib/generationView";
import { allVersionsCost, songPosition, versionHref } from "@/lib/planVersions";
import ProjectSpend from "./ProjectSpend";
import { fmtCost } from "./cells/generate/shared";
import { nextStep, stage } from "@/lib/studioWorkflow";
import { archivedPortraits, hasEarlierPlanMedia } from "@/lib/projectMedia";
import StudioMark from "./StudioMark";
import ProjectRepoLink from "./ProjectRepoLink";
import ModelsButton from "./ModelsButton";
import ProjectDefaults from "./ProjectDefaults";
import { useConfirm } from "@/components/ConfirmDialog";
import { ConnectionsLink } from "@/components/ConnectionsLink";

interface Props {
  project: Project;
  song?: Song;
  scenes: Scene[];
  characters: Character[];
  jobs: GenerationJob[];
  costs?: ProjectCosts;
}

export default function FlowStudio({ project, song, scenes, characters, jobs, costs }: Props) {
  const router = useRouter();
  const qc = useQueryClient();
  const confirm = useConfirm();
  const versions = useQuery({
    queryKey: ["plan-versions", project.plan_version_root_id || project.id],
    queryFn: () => api.projects.listPlanVersions(project.id),
    refetchOnWindowFocus: true,
    refetchInterval: 30000,
  });
  const [planBusy, setPlanBusy] = useState(false);
  const [newVersionRequest, setNewVersionRequest] = useState(0);
  const [sceneDrafts, setSceneDrafts] = useState(false);
  const [castDrafts, setCastDrafts] = useState(false);
  const [songDrafts, setSongDrafts] = useState(false);
  const [planDrafts, setPlanDrafts] = useState(false);
  const [defaultDrafts, setDefaultDrafts] = useState(false);
  const dirty = sceneDrafts || planDrafts || defaultDrafts || castDrafts || songDrafts;
  const [targetScene, setTargetScene] = useState<{ id: number }>();

  // Compute step statuses
  const songStatus: CellStatus = !song
    ? "ready"
    : song.status === "ready"
    ? "complete"
    : song.status === "error"
    ? "error"
    : "running";

  // Characters is independent — define them anytime
  const charactersStatus: CellStatus = characters.length > 0 ? "complete" : "ready";

  const planStatus: CellStatus = songStatus !== "complete" && !scenes.length
    ? "locked"
    : scenes.length > 0
    ? "complete"
    : "ready";

  const completedVideos = scenes.filter(isVideoComplete).length;
  const generateStatus: CellStatus = scenes.length === 0
    ? "locked"
    : (() => {
        const running = scenes.some(isSceneBusy);
        const errored = scenes.some((s) => s.status === "error" || !!s.error_message);
        if (running) return "running";
        if (errored) return "error";
        if (completedVideos === scenes.length) return "complete";
        return "ready";
      })();

  // Partial assembly is valid only for a finished prefix starting at scene 1.
  const orderedScenes = [...scenes].sort((a, b) => a.order - b.order);
  const overlappingCuts = orderedScenes.some((scene, index) => index > 0 && scene.audio_start < orderedScenes[index - 1].audio_end - 0.001);
  const hasContiguousOpening = orderedScenes.length > 0 && orderedScenes[0].status === "done" && !orderedScenes[0].video_timing_stale;
  const assembleStatus: CellStatus = hasContiguousOpening && !overlappingCuts ? "ready" : "locked";
  const assembly = useQuery({
    queryKey: ["assembly", project.id], queryFn: () => api.generation.assembleStatus(project.id),
    refetchInterval: q => q.state.data?.status === "running" ? 3000 : 15000,
    refetchOnWindowFocus: "always",
  });
  const rendered = assembly.data;
  const ready = !!rendered?.url && !!rendered.job_id && rendered.status === "completed" &&
    !rendered.partial && generateStatus === "complete" && assembleStatus !== "locked";

  const steps = [
    { id: stage.song, label: "Song", status: songStatus, draft: songDrafts },
    { id: stage.plan, label: "Scene plan", status: planStatus, draft: planDrafts, lockedNote: "Analyze a song first" },
    { id: stage.characters, label: "Characters", status: charactersStatus, draft: castDrafts, hint: "Optional recurring characters" },
    { id: stage.generate, label: "Generate", status: generateStatus, draft: sceneDrafts, lockedNote: "Create a scene plan first" },
    { id: stage.export, label: "Assembly", status: ready ? "complete" : assembleStatus,
      lockedNote: overlappingCuts ? "Resolve overlapping scenes in the plan" : "Finish the first video to export" },
    { id: stage.social, label: "Social Media", status: "ready", hint: "YouTube, TikTok and Instagram" },
  ];
  const recommendedStep = scenes.length
    ? generateStatus === "complete" && assembleStatus !== "locked" ? stage.export : stage.generate
    : songStatus === "complete" ? stage.plan : stage.song;
  const [step, setStep] = useState(() => {
    if (typeof window === "undefined") return recommendedStep;
    const requested = Number(new URLSearchParams(window.location.search).get("step"));
    return steps.some(item => item.id === requested) ? requested : recommendedStep;
  });
  const [showEditProject, setShowEditProject] = useState(false);
  const active = steps[step - 1].status === "locked" ? recommendedStep : step;
  const openStep = (next: number) => {
    if (steps[next - 1].status === "locked") return;
    setStep(next);
    const url = new URL(window.location.href);
    url.searchParams.set("step", String(next));
    url.hash = "";
    window.history.replaceState(window.history.state, "", url);
    window.scrollTo({ top: 0 });
  };
  useEffect(() => {
    if (!dirty) return;
    const warn = (e: BeforeUnloadEvent) => { e.preventDefault(); e.returnValue = ""; };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);
  const next = nextStep(active, scenes.length > 0, planStatus !== "locked", assembleStatus !== "locked", ready);
  const skippingCast = active === stage.characters && next === stage.generate && !characters.length;
  const name = project.plan_version_name || "V1 · Original";
  const versionOptions = versions.data ?? [{ id: project.id, name, scene_count: scenes.length }];
  const versionCosts = versions.data?.map(v => v.id === project.id && costs ? {...v, ...costs} : v);
  const totalCost = allVersionsCost(versionCosts ?? []);
  const switchVersion = async (value: string) => {
    if (planBusy || project.scene_plan_claim) return;
    if (value === "new") {
      setNewVersionRequest(count => count + 1);
      openStep(stage.plan);
      return;
    }
    const id = Number(value);
    if (id === project.id || !versionOptions.some(v => v.id === id)) return;
    if (dirty && !await confirm({
      title: "Switch versions and discard edits?",
      message: "Unsaved changes in this version will be lost. Saved scenes and renders will stay here.",
      confirmLabel: "Discard and switch", destructive: true,
    })) return;
    router.push(versionHref(id, active, songPosition(window.location.search)));
  };
  return (
    <div className="min-h-screen bg-surface text-zinc-100">
      <header className="sticky top-0 z-40 border-b border-white/10 bg-surface-1">
        <div className="workspace flex min-h-16 flex-wrap items-center gap-2 py-2 lg:flex-nowrap lg:gap-4">
          <button onClick={async () => {
            if (dirty && !await confirm({ title: "Discard unsaved changes?", message: "There are edits in this workspace that haven’t been saved.", confirmLabel: "Discard and leave" })) return;
            router.push("/projects");
          }} className="flex items-center gap-2 text-sm text-zinc-400 hover:text-white" aria-label="Back to projects">
            <StudioMark /><span className="hidden sm:inline">Projects</span>
          </button>
          <ChevronRight className="hidden h-4 w-4 text-zinc-600 sm:block" />
          <div className="min-w-0 flex-1">
            <button type="button" onClick={() => setShowEditProject(true)} className="group flex max-w-full items-center gap-2 text-left" title="Edit project name, style and aspect ratio">
              <span className="truncate text-[15px] font-semibold tracking-tight">{project.name}</span>
              <Pencil className="h-3 w-3 shrink-0 text-zinc-500 group-hover:text-accent"/>
            </button>
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-zinc-400">
              <span>{project.aspect_ratio}{song?.duration ? " · " + formatDuration(song.duration) : ""}</span>
              {project.has_repository && <ProjectRepoLink id={project.id} dirty={dirty} />}
            </div>
          </div>
          {versions.isError && !versions.data
            ? <button className="studio-button order-last basis-full text-amber-300 lg:order-none lg:basis-auto" onClick={() => versions.refetch()}>Versions unavailable · Retry</button>
            : <label className="relative order-last flex min-w-0 basis-full items-center gap-2 rounded-lg border border-accent/30 bg-accent/5 px-3 py-2 text-xs hover:border-accent/60 focus-within:ring-2 focus-within:ring-accent lg:order-none lg:max-w-[30%] lg:basis-auto"
                title={planBusy || project.scene_plan_claim ? "Wait for planning to finish" : "Switch scene plan version"}>
                <GitBranch className="size-3.5 shrink-0 text-accent" />
                <span className="text-accent">Version</span>
                <span className="truncate font-semibold">{name}</span>
                <span className="ml-auto shrink-0 text-zinc-400">{scenes.length} {scenes.length === 1 ? "scene" : "scenes"}</span>
                {versions.isLoading ? <Loader2 className="size-3.5 shrink-0 animate-spin" /> : <ChevronDown className="size-3.5 shrink-0" />}
                <select aria-label="Scene plan version" value={project.id} onChange={event => switchVersion(event.target.value)}
                  disabled={planBusy || !!project.scene_plan_claim || !versions.data}
                  className="absolute inset-0 h-full w-full cursor-pointer opacity-0">
                  {versionOptions.map(version => {
                    const count = version.id === project.id ? scenes.length : version.scene_count;
                    return <option key={version.id} value={version.id}>{version.name} · {count} {count === 1 ? "scene" : "scenes"}</option>;
                  })}
                  {songStatus === "complete" && <option value="new">+ New version…</option>}
                </select>
              </label>}
          <ProjectSpend compact total={totalCost} current={versionOptions.length > 1
            ? versionCosts?.find(v => v.id === project.id)?.total_usd : undefined}/>
          <div className="flex items-center gap-2"><ConnectionsLink fromProject /><ModelsButton project={project} scenes={scenes} />
          <ProjectDefaults project={project} scenes={scenes} onDirtyChange={setDefaultDrafts} preventApply={sceneDrafts || planDrafts} /></div>
        </div>
        <div className="border-t border-white/[.06]">
          <nav aria-label="Project workflow" className="workspace flex items-stretch gap-1 overflow-x-auto lg:gap-4">
            {steps.map(({ id, label, status: state, draft, lockedNote, hint }) => {
              const selected = id === active;
              return <button key={label} type="button" onClick={() => openStep(id)} disabled={state === "locked"}
                aria-current={selected ? "step" : undefined} aria-label={label + (state === "locked" ? " · " + lockedNote : "")}
                title={state === "locked" ? lockedNote : hint ?? label}
                className={`flex shrink-0 flex-col items-center justify-center gap-1 whitespace-nowrap border-b-2 px-1.5 py-2 text-[11px] font-medium disabled:opacity-60 md:flex-row md:gap-2 md:px-2 md:py-3 md:text-[13px] ${selected ? "border-accent text-accent" : "border-transparent text-zinc-400 enabled:hover:text-zinc-100"}`}>
                <span className={`grid h-5 w-5 place-items-center rounded-full text-[11px] ${selected ? "bg-accent text-black" : state === "complete" ? "bg-emerald-400/10 text-emerald-300" : "bg-white/[.06]"}`}>
                  {state === "running" ? <Loader2 className="h-3 w-3 animate-spin" /> : state === "locked" ? <LockKeyhole className="h-3 w-3"/> : state === "error" ? <AlertCircle className="h-3.5 w-3.5 text-rose-400"/> : state === "complete" && !selected ? <Check className="h-3.5 w-3.5" /> : id}
                </span>{label}
                {draft && <span className="sr-only sm:not-sr-only sm:text-[10px] sm:text-amber-300">Unsaved</span>}
              </button>;
            })}
            {next && <button className="my-auto ml-auto hidden items-center gap-2 text-xs font-medium text-zinc-300 hover:text-accent md:flex" onClick={() => openStep(next)}>{skippingCast ? "Skip to" : "Next ·"} {steps[next-1].label} <ChevronRight className="h-3.5 w-3.5" /></button>}
          </nav>
        </div>
      </header>
      <main className="workspace pb-12 pt-5">
        <h1 className="sr-only">{project.name}</h1>
        {(active === stage.plan || active === stage.generate) && hasEarlierPlanMedia(scenes) && (
          <p className="mb-3 rounded-lg border border-white/10 bg-surface-1 px-3 py-2 text-sm text-zinc-300">
            These shots were restored from an earlier edit. Check the current prompts before regenerating, as some describe different shots.
          </p>
        )}
        <Cell
          step={stage.song}
          title="Song"
          subtitle={song ? `${song.title}${song.artist ? " · " + song.artist : ""}` : "Upload an audio file to analyze the track"}
          status={songStatus}
          expanded={active === stage.song}
          badge={
            <span className="flex items-center gap-2">
              {song?.status === "ready" && song.bpm != null && (
                <span className="text-[10px] text-zinc-500">{Math.round(song.bpm)} BPM</span>
              )}
              {costs && (costs.by_type.music || costs.by_type.transcription) ? (
                <span className="text-[10px] text-green-400/80 font-mono">
                  {fmtCost((costs.by_type.music || 0) + (costs.by_type.transcription || 0))}
                </span>
              ) : null}
            </span>
          }
        >
          <StepSongCell project={project} song={song} onDirtyChange={setSongDrafts} />
        </Cell>

        <Cell
          step={stage.plan}
          title="Scene plan"
          subtitle={songStatus !== "complete" ? "Add and analyze your song to unlock scene planning" : "Set the pace, then review each shot"}
          status={planStatus}
          expanded={active === stage.plan}
          badge={costs && (costs.by_type.llm_plan || costs.by_type.llm_expand) ? (
            <span className="text-[10px] text-green-400/80 font-mono">
              {fmtCost((costs.by_type.llm_plan || 0) + (costs.by_type.llm_expand || 0))}
            </span>
          ) : undefined}
        >
          <StepPlanCell externalDrafts={sceneDrafts || defaultDrafts} castDrafts={castDrafts} project={project} song={song} scenes={scenes} onDirtyChange={setPlanDrafts} onOpenScene={id => { setTargetScene({ id }); openStep(stage.generate); }}
            versions={versionOptions} newVersionRequest={newVersionRequest} onBusyChange={setPlanBusy} />
        </Cell>

        <Cell
          step={stage.characters}
          title="Characters"
          subtitle={characters.length ? `${characters.length} character${characters.length > 1 ? "s" : ""} defined` : "Add portraits for recurring characters in your plan"}
          status={charactersStatus}
          expanded={active === stage.characters}
          optional
        >
          <StepCharactersCell project={project} characters={characters} song={song} archive={archivedPortraits(project.id, jobs)}
            planBusy={planBusy || !!project.scene_plan_claim} planDrafts={planDrafts || sceneDrafts} onDirtyChange={setCastDrafts} />
        </Cell>

        <Cell
          step={stage.generate}
          title="Generate"
          subtitle={scenes.length
            ? `${completedVideos} of ${scenes.length} complete`
            : "Generate images and videos per scene"}
          status={generateStatus}
          expanded={active === stage.generate}
          badge={costs && costs.by_type.video ? (
            <span className="text-[10px] text-green-400/80 font-mono">
              {fmtCost((costs.by_type.video || 0) + (costs.by_type.image || 0))}
            </span>
          ) : undefined}
        >
          <StepGenerateCell active={active === stage.generate} targetScene={targetScene} project={project} scenes={scenes} jobs={jobs} costs={costs} onDirtyChange={setSceneDrafts} />
        </Cell>

        <Cell
          step={stage.export}
          title="Assembly"
          subtitle={overlappingCuts ? "Overlapping takes can be downloaded individually in Generate Scenes" : hasContiguousOpening ? "Stitch scenes with audio and export the finished video" : "Finish the first scene’s video to unlock a preview export"}
          status={assembleStatus}
          expanded={active === stage.export}
        >
          <StepAssembleCell project={project} scenes={scenes} song={song} costs={costs}
            versions={versionCosts} combined={totalCost} active={active === stage.export}
            retryCosts={versions.isError ? () => versions.refetch() : undefined} />
        </Cell>

        <Cell step={stage.social} title="Social Media" status="ready"
          expanded={active === stage.social}>
          <StepSocialCell project={project} song={song} scenes={orderedScenes} active={active === stage.social}
            status={assembly.isError ? "error" : rendered?.status} ready={ready} assembly={rendered?.job_id}
            url={rendered?.url} onAssembly={() => openStep(assembleStatus === "locked" ? stage.generate : stage.export)}
            canAssemble={assembleStatus !== "locked"} canGenerate={generateStatus !== "locked"} refresh={() => assembly.refetch()}/>
        </Cell>
        {next && <div className="mt-5 flex flex-wrap items-center justify-end gap-3">
          {active === stage.plan && !characters.length && <button className="studio-button" onClick={() => openStep(stage.generate)}>Skip characters</button>}
          <button className="studio-primary" onClick={() => openStep(next)}>{skippingCast ? "Skip to" : "Continue to"} {steps[next-1].label} <ChevronRight className="h-4 w-4" /></button>
        </div>}
        {active === stage.generate && !next && <p className="mt-4 text-right text-xs text-zinc-400">{steps[stage.export - 1].lockedNote}.</p>}
      </main>

      {showEditProject && (
        <ProjectEditModal
          project={project}
          onClose={() => setShowEditProject(false)}
          onSaved={() => {
            qc.invalidateQueries({ queryKey: ["project", project.id] });
            qc.invalidateQueries({ queryKey: ["projects"] });
            setShowEditProject(false);
          }}
        />
      )}
    </div>
  );
}

function ProjectEditModal({
  project, onClose, onSaved,
}: {
  project: Project;
  onClose: () => void;
  onSaved: () => void;
}) {
  const [form, setForm] = useState({
    name: project.name,
    style: project.style ?? "",
    aspect_ratio: project.aspect_ratio,
  });
  const save = useMutation({
    mutationFn: () => api.projects.update(project.id, form),
    onSuccess: onSaved,
  });
  const { modelId } = useAssistant(project.id);
  const expandStyle = useMutation({
    mutationFn: () => api.projects.expandStyle(form.style, modelId),
    onSuccess: (r) => setForm((f) => ({ ...f, style: r.expanded })),
  });

  return (
    <div
      className="fixed inset-0 bg-black/60 flex items-center justify-center z-50"
      onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}
      onKeyDown={(e) => { if (e.key === "Escape") onClose(); }}
      role="dialog"
      aria-modal="true"
      aria-labelledby="edit-project-title"
    >
      <div
        className="bg-surface-2 border border-white/10 rounded-xl p-6 w-full max-w-md shadow-2xl"
        onMouseDown={(e) => e.stopPropagation()}
      >
        <h2 id="edit-project-title" className="font-semibold text-lg mb-5">Edit Project</h2>
        <div className="space-y-4">
          <div>
            <label className="block text-xs text-zinc-400 mb-1">Project Name</label>
            <input
              className="w-full bg-surface-3 border border-white/10 rounded-lg px-3 py-2 text-sm focus:outline-none focus:border-accent"
              value={form.name}
              onChange={(e) => setForm({ ...form, name: e.target.value })}
              autoFocus
            />
          </div>
          <div>
            <label className="block text-xs text-zinc-400 mb-1 flex items-center justify-between">
              <span>Style / Mood</span>
              <button
                type="button"
                onClick={() => expandStyle.mutate()}
                disabled={expandStyle.isPending || !modelId || !form.style.trim()}
                className="text-[10px] text-accent hover:text-accent-hover flex items-center gap-1 disabled:opacity-40"
                title="Turn a short style hint into a detailed style guide that gets appended to every render"
              >
                {expandStyle.isPending
                  ? <><Loader2 className="w-2.5 h-2.5 animate-spin" /> Expanding...</>
                  : <><Wand2 className="w-2.5 h-2.5" /> AI Expand</>
                }
              </button>
            </label>
            <textarea
              className="w-full bg-surface-3 border border-white/10 rounded-lg px-3 py-2 text-sm focus:outline-none focus:border-accent resize-y leading-snug"
              placeholder="e.g. cyberpunk pc game, old VHS, neon noir, dreamlike..."
              value={form.style}
              onChange={(e) => setForm({ ...form, style: e.target.value })}
              rows={form.style.length > 80 ? 6 : 2}
            />
            <p className="text-[10px] text-zinc-600 mt-0.5">
              Appended to every image + video render prompt to keep look consistent.
            </p>
            <div className="mt-2"><AssistantPicker projectId={project.id} label="Style assistant" disabled={expandStyle.isPending} /></div>
              {expandStyle.error && <InlineError error={expandStyle.error as Error} />}
          </div>
          <div>
            <label className="block text-xs text-zinc-400 mb-1">Aspect Ratio</label>
            <select
              className="w-full bg-surface-3 border border-white/10 rounded-lg px-3 py-2 text-sm focus:outline-none focus:border-accent"
              value={form.aspect_ratio}
              onChange={(e) => setForm({ ...form, aspect_ratio: e.target.value })}
            >
              <option value="16:9">16:9 (Widescreen)</option>
              <option value="9:16">9:16 (Vertical / Shorts)</option>
              <option value="1:1">1:1 (Square)</option>
            </select>
          </div>
          {save.error && <InlineError error={save.error as Error} />}
          <div className="flex gap-3 pt-2">
            <button onClick={onClose} className="flex-1 bg-surface-3 hover:bg-surface border border-white/10 text-sm py-2 rounded-lg transition-colors">
              Cancel
            </button>
            <button
              onClick={() => save.mutate()}
              disabled={save.isPending || !form.name.trim()}
              className="flex-1 bg-accent hover:bg-accent-hover text-sm py-2 rounded-lg font-medium transition-colors disabled:opacity-50 flex items-center justify-center gap-1.5"
            >
              {save.isPending ? <Loader2 className="w-3 h-3 animate-spin" /> : <Check className="w-3 h-3" />}
              Save
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}

function InlineError({ error }: { error: Error }) {
  return (
    <p className="mt-2 rounded-md border border-red-800/40 bg-red-900/20 p-2 text-xs text-red-300 break-words">
      {error.message}
    </p>
  );
}

function formatDuration(seconds: number) {
  const value = Math.floor(seconds);
  return `${Math.floor(value / 60)}:${String(value % 60).padStart(2, "0")}`;
}
