#!/bin/bash
###############################################################################
# Salah-e-Waqt hands-off setup — runs on the Pi's first boot.
# The Pi Deployer puts this folder on the SD card's boot partition
# (/boot/firmware/salah-setup). cloud-init installs and starts this service.
# Progress is shown on the TV (tty1). Safe to re-run: if setup fails, the
# next restart tries again.
###############################################################################
set -u
SRC=/boot/firmware/salah-setup
WORK=/root/salah-setup
PI_HOME=/home/pi
PIWORK=$PI_HOME/.salah-setup
PROJECT_DIR=$PI_HOME/my-application
LOG=/var/log/salah-setup.log
DONE=/var/lib/salah-setup.done
TTY=/dev/tty1

[ -f "$DONE" ] && exit 0

# 1. Move the payload (it holds passwords) off the FAT boot partition at once
if [ -d "$SRC" ]; then
    install -d -m 700 "$WORK"
    cp -a "$SRC/." "$WORK/"
    rm -rf "$SRC"
    sync
fi
if [ ! -f "$WORK/setup.env" ]; then
    echo "Salah-e-Waqt setup: no payload found, nothing to do" >> "$LOG"
    exit 0
fi
set -a; . "$WORK/setup.env"; set +a

# ---------------------------------------------------------------- TV screen
STAGES=(internet connect packages clone python mosque network security rtc kiosk tv email)
declare -A LABEL=(
  [internet]="Connect to internet"      [connect]="Raspberry Pi Connect"
  [packages]="Install packages"         [clone]="Install display app"
  [python]="Python environment"         [mosque]="Masjid details"
  [network]="Wi-Fi and hotspot"         [security]="Security (USB lock)"
  [rtc]="Clock module"                  [kiosk]="Display autostart"
  [tv]="TV schedule"                    [email]="Completion email")
declare -A STATE
CURRENT=""
NOTE=""

tv_init() {
    chvt 1 2>/dev/null || true
    for f in /usr/share/consolefonts/Uni3-TerminusBold32x16.psf.gz /usr/share/consolefonts/Lat15-TerminusBold32x16.psf.gz; do
        [ -f "$f" ] && setfont -C "$TTY" "$f" 2>/dev/null && break
    done
    setterm --term linux --blank 0 --powerdown 0 --cursor off > "$TTY" 2>/dev/null || true
}

draw() {
    chvt 1 2>/dev/null || true   # a newly installed login screen must not hide progress
    {
        printf '\033[2J\033[H'
        printf '\033[1;32m  Salah-e-Waqt display setup\033[0m\n'
        printf '  Masjid: %s (%s)\n\n' "${MOSQUE_NAME:-}" "${MOSQUE_CODE:-}"
        for s in "${STAGES[@]}"; do
            case "${STATE[$s]:-}" in
                ok)   printf '  \033[1;32m[ OK ]\033[0m %s\n' "${LABEL[$s]}" ;;
                run)  printf '  \033[1;33m[ .. ]\033[0m %s\n' "${LABEL[$s]}" ;;
                warn) printf '  \033[1;33m[ !! ]\033[0m %s\n' "${LABEL[$s]}" ;;
                fail) printf '  \033[1;31m[FAIL]\033[0m %s\n' "${LABEL[$s]}" ;;
                *)    printf '  \033[2m[    ] %s\033[0m\n' "${LABEL[$s]}" ;;
            esac
        done
        printf '\n  %s\n' "$NOTE"
        printf '\n  \033[2mKeep the power on. This takes 30-40 minutes.\033[0m\n'
    } > "$TTY" 2>/dev/null
}

stage() {   # stage <id> — marks the previous stage done, this one running
    [ -n "$CURRENT" ] && [ "${STATE[$CURRENT]:-}" = "run" ] && STATE[$CURRENT]=ok
    CURRENT="$1"; STATE[$1]=run; draw
}

fail_screen() {
    [ -n "$CURRENT" ] && STATE[$CURRENT]=fail
    NOTE=$'\033[1;31mSetup stopped: '"$1"$'\033[0m\n  Restart the Pi to try again. If it fails again, send a photo of this screen.'
    draw
    { printf '\n  Last lines of the log:\n'; tail -n 8 "$LOG" | cut -c1-90 | sed 's/^/    /'; } > "$TTY" 2>/dev/null
    exit 1
}

