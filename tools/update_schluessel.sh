#!/bin/bash
# Legt einmalig die Schlüssel an, mit denen Updates unterschrieben werden:
#   Hauptschlüssel    auf diesem PC in ~/.erika (nicht im Projektordner, nicht in der Cloud)
#   Ersatzschlüssel   auf einem USB-Stick, falls der erste verloren geht oder gestohlen wird
# Beide Kennwörter denkst du dir selbst aus. Ohne Schlüssel und Kennwort kann niemand Updates verteilen, auch wir nicht.
# Die öffentlichen Hälften kommen nach support/update-unterzeichner; daran erkennen die Geräte echte Updates.
set -e
cd "$(dirname "$0")/.."
DIR="${ERIKA_HOME:-$HOME/.erika}"; KEY="$DIR/update-schluessel"; LIST=support/update-unterzeichner
mkdir -p "$DIR"; chmod 700 "$DIR" 2>/dev/null || true

neu() {     # $1 = Datei, $2 = Beschreibung
    [ -e "$1" ] && { echo "Schon vorhanden, bleibt unverändert: $1"; return; }
    echo; echo "== $2: $1"
    echo "Kennwort ausdenken und zweimal eingeben (die Eingabe bleibt unsichtbar)."
    ssh-keygen -q -t ed25519 -C "$2" -f "$1"
    if ssh-keygen -y -P "" -f "$1" >/dev/null 2>&1; then
        rm -f "$1" "$1.pub"; echo "Ohne Kennwort geht es nicht. Bitte noch einmal starten."; exit 1
    fi
}
neu "$KEY" "erika-update"
echo; read -r -p "USB-Stick für den Ersatzschlüssel (z. B. E:), leer = später: " STICK
{
    echo "# Wer Updates für Erika unterschreiben darf (nur öffentliche Schlüssel). Angelegt mit tools/update_schluessel.sh."
    echo "erika namespaces=\"erika-update\" $(cut -d' ' -f1,2 "$KEY.pub")"
    if [ -n "$STICK" ]; then
        STICK="${STICK%[\\/]}/"; [ -d "$STICK" ] || { echo "Laufwerk $STICK nicht gefunden." >&2; exit 1; }
        neu "${STICK}erika-ersatzschluessel" "erika-update-ersatz" >&2
        echo "erika namespaces=\"erika-update\" $(cut -d' ' -f1,2 "${STICK}erika-ersatzschluessel.pub")"
    elif [ -f "$LIST" ]; then grep '^erika ' "$LIST" | tail -n +2 || true
    fi
} > "$DIR/liste.neu"
mv "$DIR/liste.neu" "$LIST"
echo; echo "Fertig. Eingetragene Schlüssel: $(grep -c '^erika ' "$LIST")"
[ "$(grep -c '^erika ' "$LIST")" -ge 2 ] || echo "Der Ersatzschlüssel fehlt noch. Vor dem ersten Kundengerät bitte nachholen: dieses Skript noch einmal starten."
