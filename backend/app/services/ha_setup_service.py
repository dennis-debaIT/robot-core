"""Integrationen finden, installieren und in Erika einbinden.

Ergänzt ``ha_flow_service`` (die eigentlichen Einrichtungsschritte):

* ``catalog(q)``        – Suche im Integrationskatalog von Home Assistant
* ``discovered()``      – Geräte, die HA selbst im Netz gefunden hat
* ``resume(flow_id)``   – einen solchen Vorschlag weiterführen
* ``hacs_*``            – HACS einrichten und Integrationen daraus installieren
                          (fremder Code — nur mit ausdrücklicher Bestätigung)
* ``suggest_adoption`` / ``adopt`` – neue Geräte einer Integration den
                          Erika-Bereichen (Lichter, Kameras, Roboter) zuordnen

Alle Zugriffe laufen mit dem HA-Zugang von Erika über REST bzw. Websocket.
"""
from __future__ import annotations

import asyncio
import json
import re
import threading
import time
from typing import Any

from app.services.ha_flow_service import FlowError, _provider, _request, normalize_step

_CACHE: dict[str, tuple[float, Any]] = {}
_LOCK = threading.Lock()
_CATALOG_TTL = 3600

# Entdeckungs-Quellen, die HA als Vorschlag anlegt
_DISCOVERY_SOURCES = {"zeroconf", "ssdp", "dhcp", "bluetooth", "usb", "homekit", "mqtt", "discovery",
                      "integration_discovery", "hassio"}
# Diese Vorschläge sind keine Geräte, sondern HA-Interna — nicht anbieten
_DISCOVERY_SKIP = {"upnp"}

_HACS_ADDON = "cb646a50_get"
_HACS_ADDON_REPO = "https://github.com/hacs/addons"
_REPO_ID_RE = re.compile(r"^[0-9]{1,15}$")
_ENTRY_ID_RE = re.compile(r"^[A-Za-z0-9_-]{6,64}$")
_FLOW_ID_RE = re.compile(r"^[A-Za-z0-9_-]{6,64}$")


# ── Websocket ─────────────────────────────────────────────────────────

async def _ws_session(url: str, token: str, commands: list[dict]) -> list[dict]:
    import websockets
    out: list[dict] = []
    async with websockets.connect(url, max_size=60_000_000, open_timeout=8, close_timeout=2) as ws:
        await asyncio.wait_for(ws.recv(), 8)
        await ws.send(json.dumps({"type": "auth", "access_token": token}))
        if json.loads(await asyncio.wait_for(ws.recv(), 8)).get("type") != "auth_ok":
            raise FlowError("Home Assistant hat den Zugang abgelehnt.")
        for i, cmd in enumerate(commands, 1):
            await ws.send(json.dumps({"id": i, **cmd}))
            while True:
                r = json.loads(await asyncio.wait_for(ws.recv(), 120))
                if r.get("id") == i and r.get("type") == "result":
                    out.append(r)
                    break
    return out


def _ws(*commands: dict) -> list[dict]:
    p = _provider()
    url = p._base_url.replace("https://", "wss://").replace("http://", "ws://") + "/api/websocket"
    try:
        return asyncio.run(_ws_session(url, p._token, list(commands)))
    except FlowError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise FlowError(f"Home Assistant nicht erreichbar ({type(exc).__name__}).") from None


def _ws_result(cmd: dict, error_text: str = "") -> Any:
    r = _ws(cmd)[0]
    if not r.get("success"):
        err = r.get("error") or {}
        if err.get("code") == "unknown_command":
            raise FlowError(error_text or "Home Assistant kennt diesen Befehl nicht.")
        raise FlowError(f"Home Assistant meldet: {str(err.get('message') or err)[:300]}")
    return r.get("result")


def _cached(key: str, ttl: float, fn):
    with _LOCK:
        hit = _CACHE.get(key)
        if hit and time.monotonic() - hit[0] < ttl:
            return hit[1]
    val = fn()
    with _LOCK:
        _CACHE[key] = (time.monotonic(), val)
    return val


def _drop_cache(*keys: str) -> None:
    with _LOCK:
        for k in keys:
            _CACHE.pop(k, None)


# ── Katalog ───────────────────────────────────────────────────────────

