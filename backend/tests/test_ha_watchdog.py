from datetime import datetime, timedelta, timezone

from app.modules.ha_watchdog import service as W

NOW = datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc)


def iso(minutes_ago: float) -> str:
    return (NOW - timedelta(minutes=minutes_ago)).isoformat()


def robots(dreame_state="docked", dreame_reported=600, other="cleaning", other_changed=20):
    return [
        {"entity_id": "vacuum.r5023a", "state": other, "last_changed": iso(other_changed),
         "last_reported": iso(other_changed), "attributes": {"friendly_name": "Krümel Knecht"}},
        {"entity_id": "vacuum.krumel_knecht", "state": dreame_state, "last_changed": iso(dreame_reported),
         "last_reported": iso(dreame_reported), "attributes": {"friendly_name": "Krümel Knecht  Krümel Knecht"}},
        {"entity_id": "vacuum.carsten_carsten", "state": "docked", "last_changed": iso(900),
         "last_reported": iso(900), "attributes": {"friendly_name": "Carsten  Carsten"}},
    ]


def test_conflicting_robot_integrations_are_detected():
    problems, _ = W.find_problems([], robots(), {}, NOW)
    assert [p["service_data"] for p in problems] == [{"entity_id": "vacuum.krumel_knecht"}]


def test_no_problem_when_both_agree_or_conflict_is_fresh():
    assert W.find_problems([], robots(dreame_state="cleaning", dreame_reported=19), {}, NOW)[0] == []
    # erst 2 Min Widerspruch → abwarten (Integrationen melden zeitversetzt)
    assert W.find_problems([], robots(other_changed=2), {}, NOW)[0] == []
    # Dreame hat nach dem Start noch gemeldet → kein Hänger
    assert W.find_problems([], robots(dreame_reported=10), {}, NOW)[0] == []


def test_failed_entry_only_after_waiting():
    entries = [{"entry_id": "abc", "domain": "dreame_vacuum", "title": "Krümel", "state": "setup_retry"},
               {"entry_id": "off", "domain": "huawei_solar", "title": "", "state": "not_loaded", "disabled_by": "user"}]
    problems, seen = W.find_problems(entries, [], {}, NOW)
    assert problems == [] and "entry:abc" in seen
    problems, _ = W.find_problems(entries, [], {"entry:abc": iso(31)}, NOW)
    assert problems[0]["service_data"] == {"entry_id": "abc"}


class FakeHA:
    def __init__(self, states):
        self.states, self.calls = states, []

    def get_states(self):
        return self.states

    def call_service(self, domain, service, data):
        self.calls.append((domain, service, data))
        return True


class FakeProvider:
    def _get(self, path):
        return []


def test_reload_once_then_warn_once(temp_db, monkeypatch):
    notes = []
    monkeypatch.setattr(W.WatchdogService, "_notify", lambda self, text: notes.append(text))
    ha = FakeHA(robots())
    svc = W.WatchdogService(provider=FakeProvider(), ha=ha)
    assert svc.check(NOW)[0]["result"] == "neu geladen"
    assert ha.calls == [("homeassistant", "reload_config_entry", {"entity_id": "vacuum.krumel_knecht"})]
    # hängt weiter → kein zweites Neuladen innerhalb der Sperrzeit, aber einmal Bescheid
    assert svc.check(NOW + timedelta(minutes=5))[0]["result"] == "hilft nicht, gemeldet"
    assert svc.check(NOW + timedelta(minutes=10)) == []
    assert len(ha.calls) == 1 and len(notes) == 1      # geholfen = nur Protokoll, gemeldet wird erst, wenn es weiter hängt
    assert W.status()["log"][0]["result"] == "hilft nicht, gemeldet"
    # nach der Sperrzeit wieder ein Versuch
    ha.states = robots(other_changed=7 * 60, dreame_reported=8 * 60)
    assert svc.check(NOW + timedelta(hours=7))[0]["result"] == "neu geladen"


def _silent_states(task="room_cleaning", sensor_minutes=16, camera_minutes=0):
    return [
        {"entity_id": "vacuum.krumel_knecht", "state": "cleaning", "last_changed": iso(40),
         "last_reported": iso(sensor_minutes), "attributes": {"friendly_name": "Krümel Knecht  Krümel Knecht"}},
        {"entity_id": "sensor.krumel_knecht_status", "state": task, "last_changed": iso(sensor_minutes)},
        {"entity_id": "sensor.krumel_knecht_cleaning_time", "state": "0", "last_changed": iso(sensor_minutes)},
        {"entity_id": "sensor.krumel_knecht_task_type", "state": "standard", "last_changed": iso(0)},
        {"entity_id": "camera.krumel_knecht_map", "state": "x", "last_changed": iso(camera_minutes)},
    ]


def test_silent_integration_during_cleaning_is_detected():
    problems, _ = W.find_problems([], _silent_states(), {}, NOW)
    assert [p["service_data"] for p in problems] == [{"entity_id": "vacuum.krumel_knecht"}]
    assert "Krümel Knecht" == problems[0]["label"]


def test_silent_rule_ignores_idle_robot_and_short_silence():
    assert W.find_problems([], _silent_states(task="charging"), {}, NOW)[0] == []
    assert W.find_problems([], _silent_states(sensor_minutes=10), {}, NOW)[0] == []


