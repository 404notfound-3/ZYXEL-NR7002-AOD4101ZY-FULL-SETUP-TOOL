#!/bin/sh
# Runtime scripts must not inherit the interactive read gate from a login
# shell: automation runs as root and needs its own tools on PATH.
PATH=/usr/sbin:/usr/bin:/sbin:/bin
export PATH
# Smart RGB LED, 464XLAT (pSIM only), Switch ACL, SIM Hot-Swap,
# vendor EoGRE (eSIM) and LuCI/vendor-Web health watchdog.

LAST_LED=""
TICK=0
SIM_TICK=0
SIM_RETRY=0
ACS_TICK=0
LAN_TICK=0
UNLOCK_TICK=0
UI_TICK=0
STATUS_TICK=0
DATA_TICK=0

# Never run two copies; a duplicate would fight the first over the modem.
if ! mkdir /tmp/odu_watchdog.lock 2>/dev/null; then
    old=$(cat /tmp/odu_watchdog.lock/pid 2>/dev/null)
    if [ -n "$old" ] && kill -0 "$old" 2>/dev/null; then
        exit 0
    fi
    rm -rf /tmp/odu_watchdog.lock
    mkdir /tmp/odu_watchdog.lock 2>/dev/null || exit 0
fi
echo $$ > /tmp/odu_watchdog.lock/pid
cleanup_lock() {
    [ "$(cat /tmp/odu_watchdog.lock/pid 2>/dev/null)" = "$$" ] && \
        rm -rf /tmp/odu_watchdog.lock
}
trap cleanup_lock EXIT INT TERM

sim_mode() { cat /data/sim_mode 2>/dev/null | tr -d ' \r\n'; }

# IMSI -> data APN for Indian pSIM carriers.  Kept in step with net_up.sh's
# detect_apn and sim_switch.sh's carrier_apn.  Used to keep /data/custom_apn
# filled with the active SIM's auto APN on an IMSI change instead of deleting
# it (which broke non-Jio pSIM carriers and made the UI fall back to jionet).
detect_apn() {
    case "$1" in
        405840*|40585[4-9]*|40586[0-9]*|40587[0-4]*) echo "jionet" ;;
        40402*|40403*|40410*|40416*|40431*|40440*|40445*|40449*|40470*|40490*|40492*|40493*|40494*|40495*|40496*|40497*|40498*|40551*|40552*|40553*|40554*|40555*|40556*) echo "airtelfwamdu.com" ;;
        40401*|40404*|40405*|40407*|40411*|40412*|40413*|40414*|40415*|40419*|40420*|40421*|40422*|40424*|40427*|40430*|40443*|40446*|40456*|40460*|40478*|40482*|40484*|40486*|40487*|40488*|40489*|40566*|40567*|40570*|405750*|405751*|405752*|405753*|405754*|405755*|405756*|405799*|405845*|405846*|405848*|405849*|405850*|405851*|405852*|405853*) echo "www" ;;
        40434*|40438*|40451*|40453*|40454*|40455*|40457*|40458*|40459*|40462*|40464*|40466*|40471*|40472*|40473*|40474*|40475*|40476*|40477*|40479*|40480*|40481*) echo "bsnlnet" ;;
        40468*|40469*) echo "mtnl.net" ;;
        *) echo "jionet" ;;
    esac
}

# BusyBox has no timeout(1).  Bound modem calls so a wedged tty cannot freeze
# this watchdog (the very thing that is supposed to recover the unit).
bounded() {
    _bs=$1; shift
    "$@" >/tmp/zf_wd.$$ 2>&1 & _bp=$!
    _bi=0
    while [ $_bi -lt $_bs ] && kill -0 $_bp 2>/dev/null; do
        sleep 1; _bi=$((_bi + 1))
    done
    kill -9 $_bp 2>/dev/null
    cat /tmp/zf_wd.$$ 2>/dev/null
    rm -f /tmp/zf_wd.$$
}

enforce_sim_mode() {
    MODE=$(sim_mode)
    case "$MODE" in
        esim|ESIM) WANT=2 ;;
        psim|PSIM) WANT=1 ;;
        *) return ;;
    esac
    NOW=$(bounded 8 mipc_wan_cli --at_cmd 'AT+ESIMMAP?' \
          | tr -d '\r' \
          | sed -n 's/.*ESIMMAP:[[:space:]]*\([0-9][0-9]*\).*/\1/p' | head -n 1)
    [ -z "$NOW" ] && return
    if [ "$NOW" = "$WANT" ]; then
        SIM_RETRY=0
        return
    fi
    [ "$SIM_RETRY" -ge 3 ] && return
    SIM_RETRY=$((SIM_RETRY + 1))
    logger -t odu_watchdog "saved $MODE wants slot $WANT (now $NOW), applying"
    # Same MediaTek sequence as sim_switch.sh: radio off, slot change, wait
    # ~25 s, radio on.  No --sim_mapping call (extra race, not needed).
    bounded 12 mipc_wan_cli --at_cmd 'AT+CFUN=4' >/dev/null 2>&1 || true
    sleep 5
    bounded 12 mipc_wan_cli --at_cmd "AT+ESIMMAP=$WANT" >/dev/null 2>&1 || true
    sleep 25
    bounded 12 mipc_wan_cli --at_cmd 'AT+CFUN=1' >/dev/null 2>&1 || true
    [ "$WANT" = "1" ] && [ -x /data/sim_unlock.sh ] && \
        /data/sim_unlock.sh >/dev/null 2>&1 || true
    # The CFUN cycle can drop the +ESIMS URC subscription.
    : > /tmp/sim_urc.rearm 2>/dev/null || true
}

