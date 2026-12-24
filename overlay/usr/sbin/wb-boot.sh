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
# Web 工具页 JSON API（端口 8080），异常退出自动拉起
if [ -x /usr/bin/uz901d ]; then
    ( while true; do /usr/bin/uz901d; sleep 1; done ) &
fi
# keep this respawn entry alive so init does not restart it
exec sleep 100000000
