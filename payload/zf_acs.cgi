#!/bin/sh
# Queue ACS form posts for the root refresh loop.
#
# The stock Setting_acs page hard-codes every input and Apply as disabled and
# cwmpApply() is a stub.  zf_brand.js enables the fields and posts here.  This
# CGI never talks to an ACS and never stores a password in the web tree: it
# only writes the raw body to /tmp, where vendor_status.sh (root) validates it,
# saves /data/zf_acs.conf and forces ACS_ENABLED=0.  ztr69/obuspa stay alive;
# TR-069 is blocked at the firewall + DNS sinkhole layer, so an edited URL
# can never re-enable ACS.
LEN=${CONTENT_LENGTH:-0}

case "$LEN" in
    ''|*[!0-9]*) LEN=0 ;;
esac
# Cap the body: this is a settings form, not a file upload.
[ "$LEN" -gt 8192 ] && LEN=8192

rm -f /tmp/zf_acs_req 2>/dev/null
if [ "$LEN" -gt 0 ]; then
    dd bs=1 count="$LEN" of=/tmp/zf_acs_req 2>/dev/null
fi

if [ -s /tmp/zf_acs_req ]; then
    chmod 600 /tmp/zf_acs_req 2>/dev/null
    BODY='{"ok":1,"queued":1}'
else
    BODY='{"ok":0,"queued":0}'
fi

printf 'Content-Type: application/json; charset=utf-8\r\n'
printf 'Cache-Control: no-store, no-cache, must-revalidate\r\n'
printf 'Pragma: no-cache\r\n'
printf 'Content-Length: %s\r\n\r\n' "${#BODY}"
printf '%s\n' "$BODY"
exit 0
