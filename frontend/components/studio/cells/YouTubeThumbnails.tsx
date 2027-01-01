"use client";
import {useEffect, useRef, useState} from "react";
import {Camera, ImagePlus, X} from "lucide-react";
import {useMutation, useQueryClient} from "@tanstack/react-query";
import {api, type ThumbnailLimit} from "@/lib/api";
import {savedThumbnail, thumbnailAction, thumbnailLimit} from "@/lib/youtubeDefaults";
import {useConfirm} from "@/components/ConfirmDialog";
import type {Cover, Format} from "@/lib/release";
import type {Scene} from "@/lib/types";
import VideoFramePicker from "./VideoFramePicker";

function localThumbnail(key:string, next?:Cover):Promise<Cover> {
  return new Promise((resolve,reject)=>{
    const request=indexedDB.open("studio-youtube",1);
    request.onupgradeneeded=()=>request.result.createObjectStore("thumbnails");
    request.onerror=()=>reject(request.error);
    request.onsuccess=()=>{
      const db=request.result;
      const tx=db.transaction("thumbnails",next?"readwrite":"readonly");
      const store=tx.objectStore("thumbnails");
      const read=!next?store.get(key):undefined;
      if(next?.file)store.put(next,key);
      else if(next)store.delete(key);
      tx.oncomplete=()=>resolve(next??{file:savedThumbnail(read?.result),frameMs:read?.result?.frameMs});
      tx.onabort=()=>reject(tx.error);
      db.close();
    };
  });
}

export function useThumbnail(key:string) {
  const [saved,setSaved]=useState<{key:string;cover:Cover;temporary:boolean}>();
  useEffect(()=>{
    let active=true;
    if(key)localThumbnail(key).then(cover=>{
      if(active)setSaved({key,cover,temporary:false});
    }).catch(()=>{if(active)setSaved({key,cover:{file:null},temporary:true});});
    return ()=>{active=false;};
  },[key]);
  function update(file:File|null,frameMs?:number){
    if(!key)return;
    const cover={file,frameMs};
    setSaved({key,cover,temporary:false});
    localThumbnail(key,cover).catch(()=>setSaved(old=>old?.cover===cover?{...old,temporary:true}:old));
  }
  // Never reuse another cut's image while its selection is loading.
  const current=saved?.key===key?saved:undefined;
  return {file:current?.cover.file??null,frameMs:current?.cover.frameMs,
    loading:!!key && !current,temporary:!!current?.temporary,update};
}

export type ThumbnailState=ReturnType<typeof useThumbnail>;

function Preview({file}:{file:File}){
  const [src,setSrc]=useState("");
  useEffect(()=>{
    const url=URL.createObjectURL(file);
    setSrc(url);
    return ()=>URL.revokeObjectURL(url);
  },[file]);
  if(!src)return null;
  return <a href={src} download={file.type==="image/png"?"thumbnail.png":"thumbnail.jpg"}
    className="block shrink-0 overflow-hidden rounded border border-white/10 bg-black hover:border-accent"
    title="Save thumbnail" aria-label="Save thumbnail">
    <img src={src} alt="Selected thumbnail" className="h-16 max-w-32 object-contain"/>
  </a>;
}

type ExistingUpload={assembly:number;channel:string;video:string;short?:string;title:string;
  failure?:string|null;failedHash?:string|null;limit?:ThumbnailLimit|null};

function UpdateYouTube({upload,file,frameMs}:{upload:ExistingUpload}&Cover){
  const confirm=useConfirm();
  const qc=useQueryClient();
  // Mount after the saved draft loads, even if it has no image yet.
  const [original,setOriginal]=useState<Cover>({file,frameMs});
  const [choice,setChoice]=useState<{file:File;action:"retry"|"update"}|null>(null);
  useEffect(()=>{
    let active=true;
    thumbnailAction(original,{file,frameMs},upload.failedHash).then(action=>{
      if(active)setChoice(action && file?{file,action}:null);
    }).catch(()=>{if(active)setChoice(null);});
    return ()=>{active=false;};
  },[original,file,frameMs,upload.failedHash]);
  const update=useMutation({mutationFn:(selection:{file:File;frameMs?:number})=>api.connections.replaceThumbnail(
    upload.assembly,upload.video,upload.channel,selection.file,upload.short),retry:false,
    onSuccess:(_,selection)=>{
      setOriginal(selection);
      setChoice(null);
    },
    onSettled:()=>Promise.all([
      qc.invalidateQueries({queryKey:[upload.short?"youtube-shorts":"youtube-upload",upload.assembly]}),
      qc.invalidateQueries({queryKey:["youtube-thumbnail-limit",upload.channel]}),
      qc.invalidateQueries({queryKey:["playlist"]}),
    ])});
  const waiting=upload.limit?.source==="retry_after" && Date.parse(upload.limit.retry_at)>Date.now();
  async function replace(){
    if(!file || file!==choice?.file || update.isPending || waiting)return;
    if(await confirm({title:"Update the published YouTube thumbnail?",
      message:upload.title+"\n"+(upload.short?"Short":"Full video")+" · "+upload.video+
        "\n\nOnly the YouTube thumbnail will change. The existing video, views and comments stay in place.",
      confirmLabel:"Update thumbnail"}))update.mutate({file,frameMs});
  }
  if(!file)return upload.failure?<p className="text-amber-300">Thumbnail failed. Choose an image to retry.</p>:null;
  if(update.isSuccess && update.variables.file===file)return <span className="text-emerald-300" role="status">YouTube thumbnail updated</span>;
  if(choice?.file!==file)return upload.failure && !choice?
    <p className="text-amber-300">The last thumbnail failed. Choose a new image to update it.</p>:null;
  const error=update.isError && update.variables.file===file?update.error.message.replace(/^\d+:\s*/,""):null;
  const retry=choice.action==="retry";
  return <div>
    {(error || (retry && upload.failure)) && <p className="text-amber-300" role="alert">
      {upload.limit && /limit|quota/i.test(error || upload.failure || "") ? "Thumbnail not applied" : error || upload.failure}
    </p>}
    <button type="button" className="text-left text-accent hover:underline disabled:cursor-not-allowed disabled:text-zinc-500" disabled={update.isPending || waiting} onClick={replace}>
      {update.isPending?"Updating…":retry?"Retry thumbnail":"Update on YouTube"}</button>
  </div>;
}