def test_silent_rule_needs_progress_sensor():
    states = [s for s in _silent_states() if not s["entity_id"].endswith("_cleaning_time")]
    assert W.find_problems([], states, {}, NOW)[0] == []


HUAWEI = {"entry_id": "hw", "domain": "huawei_solar", "title": "SUN2000", "state": "loaded"}


def _huawei_states(dead_minutes=65, dongle_minutes=1, n_dead=4):
    states = [{"entity_id": f"sensor.wechselrichter_{i}", "state": "unavailable", "last_changed": iso(dead_minutes),
               "last_updated": iso(dead_minutes), "attributes": {}} for i in range(n_dead)]
    states.append({"entity_id": "sensor.sdongle_netzleistung", "state": "1.7", "last_changed": iso(dongle_minutes),
                   "last_updated": iso(dongle_minutes), "attributes": {}})
    states.append({"entity_id": "sensor.zigbee_tot", "state": "unavailable", "last_changed": iso(900),
                   "attributes": {}})
    return states


def _huawei_map(states):
    return {s["entity_id"]: "hw" for s in states if s["entity_id"] != "sensor.zigbee_tot"}


def test_partly_dead_integration_is_detected():
    st = _huawei_states(dead_minutes=25)
    problems, _ = W.find_problems([HUAWEI], st, {}, NOW, _huawei_map(st))
    assert [p["service_data"] for p in problems] == [{"entry_id": "hw"}]
    assert problems[0]["renew"] and "4 Werte" in problems[0]["reason"]


def test_partly_dead_rule_ignores_normal_gaps_and_full_outage():
    # kurze Aussetzer (meist unter 20 Min) kommen von selbst zurück
    st = _huawei_states(dead_minutes=15)
    assert W.find_problems([HUAWEI], st, {}, NOW, _huawei_map(st))[0] == []
    # alles still (Gerät/Netz weg) → kein Hänger dieser Art
    st = _huawei_states(dongle_minutes=60)
    assert W.find_problems([HUAWEI], st, {}, NOW, _huawei_map(st))[0] == []
    # einzelne tote Werte sind kein Hänger
    st = _huawei_states(n_dead=2)
    assert W.find_problems([HUAWEI], st, {}, NOW, _huawei_map(st))[0] == []
    # andere Integrationen (Zigbee & Co.) nicht
    other = dict(HUAWEI, domain="zha")
    st = _huawei_states()
    assert W.find_problems([other], st, {}, NOW, _huawei_map(st))[0] == []


class TemplateProvider:
    def __init__(self, mapping):
        self.mapping, self.templates = mapping, []

    def _get(self, path):
        return [HUAWEI]

    def _post(self, path, payload):
        self.templates.append(payload["template"])
        return [[k, v] for k, v in self.mapping.items()] + [None]


def test_partly_dead_reloads_again_after_new_dropout(temp_db, monkeypatch):
    monkeypatch.setattr(W.WatchdogService, "_notify", lambda self, text: None)
    st = _huawei_states()
    ha = FakeHA(st)
    prov = TemplateProvider(_huawei_map(st))
    svc = W.WatchdogService(provider=prov, ha=ha)
    assert svc.check(NOW)[0]["result"] == "neu geladen"
    assert "integration_entities(d)" in prov.templates[0] and "huawei_solar" in prov.templates[0]
    # hängt weiter (gleicher Ausfall) → einmal melden, nicht nochmal laden
    assert svc.check(NOW + timedelta(minutes=5))[0]["result"] == "hilft nicht, gemeldet"
    # Neuladen hatte geholfen, 2 h später erneut weg → wieder neu laden trotz Sperrzeit
    later = NOW + timedelta(hours=2)
    ha.states = [dict(s, last_changed=(later - timedelta(minutes=65)).isoformat()) if s["state"] == "unavailable"
                 and s["entity_id"] != "sensor.zigbee_tot" else dict(s, last_updated=later.isoformat())
                 for s in st]
    assert svc.check(later)[0]["result"] == "neu geladen"
    assert [c[2] for c in ha.calls] == [{"entry_id": "hw"}, {"entry_id": "hw"}]


def test_slow_reload_is_not_a_failure(temp_db, monkeypatch):
    """Home Assistant antwortet erst nach dem Neuladen: Zwölfmal stand „fehlgeschlagen“ im Chat, obwohl es geholfen hatte."""
    notes = []
    monkeypatch.setattr(W.WatchdogService, "_notify", lambda self, text: notes.append(text))

    class Slow(FakeHA):
        answer = (False, "timeout", "")

        def call_service_detail(self, domain, service, data):
            self.calls.append((domain, service, data))
            return self.answer

    ha = Slow(robots())
    assert W.WatchdogService(provider=FakeProvider(), ha=ha).check(NOW)[0]["result"] == "neu geladen" and notes == []
    # echter Fehler: einmal am Tag melden, nicht nach jeder Sperrzeit
    ha.answer = (False, "http", "HTTP 500")
    ha.states = robots(other_changed=7 * 60, dreame_reported=8 * 60)
    for h in (7, 14):
        W.WatchdogService(provider=FakeProvider(), ha=ha).check(NOW + timedelta(hours=h))
    assert len(notes) == 1 and "fehlgeschlagen" in notes[0]
