"""Private, append-only songwriting drafts. Only generating contacts Suno for music."""
from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from app.models import SunoRun, SunoVersion
from app.services import suno


class Draft(BaseModel):
    # Keep whitespace and inactive controls intact, including partial lyrics.
    model_config = ConfigDict(extra="forbid", strict=True)
    mode: Literal["lyrics", "description", "instrumental"] = "lyrics"
    title: str = Field("", max_length=256)
    lyrics: str = Field("", max_length=5000)
    idea: str = Field("", max_length=1500)
    style: str = Field("", max_length=1000)
    exclude: str = Field("", max_length=1000)
    model: str = Field("", pattern=r"^[a-zA-Z0-9._-]{0,60}$")
    vocal: Literal["", "male", "female"] = ""
    bpm: str = Field("", max_length=16)
    key: str = Field("", max_length=40)
    duration: str = Field("", max_length=16)
    strict: bool = False
    styleInfluence: int | None = Field(None, ge=0, le=100)
    weirdness: int | None = Field(None, ge=0, le=100)
    variety: int | None = Field(None, ge=0, le=4)

    def request(self, key: str) -> suno.SongRequest:
        if self.bpm and (not self.bpm.isdecimal() or not 20 <= int(self.bpm) <= 300):
            raise ValueError("Check tempo.")
        if self.duration and not self.duration.isdecimal():
            raise ValueError("Check length.")
        style = ", ".join(filter(None, [self.style.strip(), self.bpm and f"{int(self.bpm)} BPM", self.key.strip()]))
        args = {}
        if self.mode == "description":
            if not self.idea.strip():
                raise ValueError("Enter a song idea.")
            args["description"] = "\n".join(filter(None, [self.idea.strip(), style]))
        else:
            args["style"] = style or None
            args["negative_style"] = self.exclude.strip() or None
            if self.mode == "lyrics":
                args["lyrics"] = self.lyrics.strip()
            else:
                args["instrumental"] = True
        if self.mode != "instrumental" and self.vocal:
            args["vocal_gender"] = self.vocal
        if self.duration:
            args.update(duration=int(self.duration), duration_strict=self.strict)
        controls = suno.Controls(
            variety=self.variety,
            style_influence=self.styleInfluence / 100 if self.styleInfluence is not None else None,
            weirdness=self.weirdness / 100 if self.weirdness is not None else None,
        )
        return suno.SongRequest(
            confirmed=True, idempotency_key=key, title=self.title.strip() or None, model=self.model or None,
            controls=controls if controls.model_dump(exclude_none=True) else None, **args,
        )


class SaveVersion(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    base: int = Field(ge=0)
    note: str = Field("", max_length=160)
    changes: dict


class Submission(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    confirmed: Literal[True]
    idempotency_key: str = Field(pattern=r"^[a-zA-Z0-9_-]{16,80}$")
    organized: bool = True


def get_version(db: Session, version: int):
    row = db.get(SunoVersion, version)
    if row is None:
        raise HTTPException(404, "Song version not found.")
    return row


def summary(row: SunoVersion, runs: list[SunoRun]):
    draft = Draft.model_validate_json(row.draft_json)
    takes = []
    for slot, run in enumerate(reversed(runs)):
        # Reserve both numbers even during a timeout, so late results cannot
        # renumber a take that was already shown in chat or in the editor.
        number = 2 * slot + 1
        pair = []
        for clip, kept in ((run.first, run.kept_first), (run.second, run.kept_second)):
            if clip:
                pair.append({"id": clip, "kept": kept, "number": number})
                number += 1
        takes.append(pair)
    return {
        "id": row.id, "base": row.base, "note": row.note, "title": draft.title,
        "created_at": row.created_at.replace(tzinfo=timezone.utc),
        "takes": [take for pair in reversed(takes) for take in pair],
    }


def history(db: Session):
    runs = {}
    for run in db.exec(select(SunoRun).order_by(SunoRun.created_at.desc(), SunoRun.request_id)):
        runs.setdefault(run.version_id, []).append(run)
    return [summary(row, runs.get(row.id, [])) for row in db.exec(select(SunoVersion).order_by(SunoVersion.id.desc()))]


def load(db: Session, version: int):
    row = get_version(db, version)
    runs = db.exec(select(SunoRun).where(SunoRun.version_id == version).order_by(SunoRun.created_at.desc(), SunoRun.request_id)).all()
    return {**summary(row, runs), "draft": Draft.model_validate_json(row.draft_json)}


def save(db: Session, data: SaveVersion):
    original = Draft.model_validate_json(get_version(db, data.base).draft_json) if data.base else Draft()
    try:
        draft = Draft.model_validate({**original.model_dump(), **data.changes})
    except ValidationError as exc:
        error = exc.errors(include_input=False)[0]
        raise HTTPException(422, f"Check {error['loc'][0]}. {error['msg']}") from None
    if draft == Draft():
        raise HTTPException(422, "Add lyrics or settings before saving.")
    row = SunoVersion(base=data.base or None, draft_json=draft.model_dump_json(), note=data.note.strip())
    db.add(row)
    db.commit()
    db.refresh(row)
    return {**summary(row, []), "draft": draft}


async def generate(db: Session, version: int, data: Submission):
    draft = Draft.model_validate_json(get_version(db, version).draft_json)
    try:
        request = draft.request(data.idempotency_key)
    except ValueError:
        raise HTTPException(422, "Check the lyrics, style, tempo and length before generating.") from None
    run = db.get(SunoRun, data.idempotency_key)
    if not run:
        # Reserve a stable request and destination before spending any credits.
        db.rollback()
        target = await suno.workspace(suno.DRAFTS) if data.organized else None
        run = SunoRun(request_id=data.idempotency_key, version_id=version, workspace_id=target)
        db.add(run)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            raise HTTPException(409, "Submission in progress. Check the version history.") from None
    if run.version_id != version or bool(run.workspace_id) != data.organized:
        raise HTTPException(409, "Request ID already belongs to different settings.")
    if run.first:
        return suno.Takes(ids=[i for i in [run.first, run.second] if i])
    if datetime.utcnow() - run.created_at >= timedelta(hours=23, minutes=54):
        raise HTTPException(409, "Retry window expired. Check your Suno library.")
    target = run.workspace_id
    db.close()  # No SQLite transaction held while Suno responds.
    result = await suno.generate(request, target)
    run = db.get(SunoRun, data.idempotency_key)
    run.first = result.ids[0]
    run.second = result.ids[1] if len(result.ids) > 1 else None
    db.commit()
    return result


async def keep(db: Session, version: int, clip: str):
    run = db.exec(select(SunoRun).where(SunoRun.version_id == version,
                                        (SunoRun.first == clip) | (SunoRun.second == clip))).first()
    if not run:
        raise HTTPException(404, "Choose a take from this song version.")
    field = "kept_first" if run.first == clip else "kept_second"
    if not getattr(run, field):
        key = run.request_id
        db.close()
        await suno.move_to_keepers(clip)
        setattr(db.get(SunoRun, key), field, True)
        db.commit()
    return {"id": clip, "kept": True}
