"""Casting follows visible scene content, never an appended project style guide."""
import json

import pytest
from sqlmodel import Session, select

from app.config import settings
from app.models import Character, Project, SceneAsset
from app.services import generation_service as generation, openrouter
from test_audio_video_workflows import make_scene
from test_new_model_workflows import _scene_with_portraits, _image_bytes


@pytest.mark.parametrize("field", ["description", "image_prompt", "video_prompt"])
def test_all_scene_content_fields_can_select_cast_but_project_style_cannot(test_engine, tmp_path, field):
    with Session(test_engine) as db:
        scene = _scene_with_portraits(db, tmp_path, "happywan", "720p", mode="character")
        project = db.get(Project, scene.project_id)
        project.style = "Use Morgan's cool palette and soft film grain."
        scene.description = scene.image_prompt = scene.video_prompt = "A wide landscape."
        setattr(scene, field, "Alex stands in the landscape.")
        db.add_all([scene, project]); db.commit()
        assert generation._find_character_references(scene, db) == [str(tmp_path / "alex.jpg")]
        setattr(scene, field, "A wide landscape.")
        assert generation._find_character_references(scene, db) == []


@pytest.mark.asyncio
async def test_openrouter_request_keeps_visual_style_without_adding_its_named_portrait(test_engine, tmp_path, submitted_payloads):
    with Session(test_engine) as db:
        scene = _scene_with_portraits(db, tmp_path, "happywan", "720p", mode="character")
        project = db.get(Project, scene.project_id)
        project.style = "Use Morgan's cool palette and soft film grain."
        db.add(project); db.commit()
        report = generation.scene_generation_preflight(scene, db, phase="video")
        assert report["ready"], report["errors"]
        await generation._run_pipeline(scene, db, test_engine, phase="video")
        payload = submitted_payloads[0]
        assert "Morgan" in payload["prompt"]  # style remains available as visual treatment
        assert [_image_bytes(part) for part in payload["input_references"]] == [b"alex-portrait"]


@pytest.mark.asyncio
async def test_still_generation_uses_scene_cast_without_style_only_reference(test_engine, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "storage_dir", str(tmp_path))
    captured = {}
    async def image(prompt, model, reference_image_paths, **kwargs):
        captured.update(prompt=prompt, paths=reference_image_paths)
        return openrouter.ImageGenerationResult(b"offline generated image", None, None, {})
    monkeypatch.setattr(openrouter, "generate_image", image)
    monkeypatch.setattr(generation, "validate_media", lambda *args: None)
    with Session(test_engine) as db:
        scene = _scene_with_portraits(db, tmp_path, "happywan", "720p")
        project = db.get(Project, scene.project_id)
        project.style = "Use Morgan's cool palette and soft film grain."
        scene.image_prompt = "The performer stands still."
        scene.description = "The performer prepares to walk."
        scene.video_prompt = "Alex walks toward the camera."
        db.add_all([scene, project]); db.commit()
        await generation._generate_image(scene, db)
        assert "Morgan" in captured["prompt"]
        assert captured["paths"] == [str(tmp_path / "alex.jpg")]
        asset = db.exec(select(SceneAsset).where(SceneAsset.asset_type == "image")).one()
        assert json.loads(asset.metadata_json)["char_refs"] == 1


@pytest.mark.asyncio
async def test_happywan_song_request_does_not_upload_style_only_character(test_engine, tmp_path, fal_transport, monkeypatch):
    monkeypatch.setattr(generation, "_validate_wan_reference_image", lambda path: None)
    with Session(test_engine) as db:
        scene = make_scene(db, tmp_path, "happywan")
        scene.audio_sync_enabled = True
        project = db.get(Project, scene.project_id)
        project.style = "Use Morgan's cool palette and soft film grain."
        portrait = tmp_path / "morgan.jpg"
        portrait.write_bytes(b"not part of this scene")
        db.add(Character(project_id=project.id, name="Morgan", description="Other cast", reference_image_path=str(portrait)))
        db.add_all([scene, project]); db.commit()
        report = generation.scene_generation_preflight(scene, db, phase="video")
        assert report["ready"], report["errors"]
        await generation._run_pipeline(scene, db, test_engine, phase="video")
        _, payload = fal_transport["payloads"][0]
        assert "Morgan" in payload["prompt"]
        assert len(payload["reference_image_urls"]) == 2  # scene image and Alex portrait
        assert portrait not in fal_transport["uploads"]
