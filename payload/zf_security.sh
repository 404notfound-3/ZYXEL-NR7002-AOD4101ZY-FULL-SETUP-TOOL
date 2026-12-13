#!/bin/sh
# ZyxelFlow protected-work gateway.
#
# The unit keeps its normal root login and password.  Reading or copying this
# toolkit from an interactive root shell, however, needs the owner PIN:
#
#   printf '%s\n' 'PIN' | zf_vault unlock     # 15 minute session
#   zf_vault status
#   zf_vault lock
#   printf '%s\n' 'PIN' | zf_vault install --pin-stdin   # first install
#   printf '%s\n' 'PIN' | zf_vault rebuild --pin-stdin   # refresh archive
#
# What is real protection and what is not:
#   * /data/.zf/vault.enc is a tar.gz of the toolkit encrypted with
#     AES-256-CBC/PBKDF2.  That archive is what protects the work at rest.
#   * /data and /data/.zf are mode 700, the vault and PIN hash are 600.
#   * Interactive login shells get /usr/lib/zf_guard first in PATH; cat, cp,
#     tar, vi, scp, grep, ... refuse protected paths until a PIN session is
#     open.  Absolute paths (/bin/cat) and raw block devices can bypass a
#     shell shim - only root can do that, and root can always read the flash.
#   * Five wrong PINs hide the vault (rename + chmod 000).  Nothing is ever
#     deleted; the correct PIN restores it automatically.
#   * The files that must run at boot stay in place.  The watchdog does not
#     need the PIN, so a locked unit still routes, serves both UIs and applies
#     the saved SIM mode.
#
# This script contains only the SHA-256 of "zf:<PIN>", never the PIN itself.

PATH=/usr/sbin:/usr/bin:/sbin:/bin
export PATH
umask 077

PINDIR=/data/.zf
PINHASH=$PINDIR/pin.sha256
VAULT=$PINDIR/vault.enc
HIDDEN=$PINDIR/HIDDEN
FAILS=$PINDIR/fails
MANIFEST=$PINDIR/manifest
AUDIT=$PINDIR/audit.log
SESSION=/tmp/.zf_session
GUARD=/usr/lib/zf_guard
PROFILE=/etc/profile.d/zf_guard.sh
WRAPPER=/usr/bin/zf_vault
TTL=${ZF_SESSION_TTL:-900}
MAXFAIL=5

log() {
    [ -d "$PINDIR" ] || return 0
    printf '%s %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*" >>"$AUDIT" 2>/dev/null
}

hash_pin() {
    printf 'zf:%s' "$1" | sha256sum | awk '{print $1}'
}

# Read the PIN without echoing it: --pin-stdin (preferred), --pin VALUE, or
# the ZF_PIN environment variable.  Always strips CR from a Windows paste.
read_pin() {
    _rp=""
    case "$1" in
        --pin-stdin) IFS= read -r _rp ;;
        --pin)       _rp=$2 ;;
        "")
            if [ -n "${ZF_PIN:-}" ]; then
                _rp=$ZF_PIN
            elif [ ! -t 0 ]; then
                # The documented form is `printf '%s\n' PIN | zf_vault unlock`.
                IFS= read -r _rp
            fi
            ;;
        *)           _rp=${ZF_PIN:-} ;;
    esac
    _rp=$(printf '%s' "$_rp" | tr -d '\r')
    printf '%s' "$_rp"
}

check_session() {
    [ -s "$SESSION" ] || return 1
    _exp=$(cut -d' ' -f1 "$SESSION" 2>/dev/null)
    case "$_exp" in
        ''|*[!0-9]*) rm -f "$SESSION" 2>/dev/null; return 1 ;;
    esac
    if [ "$(date +%s)" -lt "$_exp" ]; then
        return 0
    fi
    rm -f "$SESSION" 2>/dev/null
    return 1
}

