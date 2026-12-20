"""Use real scene and portrait routes with an isolated database and no network."""
import json

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlmodel import Session

from app.config import settings
from app.database import get_session
from app.models import Character, SceneAsset
from app.routers import projects, reference_generation, scenes, visual_inputs
from studio import visuals
from studio.core import Studio, StudioError
from test_visual_inputs import png_bytes, seed


@pytest.fixture
def api(test_engine, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "storage_dir", str(tmp_path))
    with Session(test_engine) as db:
        source, target, _, assets = seed(db, tmp_path)
        # Deliberately separate visible order from underlying row IDs.
        source.order = 4
        target.order = 3
        db.add_all([source, target, Character(project_id=source.project_id, name="Ava", description="Dark hair")])
        db.add(SceneAsset(scene_id=source.id, asset_type="video", file_path=assets[0].file_path, is_active=True))
        db.commit()

    def session():
        with Session(test_engine) as db:
            yield db

    app = FastAPI()
    app.dependency_overrides[get_session] = session
    app.include_router(projects.router, prefix="/api/projects")
    for router in (visual_inputs.router, reference_generation.router, scenes.router):
        app.include_router(router, prefix="/api/scenes")
    with TestClient(app) as client:
        # Starlette's TestClient may use httpx2, whereas the CLI uses httpx.
        def send(request):
            response = client.request(request.method, request.url.path, content=request.content,
                                      headers=dict(request.headers))
            return httpx.Response(response.status_code, content=response.content)

        api = Studio(transport=httpx.MockTransport(send))
        try:
            yield api
        finally:
            api.close()


def test_shared_frame_pins_active_still_and_preserves_previous_versions(api, tmp_path):
    listing = visuals.scene_assets(api, project=1, scene=4)
    assert str(tmp_path) not in json.dumps(listing)
    assert len(listing["assets"]) == 3
    assert not listing["generated_images"]
    result = visuals.set_frame(api, 1, 3, "last", source_scene=4)
    assert result["target_end_frame_url"] and result["chain_from_prev"]
    assert visuals.select_asset(api, 1, 4, asset=1)["reference_image_url"].endswith("/old.png")
    assert visuals.scene_assets(api, 1, 3)["target_end_frame_url"] == result["target_end_frame_url"]
    assert visuals.set_frame(api, 1, 3, "clear_last")["target_end_frame_url"] is None
    frame = tmp_path / "opening.png"
    frame.write_bytes(png_bytes())
    first = visuals.set_frame(api, 1, 3, "first", file=str(frame))
    assert first["reference_image_url"] and not first["chain_from_prev"]


def test_capture_and_edit_reference(api, monkeypatch):
    def capture(source, destination, crop):
        assert source.source_kind == "video_frame" and source.timestamp_seconds == 0
        assert source.source_scene_id == 1 and source.source_asset_id == 4
        with open(destination, "wb") as stream:
            stream.write(png_bytes())

    monkeypatch.setattr(visual_inputs, "create_visual_snapshot", capture)
    result = visuals.add_reference(api, 1, 3, source_scene=4, timestamp=0, asset=4, label="Station")
    reference, = result["references"]
    assert reference["label"] == "Station" and reference["usage"] == "image"
    updated = visuals.edit_reference(api, 1, 3, reference["id"], usage="both")
    assert updated["references"] == [{**reference, "usage": "both"}]


def test_portrait_snapshot_remains_when_cast_changes(api, tmp_path):
    portrait = tmp_path / "ava.png"
    portrait.write_bytes(png_bytes())
    old = visuals.upload_portrait(api, 1, 1, str(portrait))
    new = visuals.upload_portrait(api, 1, 1, str(portrait))
    assert len(visuals.portraits(api, 1, 1)["portraits"]) == 2
    reference, = visuals.add_reference(api, 1, 3, character=1, usage="video")["references"]
    assert reference["role"] == "character" and reference["source_portrait_asset_id"] == new["asset"]
    assert visuals.select_portrait(api, 1, 1, old["asset"])["reference_image_url"] == old["url"]
    assert visuals.scene_assets(api, 1, 3)["references"] == [reference]


def test_refuse_ambiguous_or_unrelated_sources(api):
    with pytest.raises(StudioError, match="exactly one"):
        visuals.add_reference(api, 1, 3, source_scene=4, character=1)
    with pytest.raises(StudioError, match="timestamp"):
        visuals.add_reference(api, 1, 3, character=1, timestamp=0)
    with pytest.raises(StudioError, match="chained"):
        visuals.set_frame(api, 1, 4, "last", source_scene=3)
    with pytest.raises(StudioError, match="HTTP 404"):
        visuals.set_frame(api, 1, 3, "first", source_scene=4, asset=3)
    with pytest.raises(StudioError, match="without specifying a source"):
        visuals.set_frame(api, 1, 3, "clear_last", source_scene=4)
    assert visuals.scene_assets(api, 1, 3)["references"] == []
