#!/bin/sh
# Bring up the cellular data path selected by /data/sim_mode.
#   eSIM -> stock cm + EoGRE (vendor_up.sh), LAN stays management-only
#   pSIM -> manual Jio data call + LAN internet (NAT/forwarding + DNS/DHCP)
LOG=/tmp/net_up.log
LOCK=/tmp/net_up.lock
# pSIM routes Ethernet LAN clients and a downstream router behind br0 through
# the cellular WAN (NAT + forwarding).  Set LAN_INTERNET=0 only for diagnostics.
LAN_INTERNET=${LAN_INTERNET:-1}
say(){ echo "$(date '+%H:%M:%S') $*" >>$LOG; }

if ! mkdir "$LOCK" 2>/dev/null; then
    old_pid=$(cat "$LOCK/pid" 2>/dev/null)
    if [ -n "$old_pid" ] && kill -0 "$old_pid" 2>/dev/null; then
        say "already running (pid $old_pid), skip"
        exit 0
    fi
    rm -rf "$LOCK"
    mkdir "$LOCK" 2>/dev/null || exit 0
fi
echo $$ > "$LOCK/pid"
trap 'rm -rf "$LOCK"' EXIT INT TERM
# A dropped telnet/SSH management session must not abort the data path.
trap '' HUP

# The vendor status page is rendered from /tmp/vendor_status.env; install the
# wrapper and let refresh below publish this mode's real values.
[ -x /data/vendor_status.sh ] && /data/vendor_status.sh install >/dev/null 2>&1 || true

# Bound every mipc call: a modem that is mid-CFUN can block for minutes and
# would keep this lock, stopping the SIM-mode guard from doing its job.
rb() { _s=$1; shift; "$@" >/tmp/zf_nu.$$ 2>&1 & _p=$!; _i=0
       while [ $_i -lt $_s ] && kill -0 $_p 2>/dev/null; do sleep 1; _i=$((_i+1)); done
       kill -9 $_p 2>/dev/null; cat /tmp/zf_nu.$$ 2>/dev/null; rm -f /tmp/zf_nu.$$; }
# Bounded HTTP probe (BusyBox has no timeout).  Jio drops ICMP to public
# addresses, and wget(1) can hang on a dead route, so prefer /usr/bin/curl.
http_probe() {
    if [ -x /usr/bin/curl ]; then
        /usr/bin/curl -s --connect-timeout 4 --max-time 6 -o /dev/null \
            http://1.1.1.1/ >/dev/null 2>&1
        return $?
    fi
    command -v wget >/dev/null 2>&1 || return 1
    wget -q -O /dev/null -T 6 http://1.1.1.1/ >/dev/null 2>&1
}

say "start"

# Management SSH must survive both data paths: the vendor ACL drops LAN :22.
iptables -C INPUT -i br0 -p tcp --dport 22 -j ACCEPT 2>/dev/null || \
    iptables -I INPUT 1 -i br0 -p tcp --dport 22 -j ACCEPT 2>/dev/null || true

# Remove legacy forwarding/NAT/DROP rules (old management-only DROP rules and
# concrete ccmniN names) so every bring-up starts from a clean set.
cleanup_lan_rules() {
    for d in ccmni+ 464-clatd $(ls /sys/class/net 2>/dev/null | grep '^ccmni'); do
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
    done
}

# pSIM LAN internet: Ethernet LAN clients and a downstream router on br0 are
# NATed to the cellular WAN (ccmni+ native IPv4 or 464-clatd 464XLAT).  The
# ACCEPT rules sit at the top of FORWARD so the vendor GRE_FORWARD/DROP chains
# cannot block them.
fwd_accept_before_gre() {
    # $1 = iptables/ip6tables, $2 = WAN iface name
    "$1" -S FORWARD 2>/dev/null | awk -v d="$2" '
        /GRE_FORWARD/ { gre=1 }
        !gre && index($0, "-i br0 -o " d " -j ACCEPT") { a=1 }
        !gre && index($0, "-i " d " -o br0 -j ACCEPT") { b=1 }
        END { exit (a && b) ? 0 : 1 }
    '
}

