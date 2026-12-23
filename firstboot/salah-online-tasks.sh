#!/bin/bash
# Salah-e-Waqt: the setup's internet tasks. Run by the first-boot setup at the
# end, and every 5 minutes by salah-online-tasks.timer until all are done.
# Each task waits as a file in /var/lib/salah-later/<task>.pending.
# Exit 0 = nothing left to do, 1 = something still waiting.
S=/var/lib/salah-later
RUN=/run/salah-setup
LOG=/var/log/salah-setup.log
PI_HOME=/home/pi

st() { [ -d "$RUN" ] && echo "$2" > "$RUN/inet-$1"; }
online() {
    curl -fsS --max-time 6 -o /dev/null https://www.google.com/generate_204 2>/dev/null ||
    curl -fsS --max-time 6 -o /dev/null https://deb.debian.org/ 2>/dev/null
}
finish_if_empty() {
    if ! ls "$S"/*.pending >/dev/null 2>&1; then
        rm -rf "$S"
        systemctl disable salah-online-tasks.timer >/dev/null 2>&1 || true
        exit 0
    fi
}

[ -d "$S" ] || exit 0
finish_if_empty
if ! online; then rm -f "$RUN/online"; exit 1; fi
[ -d "$RUN" ] && touch "$RUN/online"
echo "== internet tasks ($(date))"

# --- exact time (and write it to the clock module, if there is one)
if [ -f "$S/clock.pending" ]; then
    st clock running
    timedatectl set-ntp true 2>/dev/null || true
    systemctl restart systemd-timesyncd 2>/dev/null || true
    for i in $(seq 1 30); do
        [ "$(timedatectl show -p NTPSynchronized --value 2>/dev/null)" = yes ] && break
        sleep 2
    done
    if [ "$(timedatectl show -p NTPSynchronized --value 2>/dev/null)" = yes ]; then
        { [ -e /dev/rtc0 ] && hwclock -w && echo "clock module set to $(date)"; } || true
        rm -f "$S/clock.pending"; st clock done
    else
        st clock failed
    fi
fi

# --- setup email
if [ -f "$S/email.pending" ]; then
    st email running
    if ( set -a; . "$S/email.env"; set +a
         PROJECT_DIR_VAL=$PI_HOME/my-application "$PI_HOME/myenv/bin/python3" "$S/send-email.py" ); then
        rm -f "$S/email.pending" "$S/email.env" "$S/send-email.py"; st email done
    else
        st email failed
    fi
fi

# --- Raspberry Pi Connect (remote help)
if [ -f "$S/connect.pending" ]; then
    st connect running
    KEY=$(tr -d '\r\n' < "$S/connect.key")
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
    loginctl enable-linger pi || true
    sleep 2
    systemctl --quiet --user --machine=pi@.host daemon-reload || true
    for name in rpi-connect.service rpi-connect-signin.path rpi-connect-wayvnc.service; do
        systemctl --quiet --user --machine=pi@.host start "$name" 2>/dev/null || true
    done
    OK=0
    for i in $(seq 1 24); do
        if sudo -u pi XDG_RUNTIME_DIR=/run/user/$(id -u pi) rpi-connect status 2>/dev/null | grep -qi "signed in: yes"; then
            OK=1; break
        fi
        sleep 5
    done
    if [ "$OK" = 1 ]; then
        rm -f "$S/connect.pending" "$S/connect.key"; st connect done
        systemctl disable ssh >/dev/null 2>&1 || true   # remote help goes through Pi Connect
        echo "Pi Connect signed in; SSH turned off"
    else
        n=$(( $(cat "$S/connect.tries" 2>/dev/null || echo 0) + 1 )); echo "$n" > "$S/connect.tries"
        echo "Pi Connect did not sign in, try $n of 3 (the key lasts 6 hours from when it was made)"
        if [ "$n" -ge 3 ]; then   # most likely an expired key: stop trying
            rm -f "$S/connect.pending" "$S/connect.key" "$S/connect.tries"
        fi
        st connect failed
    fi
fi

finish_if_empty
exit 1