def _flatten_catalog(desc: dict) -> list[dict[str, Any]]:
    """integration/descriptions → flache Liste einrichtbarer Integrationen."""
    items: dict[str, dict[str, Any]] = {}

    def add(domain: str, info: dict, brand: str = "", custom: bool = False) -> None:
        if not isinstance(info, dict) or domain in items:
            return
        if info.get("integration_type") == "virtual":
            target = info.get("supported_by")
            if target:   # Marke, die von einer anderen Integration abgedeckt wird
                items.setdefault(f"{domain}>{target}", {
                    "domain": target, "name": info.get("name") or domain, "brand": brand,
                    "custom": custom, "local": None, "alias": True})
            return
        if not info.get("config_flow"):
            return
        iot = str(info.get("iot_class") or "")
        items[domain] = {
            "domain": domain, "name": info.get("name") or domain, "brand": brand, "custom": custom,
            "local": iot.startswith("local") if iot else None, "alias": False,
        }

    for section, custom in (("core", False), ("custom", True)):
        for domain, info in ((desc.get(section) or {}).get("integration") or {}).items():
            if isinstance(info, dict) and isinstance(info.get("integrations"), dict):
                brand = info.get("name") or domain
                for sub, sinfo in info["integrations"].items():
                    add(sub, sinfo, brand, custom)
            else:
                add(domain, info, "", custom)
    return list(items.values())


def _catalog_all() -> list[dict[str, Any]]:
    return _cached("catalog", _CATALOG_TTL,
                   lambda: _flatten_catalog(_ws_result({"type": "integration/descriptions"}) or {}))


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9äöüß]+", " ", (text or "").lower()).strip()


def catalog(q: str, limit: int = 30) -> list[dict[str, Any]]:
    """Suche nach Name, Marke oder Domäne; Treffer am Wortanfang zuerst."""
    nq = _norm(q)
    if len(nq) < 2:
        return []
    installed = {str(e.get("domain")) for e in (_request("GET", "/api/config/config_entries/entry") or [])}
    hits = []
    for it in _catalog_all():
        hay = _norm(f"{it['name']} {it['brand']} {it['domain'].replace('_', ' ')}")
        if nq not in hay:
            continue
        rank = 0 if hay.startswith(nq) or _norm(it["name"]).startswith(nq) else (1 if f" {nq}" in f" {hay}" else 2)
        hits.append((rank, len(it["name"]), {**it, "installed": it["domain"] in installed}))
    hits.sort(key=lambda h: (h[0], h[1], h[2]["name"].lower()))
    seen: set[tuple[str, str]] = set()
    out = []
    for _, _, it in hits:
        key = (it["domain"], it["name"])
        if key in seen:
            continue
        seen.add(key)
        out.append(it)
        if len(out) >= limit:
            break
    return out


# ── Entdeckte Geräte ──────────────────────────────────────────────────

def discovered() -> list[dict[str, Any]]:
    progress = _ws_result({"type": "config_entries/flow/progress"}) or []
    names = {it["domain"]: it["name"] for it in _safe_catalog() if not it.get("alias")}
    out = []
    for f in progress:
        ctx = f.get("context") or {}
        src = str(ctx.get("source") or "")
        domain = str(f.get("handler") or "")
        if src not in _DISCOVERY_SOURCES or domain in _DISCOVERY_SKIP:
            continue
        ph = ctx.get("title_placeholders") or {}
        out.append({
            "flow_id": f.get("flow_id"),
            "domain": domain,
            "integration": names.get(domain) or domain.replace("_", " ").title(),
            "name": str(ph.get("name") or ph.get("model") or ""),
            "source": src,
            "url": str(ctx.get("configuration_url") or ""),
        })
    out.sort(key=lambda d: (d["integration"].lower(), d["name"].lower()))
    return out


def _safe_catalog() -> list[dict[str, Any]]:
    try:
        return _catalog_all()
    except FlowError:
        return []


def resume(flow_id: str) -> dict[str, Any]:
    """Einen von HA angelegten Vorschlag öffnen (aktueller Schritt)."""
    if not _FLOW_ID_RE.match(flow_id or ""):
        raise FlowError("Ungültiger Vorschlag.")
    step = _request("GET", f"/api/config/config_entries/flow/{flow_id}")
    return normalize_step(step or {}, "config", str((step or {}).get("handler") or ""))


def ignore(flow_id: str, title: str = "") -> None:
    if not _FLOW_ID_RE.match(flow_id or ""):
        raise FlowError("Ungültiger Vorschlag.")
    _ws_result({"type": "config_entries/ignore_flow", "flow_id": flow_id, "title": (title or "Ignoriert")[:80]})


# ── Community-Integrationen: Marketplace (HA ≥ 2026.11) bzw. HACS ───────

