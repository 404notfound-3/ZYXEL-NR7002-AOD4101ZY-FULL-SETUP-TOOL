#!/bin/sh
# Runtime scripts must not inherit the interactive read gate from a login
# shell: automation runs as root and needs its own tools on PATH.
PATH=/usr/sbin:/usr/bin:/sbin:/bin
export PATH
# Switch between the Airtel eSIM (vendor cm + EoGRE) and the Jio pSIM
# (manual data call).  No eSIM profile or user file is ever deleted; the
# slot is changed only through the modem's own AT/ESIMMAP interface.
#
#   /data/sim_switch.sh esim   # "Revert back to use eSIM"
#   /data/sim_switch.sh psim   # "Apply settings to use pSIM"
#
# The saved intent is written before the radio is touched, so a wedged modem
# or a dropped SSH session cannot leave the watchdog fighting a stale slot.
LOG=/tmp/sim_switch.log
LOCK=/tmp/sim_switch.lock
say(){ echo "$(date '+%H:%M:%S') $*" >>$LOG; }

# IMSI -> data APN for Indian pSIM carriers.  Kept in step with net_up.sh's
# detect_apn so an auto-detected pSIM (no explicit /data/psim_apn override)
# brings the data call up on the right APN for Jio / VI / BSNL / Airtel / MTNL.
carrier_apn() {
    case "$1" in
        405840*|40585[4-9]*|40586[0-9]*|40587[0-4]*) echo "jionet" ;;
        40402*|40403*|40410*|40416*|40431*|40440*|40445*|40449*|40470*|40490*|40492*|40493*|40494*|40495*|40496*|40497*|40498*|40551*|40552*|40553*|40554*|40555*|40556*) echo "airtelfwamdu.com" ;;
        40401*|40404*|40405*|40407*|40411*|40412*|40413*|40414*|40415*|40419*|40420*|40421*|40422*|40424*|40427*|40430*|40443*|40446*|40456*|40460*|40478*|40482*|40484*|40486*|40487*|40488*|40489*|40566*|40567*|40570*|405750*|405751*|405752*|405753*|405754*|405755*|405756*|405799*|405845*|405846*|405848*|405849*|405850*|405851*|405852*|405853*) echo "www" ;;
        40434*|40438*|40451*|40453*|40454*|40455*|40457*|40458*|40459*|40462*|40464*|40466*|40471*|40472*|40473*|40474*|40475*|40476*|40477*|40479*|40480*|40481*) echo "bsnlnet" ;;
        40468*|40469*) echo "mtnl.net" ;;
        *) echo "jionet" ;;
    esac
}

# --manual marks a deliberate LuCI/tool action.  The current physical pSIM
# presence is recorded in /data/sim_auto_hold so sim_auto.sh does not undo the
# choice until the pSIM is actually inserted or removed.  Presence is read
# slot-aware: AT+ESIMS? is only the pSIM when slot 1 is active, otherwise the
# +ESIMS URC watcher's /tmp/psim_present hint is used.
MANUAL=0
[ "$2" = "--manual" ] && MANUAL=1

MODE=$(echo "$1" | tr 'A-Z' 'a-z')
case "$MODE" in
    esim) WANT=2; APN=airtelfwamdu.com; PREFIX=404 ;;
    psim) WANT=1
          # pSIM carrier is fully generic (Jio / VI / BSNL / Airtel).  If the
          # management tool wrote an explicit APN to /data/psim_apn it is used
          # verbatim; otherwise APN is left EMPTY here and auto-detected from the
          # live IMSI further down (carrier_apn), so any Indian pSIM connects
          # without being forced onto a wrong APN.  PREFIX defaults to 40, which
          # matches any Indian MNO (404 BSNL/Airtel/VI, 405 Jio/VI/Airtel); the
          # tool may pin it to the live MCC via /data/psim_prefix.
          APN=$(cat /data/psim_apn 2>/dev/null | tr -d ' \r\n')
          PREFIX=$(cat /data/psim_prefix 2>/dev/null | tr -d ' \r\n'); [ -n "$PREFIX" ] || PREFIX=40
          ;;
    *) echo "usage: $0 esim|psim"; exit 2 ;;
esac

