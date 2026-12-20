"""Offene Fäden (Stufe 3a, „Dot-Prinzip“): Erika merkt sich, was bei einer
Person noch offen ist („ich muss noch die Reifen wechseln“, „morgen habe ich
das Vorstellungsgespräch“), und fragt später von selbst nach.

* ``service.py`` – Fäden speichern, fällige Nachfragen auswählen und ausliefern
* ``extract.py`` – erkennt Fäden aus den Gesprächen (Sprachmodell, alle 6 h)
* ``tools.py``   – Werkzeuge ``faden_merken`` / ``faden_aendern``
* ``loop.py``    – alle 5 Minuten: Erkennung, App-Nachfragen, Aufräumen

Zugestellt wird bevorzugt persönlich: bei der Begrüßung am Display, wenn die
Person erkannt wird. Wer bis zum Abend nicht vorbeikommt, bekommt die Frage in
den App-Chat (Push nur an die eigenen Handys).
"""
from __future__ import annotations

from app.modules import ModuleSpec

from .loop import threads_loop
from .tools import tools as _tools

MODULE = ModuleSpec(
    id="threads",
    name="Offene Fäden",
    loops=(threads_loop,),
    config_defaults={"enabled": True},
    tools=_tools,
)
