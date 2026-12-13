#!/bin/sh
# Physical pSIM detection from the modem's own SIM hot-plug URC.
#
# AT+ESIMS=<mode> enables the MTK +ESIMS unsolicited result code.  The modem
# logs every URC through atcid into syslog, so logread -f is a passive way to
# see physical SIM events even while the eSIM slot is the active one:
#
#   +ESIMS: 1,12   SIM_PLUG_IN   -> physical pSIM inserted
#   +ESIMS: 0,11   SIM_PLUG_OUT  -> physical pSIM removed
#   +ESIMS: 0,0    SIM_CARD_REMOVED
#   +ESIMS: *,9|10 eSIM VSIM on/off -> ignored (not the physical pSIM)
#
# The result is published in /tmp/psim_present as 1 or 0.  sim_auto.sh and
# cellular.lua only trust it while AT+ESIMMAP=2 (eSIM active): with pSIM active
# AT+ESIMS? itself reports the physical pSIM state.  The last known value is
# also persisted in /data/psim_present_last so a restart with the eSIM active
# does not lose a presence hint learned before a reboot.
#
# No SIM profile or user file is touched.  State file: /tmp/psim_present.
# Log: /tmp/sim_urc.log.
LOG=/tmp/sim_urc.log
STATE=/tmp/psim_present
STATE_LAST=/data/psim_present_last
REARM=/tmp/sim_urc.rearm
LOCK=/tmp/sim_urc.lock
say(){ echo "$(date '+%H:%M:%S') $*" >>$LOG; }

set_state(){
    printf '%s\n' "$1" > "$STATE" 2>/dev/null || true
    printf '%s\n' "$1" > "$STATE_LAST.tmp" 2>/dev/null && \
        mv -f "$STATE_LAST.tmp" "$STATE_LAST" 2>/dev/null || true
}

save_last(){
    printf '%s\n' "$1" > "$STATE_LAST.tmp" 2>/dev/null && \
        mv -f "$STATE_LAST.tmp" "$STATE_LAST" 2>/dev/null || true
}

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

# BusyBox has no timeout(1).  Never let a wedged modem hold the watcher.  The
# tag keeps the main query path and the background re-arm from clobbering the
# same temp file ($$ is unchanged inside a subshell).
at(){
    _tf=/tmp/zf_urc.${2:-main}.$$
    mipc_wan_cli --at_cmd "$1" >"$_tf" 2>&1 &
    _p=$!; _i=0
    while [ $_i -lt 8 ] && kill -0 $_p 2>/dev/null; do
        sleep 1; _i=$((_i + 1))
    done
    kill -9 $_p 2>/dev/null
    tr -d '\r' <"$_tf" 2>/dev/null
    rm -f "$_tf"
}

# +ESIMS URCs are only delivered while the subscription is enabled; a modem
# reset or CFUN cycle can drop it, so re-arm periodically and on request.
arm(){
    _tag=${1:-arm}
    out=$(at 'AT+ESIMS=1' "$_tag")
    case "$out" in
        *OK*) say "URC armed (AT+ESIMS=1)" ;;
        *)    say "URC arm failed (AT+ESIMS=1)" ;;
    esac
}

# A watcher restart (or a boot with the pSIM already inserted) has no live
# URC to wait for.  Replay the newest physical event still in the syslog ring
# buffer: SIM_PLUG_IN/OUT (12/11) or SIM_CARD_INSERTED/REMOVED (1/0,0).
# Query responses such as "+ESIMS: 1" have no comma and are ignored.
seed_from_log(){
    last=$(logread 2>/dev/null \
           | grep -oE '\+ESIMS:[[:space:]]*[01][[:space:]]*,[[:space:]]*[0-9]+' \
           | tr -d ' ' \
           | grep -E '\+ESIMS:[01],(0|11|12)$' \
           | tail -n1)
    [ -n "$last" ] || return 0
    ins=${last#+ESIMS:}; ins=${ins%%,*}
    cause=${last##*,}
    case "$cause" in
        12) val=1 ;;
        11) val=0 ;;
        0)  val=$ins ;;
        *)  return 0 ;;
    esac
    set_state "$val"
    say "seeded pSIM present=$val from log (+ESIMS: $ins,$cause)"
}

