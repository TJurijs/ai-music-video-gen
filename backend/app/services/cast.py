"""Use the same visible names for casting and portrait attachment."""
import re
from collections.abc import Sequence

from app.models import Scene


def scene_text(scene: Scene) -> str:
    return " ".join((scene.video_prompt or "", scene.image_prompt or "", scene.description or ""))


def mentions_character(text: str, name: str) -> bool:
    # A scene may refer to a character by first name or surname alone.
    return any(word and re.search(rf"(?<!\w){re.escape(word)}(?!\w)", text, re.IGNORECASE)
               for word in [name.strip(), *name.split()])


def casting_plan(scenes: Sequence[Scene], name: str = "") -> list[dict]:
    """Keep a share of the prompt budget for later scenes and late entrances."""
    shots = [s for s in scenes if not name or mentions_character(scene_text(s), name)]
    limit = min(480, max(40, 24000 // max(1, 3 * len(shots))))
    return [
        {"scene": s.order, "description": (s.description or "")[:limit],
         "opening": (s.image_prompt or "")[:limit], "action": (s.video_prompt or "")[:limit]}
        for s in shots
    ]
