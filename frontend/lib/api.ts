import type {
  Project, PlanVersion, ProjectRepository, Song, Scene, SceneAsset, Character, GenerationJob, ModelsConfig,
  ProjectCosts, GenerationPhase, GenerationPreflight, VisualInputRequest,
  ReferenceImage, ReferenceImageGuide, ReferenceImageGenerationRequest,
} from "./types";

import type {Account, Limits, Network, SocialPost, SocialPublish, SocialVideo} from "./social";
import type {Library, Decision} from "./playlist";

const BASE = "/api";

export type KeyProvider = "openrouter" | "fal" | "zernio";
export type ThumbnailLimit = {
  retry_at: string;
  source: "retry_after" | "estimate" | "legacy" | "daily_quota";
};
export type TimingMode = "scribe" | "vocals" | "whisper";
export type SocialSource = {
  id:number; title:string; standalone:boolean; url:string; video_id:string|null; project_id:number; created:string;
};
export type ConnectionState = {
  tiktok_paused?: boolean;
  chatgpt: { installed: boolean; connected: boolean; models: string[]; checked_at: string | null };
  storage: "windows" | "private_file";
  providers: Record<KeyProvider, { source: "local" | "environment" | "missing" | "unreadable"; fallback: boolean }>;
  youtube: { configured: boolean; switch_pending: boolean; playlist_access: boolean; issue: string | null; channel: { id: string; name: string } | null };
};
export type YouTubeUpload = {
  title: string | null;
  status: "running" | "failed" | "completed";
  progress: number;
  privacy: string;
  video_id: string | null;
  channel_id: string;
  message: string | null;
  thumbnail_error?: string | null;
  failed_thumbnail_hash?: string | null;
};
export type ShortRatio = "9:16" | "3:4" | "4:5" | "1:1";
export type ShortCut = { start_ms: number; end_ms: number; focus: number; aspect_ratio: ShortRatio; fit?: boolean|null };
export type YouTubeShort = ShortCut & Omit<YouTubeUpload, "status"> & {
  imported?: boolean | null;
  thumbnail_pending?: boolean;
  id: string;
  status: YouTubeUpload["status"] | "rendering" | "ready" | "removed";
  removed_video_id?:string|null;
  title: string;
  url: string | null;
};
export type LivePost = {
  id:string; platform:"youtube"|Network; account_id:string; username:string; format:"full"|"short";
  status:"live"|"private"|"unlisted"|"missing"|"unknown"; url:string|null;
};
export type ShortPublish = {
  channel_id: string; title: string; tags: string[]; hashtags: string; playlist_id: string; confirmed: true;
};

function local<T>(path: string, method = "GET", body?: string | FormData) {
  const headers: Record<string, string> = { "X-Studio-UI": "connections" };
  if (typeof body === "string") headers["Content-Type"] = "application/json";
  return request<T>("/connections" + path, { method, headers, body, cache: "no-store" });
}

// Keep large files on loopback and avoid buffering a second copy in Next.
async function openLocalVideo<T>(origin:string, path:string, file:File):Promise<T> {
  if(!/\.mp4$/i.test(file.name) || !file.size || file.size>1024**3)throw new Error("Choose an MP4 up to 1 GB.");
  if(!/^http:\/\/(localhost|127\.0\.0\.1):\d+$/.test(origin))throw new Error("Check Studio’s local media address.");
  const body=new FormData();
  body.append("file",file);
  const res=await fetch(origin+"/api/connections"+path,
    {method:"POST",headers:{"X-Studio-UI":"connections"},body,redirect:"error"});
  if(!res.ok)throw await responseError(res);
  return res.json();
}

export class ApiError extends Error {
  constructor(message: string, public readonly status: number) {
    super(message);
    this.name = "ApiError";
  }
}

// Only query reads use this policy. A lost mutation response can still mean
// paid work started, so writes must never be automatically replayed here.
export function shouldRetryQuery(failureCount: number, error: Error): boolean {
  if (failureCount >= 2) return false;
  return !(error instanceof ApiError) || error.status === 408 ||
    error.status === 429 || error.status >= 500;
}