ensure_psim_unlock() {
    # The stock Airtel PLMN script can re-arm ESMLCK on the physical slot.
    # Retry the unit-local unlock while pSIM mode is selected; sim_unlock.sh
    # is a fast no-op when the modem already reports 2/4.
    [ "$(sim_mode)" = "psim" ] || return
    [ -d /tmp/sim_switch.lock ] && return
    [ -d /tmp/net_up.lock ] && return
    [ -x /data/sim_unlock.sh ] || return
    out=$(/data/sim_unlock.sh 2>/dev/null)
    case "$out" in
        *ZF_UNLOCK=ok*|*ZF_UNLOCK=already*) ;;
        *) logger -t odu_watchdog "pSIM unlock pending: $(printf '%s' "$out" | tr '\n' ' ' | cut -c1-120)" ;;
    esac
}

ensure_data_path() {
    # pSIM only.  After a vendor factory reset, an airplane toggle, or a
    # watchdog slot flip the modem can sit in CFUN 4 (RF off) with the SIM
    # unchanged, so the IMSI-change trigger below never fires and there is
    # simply no data.  When the saved mode is pSIM, the SIM is READY, no
    # bring-up/switch is in flight, and there is no default route over a ccmni
    # WAN, re-run net_up.sh (which binds CFUN=1, waits for registration and
    # raises the PDP).  Rate-limited so a bring-up already in progress is given
    # time to finish instead of being relaunched every tick.
    [ "$(sim_mode)" = "psim" ] || return
    [ -d /tmp/net_up.lock ] && return
    [ -d /tmp/sim_switch.lock ] && return
    [ -x /data/net_up.sh ] || return
    # A WAN default route over ccmni means the data path is already up.
    ip route show default 2>/dev/null | grep -q 'dev ccmni' && return
    # The SIM must be present before any bring-up can register.
    bounded 6 mipc_wan_cli --at_cmd 'AT+CPIN?' 2>/dev/null | grep -q 'READY' || return
    now=$(cut -d. -f1 /proc/uptime 2>/dev/null)
    last=$(cat /tmp/zf_netup_recover 2>/dev/null | tr -d ' \r\n')
    if [ -n "$last" ] && [ -n "$now" ] && [ $((now - last)) -lt 180 ]; then
        return
    fi
    printf '%s\n' "$now" > /tmp/zf_netup_recover 2>/dev/null || true
    logger -t odu_watchdog "data path down (no ccmni default route), running net_up"
    /data/net_up.sh >/tmp/net_up.out 2>&1 &
}

ensure_acs() {
    # Only emdlogger1/HostsUpdater may stay disabled + killed.  cm/ztr69/hachi/
    # obuspa are supervised by the stock firmware: never chmod-000 or kill
    # them.  TR-069/TR-369 stays blocked at the firewall + DNS sinkhole layer
    # via zf_acs_block.sh (firewall rules survive vendor reloads).
    chmod 000 /usr/bin/emdlogger1 /usr/sbin/HostsUpdater 2>/dev/null || true
    for p in $(ps | grep -E '[e]mdlogger1|[H]ostsUpdater' | awk '{print $1}'); do
        kill -9 "$p" 2>/dev/null || true
    done
    [ -x /data/zf_acs_block.sh ] && /data/zf_acs_block.sh >/dev/null 2>&1 || true
}

clean_lan_spec() {
    local d i
    d=$1
    for i in 1 2 3 4; do
        iptables -D FORWARD -i br0 -o "$d" -j ACCEPT 2>/dev/null || break
    done
    for i in 1 2 3 4; do
        iptables -D FORWARD -i "$d" -o br0 -j ACCEPT 2>/dev/null || break
    done
    for i in 1 2 3 4; do
        iptables -D FORWARD -i br0 -o "$d" -j DROP 2>/dev/null || break
    done
    for i in 1 2 3 4; do
        iptables -D FORWARD -i "$d" -o br0 -j DROP 2>/dev/null || break
    done
    for i in 1 2 3 4; do
        ip6tables -D FORWARD -i br0 -o "$d" -j ACCEPT 2>/dev/null || break
    done
    for i in 1 2 3 4; do
        ip6tables -D FORWARD -i "$d" -o br0 -j ACCEPT 2>/dev/null || break
    done
    for i in 1 2 3 4; do
        ip6tables -D FORWARD -i br0 -o "$d" -j DROP 2>/dev/null || break
    done
    for i in 1 2 3 4; do
        ip6tables -D FORWARD -i "$d" -o br0 -j DROP 2>/dev/null || break
    done
    for i in 1 2 3 4; do
        iptables -t nat -D POSTROUTING -o "$d" -j MASQUERADE 2>/dev/null || break
    done
    for i in 1 2 3 4; do
        iptables -t nat -D NAT_POSTROUTING -o "$d" -j MASQUERADE 2>/dev/null || break
    done
}

cleanup_lan_rules_all() {
    local d
    for d in ccmni+ 464-clatd $(ls /sys/class/net 2>/dev/null | grep '^ccmni'); do
        clean_lan_spec "$d"
    done
}

