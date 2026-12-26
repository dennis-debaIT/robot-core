#!/bin/bash
set -e
# Fehler in einer Pipe (z.B. "docker compose ... | tail -4") sollen das Skript
# stoppen wenn der ERSTE Befehl scheitert, nicht nur wenn tail scheitert.
set -o pipefail

# HOME und PATH sicherstellen (cron liefert oft minimales Environment)
export HOME=${HOME:-$(getent passwd "$(id -u)" | cut -d: -f6)}
export PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:$PATH"

INSTALL_DIR="$HOME/robot-core"
LOG="$INSTALL_DIR/update.log"
cd "$INSTALL_DIR"

# Der nächtliche Lauf (cron, 3 Uhr) lässt Geräte in Ruhe, bei denen „Automatisch installieren“ aus ist. Erika
# schreibt das nach update.flag; auf Knopfdruck steht dort „{}“. Im Zweifel wird installiert. Von Hand gestartet auch.
if [ ! -t 0 ] && [ "$(date +%H)" = "03" ] && grep -q '"auto": *false' update.flag 2>/dev/null; then
    echo "[update] Automatisch installieren ist ausgeschaltet, nächtlicher Lauf übersprungen: $(date)" >> "$LOG"
    exit 0
fi

# Lock-Datei: verhindert parallele Runs (z.B. durch Cron + manuellem Aufruf)
LOCKFILE="/tmp/robot-core-update.lock"
# Nach Stromausfall mitten im Update bliebe die Sperre bis zum Neustart liegen; älter als 3 Stunden zählt sie nicht mehr.
if [ -d "$LOCKFILE" ] && [ -n "$(find "$LOCKFILE" -maxdepth 0 -mmin +180 2>/dev/null)" ]; then rmdir "$LOCKFILE" 2>/dev/null || true; fi
if ! mkdir "$LOCKFILE" 2>/dev/null; then
    echo "[update] Bereits aktiv, ueberspringe: $(date)" >> "$LOG"
    exit 0
fi
# Ausgang jedes Laufs für das Support-Portal merken (Meldung: modules/remote/agent.py). Wer
# unterwegs aussteigt, ohne einen Grund zu setzen, zählt als unerwartet abgebrochen.
RESULT=fehler
REASON="Unerwartet abgebrochen"
_finish() {
    rmdir "$LOCKFILE" 2>/dev/null || true
    git -c safe.directory=. config erika.lastresult "$RESULT" 2>/dev/null || true
    git -c safe.directory=. config erika.lastreason "$REASON" 2>/dev/null || true
    git -c safe.directory=. config erika.lastat "$(date -u +%Y-%m-%dT%H:%M:%SZ)" 2>/dev/null || true
}
trap _finish EXIT

# Alle Ausgaben direkt in den Log leiten — verhindert Doppelzeilen wenn
# der Cron-Aufruf (>> update.log 2>&1) stdout zusätzlich umleitet.
exec 1>>"$LOG" 2>&1

echo "[update] Starte Update: $(date)"

# Kanal: „stabil“ bekommt nur freigegebene Stände (tools/freigeben.sh), „main“ jeden Push.
# Steht in der Git-Konfiguration des Geräts, übersteht also jedes Update und ist auch im
# Container lesbar. Umstellen: git config erika.channel main
CHANNEL=$(git -c safe.directory=. config --get erika.channel 2>/dev/null || true)
case "$CHANNEL" in main|stabil) ;; *) CHANNEL=stabil ;; esac
echo "[update] Kanal: $CHANNEL"
# Welcher Stand läuft gerade?
PREV=$(git -c safe.directory=. rev-parse HEAD)
# Was wirklich läuft, zählt: Nach einem Stromausfall mitten im Update ist der Code schon neu, Erika noch alt.
_running=$(docker inspect robot-core --format '{{range .Config.Env}}{{println .}}{{end}}' 2>/dev/null | sed -n 's/^GIT_HASH=//p' | head -1 || true)
if [ -n "$_running" ] && git -c safe.directory=. cat-file -e "$_running^{commit}" 2>/dev/null; then PREV=$(git -c safe.directory=. rev-parse "$_running^{commit}"); fi

