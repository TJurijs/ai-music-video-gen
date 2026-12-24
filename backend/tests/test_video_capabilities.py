"""Offline checks for the UI contract and prevention of silently dropped inputs."""
import pytest
from sqlmodel import Session

from app.config import VIDEO_MODELS, settings
from app.models import Character, Project
from app.services import generation_service as generation
from app.services.video_capabilities import video_capability_routes
from test_audio_video_workflows import make_scene


def route(key, mode):
    return next(item for item in video_capability_routes(VIDEO_MODELS[key]) if item["mode"] == mode)


@pytest.mark.parametrize("key", ["happywan", "happywan-prime"])
def test_happywan_same_model_has_distinct_connected_input_combinations(key):
    frame, character, audio = (route(key, mode) for mode in ("frame", "character", "audio"))
    assert frame["provider"] == character["provider"] == "openrouter"
    assert frame["firstFrame"] and frame["lastFrame"] and not frame["characterReferences"]
    assert character["characterReferences"] and not character["firstFrame"] and not character["lastFrame"]
    assert character["maxReferenceImages"] == 50
    assert audio["provider"] == "fal" and audio["audioReference"]
    assert audio["imageReferences"] and audio["characterReferences"] and not audio["firstFrame"]
    assert audio["maxReferenceImages"] == 50 and audio["maxAudioReferences"] == 1
    assert frame["durations"] == audio["durations"] == list(range(2, 46))


@pytest.mark.parametrize("key,has_end_frame", [
    ("ltx-2.5-fast", False), ("ltx-2.5-pro", False),
    ("h3-max-director", True), ("h3-max-turbo", True), ("h3-max", True),
])
def test_frame_audio_routes_advertise_supported_frames_without_separate_portraits(key, has_end_frame):
    audio = route(key, "audio")
    assert audio["firstFrame"] and audio["audioReference"]
    assert not audio["imageReferences"] and not audio["characterReferences"]
    assert audio["lastFrame"] is has_end_frame
    assert audio["maxReferenceImages"] == 0
    if key == "ltx-2.5-fast":
        assert [item["mode"] for item in video_capability_routes(VIDEO_MODELS[key])] == ["audio"]
        assert audio["resolutions"] == ["1080p"]


def test_ltx_pro_separates_song_performance_from_frame_animation():
    frame, audio = video_capability_routes(VIDEO_MODELS["ltx-2.5-pro"])
    assert frame["provider"] == audio["provider"] == "fal"
    assert frame["mode"] == "frame" and frame["firstFrame"] and frame["lastFrame"]
    assert not frame["audioReference"] and frame["durations"] == [6, 8, 10]
    assert frame["resolutions"] == ["720p", "1080p"]
    assert audio["mode"] == "audio" and audio["audioRole"] == "drive"
    assert audio["firstFrame"] and audio["audioReference"] and not audio["lastFrame"]
    assert not audio["imageReferences"] and not audio["characterReferences"]
    assert audio["durations"] == list(range(2, 11))
    assert audio["resolutions"] == ["1080p"] and audio["aspects"] == ["16:9", "9:16"]


def test_only_implemented_end_frame_connection_is_advertised():
    connected = {
        (key, item["provider"], item["mode"]) for key, cfg in VIDEO_MODELS.items()
        for item in video_capability_routes(cfg) if item["lastFrame"]
    }
    assert connected == {
        ("happywan-prime", "openrouter", "frame"),
        ("grok-imagine-video-1.5", "openrouter", "frame"),
        ("h3-max", "fal", "audio"),
        ("kling-o3-standard-fal", "fal", "frame"),
        ("happywan", "openrouter", "frame"),
        ("seedance-2.6", "openrouter", "frame"),
        ("h3-max-director", "fal", "audio"),
        ("h3-max-turbo", "fal", "audio"),
        ("kling-o3-pro-fal", "fal", "frame"),
        ("kling-v4-fal", "fal", "frame"),
        ("ltx-2.5-pro", "fal", "frame"),
    }
    assert not any(item["mode"] == "audio" for item in video_capability_routes(VIDEO_MODELS["seedance-2.6"]))


@pytest.mark.asyncio
async def test_key_status_lists_only_active_providers_without_secrets(monkeypatch):
    from app.main import provider_keys

    monkeypatch.setattr(settings, "openrouter_api_key", "test")
    monkeypatch.setattr(settings, "fal_api_key", " ")
    assert await provider_keys() == {"openrouter": True, "fal": False}
    for model in VIDEO_MODELS.values():
        for item in video_capability_routes(model):
            assert item["provider"] in {"openrouter", "fal"}


