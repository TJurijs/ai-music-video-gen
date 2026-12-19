"use client";
import type { Character, KlingElementSelection } from "@/lib/types";

export default function KlingElementsPicker({ characters, value, onChange, disabled, canEnter, otherElementCount = 0 }: {
  characters: Character[]; value: KlingElementSelection[];
  onChange: (value: KlingElementSelection[]) => void; disabled: boolean; canEnter: boolean;
  otherElementCount?: number;
}) {
  const update = (index: number, change: Partial<KlingElementSelection>) => onChange(value.map((item, i) => i === index ? { ...item, ...change } : item));
  const available = characters.filter(c => !value.some(e => e.character_id === c.id));
  return <fieldset disabled={disabled} className="space-y-2 text-[11px]">
    <legend className="mb-1 font-medium text-zinc-200">Character Elements · {value.length + otherElementCount}/3</legend>
    {otherElementCount > 0 && <p className="text-[10px] text-violet-200">{otherElementCount} character{otherElementCount === 1 ? "" : "s"} from added images · manage these in Add image.</p>}
    <p className="text-[10px] text-zinc-400">{canEnter ? "Optional: O3 accepts a single appearance image through Add image. Multi-view Elements use a front view + 1–3 extra views. Characters can enter later." : "V3: each Element needs a front view + 1–3 additional views. Subjects must appear in the supplied frames; use O3 for later entrances."}</p>
    {value.map((item, index) => {
      const character = characters.find(c => c.id === item.character_id);
      const portraits = character?.portraits || [];
      return <div key={item.character_id} className="flex flex-wrap items-center gap-2 rounded-md border border-white/10 p-2">
        <span className="font-medium">@Element{index + 1} · {character?.name || "Missing character"}</span>
        {portraits.find(p => p.id === item.frontal_asset_id) && <img src={portraits.find(p => p.id === item.frontal_asset_id)!.url} alt={`${character?.name} selected front view`} className="h-10 w-8 rounded object-cover" />}
        <label className="flex items-center gap-1.5 text-zinc-400">Front<select aria-label={`Front view for ${character?.name}`} value={item.frontal_asset_id} onChange={e => update(index, { frontal_asset_id: Number(e.target.value), reference_asset_ids: item.reference_asset_ids.filter(id => id !== Number(e.target.value)) })} className="h-8 max-w-40 rounded border border-white/15 bg-surface px-2 text-zinc-200"><option value={0}>Choose front view</option>{portraits.map((p, i) => <option key={p.id} value={p.id}>Portrait {portraits.length - i}{p.is_active ? " · active" : ""}</option>)}</select></label>
        <span className="text-[10px] text-zinc-400">Additional {item.reference_asset_ids.length}/3</span>
        <div className="flex flex-wrap gap-1">{portraits.map((p, i) => <label key={p.id} className={`relative cursor-pointer rounded border p-0.5 ${item.reference_asset_ids.includes(p.id) ? "border-violet-400 bg-violet-500/10" : "border-white/10"} ${p.id === item.frontal_asset_id ? "opacity-40" : ""}`}>
          <img src={p.url} alt={`${character?.name}, portrait ${portraits.length - i}`} className="h-10 w-8 rounded object-cover" />
          <input type="checkbox" aria-label={`Use portrait ${portraits.length - i} as additional view for ${character?.name}`} checked={item.reference_asset_ids.includes(p.id)} disabled={disabled || p.id === item.frontal_asset_id || !item.reference_asset_ids.includes(p.id) && item.reference_asset_ids.length >= 3} onChange={e => update(index, { reference_asset_ids: e.target.checked ? [...item.reference_asset_ids, p.id] : item.reference_asset_ids.filter(id => id !== p.id) })} className="absolute left-1.5 top-1.5 accent-violet-500" />
        </label>)}</div>
        <button type="button" onClick={() => onChange(value.filter((_, i) => i !== index))} className="ml-auto text-zinc-400 hover:text-white">Remove</button>
        {!item.reference_asset_ids.length && <p className="w-full text-[10px] text-amber-300">Choose at least one additional view. Duplicate images cannot fill another view slot.</p>}
      </div>;
    })}
    {value.length + otherElementCount < 3 && <select aria-label="Add Kling character Element" value="" onChange={e => {
      const character = characters.find(c => c.id === Number(e.target.value));
      if (character) onChange([...value, { character_id: character.id, frontal_asset_id: character.portraits?.find(p => p.is_active)?.id || character.portraits?.[0]?.id || 0, reference_asset_ids: [] }]);
    }} className="h-8 w-full max-w-sm rounded-md border border-white/15 bg-surface px-2 text-zinc-200"><option value="">+ Add a character or object Element</option>{available.map(c => <option key={c.id} value={c.id}>{c.name} · {c.portraits?.length || 0} saved views</option>)}</select>}
    <p className="text-[10px] text-zinc-500">Only selected Elements are sent. Add portrait views in Characters; prompt names link to @Element1, @Element2…</p>
  </fieldset>;
}
