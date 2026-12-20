from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, HTTPException, Query

import json
from datetime import datetime, timezone

from app.api.deps import get_core
from app.api.schemas import FactUpdateRequest, PersonPreferencePatchRequest
from app.database.db import get_connection, read_state, write_state


router = APIRouter()


@router.get("/audit")
def list_audit(limit: int = Query(default=100, ge=1, le=500)) -> dict[str, Any]:
    return {"items": get_core().list_audit_entries(limit=limit)}


@router.get("/conversation")
def list_conversation(
    person_name: str | None = Query(default=None),
    limit: int = Query(default=40, ge=1, le=200),
) -> dict[str, Any]:
    return {"items": get_core().list_conversation_messages(person_name=person_name, limit=limit)}


@router.get("/profiles")
def list_profiles() -> dict[str, Any]:
    return {"items": get_core().list_profiles()}


@router.get("/profiles/{person_id}/workspace")
def get_profile_workspace(person_id: int) -> dict[str, Any]:
    result = get_core().get_person_workspace(person_id)
    if not result:
        raise HTTPException(status_code=404, detail="Person not found")
    return result


@router.get("/profiles/{person_id}/preferences")
def get_profile_preferences(person_id: int) -> dict[str, Any]:
    result = get_core().get_person_preferences(person_id)
    if not result:
        raise HTTPException(status_code=404, detail="Person not found")
    return result


@router.patch("/profiles/{person_id}/preferences")
def patch_profile_preferences(person_id: int, payload: PersonPreferencePatchRequest) -> dict[str, Any]:
    result = get_core().update_person_preferences(person_id, payload.to_patch())
    if not result:
        raise HTTPException(status_code=404, detail="Person not found")
    return result