HACS_WARNING = (
    "Community-Integrationen (Marketplace bzw. HACS) kommen von privaten Entwicklern direkt von GitHub. Dieser Code wird weder von "
    "Home Assistant noch von Erika geprüft und läuft in Home Assistant mit vollen Rechten: Er kann alle "
    "Geräte schalten, alle Daten lesen (auch Zugangsdaten anderer Integrationen) und ins Internet senden. "
    "Installiere nur, was du brauchst und dessen Entwickler du vertraust — viele Sterne und regelmäßige "
    "Updates sind ein gutes Zeichen, aber keine Garantie."
)


def _supervisor(endpoint: str, method: str = "get", data: dict | None = None, timeout: int = 60) -> Any:
    cmd: dict[str, Any] = {"type": "supervisor/api", "endpoint": endpoint, "method": method, "timeout": timeout}
    if data is not None:
        cmd["data"] = data
    return _ws_result(cmd, "Diese Home-Assistant-Installation hat keine Add-on-Verwaltung (kein HA OS).")


def _marketplace_info() -> dict[str, Any] | None:
    """Ab Home Assistant 2026.11 ersetzt die eingebaute Integration „Marketplace“
    HACS (HACS selbst läuft dort nicht mehr). None = kein Marketplace (älteres HA)."""
    try:
        info = _ws_result({"type": "marketplace/info"})
    except FlowError:
        return None
    return info if isinstance(info, dict) else None


def _ha_at_least(major: int, minor: int) -> bool:
    try:
        version = str((_request("GET", "/api/config") or {}).get("version") or "")
        parts = [int(x) for x in re.findall(r"\d+", version)[:2]]
        return len(parts) == 2 and tuple(parts) >= (major, minor)
    except (FlowError, ValueError):
        return False


def hacs_status() -> dict[str, Any]:
    """Status der Community-Integrationen: Marketplace (HA ≥ 2026.11) oder HACS."""
    mp = _marketplace_info()
    if mp is not None:
        if mp.get("disabled_reason"):
            state, text = "unsupported", f"Der Marketplace ist in Home Assistant abgeschaltet ({mp['disabled_reason']})."
        elif mp.get("stage") != "running" or mp.get("startup"):
            state, text = "starting", "Der Marketplace startet gerade — gleich noch einmal versuchen."
        elif not mp.get("github_connected"):
            state, text = "needs_setup", ("Der Marketplace muss noch mit GitHub verbunden werden: in Home Assistant "
                                          "unter Einstellungen → Marketplace einmal anmelden.")
        else:
            state, text = "ready", "Der Marketplace von Home Assistant ist eingerichtet."
        return {"state": state, "text": text, "warning": HACS_WARNING, "provider": "marketplace", "name": "Marketplace"}
    if _ha_at_least(2026, 11):
        return {"state": "needs_setup", "provider": "marketplace", "name": "Marketplace", "warning": HACS_WARNING,
                "text": ("Ab Home Assistant 2026.11 kommen Community-Integrationen über den eingebauten Marketplace. "
                         "Bitte in Home Assistant unter Einstellungen → Marketplace einrichten und mit GitHub verbinden.")}
    custom = {it["domain"] for it in _safe_catalog() if it.get("custom")}
    entries = _request("GET", "/api/config/config_entries/entry") or []
    configured = any(e.get("domain") == "hacs" for e in entries)
    ready = False
    if configured:
        try:
            _ws_result({"type": "hacs/info"})
            ready = True
        except FlowError:
            ready = False
    try:
        info = _supervisor("/info")
        supervisor = bool(info)
    except FlowError:
        supervisor = False
    if ready:
        state, text = "ready", "HACS ist eingerichtet."
    elif configured:
        state, text = "starting", "HACS startet gerade — gleich noch einmal versuchen."
    elif "hacs" in custom:
        state, text = "needs_setup", "HACS ist installiert, muss aber noch mit GitHub verbunden werden."
    elif supervisor:
        state, text = "not_installed", "HACS ist nicht installiert. Erika kann es über das Add-on „Get HACS“ einrichten."
    else:
        state, text = "unsupported", ("HACS ist nicht installiert, und Erika kann es hier nicht selbst einrichten "
                                      "(kein Home Assistant OS). Bitte nach hacs.xyz installieren.")
    return {"state": state, "text": text, "warning": HACS_WARNING, "provider": "hacs", "name": "HACS"}


