"use client";

import {useId, useState} from "react";
import {parseHashtags} from "@/lib/hashtags";

// Publishing remounts for each export. Only save manual choices, so untouched
// suggestions can follow changes to the title and any newly available metadata.
export function useVideoHashtags(project:number, assembly:number, suggested:string[]) {
  const key = "studio.hashtags.v1."+project+"."+assembly;
  const [custom, setCustom] = useState<string|undefined>(()=>{
    try { return localStorage.getItem(key) ?? undefined; }
    catch { return undefined; }
  });
  function edit(value?:string) {
    setCustom(value);
    try {
      if (value===undefined) localStorage.removeItem(key);
      else localStorage.setItem(key,value);
    } catch { /* The edit still works for the open video. */ }
  }
  const value = custom ?? suggested.join(" ");
  const {tags,issue} = parseHashtags(value);
  return {value, edit, manual:custom!==undefined, tags, issue, keywords:tags.map(t=>t.slice(1))};
}

export type VideoHashtags = ReturnType<typeof useVideoHashtags>;

export default function HashtagField({draft}:{draft:VideoHashtags}) {
  const id = useId();
  return <div className="min-w-0">
    <div className="studio-label flex flex-wrap items-center justify-between gap-1">
      <label htmlFor={id}>Hashtags · All platforms</label>
      {draft.manual && <button type="button" className="text-accent" onClick={()=>draft.edit()}>Use suggestions</button>}
    </div>
    <textarea id={id} className="studio-input block !h-auto resize-y py-2 leading-5" rows={2}
      spellCheck={false} aria-invalid={!!draft.issue} aria-describedby={draft.issue?id+"-error":undefined}
      value={draft.value} onChange={event=>draft.edit(event.target.value)}/>
    {draft.issue && <p id={id+"-error"} role="alert" className="mt-1 text-xs text-amber-300">{draft.issue}</p>}
  </div>;
}
