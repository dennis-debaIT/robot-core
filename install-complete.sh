#!/bin/bash
set -e

# ── Erika Komplett-Installation ────────────────────────────
# Robot-Core (Backend) + Home Assistant + Display-Kiosk auf einer Maschine
#
# Optionen:
#   --ha=install          HA + Mosquitto hier als Container (Standard)
#   --ha=existing         vorhandenes HA im Netzwerk verbinden (URL wird gefragt)
#   --ha=none             kein HA (später im Setup-Assistenten)
#   --ha-url=URL          URL des vorhandenen HA (impliziert --ha=existing)
#   --no-kiosk            ohne Display-Kiosk (reiner Server)
#
#   curl -fsSL https://raw.githubusercontent.com/dennis-debaIT/robot-core/stabil/install-complete.sh | bash
#   oder: curl -fsSL ... -o /tmp/install.sh && sudo bash /tmp/install.sh
# ──────────────────────────────────────────────────────────

if [ "$EUID" -ne 0 ]; then
    _TMP=$(mktemp /tmp/erika-install-XXXXX.sh)
    curl -fsSL "https://raw.githubusercontent.com/dennis-debaIT/robot-core/stabil/install-complete.sh" -o "$_TMP"
    exec sudo bash "$_TMP" "$@"
fi

REAL_USER="${SUDO_USER:-$USER}"
REAL_HOME=$(getent passwd "$REAL_USER" | cut -d: -f6)
REPO="https://github.com/dennis-debaIT/robot-core.git"
INSTALL_DIR="$REAL_HOME/robot-core"
USER_NAME="$REAL_USER"

HA_MODE="install"; HA_URL=""; WITH_KIOSK=true
for _arg in "$@"; do
    case "$_arg" in
        --ha=install|--ha=existing|--ha=none) HA_MODE="${_arg#--ha=}" ;;
        --ha-url=*) HA_URL="${_arg#--ha-url=}"; HA_MODE="existing" ;;
        --no-kiosk) WITH_KIOSK=false ;;
    esac
done

RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'
CYAN='\033[0;36m'; BOLD='\033[1m'; NC='\033[0m'

info()    { echo -e "${CYAN}[erika]${NC} $1"; }
success() { echo -e "${GREEN}[✓]${NC} $1"; }
warn()    { echo -e "${YELLOW}[!]${NC} $1"; }
error()   { echo -e "${RED}[✗]${NC} $1"; exit 1; }
step()    { echo -e "\n${BOLD}── $1 ──${NC}"; }

echo -e "${BOLD}"
echo "  ███████╗██████╗ ██╗██╗  ██╗ █████╗ "
echo "  ██╔════╝██╔══██╗██║██║ ██╔╝██╔══██╗"
echo "  █████╗  ██████╔╝██║█████╔╝ ███████║"
echo "  ██╔══╝  ██╔══██╗██║██╔═██╗ ██╔══██║"
echo "  ███████╗██║  ██║██║██║  ██╗██║  ██║"
echo "  ╚══════╝╚═╝  ╚═╝╚═╝╚═╝  ╚═╝╚═╝  ╚═╝"
echo -e "${NC}  Komplett-Installation (Robot-Core + Home Assistant + Display)"
echo ""

# ── Home Assistant: Zugang einmal vorab abfragen ───────────
# Damit der Rest unbeaufsichtigt durchläuft. Das Passwort wird nur für die
# Anmeldung bei HA benutzt (Erika erzeugt sich daraus einen eigenen Token)
# und nirgends gespeichert.
HA_USER=""; HA_PASS=""
_tty_ok() { [ -r /dev/tty ] && [ -w /dev/tty ] && ( : </dev/tty ) 2>/dev/null; }
if [ "$HA_MODE" != "none" ]; then
    if _tty_ok; then
        echo -e "${BOLD}Home Assistant${NC}" >/dev/tty
        if [ "$HA_MODE" = "install" ]; then
            echo "  Home Assistant wird mitinstalliert. Lege jetzt das HA-Konto an," >/dev/tty
            echo "  mit dem du dich später in Home Assistant anmeldest." >/dev/tty
        else
            [ -n "$HA_URL" ] || { printf "  HA-Adresse (z.B. http://192.168.1.50:8123): " >/dev/tty; IFS= read -r HA_URL </dev/tty; }
            echo "  Anmeldedaten deines HA-Kontos (Administrator):" >/dev/tty
        fi
        printf "  Benutzername [admin]: " >/dev/tty; IFS= read -r HA_USER </dev/tty; HA_USER="${HA_USER:-admin}"
        while true; do
            printf "  Passwort: " >/dev/tty; IFS= read -rs HA_PASS </dev/tty; echo >/dev/tty
            if [ "$HA_MODE" = "install" ]; then
                if [ "${#HA_PASS}" -lt 8 ]; then echo "  Bitte mindestens 8 Zeichen." >/dev/tty; continue; fi
                printf "  Passwort wiederholen: " >/dev/tty; IFS= read -rs _P2 </dev/tty; echo >/dev/tty
                [ "$HA_PASS" = "$_P2" ] || { echo "  Passwörter stimmen nicht überein." >/dev/tty; continue; }
                unset _P2
            fi
            [ -n "$HA_PASS" ] && break
        done
    else
        echo "[!] Keine Eingabe möglich — Home Assistant wird nicht automatisch verbunden (später im Setup-Assistenten)."
    fi
