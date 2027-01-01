"""One reviewed video and one explicit destination per Zernio v2 submission."""
import re
import uuid
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field
from app.services import local_credentials as vault

API = "https://api.zernio.com/v2"
IDENTIFIER = r"^[A-Za-z0-9_-]{1,256}$"
UNCERTAIN = "Zernio may have received this post. Check the Zernio dashboard before posting again."
Platform = Literal["tiktok", "instagram"]


class ZernioError(Exception):
    """Only safe messages go back to Studio."""


class Rejected(ZernioError):
    """The provider explicitly refused a request."""


PAUSE_FILE = "Publishing/tiktok-pause.json"
FULL_POST = "{fullPost}"
PUBLIC = "PUBLIC_TO_EVERYONE"
MAX_POST_LINK = 256


def tiktok_paused() -> bool:
    with vault.lock:
        try:
            return bool((vault.read(PAUSE_FILE) or {}).get("paused"))
        except vault.CredentialError:
            return True


def require_enabled(platform: str):
    if platform == "tiktok" and tiktok_paused():
        raise Rejected("TikTok publishing is paused in Connections. Refresh your selection.")


class Publish(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    platform: Platform
    account_id: str = Field(pattern=IDENTIFIER)
    username: str = Field(min_length=1, max_length=256)
    caption: str = Field(min_length=1, max_length=2200)
    privacy: str = ""
    comments: bool = False
    duet: bool = False
    stitch: bool = False
    commercial: Literal["none", "brand_organic", "brand_content", "both"] = "none"
    disclose_ai: bool = True
    share_to_feed: bool | None = None
    previewed: Literal[True]
    confirmed: Literal[True]

    @property
    def linkable(self):
        return self.platform == "instagram" or self.privacy == PUBLIC

    def destination(self, limits: dict, duration_ms: int, size: int, *, full: bool):
        if not limits["allowed"]:
            raise ZernioError("This account cannot post right now. Check its publishing limits in Zernio.")
        if not 3000 <= duration_ms <= limits["seconds"] * 1000:
            raise ZernioError(f"Choose a video between 3 and {limits['seconds']} seconds for this account.")
        if size > (300_000_000 if self.platform == "instagram" else 4_000_000_000):
            raise ZernioError("This file exceeds the platform limit. Choose a shorter video.")
        if self.platform == "instagram":
            feed = full if self.share_to_feed is None else self.share_to_feed
            options = {"shareToFeed": feed, "isAiGenerated": self.disclose_ai}
        else:
            if self.privacy not in [item["value"] for item in limits["privacy"]]:
                raise ZernioError("Choose an available TikTok audience.")
            if self.commercial in ("brand_content", "both") and self.privacy == "SELF_ONLY":
                raise ZernioError("TikTok requires a wider audience for paid partnerships.")
            if any(getattr(self, name) and not limits[name] for name in ("comments", "duet", "stitch")):
                raise ZernioError("These interactions are disabled for the TikTok account. Refresh its settings.")
            options = {
                "privacyLevel": self.privacy, "contentPreviewConfirmed": self.previewed,
                "expressConsentGiven": self.confirmed, "videoMadeWithAi": self.disclose_ai,
                "allowComment": self.comments, "allowDuet": self.duet, "allowStitch": self.stitch,
                **({"isBrandOrganicPost": True, "brandPartnerPromote": True} if self.commercial == "both"
                   else {"commercialContentType": self.commercial}),
            }
        return {"accountId": self.account_id, "platform": self.platform, "platformOptions": options}


def _request(key, method, path, *, request_id=None, **kwargs):
    if not key:
        raise ZernioError("Add your Zernio key in Connections.")
    headers = {"Authorization": f"Bearer {key}"}
    if request_id:
        headers["Idempotency-Key"] = request_id
    try:
        response = httpx.request(method, API + path, headers=headers, timeout=40, follow_redirects=False,
                                 trust_env=False, **kwargs)
        if response.status_code == 409:
            raise ZernioError("Check Zernio for a duplicate or pending post.")
        if 400 <= response.status_code < 500 and response.status_code != 408:
            raise Rejected({
                401: "Check your Zernio key and reconnect the account.",
                402: "Zernio requires a plan or billing change. Check your dashboard.",
                403: "Zernio denied access. Check key permissions and connected accounts.",
                404: "Zernio could not find this account, upload or post.",
                429: "Zernio or the destination has reached its limit. Try later.",
            }.get(response.status_code, "Zernio declined the request. Review the caption, video and account settings."))
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, dict):
            raise ValueError()
        return data
    except (httpx.HTTPError, ValueError):
        raise ZernioError("Could not verify the response from Zernio.") from None