@pytest.mark.asyncio
async def test_happywan_unsupported_audio_aspect_is_blocked_before_generation(test_engine, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "fal_api_key", "offline-test")
    with Session(test_engine) as db:
        scene = make_scene(db, tmp_path, "happywan")
        scene.audio_sync_enabled = True
        project = db.get(Project, scene.project_id)
        project.aspect_ratio = "9:21"
        db.add_all([scene, project]); db.commit()
        report = generation.scene_generation_preflight(scene, db, phase="video")
        assert not report["ready"]
        assert any("9:21" in error for error in report["errors"])
        with pytest.raises(RuntimeError, match="does not support project aspect 9:21"):
            await generation._run_pipeline(scene, db, test_engine, phase="video")


@pytest.mark.asyncio
@pytest.mark.parametrize("has_still", [True, False])
async def test_happywan_portrait_limit_includes_any_planned_still(test_engine, tmp_path, monkeypatch, has_still):
    monkeypatch.setattr(settings, "fal_api_key", "offline-test")
    monkeypatch.setattr(generation, "_validate_wan_reference_image", lambda path: None)

    async def forbidden(*args, **kwargs):
        pytest.fail("An excessive reference set must be rejected before any paid operation")

    monkeypatch.setattr(generation, "_generate_image", forbidden)
    monkeypatch.setattr(generation, "_generate_video_fal_reference_audio", forbidden)
    with Session(test_engine) as db:
        scene = make_scene(db, tmp_path, "happywan")
        scene.audio_sync_enabled = True
        if not has_still:
            scene.reference_image_path = None
        # The fixture already includes Alex. The 50 slots are shared with any opening still.
        names = [f"Performer{i}" for i in range(49 - int(has_still))]
        for name in names:
            image = tmp_path / f"{name}.jpg"
            image.write_bytes(name.encode())
            db.add(Character(project_id=scene.project_id, name=name, description="Cast", reference_image_path=str(image)))
        scene.video_prompt = "Alex and " + ", ".join(names) + " perform together"
        scene.image_prompt = scene.video_prompt
        db.add(scene)
        db.commit()
        report = generation.scene_generation_preflight(scene, db, phase="video")
        assert report["ready"], report["errors"]
        assert not report["will_generate_image"]
        if not has_still:
            forced = generation.scene_generation_preflight(scene, db, phase="all", force=True)
            assert any("at most 50 reference images" in error for error in forced["errors"])
        extra = tmp_path / "extra.jpg"
        extra.write_bytes(b"portrait")
        db.add(Character(project_id=scene.project_id, name="Extra", description="Cast", reference_image_path=str(extra)))
        scene.video_prompt += " and Extra"
        db.add(scene)
        db.commit()
        report = generation.scene_generation_preflight(scene, db, phase="video")
        assert not report["ready"]
        assert any("at most 50 reference images" in error for error in report["errors"])
        with pytest.raises(RuntimeError, match="at most 50 reference images"):
            await generation._run_pipeline(scene, db, test_engine, phase="video")


@pytest.mark.asyncio
async def test_catalog_serializes_connected_routes_from_app_contract(test_engine, monkeypatch):
    from app import database
    from app.main import list_models
    monkeypatch.setattr(database, "engine", test_engine)
    catalog = await list_models()
    assert set(catalog["video"]) == set(VIDEO_MODELS) == {
        "grok-imagine-video-1.5-lite", "grok-imagine-video-1.5", "happywan", "happywan-prime", "seedance-2.6",
        "kling-v4-fal", "kling-o3-standard-fal", "kling-o3-pro-fal", "ltx-2.5-fast", "ltx-2.5-pro",
        "h3-max-turbo", "h3-max", "h3-max-director",
    }
    assert Project(name="New").default_video_model == "happywan"
    assert all(item["routes"] for item in catalog["video"].values())
    for model in catalog["video"].values():
        for item in model["routes"]:
            assert item["voiceReference"] is False
            assert item["audioReference"] is (item["audioRole"] != "none")
    assert route("h3-max-turbo", "audio")["audioRole"] == "drive"
    assert route("h3-max", "audio")["audioRole"] == "drive"
    assert route("grok-imagine-video-1.5", "character")["maxReferenceImages"] == 14
    assert route("grok-imagine-video-1.5", "frame")["lastFrame"]
    assert route("happywan", "audio")["audioRole"] == "reference"
    assert route("happywan", "audio")["maxReferenceImages"] == 50
    assert route("happywan", "character")["maxReferenceImages"] == 50
    assert not route("grok-imagine-video-1.5-lite", "frame")["characterReferences"]
    wan = catalog["video"]["happywan"]
    assert {item["mode"] for item in wan["routes"]} == {"frame", "character", "audio"}
    assert wan["routes"] == video_capability_routes(VIDEO_MODELS["happywan"])
