"use client";

import { useId, useSyncExternalStore } from "react";
import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { assistantRates, resolveAssistant } from "@/lib/assistants";
import ModelsButton from "./ModelsButton";

const eventName = "studio:assistant";
const temporary = new Map<string, string>();
const storageKey = (id?: number) => "musicvideo.assistant.v1." + (id ?? "new");

function read(key: string) {
  if (temporary.has(key)) return temporary.get(key)!;
  try { return window.localStorage.getItem(key) || ""; } catch { return ""; }
}

function subscribe(notify: () => void) {
  window.addEventListener(eventName, notify);
  window.addEventListener("storage", notify);
  return () => {
    window.removeEventListener(eventName, notify);
    window.removeEventListener("storage", notify);
  };
}

export function saveAssistant(id: number | undefined, modelId: string) {
  const key = storageKey(id);
  try {
    window.localStorage.setItem(key, modelId);
    temporary.delete(key);
  } catch { temporary.set(key, modelId); }
  window.dispatchEvent(new Event(eventName));
}

export function useAssistant(projectId?: number, enabled = true) {
  const saved = useSyncExternalStore(subscribe, () => read(storageKey(projectId)), () => "");
  const { data, isError } = useQuery({ queryKey: ["models"], queryFn: api.models.list, enabled, staleTime: 60_000, refetchOnWindowFocus: "always" });
  const result = resolveAssistant(data, saved);
  return { ...result, models: data, isError, saved };
}

export default function AssistantPicker({ projectId, label = "Text assistant", disabled, planning }: {
  projectId?: number; label?: string; disabled?: boolean; planning?: boolean;
}) {
  const id = useId();
  const { active, models, available, preferred, isError, saved, effort, modelId } = useAssistant(projectId);
  const selectId = planning ? "plan-assistant" : id;
  const help = (active?.provider === "codex" ? "ChatGPT via Codex" : "OpenRouter") +
    " · Shared across writing tools for this plan on this device. Image and video choices stay separate.";
  return <div className={planning ? "min-w-0" : "flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1 text-xs"} title={help}>
    <div className={planning ? "mb-1.5 flex flex-wrap items-center justify-between gap-1" : "contents"}>
      <label htmlFor={selectId} className={planning ? "text-[13px] font-medium text-zinc-100" : "text-zinc-400"}>
        {planning ? "Planning assistant" : label}
      </label>
      {planning && <ModelsButton modelsKind="llm" onPickLLM={key => {
        if (models?.llm[key]) saveAssistant(projectId, models.llm[key].model_id);
      }} compact disabled={disabled} />}
    </div>
    <select id={selectId} value={active?.model_id ?? ""} disabled={disabled || !available.length}
      onChange={event => saveAssistant(projectId, event.target.value)}
      className={planning ? "studio-input" : "studio-input !h-8 !w-auto max-w-full !text-xs"}>
      {!active && <option value="" disabled>{!models && !isError ? "Loading…" : "Choose assistant"}</option>}
      {(["openrouter", "codex"] as const).map(provider => {
        const group = available.filter(m => (m.provider ?? "openrouter") === provider);
        return group.length ? <optgroup key={provider} label={provider === "codex" ? "ChatGPT via Codex" : "OpenRouter"}>
          {group.map(model => <option key={model.model_id} value={model.model_id}
            title={assistantRates(model)}>{model.name}{model.role && " · " + model.role}{model.model_id === preferred ? " · default" : ""}</option>)}
        </optgroup> : null;
      })}
    </select>
    {active?.provider === "codex" && !!active.reasoning_efforts?.length &&
      <label className={"flex items-center gap-2 text-xs text-zinc-400" + (planning ? " mt-2" : "")}>
        Reasoning
        <select aria-label="Reasoning effort" className="studio-input !h-8 !w-auto !text-xs" disabled={disabled}
          value={effort || ""} onChange={e => saveAssistant(projectId, active.model_id + (e.target.value ? ":" + e.target.value : ""))}>
          <option value="">Default{active.default_effort && " · " + active.default_effort}</option>
          {active.reasoning_efforts.map(level => <option key={level} value={level}>
            {level === "xhigh" ? "Extra high" : level.charAt(0).toUpperCase() + level.slice(1)}
          </option>)}
        </select>
      </label>}
    {planning && <div className="mt-2 space-y-1 text-xs leading-relaxed text-zinc-400">
      <p className="text-emerald-300">{assistantRates(active)}</p>
      <p>{help}</p>
    </div>}
    {models && saved && saved !== modelId &&
      <span className="text-amber-300" role="status">{saved.startsWith("codex/")
        ? <>ChatGPT selection unavailable. <a className="underline" href="/connections" target="_blank" rel="noreferrer">Check Connections</a> or choose another assistant.</>
        : <>Saved assistant {saved} retired. Choose a new assistant.</>}</span>}
    {isError && !models && <span role="alert" className="text-amber-300">Assistant list unavailable.</span>}
  </div>;
}
