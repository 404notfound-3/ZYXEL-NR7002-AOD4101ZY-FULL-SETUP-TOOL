#!/bin/sh
# ==============================================================================
# Universal 5G CPE Unlock & Gateway Framework
# Target: Zyxel AOD4101ZY / NR7002 (MT6890 / T750)
#
# The stock Airtel eSIM path is:  ccc_be -> cm -> ccmni1 -> EoGRE gretap1
# and is supervised by hachi.  This script must never disable or stub any of
# those pieces; it only removes TR-069/logging and prepares the manual Jio
# pSIM path when /data/sim_mode says psim.
# ==============================================================================

# Single instance: rc.local and /etc/init.d/universal-cpe can both start this
# script on the same boot.  Two copies would fight over the modem and the
# quarantine, so the second one exits immediately.
LOCK=/tmp/universal_cpe.lock
if ! mkdir "$LOCK" 2>/dev/null; then
    old=$(cat "$LOCK/pid" 2>/dev/null)
    if [ -n "$old" ] && kill -0 "$old" 2>/dev/null; then
        exit 0
    fi
    rm -rf "$LOCK"
    mkdir "$LOCK" 2>/dev/null || exit 0
fi
echo $$ > "$LOCK/pid"
trap 'rm -rf "$LOCK"' EXIT INT TERM

echo "[+] Step 1: Safe ACS (TR-069/TR-369) firewall + DNS block; logging only..."
# IMPORTANT: /usr/sbin/cm, /usr/bin/ztr69 and /usr/bin/hachi are supervised by
# the stock firmware; chmod-000 or killing them can make the ODU reboot.
# Only emdlogger1/HostsUpdater may be disabled; TR-069/TR-369 is blocked at
# the firewall + DNS sinkhole layer by /data/zf_acs_block.sh.
for bin in /usr/bin/emdlogger1 /usr/sbin/HostsUpdater; do
    if [ -e "$bin" ] && [ -x "$bin" ]; then
        chmod 000 "$bin" 2>/dev/null || true
    fi
done
for p in $(ps | grep -E '[e]mdlogger1|[H]ostsUpdater' | awk '{print $1}'); do
    kill -9 "$p" 2>/dev/null || true
done
[ -x /data/zf_acs_block.sh ] && /data/zf_acs_block.sh >/dev/null 2>&1 || true

# Real-data bridge for the vendor connection-status page (both SIM modes).
[ -x /data/vendor_status.sh ] && /data/vendor_status.sh install >/dev/null 2>&1 || true

SIM_MODE=$(cat /data/sim_mode 2>/dev/null | tr -d ' \r\n')

# Reversible EoGRE-helper neutralization (shared with sim_switch.sh and
# net_up.sh).  cm/ztr69/hachi/scd stay executable and alive: the stock
# supervisor treats missing/stopped daemons as a fault and can reboot the ODU.
# Only the GRE helper agents are backed up once in /data/sim_quarantine and
# replaced by an exit-0 stub while pSIM is selected, then restored for eSIM.
QUAR=/data/sim_quarantine
GRE_FILES="/usr/script/greMonitorAgent.sh /usr/script/greTryToDoAgent.sh /usr/bin/SET_APLockingData.sh"
qname(){ echo "$1" | sed 's#^/##; s#/#__#g'; }
is_stub(){ [ "$(wc -c < "$1" 2>/dev/null | tr -d ' ')" = "17" ] && grep -q '^exit 0$' "$1" 2>/dev/null; }
quarantine_gre() {
    mkdir -p "$QUAR" 2>/dev/null
    for f in $GRE_FILES; do
        [ -e "$f" ] || continue
        b="$QUAR/$(qname "$f")"
        if [ ! -s "$b" ] && ! is_stub "$f"; then
            cp -p "$f" "$b" 2>/dev/null || true
        fi
        if ! is_stub "$f"; then
            printf '#!/bin/sh\nexit 0\n' > "$f" 2>/dev/null || true
        fi
        chmod 755 "$f" 2>/dev/null || true
    done
}
restore_quarantine() {
    for f in $GRE_FILES; do
        b="$QUAR/$(qname "$f")"
        if [ -s "$b" ] && ! is_stub "$b"; then
            cp -f "$b" "$f" 2>/dev/null || true
        fi
        [ -e "$f" ] && chmod 755 "$f" 2>/dev/null || true
    done
    chmod 755 /usr/sbin/cm /usr/bin/ztr69 /usr/bin/obuspa /usr/sbin/obuspa \
              /bin/obuspa /usr/bin/hachi /usr/bin/scd /usr/bin/ccc_be 2>/dev/null || true
}

