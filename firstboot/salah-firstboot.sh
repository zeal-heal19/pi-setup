#!/bin/bash
###############################################################################
# Salah-e-Waqt hands-off setup — runs on the Pi's first boot, fully offline.
#
# The Pi Deployer puts:
#   /boot/firmware/salah-setup/   settings, display app, this script, TV screen
#   /opt/salah-offline/           every package the display needs (no internet)
# cloud-init installs and starts this service. Progress is drawn on the TV by
# screen/screen.py. Internet is used only at the very end, to send the setup
# email, sign in to Pi Connect and set the exact time; if there is none, those
# are retried later by salah-online-tasks.timer.
# Safe to re-run: if setup fails, the next restart tries again.
###############################################################################
set -u
SRC=/boot/firmware/salah-setup
WORK=/root/salah-setup
PI_HOME=/home/pi
PIWORK=$PI_HOME/.salah-setup
PROJECT_DIR=$PI_HOME/my-application
LOG=/var/log/salah-setup.log
DONE=/var/lib/salah-setup.done
LATER=/var/lib/salah-later
RUN=/run/salah-setup
TTY=/dev/tty1
INTERNET_WAIT=${INTERNET_WAIT:-300}   # once online: seconds to retry a failing job before leaving it for later

[ -f "$DONE" ] && exit 0

# 1. Move the payload (it holds passwords) off the FAT boot partition at once
if [ -d "$SRC" ]; then
    install -d -m 700 "$WORK"
    cp -a "$SRC/." "$WORK/"
    sync   # the copy is safely on the card before the original is removed
    rm -rf "$SRC"
    sync
fi
if [ ! -f "$WORK/setup.env" ]; then
    echo "Salah-e-Waqt setup: no payload found, nothing to do" >> "$LOG"
    exit 0
fi
set -a; . "$WORK/setup.env"; set +a
OFFLINE_DIR=${OFFLINE_DIR:-/opt/salah-offline}
mkdir -p "$RUN"; chmod 700 "$RUN"
# what the TV screen shows (no passwords)
grep -E '^(MOSQUE_NAME|MOSQUE_CITY|MOSQUE_LAT|MOSQUE_LON|MOSQUE_CODE|APP_VERSION|CARD_WRITTEN|WIFI_SSID)=' "$WORK/setup.env" > "$RUN/screen.env"

# ---------------------------------------------------------------- TV screen
mkdir -p "$RUN"; : > "$RUN/stages"; echo installing > "$RUN/mode"
rm -f "$RUN"/inet-* "$RUN/online" "$RUN/error" "$RUN/deadline" "$RUN/internet-final" "$RUN/wifi"
LAST_STAGE=""
mark() {   # mark <step-id>: this step starts now (the screen reads $RUN/stages)
    [ "$1" = "$LAST_STAGE" ] && return
    grep -q "^$1 " "$RUN/stages" 2>/dev/null && { LAST_STAGE=$1; return; }
    echo "$1 $(date +%s)" >> "$RUN/stages"; LAST_STAGE=$1
    echo "== step: $1 ($(date))" >> "$LOG"
}
SCREEN_PID=""
screen_start() {
    [ -n "$SCREEN_PID" ] && kill -0 "$SCREEN_PID" 2>/dev/null && return
    python3 -c "import PIL" 2>/dev/null || return
    # run from RAM: the setup folder is deleted at the end while the screen still shows
    [ -d "$RUN/screen" ] || cp -a "$WORK/screen" "$RUN/screen"
    SALAH_ENV="$RUN/screen.env" python3 "$RUN/screen/screen.py" >> "$LOG.screen" 2>&1 &
    SCREEN_PID=$!
}
fail() {   # fail <message>: red screen, stop; the next restart tries again
    echo "$LAST_STAGE" > "$RUN/error"; echo error > "$RUN/mode"
    echo "!! setup stopped at step '$LAST_STAGE': $1" >> "$LOG"
    if [ -z "$SCREEN_PID" ]; then   # no picture yet: plain text
        { printf '\033[2J\033[H\n  Salah-e-Waqt setup stopped: %s\n\n' "$1"; tail -n 12 "$LOG" | cut -c1-110 | sed 's/^/  /'
          printf '\n  Unplug the power for 5 seconds to try again. Send a photo of this screen.\n'; } > "$TTY" 2>/dev/null
    fi
    sync; sleep infinity
}

