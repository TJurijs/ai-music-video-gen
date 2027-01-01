"use client";

import {useState} from "react";
import {Check, SlidersHorizontal} from "lucide-react";
import {defaults, templateKey, type Templates} from "@/lib/release";

const labels: Record<keyof Templates,string> = {
  "youtube-full":"YouTube title", "youtube-short":"YouTube Short title",
  description:"Video description", tags:"YouTube search keywords",
  "tiktok-full":"TikTok · Full", "tiktok-short":"TikTok · Short",
  "instagram-full":"Instagram · Full", "instagram-short":"Instagram · Short",
};

export default function ReleaseTemplates({value, apply}: {value: Templates; apply: (next:Templates) => void}) {
  const [draft, setDraft] = useState<Templates>();
  const [note, setNote] = useState("");
  function save() {
    if (!draft) return;
    try {
      localStorage.setItem(templateKey,JSON.stringify(draft));
      setNote("Saved for all projects in this browser.");
    } catch {
      setNote("Browser storage unavailable. Changes apply only to this release.");
    }
    apply(draft);
    setDraft(undefined);
  }
  return <section className="studio-panel p-4">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <div>
        <h3 className="font-semibold">Default templates</h3>
        <p className="mt-1 text-xs text-zinc-400" role="status">{note || "Customize titles, tags and captions across projects."}</p>
      </div>
      <button className="studio-button" type="button" aria-expanded={!!draft} onClick={() => {
        setDraft(draft ? undefined : {...value}); setNote("");
      }}><SlidersHorizontal size={14}/>{draft ? "Cancel" : "Edit templates"}</button>
    </div>
    {draft && <div className="mt-4 space-y-3">
      <div className="rounded-lg bg-surface p-3 text-xs leading-5 text-zinc-300">
        <p>Use <code>{"{title}"}</code> for the song name, <code>{"{artist}"}</code> for the artist and <code>{"{shortTitle}"}</code> for the Short title in captions.</p>
        <p>The hashtags under the video title apply to all posts. Use <code>{"{hashtags}"}</code> to place them elsewhere in a TikTok or Instagram caption.</p>
        <p><code>{"{lyrics}"}</code> inserts lyrics and <code>{"{tags}"}</code> inserts YouTube keywords.
          {" "}<code>{"{link}"}</code> adds “Full video” and the public YouTube URL when available.</p>
        <p>On TikTok and Instagram Shorts, <code>{"{profile}"}</code> adds “Full video on my profile” when the same account has the full video. Use <code>{"{original}"}</code> to also include the URL.</p>
      </div>
      <div className="grid gap-3 sm:grid-cols-2">
        {(Object.keys(labels) as (keyof Templates)[]).map(k=><label key={k} className="min-w-0">
          <span className="studio-label">{labels[k]}</span>
          <textarea className="studio-input !h-20 py-2" value={draft[k]} maxLength={k==="description"?5000:2200}
            onChange={e => setDraft({...draft,[k]:e.target.value})}/>
        </label>)}
      </div>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <button type="button" className="studio-button" onClick={()=>setDraft({...defaults})}>Restore defaults</button>
        <button type="button" className="studio-primary" onClick={save}><Check size={14}/>Save templates</button>
      </div>
      <p className="text-xs text-zinc-400">One-off edits take priority. Saving templates never publishes a video.</p>
    </div>}
  </section>;
}
