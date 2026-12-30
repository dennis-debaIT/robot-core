"""Genauer hinsehen: Wo hat sich auf dem Bild etwas verändert, und wie sieht diese Stelle vergrößert aus?

Das Modell rechnet jedes Bild auf eine feste Größe herunter. Ein Mensch hinten im Garten oder eine Katze in der Einfahrt ist dann nur noch ein paar Punkte
groß. Verglichen wird mit den übrigen Bildern des Besuchs und denen der Einträge davor und danach, Tag mit Tag und Nacht mit Nacht. Es zählt die Zeichnung einer
Kachel, nicht ihre Helligkeit: Wolken und Schatten ändern nur die."""
from __future__ import annotations

from datetime import timedelta
from typing import Any

from . import events as E, pictures

W, H, TILE = 320, 180, 10
COLS, ROWS = W // TILE, H // TILE
OWN, REFS, MOST = 4, 6, 2               # Vergleichsbilder aus demselben Besuch, insgesamt; Ausschnitte je Bild
NEAR = timedelta(days=3)
Stats = list[tuple[bytes, float, float]]


def _small(data: bytes) -> tuple[bytes, bool]:
    """(Helligkeit 320×180, farbig?). Nachtbilder sind schwarzweiß."""
    raw = pictures._ffmpeg(["-i", "pipe:0", "-frames:v", "1", "-vf", f"scale={W}:{H},format=yuv444p", "-f", "rawvideo", "pipe:1"], data, 20)
    size = W * H
    if len(raw) < 3 * size:
        raise ValueError("kein Bild")
    tint = raw[size::97]
    return raw[:size], sum(abs(v - 128) for v in tint) / len(tint) > 2


def _tiles(grey: bytes) -> Stats:
    """Je Kachel ihr Ausschnitt mit zwei Punkten Rand, Mittelwert und Streuung."""
    out = []
    for row in range(ROWS):
        for col in range(COLS):
            x0, x1 = max(0, col * TILE - 2), min(W, (col + 1) * TILE + 2)
            px = b"".join(grey[y * W + x0:y * W + x1] for y in range(max(0, row * TILE - 2), min(H, (row + 1) * TILE + 2)))
            mean = sum(px) / len(px)
            out.append((px, mean, (sum((v - mean) ** 2 for v in px) / len(px)) ** 0.5))
    return out


def _differs(a: tuple[bytes, float, float], b: tuple[bytes, float, float]) -> bool:
    (pa, ma, sa), (pb, mb, sb) = a, b
    if max(sa, sb) < 7:
        return abs(ma - mb) > 45
    if min(sa, sb) < 3:
        return True
    return sum((x - ma) * (y - mb) for x, y in zip(pa, pb)) / len(pa) / (sa * sb) < 0.45


def _groups(hit: set[int]) -> list[set[int]]:
    """Zusammenhängende Kacheln, die größte Gruppe zuerst. Eine Kachel Lücke darf sein."""
    left, out = set(hit), []
    while left:
        todo = [left.pop()]
        group = set(todo)
        while todo:
            row, col = divmod(todo.pop(), COLS)
            for r in range(max(0, row - 2), min(ROWS, row + 3)):
                for c in range(max(0, col - 2), min(COLS, col + 3)):
                    if (k := r * COLS + c) in left:
                        left.discard(k), group.add(k), todo.append(k)
        out.append(group)
    return sorted(out, key=len, reverse=True)


