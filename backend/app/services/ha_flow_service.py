"""Integrationen über Erika in Home Assistant einrichten.

Erika steuert dafür die normalen Einrichtungsabläufe von Home Assistant
(Config-, Options- und Reconfigure-Flows) über die REST-API und übersetzt
jeden Schritt in ein einfaches Formular-Format für die Admin-Seite:

    {"type": "form", "flow_id", "step_id", "title", "description",
     "fields": [{name, label, description, kind, required, default, options, multiple}],
     "errors": {feld|"base": text}}

Die Texte (Feldnamen, Fehlermeldungen) holt Erika aus den Übersetzungen der
Integration (Websocket "frontend/get_translations"), damit dieselben deutschen
Bezeichnungen erscheinen wie in Home Assistant selbst.

Eingaben (z. B. Passwörter) werden nur an Home Assistant durchgereicht und
nie gespeichert oder protokolliert.
"""
from __future__ import annotations

import asyncio
import json
import re
import threading
import time
from typing import Any

from app.services import http_pool

KINDS = {
    # Art → (REST-Pfad, Übersetzungs-Kategorie)
    "config": ("/api/config/config_entries/flow", "config"),
    "reconfigure": ("/api/config/config_entries/flow", "config"),
    "options": ("/api/config/config_entries/options/flow", "options"),
}

_FLOW_ID_RE = re.compile(r"^[A-Za-z0-9_-]{6,64}$")
_DOMAIN_RE = re.compile(r"^[a-z0-9_]{2,64}$")
_ENTRY_ID_RE = re.compile(r"^[A-Za-z0-9_-]{6,64}$")

# Häufige Verweise in Übersetzungen eigener Integrationen, die HA sonst selbst auflöst
_COMMON = {
    "common::config_flow::data::username": "Benutzername",
    "common::config_flow::data::password": "Passwort",
    "common::config_flow::data::email": "E-Mail",
    "common::config_flow::data::host": "Host",
    "common::config_flow::data::port": "Port",
    "common::config_flow::data::api_key": "API-Schlüssel",
    "common::config_flow::data::access_token": "Zugriffstoken",
    "common::config_flow::data::name": "Name",
    "common::config_flow::data::location": "Standort",
    "common::config_flow::data::latitude": "Breitengrad",
    "common::config_flow::data::longitude": "Längengrad",
    "common::config_flow::data::country": "Land",
    "common::config_flow::data::url": "URL",
    "common::config_flow::error::cannot_connect": "Verbindung fehlgeschlagen.",
    "common::config_flow::error::invalid_auth": "Anmeldung fehlgeschlagen.",
    "common::config_flow::error::invalid_api_key": "Ungültiger API-Schlüssel.",
    "common::config_flow::error::unknown": "Unerwarteter Fehler.",
    "common::config_flow::abort::already_configured_device": "Gerät ist bereits eingerichtet.",
    "common::config_flow::abort::already_configured_account": "Konto ist bereits eingerichtet.",
    "common::config_flow::abort::already_configured_service": "Dienst ist bereits eingerichtet.",
    "common::config_flow::abort::single_instance_allowed": "Bereits eingerichtet, nur eine Einrichtung möglich.",
    "common::config_flow::abort::reauth_successful": "Erneute Anmeldung erfolgreich.",
    "common::config_flow::abort::reconfigure_successful": "Neu konfiguriert.",
}
_SECRET_NAMES = {"password", "api_key", "token", "access_token", "secret", "client_secret", "pin"}

_TR_CACHE: dict[tuple[str, str], tuple[float, dict[str, str]]] = {}
_TR_LOCK = threading.Lock()
_TR_TTL = 600


class FlowError(Exception):
    """Fehler, der so an die Admin-Seite gehen darf (ohne Interna)."""


def _provider():
    from app.services.homeassistant_service import HomeAssistantService
    p = HomeAssistantService().provider
    if not getattr(p, "_token", None):
        raise FlowError("Home Assistant ist nicht verbunden.")
    return p