clear_gre_forward_drop() {
    # The stock firewall reloads GRE_FORWARD with a br+ -> ccmni+ DROP rule.
    # In pSIM mode the cellular WAN is ccmni+, so remove that block.
    for i in 1 2 3 4; do
        iptables -D GRE_FORWARD -i br+ -o ccmni+ -j DROP 2>/dev/null || break
    done
    for i in 1 2 3 4; do
        ip6tables -D GRE_FORWARD -i br+ -o ccmni+ -j DROP 2>/dev/null || break
    done
}

enable_lan_internet() {
    [ "$LAN_INTERNET" = "1" ] || return 0
    echo 1 > /proc/sys/net/ipv4/ip_forward 2>/dev/null || true
    echo 1 > /proc/sys/net/ipv6/conf/all/forwarding 2>/dev/null || true
    clear_gre_forward_drop
    for d in ccmni+ 464-clatd; do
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
}

# eSIM stays L2 passthrough (gretap1 detached from br0): keep LAN management-only.
lock_lan_esim() {
    for d in ccmni+ 464-clatd; do
        iptables -C FORWARD -i br0 -o "$d" -j DROP 2>/dev/null || \
            iptables -I FORWARD 1 -i br0 -o "$d" -j DROP 2>/dev/null || true
        ip6tables -C FORWARD -i br0 -o "$d" -j DROP 2>/dev/null || \
            ip6tables -I FORWARD 1 -i br0 -o "$d" -j DROP 2>/dev/null || true
    done
}

# udhcpd.conf/radvd.conf and the /etc/IPP_file symlinks live only on the RAM
# overlay (missing from /rom); recreate them so LAN DHCP and IPv6 RA survive a
# cold boot even when the persistence archive is absent or incomplete.
ensure_lan_confs() {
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

ensure_psim_lan() {
    ensure_lan_confs
    pidof dnsmasq >/dev/null 2>&1 || dnsmasq --interface=br0 >/dev/null 2>&1 &
    if [ -x /usr/sbin/udhcpd ]; then
        if ! pidof udhcpd >/dev/null 2>&1; then
            /usr/sbin/udhcpd /etc/IPP_file/udhcpd.conf >/dev/null 2>&1 &
            say "udhcpd up"
        else
            first=""
            for p in $(pidof udhcpd 2>/dev/null); do
                if [ -z "$first" ]; then
                    first="$p"
                elif [ "$p" != "$first" ]; then
                    kill "$p" 2>/dev/null || true
                    say "stopped duplicate udhcpd pid $p"
                fi
            done
        fi
    fi
    if [ -x /usr/sbin/radvd ] && ! pidof radvd >/dev/null 2>&1; then
        /usr/sbin/radvd -C /etc/IPP_file/radvd.conf -m stderr_syslog -d1 >/dev/null 2>&1 &
        say "radvd up"
    fi
}

# Write the LAN resolver config to both paths: stock boot rewrites
# /var/fyi/sys/dnsmasq.conf, and /etc/dnsmasq.conf can be a symlink to it.
write_dnsmasq_conf() {
    mkdir -p /var/fyi/sys 2>/dev/null || true
    cat > /tmp/zf_dnsmasq.conf <<'DNS'
cache-size=1000
no-resolv
server=1.1.1.1
server=8.8.8.8
server=2405:200:800::11
addn-hosts=/tmp/dnsmasq_localhost.conf
DNS
    cat /tmp/zf_dnsmasq.conf > /var/fyi/sys/dnsmasq.conf 2>/dev/null || true
    [ -L /etc/dnsmasq.conf ] && rm -f /etc/dnsmasq.conf 2>/dev/null
    cat /tmp/zf_dnsmasq.conf > /etc/dnsmasq.conf 2>/dev/null || true
    rm -f /tmp/zf_dnsmasq.conf 2>/dev/null || true
}
cleanup_lan_rules

# The saved slot must already be active.  If vendor services reset it, bow out
# immediately and let odu_watchdog flip ESIMMAP first; sim_watch will call us
# again once the right SIM is selected.
MODE=$(cat /data/sim_mode 2>/dev/null | tr -d ' \r\n')
case "$MODE" in
    esim|ESIM) WANT_SLOT=2 ;;
    psim|PSIM) WANT_SLOT=1 ;;
    *) WANT_SLOT="" ;;