if ! mkdir "$LOCK" 2>/dev/null; then
    old=$(cat "$LOCK/pid" 2>/dev/null)
    if [ -n "$old" ] && kill -0 "$old" 2>/dev/null; then
        say "switch already running (pid $old), skip"
        echo "ZF_SWITCH_BUSY=1"
        exit 0
    fi
    rm -rf "$LOCK"
    mkdir "$LOCK" 2>/dev/null || exit 0
fi
echo $$ > "$LOCK/pid"
cleanup_lock() {
    [ "$(cat "$LOCK/pid" 2>/dev/null)" = "$$" ] && rm -rf "$LOCK"
}
trap cleanup_lock EXIT INT TERM
# A dropped telnet/SSH management session must not abort a slot change.
trap '' HUP

rb() { _s=$1; shift; "$@" >/tmp/zf_ss.$$ 2>&1 & _p=$!; _i=0
       while [ $_i -lt $_s ] && kill -0 $_p 2>/dev/null; do sleep 1; _i=$((_i+1)); done
       kill -9 $_p 2>/dev/null; cat /tmp/zf_ss.$$ 2>/dev/null; rm -f /tmp/zf_ss.$$; }

# Publish the live physical pSIM presence and persist the last known value so
# the URC watcher and auto-switcher survive a restart in eSIM-active mode.
publish_presence(){
    case "$1" in
        0|1)
            printf '%s\n' "$1" > /tmp/psim_present 2>/dev/null || true
            printf '%s\n' "$1" > /data/psim_present_last.tmp 2>/dev/null && \
                mv -f /data/psim_present_last.tmp /data/psim_present_last 2>/dev/null || true
            ;;
    esac
}

# CFUN cycles and slot changes can drop the modem's +ESIMS URC subscription.
# Ask the watcher to re-arm immediately as well as submitting AT+ESIMS=1 now.
rearm_urc(){
    rb 8 mipc_wan_cli --at_cmd 'AT+ESIMS=1' >/dev/null 2>&1 || true
    : > /tmp/sim_urc.rearm 2>/dev/null || true
}

# Jio's 464XLAT call drops ICMP to public addresses while TCP/HTTP works, so
# never use ping as the pSIM health check.  Prefer /usr/bin/curl with a hard
# max-time; wget(1) can block for a long time on a dead route.
tcp_probe() {
    if [ -x /usr/bin/curl ]; then
        /usr/bin/curl -s --connect-timeout 4 --max-time 6 -o /dev/null \
            http://1.1.1.1/ >/dev/null 2>&1
        return $?
    fi
    command -v wget >/dev/null 2>&1 || return 1
    wget -q -O /dev/null -T 6 http://1.1.1.1/ >/dev/null 2>&1
}

# ---------------------------------------------------------------------------
# Reversible neutralization of the EoGRE helper agents.
# dc-voltage makes pSIM work by permanently chmod-000ing cm/scd and
# overwriting the GRE agents; that kills eSIM for good and the stock
# supervisor can reboot the ODU when cm/hachi/ztr69 disappear.  We keep the
# original agent scripts under /data/sim_quarantine, replace them with an
# exit-0 stub only while pSIM is active, and restore them byte-for-byte for
# eSIM.  cm/scd/hachi/ztr69/obuspa are never chmod-000ed or killed.
# ---------------------------------------------------------------------------
QUAR=/data/sim_quarantine
GRE_FILES="/usr/script/greMonitorAgent.sh /usr/script/greTryToDoAgent.sh /usr/bin/SET_APLockingData.sh"
LEGACY_FILES="/usr/sbin/cm /usr/bin/scd /usr/bin/hachi /usr/bin/ztr69 /usr/bin/obuspa /usr/sbin/obuspa /bin/obuspa"
qname(){ echo "$1" | sed 's#^/##; s#/#__#g'; }
is_stub(){ [ "$(wc -c < "$1" 2>/dev/null | tr -d ' ')" = "17" ] && grep -q '^exit 0$' "$1" 2>/dev/null; }