ensure_psim_dnsmasq() {
    # Stock boot rewrites /var/fyi/sys/dnsmasq.conf with cache-size=0/no
    # upstream, and /etc/dnsmasq.conf can be a symlink to it.  Keep the working
    # public-resolver config on both paths; restart dnsmasq only if the active
    # /etc config drifted or the daemon died.
    if ! grep -q '^server=1\.1\.1\.1' /etc/dnsmasq.conf 2>/dev/null || \
       ! grep -q '^no-resolv' /etc/dnsmasq.conf 2>/dev/null; then
        mkdir -p /var/fyi/sys 2>/dev/null || true
        cat > /tmp/zf_wd_dnsmasq.conf <<'DNS'
cache-size=1000
no-resolv
server=1.1.1.1
server=8.8.8.8
server=2405:200:800::11
addn-hosts=/tmp/dnsmasq_localhost.conf
DNS
        cat /tmp/zf_wd_dnsmasq.conf > /var/fyi/sys/dnsmasq.conf 2>/dev/null || true
        [ -L /etc/dnsmasq.conf ] && rm -f /etc/dnsmasq.conf 2>/dev/null
        cat /tmp/zf_wd_dnsmasq.conf > /etc/dnsmasq.conf 2>/dev/null || true
        rm -f /tmp/zf_wd_dnsmasq.conf 2>/dev/null || true
        killall -9 dnsmasq 2>/dev/null || true
        sleep 1
        logger -t odu_watchdog "restored pSIM dnsmasq config"
    elif ! grep -q '^server=1\.1\.1\.1' /var/fyi/sys/dnsmasq.conf 2>/dev/null; then
        mkdir -p /var/fyi/sys 2>/dev/null || true
        cat > /var/fyi/sys/dnsmasq.conf 2>/dev/null <<'DNS'
cache-size=1000
no-resolv
server=1.1.1.1
server=8.8.8.8
server=2405:200:800::11
addn-hosts=/tmp/dnsmasq_localhost.conf
DNS
    fi
    if ! pidof dnsmasq >/dev/null 2>&1; then
        dnsmasq --interface=br0 >/dev/null 2>&1 &
        logger -t odu_watchdog "restarted dnsmasq for pSIM LAN"
    fi
}

# udhcpd.conf/radvd.conf and the /etc/IPP_file symlinks live only on the RAM
# overlay (missing from /rom); recreate them if boot restore did not.
ensure_psim_lan_confs() {
    if [ ! -s /etc/udhcpd.conf ]; then
        cat > /etc/udhcpd.conf <<'UDH'
interface br0
lease_file /etc/udhcp_lease
opt subnet 255.255.255.0
opt router 192.168.0.1
opt dns 192.168.0.1
opt wins 192.168.0.1
opt domain 
start 192.168.0.100
end 192.168.0.125
max_leases 26
option lease 300
UDH
        chmod 644 /etc/udhcpd.conf 2>/dev/null
    fi
    if [ ! -s /etc/radvd.conf ]; then
        cat > /etc/radvd.conf <<'RAD'
interface br0
{
    AdvSendAdvert on;
    AdvManagedFlag off;
    AdvOtherConfigFlag on;
    MinRtrAdvInterval 3;
    MaxRtrAdvInterval 30;
    AdvIntervalOpt on;
    AdvCurHopLimit 64;
    AdvReachableTime 0;
    AdvLinkMTU 1492;
    AdvDefaultLifetime 60;
    AdvDefaultPreference medium;
    AdvRetransTimer 0;
    RDNSS fe80::c69a:31ff:fe9e:ee34
    {
        AdvRDNSSLifetime 30;
        AdvRDNSSPreference 8;
    };
};
RAD
        chmod 644 /etc/radvd.conf 2>/dev/null
    fi
    mkdir -p /etc/IPP_file 2>/dev/null
    ln -sfn /etc/udhcpd.conf /etc/IPP_file/udhcpd.conf 2>/dev/null
    ln -sfn /etc/radvd.conf /etc/IPP_file/radvd.conf 2>/dev/null
}

ensure_psim_udhcpd() {
    local conf p first
    ensure_psim_lan_confs
    conf=/etc/IPP_file/udhcpd.conf
    if ! pidof udhcpd >/dev/null 2>&1; then
        if [ -x /usr/sbin/udhcpd ] && [ -f "$conf" ]; then
            /usr/sbin/udhcpd "$conf" >/dev/null 2>&1 &
            logger -t odu_watchdog "restarted udhcpd for pSIM LAN"
        fi
    else
        first=""
        for p in $(pidof udhcpd 2>/dev/null); do
            if [ -z "$first" ]; then
                first="$p"
            elif [ "$p" != "$first" ]; then
                kill "$p" 2>/dev/null || true
                logger -t odu_watchdog "stopped duplicate udhcpd pid $p"
            fi
        done
    fi
    if [ -x /usr/sbin/radvd ] && ! pidof radvd >/dev/null 2>&1; then
        /usr/sbin/radvd -C /etc/IPP_file/radvd.conf -m stderr_syslog -d1 >/dev/null 2>&1 &
        logger -t odu_watchdog "restarted radvd for pSIM LAN"
    fi
}

fwd_accept_before_gre() {
    "$1" -S FORWARD 2>/dev/null | awk -v d="$2" '
        /GRE_FORWARD/ { gre=1 }
        !gre && index($0, "-i br0 -o " d " -j ACCEPT") { a=1 }
        !gre && index($0, "-i " d " -o br0 -j ACCEPT") { b=1 }
        END { exit (a && b) ? 0 : 1 }
    '
}

clear_gre_forward_drop() {
    local i
    for i in 1 2 3 4; do
        iptables -D GRE_FORWARD -i br+ -o ccmni+ -j DROP 2>/dev/null || break
    done
    for i in 1 2 3 4; do
        ip6tables -D GRE_FORWARD -i br+ -o ccmni+ -j DROP 2>/dev/null || break
    done
}