# Quelle: „server“ holt unterschriebene Pakete von unserem Update-Dienst, sonst GitHub.
# Umstellen: git config erika.quelle server
SOURCE=$(git -c safe.directory=. config --get erika.quelle 2>/dev/null || true)
[ "$SOURCE" = "server" ] || SOURCE=github
_url="${ERIKA_UPDATE_URL:-https://erika.wdk-it.de:9000}"
_pin="${ERIKA_UPDATE_PIN:-sha256//0/W7WbFBEBExuStHMrJBsK73CTa9caEogH3sUoycqGc=}"      # derselbe Schlüssel wie in modules/remote/agent.py

_srv() {                # $1 = Pfad, $2 = Zieldatei; gibt den HTTP-Code aus (000 = nicht erreicht)
    # Das Geräte-Geheimnis geht über stdin an curl, sonst stünde es in der Prozessliste.
    printf 'header = "X-Erika-Device: %s"\nheader = "X-Erika-Secret: %s"\n' "$_dev" "$_sec" \
        | curl -sk --pinnedpubkey "$_pin" --connect-timeout 15 --max-time 300 -K - -o "$2" -w '%{http_code}' "$_url$1" 2>/dev/null || true
}
_refuse() {             # Ein Paket, dem wir nicht trauen, wird nie eingespielt und auch nicht über GitHub ersetzt.
    REASON=$1
    echo "[update] FEHLER: $1 — Update abgebrochen: $(date)"
    rm -rf "$_box"
    exit 1
}
_ask_server() {         # setzt NEW; Rückgabe 1 = Dienst nicht erreichbar
    local _img _code _want _size _sum
    _box=$(mktemp -d)
    # Auch wenn Erika gerade nicht läuft: Kennung und Geheimnis liegen auf ihrem Datenträger.
    _img=$(docker inspect robot-core --format '{{.Image}}' 2>/dev/null || true)
    _dev=$(docker run --rm --network none --volumes-from robot-core --entrypoint cat "$_img" /data/device_id 2>/dev/null | tr -d '[:space:]' || true)
    _sec=$(docker run --rm --network none --volumes-from robot-core --entrypoint cat "$_img" /data/remote_secret 2>/dev/null | tr -d '[:space:]' || true)
    if [ -z "$_dev" ] || [ -z "$_sec" ]; then echo "[update] Geräte-Kennung fehlt noch"; rm -rf "$_box"; return 1; fi
    _code=$(_srv "/update/anfrage?commit=$PREV" "$_box/zettel")
    case "$_code" in 200|204) git -c safe.directory=. config erika.serverat "$(date +%s)" || true ;; *) echo "[update] Update-Dienst antwortet nicht (Code ${_code:-000})"; rm -rf "$_box"; return 1 ;; esac
    NEW=$PREV
    if [ "$_code" = "204" ]; then echo "[update] Für dieses Gerät ist nichts freigegeben"; rm -rf "$_box"; return 0; fi
    _want=$(sed -n 's/^commit=//p' "$_box/zettel" | head -1)
    echo "$_want" | grep -q -E '^[0-9a-f]{40}$' || _refuse "Beipackzettel ist unlesbar"
    if [ "$_want" = "$PREV" ]; then rm -rf "$_box"; return 0; fi
    [ "$(_srv "/update/$_want/signatur" "$_box/zettel.sig")" = "200" ] || { rm -rf "$_box"; return 1; }
    ssh-keygen -Y verify -f support/update-unterzeichner -I erika -n erika-update -s "$_box/zettel.sig" < "$_box/zettel" >/dev/null 2>&1 \
        || _refuse "Unterschrift des Updates ist ungültig"
    [ "$(head -1 "$_box/zettel")" = "erika-update 1" ] || _refuse "Beipackzettel ist unlesbar"
    if ! git -c safe.directory=. cat-file -e "$_want^{commit}" 2>/dev/null; then
        [ "$(_srv "/update/$_want/paket" "$_box/paket")" = "200" ] || { rm -rf "$_box"; return 1; }
        _size=$(sed -n 's/^groesse=//p' "$_box/zettel" | head -1); _sum=$(sed -n 's/^sha256=//p' "$_box/zettel" | head -1)
        [ "$(wc -c < "$_box/paket" | tr -d ' ')" = "$_size" ] && [ "$(sha256sum "$_box/paket" | cut -d' ' -f1)" = "$_sum" ] || _refuse "Update-Paket ist beschädigt"
        git -c safe.directory=. fetch "$_box/paket" "+refs/update/paket:refs/remotes/update/neu" 2>&1 || _refuse "Update-Paket lässt sich nicht lesen"
        [ "$(git -c safe.directory=. rev-parse refs/remotes/update/neu)" = "$_want" ] || _refuse "Update-Paket passt nicht zum Beipackzettel"
    fi
    git -c safe.directory=. update-ref refs/remotes/update/neu "$_want"
    NEW=$_want
    rm -rf "$_box"
    echo "[update] Vom Update-Dienst: ${NEW:0:7}, Unterschrift geprüft"
}

