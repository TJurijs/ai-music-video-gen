"use client";
import { Fragment, useState } from "react";
import { ChevronDown, Search } from "lucide-react";
import type { ModelsConfig, Project, Scene, VideoModel } from "@/lib/types";
import { videoCapabilityRoutes, videoProviderLabel, videoRate } from "@/lib/videoModels";
import { matchesCapabilityFilters, comparisonResolution } from "@/lib/modelComparison";

const modeName = { frame: "First frame", character: "Characters", audio: "Song reference" };
const field = "w-full rounded-lg border border-white/10 bg-surface px-2.5 py-2 text-xs text-zinc-200 outline-none focus:border-accent";
function lengths(values: number[]) {
  const sorted = [...values].sort((a, b) => a - b);
  return !sorted.length ? "—" : sorted.length === sorted.at(-1)! - sorted[0] + 1 ? `${sorted[0]}–${sorted.at(-1)}s` : sorted.map(v => `${v}s`).join(", ");
}
function guardrail(model: VideoModel) {
  const h = model.history;
  return !h?.provider_attempts ? "No history" : h.policy_rejections ? `${h.policy_rejections}/${h.provider_attempts} refused` : h.possible_policy_rejections ? "Possible filtering" : `0/${h.provider_attempts} refused`;
}
function Flag({ yes, label }: { yes: boolean; label: string }) {
  return <span aria-label={`${label}: ${yes ? "supported" : "unavailable"}`} className={yes ? "text-emerald-300" : "text-zinc-600"}>{yes ? "✓" : "—"}</span>;
}

