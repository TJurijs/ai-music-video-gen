"use client";

import {useEffect, useId, useRef, useState} from "react";
import {useMutation, useQuery, useQueryClient} from "@tanstack/react-query";
import {ArrowUpRight, Check, CheckCircle2, Film, Instagram, Loader2, Music2, RefreshCw, Scissors, Send, SlidersHorizontal, X, Youtube} from "lucide-react";
import {api, type ConnectionState, type LivePost, type YouTubeShort, type YouTubeUpload} from "@/lib/api";
import {useConfirm} from "@/components/ConfirmDialog";
import {allowedInteractions, atLimit, networks, onProfile, originalPost, pendingPost, reelPair, tiktokVisibility, videoIssue, type Account, type Network, type SocialPost, type SocialVideo} from "@/lib/social";
import {captionIssue, destinationKey, releaseDestination, failedPost, fitsBudget, formats, loadTemplates, missingPreviews, publicLink, receipt, releaseForm, releaseText,
  youtubeReceipt, youtubeShortDescription, type Destination, type Format, type Release, type Slot, type Templates} from "@/lib/release";
import {clockMs, shortPlaylist} from "@/lib/youtubeShorts";
import {blocked, type LibraryRelease} from "@/lib/playlist";
import {defaultPlaylist, tagLength} from "@/lib/youtubeDefaults";
import type {Scene, Song} from "@/lib/types";
import {TikTokConsent, initialControls, PostControls, promotionType, type Controls} from "./PostControls";
import ReleaseTemplates from "./ReleaseTemplates";
import HashtagField, {type VideoHashtags} from "./VideoHashtags";
import OpenReels from "./OpenReels";
import YouTubeShorts from "./YouTubeShorts";
import {YouTubeThumbnail, type ThumbnailState} from "./YouTubeThumbnails";
import {Remaining, retryHint, useLimits, useThumbnailLimit} from "../PublishingLimits";

type Props = {
  tiktokPaused:boolean;
  title:string; setTitle:(value:string)=>void;
  hashtags:VideoHashtags;
  library?: LibraryRelease;
  assembly:number; song?:Song; scenes:Scene[]; active:boolean; url:string;
  missingCut:boolean; cuts:YouTubeShort[]; rows:YouTubeShort[]; clip?:YouTubeShort; select:(id:string)=>void;
  parent?:YouTubeUpload|null; yt?:ConnectionState["youtube"]; enabled:boolean; accounts:Account[];
  loading:boolean; accountError?:string; videos:SocialVideo[]; posts:SocialPost[];
  lyrics:string; tags:string; thumbnail:ThumbnailState; shortThumbnail:ThumbnailState; error?:string;
};
const channels = ["youtube","tiktok","instagram"] as const;
const social = ["tiktok","instagram"] as const;
const formatNames = {full:"Full video",short:"Short clip"};
const icons = {youtube:Youtube, tiktok:Music2, instagram:Instagram};
const color = {youtube:"text-red-400",tiktok:"text-cyan-300",instagram:"text-pink-400"};
const slot = (p:Destination, f:Format):Slot => (p+"-"+f) as Slot;
const handle = (a:Account) => "@"+a.username.replace(/^@/,"");

