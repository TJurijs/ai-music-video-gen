"""Model and input guidance shared by the CLI and MCP tools."""
from types import SimpleNamespace

from app.config import IMAGE_MODELS, LLM_MODELS, VIDEO_MODELS
from app.services.video_capabilities import video_capability_routes
from studio import actions


def catalog_api(**changes):
    models = {}
    for key, config in VIDEO_MODELS.items():
        models[key] = {**config, "routes": video_capability_routes(config)}
    shot = dict(order=1, audio_start=0, duration=12, video_model="happywan",
                resolution="1080p", video_reference_mode="frame", audio_sync_enabled=False,
                chain_from_prev=False, reference_image_url="opening.png", target_end_frame_url="end.png")
    shot.update(changes)
    shot["audio_end"] = shot["duration"]
    return SimpleNamespace(
        get=lambda path: {"video": models, "image": IMAGE_MODELS, "llm": LLM_MODELS},
        project=lambda project: {"scenes": [shot], "songs": [{"duration": shot["duration"]}]},
    )


def test_catalog_hides_retired_models_and_reports_session_minimum():
    api = catalog_api()
    ids = {m["id"] for m in actions.models(api, kind="image")["matches"]}
    assert ids and ids.isdisjoint({"gpt-image-1", "seedream-4.5"})
    director, = actions.models(api, search="director", audio=True, seconds=8)["matches"]
    assert director["minimumBillableSeconds"] == 60


def test_catalog_roles_and_combinations():
    api = catalog_api()
    for kind, count in (("image", 4), ("llm", 3), ("video", 13)):
        rows = actions.models(api, kind=kind)["matches"]
        assert len({m["id"] for m in rows}) == count
        assert all(m["role"] for m in rows)
    def matching(**kw):
        return {r["id"] for r in actions.models(api, **kw)["matches"]}
    assert matching(audio=True, first=True, last=True, seconds=8) == {"h3-max-turbo", "h3-max", "h3-max-director"}
    assert matching(audio=True, characters=True) == {"happywan", "happywan-prime"}
    assert matching(first=True, characters=True, last=True) == {"kling-o3-standard-fal", "kling-o3-pro-fal"}
    assert not matching(first=True, characters=True, audio=True)
    assert matching(driven=True, seconds=18) == {"ltx-2.5-fast", "h3-max-director"}
    assert matching(search="entrances") == {"kling-o3-standard-fal", "kling-o3-pro-fal"}
    assert actions.check_plan(api, 1)["issues"] == []
    issue, = actions.check_plan(catalog_api(video_model="ltx-2.5-pro", duration=8, audio_sync_enabled=True), 1)["issues"]
    assert issue["scene"] == 1 and "Closing target" in issue["issue"]


def test_saved_still_is_not_an_opening_input_for_character_only_mode():
    api = catalog_api(video_reference_mode="character", target_end_frame_url=None)
    assert actions.scenes(api, 1)["scenes"][0]["first"] is None
    assert actions.scenes(catalog_api(), 1)["scenes"][0]["first"] == "still"
    assert actions.scenes(catalog_api(chain_from_prev=True), 1)["scenes"][0]["first"] == "previous"
