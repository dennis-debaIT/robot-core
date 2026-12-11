"""News-Modul: RSS/Atom-Feeds auf dem Display.

* ``feeds.py``  – ``NewsFeedService`` (Feed-Katalog und eigene Feeds)
* ``router.py`` – ``/news`` (60 s Cache, Offline-Stand bis 48 h),
                  ``/news/article`` (Lesetext), ``/news/keywords``

Konfiguration: ``config["news"]``. Der Sync-Upload holt die Meldungen über
``router.get_news``.
"""
from __future__ import annotations

from typing import Any

from app.modules import ModuleSpec

from .router import router


def _int(value: Any, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(n, hi))


def _string_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(item) for item in value if str(item)]


def sanitize_selected_sources(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    from .feeds import NewsFeedService
    allowed = {feed["id"] for feed in NewsFeedService().list_catalog()}
    return [str(item) for item in value if str(item) in allowed or str(item).startswith("custom_")]


def sanitize_custom_feeds(value: Any) -> list[dict[str, str]]:
    if not isinstance(value, list):
        return []
    result = []
    seen_urls: set[str] = set()
    for item in value:
        if not isinstance(item, dict):
            continue
        url = str(item.get("url") or "").strip()
        label = str(item.get("label") or "").strip()
        if not url or not label or url in seen_urls:
            continue
        seen_urls.add(url)
        fmt = item.get("fmt", "rss")
        if fmt not in ("rss", "atom"):
            fmt = "rss"
        result.append({"url": url, "label": label, "fmt": fmt, "icon_url": str(item.get("icon_url") or "").strip()})
    return result


def normalize_config(news: dict[str, Any]) -> dict[str, Any]:
    news["enabled"] = bool(news.get("enabled", False))
    if "item_count" in news and "lookback_hours" not in news:  # alter Name
        news["lookback_hours"] = news.pop("item_count")
    else:
        news.pop("item_count", None)
    news["lookback_hours"] = _int(news.get("lookback_hours", 6), 6, 1, 24)
    news["selected_sources"] = sanitize_selected_sources(news.get("selected_sources"))
    news["default_collapsed"] = bool(news.get("default_collapsed", False))
    news["collapsed_count"] = _int(news.get("collapsed_count", 3), 3, 1, 10)
    news["custom_feeds"] = sanitize_custom_feeds(news.get("custom_feeds"))
    news["highlight_keywords"] = _string_list(news.get("highlight_keywords"))
    news["hide_keywords"] = _string_list(news.get("hide_keywords"))
    return news


MODULE = ModuleSpec(
    id="news",
    name="News",
    routers=(router,),
    config_defaults={
        "enabled": False,
        "lookback_hours": 6,
        "selected_sources": [],
        "default_collapsed": False,
        "collapsed_count": 3,
        "highlight_keywords": [],
        "hide_keywords": [],
    },
    normalize_config=normalize_config,
    display_enabled=lambda cfg: bool((cfg.get("news") or {}).get("enabled"))
    and bool((cfg.get("news") or {}).get("selected_sources")),
)