async function responseError(res: Response): Promise<Error> {
  const raw = await res.text();
  let msg = raw || res.statusText || "Request failed";
  try {
    const parsed = JSON.parse(raw);
    if (typeof parsed?.detail === "string") {
      msg = parsed.detail;
    } else if (Array.isArray(parsed?.detail)) {
      msg = parsed.detail
        .map((issue: { msg?: string }) => issue.msg || JSON.stringify(issue))
        .join("; ");
    } else if (parsed?.detail) {
      msg = JSON.stringify(parsed.detail);
    }
  } catch {
    // Keep the raw response for non-JSON errors.
  }
  if (res.status === 500 && /^internal server error$/i.test(msg.trim())) {
    return new ApiError(
      "The server could not complete the request. Refresh to check the latest " +
      "status before trying again; work may already have started.", res.status,
    );
  }
  return new ApiError(`${res.status}: ${msg}`, res.status);
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`${BASE}${path}`, {
      headers: { "Content-Type": "application/json", ...init?.headers },
      ...init,
    });
  } catch (networkErr) {
    // Browser fetch threw — usually means network is gone or the page was
    // closed mid-request. Rare; surface as-is for the toast.
    throw new Error(
      `Network error: ${(networkErr as Error).message || "request did not complete"}. ` +
      "Check the latest status before trying again; work may already have started."
    );
  }
  if (!res.ok) {
    throw await responseError(res);
  }
  if (res.status === 204) return undefined as T;
  return res.json();
}

