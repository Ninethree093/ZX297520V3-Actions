#!/bin/sh
hostname UZ901 2>/dev/null
# UZ901 custom boot hook (invoked from /etc/inittab, since /etc/rc is hash-verified)
if [ -x /usr/sbin/wb-uz901.sh ]; then
    /usr/sbin/wb-uz901.sh prep
fi
if [ -x /usr/sbin/wb-pw-sync.sh ]; then
    /usr/sbin/wb-pw-sync.sh
fi
if [ -x /usr/sbin/wbssh-start.sh ]; then
    /usr/sbin/wbssh-start.sh
fi
if [ -f /etc_rw/rc.local ]; then
    sh /etc_rw/rc.local
fi
if [ -x /usr/sbin/wb-uz901.sh ]; then
    /usr/sbin/wb-uz901.sh boot &
fi
# keep this respawn entry alive so init does not restart it
exec sleep 100000000
