"""Geschätzte Restlaufzeit von Saugrobotern.

Idee: Aus der Home-Assistant-Historie lernen, wie lange der Roboter pro Raum
braucht (Sensoren ``sensor.<slug>_status`` und ``sensor.<slug>_current_room``),
und während einer Reinigung die gelernten Dauern der noch offenen Räume
aufsummieren.

Was eine "Reinigung" ist: Saugroboter fahren mittendrin zur Station
(Absaugen, Mopp waschen, beim Modus "erst saugen, dann wischen" zwischen den
Durchgängen) und putzen nach ~30 s weiter. Eine Reinigung läuft deshalb vom
ersten Arbeitszustand bis zur Ankunft an der Station, nach der er nicht
innerhalb von ``RESUME_GAP_S`` weiterarbeitet. Die Zwischenstopps zählen zur
Laufzeit (als "Nebenzeit" je Reinigung).

Welche Räume geplant sind, kommt live aus den Attributen der Dreame-
Integration (``active_segments`` + ``rooms``). Fehlt das, gelten die bisher
besuchten Räume plus der aktuelle — bei Raumreinigungen hier im Haushalt
meist genau ein Raum.

Was der Roboter wirklich tut (Modus, doppelte Durchgänge, Tempo, Ladepausen)
und wie weit er ist, liest ``pace.py`` aus Zustand, Fläche und Fortschritt.

Die Logik (``split_jobs``, ``learn_profile``, ``estimate``) ist rein und ohne
HA testbar; ``EtaService`` holt die Daten und cacht.
"""
from __future__ import annotations

import statistics
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from app.modules.robots import pace

WORKING = {
    "cleaning", "room_cleaning", "segment_cleaning", "zone_cleaning", "spot_cleaning",
    "sweeping", "mopping", "sweeping_and_mopping", "auto", "customized_cleaning",
}
STATION_STOP_S = 150           # Absaugen + Mopps waschen + Wasser auffüllen (Krümel, 14.12.: ~2,5 Min)
RESUME_GAP_S = 6 * 60          # Zwischenstopp, wenn er innerhalb dieser Zeit weiterputzt
MIN_JOB_S = 3 * 60             # kürzere Läufe = sofort abgebrochen, nicht lernen
MIN_ROOM_S = 60                # kürzer = Durchfahrt, zählt nicht als Raum
MIN_ROOM_SHARE = 0.07          # Anteil an der Reinigung, ab dem ein Raum "gereinigt" statt durchfahren wurde
LEARN_DAYS = 30
AREA_TRUST = 0.3              # dasselbe, wenn es nur die Fläche gibt
LIVE_TRUST = 0.9              # wie schnell der Fortschritt mehr zählt als die Erfahrung
PROFILE_MAX_AGE_S = 12 * 3600
LIVE_CACHE_S = 30
STATE_KEY = "robot_eta_profile:"
FINISH_CONFIRM_S = 60          # "completed" erst glauben, wenn er so lange nicht weiterputzt
TRANSIT_SHARE = 0.5            # ungeplanter Raum zählt nur, wenn er mind. halb so lange wie sonst geputzt wurde
TRANSIT_MIN_S = 5 * 60         # … bzw. (ohne Erfahrungswert) mind. 5 Min
RECHARGE_MAX_S = 5 * 3600     # Zwischenladen bei großen Aufträgen (23.12.: 11 % → 77 %, rund 100 Min)
RECENT = 6                    # nur die letzten Läufe eines Auftrags zählen
BLIP_S = 120                   # kurzes "unavailable" (Integration neu geladen) unterbricht die Arbeit nicht

Timeline = list[tuple[datetime, str]]   # (Zeitpunkt, Zustand), aufsteigend


def finished_signal(task_status: str, state: str) -> bool:
    """Meldet der Roboter selbst, dass der Auftrag vorbei ist?

    Nach der letzten Arbeit wartet ``split_jobs`` ``RESUME_GAP_S``, ob er
    weiterputzt. Dreame meldet das Ende aber direkt: Auftrag "completed" oder
    Pads trocknen ("drying"). In 10 Tagen Historie (Krümel 92/36, Carsten
    61/15) kam danach nie Arbeit ohne neuen Auftrag.
    """
    return (task_status or "").lower() == "completed" or (state or "").lower() == "drying"


def _at(timeline: Timeline, t: datetime) -> str:
    """Zustand der Zeitleiste zum Zeitpunkt t (letzter Wert <= t)."""
    value = ""
    for ts, v in timeline:
        if ts > t:
            break
        value = v
    return value


_INVALID = ("", "unavailable", "unknown", "none")


def _valid_at(timeline: Timeline, t: datetime) -> str:
    """Letzter gültiger Wert <= t. Nach dem Neuladen der Integration (oder
    während der Reinigung) meldet z.B. der Reinigungsmodus "unavailable"."""
    value = ""
    for ts, v in timeline:
        if ts > t:
            break
        if v.lower() not in _INVALID:
            value = v
    return value


def _working_intervals(status: Timeline, end: datetime) -> list[tuple[datetime, datetime]]:
    out: list[tuple[datetime, datetime]] = []
    for i, (ts, v) in enumerate(status):
        if v.lower() not in WORKING:
            continue
        nxt = status[i + 1][0] if i + 1 < len(status) else end
        gap = (ts - out[-1][1]).total_seconds() if out else None
        blip = gap is not None and gap <= BLIP_S and all(
            x.lower() in _INVALID for t, x in status if out[-1][1] <= t < ts)
        if out and (gap <= 1 or blip):
            out[-1] = (out[-1][0], nxt)
        else:
            out.append((ts, nxt))
    return out


def _recharging(sig: dict[str, Timeline], since: datetime, until: datetime) -> bool:
    """Lädt er mitten im Auftrag nach? Dann steht er auf "paused" und der
    Auftrag ist nicht als abgeschlossen gemeldet."""
    if not 0 <= (until - since).total_seconds() <= RECHARGE_MAX_S:
        return False
    late = since + timedelta(seconds=30)
    if any(since <= ts <= until and v.lower() == "completed" for ts, v in sig.get("task") or []):
        return False
    return any(late <= ts <= until and v.lower() == "paused" for ts, v in sig.get("state") or [])


def _new_order(sig: dict[str, Timeline], modes: Timeline, starts: list[dict[str, Any]],
               last: tuple[datetime, datetime], nxt: tuple[datetime, datetime]) -> bool:
    """Kurz nach dem Ende gleich der nächste Auftrag? (22.12.: Küche saugen,
    3 Min später Küche saugen und wischen → zählte als "44 Min nur saugen")"""
    for entry in starts:
        at = _parse_ts(entry.get("at"))
        if at and last[0] + timedelta(seconds=120) < at <= nxt[0] + timedelta(seconds=60):
            return True
    done = any(last[1] - timedelta(seconds=90) <= ts <= nxt[0] and v.lower() == "completed"
               for ts, v in sig.get("task") or [])
    if not done or _valid_at(modes, nxt[0]).lower() == pace.TWO_PASS:
        return False
    return pace.doing(sig.get("state"), *nxt) in ("sweeping", "sweeping_and_mopping")


