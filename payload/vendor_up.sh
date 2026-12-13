#!/bin/sh
# Bring up the stock Airtel data path for the eSIM slot:
#   ccc_be -> cm (connection manager) -> ccmni1 -> EoGRE gretap1
# The vendor path is IP-passthrough: the ODU itself has no WAN IPv4, but the
# vendor UI and LuCI must still see the real cm/GRE state.
#
#   eSIM : /data/vendor_up.sh
#   pSIM : never call this; /data/net_up.sh owns the manual Jio path.
LOG=/tmp/vendor_up.log
LOCK=/tmp/vendor_up.lock
say(){ echo "$(date '+%H:%M:%S') $*" >>$LOG; }

if ! mkdir "$LOCK" 2>/dev/null; then
    old=$(cat "$LOCK/pid" 2>/dev/null)
    if [ -n "$old" ] && kill -0 "$old" 2>/dev/null; then
        say "already running (pid $old), skip"
        exit 0
    fi
    rm -rf "$LOCK"
    mkdir "$LOCK" 2>/dev/null || exit 0
fi
echo $$ > "$LOCK/pid"
trap 'rm -rf "$LOCK"' EXIT INT TERM
# A dropped telnet/SSH management session must not abort the vendor path.
trap '' HUP

# BusyBox has no timeout(1); never let a wedged modem hold this lock.
rb() { _s=$1; shift; "$@" >/tmp/zf_vu.$$ 2>&1 & _p=$!; _i=0
       while [ $_i -lt $_s ] && kill -0 $_p 2>/dev/null; do sleep 1; _i=$((_i+1)); done
       kill -9 $_p 2>/dev/null; cat /tmp/zf_vu.$$ 2>/dev/null; rm -f /tmp/zf_vu.$$; }

MODE=$(cat /data/sim_mode 2>/dev/null | tr -d ' \r\n')
case "$MODE" in
    psim|PSIM)
        say "pSIM selected - vendor path stays off"
        exit 0
        ;;
    esim|ESIM)
        ;;
    *)
        # No saved choice yet (stock unit / first boot).  Never bring the
        # Airtel vendor path up on a modem that is already mapped to pSIM.
        SLOT=$(rb 8 mipc_wan_cli --at_cmd 'AT+ESIMMAP?' 2>/dev/null \
               | sed -n 's/.*ESIMMAP:[[:space:]]*\([0-9][0-9]*\).*/\1/p' | head -n1)
        case "$SLOT" in
            1) say "no saved mode, ESIMMAP=1 (pSIM) - vendor path stays off"; exit 0 ;;
            2) MODE=esim; say "no saved mode, ESIMMAP=2 (eSIM) - vendor path allowed" ;;
            *) say "no saved mode, slot unknown - using the stock vendor path" ;;
        esac
        ;;
esac

say "start (mode=${MODE:-unset})"

# Stock greTool keeps its FQDN/IP pool under /tmp/GreUtility.  Create it
# before ccc_be/GRE agents start so the first EoGRE attempt can run.
mkdir -p /tmp/GreUtility 2>/dev/null || true

# Install the status-page bridge early: the stock CGI reads SYSIN_* objects
# that only exist while the vendor cm owns the PDP, so it is blank in pSIM
# mode and "Disconnected" whenever cm is On-Hold.
[ -x /data/vendor_status.sh ] && /data/vendor_status.sh install >/dev/null 2>&1 || true

