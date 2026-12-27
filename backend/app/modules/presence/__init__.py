"""Modul „Anwesenheit“ (Erika Plus): Wer ist zu Hause? Erkannt am gekoppelten Handy im Heimnetz.

* ``network.py`` – sieht nach, ob ein Handy im Heimnetz ist (auch wenn es schläft)
* ``service.py`` – Zustimmung je Person, Stand, Verlauf
* ``loop.py``    – einmal pro Minute

Regeln wie „Wenn ich nicht zu Hause bin, schalte das Licht aus“ legt ``skills/002_presence_rules.py`` an, ausgeführt
werden sie von den Aufträgen (``modules/watches``). Erika weiß nur „zu Hause“ oder „nicht zu Hause“, nie einen Ort."""
from __future__ import annotations

from app.modules import ModuleSpec

from .loop import presence_loop

MODULE = ModuleSpec(id="presence", name="Anwesenheit", loops=(presence_loop,))
