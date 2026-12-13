#!/bin/sh
# Keep the selected data path alive.
#   eSIM -> cm apnConnStatus:1 + gretap1 present and out of br0
#   pSIM -> ccmni IPv4 or 464-clatd + default route; TCP probe every minute
LOG=/tmp/sim_watch.log
say(){ echo "$(date '+%H:%M:%S') $*" >>$LOG; }
bounded() { _s=$1; shift; "$@" >/tmp/zf_sw.$$ 2>&1 & _p=$!; _i=0
            while [ $_i -lt $_s ] && kill -0 $_p 2>/dev/null; do sleep 1; _i=$((_i+1)); done
            kill -9 $_p 2>/dev/null; cat /tmp/zf_sw.$$ 2>/dev/null; rm -f /tmp/zf_sw.$$; }
# Jio 464XLAT drops ICMP to public addresses while TCP/HTTP works.  Use a
# bounded curl probe (wget can block on a dead route).
tcp_probe() {
    if [ -x /usr/bin/curl ]; then
        /usr/bin/curl -s --connect-timeout 4 --max-time 6 -o /dev/null \
            http://1.1.1.1/ >/dev/null 2>&1
        return $?
    fi
    command -v wget >/dev/null 2>&1 || return 1
    wget -q -O /dev/null -T 6 http://1.1.1.1/ >/dev/null 2>&1
}

say "watch start (pid $$)"
last_ping=0
last_repair=0
p_fail=0

while true; do
    if [ -d /tmp/net_up.lock ] || [ -d /tmp/sim_switch.lock ] \
       || [ -d /tmp/vendor_up.lock ]; then
        sleep 15
        continue
    fi
    MODE=$(cat /data/sim_mode 2>/dev/null | tr -d ' \r\n')
    now=$(date +%s)

    case "$MODE" in
        esim|ESIM)
            CM=$(bounded 8 cmctl get apnInfo 1 2>/dev/null \
                 | grep -c 'apnConnStatus[[:space:]]*:[[:space:]]*1')
            GRE=0; ip link show gretap1 >/dev/null 2>&1 && GRE=1
            BR=0; brctl show br0 2>/dev/null | grep -qw gretap1 && BR=1

            # The ODU's LAN is management-only.  Never let the Airtel
            # EoGRE bridge Airtel IPv6 onto it.
            if [ "$GRE" = "1" ] && [ "$BR" = "1" ]; then
                brctl delif br0 gretap1 2>/dev/null && say "gretap1 re-bridged -> detached"
            fi
            if ! ip -4 addr show br0 2>/dev/null | grep -q '192.168.0.1/24'; then
                ip addr replace 192.168.0.1/24 dev br0 2>/dev/null || true
                say "restored br0 192.168.0.1/24"
            fi

            # cm connected is enough; Airtel may not expose gretap1.  Only
            # repair when the vendor connection manager is actually down.
            if [ "$CM" = "1" ]; then
                :
            elif [ $((now - last_repair)) -ge 90 ]; then
                last_repair=$now
                say "vendor path down (cm=$CM gre=$GRE) -> vendor_up"
                /data/vendor_up.sh >/tmp/vendor_up.out 2>&1
            fi
            ;;

        psim|PSIM)
            V4=$(ip -4 -o addr show 2>/dev/null \
                 | awk '/ccmni[0-9]+ /{print $4; exit}')
            RT=$(ip route show default 2>/dev/null \
                 | grep -E 'ccmni|464-clatd' | head -n1)
            CLAT=0; ip link show 464-clatd >/dev/null 2>&1 && CLAT=1
            if [ -n "$RT" ] && { [ -n "$V4" ] || [ "$CLAT" = "1" ]; }; then
                if [ $((now - last_ping)) -ge 60 ]; then
                    last_ping=$now
                    if tcp_probe; then
                        p_fail=0
                    else
                        p_fail=$((p_fail + 1))
                        if [ "$p_fail" -ge 2 ] && [ $((now - last_repair)) -ge 60 ]; then
                            last_repair=$now
                            p_fail=0
                            say "pSIM wan up (v4=${V4:-none} clat=$CLAT) but tcp probe fail -> net_up"
                            /data/net_up.sh >/tmp/net_up.out 2>&1
                        fi
                    fi
                fi
            elif [ $((now - last_repair)) -ge 60 ]; then
                last_repair=$now
                say "pSIM down (v4=${V4:-none} clat=$CLAT rt=${RT:-none}) -> net_up"
                /data/net_up.sh >/tmp/net_up.out 2>&1
            fi
            ;;

        *)
            sleep 15
            continue
            ;;
    esac

    sleep 20
done