quarantine_vendor() {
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
    chmod 755 /usr/sbin/cm /usr/bin/scd /usr/bin/hachi /usr/bin/ztr69 \
              /usr/bin/obuspa /usr/sbin/obuspa /bin/obuspa 2>/dev/null || true
    say "GRE helper agents neutralized (restorable; cm/scd/hachi kept alive)"
}

restore_vendor() {
    for f in $GRE_FILES; do
        b="$QUAR/$(qname "$f")"
        if [ -s "$b" ] && ! is_stub "$b"; then
            cp -f "$b" "$f" 2>/dev/null || true
        fi
        [ -e "$f" ] && chmod 755 "$f" 2>/dev/null || true
    done
    # Heal anything an older revision quarantined with chmod-000 / backup.
    for f in $LEGACY_FILES; do
        b="$QUAR/$(qname "$f")"
        if [ -s "$b" ] && [ ! -x "$f" ]; then
            cp -f "$b" "$f" 2>/dev/null || true
        fi
        [ -e "$f" ] && chmod 755 "$f" 2>/dev/null || true
    done
    [ -x /etc/init.d/scd ] && /etc/init.d/scd enable 2>/dev/null || true
    [ -x /data/zf_acs_block.sh ] && /data/zf_acs_block.sh >/dev/null 2>&1 || true
    say "vendor cellular files restored"
}

# AT+ESIMS? follows the *active* slot: slot 1 is the physical pSIM, while in
# eSIM mode its "1" only means the eSIM is present.  The URC watcher publishes
# the real physical pSIM in /tmp/psim_present for the eSIM-active case.
psim_present_now() {
    s=$(rb 8 mipc_wan_cli --at_cmd 'AT+ESIMMAP?' 2>/dev/null \
        | grep -oE 'ESIMMAP: [0-9]+' | head -n1 | grep -oE '[0-9]+')
    case "$s" in
        1) rb 8 mipc_wan_cli --at_cmd 'AT+ESIMS?' 2>/dev/null \
           | grep -oE '\+ESIMS: [01]' | head -n1 | grep -oE '[01]' ;;
        2) h=$(cat /tmp/psim_present 2>/dev/null | tr -d ' \r\n')
           case "$h" in
               0|1) echo "$h" ;;
               *) cat /data/psim_present_last 2>/dev/null | tr -d ' \r\n' \
                  | grep -E '^[01]$' ;;
           esac ;;
        *) echo "" ;;
    esac
}

# Snapshot the physical pSIM presence while the old slot is still active.
# Only slot 1 can be queried through AT+ESIMS?; in eSIM mode this uses the URC
# watcher's hint with the persisted last-known value as fallback.
PRES_START=$(psim_present_now)
case "$PRES_START" in 0|1) ;; *) PRES_START="" ;; esac

if [ "$MANUAL" = "1" ]; then
    PRES=$PRES_START
    case "$PRES" in
        0|1) printf '%s\n' "$PRES" > /data/sim_auto_hold ;;
        *)   rm -f /data/sim_auto_hold 2>/dev/null || true ;;
    esac
    rm -f /data/sim_auto_fail 2>/dev/null || true
    say "manual action, hold presence=${PRES:-unknown}"
fi

# Never kill a working eSIM path for a pSIM switch when the physical pSIM is
# known to be absent (the +ESIMS URC watcher says 0).  "unknown" is allowed
# for a manual action so a missing watcher cannot block the button.
if [ "$MODE" = "psim" ]; then
    CURSLOT=$(rb 8 mipc_wan_cli --at_cmd 'AT+ESIMMAP?' 2>/dev/null \
        | sed -n 's/.*ESIMMAP:[[:space:]]*\([0-9][0-9]*\).*/\1/p' | head -n1)
    if [ "$CURSLOT" = "2" ]; then
        PRES=$PRES_START
        if [ "$PRES" = "0" ]; then
            say "refusing pSIM switch: physical pSIM absent (URC present=0)"
            echo "ZF_MODE=psim"
            echo "ZF_PSIM_ABSENT=1"
            echo "ZF_SIM_APPLIED"
            exit 3
        fi
    fi
fi

