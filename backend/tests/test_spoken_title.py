from app.services.summary_service import spoken_title


def test_separators_become_pauses():
    assert spoken_title("NDR1 NS | Hitquiz") == "NDR1 NS, Hitquiz"
    assert spoken_title("Team • Planung · Q1") == "Team, Planung, Q1"
    assert spoken_title("|| Arzt ||") == "Arzt"


def test_normal_titles_unchanged():
    for t in ("Zahnarzt 14 Uhr", "Meeting #3", "Kita-Fest", "Müll/Papier", "Dr. Müller"):
        assert spoken_title(t) == t


def test_calendar_chat_snippet_speaks_separator_as_pause():
    from app.search.providers.homeassistant import HomeAssistantProvider
    text = HomeAssistantProvider.calendar_snippet(
        [{"label": "Morgen", "events": [{"title": "NDR1 NS | Hitquiz", "time": "14:00", "end_time": "15:00"}]}],
        focus="tomorrow")
    assert "|" not in text and "NDR1 NS, Hitquiz" in text