# ---------------------------------------------------------------------------
# 1. Restore any GRE helper agents a pSIM session neutralized, then heal what
#    the old unlock payload damaged.  cm/scd/hachi/ztr69 are never chmod-000ed
#    or killed; they stay executable & alive.  Never touch eSIM profiles.
# ---------------------------------------------------------------------------
QUAR=/data/sim_quarantine
is_stub() { [ "$(wc -c < "$1" 2>/dev/null | tr -d ' ')" = "17" ] && grep -q '^exit 0$' "$1" 2>/dev/null; }
restore_quarantine() {
    for f in /usr/script/greMonitorAgent.sh /usr/script/greTryToDoAgent.sh /usr/bin/SET_APLockingData.sh; do
        b="$QUAR/$(echo "$f" | sed 's#^/##; s#/#__#g')"
        if [ -s "$b" ] && ! is_stub "$b"; then
            if ! cmp -s "$b" "$f" 2>/dev/null; then
                cp -f "$b" "$f" 2>/dev/null || true
            fi
        fi
        [ -e "$f" ] && chmod 755 "$f" 2>/dev/null || true
    done
    for f in /usr/sbin/cm /usr/bin/scd /usr/bin/hachi /usr/bin/ztr69 /usr/bin/obuspa /usr/sbin/obuspa /bin/obuspa; do
        b="$QUAR/$(echo "$f" | sed 's#^/##; s#/#__#g')"
        if [ -s "$b" ] && [ ! -x "$f" ]; then
            cp -f "$b" "$f" 2>/dev/null || true
        fi
        [ -e "$f" ] && chmod 755 "$f" 2>/dev/null || true
    done
    say "vendor quarantine restored for eSIM"
}
restore_quarantine

heal() {
    src=$1; dst=$2
    [ -x "$src" ] || return 0
    if [ ! -s "$dst" ] || [ "$(wc -c < "$dst" 2>/dev/null || echo 0)" -lt 100 ]; then
        cp -f "$src" "$dst" 2>/dev/null && chmod 755 "$dst" 2>/dev/null
        say "restored $dst from $src"
    fi
}
heal /rom/usr/script/greMonitorAgent.sh /usr/script/greMonitorAgent.sh
heal /rom/usr/script/greTryToDoAgent.sh /usr/script/greTryToDoAgent.sh
heal /rom/usr/bin/SET_APLockingData.sh /usr/bin/SET_APLockingData.sh
chmod 755 /usr/sbin/cm /usr/bin/scd /usr/bin/ccc_be /usr/bin/hachi \
          /usr/bin/greTool /usr/bin/ztr69 /usr/bin/obuspa 2>/dev/null || true
[ -x /data/zf_acs_block.sh ] && /data/zf_acs_block.sh >/dev/null 2>&1 || true

# scd is the stock AP<->modem watchdog.  Keep it, but never let it reboot the AP.
uci set scd.features.modem_reboot_ap='0' 2>/dev/null || true
uci commit scd 2>/dev/null || true
if [ -x /etc/init.d/scd ]; then
    /etc/init.d/scd enable 2>/dev/null || true
    /etc/init.d/scd start 2>/dev/null || true
fi

# ---------------------------------------------------------------------------
# 2. Management address must survive every data-path change.
# ---------------------------------------------------------------------------
mkdir -p /var/pdm /var/rdm /tmp/fyi/sys /var/fyi/sys 2>/dev/null
[ -e /var/pdm/config.xml ] || ln -snf /var/default-pdm/config.xml /var/pdm/config.xml 2>/dev/null
ip link set br0 up 2>/dev/null || true
ip addr show br0 2>/dev/null | grep -q '192.168.0.1/24' || \
    ip addr replace 192.168.0.1/24 dev br0 2>/dev/null || true

# The stock ACL drops LAN :22 even while dropbear listens.
iptables -C INPUT -i br0 -p tcp --dport 22 -j ACCEPT 2>/dev/null || \
    iptables -I INPUT 1 -i br0 -p tcp --dport 22 -j ACCEPT 2>/dev/null || true

# ---------------------------------------------------------------------------
# 3. Stock managers: ccc_be starts cm, hachi starts the GRE agents and keeps
#    cm/EoGRE alive.  Do not kill either one anywhere else in this repo.
# ---------------------------------------------------------------------------
if ! pidof ccc_mr >/dev/null 2>&1; then
    /usr/bin/ccc_mr -l 3 >/dev/null 2>&1 &
fi
if ! pidof ccc_das >/dev/null 2>&1; then
    /usr/bin/ccc_das -l 3 >/dev/null 2>&1 &
fi
if ! pidof ccc_be >/dev/null 2>&1; then
    /usr/bin/ccc_be -l 3 >/dev/null 2>&1 &
    say "started ccc_be"
