import {hashtagLine, suggestedHashtags} from "./hashtags";

export type Network = "tiktok" | "instagram";
export const networks = {youtube: "YouTube", tiktok: "TikTok", instagram: "Instagram"};
export type Account = {platform: Network; id: string; username: string; reconnect: boolean};
export type Limits = {
  allowed: boolean; seconds: number; remaining?: number | null; privacy: Array<{value: string; label: string}>;
  total?:number; window?:"rolling"|"day"; next_at?:string; pair_at?:string;
  nickname?: string; comments: boolean; duet: boolean; stitch: boolean;
};
export function atLimit(info?:Limits) {
  return !!info && (!info.allowed || info.remaining===0);
}

export function limitText(info:Limits) {
  if(info.remaining==null || info.total==null)return info.allowed?"":"Publishing unavailable";
  return info.remaining+" of "+info.total+" left";
}

export function slotTime(iso:string) {
  return roundedMinute(iso).toLocaleString(undefined,{day:"numeric",month:"short",hour:"2-digit",minute:"2-digit",hourCycle:"h23"});
}
function roundedMinute(iso:string) {
  return new Date(Math.ceil(Date.parse(iso)/60000)*60000);
}
export function nextSlots(info:Limits, now=new Date()) {
  const when=(value:string)=>roundedMinute(value).toDateString()===now.toDateString()
    ? roundedMinute(value).toLocaleTimeString(undefined,{hour:"2-digit",minute:"2-digit",hourCycle:"h23"})
    : slotTime(value);
  const slots=[info.next_at && "Next ~"+when(info.next_at),info.pair_at && "Full + Short ~"+when(info.pair_at)];
  return slots.filter(Boolean).join(" · ");
}
// Zernio's TikTok Business connection only permits public video posts.
// On accounts offering multiple choices, keep the creator's explicit choice.
export function tiktokVisibility(info:Limits|undefined, selected:string) {
  const options = info?.privacy ?? [];
  if (selected) return options.find(v=>v.value===selected);
  if (options.length===1 && options[0].value==="PUBLIC_TO_EVERYONE") return options[0];
}
type Interactions = Pick<Limits, "comments" | "duet" | "stitch">;

export const defaultInteractions: Interactions = {comments:true, duet:true, stitch:true};

export function allowedInteractions(info?: Limits, selected = defaultInteractions): Interactions {
  return {
    comments: !!info?.comments && selected.comments,
    duet: !!info?.duet && selected.duet,
    stitch: !!info?.stitch && selected.stitch,
  };
}
export type SocialVideo = {
  id: string; source: string; status: "rendering" | "ready" | "failed"; url: string | null;
  message: string | null; duration_ms: number; size: number; version?: string;
  width?: number | null; height?: number | null;
};
export type SocialPost = {
  id: string; account_id: string; platform: Network; username: string; video_id: string;
  status: "uploading" | "submitting" | "processing" | "published" | "failed" | "unknown" | "removed";
  message: string | null; url: string | null; caption: string; remote_id: string | null;
  share_url?: string | null; linkable?: boolean | null;
};
export type SocialPublish = {
  platform: Network; account_id: string; username: string; caption: string; privacy: string;
  comments: boolean; duet: boolean; stitch: boolean; commercial: string; disclose_ai: boolean;
  share_to_feed: boolean; previewed: true; confirmed: true;
};

export const pendingPost = "{fullPost}";

export const profilePrompt = "Full video on my profile";

function publishedPost(posts: SocialPost[], account?: Account, video?: SocialVideo) {
  if (!account || !video) return;
  return posts.find(p => p.platform === account.platform && p.account_id === account.id &&
    p.username === account.username && p.video_id === video.id && p.status === "published");
}

export function originalPost(posts: SocialPost[], account?: Account, full?: SocialVideo) {
  if (full?.source !== "full") return "";
  return publishedPost(posts,account,full)?.share_url ?? "";
}

export function onProfile(posts: SocialPost[], account?: Account, full?: SocialVideo) {
  if (full?.source !== "full") return false;
  const post=publishedPost(posts,account,full);
  return !!post && post.linkable!==false && (post.platform==="instagram" || post.linkable===true || !!post.share_url);
}

export function reelPair(posts:SocialPost[], account?:Account, full?:SocialVideo, short?:SocialVideo) {
  if (account?.platform!=="instagram" || full?.source!=="full" || !short || short.source==="full") return;
  const reel = (video:SocialVideo)=>{
    const record = publishedPost(posts,account,video);
    const url = record?.share_url;
    if (!url || record?.linkable===false) return;
    const match = /^https:\/\/(?:www\.)?instagram\.com\/(?:reel|p)\/([a-zA-Z0-9_-]+)\/?$/.exec(url);
    return match && "https://www.instagram.com/reel/"+match[1]+"/";
  };
  const fullUrl=reel(full), shortUrl=reel(short);
  if (fullUrl && shortUrl && fullUrl!==shortUrl) return {fullUrl,shortUrl};
}

export function videoCredit(url: string) {
  return url ? profilePrompt+"\n"+url : "";
}

export function initialCaption(title: string, short: boolean, hasFull: boolean, hashtags = suggestedHashtags(title)) {
  if (!title.trim()) return "";
  const line = hashtagLine(title, hashtags);
  return [title.trim(), short && hasFull && profilePrompt, line].filter(Boolean).join("\n\n");
}

export function videoIssue(network: Network, video?: SocialVideo, limits?: Limits) {
  if (limits?.remaining===0) return "No uploads left. Retry manually when a slot opens.";
  if (atLimit(limits)) return "This account cannot publish right now. Check Zernio.";
  if (!video || video.status !== "ready") return "Prepare a preview first.";
  if (!video.url) return "The preview file is missing. Prepare it again.";
  const seconds = limits?.seconds ?? (network === "tiktok" ? 600 : 900);
  if (video.duration_ms < 3000 || video.duration_ms > seconds * 1000)
    return "Choose a video between 3 and " + seconds + " seconds for " + networks[network] + ".";
  if (video.size > (network === "instagram" ? 300_000_000 : 4_000_000_000)) return "This file is too large. Try a shorter cut.";
  return "";
}