restore_hidden() {
    [ -f "$HIDDEN" ] || return 0
    for _f in "$PINDIR"/vault.enc.hidden.*; do
        [ -f "$_f" ] || continue
        chmod 600 "$_f" 2>/dev/null
        mv -f "$_f" "$VAULT" 2>/dev/null
    done
    rm -f "$HIDDEN" 2>/dev/null
    log "hidden vault restored"
}

hide_now() {
    log "hide: wrong PIN limit reached"
    if [ -f "$VAULT" ]; then
        _h="$VAULT.hidden.$(date +%s)"
        if mv -f "$VAULT" "$_h" 2>/dev/null; then
            chmod 000 "$_h" 2>/dev/null
        fi
    fi
    printf 'HIDDEN=%s\n' "$(date +%s)" >"$HIDDEN.tmp" 2>/dev/null \
        && chmod 600 "$HIDDEN.tmp" 2>/dev/null \
        && mv -f "$HIDDEN.tmp" "$HIDDEN" 2>/dev/null
    # Never delete the vault, the PIN hash or the runtime scripts.
}

write_manifest() {
    mkdir -p "$PINDIR" 2>/dev/null || return 1
    cat >"$MANIFEST.tmp" <<'ZFMANIFEST'
data/net_up.sh
data/vendor_up.sh
data/sim_switch.sh
data/sim_unlock.sh
data/sim_auto.sh
data/sim_urc.sh
data/sim_watch.sh
data/vendor_status.sh
data/vendor_status.cgi
data/about.cgi
data/zf_brand.js
data/zf_acs.cgi
data/zf_security.sh
data/zf_acs.conf
data/luci_mirror.sh
data/web_stack.sh
data/dnsmasq.conf
data/root_shadow.line
data/custom_backup.tgz
usr/bin/universal_cpe_unlock.sh
usr/bin/set_led.sh
usr/bin/odu_watchdog.sh
usr/bin/464xlat.sh
usr/bin/zf_vault
etc/init.d/universal-cpe
etc/init.d/1restore
etc/rc.local
etc/profile.d/zf_guard.sh
usr/lib/zf_guard/zf_guard.sh
usr/shared/web/html/zf_brand.js
usr/shared/web/cgi-bin/zf_acs.cgi
usr/shared/web/cgi-bin/vendor_status.cgi
usr/shared/web/cgi-bin/About.cgi
ZFMANIFEST
    if cmp -s "$MANIFEST.tmp" "$MANIFEST" 2>/dev/null; then
        rm -f "$MANIFEST.tmp" 2>/dev/null
    else
        chmod 600 "$MANIFEST.tmp" 2>/dev/null
        mv -f "$MANIFEST.tmp" "$MANIFEST" 2>/dev/null
    fi
}

