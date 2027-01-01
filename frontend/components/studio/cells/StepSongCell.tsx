"use client";
import AssistantPicker, { useAssistant } from "@/components/studio/AssistantPicker";
import { useEffect, useState, useRef } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Upload, Loader2, Music, Trash2, Activity, BookOpen, RotateCcw, AlertCircle } from "lucide-react";
import { api, type TimingMode } from "@/lib/api";
import { useConfirm } from "@/components/ConfirmDialog";
import type { Project, Song, TranscriptionWord, ThemeAnalysis } from "@/lib/types";
import ModelTag from "../ModelTag";
import SunoEditor from "../SunoEditor";

const timingOptions = {
  scribe: { name: "Scribe v2", rate: 0.008, hint: "Detect words and voices in the original mix." },
  vocals: { name: "Isolate vocals + Scribe v2", rate: 0.05, hint: "Use Demucs first if instruments mask the vocals. Export keeps the full mix." },
  whisper: { name: "Whisper", rate: 0.006, hint: "Detect words without voice labels." },
};

export default function StepSongCell({ project, song, onDirtyChange }: { project: Project; song?: Song; onDirtyChange: (dirty: boolean) => void }) {
  const qc = useQueryClient();
  const confirm = useConfirm();
  const { modelId } = useAssistant(project.id);
  const fileRef = useRef<HTMLInputElement>(null);
  const playerRef = useRef<HTMLAudioElement>(null);
  const [meta, setMeta] = useState({ title: "", artist: "" });
  const [draft, setDraft] = useState<{ original: string | null; text: string } | null>(null);
  const [showTiming, setShowTiming] = useState(false);
  const [timing, setTiming] = useState<TimingMode>("scribe");
  const [keepLyrics, setKeepLyrics] = useState(false);
  const mode = timingOptions[timing];
  const timingPicker = <div className="space-y-1">
    <label className="flex flex-wrap items-center gap-2 text-xs text-zinc-300">
      Vocal detection
      <select value={timing} onChange={e => setTiming(e.target.value as TimingMode)} className="studio-input !h-8 !w-auto text-xs">
        {Object.entries(timingOptions).map(([id, option]) =>
          <option value={id} key={id}>{option.name} · ${option.rate}/min</option>)}
      </select>
    </label>
    <p className="text-xs text-zinc-400">{mode.hint}</p>
  </div>;

  const refresh = () => qc.invalidateQueries({ queryKey: ["project", project.id] });

  const upload = useMutation({
    mutationFn: (file: File) => api.songs.upload(project.id, meta.title || file.name.replace(/\.[^.]+$/, ""), meta.artist, file, modelId, timing),
    onSuccess: async () => {
      await refresh();
      setMeta({ title: "", artist: "" });
    },
  });

  const saveLyrics = useMutation({
    mutationFn: () => api.songs.updateLyrics(song!.id, draft!.text, draft!.original),
    onSuccess: async () => {
      await refresh();
      setDraft(null);
      setShowTiming(false);
    },
  });

  const remove = useMutation({
    mutationFn: api.songs.delete,
    onSuccess: refresh,
  });

  const retryAnalysis = useMutation({
    mutationFn: () => api.songs.analyze(song!.id, modelId, timing),
    onSuccess: refresh,
  });
  const refreshTiming = useMutation({
    mutationFn: () => api.songs.analyze(song!.id, undefined, timing, { keepLyrics }),
    onSuccess: refresh,
  });

  const dirty = !song ? !!(meta.title || meta.artist) : !!draft && draft.text !== (draft.original ?? "");
  useEffect(() => { onDirtyChange(dirty); }, [dirty, onDirtyChange]);
  useEffect(() => () => onDirtyChange(false), [onDirtyChange]);

  if (!song) {
    return (
      <div className="space-y-4 pt-4">
        <div className="flex flex-wrap items-center gap-3">
          <SunoEditor disabled={upload.isPending}/>
          <span className="text-xs text-zinc-400">Write a new song with Suno or upload a recording below.</span>
        </div>
        <div className="grid gap-2 sm:grid-cols-2">
          <input
            aria-label="Song title"
            placeholder="Song title (optional)"
            value={meta.title}
            onChange={(e) => setMeta({ ...meta, title: e.target.value })}
            className={inputCls}
          />
          <input
            aria-label="Artist"
            placeholder="Artist (optional)"
            value={meta.artist}
            onChange={(e) => setMeta({ ...meta, artist: e.target.value })}
            className={inputCls}
          />
        </div>
        <AssistantPicker projectId={project.id} label="Theme analysis" disabled={upload.isPending} />
        {timingPicker}
        <input
          ref={fileRef}
          type="file"
          accept=".mp3,.wav,.ogg,.m4a,.flac,.aac"
          className="hidden"
          onChange={(e) => {
            const file = e.target.files?.[0];
            e.target.value = "";
            if (file && modelId) upload.mutate(file);
          }}
        />
        <button
          type="button"
          onClick={() => fileRef.current?.click()}
          disabled={upload.isPending || !modelId}
          className="flex w-full flex-col items-center gap-1 rounded-xl border-2 border-dashed border-white/10 py-8 text-sm text-zinc-200 transition-colors hover:border-accent/50 hover:text-white disabled:opacity-50"
        >
          <span className="flex items-center gap-2">
            {upload.isPending ? (
              <><Loader2 className="h-4 w-4 animate-spin" /> Uploading…</>
            ) : (
              <><Upload className="h-4 w-4" /> Upload audio</>
            )}
          </span>
          <span className="text-xs text-zinc-400">MP3, WAV, M4A, AAC, OGG or FLAC</span>
        </button>
        <p className="text-xs text-zinc-400">
          Beats are detected locally. Word timing uses fal. Without fal, Studio uses OpenRouter for lyrics only.
        </p>
        {upload.error && <ErrorMessage error={upload.error} />}
      </div>
    );
  }

  // Song exists — show analysis
  const isWorking = song.status === "analyzing" || song.status === "pending";
  const isError = song.status === "error";
  const isReady = song.status === "ready";
  const canRetry = Boolean(song.file_url);
  const words = parseJsonArray<TranscriptionWord>(song.transcription_json);
  const manualTiming = words.some(word => word.timing_source === "manual mix estimate");
  const timingLabel = manualTiming ? "Timed by ear"
    : words.some(w => w.timing_source === "scribe-vocals") ? "Demucs + Scribe v2"
    : words.some(w => w.timing_source === "scribe") ? "Scribe v2"
    : words.length ? "Whisper" : "Text only";
  const estimate = ((song.duration ?? 0) * mode.rate / 60).toFixed(3);

  return (
    <div className="space-y-4 pt-4">
      {isWorking && (
        <div className="flex items-center gap-3 bg-blue-900/20 border border-blue-800/40 rounded-lg p-4">
          <Loader2 className="w-4 h-4 animate-spin text-blue-400" />
          <div>
            <p className="text-sm text-blue-300 font-medium">Analyzing audio</p>
            <p className="text-xs text-blue-300/80">{song.duration ? "Detecting vocals and word timing…" : "Detecting beats and sections, then transcribing lyrics…"}</p>
          </div>
        </div>
      )}

      {isError && (
        <div className="bg-red-900/20 border border-red-800/40 rounded-lg p-4 space-y-3 text-sm text-red-300">
          <div className="flex items-start gap-2">
            <AlertCircle className="w-4 h-4 mt-0.5 shrink-0" />
            <div>
              <p className="font-medium">Song processing failed</p>
              <p className="mt-1 text-xs text-red-200/75 break-words">
                {song.error_message || "The backend did not return an error message."}
              </p>
            </div>
          </div>
          {canRetry && timingPicker}
          <div className="flex flex-wrap gap-2">
            {canRetry && <AssistantPicker projectId={project.id} label="Theme analysis" disabled={retryAnalysis.isPending} />}
            {canRetry && (
              <button
                onClick={() => retryAnalysis.mutate()}
                disabled={retryAnalysis.isPending || !modelId}
                className="inline-flex items-center gap-1.5 rounded-md border border-red-500/40 bg-red-500/15 px-3 py-1.5 text-xs text-red-100 hover:bg-red-500/25 disabled:opacity-50"
              >
                {retryAnalysis.isPending
                  ? <Loader2 className="h-3 w-3 animate-spin" />
                  : <RotateCcw className="h-3 w-3" />}
                Retry analysis
              </button>
            )}
            <button
              onClick={async () => {
                if (await confirm({ title: "Remove failed song", message: "Remove this song so you can upload another?", confirmLabel: "Remove", destructive: true })) {
                  remove.mutate(song.id);
                }
              }}
              disabled={remove.isPending}
              className="inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs text-zinc-400 hover:bg-white/5 hover:text-white disabled:opacity-50"
            >
              <Trash2 className="h-3 w-3" /> Remove
            </button>
          </div>
          {retryAnalysis.error && <ErrorMessage error={retryAnalysis.error as Error} />}
        </div>
      )}

      {isReady && (
        <>
          <div className="flex flex-wrap items-center gap-3">
            <SunoEditor/>
            <span className="text-xs text-zinc-400">Create a new song in Suno without replacing this track.</span>
          </div>
          <div className="grid grid-cols-2 gap-3">
            <Stat label="Duration" value={fmt(song.duration ?? 0)} icon={<Music className="w-3 h-3" />} />
            <Stat label="Tempo" value={song.bpm == null ? "—" : `${Math.round(song.bpm)} BPM`} icon={<Activity className="w-3 h-3" />} />
          </div>

          {/* Model attribution */}
          <div className="flex flex-wrap gap-x-4 gap-y-1 text-[10px] text-zinc-500">
            {song.source === "upload" && <ModelTag label="Source" model="Uploaded audio" />}
            <ModelTag label="Beats" model="librosa (local)" hint="Beat detection, tempo and sections are analyzed locally." />
            <ModelTag
              label="Lyrics"
              model={timingLabel}
              hint={manualTiming ? "Approximate vocal cues from the full mix" : words.length > 0
                ? "Word timing guides the scene plan. Voice labels are estimates."
                : "This song has no individual word timings"}
            />
            {song.theme_analysis && !manualTiming && <ModelTag label="Theme" model="Text assistant" hint="Reads lyrics → theme, narrative, mood, visual world" />}
          </div>

          <p className="text-xs leading-relaxed text-zinc-400">Your original track plays in the export. Choose a song input in a scene to send that section to a compatible video model for performance timing.</p>
          {song.file_url && (
            <audio
              ref={playerRef}
              controls
              className="w-full h-9 rounded-lg [&::-webkit-media-controls-panel]:bg-surface-2"
              src={song.file_url}
            />
          )}

          {/* Theme analysis (when present) */}
          {song.theme_analysis && (() => {
            let theme: ThemeAnalysis = {};
            try { theme = JSON.parse(song.theme_analysis); } catch {}
            return (
              <div className="bg-accent/5 border border-accent/20 rounded-lg p-3 space-y-2">
                <div className="flex items-center gap-1.5 text-xs font-semibold text-accent">
                  <BookOpen className="w-3 h-3" />
                  What this song is about
                </div>
                {theme.theme && (
                  <p className="text-xs"><span className="text-zinc-500">Theme:</span> <span className="text-zinc-200">{theme.theme}</span></p>
                )}
                {theme.narrative && (
                  <p className="text-xs"><span className="text-zinc-500">Story:</span> <span className="text-zinc-200">{theme.narrative}</span></p>
                )}
                {theme.mood && (
                  <p className="text-xs"><span className="text-zinc-500">Mood:</span> <span className="text-zinc-200">{theme.mood}</span></p>
                )}
                {theme.visual_world && (
                  <p className="text-xs"><span className="text-zinc-500">World:</span> <span className="text-zinc-200">{theme.visual_world}</span></p>
                )}
                {theme.characters_in_lyrics && theme.characters_in_lyrics.length > 0 && (
                  <p className="text-xs">
                    <span className="text-zinc-500">Characters in lyrics:</span>{" "}
                    <span className="text-zinc-200">{theme.characters_in_lyrics.join(", ")}</span>
                  </p>
                )}
                {theme.suggested_visual_style && (
                  <p className="text-[10px] italic text-zinc-500 pt-1 border-t border-white/5">
                    Suggested style → {theme.suggested_visual_style}
                  </p>
                )}
              </div>
            );
          })()}

          <section aria-label="Song lyrics" className="bg-surface-2 rounded-lg p-3 space-y-3 text-xs">
            <div className="flex items-center flex-wrap gap-3">
              <h3 className="font-semibold text-zinc-200">Lyrics</h3>
              <span className="text-zinc-400">{words.length ? `${words.length} timed words` : "No word timing"}</span>
              {!draft && <div className="ml-auto flex items-center gap-3">
                {words.length > 0 && <button className="text-zinc-300 hover:text-white" type="button"
                  onClick={() => setShowTiming(!showTiming)}>{showTiming ? "Show lyrics" : "Word timing"}</button>}
                <button type="button" className="text-accent hover:underline" onClick={() => {
                  saveLyrics.reset();
                  setDraft({ original: song.lyrics ?? null, text: song.lyrics ?? "" });
                }}>{song.lyrics ? "Edit lyrics" : "Add lyrics"}</button>
              </div>}
            </div>
            {song.error_message && <p role="alert" className="text-amber-300">{song.error_message}</p>}
            {!draft && canRetry && !!song.duration && <details className="space-y-2 text-zinc-400">
              <summary className="cursor-pointer hover:text-white">Detect vocals again</summary>
              {timingPicker}
              {song.lyrics && <label className="flex items-center gap-2">
                <input type="checkbox" checked={keepLyrics} onChange={e => setKeepLyrics(e.target.checked)} />
                Keep current wording and update timing only
              </label>}
              <button type="button" disabled={refreshTiming.isPending} className="studio-button"
                onClick={async () => {
                  if (await confirm({
                    title: "Detect vocals again?",
                    message: `Send this track to fal for ${mode.name} (about $${estimate}). Update ${keepLyrics ? "timings" : "lyrics and timings"} and scene captions. Scene cuts, prompts and videos stay as they are.`,
                    confirmLabel: "Detect vocals",
                  })) refreshTiming.mutate();
                }}>Detect vocals · ~${estimate}</button>
              {refreshTiming.error && <ErrorMessage error={refreshTiming.error} />}
            </details>}
            {draft ? (
              <>
                <p className="text-zinc-400">Keep every repeat in singing order. Saving updates the lyrics used for planning and the default YouTube description.
                  {words.length ? " Studio also updates scene captions and estimates timings for split or added words." : " Existing scene captions stay unchanged without word timing."}
                  {" "}Audio and videos stay unchanged.</p>
                <textarea aria-label="Edit song lyrics" rows={12} maxLength={20000} className={inputCls}
                  value={draft.text} disabled={saveLyrics.isPending} onChange={e => setDraft({ ...draft, text: e.target.value })} />
                {saveLyrics.error && <ErrorMessage error={saveLyrics.error} />}
                <div className="flex items-center justify-end gap-3">
                  <button type="button" disabled={saveLyrics.isPending} onClick={() => setDraft(null)} className="text-zinc-300 hover:text-white">Cancel</button>
                  <button type="button" disabled={!dirty || !draft.text.trim() || saveLyrics.isPending}
                    className="rounded-md bg-accent px-3 py-1.5 font-medium text-white disabled:opacity-50"
                    onClick={() => saveLyrics.mutate()}>{saveLyrics.isPending ? "Saving…" : "Save lyrics"}</button>
                </div>
              </>
            ) : (
              <div className="max-h-72 overflow-y-auto space-y-3">
                {showTiming && words.length > 0 ? (
                  <>
                    <p className="text-[10px] text-zinc-500">
                      Click a word to play from there. {words.some(w => w.timing_source === "estimated") && "≈ marks estimated timing."}
                    </p>
                    <div className="flex flex-wrap gap-x-1 gap-y-1.5 leading-relaxed">
                      {words.map((w, i) => [
                        w.speaker && (i === 0 || w.speaker !== words[i-1].speaker || w.start - words[i-1].end > 1) &&
                          <span key={`voice-${i}`} className="w-full pt-1.5 text-[11px] font-medium text-accent">{w.speaker} · {fmt(w.start)}</span>,
                        <button
                          key={i}
                          onClick={() => {
                            const audio = playerRef.current;
                            if (audio) {
                              audio.currentTime = w.start;
                              audio.play().catch(() => {});
                            }
                          }}
                          className="text-xs text-zinc-300 hover:text-accent hover:bg-accent/10 px-1 rounded transition-colors group/word"
                          title={`${w.start.toFixed(2)}s – ${w.end.toFixed(2)}s`}
                        >
                          {w.word}
                          <span className="text-[8px] text-zinc-600 ml-0.5 align-top group-hover/word:text-accent/70">
                            {w.timing_source === "estimated" && "≈"}{w.start.toFixed(1)}
                          </span>
                        </button>,
                      ])}
                    </div>
                  </>
                ) : (
                  <p className="text-xs text-zinc-300 leading-relaxed whitespace-pre-line">
                    {song.lyrics || "No lyrics saved."}
                  </p>
                )}
              </div>
            )}
          </section>

          <button
            disabled={!!draft}
            onClick={async () => {
              if (await confirm({ title: "Remove song", message: "Remove this song from the project?", confirmLabel: "Remove", destructive: true })) {
                remove.mutate(song.id);
              }
            }}
            className="text-xs text-zinc-600 hover:text-error transition-colors flex items-center gap-1"
          >
            <Trash2 className="w-3 h-3" /> Remove song
          </button>
        </>
      )}
    </div>
  );
}

function Stat({ label, value, icon }: { label: string; value: string; icon?: React.ReactNode }) {
  return (
    <div className="bg-surface-2 rounded-lg p-3">
      <div className="text-[10px] text-zinc-500 uppercase tracking-wider flex items-center gap-1">{icon}{label}</div>
      <div className="text-sm font-semibold mt-0.5">{value}</div>
    </div>
  );
}

function fmt(s: number) {
  const m = Math.floor(s / 60);
  const sec = Math.floor(s % 60);
  return `${m}:${sec.toString().padStart(2, "0")}`;
}

function parseJsonArray<T>(raw?: string): T[] {
  if (!raw) return [];
  try {
    const parsed: unknown = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed as T[] : [];
  } catch {
    return [];
  }
}

function ErrorMessage({ error }: { error: Error }) {
  return (
    <p className="rounded-lg border border-red-800/40 bg-red-900/20 p-3 text-xs text-red-300 break-words">
      {error.message}
    </p>
  );
}

const inputCls = "w-full bg-surface-2 border border-white/10 rounded-lg px-3 py-2 text-sm focus:outline-none focus:border-accent text-white placeholder:text-zinc-600";
