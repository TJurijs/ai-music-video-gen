"use client";
import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowUpRight, AudioLines, History, Loader2, Music2, Plus, RotateCcw, Save, X } from "lucide-react";
import { useConfirm } from "@/components/ConfirmDialog";
import { api } from "@/lib/api";
import { addSection, draftIssue, emptyDraft, followVersion, openVersion, reuseVersion,
  type SongState as State, type SongVersion, type SunoDraft } from "@/lib/suno";
import SunoHistory, { KeepTake } from "./SunoHistory";
import SunoConnection, { useSuno } from "./SunoConnection";

const key = "studio.suno.composer.v1";

// Suno retains request IDs for 24 hours. Never present an expired ID as a safe retry.
const expired = (time?: number) => !time || Date.now() - time >= 23.9 * 3600000;
function read(): State {
  try {
    const saved = JSON.parse(localStorage.getItem(key) || "null");
    if (saved?.draft) {
      const draft = {...emptyDraft, ...saved.draft};
      return {...saved, draft, dirty: saved.dirty ?? (!!saved.ids?.length || JSON.stringify(draft) !== JSON.stringify(emptyDraft))};
    }
  } catch { /* The editor also works without persistent storage. */ }
  return {draft: emptyDraft};
}

export default function SunoEditor({disabled = false}: {disabled?: boolean}) {
  const [open, setOpen] = useState(false);
  return <>
    <button className="studio-button" type="button" disabled={disabled} onClick={() => setOpen(true)}>
      <AudioLines size={16} className="text-accent"/>Create song
    </button>
    {open && <Composer close={() => setOpen(false)}/>}
  </>;
}