def hacs_install(confirm: bool) -> dict[str, Any]:
    """HACS selbst installieren: Add-on „Get HACS“ ausführen, danach HA neu starten.
    Nur für HA vor 2026.11 — danach läuft HACS nicht mehr (Marketplace ist eingebaut)."""
    if not confirm:
        raise FlowError("Bitte die Warnung zu fremdem Code bestätigen.")
    if _marketplace_info() is not None or _ha_at_least(2026, 11):
        raise FlowError("Dieses Home Assistant hat den eingebauten Marketplace — HACS wird nicht mehr gebraucht.")
    addons = (_supervisor("/addons") or {}).get("addons") or []
    if not any(a.get("slug") == _HACS_ADDON for a in addons):
        repos = _supervisor("/store/repositories") or []
        if not any(str(r.get("source") or "").rstrip("/") == _HACS_ADDON_REPO for r in repos):
            _supervisor("/store/repositories", "post", {"repository": _HACS_ADDON_REPO})
        _supervisor(f"/store/addons/{_HACS_ADDON}/install", "post", timeout=600)
    _supervisor(f"/addons/{_HACS_ADDON}/start", "post", timeout=120)
    # Das Add-on lädt HACS herunter und beendet sich wieder
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        time.sleep(3)
        info = _supervisor(f"/addons/{_HACS_ADDON}/info") or {}
        if info.get("state") != "started":
            break
    restart_ha()
    _drop_cache("catalog")
    return {"ok": True, "message": "HACS wurde heruntergeladen. Home Assistant startet neu (1–2 Minuten). "
                                   "Danach HACS mit GitHub verbinden."}


def _hacs_repos() -> list[dict[str, Any]]:
    """Integrations-Repositories aus dem Marketplace (HA ≥ 2026.11) oder HACS —
    beide liefern dasselbe Format (id, name, full_name, stars, domain, installed …)."""
    def load() -> list[dict[str, Any]]:
        if _marketplace_info() is not None:
            return _ws_result({"type": "marketplace/repositories/list", "categories": ["integration"]},
                              "Der Marketplace ist noch nicht bereit.") or []
        return _ws_result({"type": "hacs/repositories/list", "categories": ["integration"]},
                          "HACS ist noch nicht bereit.") or []
    return _cached("hacs_repos", 600, load)


def hacs_search(q: str, limit: int = 25) -> list[dict[str, Any]]:
    nq = _norm(q)
    if len(nq) < 2:
        return []
    hits = []
    for r in _hacs_repos():
        name = str(r.get("name") or "")
        hay = _norm(f"{name} {r.get('full_name') or ''} {r.get('description') or ''} {r.get('domain') or ''}")
        if nq not in hay:
            continue
        rank = 0 if _norm(name).startswith(nq) else 1
        hits.append((rank, -(int(r.get("stars") or 0)), {
            "id": str(r.get("id") or ""),
            "name": name,
            "full_name": str(r.get("full_name") or ""),
            "description": str(r.get("description") or "")[:240],
            "stars": int(r.get("stars") or 0),
            "downloads": int(r.get("downloads") or 0),
            "domain": str(r.get("domain") or ""),
            "installed": bool(r.get("installed")),
            "version": str(r.get("available_version") or ""),
            "last_updated": str(r.get("last_updated") or "")[:10],
        }))
    hits.sort(key=lambda h: (h[0], h[1]))
    return [h[2] for h in hits[:limit]]


def hacs_download(repo_id: str, confirm: bool) -> dict[str, Any]:
    if not confirm:
        raise FlowError("Bitte die Warnung zu fremdem Code bestätigen.")
    if not _REPO_ID_RE.match(repo_id or ""):
        raise FlowError("Ungültiges Repository.")
    repo = next((r for r in _hacs_repos() if str(r.get("id")) == repo_id), None)
    if not repo:
        raise FlowError("Dieses Repository ist nicht bekannt.")
    mp = _marketplace_info()
    if mp is not None:
        if not mp.get("warning_accepted"):
            # Dieselbe Warnung zu fremdem Code hat der Nutzer in Erika gerade bestätigt
            _ws_result({"type": "marketplace/warning/accept"})
        _ws_result({"type": "marketplace/repository/install", "repository": repo_id},
                   "Der Marketplace konnte die Integration nicht installieren.")
    else:
        _ws_result({"type": "hacs/repository/download", "repository": repo_id})
    _drop_cache("hacs_repos", "catalog")
    return {"ok": True, "full_name": repo.get("full_name"), "domain": repo.get("domain") or "",
            "name": repo.get("name"), "require_restart": True,
            "message": f"„{repo.get('name')}“ ist heruntergeladen. Nach dem Neustart von Home Assistant "
                       "kann die Integration eingerichtet werden."}


