from __future__ import annotations

import json
import os
import re
from copy import deepcopy
from typing import Any
from urllib import error, request



def chunk_text_keep_spaces(text: str, max_chars: int = 80) -> list[str]:
    """Teilt Text in Stücke <= max_chars an Wortgrenzen. Leerzeichen bleiben am
    Stückende erhalten: "".join(Stücke) == text (Empfänger hängen direkt an)."""
    text = str(text)
    if len(text) <= max_chars:
        return [text]
    pieces: list[str] = []
    current = ""
    for token in re.findall(r"\s*\S+\s*|\s+", text):
        if current and len(current) + len(token) > max_chars:
            pieces.append(current)
            current = token
        else:
            current += token
    if current:
        pieces.append(current)
    return pieces or [text]

class MockLLMClient:
    """Kein Sprachmodell da: feste Antworten aus no_llm.py. Früher wiederholte sie den Satz („Klar. Ruf meine Mutter an“)."""

    def generate(self, payload: dict[str, Any]) -> dict[str, Any]:
        from app.brain import no_llm
        reply = no_llm.reply(payload["message"], payload.get("person_name")) if payload["message"].strip() else "Ich bin bereit."
        return {"reply": reply, "provider": "mock", "used_fallback": True}

    def stream_generate(self, payload: dict[str, Any]) -> Any:
        result = self.generate(payload)
        yield result["reply"]


def _llm_ok() -> None:
    """Schließt einen offenen Sprachmodell-Ausfall im Ausfall-Protokoll."""
    try:
        from app.services import last_good
        last_good.mark_ok("llm")
    except Exception:
        pass


def _llm_failed(client: "ExternalLLMClient") -> None:
    """Primär- und Fallback-Modell nicht erreichbar → Ausfall protokollieren
    (Beginn/Ende/Dauer/Ziel wie bei Wetter & Co., app/services/last_good.py)."""
    try:
        from urllib.parse import urlparse
        from app.services import last_good
        if not client.is_configured():
            return  # kein Sprachmodell eingerichtet → kein Ausfall
        host = urlparse(client.api_url or "").hostname or (client.api_url or "?")
        last_good.mark_failed("llm", f"Sprachmodell ({client.model or '?'})", host, require_history=False)
    except Exception:
        pass


# (api_url, model) → funktionierender reasoning_effort ("" = Feld weglassen)
_REASONING_LEARNED: dict[tuple[str, str], str] = {}


class RateLimitError(RuntimeError):
    """Wird ausgelöst wenn der LLM-Provider einen 429 zurückgibt."""


_limited: dict[tuple[str, str], float] = {}     # (Adresse, Modell) → gesperrt bis (monotonic)
_WAIT = re.compile(r"try again in\s+(?:(\d+)h)?(?:(\d+)m(?!s))?(?:([\d.]+)s)?")
MAX_WAIT_S = 900.0
# Kostenlos sind bei Groq 100 Anfragen pro Tag JE MODELL (Stand 23.12.2026). Ist das Hauptmodell
# aufgebraucht, hilft das größere der beiden offenen Modelle besser weiter als das kleine.
GROQ_FALLBACKS = ("openai/gpt-oss-120b", "openai/gpt-oss-20b")


def _note_limit(url: str | None, model: str | None, headers: Any, body: str) -> None:
    """Merkt sich, wie lange der Anbieter um Geduld bittet, statt bei jedem Satz neu anzuklopfen."""
    import time
    wait = 0.0
    try:
        wait = float(headers.get("retry-after") or 0)
    except (AttributeError, TypeError, ValueError):
        pass
    if not wait and (m := _WAIT.search(body or "")):
        h, mi, s = m.groups()
        wait = int(h or 0) * 3600 + int(mi or 0) * 60 + float(s or 0)
    if wait > 0:
        _limited[(url or "", model or "")] = time.monotonic() + min(wait, MAX_WAIT_S)


def _check_limit(client: Any) -> None:
    """Wirft, solange der Anbieter für dieses Modell um Geduld gebeten hat."""
    import time
    left = _limited.get((getattr(client, "api_url", "") or "", getattr(client, "model", "") or ""), 0.0) - time.monotonic()
    if left > 0:
        raise RateLimitError(f"Limit erreicht, nächster Versuch in {round(left)} s")


