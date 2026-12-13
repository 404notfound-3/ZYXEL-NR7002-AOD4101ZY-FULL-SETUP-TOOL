#!/bin/sh
# Keep both web UIs alive on the Zyxel NR7002:
#   https://<lan-ip>/  -> stock vendor UI (mini_httpd + TLS on 443)
#   http://<lan-ip>/   -> LuCI (uhttpd on 80)
# Falls back to the vendor UI on 80 when LuCI is not installed.
#
# IMPORTANT: hachi is also the stock EoGRE watchdog and restarts cm/GRE
# agents.  Never kill hachi here; only replace a competing mini_httpd that
# owns :80 when LuCI is installed.
LOG=/tmp/web_stack.log
say(){ echo "$(date '+%H:%M:%S') $*" >>$LOG; }

mkdir -p /etc/mycert 2>/dev/null

# Stock mini_httpd configs are generated on the RAM overlay and are missing
# from /rom; restore them so vendor HTTPS :443 and the :80 fallback survive a
# cold boot even if the persistence archive was not restored first.
if [ ! -s /etc/mini_httpd2.conf ]; then
    cat > /etc/mini_httpd2.conf <<'M2'
port=443
dir=/usr/shared/web
cgipat=cgi-bin/*|cgi-bin/app/installer/*
user=Administrator
pidfile=/tmp/mini_httpd2.pid
ssl
certfile=/etc/mycert/web.pem
M2
    chmod 644 /etc/mini_httpd2.conf 2>/dev/null
fi
if [ ! -s /etc/mini_httpd1.conf ]; then
    cat > /etc/mini_httpd1.conf <<'M1'
port=80
dir=/usr/shared/web
cgipat=cgi-bin/*|cgi-bin/app/installer/*
user=Administrator
pidfile=/tmp/mini_httpd1.pid
M1
    chmod 644 /etc/mini_httpd1.conf 2>/dev/null
fi

# --- vendor TLS certificate (kept in /data so a reboot can restore it) ---
OPENSSL=""
[ -x /usr/sbin/openssl ] && OPENSSL=/usr/sbin/openssl
[ -z "$OPENSSL" ] && command -v openssl >/dev/null 2>&1 && OPENSSL=openssl

# Accept any certificate with at least 30 days left.  The stock Airtel
# certificate is valid until 2034, but the old 10-year test (315360000s)
# always failed on a 2026 clock and made boot depend on my_cert.sh
# download, which can hang for minutes when pSIM data is not up yet.
cert_ok=0
if [ -s /etc/mycert/web.pem ] && [ -n "$OPENSSL" ] && \
   $OPENSSL x509 -in /etc/mycert/web.pem -noout -checkend 2592000 >/dev/null 2>&1; then
    cert_ok=1
fi
if [ "$cert_ok" = 0 ] && [ -n "$OPENSSL" ]; then
    # The stock clock can sit in 2010, so issue a long-lived cert (100 years).
    $OPENSSL req -x509 -newkey rsa:2048 -nodes \
        -keyout /tmp/zf_web.key -out /tmp/zf_web.crt -days 36500 \
        -subj "/CN=192.168.0.1" \
        -addext "subjectAltName=IP:192.168.0.1" >/dev/null 2>&1 || \
    $OPENSSL req -x509 -newkey rsa:2048 -nodes \
        -keyout /tmp/zf_web.key -out /tmp/zf_web.crt -days 36500 \
        -subj "/CN=192.168.0.1" >/dev/null 2>&1
    if [ -s /tmp/zf_web.key ] && [ -s /tmp/zf_web.crt ]; then
        cat /tmp/zf_web.key /tmp/zf_web.crt > /etc/mycert/web.pem
        rm -f /tmp/zf_web.key /tmp/zf_web.crt
        cert_ok=1
    fi
fi
if [ "$cert_ok" = 1 ]; then
    cp -f /etc/mycert/web.pem /etc/mycert/httpsCert.pem 2>/dev/null || true
    chmod 644 /etc/mycert/web.pem /etc/mycert/httpsCert.pem 2>/dev/null || true
fi

LUCI=0
[ -x /usr/sbin/uhttpd ] && [ -f /www/cgi-bin/luci ] && LUCI=1

# If a stock mini_httpd grabbed :80 before LuCI started, free only that pid.
if [ "$LUCI" = 1 ]; then
    p80=$(netstat -lntp 2>/dev/null | awk '$4 ~ /:80$/ {print $7}' | cut -d/ -f1 | head -n1)
    if [ -n "$p80" ]; then
        cmd=$(tr '\0' ' ' < /proc/$p80/cmdline 2>/dev/null)
        case "$cmd" in
            *mini_httpd*) kill -9 "$p80" 2>/dev/null || true; sleep 1 ;;
        esac
    fi
fi

# --- vendor HTTPS on 443 (hachi may already own it; leave it alone) ---
if ! netstat -lnt 2>/dev/null | grep -q ':443 '; then
    if [ -x /usr/bin/mini_httpd ] && [ -f /etc/mini_httpd2.conf ]; then
        nohup /usr/bin/mini_httpd -C /etc/mini_httpd2.conf -M 86400 >/dev/null 2>&1 < /dev/null &
        sleep 1
        if ! netstat -lnt 2>/dev/null | grep -q ':443 '; then
            nohup /usr/bin/mini_httpd -C /etc/mini_httpd2.conf -M 86400 >/dev/null 2>&1 < /dev/null &
        fi
    fi
fi

# --- LuCI on 80, or vendor HTTP on 80 when LuCI is missing ---
if [ "$LUCI" = 1 ]; then
    [ -f /data/luciroot/etc/config/uhttpd ] && \
        ln -sfn /data/luciroot/etc/config/uhttpd /etc/config/uhttpd 2>/dev/null || true
    [ -x /etc/init.d/rpcd ] && /etc/init.d/rpcd restart >/dev/null 2>&1 || true
    if ! netstat -lnt 2>/dev/null | grep -q ':80 '; then
        if [ -x /etc/init.d/uhttpd ]; then
            /etc/init.d/uhttpd restart >/dev/null 2>&1 || \
                /etc/init.d/uhttpd start >/dev/null 2>&1 || true
        fi
        sleep 1
        if ! netstat -lnt 2>/dev/null | grep -q ':80 '; then
            nohup /usr/sbin/uhttpd -f -h /www -r AOD4101ZY -x /cgi-bin -u /ubus \
                -t 60 -T 30 -k 20 -A 1 -n 3 -N 100 -R -p 0.0.0.0:80 \
                >/dev/null 2>&1 < /dev/null &
        fi
    fi
    sleep 1
    if ! netstat -lnt 2>/dev/null | grep -q ':80 '; then
        # LuCI failed to start: keep the stock UI reachable on 80 too.
        [ -f /etc/mini_httpd1.conf ] && \
            nohup /usr/bin/mini_httpd -C /etc/mini_httpd1.conf -M 86400 >/dev/null 2>&1 < /dev/null &
    fi
else
    if ! netstat -lnt 2>/dev/null | grep -q ':80 '; then
        [ -f /etc/mini_httpd1.conf ] && \
            nohup /usr/bin/mini_httpd -C /etc/mini_httpd1.conf -M 86400 >/dev/null 2>&1 < /dev/null &
    fi
fi

sleep 1
say "luci=$LUCI cert=$cert_ok hachi=$(pidof hachi 2>/dev/null) port80=$(netstat -lnt 2>/dev/null | grep -c ':80 ') port443=$(netstat -lnt 2>/dev/null | grep -c ':443 ')"
exit 0
