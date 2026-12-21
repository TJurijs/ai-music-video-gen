"use client";
import { useMemo, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { ArrowUpRight, ChevronDown, Loader2, Youtube } from "lucide-react";
import { useConfirm } from "@/components/ConfirmDialog";
import { api } from "@/lib/api";
import type { Project, Scene, Song } from "@/lib/types";
import { defaultPlaylist, initialAudience, initialVisibility, tagLength, testEligible, youtubeLyrics, youtubeTags } from "@/lib/youtubeDefaults";
import { useThumbnails, YouTubeThumbnails } from "./YouTubeThumbnails";

export default function YouTubePanel({ assembly, project, song, scenes, player }: {
  assembly: number; project: Project; song?: Song; scenes: Scene[]; player: React.RefObject<HTMLVideoElement | null>;
}) {
  const confirm = useConfirm();
  const [open, setOpen] = useState(false);
  const [title, setTitle] = useState(project.name.slice(0, 100));
  const lyrics = useMemo(() => youtubeLyrics(song, scenes), [song, scenes]);
  const suggestions = useMemo(() => youtubeTags(project, song, scenes, lyrics), [project, song, scenes, lyrics]);
  const [editedDescription, setDescription] = useState<string>();
  const [editedTags, setTags] = useState<string>();
  const description = editedDescription ?? lyrics;
  const tags = editedTags ?? suggestions;
  const [privacy, setPrivacy] = useState<string>(initialVisibility);
  const [audience, setAudience] = useState<string>(initialAudience);
  const [synthetic, setSynthetic] = useState(true);
  const thumbs = useThumbnails([project.id, project.created_at, assembly].join("/"));
  const thumbnail = thumbs.draft.files[0];
  const eligible = testEligible(privacy, audience);
  const preparing = eligible && thumbs.draft.test;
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
  const uploadedTest = thumbs.draft.test && (saved?.privacy === "public" || saved?.privacy === "unlisted");
  const yt = connection.data?.youtube;
  const channel = yt?.issue ? null : yt?.channel;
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
  const tagList = tags.split(",").map(t => t.trim()).filter(Boolean);
  const tagCount = tagLength(tagList);
  const bytes = new TextEncoder().encode(description).length;
  const invalid = !title.trim() ? "Add a video title."
    : yt?.playlist_access && lists.isPending ? "Loading playlists…"
    : picked && !playlist ? "Review the playlist selection before uploading."
    : /[<>]/.test(title + description) ? "Remove < and > from the title and description."
    : bytes > 5000 ? "Shorten the description to 5,000 bytes."
    : tagCount > 500 ? "Shorten your tags to 500 characters."
    : preparing && thumbs.draft.files.length < 2 ? "Choose at least two thumbnails or turn off A/B preparation." : "";
  const settings = <Link href="/connections#youtube" target="_blank" rel="noopener" className="inline-flex items-center gap-1 text-xs text-accent hover:underline">
    {channel ? "Manage connection" : "Connect to YouTube"}<ArrowUpRight size={13}/>
  </Link>;
  async function submit(event: React.FormEvent) {
    event.preventDefault();
    if (!channel || !audience || busy || thumbs.loading || invalid || status.isError || saved?.video_id) return;
    if (!await confirm({
      title: "Upload to " + channel.name + "?",
      message: "“" + title.trim() + "” will be sent to YouTube as " + privacy + ". " + ({
        private: "Only you and people you choose can watch.",
        unlisted: "Anyone with the link can watch and share it.",
        public: "Anyone can find and watch it immediately after processing.",
      }[privacy]) + "\n\nMade for kids? " + (audience === "kids" ? "Yes" : "No")
        + " · Synthetic content disclosure " + (synthetic ? "on" : "off")
        + (playlist ? `\nAdd to “${playlist.name}” (${playlist.privacy} playlist).` : "\nNo playlist selected.")
        + (preparing ? "\nOnly thumbnail A will upload. Start your test in YouTube Studio." : "")
        + (saved?.status === "failed" ? "\nCheck YouTube Studio for a previous copy before retrying." : ""),
      confirmLabel: "Upload " + privacy + " video",
    })) return;
    const form = new FormData();
    form.set("metadata", JSON.stringify({
      channel_id: channel.id, title: title.trim(), description, privacy, tags: tagList,
      playlist_id: playlist?.id,
      made_for_kids: audience === "kids", synthetic, confirmed: true,
    }));
    if (thumbnail) form.set("thumbnail", thumbnail);
    publish.mutate(form);
  }

  return <section className="border-b border-white/10 bg-surface-1 px-3 py-2 text-[13px]">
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
          {uploadedTest ? "Set up A/B test in Studio" : "Open in YouTube Studio"} <ArrowUpRight size={14}/></a>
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
    {!busy && saved?.video_id && <YouTubeThumbnails state={thumbs} scenes={scenes} player={player}
      eligible={uploadedTest} uploaded />}
    {saved?.message && <p role="status" className="mt-2 text-xs text-amber-300">{saved.message}</p>}
    {publish.error && !saved?.video_id && !busy && <p role="alert" className="mt-2 text-xs text-red-300">{publish.error.message}</p>}
    {open && channel && !busy && !saved?.video_id && !connection.isError && !status.isError &&
      <form className="mt-3 grid gap-5 border-t border-white/10 py-3 md:grid-cols-[1.4fr_1fr]" onSubmit={submit}>
        <div className="min-w-0 space-y-3">
          <label className="block"><span className="studio-label">Video title · {title.length}/100</span>
            <input className="studio-input" required maxLength={100} value={title} onChange={e => setTitle(e.target.value)} />
          </label>
          <div>
            <div className="studio-label flex items-center justify-between">
              <label htmlFor="yt-description">Description · {bytes}/5000 bytes</label>
              {lyrics && (lyrics === description ? <span>From lyrics</span> :
                <button type="button" className="text-accent" onClick={() => setDescription(undefined)}>Restore lyrics</button>)}
            </div>
            <textarea id="yt-description" className="studio-input !h-32 py-2" value={description} onChange={e => setDescription(e.target.value)} placeholder="Song credits, links or notes" />
          </div>
          <div>
            <div className="studio-label flex items-center justify-between">
              <label htmlFor="yt-tags">Tags · {tagCount}/500</label>
              {tags === suggestions ? <span>Suggested from song and story</span> :
                <button type="button" className="text-accent" onClick={() => setTags(undefined)}>Restore suggestions</button>}
            </div>
            <textarea id="yt-tags" className="studio-input !h-20 py-2" value={tags} onChange={e => setTags(e.target.value)} placeholder="Separate tags with commas" />
          </div>
        </div>
        <div className="min-w-0 space-y-4">
          <div className="grid gap-3 sm:grid-cols-2">
            <label><span className="studio-label">Visibility</span>
              <select className="studio-input" value={privacy} onChange={e => {
                setPrivacy(e.target.value);
                setPicked(undefined);
                if (thumbs.draft.test && !testEligible(e.target.value, audience)) thumbs.update({ ...thumbs.draft, test: false });
              }}>
                <option value="private">Private</option><option value="unlisted">Unlisted</option><option value="public">Public</option>
              </select>
            </label>
            <label><span className="studio-label">Made for kids?</span>
              <select required className="studio-input" value={audience} onChange={e => {
                setAudience(e.target.value);
                if (thumbs.draft.test && !testEligible(privacy, e.target.value)) thumbs.update({ ...thumbs.draft, test: false });
              }}>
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
            <YouTubeThumbnails state={thumbs} scenes={scenes} player={player} eligible={eligible} />
          </div>
          {invalid && <p role="alert" className="text-xs text-amber-300">{invalid}</p>}
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-xs text-zinc-400">Music · Subscriber notifications off</span>
            <button type="submit" className="studio-primary" disabled={!!invalid || thumbs.loading || !audience || busy}>
              {busy && <Loader2 className="animate-spin" size={14} />}Review upload
            </button>
          </div>
        </div>
      </form>}
  </section>;
}
