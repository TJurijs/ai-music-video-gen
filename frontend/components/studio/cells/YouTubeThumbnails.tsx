"use client";
import { useEffect, useRef, useState } from "react";
import { Film, ImagePlus, X } from "lucide-react";
import { savedThumbnail, thumbnailLimit } from "@/lib/youtubeDefaults";
import type { Scene } from "@/lib/types";
import VideoFramePicker from "./VideoFramePicker";

function localThumbnail(key: string, file?: File | null): Promise<File | null> {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open("studio-youtube", 1);
    request.onupgradeneeded = () => request.result.createObjectStore("thumbnails");
    request.onerror = () => reject(request.error);
    request.onsuccess = () => {
      const db = request.result;
      const tx = db.transaction("thumbnails", file === undefined ? "readonly" : "readwrite");
      const store = tx.objectStore("thumbnails");
      const read = file === undefined ? store.get(key) : undefined;
      if (file) store.put({ file }, key);
      else if (file === null) store.delete(key);
      tx.oncomplete = () => resolve(file ?? savedThumbnail(read?.result));
      tx.onabort = () => reject(tx.error);
      db.close();
    };
  });
}

export function useThumbnail(key: string) {
  const [file, setFile] = useState<File | null>(null);
  const [loading, setLoading] = useState(true);
  const [temporary, setTemporary] = useState(false);
  useEffect(() => {
    let active = true;
    setLoading(true);
    setFile(null);
    setTemporary(false);
    localThumbnail(key).then(saved => { if (active) setFile(saved); })
      .catch(() => { if (active) setTemporary(true); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [key]);
  function update(next: File | null) {
    setFile(next);
    localThumbnail(key, next).catch(() => setTemporary(true));
  }
  return { file, loading, temporary, update };
}

function Preview({ file }: { file: File }) {
  const [src, setSrc] = useState("");
  useEffect(() => {
    const url = URL.createObjectURL(file);
    setSrc(url);
    return () => URL.revokeObjectURL(url);
  }, [file]);
  if (!src) return null;
  return <a href={src} download={file.type === "image/png" ? "thumbnail.png" : "thumbnail.jpg"}
    className="block w-40 overflow-hidden rounded-md border border-white/10 bg-black hover:border-accent"
    title="Save thumbnail" aria-label="Save thumbnail">
    <img src={src} alt="Thumbnail" className="aspect-video w-full object-contain" />
  </a>;
}

export function YouTubeThumbnail({ state, scenes, player, uploaded = false }: {
  state: ReturnType<typeof useThumbnail>; scenes: Scene[]; player: React.RefObject<HTMLVideoElement | null>;
  uploaded?: boolean;
}) {
  const { file, loading, temporary, update } = state;
  const [picker, setPicker] = useState<{ src: string; time: number }>();
  const [error, setError] = useState("");
  const field = useRef<HTMLInputElement>(null);
  function choose(next: File) {
    setPicker(undefined);
    if (!["image/jpeg", "image/png"].includes(next.type) || !next.size || next.size > thumbnailLimit) {
      setError("Choose a JPEG or PNG up to 2 MB.");
      return;
    }
    setError("");
    update(next);
  }
  if (uploaded) return file ? <Preview file={file} /> : null;
  if (loading) return <p className="text-xs text-zinc-400">Checking saved thumbnail…</p>;
  return <div className="space-y-2 text-xs">
    <div className="flex flex-wrap items-center gap-2">
      <button type="button" className="studio-button" onClick={() => {
        const video = player.current;
        if (!video?.src) { setError("Wait for the export to load."); return; }
        video.pause();
        setError("");
        // A cached no-CORS range from the main player cannot be used for canvas capture.
        const src = new URL(video.currentSrc || video.src);
        src.searchParams.set("preview", "thumbnail");
        setPicker({ src: src.href, time: video.currentTime });
      }}><Film size={14}/>Find frame in video</button>
      <button type="button" className="studio-button" onClick={() => field.current?.click()}>
        <ImagePlus size={14}/>{file ? "Replace file" : "Choose file"}
      </button>
      <input type="file" ref={field} hidden accept="image/jpeg,image/png" aria-label="Custom thumbnail" onChange={e => {
        const next = e.target.files?.[0];
        e.target.value = "";
        if (next) choose(next);
      }} />
    </div>
    {file ? <div className="flex items-start gap-1">
      <Preview file={file} />
      <button type="button" className="p-1 text-zinc-400 hover:text-white" aria-label="Remove thumbnail"
        onClick={() => { setError(""); update(null); }}><X size={14}/></button>
    </div> : <p className="text-zinc-400">Optional · JPEG or PNG up to 2 MB</p>}
    {picker && <VideoFramePicker scenes={scenes} start={picker.time} src={picker.src}
      onChoose={choose} onClose={() => setPicker(undefined)} />}
    {error && <p role="alert" className="text-amber-300">{error}</p>}
    {temporary && <p role="status" className="text-amber-300">Browser storage unavailable. The thumbnail won’t be saved here.</p>}
  </div>;
}
