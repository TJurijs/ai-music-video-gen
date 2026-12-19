/** Check provider messages before generic HTTP codes. A request ID can contain any three digits. */
export function recoveryHint(message: string): string {
  const err = message.split(/"input"\s*:/,1)[0];
  const limit = /prompt.{0,50}?(?:between\s+\d+\s+and\s+|(?:at most|limit|maximum|max)\D{0,14})(\d+)/i.exec(err);
  if (limit) return "Shorten the prompt to fit " + limit[1] + " characters, including project style and reference instructions.";
  if (/prompt.{0,45}(too long|size|length|exceeds)/i.test(err)) return "Shorten the prompt, including any project style and reference instructions.";
  if (/duration differs from the scene plan/i.test(err)) return "The returned clip has the wrong length. Review the saved version and requested timing.";
  if (/real human faces|face detected|no face/i.test(err)) return "The provider flagged a face in this shot. Check the source frames, portraits and provider requirements.";
  if (/insufficient (?:funds|credits|balance)|out of credits|payment required|balance too low|billing limit|(?:HTTP|status|code)\D{0,3}402\b|\(402\)/i.test(err))
    return "Check the provider account’s credits before submitting this scene again.";
  if (/(?:HTTP|status|code)\D{0,3}429\b|\(429\)|rate.limit|too many requests|capacity/i.test(err)) return "The provider is busy. Wait before trying again.";
  if (/timeout|timed out|connection|interrupted|poll|download/i.test(err)) return "The provider may still be processing this render. Use Resume video when available to check the existing job.";
  if (/model|duration|resolution|reference|previous scene/i.test(err)) return "Check the model, duration, resolution and references in Settings & inputs.";
  return "Review the details before trying again. Saved variants remain available.";
}