# Seed /tmp/psim_present.  In the pSIM-active slot AT+ESIMS? really does
# report the physical pSIM.  In eSIM-active mode the log replay above or the
# persisted /data/psim_present_last value is the only hint.
#
# At boot the modem/atcid can still be coming up when the watcher starts, so
# retry a few times before giving up.  If it is still unavailable the
# background loop below calls seed again until the state file exists.
seed(){
    _try=0
    while [ $_try -lt 5 ]; do
        _try=$((_try + 1))
        slot=$(at 'AT+ESIMMAP?' seed | sed -n 's/.*ESIMMAP:[[:space:]]*\([0-9][0-9]*\).*/\1/p' | head -n1)
        case "$slot" in
            1)
                val=$(at 'AT+ESIMS?' seed | grep -oE '\+ESIMS: [01]' | head -n1 | grep -oE '[01]')
                case "$val" in
                    0|1) set_state "$val"
                         say "seeded pSIM present=$val (pSIM slot active)"
                         return 0 ;;
                esac
                ;;
            2)
                h=$(cat "$STATE" 2>/dev/null | tr -d ' \r\n')
                case "$h" in
                    0|1) save_last "$h"; return 0 ;;
                    *)
                        saved=$(cat "$STATE_LAST" 2>/dev/null | tr -d ' \r\n')
                        case "$saved" in
                            0|1) printf '%s\n' "$saved" > "$STATE" 2>/dev/null
                                 say "seeded pSIM present=$saved from saved state (eSIM active)" ;;
                        esac
                        ;;
                esac
                return 0
                ;;
        esac
        sleep 3
    done
    return 0
}

parse(){
    while IFS= read -r line; do
        case "$line" in
            *+ESIMS:*) ;;
            *) continue ;;
        esac
        ev=$(printf '%s\n' "$line" \
             | sed -n 's/.*+ESIMS:[[:space:]]*\([01][[:space:]]*,[[:space:]]*[0-9][0-9]*\).*/\1/p' \
             | head -n1 | tr -d ' ')
        [ -n "$ev" ] || continue
        ins=${ev%%,*}
        cause=${ev##*,}
        echo "$(date '+%H:%M:%S') URC $line" >>$LOG
        case "$cause" in
            12)
                set_state 1
                say "pSIM inserted (SIM_PLUG_IN)"
                ;;
            11)
                set_state 0
                say "pSIM removed (SIM_PLUG_OUT)"
                ;;
            0)
                if [ "$ins" = "1" ]; then
                    set_state 1
                    say "physical SIM present (SIM_CARD_INSERTED)"
                else
                    set_state 0
                    say "physical SIM removed (SIM_CARD_REMOVED)"
                fi
                ;;
            9|10)
                # eSIM VSIM on/off - not the physical pSIM slot.
                ;;
            *)
                say "ignored +ESIMS event inserted=$ins cause=$cause"
                ;;
        esac
    done
}

seed_from_log
seed
arm init
say "watcher start (pid $$)"

# Re-arm periodically even when logread -f never exits, and immediately when a
# slot/CFUN change touches /tmp/sim_urc.rearm.  Polling every 10 s keeps the
# reaction fast without spawning extra modem commands.
(
    while true; do
        _i=0
        while [ $_i -lt 12 ]; do
            [ -f "$REARM" ] && break
            sleep 10
            _i=$((_i + 1))
        done
        if [ -f "$REARM" ]; then
            rm -f "$REARM" 2>/dev/null || true
            say "URC re-arm requested"
        fi
        [ -e "$STATE" ] || seed
        arm bg
    done
) >/dev/null 2>&1 &

# logread -f stays attached; if it ever exits (rotation, syslog restart),
# restart it and arm the URC subscription again.
while true; do
    logread -f 2>/dev/null | parse
    say "logread -f exited; restarting in 5 s"
    sleep 5
    arm main
done
