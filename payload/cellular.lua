module("luci.controller.admin.cellular", package.seeall)

local http = require "luci.http"
local sys  = require "luci.sys"
local fs   = require "nixio.fs"

local DEFAULT_UMTS = "00000091"
local DEFAULT_LTE  = "0000000500000080"
local DEFAULT_NR   = "000000050000008000002000"
local DEFAULT_MASK = ',"00000091","0000000500000080","000000050000008000002000"'

local function trim(s)
    return (s or ""):gsub("^%s+", ""):gsub("%s+$", "")
end

local function sh_q(s)
    return "'" .. tostring(s or ""):gsub("'", "'\\''") .. "'"
end

-- Run a command with a hard timeout (BusyBox has no timeout(1)).  Every
-- caller builds cmd from fixed literals plus sh_q()-quoted values.
local _rb_seq = 0
local function run_bounded(secs, cmd)
    secs = tonumber(secs) or 8
    if secs < 1 then secs = 1 end
    _rb_seq = _rb_seq + 1
    local tmp = string.format("/tmp/zf_ctl.%d.%d.%d", os.time(), _rb_seq,
                              math.random(100000, 999999))
    local script =
        "{ " .. cmd .. "; } >" .. sh_q(tmp) .. " 2>&1 </dev/null & " ..
        "_zfp=$!; _zfi=0; " ..
        "while [ $_zfi -lt " .. string.format("%d", math.floor(secs)) .. " ] && " ..
        "kill -0 $_zfp 2>/dev/null; do sleep 1; _zfi=$((_zfi+1)); done; " ..
        "if kill -0 $_zfp 2>/dev/null; then kill -9 $_zfp 2>/dev/null; " ..
        "echo ZF_TIMEOUT; fi; " ..
        "wait $_zfp 2>/dev/null; " ..
        "cat " .. sh_q(tmp) .. " 2>/dev/null; rm -f " .. sh_q(tmp)
    local out = sys.exec(script) or ""
    return trim(out:gsub("\r", ""))
end

local function at_cmd(cmd)
    return run_bounded(8, "mipc_wan_cli --at_cmd " .. sh_q(cmd))
end

