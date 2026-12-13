#!/bin/sh
# Runtime scripts must not inherit the interactive read gate from a login
# shell: automation runs as root and needs its own tools on PATH.
PATH=/usr/sbin:/usr/bin:/sbin:/bin
export PATH
# Vendor UI status bridge.
#
# The stock Home_connectionStatus.cgi asks ccc_das for SYSIN_* objects.  Those
# objects only exist while the vendor cm owns the PDP, so the page is blank in
# pSIM mode and shows "Disconnected" whenever cm is On-Hold.  This helper
# renders the same template from the real modem/interface state instead.
#
#   /data/vendor_status.sh install   # install the wrapper CGI (idempotent)
#   /data/vendor_status.sh refresh   # rebuild /tmp/vendor_status.env
#
# The refresh runs from odu_watchdog.sh (root).  The CGI itself only reads the
# world-readable env file and the HTML template, so it also works when
# mini_httpd drops CGI privileges to the web user.
#
# The same refresh publishes the live operator for the header: zf_brand.js
# reads /html/zf_operator.txt and replaces the hardcoded "airtel" wordmark and
# subtitle, so a Jio pSIM shows Jio, a BSNL SIM shows BSNL, and so on.
LOG=/tmp/vendor_status.log
ENVF=/tmp/vendor_status.env
TPL=/usr/shared/web/cgi-bin/html_Airtel_FWA/Home_connectionStatus.html
CGI=/usr/shared/web/cgi-bin/Home_connectionStatus.cgi
ORIG=/usr/shared/web/cgi-bin/Home_connectionStatus.cgi.real
START=/tmp/vendor_conn_start
WEBTPL=/usr/shared/web/cgi-bin/html_Airtel_FWA
BRANDDIR=/usr/shared/web/html
BRANDJS=$BRANDDIR/zf_brand.js
BRANDTXT=$BRANDDIR/zf_operator.txt
CELLTXT=$BRANDDIR/zf_cells.txt
ACSCONF=/data/zf_acs.conf
ACSPUB=$BRANDDIR/zf_acs.txt
ACSCGI=/usr/shared/web/cgi-bin/zf_acs.cgi
ABOUTCGI=/usr/shared/web/cgi-bin/About.cgi
ABOUTREAL=$ABOUTCGI.real
ABOUTTPL=$WEBTPL/About.html
say(){ echo "$(date '+%H:%M:%S') $*" >>$LOG; }

# BusyBox has no timeout(1); a wedged modem must not hold the watchdog loop.
runb() { _s=$1; shift; "$@" >/tmp/zf_vs.$$ 2>&1 & _p=$!; _i=0
         while [ $_i -lt $_s ] && kill -0 $_p 2>/dev/null; do sleep 1; _i=$((_i+1)); done
         kill -9 $_p 2>/dev/null; cat /tmp/zf_vs.$$ 2>/dev/null; rm -f /tmp/zf_vs.$$; }

mask_of() {
    case "$1" in
        8)  echo 255.0.0.0 ;;
        12) echo 255.240.0.0 ;;
        16) echo 255.255.0.0 ;;
        20) echo 255.255.240.0 ;;
        22) echo 255.255.252.0 ;;
        24) echo 255.255.255.0 ;;
        25) echo 255.255.255.128 ;;
        26) echo 255.255.255.192 ;;
        27) echo 255.255.255.224 ;;
        28) echo 255.255.255.240 ;;
        29) echo 255.255.255.248 ;;
        30) echo 255.255.255.252 ;;
        31) echo 255.255.255.254 ;;
        32) echo 255.255.255.255 ;;
        *)  echo "-" ;;
    esac
}

time_of() {
    s=$1
    [ -n "$s" ] || s=0
    [ "$s" -ge 0 ] 2>/dev/null || s=0
    printf '%d day %d:%02d:%02d' $((s/86400)) $((s%86400/3600)) $((s%3600/60)) $((s%60))
}

# India reuses MCC 404 for Airtel, BSNL, Vi and MTNL, so the modem's own
# network name is the primary source.  The APN prefix table in net_up.sh is
# the fallback for modems that report only a numeric PLMN.
net_from_name() {
    case "$(echo "$1" | tr 'a-z' 'A-Z')" in
        *JIO*) echo "Jio" ;;
        *AIRTEL*) echo "Airtel" ;;
        *BSNL*|*CELLONE*) echo "BSNL" ;;
        *MTNL*|*DOLPHIN*|*TRUMP*) echo "MTNL" ;;
        *VODAFONE*|*IDEA*|VI|VI\ *) echo "Vi" ;;
        *) echo "" ;;
    esac
}

net_from_plmn() {
    case "$1" in
        405840*|40585[4-9]*|40586[0-9]*|40587[0-4]*) echo "Jio" ;;
        40402*|40403*|40410*|40416*|40431*|40440*|40445*|40449*|40470*|40490*|4049[2-8]*|4055[1-6]*) echo "Airtel" ;;
        40434*|40438*|40451*|40453*|40454*|40455*|40457*|40458*|40459*|40462*|40464*|40466*|4047[1-7]*|40479*|40480*|40481*) echo "BSNL" ;;
        40468*|40469*) echo "MTNL" ;;
        40401*|4040[4-5]*|40407*|4041[1-5]*|40419*|4042[0-2]*|40424*|40427*|40430*|40443*|40446*|40456*|40460*|40478*|4048[2-9]*|40566*|40567*|40570*|40575[0-6]*|405799*|40584[5-9]*|40585[0-3]*) echo "Vi" ;;
        *) echo "" ;;
    esac
}

tech_for() {
    case "$1" in
        Jio|Airtel|Vi) echo "4G/5G" ;;
        BSNL|MTNL) echo "4G" ;;
        *) echo "-" ;;
    esac
}

# Carrier network -> data APN (same map as net_up.sh detect_apn).  Only a
# fallback for the UI when /data/custom_apn and the live PDP are both empty.
apn_for_carrier() {
    case "$1" in
        Jio) echo "jionet" ;;
        Airtel) echo "airtelfwamdu.com" ;;
        Vi) echo "www" ;;
        BSNL) echo "bsnlnet" ;;
        MTNL) echo "mtnl.net" ;;
        *) echo "jionet" ;;
    esac
}