def split_jobs(status: Timeline, rooms: Timeline, end: datetime, modes: Timeline | None = None,
               sig: dict[str, Timeline] | None = None,
               starts: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Zerlegt die Status-Zeitleiste in Reinigungen.

    Ergebnis je Reinigung: start, end (Ankunft an der Station bzw. ``end``),
    working_s, rooms {Raum: Arbeitssekunden}, running (läuft noch?),
    kind ("room" bei Raumreinigung, sonst "full").
    """
    jobs: list[dict[str, Any]] = []
    intervals = _working_intervals(status, end)
    current: list[tuple[datetime, datetime]] = []
    signals = sig or {}

    def _close(group: list[tuple[datetime, datetime]]) -> None:
        start, last_end = group[0][0], group[-1][1]
        # Ende = erster Zustand nach der letzten Arbeit, der kein Zurückfahren ist
        finish, running, charging = last_end, last_end >= end, False
        if not running:
            finish = end
            arrived = False
            for ts, v in status:
                if ts < last_end:
                    continue
                if not v.lower().startswith("return"):
                    finish, arrived = ts, True
                    break
            # Kurz nach der Ankunft kann er noch weiterputzen (Zwischenstopp)
            pausing = ((end - last_end).total_seconds() <= RESUME_GAP_S
                       and _at(status, end).lower() not in ("idle", "sleeping"))
            charging = (arrived and not pausing and _at(status, end).lower().startswith("charging")
                        and _recharging(signals, last_end, end))
            running = not arrived or pausing or charging
        per_room: dict[str, float] = {}
        for a, b in group:
            # Raumwechsel innerhalb des Intervalls aufteilen
            cuts = [a] + [ts for ts, _ in rooms if a < ts < b] + [b]
            for x, y in zip(cuts, cuts[1:]):
                room = _at(rooms, x)
                if room and room.lower() not in ("unavailable", "unknown"):
                    per_room[room] = per_room.get(room, 0.0) + (y - x).total_seconds()
        kind = "room" if _at(status, start).lower() in ("room_cleaning", "segment_cleaning") else "full"
        mode = _valid_at(modes or [], start).lower()
        jobs.append({
            "start": start, "end": finish, "running": running, "kind": kind, "mode": mode,
            "charging": running and last_end < end and charging,
            "working_s": sum((b - a).total_seconds() for a, b in group),
            "rooms": per_room,
            # Abschnitte zwischen Stationsstopps (Saugen | Wischen …)
            "phase_starts": [a for a, _ in group],
            "phases": len(group),
            "last_phase_s": (finish - group[-1][0]).total_seconds(),
            "last_work_end": last_end,
            "pause_s": sum(g for (_, x), (y, _) in zip(group, group[1:])
                           if (g := (y - x).total_seconds()) > RESUME_GAP_S),
        })
        if sig:
            job = jobs[-1]
            job["detail"] = pace.describe(job, signals, group)
            job["detail"]["route"] = _valid_at(signals.get("route") or [], start).lower()
            job["detail"]["custom"] = _valid_at(signals.get("custom") or [], start).lower() == "on"

    def _room_kind(t: datetime) -> bool:
        return _at(status, t).lower() in ("room_cleaning", "segment_cleaning")

    for iv in intervals:
        # Neuer Auftrag: lange Pause — oder Wechsel zwischen ganzer Reinigung
        # und Raumreinigung (16.12., 19:42: Gesamtreinigung nach 7 s abgebrochen,
        # 19:44 Flur gestartet → wurde als ein "ganzer Durchgang" mit 177 Min gezählt).
        # Große Aufträge unterbricht er zum Laden — das bleibt ein Auftrag.
        if current and (((iv[0] - current[-1][1]).total_seconds() > RESUME_GAP_S
                         and not _recharging(signals, current[-1][1], iv[0]))
                        or _room_kind(iv[0]) != _room_kind(current[0][0])
                        or _new_order(signals, modes or [], starts or [], current[-1], iv)):
            _close(current)
            current = []
        current.append(iv)
    if current:
        _close(current)
    return jobs


def cleaned_rooms(job: dict[str, Any]) -> dict[str, float]:
    """Räume, die in der Reinigung wirklich gereinigt (nicht nur durchfahren)
    wurden — z.B. steht die Station im Flur, dann fährt er bei jeder
    Küchenreinigung ~3 Min durch den Flur."""
    rooms = job.get("rooms") or {}
    total = sum(rooms.values()) or 1.0
    return {r: s for r, s in rooms.items() if s >= MIN_ROOM_S and s / total >= MIN_ROOM_SHARE}


def _keys(room: str, kind: str, mode: str) -> list[str]:
    """Nachschlage-Reihenfolge: genau (Raum, Art, Modus) → (Raum, Art) → Raum.
    Derselbe Raum dauert je nach Art sehr verschieden: Küche allein mit
    "erst saugen, dann wischen" ~56 Min, im Gesamtdurchgang ~23 Min."""
    # Den Modus nie weglassen, wenn er bekannt ist: "nur saugen" (~10 Min)
    # und "erst saugen, dann wischen" (~60 Min) sind nicht vergleichbar.
    if mode:
        return [f"{room}|{kind}|{mode}", f"{room}|*|{mode}"]
    return [f"{room}|{kind}|", f"{room}|{kind}", room]


def _sig_keys(rooms: Any, mode: str, cycles: int = 1) -> list[str]:
    """Schlüssel für "gleicher Auftrag": dieselben Räume (+ Reinigungsmodus,
    + Zyklen, wenn mehr als einer). Läufe ohne bekannte Zyklenzahl (z.B. aus
    der Handy-App gestartet) gelten als 1×."""
    sig = "+".join(sorted(rooms))
    if cycles > 1:
        return [f"{sig}#{mode}#x{cycles}"]
    return [f"{sig}#{mode}"] if mode else [f"{sig}#", sig]


def _cycles(job: dict[str, Any]) -> int:
    try:
        return max(1, int(job.get("cycles") or 1))
    except (TypeError, ValueError):
        return 1


def refine(job: dict[str, Any]) -> dict[str, Any]:
    """Was der Roboter wirklich tut, geht vor dem, was eingestellt war."""
    detail = job.get("detail")
    if detail:
        job["mode"] = pace.real_mode(job.get("mode", ""), detail["passes"])
        if detail.get("custom"):
            job["cycles"] = None    # Einstellungen je Raum im Roboter: Erikas Durchgänge zählen nicht
    return job


def _variant(job: dict[str, Any]) -> str:
    return pace.variant(job.get("mode", ""), (job.get("detail") or {}).get("route") or "")


def _clean_runs(jobs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Läufe, aus denen sich etwas lernen lässt, mit erkannten Durchgängen."""
    runs = []
    for j in jobs:
        total = (j["end"] - j["start"]).total_seconds() - float(j.get("pause_s") or 0)
        if j["running"] or total < MIN_JOB_S:
            continue   # gleich wieder abgebrochen (z.B. "nach Hause" gleich nach dem Start)
        runs.append({**j, "net_s": total, "mode": j.get("mode") or ""})
    areas = pace.room_areas(runs)
    for r in runs:
        d = r.get("detail") or {}
        if not r.get("cycles") and not d.get("custom"):
            r["cycles"] = pace.cycles_from_area(d.get("area"), pace.plan_area(areas, r.get("planned") or []))
    return runs


def learn_profile(jobs: list[dict[str, Any]]) -> dict[str, Any]:
    """Median-Dauer je Raum (Sekunden, mehrere Schlüssel-Ebenen), Nebenzeit
    je Reinigung und Dauer ganzer Reinigungen. Nur abgeschlossene Reinigungen."""
    runs = _clean_runs(jobs)
    # Läufe mit geprüftem Modus gehen vor; ältere zählen nur, wo es sonst nichts gibt
    checked = _learn([r for r in runs if r.get("detail") and r["detail"].get("complete")])
    older = _learn([r for r in runs if not r.get("detail")])
    return {
        "rooms": {**older["rooms"], **checked["rooms"]},
        "jobs_by_rooms": {**older["jobs_by_rooms"], **checked["jobs_by_rooms"]},
        "overhead_s": checked["overhead_s"] or older["overhead_s"],
        "full_s": {**older["full_s"], **checked["full_s"]},
        "jobs": len([j for j in jobs if not j["running"]]),
        "pace": pace.learn(runs),
    }


def _learn(jobs: list[dict[str, Any]]) -> dict[str, Any]:
    per_key: dict[str, list[float]] = {}
    per_sig: dict[str, list[float]] = {}
    per_sig_last: dict[str, list[float]] = {}
    overhead: list[float] = []
    full: dict[str, list[float]] = {}
    for job in jobs:
        total, mode = job["net_s"], _variant(job)
        cycles = _cycles(job)
        rooms_of_job = list(job.get("planned") or []) or list(cleaned_rooms(job))
        if rooms_of_job:
            for key in _sig_keys(rooms_of_job, mode, cycles):
                per_sig.setdefault(key, []).append(total)
                if (job.get("phases") or 1) >= 2 and job.get("last_phase_s"):
                    per_sig_last.setdefault(key, []).append(float(job["last_phase_s"]))
        if cycles > 1:
            continue   # Raumzeiten und Nebenzeit nur aus 1×-Läufen
        counted = 0.0
        planned_set = set(job.get("planned") or [])
        for room, secs in cleaned_rooms(job).items():
            if planned_set and room not in planned_set:
                continue   # Durchfahrt (Station im Flur), kein geplanter Raum
            for key in _keys(room, job.get("kind", ""), mode):
                per_key.setdefault(key, []).append(secs)
            counted += secs
        overhead.append(max(total - counted, 0.0))
        if job.get("kind") == "full":
            full.setdefault(mode, []).append(total)
            full.setdefault("*", []).append(total)
    return {
        "rooms": {k: {"median_s": statistics.median(v), "samples": len(v)} for k, v in per_key.items()},
        # Ganze Aufträge: bei Krümel deutlich treffsicherer als Räume aufzusummieren
        # (Küche allein ~55 Min, im Mehr-Raum-Durchgang ~25 Min)
        "jobs_by_rooms": {k: {"median_s": statistics.median(v[-RECENT:]), "samples": len(v),
                              # letzter Abschnitt nach dem letzten Stationsstopp (z.B. das Wischen)
                              **({"last_phase_s": statistics.median(per_sig_last[k])} if per_sig_last.get(k) else {})}
                          for k, v in per_sig.items()},
        "overhead_s": statistics.median(overhead) if overhead else 0.0,
        "full_s": {m: statistics.median(v[-RECENT:]) for m, v in full.items()},
    }


def _lookup(learned: dict[str, Any], room: str, kind: str, mode: str) -> dict[str, Any] | None:
    for key in _keys(room, kind, mode):
        info = learned.get(key)
        if info and info.get("samples", 0) >= 1:
            return info
    return None


def _really_cleaned(learned: dict[str, Any], room: str, kind: str, mode: str, secs: float) -> bool:
    """Ein nicht (mehr) geplanter Raum, in dem er war: schon fertig geputzt
    (active_segments meldet nur offene Räume) oder nur durchgefahren?"""
    info = _lookup(learned, room, kind, mode)
    if info:
        return secs >= float(info["median_s"]) * TRANSIT_SHARE
    return secs >= TRANSIT_MIN_S


def estimate(profile: dict[str, Any], job: dict[str, Any], planned: list[str], current_room: str,
             now: datetime) -> dict[str, Any]:
    """Restlaufzeit einer laufenden (oder für die Vorschau: geplanten)
    Reinigung. ``job["cycles"]`` > 1 ohne Erfahrungswert → 1×-Dauer mal Zyklen."""
    cycles = _cycles(job)
    learned = profile.get("rooms") or {}
    done = job.get("rooms") or {}
    elapsed = (now - job["start"]).total_seconds()
    rooms_out: list[dict[str, Any]] = []
    unknown: list[str] = []
    remaining = 0.0

    kind, mode = job.get("kind", ""), _variant(job)
    full_s = profile.get("full_s") or {}
    # Ganzer Hausdurchgang (Start mit "cleaning" statt Raumreinigung, z.B.
    # CleanGenius/Autoclean): die gelernte Gesamtdauer trifft besser als die
    # Summe der Räume, auch wenn die Integration alle Räume als geplant meldet
    # (Bad hat bei Krümel keine eigenen Raumzeiten, 16.12.).
    if kind == "full" and cycles == 1 and (full_s.get(mode) or full_s.get("*")):
        total = float(full_s.get(mode) or full_s["*"])
        result = _result(max(total - elapsed, 60.0), now, [], [], basis="full")
        result["overdue"] = elapsed > total
        result["usual_min"] = round(total / 60)
        if elapsed > total:
            result["almost_done"] = True
            result["rough"] = True
        return result

    # Die Dreame-Integration meldet in active_segments nur die noch offenen
    # Räume (Carsten: [1, 5, 2], nachdem Raum 3 fertig war) → mit den schon
    # geputzten zusammenführen, damit der ganze Auftrag wiedererkannt wird.
    # Ist der Plan bekannt, zählen ungeplante Räume nur, wenn dort wirklich
    # geputzt wurde (Krümel 16.12.: nur HWR geplant, 3,5 Min Durchfahrt durch
    # den Flur zur Station wurden als "Flur offen, 26 Min" gerechnet).
    if planned:
        extra = [r for r, secs in cleaned_rooms(job).items()
                 if r not in planned and _really_cleaned(learned, r, kind, mode, secs)]
        if current_room and current_room not in planned:
            current_room = ""   # unterwegs zum/vom geplanten Raum
        order = list(dict.fromkeys(extra + list(planned) + ([current_room] if current_room else [])))
    else:
        order = list(dict.fromkeys(list(cleaned_rooms(job)) + ([current_room] if current_room else [])))
    for room in order:
        info = _lookup(learned, room, kind, mode)
        spent = float(done.get(room, 0.0))
        if not info:
            unknown.append(room)
            rooms_out.append({"room": room, "status": "current" if room == current_room else "open",
                              "expected_min": None, "done_min": round(spent / 60)})
            continue
        expected = float(info["median_s"]) * cycles
        rest = max(expected - spent, 0.0)
        if room == current_room:
            rest = max(rest, min(60.0, expected * 0.1))   # im aktuellen Raum nie "0"
            status = "current"
        elif spent >= MIN_ROOM_S and rest < 60:
            status = "done"
        else:
            status = "open"
        remaining += rest
        rooms_out.append({"room": room, "status": status, "expected_min": round(expected / 60),
                          "done_min": round(spent / 60), "remaining_min": round(rest / 60)})

    # Auftrag wiedererkennen: erst nur die gemeldeten Räume (früh in der
    # Reinigung zählt eine Durchfahrt durch den Flur sonst als geputzt),
    # dann zusammen mit den schon geputzten (active_segments = nur offene Räume).
    candidates = []
    if planned:
        candidates.append(list(dict.fromkeys(list(planned) + ([current_room] if current_room else []))))
    candidates.append(order)
    if planned:
        # Frühere Läufe ohne bekannten Plan sind mit allen besuchten Räumen
        # gespeichert (inkl. Durchfahrt) — auch so wiedererkennen.
        everything = list(dict.fromkeys(list(cleaned_rooms(job)) + list(planned)))
        if everything not in candidates:
            candidates.append(everything)
    same, factor = None, 1
    by_rooms = profile.get("jobs_by_rooms") or {}
    for rooms_set in candidates:
        for key in _sig_keys(rooms_set, mode, cycles):
            same = by_rooms.get(key)
            if same:
                break
        if not same and cycles > 1:
            # noch nie mit so vielen Zyklen gelaufen → 1×-Dauer hochrechnen
            for key in _sig_keys(rooms_set, mode, 1):
                same = by_rooms.get(key)
                if same:
                    factor = cycles
                    break
        if same:
            break
    if same and order:
        total = float(same["median_s"]) * factor
        overdue = elapsed > total
        rest = max(total - elapsed, 60.0)
        phase_rest = None
        if overdue and same.get("last_phase_s") and factor == 1:
            # Länger als üblich (Stühle, Katze, langsames Saugen): ab dem letzten
            # Stationsstopp wie sonst der letzte Abschnitt (beim Wischen nach
            # dem Saugen ~15 Min für den Flur); noch im ersten Abschnitt →
            # mindestens Stationsstopp + letzter Abschnitt.
            phases = job.get("phase_starts") or []
            last = float(same["last_phase_s"])
            if len(phases) >= 2:
                phase_rest = last - (now - phases[-1]).total_seconds()
            else:
                phase_rest = last + STATION_STOP_S
            rest = max(phase_rest, 60.0)
        result = _result(rest, now, rooms_out, unknown, basis="same_job")
        result["overdue"] = overdue   # dauert länger als sonst
        if phase_rest is not None:
            result["rough"] = True
            result["almost_done"] = phase_rest <= 60
        result["usual_min"] = round(total / 60)
        result["samples"] = same.get("samples", 0)
        if factor > 1:
            result["rough"] = True
            result["scaled_cycles"] = factor
        return result

    working_so_far = sum(float(s) for s in done.values())
    overhead_left = max(float(profile.get("overhead_s") or 0.0) - max(elapsed - working_so_far, 0.0), 0.0)
    if unknown and len(unknown) == len(order):
        return _result(None, now, rooms_out, unknown, basis="rooms")
    result = _result(remaining + overhead_left, now, rooms_out, unknown, basis="rooms")
    # Aus Einzelräumen zusammengesetzt: im Rückblick deutlich ungenauer als
    # ein wiedererkannter Auftrag → als grob kennzeichnen
    result["rough"] = True
    return result


def _seen_cycles(profile: dict[str, Any], job: dict[str, Any], planned: list[str], progress: float) -> int | None:
    """Zwei Durchgänge oder intensives Wischen meldet der Roboter nicht — man
    sieht es an der Fläche: 20 m² bei 40 % sind 50 m² für Räume mit 26 m²."""
    area = (job.get("detail") or {}).get("area")
    single = pace.plan_area((profile.get("pace") or {}).get("areas") or {}, planned)
    if progress < 20 or not area or not single:
        return None
    return pace.cycles_from_area(area / progress * 100, single)


def estimate_live(profile: dict[str, Any], job: dict[str, Any], planned: list[str], current_room: str,
                  now: datetime, sig: dict[str, Timeline] | None = None) -> dict[str, Any]:
    """Restlaufzeit aus Erfahrung *und* dem, was gerade passiert.

    Am Anfang zählt die Erfahrung mit gleichen Aufträgen; je weiter er ist,
    desto mehr zählt sein Fortschritt (Zeit bis hierhin / gelernter Anteil)."""
    sig, learned, detail = sig or {}, profile.get("pace") or {}, job.get("detail") or {}
    passes = detail.get("passes") or []
    if not passes:
        return estimate(profile, job, planned, current_room, now)
    route, mode = detail.get("route") or "", job.get("mode", "")
    phases = job.get("phase_starts") or []
    if (mode == pace.TWO_PASS and len(passes) == 1 and len(phases) >= 2 and passes[0]["doing"] == "sweeping"):
        # Die ersten Minuten nach dem Saugen wäscht er die Mopps: Zustand und
        # Fläche zeigen das Wischen noch nicht an, begonnen hat es trotzdem.
        cut = round((phases[-1] - job["start"]).total_seconds())
        passes = [{**passes[0], "dur": cut}, {"at": cut, "dur": 0, "doing": "", "area": None}]
    this = passes[-1]
    began = job["start"] + timedelta(seconds=this["at"])
    prog = pace.points(sig.get("progress"), began, job.get("last_work_end") or now)
    progress = pace.reached(prog)
    # nach dem Zwischenladen zählt er da weiter, wo er war
    offset = (detail.get("first_progress") or 0.0) if len(passes) == 1 else 0.0
    offset = offset if offset > pace.MIN_PROGRESS else 0.0
    seen = None if job.get("cycles") or detail.get("custom") else _seen_cycles(profile, job, planned, progress)
    if seen:
        job = {**job, "cycles": seen}
    cycles = _cycles(job)
    # Die Prozentanzeige hängt manchmal (26.12.: 42 % bis kurz vor Schluss) oder
    # fehlt ganz — die geputzte Fläche zeigt dann, wie weit er ist.
    if (job.get("cycles") or detail.get("custom")) and (this.get("area") or 0) >= 1 and not offset:
        target = pace.plan_area(learned.get("areas") or {}, planned)
        if target:
            progress = max(progress, min(96.0, this["area"] / (target * cycles) * 100))
    pause = float(job.get("pause_s") or 0)
    idle = 0.0
    if job.get("charging"):
        idle = (now - job["last_work_end"]).total_seconds()
    elapsed = (now - job["start"]).total_seconds() - pause - idle
    # Erfahrung: ab hier ohne Ladepausen gerechnet
    base = estimate(profile, {**job, "start": now - timedelta(seconds=elapsed)}, planned, current_room, now)
    usual = None
    if base.get("basis") == "same_job" and not base.get("scaled_cycles"):
        usual = base["usual_min"] * 60.0
    else:
        usual = pace.by_area(learned, planned, mode, route, cycles)
        if usual is None and base.get("usual_min"):
            usual = base["usual_min"] * 60.0
        elif usual is None and base.get("available"):
            usual = elapsed + base["remaining_min"] * 60.0
    curve = learned.get("curve")
    ratios = learned.get("mop_ratio") or {}
    ratio = ratios.get(pace.plan_key(planned)) or ratios.get("*") or 1.4
    first_of_two = mode == pace.TWO_PASS and len(passes) == 1 and not offset and this["doing"] != "mopping"
    known = 1.0 - pace.time_share(offset, curve) if offset else 1.0
    if usual is not None:
        usual *= known
    # Zeit in diesem Durchgang, ohne Ladepausen
    here = elapsed - (this["at"] if len(passes) > 1 else 0)
    rest_live = weight = None
    if progress >= max(pace.MIN_PROGRESS, offset + 5) and here > 60:
        share = pace.time_share(progress, curve)
        gone = share - pace.time_share(offset, curve)
        rest_live = here * (1.0 - share) / max(gone, 0.05)
        if first_of_two:
            rest_live += (here + rest_live) * ratio + STATION_STOP_S
        weight = min(0.95, 0.35 + share * LIVE_TRUST)
        if not sig.get("progress"):
            weight = share * AREA_TRUST   # nur ganze m²: bei kleinen Räumen sehr grob
        if usual is not None and base.get("basis") == "same_job" and base.get("samples", 0) >= 2:
            # Hängende Anzeige: nicht mehr als gut das Doppelte des Üblichen glauben
            rest_live = min(rest_live, max(2.2 * usual - elapsed, 60.0))
    if len(passes) == 2 and mode == pace.TWO_PASS and passes[0]["dur"] > 60:
        # Beim Wischen zählt, wie lange das Saugen eben gedauert hat
        usual = passes[0]["dur"] * (1.0 + ratio)
    rest_usual = max(usual - elapsed, 60.0) if usual is not None else None
    if rest_live is None and rest_usual is None:
        return base
    if rest_live is None:
        if base.get("overdue"):
            return base
        rest = rest_usual
    elif rest_usual is None or elapsed >= usual:
        rest = rest_live
    else:
        rest = weight * rest_live + (1.0 - weight) * rest_usual
    # Fast jeder Stopp ist Wasser nachfüllen und Mopps waschen (rund 3 Min, Akku
    # voll genug). Geladen wird nur, wenn er mit leerem Akku angekommen ist.
    empty = _battery(sig, job["last_work_end"]) if job.get("charging") else None
    loading = empty is not None and empty <= pace.CHARGE_NEEDED
    extra = (pace.recharge_left(_battery(sig, now) or empty) if loading
             else 0.0 if job.get("charging") else pace.recharge_ahead(rest, sig.get("battery"), job["start"], now))
    out = _result(max(rest, 60.0) + extra, now, base.get("rooms") or [], base.get("unknown_rooms") or [],
                  basis="live" if rest_live is not None else base.get("basis") or "area")
    out["partial"] = False
    out["overdue"] = False
    if usual is not None and not offset:
        out["usual_min"] = round(usual / 60)
    if base.get("samples") and base.get("basis") == "same_job":
        out["samples"] = base["samples"]
    if (rest_live is None and base.get("basis") != "same_job") or progress and progress < 25:
        out["rough"] = True
    if seen and seen > 1:
        out["intensive"] = seen
    if extra:
        out["recharge_min"] = round(extra / 60)
        out["rough"] = True
    if loading:
        out["charging"] = True
    return out


def _battery(sig: dict[str, Timeline], now: datetime) -> float | None:
    return pace.number(_valid_at(sig.get("battery") or [], now))


def _result(remaining_s: float | None, now: datetime, rooms: list[dict[str, Any]], unknown: list[str],
            basis: str) -> dict[str, Any]:
    if remaining_s is None:
        return {"available": False, "reason": "no_data", "rooms": rooms, "unknown_rooms": unknown}
    minutes = max(1, round(remaining_s / 60))
    finish = (now + timedelta(seconds=remaining_s)).astimezone()
    return {
        "available": True, "remaining_min": minutes, "finish_at": finish.isoformat(),
        "finish_hm": finish.strftime("%H:%M"), "rooms": rooms, "unknown_rooms": unknown,
        "basis": basis, "partial": bool(unknown),
    }


# ── Home Assistant ───────────────────────────────────────────────────────────

def _parse_ts(value: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def _timeline(rows: list[dict[str, Any]]) -> Timeline:
    out: Timeline = []
    for row in rows or []:
        ts = _parse_ts(row.get("last_changed") or row.get("last_updated"))
        if ts is None:
            continue
        value = str(row.get("state") or "")
        if out and out[-1][1] == value:
            continue
        out.append((ts, value))
    out.sort(key=lambda x: x[0])
    return out


# ── Reinigungs-Protokoll ─────────────────────────────────────────────────────
# Home Assistant hält die Historie nur ~10 Tage vor. Erika schreibt deshalb
# jede abgeschlossene Reinigung dauerhaft mit (Tabelle robot_runs) und lernt
# aus dem ganzen Protokoll. Über Erika gestartete Reinigungen bringen die
# exakten Angaben mit (Räume, Modus, Zyklen, Saugleistung) — die kennt HA
# bei Starts aus der Handy-App nicht vollständig.

STARTS_KEY = "robot_eta_starts:"
START_MATCH_BEFORE_S = 60
START_MATCH_AFTER_S = 5 * 60
RUN_LOG_DAYS = 365

_RUNS_SQL = """
CREATE TABLE IF NOT EXISTS robot_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    entity_id TEXT NOT NULL,
    started_at TEXT NOT NULL,
    ended_at TEXT NOT NULL,
    duration_s REAL NOT NULL,
    kind TEXT,
    mode TEXT,
    cycles INTEGER,
    suction TEXT,
    planned TEXT,
    rooms TEXT,
    source TEXT,
    phases INTEGER,
    last_phase_s REAL,
    detail TEXT,
    recorded_at TEXT NOT NULL,
    UNIQUE(entity_id, started_at)
)
"""


def _conn():
    from app.database.db import get_connection
    return get_connection()


def _ensure_runs(conn: Any) -> None:
    conn.execute(_RUNS_SQL)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(robot_runs)").fetchall()}
    for col, typ in (("phases", "INTEGER"), ("last_phase_s", "REAL"), ("detail", "TEXT")):
        if col not in cols:
            conn.execute(f"ALTER TABLE robot_runs ADD COLUMN {col} {typ}")


def record_start(entity_id: str, rooms: list[str], mode: str, cycles: int, suction: str | None = None,
                 at: datetime | None = None) -> None:
    """Merkt sich eine über Erika gestartete Reinigung, damit der passende
    Lauf später mit den exakten Angaben ins Protokoll kommt."""
    from app.database.db import read_state, write_state
    entry = {"at": (at or datetime.now(timezone.utc)).isoformat(), "rooms": list(rooms),
             "mode": mode or "", "cycles": max(1, int(cycles or 1)), "suction": suction}
    with _conn() as conn:
        starts = read_state(conn, STARTS_KEY + entity_id, [])
        starts = (starts if isinstance(starts, list) else [])[-29:] + [entry]
        write_state(conn, STARTS_KEY + entity_id, starts)


def _starts(entity_id: str) -> list[dict[str, Any]]:
    from app.database.db import read_state
    with _conn() as conn:
        starts = read_state(conn, STARTS_KEY + entity_id, [])
    return starts if isinstance(starts, list) else []


def match_start(job_start: datetime, starts: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Über Erika gestarteter Auftrag zu diesem Lauf (Start kurz davor)."""
    best = None
    for entry in starts:
        at = _parse_ts(entry.get("at"))
        if at is None:
            continue
        delta = (job_start - at).total_seconds()
        if -START_MATCH_BEFORE_S <= delta <= START_MATCH_AFTER_S:
            best = entry
    return best


def apply_start(job: dict[str, Any], start: dict[str, Any] | None) -> dict[str, Any]:
    if start:
        job["planned"] = list(start.get("rooms") or [])
        job["mode"] = str(start.get("mode") or job.get("mode") or "")
        job["cycles"] = max(1, int(start.get("cycles") or 1))
        job["suction"] = start.get("suction")
        job["source"] = "erika"
    return job


PLANS_KEY = "robot_eta_plans:"


def remember_plan(entity_id: str, start_key: str, rooms: list[str]) -> list[str]:
    """Alle während einer Reinigung gemeldeten Räume sammeln. active_segments
    schrumpft (fertige Räume fallen raus) und ist an der Station oft leer;
    in der DB übersteht der Plan auch einen Neustart von Erika."""
    from app.database.db import read_state, write_state
    with _conn() as conn:
        plans = read_state(conn, PLANS_KEY + entity_id, [])
        plans = plans if isinstance(plans, list) else []
        entry = next((p for p in plans if isinstance(p, dict) and p.get("start") == start_key), None)
        known = list((entry or {}).get("rooms") or [])
        merged = list(dict.fromkeys(known + list(rooms or [])))
        if merged != known:
            plans = [p for p in plans if p is not entry][-49:] + [{"start": start_key, "rooms": merged}]
            write_state(conn, PLANS_KEY + entity_id, plans)
    return merged


def plan_for(entity_id: str, start: datetime) -> list[str]:
    from app.database.db import read_state
    with _conn() as conn:
        plans = read_state(conn, PLANS_KEY + entity_id, [])
    for p in plans if isinstance(plans, list) else []:
        if isinstance(p, dict) and _parse_ts(p.get("start")) == start:
            return list(p.get("rooms") or [])
    return []


def store_runs(entity_id: str, jobs: list[dict[str, Any]]) -> int:
    """Schreibt abgeschlossene Läufe ins Protokoll (doppelte werden ignoriert)."""
    import json
    now = datetime.now(timezone.utc).isoformat()
    added = 0
    with _conn() as conn:
        _ensure_runs(conn)
        for job in jobs:
            if job.get("running"):
                continue
            detail = (json.dumps({**job["detail"], "pause_s": job.get("pause_s") or 0}, ensure_ascii=False)
                      if job.get("detail") else None)
            cur = conn.execute(
                "INSERT INTO robot_runs(entity_id, started_at, ended_at, duration_s, kind, mode, cycles,"
                " suction, planned, rooms, source, phases, last_phase_s, recorded_at, detail)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
                # ältere Einträge ohne Abschnitte nachtragen, sonst nichts überschreiben
                " ON CONFLICT(entity_id, started_at) DO UPDATE SET phases=excluded.phases,"
                " last_phase_s=excluded.last_phase_s"
                " WHERE robot_runs.phases IS NULL AND excluded.phases IS NOT NULL",
                (entity_id, job["start"].isoformat(), job["end"].isoformat(),
                 (job["end"] - job["start"]).total_seconds(), job.get("kind"), job.get("mode") or "",
                 job.get("cycles"), job.get("suction"), json.dumps(job.get("planned") or [], ensure_ascii=False),
                 json.dumps(job.get("rooms") or {}, ensure_ascii=False), job.get("source") or "ha",
                 job.get("phases"), job.get("last_phase_s"), now, detail),
            )
            added += cur.rowcount or 0
            if detail and not cur.rowcount:
                # Vor der Moduserkennung gespeichert: einmal mit den genauen Angaben neu schreiben
                conn.execute(
                    "UPDATE robot_runs SET ended_at=?, duration_s=?, mode=?, cycles=?, suction=?, planned=?, rooms=?,"
                    " phases=?, last_phase_s=?, detail=? WHERE entity_id=? AND started_at=? AND detail IS NULL",
                    (job["end"].isoformat(), (job["end"] - job["start"]).total_seconds(), job.get("mode") or "",
                     job.get("cycles"), job.get("suction"), json.dumps(job.get("planned") or [], ensure_ascii=False),
                     json.dumps(job.get("rooms") or {}, ensure_ascii=False), job.get("phases"), job.get("last_phase_s"),
                     detail, entity_id, job["start"].isoformat()))
    return added


ROOMS_KEY = "robot_rooms:"


def segments_of(attrs: dict[str, Any]) -> dict[int, str]:
    """Raumnummer → Name, wie der Roboter ihn meldet."""
    names: dict[int, str] = {}
    rooms = attrs.get("rooms")
    if isinstance(rooms, dict):
        for items in rooms.values():
            for item in items if isinstance(items, list) else []:      # Ecovacs: {"kuche": 5}
                if isinstance(item, dict) and "id" in item:
                    names[int(item["id"])] = str(item.get("name") or "")
    return names


def remember_rooms(entity_id: str, segments: dict[int, str]) -> None:
    """Namen je Raumnummer merken, auch frühere: Nach dem Umbenennen zählen alte Fahrten weiter mit."""
    if not segments:
        return
    from app.database.db import read_state, write_state
    with _conn() as conn:
        known = read_state(conn, ROOMS_KEY + entity_id, {}) or {}
        new = {"now": {str(k): v for k, v in segments.items() if v},
               "was": {**(known.get("was") or {}), **{v: str(k) for k, v in segments.items() if v}}}
        if new != known:
            write_state(conn, ROOMS_KEY + entity_id, new)


def room_ids(entity_id: str) -> dict[str, str]:
    """Heutiger Name des Roboters → Raumnummer."""
    from app.database.db import read_state
    with _conn() as conn:
        return {v: k for k, v in ((read_state(conn, ROOMS_KEY + entity_id, {}) or {}).get("now") or {}).items()}


def _room_names(entity_id: str) -> dict[str, str]:
    """Früherer Name → heutiger, auch „Raum 5“ → „Flur“ aus der Zeit vor dem Benennen."""
    from app.database.db import read_state
    with _conn() as conn:
        known = read_state(conn, ROOMS_KEY + entity_id, {}) or {}
    now = known.get("now") or {}
    old = {**{f"Raum {k}": k for k in now}, **(known.get("was") or {})}
    return {name: now[k] for name, k in old.items() if k in now and name not in now.values()}


def _renamed(rooms: dict[str, float], names: dict[str, str]) -> dict[str, float]:
    out: dict[str, float] = {}
    for room, secs in rooms.items():
        room = names.get(room, room)
        out[room] = out.get(room, 0) + secs
    return out


def load_runs(entity_id: str, days: int = RUN_LOG_DAYS) -> list[dict[str, Any]]:
    import json
    since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    with _conn() as conn:
        _ensure_runs(conn)
        rows = conn.execute(
            "SELECT * FROM robot_runs WHERE entity_id=? AND started_at>=? ORDER BY started_at", (entity_id, since)
        ).fetchall()
    out = []
    # Alte Teilstücke eines Auftrags, der inzwischen als Ganzes gespeichert ist, zählen nicht noch einmal
    exact = [(_parse_ts(r["started_at"]), _parse_ts(r["ended_at"])) for r in rows if r["detail"]]
    names = _room_names(entity_id)
    for r in rows:
        start, end = _parse_ts(r["started_at"]), _parse_ts(r["ended_at"])
        if not start or not end:
            continue
        detail = json.loads(r["detail"]) if r["detail"] else None
        if not detail and any(a and b and start < b and end > a for a, b in exact):
            continue
        out.append({"start": start, "end": end, "running": False, "kind": r["kind"] or "",
                    "detail": detail, "pause_s": (detail or {}).get("pause_s") or 0,
                    "mode": r["mode"] or "", "cycles": r["cycles"], "suction": r["suction"],
                    "planned": [names.get(x, x) for x in json.loads(r["planned"] or "[]")],
                    "rooms": _renamed(json.loads(r["rooms"] or "{}"), names),
                    "source": r["source"], "phases": r["phases"], "last_phase_s": r["last_phase_s"]})
    return out


_live_cache: dict[str, tuple[float, dict[str, Any]]] = {}
LIVE_HOURS = 14                # große Aufträge mit zwei Ladepausen dauern über 10 Stunden
_SIGNALS = {
    "state": "sensor.state", "task": "sensor.task_status", "progress": "sensor.cleaning_progress",
    "area": "sensor.cleaned_area", "route": "select.cleaning_route", "custom": "switch.customized_cleaning",
    "battery": "sensor.battery_level",
}


def remark(eta: dict[str, Any]) -> str:
    """Was die Restzeit erklärt, als ganzer Satz ("" = nichts Besonderes)."""
    if eta.get("charging"):
        return "Er lädt gerade nach und putzt danach weiter."
    if eta.get("recharge_min"):
        return "Zwischendurch muss er wohl noch einmal laden."
    if eta.get("intensive"):
        return "Er putzt heute besonders gründlich, das dauert länger."
    return ""


class EtaService:
    def __init__(self, provider: Any = None, ha: Any = None) -> None:
        if provider is None:
            from app.search.providers.homeassistant import HomeAssistantProvider
            provider = HomeAssistantProvider()
        if ha is None:
            from app.services.homeassistant_service import HomeAssistantService
            ha = HomeAssistantService(provider=provider)
        self.provider = provider
        self.ha = ha

    # Slug der Sensoren (vacuum.carsten_carsten → "carsten")
    def _slug(self, entity_id: str) -> str | None:
        from app.services.robot_service import RobotService
        ids = {s.get("entity_id", "") for s in self.ha.get_states()}
        slug = RobotService._resolve_robot_slug(entity_id.split(".", 1)[-1], ids)
        if f"sensor.{slug}_status" in ids and f"sensor.{slug}_current_room" in ids:
            return slug
        return None

    def _history(self, slug: str, start: datetime, end: datetime, chunk_hours: int) -> tuple[Timeline, Timeline, Timeline]:
        def _get(entity: str) -> Timeline:
            return _timeline(self.provider.get_history(entity, start, end, chunk_hours=chunk_hours))
        return _get(f"sensor.{slug}_status"), _get(f"sensor.{slug}_current_room"), _get(f"select.{slug}_cleaning_mode")

    def _signals(self, slug: str, start: datetime, end: datetime, chunk_hours: int = 24) -> dict[str, Timeline]:
        """Weitere Sensoren für Modus, Tempo und Ladepausen ({} = nicht verfügbar)."""
        fetch = getattr(self.provider, "get_history_many", None)
        if not callable(fetch):
            return {}
        ids = {key: f"{name.replace('.', f'.{slug}_', 1)}" for key, name in _SIGNALS.items()}
        rows = fetch(list(ids.values()), start, end, chunk_hours=chunk_hours)
        out = {key: _timeline(rows.get(eid) or []) for key, eid in ids.items()}
        return {k: v for k, v in out.items() if any(x.lower() not in _INVALID for _, x in v)}

    def finished_jobs(self, entity_id: str, slug: str, start: datetime, now: datetime, chunk_hours: int = 24) -> list[dict[str, Any]]:
        """Reinigungen aus der HA-Historie, mit allem, was Erika darüber weiß."""
        status, rooms, modes = self._history(slug, start, now, chunk_hours=chunk_hours)
        starts, sig = _starts(entity_id), self._signals(slug, start, now, chunk_hours)
        jobs = [refine(apply_start(j, match_start(j["start"], starts)))
                for j in split_jobs(status, rooms, now, modes, sig, starts)
                # am Fensteranfang abgeschnittene Läufe (Start = Fensterbeginn) nicht speichern,
                # ebenso wenig, wenn die Aufzeichnung in HA erst mitten im Lauf beginnt
                if (j["start"] - start).total_seconds() > 1 and status[0][0] < j["start"]]
        for j in jobs:
            if not j.get("planned"):
                j["planned"] = plan_for(entity_id, j["start"])   # während des Laufs gemerkt
        return jobs

    def learn(self, entity_id: str, now: datetime | None = None) -> dict[str, Any] | None:
        slug = self._slug(entity_id)
        if not slug:
            return None
        now = now or datetime.now(timezone.utc)
        store_runs(entity_id, self.finished_jobs(entity_id, slug, now - timedelta(days=LEARN_DAYS), now))
        try:
            remember_rooms(entity_id, segments_of((self.ha.get_state(entity_id) or {}).get("attributes") or {}))
        except Exception:  # noqa: BLE001 — dann gelten die zuletzt gemerkten Namen
            pass
        # Aus dem ganzen Protokoll lernen (reicht weiter zurück als HA)
        profile = learn_profile(load_runs(entity_id))
        profile["learned_at"] = now.isoformat()
        profile["slug"] = slug
        from app.database.db import get_connection, write_state
        with get_connection() as conn:
            write_state(conn, STATE_KEY + entity_id, profile)
        return profile

    def profile(self, entity_id: str) -> dict[str, Any] | None:
        from app.database.db import get_connection, read_state
        with get_connection() as conn:
            prof = read_state(conn, STATE_KEY + entity_id)
        return prof if isinstance(prof, dict) else None

    def profile_fresh(self, entity_id: str) -> bool:
        prof = self.profile(entity_id)
        learned = _parse_ts((prof or {}).get("learned_at"))
        return bool(learned) and (datetime.now(timezone.utc) - learned).total_seconds() < PROFILE_MAX_AGE_S

    def _planned_rooms(self, entity_id: str) -> list[str]:
        """Geplante Räume aus den Dreame-Attributen (active_segments → Namen)."""
        state = self.ha.get_state(entity_id) or {}
        attrs = state.get("attributes") or {}
        active = attrs.get("active_segments")
        if not isinstance(active, list) or not active:
            return []
        return self.segment_names(entity_id, active, attrs)

    def segment_names(self, entity_id: str, segments: list[Any], attrs: dict[str, Any] | None = None) -> list[str]:
        """Segment-IDs (Dreame) → Raumnamen wie im Sensor current_room."""
        if attrs is None:
            attrs = ((self.ha.get_state(entity_id) or {}).get("attributes") or {})
        active = segments
        names = segments_of(attrs)
        out = []
        for seg in active:
            try:
                name = names.get(int(seg))
            except (TypeError, ValueError):
                name = None
            if name:
                out.append(name)
        return out

    def eta(self, entity_id: str, now: datetime | None = None) -> dict[str, Any]:
        cached = _live_cache.get(entity_id)
        if cached and now is None and time.monotonic() - cached[0] < LIVE_CACHE_S:
            return cached[1]
        result = self._eta(entity_id, now or datetime.now(timezone.utc))
        if now is None:
            _live_cache[entity_id] = (time.monotonic(), result)
        return result

    def _eta(self, entity_id: str, now: datetime) -> dict[str, Any]:
        prof = self.profile(entity_id)
        slug = (prof or {}).get("slug") or self._slug(entity_id)
        if not slug:
            return {"available": False, "reason": "unsupported"}
        since = now - timedelta(hours=LIVE_HOURS)
        status, rooms, modes = self._history(slug, since, now, chunk_hours=LIVE_HOURS)
        starts = _starts(entity_id)
        # Die übrigen Sensoren nur laden, wenn er überhaupt unterwegs sein kann
        rough = split_jobs(status, rooms, now, modes)
        resting = _at(status, now).lower() in ("sleeping", "idle")
        sig = {} if not rough or (resting and not rough[-1]["running"]) else self._signals(slug, since, now, LIVE_HOURS)
        jobs = split_jobs(status, rooms, now, modes, sig, starts)
        job = jobs[-1] if jobs else None
        if job and not job.get("mode"):
            # kein gültiger Modus in der Historie → Live-Attribut ("Mopping after sweeping")
            live = str(((self.ha.get_state(entity_id) or {}).get("attributes") or {}).get("cleaning_mode") or "")
            if live.lower() not in _INVALID:
                job["mode"] = "_".join(live.lower().split())
        if job and job["running"] and _at(status, now).lower() not in WORKING:
            task = (self.ha.get_state(f"sensor.{slug}_task_status") or {}).get("state", "")
            state = (self.ha.get_state(f"sensor.{slug}_state") or {}).get("state", "")
            # Zwischen Saugen und Wischen meldet Krümel kurz "completed" und
            # putzt ~20 s später weiter (16.12., 19:17) → erst nach einer Minute glauben.
            last_work = job.get("last_work_end", now)
            arrived = next((ts for ts, v in status if ts >= last_work and not v.lower().startswith("return")), now)
            idle_s = (now - arrived).total_seconds()   # seit Ankunft an der Station
            if finished_signal(str(task), str(state)) and (
                    str(state).lower() == "drying" or idle_s >= FINISH_CONFIRM_S):
                job["running"] = False
        if not job or not job["running"]:
            return {"available": False, "reason": "not_running"}
        if not prof:
            return {"available": False, "reason": "learning"}
        started_by_erika = match_start(job["start"], starts)
        refine(apply_start(job, started_by_erika))
        current_room = _at(rooms, now)
        if not _at(status, now).lower() in WORKING:
            current_room = ""   # an der Station: kein aktueller Raum
        # Geplante Räume: die Integration meldet sie nicht durchgehend (an der
        # Station oft leer) — den letzten bekannten Plan dieser Reinigung merken.
        planned = list(job.get("planned") or [])
        if not planned:
            try:
                planned = remember_plan(entity_id, job["start"].isoformat(), self._planned_rooms(entity_id))
            except Exception:
                planned = self._planned_rooms(entity_id)
        result = estimate_live(prof, job, planned, current_room, now, sig)
        result["mode"] = job.get("mode") or ""
        result["started_at"] = job["start"].astimezone().isoformat()
        result.setdefault("samples", prof.get("jobs", 0))
        result["started_by_erika"] = bool(started_by_erika)
        return result

    def preview(self, entity_id: str, segments: list[Any], mode: str, cycles: int = 1) -> dict[str, Any]:
        """Wie lange würde diese Reinigung ungefähr dauern? (vor dem Start)"""
        prof = self.profile(entity_id)
        if not prof:
            return {"available": False, "reason": "learning"}
        rooms = self.segment_names(entity_id, segments)
        if not rooms:
            return {"available": False, "reason": "no_rooms"}
        now = datetime.now(timezone.utc)
        job = {"start": now, "kind": "room", "mode": (mode or "").lower(), "rooms": {},
               "cycles": max(1, int(cycles or 1))}
        result = estimate(prof, job, rooms, "", now)
        if result.get("basis") != "same_job" or result.get("scaled_cycles"):
            # Genau das gab es noch nie: Fläche mal Tempo statt Räume zusammenzählen
            secs = pace.by_area(prof.get("pace") or {}, rooms, job["mode"], "", job["cycles"])
            if secs:
                result = {**_result(secs, now, result.get("rooms") or [], [], basis="area"), "rough": True}
        result.pop("finish_at", None)
        result.pop("finish_hm", None)
        result.pop("overdue", None)
        result["planned_rooms"] = rooms
        return result
