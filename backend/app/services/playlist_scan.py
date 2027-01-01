"""Read the connected owner's AI Music videos playlist and compare social history."""

import re
import unicodedata
from urllib.parse import urlsplit

import httpx

from app.services import youtube_auth, youtube_upload, zernio

TARGET = "AI Music videos"
VIDEO_ID = r"[A-Za-z0-9_-]{11}"
LINK = re.compile(
    r"(?<![\w./-])(?:https?://)?(?:(?:www|m|music)\.)?"
    r"(?:youtu\.be/|youtube\.com/(?:watch\?(?:[^\s#]*?&)?v=|shorts/|live/|embed/))"
    r"(" + VIDEO_ID + r")(?![\w-])",
    re.I,
)


def normalized(text):
    return " ".join(re.findall(r"[^\W_]+", unicodedata.normalize("NFC", text).casefold()))


def seconds(value):
    m = re.fullmatch(r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?", value)
    return sum(int(n or 0) * unit for n, unit in zip(m.groups(), (86400, 3600, 60, 1))) if m else 0


def pair(items):
    # A short running time alone is not evidence that a song is a Short.
    for item in items:
        if item["duration"] > 180:
            continue
        longer = [p for p in items if p["duration"] > item["duration"] and not p.get("parent")]
        linked = [p for p in longer if p["id"] in item["links"]]
        name = normalized(re.sub(r"#shorts?\b", "", item["title"], flags=re.I))
        likely = [
            p
            for p in longer
            if len(name) >= 4
            and p["duration"] >= item["duration"] * 2
            and (normalized(p["title"]) + " ").startswith(name + " ")
        ]
        if len(linked) == 1 or (not linked and len(likely) == 1):
            item.update(parent=(linked or likely)[0]["id"], method="link" if linked else "title")
    for item in items:
        item.pop("links", None)
        if item.get("parent") and any(p.get("parent") and p["id"] == item["parent"] for p in items):
            item.pop("parent")
            item.pop("method")
    return items


def scan(channel):
    lists = [p for p in youtube_upload.playlists(channel) if normalized(p["name"]) == normalized(TARGET)]
    if len(lists) != 1:
        raise youtube_auth.YouTubeError(
            "Expected one AI Music videos playlist on this channel. Check YouTube Studio."
        )
    playlist = lists[0]
    token = youtube_auth.upload_token(channel)
    try:
        with httpx.Client(headers={"Authorization": "Bearer " + token}, timeout=25) as client:

            def pages(resource, **params):
                seen = set()
                while True:
                    data = client.get(f"{youtube_upload.DATA}/{resource}", params=params).raise_for_status().json()
                    yield from data.get("items", [])
                    page = data.get("nextPageToken")
                    if not page:
                        return
                    if page in seen:
                        raise ValueError()
                    seen.add(page)
                    params["pageToken"] = page

            ids = list(
                dict.fromkeys(
                    i["contentDetails"]["videoId"]
                    for i in pages(
                        "playlistItems",
                        part="contentDetails",
                        playlistId=playlist["id"],
                        maxResults=50,
                        fields="nextPageToken,items(contentDetails/videoId)",
                    )
                )
            )
            videos = {}
            for offset in range(0, len(ids), 50):
                for v in pages(
                    "videos",
                    part="snippet,contentDetails,status,fileDetails",
                    id=",".join(ids[offset : offset + 50]),
                    fields="nextPageToken,items(id,snippet(title,description,channelId),"
                    "contentDetails/duration,status/privacyStatus,fileDetails(fileName,fileSize))",
                ):
                    s = v["snippet"]
                    duration = seconds(v["contentDetails"]["duration"])
                    if s["channelId"] != channel or not re.fullmatch(VIDEO_ID, v["id"]) or not duration:
                        continue
                    details = v.get("fileDetails") or {}
                    videos[v["id"]] = dict(
                        id=v["id"],
                        title=s["title"],
                        duration=duration,
                        privacy=v["status"]["privacyStatus"],
                        filename=details.get("fileName") or "",
                        size=int(details.get("fileSize") or 0),
                        links=LINK.findall(s.get("description", "")),
                    )
            return playlist, pair([videos[i] for i in ids if i in videos]), len(ids) - len(videos)
    except (httpx.HTTPError, KeyError, TypeError, ValueError):
        raise youtube_auth.YouTubeError(
            "Could not read the entire playlist. The previous scan was kept."
        ) from None


def history_page(key, account, endpoint, *, strict=False):
    live = endpoint == f"/accounts/{account['id']}/posts"
    params = {"limit": 100}
    if not live:
        params["accountId"] = account["id"]
    if endpoint == "/external-posts":
        params["includeZernioPosts"] = "true"
    for _ in range(100):
        page = zernio._request(key, "GET", endpoint, params=params)
        if not isinstance(page.get("data"), list):
            break
        for item in page["data"]:
            if strict and (not isinstance(item, dict) or item.get("platform") != account["platform"]
                           or item.get("accountId", account["id"]) != account["id"]
                           or not item.get("id") or item.get("platforms")):
                raise zernio.ZernioError("Unexpected account post.")
            for dest in item.get("platforms") or [item]:
                if (dest.get("accountId", account["id"] if live else None) != account["id"]
                        or dest.get("platform") != account["platform"]):
                    continue
                if endpoint == "/posts" and dest.get("status", item.get("status")) not in ("published", "success"):
                    continue
                url = (dest.get("permalink") if live else dest.get("platformPostUrl")) or ""
                domain = "instagram.com" if account["platform"] == "instagram" else "tiktok.com"
                parts = urlsplit(url)
                safe = parts.scheme == "https" and parts.netloc in (domain, "www." + domain)
                yield (
                    dest.get("platformPostId") or item.get("id"),
                    (item.get("message") if live else item.get("content")) or "",
                    parts._replace(query="", fragment="").geturl() if safe else "",
                )
        paging = page.get("pagination") or {}
        if strict and not isinstance(paging.get("hasMore"), bool):
            raise zernio.ZernioError("Incomplete account list.")
        if not paging.get("hasMore"):
            return
        if not paging.get("nextCursor") or paging.get("nextCursor") == params.get("cursor"):
            break
        params["cursor"] = paging["nextCursor"]
    raise zernio.ZernioError("History incomplete")


def caption_matches(item, caption, links):
    """Flag likely reposts even when the creator translated the title or dropped the author."""
    if item["id"] in links:
        return True
    title = item["title"]
    names = {normalized(title), normalized(re.split(r"\s+[-–—(]", title, maxsplit=1)[0])}
    filename = item.get("filename")
    if filename:
        stem = normalized(filename.rsplit(".", 1)[0])
        if len(stem) >= 6 and stem not in {"untitled", "export", "final video", "music video"}:
            names.add(stem)
    return any(len(name) >= 4 and f" {name} " in f" {caption} " for name in names)


def history(key, items, previous):
    """History doesn't establish clip duration. Surface suggestions for human review only."""
    if not key:
        return []
    try:
        accounts = zernio.accounts(key)
    except zernio.ZernioError:
        return [dict(a, error=True) for a in previous]
    result = []
    for account in accounts:
        if account["reconnect"]:
            continue
        try:
            candidates = {}
            seen = set()
            # A recently connected account can have only a fraction of its
            # videos in the cached history. Include the platform's live list.
            for endpoint in (f"/accounts/{account['id']}/posts", "/external-posts", "/posts"):
                for identifier, caption, url in history_page(key, account, endpoint):
                    if not identifier:
                        continue
                    # The live copy may have no caption. Check cached captions
                    # too, but count each platform post only once.
                    seen.add(identifier)
                    name, links = normalized(caption), LINK.findall(caption)
                    for item in items:
                        if caption_matches(item, name, links):
                            if not candidates.get(item["id"]):
                                candidates[item["id"]] = url
            result.append(dict(account, matches=candidates, count=len(seen), error=False))
        except (zernio.ZernioError, ValueError, TypeError, AttributeError):
            last = next((a for a in previous if a["id"] == account["id"]), {})
            result.append(dict(account, count=None, matches=last.get("matches", {}), error=True))
    return result
