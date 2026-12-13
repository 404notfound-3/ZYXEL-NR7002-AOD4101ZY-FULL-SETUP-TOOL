#!/bin/sh
# Safe ACS / TR-069 / TR-369 block (idempotent, never kills stock daemons).
# /usr/sbin/cm, /usr/bin/ztr69, /usr/bin/hachi and obuspa are supervised by the
# stock firmware; chmod-000 or killing them can make the ODU reboot.  Keep
# them executable and alive; block ACS at the firewall (WAN-side management
# ports + 7547) and with DNS sinkholes instead.
PATH=/usr/sbin:/usr/bin:/sbin:/bin
export PATH

ACS_DOMS="testacs.airtelbroadband.in verne.corteca.airtelbroadband.in gre.fwabng.airtelbroadband.in"

# 1. Heal executables damaged by older revisions.
for _f in /usr/sbin/cm /usr/bin/ztr69 /usr/bin/obuspa /usr/sbin/obuspa \
          /bin/obuspa /usr/bin/hachi /usr/bin/scd /usr/bin/ccc_be; do
    [ -e "$_f" ] && chmod 755 "$_f" 2>/dev/null || true
done

# 2. Firewall: drop WAN-side management ports on ccmni+/464-clatd and the
#    modem management ports 17171/17172 on br0; drop outbound CWMP 7547.
_rule4() {
    _chain=$1; shift
    iptables -C "$_chain" "$@" 2>/dev/null || \
        iptables -I "$_chain" 1 "$@" 2>/dev/null || true
}
_rule6() {
    _chain=$1; shift
    ip6tables -C "$_chain" "$@" 2>/dev/null || \
        ip6tables -I "$_chain" 1 "$@" 2>/dev/null || true
}
for _p in 22 23 80 443 5555 7547 8443 17171 17172; do
    _rule4 INPUT -i ccmni+ -p tcp --dport "$_p" -j DROP
    _rule4 INPUT -i 464-clatd -p tcp --dport "$_p" -j DROP
    _rule6 INPUT -i ccmni+ -p tcp --dport "$_p" -j DROP
done
for _p in 17171 17172; do
    _rule4 INPUT -i br0 -p tcp --dport "$_p" -j DROP
    _rule6 INPUT -i br0 -p tcp --dport "$_p" -j DROP
done
_rule4 OUTPUT -p tcp --dport 7547 -j DROP
_rule6 OUTPUT -p tcp --dport 7547 -j DROP

# 3. DNS sinkholes (IPv4 + IPv6) in the dnsmasq addn-hosts file and /etc/hosts.
mkdir -p /tmp 2>/dev/null || true
for _d in $ACS_DOMS; do
    for _ip in 127.0.0.1 ::1; do
        grep -qE "^[[:space:]]*${_ip}[[:space:]]+${_d}([[:space:]]|$)" /tmp/dnsmasq_localhost.conf 2>/dev/null || \
            printf '%s %s\n' "$_ip" "$_d" >> /tmp/dnsmasq_localhost.conf 2>/dev/null || true
        grep -qE "^[[:space:]]*${_ip}[[:space:]]+${_d}([[:space:]]|$)" /etc/hosts 2>/dev/null || \
            printf '%s %s\n' "$_ip" "$_d" >> /etc/hosts 2>/dev/null || true
    done
done

# Optional UCI mirror for the vendor DHCP/dnsmasq config (commit only on change).
if command -v uci >/dev/null 2>&1 && uci -q get 'dhcp.@dnsmasq[0]' >/dev/null 2>&1; then
    _chg=0
    for _d in $ACS_DOMS; do
        for _ip in 127.0.0.1 ::1; do
            uci -q get 'dhcp.@dnsmasq[0].address' 2>/dev/null | grep -q "/${_d}/${_ip}" && continue
            uci add_list 'dhcp.@dnsmasq[0].address'="/${_d}/${_ip}" 2>/dev/null && _chg=1
        done
    done
    [ "$_chg" = "1" ] && uci commit dhcp 2>/dev/null || true
fi

killall -HUP dnsmasq 2>/dev/null || true
exit 0
