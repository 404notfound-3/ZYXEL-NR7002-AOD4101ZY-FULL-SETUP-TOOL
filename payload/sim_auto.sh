#!/bin/sh
# Automatic pSIM hot-plug switching for the Zyxel NR7002 / AOD4101ZY.
#
#   pSIM inserted  -> /data/sim_switch.sh psim
#   pSIM removed   -> /data/sim_switch.sh esim
#
# AT+ESIMS? reports the SIM in the *active* slot, not the physical pSIM:
#   AT+ESIMMAP=1 (pSIM active) -> +ESIMS: 1 present / 0 removed
#   AT+ESIMMAP=2 (eSIM active) -> +ESIMS: 1 because the eSIM is present
# So it is a valid removal signal while pSIM is active, but it cannot detect
# a pSIM inserted while the eSIM is active.  sim_urc.sh follows the modem's
# +ESIMS hot-plug URC (SIM_PLUG_IN/OUT, causes 12/11) and publishes the true
# physical presence in /tmp/psim_present, persisting the last known value in
# /data/psim_present_last as a restart fallback, so a reboot in eSIM mode does
# not lose a presence hint.  If no hint is available, auto stays idle instead
# of guessing.  No eSIM profile, ICCID or user file is ever erased.
#
# Manual overrides: /data/sim_switch.sh esim|psim --manual records the
# current slot-aware physical pSIM presence in /data/sim_auto_hold.  Auto
# switching then stays quiet until the physical presence changes, so the two
# LuCI buttons remain authoritative.
#
# On/off: /data/sim_auto contains "on" or "off" (missing = on).
LOG=/tmp/sim_auto.log
LOCK=/tmp/sim_auto.lock
HOLD=/data/sim_auto_hold
FAIL=/data/sim_auto_fail
STATE=/tmp/sim_auto.state
AUTO=/data/sim_auto
LAST=/data/psim_present_last

say(){ echo "$(date '+%H:%M:%S') $*" >>$LOG; }

# BusyBox has no timeout(1).  Bound every modem call so a wedged tty cannot
# freeze the daemon that is supposed to recover the unit.
bounded(){ _s=$1; shift; "$@" >/tmp/zf_auto.$$ 2>&1 & _p=$!
           _i=0
           while [ $_i -lt $_s ] && kill -0 $_p 2>/dev/null; do
               sleep 1; _i=$((_i+1))
           done
           kill -9 $_p 2>/dev/null
           cat /tmp/zf_auto.$$ 2>/dev/null
           rm -f /tmp/zf_auto.$$; }

tcp_probe(){
    command -v wget >/dev/null 2>&1 || return 1
    wget -q -O /dev/null -T 5 http://1.1.1.1/ >/dev/null 2>&1
}

slot(){
    out=$(bounded 8 mipc_wan_cli --at_cmd 'AT+ESIMMAP?' 2>/dev/null)
    case "$out" in
        *"ESIMMAP: 1"*) echo 1 ;;
        *"ESIMMAP: 2"*) echo 2 ;;
        *) echo "" ;;
    esac
}

present(){
    # +ESIMS is only meaningful for the slot that is currently mapped.
    case "$(slot)" in
        1)
            out=$(bounded 8 mipc_wan_cli --at_cmd 'AT+ESIMS?' 2>/dev/null)
            case "$out" in
                *"+ESIMS: 1"*) echo 1 ;;
                *"+ESIMS: 0"*) echo 0 ;;
                *) echo "" ;;
            esac
            ;;
        2)
            # eSIM is active; +ESIMS: 1 only proves the eSIM is present.
            # Read an explicit physical-detect hint if one is available,
            # falling back to the last known persisted presence.
            h=$(cat /tmp/psim_present 2>/dev/null | tr -d ' \r\n')
            case "$h" in
                0|1) echo "$h" ;;
                *)
                    h=$(cat "$LAST" 2>/dev/null | tr -d ' \r\n')
                    case "$h" in
                        0|1) echo "$h" ;;
                        *) echo "" ;;
                    esac
                    ;;
            esac
            ;;
        *) echo "" ;;
    esac
}

unlocked(){
    # +ESMLCK: (category,state,...) per group; state 2/4 is unlocked.
    out=$(bounded 8 mipc_wan_cli --at_cmd 'AT+ESMLCK?' 2>/dev/null)
    states=$(printf '%s\n' "$out" \
             | grep -o '([0-9][0-9]*,[0-9][0-9]*' \
             | cut -d, -f2)
    [ -n "$states" ] || return 1
    for st in $states; do
        case "$st" in
            2|4) ;;
            *) return 1 ;;
        esac
    done
    return 0
}

sim_mode(){ cat /data/sim_mode 2>/dev/null | tr -d ' \r\n'; }

# One instance only.  A duplicate would fight the first over the modem.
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

say "auto start (pid $$)"
sleep ${SIM_AUTO_START_DELAY:-25}

