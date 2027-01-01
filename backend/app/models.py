from sqlmodel import SQLModel, Field, Relationship
from sqlalchemy import Index, text
from typing import Optional, List
from datetime import datetime


class Project(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    plan_version_root_id: Optional[int] = None
    plan_version_name: Optional[str] = None
    name: str
    description: Optional[str] = None
    style: Optional[str] = None
    aspect_ratio: str = Field(default="16:9")
    # Persisted narrative seed. Set by auto-plan (the user's textarea), reused
    # by AI Expand so per-scene prompts respect the same story direction the
    # original plan was anchored to. Survives refreshes / re-opens.
    story_seed: Optional[str] = None
    target_scene_duration: Optional[int] = None
    scene_length_mode: str = "adaptive"
    scene_timing_plan_json: Optional[str] = None
    scene_plan_token: Optional[str] = None
    scene_plan_claim: Optional[str] = None
    default_image_model: str = "nano-banana-3"
    default_video_model: str = "happywan"
    default_video_resolution: str = "720p"
    created_at: datetime = Field(default_factory=datetime.utcnow)
    updated_at: datetime = Field(default_factory=datetime.utcnow)

    songs: List["Song"] = Relationship(
        back_populates="project",
        sa_relationship_kwargs={"cascade": "all, delete-orphan"},
    )
    scenes: List["Scene"] = Relationship(
        back_populates="project",
        sa_relationship_kwargs={"cascade": "all, delete-orphan"},
    )
    characters: List["Character"] = Relationship(
        back_populates="project",
        sa_relationship_kwargs={"cascade": "all, delete-orphan"},
    )
    jobs: List["GenerationJob"] = Relationship(
        back_populates="project",
        sa_relationship_kwargs={"cascade": "all, delete-orphan"},
    )


class ProjectRepository(SQLModel, table=True):
    """Local receipt for a verified project snapshot. Never includes Git credentials."""
    project_id: int = Field(primary_key=True, foreign_key="project.id", ondelete="CASCADE")
    repository: str
    revision: str
    fingerprint: str


class SunoVersion(SQLModel, table=True):
    """Local songwriting history is independent of every project's audio."""
    id: Optional[int] = Field(default=None, primary_key=True)
    base: Optional[int] = Field(default=None, foreign_key="sunoversion.id")
    note: str = ""
    draft_json: str
    created_at: datetime = Field(default_factory=datetime.utcnow)


class SunoRun(SQLModel, table=True):
    """One idempotent submission of an immutable song version."""
    request_id: str = Field(primary_key=True)
    version_id: int = Field(foreign_key="sunoversion.id", index=True)
    workspace_id: Optional[str] = None
    created_at: datetime = Field(default_factory=datetime.utcnow)
    first: Optional[str] = None
    second: Optional[str] = None
    kept_first: bool = False
    kept_second: bool = False


class Song(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    project_id: int = Field(foreign_key="project.id", index=True)
    title: str
    artist: Optional[str] = None
    # Keep historical sources readable. New songs are uploaded.
    source: str = Field(default="upload")
    file_path: Optional[str] = None
    duration: Optional[float] = None
    bpm: Optional[float] = None
    key: Optional[str] = None
    lyrics: Optional[str] = None
    # JSON string: [{word, start, end, confidence}]
    transcription_json: Optional[str] = None
    # JSON string: [float, ...]  beat timestamps in seconds
    beats_json: Optional[str] = None
    # JSON string: [{start, end, label}]  musical sections
    sections_json: Optional[str] = None
    # JSON string: {theme, narrative, mood, visual_world, characters_in_lyrics, suggested_visual_style}
    theme_analysis: Optional[str] = None
    # status: "pending" | "analyzing" | "ready" | "error"
    status: str = Field(default="pending")
    error_message: Optional[str] = None
    created_at: datetime = Field(default_factory=datetime.utcnow)

    project: Optional[Project] = Relationship(back_populates="songs")


class Character(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    project_id: int = Field(foreign_key="project.id", index=True)
    name: str
    description: str
    reference_image_path: Optional[str] = None  # active portrait — pointer into CharacterAsset
    lora_url: Optional[str] = None
    trigger_word: Optional[str] = None
    # portrait_status: "idle" | "generating" | "done" | "error"
    portrait_status: str = Field(default="idle")
    portrait_error: Optional[str] = None
    portrait_model: Optional[str] = None  # last model used
    created_at: datetime = Field(default_factory=datetime.utcnow)

    project: Optional[Project] = Relationship(back_populates="characters")
    portraits: List["CharacterAsset"] = Relationship(
        back_populates="character",
        sa_relationship_kwargs={"cascade": "all, delete-orphan"},
    )


class CharacterAsset(SQLModel, table=True):
    """Versioned portrait history for a character. Multiple may exist; one
    has is_active=True and is what scene image generation uses as the
    reference portrait."""
    id: Optional[int] = Field(default=None, primary_key=True)
    character_id: int = Field(foreign_key="character.id", index=True)
    file_path: str
    model_used: Optional[str] = None  # e.g. "nano-banana-3" or "uploaded"
    cost_usd: float = Field(default=0.0)
    is_active: bool = Field(default=True, index=True)
    # Snapshot of `Character.description` at the moment this portrait was
    # generated/uploaded. Activating the asset also restores this onto the
    # parent character — so a "Blindfolded" portrait variant carries a
    # blindfold-aware description, switching back to a plain portrait restores
    # the plain description, and every scene's image_prompt stays consistent
    # with whichever portrait is currently active.
    description: Optional[str] = None
    created_at: datetime = Field(default_factory=datetime.utcnow)

    character: Optional[Character] = Relationship(back_populates="portraits")


class Scene(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    project_id: int = Field(foreign_key="project.id", index=True)
    order: int
    audio_start: float
    audio_end: float
    lyrics_segment: Optional[str] = None
    description: Optional[str] = None
    video_prompt: Optional[str] = None
    image_prompt: Optional[str] = None
    reference_image_path: Optional[str] = None
    video_path: Optional[str] = None
    video_model: str = Field(default="happywan")
    image_model: str = Field(default="nano-banana-3")
    image_model_override: bool = False
    video_model_override: bool = False
    resolution: str = Field(default="720p")  # 720p / 1080p / 4K — must be supported by chosen video_model
    align_to_beats: bool = Field(default=True)
    prompts_expanded: bool = Field(default=False)  # True once a prompt has been generated (planner or wand)

    # Audio-reference video generation through a model-specific fal route.
    # Seedance uses reference images plus a song slice and skips exact frame
    # anchors; Wan uses its image-to-video route with the still/chained frame
    # plus the song slice. Preflight is authoritative for route constraints.
    # No effect on models without `supports_audio_input`.
    audio_sync_enabled: bool = Field(default=False)
    target_end_frame_path: Optional[str] = None
    target_end_frame_source_scene_id: Optional[int] = None

    # OpenRouter exposes exact frame conditioning and character-reference
    # conditioning as separate modes. If both payload fields are sent,
    # frame_images wins and input_references is ignored. Persist the user's
    # choice so refs-capable models (Seedance/Wan) can genuinely use either.
    # Values: "frame" | "character".
    video_reference_mode: str = Field(default="frame")
    # Explicit image-based fal Kling Elements; selected portrait versions stay
    # pinned when the character's active portrait changes.
    kling_elements_json: Optional[str] = None

    # Scene chaining (opt-in, off by default).
    # When `chain_from_prev` is True, this scene's video generation uses the
    # PREVIOUS scene's extracted last frame as its first_frame_path instead
    # of its own planned reference still. The previous scene must already
    # have a rendered video. A provider can still change brightness or framing.
    chain_from_prev: bool = Field(default=False)
    # Populated automatically after every successful video gen — the path
    # to the JPG extracted from the last frame on the song timeline. Used
    # by the NEXT scene's video gen when its chain_from_prev is True.
    extracted_last_frame_path: Optional[str] = None
    # status: "pending" | "generating_image" | "image_ready" | "generating_video" | "done" | "error" | "cancelled"
    status: str = Field(default="pending")
    error_message: Optional[str] = None
    openrouter_job_id: Optional[str] = None
    cancel_requested: bool = Field(default=False)
    # Atomic admission token for one scene pipeline at a time. The API sets
    # this with a conditional UPDATE before scheduling any paid work, and the
    # pipeline clears it in a finally block.
    generation_run_id: Optional[str] = Field(default=None, index=True)
    generation_phase: Optional[str] = None
    generation_requested_at: Optional[datetime] = None
    created_at: datetime = Field(default_factory=datetime.utcnow)

    project: Optional[Project] = Relationship(back_populates="scenes")
    assets: List["SceneAsset"] = Relationship(
        back_populates="scene",
        sa_relationship_kwargs={"cascade": "all, delete-orphan"},
    )
    prompt_versions: List["ScenePromptVersion"] = Relationship(
        back_populates="scene",
        sa_relationship_kwargs={"cascade": "all, delete-orphan"},
    )
    visual_references: List["SceneReference"] = Relationship(
        back_populates="scene",
        sa_relationship_kwargs={"cascade": "all, delete-orphan"},
    )
    jobs: List["GenerationJob"] = Relationship(
        back_populates="scene",
        sa_relationship_kwargs={"passive_deletes": True},
    )


class SceneAsset(SQLModel, table=True):
    """One generated asset (image or video) for a scene.

    Multiple assets per scene can exist; one per asset_type carries
    is_active=True and is what the next pipeline step consumes. Files on
    disk are named with asset_id so regenerations don't clobber.
    """
    id: Optional[int] = Field(default=None, primary_key=True)
    scene_id: int = Field(foreign_key="scene.id", index=True)
    asset_type: str  # "image" | "video"
    file_path: str
    model_used: Optional[str] = None
    cost_usd: float = Field(default=0.0)
    cost_detail: Optional[str] = None
    metadata_json: Optional[str] = None  # JSON: resolution, duration, prompt, refs
    is_active: bool = Field(default=True, index=True)
    created_at: datetime = Field(default_factory=datetime.utcnow)

    scene: Optional["Scene"] = Relationship(back_populates="assets")


class SceneReference(SQLModel, table=True):
    """A pinned image input, independent of its source's active version.

    Provenance IDs deliberately are not foreign keys: deleting the original
    scene or portrait must not invalidate another scene's saved snapshot.
    """
    id: Optional[int] = Field(default=None, primary_key=True)
    scene_id: int = Field(foreign_key="scene.id", index=True)
    role: str = "location"
    usage: str = "image"
    label: str
    view: str = "front"
    file_path: str
    source_kind: str
    source_scene_id: Optional[int] = None
    source_asset_id: Optional[int] = None
    source_character_id: Optional[int] = None
    source_portrait_asset_id: Optional[int] = None
    source_generation_job_id: Optional[int] = None
    timestamp_seconds: Optional[float] = None
    crop_json: Optional[str] = None
    created_at: datetime = Field(default_factory=datetime.utcnow)

    scene: Optional["Scene"] = Relationship(back_populates="visual_references")


class ScenePromptVersion(SQLModel, table=True):
    """Versioned history of a scene's image_prompt or video_prompt.

    Every time a prompt changes (auto-plan generates one, AI Expand rewrites,
    Soften rewrites for content-policy reasons, or the user manually edits),
    a new row is written and marked active. Mirrors how SceneAsset tracks
    image/video versions.
    """
    id: Optional[int] = Field(default=None, primary_key=True)
    scene_id: int = Field(foreign_key="scene.id", index=True)
    prompt_type: str  # "image" | "video"
    text: str
    source: str  # "plan" | "expand" | "soften" | "manual"
    cost_usd: float = Field(default=0.0)
    is_active: bool = Field(default=True, index=True)
    created_at: datetime = Field(default_factory=datetime.utcnow)

    scene: Optional["Scene"] = Relationship(back_populates="prompt_versions")


class PlaylistLibrary(SQLModel, table=True):
    """Last successful owner-only scan. No access tokens or raw post bodies."""
    channel_id: str = Field(primary_key=True)
    playlist_id: str
    title: str
    items: str
    history: str
    skipped: int = 0
    updated_at: datetime = Field(default_factory=datetime.utcnow)
    storage_project: Optional[int] = Field(default=None, foreign_key="project.id", ondelete="SET NULL")


class PlaylistDecision(SQLModel, table=True):
    """The user's decisions survive scans and are scoped to a channel and destination."""
    channel_id: str = Field(primary_key=True)
    video_id: str = Field(primary_key=True)
    account_id: str = Field(primary_key=True)
    slot: str = Field(primary_key=True)
    value: str


class YouTubeUpload(SQLModel, table=True):
    """One upload per export. OAuth credentials never enter the project database."""
    assembly_id: int = Field(primary_key=True, foreign_key="generationjob.id", ondelete="CASCADE")
    channel_id: str
    title: Optional[str] = None  # Older upload receipts only recorded the ID.
    status: str
    progress: int = 0
    privacy: str
    video_id: Optional[str] = None
    message: Optional[str] = None
    thumbnail_error: Optional[str] = None
    failed_thumbnail_hash: Optional[str] = None


class YouTubeShort(SQLModel, table=True):
    """Local preview or upload of a specific excerpt. The parent stays published."""
    __table_args__ = (
        Index("uq_short_busy", "assembly_id", unique=True,
              sqlite_where=text("status IN ('rendering', 'running')")),
        Index("uq_short_published_cut", "assembly_id", "start_ms", "end_ms", unique=True,
              sqlite_where=text("status = 'running' OR video_id IS NOT NULL")),
    )
    id: str = Field(primary_key=True)
    assembly_id: int = Field(foreign_key="generationjob.id", ondelete="CASCADE", index=True)
    source_video_id: str
    channel_id: str
    start_ms: int
    end_ms: int
    focus: int
    aspect_ratio: Optional[str] = "9:16"  # NULL on previews from before framing options.
    fit: Optional[bool] = False  # Keep the entire picture over a blurred background.
    imported: Optional[bool] = None  # Standalone MP4, with no known offset in the full video.
    removed_video_id: Optional[str] = None  # Archived receipt, never an active upload or draft.
    status: str = "rendering"
    title: str = ""
    progress: int = 0
    privacy: str = "public"
    video_id: Optional[str] = None
    message: Optional[str] = None
    thumbnail_error: Optional[str] = None
    failed_thumbnail_hash: Optional[str] = None
    checksum: Optional[str] = None
    created_at: datetime = Field(default_factory=datetime.utcnow)


class YouTubeThumbnailLimit(SQLModel, table=True):
    """Last retry guidance shared by a channel's Shorts and full videos."""
    channel_id: str = Field(primary_key=True)
    retry_at: float  # UTC epoch seconds
    source: str  # retry_after, estimate, legacy or daily_quota


class PendingShortThumbnail(SQLModel, table=True):
    """Keep the chosen image only until YouTube has processed the uploaded Short."""
    short_id: str = Field(primary_key=True, foreign_key="youtubeshort.id", ondelete="CASCADE")
    channel_id: str
    video_id: str
    mime: str
    image: bytes
    attempts: int = 0
    check_after: float = 0


class SocialVideo(SQLModel, table=True):
    """Local preview shared between Instagram and TikTok."""
    __table_args__ = (Index("uq_social_source", "assembly_id", "source", unique=True),)
    id: str = Field(primary_key=True)
    assembly_id: int = Field(foreign_key="generationjob.id", ondelete="CASCADE")
    source: str  # full or the saved Short id
    status: str = "rendering"
    duration_ms: int = 0
    size: int = 0
    # Older, padded full previews have no dimensions and need rebuilding.
    width: Optional[int] = None
    height: Optional[int] = None
    checksum: Optional[str] = None
    message: Optional[str] = None


class SocialPost(SQLModel, table=True):
    __table_args__ = (
        Index("uq_social_active_delivery", "video_id", "platform", "account_id", unique=True,
              sqlite_where=text("status NOT IN ('failed', 'removed')")),
    )
    id: str = Field(primary_key=True)
    video_id: str = Field(foreign_key="socialvideo.id", ondelete="CASCADE", index=True)
    platform: str
    account_id: str
    username: str
    caption: str
    # Older TikTok receipts have no saved audience. Check the original post
    # before offering its URL to a teaser on this account.
    linkable: Optional[bool] = None
    status: str = "uploading"
    remote_id: Optional[str] = None
    url: Optional[str] = None
    message: Optional[str] = None
    created_at: datetime = Field(default_factory=datetime.utcnow)


class GenerationJob(SQLModel, table=True):
    @classmethod
    def billable(cls):
        # A local failure before provider submission carries no charge.
        return (cls.status == "completed") | (cls.external_id != "")

    id: Optional[int] = Field(default=None, primary_key=True)
    project_id: int = Field(foreign_key="project.id", index=True)
    scene_id: Optional[int] = Field(
        default=None,
        foreign_key="scene.id",
        ondelete="SET NULL",
        index=True,
    )
    # job_type: "image" | "video" | "music" | "transcription" | "llm_plan"
    #         | "llm_expand" | "assembly"
    job_type: str
    # Historical job providers are kept for cost reporting.
    provider: str = Field(default="openrouter")
    external_id: Optional[str] = None
    # Immutable provider request/submission snapshot used to reconcile jobs
    # after a backend restart without paying for a duplicate submission.
    request_json: Optional[str] = None
    # status: "pending" | "running" | "completed" | "failed" | "cancelled"
    status: str = Field(default="pending")
    result_url: Optional[str] = None
    result_path: Optional[str] = None
    error: Optional[str] = None
    # Estimated billable cost in USD. The cost endpoint counts completed jobs
    # plus provider-submitted jobs with an external handle.
    cost_usd: float = Field(default=0.0)
    # Free-form details: "{model} × {duration}s" or similar
    cost_detail: Optional[str] = None
    created_at: datetime = Field(default_factory=datetime.utcnow)
    completed_at: Optional[datetime] = None

    project: Optional[Project] = Relationship(back_populates="jobs")
    scene: Optional[Scene] = Relationship(back_populates="jobs")