fi

# ══════════════════════════════════════════════════════════
# TEIL 1: ROBOT-CORE (Backend)
# ══════════════════════════════════════════════════════════

# ── 1. System-Pakete ──────────────────────────────────────
step "Swap prüfen (Schutz vor OOM beim Docker-Build)"
TOTAL_RAM_MB=$(free -m | awk '/^Mem:/{print $2}')
SWAP_MB=$(free -m | awk '/^Swap:/{print $2}')
if [ "$SWAP_MB" -lt 1024 ] && [ ! -f /swapfile ]; then
    info "Wenig RAM ($TOTAL_RAM_MB MB) + kein Swap — lege 2GB Swapfile an..."
    fallocate -l 2G /swapfile 2>/dev/null || dd if=/dev/zero of=/swapfile bs=1M count=2048 status=none
    chmod 600 /swapfile
    mkswap /swapfile > /dev/null
    swapon /swapfile
    echo '/swapfile none swap sw 0 0' >> /etc/fstab
    success "Swapfile angelegt (2GB)"
else
    success "Speicher OK (RAM: ${TOTAL_RAM_MB}MB, Swap: ${SWAP_MB}MB)"
fi

step "System aktualisieren"
apt-get update -qq
apt-get install -y --no-install-recommends \
    curl git ca-certificates gnupg lsb-release openssh-client openssl sqlite3 \
    avahi-daemon cron > /dev/null
systemctl enable --now avahi-daemon > /dev/null 2>&1 || true
# cron fehlt in Minimal-Installationen (Debian netinst/Cloud-Image) — ohne ihn
# brach die Installation bei "crontab: command not found" ab, und es gäbe
# weder das nächtliche Update noch die Watcher nach einem Neustart.
systemctl enable --now cron > /dev/null 2>&1 || true
success "Pakete installiert (erreichbar als erika.local)"

# ── 2. Docker ─────────────────────────────────────────────
step "Docker installieren"
if command -v docker &>/dev/null; then
    success "Docker bereits vorhanden: $(docker --version)"
else
    info "Installiere Docker..."
    install -m 0755 -d /etc/apt/keyrings
    curl -fsSL https://download.docker.com/linux/$(. /etc/os-release && echo "$ID")/gpg \
        | gpg --dearmor -o /etc/apt/keyrings/docker.gpg
    echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] \
        https://download.docker.com/linux/$(. /etc/os-release && echo "$ID") \
        $(lsb_release -cs) stable" | tee /etc/apt/sources.list.d/docker.list > /dev/null
    apt-get update -qq
    apt-get install -y docker-ce docker-ce-cli containerd.io docker-compose-plugin > /dev/null
    usermod -aG docker "$USER_NAME"
    success "Docker installiert"
fi
systemctl enable --now docker > /dev/null 2>&1 || true

# ── 3. Repository klonen ──────────────────────────────────
step "Repository klonen"
_REPO_OK=false
if [ -d "$INSTALL_DIR/.git" ]; then
    info "Repo bereits vorhanden — aktualisiere..."
    # fetch mit "+" und reset statt eines Fast-Forward-Pulls: übersteht auch eine
    # umgeschriebene Historie, statt das Repo (samt .env) neu zu klonen
    if (cd "$INSTALL_DIR" && KANAL=$(sudo -u "$USER_NAME" git config --get erika.channel || echo stabil) \
            && sudo -u "$USER_NAME" git fetch origin "+$KANAL:refs/remotes/origin/$KANAL" \
            && sudo -u "$USER_NAME" git reset --hard "origin/$KANAL"); then
        _REPO_OK=true
        success "Repository aktualisiert"
    else
        warn "Bestehendes Repo lässt sich nicht aktualisieren (unterbrochener Klon o.ä.) — wird neu geklont"
        rm -rf "$INSTALL_DIR"
    fi