say "switch -> $MODE"
echo "$MODE" > /data/sim_mode
rm -f /tmp/vendor_conn_start 2>/dev/null || true
[ -x /data/vendor_status.sh ] && /data/vendor_status.sh install >/dev/null 2>&1 || true
# Never clobber the saved pSIM APN when going back to the vendor eSIM path.
# For pSIM: seed custom_apn only when an explicit APN override is set; when it
# is empty (auto-detect) clear any stale value so net_up / the data path below
# pick the APN from the live IMSI instead of reusing a previous carrier's.
if [ "$MODE" = "psim" ]; then
    if [ -n "$APN" ]; then echo "$APN" > /data/custom_apn; else rm -f /data/custom_apn 2>/dev/null || true; fi
fi
printf '' > /tmp/last_imsi 2>/dev/null || true
rm -rf /tmp/net_up.lock 2>/dev/null || true

# The stock scd watchdog must not reboot the AP while cm is not driving the
# slot change.  Keep the modem_reboot_ap action off; scd itself is not
# chmod-000ed or killed.
uci set scd.features.modem_reboot_ap='0' 2>/dev/null || true
uci commit scd 2>/dev/null || true

# ---------------------------------------------------------------------------
# 1. Stop both data paths and all recovery loops that could race us.
# ---------------------------------------------------------------------------
# pSIM: neutralize the EoGRE helper agents (backed up under /data/sim_quarantine)
# so ccc_be/hachi cannot stack Airtel GRE on the Jio call.  cm/scd/hachi stay
# executable & alive; restore_vendor brings the agents back for eSIM.
if [ "$MODE" = "psim" ]; then
    quarantine_vendor
    [ -x /etc/init.d/scd ] && /etc/init.d/scd stop 2>/dev/null || true
    [ -x /data/zf_acs_block.sh ] && /data/zf_acs_block.sh >/dev/null 2>&1 || true
fi

# The bring-up scripts may be sleeping in a modem wait loop; let them die
# before the slot changes, otherwise they can restart the old path.
for p in $(ps | grep -E '[v]endor_up\.sh|[n]et_up\.sh' | awk '{print $1}'); do
    kill -9 "$p" 2>/dev/null || true
done
rm -rf /tmp/vendor_up.lock /tmp/net_up.lock 2>/dev/null || true
killall -9 mipc_wan_cli 2>/dev/null || true
sleep 1
# Only EoGRE helper processes are killed; cm/scd/hachi/ccc_be are kept alive
# (the stock supervisor treats missing daemons as a fault and can reboot).
for p in $(ps | grep -E '[g]reMonitorAgent|[g]reTryToDoAgent|[g]reMonitorStrategy|[g]reTryToDoStrategy|[g]reMonitor\.sh|[g]reTryToDo\.sh' | awk '{print $1}'); do
    kill -9 "$p" 2>/dev/null || true
done
killall -9 464xlatcfg 2>/dev/null || true
for d in gretap1 gretap0 gre1 gre0; do
    ip link del "$d" 2>/dev/null || true
done

# The manual Jio path installs a nat46 CLAT, a default route, NAT and FORWARD
# rules.  On this kernel "ip link del 464-clatd" alone fails while nat46 owns
# the device, and any rule left behind keeps LAN internet alive after a
# switch back to eSIM.  Remove every piece here, before the slot changes.
teardown_clat_wan() {
    CLAT6=$(grep -o 'local.v6 [^/]*' /proc/net/nat46/control 2>/dev/null | awk '{print $2}')
    ip link set dev 464-clatd down 2>/dev/null || true
    ip route del default dev 464-clatd 2>/dev/null || true
    [ -e /sys/class/net/464-clatd ] && \
        echo del 464-clatd > /proc/net/nat46/control 2>/dev/null || true
    ip link del 464-clatd 2>/dev/null || true
    rm -f /var/run/464-clatd.pid 2>/dev/null || true
    if [ -n "$CLAT6" ]; then
        ip -6 route del "$CLAT6" table prelocal 2>/dev/null || true
        ip -6 rule del to "$CLAT6" lookup prelocal 2>/dev/null || true
    fi
    # net_up/ensure_clat move the stock local lookup to pref 1 and put the
    # CLAT rule at pref 0; restore the stock layout.
    ip -6 rule del pref 0 2>/dev/null || true
    ip -6 rule del pref 1 2>/dev/null || true
    ip -6 rule add pref 0 from all lookup local 2>/dev/null || true
    for d in 464-clatd ccmni+ $(ls /sys/class/net 2>/dev/null | grep '^ccmni'); do
        for i in 1 2 3 4; do
            iptables -t nat -D POSTROUTING -o "$d" -j MASQUERADE 2>/dev/null || break
        done
        for i in 1 2 3 4; do
            iptables -t nat -D NAT_POSTROUTING -o "$d" -j MASQUERADE 2>/dev/null || break
        done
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
            ip6tables -D FORWARD -i br0 -o "$d" -j ACCEPT 2>/dev/null || break
        done
        for i in 1 2 3 4; do
            ip6tables -D FORWARD -i "$d" -o br0 -j ACCEPT 2>/dev/null || break
        done
        for i in 1 2 3 4; do
            ip6tables -D FORWARD -i br0 -o "$d" -j DROP 2>/dev/null || break
        done
    done
}
teardown_clat_wan