def _request(method: str, path: str, body: Any = None, timeout: float = 30) -> Any:
    p = _provider()
    data = json.dumps(body).encode() if body is not None else None
    try:
        _, _, raw = http_pool.request(
            method, f"{p._base_url}{path}", data,
            {"Authorization": f"Bearer {p._token}", "Content-Type": "application/json"},
            timeout=timeout,
        )
    except http_pool.HTTPError as exc:
        text = (exc.body or b"").decode("utf-8", "replace")
        try:
            msg = json.loads(text).get("message") or text
        except Exception:  # noqa: BLE001
            msg = text
        if exc.code == 404:
            raise FlowError("Dieser Einrichtungsschritt ist abgelaufen. Bitte neu starten.") from None
        if exc.code == 400 and "Invalid handler" in str(msg):
            raise FlowError("Für diese Integration gibt es in Home Assistant keinen Einrichtungsassistenten "
                            "(oder sie ist nicht installiert).") from None
        raise FlowError(f"Home Assistant meldet: {str(msg)[:300] or f'HTTP {exc.code}'}") from None
    except Exception as exc:  # noqa: BLE001
        raise FlowError(f"Home Assistant nicht erreichbar ({type(exc).__name__}).") from None
    return json.loads(raw.decode() or "null") if raw else None


# ── Übersetzungen ─────────────────────────────────────────────────────

async def _ws_translations(url: str, token: str, domain: str, language: str) -> dict[str, str]:
    import websockets
    out: dict[str, str] = {}
    async with websockets.connect(url, max_size=8_000_000, open_timeout=8, close_timeout=2) as ws:
        await asyncio.wait_for(ws.recv(), 8)
        await ws.send(json.dumps({"type": "auth", "access_token": token}))
        if json.loads(await asyncio.wait_for(ws.recv(), 8)).get("type") != "auth_ok":
            return out
        for i, cat in enumerate(("config", "options", "selector", "title"), 1):
            await ws.send(json.dumps({"id": i, "type": "frontend/get_translations", "language": language,
                                      "category": cat, "integration": [domain]}))
            r = json.loads(await asyncio.wait_for(ws.recv(), 10))
            out.update(((r.get("result") or {}).get("resources") or {}))
    return out


def translations(domain: str, language: str = "de") -> dict[str, str]:
    """Übersetzungen einer Integration (gecacht). Leer, wenn nicht abrufbar."""
    key = (domain, language)
    with _TR_LOCK:
        hit = _TR_CACHE.get(key)
        if hit and time.monotonic() - hit[0] < _TR_TTL:
            return hit[1]
    res: dict[str, str] = {}
    try:
        p = _provider()
        url = p._base_url.replace("https://", "wss://").replace("http://", "ws://") + "/api/websocket"
        res = asyncio.run(_ws_translations(url, p._token, domain, language))
        if language != "en":
            # Fehlende deutsche Texte mit Englisch auffüllen
            en = asyncio.run(_ws_translations(url, p._token, domain, "en"))
            res = {**en, **res}
    except Exception:  # noqa: BLE001 — ohne Übersetzung geht es auch, nur mit Rohnamen
        res = {}
    with _TR_LOCK:
        _TR_CACHE[key] = (time.monotonic(), res)
    return res


def _resolve(text: str | None) -> str:
    if not text:
        return ""
    return re.sub(r"\[%key:([^%]+)%\]", lambda m: _COMMON.get(m.group(1), m.group(1).rsplit("::", 1)[-1]), text)


def _fill(text: str, placeholders: dict | None) -> str:
    if not text or not placeholders:
        return text
    for k, v in placeholders.items():
        text = text.replace("{" + str(k) + "}", str(v))
    return text


def _humanize(name: str) -> str:
    return name.replace("_", " ").strip().capitalize()


# ── Schritt-Umwandlung ────────────────────────────────────────────────