fi
if [ "$_REPO_OK" = false ]; then
    # „stabil“ = nur freigegebene Stände, siehe update.sh
    sudo -u "$USER_NAME" git clone -b "${ERIKA_KANAL:-stabil}" "$REPO" "$INSTALL_DIR"
    sudo -u "$USER_NAME" git -C "$INSTALL_DIR" config erika.channel "${ERIKA_KANAL:-stabil}"
    success "Repository geklont nach $INSTALL_DIR"
fi
chown -R "$REAL_USER:$REAL_USER" "$INSTALL_DIR"
cd "$INSTALL_DIR"

# ── 4. SSL-Zertifikat ─────────────────────────────────────
step "SSL-Zertifikat erstellen"
mkdir -p ssl
if [ ! -f ssl/cert.pem ]; then
    openssl req -x509 -newkey rsa:4096 \
        -keyout ssl/key.pem -out ssl/cert.pem \
        -days 3650 -nodes \
        -subj "/CN=erika.local" > /dev/null 2>&1
    success "Selbstsigniertes Zertifikat erstellt"
else
    success "Zertifikat bereits vorhanden"
fi

# ── 5. .env erstellen ─────────────────────────────────────
step ".env Konfiguration"
if [ ! -f .env ]; then
    cat > .env << EOF
TZ=${TZ:-Europe/Berlin}

# Home Assistant (kann auch im Admin-Panel eingetragen werden)
ROBOT_HA_URL=
ROBOT_HA_TOKEN=

# LLM (optional)
LLM_API_URL=
LLM_PROVIDER=generic
LLM_MODEL=

# TTS
ROBOT_TTS_PROVIDER=disabled

# SSH-Verzeichnis (für git-Fetch im Container)
SSH_DIR=$REAL_HOME/.ssh
EOF
    success ".env angelegt"
else
    if ! grep -q "SSH_DIR" .env; then
        echo -e "\nSSH_DIR=$REAL_HOME/.ssh" >> .env
    fi
    success ".env bereits vorhanden — unverändert"
fi

# ── 6. Update-System einrichten ───────────────────────────
step "Update-System einrichten"
cd "$INSTALL_DIR"
chmod +x update.sh reboot-watcher.sh setup-watcher.sh 2>/dev/null || true

# Falsch angelegte Verzeichnisse (Docker-Artefakte) entfernen
for _f in update.flag reboot.flag timezone.flag hostname.flag wlan.flag ha-install.flag components.flag printer-start.flag tts-model.flag local-llm.flag restore.env host-ip.txt wifi-scan.json update.log reboot.log setup-watcher.log edition; do
    [ -d "$INSTALL_DIR/$_f" ] && rm -rf "$INSTALL_DIR/$_f" || true
done
# Flag-Dateien und Logs als REAL_USER anlegen (nicht als root)
sudo -u "$REAL_USER" touch \
    "$INSTALL_DIR/update.flag" "$INSTALL_DIR/update.log" \
    "$INSTALL_DIR/reboot.flag" "$INSTALL_DIR/timezone.flag" \
    "$INSTALL_DIR/hostname.flag" "$INSTALL_DIR/wlan.flag" \
    "$INSTALL_DIR/ha-install.flag" "$INSTALL_DIR/components.flag" \
    "$INSTALL_DIR/printer-start.flag" "$INSTALL_DIR/tts-model.flag" \
    "$INSTALL_DIR/local-llm.flag" \
    "$INSTALL_DIR/restore.env" "$INSTALL_DIR/reboot.log" "$INSTALL_DIR/setup-watcher.log"
# Edition-Datei (Default community; Plus/Family setzt später der Lizenz-Check).
# Fehlt sie, legt Docker beim Mounten ein Verzeichnis "edition" an.
[ -s "$INSTALL_DIR/edition" ] || sudo -u "$REAL_USER" bash -c "echo community > \"$INSTALL_DIR/edition\""
[ -s "$INSTALL_DIR/wifi-scan.json" ] || \
    sudo -u "$REAL_USER" bash -c 'echo '"'"'{"networks":[]}'"'"' > '"\"$INSTALL_DIR/wifi-scan.json\""