# A stale vendor/ manual PDP would otherwise hold CID 1 on the new slot.
for cid in 1 2; do
    rb 8 mipc_wan_cli --data_call_deact "{\"call_id\":$cid}" >/dev/null 2>&1 || true
done

# ---------------------------------------------------------------------------
# 2. Select the slot with AT+ESIMMAP only.  The modem derives the SIM0/SIM1
#    mapping itself; an extra --sim_mapping call only adds a race.  MediaTek
#    requires the radio to be off (CFUN=4) while the slot is changed, then
#    needs about 25 s before CFUN=1 or ESIMMAP can read the old value.
# ---------------------------------------------------------------------------
rb 12 mipc_wan_cli --at_cmd 'AT+CFUN=4' >/dev/null 2>&1 || true
sleep 5
rb 12 mipc_wan_cli --at_cmd "AT+ESIMMAP=$WANT" >/dev/null 2>&1 || true
say "ESIMMAP=$WANT sent (radio off)"
sleep 25
rb 12 mipc_wan_cli --at_cmd 'AT+CFUN=1' >/dev/null 2>&1 || true
rearm_urc

# Jio pSIM needs 4G/5G attach (RAT 19).  The stock Airtel FWA profile can
# leave the modem in 5G SA-only (RAT 15), which never attaches the Jio LTE
# SIM.  An explicit slot switch always lands on 4G/5G auto (19) and clears
# any saved Control Center RAT override; the user can re-apply Force 5G
# (RAT 15) afterwards when the pSIM is active.
if [ "$MODE" = "psim" ]; then
    rm -f /data/custom_rat 2>/dev/null || true
    rb 8 mipc_wan_cli --nw_set_rat 19 >/dev/null 2>&1 || true
    say "RAT=19 (4G/5G)"
fi

# Publish/persist the physical pSIM presence for both auto and manual
# switches.  In pSIM-active mode wait out a stale ESIMMAP read, then read the
# authoritative AT+ESIMS? value from slot 1.  In eSIM-active mode AT+ESIMS?
# only reports the eSIM, so keep the presence captured before the slot change
# (or the watcher/saved hint).  Only a manual action records a hold, based on
# the physical pSIM, so sim_auto does not undo a user button press.
if [ "$MODE" = "psim" ]; then
    PRES=""; i=0
    while [ $i -lt 8 ]; do
        SLOTNOW=$(rb 8 mipc_wan_cli --at_cmd 'AT+ESIMMAP?' 2>/dev/null \
            | sed -n 's/.*ESIMMAP:[[:space:]]*\([0-9][0-9]*\).*/\1/p' | head -n1)
        if [ "$SLOTNOW" = "1" ]; then
            PRES=$(rb 8 mipc_wan_cli --at_cmd 'AT+ESIMS?' 2>/dev/null \
                | grep -oE '\+ESIMS: [01]' | head -n1 | grep -oE '[01]')
            case "$PRES" in 0|1) break ;; esac
            PRES=""
        fi
        i=$((i+1)); sleep 2
    done
    if [ -n "$PRES" ]; then
        publish_presence "$PRES"
        if [ "$MANUAL" = "1" ]; then
            printf '%s\n' "$PRES" > /data/sim_auto_hold
            say "manual pSIM hold presence=$PRES"
        fi
        say "post-switch pSIM presence=$PRES"
    else
        say "post-switch pSIM presence unknown"
    fi