ensure_lan_internet() {
    local d i
    case "$(sim_mode)" in
        psim|PSIM)
            # pSIM: route Ethernet LAN clients and a downstream router on br0
            # to the cellular WAN (native ccmni IPv4 or 464-clatd).  ACCEPT
            # rules go at the top of FORWARD ahead of the vendor GRE chain;
            # legacy management-only DROP rules are removed every tick.
            echo 1 > /proc/sys/net/ipv4/ip_forward 2>/dev/null || true
            echo 1 > /proc/sys/net/ipv6/conf/all/forwarding 2>/dev/null || true
            clear_gre_forward_drop
            if ! ip -4 addr show br0 2>/dev/null | grep -q '192.168.0.1/24'; then
                ip link set br0 up 2>/dev/null || true
                ip addr replace 192.168.0.1/24 dev br0 2>/dev/null || true
            fi
            for d in ccmni+ 464-clatd; do
                for i in 1 2 3 4; do
                    iptables -D FORWARD -i br0 -o "$d" -j DROP 2>/dev/null || break
                done
                for i in 1 2 3 4; do
                    iptables -D FORWARD -i "$d" -o br0 -j DROP 2>/dev/null || break
                done
                for i in 1 2 3 4; do
                    ip6tables -D FORWARD -i br0 -o "$d" -j DROP 2>/dev/null || break
                done
                for i in 1 2 3 4; do
                    ip6tables -D FORWARD -i "$d" -o br0 -j DROP 2>/dev/null || break
                done
                fwd_accept_before_gre iptables "$d" || {
                    iptables -I FORWARD 1 -i br0 -o "$d" -j ACCEPT 2>/dev/null || true
                    iptables -I FORWARD 1 -i "$d" -o br0 -j ACCEPT 2>/dev/null || true
                }
                fwd_accept_before_gre ip6tables "$d" || {
                    ip6tables -I FORWARD 1 -i br0 -o "$d" -j ACCEPT 2>/dev/null || true
                    ip6tables -I FORWARD 1 -i "$d" -o br0 -j ACCEPT 2>/dev/null || true
                }
                iptables -t nat -C POSTROUTING -o "$d" -j MASQUERADE 2>/dev/null || \
                    iptables -t nat -I POSTROUTING 1 -o "$d" -j MASQUERADE 2>/dev/null || true
                iptables -t nat -C NAT_POSTROUTING -o "$d" -j MASQUERADE 2>/dev/null || \
                    iptables -t nat -I NAT_POSTROUTING 1 -o "$d" -j MASQUERADE 2>/dev/null || true
            done
            ensure_psim_dnsmasq
            ensure_psim_udhcpd
            ;;
        esim|ESIM)
            # eSIM is L2 passthrough / management-only: never forward LAN
            # traffic to its ccmni or to a leftover 464-clatd device.
            for d in ccmni+ 464-clatd; do
                for i in 1 2 3 4; do
                    iptables -D FORWARD -i br0 -o "$d" -j ACCEPT 2>/dev/null || break
                done
                for i in 1 2 3 4; do
                    iptables -D FORWARD -i "$d" -o br0 -j ACCEPT 2>/dev/null || break
                done
                for i in 1 2 3 4; do
                    ip6tables -D FORWARD -i br0 -o "$d" -j ACCEPT 2>/dev/null || break
                done
                for i in 1 2 3 4; do
                    ip6tables -D FORWARD -i "$d" -o br0 -j ACCEPT 2>/dev/null || break
                done
                for i in 1 2 3 4; do
                    iptables -t nat -D POSTROUTING -o "$d" -j MASQUERADE 2>/dev/null || break
                done
                for i in 1 2 3 4; do
                    iptables -t nat -D NAT_POSTROUTING -o "$d" -j MASQUERADE 2>/dev/null || break
                done
                iptables -C FORWARD -i br0 -o "$d" -j DROP 2>/dev/null || \
                    iptables -I FORWARD 1 -i br0 -o "$d" -j DROP 2>/dev/null || true
                ip6tables -C FORWARD -i br0 -o "$d" -j DROP 2>/dev/null || \
                    ip6tables -I FORWARD 1 -i br0 -o "$d" -j DROP 2>/dev/null || true
            done
            ;;
    esac
}

ensure_lan_ssh() {
    # The vendor ACL accepts LAN 80/443/53 but silently drops :22 even while
    # dropbear is listening.  Re-add the explicit accept after firewall reloads.
    iptables -C INPUT -i br0 -p tcp --dport 22 -j ACCEPT 2>/dev/null && return
    iptables -I INPUT 1 -i br0 -p tcp --dport 22 -j ACCEPT 2>/dev/null || true
}

