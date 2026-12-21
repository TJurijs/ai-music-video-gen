"""Fit the songwriter's words to existing vocal cues without moving scene cuts."""

from difflib import SequenceMatcher
import unicodedata


def _key(word: str) -> str:
    value = unicodedata.normalize("NFKC", word).casefold().replace("ё", "е")
    return "".join(c for c in value if c.isalnum())


def _tokens(text: str) -> list[str]:
    # A standalone dash or quote doesn't get its own vocal cue.
    tokens = []
    prefix = ""
    for token in text.split():
        if _key(token):
            tokens.append(prefix + token)
            prefix = ""
        elif tokens:
            tokens[-1] += " " + token
        else:
            prefix += token + " "
    return tokens


def _distribute(source: list[dict], tokens: list[str]) -> list[dict]:
    """Keep the original span for a split or merge, estimating only interior cuts."""
    start, end = source[0]["start"], source[-1]["end"]
    weights = [max(1, len(_key(token))) for token in tokens]
    duration_per_letter = (end - start) / sum(weights)
    speakers = {w.get("speaker") for w in source}
    result = []
    elapsed = 0
    for i, (token, weight) in enumerate(zip(tokens, weights)):
        elapsed += weight
        boundary = end if i == len(tokens) - 1 else round(start + elapsed * duration_per_letter, 3)
        word = {"word": token, "start": result[-1]["end"] if result else start, "end": boundary,
                "timing_source": "estimated" if len(tokens) > 1 else "merged"}
        if len(speakers) == 1 and source[0].get("speaker"):
            word["speaker"] = source[0]["speaker"]
        result.append(word)
    return result


def _replace(source: list[dict], target: list[str]) -> list[dict]:
    # A diff can group several corrections together. Split off clear compound
    # words first so "по -другому" can't borrow time from the next phrase.
    result = []
    while len(source) > len(target) > 1:
        key = _key(target[0])
        n = next((size for size in range(2, min(len(source), 6))
                  if "".join(_key(w["word"]) for w in source[:size]) == key), None)
        if n is None:
            break
        result.extend(_distribute(source[:n], target[:1]))
        source, target = source[n:], target[1:]
    if len(source) == len(target):
        for word, token in zip(source, target):
            cue = {**word, "word": token}
            cue.pop("confidence", None)
            result.append(cue)
    elif any(y["start"] - x["end"] > 1.5 for x, y in zip(source, source[1:])):
        raise ValueError("An edit crosses a long vocal break. Correct one phrase at a time.")
    else:
        result.extend(_distribute(source, target))
    return result


def align_lyrics(words: list[dict], lyrics: str) -> list[dict]:
    """Keep measured cues and speaker labels on matching words, including repeats."""
    if not words:
        return []
    tokens = _tokens(lyrics)
    old = [_key(w["word"]) for w in words]
    new = [_key(t) for t in tokens]
    match = SequenceMatcher(None, old, new, autojunk=False)
    if not tokens or match.ratio() < 0.4:
        raise ValueError("Too few matching words to keep the timing. Check the song version and repeated lines.")

    cues = []
    for op, i, j, a, b in match.get_opcodes():
        source, target = words[i:j], tokens[a:b]
        if op == "delete":
            continue
        if op == "insert":
            # Use a short gap if available. Otherwise share the adjacent cue,
            # never stretching an added word over an instrumental break.
            if len(target) > 4:
                raise ValueError("A new phrase has no timing. Check for extra lines or missing repeats.")
            if i and i < len(words) and 0.1 <= words[i]["start"] - words[i - 1]["end"] <= 1.5:
                source = [{"start": words[i - 1]["end"], "end": words[i]["start"]}]
                cues.extend(_distribute(source, target))
                cues[-1]["timing_source"] = "estimated"
            elif cues:
                previous = cues.pop()
                cues.extend(_distribute([previous], [previous["word"], *target]))
            else:
                split = _distribute([words[0]], [*target, words[0]["word"]])
                cues.extend(split[:-1])
                words = [split[-1], *words[1:]]
            continue
        if op == "replace":
            cues.extend(_replace(source, target))
        else:
            cues.extend({**word, "word": token} for word, token in zip(source, target))
    return cues


def words_in_range(words: list, start: float, end: float) -> str:
    """Caption a word once, in the scene where its vocal attack starts."""
    return " ".join(w["word"] for w in words if start <= w["start"] < end).strip()


def vocal_cues(words: list[dict], start: float, end: float) -> list[dict]:
    """Relative times for the director, including a note sustained across a cut."""
    groups = []
    for word in words:
        if word["end"] <= start or word["start"] >= end:
            continue
        if (not groups or groups[-1][-1].get("speaker") != word.get("speaker")
                or word["start"] - groups[-1][-1]["end"] >= 0.6):
            groups.append([])
        groups[-1].append(word)
    return [{
        "from": round(max(start, group[0]["start"]) - start, 3),
        "to": round(min(end, group[-1]["end"]) - start, 3),
        "text": " ".join(w["word"] for w in group),
        **({"voice": group[0]["speaker"]} if group[0].get("speaker") else {}),
        **({"already_singing": True} if group[0]["start"] < start else {}),
        **({"continues": True} if group[-1]["end"] > end else {}),
    } for group in groups]


def format_transcript(words: list[dict], text: str) -> str:
    """Restore line breaks at vocal pauses when the provider returns one paragraph."""
    if "\n" in text or not words:
        return text
    tokens = text.split()
    if [_key(t) for t in tokens] != [_key(w["word"]) for w in words]:
        return text
    lines = [tokens[0]]
    for i, token in enumerate(tokens[1:], 1):
        gap = words[i]["start"] - words[i - 1]["end"]
        if gap >= 1.2 or (gap >= 0.4 and tokens[i - 1].endswith((".", "!", "?"))):
            lines.append(token)
        else:
            lines[-1] += " " + token
    return "\n".join(lines)
