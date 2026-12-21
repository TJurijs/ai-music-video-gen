"use client";
import { imagePriceLabel } from "@/lib/imageModels";
import { assistantRates } from "@/lib/assistants";
import { Fragment, useState } from "react";
import { ChevronDown, Search } from "lucide-react";
import type { LibraryProps } from "../../ModelsButton";
import type { ModelsConfig, VideoModel } from "@/lib/types";
import { billableVideoSeconds, videoCapabilityRoutes, videoProviderLabel, videoRate } from "@/lib/videoModels";
import { matchesCapabilityFilters, comparisonResolution, describeRoute, modeLabel, lengthLabel, allowsLooseImages, songRole, suggestedRoute, routeRole } from "@/lib/modelComparison";

const resolutionHeight = (r: string) => r.toLowerCase() === "4k" ? 2160 : r.toLowerCase() === "2k" ? 1440 : parseInt(r);
const field = "studio-input !h-8";
type Props = LibraryProps & { models: ModelsConfig; close: () => void };
function OtherModels({models,modelsKind,onPickImage,onPickLLM,close}:Props) {
  const [search, setSearch] = useState("");
  const [refs, setRefs] = useState("");
  const image = modelsKind === "image";
  const list = Object.entries(image ? models.image : models.llm).filter(([key, value]) =>
    value.available !== false && (key + " " + (value.provider ?? "openrouter") + " " + value.name + " " + (value.note || "") + " " + (value.role || "")).toLowerCase().includes(search.trim().toLowerCase())
    && (!image || !Number(refs) || (models.image[key]?.max_reference_images ?? 0) >= Number(refs)));
  const pick = image ? onPickImage : onPickLLM;
  return <div className="space-y-4">
    <div className="flex flex-wrap gap-3">
      <label className="min-w-0 basis-full text-xs text-zinc-400 sm:flex-1">Find a model<input className="studio-input mt-1" value={search} onChange={e=>setSearch(e.target.value)} placeholder="Search name or purpose" /></label>
      {image && <label className="w-full text-xs text-zinc-400 sm:w-48">Minimum references<input className="studio-input mt-1" type="number" min={0} step={1} placeholder="Any" value={refs} onChange={e=>setRefs(e.target.value)} /></label>}
    </div>
    <div className="divide-y divide-white/10 rounded-xl border border-white/10">
      {list.map(([key,m])=>{
        const info=image ? models.image[key] : undefined;
        return <div key={key} className="flex flex-wrap items-center gap-x-5 gap-y-2 px-4 py-3 text-[13px]">
          <div className="w-full sm:w-56"><div className="font-semibold">{m.name}</div>
            <div className="mt-1 text-xs text-zinc-400">{m.provider === "codex" ? "ChatGPT via Codex" : "OpenRouter"} · {image ? [info?.resolution,info?.quality].filter(Boolean).join(" ") || "Image" : "Planning"}</div>
          </div>
          <div className="min-w-[10rem] flex-1 text-zinc-300">{m.role || m.note || (image ? "Stills and portraits" : "Scene plans and prompts")}
            {m.role && m.note && <details className="mt-1 text-xs text-zinc-400"><summary className="cursor-pointer">Details</summary>{m.note}</details>}
          </div>
          {info && <><div className="w-32 text-xs text-zinc-300">{!info.supports_reference_images ? "Text only" : info.max_reference_images ? "Up to " + info.max_reference_images + " images" : "Refs · limit unknown"}</div>
            <div className="w-32 font-mono text-xs text-emerald-300">{imagePriceLabel(info)}{info.billing !== "plan" && " / still"}{info.price_per_reference ? <div>+${info.price_per_reference} / ref</div> : null}
              {info.billing === "tokens" && <div className="font-sans text-zinc-400">Token pricing</div>}</div></>}
          {!image && <div className="text-xs tabular-nums text-emerald-300">{assistantRates(models.llm[key])}</div>}
          {pick && <button className="studio-button" type="button" disabled={m.available===false} onClick={()=>{pick(key);close();}}>Use model</button>}
        </div>;
      })}
      {!list.length && <p className="p-6 text-sm text-zinc-400">No matches. Check the name or reduce the reference count.</p>}
    </div>
  </div>;
}