# Every template must carry exactly one versioned brand tag.  The boot hooks
# and sim_switch can call install at the same moment, so serialise the shared
# template writes with a pid lock; the ?v= suffix also evicts an older cached
# copy of the script from the browser.
BRANDTAG='<script type="text/javascript" src="/html/zf_brand.js?v=3"></script>'
BRANDLOCK=/tmp/zf_brand.lock

brand_lock() {
    if mkdir "$BRANDLOCK" 2>/dev/null; then
        echo $$ > "$BRANDLOCK/pid" 2>/dev/null
        return 0
    fi
    _lp=$(cat "$BRANDLOCK/pid" 2>/dev/null)
    if [ -n "$_lp" ] && kill -0 "$_lp" 2>/dev/null; then
        return 1
    fi
    rm -rf "$BRANDLOCK" 2>/dev/null
    mkdir "$BRANDLOCK" 2>/dev/null || return 1
    echo $$ > "$BRANDLOCK/pid" 2>/dev/null
    return 0
}

brand_unlock() { rm -rf "$BRANDLOCK" 2>/dev/null; }

brand_normalize() {
    # Remove every earlier injection (any attributes/version) and put one
    # current tag directly before </head>.  awk handles several tags on one
    # line, which sed cannot replace reliably.
    _f=$1
    _tmp="$_f.zfnew.$$"
    awk -v tag="$BRANDTAG" '
        {
            line = $0
            while (match(line, /<script[^>]*src="\/html\/zf_brand\.js[^"]*"[^>]*><\/script>/)) {
                line = substr(line, 1, RSTART - 1) substr(line, RSTART + RLENGTH)
            }
            if (index(line, "</head>") > 0) sub(/<\/head>/, tag "</head>", line)
            print line
        }
    ' "$_f" > "$_tmp" 2>/dev/null || { rm -f "$_tmp"; return 1; }
    mv -f "$_tmp" "$_f" 2>/dev/null || { rm -f "$_tmp"; return 1; }
    return 0
}

install_brand() {
    [ -d "$BRANDDIR" ] || return 0
    brand_lock || return 0
    if [ -s /data/zf_brand.js ] && ! cmp -s /data/zf_brand.js "$BRANDJS" 2>/dev/null; then
        cp -f /data/zf_brand.js "$BRANDJS.zfnew" 2>/dev/null \
            && chmod 644 "$BRANDJS.zfnew" 2>/dev/null \
            && mv -f "$BRANDJS.zfnew" "$BRANDJS" 2>/dev/null \
            && say "brand script installed"
    fi
    for f in "$WEBTPL"/*.html; do
        [ -f "$f" ] || continue
        n=$(grep -o 'zf_brand\.js' "$f" 2>/dev/null | wc -l | tr -d ' ')
        # Fast path: one tag, current version, nothing to fix.
        if [ "$n" = 1 ] && grep -qF "$BRANDTAG" "$f" 2>/dev/null; then
            continue
        fi
        brand_normalize "$f" || continue
        n=$(grep -o 'zf_brand\.js' "$f" 2>/dev/null | wc -l | tr -d ' ')
        [ "$n" = 1 ] && say "brand normalized: ${f##*/}"
    done
    brand_unlock
    return 0
}

# The stock About page reads IMEI/IMSI/ICCID through ccc_das and the eSIM
# block through /tmp/esiminfo.  ccc_das is management-only here, so those
# fields are blank while the pSIM owns the slot.  Install a small CGI that
# renders the same template from /tmp/vendor_status.env instead, and add the
# SIM Slot row the stock layout lacks.
install_about() {
    [ -d "$WEBTPL" ] || return 0
    [ -s "$ABOUTTPL" ] || cp -p /rom/usr/shared/web/cgi-bin/html_Airtel_FWA/About.html \
        "$ABOUTTPL" 2>/dev/null || true
    [ -s "$ABOUTTPL" ] || { say "about template missing"; return 1; }

    if ! grep -q 'SYSIN_SIM_SLOT' "$ABOUTTPL" 2>/dev/null; then
        r1='                  <div class="col-lg-4 col-md-4 col-sm-4 col-sm-height25 col-xs-margin-top-10 text-left"> SIM Slot : </div>'
        r2='                  <div class="col-lg-8 col-md-8 col-sm-8 col-sm-height25"> ##SYSIN_SIM_SLOT## </div>'
        r3='                  <div class="clearfix"></div>'
        _at="$ABOUTTPL.zfnew.$$"
        awk -v r1="$r1" -v r2="$r2" -v r3="$r3" '
            { print }
            /##SYSIN_SERIAL_NUMBER##/ && !done { print r1; print r2; print r3; done = 1 }
        ' "$ABOUTTPL" > "$_at" 2>/dev/null \
            && mv -f "$_at" "$ABOUTTPL" 2>/dev/null \
            && say "about slot row added"
        rm -f "$_at" 2>/dev/null
    fi
    # A pSIM must not be labelled as a soldered eSIM profile.
    sed -i 's|>eSIM : </div>|>SIM : </div>|' "$ABOUTTPL" 2>/dev/null || true
    chmod 644 "$ABOUTTPL" 2>/dev/null || true

    if [ -s /data/about.cgi ]; then
        if [ ! -s "$ABOUTREAL" ]; then
            if [ -s "$ABOUTCGI" ] && ! head -c 2 "$ABOUTCGI" 2>/dev/null | grep -q '#!'; then
                cp -p "$ABOUTCGI" "$ABOUTREAL" 2>/dev/null || true
            elif [ -s /rom/usr/shared/web/cgi-bin/About.cgi ]; then
                cp -p /rom/usr/shared/web/cgi-bin/About.cgi "$ABOUTREAL" 2>/dev/null || true
            fi
        fi
        if ! cmp -s /data/about.cgi "$ABOUTCGI" 2>/dev/null; then
            cp -f /data/about.cgi "$ABOUTCGI.zfnew" 2>/dev/null \
                && chmod 755 "$ABOUTCGI.zfnew" 2>/dev/null \
                && mv -f "$ABOUTCGI.zfnew" "$ABOUTCGI" 2>/dev/null \
                && say "about bridge installed"
        else
            chmod 755 "$ABOUTCGI" 2>/dev/null || true
        fi
    fi
    return 0
}

