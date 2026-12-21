import type { LLMModel, ModelsConfig } from "./types";

export function resolveAssistant(models: ModelsConfig | undefined, saved: string) {
  const available = Object.values(models?.llm ?? {}).filter(m => m.available !== false);
  const preferred = models?.default_llm_model ?? "google/gemini-3.5-flash-lite";
  // A stored choice may have a different price from the new default.
  const choice = saved || preferred;
  const [base, effort, extra] = choice.split(":");
  const active = available.find(m => m.model_id === choice ||
    (m.provider === "codex" && m.model_id === base && extra == null && m.reasoning_efforts?.includes(effort)));
  return { available, active, preferred, effort: active?.provider === "codex" ? effort : undefined,
    modelId: active ? choice : undefined };
}

export function assistantRates(m?: LLMModel) {
  if (m?.provider === "codex") return "ChatGPT plan · Usage limits apply";
  if (m?.input_per_million == null || m.output_per_million == null) return "";
  return "$" + m.input_per_million + " in · $" + m.output_per_million + " out / 1M tokens";
}
