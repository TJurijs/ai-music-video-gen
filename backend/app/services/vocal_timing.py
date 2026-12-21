"""Word-level vocal detection. All times stay on the original song timeline."""

import math
from typing import Literal

from app.services import fal_client
from app.services.lyrics import format_transcript

SCRIBE = "fal-ai/elevenlabs/speech-to-text/scribe-v2"
TimingMode = Literal["scribe", "vocals", "whisper"]


async def _run(endpoint: str, payload: dict) -> dict:
    job = await fal_client.submit(endpoint, payload)
    return await fal_client.poll(job, timeout=600, interval=3)


async def isolate_vocals(audio_url: str) -> str:
    # Keep silence and the full duration. Trimming here would shift all later cuts.
    result = await _run("fal-ai/demucs", {
        "audio_url": audio_url, "model": "htdemucs_ft",
        "stems": ["vocals"], "output_format": "wav",
    })
    url = (result.get("vocals") or {}).get("url")
    if not url:
        raise ValueError("No vocal track returned.")
    return url


def scribe_words(result: dict, duration: float, *, isolated: bool = False) -> list[dict]:
    words = []
    voices = {}
    for item in result.get("words") or []:
        if item.get("type") != "word":
            continue
        token = (item.get("text") or "").strip()
        start, end = item.get("start"), item.get("end")
        if not token or start is None or end is None:
            continue
        if not (math.isfinite(start) and math.isfinite(end) and 0 <= start < end and start < duration):
            continue
        if words and start < words[-1]["start"]:
            raise ValueError("Word timestamps are out of order.")
        word = {"word": token, "start": round(start, 3), "end": round(min(duration, end), 3),
                "timing_source": "scribe-vocals" if isolated else "scribe"}
        # Speaker IDs are estimates. Never infer a character or gender from an ID.
        speaker = item.get("speaker_id")
        if speaker:
            word["speaker"] = voices.setdefault(speaker, f"Voice {len(voices) + 1}")
        words.append(word)
    return words


async def detect_vocals(audio_url: str, duration: float, *, isolated: bool = False) -> tuple[list, str]:
    if isolated:
        audio_url = await isolate_vocals(audio_url)
    result = await _run(SCRIBE, {
        "audio_url": audio_url, "tag_audio_events": False, "diarize": True,
    })
    words = scribe_words(result, duration, isolated=isolated)
    if not words and (result.get("text") or "").strip():
        raise ValueError("No word timings were returned. Retry with a different transcription mode.")
    return words, format_transcript(words, " ".join(w["word"] for w in words))