install_bridge() {
    [ -f "$TPL" ] || { say "template missing: $TPL"; return 1; }
    install_brand
    mkdir -p /data/sim_quarantine 2>/dev/null
    # Keep one byte-for-byte copy of the stock binary so a bad install is
    # always recoverable.  If the overlay was reset, take it from /rom.
    if [ ! -s "$ORIG" ]; then
        if [ -s "$CGI" ] && ! head -c 2 "$CGI" 2>/dev/null | grep -q '#!'; then
            cp -p "$CGI" "$ORIG" 2>/dev/null || true
        elif [ -s /rom/usr/shared/web/cgi-bin/Home_connectionStatus.cgi ]; then
            cp -p /rom/usr/shared/web/cgi-bin/Home_connectionStatus.cgi "$ORIG" 2>/dev/null || true
        fi
    fi
    [ -s /data/vendor_status.cgi ] || { say "wrapper missing: /data/vendor_status.cgi"; return 1; }
    if cmp -s /data/vendor_status.cgi "$CGI" 2>/dev/null; then
        chmod 755 "$CGI" 2>/dev/null || true
    else
        cp -f /data/vendor_status.cgi "$CGI.zfnew" 2>/dev/null || return 1
        chmod 755 "$CGI.zfnew" 2>/dev/null || return 1
        mv -f "$CGI.zfnew" "$CGI" 2>/dev/null || return 1
        chmod 644 "$TPL" 2>/dev/null || true
        say "status bridge installed"
    fi
    # Small helper CGI for the ACS page.  It only queues a request in /tmp;
    # this root refresh applies it and keeps ACS_ENABLED=0 while TR-069 stays
    # blocked at the firewall + DNS sinkhole layer (zf_acs_block.sh).
    if [ -s /data/zf_acs.cgi ]; then
        if ! cmp -s /data/zf_acs.cgi "$ACSCGI" 2>/dev/null; then
            cp -f /data/zf_acs.cgi "$ACSCGI.zfnew" 2>/dev/null \
                && chmod 755 "$ACSCGI.zfnew" 2>/dev/null \
                && mv -f "$ACSCGI.zfnew" "$ACSCGI" 2>/dev/null \
                && say "acs helper installed"
        fi
    fi
    if [ ! -s "$ACSCONF" ]; then
        {
            printf "ACS_ENABLED='0'\n"
            printf "ACS_URL='http://testacs.airtelbroadband.in:8103'\n"
            printf "ACS_USER='airtelacs'\n"
            printf "ACS_PASS=''\n"
            printf "ACS_CONN_PATH=''\n"
            printf "ACS_CONN_PORT='7547'\n"
            printf "ACS_CONN_USER='admin'\n"
            printf "ACS_CONN_PASS=''\n"
            printf "ACS_INFORM='86400'\n"
        } > "$ACSCONF.zfnew" 2>/dev/null \
            && chmod 600 "$ACSCONF.zfnew" 2>/dev/null \
            && mv -f "$ACSCONF.zfnew" "$ACSCONF" 2>/dev/null
    fi
    publish_acs
    # Install/refresh the interactive read gate and the encrypted work vault
    # front-end.  ensure never needs the PIN: it only writes the guard files.
    if [ -x /data/zf_security.sh ]; then
        /data/zf_security.sh ensure >/dev/null 2>&1 || true
    fi
    if [ ! -s "$CELLTXT" ] && [ -d "$BRANDDIR" ]; then
        printf 'UPDATED=0\n4G_CELL=N/A\n' > "$CELLTXT.zfnew" 2>/dev/null \
            && chmod 644 "$CELLTXT.zfnew" 2>/dev/null \
            && mv -f "$CELLTXT.zfnew" "$CELLTXT" 2>/dev/null
    fi
    install_about
    return 0
}

