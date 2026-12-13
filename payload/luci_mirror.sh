#!/bin/sh
# Mirror /data/luciroot into / with symlinks (for tmpfs root overlay)
R=/data/luciroot
[ -d "$R" ] || exit 0
cd "$R" || exit 0
find . -type d | while read d; do
    [ "$d" = "." ] && continue
    t="/${d#./}"
    mkdir -p "$t" 2>/dev/null
done
find . ! -type d | while read f; do
    t="/${f#./}"
    [ -e "$t" ] && [ ! -L "$t" ] && continue
    mkdir -p "$(dirname "$t")" 2>/dev/null
    ln -sfn "$R/${f#./}" "$t"
done
# LuCI 21.02.7 was built against libubus.so.20210630 but this firmware ships
# libubus.so.20210603.  uhttpd_ubus.so/rpcd need the compatibility name or
# every /cgi-bin/luci request dies with a module-load error.
[ -e /lib/libubus.so.20210603 ] && \
    ln -sf /lib/libubus.so.20210603 /usr/lib/libubus.so.20210630 2>/dev/null || true

# Drop LuCI's compiled-module cache so a redeploy is picked up immediately.
rm -rf /tmp/luci-modulecache /tmp/luci-indexcache* 2>/dev/null
echo "mirror done"
