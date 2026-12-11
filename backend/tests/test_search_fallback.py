"""Websuche: Wikipedia als letzte Rettung (IPv6), Suchbegriff aus indirekter Frage."""
from __future__ import annotations

from app.search.providers.web import WebProvider
from app.search.providers.wikipedia import WikipediaProvider
from app.search.service import SearchService


def test_indirect_question_is_shortened(temp_db):
    s = SearchService()
    assert s.extract_query("suche im internet was der tankrabatt ist") == "tankrabatt"
    assert s.extract_query("was ist der tankrabatt?") == "tankrabatt"
    assert s.extract_query("Such mal im Internet wer Olaf Scholz ist") == "Olaf Scholz"


def test_wikipedia_used_when_web_search_fails(temp_db, monkeypatch):
    calls = []
    monkeypatch.setattr(WebProvider, "search", lambda self, q: calls.append("web") or None)
    monkeypatch.setattr(WikipediaProvider, "search", lambda self, q: calls.append("wiki") or {
        "title": "Tankrabatt", "snippet": "Steuersenkung auf Kraftstoffe 2022.", "url": "https://de.wikipedia.org/wiki/Tankrabatt"})
    res = SearchService().search("tankrabatt")
    assert res and res.title == "Tankrabatt"
    assert calls == ["web", "wiki"]


def test_wikipedia_not_asked_twice(temp_db, monkeypatch):
    calls = []
    monkeypatch.setattr(WebProvider, "search", lambda self, q: calls.append("web") or None)
    monkeypatch.setattr(WikipediaProvider, "search", lambda self, q: calls.append("wiki") or None)
    assert SearchService().search("Wer ist Olaf Scholz") is None
    assert calls.count("wiki") == 1
