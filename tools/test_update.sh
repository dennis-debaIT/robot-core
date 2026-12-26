#!/bin/bash
# Spielt update.sh in allen Lagen durch, ohne ein echtes Gerät anzufassen. Nur in einem Wegwerf-Container starten:
#   docker run --rm --network none -v "$PWD":/quelle:ro --entrypoint bash robot-core-robot-core:latest /quelle/tools/test_update.sh
# docker, curl, sleep und die Wächter sind Attrappen, Git ist echt.
[ -f /.dockerenv ] || { echo "Nur im Container starten."; exit 1; }
export HOME=/root; B=/usr/local/sbin; Z=/zustand; mkdir -p $Z $B
cat > $B/docker <<'D'
#!/bin/bash
Z=/zustand; R=/root/robot-core; echo "docker $*" >> $Z/aufrufe
has() { git -C $R -c safe.directory='*' cat-file -e "$1:$2" 2>/dev/null; }
case "$1" in
  inspect) case "$*" in *Config.Env*) sed 's/^img-/GIT_HASH=/' $Z/laeuft;; *".Image}}"*) cat $Z/laeuft;; *) echo x;; esac;;
  tag) case "$3" in *:vorher) src=$2; echo "$src" > $Z/vorher;; *:latest) cat $Z/vorher > $Z/neuestes;; esac;;
  compose) case "$*" in
      *build\ robot-core*) has "$GIT_HASH" BAUFEHLER && exit 1; echo "img-$GIT_HASH" > $Z/neuestes;;
      *up*robot-core*) h=$(sed 's/^img-//' $Z/neuestes); has "$h" STARTFEHLER && { cp $Z/neuestes $Z/laeuft; exit 1; }; cp $Z/neuestes $Z/laeuft; echo 0 > $Z/fragen;; esac;;
  run) case "$*" in *device_id*) echo geraet-1;; *remote_secret*) echo geheim;; esac;;
  exec) [ "$3" = robot-core ] && cat > /dev/null; echo "[update] Datenbank kopiert";;
esac
exit 0
D
cat > $B/curl <<'D'
#!/bin/bash
Z=/zustand; h=$(sed 's/^img-//' $Z/laeuft); has() { git -C /root/robot-core -c safe.directory='*' cat-file -e "$h:$1" 2>/dev/null; }
case "$*" in *status*) ;; */update/*)       # nachgestellter Update-Dienst: Dateien liegen in $Z/dienst
    grep -q 'X-Erika-Secret: geheim' || { printf 403; exit 0; }
    out=; while [ $# -gt 1 ]; do [ "$1" = -o ] && out=$2; shift; done; url=$1; d=$Z/dienst
    [ -f $d/aus ] && { printf 000; exit 7; }; [ -f $d/leer ] && { : > "$out"; printf 204; exit 0; }
    case "$url" in *anfrage*) f=zettel;; */signatur) f=zettel.sig;; */paket) f=paket;; esac; echo "$f" >> $Z/geholt
    cp $d/$f "$out" && printf 200; exit 0;; *) exit 0;; esac