# Restore anything an older revision of this repo damaged.
heal() {
    src=$1; dst=$2
    [ -x "$src" ] || return 0
    if [ ! -s "$dst" ] || [ "$(wc -c < "$dst" 2>/dev/null || echo 0)" -lt 100 ]; then
        cp -f "$src" "$dst" 2>/dev/null && chmod 755 "$dst" 2>/dev/null
    fi
}

case "$SIM_MODE" in
    psim|PSIM)
        quarantine_gre
        # Kill only EoGRE helper processes; cm/scd/hachi stay alive.
        for p in $(ps | grep -E '[g]reMonitorAgent|[g]reTryToDoAgent|[g]reMonitorStrategy|[g]reTryToDoStrategy|[g]reMonitor\.sh|[g]reTryToDo\.sh' | awk '{print $1}'); do
            kill -9 "$p" 2>/dev/null || true
        done
        for d in gretap1 gretap0 gre1 gre0; do
            ip link del "$d" 2>/dev/null || true
        done
        ;;
    *)
        restore_quarantine
        heal /rom/usr/script/greMonitorAgent.sh /usr/script/greMonitorAgent.sh
        heal /rom/usr/script/greTryToDoAgent.sh /usr/script/greTryToDoAgent.sh
        heal /rom/usr/bin/SET_APLockingData.sh /usr/bin/SET_APLockingData.sh
        chmod 755 /usr/sbin/cm /usr/bin/scd /usr/bin/ccc_be /usr/bin/hachi \
                  /usr/bin/greTool 2>/dev/null || true
        ;;
esac

switch an8855 acl set en 0 2>/dev/null || true
switch an8855 acl clear rule 2>/dev/null || true
switch an8855 acl clear udfRule 2>/dev/null || true
switch an8855 acl clear action 2>/dev/null || true

/etc/init.d/mdlogger disable 2>/dev/null || true
/etc/init.d/mdlogger stop 2>/dev/null || true

# scd is the stock AP<->modem watchdog; set modem_reboot_ap=0 so it never
# reboots the AP.  Keep it enabled for eSIM; in pSIM mode its service is
# stopped (never chmod-000ed) so it cannot restart the vendor cm.
uci set scd.features.modem_reboot_ap="0" 2>/dev/null || true
uci commit scd 2>/dev/null || true
if [ -x /etc/init.d/scd ]; then
    case "$SIM_MODE" in
        psim|PSIM)
            /etc/init.d/scd stop 2>/dev/null || true
            ;;
        *)
            /etc/init.d/scd enable 2>/dev/null || true
            /etc/init.d/scd start 2>/dev/null || true
            ;;
    esac
fi

for cf in /etc/crontabs/* /var/spool/cron/crontabs/* /etc/crontab; do
    [ -f "$cf" ] && sed -i '/cmdsh/d; /luci-main-web/d' "$cf" 2>/dev/null || true
done
killall -9 cmdsh 2>/dev/null || true

echo "[+] Step 2: Ensuring Root Shell & Passwords..."
mkdir -p /root
if ! grep -q '^root:' /etc/passwd 2>/dev/null; then
    printf 'root:x:0:0:root:/root:/bin/sh\n' > /tmp/passwd.new
    cat /etc/passwd >> /tmp/passwd.new
    mv /tmp/passwd.new /etc/passwd
fi
sed -i 's#^root:[^:]*:[^:]*:[^:]*:[^:]*:[^:]*:.*#root:x:0:0:root:/root:/bin/sh#' /etc/passwd
sed -i 's#/bin/cmdsh#/bin/sh#g' /etc/passwd

if [ -f /data/root_shadow.line ]; then
    HASH=$(tr -d '\r\n' < /data/root_shadow.line)
    HASH=${HASH#root:}
    if [ -n "$HASH" ]; then
        awk -v h="$HASH" 'BEGIN{FS=OFS=":"} $1=="root"{$2=h}1' /etc/shadow > /tmp/shadow.new && mv /tmp/shadow.new /etc/shadow
        chmod 600 /etc/shadow
    fi
fi

# No ADB-over-TCP: keep the USB ADB service disabled.
uci set usb.adb.service_adb_enable="0" 2>/dev/null || true
uci set usb.config.mipcboot="0" 2>/dev/null || true
uci commit usb 2>/dev/null || true

echo "[+] Step 3: Radio ON, saved SIM slot, RAT & Band Mask..."
WANT=""
case "$SIM_MODE" in
    esim|ESIM) WANT=2 ;;
    psim|PSIM) WANT=1 ;;
    *)
        # No saved choice: leave the slot exactly as it is (never force pSIM).
        ;;
esac
if [ -n "$WANT" ]; then
    NOW=$(mipc_wan_cli --at_cmd 'AT+ESIMMAP?' 2>/dev/null \
          | tr -d '\r' \
          | sed -n 's/.*ESIMMAP:[[:space:]]*\([0-9][0-9]*\).*/\1/p' | head -n1)
    if [ "$NOW" != "$WANT" ]; then
        # MediaTek only accepts the slot change with the radio off, and needs
        # ~25 s before ESIMMAP/CFUN read the new value.  No --sim_mapping call:
        # the modem derives SIM0/SIM1 itself and the extra call only races.
        mipc_wan_cli --at_cmd 'AT+CFUN=4' >/dev/null 2>&1 || true
        sleep 5
        mipc_wan_cli --at_cmd "AT+ESIMMAP=$WANT" >/dev/null 2>&1 || true
        sleep 25
    fi
