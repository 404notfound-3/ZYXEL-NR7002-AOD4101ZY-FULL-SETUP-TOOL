#!/usr/bin/lua
-- ODU SMS engine (odu_sms.lua) - standalone, stateless SMS access for the ODU.
--
-- Original implementation for this project: it does NOT use a background
-- daemon, a raw AT socket, a PDU codec library or SQLite.  Messages live where
-- the modem already keeps them (AT+CPMS "MT" storage); every call reads, sends
-- or deletes on demand through the same mipc_wan_cli --at_cmd channel the rest
-- of the tool uses, and talks to the modem in text mode with the UCS2 charset
-- so Unicode (e.g. Hindi) bodies and sender IDs decode correctly.
--
--   lua odu_sms.lua list            # all stored SMS as a JSON array
--   lua odu_sms.lua send <no> <txt> # send one SMS (text is UTF-8)
--   lua odu_sms.lua delete <index>  # delete one stored SMS by its index
--   lua odu_sms.lua delall          # delete every stored SMS
--   lua odu_sms.lua status          # storage counts as JSON
--
-- Everything prints JSON on stdout so the CGI/LuCI view can consume it.

local M = {}

-- ---------------------------------------------------------------------------
-- small helpers
-- ---------------------------------------------------------------------------
local function trim(s) return (tostring(s or ""):gsub("^%s+", ""):gsub("%s+$", "")) end

-- UTF-8 encode a single Unicode code point.
local function utf8_char(cp)
    if cp < 0x80 then
        return string.char(cp)
    elseif cp < 0x800 then
        return string.char(0xC0 + math.floor(cp / 0x40), 0x80 + cp % 0x40)
    elseif cp < 0x10000 then
        return string.char(0xE0 + math.floor(cp / 0x1000),
                           0x80 + math.floor(cp / 0x40) % 0x40,
                           0x80 + cp % 0x40)
    else
        return string.char(0xF0 + math.floor(cp / 0x40000),
                           0x80 + math.floor(cp / 0x1000) % 0x40,
                           0x80 + math.floor(cp / 0x40) % 0x40,
                           0x80 + cp % 0x40)
    end
end

