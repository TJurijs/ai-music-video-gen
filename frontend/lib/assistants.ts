import type { LLMModel, ModelsConfig } from "./types";

export function resolveAssistant(models: ModelsConfig | undefined, saved: string) {
  const available = Object.values(models?.llm ?? {}).filter(m => m.available !== false);
  const preferred = models?.default_llm_model ?? "google/gemini-3.5-flash-lite";
  // A stored choice may have a different price from the new default.
  const active = available.find(m => m.model_id === (saved || preferred));
  return { available, active, preferred };
}

export function assistantRates(m?: LLMModel) {
  if (m?.input_per_million == null || m.output_per_million == null) return "";
  return "$" + m.input_per_million + " in · $" + m.output_per_million + " out / 1M tokens";
}
