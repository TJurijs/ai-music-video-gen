import json
from pathlib import Path

import pytest
from sqlmodel import Session, select

from app.config import settings
from app.models import (
    Character, CharacterAsset, GenerationJob, Project, ProjectRepository, Scene,
    SceneAsset, ScenePromptVersion, SceneReference, Song,
)
from studio.core import StudioError
from studio.portable import _fingerprint, pack, repository_status, restore


@pytest.fixture
def package(test_engine, tmp_path, monkeypatch):
    storage = tmp_path / "storage"
    storage.mkdir()
    monkeypatch.setattr(settings, "storage_dir", str(storage))
    still = storage / "still.png"
    audio = storage / "song.mp3"
    still.write_bytes(b"test pixels")
    audio.write_bytes(b"test audio")
    with Session(test_engine) as db:
        db.add(Project(id=81, name="Test song"))
        db.add(Song(project_id=81, file_path=str(audio), title="My song", status="ready", duration=10))
        db.add(Character(id=13, project_id=81, name="A", description="Performer", reference_image_path=str(still)))
        for i in [31, 32]:
            db.add(CharacterAsset(id=i, character_id=13, is_active=i == 31, file_path=str(still)))
        db.add(Scene(id=94, order=1, project_id=81, audio_start=0, audio_end=5,
                     video_path="exclude-video.mp4", status="done", extracted_last_frame_path=str(still),
                     reference_image_path=str(still), target_end_frame_source_scene_id=95,
                     target_end_frame_path=str(still), openrouter_job_id="exclude-job",
                     kling_elements_json=json.dumps([{"character_id": 13, "frontal_asset_id": 31,
                                                      "reference_asset_ids": [32]}])))
        db.add(Scene(id=95, order=2, project_id=81, audio_start=5, audio_end=10, chain_from_prev=True))
        db.add(SceneAsset(scene_id=94, file_path="exclude-video.mp4", asset_type="video"))
        db.add(SceneAsset(id=42, scene_id=94, file_path=str(still), asset_type="image", metadata_json="exclude-private"))
        db.add(SceneReference(scene_id=95, label="A", source_kind="scene_image", source_scene_id=94,
                              source_asset_id=42, source_character_id=13, file_path=str(still)))
        db.add(ScenePromptVersion(scene_id=95, text="Second shot", source="manual", prompt_type="video"))
        db.add(GenerationJob(project_id=81, job_type="video", provider="local", request_json="exclude-secret"))
        db.commit()
    folder = tmp_path / "bundle"
    pack(test_engine, 81, folder)
    return folder


def test_rebase_and_round_trip(test_engine, package, tmp_path):
    text = (package / "project.json").read_text()
    assert "exclude-" not in text and "still.png" not in text
    assert len(list((package / "media").iterdir())) == 2
    new = restore(test_engine, package)["project"]
    assert new != 81
    with Session(test_engine) as db:
        first, second = db.exec(select(Scene).where(Scene.project_id == new).order_by(Scene.order)).all()
        assert first.status == "image_ready" and not first.video_path and not first.openrouter_job_id
        assert first.target_end_frame_source_scene_id == second.id and second.chain_from_prev
        assert first.assets[0].file_path == first.reference_image_path
        assert Path(first.extracted_last_frame_path).read_bytes() == b"test pixels"
        assert second.visual_references[0].source_asset_id == first.assets[0].id
        assert second.visual_references[0].file_path != first.reference_image_path
        assert second.prompt_versions[0].text == "Second shot"
        binding = json.loads(first.kling_elements_json)[0]
        assert binding["character_id"] != 13
        assert db.get(CharacterAsset, binding["frontal_asset_id"]).character_id == binding["character_id"]
        assert not db.get(Project, new).jobs
        db.add(ProjectRepository(project_id=new, repository="owner/repo", revision="123",
                                 fingerprint=_fingerprint(json.loads(text))))
        db.commit()
        assert repository_status(db, new)["state"] == "synced"
        pack(test_engine, new, tmp_path / "second")
        assert text == (tmp_path / "second/project.json").read_text()
        second.video_prompt = "Different action"
        db.commit()
        assert repository_status(db, new)["state"] == "changed"


@pytest.mark.parametrize("damage", ["path", "bytes", "extra", "missing"])
def test_failed_restore_is_atomic(test_engine, package, damage):
    manifest = package / "project.json"
    data = json.loads(manifest.read_text())
    path = package / "media" / data["characters"][0]["reference_image_path"]
    if damage == "path":
        data["characters"][0]["reference_image_path"] = "../secret.png"
    elif damage == "bytes":
        path.write_bytes(b"wrong pixels")
    elif damage == "extra":
        data["scenes"][0]["video_path"] = "/outside"
    else:
        path.unlink()
    manifest.write_text(json.dumps(data))
    with pytest.raises(StudioError):
        restore(test_engine, package)
    with Session(test_engine) as db:
        assert db.exec(select(Project.id)).all() == [81]
    assert not [file for file in Path(settings.storage_dir).glob("*/*/*") if file.is_file()]
