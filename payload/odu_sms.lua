#!/usr/bin/lua
local json=require"luci.jsonc"
local fs=require"nixio.fs"
local inbox="/xdata/SMS/Inbox/"
local sent="/data/odu_sms/outgoing/"
local function number(s)
 s=tostring(s or "")
 if s:match("^91%d%d%d%d%d%d%d%d%d%d$") then return "+"..s end
 return s
end
local function err(s) return {ok=false,error=s} end
local function main()
 local op=arg[1]
 if op=="send" then
  local num,body=number(arg[2]),arg[3] or ""
  if not num:match("^%+?%d+$") or #num<4 or #num>16 then return err("Check recipient number") end
  body=body:gsub("\194\160"," "):gsub("\226\128\175"," ")
  body=body:gsub("\226\128\139",""):gsub("\239\187\191","")
  body=body:gsub("[\r\n\t]+"," "):gsub("^ +",""):gsub(" +$","")
  if #body==0 then return err("Enter a message") end
  local bad=body:find("[^ -~]")
  if bad then return err("Unsupported character at position "..bad..". Use plain ASCII text.") end
  if #body>160 then return err("Message exceeds 160 characters") end
  local submit=assert(package.loadlib("/usr/lib/odu_sms_ril.so","sms_submit"))
  local r=submit(num,body)
  if r==-102 then return err("Another SMS is in progress") end
  if r~=0 then return err("RIL submission failed ("..r.."). Check delivery before retrying.") end
  local path=sent..os.time().."-"..require"nixio".getpid()..".json"
  local ok=pcall(function()
   local h=assert(io.open(path..".tmp","w"))
   assert(h:write(json.stringify({From=num,State="STO SENT",PduContent=body})))
   assert(h:close())
   assert(os.rename(path..".tmp",path))
  end)
  return {ok=true,archived=ok}
 end
 if op~="list" and op~="status" and op~="smsc" then return err("Unsupported SMS operation") end
 local rows,inc,out={},0,0
 for _,dir in ipairs({inbox,sent}) do
  for file in assert(fs.dir(dir)) do
   if file:match("^sms_.*%.txt$") or file:match("^%d+%-%d+%.json$") then
    local path=dir..file
    local h=io.open(path)
    if h then
     local data=h:read(65536)
     h:close()
     local m=json.parse(data or "")
     if type(m)=="table" and m.From and m.State then
      local parts={}
      for i=0,255 do
       local p=m[string.format("PduContent%03d",i)]
       if not p then break end
       parts[#parts+1]=p
      end
      local body=m.PduContent or table.concat(parts)
      if m.State=="STO SENT" then out=out+1
      else inc=inc+1 end
      rows[#rows+1]={number=number(m.From),stat=m.State,text=body,ts=os.date("%Y-%m-%d %H:%M:%S",fs.stat(path,"mtime") or 0)}
     end
    end
   end
  end
 end
 table.sort(rows,function(a,b) return a.ts<b.ts end)
 for i,m in ipairs(rows) do m.index=i end
 if op=="list" then return rows end
 local s={inbox=inc,sent=out,last_read=os.date("%Y-%m-%d %H:%M:%S")}
 pcall(function()
  local u=require"ubus".connect(nil,3)
  local a=u:call("ril","ril_request",{id=1538,data="reserved",len=9})
  u:close()
  if a.result==0 then s.smsc=a.data; s.ton=a.data:sub(1,1)=="+" and 145 or 129 end
 end)
 return s
end
local ok,result=pcall(main)
print(json.stringify(ok and result or err("SMS service unavailable. Check delivery before retrying.")))