# Read one AT+ECELL response and publish the serving/neighbour cells in the
# same comma-list format the stock Connect to Cells page already parses.
# +ECELL fields (MTK RIL RmcNetworkHandler): <num>,[<act>,<cid>,<tac>,<mcc>,
# <mnc>,<pci>,<sig1>,<sig2>,<rsrp_qdbm>,<rsrq_qdbm>,<ta>,<sinr>,<cqi>,
# <bsic>,<arfcn>],...   act 7 = LTE, act 11 = NR.
write_cells() {
    CELL_RAW=$(runb 12 mipc_wan_cli --at_cmd 'AT+ECELL' 2>/dev/null)
    ECSQ_RAW=$(runb 12 mipc_wan_cli --at_cmd 'AT+ECSQ' 2>/dev/null)
    ECSQ_LINE=$(printf '%s\n' "$ECSQ_RAW" | sed -n 's/^[[:space:]]*+ECSQ:[[:space:]]*//p' | head -n1)
    ECSQ_BAND=$(printf '%s' "$ECSQ_LINE" | awk -F, '{gsub(/[^0-9]/,"",$10); print $10}')
    ECSQ_RSRP_Q=$(printf '%s' "$ECSQ_LINE" | awk -F, '{gsub(/[^0-9-]/,"",$7); print $7}')
    ECSQ_RSRQ_Q=$(printf '%s' "$ECSQ_LINE" | awk -F, '{gsub(/[^0-9-]/,"",$6); print $6}')
    ECSQ_SINR=$(printf '%s' "$ECSQ_LINE" | awk -F, '{gsub(/[^0-9-]/,"",$9); print $9}')
    [ -n "$NET" ] || NET="-"
    _tmp="$CELLTXT.zfnew.$$"
    printf '%s\n' "$CELL_RAW" \
        | sed -n 's/^[[:space:]]*+ECELL:[[:space:]]*//p' \
        | head -n1 \
        | awk -v net="$NET" -v eb="$ECSQ_BAND" -v er="$ECSQ_RSRP_Q" \
              -v eq="$ECSQ_RSRQ_Q" -v es="$ECSQ_SINR" \
              -v now="$(date +%s)" -v out="$_tmp" '
        function unq(s) { gsub(/^"|"$/, "", s); return s }
        function band_of(e, x) {
            x = e + 0
            if (e == "" || e == "-") return "-"
            if (x >= 0     && x <= 599)   return "B1"
            if (x >= 600   && x <= 1199)  return "B2"
            if (x >= 1200  && x <= 1949)  return "B3"
            if (x >= 1950  && x <= 2399)  return "B4"
            if (x >= 2400  && x <= 2649)  return "B5"
            if (x >= 2750  && x <= 3449)  return "B7"
            if (x >= 3450  && x <= 3799)  return "B8"
            if (x >= 6150  && x <= 6449)  return "B20"
            if (x >= 9210  && x <= 9659)  return "B28"
            if (x >= 36200 && x <= 36349) return "B34"
            if (x >= 36350 && x <= 36949) return "B38"
            if (x >= 36950 && x <= 37549) return "B39"
            if (x >= 38650 && x <= 39649) return "B40"
            if (x >= 39650 && x <= 41589) return "B41"
            return "-"
        }
        function nr_band(e, x) {
            x = e + 0
            if (e == "" || e == "-") return "-"
            if (x >= 151600 && x <= 160600) return "n28"
            if (x >= 422000 && x <= 434000) return "n1"
            if (x >= 499200 && x <= 537999) return "n41"
            if (x >= 620000 && x <= 653333) return "n78"
            return "-"
        }
        function sig_of(r) {
            if (r == "" || r == "-") return "-"
            if (r >= -80) return "Excellent"
            if (r >= -90) return "Good"
            if (r >= -100) return "Fair"
            return "Poor"
        }
        {
            n = split($0, f, ",")
            idx = 2
            n4 = 0; n5 = 0
            cid4 = ""
            pcil = ""; bandl = ""; bwl = ""; earfl = ""
            rsrpl = ""; rsrql = ""; sinrl = ""; sigl = ""
            pci5l = ""; band5l = ""; earf5l = ""; rsrp5l = ""
            rsrq5l = ""; sinr5l = ""; sig5l = ""; cid5 = ""
            for (c = 1; c <= n && idx <= n; c++) {
                act = f[idx] + 0; idx++
                if (act == 0 || act == 2 || act == 7) {
                    cid = unq(f[idx++]); tac = unq(f[idx++])
                    mcc = unq(f[idx++]); mnc = unq(f[idx++])
                    pci = unq(f[idx++])
                    s1 = f[idx++]; s2 = f[idx++]
                    rq = f[idx++]; qq = f[idx++]; ta = f[idx++]
                    sn = f[idx++]; cq = f[idx++]; bs = f[idx++]; arf = f[idx++]
                    if (act == 7) {
                        r = (rq == "" ? "" : int(rq / 4))
                        q = (qq == "" ? "" : int(qq / 4))
                        s = sn
                        b = band_of(arf)
                        if (c == 1 && eb != "" && eb != "0") b = "B" eb
                        if (c == 1 && r == "" && er != "") r = int(er / 4)
                        if (c == 1 && q == "" && eq != "") q = int(eq / 4)
                        if (c == 1 && s == "" && es != "") s = int(es / 4)
                        if (cid != "" && cid !~ /^0*[Ff]+$/) cid4 = cid
                        pcil  = sprintf("%s%s%s", pcil,  (pcil  == "" ? "" : ","), (pci == "" ? "-" : pci))
                        bandl = sprintf("%s%s%s", bandl, (bandl == "" ? "" : ","), b)
                        bwl   = sprintf("%s%s%s", bwl,   (bwl   == "" ? "" : ","), "-")
                        earfl = sprintf("%s%s%s", earfl, (earfl == "" ? "" : ","), (arf == "" ? "-" : arf))
                        rsrpl = sprintf("%s%s%s", rsrpl, (rsrpl == "" ? "" : ","), (r == "" ? "-" : r))
                        rsrql = sprintf("%s%s%s", rsrql, (rsrql == "" ? "" : ","), (q == "" ? "-" : q))
                        sinrl = sprintf("%s%s%s", sinrl, (sinrl == "" ? "" : ","), (s == "" ? "-" : s))
                        sigl  = sprintf("%s%s%s", sigl,  (sigl  == "" ? "" : ","), sig_of(r))
                        n4++
                    }
                } else if (act == 11) {
                    cid = unq(f[idx++]); tac = unq(f[idx++])
                    mcc = unq(f[idx++]); mnc = unq(f[idx++])
                    pci = unq(f[idx++])
                    r5 = f[idx++]; q5 = f[idx++]; cr5 = f[idx++]; cq5 = f[idx++]
                    ta5 = f[idx++]; s5 = f[idx++]; cs5 = f[idx++]; bs5 = f[idx++]; arf = f[idx++]
                    if (r5 != "" && (r5 + 0 > 200 || r5 + 0 < -200)) r5 = int(r5 / 4)
                    if (q5 != "" && (q5 + 0 > 100 || q5 + 0 < -100)) q5 = int(q5 / 4)
                    if (cid != "") cid5 = sprintf("%X", cid + 0)
                    pci5l  = sprintf("%s%s%s", pci5l,  (pci5l  == "" ? "" : ","), (pci == "" ? "-" : pci))
                    band5l = sprintf("%s%s%s", band5l, (band5l == "" ? "" : ","), nr_band(arf))
                    earf5l = sprintf("%s%s%s", earf5l, (earf5l == "" ? "" : ","), (arf == "" ? "-" : arf))
                    rsrp5l = sprintf("%s%s%s", rsrp5l, (rsrp5l == "" ? "" : ","), (r5 == "" ? "-" : r5))
                    rsrq5l = sprintf("%s%s%s", rsrq5l, (rsrq5l == "" ? "" : ","), (q5 == "" ? "-" : q5))
                    sinr5l = sprintf("%s%s%s", sinr5l, (sinr5l == "" ? "" : ","), (s5 == "" ? "-" : s5))
                    sig5l  = sprintf("%s%s%s", sig5l,  (sig5l  == "" ? "" : ","), sig_of(r5))
                    n5++
                } else if (act == 256) {
                    idx += 11
                } else {
                    break
                }
            }
            print "UPDATED=" now > out
            if (n4 > 0) {
                print "4G_CELL=PCell" > out
                print "4G_NETWORK=" net > out
                print "4G_DCI_NCI=" (cid4 == "" ? "-" : cid4) > out
                print "4G_PCI=" pcil > out
                print "4G_BAND=" bandl > out
                print "4G_BANDWIDTH=" bwl > out
                print "4G_EARFCN=" earfl > out
                print "4G_RSRP=" rsrpl > out
                print "4G_RSRQ=" rsrql > out
                print "4G_SINR=" sinrl > out
                print "4G_SIGNAL=" sigl > out
            } else if (er != "" || eb != "") {
                r = (er == "" ? "-" : int(er / 4))
                q = (eq == "" ? "-" : int(eq / 4))
                s = (es == "" ? "-" : int(es / 4))
                print "4G_CELL=PCell" > out
                print "4G_NETWORK=" net > out
                print "4G_DCI_NCI=-" > out
                print "4G_PCI=-" > out
                print "4G_BAND=" (eb == "" || eb == "0" ? "-" : "B" eb) > out
                print "4G_BANDWIDTH=-" > out
                print "4G_EARFCN=-" > out
                print "4G_RSRP=" r > out
                print "4G_RSRQ=" q > out
                print "4G_SINR=" s > out
                print "4G_SIGNAL=" sig_of(r) > out
            } else {
                print "4G_CELL=N/A" > out
                print "4G_NETWORK=N/A" > out
                print "4G_DCI_NCI=N/A" > out
                print "4G_PCI=N/A" > out
                print "4G_BAND=N/A" > out
                print "4G_BANDWIDTH=N/A" > out
                print "4G_EARFCN=N/A" > out
                print "4G_RSRP=--" > out
                print "4G_RSRQ=--" > out
                print "4G_SINR=--" > out
                print "4G_SIGNAL=N/A" > out
            }
            if (n5 > 0) {
                print "5G_CELL=PCell" > out
                print "5G_NETWORK=" net > out
                print "5G_DCI_NCI=" (cid5 == "" ? "-" : cid5) > out
                print "5G_PCI=" pci5l > out
                print "5G_BAND=" band5l > out
                print "5G_BANDWIDTH=-" > out
                print "5G_EARFCN=" earf5l > out
                print "5G_RSRP=" rsrp5l > out
                print "5G_RSRQ=" rsrq5l > out
                print "5G_SINR=" sinr5l > out
                print "5G_SIGNAL=" sig5l > out
            } else {
                print "5G_CELL=" > out
                print "5G_NETWORK=" > out
                print "5G_DCI_NCI=" > out
                print "5G_PCI=" > out
                print "5G_BAND=" > out
                print "5G_BANDWIDTH=" > out
                print "5G_EARFCN=" > out
                print "5G_RSRP=" > out
                print "5G_RSRQ=" > out
                print "5G_SINR=" > out
                print "5G_SIGNAL=" > out
            }
            close(out)
        }
    ' 2>/tmp/zf_cells.err
    if [ -s /tmp/zf_cells.err ]; then
        say "cell parser: $(tr '\n' ' ' </tmp/zf_cells.err | cut -c1-180)"
    fi
    if [ -s "$_tmp" ]; then
        chmod 644 "$_tmp" 2>/dev/null && mv -f "$_tmp" "$CELLTXT" 2>/dev/null
    else
        rm -f "$_tmp" 2>/dev/null
    fi
}