esac
if [ -n "$WANT_SLOT" ]; then
    GOT_SLOT=$(rb 8 mipc_wan_cli --at_cmd 'AT+ESIMMAP?' 2>/dev/null \
               | sed -n 's/.*ESIMMAP:[[:space:]]*\([0-9][0-9]*\).*/\1/p' | head -n1)
    if [ -n "$GOT_SLOT" ] && [ "$GOT_SLOT" != "$WANT_SLOT" ]; then
        say "slot mismatch (saved $MODE=$WANT_SLOT, now $GOT_SLOT) - defer to odu_watchdog"
        exit 0
    fi
fi

# ---------------------------------------------------------------------------
# eSIM: the stock Airtel manager owns the APN, PDP and EoGRE.  Never run the
# manual Jio APN/NAT/CLAT code in this mode.
# ---------------------------------------------------------------------------
case "$MODE" in
    esim|ESIM)
        say "eSIM -> vendor path"
        ip link set br0 up 2>/dev/null || true
        ip addr show br0 2>/dev/null | grep -q '192.168.0.1/24' || \
            ip addr replace 192.168.0.1/24 dev br0 2>/dev/null || true
        lock_lan_esim
        if [ -x /data/vendor_up.sh ]; then
            /data/vendor_up.sh >/tmp/vendor_up.out 2>&1
        fi
        say "eSIM vendor path done"
        exit 0
        ;;
    psim|PSIM)
        say "pSIM -> manual Jio path"
        ip link set br0 up 2>/dev/null || true
        ip addr show br0 2>/dev/null | grep -q '192.168.0.1/24' || \
            ip addr replace 192.168.0.1/24 dev br0 2>/dev/null || true
        enable_lan_internet
        rm -f /tmp/vendor_conn_start 2>/dev/null || true
        # The stock Airtel FWA profile can leave the modem in "5G only"
        # (RAT 15) after a reboot or slot change.  Jio normally wants 4G/5G
        # (19), but the 5G Control Center can persist RAT 15 (Force 5G SA)
        # or another allowed MediaTek RAT in /data/custom_rat.  Only a valid
        # allowed value is honoured; anything else falls back to 19.  This
        # never touches the eSIM/vendor path.  Only write the RAT when it
        # actually differs: a redundant --nw_set_rat resets the protocol
        # stack and detaches the modem, which kept the first pSIM attempt
        # unregistered.
        WANT_RAT=19
        if [ -s /data/custom_rat ]; then
            SAVED_RAT=$(tr -d ' \r\n' < /data/custom_rat 2>/dev/null)
            case "$SAVED_RAT" in
                3|14|15|19|21) WANT_RAT="$SAVED_RAT" ;;
            esac
        fi
        CUR_RAT=$(rb 8 mipc_wan_cli --nw_get_rat 2>/dev/null \
                  | sed -n 's/.*Mode Value:[[:space:]]*\([0-9][0-9]*\).*/\1/p' | head -n1)
        if [ "$CUR_RAT" != "$WANT_RAT" ]; then
            rb 8 mipc_wan_cli --nw_set_rat "$WANT_RAT" >/dev/null 2>&1 || true
            say "rat=$WANT_RAT (was ${CUR_RAT:-unknown})"
            # A RAT change resets the protocol stack; let the modem detach
            # before the registration wait so stale HOME cannot race it.
            sleep 15
        else
            say "rat=$WANT_RAT (already)"
        fi
        ;;
    *)
        # No saved choice yet (fresh deploy / after /data wipe).  The active
        # slot decides: ESIMMAP=1 means the pSIM slot is already selected, so
        # adopt pSIM and persist /data/sim_mode instead of letting the stock
        # vendor path win just because cm is alive.  ESIMMAP=2 (or an unknown
        # slot) keeps the working vendor path when cm is alive.
        SLOT=$(rb 8 mipc_wan_cli --at_cmd 'AT+ESIMMAP?' 2>/dev/null \
               | sed -n 's/.*ESIMMAP:[[:space:]]*\([0-9][0-9]*\).*/\1/p' | head -n1)
        if [ "$SLOT" = "1" ]; then
            say "no saved mode, ESIMMAP=1 -> adopt pSIM"
            MODE=psim
            printf 'psim\n' > /data/sim_mode 2>/dev/null || true
        elif pidof cm >/dev/null 2>&1; then
            say "no saved mode, vendor cm alive -> vendor path"
            [ -x /data/vendor_up.sh ] && /data/vendor_up.sh >/tmp/vendor_up.out 2>&1
            exit 0
        else
            say "no saved mode, cm absent -> manual path"
            MODE=psim
        fi
        ;;
