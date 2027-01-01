import type { Project, Scene, Song, TranscriptionWord } from "./types";
import type { Cover } from "./release";

export const initialVisibility = "public";
export const initialAudience = "general";
export const thumbnailLimit = 2 * 1024 * 1024;
export function defaultPlaylist(items: { id: string; name: string }[], privacy: string) {
  const matches = items.filter(p => p.name.trim().toLowerCase() === "ai music videos");
  return privacy === "public" && matches.length === 1 ? matches[0].id : "";
}

// Older drafts stored the chosen thumbnail first. Keep it available on existing exports.
export function savedThumbnail(draft?: { file?: File; files?: File[] }): File | null {
  return draft?.file ?? draft?.files?.[0] ?? null;
}

// Picking a file twice or capturing a frame again creates a fresh File object.
export async function thumbnailChanged(original: Cover, next: Cover): Promise<boolean> {
  if (!next.file || original.file === next.file) return false;
  if (!original.file) return true;
  if (next.frameMs !== undefined && next.frameMs === original.frameMs) return false;
  if (original.file.size !== next.file.size) return true;
  const [a, b] = await Promise.all([original.file.arrayBuffer(), next.file.arrayBuffer()]);
  const bytes = new Uint8Array(b);
  return new Uint8Array(a).some((byte, i) => byte !== bytes[i]);
}

// An existing draft is only retryable if these exact bytes failed on this video.
export async function thumbnailAction(original: Cover, next: Cover, failedHash?: string | null) {
  if (!next.file) return null;
  if (failedHash && globalThis.crypto?.subtle) {
    const digest = await crypto.subtle.digest("SHA-256", await next.file.arrayBuffer());
    const hash = Array.from(new Uint8Array(digest), byte => byte.toString(16).padStart(2, "0")).join("");
    if (hash === failedHash) return "retry" as const;
  }
  return await thumbnailChanged(original, next) ? "update" as const : null;
}

export function youtubeLyrics(song: Song | undefined, scenes: Scene[]): string {
  let lyrics = song?.lyrics?.split("\n\n[Analysis error:")[0].trim();
  if (!lyrics && song?.transcription_json) {
    try {
      const words: TranscriptionWord[] = JSON.parse(song.transcription_json);
      if (Array.isArray(words)) {
        lyrics = words.map((w, i) => (i && w.start - words[i - 1].end > 1 ? "\n" : " ") + w.word.trim())
          .join("").replace(/ +([.,!?])/g, "$1").trim();
      }
    } catch { /* Older songs may only have scene lyrics. */ }
  }
  if (!lyrics) lyrics = scenes.map(s => s.lyrics_segment?.trim()).filter(Boolean).join("\n");
  return lyrics.replace(/^\s*\[(?:instrumental|music|intro|outro|verse \d+|chorus)\]\s*$/gim, "\n")
    .replace(/[<>]/g, "").replace(/\n{3,}/g, "\n\n").trim();
}

// Use the saved song analysis and project text locally. Opening Export should
// never run a paid prompt or send an unpublished song to a separate service.
const tagsByTopic: [RegExp, string][] = [
  [/\bjazz\b|джаз/i, "jazz"], [/\bblues\b|блюз/i, "blues"],
  [/\bballad\b|баллад/i, "ballad"], [/\bpop\b|поп-музык/i, "pop music"],
  [/\brock\b|рок-музык/i, "rock music"], [/\bhip[ -]?hop\b|хип-хоп/i, "hip hop"],
  [/\bfolk\b|фолк/i, "folk music"], [/\bacoustic\b|акустич/i, "acoustic music"],
  [/\belectronic\b|электронн.*музык/i, "electronic music"], [/\bsoul music\b/i, "soul music"],
  [/\bremix\b|ремикс/i, "remix"], [/\bduets?\b|дуэт/i, "duet"],
  [/\blove\b|\bromance\b|любов|люблю|романтич/i, "love song"],
  [/\b(farewell|goodbye|parting)\b|прощай|расставан/i, "goodbye"],
  [/\b(loneliness|lonely|solitude)\b|одиночеств/i, "loneliness"],
  [/\b(melanchol\w*|sadness|longing)\b|тоска|печаль/i, "melancholy"],
  [/\bnostalgi[ac]\b|ностальги/i, "nostalgia"],
  [/\b(metro|subway|commuter trains?)\b|метро/i, "metro"],
  [/\bstrangers\b|незнакомц/i, "strangers"],
  [/\b(cats|stray cat)\b|кошк[аи]/i, "cats"],
  [/\b(film noir|noir)\b|нуар/i, "film noir"],
  [/\bblack[ -]and[ -]white\b|\bmonochrome\b|ч[её]рно-бел/i, "black and white"],
  [/\b(animation|animated)\b|анимаци/i, "animation"],
  [/\b(cinematic|35mm|film noir)\b/i, "cinematic music video"],
];

export function tagLength(tags: string[]) {
  return tags.map(tag => tag.includes(" ") ? '"' + tag + '"' : tag).join(",").length;
}

export function youtubeTags(project: Project, song: Song | undefined, scenes: Scene[], lyrics: string) {
  // Uploaded songs often inherit a generated filename. Keep names out of the tag list.
  const names = [song?.title, project.name].map(name => name?.trim().toLowerCase());
  const context = [names[0] && names[0] !== names[1] ? project.name : "", project.description, project.style, project.story_seed,
    song?.theme_analysis, lyrics, ...scenes.map(scene => scene.description)].filter(Boolean).join("\n");
  const tags: string[] = [];
  const add = (value?: string) => {
    const tag = value?.replace(/[,<>\n]+/g, " ").trim();
    if (tag && tag.length <= 70 && !names.includes(tag.toLowerCase()) && !tags.some(t => t.toLowerCase() === tag.toLowerCase())
      && tagLength([...tags, tag]) <= 500) tags.push(tag);
  };
  ["AI music video", "AI music", "music video", "song"].forEach(add);
  add(song?.artist);
  const russian = /[а-яё]{3,}/i.test(lyrics) && /[ыэёъ]|тво[её]|имя|[а-я]ть\b|что|мне|любовь/i.test(lyrics);
  if (russian) {
    add("русская песня");
    add("ИИ клип");
    if (/любов|люблю/i.test(lyrics)) add("песня о любви");
    if (/дуэт|\bduet\b/i.test(context)) add("дуэт");
  }
  for (const [pattern, tag] of tagsByTopic) {
    if (pattern.test(context)) add(tag);
    if (tags.length >= 17) break;
  }
  return tags.join(", ");
}

export function sceneMatches(scene: Scene, query: string) {
  const text = query.trim().toLowerCase().replace(/ё/g, "е");
  if (/^#?\d+$/.test(text)) return scene.order === Number(text.replace("#", ""));
  return [scene.lyrics_segment, scene.description, scene.image_prompt, scene.video_prompt]
    .join(" ").toLowerCase().replace(/ё/g, "е").includes(text);
}
