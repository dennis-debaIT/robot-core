"""Meldungen aus dem Vorrat: einmal schreiben, gegenlesen, dann ohne Anfrage verbrauchen."""
import pytest

from app.services import phrase_stock as ps

MEANING = "Flitzi ist fertig und fährt zurück zur Ladestation."


@pytest.fixture()
def model(temp_db, monkeypatch):
    calls = []
    answers = {"write": "", "check": "1, 2, 3, 4, 5, 6, 7, 8, 9, 10"}

    def ask(system, user, max_tokens, temperature):
        kind = "check" if "Lektorin" in system else "write"
        calls.append(kind)
        return answers[kind]
    monkeypatch.setattr(ps, "_ask", ask)
    monkeypatch.setattr("app.brain.no_llm.active", lambda: False)
    monkeypatch.setattr(ps, "_failed", {})
    return calls, answers


def test_stock_is_written_once_and_used_up(model):
    calls, answers = model
    answers["write"] = "1. Die Klappe von Tor A steht offen.\n2. Tor A hat eine offene Klappe."
    got = {ps.take("r1", "Die Klappe von Tor A ist offen.") for _ in range(2)}
    assert got == {"Die Klappe von Tor A steht offen.", "Tor A hat eine offene Klappe."}
    assert calls == ["write", "check", "check"]
    ps.take("r1", "Die Klappe von Tor A ist offen.")
    assert calls.count("write") == 2


def test_proofreader_and_fixed_checks_throw_out_bad_lines(model):
    _, answers = model
    answers["write"] = ("1. Flitzi ist mit seinem Dienst gesellt und fährt zur Ladestation.\n2. Flitzi ist durch und fährt zur Ladestation.\n"
                        "3. Der Roboter ist fertig und fährt zur Ladestation.\n4. Flitzi ist um 18 Uhr fertig und fährt zur Ladestation.\n"
                        "5. Flitzi hat Feierabend und fährt zur Ladestation.\n6. Hat Flitzi alles geschafft?")
    answers["check"] = "2"       # Zeile 1 fällt beim Gegenlesen durch, 3 bis 6 kommen gar nicht erst dorthin
    assert ps.write(MEANING, "Flitzi", "Saugroboter") == []      # im zweiten Durchgang gibt es nur noch Nummer 1
    answers["check"] = "1, 2"
    assert sorted(ps.write(MEANING, "Flitzi", "Saugroboter")) == [
        "Flitzi ist durch und fährt zur Ladestation.", "Flitzi ist mit seinem Dienst gesellt und fährt zur Ladestation."]


def test_changed_text_starts_a_new_stock(model):
    calls, answers = model
    answers["write"] = "1. Das Fenster oben ist offen.\n2. Oben steht das Fenster offen."
    ps.take("r2", "Das Fenster oben ist offen.")
    ps.take("r2", "Das Fenster unten ist offen.")
    assert calls.count("write") == 2


def test_broken_model_falls_back_and_does_not_retry_at_once(model, monkeypatch):
    calls, _ = model
    assert ps.take("r3", "Das Tor ist offen.") is None and ps.take("r3", "Das Tor ist offen.") is None
    assert calls == ["write"]
    monkeypatch.setattr(ps, "_ask", lambda *a: (_ for _ in ()).throw(TimeoutError()))
    assert "Flitzi" in ps.take("r4", MEANING, "Flitzi", "Saugroboter")


def test_without_model_the_common_message_still_varies(temp_db, monkeypatch):
    monkeypatch.setattr("app.brain.no_llm.active", lambda: True)
    monkeypatch.setattr(ps, "_ask", lambda *a: pytest.fail("keine Anfrage ohne Modell"))
    said = [ps.take("r5", MEANING, "Flitzi", "Saugroboter") for _ in range(30)]
    assert len(set(said[:10])) == 10 and all("Flitzi" in s and "Ladestation" in s for s in said)
    assert all(a != b for a, b in zip(said, said[1:]))
    assert ps.take("r6", "Das Tor ist offen.") is None
    assert ps.take("r7", "Mähi ist fertig und fährt zur Ladestation.", "Mähi", "Mähroboter") is None
