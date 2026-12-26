local n=require"nixio"
local M={}
local function fail(msg) return {ok=false,error=msg} end
local function query(cmd)
 local rd,wr=assert(n.pipe())
 local pid=assert(n.fork())
 if pid==0 then
  rd:close()
  n.dup(wr,n.stdout)
  n.dup(wr,n.stderr)
  wr:close()
  n.exec("/usr/bin/mipc_wan_cli","--at_cmd_old",cmd)
  os.exit(127)
 end
 wr:close()
 for i=1,100 do
  local p,why,code=n.waitpid(pid,"nohang")
  if p==pid then
   rd:setblocking(false)
   local out=rd:read(4096) or ""
   rd:close()
   if why=="exited" and code==0 then return out end
   return ""
  end
  n.nanosleep(0,50000000)
 end
 n.kill(pid,9)
 n.waitpid(pid)
 rd:close()
 return ""
end
local names={[0]="Active","Held","Dialing","Ringing","Incoming","Waiting"}
local function run(op,num,send)
 if op=="dial" and (not num:match("^%+?%d+$") or #num:gsub("^%+","")<7 or #num:gsub("^%+","")>15) then
  return fail("Use 7 to 15 digits and an optional leading +.")
 end
 local raw=send("AT+CLCC")
 if not raw:match("OK%s*$") then return fail("Call status unavailable. Refresh before retrying.") end
 local calls={}
 for state,mode,rest in raw:gmatch('%+CLCC:%s*%d+,%s*%d+,%s*(%d+),%s*(%d+),([^\r\n]*)') do
  local number=rest:match('"([+%d]+)"') or ""
  calls[#calls+1]={state=names[tonumber(state)] or "Unknown",number=number,voice=mode=="0" or mode=="20"}
 end
 if #calls==0 and raw:find("+CLCC:",1,true) then return fail("Unknown call format") end
 if op=="status" then return {ok=true,calls=calls} end
 if op=="dial" and #calls>0 then return fail("A call is already in progress.") end
 if op~="dial" and (#calls~=1 or not calls[1].voice) then return fail("Requires one voice call.") end
 if op=="answer" and calls[1].state~="Incoming" then return fail("No incoming call.") end
 local cmd=({dial="ATD"..num..";",answer="ATA",hangup="AT+CHUP"})[op]
 if not cmd then return fail("Unknown action") end
 local ans=send(cmd)
 if ans:match("OK%s*$") then return {ok=true} end
 return fail(ans:match("%+CM[Ee] ERROR:%s*%d+") or ans:match("NO CARRIER") or ans:match("BUSY") or ans:match("ERROR") or "Result unknown. Check status before retrying.")
end
function M.call(op,num,stub)
 local lock=n.open("/tmp/luci-voice.lock","w","600")
 if not lock or not lock:lock("tlock") then return fail("Call control busy") end
 local ok,r=pcall(run,op,num or "",stub or query)
 lock:close()
 if ok then return r end
 return fail("Call control error")
end
return M
