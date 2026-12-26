-- Preserve vendor SIM, RAT and IMS forms. Work only on staged copies.
local function read(path)
 local f=assert(io.open(path))
 local data=f:read("*a")
 f:close()
 return data
end
local function write(path,data)
 local f=assert(io.open(path,"w"))
 assert(f:write(data))
 assert(f:close())
end
local ctl=read("telephony.lua")
local page=read("overview.htm")
local panel=read("voice_panel.htm")
panel=panel:gsub("%s+$","")
local action=read("voice_action.lua"):gsub("%s+$","")
assert(ctl:find("trigger_call_dial_constant",1,true),"Unsupported telephony routes")
local n
ctl,n=ctl:gsub("function action_dial_call%(%).-\nend",function()return action end)
assert(n==1,"Unexpected telephony controller")
if not page:find('id="voicebox"',1,true) then
 local first=assert(page:find("<legend><%%:Call Control%%></legend>"),"Missing Call Control")
 local start=assert(page:sub(1,first):match(".*()<fieldset"))
 local _,last=assert(page:find("</fieldset>",first))
 page=page:sub(1,start-1)..page:sub(last+1)
 page,n=page:gsub("</h2>",function()return "</h2>\n"..panel end,1)
 assert(n==1,"Missing telephony heading")
else
 page,n=page:gsub('<fieldset class="cbi%-section" id="voicebox">.-</script>',function()return panel end)
 assert(n==1,"Unexpected call panel")
end
page=page:gsub("Telephony Overiew","Telephony Overview"):gsub("Rigistration state","Registration state")
-- Two stock diagnostic rows dump CLI usage on this firmware.
page=page:gsub("<tr[^>]*>.-</tr>",function(row)
 if row:find("--nw_show_register_rat",1,true) or row:find("--nw_get_signal",1,true) then return "" end
 return row
end)
assert(loadstring(ctl))
write("overview.htm",page)
write("telephony.lua",ctl)
assert(require"luci.template.parser".parse("overview.htm"))
