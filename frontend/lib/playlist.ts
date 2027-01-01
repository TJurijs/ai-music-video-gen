import type {Account, Network, SocialPost} from "./social";
import type {Format} from "./release";

export type HistoryState = "posted"|"missing"|"unmatched"|"review"|Exclude<SocialPost["status"],"removed">;
export type History = Pick<Account,"id"|"platform"|"username"> & {
  candidate: string|null; full: HistoryState; short: HistoryState;
};
export type PlaylistClip = {
  id:string; title:string; duration:number; method:"receipt"|"link"|"title"|"confirmed"; local?:boolean;
};
export type LibraryVideo = {
  id:string; title:string; duration:number; privacy:string; filename:string; shorts:PlaylistClip[];
  assembly:number|null; project_id:number|null; url:string|null; source:string|null;
  has_clip:boolean; accounts:History[];
  source_created_at?:string;
  short_activity?:"running"|"rendering"|null;
  thumbnail_errors?:Format[];
};
export type Library = {
  title:string; playlist_id:string; channel_id:string; updated:string; skipped:number;
  accounts:(Account & {count:number|null;error:boolean})[];
  items:LibraryVideo[]; media_origin:string;
};
export type LibraryRelease = {item:LibraryVideo; playlistId:string; channelId:string};
export type Decision = {slot:Format|"pair"; value:string; account_id?:string};

export const platformOrder = ["youtube","tiktok","instagram"] as const;
export type Platform = typeof platformOrder[number];

export function countPosts(item:LibraryVideo) {
  const hasShort = item.shorts.some(c=>c.method!=="title");
  const social = (["tiktok","instagram"] as Network[]).reduce((sum,p)=>{
    const rows=item.accounts.filter(a=>a.platform===p);
    return sum+Number(rows.some(a=>posted(a.full)))+Number(rows.some(a=>posted(a.short)));
  },0);
  return 1+Number(hasShort)+social;
}

export const posted = (value:HistoryState)=>value==="published"||value==="posted";
export function failedFormats(item:LibraryVideo) {
  return item.accounts.flatMap(a=>(["full","short"] as const)
    .filter(f=>a[f]==="failed" && !item.accounts.some(b=>a.platform===b.platform && posted(b[f])))
    .map(f=>({platform:a.platform,format:f,id:a.id})));
}
export function inProgress(value:HistoryState) {
  return value==="uploading" || value==="submitting" || value==="processing";
}

export function publishing(item:LibraryVideo) {
  return item.short_activity==="running" || item.accounts.some(a=>inProgress(a.full) || inProgress(a.short));
}

// Local receipts only. The server follows pending deliveries even with no tabs open.
export function playlistInterval(data:Pick<Library,"items">|null|undefined, detail:boolean) {
  if(!data)return false;
  if(data.items.some(item=>item.short_activity==="rendering" || publishing(item)))return 3000;
  return detail ? 10000 : 30000;
}

export function missingFile(item:LibraryVideo){
  return !item.url || item.shorts.some(c=>!c.local);
}

export function blocked(item:LibraryVideo, id:string|undefined, format:Format) {
  if(!id)return "";
  const history=item.accounts.find(a=>a.id===id);
  if(!history)return "Refresh library";
  const status=history[format];
  if(posted(status))return "Published";
  if(status==="review" || status==="unknown")return "Check history";
  if(inProgress(status))return "In progress";
  return "";
}

export const filters = {
  "All songs": (_:LibraryVideo)=>true,
  "Both versions": (item:LibraryVideo)=>!!item.url && item.has_clip,
  "Needs Short": (item:LibraryVideo)=>!item.shorts.length && !item.has_clip,
  "Needs files": missingFile,
  "To sync": (item:LibraryVideo)=>countPosts(item)<6,
  "Needs retry": (item:LibraryVideo)=>failedFormats(item).length>0 || !!item.thumbnail_errors?.length,
  "Complete": (item:LibraryVideo)=>countPosts(item)===6,
};
