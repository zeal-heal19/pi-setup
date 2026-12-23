#!/bin/bash
# offline-apt.sh on <bundle-dir>  — apt uses ONLY the packages on the card
# offline-apt.sh off               — back to the normal internet sources
case "$1" in
on)
    echo "deb [trusted=yes] file:$2/debs ./" > /etc/apt/salah-offline.list
    mkdir -p /etc/apt/salah-offline.d
    cat > /etc/apt/apt.conf.d/01salah-offline <<CONF
Dir::Etc::SourceList "/etc/apt/salah-offline.list";
Dir::Etc::SourceParts "/etc/apt/salah-offline.d";
Acquire::Languages "none";
CONF
    ;;
off)
    rm -f /etc/apt/apt.conf.d/01salah-offline /etc/apt/salah-offline.list
    rmdir /etc/apt/salah-offline.d 2>/dev/null || true
    rm -rf /var/lib/apt/lists/_opt_salah-offline* 2>/dev/null || true
    ;;
esac
