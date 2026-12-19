"use client";
import { useState } from "react";
import { ChevronDown, FileText, Music2 } from "lucide-react";
import type { Scene, Song } from "@/lib/types";
import SceneMusicPlayer from "./SceneMusicPlayer";

/** The same disclosure works with a mouse, touch and keyboard. Input details live
 * with the actual settings, so a second summary cannot disagree with them. */
export default function SceneBrief({ scene, song }: { scene: Scene; song?: Song }) {
  const [expanded, setExpanded] = useState(false);
  const promptsId = `scene-prompts-${scene.id}`;
  const lyrics = scene.lyrics_segment?.trim();
  return <div className="min-w-0 space-y-3 border-b border-white/10 bg-surface-1 px-4 py-3">
    <button type="button" className="group flex w-full items-start gap-3 text-left" aria-expanded={expanded}
      aria-controls={promptsId} onClick={() => setExpanded(open => !open)}>
      <span className={`min-w-0 flex-1 break-words text-[15px] leading-[1.45] text-zinc-100 ${expanded ? "whitespace-pre-line" : "line-clamp-2"}`}>
        {scene.description || "No scene description"}
      </span>
      <span className="flex shrink-0 items-center gap-1.5 text-xs leading-6 text-zinc-300 group-hover:text-accent"><FileText className="h-3.5 w-3.5"/>Prompts<ChevronDown className={`h-3.5 w-3.5 ${expanded ? "rotate-180" : ""}`}/></span>
    </button>
    {(lyrics || song?.file_url) && <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
      {lyrics && <div className="flex min-w-0 flex-[1_1_17rem] items-start gap-2 text-[15px] leading-6 text-zinc-200">
        <Music2 aria-hidden className="mt-1 h-4 w-4 shrink-0 text-accent"/>
        <span className={`min-w-0 whitespace-pre-line break-words ${expanded ? "" : "line-clamp-3"}`}>{lyrics}</span>
      </div>}
      {song?.file_url && scene.audio_end > scene.audio_start &&
        <SceneMusicPlayer key={`${song.file_url}:${scene.audio_start}:${scene.audio_end}`} scene={scene} songId={song.id}/>}
    </div>}
    <div id={promptsId} className={expanded ? "grid gap-3 md:grid-cols-2" : "hidden"}>
      {([["Still prompt",scene.image_prompt],["Video prompt",scene.video_prompt]] as const).map(([label,prompt])=><div key={label} className="min-w-0 rounded-lg bg-surface p-3">
        <p className="studio-kicker">{label}</p>
        <p className="mt-2 max-h-60 overflow-y-auto whitespace-pre-wrap break-words text-[13px] leading-relaxed text-zinc-300">{prompt || "No prompt yet. Edit this scene in Scene plan."}</p>
      </div>)}
    </div>
  </div>;
}
