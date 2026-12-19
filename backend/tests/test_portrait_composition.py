import asyncio
from types import SimpleNamespace

from sqlmodel import Session, select

from app.models import Character, CharacterAsset, Project
from app.routers import projects


def test_portrait_requests_square_single_view_and_keeps_description(test_engine, tmp_path, monkeypatch):
    with Session(test_engine) as db:
        project = Project(name="Portrait test", style="Winter city with amber windows")
        db.add(project)
        db.flush()
        character = Character(project_id=project.id, name="Lead", description="A person in a camel coat.")
        db.add(character)
        db.commit()
        character_id = character.id

    submitted = []

    async def fake_generate(prompt, model, **kwargs):
        submitted.append((prompt, model, kwargs))
        return SimpleNamespace(data=b"fixture image", cost_usd=0.0, generation_id="fixture", usage={})

    async def fake_validate(*args):
        return {}

    monkeypatch.setattr(projects, "engine", test_engine)
    monkeypatch.setattr(projects.openrouter, "generate_image", fake_generate)
    monkeypatch.setattr(projects, "validate_media_async", fake_validate)
    monkeypatch.setattr(projects, "upload_destination", lambda *args: str(tmp_path / "portrait.jpg"))
    asyncio.run(projects._generate_portrait_bg(character_id, "gemini-3.1-flash-image"))

    prompt, _, options = submitted[0]
    assert options["aspect_ratio"] == "1:1"
    assert "ONE person ONCE" in prompt
    assert "subordinate to the single-person portrait composition" in prompt
    with Session(test_engine) as db:
        character = db.get(Character, character_id)
        asset = db.exec(select(CharacterAsset).where(CharacterAsset.character_id == character_id)).one()
        assert character.portrait_status == "done"
        assert asset.is_active
        assert asset.description == character.description == "A person in a camel coat."
