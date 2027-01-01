export type ProjectRepository = {
  repository: string;
  revision: string;
  state: "synced" | "changed" | "unverified";
};

export type PlanVersion = {id: number; name: string; scene_count: number; total_usd: number};

export interface Project {
  has_repository?: boolean;
  cover_url?: string | null;
  plan_versions?: (PlanVersion & {scenes_done: number; cover_url?: string | null; has_repository?: boolean})[];
  plan_version_root_id?: number | null;
  plan_version_name?: string | null;
  default_image_model?: string;
  default_video_model?: string;
  default_video_resolution?: string;
  id: number;
  name: string;
  description?: string;
  style?: string;
  aspect_ratio: string;
  // Persistent narrative seed — set by auto-plan, reused by AI Expand to
  // keep per-scene prompts anchored to the same story direction.
  story_seed?: string;
  target_scene_duration?: number | null;
  scene_length_mode?: "fixed" | "adaptive";
  scene_timing_plan_json?: string | null;
  scene_plan_token?: string | null;
  scene_plan_claim?: string | null;
  created_at: string;
  updated_at: string;
  song_count?: number;
  scene_count?: number;
  scenes_done?: number;
  songs?: Song[];
  scenes?: Scene[];
  characters?: Character[];
}

export interface Song {
  id: number;
  project_id: number;
  title: string;
  artist?: string;
  source: string;
  file_path?: string;
  file_url?: string;
  duration?: number;
  bpm?: number;
  key?: string;
  lyrics?: string;
  transcription_json?: string;
  beats_json?: string;
  sections_json?: string;
  theme_analysis?: string;
  status: "pending" | "analyzing" | "ready" | "error";
  error_message?: string | null;
  created_at: string;
}

export interface ThemeAnalysis {
  theme?: string;
  narrative?: string;
  mood?: string;
  characters_in_lyrics?: string[];
  visual_world?: string;
  suggested_visual_style?: string;
}

export interface TranscriptionWord {
  word: string;
  start: number;
  end: number;
  confidence?: number;
  speaker?: string;
  timing_source?: string;
}

export interface Section {
  start: number;
  end: number;
  label: string;
}

export interface CharacterPortrait {
  id: number;
  character_id: number;
  model_used?: string;
  cost_usd: number;
  is_active: boolean;
  created_at: string;
  url: string;
  // Snapshot of the character description that was current when this
  // portrait variant was created. Activating the variant restores this
  // onto the parent Character.description so AI Expand stays in sync.
  description?: string | null;
}

export interface Character {
  id: number;
  project_id: number;
  name: string;
  description: string;
  reference_image_path?: string;
  reference_image_url?: string;
  trigger_word?: string;
  portrait_status?: "idle" | "generating" | "done" | "error";
  portrait_error?: string | null;
  portrait_model?: string | null;
  portraits?: CharacterPortrait[];
  created_at: string;
}

export type SceneStatus =
  | "pending"
  | "generating_image"
  | "image_ready"
  | "generating_video"
  | "done"
  | "error"
  | "cancelled";

export type GenerationPhase = "image" | "video" | "all";

export interface SceneAsset {
  id: number;
  scene_id: number;
  asset_type: "image" | "video";
  model_used?: string;
  cost_usd: number;
  cost_detail?: string;
  metadata_json?: string;
  is_active: boolean;
  created_at: string;
  url: string;
}

export interface ScenePromptVersion {
  id: number;
  scene_id: number;
  prompt_type: "image" | "video";
  text: string;
  source: "plan" | "expand" | "soften" | "manual";
  cost_usd: number;
  is_active: boolean;
  created_at: string;
}

export type VisualInputPurpose = "reference" | "first_frame" | "last_frame";
export type VisualReferenceRole = "character" | "location";
export type VisualReferenceUsage = "image" | "video" | "both";
export interface VisualInputCrop {
  x: number;
  y: number;
  width: number;
  height: number;
}

/** A copied image, pinned independently of its source's active variant. */
export interface SceneVisualReference {
  id: number;
  scene_id: number;
  role: VisualReferenceRole;
  usage: VisualReferenceUsage;
  label: string;
  view: "front" | "additional";
  url: string;
  source_kind: "upload" | "scene_image" | "scene_end" | "video_frame" | "portrait" | "generated_image";
  source_generation_job_id?: number | null;
  source_scene_id?: number | null;
  source_asset_id?: number | null;
  source_character_id?: number | null;
  source_portrait_asset_id?: number | null;
  timestamp_seconds?: number | null;
  crop?: VisualInputCrop | null;
  created_at: string;
}