@router.patch("/profiles/{person_id}")
def update_profile(person_id: int, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    _SENTINEL = object()
    profile = get_core().profile
    result = None
    if "gender" in payload:
        result = profile.set_gender(person_id, payload.get("gender"))
    if "role" in payload or "emoji" in payload:
        kwargs: dict[str, Any] = {}
        if "role" in payload:
            kwargs["role"] = payload["role"]
        if "emoji" in payload:
            kwargs["emoji"] = payload["emoji"]
        result = profile.update_meta(person_id, **kwargs)
    if result is None and not any(k in payload for k in ("gender", "role", "emoji")):
        raise HTTPException(status_code=400, detail="Keine unterstützten Felder im Payload")
    if result is None:
        raise HTTPException(status_code=404, detail="Person not found")
    return result


@router.delete("/profiles/{person_id}")
def delete_profile(person_id: int) -> dict[str, Any]:
    result = get_core().delete_person(person_id)
    if not result:
        raise HTTPException(status_code=404, detail="Person not found")
    return result


@router.delete("/profiles/{person_id}/facts/{fact_id}")
def delete_profile_fact(person_id: int, fact_id: int) -> dict[str, Any]:
    result = get_core().profile.delete_fact(person_id, fact_id)
    if not result:
        raise HTTPException(status_code=404, detail="Person or fact not found")
    return result


@router.patch("/profiles/{person_id}/facts/{fact_id}")
def update_profile_fact(person_id: int, fact_id: int, payload: FactUpdateRequest) -> dict[str, Any]:
    result = get_core().profile.update_fact(person_id, fact_id, payload.value)
    if not result:
        raise HTTPException(status_code=404, detail="Person or fact not found")
    return result


@router.post("/profiles/{person_id}/persona/reset")
def reset_person_persona(person_id: int) -> dict[str, Any]:
    result = get_core().reset_person_persona(person_id)
    if not result:
        raise HTTPException(status_code=404, detail="Person not found")
    return result


@router.post("/profiles/{person_id}/relationship/set")
def set_person_relationship(person_id: int, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    warmth = float(payload.get("warmth", 0.0))
    tension = float(payload.get("tension", 0.0))
    openness = float(payload.get("openness", 0.0))
    return get_core().relationship.set_person_state(person_id, warmth, tension, openness)


@router.post("/profiles")
def create_profile(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    name = str(payload.get("name", "")).strip()
    if not name:
        raise HTTPException(status_code=400, detail="Name darf nicht leer sein")
    person = get_core().profile.ensure_person_stub(name)
    return {"person": person}


@router.get("/active-person")
def get_active_person() -> dict[str, Any]:
    with get_connection() as conn:
        name = read_state(conn, "active_person_name")
    return {"name": name}


@router.post("/active-person")
def set_active_person(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    name = payload.get("name")
    if name is not None:
        name = str(name).strip() or None
    with get_connection() as conn:
        write_state(conn, "active_person_name", name)
    return {"name": name}


@router.get("/profiles/{person_id}/greeting")
def get_greeting(person_id: int) -> dict[str, Any]:
    """Gibt eine kontextuelle Begrüßung zurück basierend auf Beziehungsstatus und Gesprächspause.
    Morgens bei der ersten Erkennung des Tages stattdessen das Morgenbriefing,
    abends der Rückblick. Ist bei der Person ein offener Faden fällig, hängt
    Erika die Nachfrage an („Wie lief das Vorstellungsgespräch?“)."""
    person = None
    result: dict[str, Any] | None = None
    try:
        from app.services.summary_service import maybe_morning_briefing
        person = get_core().profile.get_person_by_id(person_id)
        if person:
            briefing = maybe_morning_briefing(person_id, person.get("name") or "")
            if briefing:
                result = {"text": briefing, "skip": False, "kind": "morning_briefing"}
            else:
                from app.services.summary_service import maybe_evening_review
                review = maybe_evening_review(person_id, person.get("name") or "")
                if review:
                    result = {"text": review, "skip": False, "kind": "evening_review"}
    except Exception as exc:
        from app.audit.service import AuditService
        AuditService().log_warn(source="summary", message=f"Morgenbriefing fehlgeschlagen: {type(exc).__name__}: {exc}")
    if result is None:
        result = get_core().generate_greeting(person_id) or {"text": None, "skip": True}
    if person and not (result.get("skip") and result.get("reason") == "too_recent"):
        try:
            from app.modules.threads.service import take_impulse
            imp = take_impulse(person.get("name"), channel="display")
            if imp:
                result = {**result, "text": " ".join(x for x in (result.get("text"), imp["question"]) if x),
                          "skip": False, "thread_id": imp["id"]}
        except Exception as exc:  # noqa: BLE001
            from app.audit.service import AuditService
            AuditService().log_warn(source="threads", message=f"Nachfrage bei Begrüßung fehlgeschlagen: {type(exc).__name__}: {exc}")
    return result


# ── Tageszusammenfassung ──────────────────────────────────────────────────────

@router.get("/profiles/{person_id}/summary-config")
def get_summary_config(person_id: int) -> dict[str, Any]:
    from app.services.summary_service import get_config
    return {"config": get_config(person_id)}


@router.put("/profiles/{person_id}/summary-config")
def save_summary_config(person_id: int, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    from app.services.summary_service import save_config
    save_config(person_id, payload)
    return {"ok": True}


@router.get("/summary/today")
def get_today_summary(person_id: int | None = None, person_name: str | None = None) -> dict[str, Any]:
    from app.services.summary_service import build_summary
    if not person_id and not person_name:
        return {"text": "Keine Person angegeben."}
    if not person_id and person_name:
        core = get_core()
        person = core.profile.get_person(person_name)
        if not person:
            return {"text": f"Person {person_name} nicht gefunden."}
        person_id = person["id"]
        person_name = person["name"]
    elif person_id and not person_name:
        core = get_core()
        person = core.profile.get_person_by_id(person_id)
        person_name = (person or {}).get("name", "")
    text = build_summary(person_id, person_name or "")
    return {"text": text}


# ── Gesichtserkennung ─────────────────────────────────────────────────────────

@router.post("/profiles/{person_id}/face-descriptors")
def save_face_descriptors(person_id: int, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    descriptors = payload.get("descriptors")
    if not isinstance(descriptors, list) or not descriptors:
        raise HTTPException(status_code=400, detail="descriptors (Liste von Arrays) fehlen")
    now = datetime.now(timezone.utc).isoformat()
    with get_connection() as conn:
        conn.execute("DELETE FROM person_face_descriptors WHERE person_id = ?", (person_id,))
        for desc in descriptors:
            conn.execute(
                "INSERT INTO person_face_descriptors(person_id, descriptor, created_at) VALUES (?,?,?)",
                (person_id, json.dumps(desc), now),
            )
    return {"ok": True, "count": len(descriptors)}


@router.delete("/profiles/{person_id}/face-descriptors")
def delete_face_descriptors(person_id: int) -> dict[str, Any]:
    with get_connection() as conn:
        conn.execute("DELETE FROM person_face_descriptors WHERE person_id = ?", (person_id,))
    return {"ok": True}


@router.get("/profiles/face-descriptors/all")
def get_all_face_descriptors() -> dict[str, Any]:
    with get_connection() as conn:
        rows = conn.execute(
            """SELECT p.id, p.name, pfd.descriptor
               FROM person_face_descriptors pfd
               JOIN persons p ON p.id = pfd.person_id
               ORDER BY p.name"""
        ).fetchall()
    persons: dict[str, list] = {}
    for row in rows:
        name = row["name"]
        persons.setdefault(name, []).append(json.loads(row["descriptor"]))
    return {"persons": [{"name": n, "descriptors": d} for n, d in persons.items()]}