sudo -u "$REAL_USER" bash -c "hostname -I | awk '{print \$1}' > \"$INSTALL_DIR/host-ip.txt\""
sudo -u "$REAL_USER" mkdir -p "$INSTALL_DIR/ha_config"
# Vorab mit korrektem Owner anlegen — sonst legt der erste "docker compose up"
# (läuft als root) das Verzeichnis an, und setup-watcher.sh (läuft als
# REAL_USER) kann später keine TTS-Modelle mehr hineinschreiben.
sudo -u "$REAL_USER" mkdir -p "$INSTALL_DIR/models/tts" "$INSTALL_DIR/models/llm"

_CRON_PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
CRON_DAILY="0 3 * * * bash $INSTALL_DIR/update.sh >> $INSTALL_DIR/update.log 2>&1"
CRON_FLAG="* * * * * grep -q requested_at $INSTALL_DIR/update.flag 2>/dev/null && echo '{}' > $INSTALL_DIR/update.flag && bash $INSTALL_DIR/update.sh >> $INSTALL_DIR/update.log 2>&1 || true"
CRON_REBOOT="@reboot bash $INSTALL_DIR/reboot-watcher.sh >> $INSTALL_DIR/reboot.log 2>&1 &"
CRON_SETUP="@reboot bash $INSTALL_DIR/setup-watcher.sh >> $INSTALL_DIR/setup-watcher.log 2>&1 &"
_CRON_TMP=$(mktemp)
(echo "HOME=$REAL_HOME"; echo "PATH=$_CRON_PATH"; echo "$CRON_DAILY"; echo "$CRON_FLAG"; echo "$CRON_REBOOT"; echo "$CRON_SETUP") > "$_CRON_TMP"
crontab -u "$REAL_USER" - < "$_CRON_TMP"
rm -f "$_CRON_TMP"
# Neustart ohne sudo-Passwort erlauben
echo "$REAL_USER ALL=(ALL) NOPASSWD: /sbin/reboot" > /etc/sudoers.d/erika-reboot
echo "$REAL_USER ALL=(ALL) NOPASSWD: /bin/rm -rf $INSTALL_DIR/*.flag, /bin/rm -rf $INSTALL_DIR/*.json, /bin/rm -rf $INSTALL_DIR/*.log, /bin/rm -rf $INSTALL_DIR/*.txt" >> /etc/sudoers.d/erika-reboot
chmod 440 /etc/sudoers.d/erika-reboot
# Watcher starten
chmod +x "$INSTALL_DIR/reboot-watcher.sh" "$INSTALL_DIR/setup-watcher.sh" 2>/dev/null || true
# Als REAL_USER starten (wie per Cron nach dem Neustart) — als root angelegte
# Dateien könnte der Watcher später nicht mehr überschreiben.
sudo -u "$REAL_USER" nohup bash "$INSTALL_DIR/reboot-watcher.sh" >> "$INSTALL_DIR/reboot.log" 2>&1 &
sudo -u "$REAL_USER" nohup bash "$INSTALL_DIR/setup-watcher.sh" >> "$INSTALL_DIR/setup-watcher.log" 2>&1 &
success "Cron-Jobs eingerichtet (inkl. Neustart-, Setup- und Update-Trigger)"

# ── 7. Container bauen und starten ────────────────────────
step "Container bauen und starten"
info "Dies kann einige Minuten dauern..."
# Gleiche Build-Variablen wie update.sh (docker-compose.yml liest sie als build args)
export GIT_HASH=$(git -c safe.directory="$INSTALL_DIR" rev-parse HEAD)
export EDITION=$(tr -d '[:space:]' < "$INSTALL_DIR/edition" 2>/dev/null)
[ -n "$EDITION" ] || EDITION=community
docker compose build robot-core transfermarkt-api
docker compose up -d robot-core transfermarkt-api
info "Warte, bis Erika antwortet..."
_UP=false
for _i in $(seq 1 60); do
    if curl -sk --max-time 3 -o /dev/null -w "%{http_code}" https://127.0.0.1:8000/health 2>/dev/null | grep -q 200; then
        _UP=true; break
    fi
    sleep 5
done
if [ "$_UP" = true ]; then
    success "Container gestartet, Erika antwortet (Edition: $EDITION)"
else
    warn "Erika antwortet noch nicht — Logs: docker compose logs --tail 50 robot-core"
fi

systemctl enable docker > /dev/null 2>&1 || true

