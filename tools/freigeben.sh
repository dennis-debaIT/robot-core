#!/bin/bash
# Gibt den Stand von main für alle Geräte frei (Zweig „stabil“). Sie holen ihn in der nächsten Nacht.
#   bash tools/freigeben.sh            zeigt nur, was freigegeben würde
#   bash tools/freigeben.sh ja         gibt main frei
#   bash tools/freigeben.sh ja <Hash>  gibt einen bestimmten Stand frei
# Zurückziehen geht nicht: einen Fehler mit einem neuen Commit beheben und den freigeben.
set -e
cd "$(dirname "$0")/.."
git fetch -q origin
WHAT=$(git rev-parse --verify "${2:-origin/main}^{commit}")
if ! git merge-base --is-ancestor "$WHAT" origin/main; then echo "Dieser Stand ist nicht auf main bei GitHub. Erst pushen."; exit 1; fi
if git rev-parse -q --verify origin/stabil >/dev/null; then
    if ! git merge-base --is-ancestor origin/stabil "$WHAT"; then echo "Dieser Stand ist älter als die letzte Freigabe."; exit 1; fi
    [ "$(git rev-parse origin/stabil)" = "$WHAT" ] && { echo "Schon freigegeben: $(git log -1 --format='%h %s' "$WHAT")"; exit 0; }
    echo "Neu für alle Geräte:"; git log --format='  %h %ad %s' --date=format:'%d.%m. %H:%M' origin/stabil.."$WHAT"
else
    echo "Erste Freigabe: $(git log -1 --format='%h %s' "$WHAT")"
fi
[ "$1" = "ja" ] || { echo; echo "Noch nichts geändert. Freigeben mit: bash tools/freigeben.sh ja"; exit 0; }
git push origin "$WHAT:refs/heads/stabil"
echo "Freigegeben. Die Geräte holen den Stand in der nächsten Nacht."
