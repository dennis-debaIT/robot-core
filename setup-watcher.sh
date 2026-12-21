#!/bin/bash
# Überwacht Setup-Flags und führt Host-Aktionen aus.
# Wird beim Boot automatisch gestartet (@reboot cron).
# Kein "set -e": Der Wächter ist eine Endlosschleife. Ein einzelner
# fehlschlagender Befehl (z. B. cp ohne Treffer) beendete ihn sonst, und WLAN,
# Hostname, TTS und Drucker wurden bis zum nächsten Neustart nicht mehr verarbeitet.
INSTALL_DIR="$(cd "$(dirname "$0")" && pwd)"

log() { echo "[setup-watcher] $1" >> "$INSTALL_DIR/setup-watcher.log" 2>&1; }

# KEY=Wert in .env setzen, ohne sed: Werte mit | & / oder Zeilenumbruch
# (z. B. Passwörter) machten sed kaputt bzw. verfälschten die Datei.
_env_set() {
    python3 - "$INSTALL_DIR/.env" "$1" "$2" <<'PY' || log "Konnte $2 nicht in .env setzen"
import os, sys
path, key, val = sys.argv[1], sys.argv[2], sys.argv[3]
val = val.replace("\r", " ").replace("\n", " ")
try:
    with open(path, encoding="utf-8") as f:
        lines = f.read().splitlines()
except FileNotFoundError:
    lines = []
out, done = [], False
for line in lines:
    if line.startswith(key + "="):
        if not done:
            out.append(f"{key}={val}")
            done = True
        continue
    out.append(line)
if not done:
    out.append(f"{key}={val}")
tmp = path + ".tmp"
with open(tmp, "w", encoding="utf-8") as f:
    f.write("\n".join(out) + "\n")
if os.path.exists(path):
    os.chmod(tmp, os.stat(path).st_mode & 0o7777)
os.replace(tmp, path)
PY
}

# WiFi-Scan alle 15 Sekunden erneuern
_wifi_scan() {
    # JSON per Python: nmcli -t maskiert ":" im Namen als "\:", und Namen mit
    # " oder \ ergaben vorher kaputtes JSON ("Scan nicht verfügbar").
    nmcli -t -f SSID,SIGNAL,SECURITY dev wifi list 2>/dev/null | python3 -c '
import json, re, sys
nets = []
for line in sys.stdin:
    parts = re.split(r"(?<!\\):", line.rstrip("\n"))
    if len(parts) < 3:
        continue
    ssid = parts[0].replace("\\:", ":").replace("\\\\", "\\")
    if not ssid:
        continue
    try:
        sig = int(parts[1])
    except ValueError:
        sig = 0
    nets.append({"ssid": ssid, "signal": sig, "security": ":".join(parts[2:])})
nets.sort(key=lambda n: -n["signal"])
print(json.dumps({"networks": nets[:30]}))
' > "$INSTALL_DIR/wifi-scan.json.tmp" 2>/dev/null \
        && mv "$INSTALL_DIR/wifi-scan.json.tmp" "$INSTALL_DIR/wifi-scan.json" \
        || rm -f "$INSTALL_DIR/wifi-scan.json.tmp"
}

_last_wifi_scan=0