else
    PRES=$PRES_START
    [ -n "$PRES" ] || PRES=$(psim_present_now)
    if [ -n "$PRES" ]; then
        publish_presence "$PRES"
        if [ "$MANUAL" = "1" ]; then
            printf '%s\n' "$PRES" > /data/sim_auto_hold
            say "manual eSIM hold presence=$PRES"
        fi
        say "post-switch pSIM presence=$PRES"
    fi
fi

# ---------------------------------------------------------------------------
# 2b. pSIM needs the modem's ESMLCK unlocked after the slot change (the stock
#     Airtel PLMN script can re-arm the lock on the physical SIM).  The code
#     is read from this unit's own data; the helper verifies READY/ESMLCK.
# ---------------------------------------------------------------------------
UNLOCK=na
if [ "$MODE" = "psim" ]; then
    if [ -x /data/sim_unlock.sh ]; then
        UOUT=$(/data/sim_unlock.sh 2>&1)
        UNLOCK=$(printf '%s\n' "$UOUT" | sed -n 's/^ZF_UNLOCK=//p' | tail -n1)
        [ -z "$UNLOCK" ] && UNLOCK=fail
        say "unlock=$UNLOCK"
    else
        UNLOCK=missing
        say "sim_unlock.sh missing"
    fi
    # sim_unlock.sh can cycle CFUN, which may drop the URC subscription.
    rearm_urc
fi

# ---------------------------------------------------------------------------
# 3. Wait for the new SIM to register (120 s pSIM / 90 s eSIM budget).
# ---------------------------------------------------------------------------
if [ "$MODE" = "psim" ]; then REGBUDGET=120; else REGBUDGET=90; fi
END=$(( $(date +%s) + REGBUDGET )); IMSI=""; REG=""
while [ "$(date +%s)" -lt "$END" ]; do
    sleep 5
    IMSI=$(rb 8 mipc_wan_cli --at_cmd 'AT+CIMI' 2>/dev/null \
           | grep -oE '[0-9]{14,15}' | head -n1)
    REG=$(rb 10 mipc_wan_cli --check_nw_status 2>/dev/null)
    case "$REG" in
        *HOME*|*ROAMING*) [ -n "$IMSI" ] && break ;;
    esac
done
say "slot=$WANT imsi=${IMSI:-none} reg=${REG:-none}"

# ---------------------------------------------------------------------------
# 4. Bring up the path that belongs to this slot.
# ---------------------------------------------------------------------------
CM=0; GRE=0; BR=0; DATA=bad; PING=fail
if [ "$MODE" = "esim" ]; then
    # Restore the EoGRE helper agents neutralized for pSIM before bringing
    # the vendor path back.  The eSIM profile, APN and GRE agents are never
    # modified except for the reversible helper stub.
    restore_vendor
    # Vendor path: no manual APN/CGDCONT writes; cm owns the Airtel profile.
    /data/vendor_up.sh >/tmp/vendor_up.out 2>&1
    CM=$(sed -n 's/^ZF_VENDOR_CM=//p' /tmp/vendor_up.out | tail -n1)
    GRE=$(sed -n 's/^ZF_VENDOR_GRE=//p' /tmp/vendor_up.out | tail -n1)
    BR=$(sed -n 's/^ZF_VENDOR_BR=//p' /tmp/vendor_up.out | tail -n1)
    [ -z "$CM" ] && CM=0
    [ -z "$GRE" ] && GRE=0
    [ -z "$BR" ] && BR=0
    # eSIM is L2 passthrough: no WAN IPv4 on the ODU and no ping by design.
    # Airtel accounts can legitimately omit gretap1, so cm connected (1) is
    # the completion signal; GRE is reported but not required.
    [ "$CM" = "1" ] && DATA=ok
