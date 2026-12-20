from datetime import datetime, timedelta, timezone

from app.modules.threads import service as ts
from app.modules.threads import topics as tp

EVENING = datetime(2026, 12, 20, 18, 30, tzinfo=timezone.utc)   # 19:30 Berlin


def news(title, hours_ago, desc="", link=None):
    return {"title": title, "description": desc, "link": link or title, "source": "Tagesschau",
            "pub_date": (EVENING - timedelta(hours=hours_ago)).isoformat()}


def test_follow_dedup_limit_and_unfollow(temp_db):
    assert tp.follow("Dennis", "Darmstadt 98")["created"] is True
    assert tp.follow("dennis", "darmstadt 98")["created"] is False
    assert tp.follow("Dennis", "über das")["ok"] is False
    for t in ("Bahnstreik", "Bitcoin", "Mars", "Wetter"):
        assert tp.follow("Dennis", t)["ok"]
    assert tp.follow("Dennis", "Eintracht")["ok"] is False      # höchstens 5
    assert tp.follow("Nela", "Eintracht")["ok"]
    assert tp.unfollow("Dennis", "darmstadt") == ["Darmstadt 98"]
    assert tp.unfollow("Dennis", "Eintracht") == []               # gehört Nela
    nela_id = tp.list_for("Nela")[0]["id"]
    assert tp.unfollow("Dennis", nela_id) == []
    assert len(tp.list_for("Dennis")) == 4


def test_matches_folds_and_needs_all_words():
    w = tp.topic_words("Darmstadt 98")
    assert tp.matches({"title": "SV Darmstadt 98 gewinnt"}, w)
    assert not tp.matches({"title": "Darmstadt: Neue Straßenbahn"}, w)
    assert tp.matches({"title": "Großer Streik bei der Bahn", "description": "Bahnstreik ab Montag"},
                      tp.topic_words("Bahnstreik"))
    assert tp.matches({"title": "Ärger in Köln"}, tp.topic_words("arger koln"))
    assert not tp.matches({"title": "Sportminister wettert gegen EU"}, tp.topic_words("Wetter"))
    assert not tp.matches({"title": "Der Bahnverkehr kam zum Stillstand"}, tp.topic_words("Bahn"))
    assert tp.matches({"title": "Streik bei der Bahn"}, tp.topic_words("Bahn"))
    assert tp.matches({"title": "Neue Drohnen über Flughäfen"}, tp.topic_words("Drohne"))


def test_tick_once_per_day_only_new_items(temp_db):
    tp.follow("Dennis", "Darmstadt 98")
    tp.follow("Dennis", "Bitcoin")
    out = []
    items = [news("SV Darmstadt 98 siegt 3:1", 2, "Die Lilien gewinnen auswärts. Trainer zufrieden. Mehr folgt."),
             news("Darmstadt 98 alt", 50), news("Wetter", 1)]
    deliver = lambda p, t, m: out.append((p, t, m))
    assert tp.tick(EVENING - timedelta(hours=6), lambda: items, deliver) == 0    # vor 17 Uhr
    assert tp.tick(EVENING, lambda: items, deliver) == 1
    assert out[0][0] == "Dennis"
    assert out[0][2] == ("Neues zu „Darmstadt 98“: SV Darmstadt 98 siegt 3:1. Die Lilien gewinnen auswärts. "
                         "Trainer zufrieden. (Quelle: Tagesschau)")
    assert tp.tick(EVENING + timedelta(minutes=30), lambda: items, deliver) == 0   # heute schon geschaut
    nxt = EVENING + timedelta(days=1)
    items2 = [dict(items[0], pub_date=(nxt - timedelta(hours=1)).isoformat())]
    assert tp.tick(nxt, lambda: items2, deliver) == 0      # dieselbe Meldung nicht nochmal


def test_tick_respects_optout_and_tool(temp_db):
    from app.brain.tools import ToolContext
    from app.modules.threads.tools import _topic
    ctx = ToolContext.__new__(ToolContext)
    object.__setattr__(ctx, "person_name", "Dennis") if hasattr(ctx, "__dataclass_fields__") else None
    ctx.person_name = "Dennis"
    assert _topic({"thema": "Bitcoin", "aktion": "verfolgen"}, ctx).startswith("OK:")
    assert "Bitcoin" in _topic({"aktion": "liste"}, ctx)
    ts.set_person_enabled("Dennis", False)
    assert tp.tick(EVENING, lambda: [news("Bitcoin steigt", 1)], lambda *a: None) == 0
    assert _topic({"thema": "bitcoin", "aktion": "abbestellen"}, ctx) == "OK: Abbestellt: Bitcoin"
