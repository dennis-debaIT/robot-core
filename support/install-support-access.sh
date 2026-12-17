#!/bin/bash
# Support-Zugang (Fernwartung, Variante A: kurzlebige SSH-Zertifikate).
#
# Läuft als root auf dem HOST. update.sh startet es einmalig (und erneut, wenn
# sich VERSION ändert) über einen Hilfscontainer mit nsenter — der normale
# Update-Lauf hat keine root-Rechte.
#
# Richtet ein:
#   * Benutzer erika-support (ohne Passwort, sudo ohne Abfrage)
#   * SSH vertraut der Support-Zertifizierungsstelle (support/erika-support-ca.pub)
#   * Anmeldung nur mit Zertifikat für "support-<geräte-id>" — ein Zertifikat
#     passt also nur auf dieses eine Gerät; es gilt wenige Stunden und nur von
#     127.0.0.1/::1 (also über den Fernwartungs-Tunnel)
#
# Sicherheitsnetz: bestehende Benutzer und Logins bleiben unangetastet; die
# SSH-Konfiguration wird vor dem Neuladen mit "sshd -t" geprüft und bei einem
# Fehler zurückgerollt.
#
# Aufruf: install-support-access.sh <geräte-id> <pfad-zur-ca.pub>
set -euo pipefail

VERSION=1
DEVICE_ID="${1:-}"
CA_SRC="${2:-}"
MARKER=/etc/erika-support-access.version
USER_NAME=erika-support
CA_DST=/etc/ssh/erika-support-ca.pub
PRINC_DIR=/etc/ssh/erika_principals
DROPIN=/etc/ssh/sshd_config.d/10-erika-support.conf
LISTEN_DROPIN=/etc/ssh/sshd_config.d/11-erika-support-listen.conf
SUDOERS=/etc/sudoers.d/erika-support

log() { echo "[support-access] $*"; }

[ "$(id -u)" = 0 ] || { log "braucht root"; exit 1; }
if ! [[ "$DEVICE_ID" =~ ^[A-Za-z0-9:._-]{4,64}$ ]]; then log "ungültige Geräte-ID"; exit 1; fi
[ -s "$CA_SRC" ] || { log "CA-Schlüssel fehlt"; exit 1; }
grep -q '^ssh-ed25519 ' "$CA_SRC" || { log "CA-Schlüssel hat falsches Format"; exit 1; }

if [ "$(cat "$MARKER" 2>/dev/null || true)" = "$VERSION:$DEVICE_ID:$(sha256sum "$CA_SRC" | cut -c1-16)" ]; then
    log "aktuell, nichts zu tun"
    exit 0
fi

command -v sshd >/dev/null || [ -x /usr/sbin/sshd ] || {
    log "openssh-server fehlt — installiere"
    DEBIAN_FRONTEND=noninteractive apt-get install -y -qq openssh-server >/dev/null
}
SSHD=$(command -v sshd || echo /usr/sbin/sshd)

# SSH lief vorher nicht? Dann nur lokal lauschen — so wird durch die
# Fernwartung kein SSH im Heimnetz des Kunden geöffnet.
SSH_WAS_ACTIVE=0
if systemctl is-active --quiet ssh 2>/dev/null || systemctl is-active --quiet ssh.socket 2>/dev/null \
   || systemctl is-active --quiet sshd 2>/dev/null; then
    SSH_WAS_ACTIVE=1
fi

# 1) Benutzer
if ! id "$USER_NAME" >/dev/null 2>&1; then
    useradd -m -s /bin/bash -c "Erika Support (nur Zertifikat)" "$USER_NAME"
    log "Benutzer $USER_NAME angelegt"
fi
passwd -l "$USER_NAME" >/dev/null 2>&1 || true        # kein Passwort-Login
for g in docker adm systemd-journal video audio; do
    getent group "$g" >/dev/null && usermod -aG "$g" "$USER_NAME"
done

# 2) sudo ohne Abfrage (geprüft, bevor es aktiv wird)
TMP_SUDO=$(mktemp)
echo "$USER_NAME ALL=(ALL) NOPASSWD:ALL" > "$TMP_SUDO"
if visudo -cf "$TMP_SUDO" >/dev/null; then
    install -m 440 -o root -g root "$TMP_SUDO" "$SUDOERS"
else
    log "sudoers-Eintrag ungültig — übersprungen"
fi
rm -f "$TMP_SUDO"

# 3) SSH-Konfiguration (mit Rückfall)
BACKUP=$(mktemp -d)
for f in "$CA_DST" "$DROPIN" "$LISTEN_DROPIN" "$PRINC_DIR/$USER_NAME"; do
    [ -e "$f" ] && cp -p "$f" "$BACKUP/$(basename "$f")"
done
install -m 644 -o root -g root "$CA_SRC" "$CA_DST"
install -d -m 755 "$PRINC_DIR"
echo "support-$DEVICE_ID" > "$PRINC_DIR/$USER_NAME"
chmod 644 "$PRINC_DIR/$USER_NAME"
cat > "$DROPIN" <<EOF
# Erika-Fernwartung (support/install-support-access.sh) — nicht von Hand ändern
TrustedUserCAKeys $CA_DST
Match User $USER_NAME
    AuthorizedPrincipalsFile $PRINC_DIR/%u
    AuthorizedKeysFile none
    PasswordAuthentication no
    KbdInteractiveAuthentication no
    PubkeyAuthentication yes
EOF
chmod 644 "$DROPIN"
if [ "$SSH_WAS_ACTIVE" = 0 ]; then
    printf '# Erika-Fernwartung: SSH war aus — nur lokal (Tunnel) erreichbar\nListenAddress 127.0.0.1\nListenAddress ::1\n' > "$LISTEN_DROPIN"
    chmod 644 "$LISTEN_DROPIN"
fi
# sshd_config muss die Drop-ins einbinden (Debian/Raspberry Pi OS/Ubuntu tun das)
if ! grep -qE '^\s*Include\s+/etc/ssh/sshd_config\.d/\*\.conf' /etc/ssh/sshd_config; then
    log "sshd_config bindet sshd_config.d nicht ein — Abbruch ohne Änderung"
    rm -f "$DROPIN" "$LISTEN_DROPIN"
    for f in "$BACKUP"/*; do [ -e "$f" ] && cp -p "$f" "/etc/ssh/sshd_config.d/$(basename "$f")"; done
    exit 1
fi
mkdir -p /run/sshd
if ! "$SSHD" -t; then
    log "sshd -t meldet Fehler — rolle zurück"
    rm -f "$DROPIN" "$LISTEN_DROPIN"
    [ -e "$BACKUP/$(basename "$DROPIN")" ] && cp -p "$BACKUP/$(basename "$DROPIN")" "$DROPIN"
    [ -e "$BACKUP/$(basename "$LISTEN_DROPIN")" ] && cp -p "$BACKUP/$(basename "$LISTEN_DROPIN")" "$LISTEN_DROPIN"
    rm -rf "$BACKUP"
    exit 1
fi
rm -rf "$BACKUP"

if [ "$SSH_WAS_ACTIVE" = 1 ]; then
    systemctl try-reload-or-restart ssh 2>/dev/null || systemctl try-reload-or-restart sshd 2>/dev/null || true
else
    systemctl enable --now ssh 2>/dev/null || systemctl enable --now sshd 2>/dev/null || true
fi

echo "$VERSION:$DEVICE_ID:$(sha256sum "$CA_SRC" | cut -c1-16)" > "$MARKER"
log "eingerichtet (Version $VERSION, Principal support-$DEVICE_ID)"
