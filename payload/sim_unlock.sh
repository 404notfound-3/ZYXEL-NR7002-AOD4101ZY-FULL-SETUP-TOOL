#!/bin/sh
# Unlock the modem's ESMLCK (network/SIM lock) after a pSIM slot change or a
# stock boot script re-arms it.  The NCK is read only from this unit's own
# data (/data/esmlck.code, the stock PLMN script, or this unit's own logs);
# there is no hardcoded code and no guess/brute-force loop.
#
# Sequence (same as a manual unlock):
#   AT+ESMLCK=0,0,"<code>"   apply the unit's own NCK
#   AT+ESMLCK=0,3 / 0,4      clear the remaining PLMN lock groups
#   AT+CFUN=0 -> 1           clear a stale PH-NET PIN
#   AT+CPIN? / AT+ESMLCK?    verify READY + all groups state 2/4
#
# Output: ZF_UNLOCK=already|ok|fail|nocode|unknown, ZF_CPIN=<state>
LOG=/tmp/sim_unlock.log
LOCK=/tmp/sim_unlock.lock
say(){ echo "$(date '+%H:%M:%S') $*" >>$LOG; }

# Rotate the log so a long-running unit cannot fill /tmp.
if [ -f "$LOG" ]; then
    sz=$(wc -c < "$LOG" 2>/dev/null || echo 0)
    [ "$sz" -gt 65536 ] && { tail -n 120 "$LOG" > "$LOG.tmp" 2>/dev/null; mv "$LOG.tmp" "$LOG"; }
fi

if ! mkdir "$LOCK" 2>/dev/null; then
    old=$(cat "$LOCK/pid" 2>/dev/null)
    if [ -n "$old" ] && kill -0 "$old" 2>/dev/null; then
        echo "ZF_UNLOCK=busy"
        exit 0
    fi
    rm -rf "$LOCK"
    mkdir "$LOCK" 2>/dev/null || exit 0
fi
echo $$ > "$LOCK/pid"
trap 'rm -rf "$LOCK"' EXIT INT TERM

# BusyBox has no timeout(1): bound every modem call so a wedged tty cannot
# freeze the caller (sim_switch.sh / odu_watchdog.sh).
rb() { _s=$1; shift; "$@" >/tmp/zf_ul.$$ 2>&1 & _p=$!; _i=0
       while [ $_i -lt $_s ] && kill -0 $_p 2>/dev/null; do sleep 1; _i=$((_i+1)); done
       kill -9 $_p 2>/dev/null; cat /tmp/zf_ul.$$ 2>/dev/null; rm -f /tmp/zf_ul.$$; }

at() { rb 12 mipc_wan_cli --at_cmd "$1" 2>/dev/null | tr -d '\r'; }

# Print only the 8-digit NCK from this unit's own files.  Never returns a
# guessed or another unit's code.
find_code() {
    C=""
    for f in /data/esmlck.code /data/esmlck /data/nck /data/nck.txt \
             /etc/esmlck.code /etc/nck /tmp/esmlck.code /tmp/nck; do
        [ -s "$f" ] || continue
        C=$(tr -dc '0-9' < "$f" 2>/dev/null | tail -c 8)
        [ ${#C} -eq 8 ] && { echo "$C"; return 0; }
    done
    for f in /usr/script/Airtel_plmn_lock.sh /usr/script/MSPLL_plmn_lock.sh \
             /usr/script/*plmn*.sh; do
        [ -s "$f" ] || continue
        C=$(grep -oE 'code="[0-9]{8}"' "$f" 2>/dev/null | head -n1 | tr -dc '0-9')
        if [ ${#C} -ne 8 ]; then
            C=$(grep -oE 'ESMLCK=0,0,"[0-9]{8}"' "$f" 2>/dev/null \
                | head -n1 | tr -dc '0-9' | tail -c 8)
        fi
        [ ${#C} -eq 8 ] && { echo "$C"; return 0; }
    done
    # A successful unlock command logged by this unit on an earlier boot.
    L=$(grep -hi 'ESMLCK=0,' /data/log_backup/boot.log* \
        /data/mdlog/bootupLog/* /tmp/*.log 2>/dev/null \
        | tail -n1 | tr 'a-z' 'A-Z')
    C=$(echo "$L" | sed -n 's/.*ESMLCK=0,[0-9]*,"\([0-9]*\)".*/\1/p' | head -n1)
    [ ${#C} -eq 8 ] && { echo "$C"; return 0; }
    return 1
}

cpin_state() {
    out=$(at 'AT+CPIN?')
    case "$out" in
        *READY*) echo ready ;;
        *"PH-NET PIN"*) echo phnet ;;
        *"SIM PIN"*|*"SIM PUK"*) echo pin ;;
        *) echo unknown ;;
    esac
}

