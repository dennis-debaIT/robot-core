"""Lagebild-Zeile: 3D-Drucker (nur wenn er druckt)."""
from __future__ import annotations

from typing import Any


def _state(config: dict[str, Any]) -> dict[str, Any] | None:
    cfg = config.get("printer") or {}
    if not cfg.get("enabled"):
        return None
    from app.services.printer_service import PrinterService
    return PrinterService().get_state(cfg.get("entity_prefix", "anycubic_kobra_s1"), cfg.get("entity_overrides") or {})


def situation_line(config: dict[str, Any]) -> str | None:
    st = _state(config)
    if not st:
        return None
    if not st.get("printing"):
        return "3D-Drucker: druckt gerade nicht."
    parts = []
    if st.get("filename"):
        parts.append(str(st["filename"]))
    if st.get("progress") not in (None, "", "unknown", "unavailable"):
        parts.append(f"{st['progress']} % fertig")
    try:
        rem = int(float(st.get("remaining") or 0))
        if rem > 0:
            parts.append(f"noch etwa {rem} Minuten")
    except (TypeError, ValueError):
        pass
    return "3D-Drucker druckt: " + ", ".join(parts) + "." if parts else "3D-Drucker druckt gerade."


def highlight(config: dict[str, Any]) -> str | None:
    """Kurzlage: nur ein laufender Druck fällt auf, nicht der Leerlauf."""
    line = situation_line(config)
    return line if line and line.startswith("3D-Drucker druckt") else None
