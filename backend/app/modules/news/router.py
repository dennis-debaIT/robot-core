"""News-Endpunkte: Feeds laden (parallel, 60 s Cache, Offline-Stand bis 48 h),
Artikel-Lesetext und Schlüsselwörter."""
from __future__ import annotations

import concurrent.futures as _cf
import time as _t
import urllib.request as _req
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from app.api.admin_auth import require_admin

from app.services import last_good as _last_good
from app.services.integration_config_service import IntegrationConfigService

from .feeds import NewsFeedService

router = APIRouter()

_news_cache: dict[str, Any] = {"items": [], "fetched_at": 0.0, "source_ids": []}
_NEWS_TTL = 60


def _feed_hosts(feeds: list[dict[str, Any]]) -> str:
    from urllib.parse import urlparse
    hosts = sorted({urlparse(f.get("url", "")).hostname or "?" for f in feeds})
    return ", ".join(hosts[:4]) + (f" (+{len(hosts) - 4})" if len(hosts) > 4 else "") if hosts else "News-Feeds"


def _fetch_feed(feed: dict[str, Any]) -> list[dict[str, str]]:
    try:
        req = _req.Request(feed["url"], headers={"User-Agent": "Mozilla/5.0"})
        for last_try in (False, True):          # n-tv liefert ab und zu eine leere Seite, die nächste stimmt
            try:
                with _req.urlopen(req, timeout=10 if last_try else 6) as resp:
                    root = ET.fromstring(resp.read())
                break
            except (ET.ParseError, OSError):
                if last_try:
                    raise
    except Exception as exc:
        from app.audit.service import AuditService
        AuditService().log_warn(source="news", message=f"News-Feed '{feed.get('id', '?')}' konnte nicht geladen werden ({feed.get('url', '')}): {type(exc).__name__}: {exc}")
        return []

    _CONTENT_NS = {"content": "http://purl.org/rss/1.0/modules/content/"}

    def _clean(html: str) -> str:
        """Entfernt HTML-Tags für die Beschreibung."""
        import re
        return re.sub(r"<[^>]+>", "", html).strip()

    items: list[dict[str, str]] = []
    if feed["fmt"] == "rss":
        channel = root.find("channel")
        for item in (channel.findall("item") if channel is not None else [])[:25]:
            title = (item.findtext("title") or "").strip()
            if not title:
                continue
            if feed.get("kicker"):
                kicker = (item.findtext("kicker") or "").strip()
                if kicker:
                    title = f"{kicker} - {title}"
            pub_raw = (item.findtext("pubDate") or "").strip()
            pub_iso = ""
            try:
                pub_iso = parsedate_to_datetime(pub_raw).isoformat()
            except Exception:
                try:
                    pub_iso = datetime.fromisoformat(pub_raw.replace("Z", "+00:00")).isoformat()
                except Exception:
                    pass
            # content:encoded = voller Artikeltext; description = Teaser
            full = (item.findtext("content:encoded", namespaces=_CONTENT_NS) or "").strip()
            desc = _clean(item.findtext("description") or "")
            items.append(
                {
                    "title": title,
                    "pub_date": pub_iso,
                    "link": (item.findtext("link") or "").strip(),
                    "description": desc,
                    "content": full,
                    "source": feed["label"],
                    "source_key": feed["id"],
                    "icon_url": feed.get("icon_url"),
                }
            )
    else:
        ns = {"a": "http://www.w3.org/2005/Atom"}
        for entry in root.findall("a:entry", ns)[:25]:
            title = (entry.findtext("a:title", namespaces=ns) or "").strip()
            if not title:
                continue
            if any(title.lower().startswith(prefix) for prefix in feed.get("exclude_title_prefixes", [])):
                continue
            pub_raw = (
                entry.findtext("a:published", namespaces=ns)
                or entry.findtext("a:updated", namespaces=ns)
                or ""
            )
            try:
                pub_iso = datetime.fromisoformat(pub_raw.replace("Z", "+00:00")).isoformat()
            except Exception:
                pub_iso = ""
            link_el = entry.find("a:link", ns)
            link_url = (link_el.get("href") if link_el is not None else "") or ""
            full = (entry.findtext("a:content", namespaces=ns) or "").strip()
            desc = _clean(entry.findtext("a:summary", namespaces=ns) or "")
            items.append(
                {
                    "title": title,
                    "pub_date": pub_iso,
                    "link": link_url,
                    "description": desc,
                    "content": full,
                    "source": feed["label"],
                    "source_key": feed["id"],
                    "icon_url": feed.get("icon_url"),
                }
            )
    return items


