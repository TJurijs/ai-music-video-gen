from contextlib import contextmanager

from sqlalchemy import event
from sqlmodel import Session

from app.config import settings
from app.models import Character, CharacterAsset, GenerationJob, Project, Scene, SceneAsset, ScenePromptVersion, SceneReference, Song
from app.routers.projects import get_project, list_plan_versions, list_projects
from app.routers.generation import get_project_costs
from app.routers.scenes import list_scenes


@contextmanager
def counted_selects(engine):
    statements = []

    def record(connection, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT"):
            statements.append(statement)

    event.listen(engine, "before_cursor_execute", record)
    try:
        yield statements
    finally:
        event.remove(engine, "before_cursor_execute", record)


def seed_project(db, name, scene_count):
    project = Project(name=name)
    db.add(project)
    db.flush()
    project_id = project.id
    db.add(Song(project_id=project_id, title=name, status="ready"))
    character = Character(project_id=project_id, name="Lead", description="Lead character")
    db.add(character)
    db.flush()
    db.add(CharacterAsset(character_id=character.id, file_path=f"{name}/portrait.jpg"))
    for order in range(1, scene_count + 1):
        scene = Scene(
            project_id=project_id, order=order, audio_start=order - 1,
            audio_end=order, status="done" if order % 2 else "pending",
        )
        db.add(scene)
        db.flush()
        db.add(SceneAsset(scene_id=scene.id, asset_type="image", file_path=f"{name}/{order}.jpg"))
        db.add(ScenePromptVersion(scene_id=scene.id, prompt_type="image", text=f"{name} {order}", source="manual"))
        db.add(SceneReference(
            scene_id=scene.id, role="location", usage="both", label=f"{name} location {order}",
            file_path=f"{name}/reference-{order}.png", source_kind="upload",
        ))
    db.commit()
    return project_id


def test_project_list_counts_with_fixed_query_count(test_engine):
    with Session(test_engine) as db:
        first = seed_project(db, "First", 3)
        second = seed_project(db, "Second", 20)
        db.add(Project(name="Empty"))
        db.commit()

    with Session(test_engine) as db, counted_selects(test_engine) as queries:
        projects = list_projects(db)
        assert len(queries) == 3
        by_id = {project["id"]: project for project in projects}
        assert by_id[first]["song_count"] == 1
        assert by_id[first]["scene_count"] == 3
        assert by_id[first]["scenes_done"] == 2
        assert by_id[second]["scenes_done"] == 10
        empty = next(project for project in projects if project["name"] == "Empty")
        assert empty["scene_count"] == empty["song_count"] == empty["scenes_done"] == 0
        assert empty["cover_url"] is None
        assert empty["plan_versions"] == [{
            "id": empty["id"], "name": "V1 · Original", "scene_count": 0, "scenes_done": 0, "cover_url": None, "total_usd": 0,
        }]


def test_project_cards_keep_covers_and_counts_specific_to_each_version(test_engine, monkeypatch, tmp_path):
    root = tmp_path / "media"
    root.mkdir()
    monkeypatch.setattr(settings, "storage_dir", str(root))
    monkeypatch.setattr(settings, "public_base_url", "http://studio.local")
    still, ending = root / "still.png", root / "last.jpg"
    still.write_bytes(b"still")
    ending.write_bytes(b"last")
    outside = tmp_path / "outside.png"
    outside.write_bytes(b"outside")
    with Session(test_engine) as db:
        original = Project(name="Metro")
        db.add(original)
        db.flush()
        original_id = original.id
        db.add_all([Song(project_id=original_id, title=title) for title in ("Track", "Alternate")])
        versions = [Project(name="Metro", plan_version_name=name, plan_version_root_id=original_id)
                    for name in ("Test", "Full", "Empty")]
        db.add_all(versions)
        db.flush()
        test_id, full_id, empty_id = [version.id for version in versions]

        def add(project_id, order, still_path=None, final_path=None, status="pending"):
            db.add(Scene(project_id=project_id, order=order, audio_start=(order - 1) * 8, audio_end=order * 8,
                         reference_image_path=str(still_path) if still_path else None,
                         extracted_last_frame_path=str(final_path) if final_path else None, status=status))

        add(original_id, 2, None, ending)
        add(original_id, 1, still, ending, "done")
        add(test_id, 1, root / "missing.png", ending, "done")
        add(full_id, 1, outside)
        add(full_id, 2, still)
        for pid, status, external_id, cost in [
            (original_id, "completed", None, 1.50), (original_id, "failed", "paid-retry", 0.12),
            (original_id, "failed", None, 25), (original_id, "running", "", 25),
            (full_id, "running", "paid", 2.01349),
        ]:
            db.add(GenerationJob(project_id=pid, job_type="video", status=status, external_id=external_id, cost_usd=cost))
        db.commit()
        other = seed_project(db, "Other", 2)

    with Session(test_engine) as db, counted_selects(test_engine) as queries:
        projects = {p["id"]: p for p in list_projects(db)}
        assert len(queries) == 3
        assert set(projects) == {original_id, other}
        card = projects[original_id]
        assert (card["song_count"], card["scene_count"], card["scenes_done"]) == (2, 2, 1)
        assert card["cover_url"] == "http://studio.local/storage/still.png"
        assert card["plan_versions"] == [
            {"id": original_id, "name": "V1 · Original", "scene_count": 2, "scenes_done": 1, "cover_url": card["cover_url"], "total_usd": 1.62},
            {"id": test_id, "name": "Test", "scene_count": 1, "scenes_done": 1, "total_usd": 0,
             "cover_url": f"http://studio.local/storage/last.jpg?v={int(ending.stat().st_mtime)}"},
            {"id": full_id, "name": "Full", "scene_count": 2, "scenes_done": 0, "cover_url": card["cover_url"], "total_usd": 2.0135},
            {"id": empty_id, "name": "Empty", "scene_count": 0, "scenes_done": 0, "cover_url": None, "total_usd": 0},
        ]
        versions = list_plan_versions(full_id, db)
        assert [v["job_count"] for v in versions] == [2, 0, 1, 0]
        for v, summary in zip(versions, card["plan_versions"], strict=True):
            assert v["total_usd"] == summary["total_usd"] == get_project_costs(v["id"], db)["total_usd"]


def test_project_histories_are_batched_and_do_not_leak_between_projects(test_engine):
    with Session(test_engine) as db:
        project_id = seed_project(db, "Wanted", 20)
        seed_project(db, "Other", 3)

    with Session(test_engine) as db, counted_selects(test_engine) as queries:
        project = get_project(project_id, db)
        assert len(queries) == 8  # project, song, scenes, characters, portraits, assets, prompts, references
        assert len(project["scenes"]) == 20
        assert len(project["characters"][0]["portraits"]) == 1
        for scene in project["scenes"]:
            assert len(scene["assets"]) == len(scene["prompt_versions"]) == len(scene["visual_references"]) == 1
            assert scene["assets"][0]["scene_id"] == scene["id"]
            assert scene["prompt_versions"][0]["text"].startswith("Wanted ")
            reference = scene["visual_references"][0]
            assert reference["scene_id"] == scene["id"]
            assert reference["label"] == f"Wanted location {scene['order']}"
            assert reference["usage"] == "both"
            assert "file_path" not in reference

    with Session(test_engine) as db, counted_selects(test_engine) as queries:
        scenes = list_scenes(project_id, db)
        assert len(queries) == 4  # scenes, assets, prompts, references
        assert [scene["order"] for scene in scenes] == list(range(1, 21))
        assert [scene["visual_references"][0]["label"] for scene in scenes] == [
            f"Wanted location {order}" for order in range(1, 21)
        ]
