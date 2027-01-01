"use client";
import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { ArrowUpRight, ChevronDown, Loader2, Youtube } from "lucide-react";
import { useConfirm } from "@/components/ConfirmDialog";
import { api } from "@/lib/api";
import type { Scene } from "@/lib/types";
import { defaultPlaylist, initialAudience, initialVisibility } from "@/lib/youtubeDefaults";
import {withHashtags} from "@/lib/hashtags";
import HashtagField, {type VideoHashtags} from "./VideoHashtags";
import { useThumbnail, YouTubeThumbnail } from "./YouTubeThumbnails";
import { retryHint, useThumbnailLimit } from "../PublishingLimits";

export default function YouTubePanel({ assembly, hashtags, title, setTitle, lyrics, scenes, player, thumbnail }: {
  title: string; setTitle: (value: string) => void;
  assembly: number; hashtags: VideoHashtags; lyrics: string; scenes: Scene[]; player: React.RefObject<HTMLVideoElement | null>;
  thumbnail: ReturnType<typeof useThumbnail>;
}) {
  const confirm = useConfirm();
  const [open, setOpen] = useState(true);
  const [editedDescription, setDescription] = useState<string>();
  const body = editedDescription ?? lyrics;
  const description = withHashtags(body, hashtags.tags, title);
  const [privacy, setPrivacy] = useState<string>(initialVisibility);
  const [audience, setAudience] = useState<string>(initialAudience);
  const [synthetic, setSynthetic] = useState(true);
  const connection = useQuery({ queryKey: ["connections"], queryFn: api.connections.status, refetchOnWindowFocus: "always" });
  const status = useQuery({
    queryKey: ["youtube-upload", assembly], queryFn: () => api.connections.uploadStatus(assembly),
    refetchInterval: q => q.state.data?.status === "running" ? 1500 : false,
    refetchOnWindowFocus: "always",
  });
  const publish = useMutation({
    mutationFn: (form: FormData) => api.connections.publish(assembly, form),
    onSettled: async () => { await status.refetch(); },
  });
  const saved = status.data;
  const yt = connection.data?.youtube;
  const channel = yt?.issue ? null : yt?.channel;
  const thumbnailLimit = useThumbnailLimit(channel?.id);
  const lists = useQuery({
    queryKey: ["youtube-playlists", channel?.id],
    queryFn: () => api.connections.playlists(channel!.id),
    enabled: open && !!channel && !!yt?.playlist_access && !saved?.video_id,
    staleTime: 60_000,
  });
  const [picked, setPicked] = useState<string>();
  const options = yt?.playlist_access ? lists.data ?? [] : [];
  const playlist = options.find(p => p.id === (picked ?? defaultPlaylist(options, privacy)));
  const busy = publish.isPending || saved?.status === "running";
  const bytes = new TextEncoder().encode(description).length;
  const invalid = !title.trim() ? "Add a video title."
    : title.trim().length > 100 ? "Shorten the YouTube title to 100 characters or fewer."
    : yt?.playlist_access && lists.isPending ? "Loading playlists…"
    : picked && !playlist ? "Review the playlist selection before uploading."
    : /[<>]/.test(title + description) ? "Remove < and > from the title and description."
    : bytes > 5000 ? "Shorten the description to 5,000 bytes."
    : hashtags.issue;
  const settings = <Link href="/connections#youtube" target="_blank" rel="noopener" className="inline-flex items-center gap-1 text-xs text-accent hover:underline">
    {channel ? "Manage connection" : "Connect to YouTube"}<ArrowUpRight size={13}/>
  </Link>;
  async function submit(event: React.FormEvent) {
    event.preventDefault();
    if (!channel || !audience || busy || thumbnail.loading || invalid || status.isError || saved?.video_id) return;
    if (!await confirm({
      title: "Upload to " + channel.name + "?",
      message: "“" + title.trim() + "” will be sent to YouTube as " + privacy + ". " + ({
        private: "Only you and people you choose can watch.",
        unlisted: "Anyone with the link can watch and share it.",
        public: "Anyone can find and watch it immediately after processing.",
      }[privacy]) + "\n\nMade for kids? " + (audience === "kids" ? "Yes" : "No")
        + " · Synthetic content disclosure " + (synthetic ? "on" : "off")
        + (playlist ? `\nAdd to “${playlist.name}” (${playlist.privacy} playlist).` : "\nNo playlist selected.")
        + (saved?.status === "failed" ? "\nCheck YouTube Studio for a previous copy before retrying." : ""),
      confirmLabel: "Upload " + privacy + " video",
    })) return;
    const form = new FormData();
    form.set("metadata", JSON.stringify({
      channel_id: channel.id, title: title.trim(), description, privacy, tags: hashtags.keywords,
      playlist_id: playlist?.id,
      made_for_kids: audience === "kids", synthetic, confirmed: true,
    }));
    if (thumbnail.file) form.set("thumbnail", thumbnail.file);
    publish.mutate(form);
  }

  return <section className="studio-panel p-4 text-[13px]">
    <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
      <Youtube className="text-red-400" size={18} />
      {busy ? <>
        <span role="status">{saved?.progress === 100 ? "Finishing upload…" : "Uploading to YouTube…"}</span>
        <progress className="h-1.5 min-w-16 flex-1" max={100} value={saved?.progress ?? 0} />
        <span className="font-mono">{saved?.progress ?? 0}%</span>
      </> : saved?.video_id ? <>
        <span className="text-emerald-300">Uploaded to YouTube · {saved.privacy}</span>
        <a target="_blank" rel="noreferrer" className="ml-auto inline-flex items-center gap-1 text-accent"
          href={"https://studio.youtube.com/video/" + encodeURIComponent(saved.video_id) + "/edit"}>
          Open in YouTube Studio <ArrowUpRight size={14}/></a>
        <a target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 text-accent"
          href={"https://www.youtube.com/watch?v=" + encodeURIComponent(saved.video_id)}>View video <ArrowUpRight size={14}/></a>
      </> : connection.isError || status.isError ? <>
        <span className="text-amber-300">Could not check YouTube status.</span>
        <button className="text-xs text-accent" onClick={() => { connection.refetch(); status.refetch(); }}>Refresh</button>
      </> : connection.isPending || status.isPending ? <span className="text-zinc-400">Checking YouTube…</span>
        : !channel ? <><span className="text-zinc-400">{yt?.issue || "Upload this export to your channel"}</span><span className="ml-auto">{settings}</span></>
        : <>
          <button type="button" className="flex items-center gap-1 font-medium hover:text-accent" aria-expanded={open} onClick={() => setOpen(!open)}>
            Upload to YouTube <ChevronDown size={14} className={open ? "rotate-180" : ""} />
          </button>
          <span className="truncate text-xs text-zinc-400">{channel.name} · {privacy}</span>
          <span className="ml-auto">{settings}</span>
        </>}
    </div>
    {!busy && saved?.video_id && <YouTubeThumbnail state={thumbnail} scenes={scenes} player={player} uploaded />}
    {saved?.message && <p role="status" className="mt-2 text-xs text-amber-300">{saved.message}</p>}
    {thumbnailLimit.data && <p role="status" className="mt-2 text-xs text-amber-300">YouTube thumbnails limited · {retryHint(thumbnailLimit.data)}</p>}
    {publish.error && !saved?.video_id && !busy && <p role="alert" className="mt-2 text-xs text-red-300">{publish.error.message}</p>}
    {open && channel && !busy && !saved?.video_id && !connection.isError && !status.isError &&
      <form className="mt-3 grid gap-4 border-t border-white/10 pt-4" onSubmit={submit}>
        <div className="min-w-0 space-y-3">
          <label className="block"><span className="studio-label">Video title · {title.length}/100</span>
            <input className="studio-input" required maxLength={100} value={title} onChange={e => setTitle(e.target.value)} />
          </label>
          <HashtagField draft={hashtags}/>
          <div>
            <div className="studio-label flex items-center justify-between">
              <label htmlFor="yt-description">Description · {bytes}/5000 bytes</label>
              {lyrics && (lyrics === body ? <span>From lyrics</span> :
                <button type="button" className="text-accent" onClick={() => setDescription(undefined)}>Restore lyrics</button>)}
            </div>
            <textarea id="yt-description" className="studio-input !h-32 py-2" value={body} onChange={e => setDescription(e.target.value)} placeholder="Song credits, links or notes" />
          </div>
        </div>
        <div className="min-w-0 space-y-4">
          <div className="grid gap-3 sm:grid-cols-2">
            <label><span className="studio-label">Visibility</span>
              <select className="studio-input" value={privacy} onChange={e => {
                setPrivacy(e.target.value);
                setPicked(undefined);
              }}>
                <option value="private">Private</option><option value="unlisted">Unlisted</option><option value="public">Public</option>
              </select>
            </label>
            <label><span className="studio-label">Made for kids?</span>
              <select required className="studio-input" value={audience} onChange={e => setAudience(e.target.value)}>
                <option value="general">No</option><option value="kids">Yes</option>
              </select>
            </label>
          </div>
          {yt?.playlist_access ? <div>
            <label><span className="studio-label">Playlist</span>
              <select className="studio-input" value={playlist?.id ?? ""} onChange={e => setPicked(e.target.value)}>
                <option value="">No playlist</option>
                {options.map(p => <option key={p.id} value={p.id}>{p.name} · {p.privacy}</option>)}
              </select>
            </label>
            {lists.isError && <p className="mt-1 text-xs text-amber-300">Could not load playlists. <button type="button" className="underline" onClick={() => lists.refetch()}>Retry</button></p>}
            {privacy === "unlisted" && playlist?.privacy === "public" &&
              <p className="mt-1 text-xs text-amber-300">People can discover this unlisted video through the public playlist.</p>}
          </div> : <Link className="block text-xs text-accent" target="_blank" rel="noopener" href="/connections#youtube">Enable playlists in Connections ↗</Link>}
          <label className="flex items-start gap-2 text-xs text-zinc-300">
            <input type="checkbox" checked={synthetic} onChange={e => setSynthetic(e.target.checked)} />
            Disclose altered or synthetic content to YouTube
          </label>
          <div className="border-t border-white/10 pt-3">
            <h4 className="mb-2 font-medium">Thumbnail</h4>
            <YouTubeThumbnail state={thumbnail} scenes={scenes} player={player} />
          </div>
          {invalid && <p role="alert" className="text-xs text-amber-300">{invalid}</p>}
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-xs text-zinc-400">Music · Subscriber notifications off</span>
            <button type="submit" className="studio-primary" disabled={!!invalid || thumbnail.loading || !audience || busy}>
              {busy && <Loader2 className="animate-spin" size={14} />}Review upload
            </button>
          </div>
        </div>
      </form>}
  </section>;
}