def _field(item: dict, tr: dict[str, str], base: str, domain: str) -> dict[str, Any]:
    name = str(item.get("name") or "")
    sel = item.get("selector") or {}
    label = _resolve(tr.get(f"{base}.data.{name}")) or _COMMON.get(f"common::config_flow::data::{name}") or _humanize(name)
    field: dict[str, Any] = {
        "name": name,
        "label": label,
        "description": _resolve(tr.get(f"{base}.data_description.{name}")),
        "required": bool(item.get("required")),
        "default": item.get("default", item.get("suggested_value")),
        "kind": "text",
        "options": [],
        "multiple": False,
    }
    if isinstance(item.get("description"), dict) and "suggested_value" in item["description"]:
        field["default"] = item["description"]["suggested_value"]

    def opts(values: Any, tkey: str | None) -> list[dict[str, str]]:
        out = []
        if isinstance(values, dict):
            values = [[k, v] for k, v in values.items()]
        for v in values or []:
            if isinstance(v, dict):
                val, lab = str(v.get("value")), str(v.get("label") or v.get("value"))
            elif isinstance(v, (list, tuple)) and len(v) == 2:
                val, lab = str(v[0]), str(v[1])
            else:
                val, lab = str(v), str(v)
            if tkey:
                lab = _resolve(tr.get(f"component.{domain}.selector.{tkey}.options.{val}")) or lab
            out.append({"value": val, "label": lab})
        return out

    if "select" in sel:
        s = sel["select"] or {}
        field.update(kind="select", options=opts(s.get("options"), s.get("translation_key")),
                     multiple=bool(s.get("multiple")))
    elif "boolean" in sel or item.get("type") == "boolean":
        field["kind"] = "boolean"
    elif "number" in sel or item.get("type") in ("integer", "float"):
        n = sel.get("number") or {}
        field.update(kind="number", min=n.get("min", item.get("valueMin")), max=n.get("max", item.get("valueMax")),
                     step=n.get("step", 1 if item.get("type") == "integer" else "any"),
                     unit=n.get("unit_of_measurement"))
    elif "text" in sel:
        t = sel.get("text") or {}
        ttype = t.get("type") or "text"
        field["kind"] = "password" if ttype == "password" else ("textarea" if t.get("multiline") else "text")
        field["input_type"] = ttype if ttype in ("email", "url", "tel") else "text"
    elif item.get("type") == "select":
        field.update(kind="select", options=opts(item.get("options"), None))
    elif item.get("type") == "multi_select":
        field.update(kind="select", options=opts(item.get("options"), None), multiple=True)
    elif item.get("type") == "constant":
        field.update(kind="constant", default=item.get("value"))
    elif sel:
        # Unbekannter Selektor (Gerät, Entität, Ort …): als Text, mit Hinweis
        field["kind"] = "text"
        field["unsupported"] = next(iter(sel.keys()))
    if field["kind"] == "text" and name.lower() in _SECRET_NAMES:
        field["kind"] = "password"
    return field


def normalize_step(step: dict, kind: str, domain: str) -> dict[str, Any]:
    """HA-Schritt → einfaches Format für die Admin-Seite."""
    cat = KINDS[kind][1]
    tr = translations(domain) if domain else {}
    stype = step.get("type")
    step_id = str(step.get("step_id") or "")
    ph = step.get("description_placeholders") or {}
    base = f"component.{domain}.{cat}.step.{step_id}"
    out: dict[str, Any] = {
        "type": stype,
        "kind": kind,
        "domain": domain,
        "integration": _resolve(tr.get(f"component.{domain}.title")) or _humanize(domain),
        "flow_id": step.get("flow_id"),
        "step_id": step_id,
        "title": _fill(_resolve(tr.get(f"{base}.title")), ph),
        "description": _fill(_resolve(tr.get(f"{base}.description")), ph),
    }
    if stype == "form":
        out["fields"] = [_field(i, tr, base, domain) for i in (step.get("data_schema") or [])]
        out["errors"] = {
            k: _resolve(tr.get(f"component.{domain}.{cat}.error.{v}")) or _COMMON.get(f"common::config_flow::error::{v}") or str(v)
            for k, v in (step.get("errors") or {}).items()
        }
        out["last_step"] = step.get("last_step")
    elif stype == "menu":
        mo = step.get("menu_options") or []
        if isinstance(mo, dict):
            mo = list(mo.keys())
        out["menu"] = [{"value": o, "label": _resolve(tr.get(f"{base}.menu_options.{o}")) or _humanize(o)} for o in mo]
    elif stype == "abort":
        reason = str(step.get("reason") or "")
        out["reason"] = reason
        out["message"] = (_fill(_resolve(tr.get(f"component.{domain}.{cat}.abort.{reason}")), ph)
                          or _COMMON.get(f"common::config_flow::abort::{reason}") or _humanize(reason))
    elif stype == "create_entry":
        out["message"] = f"„{step.get('title') or out['integration']}“ ist eingerichtet." if kind == "config" else "Gespeichert."
        out["entry_title"] = step.get("title") or ""
        out["entry_id"] = str(((step.get("result") or {}) if isinstance(step.get("result"), dict) else {}).get("entry_id") or "")
    elif stype == "external":
        out["url"] = step.get("url") or ""
        out["message"] = "Bitte im geöffneten Fenster anmelden und danach hier auf „Weiter“ tippen."
    elif stype == "progress":
        out["message"] = _fill(_resolve(tr.get(f"component.{domain}.{cat}.progress.{step.get('progress_action')}")), ph) \
            or "Home Assistant arbeitet …"
    return out