while true; do
    now=$(date +%s)

    # Host-IP für den Container bereitstellen
    _host_ip=$(hostname -I 2>/dev/null | awk '{print $1}')
    [ -n "$_host_ip" ] && echo "$_host_ip" > "$INSTALL_DIR/host-ip.txt" 2>/dev/null || true

    # WiFi-Scan alle 15s
    if [ $((now - _last_wifi_scan)) -ge 15 ]; then
        _wifi_scan
        _last_wifi_scan=$now
    fi

    # Zeitzone setzen
    if grep -q '"timezone"' "$INSTALL_DIR/timezone.flag" 2>/dev/null; then
        tz=$(python3 -c "import sys,json; print(json.load(sys.stdin).get('timezone',''))" < "$INSTALL_DIR/timezone.flag" 2>/dev/null || true)
        echo '{}' > "$INSTALL_DIR/timezone.flag"
        if [ -n "$tz" ]; then
            timedatectl set-timezone "$tz" 2>/dev/null && log "Zeitzone gesetzt: $tz" || log "Zeitzone fehlgeschlagen: $tz"
            # Auch in .env aktualisieren für Docker-Container
            _env_set "TZ" "$tz"
        fi
    fi

    # Hostname setzen
    if grep -q '"hostname"' "$INSTALL_DIR/hostname.flag" 2>/dev/null; then
        hn=$(python3 -c "import sys,json; print(json.load(sys.stdin).get('hostname',''))" < "$INSTALL_DIR/hostname.flag" 2>/dev/null || true)
        echo '{}' > "$INSTALL_DIR/hostname.flag"
        if [ -n "$hn" ]; then
            hostnamectl set-hostname "$hn" 2>/dev/null && log "Hostname gesetzt: $hn" || log "Hostname fehlgeschlagen: $hn"
        fi
    fi

    # WLAN konfigurieren
    if grep -q '"ssid"' "$INSTALL_DIR/wlan.flag" 2>/dev/null; then
        ssid=$(python3 -c "import sys,json; d=json.load(sys.stdin); print(d.get('ssid',''))" < "$INSTALL_DIR/wlan.flag" 2>/dev/null || true)
        pass=$(python3 -c "import sys,json; d=json.load(sys.stdin); print(d.get('password',''))" < "$INSTALL_DIR/wlan.flag" 2>/dev/null || true)
        echo '{}' > "$INSTALL_DIR/wlan.flag"
        if [ -n "$ssid" ]; then
            log "Verbinde mit WLAN: $ssid"
            if [ -n "$pass" ]; then
                nmcli dev wifi connect "$ssid" password "$pass" 2>/dev/null && log "WLAN verbunden: $ssid" || log "WLAN fehlgeschlagen: $ssid"
            else
                nmcli dev wifi connect "$ssid" 2>/dev/null && log "WLAN verbunden: $ssid" || log "WLAN fehlgeschlagen: $ssid"
            fi
        fi
    fi

    # HA installieren
    if grep -q '"requested_at"' "$INSTALL_DIR/ha-install.flag" 2>/dev/null; then
        echo '{}' > "$INSTALL_DIR/ha-install.flag"
        log "Starte Home Assistant Installation…"
        cd "$INSTALL_DIR"
        docker compose --profile ha up -d homeassistant >> "$INSTALL_DIR/setup-watcher.log" 2>&1 || log "HA-Start fehlgeschlagen"
        # HACS installieren sobald HA bereit
        sleep 30
        for i in $(seq 1 30); do
            if curl -sk "http://localhost:8123/api/" &>/dev/null; then
                # Ab HA 2026.11 ist der Marketplace eingebaut und HACS läuft nicht mehr
                ha_ver=$(docker exec homeassistant python3 -c "from homeassistant.const import __version__ as v; print(v)" 2>/dev/null || echo "")
                if [ -n "$ha_ver" ] && printf '%s\n' "2026.11" "$ha_ver" | sort -V -C; then
                    log "HA $ha_ver bereit — Community-Integrationen über den eingebauten Marketplace, kein HACS nötig"
                    break
                fi
                log "HA bereit — installiere HACS"
                docker exec homeassistant bash -c "wget -q -O - https://get.hacs.xyz | bash -" \
                    >> "$INSTALL_DIR/setup-watcher.log" 2>&1 \
                    && docker restart homeassistant \
                    && log "HACS installiert" || log "HACS fehlgeschlagen"
                break
            fi
            sleep 10
        done
    fi

    # Komponenten installieren (custom_components Download)
    if grep -q '"components"' "$INSTALL_DIR/components.flag" 2>/dev/null; then
        components=$(python3 -c "import sys,json; print(' '.join(json.load(sys.stdin).get('components',[])))" < "$INSTALL_DIR/components.flag" 2>/dev/null || true)
        echo '{}' > "$INSTALL_DIR/components.flag"
        log "Installiere Komponenten: $components"
        mkdir -p "$INSTALL_DIR/ha_config/custom_components"
        for comp in $components; do
            case "$comp" in
                ring_mqtt)
                    log "Installiere ring-mqtt..."
                    curl -sfSL -o /tmp/ring-mqtt.zip \
                        "https://github.com/tsightler/ring-mqtt/releases/latest/download/ring-mqtt.zip" 2>/dev/null \
                        && unzip -q -o /tmp/ring-mqtt.zip -d /tmp/ring-mqtt-extract 2>/dev/null \
                        && cp -r /tmp/ring-mqtt-extract/custom_components/ring_mqtt "$INSTALL_DIR/ha_config/custom_components/" 2>/dev/null \
                        && log "ring-mqtt installiert" || log "ring-mqtt fehlgeschlagen"
                    ;;
                dreame_vacuum)
                    log "Installiere Dreame Vacuum..."
                    curl -sfSL -o /tmp/dreame.zip \
                        "https://github.com/Tasshack/dreame-vacuum/releases/latest/download/dreame_vacuum.zip" 2>/dev/null \
                        && unzip -q -o /tmp/dreame.zip -d "$INSTALL_DIR/ha_config/custom_components/dreame_vacuum" 2>/dev/null \
                        && log "Dreame installiert" || log "Dreame fehlgeschlagen"
                    ;;
                worxlandroid)
                    log "Installiere Worx Landroid..."
                    curl -sfSL -o /tmp/worx.zip \
                        "https://github.com/lubeda/EcovacsHomeassistant/releases/latest/download/worxlandroid.zip" 2>/dev/null \
                        && unzip -q -o /tmp/worx.zip -d "$INSTALL_DIR/ha_config/custom_components/worxlandroid" 2>/dev/null \
                        && log "Worx installiert" || log "Worx fehlgeschlagen"
                    ;;
                volkswagen_we_connect)
                    log "Installiere VW WeConnect..."
                    curl -sfSL -o /tmp/vw.zip \
                        "https://github.com/mitch-dc/ha-vwsfriend/archive/refs/heads/main.zip" 2>/dev/null \
                        && unzip -q -o /tmp/vw.zip -d /tmp/vw-extract 2>/dev/null \
                        && cp -r /tmp/vw-extract/*/custom_components/* "$INSTALL_DIR/ha_config/custom_components/" 2>/dev/null \
                        && log "VW installiert" || log "VW fehlgeschlagen"
                    ;;
            esac
        done
        # HA neu starten damit neue Komponenten geladen werden
        docker restart homeassistant >> "$INSTALL_DIR/setup-watcher.log" 2>&1 || true
        log "Komponenten-Installation abgeschlossen"
    fi

    # Drucker-Bridge starten
    if grep -q '"requested_at"' "$INSTALL_DIR/printer-start.flag" 2>/dev/null; then
        _printer_ip=$(python3 -c "import sys,json; d=json.load(sys.stdin); print(d.get('printer_ip',''))" < "$INSTALL_DIR/printer-start.flag" 2>/dev/null || true)
        _mqtt_host=$(python3 -c "import sys,json; d=json.load(sys.stdin); print(d.get('mqtt_host',''))" < "$INSTALL_DIR/printer-start.flag" 2>/dev/null || true)
        _mqtt_port=$(python3 -c "import sys,json; d=json.load(sys.stdin); print(d.get('mqtt_port',1883))" < "$INSTALL_DIR/printer-start.flag" 2>/dev/null || true)
        echo '{}' > "$INSTALL_DIR/printer-start.flag"
        if [ -n "$_printer_ip" ] && [ -n "$_mqtt_host" ]; then
            log "Starte Anycubic-Bridge (Drucker: $_printer_ip, MQTT: $_mqtt_host:$_mqtt_port)..."
            # Env-Vars in .env setzen (grep prüft ob Zeile existiert, dann sed oder append)
            _set_env() { _env_set "$1" "$2"; }
            _mqtt_user=$(python3 -c "import sys,json; d=json.load(sys.stdin); print(d.get('mqtt_user',''))" < "$INSTALL_DIR/printer-start.flag" 2>/dev/null || true)
            _mqtt_pass=$(python3 -c "import sys,json; d=json.load(sys.stdin); print(d.get('mqtt_pass',''))" < "$INSTALL_DIR/printer-start.flag" 2>/dev/null || true)
            _set_env "ANYCUBIC_S1_IP"       "$_printer_ip"
            _set_env "ANYCUBIC_MQTT_HOST"   "$_mqtt_host"
            _set_env "ANYCUBIC_MQTT_PORT"   "$_mqtt_port"
            _set_env "ANYCUBIC_MQTT_USER"   "$_mqtt_user"
            _set_env "ANYCUBIC_MQTT_PASS"   "$_mqtt_pass"
            cd "$INSTALL_DIR"
            docker compose --profile printer up -d anycubic-bridge >> "$INSTALL_DIR/setup-watcher.log" 2>&1 \
                && log "Anycubic-Bridge gestartet" || log "Anycubic-Bridge fehlgeschlagen"
        else
            log "Anycubic-Bridge: Drucker-IP oder MQTT-Host fehlt"
        fi
    fi

    # Sherpa-ONNX TTS-Modell herunterladen und aktivieren (Download muss auf
    # dem Host laufen, /models ist read-only in den Container gemountet)
    if grep -q '"model_id"' "$INSTALL_DIR/tts-model.flag" 2>/dev/null; then
        _model_id=$(python3 -c "import sys,json; print(json.load(sys.stdin).get('model_id',''))" < "$INSTALL_DIR/tts-model.flag" 2>/dev/null || true)
        echo '{}' > "$INSTALL_DIR/tts-model.flag"
        case "$_model_id" in
            kerstin-low)               _tts_label="Kerstin" ;;
            thorsten_emotional-medium) _tts_label="Thorsten_Emotional" ;;
            thorsten-high)             _tts_label="Thorsten" ;;
            eva_k-x_low)               _tts_label="Eva" ;;
            ramona-low)                _tts_label="Ramona" ;;
            dii-high)                  _tts_label="Dii" ;;
            miro-high)                 _tts_label="Miro" ;;
            erika)                     _tts_label="Erika" ;;   # Supertonic 3, Sprecher 1
            *)                         _tts_label="" ;;
        esac
        if [ -z "$_tts_label" ]; then
            [ -n "$_model_id" ] && log "TTS-Modell unbekannt: $_model_id"
        else
            log "Lade TTS-Modell: $_model_id..."
            _set_env_tts() { _env_set "$1" "$2"; }
            _tts_dir="$INSTALL_DIR/models/tts"
            _tmp_tar="/tmp/tts-${_model_id}.tar.bz2"
            _extract_dir="/tmp/tts-extract-${_model_id}"
            mkdir -p "$_tts_dir"
            if [ "$_model_id" = "erika" ]; then
                # Supertonic 3 (eigene Dateien, eigener Ordner; Piper-Modell bleibt liegen)
                _st_name="sherpa-onnx-supertonic-3-tts-int8-2026-05-11"
                if curl -sfSL -o "$_tmp_tar" \
                    "https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/${_st_name}.tar.bz2" \
                    && rm -rf "$_extract_dir" && mkdir -p "$_extract_dir" \
                    && tar xjf "$_tmp_tar" --strip-components=1 -C "$_extract_dir" 2>/dev/null \
                    && [ -f "$_extract_dir/tts.json" ]; then
                    rm -rf "$_tts_dir/supertonic.new" && cp -r "$_extract_dir" "$_tts_dir/supertonic.new" \
                        && rm -rf "$_tts_dir/supertonic" && mv "$_tts_dir/supertonic.new" "$_tts_dir/supertonic"
                    _set_env_tts "ROBOT_TTS_PROVIDER"       "sherpa_onnx"
                    _set_env_tts "ROBOT_TTS_VOICE_LABEL"    "Erika"
                    _set_env_tts "ROBOT_TTS_SUPERTONIC_DIR" "/models/tts/supertonic"
                    _set_env_tts "ROBOT_TTS_SPEAKER_ID"     "1"
                    _set_env_tts "ROBOT_TTS_SPEED"          "1.1"
                    _set_env_tts "ROBOT_TTS_NUM_STEPS"      "8"
                    _set_env_tts "ROBOT_TTS_NUM_THREADS"    "4"   # auf erika schneller als 6 (0,8 s statt 1,15 s)
                    cd "$INSTALL_DIR"
                    docker compose up -d robot-core >> "$INSTALL_DIR/setup-watcher.log" 2>&1 \
                        && log "TTS-Modell aktiviert: $_model_id" || log "TTS-Neustart fehlgeschlagen"
                else
                    log "TTS-Modell-Download/Entpacken fehlgeschlagen: $_model_id"
                fi
                rm -rf "$_extract_dir" "$_tmp_tar"
            elif curl -sfSL -o "$_tmp_tar" \
                "https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/vits-piper-de_DE-${_model_id}.tar.bz2"; then
                rm -rf "$_extract_dir"; mkdir -p "$_extract_dir"
                if tar xjf "$_tmp_tar" --strip-components=1 -C "$_extract_dir" 2>/dev/null; then
                    # Vorheriges Modell sichern statt überschreiben (Sicherheitsnetz)
                    if [ -f "$_tts_dir/model.onnx" ]; then
                        _prev_dir="$_tts_dir/_previous_$(date +%s)"
                        mkdir -p "$_prev_dir"
                        mv "$_tts_dir"/model.onnx "$_tts_dir"/model.onnx.json "$_tts_dir"/tokens.txt "$_prev_dir/" 2>/dev/null || true
                    fi
                    cp "$_extract_dir"/de_DE-*.onnx.json "$_tts_dir/model.onnx.json" 2>/dev/null
                    for _f in "$_extract_dir"/de_DE-*.onnx; do
                        [[ "$_f" == *.onnx.json ]] && continue
                        cp "$_f" "$_tts_dir/model.onnx" 2>/dev/null
                    done
                    [ -f "$_extract_dir/tokens.txt" ] && cp "$_extract_dir/tokens.txt" "$_tts_dir/tokens.txt"
                    [ -d "$_extract_dir/espeak-ng-data" ] && cp -r "$_extract_dir/espeak-ng-data" "$_tts_dir/"
                    _set_env_tts "ROBOT_TTS_PROVIDER"    "sherpa_onnx"
                    _set_env_tts "ROBOT_TTS_VOICE_LABEL" "$_tts_label"
                    _set_env_tts "ROBOT_TTS_VITS_MODEL"  "/models/tts/model.onnx"
                    _set_env_tts "ROBOT_TTS_SUPERTONIC_DIR" ""   # zurück von "Erika" (Supertonic) auf Piper
                    _set_env_tts "ROBOT_TTS_SPEAKER_ID"  "0"
                    _set_env_tts "ROBOT_TTS_TOKENS"      "/models/tts/tokens.txt"
                    _set_env_tts "ROBOT_TTS_DATA_DIR"    "/models/tts/espeak-ng-data"
                    cd "$INSTALL_DIR"
                    docker compose up -d robot-core >> "$INSTALL_DIR/setup-watcher.log" 2>&1 \
                        && log "TTS-Modell aktiviert: $_model_id" || log "TTS-Neustart fehlgeschlagen"
                else
                    log "TTS-Modell entpacken fehlgeschlagen: $_model_id"
                fi
                rm -rf "$_extract_dir" "$_tmp_tar"
            else
                log "TTS-Modell-Download fehlgeschlagen: $_model_id"
            fi
        fi
    fi

    # Lokales Sprachmodell (Admin → Sprachmodell): Modelle laden und Dienst starten.
    # Nur Modelle aus dieser Tabelle, fester Stand (Revision) und Prüfsumme —
    # muss zu MODELS in backend/app/brain/local_llm.py passen.
    if grep -q -E '"(models|stop)"' "$INSTALL_DIR/local-llm.flag" 2>/dev/null; then
        _llm_flag=$(cat "$INSTALL_DIR/local-llm.flag" 2>/dev/null)
        echo '{}' > "$INSTALL_DIR/local-llm.flag"
        _llm_dir="$INSTALL_DIR/models/llm"
        mkdir -p "$_llm_dir"
        _llm_status() { printf '{"state":"%s","message":"%s","at":"%s"}\n' "$1" "$2" "$(date -Iseconds)" > "$_llm_dir/status.json"; }
        cd "$INSTALL_DIR"
        if echo "$_llm_flag" | grep -q '"stop"'; then
            rm -f "$_llm_dir/.enabled"
            touch "$_llm_dir/.disabled"     # update.sh richtet es dann nicht wieder ein
            docker compose --profile local-llm stop local-llm >> "$INSTALL_DIR/setup-watcher.log" 2>&1
            _llm_status stopped "Dienst beendet"
            log "Lokales Sprachmodell beendet"
        else
            _llm_models=$(echo "$_llm_flag" | python3 -c "import sys,json; print(' '.join(json.load(sys.stdin).get('models',[])))" 2>/dev/null || true)
            _llm_fail=""
            rm -f "$_llm_dir/.disabled"
            for _m in $_llm_models; do
                case "$_m" in
                    Qwen3.5-2B-Q4_K_M)
                        _repo=unsloth/Qwen3.5-2B-GGUF; _rev=f6d5376be1edb4d416d56da11e5397a961aca8ae
                        _sha=aaf42c8b7c3cab2bf3d69c355048d4a0ee9973d48f16c731c0520ee914699223 ;;
                    *) log "Lokales Sprachmodell unbekannt: $_m"; continue ;;
                esac
                _f="$_llm_dir/$_m.gguf"
                [ -f "$_f" ] && continue
                _llm_status loading "Lade $_m …"
                log "Lade lokales Sprachmodell $_m..."
                if curl -sfL --retry 3 -o "$_f.part" "https://huggingface.co/$_repo/resolve/$_rev/$_m.gguf" \
                    && echo "$_sha  $_f.part" | sha256sum -c --quiet; then
                    mv "$_f.part" "$_f" && log "$_m geladen"
                else
                    rm -f "$_f.part"; _llm_fail="$_m"
                    log "$_m: Download oder Prüfsumme fehlgeschlagen"
                fi
            done
            # ohne Modelldatei nichts starten — update.sh versucht es in der nächsten Nacht erneut
            if ! ls "$_llm_dir"/*.gguf > /dev/null 2>&1; then
                _llm_status error "${_llm_fail:-Modell} konnte nicht geladen werden"
            # neu starten, damit der Dienst neue Modelldateien sieht
            elif touch "$_llm_dir/.enabled" && docker compose --profile local-llm up -d local-llm >> "$INSTALL_DIR/setup-watcher.log" 2>&1 \
                && docker compose --profile local-llm restart local-llm >> "$INSTALL_DIR/setup-watcher.log" 2>&1; then
                if [ -n "$_llm_fail" ]; then _llm_status error "$_llm_fail konnte nicht geladen werden"
                else _llm_status ready "Modell geladen, Dienst gestartet"; fi
                log "Lokales Sprachmodell gestartet"
            else
                _llm_status error "Dienst konnte nicht starten"
                log "Lokales Sprachmodell: Start fehlgeschlagen"
            fi
        fi
    fi

    sleep 3
done