p_count=0
a_count=0
last_action=0

while true; do
    # Never poll or switch while another script owns the modem/data path.
    if [ -d /tmp/sim_switch.lock ] || [ -d /tmp/net_up.lock ] \
       || [ -d /tmp/vendor_up.lock ]; then
        sleep 10
        continue
    fi

    # The URC watcher is the only eSIM -> pSIM physical-detect source; revive
    # it on every loop if it ever died.
    if [ -x /data/sim_urc.sh ] && ! ps | grep -q '[s]im_urc.sh'; then
        say "sim_urc.sh not running; restarting"
        nohup /data/sim_urc.sh >/dev/null 2>&1 &
    fi

    if [ "$(cat "$AUTO" 2>/dev/null | tr -d ' \r\n')" = "off" ]; then
        printf 'off ? off\n' > "$STATE" 2>/dev/null
        sleep 30
        continue
    fi

    p=$(present)
    if [ -z "$p" ]; then
        say "pSIM presence unknown; auto idle"
        printf '%s ? unknown\n' "$(sim_mode)" > "$STATE" 2>/dev/null
        sleep 30
        continue
    fi

    m=$(sim_mode)
    case "$m" in
        esim|psim) ;;
        *) printf '? %s no-mode\n' "$p" > "$STATE" 2>/dev/null
           sleep 20; continue ;;
    esac

    cur_lock=locked
    unlocked && cur_lock=unlocked

    # Manual switch hold: suppress auto while the physical presence matches
    # the value recorded when the user pressed the LuCI/tool button.
    h=$(awk '{print $1}' "$HOLD" 2>/dev/null | head -n1)
    if [ -n "$h" ]; then
        if [ "$h" = "$p" ]; then
            say "manual hold=$h presence=$p"
            p_count=0; a_count=0
            printf '%s %s hold\n' "$m" "$p" > "$STATE" 2>/dev/null
            sleep 20
            continue
        fi
        rm -f "$HOLD" 2>/dev/null
        say "manual hold cleared (presence $h -> $p)"
    fi

    # Failure latch: stay on eSIM after a failed pSIM bring-up until the
    # pSIM is physically changed or the network lock changes.
    f_p=$(awk '{print $1}' "$FAIL" 2>/dev/null | head -n1)
    f_l=$(awk '{print $2}' "$FAIL" 2>/dev/null | head -n1)
    if [ -n "$f_p" ]; then
        if [ "$f_p" = "$p" ] && [ "$f_l" = "$cur_lock" ]; then
            say "failure latch $f_p/$f_l; staying on $m"
            p_count=0; a_count=0
            printf '%s %s failed\n' "$m" "$p" > "$STATE" 2>/dev/null
            sleep 20
            continue
        fi
        rm -f "$FAIL" 2>/dev/null
        say "failure latch cleared (presence $f_p/$p lock $f_l/$cur_lock)"
    fi

    if [ "$p" = "1" ]; then
        p_count=$((p_count + 1)); a_count=0
    else
        a_count=$((a_count + 1)); p_count=0
    fi

    printf '%s %s %s\n' "$m" "$p" "$cur_lock" > "$STATE" 2>/dev/null

    # Three stable ~20 s reads = about a minute of hysteresis.
    if [ "$m" = "esim" ] && [ "$p" = "1" ] && [ "$p_count" -ge 3 ]; then
        p_count=0
        if [ "$cur_lock" != "unlocked" ]; then
            say "pSIM present but ESMLCK is locked; staying on eSIM"
            printf '%s 1 locked\n' "$m" > "$STATE" 2>/dev/null
            sleep 30
            continue
        fi
        say "pSIM inserted -> switching to pSIM"
        printf 'switching 1 psim\n' > "$STATE" 2>/dev/null
        /data/sim_switch.sh psim >/tmp/sim_auto_switch.out 2>&1
        out=$(cat /tmp/sim_auto_switch.out 2>/dev/null)
        case "$out" in
            *"ZF_DATA=ok"*)
                say "pSIM switch ok (data=ok)"
                rm -f "$FAIL" "$HOLD" 2>/dev/null
                ;;
            *)
                say "pSIM switch failed (data=bad); reverting to eSIM"
                printf '%s %s\n' "$p" "$cur_lock" > "$FAIL"
                /data/sim_switch.sh esim >/tmp/sim_auto_revert.out 2>&1
                ;;
        esac
        last_action=$(date +%s)
        sleep 10
    elif [ "$m" = "psim" ] && [ "$p" = "0" ] && [ "$a_count" -ge 2 ]; then
        a_count=0
        say "pSIM removed -> switching back to eSIM"
        printf 'switching 0 esim\n' > "$STATE" 2>/dev/null
        /data/sim_switch.sh esim >/tmp/sim_auto_switch.out 2>&1
        rm -f "$FAIL" "$HOLD" 2>/dev/null
        last_action=$(date +%s)
        sleep 10
    fi

    sleep 20
done