# ── Abläufe ───────────────────────────────────────────────────────────

def _entry(entry_id: str) -> dict:
    if not _ENTRY_ID_RE.match(entry_id or ""):
        raise FlowError("Ungültige Integration.")
    for e in _request("GET", "/api/config/config_entries/entry") or []:
        if e.get("entry_id") == entry_id:
            return e
    raise FlowError("Diese Integration gibt es in Home Assistant nicht mehr.")


def start(kind: str, domain: str = "", entry_id: str = "") -> dict[str, Any]:
    if kind not in KINDS:
        raise FlowError("Unbekannte Art.")
    path = KINDS[kind][0]
    if kind == "config":
        if not _DOMAIN_RE.match(domain or ""):
            raise FlowError("Ungültige Integration.")
        step = _request("POST", path, {"handler": domain, "show_advanced_options": False})
    else:
        e = _entry(entry_id)
        domain = e.get("domain") or ""
        if kind == "options":
            if not e.get("supports_options"):
                raise FlowError("Diese Integration hat keine Optionen.")
            step = _request("POST", path, {"handler": entry_id})
        else:
            if not e.get("supports_reconfigure"):
                raise FlowError("Diese Integration lässt sich nicht nachträglich umkonfigurieren.")
            step = _request("POST", path, {"handler": domain, "show_advanced_options": False, "entry_id": entry_id})
    return normalize_step(step or {}, kind, domain)


def submit(kind: str, flow_id: str, domain: str, data: dict | None) -> dict[str, Any]:
    if kind not in KINDS or not _FLOW_ID_RE.match(flow_id or ""):
        raise FlowError("Ungültiger Einrichtungsschritt.")
    step = _request("POST", f"{KINDS[kind][0]}/{flow_id}", data or {}, timeout=60)
    return normalize_step(step or {}, kind, domain if _DOMAIN_RE.match(domain or "") else "")


def cancel(kind: str, flow_id: str) -> None:
    if kind not in KINDS or not _FLOW_ID_RE.match(flow_id or ""):
        raise FlowError("Ungültiger Einrichtungsschritt.")
    try:
        _request("DELETE", f"{KINDS[kind][0]}/{flow_id}")
    except FlowError:
        pass   # schon abgelaufen — egal


def reload_entry(entry_id: str) -> None:
    _entry(entry_id)
    _request("POST", f"/api/config/config_entries/entry/{entry_id}/reload", {}, timeout=60)


def remove_entry(entry_id: str) -> dict[str, Any]:
    e = _entry(entry_id)
    res = _request("DELETE", f"/api/config/config_entries/entry/{entry_id}", timeout=60) or {}
    return {"domain": e.get("domain"), "title": e.get("title"), "require_restart": bool(res.get("require_restart"))}
