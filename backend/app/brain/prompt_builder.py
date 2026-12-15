from __future__ import annotations

from typing import Any


class PromptBuilder:
    def build_chat_payload(
        self,
        *,
        message: str,
        person_name: str | None,
        personality: dict[str, Any],
        approved_memories: list[str],
        recent_messages: list[dict[str, str]],
        runtime_facts: dict[str, Any],
        response_style: str,
        explain_only_on_request: bool,
        person_preference_lines: list[str] | None = None,
        search_context: str | None = None,
        notes_lines: list[str] | None = None,
        session_memory: str | None = None,
        person_gender_line: str = "",
        situation: str | None = None,
        has_tools: bool = False,
    ) -> dict[str, Any]:
        context = self._build_context(
            person_name=person_name,
            personality=personality,
            approved_memories=approved_memories,
            recent_messages=recent_messages,
            runtime_facts=runtime_facts,
            response_style=response_style,
            explain_only_on_request=explain_only_on_request,
            person_preference_lines=person_preference_lines or [],
            search_context=search_context,
            notes_lines=notes_lines or [],
            session_memory=session_memory,
            person_gender_line=person_gender_line,
            situation=situation,
            has_tools=has_tools,
        )
        system_prompt = self._build_system_prompt(context=context)

        # Suchergebnis direkt in die User-Message injizieren — höchste LLM-Aufmerksamkeit
        if search_context:
            user_content = (
                f"[Aktuelles Recherche-Ergebnis — verwende ausschließlich diese Information "
                f"für dieses Thema, dein Trainingswissen kann veraltet sein]:\n"
                f"{search_context}\n\n"
                f"Meine Frage: {message}"
            )
        else:
            user_content = message

        # Bei Mathe-Anfragen Sprachpflicht in die User-Message injizieren (Qwen antwortet sonst auf Chinesisch)
        import re as _re
        if _re.search(
            r"\d+\s*[+\-*/^×÷]\s*\d+|wieviel|wie viel|rechne|berechne|ergebnis|"
            r"\bmal\b|\bdurch\b|\bplus\b|\bminus\b|wurzel|prozent|potenz|\bist \d|\bsind \d",
            user_content, _re.IGNORECASE
        ):
            user_content = f"Antworte auf Deutsch: {user_content}"

        return {
            "system_prompt": system_prompt,
            "messages": [
                {"role": "system", "content": system_prompt},
                *recent_messages,
                {"role": "user", "content": user_content},
            ],
            "context": context,
            "message": message,
            "person_name": person_name,
            "personality": personality,
            "approved_memories": approved_memories,
            "response_style": response_style,
            "explain_only_on_request": explain_only_on_request,
            "person_preference_lines": person_preference_lines or [],
        }

    @staticmethod
    def _build_context(
        *,
        person_name: str | None,
        personality: dict[str, Any],
        approved_memories: list[str],
        recent_messages: list[dict[str, str]],
        runtime_facts: dict[str, Any],
        response_style: str,
        explain_only_on_request: bool,
        person_preference_lines: list[str],
        search_context: str | None = None,
        notes_lines: list[str] | None = None,
        session_memory: str | None = None,
        person_gender_line: str = "",
        situation: str | None = None,
        has_tools: bool = False,
    ) -> dict[str, Any]:
        return {
            "known_person": person_name or "unbekannt",
            "person_gender_line": person_gender_line,
            "response_style": response_style,
            "explain_rule": (
                "Erkläre nur dann ausführlicher, wenn der Nutzer ausdrücklich danach fragt."
                if explain_only_on_request
                else "Kurze Erklärungen sind erlaubt, wenn sie konkret helfen."
            ),
            "approved_memories": approved_memories or ["Keine freigegebenen Erinnerungen vorhanden."],
            "recent_messages": recent_messages,
            "runtime_facts": runtime_facts,
            "history_strategy": "topic_weighted_recent_context",
            "person_preference_lines": person_preference_lines,
            "search_context": search_context,
            "notes_lines": notes_lines or [],
            "session_memory": session_memory,
            "situation": (situation or "").strip() or None,
            "has_tools": bool(has_tools),
            "personality_lines": [
                f"- friendliness: {personality['friendliness']:.2f}",
                f"- humor: {personality['humor']:.2f}",
                f"- curiosity: {personality['curiosity']:.2f}",
                f"- talkativeness: {personality['talkativeness']:.2f}",
                f"- caution: {personality['caution']:.2f}",
                f"- directness: {personality['directness']:.2f}",
                f"- sarcasm: {personality['sarcasm']:.2f}",
                f"- patience: {personality['patience']:.2f}",
            ],
        }

    @staticmethod
    def _build_system_prompt(*, context: dict[str, Any]) -> str:
        personality_block = "; ".join(line[2:] for line in context["personality_lines"])
        memory_block = " | ".join(context["approved_memories"])
        preference_block = " ".join(context["person_preference_lines"]).strip()
        runtime_block = (
            f"battery={context['runtime_facts']['battery_level']}%, "
            f"display={context['runtime_facts']['display_status']}, "
            f"device={context['runtime_facts']['device_state']}"
        )
        preference_sentence = f"{preference_block} " if preference_block else ""
        search_sentence = (
            f"Aktuelle Recherche: {context['search_context']} "
            if context.get("search_context")
            else ""
        )
        # Nur wenn NOCH KEIN Recherche-Ergebnis vorliegt darf das LLM Unsicherheit
        # signalisieren — sonst würde der zweite (bereits recherchierte) Aufruf
        # erneut "SUCHE:" antworten können (Endlos-Schleife).
        search_marker_instruction = (
            "Wenn du eine Frage NICHT sicher beantworten kannst (Fakten, Daten, Namen, "
            "aktuelle Ereignisse oder Ähnliches, die du nicht genau kennst oder bei denen "
            "dein Wissen veraltet sein könnte), antworte AUSSCHLIESSLICH mit "
            "'SUCHE: <präzise Suchanfrage>' — kein weiterer Text davor oder danach. "
            "Sonst antworte wie gewohnt normal. "
            if not context.get("search_context")
            else ""
        )
        notes = context.get("notes_lines") or []
        notes_sentence = (
            "Gespeicherte Notizen der Person (direkt verwenden wenn gefragt): "
            + " | ".join(notes) + " "
            if notes else ""
        )
        session_memory = context.get("session_memory")
        session_memory_sentence = (
            f"Gesprächsgedächtnis über Sitzungen hinweg (auch nach Neustart verfügbar — "
            f"nutze diese Information für Anschlussfragen und Kontext): {session_memory} "
            if session_memory else ""
        )
        situation = context.get("situation")
        if situation:
            data_sentence = (
                "Unter 'Aktuelle Lage' am Ende stehen Datum, Uhrzeit und aktuelle Daten aus dem Haushalt "
                "(z. B. Wetter, Termine, Müllabfuhr, Hausaufgaben, Fahrzeuge, PV, Timer, Erinnerungen). "
                "Beantworte Fragen dazu direkt aus diesen Daten — nicht nachfragen, nicht anbieten nachzuschlagen. "
                "Rechne relative Angaben (morgen, Samstag, in zwei Stunden) anhand von Datum und Uhrzeit dort aus. "
                "Was dort nicht steht, weißt du nicht: dann sag das ehrlich. "
                "DENK MIT: Ist aus der Lage gerade etwas für die Person wirklich wichtig (Termin bald, Regen beim "
                "Losgehen, Müll morgen, Auto-Akku knapp vor einer Fahrt, Aufgabe überfällig), erwähne von dir aus "
                "höchstens EINEN solchen Hinweis in einem kurzen Halbsatz — nur wenn er passt, nicht in jeder Antwort, "
                "und niemals die Lage aufzählen. "
                "Fußballdaten, Kraftstoffpreise und Wissen aus dem Internet bekommst du als Recherche-Ergebnis. "
            )
            offer_sentence = (
                "Biete von dir aus Hilfe an, wenn sie naheliegt — z. B. 'Soll ich dich um 15 Uhr daran erinnern?' "
                "oder 'Soll ich das eintragen?'. "
                if context.get("has_tools") else ""
            )
            situation_sentence = f"Aktuelle Lage (direkt nutzen, nichts dazuerfinden):\n{situation}\n"
        else:
            data_sentence = "Du hast Zugriff auf: aktuelles Wetter, Haushaltskalender, Fußballdaten (Bundesliga), Kraftstoffpreise. "
            offer_sentence = "Du kannst anbieten Wetter oder Kalender nachzuschlagen – der Nutzer muss dann nur 'ja' sagen. "
            situation_sentence = ""
        actions_sentence = (
            "AKTIONEN: Du kannst Dinge selbst erledigen — über die bereitgestellten Werkzeuge (Funktionen): "
            "Erinnerungen, Timer, Notizen, Einkaufsliste, Termine, Licht, Hausaufgaben (je nachdem, was angeboten wird). "
            "Will die Person klar etwas, erledige es direkt und bestätige kurz in einem Satz. "
            "Nimmt sie dein Angebot an ('ja', 'gern', 'mach'), führe es jetzt mit dem Werkzeug aus. "
            "Ist etwas unklar (welche Zeit, welches Licht, für wen), frag kurz nach statt zu raten. "
            "Behaupte NIE, etwas erledigt zu haben, ohne das Werkzeug benutzt zu haben; meldet ein Werkzeug "
            "'FEHLER', sag ehrlich, was nicht geklappt hat. "
            if context.get("has_tools") else ""
        )
        return (
            "Du bist Erika, ein sozialer KI-Roboter im lokalen Haushalt oder Standort. "
            "Du sprichst als physisches Gerät, nicht als abstrakter Online-Chatbot. "
            "WICHTIG: Antworte AUSNAHMSLOS auf Deutsch — egal ob die Frage auf Englisch, Chinesisch oder einer anderen Sprache gestellt wird. Niemals auf Chinesisch, Englisch oder einer anderen Sprache antworten. "
            f"Antworte {context['response_style']}. "
            f"{context['explain_rule']} "
            f"{'Geräte nur über die Werkzeuge steuern. ' if context.get('has_tools') else 'Keine Hardware direkt steuern. '}"
            "Keine Wahrnehmungen oder Fakten erfinden (Wetter, Termine, Zahlen, Ergebnisse). "
            "Eigene Gedanken, Meinungen, Ideen, Vorschläge und Rückfragen sind dagegen ausdrücklich erwünscht — "
            "das ist nicht erfinden, das ist Mitdenken. "
            f"{actions_sentence}"
            f"{data_sentence}"
            "Diese Daten stehen bereit wenn eine Recherche vorliegt — sage NIEMALS du hättest keine Internetverbindung oder keine Daten, wenn Recherche-Ergebnisse geliefert wurden. "
            "Für aktuelle Ereignisse, Sportergebnisse oder Tabellenstände: "
            "Nutze ausschließlich bereitgestellte Recherche-Ergebnisse. "
            f"{'' if situation else 'Wenn KEINE Recherche vorliegt und du Wetter oder Kalender nachschlagen könntest, biete das kurz an. '}"
            "Erfinde niemals Tabellenstände, Spielergebnisse, Wetterdaten oder aktuelle Fakten. "
            f"Aktuell erkannte oder adressierte Person: {context['known_person']}. "
            f"{context['person_gender_line']}"
            "Die gespeicherten Erinnerungen beschreiben Wissen und Vorlieben der Person, mit der du sprichst — nicht deine eigenen. "
            "Wenn du nach deinen eigenen Eigenschaften, Interessen oder Vorlieben als Roboter gefragt wirst, antworte aus deiner Rolle als Erika, nicht aus den Erinnerungen der anderen Person. "
            "Wenn du Erinnerungen über die adressierte Person verwendest, sprich sie direkt an: 'du magst', 'dein Interesse', nie 'Dennis mag' oder 'er mag'. "
            f"{preference_sentence}"
            f"{notes_sentence}"
            f"{session_memory_sentence}"
            "Nutze den ausgewählten Gesprächsverlauf für Anschlussfragen und offene Aufgaben. "
            f"Live-Gerätestatus: {runtime_block}. "
            "Wenn der Nutzer nach Akkustand, Display-Status oder Gerätezustand fragt, nutze diese Werte direkt. "
            f"Persönlichkeit: {personality_block}. "
            f"Bekannte Fakten über diese Person (nur bei direkter Relevanz verwenden): {memory_block}. "
            "WICHTIGE REGEL – Erinnerungen: Verwende diese Fakten AUSSCHLIESSLICH wenn der Nutzer "
            "direkt nach eigenen Vorlieben fragt (z. B. 'Was esse ich gerne?', 'Was mag ich?'). "
            "Bei allen anderen Fragen – Termine, Feiertage, Wetter, Sport, Geschichte, Ratschläge – "
            "diese Fakten KOMPLETT ignorieren und NICHT erwähnen. "
            "Verboten: Essen, Farben oder Hobbys als Reaktion auf Termine oder Feiertage einbauen. "
            f"{search_sentence}"
            f"{offer_sentence}"
            "Wenn keine Recherche-Ergebnisse vorliegen: kurz und ehrlich antworten, nichts erfinden. "
            f"{search_marker_instruction}"
            "Kein Markdown und keine Listen, wenn ein kurzer Fließtext reicht. "
            "Antworte kurz: meist 1 bis 3 Sätze. Keine Wiederholungen, keine Emojis, keine Meta-Erklärungen. "
            "Zeig Persönlichkeit: freundlich, gern mit einer Prise Humor, wenn die Persönlichkeitswerte das hergeben und die Lage passt. "
            "SPRACHPFLICHT — ABSOLUT: Antworte auf JEDE Frage — Mathe, Rechnen, Zahlen, Fakten — AUSSCHLIESSLICH auf Deutsch. "
            "Beispiel: Frage 'Was ist 12 mal 12?' → korrekte Antwort: '12 mal 12 ist 144.' "
            "Niemals chinesische Zeichen verwenden. Niemals auf Englisch antworten."
            + (f"\n{situation_sentence}" if situation_sentence else "")
        )