ensure_passwd() {
    if ! grep -q '^root:.*:/bin/sh$' /etc/passwd 2>/dev/null || grep -q '/bin/cmdsh' /etc/passwd 2>/dev/null; then
        if ! grep -q '^root:' /etc/passwd 2>/dev/null; then
            printf 'root:x:0:0:root:/root:/bin/sh\n' > /tmp/passwd.new
            cat /etc/passwd >> /tmp/passwd.new
            mv /tmp/passwd.new /etc/passwd
        fi
        sed -i 's#^root:[^:]*:[^:]*:[^:]*:[^:]*:[^:]*:.*#root:x:0:0:root:/root:/bin/sh#' /etc/passwd
        sed -i 's#/bin/cmdsh#/bin/sh#g' /etc/passwd
    fi
    if [ -f /data/root_shadow.line ]; then
        HASH=$(tr -d '\r\n' < /data/root_shadow.line)
        HASH=${HASH#root:}
        CUR_H=$(awk -F: '$1=="root"{print $2}' /etc/shadow 2>/dev/null)
        if [ -n "$HASH" ] && [ "$CUR_H" != "$HASH" ]; then
            awk -v h="$HASH" 'BEGIN{FS=OFS=":"} $1=="root"{$2=h}1' /etc/shadow > /tmp/shadow.new && mv /tmp/shadow.new /etc/shadow
            chmod 600 /etc/shadow
        fi
    fi
}

# ---------------------------------------------------------------------------
# eSIM: keep the stock manager and its EoGRE watchdog alive.  hachi is also
# the vendor web launcher; killing it breaks both the UI and the tunnel.
# ---------------------------------------------------------------------------
ensure_vendor() {
    [ "$(sim_mode)" = "psim" ] && return
    [ -d /tmp/sim_switch.lock ] && return

    # Stock greTool keeps its FQDN/IP pool under /tmp/GreUtility.  Create it
    # before ccc_be/GRE agents start so the first EoGRE attempt can run.
    mkdir -p /tmp/GreUtility 2>/dev/null || true

    # Restore any GRE helper agents a pSIM session neutralized before
    # launching the vendor GRE agents again.  cm/scd/hachi themselves are
    # never chmod-000ed or killed; heal legacy damage from older revisions.
    QUAR=/data/sim_quarantine
    for f in /usr/script/greMonitorAgent.sh /usr/script/greTryToDoAgent.sh /usr/bin/SET_APLockingData.sh; do
        b="$QUAR/$(echo "$f" | sed 's#^/##; s#/#__#g')"
        if [ -s "$b" ] && ! { [ "$(wc -c < "$b" 2>/dev/null | tr -d ' ')" = "17" ] && grep -q '^exit 0$' "$b" 2>/dev/null; }; then
            if ! cmp -s "$b" "$f" 2>/dev/null; then
                cp -f "$b" "$f" 2>/dev/null || true
            fi
        fi
        [ -e "$f" ] && chmod 755 "$f" 2>/dev/null || true
    done
    for f in /usr/sbin/cm /usr/bin/scd /usr/bin/hachi; do
        b="$QUAR/$(echo "$f" | sed 's#^/##; s#/#__#g')"
        if [ -s "$b" ] && [ ! -x "$f" ] && ! cmp -s "$b" "$f" 2>/dev/null; then
            cp -f "$b" "$f" 2>/dev/null || true
        fi
        [ -e "$f" ] && chmod 755 "$f" 2>/dev/null || true
    done
    chmod 755 /usr/bin/ztr69 /usr/bin/obuspa /usr/sbin/obuspa /bin/obuspa 2>/dev/null || true

    heal() {
        src=$1; dst=$2
        [ -x "$src" ] || return 0
        if [ ! -s "$dst" ] || [ "$(wc -c < "$dst" 2>/dev/null || echo 0)" -lt 100 ]; then
            cp -f "$src" "$dst" 2>/dev/null && chmod 755 "$dst" 2>/dev/null
            logger -t odu_watchdog "healed $dst from $src"
        fi
    }
    heal /rom/usr/script/greMonitorAgent.sh /usr/script/greMonitorAgent.sh
    heal /rom/usr/script/greTryToDoAgent.sh /usr/script/greTryToDoAgent.sh
    heal /rom/usr/bin/SET_APLockingData.sh /usr/bin/SET_APLockingData.sh
    chmod 755 /usr/sbin/cm /usr/bin/scd /usr/bin/ccc_be /usr/bin/hachi \
              /usr/bin/greTool 2>/dev/null || true

    pidof ccc_mr  >/dev/null 2>&1 || /usr/bin/ccc_mr -l 3 >/dev/null 2>&1 &
    pidof ccc_das >/dev/null 2>&1 || /usr/bin/ccc_das -l 3 >/dev/null 2>&1 &
    pidof ccc_be  >/dev/null 2>&1 || /usr/bin/ccc_be -l 3 >/dev/null 2>&1 &
    pidof cm      >/dev/null 2>&1 || /usr/sbin/cm >/dev/null 2>&1 &
    pidof hachi   >/dev/null 2>&1 || /usr/bin/hachi >/dev/null 2>&1 &
    ps | grep -q '[g]reTryToDoAgent.sh' || /usr/script/greTryToDoAgent.sh >/tmp/gre_try.log 2>&1 &
    ps | grep -q '[g]reMonitorAgent.sh' || /usr/script/greMonitorAgent.sh >/tmp/gre_mon.log 2>&1 &

    # eSIM LAN is management-only: never bridge the Airtel EoGRE onto br0.
    if ip link show gretap1 >/dev/null 2>&1; then
        if brctl show br0 2>/dev/null | grep -qw gretap1; then
            brctl delif br0 gretap1 2>/dev/null || true
        fi
    fi
    if ! ip -4 addr show br0 2>/dev/null | grep -q '192.168.0.1/24'; then
        ip link set br0 up 2>/dev/null || true
        ip addr replace 192.168.0.1/24 dev br0 2>/dev/null || true
    fi
}

reap_stale_login() {
    # A login.cgi left behind by a backend restart keeps the vendor login
    # lock and makes every later attempt spin in nanosleep.  Age is derived
    # from /proc/<pid>/stat starttime (field 22, 100 Hz on this kernel).
    _up=$(cut -d. -f1 /proc/uptime 2>/dev/null)
    [ -n "$_up" ] || return
    for p in $(ps | grep '[l]ogin.cgi' | awk '{print $1}'); do
        _st=$(awk '{print $22}' "/proc/$p/stat" 2>/dev/null)
        [ -n "$_st" ] || continue
        _age=$((_up - _st / 100))
        if [ "$_age" -gt 30 ]; then
            kill -9 "$p" 2>/dev/null || true
            logger -t odu_watchdog "reaped stale login.cgi pid=$p age=${_age}s"
        fi
    done
}

ensure_psim_ui() {
    # The vendor HTTPS login talks to the ccc_be cmsg backend.  cm/scd/hachi
    # are never chmod-000ed or killed (stock supervisor would reboot); keep
    # ccc_mr/ccc_das/ccc_be alive for the vendor UI and keep the EoGRE helper
    # agents neutralized so they cannot stack Airtel GRE on the Jio call.
    [ "$(sim_mode)" = "psim" ] || return
    [ -d /tmp/sim_switch.lock ] && return
    [ -d /tmp/net_up.lock ] && return
    mkdir -p /data/sim_quarantine 2>/dev/null || true
    for f in /usr/script/greMonitorAgent.sh /usr/script/greTryToDoAgent.sh /usr/bin/SET_APLockingData.sh; do
        [ -e "$f" ] || continue
        b="/data/sim_quarantine/$(echo "$f" | sed 's#^/##; s#/#__#g')"
        if [ ! -s "$b" ] && ! { [ "$(wc -c < "$f" 2>/dev/null | tr -d ' ')" = "17" ] && grep -q '^exit 0$' "$f" 2>/dev/null; }; then
            cp -p "$f" "$b" 2>/dev/null || true
        fi
        if ! { [ "$(wc -c < "$f" 2>/dev/null | tr -d ' ')" = "17" ] && grep -q '^exit 0$' "$f" 2>/dev/null; }; then
            printf '#!/bin/sh\nexit 0\n' > "$f" 2>/dev/null || true
        fi
        chmod 755 "$f" 2>/dev/null || true
    done
    for p in $(ps | grep -E '[g]reMonitorAgent|[g]reTryToDoAgent|[g]reMonitorStrategy|[g]reTryToDoStrategy|[g]reMonitor\.sh|[g]reTryToDo\.sh' | awk '{print $1}'); do
        kill -9 "$p" 2>/dev/null || true
    done
    for b in ccc_mr ccc_das; do
        [ -x "/usr/bin/$b" ] || continue
        if ! pidof "$b" >/dev/null 2>&1; then
            "/usr/bin/$b" -l 3 >>"/tmp/$b.log" 2>&1 &
            logger -t odu_watchdog "restarted $b for vendor UI"
        fi
    done
    [ -x /usr/bin/ccc_be ] || return
    if ! pidof ccc_be >/dev/null 2>&1; then
        for p in $(ps | grep '[l]ogin.cgi' | awk '{print $1}'); do
            kill -9 "$p" 2>/dev/null || true
        done
        sleep 1
        /usr/bin/ccc_be -l 3 >>/tmp/ccc_be.log 2>&1 &
        logger -t odu_watchdog "restarted ccc_be for vendor UI"
    fi
}

ensure_clat() {
    # 464XLAT belongs to the manual Jio path only; the vendor eSIM path is
    # L2/IP-passthrough and must not get a synthetic 192.0.0.1 default route.
    [ "$(sim_mode)" = "psim" ] || return

    # If native IPv4 route on ccmni* is already active, do not override it
    if ip route show default 2>/dev/null | grep -q 'dev ccmni'; then
        return
    fi

    ACT_IF=""
    for d in ccmni1 ccmni0 ccmni2 ccmni3 $(ls /sys/class/net 2>/dev/null | grep '^ccmni'); do
        if ip -4 addr show dev "$d" 2>/dev/null | grep -q 'inet '; then
            return
        fi
        if ip -6 addr show dev "$d" 2>/dev/null | grep -qiE 'inet6 2[0-9a-f]{3}:'; then
            ACT_IF="$d"
            break
        fi
    done
    [ -z "$ACT_IF" ] && return

    echo 2 > "/proc/sys/net/ipv6/conf/$ACT_IF/accept_ra" 2>/dev/null || true

    CLAT_IP6=$(grep -o 'local.v6 [^/]*' /proc/net/nat46/control 2>/dev/null | awk '{print $2}')
    if [ -z "$CLAT_IP6" ] || ! ip link show dev 464-clatd >/dev/null 2>&1; then
        ip link set dev 464-clatd down 2>/dev/null || true
        killall -9 464xlatcfg 2>/dev/null || true
        rm -f /var/run/464-clatd.pid 2>/dev/null || true
        [ -e /sys/class/net/464-clatd ] && echo del 464-clatd > /proc/net/nat46/control 2>/dev/null || true
        sleep 1
        CLAT_IP6=$(/sbin/464xlatcfg 464-clatd "$ACT_IF" 64:ff9b::/96 192.0.0.1 2>/dev/null || true)
    fi
    [ -z "$CLAT_IP6" ] && CLAT_IP6=$(grep -o 'local.v6 [^/]*' /proc/net/nat46/control 2>/dev/null | awk '{print $2}')
    [ -z "$CLAT_IP6" ] && return

    ip -6 rule show | grep -q "to $CLAT_IP6 lookup prelocal" || {
        ip -6 rule del pref 0 2>/dev/null || true
        ip -6 rule del pref 1 2>/dev/null || true
        ip -6 rule add from all lookup local pref 1 2>/dev/null || true
        ip -6 rule add to "$CLAT_IP6" lookup prelocal pref 0 2>/dev/null || true
    }
    ip -6 route replace "$CLAT_IP6" dev 464-clatd table prelocal 2>/dev/null || true
    ip link set dev 464-clatd mtu 1400 2>/dev/null || true
    ip link set dev 464-clatd up 2>/dev/null || true
    ip addr show dev 464-clatd 2>/dev/null | grep -q '192.0.0.1' || ip addr add 192.0.0.1/32 dev 464-clatd 2>/dev/null || true
    ip route replace default dev 464-clatd src 192.0.0.1 2>/dev/null || true
    # ensure_lan_internet() installs the matching FORWARD/MASQUERADE rules
    # for 464-clatd, so LAN clients also get internet over the IPv6-only path.
}

# Stock mini_httpd configs are generated on the RAM overlay and are missing
# from /rom; recreate them so both web UIs survive a cold boot.
ensure_web_confs() {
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
}

ensure_web() {
    # Dual stack: LuCI owns :80, the stock vendor UI keeps HTTPS :443.
    # Never kill hachi here - it is also the EoGRE watchdog.
    ensure_web_confs
    if [ -d /data/luciroot ]; then
        [ -e /usr/lib/libubus.so.20210630 ] || \
            ln -sf /lib/libubus.so.20210603 /usr/lib/libubus.so.20210630 2>/dev/null || true
        [ -e /etc/config/uhttpd ] || \
            ln -sfn /data/luciroot/etc/config/uhttpd /etc/config/uhttpd 2>/dev/null || true
        if [ ! -e /www/cgi-bin/luci ] || [ ! -e /usr/lib/lua/luci/util.lua ]; then
            [ -x /data/luci_mirror.sh ] && sh /data/luci_mirror.sh >/dev/null 2>&1
        fi
    fi
    if [ -x /usr/sbin/uhttpd ] && [ -f /www/cgi-bin/luci ]; then
        # Only a vendor mini_httpd that owns :80 is stopped; uhttpd owns it.
        p80=$(netstat -lntp 2>/dev/null | awk '$4 ~ /:80$/ {print $7}' | cut -d/ -f1 | head -n1)
        if [ -n "$p80" ]; then
            cmd=$(tr '\0' ' ' < /proc/$p80/cmdline 2>/dev/null)
            case "$cmd" in
                *mini_httpd*) kill -9 "$p80" 2>/dev/null || true ;;
            esac
        fi
        if ! pidof rpcd >/dev/null 2>&1; then
            /etc/init.d/rpcd restart >/dev/null 2>&1 || true
        fi
        if ! netstat -lnt 2>/dev/null | grep -q ':80 '; then
            if [ -x /etc/init.d/uhttpd ]; then
                /etc/init.d/uhttpd restart >/dev/null 2>&1 || /etc/init.d/uhttpd start >/dev/null 2>&1 || true
            else
                nohup /usr/sbin/uhttpd -f -h /www -r AOD4101ZY -x /cgi-bin -u /ubus -t 60 -T 30 -k 20 -A 1 -n 3 -N 100 -R -p 0.0.0.0:80 >/dev/null 2>&1 < /dev/null &
            fi
        fi
        if ! netstat -lnt 2>/dev/null | grep -q ':443 '; then
            [ -x /usr/bin/mini_httpd ] && [ -f /etc/mini_httpd2.conf ] && \
                nohup /usr/bin/mini_httpd -C /etc/mini_httpd2.conf -M 86400 >/dev/null 2>&1 < /dev/null &
        fi
        if [ -x /usr/sbin/openssl ] && \
           ! /usr/sbin/openssl x509 -in /etc/mycert/web.pem -noout -checkend 315360000 >/dev/null 2>&1; then
            [ -x /data/web_stack.sh ] && /data/web_stack.sh >/dev/null 2>&1 || true
        fi
    else
        # LuCI missing: keep the stock pair alive.
        if ! pidof mini_httpd >/dev/null 2>&1; then
            [ -x /usr/bin/hachi ] && [ "$(sim_mode)" != "psim" ] && /usr/bin/hachi >/dev/null 2>&1 &
            [ -f /etc/mini_httpd1.conf ] && [ "$(sim_mode)" = "psim" ] && \
                nohup /usr/bin/mini_httpd -C /etc/mini_httpd1.conf -M 86400 >/dev/null 2>&1 < /dev/null &
        fi
    fi
}