else
    # Manual pSIM data path.  Only bring it up when the active IMSI matches the
    # configured carrier PREFIX (default 40 = any Indian MNO; pinned by the tool
    # to the live pSIM's MCC, e.g. 404 BSNL / 405 Jio).  An empty no-card read,
    # or a foreign IMSI, must never be mistaken for the pSIM and get APN/CGDCONT
    # /RAT writes.  ESIMMAP=1 plus the presence checks above already confirm the
    # physical pSIM slot, so a 404 pSIM (BSNL) is a valid match here.
    case "$IMSI" in
        ${PREFIX}*)
            # No explicit override -> auto-detect the APN from the live IMSI so
            # Jio / VI / BSNL / Airtel pSIMs each attach on their own APN, and
            # record it as the custom_apn net_up will reuse.
            if [ -z "$APN" ]; then
                APN=$(carrier_apn "$IMSI")
                say "pSIM APN auto-detected: $APN (imsi mcc/mnc ${IMSI%${IMSI#?????}})"
            fi
            echo "$APN" > /data/custom_apn
            # Set the carrier APN on the attach (IA) + data contexts FIRST, then
            # re-attach so the default PDP comes up using it.  net_up.sh alone
            # does NOT re-attach, so without this a freshly-changed APN (e.g.
            # Jio -> BSNL bsnlnet) never reaches the bearer and the call fails.
            # Once the PDP is up, cm/net_up configure the ccmni route + LAN NAT;
            # net_up handles both native IPv4 (BSNL CGNAT) and IPv6-only CLAT (Jio).
            rb 8 mipc_wan_cli --apn_ia_set "{\"apn\":\"$APN\",\"protocol\":3,\"roaming_protocol\":3}" >/dev/null 2>&1 || true
            rb 8 mipc_wan_cli --at_cmd "AT+CGDCONT=1,\"IPV4V6\",\"$APN\"" >/dev/null 2>&1 || true
            rb 8 mipc_wan_cli --at_cmd "AT+CGDCONT=2,\"IPV4V6\",\"$APN\"" >/dev/null 2>&1 || true
            rb 10 mipc_wan_cli --at_cmd 'AT+CFUN=4' >/dev/null 2>&1 || true
            sleep 4
            rb 10 mipc_wan_cli --at_cmd 'AT+CFUN=1' >/dev/null 2>&1 || true
            say "re-attached with APN $APN (pSIM $PREFIX)"
            # Wait for the modem's default bearer (ccmni + default route) before
            # asking net_up to lock in CLAT / LAN NAT.
            dw=0
            while [ $dw -lt 12 ]; do
                _v4=$(ip -4 -o addr show 2>/dev/null | awk '/ccmni[0-9]+ /{print $4; exit}')
                _rt=$(ip route show default 2>/dev/null | grep -E 'ccmni|464-clatd' | head -n1)
                [ -n "$_rt" ] && { [ -n "$_v4" ] || ip link show 464-clatd >/dev/null 2>&1; } && break
                dw=$((dw+1)); sleep 5
            done
            SIMWAIT=0 REGWAT=0 DCWAIT=3 /data/net_up.sh >/tmp/net_up.out 2>&1
            V4=$(ip -4 -o addr show 2>/dev/null | awk '/ccmni[0-9]+ /{print $4; exit}')
            RT=$(ip route show default 2>/dev/null | grep -E 'ccmni|464-clatd' | head -n1)
            CLAT=0; ip link show 464-clatd >/dev/null 2>&1 && CLAT=1
            # An IPv6-only Jio call has no ccmni IPv4; its 464-clatd default
            # route is the working path.  Do not require an address the
            # carrier never gives.
            { [ -n "$RT" ] && { [ -n "$V4" ] || [ "$CLAT" = "1" ]; }; } && DATA=ok
            # CLAT may need a few seconds before it passes traffic; retry
            # before reporting the link as down.
            pi=0
            while [ $pi -lt 6 ]; do
                if tcp_probe; then PING=ok; break; fi
                pi=$((pi+1))
                [ $pi -lt 6 ] && sleep 5
            done
            ;;
        *)
            say "pSIM path skipped: active IMSI ${IMSI:-none} does not match prefix $PREFIX"
            ;;
    esac
fi