class ExternalLLMClient:
    local = False   # Modell auf dem Gerät (siehe local_llm.py)
    home = False    # Modell auf dem eigenen PC (siehe home_llm.py)

    def __init__(self, model_override: str | None = None, config: dict[str, Any] | None = None,
                 local: bool = False, home: bool = False) -> None:
        # config: eigene Konfiguration statt der Haupt-KI (z. B. zweiter Anbieter)
        # local: Modell auf dem Gerät — zählt nicht in die Nutzung/Kosten des externen Modells
        self.local = local
        self.home = home
        db = config if config is not None else self._load_db_config()
        _env = config is None
        self.api_url     = db.get("api_url")  or (os.getenv("LLM_API_URL") if _env else None)
        self.api_key     = db.get("api_key")  or (os.getenv("LLM_API_KEY") if _env else None)
        self.model       = model_override or db.get("model") or os.getenv("LLM_MODEL", "").strip()
        self.provider    = "openai_compat"
        self.temperature = self._temperature_from_personality() or (
            float(db["temperature"]) if db.get("temperature") is not None
            else self._read_float_env("LLM_TEMPERATURE", 0.4)
        )
        self.max_tokens = int(db["max_tokens"]) if db.get("max_tokens") is not None else self._read_int_env("LLM_MAX_TOKENS", 320)

    @staticmethod
    def _temperature_from_personality() -> float | None:
        try:
            from app.database.db import get_connection, read_state
            with get_connection() as conn:
                p = read_state(conn, "personality", {}) or {}
            humor         = float(p.get("humor",         0.5))
            curiosity     = float(p.get("curiosity",     0.5))
            talkativeness = float(p.get("talkativeness", 0.5))
            temp = round(0.20 + humor * 0.25 + curiosity * 0.20 + talkativeness * 0.10, 3)
            return max(0.1, min(1.5, temp))
        except Exception:
            return None

    @staticmethod
    def _load_db_config() -> dict[str, Any]:
        try:
            from app.database.db import get_connection, read_state
            with get_connection() as conn:
                cfg = read_state(conn, "llm_config", {}) or {}
            return cfg if isinstance(cfg, dict) else {}
        except Exception:
            return {}

    def is_configured(self) -> bool:
        return bool(self.api_url)

    def generate(self, payload: dict[str, Any], timeout_seconds: int = 15) -> dict[str, Any]:
        if not self.api_url:
            raise RuntimeError("LLM_API_URL is not configured")

        body = self._build_request_body(payload)
        try:
            body = self._post_json(body, timeout_seconds=timeout_seconds)
        except (error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"LLM request failed: {exc}") from exc

        reply = self._extract_reply(body)
        tool_calls = self._extract_tool_calls(body)
        if tool_calls:
            return {"reply": str(reply or ""), "tool_calls": tool_calls,
                    "provider": "external", "used_fallback": False}
        if not reply:
            raise RuntimeError("LLM response did not contain reply text")

        return {"reply": str(reply), "provider": "external", "used_fallback": False}

    def stream_generate(self, payload: dict[str, Any], timeout_seconds: int = 15) -> Any:
        if not self.api_url:
            raise RuntimeError("LLM_API_URL is not configured")

        emitted_fragment = False
        try:
            body = self._build_request_body(payload, stream=True)
            pending: dict[int, dict[str, Any]] = {}
            response = self._open_request(body, timeout_seconds=timeout_seconds)
            usage: dict[str, Any] = {}
            with response:
                self._save_rate_limit_headers(response.headers)
                for raw_line in response:
                    line = raw_line.decode("utf-8").strip()
                    if not line or not line.startswith("data: "):
                        continue
                    data = line[6:]
                    if data == "[DONE]":
                        break
                    chunk = json.loads(data)
                    usage = chunk.get("usage") or (chunk.get("x_groq") or {}).get("usage") or usage
                    self._collect_tool_call_deltas(chunk, pending)
                    fragment = self._extract_stream_fragment(chunk)
                    if fragment:
                        emitted_fragment = True
                        yield fragment
            self._record_usage(body, usage)
            if pending:
                from app.brain.tools import ToolCalls
                yield ToolCalls(pending[i] for i in sorted(pending))
                return
            if not emitted_fragment:
                yield from self._stream_via_nonstream_fallback(payload, timeout_seconds)
        except (error.URLError, TimeoutError, json.JSONDecodeError, RuntimeError) as exc:
            if isinstance(exc, RateLimitError):
                # Limit erreicht: derselbe Versuch ohne Streaming würde nur eine
                # weitere Anfrage verbrauchen und ebenfalls abgelehnt.
                raise RuntimeError(f"LLM stream request failed: {exc}") from exc
            if emitted_fragment:
                # Teile wurden schon ausgegeben (gesprochen) — nicht neu anfordern,
                # sonst käme die ganze Antwort ein zweites Mal.
                return
            try:
                yield from self._stream_via_nonstream_fallback(payload, timeout_seconds)
            except Exception:
                raise RuntimeError(f"LLM stream request failed: {exc}") from exc

    def _build_request_body(self, payload: dict[str, Any], stream: bool = False) -> dict[str, Any]:
        max_tokens = payload.get("llm_max_tokens", self.max_tokens)
        if self.provider == "openai_compat":
            api_url = (self.api_url or "").lower()
            # LM Studio auf dem eigenen PC kennt reasoning_effort=none, ignoriert aber
            # enable_thinking — dort ginge sonst das ganze Budget ins Nachdenken.
            is_local = not self.home and ("localhost" in api_url or "127.0.0.1" in api_url or "lmstudio" in api_url)
            body: dict[str, Any] = {
                "model": self.model or "local-model",
                "messages": payload["messages"],
                "temperature": payload.get("temperature", self.temperature),
                "max_completion_tokens": max_tokens,
                "max_tokens": max_tokens,
            }
            if "generativelanguage.googleapis.com" in api_url:
                # Gemini lehnt beide Felder zusammen ab (400).
                body.pop("max_completion_tokens", None)
            if is_local:
                # Qwen3 Thinking-Modus deaktivieren — lokale Server (LM Studio/vLLM)
                # verstehen dieses Feld, llama.cpp liest chat_template_kwargs.
                body["enable_thinking"] = False
                body["chat_template_kwargs"] = {"enable_thinking": False}
                if self.local:
                    # sehr kleine Modelle neigen zu Wiederholungsschleifen
                    body["repeat_penalty"] = 1.15
                    body["presence_penalty"] = 0.5
            else:
                # Externe OpenAI-kompatible Provider (z.B. Groq) kennen enable_thinking
                # nicht — dort läuft die Denkkette sonst ungefiltert in "content" statt
                # in einem separaten Feld zu landen. reasoning_format=hidden würde die
                # Denkkette zwar verstecken, aber weiterhin berechnen — das frisst bei
                # knappem max_tokens-Budget den gesamten Rahmen und liefert leere
                # Antworten. reasoning_effort=none (Groq, u.a. Qwen-3.6-Reihe) schaltet
                # das Nachdenken stattdessen komplett ab.
                # gpt-oss (Fallback-Modell) kennt kein "none" → 400 bei JEDER
                # Anfrage; dort das kleinste erlaubte Maß.
                body["reasoning_effort"] = "low" if "gpt-oss" in (self.model or "").lower() else "none"
                learned = _REASONING_LEARNED.get((api_url, self.model or ""))
                if learned is not None:
                    if learned == "":
                        body.pop("reasoning_effort", None)
                    else:
                        body["reasoning_effort"] = learned
            if payload.get("tools"):
                body["tools"] = payload["tools"]
                body["tool_choice"] = payload.get("tool_choice") or "auto"
            if stream:
                body["stream"] = True
            return body
        return payload

    def _request_headers(self) -> dict[str, str]:
        return {
            "Content-Type": "application/json",
            "User-Agent": "Mozilla/5.0",
            **({"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}),
        }

    def _stream_via_nonstream_fallback(self, payload: dict[str, Any], timeout_seconds: int) -> Any:
        fallback_body = self._build_request_body(payload, stream=False)
        fallback = self._post_json(fallback_body, timeout_seconds=timeout_seconds)
        reply = self._extract_reply(fallback)
        tool_calls = self._extract_tool_calls(fallback)
        if reply:
            for piece in self._chunk_text(str(reply)):
                yield piece
        if tool_calls:
            from app.brain.tools import ToolCalls
            yield ToolCalls(tool_calls)

    def _post_json(self, body: dict[str, Any], timeout_seconds: int) -> dict[str, Any]:
        with self._open_request(body, timeout_seconds=timeout_seconds) as response:
            data = json.loads(response.read().decode("utf-8"))
            self._save_rate_limit_headers(response.headers)
            self._record_usage(body, data.get("usage") if isinstance(data, dict) else None)
            return data

    @staticmethod
    def _usage_kind(body: dict[str, Any]) -> str:
        return "gespraech" if body.get("tools") else "sonstiges"

    def _record_usage(self, body: dict[str, Any], usage: Any) -> None:
        if self.local or self.home:
            return
        from app.brain import llm_usage
        usage = usage if isinstance(usage, dict) else {}
        prompt = usage.get("prompt_tokens") or llm_usage.estimate_tokens(body.get("messages"))
        cached = (usage.get("prompt_tokens_details") or {}).get("cached_tokens") or 0
        llm_usage.record(self._usage_kind(body), int(prompt or 0), int(usage.get("completion_tokens") or 0),
                         cached_tokens=int(cached or 0))

    @staticmethod
    def _save_rate_limit_headers(headers: Any) -> None:
        try:
            from app.database.db import get_connection, write_state
            remaining = headers.get("x-ratelimit-remaining-requests")
            limit      = headers.get("x-ratelimit-limit-requests")
            reset_req  = headers.get("x-ratelimit-reset-requests")
            rem_tokens = headers.get("x-ratelimit-remaining-tokens")
            lim_tokens = headers.get("x-ratelimit-limit-tokens")
            if remaining is None:
                return
            from datetime import datetime, timezone
            payload = {
                "remaining_requests": int(remaining) if remaining else None,
                "limit_requests":     int(limit)     if limit     else None,
                "reset_requests":     reset_req,
                "remaining_tokens":   int(rem_tokens) if rem_tokens else None,
                "limit_tokens":       int(lim_tokens) if lim_tokens else None,
                "updated_at":         datetime.now(timezone.utc).isoformat(),
            }
            with get_connection() as conn:
                write_state(conn, "llm_rate_limit", payload)
        except Exception:
            pass

    def _open_request(self, body: dict[str, Any], timeout_seconds: int):
        req = request.Request(
            self.api_url,
            data=json.dumps({k: v for k, v in body.items() if not k.startswith("_")}).encode("utf-8"),
            headers=self._request_headers(),
            method="POST",
        )
        try:
            return request.urlopen(req, timeout=timeout_seconds)
        except error.HTTPError as exc:
            try:
                error_body = exc.read().decode("utf-8")
            except Exception:
                error_body = ""
            if exc.code == 429:
                from app.brain import llm_usage
                llm_usage.record(self._usage_kind(body), rate_limited=True)
                _note_limit(self.api_url, self.model, exc.headers, error_body)
                raise RateLimitError(f"Rate limit erreicht (429): {error_body[:200]}") from exc
            if exc.code == 400 and "max_completion_tokens" in error_body and "max_tokens" in body \
                    and "max_completion_tokens" in body:
                retry = {k: v for k, v in body.items() if k != "max_completion_tokens"}
                return self._open_request(retry, timeout_seconds=timeout_seconds)
            if exc.code == 400 and "reasoning_effort" in body and not body.get("_reasoning_retry") \
                    and ("reasoning" in error_body.lower() or "thinking" in error_body.lower()
                         or "invalid argument" in error_body.lower()):
                # Anbieter/Modell kennt den Denk-Wert nicht (Gemini: je Modell anders).
                # Leiter durchprobieren und den passenden Wert für dieses Modell merken.
                tried = body["reasoning_effort"]
                ladder = [v for v in ("none", "minimal", "low", "") if v != tried]
                last_exc: Exception = exc
                for value in ladder:
                    retry = {**body, "_reasoning_retry": True}
                    if value:
                        retry["reasoning_effort"] = value
                    else:
                        retry.pop("reasoning_effort", None)
                    try:
                        resp = self._open_request(retry, timeout_seconds=timeout_seconds)
                    except error.HTTPError as exc2:
                        last_exc = exc2
                        if exc2.code != 400:
                            raise
                        continue
                    _REASONING_LEARNED[((self.api_url or "").lower(), self.model or "")] = value
                    return resp
                raise last_exc
            if "tool_use_failed" in error_body and body.get("tools") and not body.get("_retried"):
                # Modell hat einen Werkzeugaufruf verpfuscht (Groq prüft das Schema) —
                # einmal neu würfeln lassen, bevor aufs Fallback-Modell gewechselt wird.
                retry = {**body, "_retried": True}
                return self._open_request(retry, timeout_seconds=timeout_seconds)
            if "tool_use_failed" in error_body and not body.get("tools") and not body.get("_retried"):
                # Folgerunde ohne Werkzeuge (nach dem Nachschlagen), das Modell
                # ruft trotzdem eins auf → Groq: "Tool choice is none, but model
                # called a tool" (Dez. 2026, gpt-oss). Einmal mit klarer Ansage.
                retry = {**body, "_retried": True, "messages": [*body.get("messages", []), {
                    "role": "system",
                    "content": "Werkzeuge stehen jetzt nicht zur Verfügung. Antworte direkt "
                               "mit den Daten aus dem Verlauf, ohne Werkzeugaufruf.",
                }]}
                return self._open_request(retry, timeout_seconds=timeout_seconds)
            if self._supports_only_user_and_assistant(error_body):
                fallback_body = self._merge_system_into_first_user(body)
                fallback_req = request.Request(
                    self.api_url,
                    data=json.dumps(fallback_body).encode("utf-8"),
                    headers=self._request_headers(),
                    method="POST",
                )
                return request.urlopen(fallback_req, timeout=timeout_seconds)
            raise error.HTTPError(
                exc.url, exc.code,
                f"{exc.reason} — {error_body[:300]}" if error_body else exc.reason,
                exc.headers, None,
            )

    def _supports_only_user_and_assistant(self, error_body: str) -> bool:
        return 'Only user and assistant roles are supported' in error_body

    def _merge_system_into_first_user(self, body: dict[str, Any]) -> dict[str, Any]:
        if self.provider != "openai_compat":
            return body

        messages = deepcopy(body.get("messages") or [])
        if not messages:
            return body

        system_parts = [msg.get("content", "").strip() for msg in messages if msg.get("role") == "system"]
        conversation = [msg for msg in messages if msg.get("role") != "system"]
        if not system_parts or not conversation:
            return body

        merged = "\n\n".join(part for part in system_parts if part).strip()
        first = conversation[0]
        if first.get("role") != "user":
            return body

        first_content = first.get("content", "").strip()
        first["content"] = f"System-Anweisungen für diese Unterhaltung:\n{merged}\n\nNutzeranfrage:\n{first_content}".strip()

        fallback_body = deepcopy(body)
        fallback_body["messages"] = conversation
        return fallback_body

    @staticmethod
    def _chunk_text(text: str, max_chars: int = 80) -> list[str]:
        return chunk_text_keep_spaces(text, max_chars)

    def _extract_reply(self, body: dict[str, Any]) -> str | None:
        if self.provider == "openai_compat":
            choices = body.get("choices") or []
            if choices:
                message = choices[0].get("message") or {}
                content = message.get("content")
                if isinstance(content, str):
                    return content
                if isinstance(content, list):
                    parts = [item.get("text", "") for item in content if isinstance(item, dict)]
                    return "".join(parts).strip() or None
                text = choices[0].get("text")
                if isinstance(text, str):
                    return text
        return body.get("reply") or body.get("message") or body.get("text")

    @staticmethod
    def _extract_tool_calls(body: dict[str, Any]) -> list[dict[str, Any]]:
        choices = body.get("choices") or []
        if not choices:
            return []
        calls = (choices[0].get("message") or {}).get("tool_calls") or []
        return [c for c in calls if isinstance(c, dict) and (c.get("function") or {}).get("name")]

    @staticmethod
    def _collect_tool_call_deltas(chunk: dict[str, Any], pending: dict[int, dict[str, Any]]) -> None:
        """Werkzeugaufrufe kommen im Stream in Stücken (Name, dann Argumente
        portionsweise) — hier je Index zusammensetzen."""
        for choice in chunk.get("choices") or []:
            for d in (choice.get("delta") or {}).get("tool_calls") or []:
                idx = int(d.get("index") or 0)
                cur = pending.setdefault(idx, {"id": "", "type": "function",
                                               "function": {"name": "", "arguments": ""}})
                if d.get("id"):
                    cur["id"] = d["id"]
                fn = d.get("function") or {}
                if fn.get("name"):
                    cur["function"]["name"] += fn["name"]
                if fn.get("arguments"):
                    args = fn["arguments"]
                    cur["function"]["arguments"] += args if isinstance(args, str) else json.dumps(args)

    def _extract_stream_fragment(self, body: dict[str, Any]) -> str | None:
        if self.provider == "openai_compat":
            choices = body.get("choices") or []
            if not choices:
                return None
            delta = choices[0].get("delta") or {}
            content = delta.get("content")
            if isinstance(content, str):
                return content
            if isinstance(content, list):
                parts = [item.get("text", "") for item in content if isinstance(item, dict)]
                text = "".join(parts).strip()
                return text or None
        return None

    @staticmethod
    def _read_float_env(name: str, default: float) -> float:
        value = os.getenv(name)
        if not value:
            return default
        try:
            return float(value)
        except ValueError:
            return default

    @staticmethod
    def _read_int_env(name: str, default: int) -> int:
        value = os.getenv(name)
        if not value:
            return default
        try:
            return int(value)
        except ValueError:
            return default


SECONDARY_STATE_KEY = "llm_secondary"


def load_secondary_config() -> dict[str, Any]:
    try:
        from app.database.db import get_connection, read_state
        with get_connection() as conn:
            cfg = read_state(conn, SECONDARY_STATE_KEY, {}) or {}
        return cfg if isinstance(cfg, dict) else {}
    except Exception:
        return {}


def secondary_client(require_fallback: bool = False) -> "ExternalLLMClient | None":
    """Zweiter KI-Anbieter (Test/Rückfall). None, wenn nicht vollständig eingerichtet
    oder — mit require_fallback — nicht als Rückfall freigegeben."""
    cfg = load_secondary_config()
    if not (cfg.get("api_url") and cfg.get("model")):
        return None
    if require_fallback and not cfg.get("use_as_fallback"):
        return None
    try:
        from app.database.db import get_connection, read_state
        with get_connection() as conn:
            main = read_state(conn, "llm_config", {}) or {}
    except Exception:
        main = {}
    prov = cfg.get("api_provider") or ""
    keys = dict(main.get("api_keys") or {})
    if main.get("api_key") and main.get("api_provider") and main["api_provider"] not in keys:
        keys[main["api_provider"]] = main["api_key"]
    key = cfg.get("api_key") or keys.get(prov, "")
    if not (cfg.get("api_url") and key and cfg.get("model")):
        return None
    if require_fallback and not cfg.get("use_as_fallback"):
        return None
    merged = {**cfg, "api_key": key}
    for k in ("max_tokens", "temperature"):
        if merged.get(k) is None and main.get(k) is not None:
            merged[k] = main[k]
    return ExternalLLMClient(config=merged)


class LLMRouter:
    def __init__(self) -> None:
        self.mock = MockLLMClient()

    @staticmethod
    def _fallback_model() -> str | None:
        try:
            from app.database.db import get_connection, read_state
            with get_connection() as conn:
                cfg = read_state(conn, "llm_config", {}) or {}
            return cfg.get("fallback_model") or None
        except Exception:
            return None

    def _fallback_models(self, external: "ExternalLLMClient") -> list[str]:
        """Ersatzmodelle beim selben Anbieter, das beste zuerst."""
        own = self._fallback_model()
        groq = list(GROQ_FALLBACKS) if "groq.com" in (getattr(external, "api_url", "") or "").lower() else []
        models = groq if own in groq else [own, *groq]
        return [m for m in dict.fromkeys(models) if m and m != external.model]

    @staticmethod
    def _log_issue(message: str, error: bool = False) -> None:
        try:
            from app.audit.service import AuditService
            audit = AuditService()
            if error:
                audit.log_error(source="llm.fallback", message=message)
            else:
                audit.log_warn(source="llm.fallback", message=message)
        except Exception:
            pass

    LOCAL_UNAVAILABLE_REPLY = ("Mein Sprachmodell hier auf dem Gerät antwortet gerade nicht. "
                               "Frag mich bitte gleich noch einmal.")

    def _local_failed(self, exc: Exception) -> None:
        from app.brain import local_llm
        self._log_issue(f"Lokales Sprachmodell nicht erreichbar: {type(exc).__name__}: {exc}"
                        + ("" if local_llm.local_only() else " — externes Sprachmodell übernimmt"))

    def generate(self, payload: dict[str, Any], timeout_seconds: int = 15) -> dict[str, Any]:
        from app.brain import compact_prompt, home_llm, local_llm
        local = local_llm.client() if local_llm.use_for(payload) else None
        if local is not None:
            try:
                result = local.generate(local_llm.without_tools(payload),
                                        timeout_seconds=max(timeout_seconds, local_llm.TIMEOUT_SECONDS))
                return {**result, "reply": local_llm.strip_emoji(str(result.get("reply") or "")).strip(),
                        "provider": "local"}
            except RuntimeError as exc:
                self._local_failed(exc)
                if local_llm.local_only():
                    if "message" not in payload:
                        raise RuntimeError("Lokales Sprachmodell nicht erreichbar") from exc
                    return {"reply": self.LOCAL_UNAVAILABLE_REPLY, "provider": "unavailable", "used_fallback": True}
        original, payload = payload, compact_prompt.adapt(payload)     # ein Prompt für alle großen Modelle
        home = home_llm.client()
        if home is not None:
            try:
                result = home.generate(home_llm.calm(payload), timeout_seconds=max(timeout_seconds, home_llm.TIMEOUT_SECONDS))
                if str(result.get("reply") or "").strip() or result.get("tool_calls"):
                    return {**result, "provider": "home"}
            except RuntimeError as exc:
                home_llm.failed()
                self._log_issue(f"Eigener PC ({home.model}) nicht erreichbar, extern übernimmt: {type(exc).__name__}: {exc}")
        if result := self._shared_generate("zuerst", payload, timeout_seconds):
            return result
        external = ExternalLLMClient()
        if external.is_configured():
            try:
                _check_limit(external)
                result = external.generate(payload, timeout_seconds=timeout_seconds)
                _llm_ok()
                return result
            except RuntimeError as exc:
                # RateLimitError ist eine RuntimeError-Unterklasse — ein
                # einziger except-Zweig deckt damit 429 UND Timeouts/
                # Verbindungsfehler ab. Vorher wurde bei einem reinen Timeout
                # (kein 429) nie das Fallback-Modell versucht, sondern sofort
                # der Mock zurückgegeben.
                self._log_issue(f"Primäres LLM ({external.model}) nicht erreichbar: {type(exc).__name__}: {exc}")
                for fb in self._fallback_models(external):
                    try:
                        fb_client = ExternalLLMClient(model_override=fb)
                        _check_limit(fb_client)
                        result = fb_client.generate(payload, timeout_seconds=timeout_seconds)
                        self._log_issue(f"Fallback-Modell ({fb}) verwendet, primäres Modell war nicht erreichbar")
                        _llm_ok()
                        return result
                    except RuntimeError as fb_exc:
                        self._log_issue(
                            f"Fallback-Modell ({fb}) ebenfalls nicht erreichbar: {type(fb_exc).__name__}: {fb_exc}",
                            error=True,
                        )
                sec = secondary_client(require_fallback=True)
                if sec is not None:
                    try:
                        result = sec.generate(payload, timeout_seconds=timeout_seconds)
                        self._log_issue(f"Zweiter KI-Anbieter ({sec.model}) verwendet, Haupt-KI war nicht erreichbar")
                        _llm_ok()
                        return result
                    except RuntimeError as sec_exc:
                        self._log_issue(
                            f"Zweiter KI-Anbieter ({sec.model}) ebenfalls nicht erreichbar: {type(sec_exc).__name__}: {sec_exc}",
                            error=True,
                        )
        if result := self._shared_generate("ersatz", payload, timeout_seconds):
            return result
        backup = local_llm.fallback_client(original)
        if backup is not None:
            try:
                result = backup.generate(local_llm.without_tools(original),
                                         timeout_seconds=local_llm.FALLBACK_TIMEOUT_SECONDS)
                reply = local_llm.strip_emoji(str(result.get("reply") or "")).strip()
                if reply:
                    self._log_issue("Lokales Sprachmodell als Ersatz verwendet, extern war nichts erreichbar")
                    _llm_failed(external)
                    return {**result, "reply": reply, "provider": "local"}
            except RuntimeError as exc:
                self._log_issue(f"Lokales Sprachmodell (Ersatz) nicht erreichbar: {type(exc).__name__}: {exc}")
        self._log_issue("Kein LLM erreichbar — Mock-Antwort wird verwendet", error=True)
        _llm_failed(external)
        if external.is_configured():
            return self._unavailable(payload)
        return self.mock.generate(payload)

    def _shared_generate(self, when: str, payload: dict[str, Any], timeout_seconds: int) -> dict[str, Any] | None:
        """Dienst des Sync-Servers (shared_llm.py). None = aus oder gerade nicht verfügbar."""
        from app.brain import home_llm, shared_llm
        client = shared_llm.client(when)
        if client is None:
            return None
        try:
            result = client.generate(home_llm.calm(payload), timeout_seconds=max(timeout_seconds, shared_llm.TIMEOUT_SECONDS))
            if str(result.get("reply") or "").strip() or result.get("tool_calls"):
                return {**result, "provider": "shared"}
        except RuntimeError as exc:
            self._shared_failed(exc)
        return None

    def _shared_stream(self, when: str, payload: dict[str, Any]) -> Any:
        from app.brain import home_llm, shared_llm
        client = shared_llm.client(when)
        if client is None:
            return None
        try:
            return self._prime(client.stream_generate(home_llm.calm(payload), timeout_seconds=shared_llm.TIMEOUT_SECONDS))
        except (StopIteration, RuntimeError) as exc:
            self._shared_failed(exc)
        return None

    def _shared_failed(self, exc: Exception) -> None:
        import time
        from app.brain import shared_llm
        if time.monotonic() >= shared_llm._pause["until"]:
            shared_llm.failed("gerade nicht verfügbar")
        self._log_issue(f"Geteiltes Sprachmodell {shared_llm._pause['reason']}: {type(exc).__name__}")

    UNAVAILABLE_REPLY = ("Ich komme gerade nicht an mein Sprachmodell heran – vermutlich ist das "
                         "Kontingent kurz erschöpft. Frag mich bitte gleich noch einmal.")

    @classmethod
    def _unavailable(cls, payload: dict[str, Any]) -> dict[str, Any]:
        """Sprachmodell eingerichtet, aber weder Haupt- noch Ersatzmodell
        erreichbar (z. B. Groq-Limit 429). Früher kam dann die Mock-Antwort,
        die den Satz nur nachplappert („Klar. Brauche ich morgen …?“).

        Im Gespräch (Payload mit ``message``) jetzt eine ehrliche Antwort. Für
        andere Aufrufer (Meldungstexte, Begrüßung …) wie bisher ein Fehler —
        die haben eigene feste Rückfalltexte."""
        if "message" not in payload:
            raise RuntimeError("Kein Sprachmodell erreichbar")
        from app.brain import no_llm
        if len(str(payload["message"]).split()) <= 8 and (said := no_llm.smalltalk(str(payload["message"]), payload.get("person_name"))):
            return {"reply": said, "provider": "unavailable", "used_fallback": True}      # „Guten Morgen“ braucht kein Sprachmodell
        return {"reply": cls.UNAVAILABLE_REPLY, "provider": "unavailable", "used_fallback": True}

    @staticmethod
    def _prime(fragments: Any) -> Any:
        """Zieht das erste Fragment aus dem Stream-Generator.

        stream_generate() auf ExternalLLMClient ist selbst eine Generator-
        Funktion — der reine Aufruf führt keinen Code aus und kann daher nie
        eine Verbindungs-/Timeout-Exception auslösen. Ohne dieses Anstupsen
        bliebe ein Fehler unbemerkt, bis der Aufrufer (robot_core.py) viel
        später selbst zu iterieren beginnt — zu spät, um hier noch aufs
        Fallback-Modell umzuschalten.
        """
        from itertools import chain
        first = next(fragments)
        return chain([first], fragments)

    def stream_generate(self, payload: dict[str, Any], timeout_seconds: int = 15) -> tuple[str, Any, bool]:
        from app.brain import compact_prompt, home_llm, local_llm
        local = local_llm.client() if local_llm.use_for(payload) else None
        if local is not None:
            try:
                primed = self._prime(local.stream_generate(
                    local_llm.without_tools(payload),
                    timeout_seconds=max(timeout_seconds, local_llm.TIMEOUT_SECONDS)))
                return "local", local_llm.clean_stream(primed), False
            except StopIteration:
                return "local", iter(()), False
            except RuntimeError as exc:
                self._local_failed(exc)
                if local_llm.local_only():
                    return "unavailable", iter([self.LOCAL_UNAVAILABLE_REPLY]), True
        original, payload = payload, compact_prompt.adapt(payload)     # ein Prompt für alle großen Modelle
        home = home_llm.client()
        if home is not None:
            try:
                import time
                started = time.monotonic()
                primed = self._prime(home.stream_generate(
                    home_llm.calm(payload), timeout_seconds=max(timeout_seconds, home_llm.TIMEOUT_SECONDS)))
                home_llm.note_speed(time.monotonic() - started)
                return "home", primed, False
            except (StopIteration, RuntimeError) as exc:
                home_llm.failed()
                self._log_issue(f"Eigener PC ({home.model}) nicht erreichbar, extern übernimmt: {type(exc).__name__}: {exc}")
        if (primed := self._shared_stream("zuerst", payload)) is not None:
            return "shared", primed, False
        external = ExternalLLMClient()
        if external.is_configured():
            try:
                _check_limit(external)
                primed = self._prime(external.stream_generate(payload, timeout_seconds=timeout_seconds))
                _llm_ok()
                return "external", primed, False
            except StopIteration:
                return "external", iter(()), False
            except RuntimeError as exc:
                self._log_issue(f"Primäres LLM ({external.model}) nicht erreichbar: {type(exc).__name__}: {exc}")
                for fb in self._fallback_models(external):
                    fb_client = ExternalLLMClient(model_override=fb)
                    try:
                        _check_limit(fb_client)
                        primed = self._prime(fb_client.stream_generate(payload, timeout_seconds=timeout_seconds))
                        self._log_issue(f"Fallback-Modell ({fb}) verwendet, primäres Modell war nicht erreichbar")
                        _llm_ok()
                        return "external_fallback", primed, False
                    except StopIteration:
                        self._log_issue(f"Fallback-Modell ({fb}) verwendet, primäres Modell war nicht erreichbar")
                        return "external_fallback", iter(()), False
                    except RuntimeError as fb_exc:
                        self._log_issue(
                            f"Fallback-Modell ({fb}) ebenfalls nicht erreichbar: {type(fb_exc).__name__}: {fb_exc}",
                            error=True,
                        )
                sec = secondary_client(require_fallback=True)
                if sec is not None:
                    try:
                        primed = self._prime(sec.stream_generate(payload, timeout_seconds=timeout_seconds))
                        self._log_issue(f"Zweiter KI-Anbieter ({sec.model}) verwendet, Haupt-KI war nicht erreichbar")
                        _llm_ok()
                        return "external_secondary", primed, False
                    except StopIteration:
                        return "external_secondary", iter(()), False
                    except RuntimeError as sec_exc:
                        self._log_issue(
                            f"Zweiter KI-Anbieter ({sec.model}) ebenfalls nicht erreichbar: {type(sec_exc).__name__}: {sec_exc}",
                            error=True,
                        )
        if (primed := self._shared_stream("ersatz", payload)) is not None:
            return "shared", primed, False
        backup = local_llm.fallback_client(original)
        if backup is not None:
            try:
                primed = self._prime(backup.stream_generate(
                    local_llm.without_tools(original), timeout_seconds=local_llm.FALLBACK_TIMEOUT_SECONDS))
                self._log_issue("Lokales Sprachmodell als Ersatz verwendet, extern war nichts erreichbar")
                _llm_failed(external)
                return "local", local_llm.clean_stream(primed), False
            except (StopIteration, RuntimeError) as exc:
                self._log_issue(f"Lokales Sprachmodell (Ersatz) nicht erreichbar: {type(exc).__name__}: {exc}")
        self._log_issue("Kein LLM erreichbar — Mock-Antwort wird verwendet", error=True)
        _llm_failed(external)
        if external.is_configured():
            reply = self._unavailable(payload)["reply"]
            return "unavailable", iter([reply]), True
        return "mock", self.mock.stream_generate(payload), True