# Keep the console quiet and on our screen
dmesg -n 1 2>/dev/null || true
chvt 1 2>/dev/null || true
setterm --term linux --blank 0 --powerdown 0 --cursor off > "$TTY" 2>/dev/null || true
printf '\033[2J\033[H\n\n   Salah-e-Waqt display setup is starting...\n' > "$TTY" 2>/dev/null
echo "==== $(date) setup start (offline)" >> "$LOG"

# The Pi has no clock yet: start from the time the card was written
if [ -n "${CARD_WRITTEN_EPOCH:-}" ] && [ "$(date +%s)" -lt "$CARD_WRITTEN_EPOCH" ]; then
    date -s "@$CARD_WRITTEN_EPOCH" >> "$LOG" 2>&1 || true
fi

# ---------------------------------------------------------------- 1. check the card
mark check
[ -f "$OFFLINE_DIR/debs/Packages" ] || fail "the card has no offline packages ($OFFLINE_DIR)"
[ -d "$OFFLINE_DIR/wheels" ] || fail "the card has no Python packages ($OFFLINE_DIR/wheels)"
for f in pi-setup.sh setup.env app.tar.gz screen/screen.py offline-apt.sh; do
    [ -f "$WORK/$f" ] || fail "setup file missing: $f"
done
bash "$WORK/offline-apt.sh" on "$OFFLINE_DIR"
# Don't let packages start services (e.g. the login screen) during install;
# everything starts properly after the final restart.
printf '#!/bin/sh\nexit 101\n' > /usr/sbin/policy-rc.d; chmod 755 /usr/sbin/policy-rc.d
trap 'rm -f /usr/sbin/policy-rc.d' EXIT
# If the Pi was restarted in the middle of an install, finish that install first
DEBIAN_FRONTEND=noninteractive dpkg --configure -a >> "$LOG" 2>&1 || true
apt-get update >> "$LOG" 2>&1 || fail "could not read the packages on the card"
DEBIAN_FRONTEND=noninteractive apt-get install -y -q python3-pil >> "$LOG" 2>&1 || true
screen_start

# key that opens encrypted display updates: root-only, never in the app folder
if [ -f "$WORK/bundle.key" ]; then
    install -d -m 700 -o root -g root /etc/salah-display
    install -m 600 -o root -g root "$WORK/bundle.key" /etc/salah-display/bundle.key
fi

# ---------------------------------------------------------------- 2-10. main setup
install -o pi -g pi -m 700 -d "$PIWORK"
for f in pi-setup.sh setup.env app.tar.gz; do
    install -o pi -g pi -m 600 "$WORK/$f" "$PIWORK/$f" || fail "could not copy $f"
done
cd "$PI_HOME"
# pi-setup.sh announces each part as ##STAGE:<name>##; group them into the TV's steps
sudo -u pi -H env OFFLINE_DIR="$OFFLINE_DIR" SALAH_DEFER_EMAIL=1 EMAIL_SCRIPT_OUT="$PIWORK/send-email.py" \
    bash "$PIWORK/pi-setup.sh" --pi-version "${PI_VERSION:-4}" \
    --config "$PIWORK/setup.env" --app-archive "$PIWORK/app.tar.gz" < /dev/null > "$RUN/pipe.log" 2>&1 &
SETUP_PID=$!
tail -n +1 -F "$RUN/pipe.log" 2>/dev/null | while IFS= read -r line; do
    printf '%s\n' "$line" >> "$LOG"
    case "$line" in
        "##STAGE:"*"##")
            s=${line#\#\#STAGE:}; s=${s%\#\#}
            case "$s" in
                update|packages) mark packages ;;
                clone|cleanup)   mark clone ;;
                python|mosque|network|security|rtc|kiosk|tv) mark "$s" ;;
                complete)        exit 0 ;;
            esac ;;
    esac
done &
TAIL_PID=$!
wait "$SETUP_PID"; RC=$?
sleep 2; kill "$TAIL_PID" 2>/dev/null; pkill -f "tail -n +1 -F $RUN/pipe.log" 2>/dev/null
# the reader ran in a subshell: take the last step from the stages file
LAST_STAGE=$(tail -n 1 "$RUN/stages" | cut -d' ' -f1)
if [ "$RC" -ne 0 ] || ! grep -q '##STAGE:complete##' "$RUN/pipe.log"; then
    fail "the step '$LAST_STAGE' did not finish (code $RC)"