safe_val() { printf '%s' "$1" | tr -d "'\r\n" | sed 's/[\\$`"]//g' | cut -c1-256; }

# Identity strings are rendered inside single-quoted shell assignments and
# then into HTML; keep only characters that are safe in both.
sim_val() {
    printf '%s' "$1" | tr -d "'\r\n" | tr -d '&|<>' | cut -c1-128
}

urldecode() {
    _v=$(printf '%s' "$1" | sed 's/+/ /g')
    printf '%b' "$(printf '%s' "$_v" | sed 's/%\([0-9A-Fa-f][0-9A-Fa-f]\)/\\x\1/g')"
}

publish_acs() {
    ACS_ENABLED=0
    ACS_URL='http://testacs.airtelbroadband.in:8103'
    ACS_USER='airtelacs'
    ACS_PASS=''
    ACS_CONN_PATH=''
    ACS_CONN_PORT='7547'
    ACS_CONN_USER='admin'
    ACS_CONN_PASS=''
    ACS_INFORM='86400'
    if [ -s "$ACSCONF" ]; then
        _g(){ sed -n "s/^$1='\(.*\)'$/\1/p" "$ACSCONF" 2>/dev/null | head -n1; }
        ACS_URL=$(_g ACS_URL); [ -n "$ACS_URL" ] || ACS_URL='http://testacs.airtelbroadband.in:8103'
        ACS_USER=$(_g ACS_USER)
        ACS_PASS=$(_g ACS_PASS)
        ACS_CONN_PATH=$(_g ACS_CONN_PATH)
        ACS_CONN_PORT=$(_g ACS_CONN_PORT); [ -n "$ACS_CONN_PORT" ] || ACS_CONN_PORT=7547
        ACS_CONN_USER=$(_g ACS_CONN_USER)
        ACS_CONN_PASS=$(_g ACS_CONN_PASS)
        ACS_INFORM=$(_g ACS_INFORM); [ -n "$ACS_INFORM" ] || ACS_INFORM=86400
    fi
    [ -d "$BRANDDIR" ] || return 0
    _tmp="$ACSPUB.zfnew.$$"
    {
        printf 'ACS_ENABLED=0\n'
        printf 'ACS_URL=%s\n' "$ACS_URL"
        printf 'ACS_USER=%s\n' "$ACS_USER"
        printf 'ACS_CONN_PATH=%s\n' "$ACS_CONN_PATH"
        printf 'ACS_CONN_PORT=%s\n' "$ACS_CONN_PORT"
        printf 'ACS_CONN_USER=%s\n' "$ACS_CONN_USER"
        printf 'ACS_INFORM=%s\n' "$ACS_INFORM"
        printf 'ACS_PASS_SET=%s\n' "$([ -n "$ACS_PASS" ] && echo 1 || echo 0)"
    } > "$_tmp" 2>/dev/null \
        && chmod 644 "$_tmp" 2>/dev/null \
        && mv -f "$_tmp" "$ACSPUB" 2>/dev/null
}