fi
mipc_wan_cli --at_cmd 'AT+CFUN=1' >/dev/null 2>&1 || true

# The physical pSIM slot needs this unit's own ESMLCK unlock before APN/data.
if [ "$SIM_MODE" = "psim" ] || [ "$SIM_MODE" = "PSIM" ]; then
    [ -x /data/sim_unlock.sh ] && /data/sim_unlock.sh >/tmp/sim_unlock_boot.log 2>&1
fi

TARGET_RAT="19"
if [ -s /data/custom_rat ]; then
    TARGET_RAT=$(tr -d ' \r\n' < /data/custom_rat)
elif [ -s /etc/custom_rat ]; then
    TARGET_RAT=$(tr -d ' \r\n' < /etc/custom_rat)
fi
# Jio pSIM needs 4G/5G attach (19); a stale 5G SA-only override (15) leaves
# the first data call unregistered on a cold boot.  Clear it in pSIM mode so
# plug-and-play works on the first attempt.  4G-only (3) and auto (21) stay.
case "$SIM_MODE" in
    psim|PSIM)
        if [ "$TARGET_RAT" = "15" ]; then
            TARGET_RAT="19"
            rm -f /data/custom_rat /etc/custom_rat 2>/dev/null || true
            echo "[+] pSIM: ignored stale 5G-only RAT override (15) -> 19"
        fi
        ;;
esac
NOW_RAT=$(mipc_wan_cli --nw_get_rat 2>/dev/null \
          | sed -n 's/.*Mode Value:[[:space:]]*\([0-9][0-9]*\).*/\1/p' | head -n1)
if [ "$NOW_RAT" != "$TARGET_RAT" ]; then
    mipc_wan_cli --nw_set_rat "$TARGET_RAT" >/dev/null 2>&1 || true
fi

IMSI=$(mipc_wan_cli --at_cmd 'AT+CIMI' 2>/dev/null | grep -oE '[0-9]{14,15}' | head -n 1)
printf '%s\n' "$IMSI" > /tmp/last_imsi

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

# The eSIM APN/PDP belongs to the stock cm; never override it here.
if [ "$SIM_MODE" = "psim" ] || [ "$SIM_MODE" = "PSIM" ]; then
    APN=""
    if [ -s /data/custom_apn ]; then
        APN=$(tr -d ' \r\n' < /data/custom_apn)
    else
        APN=$(detect_apn "$IMSI")
    fi
    echo "[+] Detected IMSI='${IMSI:-none}' -> APN='$APN'"
    mipc_wan_cli --apn_ia_set "{\"apn\":\"$APN\",\"protocol\":3,\"roaming_protocol\":3}" >/dev/null 2>&1 || true
    mipc_wan_cli --at_cmd "AT+CGDCONT=1,\"IPV4V6\",\"$APN\"" >/dev/null 2>&1 || true
    mipc_wan_cli --at_cmd "AT+CGDCONT=2,\"IPV4V6\",\"$APN\"" >/dev/null 2>&1 || true