fi
screen_start   # in case Pillow came in with the system packages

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

# ---------------------------------------------------------------- 11. internet tasks
mark internet
bash "$WORK/offline-apt.sh" off          # back to the normal sources for later updates
install -d -m 700 "$LATER"
install -m 755 "$WORK/salah-online-tasks.sh" /usr/local/sbin/salah-online-tasks.sh
touch "$LATER/clock.pending"
if [ -s "$PIWORK/send-email.py" ]; then
    install -m 600 "$PIWORK/send-email.py" "$LATER/send-email.py"
    grep -E '^(SMTP_SENDER|SMTP_PASSWORD|SMTP_RECEIVER)=' "$WORK/setup.env" > "$LATER/email.env"
    echo "SALAH_AUTO=1" >> "$LATER/email.env"; chmod 600 "$LATER/email.env"
    touch "$LATER/email.pending"
else
    echo skipped > "$RUN/inet-email"
fi
if [ -s "$WORK/connect.key" ]; then
    install -m 600 "$WORK/connect.key" "$LATER/connect.key"; touch "$LATER/connect.pending"
else
    echo skipped > "$RUN/inet-connect"
fi
for t in clock email connect; do [ -f "$LATER/$t.pending" ] && echo waiting > "$RUN/inet-$t"; done
cat > /etc/systemd/system/salah-online-tasks.service <<'U'
[Unit]
Description=Salah-e-Waqt: setup email, Pi Connect and clock, once internet is available
After=network-online.target
[Service]
Type=oneshot
ExecStart=/usr/local/sbin/salah-online-tasks.sh
U
cat > /etc/systemd/system/salah-online-tasks.timer <<'U'
[Unit]
Description=Salah-e-Waqt: retry the setup's internet tasks every 5 minutes
[Timer]
OnBootSec=3min
OnUnitActiveSec=5min
[Install]
WantedBy=timers.target
U
systemctl daemon-reload
systemctl enable salah-cec-check.timer >> "$LOG" 2>&1 || true

echo internet > "$RUN/mode"
# No time limit: setup does not finish until the hotspot gives internet.
# Once online, a job that keeps failing (e.g. an expired Pi Connect key) gets
# INTERNET_WAIT seconds, then it is left for salah-online-tasks.timer.
GOT_ONLINE=""
until /usr/local/sbin/salah-online-tasks.sh >> "$LOG" 2>&1; do
    if [ -f "$RUN/online" ]; then
        [ -n "$GOT_ONLINE" ] || GOT_ONLINE=$(date +%s)
        [ $(( $(date +%s) - GOT_ONLINE )) -ge "$INTERNET_WAIT" ] && break
        rm -f "$RUN/wifi"
    elif nmcli -t -f active,ssid dev wifi 2>/dev/null | grep -qx "yes:${WIFI_SSID:-salah-e-waqt}"; then
        echo joined > "$RUN/wifi"      # on the hotspot, but it has no internet
    else
        rm -f "$RUN/wifi"
    fi
    sleep 10
done
rm -f "$RUN/wifi"
# let the setup screen show the result ("All done" or what is left for later)
touch "$RUN/internet-final"
[ -f "$RUN/online" ] && sleep 8
if ls "$LATER"/*.pending >/dev/null 2>&1; then
    systemctl enable salah-online-tasks.timer >> "$LOG" 2>&1 || true
    echo "internet tasks left for later: $(ls "$LATER" | grep pending | tr '\n' ' ')" >> "$LOG"
fi

# ---------------------------------------------------------------- 12. finish
mark restart
echo finishing > "$RUN/mode"
rm -rf "$PIWORK" "$WORK"
# the offline packages are installed now: free the ~400 MB they take on the card
rm -rf "$OFFLINE_DIR"; apt-get clean >> "$LOG" 2>&1 || true
touch "$DONE"
systemctl disable salah-firstboot.service >> "$LOG" 2>&1 || true
echo "==== $(date) setup complete" >> "$LOG"
sync
sleep 12
systemctl reboot
