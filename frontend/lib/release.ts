import type {ShortPublish, YouTubeShort, YouTubeUpload} from "./api";
import {hashtagLine, suggestedHashtags, withHashtags} from "./hashtags";
import {pendingPost, profilePrompt, videoCredit, type Account, type Network, type SocialPublish, type SocialPost, type SocialVideo} from "./social";

export const formats = ["full","short"] as const;
export type Format = typeof formats[number];
export type Destination = Network | "youtube";
export type Slot = `${Destination}-${Format}`;
export type Templates = Record<Slot | "description" | "tags", string>;
export const defaults: Templates = {
  "youtube-full": "{title}", "youtube-short": "{title}",
  description: "{lyrics}", tags: "{tags}",
  "tiktok-full": "{title}\n\n{hashtags}", "tiktok-short": "{shortTitle}\n\n{profile}\n\n{hashtags}",
  "instagram-full": "{title}\n\n{hashtags}", "instagram-short": "{shortTitle}\n\n{profile}\n\n{hashtags}",
};

export const templateKey = "studio.release.templates.v3";
export function loadTemplates(): Templates {
  try {
    const current=localStorage.getItem(templateKey);
    const previous = current ?? localStorage.getItem("studio.release.templates.v2");
    const saved = JSON.parse(previous ?? localStorage.getItem("studio.release.templates.v1") ?? "null");
    if (saved && Object.keys(defaults).every(k => typeof saved[k] === "string")) {
      if (!current) {
        for (const key of ["tiktok-full","instagram-full"] as const)
          if (saved[key] === "{title}") saved[key] = defaults[key];
        for (const key of ["tiktok-short","instagram-short"] as const) {
          const legacy = !previous && ["{shortTitle}\n\n{link}","{shortTitle}\n\n{original}"].includes(saved[key]);
          if (legacy || saved[key] === "{shortTitle}\n\n{profile}") saved[key] = defaults[key];
        }
      }
      return {...defaults, ...saved};
    }
  } catch { /* Browser storage is optional. */ }
  return {...defaults};
}

export const pendingLink = "{youtube}";
export const youtubeBase = "https://www.youtube.com/watch?v=";
export function publicLink(parent: YouTubeUpload | null | undefined, uploading: boolean) {
  if (parent?.status === "completed" && parent.privacy === "public" && parent.video_id) return youtubeBase + parent.video_id;
  return uploading ? pendingLink : "";
}

export function youtubeShortDescription(link: string, hashtags="") {
  const url = link === pendingLink ? "[Full video URL added after upload]" : link;
  return [url && "Full video on my channel\n"+url, hashtags].filter(Boolean).join("\n\n");
}

export function interpolate(text: string, values: Record<string, string>) {
  return text.replace(/\{(\w+)\}/g, (original, name) => Object.hasOwn(values,name) ? values[name] : original).trim();
}

export function releaseText(templates: Templates, fields: {title:string; artist:string; lyrics:string; tags:string},
                            url: string, override: Partial<Templates> = {}, originals: Partial<Record<Network,string>> = {},
                            profiles: Partial<Record<Network,boolean>> = {}, videoHashtags?:string[]) {
  const full = override["youtube-full"] ?? interpolate(templates["youtube-full"], fields);
  const title = {...fields, title: full.trim()};
  const short = override["youtube-short"] ?? interpolate(templates["youtube-short"], title);
  const hashtags = videoHashtags ?? suggestedHashtags(title.title, fields.artist, fields.tags);
  const context = {...title, tags:hashtags.map(t=>t.slice(1)).join(", "), shortTitle: short.trim(), link: url ? "Full video " + url : ""};
  const result = {...templates};
  const bodies = {...templates};
  for (const key of Object.keys(templates) as (keyof Templates)[]) {
    const network = key==="tiktok-short" ? "tiktok" : key==="instagram-short" ? "instagram" : null;
    const target = network && originals[network];
    const profile = network && (profiles[network] ?? !!target) ? profilePrompt : "";
    const values = {...context,profile,original:videoCredit(target??""),hashtags:""};
    // Keep the text the user edits separate from the shared tags, including
    // after they customize a single caption and then edit the tag list.
    const body = override[key] ?? interpolate(templates[key], values);
    bodies[key] = body;
    if (key==="description") result[key] = withHashtags(body,hashtags,title.title);
    else if (key.startsWith("tiktok-") || key.startsWith("instagram-")) {
      if (!body.trim()) result[key] = "";
      else if (override[key]===undefined && templates[key].includes("{hashtags}"))
        result[key] = interpolate(templates[key], {...values,hashtags:hashtagLine(body,hashtags)}).replace(/\n{3,}/g,"\n\n");
      else result[key] = withHashtags(body,hashtags);
    } else result[key] = body;
  }
  result["youtube-full"] = full;
  result["youtube-short"] = short;
  bodies["youtube-full"] = full;
  bodies["youtube-short"] = short;
  return {...result, bodies, shortHashtags:hashtagLine(short,hashtags)};
}