else
    echo "[+] eSIM mode: stock cm owns the Airtel APN (IMSI='${IMSI:-none}')"
fi

[ -s /data/custom_epbseh ] && [ ! -e /etc/custom_epbseh ] && ln -sf /data/custom_epbseh /etc/custom_epbseh
DEFAULT_EPBSEH='"00000082","00000091","0000000500000080","000000050000008000002000"'
if [ -s /etc/custom_epbseh ]; then
    BAND_MASK=$(tr -d ' \r\n' < /etc/custom_epbseh)
else
    BAND_MASK="$DEFAULT_EPBSEH"
fi
mipc_wan_cli --at_cmd "AT+EPBSEH=$BAND_MASK" >/dev/null 2>&1 || true

# ==============================================================================
# The remaining NAT/464XLAT setup is for the manual Jio pSIM path only.
# The vendor eSIM path uses Airtel's own EoGRE bridge and must be left alone.
# ==============================================================================
if [ "$SIM_MODE" = "psim" ] || [ "$SIM_MODE" = "PSIM" ]; then
    echo "[+] Step 4: pSIM - Flushing GRE bridge rules & configuring NAT/TCPMSS..."
    ebtables -F 2>/dev/null || true
    ebtables -t broute -F 2>/dev/null || true
    ebtables -t nat -F 2>/dev/null || true
    iptables -F GRE_FORWARD 2>/dev/null || true
    ip6tables -F GRE_FORWARD 2>/dev/null || true

    iptables -C INPUT -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT 2>/dev/null || iptables -I INPUT 1 -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT 2>/dev/null || true
    iptables -C INPUT -i lo -j ACCEPT 2>/dev/null || iptables -I INPUT 1 -i lo -j ACCEPT 2>/dev/null || true
    iptables -C INPUT -i 464-clatd -j ACCEPT 2>/dev/null || iptables -I INPUT 1 -i 464-clatd -j ACCEPT 2>/dev/null || true
    iptables -C INPUT -i br0 -j ACCEPT 2>/dev/null || iptables -I INPUT 1 -i br0 -j ACCEPT 2>/dev/null || true

    ip6tables -C INPUT -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT 2>/dev/null || ip6tables -I INPUT 1 -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT 2>/dev/null || true
    ip6tables -C INPUT -i lo -j ACCEPT 2>/dev/null || ip6tables -I INPUT 1 -i lo -j ACCEPT 2>/dev/null || true
    ip6tables -C INPUT -i 464-clatd -j ACCEPT 2>/dev/null || ip6tables -I INPUT 1 -i 464-clatd -j ACCEPT 2>/dev/null || true
    ip6tables -C INPUT -i br0 -j ACCEPT 2>/dev/null || ip6tables -I INPUT 1 -i br0 -j ACCEPT 2>/dev/null || true

    # pSIM LAN internet: Ethernet LAN clients and a downstream router on br0
    # are forwarded/NATed to the cellular WAN (native ccmni IPv4 or 464-clatd).
    # Remove legacy management-only DROP rules and old per-interface rules,
    # then install the clean wildcard set at the top of FORWARD (ahead of the
    # vendor GRE_FORWARD / DROP chains).
    echo 1 > /proc/sys/net/ipv4/ip_forward 2>/dev/null || true
    echo 1 > /proc/sys/net/ipv6/conf/all/forwarding 2>/dev/null || true
    ip link set br0 up 2>/dev/null || true
    ip -4 addr show br0 2>/dev/null | grep -q '192.168.0.1/24' || \
        ip addr replace 192.168.0.1/24 dev br0 2>/dev/null || true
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
    for d in ccmni+ 464-clatd; do
        if ! iptables -S FORWARD 2>/dev/null | awk -v d="$d" '
            /GRE_FORWARD/ { gre=1 }
            !gre && index($0, "-i br0 -o " d " -j ACCEPT") { a=1 }
            !gre && index($0, "-i " d " -o br0 -j ACCEPT") { b=1 }
            END { exit (a && b) ? 0 : 1 }'; then
            iptables -I FORWARD 1 -i br0 -o "$d" -j ACCEPT 2>/dev/null || true
            iptables -I FORWARD 1 -i "$d" -o br0 -j ACCEPT 2>/dev/null || true
        fi
        if ! ip6tables -S FORWARD 2>/dev/null | awk -v d="$d" '
            /GRE_FORWARD/ { gre=1 }
            !gre && index($0, "-i br0 -o " d " -j ACCEPT") { a=1 }
            !gre && index($0, "-i " d " -o br0 -j ACCEPT") { b=1 }
            END { exit (a && b) ? 0 : 1 }'; then
            ip6tables -I FORWARD 1 -i br0 -o "$d" -j ACCEPT 2>/dev/null || true
            ip6tables -I FORWARD 1 -i "$d" -o br0 -j ACCEPT 2>/dev/null || true
        fi
        iptables -t nat -C POSTROUTING -o "$d" -j MASQUERADE 2>/dev/null || \
            iptables -t nat -I POSTROUTING 1 -o "$d" -j MASQUERADE 2>/dev/null || true
        iptables -t nat -C NAT_POSTROUTING -o "$d" -j MASQUERADE 2>/dev/null || \
            iptables -t nat -I NAT_POSTROUTING 1 -o "$d" -j MASQUERADE 2>/dev/null || true
    done

    iptables -t mangle -C FORWARD -p tcp --tcp-flags SYN,RST SYN -j TCPMSS --set-mss 1340 2>/dev/null || iptables -t mangle -I FORWARD 1 -p tcp --tcp-flags SYN,RST SYN -j TCPMSS --set-mss 1340 2>/dev/null || true
    iptables -t mangle -C POSTROUTING -p tcp --tcp-flags SYN,RST SYN -j TCPMSS --set-mss 1340 2>/dev/null || iptables -t mangle -I POSTROUTING 1 -p tcp --tcp-flags SYN,RST SYN -j TCPMSS --set-mss 1340 2>/dev/null || true
    ip6tables -t mangle -C FORWARD -p tcp --tcp-flags SYN,RST SYN -j TCPMSS --clamp-mss-to-pmtu 2>/dev/null || ip6tables -t mangle -I FORWARD 1 -p tcp --tcp-flags SYN,RST SYN -j TCPMSS --clamp-mss-to-pmtu 2>/dev/null || true

    echo "[+] Step 5: pSIM - Configuring 464XLAT (CLAT) & prelocal IPv6 Routing..."
    ACT_IF=""
    for d in ccmni1 ccmni0 ccmni2 ccmni3 $(ls /sys/class/net 2>/dev/null | grep '^ccmni'); do
        if ip -6 addr show dev "$d" 2>/dev/null | grep -qiE 'inet6 2[0-9a-f]{3}:'; then
            ACT_IF="$d"
            break
        fi
    done

    if [ -n "$ACT_IF" ] && ! ip route show default 2>/dev/null | grep -q 'dev ccmni'; then
        echo 2 > "/proc/sys/net/ipv6/conf/$ACT_IF/accept_ra" 2>/dev/null || true
        if ip -4 addr show dev "$ACT_IF" 2>/dev/null | grep -q 'inet '; then
            # Native IPv4 WAN: net_up.sh installs the IPv4 default route and
            # Step 4 already enabled LAN forwarding/NAT for ccmni+.
            :
        else
            CLAT_IP6=$(grep -o 'local.v6 [^/]*' /proc/net/nat46/control 2>/dev/null | awk '{print $2}')
            if [ -z "$CLAT_IP6" ] || ! ip link show dev 464-clatd >/dev/null 2>&1; then
                ip link set dev 464-clatd down 2>/dev/null || true
                killall -9 464xlatcfg 2>/dev/null || true
                rm -f /var/run/464-clatd.pid 2>/dev/null || true
                [ -e /sys/class/net/464-clatd ] && echo del 464-clatd > /proc/net/nat46/control 2>/dev/null || true
                sleep 1
                CLAT_IP6=$(/sbin/464xlatcfg 464-clatd "$ACT_IF" 64:ff9b::/96 192.0.0.1 2>/dev/null || true)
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
            fi
        fi
    fi
else
    echo "[+] eSIM mode: leaving the stock EoGRE/NAT path untouched"
fi

# Bring the selected path up now; the watchdog will keep it there.
case "$SIM_MODE" in
    psim|PSIM) [ -x /data/net_up.sh ] && /data/net_up.sh ;;
    esim|ESIM) [ -x /data/vendor_up.sh ] && /data/vendor_up.sh ;;
esac

echo "[+] Universal CPE Unlock Complete!"