fi
# ccc_be starts cm itself, but it is slow.  Wait for it before spawning a
# second cm; two connection managers fight over the PDP and the modem.
i=0
while [ $i -lt 30 ] && ! pidof cm >/dev/null 2>&1; do
    sleep 1
    i=$((i+1))
done
if ! pidof cm >/dev/null 2>&1; then
    /usr/sbin/cm >/dev/null 2>&1 &
    say "started cm (ccc_be did not)"
fi
if ! pidof hachi >/dev/null 2>&1; then
    /usr/bin/hachi >/dev/null 2>&1 &
    say "started hachi"
fi
sleep 2
if ! ps | grep -q '[g]reTryToDoAgent.sh'; then
    /usr/script/greTryToDoAgent.sh >/tmp/gre_try.log 2>&1 &
    say "started greTryToDoAgent"
fi
if ! ps | grep -q '[g]reMonitorAgent.sh'; then
    /usr/script/greMonitorAgent.sh >/tmp/gre_mon.log 2>&1 &
    say "started greMonitorAgent"
fi

# cm can stay On-Hold after a pSIM->eSIM slot change.  ccc_be does not release
# it, so the PDP never connects until cmctl sends GoOn.  Send it once cm has
# had time to initialise, then retry before falling back to a cm restart.
sleep 3
if pidof cm >/dev/null 2>&1; then
    rb 8 cmctl send GoOn >/dev/null 2>&1 || true
    say "cm GoOn sent"
fi

# ---------------------------------------------------------------------------
# 4. Wait for cm to report a real connection and for gretap1 to exist.
# ---------------------------------------------------------------------------
# cm connected is the eSIM completion signal.  Airtel FWA accounts may not
# expose gretap1 at all (the APN is IP-passthrough), so do not wait for it or
# treat its absence as a failure; GRE is reported separately below.
i=0; APN=""; CM=0
while [ $i -lt 15 ]; do
    APN=$(rb 8 cmctl get apnInfo 1 2>/dev/null)
    case "$APN" in
        *apnConnStatus*:1*) CM=1; break ;;
    esac
    i=$((i+1))
    sleep 5
done

if [ "$CM" != "1" ] && pidof cm >/dev/null 2>&1; then
    # One GoOn retry before the more disruptive cm restart.
    say "cm not connected after wait; GoOn retry"
    rb 8 cmctl send GoOn >/dev/null 2>&1 || true
    i=0
    while [ $i -lt 4 ]; do
        sleep 5
        APN=$(rb 8 cmctl get apnInfo 1 2>/dev/null)
        case "$APN" in *apnConnStatus*:1*) CM=1; break ;; esac
        i=$((i+1))
    done
fi

if [ "$CM" != "1" ] && pidof cm >/dev/null 2>&1; then
    # cm is alive but has not connected.  Never kill/restart cm here:
    # /usr/bin/hachi supervises it and treats a missing/killed cm as a fault
    # (can reboot the ODU).  Just poke GoOn a couple more times and let the
    # stock supervisor/management UI handle recovery.
    say "cm still not connected; GoOn retry (cm left to hachi)"
    i=0
    while [ $i -lt 6 ]; do
        sleep 5
        rb 8 cmctl send GoOn >/dev/null 2>&1 || true
        APN=$(rb 8 cmctl get apnInfo 1 2>/dev/null)
        case "$APN" in *apnConnStatus*:1*) CM=1; break ;; esac
        i=$((i+1))
    done
fi

# The status page uses this as the connection start when cm reports 0.
if [ "$CM" = "1" ]; then
    date +%s > /tmp/vendor_conn_start 2>/dev/null || true
else
    rm -f /tmp/vendor_conn_start 2>/dev/null || true
fi

# ---------------------------------------------------------------------------
# 5. Airtel FWA is L2/IP-passthrough.  Keep gretap1 OFF br0 so Airtel IPv6
#    cannot leak onto the management LAN; the ODU LAN is management-only.
# ---------------------------------------------------------------------------
GRE=0
if ip link show gretap1 >/dev/null 2>&1; then
    GRE=1
    ip link set gretap1 up 2>/dev/null || true
    if brctl show br0 2>/dev/null | grep -qw gretap1; then
        brctl delif br0 gretap1 2>/dev/null && say "detached gretap1 from br0"
    fi
