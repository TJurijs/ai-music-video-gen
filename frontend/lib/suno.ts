export type SunoTake = {
  id: string; title: string | null; url: string | null; status: string; warning: string | null;
};

export type SunoDraft = {
  mode: "lyrics" | "description" | "instrumental";
  title: string; lyrics: string; idea: string; style: string; exclude: string;
  model: string; vocal: "" | "male" | "female";
  bpm: string; key: string; duration: string; strict: boolean;
  styleInfluence: number | null; weirdness: number | null; variety: number | null;
};

export const emptyDraft: SunoDraft = {
  mode: "lyrics", title: "", lyrics: "", idea: "", style: "", exclude: "",
  model: "", vocal: "", bpm: "", key: "", duration: "", strict: false,
  styleInfluence: null, weirdness: null, variety: null,
};

export function songStyle(d: SunoDraft) {
  return [d.style.trim(), d.bpm && d.bpm + " BPM", d.key.trim()].filter(Boolean).join(", ");
}

export function draftIssue(d: SunoDraft) {
  if (d.mode === "lyrics" && !d.lyrics.trim()) return "Enter your lyrics or switch to Song idea.";
  if (d.mode === "lyrics" && d.lyrics.length > 5000) return "Shorten your lyrics to 5,000 characters.";
  if (d.mode === "instrumental" && !d.style.trim()) return "Describe the instrumental style.";
  if (d.mode === "description" && !d.idea.trim()) return "Describe your song idea.";
  if (d.mode !== "description" && songStyle(d).length > 1000) return "Keep style, tempo and key under 1,001 characters.";
  if (d.mode !== "description" && d.exclude.trim() && !songStyle(d)) return "Add a style before excluding sounds.";
  if (d.variety !== null && !Number.isInteger(d.variety)) return "Set Variety to a whole number or reset to Auto.";
  if (d.bpm && (!Number.isInteger(+d.bpm) || +d.bpm < 20 || +d.bpm > 300)) return "Choose 20–300 BPM.";
  if (d.duration && (!Number.isInteger(+d.duration) || +d.duration < 15 || +d.duration > 360)) return "Choose 15–360 seconds.";
  return "";
}

export function songRequest(d: SunoDraft, key: string) {
  const style = songStyle(d);
  const controls = {
    ...(d.styleInfluence == null ? {} : {style_influence: d.styleInfluence / 100}),
    ...(d.weirdness == null ? {} : {weirdness: d.weirdness / 100}),
    ...(d.variety == null ? {} : {variety: d.variety}),
  };
  return {
    idempotency_key: key, confirmed: true as const,
    ...(d.title.trim() && {title: d.title.trim()}),
    ...(d.model && {model: d.model}),
    ...(d.mode === "description"
      ? {description: [d.idea.trim(), style].filter(Boolean).join("\n")}
      : {...(style && {style}), ...(d.mode === "lyrics" ? {lyrics: d.lyrics.trim()} : {instrumental: true})}),
    ...(d.vocal && d.mode !== "instrumental" && {vocal_gender: d.vocal}),
    ...(d.mode !== "description" && d.exclude.trim() && {negative_style: d.exclude.trim()}),
    ...(d.duration && {duration: Number(d.duration), duration_strict: d.strict}),
    ...(Object.keys(controls).length ? {controls} : {}),
  };
}

export type SunoRequest = ReturnType<typeof songRequest>;

export function addSection(text: string, start: number, end: number, section: string) {
  const before = text.slice(0, start);
  const prefix = before && !before.endsWith("\n") ? "\n" : "";
  const insertion = prefix + "[" + section + "]\n";
  const selected = text.slice(start, end);
  return { text: before + insertion + selected + text.slice(end), cursor: start + insertion.length + selected.length };
}

export type VersionSummary = {
  id: number; base: number | null; title: string; note: string; created_at: string;
  takes: {id: string; kept: boolean; number: number}[];
};
export type SongVersion = VersionSummary & {draft: SunoDraft};
export type VersionRequest = {version: number; confirmed: true; idempotency_key: string; organized: boolean};
export type SongState = {
  draft: SunoDraft; note?: string; base?: number; dirty?: boolean; pinned?: boolean;
  ids?: string[]; pending?: VersionRequest | SunoRequest; sentAt?: number;
};

export function openVersion(row: SongVersion): SongState {
  return {draft: row.draft, base: row.id, ids: row.takes.slice(0, 2).map(t => t.id), dirty: false};
}

// Don't replace a work in progress, an intentionally blank new song, or a pending submission.
export function followVersion(current: SongState, row: SongVersion): SongState {
  if (current.dirty || current.pinned || current.pending || (current.base ?? 0) >= row.id) return current;
  return openVersion(row);
}

export function reuseVersion(current: SongState, row: SongVersion, part: "lyrics" | "sound"): SongState {
  const {title, lyrics, mode, idea} = current.draft;
  const draft = part === "lyrics" ? {...current.draft, mode: "lyrics" as const, lyrics: row.draft.lyrics}
    : {...row.draft, title, lyrics, mode, idea};
  return {...current, draft, dirty: true};
}

export function draftChanges(a: SunoDraft, b: SunoDraft) {
  const labels: Record<keyof SunoDraft, string> = {
    title: "title", lyrics: "lyrics", idea: "idea", mode: "mode", style: "style", exclude: "exclusions",
    model: "model", vocal: "vocals", bpm: "tempo", key: "key", duration: "length", strict: "duration mode",
    styleInfluence: "style influence", weirdness: "weirdness", variety: "variety",
  };
  return (Object.keys(labels) as (keyof SunoDraft)[]).filter(k => a[k] !== b[k]).map(k => labels[k]);
}
