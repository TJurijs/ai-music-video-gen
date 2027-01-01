"use client";
import HashtagField, {type VideoHashtags} from "./VideoHashtags";
import {useEffect, useState} from "react";
import Link from "next/link";
import {useMutation, useQueryClient} from "@tanstack/react-query";
import {ArrowUpRight, CheckCircle2, Loader2, RefreshCw, Send} from "lucide-react";
import {api} from "@/lib/api";
import {withHashtags} from "@/lib/hashtags";
import {allowedInteractions, atLimit, networks, tiktokVisibility, videoIssue, type Account, type Network, type SocialPost, type SocialPublish, type SocialVideo} from "@/lib/social";
import {Remaining, useLimits} from "../PublishingLimits";
import {captionIssue, destinationKey, releaseDestination, releaseForm, type Format} from "@/lib/release";
import type {ThumbnailState} from "./YouTubeThumbnails";
import {useConfirm} from "@/components/ConfirmDialog";
import {ConnectAccounts} from "../ZernioAccounts";
import {PostControls, initialControls, promotionType} from "./PostControls";
import {clockMs} from "@/lib/youtubeShorts";

type Props = {
  platform: Network; format: Format; assembly: number; accounts: Account[]; enabled: boolean; loading: boolean;
  error?: string; refresh: () => void; video?: SocialVideo; posts: SocialPost[];
  caption: (account:Account)=>string; label: string; playable: boolean;
  hashtags:VideoHashtags; thumbnail:ThumbnailState;
  drafts: Record<string, string>; draftKey: string; onEdit: (key: string, value: string) => void;
};

export function PostReceipt({post, assembly, active, format}: {post: SocialPost; assembly: number; active: boolean; format:string}) {
  const qc = useQueryClient();
  const confirm = useConfirm();
  const removed = useMutation({
    mutationFn:()=>api.social.markRemoved(assembly,post.id), retry:false,
    onSuccess:async()=>{
      await Promise.all([qc.invalidateQueries({queryKey:["social",assembly]}),qc.invalidateQueries({queryKey:["playlist"]})]);
    },
  });
  async function markRemoved(){
    if(await confirm({
      title:"Already deleted this post?",
      message:format+" · "+networks[post.platform]+" · @"+post.username.replace(/^@/,"")+"\n"+post.caption.split("\n")[0]+
        "\n\nStudio will keep the history and let you publish again. This only changes your local records.",
      confirmLabel:"Mark as removed",
    }))removed.mutate();
  }
  // The backend monitors processing posts. This action is a manual refresh only.
  const remote = useMutation({
    mutationFn:()=>api.social.check(assembly,post.id),retry:false,
    onSuccess:async()=>{await Promise.all([qc.invalidateQueries({queryKey:["social",assembly]}),
      qc.invalidateQueries({queryKey:["playlist"]})]);},
  });
  const result = post;
  const pending = ["uploading","submitting","processing"].includes(result.status);
  const label = {uploading: "Uploading", submitting: "Submitting", processing: "Processing", published: "Published",
    failed: "Failed", unknown: "Check Zernio", removed:"Removed"}[result.status];
  return <div className="space-y-2 rounded-lg border border-white/10 bg-surface p-3 text-xs">
    <div className="flex flex-wrap items-center gap-2">
      {pending ? <Loader2 className="animate-spin text-accent" size={14}/> :
        result.status === "published" && <CheckCircle2 size={15} className="text-emerald-300"/>}
      <strong>{label}</strong> · {networks[post.platform]} · @{post.username.replace(/^@/, "")}
      {result.url && result.status!=="removed" && <a className="ml-auto inline-flex items-center gap-1 text-accent" href={result.url} target="_blank" rel="noreferrer">View post <ArrowUpRight size={13}/></a>}
      {result.status==="published" && (!result.remote_id || !result.linkable) && <button type="button" className="text-zinc-400 hover:underline" disabled={removed.isPending || remote.isPending}
        onClick={markRemoved}>Mark as removed</button>}
      {post.remote_id && (!result.url || result.platform==="tiktok" && result.linkable==null) && ["processing","published"].includes(result.status) &&
        <button type="button" className="ml-auto text-accent" disabled={!active || remote.isPending} onClick={() => remote.mutate()}>{result.status==="published"?"Check post link":"Check upload"}</button>}
    </div>
    {pending && <p className="text-zinc-400">It may take a few minutes to appear on your profile.</p>}
    {removed.error && <p className="text-amber-300" role="alert">{removed.error.message}</p>}
    {(result.message || remote.error && post.status!=="removed" && !post.url) &&
      <p className="text-amber-300">{result.message || remote.error?.message}</p>}
    {result.status === "unknown" && <a className="inline-block text-accent" href="https://zernio.com/dashboard" target="_blank" rel="noreferrer">Open Zernio ↗</a>}
  </div>;
}

