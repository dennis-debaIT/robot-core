from app.services.summary_service import spoken_title


def test_separators_become_pauses():
    assert spoken_title("NDR1 NS | Hitquiz") == "NDR1 NS, Hitquiz"
    assert spoken_title("Team • Planung · Q1") == "Team, Planung, Q1"
    assert spoken_title("|| Arzt ||") == "Arzt"


def test_normal_titles_unchanged():
    for t in ("Zahnarzt 14 Uhr", "Meeting #3", "Kita-Fest", "Müll/Papier", "Dr. Müller"):
        assert spoken_title(t) == t
