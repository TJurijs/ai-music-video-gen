import { imagePriceLabel } from "@/lib/imageModels";
import type { ModelsConfig } from "@/lib/types";
import { videoCapabilityRoutes, videoProviderLabel } from "@/lib/videoModels";

type Props = { models?: ModelsConfig; selected: string };
const groups = {
  general: "General video",
  references: "Character and location references",
  performance: "Singing and lip sync",
} as const;

/** Preserve saved IDs as disabled choices. A select must never imply that the
 * first available model has already replaced a retired one. */
export function VideoModelOptions({ models, selected, defaults }: Props & { defaults?: boolean }) {
  if (!models) return <option value={selected} disabled>Loading video models…</option>;
  const active = Object.entries(models.video).filter(([, m]) => m.available !== false);
  return <>
    {!active.some(([key]) => key === selected) && <option value={selected} disabled>{selected} · retired</option>}
    {Object.entries(groups).map(([category, label]) => {
      const entries = active.filter(([, m]) => (m.category ?? "general") === category);
      return entries.length ? <optgroup key={category} label={label}>
        {entries.map(([key, m]) => {
          const routes = videoCapabilityRoutes(m);
          const providers = Array.from(new Set(routes.map(route => videoProviderLabel(route.provider))));
          const frameDefault = defaults && m.category === "performance" && !m.requires_audio_input;
          return <option key={key} value={key}>
            {m.name.replace(/( · fal| \(fal\))$/, "")}
            {frameDefault ? " · Frames by default, song per scene" : m.role && " · " + m.role}
            {" · " + providers.join(" / ")}
          </option>;
        })}
      </optgroup> : null;
    })}
  </>;
}

export function ImageModelOptions({ models, selected, defaultKey, price }: Props & { defaultKey?: string; price?: boolean }) {
  if (!models) return <option value={selected} disabled>Loading image models…</option>;
  const active = Object.entries(models.image).filter(([, m]) => m.available !== false);
  const inherited = active.find(([key]) => key === defaultKey)?.[1];
  return <>
    {defaultKey != null && <option value="default" disabled={!inherited}>
      Default · {inherited?.name ?? (defaultKey ? models.image[defaultKey]?.unavailable_reason || defaultKey + " · retired" : "Choose in Defaults")}
    </option>}
    {selected !== "default" && !active.some(([key]) => key === selected) &&
      <option value={selected} disabled>{models.image[selected]?.unavailable_reason || selected + " · retired"}</option>}
    {active.map(([key, m]) => <option key={key} value={key}>
      {m.name}{price && " · " + imagePriceLabel(m)}{m.role && " · " + m.role}
    </option>)}
  </>;
}