if [ "$SOURCE" = "server" ] && ! _ask_server; then
    # Damit kein Gerät für immer hängen bleibt, wenn es den Dienst nicht mehr gibt: nach 14 Tagen wieder GitHub.
    _last=$(git -c safe.directory=. config --get erika.serverat 2>/dev/null || true)
    if [ -z "$_last" ]; then _last=$(date +%s); git -c safe.directory=. config erika.serverat "$_last" || true; fi
    if [ $(( $(date +%s) - _last )) -lt $(( 14 * 24 * 3600 )) ]; then
        REASON="Update-Dienst nicht erreichbar"
        echo "[update] FEHLER: Update-Dienst nicht erreichbar — nächster Versuch beim nächsten Lauf: $(date)"
        exit 1
    fi
    echo "[update] Update-Dienst seit 14 Tagen nicht erreichbar — diesmal von GitHub"
    SOURCE=github; CHANNEL=stabil
fi

if [ "$SOURCE" = "github" ]; then
# SSH-Fetch (falls Key vorhanden), Fallback auf HTTPS (Public Repo, kein Token nötig).
# timeout schützt vor unbegrenztem Haengen bei Netzwerkproblemen (z.B. TLS-Handshake-
# Timeout beim GitHub-Zugriff) — ohne das konnte ein einzelner haengender Lauf die
# Admin-Oberflaeche weit ueber ihr 5-Minuten-Warten hinaus blockieren, ohne jede
# Fehlermeldung im Log.
if timeout 60 git -c safe.directory=. fetch git@github.com:dennis-debaIT/robot-core.git "+$CHANNEL:refs/remotes/origin/$CHANNEL" 2>&1; then
    echo "[update] Fetch via SSH"
else
    echo "[update] SSH nicht verfügbar, versuche HTTPS..."
    if ! GIT_TERMINAL_PROMPT=0 timeout 60 git -c safe.directory=. -c credential.helper= \
        fetch https://github.com/dennis-debaIT/robot-core.git "+$CHANNEL:refs/remotes/origin/$CHANNEL" 2>&1; then
        REASON="Download nicht möglich"
        echo "[update] FEHLER: git fetch (HTTPS) fehlgeschlagen oder Timeout nach 60s — Update abgebrochen: $(date)"
        exit 1
    fi
fi
NEW=$(git -c safe.directory=. rev-parse "refs/remotes/origin/$CHANNEL")
fi