def restart_ha() -> None:
    try:
        _request("POST", "/api/services/homeassistant/restart", {}, timeout=20)
    except FlowError:
        pass   # HA trennt die Verbindung beim Neustart oft sofort — kein Fehler


# ── In Erika einbinden ────────────────────────────────────────────────

# HA-Bereich → (Erika-Bereich, Konfig-Abschnitt, Anzeigename)
_ADOPT_TARGETS = {
    "light": ("lights", "Lichter"),
    "switch": ("lights", "Lichter"),
    "camera": ("cameras", "Kameras"),
    "vacuum": ("robots", "Roboter"),
    "lawn_mower": ("robots", "Roboter"),
}


def suggest_adoption(entry_id: str) -> dict[str, Any]:
    """Geräte einer Integration, die Erika in einen ihrer Bereiche übernehmen kann."""
    if not _ENTRY_ID_RE.match(entry_id or ""):
        raise FlowError("Ungültige Integration.")
    from app.services.integration_config_service import IntegrationConfigService
    cfg = IntegrationConfigService().get_config()
    reg_r, dev_r = _ws({"type": "config/entity_registry/list"}, {"type": "config/device_registry/list"})
    reg = reg_r.get("result") or []
    devices = {d.get("id"): (d.get("name_by_user") or d.get("name") or "") for d in (dev_r.get("result") or [])}
    states = {s.get("entity_id"): s for s in (_request("GET", "/api/states") or [])}
    mine = [e for e in reg if e.get("config_entry_id") == entry_id and not e.get("disabled_by")
            and not e.get("hidden_by") and not e.get("entity_category")]   # ohne Diagnose/Einstellungen
    # Schalter eines Saugroboters oder einer Kamera sind deren Einstellungen, keine Lichter
    main_devices = {e.get("device_id") for e in mine
                    if str(e.get("entity_id") or "").split(".", 1)[0] in ("vacuum", "lawn_mower", "camera")}
    # Kartenbild eines Saugroboters ist keine Überwachungskamera → nicht vorab ankreuzen
    vac_devices = {e.get("device_id") for e in mine
                   if str(e.get("entity_id") or "").split(".", 1)[0] in ("vacuum", "lawn_mower")}
    picks, others = [], 0
    for e in mine:
        eid = str(e.get("entity_id") or "")
        domain = eid.split(".", 1)[0]
        target = _ADOPT_TARGETS.get(domain)
        if not target or (domain == "switch" and e.get("device_id") in main_devices):
            others += 1
            continue
        section, label = target
        selected = set((cfg.get(section) or {}).get("selected_entities") or [])
        own = str(e.get("name") or e.get("original_name") or "").strip()
        dev = str(devices.get(e.get("device_id")) or "").strip()
        if own and dev and dev.lower() not in own.lower():
            own = f"{dev} {own}"
        name = (own or dev or ((states.get(eid) or {}).get("attributes") or {}).get("friendly_name") or eid)
        picks.append({"entity_id": eid, "name": str(name), "module": section, "module_name": label,
                      "selected": eid in selected,
                      # Schalter sind oft keine Lichter → nicht vorab ankreuzen
                      "recommended": domain != "switch"
                      and not (domain == "camera" and e.get("device_id") in vac_devices)})
    picks.sort(key=lambda p: (p["module_name"], p["name"].lower()))
    return {"items": picks, "others": others}


def adopt(picks: list[dict[str, Any]]) -> dict[str, Any]:
    from app.services.integration_config_service import IntegrationConfigService
    svc = IntegrationConfigService()
    cfg = svc.get_config()
    allowed_sections = {t[0] for t in _ADOPT_TARGETS.values()}
    added: dict[str, list[str]] = {}
    for p in picks or []:
        section = str((p or {}).get("module") or "")
        eid = str((p or {}).get("entity_id") or "")
        if section not in allowed_sections or not re.match(r"^[a-z_]+\.[a-z0-9_]+$", eid):
            continue
        if _ADOPT_TARGETS.get(eid.split(".", 1)[0], ("",))[0] != section:
            continue
        current = list((cfg.get(section) or {}).get("selected_entities") or [])
        if eid not in current and eid not in added.get(section, []):
            added.setdefault(section, []).append(eid)
    patch = {s: {"selected_entities": list((cfg.get(s) or {}).get("selected_entities") or []) + ids}
             for s, ids in added.items()}
    if patch:
        svc.update_config(patch)
    return {"ok": True, "added": sum(len(v) for v in added.values()), "sections": sorted(added)}