export default function VideoModelCheatSheet({ models, project }: { models: ModelsConfig; project?: Project; scenes?: Scene[] }) {
  const [search, setSearch] = useState("");
  const [provider, setProvider] = useState("all");
  const [quality, setQuality] = useState("all");
  const [aspect, setAspect] = useState("all");
  const [price, setPrice] = useState("");
  const [duration, setDuration] = useState("");
  const [first, setFirst] = useState(false);
  const [last, setLast] = useState(false);
  const [characters, setCharacters] = useState(false);
  const [audio, setAudio] = useState(false);
  const [policy, setPolicy] = useState("all");
  const [usage, setUsage] = useState("all");
  const [sort, setSort] = useState("used");
  const [expanded, setExpanded] = useState<string | null>(null);
  const [chosenModes, setChosenModes] = useState<Record<string, string>>({});
  const all = Object.entries(models.video);
  const resolutions = Array.from(new Set(all.flatMap(([, m]) => videoCapabilityRoutes(m).flatMap(r => r.resolutions)))).sort((a, b) => (a === "4K" ? 2160 : parseInt(a)) - (b === "4K" ? 2160 : parseInt(b)));
  const aspects = Array.from(new Set(all.flatMap(([, m]) => videoCapabilityRoutes(m).flatMap(r => r.aspects))));
  const filters = { provider, quality, aspect, first, last, characters, audio, duration: duration ? Number(duration) : undefined };
  const rows = all.flatMap(([key, model]) => {
    if (!`${model.name} ${key}`.toLowerCase().includes(search.toLowerCase())) return [];
    const h = model.history;
    if (usage === "used" && !h?.provider_attempts || usage === "new" && h?.provider_attempts || usage === "project" && !h?.projects.some(p => p.id === project?.id)) return [];
    if (policy === "refusals" && !h?.policy_rejections || policy === "none" && h?.guardrail_status !== "none_observed" || policy === "unknown" && h?.provider_attempts) return [];
    const routes = videoCapabilityRoutes(model).filter(route => {
      if (!matchesCapabilityFilters(route, filters)) return false;
      const rate = videoRate(model, comparisonResolution(route, quality), route.audioReference, route.mode === "character");
      return price === "" || rate != null && rate * 60 <= Number(price);
    });
    if (!routes.length) return [];
    const route = routes.find(r => r.mode === chosenModes[key]) || routes[0];
    const resolution = comparisonResolution(route, quality);
    const rate = videoRate(model, resolution, route.audioReference, route.mode === "character");
    return [{ key, model, routes, route, resolution, rate }];
  }).sort((a, b) => sort === "name" ? a.model.name.localeCompare(b.model.name) : sort === "price" ? (a.rate ?? Infinity) - (b.rate ?? Infinity) : (b.model.history?.provider_attempts || 0) - (a.model.history?.provider_attempts || 0));
  const reset = () => { setSearch(""); setProvider("all"); setQuality("all"); setAspect("all"); setPrice(""); setDuration(""); setFirst(false); setLast(false); setCharacters(false); setAudio(false); setPolicy("all"); setUsage("all"); setSort("used"); };
  return <div className="space-y-3">
    <div className="grid grid-cols-2 gap-2 md:grid-cols-6">
      <label className="col-span-2 text-[11px] text-zinc-400 md:col-span-2">Find a model<span className="relative mt-1 block"><Search className="absolute left-2.5 top-2.5 h-3.5 w-3.5 text-zinc-500" /><input autoFocus aria-label="Find a model" value={search} onChange={e => setSearch(e.target.value)} placeholder="Name or model…" className={`${field} pl-8`} /></span></label>
      <label className="text-[11px] text-zinc-400">Provider<select aria-label="Model provider filter" value={provider} onChange={e => setProvider(e.target.value)} className={`${field} mt-1`}><option value="all">All providers</option><option value="openrouter">OpenRouter</option><option value="fal">fal</option><option value="heygen">HeyGen</option></select></label>
      <label className="text-[11px] text-zinc-400">Resolution<select aria-label="Model quality filter" value={quality} onChange={e => setQuality(e.target.value)} className={`${field} mt-1`}><option value="all">Any resolution</option>{resolutions.map(r => <option key={r}>{r}</option>)}</select></label>
      <label className="text-[11px] text-zinc-400">Max $ / minute<input aria-label="Maximum price per minute" type="number" min={0} step={0.5} placeholder="No limit" value={price} onChange={e => setPrice(e.target.value)} className={`${field} mt-1`} /></label>
      <label className="text-[11px] text-zinc-400">Scene length · seconds<input aria-label="Required scene length" type="number" min={1} max={60} placeholder="Any length" value={duration} onChange={e => setDuration(e.target.value)} className={`${field} mt-1`} /></label>
    </div>
    <div className="flex flex-wrap items-center gap-x-4 gap-y-2 rounded-lg border border-white/10 bg-white/[0.02] px-3 py-2.5 text-xs">
      <span className="text-zinc-500">Required inputs</span>
      {([{ label: "First frame", value: first, set: setFirst }, { label: "Last frame", value: last, set: setLast }, { label: "Character references", value: characters, set: setCharacters }, { label: "Audio reference", value: audio, set: setAudio }]).map(item => <label key={item.label} className="flex cursor-pointer items-center gap-1.5 text-zinc-300"><input type="checkbox" checked={item.value} onChange={e => item.set(e.target.checked)} className="accent-violet-500" />{item.label}</label>)}
    </div>
    <div className="flex flex-wrap items-center gap-2">
      <select aria-label="Aspect ratio filter" value={aspect} onChange={e => setAspect(e.target.value)} className={`${field} !w-auto`}><option value="all">All formats</option>{aspects.map(a => <option key={a}>{a}</option>)}</select>
      <select aria-label="Generation history filter" value={usage} onChange={e => setUsage(e.target.value)} className={`${field} !w-auto`}><option value="all">All usage</option><option value="used">Used before</option><option value="new">No provider history</option>{project && <option value="project">Used in this project</option>}</select>
      <select aria-label="Guardrail history filter" value={policy} onChange={e => setPolicy(e.target.value)} className={`${field} !w-auto`}><option value="all">All guardrail histories</option><option value="refusals">Policy refusals recorded</option><option value="none">No recorded refusals</option><option value="unknown">No history</option></select>
      <select aria-label="Model sort order" value={sort} onChange={e => setSort(e.target.value)} className={`${field} !w-auto`}><option value="used">Most used</option><option value="price">Price: low to high</option><option value="name">Name</option></select>
      <span className="ml-auto text-xs text-zinc-500" aria-live="polite">{rows.length} of {all.length} models</span><button onClick={reset} className="text-xs text-violet-300 hover:underline">Reset filters</button>
    </div>
    <div className="overflow-x-auto rounded-xl border border-white/10">
      <table className="w-full min-w-[1020px] border-collapse text-left text-xs">
        <thead className="bg-black/20 text-[10px] uppercase tracking-wide text-zinc-500"><tr>{["Model", "Provider / mode", "First", "Last", "Characters", "Audio ref.", "Lengths", "Resolution", "USD / min", "Guardrails"].map(label => <th key={label} scope="col" className="whitespace-nowrap px-3 py-3 font-medium">{label}</th>)}</tr></thead>
        <tbody>{rows.map(({ key, model: m, routes, route, resolution, rate }) => <Fragment key={key}>
          <tr className="border-t border-white/[0.06] hover:bg-white/[0.03]">
            <th scope="row" className="whitespace-nowrap px-3 py-3 font-medium text-zinc-100"><button aria-expanded={expanded === key} aria-label={`Details for ${m.name}`} onClick={() => setExpanded(expanded === key ? null : key)} className="flex items-center gap-2 text-left"><ChevronDown className={`h-3 w-3 shrink-0 text-zinc-500 ${expanded === key ? "rotate-180" : ""}`} />{m.name.replace(" · fal", "")}</button></th>
            <td className="whitespace-nowrap px-3 py-2 text-violet-200">{routes.length > 1 ? <select aria-label={`Mode for ${m.name}`} value={route.mode} onChange={e => setChosenModes({ ...chosenModes, [key]: e.target.value })} className="max-w-40 rounded border border-white/10 bg-surface px-1.5 py-1.5 text-[11px]">{routes.map(r => <option key={r.mode} value={r.mode}>{videoProviderLabel(r.provider)} · {modeName[r.mode]}</option>)}</select> : `${videoProviderLabel(route.provider)} · ${route.maxCharacters ? "Frames + Elements" : modeName[route.mode]}`}</td>
            <td className="px-3 py-3"><Flag yes={route.firstFrame} label="First frame" /></td><td className="px-3 py-3"><Flag yes={route.lastFrame} label="Last frame" /></td>
            <td className="whitespace-nowrap px-3 py-3 text-zinc-300">{!route.characterReferences ? <Flag yes={false} label="Character references" /> : route.maxCharacters ? `≤${route.maxCharacters} · 2–4 views` : route.maxReferenceImages != null ? `≤${route.maxReferenceImages} images` : "Yes · limit unknown"}</td>
            <td className="px-3 py-3"><Flag yes={route.audioReference} label="Audio reference" /></td><td className="whitespace-nowrap px-3 py-3 text-zinc-300">{lengths(route.durations)}</td>
            <td className="whitespace-nowrap px-3 py-3 text-zinc-400" title={`Available: ${route.resolutions.join(", ")}`}>{resolution}{route.resolutions.length > 1 && quality === "all" ? ` +${route.resolutions.length - 1}` : ""}</td>
            <td className="whitespace-nowrap px-3 py-3 font-mono text-emerald-300">{rate == null ? "—" : `$${(rate * 60).toFixed(2)}`}</td><td className={`whitespace-nowrap px-3 py-3 text-[11px] ${m.history?.policy_rejections ? "text-amber-300" : "text-zinc-500"}`}>{guardrail(m)}</td>
          </tr>
          {expanded === key && <tr className="border-t border-white/5 bg-black/15"><td colSpan={10} className="space-y-2 px-6 py-4 text-xs leading-relaxed text-zinc-400"><p className="text-zinc-200">{route.referenceNote}</p><p>Formats: {route.aspects.join(" · ")} · Resolutions: {route.resolutions.join(" · ")}. Price shown for {resolution}{duration && rate != null ? ` · ${duration}s estimate: $${(Number(duration) * rate).toFixed(2)}` : ""}.</p><ul className="list-disc space-y-1 pl-4">{route.restrictions.map(note => <li key={note}>{note}</li>)}</ul><p>{m.note}</p><p>{m.audio_note}</p><p>History: {m.history?.completed || 0} completed jobs; {guardrail(m)}. {m.history?.evidence_note} Projects: {m.history?.projects.map(p => p.name).join(", ") || "None yet"}.</p></td></tr>}
        </Fragment>)}</tbody>
      </table>
      {!rows.length && <p role="status" className="p-8 text-center text-sm text-zinc-400">No connected mode supports all selected inputs and filters.</p>}
    </div>
    <p className="text-[11px] leading-relaxed text-zinc-500">Selected input filters must work together in the same mode. USD/min is a 60-second price equivalent at the displayed resolution; models render the listed shorter lengths. Audio reference means your uploaded song, not generated sound. Guardrails reflect saved model history, not a promise of acceptance.</p>
  </div>;
}
