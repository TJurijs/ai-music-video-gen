"use client";

import {useRef} from "react";
import {ArrowUpRight, Check, QrCode, X} from "lucide-react";
import {QRCodeSVG} from "qrcode.react";

type Props = {shortUrl:string; fullUrl:string; title:string; duration:number; onOpen:()=>void};

export default function OpenReels({shortUrl,fullUrl,title,duration,onOpen}:Props) {
  const dialog=useRef<HTMLDialogElement>(null);
  const seconds=Math.round(duration/1000);
  const time=seconds ? " · "+Math.floor(seconds/60)+":"+String(seconds%60).padStart(2,"0") : "";
  const reels = [{url:shortUrl, label:"Short"}, {url:fullUrl, label:"Full video"+time}];
  return <div className="mt-4 border-t border-white/10 pt-3">
    <button className="studio-button w-full" type="button" onClick={()=>{onOpen();dialog.current?.showModal();}}>
      <QrCode size={16}/>Open Reels on your phone
    </button>
    <dialog ref={dialog} aria-label="Open Instagram Reels"
      className="m-auto max-h-[92dvh] w-[94vw] max-w-md overflow-y-auto rounded-2xl border border-white/10 bg-surface-1 p-5 text-zinc-100 shadow-2xl backdrop:bg-black/75">
      <div className="flex items-center justify-between gap-3">
        <h3 className="text-base font-semibold">Open Instagram Reels</h3>
        <button className="studio-button !p-2" aria-label="Close" type="button" onClick={()=>dialog.current?.close()}><X size={15}/></button>
      </div>
      <p className="mt-2 text-sm text-zinc-300">{title}</p>
      <p className="mt-2 text-xs leading-5 text-zinc-400">Scan a code with your phone or select a video to open it on Instagram.</p>
      <div className="my-5 grid grid-cols-2 gap-4">
        {reels.map(({url,label})=><a key={url} href={url} target="_blank" rel="noreferrer"
          className="flex flex-col items-center gap-2 text-center text-sm text-accent hover:underline">
          <QRCodeSVG value={url} size={188} marginSize={4} level="M" aria-hidden="true" className="h-auto w-full max-w-[188px] rounded-lg"/>
          <span>{label} <ArrowUpRight size={13} className="inline"/></span>
        </a>)}
      </div>
      <div className="mt-4 flex justify-end">
        <button type="button" className="studio-button" onClick={()=>dialog.current?.close()}><Check size={14}/>Close</button>
      </div>
    </dialog>
  </div>;
}