export default function ZernioPanel(props: Props) {
  const {platform, accounts, enabled, loading, error, refresh} = props;
  const [picked, pick] = useState("");
  const account = releaseDestination(accounts,picked);
  useEffect(()=>{
    if(!picked && account && !loading) pick(destinationKey(account));
  },[picked,account,loading]);
  const label = networks[platform];
  return <div className="studio-panel space-y-4 p-4 text-[13px]">
    <div className="flex items-center justify-between gap-3">
      <h3 className="font-semibold">{platform === "instagram" ? "Instagram Reel" : "TikTok video"}</h3>
      <Link href="/connections#zernio" target="_blank" className="inline-flex items-center gap-1 text-xs text-accent">Zernio settings <ArrowUpRight size={13}/></Link>
    </div>
    {!enabled ? <div className="space-y-4 text-zinc-300">
      <p className="leading-5">Connect {label} in Zernio and save your API key in Studio. One key works for both TikTok and Instagram.</p>
      <div className="flex flex-wrap items-center gap-4">
        <Link className="studio-primary" href="/connections#zernio" target="_blank">Add Zernio key <ArrowUpRight size={14}/></Link>
        <ConnectAccounts/>
      </div>
    </div> : <>
      <div className="flex items-end gap-2">
        <label className="min-w-0 flex-1"><span className="studio-label">Post to</span>
          <select className="studio-input" value={account ? destinationKey(account) : ""} onChange={e => pick(e.target.value)} disabled={loading}>
            <option value="" disabled>{loading ? "Checking Zernio…" : "Select a " + label + " account"}</option>
            {accounts.map(a => <option key={a.id} value={destinationKey(a)}>@{a.username.replace(/^@/,"")}{a.reconnect ? " · Reconnect" : ""}</option>)}
          </select>
        </label>
        <button type="button" className="studio-button" aria-label="Refresh Zernio accounts" onClick={refresh}><RefreshCw size={15}/></button>
      </div>
      {!!picked && !account && !loading && <p className="text-amber-300">Destination changed. Choose an account again.</p>}
      {error ? <p role="alert" className="text-amber-300">{error}</p> :
        !loading && (!accounts.length || account?.reconnect) ? <p className="text-zinc-400">Connect {platform === "instagram" ? "an Instagram professional account" : "a TikTok account"}. <ConnectAccounts/></p>
        : account && <Composer {...props} account={account} key={account.id + account.username}/>}
    </>}
  </div>;
}