esac

# ---------------------------------------------------------------------------
# pSIM: neutralize the EoGRE helper agents (backed up under /data/sim_quarantine)
# and kill only their processes, so hachi/GRE cannot stack the Airtel EoGRE on
# top of the Jio call.  cm/scd/hachi/ztr69 are never chmod-000ed or killed:
# the stock supervisor treats missing daemons as a fault and reboots the ODU.
# ccc_mr/ccc_das/ccc_be are deliberately kept for the vendor HTTPS UI.
# ACS stays blocked at the firewall + DNS layer (zf_acs_block.sh).
# ---------------------------------------------------------------------------
QUAR=/data/sim_quarantine
mkdir -p "$QUAR" 2>/dev/null || true
for f in /usr/script/greMonitorAgent.sh /usr/script/greTryToDoAgent.sh /usr/bin/SET_APLockingData.sh; do
    [ -e "$f" ] || continue
    b="$QUAR/$(echo "$f" | sed 's#^/##; s#/#__#g')"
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
for d in gretap1 gretap0 gre1 gre0; do
    ip link del "$d" 2>/dev/null || true
done
[ -x /data/zf_acs_block.sh ] && /data/zf_acs_block.sh >/dev/null 2>&1 || true

# The stock vendor UI is a trio: ccc_mr (cmsg router), ccc_das, and the
# ccc_be backend that mini_httpd on :443 queries.  They are management-only;
# cm/scd/hachi stay alive and supervised, and the GRE helpers are stubbed so
# they cannot restore the eSIM data path.
if [ -x /usr/bin/ccc_mr ] && ! pidof ccc_mr >/dev/null 2>&1; then
    nohup /usr/bin/ccc_mr -l 3 >>/tmp/ccc_mr.log 2>&1 &
    say "ccc_mr up (vendor UI router)"
fi
if [ -x /usr/bin/ccc_das ] && ! pidof ccc_das >/dev/null 2>&1; then
    nohup /usr/bin/ccc_das -l 3 >>/tmp/ccc_das.log 2>&1 &
fi
if [ -x /usr/bin/ccc_be ] && ! pidof ccc_be >/dev/null 2>&1; then
    # A login.cgi waiting on the old backend would otherwise block every
    # later login attempt.  Drop those orphans before starting the new one.
    for p in $(ps | grep '[l]ogin.cgi' | awk '{print $1}'); do
        kill -9 "$p" 2>/dev/null || true
    done
    sleep 1
    nohup /usr/bin/ccc_be -l 3 >>/tmp/ccc_be.log 2>&1 &
    say "ccc_be up (vendor UI backend)"
fi

# --- 1. LAN DNS (public resolvers are reachable on the Jio PDP) ---
write_dnsmasq_conf
killall -9 dnsmasq 2>/dev/null || true
sleep 1
dnsmasq --interface=br0 >/dev/null 2>&1 &
say "dnsmasq up"

SIMWAIT=${SIMWAIT:-40}
REGWAT=${REGWAT:-18}
DCWAIT=${DCWAIT:-10}

# --- 2. wait for SIM ---
i=0; st=""
while [ $i -lt $SIMWAIT ]; do
    st=$(rb 8 mipc_wan_cli --show_sim_status 2>/dev/null)
    case "$st" in *READY*) break ;; esac
    i=$((i+1)); sleep 10
done
say "sim=$st tries=$i"