n=$(( $(cat $Z/fragen 2>/dev/null || echo 0) + 1 )); echo $n > $Z/fragen
has STUMM && exit 7; has STIRBT && [ $n -gt 1 ] && exit 7; exit 0
D
for x in sleep pkill nohup hostname sudo crontab chown; do printf '#!/bin/bash\nexit 0\n' > $B/$x; done; printf '#!/bin/bash\necho 1\n' > $B/pgrep
chmod +x $B/*
git config --global user.email t@t; git config --global user.name t; git config --global --add safe.directory '*'; git config --global init.defaultBranch main
for u in git@github.com:dennis-debaIT/robot-core.git https://github.com/dennis-debaIT/robot-core.git; do git config --global --add url.file:///fern.git.insteadOf $u; done

mkdir -p /schluessel /fremd; ssh-keygen -q -t ed25519 -N '' -f /schluessel/update-schluessel
OK=0; BAD=0
pruefe() { if [ "$2" = "$3" ]; then OK=$((OK+1)); echo "  ok    $1"; else BAD=$((BAD+1)); echo "  FALSCH $1: erwartet $3, ist $2"; tail -25 /root/robot-core/update.log | sed 's/^/        /'; fi; }
neu() {        # frisches Gerät auf Stand A, Kanal nach $1 (leer = nicht gesetzt)
    rm -rf /arbeit /fern.git /root/robot-core $Z/*; rmdir /tmp/robot-core-update.lock 2>/dev/null
    git init -q /arbeit; cd /arbeit; cp /quelle/update.sh .; touch reboot-watcher.sh setup-watcher.sh docker-compose.yml; cp /quelle/.gitignore .
    mkdir -p support tools; cp /quelle/tools/update_bereitstellen.sh tools/; echo 0.3 > VERSION; echo "erika namespaces=\"erika-update\" $(cut -d' ' -f1,2 /schluessel/update-schluessel.pub)" > support/update-unterzeichner
    git add -A; git commit -qm A; git clone -q --bare /arbeit /fern.git; git -C /fern.git branch stabil main; git remote add f /fern.git
    git clone -q /fern.git /root/robot-core; A=$(git rev-parse HEAD); echo "img-$A" > $Z/laeuft; cp $Z/laeuft $Z/neuestes
    [ -n "$1" ] && git -C /root/robot-core config erika.channel "$1"; }
stand() { cd /arbeit; rm -f BAUFEHLER STARTFEHLER STUMM STIRBT; [ -n "$2" ] && touch "$2"; echo "$1" > inhalt; git add -A; git commit -qm "$1"; git push -q f main; git rev-parse HEAD; }
frei() { git -C /arbeit push -q f "$1:refs/heads/stabil"; }
lauf() { bash /root/robot-core/update.sh; RC=$?; }
code() { git -C /root/robot-core rev-parse HEAD; }
laeuft() { sed 's/^img-//' $Z/laeuft; }
merk() { git -C /root/robot-core config --get "erika.$1"; }

echo "1. Kunde ohne Eintrag bekommt nur Freigegebenes"; neu; B1=$(stand B); lauf; pruefe "bleibt auf A" "$(laeuft)" "$A"; pruefe "meldet aktuell" "$(merk lastresult)" aktuell; frei "$B1"; lauf; pruefe "nach Freigabe auf B" "$(laeuft)" "$B1"; pruefe "Code auf B" "$(code)" "$B1"; pruefe "Ende gut" "$RC" 0; pruefe "meldet aktualisiert" "$(merk lastresult)" aktualisiert; pruefe "mit Zeitpunkt" "$(merk lastat | grep -c -E '^20.*Z$')" 1
echo "2. Vorab-Kanal bekommt jeden Stand"; neu main; B1=$(stand B); lauf; pruefe "auf B" "$(laeuft)" "$B1"
echo "3. Gerät ist weiter als die Freigabe"; neu; B1=$(stand B); git -C /root/robot-core fetch -q origin; git -C /root/robot-core reset -q --hard origin/main; echo "img-$B1" > $Z/laeuft; lauf; pruefe "kein Rückschritt" "$(laeuft)" "$B1"
echo "4. Bauen schlägt fehl"; neu main; B1=$(stand B BAUFEHLER); lauf; pruefe "A läuft weiter" "$(laeuft)" "$A"; pruefe "Code zurück auf A" "$(code)" "$A"; pruefe "Fehler gemeldet" "$RC" 1; pruefe "gemerkt" "$(merk badcommit)" "$B1"; pruefe "meldet zurückgenommen" "$(merk lastresult)" zurueckgenommen; pruefe "mit Grund" "$(merk lastreason | grep -c Bauen)" 1
for f in STUMM STIRBT STARTFEHLER; do
    echo "5. Neue Fassung: $f"; neu main; B1=$(stand B $f); lauf; pruefe "A läuft wieder" "$(laeuft)" "$A"; pruefe "Code zurück auf A" "$(code)" "$A"; pruefe "gemerkt" "$(merk badcommit)" "$B1"
    lauf; pruefe "zweiter Versuch gezählt" "$(merk badcount)" 2; pruefe "wieder A" "$(laeuft)" "$A"
    lauf; pruefe "dritter Versuch übersprungen" "$(grep -c 'schon 2-mal gescheitert' /root/robot-core/update.log)" 1; pruefe "Lauf ist in Ordnung" "$RC" 0; pruefe "meldet übersprungen" "$(merk lastresult)" uebersprungen
    C1=$(stand C); lauf; pruefe "neuer Stand wird genommen" "$(laeuft)" "$C1"; pruefe "Merker gelöscht" "$(merk badcommit)" ""; pruefe "Grund gelöscht" "$(merk lastresult)$(merk lastreason)" aktualisiert
done
echo "6. Strom weg nach dem Laden des Codes"; neu main; B1=$(stand B STUMM); git -C /root/robot-core fetch -q origin; git -C /root/robot-core reset -q --hard origin/main; lauf; pruefe "geht auf das zurück, was lief" "$(laeuft)" "$A"; pruefe "Code auf A" "$(code)" "$A"
echo "7. Freigabe-Zweig nicht erreichbar"; neu; git -C /fern.git branch -q -D stabil; lauf; pruefe "nichts geändert" "$(laeuft)" "$A"; pruefe "Fehler gemeldet" "$RC" 1; pruefe "mit Grund" "$(merk lastresult): $(merk lastreason)" "fehler: Download nicht möglich"
echo "8. Eigene Änderung auf dem Gerät"; neu main; B1=$(stand B); echo x >> /root/robot-core/docker-compose.yml; lauf; pruefe "auf B" "$(laeuft)" "$B1"; pruefe "Änderung aufgehoben" "$(git -C /root/robot-core stash list | wc -l)" 1
echo "9. Nichts Neues"; neu; lauf; pruefe "A" "$(laeuft)" "$A"; pruefe "keine Sicherung im Stash" "$(git -C /root/robot-core stash list | wc -l)" 0; pruefe "Ende gut" "$RC" 0; pruefe "meldet aktuell" "$(merk lastresult)" aktuell
echo "10. Alte Sperre"; neu main; B1=$(stand B); mkdir /tmp/robot-core-update.lock; lauf; pruefe "junge Sperre hält" "$(laeuft)" "$A"; touch -d '4 hours ago' /tmp/robot-core-update.lock; lauf; pruefe "alte Sperre nicht" "$(laeuft)" "$B1"
paket() { mkdir -p $Z/dienst; (cd /arbeit && ERIKA_HOME=${1:-/schluessel} bash tools/update_bereitstellen.sh packen $Z/dienst) > $Z/packen.log 2>&1 || cat $Z/packen.log; }
server() { neu; git -C /root/robot-core config erika.quelle server; }
grund() { merk lastreason; }
echo "11. Update-Dienst liefert ein unterschriebenes Paket"; server; B1=$(stand B); paket; lauf; pruefe "auf B" "$(laeuft)" "$B1"; pruefe "Code auf B" "$(code)" "$B1"; pruefe "meldet aktualisiert" "$(merk lastresult)" aktualisiert; pruefe "GitHub nicht gefragt" "$(grep -c 'Fetch via' /root/robot-core/update.log)" 0
rm $Z/geholt; lauf; pruefe "zweiter Lauf lädt nichts mehr" "$(cat $Z/geholt)" zettel; pruefe "bleibt auf B" "$(laeuft)" "$B1"; pruefe "keine Reste" "$(ls -d /tmp/tmp.* 2>/dev/null | wc -l)" 0
echo "12. Nichts freigegeben"; server; B1=$(stand B); frei "$B1"; mkdir -p $Z/dienst; touch $Z/dienst/leer; lauf; pruefe "bleibt auf A, auch wenn GitHub mehr hat" "$(laeuft)" "$A"; pruefe "meldet aktuell" "$(merk lastresult)" aktuell
echo "13. Gefälschte Pakete"
server; B1=$(stand B); ssh-keygen -q -t ed25519 -N '' -f /fremd/update-schluessel; paket; cp $Z/dienst/zettel.sig /tmp/echt.sig; rm $Z/dienst/zettel.sig; ssh-keygen -q -Y sign -f /fremd/update-schluessel -n erika-update $Z/dienst/zettel 2>/dev/null; pruefe "Fälschung ist eine" "$(cmp -s $Z/dienst/zettel.sig /tmp/echt.sig; echo $?)" 1; lauf; pruefe "fremder Schlüssel" "$(laeuft) $(grund)" "$A Unterschrift des Updates ist ungültig"
paket; sed -i 's/^notiz=.*/notiz=anders/' $Z/dienst/zettel; lauf; pruefe "Zettel verändert" "$(laeuft) $(grund)" "$A Unterschrift des Updates ist ungültig"
paket; echo x >> $Z/dienst/paket; lauf; pruefe "Paket verändert" "$(laeuft) $(grund)" "$A Update-Paket ist beschädigt"; pruefe "Fehler gemeldet" "$RC" 1
echo '<html>' > $Z/dienst/zettel; lauf; pruefe "Unsinn statt Zettel" "$(laeuft) $(grund)" "$A Beipackzettel ist unlesbar"
echo "14. Altes Paket wird untergeschoben"; server; B1=$(stand B); paket; cp -r $Z/dienst /alt; C1=$(stand C); paket; lauf; pruefe "auf C" "$(laeuft)" "$C1"; cp /alt/* $Z/dienst/; lauf; pruefe "kein Rückschritt" "$(laeuft)" "$C1"; rm -rf /alt
echo "15. Kaputte Fassung vom Update-Dienst"; server; B1=$(stand B STUMM); paket; lauf; pruefe "A läuft wieder" "$(laeuft)" "$A"; pruefe "gemerkt" "$(merk badcommit)" "$B1"; pruefe "meldet zurückgenommen" "$(merk lastresult)" zurueckgenommen
C1=$(stand C); paket; lauf; pruefe "nächstes Paket klappt" "$(laeuft)" "$C1"
echo "16. Update-Dienst nicht erreichbar"; server; B1=$(stand B); frei "$B1"; mkdir -p $Z/dienst; touch $Z/dienst/aus; lauf; pruefe "bleibt auf A" "$(laeuft)" "$A"; pruefe "mit Grund" "$(grund)" "Update-Dienst nicht erreichbar"; lauf; pruefe "auch beim zweiten Mal" "$(laeuft)" "$A"
git -C /root/robot-core config erika.serverat $(( $(date +%s) - 15*24*3600 )); lauf; pruefe "nach 14 Tagen von GitHub" "$(laeuft)" "$B1"
echo "17. Haken „Automatisch installieren“"
nachts() { printf '#!/bin/bash\n[ "$1" = +%%H ] && { echo %s; exit; }\nexec /bin/date "$@"\n' "$1" > $B/date; chmod +x $B/date; }
F=/root/robot-core/update.flag
neu main; B1=$(stand B); nachts 03; echo '{"auto": false}' > $F; lauf < /dev/null; pruefe "aus: nachts nicht" "$(laeuft)" "$A"; pruefe "ohne Fehlermeldung" "$RC$(merk lastresult)" 0
echo '{}' > $F; lauf < /dev/null; pruefe "aus, aber Knopf gedrückt" "$(laeuft)" "$B1"
neu main; B1=$(stand B); nachts 14; echo '{"auto": false}' > $F; lauf < /dev/null; pruefe "aus: tagsüber von außen gestartet" "$(laeuft)" "$B1"
neu main; B1=$(stand B); nachts 03; : > $F; lauf < /dev/null; pruefe "leere Datei: wird installiert" "$(laeuft)" "$B1"; rm -f $B/date
echo "18. Nur unser Repository"; pruefe "keine fremde Adresse" "$(grep -o 'github.com[:/][A-Za-z0-9_-]*/' /quelle/update.sh | sort -u | tr '\n' ' ')" "github.com/dennis-debaIT/ github.com:dennis-debaIT/ "
echo; echo "bestanden $OK, falsch $BAD"; [ $BAD = 0 ]
