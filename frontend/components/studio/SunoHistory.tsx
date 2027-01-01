"use client";
import {useState} from "react";
import {useQuery} from "@tanstack/react-query";
import {ArrowUpRight, Star} from "lucide-react";
import {api} from "@/lib/api";
import {draftChanges, songStyle, type SongVersion, type SunoDraft, type VersionSummary} from "@/lib/suno";

export function KeepTake({kept, onKeep, disabled}: {kept: boolean; onKeep?: () => void; disabled: boolean}) {
  if (!kept && !onKeep) return null;
  return <button type="button" className="inline-flex items-center gap-1 text-xs text-amber-200 disabled:cursor-default"
    disabled={kept || disabled} onClick={onKeep} title={kept ? "In Studio Keepers" : "Move this take to Studio Keepers on Suno"}>
    <Star size={13} fill={kept ? "currentColor" : "none"}/>{kept ? "Kept" : "Keep"}
  </button>;
}

type Props = {
  versions: VersionSummary[]; draft: SunoDraft; disabled: boolean; organized: boolean;
  onKeep: (version: number, id: string) => void;
  onUse: (row: SongVersion, part: "all" | "sound" | "lyrics") => void;
};

export default function SunoHistory({versions, draft, disabled, organized, onKeep, onUse}: Props) {
  const [id, select] = useState<number>();
  const [keptOnly, filter] = useState(false);
  const rows = keptOnly ? versions.filter(row => row.takes.some(t => t.kept)) : versions;
  const row = rows.find(v => v.id === id) ?? rows[0];
  const preview = useQuery({queryKey: ["suno", "version", row?.id], queryFn: () => api.suno.version(row.id),
    enabled: !!row, staleTime: Infinity, retry: false});
  const v = preview.data;
  const changes = v && draftChanges(v.draft, draft);
  return <section className="space-y-3 rounded-xl border border-white/10 bg-surface p-3 text-xs">
    <div className="flex items-center justify-between gap-3">
      <h3 className="font-medium">Song versions</h3>
      <label className="flex items-center gap-2"><input type="checkbox" checked={keptOnly}
        onChange={e => filter(e.target.checked)}/>Keepers only</label>
    </div>
    {!row ? <p className="text-zinc-400">{keptOnly ? "No takes marked Keep yet." : "Save lyrics or settings to start your history."}</p> :
    <div className="grid min-w-0 gap-4 md:grid-cols-[2fr_3fr]">
      <div className="max-h-64 space-y-1 overflow-y-auto">
        {rows.map(r => <button key={r.id} type="button" aria-pressed={row.id===r.id} onClick={() => select(r.id)}
          className="block w-full space-y-1 rounded-lg px-3 py-2 text-left hover:bg-white/5 aria-pressed:bg-accent/15">
          <span className="block truncate font-medium"><span className="mr-2 text-accent">V{r.id}</span>{r.title || "Untitled"}</span>
          {r.note && <span className="block truncate text-zinc-300">{r.note}</span>}
          <span className="block text-[11px] text-zinc-400">{new Date(r.created_at).toLocaleString()} · {r.takes.length ? r.takes.length + " takes" : "Draft"}
            {r.base && " · from V" + r.base}</span>
        </button>)}
      </div>
      {v ? <div className="min-w-0 space-y-2">
        <p className="text-zinc-400">{changes?.length ? "Different from editor · " + changes.join(", ") : "Matches editor"}</p>
        <div className="max-h-36 space-y-2 overflow-auto break-words rounded-lg bg-surface-1 p-3 leading-5">
          {v.note && <p className="text-accent">{v.note}</p>}
          <p className="text-zinc-300">{[songStyle(v.draft), v.draft.model, v.draft.vocal, v.draft.duration && v.draft.duration+"s"].filter(Boolean).join(" · ")}</p>
          <p className="whitespace-pre-wrap">{v.draft.mode === "instrumental" ? "Instrumental" : v.draft.mode === "description" ? v.draft.idea : v.draft.lyrics}</p>
        </div>
        <div className="flex flex-wrap gap-2">
          <button type="button" className="studio-button" disabled={disabled} onClick={() => onUse(v,"all")}>Load V{v.id}</button>
          <button type="button" className="studio-button" disabled={disabled || !v.draft.lyrics} onClick={() => onUse(v,"lyrics")}>Use lyrics</button>
          <button type="button" className="studio-button" disabled={disabled} onClick={() => onUse(v,"sound")}>Use settings</button>
        </div>
        <div className="flex flex-wrap gap-3">{row.takes.map(take => (!keptOnly || take.kept) &&
          <div key={take.id} className="flex items-center gap-2 rounded-lg bg-surface-2 px-2 py-1.5">
            <a className="inline-flex items-center gap-1 text-accent" target="_blank" rel="noreferrer" href={"https://suno.com/song/"+take.id}>
              Take {take.number}<ArrowUpRight size={12}/></a>
            <KeepTake disabled={disabled} kept={take.kept} onKeep={organized ? () => onKeep(row.id, take.id) : undefined}/>
          </div>)}</div>
      </div> : <p className="text-zinc-400">{preview.error?.message || "Loading version…"}</p>}
    </div>}
  </section>;
}
