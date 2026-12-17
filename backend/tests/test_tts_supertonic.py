"""Stimme "Erika" (Supertonic 3) in der Sprachausgabe."""
from types import SimpleNamespace

from app.voice import service as V


class _Cfg(SimpleNamespace):
    pass


def _settings(**kw):
    base = dict(tts_provider="sherpa_onnx", tts_voice_label="Erika", tts_speed=1.1, tts_speaker_id=1,
                tts_num_threads=4, tts_vits_model="", tts_tokens="", tts_data_dir="", tts_lexicon="",
                tts_rule_fsts="", tts_supertonic_dir="", tts_num_steps=8, tts_lang="de")
    base.update(kw)
    return SimpleNamespace(get_effective=lambda: _Cfg(**base))


def test_supertonic_ready_without_piper_paths(tmp_path):
    (tmp_path / "tts.json").write_text("{}")
    svc = V.TtsService(settings=_settings(tts_supertonic_dir=str(tmp_path)))
    st = svc.status()
    assert st["ready"] and st["model"] == str(tmp_path)


def test_supertonic_missing_dir_is_not_ready(tmp_path):
    svc = V.TtsService(settings=_settings(tts_supertonic_dir=str(tmp_path / "fehlt")))
    st = svc.status()
    assert not st["ready"] and st["reason"] == "model_paths_missing"


def test_supertonic_engine_and_generation(tmp_path, monkeypatch):
    (tmp_path / "tts.json").write_text("{}")
    (tmp_path / "vocoder.int8.onnx").write_text("")
    calls = {}

    class GenerationConfig:
        def __init__(self):
            self.extra = {}

    class OfflineTts:
        def __init__(self, cfg):
            calls["cfg"] = cfg

        def generate(self, text, gen):
            calls["gen"] = gen
            return SimpleNamespace(samples=[0.0, 0.1, -0.1], sample_rate=44100)

    class Cfg(SimpleNamespace):
        def validate(self):
            return True

    fake = SimpleNamespace(
        GenerationConfig=GenerationConfig, OfflineTts=OfflineTts, OfflineTtsConfig=Cfg,
        OfflineTtsModelConfig=SimpleNamespace, OfflineTtsSupertonicModelConfig=SimpleNamespace,
    )
    monkeypatch.setattr(V.importlib, "import_module", lambda name: fake)
    svc = V.TtsService(settings=_settings(tts_supertonic_dir=str(tmp_path)))
    result = svc._synthesize_sherpa("Hallo")
    st = calls["cfg"].model.supertonic
    assert st.vocoder.endswith("vocoder.int8.onnx") and st.tts_json.endswith("tts.json")
    gen = calls["gen"]
    assert gen.sid == 1 and gen.num_steps == 8 and gen.extra == {"lang": "de"}
    assert result.sample_rate == 44100 and result.audio_format == "wav"


def test_erika_in_voice_catalog():
    from app.api.routers.system import _TTS_MODELS
    assert _TTS_MODELS["erika"]["label"] == "Erika"


import pytest


@pytest.mark.parametrize("raw,spoken", [
    ("Diesel kostet gerade 2,089 €.", "Diesel kostet gerade 2 Euro 8."),
    ("Super E10: 1,759 €/l bei Aral", "Super E10: 1 Euro 75 pro Liter bei Aral"),
    ("Diesel 1,999 Euro pro Liter", "Diesel 1 Euro 99 pro Liter"),
    ("Das macht 12,50 €", "Das macht 12 Euro 50"),
    ("nur 0,99 €", "nur 99 Cent"),
    ("genau 3,00 €", "genau 3 Euro"),
    ("Price 2.09 €", "Price 2 Euro 9"),
    ("Die Rechnung: 2.089 €", "Die Rechnung: 2.089 Euro"),   # Tausenderpunkt bleibt
    ("50 €", "50 Euro"),
    # Literpreise in jeder Schreibweise, die Sprachmodelle liefern — nie ein "L" vorlesen
    ("Diesel: aktuell 1.889 €/L, fast Wochentief", "Diesel: aktuell 1 Euro 88 pro Liter, fast Wochentief"),
    ("Diesel kostet 1.889 EUR/l", "Diesel kostet 1 Euro 88 pro Liter"),
    ("Diesel kostet 1,889/l", "Diesel kostet 1 Euro 88 pro Liter"),
    ("Diesel kostet 1,889 €/Ltr", "Diesel kostet 1 Euro 88 pro Liter"),
    ("Diesel 1,889 €/ℓ", "Diesel 1 Euro 88 pro Liter"),
    ("Diesel kostet 1,889 € / L", "Diesel kostet 1 Euro 88 pro Liter"),
    ("Diesel kostet 1,889 Euro pro L", "Diesel kostet 1 Euro 88 pro Liter"),
])
def test_money_spoken_like_people_say_it(raw, spoken):
    assert V.TtsService.normalize_text(raw) == spoken


@pytest.mark.parametrize("raw,spoken", [
    ("Morgen werden es 2-4 Grad", "Morgen werden es 2 bis 4 Grad"),
    ("Morgen 2 – 4 °C und Regen", "Morgen 2 bis 4 Grad Celsius und Regen"),
    ("Nachts -3-1°", "Nachts minus 3 bis 1 Grad"),
    ("zwischen -5 und -2 Grad", "zwischen -5 und -2 Grad"),
    ("Werte von 2°-4° heute", "Werte von 2 bis 4 Grad heute"),
    ("Dortmund spielte 2-1", "Dortmund spielte 2-1"),          # Ergebnis bleibt
])
def test_temperature_range_spoken_as_bis(raw, spoken):
    assert V.TtsService.normalize_text(raw) == spoken