update_led() {
    local data_up c5g qnw c4g has_v6 want
    # A live data path (a ccmni default route or a native ccmni IPv4) is
    # authoritative: the modem is attached and carrying traffic, so the LED must
    # not drop to red just because a per-tick AT read flickered with ttyCMIPC6
    # EBUSY.  5G NR -> green; any other live data (4G/LTE, or the RAT read
    # momentarily failed) -> blue; only a genuinely down link -> red.
    data_up=0
    ip route show default 2>/dev/null | grep -q 'dev ccmni' && data_up=1
    [ "$data_up" = "0" ] && ip -o -4 addr show 2>/dev/null | grep -qE 'ccmni[0-9]' && data_up=1
    c5g=$(bounded 6 mipc_wan_cli --at_cmd 'AT+C5GREG?' 2>/dev/null | grep -cE ',(1|5)([[:space:]]|$|,)')
    qnw=$(bounded 6 mipc_wan_cli --at_cmd 'AT+QNWINFO' 2>/dev/null)
    if [ "$c5g" -ge 1 ] || echo "$qnw" | grep -q 'NR'; then
        want="green"
    elif [ "$data_up" = "1" ]; then
        want="blue"
    else
        c4g=$(bounded 6 mipc_wan_cli --at_cmd 'AT+CEREG?' 2>/dev/null | grep -cE ',(1|5)([[:space:]]|$|,)')
        has_v6=$(ip -6 addr show scope global 2>/dev/null | grep -ciE 'inet6 2[0-9a-f]{3}:')
        if [ "$c4g" -ge 1 ] || echo "$qnw" | grep -q 'LTE' || [ "$has_v6" -ge 1 ]; then
            want="blue"
        else
            want="red"
        fi
    fi

    if [ "$want" != "$LAST_LED" ]; then
        /usr/bin/set_led.sh "$want" >/dev/null 2>&1
        LAST_LED="$want"
    fi
}