export default function ReleasePanel(props:Props) {
  const {active,assembly,scenes,song,yt,parent,cuts,clip,select,accounts,enabled,posts,videos,thumbnail} = props;
  const qc = useQueryClient();
  const confirm = useConfirm();
  const review = useRef<HTMLDialogElement>(null);
  const submitting = useRef(false);
  const attempted = useRef(new Set<string>());
  const player = useRef<HTMLVideoElement>(null);
  const shortPlayer=useRef<HTMLVideoElement>(null);
  const socialShortPlayer=useRef<HTMLVideoElement>(null);
  const area = useRef<HTMLDivElement>(null);
  const fieldId = useId();
  const [picked,pick] = useState<Partial<Record<Network,string>>>({});
  const [excluded,exclude] = useState<Partial<Record<Slot,boolean>>>({});
  const [templates,setTemplates] = useState(loadTemplates);
  const [overrides,setOverrides] = useState<Record<string,string>>({});
  const {title, setTitle} = props;
  const [playlistId,pickPlaylist] = useState<string|undefined>(props.library?.playlistId);
  const [choices,setChoices] = useState<Record<string,Controls>>({});
  const [loaded,setLoaded] = useState<Record<string,boolean>>({});
  const [fullOnly, setFullOnly] = useState(false);
  const [preparationError, setPreparationError] = useState("");
  const [duration,setDuration] = useState(0);
  const [socialPreview,setSocialPreview] = useState(false);
  const socialPlayer = useRef<HTMLVideoElement>(null);
  function switchFraming(next:boolean) {
    const current=(socialPreview ? socialPlayer : player).current;
    const target=(next ? socialPlayer : player).current;
    pause();
    if(current && target && target.readyState>=1)target.currentTime=current.currentTime;
    setSocialPreview(next);
  }
  const [notice,setNotice] = useState("");
  const pause = () => area.current?.querySelectorAll("video").forEach(v=>v.pause());
  useEffect(()=>{ if(!active) pause(); },[active]);
  const channel = yt?.issue ? null : yt?.channel;
  const thumbnailLimit=useThumbnailLimit(channel?.id,active);
  const limit=thumbnailLimit.data;
  useEffect(()=>{
    if(active && (parent?.thumbnail_error || clip?.thumbnail_error))
      void qc.invalidateQueries({queryKey:["youtube-thumbnail-limit",channel?.id]});
  },[active,parent?.thumbnail_error,clip?.thumbnail_error,qc,channel?.id]);
  const options = (p:Network) => accounts.filter(a=>a.platform===p && !a.reconnect);
  const chosen = (p:Network) => {
    if(p==="tiktok" && props.tiktokPaused)return undefined;
    const list = options(p);
    if (!enabled || props.accountError) return undefined;
    return releaseDestination(list,picked[p]);
  };
  const account = {tiktok:chosen("tiktok"), instagram:chosen("instagram")};
  const publishedIds=posts.filter(p=>p.status==="published").map(p=>p.id);
  const youtubeIds=Array.from(new Set([parent?.video_id,...props.rows.map(r=>r.video_id),
    ...(props.library?.item.shorts.map(s=>s.id)??[])].filter(Boolean)));
  const hasReceipts=!!(publishedIds.length || youtubeIds.length);
  const live=useQuery({
    queryKey:["social-live",assembly,publishedIds,youtubeIds,channel?.id,props.tiktokPaused],
    queryFn:()=>api.social.live(assembly), enabled:active && !props.loading && hasReceipts,
    retry:false, staleTime:60000, refetchOnMount:"always", refetchOnWindowFocus:false,
  });
  const results=live.isError ? [] : live.data??[];
  const visibleResults=results.filter(entry=>entry.platform==="youtube"
    ? entry.account_id===channel?.id
    : entry.account_id===account[entry.platform]?.id && entry.username===account[entry.platform]?.username);
  const missing=visibleResults.filter(entry=>entry.status==="missing" &&
    (entry.platform!=="youtube" || entry.format==="short" && visibleResults.some(e=>
      e.platform==="youtube" && e.format==="full" && ["live","private","unlisted"].includes(e.status))));
  const reopen=useMutation({
    mutationFn:(entries:LivePost[])=>api.social.live(assembly,entries.map(e=>e.id)), retry:false,
    onSuccess:async(_,entries)=>{
      setFullOnly(false);
      setNotice("");
      await Promise.all([qc.invalidateQueries({queryKey:["social",assembly]}),
        qc.invalidateQueries({queryKey:["youtube-shorts",assembly]}),qc.invalidateQueries({queryKey:["playlist"]})]);
      if(entries.some(e=>e.platform==="youtube" && e.id===clip?.video_id))select("");
    },
    onError:()=>live.refetch(),
  });
  async function allowReplacement(entries:LivePost[]){
    const names=entries.map(e=>[networks[e.platform],e.username && "@"+e.username.replace(/^@/,""),formatNames[e.format]].filter(Boolean).join(" · "));
    if(await confirm({title:entries.length===1?"Already deleted this post?":"Already deleted these posts?",confirmLabel:"Allow republishing",
      message:names.join("\n")+"\n\nConfirm only posts you deleted yourself. Studio will recheck them and keep the old files in history. Nothing will be posted or deleted online."})){
      reopen.mutate(entries);
    }
  }
  useEffect(()=>{
    if(!active || props.loading)return;
    const pinTikTok=!picked.tiktok && account.tiktok;
    const pinInstagram=!picked.instagram && account.instagram;
    if(pinTikTok || pinInstagram)pick(old=>({...old,
      ...(pinTikTok?{tiktok:destinationKey(pinTikTok)}:{}),
      ...(pinInstagram?{instagram:destinationKey(pinInstagram)}:{})}));
  },[active,props.loading,picked,account.tiktok,account.instagram]);
  const identity = (p:Network)=>[p,account[p]?.id,account[p]?.username].join("/");
  const controls = {tiktok:choices[identity("tiktok")]??initialControls,instagram:choices[identity("instagram")]??initialControls};
  const configure=(p:Network,value:Controls)=>setChoices({...choices,[identity(p)]:value});
  const limits = {tiktok:useLimits(account.tiktok,active),instagram:useLimits(account.instagram,active)};
  const visibility = tiktokVisibility(limits.tiktok.data,controls.tiktok.privacy);
  const lists = useQuery({queryKey:["youtube-playlists",channel?.id], queryFn:()=>api.connections.playlists(channel!.id),
    enabled:active && !!channel && !!yt?.playlist_access, staleTime:60000});
  const playlists = yt?.playlist_access ? lists.data??[] : [];
  const playlist = playlists.find(p=>p.id===(playlistId ?? (shortPlaylist(playlists) || defaultPlaylist(playlists,"public"))));
  const otherShort = clip && props.rows.find(r=>r.video_id && r.start_ms===clip.start_ms && r.end_ms===clip.end_ms);
  const video = {full:videos.find(v=>v.source==="full"),short:videos.find(v=>v.source===clip?.id)};
  const rendering = props.rows.find(row=>row.status==="rendering");
  const source = {full:"full",short:fullOnly ? undefined : clip?.id};
  function sent(p:Destination,f:Format) {
    if(p==="tiktok" && props.tiktokPaused)return "Paused";
    if(props.library) {
      if(p==="youtube" && f==="full")return "Uploaded";
      if(p==="youtube" && f==="short" && props.library.item.shorts.length)
        return props.library.item.shorts.every(c=>c.method==="title")?"Check match":"Uploaded";
      if(p!=="youtube"){
        const hold=blocked(props.library.item,account[p]?.id,f);
        if(hold)return hold;
      }
    }
    if(p==="youtube") return youtubeReceipt(f==="full"?parent:otherShort??clip);
    const post = receipt(posts,p,account[p]?.id??"",video[f]);
    if(!post) return "";
    return {published:"Published",processing:"Processing",uploading:"Queued",submitting:"Submitting",unknown:"Check Zernio",failed:"",removed:""}[post.status];
  }
  function available(p:Destination,f:Format) {
    return !!(source[f] && (p==="youtube"?channel:account[p]) && !sent(p,f));
  }
  function limited(p:Destination,f:Format) {
    if(p==="youtube")return false;
    const info=limits[p].data;
    return atLimit(info) || !fitsBudget(info?.remaining,f,available(p,"full") && !excluded[slot(p,"full")]);
  }
  function failed(p:Destination,f:Format) {
    if(!available(p,f))return false;
    if(p==="youtube")return (f==="full"?parent:clip)?.status==="failed";
    return !!failedPost(posts,account[p],video[f]);
  }
  function checked(p:Destination,f:Format):boolean {
    return available(p,f) && !limited(p,f) && !excluded[slot(p,f)];
  }
  const retries=channels.flatMap(p=>formats.filter(f=>failed(p,f)).map(f=>({p,f})));
  const selectedRetries=retries.filter(({p,f})=>checked(p,f));
  function chooseRetries(){
    exclude(Object.fromEntries(channels.flatMap(p=>formats.map(f=>[slot(p,f),!failed(p,f)]))));
  }
  const include = (p:Destination)=>formats.some(f=>checked(p,f));
  const needsSocial = (f:Format)=>social.some(p=>checked(p,f));
  const yFull = checked("youtube","full"), yShort = checked("youtube","short");
  const covers={full:thumbnail,short:props.shortThumbnail};
  const link = publicLink(parent,yFull);
  const checkedOriginal=visibleResults.find(e=>e.platform==="youtube" && e.format==="full");
  const publicId = parent?.status==="completed" && parent.privacy==="public" &&
    (!checkedOriginal || checkedOriginal.status==="live" || checkedOriginal.status==="unknown") ? parent.video_id : null;
  const required = formats.filter(needsSocial).map(f=>source[f]!);
  const prepareSources = missingPreviews(required,videos);
  const needsCut = !clip && !fullOnly && (props.missingCut || channels.some(p=>!sent(p,"short") && (p==="youtube"?channel:account[p])));
  const preparing = required.some(id=>videos.some(v=>v.source===id && v.status==="rendering"));
  const prepare = useMutation({mutationFn:async (sources:string[])=>{
    for(const id of sources) await api.social.prepare(assembly,id);
  }, retry:false, onError:error=>setPreparationError(error.message),
    onSettled:()=>qc.invalidateQueries({queryKey:["social",assembly]})});
  // Start only local work. Wait for a chosen cut (or an explicit full-only
  // release), and never retry a failed render on a timer or on window focus.
  useEffect(()=>{
    if(!active || props.loading || props.error || needsCut || rendering || prepare.isPending || preparationError) return;
    const next=prepareSources.filter(s=>!attempted.current.has(s) && !videos.some(v=>v.source===s && v.status==="failed"));
    if(!next.length)return;
    next.forEach(id=>attempted.current.add(id));
    prepare.mutate(next);
  },[active,props.loading,props.error,needsCut,rendering,prepareSources,prepare,preparationError,videos]);
  const failedRender = videos.find(v=>prepareSources.includes(v.source) && v.status==="failed");
  const prepareProblem = prepareSources.length>0 && !prepare.isPending && (preparationError ||
    (failedRender && (failedRender.message || "Preview preparation failed.")));
  const localWork = !!rendering || prepare.isPending || preparing || (!props.error && !needsCut && prepareSources.length>0 && !prepareProblem);
  const publish = useMutation({mutationFn:(form:FormData)=>api.social.release(assembly,form),retry:false,
    onSuccess:result=>{
      setChoices({});
      setNotice("Submitted "+result.count+" "+(result.count===1?"post":"posts")+". Processing may take a few minutes.");
    },
    onSettled:async()=>{
      try {
        await Promise.all(["social","youtube-upload","youtube-shorts"].map(name=>qc.invalidateQueries({queryKey:[name,assembly]})));
        await Promise.all([qc.invalidateQueries({queryKey:["playlist"]}),qc.invalidateQueries({queryKey:["zernio","limits"]})]);
      } finally { submitting.current=false; }
    }});
  useEffect(()=>{ if(video.short?.url) area.current?.querySelector<HTMLVideoElement>('video[data-short-original]')?.pause(); },[video.short?.url]);
  const keyFor = (k:keyof Templates) => {
    const dest = k.split("-")[0] as Destination;
    const id = dest==="instagram" || dest==="tiktok" ? identity(dest) : channel?.id;
    return k+"/"+(id??"")+"/"+(k.endsWith("-short") ? clip?.id : "full");
  };
  const edits:Partial<Templates> = {};
  for(const k of Object.keys(templates) as (keyof Templates)[]) {
    const edited = overrides[keyFor(k)];
    if(edited!==undefined) edits[k]=edited;
  }
  // An imported Short's old title stays in history. New posts inherit the full title.
  if(parent?.video_id) edits["youtube-full"]=title;
  const originals = {
    tiktok: checked("tiktok","full")
      ? (visibility?.value==="PUBLIC_TO_EVERYONE" ? pendingPost : "")
      : originalPost(posts,account.tiktok,video.full),
    instagram: checked("instagram","full") ? pendingPost : originalPost(posts,account.instagram,video.full),
  };
  const profiles = {
    tiktok: !!originals.tiktok || onProfile(posts,account.tiktok,video.full),
    instagram: !!originals.instagram || onProfile(posts,account.instagram,video.full),
  };
  const reels = reelPair(posts,account.instagram,video.full,video.short);
  const text = releaseText(templates,{title,artist:song?.artist??"",tags:props.tags,lyrics:props.lyrics},link,edits,originals,profiles,props.hashtags.tags);
  const tags = text.tags.split(",").map(t=>t.trim()).filter(Boolean);
  function edit(k:keyof Templates,value?:string) {
    const updated = {...overrides};
    if(value===undefined) delete updated[keyFor(k)];
    else updated[keyFor(k)]=value;
    setOverrides(updated);
  }
  const issues:string[]=[];
  const model:Release={confirmed:true,previewed:true,posts:[]};
  if(props.library) model.playlist_video=props.library.item.id;
  const media:string[]=[];
  if(props.error) issues.push(props.error);
  if(props.hashtags.issue) issues.push(props.hashtags.issue);
  if(props.library && (props.library.channelId!==channel?.id || parent?.video_id!==props.library.item.id))
    issues.push("The YouTube source changed. Check your channel and refresh the library.");
  if(props.loading) issues.push("Checking your connections…");
  if(formats.some(f=>covers[f].loading && channels.some(p=>checked(p,f))))issues.push("Loading thumbnails…");
  if (rendering || needsCut) issues.push("Choose a Short or select full video only.");
  if(clip && channels.some(p=>checked(p,"short"))) model.clip_id=clip.id;
  if(publicId) model.parent_id=publicId;
  if(yFull || yShort) {
    if(!channel || lists.isLoading) issues.push("Checking YouTube settings…");
    if(lists.error && yt?.playlist_access) issues.push("Check YouTube playlist access.");
    if((yShort || playlistId) && !playlist) issues.push("Choose a playlist for the YouTube upload.");
    if(yShort && (!link || (parent?.video_id && (!publicId || channel?.id!==parent.channel_id)))) issues.push("The Short needs a public full video on this YouTube channel.");
    if(tagLength(tags)>500 || /[<>]/.test(text.tags)) issues.push("Check YouTube tags (500 characters maximum).");
    if(yFull && (/[<>]/.test(text.description) || new TextEncoder().encode(text.description).length>5000))
      issues.push("Check the description (5,000 bytes maximum, no angle brackets).");
    for(const f of formats) if(checked("youtube",f) && channel){
      const name=text[slot("youtube",f)].trim();
      if(name.length>100) issues.push("Shorten the YouTube title to 100 characters or fewer.");
      else if(!name || /[<>\n\r]/.test(name)) issues.push("Check the YouTube title for "+formatNames[f]+".");
      const meta={title:name,channel_id:channel.id,tags,confirmed:true as const};
      if(f==="full") model.full={...meta,privacy:"public",made_for_kids:false,synthetic:true,description:text.description,playlist_id:playlist?.id};
      else model.short={...meta,hashtags:text.shortHashtags,playlist_id:playlist?.id??""};
      media.push(f==="full"?props.url:clip!.url!);
    }
  }
  for(const p of social) if(include(p)){
    const a=account[p]!;
    const info=limits[p].data;
    const config=controls[p]??initialControls;
    if(limits[p].error) issues.push(limits[p].error.message);
    else if(!info || limits[p].isFetching) issues.push("Checking "+networks[p]+" limits…");
    if(info && p==="tiktok" && !visibility) issues.push("Choose TikTok visibility in Review & edit.");
    if(p==="tiktok" && config.paid && config.privacy==="SELF_ONLY") issues.push("Choose a wider audience for paid partnerships.");
    if(config.promotion && !config.paid && !config.own) issues.push("Choose a brand disclosure.");
    for(const f of formats) if(checked(p,f)){
      const item=video[f];
      const caption=text[slot(p,f)].trim();
      const reason=captionIssue(caption,link,f==="short"?originals[p]:"") || videoIssue(p,item,info);
      if(reason) issues.push(networks[p]+" · "+formatNames[f]+" · "+reason);
      if(!item?.version || !item.url) continue;
      media.push(item.url);
      model.posts.push({video_id:item.id,version:item.version,format:f,platform:p,account_id:a.id,username:a.username,
        caption,privacy:p==="tiktok" ? visibility?.value ?? "" : "",...allowedInteractions(info, config.interaction),
        commercial:promotionType(config),disclose_ai:config.ai,share_to_feed:config.feed[f],confirmed:true,previewed:true});
    }
  }
  const count=channels.reduce((n,p)=>n+formats.filter(f=>checked(p,f)).length,0);
  if(count!==model.posts.length+Number(!!model.full)+Number(!!model.short)) issues.push("Preparing previews…");
  if(media.some(url=>loaded[url]===false)) issues.push("A preview could not load. Check the source and reload the page.");
  else if(media.some(url=>!loaded[url])) issues.push("Wait for the selected previews to load.");

  const ready=count>0 && !issues.length && !localWork && !publish.isPending && !reopen.isPending && !prepareProblem;
  function send(){
    if(!ready || submitting.current || !active) return;
    submitting.current=true;
    pause();
    const form=releaseForm(model,covers);
    setNotice("");
    publish.mutate(form);
  }

  function field(k:keyof Templates,label:string,rows=1) {
    const body = text.bodies[k];
    return <div className="min-w-0">
      <div className="studio-label flex justify-between"><label htmlFor={fieldId+k}>{label}</label>
        {edits[k]!==undefined && <button type="button" className="text-accent" onClick={()=>edit(k)}>Use template</button>}
      </div>
      {rows===1 ? <input id={fieldId+k} className="studio-input" value={body} onChange={e=>edit(k,e.target.value)} />
        : <textarea id={fieldId+k} className="studio-input py-2" style={{height:rows*20+20}} value={body} onChange={e=>edit(k,e.target.value)}/>}
      {rows>1 && text[k]!==body.trim() && <p className="mt-1 whitespace-pre-line break-words text-xs text-zinc-400">
        {text[k].startsWith(body.trim()) ? text[k].slice(body.trim().length).trim() : text[k]}
      </p>}
    </div>;
  }

  const completed = channels.every(p=>formats.every(f=>["Uploaded","Published"].includes(sent(p,f))));
  const verified=completed && channels.every(p=>formats.every(f=>visibleResults.some(e=>
    e.platform===p && e.format===f && e.status==="live")));
  const working = !!props.rows.some(r=>r.status==="running") || parent?.status==="running" ||
    posts.some(p=>["processing","uploading","submitting"].includes(p.status));
  const shortFailed = !clip && props.missingCut && props.rows[0]?.status==="failed" && !props.rows[0].url;
  const included = channels.filter(include);
  const label = selectedRetries.length===count && count>0 ? (count===1 ?
    "Retry "+networks[selectedRetries[0].p]+" "+(selectedRetries[0].f==="full"?"Full":"Short") : "Retry "+count+" posts")
    : count===6 ? "Publish all 6 posts" : count===1 ? "Publish 1 post" : "Publish "+count+" posts";
  const blockedRetries=retries.length>0 && retries.every(({p,f})=>limited(p,f));
  const capped=social.some(p=>atLimit(limits[p].data) && formats.some(f=>available(p,f)));
  const issue = issues[0];
  const openReview=()=>{pause();review.current?.showModal();};
  const showSocial = socialPreview && !!video.full?.url;
  function playerFor(f:Format,prepared:boolean){
    const src=prepared?video[f]?.url:f==="full"?props.url:clip?.url;
    if(!src) return null;
    const visible = f==="full" ? prepared===showSocial : !!video.short?.url===prepared;
    return <video key={src} ref={f==="full"?(prepared?socialPlayer:player):(prepared?socialShortPlayer:shortPlayer)} controls playsInline src={src}
      data-short-original={f==="short" && !prepared ? "" : undefined}
      aria-label={formatNames[f]+(prepared?" social preview":" original preview")}
      preload={visible || (prepared ? needsSocial(f) : checked("youtube",f)) ? "auto" : "metadata"}
      className={(visible?"block":"hidden")+" h-full w-full object-contain"}
      onPlay={e=>area.current?.querySelectorAll("video").forEach(v=>{if(v!==e.currentTarget)v.pause();})}
      onLoadedMetadata={e=>{if(f==="full"&&!prepared)setDuration(Math.round(e.currentTarget.duration*1000));}}
      onLoadedData={()=>setLoaded(state=>({...state,[src]:true}))}
      onError={()=>setLoaded(state=>({...state,[src]:false}))}/>;
  }
  const uploadWarnings=[parent,clip].filter(row=>row?.message && row.message!==row.thumbnail_error)
    .map(row=>row?.message).join(" ");
  function thumbnailFor(f:Format) {
    const short=f==="short";
    const row=short?clip:parent;
    const existing=row?.status==="completed" && row.video_id && row.channel_id===channel?.id && !(short && clip?.thumbnail_pending)
      ? {assembly,video:row.video_id,channel:row.channel_id,title:row.title||title,short:short?clip?.id:undefined,
        failure:row.thumbnail_error,failedHash:row.failed_thumbnail_hash,limit}:undefined;
    const ref=short?(video.short?.url?socialShortPlayer:shortPlayer):(showSocial?socialPlayer:player);
    return <div className="mt-3">
      <YouTubeThumbnail key={short?clip?.id:"full"} state={covers[f]} player={ref} format={f} onOpen={pause}
        scenes={short?[]:scenes} existing={existing} disabled={publish.isPending}/>
      {short && clip?.thumbnail_pending && <p role="status" className="mt-2 text-xs text-zinc-400">Waiting for YouTube to process the Short before setting its thumbnail.</p>}
    </div>;
  }
  function linkFor(p:Destination,f:Format){
    if(p==="youtube"){
      const id=f==="full"?parent?.video_id:otherShort?.video_id??clip?.video_id??props.library?.item.shorts[0]?.id;
      return id ? (f==="full"?"https://www.youtube.com/watch?v=":"https://www.youtube.com/shorts/")+id : null;
    }
    const post=receipt(posts,p,account[p]?.id??"",video[f]);
    return post?.username===account[p]?.username ? post?.url : null;
  }
  function destination(p:Destination){
    if(p==="youtube") return channel ? <span>{channel.name}</span> : <a className="text-accent" href="/connections#youtube">Connect channel ↗</a>;
    if(p==="tiktok" && props.tiktokPaused)return <a className="text-accent" href="/connections#zernio">Resume in Connections ↗</a>;
    if(!enabled || props.accountError || !options(p).length)return <a className="text-accent" href="/connections#zernio">{props.loading?"Checking…":"Connect account ↗"}</a>;
    if(options(p).length===1 && account[p])return <span>{p==="tiktok" && limits.tiktok.data?.nickname && limits.tiktok.data.nickname!==account[p]?.username ?
      limits.tiktok.data.nickname+" · ":""}{handle(account[p]!)}</span>;
    return <>{picked[p] && !account[p] && <span className="text-amber-300">Destination changed</span>}
      <select className="studio-input mt-1" value={account[p]?destinationKey(account[p]!):""} aria-label={networks[p]+" destination"}
      onChange={e=>{pick({...picked,[p]:e.target.value});setChoices({});}}>
      <option disabled value="">Select account</option>
      {options(p).map(a=><option value={destinationKey(a)} key={a.id}>{handle(a)}</option>)}
    </select></>;
  }
  function slotControl(p:Destination,f:Format){
    const state=sent(p,f);
    const checks=visibleResults.filter(e=>e.platform===p && e.format===f);
    const found=checks.find(e=>e.status==="live")??checks[0];
    const href=found?.url || linkFor(p,f);
    const name=networks[p]+" "+formatNames[f];
    if(state==="Published" || state==="Uploaded"){
      if(found?.status==="missing")return <span key={f} className="text-center text-xs text-amber-300">Missing</span>;
      if(found?.status==="unknown" || live.isError)return <span key={f} className="text-center text-xs text-amber-300">Unverified</span>;
      if(found?.status==="unlisted" || found?.status==="private")return <span key={f} className="text-center text-xs capitalize text-zinc-400">{found.status}</span>;
    }
    if(state==="Published" || state==="Uploaded")return href?
      <a key={f} title={"Open "+name} aria-label={"Open "+name} href={href} target="_blank" rel="noreferrer"
        className="flex items-center justify-center gap-1 text-xs text-emerald-300 hover:underline"><Check size={14}/>{found?"Live":"Posted"}<ArrowUpRight size={12}/></a>:
      <span key={f} className="text-center text-xs text-emerald-300">{found?"Live":"Posted"}</span>;
    if(state)return <span key={f} className="text-center text-xs text-amber-300">{state}</span>;
    if(!available(p,f))return <span key={f} className="text-center text-zinc-500">—</span>;
    const disabled=limited(p,f);
    return <label key={f} title={disabled?"No upload slot available":undefined}
      className={"flex min-h-9 flex-col items-center justify-center gap-1 "+(disabled?"cursor-not-allowed text-zinc-500":"cursor-pointer text-accent")}>
      <input type="checkbox" disabled={disabled} className="h-4 w-4 cursor-pointer disabled:cursor-not-allowed disabled:opacity-40" checked={checked(p,f)} aria-label={name}
        onChange={e=>exclude({...excluded,[slot(p,f)]:!e.target.checked})}/>
      {failed(p,f) && <span className="text-xs">Retry</span>}
    </label>;
  }
  const shortPicker = <YouTubeShorts assembly={assembly} videoTitle={title} player={player} scenes={scenes}
    selected={clip?.id} onPrepared={id=>{select(id);setFullOnly(false);setPreparationError("");}} hashtags={props.hashtags} localOnly quick playhead={showSocial?socialPlayer:player} onOpen={pause}/>;
  return <div ref={area} className="grid items-start gap-5 text-[13px] lg:grid-cols-[minmax(0,1.65fr)_minmax(374px,1fr)]">
    <section className="studio-panel min-w-0 p-4">
      <div className="grid gap-3 sm:grid-cols-[minmax(0,3fr)_minmax(158px,1fr)]">
        <div className="min-w-0">
          <div className="mb-3 flex min-h-8 flex-wrap items-center gap-2">
            <Film size={16} className="text-zinc-400"/><h3 className="font-semibold">Full video</h3>
            {duration>0 && <span className="text-xs tabular-nums text-zinc-400">{clockMs(duration)}</span>}
            {video.full?.url && <div className="ml-auto flex gap-1 rounded-lg bg-surface p-1" role="group" aria-label="Preview full video for">
              {["Original","TikTok & Instagram"].map((n,i)=><button type="button" key={n}
                className="rounded-md px-2 py-1 text-xs text-zinc-400 aria-pressed:bg-surface-3 aria-pressed:text-accent"
                aria-pressed={showSocial===!!i} onClick={()=>switchFraming(!!i)}>{n}</button>)}
            </div>}
          </div>
          <div className="flex aspect-video w-full items-center overflow-hidden rounded-xl bg-black sm:aspect-auto sm:h-[clamp(240px,25vw,370px)]">
            {playerFor("full",false)}{playerFor("full",true)}
          </div>
          {thumbnailFor("full")}
        </div>
        <div className="min-w-0">
          <div className="mb-3 flex min-h-8 flex-wrap items-center gap-2">
            <Scissors size={16} className="text-zinc-400"/><h3 className="font-semibold">Short</h3>
            {clip && <span className="text-xs text-zinc-400">{+((clip.end_ms-clip.start_ms)/1000).toFixed(1)}s</span>}
          </div>
          <div className={"flex items-center justify-center overflow-hidden rounded-xl sm:h-[clamp(240px,25vw,370px)] "+
            (clip?"h-72 bg-black":"min-h-36 border border-dashed border-accent/30 bg-accent/[.035]")}>
            {rendering ? <div className="flex flex-col items-center gap-3 text-xs text-zinc-300"><Loader2 className="animate-spin text-accent"/>Preparing Short…</div>
              : clip ? <>{playerFor("short",false)}{playerFor("short",true)}</> :
              <div className="flex flex-col items-center gap-4 p-3 text-center">
                <Scissors size={24} className="text-accent/80"/>
                <p className="max-w-40 text-xs leading-5 text-zinc-300">Trim and listen to a highlight from the full video.</p>
                {shortPicker}
              </div>}
          </div>
          {!!clip && !rendering && thumbnailFor("short")}
        </div>
      </div>
      {limit && <div role="status" className="mt-4 flex items-start gap-2 rounded-lg border border-amber-300/15 bg-amber-300/[.04] px-3 py-2.5 text-xs leading-5">
        <Youtube size={16} className="mt-0.5 shrink-0 text-amber-300"/>
        <div>
          <div className="flex flex-wrap gap-x-2 font-medium text-amber-200">
            <span>YouTube thumbnails limited</span><span className="tabular-nums">{retryHint(limit)}</span>
          </div>
          <p className="text-zinc-400">
            {limit.source==="legacy"?"The exact failure time wasn’t recorded. This estimate uses the last saved activity plus 24 hours. ":
              limit.source==="estimate"?"YouTube recommends waiting 24 hours. The exact reset time is unknown. ":""}
            {parent?.thumbnail_error || clip?.thumbnail_error ? "Retry the thumbnail manually. Your video stays published." :
              "New YouTube uploads may use a default thumbnail."}
          </p>
        </div>
      </div>}
      <p className="mt-3 text-xs leading-5 text-zinc-400">
        Each thumbnail applies to new posts of that version. Choose a frame or upload a JPEG or PNG up to 2 MB.
        {formats.some(f=>covers[f].file && covers[f].frameMs===undefined && checked("tiktok",f)) &&
          " TikTok may insert a custom image at the start of the video. Pick a frame to keep the original timing."}
      </p>
      {shortFailed && <p role="alert" className="mt-3 text-amber-300">{props.rows[0].message || "Short preparation failed. Choose a new cut."}</p>}
      <div className="mt-4 flex flex-wrap items-center justify-between gap-2 text-xs text-zinc-400">
        {clip && !rendering ? <>
          {cuts.length>1 ? <select className="studio-input !w-auto max-w-full" value={clip.id} aria-label="Short for this release"
            onChange={e=>{pause();select(e.target.value);setFullOnly(false);setPreparationError("");}}>
            {cuts.map(c=><option key={c.id} value={c.id}>{c.imported?"Imported · "+clockMs(c.end_ms):clockMs(c.start_ms)+" – "+clockMs(c.end_ms)} · {c.aspect_ratio} · {c.title||"Local clip"}</option>)}
          </select> : <span>{clip.imported?"Imported clip":clockMs(clip.start_ms)+" – "+clockMs(clip.end_ms)} · {clip.aspect_ratio}</span>}
          {shortPicker}
        </> : !rendering && <><span>Start the Short at the playhead.</span>
          <label className="flex cursor-pointer items-center gap-2"><input type="checkbox" checked={fullOnly} onChange={e=>setFullOnly(e.target.checked)}/>Full video only</label></>}
      </div>
      {prepareProblem ? <p role="alert" className="mt-3 text-xs text-amber-300">{prepareProblem}{" "}
        <button type="button" className="underline" onClick={()=>{setPreparationError("");prepare.mutate(prepareSources);}}>Retry preparation</button></p>:
        localWork && !rendering ? <p role="status" className="mt-3 flex items-center gap-2 text-xs text-zinc-400"><Loader2 size={14} className="animate-spin"/>Preparing local previews…</p>:null}
    </section>
    <section className="studio-panel min-w-0 p-4 sm:p-5">
      <div className="mb-4 flex items-center justify-between gap-2">
        <h3 className="text-base font-semibold">{completed?"Post status":"Publish to"}</h3>
        {!completed && <span className="text-xs tabular-nums text-zinc-400">{count} selected</span>}
      </div>
      <fieldset disabled={publish.isPending || reopen.isPending} className="min-w-0 space-y-4">
        {!completed && <label className="block"><span className="studio-label">Video title · Full and Short</span>
          <input className="studio-input" value={title} onChange={e=>setTitle(e.target.value)}/></label>}
        {!completed && <HashtagField draft={props.hashtags}/>}
        <div className="divide-y divide-white/[.08]">
          <div className="grid grid-cols-[minmax(0,1fr)_20%_20%] gap-1 pb-2 text-center text-xs text-zinc-400">
            <span className="text-left">Account</span><span>Full</span><span>Short</span>
          </div>
          {channels.map(p=>{
            const Icon=icons[p];
            const cappedAccount=p!=="youtube" && atLimit(limits[p].data);
            return <div key={p} className="grid grid-cols-[minmax(0,1fr)_20%_20%] items-center gap-1 py-2.5">
              <div className="flex min-w-0 items-center gap-2.5">
                <Icon size={19} className={(cappedAccount?"text-zinc-500":color[p])+" shrink-0"}/>
                <div className="min-w-0 flex-1">
                  <div className={"font-medium "+(cappedAccount?"text-zinc-400":"")}>{networks[p]}</div>
                  <div className="mt-0.5 break-words text-xs text-zinc-400">{destination(p)}</div>
                </div>
              </div>
              {formats.map(f=>slotControl(p,f))}
              {p!=="youtube" && account[p] && <div className="col-span-3 flex items-start justify-between gap-1 pl-7">
                <Remaining query={limits[p]}/>
                <button type="button" aria-label={"Refresh "+networks[p]+" limits"} disabled={limits[p].isFetching}
                  className="p-1 text-zinc-400 hover:text-accent" onClick={()=>limits[p].refetch()}>
                  <RefreshCw size={13} className={limits[p].isFetching?"animate-spin":""}/>
                </button>
              </div>}
            </div>;
          })}
        </div>
        {capped && <p className="text-xs text-zinc-400">Greyed out posts stay unsent. Retry manually when slots open.</p>}
        {retries.length>0 && !blockedRetries && selectedRetries.length!==count &&
          <button type="button" className="text-xs text-accent hover:underline" onClick={chooseRetries}>Select failed posts only</button>}
        {hasReceipts && <div className="space-y-2 text-xs">
          <button type="button" className="inline-flex items-center gap-1.5 text-accent hover:underline"
            disabled={live.isFetching || working || props.loading} onClick={()=>{reopen.reset();live.refetch();}}>
            <RefreshCw size={13} className={live.isFetching?"animate-spin":""}/>
            {live.isFetching?"Checking live status…":"Check live status"}
          </button>
          {(live.isError || visibleResults.some(e=>e.status==="unknown")) &&
            <p className="text-amber-300">Some posts could not be verified. Check your connections and try again.</p>}
          {visibleResults.some(e=>e.platform==="youtube" && e.format==="full" && e.status==="missing") &&
            <p className="text-amber-300">The original YouTube video is missing. Check the channel and refresh the playlist.</p>}
          {missing.length>0 && <div className="space-y-2 rounded-lg bg-amber-400/5 p-3">
            <p className="text-amber-200">Confirm only posts you deleted so you can publish again.</p>
            {missing.map(entry=><div key={entry.id} className="flex flex-wrap items-center justify-between gap-2">
              <span>{networks[entry.platform]} · {formatNames[entry.format]}</span>
              <button type="button" disabled={live.isFetching || working} className="text-accent hover:underline"
                onClick={()=>allowReplacement([entry])}>I deleted it</button>
            </div>)}
            {missing.length>1 && <button type="button" disabled={live.isFetching || working} className="studio-button"
              onClick={()=>allowReplacement(missing)}>I deleted all {missing.length}</button>}
          </div>}
          {reopen.isPending && <p role="status">Rechecking before allowing republishing…</p>}
          {reopen.error && <p role="alert" className="text-amber-300">{reopen.error.message}</p>}
        </div>}
        {props.accountError && <p className="text-xs text-amber-300">{props.accountError}</p>}
        {completed ? verified && <p className="flex items-center gap-2 text-sm text-emerald-300"><CheckCircle2 size={16}/>Both versions are live on all three platforms.</p> :
          <div className="space-y-3">
            {include("youtube") && <p className="text-xs leading-5 text-zinc-400">YouTube · Public · Not made for kids · AI disclosed{playlist?" · "+playlist.name:""}</p>}
            {include("tiktok") && <TikTokConsent paid={controls.tiktok.paid}/>}
            {issue && (props.error || (count>0 && !needsCut && !localWork && !prepareProblem)) && <p role="status" className="text-xs text-amber-300">{issue}</p>}
            {count===0 && !needsCut && !props.loading && !capped && <p className="text-xs text-zinc-400">{working?"Publishing is in progress.":"Select the posts to publish. Existing posts are skipped."}</p>}
            <div className="flex flex-wrap gap-2">
              <button type="button" disabled={!count && capped} className="studio-button min-h-11 flex-1" onClick={openReview}><SlidersHorizontal size={15}/>Review &amp; edit</button>
              <button type="button" disabled={!ready} className="studio-primary min-h-11 grow whitespace-nowrap disabled:grayscale" onClick={send}>
                {publish.isPending || localWork?<Loader2 size={16} className="animate-spin"/>:<Send size={15}/>}
                {publish.isPending?"Submitting…":localWork?"Preparing…":needsCut?"Publish":count?label:blockedRetries?"Retry failed posts":capped?"Limit reached":"Publish"}
              </button>
            </div>
            {count>0 && !needsCut && <p className="text-xs leading-5 text-zinc-400">Publishes immediately to {included.map(p=>networks[p]).join(", ")}.
              {model.posts.length>0 && " Zernio hosts temporary public copies."}</p>}
          </div>}
      </fieldset>
      {reels && <OpenReels {...reels} duration={duration || video.full?.duration_ms || 0} title={props.library?.item.title || parent?.title || title} onOpen={pause}/>}
      {notice && !completed && <p role="status" className="mt-3 text-xs text-emerald-300">{notice}</p>}
      {publish.error && <p role="alert" className="mt-3 text-xs text-amber-300">{publish.error.message}</p>}
      {uploadWarnings && <p role="alert" className="mt-3 text-xs text-amber-300">{uploadWarnings}</p>}
    </section>
    <dialog ref={review} aria-label="Review and edit release" className="m-auto max-h-[92dvh] w-[94vw] max-w-3xl overflow-y-auto rounded-2xl border border-white/10 bg-surface p-0 text-[13px] text-zinc-100 shadow-2xl backdrop:bg-black/75">
      <header className="sticky top-0 z-10 flex items-center justify-between gap-3 border-b border-white/10 bg-surface-1 px-5 py-3">
        <h3 className="text-base font-semibold">Review &amp; edit</h3>
        <button type="button" aria-label="Close settings" className="studio-button !p-2" onClick={()=>review.current?.close()}><X size={15}/></button>
      </header>
      <div className="space-y-3 p-4">
        <p className="text-xs leading-5 text-zinc-400">Edits apply to this release.</p>
      {include("youtube") && <section className="studio-panel space-y-3 p-4">
        <h3 className="flex items-center gap-2 font-semibold"><Youtube size={17} className={color.youtube}/>YouTube</h3>
        <p className="text-xs leading-5 text-zinc-400">Public · Music · Not made for kids · AI disclosed · Notifications off</p>
        <div className="grid gap-3 sm:grid-cols-2">
          {yFull && field("youtube-full","Full video title")}
          {yShort && field("youtube-short","Short title")}
        </div>
        {yShort && <div className="break-words text-xs text-zinc-300">
          <span className="studio-label">Short description</span>
          <p className="whitespace-pre-line">{youtubeShortDescription(link,text.shortHashtags) || "A public full video is required."}</p>
        </div>}
        {yt?.playlist_access ? <label className="block"><span className="studio-label">Playlist</span>
          <select className="studio-input" value={playlist?.id??""} onChange={e=>pickPlaylist(e.target.value)}>
            <option value="">{yShort?"Choose playlist":"No playlist"}</option>
            {playlists.map(p=><option key={p.id} value={p.id}>{p.name} · {p.privacy}</option>)}
          </select></label> : <a className="text-xs text-accent" href="/connections#youtube" target="_blank" rel="noreferrer">Enable playlists ↗</a>}
        {lists.isError && <button className="studio-button" onClick={()=>lists.refetch()}>Reload playlists</button>}
        {yFull && field("description","Description",6)}
      </section>}
      {social.map(p=>{
        if(!include(p))return null;
        const Icon=icons[p];
        const info=limits[p].data;
        return <section key={p} className="studio-panel space-y-3 p-4">
          <h3 className="flex flex-wrap items-center gap-2 font-semibold"><Icon size={17} className={color[p]}/>{p==="instagram"?"Instagram Reels":"TikTok"}
            <span className="text-xs font-normal text-zinc-400">{info?.nickname} {handle(account[p]!)}</span></h3>
          {formats.map(f=>checked(p,f) && <div key={f}>{field(slot(p,f),formatNames[f]+" caption",f==="short"?6:4)}</div>)}
          {checked(p,"short") && (text[slot(p,"short")].includes(pendingPost) ?
            <p className="text-xs leading-5 text-zinc-400">Studio will replace <code className="text-accent">{pendingPost}</code> with the full {networks[p]} video URL on {handle(account[p]!)} before sending the Short.</p>
            : !originals[p] && edits[slot(p,"short")]===undefined && templates[slot(p,"short")].includes("{original}") &&
            <p className="text-xs leading-5 text-amber-300">No public full video link for this account. Select the full video, paste its URL or send the Short without a link.</p>)}
          {p==="tiktok" && formats.every(f=>checked(p,f)) && <p className="text-xs text-zinc-400">These settings apply to both videos.</p>}
          <PostControls hideConsent platform={p} formats={formats.filter(f=>checked(p,f))} info={info} value={controls[p]} onChange={next=>configure(p,next)}/>
          {limits[p].error && <button className="studio-button" onClick={()=>limits[p].refetch()}>Retry</button>}
        </section>;
      })}
        <ReleaseTemplates value={templates} apply={setTemplates}/>
      </div>
      <footer className="sticky bottom-0 flex items-center justify-end gap-3 border-t border-white/10 bg-surface-1 px-5 py-3">
        <span className="text-xs text-zinc-400">Nothing is posted until you publish.</span>
        <button type="button" className="studio-primary" onClick={()=>review.current?.close()}><Check size={15}/>Done</button>
      </footer>
    </dialog>
  </div>;
}
