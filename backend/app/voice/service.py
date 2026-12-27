from __future__ import annotations

import importlib
import io
import json
import math
import os
import re
import threading
import wave
from dataclasses import dataclass
from typing import Any

from app.core.settings import SettingsService


@dataclass
class SynthesisResult:
    provider: str
    sample_rate: int
    duration_seconds: float
    audio_bytes: bytes
    audio_format: str = "wav"


class TtsService:
    def __init__(self, settings: SettingsService | None = None) -> None:
        self.settings = settings or SettingsService()
        self._one_at_a_time = threading.Lock()      # zwei Sätze gleichzeitig bremsen sich auf kleinen Geräten gegenseitig aus
        self._engine: Any = None
        self._engine_signature: tuple[Any, ...] | None = None

    @staticmethod
    def _read_model_name(model_path: str) -> str | None:
        json_path = model_path + ".json"
        try:
            with open(json_path) as f:
                return json.load(f).get("dataset")
        except Exception:
            return None

    def status(self) -> dict[str, Any]:
        config = self.settings.get_effective()
        provider = config.tts_provider
        if provider == "disabled":
            return {
                "provider": provider,
                "ready": False,
                "reason": "disabled",
                "voice_label": config.tts_voice_label,
                "speaker_id": config.tts_speaker_id,
                "speed": config.tts_speed,
            }
        if provider == "mock":
            return {
                "provider": provider,
                "ready": True,
                "reason": "mock_provider",
                "voice_label": config.tts_voice_label or "Mock",
                "speaker_id": config.tts_speaker_id,
                "speed": config.tts_speed,
            }
        if provider == "edge_tts":
            try:
                importlib.import_module("edge_tts")
                ready, reason = True, "ok"
            except Exception as exc:
                ready, reason = False, f"package_unavailable: {exc}"
            return {
                "provider": provider,
                "ready": ready,
                "reason": reason,
                "voice_label": config.tts_voice_label or "Edge TTS",
                "speaker_id": config.tts_speaker_id,
                "speed": config.tts_speed,
            }
        if provider != "sherpa_onnx":
            return {
                "provider": provider,
                "ready": False,
                "reason": "unknown_provider",
                "voice_label": config.tts_voice_label,
                "speaker_id": config.tts_speaker_id,
                "speed": config.tts_speed,
            }

        if config.tts_supertonic_dir:
            missing = [config.tts_supertonic_dir] if not os.path.exists(os.path.join(config.tts_supertonic_dir, "tts.json")) else []
        else:
            missing = [
                path
                for path in (config.tts_vits_model, config.tts_tokens, config.tts_data_dir)
                if not path or not os.path.exists(path)
            ]
        if missing:
            return {
                "provider": provider,
                "ready": False,
                "reason": "model_paths_missing",
                "missing_paths": missing,
                "voice_label": config.tts_voice_label,
                "speaker_id": config.tts_speaker_id,
                "speed": config.tts_speed,
            }
        try:
            importlib.import_module("sherpa_onnx")
        except Exception as exc:
            return {
                "provider": provider,
                "ready": False,
                "reason": "package_unavailable",
                "detail": str(exc),
                "voice_label": config.tts_voice_label,
                "speaker_id": config.tts_speaker_id,
                "speed": config.tts_speed,
            }

        return {
            "provider": provider,
            "ready": True,
            "reason": "ok",
            "voice_label": config.tts_voice_label,
            "speaker_id": config.tts_speaker_id,
            "speed": config.tts_speed,
            "model": config.tts_supertonic_dir or config.tts_vits_model,
            "model_name": self._read_model_name(config.tts_vits_model),
        }

    # ── Text-Normalisierung vor der Synthese ─────────────────────────────────

    _NUM = r"(\d+(?:[.,]\d+)?)"  # Zahl-Muster

    # Schwache Form (nach bestimmtem Artikel: "der erste Platz")
    _ORDINALS_DE: dict[int, str] = {
        1: 'erste',  2: 'zweite',  3: 'dritte',  4: 'vierte',  5: 'fünfte',
        6: 'sechste', 7: 'siebte', 8: 'achte',   9: 'neunte',  10: 'zehnte',
        11: 'elfte', 12: 'zwölfte', 13: 'dreizehnte', 14: 'vierzehnte',
        15: 'fünfzehnte', 16: 'sechzehnte', 17: 'siebzehnte',
        18: 'achtzehnte', 19: 'neunzehnte', 20: 'zwanzigste',
        21: 'einundzwanzigste', 22: 'zweiundzwanzigste', 23: 'dreiundzwanzigste',
        24: 'vierundzwanzigste', 25: 'fünfundzwanzigste', 26: 'sechsundzwanzigste',
        27: 'siebenundzwanzigste', 28: 'achtundzwanzigste', 29: 'neunundzwanzigste',
        30: 'dreißigste', 31: 'einunddreißigste',
    }
    # Starke Form ohne Artikel (Datum: "erster Juni", "achtzehnter November")
    _ORDINALS_STRONG_DE: dict[int, str] = {
        1: 'erster',  2: 'zweiter',  3: 'dritter',  4: 'vierter',  5: 'fünfter',
        6: 'sechster', 7: 'siebter', 8: 'achter',   9: 'neunter',  10: 'zehnter',
        11: 'elfter', 12: 'zwölfter', 13: 'dreizehnter', 14: 'vierzehnter',
        15: 'fünfzehnter', 16: 'sechzehnter', 17: 'siebzehnter',
        18: 'achtzehnter', 19: 'neunzehnter', 20: 'zwanzigster',
        21: 'einundzwanzigster', 22: 'zweiundzwanzigster', 23: 'dreiundzwanzigster',
        24: 'vierundzwanzigster', 25: 'fünfundzwanzigster', 26: 'sechsundzwanzigster',
        27: 'siebenundzwanzigster', 28: 'achtundzwanzigster', 29: 'neunundzwanzigster',
        30: 'dreißigster', 31: 'einunddreißigster',
    }
    _MONTHS_DE = (
        r'(?:Januar|Februar|März|April|Mai|Juni|Juli|August'
        r'|September|Oktober|November|Dezember)'
    )

    @classmethod
    def _ordinal_to_de(cls, m: re.Match) -> str:
        n = int(m.group(1))
        return cls._ORDINALS_DE.get(n, f"{n}ste") + ' '

    # Wörter vor einer Ordinalzahl, die keinen Satzanfang/Nomen markieren ("Der 1. FC", "Am 3. Spieltag")
    _ORDINAL_LEAD_WORDS = frozenset({
        "der", "die", "das", "den", "dem", "des", "ein", "eine", "einer", "einem", "einen",
        "am", "im", "zum", "zur", "beim", "vom", "ins", "ab", "bis", "seit", "jeden", "jede", "jeder",
    })

    @classmethod
    def _ordinal_or_sentence_end(cls, m: re.Match) -> str:
        """ "Platz 1. Dortmund folgt" ist Satzende, keine Ordinalzahl: Zahl nach
        Nomen (großgeschrieben, kein Artikel) und danach Großbuchstabe → Pause."""
        before = m.string[:m.start()]
        prev = re.search(r"([A-Za-zÄÖÜäöüß]+)\s+$", before)
        nxt = m.string[m.end():m.end() + 1]
        if (prev and prev.group(1)[0].isupper()
                and prev.group(1).lower() not in cls._ORDINAL_LEAD_WORDS
                and nxt.isupper()):
            return f"{m.group(1)}, "
        return cls._ordinal_to_de(m)

    @staticmethod
    def _year_to_de(m: re.Match) -> str:
        """1100–1999 → deutsche Sprechform (neunzehnhundertneunundachtzig)."""
        _ones = ['', 'ein', 'zwei', 'drei', 'vier', 'fünf', 'sechs', 'sieben',
                 'acht', 'neun', 'zehn', 'elf', 'zwölf', 'dreizehn', 'vierzehn',
                 'fünfzehn', 'sechzehn', 'siebzehn', 'achtzehn', 'neunzehn']
        _tens = ['', '', 'zwanzig', 'dreißig', 'vierzig', 'fünfzig',
                 'sechzig', 'siebzig', 'achtzig', 'neunzig']

        def _two(n: int) -> str:
            if n == 0:   return ''
            if n < 20:   return _ones[n]
            o, t = n % 10, n // 10
            return (_ones[o] + 'und' if o else '') + _tens[t]

        y = int(m.group(1))
        return _two(y // 100) + 'hundert' + _two(y % 100)

    # Betrag mit Cent: Komma immer, Punkt nur mit genau 2 Stellen ("2.089 €" wären 2089 €)
    _MONEY = re.compile(
        r"(?<![\d.,])(\d{1,6})(?:,(\d{2,3})|\.(\d{2}))(?![\d])\s*"
        r"(?:€|EUR\b|Euro\b)"
        r"(?P<litre>\s*(?:/|je|pro)\s*(?:Liter\b|Ltr\b\.?|l\b|L\b|ℓ))?",
    )
    # Literpreis — hier ist auch "1.889" eindeutig (kein Literpreis kostet 1889 €),
    # und die Währung darf fehlen ("1,889/l"). Ohne diese Regel blieb bei
    # "1.889 €/L" ein "/L" stehen, das die Stimme als Buchstaben "L" las.
    _LITRE_PRICE = re.compile(
        r"(?<![\d.,])(\d{1,2})[.,](\d{2,3})(?![\d])\s*"
        r"(?:(?:€|EUR\b|Euro\b)\s*)?"
        r"(?:/|je\b|pro\b)\s*(?:Liter\b|Ltr\b\.?|l\b|L\b|ℓ)",
    )

    _TEMP_RANGE = re.compile(
        r"(?<![\w.,])([-−]?\d{1,2}(?:[.,]\d)?)\s*(?:°\s*C?\s*)?(?:-|–|—|bis)\s*([-−]?\d{1,2}(?:[.,]\d)?)"
        r"\s*(°\s*C\b|°|Grad\b)",
    )

    @staticmethod
    def _temp_range_spoken(m: re.Match) -> str:
        def num(v: str) -> str:
            return ("minus " + v[1:]) if v[:1] in "-−" else v
        unit = "Grad Celsius" if m.group(3).replace(" ", "") == "°C" else "Grad"
        return f"{num(m.group(1))} bis {num(m.group(2))} {unit}"

    @classmethod
    def _money_spoken(cls, text: str) -> str:
        def litre(m: re.Match) -> str:
            euros, cents = int(m.group(1)), int(m.group(2)[:2])
            if euros == 0:
                return f"{cents} Cent pro Liter"
            return f"{euros} Euro {cents} pro Liter" if cents else f"{euros} Euro pro Liter"
        text = cls._LITRE_PRICE.sub(litre, text)

        def repl(m: re.Match) -> str:
            euros = int(m.group(1))
            cents = int((m.group(2) or m.group(3))[:2])   # 3. Stelle (Zehntel-Cent) fällt weg
            per_litre = bool(m.group("litre"))
            if euros == 0 and cents:
                out = f"{cents} Cent"
            elif cents:
                out = f"{euros} Euro {cents}"
            else:
                out = f"{euros} Euro"
            return out + (" pro Liter" if per_litre else "")
        return cls._MONEY.sub(repl, text)

    @classmethod
    def normalize_text(cls, text: str) -> str:
        """
        Bereitet Text für TTS auf: Einheiten, Abkürzungen und Sonderzeichen
        werden in sprechbaren Klartext umgewandelt.
        """
        n = cls._NUM

        # Jahreszahlen 1100–1999 → deutsche Sprechform
        # (espeak-ng liest "1989" als "eintausendneunhundert..." statt "neunzehnhundert...")
        text = re.sub(r'\b(1[1-9]\d{2})\b', cls._year_to_de, text)

        # Datum "01. Juni" / "18. November" → starke Ordinalform ohne Artikel
        # Muss VOR der allgemeinen Ordinalregel stehen
        text = re.sub(
            rf'\b(\d{{1,2}})\.\s+({cls._MONTHS_DE})\b',
            lambda m: cls._ORDINALS_STRONG_DE.get(int(m.group(1)), f"{m.group(1)}.") + ' ' + m.group(2),
            text,
            flags=re.IGNORECASE,
        )

        # Ordinalzahlen: "2. Platz" → "zweite Platz", "1. Bundesliga" → "erste Bundesliga"
        # Nur 1-2-stellige Zahlen gefolgt von Punkt+Leerzeichen (keine Dezimalzahlen betreffend)
        text = re.sub(r'\b(\d{1,2})\.\s', cls._ordinal_or_sentence_end, text)

        # Temperaturbereich (Wetter): "2-4 Grad", "-3–1 °C" → "2 bis 4 Grad",
        # "minus 3 bis 1 Grad". Nur mit Grad-Einheit, damit Bindestriche
        # sonst (Telefonnummern, Ergebnisse "2-1", Zeiten) unberührt bleiben.
        text = cls._TEMP_RANGE.sub(cls._temp_range_spoken, text)

        # Temperatur
        text = re.sub(rf"{n}\s*°\s*C\b", r"\1 Grad Celsius", text)
        text = re.sub(rf"{n}\s*°\s*F\b", r"\1 Grad Fahrenheit", text)
        text = re.sub(rf"{n}\s*°",       r"\1 Grad", text)

        # Geschwindigkeit / Gewicht / Länge
        text = re.sub(rf"{n}\s*km/h\b",  r"\1 Kilometer pro Stunde", text)
        text = re.sub(rf"{n}\s*m/s\b",   r"\1 Meter pro Sekunde", text)
        text = re.sub(rf"{n}\s*km\b",    r"\1 Kilometer", text, flags=re.IGNORECASE)
        text = re.sub(rf"{n}\s*kg\b",    r"\1 Kilogramm", text, flags=re.IGNORECASE)
        text = re.sub(rf"{n}\s*g\b",     r"\1 Gramm", text)
        text = re.sub(rf"{n}\s*m\b",     r"\1 Meter", text)
        text = re.sub(rf"{n}\s*cm\b",    r"\1 Zentimeter", text, flags=re.IGNORECASE)
        text = re.sub(rf"{n}\s*mm\b",    r"\1 Millimeter", text, flags=re.IGNORECASE)
        text = re.sub(rf"{n}\s*l\b",     r"\1 Liter", text)
        text = re.sub(rf"{n}\s*ml\b",    r"\1 Milliliter", text, flags=re.IGNORECASE)

        # Datenmengen
        text = re.sub(rf"{n}\s*GB\b",    r"\1 Gigabyte", text)
        text = re.sub(rf"{n}\s*MB\b",    r"\1 Megabyte", text)
        text = re.sub(rf"{n}\s*TB\b",    r"\1 Terabyte", text)
        text = re.sub(rf"{n}\s*KB\b",    r"\1 Kilobyte", text)

        # Frequenz
        text = re.sub(rf"{n}\s*GHz\b",   r"\1 Gigahertz", text)
        text = re.sub(rf"{n}\s*MHz\b",   r"\1 Megahertz", text)
        text = re.sub(rf"{n}\s*kHz\b",   r"\1 Kilohertz", text)
        text = re.sub(rf"{n}\s*Hz\b",    r"\1 Hertz", text)

        # Geldbeträge wie man sie sagt: "2,089 €" → "2 Euro 8" (die Zehntel-Cent
        # beim Sprit sagt niemand), "12,50 €" → "12 Euro 50", "0,99 €" → "99 Cent"
        text = cls._money_spoken(text)

        # Prozent / Währung
        text = re.sub(rf"{n}\s*%",       r"\1 Prozent", text)
        text = re.sub(rf"€\s*{n}",       r"\1 Euro", text)
        text = re.sub(rf"{n}\s*€",       r"\1 Euro", text)
        text = re.sub(rf"\$\s*{n}",      r"\1 Dollar", text)
        text = re.sub(rf"{n}\s*\$",      r"\1 Dollar", text)

        # Abkürzungen
        replacements = [
            ("z.B.", "zum Beispiel"), ("z. B.", "zum Beispiel"),
            ("u.a.", "unter anderem"), ("u. a.", "unter anderem"),
            ("etc.", "et cetera"), ("usw.", "und so weiter"),
            ("bzw.", "beziehungsweise"), ("bzgl.", "bezüglich"),
            ("ca.", "circa"), ("inkl.", "inklusive"), ("exkl.", "exklusive"),
            ("max.", "maximal"), ("min.", "minimal"),
            ("Nr.", "Nummer"), ("Str.", "Straße"),
            ("Dr.", "Doktor"), ("Prof.", "Professor"), ("Hrn.", "Herrn"),
        ]
        for abbr, full in replacements:
            # Nur am Wortanfang: "Termin." darf nicht zu "Terminimal" werden
            text = re.sub(r"(?<![A-Za-zÄÖÜäöüß])" + re.escape(abbr), full, text)

        # Sonderzeichen und Symbole
        text = text.replace("&", " und ")
        text = text.replace("→", " wird zu ")
        text = text.replace("←", " kommt von ")
        text = text.replace("–", ", ")
        text = text.replace("—", ", ")
        text = text.replace("|", ", ")
        # Slash nur ersetzen wenn zwischen Buchstaben/Zahlen ohne Protokoll (http:// bleibt)
        text = re.sub(r"(?<!:)(?<!\w)/(?!\w*/)", " oder ", text)

        # Satzenden-Punkte → kurze Pause (Komma) — espeak-ng macht bei "." lange Pausen
        # Nur Punkte die NICHT zwischen Ziffern stehen (Dezimalzahlen bleiben erhalten)
        text = re.sub(r'(?<!\d)\.(?!\d)', ',', text)

        # Leerzeichen bereinigen, überschüssige Kommas am Ende entfernen
        text = re.sub(r"\s{2,}", " ", text).strip().rstrip(',')
        return text

    def synthesize(self, text: str) -> SynthesisResult:
        config = self.settings.get_effective()
        provider = config.tts_provider
        normalized = self.normalize_text(text)
        if provider == "disabled":
            raise RuntimeError("TTS ist aktuell deaktiviert.")
        if provider == "mock":
            return self._synthesize_mock(normalized)
        if provider == "edge_tts":
            return self._synthesize_edge(normalized)
        if provider != "sherpa_onnx":
            raise RuntimeError(f"Unbekannter TTS-Provider: {provider}")
        return self._synthesize_sherpa(normalized)

    @staticmethod
    def _edge_voice() -> tuple[str, str]:
        try:
            from app.database.db import get_connection, read_state
            with get_connection() as conn:
                tts_cfg = read_state(conn, "tts_runtime_config", {})
            return tts_cfg.get("edge_voice") or os.getenv("ROBOT_TTS_EDGE_VOICE", "de-DE-KatjaNeural"), tts_cfg.get("edge_rate") or "+0%"
        except Exception:  # noqa: BLE001
            return os.getenv("ROBOT_TTS_EDGE_VOICE", "de-DE-KatjaNeural"), "+0%"

    def voice_key(self) -> tuple:
        """Alles, was den Klang bestimmt: Nur bei gleicher Stimme darf ein gespeicherter Satz wieder abgespielt werden."""
        c = self.settings.get_effective()
        extra = self._edge_voice() if c.tts_provider == "edge_tts" else (c.tts_vits_model, c.tts_supertonic_dir, c.tts_speaker_id, c.tts_speed, c.tts_num_steps)
        return (c.tts_provider, *extra)

    def media_type(self) -> str:
        return "audio/mpeg" if self.settings.get_effective().tts_provider == "edge_tts" else "audio/wav"

    def pieces(self, text: str) -> Any:
        """Tonstücke, sobald sie da sind. Nur die Online-Stimme liefert mehrere, die anderen das Ganze auf einmal."""
        if self.settings.get_effective().tts_provider != "edge_tts":
            yield self.synthesize(text).audio_bytes
            return
        import asyncio
        import edge_tts
        voice, rate = self._edge_voice()
        stream = edge_tts.Communicate(self.normalize_text(text), voice, rate=rate).stream()
        loop = asyncio.new_event_loop()
        try:
            while True:
                try:
                    chunk = loop.run_until_complete(asyncio.wait_for(stream.__anext__(), 15))
                except StopAsyncIteration:
                    return
                if chunk["type"] == "audio" and chunk["data"]:
                    yield chunk["data"]
        finally:
            try:
                loop.run_until_complete(stream.aclose())
            finally:
                loop.close()

    def _synthesize_edge(self, text: str) -> SynthesisResult:
        import asyncio
        try:
            import edge_tts
        except ImportError as exc:
            raise RuntimeError("edge-tts nicht installiert. Bitte 'pip install edge-tts' ausführen.") from exc

        voice, rate = self._edge_voice()

        async def _run() -> bytes:
            communicate = edge_tts.Communicate(text, voice, rate=rate)
            audio = b""
            async for chunk in communicate.stream():
                if chunk["type"] == "audio":
                    audio += chunk["data"]
            return audio

        try:
            loop = asyncio.new_event_loop()
            mp3_bytes = loop.run_until_complete(_run())
            loop.close()
        except Exception as exc:
            raise RuntimeError(f"Edge TTS Fehler: {exc}") from exc

        if not mp3_bytes:
            raise RuntimeError("Edge TTS: keine Audiodaten erhalten.")

        return SynthesisResult(
            provider="edge_tts",
            sample_rate=24000,
            duration_seconds=len(mp3_bytes) / 24000,
            audio_bytes=mp3_bytes,
            audio_format="mp3",
        )

    def _synthesize_mock(self, text: str) -> SynthesisResult:
        sample_rate = 22050
        duration = max(0.5, min(3.0, len(text) * 0.03))
        samples: list[float] = []
        total = int(duration * sample_rate)
        for index in range(total):
            t = index / sample_rate
            envelope = 0.4 if (index // 1600) % 2 == 0 else 0.2
            samples.append(math.sin(2 * math.pi * 220 * t) * envelope)
        return SynthesisResult(
            provider="mock",
            sample_rate=sample_rate,
            duration_seconds=duration,
            audio_bytes=self._wav_bytes(samples, sample_rate),
        )

    def _synthesize_sherpa(self, text: str) -> SynthesisResult:
        status = self.status()
        if not status["ready"]:
            raise RuntimeError(f"TTS nicht bereit: {status['reason']}")

        config = self.settings.get_effective()
        engine = self._get_or_create_engine()
        sherpa_onnx = importlib.import_module("sherpa_onnx")
        generation = sherpa_onnx.GenerationConfig()
        generation.sid = config.tts_speaker_id
        generation.speed = config.tts_speed
        generation.silence_scale = 0.2
        if config.tts_supertonic_dir:
            generation.num_steps = config.tts_num_steps
            generation.extra["lang"] = config.tts_lang or "de"
        with self._one_at_a_time:
            audio = engine.generate(text, generation)
        samples = list(audio.samples)
        if not samples:
            raise RuntimeError("Sherpa-ONNX hat kein Audio erzeugt.")
        sample_rate = int(audio.sample_rate)
        return SynthesisResult(
            provider="sherpa_onnx",
            sample_rate=sample_rate,
            duration_seconds=len(samples) / sample_rate,
            audio_bytes=self._wav_bytes(samples, sample_rate),
        )

    def _get_or_create_engine(self) -> Any:
        config = self.settings.get_effective()
        signature = (
            config.tts_provider,
            config.tts_vits_model,
            config.tts_tokens,
            config.tts_data_dir,
            config.tts_lexicon,
            config.tts_rule_fsts,
            config.tts_num_threads,
            config.tts_supertonic_dir,
        )
        if self._engine is not None and self._engine_signature == signature:
            return self._engine

        sherpa_onnx = importlib.import_module("sherpa_onnx")
        if config.tts_supertonic_dir:
            self._engine = sherpa_onnx.OfflineTts(self._supertonic_config(sherpa_onnx, config))
            self._engine_signature = signature
            return self._engine
        tts_config = sherpa_onnx.OfflineTtsConfig(
            model=sherpa_onnx.OfflineTtsModelConfig(
                vits=sherpa_onnx.OfflineTtsVitsModelConfig(
                    model=config.tts_vits_model,
                    lexicon=config.tts_lexicon,
                    data_dir=config.tts_data_dir,
                    tokens=config.tts_tokens,
                    noise_scale=0.667,    # Ausdrucksstärke (natürlicher Klang)
                    noise_scale_w=0.8,    # Prosodische Variation (weniger monoton)
                    length_scale=1.0,
                ),
                provider="cpu",
                debug=False,
                num_threads=config.tts_num_threads,
            ),
            rule_fsts=config.tts_rule_fsts,
            max_num_sentences=1,
        )
        if not tts_config.validate():
            raise RuntimeError("Sherpa-ONNX-Konfiguration ist ungültig.")
        self._engine = sherpa_onnx.OfflineTts(tts_config)
        self._engine_signature = signature
        return self._engine

    @staticmethod
    def _supertonic_config(sherpa_onnx: Any, config: Any) -> Any:
        """Supertonic 3 (Stimme "Erika"): neuere, natürlicher klingende Technik
        als Piper; auf erika ~0,7 s für einen kurzen Satz (Piper ~0,03 s,
        Edge TTS online ~1,5 s)."""
        d = config.tts_supertonic_dir

        def pick(stem: str) -> str:
            for name in (f"{stem}.int8.onnx", f"{stem}.onnx"):
                if os.path.exists(os.path.join(d, name)):
                    return os.path.join(d, name)
            return os.path.join(d, f"{stem}.int8.onnx")

        tts_config = sherpa_onnx.OfflineTtsConfig(
            model=sherpa_onnx.OfflineTtsModelConfig(
                supertonic=sherpa_onnx.OfflineTtsSupertonicModelConfig(
                    duration_predictor=pick("duration_predictor"),
                    text_encoder=pick("text_encoder"),
                    vector_estimator=pick("vector_estimator"),
                    vocoder=pick("vocoder"),
                    tts_json=os.path.join(d, "tts.json"),
                    unicode_indexer=os.path.join(d, "unicode_indexer.bin"),
                    voice_style=os.path.join(d, "voice.bin"),
                ),
                provider="cpu",
                debug=False,
                num_threads=config.tts_num_threads,
            ),
            max_num_sentences=1,
        )
        if not tts_config.validate():
            raise RuntimeError("Supertonic-Konfiguration ist ungültig.")
        return tts_config

    @staticmethod
    def _wav_bytes(samples: list[float], sample_rate: int) -> bytes:
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as wav_file:
            wav_file.setnchannels(1)
            wav_file.setsampwidth(2)
            wav_file.setframerate(sample_rate)
            try:
                import numpy as np                  # Einzeln gewandelt kosteten lange Antworten auf kleinen Geräten eine halbe Sekunde
                pcm = (np.clip(np.asarray(samples, dtype=np.float32), -1.0, 1.0) * 32767.0).astype("<i2").tobytes()
            except ImportError:
                pcm = b"".join(int(max(-1.0, min(1.0, float(s))) * 32767.0).to_bytes(2, "little", signed=True) for s in samples)
            wav_file.writeframes(pcm)
        return buffer.getvalue()
