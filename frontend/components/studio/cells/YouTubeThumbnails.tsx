"use client";
import { useEffect, useRef, useState } from "react";
import { Film, ImagePlus, X } from "lucide-react";
import { thumbnailLimit } from "@/lib/youtubeDefaults";
import type { Scene } from "@/lib/types";
import VideoFramePicker from "./VideoFramePicker";

type Draft = { test: boolean; files: File[] };
const empty: Draft = { test: false, files: [] };

// Keep alternatives in this browser only. The upload request includes just A.
function localDraft(key: string, value?: Draft): Promise<Draft> {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open("studio-youtube", 1);
    request.onupgradeneeded = () => request.result.createObjectStore("thumbnails");
    request.onerror = () => reject(request.error);
    request.onsuccess = () => {
      const db = request.result;
      const tx = db.transaction("thumbnails", value ? "readwrite" : "readonly");
      const store = tx.objectStore("thumbnails");
      const read = value ? undefined : store.get(key);
      if (value) {
        if (value.files.length || value.test) store.put(value, key);
        else store.delete(key);
      }
      tx.oncomplete = () => resolve(value ?? read?.result ?? empty);
      tx.onabort = () => reject(tx.error);
      db.close();
    };
  });
}

export function useThumbnails(key: string) {
  const [draft, setDraft] = useState<Draft>(empty);
  const [loading, setLoading] = useState(true);
  const [temporary, setTemporary] = useState(false);
  useEffect(() => {
    let active = true;
    localDraft(key).then(d => { if (active) setDraft(d); })
      .catch(() => { if (active) setTemporary(true); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [key]);
  function update(next: Draft) {
    setDraft(next);
    localDraft(key, next).catch(() => setTemporary(true));
  }
  return { draft, loading, temporary, update };
}

function Preview({ file, i }: { file: File; i: number }) {
  const [src, setSrc] = useState("");
  useEffect(() => {
    const url = URL.createObjectURL(file);
    setSrc(url);
    return () => URL.revokeObjectURL(url);
  }, [file]);
  const letter = "ABC"[i];
  if (!src) return null;
  return <a href={src} download={"thumbnail-" + letter + (file.type === "image/png" ? ".png" : ".jpg")}
    className="block overflow-hidden rounded-md border border-white/10 bg-black hover:border-accent" title={"Save thumbnail " + letter}>
    <img src={src} alt={"Thumbnail " + letter} className="aspect-video w-full object-contain" />
    <span className="block bg-surface-2 px-2 py-1 text-[11px] text-accent">Save {letter} ↓</span>
  </a>;
}

export function YouTubeThumbnails({ state, scenes, player, eligible, uploaded = false }: {
  state: ReturnType<typeof useThumbnails>; scenes: Scene[]; player: React.RefObject<HTMLVideoElement | null>;
  eligible: boolean; uploaded?: boolean;
}) {
  const { draft, loading, temporary, update } = state;
  const [picker, setPicker] = useState<{ index: number; src: string; time: number }>();
  const [error, setError] = useState("");
  const field = useRef<HTMLInputElement>(null);
  const active = draft.test && eligible;
  const { files } = draft;
  const next = files.length < (active ? 3 : 1) ? files.length : 0;
  const letter = "ABC"[next];
  function choose(file: File, index: number) {
    setPicker(undefined);
    if (!["image/jpeg", "image/png"].includes(file.type) || !file.size || file.size > thumbnailLimit) {
      setError("Choose a JPEG or PNG up to 2 MB.");
      return;
    }
    setError("");
    const changed = files.slice();
    changed[index] = file;
    update({ ...draft, files: changed });
  }
  if (loading) return <p className="text-xs text-zinc-400">Checking saved thumbnails…</p>;
  if (uploaded && !files.length && !draft.test) return null;
  return <div className="space-y-2 text-xs">
    {!uploaded && <>
      <label className="flex items-center gap-2 text-zinc-200">
        <input type="checkbox" checked={active} disabled={!eligible}
          onChange={e => update({ ...draft, test: e.target.checked })} />
        Prepare a thumbnail A/B test
      </label>
      {!eligible && <p className="text-zinc-400">Tests need public or unlisted visibility and a general audience.</p>}
      <div className="flex flex-wrap items-center gap-2">
        <button type="button" className="studio-button" onClick={() => {
          const video = player.current;
          if (!video?.src) { setError("Wait for the export to load."); return; }
          video.pause();
          setError("");
          // A cached no-CORS range from the main player cannot be used for canvas capture.
          const src = new URL(video.currentSrc || video.src);
          src.searchParams.set("preview", "thumbnail");
          setPicker({ index: next, src: src.href, time: video.currentTime });
        }}><Film size={14}/>{files[next] ? "Replace A from video" : active ? "Find frame " + letter : "Find frame in video"}</button>
        <button type="button" className="studio-button" onClick={() => field.current?.click()}><ImagePlus size={14}/>{files[next] ? "Replace A" : "Choose file"}</button>
        <input type="file" ref={field} hidden accept="image/jpeg,image/png" aria-label="Custom thumbnail" onChange={e => {
          const file = e.target.files?.[0];
          e.target.value = "";
          if (file) choose(file, next);
        }} />
      </div>
      {!files.length && !active && <p className="text-zinc-400">Optional thumbnail · JPEG or PNG up to 2 MB</p>}
      {picker && <VideoFramePicker scenes={scenes} start={picker.time} src={picker.src} slot={"ABC"[picker.index]}
        onChoose={file => choose(file, picker.index)} onClose={() => setPicker(undefined)} />}
    </>}
    {error && <p role="alert" className="text-amber-300">{error}</p>}
    {temporary && <p role="status" className="text-amber-300">Browser storage unavailable. Download your choices before leaving.</p>}
    {files.length > 0 && <div className="grid max-w-lg grid-cols-3 gap-2">
      {files.map((file, i) => <div key={i} className="min-w-0">
        <Preview i={i} file={file} />
        {!uploaded && <div className="mt-1 flex items-center justify-between gap-1">
          {!i ? <span className="text-zinc-400">Primary</span> : <button type="button" className="text-accent"
            onClick={() => update({ ...draft, files: [file, ...files.filter((_, n) => n !== i)] })}>Make A</button>}
          <button type="button" className="p-1 text-zinc-400 hover:text-white" aria-label={"Remove thumbnail " + "ABC"[i]}
            onClick={() => update({ ...draft, files: files.filter((_, n) => n !== i) })}><X size={14}/></button>
        </div>}
      </div>)}
    </div>}
    {active && <p className="leading-5 text-zinc-400">
      {uploaded ? "Download your choices here. Open YouTube Studio on desktop and choose A/B Testing under Thumbnail to start. Advanced features are required."
        : "Only A uploads. Save up to three options here, then start the test in YouTube Studio on desktop. Advanced features are required."}
    </p>}
    {!active && files.length > 1 && <p className="text-zinc-400">Alternatives stay in this browser. Only A is included with the upload.</p>}
    {uploaded && <button type="button" onClick={() => update(empty)} className="text-zinc-400 underline">Clear local choices</button>}
  </div>;
}