def accounts(key: str):
    rows = []
    params = {"platforms": "instagram,tiktok", "status": "connected", "limit": 100}
    for _ in range(50):
        page = _request(key, "GET", "/accounts", params=params)
        if not isinstance(page.get("data"), list):
            raise ZernioError("Unexpected Zernio account list.")
        for item in page["data"]:
            if (item.get("platform") not in ("tiktok", "instagram") or item.get("status") != "connected"
                    or item.get("isEnabled") is False or item.get("isActive") is False
                    or not re.fullmatch(IDENTIFIER, item.get("id") or "")):
                continue
            rows.append({"platform": item["platform"], "id": item["id"],
                         "username": item.get("username") or item.get("displayName") or item["id"],
                         "reconnect": bool(item.get("needsReconnection") or item.get("platformStatus") == "restricted")})
        paging = page.get("pagination") or {}
        if not paging.get("hasMore"):
            return rows
        params["cursor"] = paging.get("nextCursor")
        if not params["cursor"]:
            break
    raise ZernioError("Could not load all accounts. Try a key limited to your publishing profile.")


def _instant(value):
    if not isinstance(value, str):
        raise ValueError()
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError()
    return parsed.astimezone(timezone.utc)


def _tiktok_budget(key: str, account_id: str, now: datetime):
    # daily-post-usage counts a UTC calendar day. Business videos use a
    # rolling window instead, even when publishing-limits says canPostMore.
    daily = _request(key, "GET", f"/accounts/{account_id}/daily-post-usage")
    total = daily["limit"]
    if type(total) is not int or total < 0:
        raise ValueError()
    if total > 15:
        # Developer connections have the regular Zernio calendar-day limit.
        return dict(total=total, remaining=max(0, daily["remaining"]), window="day")
    params = {"accountId": account_id, "limit": 100,
              "fromDate": (now - timedelta(days=2)).isoformat().replace("+00:00", "Z"),
              "toDate": (now + timedelta(days=1)).isoformat().replace("+00:00", "Z")}
    expires, counted = [], set()
    for _ in range(50):
        page = _request(key, "GET", "/posts", params=params)
        for item in page["data"]:
            if item["id"] in counted:
                continue
            for dest in item["platforms"]:
                if dest["platform"] != "tiktok" or dest["accountId"] != account_id:
                    continue
                media = dest.get("customMedia") or item.get("mediaItems")
                if media and all(m.get("type") in ("image", "photo") for m in media):
                    continue
                if dest["status"] == "published":
                    end = _instant(dest["publishedAt"]) + timedelta(days=1)
                    if end <= now:
                        continue
                    expires.append(end)
                elif dest["status"] in ("processing", "uploading") or (
                    dest["status"] == "pending" and item["status"] in ("scheduled", "publishing")
                    and (dest.get("deferral") or _instant(dest.get("scheduledFor") or item["scheduledFor"]) <= now)
                ):
                    pass  # Reserve a slot while the platform processes a video.
                else:
                    continue
                counted.add(item["id"])
        paging = page["pagination"]
        if paging["hasMore"] is False:
            break
        cursor = paging.get("nextCursor")
        if not cursor or cursor == params.get("cursor"):
            raise ValueError()
        params["cursor"] = cursor
    else:
        raise ValueError()
    return dict(total=total, remaining=total-len(counted), window="rolling",
                _counted=counted, _expires=sorted(expires))