# Sicherung gegen Datenverlust: uncommitted Änderungen (z.B. ein per SFTP/SCP
# direkt aufgespielter Hotfix, der nie committed wurde) würden von "reset --hard"
# stillschweigend und unwiederbringlich zerstört. Stattdessen: wegsichern statt
# wegwerfen — der Stash bleibt erhalten und ist über "git stash list" abrufbar.
if [ -n "$(git -c safe.directory=. status --porcelain 2>/dev/null)" ]; then
    _stash_msg="auto-update-safety-$(date +%Y%m%d_%H%M%S)"
    echo "[update] WARNUNG: uncommitted Änderungen im Arbeitsverzeichnis gefunden — werden vor dem Update gesichert (nicht verworfen):"
    git -c safe.directory=. status --porcelain 2>&1
    if git -c safe.directory=. stash push -u -m "$_stash_msg" 2>&1; then
        echo "[update] WARNUNG: Änderungen gesichert als Stash '$_stash_msg' — mit 'git stash list' / 'git stash show -p' abrufbar, bevor sie verloren gehen."
    else
        REASON="Eigene Änderungen auf dem Gerät ließen sich nicht sichern"
        echo "[update] FEHLER: Stash fehlgeschlagen — Update abgebrochen, um die uncommitted Änderungen nicht zu gefährden: $(date)"
        exit 1
    fi
fi

# Wohin? Normalerweise auf den neuesten Stand des Kanals, mit zwei Ausnahmen.
TARGET=$NEW
_bad=$(git -c safe.directory=. config --get erika.badcommit 2>/dev/null || true)
_bad_n=$(git -c safe.directory=. config --get erika.badcount 2>/dev/null || true)
if [ "$NEW" != "$PREV" ] && { [ "$CHANNEL" = "stabil" ] || [ "$SOURCE" = "server" ]; } && git -c safe.directory=. merge-base --is-ancestor "$NEW" "$PREV" 2>/dev/null; then
    echo "[update] Dieses Gerät ist schon weiter als die Freigabe — bleibt auf ${PREV:0:7}"
    TARGET=$PREV
elif [ "$NEW" != "$PREV" ] && [ "$NEW" = "$_bad" ] && [ "${_bad_n:-0}" -ge 2 ]; then
    echo "[update] ${NEW:0:7} ist hier schon ${_bad_n}-mal gescheitert — übersprungen, bis es eine neuere Fassung gibt"
    TARGET=$PREV
    SKIPPED=1
fi

