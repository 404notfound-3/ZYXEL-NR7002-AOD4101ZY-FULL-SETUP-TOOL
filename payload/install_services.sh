#!/bin/sh
# Run from a private staging directory on the target, after LuCI installation.
set -eu
umask 077
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
fail() { echo "Service setup failed: $*" >&2; exit 1; }
[ "$(uname -m)" = aarch64 ] || fail "requires AArch64"
[ -x /usr/bin/mipc_wan_cli ] || fail "missing modem CLI"
[ -f /sys/fs/cgroup/cgroup.controllers ] && grep -qw cpu /sys/fs/cgroup/cgroup.controllers || fail "requires cgroup v2 CPU controller"
check_hash() {
 actual=$(sha256sum "$1") || fail "cannot hash $1"
 [ "${actual%% *}" = "$2" ] || fail "unsupported or damaged $1"
}
check_hash /usr/lib/libqlril.so 625ab38ec0efe4127a5212df05cc67e49493805167dd60abf6b0bb5969ae1efc
if command -v openssl >/dev/null; then
 openssl base64 -d <sms_ril.b64 >odu_sms_ril.so
else
 lua -e 'io.write((require"mime".unb64(io.read("*a"))))' <sms_ril.b64 >odu_sms_ril.so
fi
check_hash odu_sms_ril.so 4b42dd069ac4550987e706ba416d15be0dc7288922fedd67b8fdb39e8ad25b97
lua -e 'require"luci.jsonc"; require"nixio.fs"; require"ubus"; assert(package.loadlib("./odu_sms_ril.so","sms_submit"))'
for f in *.lua; do lua -e "assert(loadfile('$f'))"; done
sh -n at-query-guard.init
ctl=/usr/lib/lua/luci/controller/admin/telephony.lua
page=/usr/lib/lua/luci/view/admin_telephony/overview.htm
if [ -s "$ctl" ] && [ -s "$page" ]; then
 cp "$ctl" telephony.lua
 cp "$page" overview.htm
elif [ ! -e "$ctl" ] && [ ! -e "$page" ]; then
 cat >telephony.lua <<'LUA'
module("luci.controller.admin.telephony",package.seeall)
function index()
 entry({"admin","telephony"},firstchild(),"Telephony",60).dependent=false
 entry({"admin","telephony","overview"},template("admin_telephony/overview"),_("Overview"),1)
 entry({"admin","telephony","trigger_call_dial_constant"},call("action_dial_call"))
end
function action_dial_call()
end
LUA
 printf '%s\n' '<%+header%><h2>Telephony</h2><fieldset><legend><%:Call Control%></legend></fieldset><%+footer%>' >overview.htm
else
 fail "incomplete telephony template/controller pair"
fi
lua voice_prepare.lua
mkdir -p /data/odu_sms/outgoing /etc/odu_sms /xdata/SMS/Inbox /data/luciroot/etc/odu_sms
chmod 700 /data/odu_sms/outgoing
for f in contacts settings; do
 [ -s /etc/odu_sms/$f.json ] || echo '{}' > /etc/odu_sms/$f.json
 dest=/data/luciroot/etc/odu_sms/$f.json
 [ -L /etc/odu_sms/$f.json ] || cp -p /etc/odu_sms/$f.json "$dest"
done
# Keep first-install originals outside the deployment archive.
backup=/data/zyxelflow-service-backup
mkdir -p "$backup"
chmod 700 "$backup"
put() {
 src=$1; dest=$2; mode=$3
 if [ -f "$dest" ] && [ ! -e "$backup/$src" ]; then cp -p "$dest" "$backup/$src"; fi
 for dst in "/data/luciroot$dest" "$dest"; do
  mkdir -p "$(dirname "$dst")"
  cp "$src" "$dst.zf-new"
  chmod "$mode" "$dst.zf-new"
  mv -f "$dst.zf-new" "$dst"
 done
}
put odu_sms_ril.so /usr/lib/odu_sms_ril.so 644
put odu_sms.lua /usr/bin/odu_sms.lua 755
put sms_sms.js /www/luci-static/resources/view/sms/sms.js 644
put cellular.lua /usr/lib/lua/luci/controller/admin/cellular.lua 644
put voice_control.lua /usr/lib/lua/luci/voice_control.lua 644
put telephony.lua "$ctl" 644
put overview.htm "$page" 644
put at-query-guard.lua /usr/bin/at-query-guard.lua 755
put at-query-guard.init /etc/init.d/at-query-guard 755
rm -f /tmp/luci-modulecache/6C7563692E636F6E74726F6C6C65722E61646D696E2E74656C6570686F6E79 \
 /tmp/luci-modulecache/6C7563692E766F6963655F636F6E74726F6C \
 /tmp/luci-modulecache/6C7563692E636F6E74726F6C6C65722E61646D696E2E63656C6C756C6172
rm -f /tmp/luci-indexcache*
/etc/init.d/at-query-guard enable
/etc/init.d/at-query-guard restart
sleep 2
ubus call service list '{"name":"at-query-guard"}' | grep -q '"running":[[:space:]]*true' || fail "guard did not start"
[ -e /etc/rc.d/S99at-query-guard ] || fail "guard startup missing"
lua /usr/bin/odu_sms.lua status | grep -q '"inbox"' || fail "SMS status"
lua -e 'local r=require"luci.voice_control".call("status");assert(r.ok,r.error)'
touch /data/odu_sms/guard-enabled
echo ZF_SERVICES_OK