function guardrail(model: VideoModel) {
  const h = model.history;
  return !h?.provider_attempts ? "No history" : h.policy_rejections ? `${h.policy_rejections}/${h.provider_attempts} refused` : h.possible_policy_rejections ? "Possible filtering" : `0/${h.provider_attempts} refused`;
}
function Flag({ yes, label, guided }: { yes: boolean; label: string; guided?: boolean }) {
  if (guided && yes) return <span aria-label={`${label}: guided by reference`} title="Composition guide from the supplied image" className="text-accent">Guide</span>;
  return <span aria-label={`${label}: ${yes ? "supported" : "unavailable"}`} className={yes ? "text-emerald-300" : "text-zinc-600"}>{yes ? "✓" : "—"}</span>;
}

export default function VideoModelCheatSheet(props: Props) {
  return props.modelsKind && props.modelsKind !== "video" ? <OtherModels {...props}/> : <VideoModels {...props}/>;
}

function VideoModels({ models, project, onPickVideo, close, sceneLength, defaultModeOnly }: Props) {
  const [search, setSearch] = useState("");
  const [provider, setProvider] = useState("all");
  const [quality, setQuality] = useState("all");
  const [aspect, setAspect] = useState(onPickVideo && project ? project.aspect_ratio : "all");
  const [price, setPrice] = useState("");
  const [duration, setDuration] = useState(sceneLength ? String(Math.round(sceneLength)) : "");
  const [first, setFirst] = useState(false);
  const [last, setLast] = useState(false);
  const [characters, setCharacters] = useState(false);
  const [audio, setAudio] = useState(false);
  const [images, setImages] = useState(false);
  const [exact, setExact] = useState(false);
  const [entering, setEntering] = useState(false);
  const [drive, setDrive] = useState(false);
  const [policy, setPolicy] = useState("all");
  const [usage, setUsage] = useState("all");
  const [sort, setSort] = useState("role");
  const [expanded, setExpanded] = useState<string | null>(null);
  const [showFilters,setShowFilters] = useState(false);
  const [chosenModes, setChosenModes] = useState<Record<string, string>>({});
  const all = Object.entries(models.video).filter(([, m]) => m.available !== false);
  const hasGuides = all.some(([, m]) => videoCapabilityRoutes(m).some(r => r.frameAnchoring === "guided"));
  const resolutions = Array.from(new Set(all.flatMap(([, m]) => videoCapabilityRoutes(m).flatMap(r => r.resolutions.map(r => r.toLowerCase()==="4k" ? "4K" : r))))).sort((a, b) => resolutionHeight(a) - resolutionHeight(b));
  const aspects = Array.from(new Set(all.flatMap(([, m]) => videoCapabilityRoutes(m).flatMap(r => r.aspects))));
  const filters = { provider, quality, aspect, first, last, characters, audio, images, exact, entering, drive, duration: duration ? Number(duration) : undefined };
  const rows = all.flatMap(([key, model]) => {
    if (![model.name, key, model.role, model.category, model.tagline].join(" ").toLowerCase().includes(search.trim().toLowerCase())) return [];
    const h = model.history;
    if (usage === "used" && !h?.provider_attempts || usage === "new" && h?.provider_attempts || usage === "project" && !h?.projects.some(p => p.id === project?.id)) return [];
    if (policy === "refusals" && !h?.policy_rejections || policy === "none" && h?.guardrail_status !== "none_observed" || policy === "unknown" && h?.provider_attempts) return [];
    const routes = videoCapabilityRoutes(model).filter(route => {
      if (defaultModeOnly && route.mode !== (model.requires_audio_input ? "audio" : "frame")) return false;
      if (!matchesCapabilityFilters(route, filters)) return false;
      const rate = videoRate(model, comparisonResolution(route, quality), route.audioReference, route.mode === "character", filters.duration);
      return price === "" || rate != null && Number((rate * 60).toFixed(6)) <= Number(price);
    });
    if (!routes.length) return [];
    const route = suggestedRoute(model, routes, chosenModes[key]);
    const resolution = comparisonResolution(route, quality);
    const rate = videoRate(model, resolution, route.audioReference, route.mode === "character", filters.duration);
    return [{ key, model, routes, route, resolution, rate }];
  }).sort((a, b) => {
    if (sort === "name") return a.model.name.localeCompare(b.model.name);
    if (sort === "price") return (a.rate ?? Infinity) - (b.rate ?? Infinity);
    if (sort === "used") return (b.model.history?.provider_attempts || 0) - (a.model.history?.provider_attempts || 0);
    return 0; // Keep the curated order sent by the server.
  });
  const reset = () => { setSearch(""); setProvider("all"); setQuality("all"); setAspect("all"); setPrice(""); setDuration(""); setFirst(false); setLast(false); setCharacters(false); setAudio(false); setExact(false); setImages(false); setEntering(false); setDrive(false); setPolicy("all"); setUsage("all"); setSort("role"); setChosenModes({}); };
  return <div className="space-y-2">
    <div className="rounded-lg bg-white/[0.04] px-2.5 py-1.5 text-xs leading-relaxed text-zinc-300">
      <b className="text-zinc-100">Song</b> sends the scene’s audio. A driving track guides timing more closely. {all.some(([,m]) => videoCapabilityRoutes(m).some(r => r.voiceReference)) ? "" : "No connected mode accepts a separate voice sample."} Export uses your original song.
    </div>
    <button className="studio-button w-full justify-between md:hidden" type="button" onClick={()=>setShowFilters(!showFilters)} aria-expanded={showFilters}>{showFilters ? "Hide filters" : "Search & filter"} · {rows.length} of {all.length} models <ChevronDown className="h-4 w-4"/></button>
    <div className={`space-y-2 ${showFilters ? "" : "hidden md:block"}`}>
    <div className="grid grid-cols-2 gap-2 md:grid-cols-6">
      <label className="col-span-2 text-[11px] text-zinc-400 md:col-span-2">Find a model<span className="relative mt-1 block"><Search className="absolute left-2.5 top-2.5 h-3.5 w-3.5 text-zinc-500" /><input autoFocus aria-label="Find a model" value={search} onChange={e => setSearch(e.target.value)} placeholder="Name or purpose…" className={`${field} !pl-8`} /></span></label>
      <label className="text-[11px] text-zinc-400">Provider<select aria-label="Model provider filter" value={provider} onChange={e => setProvider(e.target.value)} className={`${field} mt-1`}><option value="all">All providers</option><option value="openrouter">OpenRouter</option><option value="fal">fal</option></select></label>
      <label className="text-[11px] text-zinc-400">Resolution<select aria-label="Model quality filter" value={quality} onChange={e => setQuality(e.target.value)} className={`${field} mt-1`}><option value="all">Any resolution</option>{resolutions.map(r => <option key={r}>{r}</option>)}</select></label>
      <label className="text-[11px] text-zinc-400">Max $ / minute<input aria-label="Maximum price per minute" type="number" min={0} step={0.5} placeholder="No limit" value={price} onChange={e => setPrice(e.target.value)} className={`${field} mt-1`} /></label>
      <label className="text-[11px] text-zinc-400">Scene length · seconds<input aria-label="Required scene length" type="number" min={1} step={1} placeholder="Any length" value={duration} onChange={e => setDuration(e.target.value)} className={`${field} mt-1`} /></label>
    </div>
    <div className="flex flex-wrap items-center gap-x-4 gap-y-2 rounded-lg border border-white/10 bg-white/[0.02] px-2.5 py-2.5 text-xs">
      <span className="font-medium text-zinc-200">Must support</span>
      {[
        {label:"First frame", value:first, set:setFirst}, {label:"Last frame", value:last, set:setLast},
        ...(hasGuides ? [{label:"Frame anchors only", value:exact, set:setExact}] : []), {label:"Character refs", value:characters,set:setCharacters},
        {label:"Single image / location", value:images,set:setImages}, {label:"Characters enter later",value:entering,set:setEntering},
        {label:"Song input",value:audio,set:setAudio}, {label:"Audio driven",value:drive,set:setDrive}
      ].map(item=><label key={item.label} className="flex cursor-pointer items-center gap-1.5 text-zinc-300"><input type="checkbox" checked={item.value} onChange={e=>item.set(e.target.checked)}/>{item.label}</label>)}
    </div>
    <div className="flex flex-wrap items-center gap-2">
      <select aria-label="Aspect ratio filter" value={aspect} onChange={e => setAspect(e.target.value)} className={`${field} !w-auto`}><option value="all">All formats</option>{aspects.map(a => <option key={a}>{a}</option>)}</select>
      <select aria-label="Generation history filter" value={usage} onChange={e => setUsage(e.target.value)} className={`${field} !w-auto`}><option value="all">All usage</option><option value="used">Used before</option><option value="new">No provider history</option>{project && <option value="project">Used in this project</option>}</select>
      <select aria-label="Guardrail history filter" value={policy} onChange={e => setPolicy(e.target.value)} className={`${field} !w-auto`}><option value="all">All guardrail histories</option><option value="refusals">Policy refusals recorded</option><option value="none">No recorded refusals</option><option value="unknown">No history</option></select>
      <select aria-label="Model sort order" value={sort} onChange={e => setSort(e.target.value)} className={`${field} !w-auto`}><option value="role">By purpose</option><option value="used">Most used</option><option value="price">Lowest price</option><option value="name">Name</option></select>
      <span className="ml-auto text-xs text-zinc-500" aria-live="polite">{rows.length} of {all.length} models</span><button type="button" onClick={reset} className="text-xs text-accent hover:underline">Reset filters</button>
    </div>
    </div>
    <div className="overflow-x-auto rounded-xl border border-white/10">
      <table className="studio-comparison w-full min-w-[1020px] border-collapse text-left text-xs">
        <thead className="bg-black/20 text-[10px] uppercase tracking-wide text-zinc-500"><tr>{["Model", "Provider & mode", "First", "Last", "Characters", "Loose images", "Song", "Length", "Quality", "USD / min", ...(onPickVideo ? ["Select"] : [])].map(label => <th key={label} scope="col" className="whitespace-nowrap px-2.5 py-3 font-medium">{label}</th>)}</tr></thead>
        <tbody>{rows.map(({ key, model: m, routes, route, resolution, rate }) => <Fragment key={key}>
          <tr className="border-t border-white/[0.06] hover:bg-white/[0.03]">
            <th scope="row" className="whitespace-nowrap px-2.5 py-2 font-medium text-zinc-100"><button type="button" aria-expanded={expanded === key} title={m.tagline} aria-label={`Details for ${m.name}`} onClick={() => setExpanded(expanded === key ? null : key)} className="flex items-center gap-2 text-left"><ChevronDown className={`h-3 w-3 shrink-0 text-zinc-500 ${expanded === key ? "rotate-180" : ""}`} />
              <span>{m.name.replace(" · fal", "")}<span className="block text-[11px] font-normal text-zinc-400">{routeRole(m, route)}</span></span>
            </button></th>
            <td className="whitespace-nowrap px-2.5 py-2 text-zinc-300">
              {routes.length > 1 ? <select aria-label={`Mode for ${m.name}`} value={route.mode} onChange={e=>setChosenModes({...chosenModes,[key]:e.target.value})} className="max-w-full rounded border border-white/15 bg-surface-2 px-1.5 py-1.5 text-xs text-accent">
                {routes.map(r=><option key={r.mode} value={r.mode}>{videoProviderLabel(r.provider)} · {modeLabel(r)}</option>)}
              </select> : <span>{videoProviderLabel(route.provider)} · {modeLabel(route)}</span>}
            </td>
            <td data-label="First" className="px-2.5 py-2"><Flag yes={route.firstFrame} label="First frame" guided={route.frameAnchoring === "guided"} /></td>
            <td data-label="Last" className="px-2.5 py-2"><Flag yes={route.lastFrame && (!route.endFrameMaxSeconds || !filters.duration || filters.duration <= route.endFrameMaxSeconds)} label="Last frame" guided={route.frameAnchoring === "guided"} />{route.endFrameMaxSeconds && <span className="pl-1 text-[11px] text-zinc-400">≤{route.endFrameMaxSeconds}s</span>}</td>
            <td data-label="Cast" className="whitespace-nowrap px-2.5 py-2 text-zinc-300" title={route.referenceNote}>{!route.characterReferences ? "—" : route.individualImageReferences ? "Single / multi" : route.maxCharacters ? `≤${route.maxCharacters} · ${route.minImagesPerCharacter}–${route.maxImagesPerCharacter} views` : "Portraits"}</td>
            <td data-label="Images" className="whitespace-nowrap px-2.5 py-2 text-zinc-300">{!allowsLooseImages(route) ? "—" : (route.maxReferenceInputs ?? route.maxReferenceImages) != null ? "≤" + (route.maxReferenceInputs ?? route.maxReferenceImages) + " shared" : "Limit unknown"}</td>
            <td data-label="Song" className={`whitespace-nowrap px-2.5 py-2 ${route.audioReference ? "text-emerald-300" : "text-zinc-500"}`}>{songRole(route)}</td>
            <td data-label="Length" className="whitespace-nowrap px-2.5 py-2 text-zinc-300">{lengthLabel(route.durations)}</td>
            <td data-label="Quality" className="whitespace-nowrap px-2.5 py-2 text-zinc-400" title={route.resolutions.join(" · ")}>{resolution}{route.resolutions.length > 1 && quality==="all" ? " +" + (route.resolutions.length-1) : ""}</td>
            <td data-label="Per min" className="whitespace-nowrap px-2.5 py-2 font-mono text-emerald-300">{rate==null?"—":"$"+(rate*60).toFixed(2)}{!!route.minimumBillableSeconds && <span className="ml-1 font-sans text-[11px] text-zinc-400">{route.minimumBillableSeconds}s min</span>}</td>
            {onPickVideo && <td className="md:sticky right-0 bg-surface-1 px-2 py-1"><button className="studio-button !py-1.5" type="button" aria-label={`Use ${m.name} · ${modeLabel(route)}`} disabled={m.available===false} onClick={()=>{onPickVideo(key,route,resolution);close();}}>Use</button></td>}
          </tr>
          {expanded === key && <tr className="border-t border-white/5 bg-black/15"><td colSpan={onPickVideo ? 11 : 10} className="space-y-2 px-3 py-4 text-xs leading-relaxed text-zinc-400 md:px-6"><p className="font-medium text-zinc-100">{m.tagline}</p><p className="font-medium text-accent">{describeRoute(route)}</p><p className="text-zinc-200">{route.referenceNote}</p><p>{route.aspects.join(" · ")}  /  {route.resolutions.join(" · ")}. Price shown for {resolution}{duration && rate != null ? ` · ${duration}s estimate: $${(billableVideoSeconds(Number(duration), route) * rate).toFixed(2)}` : ""}.{route.minimumBillableSeconds ? ` Each session has a ${route.minimumBillableSeconds}-second billing minimum.` : ""}{m.input_image_price ? ` Add USD ${m.input_image_price} per input image.` : ""}</p><ul className="list-disc space-y-1 pl-4">{route.restrictions.map(note => <li key={note}>{note}</li>)}</ul><p>{m.note}</p><p>{m.audio_note}</p><p>{m.history?.completed || 0} completed jobs · {guardrail(m)}. {m.history?.evidence_note} Projects: {m.history?.projects.map(p => p.name).join(", ") || "None yet"}.</p></td></tr>}
        </Fragment>)}</tbody>
      </table>
      {!rows.length && <p role="status" className="p-8 text-center text-sm text-zinc-400">No mode matches all inputs. <button type="button" className="text-accent underline" onClick={reset}>Clear filters</button></p>}
    </div>
    <p className="text-[11px] leading-relaxed text-zinc-500">{hasGuides && "Guide means a composition suggestion. "}A check indicates a dedicated input. Portraits and loose images share reference slots. USD/min uses the chosen length’s rate, or the 60s rate when length is blank, before input fees or session minimums. Expand a model for limits, price details and refusal history.</p>
  </div>;
}