function Composer({close}: {close: () => void}) {
  const confirm = useConfirm();
  const qc = useQueryClient();
  const dialog = useRef<HTMLDialogElement>(null);
  const lyrics = useRef<HTMLTextAreaElement>(null);
  const [state, set] = useState(read);
  const [temporary, setTemporary] = useState(false);
  const [resume, setResume] = useState(true);
  const [historyOpen, showHistory] = useState(false);
  const [organized, organize] = useState(true);
  const [reviewing, review] = useState(false);
  const {draft: d, pending} = state;
  const {usage, connected, access, workspaces, status} = useSuno();
  const ready = access && !!workspaces.data?.ready && !workspaces.isError;
  const versions = useQuery({queryKey: ["suno", "versions"], queryFn: api.suno.versions,
    refetchOnWindowFocus: "always", refetchInterval: 5000, retry: false});
  const rows = versions.data?.versions ?? [];
  const head = rows[0]?.id;
  const current = rows.find(row => row.id === state.base);
  const newest = useQuery({queryKey: ["suno", "version", head], queryFn: () => api.suno.version(head),
    enabled: !!head && !state.dirty && !pending && head > (state.base ?? 0), staleTime: Infinity, retry: false});
  const ids = current?.takes.length ? current.takes.slice(0,2).map(t => t.id) : state.ids;
  const save = useMutation({mutationFn: api.suno.save, retry: false, onSuccess: row => {
    qc.setQueryData(["suno", "version", row.id], row);
    set(openVersion(row));
    qc.invalidateQueries({queryKey: ["suno", "versions"]});
  }});
  const keep = useMutation({mutationFn: api.suno.keep, retry: false,
    onSuccess: () => qc.invalidateQueries({queryKey: ["suno", "versions"]})});
  const saveData = {base: state.base ?? 0, changes: d, note: state.note ?? ""};
  const canSave = !!state.dirty && JSON.stringify(d) !== JSON.stringify(emptyDraft);
  const blocked = organized && !ready;
  const changedElsewhere = !!head && head > (state.base ?? 0) && canSave;
  const info = connected ? usage.data : undefined;
  const advanced = !info || info.features.includes("controls.advanced");
  const unavailable = info && d.model && !info.models.includes(d.model);
  const invalid = draftIssue(d) || (unavailable ? "Choose a model available on your current plan." : "")
    || (!advanced && (d.styleInfluence !== null || d.weirdness !== null || (d.mode !== "instrumental" && d.vocal)
      || (d.mode !== "description" && d.exclude.trim())) ? "Reset the advanced controls to use this plan." : "");
  const generate = useMutation({
    mutationFn: (request: NonNullable<State["pending"]>) =>
      "version" in request ? api.suno.submit(request) : api.suno.generate(request),
    retry: false,
    onSuccess: result => {
      set(current => ({...current, ids: result.ids, pending: undefined, sentAt: undefined}));
      qc.invalidateQueries({queryKey: ["suno", "versions"]});
      setResume(true);
      qc.invalidateQueries({queryKey: ["suno", "usage"]});
    },
  });
  const busy = reviewing || generate.isPending || save.isPending || keep.isPending;
  useEffect(() => {
    if (newest.data && !busy) set(prev => followVersion(prev, newest.data));
  }, [newest.data, busy]);
  const result = useQuery({
    queryKey: ["suno", "takes", ids],
    queryFn: () => api.suno.takes(ids!),
    enabled: !!ids?.length && connected && resume, retry: false, staleTime: Infinity,
    refetchInterval: q => q.state.status !== "error" && q.state.data?.some(s =>
      !["complete","error","failed"].includes(s.status)) ? 4000 : false,
  });
  useEffect(() => {
    const el = dialog.current!;
    el.showModal();
    return () => el.close();
  }, []);
  useEffect(() => {
    try { localStorage.setItem(key, JSON.stringify(state)); }
    catch { setTemporary(true); }
  }, [state]);
  function update(patch: Partial<SunoDraft>) {
    set(current => ({...current, dirty: true, draft: {...current.draft, ...patch}}));
  }
  function section(name: string) {
    const field = lyrics.current!;
    const next = addSection(d.lyrics, field.selectionStart, field.selectionEnd, name);
    if (next.text.length > 5000) return;
    update({lyrics: next.text});
    requestAnimationFrame(() => { field.focus(); field.setSelectionRange(next.cursor, next.cursor); });
  }
  async function useSaved(row?: SongVersion, part: "all" | "sound" | "lyrics" = "all") {
    if (busy || pending) return;
    if (canSave && !await confirm({
      title: part === "all" ? "Replace unsaved changes?" : part === "lyrics" ? "Replace current lyrics?" : "Replace current sound settings?",
      message: "Save a version first if you want to keep these edits. Earlier saved versions will stay in history.",
      confirmLabel: "Replace edits", destructive: true,
    })) return;
    if (!row) set({draft: emptyDraft, dirty: true});
    else if (part === "all") set({...openVersion(row), pinned: row.id !== head});
    else set(prev => reuseVersion(prev, row, part));
    save.reset();
    setResume(true);
    showHistory(false);
  }
  async function submit() {
    if (!info || busy || (pending ? expired(state.sentAt) : invalid || blocked)) return;
    review(true);
    try {
      const filing = pending ? "version" in pending && pending.organized : organized;
      if (!await confirm({
        title: pending ? "Check the previous request with Suno?" : "Generate two takes with Suno?",
        message: [d.title || "Untitled", d.model || "Suno default", d.duration && d.duration + "s"].filter(Boolean).join(" · ") +
          "\n\n" + (pending ? "Studio will resend the original settings with the same request ID. " : "") +
          (filing ? "New takes go to Studio Drafts and All Songs." : "New takes go directly to your Suno library without a workspace.") +
          " New generations use plan credits. You have " + info.credits + " credits remaining. Your project song stays unchanged.",
        confirmLabel: pending ? "Retry original request" : "Generate two takes",
      })) return;
      if (pending && expired(state.sentAt)) return;
      let request = pending;
      if (!request) {
        const version = !state.dirty && state.base ? state.base : (await save.mutateAsync(saveData).catch(() => null))?.id;
        if (!version) return;
        request = {version, idempotency_key: crypto.randomUUID(), confirmed: true, organized};
      }
      set(current => ({...current, pending: request, sentAt: current.sentAt ?? Date.now()}));
      generate.mutate(request);
    } finally { review(false); }
  }
  const editing = !busy && !pending;
  const stillWorking = !!ids?.length && connected && (!result.data || result.data.some(s => !["complete","error","failed"].includes(s.status)));
  return <dialog ref={dialog} onCancel={e => {e.preventDefault(); if (!busy) close();}}
    aria-labelledby="composer-title" className="m-auto max-h-[94dvh] w-[96vw] max-w-[970px] overflow-y-auto rounded-2xl border border-white/10 bg-surface-1 p-0 text-[13px] text-zinc-100 shadow-2xl backdrop:bg-black/80">
    <header className="flex items-center justify-between gap-3 border-b border-white/10 px-5 py-4">
      <div className="flex items-center gap-2"><AudioLines size={21} className="text-accent"/>
        <h2 className="text-lg font-semibold" id="composer-title">Create song</h2></div>
      <button type="button" aria-label="Close song editor" className="studio-button !p-2" disabled={busy} onClick={close}><X size={15}/></button>
    </header>
    <div className="space-y-4 p-5">
      <SunoConnection compact/>
      <div className="flex flex-wrap items-center gap-2 border-y border-white/10 py-3">
        <span className="mr-1 text-xs font-medium text-zinc-300">{state.base ? "V" + state.base : "New draft"}{canSave && " · edited"}</span>
        <input aria-label="Version note" maxLength={160} value={state.note ?? ""} disabled={!editing}
          onChange={e => set({...state, dirty: true, note: e.target.value})}
          placeholder="Version note · e.g. softer chorus" className="studio-input !w-auto min-w-0 flex-1"/>
        <button type="button" className="studio-button" disabled={!canSave || !editing}
          onClick={() => save.mutate(saveData)}><Save size={14}/>Save version</button>
        <button type="button" className="studio-button" aria-expanded={historyOpen}
          onClick={() => showHistory(!historyOpen)}><History size={14}/>History ({rows.length})</button>
        <button type="button" className="studio-button" disabled={!editing} onClick={() => useSaved()}><Plus size={14}/>New song</button>
      </div>
      {changedElsewhere && <p className="text-xs text-amber-200">V{head} is available in History. Your edits are still here. Saving creates a separate version.</p>}
      {historyOpen && <SunoHistory versions={rows} draft={d} disabled={!editing} organized={ready}
        onKeep={(version,id) => keep.mutate({version,id})} onUse={useSaved}/>}
      {(save.error || versions.error || newest.error || keep.error) && <p role="alert" className="text-xs text-amber-300">
        {save.error?.message || keep.error?.message || versions.error?.message || newest.error?.message}</p>}
      <fieldset disabled={!editing} className="grid min-w-0 items-start gap-5 md:grid-cols-[1.25fr_1fr]">
        <div className="min-w-0 space-y-3">
          <div className="flex rounded-lg bg-surface p-1" role="group" aria-label="Song mode">
            {([["lyrics","My lyrics"],["description","Song idea"],["instrumental","Instrumental"]] as const).map(([id,label]) =>
              <button key={id} type="button" aria-pressed={d.mode === id} onClick={() => update({mode:id})}
                className="flex-1 rounded-md py-2 text-xs font-medium text-zinc-400 hover:text-white aria-pressed:bg-surface-3 aria-pressed:text-accent">{label}</button>)}
          </div>
          <label className="block"><span className="studio-label">Title</span>
            <input maxLength={256} value={d.title} onChange={e => update({title:e.target.value})} placeholder="Untitled" className="studio-input"/></label>
          {d.mode === "lyrics" ? <div>
            <div className="studio-label flex justify-between"><label htmlFor="suno-lyrics">Lyrics</label><span>{d.lyrics.length} / 5,000</span></div>
            <textarea id="suno-lyrics" ref={lyrics} maxLength={5000} value={d.lyrics} className="studio-input !h-56 resize-y py-2 leading-6"
              placeholder={"[Verse 1]\nWrite the lines to sing here…\n\n[Chorus]\nAdd a hook…"} onChange={e => update({lyrics:e.target.value})}/>
            <div className="mt-1 flex flex-wrap gap-1">{["Intro","Verse","Pre-Chorus","Chorus","Bridge","Solo","Outro"].map(name =>
              <button type="button" key={name} onClick={() => section(name)} className="studio-button !px-2 !py-1">+ {name}</button>)}</div>
          </div> : d.mode === "description" ? <label className="block"><span className="studio-label">Song idea · Suno writes the lyrics</span>
            <textarea value={d.idea} maxLength={1500} className="studio-input !h-48 py-2 leading-6" placeholder="Language, story, point of view and emotional arc…" onChange={e => update({idea:e.target.value})}/></label>
            : <p className="rounded-lg bg-surface p-3 text-xs leading-5 text-zinc-400">Instrumental only. Describe the arrangement, dynamics and lead instruments in Style. Your lyrics stay in the draft.</p>}
          <label className="block"><span className="studio-label">Style and arrangement</span>
            <textarea maxLength={1000} className="studio-input !h-24 py-2 leading-5" value={d.style} onChange={e => update({style:e.target.value})}
              placeholder="Dark chamber folk, close baritone, brushed drums, sparse verses building to a full string chorus…"/></label>
          {d.mode !== "description" && <label className="block"><span className="studio-label">Exclude styles or sounds</span>
            <input disabled={!advanced} className="studio-input" maxLength={1000} value={d.exclude} placeholder="Auto-Tune, synth pads, crowd vocals…" onChange={e => update({exclude:e.target.value})}/></label>}
        </div>
        <div className="min-w-0 space-y-4">
          <div className="grid grid-cols-2 gap-3">
            <label><span className="studio-label">Model</span>
              <select className="studio-input" value={d.model} onChange={e => update({model:e.target.value})}>
                <option value="">Suno default</option>
                {d.model && !info?.models.includes(d.model) && <option disabled>{d.model}</option>}
                {info?.models.map(m => <option key={m}>{m}</option>)}
              </select></label>
            <label><span className="studio-label">Vocals</span>
              <select className="studio-input" disabled={!advanced || d.mode === "instrumental"} value={d.mode === "instrumental" ? "" : d.vocal}
                onChange={e => update({vocal:e.target.value as SunoDraft["vocal"]})}>
                <option value="">{d.mode === "instrumental" ? "None" : "Auto"}</option><option value="male">Male</option><option value="female">Female</option>
              </select></label>
            <label><span className="studio-label">Tempo · BPM</span><input type="number" min={20} max={300} placeholder="Auto" value={d.bpm} onChange={e => update({bpm:e.target.value})} className="studio-input"/></label>
            <label><span className="studio-label">Musical key</span><input placeholder="E minor" value={d.key} maxLength={40} onChange={e => update({key:e.target.value})} className="studio-input"/></label>
            <label><span className="studio-label">Length · seconds</span><input type="number" min={15} max={360} placeholder="Auto" value={d.duration} onChange={e => update({duration:e.target.value})} className="studio-input"/></label>
            <label><span className="studio-label">Duration</span>
              <select className="studio-input" disabled={!d.duration} value={d.strict && d.duration ? "strict" : "guide"} onChange={e => update({strict:e.target.value==="strict"})}>
                <option value="guide">Target</option><option value="strict">Strict</option>
              </select></label>
          </div>
          <p className="text-xs leading-5 text-zinc-400">Tempo, key and section labels guide the performance. Individual takes may vary.</p>
          {d.duration && d.strict && <p className="text-xs text-amber-300">Strict length cuts the audio at the limit, even mid-phrase.</p>}
          <div className="space-y-4 rounded-xl border border-white/10 bg-surface p-4">
            <div className="flex items-center justify-between">
              <h3 className="font-medium">Advanced controls</h3>
              <button type="button" className="flex items-center gap-1 text-xs text-accent" onClick={() => update({styleInfluence:null, weirdness:null, variety:null, ...(!advanced && {exclude:"", vocal:"" as const})})}><RotateCcw size={12}/>Auto</button>
            </div>
            {([["styleInfluence","Style influence",100,"Loose","Follow closely"],["weirdness","Weirdness",100,"Familiar","Experimental"],["variety","Variety",4,"Keep tags","Reinterpret tags"]] as const).map(([id,label,max,left,right]) =>
              <label className="block" key={id}>
                <span className="flex justify-between gap-2">{label}<span className="font-mono text-accent">{d[id] == null ? "Auto" : d[id]+(max===100?"%":"")}</span></span>
                <input aria-label={label} type="range" min={0} max={max} step={1} value={d[id] ?? max/2} disabled={!advanced && id !== "variety"} className="mt-2 block w-full"
                  onChange={e => update({[id]:Number(e.target.value)})}/>
                <span className="mt-1 flex justify-between text-[11px] text-zinc-400"><span>{left}</span><span>{right}</span></span>
              </label>)}
          </div>
          {!advanced && <p className="text-xs text-amber-300">Advanced controls are unavailable on this plan.</p>}
          <p className="text-xs leading-5 text-zinc-400">Suno creates two takes per request. Open a take in Suno to listen, then download your choice and upload it in the Song step. Download credits may apply.</p>
        </div>
      </fieldset>
      {!!ids?.length && connected && <div className="space-y-2 border-t border-white/10 pt-3">
        <h3 className="flex items-center gap-2 font-medium"><Music2 size={15} className="text-accent"/>Latest takes {state.base && "· V" + state.base}
          {stillWorking && result.isFetching && <Loader2 className="animate-spin" size={14}/>}</h3>
        {ids.map((id,i) => {
          const take = result.data?.find(s => s.id === id);
          return <div key={id} className="rounded-lg border border-white/10 bg-surface px-3 py-2 text-xs">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span>Take {current?.takes.find(t => t.id === id)?.number ?? i+1} · {take?.title || "Untitled"} · {take?.status || "Waiting for Suno…"}</span>
              <div className="flex items-center gap-3">
              {take?.url && <a className="inline-flex items-center gap-1 text-accent" href={take.url} target="_blank" rel="noreferrer">Listen on Suno <ArrowUpRight size={13}/></a>}
              {current && <KeepTake kept={!!current.takes.find(t => t.id === id)?.kept} disabled={!editing}
                onKeep={ready && take?.url ? () => keep.mutate({version: current.id, id}) : undefined}/>}
              </div>
            </div>
            {take?.warning && <p className="mt-1 text-amber-300">{take.warning}</p>}
          </div>;
        })}
        {result.isError && <p className="text-xs text-amber-300">{result.error.message} <button type="button" className="underline" onClick={() => result.refetch()}>Check again</button></p>}
        {stillWorking && !result.isError && <button className="text-xs text-zinc-400 underline" type="button" onClick={() => setResume(!resume)}>{resume ? "Pause status checks" : "Resume status checks"}</button>}
      </div>}
      {pending && !generate.isPending && <div className="space-y-1 rounded-lg bg-amber-300/10 p-3 text-xs text-amber-200" role="alert">
        <p>{expired(state.sentAt) ? "The retry window expired. Check your Suno library before starting another generation." :
          generate.error?.message || "A previous request has no saved result. Check your Suno library before retrying."}</p>
        <button type="button" className="underline" onClick={() => {set(current => ({...current, pending: undefined, sentAt: undefined})); generate.reset();}}>Return to editing without retrying</button>
      </div>}
    </div>
    <footer className="sticky bottom-0 flex flex-wrap items-center justify-between gap-3 border-t border-white/10 bg-surface-1 px-5 py-3">
      <div className="text-xs leading-5 text-zinc-400">
        <p>{temporary ? "Browser storage unavailable" : canSave ? "Edits in this browser · Save version to share with chat" :
          state.base ? "Saved in Studio · Available in chat" : "Save versions locally to work with chat"}</p>
        <p className="text-zinc-300">{!connected ? "Connect Suno to generate." : !pending && invalid ? invalid : info?.credits === 0 ? "No credits remaining." :
          !pending && blocked ? "Enable and set up workspaces above, or uncheck Studio Drafts." : ""}</p>
      </div>
      <div className="flex flex-wrap items-center gap-3">
      {connected && !pending && <label className="flex items-center gap-2 text-xs text-zinc-300">
        <input type="checkbox" checked={organized} disabled={!editing} onChange={e => organize(e.target.checked)}/>Studio Drafts
      </label>}
      <button type="button" className="studio-primary" onClick={submit} disabled={!info || status.data?.pending || busy || (pending ? expired(state.sentAt) : !!invalid || blocked || info.credits === 0)}>
        {generate.isPending ? <Loader2 size={16} className="animate-spin"/> : <AudioLines size={16}/>}
        {generate.isPending ? "Sending…" : pending ? "Review retry" : "Generate two takes"}
      </button>
      </div>
    </footer>
  </dialog>;
}