# ── 8. Home Assistant ──────────────────────────────────────
if [ "$HA_MODE" = "install" ]; then
    step "Home Assistant installieren"
    sudo -u "$REAL_USER" mkdir -p ha_config mosquitto_config mosquitto_data mosquitto_log
    if [ ! -f mosquitto_config/mosquitto.conf ]; then
        printf '%s\n' "listener 1883" "allow_anonymous true" "persistence true" \
            "persistence_location /mosquitto/data/" "log_dest file /mosquitto/log/mosquitto.log" \
            | sudo -u "$REAL_USER" tee mosquitto_config/mosquitto.conf > /dev/null
    fi
    docker compose --profile ha up -d homeassistant mosquitto
    HA_URL="http://127.0.0.1:8123"
    success "Home Assistant + Mosquitto gestartet (erster Start dauert einige Minuten)"
fi

if [ "$HA_MODE" != "none" ] && [ -n "$HA_PASS" ] && [ -n "$HA_URL" ]; then
    step "Erika mit Home Assistant verbinden"
    info "Warte auf Home Assistant und richte den Zugang ein..."
    # Werte NUL-getrennt an python übergeben → sauberes JSON auch bei
    # Sonderzeichen im Passwort; nichts landet in Dateien oder Prozessargumenten.
    if printf '%s\0%s\0%s' "$HA_URL" "$HA_USER" "$HA_PASS" \
        | python3 -c 'import json,sys; u,n,p=sys.stdin.read().split("\0")[:3]; print(json.dumps({"url":u,"username":n,"password":p,"name":n}))' \
        | docker exec -i robot-core python -m app.services.ha_connect_service; then
        success "Erika ist mit Home Assistant verbunden"
    else
        warn "Automatische Verbindung fehlgeschlagen — im Setup-Assistenten nachholen (https://<IP>:8000/setup)"
    fi
fi
unset HA_PASS

# ══════════════════════════════════════════════════════════
# TEIL 2: DISPLAY-KIOSK
# ══════════════════════════════════════════════════════════
if [ "$WITH_KIOSK" = true ]; then

KIOSK_URL="https://localhost:8000/display"
KIOSK_USER="$USER_NAME"
KIOSK_HOME="$REAL_HOME"

step "Display-Kiosk installieren"

# ── 8. X11 + Kiosk-Pakete ────────────────────────────────
info "Installiere X11 und Kiosk-Pakete..."
DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    xserver-xorg xinit x11-xserver-utils \
    xserver-xorg-video-all xserver-xorg-input-all \
    openbox \
    unclutter \
    fonts-noto-color-emoji fonts-noto-core fonts-liberation \
    > /dev/null
success "X11-Pakete installiert"

# ── 9. VM-Grafiktreiber ───────────────────────────────────
VIRT="$(systemd-detect-virt 2>/dev/null || echo none)"
case "$VIRT" in
    oracle)
        DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
            virtualbox-guest-x11 virtualbox-guest-utils > /dev/null 2>&1 \
            && success "VirtualBox-Treiber installiert" || true ;;
    vmware)
        DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
            open-vm-tools-desktop > /dev/null 2>&1 \
            && success "VMware-Treiber installiert" || true ;;
    kvm|qemu)
        DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
            spice-vdagent > /dev/null 2>&1 \
            && success "QEMU/KVM-Treiber installiert" || true ;;
    microsoft)
        DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
            hyperv-daemons > /dev/null 2>&1 \
            && success "Hyper-V-Treiber installiert" || true ;;
esac

mkdir -p /etc/X11/xorg.conf.d
tee /etc/X11/xorg.conf.d/10-display.conf > /dev/null << 'EOF'
Section "Device"
    Identifier "Default Device"
    Driver     "modesetting"
EndSection
Section "ServerFlags"
    Option "BlankTime"   "0"
    Option "StandbyTime" "0"
    Option "SuspendTime" "0"
    Option "OffTime"     "0"
EndSection
EOF

# ── 10. Google Chrome ─────────────────────────────────────
step "Browser installieren (Chromium via Snap)"
CHROME_BIN=""

# Chromium via Snap (empfohlen für Ubuntu 24.04 — keine Sandbox-Probleme)
if ! command -v chromium &>/dev/null && ! command -v chromium-browser &>/dev/null; then
    info "Installiere Chromium..."
    if command -v snap &>/dev/null; then
        snap install chromium > /dev/null 2>&1 && success "Chromium (Snap) installiert" \
        || {
            warn "Snap fehlgeschlagen — versuche apt..."
            DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
                chromium-browser > /dev/null 2>&1 || true
        }
    else
        DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
            chromium-browser > /dev/null 2>&1 || true
    fi
