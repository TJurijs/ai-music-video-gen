"use client";

import { useState } from "react";
import { AlertCircle, Images } from "lucide-react";
import type { Character } from "@/lib/types";
import Lightbox from "../../Lightbox";

export default function StillReferenceInputs({ references, sceneOrder, addedReferenceCount = 0, limit }: {
  references: Character[];
  sceneOrder: number;
  addedReferenceCount?: number;
  limit?: number;
}) {
  const [preview, setPreview] = useState<Character | null>(null);
  const attachedCount = references.filter(reference => !!reference.reference_image_url).length;
  const missingCount = references.length - attachedCount;

  return (
    <div role="group" aria-label={`Reference images for scene ${sceneOrder}'s next still`} className="rounded-lg border border-blue-400/15 bg-blue-500/5 p-2.5">
      <div className="flex items-center justify-between gap-2 text-[11px]">
        <span className="flex items-center gap-1.5 font-medium text-blue-200"><Images className="h-3.5 w-3.5" />Next still</span>
        <span className="text-zinc-400">{attachedCount + addedReferenceCount}{limit != null ? " / "+limit : ""} attached{missingCount > 0 && <span className="text-amber-300"> · {missingCount} missing</span>}</span>
      </div>
      {references.length > 0 ? (
        <div className="mt-2 flex flex-wrap gap-1.5">
          {references.map(reference => (
            <button
              key={reference.id}
              type="button"
              disabled={!reference.reference_image_url}
              onClick={() => setPreview(reference)}
              aria-label={`Preview ${reference.name} reference for scene ${sceneOrder}`}
              title={reference.reference_image_url ? `${reference.name}: attached to the next still generation. Click to inspect.` : `${reference.name} is named in this scene but has no reference image. Upload or generate one in Characters.`}
              className={`inline-flex items-center gap-1.5 rounded-full border py-0.5 pl-0.5 pr-2 text-[11px] ${reference.reference_image_url ? "border-blue-400/25 bg-surface-2 text-blue-100 hover:border-blue-300/60" : "border-amber-400/25 text-amber-300"}`}
            >
              {reference.reference_image_url ? <img src={reference.reference_image_url} alt="" className="h-6 w-6 rounded-full object-cover" /> : <AlertCircle className="m-1 h-4 w-4" />}
              {reference.name}
            </button>
          ))}
        </div>
      ) : !addedReferenceCount && <p className="mt-1.5 text-[11px] text-zinc-400">Text only. Add a reference or name a cast member.</p>}
      {addedReferenceCount > 0 && <p className="mt-1.5 text-[11px] text-blue-200">{addedReferenceCount} added image{addedReferenceCount === 1 ? "" : "s"} from the inputs row above will guide this still.</p>}
      {references.length > 0 && <p className="mt-2 text-[10px] leading-relaxed text-zinc-500">Active portraits matched by name in the scene or prompts.</p>}
      {preview?.reference_image_url && <Lightbox src={preview.reference_image_url} alt={preview.name} caption={`${preview.name} · reference for scene ${sceneOrder}'s next still`} onClose={() => setPreview(null)} />}
    </div>
  );
}