clean_stale_locks() {
    # A switch/bring-up killed by a dropped management session or the OOM
    # killer leaves its lock behind; every recovery path would then skip.
    for l in /tmp/sim_switch.lock /tmp/net_up.lock /tmp/vendor_up.lock; do
        [ -d "$l" ] || continue
        p=$(cat "$l/pid" 2>/dev/null)
        if [ -z "$p" ] || ! kill -0 "$p" 2>/dev/null; then
            rm -rf "$l"
            logger -t odu_watchdog "removed stale lock $l (pid ${p:-none})"
        fi
    done
}

ensure_acs
cleanup_lan_rules_all
ensure_lan_internet

while true; do
    clean_stale_locks
    # 0. TR-069/ACS guard and pSIM LAN forwarding/NAT + DNS/DHCP enforcement.
    ACS_TICK=$((ACS_TICK + 1))
    [ $((ACS_TICK % 4)) -eq 1 ] && ensure_acs
    LAN_TICK=$((LAN_TICK + 1))
    [ $((LAN_TICK % 2)) -eq 1 ] && ensure_lan_internet

    # 1. Enforce AN8855 switch ACL disabled
    switch an8855 acl set en 0 >/dev/null 2>&1 || true

    # 2. Keep LAN SSH reachable through the vendor ACL, then LuCI.
    ensure_lan_ssh
    ensure_web
    reap_stale_login
    # No telnet/adb backdoors: SSH is the only remote shell.  Shut down any
    # telnetd the stock firmware may respawn (vendor :23 or a stray :2323) and
    # keep the USB ADB-over-TCP service disabled.
    if pidof telnetd >/dev/null 2>&1; then
        killall -9 telnetd 2>/dev/null || true
    fi
    if [ "$(uci get usb.adb.service_adb_enable 2>/dev/null)" = "1" ]; then
        uci set usb.adb.service_adb_enable='0' 2>/dev/null || true
        uci commit usb 2>/dev/null || true
        killall -9 adbd_usb 2>/dev/null || true
    fi

    # 3. Keep root/admin shell & password intact
    ensure_passwd

    # 4. Keep the selected data path's daemons alive
    ensure_vendor
    ensure_clat
    UI_TICK=$((UI_TICK + 1))
    [ $((UI_TICK % 4)) -eq 1 ] && ensure_psim_ui

    # 4a. Vendor status page: refresh the real pSIM/eSIM values every ~30 s
    # and re-install the wrapper if the web overlay was reset.
    STATUS_TICK=$((STATUS_TICK + 1))
    if [ $((STATUS_TICK % 2)) -eq 1 ] && [ ! -d /tmp/net_up.lock ] \
       && [ ! -d /tmp/sim_switch.lock ]; then
        [ -x /data/vendor_status.sh ] && /data/vendor_status.sh refresh >/dev/null 2>&1 || true
    fi
    if [ $((STATUS_TICK % 8)) -eq 1 ]; then
        [ -x /data/vendor_status.sh ] && /data/vendor_status.sh install >/dev/null 2>&1 || true
    fi

    # 4b. pSIM ESMLCK retry every ~2 min (stock PLMN script can re-lock).
    UNLOCK_TICK=$((UNLOCK_TICK + 1))
    if [ $((UNLOCK_TICK % 8)) -eq 1 ] && [ ! -d /tmp/net_up.lock ] \
       && [ ! -d /tmp/sim_switch.lock ]; then
        ensure_psim_unlock
    fi

    # 5. Re-apply the saved SIM slot if the vendor boot services reset it.
    #    Every 4th tick (~60s), at most 3 attempts per boot, never during a
    #    switch or net_up run.
    SIM_TICK=$((SIM_TICK + 1))
    if [ $((SIM_TICK % 4)) -eq 1 ] && [ ! -d /tmp/net_up.lock ] && [ ! -d /tmp/sim_switch.lock ]; then
        enforce_sim_mode
    fi

    # 5a. Recover a down data path (CFUN parked off / no WAN) without needing a
    #     SIM swap.  Runs every ~60s; ensure_data_path self-throttles to 180s
    #     between launches and no-ops when the ccmni default route is up.
    DATA_TICK=$((DATA_TICK + 1))
    if [ $((DATA_TICK % 4)) -eq 1 ]; then
        ensure_data_path
    fi

    # 6. Throttle mipc_wan_cli polling (every 45s) and skip during net_up to avoid ttyCMIPC6 EBUSY
    TICK=$((TICK + 1))
    if [ $((TICK % 3)) -eq 1 ] && [ ! -d /tmp/net_up.lock ] && [ ! -d /tmp/sim_switch.lock ]; then
        CUR_IMSI=$(bounded 8 mipc_wan_cli --at_cmd 'AT+CIMI' 2>/dev/null | grep -oE '[0-9]{14,15}' | head -n 1)
        LAST_IMSI=$(cat /tmp/last_imsi 2>/dev/null | tr -d '\r\n')
        MODE=$(sim_mode)
        # pSIM: /data/custom_apn must follow the active SIM's carrier APN.
        # Fill it when missing/empty and move it to the new carrier's APN when
        # it still holds the previous SIM's auto APN.  A user-pinned APN (any
        # other value, e.g. from the APN box or a carrier preset) is kept.
        if [ -n "$CUR_IMSI" ]; then
            case "$MODE" in
                psim|PSIM)
                    AUTO_APN=$(detect_apn "$CUR_IMSI")
                    CUR_APN=$(tr -d ' \r\n' < /data/custom_apn 2>/dev/null)
                    OLD_AUTO=""
                    [ -n "$LAST_IMSI" ] && OLD_AUTO=$(detect_apn "$LAST_IMSI")
                    if [ -z "$CUR_APN" ] || { [ -n "$OLD_AUTO" ] && [ "$CUR_APN" = "$OLD_AUTO" ] && [ "$CUR_APN" != "$AUTO_APN" ]; }; then
                        if [ "$CUR_APN" != "$AUTO_APN" ]; then
                            printf '%s\n' "$AUTO_APN" > /data/custom_apn.tmp 2>/dev/null \
                                && mv -f /data/custom_apn.tmp /data/custom_apn 2>/dev/null || true
                            logger -t odu_watchdog "pSIM APN set to $AUTO_APN (imsi $CUR_IMSI)"
                        fi
                    fi
                    ;;
            esac
        fi
        if [ -n "$CUR_IMSI" ] && [ "$CUR_IMSI" != "$LAST_IMSI" ]; then
            logger -t odu_watchdog "SIM change ($LAST_IMSI -> $CUR_IMSI), mode=$MODE"
            printf '%s\n' "$CUR_IMSI" > /tmp/last_imsi
            case "$MODE" in
                esim|ESIM) [ -x /data/vendor_up.sh ] && /data/vendor_up.sh >/tmp/vendor_up.out 2>&1 & ;;
                psim|PSIM) [ -x /data/net_up.sh ] && /data/net_up.sh >/tmp/net_up.out 2>&1 & ;;
                *) rm -f /data/custom_apn ;;
            esac
        elif [ -z "$CUR_IMSI" ] && [ -n "$LAST_IMSI" ]; then
            printf '' > /tmp/last_imsi
        fi

        # 6. Smart RGB LED update
        update_led
    fi

    sleep 15
done
