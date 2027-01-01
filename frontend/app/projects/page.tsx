"use client";
import AssistantPicker, { useAssistant, saveAssistant } from "@/components/studio/AssistantPicker";
import { useState } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import Link from "next/link";
import StudioMark from "@/components/studio/StudioMark";
import SunoEditor from "@/components/studio/SunoEditor";
import ProjectRepoLink from "@/components/studio/ProjectRepoLink";
import { Film, Plus, ArrowUpRight, Search, Trash2, Wand2, Loader2, Share2 } from "lucide-react";
import { api } from "@/lib/api";
import { portraitCover } from "@/lib/projectMedia";
import { allVersionsCost, selectedVersion } from "@/lib/planVersions";
import ProjectSpend from "@/components/studio/ProjectSpend";
import { useConfirm } from "@/components/ConfirmDialog";
import type { Project } from "@/lib/types";
import ModelsButton from "@/components/studio/ModelsButton";
import { ConnectionsLink, MissingKeys } from "@/components/ConnectionsLink";

export default function ProjectsPage() {
  const router = useRouter();
  const qc = useQueryClient();
  const confirm = useConfirm();
  const [showNew, setShowNew] = useState(false);
  const [search, setSearch] = useState("");
  const [form, setForm] = useState({ name: "", description: "", style: "", aspect_ratio: "16:9" });

  const { data: projects = [], isLoading, error: projectsError, refetch, isFetching } = useQuery({
    queryKey: ["projects"],
    queryFn: api.projects.list,
    refetchOnMount: "always",
  });

  const visible = projects.filter(project => [project.name,...(project.plan_versions || []).map(v => v.name)].join(" ").toLowerCase().includes(search.trim().toLowerCase()));

  const createMutation = useMutation({
    mutationFn: api.projects.create,
    onSuccess: (p) => {
      if (savedAssistant && modelId) saveAssistant(p.id, modelId);
      qc.invalidateQueries({ queryKey: ["projects"] });
      router.push(`/projects/${p.id}`);
    },
  });

  const { modelId, saved: savedAssistant } = useAssistant(undefined, showNew);
  const expandStyle = useMutation({
    mutationFn: () => api.projects.expandStyle(form.style, modelId),
    onSuccess: (r) => setForm((f) => ({ ...f, style: r.expanded })),
  });

  const deleteMutation = useMutation({
    mutationFn: api.projects.delete,
    onSuccess: () => qc.invalidateQueries({ queryKey: ["projects"] }),
  });

  const handleCreate = (e: React.FormEvent) => {
    e.preventDefault();
    if (!form.name.trim() || createMutation.isPending || expandStyle.isPending) return;
    createMutation.mutate({...form, name:form.name.trim()});
  };

  return (
    <div className="min-h-screen bg-surface text-white">
      <header className="border-b border-white/10 bg-surface-1">
        <div className="workspace flex flex-wrap items-center justify-between gap-3 py-4">
          <div className="flex items-center gap-2.5 font-semibold tracking-tight"><StudioMark />Music Video Studio</div>
          <div className="flex flex-wrap items-center gap-2"><Link className="studio-button" href="/social"><Share2 size={14}/>Social Media</Link><ConnectionsLink /><ModelsButton /><SunoEditor/><button onClick={() => setShowNew(true)} className="studio-primary"><Plus className="h-4 w-4" />New project</button></div>
        </div>
      </header>
      <main className="workspace pb-12">
        <div className="flex flex-wrap items-center justify-between gap-3 pb-5 pt-8">
          <h1 className="text-2xl font-semibold tracking-tight">Projects <span className="ml-1 align-middle text-sm font-medium text-zinc-400">{projects.length || ""}</span></h1>
          <label className="relative w-full sm:w-72"><Search className="absolute left-3 top-2.5 h-4 w-4 text-zinc-500"/>
            <input type="search" aria-label="Search projects" className="studio-input !bg-surface-1 !pl-9" placeholder="Search projects and versions" value={search} onChange={event => setSearch(event.target.value)} />
          </label>
        </div>
        <MissingKeys />
        {projectsError && <div role="alert" className="mb-5 rounded-xl border border-amber-800/40 bg-amber-900/10 p-4 text-sm text-amber-200"><p className="font-medium">Cannot refresh projects right now</p><p className="mt-1 text-xs text-amber-200/70">{(projectsError as Error).message}</p><button onClick={() => refetch()} disabled={isFetching} className="mt-3 rounded-lg border border-amber-500/30 px-3 py-1.5 text-xs hover:bg-amber-500/10 disabled:opacity-50">{isFetching ? "Reconnecting…" : "Try again"}</button></div>}
        {isLoading ? (
          <div className="text-zinc-500 text-sm">Loading...</div>
        ) : projects.length === 0 && !projectsError ? (
          <div className="border border-dashed border-white/10 rounded-xl px-5 py-16 text-center">
            <Film className="w-12 h-12 text-zinc-600 mx-auto mb-4" />
            <p className="text-zinc-400 mb-4">Start with a song, plan your shots, then add character portraits if needed.</p>
            <button
              onClick={() => setShowNew(true)}
              className="bg-accent hover:bg-accent-hover text-white px-5 py-2 rounded-lg text-sm font-medium transition-colors"
            >
              Create your first project
            </button>
          </div>
        ) : (
          <div className="grid grid-cols-1 gap-5 sm:grid-cols-2 lg:grid-cols-3 2xl:grid-cols-4">
            {visible.map(p => <ProjectCard key={p.id} project={p} onDelete={async (id, version) => {
              const multiple = (p.plan_versions?.length ?? 0) > 1;
              if (await confirm({
                title: multiple ? `Delete “${version}” from ${p.name}?` : `Delete “${p.name}”?`,
                message: multiple ? "This deletes the selected plan and its own media. Other plan versions stay available. This cannot be undone." : "This deletes the project, scenes, characters, songs and generated assets. This cannot be undone.",
                confirmLabel: multiple ? "Delete version" : "Delete project",
                destructive: true,
              })) deleteMutation.mutate(id);
            }} />)}
            {!visible.length && !!projects.length && <div className="col-span-full py-12 text-center text-sm text-zinc-400">No matches. <button className="text-accent" onClick={()=>setSearch("")}>Clear search</button></div>}
          </div>
        )}
        {deleteMutation.error && (
          <div className="mt-4"><ErrorMessage error={deleteMutation.error as Error} /></div>
        )}
      </main>

      {/* New project modal — only close on backdrop press (not click-drag from inside) */}
      {showNew && (
        <div
          className="fixed inset-0 px-3 bg-black/60 flex items-center justify-center z-50"
          onMouseDown={(e) => { if (e.target === e.currentTarget) setShowNew(false); }}
          onKeyDown={(e) => { if (e.key === "Escape") setShowNew(false); }}
          role="dialog"
          aria-modal="true"
          aria-labelledby="new-project-title"
        >
          <div className="bg-surface-2 border border-white/10 rounded-xl p-6 w-full max-w-md shadow-2xl" onMouseDown={(e) => e.stopPropagation()}>
            <h2 id="new-project-title" className="font-semibold text-lg mb-5">New Project</h2>
            <form onSubmit={handleCreate} className="space-y-4">
              <div>
                <label htmlFor="new-project-name" className="block text-xs text-zinc-400 mb-1">Project name</label>
                <input
                  className="w-full bg-surface-3 border border-white/10 rounded-lg px-3 py-2 text-sm focus:outline-none focus:border-accent"
                  id="new-project-name" placeholder="My music video"
                  value={form.name}
                  onChange={(e) => setForm({ ...form, name: e.target.value })}
                  required
                  autoFocus
                />
              </div>
              <div>
                <div className="flex items-center justify-between text-xs text-zinc-400 mb-1">
                  <label htmlFor="project-style">Visual style · optional</label>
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
                </div>
                <textarea id="project-style" disabled={expandStyle.isPending}
                  className="w-full bg-surface-3 border border-white/10 rounded-lg px-3 py-2 text-sm focus:outline-none focus:border-accent resize-y leading-snug"
                  placeholder="e.g. cyberpunk pc game, old VHS, neon noir, dreamlike..."
                  value={form.style}
                  onChange={(e) => setForm({ ...form, style: e.target.value })}
                  rows={form.style.length > 80 ? 5 : 2}
                />
                <p className="text-xs text-zinc-400 mt-0.5">
                  Applies across your project. AI Expand uses a paid planning request.
                </p>
                <div className="mt-2"><AssistantPicker label="Style assistant" disabled={expandStyle.isPending} /></div>
              {expandStyle.error && <ErrorMessage error={expandStyle.error as Error} />}
              </div>
              <div>
                <label htmlFor="new-aspect" className="block text-xs text-zinc-400 mb-1">Aspect ratio</label>
                <select id="new-aspect"
                  className="w-full bg-surface-3 border border-white/10 rounded-lg px-3 py-2 text-sm focus:outline-none focus:border-accent"
                  value={form.aspect_ratio}
                  onChange={(e) => setForm({ ...form, aspect_ratio: e.target.value })}
                >
                  <option value="16:9">16:9 (Widescreen)</option>
                  <option value="9:16">9:16 (Vertical / Shorts)</option>
                  <option value="1:1">1:1 (Square)</option>
                </select>
              </div>
              {createMutation.error && <ErrorMessage error={createMutation.error as Error} />}
              <div className="flex gap-3 pt-2">
                <button type="button" onClick={() => setShowNew(false)} className="flex-1 bg-surface-3 hover:bg-surface border border-white/10 text-sm py-2 rounded-lg transition-colors">
                  Cancel
                </button>
                <button type="submit" disabled={createMutation.isPending || expandStyle.isPending || !form.name.trim()} className="flex-1 bg-accent hover:bg-accent-hover text-sm py-2 rounded-lg font-medium transition-colors disabled:opacity-50">
                  {createMutation.isPending ? "Creating..." : "Create"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}

function ProjectCard({ project, onDelete }: {
  project: Project;
  onDelete: (id:number, version:string) => void;
}) {
  const versions = project.plan_versions || [];
  const [selection, setSelection] = useState<number>();
  const version = selectedVersion(versions, selection);
  const current = version ?? project;
  const count = current.scene_count || 0;
  const done = current.scenes_done || 0;
  const needsPortrait = !current.cover_url && count > 0 && done === 0;
  const { data: portrait } = useQuery({
    queryKey: ["project", current.id],
    queryFn: () => api.projects.get(current.id),
    enabled: needsPortrait,
    select: portraitCover,
    staleTime: 60_000,
    retry: false,
  });
  const cover = current.cover_url || (needsPortrait && portrait);
  const title = versions.length > 1 ? project.name + " · " + current.name : project.name;
  return <article className="studio-panel group flex min-w-0 flex-col overflow-hidden transition-colors hover:border-white/25">
    <Link href={`/projects/${current.id}`} aria-label={"Open " + title} className="block flex-1 focus-visible:outline-offset-[-3px]">
      <div className="relative flex aspect-video items-center justify-center overflow-hidden bg-gradient-to-br from-surface-3 to-surface">
        {cover ? <img src={cover} alt="" className="absolute inset-0 h-full w-full object-cover" loading="lazy"/> : <Film className="h-10 w-10 text-zinc-500" strokeWidth={1.3}/>}
        {needsPortrait && portrait && <span className="absolute bottom-3 right-3 rounded bg-black/65 px-2 py-1 text-[11px] font-medium text-zinc-100">Character portrait</span>}
        <span className="absolute bottom-3 left-3 rounded bg-black/65 px-2 py-1 text-[11px] font-medium text-zinc-100">{project.aspect_ratio}</span>
        <span className="absolute right-3 top-3 rounded-full bg-black/65 p-1.5 opacity-0 transition-opacity group-hover:opacity-100"><ArrowUpRight className="h-4 w-4"/></span>
      </div>
      <div className="p-4 pb-0">
        <h2 className="truncate text-base font-semibold tracking-tight" title={project.name}>{project.name}</h2>
        <div className="mt-2 flex items-center justify-between gap-2 text-xs text-zinc-400">
          <span>{count ? `${done} of ${count} scenes ready` : project.song_count ? "Plan scenes" : "Add a song"}</span>
          {count > 0 && done === count && <span className="text-emerald-300">All rendered</span>}
        </div>
        <div className="mt-2 h-1 overflow-hidden rounded-full bg-white/10"><div className={done === count ? "h-full bg-emerald-400" : "h-full bg-accent"} style={{width: count ? (100 * done / count)+"%" : "0%"}}/></div>
        <ProjectSpend total={allVersionsCost(versions)} current={versions.length > 1 ? version?.total_usd : undefined}/>
      </div>
    </Link>
    <div className="flex min-h-14 items-center justify-between gap-3 px-4 py-2">
      {versions.length > 1 ? <select aria-label={"Plan version for "+project.name} title={current.name} value={current.id} onChange={e => setSelection(Number(e.target.value))}
        className="min-w-0 max-w-full flex-1 rounded-md border border-white/10 bg-surface px-2 py-1.5 text-xs text-zinc-200">
        {versions.map(v => <option value={v.id} key={v.id}>{v.name}</option>)}
      </select> : <span className="text-xs text-zinc-400">{new Date(project.created_at).toLocaleDateString(undefined,{month:"short",day:"numeric",year:"numeric"})}</span>}
      {current.has_repository && <ProjectRepoLink id={current.id} compact />}
      <button type="button" className="rounded-md p-2 text-zinc-500 hover:bg-red-400/10 hover:text-red-300" onClick={()=>onDelete(current.id,current.name)} aria-label={"Delete " + title} title={"Delete " + title}><Trash2 className="h-4 w-4"/></button>
    </div>
  </article>;
}

function ErrorMessage({ error }: { error: Error }) {
  return (
    <p className="rounded-lg border border-red-800/40 bg-red-900/20 p-3 text-xs text-red-300 break-words">
      {error.message}
    </p>
  );
}