apply_acs_request() {
    [ -s /tmp/zf_acs_req ] || return 0
    _body=$(cat /tmp/zf_acs_req 2>/dev/null)
    rm -f /tmp/zf_acs_req 2>/dev/null
    [ -n "$_body" ] || return 0
    printf '%s\n' "$_body" | tr '&' '\n' > /tmp/zf_acs_req.lines 2>/dev/null
    _g(){ sed -n "s/^$1='\(.*\)'$/\1/p" "$ACSCONF" 2>/dev/null | head -n1; }
    ACS_URL=$(_g ACS_URL); [ -n "$ACS_URL" ] || ACS_URL='http://testacs.airtelbroadband.in:8103'
    ACS_USER=$(_g ACS_USER)
    ACS_PASS=$(_g ACS_PASS)
    ACS_CONN_PATH=$(_g ACS_CONN_PATH)
    ACS_CONN_PORT=$(_g ACS_CONN_PORT); [ -n "$ACS_CONN_PORT" ] || ACS_CONN_PORT=7547
    ACS_CONN_USER=$(_g ACS_CONN_USER)
    ACS_CONN_PASS=$(_g ACS_CONN_PASS)
    ACS_INFORM=$(_g ACS_INFORM); [ -n "$ACS_INFORM" ] || ACS_INFORM=86400
    while IFS='=' read -r _k _v; do
        [ -n "$_k" ] || continue
        _v=$(urldecode "$_v")
        case "$_k" in
            acs_url)   [ -n "$_v" ] && ACS_URL=$(safe_val "$_v") ;;
            acs_user)  ACS_USER=$(safe_val "$_v") ;;
            acs_pass)  [ -n "$_v" ] && ACS_PASS=$(safe_val "$_v") ;;
            conn_path) ACS_CONN_PATH=$(safe_val "$_v") ;;
            conn_port) ACS_CONN_PORT=$(safe_val "$_v") ;;
            conn_user) ACS_CONN_USER=$(safe_val "$_v") ;;
            conn_pass) [ -n "$_v" ] && ACS_CONN_PASS=$(safe_val "$_v") ;;
            inform)    ACS_INFORM=$(safe_val "$_v") ;;
        esac
    done < /tmp/zf_acs_req.lines
    rm -f /tmp/zf_acs_req.lines 2>/dev/null
    {
        printf "ACS_ENABLED='0'\n"
        printf "ACS_URL='%s'\n" "$ACS_URL"
        printf "ACS_USER='%s'\n" "$ACS_USER"
        printf "ACS_PASS='%s'\n" "$ACS_PASS"
        printf "ACS_CONN_PATH='%s'\n" "$ACS_CONN_PATH"
        printf "ACS_CONN_PORT='%s'\n" "$ACS_CONN_PORT"
        printf "ACS_CONN_USER='%s'\n" "$ACS_CONN_USER"
        printf "ACS_CONN_PASS='%s'\n" "$ACS_CONN_PASS"
        printf "ACS_INFORM='%s'\n" "$ACS_INFORM"
    } > "$ACSCONF.zfnew" 2>/dev/null \
        && chmod 600 "$ACSCONF.zfnew" 2>/dev/null \
        && mv -f "$ACSCONF.zfnew" "$ACSCONF" 2>/dev/null
    # The client unit must never talk to an ACS, even if the UI is edited.
    # Keep cm/ztr69/hachi executable & alive; block TR-069 at firewall + DNS.
    [ -x /data/zf_acs_block.sh ] && /data/zf_acs_block.sh >/dev/null 2>&1 || true
    say "acs settings saved (service disabled)"
    publish_acs
}