export interface VisualInputRequest {
  source_kind: "upload" | "scene_image" | "scene_end" | "video_frame" | "portrait" | "generated_image";
  source_generation_job_id?: number;
  source_scene_id?: number;
  source_asset_id?: number;
  source_character_id?: number;
  portrait_asset_id?: number;
  timestamp_seconds?: number;
  purpose: VisualInputPurpose;
  role: VisualReferenceRole;
  usage: VisualReferenceUsage;
  label: string;
  view: "front" | "additional";
  crop?: VisualInputCrop;
}

export interface ReferenceImage {
  id: number;
  status: JobStatus;
  url: string | null;
  error: string | null;
  prompt: string;
  label: string;
  image_model: string;
  provider: string;
  aspect_ratio: string;
  guide_count: number;
  cost_usd: number;
  cost_detail?: string | null;
  created_at: string;
}

export interface ReferenceImageGuide {
  key: string;
  aliases?: string[];
  label: string;
  kind: string;
  url: string;
  guide: { reference_id?: number; source?: Partial<VisualInputRequest> };
}

export interface ReferenceImageGenerationRequest {
  request_id: string;
  prompt: string;
  label: string;
  image_model: string;
  aspect_ratio: string;
  guides: ReferenceImageGuide["guide"][];
}

export interface Scene {
  visual_references?: SceneVisualReference[];
  kling_elements?: KlingElementSelection[];
  video_timing_stale?: boolean;
  id: number;
  project_id: number;
  order: number;
  audio_start: number;
  audio_end: number;
  duration: number;
  lyrics_segment?: string;
  description?: string;
  video_prompt?: string;
  image_prompt?: string;
  reference_image_path?: string;
  reference_image_url?: string;
  target_end_frame_path?: string | null;
  target_end_frame_url?: string | null;
  target_end_frame_source_scene_id?: number | null;
  video_path?: string;
  video_url?: string;
  video_model: string;
  video_model_override?: boolean;
  image_model: string;
  image_model_override?: boolean;
  resolution: string;
  align_to_beats: boolean;
  prompts_expanded: boolean;
  // Send this scene's song segment through the model's fal audio route.
  // Depending on audio_input_mode, it uses a first-frame anchor or image
  // references. Audio input is guidance, not a guarantee of lip sync.
  audio_sync_enabled?: boolean;
  // Exact first/last frame conditioning and separate character references
  // are mutually exclusive OpenRouter modes.
  video_reference_mode?: "frame" | "character";
  // Scene chaining: when on, video gen uses the PREVIOUS scene's extracted
  // last visible frame as the opening reference for this scene.
  chain_from_prev?: boolean;
  // Populated after every video gen — the URL of the JPG we extracted from
  // the rendered video's final frame, for the NEXT scene to chain from.
  extracted_last_frame_path?: string;
  extracted_last_frame_url?: string;
  prompt_versions?: ScenePromptVersion[];
  status: SceneStatus;
  error_message?: string;
  cancel_requested?: boolean;
  generation_run_id?: string | null;
  generation_phase?: GenerationPhase | null;
  generation_requested_at?: string | null;
  assets?: SceneAsset[];
  created_at: string;
}

export type JobType = "image" | "video" | "music" | "transcription" | "assembly";
export type JobStatus = "pending" | "running" | "completed" | "failed" | "cancelled";

export interface GenerationJob {
  id: number;
  project_id: number;
  scene_id?: number;
  job_type: JobType | "llm_plan" | "llm_expand";
  provider: string;
  external_id?: string;
  status: JobStatus;
  result_url?: string;
  result_path?: string;
  error?: string;
  cost_usd: number;
  cost_detail?: string;
  request_json?: string;
  created_at: string;
  completed_at?: string;
}

export interface SceneGenerationPreflight {
  resuming?: boolean;
  resumable_job_id?: number | null;
  scene_id: number;
  scene_order: number;
  ready: boolean;
  errors: string[];
  warnings: string[];
  provider?: "openrouter" | "fal" | "codex" | null;
  route?: string | null;
  will_generate_image: boolean;
  estimated_image_cost: number;
  estimated_video_cost: number;
  estimated_cost: number;
}

export interface GenerationPreflight {
  phase: GenerationPhase;
  scene_count: number;
  ready_count: number;
  estimated_cost: number;
  scenes: SceneGenerationPreflight[];
}

export interface ProjectCosts {
  total_usd: number;
  by_type: Record<string, number>;
  by_provider: Record<string, number>;
  by_scene: Record<number, number>;
  job_count: number;
}

export type VideoTier = "debug" | "cheap" | "mid" | "premium";