export function captionIssue(text: string, link: string, original = "") {
  if (!text.trim()) return "Enter a caption.";
  if (text.includes(pendingLink) && !link) return "Publish a public YouTube video or remove the link placeholder.";
  if (text.includes(pendingPost) && original !== pendingPost) return "Select the public full video on this account or edit the caption.";
  if (text.replaceAll(pendingLink, youtubeBase + "x".repeat(64)).replaceAll(pendingPost,"x".repeat(256)).length > 2200)
    return "Shorten the caption to leave room for the video link.";
  return "";
}

// A newly requested cut must never silently resolve to a previous video.
export function releaseCut(rows: YouTubeShort[], selected: string, fromPlaylist: boolean) {
  const active = rows.filter(r=>r.status!=="removed");
  const cuts = active.filter(r=>r.url);
  const preferred = fromPlaylist ? cuts.find(r=>r.video_id) : undefined;
  // After archiving a Short, require an explicit choice before reusing an older draft.
  const current = selected ? active.find(r=>r.id===selected) : preferred ?? (rows[0]?.status==="removed" ? undefined : rows[0]);
  const clip = current?.url ? current : undefined;
  return {cuts, clip, missing: !!current && !clip || !!selected && !current};
}

// Once a handle is shown, a connection refresh must not silently swap it.
export function destinationKey(a: Account) {
  return JSON.stringify([a.id,a.username]);
}
export function releaseDestination(options: Account[], picked?: string) {
  if (picked) return options.find(a=>destinationKey(a)===picked);
  return options.length===1 ? options[0] : undefined;
}

export function youtubeReceipt(row?: YouTubeUpload | YouTubeShort | null) {
  if (row?.video_id) return "Uploaded";
  if (row?.status === "running") return "Uploading " + row.progress + "%";
  if (row?.status === "rendering") return "Preparing…";
  return "";
}

export function receipt(posts: SocialPost[], platform: Network, account: string, video?: SocialVideo) {
  return posts.find(p => p.platform === platform && p.account_id === account && p.video_id === video?.id &&
    p.status !== "failed" && p.status !== "removed");
}

// Only the latest attempt for this exact account and cut can be retried.
export function failedPost(posts: SocialPost[], account?: Account, video?: SocialVideo) {
  if (!account || !video || receipt(posts,account.platform,account.id,video)) return;
  const last = posts.find(p=>p.platform===account.platform && p.account_id===account.id && p.video_id===video.id);
  if (last?.status==="failed" && last.username===account.username) return last;
}

export function fitsBudget(remaining:number|null|undefined,format:Format,fullSelected:boolean) {
  return remaining==null || remaining > (format==="short" && fullSelected ? 1 : 0);
}

export type Delivery = SocialPublish & {video_id: string; version:string; format: Format};
export type Release = {
  confirmed: true; previewed: true; posts: Delivery[]; parent_id?: string; clip_id?: string; playlist_video?: string;
  full?: Omit<ShortPublish,"playlist_id"|"hashtags"> & {playlist_id?:string; privacy: string; synthetic:boolean; made_for_kids:boolean; description:string};
  short?: ShortPublish;
};

export type Cover = {file:File|null; frameMs?:number};
export function releaseForm(model:Release, covers:Partial<Record<Format,Cover>>) {
  const form=new FormData();
  form.set("metadata",JSON.stringify(model));
  for(const format of formats){
    const cover=covers[format];
    if(!cover?.file)continue;
    const social=model.posts.some(p=>p.format===format);
    // Native frame selection needs only a timestamp. YouTube needs the actual image.
    if(social && cover.frameMs!==undefined) form.set(format+"_frame_ms", String(cover.frameMs));
    if(model[format] || (social && cover.frameMs===undefined)) form.set(format+"_thumbnail",cover.file);
  }
  return form;
}

export function missingPreviews(sources: string[], videos: SocialVideo[]) {
  return Array.from(new Set(sources)).filter(source => {
    const video = videos.find(v => v.source === source);
    return !video || video.status !== "rendering" && !video.url;
  });
}