refresh_status() {
    MODE=$(cat /data/sim_mode 2>/dev/null | tr -d ' \r\n')
    [ -n "$MODE" ] || MODE=esim
    NOW=$(date +%s)
    IMSI=$(cat /tmp/last_imsi 2>/dev/null | tr -d ' \r\n')
    [ -n "$IMSI" ] || IMSI=$(runb 6 mipc_wan_cli --at_cmd 'AT+CIMI' 2>/dev/null \
                             | grep -oE '[0-9]{14,15}' | head -n1)

    MCC=""; MNC=""
    if [ -n "$IMSI" ]; then
        MCC=$(echo "$IMSI" | cut -c1-3)
        if [ "$MCC" = "405" ]; then
            MNC=$(echo "$IMSI" | cut -c4-6)
        else
            MNC=$(echo "$IMSI" | cut -c4-5)
        fi
    fi
    PLMN="-"
    [ -n "$MNC" ] && PLMN="$MCC-$MNC"

    # Registered network name: +COPS in text mode, numeric format restored
    # immediately so the rest of the stack sees the stock value.
    COPS_NAME=""
    runb 8 mipc_wan_cli --at_cmd 'AT+COPS=3,0' >/dev/null 2>&1
    COPS_RAW=$(runb 8 mipc_wan_cli --at_cmd 'AT+COPS?' 2>/dev/null)
    runb 8 mipc_wan_cli --at_cmd 'AT+COPS=3,2' >/dev/null 2>&1
    COPS_NAME=$(echo "$COPS_RAW" | sed -n 's/.*+COPS:[^"]*"\([^"]*\)".*/\1/p' | head -n1)
    NET=$(net_from_name "$COPS_NAME")
    [ -n "$NET" ] || NET=$(net_from_plmn "$MCC$MNC")
    [ -n "$NET" ] || NET="-"
    TECH=$(tech_for "$NET")

    # ---- Live identity for the About page ---------------------------------
    # board_access reads the NV identity block directly (serial, IMEI, MAC,
    # firmware); no ccc_das/RDM object is involved, and both are disabled on
    # this unit.  ICCID/IMSI follow the slot that currently owns the radio.
    IDENT=$(runb 8 /usr/bin/board_access 2>/dev/null)
    ival(){ echo "$IDENT" | sed -n "s/^[[:space:]]*$1[[:space:]]*:[[:space:]]*//p" | head -n1 | tr -d '\r'; }
    DEV_SN=$(ival 'Serial Number')
    DEV_IMEI=$(ival 'IMEI')
    DEV_MODEL=$(ival 'Product Model')
    DEV_FW=$(ival 'Firmware Version')
    DEV_MAC=$(ival 'First MAC Address')
    [ -n "$DEV_SN" ] || DEV_SN=-
    [ -n "$DEV_IMEI" ] || DEV_IMEI=-
    [ -n "$DEV_MODEL" ] || DEV_MODEL=-
    [ -n "$DEV_FW" ] || DEV_FW=-
    MACFMT=$(echo "$DEV_MAC" | sed 's/../&:/g; s/:$//' | tr 'a-f' 'A-F')
    [ -n "$MACFMT" ] || MACFMT=-
    bval(){ sed -n "s/^[[:space:]]*$1:[[:space:]]*\"\([^\"]*\)\".*/\1/p" /etc/banner 2>/dev/null | head -n1; }
    HW_VER=$(bval ProductExt)
    [ -n "$HW_VER" ] || HW_VER=-
    ICCID=$(runb 6 mipc_wan_cli --at_cmd 'AT+CCID' 2>/dev/null \
            | grep -oE '[0-9]{18,20}' | head -n1)
    [ -n "$ICCID" ] || ICCID=-
    SIM_EID=$(sed -n 's/^[[:space:]]*EID[[:space:]]*:[[:space:]]*//p' /tmp/esiminfo 2>/dev/null | head -n1)
    MSISDN=$(sed -n 's/^[[:space:]]*MSISDN[[:space:]]*:[[:space:]]*//p' /tmp/esiminfo 2>/dev/null | head -n1)
    [ -n "$MSISDN" ] || MSISDN=-
    SIM_STATUS='Not detected'
    [ -n "$IMSI" ] && SIM_STATUS='Active'
    if [ "$MODE" = "psim" ]; then
        SIM_TYPE='Physical SIM'
        SIM_SLOT='SIM 1 (physical)'
        SIM_NAME="$NET (pSIM)"
        [ "$NET" = "-" ] && SIM_NAME='pSIM'
        CUR_APN=$(head -n1 /data/custom_apn 2>/dev/null | tr -d ' \r\n')
        if [ -z "$CUR_APN" ]; then
            # Live PDP APN, then the active carrier's APN (never a blind Jio
            # default: a BSNL/Vi/Airtel pSIM must show its own APN).
            CUR_APN=$(runb 6 mipc_wan_cli --data_call_get 2>/dev/null \
                      | sed -n 's/.*"APN"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' | head -n1)
        fi
        [ -n "$CUR_APN" ] || CUR_APN=$(apn_for_carrier "$NET")
        SIM_EID='-'
    else
        SIM_TYPE='eSIM'
        SIM_SLOT='eSIM (soldered)'
        SIM_NAME='Airtel (eSIM)'
        CUR_APN=airtelfwamdu.com
        [ -n "$SIM_EID" ] || SIM_EID='-'
    fi

    # Live serving cell + neighbours for the Connect to Cells page.
    write_cells
    # Apply an ACS save queued by zf_acs.cgi, then publish the safe view.
    apply_acs_request
    publish_acs

    # Publish for zf_brand.js (header wordmark / subtitle).
    if [ -d "$BRANDDIR" ]; then
        BRAND="$NET"
        [ "$BRAND" = "-" ] && BRAND="Mobile"
        CUR=""
        [ -f "$BRANDTXT" ] && CUR=$(head -n1 "$BRANDTXT" 2>/dev/null)
        if [ "$CUR" != "$BRAND" ]; then
            printf '%s\n' "$BRAND" > "$BRANDTXT.zfnew" 2>/dev/null \
                && chmod 644 "$BRANDTXT.zfnew" 2>/dev/null \
                && mv -f "$BRANDTXT.zfnew" "$BRANDTXT" 2>/dev/null \
                && say "operator: $BRAND"
        fi
    fi

    V4=""; MASK="-"; GW="-"; D1="-"; D2="-"; V6="-"; IFACE=""
    if [ "$MODE" = "psim" ]; then
        # The last successful pSIM data call is logged as one JSON object.
        ACT=$(grep 'act\[0\]=' /tmp/net_up.log 2>/dev/null | tail -n1)
        jval(){ echo "$ACT" | sed -n "s/.*\"$1\": \"\([^\"]*\)\".*/\1/p" | head -n1; }
        # net_up also logs the applied values ("v4=... gw=... dev=..."); that
        # line is newer than the act[] JSON when a call was already up.
        VLINE=$(grep -E 'v4=[0-9.]+ gw=[0-9.]+ dev=' /tmp/net_up.log 2>/dev/null | tail -n1)
        IFACE=$(echo "$VLINE" | sed -n 's/.*dev=\([^ ]*\).*/\1/p' | head -n1)
        [ -n "$IFACE" ] || IFACE=$(jval ifname)
        [ -n "$IFACE" ] || IFACE=ccmni1
        V4=$(echo "$VLINE" | sed -n 's/.*v4=\([0-9.]*\).*/\1/p' | head -n1)
        [ -n "$V4" ] || V4=$(jval v4_addr)
        GW=$(echo "$VLINE" | sed -n 's/.*gw=\([0-9.]*\).*/\1/p' | head -n1)
        [ -n "$GW" ] || GW=$(jval v4_gw)
        D1=$(jval v4_dns1)
        D2=$(jval v4_dns2)
        [ -n "$V4" ] || V4=$(ip -4 -o addr show dev "$IFACE" 2>/dev/null \
                            | sed -n 's/.*inet \([0-9.]*\)\/.*/\1/p' | head -n1)
        PFX=$(ip -4 -o addr show dev "$IFACE" 2>/dev/null \
              | sed -n 's/.*inet [0-9.]*\/\([0-9][0-9]*\).*/\1/p' | head -n1)
        [ -n "$PFX" ] && MASK=$(mask_of "$PFX")
        [ -n "$D1" ] || D1=49.45.0.1
        [ -n "$D2" ] || D2="-"
        CONNECTED=0
        [ -n "$V4" ] && CONNECTED=1
        # IPv6-only Jio calls use 464XLAT; that default route is data too.
        ip route show default 2>/dev/null | grep -q '464-clatd' && CONNECTED=1
    else
        APN=$(runb 8 cmctl get apnInfo 1 2>/dev/null)
        _capn=$(echo "$APN" | sed -n 's/^[[:space:]]*apn[[:space:]]*:[[:space:]]*//p' | head -n1 | tr -d ' \r')
        [ -n "$_capn" ] && CUR_APN=$_capn
        aval(){ echo "$APN" | sed -n "s/^[[:space:]]*$1[[:space:]]*:[[:space:]]*//p" | head -n1 | tr -d '\r'; }
        IFACE=$(aval ifName)
        [ -n "$IFACE" ] || IFACE=ccmni2
        V4=$(aval 'IPv4\.addr')
        MASK=$(aval 'IPv4\.mask')
        GW=$(aval 'IPv4\.gateway')
        D1=$(aval 'IPv4\.dns1')
        D2=$(aval 'IPv4\.dns2')
        [ -n "$MASK" ] || MASK="-"
        [ -n "$GW" ] || GW="-"
        [ -n "$D1" ] || D1="-"
        [ -n "$D2" ] || D2="-"
        CONNECTED=0
        echo "$APN" | grep -q 'apnConnStatus[[:space:]]*:[[:space:]]*1' && CONNECTED=1
        [ -n "$V4" ] || CONNECTED=0
    fi

    V6=$(ip -6 -o addr show dev "$IFACE" scope global 2>/dev/null \
         | sed -n 's/.*inet6 \([0-9a-fA-F:]*\)\/.*/\1/p' | head -n1)
    [ -n "$V6" ] || V6="-"

    if [ "$CONNECTED" = "1" ]; then
        [ -s "$START" ] || echo "$NOW" > "$START" 2>/dev/null
        ST=$(cat "$START" 2>/dev/null)
        [ -n "$ST" ] || ST=$NOW
        [ "$ST" -le "$NOW" ] 2>/dev/null || ST=$NOW
        CONN_TIME=$(time_of $((NOW - ST)))
        STATUS="Connected"
        SERVICE="Connected"
    else
        rm -f "$START" 2>/dev/null
        CONN_TIME=$(time_of 0)
        STATUS="Disconnected"
        SERVICE="Disconnected"
    fi

    {
        printf "MODE='%s'\n" "$MODE"
        printf "IFACE='%s'\n" "$IFACE"
        printf "SYSIN_Status='%s'\n" "$STATUS"
        printf "SYSIN_Connected_Network='%s'\n" "$NET"
        printf "SYSIN_PLMN='%s'\n" "$PLMN"
        printf "SYSIN_Connection_Time='%s'\n" "$CONN_TIME"
        printf "SYSIN_Service_Status='%s'\n" "$SERVICE"
        printf "SYSIN_Service_WAN_IPv4_Address='%s'\n" "${V4:--}"
        printf "SYSIN_Service_Gateway='%s'\n" "${GW:--}"
        printf "SYSIN_Service_Subnet_Mask='%s'\n" "${MASK:--}"
        printf "SYSIN_Service_DNS_Server='%s'\n" "${D1:--}"
        printf "SYSIN_Service_DNS_Server_2='%s'\n" "${D2:--}"
        printf "SYSIN_Service_IPv6_Addres='%s'\n" "$V6"
        printf "SYSIN_Service_IPv6_Server='-'\n"
        printf "SYSIN_Service_IPv6_Server_2='-'\n"
        printf "SYSIN_LAN_IPADDR='192.168.0.1'\n"
        printf "ACCESS_TECH='%s'\n" "$TECH"
        printf "SignalStrength_Enable='block'\n"
        printf "SYSIN_MODEL_NAME='%s'\n" "$(sim_val "$DEV_MODEL")"
        printf "SYSIN_SERIAL_NUMBER='%s'\n" "$(sim_val "$DEV_SN")"
        printf "SYSIN_IMEI='%s'\n" "$(sim_val "$DEV_IMEI")"
        printf "SYSIN_IMSI='%s'\n" "$(sim_val "$IMSI")"
        printf "SYSIN_ICCID='%s'\n" "$(sim_val "$ICCID")"
        printf "SYSIN_MSISDN='%s'\n" "$(sim_val "$MSISDN")"
        printf "SYSIN_MACADDRESS='%s'\n" "$(sim_val "$MACFMT")"
        printf "SYSIN_CURRENT_APN='%s'\n" "$(sim_val "$CUR_APN")"
        printf "SYSIN_SOFTWARE_VERSION='%s'\n" "$(sim_val "$DEV_FW")"
        printf "SYSIN_HARDWARE_VERSION='%s'\n" "$(sim_val "$HW_VER")"
        printf "SYSIN_ETHERNET_DRIVER_VERSION='1.2.1_Generic'\n"
        printf "SYSIN_SIM_SLOT='%s'\n" "$(sim_val "$SIM_SLOT")"
        printf "SYSIN_INFOeSIM_Name='%s'\n" "$(sim_val "$SIM_NAME")"
        printf "SYSIN_INFOeSIM_Type='%s'\n" "$(sim_val "$SIM_TYPE")"
        printf "SYSIN_INFOeSIM_Status='%s'\n" "$(sim_val "$SIM_STATUS")"
        printf "SYSIN_INFOeSIM_EID='%s'\n" "$(sim_val "$SIM_EID")"
        printf "SYSIN_INFOeSIM_IMSI='%s'\n" "$(sim_val "$IMSI")"
        printf "SYSIN_INFOeSIM_ICCID='%s'\n" "$(sim_val "$ICCID")"
        printf "SYSIN_INFOeSIM_MISIDN='%s'\n" "$(sim_val "$MSISDN")"
        printf "UPDATED='%s'\n" "$NOW"
    } > "$ENVF.tmp" 2>/dev/null && mv -f "$ENVF.tmp" "$ENVF" 2>/dev/null
    chmod 644 "$ENVF" 2>/dev/null || true
}

case "$1" in
    install) install_bridge ;;
    refresh) refresh_status ;;
    *) echo "usage: $0 install|refresh" >&2; exit 2 ;;
esac