# --- 2b. force the radio on (bind CFUN=1) ---
# A vendor factory reset, a watchdog slot flip, or an airplane toggle can
# leave the modem parked in CFUN 4 (RF off) or CFUN 0 (minimal).  With the
# radio off the registration wait below can never match HOME/ROAMING, so the
# whole bring-up times out and there is no data.  Read AT+CFUN? and, only when
# it is not already 1, force full functionality.  CFUN=1 after a 4/0 state
# re-attaches the stack, so give it a moment to search before registration.
cf=$(rb 8 mipc_wan_cli --at_cmd 'AT+CFUN?' 2>/dev/null \
     | sed -n 's/.*CFUN:[[:space:]]*\([0-9][0-9]*\).*/\1/p' | head -n1)
if [ "$cf" = "1" ]; then
    say "cfun=1 (already)"
else
    rb 12 mipc_wan_cli --at_cmd 'AT+CFUN=1' >/dev/null 2>&1 || true
    say "cfun=1 (was ${cf:-unknown})"
    sleep 12
fi

# --- 3. wait for registration (never match NOT_REGISTERED) ---
i=0; reg=""
while [ $i -lt $REGWAT ]; do
    reg=$(rb 10 mipc_wan_cli --check_nw_status 2>/dev/null)
    case "$reg" in *REGISTER_STATE_HOME*|*REGISTER_STATE_ROAMING*) break ;; esac
    i=$((i+1)); sleep 10
done
say "reg=$reg tries=$i"

# --- 4. APN selection (custom override or IMSI auto-detect) ---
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

APN=""
if [ -s /data/custom_apn ]; then
    APN=$(tr -d ' \r\n' < /data/custom_apn)
fi
if [ -z "$APN" ]; then
    IMSI=$(rb 8 mipc_wan_cli --at_cmd 'AT+CIMI' 2>/dev/null | grep -oE '[0-9]{14,15}' | head -n1)
    APN=$(detect_apn "$IMSI")
fi
rb 8 mipc_wan_cli --apn_ia_set "{\"apn\":\"$APN\",\"protocol\":3,\"roaming_protocol\":3}" >/dev/null 2>&1 || true
say "apn=$APN"

# --- 5. data call ---
dc=""
r=""
i=0
while [ $i -lt "$DCWAIT" ]; do
    dc=$(rb 10 mipc_wan_cli --data_call_get 2>/dev/null)
    if echo "$dc" | grep -q '"iface"'; then
        say "data already up: $dc"
        break
    fi
    r=$(rb 40 mipc_wan_cli --data_call_act "{\"call_id\":1,\"apn\":\"$APN\",\"ip_type\":3,\"roaming_type\":3,\"auth_type\":0,\"username\":\"\",\"password\":\"\",\"bearer_bitmask\":\"0xfffdffff\",\"mtu\":0,\"mode\":1}" 2>&1)
    say "act[$i]=$r"
    if echo "$r" | grep -q '"result": 0'; then
        sleep 2
        dc=$(rb 10 mipc_wan_cli --data_call_get 2>/dev/null)
        break
    fi
    i=$((i+1)); sleep 10
done

meta="${dc:-$r}"
jstr() { echo "$meta" | sed -n "s/.*\"$1\"[[:space:]]*:[[:space:]]*\"\([^\"]*\)\".*/\1/p" | head -n 1; }
jnum() { echo "$meta" | sed -n "s/.*\"$1\"[[:space:]]*:[[:space:]]*\([0-9][0-9]*\).*/\1/p" | head -n 1; }

ACT_IF=$(jstr iface)
[ -z "$ACT_IF" ] && ACT_IF=$(jstr ifname)
if [ -z "$ACT_IF" ]; then
    for d in ccmni1 ccmni0 ccmni2 ccmni3 $(ls /sys/class/net 2>/dev/null | grep '^ccmni'); do
        if ip -6 addr show dev "$d" 2>/dev/null | grep -qiE 'inet6 2[0-9a-f]{3}:'; then
            ACT_IF="$d"; break
        fi
    done
fi
say "act_if=$ACT_IF"

