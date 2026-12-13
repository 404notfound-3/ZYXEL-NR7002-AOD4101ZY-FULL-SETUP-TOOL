#!/bin/sh
# CGI wrapper for the stock Airtel FWA About page.
#
# The stock About.cgi reads SYSIN_IMEI / IMSI / ICCID through ccc_das and the
# eSIM block through /tmp/esiminfo.  ccc_das is management-only on this unit
# and the RDM objects are absent in pSIM mode, so every identity field renders
# blank.  This wrapper renders the same template from /tmp/vendor_status.env,
# which vendor_status.sh refresh fills from board_access and the active SIM
# (AT+CGSN / AT+CIMI / AT+CCID).  The values therefore follow the slot that is
# actually in use: pSIM (Jio/Vi) or the soldered Airtel eSIM.
ENVF=/tmp/vendor_status.env
TPL=/usr/shared/web/cgi-bin/html_Airtel_FWA/About.html

printf 'Content-Type: text/html; charset=utf-8\r\n'
printf 'Cache-Control: no-cache, no-store, must-revalidate\r\n'
printf 'Pragma: no-cache\r\n\r\n'

# Defaults keep the page valid before the first refresh has run.
SYSIN_MODEL_NAME='-'
SYSIN_SERIAL_NUMBER='-'
SYSIN_IMEI='-'
SYSIN_IMSI='-'
SYSIN_ICCID='-'
SYSIN_MSISDN='-'
SYSIN_MACADDRESS='-'
SYSIN_CURRENT_APN='-'
SYSIN_SOFTWARE_VERSION='-'
SYSIN_HARDWARE_VERSION='-'
SYSIN_ETHERNET_DRIVER_VERSION='-'
SYSIN_SIM_SLOT='-'
SYSIN_INFOeSIM_Name='-'
SYSIN_INFOeSIM_Type='-'
SYSIN_INFOeSIM_Status='-'
SYSIN_INFOeSIM_EID='-'
SYSIN_INFOeSIM_IMSI='-'
SYSIN_INFOeSIM_ICCID='-'
SYSIN_INFOeSIM_MISIDN='-'
ACCESS_TECH='-'
SignalStrength_Enable='block'

# The cache is written by root with mode 644 and contains no quotes.
[ -s "$ENVF" ] && . "$ENVF" 2>/dev/null

if [ ! -s "$TPL" ]; then
    printf '<!doctype html><html><head><meta charset="utf-8">'
    printf '<title>About</title></head><body><h3>About</h3>'
    printf '<p>Model: %s<br>Serial: %s<br>IMEI: %s<br>IMSI: %s<br>ICCID: %s<br>' \
        "$SYSIN_MODEL_NAME" "$SYSIN_SERIAL_NUMBER" "$SYSIN_IMEI" \
        "$SYSIN_IMSI" "$SYSIN_ICCID"
    printf 'SIM: %s (%s, slot %s, %s)<br>APN: %s</p></body></html>' \
        "$SYSIN_INFOeSIM_Name" "$SYSIN_INFOeSIM_Type" "$SYSIN_SIM_SLOT" \
        "$SYSIN_INFOeSIM_Status" "$SYSIN_CURRENT_APN"
    exit 0
fi

sed \
    -e "s|##SYSIN_MODEL_NAME##|$SYSIN_MODEL_NAME|g" \
    -e "s|##SYSIN_SERIAL_NUMBER##|$SYSIN_SERIAL_NUMBER|g" \
    -e "s|##SYSIN_IMEI##|$SYSIN_IMEI|g" \
    -e "s|##SYSIN_IMSI##|$SYSIN_IMSI|g" \
    -e "s|##SYSIN_ICCID##|$SYSIN_ICCID|g" \
    -e "s|##SYSIN_MSISDN##|$SYSIN_MSISDN|g" \
    -e "s|##SYSIN_MACADDRESS##|$SYSIN_MACADDRESS|g" \
    -e "s|##SYSIN_CURRENT_APN##|$SYSIN_CURRENT_APN|g" \
    -e "s|##SYSIN_SOFTWARE_VERSION##|$SYSIN_SOFTWARE_VERSION|g" \
    -e "s|##SYSIN_HARDWARE_VERSION##|$SYSIN_HARDWARE_VERSION|g" \
    -e "s|##SYSIN_ETHERNET_DRIVER_VERSION##|$SYSIN_ETHERNET_DRIVER_VERSION|g" \
    -e "s|##SYSIN_SIM_SLOT##|$SYSIN_SIM_SLOT|g" \
    -e "s|##SYSIN_INFOeSIM_Name##|$SYSIN_INFOeSIM_Name|g" \
    -e "s|##SYSIN_INFOeSIM_Type##|$SYSIN_INFOeSIM_Type|g" \
    -e "s|##SYSIN_INFOeSIM_Status##|$SYSIN_INFOeSIM_Status|g" \
    -e "s|##SYSIN_INFOeSIM_EID##|$SYSIN_INFOeSIM_EID|g" \
    -e "s|##SYSIN_INFOeSIM_IMSI##|$SYSIN_INFOeSIM_IMSI|g" \
    -e "s|##SYSIN_INFOeSIM_ICCID##|$SYSIN_INFOeSIM_ICCID|g" \
    -e "s|##SYSIN_INFOeSIM_MISIDN##|$SYSIN_INFOeSIM_MISIDN|g" \
    -e "s|##ACCESS_TECH##|$ACCESS_TECH|g" \
    -e "s|##SignalStrength_Enable##|$SignalStrength_Enable|g" \
    "$TPL"