def _news_response(items: list[dict[str, Any]], cached: bool) -> dict[str, Any]:
    settings = IntegrationConfigService()
    lookback_hours = settings.get_news_lookback_hours()
    selected_sources = settings.get_news_selected_sources()
    display_settings = settings.get_news_display_settings()
    custom_feeds = settings.get_news_custom_feeds()
    cutoff = datetime.now(timezone.utc) - timedelta(hours=lookback_hours)

    def _pd(value: str) -> datetime:
        try:
            dt = datetime.fromisoformat(value)
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except Exception:
            return datetime.min.replace(tzinfo=timezone.utc)

    filtered = [item for item in items if _pd(item["pub_date"]) >= cutoff]
    return {
        "items": filtered,
        "cached": cached,
        "lookback_hours": lookback_hours,
        "display": display_settings,
        "sources": NewsFeedService(custom_feeds).active_sources_payload(selected_sources),
        "keywords": settings.get_news_keywords(),
    }


@router.get("/news")
def get_news() -> dict[str, Any]:
    now = _t.time()
    cfg = IntegrationConfigService()
    selected_source_ids = cfg.get_news_selected_sources()
    custom_feeds = cfg.get_news_custom_feeds()
    if (
        now - _news_cache["fetched_at"] < _NEWS_TTL
        and _news_cache["items"]
        and _news_cache.get("source_ids") == selected_source_ids
    ):
        return _news_response(_news_cache["items"], cached=True)

    try:
        feeds = NewsFeedService(custom_feeds).active_feeds(selected_source_ids)
        with _cf.ThreadPoolExecutor(max_workers=2) as ex:
            results = list(ex.map(_fetch_feed, feeds))
        combined = [item for feed_items in results for item in feed_items]

        def _pd(value: str) -> datetime:
            try:
                dt = datetime.fromisoformat(value)
                return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
            except Exception:
                return datetime.min.replace(tzinfo=timezone.utc)

        combined.sort(key=lambda item: _pd(item["pub_date"]), reverse=True)
        if not combined:
            # Alle Feeds fehlgeschlagen (z.B. Internet weg): letzten Stand behalten
            _last_good.mark_failed("news", "News", _feed_hosts(feeds))
            fallback = _news_cache["items"] or _last_good.recall("news", max_age_s=48 * 3600)
            if fallback:
                if not _news_cache["items"]:
                    _news_cache["items"] = fallback
                return _news_response(fallback, cached=True)
        else:
            _last_good.remember("news", combined)
        _news_cache["items"] = combined
        _news_cache["fetched_at"] = now
        _news_cache["source_ids"] = selected_source_ids
        return _news_response(combined, cached=False)
    except Exception as exc:
        _last_good.mark_failed("news", "News", "News-Feeds", f"{type(exc).__name__}: {exc}")
        fallback = _news_cache["items"] or _last_good.recall("news", max_age_s=48 * 3600)
        if fallback:
            return _news_response(fallback, cached=True)
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.get("/news/article")
def get_news_article(url: str) -> dict[str, Any]:
    """Lädt einen Artikel-URL und extrahiert den Lesetext via trafilatura."""
    if not url.startswith(("http://", "https://")):
        raise HTTPException(status_code=400, detail="Ungültige URL")
    try:
        import trafilatura
        req = _req.Request(url, headers={
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            ),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "de-DE,de;q=0.9",
        })
        try:
            with _req.urlopen(req, timeout=12) as resp:
                downloaded = resp.read().decode("utf-8", errors="replace")
        except Exception as fetch_exc:
            from app.audit.service import AuditService
            AuditService().log_warn(source="news", message=f"News-Artikel konnte nicht geladen werden ({url}): {type(fetch_exc).__name__}: {fetch_exc}")
            raise HTTPException(status_code=502, detail=f"Seite konnte nicht geladen werden: {fetch_exc}") from fetch_exc
        if not downloaded:
            raise HTTPException(status_code=502, detail="Seite konnte nicht geladen werden")
        result = trafilatura.extract(
            downloaded,
            include_comments=False,
            include_tables=True,
            include_images=True,
            output_format="html",
            with_metadata=True,
            favor_precision=True,
        )
        if not result:
            raise HTTPException(status_code=422, detail="Kein Artikeltext gefunden")
        meta = trafilatura.extract_metadata(downloaded)
        return {
            "url": url,
            "title": meta.title if meta else "",
            "author": meta.author if meta else "",
            "date": meta.date if meta else "",
            "sitename": meta.sitename if meta else "",
            "html": result,
        }
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.post("/news/keywords", dependencies=[Depends(require_admin)])
def set_news_keywords(payload: dict) -> dict[str, Any]:
    """Speichert Hervorheben- und Ausblenden-Keywords für den News-Feed."""
    highlight = [str(k).strip() for k in (payload.get("highlight") or []) if str(k).strip()]
    hide      = [str(k).strip() for k in (payload.get("hide")      or []) if str(k).strip()]
    IntegrationConfigService().update_config({
        "news": {"highlight_keywords": highlight, "hide_keywords": hide}
    })
    return {"highlight": highlight, "hide": hide}
