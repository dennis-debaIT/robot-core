"""Webhook-Modul: andere Systeme (Home Assistant, Skripte, NAS, CI …)
schicken Erika eine Meldung, die sie anzeigt, ansagt und aufs Handy pusht.

    POST /hook   Header: X-Erika-Token: <Schlüssel>
                 Body:   {"message": "...", "title": "..."}  oder Klartext

Schlüssel werden nur als SHA-256-Hash gespeichert (system_state), nicht in
der Konfiguration — die wird gesichert/synchronisiert.
"""
from __future__ import annotations

from app.modules import ModuleSpec

from .router import router

MODULE = ModuleSpec(id="webhooks", name="Webhooks", routers=(router,))
