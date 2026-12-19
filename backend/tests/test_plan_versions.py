from pathlib import Path

from sqlmodel import Session

from app.config import settings
from app.models import Project, Scene, Song
from app.routers.projects import PlanVersionCreate, create_plan_version, list_plan_versions, list_projects


def test_versions_get_independent_scene_and_song_storage(test_engine, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "storage_dir", str(tmp_path))
    audio = tmp_path / "source.wav"
    audio.write_bytes(b"song")
    still = tmp_path / "source.png"
    still.write_bytes(b"frame")
    with Session(test_engine) as db:
        original = Project(name="Metro")
        db.add(original); db.flush()
        original_id = original.id
        db.add(Song(project_id=original_id, title="Track", status="ready", file_path=str(audio)))
        db.add(Scene(project_id=original_id, order=1, audio_start=0, audio_end=8, status="done",
                     reference_image_path=str(still), video_path="saved.mp4", video_prompt="Locked wide shot"))
        db.commit()
        alternate = create_plan_version(original_id, PlanVersionCreate(name="V2"), db)
        assert [p["id"] for p in list_projects(db)] == [original_id]
        assert [v["name"] for v in list_plan_versions(alternate.id, db)] == ["V1 · Original", "V2"]
        [scene] = alternate.scenes
        assert scene.video_prompt == "Locked wide shot" and scene.status == "image_ready"
        assert scene.video_path is None and original.scenes[0].video_path == "saved.mp4"
        assert scene.reference_image_path != str(still)
        assert Path(scene.reference_image_path).read_bytes() == b"frame"
        assert Path(alternate.songs[0].file_path).read_bytes() == b"song"
        assert alternate.songs[0].file_path != str(audio)