/** One connected provider/mode combination, not the upstream model's full feature set. */
export interface VideoCapabilities {
  audioRole?: "drive" | "reference" | "none";
  voiceReference?: boolean;
  individualImageReferences?: boolean;
  maxReferenceInputs?: number;
  maxCharacters?: number;
  charactersMayEnter?: boolean;
  minImagesPerCharacter?: number;
  maxImagesPerCharacter?: number;
  provider: "openrouter" | "fal";
  mode: "frame" | "character" | "audio";
  firstFrame: boolean;
  lastFrame: boolean;
  /** Guided frames are sent as composition references with opening and ending roles. */
  frameAnchoring?: "exact" | "guided";
  minimumBillableSeconds?: number;
  endFrameMaxSeconds?: number;
  characterReferences: boolean;
  imageReferences: boolean;
  /** Total separate reference images, including a scene image in audio-reference mode. null = unverified. */
  maxReferenceImages: number | null;
  audioReference: boolean;
  maxAudioReferences: number;
  durations: number[];
  resolutions: string[];
  aspects: string[];
  restrictions: string[];
  referenceNote: string;
}

export interface VideoModel {
  category?: "general" | "performance" | "references";
  role?: string;
  accepts_video_prompt?: boolean;
  long_clip_after?: number;
  long_clip_multiplier?: number;
  input_image_price?: number;
  // Saved Element bindings can still use the older multi-view notation.
  fal_kling_mode?: "v3" | "o3";
  supports_audio_end_frame?: boolean;
  max_reference_images?: number;
  routes?: VideoCapabilities[];
  history?: {
    attempts: number; submitted: number; provider_attempts: number; completed: number;
    failed: number; pending: number; policy_rejections: number; possible_policy_rejections: number;
    active_scenes: number; local_edits: number; video_assets: number; unique_scenes: number;
    projects: { id: number; name: string }[]; evidence_note: string;
    guardrail_status: "rejections_observed" | "possible_rejections" | "none_observed" | "no_history";
    routes?: { provider: string; route: string; attempts: number; completed: number; policy_rejections: number }[];
  };
  available?: boolean;
  unavailable_reason?: string;
  name: string;
  model_id: string;
  // A song paired with image references uses a different route from anchored frames.
  fal_r2v_model_id?: string;
  // fal routes with a scene frame and song input.
  fal_audio_model_id?: string;
  provider?: "openrouter" | "fal";
  requires_audio_input?: boolean;
  audio_input_mode?: "wan_r2v" | "ltx_a2v" | "h3_director" | "h3_turbo" | "h3_max";
  audio_durations?: number[];
  audio_aspects?: string[];
  audio_resolutions?: string[];
  // Reference-audio route pricing in USD per output second, separate from
  // the provider's standard video pricing matrix below.
  audio_pricing?: Record<string, number>;
  reference_pricing?: Record<string, number>;
  tier: VideoTier;
  tagline: string;
  durations: number[];
  resolutions: string[];
  aspects: string[];
  supports_first_frame: boolean;
  supports_last_frame: boolean;
  supports_reference_images: boolean;
  // True if `audio_sync_enabled` on a scene with this model takes effect.
  // Mirrors backend config's supports_audio_input — drives the mic toggle
  // visibility on the scene row.
  supports_audio_input?: boolean;
  // Reference audio is different from model-generated sound. "app" means
  // the Generate Scenes flow can send the song segment today; "provider"
  // means the upstream model supports it but this app has not wired it yet.
  audio_reference_support?: "app" | "provider" | "none";
  audio_note?: string;
  face_guardrail?: "low" | "medium" | "high";
  face_guardrail_note?: string;
  reference_note?: string;
  // Pricing matrix kept as { with_audio, without_audio } for backward compat
  // with existing OpenRouter pricing_skus snapshots. We always pay the
  // without_audio rate on the OpenRouter route (audio is muxed at
  // assembly). The fal song route has its own audio_pricing.
  pricing: Record<string, { with_audio: number; without_audio: number }>;
  max_duration: number;
  note?: string;
}

export interface KlingElementSelection {
  character_id: number;
  frontal_asset_id: number;
  reference_asset_ids: number[];
}

export interface ImageModel {
  provider?: "openrouter" | "codex";
  route?: "images" | "chat" | "image-tool";
  max_reference_images?: number;
  price_per_reference?: number;
  billing?: "tokens" | "image" | "plan";
  role?: string;
  resolution?: string;
  quality?: string;
  contract_verified_at?: string;
  available?: boolean;
  unavailable_reason?: string;
  name: string;
  model_id: string;
  price_per_image: number;
  supports_reference_images?: boolean;
  note?: string;
}

export interface LLMModel {
  provider?: "openrouter" | "codex";
  reasoning_efforts?: string[];
  default_effort?: string;
  role?: string;
  input_per_million?: number;
  output_per_million?: number;
  available?: boolean;
  unavailable_reason?: string;
  name: string;
  model_id: string;
  tier?: "cheap" | "mid" | "premium";
  note?: string;
}

export interface ModelsConfig {
  verified_at?: string;
  video: Record<string, VideoModel>;
  image: Record<string, ImageModel>;
  llm: Record<string, LLMModel>;
  default_llm_model?: string;
}