_healthy() { curl -skf -o /dev/null --max-time 5 https://localhost:8000/status 2>/dev/null; }
_wait_healthy() {       # $1 = Versuche im Sekundenabstand
    local _i
    for _i in $(seq 1 "$1"); do _healthy && return 0; sleep 1; done
    return 1
}
# Rückweg vorbereiten. Lief Erika schon vorher nicht, wäre „zurück“ keine Hilfe.
_can_go_back=0
_prev_image=$(docker inspect robot-core --format '{{.Image}}' 2>/dev/null || true)
if [ "$TARGET" != "$PREV" ] && [ -n "$_prev_image" ] && _wait_healthy 5; then
    docker tag "$_prev_image" robot-core-robot-core:vorher 2>&1 && _can_go_back=1
    # Kopie der Datenbank, falls doch einmal etwas verloren geht. Wird nie von selbst zurückgespielt.
    timeout 180 docker exec -i robot-core python - <<'PY' 2>&1 || echo "[update] WARNUNG: keine Kopie der Datenbank vor dem Update"
import os, shutil, sqlite3
src = os.environ.get("ROBOT_CORE_DB_PATH", "/data/robot_core.db")
if shutil.disk_usage("/data").free > 3 * os.path.getsize(src) + 500_000_000:
    a, b = sqlite3.connect(f"file:{src}?mode=ro", uri=True), sqlite3.connect("/data/vor_update.tmp")
    with b:
        a.backup(b)
    b.close(); a.close()
    os.replace("/data/vor_update.tmp", "/data/vor_update.db")
    print("[update] Datenbank kopiert")
else:
    print("[update] WARNUNG: zu wenig Platz für eine Kopie der Datenbank")
PY
fi

_go_back() {            # $1 = Grund
    RESULT=zurueckgenommen
    REASON=$1
    echo "[update] FEHLER: $1 — zurück auf ${PREV:0:7}: $(date)"
    docker logs --tail 60 robot-core 2>&1 | grep -v -i -E 'token|passwor|secret|api_key|bearer' > "$INSTALL_DIR/update-fehler.log" || true
    git -c safe.directory=. reset --hard "$PREV" 2>&1 || true
    chmod +x "$INSTALL_DIR/update.sh" "$INSTALL_DIR/reboot-watcher.sh" "$INSTALL_DIR/setup-watcher.sh" 2>/dev/null || true
    local _n=1
    [ "$NEW" = "$_bad" ] && _n=$(( ${_bad_n:-0} + 1 ))
    git -c safe.directory=. config erika.badcommit "$NEW" || true
    git -c safe.directory=. config erika.badcount "$_n" || true
    git -c safe.directory=. config erika.badat "$(date -u +%Y-%m-%dT%H:%M:%SZ)" || true
    if [ "$2" = "container" ] && [ "$_can_go_back" = "1" ]; then
        docker tag robot-core-robot-core:vorher robot-core-robot-core:latest 2>&1 || true
        timeout 180 docker compose up -d --no-build --force-recreate robot-core 2>&1 | tail -3 || true
        if _wait_healthy 180; then echo "[update] Zurückgenommen, vorherige Fassung läuft wieder: $(date)"
        else echo "[update] FEHLER: auch die vorherige Fassung antwortet nicht: $(date)"; fi
    else
        echo "[update] Zurückgenommen: $(date)"
    fi
    exit 1
}

git -c safe.directory=. reset --hard "$TARGET" 2>&1

# Alte automatische Sicherungen aufräumen: bis zur Korrektur des Dateimodus
# (ad8c9f1) entstand auf manchen Geräten jede Nacht ein auto-update-safety-Stash.
# Nur diese automatischen Stashes, nur älter als 30 Tage — alles andere bleibt.
_cutoff=$(( $(date +%s) - 30*24*3600 ))
git -c safe.directory=. stash list --format='%gd %ct %gs' 2>/dev/null \
  | awk -v c="$_cutoff" '$2 < c && $0 ~ /auto-update-safety-/ {print $1}' \
  | sort -t'{' -k2 -n -r \
  | while read -r _ref; do git -c safe.directory=. stash drop -q "$_ref" 2>/dev/null || true; done

# .git-Verzeichnis dem aktuellen User gehören lassen (verhindert Permission-Fehler bei gemischten sudo/User-Runs)
chown -R "$(id -u):$(id -g)" .git 2>/dev/null || true

# Execute-Bit auf alle Scripts setzen (git reset kann es entfernen)
chmod +x "$INSTALL_DIR/update.sh" \
         "$INSTALL_DIR/reboot-watcher.sh" \
         "$INSTALL_DIR/setup-watcher.sh" 2>/dev/null || true

# Flag-Dateien sicherstellen — Verzeichnisse (fälschlich von Docker angelegt) entfernen
for _f in update.flag update.log reboot.flag timezone.flag hostname.flag wlan.flag ha-install.flag components.flag host-ip.txt wifi-scan.json printer-start.flag tts-model.flag local-llm.flag restore.env; do
    if [ -d "$_f" ]; then
        rm -rf "$_f" 2>/dev/null || sudo -n rm -rf "$_f" 2>/dev/null || true
        # Von Docker als root angelegtes, leeres Verzeichnis: ohne sudo-Recht
        # über das vorhandene Image entfernen (kein Download, kein Netz).
        if [ -d "$_f" ]; then
            _img=$(docker image ls -q robot-core-robot-core:latest 2>/dev/null | head -1)
            [ -n "$_img" ] && docker run --rm --network none --entrypoint rmdir \
                -v "$INSTALL_DIR":/w "$_img" "/w/$_f" 2>/dev/null || true
        fi
        [ -d "$_f" ] && echo "[update] WARNUNG: $_f ist ein Verzeichnis und ließ sich nicht entfernen"
    fi
done
touch update.flag update.log reboot.flag timezone.flag hostname.flag wlan.flag ha-install.flag components.flag printer-start.flag tts-model.flag local-llm.flag restore.env 2>/dev/null || true
[ -s wifi-scan.json ]  || echo '{"networks":[]}' > wifi-scan.json
# edition als Datei sicherstellen (Default community) — Docker mountet sie sonst als Verzeichnis.
# Bestehenden Wert (z.B. von der Admin-Auswahl/Lizenz) NICHT überschreiben.
[ -f edition ] && [ ! -d edition ] || { rm -rf edition 2>/dev/null; echo community > edition; }
hostname -I | awk '{print $1}' > host-ip.txt 2>/dev/null || true
mkdir -p ha_config

# Backup-Restore: restore.env → .env übernehmen falls vorhanden
if [ -f "${INSTALL_DIR}/restore.env" ] && [ -s "${INSTALL_DIR}/restore.env" ]; then
    cp "${INSTALL_DIR}/restore.env" "${INSTALL_DIR}/.env"
    # leeren statt löschen: fehlt die Datei, legt Docker beim Start ein
    # Verzeichnis an, und der nächste Restore scheitert
    : > "${INSTALL_DIR}/restore.env"
    echo "[update] .env aus Backup-Restore übernommen"
fi

# Firebase-Dienstkonto: kommt nicht mehr aus dem Repo, sondern holt sich
# robot-core bei Bedarf selbst vom Sync Server (nur für Erika-Geräte).
# Bereits in der .env eingetragene Werte bleiben unverändert gültig.

export GIT_HASH=$(git -c safe.directory=. rev-parse HEAD)

# Edition bestimmen: Community-Geräte werden ohne Paid-Module gebaut.
# Die Datei "edition" überlebt git reset --hard (untracked, gitignored)
# und wird später vom Lizenz-Check geschrieben. Default: plus.
EDITION=$(cat "$INSTALL_DIR/edition" 2>/dev/null | tr -d '[:space:]')
[ -z "$EDITION" ] && EDITION=community
export EDITION
echo "[update] Build startet (GIT_HASH=$GIT_HASH, EDITION=$EDITION)..."
# timeout schützt vor unbegrenztem Haengen (z.B. Registry-Pull mit TLS-Handshake-Timeout —
# schon selbst erlebt). 1800s, weil neue Abhaengigkeiten auf dem Raspberry Pi dauern und ein
# abgebrochener Schritt beim naechsten Mal von vorn beginnt; meist sind es nur Sekunden.
# Erst bauen, dann umschalten: Waehrenddessen laeuft die alte Fassung weiter.
# robot-core zuerst und allein: der Transfermarkt-Dienst wird direkt aus einem
# fremden GitHub-Repo gebaut — war GitHub nicht erreichbar (z.B. IPv4-Ausfall,
# GitHub hat kein IPv6), brach vorher das GANZE Update samt robot-core ab.
if ! timeout 1800 docker compose build robot-core 2>&1 | tail -4; then
    [ "$TARGET" != "$PREV" ] && _go_back "Bauen fehlgeschlagen oder Timeout nach 1800s" build
    REASON="Bauen fehlgeschlagen oder Timeout nach 1800s"
    echo "[update] FEHLER: docker build (robot-core) fehlgeschlagen — Update abgebrochen: $(date)"
    exit 1
fi
if ! timeout 300 docker compose up -d robot-core 2>&1 | tail -4; then
    [ "$_can_go_back" = "1" ] && _go_back "Neue Fassung startet nicht" container
    REASON="Erika startet nicht"
    echo "[update] FEHLER: docker up (robot-core) fehlgeschlagen — Update abgebrochen: $(date)"
    exit 1
fi
# Antwortet die neue Fassung, und nach einer Weile immer noch? Sonst selbst zurück.
if [ "$_can_go_back" = "1" ]; then
    _wait_healthy 180 || _go_back "Neue Fassung antwortet nach 3 Minuten nicht" container
    sleep "${ERIKA_NACHSEHEN_S:-20}"
    _wait_healthy 20 || _go_back "Neue Fassung ist kurz nach dem Start abgestürzt" container
fi
if [ "$TARGET" = "$NEW" ]; then
    for _k in badcommit badcount badat; do git -c safe.directory=. config --unset-all "erika.$_k" 2>/dev/null || true; done
fi
# Transfermarkt (nur Kaderdaten im Liga-Modul): Fehler blockieren das Update nicht.
# Klappt der Neubau nicht, mit vorhandenem Image (neu) starten.
if ! timeout 300 docker compose up -d --build transfermarkt-api 2>&1 | tail -4; then
    echo "[update] WARNUNG: transfermarkt-api konnte nicht neu gebaut werden — starte mit vorhandenem Image: $(date)"
    timeout 120 docker compose up -d --no-build transfermarkt-api 2>&1 | tail -2 \
        || echo "[update] WARNUNG: transfermarkt-api läuft nicht (Kaderdaten im Liga-Modul fehlen) — Update geht trotzdem weiter"
fi

# Lokales Sprachmodell (nur wenn im Admin eingerichtet): auf festgelegtem Stand halten
if [ -f "$INSTALL_DIR/models/llm/.enabled" ]; then
    timeout 300 docker compose --profile local-llm up -d local-llm 2>&1 | tail -2 \
        || echo "[update] WARNUNG: lokales Sprachmodell konnte nicht gestartet werden — Update geht weiter"
fi

# Setup-Wächter neu starten, wenn sich sein Skript geändert hat — sonst liefe bis
# zum nächsten Geräteneustart die alte Fassung und kennte neue Flags nicht.
_watcher_sum=$(md5sum "$INSTALL_DIR/setup-watcher.sh" 2>/dev/null | cut -d' ' -f1 || true)
if [ -n "$_watcher_sum" ] && [ "$(cat "$INSTALL_DIR/.setup-watcher.md5" 2>/dev/null || true)" != "$_watcher_sum" ]; then
    pkill -f "bash .*/setup-watcher\.sh$" 2>/dev/null || true
    sleep 1
    echo "$_watcher_sum" > "$INSTALL_DIR/.setup-watcher.md5" || true
fi

# Watcher neu starten falls nicht aktiv
chmod +x "$INSTALL_DIR/reboot-watcher.sh" "$INSTALL_DIR/setup-watcher.sh" 2>/dev/null || true
pgrep -f reboot-watcher.sh  > /dev/null || nohup bash "$INSTALL_DIR/reboot-watcher.sh"  >> "$INSTALL_DIR/reboot.log"  2>&1 &
pgrep -f setup-watcher.sh   > /dev/null || nohup bash "$INSTALL_DIR/setup-watcher.sh"   >> "$INSTALL_DIR/setup-watcher.log" 2>&1 &

# Lokales Sprachmodell einrichten (nur Ersatz, wenn das externe nicht antwortet): einmalig,
# nur mit genug Arbeitsspeicher (mehr als 4 GB; geladen ~1,9 GB, passt nicht auf den 4-GB-Pi) und Platz und wenn es im Admin nicht beendet wurde (.disabled).
# Den Download (~1,3 GB, Prüfsumme) macht der Setup-Wächter im Hintergrund.
_llm_dir="$INSTALL_DIR/models/llm"
if [ ! -f "$_llm_dir/.enabled" ] && [ ! -f "$_llm_dir/.disabled" ]; then
    _mem_kb=$(awk '/^MemTotal:/{print $2}' /proc/meminfo 2>/dev/null || echo 0)
    _free_kb=$(df -Pk "$INSTALL_DIR" 2>/dev/null | awk 'NR==2{print $4}' || echo 0)
    if [ "${_mem_kb:-0}" -ge 4600000 ] && [ "${_free_kb:-0}" -ge 6000000 ]; then
        echo '{"models":["Qwen3.5-2B-Q4_K_M"]}' > "$INSTALL_DIR/local-llm.flag" \
            && echo "[update] Lokales Sprachmodell wird eingerichtet (Download im Hintergrund)" || true
    else
        echo "[update] Lokales Sprachmodell übersprungen: zu wenig Arbeitsspeicher (${_mem_kb} kB) oder Platz (${_free_kb} kB)"
    fi
fi

# Auf tatsächliche Erreichbarkeit warten statt sofort "fertig" zu melden — der Container-
# Prozess läuft laut docker compose zwar schon, aber die FastAPI-App braucht danach noch
# ein paar Sekunden zum Hochfahren (App-Init, DB-Verbindung). Die Admin-Oberfläche wartet
# auf "Abgeschlossen" im Log, das soll erst erscheinen wenn die API wirklich antwortet.
_health_ok=0
for _i in $(seq 1 60); do
    if curl -sk -o /dev/null --max-time 2 https://localhost:8000/status 2>/dev/null; then
        _health_ok=1
        break
    fi
    sleep 1
done
if [ "$_health_ok" = "1" ]; then
    RESULT=aktuell
    REASON=""
    if [ "${SKIPPED:-0}" = "1" ]; then RESULT=uebersprungen; REASON="Neue Fassung ist hier schon ${_bad_n}-mal gescheitert"
    elif [ "$TARGET" != "$PREV" ]; then RESULT=aktualisiert; fi
    echo "[update] Container erreichbar: $(date)"
    echo "[update] Abgeschlossen: $(date)"
else
    REASON="Erika antwortet nach dem Update nicht"
    echo "[update] WARNUNG: Container nach 60s immer noch nicht erreichbar — moeglicher Startfehler, bitte Logs prüfen: $(date)"
fi

# ── Ab hier reine Hintergrund-Wartung — läuft absichtlich NACH "Abgeschlossen",
# damit sie den von der Admin-Oberfläche sichtbaren Update-Status nicht mehr blockiert. ──

# Support-Zugang der Fernwartung (support/install-support-access.sh) als root
# einrichten. Der Update-Lauf selbst hat kein root; der Hilfscontainer aus dem
# schon vorhandenen robot-core-Image (kein Download) wechselt per nsenter in
# den Host. Das Skript prüft selbst, ob schon alles aktuell ist, und rollt die
# SSH-Konfiguration bei Fehlern zurück. Nicht, wenn die Fernwartung im Admin
# ausgeschaltet ist.
if [ "$_health_ok" = "1" ] && [ -f "$INSTALL_DIR/support/install-support-access.sh" ]; then
    _rm_status=$(curl -sk --max-time 5 https://localhost:8000/remote-maintenance/status 2>/dev/null || true)
    _dev_id=$(docker exec robot-core cat /data/device_id 2>/dev/null | tr -d '[:space:]' || true)
    _img=$(docker inspect robot-core --format '{{.Config.Image}}' 2>/dev/null || true)
    if echo "$_rm_status" | grep -q '"enabled":true' && [ -n "$_dev_id" ] && [ -n "$_img" ]; then
        timeout 300 docker run --rm --privileged --pid=host --net=host --entrypoint /usr/bin/nsenter "$_img" \
            -t 1 -m -u -i -n -p -- /bin/bash "$INSTALL_DIR/support/install-support-access.sh" \
            "$_dev_id" "$INSTALL_DIR/support/erika-support-ca.pub" \
            || echo "[update] WARNUNG: Support-Zugang nicht eingerichtet: $(date)"
    fi
fi

# Verwaiste Images + Build-Cache aufräumen
# -a: auch unbenutzte Images MIT Namen (z.B. ein altes robot-core-test-Image,
# 2 GB) — "prune -f" allein löscht nur namenlose. Laufende Container behalten
# ihr Image immer; die 7-Tage-Grenze schützt frisch gebaute Images.
docker image prune -af --filter "until=168h"
docker builder prune --reserved-space=1GB -f 2>/dev/null || true
docker system df 2>/dev/null || true