# ---------------------------------------------------------------------------
# 5. Restart the mode-aware recovery loops.
# ---------------------------------------------------------------------------
# The URC watcher is the physical-detect source for eSIM -> pSIM; CFUN cycles
# can drop its subscription, so start it and request an immediate re-arm.
: > /tmp/sim_urc.rearm 2>/dev/null || true
URC_STARTED=0
if [ -x /data/sim_urc.sh ] && ! ps | grep -q '[s]im_urc.sh'; then
    nohup /data/sim_urc.sh >/dev/null 2>&1 &
    URC_STARTED=1
fi
# A freshly started watcher arms itself (and consumes the flag); an existing
# watcher gets a direct arm plus the flag for its background loop.
[ "$URC_STARTED" = "1" ] || rearm_urc
if [ -x /data/sim_watch.sh ] && ! ps | grep -q '[s]im_watch.sh'; then
    nohup /data/sim_watch.sh >/dev/null 2>&1 &
fi
if [ -x /usr/bin/odu_watchdog.sh ] && ! ps | grep -q '[o]du_watchdog.sh'; then
    nohup /usr/bin/odu_watchdog.sh >/dev/null 2>&1 &
fi
# Keep the hot-plug daemon alive across manual switches; it holds its own lock
# and stays idle while this script owns the modem.
if [ -x /data/sim_auto.sh ] && ! ps | grep -q '[s]im_auto.sh'; then
    nohup /data/sim_auto.sh >/dev/null 2>&1 &
fi

# ---------------------------------------------------------------------------
# 6. Report real values.
# ---------------------------------------------------------------------------
# AT+ESIMMAP can read the old slot for a few seconds after CFUN=1.  Retry
# before calling the switch bad; a transient "1" is not a failed mapping.
SLOT=bad; ESIMMAP_NOW=""; i=0
while [ $i -lt 6 ]; do
    ESIMMAP_NOW=$(rb 8 mipc_wan_cli --at_cmd 'AT+ESIMMAP?' 2>/dev/null \
                  | grep -oE 'ESIMMAP: [0-9]+' | head -n1)
    case "$ESIMMAP_NOW" in
        *"ESIMMAP: $WANT"*) SLOT=ok; break ;;
    esac
    i=$((i+1)); sleep 2
done
CCID=$(rb 8 mipc_wan_cli --at_cmd 'AT+CCID' 2>/dev/null \
       | grep -oE '[0-9]{18,20}' | head -n1)
COPS=$(rb 8 mipc_wan_cli --at_cmd 'AT+COPS?' 2>/dev/null \
       | grep -o '+COPS:.*' | head -n1)
V6=$(ip -6 addr show scope global 2>/dev/null | awk '/inet6 2/{print $2; exit}')
# This modem can keep AT+ESIMMAP on the old value for minutes after CFUN=1
# (it only refreshed once cm reconnected).  The active IMSI is the real proof
# of which SIM is in use, so accept either source.
case "$IMSI" in
    $PREFIX*)
        if [ "$SLOT" != "ok" ]; then
            say "ESIMMAP stale (${ESIMMAP_NOW:-none}), IMSI $IMSI confirms $MODE"
        fi
        SLOT=ok
        ;;
    *) [ -n "$IMSI" ] && say "IMSI $IMSI does not start with $PREFIX" ;;
esac

echo "ZF_MODE=$MODE"
echo "ZF_ESIMMAP=$ESIMMAP_NOW"
echo "ZF_SLOT=$SLOT"
echo "ZF_IMSI=$IMSI"
echo "ZF_CCID=$CCID"
echo "ZF_COPS=$COPS"
echo "ZF_REG=$REG"
echo "ZF_APN=$APN"
echo "ZF_V6=$V6"
echo "ZF_PING=$PING"
echo "ZF_DATA=$DATA"
echo "ZF_CM=$CM"
echo "ZF_GRE=$GRE"
echo "ZF_BR=$BR"
echo "ZF_UNLOCK=$UNLOCK"
echo "ZF_SIM_APPLIED"
say "done slot=$SLOT data=$DATA cm=$CM gre=$GRE br=$BR unlock=$UNLOCK"
[ -x /data/vendor_status.sh ] && /data/vendor_status.sh install >/dev/null 2>&1 || true
[ -x /data/vendor_status.sh ] && /data/vendor_status.sh refresh >/dev/null 2>&1 || true