V4_ADDR=$(jstr v4_addr)
V4_MASK=$(jnum v4_mask)
V4_GW=$(jstr v4_gw)
V6_GW=$(jstr v6_gw)
CLATD=$(jnum clatd)

if [ "$LAN_INTERNET" = "1" ]; then
    enable_lan_internet
fi

teardown_clat() {
    ip link set dev 464-clatd down 2>/dev/null || true
    ip route del default dev 464-clatd 2>/dev/null || true
    killall -9 464xlatcfg 2>/dev/null || true
    rm -f /var/run/464-clatd.pid 2>/dev/null || true
    [ -e /sys/class/net/464-clatd ] && echo del 464-clatd > /proc/net/nat46/control 2>/dev/null || true
}

setup_clat() {
    local v6_pfx cur_clat
    v6_pfx=$(ip -6 addr show dev "$ACT_IF" scope global 2>/dev/null | sed -n 's/.*inet6 \([^:]*:[^:]*:[^:]*:[^:]*\):.*/\1/p' | head -n 1)
    cur_clat=$(grep -o 'local.v6 [^/]*' /proc/net/nat46/control 2>/dev/null | awk '{print $2}')
    if [ -n "$cur_clat" ] && [ -e /sys/class/net/464-clatd ] && [ -n "$v6_pfx" ] && echo "$cur_clat" | grep -qi "^$v6_pfx:"; then
        CLAT_IP6="$cur_clat"
    else
        teardown_clat
        sleep 1
        CLAT_IP6=$(/sbin/464xlatcfg 464-clatd "$ACT_IF" 64:ff9b::/96 192.0.0.1 2>/dev/null)
        sleep 1
    fi
    [ -z "$CLAT_IP6" ] && CLAT_IP6=$(grep -o 'local.v6 [^/]*' /proc/net/nat46/control 2>/dev/null | awk '{print $2}')
    if [ -n "$CLAT_IP6" ]; then
        ip -6 rule del pref 4200000001 2>/dev/null || true
        ip -6 rule del iif 464-clatd failed_policy 2>/dev/null || true
        ip -6 rule del iif "$ACT_IF" failed_policy 2>/dev/null || true
        ip -6 rule del pref 0 2>/dev/null || true
        ip -6 rule del pref 1 2>/dev/null || true
        ip -6 rule add from all lookup local pref 1 2>/dev/null || true
        ip -6 rule add to "$CLAT_IP6" lookup prelocal pref 0 2>/dev/null || true
        ip -6 route replace "$CLAT_IP6" dev 464-clatd table prelocal 2>/dev/null || true
        ip link set dev 464-clatd mtu 1400 2>/dev/null || true
        ip link set dev 464-clatd up 2>/dev/null || true
        ip addr add 192.0.0.1/32 dev 464-clatd 2>/dev/null || true
        ip route replace default dev 464-clatd src 192.0.0.1 2>/dev/null || true
        # Forwarding/NAT rules for 464-clatd are installed by
        # enable_lan_internet; the default route above points at the CLAT.
        say "clat=$CLAT_IP6"
        return 0
    fi
    return 1
}

