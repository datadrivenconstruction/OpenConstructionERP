"""Read-only copy of the public community feed for the in-app Community drawer.

The browser never calls the community site itself: the backend fetches
``feed.json`` once per :data:`CACHE_TTL_S`, keeps only ERP topics and the
fields the drawer shows, and serves that. An install without internet, one
whose administrator set :data:`DISABLE_ENV`, or a workspace that hides
community links gets an empty answer with a reason instead of an error.
"""

from __future__ import annotations

import os
import time
from typing import Any

import httpx

from app.core.app_branding import read_branding

FEED_URL = "https://openconstructionerp.com/community/feed.json"
#: Topics with site votes and the key the community page opens a topic by.
TOPICS_URL = "https://openconstructionerp.com/api/community/topics?product=erp&sort=wanted&limit=500"
COMMUNITY_URL = "https://openconstructionerp.com/community"
#: Administrator switch that keeps this feature off the network.
DISABLE_ENV = "OE_DISABLE_COMMUNITY_FEED"
CACHE_TTL_S = 10 * 60
TIMEOUT_S = 6.0
PRODUCT = "erp"
MAX_ITEMS = 500
MAX_TITLE = 300
MAX_EXCERPT = 400

TYPES = frozenset({"idea", "question", "bug", "other"})
STATUSES = frozenset({"new", "planned", "in_progress", "answered", "shipped", "declined"})
_TRUTHY = frozenset({"1", "true", "yes", "on"})
_URL_PREFIXES = ("https://openconstructionerp.com/", "https://github.com/datadrivenconstruction/")

_cache: dict[str, Any] = {}


def feed_disabled() -> bool:
    """True when the administrator turned the outbound fetch off."""
    return (os.environ.get(DISABLE_ENV) or "").strip().lower() in _TRUTHY


def _safe_url(raw: Any) -> str | None:
    if isinstance(raw, str) and raw.startswith(_URL_PREFIXES):
        return raw
    return None


def _text(raw: Any, limit: int) -> str:
    return raw.strip()[:limit] if isinstance(raw, str) else ""


def _count(raw: Any) -> int:
    return raw if isinstance(raw, int) and not isinstance(raw, bool) and raw >= 0 else 0


def normalise_item(raw: Any) -> dict[str, Any] | None:
    """One ERP topic with only the fields the drawer shows, or None when unusable."""
    if not isinstance(raw, dict) or raw.get("product") != PRODUCT:
        return None
    title = _text(raw.get("title"), MAX_TITLE)
    item_id = _text(raw.get("id"), 120)
    if not title or not item_id:
        return None
    release = raw.get("release") if isinstance(raw.get("release"), dict) else {}
    return {
        "id": item_id,
        "number": _count(raw.get("number")) or None,
        "type": raw.get("type") if raw.get("type") in TYPES else "other",
        "status": raw.get("status") if raw.get("status") in STATUSES else "new",
        "title": title,
        "excerpt": _text(raw.get("excerpt"), MAX_EXCERPT),
        "module": _text(raw.get("module"), 80) or None,
        "url": _safe_url(raw.get("url")),
        "votes": _count(raw.get("votes")),
        "comments": _count(raw.get("comments")),
        "created": _text(raw.get("created"), 40) or None,
        "updated": _text(raw.get("updated"), 40) or None,
        "closed": _text(raw.get("closed"), 40) or None,
        "release_version": _text(release.get("version"), 20) or None,
        "release_url": _safe_url(release.get("url")),
        "key": None,
    }


def normalise_feed(raw: Any) -> list[dict[str, Any]]:
    """ERP topics of a raw feed document; anything malformed is skipped."""
    items = raw.get("items") if isinstance(raw, dict) else None
    if not isinstance(items, list):
        return []
    out = [n for n in (normalise_item(i) for i in items) if n is not None]
    return out[:MAX_ITEMS]


def merge_topics(items: list[dict[str, Any]], raw: Any) -> None:
    """Attach the site key and combined votes (site + GitHub) to feed items, matched by url."""
    topics = raw.get("topics") if isinstance(raw, dict) else None
    if not isinstance(topics, list):
        return
    by_url = {t.get("url"): t for t in topics if isinstance(t, dict) and isinstance(t.get("url"), str)}
    for item in items:
        topic = by_url.get(item["url"]) if item["url"] else None
        if topic is None:
            continue
        key = _text(topic.get("key"), 120)
        if key:
            item["key"] = key
        item["votes"] = max(item["votes"], _count(topic.get("votes")))


def _answer(state: str, items: list[dict[str, Any]], generated: str | None = None) -> dict[str, Any]:
    return {
        "state": state,
        "generated": generated,
        "community_url": COMMUNITY_URL,
        # Site votes need a session on an allowlisted origin; customer installs vote on the site.
        "vote_in_app": False,
        "items": items,
    }


async def get_feed(*, client: httpx.AsyncClient | None = None, now: float | None = None) -> dict[str, Any]:
    """The cached ERP feed, or an empty answer whose ``state`` says why.

    States: ``ok``, ``stale`` (fetch failed, older copy served), ``offline``
    (fetch failed, nothing cached), ``disabled`` (env switch or branding).
    """
    if feed_disabled() or read_branding().get("show_community_links") is False:
        return _answer("disabled", [])
    t = time.time() if now is None else now
    cached = _cache.get("data")
    if cached and t - _cache.get("at", 0.0) < CACHE_TTL_S:
        return cached
    if client is None:
        async with httpx.AsyncClient(timeout=TIMEOUT_S, follow_redirects=False) as own:
            return await _refresh(own, t, cached)
    return await _refresh(client, t, cached)


async def _get_json(client: httpx.AsyncClient, url: str) -> Any:
    resp = await client.get(url, timeout=TIMEOUT_S)
    resp.raise_for_status()
    return resp.json()


async def _refresh(client: httpx.AsyncClient, t: float, cached: dict[str, Any] | None) -> dict[str, Any]:
    try:
        doc = await _get_json(client, FEED_URL)
    except (httpx.HTTPError, ValueError):
        if cached:
            return {**cached, "state": "stale"}
        return _answer("offline", [])
    items = normalise_feed(doc)
    try:
        merge_topics(items, await _get_json(client, TOPICS_URL))
    except (httpx.HTTPError, ValueError):
        pass  # feed alone is still useful; links fall back to the topic url
    generated = doc.get("generated") if isinstance(doc, dict) and isinstance(doc.get("generated"), str) else None
    data = _answer("ok", items, generated)
    _cache.update(data=data, at=t)
    return data


def clear_cache() -> None:
    """Forget the cached copy (tests, branding changes)."""
    _cache.clear()