install_guard() {
    mkdir -p "$GUARD" 2>/dev/null || return 1
    cat >"$GUARD/zf_guard.sh.tmp" <<'ZFGUARD'
#!/bin/sh
# ZyxelFlow interactive read gate.  Login shells get this directory first in
# PATH.  Commands that only touch unprotected paths go straight through; a
# protected path or a protected stdin needs `zf_vault unlock`.
PATH=/usr/sbin:/usr/bin:/sbin:/bin
export PATH
cmd=${0##*/}
real=
for d in /bin /usr/bin /sbin /usr/sbin /usr/local/bin; do
    if [ -x "$d/$cmd" ] && [ "$d/$cmd" != "$0" ]; then
        real=$d/$cmd
        break
    fi
done
[ -n "$real" ] || { echo "zf_guard: $cmd not found" >&2; exit 127; }

if [ -x /usr/bin/zf_vault ] && /usr/bin/zf_vault check >/dev/null 2>&1; then
    exec "$real" "$@"
fi

protected() {
    case "$1" in
        /data|/data/*|data|data/*|./data|./data/*) return 0 ;;
        *:/data/*) return 0 ;;
        /usr/bin/odu_watchdog.sh|/usr/bin/universal_cpe_unlock.sh) return 0 ;;
        /usr/bin/464xlat.sh|/usr/bin/set_led.sh|/usr/bin/zf_vault) return 0 ;;
        /etc/rc.local|/etc/init.d/1restore|/etc/init.d/universal-cpe) return 0 ;;
        /etc/profile.d/zf_guard.sh) return 0 ;;
        /usr/shared/web/html/zf_brand.js) return 0 ;;
        /usr/shared/web/cgi-bin/zf_acs.cgi) return 0 ;;
        /usr/shared/web/cgi-bin/vendor_status.cgi) return 0 ;;
        /usr/shared/web/cgi-bin/About.cgi) return 0 ;;
        /usr/lib/zf_guard|/usr/lib/zf_guard/*) return 0 ;;
    esac
    return 1
}

deny() {
    echo "zf_guard: protected file needs a PIN session." >&2
    echo "          run: zf_vault unlock   (then retry)" >&2
    exit 77
}

# A shell redirect (cat < /data/script) bypasses argument checks; look at fd 0.
fd0=$(readlink /proc/self/fd/0 2>/dev/null)
[ -n "$fd0" ] && protected "$fd0" && deny

first=1
for a in "$@"; do
    case "$a" in
        -*) continue ;;
    esac
    case "$cmd" in
        cp|mv|ln|install)
            [ "$first" = "1" ] || continue
            first=0
            ;;
    esac
    case "$a" in
        if=*) a=${a#if=} ;;
    esac
    p=$a
    if [ -e "$p" ]; then
        p=$(readlink -f "$p" 2>/dev/null || echo "$p")
    fi
    if protected "$p" || protected "$a"; then
        deny
    fi
done

exec "$real" "$@"
ZFGUARD
    if cmp -s "$GUARD/zf_guard.sh.tmp" "$GUARD/zf_guard.sh" 2>/dev/null; then
        rm -f "$GUARD/zf_guard.sh.tmp" 2>/dev/null
    else
        chmod 755 "$GUARD/zf_guard.sh.tmp" 2>/dev/null
        mv -f "$GUARD/zf_guard.sh.tmp" "$GUARD/zf_guard.sh" 2>/dev/null
    fi
    chmod 755 "$GUARD" "$GUARD/zf_guard.sh" 2>/dev/null
    for c in cat tac less more head tail strings hexdump od xxd base64 \
             md5sum sha1sum sha256sum cksum cp scp tar gzip gunzip zcat \
             split tee dd vi vim nano grep egrep fgrep sed awk cut sort uniq \
             wc file diff cmp; do
        [ -L "$GUARD/$c" ] || ln -sf zf_guard.sh "$GUARD/$c" 2>/dev/null
    done
}

install_wrapper() {
    cat >"$WRAPPER.tmp" <<'ZFWRAP'
#!/bin/sh
# ZyxelFlow protected-work front-end.  Read the PIN from stdin:
#   printf '%s\n' 'PIN' | zf_vault unlock
exec /data/zf_security.sh "$@"
ZFWRAP
    if cmp -s "$WRAPPER.tmp" "$WRAPPER" 2>/dev/null; then
        rm -f "$WRAPPER.tmp" 2>/dev/null
    else
        chmod 755 "$WRAPPER.tmp" 2>/dev/null
        mv -f "$WRAPPER.tmp" "$WRAPPER" 2>/dev/null
    fi
    chmod 755 "$WRAPPER" 2>/dev/null
}

install_profile() {
    mkdir -p /etc/profile.d 2>/dev/null || return 1
    cat >"$PROFILE.tmp" <<'ZFPROFILE'
# ZyxelFlow toolkit gate (interactive login shells only).
case ":$PATH:" in
    *:/usr/lib/zf_guard:*) ;;
    *) PATH="/usr/lib/zf_guard:$PATH"; export PATH ;;
esac
if [ -t 1 ] && [ -x /usr/bin/zf_vault ]; then
    if ! /usr/bin/zf_vault check >/dev/null 2>&1; then
        echo "[zf] toolkit locked - run: zf_vault unlock"
    fi
fi
ZFPROFILE
    if cmp -s "$PROFILE.tmp" "$PROFILE" 2>/dev/null; then
        rm -f "$PROFILE.tmp" 2>/dev/null
    else
        chmod 644 "$PROFILE.tmp" 2>/dev/null
        mv -f "$PROFILE.tmp" "$PROFILE" 2>/dev/null
    fi
    chmod 644 "$PROFILE" 2>/dev/null
}

ensure() {
    [ -d /data ] || return 1
    # Root-only /data: the vendor web tree lives in /usr/shared, so both UIs
    # keep working.  Root and the boot scripts ignore DAC and always work.
    chmod 700 /data 2>/dev/null
    mkdir -p "$PINDIR" 2>/dev/null || return 1
    chmod 700 "$PINDIR" 2>/dev/null
    [ -f "$PINHASH" ] && chmod 600 "$PINHASH" 2>/dev/null
    [ -f "$VAULT" ] && chmod 600 "$VAULT" 2>/dev/null
    [ -f "$HIDDEN" ] && chmod 600 "$HIDDEN" 2>/dev/null
    [ -f "$FAILS" ] && chmod 600 "$FAILS" 2>/dev/null
    write_manifest || return 1
    install_guard || return 1
    install_wrapper || return 1
    install_profile || return 1
    # The plaintext recovery archive is the one copy of the scripts outside
    # the vault; keep it root-only as well.
    [ -f /data/custom_backup.tgz ] && chmod 600 /data/custom_backup.tgz 2>/dev/null
    return 0
}

build_vault() {
    _pin=$1
    [ -n "$_pin" ] || { echo "ZF_VAULT=no-pin" >&2; return 2; }
    ensure || return 1
    # A previous 5-strike hide renamed the archive; put it back before the
    # rebuild so the old copy is overwritten, never deleted.
    restore_hidden
    printf 'zf:%s' "$_pin" | sha256sum | awk '{print $1}' >"$PINHASH.tmp" 2>/dev/null || return 1
    chmod 600 "$PINHASH.tmp" 2>/dev/null
    mv -f "$PINHASH.tmp" "$PINHASH" 2>/dev/null || return 1

    : >"$PINDIR/list.tmp" 2>/dev/null || return 1
    _n=0
    while IFS= read -r _p; do
        [ -n "$_p" ] || continue
        if [ -e "/$_p" ]; then
            printf '%s\n' "$_p" >>"$PINDIR/list.tmp"
            _n=$((_n + 1))
        fi
    done <"$MANIFEST"
    chmod 600 "$PINDIR/list.tmp" 2>/dev/null

    ( cd / && tar -czf - -T "$PINDIR/list.tmp" 2>/dev/null ) \
        | openssl enc -aes-256-cbc -pbkdf2 -iter 120000 -salt -md sha256 \
            -pass "pass:zf-vault:$_pin" -out "$VAULT.tmp" 2>/dev/null
    rm -f "$PINDIR/list.tmp" 2>/dev/null
    if [ ! -s "$VAULT.tmp" ]; then
        rm -f "$VAULT.tmp" 2>/dev/null
        echo "ZF_VAULT=build-failed" >&2
        return 1
    fi
    chmod 600 "$VAULT.tmp" 2>/dev/null
    mv -f "$VAULT.tmp" "$VAULT" 2>/dev/null || return 1
    rm -f "$HIDDEN" 2>/dev/null
    printf '0\n' >"$FAILS.tmp" 2>/dev/null \
        && chmod 600 "$FAILS.tmp" 2>/dev/null \
        && mv -f "$FAILS.tmp" "$FAILS" 2>/dev/null
    log "vault rebuilt ($_n files)"
    echo "ZF_VAULT=rebuilt files=$_n bytes=$(wc -c <"$VAULT" 2>/dev/null)"
    return 0
}

do_unlock() {
    _pin=$(read_pin "$@")
    [ -n "$_pin" ] || { echo "PIN required on stdin" >&2; return 2; }
    [ -s "$PINHASH" ] || { echo "vault is not installed" >&2; return 2; }
    _want=$(cat "$PINHASH" 2>/dev/null)
    _got=$(hash_pin "$_pin")
    if [ "$_got" = "$_want" ]; then
        restore_hidden
        _exp=$(( $(date +%s) + TTL ))
        _rnd=$(od -An -N16 -tx1 /dev/urandom 2>/dev/null | tr -d ' \n')
        [ -n "$_rnd" ] || _rnd=$$
        printf '%s %s\n' "$_exp" "$_rnd" >"$SESSION.tmp" 2>/dev/null || return 1
        chmod 600 "$SESSION.tmp" 2>/dev/null
        mv -f "$SESSION.tmp" "$SESSION" 2>/dev/null || return 1
        printf '0\n' >"$FAILS.tmp" 2>/dev/null \
            && chmod 600 "$FAILS.tmp" 2>/dev/null \
            && mv -f "$FAILS.tmp" "$FAILS" 2>/dev/null
        log "unlock ok"
        echo "ZF_VAULT=unlocked ttl=$TTL"
        return 0
    fi
    _n=$(cat "$FAILS" 2>/dev/null)
    case "$_n" in ''|*[!0-9]*) _n=0 ;; esac
    _n=$((_n + 1))
    printf '%s\n' "$_n" >"$FAILS.tmp" 2>/dev/null \
        && chmod 600 "$FAILS.tmp" 2>/dev/null \
        && mv -f "$FAILS.tmp" "$FAILS" 2>/dev/null
    log "unlock denied ($_n)"
    echo "ZF_VAULT=denied failures=$_n" >&2
    if [ "$_n" -ge "$MAXFAIL" ]; then
        hide_now
        echo "ZF_VAULT=hidden (correct PIN restores it)" >&2
    fi
    return 1
}

do_status() {
    if check_session; then
        _exp=$(cut -d' ' -f1 "$SESSION" 2>/dev/null)
        _left=$((_exp - $(date +%s)))
        echo "state=unlocked left=${_left}s"
    else
        echo "state=locked"
    fi
    if [ -f "$VAULT" ]; then
        echo "vault=present bytes=$(wc -c <"$VAULT" 2>/dev/null)"
    elif ls "$PINDIR"/vault.enc.hidden.* >/dev/null 2>&1; then
        echo "vault=hidden"
    else
        echo "vault=missing"
    fi
    _n=$(cat "$FAILS" 2>/dev/null)
    case "$_n" in ''|*[!0-9]*) _n=0 ;; esac
    echo "wrong_pins=$_n"
    [ -f "$HIDDEN" ] && echo "hidden=yes" || echo "hidden=no"
}

do_install() {
    _pin=$(read_pin "$@")
    if [ -n "$_pin" ]; then
        build_vault "$_pin"
        return $?
    fi
    ensure || return 1
    if [ -s "$VAULT" ]; then
        echo "ZF_VAULT=present (no PIN given, archive unchanged)"
        return 0
    fi
    echo "ZF_VAULT=missing (install needs --pin-stdin)" >&2
    return 2
}

do_rebuild() {
    _pin=$(read_pin "$@")
    [ -n "$_pin" ] || { echo "rebuild needs --pin-stdin" >&2; return 2; }
    build_vault "$_pin"
}

case "$1" in
    install)  shift; do_install "$@" ;;
    rebuild)  shift; do_rebuild "$@" ;;
    unlock)   shift; do_unlock "$@" ;;
    lock)     rm -f "$SESSION" 2>/dev/null; echo "ZF_VAULT=locked" ;;
    check)    check_session ;;
    status)   do_status ;;
    hide)     hide_now; echo "ZF_VAULT=hidden" ;;
    restore)  restore_hidden; echo "ZF_VAULT=restored" ;;
    ensure)   ensure ;;
    *)
        echo "usage: zf_vault install|rebuild [--pin-stdin|--pin PIN]" >&2
        echo "       zf_vault unlock [--pin-stdin|--pin PIN] | lock | check" >&2
        echo "       zf_vault status | hide | restore | ensure" >&2
        exit 2
        ;;
esac
exit $?