-- Run several read-only shell commands in ONE bounded invocation.  BusyBox
-- sleep only takes whole seconds, so every run_bounded() call costs at least
-- ~1s while polling; batching keeps the status API fast instead of ~1s per
-- AT probe.  Output is split on @@ZF@@<key>@@ marker lines.  A command that
-- fails or is cut off by the overall timeout simply yields an empty result.
local function run_batch(secs, items)
    local parts = {}
    for _, it in ipairs(items) do
        -- leading bare echo terminates any previous output lacking a newline
        parts[#parts + 1] = "echo; echo '@@ZF@@" .. it[1] .. "@@'"
        parts[#parts + 1] = "{ " .. it[2] .. "; } 2>&1"
    end
    local out = run_bounded(secs, table.concat(parts, "; "))
    local res = {}
    local key, buf
    local function flush()
        if key then res[key] = trim(table.concat(buf, "\n")) end
    end
    for line in ((out or "") .. "\n"):gmatch("([^\n]*)\n") do
        local k = line:match("^@@ZF@@([%w_]+)@@%s*$")
        if k then
            flush()
            key = k
            buf = {}
        elseif key then
            buf[#buf + 1] = line
        end
    end
    flush()
    return res
end

local function json_resp(tbl)
    http.prepare_content("application/json; charset=utf-8")
    http.write_json(tbl)
end

local function read_text(path)
    local f = io.open(path, "r")
    if not f then return "" end
    local s = f:read("*a") or ""
    f:close()
    return s
end

local function read_trim(path)
    return trim(read_text(path))
end

local function read_first_line(path)
    return trim(read_text(path):match("([^\r\n]*)") or "")
end

local function last_line(s)
    local last = ""
    for line in (s or ""):gmatch("[^\r\n]+") do last = line end
    return trim(last)
end

local function write_text(path, data)
    local ok, res, err = pcall(fs.writefile, path, data)
    if ok and (res == true or (res == nil and err == nil)) then
        return true
    end
    local f = io.open(path, "w")
    if not f then return false end
    f:write(data)
    f:close()
    return true
end

local function current_sim_mode()
    local m = trim(read_text("/data/sim_mode")):lower()
    if m == "esim" or m == "psim" then return m end
    return ""
end

-- AT+ESIMS? reports the *active* slot, not the physical pSIM.  Only when the
-- pSIM slot (1) is mapped is it a physical-pSIM answer; in eSIM mode use the
-- +ESIMS URC watcher's /tmp/psim_present hint instead of the eSIM's "1".
local function psim_present()
    local b = run_batch(10, {
        { "map",  "mipc_wan_cli --at_cmd " .. sh_q("AT+ESIMMAP?") },
        { "sims", "mipc_wan_cli --at_cmd " .. sh_q("AT+ESIMS?") },
    })
    local slot = (b.map or ""):match("ESIMMAP:%s*([12])")
    if slot == "1" then
        return (b.sims or ""):match("%+ESIMS:%s*([01])") or ""
    elseif slot == "2" then
        local h = trim(read_text("/tmp/psim_present"))
        if h ~= "0" and h ~= "1" then
            h = trim(read_text("/data/psim_present_last"))
        end
        if h == "0" or h == "1" then return h end
        return ""
    end
    return ""
end

local function pid_alive(pid)
    pid = trim(tostring(pid or ""))
    if not pid:match("^%d+$") then return false end
    local rc = os.execute("kill -0 " .. pid .. " >/dev/null 2>&1")
    return rc == 0 or rc == true
end

local function lock_running(pidfile)
    return pid_alive(read_text(pidfile))
end

local function sim_switch_pid()
    return trim(read_text("/tmp/sim_switch.lock/pid"))
end

local function sim_switch_running()
    return lock_running("/tmp/sim_switch.lock/pid")
end

local function net_up_pid()
    return trim(read_text("/tmp/net_up.lock/pid"))
end

local function net_up_running()
    return lock_running("/tmp/net_up.lock/pid")
end

local function vendor_up_pid()
    return trim(read_text("/tmp/vendor_up.lock/pid"))
end

local function vendor_up_running()
    return lock_running("/tmp/vendor_up.lock/pid")
end

local function sim_auto_enabled()
    return trim(read_text("/data/sim_auto")):lower() ~= "off"
end

local function sim_auto_state()
    return trim(read_text("/tmp/sim_auto.state")):gsub("\r", " "):gsub("\n", " ")
end

local function parse_body_params()
    local params = {}
    local body = http.content()
    if body and #body > 0 then
        local ok, jsonc = pcall(require, "luci.jsonc")
        if ok and jsonc then
            local parsed = jsonc.parse(body)
            if type(parsed) == "table" then
                for k, v in pairs(parsed) do
                    params[k] = v
                end
            end
        end
    end
    return params
end

local function get_param(body_params, name)
    local v = http.formvalue(name)
    if v ~= nil and v ~= "" then return v end
    return body_params[name]
end

-- ---------------------------------------------------------------------------
-- 5G Control Center helpers (RAT, APN, diagnostics, lpac eSIM, safe reboot)
-- ---------------------------------------------------------------------------

local RAT_ALLOWED = { [3] = true, [14] = true, [15] = true, [19] = true, [21] = true }
local RAT_CHOICES = {
    { value = 15, label = "Force 5G Only (RAT 15, 5G SA)", short = "Force 5G Only" },
    { value = 19, label = "5G + 4G Auto (RAT 19, 4G/5G)", short = "5G + 4G Auto" },
    { value = 3,  label = "4G LTE Only (RAT 3)", short = "4G LTE Only" },
    { value = 14, label = "4G + 5G NSA (RAT 14)", short = "4G + 5G NSA" },
    { value = 21, label = "3G / 4G / 5G (RAT 21)", short = "3G / 4G / 5G" },
}

local function rat_choices()
    local out = {}
    for _, c in ipairs(RAT_CHOICES) do
        out[#out + 1] = { value = c.value, label = c.label, short = c.short }
    end
    return out
end

local function rat_now()
    local raw = run_bounded(8, "mipc_wan_cli --nw_get_rat")
    local v = tonumber(raw:match("RAT Mode Value:%s*(%d+)")) or nil
    return v, raw
end

local function valid_apn(apn)
    return type(apn) == "string" and #apn >= 1 and #apn <= 64
        and apn:match("^[%w%.%-_]+$") ~= nil
end

local function valid_lpa(code)
    if type(code) ~= "string" then return false end
    if #code < 12 or #code > 255 then return false end
    return code:match("^LPA:1%$[%w%.%-:]+%$[%w%.%-_]+$") ~= nil
end

local function valid_profile_id(id)
    if type(id) ~= "string" then return false end
    if #id < 4 or #id > 64 then return false end
    return id:match("^[%w%.%-_]+$") ~= nil
end

local function find_lpac()
    local p = trim(sys.exec("command -v lpac 2>/dev/null") or "")
    if p:match("^/[%w%._/%-]+$") then return p end
    for _, c in ipairs({"/usr/bin/lpac", "/usr/sbin/lpac",
                        "/usr/local/bin/lpac", "/data/lpac"}) do
        if fs.access(c) then return c end
    end
    return nil
end

local function lpac_run(path, args)
    local parts = { sh_q(path) }
    for _, a in ipairs(args or {}) do
        parts[#parts + 1] = sh_q(a)
    end
    return run_bounded(25, table.concat(parts, " "))
end

local function parse_lpac(out)
    local txt = (out or ""):gsub("\r", "")
    local ok, jsonc = pcall(require, "luci.jsonc")
    if not ok or not jsonc or type(jsonc.parse) ~= "function" then return nil end
    local function good(t)
        if type(t) ~= "table" or t.type ~= "lpa" then return nil end
        if type(t.payload) ~= "table" then return nil end
        return t.payload
    end
    for line in txt:gmatch("[^\n]+") do
        local s = trim(line)
        if s:sub(1, 1) == "{" then
            local ok2, t = pcall(jsonc.parse, s)
            if ok2 then
                local p = good(t)
                if p then return p end
            end
        end
    end
    local ok3, t3 = pcall(jsonc.parse, trim(txt))
    if ok3 then return good(t3) end
    return nil
end

local function normalize_profiles(data)
    local out = {}
    if type(data) ~= "table" then return out end
    for _, p in ipairs(data) do
        if type(p) == "table" then
            local state = tostring(p.state or p.profile_state or "")
            local enabled = p.enabled
            if type(enabled) ~= "boolean" then
                enabled = (state:lower() == "enabled"
                           or tostring(p.profile_state or ""):lower() == "enabled")
            end
            out[#out + 1] = {
                iccid = tostring(p.iccid or p.ICCID or ""),
                aid = tostring(p.aid or p.AID or ""),
                name = tostring(p.name or p.profileName or ""),
                provider = tostring(p.provider or p.providerName or ""),
                state = state,
                enabled = enabled == true,
                class = tostring(p.class or ""),
                raw = p
            }
        elseif type(p) == "string" then
            out[#out + 1] = {
                iccid = "", aid = "", name = p, provider = "",
                state = "", enabled = false, class = "", raw = p
            }
        end
    end
    return out
end

local function esim_identity()
    local raw = read_text("/tmp/esiminfo")
    local res = { eid = "", iccid = "", msisdn = "", imsi = "",
                  raw = raw:sub(1, 1500) }
    for line in raw:gmatch("[^\r\n]+") do
        local k, v = line:match("^%s*([%w_%-]+)%s*:%s*(.-)%s*$")
        if k then
            local key = k:gsub("[^%w]", ""):upper()
            local key_map = { EID = "eid", ICCID = "iccid",
                              MSISDN = "msisdn", IMSI = "imsi" }
            local dst = key_map[key]
            if dst and res[dst] == "" and v ~= "" then res[dst] = v end
        end
    end
    return res
end

local function set_rat(rat)
    rat = tonumber(rat)
    if not rat or not RAT_ALLOWED[rat] then
        return { ok = false, error = "unsupported RAT (allowed: 3, 14, 15, 19, 21)" }
    end
    local before, raw_before = rat_now()
    local changed = false
    local set_out = ""
    if before ~= rat then
        set_out = run_bounded(12, "mipc_wan_cli --nw_set_rat " .. tostring(rat))
        changed = true
    end
    if rat == 19 then
        fs.unlink("/data/custom_rat")
    else
        write_text("/data/custom_rat", tostring(rat) .. "\n")
    end
    local now, raw_now = rat_now()
    local ok = (now == rat)
    local res = {
        ok = ok,
        rat = rat,
        changed = changed,
        rat_before = before or 0,
        rat_now = now or 0,
        rat_result = set_out,
        rat_desc = raw_now:match("Current:%s*([^\r\n]+)") or trim(raw_now),
    }
    if not ok then
        res.error = "RAT did not change to " .. tostring(rat)
            .. " (modem reports " .. tostring(now or "unknown") .. ")"
    end
    return res
end

local function apply_apn(apn)
    apn = trim(tostring(apn or ""))
    if not valid_apn(apn) then
        return { ok = false,
                 error = "Invalid APN (1-64 chars: letters, digits, . - _)" }
    end
    local mode = current_sim_mode()
    if not write_text("/data/custom_apn", apn .. "\n") then
        return { ok = false, error = "cannot write /data/custom_apn" }
    end
    if mode == "esim" then
        return {
            ok = true, apn = apn, saved = true, applied = false,
            sim_mode = mode,
            note = "Saved to /data/custom_apn. The eSIM slot is vendor-managed; APN and RAT are not written to the modem while eSIM is active. Switch to Physical SIM to apply."
        }
    end
    if mode ~= "psim" then
        return {
            ok = true, apn = apn, saved = true, applied = false,
            sim_mode = mode,
            note = "Saved to /data/custom_apn. SIM mode is unknown; select Physical SIM (Slot 1) to apply it."
        }
    end
    local r1 = run_bounded(10, "mipc_wan_cli --apn_ia_set " .. sh_q(apn) .. " 3 3 0")
    local r2 = at_cmd(string.format('AT+CGDCONT=1,"IPV4V6","%s"', apn))
    local r3 = at_cmd(string.format('AT+CGDCONT=2,"IPV4V6","%s"', apn))
    local applied = (r2:find("OK", 1, true) ~= nil)
        or (r3:find("OK", 1, true) ~= nil)
    local res = {
        ok = applied, apn = apn, saved = true, applied = applied,
        sim_mode = mode,
        apn_result = table.concat({ r1, r2, r3 }, "\n"),
        cgdcont = at_cmd("AT+CGDCONT?"),
    }
    if not applied then
        res.error = "Modem did not confirm AT+CGDCONT (APN saved to /data/custom_apn)"
    end
    return res
end

local function collect_diag()
    local uptime = tonumber(read_trim("/proc/uptime"):match("^([%d%.]+)")) or 0
    local up_s = math.floor(uptime)
    local days = math.floor(up_s / 86400)
    local hrs = math.floor((up_s % 86400) / 3600)
    local mins = math.floor((up_s % 3600) / 60)
    local load = read_trim("/proc/loadavg")
    local mem = read_text("/proc/meminfo")
    local total = tonumber(mem:match("MemTotal:%s*(%d+)")) or 0
    local avail = tonumber(mem:match("MemAvailable:%s*(%d+)"))
        or tonumber(mem:match("MemFree:%s*(%d+)")) or 0
    local free = tonumber(mem:match("MemFree:%s*(%d+)")) or 0
    local rel = read_text("/etc/openwrt_release")
    local fw = trim(rel:match("DISTRIB_DESCRIPTION%s*=%s*'([^']*)'")
        or rel:match('DISTRIB_DESCRIPTION%s*=%s*"([^"]*)"') or "")
    local kernel = read_trim("/proc/sys/kernel/osrelease")
    local hostname = read_trim("/proc/sys/kernel/hostname")
    local model = read_trim("/tmp/sysinfo/model")
    return {
        time = os.time(),
        date = os.date("%Y-%m-%d %H:%M:%S"),
        uptime = up_s,
        uptime_text = string.format("%dd %02dh %02dm", days, hrs, mins),
        load = load,
        load1 = tonumber(load:match("^([%d%.]+)") or "") or 0,
        mem_total_kb = total,
        mem_available_kb = avail,
        mem_free_kb = free,
        mem_used_kb = (total > avail) and (total - avail) or 0,
        firmware = fw,
        kernel = kernel,
        hostname = hostname,
        model = model,
    }
end

local function spawn_script(path, outfile)
    local rc = os.execute("[ -x " .. path .. " ] || exit 1; nohup " .. path ..
        " >" .. outfile .. " 2>&1 </dev/null &")
    return rc == 0 or rc == true
end

local function start_net_up()
    if sim_switch_running() then
        return false, "a SIM switch is running; wait for it to finish"
    end
    if net_up_running() then
        return false, "net_up.sh is already running (pid " .. net_up_pid() .. ")"
    end
    if not spawn_script("/data/net_up.sh", "/tmp/net_up.out") then
        return false, "/data/net_up.sh is missing or not executable (run stage 5)"
    end
    return true, "net_up.sh started"
end

local function start_vendor_up()
    if sim_switch_running() then
        return false, "a SIM switch is running; wait for it to finish"
    end
    if vendor_up_running() then
        return false, "vendor_up.sh is already running (pid " .. vendor_up_pid() .. ")"
    end
    if not spawn_script("/data/vendor_up.sh", "/tmp/vendor_up.out") then
        return false, "/data/vendor_up.sh is missing or not executable (run stage 5)"
    end
    return true, "vendor_up.sh started"
end

local PRESETS = {
    { id = "jio5g",
      label = "Jio 5G (Slot 1 | APN: jionet | Force 5G SA RAT 15)",
      sim = "psim", apn = "jionet", rat = 15,
      note = "Slot 1 | APN: jionet | Force 5G SA (RAT 15)" },
    { id = "jioauto",
      label = "Jio 4G/5G Auto (Slot 1 | APN: jionet | RAT 19)",
      sim = "psim", apn = "jionet", rat = 19,
      note = "Slot 1 | APN: jionet | 4G/5G auto (RAT 19)" },
    { id = "airtel5g",
      label = "Airtel 5G (Slot 1 | APN: airtelfwamdu.com | Force 5G SA RAT 15)",
      sim = "psim", apn = "airtelfwamdu.com", rat = 15,
      note = "Slot 1 | APN: airtelfwamdu.com | Force 5G SA (RAT 15)" },
    { id = "airtel",
      label = "Airtel pSIM 4G/5G Auto (Slot 1 | APN: airtelfwamdu.com | RAT 19)",
      sim = "psim", apn = "airtelfwamdu.com", rat = 19,
      note = "Slot 1 | APN: airtelfwamdu.com | 4G/5G auto (RAT 19)" },
    { id = "vi5g",
      label = "Vi 5G (Slot 1 | APN: www | Force 5G SA RAT 15)",
      sim = "psim", apn = "www", rat = 15,
      note = "Slot 1 | APN: www | Force 5G SA (RAT 15)" },
    { id = "vi",
      label = "Vi 4G/5G Auto (Slot 1 | APN: www | RAT 19)",
      sim = "psim", apn = "www", rat = 19,
      note = "Slot 1 | APN: www | 4G/5G auto (RAT 19)" },
    { id = "bsnl5g",
      label = "BSNL 5G (Slot 1 | APN: bsnlnet | Force 5G SA RAT 15)",
      sim = "psim", apn = "bsnlnet", rat = 15,
      note = "Slot 1 | APN: bsnlnet | Force 5G SA (RAT 15)" },
    { id = "bsnl",
      label = "BSNL 4G/5G Auto (Slot 1 | APN: bsnlnet | RAT 19)",
      sim = "psim", apn = "bsnlnet", rat = 19,
      note = "Slot 1 | APN: bsnlnet | 4G/5G auto (RAT 19)" },
    { id = "airtelesim",
      label = "Airtel eSIM (Slot 2 | Vendor path, management-only)",
      sim = "esim", apn = "", rat = 0,
      note = "Slot 2 | vendor-managed eSIM path | management-only (Airtel eSIM data discontinued)" },
}

local function presets_list()
    local out = {}
    for _, p in ipairs(PRESETS) do
        out[#out + 1] = {
            id = p.id, label = p.label, sim = p.sim, apn = p.apn,
            rat = p.rat, note = p.note,
        }
    end
    return out
end

local function find_preset(id)
    for _, p in ipairs(PRESETS) do
        if p.id == id then return p end
    end
    return nil
end

local function esim_slot_now()
    local raw = at_cmd("AT+ESIMMAP?")
    return raw:match("ESIMMAP:%s*([12])") or ""
end

local function decode_epbseh(raw)
    local umts, lte, nr = raw:match('%+EPBSEH:%s*"[^"]*"%s*,%s*"([^"]*)"%s*,%s*"([^"]*)"%s*,%s*"([^"]*)"')
    local nr_list, lte_list = {}, {}
    if nr and #nr >= 24 then
        local w0 = tonumber(nr:sub(1, 8), 16) or 0
        local w1 = tonumber(nr:sub(9, 16), 16) or 0
        local w2 = tonumber(nr:sub(17, 24), 16) or 0
        if math.floor(w0 % 2) == 1 then nr_list[#nr_list+1] = "n1" end
        if math.floor(w0 / 4) % 2 == 1 then nr_list[#nr_list+1] = "n3" end
        if math.floor(w1 / 128) % 2 == 1 then nr_list[#nr_list+1] = "n40" end
        if math.floor(w2 / 8192) % 2 == 1 then nr_list[#nr_list+1] = "n78" end
    end
    if lte and #lte >= 16 then
        local w0 = tonumber(lte:sub(1, 8), 16) or 0
        local w1 = tonumber(lte:sub(9, 16), 16) or 0
        if math.floor(w0 % 2) == 1 then lte_list[#lte_list+1] = "B1" end
        if math.floor(w0 / 4) % 2 == 1 then lte_list[#lte_list+1] = "B3" end
        if math.floor(w1 / 128) % 2 == 1 then lte_list[#lte_list+1] = "B40" end
    end
    return {
        umts = umts or "",
        lte = lte or "",
        nr = nr or "",
        nr_bands = nr_list,
        lte_bands = lte_list
    }
end

local function split_bands(val)
    local set = {}
    if type(val) == "table" then
        for _, b in ipairs(val) do
            set[trim(tostring(b)):upper()] = true
        end
    elseif type(val) == "string" then
        for tok in val:gmatch("[^,%s]+") do
            set[trim(tok):upper()] = true
        end
    end
    return set
end

local function edmf_nums(s)
    local nums = {}
    for n in (s or ""):gmatch("%-?%d+") do nums[#nums + 1] = tonumber(n) end
    return nums
end
local function clamp(v, lo, hi)
    if v < lo then return lo elseif v > hi then return hi end
    return v
end
local function edmf_longest(s)
    local best = {}
    for line in (s or ""):gmatch("[^\r\n]+") do
        local n = edmf_nums(line)
        if #n > #best then best = n end
    end
    return best
end
-- LTE EARFCN -> band (the common bands used by Indian carriers)
local function band_from_earfcn(e)
    if not e or e <= 0 then return nil end
    local ranges = {
        {1, 0, 599}, {2, 600, 1199}, {3, 1200, 1949},
        {4, 1950, 2399}, {5, 2400, 2649}, {7, 2750, 3449},
        {8, 3450, 3799}, {20, 6150, 6449}, {28, 9210, 9659},
        {40, 38650, 39649}, {41, 39650, 41589},
    }
    for _, r in ipairs(ranges) do
        if e >= r[2] and e <= r[3] then return r[1] end
    end
    return nil
end

local function cell_from_edmf(s)
    local n = edmf_longest(s)
    if #n >= 20 and n[1] == 6 and n[2] == 3 then
        local is_nr = (n[7] == 2) or (n[16] == 2)
        local pci, arfcn, band
        if is_nr then
            -- NR cell record: PCI and NR-ARFCN sit later in the record
            pci = n[12]
            arfcn = n[18]
            band = n[8]
        else
            -- LTE cell record: <bw>,<pci>,<earfcn> ...
            pci = n[10]
            arfcn = n[11]
            band = band_from_earfcn(arfcn) or n[6]
        end
        return {
            rat = is_nr and "NR" or "LTE",
            band = band,
            pci = pci,
            arfcn = arfcn
        }
    end
    return nil
end
local function sig_from_edmf(s)
    local n = edmf_longest(s)
    if #n >= 7 then
        return {
            sinr_idx = n[#n - 2],
            rsrp = n[#n - 1],
            rsrq_tenth = n[#n]
        }
    end
    return nil
end
-- Operator naming: the modem's own +COPS network name is authoritative.
-- PLMN is only a fallback for modems/firmware that answer numerically; the
-- old 404/405 -> Airtel shortcut mislabelled Vi (405-753) as Airtel.
local function op_from_name(name)
    local raw = trim(tostring(name or ""))
    local n = raw:lower()
    if n == "" or n == "-" then return nil end
    if n:find("jio", 1, true) or n:find("reliance", 1, true) then return "Jio" end
    if n:find("airtel", 1, true) or n:find("bharti", 1, true) then return "Airtel" end
    if n:find("bsnl", 1, true) then return "BSNL" end
    if n:find("mtnl", 1, true) then return "MTNL" end
    if n == "vi" or n:match("^vi[%s%-]") or n:find("vodafone", 1, true)
       or n:find("idea", 1, true) then return "Vi" end
    if n:match("^%d+$") then return nil end
    return raw
end

local function op_from_plmn(plmn)
    local p = trim(tostring(plmn or ""))
    if #p < 5 or not p:match("^%d+$") then return "" end
    local mcc, mn = p:sub(1, 3), tonumber(p:sub(4)) or -1
    if mcc == "405" then
        -- Reliance Jio: 2-digit 84-87 and 3-digit 840-879 ranges.
        if (mn >= 84 and mn <= 87) or (mn >= 840 and mn <= 879) then return "Jio" end
        -- Vodafone Idea: 405-750..756 and 405-799.
        if (mn >= 750 and mn <= 756) or mn == 799 then return "Vi" end
        -- Airtel: 405-51..56 and 405-66..83.
        if (mn >= 51 and mn <= 56) or (mn >= 66 and mn <= 83) then return "Airtel" end
    elseif mcc == "404" then
        local vi = {
            [1]=true,[5]=true,[7]=true,[11]=true,[13]=true,[15]=true,
            [18]=true,[19]=true,[20]=true,[22]=true,[27]=true,[30]=true,
            [43]=true,[44]=true,[46]=true,[60]=true,[84]=true,[86]=true,[88]=true,
        }
        if vi[mn] then return "Vi" end
        local airtel = {
            [10]=true,[31]=true,[45]=true,[49]=true,[70]=true,[90]=true,
            [92]=true,[93]=true,[94]=true,[95]=true,[96]=true,[97]=true,[98]=true,
        }
        if airtel[mn] then return "Airtel" end
    end
    return "PLMN " .. p
end

local function op_name(plmn, name)
    return op_from_name(name) or op_from_plmn(plmn)
end

-- Read +COPS in text mode so the modem reports its registered network name.
-- Format 3,2 is restored immediately, matching the rest of the stock stack.
local function cops_text()
    local raw = at_cmd("AT+COPS?")
    local name = raw:match('COPS:%s*%d+,%d+,"([^"]+)"') or ""
    if name == "" or name:match("^%d+$") then
        at_cmd("AT+COPS=3,0")
        raw = at_cmd("AT+COPS?")
        at_cmd("AT+COPS=3,2")
        name = raw:match('COPS:%s*%d+,%d+,"([^"]+)"') or name
    end
    return raw, name
end

local function collect_status()
    local B = run_batch(15, {
        { "cpin",    "mipc_wan_cli --at_cmd " .. sh_q("AT+CPIN?") },
        { "imsi",    "mipc_wan_cli --at_cmd " .. sh_q("AT+CIMI") },
        { "cops",    "mipc_wan_cli --at_cmd " .. sh_q("AT+COPS?") },
        { "csq",     "mipc_wan_cli --at_cmd " .. sh_q("AT+CSQ") },
        { "c5greg",  "mipc_wan_cli --at_cmd " .. sh_q("AT+C5GREG?") },
        -- CEREG mode 2 exposes TAC + Cell ID in the query response.
        { "cereg",   "mipc_wan_cli --at_cmd " .. sh_q("AT+CEREG?") },
        { "ecsq",    "mipc_wan_cli --at_cmd " .. sh_q("AT+ECSQ") },
        { "edm3",    "mipc_wan_cli --at_cmd " .. sh_q("AT+EDMFAPP=6,3") },
        { "edm10",   "mipc_wan_cli --at_cmd " .. sh_q("AT+EDMFAPP=6,10") },
        { "epbseh",  "mipc_wan_cli --at_cmd " .. sh_q("AT+EPBSEH?") },
        { "cgd",     "mipc_wan_cli --at_cmd " .. sh_q("AT+CGDCONT?") },
        { "chlck",   "mipc_wan_cli --at_cmd " .. sh_q("AT+EMMCHLCK?") },
        { "clck",    "mipc_wan_cli --at_cmd " .. sh_q('AT+CLCK="PN",2') },
        { "esimmap", "mipc_wan_cli --at_cmd " .. sh_q("AT+ESIMMAP?") },
        { "rat",     "mipc_wan_cli --nw_get_rat" },
        { "dc",      "mipc_wan_cli --data_call_get" },
        { "imei",    "mipc_wan_cli --get_imei" },
        { "clat",    "ip -o -4 addr show dev 464-clatd" },
        { "ccmni4",  "ip -o -4 addr show | grep -E 'ccmni[0-9]+ ' | head -n 1" },
        { "v6",      "ip -6 addr show scope global | grep inet6" },
        { "clat6",   "grep -o local.v6.[^/]* /proc/net/nat46/control | head -n 1" },
    })
    local cpin   = B.cpin or ""
    local imsi_r = B.imsi or ""
    local cops   = B.cops or ""
    local cops_name = cops:match('COPS:%s*%d+,%d+,"([^"]+)"') or ""
    if cops_name == "" or cops_name:match("^%d+$") then
        cops, cops_name = cops_text()
    end
    local csq    = B.csq or ""
    local c5greg = B.c5greg or ""
    local cereg  = B.cereg or ""
    if not cereg:match("CEREG:%s*2,") then
        at_cmd("AT+CEREG=2")
        cereg = at_cmd("AT+CEREG?")
    end
    local ecsq   = B.ecsq or ""
    local edm3   = B.edm3 or ""
    local edm10  = B.edm10 or ""
    local epbseh = B.epbseh or ""
    local cgd    = B.cgd or ""
    local chlck  = B.chlck or ""
    local clck   = B.clck or ""
    local esimmap = B.esimmap or ""
    local rat_s  = B.rat or ""
    local dc_s   = B.dc or ""
    local imei_s = B.imei or ""
    local clat_s = B.clat or ""
    local ccmni4 = B.ccmni4 or ""
    local v6_s   = B.v6 or ""

    local imsi = imsi_r:match("(%d%d%d%d%d%d%d%d%d+)") or ""
    local cops_plmn = cops:match('COPS:%s*%d,%d,"(%d+)"') or ""
    local cops_act = tonumber(cops:match('COPS:%s*%d,%d,"[^"]*",(%d+)') or "") or -1
    local plmn = cops_plmn ~= "" and cops_plmn or imsi:sub(1, 6)
    local operator = op_name(plmn, cops_name)

    local cell = cell_from_edmf(edm3)
    local tac_hex, cell_hex, act = cereg:match(
        'CEREG:%s*%d+,%d+,"(%x+)","(%x+)",(%d+)')
    local tac = tac_hex and tonumber(tac_hex, 16) or nil
    local cell_id = cell_hex or ""
    local primary_rat = (act == "11") and "5G NR"
                        or ((act == "7") and "LTE"
                        or (cell and cell.rat) or "")
    local sig  = sig_from_edmf(edm10)
    local rsrp, rsrq, sinr, pct = nil, nil, nil, nil
    if sig then
        if sig.rsrp and sig.rsrp > -200 and sig.rsrp < 0 then rsrp = sig.rsrp end
        if sig.rsrq_tenth and sig.rsrq_tenth ~= -255 and sig.rsrq_tenth < 0 then rsrq = sig.rsrq_tenth / 10 end
        if sig.sinr_idx and sig.sinr_idx >= 0 and sig.sinr_idx <= 250 then
            sinr = (sig.sinr_idx - 40) / 2
        end
    end
    if rsrp then pct = clamp(math.floor(((rsrp + 140) * 100 / 60) + 0.5), 0, 100) end

    local is5g = (c5greg:find("+C5GREG:%s*%d+,1") ~= nil) or (cops_act == 11) or (cops_act == 9)
    local mode
    if is5g then
        if cops_act == 9 then mode = "5G NSA" else mode = "5G NR SA" end
    elseif cops_act == 7 then
        mode = "4G LTE"
    else
        mode = (cell and cell.rat == "NR") and "5G NR" or "4G LTE"
    end
    local band_txt = ""
    if cell and cell.band then
        if mode:find("5G") then band_txt = "n" .. tostring(cell.band) else band_txt = "B" .. tostring(cell.band) end
    end

    -- WAN IPv4: 464XLAT CLAT when present, otherwise the native ccmni IPv4
    -- (BSNL/Vi/Airtel pSIM calls hand out a real IPv4 address + prefix).
    local wan_ip, wan_dev, wan_mask, wan_kind = "", "", "", ""
    local clat_ip, clat_mask = clat_s:match("inet%s+([%d%.]+)/(%d+)")
    local clat_dev = clat_s:match("dev%s+(%S+)")
    local ccmni_ip, ccmni_mask = ccmni4:match("inet%s+([%d%.]+)/(%d+)")
    local ccmni_dev = ccmni4:match("dev%s+(%S+)")
    local dcd = dc_s:match('"iface"%s*:%s*"([^"]+)"')
    if clat_ip then
        wan_ip, wan_dev = clat_ip, (dcd or clat_dev or "464-clatd")
        wan_mask, wan_kind = (clat_mask or "32"), "clat"
    elseif ccmni_ip then
        wan_ip, wan_dev = ccmni_ip, (dcd or ccmni_dev)
        wan_mask, wan_kind = (ccmni_mask or ""), "native"
    end

    -- A live data path is authoritative: when the modem has handed out an
    -- IPv4 (CLAT or native ccmni), it is by definition SIM-ready, attached and
    -- registered.  The per-refresh AT reads (CPIN/C5GREG/CEREG) can briefly
    -- fail with ttyCMIPC6 EBUSY during a CFUN cycle or heavy polling, which
    -- otherwise flips the cards to "SIM NOT READY" / "Not registered" even
    -- though the WAN is up.  Fall back to the data path so the display is
    -- stable and truthful.
    local data_up = (wan_ip ~= "")
    local reg_names = { [0] = "Not registered", [1] = "Registered (home)",
        [2] = "Searching...", [3] = "Registration denied",
        [4] = "Unknown", [5] = "Registered (roaming)" }
    local rst = tonumber(c5greg:match("C5GREG:%s*%d+,(%d+)") or "")
    if not rst or rst == 0 or rst == 2 or rst == 4 then
        rst = tonumber(cereg:match("CEREG:%s*%d+,(%d+)") or "") or rst
    end
    local reg_text
    if rst == 1 or rst == 5 then
        reg_text = reg_names[rst]
    elseif data_up then
        reg_text = "Registered (home)"
    else
        reg_text = reg_names[rst or 4] or "Unknown"
    end
    local sim_ready = (cpin:find("READY") ~= nil) or data_up

    local rat_val = rat_s:match("RAT Mode Value:%s*(%d+)") or ""
    local rat_desc = rat_s:match("Current:%s*([^\r\n]+)") or rat_s
    local apn_val = cgd:match('%+CGDCONT:%s*1,"[^"]*","([^"]*)"') or ""
    local act_dev = (dc_s:match('"iface"%s*:%s*"([^"]+)"') or "ccmni2")
    local v6line = trim(sys.exec("ip -6 addr show dev " .. act_dev .. " scope global 2>/dev/null | grep inet6 | head -n1") or "")
    local wan_v6 = v6line:match("inet6%s+([%x:]+)") or (v6_s:match("inet6%s+([%x:]+)") or "")
    local clat6_l = B.clat6 or ""
    local clat_v6 = (clat6_l:gsub("^local%.v6%s*", ""))
    local v6_mtu = dc_s:match('"v6_mtu"%s*:%s*(%d+)') or ""
    local v4_mtu = dc_s:match('"v4_mtu"%s*:%s*(%d+)') or ""
    local dns1 = dc_s:match('"v6_dns1"%s*:%s*"([^"]+)"') or (dc_s:match('"v4_dns1"%s*:%s*"([^"]+)"') or "")
    local dns2 = dc_s:match('"v6_dns2"%s*:%s*"([^"]+)"') or (dc_s:match('"v4_dns2"%s*:%s*"([^"]+)"') or "")
    local v6_prefix = dc_s:match('"v6_prefix"%s*:%s*(%d+)') or ""
    local v6_gw = dc_s:match('"v6_gw"%s*:%s*"([^"]+)"') or ""

    return {
        ok = true,
        sim_mode = current_sim_mode(),
        sim_switch = sim_switch_running(),
        sim_auto = sim_auto_enabled(),
        sim_auto_state = sim_auto_state(),
        sim_ready = sim_ready,
        data_up = data_up,
        reg_text = reg_text,
        cpin = cpin,
        esi_map = esimmap:match("ESIMMAP:%s*([12])") or "",
        clck_pn = clck,
        imsi = imsi,
        plmn = plmn,
        operator = operator,
        cops = cops,
        cops_name = cops_name,
        cops_act = cops_act,
        mode = mode,
        band = band_txt,
        arfcn = cell and cell.arfcn or "",
        pci = cell and cell.pci or "",
        tac = tac or "",
        cell_id = cell_id,
        primary_rat = primary_rat,
        rsrp = rsrp,
        rsrq = rsrq,
        sinr = sinr,
        signal_percent = pct,
        csq = csq,
        c5greg = c5greg,
        cereg = cereg,
        ecsq = ecsq,
        edmfapp_cell = edm3,
        edmfapp_sig = edm10,
        epbseh = epbseh,
        bands = decode_epbseh(epbseh),
        rat_value = rat_val,
        rat_desc = rat_desc,
        apn = apn_val,
        cgdcont = cgd,
        wan_ip = wan_ip,
        wan_dev = wan_dev,
        wan_mask = wan_mask,
        wan_kind = wan_kind,
        clat_up = clat_s ~= "",
        clat_info = clat_s,
        clat_ip = clat_ip or "",
        clat_v6 = clat_v6,
        wan_v6 = wan_v6,
        dns1 = dns1,
        dns2 = dns2,
        v6_mtu = v6_mtu,
        v4_mtu = v4_mtu,
        v6_prefix = v6_prefix,
        v6_gw = v6_gw,
        data_call = dc_s,
        ipv6_global = v6_s,
        imei = imei_s:match("(%d%d%d%d%d%d%d%d%d%d%d%d%d%d)") or imei_s,
        cell_lock = chlck
    }
end

function api_status()
    return json_resp(collect_status())
end

function api_bands()
    local bp = parse_body_params()
    local action = trim(tostring(get_param(bp, "action") or "lock")):lower()
    local mask

    if action == "unlock" or action == "unlock_all" or get_param(bp, "unlock_all") == "1" then
        mask = DEFAULT_MASK
        local res = at_cmd("AT+EPBSEH=" .. mask)
        fs.unlink("/data/custom_epbseh")
        fs.unlink("/etc/custom_epbseh")
        local cur = at_cmd("AT+EPBSEH?")
        return json_resp({
            ok = res:find("OK") ~= nil,
            action = "unlock_all",
            mask = mask,
            at_result = res,
            epbseh = cur,
            bands = decode_epbseh(cur)
        })
    end

    local nr_set  = split_bands(get_param(bp, "nr"))
    local lte_set = split_bands(get_param(bp, "lte"))

    local nr_w0, nr_w1, nr_w2 = 0, 0, 0
    if nr_set["N1"]  then nr_w0 = nr_w0 + 1 end
    if nr_set["N3"]  then nr_w0 = nr_w0 + 4 end
    if nr_set["N40"] then nr_w1 = nr_w1 + 128 end
    if nr_set["N78"] then nr_w2 = nr_w2 + 8192 end

    local lte_w0, lte_w1 = 0, 0
    if lte_set["B1"]  then lte_w0 = lte_w0 + 1 end
    if lte_set["B3"]  then lte_w0 = lte_w0 + 4 end
    if lte_set["B40"] then lte_w1 = lte_w1 + 128 end

    local lte_hex = (lte_w0 == 0 and lte_w1 == 0) and "0000000000000000" or string.format("%08X%08X", lte_w0, lte_w1)
    local nr_hex  = string.format("%08X%08X%08X", nr_w0, nr_w1, nr_w2)
    if nr_w0 == 0 and nr_w1 == 0 and nr_w2 == 0 and lte_w0 == 0 and lte_w1 == 0 then
        return json_resp({ ok = false, error = "Select at least one band or use Unlock All" })
    end

    mask = string.format(',"%s","%s","%s"', DEFAULT_UMTS, lte_hex, nr_hex)
    local res = at_cmd("AT+EPBSEH=" .. mask)
    local ok = res:find("OK") ~= nil
    if ok then
        fs.writefile("/data/custom_epbseh", mask .. "\n")
        sys.exec("ln -sf /data/custom_epbseh /etc/custom_epbseh")
    end
    local cur = at_cmd("AT+EPBSEH?")
    return json_resp({
        ok = ok,
        action = "lock",
        mask = mask,
        at_result = res,
        epbseh = cur,
        bands = decode_epbseh(cur)
    })
end

function api_apn_rat()
    local bp = parse_body_params()
    local rat = trim(tostring(get_param(bp, "rat") or ""))
    local apn = trim(tostring(get_param(bp, "apn") or ""))
    local rat_res, apn_res = "", ""

    if rat ~= "" then
        if not rat:match("^%d+$") then
            return json_resp({ ok = false, error = "Invalid RAT value" })
        end
        rat_res = trim(sys.exec("mipc_wan_cli --nw_set_rat " .. rat .. " 2>&1") or "")
        if rat == "19" then
            fs.unlink("/data/custom_rat")
        else
            fs.writefile("/data/custom_rat", rat .. "\n")
        end
    end

    if apn ~= "" then
        if not apn:match("^[%w%.%-_]+$") or #apn > 64 then
            return json_resp({ ok = false, error = "Invalid APN characters" })
        end
        write_text("/data/custom_apn", apn .. "\n")
        local r1 = trim(sys.exec("mipc_wan_cli --apn_ia_set '" .. apn .. "' 3 3 0 2>&1") or "")
        local r2 = at_cmd(string.format('AT+CGDCONT=1,"IPV4V6","%s"', apn))
        local r3 = at_cmd(string.format('AT+CGDCONT=2,"IPV4V6","%s"', apn))
        apn_res = r1 .. "\n" .. r2 .. "\n" .. r3
    end

    return json_resp({
        ok = true,
        rat = trim(sys.exec("mipc_wan_cli --nw_get_rat 2>&1") or ""),
        rat_result = rat_res,
        apn_result = apn_res,
        cgdcont = at_cmd("AT+CGDCONT?")
    })
end

function api_scan()
    local raw = at_cmd("AT+ECELL")
    local cells = {}
    local body = raw:match("%+ECELL:%s*([^\r\n]+)")
    if body then
        local parts = {}
        for item in (body .. ","):gmatch('([^,]*),') do
            parts[#parts+1] = trim(item:gsub('"', ''))
        end
        local idx = 2
        while idx + 12 <= #parts do
            local rat_id  = tonumber(parts[idx]) or 0
            local cell_id = parts[idx+1] or ""
            local tac     = parts[idx+2] or ""
            local mcc     = parts[idx+3] or ""
            local mnc     = parts[idx+4] or ""
            local pci     = parts[idx+5] or ""
            local rsrq_q  = parts[idx+6] or ""
            local rsrp_q  = parts[idx+7] or ""
            local sinr_q  = parts[idx+8] or ""
            local arfcn   = parts[idx+10] or ""
            local band    = parts[idx+11] or ""
            local plmn    = (mcc ~= "" or mnc ~= "") and (mcc .. mnc) or "-"
            local rat_name = (rat_id == 11) and "5G NR" or ((rat_id == 7) and "4G LTE" or tostring(rat_id))
            if pci ~= "" or band ~= "" or arfcn ~= "" then
                cells[#cells+1] = {
                    rat_id = rat_id,
                    rat = rat_name,
                    plmn = plmn,
                    cell_id = cell_id,
                    tac = tac,
                    arfcn = arfcn,
                    pci = pci,
                    rsrp = rsrp_q,
                    rsrq = rsrq_q,
                    sinr = sinr_q,
                    band = band
                }
            end
            idx = idx + 13
        end
    end
    return json_resp({
        ok = true,
        raw = raw,
        cells = cells
    })
end

function api_celllock()
    local bp = parse_body_params()
    local action = trim(tostring(get_param(bp, "action") or "status")):lower()

    if action == "unlock" then
        local res = at_cmd("AT+EMMCHLCK=0")
        return json_resp({
            ok = res:find("OK") ~= nil,
            action = "unlock",
            at_result = res,
            cell_lock = at_cmd("AT+EMMCHLCK?")
        })
    elseif action == "lock" then
        local arfcn = trim(tostring(get_param(bp, "arfcn") or ""))
        local pci   = trim(tostring(get_param(bp, "pci") or ""))
        local rat   = trim(tostring(get_param(bp, "rat") or "11"))
        if not arfcn:match("^%d+$") or not pci:match("^%d+$") or not rat:match("^%d+$") then
            return json_resp({ ok = false, error = "Valid numeric ARFCN, PCI, and RAT required" })
        end
        local cmd = string.format("AT+EMMCHLCK=1,%s,0,%s,%s", rat, arfcn, pci)
        local res = at_cmd(cmd)
        return json_resp({
            ok = res:find("OK") ~= nil,
            action = "lock",
            cmd = cmd,
            at_result = res,
            cell_lock = at_cmd("AT+EMMCHLCK?")
        })
    end

    return json_resp({
        ok = true,
        action = "status",
        cell_lock = at_cmd("AT+EMMCHLCK?")
    })
end

function api_sim_switch()
    local bp = parse_body_params()
    local action = trim(tostring(get_param(bp, "action") or "")):lower()
    if action ~= "esim" and action ~= "psim" then
        return json_resp({ ok = false, error = "action must be esim or psim" })
    end
    if sim_switch_running() then
        return json_resp({ ok = false, running = true,
                           error = "a SIM switch is already running" })
    end
    -- Fixed literals only: no user text reaches the shell.
    local cmd = "[ -x /data/sim_switch.sh ] || exit 1; " ..
                "nohup /data/sim_switch.sh " .. action ..
                " --manual >/tmp/sim_switch.out 2>&1 </dev/null &"
    local rc = os.execute(cmd)
    if rc ~= 0 and rc ~= true then
        return json_resp({ ok = false,
                           error = "sim_switch.sh is missing or not executable" })
    end
    return json_resp({
        ok = true,
        action = action,
        started = true,
        mode = current_sim_mode()
    })
end

function api_sim_status()
    local log = read_text("/tmp/sim_switch.log")
    local last = last_line(log)
    return json_resp({
        ok = true,
        mode = current_sim_mode(),
        running = sim_switch_running(),
        pid = sim_switch_pid(),
        auto = sim_auto_enabled(),
        auto_state = sim_auto_state(),
        last = last,
        log = log:sub(-1600),
        net_up = net_up_running(),
        net_last = last_line(read_text("/tmp/net_up.log")),
        net_out = read_text("/tmp/net_up.out"):sub(-1600)
    })
end

function api_sim_auto()
    local bp = parse_body_params()
    local action = trim(tostring(get_param(bp, "action") or "")):lower()
    if action == "on" or action == "off" then
        local f = io.open("/data/sim_auto", "w")
        if not f then
            return json_resp({ ok = false, error = "cannot write /data/sim_auto" })
        end
        f:write(action .. "\n")
        f:close()
        if action == "on" and fs.access("/data/sim_auto.sh") then
            os.execute("nohup /data/sim_auto.sh >/dev/null 2>&1 </dev/null &")
        end
        return json_resp({ ok = true, auto = action })
    end
    return json_resp({
        ok = true,
        auto = sim_auto_enabled(),
        state = sim_auto_state(),
        present = psim_present(),
        urc = trim(sys.exec("ps 2>/dev/null | grep -c '[s]im_urc.sh'") or "0"),
        hold = trim(read_text("/data/sim_auto_hold")),
        fail = trim(read_text("/data/sim_auto_fail")),
        log = read_text("/tmp/sim_auto.log"):sub(-1200)
    })
end

function api_ctl_status()
    local st = collect_status()
    local esi_map = st.esi_map or ""
    local lpac = find_lpac()
    local lpac_avail = lpac ~= nil
    local reason
    if lpac_avail then
        reason = "lpac found at " .. lpac ..
            ": real eSIM profile list/add/enable/remove is available."
    else
        reason = "No on-device lpac (eSIM LPA) binary was found. This RG500L firmware exposes the built-in eSIM only through the vendor management path, so add/enable/remove cannot be faked here; read-only slot and identity are shown. Airtel eSIM data is discontinued on this unit."
    end
    local sim_log = read_text("/tmp/sim_switch.log")
    st.ok = true
    st.custom_apn = read_trim("/data/custom_apn")
    st.custom_rat = read_trim("/data/custom_rat")
    st.esi_map = esi_map
    st.net_up = net_up_running()
    st.net_pid = net_up_pid()
    st.net_last = last_line(read_text("/tmp/net_up.log"))
    st.net_out = read_text("/tmp/net_up.out"):sub(-1600)
    st.net_log = read_text("/tmp/net_up.log"):sub(-1200)
    st.sim_last = last_line(sim_log)
    st.diag = collect_diag()
    st.lpac = { available = lpac_avail, path = lpac or "", reason = reason }
    st.esim = {
        supported = lpac_avail,
        reason = reason,
        identity = esim_identity(),
        slot_active = esi_map,
        profiles = {},
    }
    st.presets = presets_list()
    st.control = {
        rat_choices = rat_choices(),
        allowed_rat = { 3, 14, 15, 19, 21 },
        apn_file = "/data/custom_apn",
        rat_file = "/data/custom_rat",
        sim_mode_file = "/data/sim_mode",
        lpac_files = { "/usr/bin/lpac", "/usr/sbin/lpac",
                       "/usr/local/bin/lpac", "/data/lpac" },
        lpa_example = "LPA:1$smdp.example.com$MATCHING-ID",
        reboot_confirm = "REBOOT",
        remove_confirm = "REMOVE",
    }
    st.ctl_time = os.time()
    return json_resp(st)
end

function api_ctl_rat()
    local bp = parse_body_params()
    local raw = trim(tostring(get_param(bp, "rat") or ""))
    if raw == "" or not raw:match("^%d+$") then
        return json_resp({ ok = false, error = "rat is required (number)" })
    end
    local rat = tonumber(raw)
    if not rat or not RAT_ALLOWED[rat] then
        return json_resp({ ok = false,
            error = "unsupported RAT (allowed: 3, 14, 15, 19, 21)" })
    end
    local mode = current_sim_mode()
    if mode == "esim" then
        return json_resp({ ok = false,
            error = "eSIM slot is vendor-managed: RAT is not written while eSIM is active. Switch to Physical SIM (Slot 1) first." })
    elseif mode ~= "psim" then
        return json_resp({ ok = false,
            error = "SIM mode is unknown: select Physical SIM (Slot 1) first" })
    end
    if sim_switch_running() then
        return json_resp({ ok = false, running = true,
            error = "a SIM switch is running; wait for it to finish" })
    end
    local res = set_rat(rat)
    res.action = "rat"
    return json_resp(res)
end

function api_ctl_apn()
    local bp = parse_body_params()
    local apn = trim(tostring(get_param(bp, "apn") or ""))
    if not valid_apn(apn) then
        return json_resp({ ok = false,
            error = "Invalid APN (1-64 chars: letters, digits, . - _)" })
    end
    local recon = get_param(bp, "reconnect")
    local want_recon = recon == true or recon == 1 or recon == "1"
        or recon == "true"
    if want_recon and sim_switch_running() then
        return json_resp({ ok = false, running = true, apn = apn,
            error = "a SIM switch is running; wait for it to finish" })
    end
    local res = apply_apn(apn)
    res.action = "apn"
    if want_recon then
        if res.ok and res.applied then
            local started, smsg = start_net_up()
            res.reconnect = started
            res.reconnecting = started
            res.reconnect_msg = smsg
            if not started then
                if res.note and res.note ~= "" then
                    res.note = res.note .. " " .. smsg
                else
                    res.note = smsg
                end
            end
        elseif res.ok then
            res.reconnect = false
            res.reconnecting = false
            res.reconnect_msg = "not reconnected: APN was saved only"
        end
    end
    return json_resp(res)
end

function api_ctl_preset()
    local bp = parse_body_params()
    local id = trim(tostring(get_param(bp, "preset")
        or get_param(bp, "id") or "")):lower()
    local p = find_preset(id)
    if not p then
        local ids = {}
        for _, q in ipairs(PRESETS) do ids[#ids + 1] = q.id end
        return json_resp({ ok = false,
            error = "unknown preset (use " .. table.concat(ids, ", ") .. ")" })
    end
    if sim_switch_running() then
        return json_resp({ ok = false, running = true,
            error = "a SIM switch is running; wait for it to finish" })
    end
    local mode = current_sim_mode()
    local res = {
        action = "preset", preset = p.id, mode = p.sim,
        note = p.note, label = p.label,
    }
    if mode ~= p.sim then
        if p.sim == "psim" then
            if not write_text("/data/custom_apn", p.apn .. "\n") then
                res.ok = false
                res.error = "cannot write /data/custom_apn"
                return json_resp(res)
            end
            res.saved_apn = true
        else
            -- Never clobber the saved pSIM APN when switching to eSIM.
            res.saved_apn = false
        end
        local rc = os.execute("[ -x /data/sim_switch.sh ] || exit 1; " ..
            "nohup /data/sim_switch.sh " .. p.sim ..
            " --manual >/tmp/sim_switch.out 2>&1 </dev/null &")
        if rc ~= 0 and rc ~= true then
            res.ok = false
            res.error = "sim_switch.sh is missing or not executable"
            return json_resp(res)
        end
        res.ok = true
        res.switching = true
        res.started = true
        res.sim_switch = p.sim
        if p.sim == "psim" then
            if p.rat == 15 then
                res.note = "Switching to Physical SIM (Slot 1). sim_switch.sh lands on RAT 19 (4G/5G auto); after the SIM attaches, apply the " .. p.label .. " preset again to force RAT 15."
            else
                res.note = "Switching to Physical SIM (Slot 1). sim_switch.sh lands on RAT 19 (4G/5G auto); custom APN saved to /data/custom_apn."
            end
        else
            res.note = "Switching to eSIM (Slot 2) vendor path. Management-only; the saved pSIM APN is left untouched."
        end
        return json_resp(res)
    end
    if p.sim == "esim" then
        res.ok = true
        res.switching = false
        res.applied = false
        res.management_only = true
        res.note = "Already on eSIM. The eSIM slot is vendor-managed (management-only; Airtel eSIM data is discontinued); no APN or RAT was written."
        return json_resp(res)
    end
    if not write_text("/data/custom_apn", p.apn .. "\n") then
        res.ok = false
        res.error = "cannot write /data/custom_apn"
        return json_resp(res)
    end
    res.saved_apn = true
    res.apn = p.apn
    res.rat = p.rat
    local rr = set_rat(p.rat)
    res.rat_changed = rr.changed
    res.rat_now = rr.rat_now
    res.rat_result = rr.rat_result
    res.rat_desc = rr.rat_desc
    res.switching = false
    if not rr.ok then
        res.ok = false
        res.applied = false
        res.error = rr.error or "RAT change failed"
        return json_resp(res)
    end
    local started, smsg = start_net_up()
    res.reconnect = started
    res.reconnect_msg = smsg
    res.started = started
    res.ok = true
    res.applied = true
    res.note = "Preset applied: APN " .. p.apn
        .. " saved to /data/custom_apn, RAT " .. tostring(p.rat)
        .. (rr.changed and " set" or " already active")
        .. ". " .. (started and "net_up.sh started." or smsg)
    return json_resp(res)
end

function api_ctl_reconnect()
    if sim_switch_running() then
        return json_resp({ ok = false, running = true,
            error = "a SIM switch is running; wait for it to finish" })
    end
    local mode = current_sim_mode()
    if mode == "psim" then
        local started, msg = start_net_up()
        return json_resp({
            ok = started, action = "reconnect", mode = mode,
            started = started, reconnect = started,
            note = msg, error = (not started) and msg or nil,
        })
    elseif mode == "esim" then
        local started, msg = start_vendor_up()
        return json_resp({
            ok = started, action = "reconnect", mode = mode,
            started = started, reconnect = started,
            note = msg, error = (not started) and msg or nil,
        })
    end
    return json_resp({ ok = false, action = "reconnect",
        error = "SIM mode is unknown: select a SIM slot first" })
end

function api_ctl_ping()
    local pout = run_bounded(9, "ping -c 4 -W 2 8.8.8.8")
    local tx = tonumber(pout:match("(%d+) packets transmitted")) or 0
    local rx = tonumber(pout:match("(%d+) packets received"))
        or tonumber(pout:match("(%d+) received")) or 0
    local icmp_ok = rx > 0
    -- Jio 464XLAT may drop ICMP while HTTP still works: probe HTTP too.
    local http_cmd =
        "_C=$(curl -s --connect-timeout 4 --max-time 8 -o /dev/null " ..
        "-w '%{http_code}' http://1.1.1.1/ 2>/dev/null); " ..
        "if [ -n \"$_C\" ] && [ \"$_C\" != \"000\" ]; then " ..
        "echo \"HTTP_CODE=$_C source=curl\"; " ..
        "elif command -v wget >/dev/null 2>&1; then " ..
        "if wget -q -O /dev/null -T 8 http://1.1.1.1/ >/dev/null 2>&1; then " ..
        "echo \"HTTP_CODE=200 source=wget\"; else echo \"HTTP_CODE=000 source=wget\"; fi; " ..
        "else echo \"HTTP_CODE=000 source=none\"; fi"
    local hout = run_bounded(12, http_cmd)
    local http_code = hout:match("HTTP_CODE=(%d+)") or ""
    local http_src = hout:match("source=(%w+)") or ""
    local http_ok = http_code ~= "" and http_code ~= "000"
    local reachable = icmp_ok or http_ok
    local summary
    if reachable then
        summary = "Internet reachable: ICMP " .. rx .. "/" .. tx
            .. " replies, HTTP " .. (http_code ~= "" and http_code or "?")
        if http_src ~= "" then summary = summary .. " (" .. http_src .. ")" end
    else
        summary = "No internet response (ICMP " .. rx .. "/" .. tx
            .. ", HTTP " .. (http_code ~= "" and http_code or "000")
            .. "): check SIM registration and data call"
    end
    return json_resp({
        ok = true, reachable = reachable, icmp_ok = icmp_ok,
        ping_tx = tx, ping_rx = rx, ping_out = pout:sub(-1200),
        http_ok = http_ok, http_code = http_code, http_source = http_src,
        http_out = hout:sub(-400), summary = summary,
    })
end

function api_ctl_reboot()
    local bp = parse_body_params()
    local confirm = trim(tostring(get_param(bp, "confirm") or ""))
    if confirm ~= "REBOOT" then
        return json_resp({ ok = false,
            error = "type REBOOT to confirm the reboot" })
    end
    if sim_switch_running() then
        return json_resp({ ok = false, running = true,
            error = "a SIM switch is running; wait for it to finish before rebooting" })
    end
    local rc = os.execute("(sleep 2; sync; reboot) >/dev/null 2>&1 </dev/null &")
    if rc ~= 0 and rc ~= true then
        return json_resp({ ok = false, error = "could not schedule reboot" })
    end
    return json_resp({ ok = true, rebooting = true,
        message = "Rebooting in 2 seconds..." })
end

function api_ctl_esim()
    local bp = parse_body_params()
    local action = trim(tostring(get_param(bp, "action") or "list")):lower()
    if action == "" then action = "list" end
    local identity = esim_identity()
    local esi_slot = esim_slot_now()
    local lpac = find_lpac()
    local base = {
        action = action,
        identity = identity,
        esim_slot = esi_slot,
        profiles = {},
    }
    local valid = {
        list = true, profiles = true, add = true, download = true,
        enable = true, remove = true, delete = true,
    }
    if not valid[action] then
        base.ok = false
        base.error = "unknown eSIM action (use list, add, enable, remove)"
        return json_resp(base)
    end
    if not lpac then
        base.ok = false
        base.supported = false
        base.available = false
        base.error = "No on-device lpac (eSIM LPA) binary found. This modem's built-in eSIM is vendor-managed; add/enable/remove is unavailable. No eSIM profile was touched."
        base.reason = base.error
        return json_resp(base)
    end
    local norm = "list"
    if action == "add" or action == "download" then
        norm = "add"
    elseif action == "enable" then
        norm = "enable"
    elseif action == "remove" or action == "delete" then
        norm = "remove"
    end
    base.supported = true
    base.available = true
    base.lpac = lpac
    local function slot_hint()
        if esi_slot ~= "2" then
            return "Active modem slot is "
                .. (esi_slot ~= "" and esi_slot or "unknown")
                .. ", not eSIM (Slot 2). lpac talks to the active slot; switch to Built-in eSIM (Slot 2) first, then retry."
        end
        return nil
    end
    local function finish(out, verb)
        local payload = parse_lpac(out)
        base.output = out:sub(-1200)
        if payload then
            base.code = payload.code
            base.message = payload.message or ""
            base.ok = (payload.code == 0)
            base.profiles = normalize_profiles(payload.data)
            if not base.ok then
                base.error = "lpac: " .. tostring(payload.message
                    or ("code " .. tostring(payload.code)))
            end
        else
            base.ok = false
            base.error = "lpac returned no parseable JSON (" .. verb .. ")"
        end
        if not base.ok then base.hint = slot_hint() end
        return json_resp(base)
    end
    if norm == "list" then
        return finish(lpac_run(lpac, { "profile", "list" }), "profile list")
    end
    if norm == "add" then
        local code = trim(tostring(get_param(bp, "code")
            or get_param(bp, "activation_code")
            or get_param(bp, "lpa") or ""))
        if not valid_lpa(code) then
            base.ok = false
            base.error = "Invalid LPA activation code (expected LPA:1$smdp.host$MATCHING-ID)"
            return json_resp(base)
        end
        return finish(lpac_run(lpac, { "profile", "download", "-a", code }),
                      "profile download")
    end
    local id = trim(tostring(get_param(bp, "id")
        or get_param(bp, "profile") or get_param(bp, "iccid") or ""))
    if norm == "remove"
            and trim(tostring(get_param(bp, "confirm") or "")) ~= "REMOVE" then
        base.ok = false
        base.error = "remove requires confirm=REMOVE"
        return json_resp(base)
    end
    if not valid_profile_id(id) then
        base.ok = false
        base.error = "Invalid profile ID / ICCID (4-64 chars: letters, digits, . - _)"
        return json_resp(base)
    end
    local verb = (norm == "enable") and "enable" or "delete"
    return finish(lpac_run(lpac, { "profile", verb, id }), "profile " .. verb)
end

-- ---------------------------------------------------------------------------
-- SMS (native RIL submission and vendor inbox)
-- ---------------------------------------------------------------------------
local SMS_ENGINE = "/usr/bin/odu_sms.lua"
local SMS_DIR = "/etc/odu_sms"
local SMS_CONTACTS = SMS_DIR .. "/contacts.json"
local SMS_SETTINGS = SMS_DIR .. "/settings.json"

local function sms_engine(args, secs)
    -- args is already a list of sh_q()-quoted tokens
    local out = run_bounded(secs or 20,
        "lua " .. SMS_ENGINE .. " " .. table.concat(args, " "))
    return trim(out)
end

local function sms_write_raw(jsontext)
    -- The engine already emits JSON; pass it through verbatim.
    http.prepare_content("application/json; charset=utf-8")
    local s = trim(jsontext or "")
    if s:sub(1, 1) ~= "{" and s:sub(1, 1) ~= "[" then
        http.write('{"ok":false,"error":"engine error"}')
    else
        http.write(s)
    end
end

function api_sms_list()
    sms_write_raw(sms_engine({ "list" }, 25))
end

function api_sms_status()
    sms_write_raw(sms_engine({ "status" }, 10))
end

function api_sms_send()
    if not require("luci.dispatcher").test_post_security() then return end
    local bp = parse_body_params()
    local number = trim(tostring(get_param(bp, "number") or ""))
    local text = tostring(get_param(bp, "text") or "")
    if not number:match("^%+?[0-9]+$") then
        return json_resp({ ok = false, error = "invalid number" })
    end
    if #text == 0 or #text > 2048 then
        return json_resp({ ok = false, error = "empty or oversized message" })
    end
    sms_write_raw(sms_engine({ "send", sh_q(number), sh_q(text) }, 40))
end

function api_sms_delete()
    local bp = parse_body_params()
    local idx = tostring(get_param(bp, "index") or "")
    if not idx:match("^%d+$") then
        return json_resp({ ok = false, error = "bad index" })
    end
    sms_write_raw(sms_engine({ "delete", sh_q(idx) }, 15))
end

function api_sms_delall()
    sms_write_raw(sms_engine({ "delall" }, 20))
end

function api_sms_smsc()
    local bp = parse_body_params()
    local number = trim(tostring(get_param(bp, "number") or ""))
    if number ~= "" then
        if not number:match("^%+?[0-9]+$") then
            return json_resp({ ok = false, error = "invalid number" })
        end
        return sms_write_raw(sms_engine({ "setsmsc", sh_q(number) }, 15))
    end
    sms_write_raw(sms_engine({ "smsc" }, 10))
end

local function sms_read_json_file(path)
    local s = fs.readfile(path)
    if not s or trim(s) == "" then return nil end
    return trim(s)
end

-- Reject anything that does not parse as JSON, so a malformed POST can never
-- corrupt the stored file that the browser later JSON.parse()s.
local function sms_valid_json(data)
    local ok, jsonc = pcall(require, "luci.jsonc")
    if not ok or not jsonc then
        -- no parser available: fall back to a cheap shape check
        local c = (trim(data)):sub(1, 1)
        return c == "{" or c == "["
    end
    local parsed = jsonc.parse(data)
    return parsed ~= nil
end

local function sms_save_json(path, data, cap)
    if #data > cap then
        return json_resp({ ok = false, error = "too large" })
    end
    if not sms_valid_json(data) then
        return json_resp({ ok = false, error = "invalid JSON" })
    end
    fs.mkdirr(SMS_DIR)
    fs.writefile(path, data)
    return json_resp({ ok = true })
end

function api_sms_contacts()
    local bp = parse_body_params()
    if get_param(bp, "save") ~= nil then
        return sms_save_json(SMS_CONTACTS,
            tostring(get_param(bp, "contacts") or "[]"), 65536)
    end
    http.prepare_content("application/json; charset=utf-8")
    http.write(sms_read_json_file(SMS_CONTACTS) or "[]")
end

function api_sms_settings()
    local bp = parse_body_params()
    if get_param(bp, "save") ~= nil then
        return sms_save_json(SMS_SETTINGS,
            tostring(get_param(bp, "settings") or "{}"), 8192)
    end
    http.prepare_content("application/json; charset=utf-8")
    http.write(sms_read_json_file(SMS_SETTINGS) or "{}")
end

function index()
entry({"admin", "cellular"}, alias("admin", "cellular", "status"), _("Cellular"), 30)
entry({"admin", "cellular", "status"}, template("admin_cellular/status"), _("Status"), 10).leaf = true
entry({"admin", "cellular", "bands"}, template("admin_cellular/bands"), _("Bands"), 20).leaf = true
entry({"admin", "cellular", "celllock"}, template("admin_cellular/celllock"), _("Cell Lock"), 30).leaf = true
-- SMS: a single page under Cellular; the page draws its own left nav
-- (Messages / Contact Book / SMS Settings) and swaps panels in place.
entry({"admin", "cellular", "sms"}, view("sms/sms"), _("SMS"), 40).leaf = true
entry({"admin", "cellular", "api", "sms_list"}, call("api_sms_list")).leaf = true
entry({"admin", "cellular", "api", "sms_status"}, call("api_sms_status")).leaf = true
entry({"admin", "cellular", "api", "sms_send"}, call("api_sms_send")).leaf = true
entry({"admin", "cellular", "api", "sms_delete"}, call("api_sms_delete")).leaf = true
entry({"admin", "cellular", "api", "sms_delall"}, call("api_sms_delall")).leaf = true
entry({"admin", "cellular", "api", "sms_smsc"}, call("api_sms_smsc")).leaf = true
entry({"admin", "cellular", "api", "sms_contacts"}, call("api_sms_contacts")).leaf = true
entry({"admin", "cellular", "api", "sms_settings"}, call("api_sms_settings")).leaf = true
entry({"admin", "cellular", "api", "status"}, call("api_status")).leaf = true
entry({"admin", "cellular", "api", "bands"}, call("api_bands")).leaf = true
entry({"admin", "cellular", "api", "apn_rat"}, call("api_apn_rat")).leaf = true
entry({"admin", "cellular", "api", "scan"}, call("api_scan")).leaf = true
entry({"admin", "cellular", "api", "celllock"}, call("api_celllock")).leaf = true
entry({"admin", "cellular", "api", "sim_switch"}, call("api_sim_switch")).leaf = true
entry({"admin", "cellular", "api", "sim_status"}, call("api_sim_status")).leaf = true
entry({"admin", "cellular", "api", "sim_auto"}, call("api_sim_auto")).leaf = true
entry({"admin", "cellular", "api", "ctl_status"}, call("api_ctl_status")).leaf = true
entry({"admin", "cellular", "api", "ctl_rat"}, call("api_ctl_rat")).leaf = true
entry({"admin", "cellular", "api", "ctl_apn"}, call("api_ctl_apn")).leaf = true
entry({"admin", "cellular", "api", "ctl_preset"}, call("api_ctl_preset")).leaf = true
entry({"admin", "cellular", "api", "ctl_reconnect"}, call("api_ctl_reconnect")).leaf = true
entry({"admin", "cellular", "api", "ctl_ping"}, call("api_ctl_ping")).leaf = true
entry({"admin", "cellular", "api", "ctl_reboot"}, call("api_ctl_reboot")).leaf = true
entry({"admin", "cellular", "api", "ctl_esim"}, call("api_ctl_esim")).leaf = true
end