fi

# Falls kein Chromium: Google Chrome als Fallback
if ! command -v chromium &>/dev/null && ! command -v chromium-browser &>/dev/null; then
    warn "Chromium nicht verfügbar — lade Google Chrome..."
    if wget -q -O /tmp/chrome.deb \
        "https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb"; then
        DEBIAN_FRONTEND=noninteractive apt-get install -y /tmp/chrome.deb > /dev/null 2>&1 \
            || apt-get install -f -y > /dev/null
        rm -f /tmp/chrome.deb
    fi
fi

CHROME_BIN="$(command -v chromium 2>/dev/null \
           || command -v chromium-browser 2>/dev/null \
           || command -v google-chrome-stable 2>/dev/null \
           || command -v google-chrome 2>/dev/null)"
[ -n "$CHROME_BIN" ] || error "Kein Browser gefunden."
success "Browser: $CHROME_BIN"

# ── 11. Openbox-Konfiguration ─────────────────────────────
step "Kiosk konfigurieren"
# Ubuntu 24.04+: AppArmor-Einschränkung für User-Namespaces aufheben (Chrome-Voraussetzung)
if [ -f /proc/sys/kernel/apparmor_restrict_unprivileged_userns ]; then
    echo "kernel.apparmor_restrict_unprivileged_userns = 0" \
        > /etc/sysctl.d/10-allow-userns.conf
    sysctl --system > /dev/null 2>&1 || true
    success "AppArmor User-Namespaces freigegeben (Ubuntu 24.04+)"
fi
mkdir -p "$KIOSK_HOME/.config/openbox"

tee /etc/X11/xorg.conf.d/20-resolution.conf > /dev/null << 'EOF'
Section "Screen"
    Identifier "Default Screen"
    DefaultDepth 24
    SubSection "Display"
        Depth 24
        Modes "1280x800"
    EndSubSection
EndSection
EOF

cat > "$KIOSK_HOME/.config/openbox/rc.xml" << 'EOF'
<?xml version="1.0" encoding="UTF-8"?>
<openbox_config xmlns="http://openbox.org/3.4/rc">
  <applications>
    <application class="*">
      <decor>no</decor>
      <maximized>yes</maximized>
    </application>
  </applications>
</openbox_config>
EOF

# Kiosk Start-Script
cat > "$KIOSK_HOME/start-kiosk.sh" << SCRIPT
#!/bin/bash
# Snap-Binaries in PATH aufnehmen (Chromium liegt in /snap/bin)
export PATH="/snap/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:\$PATH"

# X11-Authorisierung für Snap-Browser freigeben
export XAUTHORITY="\$HOME/.Xauthority"
xhost +local: 2>/dev/null || true

# Bildschirm: nie aus
xset s off
xset s noblank
xset -dpms

# Auflösung setzen
OUTPUT=\$(xrandr 2>/dev/null | grep " connected" | head -1 | awk '{print \$1}')
[ -n "\$OUTPUT" ] && xrandr --output "\$OUTPUT" --mode 1280x800 2>/dev/null || true

# Cursor: verstecken nach 3s Inaktivität (erscheint wieder beim Bewegen)
unclutter -idle 3 -root &

# Warte bis robot-core bereit ist
for i in \$(seq 1 60); do
    curl -sk --max-time 2 "${KIOSK_URL}" &>/dev/null && break
    sleep 2
done

# Chromium im Kiosk-Modus – Neustart bei Absturz
while true; do
    rm -rf /tmp/chrome-user /tmp/chrome-cache
    mkdir -p /tmp/chrome-user /tmp/chrome-cache
    "${CHROME_BIN}" \\
        --kiosk \\
        --noerrdialogs \\
        --disable-infobars \\
        --no-first-run \\
        --no-default-browser-check \\
        --ignore-certificate-errors \\
        --disable-translate \\
        --disable-sync \\
        --disk-cache-dir=/tmp/chrome-cache \\
        --user-data-dir=/tmp/chrome-user \\
        "${KIOSK_URL}" 2>/dev/null
    sleep 3
done
SCRIPT
chmod +x "$KIOSK_HOME/start-kiosk.sh"