export function YouTubeThumbnail({state,scenes,player,uploaded=false,format="full",onOpen,existing,disabled=false}:{
  state:ThumbnailState; scenes:Scene[]; player:React.RefObject<HTMLVideoElement|null>; uploaded?:boolean;
  format?:Format; onOpen?:()=>void; existing?:ExistingUpload; disabled?:boolean;
}){
  const {file,frameMs,loading,temporary,update}=state;
  const [picker,setPicker]=useState<{src:string;time:number}>();
  const [error,setError]=useState("");
  const field=useRef<HTMLInputElement>(null);
  const label=format==="short"?"Short":"Full video";
  function choose(next:File,ms?:number){
    setPicker(undefined);
    if(!["image/jpeg","image/png"].includes(next.type)||!next.size||next.size>thumbnailLimit){
      setError("Choose a JPEG or PNG up to 2 MB.");
      return;
    }
    setError("");
    update(next,ms);
  }
  if(uploaded)return file?<Preview file={file}/>:null;
  if(loading)return <p className="text-xs text-zinc-400">Loading thumbnail…</p>;
  function pick(){
    const video=player.current;
    if(!video?.src){setError("Wait for the video to load.");return;}
    onOpen?.();
    video.pause();
    setError("");
    // Avoid reusing a cached range fetched without CORS for the main player.
    const src=new URL(video.currentSrc||video.src);
    src.searchParams.set("preview","thumbnail");
    setPicker({src:src.href,time:video.currentTime||0});
  }
  return <fieldset disabled={disabled} aria-label={label+" thumbnail"} className="min-w-0 space-y-2 text-xs">
    <div className="flex flex-wrap items-center gap-1.5">
      <button type="button" className="studio-button !px-2" onClick={pick}
        aria-label={"Choose "+label.toLowerCase()+" thumbnail frame"} title="Choose a frame from the video">
        <Camera size={14}/>{file?"Change frame":"Thumbnail"}</button>
      <button type="button" className="studio-button !px-2" onClick={()=>field.current?.click()}
        aria-label={"Upload "+label.toLowerCase()+" thumbnail"} title="Upload a JPEG or PNG up to 2 MB">
        <ImagePlus size={14}/><span className="sr-only">Choose file</span></button>
      <input type="file" ref={field} hidden accept="image/jpeg,image/png" aria-label={label+" thumbnail file"} onChange={e=>{
        const next=e.target.files?.[0];
        e.target.value="";
        if(next)choose(next);
      }}/>
    </div>
    {file && <div className="flex flex-wrap items-center gap-2">
      <Preview file={file}/>
      <div className="min-w-0 space-y-1">
        <div className="flex items-center gap-1 text-zinc-400">
          {frameMs===undefined?"Custom image":Math.floor(frameMs/60000)+":"+((frameMs%60000)/1000).toFixed(2).padStart(5,"0")}
          <button type="button" aria-label={"Remove "+label.toLowerCase()+" thumbnail"} className="p-1 hover:text-white"
            onClick={()=>{setError("");update(null);}}><X size={14}/></button>
        </div>
      </div>
    </div>}
    {existing && <UpdateYouTube key={existing.video} upload={existing} file={file} frameMs={frameMs}/>}
    {picker && <VideoFramePicker scenes={scenes} start={picker.time} src={picker.src}
      onChoose={choose} onClose={()=>setPicker(undefined)}/>}
    {error && <p role="alert" className="text-amber-300">{error}</p>}
    {temporary && <p role="status" className="text-amber-300">Browser storage unavailable. This choice lasts until you leave the page.</p>}
  </fieldset>;
}