// ---------------------------------------------------------------------------
// Projects
// ---------------------------------------------------------------------------
export const api = {
  suno: {
    status: () => local<{connected: boolean; workspace_access: boolean; pending: boolean; issue: string | null}>("/suno"),
    connect: (workspaces = false) => local<{url: string}>("/suno/connect?workspaces=" + workspaces, "POST"),
    workspaces: () => local<{ready: boolean}>("/suno/workspaces"),
    setup: () => local<{ready: boolean}>("/suno/workspaces", "POST"),
    versions: () => local<{versions: import("./suno").VersionSummary[]}>("/suno/versions"),
    version: (id: number) => local<import("./suno").SongVersion>("/suno/versions/" + id),
    save: (data: {base: number; changes: import("./suno").SunoDraft; note: string}) =>
      local<import("./suno").SongVersion>("/suno/versions", "POST", JSON.stringify(data)),
    submit: ({version, ...payload}: import("./suno").VersionRequest) =>
      local<{ids: string[]}>(`/suno/versions/${version}/generate`, "POST", JSON.stringify(payload)),
    keep: ({version, id}: {version: number; id: string}) =>
      local<{id: string; kept: boolean}>(`/suno/versions/${version}/keep/${encodeURIComponent(id)}`, "POST"),
    disconnect: () => local<void>("/suno", "DELETE"),
    usage: () => local<{plan: string; credits: number; models: string[]; features: string[]}>("/suno/usage"),
    generate: (song: import("./suno").SunoRequest) =>
      local<{ids: string[]}>("/suno/songs", "POST", JSON.stringify(song)),
    takes: (ids: string[]) => local<import("./suno").SunoTake[]>("/suno/takes", "POST", JSON.stringify({ids})),
  },
  library: {
    get: () => local<Library|null>("/playlist"),
    refresh: () => local<Library>("/playlist/refresh","POST"),
    decide: (id:string, decision:Decision) => local<Library>("/playlist/"+encodeURIComponent(id)+"/decision","POST",JSON.stringify(decision)),
    attach: (origin:string, id:string, file:File, clip:string) =>
      openLocalVideo<Library>(origin,"/playlist/"+encodeURIComponent(id)+"/media?clip="+encodeURIComponent(clip),file),
  },
  social: {
    sources: () => local<{media_origin:string;files:SocialSource[]}>("/social-sources"),
    open: (origin:string, file:File) =>
      openLocalVideo<{id:number; video_id?:string|null}>(origin,"/social-sources",file),
    pauseTikTok: (paused:boolean) => local<void>("/zernio/tiktok-pause?paused="+paused,"PUT"),
    release: (assembly: number, form: FormData) => local<{count: number}>(`/social/${assembly}/release`, "POST", form),
    accounts: () => local<Account[]>("/zernio/accounts"),
    limits: (id: string, platform: Network) => local<Limits>(`/zernio/accounts/${encodeURIComponent(id)}/limits?platform=${platform}`),
    status: (assembly: number) => local<{videos: SocialVideo[]; posts: SocialPost[]}>(`/social/${assembly}`),
    live: (assembly:number, ids?:string[]) => local<LivePost[]>(`/social/${assembly}/live`, "POST", ids ? JSON.stringify({ids}) : undefined),
    prepare: (assembly: number, source: string) => local<{id: string}>(`/social/${assembly}/prepare/${source}`, "POST"),
    publish: (assembly: number, video: string, data: SocialPublish) =>
      local<{id: string}>(`/social/${assembly}/publish/${video}`, "POST", JSON.stringify(data)),
    check: (assembly: number, id: string) => local<SocialPost>(`/social/${assembly}/check/${id}`, "POST"),
    markRemoved: (assembly:number, id:string) => local<void>(`/social/${assembly}/removed/${id}`, "POST"),
  },
  connections: {
    status: () => local<ConnectionState>(""),
    connectChatGPT: () => local<void>("/chatgpt", "PUT"),
    disconnectChatGPT: () => local<void>("/chatgpt", "DELETE"),
    save: (provider: KeyProvider, key: string) => local<void>(`/keys/${provider}`, "PUT", JSON.stringify({ key })),
    remove: (provider: KeyProvider) => local<void>(`/keys/${provider}`, "DELETE"),
    importDesktop: (json: string, stage: boolean) => local<void>("/youtube/client" + (stage ? "?stage=true" : ""), "PUT", json),
    cancelSwitch: () => local<void>("/youtube/replacement", "DELETE"),
    forgetDesktop: () => local<void>("/youtube/client", "DELETE"),
    connect: (playlists = false) => local<{url: string}>("/youtube/connect" + (playlists ? "?playlists=true" : ""), "POST"),
    playlists: (channel: string) => local<Array<{ id: string; name: string; privacy: string }>>(
      "/youtube/playlists?channel_id=" + encodeURIComponent(channel)),
    disconnect: () => local<void>("/youtube/channel", "DELETE"),
    thumbnailLimit: (channel: string) => local<ThumbnailLimit | null>(
      "/youtube/thumbnail-limit?channel_id=" + encodeURIComponent(channel)),
    uploadStatus: (id: number) => local<YouTubeUpload | null>(`/youtube/exports/${id}`),
    videoTitle: (id: number) => local<{title: string; topics?:string[]; language?:string; credit?:string}>(`/youtube/exports/${id}/title`),
    publish: (id: number, form: FormData) => local<{status: string}>(`/youtube/exports/${id}`, "POST", form),
    shorts: (id: number) => local<YouTubeShort[]>(`/social/${id}/shorts`),
    prepareShort: (id: number, cut: ShortCut) =>
      local<{id: string}>(`/social/${id}/shorts`, "POST", JSON.stringify(cut)),
    uploadShort: (id: number, cut: ShortCut, data: ShortPublish) =>
      local<{id: string}>(`/youtube/exports/${id}/shorts/publish`, "POST", JSON.stringify({cut, data})),
    publishShort: (id: number, short: string, data: ShortPublish, thumbnail?:File|null) => {
      const path = `/youtube/exports/${id}/shorts/${short}/publish`;
      if(!thumbnail)return local<{status:string}>(path,"POST",JSON.stringify(data));
      const form=new FormData();
      form.set("metadata",JSON.stringify(data));
      form.set("thumbnail",thumbnail);
      return local<{status:string}>(path+"-with-thumbnail","POST",form);
    },
    replaceThumbnail: (id:number,video:string,channel:string,thumbnail:File,short?:string)=>{
      const form=new FormData();
      form.set("video_id",video);
      form.set("channel_id",channel);
      if(short)form.set("short_id",short);
      form.set("thumbnail",thumbnail);
      return local<void>(`/youtube/exports/${id}/thumbnail`,"POST",form);
    },
  },
  providers: {
    status: () => request<{ openrouter: boolean; fal: boolean }>("/providers"),
  },
  projects: {
    repository: (id: number) => request<ProjectRepository | null>(`/projects/${id}/repository`),
    list: () => request<Project[]>("/projects"),
    listPlanVersions: (id: number) => request<(PlanVersion & {job_count: number})[]>(`/projects/${id}/plan-versions`),
    createPlanVersion: (id: number, name: string, copyScenes: boolean) =>
      request<Project>(`/projects/${id}/plan-versions`, {
        method: "POST", body: JSON.stringify({ name, copy_scenes: copyScenes }),
      }),
    get: (id: number) => request<Project>(`/projects/${id}`),
    create: (data: { name: string; description?: string; style?: string; aspect_ratio?: string }) =>
      request<Project>("/projects", { method: "POST", body: JSON.stringify(data) }),
    update: (id: number, data: Partial<Project>) =>
      request<Project>(`/projects/${id}`, { method: "PATCH", body: JSON.stringify(data) }),
    applyGenerationDefaults: (id: number, data: Pick<Project, "default_image_model" | "default_video_model" | "default_video_resolution">) =>
      request<Project & { defaults_application: { image_scenes: number; video_scenes: number; skipped_video: { order: number; reason: string }[] } }>(
        `/projects/${id}`, { method: "PATCH", body: JSON.stringify({ ...data, apply_defaults_to_all_scenes: true }) },
      ),
    delete: (id: number) => request<void>(`/projects/${id}`, { method: "DELETE" }),
    expandStyle: (style: string, llm_model?: string) =>
      request<{ expanded: string }>("/projects/expand-style", {
        method: "POST",
        body: JSON.stringify({ style, llm_model }),
      }),
    addCharacter: (projectId: number, data: { name: string; description: string; trigger_word?: string }) =>
      request<Character>(`/projects/${projectId}/characters`, { method: "POST", body: JSON.stringify(data) }),
    updateCharacter: (projectId: number, charId: number, data: { name?: string; description?: string; trigger_word?: string }) =>
      request<Character>(`/projects/${projectId}/characters/${charId}`, { method: "PATCH", body: JSON.stringify(data) }),
    deleteCharacter: (projectId: number, charId: number) =>
      request<void>(`/projects/${projectId}/characters/${charId}`, { method: "DELETE" }),
    uploadCharacterImage: async (projectId: number, charId: number, file: File): Promise<Character> => {
      const form = new FormData();
      form.append("file", file);
      const res = await fetch(`${BASE}/projects/${projectId}/characters/${charId}/image`, { method: "POST", body: form });
      if (!res.ok) throw await responseError(res);
      return res.json();
    },
    generateCharacterPortrait: (projectId: number, charId: number, image_model?: string) =>
      request<{ message: string; character_id: number }>(`/projects/${projectId}/characters/${charId}/portrait`, {
        method: "POST",
        body: JSON.stringify({ image_model }),
      }),
    suggestCharacters: (projectId: number, data: { visual_style?: string; count?: number; llm_model?: string }) =>
      request<{ characters: Character[]; visual_style_used: string }>(
        `/projects/${projectId}/characters/suggest`,
        { method: "POST", body: JSON.stringify(data) },
      ),
    listPortraits: (projectId: number, charId: number) =>
      request<import("./types").CharacterPortrait[]>(
        `/projects/${projectId}/characters/${charId}/portraits`,
      ),
    activatePortrait: (projectId: number, charId: number, assetId: number) =>
      request<Character>(
        `/projects/${projectId}/characters/${charId}/portraits/${assetId}/activate`,
        { method: "POST" },
      ),
    deletePortrait: (projectId: number, charId: number, assetId: number) =>
      request<void>(
        `/projects/${projectId}/characters/${charId}/portraits/${assetId}`,
        { method: "DELETE" },
      ),
    updatePortraitDescription: (projectId: number, charId: number, assetId: number, description: string) =>
      request<import("./types").CharacterPortrait>(
        `/projects/${projectId}/characters/${charId}/portraits/${assetId}`,
        { method: "PATCH", body: JSON.stringify({ description }) },
      ),
    expandCharacter: (projectId: number, charId: number, llm_model?: string) =>
      request<Character>(
        `/projects/${projectId}/characters/${charId}/expand`,
        { method: "POST", body: JSON.stringify({ llm_model }) },
      ),
    regenerateCharacter: (projectId: number, charId: number, llm_model?: string) =>
      request<Character>(
        `/projects/${projectId}/characters/${charId}/regenerate`,
        { method: "POST", body: JSON.stringify({ llm_model }) },
      ),
  },

  // ---------------------------------------------------------------------------
  // Songs
  // ---------------------------------------------------------------------------
  songs: {
    get: (id: number) => request<Song>(`/songs/${id}`),
    updateLyrics: (id: number, lyrics: string, previous: string | null) =>
      request<Song>(`/songs/${id}/lyrics`, {
        method: "PATCH", body: JSON.stringify({ lyrics, previous_lyrics: previous }),
      }),
    delete: (id: number) => request<void>(`/songs/${id}`, { method: "DELETE" }),
    analyze: (id: number, llm_model?: string, timing: TimingMode = "scribe", refresh?: { keepLyrics: boolean }) =>
      request<{ message: string; song_id: number; song: Song }>(
        `/songs/${id}/analyze?timing=${timing}` +
        (llm_model ? `&llm_model=${encodeURIComponent(llm_model)}` : "") +
        (refresh ? `&vocals_only=true&keep_lyrics=${refresh.keepLyrics}` : ""),
        { method: "POST" },
      ),
    upload: async (projectId: number, title: string, artist: string, file: File, llm_model?: string, timing: TimingMode = "scribe"): Promise<Song> => {
      const form = new FormData();
      form.append("file", file);
      const params = new URLSearchParams({ project_id: String(projectId), title, artist, timing });
      if (llm_model) params.set("llm_model", llm_model);
      const res = await fetch(`${BASE}/songs/upload?${params}`, { method: "POST", body: form });
      if (!res.ok) throw await responseError(res);
      return res.json();
    },
  },

  // ---------------------------------------------------------------------------
  // Scenes
  // ---------------------------------------------------------------------------
  scenes: {
    list: (projectId: number) => request<Scene[]>(`/scenes?project_id=${projectId}`),
    get: (id: number) => request<Scene>(`/scenes/${id}`),
    create: (data: Partial<Scene> & { project_id: number; order: number; audio_start: number; audio_end: number }) =>
      request<Scene>("/scenes", { method: "POST", body: JSON.stringify(data) }),
    update: (id: number, data: Partial<Scene>) =>
      request<Scene>(`/scenes/${id}`, { method: "PATCH", body: JSON.stringify(data) }),
    setEndFrame: (id: number, sourceSceneId: number | null) =>
      request<Scene>(`/scenes/${id}/end-frame`, { method: "POST", body: JSON.stringify({ source_scene_id: sourceSceneId }) }),
    addVisualInput: (id: number, data: VisualInputRequest) =>
      request<Scene>(`/scenes/${id}/visual-inputs`, { method: "POST", body: JSON.stringify(data) }),
    listReferenceImages: (id: number) => request<ReferenceImage[]>(`/scenes/${id}/reference-images`),
    listReferenceGuides: (id: number) => request<ReferenceImageGuide[]>(`/scenes/${id}/reference-images/guides`),
    generateReferenceImage: (id: number, data: ReferenceImageGenerationRequest) =>
      request<ReferenceImage>(`/scenes/${id}/reference-images/generate`, { method: "POST", body: JSON.stringify(data) }),
    uploadVisualInput: async (id: number, file: File, data: VisualInputRequest): Promise<Scene> => {
      const form = new FormData();
      form.append("file", file);
      const { purpose, role, usage, label, view, crop } = data;
      form.append("metadata", JSON.stringify({ purpose, role, usage, label, view, ...(crop ? { crop } : {}) }));
      const res = await fetch(`${BASE}/scenes/${id}/visual-inputs/upload`, { method: "POST", body: form });
      if (!res.ok) throw await responseError(res);
      return res.json();
    },
    deleteVisualReference: (id: number, referenceId: number) =>
      request<Scene>(`/scenes/${id}/visual-references/${referenceId}`, { method: "DELETE" }),
    updateVisualReference: (id: number, referenceId: number, data: Partial<Pick<import("./types").SceneVisualReference, "usage" | "role" | "label" | "view">>) =>
      request<Scene>(`/scenes/${id}/visual-references/${referenceId}`, { method: "PATCH", body: JSON.stringify(data) }),
    updateTiming: (id: number, data: { duration: number; video_model?: string; resolution?: string; audio_sync_enabled?: boolean; image_model?: string; image_model_override?: boolean; video_model_override?: boolean; video_reference_mode?: "frame" | "character"; chain_from_prev?: boolean; kling_elements?: import("./types").KlingElementSelection[] }) =>
      request<{ scenes: Scene[]; shifted_scenes: number }>(`/scenes/${id}/timing`, { method: "POST", body: JSON.stringify(data) }),
    delete: (id: number) => request<void>(`/scenes/${id}`, { method: "DELETE" }),
    deleteAll: (projectId: number) =>
      request<{ deleted: number }>(`/scenes?project_id=${projectId}`, { method: "DELETE" }),
    expandPrompts: (id: number, llm_model?: string) =>
      request<Scene>(`/scenes/${id}/expand-prompts`, {
        method: "POST",
        body: JSON.stringify({ llm_model }),
      }),
    // Vision-grounded continuation prompt for a chained scene. Uses the
    // PREV scene's actual rendered last frame as visual context, so the
    // generated video_prompt describes motion that picks up from exactly
    // where the previous clip ended. Requires: chain_from_prev=true on this
    // scene, AND the prev scene's video has been rendered (so the extracted
    // last frame exists on disk). Otherwise returns 400 with an actionable
    // message — surface it to the user verbatim.
    generateContinuationPrompt: (id: number, llm_model?: string) =>
      request<Scene>(`/scenes/${id}/continuation-prompt`, {
        method: "POST",
        body: JSON.stringify({ llm_model }),
      }),
    // Ensure scene N+1 exists AND is chained from scene N. Creates the next
    // scene if missing (with empty prompts, inherited model settings), or
    // flips `chain_from_prev` on if it already exists. Returns the next
    // scene's full data so callers can navigate to it / focus its row.
    chainToNext: (sceneId: number) =>
      request<Scene>(`/scenes/${sceneId}/chain-next`, { method: "POST" }),
    generateBatch: (data: {
      timing_mode?: "fixed" | "adaptive";
      video_reference_mode?: "frame" | "character";
      chain_scenes?: boolean;
      video_model?: string;
      resolution?: string;
      audio_sync_enabled?: boolean;
      plan_token?: string;
      project_id: number;
      song_id: number;
      target_scene_duration?: number;
      llm_model?: string;
      story_seed?: string;
      start_index?: number;
      batch_size?: number;
    }) =>
      request<{
        batch_scenes: Scene[];
        scenes_so_far: number;
        total_planned: number;
        has_more: boolean;
        next_start_index: number | null;
      }>("/scenes/generate-batch", { method: "POST", body: JSON.stringify(data) }),
    clear: (id: number) =>
      request<{ scene_id: number; assets_removed: number; files_deleted: number }>(
        `/scenes/${id}/clear`,
        { method: "POST" },
      ),
    // Clear the red error banner on a scene WITHOUT touching its assets.
    // Resets scene.status based on what's actually on disk (done if there's
    // a video, image_ready if just a still, pending otherwise). Use when
    // the user wants to acknowledge an error and move on — other scenes are
    // never blocked by an errored sibling, but the visual noise can be.
    dismissError: (id: number) =>
      request<Scene>(`/scenes/${id}/dismiss-error`, { method: "POST" }),
    softenPrompt: (id: number, field: "video_prompt" | "image_prompt", llm_model?: string) =>
      request<Scene>(`/scenes/${id}/soften-prompt`, {
        method: "POST",
        body: JSON.stringify({ field, llm_model }),
      }),
    listPrompts: (id: number, prompt_type?: "image" | "video") =>
      request<import("./types").ScenePromptVersion[]>(
        `/scenes/${id}/prompts${prompt_type ? `?prompt_type=${prompt_type}` : ""}`,
      ),
    activatePrompt: (id: number, version_id: number) =>
      request<Scene>(`/scenes/${id}/prompts/${version_id}/activate`, { method: "POST" }),
    deletePrompt: (id: number, version_id: number) =>
      request<void>(`/scenes/${id}/prompts/${version_id}`, { method: "DELETE" }),
    listAssets: (id: number) => request<SceneAsset[]>(`/scenes/${id}/assets`),
    activateAsset: (sceneId: number, assetId: number) =>
      request<Scene>(`/scenes/${sceneId}/assets/${assetId}/activate`, { method: "POST" }),
    deleteAsset: (sceneId: number, assetId: number) =>
      request<void>(`/scenes/${sceneId}/assets/${assetId}`, { method: "DELETE" }),
    // Download URLs — straight static endpoints, set window.location.href to trigger
    // the browser's save dialog. Returning the URL keeps the call site simple.
    firstFrameUrl: (sceneId: number) => `/api${`/scenes/${sceneId}/first-frame`}`,
    audioChunkUrl: (sceneId: number) => `/api${`/scenes/${sceneId}/audio-chunk`}`,
    uploadImage: async (sceneId: number, file: File): Promise<Scene> => {
      const form = new FormData();
      form.append("file", file);
      const res = await fetch(`${BASE}/scenes/${sceneId}/upload-image`, { method: "POST", body: form });
      if (!res.ok) throw await responseError(res);
      return res.json();
    },
    uploadEndFrame: async (sceneId: number, file: File): Promise<Scene> => {
      const form = new FormData();
      form.append("file", file);
      const res = await fetch(`${BASE}/scenes/${sceneId}/end-frame/upload`, { method: "POST", body: form });
      if (!res.ok) throw await responseError(res);
      return res.json();
    },
    uploadVideo: async (sceneId: number, file: File) => {
      const fd = new FormData();
      fd.append("file", file);
      const res = await fetch(`/api/scenes/${sceneId}/upload-video`, {
        method: "POST",
        body: fd,
      });
      if (!res.ok) {
        throw await responseError(res);
      }
      return res.json() as Promise<{ scene_id: number; asset_id: number; file_path: string }>;
    },
  },

  // ---------------------------------------------------------------------------
  // Generation
  // ---------------------------------------------------------------------------
  generation: {
    preflight: (
      projectId: number,
      phase: GenerationPhase,
      sceneIds?: number[],
      force = false,
    ) => request<GenerationPreflight>("/generation/preflight", {
      method: "POST",
      body: JSON.stringify({
        project_id: projectId,
        scene_ids: sceneIds,
        force,
        phase,
      }),
    }),
    generateScene: (sceneId: number, force = false, phase: "image" | "video" | "all" = "all") =>
      request<{ message: string; scene_id: number; phase: string }>("/generation/scene", {
        method: "POST",
        body: JSON.stringify({ scene_id: sceneId, force, phase }),
      }),
    generateBatch: (projectId: number, sceneIds?: number[], force = false, phase: "image" | "video" | "all" = "all") =>
      request<{ message: string; scene_ids: number[]; phase: string }>("/generation/batch", {
        method: "POST",
        body: JSON.stringify({ project_id: projectId, scene_ids: sceneIds, force, phase }),
      }),
    cancelScene: (sceneId: number) =>
      request<{ message: string; scene_id: number }>(`/generation/scene/${sceneId}/cancel`, { method: "POST" }),
    assemble: (projectId: number, matchChains = true) =>
      request<{ message: string; job_id: number }>(`/generation/assemble/${projectId}?match_chains=${matchChains}`, { method: "POST" }),
    assembleDownloadUrl: (projectId: number) => `/api/generation/assemble/${projectId}/download`,
    assembleStatus: (projectId: number) =>
      request<{
        status: "none" | "running" | "completed" | "failed";
        url: string | null;
        error?: string | null;
        partial?: boolean;
        started_at?: string | null;
        completed_at?: string | null;
        job_id?: number;
      }>(`/generation/assemble/${projectId}/status`),
    getJobs: (projectId: number) => request<GenerationJob[]>(`/generation/jobs/${projectId}`),
    getStatus: (projectId: number) =>
      request<{ total: number; by_status: Record<string, number>; complete_pct: number }>(
        `/generation/status/${projectId}`
      ),
    getCosts: (projectId: number) => request<ProjectCosts>(`/generation/costs/${projectId}`),
  },

  // ---------------------------------------------------------------------------
  // Models config
  // ---------------------------------------------------------------------------
  models: {
    list: () => request<ModelsConfig>("/models"),
  },
};