tv_init
echo "==== $(date) setup start" >> "$LOG"

# ---------------------------------------------------------------- internet
stage internet
n=0
until curl -fsS --max-time 8 -o /dev/null https://deb.debian.org/debian/ 2>>"$LOG"; do
    n=$((n+1))
    NOTE="Waiting for internet - turn ON the phone hotspot \"${WIFI_SSID:-salah-e-waqt}\" (open, with mobile data)"
    draw; sleep 5
done
NOTE=""

# ---------------------------------------------------------------- Pi Connect
stage connect
CONNECT_OK=0
if [ -s "$WORK/connect.key" ]; then
    KEY=$(tr -d '\r\n' < "$WORK/connect.key")
    CDIR=$PI_HOME/.config/com.raspberrypi.connect
    install -o pi -g pi -m 700 -d "$PI_HOME/.config" "$CDIR"
    if [[ "$KEY" == rpdev_* ]]; then
        printf '{"accessToken":"%s","vncDisabled":false,"shellDisabled":false}\n' "$KEY" > "$CDIR/state.json"
        chown pi:pi "$CDIR/state.json"; chmod 600 "$CDIR/state.json"
    else
        printf '%s\n' "$KEY" > "$CDIR/auth.key"
        chown pi:pi "$CDIR/auth.key"; chmod 600 "$CDIR/auth.key"
    fi
    U=$PI_HOME/.config/systemd/user
    install -o pi -g pi -m 700 -d "$U/default.target.wants" "$U/rpi-connect.service.wants"
    for unit in rpi-connect.service:default.target.wants rpi-connect-signin.path:rpi-connect.service.wants rpi-connect-wayvnc.service:rpi-connect.service.wants; do
        name=${unit%%:*}; dir=${unit##*:}
        src=/usr/lib/systemd/user/$name; [ -f "$src" ] || src=/lib/systemd/user/$name
        [ -f "$src" ] && ln -sf "$src" "$U/$dir/$name"
    done
    chown -R pi:pi "$PI_HOME/.config/systemd"
    loginctl enable-linger pi 2>>"$LOG" || true
    sleep 2
    systemctl --quiet --user --machine=pi@.host daemon-reload 2>>"$LOG" || true
    for name in rpi-connect.service rpi-connect-signin.path rpi-connect-wayvnc.service; do
        systemctl --quiet --user --machine=pi@.host start "$name" 2>>"$LOG" || true
    done
    for i in $(seq 1 24); do
        if sudo -u pi XDG_RUNTIME_DIR=/run/user/$(id -u pi) rpi-connect status 2>>"$LOG" | grep -qi "signed in: yes"; then
            CONNECT_OK=1; break
        fi
        sleep 5
    done
    if [ "$CONNECT_OK" = 1 ]; then STATE[connect]=ok; else STATE[connect]=warn; NOTE="Pi Connect not signed in (key expired?) - setup continues"; fi
else
    STATE[connect]=warn; NOTE="No Pi Connect key given - skipped"
fi
sudo -u pi XDG_RUNTIME_DIR=/run/user/$(id -u pi) rpi-connect status >> "$LOG" 2>&1 || true
CURRENT=""; draw

# ---------------------------------------------------------------- main setup
install -o pi -g pi -m 700 -d "$PIWORK"
for f in pi-setup.sh setup.env app.tar.gz; do
    install -o pi -g pi -m 600 "$WORK/$f" "$PIWORK/$f" || fail_screen "setup files missing ($f)"
done
# Don't let packages start services (e.g. the login screen) during install;
# everything starts properly after the final restart.
printf '#!/bin/sh\nexit 101\n' > /usr/sbin/policy-rc.d; chmod 755 /usr/sbin/policy-rc.d
trap 'rm -f /usr/sbin/policy-rc.d' EXIT
cd "$PI_HOME"
sudo -u pi -H bash "$PIWORK/pi-setup.sh" --pi-version "${PI_VERSION:-4}" \
    --config "$PIWORK/setup.env" --app-archive "$PIWORK/app.tar.gz" < /dev/null 2>&1 |
while IFS= read -r line; do
    printf '%s\n' "$line" >> "$LOG"
    case "$line" in
        "##STAGE:"*"##")
            s=${line#\#\#STAGE:}; s=${s%\#\#}
            if [ -n "${LABEL[$s]:-}" ]; then
                [ -n "$CURRENT" ] && [ "${STATE[$CURRENT]:-}" = "run" ] && STATE[$CURRENT]=ok
                CURRENT=$s; STATE[$s]=run; draw
            fi ;;
    esac
done
RC=${PIPESTATUS[0]}
# the loop above ran in a subshell; re-read the last stage from the log
LAST=$(grep -o '##STAGE:[a-z]*##' "$LOG" | tail -1 | sed 's/##STAGE:\(.*\)##/\1/')
for s in "${STAGES[@]}"; do
    [ "$s" = internet ] || [ "$s" = connect ] && continue
    STATE[$s]=ok
    [ "$s" = "$LAST" ] && break
done
CURRENT=$LAST
if [ "$RC" -ne 0 ] || ! grep -q '##STAGE:complete##' "$LOG"; then
    fail_screen "the step \"${LABEL[$LAST]:-$LAST}\" did not finish (code $RC)"
fi
STATE[email]=ok

# ---------------------------------------------------------------- go-live checklist
python3 - "$PROJECT_DIR/config/setup-pending.json" <<'PY'
import json, os, sys
json.dump({"mosque_name": os.environ.get("MOSQUE_NAME", ""),
           "mosque_code": os.environ.get("MOSQUE_CODE", ""),
           "hotspot": "my-hotspot", "cec": None}, open(sys.argv[1], "w"), indent=2)
PY
chown pi:pi "$PROJECT_DIR/config/setup-pending.json"

cat > /usr/local/sbin/salah-cec-check.sh <<'CEC'
#!/bin/bash
# While the setup checklist is on screen, report whether the TV answers HDMI-CEC.
F=/home/pi/my-application/config/setup-pending.json
if [ ! -f "$F" ]; then systemctl disable --now salah-cec-check.timer 2>/dev/null; exit 0; fi
OUT=$(echo 'pow 0' | timeout 20 cec-client -s -d 1 2>/dev/null)
if echo "$OUT" | grep -qiE 'power status: *(on|standby|in transition)'; then V=true; else V=false; fi
python3 - "$F" "$V" <<'PY'
import json, sys, os, tempfile
f, v = sys.argv[1], sys.argv[2] == "true"
try:
    d = json.load(open(f))
except Exception:
    sys.exit(0)
if d.get("cec") == v:
    sys.exit(0)
d["cec"] = v
fd, tmp = tempfile.mkstemp(dir=os.path.dirname(f))
with os.fdopen(fd, "w") as o:
    json.dump(d, o, indent=2)
os.chmod(tmp, 0o644)
os.replace(tmp, f)
PY
CEC
chmod 755 /usr/local/sbin/salah-cec-check.sh
cat > /etc/systemd/system/salah-cec-check.service <<'U'
[Unit]
Description=Salah-e-Waqt: HDMI-CEC check for the setup checklist
[Service]
Type=oneshot
ExecStart=/usr/local/sbin/salah-cec-check.sh
U
cat > /etc/systemd/system/salah-cec-check.timer <<'U'
[Unit]
Description=Salah-e-Waqt: HDMI-CEC check every 30 seconds while the checklist shows
[Timer]
OnBootSec=90
OnUnitActiveSec=30
[Install]
WantedBy=timers.target
U
systemctl daemon-reload
systemctl enable salah-cec-check.timer >> "$LOG" 2>&1 || true

# ---------------------------------------------------------------- finish
if [ "$CONNECT_OK" = 1 ]; then
    systemctl disable ssh >> "$LOG" 2>&1 || true   # remote help goes through Pi Connect
    echo "SSH disabled (Pi Connect is signed in)" >> "$LOG"
else
    echo "SSH left ON because Pi Connect is not signed in" >> "$LOG"
fi
rm -rf "$PIWORK" "$WORK"
touch "$DONE"
systemctl disable salah-firstboot.service >> "$LOG" 2>&1 || true
echo "==== $(date) setup complete" >> "$LOG"

CURRENT=""
NOTE=$'\033[1;32mSetup complete. Restarting in 15 seconds...\033[0m\n  After the restart the TV shows the checklist.'
draw
sleep 15
systemctl reboot