cat > "$KIOSK_HOME/.config/openbox/autostart" << EOF
$KIOSK_HOME/start-kiosk.sh &
EOF

cat > "$KIOSK_HOME/.xinitrc" << 'EOF'
exec openbox-session
EOF

# .bash_profile: startx automatisch auf TTY1
cat > "$KIOSK_HOME/.bash_profile" << 'EOF'
[[ -z $DISPLAY && $(tty) == /dev/tty1 ]] && exec startx 2>/dev/null
EOF
# Login-Meldungen (MOTD) unterdrücken
touch "$KIOSK_HOME/.hushlogin"
success "Kiosk konfiguriert → $KIOSK_URL"

# ── 12. TTY1 Auto-Login ───────────────────────────────────
step "Auto-Login einrichten"
mkdir -p /etc/systemd/system/getty@tty1.service.d
tee /etc/systemd/system/getty@tty1.service.d/autologin.conf > /dev/null << EOF
[Service]
ExecStart=
ExecStart=-/sbin/agetty --autologin ${USER_NAME} --noclear %I \$TERM
Type=simple
EOF
systemctl daemon-reload
systemctl enable getty@tty1
systemctl disable lightdm 2>/dev/null || true
mkdir -p /etc/systemd/logind.conf.d
tee /etc/systemd/logind.conf.d/kiosk.conf > /dev/null << 'EOF'
[Login]
IdleAction=ignore
HandleLidSwitch=ignore
HandleSuspendKey=ignore
HandleHibernateKey=ignore
EOF
success "Auto-Login → $USER_NAME auf TTY1"

# ── 13. Plymouth Boot-Screen ──────────────────────────────
step "Erika Boot-Screen installieren"
if DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    plymouth plymouth-themes > /dev/null 2>&1; then

    THEME_DIR="/usr/share/plymouth/themes/erika"
    mkdir -p "$THEME_DIR"

    tee "$THEME_DIR/erika.plymouth" > /dev/null << 'EOF'
[Plymouth Theme]
Name=Erika
Description=Erika Boot Screen
ModuleName=script

[script]
ImageDir=/usr/share/plymouth/themes/erika
ScriptFile=/usr/share/plymouth/themes/erika/erika.script
EOF

    tee "$THEME_DIR/erika.script" > /dev/null << 'EOF'
Window.SetBackgroundTopColor(0.02, 0.02, 0.07);
Window.SetBackgroundBottomColor(0.03, 0.03, 0.15);
sw = Window.GetWidth(); sh = Window.GetHeight();
title_img = Image.Text("ERIKA", 1.0, 1.0, 1.0, 1.0, "Sans Bold 54");
title_spr = Sprite(title_img);
title_spr.SetX(sw / 2 - title_img.GetWidth() / 2);
title_spr.SetY(sh / 2 - title_img.GetHeight() / 2 - 50);
sub_img = Image.Text("Wird gestartet …", 0.4, 0.7, 1.0, 1.0, "Sans 17");
sub_spr = Sprite(sub_img);
sub_spr.SetX(sw / 2 - sub_img.GetWidth() / 2);
sub_spr.SetY(sh / 2 + 20);
bar_w = 320; bar_h = 5; bar_x = sw / 2 - bar_w / 2; bar_y = sh / 2 + 72;
bg_img = Image(bar_w, bar_h); bg_img.Fill(0.08, 0.08, 0.20, 1.0);
bg_spr = Sprite(bg_img); bg_spr.SetX(bar_x); bg_spr.SetY(bar_y);
fun boot_progress_cb(duration, progress) {
    w = Math.Int(bar_w * progress); if (w < 3) { w = 3; }
    bar_img = Image(w, bar_h); bar_img.Fill(0.0, 0.78, 1.0, 1.0);
    bar_spr = Sprite(bar_img); bar_spr.SetX(bar_x); bar_spr.SetY(bar_y);
}
Plymouth.SetBootProgressFunction(boot_progress_cb);
EOF

    mkdir -p /etc/plymouth
    tee /etc/plymouth/plymouthd.conf > /dev/null << 'EOF'
