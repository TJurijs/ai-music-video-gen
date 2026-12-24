"""Immutable visual-input snapshots from saved images, portraits and videos."""
from __future__ import annotations

import json
import math
import os
import subprocess
from dataclasses import dataclass
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlmodel import Session, select

from app.models import Character, CharacterAsset, GenerationJob, Scene, SceneAsset, SceneReference
from app.services.media_files import MediaValidationError, storage_path_is_safe, validate_media
from app.services.urls import to_storage_url

MAX_SCENE_REFERENCES = 32


class NormalizedCrop(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    x: float = Field(ge=0, lt=1)
    y: float = Field(ge=0, lt=1)
    width: float = Field(gt=0, le=1)
    height: float = Field(gt=0, le=1)

    @model_validator(mode="after")
    def within_image(self):
        if self.x + self.width > 1.000001 or self.y + self.height > 1.000001:
            raise ValueError("The crop must stay inside the image.")
        return self


class VisualInputOptions(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    purpose: Literal["reference", "first_frame", "last_frame"] = "reference"
    role: Literal["location", "character"] = "location"
    usage: Literal["image", "video", "both"] = "image"
    label: str = Field(default="", max_length=100)
    view: Literal["front", "additional"] = "front"
    crop: NormalizedCrop | None = None

    @model_validator(mode="after")
    def meaningful_view(self):
        self.label = self.label.strip()
        if self.view == "additional" and (self.role != "character" or not self.label):
            raise ValueError("An additional character view needs the same character label as its front view.")
        return self


class VisualInputRequest(VisualInputOptions):
    source_kind: Literal["scene_image", "scene_end", "video_frame", "portrait", "generated_image"]
    source_generation_job_id: int | None = Field(default=None, gt=0)
    source_scene_id: int | None = Field(default=None, gt=0)
    source_asset_id: int | None = Field(default=None, gt=0)
    source_character_id: int | None = Field(default=None, gt=0)
    portrait_asset_id: int | None = Field(default=None, gt=0)
    timestamp_seconds: float | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def complete_source(self):
        if self.source_kind == "generated_image":
            if not self.source_generation_job_id:
                raise ValueError("Choose a saved AI image.")
            if any((self.source_scene_id, self.source_asset_id, self.source_character_id, self.portrait_asset_id)) or self.timestamp_seconds is not None:
                raise ValueError("An AI image cannot also select another source.")
            return self
        if self.source_generation_job_id:
            raise ValueError("Only an AI image can select a generation job.")
        if self.source_kind == "portrait":
            if not (self.source_character_id or self.portrait_asset_id):
                raise ValueError("Choose a character portrait.")
            if self.source_scene_id or self.source_asset_id or self.timestamp_seconds is not None:
                raise ValueError("A portrait cannot also select a scene or video timestamp.")
        else:
            if not (self.source_scene_id or self.source_asset_id):
                raise ValueError("Choose a source scene or saved scene version.")
            if self.source_character_id or self.portrait_asset_id:
                raise ValueError("Scene sources cannot also select a character portrait.")
            if self.source_kind == "video_frame" and self.timestamp_seconds is None:
                raise ValueError("Choose a time in the source video.")
            if self.source_kind == "scene_end" and (not self.source_scene_id or self.source_asset_id):
                raise ValueError("Choose the scene with the saved ending target.")
            if self.source_kind != "video_frame" and self.timestamp_seconds is not None:
                raise ValueError("A scene image cannot select a video timestamp.")
        return self


@dataclass(frozen=True)
class VisualSource:
    file_path: str
    source_kind: str
    label: str
    source_scene_id: int | None = None
    source_asset_id: int | None = None
    source_character_id: int | None = None
    source_portrait_asset_id: int | None = None
    source_generation_job_id: int | None = None
    timestamp_seconds: float | None = None

    def provenance(self) -> dict:
        return {key: value for key, value in self.__dict__.items() if key not in ("file_path", "label")}


def resolve_visual_source(db: Session, target: Scene, request: VisualInputRequest) -> VisualSource:
    """Resolve a server-owned path; never accept a URL or filesystem path."""
    if request.source_kind == "generated_image":
        job = db.get(GenerationJob, request.source_generation_job_id)
        try:
            snapshot = json.loads(job.request_json or "{}") if job else {}
        except (ValueError, TypeError):
            snapshot = {}
        if not job or job.project_id != target.project_id or job.job_type != "image" or snapshot.get("route") != "reference-image" or job.status != "completed":
            raise HTTPException(404, "Choose a completed AI reference image from this project.")
        source = VisualSource(file_path=job.result_path or "", source_kind="generated_image",
                              label=snapshot.get("label") or "AI image", source_generation_job_id=job.id)
    elif request.source_kind == "scene_end":
        scene = db.get(Scene, request.source_scene_id)
        if not scene or scene.project_id != target.project_id:
            raise HTTPException(404, "The ending must belong to this project.")
        source = VisualSource(file_path=scene.target_end_frame_path or "", source_kind="scene_end",
                              label=f"Scene {scene.order} · last frame", source_scene_id=scene.id)
    elif request.source_kind == "portrait":
        portrait = db.get(CharacterAsset, request.portrait_asset_id) if request.portrait_asset_id else None
        if request.portrait_asset_id and not portrait:
            raise HTTPException(404, "The selected portrait version no longer exists.")
        character_id = request.source_character_id or (portrait.character_id if portrait else None)
        character = db.get(Character, character_id)
        if not character or character.project_id != target.project_id or (portrait and portrait.character_id != character.id):
            raise HTTPException(404, "The portrait must belong to a character in this project.")
        if portrait is None:
            portrait = db.exec(select(CharacterAsset).where(
                CharacterAsset.character_id == character.id, CharacterAsset.is_active == True,
            )).first()
        path = portrait.file_path if portrait else character.reference_image_path
        source = VisualSource(
            file_path=path or "", source_kind="portrait", label=character.name,
            source_character_id=character.id, source_portrait_asset_id=portrait.id if portrait else None,
        )
    else:
        asset = db.get(SceneAsset, request.source_asset_id) if request.source_asset_id else None
        if request.source_asset_id and not asset:
            raise HTTPException(404, "The selected scene version no longer exists.")
        source_scene_id = request.source_scene_id or (asset.scene_id if asset else None)
        scene = db.get(Scene, source_scene_id)
        if not scene or scene.project_id != target.project_id or (asset and asset.scene_id != scene.id):
            raise HTTPException(404, "The source scene must belong to this project.")
        asset_type = "video" if request.source_kind == "video_frame" else "image"
        if asset is None:
            asset = db.exec(select(SceneAsset).where(
                SceneAsset.scene_id == scene.id, SceneAsset.asset_type == asset_type, SceneAsset.is_active == True,
            )).first()
        if asset and asset.asset_type != asset_type:
            raise HTTPException(400, f"Choose a saved {asset_type} version for this source.")
        path = asset.file_path if asset else (scene.video_path if asset_type == "video" else scene.reference_image_path)
        suffix = f" · {request.timestamp_seconds:.2f}s" if request.source_kind == "video_frame" else ""
        source = VisualSource(
            file_path=path or "", source_kind=request.source_kind, label=f"Scene {scene.order}{suffix}",
            source_scene_id=scene.id, source_asset_id=asset.id if asset else None,
            timestamp_seconds=request.timestamp_seconds,
        )
    if not source.file_path or not storage_path_is_safe(source.file_path) or not os.path.isfile(source.file_path):
        raise HTTPException(400, "The source image or video is missing from app storage. Choose another version.")
    return source


def create_visual_snapshot(source: VisualSource, destination: str, crop: NormalizedCrop | None = None) -> None:
    """Decode exactly the selected visual into a fresh PNG, optionally cropping."""
    if not storage_path_is_safe(source.file_path) or not storage_path_is_safe(destination) or not os.path.isfile(source.file_path):
        raise MediaValidationError("The selected source is missing or outside app storage.")
    metadata = validate_media(source.file_path, "video" if source.source_kind == "video_frame" else "image")
    if source.source_kind == "video_frame":
        duration = float((metadata.get("format") or {}).get("duration") or 0)
        timestamp = source.timestamp_seconds
        if timestamp is None or not math.isfinite(timestamp) or timestamp < 0 or not math.isfinite(duration) or timestamp >= duration:
            raise MediaValidationError(f"Choose a frame between 0 and {duration:.3f} seconds (before the video ends).")
    streams = [stream for stream in metadata.get("streams", []) if stream.get("codec_type") == "video"]
    if crop:
        stream = streams[0]
        width, height = int(stream.get("width") or 0), int(stream.get("height") or 0)
        if round(width * crop.width) < 2 or round(height * crop.height) < 2:
            raise MediaValidationError("The crop is too small. Select at least 2 × 2 pixels.")
    command = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin"]
    if source.source_kind == "video_frame":
        command += ["-ss", f"{source.timestamp_seconds:.6f}"]
    command += ["-i", source.file_path, "-map", "0:v:0", "-an", "-frames:v", "1"]
    if crop:
        command += ["-vf", f"crop=w=iw*{crop.width}:h=ih*{crop.height}:x=iw*{crop.x}:y=ih*{crop.y}:exact=1"]
    command += ["-update", "1", "-y", destination]
    try:
        result = subprocess.run(command, capture_output=True, timeout=60)
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        raise MediaValidationError("Could not capture this image. Check that ffmpeg is installed and try another frame.") from exc
    if result.returncode or not os.path.isfile(destination):
        raise MediaValidationError("Could not capture the selected image. Choose an earlier video frame or another source.")
    validate_media(destination, "image")


def visual_reference_to_dict(reference: SceneReference) -> dict:
    result = reference.model_dump(exclude={"file_path", "crop_json"})
    result["url"] = to_storage_url(reference.file_path) if storage_path_is_safe(reference.file_path) else None
    result["crop"] = json.loads(reference.crop_json) if reference.crop_json else None
    return result
