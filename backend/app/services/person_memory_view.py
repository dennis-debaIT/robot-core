"""„Erika merkt sich“: was Erika über eine Person weiß — zum Ansehen,
Korrigieren und Löschen in der App (Dot-Prinzip: Gedächtnis ist sichtbar).

Drei Teile:
* Steckbrief: Profil-Fakten (Alter, Interessen, Vorlieben …), ohne interne
  Einstellungen wie den Schreibkalender.
* Gemerkt: freigegebene Erinnerungen und offene Vorschläge (annehmen/ablehnen).
  Interessen-Signale sind Rohdaten für die Themenauswahl und bleiben verborgen.
* Offene Fäden: worauf Erika nachfragen will (erledigt / nicht mehr fragen),
  dazu der Schalter für Nachfragen.

Jede Aktion prüft, dass der Eintrag zu dieser Person gehört.
"""
from __future__ import annotations

from typing import Any

from app.database.db import get_connection

TRAIT_LABELS = {
    "age": "Alter", "height": "Größe", "favorite_color": "Lieblingsfarbe", "interest": "Interesse",
    "preference": "Vorliebe", "dislike": "Mag nicht", "occupation": "Beruf", "hometown": "Heimatort",
    "residence": "Wohnort", "eye_color": "Augenfarbe", "family_relation": "Familie", "birthday": "Geburtstag",
    "pet": "Haustier", "allergy": "Allergie", "diet": "Ernährung", "nickname": "Spitzname", "personal": "Selbst gesagt",
}
CATEGORY_LABELS = {**TRAIT_LABELS, "general": "Allgemein", "person_profile": "Über dich"}
HIDDEN_TRAITS_PREFIX = ("write_", "response_", "tts_", "style_")
HIDDEN_CATEGORIES = {"interest_signal"}
ACTIONS = {"topic_stop", "fact_delete", "memory_delete", "memory_approve", "memory_reject", "thread_done",
           "thread_dismiss", "threads_on", "threads_off"}


def _label(key: str, labels: dict[str, str]) -> str:
    return labels.get(key) or key.replace("_", " ").capitalize()


def _person(name: str | None) -> dict[str, Any] | None:
    if not name:
        return None
    from app.services.person_resolve import resolve_person_name
    resolved = resolve_person_name(name)
    with get_connection() as conn:
        row = conn.execute("SELECT id, name FROM persons WHERE lower(name)=lower(?)", (resolved,)).fetchone()
    return {"id": int(row["id"]), "name": row["name"]} if row else None


def view(person_name: str | None) -> dict[str, Any] | None:
    person = _person(person_name)
    if person is None:
        return None
    with get_connection() as conn:
        facts = conn.execute(
            "SELECT id, trait_type, value FROM person_profile_facts WHERE person_id=? ORDER BY trait_type, value",
            (person["id"],)).fetchall()
        mems = conn.execute(
            "SELECT id, category, content, status, created_at FROM memory_entries "
            "WHERE lower(coalesce(subject,''))=lower(?) AND status IN ('approved','pending') ORDER BY id DESC",
            (person["name"],)).fetchall()
    profile = [{"id": f["id"], "label": _label(f["trait_type"], TRAIT_LABELS), "value": f["value"]}
               for f in facts if not str(f["trait_type"]).startswith(HIDDEN_TRAITS_PREFIX)]
    remembered, proposals = [], []
    for m in mems:
        if m["category"] in HIDDEN_CATEGORIES:
            continue
        item = {"id": m["id"], "label": _label(str(m["category"] or "general"), CATEGORY_LABELS),
                "text": m["content"], "created_at": m["created_at"]}
        (remembered if m["status"] == "approved" else proposals).append(item)
    threads: list[dict[str, Any]] = []
    asks_enabled = False
    try:
        from app.modules.threads import service as ts
        threads = [{"id": t["id"], "text": t["text"], "question": t.get("question"), "next_ask_at": t.get("next_ask_at")}
                   for t in ts.open_for(person["name"])]
        asks_enabled = ts.person_enabled(person["name"])
    except Exception:  # noqa: BLE001 — Modul aus/alt: Fäden einfach weglassen
        pass
    topics: list[dict[str, Any]] = []
    try:
        from app.modules.threads import topics as tp
        topics = [{"id": t["id"], "text": t["topic"]} for t in tp.list_for(person["name"])]
    except Exception:  # noqa: BLE001
        pass
    return {"person": person["name"], "profile": profile, "remembered": remembered[:100],
            "proposals": proposals[:30], "threads": threads, "asks_enabled": asks_enabled, "topics": topics}


def act(person_name: str | None, action: str, item_id: int | None = None) -> bool:
    """Führt eine Aktion aus — nur auf Einträgen dieser Person."""
    person = _person(person_name)
    if person is None or action not in ACTIONS:
        return False
    item_id = int(item_id or 0)
    if action == "fact_delete":
        from app.profile.service import PersonProfileService
        with get_connection() as conn:
            own = conn.execute("SELECT 1 FROM person_profile_facts WHERE id=? AND person_id=?",
                               (item_id, person["id"])).fetchone()
        return bool(own) and PersonProfileService().delete_fact(person["id"], item_id) is not None
    if action.startswith("memory_"):
        from app.memory.service import MemoryService
        with get_connection() as conn:
            own = conn.execute("SELECT status FROM memory_entries WHERE id=? AND lower(coalesce(subject,''))=lower(?)",
                               (item_id, person["name"])).fetchone()
        if not own:
            return False
        if action == "memory_delete":
            return MemoryService().delete(item_id)
        if own["status"] != "pending":
            return False
        if action == "memory_approve":
            from app.api.deps import get_core
            try:
                return bool(get_core().approve_memory(item_id))   # legt auch den Profil-Fakt an
            except RuntimeError:
                return MemoryService().approve(item_id) is not None
        return MemoryService().reject(item_id) is not None
    if action == "topic_stop":
        from app.modules.threads import topics as tp
        return bool(tp.unfollow(person["name"], item_id)) if item_id else False
    from app.modules.threads import service as ts
    if action in ("threads_on", "threads_off"):
        ts.set_person_enabled(person["name"], action == "threads_on")
        return True
    if not any(t["id"] == item_id for t in ts.open_for(person["name"])):
        return False
    return ts.close(item_id, "done" if action == "thread_done" else "dropped")