[Daemon]
Theme=erika
ShowDelay=0
EOF
    update-alternatives --install \
        /usr/share/plymouth/themes/default.plymouth \
        default.plymouth "$THEME_DIR/erika.plymouth" 200 2>/dev/null || true
    update-alternatives --set \
        default.plymouth "$THEME_DIR/erika.plymouth" 2>/dev/null || true
    plymouth-set-default-theme erika 2>/dev/null || true

    if [ -f /etc/default/grub ]; then
        sed -i 's/^GRUB_CMDLINE_LINUX_DEFAULT=.*/GRUB_CMDLINE_LINUX_DEFAULT="quiet splash loglevel=3"/' /etc/default/grub
        grep -q "GRUB_CMDLINE_LINUX_DEFAULT" /etc/default/grub \
            || echo 'GRUB_CMDLINE_LINUX_DEFAULT="quiet splash loglevel=3"' >> /etc/default/grub
        grep -q "^GRUB_GFXMODE" /etc/default/grub \
            || echo 'GRUB_GFXMODE=1280x800' >> /etc/default/grub
        grep -q "^GRUB_GFXPAYLOAD" /etc/default/grub \
            || echo 'GRUB_GFXPAYLOAD_LINUX=keep' >> /etc/default/grub
        update-grub > /dev/null 2>&1 || true
    fi

    if [ -d /usr/lib/dracut/modules.d/50copymods ]; then
        mkdir -p /etc/dracut.conf.d
        echo 'omit_dracutmodules+=" copymods"' > /etc/dracut.conf.d/no-copymods.conf
        dracut --force > /dev/null 2>&1 || true
    fi

    # VM-Grafiktreiber früh ins Initramfs einbinden, sonst findet Plymouth
    # keinen Framebuffer und der Splash bleibt schwarz. Welcher Treiber
    # greift hängt vom Hypervisor/Display-Typ ab — alle einzubinden ist
    # ungefährlich, ein nicht vorhandenes virtuelles Gerät bleibt inaktiv.
    if grep -qi "microsoft\|hyper-v" /sys/class/dmi/id/sys_vendor 2>/dev/null || \
       grep -qi "microsoft\|hypervisor" /proc/cpuinfo 2>/dev/null; then
        info "Hyper-V erkannt — hyperv_drm ins Initramfs einbinden"
        grep -q "^hyperv_drm\$" /etc/initramfs-tools/modules 2>/dev/null || \
            echo "hyperv_drm" >> /etc/initramfs-tools/modules
    fi
    if grep -qi "qemu" /sys/class/dmi/id/sys_vendor 2>/dev/null || \
       grep -qi "qemu\|standard pc" /sys/class/dmi/id/product_name 2>/dev/null; then
        info "QEMU/KVM erkannt (z.B. Proxmox) — Grafiktreiber ins Initramfs einbinden"
        for mod in bochs_drm qxl virtio_gpu; do
            grep -q "^${mod}\$" /etc/initramfs-tools/modules 2>/dev/null || \
                echo "$mod" >> /etc/initramfs-tools/modules
        done
    fi

    update-initramfs -u -k all > /dev/null 2>&1 || true
    success "Boot-Screen 'Erika' aktiviert"
else
    warn "Plymouth nicht verfügbar — kein Boot-Screen"
fi

fi  # WITH_KIOSK

# ── Fertig ────────────────────────────────────────────────
IP=$(hostname -I | awk '{print $1}')
echo ""
echo -e "${GREEN}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
echo -e "${BOLD}  Erika ist einsatzbereit!${NC}"
echo ""
echo -e "  Web-Interface:   ${CYAN}https://${IP}:8000${NC}"
echo -e "  Admin-Panel:     ${CYAN}https://${IP}:8000/local-admin${NC}"
echo -e "  Setup-Wizard:    ${CYAN}https://localhost:8000/setup${NC} (erscheint beim ersten Start)"
echo -e "  Display-Kiosk:   ${CYAN}https://localhost:8000/display${NC} (nach Setup automatisch)"
[ "$HA_MODE" = "install" ] && echo -e "  Home Assistant:  ${CYAN}http://${IP}:8123${NC}"
[ -n "$CHROME_BIN" ] && echo -e "  Browser:         ${CYAN}${CHROME_BIN}${NC}"
[ -n "${VIRT:-}" ] && echo -e "  VM-Typ:          ${CYAN}${VIRT}${NC}"
echo ""
echo -e "  ${YELLOW}Hinweis:${NC} Browser-Warnung beim SSL-Zertifikat ist normal."
echo ""
if ! groups "$USER_NAME" 2>/dev/null | grep -q docker; then
    warn "Bitte neu einloggen damit Docker ohne sudo funktioniert"
fi
echo -e "  ${YELLOW}Jetzt neu starten:${NC}  ${BOLD}sudo reboot${NC}"
echo -e "${GREEN}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
echo ""