def spots(shot: Stats, others: list[Stats]) -> list[tuple[int, int, int, int]]:
    """Veränderte Stellen als (links, oben, rechts, unten) auf 320×180."""
    if not others:
        return []
    hit = {i for i in range(ROWS * COLS) if 2 * sum(_differs(shot[i], o[i]) for o in others) >= len(others)}
    boxes = []
    for group in [g for g in _groups(hit) if len(g) >= 2][:MOST]:
        rows, cols = [i // COLS for i in group], [i % COLS for i in group]
        boxes.append((min(cols) * TILE, min(rows) * TILE, (max(cols) + 1) * TILE, (max(rows) + 1) * TILE))
    return boxes


def frame(box: tuple[int, int, int, int]) -> tuple[float, float, float, float]:
    """Ausschnitt mit Umgebung als Anteile (Breite, Höhe, links, oben): mindestens ein Viertel der Bildbreite."""
    x0, y0, x1, y1 = box
    side = max(80, int(max(x1 - x0, y1 - y0) * 1.6))
    w, h = min(W, side), min(H, side)
    return w / W, h / H, min(max(0, (x0 + x1 - w) / 2), W - w) / W, min(max(0, (y0 + y1 - h) / 2), H - h) / H


def _cut(data: bytes, box: tuple[int, int, int, int]) -> bytes:
    w, h, x, y = frame(box)
    return pictures._ffmpeg(["-i", "pipe:0", "-frames:v", "1", "-vf", f"crop=iw*{w:.4f}:ih*{h:.4f}:iw*{x:.4f}:ih*{y:.4f},scale=768:-2", "-q:v", "4", "-f", "mjpeg", "pipe:1"], data, 20)


def _neighbours(event: dict[str, Any]) -> list[list[dict[str, Any]]]:
    """Bilder der zeitlich nächsten anderen Einträge dieser Kamera."""
    rows = [r for r in E.rows(event["camera"], event["at"] - NEAR) if r["id"] != event["id"] and timedelta(minutes=1) < abs(r["at"] - event["at"]) < NEAR]
    rows = sorted(rows, key=lambda r: abs(r["at"] - event["at"]))[:4 * REFS]
    found = pictures.of([r["id"] for r in rows])
    return [found[r["id"]] for r in rows if found.get(r["id"])]


def earlier(event: dict[str, Any], most: int = 3) -> list[bytes]:
    """Je ein Bild der letzten Einträge davor: Was stand da schon?"""
    rows = [r for r in E.rows(event["camera"], event["at"] - NEAR) if r["id"] != event["id"] and r["at"] < event["at"] - timedelta(minutes=1)][:4 * most]
    found = pictures.of([r["id"] for r in rows])
    data = (pictures.load(found[r["id"]][-1]["id"]) for r in rows if found.get(r["id"]))
    return [d for d in data if d][:most]


def looks(event: dict[str, Any], every: list[bytes], shots: list[bytes]) -> list[list[bytes]]:
    """Je Bild aus ``shots`` die vergrößerten Stellen, an denen etwas anders ist. Leere Listen, wenn das nicht geht: dann zählt nur das ganze Bild."""
    try:
        with pictures._work:
            own = {s: _small(s) for s in dict.fromkeys(every)}
            stats = {s: _tiles(g) for s, (g, _) in own.items()}
            tints = {own[s][1] for s in shots}
            extra: dict[bool, list[Stats]] = {True: [], False: []}
            for pics in _neighbours(event):
                if all(len(extra[t]) >= REFS for t in tints):
                    break
                if data := pictures.load(pics[-1]["id"], small=True):
                    try:
                        grey, tint = _small(data)
                    except Exception:  # noqa: BLE001 — ein kaputtes Vergleichsbild fehlt eben
                        continue
                    if tint in tints and len(extra[tint]) < REFS:
                        extra[tint].append(_tiles(grey))
            out = []
            for s in shots:
                mine = [o for o in own if o != s and own[o][1] == own[s][1]]
                mine = mine if len(mine) <= OWN else [mine[round(i * (len(mine) - 1) / (OWN - 1))] for i in range(OWN)]
                refs = [stats[o] for o in mine]
                out.append([c for b in spots(stats[s], refs + extra[own[s][1]][:REFS - len(refs)]) if (c := _cut(s, b))[:2] == b"\xff\xd8"])
            return out
    except Exception as exc:  # noqa: BLE001
        pictures._complain("Ausschnitt", exc)
        return [[] for _ in shots]