function Composer({platform, format, assembly, account, video, posts, caption: initial, label, playable, drafts, draftKey, onEdit, hashtags, thumbnail}: Props & {account: Account}) {
  const confirm = useConfirm();
  const qc = useQueryClient();
  const tiktok = platform === "tiktok";
  const key = draftKey + "/" + destinationKey(account);
  const body = drafts[key] ?? initial(account);
  const caption = body.trim() ? withHashtags(body,hashtags.tags) : "";
  const [controls, setControls] = useState(initialControls);
  const {privacy, ai, promotion, own, paid, interaction} = controls;
  const feed = controls.feed[format];
  const [reviewed, review] = useState(false);
  useEffect(() => review(false), [video?.url, caption, playable, thumbnail.file]);
  const limits = useLimits(account);
  const info = limits.data;
  const visibility = tiktok ? tiktokVisibility(info,privacy) : undefined;
  const existing = posts.find(p => p.account_id === account.id && p.platform === platform && p.video_id === video?.id && p.status !== "removed");
  const submit = useMutation({mutationFn: (post:SocialPublish)=>api.social.release(assembly,releaseForm({
    confirmed:true,previewed:true,clip_id:format==="short"?video!.source:undefined,
    posts:[{...post,video_id:video!.id,version:video!.version!,format}],
  },{[format]:thumbnail})), retry: false,
    onSettled: async () => {await Promise.all([qc.invalidateQueries({queryKey: ["social", assembly]}),
      qc.invalidateQueries({queryKey:["playlist"]}),qc.invalidateQueries({queryKey:["zernio","limits"]})]);}});
  const commercial = promotionType(controls);
  const issue = hashtags.issue || limits.error?.message || (thumbnail.loading ? "Loading thumbnail…" : !info ? "Checking publishing limits…" :
    videoIssue(platform, video, info) || captionIssue(caption,"") || (!playable ? "Wait for the prepared video to load." :
      tiktok && !visibility ? "Choose who can see this TikTok." :
      promotion && !paid && !own ? "Choose which brand this post promotes." : ""));
  const name = networks[platform];
  const destination = "@" + account.username.replace(/^@/,"");
  async function send() {
    if (issue || !reviewed || !video?.version || !info || submit.isPending) return;
    if (!await confirm({
      title: "Post to " + name + " now?",
      message: [destination + " · " + label + " · " + clockMs(video.duration_ms), caption.trim(),
        tiktok ? [visibility?.label, ai && "AI disclosed", promotion && "Commercial content"].filter(Boolean).join(" · ")
          : [feed ? "Reel shared to your feed" : "Reels tab only", ai && "AI disclosed"].filter(Boolean).join(" · "),
        thumbnail.file && tiktok && thumbnail.frameMs===undefined ? "TikTok may insert the custom image at the start of the video." : "",
        "Zernio will host the selected media at temporary public URLs and post to " + name + " now.",
        existing ? "Check Zernio for a previous copy before retrying." : ""].filter(Boolean).join("\n\n"),
      confirmLabel: "Post to " + name,
    })) return;
    review(false);
    submit.mutate({platform, account_id: account.id, username: account.username, caption: caption.trim(), privacy:visibility?.value ?? "",
      ...allowedInteractions(info, interaction),
      commercial, disclose_ai: ai, share_to_feed: feed, previewed: true, confirmed: true});
  }
  if (existing && existing.status !== "failed") return <p className="break-words whitespace-pre-wrap text-zinc-400">{existing.caption}</p>;
  return <><Remaining query={limits}/>
    <fieldset disabled={submit.isPending || atLimit(info)} className="min-w-0 space-y-4 disabled:opacity-60">
    {info?.nickname && <p className="text-zinc-400">{info.nickname} · {destination}</p>}
    <label className="block"><span className="studio-label">Caption · {caption.length}/2,200</span>
      <textarea className="studio-input !h-24 py-2" maxLength={2200} value={body} onChange={e => onEdit(key, e.target.value)}/></label>
    <HashtagField draft={hashtags}/>
    <PostControls platform={platform} formats={[format]} info={info} value={controls} onChange={next => {setControls(next); review(false);}}/>
    <label className="flex items-start gap-2 border-t border-white/10 pt-4 text-xs">
      <input type="checkbox" disabled={!playable || !video?.url} checked={reviewed} onChange={e => review(e.target.checked)}/>
      I reviewed the video and caption for {destination}.
    </label>
    {issue && <p className="text-xs text-amber-300">{issue} {limits.isError && <button type="button" className="underline" onClick={() => limits.refetch()}>Retry</button>}</p>}
    {submit.isError && <p className="text-xs text-amber-300" role="alert">{submit.error.message}</p>}
    <button type="button" className="studio-primary w-full disabled:grayscale" disabled={!!issue || !reviewed || limits.isFetching} onClick={send}>
      {submit.isPending ? <Loader2 size={15} className="animate-spin"/> : <Send size={15}/>}{existing?"Retry":"Review"} {name} post</button>
  </fieldset></>;
}