# 0 = all groups unlocked/disabled, 1 = locked, 2 = unreadable
check_locked() {
    out=$(at 'AT+ESMLCK?')
    states=$(printf '%s\n' "$out" \
             | grep -o '([0-9][0-9]*,[0-9][0-9]*' | cut -d, -f2)
    [ -n "$states" ] || return 2
    for st in $states; do
        case "$st" in
            2|4) ;;
            *) return 1 ;;
        esac
    done
    return 0
}

cycle_cfun() {
    say "CFUN=0 -> 1 (clear PH-NET PIN)"
    at 'AT+CFUN=0' >/dev/null 2>&1 || true
    sleep 5
    at 'AT+CFUN=1' >/dev/null 2>&1 || true
    sleep 5
    # CFUN cycles can drop the modem's +ESIMS URC subscription.
    : > /tmp/sim_urc.rearm 2>/dev/null || true
}

wait_ready() {
    _i=0
    while [ $_i -lt 10 ]; do
        c=$(cpin_state)
        case "$c" in
            ready) echo ready; return 0 ;;
            phnet) echo phnet; return 0 ;;
            unknown) ;;
            *) echo "$c"; return 0 ;;
        esac
        _i=$((_i + 1)); sleep 3
    done
    echo unknown
}

CRETRY=0
CPIN=$(cpin_state)
while [ "$CPIN" = "unknown" ] && [ $CRETRY -lt 6 ]; do
    sleep 3
    CPIN=$(cpin_state)
    CRETRY=$((CRETRY + 1))
done

check_locked; LSTATE=$?
if [ $LSTATE -eq 2 ]; then
    # The modem can still be coming out of CFUN=1; give ESMLCK? a moment.
    _i=0
    while [ $_i -lt 6 ] && [ $LSTATE -eq 2 ]; do
        sleep 5
        check_locked; LSTATE=$?
        _i=$((_i + 1))
    done
fi

case "$LSTATE" in
    0)
        if [ "$CPIN" = "phnet" ]; then
            cycle_cfun
            CPIN=$(wait_ready)
        fi
        say "already unlocked (cpin=$CPIN)"
        echo "ZF_UNLOCK=already"
        echo "ZF_CPIN=$CPIN"
        ;;
    2)
        say "ESMLCK state unreadable (cpin=$CPIN)"
        echo "ZF_UNLOCK=unknown"
        echo "ZF_CPIN=$CPIN"
        ;;
    1)
        CODE=$(find_code)
        if [ -z "$CODE" ]; then
            say "locked but no unit-local NCK found"
            echo "ZF_UNLOCK=nocode"
            echo "ZF_CPIN=$CPIN"
            exit 1
        fi
        say "locked (cpin=$CPIN), applying unit-local NCK"
        r1=$(at "AT+ESMLCK=0,0,\"$CODE\"")
        r2=$(at 'AT+ESMLCK=0,3')
        r3=$(at 'AT+ESMLCK=0,4')
        sleep 2
        # Log result codes only - never the code itself.
        say "apply 0,0 ok=$(printf '%s' "$r1" | grep -c 'OK') err=$(printf '%s' "$r1" | grep -ci 'error')"
        say "apply 0,3 ok=$(printf '%s' "$r2" | grep -c 'OK') err=$(printf '%s' "$r2" | grep -ci 'error')"
        say "apply 0,4 ok=$(printf '%s' "$r3" | grep -c 'OK') err=$(printf '%s' "$r3" | grep -ci 'error')"
        check_locked; LSTATE=$?
        if [ $LSTATE -eq 0 ]; then
            # Always cycle the radio after a real unlock to clear PH-NET PIN
            # (and to make the new slot/PLMN list take effect).
            cycle_cfun
            CPIN=$(wait_ready)
            say "unlocked (cpin=$CPIN)"
            echo "ZF_UNLOCK=ok"
            echo "ZF_CPIN=$CPIN"
        else
            say "unlock failed (esmlck_state=$LSTATE cpin=$CPIN)"
            echo "ZF_UNLOCK=fail"
            echo "ZF_CPIN=$CPIN"
            exit 1
        fi
        ;;
esac

# Keep the physical pSIM URC watcher alive after the CFUN cycle.
if [ -x /data/sim_urc.sh ] && ! ps | grep -q '[s]im_urc.sh'; then
    nohup /data/sim_urc.sh >/dev/null 2>&1 &
fi
exit 0