-- UCS2 (UTF-16BE) hex string -> UTF-8.  Returns nil if it is not clean UCS2.
local function ucs2_to_utf8(hex)
    hex = tostring(hex or "")
    if #hex == 0 or (#hex % 4) ~= 0 or hex:match("[^0-9A-Fa-f]") then
        return nil
    end
    local out, i = {}, 1
    while i <= #hex do
        local hi = tonumber(hex:sub(i, i + 3), 16)
        i = i + 4
        if hi >= 0xD800 and hi <= 0xDBFF and i + 3 <= #hex then
            local lo = tonumber(hex:sub(i, i + 3), 16)
            if lo and lo >= 0xDC00 and lo <= 0xDFFF then
                hi = 0x10000 + (hi - 0xD800) * 0x400 + (lo - 0xDC00)
                i = i + 4
            end
        end
        out[#out + 1] = utf8_char(hi)
    end
    return table.concat(out)
end

-- UTF-8 -> UCS2 (UTF-16BE) hex, for sending.
local function utf8_to_ucs2(s)
    s = tostring(s or "")
    local out, i, n = {}, 1, #s
    local function u16(cp)
        if cp < 0x10000 then
            out[#out + 1] = string.format("%04X", cp)
        else
            cp = cp - 0x10000
            out[#out + 1] = string.format("%04X", 0xD800 + math.floor(cp / 0x400))
            out[#out + 1] = string.format("%04X", 0xDC00 + cp % 0x400)
        end
    end
    while i <= n do
        local b = s:byte(i)
        local cp, len
        if b < 0x80 then cp, len = b, 1
        elseif b < 0xE0 then cp, len = b % 0x20, 2
        elseif b < 0xF0 then cp, len = b % 0x10, 3
        else cp, len = b % 0x08, 4 end
        for j = 1, len - 1 do
            local c = s:byte(i + j) or 0
            cp = cp * 0x40 + (c % 0x40)
        end
        u16(cp)
        i = i + len
    end
    return table.concat(out)
end

-- A phone number is sometimes UCS2-hex (digits/+ encoded), sometimes plain.
local function decode_addr(a)
    a = trim(a)
    local u = ucs2_to_utf8(a)
    if u and u:match("^%+?[0-9A-Za-z%s%-]+$") then return u end
    return a
end

-- "26/12/14,13:08:00+22" -> ISO-ish "2026-12-14 13:08:00" (best effort).
local function fmt_ts(s)
    local y, mo, d, h, mi, se = tostring(s or ""):match(
        "(%d+)/(%d+)/(%d+),(%d+):(%d+):(%d+)")
    if not y then return trim(s) end
    local yr = tonumber(y); if yr and yr < 100 then yr = 2000 + yr end
    return string.format("%04d-%s-%s %s:%s:%s", yr or 0, mo, d, h, mi, se)
end

-- minimal JSON string encoder (UTF-8 passed through as-is)
local function jstr(s)
    s = tostring(s or "")
    s = s:gsub('[%z\1-\31\\"]', function(c)
        local map = {['"'] = '\\"', ['\\'] = '\\\\', ['\n'] = '\\n',
                     ['\r'] = '\\r', ['\t'] = '\\t', ['\b'] = '\\b', ['\f'] = '\\f'}
        return map[c] or string.format("\\u%04x", c:byte())
    end)
    return '"' .. s .. '"'
end

-- ---------------------------------------------------------------------------
-- modem AT channel (same mipc_wan_cli --at_cmd the rest of the tool uses)
-- ---------------------------------------------------------------------------
local function at(cmd)
    local q = cmd:gsub("'", "'\\''")
    local fh = io.popen("mipc_wan_cli --at_cmd '" .. q .. "' 2>/dev/null")
    if not fh then return "" end
    local out = fh:read("*a") or ""
    fh:close()
    return (out:gsub("\r", ""))
end

local function at_ok(cmd) return at(cmd):match("OK%s*$") ~= nil end

-- Put the modem in text mode + UCS2 once per call.
local function set_text_ucs2()
    at("AT+CMGF=1")
    at('AT+CSCS="UCS2"')
end

-- ---------------------------------------------------------------------------
-- public operations
-- ---------------------------------------------------------------------------
function M.list()
    set_text_ucs2()
    local raw = at('AT+CMGL="ALL"')
    local msgs = {}
    local lines = {}
    for ln in (raw .. "\n"):gmatch("(.-)\n") do lines[#lines + 1] = ln end
    local i = 1
    while i <= #lines do
        local idx, stat, addr, rest = lines[i]:match(
            '^%+CMGL:%s*(%d+),"([^"]*)","([^"]*)"(.*)$')
        if idx then
            -- the SCTS is the last quoted field on the header line
            local ts = rest:match('"([^"]*)"%s*$') or ""
            -- body is the following line(s) up to the next +CMGL/OK
            local body = {}
            local j = i + 1
            while j <= #lines do
                local l = lines[j]
                if l:match("^%+CMGL:") or l:match("^OK%s*$") or l == "" then break end
                body[#body + 1] = l
                j = j + 1
            end
            local raw_body = trim(table.concat(body, "\n"))
            local text = ucs2_to_utf8(raw_body) or raw_body
            msgs[#msgs + 1] = {
                index = tonumber(idx), stat = stat,
                number = decode_addr(addr), ts = fmt_ts(ts), text = text,
            }
            i = j
        else
            i = i + 1
        end
    end
    local parts = {}
    for _, m in ipairs(msgs) do
        parts[#parts + 1] = string.format(
            '{"index":%d,"stat":%s,"number":%s,"ts":%s,"text":%s}',
            m.index, jstr(m.stat), jstr(m.number), jstr(m.ts), jstr(m.text))
    end
    return "[" .. table.concat(parts, ",") .. "]"
end

-- Read the service-center number (AT+CSCA?) in IRA charset so the dial string
-- comes back as plain ASCII rather than UCS2 hex.
local function read_smsc()
    at("AT+CMGF=1")
    at('AT+CSCS="IRA"')
    local csca = at("AT+CSCA?")
    local smsc = csca:match('%+CSCA:%s*"([^"]*)"') or ""
    local ton  = csca:match('%+CSCA:%s*"[^"]*",%s*(%d+)') or ""
    return trim(smsc), ton
end

function M.status()
    local a = at("AT+CPMS?")
    local used, total = a:match('+CPMS:%s*"[^"]*",%s*(%d+),%s*(%d+)')
    local smsc, ton = read_smsc()
    -- One CMGL pass to split received (inbox) from sent/stored messages.
    set_text_ucs2()
    local raw = at('AT+CMGL="ALL"')
    local inbox, sent = 0, 0
    for stat in raw:gmatch('%+CMGL:%s*%d+,"([^"]*)"') do
        if stat:match("REC") then
            inbox = inbox + 1
        elseif stat:match("SENT") or stat:match("STO") then
            sent = sent + 1
        end
    end
    local last = os.date("%d %b %Y %H:%M:%S")
    return string.format(
        '{"used":%s,"total":%s,"smsc":%s,"ton":%s,"inbox":%d,"sent":%d,"last_read":%s}',
        used or "0", total or "0", jstr(smsc),
        (ton ~= "" and ton or "0"), inbox, sent, jstr(last))
end

-- Return just the SMSC + type (fast; no message list).
function M.smsc()
    local smsc, ton = read_smsc()
    return string.format('{"ok":true,"smsc":%s,"ton":%s}',
        jstr(smsc), (ton ~= "" and ton or "0"))
end

-- Write the service-center number straight to the modem (AT+CSCA) and persist
-- it under /data so net_up.sh can re-apply it after a reboot wipes it.
function M.set_smsc(number)
    number = trim(number)
    if not number:match("^%+?[0-9]+$") then
        return '{"ok":false,"error":"bad number"}'
    end
    local ton = number:match("^%+") and 145 or 129
    at("AT+CMGF=1")
    at('AT+CSCS="IRA"')
    local ok = at_ok(string.format('AT+CSCA="%s",%d', number, ton))
    if ok then
        local fh = io.open("/data/sms_smsc", "w")
        if fh then fh:write(number .. "\n"); fh:close() end
    end
    return string.format('{"ok":%s,"smsc":%s,"ton":%d}',
        ok and "true" or "false", jstr(number), ton)
end

function M.send(number, text)
    number = trim(number)
    if number == "" then return '{"ok":false,"error":"no number"}' end
    set_text_ucs2()
    at("AT+CSMP=17,167,0,8")  -- UCS2 data coding (DCS 8 = UCS2)
    local no_hex = utf8_to_ucs2(number)
    local body_hex = utf8_to_ucs2(text or "")
    -- AT+CMGS needs the number (UCS2 hex) then the body + Ctrl-Z in one write.
    local cmd = string.format('AT+CMGS="%s"\r%s\26', no_hex, body_hex)
    local out = at(cmd)
    local ref = out:match("+CMGS:%s*(%d+)")
    if ref then
        return string.format('{"ok":true,"ref":%s}', ref)
    end
    local err = out:match("(%+CM[ES] ERROR:[^\r\n]+)") or "send failed"
    return string.format('{"ok":false,"error":%s}', jstr(trim(err)))
end

function M.delete(index)
    index = tonumber(index)
    if not index then return '{"ok":false,"error":"bad index"}' end
    local ok = at_ok("AT+CMGD=" .. index)
    return string.format('{"ok":%s}', ok and "true" or "false")
end

function M.delall()
    -- flag 4 = delete all messages regardless of status
    local ok = at_ok("AT+CMGD=0,4")
    return string.format('{"ok":%s}', ok and "true" or "false")
end

-- ---------------------------------------------------------------------------
-- CLI
-- ---------------------------------------------------------------------------
local function main(argv)
    local op = argv[1]
    if op == "list" then io.write(M.list())
    elseif op == "status" then io.write(M.status())
    elseif op == "send" then io.write(M.send(argv[2], argv[3]))
    elseif op == "delete" then io.write(M.delete(argv[2]))
    elseif op == "delall" then io.write(M.delall())
    elseif op == "smsc" then io.write(M.smsc())
    elseif op == "setsmsc" then io.write(M.set_smsc(argv[2]))
    else io.write('{"ok":false,"error":"usage: list|send|delete|delall|status|smsc|setsmsc"}') end
    io.write("\n")
end

if arg and arg[0] and arg[0]:match("odu_sms%.lua$") then
    main(arg)
end

return M
