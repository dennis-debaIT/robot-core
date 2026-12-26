"""App-Namen der Erika-Person zuordnen.

Die App meldet den Namen des angemeldeten Kontos („Tobias Baum“), Erika kennt
die Person als „Tobias“. Ohne Zuordnung landen Gespräche, Profilwissen,
Hausaufgaben und Nachfragen unter einem Namen, den Erika nicht kennt.
"""
from __future__ import annotations


def person_for_sync_user(user_id: object) -> str | None:
    """Erika-Person, mit der das App-Konto verknüpft ist (Mitglieder-Verwaltung)."""
    if user_id in (None, ""):
        return None
    try:
        from app.database.db import get_connection
        with get_connection() as conn:
            row = conn.execute("SELECT name FROM persons WHERE CAST(sync_user_id AS TEXT) = ? LIMIT 1",
                               (str(user_id),)).fetchone()
        return str(row["name"]).strip() if row and row["name"] else None
    except Exception:  # noqa: BLE001
        return None


def resolve_person_name(name: str | None) -> str | None:
    """Erika-Personenname für ``name``: exakter Treffer (ohne Groß/Klein),
    sonst eindeutiger Vornamen-Treffer; sonst ``name`` unverändert."""
    raw = (name or "").strip()
    if not raw:
        return name
    try:
        from app.database.db import get_connection
        with get_connection() as conn:
            names = [str(r["name"]).strip() for r in conn.execute("SELECT name FROM persons").fetchall() if r["name"]]
    except Exception:  # noqa: BLE001 — ohne Personentabelle bleibt der Name, wie er ist
        return name
    low = raw.lower()
    for n in names:
        if n.lower() == low:
            return n
    first = low.split()[0]
    hits = [n for n in names if n.lower() == first or n.lower().split()[0] == first]
    return hits[0] if len(hits) == 1 else name