if [ -n "$ACT_IF" ]; then
    ip link set dev "$ACT_IF" up 2>/dev/null || true
    # Forwarding=1 ignores RA unless accept_ra=2
    echo 2 > "/proc/sys/net/ipv6/conf/$ACT_IF/accept_ra" 2>/dev/null || true
    sleep 1
    if ! ip -6 route show default 2>/dev/null | grep -q 'default' && [ -n "$V6_GW" ]; then
        ip -6 route replace default via "$V6_GW" dev "$ACT_IF" 2>/dev/null || true
    fi

    used_v4=0
    if [ -n "$V4_ADDR" ] && [ "$CLATD" != "1" ]; then
        teardown_clat
        ip addr replace "$V4_ADDR/${V4_MASK:-29}" dev "$ACT_IF" 2>/dev/null || true
        if [ -n "$V4_GW" ]; then
            ip route replace default via "$V4_GW" dev "$ACT_IF" 2>/dev/null || true
        else
            ip route replace default dev "$ACT_IF" 2>/dev/null || true
        fi
        # Native IPv4 is preferred whenever the PDP hands out V4_ADDR.  A
        # failed probe no longer moves the default route to 464XLAT: on this
        # unit the CLAT can exist yet pass no traffic (GSTATIC=000), which
        # broke both ODU-local and LAN internet.  The probe is bounded and
        # informational only.
        used_v4=1
        v4_ok=0
        i=0
        while [ $i -lt 2 ]; do
            if http_probe; then
                v4_ok=1
                break
            fi
            i=$((i+1))
            sleep 3
        done
        if [ "$v4_ok" = "1" ]; then
            say "v4=$V4_ADDR gw=$V4_GW dev=$ACT_IF probe=ok"
        else
            say "v4=$V4_ADDR gw=$V4_GW dev=$ACT_IF probe=pending"
        fi
    fi

    # 464XLAT/CLAT is only for IPv6-only pSIM calls (no V4_ADDR or the modem
    # reports clatd=1).
    if [ "$used_v4" = "0" ] && ip -6 addr show dev "$ACT_IF" 2>/dev/null | grep -qiE 'inet6 2[0-9a-f]{3}:'; then
        setup_clat || true
    fi
fi

# Connection start for the vendor status page (pSIM IPv4 or 464XLAT path).
if [ "$used_v4" = "1" ] || ip route show default 2>/dev/null | grep -q '464-clatd'; then
    date +%s > /tmp/vendor_conn_start 2>/dev/null || true
fi

# --- 6. router-side resolver ---
mkdir -p /tmp/fyi/sys /var/fyi/sys 2>/dev/null
cat > /tmp/fyi/sys/dns <<'DNS'
nameserver 1.1.1.1
nameserver 8.8.8.8
nameserver 2405:200:800::11
options timeout:2 attempts:2
DNS
[ -e /var/fyi/sys/dns ] && [ ! -L /var/fyi/sys/dns ] && \
    cp -f /tmp/fyi/sys/dns /var/fyi/sys/dns 2>/dev/null || true
say "resolver=1.1.1.1"

iptables -t mangle -C FORWARD -p tcp --tcp-flags SYN,RST SYN -j TCPMSS --set-mss 1340 2>/dev/null || iptables -t mangle -I FORWARD 1 -p tcp --tcp-flags SYN,RST SYN -j TCPMSS --set-mss 1340 2>/dev/null || true
iptables -t mangle -C POSTROUTING -p tcp --tcp-flags SYN,RST SYN -j TCPMSS --set-mss 1340 2>/dev/null || iptables -t mangle -I POSTROUTING 1 -p tcp --tcp-flags SYN,RST SYN -j TCPMSS --set-mss 1340 2>/dev/null || true

# Re-apply the saved SMS service-center number (AT+CSCA).  A reboot can wipe it
# from the modem; the SMS Settings page persists the user's value here so SMS
# keeps working without them re-entering it.
if [ -s /data/sms_smsc ]; then
    SMSC=$(tr -d ' \r\n' < /data/sms_smsc 2>/dev/null)
    case "$SMSC" in
        +[0-9]*|[0-9]*)
            case "$SMSC" in +*) TON=145 ;; *) TON=129 ;; esac
            CUR=$(rb 8 mipc_wan_cli --at_cmd 'AT+CSCA?' 2>/dev/null \
                  | sed -n 's/.*CSCA:[[:space:]]*"\([^"]*\)".*/\1/p' | head -n1)
            if [ "$CUR" != "$SMSC" ]; then
                rb 8 mipc_wan_cli --at_cmd 'AT+CMGF=1' >/dev/null 2>&1 || true
                rb 8 mipc_wan_cli --at_cmd "AT+CSCA=\"$SMSC\",$TON" >/dev/null 2>&1 || true
                say "smsc=$SMSC (re-applied, was ${CUR:-none})"
            fi
            ;;
    esac
fi

# Ensure LAN forwarding/NAT, resolver and DHCP survived the bring-up.
enable_lan_internet
ensure_psim_lan
say "lan_internet=$LAN_INTERNET"
say "done"
[ -x /data/vendor_status.sh ] && /data/vendor_status.sh refresh >/dev/null 2>&1 || true
