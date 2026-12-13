#!/bin/sh
# Usage: /usr/bin/set_led.sh {green|blue|red|cyan|amber|blink-red|off}
L=/sys/class/leds

set_led() {
    local red="$1" green="$2" blue="$3" trigger="$4"
    [ -z "$trigger" ] && trigger="none"
    echo "$trigger" > "$L/led_5g_red/trigger" 2>/dev/null || true
    echo "$red"     > "$L/led_5g_red/brightness" 2>/dev/null || true
    echo "$trigger" > "$L/led_5g_green/trigger" 2>/dev/null || true
    echo "$green"   > "$L/led_5g_green/brightness" 2>/dev/null || true
    echo "$trigger" > "$L/led_5g_blue/trigger" 2>/dev/null || true
    echo "$blue"    > "$L/led_5g_blue/brightness" 2>/dev/null || true
}

case "$1" in
    green|g)   set_led 0 255 0 none ;;
    blue|b)    set_led 0 0 255 none ;;
    red|r)     set_led 255 0 0 none ;;
    cyan|c)    set_led 0 255 255 none ;;
    amber|y)   set_led 128 255 0 none ;;
    blink-red) set_led 255 0 0 timer ;;
    off)       set_led 0 0 0 none ;;
    *)         set_led 255 0 0 none ;;
esac
exit 0
