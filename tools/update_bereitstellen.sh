#!/bin/bash
# Packt einen Stand, unterschreibt ihn und lädt ihn zum Update-Dienst. Dort bekommt ihn zuerst nur die Gruppe Labor;
# weiter geht es im Support-Portal (Test, 10 %, 50 %, alle).
#   bash tools/update_bereitstellen.sh                       zeigt nur, was im Paket wäre
#   bash tools/update_bereitstellen.sh ja [Hash] ["Notiz"]   packen, unterschreiben, hochladen (fragt nach dem Kennwort)
#   bash tools/update_bereitstellen.sh packen <Ordner>       nur packen und unterschreiben (für Tests)
set -e
cd "$(dirname "$0")/.."
DIR="${ERIKA_HOME:-$HOME/.erika}"; KEY="$DIR/update-schluessel"; LAST="$DIR/zuletzt"
MODE="$1"; OUT=""; [ "$MODE" = "packen" ] && OUT="$2"
WHAT=$(git rev-parse --verify "$([ "$MODE" = ja ] && [ -n "$2" ] && echo "$2" || echo HEAD)^{commit}")
if [ "$MODE" != "packen" ]; then
    git fetch -q origin
    git merge-base --is-ancestor "$WHAT" origin/main || { echo "Dieser Stand ist nicht auf main bei GitHub. Erst pushen."; exit 1; }
fi
PREV=$(cat "$LAST" 2>/dev/null || true)
echo "Paket: $(git log -1 --format='%h %s' "$WHAT")"
if [ -n "$PREV" ]; then
    [ "$PREV" = "$WHAT" ] && { echo "Dieser Stand ist schon hochgeladen."; exit 0; }
    git merge-base --is-ancestor "$PREV" "$WHAT" || { echo "Dieser Stand ist älter als das letzte Paket."; exit 1; }
    echo "Neu seit dem letzten Paket:"; git log --format='  %h %ad %s' --date=format:'%d.%m. %H:%M' "$PREV..$WHAT"
fi
case "$MODE" in ja|packen) ;; *) echo; echo "Noch nichts geändert. Hochladen mit: bash tools/update_bereitstellen.sh ja"; exit 0 ;; esac
[ -f "$KEY" ] || { echo "Es gibt noch keinen Schlüssel. Zuerst: bash tools/update_schluessel.sh"; exit 1; }
git cat-file -e "$WHAT:support/update-unterzeichner" 2>/dev/null \
    || { echo "In diesem Stand fehlt support/update-unterzeichner, Geräte könnten danach keine Updates mehr prüfen."; exit 1; }
git show "$WHAT:support/update-unterzeichner" | grep -q -F "$(cut -d' ' -f2 "$KEY.pub")" || { echo "Dein Schlüssel steht nicht in support/update-unterzeichner dieses Stands."; exit 1; }

[ -n "$OUT" ] || { OUT=$(mktemp -d); trap 'rm -rf "$OUT"' EXIT; }
mkdir -p "$OUT"; rm -f "$OUT"/zettel "$OUT"/zettel.sig "$OUT"/paket
git update-ref refs/update/paket "$WHAT"
git bundle create -q "$OUT/paket" refs/update/paket
git update-ref -d refs/update/paket
N=$(git rev-list --count "$WHAT")
NOTE=$( { [ "$MODE" = ja ] && [ -n "$3" ] && echo "$3" || git log -1 --format=%s "$WHAT"; } | tr -d '\r\n' | cut -c1-200)
printf 'erika-update 1\nversion=%s.%s\ncommit=%s\nfolge=%s\nsha256=%s\ngroesse=%s\nerstellt=%s\nnotiz=%s\n' \
    "$(git show "$WHAT:VERSION" | tr -d '[:space:]')" "$N" "$WHAT" "$N" "$(sha256sum "$OUT/paket" | cut -c1-64)" "$(wc -c < "$OUT/paket" | tr -d ' ')" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$NOTE" > "$OUT/zettel"
echo "Unterschreiben, bitte das Kennwort des Update-Schlüssels eingeben:"
ssh-keygen -q -Y sign -f "$KEY" -n erika-update "$OUT/zettel"
[ "$MODE" = "packen" ] && { echo "Gepackt: $OUT"; exit 0; }

# Zugang zum Server steht nur auf diesem PC, nicht im Projekt (Host „erika-update“ in ~/.erika/ssh_config)
SSH="ssh -F $DIR/ssh_config -o BatchMode=yes erika-update"
tar cf - -C "$OUT" zettel zettel.sig paket | $SSH 'set -e; d=$(mktemp -d); trap "rm -rf $d" EXIT; tar xf - -C "$d"; chmod 755 "$d"; chmod 644 "$d"/*; cd /opt/erika-update-server; runuser -u erika-update -- venv/bin/python dienst.py aufnehmen "$d"'
echo "$WHAT" > "$LAST"
echo "Weiter geht es im Support-Portal unter „Updates“."
