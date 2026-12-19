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


def test_wan_same_model_has_distinct_connected_input_combinations():
    frame, character, audio = (route("wan-3.0", mode) for mode in ("frame", "character", "audio"))
    assert frame["provider"] == character["provider"] == "openrouter"
    assert frame["firstFrame"] and frame["lastFrame"] and not frame["characterReferences"]
    assert character["characterReferences"] and not character["firstFrame"] and not character["lastFrame"]
    assert character["maxReferenceImages"] is None  # not documented on the connected OR contract
    assert audio["provider"] == "fal" and audio["audioReference"]
    assert audio["imageReferences"] and audio["characterReferences"] and not audio["firstFrame"]
    assert audio["maxReferenceImages"] == 10 and audio["maxAudioReferences"] == 1
    assert 30 in frame["durations"] and 30 not in audio["durations"]
    assert 15 in audio["durations"]


@pytest.mark.parametrize("key,has_end_frame", [
    ("wan-2.7", True), ("ltx-2.5-fast", False), ("h3-max", True),
    ("h3-max-director", True), ("seedance-2.5-fal", True),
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
        *((key, "openrouter", "frame") for key in (
            "wan-3.0", "wan-3.0-prime", "happywan", "happywan-prime", "hailuo-3-max", "grok-imagine-video-1.5",
            "seedance-2.0", "seedance-2.0-fast", "seedance-2.0-mini", "seedance-2.5",
            "seedance-2.5-flash", "seedance-2.6", "veo-3.1", "veo-3.1-fast", "veo-3.1-lite",
        )),
        *((key, "fal", "audio") for key in ("wan-2.7", "wan-2.7-fal", "h3-max", "h3-max-director", "seedance-2.5-fal")),
        *((key, "fal", "audio") for key in ("seedance-2.6-fal", "seedance-2.5-flash-fal", "h3-max-turbo")),
        *((key, "fal", "frame") for key in ("kling-v4-fal", "ltx-2.5-pro", "gemini-omni-1.2-flash")),
        *((f"kling-{family}-{tier}-fal", "fal", "frame")
          for family in ("v3", "o3") for tier in ("standard", "pro")),
    }
    assert not video_capability_routes(VIDEO_MODELS["kling-v3.0-pro"])
    assert not any(item["mode"] == "audio" for item in video_capability_routes(VIDEO_MODELS["seedance-2.5"]))


def test_heygen_provider_and_reference_counts_stay_consistent_between_modes():
    routes = video_capability_routes(VIDEO_MODELS["heygen-video-1"])
    assert all(item["provider"] == "heygen" for item in routes)
    assert route("heygen-video-1", "character")["maxReferenceImages"] == 9
    assert route("heygen-video-1", "audio")["maxReferenceImages"] == 9


@pytest.mark.parametrize("key", ["seedance-2.0", "seedance-2.0-fast"])
def test_seedance_audio_does_not_inherit_openrouter_only_aspect(key):
    assert "9:21" in route(key, "frame")["aspects"]
    assert "9:21" not in route(key, "audio")["aspects"]


@pytest.mark.asyncio
async def test_seedance_unsupported_audio_aspect_is_blocked_before_generation(test_engine, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "fal_api_key", "offline-test")
    with Session(test_engine) as db:
        scene = make_scene(db, tmp_path, "seedance-2.0")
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
async def test_seedance_excess_portraits_block_before_paid_image_or_video(test_engine, tmp_path, monkeypatch, has_still):
    monkeypatch.setattr(settings, "fal_api_key", "offline-test")
    async def forbidden(*args, **kwargs):
        pytest.fail("An excessive reference set must be rejected before any paid operation")
    monkeypatch.setattr(generation, "_generate_image", forbidden)
    monkeypatch.setattr(generation, "_generate_video_fal_seedance_audio", forbidden)
    with Session(test_engine) as db:
        scene = make_scene(db, tmp_path, "seedance-2.0")
        scene.audio_sync_enabled = True
        if not has_still:
            scene.reference_image_path = None
        # Nine portraits fill all slots if the scene has no separate image.
        names = [f"Performer{i}" for i in range(8)]
        for name in names:
            image = tmp_path / f"{name}.jpg"
            image.write_bytes(b"portrait")
            db.add(Character(project_id=scene.project_id, name=name, description="Cast", reference_image_path=str(image)))
        scene.video_prompt = "Alex and " + ", ".join(names) + " perform together"
        scene.image_prompt = scene.video_prompt
        db.add(scene)
        db.commit()
        report = generation.scene_generation_preflight(scene, db, phase="video")
        if not has_still:
            assert report["ready"], report["errors"]
            assert not report["will_generate_image"]
            # An explicitly requested still would put the same set over budget.
            forced = generation.scene_generation_preflight(scene, db, phase="all", force=True)
            assert any("at most 9 reference images" in error for error in forced["errors"])
            extra = tmp_path / "extra.jpg"
            extra.write_bytes(b"portrait")
            db.add(Character(project_id=scene.project_id, name="Extra", description="Cast", reference_image_path=str(extra)))
            scene.video_prompt += " and Extra"
            db.add(scene)
            db.commit()
            report = generation.scene_generation_preflight(scene, db, phase="video")
        assert not report["ready"]
        assert any("at most 9 reference images including the scene image" in error for error in report["errors"])
        with pytest.raises(RuntimeError, match="no references will be dropped"):
            await generation._run_pipeline(scene, db, test_engine, phase="video")


@pytest.mark.asyncio
async def test_catalog_serializes_connected_routes_from_app_contract(test_engine, monkeypatch):
    from app import database
    from app.main import list_models
    monkeypatch.setattr(database, "engine", test_engine)
    catalog = await list_models()
    assert "happywan" in catalog["video"] and "grok-imagine-video-1.5-lite" in catalog["video"]
    assert "wan-2.7-fal" in catalog["video"]
    assert not {"kling-v3.0-pro", "kling-v3.0-std", "seedance-1.5-pro", "wan-2.7"} & set(catalog["video"])
    assert Project(name="New").default_video_model in catalog["video"]
    assert all(item["routes"] for item in catalog["video"].values())
    for model in catalog["video"].values():
        for item in model["routes"]:
            assert item["voiceReference"] is False
            assert item["audioReference"] is (item["audioRole"] != "none")
    assert route("h3-max", "audio")["audioRole"] == "drive"
    assert route("seedance-2.5-fal", "audio")["audioRole"] == "reference"
    assert route("happywan", "audio")["maxReferenceImages"] == 50
    assert route("happywan", "character")["maxReferenceImages"] == 50
    assert route("grok-imagine-video-1.5", "character")["maxReferenceImages"] == 14
    wan = catalog["video"]["wan-3.0"]
    assert {item["mode"] for item in wan["routes"]} == {"frame", "character", "audio"}
    assert wan["routes"] == video_capability_routes(VIDEO_MODELS["wan-3.0"])
