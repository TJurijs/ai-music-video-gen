"use client";
import { Image as ImageIcon, Video, Layers, FileText, Link2, Trash2, Download, Upload } from "lucide-react";
import { useState } from "react";
import type { Scene, SceneAsset } from "@/lib/types";
import { useConfirm } from "@/components/ConfirmDialog";
import VariantGallery from "./VariantGallery";
import PromptVersionGallery from "./PromptVersionGallery";

export default function FrameSlot({
  title, assetType, assets, activeUrl, renderedWithLabel, renderedProvider, renderedResolution, nextModelLabel, nextProvider, nextResolution, onOpenLightbox, onActivate, onDelete, onDownloadUrl, onDownloadLabel, onUpload, uploadLabel, uploading, disabled = false, modelLookup, actionButton,
  scene, onPromptActivate, onPromptDelete,
  chainedFromUrl, chainedFromOrder, inputSummary,
}: {
  title: string;
  assetType: "image" | "video";
  assets: SceneAsset[];
  activeUrl?: string | null;
  // Model that produced the asset currently on display. null when nothing is
  // rendered yet — shown as "not generated yet".
  renderedWithLabel: string | null;
  // Provider that produced the displayed asset (always "openrouter" for
  // current renders). Pulled from the asset's metadata_json. null when
  // missing on older entries.
  renderedProvider?: string | null;
  // Resolution recorded on the displayed asset (e.g. "720p", "1080p").
  // Pulled from the asset's metadata_json. null when missing.
  renderedResolution?: string | null;
  // Absent if the saved model is no longer offered for new renders.
  nextModelLabel?: string;
  // Provider the NEXT generation will route through. Always "openrouter"
  // in v1 — kept on the prop for forward compatibility.
  nextProvider?: string | null;
  // Resolution the NEXT generation will use (scene.resolution).
  nextResolution?: string | null;
  onOpenLightbox: () => void;
  onActivate: (id: number) => Promise<void>;
  onDelete: (id: number) => void;
  // Optional download / upload hooks. When set, a small icon button appears
  // on the slot title row. Used for: first-frame download (image slot),
  // video upload to skip generation (video slot).
  onDownloadUrl?: string | null;
  onDownloadLabel?: string;
  onUpload?: (file: File) => void;
  uploadLabel?: string;
  uploading?: boolean;
  disabled?: boolean;
  modelLookup?: Record<string, any>;
  actionButton: React.ReactNode;
  inputSummary?: React.ReactNode;
  scene: Scene;
  onPromptActivate: (id: number) => void;
  onPromptDelete: (id: number) => void;
  // When the scene is chained from the previous one, this is the prev
  // scene's actual last rendered frame — what the video model will see as
  // its first_frame. Replaces the displayed thumbnail in the image slot
  // so users can preview the real handoff. Null when not chained.
  chainedFromUrl?: string | null;
  chainedFromOrder?: number | null;
}) {
  const [showGallery, setShowGallery] = useState(false);
  const [showPrompts, setShowPrompts] = useState(false);
  const confirm = useConfirm();
  const variantCount = assets.length;
  const activeAsset = assets.find((a) => a.is_active) ?? null;

  // Small resolution chip — sits next to provider so render quality is
  // visible at a glance. Highlighted accent when set, dimmed when unknown.
  const renderResolutionChip = (res: string | null | undefined) => {
    if (!res) return null;
    return (
      <span
        className="ml-1 align-baseline text-[8px] uppercase tracking-wide px-1 py-[1px] rounded border bg-accent/15 text-accent border-accent/30"
        title={`Resolution: ${res}`}
      >
        {res}
      </span>
    );
  };

  // Small provider chip. v1 always routes through OpenRouter; the chip
  // is kept so historical assets (with provider in their metadata) still
  // render a label, but visually distinct providers don't exist any more.
  const renderProviderChip = (provider: string | null | undefined) => {
    if (!provider) return null;
    return (
      <span
        className="ml-1 align-baseline text-[8px] uppercase tracking-wide px-1 py-[1px] rounded border bg-zinc-500/15 text-zinc-400 border-zinc-500/30"
        title={`Provider: ${provider}`}
      >
        {provider}
      </span>
    );
  };
  // Filter prompt versions for this slot's type ("image" or "video")
  const promptVersions = (scene.prompt_versions || []).filter((p) => p.prompt_type === assetType);
  const activePrompt = promptVersions.find((p) => p.is_active);
  // When chaining is on, the IMAGE slot's planned still is overridden at
  // video-gen time by the previous scene's extracted last frame. We badge
  // both the image (info — your still is bypassed) and the video slot
  // (info — this clip will start on a different frame than the still
  // suggests).
  const isChained = !!scene.chain_from_prev && scene.order >= 1;
  // For the IMAGE slot under chain: replace what we display with the
  // previous scene's actual last rendered frame (or a placeholder if
  // that scene hasn't been generated yet). The planned still still
  // lives in `assets` and can be reached via the "variants" button.
  const isImageSlotChainOverride = isChained && assetType === "image";
  const displayUrl = isImageSlotChainOverride
    ? (chainedFromUrl ?? null)  // null → render the "generate prev first" placeholder
    : activeUrl;
  const chainPlaceholder = isImageSlotChainOverride && !chainedFromUrl;
  return (
    <div className="min-w-0 bg-surface-2 rounded-lg border border-white/10 p-3 flex flex-col gap-2.5">
      <div className="text-xs text-zinc-300 flex flex-wrap items-center justify-between gap-2">
        <span className="text-sm font-semibold text-white">{title}</span>
        <div className="flex flex-wrap items-center gap-2">
          {promptVersions.length > 0 && (
            <button
              onClick={() => setShowPrompts(true)}
              disabled={disabled}
              className="flex items-center gap-1 text-[11px] text-zinc-400 hover:text-zinc-200"
              title={
                promptVersions.length === 1
                  ? `Active prompt (${activePrompt?.source ?? "?"}) — click to view`
                  : `${promptVersions.length} prompt versions — click to view history & pick active`
              }
            >
              <FileText className="w-3.5 h-3.5" />
              Prompt{promptVersions.length > 1 && <span>({promptVersions.length})</span>}
            </button>
          )}
          {variantCount > 0 && (
            <button
              onClick={() => setShowGallery(true)}
              disabled={disabled}
              className="flex items-center gap-1 text-[11px] text-accent hover:text-accent-hover"
              title={`${variantCount} ${assetType} variants — click to pick which is active`}
            >
              <Layers className="w-3.5 h-3.5" />
              Versions ({variantCount})
            </button>
          )}
          {onDownloadUrl && (
            <a
              href={onDownloadUrl}
              download
              className="text-zinc-400 hover:text-zinc-200 transition-colors"
              title={onDownloadLabel || "Download"}
              aria-label={onDownloadLabel || `Download ${assetType}`}
            >
              <Download className="w-3.5 h-3.5" />
            </a>
          )}
          {onUpload && (
            <label
              className={`inline-flex items-center gap-1 text-[11px] text-zinc-400 hover:text-zinc-200 transition-colors cursor-pointer ${uploading || disabled ? "opacity-50 pointer-events-none" : ""}`}
              title={uploadLabel || "Upload a file as this variant"}
            >
              <input
                type="file"
                accept={assetType === "image" ? "image/png,image/jpeg,image/webp" : "video/mp4,video/quicktime,video/webm"}
                className="sr-only"
                disabled={uploading || disabled}
                aria-label={uploadLabel || `Upload ${assetType}`}
                onChange={(e) => {
                  const f = e.target.files?.[0];
                  if (f) onUpload(f);
                  e.target.value = "";  // reset so re-selecting the same file fires onChange again
                }}
              />
              <Upload className="w-3.5 h-3.5" />
              {uploading ? "Uploading…" : "Upload"}
            </label>
          )}
          {activeAsset && !isImageSlotChainOverride && (
            <button
              onClick={async () => {
                if (await confirm({
                  title: `Delete this ${assetType}?`,
                  message: variantCount > 1
                    ? `Delete the active ${assetType}. The most recent remaining variant will become active.`
                    : `Delete this ${assetType} — there are no other variants, so the slot will go back to "not generated".`,
                  confirmLabel: "Delete",
                  destructive: true,
                })) {
                  onDelete(activeAsset.id);
                }
              }}
              className="text-zinc-500 hover:text-red-400 transition-colors"
              title={`Delete the current ${assetType}`}
              aria-label={`Delete the current ${assetType}`}
              disabled={disabled}
            >
              <Trash2 className="w-3.5 h-3.5" />
            </button>
          )}
        </div>
      </div>
      <button type="button"
        className={`relative aspect-video bg-black/50 rounded-md overflow-hidden focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent ${
          displayUrl ? "cursor-zoom-in" : ""
        }`}
        onClick={displayUrl ? onOpenLightbox : undefined}
        title={displayUrl ? (assetType === "video" ? "Open video preview" : "View full image") : ""}
        aria-label={assetType === "video" ? `Preview scene ${scene.order} video` : `View scene ${scene.order} image`}
        disabled={!displayUrl}
      >
        {displayUrl && assetType === "video" && <span className="pointer-events-none absolute bottom-3 left-3 z-10 rounded-md bg-black/70 px-2.5 py-1.5 text-xs font-medium text-white">▶ Preview with song</span>}
        {displayUrl ? (
          assetType === "image" ? (
            <img src={displayUrl} className="w-full h-full object-contain" alt="" />
          ) : (
            <video src={displayUrl} className="w-full h-full object-contain" muted loop playsInline preload="metadata"
              onMouseEnter={(e) => { e.currentTarget.play().catch(() => undefined); }}
              onMouseLeave={(e) => e.currentTarget.pause()} />
          )
        ) : chainPlaceholder ? (
          // Chained from prev but prev has no rendered video yet — show
          // an actionable placeholder instead of the empty image icon.
          <div className="w-full h-full flex flex-col items-center justify-center gap-1 text-emerald-300/80 px-2 text-center">
            <Link2 className="w-4 h-4" />
              <span className="text-xs leading-relaxed">
              Waiting for scene #{chainedFromOrder ?? scene.order}'s video.
              Generate it first.
            </span>
          </div>
        ) : (
          <div className="w-full h-full flex flex-col gap-2 items-center justify-center text-zinc-500">
            {assetType === "image" ? <ImageIcon className="w-5 h-5" /> : <Video className="w-5 h-5" />}<span className="text-xs">{assetType==="image" ? "Choose or generate a still" : "Video preview"}</span>
          </div>
        )}
        {isImageSlotChainOverride && (
          <span
            className="absolute top-1 right-1 text-[8px] bg-emerald-500/80 text-white px-1 py-0.5 rounded font-medium flex items-center gap-0.5"
            title={`The next generation uses scene ${chainedFromOrder ?? scene.order - 1}’s final image. Its role is shown in Settings & inputs.`}
          >
            <Link2 className="w-2 h-2" /> Previous scene input
          </span>
        )}
      </button>
      {/* Line 1: what generated the asset currently on screen (or chain note,
          or empty-slot fallback). Reads as the PAST: "this is what you see". */}
      <div
        className="text-[11px] truncate"
        title={renderedWithLabel ? `Rendered with ${renderedWithLabel}` : "No asset rendered yet"}
      >
        {isImageSlotChainOverride ? (
          <span className="text-emerald-400/80 italic">
            last frame of scene #{chainedFromOrder ?? scene.order}
          </span>
        ) : renderedWithLabel ? (
          <>
            <span className="text-zinc-400">Current · </span>
            <span className="text-zinc-300">{renderedWithLabel}</span>
            {renderProviderChip(renderedProvider)}
            {renderResolutionChip(renderedResolution)}
          </>
        ) : (
          <span className="italic text-zinc-400">No version selected</span>
        )}
      </div>
      {/* Line 2: model staged for the NEXT generation. Reads as the FUTURE:
          "this is what will run if you press the button". Highlighted when it
          differs from what produced the on-screen asset so a staged switch
          is visually obvious. */}
      {!isImageSlotChainOverride && nextModelLabel && (() => {
        const isChange =
          !!renderedWithLabel && (renderedWithLabel !== nextModelLabel || (renderedProvider && renderedProvider !== nextProvider) || (renderedResolution && renderedResolution !== nextResolution));
        if (renderedWithLabel && !isChange) return null;
        return (
          <div
            className="text-[11px] truncate"
            title={`The next generation uses ${nextModelLabel}. Change model, length and quality in Settings & inputs.`}
          >
            <span className="text-zinc-400">{renderedWithLabel ? "Next · " : "Selected · "}</span>
            <span
              className={
                isChange
                  ? "text-zinc-200 font-medium"
                  : "text-zinc-300"
              }
            >
              {nextModelLabel}
            </span>
            {renderProviderChip(nextProvider)}
            {renderResolutionChip(nextResolution)}
          </div>
        );
      })()}
      {inputSummary}
      <div className="mt-auto pt-1">
        {actionButton}
      </div>
      {showGallery && (
        <VariantGallery
          assetType={assetType}
          assets={assets}
          modelLookup={modelLookup}
          onActivate={onActivate}
          onDelete={onDelete}
          onClose={() => setShowGallery(false)}
        />
      )}
      {showPrompts && (
        <PromptVersionGallery
          sceneId={scene.id}
          promptType={assetType}
          versions={promptVersions}
          onActivate={(id) => { onPromptActivate(id); setShowPrompts(false); }}
          onDelete={onPromptDelete}
          onClose={() => setShowPrompts(false)}
        />
      )}
    </div>
  );
}