def limits(key: str, account_id: str, platform: Platform):
    require_enabled(platform)
    if not re.fullmatch(IDENTIFIER, account_id):
        raise ZernioError("Choose a connected account.")
    now = datetime.now(timezone.utc)
    data = _request(key, "GET", f"/accounts/{account_id}/publishing-limits",
                    params={"mediaType": "video"} if platform == "tiktok" else {})
    if data.get("platform") != platform:
        raise ZernioError("This account belongs to a different platform. Refresh accounts.")
    posting = data.get("postingLimits") or {}
    interactions = posting.get("interactionSettings") or {}
    try:
        if platform == "tiktok":
            budget = _tiktok_budget(key, account_id, now)
        else:
            total, used = data["quotaTotal"], data["quotaUsage"]
            if type(total) is not int or type(used) is not int or min(total, used) < 0:
                raise ValueError()
            budget = dict(total=total, remaining=total-used, window="rolling")
    except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
        raise ZernioError("Could not verify the remaining uploads. Refresh limits before posting.") from None
    return {
        **budget, "_checked": now.replace(tzinfo=None),
        "allowed": data.get("canPostMore") is True,
        "seconds": min(600, int(posting.get("maxVideoDurationSec") or 0)) if platform == "tiktok" else 900,
        "privacy": [{"value": option["value"], "label": option["label"]} for option in data.get("privacyLevels", [])],
        "nickname": (data.get("creator") or {}).get("nickname"),
        "comments": (interactions.get("allow_comment") or {}).get("enabled") is True,
        "duet": (interactions.get("allow_duet") or {}).get("enabled") is True,
        "stitch": (interactions.get("allow_stitch") or {}).get("enabled") is True,
    }


def _url(value, hosts):
    if not isinstance(value, str):
        return None
    try:
        url = urlsplit(value)
        if (url.scheme == "https" and url.hostname and not url.username and not url.password and
                url.port in (None, 443) and any(url.hostname == h or url.hostname.endswith("." + h) for h in hosts)):
            return value
    except ValueError:
        pass
    return None


def upload(key: str, path: Path | bytes, mime: str = "video/mp4"):
    name = {"image/jpeg": "thumbnail.jpg", "image/png": "thumbnail.png", "video/mp4": "music-video.mp4"}[mime]
    size = len(path) if isinstance(path, bytes) else path.stat().st_size
    spec = _request(key, "POST", "/media/uploads", request_id=str(uuid.uuid4()),
                    json={"filename": name, "contentType": mime, "size": size})
    target = _url(spec.get("uploadUrl"), ("r2.cloudflarestorage.com", "zernio.com"))
    identifier = spec.get("id") or ""
    if not target or not re.fullmatch(IDENTIFIER, identifier):
        raise ZernioError("Zernio returned an unexpected upload location.")
    try:
        # The signed storage link receives only the media. Never forward the API key.
        with nullcontext(path) if isinstance(path, bytes) else path.open("rb") as file:
            response = httpx.put(target, headers={"Content-Type": mime, "Content-Length": str(size)},
                                 content=file, timeout=180, trust_env=False, follow_redirects=False)
            response.raise_for_status()
    except (OSError, httpx.HTTPError):
        raise ZernioError("Media transfer interrupted. Nothing was submitted for publishing.") from None
    result = _request(key, "POST", f"/media/uploads/{identifier}/complete")
    url = _url(result.get("url"), ("zernio.com",))
    if not url or result.get("status") != "completed":
        raise ZernioError("Could not verify the uploaded media. No post was submitted.")
    return url


@dataclass
class Cover:
    """One local selection shared by the destinations for a single video."""
    image: tuple[str, bytes] | None = None
    frame_ms: int | None = None
    _url: str | None = None

    def apply(self, key: str, destination: dict, duration_ms: int):
        options = destination["platformOptions"]
        if self.frame_ms is not None:
            # Frame offsets keep TikTok from inserting a still into the video.
            field = "thumbOffset" if destination["platform"] == "instagram" else "videoCoverTimestampMs"
            options[field] = min(self.frame_ms, duration_ms - 1)
        elif self.image:
            if not self._url:
                try:
                    self._url = upload(key, self.image[1], self.image[0])
                except ZernioError:
                    raise ZernioError("Thumbnail transfer failed. This post was not sent.") from None
            options["thumbnailUrl"] = self._url