fi

# ---------------------------------------------------------------------------
# 6. Resolver + LAN dnsmasq.  eSIM can only use the carrier resolvers.
# ---------------------------------------------------------------------------
# The interface name changes after a pSIM cycle (ccmni2 here), so never
# hardcode ccmni1 in the dnsmasq server list.
IFACE=$(echo "$APN" | sed -n 's/^ifName[[:space:]]*:[[:space:]]*//p' | head -n1 | tr -d '\r')
[ -n "$IFACE" ] || IFACE=ccmni1
DNS1=$(echo "$APN" | sed -n 's/.*IPv4.dns1[[:space:]]*:[[:space:]]*\([0-9.]*\).*/\1/p' | head -n1)
DNS2=$(echo "$APN" | sed -n 's/.*IPv4.dns2[[:space:]]*:[[:space:]]*\([0-9.]*\).*/\1/p' | head -n1)
[ -n "$DNS1" ] || DNS1=10.240.17.231
[ -n "$DNS2" ] || DNS2=10.240.17.247
printf 'nameserver %s\nnameserver %s\noptions timeout:2 attempts:2\n' \
    "$DNS1" "$DNS2" > /tmp/fyi/sys/dns
[ -e /var/fyi/sys/dns ] && [ ! -L /var/fyi/sys/dns ] && \
    cp -f /tmp/fyi/sys/dns /var/fyi/sys/dns 2>/dev/null || true

{
    echo 'cache-size=0'
    echo "server=$DNS1@$IFACE"
    echo "server=$DNS2@$IFACE"
    echo 'addn-hosts=/tmp/dnsmasq_localhost.conf'
} > /etc/dnsmasq.conf 2>/dev/null
if ! pidof dnsmasq >/dev/null 2>&1; then
    dnsmasq --interface=br0 >/dev/null 2>&1 &
fi
kill -HUP $(pidof dnsmasq) 2>/dev/null || true

# ---------------------------------------------------------------------------
# 7. Web pair: vendor HTTPS :443 and LuCI :80.  hachi owns the vendor pair;
#    web_stack.sh only fills gaps and never kills hachi.
# ---------------------------------------------------------------------------
[ -x /data/web_stack.sh ] && /data/web_stack.sh >/tmp/web_stack.log 2>&1 || true

# ---------------------------------------------------------------------------
# 8. Real values for the CLI / LuCI.
# ---------------------------------------------------------------------------
SLOT=$(rb 8 mipc_wan_cli --at_cmd 'AT+ESIMMAP?' 2>/dev/null \
       | sed -n 's/.*ESIMMAP:[[:space:]]*\([0-9][0-9]*\).*/\1/p' | head -n1)
IMSI=$(rb 8 mipc_wan_cli --at_cmd 'AT+CIMI' 2>/dev/null \
       | grep -oE '[0-9]{14,15}' | head -n1)
BR=0; brctl show br0 2>/dev/null | grep -qw gretap1 && BR=1
V443=0; netstat -lnt 2>/dev/null | grep -q ':443 ' && V443=1
L80=0; netstat -lnt 2>/dev/null | grep -q ':80 ' && L80=1

echo "ZF_VENDOR_MODE=$MODE"
echo "ZF_VENDOR_SLOT=$SLOT"
echo "ZF_VENDOR_IMSI=$IMSI"
echo "ZF_VENDOR_CM=$CM"
echo "ZF_VENDOR_GRE=$GRE"
echo "ZF_VENDOR_BR=$BR"
echo "ZF_VENDOR_DNS=$DNS1"
echo "ZF_VENDOR_443=$V443"
echo "ZF_VENDOR_80=$L80"
echo "ZF_VENDOR_DONE=yes"
say "done cm=$CM gre=$GRE br=$BR dns=$DNS1 slot=$SLOT"

# Publish the real values for the vendor status page (pSIM/eSIM both use it).
[ -x /data/vendor_status.sh ] && /data/vendor_status.sh refresh >/dev/null 2>&1 || true
