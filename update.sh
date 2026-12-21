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

# Lock-Datei: verhindert parallele Runs (z.B. durch Cron + manuellem Aufruf)
LOCKFILE="/tmp/robot-core-update.lock"
if ! mkdir "$LOCKFILE" 2>/dev/null; then
    echo "[update] Bereits aktiv, ueberspringe: $(date)" >> "$LOG"
    exit 0
fi
trap "rmdir '$LOCKFILE' 2>/dev/null || true" EXIT

# Alle Ausgaben direkt in den Log leiten — verhindert Doppelzeilen wenn
# der Cron-Aufruf (>> update.log 2>&1) stdout zusätzlich umleitet.
exec 1>>"$LOG" 2>&1

echo "[update] Starte Update: $(date)"
# SSH-Fetch (falls Key vorhanden), Fallback auf HTTPS (Public Repo, kein Token nötig).
# timeout schützt vor unbegrenztem Haengen bei Netzwerkproblemen (z.B. TLS-Handshake-
# Timeout beim GitHub-Zugriff) — ohne das konnte ein einzelner haengender Lauf die
# Admin-Oberflaeche weit ueber ihr 5-Minuten-Warten hinaus blockieren, ohne jede
# Fehlermeldung im Log.
if timeout 60 git -c safe.directory=. fetch git@github.com:dennis-debaIT/robot-core.git +main:refs/remotes/origin/main 2>&1; then
    echo "[update] Fetch via SSH"
else
    echo "[update] SSH nicht verfügbar, versuche HTTPS..."
    if ! GIT_TERMINAL_PROMPT=0 timeout 60 git -c safe.directory=. -c credential.helper= \
        fetch https://github.com/dennis-debaIT/robot-core.git +main:refs/remotes/origin/main 2>&1; then
        echo "[update] FEHLER: git fetch (HTTPS) fehlgeschlagen oder Timeout nach 60s — Update abgebrochen: $(date)"
        exit 1
    fi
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
        echo "[update] FEHLER: Stash fehlgeschlagen — Update abgebrochen, um die uncommitted Änderungen nicht zu gefährden: $(date)"
        exit 1
    fi
fi
git -c safe.directory=. reset --hard origin/main 2>&1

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
# schon selbst erlebt). 600s sind grosszuegig fuer einen echten Rebuild mit neuen
# Abhaengigkeiten; ein reiner Cache-Hit (haeufigster Fall) dauert nur Sekunden.
# robot-core zuerst und allein: der Transfermarkt-Dienst wird direkt aus einem
# fremden GitHub-Repo gebaut — war GitHub nicht erreichbar (z.B. IPv4-Ausfall,
# GitHub hat kein IPv6), brach vorher das GANZE Update samt robot-core ab.
if ! timeout 600 docker compose up -d --build robot-core 2>&1 | tail -4; then
    echo "[update] FEHLER: docker build/up (robot-core) fehlgeschlagen oder Timeout nach 600s — Update abgebrochen: $(date)"
    exit 1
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
    echo "[update] Container erreichbar: $(date)"
    echo "[update] Abgeschlossen: $(date)"
else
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