def publish(key, request_id, caption, destination, media_url):
    require_enabled(destination["platform"])
    if FULL_POST in caption or "{youtube}" in caption:
        raise Rejected("Missing full video link. Review the caption.")
    return _request(key, "POST", "/posts", request_id=request_id, json={
        "publishNow": True, "content": caption, "platforms": [destination],
        "mediaItems": [{"type": "video", "url": media_url}],
    })


def outcome(data, platform, account_id):
    destination = next((p for p in data.get("platforms", []) if
                        p.get("platform") == platform and p.get("accountId") == account_id), {})
    status = destination.get("status") or data.get("status")
    if status == "published":
        return "published", _url(destination.get("platformPostUrl"), (platform + ".com",)), None
    if status in ("failed", "cancelled", "canceled", "rejected"):
        return "failed", None, "Publishing failed. Check Zernio for the platform’s reason before trying again."
    return "processing", None, None


def post_link(post):
    """Only reuse the platform's public permalink. Strip tracking arguments."""
    if post.status != "published" or not post.url or post.linkable is False:
        return None
    if post.platform == "tiktok":
        if post.linkable is not True:
            return None
        pattern = r"tiktok\.com/@" + re.escape(post.username.lstrip("@")) + r"/video/[0-9]+/?"
    else:
        pattern = r"instagram\.com/(?:reel|p)/[a-zA-Z0-9_-]+/?"
    link = post.url.split("?")[0].split("#")[0]
    if len(link) <= MAX_POST_LINK and re.fullmatch(r"https://(?:www\.)?" + pattern, link, re.I):
        return link
    return None


def _cancel_daily_hold(key, post, data):
    """Only withdraw Studio's own single, unsent TikTok video held for the daily cap."""
    destinations = data.get("platforms") or []
    if post.platform != "tiktok" or len(destinations) != 1:
        return False
    dest = destinations[0]
    hold = dest.get("deferral") or {}
    if hold.get("reason") != "tiktok_daily_cap":
        return False
    if (data.get("status") != "scheduled" or data.get("content") != post.caption
            or dest.get("platform") != "tiktok" or dest.get("accountId") != post.account_id
            or dest.get("username") != post.username or dest.get("status") != "pending"
            or dest.get("publishAttempts") != 0 or any(dest.get(k) for k in (
                "platformPostId", "platformPostUrl", "publishedAt"))
            or _instant(hold.get("estimatedPublishAt")) <= datetime.now(timezone.utc) + timedelta(minutes=1)):
        post.message = "TikTok limit reached. Check the pending post in Zernio before retrying."
        return True
    require_enabled("tiktok")
    try:
        cancelled = _request(key, "DELETE", f"/posts/{post.remote_id}").get("deleted") is True
    except ZernioError:
        cancelled = False
    if cancelled:
        post.status = "failed"
        post.message = "TikTok limit reached. Queue entry cancelled. Retry manually when a slot opens."
    else:
        post.status, post.message = "unknown", "Could not confirm cancellation. Check the TikTok queue in Zernio."
    return True


def check(key, post):
    if post.status == "processing":
        job = _request(key, "GET", f"/jobs/job_post_{post.remote_id}")
        if job.get("status") in ("queued", "running") and not job.get("heldUntil"):
            return
    check_privacy = post.platform == "tiktok" and post.linkable is None
    data = _request(key, "GET", f"/posts/{post.remote_id}",
                    **({"params": {"include": "platformOptions"}} if check_privacy else {}))
    if data.get("id") != post.remote_id:
        raise ZernioError("Could not verify this post. Check Zernio.")
    if post.status == "processing" and _cancel_daily_hold(key, post, data):
        return
    if check_privacy:
        for dest in data.get("platforms", []):
            if dest.get("accountId") == post.account_id and dest.get("platform") == post.platform:
                privacy = (dest.get("platformOptions") or {}).get("privacyLevel")
                if privacy:
                    post.linkable = privacy == PUBLIC
    post.status, post.url, post.message = outcome(data, post.platform, post.account_id)
