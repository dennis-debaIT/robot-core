from datetime import date

import pytest

from app.services.period import parse

TODAY = date(2026, 12, 25)      # Freitag


@pytest.mark.parametrize("text,first,last,label", [
    ("Was war gestern?", "2026-12-24", "2026-12-24", "Gestern"), ("vorgestern", "2026-12-23", "2026-12-23", "Vorgestern"),
    ("letzte Woche", "2026-12-14", "2026-12-20", "Letzte Woche"), ("diese Woche", "2026-12-21", "2026-12-25", "Diese Woche"),
    ("letzten Monat", "2026-11-01", "2026-11-30", "Letzten Monat"), ("im November", "2026-11-01", "2026-11-30", "Im November"),
    ("im Juli 2025", "2025-07-01", "2025-07-31", "Im Juli 2025"), ("im Dezember", "2026-12-01", "2026-12-25", "Im Dezember"),
    ("seit Oktober", "2026-10-01", "2026-12-25", "Seit Oktober"), ("am Freitag", "2026-12-18", "2026-12-18", "Am Freitag"),
    ("am letzten Montag", "2026-12-21", "2026-12-21", "Am Montag"), ("die letzten 14 Tage", "2026-12-12", "2026-12-25", "In den letzten 14 Tagen"),
    ("in den letzten drei Monaten", "2026-09-27", "2026-12-25", "In den letzten 90 Tagen"), ("am 3. November", "2026-11-03", "2026-11-03", "Am 3. November"),
    ("am 3.11.", "2026-11-03", "2026-11-03", "Am 3. November"), ("letztes Jahr", "2025-01-01", "2025-12-31", "Letztes Jahr"), ("dieses Jahr", "2026-01-01", "2026-12-25", "Dieses Jahr"),
    ("im Sommer", "2026-06-01", "2026-08-31", "Im Sommer"), ("am Wochenende", "2026-12-19", "2026-12-20", "Am Wochenende"), ("im Jahr 2025", "2025-01-01", "2025-12-31", "Im Jahr 2025"),
])
def test_periods(text, first, last, label):
    p = parse(text, TODAY)
    assert (p.first.isoformat(), p.last.isoformat(), p.label) == (first, last, label)


def test_no_period_and_previous():
    assert parse("Wie autark sind wir?", TODAY) is None and parse("am 31.2.", TODAY) is None and parse("im Jahr 2031", TODAY) is None
    assert [d.isoformat() for d in parse("letzten Monat", TODAY).previous()] == ["2026-10-01", "2026-10-31"]
    assert [d.isoformat() for d in parse("letzte Woche", TODAY).previous()] == ["2026-12-07", "2026-12-13"]
